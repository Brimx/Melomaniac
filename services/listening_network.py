"""Importación acotada y clientes de envío para Last.fm y ListenBrainz."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import md5
from typing import TYPE_CHECKING
from urllib.parse import quote, urlencode

if TYPE_CHECKING:
    import httpx

from core.listening import ExternalListen, ListenEvent
from services.listening_import import account_reference, parse_lastfm, parse_listenbrainz
from services.listening_store import ImportRevokedError, ImportResult, ListeningStore

_LASTFM_API = "https://ws.audioscrobbler.com/2.0/"
_LB_API = "https://api.listenbrainz.org/1"
_PAGE_SIZE = 100
_MAX_PAGES = 20
_OVERLAP_S = 300


class ListeningNetworkError(RuntimeError):
    """Error con estado seguro para la UI y los logs."""

    def __init__(self, state: str):
        super().__init__(state)
        self.state = state


@dataclass(frozen=True)
class ListenWindow:
    events: tuple[ExternalListen, ...]
    complete: bool


def _json(http: httpx.Client, method: str, url: str, **kwargs) -> dict:
    import httpx

    ambiguous = "uncertain" if method == "POST" else "waiting"
    try:
        response = http.request(method, url, timeout=15.0, follow_redirects=False, **kwargs)
    except httpx.HTTPError:
        raise ListeningNetworkError(ambiguous) from None
    if response.status_code in (401, 403):
        raise ListeningNetworkError("session")
    if response.status_code == 429:
        raise ListeningNetworkError("waiting")
    if response.status_code >= 500 or 300 <= response.status_code < 400:
        raise ListeningNetworkError(ambiguous)
    try:
        body = response.json()
    except ValueError:
        raise ListeningNetworkError(ambiguous) from None
    if not isinstance(body, dict):
        raise ListeningNetworkError(ambiguous)
    if method == "POST" and response.status_code >= 400 and "error" not in body:
        raise ListeningNetworkError("ignored")
    if response.status_code >= 400 and "error" not in body:
        raise ListeningNetworkError("waiting")
    return body


def listenbrainz_username(http: httpx.Client, token: str) -> str:
    """Valida un token pegado y devuelve su usuario. Distingue token, red y límite."""
    import httpx

    if not re.fullmatch(r"[!-~]{1,200}", token):
        raise ListeningNetworkError("session")
    try:
        response = http.get(f"{_LB_API}/validate-token", headers={"Authorization": f"Token {token}"},
                            timeout=15.0, follow_redirects=False)
    except httpx.HTTPError:
        raise ListeningNetworkError("offline") from None
    if response.status_code == 429:
        raise ListeningNetworkError("limited")
    if response.status_code in (400, 401, 403):
        raise ListeningNetworkError("session")
    try:
        body = response.json() if response.status_code == 200 else None
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise ListeningNetworkError("waiting")
    name = body.get("user_name")
    if body.get("valid") is not True or not isinstance(name, str) or not name.strip():
        raise ListeningNetworkError("session")
    return name.strip()


def _integer(value: object, default: int = -1) -> int:
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 18:
        return int(value)
    return default


def _seconds(event: ExternalListen | ListenEvent) -> int:
    value = event.started_at_utc if isinstance(event, ListenEvent) else event.happened_at_utc
    return int(value.timestamp())


class LastFMClient:
    source_id = "lastfm"
    min_duration_ms = 30_001

    def __init__(
        self, http: httpx.Client, username: str, api_key: str, *,
        api_secret: str = "", session_key: str = "",
    ):
        self.http = http
        self._username = username.strip()
        self.account_ref = account_reference(self.source_id, self._username)
        self._api_key = api_key
        self._api_secret = api_secret
        self._session_key = session_key

    def _request(self, method: str, *, signed: bool = False, write: bool = False, **fields) -> dict:
        if not self._api_key or (signed and not self._api_secret):
            raise ListeningNetworkError("session")
        params = {"method": method, "api_key": self._api_key, **fields}
        if signed:
            signature = "".join(f"{key}{value}" for key, value in sorted(params.items()))
            params["api_sig"] = md5((signature + self._api_secret).encode(), usedforsecurity=False).hexdigest()
        params["format"] = "json"
        body = _json(self.http, "POST" if write else "GET", _LASTFM_API,
                     **({"data": params} if write else {"params": params}))
        if "error" in body:
            code = _integer(body["error"])
            if code in (4, 9, 10, 13, 14, 15, 26):
                raise ListeningNetworkError("session")
            if code in (11, 16, 29):
                raise ListeningNetworkError("waiting")
            if code in (2, 3, 5, 6, 7):
                raise ListeningNetworkError("ignored" if write else "waiting")
            raise ListeningNetworkError("uncertain" if write else "waiting")
        return body

    def authorize(self) -> tuple[str, str]:
        """Devuelve la URL de autorización y el token efímero para el intercambio."""
        token = self._request("auth.getToken", signed=True).get("token")
        if not isinstance(token, str) or not token:
            raise ListeningNetworkError("session")
        url = "https://www.last.fm/api/auth/?" + urlencode({"api_key": self._api_key, "token": token})
        return url, token

    def exchange(self, token: str) -> str:
        """Intercambia el token después de la confirmación en el navegador."""
        session = self._request("auth.getSession", signed=True, token=token).get("session")
        if not isinstance(session, dict) or not self._is_owner(session.get("name")):
            raise ListeningNetworkError("session")
        key = session.get("key")
        if not isinstance(key, str) or not key:
            raise ListeningNetworkError("session")
        self._session_key = key
        return key

    def _is_owner(self, username: object) -> bool:
        return isinstance(username, str) and username.strip().casefold() == self._username.casefold()

    def verify(self) -> None:
        if not self._session_key:
            raise ListeningNetworkError("session")
        user = self._request("user.getInfo", signed=True, sk=self._session_key).get("user")
        if not isinstance(user, dict) or not self._is_owner(user.get("name")):
            raise ListeningNetworkError("session")

    def window(self, since: int, through: int) -> ListenWindow:
        rows: list[ExternalListen] = []
        signatures: set[tuple[ExternalListen, ...]] = set()
        first_bounds: tuple[int, int] | None = None
        for page in range(1, _MAX_PAGES + 1):
            response = self._request(
                "user.getRecentTracks", user=self._username, limit=_PAGE_SIZE,
                page=page, **{"from": max(0, since - 1), "to": through + 1},
            ).get("recenttracks")
            if not isinstance(response, dict):
                break
            attrs = response.get("@attr")
            tracks = response.get("track")
            if not isinstance(attrs, dict) or not self._is_owner(attrs.get("user")) or not isinstance(tracks, list):
                break
            pages = _integer(attrs.get("totalPages"))
            if _integer(attrs.get("page")) != page or pages < 0:
                break
            bounds = pages, _integer(attrs.get("total"))
            if first_bounds is None:
                first_bounds = bounds
            elif bounds != first_bounds:
                break
            parsed = tuple(event for raw in tracks if not _now_playing(raw)
                           and (event := parse_lastfm(raw, self.account_ref)) is not None)
            invalid = sum(1 for raw in tracks if _now_playing(raw)) + len(parsed) != len(tracks)
            if invalid or (not parsed and page < pages) or (parsed and parsed in signatures):
                break
            signatures.add(parsed)
            rows.extend(e for e in parsed if since <= _seconds(e) <= through)
            if page >= pages:
                if not parsed and (page > 1 or bounds[1] > 0):
                    break
                return ListenWindow(tuple(rows), True)
        return ListenWindow(tuple(rows), False)

    def submit(self, event: ListenEvent) -> str:
        params = {"sk": self._session_key, "track": event.title, "artist": event.artist,
                  "timestamp": str(_seconds(event)), "duration": str(event.duration_ms // 1_000)}
        if event.album:
            params["album"] = event.album
        body = self._request("track.scrobble", signed=True, write=True, **params)
        scrobbles = body.get("scrobbles")
        item = scrobbles.get("scrobble") if isinstance(scrobbles, dict) else None
        if isinstance(item, list) and len(item) == 1:
            item = item[0]
        message = item.get("ignoredMessage") if isinstance(item, dict) else None
        code = _integer(message.get("code")) if isinstance(message, dict) else -1
        if code < 0:
            return "uncertain"
        return "accepted" if code == 0 else "ignored"


def _now_playing(row: object) -> bool:
    attrs = row.get("@attr") if isinstance(row, dict) else None
    return isinstance(attrs, dict) and str(attrs.get("nowplaying")).lower() == "true"


class ListenBrainzClient:
    source_id = "listenbrainz"
    min_duration_ms = 1

    def __init__(self, http: httpx.Client, username: str, *, token: str = ""):
        self.http = http
        self._username = username.strip()
        self.account_ref = account_reference(self.source_id, self._username)
        self._token = token

    def _headers(self) -> dict[str, str]:
        agent = self.http.headers.get("User-Agent", "")
        headers = {"User-Agent": "Melomaniac"} if not agent or agent.startswith("python-httpx/") else {}
        if self._token:
            headers["Authorization"] = f"Token {self._token}"
        return headers

    def _is_owner(self, username: object) -> bool:
        return isinstance(username, str) and username.strip().casefold() == self._username.casefold()

    def verify(self) -> None:
        if not self._token:
            raise ListeningNetworkError("session")
        body = _json(self.http, "GET", f"{_LB_API}/validate-token", headers=self._headers())
        if body.get("valid") is not True or not self._is_owner(body.get("user_name")):
            raise ListeningNetworkError("session")

    def window(self, since: int, through: int) -> ListenWindow:
        rows: list[ExternalListen] = []
        upper = through + 1
        user = quote(self._username, safe="")
        for _ in range(_MAX_PAGES):
            response = _json(
                self.http, "GET", f"{_LB_API}/user/{user}/listens",
                params={"count": _PAGE_SIZE, "max_ts": upper}, headers=self._headers(),
            ).get("payload")
            if not isinstance(response, dict) or not self._is_owner(response.get("user_id")):
                break
            listens = response.get("listens")
            if not isinstance(listens, list) or _integer(response.get("count"), len(listens)) != len(listens):
                break
            if not listens:
                return ListenWindow(tuple(rows), True)
            parsed = [parse_listenbrainz(raw, self.account_ref) for raw in listens]
            if any(event is None for event in parsed):
                break
            times = [_seconds(event) for event in parsed]
            if times[0] >= upper or any(a < b for a, b in zip(times, times[1:])):
                break
            oldest = times[-1]
            complete = oldest < since or len(listens) < _PAGE_SIZE
            # En una página llena, volver a pedir el último segundo deja que el
            # proveedor devuelva todas sus ocurrencias. Si no progresa, el corte es parcial.
            rows.extend(event for event in parsed if since <= _seconds(event) and (complete or _seconds(event) > oldest))
            if complete:
                return ListenWindow(tuple(rows), True)
            if oldest + 1 >= upper:
                break
            upper = oldest + 1
        return ListenWindow(tuple(rows), False)

    def submit(self, event: ListenEvent) -> str:
        meta = {
            "track_name": event.title, "artist_name": event.artist,
            "additional_info": {
                "media_player": "Melomaniac", "submission_client": "Melomaniac",
                "duration_ms": event.duration_ms, "duration_played_ms": event.played_ms,
            },
        }
        if event.album:
            meta["release_name"] = event.album
        data = {"listen_type": "single", "payload": [{"listened_at": _seconds(event), "track_metadata": meta}]}
        body = _json(self.http, "POST", f"{_LB_API}/submit-listens", json=data, headers=self._headers())
        return "accepted" if body.get("status") == "ok" else "uncertain"


def refresh_listens(
    store: ListeningStore, client: LastFMClient | ListenBrainzClient, *,
    initial_since: int, through: int | None = None,
) -> ImportResult:
    """Consulta una ventana autorizada y publica eventos y cursor en una transacción."""
    key = client.source_id, client.account_ref
    source = store.get_source(*key)
    if source is None or not source.enabled:
        raise ImportRevokedError("Fuente de escucha desconectada")
    until = int(datetime.now(timezone.utc).timestamp()) - 1 if through is None else through
    previous = _integer(source.cursor) if source.cursor else None
    since = max(initial_since, previous - _OVERLAP_S) if previous is not None else initial_since
    if since < 0 or since > until or (previous is not None and until < previous):
        raise ValueError("Ventana de sincronización inválida")
    window = client.window(since, until)
    if not window.complete:
        raise ListeningNetworkError("partial")
    return store.import_events(*key, window.events, cursor=str(until), expected_generation=source.generation,
                               expected_cursor=source.cursor)
