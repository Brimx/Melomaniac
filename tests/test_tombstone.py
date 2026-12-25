"""Lectura de tombstones nativos de Android (protobuf de debuggerd)."""

from __future__ import annotations

import base64
import unittest

from services import crash_report
from services.tombstone import summarize_tombstone


def _varint(value: int) -> bytes:
    out = bytearray()
    while value > 0x7F:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _msg(*fields: tuple[int, int | str | bytes]) -> bytes:
    out = b""
    for number, value in fields:
        if isinstance(value, int):
            out += _varint(number << 3) + _varint(value)
        else:
            raw = value.encode() if isinstance(value, str) else value
            out += _varint(number << 3 | 2) + _varint(len(raw)) + raw
    return out


def _thread(tid: int, name: str, function: str) -> bytes:
    frame = _msg((1, 0x1A2B), (4, function), (5, 40), (6, "/data/app/x/lib/arm64/libaudio.so"))
    return _msg((1, tid), (2, _msg((1, tid), (2, name), (4, frame))))


TOMBSTONE = _msg(
    (2, "motorola/fingerprint"),
    (6, 77),
    (10, _msg((1, 11), (2, "SIGSEGV"), (4, "SEGV_MAPERR"), (8, 1), (9, 0x10))),
    (14, "open failed for persona@example.com"),
    (16, _thread(5, "main", "idle_loop")),
    (16, _thread(77, "ExoPlayer:Playb", "decode_frame")),
)


class TombstoneTest(unittest.TestCase):
    def test_reports_signal_and_only_the_crashing_thread(self) -> None:
        text = summarize_tombstone(base64.b64encode(TOMBSTONE).decode())
        self.assertIn("signal 11 (SIGSEGV), code SEGV_MAPERR, fault addr 0x10", text)
        self.assertIn("thread: ExoPlayer:Playb", text)
        self.assertIn("#00 pc 1a2b libaudio.so (decode_frame+40)", text)
        self.assertNotIn("idle_loop", text)

    def test_invalid_or_truncated_data_never_raises(self) -> None:
        self.assertEqual(summarize_tombstone(""), "")
        self.assertEqual(summarize_tombstone("no es base64"), "")
        for size in range(len(TOMBSTONE)):
            summarize_tombstone(base64.b64encode(TOMBSTONE[:size]).decode())

    def test_reaches_diagnostics_and_feedback(self) -> None:
        diag = {"native_trace_b64": base64.b64encode(TOMBSTONE).decode()}
        for text in (
            "\n".join(crash_report.format_android_diagnostics(diag)),
            crash_report.build_crash_excerpt(android_diag=diag),
        ):
            self.assertIn("decode_frame", text)
            self.assertNotIn("persona@example.com", text)


if __name__ == "__main__":
    unittest.main()
