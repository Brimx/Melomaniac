"""
services/import_covers.py — Portadas para playlists importadas desde texto
════════════════════════════════════════════════════════════════════════════
Un TXT/CSV/M3U sin audio solo trae artista y título. Este módulo busca en
segundo plano la carátula de cada canción y devuelve su **URL https** (no
bytes: los manifiestos se persisten y las listas ya saben cachear URLs).

Deezer va primero porque tolera muchas más peticiones que iTunes. Todo
candidato pasa por ``engine.match.same_recording``: sin coincidencia clara la
pista se queda sin portada. La clave de deduplicado y de caché negativa es
siempre artista + título, nunca el álbum (aquí no lo hay).
"""

from __future__ import annotations

import asyncio
import inspect
import os
import threading
import time
from collections import deque
from typing import Callable, Iterable

from core.config import (
    COVER_DEEZER_INTERVAL,
    COVER_HTTP_TIMEOUT,
    COVER_ITUNES_BULK_INTERVAL,
    COVER_RATE_LIMIT_COOLDOWN,
    TRANSFER_MAX_CONSECUTIVE_ERRORS,
)
from core.models import Track
from engine.match import same_recording
from services import settings_store

__all__ = ["ImportCoverFinder", "ImportCoverJobs", "needs_cover"]

_DEEZER_URL = "https://api.deezer.com/search"
_ITUNES_URL = "https://itunes.apple.com/search"
_INTERVALS = {"deezer": COVER_DEEZER_INTERVAL, "itunes": COVER_ITUNES_BULK_INTERVAL}
_WORKERS = 2
_BATCH_SIZE = 20
_BATCH_SECONDS = 1.0
_RATE_LIMIT_RETRIES = 2


def needs_cover(track: Track) -> bool:
    """Sin portada, sin audio local legible y con datos para validar el resultado."""
    if track.img_url or not str(track.name or "").strip() or not str(track.artist or "").strip():
        return False
    return not (track.source_path and os.path.isfile(track.source_path))


def _song_key(track: Track) -> tuple[str, str]:
    return (
        " ".join(str(track.artist or "").casefold().split()),
        " ".join(str(track.name or "").casefold().split()),
    )


def _deezer_candidates(data: dict):
    for item in data.get("data") or []:
        if not isinstance(item, dict):
            continue
        album = item.get("album") or {}
        url = str(album.get("cover_big") or album.get("cover_xl") or album.get("cover_medium") or "")
        if "/cover//" in url:  # marcador de posición de Deezer
            continue
        yield str(item.get("title") or ""), str((item.get("artist") or {}).get("name") or ""), url


def _itunes_candidates(data: dict):
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = str(item.get("artworkUrl100") or "").replace("100x100bb", "600x600bb")
        yield str(item.get("trackName") or ""), str(item.get("artistName") or ""), url


class ImportCoverFinder:
    """Busca una canción en Deezer e iTunes con la sesión y el breaker de ``services.covers``.

    ``services.covers`` (y con él ``requests``) se importa al primer uso: la
    instancia se crea al montar la UI.

    Args:
        get: ``(url, params) -> (status, dict)`` inyectable para tests.
    """

    def __init__(self, get=None, intervals: dict[str, float] | None = None) -> None:
        self._get = get
        self._resolver = None
        self._intervals = _INTERVALS if intervals is None else intervals
        self._slots: dict[str, float] = {}
        self._blocked: dict[str, float] = {}
        self._slot_lock = threading.Lock()

    def blocked_for(self, provider: str) -> float:
        """Segundos que faltan para poder volver a consultar ``provider``."""
        from services.covers import cover_breaker

        own = self._blocked.get(provider, 0.0) - time.monotonic()
        shared = cover_breaker.remaining() if cover_breaker.is_open else 0.0
        return max(0.0, own, shared)

    def wait_needed(self) -> float:
        """Espera mínima hasta que algún proveedor quede libre."""
        return min(self.blocked_for(provider) for provider in _INTERVALS)

    def wait_all(self) -> float:
        """Espera hasta que todos los proveedores queden libres."""
        return max(self.blocked_for(provider) for provider in _INTERVALS)

    def session(self):
        """Sesión HTTP de ``CoverResolver``, creada al primer uso."""
        from services.covers import CoverResolver

        with self._slot_lock:
            if self._resolver is None:
                self._resolver = CoverResolver()
            return self._resolver._sess()

    def close(self) -> None:
        if self._resolver is not None:
            self._resolver.close()

    def _request(self, provider: str, url: str, params: dict) -> tuple[int, dict]:
        with self._slot_lock:
            now = time.monotonic()
            start = max(now, self._slots.get(provider, 0.0))
            self._slots[provider] = start + self._intervals.get(provider, 0.0)
        if start > now:
            time.sleep(start - now)
        if self._get is not None:
            return self._get(url, params)
        response = self.session().get(url, params=params, timeout=COVER_HTTP_TIMEOUT)
        if response.status_code != 200:
            return response.status_code, {}
        data = response.json()
        return 200, data if isinstance(data, dict) else {}

    def lookup(self, artist: str, title: str) -> str | None:
        """URL https de la carátula; ``""`` si no existe; ``None`` si hubo límite de peticiones.

        Raises:
            OSError: un proveedor falló (red o respuesta rota) y ninguno encontró nada.
        """
        query = f"{artist} {title}"
        providers = (
            ("deezer", _DEEZER_URL, {"q": query, "limit": 5}, _deezer_candidates),
            ("itunes", _ITUNES_URL,
             {"term": query, "media": "music", "entity": "song", "limit": 5}, _itunes_candidates),
        )
        limited = failed = False
        for provider, url, params, candidates in providers:
            if self.blocked_for(provider):
                limited = True
                continue
            try:
                status, data = self._request(provider, url, params)
                # Deezer avisa la cuota con HTTP 200 y ``error.code == 4``.
                error = data.get("error") if isinstance(data, dict) else None
                if status in (403, 429) or (isinstance(error, dict) and error.get("code") == 4):
                    self._blocked[provider] = time.monotonic() + COVER_RATE_LIMIT_COOLDOWN
                    limited = True
                    continue
                if status != 200 or error:
                    failed = True
                    continue
                for found_title, found_artist, cover in candidates(data):
                    if cover.startswith("https://") and same_recording(
                        title, artist, found_title, found_artist
                    ):
                        return cover
            except Exception:
                failed = True
        if limited:
            return None
        if failed:
            raise OSError("cover providers unavailable")
        return ""


