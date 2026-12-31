"""Lectura de la API pública (no oficial) de stats.fm e importación al almacén de escuchas."""

from __future__ import annotations

import re
import threading
from datetime import datetime
from typing import TYPE_CHECKING
from urllib.parse import quote, urlsplit

if TYPE_CHECKING:
    import httpx

from services.listening_import import parse_statsfm
from services.listening_network import ListeningNetworkError
from services.listening_store import ImportRevokedError, ListeningStore

_API = "https://api.stats.fm/api/v1"
_PAGE_SIZE = 2000
_MAX_PAGES = 200
_TRACK_BATCH = 100
_FIRST_IMPORT = 10_000
_OVERLAP_S = 86_400
_RETRIES = 3
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,200}\Z", re.ASCII)
_SPOTIFY_ID = re.compile(r"[A-Za-z0-9]{22}\Z")
_APPLE_ID = re.compile(r"\d{1,20}\Z")


def username_from(text: str) -> str:
    """Acepta un usuario o un enlace ``stats.fm/<usuario>``."""
    value = str(text or "").strip()
    if "stats.fm" in value.casefold():
        try:
            url = urlsplit(value if "://" in value else f"https://{value}")
        except ValueError:
            raise ListeningNetworkError("invalid") from None
        parts = [part for part in url.path.split("/") if part]
        if (url.hostname or "").removeprefix("www.") != "stats.fm" or not parts:
            raise ListeningNetworkError("invalid")
        value = parts[1] if parts[0] == "user" and len(parts) > 1 else parts[0]
    if not value or len(value) > 100 or value in (".", "..") or any(c in value for c in "/\\?#"):
        raise ListeningNetworkError("invalid")
    return value


def _count(value: object) -> int | None:
    return value if type(value) is int and 0 <= value < 2**53 else None


def _text(value: object) -> str:
    return value.strip()[:2048] if isinstance(value, str) else ""


def _identifier(value: object) -> str:
    text = str(value) if type(value) is int else value if isinstance(value, str) else ""
    return text if _ID.fullmatch(text) else ""


def _stream(row: object) -> dict | None:
    if not isinstance(row, dict):
        return None
    ident, track, stamp = _identifier(row.get("id")), _count(row.get("trackId")), row.get("endTime")
    if not ident or not track or not isinstance(stamp, str):
        return None
    try:
        ended = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        if ended.utcoffset() is None or ended.timestamp() < 0:
            return None
    except (ValueError, OverflowError, OSError):
        return None
    return {"id": ident, "track_id": track, "ended": ended, "played_ms": _count(row.get("playedMs")),
            "album_id": _count(row.get("albumId")), "name": _text(row.get("trackName"))}


def _track(row: dict) -> dict | None:
    def named(key: str) -> dict:
        items = row.get(key)
        return {item.get("id"): _text(item.get("name")) for item in items
                if isinstance(item, dict) and type(item.get("id")) is int and _text(item.get("name"))
                } if isinstance(items, list) else {}

    external = row.get("externalIds")
    external = external if isinstance(external, dict) else {}

    def first(key: str, pattern: re.Pattern) -> str:
        values = external.get(key)
        return next((v for v in values if isinstance(v, str) and pattern.fullmatch(v)), "") \
            if isinstance(values, list) else ""

    artists = ", ".join(named("artists").values())
    if not artists:
        return None
    return {"name": _text(row.get("name")), "artists": artists[:2048], "albums": named("albums"),
            "duration_ms": _count(row.get("durationMs")), "spotify": first("spotify", _SPOTIFY_ID),
            "apple": first("appleMusic", _APPLE_ID)}


