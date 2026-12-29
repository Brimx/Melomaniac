"""Tests unitarios para el Bloque 3 (3.1 a 3.5): cierre de sesión, borrado seguro,
favoritos en menús, exclusión de álbumes en Flow y quitar pista de manifiesto local."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.i18n import t
from core.models import Track
from core.playback import PlayableTrack
from engine.download_paths import is_path_inside_dir
from engine.local_manifests import (
    load_local_manifest,
    remove_track_from_manifest,
    save_local_manifest,
    update_manifest_track_paths,
)
from services.flow import FlowService
from services.library_state import (
    delete_downloaded_track,
    delete_downloaded_tracks,
    is_managed_download,
)
from ui.components.dialogs import dialog_actions
from ui.player.bar_actions import build_active_track_actions
from ui.views import config_connections
from ui.views.playlist_detail_rows import build_track_context_actions


class DownloadPathSafetyTests(unittest.TestCase):
    """3.2 — Validación estricta de rutas dentro de la carpeta de descargas."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.dl_dir = self.root / "downloads"
        self.dl_dir.mkdir()
        self.outside_dir = self.root / "music_library"
        self.outside_dir.mkdir()
        self.manifests_dir = self.root / "manifests"
        self.manifests_dir.mkdir()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_is_path_inside_dir_handles_nested_traversal_root_and_case(self) -> None:
        nested = self.dl_dir / "Playlist A" / "song.mp3"
        nested.parent.mkdir(parents=True, exist_ok=True)
        nested.write_bytes(b"audio")
        outside = self.outside_dir / "keep.mp3"
        outside.write_bytes(b"audio")

        self.assertTrue(is_path_inside_dir(nested, self.dl_dir))
        self.assertFalse(is_path_inside_dir(self.dl_dir, self.dl_dir))
        self.assertFalse(is_path_inside_dir(outside, self.dl_dir))
        traversal = self.dl_dir / ".." / "music_library" / "keep.mp3"
        self.assertFalse(is_path_inside_dir(traversal, self.dl_dir))
        self.assertFalse(is_path_inside_dir("", self.dl_dir))
        self.assertFalse(is_path_inside_dir(nested, ""))
        if os.name == "nt":
            self.assertTrue(is_path_inside_dir(str(nested).upper(), str(self.dl_dir).lower()))

    def test_is_managed_download_checks_file_and_root(self) -> None:
        inside = self.dl_dir / "track.mp3"
        inside.write_bytes(b"data")
        outside = self.outside_dir / "external.mp3"
        outside.write_bytes(b"data")
        subdir = self.dl_dir / "sub"
        subdir.mkdir()

        self.assertTrue(is_managed_download(inside, download_dir=self.dl_dir))
        self.assertFalse(is_managed_download(outside, download_dir=self.dl_dir))
        self.assertFalse(is_managed_download(subdir, download_dir=self.dl_dir))
        self.assertFalse(is_managed_download(self.dl_dir / "missing.mp3", download_dir=self.dl_dir))

    def test_delete_downloaded_tracks_never_deletes_outside_and_cleans_lrc_dirs_and_manifests(self) -> None:
        sub = self.dl_dir / "AlbumFolder" / "Disc1"
        sub.mkdir(parents=True)
        audio = sub / "song.mp3"
        lrc = sub / "song.lrc"
        audio.write_bytes(b"mp3data")
        lrc.write_text("[00:01.00] hello", encoding="utf-8")

        outside = self.outside_dir / "personal.flac"
        outside_lrc = self.outside_dir / "personal.lrc"
        outside.write_bytes(b"flacdata")
        outside_lrc.write_text("[00:01.00] keep", encoding="utf-8")

        tr = Track(
            id="t1",
            name="Song",
            artist="Artist",
            album="Album",
            duration="3:00",
            img_url="",
            platform="Spotify",
            source_path=str(audio),
        )
        manifest = save_local_manifest(
            platform="Spotify",
            playlist_id="pl_del",
            name="Mi Lista",
            tracks=[tr],
            manifests_dir=self.manifests_dir,
        )
        update_manifest_track_paths(manifest.manifest_id, [tr], manifests_dir=self.manifests_dir)

        deleted = delete_downloaded_tracks(
            [audio, outside, self.dl_dir / "nonexistent.mp3"],
            download_dir=self.dl_dir,
            manifests_dir=self.manifests_dir,
        )

        self.assertEqual(deleted, 1)
        self.assertFalse(audio.exists())
        self.assertFalse(lrc.exists())
        # Nunca borra archivos fuera de download_dir.
        self.assertTrue(outside.exists())
        self.assertTrue(outside_lrc.exists())
        # Limpia subcarpetas vacías, pero conserva la raíz de descargas.
        self.assertFalse(sub.exists())
        self.assertFalse(sub.parent.exists())
        self.assertTrue(self.dl_dir.is_dir())
        # Limpia source_path en el manifiesto local.
        reloaded = load_local_manifest(manifest.manifest_id, manifests_dir=self.manifests_dir)
        self.assertIsNotNone(reloaded)
        self.assertEqual(reloaded.tracks[0].source_path, "")

    def test_delete_downloaded_track_wrapper(self) -> None:
        audio = self.dl_dir / "one.mp3"
        audio.write_bytes(b"x")
        outside = self.outside_dir / "two.mp3"
        outside.write_bytes(b"y")

        self.assertFalse(delete_downloaded_track(outside, download_dir=self.dl_dir, manifests_dir=self.manifests_dir))
        self.assertTrue(outside.exists())
        self.assertTrue(delete_downloaded_track(audio, download_dir=self.dl_dir, manifests_dir=self.manifests_dir))
        self.assertFalse(audio.exists())


