"""services/platforms/apple.py — Cliente de Apple Music para MusicApiService."""

from __future__ import annotations

import asyncio
import random
import re
import threading
import time
from collections import deque
from typing import Callable, Optional
from concurrent.futures import ThreadPoolExecutor

import httpx
from engine.classical import classical_match
from engine.match import _fuzzy_scores_triple, _ideal_pass_hunter
from core.i18n import t
from core.models import PlaylistMeta, SearchResult, Track
from core.platform import is_android
from services.authentication import MissingCredentialsMessage, RejectedCredentialsMessage, missing_session_error
from services import browser_session
from engine.normalizer import (
    _normalize_title,
    build_search_query,
    clean_metadata,
    normalize_isrc,
)
from core.library_models import PlaylistSummary
from core.config import (
    APPLE_API_BASE,
    APPLE_ISRC_BATCH,
    APPLE_PAGE_SIZE,
    APPLE_PAGE_WORKERS,
    APPLE_REQUEST_BURST,
    APPLE_REQUEST_PAUSE,
    APPLE_TRANSFER_BATCH,
)
from services.platforms._common import (
    GLOBAL_API_SEMAPHORE,
    _as_text,
    catalog_album_item,
    catalog_artist_item,
    catalog_song_item,
)
from services.circuit_breaker import RateLimitError


def _is_apple_favorite_playlist(item: dict) -> bool:
    attrs = item.get("attributes") or {}
    name, pid = attrs.get("name"), item.get("id")
    return (
        item.get("type") == "library-playlists"
        and attrs.get("canEdit") is False
        and isinstance(name, str)
        and name.strip().casefold() in {"favoritos", "canciones favoritas", "favorite songs", "favourite songs"}
        and isinstance(pid, str)
        and re.fullmatch(r"p\.[\w-]+", pid) is not None
    )


class AppleAuthError(RuntimeError):
    """Error no reintentable de la sesión web de Apple Music."""

    def __init__(self, status_code: int, message: str = ""):
        self.status_code = status_code
        super().__init__(message or f"Apple Music HTTP {status_code}")


class AppleRequestLimiter:
    """Limitador compartido entre búsquedas, lectura y escritura Apple.

    El contador se aplica a peticiones salientes, no a canciones encontradas.
    Es síncrono porque las peticiones HTTP se ejecutan en threads; así
    también protege llamadas que no pasan por un hunter async.
    """

    def __init__(self, burst: int = APPLE_REQUEST_BURST, pause: int = APPLE_REQUEST_PAUSE):
        self.burst = burst
        self.pause = pause
        self._sent: deque[float] = deque()
        self._next_allowed = 0.0
        self._lock = threading.Lock()

    def wait_turn(self) -> None:
        while True:
            with self._lock:
                now = time.monotonic()
                # Lo enviado hace más de ``pause`` ya no forma parte de la ráfaga.
                while self._sent and now - self._sent[0] >= self.pause:
                    self._sent.popleft()
                delay = max(0.0, self._next_allowed - now)
                if len(self._sent) >= self.burst:
                    delay = max(delay, float(self.pause))
                    self._sent.clear()
                if delay <= 0.0:
                    self._sent.append(now)
                    return
            # Dormir fuera del lock para no bloquear ``penalize()`` ni otros hilos.
            time.sleep(delay)

    def penalize(self, seconds: int) -> None:
        with self._lock:
            self._next_allowed = max(self._next_allowed, time.monotonic() + max(1, seconds))