class StatsFMClient:
    """Una petición a la vez, sin redirecciones y cancelable entre peticiones."""

    def __init__(self, http: httpx.Client, *, cancel: threading.Event | None = None):
        self.http = http
        self._cancel = cancel or threading.Event()
        self._lock = threading.Lock()

    def _get(self, path: str, params: dict | None = None) -> dict:
        import httpx

        for attempt in range(_RETRIES + 1):
            with self._lock:
                if self._cancel.is_set():
                    raise ListeningNetworkError("cancelled")
                try:
                    response = self.http.get(f"{_API}{path}", params=params, timeout=15.0, follow_redirects=False)
                except httpx.HTTPError:
                    raise ListeningNetworkError("offline") from None
            if response.status_code != 429:
                break
            wait = response.headers.get("Retry-After", "")
            if attempt == _RETRIES or self._cancel.wait(min(int(wait), 30) if wait.isdecimal() else 5):
                raise ListeningNetworkError("cancelled" if self._cancel.is_set() else "limited")
        if response.status_code == 404:
            raise ListeningNetworkError("missing")
        if response.status_code in (401, 403):
            raise ListeningNetworkError("private")
        try:
            body = response.json() if response.status_code == 200 else None
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise ListeningNetworkError("waiting")
        return body

    def user(self, text: str) -> tuple[str, str]:
        """Devuelve ``(id, nombre)`` de un perfil con historial público."""
        item = self._get(f"/users/{quote(username_from(text), safe='')}").get("item")
        ident = _identifier(item.get("id")) if isinstance(item, dict) else ""
        if not ident or ident in (".", ".."):
            raise ListeningNetworkError("waiting")
        privacy = item.get("privacySettings")
        if isinstance(privacy, dict) and privacy.get("streams") is False:
            raise ListeningNetworkError("private")
        return ident, _text(item.get("customId")) or _text(item.get("displayName")) or ident

    def history(self, user_id: str, *, since: float | None = None, maximum: int | None = None) -> list[dict]:
        """Escuchas de la más reciente a la más antigua, hasta ``since`` o ``maximum``."""
        rows: dict[str, dict] = {}
        params: dict = {"limit": _PAGE_SIZE}
        for _ in range(_MAX_PAGES):
            items = self._get(f"/users/{quote(user_id, safe='')}/streams", params).get("items")
            if not isinstance(items, list):
                raise ListeningNetworkError("partial")
            page = [row for item in items if (row := _stream(item)) is not None]
            if items and not page:
                raise ListeningNetworkError("partial")
            new = [row for row in page if row["id"] not in rows]
            rows.update((row["id"], row) for row in new)
            oldest = min((row["ended"].timestamp() for row in page), default=0)
            if not new or (maximum and len(rows) >= maximum) or (since is not None and oldest < since):
                found = sorted(rows.values(), key=lambda row: row["ended"], reverse=True)
                return [row for row in found if since is None or row["ended"].timestamp() >= since][:maximum]
            # endTime solo tiene precisión de minuto: la página siguiente repite ese minuto.
            params = {"limit": _PAGE_SIZE, "before": int(oldest + 60) * 1000}
        raise ListeningNetworkError("partial")

    def tracks(self, ids: list[int]) -> dict[int, dict]:
        found: dict[int, dict] = {}
        for start in range(0, len(ids), _TRACK_BATCH):
            batch = ids[start:start + _TRACK_BATCH]
            items = self._get("/tracks/list", {"ids": ",".join(map(str, batch))}).get("items")
            if not isinstance(items, list):
                raise ListeningNetworkError("partial")
            for item in items:
                if isinstance(item, dict) and type(item.get("id")) is int and (track := _track(item)):
                    found[item["id"]] = track
        return found


def import_statsfm(store: ListeningStore, client: StatsFMClient, user_id: str, account_ref: str) -> tuple[int, int]:
    """Importa en una transacción y devuelve ``(nuevas, omitidas)``; un fallo no avanza el cursor."""
    source = store.get_source("statsfm", account_ref)
    if source is None or not source.enabled:
        raise ImportRevokedError("Fuente de escucha desconectada")
    cursor = int(source.cursor) if source.cursor and source.cursor.isdecimal() else None
    streams = client.history(user_id, since=None if cursor is None else cursor - _OVERLAP_S,
                             maximum=_FIRST_IMPORT if cursor is None else None)
    tracks = client.tracks(list(dict.fromkeys(row["track_id"] for row in streams)))
    events = [event for row in streams
              if (event := parse_statsfm(row, tracks.get(row["track_id"]), account_ref)) is not None]
    newest = max([int(row["ended"].timestamp()) for row in streams] + ([cursor] if cursor else []), default=None)
    result = store.import_events(
        "statsfm", account_ref, events, cursor=None if newest is None else str(newest),
        expected_generation=source.generation, expected_cursor=source.cursor,
    )
    return result.added, len(streams) - len(events)
