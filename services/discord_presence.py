"""Cliente mínimo de Discord Rich Presence sobre el IPC local (solo stdlib).

Trama: ``<II`` (opcode, longitud) + JSON UTF-8. Todo el I/O ocurre en un hilo
daemon propio; ninguna excepción sale de él y no se registran títulos.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import sys
import threading
import time
import uuid
from typing import Any, Callable

from core.models import Track

_OP_HANDSHAKE, _OP_FRAME, _OP_CLOSE, _OP_PING, _OP_PONG = range(5)
_HEADER = struct.Struct("<II")
_MAX_FRAME_BYTES = 64 * 1024
_MIN_INTERVAL_S = 4.0  # Discord admite 5 actualizaciones cada 20 s.
_RETRY_INTERVAL_S = 30.0
_SOCKET_TIMEOUT_S = 5.0
_PIPE_COUNT = 10
_TEXT_LIMIT = 128
_IMAGE_LIMIT = 256
_ACTIVITY_LISTENING = 2
_DISPLAY_STATE = 1


def _text(value: str) -> str:
    """Recorta a 128 y rellena hasta 2 caracteres, el mínimo que acepta Discord."""
    value = str(value or "").strip()[:_TEXT_LIMIT]
    return value.ljust(2, "\u200b") if value else ""


def build_activity(track: Track, *, position_ms: int, duration_ms: int, now: float) -> dict[str, Any]:
    """Actividad «Escuchando» sin rutas locales ni URLs de streaming."""
    activity: dict[str, Any] = {"type": _ACTIVITY_LISTENING, "status_display_type": _DISPLAY_STATE}
    if title := _text(track.name):
        activity["details"] = title
    if artist := _text(track.artist):
        activity["state"] = artist
    if duration_ms and duration_ms > 0:
        start = int(now * 1000) - min(max(0, int(position_ms)), int(duration_ms))
        activity["timestamps"] = {"start": start, "end": start + int(duration_ms)}
    assets: dict[str, str] = {}
    image = str(track.img_url or "")
    if image.startswith("https://") and len(image) <= _IMAGE_LIMIT:
        assets["large_image"] = image
    if album := _text(track.album):
        assets["large_text"] = album
    if assets:
        activity["assets"] = assets
    return activity


class _SocketTransport:
    def __init__(self, sock: socket.socket) -> None:
        self._sock = sock

    def write(self, data: bytes) -> None:
        self._sock.sendall(data)

    def read(self, size: int) -> bytes:
        return self._sock.recv(size)

    def close(self) -> None:
        self._sock.close()


def _unix_socket_dirs() -> list[str]:
    bases = [os.environ.get(name) for name in ("XDG_RUNTIME_DIR", "TMPDIR", "TMP", "TEMP")]
    subdirs = ("", "app/com.discordapp.Discord", "snap.discord", ".flatpak/dev.vencord.Vesktop/xdg-run")
    return [
        os.path.join(base, sub)
        for base in dict.fromkeys([*filter(None, bases), "/tmp"])
        for sub in subdirs
    ]


def open_transport() -> Any:
    """Abre el primer IPC de Discord disponible; ``OSError`` si no hay ninguno."""
    if sys.platform == "win32":
        for index in range(_PIPE_COUNT):
            try:
                return open(rf"\\?\pipe\discord-ipc-{index}", "r+b", buffering=0)
            except OSError:
                continue
    else:
        for folder in _unix_socket_dirs():
            for index in range(_PIPE_COUNT):
                path = os.path.join(folder, f"discord-ipc-{index}")
                if not os.path.exists(path):
                    continue
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(_SOCKET_TIMEOUT_S)
                try:
                    sock.connect(path)
                except OSError:
                    sock.close()
                    continue
                return _SocketTransport(sock)
    raise OSError("Discord IPC no disponible")


def write_frame(transport: Any, opcode: int, payload: dict) -> None:
    body = json.dumps(payload).encode("utf-8")
    view = memoryview(_HEADER.pack(opcode, len(body)) + body)
    while view:
        written = transport.write(view)
        if written is None:  # ``sendall`` escribe todo y no devuelve tamaño.
            return
        if written <= 0:
            raise OSError("IPC cerrado")
        view = view[written:]


def _read_exact(transport: Any, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = transport.read(size - len(data))
        if not chunk:
            raise OSError("IPC cerrado")
        data += chunk
    return bytes(data)


def read_frame(transport: Any) -> tuple[int, dict]:
    opcode, length = _HEADER.unpack(_read_exact(transport, _HEADER.size))
    if length > _MAX_FRAME_BYTES:
        raise OSError("Trama IPC demasiado grande")
    return opcode, json.loads(_read_exact(transport, length).decode("utf-8"))


def _read_reply(transport: Any) -> dict:
    """Siguiente respuesta útil, atendiendo los ping intermedios."""
    while True:
        opcode, payload = read_frame(transport)
        if opcode == _OP_PING:
            write_frame(transport, _OP_PONG, payload)
        elif opcode == _OP_FRAME:
            return payload
        elif opcode == _OP_CLOSE:
            raise OSError("Discord cerró el IPC")


class DiscordPresence:
    """Publica la última actividad pedida desde un único hilo daemon."""

    def __init__(
        self,
        client_id: str,
        *,
        connect: Callable[[], Any] = open_transport,
        min_interval: float = _MIN_INTERVAL_S,
        retry_interval: float = _RETRY_INTERVAL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client_id = client_id
        self._connect = connect
        self._min_interval = min_interval
        self._retry_interval = retry_interval
        self._clock = clock
        self._cond = threading.Condition()
        self._activity: dict | None = None
        self._pending = False
        self._closed = False
        self._thread: threading.Thread | None = None
        # Solo los toca el hilo.
        self._transport: Any = None
        self._next_send = 0.0
        self._refresh_at: float | None = None

    def set_activity(self, activity: dict | None) -> None:
        """Última actividad gana; ``None`` la borra. No bloquea."""
        with self._cond:
            if self._closed or (self._thread is None and activity is None):
                return
            self._activity = activity
            self._pending = True
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="discord-presence", daemon=True)
                self._thread.start()
            self._cond.notify()

    def close(self) -> None:
        """Idempotente y sin esperar al hilo: al salir, Discord borra la actividad."""
        with self._cond:
            self._closed = True
            self._cond.notify()

    def _wait_for_work(self) -> bool:
        with self._cond:
            while not self._closed:
                due = self._next_send if self._pending else self._refresh_at
                delay = None if due is None else due - self._clock()
                if delay is not None and delay <= 0:
                    return True
                self._cond.wait(delay)
            return False

    def _run(self) -> None:
        while self._wait_for_work():
            with self._cond:
                activity = self._activity
                self._pending = False
            self._publish(activity)
        if self._transport is not None:
            try:
                write_frame(self._transport, _OP_CLOSE, {})
            except Exception:  # noqa: BLE001
                pass
            self._drop()

    def _publish(self, activity: dict | None) -> None:
        if activity is None and self._transport is None:
            self._refresh_at = None
            return
        try:
            if self._transport is None:
                self._handshake()
            write_frame(self._transport, _OP_FRAME, {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": activity},
                "nonce": str(uuid.uuid4()),
            })
            _read_reply(self._transport)
        except Exception:  # noqa: BLE001 - Discord cerrado o caído: reintento silencioso.
            self._drop()
        now = self._clock()
        self._next_send = now + self._min_interval
        # Con actividad viva se reenvía cada tanto: reconecta y detecta reinicios de Discord.
        self._refresh_at = now + self._retry_interval if activity is not None else None

    def _handshake(self) -> None:
        self._transport = self._connect()
        write_frame(self._transport, _OP_HANDSHAKE, {"v": 1, "client_id": self._client_id})
        if _read_reply(self._transport).get("evt") != "READY":
            raise OSError("Handshake rechazado")

    def _drop(self) -> None:
        transport, self._transport = self._transport, None
        if transport is not None:
            try:
                transport.close()
            except Exception:  # noqa: BLE001
                pass
