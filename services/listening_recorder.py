"""Adaptador de una sola línea temporal entre la cola y el historial voluntario."""

from __future__ import annotations

import re
import time
from concurrent.futures import Future
from functools import wraps
from threading import RLock
from typing import Callable

from core.listening import EndReason, ListeningAttempt
from core.models import Track
from core.music_identity import recording_ref, source_ref
from services.play_history import PlayHistory, PlayHistoryWriter

_SENSITIVE = re.compile(r"(?:[a-z][a-z0-9+.-]*://|^[a-z]:[\\/]|^[/\\]|[?&](?:token|signature)=)", re.I)


def _text(value: object) -> str:
    text = str(value or "").strip()
    return "" if _SENSITIVE.search(text) else text[:2048]


def _serialized(method):
    @wraps(method)
    def run(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return run


class ListeningRecorder:
    """Una fuente de posición por intento. Los ticks nunca acceden a disco."""

    def __init__(self, history: PlayHistory, *, clock: Callable[[], float] = time.monotonic):
        self._lock = RLock()
        self.history = history
        self._clock = clock
        self._writer: PlayHistoryWriter | None = None
        self._attempt: ListeningAttempt | None = None
        self._source = ""
        self._last_checkpoint = 0.0
        self.rate = 1.0
        self.generation = 0
        self.degraded = False

    @property
    def enabled(self) -> bool:
        return self._writer is not None

    @_serialized
    def enable(self, *, retention_days=365, on_append=None) -> None:
        if not self.enabled:
            self._writer = PlayHistoryWriter(self.history, retention_days=retention_days, on_append=on_append)

    def disable(self) -> None:
        """Revocar cancela el intento. Ejecutar fuera del bucle de presentación."""
        self.close(discard=True)

    def erase(self, matches, operation: Callable[[], None]) -> None:
        """Invalidar el intento afectado y esperar la escritura desde un worker."""
        completed = Future()

        def execute():
            try:
                operation()
            except Exception as exc:
                completed.set_exception(exc)
            else:
                completed.set_result(None)

        with self._lock:
            current = self._attempt.checkpoint() if self._attempt else None
            if current and matches(current):
                self._attempt = None
                self.generation += 1
            writer = self._writer
            if writer and not writer.enqueue_erasure(execute):
                raise RuntimeError("Escritor de historial no disponible")
        if writer:
            completed.result(timeout=30)
        else:
            operation()

    @_serialized
    def begin(self, track: Track, *, retry: bool = False, context_ref: str | None = None) -> None:
        if not self.enabled:
            return
        try:
            source = source_ref(track)
            if retry and self._attempt and self._source == source:
                self.boundary()
                return
            self.finish(EndReason.REPLACED)
            self._source = source
            self._attempt = ListeningAttempt(
                recording_ref=recording_ref(track), source_ref=source, context_ref=context_ref,
                duration_ms=track.duration_ms or None, title=_text(track.name),
                artist=_text(track.artist), album=_text(track.album), genre=_text(track.genre),
                isrc=_text(track.isrc), release_date=_text(track.release_date),
            )
            self._last_checkpoint = self._clock()
        except (ValueError, TypeError, AttributeError, OverflowError):
            self._attempt = None
            self.degraded = True

    @_serialized
    def observe(self, track: Track, position_ms: int, duration_ms: int, generation: int) -> None:
        if not self.enabled:
            return
        if not self._attempt:
            self.begin(track)
        attempt = self._attempt
        if attempt is None:
            return
        now = self._clock()
        if duration_ms > 0:
            attempt.set_duration(duration_ms)
        attempt.sample(position_ms, now, generation=generation, rate=self.rate)
        if now - self._last_checkpoint >= 15:
            self.checkpoint()

    @_serialized
    def checkpoint(self) -> None:
        if self._attempt and self._writer:
            event = self._attempt.checkpoint()
            if event and not self._writer.submit(event, checkpoint=True):
                self.degraded = True
            self._last_checkpoint = self._clock()

    @_serialized
    def boundary(self, *, save: bool = False) -> None:
        self.generation += 1
        if self._attempt:
            self._attempt.discontinuity()
            if save:
                self.checkpoint()

    @_serialized
    def finish(self, reason: EndReason | str) -> None:
        self.generation += 1
        attempt, self._attempt = self._attempt, None
        if attempt and self._writer:
            event = attempt.finish(reason)
            if event and not self._writer.submit(event):
                self.degraded = True

    def close(self, *, discard=False) -> None:
        with self._lock:
            if discard and self._attempt and self._writer:
                self._writer.discard(self._attempt.attempt_id)
                self._attempt = None
            self.finish(EndReason.CLOSED)
            writer, self._writer = self._writer, None
        if writer and not writer.close(timeout=3):
            self.degraded = True
