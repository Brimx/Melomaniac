"""Pruebas unitarias para services/smtc_service.py (Windows SMTC)."""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from services.mpris_service import PlaybackStatus
from services.smtc_service import SMTCService


class _FakeDisplayUpdater:
    def __init__(self) -> None:
        self.type = None
        self.music_properties = SimpleNamespace(title="", artist="", album_title="")
        self.thumbnail = None
        self.updated = 0
        self.cleared = 0

    def update(self) -> None:
        self.updated += 1

    def clear_all(self) -> None:
        self.cleared += 1


class _FakeSMTC:
    def __init__(self) -> None:
        self.is_enabled = False
        self.is_play_enabled = False
        self.is_pause_enabled = False
        self.is_stop_enabled = False
        self.is_next_enabled = False
        self.is_previous_enabled = False
        self.playback_status = None
        self.display_updater = _FakeDisplayUpdater()
        self.timeline = None
        self._cb = None

    def add_button_pressed(self, cb):
        self._cb = cb
        return 42

    def remove_button_pressed(self, _token):
        self._cb = None

    def update_timeline_properties(self, tl):
        self.timeline = tl


class _FakeMediaPlayer:
    def __init__(self) -> None:
        self.command_manager = SimpleNamespace(is_enabled=True)
        self.system_media_transport_controls = _FakeSMTC()


class TestSMTCService(unittest.TestCase):
    def test_start_noop_on_non_windows(self) -> None:
        svc = SMTCService()
        with patch("services.smtc_service.sys.platform", "linux"):
            ok = asyncio.run(svc.start())
        self.assertFalse(ok)

    def test_smtc_lifecycle_metadata_status_and_buttons(self) -> None:
        btn_enum = SimpleNamespace(PLAY=1, PAUSE=2, STOP=3, NEXT=4, PREVIOUS=5)
        status_enum = SimpleNamespace(PLAYING="playing", PAUSED="paused", STOPPED="stopped")
        type_enum = SimpleNamespace(MUSIC="music")

        class _FakeTimeline:
            pass

        media_mod = SimpleNamespace(
            SystemMediaTransportControlsButton=btn_enum,
            MediaPlaybackStatus=status_enum,
            MediaPlaybackType=type_enum,
            SystemMediaTransportControlsTimelineProperties=_FakeTimeline,
        )
        playback_mod = SimpleNamespace(MediaPlayer=_FakeMediaPlayer)
        streams_mod = SimpleNamespace(
            RandomAccessStreamReference=SimpleNamespace(create_from_uri=lambda uri: f"thumb:{uri}")
        )
        found_mod = SimpleNamespace(Uri=lambda u: f"uri({u})")

        events: list[str] = []

        async def _run() -> None:
            svc = SMTCService()
            svc.set_handlers(
                on_ready=lambda: events.append("ready"),
                play=lambda: events.append("play"),
                pause=lambda: events.append("pause"),
                next=lambda: events.append("next"),
            )
            with (
                patch("services.smtc_service.sys.platform", "win32"),
                patch(
                    "services.smtc_service._import_winrt_media",
                    return_value=(media_mod, playback_mod, streams_mod, found_mod),
                ),
            ):
                ok = await svc.start()
                self.assertTrue(ok)
                self.assertIn("ready", events)

                svc.set_current_track(
                    "Down Bad",
                    "Yot Club",
                    album="Single",
                    img_url="https://example.com/cover.jpg",
                    duration_ms=192_000,
                )
                updater = svc._smtc.display_updater
                self.assertEqual(updater.music_properties.title, "Down Bad")
                self.assertEqual(updater.music_properties.artist, "Yot Club")
                self.assertEqual(updater.thumbnail, "thumb:uri(https://example.com/cover.jpg)")
                self.assertEqual(updater.updated, 1)

                svc.set_playback_status(PlaybackStatus.PLAYING)
                self.assertEqual(svc._smtc.playback_status, "playing")

                svc.set_position(15_000)
                self.assertIsNotNone(svc._smtc.timeline)

                svc._on_button_pressed(None, SimpleNamespace(button=btn_enum.NEXT))
                await asyncio.sleep(0)
                self.assertIn("next", events)

                svc.clear_track()
                self.assertEqual(updater.cleared, 1)

                svc.stop()
                self.assertIsNone(svc._smtc)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