class ImportCoverJobs:
    """Trabajos cancelables de portadas; una sola instancia por sesión.

    ``apply`` recibe ``[(track, url), ...]`` en el bucle de UI y puede devolver
    ``False`` para detener el trabajo (la playlist ya no existe).
    """

    def __init__(self, finder: ImportCoverFinder | None = None) -> None:
        self._finder = finder or ImportCoverFinder()
        self._found: dict[tuple[str, str], str] = {}
        self._missing: set[tuple[str, str]] = set()
        self._tasks: dict[str, asyncio.Task] = {}
        self._attempted: set[str] = set()
        self._closed = False

    def start(
        self,
        key: str,
        tracks: Iterable[Track],
        apply: Callable,
        *,
        is_current: Callable[[], bool] = lambda: True,
        once: bool = False,
    ) -> asyncio.Task | None:
        """Lanza el trabajo ``key``, sustituyendo al anterior con la misma clave.

        Con ``once`` no hace nada si ``key`` ya se intentó en esta sesión.
        """
        if self._closed or not settings_store.get_covers_online():
            return None
        if once and key in self._attempted:
            return None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        self._attempted.add(key)
        previous = self._tasks.get(key)
        if previous is not None:
            previous.cancel()
        task = loop.create_task(self._run(list(tracks), apply, is_current))
        self._tasks[key] = task

        def _done(done: asyncio.Task) -> None:
            if self._tasks.get(key) is done:
                del self._tasks[key]
            if not done.cancelled() and done.exception() is not None:
                print(f"[WARN] import covers ({type(done.exception()).__name__})")

        task.add_done_callback(_done)
        return task

    def start_for_loaded(self, state, tracks: list[Track]) -> asyncio.Task | None:
        """Portadas para la playlist recién importada en Gestión (mismos ``Track``)."""
        local = [track for track in tracks if track.platform == "local"]
        if not local or not state.tracks:
            return None
        generation = state._load_gen

        def _apply(found: list[tuple[Track, str]]) -> None:
            for track, url in found:
                if not track.img_url:
                    track.img_url = url
            state.notify()

        return self.start("manage", local, _apply, is_current=lambda: state._load_gen == generation)

    async def close(self) -> None:
        """Cancela todo al cerrar la app."""
        self._closed = True
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._finder.close()

    async def _run(self, tracks: list[Track], apply: Callable, is_current: Callable[[], bool]) -> None:
        pending = await asyncio.to_thread(lambda: [t for t in tracks if needs_cover(t)])
        groups: dict[tuple[str, str], list[Track]] = {}
        for track in pending:
            groups.setdefault(_song_key(track), []).append(track)

        buffer: list[tuple[Track, str]] = []
        queue: deque[tuple[tuple[str, str], int]] = deque()
        for key, same in groups.items():
            if key in self._found:
                buffer.extend((track, self._found[key]) for track in same)
            elif key not in self._missing:
                queue.append((key, 0))

        stopped = False
        errors = 0
        last_flush = time.monotonic()
        lock = asyncio.Lock()

        async def flush() -> None:
            nonlocal stopped, last_flush
            async with lock:
                if not is_current():
                    stopped = True
                last_flush = time.monotonic()
                if stopped or not buffer:
                    return
                batch = buffer[:]
                buffer.clear()
                result = apply(batch)
                if inspect.isawaitable(result):
                    result = await result
                if result is False:
                    stopped = True

        async def worker() -> None:
            nonlocal stopped, errors
            while queue and not stopped:
                key, attempt = queue.popleft()
                # Un reintento espera a los dos: el que falta por consultar es el que limitó.
                needed = self._finder.wait_all if attempt else self._finder.wait_needed
                wait = needed()
                while wait and not stopped and is_current():
                    await asyncio.sleep(min(wait, _BATCH_SECONDS))
                    wait = needed()
                if stopped or not is_current() or not settings_store.get_covers_online():
                    stopped = stopped or not is_current()
                    return
                same = groups[key]
                try:
                    url = await asyncio.to_thread(self._finder.lookup, same[0].artist, same[0].name)
                except OSError:
                    errors += 1
                    if errors >= TRANSFER_MAX_CONSECUTIVE_ERRORS:  # sin red: no insistir
                        queue.clear()
                    continue
                errors = 0
                if url is None:
                    if attempt < _RATE_LIMIT_RETRIES:
                        queue.append((key, attempt + 1))
                elif not url:
                    self._missing.add(key)
                else:
                    self._found[key] = url
                    buffer.extend((track, url) for track in same)
                    if len(buffer) >= _BATCH_SIZE:
                        await flush()

        workers = [asyncio.create_task(worker()) for _ in range(min(_WORKERS, len(queue)))]
        try:
            running = set(workers)
            while running:
                done, running = await asyncio.wait(running, timeout=_BATCH_SECONDS)
                for task in done:
                    task.result()
                if time.monotonic() - last_flush >= _BATCH_SECONDS:
                    await flush()
            await flush()
        finally:
            for task in workers:
                task.cancel()
