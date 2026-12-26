"""Regresiones de la auditoría 2026-12-25 (Fase 1)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from core.models import Track
from core.playback import PlayableTrack, PlayQueue
from services import authentication, favorites_store, settings_store
from ui.theme.tokens import ACCENT, TEXT_MUTED


class _IsolatedConfigTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_dir = Path(self._tmp.name)
        settings_store._CACHE = None
        favorites_store._CACHE = None
        favorites_store._TRACK_VIEW = None
        patches = [
            patch.object(authentication, "CONFIG_DIR", self.cfg_dir),
            patch.object(settings_store, "CONFIG_DIR", self.cfg_dir),
            patch.object(settings_store, "SETTINGS_JSON", self.cfg_dir / "settings.json"),
            patch.object(
                settings_store,
                "ensure_config_dir",
                lambda: self.cfg_dir.mkdir(parents=True, exist_ok=True),
            ),
            patch.object(favorites_store, "FAVORITES_JSON", self.cfg_dir / "favorites.json"),
            patch.object(
                favorites_store,
                "ensure_config_dir",
                lambda: self.cfg_dir.mkdir(parents=True, exist_ok=True),
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, settings_store, "_CACHE", None)
        self.addCleanup(setattr, favorites_store, "_CACHE", None)
        self.addCleanup(setattr, favorites_store, "_TRACK_VIEW", None)


class TestBug01PlayerFavorites(_IsolatedConfigTestCase):
    def test_favorites_work_in_bar_queue_and_now_playing_scene(self) -> None:
        from ui.player import bar_actions, scene_actions
        from ui.player.player_bar import PlayerBar
        from ui.theme.icons import PIcons, app_icon_button

        tr = Track(
            id="sp_1",
            name="Digital Love",
            artist="Daft Punk",
            album="Discovery",
            duration="4:58",
            img_url="",
            platform="Spotify",
            isrc="GBDUW0000059",
        )
        item = PlayableTrack(track=tr, path="", container="m4a", codec="aac", is_stream=True)
        queue = PlayQueue()
        queue.set_tracks([item], start_index=0)

        page = MagicMock()
        page.overlay = []
        bar = SimpleNamespace(
            queue=queue,
            _page_ref=page,
            _sync_ui=MagicMock(),
            _notify_listeners=MagicMock(),
        )

        # 1) Barra: _on_favorite_click guarda, avisa con el título y _is_current_favorite devuelve True
        notices: list[str] = []
        with patch("ui.player.bar_actions.notify", side_effect=lambda _p, msg, **_kw: notices.append(msg)):
            bar_actions._on_favorite_click(bar)
        self.assertTrue(PlayerBar._is_current_favorite(bar))
        self.assertTrue(any("Digital Love" in m for m in notices), notices)
        self.assertTrue(PlayerBar.is_item_favorite(bar, item))

        # 2) Cola: toggle_favorite_for_item quita y vuelve a añadir el favorito
        bar_actions.toggle_favorite_for_item(bar, item)
        self.assertFalse(PlayerBar.is_item_favorite(bar, item))
        bar_actions.toggle_favorite_for_item(bar, item)
        self.assertTrue(PlayerBar.is_item_favorite(bar, item))

        # 3) Escena Reproduciendo: _sync_track_actions refleja el estado y _on_fav_click alterna
        fav_btn = app_icon_button(PIcons.HEART, icon_color=TEXT_MUTED)
        scene = SimpleNamespace(
            _page_ref=page,
            player_bar=bar,
            _fav_btn=fav_btn,
            _more_btn=ft.Container(),
            _edit_meta_btn=ft.Container(visible=False),
        )
        scene._sync_track_actions = lambda cur: scene_actions._sync_track_actions(scene, cur)

        scene_actions._sync_track_actions(scene, item)
        self.assertEqual(fav_btn.content.color, ACCENT)

        scene_actions._on_fav_click(scene)
        self.assertFalse(PlayerBar.is_item_favorite(bar, item))
        self.assertEqual(fav_btn.content.color, TEXT_MUTED)

        scene_actions._on_fav_click(scene)
        self.assertTrue(PlayerBar.is_item_favorite(bar, item))
        self.assertEqual(fav_btn.content.color, ACCENT)


class TestBug02DuplicateLocalPlaylist(_IsolatedConfigTestCase):
    async def test_creating_local_playlist_with_existing_name_does_not_overwrite(self) -> None:
        from core.config import LOCAL_LIBRARY_LABEL
        from engine.local_manifests import load_local_manifest, save_local_manifest
        from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog

        manifests_dir = self.cfg_dir / "local_playlists"
        orig = Track(id="t_orig", name="Original", artist="A", album="Alb", duration="3:00", img_url="", platform="Spotify")
        new_tr = Track(id="t_new", name="Nueva", artist="B", album="Alb", duration="3:00", img_url="", platform="Spotify")

        with patch("engine.local_manifests.get_local_manifests_dir", return_value=manifests_dir):
            saved = save_local_manifest(
                platform=LOCAL_LIBRARY_LABEL,
                name="Mi Lista",
                tracks=[orig],
                manifests_dir=manifests_dir,
            )
            page = MagicMock()
            page.width = 1280
            page.height = 800
            page.overlay = []
            page.dialogs = []
            page.show_dialog = MagicMock(side_effect=lambda d: page.dialogs.append(d))
            page.pop_dialog = MagicMock()

            show_add_to_playlist_dialog(page, [new_tr])
            dlg = page.dialogs[-1]
            # Seleccionar modo "nueva" con el mismo nombre y enviar
            def _walk(ctrl):
                yield ctrl
                for attr in ("content", "title"):
                    sub = getattr(ctrl, attr, None)
                    if isinstance(sub, ft.Control):
                        yield from _walk(sub)
                for attr in ("controls", "actions"):
                    for ch in (getattr(ctrl, attr, None) or ()):
                        if isinstance(ch, ft.Control):
                            yield from _walk(ch)

            for ctrl in _walk(dlg):
                if isinstance(ctrl, ft.TextField):
                    ctrl.value = "Mi Lista"
            # Elegir segmento "Crear nueva" (segundo botón del SegmentedToggle de modo local)
            for ctrl in _walk(dlg):
                if getattr(ctrl, "value", None) == "existing" and hasattr(ctrl, "_select"):
                    ctrl._select("new", emit=True)
            submit_btn = dlg.actions[-1]
            await submit_btn.on_click(None)

            after = load_local_manifest(saved.manifest_id, manifests_dir=manifests_dir)
            self.assertIsNotNone(after)
            self.assertEqual([tr.id for tr in after.tracks], ["t_orig"])


class TestBug03ReadErrorAndCorruptBackup(_IsolatedConfigTestCase):
    def test_favorites_and_settings_do_not_overwrite_on_read_error_and_backup_corrupt(self) -> None:
        # 1) favorites_store: fallo transitorio de lectura (OSError) NO debe sobrescribir favorites.json
        fav_path = self.cfg_dir / "favorites.json"
        tr_existing = Track(id="t1", name="Keep Me", artist="Art", album="Alb", duration="3:00", img_url="", platform="Spotify")
        tr_new = Track(id="t2", name="New Song", artist="Art2", album="Alb2", duration="3:00", img_url="", platform="Spotify")
        favorites_store.toggle_favorite_track(tr_existing)
        original_text = fav_path.read_text(encoding="utf-8")
        favorites_store._CACHE = None

        with patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            with self.assertRaises(OSError):
                favorites_store.toggle_favorite_track(tr_new)
        self.assertEqual(fav_path.read_text(encoding="utf-8"), original_text)

        # 2) settings_store: fallo transitorio de lectura (OSError) NO debe sobrescribir settings.json
        settings_path = self.cfg_dir / "settings.json"
        settings_store.set_download_dir("/keep/this/dir")
        orig_settings = settings_path.read_text(encoding="utf-8")
        settings_store._CACHE = None

        with patch.object(Path, "read_text", side_effect=PermissionError("locked")):
            with self.assertRaises(OSError):
                settings_store.set_resume_on_open(False)
        self.assertEqual(settings_path.read_text(encoding="utf-8"), orig_settings)

        # 3) settings_store: archivo corrupto se respalda antes de escribir encima
        settings_path.write_text("{corrupt settings", encoding="utf-8")
        settings_store._CACHE = None
        settings_store.set_resume_on_open(False)
        backups = list(self.cfg_dir.glob("settings.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{corrupt settings")
        self.assertFalse(settings_store.get_resume_on_open())


class TestBug04MirrorPreservesManualTracks(_IsolatedConfigTestCase):
    async def test_mirror_deletions_only_removes_tracks_added_by_same_link(self) -> None:
        from core.config import DOWNLOAD_MIN_BYTES
        from core.jobs import JobJournal
        from core.playlist_sync import DownloadTarget, PlaylistRef, PlaylistSync, SyncLink
        from core.sync_adapters import LocalDownloadSyncAdapter, MusicSyncAdapter
        from core.sync_store import SyncStore
        from engine.downloader import DownloadResult
        from engine.local_manifests import append_tracks_to_manifest, load_local_manifest, save_local_manifest
        from tests.test_playlist_sync import Provider, song

        manifests = self.cfg_dir / "manifests"
        library = self.cfg_dir / "library"
        library.mkdir()
        save_local_manifest(name="Espejo", manifest_id="mirror-manual", manifests_dir=manifests)

        journal = JobJournal(self.cfg_dir / "jobs.sqlite3")
        store = SyncStore(journal)
        provider = Provider()
        adapter = MusicSyncAdapter(provider, provider.account_for)
        source = PlaylistRef("Spotify", "source", "spotify-acct")
        link = store.add(SyncLink(
            source,
            DownloadTarget("mirror-manual", str(library)),
            include_existing=True,
            mirror_deletions=True,
        ))
        provider.source = [song("a"), song("b")]

        def retrieve(track, *, staging_dir, **kwargs):
            staging_dir.mkdir(parents=True)
            path = staging_dir / f"{track.id}.m4a"
            path.write_bytes(b"x" * DOWNLOAD_MIN_BYTES)
            return DownloadResult(ok=True, path=str(path), video_id=kwargs["video_id"])

        downloads = LocalDownloadSyncAdapter(store, adapter, manifests, download=retrieve)
        runner = PlaylistSync(store, adapter, downloads=downloads)
        with patch("core.sync_adapters.read_stream_info",
                   return_value={"container": "m4a", "duration_ms": 180_000}):
            await runner.run_once(link.link_id)
            # Usuario añade manualmente una pista al manifiesto local
            manual_track = Track(
                id="manual-1", name="Manual Song", artist="Manual Artist",
                album="Manual Album", duration="3:00", img_url="", platform="Spotify",
                duration_ms=180_000,
            )
            append_tracks_to_manifest("mirror-manual", [manual_track], manifests_dir=manifests)

            # El origen elimina "b": el espejo retira "b" (añadida por este vínculo),
            # pero conserva "a" y "manual-1" (añadida a mano).
            provider.source = [song("a")]
            await runner.run_once(link.link_id)
            after = load_local_manifest("mirror-manual", manifests_dir=manifests)
            self.assertEqual([tr.id for tr in after.tracks], ["a", "manual-1"])


class TestBug05And06SessionSignOut(_IsolatedConfigTestCase):
    async def test_sign_out_clears_memory_clients_and_config_connections_has_no_keyerror(self) -> None:
        from services.api_service import MusicApiService
        from services.circuit_breaker import CircuitBreaker
        from ui.shell import ui_session
        from ui.views import config_connections

        cbs = {p: CircuitBreaker(p) for p in ("YouTube Music", "Apple Music", "Spotify")}
        svc = MusicApiService(cbs)

        # Simular clientes ya iniciados en _PlatformClients (UserDict, no dict)
        yt = SimpleNamespace(_ytm=object(), library_session=object(), session_source="Firefox", auth_error="")
        yt.cleanup = MagicMock(side_effect=lambda: setattr(yt, "_ytm", None))
        am = SimpleNamespace(
            _am_headers={"Authorization": "Bearer x", "media-user-token": "tok"},
            _am_public_headers={"Authorization": "Bearer pub"},
            library_session=object(),
            session_source="Firefox",
            auth_error="",
        )
        am.cleanup = MagicMock(side_effect=lambda: (am._am_headers.clear(), am._am_public_headers.clear()))
        sp = SimpleNamespace(_sp_login=object(), _sp_cfg=object(), library_session=object(), session_source="Firefox", auth_error="")
        sp.cleanup = MagicMock(side_effect=lambda: setattr(sp, "_sp_login", None))
        svc._clients.data["YouTube Music"] = yt
        svc._clients.data["Apple Music"] = am
        svc._clients.data["Spotify"] = sp
        svc._http_session.headers["Authorization"] = "Bearer x"
        svc._http_session.headers["media-user-token"] = "tok"

        # 1) Cerrar sesión desde ui_session limpia memoria de _PlatformClients (incluido Apple _am_headers)
        tasks = []
        page = MagicMock()
        page.run_task.side_effect = lambda fn, *a: tasks.append(fn(*a))
        fake_ui = SimpleNamespace(
            page=page,
            state=SimpleNamespace(
                service=svc,
                source="Apple Music",
                auth_session_ok={"YouTube Music": True, "Apple Music": True, "Spotify": True},
                auth_session_hint={"YouTube Music": "ok", "Apple Music": "ok", "Spotify": "ok"},
                notify=MagicMock(),
            ),
            _snack=MagicMock(),
            _refresh_playlist_picker=MagicMock(),
        )
        with patch("services.authentication.clear_platform_credentials"):
            ui_session._sign_out_platforms(fake_ui, ["Apple Music", "YouTube Music", "Spotify"])
            for coro in tasks:
                await coro

        self.assertIsNone(yt._ytm)
        self.assertEqual(am._am_headers, {})
        self.assertIsNone(sp._sp_login)
        self.assertNotIn("media-user-token", svc._http_session.headers)

        # 2) Cerrar sesión desde Config → Conexiones no lanza KeyError: 'label' y limpia memoria
        am._am_headers["media-user-token"] = "tok2"
        badge_box = ft.Container()
        meta_txt = ft.Text("")
        view = SimpleNamespace(
            _page_ref=page,
            _service=svc,
            _auth_manager=SimpleNamespace(service=svc, state=fake_ui.state),
            _provider_status={},
            _provider_ui={"Apple Music": {"badge": badge_box, "meta": meta_txt}},
        )
        view._resolve_service = lambda: config_connections._resolve_service(view)
        view._apply_provider_status_ui = lambda p: config_connections._apply_provider_status_ui(view, p)

        with patch("services.authentication.clear_platform_credentials"), \
             patch("ui.views.config_connections.notify"), \
             patch("ui.views.config_connections.safe_update"):
            await config_connections._sign_out_platform_async(view, "Apple Music")

        self.assertEqual(am._am_headers, {})
        self.assertIn("label", view._provider_status["Apple Music"])

    def test_signed_out_platform_does_not_relogin_from_browser_until_reconnected(self) -> None:
        from services import browser_session

        fake_prof = SimpleNamespace(browser="firefox", label="Firefox")
        yt_cookies = [
            (".youtube.com", "SAPISID", "abc123"),
            (".youtube.com", "SID", "sid123"),
            (".youtube.com", "HSID", "hsid123"),
        ]
        sp_cookies = [(".spotify.com", "sp_dc", "dc123")]
        am_cookies = [(".music.apple.com", "media-user-token", "mut123")]

        with patch.object(browser_session, "detect", return_value=[fake_prof]), \
             patch.object(browser_session, "read_browser_json", return_value={}), \
             patch.object(browser_session, "read_spotify_cookies", return_value={}), \
             patch.object(browser_session, "read_env_values", return_value={}), \
             patch.object(browser_session, "derive_apple_public_bearer", return_value="eyJ.fake.jwt"):
            # Antes de cerrar sesión, lee el navegador
            with patch.object(browser_session, "_profile_cookies", return_value=yt_cookies):
                self.assertTrue(list(browser_session.youtube_candidates()))
            # Tras cerrar sesión, recuerda el cierre y NO vuelve a leer el navegador
            settings_store.set_platform_signed_out("YouTube Music", True)
            settings_store.set_platform_signed_out("Spotify", True)
            settings_store.set_platform_signed_out("Apple Music", True)
            with patch.object(browser_session, "_profile_cookies", return_value=yt_cookies):
                self.assertEqual(list(browser_session.youtube_candidates()), [])
            with patch.object(browser_session, "_profile_cookies", return_value=sp_cookies):
                self.assertEqual(list(browser_session.spotify_candidates()), [])
            with patch.object(browser_session, "_profile_cookies", return_value=am_cookies):
                self.assertEqual(list(browser_session.apple_candidates()), [])
            # Al reconectar explícitamente, vuelve a leer el navegador
            settings_store.set_platform_signed_out("Spotify", False)
            with patch.object(browser_session, "_profile_cookies", return_value=sp_cookies):
                self.assertTrue(list(browser_session.spotify_candidates()))


class TestBug07To10And68LoadsAndNavigation(_IsolatedConfigTestCase):
    async def test_bug07_concurrent_load_playlist_does_not_mix_data(self) -> None:
        import asyncio
        from core.models import LoadState, PlaylistMeta
        from core.state import AppState

        gate_a = asyncio.Event()
        tr_a = Track(id="a1", name="Song A", artist="Art A", album="Alb", duration="3:00", img_url="", platform="Spotify")
        tr_b = Track(id="b1", name="Song B", artist="Art B", album="Alb", duration="3:00", img_url="", platform="Spotify")

        async def _fake_fetch(_plat, pid, _progress=None):
            if pid == "pl_a":
                await gate_a.wait()
                return PlaylistMeta(name="Playlist A"), [tr_a]
            return PlaylistMeta(name="Playlist B"), [tr_b]

        st = AppState(service=SimpleNamespace(fetch_playlist=_fake_fetch))
        st.source = "Spotify"

        t_a = asyncio.create_task(st.load_playlist("pl_a"))
        await asyncio.sleep(0)
        t_b = asyncio.create_task(st.load_playlist("pl_b"))
        await t_b
        self.assertEqual(st.playlist_id, "pl_b")
        self.assertEqual(st.playlist_name, "Playlist B")
        self.assertEqual([t.id for t in st.tracks], ["b1"])

        # Ahora termina la carga vieja A: NO debe sobrescribir los datos de B
        gate_a.set()
        await t_a
        self.assertEqual(st.playlist_id, "pl_b")
        self.assertEqual(st.playlist_name, "Playlist B")
        self.assertEqual([t.id for t in st.tracks], ["b1"])
        self.assertEqual(st.load_state, LoadState.READY)

    async def test_bug08_playlist_detail_restarts_load_after_unmount_mid_load(self) -> None:
        import asyncio
        from core.library_models import PlaylistSummary
        from ui.views.playlist_detail_view import PlaylistDetailView

        tr = Track(id="t1", name="Track 1", artist="Art", album="Alb", duration="3:00", img_url="", platform="Spotify")
        calls = 0
        gate = asyncio.Event()

        async def _loader():
            nonlocal calls
            calls += 1
            if calls == 1:
                await gate.wait()
            return None, [tr]

        page = MagicMock()
        page.width = 1280
        page.height = 800
        page.overlay = []
        page.services = []
        page.run_task = MagicMock(side_effect=lambda fn, *a: asyncio.create_task(fn(*a)))

        summary = PlaylistSummary(platform="Spotify", id="pl_1", name="Mix", track_count=1)
        detail = PlaylistDetailView(page, summary, service=None, on_back=lambda: None, loader=_loader)
        detail.did_mount()
        await asyncio.sleep(0)
        # Salir antes de que termine la primera carga
        detail.will_unmount()
        gate.set()
        await asyncio.sleep(0)
        self.assertTrue(detail._loading)

        # Volver a montar la vista debe reanudar reload() y terminar la carga
        detail.did_mount()
        if detail._init_reload_task is not None:
            await detail._init_reload_task
        await asyncio.sleep(0)
        self.assertFalse(detail._loading)
        self.assertEqual([x.id for x in detail._tracks], ["t1"])

    async def test_bug09_network_error_before_write_does_not_lock_playlist_forever(self) -> None:
        from unittest.mock import AsyncMock
        from core.jobs import JobJournal
        from core.transfer_flow import TransferRunner

        service = MagicMock()
        service.read_playlist_ids = AsyncMock(side_effect=[["orig"], ["orig"], ["orig"], ["orig", "id1"]])
        service.add_tracks_to_playlist = AsyncMock(side_effect=[TimeoutError("net down"), 1])
        journal = JobJournal(self.cfg_dir / "jobs.sqlite3")
        runner = TransferRunner(MagicMock(service=service, job_journal=journal))
        tracks = [Track("id1", "One", "Artist", "", "3:00", "", "Spotify")]

        with self.assertRaises(TimeoutError):
            await runner.append_remote_tracks("Spotify", "pl_net", tracks)

        # Al reintentar tras volver la red, como el destino sigue exactamente igual a "orig",
        # no debe quedarse bloqueado con «Comprueba el destino...».
        added = await runner.append_remote_tracks("Spotify", "pl_net", tracks)
        self.assertEqual(added, 1)

    async def test_bug09_partial_append_and_failed_create_retry_without_duplicates(self) -> None:
        from unittest.mock import AsyncMock
        from core.jobs import JobJournal
        from core.transfer_flow import TransferRunner

        # 1) Corte de red tras escribir solo una parte: relee destino y añade solo lo que falta
        service = MagicMock()
        # Lecturas:
        # 1a: before de intento 1 -> ["orig"]
        # 2a: recovery de intento 2 -> ["orig", "id1"] (escritura parcial)
        # 3a: before fresco de intento 2 -> ["orig", "id1"]
        # 4a: verificación tras añadir id2 -> ["orig", "id1", "id2"]
        service.read_playlist_ids = AsyncMock(side_effect=[
            ["orig"],
            ["orig", "id1"],
            ["orig", "id1"],
            ["orig", "id1", "id2"],
        ])
        appended_batches: list[list[str]] = []

        async def _add_tracks(_plat, _pid, trs):
            appended_batches.append([t.id for t in trs])
            if len(appended_batches) == 1:
                raise TimeoutError("cut mid-batch")
            return len(trs)

        service.add_tracks_to_playlist = AsyncMock(side_effect=_add_tracks)
        journal = JobJournal(self.cfg_dir / "jobs_partial.sqlite3")
        runner = TransferRunner(MagicMock(service=service, job_journal=journal))
        tracks = [
            Track("id1", "One", "Artist", "", "3:00", "", "Spotify"),
            Track("id2", "Two", "Artist", "", "3:00", "", "Spotify"),
        ]
        with self.assertRaises(TimeoutError):
            await runner.append_remote_tracks("Spotify", "pl_part", tracks)

        added = await runner.append_remote_tracks("Spotify", "pl_part", tracks)
        self.assertEqual(added, 1)
        self.assertEqual(appended_batches, [["id1", "id2"], ["id2"]])

        # 2a) Fallo al crear playlist nueva ANTES de crearse (sin remote): permite reintentar
        svc_create = MagicMock()
        svc_create.list_library_playlists = AsyncMock(return_value=[])
        create_calls = 0

        async def _create_before_id(plat, title, ids, desc, *, on_created):
            nonlocal create_calls
            create_calls += 1
            if create_calls == 1:
                raise TimeoutError("network before create")
            on_created("pl_new_1")
            return True, "pl_new_1", len(ids), []

        svc_create.create_playlist = AsyncMock(side_effect=_create_before_id)
        j_create = JobJournal(self.cfg_dir / "jobs_create1.sqlite3")
        r_create = TransferRunner(MagicMock(service=svc_create, job_journal=j_create, _log=MagicMock()))
        first = await r_create.create_remote_playlist("Spotify", "Nueva Lista", ["id1", "id2"])
        self.assertFalse(first[0])
        second = await r_create.create_remote_playlist("Spotify", "Nueva Lista", ["id1", "id2"])
        self.assertEqual(second, (True, "pl_new_1", 2, []))
        self.assertEqual(create_calls, 2)

        # 2b) Fallo al crear playlist nueva DESPUÉS de crearse con escritura parcial:
        # reutiliza la playlist ya creada y añade solo las faltantes sin crear duplicado
        svc_dup = MagicMock()
        svc_dup.read_playlist_ids = AsyncMock(side_effect=[
            ["id1"],         # recovery observa solo id1 en pl_created
            ["id1"],         # before fresco en pl_created
            ["id1", "id2"],  # verificación tras añadir id2
        ])
        dup_added: list[list[str]] = []

        async def _add_missing(_plat, _pid, trs):
            dup_added.append([t.id for t in trs])
            return len(trs)

        svc_dup.add_tracks_to_playlist = AsyncMock(side_effect=_add_missing)

        async def _create_partial(plat, title, ids, desc, *, on_created):
            on_created("pl_created")
            raise TimeoutError("network after partial insert")

        svc_dup.create_playlist = AsyncMock(side_effect=_create_partial)
        j_dup = JobJournal(self.cfg_dir / "jobs_create2.sqlite3")
        r_dup = TransferRunner(MagicMock(service=svc_dup, job_journal=j_dup, _log=MagicMock()))
        res1 = await r_dup.create_remote_playlist("Spotify", "Sin Duplicado", ["id1", "id2"])
        self.assertFalse(res1[0])
        res2 = await r_dup.create_remote_playlist("Spotify", "Sin Duplicado", ["id1", "id2"])
        self.assertEqual(res2[0], True)
        self.assertEqual(res2[1], "pl_created")
        self.assertEqual(svc_dup.create_playlist.await_count, 1)
        self.assertEqual(dup_added, [["id2"]])

    async def test_bug09_submitted_append_after_external_edit_reads_and_adds_only_missing(self) -> None:
        from unittest.mock import AsyncMock
        from core.jobs import JobJournal
        from core.transfer_flow import TransferRunner

        service = MagicMock()
        # Intento 1 lee ["orig"] y falla con TimeoutError (queda en "submitted").
        # El usuario edita la playlist por fuera: borra "orig" y agrega "manual"; "id1" ya quedó.
        # Intento 2 lee ["manual", "id1"] en recuperación y lectura fresca, añade solo "id2" y verifica.
        service.read_playlist_ids = AsyncMock(side_effect=[
            ["orig"],
            ["manual", "id1"],
            ["manual", "id1"],
            ["manual", "id1", "id2"],
        ])
        batches: list[list[str]] = []

        async def _add_tracks(_plat, _pid, trs):
            batches.append([t.id for t in trs])
            if len(batches) == 1:
                raise TimeoutError("cut before response")
            return len(trs)

        service.add_tracks_to_playlist = AsyncMock(side_effect=_add_tracks)
        journal = JobJournal(self.cfg_dir / "jobs_ext_edit.sqlite3")
        runner = TransferRunner(MagicMock(service=service, job_journal=journal))
        tracks = [
            Track("id1", "One", "Artist", "", "3:00", "", "Spotify"),
            Track("id2", "Two", "Artist", "", "3:00", "", "Spotify"),
        ]

        with self.assertRaises(TimeoutError):
            await runner.append_remote_tracks("Spotify", "pl_ext", tracks)

        added = await runner.append_remote_tracks("Spotify", "pl_ext", tracks)
        self.assertEqual(added, 1)
        self.assertEqual(batches, [["id1", "id2"], ["id2"]])

    async def test_bug09_failed_create_does_not_reuse_preexisting_same_name_playlist(self) -> None:
        from unittest.mock import AsyncMock
        from core.jobs import JobJournal
        from core.transfer_flow import TransferRunner

        # Caso A: Ya existe una playlist con el mismo nombre antes del intento (con otras canciones
        # o vacía). Tras fallar create_playlist sin crear nada, el reintento NO debe reutilizarla ni
        # bloquearse: debe crear la nueva playlist.
        preexisting = SimpleNamespace(id="pl_existing", name="Repetida")
        for existing_contents in ([], ["other_song"]):
            with self.subTest(existing_contents=existing_contents):
                svc = MagicMock()
                svc.list_library_playlists = AsyncMock(return_value=[preexisting])
                svc.read_playlist_ids = AsyncMock(return_value=list(existing_contents))
                svc.add_tracks_to_playlist = AsyncMock()
                calls = 0

                async def _create(plat, title, ids, desc, *, on_created):
                    nonlocal calls
                    calls += 1
                    if calls == 1:
                        raise TimeoutError("failed before create")
                    on_created("pl_brand_new")
                    return True, "pl_brand_new", len(ids), []

                svc.create_playlist = AsyncMock(side_effect=_create)
                journal = JobJournal(self.cfg_dir / f"jobs_pre_{len(existing_contents)}.sqlite3")
                runner = TransferRunner(MagicMock(service=svc, job_journal=journal, _log=MagicMock()))

                res1 = await runner.create_remote_playlist("Spotify", "Repetida", ["id1", "id2"])
                self.assertFalse(res1[0])
                res2 = await runner.create_remote_playlist("Spotify", "Repetida", ["id1", "id2"])
                self.assertEqual(res2, (True, "pl_brand_new", 2, []))
                self.assertEqual(calls, 2)
                svc.add_tracks_to_playlist.assert_not_awaited()

        # Caso B: Existía "pl_existing" antes del intento Y el intento 1 alcanzó a crear "pl_new_orphan"
        # (con "id1") antes de cortarse sin disparar on_created. El reintento reutiliza SOLO la nueva.
        orphan = SimpleNamespace(id="pl_new_orphan", name="Repetida")
        svc_b = MagicMock()
        svc_b.list_library_playlists = AsyncMock(side_effect=[
            [preexisting],              # snapshot previo al intento 1
            [preexisting, orphan],      # listado en recuperación del intento 2
        ])
        svc_b.read_playlist_ids = AsyncMock(side_effect=[
            ["id1"],
            ["id1"],
            ["id1", "id2"],
        ])
        added_targets: list[tuple[str, list[str]]] = []

        async def _add_b(_plat, pid, trs):
            added_targets.append((pid, [t.id for t in trs]))
            return len(trs)

        svc_b.add_tracks_to_playlist = AsyncMock(side_effect=_add_b)
        svc_b.create_playlist = AsyncMock(side_effect=TimeoutError("timeout after server create"))
        journal_b = JobJournal(self.cfg_dir / "jobs_pre_orphan.sqlite3")
        runner_b = TransferRunner(MagicMock(service=svc_b, job_journal=journal_b, _log=MagicMock()))

        r1 = await runner_b.create_remote_playlist("Spotify", "Repetida", ["id1", "id2"])
        self.assertFalse(r1[0])
        r2 = await runner_b.create_remote_playlist("Spotify", "Repetida", ["id1", "id2"])
        self.assertEqual(r2[0], True)
        self.assertEqual(r2[1], "pl_new_orphan")
        self.assertEqual(svc_b.create_playlist.await_count, 1)
        self.assertEqual(added_targets, [("pl_new_orphan", ["id2"])])

    def test_bug10_home_view_recovers_after_will_unmount_and_did_mount(self) -> None:
        from core.state import AppState
        from ui.views.home_view import HomeView

        player = MagicMock()
        player.queue = SimpleNamespace(current=None)
        player.state = "stopped"
        state = AppState(service=None)
        home = HomeView(MagicMock(width=1280.0, height=800.0), state, player_bar=player)
        self.assertFalse(home._disposed)
        self.assertIs(home._subscribed_player, player)

        # Simular navegación fuera de Inicio y regreso
        home.will_unmount()
        self.assertTrue(home._disposed)
        self.assertIsNone(home._subscribed_player)

        home.did_mount()
        self.assertFalse(home._disposed)
        self.assertIs(home._subscribed_player, player)
        home.dispose()

    def test_bug68_sync_platform_ui_does_not_crash_with_unmounted_sidebar(self) -> None:
        from core.state import AppState
        from ui.shell.main_ui import PlaylistManagerUI

        def _unmounted_update():
            raise RuntimeError("Control must be added to the page first.")

        fake_ui = SimpleNamespace(
            page=SimpleNamespace(width=1280, height=800),
            _catalog_open=False,
            _url_mode=False,
            _playlist_section=SimpleNamespace(visible=True, update=_unmounted_update),
            _playlist_divider=SimpleNamespace(visible=True, update=_unmounted_update),
            _empty_hint_text=SimpleNamespace(value="", update=_unmounted_update),
            _dst_dd=SimpleNamespace(border=None, _last_border_key=None),
        )
        st = AppState(service=None)
        st.source = "Archivo Local"
        # No debe lanzar RuntimeError aunque _playlist_section/_playlist_divider no estén montados
        PlaylistManagerUI._sync_platform_ui(fake_ui, st, is_local_src=True)
        self.assertFalse(fake_ui._playlist_section.visible)
        self.assertFalse(fake_ui._playlist_divider.visible)


class TestBug11_12_25FileHandling(_IsolatedConfigTestCase):
    def test_bug11_flac_can_clear_empty_field_without_failing(self) -> None:
        from engine.audio_metadata import read_audio_metadata, write_audio_metadata
        from tests.test_audio_extensions import _flac_bytes

        flac_path = self.cfg_dir / "sample.flac"
        flac_path.write_bytes(_flac_bytes(10))

        ok1 = write_audio_metadata(
            str(flac_path),
            {"title": "Track One", "artist": "Artist One", "album": "Old Album", "genre": "Rock"},
        )
        self.assertTrue(ok1)
        meta1 = read_audio_metadata(str(flac_path))
        self.assertEqual(meta1.get("album"), "Old Album")
        self.assertEqual(meta1.get("genre"), "Rock")

        # Vaciar "album" y "genre" con clear_empty=True no debe fallar por list.pop(key, None)
        ok2 = write_audio_metadata(
            str(flac_path),
            {"title": "Track One", "artist": "Artist One", "album": "", "genre": ""},
            clear_empty=True,
        )
        self.assertTrue(ok2)
        meta2 = read_audio_metadata(str(flac_path))
        self.assertEqual(meta2.get("album", ""), "")
        self.assertEqual(meta2.get("genre", ""), "")
        self.assertEqual(meta2.get("title"), "Track One")

    def test_bug12_download_dir_with_dot_is_not_truncated_to_parent(self) -> None:
        from engine.download_paths import resolve_download_dir

        acdc_dir = self.cfg_dir / "AC.DC"
        vol2_dir = self.cfg_dir / "Vol. 2"
        vol2_dir.mkdir()
        existing_file = self.cfg_dir / "song.mp3"
        existing_file.write_bytes(b"ID3")

        self.assertEqual(resolve_download_dir(acdc_dir, create=False), acdc_dir)
        self.assertEqual(resolve_download_dir(vol2_dir, create=False), vol2_dir)
        self.assertEqual(resolve_download_dir(existing_file, create=False), self.cfg_dir)

    def test_bug25_large_folder_prioritizes_most_recent_and_reports_truncation(self) -> None:
        import os
        from engine.parsers import list_audio_files, scan_audio_folder

        folder = self.cfg_dir / "big_music"
        sub_a = folder / "a_old"
        sub_b = folder / "z_new"
        sub_a.mkdir(parents=True)
        sub_b.mkdir(parents=True)

        # Crear 5 archivos antiguos en a_old y 2 más recientes en z_new
        for i in range(5):
            p = sub_a / f"old_{i}.mp3"
            p.write_bytes(b"ID3")
            os.utime(p, (1_600_000_000 + i, 1_600_000_000 + i))
        newest_paths = []
        for i in range(2):
            p = sub_b / f"new_{i}.mp3"
            p.write_bytes(b"ID3")
            os.utime(p, (1_700_000_000 + i, 1_700_000_000 + i))
            newest_paths.append(str(p))

        # Con limit=3 debe conservar los 2 archivos más recientes de z_new (no cortar antes de verlos)
        picked = list_audio_files(folder, limit=3)
        self.assertEqual(len(picked), 3)
        self.assertEqual(picked[0], newest_paths[1])
        self.assertEqual(picked[1], newest_paths[0])

        # scan_audio_folder informa truncamiento cuando hay más archivos que limit
        stats: dict = {}
        tracks = scan_audio_folder(folder, limit=3, stats_out=stats)
        self.assertEqual(len(tracks), 3)
        self.assertTrue(stats.get("truncated"))
        self.assertEqual(stats.get("total"), 7)
        self.assertEqual(stats.get("shown"), 3)


class TestBug13AlbumsPerformance(_IsolatedConfigTestCase):
    async def test_bug13_catalog_mounts_in_batches_reuses_cards_and_debounces_search(self) -> None:
        import asyncio
        from core.library_catalog import CatalogGroup, LibraryCatalog
        from services.library_state import LibraryState
        from ui.views.library_catalog_view import ALBUMS_TAB_KEY, build_catalog_sectioned_rows
        from ui.views.library_view import LibraryView

        # 1) build_catalog_sectioned_rows reutiliza tarjetas ya creadas vía card_cache
        groups = [
            CatalogGroup(
                kind="albums",
                key=f"alb_{i}",
                label=f"Album {i:03d}",
                subtitle=f"Artist {i}",
                tracks=[],
                cover_urls=[],
            )
            for i in range(60)
        ]
        cache: dict = {}
        rows1, _, _ = build_catalog_sectioned_rows(
            groups, cols=5, art_box=148, use_letter_headers=False, on_open=lambda _g: None, card_cache=cache
        )
        rows2, _, _ = build_catalog_sectioned_rows(
            groups, cols=5, art_box=148, use_letter_headers=False, on_open=lambda _g: None, card_cache=cache
        )
        self.assertIs(rows1[0].content.controls[0], rows2[0].content.controls[0])

        # 2) _refresh_catalog monta por tandas cuando hay muchas filas (no todas de golpe)
        page = MagicMock()
        page.width = 1280
        page.height = 800
        page.overlay = []
        page.services = []
        lv = LibraryView(page, LibraryState(service=None), service=None)
        lv._catalog = LibraryCatalog(artists=[], albums=groups, genres=[], years=[], total_tracks=60)
        lv._catalog_dirty = False
        lv._platform = ALBUMS_TAB_KEY
        lv._refresh()
        batch_task = getattr(lv, "_catalog_batch_task", None)
        self.assertIsNotNone(batch_task)
        self.assertEqual(len(lv._catalog_list.controls), 8)
        await batch_task
        # 60 álbumes a 6 cols (width=1280) = 10 filas + 1 cabecera de letra 'A' = 11 controles
        self.assertEqual(len(lv._catalog_list.controls), 11)

        # 3) _on_search_change aplica debounce (~250 ms) en vez de refrescar en cada tecla
        refresh_calls = 0
        orig_refresh = lv._refresh

        def _count_refresh():
            nonlocal refresh_calls
            refresh_calls += 1
            orig_refresh()

        lv._refresh = _count_refresh
        lv._on_search_change(SimpleNamespace(control=SimpleNamespace(value="A")))
        lv._on_search_change(SimpleNamespace(control=SimpleNamespace(value="Al")))
        lv._on_search_change(SimpleNamespace(control=SimpleNamespace(value="Album 001")))
        self.assertEqual(refresh_calls, 0)
        await asyncio.sleep(0.32)
        self.assertEqual(refresh_calls, 1)

    async def test_bug13_700_albums_first_mount_and_first_search_build_lazily_under_200ms(self) -> None:
        import time
        from core.library_catalog import CatalogGroup, LibraryCatalog
        from services.library_state import LibraryState
        from ui.views.library_catalog_view import ALBUMS_TAB_KEY
        from ui.views.library_view import LibraryView

        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        groups = [
            CatalogGroup(
                kind="albums",
                key=f"alb_{i}",
                label=f"{letters[i % 26]} Album {i:04d}",
                subtitle=f"Artist {i}",
                tracks=[],
                cover_urls=[f"https://example.invalid/cover_{i}.jpg"],
            )
            for i in range(700)
        ]
        page = MagicMock()
        page.width = 1280
        page.height = 800
        page.overlay = []
        page.services = []
        lv = LibraryView(page, LibraryState(service=None), service=None)
        lv._catalog = LibraryCatalog(artists=[], albums=groups, genres=[], years=[], total_tracks=700)
        lv._catalog_dirty = False
        lv._platform = ALBUMS_TAB_KEY

        # 1) Primer montaje: NO debe construir las 700 tarjetas síncronamente y debe quedar < 200 ms
        t0 = time.perf_counter()
        lv._refresh()
        mount_ms = (time.perf_counter() - t0) * 1000.0
        self.assertLess(mount_ms, 200.0, f"Primer montaje tardó {mount_ms:.1f} ms")
        self.assertLess(len(lv._catalog_card_cache), 100)
        batch_task = lv._catalog_batch_task
        self.assertIsNotNone(batch_task)
        batch_task.cancel()

        # 2) Primera búsqueda amplia (con caché fría) tampoco debe bloquear >= 200 ms ni construir todo de golpe
        lv._catalog_card_cache.clear()
        lv._search_query = "Album"
        t1 = time.perf_counter()
        lv._refresh()
        search_ms = (time.perf_counter() - t1) * 1000.0
        self.assertLess(search_ms, 200.0, f"Primera búsqueda tardó {search_ms:.1f} ms")
        self.assertLess(len(lv._catalog_card_cache), 100)
        batch_task2 = lv._catalog_batch_task
        self.assertIsNotNone(batch_task2)
        await batch_task2
        self.assertEqual(len(lv._catalog_card_cache), 700)


class TestBug19_38_39_40_49_66SharedBackend(_IsolatedConfigTestCase):
    def test_bug19_corrupt_jobs_sqlite_is_quarantined_and_recreated(self) -> None:
        from core.jobs import JobJournal

        db_path = self.cfg_dir / "jobs.sqlite3"
        db_path.write_bytes(b"NOT A VALID SQLITE DATABASE!!!")
        journal = JobJournal(db_path)

        job_id = journal.create("download", {"track": "test"})
        state, payload = journal.get(job_id)
        self.assertEqual(state, "pending")
        self.assertEqual(payload, {"track": "test"})
        backups = list(self.cfg_dir.glob("jobs.sqlite3.corrupt.*"))
        self.assertEqual(len(backups), 1)

    def test_bug19_transient_lock_preserves_jobs_and_failed_backup_does_not_delete(self) -> None:
        import sqlite3
        from core.jobs import JobJournal

        db_path = self.cfg_dir / "jobs.sqlite3"
        journal = JobJournal(db_path)
        job_id = journal.create("download", {"track": "keep-me"})

        # 1) Un bloqueo puntual ("database is locked") NO debe apartar ni vaciar la base sana
        real_connect = sqlite3.connect
        locked_conn = MagicMock()
        locked_conn.execute.side_effect = sqlite3.OperationalError("database is locked")
        locked_conn.__enter__.return_value = locked_conn
        locked_conn.__exit__.return_value = False

        with patch("core.jobs.sqlite3.connect", return_value=locked_conn):
            with self.assertRaises(sqlite3.OperationalError):
                journal.get(job_id)

        self.assertEqual(list(self.cfg_dir.glob("jobs.sqlite3.corrupt.*")), [])
        state, payload = journal.get(job_id)
        self.assertEqual((state, payload), ("pending", {"track": "keep-me"}))

        # 2) Si el archivo está dañado pero no se puede respaldar, NO se borra y se propaga el error
        corrupt_path = self.cfg_dir / "corrupt_unmovable.sqlite3"
        corrupt_path.write_bytes(b"NOT A VALID SQLITE DATABASE!!!")
        corrupt_journal = JobJournal(corrupt_path)
        with patch("core.jobs.os.replace", side_effect=PermissionError("cannot move")):
            with self.assertRaises(OSError):
                corrupt_journal.create("download", {"track": "x"})
        self.assertTrue(corrupt_path.exists())
        self.assertEqual(corrupt_path.read_bytes(), b"NOT A VALID SQLITE DATABASE!!!")

    def test_bug38_transient_youtube_error_does_not_set_auth_error(self) -> None:
        from services.platforms.youtube import YouTubeClient

        client = YouTubeClient()
        client._ytm = MagicMock()
        client._ytm.get_playlist.side_effect = TimeoutError("network hiccup")
        client.auth_error = ""

        with self.assertRaises(TimeoutError):
            client._read_youtube_playlist("PL123")
        self.assertEqual(client.auth_error, "")

        with patch.object(client, "_search_anon_first", side_effect=ConnectionError("offline")):
            with self.assertRaises(ConnectionError):
                client._yt_search_candidates_sync("daft punk")
        self.assertEqual(client.auth_error, "")

        with patch.object(client, "_search_anon_first", side_effect=ConnectionError("offline")):
            with self.assertRaises(ConnectionError):
                client._yt_search_catalog_sync("daft punk", "songs")
        self.assertEqual(client.auth_error, "")

    def test_bug39_empty_apple_playlist_returns_empty_without_404(self) -> None:
        from services.platforms.apple import AppleClient

        http = MagicMock()
        client = AppleClient(http)
        client._am_headers = {"Authorization": "Bearer x", "media-user-token": "y"}

        info_resp = MagicMock(is_success=True, status_code=200)
        info_resp.json.return_value = {
            "data": [{
                "id": "p.empty",
                "attributes": {"name": "Empty Apple", "canEdit": True},
                "relationships": {"tracks": {"data": []}},
            }]
        }

        def _fake_am_request(method, url, **kwargs):
            if url.endswith("/tracks"):
                raise AssertionError("No debe pedir /tracks (da 404) cuando la playlist ya viene vacía")
            return info_resp

        with patch.object(client, "_am_request", side_effect=_fake_am_request):
            meta, tracks = client._sync_fetch_apple("p.empty", None)
        self.assertEqual(meta.name, "Empty Apple")
        self.assertEqual(tracks, [])
        self.assertTrue(meta.read_complete)

    def test_bug40_and_66_null_apple_artwork_null_spotify_item_and_primary_genre(self) -> None:
        from services.platforms.apple import AppleClient
        from services.platforms.spotify import SpotifyClient

        # #40a: Apple artwork=None no rompe _apple_track_from_item
        tr_am = AppleClient._apple_track_from_item({
            "id": "am1",
            "attributes": {
                "name": "No Cover",
                "artistName": "Artist",
                "albumName": "Album",
                "durationInMillis": None,
                "artwork": None,
            },
        })
        self.assertEqual(tr_am.id, "am1")
        self.assertEqual(tr_am.img_url, "")

        # #40b: Spotify item=None / data=None / profile=None no rompe _sp_pick_best_item
        sp = SpotifyClient()
        best, comb, tit, art = sp._sp_pick_best_item(
            [
                None,
                {"item": None},
                {"item": {"data": None}},
                {
                    "item": {
                        "data": {
                            "id": "sp_ok",
                            "name": "One More Time",
                            "artists": {"items": [{"profile": None}, {"profile": {"name": "Daft Punk"}}]},
                            "duration": {"totalMilliseconds": 320000},
                            "explicit": False,
                        }
                    }
                },
            ],
            "One More Time",
            "Daft Punk",
            local_duration_ms=320000,
        )
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "sp_ok")

        # #66: Spotify conserva primaryGenre aunque no venga el campo "genres"
        sp._sp_cfg = SimpleNamespace(client=MagicMock())
        fake_pl = SimpleNamespace(
            get_playlist_info=MagicMock(return_value={
                "data": {
                    "playlistV2": {
                        "name": "Genre Mix",
                        "description": "",
                        "ownerV2": {"data": {"username": "u1"}},
                        "content": {
                            "totalCount": 1,
                            "items": [{
                                "uid": "u1",
                                "itemV2": {
                                    "data": {
                                        "__typename": "Track",
                                        "uri": "spotify:track:sp_g1",
                                        "name": "Track G",
                                        "primaryGenre": "Indie Rock",
                                        "artists": {"items": [{"profile": {"name": "Band"}}]},
                                        "albumOfTrack": {"name": "Alb", "coverArt": {"sources": []}},
                                        "trackDuration": {"totalMilliseconds": 180000},
                                    }
                                },
                            }],
                        },
                    }
                }
            })
        )
        with patch.object(sp, "_make_public_playlist", return_value=fake_pl):
            _meta, tracks = sp._sync_fetch_spotify("pl_genre", None)
        self.assertEqual(len(tracks), 1)
        self.assertEqual(tracks[0].genre, "Indie Rock")

    async def test_bug49_clear_search_cache_clears_memory_and_disk(self) -> None:
        from unittest.mock import AsyncMock
        from core.models import SearchResult
        from services.api_service import MusicApiService
        from services.circuit_breaker import CircuitBreaker
        from ui.views import config_storage

        cache_file = self.cfg_dir / "search_cache.json"
        cbs = {p: CircuitBreaker(p) for p in ("YouTube Music", "Apple Music", "Spotify")}
        with patch("services.api_service.SEARCH_CACHE_JSON", cache_file), \
             patch("ui.views.config_storage.SEARCH_CACHE_JSON", cache_file):
            svc = MusicApiService(cbs)
            svc._search_cache["v3:Spotify|||song|||art"] = SearchResult("id1", False)
            svc.save_search_cache()
            self.assertTrue(cache_file.is_file())
            self.assertEqual(len(svc._search_cache), 1)

            view = SimpleNamespace(
                _page_ref=MagicMock(),
                _service=svc,
                _auth_manager=None,
                _ask_confirm=AsyncMock(return_value=True),
                _schedule_probe=MagicMock(),
                _resolve_service=lambda: svc,
            )
            with patch("ui.views.config_storage.notify"):
                await config_storage._on_clear_search_cache(view)

            self.assertFalse(cache_file.is_file())
            self.assertEqual(svc._search_cache, {})
            # Guardar de nuevo no debe resucitar la entrada borrada
            svc.save_search_cache()
            self.assertEqual(svc._load_search_cache(), {})


class TestBug46_55_56_57AppLifecycleAndShell(_IsolatedConfigTestCase):
    async def test_bug46_hard_cleanup_sets_shutdown_event_and_arms_exit_even_on_early_error(self) -> None:
        import asyncio
        import app

        shutdown_event = asyncio.Event()
        armed: list[bool] = []
        closed_sessions = False

        def _arm_exit() -> None:
            armed.append(True)

        def _cleanup_sessions() -> None:
            nonlocal closed_sessions
            closed_sessions = True

        fake_app = SimpleNamespace(
            library_state=SimpleNamespace(
                cancel_pending=MagicMock(side_effect=RuntimeError("boom early")),
                forget_local_index=MagicMock(),
            ),
            player_bar=None,
            stop=MagicMock(),
        )
        fake_state = SimpleNamespace(
            insights=SimpleNamespace(recorder=SimpleNamespace(close=MagicMock(side_effect=OSError("db locked")))),
            cb={},
            cancel_lazy_scan=MagicMock(),
        )
        fake_auth = SimpleNamespace(_reload_task=None)
        fake_service = SimpleNamespace(cleanup_sessions=_cleanup_sessions)
        fake_page = SimpleNamespace(services=[], window=None)

        await app.run_hard_cleanup(
            fake_app,
            fake_state,
            fake_auth,
            fake_service,
            page=fake_page,
            shutdown_event=shutdown_event,
            shutdown_once=[False],
            on_android=False,
            pending_tasks=[],
            background_jobs=None,
            arm_force_exit=_arm_exit,
        )
        self.assertTrue(shutdown_event.is_set())
        self.assertTrue(armed)
        self.assertTrue(closed_sessions)

    async def test_bug55_windows_shortcut_status_runs_off_ui_thread(self) -> None:
        import asyncio
        import threading
        from services import desktop_integration
        from ui.setup import onboarding

        ui_loop = asyncio.get_running_loop()
        ui_tid = threading.get_ident()
        call_tids: list[int] = []
        done = asyncio.Event()

        def _fake_status():
            call_tids.append(threading.get_ident())
            ui_loop.call_soon_threadsafe(done.set)
            return SimpleNamespace(supported=True, installed=False, is_current=False)

        fake_env = SimpleNamespace(
            os_name="windows",
            is_frozen=True,
            is_windows_installer=False,
            is_windows_portable=True,
            is_appimage=False,
            is_macos_bundle=False,
        )
        view = SimpleNamespace(_page_ref=MagicMock())
        with patch.object(desktop_integration, "get_runtime_environment", return_value=fake_env), \
             patch.object(desktop_integration, "get_shortcut_status", side_effect=_fake_status):
            onboarding._step_system(view)
            await asyncio.wait_for(done.wait(), timeout=2.0)

        self.assertEqual(len(call_tids), 1)
        self.assertNotEqual(call_tids[0], ui_tid)

    async def test_bug56_rate_limit_countdown_cancels_previous_task(self) -> None:
        import asyncio
        from ui.shell.main_ui import PlaylistManagerUI

        banner_text = ft.Text("")
        banner = ft.Container(visible=False, content=ft.Row([ft.Container(), banner_text]))
        fake_ui = SimpleNamespace(
            _rl_banner=banner,
            _dispatch_to_ui_loop=lambda _fn: False,
            _countdown_task=None,
        )
        fake_ui._countdown = lambda plat, secs: PlaylistManagerUI._countdown(fake_ui, plat, secs)

        PlaylistManagerUI._on_circuit_change(fake_ui, "Spotify", True, 30)
        first_task = getattr(fake_ui, "_countdown_task", None)
        self.assertIsNotNone(first_task)

        PlaylistManagerUI._on_circuit_change(fake_ui, "Apple Music", True, 60)
        second_task = getattr(fake_ui, "_countdown_task", None)
        self.assertIsNotNone(second_task)
        self.assertIsNot(first_task, second_task)
        await asyncio.sleep(0)
        self.assertTrue(first_task.cancelled())

        # Al cerrarse el breaker también cancela la cuenta atrás activa
        PlaylistManagerUI._on_circuit_change(fake_ui, "Apple Music", False, 0)
        await asyncio.sleep(0)
        self.assertTrue(second_task.cancelled())

    def test_bug57_single_instance_notifies_existing_window_and_exits_second(self) -> None:
        import threading
        from services.tray_runtime import SingleInstanceGuard

        activated = threading.Event()
        received: list[bool] = []

        first = SingleInstanceGuard(self.cfg_dir)
        self.addCleanup(first.close)
        first.set_on_activate(lambda dl: (received.append(dl), activated.set()))
        self.assertTrue(first.start())

        second = SingleInstanceGuard(self.cfg_dir)
        self.addCleanup(second.close)
        self.assertFalse(second.start(downloads=True))

        self.assertTrue(activated.wait(timeout=2.0))
        self.assertEqual(received, [True])

    def test_bug57_relaunch_waits_for_previous_instance_to_close(self) -> None:
        from threading import Timer
        from services.tray_runtime import SingleInstanceGuard

        old = SingleInstanceGuard(self.cfg_dir)
        self.assertTrue(old.start())
        self.assertFalse(SingleInstanceGuard(self.cfg_dir).start())
        closing = Timer(0.5, old.close)
        closing.start()
        new = SingleInstanceGuard(self.cfg_dir)
        try:
            self.assertTrue(new.start(wait_s=10.0))
        finally:
            closing.join()
            new.close()

    def test_bug57_guard_local_failures_allow_app_to_open(self) -> None:
        import socket
        import sqlite3
        from services.tray_runtime import SingleInstanceGuard

        # 1) Fallo al enlazar el socket UDP local -> no bloquea el arranque
        guard_sock = SingleInstanceGuard(self.cfg_dir / "sock_err")
        self.addCleanup(guard_sock.close)
        with patch.object(socket.socket, "bind", side_effect=OSError("bind blocked")):
            self.assertTrue(guard_sock.start())

        # 2) Fallo de SQLite en claim (ej. base bloqueada/permisos) -> no bloquea el arranque
        guard_db = SingleInstanceGuard(self.cfg_dir / "db_err")
        self.addCleanup(guard_db.close)
        with patch.object(
            guard_db._journal,
            "claim",
            side_effect=sqlite3.OperationalError("database is locked"),
        ):
            self.assertTrue(guard_db.start())

        # 3) Directorio de configuración inválido/no creable (archivo en esa ruta) -> no bloquea el arranque
        not_a_dir = self.cfg_dir / "blocked_path"
        not_a_dir.write_text("file", encoding="utf-8")
        guard_dir = SingleInstanceGuard(not_a_dir)
        self.addCleanup(guard_dir.close)
        self.assertTrue(guard_dir.start())


if __name__ == "__main__":
    unittest.main()
