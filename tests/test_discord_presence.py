"""Rich Presence de Discord: actividad, protocolo IPC, hilo y controlador (sin red)."""

from __future__ import annotations

import json
import struct
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core import config
from core.models import Track
from core.playback import PlaybackState
from services import discord_presence as dp
from services import settings_store
from ui.player import player_discord

_TIMEOUT = 2.0


def _track(**kw) -> Track:
    base = {"id": "1", "name": "Canción", "artist": "Artista", "album": "", "duration": "", "img_url": "", "platform": ""}
    return Track(**{**base, **kw})


def _frame(opcode: int, payload: dict) -> bytes:
    body = json.dumps(payload).encode()
    return struct.pack("<II", opcode, len(body)) + body


class _FakeTransport:
    """Responde READY al handshake y un eco por cada SET_ACTIVITY, a trozos de 3 bytes."""

    def __init__(self, sent: list, event: threading.Event, fail_after: int | None = None) -> None:
        self.sent, self.event, self.fail_after = sent, event, fail_after
        self.inbox = bytearray()
        self.frames = 0

    def write(self, data) -> int:
        data = bytes(data)
        opcode, length = struct.unpack("<II", data[:8])
        payload = json.loads(data[8:8 + length])
        if opcode == 0:
            self.inbox += _frame(1, {"cmd": "DISPATCH", "evt": "READY"})
        elif opcode == 1:
            if self.fail_after is not None and self.frames >= self.fail_after:
                raise OSError("caído")
            self.frames += 1
            self.sent.append(payload["args"]["activity"])
            self.inbox += _frame(1, {"nonce": payload["nonce"]})
            self.event.set()
        return len(data)

    def read(self, size: int) -> bytes:
        chunk = bytes(self.inbox[:min(size, 3)])
        del self.inbox[:len(chunk)]
        return chunk

    def close(self) -> None:
        pass


class BuildActivityTests(unittest.TestCase):
    def test_fields_and_millisecond_timestamps(self) -> None:
        act = dp.build_activity(
            _track(album="Disco", img_url="https://i.example/c.jpg"),
            position_ms=5_000, duration_ms=200_000, now=1000.0,
        )
        self.assertEqual((act["type"], act["status_display_type"]), (2, 1))
        self.assertEqual((act["details"], act["state"]), ("Canción", "Artista"))
        self.assertEqual(act["timestamps"], {"start": 995_000, "end": 1_195_000})
        self.assertEqual(act["assets"], {"large_image": "https://i.example/c.jpg", "large_text": "Disco"})

    def test_trim_pad_and_omit(self) -> None:
        act = dp.build_activity(_track(name="x" * 300, artist="U"), position_ms=0, duration_ms=0, now=1.0)
        self.assertEqual(len(act["details"]), 128)
        self.assertEqual(len(act["state"]), 2)
        self.assertNotIn("timestamps", act)
        self.assertNotIn("assets", act)
        self.assertNotIn("state", dp.build_activity(_track(artist=""), position_ms=0, duration_ms=0, now=1.0))

    def test_never_leaks_paths_or_unsafe_covers(self) -> None:
        for img in ("http://i.example/c.jpg", "C:\\musica\\c.jpg", "data:image/png;base64,AA",
                    "https://i.example/" + "a" * 300):
            act = dp.build_activity(
                _track(img_url=img, source_path="C:\\musica\\a.flac", source_url="https://cdn.example/stream"),
                position_ms=0, duration_ms=1000, now=1.0,
            )
            self.assertNotIn("assets", act)
            self.assertNotIn("musica", json.dumps(act))
            self.assertNotIn("stream", json.dumps(act))


class FrameTests(unittest.TestCase):
    def test_partial_reads_and_ping(self) -> None:
        transport = _FakeTransport([], threading.Event())
        transport.inbox += _frame(3, {"n": 1}) + _frame(1, {"ok": True})
        transport.write = MagicMock(return_value=None)
        self.assertEqual(dp._read_reply(transport), {"ok": True})
        self.assertEqual(bytes(transport.write.call_args.args[0])[:4], struct.pack("<I", 4))

    def test_partial_writes_oversize_and_eof(self) -> None:
        out = bytearray()

        def _write(view):
            out.extend(view[:5])
            return min(5, len(view))

        dp.write_frame(SimpleNamespace(write=_write), 1, {"a": "b"})
        self.assertEqual(bytes(out), _frame(1, {"a": "b"}))
        huge = SimpleNamespace(read=lambda n: struct.pack("<II", 1, 10 ** 9))
        with self.assertRaises(OSError):
            dp.read_frame(huge)
        with self.assertRaises(OSError):
            dp.read_frame(SimpleNamespace(read=lambda n: b""))


class ServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sent: list = []
        self.event = threading.Event()

    def _wait_sent(self, count: int) -> None:
        while len(self.sent) < count:
            self.assertTrue(self.event.wait(_TIMEOUT), self.sent)
            self.event.clear()

    def test_latest_value_wins_while_rate_limited(self) -> None:
        now = [0.0]
        presence = dp.DiscordPresence(
            "id", connect=lambda: _FakeTransport(self.sent, self.event), clock=lambda: now[0],
        )
        self.addCleanup(presence.close)
        presence.set_activity({"details": "uno"})
        self._wait_sent(1)
        presence.set_activity({"details": "dos"})
        presence.set_activity({"details": "tres"})
        self.assertFalse(self.event.wait(0.05))
        now[0] = 10.0
        with presence._cond:
            presence._cond.notify()
        self._wait_sent(2)
        self.assertEqual([a["details"] for a in self.sent], ["uno", "tres"])

    def test_reconnects_and_resends(self) -> None:
        transports = [_FakeTransport(self.sent, self.event, fail_after=1)]
        attempts = []

        def _connect():
            attempts.append(1)
            if len(attempts) == 2:
                raise OSError("Discord cerrado")
            return transports.pop() if transports else _FakeTransport(self.sent, self.event)

        presence = dp.DiscordPresence("id", connect=_connect, min_interval=0.0, retry_interval=0.01)
        self.addCleanup(presence.close)
        presence.set_activity({"details": "uno"})
        self._wait_sent(2)
        self.assertEqual(self.sent[:2], [{"details": "uno"}] * 2)
        self.assertGreaterEqual(len(attempts), 3)

    def test_none_never_starts_a_thread_and_close_is_idempotent(self) -> None:
        presence = dp.DiscordPresence("id", connect=MagicMock(side_effect=OSError))
        presence.set_activity(None)
        self.assertIsNone(presence._thread)
        presence.close()
        presence.close()
        presence.set_activity({"details": "tarde"})
        self.assertIsNone(presence._thread)


class ControllerTests(unittest.TestCase):
    def setUp(self) -> None:
        for patcher in (
            patch.object(config, "DISCORD_APP_ID", "123"),
            patch.object(settings_store, "get_discord_presence", return_value=True),
            patch.object(player_discord, "is_android", return_value=False),
            patch.object(player_discord, "is_mobile_preview", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.service = MagicMock()
        self.clock = [1000.0]
        self.player = SimpleNamespace(
            _page_ref=MagicMock(web=False),
            _audio_state=PlaybackState.PLAYING,
            _position_ms=0,
            _duration_ms=100_000,
            queue=SimpleNamespace(current=_track()),
        )

    def _controller(self):
        return player_discord.DiscordPresenceController(
            self.player, factory=lambda _id: self.service, now=lambda: self.clock[0],
        )

    def _published(self) -> list:
        return [c.args[0] for c in self.service.set_activity.call_args_list]

    def test_dedupe_seek_and_pause(self) -> None:
        ctl = self._controller()
        ctl.notify()
        self.clock[0] += 10
        self.player._position_ms = 9_000  # deriva de 1 s
        ctl.notify()
        self.assertEqual(len(self._published()), 1)
        self.player._position_ms = 60_000  # seek
        ctl.notify()
        self.player._audio_state = PlaybackState.PAUSED
        ctl.notify()
        ctl.notify()
        self.assertEqual(len(self._published()), 3)
        self.assertIsNone(self._published()[-1])

    def test_transition_keeps_previous_until_next_track_plays(self) -> None:
        ctl = self._controller()
        ctl.notify()
        ctl.begin_transition()
        self.player.queue.current = _track(name="Otra")
        self.player._audio_state = PlaybackState.STOPPED
        self.player._position_ms = 30_000
        ctl.notify()
        self.assertEqual(len(self._published()), 1)
        self.player._audio_state = PlaybackState.PLAYING
        ctl.notify()
        self.assertEqual(self._published()[-1]["details"], "Otra")

    def test_empty_queue_and_disable_clear(self) -> None:
        ctl = self._controller()
        ctl.notify()
        ctl.set_enabled(False)
        self.assertIsNone(self._published()[-1])
        ctl.set_enabled(True)
        self.player.queue.current = None
        ctl.notify()
        self.assertIsNone(self._published()[-1])

    def test_noop_when_off_unconfigured_or_web(self) -> None:
        with patch.object(settings_store, "get_discord_presence", return_value=False):
            self._controller().notify()
        with patch.object(config, "DISCORD_APP_ID", ""):
            self._controller().notify()
        self.player._page_ref.web = True
        self._controller().notify()
        self.service.set_activity.assert_not_called()


if __name__ == "__main__":
    unittest.main()
