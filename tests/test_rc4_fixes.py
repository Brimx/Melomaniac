"""Pruebas de regresión para las correcciones de v5.11.0-rc4."""

from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
from core.models import Track


def _make_tracks(n: int, *, platform: str = "Spotify", source_path: str = "") -> list[Track]:
    return [
        Track(
            id=f"tr_{i}",
            name=f"Canción {i}",
            artist=f"Artista {i % 10}",
            album=f"Álbum {i % 5}",
            duration="3:15",
            img_url="",
            platform=platform,
            source_path=source_path,
        )
        for i in range(n)
    ]


def _fake_page(*, width: float = 390.0, height: float = 844.0, android: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        width=width,
        height=height,
        platform=ft.PagePlatform.ANDROID if android else ft.PagePlatform.LINUX,
        window=SimpleNamespace(width=width, height=height, on_event=None),
        overlay=[],
        services=[],
        controls=[],
        update=MagicMock(),
        run_task=lambda fn, *a, **kw: asyncio.get_running_loop().create_task(fn(*a, **kw)),
    )


class TestRc4PerformanceAndOverlays(unittest.TestCase):
    def test_playlist_detail_paginates_on_demand_and_compact_rows_stay_lean(self) -> None:
        from ui.views.playlist_detail_selection import _INITIAL_ROW_BATCH
        from ui.views.playlist_detail_view import PlaylistDetailView

        page = _fake_page(width=390.0, height=844.0, android=True)
        tracks = _make_tracks(125)
        summary = PlaylistSummary(platform="Spotify", id="pl_big", name="Grande", track_count=125)

        async def _loader():
            return None, tracks

        view = PlaylistDetailView(page, summary, service=None, on_back=lambda: None, loader=_loader)
        asyncio.run(view.reload())

        # Solo monta la primera ventana (40) + header + tracks_header + pie «Mostrar más».
        self.assertIsNone(view._batch_task)
        self.assertEqual(view._paged_rendered, _INITIAL_ROW_BATCH)
        self.assertIsNotNone(view._load_more_ctrl)
        self.assertEqual(len(view._row_containers), _INITIAL_ROW_BATCH)

        # Las filas compactas omiten controles ocultos (#, álbum, checkbox fuera de selección)
        # y animaciones hover en el icono de acción, y disparan click sin task de 80ms.
        first_row = view._row_containers[id(tracks[0])]
        self.assertTrue(first_row.ink)
        self.assertIsInstance(first_row.content, ft.Row)
        self.assertNotIn(id(tracks[0]), view._row_checkboxes)
        action_ic = view._action_containers[id(tracks[0])]
        self.assertIsNone(getattr(action_ic, "animate", None))
        self.assertIsNone(getattr(action_ic, "animate_scale", None))
        self.assertIsNone(getattr(action_ic, "on_hover", None))
        # El botón ⋮ en compacto conserva 28×36 (no 48×48) para no abrir hueco visual.
        menu_btn = first_row.content.controls[-1]
        self.assertEqual(menu_btn.content.width, 28)
        self.assertEqual(menu_btn.content.height, 36)

        # Scroll cerca del final carga la siguiente página de 40.
        view._on_list_scroll(SimpleNamespace(pixels=2200.0, max_scroll_extent=2400.0))
        self.assertEqual(view._paged_rendered, _INITIAL_ROW_BATCH * 2)
        self.assertIsNotNone(view._load_more_ctrl)

        # Cargar el resto quita el botón pie.
        view._append_next_page()
        view._append_next_page()
        self.assertEqual(view._paged_rendered, 125)
        self.assertIsNone(view._load_more_ctrl)

    def test_playlist_detail_desktop_preserves_hover_animations_and_tooltips(self) -> None:
        from ui.views.playlist_detail_view import PlaylistDetailView

        page = _fake_page(width=1280.0, height=820.0, android=False)
        tracks = _make_tracks(5)
        summary = PlaylistSummary(platform="Spotify", id="pl_desk", name="Desk", track_count=5)

        async def _loader():
            return None, tracks

        view = PlaylistDetailView(page, summary, service=None, on_back=lambda: None, loader=_loader)
        asyncio.run(view.reload())

        action_ic = view._action_containers[id(tracks[0])]
        self.assertIsNotNone(action_ic.animate)
        self.assertIsNotNone(action_ic.animate_scale)
        self.assertIsNotNone(action_ic.on_hover)
        self.assertTrue(bool(action_ic.tooltip))

    def test_gestion_reorder_clamps_against_load_more_footer(self) -> None:
        from ui.shell.ui_track_list import (
            _INITIAL_LIST_ROW_BATCH,
            _on_reorder_track,
            _sync_list_view,
        )

        tracks = _make_tracks(90)
        moved: list[tuple[str, int]] = []
        lv = ft.ListView()
        ui = SimpleNamespace(
            _list_view=lv,
            state=SimpleNamespace(
                search_query="",
                download_state=None,
                download_done=[],
                tracks=tracks,
                visible_tracks=lambda: tracks,
                toggle_track=lambda _tid: None,
                move_track_to_position=lambda tid, pos: moved.append((tid, pos)),
            ),
            _auto_play_download_ids=set(),
            player_queue=SimpleNamespace(is_open=False),
            player_bar=None,
            page=_fake_page(width=390.0, height=844.0, android=True),
            _on_row_download=lambda _tid: None,
            _on_row_play=lambda _tr: None,
            _on_row_play_next=lambda _tr: None,
            _on_row_enqueue=lambda _tr: None,
            _on_row_add_to_playlist=lambda _tr: None,
            _open_compact_track_menu=lambda _tr, _e=None: None,
            _trigger_shimmer_reload=MagicMock(),
        )
        _sync_list_view(ui, tracks, update_lv=False)
        self.assertEqual(ui._list_rendered_count, _INITIAL_LIST_ROW_BATCH)
        # Intentar arrastrar el botón pie no mueve nada.
        _on_reorder_track(ui, SimpleNamespace(old_index=_INITIAL_LIST_ROW_BATCH, new_index=0))
        self.assertEqual(moved, [])
        # Soltar sobre el pie acota a la última fila montada.
        _on_reorder_track(ui, SimpleNamespace(old_index=0, new_index=_INITIAL_LIST_ROW_BATCH))
        self.assertEqual(moved, [(tracks[0].id, _INITIAL_LIST_ROW_BATCH)])

    def test_now_playing_android_uses_opacity_and_stays_in_overlay(self) -> None:
        from ui.player.scene_lifecycle import _detach_from_overlay, _set_background_host_visible

        host = ft.Container(visible=True, opacity=1.0)
        page = _fake_page(width=390.0, height=844.0, android=True)
        page._ui_scale_host = host
        scene = SimpleNamespace(
            _page_ref=page,
            visible=True,
            _safe_update=MagicMock(),
            _safe_page_update=MagicMock(),
        )
        page.overlay.append(scene)

        _set_background_host_visible(scene, False)
        self.assertTrue(host.visible)
        self.assertEqual(host.opacity, 0.0)

        _set_background_host_visible(scene, True)
        self.assertTrue(host.visible)
        self.assertEqual(host.opacity, 1.0)

        _detach_from_overlay(scene)
        self.assertFalse(scene.visible)
        self.assertIn(scene, page.overlay)
        scene._safe_update.assert_called_once()
        scene._safe_page_update.assert_not_called()

    def test_context_menu_ignores_services_and_closed_modals_without_page_update(self) -> None:
        from ui.components.context_menu import ContextMenuAction, show_context_menu

        page = _fake_page(width=390.0, height=844.0, android=True)
        host = ft.Container(visible=False, left=0, top=0, right=0, bottom=0)
        host.update = MagicMock()
        page._context_menu_host = host
        picker = ft.FilePicker()
        closed_snack = ft.SnackBar(content=ft.Text("ok"), open=False)
        page.overlay.extend([host, picker, closed_snack])

        show_context_menu(
            page,
            [ContextMenuAction("Acción", on_click=lambda: None)],
            title="Menú",
        )
        host.update.assert_called_once()
        page.update.assert_not_called()


