"""services/platforms/spotify.py — Cliente de Spotify para MusicApiService."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import random
import re
import sys
import threading
import time
import types
from contextlib import contextmanager
from typing import Callable, Optional

from engine.classical import classical_match
from engine.match import (
    _fuzzy_flags_elastic,
    _fuzzy_scores_triple,
    _ideal_pass_hunter,
    score_spotify_match,
    demote_if_different,
)
from services.authentication import (
    MissingCredentialsMessage,
    RejectedCredentialsMessage,
    SessionRejectedError,
    missing_session_error,
)
from services import browser_session
from core.i18n import t
from core.models import PlaylistMeta, SearchResult, Track
from engine.normalizer import (
    FUZZY_IDEAL,
    _normalize_title,
    build_search_query,
    normalize_isrc,
    normalize_playlist_id,
)
from core.library_models import PlaylistSummary
from services.platforms._common import (
    missing_occurrences,
    GLOBAL_API_SEMAPHORE,
    _as_text,
    catalog_album_item,
    catalog_artist_item,
    catalog_song_item,
)
from services.circuit_breaker import RateLimitError
from core.config import (
    SPOTIFY_ADD_CHUNK as CFG_SPOTIFY_ADD_CHUNK,
    SPOTIFY_PAGE_WORKERS,
    SPOTIFY_HTTP_TIMEOUT as CFG_SPOTIFY_HTTP_TIMEOUT,
)

# Tamaño de lote de inserción (single source: core/config.py)


SPOTIFY_ADD_CHUNK = CFG_SPOTIFY_ADD_CHUNK


def _stub_missing_spotapi_optionals() -> None:
    """Stubs unused optional dependencies eagerly imported by ``spotapi.__init__``.

    ``spotapi`` unconditionally imports ``pymongo``, ``redis``, ``readerwriterlock``,
    ``websockets`` and ``colorama`` from its top-level ``__init__.py`` even though
    Melomaniac only uses HTTP login/playlist/song/artist/album clients with
    ``NoopLogger``. On Android (where those unused packages are not bundled),
    stubbing only missing modules allows ``import spotapi`` to succeed cleanly.
    """
    optional_roots = ("pymongo", "redis", "readerwriterlock", "websockets", "colorama")
    for root in optional_roots:
        if root in sys.modules:
            continue
        try:
            if importlib.util.find_spec(root) is not None:
                continue
        except (ImportError, ValueError):
            pass

        mod = types.ModuleType(root)
        if root == "readerwriterlock":
            rw_mod = types.ModuleType("readerwriterlock.rwlock")
            rw_mod.RWLockFair = object  # type: ignore[attr-defined]
            mod.rwlock = rw_mod  # type: ignore[attr-defined]
            sys.modules["readerwriterlock.rwlock"] = rw_mod
        elif root == "websockets":
            sync_mod = types.ModuleType("websockets.sync")
            client_mod = types.ModuleType("websockets.sync.client")
            client_mod.connect = None  # type: ignore[attr-defined]
            sync_mod.client = client_mod  # type: ignore[attr-defined]
            mod.sync = sync_mod  # type: ignore[attr-defined]
            sys.modules["websockets.sync"] = sync_mod
            sys.modules["websockets.sync.client"] = client_mod
        elif root == "colorama":
            mod.Fore = types.SimpleNamespace(  # type: ignore[attr-defined]
                RED="", GREEN="", YELLOW="", BLUE="", MAGENTA="", CYAN="", WHITE="", RESET=""
            )
            mod.Style = types.SimpleNamespace(BRIGHT="", DIM="", NORMAL="", RESET_ALL="")  # type: ignore[attr-defined]
            mod.init = lambda *a, **kw: None  # type: ignore[attr-defined]
        sys.modules[root] = mod


@contextmanager
def _without_storage_backends():
    """Importa ``spotapi`` sin cargar ``pymongo`` ni ``redis`` (unos 17 MB).

    Solo los usa para guardar sesiones en esas bases de datos. Los módulos
    vacíos se retiran al salir: otro ``import`` recibe los reales.
    """
    stubs = [name for name in ("pymongo", "redis") if name not in sys.modules]
    for name in stubs:
        sys.modules[name] = types.ModuleType(name)
    try:
        yield
    finally:
        for name in stubs:
            sys.modules.pop(name, None)


_SPOTIFY_IMPORT_ERROR: str = ""
try:
    with _without_storage_backends():
        from spotapi import Artist, BaseClientError, Config, Login, LoginError, PrivatePlaylist, PublicAlbum, PublicPlaylist, Song
    from spotapi.utils.logger import NoopLogger
    HAS_SPOTIFY = True
except ImportError as _exc:
    try:
        from core.platform import is_android as _is_android_env
        _should_stub = _is_android_env()
    except Exception:
        _should_stub = False
    if _should_stub:
        _stub_missing_spotapi_optionals()
        try:
            from spotapi import Artist, BaseClientError, Config, Login, LoginError, PrivatePlaylist, PublicAlbum, PublicPlaylist, Song
            from spotapi.utils.logger import NoopLogger
            HAS_SPOTIFY = True
        except ImportError as _exc2:
            HAS_SPOTIFY = False
            _SPOTIFY_IMPORT_ERROR = str(_exc2)
    else:
        HAS_SPOTIFY = False
        _SPOTIFY_IMPORT_ERROR = str(_exc)


def _install_spotapi_totp_fallback_cache() -> None:
    """Cachea ``_FALLBACK_SECRET`` en ``spotapi.client`` cuando falla ``code.thetadev.de``.

    ``spotapi`` solo escribe ``_secret_cache`` en caso de éxito HTTP; ante timeout
    repite una espera síncrona de 5s en cada generación TOTP.
    """
    try:
        import importlib
        import sys
        import threading
        _sp_client = sys.modules.get("spotapi.client") or importlib.import_module("spotapi.client")
    except Exception:
        return
    orig_fn = getattr(_sp_client, "get_latest_totp_secret", None)
    if not callable(orig_fn) or getattr(orig_fn, "_melomaniac_cached", False):
        return
    lock = threading.Lock()

    def _cached_totp_secret():
        with lock:
            now = time.time()
            cached = getattr(_sp_client, "_secret_cache", None)
            expiry = getattr(_sp_client, "_cache_expiry", -1)
            if cached and now < expiry:
                return cached
            res = orig_fn()
            if not getattr(_sp_client, "_secret_cache", None):
                _sp_client._secret_cache = res
                _sp_client._cache_expiry = time.time() + getattr(_sp_client, "_CACHE_TTL", 900)
            return res

    _cached_totp_secret._melomaniac_cached = True  # type: ignore[attr-defined]
    _sp_client.get_latest_totp_secret = _cached_totp_secret


if HAS_SPOTIFY:
    _install_spotapi_totp_fallback_cache()
    from spotapi import client as _spotapi_client
    from services.platforms import _spotapi_runtime

    _spotapi_runtime.install(_spotapi_client)


def _make_spotify_config() -> Config:
    """Selecciona el transporte de Spotify para la plataforma."""
    from core.platform import is_android

    if not is_android():
        return Config(logger=NoopLogger())

    from core.platform import ensure_android_ca_bundle
    from spotapi.http.request import StdClient

    ca_bundle = ensure_android_ca_bundle()

    class _AndroidRequestsClient(StdClient):
        def __init__(self, ca_path: str | None = None) -> None:
            # Una excepción de transporte puede ocultar una mutación ya aplicada.
            super().__init__()
            self.impersonate = "chrome131"
            self.on_auth_failure = None
            self.fail_exception = None
            self.timeout = CFG_SPOTIFY_HTTP_TIMEOUT
            self._ca_bundle = ca_path

        @property
        def cookies(self):
            return self._client.cookies

        @property
        def headers(self):
            return self._client.headers

        def close(self) -> None:
            self._client.close()

        def build_request(self, method: str, url: str | bytes, **kwargs):
            kwargs.pop("danger", None)
            kwargs.setdefault("timeout", self.timeout)
            if method.upper() not in {"GET", "HEAD", "OPTIONS"}:
                kwargs["allow_redirects"] = False
            from core.platform import is_ephemeral_ca_path

            if (
                not self._ca_bundle
                or not os.path.exists(self._ca_bundle)
                or is_ephemeral_ca_path(self._ca_bundle)
            ):
                self._ca_bundle = ensure_android_ca_bundle()
            if self._ca_bundle and os.path.exists(self._ca_bundle):
                kwargs.setdefault("verify", self._ca_bundle)
            return super().build_request(method, url, **kwargs)

        def request(self, method: str, url: str | bytes, *, authenticate: bool = False, danger: bool = False, **kwargs):
            res = super().request(method, url, authenticate=authenticate, **kwargs)
            if authenticate and res.status_code == 401 and self.on_auth_failure and self.on_auth_failure(res):
                res = super().request(method, url, authenticate=authenticate, **kwargs)
            if method.upper() not in ("GET", "HEAD") and 300 <= res.status_code < 400:
                raise RuntimeError("Spotify redirigió una escritura sin confirmarla")
            if danger and res.fail and self.fail_exception:
                raise self.fail_exception(str(res.response))
            return res

        def get(self, url: str | bytes, *, authenticate: bool = False, danger: bool = True, **kwargs):
            return self.request("GET", url, authenticate=authenticate, danger=danger, **kwargs)

        def post(self, url: str | bytes, *, authenticate: bool = False, danger: bool = False, **kwargs):
            return self.request("POST", url, authenticate=authenticate, danger=danger, **kwargs)

        def put(self, url: str | bytes, *, authenticate: bool = False, danger: bool = False, **kwargs):
            return self.request("PUT", url, authenticate=authenticate, danger=danger, **kwargs)

        def delete(self, url: str | bytes, *, authenticate: bool = False, danger: bool = False, **kwargs):
            return self.request("DELETE", url, authenticate=authenticate, danger=danger, **kwargs)

    return Config(logger=NoopLogger(), client=_AndroidRequestsClient(ca_path=ca_bundle))


def _format_spotify_exc(exc: Exception) -> str:
    """Incluye ``exc.error`` de ``spotapi.RequestError`` si está presente."""
    detail = str(getattr(exc, "error", "") or "").strip()
    base = str(exc).strip()
    return f"{base} ({detail})" if detail and detail not in base else base


_SPOTIFY_AUTH_TOKENS = (
    "401",
    "403",
    "unauthorized",
    "forbidden",
    "expired",
    "login",
    "revoked",
    "invalid_grant",
    "session auth tokens",
    "could not get session",
    "client token",
    "accesstoken",
    "sp_dc",
    "unauthenticated",
)


def _is_spotify_auth_exc(exc: BaseException) -> bool:
    """Detecta rechazos de sesión/token/hash de Spotify y SpotAPI."""
    if isinstance(exc, SessionRejectedError):
        return True
    if HAS_SPOTIFY and isinstance(exc, LoginError):
        return True
    if type(exc).__name__ == "LoginError":
        return True
    msg_low = f"{exc} {getattr(exc, 'error', '') or ''}".lower()
    if (HAS_SPOTIFY and isinstance(exc, BaseClientError)) or type(exc).__name__ == "BaseClientError":
        if any(tok in msg_low for tok in ("auth", "session", "token", "hash")):
            return True
    return any(tok in msg_low for tok in _SPOTIFY_AUTH_TOKENS)


class SpotifyClient:
    """Cliente de Spotify encapsulado tras ``MusicApiService``."""

    def __init__(self, http_session=None) -> None:
        self._http_session = http_session
        self._sp_login = None
        self.library_session = object()
        self._sp_cfg = None
        # BaseClient reutilizable: SpotAPI re-fetchea sesión, client token y
        # hashes JS (~5-8 requests) cada vez que se construye un BaseClient.
        # Reutilizarlo evita esos requests extra en cada carga de playlist/biblioteca.
        self._sp_base = None
        self._sp_base_lock = threading.Lock()
        # Instancia Song reutilizable: reduce cada búsqueda a 1 solo request.
        self._sp_song = None
        self._sp_artist = None
        # Serializa inserciones manuales sobre el Song reutilizado.
        self._sp_insert_lock = threading.Lock()
        self.auth_error: str = ""
        self.session_source: str = ""
        self.preferred_source: Optional[str] = None

    def cleanup(self) -> None:
        """Limpia credenciales y clientes SpotAPI en memoria."""
        self._sp_login = None
        self.library_session = object()
        self._sp_cfg = None
        self._sp_base = None
        self._sp_song = None
        self._sp_artist = None

    def _get_or_create_base(self, http_client):
        """Reutiliza un único ``spotapi.BaseClient`` asociado al ``http_client`` activo."""
        with self._sp_base_lock:
            if self._sp_base is not None and getattr(self._sp_base, "client", None) is http_client:
                return self._sp_base
            from spotapi.client import BaseClient

            self._sp_base = BaseClient(client=http_client)
            return self._sp_base

    def _sp_share_base(self, song):
        """Hace que ``song`` use la sesión ya abierta en vez de abrir otra."""
        base = self._sp_base
        # Con otro cliente TLS (sesión anterior o renovada) no se comparte nada.
        if (base is not None and type(getattr(song, "base", None)) is type(base)
                and song.base.client is base.client):
            song.base = base
            # Crear ``Song`` apuntó la autenticación del cliente a su propia base.
            base.client.authenticate = base._auth_rule
            base.client.on_auth_failure = base._handle_auth_failure
        return song

    def _make_public_playlist(self, pid: str):
        """Construye ``PublicPlaylist`` reutilizando ``BaseClient`` si no está mockeado."""
        is_real_cls = isinstance(PublicPlaylist, type) and not hasattr(PublicPlaylist, "assert_called")
        if is_real_cls and self._sp_cfg is not None:
            pl = PublicPlaylist.__new__(PublicPlaylist)
            pl.base = self._get_or_create_base(self._sp_cfg.client)
            pl.playlist_id = pid.split("playlist/")[-1] if "playlist" in pid else pid
            pl.playlist_link = f"https://open.spotify.com/playlist/{pl.playlist_id}"
            return pl
        return PublicPlaylist(pid, client=self._sp_cfg.client)

    def ensure_ready(self) -> None:
        """Garantiza configuración activa antes de búsquedas de catálogo."""
        if not self._sp_cfg and self._sp_song is None:
            self._sync_init_spotify()

    async def init_spotify(self, creds: Optional[dict] = None) -> bool:
        return await asyncio.to_thread(self._sync_init_spotify, creds)

    def _sync_init_spotify(self, creds: Optional[dict] = None) -> bool:
        if not HAS_SPOTIFY:
            base = t("services.auth.spotapi_missing")
            self.auth_error = f"{base} ({_SPOTIFY_IMPORT_ERROR})" if _SPOTIFY_IMPORT_ERROR else base
            return False
        # En Android sanea variables CA rotas y materializa certifi si hace falta.
        try:
            from core.platform import ensure_android_ca_bundle, is_android as _is_android_sp

            if _is_android_sp():
                ensure_android_ca_bundle()
        except Exception:
            pass
        candidates = (
            [("manual", creds)]
            if creds is not None
            else list(browser_session.spotify_candidates(self.preferred_source))
        )
        if not candidates:
            eff = browser_session.effective_preferred_source(self.preferred_source, "Spotify")
            diag = browser_session.browser_diagnostic_note(eff)
            self.auth_error = missing_session_error(eff, "config/spotify_cookies.json", diag)
            self.session_source = ""
            self._sp_login = None
            self.library_session = object()
            self._sp_song = None
            return False

        last_err = ""
        for source, dump in candidates:
            try:
                cookies = dump.get("cookies") if isinstance(dump, dict) else None
                if not isinstance(cookies, dict) or not cookies.get("sp_dc"):
                    last_err = MissingCredentialsMessage(t("services.auth.spotify_cookie_missing"))
                    continue
                cookie_map = {"sp_dc": str(cookies["sp_dc"])}
                if cookies.get("sp_key"):
                    cookie_map["sp_key"] = str(cookies["sp_key"])
                payload = {
                    "identifier": str(dump.get("identifier") or "browser"),
                    "cookies": cookie_map,
                }
                cfg = _make_spotify_config()
                login = Login.from_cookies(payload, cfg)
                if not login.logged_in:
                    last_err = t("services.auth.spotify_invalid_cookies")
                    continue
                self._sp_login = login
                self.library_session = object()
                self._sp_cfg   = cfg
                self._sp_cfg.client.timeout = CFG_SPOTIFY_HTTP_TIMEOUT
                # Sonda real a libraryV3: Login.from_cookies fija logged_in=True sin verificar.
                self._spotify_library_page(limit=1, offset=0)
                # Song cacheado sobre el MISMO TLSClient del login: el setup de
                # sesión/token/hashes se paga una sola vez, no por búsqueda.
                self._sp_song  = self._sp_share_base(Song(client=cfg.client))
                self.auth_error = ""
                self.session_source = source
                return True
            except Exception as exc:  # pylint: disable=broad-exception-caught
                formatted = _format_spotify_exc(exc)
                last_err = RejectedCredentialsMessage(formatted) if _is_spotify_auth_exc(exc) else formatted
                print(f"[Spotify] init failed ({source}): {formatted}")
                self._sp_login = None
                self.library_session = object()
                self._sp_cfg   = None
                self._sp_song  = None
        self.auth_error = last_err or t("services.auth.spotify_cookies_rejected")
        self.session_source = ""
        return False

    def _sync_fetch_spotify(self, pid: str, cb) -> tuple[PlaylistMeta, list[Track]]:
        if not HAS_SPOTIFY:
            raise RuntimeError("SpotAPI no disponible. Instala spotapi.")
        if pid == "collection:tracks":
            login, marker = self._sp_login, self.library_session
            if not login or not login.logged_in or self.auth_error:
                raise PermissionError("Se requiere una sesión de Spotify")
            tracks, skipped = self._spotify_favorite_tracks(login, marker, cb)
            return PlaylistMeta(name=t("services.spotify.liked_songs"),
                                source_total=len(tracks) + skipped,
                                read_complete=not skipped, can_edit=False), tracks
        if not self._sp_cfg:
            self._sync_init_spotify()
        if not self._sp_cfg:
            self._sp_cfg = _make_spotify_config()
        pl = self._make_public_playlist(pid)
        page_limit = 343

        def fetch_page(offset: int) -> dict:
            try:
                response = pl.get_playlist_info(limit=page_limit, offset=offset)
            except Exception as exc:
                if getattr(exc, "error", None):
                    raise RuntimeError(_format_spotify_exc(exc)) from exc
                raise
            data = response.get("data") or {}
            playlist = data.get("playlistV2")
            if not isinstance(playlist, dict) or not playlist.get("name"):
                kind = playlist.get("__typename") if isinstance(playlist, dict) else None
                raise RuntimeError(t("services.spotify.playlist_unavailable", kind=kind or "—"))
            return playlist

        def _parse_items(items: list[dict]) -> tuple[list[Track], list[str]]:
            page_tracks: list[Track] = []
            page_eids: list[str] = []
            for it in items:
                if not isinstance(it, dict):
                    continue
                item_v2 = it.get("itemV2")
                track_data = item_v2.get("data") if isinstance(item_v2, dict) else None
                if not isinstance(track_data, dict) or track_data.get("__typename") != "Track":
                    continue
                uri = track_data.get("uri") or ""
                tid = uri.split(":")[-1] if uri else ""
                if not tid:
                    continue
                ms = (track_data.get("trackDuration") or {}).get("totalMilliseconds", 0) or 0
                artists = ", ".join(
                    a["profile"]["name"]
                    for a in ((track_data.get("artists") or {}).get("items") or ())
                    if isinstance(a, dict)
                    and isinstance(a.get("profile"), dict)
                    and a["profile"].get("name")
                )
                art_sources = ((track_data.get("albumOfTrack") or {}).get("coverArt") or {}).get("sources") or []
                img_url = ""
                if art_sources:
                    valid_sources = [s for s in art_sources if isinstance(s, dict)]
                    if valid_sources:
                        img_url = max(valid_sources, key=lambda s: s.get("width", 0) or 0).get("url", "") or ""
                alb = track_data.get("albumOfTrack") or {}
                rel_sp = ""
                try:
                    date_obj = alb.get("date") or {}
                    rel_sp = (date_obj.get("isoString") or date_obj.get("year") or "").strip() if isinstance(date_obj, dict) else str(date_obj or "").strip()
                    if not rel_sp and isinstance(alb.get("releaseDate"), str):
                        rel_sp = alb.get("releaseDate", "").strip()
                except Exception:
                    rel_sp = ""
                genre_sp = ""
                try:
                    genres_list = track_data.get("genres")
                    g = track_data.get("primaryGenre") or (
                        genres_list[0] if isinstance(genres_list, list) and genres_list else None
                    )
                    if isinstance(g, str) and g.strip():
                        genre_sp = g.strip()
                except Exception:
                    genre_sp = ""
                page_tracks.append(Track(
                    id=tid, name=track_data.get("name", "Unknown"),
                    artist=artists or "Unknown",
                    album=alb.get("name", "Unknown"),
                    duration=f"{int(ms/60000)}:{int((ms/1000)%60):02d}" if ms else "0:00",
                    img_url=img_url, platform="Spotify",
                    duration_ms=int(ms or 0),
                    is_explicit=self._sp_is_explicit(track_data),
                    isrc=self._extract_spotify_isrc(track_data),
                    release_date=rel_sp,
                    source_url=f"https://open.spotify.com/track/{tid}" if tid else "",
                    genre=genre_sp,
                ))
                page_eids.append(str(it.get("uid") or ""))
            return page_tracks, page_eids

        d = fetch_page(0)
        name = d["name"]
        description = _as_text(d.get("description"))
        owner_data = (d.get("ownerV2") or {}).get("data") or {}
        owner_id = str(owner_data.get("username") or "").strip()
        if not owner_id:
            owner_uri = str(owner_data.get("uri") or "")
            if owner_uri.startswith("spotify:user:"):
                owner_id = owner_uri.removeprefix("spotify:user:")
        raw_total = d.get("content", {}).get("totalCount")
        total = raw_total if isinstance(raw_total, int) and raw_total >= 0 else 0
        first_items = d.get("content", {}).get("items", [])
        tracks, entry_ids = _parse_items(first_items)
        offset = len(first_items)
        if cb:
            cb(len(tracks), total, name)

        if offset < total:
            if not first_items:
                raise RuntimeError("Spotify devolvió una página incompleta")
            step = max(len(first_items), 1)
            remaining_offsets = list(range(offset, total, step))
            if len(remaining_offsets) == 1:
                pages = {remaining_offsets[0]: fetch_page(remaining_offsets[0])}
            else:
                from concurrent.futures import ThreadPoolExecutor

                pages = {}
                with ThreadPoolExecutor(max_workers=min(SPOTIFY_PAGE_WORKERS, len(remaining_offsets))) as pool:
                    futs = {off: pool.submit(fetch_page, off) for off in remaining_offsets}
                    for off, fut in futs.items():
                        pages[off] = fut.result()
            for off in remaining_offsets:
                page_data = pages[off]
                if page_data.get("content", {}).get("totalCount") != total:
                    raise RuntimeError("La playlist de Spotify cambió durante la lectura")
                items = page_data.get("content", {}).get("items", [])
                if not items:
                    raise RuntimeError("Spotify devolvió una página incompleta")
                pt, pe = _parse_items(items)
                tracks.extend(pt)
                entry_ids.extend(pe)
                offset += len(items)
                if cb:
                    cb(len(tracks), total, name)

        known_total = isinstance(raw_total, int) and raw_total >= 0
        return PlaylistMeta(name=name, description=description,
                            source_total=total if known_total else None,
                            read_complete=known_total and len(tracks) == offset == total,
                            entry_ids=tuple(entry_ids), owner_id=owner_id), tracks

    @staticmethod
    def _spotify_cover_best(sources) -> str:
        if not sources:
            return ""
        try:
            return max(sources, key=lambda s: s.get("width", 0) or 0).get("url", "")
        except Exception:
            return sources[0].get("url", "") if sources else ""

    def _spotify_library_page(self, limit: int, offset: int) -> dict:
        """Una página libraryV3 con offset (get_library fija offset=0)."""
        return self._spotify_library_query(self._sp_login, "libraryV3", {
            "filters": [],
            "order": None,
            "textFilter": "",
            "features": ["LIKED_SONGS", "YOUR_EPISODES", "PRERELEASES"],
            "limit": limit,
            "offset": offset,
            "flatten": False,
            "expandedFolders": [],
            "folderUri": None,
            "includeFoldersWhenFlattening": True,
        })

    def _spotify_library_query(self, login, operation: str, variables: dict) -> dict:
        import json as _json
        is_real_cls = isinstance(PrivatePlaylist, type) and not hasattr(PrivatePlaylist, "assert_called")
        if is_real_cls and getattr(login, "client", None) is not None:
            base = self._get_or_create_base(login.client)
        else:
            base = PrivatePlaylist(login).base
        url = "https://api-partner.spotify.com/pathfinder/v1/query"
        params = {
            "operationName": operation,
            "variables": _json.dumps(variables),
            "extensions": _json.dumps(
                {
                    "persistedQuery": {
                        "version": 1,
                        "sha256Hash": base.part_hash(operation),
                    }
                }
            ),
        }
        resp = login.client.post(
            url, params=params, authenticate=True, timeout=CFG_SPOTIFY_HTTP_TIMEOUT
        )
        if resp.fail:
            if resp.status_code == 401:
                raise SessionRejectedError(f"Spotify {operation} HTTP 401")
            raise RuntimeError(f"Spotify {operation} HTTP {resp.status_code}")
        body = resp.response if isinstance(resp.response, dict) else {}
        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            first = errors[0] if isinstance(errors[0], dict) else {}
            extensions = first.get("extensions") or {}
            if isinstance(extensions, dict) and extensions.get("code") == "UNAUTHENTICATED":
                raise SessionRejectedError(f"Spotify {operation}: UNAUTHENTICATED")
            msg = str(first.get("message") or "").strip()
            raise RuntimeError(
                f"Spotify {operation} devolvió un error: {msg[:160]}"
                if msg
                else f"Spotify {operation} devolvió un error"
            )
        if (body.get("data") or {}).get("me") is None:
            raise RuntimeError(f"Spotify {operation} no devolvió una cuenta")
        return body

    def _spotify_favorite_page(self, login, offset: int) -> dict:
        body = self._spotify_library_query(login, "fetchLibraryTracks", {
            "offset": offset, "limit": 100, "order": None, "filter": "",
        })
        return body["data"]["me"]["library"]["tracks"]

    def _spotify_favorite_tracks(self, login, marker, cb=None) -> tuple[list[Track], int]:
        offset, total, skipped = 0, None, 0
        tracks = []

        def fetch(at: int) -> dict:
            if self._sp_login is not login or self.library_session is not marker:
                raise PermissionError("La sesión de Spotify cambió")
            return self._spotify_favorite_page(login, at)

        ahead: dict[int, dict] = {}
        while total is None or offset < total:
            page = ahead.pop(offset, None) or fetch(offset)
            count, rows = page.get("totalCount"), page.get("items")
            if (type(count) is not int or count < 0 or not isinstance(rows, list)
                    or total not in (None, count) or offset + len(rows) > count
                    or (not rows and offset < count)):
                raise ValueError("Paginación de favoritos de Spotify incompleta")
            total = count
            for row in rows:
                wrapper = row.get("track") if isinstance(row, dict) else None
                data = wrapper.get("data") if isinstance(wrapper, dict) else None
                uri = (data.get("uri") or wrapper.get("_uri")) if isinstance(data, dict) else None
                if (not isinstance(uri, str) or not re.fullmatch(r"spotify:track:[A-Za-z0-9]{22}", uri)
                        or not isinstance(data.get("name"), str) or not data["name"].strip()
                        or not self._sp_artists_str(data)):
                    skipped += 1
                    continue
                tracks.append(self._sp_track_from_item({**data, "id": uri.rsplit(":", 1)[1]}))
            first = offset == 0
            offset += len(rows)
            if cb:
                cb(offset, total, t("services.spotify.liked_songs"))
            if first and total > offset + len(rows):
                from concurrent.futures import ThreadPoolExecutor

                # Una página corta cambia los offsets: el bucle pide entonces la que falte.
                pending = range(offset, total, len(rows))
                with ThreadPoolExecutor(max_workers=SPOTIFY_PAGE_WORKERS) as pool:
                    ahead = dict(zip(pending, pool.map(fetch, pending)))
        if self._sp_login is not login or self.library_session is not marker:
            raise PermissionError("La sesión de Spotify cambió")
        return tracks, skipped

    @staticmethod
    def _spotify_image_best(data: dict) -> str:
        """Cover de libraryV3: data.images.items[0].sources o data.image.sources (pseudo)."""
        try:
            imgs = (data.get("images") or {}).get("items") or []
            if imgs and isinstance(imgs[0], dict):
                sources = imgs[0].get("sources") or []
                if sources and isinstance(sources[0], dict):
                    best = max(sources, key=lambda s: (s.get("width") or 0) if isinstance(s.get("width"), int) else 0)
                    if best.get("url"):
                        return str(best["url"])
                    return str(sources[0].get("url") or "")
            img = data.get("image") or {}
            sources = img.get("sources") or []
            if sources and isinstance(sources[0], dict):
                best = max(sources, key=lambda s: (s.get("width") or 0) if isinstance(s.get("width"), int) else 0)
                return str(best.get("url") or sources[0].get("url") or "")
        except Exception:
            pass
        return ""

    def _sync_list_spotify(self) -> list[PlaylistSummary]:
        if not HAS_SPOTIFY:
            raise RuntimeError("SpotAPI no disponible. Instala spotapi.")
        if not self._sp_login:
            self._sync_init_spotify()
        if not self._sp_login:
            raise RuntimeError("Spotify no autenticado. Revisa config/spotify_cookies.json.")
        # libraryV3 mezcla artistas/álbumes/playlists: paginar y filtrar solo playlists
        entries: list[dict] = []
        try:
            offset, total = 0, None
            while True:
                page = self._spotify_library_page(100, offset)
                lib = ((page.get("data") or {}).get("me") or {}).get("libraryV3") or {}
                if total is None:
                    try:
                        total = int(lib.get("totalCount") or 0)
                    except Exception:
                        total = 0
                batch = lib.get("items") or []
                entries.extend([b for b in batch if isinstance(b, dict)])
                offset += len(batch)
                if not batch or len(batch) < 100:
                    break
                if total and offset >= total:
                    break
                if offset >= 600:  # tope seguridad
                    break
        except Exception as exc:
            raise RuntimeError(f"Spotify get_library falló: {exc}") from exc
        out: list[PlaylistSummary] = []
        for it in entries:
            inner = it.get("item") if isinstance(it.get("item"), dict) else {}
            data = inner.get("data") if isinstance(inner.get("data"), dict) else {}
            if not data:
                continue
            inner_tn = str(inner.get("__typename") or "")
            data_tn = str(data.get("__typename") or "")
            if inner_tn == "LibraryPseudoPlaylistResponseWrapper" and data_tn == "PseudoPlaylist":
                # Liked Songs / episodios: solo Liked Songs como playlist
                uri = str(data.get("uri") or inner.get("_uri") or "")
                if "collection:tracks" not in uri and "Liked" not in str(data.get("name") or ""):
                    continue
                name = str(data.get("name") or t("services.spotify.liked_songs")).strip()
                try:
                    count = int(data.get("count") or 0)
                except Exception:
                    count = 0
                cover = self._spotify_image_best(data)
                out.append(PlaylistSummary(
                    platform="Spotify",
                    id="collection:tracks",
                    name=name,
                    description="",
                    track_count=count,
                    cover_urls=[cover] if cover else [],
                    external_url="https://open.spotify.com/collection/tracks",
                    profile_kind="favorites",
                ))
                continue
            if inner_tn != "PlaylistResponseWrapper" or data_tn not in ("Playlist", "PrivatePlaylist"):
                continue  # artistas, álbumes, NotFound, carpetas
            uri = str(data.get("uri") or "")
            pid = uri.split(":")[-1] if ":" in uri else ""
            if not pid:
                continue
            name = str(data.get("name") or "Playlist").strip()
            desc = _as_text(data.get("description"))
            cover = self._spotify_image_best(data)
            content = data.get("content") or {}
            try:
                count = int(content.get("totalCount")) if content.get("totalCount") is not None else None
            except (TypeError, ValueError):
                count = None
            out.append(PlaylistSummary(
                platform="Spotify",
                id=pid,
                name=name,
                description=desc,
                track_count=count,
                cover_urls=[cover] if cover else [],
                external_url=f"https://open.spotify.com/playlist/{pid}",
            ))
        return out

    def _sp_warm_base(self, base_obj) -> None:
        """Comparte hashes JS y tokens ya resueltos en ``_sp_song`` para evitar 5-8 requests extra."""
        song_base = getattr(self._sp_song, "base", None)
        if song_base is None or base_obj is None:
            return
        raw_hashes = getattr(song_base, "raw_hashes", None)
        if raw_hashes is None or type(raw_hashes).__name__ == "_Undefined":
            return
        target_hashes = getattr(base_obj, "raw_hashes", None)
        if target_hashes is None or type(target_hashes).__name__ == "_Undefined":
            for attr in (
                "js_pack",
                "raw_hashes",
                "access_token",
                "access_token_expires_at_ms",
                "client_token",
                "client_id",
                "client_version",
                "device_id",
            ):
                if hasattr(song_base, attr):
                    setattr(base_obj, attr, getattr(song_base, attr))

    def _sp_ensure_song(self):
        if self._sp_song is not None:
            return self._sp_song
        if not HAS_SPOTIFY:
            return None
        if not self._sp_cfg:
            self._sync_init_spotify()
        if not self._sp_cfg:
            self._sp_cfg = _make_spotify_config()
        self._sp_song = Song(client=self._sp_cfg.client)
        return self._sp_song

    @staticmethod
    def _sp_extract_id(data: dict) -> str:
        raw_id = str(data.get("id") or "").strip()
        if raw_id:
            return raw_id
        uri = str(data.get("uri") or "").strip()
        if ":" in uri:
            return uri.split(":")[-1].strip()
        return ""

    @staticmethod
    def _sp_artists_str(data: dict) -> str:
        items = (data.get("artists") or {}).get("items") or []
        names: list[str] = []
        for a in items:
            if not isinstance(a, dict):
                continue
            name = (a.get("profile") or {}).get("name") or a.get("name") or ""
            if name:
                names.append(str(name).strip())
        return ", ".join(names)

    @staticmethod
    def _sp_unwrap_node(item: dict) -> dict:
        if not isinstance(item, dict):
            return {}
        if isinstance(item.get("data"), dict):
            return item["data"]
        inner = item.get("item")
        if isinstance(inner, dict) and isinstance(inner.get("data"), dict):
            return inner["data"]
        if isinstance(item.get("track"), dict):
            return item["track"]
        return item

    def _sp_search_items(self, q: str, limit: int = 5) -> list:
        if not HAS_SPOTIFY or not self._sp_cfg:
            return []
        if self._sp_song is None:
            # Fallback anónimo (login falló pero el catálogo público sirve)
            self._sp_song = Song(client=self._sp_cfg.client)
        r = self._sp_song.query_songs(q, limit=limit)
        try:
            return r["data"]["searchV2"]["tracksV2"]["items"]
        except (KeyError, TypeError):
            return []

    def _sp_track_from_item(
        self,
        data: dict,
        *,
        fallback_album: str = "",
        fallback_img: str = "",
        fallback_release_date: str = "",
        fallback_album_artist: str = "",
        track_number: int = 0,
    ) -> Optional[Track]:
        """Convierte un item de búsqueda/álbum/artista de Spotify en Track para la UI."""
        tid = self._sp_extract_id(data)
        if not tid:
            return None
        artists = self._sp_artists_str(data)
        album = data.get("albumOfTrack") or {}
        dur_obj = data.get("duration") or data.get("trackDuration") or {}
        ms = int(dur_obj.get("totalMilliseconds", 0) or 0)
        covers = ((album.get("coverArt") or {}).get("sources") or [])
        img_url = self._spotify_cover_best(covers) or fallback_img
        rel = ""
        date_obj = album.get("date") or {}
        if isinstance(date_obj, dict):
            rel = str(date_obj.get("isoString") or date_obj.get("year") or "").strip()
        if not rel:
            rel = fallback_release_date
        return Track(
            id=tid,
            name=data.get("name", "Unknown"),
            artist=artists or fallback_album_artist or "Unknown",
            album=album.get("name") or fallback_album or "Unknown",
            duration=f"{ms // 60000}:{(ms // 1000) % 60:02d}" if ms else "0:00",
            img_url=img_url,
            platform="Spotify",
            duration_ms=ms,
            is_explicit=self._sp_is_explicit(data),
            isrc=self._extract_spotify_isrc(data),
            release_date=rel,
            source_url=f"https://open.spotify.com/track/{tid}",
            album_artist=fallback_album_artist,
            track_number=int(data.get("trackNumber") or track_number or 0),
        )

    @staticmethod
    def _sp_is_explicit(data: dict) -> bool:
        return bool(data.get("explicit")) or (
            str((data.get("contentRating") or {}).get("label") or "").upper() == "EXPLICIT"
        )

    def _sp_search_candidates_sync(self, query: str, limit: int = 5) -> list[Track]:
        out: list[Track] = []
        for item in self._sp_search_items(query, limit=limit):
            data = (item.get("item") or {}).get("data") or {}
            track = self._sp_track_from_item(data)
            if track is not None:
                out.append(track)
        return out

    def _sp_album_item_from_raw(self, data: dict, *, fallback_artist: str = "") -> Optional[dict]:
        album_id = self._sp_extract_id(data)
        if not album_id:
            return None
        artist = self._sp_artists_str(data) or fallback_artist or "Unknown"
        date_obj = data.get("date") or {}
        year = ""
        if isinstance(date_obj, dict):
            raw_y = date_obj.get("year") or date_obj.get("isoString") or ""
            year = str(raw_y)[:4] if raw_y else ""
        covers = (data.get("coverArt") or {}).get("sources") or []
        item_type = str(data.get("type") or "").title() if data.get("type") else ""
        return catalog_album_item(
            album_id=album_id,
            name=str(data.get("name") or "Unknown"),
            artist=artist,
            img_url=self._spotify_cover_best(covers),
            external_url=f"https://open.spotify.com/album/{album_id}",
            platform="Spotify",
            year=year,
            item_type=item_type,
        )

    def _sp_artist_item_from_raw(self, data: dict) -> Optional[dict]:
        artist_id = self._sp_extract_id(data)
        if not artist_id:
            return None
        profile = data.get("profile") or {}
        name = str(profile.get("name") or data.get("name") or "Unknown").strip()
        covers = ((data.get("visuals") or {}).get("avatarImage") or {}).get("sources") or []
        return catalog_artist_item(
            artist_id=artist_id,
            name=name,
            img_url=self._spotify_cover_best(covers),
            external_url=f"https://open.spotify.com/artist/{artist_id}",
            platform="Spotify",
            subtitle="",
        )

    def _sp_search_catalog_sync(self, query: str, kind: str, limit: int = 20) -> list[dict]:
        capped = max(1, min(int(limit), 50))
        song = self._sp_ensure_song()
        if song is None:
            return []
        try:
            resp = song.query_songs(query, limit=capped)
            search_v2 = (resp.get("data") or {}).get("searchV2") or {}
            out: list[dict] = []
            if kind == "songs":
                items = (search_v2.get("tracksV2") or {}).get("items") or []
                for item in items:
                    track = self._sp_track_from_item(self._sp_unwrap_node(item))
                    if track is not None:
                        out.append(catalog_song_item(track))
            elif kind == "albums":
                items = (search_v2.get("albumsV2") or {}).get("items") or []
                for item in items:
                    entry = self._sp_album_item_from_raw(self._sp_unwrap_node(item))
                    if entry is not None:
                        out.append(entry)
            elif kind == "artists":
                items = (search_v2.get("artists") or {}).get("items") or []
                if not items and HAS_SPOTIFY:
                    artist_cli = getattr(self, "_sp_artist", None)
                    if artist_cli is None:
                        client = self._sp_cfg.client if self._sp_cfg else song.base.client
                        artist_cli = Artist(login=self._sp_login, client=client)
                        self._sp_warm_base(artist_cli.base)
                        self._sp_artist = artist_cli
                    art_resp = artist_cli.query_artists(query, limit=capped)
                    items = ((art_resp.get("data") or {}).get("searchV2") or {}).get("artists", {}).get("items") or []
                for item in items:
                    entry = self._sp_artist_item_from_raw(self._sp_unwrap_node(item))
                    if entry is not None:
                        out.append(entry)
            return out[:capped]
        except RateLimitError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if self._sp_is_rate_limited(exc):
                raise RateLimitError("Spotify", 60) from exc
            if _is_spotify_auth_exc(exc):
                self.auth_error = RejectedCredentialsMessage(_format_spotify_exc(exc))
            raise

    def _sp_fetch_album_sync(self, album_id: str) -> tuple[PlaylistMeta, list[Track]]:
        if not HAS_SPOTIFY:
            raise RuntimeError("SpotAPI no disponible. Instala spotapi.")
        if not self._sp_cfg:
            self._sync_init_spotify()
        if not self._sp_cfg:
            self._sp_cfg = _make_spotify_config()
        try:
            album_cli = PublicAlbum(album_id, client=self._sp_cfg.client)
            self._sp_warm_base(album_cli.base)
            upper = 343
            first = album_cli.get_album_info(limit=upper, offset=0)
            union = (first.get("data") or {}).get("albumUnion") or {}
            name = str(union.get("name") or "Spotify Album")
            album_cover = self._spotify_cover_best((union.get("coverArt") or {}).get("sources") or [])
            album_artist = self._sp_artists_str(union)
            date_obj = union.get("date") or {}
            rel = str(date_obj.get("isoString") or date_obj.get("year") or "").strip() if isinstance(date_obj, dict) else ""

            tracks_v2 = union.get("tracksV2") or {}
            total = int(tracks_v2.get("totalCount") or 0)
            raw_items = list(tracks_v2.get("items") or [])
            offset = len(raw_items)
            while total and offset < total:
                page = album_cli.get_album_info(limit=upper, offset=offset)
                page_items = ((page.get("data") or {}).get("albumUnion") or {}).get("tracksV2", {}).get("items") or []
                if not page_items:
                    break
                raw_items.extend(page_items)
                offset += len(page_items)

            tracks: list[Track] = []
            for idx, item in enumerate(raw_items, 1):
                node = self._sp_unwrap_node(item)
                track = self._sp_track_from_item(
                    node,
                    fallback_album=name,
                    fallback_img=album_cover,
                    fallback_release_date=rel,
                    fallback_album_artist=album_artist,
                    track_number=idx,
                )
                if track is not None:
                    tracks.append(track)
            return PlaylistMeta(name=name, description=""), tracks
        except RateLimitError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if self._sp_is_rate_limited(exc):
                raise RateLimitError("Spotify", 60) from exc
            if _is_spotify_auth_exc(exc):
                self.auth_error = RejectedCredentialsMessage(_format_spotify_exc(exc))
            raise

    def _sp_fetch_artist_sync(self, artist_id: str) -> dict:
        if not HAS_SPOTIFY:
            raise RuntimeError("SpotAPI no disponible. Instala spotapi.")
        if not self._sp_cfg:
            self._sync_init_spotify()
        if not self._sp_cfg:
            self._sp_cfg = _make_spotify_config()
        try:
            artist_cli = getattr(self, "_sp_artist", None)
            if artist_cli is None:
                artist_cli = Artist(login=self._sp_login, client=self._sp_cfg.client)
                self._sp_warm_base(artist_cli.base)
                self._sp_artist = artist_cli
            resp = artist_cli.get_artist(artist_id)
            union = (resp.get("data") or {}).get("artistUnion") or {}
            profile = union.get("profile") or {}
            name = str(profile.get("name") or "Artista").strip()
            bio = _as_text((profile.get("biography") or {}).get("text"))
            covers = ((union.get("visuals") or {}).get("avatarImage") or {}).get("sources") or []
            listeners = (union.get("stats") or {}).get("monthlyListeners")
            subtitle = f"{int(listeners):,} oyentes mensuales" if isinstance(listeners, int) and listeners > 0 else ""

            discography = union.get("discography") or {}
            top_tracks: list[Track] = []
            for idx, item in enumerate((discography.get("topTracks") or {}).get("items") or [], 1):
                node = self._sp_unwrap_node(item)
                track = self._sp_track_from_item(
                    node,
                    fallback_album_artist=name,
                    track_number=idx,
                )
                if track is not None:
                    top_tracks.append(track)

            albums: list[dict] = []
            seen_ids: set[str] = set()
            for sec_key in ("albums", "popularReleasesAlbums", "singles"):
                sec_items = (discography.get(sec_key) or {}).get("items") or []
                for item in sec_items:
                    releases = ((item.get("releases") or {}).get("items")) if isinstance(item, dict) else None
                    candidates = releases if isinstance(releases, list) else [item]
                    for rel_item in candidates:
                        if not isinstance(rel_item, dict):
                            continue
                        entry = self._sp_album_item_from_raw(rel_item, fallback_artist=name)
                        if entry is not None and entry["id"] not in seen_ids:
                            seen_ids.add(entry["id"])
                            albums.append(entry)

            artist_dict = {
                **catalog_artist_item(
                    artist_id=self._sp_extract_id(union) or artist_id,
                    name=name,
                    img_url=self._spotify_cover_best(covers),
                    external_url=f"https://open.spotify.com/artist/{self._sp_extract_id(union) or artist_id}",
                    platform="Spotify",
                    subtitle=subtitle,
                ),
                "description": bio,
            }
            related_artists: list[dict] = []
            related_content = union.get("relatedContent") or {}
            related = related_content.get("relatedArtists") if isinstance(related_content, dict) else None
            seen_artist_ids = {artist_id, artist_dict["id"]}
            if isinstance(related, dict) and isinstance(related.get("items"), list):
                for raw_artist in related["items"]:
                    node = self._sp_unwrap_node(raw_artist)
                    related_profile = node.get("profile") or {}
                    if not isinstance(related_profile, dict) or not str(
                        related_profile.get("name") or node.get("name") or ""
                    ).strip():
                        continue
                    entry = self._sp_artist_item_from_raw(node)
                    if entry is not None and entry["id"] not in seen_artist_ids:
                        seen_artist_ids.add(entry["id"])
                        related_artists.append(entry)
            return {
                "artist": artist_dict,
                "top_tracks": top_tracks,
                "albums": albums,
                "related_artists": related_artists,
            }
        except RateLimitError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if self._sp_is_rate_limited(exc):
                raise RateLimitError("Spotify", 60) from exc
            if _is_spotify_auth_exc(exc):
                self.auth_error = RejectedCredentialsMessage(_format_spotify_exc(exc))
            raise

    @staticmethod
    def _extract_spotify_isrc(data: dict) -> str | None:
        """Lee ISRC solo del payload ya recibido de Spotify/SpotAPI."""
        for key in ("external_ids", "externalIds"):
            external = data.get(key) or {}
            if isinstance(external, dict):
                value = external.get("isrc")
                result = normalize_isrc(value)
                if result:
                    return result
        return normalize_isrc(data.get("isrc"))

    def _sp_pick_best_item(self, items, orig_name, orig_artist,
                           local_duration_ms=0, local_is_explicit=False):
        """Devuelve (item, comb, tit, art) del mejor candidato por score."""
        if not items:
            return None, 0, 0, 0
        scored = []
        for it in items:
            if not isinstance(it, dict):
                continue
            inner_item = it.get("item")
            d = inner_item.get("data") if isinstance(inner_item, dict) else None
            if not isinstance(d, dict) or not d.get("id"):
                continue
            found_title = d.get("name") or ""
            fa = ", ".join(
                a["profile"]["name"]
                for a in ((d.get("artists") or {}).get("items") or ())
                if isinstance(a, dict)
                and isinstance(a.get("profile"), dict)
                and a["profile"].get("name")
            )
            sp_dur_ms   = (d.get("duration") or {}).get("totalMilliseconds", 0) or 0
            sp_explicit = bool(d.get("explicit")) if d.get("explicit") is not None else False
            sc = score_spotify_match(
                orig_name, orig_artist, local_duration_ms, local_is_explicit,
                found_title, fa, sp_dur_ms, sp_explicit,
            )
            comb, tit, art = _fuzzy_scores_triple(orig_name, orig_artist, found_title, fa)
            gap = abs(local_duration_ms - sp_dur_ms) / 1000 if local_duration_ms and sp_dur_ms else None
            if classical_match(
                orig_name, orig_artist, found_title, fa, gap, local_duration_ms / 1000,
            ):
                # Misma grabación clásica con el título escrito de otra forma.
                sc, comb, tit, art = sc + 1000, 100, 100, 100
            scored.append((d, sc, comb, tit, art))
        if not scored:
            return None, 0, 0, 0
        scored.sort(key=lambda x: -x[1])
        best_d, _sc, comb, tit, art = scored[0]
        return best_d, comb, tit, art

    def _sp_build_result(self, d, comb, tit, art, orig_name, orig_artist,
                         local_duration_ms=0) -> SearchResult:
        # Spotify ya trae comb/tit/art de _sp_pick_best_item (scoring con
        # duración/explicit). Fuente única de flags es _fuzzy_flags_elastic.
        needs, low = _fuzzy_flags_elastic(comb, tit, art)
        result = SearchResult(
            d.get("id"), needs, low_confidence=low,
            isrc=self._extract_spotify_isrc(d),
        )
        found_artist = ", ".join(
            a["profile"]["name"] for a in (d.get("artists") or {}).get("items", [])
            if a.get("profile", {}).get("name")
        )
        found_ms = (d.get("duration") or {}).get("totalMilliseconds", 0) or 0
        return demote_if_different(
            result, orig_name, orig_artist, d.get("name", ""), found_artist,
            local_duration_ms / 1000, found_ms / 1000,
        )

    async def _sp_hunter_async(self, ct, ca, orig_name, orig_artist,
                               local_duration_ms=0, local_is_explicit=False) -> SearchResult:
        """
        Hunter de Spotify con 1-2 queries por canción.

        Con "Título Artista" la canción suele aparecer en los primeros
        resultados, así que basta la query primaria; solo si no hay match
        ideal se prueba 1 fallback con el título normalizado.
        """
        if not HAS_SPOTIFY:
            return SearchResult(None, False)
        if not self._sp_cfg:
            await asyncio.to_thread(self._sync_init_spotify)
        if not self._sp_cfg:
            # No recrear Config (coste 5-8 req de setup TLS/hashes). Si falla
            # el login, el fallback anónimo en _sp_search_items ya cubre
            # búsquedas públicas sin sesión. Evita gasto extra (regla 7).
            return SearchResult(None, False)

        nt = _normalize_title(orig_name)
        na = _normalize_title(orig_artist)
        queries: list[str] = []
        seen: set[str] = set()
        for q in (build_search_query(ct, ca), build_search_query(nt, na)):
            q = (q or "").strip()
            # Dedup insensible a mayúsculas: para Spotify ambas variantes
            # son la misma búsqueda; evita gastar un request extra.
            if q and q.lower() not in seen:
                seen.add(q.lower())
                queries.append(q)

        best: Optional[tuple] = None
        best_comb = -1

        for q in queries:
            async with GLOBAL_API_SEMAPHORE:
                try:
                    items = await asyncio.to_thread(self._sp_search_items, q)
                except RateLimitError:
                    raise
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    if self._sp_is_rate_limited(exc):
                        raise RateLimitError("Spotify", 60) from exc
                    if _is_spotify_auth_exc(exc):
                        self.auth_error = RejectedCredentialsMessage(_format_spotify_exc(exc))
                    raise
            if not items:
                continue
            picked, comb, tit, art = self._sp_pick_best_item(
                items, orig_name, orig_artist, local_duration_ms, local_is_explicit
            )
            if picked is None:
                continue
            if comb >= FUZZY_IDEAL or _ideal_pass_hunter(comb, tit, art):
                return self._sp_build_result(
                    picked, comb, tit, art, orig_name, orig_artist, local_duration_ms
                )
            if comb > best_comb:
                best_comb, best = comb, (picked, comb, tit, art)

        if best is None:
            return SearchResult(None, False)
        return self._sp_build_result(*best, orig_name, orig_artist, local_duration_ms)

    def _sp_add_track(self, playlist_id: str, track_id: str) -> tuple[bool, str]:
        playlist_id = normalize_playlist_id("Spotify", playlist_id)
        if not playlist_id:
            return False, "Playlist de Spotify sin identificador"
        if not HAS_SPOTIFY:
            return False, "SpotAPI no disponible"
        if not self._sp_login:
            self._sync_init_spotify()
        if not self._sp_login:
            return False, "Spotify no disponible. Comprueba config/spotify_cookies.json."
        added = self._sp_add_tracks_to_playlist(playlist_id, [track_id])
        if added <= 0:
            return False, "Spotify rechazó la inserción"
        return True, playlist_id

    def add_verified_tracks(self, playlist_id, ids, session):
        if playlist_id == "collection:tracks":
            raise PermissionError("La colección de favoritos es de solo lectura")
        with self._sp_insert_lock:
            if session is None or session is not self._sp_login:
                raise PermissionError("Cambió la sesión de Spotify")
            # Song compartido puede pertenecer a una sesión renovada.
            pl = PrivatePlaylist(session, playlist_id)
            rejected = self._sp_add_tracks(pl, ids, song=self._sp_share_base(Song(pl)))
            return len(ids) - len(rejected)

    def _sp_add_tracks_to_playlist(self, playlist_id: str, track_ids: list[str]) -> int:
        if not track_ids:
            return 0
        playlist_id = normalize_playlist_id("Spotify", playlist_id)
        if not playlist_id:
            raise ValueError("Playlist de Spotify sin identificador")
        if playlist_id == "collection:tracks":
            raise PermissionError("La colección de favoritos es de solo lectura")
        if not HAS_SPOTIFY:
            raise RuntimeError("SpotAPI no disponible")
        if not self._sp_login:
            self._sync_init_spotify()
        if not self._sp_login:
            raise RuntimeError("Spotify no disponible. Comprueba config/spotify_cookies.json.")
        try:
            pl = PrivatePlaylist(self._sp_login, playlist_id)
            # Reutiliza el Song de búsqueda: SpotAPI vuelve a pedir sesión,
            # client token y hashes JS (~5-8 requests) por cada BaseClient
            # nuevo; eso era el retraso de ~10 s al insertar una alternativa.
            song = self._sp_song
            if song is None:
                client = self._sp_cfg.client if self._sp_cfg is not None else getattr(self._sp_login, "client", None)
                song = Song(client=client) if client is not None else Song(pl)
                self._sp_song = song
            with self._sp_insert_lock:
                song.playlist = pl
                rejected = self._sp_add_tracks(pl, track_ids, song=song)
            return max(0, len(track_ids) - len(rejected))
        except RateLimitError:
            raise
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if self._sp_is_rate_limited(exc):
                raise RateLimitError("Spotify", 60) from exc
            if _is_spotify_auth_exc(exc):
                self.auth_error = RejectedCredentialsMessage(_format_spotify_exc(exc))
            raise

    def _sp_create(self, title: str, ids: list[str], description: str = "", *,
                   on_created: Callable[[str], None] | None = None) -> tuple[bool, str, int, list[str]]:
        # SpotAPI (PrivatePlaylist.create_playlist) solo acepta título:
        # la descripción se ignora y se documenta con un warn en el log
        # del caller. Requeriría migrar a la Web API oficial con OAuth
        # (PUT /playlists/{id} + scope playlist-modify-*) para soportarla.
        if not HAS_SPOTIFY:
            return False, "SpotAPI no disponible", 0, []
        if not self._sp_login:
            self._sync_init_spotify()
        if not self._sp_login:
            return False, "Spotify no disponible. Comprueba config/spotify_cookies.json.", 0, []
        pl = PrivatePlaylist(self._sp_login)
        try:
            # create_playlist() devuelve el URI completo
            # (spotify:playlist:<id>); el resto de la cadena espera el ID
            # desnudo. Normalizarlo aquí evita el doble prefijo al insertar
            # alternativas y la URL inválida del reporte.
            pl_id = normalize_playlist_id("Spotify", pl.create_playlist(title))
            if not pl_id:
                return False, "Spotify no devolvió un ID de playlist válido", 0, []
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if self._sp_is_rate_limited(exc):
                raise RateLimitError("Spotify", 60) from exc
            if _is_spotify_auth_exc(exc):
                self.auth_error = RejectedCredentialsMessage(_format_spotify_exc(exc))
            raise
        try:
            if on_created:
                on_created(pl_id)
            pl.set_playlist(pl_id)
            self._sp_add_tracks(pl, ids, song=self._sp_share_base(Song(pl)) if ids else None)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            # La playlist ya existe aunque un lote posterior falle: adjunta el
            # contexto para enlazarla y reportar qué pistas quedaron pendientes.
            try:
                confirmed = list(getattr(exc, "confirmed_ids", []))
                setattr(exc, "playlist_id", pl_id)
                setattr(exc, "confirmed_ids", confirmed)
                setattr(exc, "pending_ids", missing_occurrences(ids, confirmed))
            except Exception:
                pass
            raise
        # Un POST aceptado puede contener errores parciales de GraphQL.
        try:
            _, tracks = self._sync_fetch_spotify(pl_id, None)
            observed = [track.id for track in tracks]
        except Exception:
            return True, pl_id, -1, []
        if observed != ids:
            return True, pl_id, -1, []
        return True, pl_id, len(ids), []

    @staticmethod
    def _sp_is_rate_limited(exc: BaseException) -> bool:
        """
        Detección de rate-limiting (HTTP 429/423) en errores de SpotAPI
        para que el circuit breaker los tramite como el resto de plataformas.
        """
        msg = str(exc)
        if "Status Code: 429" in msg or "Status Code: 423" in msg:
            return True
        payload = getattr(exc, "error", None)
        return bool(payload and ("429" in str(payload) or "423" in str(payload)))

    def _sp_delete(self, pid: str) -> tuple[bool, str]:
        # Spotify: unfollow playlist = delete para usuario; SpotAPI no expone, usar Web API con cookies
        pid = normalize_playlist_id("Spotify", pid)
        if not pid:
            return False, "Playlist de Spotify sin identificador"
        if pid == "collection:tracks":
            return False, "La colección de favoritos es de solo lectura"
        try:
            if not self._sp_login:
                self._sync_init_spotify()
            # SpotAPI elimina la playlist de la biblioteca. El método no
            # recibe argumentos: usa el playlist_id del constructor.
            try:
                if HAS_SPOTIFY and self._sp_login:
                    pl = PrivatePlaylist(self._sp_login, pid)
                    if hasattr(pl, "delete_playlist"):
                        pl.delete_playlist()
                        return True, pid
            except Exception:
                pass
            # Web API unfollow
            # Usa session de _http_session si tiene auth cookies (best effort)
            r = self._http_session.delete(f"https://api.spotify.com/v1/playlists/{pid}/followers", timeout=10)
            if r.status_code in (200, 204):
                return True, pid
            return False, f"Spotify {r.status_code}"
        except Exception as exc:
            return False, str(exc)

    @staticmethod
    def _sp_add_tracks(pl, ids: list[str], song=None) -> list[str]:
        """
        Añade las canciones a la playlist por lotes de SPOTIFY_ADD_CHUNK.

        Fraccionar imita al cliente web: evita que una ráfaga de cientos de
        tracks sea rechazada. Una respuesta ambigua detiene los lotes.

        Args:
            pl: PrivatePlaylist con playlist_id ya asignado.
            ids: Track IDs de Spotify a insertar.
            song: Song reutilizable con BaseClient caliente. Si se omite,
                se construye uno nuevo para mantener el flujo de creación.

        Returns:
            Lista de track_ids que NO se pudieron insertar.
        """
        if not ids:
            return []
        if song is None:
            song = Song(pl)
        confirmed: list[str] = []
        starts = list(range(0, len(ids), SPOTIFY_ADD_CHUNK))
        for index, start in enumerate(starts):
            chunk = ids[start:start + SPOTIFY_ADD_CHUNK]
            try:
                song.add_songs_to_playlist(chunk)
                confirmed.extend(chunk)
            except Exception as exc:
                # Una respuesta perdida no demuestra que el servidor descartó el lote.
                if SpotifyClient._sp_is_rate_limited(exc):
                    limited = RateLimitError("Spotify", 60)
                    limited.confirmed_ids = list(confirmed)
                    raise limited from exc
                exc.confirmed_ids = list(confirmed)
                raise
            # Solo espacia lotes consecutivos; no penaliza una inserción suelta.
            if index < len(starts) - 1:
                time.sleep(random.uniform(0.4, 0.8))
        return []

    # Interfaz uniforme para MusicApiService
    init = init_spotify
    sync_init = _sync_init_spotify
    fetch_playlist = _sync_fetch_spotify
    list_library = _sync_list_spotify
    search_catalog = _sp_search_catalog_sync
    fetch_album = _sp_fetch_album_sync
    fetch_artist = _sp_fetch_artist_sync
    search_candidates = _sp_search_candidates_sync
    create_playlist = _sp_create
    add_track = _sp_add_track
    add_tracks = _sp_add_tracks_to_playlist
    delete_playlist = _sp_delete

    async def search_track(
        self,
        ct: str,
        ca: str,
        orig_name: str,
        orig_artist: str,
        local_duration_ms: int = 0,
        local_is_explicit: bool = False,
        **_kwargs,
    ) -> SearchResult:
        """Busca una pista en Spotify con firma uniforme entre clientes."""
        return await self._sp_hunter_async(
            ct,
            ca,
            orig_name,
            orig_artist,
            local_duration_ms=local_duration_ms,
            local_is_explicit=local_is_explicit,
        )