class LocalManifestRemovalTests(unittest.TestCase):
    """3.5 — Quitar pistas de un manifiesto local editable."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.manifests_dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_remove_track_by_index_and_by_track_id(self) -> None:
        tracks = [
            Track(id="a", name="Alpha", artist="Art1", album="Alb1", duration="3:00", img_url="", platform="Spotify"),
            Track(id="b", name="Beta", artist="Art2", album="Alb2", duration="3:10", img_url="", platform="Spotify"),
            Track(id="c", name="Gamma", artist="Art3", album="Alb3", duration="3:20", img_url="", platform="Spotify"),
        ]
        manifest = save_local_manifest(
            platform="Spotify",
            playlist_id="pl_rm",
            name="Editable",
            tracks=tracks,
            manifests_dir=self.manifests_dir,
        )

        updated, removed = remove_track_from_manifest(
            manifest.manifest_id,
            index=1,
            manifests_dir=self.manifests_dir,
        )
        self.assertTrue(removed)
        self.assertIsNotNone(updated)
        self.assertEqual([tr.id for tr in updated.tracks], ["a", "c"])

        # Si index apunta a otra pista distinta de track_id, resuelve por track_id.
        updated2, removed2 = remove_track_from_manifest(
            manifest.manifest_id,
            index=0,
            track_id="c",
            manifests_dir=self.manifests_dir,
        )
        self.assertTrue(removed2)
        self.assertEqual([tr.id for tr in updated2.tracks], ["a"])

        # Pista inexistente no muta.
        updated3, removed3 = remove_track_from_manifest(
            manifest.manifest_id,
            track_id="missing",
            manifests_dir=self.manifests_dir,
        )
        self.assertFalse(removed3)
        self.assertEqual([tr.id for tr in updated3.tracks], ["a"])


class FlowAlbumExclusionTests(unittest.TestCase):
    """3.4 — Exclusión de álbumes en Flow y retrocompatibilidad JSON."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.feedback_path = Path(self._tmp.name) / "flow_feedback.json"
        self.service = FlowService(self.feedback_path)
        self.now = datetime(2026, 12, 17, 12, tzinfo=timezone.utc)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _track(self, tid: str, artist: str, album: str, genre: str = "synthwave") -> Track:
        return Track(
            id=tid,
            name=tid,
            artist=artist,
            album=album,
            duration="3:00",
            img_url="",
            platform="Spotify",
            duration_ms=180_000,
            genre=genre,
        )

    def test_backward_compatible_json_without_excluded_albums(self) -> None:
        self.feedback_path.write_text(
            json.dumps(
                {
                    "version": 1,
                    "hidden": ["h1"],
                    "rejected": [],
                    "artist_seeds": [],
                    "excluded_artists": ["Bloqueado"],
                }
            ),
            encoding="utf-8",
        )
        fb = self.service.feedback()
        self.assertEqual(fb.hidden, frozenset({"h1"}))
        self.assertEqual(fb.excluded_artists, frozenset({"Bloqueado"}))
        self.assertEqual(fb.excluded_albums, frozenset())

    def test_set_album_excluded_filters_flow_songs_albums_and_station(self) -> None:
        fav = self._track("fav", "Origen", "Favorito")
        keep = self._track("keep", "Origen", "Bueno")
        blocked_same_artist = self._track("blk1", "Origen", "Descartado")
        other_same_album_name = self._track("keep2", "Otro", "Descartado")
        candidates = [keep, blocked_same_artist, other_same_album_name]

        # Excluir específicamente "Descartado" de "Origen"
        self.assertTrue(self.service.set_album_excluded("Descartado", "Origen", active=True))
        self.assertFalse(self.service.set_album_excluded("descartado", "origen", active=True))

        catalog = self.service.catalog(candidates, favorites=[fav], now=self.now)
        result = catalog.build()
        song_ids = {rec.track.id for rec in result.songs}
        self.assertIn("keep", song_ids)
        self.assertNotIn("blk1", song_ids)
        self.assertIn("keep2", song_ids)
        self.assertNotIn("blk1", {rec.track.id for rec in catalog.artist_station("Origen")})

        # Excluir por nombre de álbum global (sin artista)
        self.assertTrue(self.service.set_album_excluded("Descartado", "", active=True))
        result2 = self.service.catalog(candidates, favorites=[fav], now=self.now).build()
        self.assertNotIn("keep2", {rec.track.id for rec in result2.songs})

        # Deshacer exclusión
        self.assertTrue(self.service.set_album_excluded("Descartado", "Origen", active=False))
        self.assertTrue(self.service.set_album_excluded("Descartado", "", active=False))
        result3 = self.service.catalog(candidates, favorites=[fav], now=self.now).build()
        self.assertIn("blk1", {rec.track.id for rec in result3.songs})


