"""Integración del reproductor con el mando multimedia del sistema."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import mock

import flet_audio as fta

from core.models import Track
from core.playback import build_stream_playable_track
from ui.player.player_media_session import MediaSessionController


class _FakeMediaSession:
    def __init__(self, on_action=None):
        self.on_action = on_action
        self.calls = []
        self.fail_activate = 0
        self.disconnect = False

    async def activate(self) -> bool:
        self.calls.append(("activate",))
        if self.fail_activate:
            self.fail_activate -= 1
            return False
        return True

    async def deactivate(self) -> bool:
        self.calls.append(("deactivate",))
        if self.disconnect:
            raise ConnectionError
        return True

    async def set_metadata(self, **kwargs) -> bool:
        self.calls.append(("metadata", kwargs))
        return True

    async def set_playback_state(self, **kwargs) -> bool:
        self.calls.append(("state", kwargs))
        return True

    async def set_modes(self, **kwargs) -> bool:
        self.calls.append(("modes", kwargs))
        return True


class _FakePage:
    def __init__(self, platform="android") -> None:
        self.platform = platform
        self.overlay = []
        self.services = []
        self.tasks = []
        self.app_visible = True
        self.disconnected = False

    def update(self) -> None:
        if self.disconnected:
            raise ConnectionError

    def run_task(self, fn, *args):
        task = asyncio.create_task(fn(*args))
        self.tasks.append(task)
        return task

    async def flush(self):
        while self.tasks:
            tasks, self.tasks = self.tasks, []
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception):
                    raise result


class _FakePlayer:
    def __init__(self, page) -> None:
        self._page_ref = page
        self.queue = SimpleNamespace(current=None)
        self._audio_state = fta.AudioState.PLAYING
        self._position_ms = 12_000
        self._duration_ms = 210_000
        self.actions = []

    @property
    def wants_playback(self) -> bool:
        return self._audio_state is fta.AudioState.PLAYING

    def _log(self, _msg: str) -> None:
        pass

    def _on_play_pause_click(self) -> None:
        self.actions.append("toggle")
        self._audio_state = (
            fta.AudioState.PAUSED
            if self._audio_state is fta.AudioState.PLAYING
            else fta.AudioState.PLAYING
        )

    def _on_next_click(self) -> None:
        self.actions.append("next")

    def _on_prev_click(self) -> None:
        self.actions.append("prev")

    def _stop_playback(self) -> None:
        self.actions.append("stop")
        self._audio_state = fta.AudioState.STOPPED

    def seek_to(self, target_ms: int) -> None:
        self.actions.append(("seek", target_ms))


def _track(title, artwork=""):
    return Track(
        id=title, name=title, artist="Lush", album="Lush",
        duration="3:30", img_url=artwork, platform="Spotify", duration_ms=210_000,
    )


class MediaSessionBridgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.page = _FakePage()
        self.player = _FakePlayer(self.page)
        self.controller = MediaSessionController(self.player)
        patch = mock.patch.dict(sys.modules, {
            "flet_media_session": SimpleNamespace(MediaSession=_FakeMediaSession),
        })
        patch.start()
        self.addCleanup(patch.stop)

    async def test_android_syncs_latest_metadata_and_activates_once(self):
        self.controller.notify_playing(_track("Old", "https://example.com/old.png"))
        self.controller.notify_playing(_track("De-Luxe", "https://example.com/cover.jpg"))
        await self.page.flush()

        session, = self.page.overlay
        self.assertEqual(session.calls.count(("activate",)), 1)
        metadata = [data for name, *args in session.calls for data in args if name == "metadata"]
        self.assertTrue(metadata)
        self.assertTrue(all(item["title"] == "De-Luxe" for item in metadata))
        self.assertEqual(metadata[-1]["artwork_url"], "https://example.com/cover.jpg")
        self.assertEqual(metadata[-1]["duration_ms"], 210_000)
        self.assertEqual(session.calls[-1], ("state", {"status": "playing", "position_ms": 12_000}))
        await self.controller.close()
        self.assertEqual(self.page.overlay, [])
        self.assertEqual(session.calls[-1], ("deactivate",))

    async def test_android_requires_visible_activity_for_activation(self):
        self.page.app_visible = False
        track = _track("De-Luxe")
        self.player.queue.current = track
        self.controller.notify()
        await self.page.flush()
        session, = self.page.overlay
        self.assertEqual(session.calls, [])
        self.page.app_visible = True
        self.controller.reconcile()
        await self.page.flush()
        self.assertEqual(session.calls[0], ("activate",))
        await self.controller.close()

    async def test_android_preserves_session_between_two_tracks_when_hidden(self):
        from services import settings_store
        from ui.player.player_bar import PlayerBar

        with (
            TemporaryDirectory() as temp,
            mock.patch.object(settings_store, "SETTINGS_JSON", Path(temp) / "settings.json"),
            mock.patch.object(settings_store, "ensure_config_dir"),
            mock.patch.object(settings_store, "_CACHE", None),
        ):
            bar = PlayerBar(self.page)
            bar._schedule_audio = mock.Mock()
            bar._ensure_ticker = mock.Mock()
            bar._schedule_stream_prefetch = mock.Mock()
            path = Path(temp) / "first.wav"
            path.write_bytes(b"RIFF")
            first = _track("First")
            first.source_path = str(path)
            second = _track("Second")
            release_resolver = asyncio.Event()

            async def refresh(item, _sequence, **_kwargs):
                await release_resolver.wait()
                bar.queue.tracks[bar.queue._find_track_index(item)] = build_stream_playable_track(
                    "https://example.com/second.m4a", item.track,
                )
                bar._load_and_play_current()

            bar._refresh_stream_and_play = refresh
            try:
                self.assertEqual(bar.play_tracks([first, second], include_remote=True), 2)
                await self.page.flush()
                session, = self.page.overlay
                self.assertEqual(session.calls.count(("activate",)), 1)
                self.page.app_visible = False
                bar._on_state_change(SimpleNamespace(control=None, state=fta.AudioState.COMPLETED))
                await asyncio.sleep(0)
                self.assertNotIn(("deactivate",), session.calls)
                self.assertEqual(session.calls[-1][1]["status"], "buffering")

                release_resolver.set()
                await asyncio.sleep(0)
                await self.page.flush()
                self.assertEqual(session.calls.count(("activate",)), 1)
                self.assertNotIn(("deactivate",), session.calls)
                titles = [call[1]["title"] for call in session.calls if call[0] == "metadata"]
                self.assertEqual(list(dict.fromkeys(titles)), ["First", "Second"])
                self.assertEqual(session.calls[-1][1]["status"], "playing")

                bar._on_state_change(SimpleNamespace(control=None, state=fta.AudioState.COMPLETED))
                await self.page.flush()
                self.assertEqual(session.calls[-1], ("deactivate",))
            finally:
                await bar.close_media_session()
                bar.release()

    async def test_android_deactivates_when_transition_times_out(self):
        self.controller.notify_playing(_track("De-Luxe"))
        await self.page.flush()
        session, = self.page.overlay
        self.page.app_visible = False
        self.player._audio_state = fta.AudioState.STOPPED
        with mock.patch("ui.player.player_media_session._TRANSITION_TIMEOUT_S", 0):
            self.controller.begin_transition()
            self.controller.notify()
            await self.page.flush()
        self.assertEqual(session.calls[-1], ("deactivate",))
        await self.controller.close()

    async def test_modes_are_published_and_system_changes_route_to_mpris(self):
        self.controller.notify_playing(_track("De-Luxe"))
        await self.page.flush()
        session, = self.page.overlay
        modes = [args for name, *args in session.calls if name == "modes"]
        self.assertTrue(modes)
        self.assertEqual(modes[-1][0], {"shuffle": False, "repeat": None})

        seen = []
        self.player._mpris = SimpleNamespace(
            _set_shuffle=lambda value: seen.append(("shuffle", value)),
            _set_loop=lambda value: seen.append(("loop", value)),
        )
        self.controller._dispatch_action("set_shuffle", value=True)
        self.controller._dispatch_action("set_repeat", value="Track")
        self.assertEqual(seen, [("shuffle", True), ("loop", "Track")])
        await self.controller.close()

    async def test_commands_and_stop_share_the_player_handlers(self):
        self.controller.notify_playing(_track("De-Luxe"))
        await self.page.flush()
        session, = self.page.overlay
        for action in ("pause", "play", "play", "skip_to_next", "skip_to_previous"):
            session.on_action(SimpleNamespace(data={"action": action}))
        session.on_action(SimpleNamespace(data={"action": "seek_to", "position_ms": 5000}))
        session.on_action(SimpleNamespace(data={"action": "seek_to"}))
        session.on_action(SimpleNamespace(data={"action": "stop"}))
        self.controller.notify()
        await self.page.flush()

        self.assertEqual(self.player.actions, ["toggle", "toggle", "next", "prev", ("seek", 5000), "stop"])
        self.assertEqual(session.calls[-1], ("deactivate",))
        session.on_action(SimpleNamespace(data={"action": "play"}))
        self.assertEqual(self.player.actions[-1], "stop")
        await self.controller.close()

    async def test_retries_once_and_cleans_up_even_on_disconnect(self):
        self.controller.attach()
        session, = self.page.overlay
        session.fail_activate = 4
        self.controller.notify_playing(_track("Broken"))
        await self.page.flush()
        self.controller.notify()
        await self.page.flush()
        self.assertEqual(session.calls.count(("activate",)), 2)

        session.fail_activate = 0
        self.controller.notify_playing(_track("New"))
        await self.page.flush()
        self.assertEqual(session.calls.count(("activate",)), 3)

        session.disconnect = self.page.disconnected = True
        await self.controller.close()
        self.assertEqual(self.page.overlay, [])
        self.assertEqual(session.calls[-1], ("deactivate",))

    async def test_linux_uses_only_mpris(self):
        self.page.platform = "linux"
        with mock.patch("ui.player.player_media_session.is_android", return_value=False):
            with mock.patch.object(sys, "platform", "linux"):
                self.controller.notify_playing(_track("De-Luxe"))
        self.assertEqual(self.page.overlay, [])
        self.assertIsNone(self.controller._control)

    async def test_desktop_native_adapters_do_not_mount_flutter_extension(self):
        for platform, service, cls in (
            ("win32", "windows_media_session", "WindowsMediaSession"),
            ("darwin", "macos_media_session", "MacOSMediaSession"),
        ):
            with self.subTest(platform=platform):
                page = _FakePage(platform)
                controller = MediaSessionController(_FakePlayer(page))
                native = SimpleNamespace(**{cls: _FakeMediaSession})
                with (
                    mock.patch("ui.player.player_media_session.is_android", return_value=False),
                    mock.patch.object(sys, "platform", platform),
                    mock.patch.dict(sys.modules, {f"services.{service}": native}),
                ):
                    controller.notify_playing(_track("De-Luxe"))
                    await page.flush()
                self.assertEqual(page.overlay, [])
                self.assertEqual(controller._control.calls[0], ("activate",))
                await controller.close()

    def test_pyproject_registers_media_session_for_android(self):
        text = Path("pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('"flet-media-session"', text)
        self.assertIn('flet-media-session = "extensions/flet_media_session"', text)


class TestWindowsModes(unittest.IsolatedAsyncioTestCase):
    async def test_smtc_repeat_and_shuffle_use_request_events(self):
        import ctypes
        import runpy
        from core.playback import RepeatMode

        media = mock.MagicMock()
        modes = media.MediaPlaybackAutoRepeatMode = SimpleNamespace(NONE=0, TRACK=1, LIST=2)
        host = mock.MagicMock()
        controls = host.system_media_transport_controls
        modules = {
            "winrt.windows.foundation": mock.MagicMock(),
            "winrt.windows.media": media,
            "winrt.windows.media.playback": SimpleNamespace(MediaPlayer=lambda: host),
            "winrt.windows.storage.streams": mock.MagicMock(),
        }
        events = mock.Mock()
        with mock.patch.dict(sys.modules, modules), mock.patch.object(
            ctypes, "windll", create=True
        ) as windll:
            windll.combase.RoInitialize.return_value = 0
            adapter = runpy.run_path("services/windows_media_session.py")["WindowsMediaSession"](events)
            await adapter.activate()
            app_id = windll.shell32.SetCurrentProcessExplicitAppUserModelID.call_args.args[0].value
            installer = Path("scripts/windows/installer.iss").read_text(encoding="utf-8")
            self.assertIn(f'#define MyAppUserModelID "{app_id}"', installer)
            self.assertEqual(installer.count('AppUserModelID: "{#MyAppUserModelID}"'), 2)
            try:
                for repeat, expected in ((RepeatMode.ALL, modes.LIST), (RepeatMode.ONE, modes.TRACK),
                                         (RepeatMode.OFF, modes.NONE)):
                    adapter.set_modes(shuffle=True, repeat=repeat)
                    self.assertEqual(controls.auto_repeat_mode, expected)
                    self.assertTrue(controls.shuffle_enabled)
                shuffle = controls.add_shuffle_enabled_change_requested.call_args.args[0]
                repeat = controls.add_auto_repeat_mode_change_requested.call_args.args[0]
                shuffle(controls, SimpleNamespace(requested_shuffle_enabled=False))
                repeat(controls, SimpleNamespace(requested_auto_repeat_mode=modes.LIST))
                await asyncio.sleep(0)
                self.assertEqual(events.call_args_list, [
                    mock.call("set_shuffle", None, False), mock.call("set_repeat", None, "Playlist"),
                ])
            finally:
                await adapter.deactivate()
            controls.remove_shuffle_enabled_change_requested.assert_called_once_with(
                controls.add_shuffle_enabled_change_requested.return_value
            )
            controls.remove_auto_repeat_mode_change_requested.assert_called_once_with(
                controls.add_auto_repeat_mode_change_requested.return_value
            )


if __name__ == "__main__":
    unittest.main()
