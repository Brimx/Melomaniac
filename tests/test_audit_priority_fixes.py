"""Pruebas de regresión para correcciones de prioridad alta, media y baja."""

from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import flet as ft

from core.download_flow import DownloadRunner, summarize_download_groups
from core.library_models import PlaylistSummary
from core.library_store import _summary_from_dict
from core.models import Track, TransferState
from core.state import AppState
from services import cover_cache, favorites_store, settings_store
from ui.components import widgets
from ui.shell import keymap
from ui.theme import tokens
from ui.views.downloads_view import DownloadsView


class _FakePage:
    def __init__(self) -> None:
        self.services: list = []
        self.controls: list = []
        self.overlay: list = []
        self.theme = None
        self.dark_theme = None
        self.updated = 0

    def run_task(self, coro, *args, **kwargs) -> None:
        pass

    def update(self) -> None:
        self.updated += 1


class _FakeAppState:
    def __init__(self) -> None:
        self.download_state = TransferState.IDLE
        self.download_total = 0
        self.download_progress = 0
        self.download_done: list[dict] = []
        self.download_failed: list[dict] = []
        self.download_skipped: list[dict] = []
        self.download_missing: list[dict] = []
        self.download_items: list[dict] = []
        self.download_current = ""
        self.download_speed = ""
        self.download_paused = False
        self.selected_count = 0
        self._download_pending_tracks: list = []
        self._subs: list = []
        self.logs: list[str] = []

    def subscribe(self, cb) -> None:
        self._subs.append(cb)

    def notify(self) -> None:
        for cb in list(self._subs):
            cb()

    def _log(self, msg: str) -> None:
        self.logs.append(msg)

    def log(self, msg: str) -> None:
        self.logs.append(msg)


class DownloadsViewFixesTests(unittest.TestCase):
    def test_history_stack_mounted_and_mutually_exclusive_with_empty_and_results(self) -> None:
        page = _FakePage()
        st = _FakeAppState()
        with tempfile.TemporaryDirectory() as tmpdir:
            audio = Path(tmpdir) / "track1.mp3"
            audio.write_bytes(b"ID3test")
            with mock.patch.object(settings_store, "get_download_dir", return_value=tmpdir):
                view = DownloadsView(page, st)
            # #1: _history_stack está dentro de _history_section
            self.assertIn(view._history_stack, view._history_section.controls)
            self.assertIn(view._history_list, view._history_stack.controls)
            self.assertIn(view._history_empty, view._history_stack.controls)

            # Cargar historial con archivos y sin resultados de sesión
            asyncio.run(view._load_history())
            self.assertTrue(view._history_stack.visible)
            self.assertTrue(view._history_list.visible)
            self.assertFalse(view._history_empty.visible)
            self.assertEqual(len(view._history_list.controls), 1)

            # #3 y #9: al existir resultados de sesión, se ocultan historial y estado vacío
            view._rebuild_results(
                done=[{"name": "Song", "artist": "Art", "path": str(audio), "format": "mp3"}],
                skipped=[],
                failed=[],
                missing=[],
            )
            self.assertTrue(view._results_panel.visible)
            self.assertFalse(view._history_stack.visible)
            self.assertFalse(view._history_empty.visible)
            self.assertFalse(view._history_list.visible)

            # Incluso si _load_history vuelve a correr con resultados visibles, no reaparece vacío
            asyncio.run(view._load_history())
            self.assertFalse(view._history_empty.visible)
            self.assertFalse(view._history_list.visible)

    def test_sync_queue_caches_done_rows_and_job_cards_across_progress_ticks(self) -> None:
        page = _FakePage()
        st = _FakeAppState()
        view = DownloadsView(page, st)
        items = [
            {
                "id": "1",
                "title": "Art — Song 1",
                "status": "done",
                "percent": 100.0,
                "path": "/tmp/a.mp3",
                "playlist_name": "Mix",
                "platform": "Spotify",
            },
            {
                "id": "2",
                "title": "Art — Song 2",
                "status": "running",
                "percent": 10.0,
                "path": "",
                "playlist_name": "Mix",
                "platform": "Spotify",
            },
        ]
        st.download_state = TransferState.RUNNING
        st.download_items = items
        view._refresh(update=False)

        first_done_row = view._session_done_list.controls[0]
        first_job_card = view._jobs_col.controls[0]

        # Tick de progreso en la pista 2: no debe recrear filas completadas ni tarjetas de grupo
        items[1]["percent"] = 55.0
        view._sync_queue()
        self.assertIs(view._session_done_list.controls[0], first_done_row)
        self.assertIs(view._jobs_col.controls[0], first_job_card)

        # Mutar la misma lista (añadir pista) sí reconstruye la cola
        items.append(
            {
                "id": "3",
                "title": "Art — Song 3",
                "status": "queued",
                "percent": 0.0,
                "path": "",
                "playlist_name": "Mix",
                "platform": "Spotify",
            }
        )
        view._refresh(update=False)
        self.assertEqual(len(view._item_widgets), 3)