class SignOutDialogTests(unittest.IsolatedAsyncioTestCase):
    """3.1 — Diálogo de cierre de sesión: conservar caché vs borrar caché."""

    async def test_sign_out_dialog_preserves_or_clears_cache_by_choice(self) -> None:
        opened_dialogs: list = []

        def _show_dialog(dlg):
            opened_dialogs.append(dlg)

        page = MagicMock()
        page.width = 1280
        page.height = 800
        page.show_dialog = MagicMock(side_effect=_show_dialog)
        page.pop_dialog = MagicMock()
        page.overlay = []
        scheduled: list = []

        def _run_task(fn, *args, **kwargs):
            scheduled.append((fn, args, kwargs))

        page.run_task = MagicMock(side_effect=_run_task)

        lib_state = MagicMock()
        svc = MagicMock()
        view = SimpleNamespace(
            _page_ref=page,
            _library_state=lib_state,
            _auth_manager=None,
            _provider_status={},
            _provider_ui={},
            _resolve_service=lambda: svc,
            _apply_provider_status_ui=MagicMock(),
        )
        view._sign_out_platform_async = lambda plat, *, clear_cache=False: config_connections._sign_out_platform_async(
            view, plat, clear_cache=clear_cache
        )

        with patch("services.authentication.clear_platform_credentials") as mock_clear_creds, \
             patch.object(config_connections.settings_store, "set_platform_signed_out") as mock_signed_out, \
             patch.object(config_connections.browser_session, "clear_cache"), \
             patch.object(config_connections, "notify"), \
             patch.object(config_connections, "safe_update"):
            config_connections._on_sign_out_platform(view, "Spotify")
            self.assertEqual(len(opened_dialogs), 1)
            acts = dialog_actions(opened_dialogs[0])
            self.assertEqual(len(acts), 3)

            # Botón 3: Solo cerrar sesión (clear_cache=False)
            acts[2].on_click(None)
            self.assertEqual(len(scheduled), 1)
            fn, args, kwargs = scheduled.pop()
            await fn(*args, **kwargs)
            mock_clear_creds.assert_called_once_with("Spotify")
            mock_signed_out.assert_called_once_with("Spotify", True)
            svc.sign_out.assert_called_once_with("Spotify")
            lib_state.clear_platform_snapshot.assert_not_called()

            # Botón 2: Cerrar y borrar caché (clear_cache=True)
            acts[1].on_click(None)
            self.assertEqual(len(scheduled), 1)
            fn, args, kwargs = scheduled.pop()
            await fn(*args, **kwargs)
            lib_state.clear_platform_snapshot.assert_called_once_with("Spotify")


