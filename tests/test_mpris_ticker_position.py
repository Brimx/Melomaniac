"""El temporizador de la barra mantiene al día la posición que publica MPRIS."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet_audio as fta

from ui.player import bar_visuals


class MprisTickerPositionTest(unittest.IsolatedAsyncioTestCase):
    async def test_ticker_publishes_polled_position(self):
        mpris = MagicMock()
        bar = SimpleNamespace(
            _disposed=False,
            _audio_state=fta.AudioState.PLAYING,
            _needs_fast_ticker=lambda: True,
            audio=SimpleNamespace(get_current_position=AsyncMock(return_value=45_000)),
            queue=SimpleNamespace(current=object()),
            listening=None,
            _playback_load_id=1,
            _pending_play_start_pos=0,
            _playback_confirmed_playing=False,
            _accept_polled_position=lambda ms: True,
            _position_ms=32_000,
            _duration_ms=300_000,
            _dbus_mpris=mpris,
            _scrubbing=False,
            _ab_a_ms=None,
            _ab_b_ms=None,
        )

        def render(_pos):
            bar._disposed = True

        bar._update_progress_visual = render
        with (
            patch.object(bar_visuals, "_TICKER_INTERVAL_S", 0),
            patch.object(bar_visuals.settings_store, "get_fade_seconds", return_value=0),
        ):
            await bar_visuals._ticker_loop(bar)

        mpris.set_position.assert_called_once_with(45_000)


if __name__ == "__main__":
    unittest.main()
