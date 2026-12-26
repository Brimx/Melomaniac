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


if __name__ == "__main__":
    unittest.main()