class TrackMenusCoverageTests(unittest.TestCase):
    """3.2, 3.3, 3.4 y 3.5 — Acciones presentes en menús de pista."""

    def test_playlist_detail_context_menu_includes_favorites_flow_manifest_and_delete(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            dl_dir = Path(tmp)
            audio = dl_dir / "track.mp3"
            audio.write_bytes(b"abc")
            tr = Track(
                id="t1",
                name="Cancion",
                artist="Artista",
                album="Album",
                duration="3:00",
                img_url="",
                platform="Spotify",
                source_path=str(audio),
            )
            view = SimpleNamespace(
                _has_file_by_id={id(tr): True},
                _is_local=True,
                _is_manifest=True,
                _selection_mode=False,
                _selected_ids=set(),
                app_state=None,
                player_bar=None,
                _page_ref=MagicMock(),
                _play_single_track=MagicMock(),
                _play_next_track=MagicMock(),
                _enqueue_single_track=MagicMock(),
                _toggle_favorite_track=MagicMock(),
                _add_track_to_playlist=MagicMock(),
                _hide_track_in_flow=MagicMock(),
                _exclude_artist_in_flow=MagicMock(),
                _exclude_album_in_flow=MagicMock(),
                _remove_track_from_manifest=MagicMock(),
                _delete_downloaded_track=MagicMock(),
                _start_selection_with=MagicMock(),
            )
            with patch("services.settings_store.get_download_dir", return_value=str(dl_dir)), \
                 patch("services.favorites_store.is_favorite_track", return_value=False):
                actions = build_track_context_actions(view, tr, 1)

            labels = [a.label for a in actions]
            self.assertIn(t("player.bar.favorite_add"), labels)
            self.assertIn(t("flow.menu.hide_track"), labels)
            self.assertIn(t("flow.menu.exclude_artist"), labels)
            self.assertIn(t("flow.menu.exclude_album"), labels)
            self.assertIn(t("playlist_detail.menu.remove_from_playlist"), labels)
            self.assertIn(t("downloads.delete.action_single"), labels)

            # Si NO es manifiesto local, NO debe aparecer «Quitar de esta playlist»
            view._is_manifest = False
            with patch("services.settings_store.get_download_dir", return_value=str(dl_dir)), \
                 patch("services.favorites_store.is_favorite_track", return_value=True):
                actions_non_manifest = build_track_context_actions(view, tr, 1)
            labels2 = [a.label for a in actions_non_manifest]
            self.assertIn(t("player.bar.favorite_remove"), labels2)
            self.assertNotIn(t("playlist_detail.menu.remove_from_playlist"), labels2)

    def test_active_track_menu_includes_favorites_and_flow_exclusions(self) -> None:
        tr = Track(
            id="t2",
            name="Activa",
            artist="Banda",
            album="Disco",
            duration="3:00",
            img_url="",
            platform="Spotify",
        )
        cur = PlayableTrack(path="", track=tr, container="mp3", codec="mp3", is_stream=True)
        bar = SimpleNamespace(
            queue=SimpleNamespace(current=cur, pos=0, order=[cur]),
            _page_ref=MagicMock(),
            _app_state=None,
            start_radio=MagicMock(),
            _remove_active_from_queue=MagicMock(),
        )
        with patch("services.favorites_store.is_favorite_track", return_value=False):
            actions = build_active_track_actions(bar)
        labels = [a.label for a in actions]
        self.assertIn(t("player.bar.favorite_add"), labels)
        self.assertIn(t("flow.menu.hide_track"), labels)
        self.assertIn(t("flow.menu.exclude_artist"), labels)
        self.assertIn(t("flow.menu.exclude_album"), labels)


class SingleDeleteConfirmationTest(unittest.TestCase):
    def test_single_delete_waits_for_confirmation(self) -> None:
        from ui.components import dialogs
        from ui.views.playlist_detail_view import PlaylistDetailView

        view = SimpleNamespace(_page_ref=MagicMock())
        track = SimpleNamespace(source_path="C:/descargas/cancion.flac")
        with patch.object(dialogs, "show_dialog") as show, patch.object(dialogs, "close_dialog"):
            PlaylistDetailView._delete_downloaded_track(view, track)
            view._page_ref.run_task.assert_not_called()
            cancel, confirm = dialogs.dialog_actions(show.call_args.args[1])
            cancel.on_click(None)
            view._page_ref.run_task.assert_not_called()
            confirm.on_click(None)
            view._page_ref.run_task.assert_called_once()


if __name__ == "__main__":
    unittest.main()
