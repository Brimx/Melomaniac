"""Resumen legible de un tombstone nativo de Android.

Desde Android 12, ``ApplicationExitInfo.getTraceInputStream`` entrega los
cierres nativos como protobuf (``debuggerd/proto/tombstone.proto`` de AOSP). Se
leen solo la señal, el mensaje de aborto y la pila del hilo que falló; no
compensa añadir una dependencia de protobuf para media docena de campos.
"""

from __future__ import annotations

import base64
from collections.abc import Iterator

# Números de campo de tombstone.proto.
_TID, _SIGNAL, _ABORT, _CAUSE, _THREADS = 6, 10, 14, 15, 16


def _varint(data: bytes, pos: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7


def _fields(data: bytes) -> Iterator[tuple[int, int | bytes]]:
    """Recorre los campos de un mensaje; un final truncado solo corta el recorrido."""
    pos = 0
    while pos < len(data):
        try:
            key, pos = _varint(data, pos)
            wire = key & 7
            if wire == 0:
                value, pos = _varint(data, pos)
                yield key >> 3, value
                continue
            if wire == 2:
                size, pos = _varint(data, pos)
            elif wire in (1, 5):
                size = 8 if wire == 1 else 4
            else:
                return
        except IndexError:
            return
        yield key >> 3, data[pos:pos + size]
        pos += size


def _message(data: int | bytes | None) -> dict[int, int | bytes]:
    return dict(_fields(data)) if isinstance(data, bytes) else {}


def _text(value: int | bytes | None) -> str:
    return value.decode("utf-8", "replace").strip() if isinstance(value, bytes) else ""


def _frame(index: int, data: bytes) -> str:
    frame = _message(data)
    library = _text(frame.get(6)).rsplit("/", 1)[-1] or "?"
    line = f"#{index:02d} pc {frame.get(1, 0):x} {library}"
    function = _text(frame.get(4))
    return f"{line} ({function}+{frame.get(5, 0)})" if function else line


def summarize_tombstone(encoded: str, *, max_frames: int = 24) -> str:
    """Resume un tombstone en base64; cadena vacía si no contiene nada útil."""
    try:
        data = base64.b64decode(encoded or "", validate=True)
    except ValueError:
        return ""
    top: dict[int, int | bytes] = {}
    threads: dict[int, bytes] = {}
    for number, value in _fields(data):
        if number == _THREADS:
            entry = _message(value)
            if isinstance(entry.get(1), int) and isinstance(entry.get(2), bytes):
                threads[entry[1]] = entry[2]
        else:
            top.setdefault(number, value)

    lines: list[str] = []
    signal = _message(top.get(_SIGNAL))
    if signal:
        line = f"signal {signal.get(1, 0)} ({_text(signal.get(2))}), code {_text(signal.get(4))}"
        if signal.get(8):
            line += f", fault addr 0x{signal.get(9, 0):x}"
        lines.append(line)
    if abort := _text(top.get(_ABORT)):
        lines.append(f"abort: {abort[:500]}")
    if cause := _text(_message(top.get(_CAUSE)).get(1)):
        lines.append(f"cause: {cause[:300]}")
    thread = list(_fields(threads.get(top.get(_TID), b"")))
    if thread:
        lines.append(f"thread: {_text(dict(thread).get(2))}")
        frames = [v for n, v in thread if n == 4 and isinstance(v, bytes)]
        lines.extend(_frame(i, f) for i, f in enumerate(frames[:max_frames]))
    return "\n".join(lines)
