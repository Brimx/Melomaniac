"""
services/cover_warmer.py — Descarga en segundo plano de portadas al caché de disco
══════════════════════════════════════════════════════════════════════════════════
El caché de portadas (``services/cover_cache``) ya sabe descargar, pero nadie lo
alimentaba desde la UI: cada arranque volvía a pedir las portadas a la red.
``request(url)`` encola una descarga; un único worker con concurrencia acotada
rellena el disco para que el siguiente repintado use el data URI local
(``cover_cache.cached_data_uri``).

Es perezoso y seguro fuera del loop: no crea worker hasta el primer
``request`` dentro de un loop de eventos, y nunca bloquea el hilo de UI
(``asyncio.to_thread`` + semáforo).
"""

from __future__ import annotations

import asyncio
import threading
import time
from typing import Optional

from services import cover_cache

_MAX_CONCURRENCY = 4
_DONE_MAX = 512
_FAILED_MAX = 512
_FAILED_TTL_S = 300.0

_queue: Optional["asyncio.Queue[str]"] = None
_loop: Optional[asyncio.AbstractEventLoop] = None
_pending: set[str] = set()
_done: dict[str, None] = {}
_failed: dict[str, float] = {}
_drain_task: Optional[asyncio.Task] = None
_in_flight_tasks: set[asyncio.Task] = set()
_started = False
_lock = threading.Lock()


def _mark_done(url: str) -> None:
    _failed.pop(url, None)
    if len(_done) >= _DONE_MAX:
        _done.pop(next(iter(_done)), None)
    _done[url] = None


def _mark_failed(url: str) -> None:
    if len(_failed) >= _FAILED_MAX:
        _failed.pop(next(iter(_failed)), None)
    _failed[url] = time.monotonic() + _FAILED_TTL_S


def _is_failed(url: str) -> bool:
    exp = _failed.get(url)
    if exp is None:
        return False
    if time.monotonic() < exp:
        return True
    _failed.pop(url, None)
    return False


def stop() -> None:
    """Detiene el worker y cancela descargas en vuelo (llamado en ``hard_cleanup``)."""
    global _queue, _loop, _drain_task, _started
    with _lock:
        drain = _drain_task
        _drain_task = None
        _started = False
        _queue = None
        _loop = None
    if drain is not None and not drain.done():
        drain.cancel()
    for t in list(_in_flight_tasks):
        if not t.done():
            t.cancel()
    _in_flight_tasks.clear()
    _pending.clear()
    _failed.clear()


def _ensure_worker() -> None:
    """Arranca el worker una sola vez, dentro del loop de eventos en curso."""
    global _queue, _loop, _drain_task, _started
    if _started:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    with _lock:
        if _started:
            return
        _queue = asyncio.Queue()
        _loop = loop
        _started = True
        _drain_task = loop.create_task(_drain())


def request(url: str) -> None:
    """Encola una portada para descargar; no-op si no aplica, ya está o va en vuelo."""
    if not url or not url.startswith(("http://", "https://")):
        return
    if url in _done or url in _pending or _is_failed(url):
        return
    if cover_cache.cached_path_for_url(url) is not None:
        _mark_done(url)
        return
    _ensure_worker()
    q, loop = _queue, _loop
    if q is None or loop is None:
        return
    _pending.add(url)
    try:
        loop.call_soon_threadsafe(q.put_nowait, url)
    except Exception:
        _pending.discard(url)


async def _drain() -> None:
    sem = asyncio.Semaphore(_MAX_CONCURRENCY)
    assert _queue is not None

    async def _one(url: str) -> None:
        ok = False
        async with sem:
            try:
                cached = await asyncio.to_thread(cover_cache.ensure_cached, url)
                ok = cached is not None
            except Exception:
                ok = False
            finally:
                _pending.discard(url)
                if ok:
                    _mark_done(url)
                else:
                    _mark_failed(url)

    try:
        while True:
            url = await _queue.get()
            t = asyncio.create_task(_one(url))
            _in_flight_tasks.add(t)
            t.add_done_callback(_in_flight_tasks.discard)
    except asyncio.CancelledError:
        return