class AppleClient:
    """Cliente de Apple Music encapsulado tras ``MusicApiService``."""

    def __init__(self, http_session: Optional[httpx.Client] = None) -> None:
        self._http_session = http_session
        self._am_headers: dict = {}
        self.library_session = object()
        self._am_public_headers: dict = {}
        self._am_storefront: str = "us"
        self._am_rate_limiter = AppleRequestLimiter()
        self.auth_error: str = ""
        self.session_source: str = ""
        self.preferred_source: Optional[str] = None
        self._owned_playlists: tuple[object, set[str]] = (None, set())

    def owns_library_playlist(self, playlist_id: str) -> bool:
        """Comprueba con Apple que la lista pertenece a la biblioteca de esta sesión.

        El ``media-user-token`` rota al renovar la sesión y Apple no expone un ID de
        cuenta. Los IDs ``p.`` solo existen en la biblioteca de su dueño, y ``canEdit``
        sin colaboración descarta listas ajenas añadidas a ella.
        """
        headers, session = self._am_headers, self.library_session
        if not headers or not playlist_id.startswith("p."):
            return False
        if self._owned_playlists[0] is not session:
            self._owned_playlists = (session, set())
        owned = self._owned_playlists[1]
        if playlist_id not in owned:
            try:
                response = self._am_request(
                    "get", f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}",
                    headers=headers, timeout=10,
                )
            except AppleAuthError:
                return False
            if response.status_code == 404:
                return False
            response.raise_for_status()
            item = (response.json().get("data") or [{}])[0]
            attrs = item.get("attributes") or {}
            if (item.get("id") != playlist_id or attrs.get("canEdit") is not True
                    or attrs.get("hasCollaboration") is not False):
                return False
            owned.add(playlist_id)
        return self.library_session is session

    def cleanup(self) -> None:
        """Limpia credenciales HTTP en memoria de Apple Music."""
        self._am_headers = {}
        self.library_session = object()
        self._am_public_headers = {}
        if self._http_session is not None:
            for hdr in ("Authorization", "media-user-token", "x-apple-music-user-token"):
                self._http_session.headers.pop(hdr, None)

    def ensure_ready(self) -> None:
        """Inicialización perezosa homogénea (Apple inicializa bajo demanda)."""

    def _am_request(self, method: str, url: str, **kwargs):
        """Ejecuta una petición Apple respetando el limitador preventivo."""
        if "headers" not in kwargs and not self._am_headers and self._am_public_headers:
            kwargs["headers"] = self._am_public_headers
        request = getattr(self._http_session, method.lower())
        self._am_rate_limiter.wait_turn()
        response = request(url, **kwargs)
        self._am_check_status(response)
        return response

    @staticmethod
    def _retry_after_seconds(response) -> int:
        try:
            return max(1, int(response.headers.get("Retry-After", APPLE_REQUEST_PAUSE)))
        except (TypeError, ValueError, AttributeError):
            return APPLE_REQUEST_PAUSE

    async def init_apple(self, creds: Optional[dict] = None) -> bool:
        return await asyncio.to_thread(self._sync_init_apple, creds)

    def _sync_init_apple(self, creds: Optional[dict] = None) -> bool:
        candidates = (
            [("manual", creds)]
            if creds is not None
            else list(browser_session.apple_candidates(self.preferred_source))
        )
        if not candidates:
            eff = browser_session.effective_preferred_source(self.preferred_source, "Apple Music")
            diag = browser_session.browser_diagnostic_note(eff)
            self.auth_error = missing_session_error(eff, "config/.env", diag)
            self.session_source = ""
            return False

        last_err = ""
        for source, cand in candidates:
            raw = str(cand.get("bearer", "") or "").strip()
            utok = str(cand.get("user_token", "") or "").strip()
            if not raw or not utok:
                if cand.get("bearer_unavailable") and utok:
                    last_err = "No se pudo obtener el bearer público de music.apple.com (revisa tu conexión)."
                else:
                    last_err = MissingCredentialsMessage(t("services.auth.apple_tokens_missing"))
                continue
            bearer = raw if raw.startswith("Bearer ") else f"Bearer {raw}"
            am_headers = {
                "Authorization":            bearer,
                "media-user-token":         utok,
                "x-apple-music-user-token": utok,
                "Origin":  "https://music.apple.com",
                "Referer": "https://music.apple.com/",
                "Accept":  "application/json",
            }
            try:
                resp = self._am_request(
                    "get",
                    f"{APPLE_API_BASE}/me/storefront",
                    headers=am_headers, timeout=10,
                )
                if resp.status_code == 200:
                    self._am_headers    = am_headers
                    self.library_session = object()
                    self._http_session.headers.update(am_headers)
                    self._am_storefront = resp.json().get("data", [{}])[0].get("id", "us")
                    self.auth_error = ""
                    self.session_source = source
                    return True
                last_err = t("services.auth.unexpected_http", status=resp.status_code)
            except AppleAuthError as exc:
                # Solo 403 de /me/storefront rechaza la autenticación del usuario.
                # Un 401 puede indicar que el bearer de desarrollador caducó.
                last_err = RejectedCredentialsMessage(str(exc)) if exc.status_code == 403 else str(exc)
                print(f"[Apple Music] init failed ({source}): {exc}")
            except RateLimitError as exc:
                last_err = str(exc)
                print(f"[Apple Music] init failed ({source}): {exc}")
            except Exception as exc:  # pylint: disable=broad-exception-caught
                msg = str(exc)
                # httpx.ConnectError no comparte base con requests: se reconoce por
                # mensaje y por nombre de clase para conservar el arranque offline.
                if (
                    isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
                    or "Name or service not known" in msg
                    or "Failed to resolve" in msg
                    or "amp-api.music.apple.com" in msg
                ):
                    if is_android():
                        last_err = msg
                        continue
                    print("[Apple Music] init offline (storefront no resuelto) — fallback us")
                    self._am_headers    = am_headers
                    self.library_session = object()
                    self._http_session.headers.update(am_headers)
                    self._am_storefront = "us"
                    self.auth_error = ""
                    self.session_source = source
                    return True
                last_err = msg
                print(f"[Apple Music] init failed ({source}): {exc}")
        self.auth_error = last_err or t("services.auth.apple_token_expired")
        self.session_source = ""
        return False

    def _ensure_public_catalog_headers(self) -> bool:
        """Prepara headers con Bearer público (sin sesión de usuario) para catálogo."""
        if self._am_headers or self._am_public_headers:
            return True
        raw = str(browser_session.derive_apple_public_bearer() or "").strip()
        if not raw:
            return False
        bearer = raw if raw.startswith("Bearer ") else f"Bearer {raw}"
        self._am_public_headers = {
            "Authorization": bearer,
            "Origin": "https://music.apple.com",
            "Referer": "https://music.apple.com/",
            "Accept": "application/json",
        }
        return True

    def _sync_fetch_apple(
        self, pid: str, cb, *, storefront: str | None = None
    ) -> tuple[PlaylistMeta, list[Track]]:
        base     = APPLE_API_BASE
        is_lib   = pid.startswith("p.")
        if not self._am_headers:
            if is_lib:
                if not self._sync_init_apple():
                    raise AppleAuthError(
                        401,
                        "Las playlists de tu biblioteca de Apple Music requieren sesión activa.",
                    )
            elif not self._ensure_public_catalog_headers():
                raise AppleAuthError(
                    401,
                    "No se pudo obtener el token público de Apple Music para leer la playlist.",
                )
        info_url = (
            f"{base}/me/library/playlists/{pid}" if is_lib
            else f"{base}/catalog/{storefront or self._am_storefront}/playlists/{pid}"
        )
        name = "Apple Music Playlist"
        description = ""
        total = 0
        known_total: int | None = None
        can_edit: bool | None = False if not is_lib else None
        first_page: list[dict] = []
        has_next_page = False
        try:
            # include=tracks entrega relationships.tracks.meta.total, el único
            # total fiable de Apple (ver _apple_playlist_total), y la primera
            # página ya resuelta (idéntica a ?offset=0, verificado).
            r = self._am_request("get", info_url, params={"include": "tracks"}, timeout=10)
            self._am_check_status(r)
            if r.is_success:
                item = (r.json().get("data") or [{}])[0]
                attrs = item.get("attributes") or {}
                if is_lib and isinstance(attrs.get("canEdit"), bool):
                    can_edit = attrs["canEdit"]
                name = attrs.get("name", name)
                description = _as_text(attrs.get("description"))
                total = self._apple_track_count(item, infer_from_page=False)
                rel = item.get("relationships") or {}
                tracks_rel = rel.get("tracks") or {}
                first_page = tracks_rel.get("data") or []
                has_next_page = bool(tracks_rel.get("next"))
                declared = (tracks_rel.get("meta") or {}).get("total", attrs.get("trackCount"))
                if isinstance(declared, int) and declared >= 0:
                    known_total = declared
                elif total:
                    known_total = total
                elif tracks_rel.get("data") == [] and not has_next_page:
                    known_total = 0
        except RateLimitError:
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        tracks_url = f"{info_url}/tracks"
        try:
            if known_total == 0 and not first_page and not has_next_page:
                tracks = []
                if cb:
                    cb(0, 0, name)
            elif total and total == len(first_page) and not has_next_page:
                tracks = [self._apple_track_from_item(item) for item in first_page]
                if cb:
                    cb(total, total, name)
            elif total > APPLE_PAGE_SIZE and len(first_page) < total:
                tracks = self._apple_collect_parallel(tracks_url, total, first_page, name, cb)
            elif not total and len(first_page) >= APPLE_PAGE_SIZE:
                # Catálogo: include=tracks no expone meta.total y el primer
                # bloque viene lleno. Se piden olas por offset hasta que una
                # página llegue incompleta; así también se paraleliza.
                tracks = self._apple_collect_waves(tracks_url, first_page, name, cb)
            else:
                tracks = self._apple_collect_sequential(tracks_url, name, cb)
        except (RateLimitError, AppleAuthError):
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            # Cualquier rareza del paginado por offset vuelve al camino
            # secuencial por `next`, que es el comportamiento histórico.
            tracks = self._apple_collect_sequential(tracks_url, name, cb)
        return PlaylistMeta(name=name, description=description,
                            source_total=known_total,
                            read_complete=known_total is not None and len(tracks) == known_total,
                            can_edit=can_edit), tracks

    @staticmethod
    def _apple_track_from_item(item: dict) -> Track:
        attrs = item.get("attributes")
        if not isinstance(attrs, dict):
            attrs = {}
        ms = attrs.get("durationInMillis") or 0
        artwork = attrs.get("artwork")
        arturl = (artwork.get("url") or "") if isinstance(artwork, dict) else ""
        if arturl:
            arturl = arturl.replace("{w}", "400").replace("{h}", "400")
        # releaseDate puede venir como "2023-05-12" o ISO; se guarda como string para criterio release_date
        rel = (attrs.get("releaseDate") or attrs.get("release_date") or "").strip() if isinstance(attrs.get("releaseDate") or attrs.get("release_date"), str) else str(attrs.get("releaseDate") or attrs.get("release_date") or "").strip()
        # género independiente por canción/álbum/artista §2 — Apple más completo
        genre = ""
        try:
            gnames = attrs.get("genreNames") or []
            if isinstance(gnames, list) and gnames:
                genre = str(gnames[0]).strip()
            if not genre:
                genre = str(attrs.get("genre") or "").strip()
        except Exception:
            genre = ""
        return Track(
            id=item["id"], name=attrs.get("name", "Unknown"),
            artist=attrs.get("artistName", "Unknown"),
            album=attrs.get("albumName", "Unknown"),
            duration=f"{int(ms/60000)}:{int((ms/1000)%60):02d}" if ms else "0:00",
            img_url=arturl, platform="Apple Music",
            duration_ms=int(ms) if ms else 0,
            is_explicit=bool(attrs.get("contentRating") == "explicit"),
            isrc=normalize_isrc(attrs.get("isrc")),
            release_date=rel,
            source_url=attrs.get("url") or f"https://music.apple.com/song/{item['id']}",
            genre=genre,
        )

    def _apple_track_page(self, url: str, offset: int) -> list[dict]:
        r = self._am_request(
            "get", url,
            params={"limit": APPLE_PAGE_SIZE, "offset": offset},
            timeout=15,
        )
        self._am_check_status(r)
        if r.status_code == 404 and offset > 0:
            # Apple responde 404 —no página vacía— al pasarse del final.
            # Solo se tolera en páginas posteriores: un 404 en la primera
            # significa playlist inexistente y debe propagarse.
            return []
        r.raise_for_status()
        return r.json().get("data") or []

    def _apple_collect_parallel(
        self, url: str, total: int, first_page: list[dict], name: str, cb
    ) -> list[Track]:
        """Pide las páginas por offset en paralelo respetando el limitador Apple.

        Apple acepta `offset` tanto en biblioteca como en catálogo (verificado)
        y devuelve las páginas en orden independiente del orden de llegada;
        `ThreadPoolExecutor.map` conserva el índice, así que el orden de la
        playlist se mantiene intacto. `first_page` son las pistas que ya trajo
        `include=tracks` (idénticas a offset=0), así no se piden dos veces.
        """
        tracks = [self._apple_track_from_item(i) for i in (first_page or [])]
        if cb and tracks:
            cb(len(tracks), total, name)
        offsets = range(len(tracks), total, APPLE_PAGE_SIZE)
        with ThreadPoolExecutor(max_workers=APPLE_PAGE_WORKERS) as pool:
            for page in pool.map(lambda off: self._apple_track_page(url, off), offsets):
                tracks.extend(self._apple_track_from_item(i) for i in page)
                if cb:
                    cb(len(tracks), total, name)
        return tracks

    def _apple_collect_waves(
        self, url: str, first_page: list[dict], name: str, cb
    ) -> list[Track]:
        """Pagina por offset sin conocer el total (playlists de catálogo).

        Se piden ``APPLE_PAGE_WORKERS`` páginas por ola y se conserva el
        orden de ``pool.map``. La primera página incompleta (o vacía por el
        404 de fin de lista) cierra la paginación.
        """
        tracks = [self._apple_track_from_item(i) for i in (first_page or [])]
        if cb and tracks:
            cb(len(tracks), 0, name)
        offset = len(tracks)
        wave = max(1, APPLE_PAGE_WORKERS)
        while True:
            offsets = [offset + i * APPLE_PAGE_SIZE for i in range(wave)]
            with ThreadPoolExecutor(max_workers=wave) as pool:
                pages = list(pool.map(lambda off: self._apple_track_page(url, off), offsets))
            stop = False
            for page in pages:
                if not page:
                    stop = True
                    break
                tracks.extend(self._apple_track_from_item(i) for i in page)
                if len(page) < APPLE_PAGE_SIZE:
                    stop = True
                    break
            if cb:
                cb(len(tracks), 0, name)
            if stop:
                break
            offset += wave * APPLE_PAGE_SIZE
        return tracks

    def _apple_collect_sequential(self, url: str, name: str, cb) -> list[Track]:
        tracks: list[Track] = []
        while url:
            full = url if url.startswith("http") else f"https://amp-api.music.apple.com{url}"
            r    = self._am_request("get", full, timeout=10)
            self._am_check_status(r)
            r.raise_for_status()
            data = r.json()
            tracks.extend(self._apple_track_from_item(i) for i in data.get("data", []))
            url = data.get("next")
            if cb:
                cb(len(tracks), 0, name)
        return tracks

    @staticmethod
    def _apple_cover_normalized(url: str, size: int = 400) -> str:
        if not url:
            return ""
        return url.replace("{w}", str(size)).replace("{h}", str(size))

    @staticmethod
    def _apple_track_count(item: dict, *, infer_from_page: bool = True) -> int:
        """Cuenta canciones: attributes.trackCount o relationships.tracks.

        La API de biblioteca no expone trackCount en attributes; el total
        real vive en relationships.tracks.meta.total (con include=tracks)
        o se deriva de len(relationships.tracks.data).
        """
        attrs = item.get("attributes") or {}
        try:
            direct = int(attrs.get("trackCount") or attrs.get("track_count") or 0)
            if direct:
                return direct
        except Exception:
            pass
        rels = item.get("relationships") or {}
        tracks_rel = rels.get("tracks") or {}
        try:
            meta_total = int((tracks_rel.get("meta") or {}).get("total") or 0)
            if meta_total:
                return meta_total
        except Exception:
            pass
        data = tracks_rel.get("data")
        if infer_from_page and isinstance(data, list):
            return len(data)
        return 0

    def _apple_playlist_total(self, pid: str) -> int:
        """Total via single-fetch ?include=tracks (meta.total).

        El listado no admite include=tracks (400 salvo recurso único);
        el endpoint .../tracks?limit=1 tampoco devuelve meta.total.
        El único total fiable es relationships.tracks.meta.total del
        fetch individual.
        """
        try:
            r = self._am_request(
                "get",
                f"{APPLE_API_BASE}/me/library/playlists/{pid}",
                params={"include": "tracks"}, timeout=10,
            )
            self._am_check_status(r)
            data = r.json().get("data") or []
            if not data:
                return 0
            return self._apple_track_count(data[0])
        except (RateLimitError, AppleAuthError):
            raise
        except Exception:
            return 0

    def _sync_list_apple(self) -> list[PlaylistSummary]:
        url = f"{APPLE_API_BASE}/me/library/playlists"
        # Sin ``extend`` el listado omite el total y cuesta una petición por playlist.
        params = {"limit": 100, "extend": "trackCount"}
        out: list[PlaylistSummary] = []
        favorites: dict[str, PlaylistSummary] = {}
        next_url: Optional[str] = url
        while next_url:
            full = next_url if next_url.startswith("http") else f"https://amp-api.music.apple.com{next_url}"
            # ``next`` solo conserva ``offset``: ``limit`` y ``extend`` van en cada página.
            r = self._am_request("get", str(httpx.URL(full).copy_merge_params(params)), timeout=10)
            self._am_check_status(r)
            r.raise_for_status()
            data = r.json()
            for item in data.get("data", []):
                attrs = item.get("attributes") or {}
                pid = str(item.get("id") or "").strip()
                if not pid:
                    continue
                name = str(attrs.get("name") or "Playlist").strip()
                desc = _as_text(attrs.get("description"))
                count = self._apple_track_count(item)
                if not count:
                    # listado sin relationships: single-fetch ?include=tracks
                    count = self._apple_playlist_total(pid)
                art = attrs.get("artwork") or {}
                art_url = self._apple_cover_normalized(str(art.get("url") or ""), 400)
                # fallback: si no hay artwork en listado, dejar vacío (detail puede enriquecer con 4 covers)
                cover_urls = [art_url] if art_url else []
                # external url
                ext = str(attrs.get("url") or f"https://music.apple.com/library/playlist/{pid}")
                summary = PlaylistSummary(
                    platform="Apple Music",
                    id=pid,
                    profile_kind="collaborative" if attrs.get("hasCollaboration") is True else "",
                    is_owned=(attrs["canEdit"] and not attrs["hasCollaboration"]
                              if isinstance(attrs.get("canEdit"), bool)
                              and isinstance(attrs.get("hasCollaboration"), bool) else None),
                    name=name,
                    description=desc,
                    track_count=count,
                    cover_urls=cover_urls,
                    external_url=ext,
                    modified_at=str(attrs.get("lastModifiedDate") or ""),
                )
                out.append(summary)
                if _is_apple_favorite_playlist(item):
                    favorites[pid] = summary
            next_url = data.get("next")
        if len(favorites) == 1:
            next(iter(favorites.values())).profile_kind = "favorites"
        return out

    def _apple_favorite_pages(self, path: str, headers: dict, **params):
        base = httpx.URL(APPLE_API_BASE)
        endpoint = base.copy_with(path=path)
        page = endpoint.copy_merge_params({"limit": APPLE_PAGE_SIZE, **params})
        visited = set()
        while page is not None:
            if (page.scheme, page.netloc, page.path) != (base.scheme, base.netloc, path) or page in visited:
                raise ValueError("Paginación de favoritos de Apple Music inválida")
            visited.add(page)
            response = self._am_request("get", str(page), headers=headers,
                                        follow_redirects=False, timeout=10)
            response.raise_for_status()
            body = response.json()
            if not isinstance(body.get("data"), list):
                raise ValueError("Respuesta de favoritos de Apple Music inválida")
            yield body["data"]
            cursor = body.get("next")
            page = endpoint.join(cursor).copy_merge_params(params) if cursor else None

    def _apple_favorite_playlist(self, headers: dict) -> str:
        path = httpx.URL(APPLE_API_BASE).path + "/me/library/playlists"
        matches = set()
        for page in self._apple_favorite_pages(path, headers):
            for item in page:
                if not isinstance(item, dict):
                    continue
                if _is_apple_favorite_playlist(item):
                    matches.add(item["id"])
        return next(iter(matches)) if len(matches) == 1 else ""

    def _apple_favorite_tracks(self, playlist: str, headers: dict) -> tuple[list[Track], int]:
        path = httpx.URL(APPLE_API_BASE).path + f"/me/library/playlists/{playlist}/tracks"
        tracks, skipped = [], 0
        for page in self._apple_favorite_pages(path, headers, include="catalog"):
            for item in page:
                if not isinstance(item, dict) or item.get("type") not in {"songs", "library-songs"}:
                    skipped += 1
                    continue
                attrs = item.get("attributes") or {}
                catalog = ((item.get("relationships") or {}).get("catalog") or {}).get("data") or []
                if catalog and catalog[0].get("type") == "songs":
                    song = catalog[0]
                    attrs = {**attrs, **(song.get("attributes") or {})}
                    item = song
                if not all(isinstance(value, str) and value.strip() for value in (
                    item.get("id"), attrs.get("name"), attrs.get("artistName"),
                )):
                    skipped += 1
                    continue
                tracks.append(self._apple_track_from_item({**item, "attributes": attrs}))
        return tracks, skipped

    @staticmethod
    def _am_check_status(r) -> None:
        """
        Centraliza la detección de rate limiting / bloqueo de Apple Music.

        HTTP 429 (Too Many Requests) y 423 (Locked) se traducen a
        RateLimitError para que el circuit breaker los gestione. Un 423
        conlleva un cooldown mínimo de 120s por ser típicamente un
        bloqueo temporal del token de sesión web.
        """
        if r.status_code in (401, 403):
            raise AppleAuthError(r.status_code, "Sesión web de Apple Music rechazada")
        if r.status_code in (429, 423):
            try:
                retry = int(r.headers.get("Retry-After", APPLE_REQUEST_PAUSE))
            except (TypeError, ValueError, AttributeError):
                retry = APPLE_REQUEST_PAUSE
            if r.status_code == 423:
                retry = max(retry, 120)
            raise RateLimitError("Apple Music", retry)

    def _am_search_items(
        self,
        term: str,
        limit: int = 5,
        *,
        types: str = "songs",
        max_limit: int = 10,
    ) -> list[dict]:
        """Una llamada de catálogo; devuelve los items crudos del tipo pedido."""
        capped = max(1, min(int(limit), max_limit))
        r = self._am_request(
            "get",
            f"{APPLE_API_BASE}/catalog/{self._am_storefront}/search",
            params={"term": term, "types": types, "limit": capped},
            timeout=10,
        )
        self._am_check_status(r)
        r.raise_for_status()
        return r.json().get("results", {}).get(types, {}).get("data", []) or []

    def _am_search_candidates_sync(self, term: str, limit: int = 5) -> list[Track]:
        out: list[Track] = []
        for item in self._am_search_items(term, limit=limit):
            try:
                out.append(self._apple_track_from_item(item))
            except Exception:  # pylint: disable=broad-exception-caught
                continue
        return out

    def _am_album_item_from_raw(self, item: dict, *, fallback_artist: str = "") -> Optional[dict]:
        album_id = str(item.get("id") or "").strip()
        if not album_id:
            return None
        attrs = item.get("attributes") or {}
        artist = str(attrs.get("artistName") or fallback_artist or "Unknown").strip()
        rel = str(attrs.get("releaseDate") or "").strip()
        year = rel[:4] if len(rel) >= 4 and rel[:4].isdigit() else rel
        art_url = self._apple_cover_normalized(str((attrs.get("artwork") or {}).get("url") or ""), 400)
        ext_url = str(attrs.get("url") or f"https://music.apple.com/{self._am_storefront}/album/{album_id}")
        item_type = "Single" if attrs.get("isSingle") else ""
        return catalog_album_item(
            album_id=album_id,
            name=str(attrs.get("name") or "Unknown"),
            artist=artist,
            img_url=art_url,
            external_url=ext_url,
            platform="Apple Music",
            year=year,
            item_type=item_type,
        )

    def _am_artist_item_from_raw(self, item: dict) -> Optional[dict]:
        artist_id = str(item.get("id") or "").strip()
        if not artist_id:
            return None
        attrs = item.get("attributes") or {}
        genres = attrs.get("genreNames") or []
        subtitle = str(genres[0]).strip() if isinstance(genres, list) and genres else ""
        art_url = self._apple_cover_normalized(str((attrs.get("artwork") or {}).get("url") or ""), 400)
        ext_url = str(attrs.get("url") or f"https://music.apple.com/{self._am_storefront}/artist/{artist_id}")
        return catalog_artist_item(
            artist_id=artist_id,
            name=str(attrs.get("name") or "Unknown"),
            img_url=art_url,
            external_url=ext_url,
            platform="Apple Music",
            subtitle=subtitle,
        )

    def _am_search_catalog_sync(self, query: str, kind: str, limit: int = 20) -> list[dict]:
        # Apple Music catalog search acepta hasta 25 resultados por llamada, siempre secuencial.
        raw_items = self._am_search_items(query, limit=limit, types=kind, max_limit=25)
        out: list[dict] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            if kind == "songs":
                try:
                    track = self._apple_track_from_item(item)
                except Exception:  # pylint: disable=broad-exception-caught
                    continue
                out.append(catalog_song_item(track))
            elif kind == "albums":
                entry = self._am_album_item_from_raw(item)
                if entry is not None:
                    out.append(entry)
            elif kind == "artists":
                entry = self._am_artist_item_from_raw(item)
                if entry is not None:
                    out.append(entry)
        return out

    def _am_fetch_album_sync(self, album_id: str) -> tuple[PlaylistMeta, list[Track]]:
        url = f"{APPLE_API_BASE}/catalog/{self._am_storefront}/albums/{album_id}"
        r = self._am_request("get", url, params={"include": "tracks"}, timeout=10)
        self._am_check_status(r)
        r.raise_for_status()
        data_list = r.json().get("data") or []
        if not data_list:
            return PlaylistMeta(name="Apple Music Album", description=""), []
        item = data_list[0]
        attrs = item.get("attributes") or {}
        name = str(attrs.get("name") or "Apple Music Album")
        editorial = attrs.get("editorialNotes") or {}
        description = _as_text(editorial.get("standard") or editorial.get("short") or attrs.get("description"))
        album_cover = self._apple_cover_normalized(str((attrs.get("artwork") or {}).get("url") or ""), 400)
        album_artist = str(attrs.get("artistName") or "").strip()
        album_rel = str(attrs.get("releaseDate") or "").strip()

        tracks_rel = (item.get("relationships") or {}).get("tracks") or {}
        raw_tracks = list(tracks_rel.get("data") or [])
        next_url = tracks_rel.get("next")
        while next_url:
            full = next_url if next_url.startswith("http") else f"https://amp-api.music.apple.com{next_url}"
            page_resp = self._am_request("get", full, timeout=10)
            self._am_check_status(page_resp)
            page_resp.raise_for_status()
            page_json = page_resp.json()
            raw_tracks.extend(page_json.get("data") or [])
            next_url = page_json.get("next")

        tracks: list[Track] = []
        for idx, raw_track in enumerate(raw_tracks, 1):
            if not isinstance(raw_track, dict) or not raw_track.get("id"):
                continue
            track = self._apple_track_from_item(raw_track)
            if (not track.album or track.album == "Unknown") and name:
                track.album = name
            if not track.img_url and album_cover:
                track.img_url = album_cover
            if not track.release_date and album_rel:
                track.release_date = album_rel
            if album_artist:
                track.album_artist = album_artist
            if not track.track_number:
                track.track_number = int((raw_track.get("attributes") or {}).get("trackNumber") or idx)
            tracks.append(track)
        return PlaylistMeta(name=name, description=description), tracks

    def _am_fetch_artist_sync(self, artist_id: str) -> dict:
        url = f"{APPLE_API_BASE}/catalog/{self._am_storefront}/artists/{artist_id}"
        r = self._am_request(
            "get",
            url,
            params={"views": "top-songs,full-albums,singles,similar-artists"},
            timeout=10,
        )
        self._am_check_status(r)
        r.raise_for_status()
        data_list = r.json().get("data") or []
        if not data_list:
            return {
                "artist": catalog_artist_item(
                    artist_id=artist_id,
                    name="Artista",
                    img_url="",
                    external_url=f"https://music.apple.com/{self._am_storefront}/artist/{artist_id}",
                    platform="Apple Music",
                ),
                "top_tracks": [],
                "albums": [],
            }
        item = data_list[0]
        attrs = item.get("attributes") or {}
        artist_info = self._am_artist_item_from_raw(item) or catalog_artist_item(
            artist_id=artist_id,
            name=str(attrs.get("name") or "Artista"),
            img_url="",
            external_url=f"https://music.apple.com/{self._am_storefront}/artist/{artist_id}",
            platform="Apple Music",
        )
        editorial = attrs.get("editorialNotes") or {}
        artist_info["description"] = _as_text(
            editorial.get("standard") or editorial.get("short") or attrs.get("description")
        )

        views = item.get("views") or {}
        rels = item.get("relationships") or {}
        raw_songs = (
            ((views.get("top-songs") or {}).get("data"))
            or ((rels.get("songs") or {}).get("data"))
            or []
        )
        top_tracks: list[Track] = []
        for raw_song in raw_songs:
            if not isinstance(raw_song, dict) or not raw_song.get("id"):
                continue
            try:
                top_tracks.append(self._apple_track_from_item(raw_song))
            except Exception:  # pylint: disable=broad-exception-caught
                continue

        raw_albums: list[dict] = []
        for view_key in ("full-albums", "singles"):
            raw_albums.extend((views.get(view_key) or {}).get("data") or [])
        if not raw_albums:
            raw_albums.extend((rels.get("albums") or {}).get("data") or [])

        albums: list[dict] = []
        seen_ids: set[str] = set()
        for raw_alb in raw_albums:
            if not isinstance(raw_alb, dict):
                continue
            entry = self._am_album_item_from_raw(raw_alb, fallback_artist=artist_info["name"])
            if entry is not None and entry["id"] not in seen_ids:
                seen_ids.add(entry["id"])
                albums.append(entry)

        related = []
        seen_related = {artist_id}
        for raw in (views.get("similar-artists") or {}).get("data") or []:
            if not isinstance(raw, dict):
                continue
            artist = self._am_artist_item_from_raw(raw)
            if artist and artist["id"] not in seen_related:
                seen_related.add(artist["id"])
                related.append(artist)

        return {
            "related_artists": related,
            "artist": artist_info,
            "top_tracks": top_tracks,
            "albums": albums,
        }

    def _am_candidates_for_term(self, term: str) -> list[tuple[str, str, tuple[str, str, int, str]]]:
        """
        Busca canciones en el catálogo web de Apple Music vía
        amp-api.music.apple.com, usando la sesión web
        (JWS + media-user-token), sin developer token.

        A diferencia de iTunes Search API, no tiene el límite de ~20 llamadas/min
        y devuelve el ISRC, que se incluye en la meta para poder cachear
        búsquedas exactas por ISRC en el futuro. El trackId devuelto es el mismo
        song ID del catálogo que usa la API para crear playlists.
        """
        songs = self._am_search_items(term, limit=5)
        return [
            (
                f"{a.get('name', '')} - {a.get('artistName', '')}",
                str(s["id"]),
                (
                    a.get('name', ''),
                    a.get('artistName', ''),
                    int(a.get('durationInMillis') or 0),
                    a.get('isrc', ''),
                ),
            )
            for s in songs
            if (a := s.get("attributes", {})) and s.get("id")
        ]

    def _am_search_isrc_batch(self, isrcs: list[str]) -> dict[str, SearchResult]:
        """Resuelve hasta 25 ISRC con una llamada de catálogo Apple."""
        values = [normalize_isrc(value) for value in isrcs]
        values = [value for value in dict.fromkeys(values) if value]
        if not values:
            return {}
        response = self._am_request(
            "get",
            f"{APPLE_API_BASE}/catalog/{self._am_storefront}/songs",
            params={"filter[isrc]": ",".join(values), "limit": len(values)},
            timeout=10,
        )
        found: dict[str, SearchResult] = {}
        for item in response.json().get("data", []):
            attrs = item.get("attributes", {})
            isrc = normalize_isrc(attrs.get("isrc"))
            if isrc and item.get("id"):
                found[isrc] = SearchResult(
                    track_id=str(item["id"]),
                    needs_review=False,
                    isrc=isrc,
                )
        return found

    async def search_by_isrcs(self, isrcs: list[str]) -> dict[str, SearchResult]:
        """Resuelve ISRC en lotes de 25, siempre de forma secuencial."""
        normalized = [normalize_isrc(value) for value in isrcs]
        normalized = [value for value in dict.fromkeys(normalized) if value]
        resolved: dict[str, SearchResult] = {}
        for start in range(0, len(normalized), APPLE_ISRC_BATCH):
            batch = normalized[start:start + APPLE_ISRC_BATCH]
            async with GLOBAL_API_SEMAPHORE:
                resolved.update(await asyncio.to_thread(self._am_search_isrc_batch, batch))
        return resolved

    def _am_select_best(self, song_title, artist_name, candidates, local_duration_s=None):
        """Devuelve (tid, meta) del mejor candidato. Tie-break: duración más cercana."""
        if not candidates:
            return None
        try:
            from rapidfuzz import fuzz as _fuzz  # pylint: disable=import-outside-toplevel
            ct, ca = clean_metadata(song_title, artist_name)
            ref = f"{ct} {ca}".lower()
            scored = [
                (int(_fuzz.token_sort_ratio(ref, cand_str.lower())), tid, meta)
                for cand_str, tid, meta in candidates
            ]
            best_score = max(s[0] for s in scored)
            pool = [s for s in scored if s[0] >= best_score - 5]  # margen como _yt_select_best
            # En clásica el texto engaña: si alguno es la misma grabación, gana.
            pool = [s for s in scored if self._am_classical(
                song_title, artist_name, s[2], local_duration_s)] or pool
            if local_duration_s is not None and len(pool) > 1:
                local_ms = local_duration_s * 1000
                def _delta(s):
                    ms = s[2][2] if len(s[2]) >= 3 else 0
                    return abs(ms - local_ms) if ms else float("inf")
                pool = [min(pool, key=_delta)]
            _, best_id, best_meta = pool[0]
        except ImportError:
            best_id   = candidates[0][1]
            best_meta = candidates[0][2]
        if best_id is None:
            return None
        return best_id, best_meta

    @staticmethod
    def _am_classical(title, artist, meta, local_duration_s) -> bool:
        found_ms = meta[2] if len(meta) > 2 else 0
        gap = abs(local_duration_s - found_ms / 1000) if local_duration_s and found_ms else None
        return bool(classical_match(title, artist, meta[0], meta[1], gap, local_duration_s or 0.0))

    def _am_pack_result(self, tid, meta, orig_name, orig_artist, local_duration_s=None) -> SearchResult:
        from engine.match import pack_search_result

        found_t, fa = meta[0], meta[1]
        return pack_search_result(
            tid, found_t, fa, orig_name, orig_artist,
            isrc=normalize_isrc(meta[3] if len(meta) > 3 else None),
            orig_duration_s=local_duration_s,
            found_duration_s=meta[2] / 1000 if len(meta) > 2 and meta[2] else None,
        )

    def _am_pick_catalog_best(self, song_title, artist_name, candidates, local_duration_s=None) -> SearchResult:
        sel = self._am_select_best(song_title, artist_name, candidates, local_duration_s)
        if not sel:
            return SearchResult(None, False)
        return self._am_pack_result(sel[0], sel[1], song_title, artist_name, local_duration_s)

    async def _am_hunter_async(
        self, ct, ca, orig_name, orig_artist, local_duration_s=None,
        local_isrc: str | None = None,
    ) -> SearchResult:
        exact_isrc = normalize_isrc(local_isrc)
        if exact_isrc:
            exact = await self.search_by_isrcs([exact_isrc])
            if exact_isrc in exact and exact[exact_isrc].track_id:
                return exact[exact_isrc]
        terms: list[str] = []
        for term in (
            build_search_query(ct, ca),
            build_search_query(_normalize_title(orig_name), _normalize_title(orig_artist)),
            _normalize_title(orig_name),
        ):
            term = term.strip()
            if term and term not in terms:
                terms.append(term)

        best: Optional[tuple] = None
        best_comb = -1
        for i, term in enumerate(terms):
            if i > 0:
                await asyncio.sleep(random.uniform(0.8, 1.3))
            async with GLOBAL_API_SEMAPHORE:
                chunk = await asyncio.to_thread(self._am_candidates_for_term, term)
            if not chunk:
                continue
            sel = self._am_select_best(orig_name, orig_artist, chunk, local_duration_s)
            if not sel:
                continue
            tid, meta = sel
            comb, tit, art = _fuzzy_scores_triple(orig_name, orig_artist, meta[0], meta[1])
            if _ideal_pass_hunter(comb, tit, art) or self._am_classical(
                orig_name, orig_artist, meta, local_duration_s,
            ):
                return self._am_pack_result(tid, meta, orig_name, orig_artist, local_duration_s)
            if comb > best_comb:
                best_comb, best = comb, (tid, meta)
        if best is None:
            return SearchResult(None, False)
        return self._am_pack_result(best[0], best[1], orig_name, orig_artist, local_duration_s)

    @staticmethod
    def _apple_track_type(track_id: str) -> str:
        return "library-songs" if str(track_id).startswith("i.") else "songs"

    def _am_add_track(self, playlist_id: str, track_id: str) -> tuple[bool, str]:
        response = self._am_request(
            "post", f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}/tracks",
            json={"data": [{"id": track_id, "type": self._apple_track_type(track_id)}]}, timeout=15,
        )
        response.raise_for_status()
        try:
            present = self._am_playlist_track_ids(playlist_id)
        except (RateLimitError, AppleAuthError):
            raise
        except Exception:  # pylint: disable=broad-exception-caught
            return True, "Insertada (sin verificación posterior)"
        if any(track_id in aliases for aliases in present):
            return True, playlist_id
        return False, "Apple Music no confirmó la inserción (canción no disponible)"

    def _am_add_tracks(self, playlist_id: str, track_ids: list[str]) -> int:
        if not track_ids:
            return 0
        added = 0
        for start in range(0, len(track_ids), APPLE_TRANSFER_BATCH):
            chunk = track_ids[start:start + APPLE_TRANSFER_BATCH]
            response = self._am_request(
                "post",
                f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}/tracks",
                json={"data": [{"id": tid, "type": self._apple_track_type(tid)} for tid in chunk]},
                timeout=15,
            )
            response.raise_for_status()
            added += len(chunk)
        return added

    def _am_create(self, title: str, ids: list[str], description: str = "", *,
                   on_created: Callable[[str], None] | None = None) -> tuple[bool, str, int, list[str]]:
        chunks = [ids[start:start + APPLE_TRANSFER_BATCH]
                  for start in range(0, len(ids), APPLE_TRANSFER_BATCH)]
        first = chunks[0] if chunks else []
        payload = {"attributes": {"name": title, "description": description or ""}}
        if first:
            payload["relationships"] = {
                "tracks": {"data": [{"id": i, "type": "songs"} for i in first]}
            }
        response = self._am_request(
            "post", f"{APPLE_API_BASE}/me/library/playlists",
            json=payload, timeout=15,
        )
        response.raise_for_status()
        body = response.json() if response.content else {}
        playlist_id = ((body.get("data") or [{}])[0]).get("id", "")
        if not playlist_id:
            raise RuntimeError("Apple Music no devolvió el ID de la playlist")
        if on_created:
            on_created(playlist_id)

        if not ids:
            return True, playlist_id, 0, []

        added = list(first)
        try:
            for chunk in chunks[1:]:
                response = self._am_request(
                    "post", f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}/tracks",
                    json={"data": [{"id": i, "type": "songs"} for i in chunk]},
                    timeout=15,
                )
                response.raise_for_status()
                added.extend(chunk)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # La playlist ya existe aunque un lote posterior falle. Se adjunta
            # el contexto para que el reporte pueda enlazarla y listar lo
            # que quedó pendiente.
            try:
                setattr(exc, "playlist_id", playlist_id)
                setattr(exc, "confirmed_ids", list(added))
                setattr(exc, "pending_ids", ids[len(added):])
            except Exception:
                pass
            raise
        # Apple acepta el POST aunque una canción no esté disponible en el
        # storefront y la descarta en silencio. Solo una lectura posterior
        # permite saber cuáles entraron de verdad.
        try:
            present = self._am_playlist_track_ids(playlist_id, expected=len(ids))
            rejected = self._missing_tracks(ids, present)
            if rejected:
                time.sleep(1.5)
                present = self._am_playlist_track_ids(playlist_id, expected=len(ids))
                rejected = self._missing_tracks(ids, present)
            return True, playlist_id, len(ids) - len(rejected), rejected
        except Exception:
            # El POST ya ocurrió. No repetirlo ni afirmar un conteo sin verificar.
            return True, playlist_id, -1, []

    @staticmethod
    def _missing_tracks(expected: list[str], rows: list[set[str]]) -> list[str]:
        # Una fila puede tener dos alias pero solo acredita una aparición.
        missing = []
        index = 0
        for tid in expected:
            if index < len(rows) and tid in rows[index]:
                index += 1
            else:
                missing.append(tid)
        if index != len(rows):
            raise ValueError("Apple devolvió pistas adicionales o en otro orden")
        return missing

    @staticmethod
    def _apple_identity_ids(item: dict) -> set[str]:
        """IDs útiles de una pista Apple: biblioteca y catálogo.

        Las pistas de una playlist de biblioteca suelen venir como
        ``library-songs`` con ``id`` tipo ``i.xxx``; el ID de catálogo que
        usa la API de creación vive en ``attributes.playParams.id``. La
        verificación debe aceptar ambos para no marcar falsos rechazos.
        """
        ids: set[str] = set()
        raw = str(item.get("id") or "").strip()
        if raw:
            ids.add(raw)
        attrs = item.get("attributes") or {}
        play_params = attrs.get("playParams") or {}
        if isinstance(play_params, dict):
            for key in ("id", "catalogId"):
                value = play_params.get(key)
                if value:
                    ids.add(str(value))
        return ids

    def _is_empty_apple_playlist(self, playlist_id: str, exc: Exception) -> bool:
        """Apple responde 404 en ``/tracks`` cuando una playlist de biblioteca está vacía."""
        resp = getattr(exc, "response", None)
        if getattr(resp, "status_code", None) != 404:
            return False
        try:
            body = resp.json() if resp is not None else {}
        except Exception:
            body = {}
        for err in (body.get("errors") or []) if isinstance(body, dict) else []:
            if not isinstance(err, dict):
                continue
            code = str(err.get("code") or "")
            detail = str(err.get("detail") or "").lower()
            if code == "40403" or "no related resources" in detail:
                return True
        try:
            check = self._am_request("get", f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}", timeout=10)
            self._am_check_status(check)
            return check.status_code == 200
        except (RateLimitError, AppleAuthError):
            raise
        except Exception:
            return False

    def _apple_extract_id_entry(self, item: dict, *, canonical: bool):
        if canonical:
            params = (item.get("attributes") or {}).get("playParams") or {}
            tid = params.get("catalogId") or params.get("id") or item.get("id")
            if not tid:
                raise ValueError("Pista de Apple sin identificador")
            return str(tid)
        return self._apple_identity_ids(item)

    def _am_playlist_track_ids(self, playlist_id: str, *, expected: int = 0,
                               canonical: bool = False) -> list:
        """Lee los IDs reales de una playlist de biblioteca (en paralelo si > 100 pistas)."""
        url = f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}/tracks"
        try:
            first_page = self._apple_track_page(url, 0)
        except Exception as exc:
            if self._is_empty_apple_playlist(playlist_id, exc):
                return []
            raise
        if not first_page:
            return []
        found = [self._apple_extract_id_entry(item, canonical=canonical) for item in first_page]
        if len(first_page) < APPLE_PAGE_SIZE:
            return found

        # Para playlists grandes (>100 pistas), consultar meta.total y paginar en paralelo.
        total = int(expected or 0)
        if total <= len(first_page):
            try:
                meta_resp = self._am_request(
                    "get",
                    f"{APPLE_API_BASE}/me/library/playlists/{playlist_id}",
                    params={"include": "tracks"},
                    timeout=15,
                )
                if getattr(meta_resp, "status_code", 0) == 200:
                    data = (meta_resp.json() or {}).get("data") or []
                    if data:
                        rel_tracks = (data[0].get("relationships") or {}).get("tracks") or {}
                        meta_total = (rel_tracks.get("meta") or {}).get("total")
                        if isinstance(meta_total, int) and meta_total > len(first_page):
                            total = meta_total
            except (RateLimitError, AppleAuthError):
                raise
            except Exception:
                total = 0

        if total > len(first_page):
            offsets = list(range(len(first_page), total, APPLE_PAGE_SIZE))
            with ThreadPoolExecutor(max_workers=APPLE_PAGE_WORKERS) as pool:
                for page in pool.map(lambda off: self._apple_track_page(url, off), offsets):
                    if not page:
                        continue
                    for item in page:
                        found.append(self._apple_extract_id_entry(item, canonical=canonical))
            return found

        offset = APPLE_PAGE_SIZE
        while True:
            page = self._apple_track_page(url, offset)
            if not page:
                break
            for item in page:
                found.append(self._apple_extract_id_entry(item, canonical=canonical))
            if len(page) < APPLE_PAGE_SIZE:
                break
            offset += APPLE_PAGE_SIZE
            if expected and offset >= expected + APPLE_PAGE_SIZE:
                break
        return found

    def playlist_ids(self, playlist_id: str) -> list[str]:
        return self._am_playlist_track_ids(playlist_id, canonical=True)

    def playlist_id_sets(self, playlist_id: str) -> list[set[str]]:
        return self._am_playlist_track_ids(playlist_id, canonical=False)

    def _am_delete(self, pid: str) -> tuple[bool, str]:
        try:
            r = self._am_request("delete", f"{APPLE_API_BASE}/me/library/playlists/{pid}", timeout=10)
            if r.status_code in (200, 204):
                return True, pid
            return False, f"Apple {r.status_code}"
        except (RateLimitError, AppleAuthError):
            raise
        except Exception as exc:
            return False, str(exc)

    # Interfaz uniforme para MusicApiService
    init = init_apple
    sync_init = _sync_init_apple
    fetch_playlist = _sync_fetch_apple
    list_library = _sync_list_apple
    search_catalog = _am_search_catalog_sync
    fetch_album = _am_fetch_album_sync
    fetch_artist = _am_fetch_artist_sync
    search_candidates = _am_search_candidates_sync
    create_playlist = _am_create
    add_track = _am_add_track
    add_tracks = _am_add_tracks
    delete_playlist = _am_delete

    async def search_track(
        self,
        ct: str,
        ca: str,
        orig_name: str,
        orig_artist: str,
        local_duration_s: Optional[int] = None,
        local_isrc: str | None = None,
        **_kwargs,
    ) -> SearchResult:
        """Busca una pista en Apple Music con firma uniforme entre clientes."""
        return await self._am_hunter_async(
            ct, ca, orig_name, orig_artist, local_duration_s, local_isrc=local_isrc
        )
