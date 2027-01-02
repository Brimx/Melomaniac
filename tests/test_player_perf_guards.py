"""Pruebas unitarias para los guardas de rendimiento de PlayerBar."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet_audio as fta

from ui.player.player_bar import PlayerBar


def _make_stub_bar() -> PlayerBar:
    bar = PlayerBar.__new__(PlayerBar)
    bar._page_ref = SimpleNamespace(width=1280)
    bar._disposed = False
    bar._audio_state = fta.AudioState.PLAYING
    bar._position_ms = 0
    bar._duration_ms = 240_000
    bar._track_width = 240.0
    bar._scrubbing = False
    bar._window_focused = True
    bar._now_playing_scene = None
    bar._ab_a_ms = None
    bar._ab_b_ms = None
    bar._crossfade_triggered = False
    bar._pos_listeners = []
    bar._last_notified_pos = (-1, -1)
    bar._last_rendered_pos_txt = ""
    bar._last_rendered_dur_txt = ""
    bar._last_rendered_fill_w = -1.0
    bar._progress_fill = MagicMock(width=0.0)
    bar._time_pos_txt = MagicMock(value="0:00")
    bar._time_dur_txt = MagicMock(value="0:00")
    bar._disc_peek = MagicMock()
    bar._viz_left = SimpleNamespace(visible=False, set_resting=MagicMock(), update=MagicMock())
    bar._viz_right = SimpleNamespace(visible=False, set_resting=MagicMock(), update=MagicMock())
    bar._cava_task = None
    bar._title_marquee_seq = 0
    bar._title_marquee_task = None
    bar._marquee_title = None
    bar.queue = SimpleNamespace(current=None)
    return bar


class TestPlayerPerfGuards(unittest.TestCase):
    def test_skips_bar_updates_when_scene_covers_bar(self) -> None:
        bar = _make_stub_bar()
        bar._now_playing_scene = SimpleNamespace(is_open=True)
        seen: list[tuple[int, int]] = []
        bar.subscribe_position(lambda pos, dur: seen.append((pos, dur)))

        bar._update_progress_visual(12_000)

        bar._progress_fill.update.assert_not_called()
        bar._time_pos_txt.update.assert_not_called()
        bar._time_dur_txt.update.assert_not_called()
        self.assertEqual(seen, [(12_000, 240_000)])

    def test_dedupes_text_and_subpixel_fill_updates(self) -> None:
        bar = _make_stub_bar()
        with patch("services.settings_store.get_reduce_motion", return_value=False):
            # 4 ticks dentro del mismo segundo (1100..1700 ms): ni pos ni restante cambian de mm:ss
            bar._update_progress_visual(1100)
            bar._update_progress_visual(1300)
            bar._update_progress_visual(1500)
            bar._update_progress_visual(1700)
            self.assertEqual(bar._time_pos_txt.update.call_count, 1)
            self.assertEqual(bar._time_dur_txt.update.call_count, 1)
            self.assertEqual(bar._progress_fill.update.call_count, 1)

            # Al pasar al siguiente segundo (2100 ms), delta = 1.0 px >= 0.75 y cambian ambos mm:ss
            bar._update_progress_visual(2100)
            self.assertEqual(bar._time_pos_txt.update.call_count, 2)
            self.assertEqual(bar._time_dur_txt.update.call_count, 2)
            self.assertEqual(bar._progress_fill.update.call_count, 2)

    def test_window_blur_pauses_disc_and_cava(self) -> None:
        bar = _make_stub_bar()
        bar._viz_left.visible = True
        with (
            patch("services.settings_store.get_reduce_motion", return_value=False),
            patch("ui.mobile.is_android", return_value=False),
            patch("ui.mobile.is_compact", return_value=False),
        ):
            self.assertTrue(bar._cava_can_animate())
            bar.set_window_focused(False)
            self.assertFalse(bar._cava_can_animate())
            bar._disc_peek.ensure_spinning.assert_called_with(False)

            bar.set_window_focused(True)
            self.assertTrue(bar._cava_can_animate())
            bar._disc_peek.ensure_spinning.assert_called_with(True)

    def test_adaptive_ticker_fast_only_when_needed(self) -> None:
        bar = _make_stub_bar()
        with (
            patch("services.settings_store.get_fade_seconds", return_value=0),
            patch("ui.mobile.is_android", return_value=False),
            patch("ui.mobile.is_compact", return_value=False),
        ):
            self.assertFalse(bar._needs_fast_ticker())

            class _FakeLyrics:
                actively_visible = True
                _status = "synced"  # el atributo real de LyricsPane

                def on_pos(self, _p: int, _d: int) -> None:
                    pass

            pane = _FakeLyrics()
            bar.subscribe_position(pane.on_pos)
            self.assertTrue(bar._needs_fast_ticker())

            pane.actively_visible = False
            self.assertFalse(bar._needs_fast_ticker())

            bar._ab_a_ms = 10_000
            bar._ab_b_ms = 20_000
            self.assertTrue(bar._needs_fast_ticker())

    def test_bar_cava_uses_two_paths_and_reuses_elements_across_steps(self) -> None:
        from ui.player.bar_layout import BarCavaVisualizer

        viz = BarCavaVisualizer(mirror=False)
        viz.set_width(180.0)
        self.assertTrue(viz.visible)
        self.assertGreater(viz._bar_count, 6)
        self.assertEqual(len(viz._canvas.shapes), 2)
        prim_before = viz._primary_path.elements
        sec_before = viz._secondary_path.elements
        self.assertEqual(len(prim_before) + len(sec_before), viz._bar_count * 2)

        viz.step(1.0, playing=True)
        viz.step(1.3, playing=True)
        self.assertIs(viz._primary_path.elements, prim_before)
        self.assertIs(viz._secondary_path.elements, sec_before)

    def test_title_marquee_respects_focus_scene_and_track(self) -> None:
        bar = _make_stub_bar()
        with patch("services.settings_store.get_reduce_motion", return_value=False):
            # Sin pista cargada no corre
            self.assertFalse(bar._title_marquee_can_run())
            bar.queue.current = SimpleNamespace(title="Track")
            self.assertTrue(bar._title_marquee_can_run())
            bar._window_focused = False
            self.assertFalse(bar._title_marquee_can_run())
            bar._window_focused = True
            bar._now_playing_scene = SimpleNamespace(is_open=True)
            self.assertFalse(bar._title_marquee_can_run())

    def test_vinyl_disc_is_isolated(self) -> None:
        from ui.player.bar_layout import VinylDisc

        disc = VinylDisc(size=36, compact=True)
        self.assertTrue(disc.is_isolated())

    def test_ui_suspended_skips_progress_and_slows_ticker(self) -> None:
        bar = _make_stub_bar()
        bar._ui_suspended = False
        seen: list[tuple[int, int]] = []
        bar.subscribe_position(lambda pos, dur: seen.append((pos, dur)))

        class _FakeLyrics:
            actively_visible = True
            _status = "synced"  # el atributo real de LyricsPane

            def on_pos(self, _p: int, _d: int) -> None:
                pass

        bar.subscribe_position(_FakeLyrics().on_pos)
        with (
            patch("services.settings_store.get_fade_seconds", return_value=0),
            patch("services.settings_store.get_reduce_motion", return_value=False),
            patch("ui.mobile.is_android", return_value=False),
            patch("ui.mobile.is_compact", return_value=False),
        ):
            self.assertTrue(bar._needs_fast_ticker())
            bar.set_ui_suspended(True)
            self.assertFalse(bar._needs_fast_ticker())
            bar._update_progress_visual(15_000)
            bar._progress_fill.update.assert_not_called()
            self.assertEqual(seen, [])

            bar._position_ms = 15_000
            bar.set_ui_suspended(False)
            self.assertTrue(bar._needs_fast_ticker())
            self.assertEqual(seen, [(15_000, 240_000)])


if __name__ == "__main__":
    unittest.main()