class TestRc4DownloadsNoAutoPause(unittest.TestCase):
    def test_single_and_playlist_download_errors_mark_failed_without_pausing_queue(self) -> None:
        from core.download_flow import DownloadRunner
        from core.jobs import JobJournal
        from core.state import AppState
        from engine.downloader import DownloadResult

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            journal = JobJournal(tmp_path / "jobs.sqlite3")
            dest = tmp_path / "dest"
            dest.mkdir()
            tracks = _make_tracks(2, platform="Spotify")

            state = AppState(MagicMock())
            state._download_journal = journal
            flow = DownloadRunner(state)

            def _fail_after_resolve(track, *_args, on_resolved=None, **_kwargs):
                if on_resolved is not None:
                    on_resolved(f"vid_{track.id}")
                if track.id == "tr_0":
                    return DownloadResult(ok=False, error="HTTP Error 403: Forbidden")
                raise RuntimeError("Fallo inesperado en extractor")

            async def _run():
                with (
                    patch("engine.downloader.download_audio", side_effect=_fail_after_resolve),
                    patch("services.settings_store.get_download_quality", return_value="high"),
                    patch("core.download_flow.build_lyrics_download_options", return_value={}),
                    patch("services.audio_extensions.has_download_extension", return_value=False),
                ):
                    await flow.download_tracks(
                        tracks,
                        destination_dir=str(dest),
                        audio_format="m4a",
                        playlist_name="PL",
                    )

            asyncio.run(_run())
            self.assertFalse(state.download_paused)
            self.assertEqual(state._download_pending_tracks, [])
            self.assertEqual([it["status"] for it in state.download_items], ["failed", "failed"])
            self.assertEqual(len(state.download_failed), 2)
            self.assertEqual(journal.recoverable("download"), [])

    def test_explicit_pause_still_marks_paused(self) -> None:
        from core.download_flow import _run_durable_download
        from core.jobs import JobJournal
        from engine.downloader import DOWNLOAD_PAUSED, DownloadResult

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            journal = JobJournal(tmp_path / "jobs.sqlite3")
            job_id = journal.create("download", {})
            pause = threading.Event()

            def _paused_dl(*_args, on_resolved=None, **_kwargs):
                if on_resolved is not None:
                    on_resolved("abc123")
                pause.set()
                return DownloadResult(ok=False, error="Pausada", code=DOWNLOAD_PAUSED)

            res = _run_durable_download(
                journal,
                job_id,
                _make_tracks(1)[0],
                tmp_path / "dest",
                _paused_dl,
                pause,
                threading.Event(),
                audio_format="m4a",
                skip_existing=False,
            )
            self.assertEqual(res.code, DOWNLOAD_PAUSED)
            self.assertEqual(journal.get(job_id)[0], "paused")


