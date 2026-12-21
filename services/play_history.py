"""Historial local append-only con recuperación y escritura fuera del bucle de UI."""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
from queue import Queue
from threading import Lock, Thread
from typing import Callable, Iterable

from core.jobs import JobJournal
from core.listening import EndReason, ListenEvent, opaque_ref, utc_datetime

_MAX_LINE_BYTES = 128 * 1024


def _write_atomic(path: Path, data: bytes) -> None:
    _write_records_atomic(path, (data,))


def _write_records_atomic(path: Path, records: Iterable[bytes]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".listen-", delete=False)
    tmp = Path(stream.name)
    try:
        with stream:
            for record in records:
                stream.write(record)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    _sync_directory(path.parent)


def _sync_directory(path: Path) -> None:
    if os.name != "nt":
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def _encode(event: ListenEvent) -> bytes:
    return json.dumps(event.to_dict(), ensure_ascii=False, separators=(",", ":")).encode() + b"\n"


def _decode(line: bytes) -> ListenEvent | None:
    if len(line) > _MAX_LINE_BYTES:
        return None
    try:
        data = json.loads(line)
        if not isinstance(data, dict):
            return None
        event = ListenEvent.from_dict(data)
    except (ValueError, TypeError, KeyError, OverflowError):
        return None
    return event if event.played_ms > 0 else None


