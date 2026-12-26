"""
services/covers.py — Resolución de portadas de álbum
════════════════════════════════════════════════════════════════════
Antes de este módulo la única portada disponible para una descarga era el
thumbnail del vídeo de YouTube: una miniatura 16:9 que no es artwork. Aquí se
resuelve la portada real de cada pista por álbum, no por canción: todas las
pistas de un mismo ``album_artist|album|año`` comparten una sola consulta.

Cadena de resolución, de más veraz a más genérica:

1. Portada incrustada o sidecar junto al archivo (ya leída por
   ``engine.parsers`` / ``engine.audio_metadata``); el llamador la pasa hecha.
2. ``Track.img_url`` de la plataforma de origen, **si no es de YouTube**:
   Apple Music y Spotify entregan carátula cuadrada del álbum.
3. ISRC en MusicBrainz + Cover Art Archive (preciso, exige ``Track.isrc``).
4. iTunes Search por artista + álbum.
5. Deezer por artista + álbum.
6. ``Track.img_url`` de YouTube (miniatura de vídeo: casi siempre 16:9 y,
   aun cuadrada, ilustra el vídeo y no el disco).
7. Thumbnail dejado por ``yt-dlp``, solo si el llamador lo permite.

El orden lo decide ``CoverResolver._steps_for``; una portada de YouTube nunca
se consulta antes que las carátulas de álbum.

Los proveedores se consultan serializados con su propio intervalo y con un
``CircuitBreaker`` **independiente** de ``AppState.cb``: un fallo de portadas no
debe aparecer como "rate limit" de una plataforma ni bloquear la transferencia.
Por eso el breaker vive aquí y se cancela explícitamente en ``app.py``.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Optional

import requests
from rapidfuzz import fuzz

from core.config import (
    COVER_ALBUM_MIN_RATIO,
    COVER_ARTIST_MIN_RATIO,
    COVER_DEEZER_INTERVAL,
    COVER_HTTP_TIMEOUT,
    COVER_ITUNES_INTERVAL,
    COVER_MAX_BYTES,
    COVER_MUSICBRAINZ_INTERVAL,
    COVER_RATE_LIMIT_COOLDOWN,
    COVER_USER_AGENT,
)
from core.models import Track
from core.platform import share_requests_tls
from engine.covers import (
    _GOOGLE_CDN_HOSTS, is_acceptable_cover, is_video_thumbnail_url,
    normalize_cover, probe_cover, upscale_cover_url,
)
from engine.audio_metadata import (
    SIDECAR_COVER_NAME, read_audio_metadata, read_cover, write_cover,
)
from engine.normalizer import _normalize_title
from engine.parsers import list_audio_files
from services import cover_cache
from services.circuit_breaker import CircuitBreaker

__all__ = [
    "CoverResolution",
    "CoverResolver",
    "RefreshReport",
    "album_key",
    "cover_breaker",
    "refresh_downloaded_covers",
    "tracks_from_files",
]

_ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
_DEEZER_SEARCH_URL = "https://api.deezer.com/search/album"
_DEEZER_ARTIST_SEARCH_URL = "https://api.deezer.com/search/artist"
_MUSICBRAINZ_RELEASE_URL = "https://musicbrainz.org/ws/2/release"
_COVERART_URL = "https://coverartarchive.org/release/{mbid}/front-500"

# Breaker propio del subsistema de portadas. Deliberadamente fuera de
# ``AppState.cb``: ``ui/shell/main_ui.py`` suscribe todos los breakers de ahí al
# banner "Rate limit en {platform}" y usa `any(cb.is_open)` como red bloqueada.
cover_breaker = CircuitBreaker("covers", default_cooldown=COVER_RATE_LIMIT_COOLDOWN)


@dataclass(frozen=True)
class CoverResolution:
    """Resultado de resolver una portada.

    Attributes:
        data: Bytes JPEG ya normalizados a cuadrado, o ``b""`` si no hubo.
        source: Origen que resolvió la portada ("" si ninguno).
    """

    data: bytes = b""
    source: str = ""

    def __bool__(self) -> bool:
        return bool(self.data)


_ARTIST_NEGATIVE_CACHE: dict[str, float] = {}
_ARTIST_NEGATIVE_TTL_S = 3600.0
_ARTIST_RESOLVER_LOCK = threading.Lock()
_SHARED_ARTIST_RESOLVER: Optional["CoverResolver"] = None
_GENERIC_ARTIST_NAMES = frozenset({
    "unknown",
    "unknown artist",
    "desconocido",
    "artista desconocido",
    "various",
    "various artists",
    "varios",
    "varios artistas",
    "local",
    "archivo local",
    "local file",
})
_DEEZER_PLACEHOLDER_MARKERS = (
    "/artist//",
    "d41d8cd98f00b204e9800998ecf8427e",
    "default",
    "placeholder",
)


def _parse_subscriber_count(raw: object) -> int | None:
    """Convierte cadenas tipo '1.2M subscribers' / '45 K' en entero aproximado."""
    txt = str(raw or "").strip().lower().replace(",", ".")
    if not txt:
        return None
    m = re.search(r"(\d+(?:\.\d+)?)\s*([kmb])?", txt)
    if not m:
        return None
    val = float(m.group(1))
    mult = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}.get(m.group(2) or "", 1)
    return int(val * mult)


def artist_key(artist_name: str) -> str:
    """Clave canónica estable para la caché de fotos de perfil de artista."""
    norm = _norm(artist_name)
    if not norm or norm in _GENERIC_ARTIST_NAMES:
        return ""
    digest = hashlib.sha1(norm.encode("utf-8")).hexdigest()[:16]
    return f"{digest}:{norm}"


def cached_artist_photo_path(artist_name: str) -> Optional[Path]:
    """Devuelve la foto de artista si ya está en caché local (sin red)."""
    key = artist_key(artist_name)
    return cover_cache.get_artist_cover(key) if key else None


def resolve_artist_photo_path(artist_name: str) -> Optional[Path]:
    """Resuelve la foto de perfil de un artista (caché local primero, Deezer después).

    Bloqueante cuando requiere red: llamar desde ``asyncio.to_thread``.
    """
    global _SHARED_ARTIST_RESOLVER
    cached = cached_artist_photo_path(artist_name)
    if cached is not None:
        return cached
    with _ARTIST_RESOLVER_LOCK:
        if _SHARED_ARTIST_RESOLVER is None:
            _SHARED_ARTIST_RESOLVER = CoverResolver()
        resolver = _SHARED_ARTIST_RESOLVER
    return resolver.resolve_artist_photo(artist_name)


def album_key(track: Track) -> str:
    """Clave de caché por álbum: artista de álbum, álbum y año.

    Una pista sin álbum no puede compartir portada con otras, así que se usa
    una clave por pista (incluye el título) en lugar de agrupar todo lo vacío.
    """
    album = (track.album or "").strip()
    if not album:
        title = (track.name or track.id or "").strip().lower()
        return f"track:{track.platform}|{track.artist}|{title}" if title else ""
    artist = (track.album_artist or track.artist or "").strip()
    year = (track.release_date or "")[:4]
    raw = f"{artist}|{album}|{year}".lower()
    # El nombre del álbum puede traer caracteres que rompen un fichero/índice.
    digest = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
    return f"{digest}:{artist} - {album}".lower()


def _norm(text: str) -> str:
    """Normalización reutilizada de ``engine.normalizer`` (lower, sin ruido)."""
    return _normalize_title(text)


def _is_youtube_cover_url(url: str) -> bool:
    """``True`` si la URL es una miniatura de vídeo de YouTube.

    Cubre los dos casos, que son distintos:

    - ``i.ytimg.com`` / ``img.youtube.com``: fotograma 16:9 del vídeo. No es
      artwork y nunca debe adelantar a una carátula de álbum.
    - ``yt3.googleusercontent.com`` y ``ggpht.com``: CDN de Google. YouTube
      Music sirve ahí artwork 1:1 real, pero *también* miniaturas de vídeo, y
      la URL no lo distingue a simple vista. Tratarlas como sospechosas solo
      las pospone detrás de iTunes/Deezer; no las descarta.
    """
    if is_video_thumbnail_url(url):
        return True
    return any(host in url for host in _GOOGLE_CDN_HOSTS)


def _matches(track: Track, *, album: str, artist: str) -> bool:
    """Valida que el álbum del proveedor corresponda al ``Track``.

    Sin esta comprobación, buscar "The Wall" devuelve portadas de *otro* álbum
    homónimo y se incrusta artwork equivocado.
    """
    want_album = _norm(track.album)
    got_album = _norm(album)
    if want_album and got_album:
        if fuzz.token_sort_ratio(want_album, got_album) < COVER_ALBUM_MIN_RATIO:
            return False
    want_artist = _norm(track.album_artist or track.artist)
    got_artist = _norm(artist)
    if want_artist and got_artist:
        if fuzz.token_sort_ratio(want_artist, got_artist) < COVER_ARTIST_MIN_RATIO:
            return False
    return True


class CoverResolver:
    """Resuelve y cachea portadas por álbum.

    Args:
        session: ``requests.Session`` opcional a reutilizar.
        fetch: Callable ``(url) -> bytes`` opcional, inyectable para tests.
        get_json: Callable ``(url, params) -> dict`` opcional, inyectable para
            tests. Sin él, los proveedores se consultan por red.
    """

    def __init__(
        self,
        session: Optional[requests.Session] = None,
        fetch=None,
        get_json=None,
    ) -> None:
        self._session = session
        self._owns_session = session is None
        self._fetch = fetch
        self._get_json_hook = get_json
        self._last_call: dict[str, float] = {}
        self._album_memo: dict[str, CoverResolution] = {}
        # Contador de peticiones reales: el plan exige medirlo antes de
        # generalizar, porque con playlists heterogéneas se aproxima a una
        # petición por álbum distinto y no a las ~80 de 1.022 pistas.
        self.request_count: int = 0

    # ── red ────────────────────────────────────────────────────────────

    def _sess(self) -> requests.Session:
        if self._session is None:
            self._session = share_requests_tls(requests.Session())
            self._session.headers.update({"User-Agent": COVER_USER_AGENT})
        return self._session

    def _throttle(self, provider: str, interval: float) -> None:
        """Serializa las peticiones de un proveedor con su intervalo mínimo."""
        last = self._last_call.get(provider, 0.0)
        wait = interval - (time.monotonic() - last)
        if wait > 0:
            time.sleep(wait)
        self._last_call[provider] = time.monotonic()

    def _get_bytes(self, url: str, *, provider: str = "", interval: float = 0.0) -> bytes:
        """Descarga una imagen con tope de tamaño. Devuelve ``b""`` si falla."""
        if not url:
            return b""
        if self._fetch is not None:
            try:
                return self._fetch(url) or b""
            except Exception:
                return b""
        if interval:
            self._throttle(provider, interval)
        self.request_count += 1
        try:
            resp = self._sess().get(url, timeout=COVER_HTTP_TIMEOUT, stream=True)
            if resp.status_code == 429:
                self._last_net_error = True
                cover_breaker.trip(COVER_RATE_LIMIT_COOLDOWN)
                return b""
            if resp.status_code >= 400:
                self._last_net_error = True
                return b""
            total = 0
            chunks: list[bytes] = []
            for chunk in resp.iter_content(8192):
                if not chunk:
                    continue
                total += len(chunk)
                if total > COVER_MAX_BYTES:
                    return b""
                chunks.append(chunk)
            return b"".join(chunks)
        except Exception:
            self._last_net_error = True
            return b""

    def _get_json(self, url: str, *, provider: str, params: dict, interval: float) -> dict:
        """GET JSON con throttle por proveedor. Devuelve ``{}`` si falla."""
        if cover_breaker.is_open:
            self._last_net_error = True
            return {}
        if self._get_json_hook is not None:
            try:
                data = self._get_json_hook(url, params)
            except Exception:
                self._last_net_error = True
                return {}
            return data if isinstance(data, dict) else {}
        self._throttle(provider, interval)
        self.request_count += 1
        try:
            resp = self._sess().get(url, params=params, timeout=COVER_HTTP_TIMEOUT)
            if resp.status_code == 429:
                self._last_net_error = True
                cover_breaker.trip(COVER_RATE_LIMIT_COOLDOWN)
                return {}
            if resp.status_code >= 400:
                self._last_net_error = True
                return {}
            data = resp.json()
            return data if isinstance(data, dict) else {}
        except Exception:
            self._last_net_error = True
            return {}

    # ── proveedores ────────────────────────────────────────────────────

    def _from_itunes(self, track: Track) -> CoverResolution:
        query = " ".join(x for x in (track.album_artist or track.artist, track.album) if x)
        if not query:
            return CoverResolution()
        data = self._get_json(
            _ITUNES_SEARCH_URL,
            provider="itunes",
            params={"term": query, "media": "music", "entity": "album", "limit": 5},
            interval=COVER_ITUNES_INTERVAL,
        )
        for item in data.get("results") or []:
            if not isinstance(item, dict):
                continue
            if not _matches(
                track,
                album=str(item.get("collectionName") or ""),
                artist=str(item.get("artistName") or ""),
            ):
                continue
            raw_url = str(item.get("artworkUrl100") or "")
            if not raw_url:
                continue
            # iTunes entrega 100x100 por defecto; el sufijo se puede subir.
            big = raw_url.replace("100x100bb", "600x600bb")
            payload = self._get_bytes(big, provider="itunes", interval=COVER_ITUNES_INTERVAL)
            cover = normalize_cover(payload) if payload else b""
            if cover:
                return CoverResolution(cover, "itunes")
        return CoverResolution()

    def _from_deezer(self, track: Track) -> CoverResolution:
        query = " ".join(x for x in (track.album_artist or track.artist, track.album) if x)
        if not query:
            return CoverResolution()
        data = self._get_json(
            _DEEZER_SEARCH_URL,
            provider="deezer",
            params={"q": query, "limit": 5},
            interval=COVER_DEEZER_INTERVAL,
        )
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            artist = item.get("artist") or {}
            if not _matches(
                track,
                album=str(item.get("title") or ""),
                artist=str(artist.get("name") if isinstance(artist, dict) else ""),
            ):
                continue
            for key in ("cover_xl", "cover_big", "cover_medium"):
                raw_url = str(item.get(key) or "")
                if not raw_url:
                    continue
                payload = self._get_bytes(
                    raw_url, provider="deezer", interval=COVER_DEEZER_INTERVAL
                )
                cover = normalize_cover(payload) if payload else b""
                if cover:
                    return CoverResolution(cover, "deezer")
        return CoverResolution()

    def _from_deezer_artist(self, artist_name: str) -> CoverResolution:
        want = _norm(artist_name)
        if not want or want in _GENERIC_ARTIST_NAMES:
            return CoverResolution()
        data = self._get_json(
            _DEEZER_ARTIST_SEARCH_URL,
            provider="deezer",
            params={"q": artist_name, "limit": "8"},
            interval=COVER_DEEZER_INTERVAL,
        )
        candidates: list[tuple[int, str]] = []
        for item in data.get("data") or []:
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "").strip().lower()
            if item_type and item_type != "artist":
                continue
            got_name = str(item.get("name") or "")
            if not got_name or _norm(got_name) != want:
                continue
            fans = int(item.get("nb_fan") or 0)
            # Exigir coincidencia exacta normalizada y un mínimo de seguidores
            # para evitar perfiles fantasma o memes ajenos en Deezer.
            if fans < 50:
                continue
            raw_url = str(
                item.get("picture_big")
                or item.get("picture_xl")
                or item.get("picture_medium")
                or ""
            ).strip()
            low_url = raw_url.lower()
            if not raw_url or any(m in low_url for m in _DEEZER_PLACEHOLDER_MARKERS):
                continue
            candidates.append((fans, raw_url))
        # Priorizar el perfil canónico con más seguidores cuando hay homónimos.
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        for _fans, raw_url in candidates:
            payload = self._get_bytes(
                raw_url, provider="deezer", interval=COVER_DEEZER_INTERVAL
            )
            if payload:
                cover = normalize_cover(payload)
                if cover:
                    return CoverResolution(cover, "deezer_artist")
        return CoverResolution()

    def _from_ytmusic_artist(self, artist_name: str) -> CoverResolution:
        """Respaldo público sin credenciales vía catálogo de artistas de YouTube Music."""
        want = _norm(artist_name)
        if not want or want in _GENERIC_ARTIST_NAMES:
            return CoverResolution()
        try:
            from ytmusicapi import YTMusic
        except ImportError:
            return CoverResolution()
        self._throttle("ytmusic_artist", COVER_DEEZER_INTERVAL)
        try:
            items = YTMusic().search(artist_name, filter="artists", limit=5) or []
        except Exception:
            self._last_net_error = True
            return CoverResolution()
        candidates: list[tuple[int, str]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            res_type = str(item.get("resultType") or "").strip().lower()
            if res_type and res_type != "artist":
                continue
            browse_id = str(item.get("browseId") or "").strip()
            if browse_id and not browse_id.startswith("UC"):
                continue
            got_name = str(item.get("artist") or item.get("name") or "").strip()
            if not got_name or _norm(got_name) != want:
                continue
            subs = _parse_subscriber_count(item.get("subscribers"))
            if subs is not None and subs < 200:
                continue
            thumbs = item.get("thumbnails") or []
            if not isinstance(thumbs, list) or not thumbs:
                continue
            best = max(
                (th for th in thumbs if isinstance(th, dict) and th.get("url")),
                key=lambda th: int(th.get("width") or 0) * int(th.get("height") or 0),
                default=None,
            )
            raw_url = str((best or {}).get("url") or "").strip()
            low_url = raw_url.lower()
            if (
                not raw_url
                or is_video_thumbnail_url(raw_url)
                or "default" in low_url
                or "placeholder" in low_url
            ):
                continue
            # Pedir tamaño cuadrado razonable si es URL de Google/YT (lh3.googleusercontent.com)
            raw_url = re.sub(r"=w\d+-h\d+[^=]*$", "=w544-h544-l90-rj", raw_url)
            candidates.append((subs if subs is not None else 0, raw_url))
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        for _subs, raw_url in candidates:
            payload = self._get_bytes(raw_url, provider="ytmusic_artist", interval=COVER_DEEZER_INTERVAL)
            if payload:
                cover = normalize_cover(payload)
                if cover:
                    return CoverResolution(cover, "ytmusic_artist")
        return CoverResolution()

    def resolve_artist_photo(self, artist_name: str) -> Optional[Path]:
        """Devuelve la ruta en disco de la foto de perfil del artista (caché -> Deezer -> YT Music)."""
        key = artist_key(artist_name)
        if not key:
            return None
        cached = cover_cache.get_artist_cover(key)
        if cached is not None:
            return cached
        from services import settings_store

        if not settings_store.get_covers_online():
            return None
        now = time.monotonic()
        if _ARTIST_NEGATIVE_CACHE.get(key, 0.0) > now:
            return None
        _ARTIST_NEGATIVE_CACHE.pop(key, None)
        self._last_net_error = False
        res = self._from_deezer_artist(artist_name)
        had_error = bool(getattr(self, "_last_net_error", False))
        if not res.data:
            self._last_net_error = False
            res = self._from_ytmusic_artist(artist_name)
            had_error = had_error or bool(getattr(self, "_last_net_error", False))
        if not res.data:
            if not had_error:
                _ARTIST_NEGATIVE_CACHE[key] = now + _ARTIST_NEGATIVE_TTL_S
            return None
        cover_cache.CACHE_DIR.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
        target = cover_cache.CACHE_DIR / f"artist_{digest}.jpg"
        tmp = target.with_suffix(".tmp")
        try:
            tmp.write_bytes(res.data)
            os.replace(tmp, target)
            cover_cache.set_artist_cover(key, target, source=res.source)
            return target
        except OSError:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
            return None

    def _from_isrc(self, track: Track) -> CoverResolution:
        """MusicBrainz por ISRC → Cover Art Archive. Solo si el Track trae ISRC."""
        isrc = (track.isrc or "").strip().upper()
        if not isrc:
            return CoverResolution()
        data = self._get_json(
            _MUSICBRAINZ_RELEASE_URL,
            provider="musicbrainz",
            params={"query": f"isrc:{isrc}", "fmt": "json", "limit": 5},
            interval=COVER_MUSICBRAINZ_INTERVAL,
        )
        releases = data.get("releases") or []
        if not releases or not isinstance(releases[0], dict):
            return CoverResolution()
        mbid = str(releases[0].get("id") or "")
        if not mbid:
            return CoverResolution()
        payload = self._get_bytes(
            _COVERART_URL.format(mbid=mbid),
            provider="musicbrainz",
            interval=COVER_MUSICBRAINZ_INTERVAL,
        )
        cover = normalize_cover(payload) if payload else b""
        return CoverResolution(cover, "musicbrainz") if cover else CoverResolution()

    # ── cadena ─────────────────────────────────────────────────────────

    def resolve(self, track: Track, *, allow_youtube_thumb: bool = False) -> CoverResolution:
        """Resuelve la portada de ``track``, cacheada por álbum.

        Args:
            track: Pista objetivo.
            allow_youtube_thumb: Si es una descarga, aceptar el thumbnail como
                último recurso. Solo se usa si es 1:1; uno 16:9 se descarta río
                arriba por ``is_acceptable_cover`` cuando hay proveedores.
        """
        key = album_key(track)
        if key and key in self._album_memo:
            return self._album_memo[key]

        cached = cover_cache.get_album_cover(key) if key else None
        if cached is not None:
            try:
                data = cached.read_bytes()
            except OSError:
                data = b""
            result = CoverResolution(data, "cache") if data else CoverResolution()
            if result:
                self._album_memo[key] = result
                return result

        result = CoverResolution()
        for step in self._steps_for(track):
            try:
                result = step()
            except Exception:
                result = CoverResolution()
            if result:
                break

        if not result and allow_youtube_thumb:
            result = self._from_platform_url(track, require_square=False)

        if result and key:
            self._album_memo[key] = result
            self._persist(key, result)
        return result

    def _persist(self, key: str, result: CoverResolution) -> None:
        """Guarda la portada resuelta en el caché de disco y la indexa por álbum."""
        if not result.data:
            return
        digest = hashlib.sha1(result.data).hexdigest()[:20]
        target = cover_cache.CACHE_DIR / f"{digest}.jpg"
        try:
            if not target.exists():
                cover_cache.CACHE_DIR.mkdir(parents=True, exist_ok=True)
                target.write_bytes(result.data)
            cover_cache.set_album_cover(key, target, source=result.source)
        except OSError:
            pass

    def _steps_for(self, track: Track):
        """Orden de proveedores para ``track``.

        El artwork de Apple Music (``mzstatic``) y Spotify (``scdn.co``) es
        1:1 real y coincide exactamente con el álbum, así que va primero. Las
        URL de YouTube/Google son miniaturas de vídeo: casi siempre 16:9 y, aun
        cuando son cuadradas, ilustran el vídeo y no el disco. Por eso se
        posponen detrás de iTunes/Deezer, que devuelven la carátula del álbum.
        """
        platform_first = not _is_youtube_cover_url(str(track.img_url or ""))
        platform = lambda: self._from_platform_url(track)  # noqa: E731
        chain = [
            lambda: self._from_isrc(track),
            lambda: self._from_itunes(track),
            lambda: self._from_deezer(track),
        ]
        if platform_first:
            return [platform, *chain]
        return [*chain, platform]

    def _from_platform_url(self, track: Track, *, require_square: bool = True) -> CoverResolution:
        """Portada ya asociada a la pista por su plataforma de origen.

        Una miniatura de vídeo (``i.ytimg.com``) se descarta aquí aunque sea
        cuadrada: ilustra el vídeo, no el disco. El thumbnail de ``yt-dlp``
        llega por otro camino y solo como último recurso.
        """
        raw_url = (track.img_url or "").strip()
        if is_video_thumbnail_url(raw_url):
            return CoverResolution()
        url = upscale_cover_url(raw_url)
        if not url.startswith("http"):
            return CoverResolution()
        payload = self._get_bytes(url)
        if not payload:
            return CoverResolution()
        if require_square and not is_acceptable_cover(probe_cover(payload)):
            # Un thumbnail 16:9 no es artwork: se deja para el último paso,
            # que lo rellena en vez de presentarlo como portada cuadrada.
            return CoverResolution()
        cover = normalize_cover(payload)
        return CoverResolution(cover, "platform") if cover else CoverResolution()

    def resolve_many(
        self,
        tracks: Iterable[Track],
        *,
        allow_youtube_thumb: bool = False,
    ) -> dict[str, CoverResolution]:
        """Resuelve un lote agrupando por álbum; devuelve ``{album_key: result}``."""
        out: dict[str, CoverResolution] = {}
        for track in tracks:
            key = album_key(track)
            if not key or key in out:
                continue
            out[key] = self.resolve(track, allow_youtube_thumb=allow_youtube_thumb)
        return out

    async def resolve_many_async(
        self,
        tracks: Iterable[Track],
        *,
        allow_youtube_thumb: bool = False,
    ) -> dict[str, CoverResolution]:
        """Variante asíncrona: el trabajo de red corre en un hilo."""
        return await asyncio.to_thread(
            self.resolve_many, list(tracks), allow_youtube_thumb=allow_youtube_thumb
        )

    def close(self) -> None:
        """Cierra la sesión propia (no la inyectada)."""
        if self._owns_session and self._session is not None:
            try:
                self._session.close()
            except Exception:
                pass
            self._session = None


@dataclass
class RefreshReport:
    """Resultado de recalcular las portadas de archivos ya descargados.

    Attributes:
        total: Archivos de audio encontrados.
        updated: Archivos a los que se les escribió una portada nueva.
        unchanged: Archivos que ya tenían la portada resuelta (mismo hash).
        missing: Archivos para los que no se encontró artwork.
        failed: Archivos que no se pudieron escribir.
        previews: ``[(ruta, portada, origen)]`` para revisar antes de aplicar.
    """

    total: int = 0
    updated: int = 0
    unchanged: int = 0
    missing: int = 0
    failed: int = 0
    previews: list[tuple[str, bytes, str]] = field(default_factory=list)


def tracks_from_files(paths: Iterable[str | Path]) -> list[Track]:
    """Construye ``Track`` mínimos a partir de archivos locales.

    Lee los tags con Mutagen y cae al nombre ``Artista - Título``. Sin esto el
    resolver no tiene álbum con el que consultar proveedores.
    """
    out: list[Track] = []
    for raw in paths:
        path = str(raw)
        try:
            tags = read_audio_metadata(path)
        except Exception:
            tags = {}
        stem = Path(path).stem
        artist = str(tags.get("artist") or "")
        title = str(tags.get("title") or "")
        if not artist and " - " in stem:
            artist, _, title_from_name = stem.partition(" - ")
            title = title or title_from_name
        out.append(Track(
            id=path,
            name=title or stem,
            artist=artist,
            album=str(tags.get("album") or ""),
            duration="",
            img_url="",
            platform="local",
            album_artist=str(tags.get("album_artist") or ""),
            isrc=str(tags.get("isrc") or ""),
            release_date=str(tags.get("date") or ""),
            source_path=path,
        ))
    return out


def _write_cover_to_file(path: str, data: bytes) -> bool:
    """Escribe la portada en el contenedor o, si no la admite, en el sidecar."""
    return write_cover(path, data)


def _current_cover(path: str) -> bytes:
    """Portada que ya tiene el archivo: incrustada o, si no, el sidecar.

    ``read_cover`` solo ve tags incrustados; Opus y WAV guardan ``cover.jpg``
    junto al audio y sin esto se reescribirían en cada pasada.
    """
    embedded = read_cover(path) or b""
    if embedded:
        return embedded
    sidecar = Path(path).parent / SIDECAR_COVER_NAME
    try:
        return sidecar.read_bytes() if sidecar.is_file() else b""
    except OSError:
        return b""


def find_missing_covers(tracks: Iterable[Track], *, resolver: CoverResolver | None = None) -> RefreshReport:
    """Busca portada solo para archivos que no tienen ninguna. No escribe nada.

    Bloqueante (red y Mutagen): despacharla con ``asyncio.to_thread``.
    """
    report = RefreshReport()
    res = resolver or CoverResolver()
    try:
        for track in tracks:
            path = track.source_path or ""
            if not os.path.isfile(path):
                continue
            report.total += 1
            if _current_cover(path):
                report.unchanged += 1
                continue
            try:
                found = res.resolve(track) if track.artist.strip() else CoverResolution()
            except Exception:
                found = CoverResolution()
            if found.data:
                report.previews.append((path, found.data, found.source))
            else:
                report.missing += 1
    finally:
        if resolver is None:
            res.close()
    return report


def save_covers(previews: Iterable[tuple[str, bytes, str]]) -> int:
    """Guarda las portadas en los archivos y olvida sus datos en caché. Devuelve cuántas."""
    from services.local_index import save_shared_index, shared_index

    saved = 0
    for path, data, _source in previews:
        if _write_cover_to_file(path, data):
            saved += 1
            shared_index().drop(path)
    if saved:
        save_shared_index(include_thumbnails=False)
    return saved


def refresh_downloaded_covers(
    folder: str | Path,
    *,
    resolver: CoverResolver | None = None,
    apply: bool = True,
    limit: int = 2000,
) -> RefreshReport:
    """Recalcula las portadas de los audios de ``folder``.

    Con ``apply=False`` solo recopila las portadas resueltas en ``previews``
    para que el usuario decida antes de sobrescribir nada. Recorrido no
    recursivo: la carpeta de Descargas es plana.

    Es bloqueante (red y Mutagen): despacharla con ``asyncio.to_thread``.
    """
    report = RefreshReport()
    paths = list_audio_files(folder, recursive=False, limit=limit)
    report.total = len(paths)
    if not paths:
        return report

    own_resolver = resolver is None
    res = resolver or CoverResolver()
    try:
        for track in tracks_from_files(paths):
            try:
                resolution = res.resolve(track)
            except Exception:
                resolution = CoverResolution()
            if not resolution.data:
                report.missing += 1
                continue
            path = track.source_path
            current = _current_cover(path)
            if current and current == resolution.data:
                report.unchanged += 1
                continue
            if not apply:
                report.previews.append((path, resolution.data, resolution.source))
                continue
            if _write_cover_to_file(path, resolution.data):
                report.updated += 1
            else:
                report.failed += 1
    finally:
        if own_resolver:
            res.close()
    return report
