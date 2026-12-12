"""tests/test_media_session_bridge.py — Puente MediaSession (Android) del reproductor."""

from __future__ import annotations

import asyncio
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import flet_audio as fta

from core.models import Track
from ui.player.player_media_session import MediaSessionController


class _FakeMediaSession:
    instances: list["_FakeMediaSession"] = []

    def __init__(self, on_action=None):
        self.on_action = on_action
        self.calls: list[tuple] = []
        _FakeMediaSession.instances.append(self)

    async def activate(self) -> bool:
        self.calls.append(("activate",))
        return True

    async def deactivate(self) -> bool:
        self.calls.append(("deactivate",))
        return True

    async def set_metadata(self, **kwargs) -> bool:
        self.calls.append(("set_metadata", kwargs))
        return True

    async def set_playback_state(self, **kwargs) -> bool:
        self.calls.append(("set_playback_state", kwargs))
        return True


class _FakePage:
    def __init__(self) -> None:
        self.overlay: list = []

    def update(self) -> None:
        pass

    def run_task(self, fn, *args):
        asyncio.run(fn(*args))


class _FakeQueue:
    current = None


class _FakePlayer:
    def __init__(self, page) -> None:
        self._page_ref = page
        self.queue = _FakeQueue()
        self._audio_state = fta.AudioState.PLAYING
        self._position_ms = 12_000
        self._duration_ms = 210_000
        self.play_pause_calls = 0
        self.next_calls = 0
        self.prev_calls = 0
        self.seek_calls: list[int] = []

    def _log(self, _msg: str) -> None:
        pass

    def _on_play_pause_click(self, _e=None) -> None:
        self.play_pause_calls += 1
        self._audio_state = (
            fta.AudioState.PAUSED
            if self._audio_state is fta.AudioState.PLAYING
            else fta.AudioState.PLAYING
        )

    def _on_next_click(self, _e=None) -> None:
        self.next_calls += 1

    def _on_prev_click(self, _e=None) -> None:
        self.prev_calls += 1

    def seek_to(self, target_ms: int) -> None:
        self.seek_calls.append(int(target_ms))


class MediaSessionBridgeTests(unittest.TestCase):
    def setUp(self) -> None:
        _FakeMediaSession.instances.clear()
        self._fake_mod = SimpleNamespace(MediaSession=_FakeMediaSession)

    def _controller(self, player) -> MediaSessionController:
        return MediaSessionController(player)

    def test_android_attaches_and_syncs_metadata_and_state(self) -> None:
        page = _FakePage()
        player = _FakePlayer(page)
        track = Track(
            id="t1", name="De-Luxe", artist="Lush", album="Lush",
            duration="3:30", img_url="https://example.com/cover.jpg",
            platform="Spotify", duration_ms=210_000,
        )
        with (
            mock.patch.dict(sys.modules, {"flet_media_session": self._fake_mod}),
            mock.patch.dict(os.environ, {"FLET_APP_STORAGE_DATA": "/tmp/app-data"}),
        ):
            ctrl = self._controller(player)
            ctrl.notify_playing(track)

        self.assertEqual(len(page.overlay), 1)
        self.assertEqual(len(_FakeMediaSession.instances), 1)
        calls = _FakeMediaSession.instances[0].calls
        self.assertEqual(calls[0], ("activate",))
        kind, meta = calls[1]
        self.assertEqual(kind, "set_metadata")
        self.assertEqual(meta["title"], "De-Luxe")
        self.assertEqual(meta["artist"], "Lush")
        self.assertEqual(meta["artwork_url"], "https://example.com/cover.jpg")
        self.assertEqual(meta["duration_ms"], 210_000)
        kind, state = calls[2]
        self.assertEqual(kind, "set_playback_state")
        self.assertTrue(state["playing"])
        self.assertEqual(state["position_ms"], 12_000)

    def test_system_actions_dispatch_to_player(self) -> None:
        page = _FakePage()
        player = _FakePlayer(page)
        with (
            mock.patch.dict(sys.modules, {"flet_media_session": self._fake_mod}),
            mock.patch.dict(os.environ, {"FLET_APP_STORAGE_DATA": "/tmp/app-data"}),
        ):
            ctrl = self._controller(player)
            ctrl.attach()
            handler = _FakeMediaSession.instances[0].on_action
            self.assertIsNotNone(handler)

            handler(SimpleNamespace(data={"action": "pause"}))
            self.assertEqual(player.play_pause_calls, 1)
            self.assertIs(player._audio_state, fta.AudioState.PAUSED)

            handler(SimpleNamespace(data={"action": "play"}))
            self.assertEqual(player.play_pause_calls, 2)
            self.assertIs(player._audio_state, fta.AudioState.PLAYING)

            # play repetido estando en PLAYING no debe re-disparar.
            handler(SimpleNamespace(data={"action": "play"}))
            self.assertEqual(player.play_pause_calls, 2)

            handler(SimpleNamespace(data={"action": "seek_to", "position_ms": 5000}))
            self.assertEqual(player.seek_calls, [5000])

            handler(SimpleNamespace(data={"action": "skip_to_next"}))
            handler(SimpleNamespace(data={"action": "skip_to_previous"}))
            self.assertEqual(player.next_calls, 1)
            self.assertEqual(player.prev_calls, 1)

            handler(SimpleNamespace(data={"action": "stop"}))
            self.assertEqual(player.play_pause_calls, 3)
            self.assertEqual(player.seek_calls, [5000, 0])

    def test_desktop_is_noop(self) -> None:
        page = _FakePage()
        player = _FakePlayer(page)
        env = {k: v for k, v in os.environ.items() if k != "FLET_APP_STORAGE_DATA"}
        with (
            mock.patch.dict(sys.modules, {"flet_media_session": self._fake_mod}),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(sys, "platform", "linux"),
        ):
            ctrl = self._controller(player)
            ctrl.notify()
            ctrl.notify_playing(Track(id="t", name="N", artist="A", album="", duration="1:00", img_url="", platform="Spotify"))
        self.assertEqual(page.overlay, [])
        self.assertEqual(_FakeMediaSession.instances, [])


    def test_windows_attaches_without_android_env(self) -> None:
        # Windows expone SMTC vía el mismo puente; Linux queda no-op (MPRIS).
        page = _FakePage()
        player = _FakePlayer(page)
        env = {k: v for k, v in os.environ.items() if k != "FLET_APP_STORAGE_DATA"}
        with (
            mock.patch.dict(sys.modules, {"flet_media_session": self._fake_mod}),
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch.object(sys, "platform", "win32"),
        ):
            ctrl = self._controller(player)
            ctrl.notify()
        self.assertEqual(len(page.overlay), 1)
        self.assertEqual(len(_FakeMediaSession.instances), 1)
        calls = _FakeMediaSession.instances[0].calls
        self.assertEqual(calls[0], ("activate",))
        self.assertEqual(calls[1][0], "set_playback_state")


    def test_pyproject_registers_media_session_for_android(self) -> None:
        text = open("pyproject.toml", encoding="utf-8").read()
        self.assertIn('"flet-media-session"', text)
        self.assertIn('flet-media-session = "extensions/flet_media_session"', text)


if __name__ == "__main__":
    unittest.main()
