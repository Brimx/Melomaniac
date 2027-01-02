"""Regresiones del transporte: arrastre, resolución de stream, sesión del sistema y MPRIS."""

from __future__ import annotations

import asyncio
import inspect
import runpy
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import flet as ft
import flet_audio as fta

from core.models import Track
from core.playback import PlayableTrack
from services import settings_store
from ui.player import bar_playback
from ui.player.player_bar import PlayerBar
from ui.player.player_media_session import MediaSessionController
from ui.player.player_mpris import MprisController
from ui.player.scene_transport import _on_scrub_end, _on_scrub_start, _on_scrub_update


def _track(name: str) -> Track:
    return Track(
        id=name, name=name, artist="Artista", album="Álbum", duration="3:00",
        img_url="", platform="Spotify", duration_ms=180_000,
    )


def _drag(x: float) -> SimpleNamespace:
    return SimpleNamespace(local_position=SimpleNamespace(x=x))


class _BarCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        for patch in (
            mock.patch.object(settings_store, "SETTINGS_JSON", self.tmp / "settings.json"),
            mock.patch.object(settings_store, "ensure_config_dir"),
            mock.patch.object(settings_store, "_CACHE", None),
            # Sin controles multimedia reales en el escritorio que ejecuta las pruebas.
            mock.patch("ui.player.player_media_session.sys", SimpleNamespace(platform="linux")),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        page = SimpleNamespace(services=[], overlay=[], update=lambda: None)
        self.bar = PlayerBar(page)
        self.played: list[str] = []
        self.bar._schedule_audio = lambda fn, *_a, **_k: self.played.append(fn.__name__)
        self.bar._ensure_ticker = mock.Mock()
        self.bar._schedule_stream_prefetch = mock.Mock()

    async def asyncTearDown(self) -> None:
        task = getattr(self.bar, "_persist_task", None)
        if task is not None and not task.done():
            await asyncio.gather(task, return_exceptions=True)

    def _local(self, name: str) -> PlayableTrack:
        path = self.tmp / f"{name}.wav"
        path.write_bytes(b"RIFF")
        return PlayableTrack(
            track=_track(name), path=str(path), container="wav", codec="wav",
            duration_ms=180_000,
        )


class ScrubAcrossTracksTests(_BarCase):
    async def test_drag_does_not_seek_the_next_track(self):
        bar = self.bar
        scene = SimpleNamespace(
            player_bar=bar, _scrubbing=False, _scrub_ms=0, _track_width=100.0,
            _progress_fill=SimpleNamespace(animate="x"), _update_progress=mock.Mock(),
            _x_to_ms=lambda x: int(x * 1000), is_open=False,
        )
        bar._now_playing_scene = scene
        bar.queue.set_tracks([self._local("uno"), self._local("dos")])
        bar._load_and_play_current()
        bar._call_audio = mock.Mock()
        bar._track_width = 100.0

        bar._on_scrub_start(None)
        _on_scrub_start(scene, None)
        bar._on_scrub_update(_drag(50))
        bar._on_next_click()
        # Se cancela al cambiar, sin esperar a otro evento del arrastre.
        self.assertFalse(bar._scrubbing)
        self.assertFalse(scene._scrubbing)
        self.assertIsNotNone(bar._progress_fill.animate)
        self.assertIsNotNone(scene._progress_fill.animate)
        bar._on_scrub_update(_drag(80))
        _on_scrub_update(scene, _drag(80))
        bar._on_scrub_end(None)
        _on_scrub_end(scene, None)

        self.assertNotIn("seek", [c.args[0] for c in bar._call_audio.call_args_list])
        self.assertEqual(bar.position_ms, 0)

    async def test_resolving_the_same_song_keeps_the_drag(self):
        bar = self.bar
        release = threading.Event()

        def resolve(*_a, **_k):
            release.wait(5)
            return {"url": "https://example.com/a.m4a"}

        with mock.patch.object(bar_playback, "resolve_stream_with_extensions", resolve):
            bar.play_tracks([_track("uno")], include_remote=True)
            bar._track_width = 100.0
            bar._on_scrub_start(None)
            release.set()
            await asyncio.gather(*list(bar._bg_tasks)[:1])
        self.assertTrue(bar._scrubbing)


class PauseWhileResolvingTests(_BarCase):
    async def _start(self, seek_ms: int = 42_000):
        self.release = threading.Event()
        self.resolved: list[int] = []

        def resolve(*_a, **_k):
            self.resolved.append(1)
            self.release.wait(5)
            return {"url": "https://example.com/a.m4a"}

        patch = mock.patch.object(bar_playback, "resolve_stream_with_extensions", resolve)
        patch.start()
        self.addCleanup(patch.stop)
        bar = self.bar
        bar.queue.set_tracks([bar_playback.build_pending_stream_track(_track("uno"))])
        bar._load_and_play_current(seek_ms=seek_ms)
        return bar

    async def _finish(self):
        task = next(
            t for t in self.bar._bg_tasks
            if t.get_coro().__name__ == "_refresh_stream_and_play"
        )
        self.release.set()
        await task

    async def test_pause_holds_the_resolved_track_until_play(self):
        bar = await self._start()
        bar._on_play_pause_click()
        await self._finish()

        self.assertEqual(len(self.resolved), 1)
        self.assertNotIn("play", self.played)
        self.assertEqual(bar._audio_state, fta.AudioState.PAUSED)
        self.assertEqual(bar.position_ms, 42_000)
        self.assertFalse(bar.queue.current.is_pending)
        self.assertEqual(bar._artist_txt.value, "Artista")

        bar._on_play_pause_click()
        self.assertEqual(bar._audio_state, fta.AudioState.PLAYING)
        self.assertEqual(self.played.count("play"), 1)
        self.assertEqual(bar._pending_play_start_pos, 42_000)

    async def test_explicit_system_commands_set_the_intent(self):
        bar = await self._start()
        mpris = MprisController(bar)
        session = MediaSessionController(bar)
        session._active = True
        mpris._pause()
        mpris._pause()
        self.assertFalse(bar.wants_playback)
        mpris._play()
        mpris._play()
        self.assertTrue(bar.wants_playback)
        session._dispatch_action("pause")
        session._dispatch_action("pause")
        self.assertFalse(bar.wants_playback)
        session._dispatch_action("play")
        self.assertTrue(bar.wants_playback)
        await self._finish()
        self.assertEqual(len(self.resolved), 1)
        self.assertEqual(self.played.count("play"), 1)

    async def test_stop_and_failure_clear_the_intent(self):
        bar = await self._start()
        bar._on_play_pause_click()
        bar._stop_playback()
        self.assertFalse(bar._resolve_paused)
        self.assertFalse(bar.resolution_pending)
        await self._finish()
        self.assertEqual(bar._audio_state, fta.AudioState.STOPPED)

        bar._load_and_play_current()
        bar._on_play_pause_click()
        with mock.patch.object(
            bar_playback, "resolve_stream_with_extensions", side_effect=RuntimeError("red"),
        ):
            with self.assertRaises(RuntimeError):
                await bar._refresh_stream_and_play(bar.queue.current, bar._stream_req_seq)
        self.assertFalse(bar.resolution_pending)

    async def test_failure_after_pause_does_not_play_the_next_track(self):
        bar = await self._start()
        bar.queue.set_tracks([
            bar_playback.build_pending_stream_track(_track(name)) for name in ("uno", "dos")
        ])
        bar._load_and_play_current()
        bar._on_play_pause_click()
        current = bar.queue.current
        with mock.patch.object(bar_playback, "notify"), mock.patch.object(
            bar_playback, "_load_and_play_current"
        ) as load:
            bar_playback._skip_unresolvable(bar, "sin audio")
            await asyncio.sleep(0)
        self.release.set()
        load.assert_not_called()
        self.assertIs(bar.queue.current, current)
        self.assertEqual(bar._audio_state, fta.AudioState.STOPPED)


class _Session:
    def __init__(self, *_a) -> None:
        self.calls: list = []

    async def activate(self) -> bool:
        return True

    async def deactivate(self) -> bool:
        self.calls.append("deactivate")
        return True

    async def set_metadata(self, **_k) -> bool:
        return True

    async def set_playback_state(self, **kwargs) -> bool:
        self.calls.append(kwargs["status"])
        return True


class DesktopTransitionTests(unittest.IsolatedAsyncioTestCase):
    async def test_desktop_session_survives_stream_resolution(self):
        for platform in ("win32", "darwin"):
            with self.subTest(platform=platform):
                tasks: list[asyncio.Task] = []
                page = SimpleNamespace(
                    run_task=lambda fn, *a: tasks.append(asyncio.create_task(fn(*a))) or tasks[-1],
                )
                player = SimpleNamespace(
                    _page_ref=page, _audio_state=fta.AudioState.PLAYING, _position_ms=0,
                    _duration_ms=180_000, _log=lambda _m: None, _resolve_paused=False,
                    queue=SimpleNamespace(current=None),
                )
                controller = MediaSessionController(player)
                controller._checked = True
                controller._control = session = _Session()
                controller.notify_playing(_track("uno"))
                await asyncio.gather(*tasks)

                controller.begin_transition()
                player._audio_state = fta.AudioState.STOPPED
                await controller._sync()
                self.assertNotIn("deactivate", session.calls)
                self.assertEqual(session.calls[-1], "buffering")
                player._resolve_paused = True
                await controller._sync()
                self.assertEqual(session.calls[-1], "paused")

                controller.end_transition()
                await controller._sync()
                self.assertEqual(session.calls[-1], "deactivate")

    async def test_native_adapters_accept_buffering(self):
        media = mock.MagicMock()
        windows_modules = {
            "winrt.windows.foundation": mock.MagicMock(),
            "winrt.windows.media": media,
            "winrt.windows.media.playback": mock.MagicMock(),
            "winrt.windows.storage.streams": mock.MagicMock(),
        }
        with mock.patch.dict(sys.modules, windows_modules):
            adapter = runpy.run_path("services/windows_media_session.py")["WindowsMediaSession"](None)
            adapter._controls = mock.MagicMock()
            await adapter.set_playback_state(status="buffering", position_ms=0)
        self.assertIs(adapter._controls.playback_status, media.MediaPlaybackStatus.CHANGING)

        player = mock.MagicMock()
        mac_modules = {
            "AppKit": mock.MagicMock(),
            "CoreFoundation": mock.MagicMock(),
            "Foundation": mock.MagicMock(),
            "MediaPlayer": player,
        }
        with mock.patch.dict(sys.modules, mac_modules):
            adapter = runpy.run_path("services/macos_media_session.py")["MacOSMediaSession"](None)
            adapter._center = mock.MagicMock()
            await adapter.set_playback_state(status="buffering", position_ms=0)
        adapter._center.setPlaybackState_.assert_called_once_with(
            player.MPNowPlayingPlaybackStatePlaying
        )
        info = adapter._center.setNowPlayingInfo_.call_args.args[0]
        self.assertEqual(info[player.MPNowPlayingInfoPropertyPlaybackRate], 0.0)


class MprisControlTests(_BarCase):
    async def test_seek_updates_the_pending_position_of_a_paused_track(self):
        bar = self.bar
        bar.queue.set_tracks([self._local("uno")])
        bar.audio.src = "anterior"
        bar._duration_ms = 180_000
        bar._audio_state = fta.AudioState.PAUSED
        bar._pending_seek_ms = 10_000
        bar._dbus_mpris = mock.Mock()
        MprisController(bar)._seek_to(999_000)
        self.assertEqual(bar._pending_seek_ms, 180_000)
        bar._dbus_mpris.notify_seeked.assert_called_once_with(180_000)

    async def test_volume_changes_reach_subscribers(self):
        bar = self.bar
        seen: list[float] = []
        bar.subscribe(lambda: seen.append(bar._volume))
        with mock.patch.object(settings_store, "set_volume") as persist:
            bar._on_volume_change(SimpleNamespace(control=SimpleNamespace(value=0.4)))
            persist.assert_not_called()
            MprisController(bar)._set_volume(0.3)
            persist.assert_called_once_with(0.3)
        self.assertEqual(seen, [0.4, 0.3])
        self.assertEqual(bar._vol_slider.value, 0.3)

    async def test_raise_and_quit_drive_the_real_window_methods(self):
        # Flet no tiene Window.focus y close() es una corrutina.
        self.assertTrue(inspect.iscoroutinefunction(ft.Window.close))
        window = mock.create_autospec(ft.Window, instance=True)
        window.visible, window.minimized = False, True
        tasks: list[asyncio.Task] = []
        page = SimpleNamespace(
            window=window, update=mock.Mock(),
            run_task=lambda fn, *a: tasks.append(asyncio.create_task(fn(*a))),
        )
        mpris = MprisController(SimpleNamespace(_page_ref=page, _log=lambda _m: None))
        mpris._raise_window()
        mpris._quit_window()
        await asyncio.gather(*tasks)
        self.assertEqual((window.visible, window.minimized), (True, False))
        window.to_front.assert_awaited_once()
        window.close.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
