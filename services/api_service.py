"""
Servicio Unificado de APIs Musicales.
Descripción: Fachada unificada asíncrona sobre YouTube Music, Apple Music
             y Spotify. Abstrae las diferencias entre plataformas y
             proporciona una interfaz consistente para lectura, búsqueda
             y creación de playlists.

Estrategia de Diseño - Patrón Facade:
    MusicApiService actúa como punto único de acceso a múltiples APIs
    externas, ocultando su complejidad y diferencias:
    
    1. Abstracción de Plataformas:
       - Interfaz unificada para búsqueda, carga y transferencia
       - Normalización de respuestas a modelos comunes (Track, SearchResult)
       - Manejo consistente de errores entre plataformas
    
    2. Gestión de Autenticación:
        - YouTube Music: Headers de sesión (Cookie + Authorization)
        - Apple Music: Bearer token + User token de la sesión web
        - Spotify: cookies web mediante spotapi
    
    3. Resiliencia y Rate Limiting:
       - Circuit breakers por plataforma
       - Reintentos acotados y backoff para búsquedas/inserciones
       - Semáforo global para limitar concurrencia
       - Detección de 401/429 con mensajes específicos
    
    4. Optimizaciones:
       - Caché de búsquedas para evitar peticiones duplicadas
       - Sesiones HTTP reutilizables
       - Búsquedas concurrentes con límite de semáforo
    
    5. Sistema Hunter Recovery:
       - Búsqueda con fallback a queries alternativos
       - Matching fuzzy con umbrales adaptativos
       - Selección inteligente de mejor resultado

   Constantes:
       - NETWORK_CONCURRENCY: Límite global de peticiones concurrentes (2)
       - RATE_LIMIT_BACKOFF_STEPS: Compatibilidad del contrato de backoff (10)

   Estructura:
       - Clientes compuestos por plataforma: ``services/platforms/{youtube,apple,spotify}.py``
         (``YouTubeClient``, ``AppleClient``, ``SpotifyClient``); aquí queda la
         fachada unificada, el estado compartido, la caché y el despacho.

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import asyncio
from collections import UserDict
from functools import partial
import json
import os
from threading import Lock
from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    import httpx

from core.cache import SingleFlight, make_cache_key, make_search_flight_key
from core.library_models import PlaylistSummary
from core.models import PlaylistMeta, SearchResult, Track
from core.platform import shared_httpx_verify
from core.config import (
    NETWORK_CONCURRENCY as CFG_NETWORK_CONCURRENCY,
    RATE_LIMIT_BACKOFF_STEPS as CFG_RATE_LIMIT_BACKOFF_STEPS,
    SEARCH_CACHE_FLUSH_EVERY,
)
from engine.match import demote_if_different
from engine.normalizer import (
    apple_playlist_storefront,
    build_search_variants,
    clean_metadata,
    normalize_playlist_id,
)
from services.authentication import (
    SEARCH_CACHE_JSON as AUTH_SEARCH_CACHE_JSON,
    TRANSFER_HISTORY_JSONL,
    ensure_config_dir,
    load_runtime_env,
)
from services.circuit_breaker import CircuitBreaker
from services import playlist_cache
from services.sync_identity import AccountVerifier, account_id_for
from services.platforms._common import GLOBAL_API_SEMAPHORE

SEARCH_CACHE_JSON = str(AUTH_SEARCH_CACHE_JSON)
load_runtime_env()

# Constantes de red — single source: core/config.py
NETWORK_CONCURRENCY = CFG_NETWORK_CONCURRENCY
RATE_LIMIT_BACKOFF_STEPS = CFG_RATE_LIMIT_BACKOFF_STEPS


def _client_prop(platform: str, client_attr: str, field_name: str, default: Any = "") -> property:
    """Delega propiedades de autenticación/sesión al cliente compuesto sin instanciarlo al leer."""
    def _getter(self):
        clients = getattr(self, "_clients", None)
        if clients is not None and isinstance(getattr(clients, "data", None), dict):
            client = clients.data.get(platform)
            if client is None:
                if field_name == "auth_error":
                    return getattr(self, "_unconfigured_auth_errors", {}).get(platform, default)
                return default
            return getattr(client, field_name)
        return getattr(getattr(self, client_attr), field_name)

    def _setter(self, value) -> None:
        if field_name == "auth_error":
            getattr(self, "_unconfigured_auth_errors", {}).pop(platform, None)
        setattr(getattr(self, client_attr), field_name, value)

    return property(_getter, _setter)


def _platform_client(platform: str) -> property:
    return property(
        lambda self: self._require_client(platform),
        lambda self, client: self._clients.__setitem__(platform, client),
    )


class _PlatformClients(UserDict):
    """Conserva las claves de plataforma y crea cada cliente al consultarlo."""

    def __init__(self, http_session_provider: Callable[[], Any]):
        super().__init__({"YouTube Music": None, "Apple Music": None, "Spotify": None})
        self._http_session_provider = http_session_provider
        self._lock = Lock()

    def __getitem__(self, platform: str):
        with self._lock:
            client = self.data[platform]
            if client is None:
                client = self.data[platform] = self._create(platform)
            return client

    def _create(self, platform: str):
        if platform == "YouTube Music":
            from services.platforms.youtube import YouTubeClient

            return YouTubeClient()
        if platform == "Apple Music":
            from services.platforms.apple import AppleClient

            return AppleClient(self._http_session_provider())
        if platform == "Spotify":
            from services.platforms.spotify import SpotifyClient

            return SpotifyClient(self._http_session_provider())
        raise KeyError(platform)

    def cleanup(self) -> None:
        with self._lock:
            for client in self.data.values():
                if client is not None:
                    client.cleanup()


class MusicApiService:
    """
    Fachada unificada asíncrona sobre APIs de plataformas de streaming.

    Compone ``YouTubeClient``, ``AppleClient`` y ``SpotifyClient``, ocultando las
    diferencias de sus APIs y manejando circuit breakers, caché y límites de
    red de forma unificada.
    """

    _youtube = _platform_client("YouTube Music")
    _apple = _platform_client("Apple Music")
    _spotify = _platform_client("Spotify")

    youtube_auth_error = _client_prop("YouTube Music", "_youtube", "auth_error", "")
    apple_auth_error = _client_prop("Apple Music", "_apple", "auth_error", "")
    spotify_auth_error = _client_prop("Spotify", "_spotify", "auth_error", "")
    youtube_session_source = _client_prop("YouTube Music", "_youtube", "session_source", "")
    apple_session_source = _client_prop("Apple Music", "_apple", "session_source", "")
    spotify_session_source = _client_prop("Spotify", "_spotify", "session_source", "")
    youtube_preferred_source = _client_prop("YouTube Music", "_youtube", "preferred_source", None)
    apple_preferred_source = _client_prop("Apple Music", "_apple", "preferred_source", None)
    spotify_preferred_source = _client_prop("Spotify", "_spotify", "preferred_source", None)

    def __init__(self, circuit_breakers: dict[str, CircuitBreaker]):
        """Inicializa la fachada con circuit breakers y clientes por plataforma."""
        ensure_config_dir()
        self._cb = circuit_breakers
        self._search_cache: dict[str, SearchResult] = self._load_search_cache()
        self._search_flights = SingleFlight()
        self._search_cache_dirty: int = 0
        self._shutdown_cleaned: bool = False
        # Claves (platform, cache_id) cuyo caché se está refrescando en
        # segundo plano; evita lanzar dos refrescos de la misma playlist.
        self._playlist_refreshing: set[tuple[str, str]] = set()
        self._details_lock = Lock()
        self._details = {}
        self._playlist_refresh_tasks: set[asyncio.Task] = set()
        self.auth_manager = None

        self._am_ua = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0"
        )
        self._http_session_lock = Lock()
        self._http_session_obj: Any = None
        self._clients = _PlatformClients(self._get_http_session)
        self._unconfigured_auth_errors: dict[str, str] = {}
        self._library_identity = AccountVerifier(self)
        self._library_accounts = {}

    def _get_http_session(self):
        sess = self._http_session_obj
        if sess is not None:
            return sess
        with self._http_session_lock:
            if self._http_session_obj is None:
                import httpx

                self._http_session_obj = httpx.Client(
                    headers={"User-Agent": self._am_ua},
                    timeout=10.0,
                    follow_redirects=True,
                    verify=shared_httpx_verify(),
                )
            return self._http_session_obj

    @property
    def _http_session(self):
        return self._get_http_session()

    @_http_session.setter
    def _http_session(self, value) -> None:
        self._http_session_obj = value

    def _require_client(self, platform: str):
        client = self._clients.get(platform)
        if client is None:
            raise ValueError(f"Unknown platform: {platform}")
        return client

    def _cleanup_sessions(self) -> None:
        if getattr(self, "_shutdown_cleaned", False):
            return
        self._shutdown_cleaned = True
        sess = self._http_session_obj
        if sess is not None:
            try:
                sess.close()
            except OSError:
                pass
        for task in list(self._playlist_refresh_tasks):
            if not task.done():
                task.cancel()
        self._playlist_refresh_tasks.clear()
        self._clients.cleanup()
        with self._details_lock:
            self._details.clear()

    def cleanup_sessions(self) -> None:
        self._cleanup_sessions()

    def sign_out(self, platform: str) -> None:
        """Cierra la sesión en memoria de ``platform`` sin instanciar clientes nuevos."""
        client = self._clients.data.get(platform)
        if client is not None:
            if callable(getattr(client, "cleanup", None)):
                client.cleanup()
            else:
                for attr in ("_ytm", "_sp_login", "_sp_cfg", "_sp_base", "_sp_song"):
                    if hasattr(client, attr):
                        setattr(client, attr, None)
                for attr in ("_am_headers", "_am_public_headers"):
                    if hasattr(client, attr):
                        setattr(client, attr, {})
            if hasattr(client, "session_source"):
                client.session_source = ""
            if hasattr(client, "auth_error"):
                client.auth_error = ""
        if platform == "Apple Music":
            for hdr in ("Authorization", "media-user-token", "x-apple-music-user-token"):
                self._http_session.headers.pop(hdr, None)
        self._library_accounts.pop(platform, None)
        self._unconfigured_auth_errors.pop(platform, None)
        with self._details_lock:
            for key in [k for k in self._details if k[0] == platform]:
                self._details.pop(key, None)

    async def init_youtube(self, creds: Optional[dict] = None) -> bool:
        """Inicializa y valida el cliente de YouTube Music."""
        if creds is not None:
            from services import settings_store

            settings_store.set_platform_signed_out("YouTube Music", False)
        if creds is None:
            from core.platform import is_android
            from services import browser_session
            from services.authentication import missing_session_error

            if is_android() and not any(browser_session.youtube_candidates(None)):
                if self._clients.data.get("YouTube Music") is not None:
                    return await self._clients.data["YouTube Music"].init(None)
                eff = browser_session.effective_preferred_source(None, "YouTube Music")
                self._unconfigured_auth_errors["YouTube Music"] = missing_session_error(
                    eff, "config/browser.json", browser_session.browser_diagnostic_note(eff)
                )
                return False
        self._unconfigured_auth_errors.pop("YouTube Music", None)
        client = await asyncio.to_thread(getattr, self, "_youtube")
        return await client.init(creds)

    async def init_apple(self, creds: Optional[dict] = None) -> bool:
        """Inicializa y valida el cliente de Apple Music."""
        if creds is not None:
            from services import settings_store

            settings_store.set_platform_signed_out("Apple Music", False)
        if creds is None:
            from core.platform import is_android
            from services import browser_session
            from services.authentication import missing_session_error

            if is_android() and not any(browser_session.apple_candidates(None)):
                if self._clients.data.get("Apple Music") is not None:
                    return await self._clients.data["Apple Music"].init(None)
                eff = browser_session.effective_preferred_source(None, "Apple Music")
                self._unconfigured_auth_errors["Apple Music"] = missing_session_error(
                    eff, "config/.env", browser_session.browser_diagnostic_note(eff)
                )
                return False
        self._unconfigured_auth_errors.pop("Apple Music", None)
        client = await asyncio.to_thread(getattr, self, "_apple")
        return await client.init(creds)

    async def init_spotify(self, creds: Optional[dict] = None) -> bool:
        """Inicializa y valida el cliente de Spotify."""
        if creds is not None:
            from services import settings_store

            settings_store.set_platform_signed_out("Spotify", False)
        if creds is None:
            from core.platform import is_android
            from services import browser_session
            from services.authentication import missing_session_error

            if is_android() and not any(browser_session.spotify_candidates(None)):
                if self._clients.data.get("Spotify") is not None:
                    return await self._clients.data["Spotify"].init(None)
                eff = browser_session.effective_preferred_source(None, "Spotify")
                self._unconfigured_auth_errors["Spotify"] = missing_session_error(
                    eff, "config/spotify_cookies.json", browser_session.browser_diagnostic_note(eff)
                )
                return False
        self._unconfigured_auth_errors.pop("Spotify", None)
        client = await asyncio.to_thread(getattr, self, "_spotify")
        return await client.init(creds)

    async def search_by_isrcs(self, isrcs: list[str]) -> dict[str, SearchResult]:
        """Resuelve lotes de ISRCs en Apple Music."""
        client = await asyncio.to_thread(getattr, self, "_apple")
        return await client.search_by_isrcs(isrcs)

    @property
    def search_cache(self) -> dict:
        return self._search_cache

    def _load_search_cache(self) -> dict:
        """
        Carga la caché de búsquedas persistida en disco.

        Permite reanudar una transferencia interrumpida (por 429, cierre
        de la app, etc.) sin re-buscar canciones ya resueltas.
        """
        try:
            with open(SEARCH_CACHE_JSON, encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:  # pylint: disable=broad-exception-caught
            return {}
        cache: dict[str, SearchResult] = {}
        manual = None
        for key, val in raw.items():
            # v2 de YouTube Music: solo sobreviven las elecciones manuales.
            if key.startswith("v2:YouTube Music|||"):
                if manual is None:
                    manual = self._manual_youtube_resolutions()
                _, name, artist, *_rest = key.split("|||")
                track_id = val.get("track_id") if isinstance(val, dict) else val
                if (name, artist, track_id) not in manual:
                    continue
                key = "v3:" + key[3:]
            if isinstance(val, dict):
                cache[key] = SearchResult(
                    track_id=val.get("track_id"),
                    needs_review=bool(val.get("needs_review", False)),
                    low_confidence=bool(val.get("low_confidence", False)),
                    isrc=val.get("isrc"),
                )
            elif isinstance(val, str):  # Legacy: solo track_id
                cache[key] = SearchResult(val, False)
        return cache

    @staticmethod
    def _manual_youtube_resolutions() -> set[tuple[str, str, str]]:
        """(título, artista, id) elegidos a mano, según el historial."""
        found: set[tuple[str, str, str]] = set()
        try:
            with open(TRANSFER_HISTORY_JSONL, encoding="utf-8") as f:
                for line in f:
                    try:
                        row = json.loads(line)
                        if row["type"] == "resolution" and row["destination"] == "YouTube Music":
                            found.add((
                                row["original"]["name"].strip().casefold(),
                                row["original"]["artist"].strip().casefold(),
                                row["alternative"]["id"],
                            ))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
        except OSError:
            pass
        return found

    def remember_resolution(
        self, name: str, artist: str, destination: str,
        track_id: str, *, isrc: str | None = None, source: Track | None = None,
    ) -> None:
        """Fija una resolución manual como acierto para próximas transferencias.

        Evita que una canción resuelta desde el reporte vuelva a aparecer como
        ``needs_review`` en la siguiente ejecución por culpa de la caché.
        """
        if not track_id:
            return
        self._search_cache[make_cache_key(name, artist, destination, source=source)] = SearchResult(
            track_id=track_id,
            needs_review=False,
            low_confidence=False,
            isrc=isrc,
        )
        self.save_search_cache()

    def mark_search_cache_dirty(self) -> None:
        """
        Marca la caché como modificada y persiste cada N entradas.

        Evita reescribir ``search_cache.json`` completo tras cada pista.
        ``transfer_playlist`` fuerza el flush al terminar para no perder
        progreso si la app se cierra antes de alcanzar el umbral.
        """
        self._search_cache_dirty += 1
        if self._search_cache_dirty >= SEARCH_CACHE_FLUSH_EVERY:
            self.save_search_cache()

    def clear_search_cache(self) -> bool:
        """Vacía la caché de búsquedas en memoria y borra el archivo en disco."""
        had_entries = bool(self._search_cache)
        self._search_cache.clear()
        self._search_cache_dirty = 0
        removed_file = False
        try:
            if SEARCH_CACHE_JSON.is_file():
                SEARCH_CACHE_JSON.unlink()
                removed_file = True
        except OSError:
            pass
        return had_entries or removed_file

    def save_search_cache(self) -> None:
        """
        Persiste la caché de búsquedas a disco (config/search_cache.json).

        Se invoca por lotes durante la transferencia y al cerrarla para que
        el progreso sobreviva reinicios y la transferencia sea reanudable.
        """
        try:
            payload = {
                key: {
                    "track_id":         val.track_id,
                    "needs_review":     bool(val.needs_review),
                    "low_confidence":   bool(val.low_confidence),
                    "isrc":             val.isrc,
                }
                for key, val in self._search_cache.items()
                if isinstance(val, SearchResult)
            }
            tmp = f"{SEARCH_CACHE_JSON}.tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False)
            os.replace(tmp, SEARCH_CACHE_JSON)
            self._search_cache_dirty = 0
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    # ── YouTube Music Auth ─────────────────────────────────────────────

    # ── Apple Music Auth ───────────────────────────────────────────────

    # ── Spotify Auth ───────────────────────────────────────────────────

    # ── Playlist Fetching ──────────────────────────────────────────────

    def library_session_marker(self, platform: str):
        """Referencia de sesión activa sin instanciar clientes que aún no se han inicializado."""
        client = self._clients.data.get(platform)
        return getattr(client, "library_session", None) if client is not None else None

    def has_library_session(self, platform: str) -> bool:
        client = self._clients.data.get(platform)
        return bool(getattr(client, "_sp_login", None) or getattr(client, "_ytm", None)
                    or getattr(client, "_am_headers", None))

    def known_library_account(self, platform: str) -> str:
        marker, account_ref = self._library_accounts.get(platform, (None, ""))
        return account_ref if marker is self.library_session_marker(platform) else ""

    async def library_account(self, platform: str) -> str:
        """Identifica la partición local de la sesión actual."""
        marker = self.library_session_marker(platform)
        known = self.known_library_account(platform)
        if known:
            return known
        if platform == "Apple Music":
            # Apple no expone un ID de cuenta aquí; rotar el token separa las copias.
            token = self._apple._am_headers.get("media-user-token")
            account_ref = account_id_for("Apple Music/library", token) if token else None
        else:
            account_ref = await self._library_identity.account_for(platform)
        if account_ref and marker is self.library_session_marker(platform):
            self._library_accounts[platform] = (marker, account_ref)
            return account_ref
        return ""

    async def owns_library_playlist(self, platform: str, playlist_id: str) -> bool:
        """Acredita la cuenta por posesión de la lista cuando la sesión no da un ID estable."""
        if platform != "Apple Music" or self.apple_auth_error:
            return False
        async with GLOBAL_API_SEMAPHORE:
            return await asyncio.to_thread(self._apple.owns_library_playlist, playlist_id)

    def session_details(self):
        """Solo lecturas completas de red. El caché de disco no identifica al propietario."""
        with self._details_lock:
            return {
                key: tracks for key, (marker, _meta, tracks) in self._details.items()
                if marker is getattr(self._clients.get(key[0]), "library_session", None)
            }

    def _remember_detail(self, key, marker, meta, tracks):
        if marker is None:
            return
        with self._details_lock:
            if marker is not getattr(self._clients.get(key[0]), "library_session", None):
                return
            self._details.pop(key, None)
            if meta.read_complete is not True or meta.from_stale_cache or meta.source_total != len(tracks):
                return
            # Conservar referencias acotadas en RAM, sin copiar audio o credenciales.
            self._details[key] = (marker, meta, tuple(tracks))
            while sum(len(rows) for _, _, rows in self._details.values()) > 20_000 or len(self._details) > 100:
                self._details.pop(next(iter(self._details)))

    def _fast_library_account(self, platform: str) -> str:
        """Cuenta local conocida sin llamadas de red (reutilizable para caché de Biblioteca)."""
        account = self.known_library_account(platform)
        if account:
            return account
        if platform == "Apple Music":
            client = self._clients.data.get("Apple Music")
            headers = getattr(client, "_am_headers", None) or {}
            token = headers.get("media-user-token")
            if token:
                return account_id_for("Apple Music/library", token)
        return ""

    async def fetch_playlist(
        self,
        platform: str,
        playlist_id: str,
        progress_cb: Optional[Callable[[int, int, str], None]] = None,
        use_cache: bool = True,
        *,
        persist_cache: bool = True,
    ) -> tuple[PlaylistMeta, list[Track]]:
        """
        Carga una playlist de plataforma usando el caché en disco.

        Con ``use_cache``: una entrada fresca se devuelve sin red; una vencida
        se devuelve al instante y se refresca en segundo plano; si la red falla
        se conserva la copia anterior. ``use_cache=False`` fuerza la descarga
        (sincronización de Biblioteca) y actualiza la copia en disco.
        Una URL de catálogo de Apple Music identifica también el país.
        """
        client = await asyncio.to_thread(self._require_client, platform)
        storefront = apple_playlist_storefront(playlist_id) if platform == "Apple Music" else None
        playlist_id = normalize_playlist_id(platform, playlist_id)
        if not playlist_id:
            raise ValueError("Playlist sin identificador")
        if platform == "Spotify" and playlist_id == "collection:tracks":
            persist_cache = False
        fetch = partial(client.fetch_playlist, playlist_id)
        cache_id = playlist_id
        if storefront and not playlist_id.startswith("p."):
            fetch = partial(client.fetch_playlist, playlist_id, storefront=storefront)
            cache_id = f"{storefront}:{playlist_id}"
        if use_cache and persist_cache:
            from services import settings_store as _ss

            allow_disk_cache = not _ss.is_platform_signed_out(platform)
            if platform == "Apple Music" and playlist_id.startswith("p.") and not getattr(client, "_am_headers", None):
                allow_disk_cache = False
            # 1) Copia en memoria de la sesión actual (0 ms, sin disco ni red).
            marker = getattr(client, "library_session", None)
            with self._details_lock:
                mem = self._details.get((platform, cache_id))
            if allow_disk_cache and mem is not None and marker is not None and mem[0] is marker:
                return mem[1], list(mem[2])
            # 2) Caché general de playlists (leído fuera del loop UI).
            cached = (
                await asyncio.to_thread(playlist_cache.load, platform, cache_id)
                if allow_disk_cache
                else None
            )
            # 3) Si falta, reutilizar la copia ya sincronizada por Biblioteca de la cuenta activa.
            if allow_disk_cache and cached is None:
                account = self._fast_library_account(platform)
                if account:
                    cached = await asyncio.to_thread(
                        playlist_cache.load, platform, cache_id, account_ref=account
                    )
            if cached is not None:
                is_fresh = cached.is_fresh()
                cached.meta.from_stale_cache = not is_fresh
                if not is_fresh:
                    self._schedule_playlist_refresh(platform, cache_id, fetch)
                return cached.meta, cached.tracks
        # El breaker protege llamadas de red: una copia en disco se sirve
        # aunque la plataforma esté en cooldown.
        self._cb[platform].check_or_raise()
        marker = getattr(client, "library_session", None)
        meta, tracks = await asyncio.to_thread(fetch, progress_cb)
        self._remember_detail((platform, cache_id), marker, meta, tracks)
        if persist_cache:
            await asyncio.to_thread(playlist_cache.save, platform, cache_id, meta, tracks)
        return meta, tracks

    def _schedule_playlist_refresh(self, platform: str, cache_id: str, fetch: Callable) -> None:
        """Refresca en segundo plano una entrada vencida del caché de playlists."""
        key = (platform, cache_id)
        if key in self._playlist_refreshing:
            return
        self._playlist_refreshing.add(key)
        task = asyncio.create_task(
            self._refresh_playlist_cache(platform, cache_id, fetch)
        )
        self._playlist_refresh_tasks.add(task)

        def _done(t: asyncio.Task, k: tuple[str, str] = key) -> None:
            self._playlist_refreshing.discard(k)
            self._playlist_refresh_tasks.discard(t)

        task.add_done_callback(_done)

    async def _refresh_playlist_cache(self, platform: str, cache_id: str, fetch: Callable) -> None:
        """Descarga y guarda la playlist sin propagar errores al llamador."""
        try:
            self._cb[platform].check_or_raise()
            marker = getattr(self._clients.get(platform), "library_session", None)
            meta, tracks = await asyncio.to_thread(fetch, None)
            self._remember_detail((platform, cache_id), marker, meta, tracks)
            await asyncio.to_thread(
                playlist_cache.save, platform, cache_id, meta, tracks
            )
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    # ── Biblioteca: listado de playlists (solo metadatos) ───────────────

    async def list_library_playlists(self, platform: str) -> list[PlaylistSummary]:
        client = await asyncio.to_thread(self._require_client, platform)
        self._cb[platform].check_or_raise()
        return await asyncio.to_thread(client.list_library)

    # ── Search ─────────────────────────────────────────────────────────

    async def search_track(
        self,
        platform: str,
        name: str,
        artist: str,
        local_duration_s: Optional[int] = None,
        local_duration_ms: int = 0,
        local_is_explicit: bool = False,
        local_isrc: str | None = None,
    ) -> SearchResult:
        client = await asyncio.to_thread(self._clients.get, platform)
        if client is None:
            return SearchResult(None, False)
        ct, ca = clean_metadata(name, artist)
        self._cb[platform].check_or_raise()
        return await client.search_track(
            ct,
            ca,
            name,
            artist,
            local_duration_s=local_duration_s,
            local_duration_ms=local_duration_ms,
            local_is_explicit=local_is_explicit,
            local_isrc=local_isrc,
        )

    CATALOG_KINDS = frozenset({"songs", "albums", "artists"})

    @staticmethod
    def _normalize_catalog_id(platform: str, raw_id: str, entity: str) -> str:
        val = (raw_id or "").strip()
        if not val:
            return ""
        if platform == "Spotify":
            marker = f":{entity}:"
            if marker in val:
                val = val.split(marker, 1)[1]
            slash_marker = f"/{entity}/"
            if slash_marker in val:
                val = val.split(slash_marker, 1)[1]
            return val.split("?", 1)[0].split("#", 1)[0].strip().strip("/")
        if platform == "Apple Music":
            slash_marker = f"/{entity}/"
            if slash_marker in val:
                val = val.split(slash_marker, 1)[1]
                val = val.split("?", 1)[0].split("#", 1)[0].strip("/")
                if "/" in val:
                    val = val.rsplit("/", 1)[-1]
            return val
        if platform == "YouTube Music":
            if entity == "album" and "list=" in val:
                return val.split("list=", 1)[1].split("&", 1)[0].split("#", 1)[0].strip()
            for prefix in ("/browse/", "/channel/"):
                if prefix in val:
                    val = val.split(prefix, 1)[1]
                    break
            return val.split("?", 1)[0].split("#", 1)[0].strip().strip("/")
        return val

    async def search_catalog(
        self,
        platform: str,
        query: str,
        *,
        kind: str = "songs",
        limit: int = 20,
    ) -> list[dict]:
        """Busca canciones, álbumes o artistas en el catálogo de ``platform``."""
        client = await asyncio.to_thread(self._require_client, platform)
        kind_norm = (kind or "").strip().lower()
        if kind_norm not in self.CATALOG_KINDS:
            raise ValueError(f"Unsupported catalog kind: {kind}")
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("limit must be a positive integer")
        query = (query or "").strip()
        if not query:
            return []
        self._cb[platform].check_or_raise()
        capped = min(limit, 50)
        await asyncio.to_thread(client.ensure_ready)
        async with GLOBAL_API_SEMAPHORE:
            return await asyncio.to_thread(client.search_catalog, query, kind_norm, capped)

    async def fetch_album_tracks(
        self,
        platform: str,
        album_id: str,
    ) -> tuple[PlaylistMeta, list[Track]]:
        """Carga los metadatos y pistas de un álbum desde ``platform``."""
        client = await asyncio.to_thread(self._require_client, platform)
        self._cb[platform].check_or_raise()
        normalized = self._normalize_catalog_id(platform, album_id, "album")
        if not normalized:
            raise ValueError("Álbum sin identificador")
        async with GLOBAL_API_SEMAPHORE:
            return await asyncio.to_thread(client.fetch_album, normalized)

    async def fetch_artist_overview(self, platform: str, artist_id: str) -> dict:
        """Carga perfil, canciones destacadas y álbumes de un artista."""
        client = await asyncio.to_thread(self._require_client, platform)
        self._cb[platform].check_or_raise()
        normalized = self._normalize_catalog_id(platform, artist_id, "artist")
        if not normalized:
            raise ValueError("Artista sin identificador")
        async with GLOBAL_API_SEMAPHORE:
            return await asyncio.to_thread(client.fetch_artist, normalized)

    async def search_candidates(self, platform: str, query: str,
                                limit: int = 5) -> list[Track]:
        """Devuelve hasta ``limit`` resultados crudos para elegir a mano."""
        query = (query or "").strip()
        if not query:
            return []
        client = await asyncio.to_thread(self._clients.get, platform)
        if client is None:
            return []
        self._cb[platform].check_or_raise()
        await asyncio.to_thread(client.ensure_ready)
        async with GLOBAL_API_SEMAPHORE:
            return await asyncio.to_thread(client.search_candidates, query, limit)

    @staticmethod
    def _search_result_rank(result: SearchResult) -> int:
        """Calidad relativa de un resultado: 0 nada, 1 revisión, 2 baja, 3 alta."""
        if not result.track_id:
            return 0
        if result.needs_review:
            return 1
        if result.low_confidence:
            return 2
        return 3

    async def search_with_fallback(
        self,
        platform: str,
        name: str,
        artist: str,
        local_duration_s: Optional[int] = None,
        local_duration_ms: int = 0,
        local_is_explicit: bool = False,
        local_isrc: str | None = None,
    ) -> SearchResult:
        """Busca una pista probando variantes, sin duplicar búsquedas en vuelo.

        La clave de singleflight incluye plataforma, metadatos originales,
        duración, explicit e ISRC. Si otra tarea ya está buscando la misma
        identidad, comparte su resultado en lugar de consumir cuota extra.
        """
        if local_duration_s is None and local_duration_ms:
            # La sincronización solo da milisegundos; YouTube y Apple filtran por segundos.
            local_duration_s = local_duration_ms // 1000
        flight_key = make_search_flight_key(
            platform,
            name,
            artist,
            duration_s=local_duration_s,
            duration_ms=local_duration_ms,
            is_explicit=local_is_explicit,
            isrc=local_isrc,
        )
        return await self._search_flights.run(
            flight_key,
            lambda: self._search_with_variants(
                platform,
                name,
                artist,
                local_duration_s,
                local_duration_ms,
                local_is_explicit,
                local_isrc,
            ),
        )

    async def _search_with_variants(
        self,
        platform: str,
        name: str,
        artist: str,
        local_duration_s: Optional[int],
        local_duration_ms: int,
        local_is_explicit: bool,
        local_isrc: str | None,
    ) -> SearchResult:
        """Prueba variantes y conserva el mejor resultado disponible.

        Solo sigue probando mientras no haya match o el match requiera
        revisión; un resultado de baja confianza se considera aceptable,
        igual que antes, para no multiplicar búsquedas sin necesidad.
        """
        best = SearchResult(None, False)
        best_rank = 0
        for t_pass, a_pass in build_search_variants(name, artist):
            result = await self.search_track(
                platform, t_pass, a_pass, local_duration_s,
                local_duration_ms=local_duration_ms,
                local_is_explicit=local_is_explicit,
                local_isrc=local_isrc,
            )
            if result.found:
                # La variante buscada puede ir sin artista o sin «(Live)»: decide la original.
                demote_if_different(result, name, artist, *result.found[:2], local_duration_s, result.found[2])
            rank = self._search_result_rank(result)
            if rank > best_rank:
                best = result
                best_rank = rank
            # Un degradado por identidad antes se aceptaba: en Apple (cuota
            # limitada) no abre variantes que entonces no se pedían.
            if best_rank >= 2 or (platform == "Apple Music" and result.demoted):
                break
        return best

    # ── YouTube Music Hunter ───────────────────────────────────────────

    # ── Apple Music Hunter ─────────────────────────────────────────────

    # ── Spotify Hunter ─────────────────────────────────────────────────

    # ── Playlist Creation ──────────────────────────────────────────────

    async def create_playlist(self, platform: str, title: str, track_ids: list[str],
                              description: str = "", *,
                              on_created: Callable[[str], None] | None = None,
                              privacy_status: str | None = None,
                              ) -> tuple[bool, str, int, list[str]]:
        client = await asyncio.to_thread(self._clients.get, platform)
        if client is None:
            return False, "Platform not supported", 0, []
        self._cb[platform].check_or_raise()
        options: dict[str, Any] = {}
        if on_created:
            options["on_created"] = on_created
        if privacy_status and platform == "YouTube Music":
            options["privacy_status"] = privacy_status
        return await asyncio.to_thread(client.create_playlist, title, track_ids, description, **options)

    async def _invalidate_library_copy(self, platform: str, playlist_id: str) -> None:
        """Tras escribir, obliga a releer la playlist. Nunca interrumpe la escritura."""
        try:
            with self._details_lock:
                self._details.pop((platform, playlist_id), None)
            await asyncio.to_thread(playlist_cache.invalidate, platform, playlist_id)
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    async def add_track(self, platform: str, playlist_id: str,
                        track_id: str) -> tuple[bool, str]:
        """Inserta una sola canción en una playlist ya creada."""
        client = await asyncio.to_thread(self._clients.get, platform)
        if client is None:
            return False, "Platform not supported"
        self._cb[platform].check_or_raise()
        playlist_id = normalize_playlist_id(platform, playlist_id)
        if not playlist_id or not track_id:
            return False, "Playlist o canción sin identificador"
        try:
            return await asyncio.to_thread(client.add_track, playlist_id, track_id)
        finally:  # un fallo también puede dejar la escritura aplicada
            await self._invalidate_library_copy(platform, playlist_id)

    async def read_playlist_ids(self, platform: str, playlist_id: str) -> list[str]:
        """Lectura de conciliación sin caché, en el espacio de IDs de escritura."""
        if platform == "Apple Music":
            client = await asyncio.to_thread(self._require_client, platform)
            self._cb[platform].check_or_raise()
            async with GLOBAL_API_SEMAPHORE:
                return await asyncio.to_thread(client.playlist_ids, normalize_playlist_id(platform, playlist_id))
        _, tracks = await self.fetch_playlist(platform, playlist_id, use_cache=False)
        return [track.id for track in tracks]

    async def read_playlist_id_sets(self, platform: str, playlist_id: str) -> list[set[str]]:
        """Lectura de alias completos (biblioteca + catálogo) para verificar inserciones Apple."""
        if platform == "Apple Music":
            client = await asyncio.to_thread(self._require_client, platform)
            self._cb[platform].check_or_raise()
            async with GLOBAL_API_SEMAPHORE:
                return await asyncio.to_thread(client.playlist_id_sets, normalize_playlist_id(platform, playlist_id))
        ids = await self.read_playlist_ids(platform, playlist_id)
        return [{tid} for tid in ids]

    def sync_session(self, platform: str):
        client = self._require_client(platform)
        if platform == "Spotify":
            return client._sp_login
        if platform == "YouTube Music":
            return client._ytm
        return None

    async def add_verified_tracks(self, platform, playlist_id, ids, session):
        """Vincula el POST a la sesión comprobada antes de esperar el semáforo."""
        client = self._require_client(platform)
        self._cb[platform].check_or_raise()
        playlist_id = normalize_playlist_id(platform, playlist_id)
        if not playlist_id or not ids:
            raise ValueError("Destino o lote vacío")
        try:
            async with GLOBAL_API_SEMAPHORE:
                if session is None or self.sync_session(platform) is not session:
                    raise PermissionError("Cambió la sesión de sincronización")
                return await asyncio.to_thread(client.add_verified_tracks, playlist_id, ids, session)
        finally:
            await self._invalidate_library_copy(platform, playlist_id)

    async def add_tracks_to_playlist(
        self,
        platform: str,
        playlist_id: str,
        tracks: list[Track],
    ) -> int:
        """Inserta un lote de pistas en una playlist existente de ``platform``."""
        client = await asyncio.to_thread(self._require_client, platform)
        self._cb[platform].check_or_raise()
        playlist_id = normalize_playlist_id(platform, playlist_id)
        if not playlist_id:
            raise ValueError("Playlist sin identificador")
        if not tracks:
            return 0

        resolved_ids: list[str] = []
        cache_dirty = False
        for track in tracks:
            if track is None:
                continue
            tid = str(getattr(track, "id", "") or "").strip()
            if getattr(track, "platform", "") == platform and tid:
                resolved_ids.append(tid)
                continue
            cache_key = make_cache_key(track.name, track.artist, platform, source=track)
            cached = self._search_cache.get(cache_key)
            if cached and cached.track_id and not cached.needs_review and not cached.low_confidence:
                resolved_ids.append(cached.track_id)
                continue
            dur_ms = int(getattr(track, "duration_ms", 0) or 0)
            dur_s = (dur_ms // 1000) if dur_ms else None
            res = await self.search_with_fallback(
                platform,
                track.name,
                track.artist,
                local_duration_s=dur_s,
                local_duration_ms=dur_ms,
                local_is_explicit=bool(getattr(track, "is_explicit", False)),
                local_isrc=getattr(track, "isrc", None),
            )
            if res.track_id and not res.needs_review and not res.low_confidence:
                self._search_cache[cache_key] = res
                self.mark_search_cache_dirty()
                cache_dirty = True
                resolved_ids.append(res.track_id)

        if cache_dirty:
            self.save_search_cache()
        if not resolved_ids:
            return 0
        try:
            async with GLOBAL_API_SEMAPHORE:
                return await asyncio.to_thread(client.add_tracks, playlist_id, resolved_ids)
        finally:
            await self._invalidate_library_copy(platform, playlist_id)

    # ── Playlist Deletion (reemplazar) §11 ───────────────────────────────
    async def delete_playlist(self, platform: str, playlist_id: str) -> tuple[bool, str]:
        client = await asyncio.to_thread(self._clients.get, platform)
        if client is None:
            return False, "Platform not supported"
        self._cb[platform].check_or_raise()
        playlist_id = normalize_playlist_id(platform, playlist_id)
        if not playlist_id:
            return False, "Playlist sin identificador"
        try:
            return await asyncio.to_thread(client.delete_playlist, playlist_id)
        finally:
            await self._invalidate_library_copy(platform, playlist_id)