class TestRc4PlaylistMenuOptionA(unittest.TestCase):
    def test_more_menu_hides_repair_and_covers_without_disk_scan(self) -> None:
        from core.i18n import t
        from ui.views.playlist_detail_view import PlaylistDetailView

        page = _fake_page(width=390.0, height=844.0, android=True)
        tracks = _make_tracks(5, source_path="/ruta/inexistente/song.mp3")
        summary = PlaylistSummary(platform="Spotify", id="pl_rem", name="Remota", track_count=5)

        async def _loader():
            return None, tracks

        view = PlaylistDetailView(page, summary, service=None, on_back=lambda: None, loader=_loader)
        asyncio.run(view.reload())

        with patch.object(view, "_has_disk_file", side_effect=AssertionError("No debe escanear disco en ⋮")):
            actions = view._detail_more_actions()

        labels = [a.label for a in actions]
        self.assertNotIn(t("playlist_detail.btn.repair_tags"), labels)
        self.assertNotIn(t("playlist_detail.btn.find_covers"), labels)

        # Cuando el mapa precalculado marca una pista en disco, sí aparecen ambas acciones.
        view._has_file_by_id[id(tracks[0])] = True
        with patch.object(view, "_has_disk_file", side_effect=AssertionError("No debe escanear disco en ⋮")):
            actions_disk = view._detail_more_actions()
        labels_disk = [a.label for a in actions_disk]
        self.assertIn(t("playlist_detail.btn.repair_tags"), labels_disk)
        self.assertIn(t("playlist_detail.btn.find_covers"), labels_disk)