class PlayHistory:
    """El JSONL conserva los finales. Los provisionales son archivos atómicos separados."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._pending = self.path.with_name(self.path.name + ".pending")
        self._purging = self.path.with_name(self.path.name + ".purge")
        self._journal = JobJournal(self.path)
        self._stamp: tuple[int, ...] | None = None
        self._attempts: set[str] = set()
        self._unterminated = False
        self.corrupt_lines = 0

    @contextmanager
    def _locked(self):
        deadline = time.monotonic() + 3
        while True:
            with self._journal.claim("listen") as claimed:
                if claimed:
                    if self._purging.exists():
                        self._complete_purge()
                    yield
                    return
            if time.monotonic() >= deadline:
                raise TimeoutError("Historial de escucha ocupado")
            time.sleep(0.025)

    def _file_stamp(self) -> tuple[int, ...] | None:
        try:
            st = self.path.stat()
        except FileNotFoundError:
            return None
        return st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size

    def _read(self) -> list[ListenEvent]:
        rows: list[ListenEvent] = []
        attempts: set[str] = set()
        corrupt = 0
        self._unterminated = False
        if self.path.is_file():
            with self.path.open("rb") as stream:
                line = stream.readline(_MAX_LINE_BYTES + 1)
                while line:
                    event = _decode(line) if line.endswith(b"\n") else None
                    if event is None:
                        corrupt += 1
                        while len(line) > _MAX_LINE_BYTES and not line.endswith(b"\n"):
                            line = stream.readline(_MAX_LINE_BYTES + 1)
                    elif event.attempt_id not in attempts:
                        attempts.add(event.attempt_id)
                        rows.append(event)
                    self._unterminated = bool(line and not line.endswith(b"\n"))
                    line = stream.readline(_MAX_LINE_BYTES + 1)
        self.corrupt_lines = corrupt
        self._stamp, self._attempts = self._file_stamp(), attempts
        return rows

    def read(self) -> list[ListenEvent]:
        with self._locked():
            return self._read()

    def _repair_tail(self) -> None:
        if not self.path.is_file():
            return
        with self.path.open("r+b") as stream:
            size = stream.seek(0, os.SEEK_END)
            if not size:
                return
            stream.seek(max(0, size - _MAX_LINE_BYTES))
            tail = stream.read()
            if tail.endswith(b"\n"):
                return
            suffix = tail.rsplit(b"\n", 1)[-1]
            if _decode(suffix) is not None and (b"\n" in tail or len(tail) == size):
                stream.write(b"\n")
            elif b"\n" in tail or len(tail) == size:
                stream.truncate(size - len(suffix))
            else:
                # Una línea sobredimensionada sigue aislada como corrupta.
                stream.write(b"\n")
            stream.flush()
            os.fsync(stream.fileno())

    def _checkpoint_path(self, attempt_id: str) -> Path:
        return self._pending / (sha256(opaque_ref(attempt_id).encode()).hexdigest() + ".json")

    def checkpoint(self, event: ListenEvent) -> None:
        if event.end_reason != EndReason.INTERRUPTED:
            raise ValueError("El checkpoint debe representar una interrupción")
        with self._locked():
            if self._stamp != self._file_stamp():
                self._read()
            if event.attempt_id not in self._attempts and event.played_ms > 0:
                path = self._checkpoint_path(event.attempt_id)
                saved = _decode(path.read_bytes()) if path.is_file() else None
                if saved is None or saved.played_ms <= event.played_ms:
                    _write_atomic(path, _encode(event))

    def _append(self, event: ListenEvent) -> bool:
        if event.played_ms <= 0:
            return False
        if self._unterminated or self._stamp != self._file_stamp():
            self._repair_tail()
            self._read()
        checkpoint = self._checkpoint_path(event.attempt_id)
        if event.attempt_id in self._attempts:
            checkpoint.unlink(missing_ok=True)
            return False
        existed = self.path.is_file()
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "ab") as stream:
            stream.write(_encode(event))
            stream.flush()
            os.fsync(stream.fileno())
        if not existed:
            _sync_directory(self.path.parent)
        self._stamp = self._file_stamp()
        self._attempts.add(event.attempt_id)
        checkpoint.unlink(missing_ok=True)
        return True

    def append(self, event: ListenEvent) -> bool:
        with self._locked():
            return self._append(event)

    def discard(self, attempt_id: str) -> None:
        with self._locked():
            checkpoint = self._checkpoint_path(attempt_id)
            if checkpoint.is_file():
                checkpoint.unlink()
                _sync_directory(self._pending)

    def recover(self) -> int:
        with self._locked():
            recovered = 0
            for path in self._pending.glob("*.json"):
                with path.open("rb") as stream:
                    event = _decode(stream.read(_MAX_LINE_BYTES + 1))
                if event and event.end_reason == EndReason.INTERRUPTED and path == self._checkpoint_path(event.attempt_id):
                    recovered += self._append(event)
            return recovered

    def _complete_purge(self) -> None:
        payload = self._purging.read_bytes()
        if payload != b"1\n":
            bounds = json.loads(payload)
            start, end = (utc_datetime(datetime.fromisoformat(x)) if x else None for x in bounds)
            self._rewrite_retained(start, end)
            return
        for item in self._pending.glob("*"):
            if item.is_file():
                item.unlink()
        if self._pending.exists():
            _sync_directory(self._pending)
        self.path.unlink(missing_ok=True)
        _sync_directory(self.path.parent)
        self._purging.unlink(missing_ok=True)
        _sync_directory(self.path.parent)
        self._stamp = None
        self._attempts.clear()
        self._unterminated = False
        self.corrupt_lines = 0

    def purge(self) -> None:
        with self._locked():
            _write_atomic(self._purging, b"1\n")
            self._complete_purge()

    @staticmethod
    def in_range(event: ListenEvent, start: datetime | None, end: datetime | None) -> bool:
        value = event.started_at_utc
        return (start is None or start <= value) and (end is None or value < end)

    def _rewrite_retained(self, start: datetime | None, end: datetime | None) -> int:
        removed = 0
        if self.path.exists():
            rows = self._read()
            kept = [row for row in rows if not self.in_range(row, start, end)]
            removed = len(rows) - len(kept)
            if removed:
                _write_records_atomic(self.path, (_encode(row) for row in kept))
        for path in self._pending.glob("*.json"):
            with path.open("rb") as stream:
                event = _decode(stream.read(_MAX_LINE_BYTES + 1))
            if event and self.in_range(event, start, end):
                path.unlink()
                _sync_directory(self._pending)
        self._purging.unlink(missing_ok=True)
        _sync_directory(self.path.parent)
        return removed

    def delete_range(self, start: datetime | None, end: datetime | None) -> int:
        """Borra por fecha de inicio UTC en un intervalo semiabierto."""
        start = utc_datetime(start) if start is not None else None
        end = utc_datetime(end) if end is not None else None
        if start is None and end is None:
            raise ValueError("Usa purge para borrar todo el historial")
        if start is not None and end is not None and start >= end:
            raise ValueError("Intervalo de borrado inválido")
        with self._locked():
            bounds = [value.isoformat() if value is not None else None for value in (start, end)]
            _write_atomic(self._purging, json.dumps(bounds).encode())
            return self._rewrite_retained(start, end)

    def export(self, destination: Path, *, start: datetime | None = None, end: datetime | None = None) -> int:
        """Copia un historial local válido y consistente en JSONL a la ruta elegida."""
        destination = Path(destination)
        resolved = destination.resolve()
        database = self.path.resolve()
        if resolved.is_relative_to(self._pending.resolve()) or (
            resolved.parent == database.parent and (
                resolved.name == database.name or resolved.name.startswith(database.name + ".")
            )
        ):
            raise ValueError("El destino de exportación coincide con un archivo interno")
        start = utc_datetime(start) if start is not None else None
        end = utc_datetime(end) if end is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("Intervalo de exportación inválido")
        with self._locked():
            rows = [row for row in self._read() if self.in_range(row, start, end)]
        _write_records_atomic(destination, (_encode(row) for row in rows))
        return len(rows)


class PlayHistoryWriter:
    """Un escritor por instalación, con checkpoints y finales en orden FIFO."""

    def __init__(
        self, history: PlayHistory, *, max_pending: int = 128, retention_days: int | None = 365,
        on_append: Callable[[ListenEvent], None] | None = None,
    ) -> None:
        if max_pending < 1:
            raise ValueError("Capacidad de escritura inválida")
        self.history = history
        if retention_days is not None and (type(retention_days) is not int or not 1 <= retention_days <= 365):
            raise ValueError("Retención de escucha inválida")
        self._retention_days = retention_days
        self._on_append = on_append
        self._retention_next: datetime | None = None
        self._jobs: Queue = Queue()
        self._max_pending = max_pending
        self._lock = Lock()
        self._closed = False
        self.dropped = 0
        self.last_error: str | None = None
        self._thread = Thread(target=self._run, name="play-history", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            with self.history._journal.claim("writer") as claimed:
                if not claimed:
                    self.last_error = "HistoryWriterAlreadyActive"
                    return
                self._recover_and_write()
        except OSError as exc:
            self.last_error = type(exc).__name__

    def _recover_and_write(self) -> None:
        try:
            self._prune(datetime.now(timezone.utc))
            self.history.recover()
        except OSError as exc:
            self.last_error = type(exc).__name__
        while (job := self._jobs.get()) is not None:
            fn, payload = job
            try:
                fn(payload)
            except (OSError, ValueError) as exc:
                self.last_error = type(exc).__name__

    def _enqueue(self, fn: Callable, payload, *, bounded: bool = True) -> bool:
        with self._lock:
            if self._closed or not self._thread.is_alive():
                return False
            if bounded and self._jobs.qsize() >= self._max_pending:
                self.dropped += 1
                return False
            self._jobs.put_nowait((fn, payload))
            return True

    def submit(self, event: ListenEvent, *, checkpoint: bool = False) -> bool:
        return self._enqueue(self._write, (event, checkpoint))

    def _prune(self, now: datetime) -> None:
        if self._retention_days is not None and (self._retention_next is None or now >= self._retention_next):
            self.history.delete_range(None, now - timedelta(days=self._retention_days))
            self._retention_next = now + timedelta(days=1)

    def _write(self, request: tuple[ListenEvent, bool]) -> None:
        event, checkpoint = request
        now = datetime.now(timezone.utc)
        self._prune(now)
        if self._retention_days is not None and event.started_at_utc < now - timedelta(days=self._retention_days):
            return
        if checkpoint:
            self.history.checkpoint(event)
        elif self.history.append(event) and self._on_append is not None:
            try:
                self._on_append(event)
            except Exception as exc:  # La escucha local ya es durable.
                self.last_error = type(exc).__name__

    def delete_range(self, start: datetime | None, end: datetime | None) -> bool:
        """Encola el borrado detrás de todos los registros ya aceptados."""
        return self._enqueue(lambda bounds: self.history.delete_range(*bounds), (start, end), bounded=False)

    def enqueue_erasure(self, erase: Callable[[], None]) -> bool:
        """Ordenar el borrado de historial y envíos tras las escrituras aceptadas."""
        return self._enqueue(lambda fn: fn(), erase, bounded=False)

    def discard(self, attempt_id: str) -> bool:
        return self._enqueue(self.history.discard, opaque_ref(attempt_id), bounded=False)

    def close(self, timeout: float | None = None) -> bool:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._jobs.put_nowait(None)
        self._thread.join(timeout)
        return not self._thread.is_alive() and self.last_error is None and self.dropped == 0
