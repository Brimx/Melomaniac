"""
tests/test_lyrics_ui_and_scene.py — Pruebas de pestaña Letra (D26) y Escena Reproduciendo
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

import flet as ft
from PIL import Image

from core.models import Track
from core.playback import PlayableTrack, PlayQueue
from services import settings_store
from services.lyrics import LyricLine, LyricsResult, LyricWord
from ui.player.cover_art import (
    _OLED_MAX_Y,
    _rgb_luminance_y,
    extract_ambient_pair,
)
from ui.player.now_playing_scene import NowPlayingScene
from ui.player.player_bar import PlayerBar
from ui.player.lyrics_pane import _group_units
from ui.player.player_queue import LyricsPane
from ui.theme.tokens import MOTION_HOVER_MS


@dataclass(frozen=True)
class _FakeLyricLine:
    time_ms: int
    text: str


@dataclass
class _FakeLyricsResult:
    lines: list[_FakeLyricLine] = field(default_factory=list)
    plain_text: str = ""
    synced: bool = False
    instrumental: bool = False
    source: str = ""


def _make_playable(idx: int = 1, *, img_url: str = "") -> PlayableTrack:
    tr = Track(
        id=f"tr_{idx}",
        name=f"Canción {idx}",
        artist=f"Artista {idx}",
        album="Álbum Demo",
        duration="3:00",
        img_url=img_url,
        platform="local",
        duration_ms=180_000,
        source_path=f"/tmp/cancion_{idx}.flac",
    )
    return PlayableTrack(
        track=tr,
        path=tr.source_path,
        container="flac",
        codec="flac",
        duration_ms=180_000,
        bitrate_kbps=960,
        sample_rate=44100,
    )


class _FakePage:
    def __init__(self) -> None:
        self.services: list = []
        self.overlay: list = []
        self.window = SimpleNamespace(on_event=None)
        self.on_keyboard_event = None

    def update(self) -> None:
        pass

    def run_task(self, fn, *args, **kwargs):
        return asyncio.get_running_loop().create_task(fn(*args, **kwargs))


class TestMetadataLyricsEditor(unittest.IsolatedAsyncioTestCase):
    async def test_lrclib_result_populates_editor_and_enables_save(self) -> None:
        from services.lyrics import LyricsResult
        from ui.dialogs import metadata_editor

        tasks = []
        track = _make_playable().track
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "track.mp3"
            audio.touch()
            track.source_path = str(audio)
            with (
                mock.patch.object(metadata_editor, "show_dialog"),
                mock.patch.object(metadata_editor, "notify"),
                mock.patch.object(metadata_editor, "spawn_task", side_effect=tasks.append),
                mock.patch.object(
                    metadata_editor, "fetch_lyrics",
                    return_value=LyricsResult(lines=[], plain_text="A lyric from LRCLIB", synced=False),
                ),
            ):
                dialog = metadata_editor.open_metadata_editor_dialog(_FakePage(), track)
                await tasks.pop(0)
                body = dialog.content.content
                body.controls[1].controls[1].on_click(None)
                toolbar, editor, _helper = body.controls[-1].controls
                toolbar.controls[1].on_click(None)
                await tasks.pop(0)

            self.assertEqual(editor.value, "A lyric from LRCLIB")
            self.assertFalse(dialog.actions[1].disabled)

    @staticmethod
    def _make_sample_mp3(path: Path) -> None:
        # Frame MPEG1 Layer III mínimo válido + ID3v2 para pruebas reales con Mutagen
        from mutagen.id3 import ID3, TIT2, TPE1

        mp3_frame = b"\xff\xfb\x90\x00" + b"\x00" * 413
        path.write_bytes(mp3_frame * 4)
        tags = ID3()
        tags.add(TIT2(encoding=3, text="Original Title"))
        tags.add(TPE1(encoding=3, text="Original Artist"))
        tags.save(str(path))

    async def test_clean_editor_closes_immediately(self) -> None:
        from ui.dialogs import metadata_editor

        tasks = []
        track = _make_playable().track
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "clean.mp3"
            self._make_sample_mp3(audio)
            track.source_path = str(audio)
            page = _FakePage()
            with (
                mock.patch.object(metadata_editor, "show_dialog", side_effect=lambda _p, d: setattr(d, "open", True)),
                mock.patch.object(metadata_editor, "notify"),
                mock.patch.object(metadata_editor, "spawn_task", side_effect=tasks.append),
            ):
                dialog = metadata_editor.open_metadata_editor_dialog(page, track)
                await tasks.pop(0)
                self.assertTrue(dialog.modal)
                dialog._on_request_close()
                self.assertFalse(dialog.open)

    async def test_dirty_editor_guards_close_and_discard_preserves_file(self) -> None:
        from ui.dialogs import metadata_editor
        from ui.mobile.shell import handle_mobile_back

        tasks = []
        track = _make_playable().track
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "dirty.mp3"
            self._make_sample_mp3(audio)
            original_bytes = audio.read_bytes()
            track.source_path = str(audio)
            page = _FakePage()
            with (
                mock.patch.object(metadata_editor, "show_dialog", side_effect=lambda _p, d: setattr(d, "open", True)),
                mock.patch.object(metadata_editor, "notify"),
                mock.patch.object(metadata_editor, "spawn_task", side_effect=tasks.append),
            ):
                dialog = metadata_editor.open_metadata_editor_dialog(page, track)
                await tasks.pop(0)
                body = dialog.content.content
                discard_bar = body.controls[3]
                lyrics_field = body.controls[-1].controls[1]

                # Editar letra vuelve modal el diálogo (bloquea toque exterior)
                lyrics_field.value = "Línea editada sin guardar"
                lyrics_field.on_change(None)
                self.assertTrue(dialog.modal)
                self.assertFalse(discard_bar.visible)

                # Botón Atrás / Cancelar no cierra: muestra confirmación inline
                fake_ui = SimpleNamespace(page=page, player_bar=None, player_queue=None, _panel_biblioteca=None, _panel_buscar=None, _current_module=0)
                self.assertEqual(handle_mobile_back(fake_ui), "dialog")
                self.assertTrue(dialog.open)
                self.assertTrue(discard_bar.visible)

                # Seguir editando oculta el aviso y conserva cambios
                keep_btn, discard_btn = discard_bar.content.controls[1].controls
                keep_btn.on_click(None)
                self.assertFalse(discard_bar.visible)
                self.assertTrue(dialog.open)
                self.assertEqual(lyrics_field.value, "Línea editada sin guardar")

                # Cancelar + Descartar cierra y deja el archivo intacto
                dialog.actions[0].on_click(None)
                self.assertTrue(discard_bar.visible)
                discard_btn.on_click(None)
                self.assertFalse(dialog.open)
                self.assertEqual(audio.read_bytes(), original_bytes)

    async def test_save_writes_once_and_persists_lyrics(self) -> None:
        from engine import audio_metadata
        from services.lyrics import load_local_lyrics
        from ui.dialogs import metadata_editor

        tasks = []
        track = _make_playable().track
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "save_once.mp3"
            self._make_sample_mp3(audio)
            track.source_path = str(audio)
            page = _FakePage()
            write_calls = 0
            orig_write_lyrics = audio_metadata.write_lyrics

            def _counting_write_lyrics(*args, **kwargs):
                nonlocal write_calls
                write_calls += 1
                return orig_write_lyrics(*args, **kwargs)

            with (
                mock.patch.object(metadata_editor, "show_dialog", side_effect=lambda _p, d: setattr(d, "open", True)),
                mock.patch.object(metadata_editor, "notify"),
                mock.patch.object(metadata_editor, "spawn_task", side_effect=tasks.append),
                mock.patch.object(audio_metadata, "write_lyrics", side_effect=_counting_write_lyrics),
            ):
                dialog = metadata_editor.open_metadata_editor_dialog(page, track)
                await tasks.pop(0)
                body = dialog.content.content
                lyrics_field = body.controls[-1].controls[1]
                lyrics_field.value = "Guardada una vez"
                lyrics_field.on_change(None)

                # Doble clic en Guardar solo dispara una escritura
                save_btn = dialog.actions[1]
                save_btn.on_click(None)
                save_btn.on_click(None)
                self.assertEqual(len(tasks), 1)
                await tasks.pop(0)

                self.assertEqual(write_calls, 1)
                self.assertFalse(dialog.open)
                reloaded = load_local_lyrics(str(audio))
                self.assertIsNotNone(reloaded)
                self.assertIn("Guardada una vez", reloaded.plain_text)


class TestBarTitleMarquee(unittest.IsolatedAsyncioTestCase):
    async def test_long_title_starts_marquee_and_reduce_motion_skips_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
            ):
                page = _FakePage()
                bar = PlayerBar(page)
                bar.queue.set_tracks([_make_playable(1)], start_index=0)

                bar._sync_ui()
                task = bar._title_marquee_task
                self.assertIsNotNone(task)
                task.cancel()
                await asyncio.sleep(0)

                with mock.patch.object(settings_store, "get_reduce_motion", return_value=True):
                    bar._restart_title_marquee()
                self.assertIsNone(bar._title_marquee_task)

                # E5/E2: botón ⋮ en barra PC sigue al título y expone acciones según contexto
                self.assertTrue(bar._track_menu_btn.visible)
                long_pl = _make_playable(1)
                long_pl.track.name = "Título extremadamente largo para comprobar el tope del marquee"
                bar.queue.set_tracks([long_pl], start_index=0)
                bar._sync_ui()
                self.assertEqual(bar._meta_col.width, 224)  # título largo acotado para marquee
                from dataclasses import replace as _dc_replace

                short_pl = _dc_replace(_make_playable(1), is_stream=True, path="")
                short_pl.track.name = "Rex"
                short_pl.track.artist = "Art"
                short_pl.track.source_url = "https://open.spotify.com/track/1"
                bar.queue.set_tracks([short_pl], start_index=0)
                bar._app_state = SimpleNamespace(download_tracks=mock.MagicMock())
                bar._on_add_to_playlist = mock.MagicMock()
                bar._sync_ui()
                self.assertLess(bar._meta_col.width, 160)
                labels = [a.label for a in bar.build_active_track_actions()]
                self.assertGreaterEqual(len(labels), 5)

                bar.release()


class TestLyricsPaneAndSync(unittest.TestCase):
    def test_empty_state_when_no_track(self) -> None:
        page = SimpleNamespace(services=[], run_task=lambda *_a, **_k: None)
        bar = SimpleNamespace(
            queue=PlayQueue([]),
            subscribe=lambda _cb: None,
            position_ms=0,
            duration_ms=0,
            _lyrics_cache={},
        )
        pane = LyricsPane(page, bar, initially_visible=True)
        self.assertEqual(pane._status, "empty")
        self.assertFalse(pane._scroll_col.visible)
        self.assertTrue(pane._state_box.visible)

    def test_synced_lyrics_highlight_and_click_to_seek(self) -> None:
        item = _make_playable(1)
        seek_calls: list[int] = []
        bar = SimpleNamespace(
            queue=PlayQueue([item]),
            subscribe=lambda _cb: None,
            subscribe_position=lambda _cb: None,
            unsubscribe_position=lambda _cb: None,
            position_ms=0,
            duration_ms=180_000,
            seek_to=seek_calls.append,
            _lyrics_cache={},
        )
        res = _FakeLyricsResult(
            lines=[
                _FakeLyricLine(1000, "Primera línea"),
                _FakeLyricLine(5000, "Segunda línea"),
                _FakeLyricLine(9000, "Tercera línea"),
                _FakeLyricLine(14000, "Cuarta línea"),
            ],
            synced=True,
            source="local_lrc",
        )
        page = SimpleNamespace(services=[], run_task=lambda *_a, **_k: None)
        pane = LyricsPane(page, bar, initially_visible=True)
        pane._apply_result(res)

        self.assertEqual(pane._status, "synced")
        self.assertEqual(len(pane._line_controls), 4)

        from ui.theme.tokens import TEXT_MUTED, TEXT_PRIMARY

        # Posición 5200 ms -> línea índice 1 activa (TEXT_PRIMARY), pasada con fade out (0.28),
        # próximas legibles (0.58, 0.38), sin Container.opacity/saveLayer.
        pane.sync_position(5200, force=True)
        self.assertEqual(pane._active_idx, 1)
        self.assertEqual(pane._line_controls[1][1].color, TEXT_PRIMARY)
        self.assertEqual(pane._line_controls[0][1].color, ft.Colors.with_opacity(0.28, TEXT_MUTED))
        self.assertEqual(pane._line_controls[2][1].color, ft.Colors.with_opacity(0.58, TEXT_PRIMARY))
        self.assertEqual(pane._line_controls[3][1].color, ft.Colors.with_opacity(0.38, TEXT_MUTED))
        self.assertTrue(all(row.opacity == 1.0 and row.animate_opacity is None for row, *_ in pane._line_controls))

        # Clic en la tercera línea busca al timestamp exacto
        pane._line_controls[2][0].on_click(None)
        self.assertEqual(seek_calls, [9000])

    def test_long_lyrics_update_only_changed_rows_and_seek_long_once(self) -> None:
        bar = SimpleNamespace(queue=PlayQueue([]), position_ms=0, _lyrics_cache={})
        pane = LyricsPane(SimpleNamespace(), bar, initially_visible=True)
        lines = [_FakeLyricLine(i * 1000, f"Verso {i}") for i in range(350)]
        pane._apply_result(_FakeLyricsResult(lines=lines, synced=True))
        page = mock.Mock()
        with (
            mock.patch("ui.player.lyrics_pane.is_mounted", side_effect=lambda ctrl: ctrl is pane),
            mock.patch.object(LyricsPane, "page", new_callable=mock.PropertyMock, return_value=page),
            mock.patch.object(pane, "_safe_update") as whole,
            mock.patch.object(pane, "_request_scroll") as scroll,
        ):
            pane.sync_position(1000)
            self.assertEqual(page.update.call_count, 1)
            self.assertLessEqual(len(page.update.call_args.args), 6)
            whole.assert_not_called()
            pane.sync_position(1200)
            self.assertEqual(page.update.call_count, 1)
            self.assertEqual(scroll.call_count, 1)
            pane.sync_position(300000)
            whole.assert_called_once()
            self.assertEqual(page.update.call_count, 1)
            from ui.theme.tokens import TEXT_MUTED, TEXT_PRIMARY

            self.assertEqual(pane._line_controls[200][1].color, ft.Colors.with_opacity(0.06, TEXT_MUTED))
            self.assertEqual(pane._line_controls[300][1].color, TEXT_PRIMARY)
            self.assertEqual(pane._line_controls[302][1].color, ft.Colors.with_opacity(0.38, TEXT_MUTED))
            self.assertEqual(pane._line_controls[200][0].opacity, 1.0)
            self.assertIsNone(pane._line_controls[200][0].animate_opacity)
            pane.sync_position(2000)
            self.assertEqual(pane._line_controls[2][1].color, TEXT_PRIMARY)
            self.assertEqual(pane._line_controls[300][1].color, ft.Colors.with_opacity(0.24, TEXT_MUTED))
            self.assertEqual(pane._line_controls[0][1].color, ft.Colors.with_opacity(0.14, TEXT_MUTED))
            pane.sync_position(-1)
            expected_pre = ft.Colors.with_opacity(0.45, TEXT_MUTED)
            self.assertTrue(all(txt.color == expected_pre for _row, txt, *_ in pane._line_controls))
        pane.dispose()

    def test_hidden_lyrics_defer_cached_render_and_reopen_at_current_position(self) -> None:
        item = _make_playable(1)
        bar = SimpleNamespace(queue=PlayQueue([item]), position_ms=1000, _lyrics_cache={})
        pane = LyricsPane(SimpleNamespace(), bar)
        key = pane._track_key(item)
        bar._lyrics_cache[key] = _FakeLyricsResult(
            lines=[_FakeLyricLine(0, "Inicio"), _FakeLyricLine(1000, "Uno"), _FakeLyricLine(5000, "Dos")],
            synced=True,
        )
        with (
            mock.patch("ui.player.lyrics_pane._lyrics_enabled", return_value=True),
            mock.patch.object(pane, "_request_scroll") as scroll,
            mock.patch("ui.player.lyrics_pane.safe_update") as update,
        ):
            pane.refresh_track()
            self.assertEqual(pane._status, "empty")
            update.assert_not_called()
            pane.set_active_visibility(True, publish=False)
            self.assertEqual(pane._active_idx, 1)
            scroll.assert_called_once()
            update.assert_not_called()
            first = pane._line_controls[0][0]
            pane.set_active_visibility(False)
            bar.position_ms = 5000
            pane._on_position(5000, 10000)
            self.assertEqual(pane._active_idx, 1)
            pane.set_active_visibility(True, publish=False)
            self.assertEqual(pane._active_idx, 2)
            self.assertIs(pane._line_controls[0][0], first)
            self.assertAlmostEqual(pane._line_controls[2][0].opacity, 1.0)
            self.assertEqual(scroll.call_count, 2)
        pane.dispose()

    def test_autoscroll_coalesces_and_does_not_dispatch_when_hidden(self) -> None:
        async def _run() -> None:
            bar = SimpleNamespace(queue=PlayQueue([]), position_ms=0)
            pane = LyricsPane(SimpleNamespace(), bar, initially_visible=True)
            with (
                mock.patch("ui.player.lyrics_pane.is_mounted", return_value=True),
                mock.patch.object(pane._scroll_col, "scroll_to", new_callable=mock.AsyncMock) as scroll,
            ):
                pane._request_scroll("one", 120)
                pane._request_scroll("two", 0)
                await asyncio.sleep(0.04)
                scroll.assert_awaited_once()
                self.assertEqual(scroll.call_args.kwargs["scroll_key"], "two")
                pane._request_scroll("stale", 0)
                pane.set_active_visibility(False)
                await asyncio.sleep(0.04)
                scroll.assert_awaited_once()
            pane.dispose()

        asyncio.run(_run())

    def test_cancelled_autoscroll_does_not_reschedule(self) -> None:
        async def _run() -> None:
            from ui.components.base import _BG_TASKS

            bar = SimpleNamespace(queue=PlayQueue([]), position_ms=0)
            pane = LyricsPane(SimpleNamespace(), bar, initially_visible=True)
            with (
                mock.patch("ui.player.lyrics_pane.is_mounted", return_value=True),
                mock.patch.object(pane._scroll_col, "scroll_to", new_callable=mock.AsyncMock) as scroll,
            ):
                before = set(_BG_TASKS)
                pane._request_scroll("one", 120)
                spawned = [task for task in _BG_TASKS if task not in before]
                self.assertEqual(len(spawned), 1)
                await asyncio.sleep(0)
                spawned[0].cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await spawned[0]
                await asyncio.sleep(0.02)
                self.assertFalse(pane._scroll_pending)
                self.assertEqual([task for task in _BG_TASKS if task not in before], [])
                scroll.assert_not_awaited()
            pane.dispose()

        asyncio.run(_run())

    def test_lyrics_rows_rebuilt_without_freezing(self) -> None:
        """Un segundo render no debe congelar las filas (Flet reconcilia por key)."""
        from flet.controls.object_patch import ObjectPatch

        item = _make_playable(1)
        bar = SimpleNamespace(
            queue=PlayQueue([item]),
            subscribe=lambda _cb: None,
            subscribe_position=lambda _cb: None,
            unsubscribe_position=lambda _cb: None,
            position_ms=0,
            duration_ms=180_000,
            seek_to=lambda _ms: None,
            _lyrics_cache={},
        )
        res = _FakeLyricsResult(
            lines=[_FakeLyricLine(1000, "Uno"), _FakeLyricLine(5000, "Dos")],
            synced=True,
            source="local_lrc",
        )
        page = SimpleNamespace(services=[], run_task=lambda *_a, **_k: None)
        pane = LyricsPane(page, bar, initially_visible=True)
        pane._apply_result(res)
        first = [row for row, *_ in pane._line_controls]

        # Segundo render (cambio de pista): mismas posiciones, instancias nuevas
        pane._apply_result(res)
        second = [row for row, *_ in pane._line_controls]

        self.assertNotEqual(first[0].key, second[0].key)
        ObjectPatch.from_diff(list(first), list(second), control_cls=ft.Control)
        for row in second:
            self.assertFalse(hasattr(row, "_frozen"))
        pane.sync_position(5200, force=True)
        self.assertAlmostEqual(second[1].opacity, 1.0)

    def test_plain_instrumental_and_missing_service_states(self) -> None:
        item = _make_playable(2)
        bar = SimpleNamespace(
            queue=PlayQueue([item]),
            subscribe=lambda _cb: None,
            position_ms=0,
            duration_ms=180_000,
            _lyrics_cache={},
        )
        page = SimpleNamespace(services=[], run_task=lambda *_a, **_k: None)
        pane = LyricsPane(page, bar, initially_visible=True)

        pane._apply_result(_FakeLyricsResult(plain_text="Verso uno\nVerso dos", synced=False, source="embedded"))
        self.assertEqual(pane._status, "plain")
        self.assertTrue(pane._footer.visible)
        self.assertIn("Etiqueta embebida", pane._source_txt.value)

        pane._apply_result(_FakeLyricsResult(instrumental=True))
        self.assertEqual(pane._status, "instrumental")

        with mock.patch("ui.player.lyrics_pane._import_lyrics_service", return_value=None):
            pane.refresh_track(force_reload=True)
            self.assertEqual(pane._status, "none")

    def test_lyrics_disabled_or_provider_off_skips_fetch(self) -> None:
        item = _make_playable(4)
        bar = SimpleNamespace(
            queue=PlayQueue([item]),
            subscribe=lambda _cb: None,
            position_ms=0,
            duration_ms=180_000,
            _lyrics_cache={},
        )
        fake_svc = SimpleNamespace(get_lyrics=mock.Mock())
        page = SimpleNamespace(services=[], run_task=lambda *_a, **_k: None)
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
                mock.patch("ui.player.lyrics_pane._import_lyrics_service", return_value=fake_svc),
            ):
                pane = LyricsPane(page, bar, initially_visible=True)
                settings_store.save_settings({"lyrics_enabled": False})
                pane.refresh_track(force_reload=True)
                self.assertEqual(pane._status, "disabled")
                fake_svc.get_lyrics.assert_not_called()

                settings_store.save_settings({"lyrics_enabled": True, "lyrics_provider": "off"})
                pane.refresh_track(force_reload=True)
                self.assertEqual(pane._status, "disabled")
                fake_svc.get_lyrics.assert_not_called()

    def test_async_fetch_connects_to_lyrics_service_contract(self) -> None:
        async def _run() -> None:
            item = _make_playable(3)
            bar = SimpleNamespace(
                queue=PlayQueue([item]),
                subscribe=lambda _cb: None,
                position_ms=2500,
                duration_ms=180_000,
                _lyrics_cache={},
            )
            fake_svc = SimpleNamespace(
                get_lyrics=mock.Mock(
                    return_value=_FakeLyricsResult(
                        lines=[
                            _FakeLyricLine(1000, "Inicio"),
                            _FakeLyricLine(2000, "Medio"),
                        ],
                        synced=True,
                        source="lrclib",
                    )
                ),
                active_line_index=lambda lines, pos_ms: 1 if pos_ms >= 2000 else 0,
            )
            page = _FakePage()
            with mock.patch("ui.player.lyrics_pane._import_lyrics_service", return_value=fake_svc):
                pane = LyricsPane(page, bar, initially_visible=True)
                pane.refresh_track()
                await asyncio.sleep(0.05)

            self.assertEqual(pane._status, "synced")
            self.assertEqual(pane._active_idx, 1)
            fake_svc.get_lyrics.assert_called_once()

        asyncio.run(_run())


class TestLyricsPaneWords(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.reduce = False
        for patcher in (
            mock.patch("ui.player.lyrics_pane._is_reduce_motion", side_effect=lambda: self.reduce),
            mock.patch("ui.player.lyrics_pane.is_mounted", return_value=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.updates: list = []
        page = _FakePage()
        self.bar = SimpleNamespace(
            queue=PlayQueue([]), position_ms=0, duration_ms=180_000,
            is_playing=True, _lyrics_cache={}, seek_to=lambda _ms: None,
        )
        self.pane = LyricsPane(page, self.bar, initially_visible=True)
        self.addCleanup(self.pane.dispose)
        fake_page = mock.patch.object(
            LyricsPane, "page", new_callable=mock.PropertyMock,
            return_value=SimpleNamespace(update=lambda *c: self.updates.append(c)),
        )
        fake_page.start()
        self.addCleanup(fake_page.stop)
        words = (LyricWord(1000, "Uno "), LyricWord(2000, "dos "), LyricWord(3000, "tres"))
        self.pane._apply_result(LyricsResult(
            lines=[LyricLine(1000, "Uno dos tres", words), LyricLine(9000, "Fin")], synced=True,
        ))

    def _sung(self) -> int:
        return sum(clip.offset.x == 0 for _box, _dim, (clip, _inner) in self.pane._units)

    def _start(self, pos: int = 1100) -> None:
        """Activa la línea reproduciendo y pasa la espera de montaje."""
        self.pane.sync_position(pos)
        self.pane._word_hold = 0.0
        self.pane.sync_position(pos)

    def test_units_only_on_active_line_and_back_to_single_text(self) -> None:
        txt = self.pane._line_controls[0][1]
        slot = self.pane._line_slots[0]
        self.assertIs(slot.content, txt)
        self.assertIsNone(self.pane._line_slots[1])
        self.pane.sync_position(1100)
        self.assertIsInstance(slot.content, ft.Row)
        self.assertEqual((len(self.pane._units), self._sung()), (3, 0))  # monta pendiente
        self.pane.sync_position(1150)
        self.assertEqual(self._sung(), 0)  # aún sin construir en el cliente
        self.pane._word_hold = 0.0
        self.pane.sync_position(1200)
        self.assertEqual(self._sung(), 1)
        self.pane.sync_position(9100)
        self.assertIs(slot.content, txt)
        self.assertEqual((txt.value, self.pane._units), ("Uno dos tres", []))

    def test_word_step_updates_only_that_unit(self) -> None:
        self._start()
        self.updates.clear()
        self.pane.sync_position(2100)
        box, dim, (clip, inner) = self.pane._units[1]
        self.assertEqual(self.updates, [(box,)])
        self.assertEqual((box.offset.y, clip.offset.x, inner.offset.x), (0, 0, 0))
        # La capa tenue se retira entera: superpuesta, engorda bordes y tildes.
        self.assertEqual((dim[0].offset.x, dim[1].offset.x), (1, -1))
        self.assertEqual(clip.animate_offset.duration, 800)  # empezó 100 ms tarde
        self.assertEqual(self._sung(), 2)

    def test_late_tick_completes_skipped_words_quickly(self) -> None:
        self._start()
        self.updates.clear()
        self.pane.sync_position(3100)
        boxes = tuple(u[0] for u in self.pane._units[1:])
        self.assertEqual(self.updates, [boxes])
        self.assertEqual(self.pane._units[1][2][0].animate_offset.duration, MOTION_HOVER_MS)
        self.assertEqual(self.pane._units[2][2][0].animate_offset.duration, 800)  # empezó 100 ms tarde

    def test_seek_and_pause_show_words_complete(self) -> None:
        self.pane.sync_position(2100)  # entra a media línea
        self.assertEqual(self._sung(), 2)
        self.bar.is_playing = False
        self.pane.sync_position(3100)
        self.assertEqual(self._sung(), 3)

    def test_small_backstep_ignored_seek_applied(self) -> None:
        self._start()
        self.pane.sync_position(3100)
        self.pane.sync_position(2900)
        self.assertEqual(self._sung(), 3)
        self.pane.sync_position(1100)
        self.assertEqual(self._sung(), 1)

    def test_fill_duration_limits_and_speed(self) -> None:
        self._start()
        self.pane._line_words[0] = ((1000, "a "), (1050, "b "), (8700, "c"))
        self.assertEqual([self.pane._fill_ms(i) for i in range(3)], [120, 900, 300])
        self.bar.get_audio_effects = lambda: SimpleNamespace(speed=1.5)
        self.assertEqual(self.pane._fill_ms(2), 200)

    def test_syllables_group_and_cjk_split(self) -> None:
        words = tuple(
            LyricWord(i, text) for i, text in enumerate(("Ho", "la ", "mun", "do", "世", "界", "fin"))
        )
        self.assertEqual(
            _group_units(words),
            ((0, "Hola "), (2, "mundo"), (4, "世"), (5, "界"), (6, "fin")),
        )

    def test_reduce_motion_has_no_units(self) -> None:
        self.reduce = True
        self.pane.sync_position(2100)
        self.assertIs(self.pane._line_slots[0].content, self.pane._line_controls[0][1])
        self.assertEqual(self.pane._units, [])

    async def test_clock_advances_between_positions_and_stops(self) -> None:
        for stop in ("pause", "hide"):
            self.bar.is_playing = True
            self.pane._actively_visible = True
            self.pane._painted_ms = 0
            self.pane._on_position(1900, 180_000)
            clock = self.pane._word_clock_gen
            self.pane._on_position(1900, 180_000)
            self.assertEqual(self.pane._word_clock_gen, clock)
            await asyncio.sleep(0.25)
            self.assertEqual(self._sung(), 2, stop)
            if stop == "pause":
                self.bar.is_playing = False
            else:
                self.pane.set_active_visibility(False)
            await asyncio.sleep(0.6)
            self.assertEqual(self.pane._word_clock_gen, -1, stop)


class TestAmbientExtractionAndNowPlayingScene(unittest.TestCase):
    def test_extract_ambient_pair_oled_cap_and_grayscale_off(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # Portada bicolor brillante -> extrae 2 colores con tope OLED Y <= 0.0136
            color_img = Path(tmp) / "color.png"
            im = Image.new("RGB", (64, 64), (255, 40, 40))
            for x in range(32, 64):
                for y in range(64):
                    im.putpixel((x, y), (40, 140, 255))
            im.save(color_img)

            pair = extract_ambient_pair(color_img)
            self.assertIsNotNone(pair)
            for hex_col in pair:
                self.assertTrue(hex_col.startswith("#FF"))
                r = int(hex_col[3:5], 16)
                g = int(hex_col[5:7], 16)
                b = int(hex_col[7:9], 16)
                self.assertLessEqual(_rgb_luminance_y((r, g, b)), _OLED_MAX_Y + 1e-6)

            # Portada B/N -> sin píxeles cromáticos -> ambiente apagado (None)
            bw_img = Path(tmp) / "bw.png"
            bw = Image.new("RGB", (64, 64), (30, 30, 30))
            for x in range(32, 64):
                for y in range(64):
                    bw.putpixel((x, y), (200, 200, 200))
            bw.save(bw_img)
            self.assertIsNone(extract_ambient_pair(bw_img))

            # Portada 85% negra + 1 solo color vibrante -> extrae ese color y deriva par
            dark_red_img = Path(tmp) / "dark_red.png"
            dr = Image.new("RGB", (64, 64), (8, 8, 10))
            for x in range(20, 44):
                for y in range(20, 44):
                    dr.putpixel((x, y), (210, 35, 35))
            dr.save(dark_red_img)
            dr_pair = extract_ambient_pair(dark_red_img)
            self.assertIsNotNone(dr_pair)
            c1 = dr_pair[0]
            r1, g1, b1 = int(c1[3:5], 16), int(c1[5:7], 16), int(c1[7:9], 16)
            self.assertGreater(r1, g1 * 2)
            self.assertGreater(r1, b1 * 2)
            self.assertLessEqual(_rgb_luminance_y((r1, g1, b1)), _OLED_MAX_Y + 1e-6)
            self.assertGreater(_rgb_luminance_y((r1, g1, b1)), _OLED_MAX_Y * 0.7)

    def test_scene_open_close_focus_reduce_motion_and_thumb_trigger(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
            ):
                page = _FakePage()
                bar = PlayerBar(page)
                item = _make_playable(7)
                bar.queue.set_tracks([item], start_index=0)

                # Pulsar miniatura abre la escena en page.overlay
                bar._thumb_box.on_click(None)
                scene = bar._now_playing_scene
                self.assertIsInstance(scene, NowPlayingScene)
                self.assertTrue(scene.is_open)
                self.assertIn(scene, page.overlay)
                self.assertIsNone(scene.animate_opacity)
                self.assertEqual(scene.opacity, 1.0)

                # Con audio en reproducción y foco, el disco debe girar
                bar._audio_state = mock.MagicMock()
                from flet_audio import AudioState
                bar._audio_state = AudioState.PLAYING
                scene._apply_ambient_pair(("#FF100404", "#FF040814"))
                self.assertTrue(scene._should_spin_disc())
                self.assertTrue(scene._amb_blobs.visible)
                self.assertTrue(all(d.wanted for d in scene._amb_drivers))

                # Ventana sin foco pausa disco
                scene._on_window_event(SimpleNamespace(type="blur"))
                self.assertFalse(scene._should_spin_disc())
                self.assertFalse(any(d.wanted for d in scene._amb_drivers))

                scene._on_window_event(SimpleNamespace(type="focus"))
                self.assertTrue(scene._should_spin_disc())
                self.assertTrue(all(d.wanted for d in scene._amb_drivers))

                # reduce_motion frena disco y manchas, que siguen visibles
                settings_store.save_settings({"reduce_motion": True})
                scene._sync_motion_state()
                self.assertFalse(scene._should_spin_disc())
                self.assertFalse(any(d.wanted for d in scene._amb_drivers))
                self.assertTrue(scene._amb_blobs.visible)

                # scene_show_disc=False oculta el disco; scene_ambient_bg=False apaga ambiente
                settings_store.save_settings({
                    "reduce_motion": False,
                    "scene_show_disc": False,
                    "scene_ambient_bg": False,
                })
                scene._sync_motion_state()
                self.assertFalse(scene._disc_holder.visible)
                self.assertFalse(scene._amb_host.visible)
                self.assertFalse(scene._amb_blobs.visible)

                # Escape cierra la escena
                scene._on_keyboard_event(SimpleNamespace(key="Escape"))
                self.assertFalse(scene.is_open)

                bar.release()

    def test_scene_layout_matrix_across_widths_panel_and_tab(self) -> None:
        from ui.player import now_playing_scene as nps
        from ui.player.player_queue import QUEUE_RENDER_WINDOW
        from ui.player.now_playing_scene import _LEFT_COL_W, _RIGHT_COL_W
        from ui.player.player_queue import _TAB_COLA, _TAB_LETRA

        t = float(nps.SCENE_COMPACT_MAX_W)
        # (ancho, panel, pestaña, izq_visible, izq_width, izq_expand,
        #  der_visible, der_width, der_expand)
        cases = (
            (t + 200, True, _TAB_LETRA, True, _LEFT_COL_W, None, True, _RIGHT_COL_W, None),
            (t + 200, True, _TAB_COLA, True, _LEFT_COL_W, None, True, _RIGHT_COL_W, None),
            (t + 200, False, _TAB_LETRA, True, _LEFT_COL_W, None, False, 0, None),
            (t + 1, True, _TAB_LETRA, True, _LEFT_COL_W, None, True, _RIGHT_COL_W, None),
            (t - 1, True, _TAB_LETRA, False, None, True, True, None, True),
            (t - 200, True, _TAB_LETRA, False, None, True, True, None, True),
            (t - 200, True, _TAB_COLA, False, None, True, True, None, True),
            (t - 200, False, _TAB_COLA, True, None, True, False, None, True),
        )
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
            ):
                page = _FakePage()
                bar = PlayerBar(page)
                bar.queue.set_tracks([_make_playable(1), _make_playable(2)], start_index=0)
                bar._thumb_box.on_click(None)
                scene = bar._now_playing_scene

                for width, show, tab, lv, lw, le, rv, rw, re_ in cases:
                    scene._scene_w = float(width)
                    scene._show_right_setting = show
                    scene.set_tab(tab)
                    scene._apply_right_panel()
                    label = f"w={width} panel={show} tab={tab}"
                    self.assertEqual(scene._left_col.visible, lv, label)
                    self.assertEqual(scene._left_col.width, lw, label)
                    self.assertEqual(scene._left_col.expand, le, label)
                    self.assertEqual(scene._right_col.visible, rv, label)
                    self.assertEqual(scene._right_col.width, rw, label)
                    self.assertEqual(scene._right_col.expand, re_, label)
                    self.assertEqual(
                        scene._compact_header.visible, bool(show and width < t), label
                    )
                    # Escritorio: la × superior izquierda se mantiene también en
                    # anchos compactos; el handle de swipe es solo de Android.
                    self.assertTrue(scene._close_btn_wrap.visible, label)
                    self.assertFalse(scene._drag_handle_wrap.visible, label)
                    self.assertEqual(scene._left_col.max_width, _LEFT_COL_W, label)

                # Comportamiento toggle estilo Apple Music (dos botones en el dock inferior)
                scene._scene_w = t - 200
                scene._show_right_setting = False
                scene._apply_right_panel()
                self.assertTrue(scene._left_col.visible)
                self.assertFalse(scene._right_col.visible)

                # En Android manda el handle de swipe-down y se oculta la ×.
                scene._scene_w = t + 200
                with mock.patch.dict(os.environ, {"FLET_APP_STORAGE_DATA": "/tmp/app-data"}):
                    scene._apply_right_panel()
                self.assertFalse(scene._close_btn_wrap.visible)
                self.assertTrue(scene._drag_handle_wrap.visible)
                scene._scene_w = t - 200

                # Pulsar Letra abre el panel en Letra y muestra la mini-cabecera compacta
                scene._lyrics_mode_btn.on_click(None)
                self.assertTrue(scene._show_right_setting)
                self.assertEqual(scene.active_tab, _TAB_LETRA)
                self.assertFalse(scene._left_col.visible)
                self.assertTrue(scene._right_col.visible)
                self.assertTrue(scene._compact_header.visible)
                self.assertTrue(scene._letra_view.visible)
                self.assertFalse(scene._cola_view.visible)

                # Pulsar Cola cambia directamente a Cola sin cerrar el panel
                scene._queue_mode_btn.on_click(None)
                self.assertTrue(scene._show_right_setting)
                self.assertEqual(scene.active_tab, _TAB_COLA)
                self.assertFalse(scene._letra_view.visible)
                self.assertTrue(scene._cola_view.visible)

                # Volver a pulsar Cola (el botón activo) cierra el panel y devuelve al reproductor
                scene._queue_mode_btn.on_click(None)
                self.assertFalse(scene._show_right_setting)
                self.assertTrue(scene._left_col.visible)
                self.assertFalse(scene._right_col.visible)
                self.assertFalse(scene._compact_header.visible)

                # Con movimiento reducido no se anima el despliegue ni el cambio de portada
                scene._reduce_motion_setting = True
                scene._scene_w = t + 200
                scene._show_right_setting = True
                scene._apply_right_panel()
                self.assertIsNone(scene._right_col.animate)
                self.assertEqual(scene._right_col.width, _RIGHT_COL_W)

                # Cola larga: mantiene ventana acotada sin botón «Mostrar más»
                long_tracks = [_make_playable(i) for i in range(QUEUE_RENDER_WINDOW + 15)]
                bar.queue.set_tracks(long_tracks, start_index=0)
                scene.toggle_panel(_TAB_COLA) if scene.active_tab != _TAB_COLA else scene.refresh()
                self.assertEqual(len(scene._queue_list.controls), QUEUE_RENDER_WINDOW)

                # El observador ignora anchos nulos o cambios menores a 4 px
                stable = scene._scene_w
                scene._on_scene_resize(SimpleNamespace(width=0))
                self.assertEqual(scene._scene_w, stable)
                scene._on_scene_resize(SimpleNamespace(width=stable + 1))
                self.assertEqual(scene._scene_w, stable)
                scene._on_scene_resize(SimpleNamespace(width=stable + 50))
                self.assertEqual(scene._scene_w, stable + 50)

                # C3: SafeArea respeta el inset inferior (barra de 3 botones o gestos)
                self.assertIsInstance(scene._safe_area, ft.SafeArea)
                self.assertTrue(scene._safe_area.avoid_intrusions_bottom)
                self.assertTrue(scene._safe_area.maintain_bottom_view_padding)

                # C2: swipe-down desde cualquier punto del área de escena cierra en compacto
                scene._scene_w = 390
                scene.open()
                self.assertTrue(scene.is_open)
                # Arrastre corto no cierra y resetea offset
                scene._scene_swipe_detector.on_vertical_drag_update(SimpleNamespace(delta_y=20.0, local_delta=None))
                scene._scene_swipe_detector.on_vertical_drag_end(SimpleNamespace(primary_velocity=0.0))
                self.assertTrue(scene.is_open)
                self.assertEqual(scene._body.offset, ft.Offset(0, 0))
                # Arrastre suficiente cierra la escena
                scene._scene_swipe_detector.on_vertical_drag_update(SimpleNamespace(delta_y=64.0, local_delta=None))
                scene._scene_swipe_detector.on_vertical_drag_end(SimpleNamespace(primary_velocity=0.0))
                self.assertFalse(scene.is_open)

                # La portada en Reproduciendo queda limpia sin badge de calidad superpuesto
                self.assertIs(scene._cover_box.content, scene._cover_thumb)
                self.assertFalse(hasattr(scene, "_format_badge"))

                bar.release()

    def test_bar_mini_disc_and_scene_disc_spin_with_playback(self) -> None:
        import flet.canvas as cv
        from flet_audio import AudioState
        from ui.player.bar_layout import VinylDisc

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
            ):
                page = _FakePage()
                bar = PlayerBar(page)
                self.assertIsInstance(bar._disc_peek, VinylDisc)
                self.assertTrue(bar._disc_peek._compact)
                rot_mini = bar._disc_peek._rotator.content
                self.assertIsInstance(rot_mini, (ft.Image, cv.Canvas))
                if isinstance(rot_mini, ft.Image):
                    self.assertIsInstance(rot_mini.src, bytes)
                    self.assertTrue(rot_mini.src.startswith(b"\x89PNG"))
                else:
                    self.assertTrue(any(isinstance(s, cv.Arc) for s in rot_mini.shapes))
                self.assertFalse(bar._disc_peek._should_spin)

                # Al reproducir en vista normal, el mini disco gira; al pausar o con reduce_motion, frena
                bar._audio_state = AudioState.PLAYING
                bar._sync_ui()
                self.assertTrue(bar._disc_peek._should_spin)

                settings_store.save_settings({"reduce_motion": True})
                bar._sync_ui()
                self.assertFalse(bar._disc_peek._should_spin)

                settings_store.save_settings({"reduce_motion": False})
                bar._sync_ui()
                self.assertTrue(bar._disc_peek._should_spin)

                bar._audio_state = AudioState.PAUSED
                bar._sync_ui()
                self.assertFalse(bar._disc_peek._should_spin)

                # La escena Reproduciendo reutiliza VinylDisc con arcos exteriores visibles
                bar._thumb_box.on_click(None)
                scene = bar._now_playing_scene
                self.assertIsInstance(scene._disc, VinylDisc)
                self.assertFalse(scene._disc._compact)
                rot_big = scene._disc._rotator.content
                self.assertIsInstance(rot_big, (ft.Image, cv.Canvas))
                if isinstance(rot_big, ft.Image):
                    self.assertIsInstance(rot_big.src, bytes)
                    self.assertTrue(rot_big.src.startswith(b"\x89PNG"))
                else:
                    self.assertTrue(any(isinstance(s, cv.Arc) for s in rot_big.shapes))

                bar.release()
                self.assertFalse(bar._disc_peek._should_spin)


class TestSceneMotionAndCovering(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (
            mock.patch.object(settings_store, "SETTINGS_JSON", Path(tmp.name) / "s.json"),
            mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
            mock.patch("ui.mobile.is_android", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = _FakePage()
        self.page._ui_scale_host = ft.Container()
        self.bar = PlayerBar(self.page)
        self.bar.queue.set_tracks([_make_playable(3)], start_index=0)
        self.addCleanup(self.bar.release)

    def _play(self) -> None:
        from flet_audio import AudioState

        self.bar._audio_state = AudioState.PLAYING

    async def _open(self) -> NowPlayingScene:
        self.bar.open_now_playing_scene()
        return self.bar._now_playing_scene

    async def test_opening_while_playing_with_late_ack_ends_spinning(self) -> None:
        self._play()
        with (
            mock.patch("ui.player.motion_driver.is_mounted", return_value=True),
            mock.patch("ui.player.motion_driver.safe_update", return_value=True),
            mock.patch("ui.player.motion_driver.control_page", return_value=self.page),
        ):
            scene = await self._open()
            await asyncio.sleep(1.0)  # el cliente monta tarde: sin acuse
            driver = scene._disc._driver
            self.assertEqual(driver.phase, "kick")
            await asyncio.sleep(0.15)
            for _ in range(20):
                if driver._elapsed_ms() >= 130:
                    break
                await asyncio.sleep(0.05)
            scene._disc._rotator.on_animation_end(SimpleNamespace(data="rotation"))
            self.assertEqual(driver.phase, "span")
            self.assertFalse(self.bar._disc_peek._should_spin)
            scene.close()
            self.assertFalse(driver.wanted)
            self.assertTrue(self.bar._disc_peek._should_spin)
            self.assertFalse(any(d.wanted for d in scene._amb_drivers))
            self.bar._disc_peek.set_spinning(False)

    async def test_progress_tick_does_not_spin_bar_disc_under_scene(self) -> None:
        self._play()
        scene = await self._open()
        self.bar._update_progress_visual(1000)
        self.assertFalse(self.bar._disc_peek._should_spin)
        scene.close()

    async def test_mobile_mini_disc_follows_the_bar_disc_conditions(self) -> None:
        from ui.mobile.mini_player import MobileMiniPlayer

        self._play()
        mini = MobileMiniPlayer(self.page, self.bar)
        disc = mini._disc
        self.assertTrue(disc._should_spin)

        scene = await self._open()
        self.assertFalse(disc._should_spin)
        self.bar._update_progress_visual(1000)
        self.assertFalse(disc._should_spin)
        scene.close()
        self.assertTrue(disc._should_spin)

        self.bar.set_window_focused(False)
        self.assertFalse(disc._should_spin)
        self.bar.set_window_focused(True)
        self.assertTrue(disc._should_spin)

        self.bar.set_ui_suspended(True)
        self.assertFalse(disc._should_spin)
        self.bar.set_ui_suspended(False)
        self.assertTrue(disc._should_spin)

        for reduce in (True, False):
            settings_store.save_settings({"reduce_motion": reduce})
            self.bar._sync_bar_motion()
            self.assertEqual(disc._should_spin, not reduce)
            self.assertEqual(self.bar._disc_peek._should_spin, not reduce)
        settings_store.save_settings({"reduce_motion": True})
        mini.sync_from_player()
        self.assertFalse(disc._should_spin)

        mini.dispose()
        self.assertNotIn(mini._on_disc_motion, self.bar._disc_listeners)

    async def test_background_host_stops_painting_and_is_always_restored(self) -> None:
        host = self.page._ui_scale_host
        scene = await self._open()
        self.assertEqual(host.opacity, 1.0)
        await asyncio.sleep(0.5)
        self.assertEqual(host.opacity, 0.0)
        self.assertTrue(host.visible)
        self.assertIsNone(host.animate_opacity)
        scene.close()
        self.assertEqual(host.opacity, 1.0)
        # Reapertura y cierre rápidos: la tarea vieja no oculta la app.
        scene.open()
        scene.close()
        await asyncio.sleep(0.5)
        self.assertEqual(host.opacity, 1.0)
        scene.open()
        await asyncio.sleep(0.5)
        scene.dispose()
        self.assertEqual(host.opacity, 1.0)

    async def test_ambient_layout_and_conditions(self) -> None:
        from ui.player.scene_ambient import _BLOBS

        self._play()
        scene = await self._open()
        scene._apply_ambient_pair(("#FF100404", "#FF040814"))
        self.assertTrue(scene._amb_blobs.visible)  # sin fondo difuminado
        self.assertFalse(scene._amb_host.visible)
        self.assertTrue(all(d.wanted for d in scene._amb_drivers))
        for width, height in ((1584, 891), (844, 390), (390, 844)):
            scene._layout_ambient(width, height)
            for driver, (ax, ay, radius, *_rest) in zip(scene._amb_drivers, _BLOBS):
                blob = driver.control
                self.assertAlmostEqual(blob.width, 2 * radius * min(width, height))
                self.assertAlmostEqual(blob.left + blob.width / 2, (ax + 1) / 2 * width)
                self.assertAlmostEqual(blob.top + blob.height / 2, (ay + 1) / 2 * height)
                self.assertEqual(blob.content.content.width, blob.width)
                self.assertIsNone(blob.rotate)
        self.bar._audio_state = None
        scene._sync_motion_state()
        self.assertFalse(any(d.wanted for d in scene._amb_drivers))
        scene.close()

    def test_blob_png_fades_to_zero_and_waypoints_are_subtle(self) -> None:
        import io
        import math

        from ui.player.scene_ambient import _BLOBS, _blob_colors, _blob_png

        png = _blob_png("#FF402010", 1.0, 0)
        with Image.open(io.BytesIO(png)) as img:
            alpha = img.getchannel("A")
            side = img.width
            self.assertEqual({alpha.getpixel((i, 0)) for i in range(side)}, {0})
            self.assertEqual({alpha.getpixel((0, i)) for i in range(side)}, {0})
            self.assertGreater(alpha.getpixel((side // 2, side // 2)), 240)
        self.assertEqual(_blob_colors(("#FF100000", "#FF000010"))[2], "#FF080008")
        for *_geometry, points in _BLOBS:
            for i, (x, y, scale) in enumerate(points):
                nx, ny, _ = points[(i + 1) % len(points)]
                self.assertTrue(0.06 <= math.hypot(nx - x, ny - y) <= 0.12)
                self.assertTrue(0.95 <= scale <= 1.1)


class TestSpectrumRepeatAndQueueEnhancements(unittest.TestCase):
    def test_compute_spectrum_from_pcm_and_resample(self) -> None:
        from array import array
        import math
        from engine.audio_spectrum import compute_spectrum_from_pcm

        # Genera 0.5 s de onda sinusoidal de 440 Hz a 8000 Hz
        sr = 8000
        pcm = array("h", (int(20000 * math.sin(2.0 * math.pi * 440.0 * i / sr)) for i in range(sr // 2)))
        spec = compute_spectrum_from_pcm(pcm.tobytes(), sample_rate=sr, bands=16, fps=12)
        self.assertIsNotNone(spec)
        self.assertGreaterEqual(len(spec.frames), 4)
        bars = spec.sample_at(200, 10)
        self.assertIsNotNone(bars)
        self.assertEqual(len(bars), 10)
        self.assertGreater(max(bars), 0.7)

    def test_repeat_button_preserves_accent_on_hover_and_shows_dot(self) -> None:
        from core.playback import RepeatMode
        from ui.theme.icons import PIcons
        from ui.theme.tokens import ACCENT, TEXT_MUTED

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
            ):
                page = _FakePage()
                bar = PlayerBar(page)
                self.assertEqual(bar._lyrics_btn.icon_text.value, PIcons.QUOTES)

                bar.queue.repeat = RepeatMode.ALL
                bar._sync_ui()
                self.assertEqual(bar._repeat_btn.icon_text.color, ACCENT)
                self.assertEqual(bar._repeat_btn._base_icon_color, ACCENT)
                self.assertTrue(bar._repeat_dot.visible)

                bar.queue.repeat = RepeatMode.ONE
                bar._sync_ui()
                self.assertEqual(bar._repeat_btn.icon_text.value, PIcons.REPEAT_ONCE)
                self.assertEqual(bar._repeat_btn._base_icon_color, ACCENT)
                self.assertTrue(bar._repeat_dot.visible)

                bar.queue.repeat = RepeatMode.OFF
                bar._sync_ui()
                self.assertEqual(bar._repeat_btn._base_icon_color, TEXT_MUTED)
                self.assertFalse(bar._repeat_dot.visible)

                bar.release()

    def test_persist_playback_state_keeps_more_than_50_tracks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            saved_payloads: list[dict] = []
            tracks = []
            from dataclasses import replace

            for idx in range(75):
                p = Path(tmp) / f"song_{idx}.mp3"
                p.touch()
                it = _make_playable(idx)
                it.track.source_path = str(p)
                tracks.append(replace(it, path=str(p)))

            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
                mock.patch.object(settings_store, "set_last_playback", side_effect=saved_payloads.append),
            ):
                bar = PlayerBar(_FakePage())
                bar.queue.set_tracks(tracks, start_index=0)
                bar._persist_playback_state(sync=True)
                self.assertEqual(len(saved_payloads), 1)
                self.assertEqual(len(saved_payloads[0]["queue_items"]), 75)
                bar.release()

    def test_queue_row_has_context_menu_and_compact_height(self) -> None:
        from ui.player.player_queue import QUEUE_ROW_H, build_queue_row

        bar = SimpleNamespace(
            queue=PlayQueue([_make_playable(1), _make_playable(2)]),
            select_queue_index=lambda _i: None,
            remove_queue_index=lambda _i: None,
            move_queue_item=lambda _a, _b: None,
            play_queue_item_next=lambda _i: None,
            toggle_favorite_for_item=lambda _it: None,
            is_item_favorite=lambda _it: False,
            open_metadata_editor_for_item=lambda _it: None,
            _on_add_to_playlist=lambda _tr: None,
            _page_ref=_FakePage(),
        )
        row = build_queue_row(0, bar.queue.ordered_tracks()[0], True, bar, key_prefix="t1")
        self.assertEqual(row.height, QUEUE_ROW_H)
        self.assertIsInstance(row.content, ft.GestureDetector)
        self.assertIsNotNone(row.content.on_secondary_tap_down)

    def test_now_playing_tech_line_and_overlay_accessibility_scale_i4_f5(self) -> None:
        from core.playback import PlayableTrack
        from ui.components.widgets import apply_accessibility_theme
        from ui.player.now_playing_scene import NowPlayingScene

        stream_item = PlayableTrack(
            track=Track(id="1", name="Song 1", artist="Artist 1", album="Alb", duration="3:00", img_url="", platform="Spotify"),
            path="https://example.com/audio.m4a",
            container="m4a",
            codec="mp4a.40.2",
            bitrate_kbps=131,
            is_stream=True,
        )
        local_item = PlayableTrack(
            track=Track(id="2", name="Song 2", artist="Artist 2", album="Alb", duration="3:00", img_url="", platform="Local"),
            path="/tmp/song.flac",
            container="flac",
            codec="flac",
            bitrate_kbps=940,
            sample_rate=44100,
            is_stream=False,
        )
        s_line = NowPlayingScene._format_tech_line(stream_item)
        l_line = NowPlayingScene._format_tech_line(local_item)
        self.assertIn("M4A · AAC", s_line)
        self.assertIn("131 kbps", s_line)
        self.assertIn("FLAC", l_line)
        self.assertIn("940 kbps", l_line)
        self.assertIn("44.1 kHz", l_line)

        # F5: apply_accessibility_theme reescala overlays aunque exista _ui_scale_host
        from unittest.mock import patch
        from ui.components.widgets import app_text

        page = _FakePage()
        page._ui_scale_host = ft.Container()
        overlay_txt = app_text("Overlay", size=14)
        page.overlay.append(ft.Container(content=overlay_txt))
        with patch("services.settings_store.get_font_scale", return_value=125), patch(
            "services.settings_store.get_ui_scale", return_value=110
        ):
            apply_accessibility_theme(page)
        self.assertGreater(overlay_txt.size, 14)

    def test_ambient_tinting_pause_reopen_dark_bw_and_transient_miss(self) -> None:
        """Verifica los escenarios críticos del tintado ambiental en Reproduciendo."""
        from unittest.mock import patch
        import flet_audio as fta
        from ui.player.now_playing_scene import NowPlayingScene
        from ui.player.player_bar import PlayerBar

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                settings_path = Path(tmp) / "settings.json"
                color_a = Path(tmp) / "color_a.png"
                im_a = Image.new("RGB", (64, 64), (210, 40, 40))
                for x in range(32, 64):
                    for y in range(64):
                        im_a.putpixel((x, y), (30, 120, 230))
                im_a.save(color_a)

                dark_subtle = Path(tmp) / "dark_subtle.png"
                im_dark = Image.new("RGB", (64, 64), (4, 4, 4))
                # 16 píxeles con tono azul marino oscuro (s ~0.35, v ~0.07)
                for x in range(28, 32):
                    for y in range(28, 32):
                        im_dark.putpixel((x, y), (10, 12, 18))
                im_dark.save(dark_subtle)

                bw_img = Path(tmp) / "bw.png"
                Image.new("RGB", (64, 64), (20, 20, 20)).save(bw_img)

                # Portada oscura con tono sutil sí extrae tinte; B/N pura sigue en None
                self.assertIsNotNone(extract_ambient_pair(dark_subtle))
                self.assertIsNone(extract_ambient_pair(bw_img))

                with (
                    patch.object(settings_store, "SETTINGS_JSON", settings_path),
                    patch.object(settings_store, "ensure_config_dir", lambda: None),
                ):
                    page = _FakePage()
                    bar = PlayerBar(page)
                    it_a = _make_playable(1)
                    it_a.track.img_url = str(color_a)
                    it_bw = _make_playable(2)
                    it_bw.track.img_url = str(bw_img)
                    it_miss = _make_playable(3)
                    it_miss.track.img_url = "https://example.invalid/transient.jpg"

                    bar.queue.set_tracks([it_a, it_bw, it_miss], start_index=0)
                    bar._audio_state = fta.AudioState.PLAYING
                    scene = NowPlayingScene(page, bar)

                    # 1) Abrir antes de on_size_change: blobs reciben geometría numérica
                    scene.open()
                    for _ in range(25):
                        if scene._amb_blobs.visible:
                            break
                        await asyncio.sleep(0.02)
                    self.assertTrue(scene._amb_blobs.visible)
                    self.assertIsNotNone(scene._amb_active_pair)
                    for drv in scene._amb_drivers:
                        self.assertIsNotNone(drv.control.width)
                        self.assertIsNotNone(drv.control.left)

                    # 2) Cerrar, pausar fuera de Reproduciendo y volver a entrar: sigue tintado
                    scene.close()
                    bar._audio_state = fta.AudioState.PAUSED
                    scene.open()
                    await asyncio.sleep(0.05)
                    self.assertTrue(scene._amb_blobs.visible)
                    self.assertIsNotNone(scene._amb_active_pair)
                    for drv in scene._amb_drivers:
                        self.assertIsInstance(drv.control.content.content, ft.Image)
                        self.assertIsNotNone(drv.control.content.content.width)

                    # 3) Canción B/N/negra (None) -> canción con color: recupera el tinte
                    bar.queue.select(1)
                    scene.refresh()
                    await asyncio.sleep(0.08)
                    self.assertIsNone(scene._amb_active_pair)
                    self.assertFalse(scene._amb_blobs.visible)

                    bar.queue.select(0)
                    scene.refresh()
                    await asyncio.sleep(0.08)
                    self.assertIsNotNone(scene._amb_active_pair)
                    self.assertTrue(scene._amb_blobs.visible)

                    # 4) Fallo transitorio de descarga no cachea None permanentemente
                    bar.queue.select(2)
                    with patch("ui.player.scene_ambient._resolve_local_cover", return_value=None):
                        scene.refresh()
                        await asyncio.sleep(0.08)
                    self.assertNotIn(it_miss.track.img_url, scene._amb_cache)
                    with patch("ui.player.scene_ambient._resolve_local_cover", return_value=color_a):
                        scene._refresh_ambient_for_cover(it_miss.track.img_url)
                        await asyncio.sleep(0.08)
                    self.assertIsNotNone(scene._amb_active_pair)
                    self.assertTrue(scene._amb_blobs.visible)

                    scene.dispose()
                    bar.release()

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