class TestRc4SignOutClearsLibrarySection(unittest.TestCase):
    def test_sign_out_clears_platform_snapshot_and_hides_tab_preserving_local(self) -> None:
        from core import library_store
        from services import settings_store
        from services.library_state import LibraryState, visible_library_sources
        from ui.views import config_connections

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            lib_file = tmp_path / "library_playlists.json"
            settings_file = tmp_path / "settings.json"
            with (
                patch.object(library_store, "LIBRARY_JSON", lib_file),
                patch.object(library_store, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
                patch.object(settings_store, "SETTINGS_JSON", settings_file),
                patch.object(settings_store, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
            ):
                sp_snap = LibrarySnapshot(
                    platform="Spotify",
                    synced_at="2026-12-26T10:00:00Z",
                    items=[PlaylistSummary(platform="Spotify", id="sp1", name="Mix")],
                    state=LibraryLoadState.READY,
                    account_ref="acc_sp",
                )
                yt_snap = LibrarySnapshot(
                    platform="YouTube Music",
                    synced_at="2026-12-26T10:00:00Z",
                    items=[PlaylistSummary(platform="YouTube Music", id="yt1", name="YT")],
                    state=LibraryLoadState.READY,
                    account_ref="acc_yt",
                )
                library_store.save_library({"Spotify": sp_snap, "YouTube Music": yt_snap})

                lib_state = LibraryState(service=None)
                notified_lib = []
                lib_state.subscribe(lambda: notified_lib.append(True))

                app_state = SimpleNamespace(
                    auth_session_ok={"Spotify": True, "YouTube Music": True, "Apple Music": False},
                    auth_session_hint={"Spotify": "ok", "YouTube Music": "ok", "Apple Music": ""},
                    notify=MagicMock(),
                )
                self.assertEqual(
                    visible_library_sources(app_state, lib_state),
                    ["Spotify", "YouTube Music", LOCAL_LIBRARY_LABEL],
                )

                # Cerrar sesión de Spotify desde Config → Conexiones
                view = SimpleNamespace(
                    _page_ref=_fake_page(),
                    _library_state=lib_state,
                    _resolve_service=lambda: SimpleNamespace(sign_out=MagicMock(), _clients={}),
                    _auth_manager=SimpleNamespace(state=app_state),
                    _provider_status={},
                    _apply_provider_status_ui=MagicMock(),
                )
                with (
                    patch("services.authentication.clear_platform_credentials"),
                    patch("ui.views.config_connections.browser_session.clear_cache"),
                    patch("ui.views.config_connections.notify"),
                    patch("ui.views.config_connections.safe_update"),
                ):
                    asyncio.run(config_connections._sign_out_platform_async(view, "Spotify", clear_cache=True))

                # Snapshot remoto de Spotify limpio en memoria y en disco; YouTube intacto; Local visible.
                self.assertEqual(lib_state.get_playlists("Spotify"), [])
                self.assertEqual(len(lib_state.get_playlists("YouTube Music")), 1)
                self.assertTrue(notified_lib)
                app_state.notify.assert_called_once()
                self.assertEqual(
                    visible_library_sources(app_state, lib_state),
                    ["YouTube Music", LOCAL_LIBRARY_LABEL],
                )

                # Al reiniciar (recargar desde disco), Spotify sigue ausente.
                reloaded = library_store.load_library()
                self.assertEqual(reloaded["Spotify"].items, [])
                self.assertEqual(len(reloaded["YouTube Music"].items), 1)
                raw = json.loads(lib_file.read_text(encoding="utf-8"))
                self.assertNotIn("Spotify", raw.get("sources", {}))
                self.assertNotIn("Spotify", raw.get("accounts", {}))

    def test_apple_sign_out_clears_env_playlist_cache_verify_and_blocks_private_fetch(self) -> None:
        from core import library_store
        from core.models import PlaylistMeta
        from services import api_service, authentication, playlist_cache, settings_store
        from services.authentication import AuthFailureCode, PreFlightResult
        from services.library_state import LibraryState, visible_library_sources
        from ui.views import config_connections

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env_file = tmp_path / ".env"
            lib_file = tmp_path / "library_playlists.json"
            settings_file = tmp_path / "settings.json"
            cache_dir = tmp_path / "playlist_cache"
            detail_dir = tmp_path / "library_details"

            with (
                patch.object(authentication, "CONFIG_DIR", tmp_path),
                patch.object(authentication, "ENV_FILE", env_file),
                patch.object(library_store, "LIBRARY_JSON", lib_file),
                patch.object(library_store, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
                patch.object(settings_store, "SETTINGS_JSON", settings_file),
                patch.object(settings_store, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
                patch.object(playlist_cache, "CACHE_DIR", cache_dir),
                patch.object(playlist_cache, "LIBRARY_DETAIL_DIR", detail_dir),
                patch.object(playlist_cache, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
            ):
                # 1) Escribir credenciales Apple en .env y borrarlas con clear_platform_credentials
                authentication.write_env_values({
                    "APPLE_AUTH_BEARER": "Bearer fake-jwt",
                    "APPLE_MUSIC_USER_TOKEN": "fake-mut-token",
                })
                self.assertEqual(authentication.read_env_values()["APPLE_MUSIC_USER_TOKEN"], "fake-mut-token")
                authentication.clear_platform_credentials("Apple Music")
                self.assertFalse(env_file.exists())
                self.assertEqual(authentication.read_env_values()["APPLE_MUSIC_USER_TOKEN"], "")
                self.assertEqual(authentication.read_env_values()["APPLE_AUTH_BEARER"], "")

                # 2) Simular caché antiguo de rc3 (library_playlists.json + playlist_cache + library_details)
                am_snap = LibrarySnapshot(
                    platform="Apple Music",
                    synced_at="2026-12-26T10:00:00Z",
                    items=[PlaylistSummary(platform="Apple Music", id="p.priv1", name="Privada")],
                    state=LibraryLoadState.READY,
                    account_ref="acc_am",
                )
                library_store.save_library({"Apple Music": am_snap})
                tr = _make_tracks(1, platform="Apple Music")[0]
                meta = PlaylistMeta(name="Privada", source_total=1, read_complete=True)
                playlist_cache.save("Apple Music", "p.priv1", meta, [tr])
                playlist_cache.save("Apple Music", "p.priv1", meta, [tr], account_ref="acc_am")
                playlist_cache.save("Spotify", "sp1", meta, _make_tracks(1, platform="Spotify"))

                # Arrancar con la sesión cerrada conserva la caché («Solo cerrar sesión»);
                # «Cerrar y borrar caché» es lo que purga todo lo de Apple.
                settings_store.set_platform_signed_out("Apple Music", True)
                lib_state = LibraryState(service=None)
                self.assertIsNotNone(playlist_cache.load("Apple Music", "p.priv1"))
                lib_state.clear_platform_snapshot("Apple Music")
                self.assertEqual(lib_state.get_playlists("Apple Music"), [])
                self.assertIsNone(playlist_cache.load("Apple Music", "p.priv1"))
                self.assertIsNone(playlist_cache.load("Apple Music", "p.priv1", account_ref="acc_am"))
                # Spotify en caché no se toca
                self.assertIsNotNone(playlist_cache.load("Spotify", "sp1"))

                # 3) Pulsar «Verificar» con NO_CREDENTIALS conserva signed_out=True y limpia snapshot huérfano
                library_store.save_library({"Apple Music": am_snap})
                lib_state._snapshots["Apple Music"] = am_snap
                no_cred_res = PreFlightResult("Apple Music")
                no_cred_res.ok = False
                no_cred_res.expired = True
                no_cred_res.code = AuthFailureCode.NO_CREDENTIALS
                no_cred_res.error = "Sin sesión"

                app_state = SimpleNamespace(
                    auth_session_ok={"Apple Music": False},
                    auth_no_credentials={"Apple Music": True},
                    auth_session_hint={"Apple Music": ""},
                    notify=MagicMock(),
                )
                # Con caché la pestaña sigue visible; «Verificar» sin credenciales la limpia.
                self.assertEqual(
                    visible_library_sources(app_state, lib_state), ["Apple Music", LOCAL_LIBRARY_LABEL]
                )

                auth_mgr = SimpleNamespace(
                    state=app_state,
                    check_sessions=MagicMock(side_effect=lambda _p: asyncio.sleep(0, result=[no_cred_res])),
                    ingest_preflight_results=MagicMock(),
                )
                cfg_view = SimpleNamespace(
                    _page_ref=_fake_page(),
                    _provider_ui={},
                    _provider_status={},
                    _apply_provider_status_ui=MagicMock(),
                    _auth_manager=auth_mgr,
                    _library_state=lib_state,
                    _resolve_service=lambda: None,
                )
                with (
                    patch("ui.views.config_connections.browser_session.clear_cache"),
                    patch("ui.views.config_connections.notify"),
                    patch("ui.views.config_connections.safe_update"),
                ):
                    asyncio.run(config_connections._verify_platform_async(cfg_view, "Apple Music"))

                self.assertTrue(settings_store.is_platform_signed_out("Apple Music"))
                self.assertEqual(lib_state.get_playlists("Apple Music"), [])

                # 4) fetch_playlist no sirve playlist privada de Apple desde caché si no hay sesión
                playlist_cache.save("Apple Music", "p.priv1", meta, [tr])
                svc = api_service.MusicApiService({"Apple Music": MagicMock(check_or_raise=lambda: None)})
                fake_client = SimpleNamespace(
                    _am_headers={},
                    library_session=object(),
                    fetch_playlist=MagicMock(side_effect=RuntimeError("requiere sesión")),
                )
                svc._clients.data["Apple Music"] = fake_client
                with self.assertRaises(RuntimeError):
                    asyncio.run(svc.fetch_playlist("Apple Music", "p.priv1"))

    def test_flow_keeps_loading_skeleton_until_online_radio_arrives_when_local_empty(self) -> None:
        from ui.components.skeletons import FlowSkeletonCard
        from ui.views.flow_view import FlowView

        page = _fake_page(width=390.0, height=844.0, android=True)
        state = SimpleNamespace(service=MagicMock(), insights=MagicMock())
        view = FlowView(
            page,
            state,
            player_bar=MagicMock(),
            on_artist=lambda *_a: None,
            on_album=lambda *_a: None,
            on_listening=lambda: None,
            on_statistics=lambda: None,
        )
        view._show_loading_skeleton(update=False)
        self.assertIsInstance(view._status.content, FlowSkeletonCard)

        empty_res = SimpleNamespace(
            songs=[], rotation=[], new_releases=[], artists=[], albums=[],
            profile=SimpleNamespace(affinities=[]),
        )
        song = _make_tracks(1)[0]
        rec = SimpleNamespace(track=song, reason="radio", score=1.0, seeds=())
        full_res = SimpleNamespace(
            songs=[rec], rotation=[], new_releases=[], artists=[], albums=[],
            profile=SimpleNamespace(affinities=[("Daft Punk", 1.0)]),
        )
        seen_status_before_radio: list[object] = []

        def _fake_local(_cat, _mix):
            return MagicMock(), empty_res, {"personal": [], "discovery": []}, False

        def _fake_expand(_cat, _mix):
            # Antes de completar la radio online, el skeleton debe seguir visible (no empty_state).
            seen_status_before_radio.append(view._status.content)
            return MagicMock(), full_res, {"personal": [rec], "discovery": [rec]}, False

        with (
            patch.object(view, "_load_local", side_effect=_fake_local),
            patch.object(view, "_expand_catalog_with_radio", side_effect=_fake_expand),
            patch.object(view, "_fetch_missing_artist_images", return_value={}),
            patch.object(view, "_apply_loaded_state") as apply_mock,
        ):
            asyncio.run(view._reload())

        self.assertEqual(len(seen_status_before_radio), 1)
        self.assertIsInstance(seen_status_before_radio[0], FlowSkeletonCard)
        # Solo se aplicó el estado final con canciones (no el estado vacío intermedio).
        self.assertEqual(apply_mock.call_count, 1)
        self.assertIs(apply_mock.call_args.args[1], full_res)

    def test_downloads_view_exposes_quality_and_settings_shortcut_and_skips_ffmpeg_on_android(self) -> None:
        from core.models import TransferState
        from services import settings_store
        from ui.views.downloads_view import DownloadsView

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            settings_file = tmp_path / "settings.json"
            opened_cfg = []
            page = _fake_page(width=390.0, height=844.0, android=True)
            app_state = SimpleNamespace(
                download_state=TransferState.IDLE,
                download_total=0,
                download_progress=0,
                download_done=[],
                download_failed=[],
                download_skipped=[],
                download_missing=[],
                download_items=[],
                download_current="",
                download_paused=False,
                subscribe=lambda _cb: None,
            )
            with (
                patch.object(settings_store, "SETTINGS_JSON", settings_file),
                patch.object(settings_store, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
                patch("ui.views.downloads_view.ffmpeg_available", side_effect=AssertionError("No debe consultar ffmpeg en Android")),
            ):
                view = DownloadsView(
                    page,
                    app_state,
                    on_open_settings=lambda: opened_cfg.append(True),
                )
                self.assertTrue(view._format_dd.disabled)
                self.assertFalse(view._quality_dd.disabled)
                self.assertTrue(view._settings_btn.visible)

                view._on_quality_change(SimpleNamespace(control=SimpleNamespace(value="medium")))
                self.assertEqual(settings_store.get_download_quality(), "medium")

                view._on_open_settings_click(None)
                self.assertEqual(opened_cfg, [True])


class TestRc5IndexedStackExtension(unittest.TestCase):
    def test_indexed_stack_serializes_and_syncs_index_on_android(self) -> None:
        import sys

        import msgpack
        from flet.controls.object_patch import ObjectPatch
        from ui.shell.nav_rail import activate_stack_panel, build_module_stack

        ext_dir = str(Path(__file__).resolve().parents[1] / "extensions" / "flet_indexed_stack")
        if ext_dir not in sys.path:
            sys.path.insert(0, ext_dir)
        from flet_indexed_stack import IndexedStack

        p0 = ft.Container(content=ft.Text("Gestion"))
        p1 = ft.Container(content=ft.Text("Biblioteca"))
        p2 = ft.Container(content=ft.Text("Config"))

        # Escritorio cae limpiamente a ft.Stack.
        desk_stack = build_module_stack(_fake_page(width=1280.0, height=800.0, android=False), p0)
        self.assertIsInstance(desk_stack, ft.Stack)
        self.assertFalse(hasattr(desk_stack, "index"))

        # Android instancia la extensión nativa IndexedStack.
        android_stack = build_module_stack(_fake_page(width=390.0, height=844.0, android=True), p0)
        self.assertIsInstance(android_stack, IndexedStack)
        self.assertEqual(android_stack.index, 0)
        self.assertTrue(android_stack._internals.get("host_positioned"))

        # Cambiar entre paneles mantiene todos montados y actualiza index + visible.
        self.assertTrue(activate_stack_panel(android_stack, p1))
        self.assertEqual(android_stack.controls, [p0, p1])
        self.assertEqual(android_stack.index, 1)
        self.assertFalse(p0.visible)
        self.assertTrue(p1.visible)

        self.assertTrue(activate_stack_panel(android_stack, p2))
        self.assertEqual(android_stack.controls, [p0, p1, p2])
        self.assertEqual(android_stack.index, 2)
        self.assertTrue(p2.visible)

        # Volver al primero no desmonta ni reordena controles; solo mueve index a 0.
        self.assertTrue(activate_stack_panel(android_stack, p0))
        self.assertEqual(android_stack.controls, [p0, p1, p2])
        self.assertEqual(android_stack.index, 0)
        self.assertTrue(p0.visible)
        self.assertFalse(p1.visible)
        self.assertFalse(p2.visible)

        # Serialización Flet completa (ObjectPatch + MessagePack).
        from flet.messaging.protocol import configure_encode_object_for_msgpack

        patch_obj, added, _removed = ObjectPatch.from_diff(
            None, android_stack, control_cls=ft.BaseControl
        )
        payload = msgpack.packb(
            patch_obj.to_message(),
            default=configure_encode_object_for_msgpack(ft.BaseControl),
            use_bin_type=True,
        )
        self.assertGreater(len(added), 0)
        self.assertGreater(len(payload), 0)
        self.assertIn(b"IndexedStack", payload)

    def test_flow_mix_switch_keeps_skeleton_while_online_radio_loads(self) -> None:
        from ui.components.skeletons import FlowSkeletonCard
        from ui.views.flow_view import FlowView

        page = _fake_page(width=1200.0, height=800.0, android=False)
        state = SimpleNamespace(service=MagicMock(), insights=MagicMock())
        view = FlowView(
            page,
            state,
            player_bar=MagicMock(),
            on_artist=lambda *_a: None,
            on_album=lambda *_a: None,
            on_listening=lambda: None,
            on_statistics=lambda: None,
        )
        song_local = _make_tracks(1)[0]
        song_online = _make_tracks(2)[1]
        rec_local = SimpleNamespace(track=song_local, reason="local", score=1.0, seeds=())
        rec_online = SimpleNamespace(track=song_online, reason="radio", score=1.0, seeds=())
        local_res = SimpleNamespace(
            songs=[rec_local], rotation=[], new_releases=[], artists=[], albums=[],
            profile=SimpleNamespace(affinities=[("Daft Punk", 1.0)]),
        )
        online_res = SimpleNamespace(
            songs=[rec_online], rotation=[], new_releases=[], artists=[], albums=[],
            profile=SimpleNamespace(affinities=[("Daft Punk", 1.0)]),
        )
        # Simular estado ya pintado con mezcla inicial "balanced" y cambiar a "discover".
        view._rendered_mix = "balanced"
        view._mix = "discover"
        view._show_loading_skeleton(update=False)
        seen_before_online: list[object] = []

        def _fake_local(_cat, _mix):
            return MagicMock(), local_res, {"personal": [rec_local], "discovery": [rec_local]}, False

        def _fake_expand(_cat, _mix):
            seen_before_online.append(view._status.content)
            return MagicMock(), online_res, {"personal": [rec_online], "discovery": [rec_online]}, False

        with (
            patch.object(view, "_load_local", side_effect=_fake_local),
            patch.object(view, "_expand_catalog_with_radio", side_effect=_fake_expand),
            patch.object(view, "_fetch_missing_artist_images", return_value={}),
            patch.object(view, "_apply_loaded_state") as apply_mock,
        ):
            asyncio.run(view._reload())

        self.assertEqual(len(seen_before_online), 1)
        self.assertIsInstance(seen_before_online[0], FlowSkeletonCard)
        self.assertEqual(apply_mock.call_count, 1)
        self.assertIs(apply_mock.call_args.args[1], online_res)

    def test_mpv_lazy_init_defers_player_creation_until_warmup(self) -> None:
        from core.audio_effects import AudioEffectsConfig
        from services import mpv_audio_backend

        fake_mpv_inst = MagicMock()
        fake_mpv_mod = SimpleNamespace(MPV=MagicMock(return_value=fake_mpv_inst))
        with patch.object(mpv_audio_backend, "_import_mpv", return_value=fake_mpv_mod):
            backend = mpv_audio_backend.MpvAudioBackend(volume=0.75, lazy_init=True)
            fake_mpv_mod.MPV.assert_not_called()
            cfg = AudioEffectsConfig(speed=1.25)
            backend.apply_effects(cfg)
            self.assertIs(backend._pending_effects, cfg)
            self.assertTrue(backend.ensure_initialized())
            fake_mpv_mod.MPV.assert_called_once()
            self.assertEqual(backend._applied_speed, 1.25)
            backend.release()


if __name__ == "__main__":
    unittest.main()