class DownloadFlowSkipExistingTests(unittest.TestCase):
    def _run_session(self, *, skip_existing: bool) -> tuple[int, list[dict], list[dict], int]:
        st = AppState(service=None)  # type: ignore[arg-type]
        runner = DownloadRunner(st)
        with tempfile.TemporaryDirectory() as tmpdir:
            existing = Path(tmpdir) / "existing.mp3"
            existing.write_bytes(b"audio")
            t1 = Track(
                id="t1", name="Song 1", artist="Art", album="Alb", duration="3:00",
                img_url="", platform="Spotify", source_path=str(existing),
            )
            t2 = Track(
                id="t2", name="Song 2", artist="Art", album="Alb", duration="3:00",
                img_url="", platform="Spotify", source_path=str(existing),
            )
            dl_calls: list[bool] = []
            skip_read_count = 0

            def _get_skip() -> bool:
                nonlocal skip_read_count
                skip_read_count += 1
                return skip_existing

            def _fake_download(track, **kwargs):
                dl_calls.append(bool(kwargs.get("skip_existing")))
                return SimpleNamespace(
                    ok=True,
                    path=str(existing),
                    skipped=False,
                    code="",
                    error="",
                    video_id="vid123",
                )

            with (
                mock.patch("engine.downloader.ffmpeg_available", return_value=True),
                mock.patch("engine.downloader.download_audio", side_effect=_fake_download),
                mock.patch.object(settings_store, "get_download_skip_existing", side_effect=_get_skip),
                mock.patch.object(settings_store, "get_covers_online", return_value=False),
                mock.patch.object(settings_store, "get_local_folders", return_value=[]),
                mock.patch.object(settings_store, "get_download_dir", return_value=tmpdir),
                mock.patch("core.download_flow.build_lyrics_download_options", return_value={}),
            ):
                async def _go():
                    runner._start_or_enqueue([t1, t2], audio_format="mp3", destination_dir=tmpdir)
                    task = st._download_task
                    if task is not None:
                        await task

                asyncio.run(_go())
            return len(dl_calls), list(st.download_done), list(st.download_skipped), skip_read_count

    def test_skip_existing_false_does_not_skip_existing_source_path(self) -> None:
        calls, done, skipped, reads = self._run_session(skip_existing=False)
        self.assertEqual(calls, 2)
        self.assertEqual(len(done), 2)
        self.assertEqual(len(skipped), 0)
        self.assertEqual(reads, 1)

    def test_skip_existing_true_skips_and_reads_setting_once(self) -> None:
        calls, done, skipped, reads = self._run_session(skip_existing=True)
        self.assertEqual(calls, 0)
        self.assertEqual(len(done), 0)
        self.assertEqual(len(skipped), 2)
        self.assertEqual(reads, 1)

    def test_summarize_download_groups_logs_unknown_status(self) -> None:
        with self.assertLogs("core.download_flow", level="WARNING") as cm:
            groups = summarize_download_groups(
                [{"id": "1", "title": "X", "status": "mystery_state", "playlist_name": "P"}]
            )
        self.assertEqual(groups[0]["queued"], 1)
        self.assertTrue(any("mystery_state" in msg for msg in cm.output))


class FavoritesStoreHardeningTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._fav_path = Path(self._tmp.name) / "favorites.json"
        self._p1 = mock.patch.object(favorites_store, "FAVORITES_JSON", self._fav_path)
        self._p2 = mock.patch.object(favorites_store, "ensure_config_dir", lambda: None)
        self._p1.start()
        self._p2.start()
        favorites_store._CACHE = None

    def tearDown(self) -> None:
        favorites_store._CACHE = None
        self._p1.stop()
        self._p2.stop()
        self._tmp.cleanup()

    def test_corrupt_json_is_backed_up_before_rewrite(self) -> None:
        self._fav_path.write_text("{corrupt json", encoding="utf-8")
        s = PlaylistSummary(platform="Spotify", id="p1", name="Nueva")
        with self.assertLogs("services.favorites_store", level="WARNING"):
            self.assertTrue(favorites_store.toggle_favorite_playlist(s))
        backups = list(Path(self._tmp.name).glob("favorites.json.corrupt.*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "{corrupt json")
        self.assertTrue(favorites_store.is_favorite_playlist("Spotify", "p1"))

    def test_refresh_favorite_playlists_updates_stale_metadata(self) -> None:
        old = PlaylistSummary(
            platform="Spotify", id="p1", name="Viejo", track_count=5,
            cover_urls=["https://old"], total_duration_ms=1000,
        )
        favorites_store.toggle_favorite_playlist(old)
        fresh = PlaylistSummary(
            platform="Spotify", id="p1", name="Actualizado", track_count=42,
            cover_urls=["https://new"], total_duration_ms=999000,
        )
        updated = favorites_store.refresh_favorite_playlists([fresh])
        self.assertEqual(updated, 1)
        listed = favorites_store.list_favorite_playlists()
        self.assertEqual(listed[0].name, "Actualizado")
        self.assertEqual(listed[0].track_count, 42)
        self.assertEqual(listed[0].cover_urls, ["https://new"])
        self.assertEqual(listed[0].total_duration_ms, 999000)

    def test_stream_empty_source_path_does_not_fallback_to_track_path(self) -> None:
        inner = Track(
            id="yt1", name="Stream Song", artist="Artist", album="", duration="3:00",
            img_url="", platform="YouTube Music", source_path="/tmp/cached.m4a",
        )
        playable = SimpleNamespace(
            track=inner, path="/tmp/cached.m4a", is_stream=True,
            title="Stream Song", artist="Artist", img_url="", duration_ms=180000,
        )
        marked = favorites_store.toggle_favorite_track(playable, source_path="")
        self.assertTrue(marked)
        probe = {
            "isrc": None,
            "source_path": "",
            "platform": "YouTube Music",
            "id": "yt1",
            "artist": "Artist",
            "name": "Stream Song",
        }
        self.assertTrue(favorites_store.is_favorite_track(probe))
        self.assertEqual(favorites_store.list_favorite_tracks()[0]["key"], "id:youtube music:yt1")

    def test_listeners_run_without_holding_lock(self) -> None:
        acquired_on_other_thread: list[bool] = []

        def _listener() -> None:
            def _probe() -> None:
                got = favorites_store._LOCK.acquire(blocking=False)
                acquired_on_other_thread.append(got)
                if got:
                    favorites_store._LOCK.release()

            t = threading.Thread(target=_probe)
            t.start()
            t.join(timeout=2.0)

        favorites_store.subscribe(_listener)
        try:
            s = PlaylistSummary(platform="Spotify", id="lock_test", name="L")
            favorites_store.toggle_favorite_playlist(s)
        finally:
            favorites_store.unsubscribe(_listener)
        self.assertEqual(acquired_on_other_thread, [True])


class CoverCachePruneConcurrencyTests(unittest.TestCase):
    def test_prune_removes_orphans_and_enforces_limits_safely(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cdir = Path(tmpdir) / "cover_cache"
            cdir.mkdir()
            idx_path = cdir / "index.json"
            f1 = cdir / "a.jpg"
            f2 = cdir / "b.jpg"
            f3 = cdir / "c.jpg"
            f1.write_bytes(b"1" * 100)
            f2.write_bytes(b"2" * 100)
            f3.write_bytes(b"3" * 100)
            idx_path.write_text(
                json.dumps(
                    {
                        "h1": {"local_path": str(f1), "cached_at": "2026-01-01T00:00:00Z"},
                        "h2": {"local_path": str(f2), "cached_at": "2026-01-02T00:00:00Z"},
                        "h3": {"local_path": str(f3), "cached_at": "2026-01-03T00:00:00Z"},
                        "orphan": {"local_path": str(cdir / "missing.jpg"), "cached_at": "2026-01-04T00:00:00Z"},
                    }
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(cover_cache, "CACHE_DIR", cdir),
                mock.patch.object(cover_cache, "INDEX_JSON", idx_path),
                mock.patch.object(cover_cache, "ensure_config_dir", lambda: None),
            ):
                cover_cache._INDEX_MEMO = None
                removed = cover_cache.prune_cover_cache(max_entries=2, max_bytes=1024)
                self.assertEqual(removed, 2)  # orphan + h1
                self.assertFalse(f1.exists())
                self.assertTrue(f2.exists())
                self.assertTrue(f3.exists())

                # Concurrencia entre set_album_cover y prune_cover_cache
                errors: list[Exception] = []

                def _writer() -> None:
                    try:
                        for i in range(10):
                            cover_cache.set_album_cover(f"alb-{i}", f3)
                    except Exception as exc:
                        errors.append(exc)

                def _pruner() -> None:
                    try:
                        for _ in range(10):
                            cover_cache.prune_cover_cache(max_entries=20, max_bytes=1024 * 1024)
                    except Exception as exc:
                        errors.append(exc)

                t1 = threading.Thread(target=_writer)
                t2 = threading.Thread(target=_pruner)
                t1.start()
                t2.start()
                t1.join(timeout=5.0)
                t2.join(timeout=5.0)
                self.assertEqual(errors, [])


class TokensScalingAndFocusTests(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_theme = tokens.ACTIVE_THEME

    def tearDown(self) -> None:
        tokens.reload_theme_live(None, self._orig_theme)

    def test_theme_tokens_validates_keys_and_resets_to_sala(self) -> None:
        base_accent = tokens._BASE_THEME_TOKENS["ACCENT"]
        self.assertEqual(tokens.apply_theme_tokens("bermellon"), "bermellon")
        self.assertEqual(tokens.ACCENT, tokens.DARK_THEME_OVERRIDES["bermellon"]["ACCENT"])
        self.assertEqual(tokens.apply_theme_tokens("sala"), "sala")
        self.assertEqual(tokens.ACCENT, base_accent)

        with mock.patch.dict(tokens.DARK_THEME_OVERRIDES, {"bad": {"TYPO_TOKEN": "#FF000000"}}):
            with self.assertRaises(KeyError):
                tokens.apply_theme_tokens("bad")

    def test_font_scaling_is_independent_preserves_hierarchy_and_updates_live(self) -> None:
        for scale in settings_store.VALID_FONT_SCALES:
            sizes = [
                widgets.scaled_font_size(sz, font_scale=scale)
                for sz in (
                    tokens.FS_META,
                    tokens.FS_SM,
                    tokens.FS_BODY,
                    tokens.FS_ROW,
                    tokens.FS_SEC,
                    tokens.FS_PAGE,
                    tokens.FS_DISPLAY,
                )
            ]
            # Jerarquía estrictamente creciente en todas las escalas
            self.assertEqual(sizes, sorted(sizes))
            self.assertEqual(len(sizes), len(set(sizes)), f"Colisión en escala {scale}: {sizes}")

        # #15: ui_scale 150 % + font_scale 130 % no multiplica a 1.95x
        with (
            mock.patch.object(settings_store, "get_ui_scale", return_value=150),
            mock.patch.object(settings_store, "get_font_scale", return_value=130),
            mock.patch.object(settings_store, "get_enhanced_focus", return_value=False),
        ):
            theme = widgets.build_accessibility_theme()
            self.assertAlmostEqual(theme.text_theme.body_medium.size, round(tokens.FS_BODY * 1.3, 1))

        # #6 y #7: app_text y apply_accessibility_theme reescalan controles ya montados
        page = _FakePage()
        with mock.patch.object(settings_store, "get_font_scale", return_value=100):
            lbl = widgets.app_text("Hola", size=tokens.FS_BODY)
        page.controls.append(ft.Container(content=lbl))
        self.assertEqual(lbl.size, tokens.FS_BODY)

        with (
            mock.patch.object(settings_store, "get_ui_scale", return_value=100),
            mock.patch.object(settings_store, "get_font_scale", return_value=120),
            mock.patch.object(settings_store, "get_enhanced_focus", return_value=False),
        ):
            widgets.apply_accessibility_theme(page)
        self.assertAlmostEqual(lbl.size, round(tokens.FS_BODY * 1.2, 1))

    def test_enhanced_focus_borders_and_custom_rings(self) -> None:
        # #16: sin foco sigue BORDER_LIGHT 1.0; enfocado pasa a ACCENT 2.0
        idt = widgets.build_input_decoration_theme(enhanced_focus=True)
        self.assertEqual(idt.border[ft.ControlState.DEFAULT].side.color, tokens.BORDER_LIGHT)
        self.assertEqual(idt.border[ft.ControlState.DEFAULT].side.width, 1.0)
        self.assertEqual(idt.border[ft.ControlState.FOCUSED].side.color, tokens.ACCENT)
        self.assertEqual(idt.border[ft.ControlState.FOCUSED].side.width, float(tokens.FOCUS_RING_WIDTH))

        # #8: anillos propios reaccionan a enhanced_focus
        with mock.patch.object(settings_store, "get_enhanced_focus", return_value=False):
            normal_w = keymap.focus_border(True).top.width
            ring_normal = widgets.focus_ring_container(ft.Text("x"), focused=True).border.top.width
        with mock.patch.object(settings_store, "get_enhanced_focus", return_value=True):
            enhanced_w = keymap.focus_border(True).top.width
            ring_enhanced = widgets.focus_ring_container(ft.Text("x"), focused=True).border.top.width
        self.assertGreater(enhanced_w, normal_w)
        self.assertGreater(ring_enhanced, ring_normal)

    def test_library_store_handles_corrupt_int_fields(self) -> None:
        summ = _summary_from_dict(
            {"id": "1", "name": "Test", "track_count": "not-an-int", "total_duration_ms": "bad"},
            "Spotify",
        )
        self.assertEqual(summ.track_count, 0)
        self.assertEqual(summ.total_duration_ms, 0)


if __name__ == "__main__":
    unittest.main()
