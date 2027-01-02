"""
core/config.py — Melomaniac v5.15.1 — Configuración Centralizada
══════════════════════════════════════════════════════════════════
Fuente única para constantes compartidas (regla 1).
Centraliza el orden de plataformas, concurrencia y parámetros de servicios
sin depender de la capa de autenticación ni de la UI.
"""

from __future__ import annotations

from pathlib import Path

# ── Identidad de versión y repositorio (single source) ───────────────
APP_VERSION: str = "5.15.1"
# Identidad en Windows: debe coincidir con AppUserModelID en scripts/windows/installer.iss.
WINDOWS_APP_ID = "Brimx.Melomaniac"


def _build_version() -> str:
    """Versión exacta del paquete (``5.12.0-rc4``), que CI anota en ``resources/BUILD_VERSION``.

    Sin ella un candidato se creería ya la versión final y nunca la ofrecería.
    """
    try:
        text = (Path(__file__).resolve().parents[1] / "resources" / "BUILD_VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return APP_VERSION
    return text if text.startswith(f"{APP_VERSION}-") else APP_VERSION


BUILD_VERSION: str = _build_version()
REPO_URL: str = "https://github.com/Brimx/Melomaniac"
RELEASES_API_URL: str = "https://api.github.com/repos/Brimx/Melomaniac/releases/latest"
REPO_ISSUES_NEW_URL: str = f"{REPO_URL}/issues/new"
REPO_DISCUSSIONS_URL: str = f"{REPO_URL}/discussions"

# ── Actualizaciones (manifiesto firmado con minisign + delta) ────────
UPDATE_LATEST_URL: str = f"{REPO_URL}/releases/latest/download/latest.json"
UPDATE_LATEST_SIG_URL: str = f"{REPO_URL}/releases/latest/download/latest.json.minisig"
UPDATE_HTTP_TIMEOUT: float = 8.0
UPDATE_DOWNLOAD_TIMEOUT: float = 300.0

# ── Feedback in-app (Worker Cloudflare + PoW) ────────────────────────
FEEDBACK_API_URL: str = "https://melomaniac-feedback.brimx.workers.dev"
FEEDBACK_HTTP_TIMEOUT: float = 15.0
FEEDBACK_MIN_MESSAGE_CHARS: int = 10
FEEDBACK_MAX_MESSAGE_CHARS: int = 4000
FEEDBACK_MAX_LOG_CHARS: int = 4000
FEEDBACK_MAX_LAST_ACTION_CHARS: int = 300
FEEDBACK_DEFAULT_LOG_LINES: int = 40

# ── Discord Rich Presence ────────────────────────────────────────────
# Application ID público (no es secreto). Vacío: la función no se muestra ni conecta.
DISCORD_APP_ID: str = "1588277243468062824"

# ── Plataformas (single source para core, services y UI) ────────────
PLATFORM_ORDER: tuple[str, ...] = (
    "YouTube Music",
    "Apple Music",
    "Spotify",
)

PLATFORMS: list[str] = list(PLATFORM_ORDER)
LOCAL_SOURCES: frozenset[str] = frozenset({"Archivo Local", "Pegar Texto"})
SOURCE_OPTIONS: list[str] = [*PLATFORMS, *sorted(LOCAL_SOURCES)]

# Destino de exportación local (espejo de parsers, usa pathlib)
EXPORT_DEST_LABEL: str = "Archivo Local (Exportar)"
EXPORT_FORMATS: tuple[str, ...] = ("txt", "csv", "m3u", "m3u8", "xspf")
EXPORT_ORDERS: tuple[str, ...] = ("artist-title", "title-artist")
DEFAULT_EXPORT_ORDER: str = "artist-title"  # TuneMyMusic-compatible
DEFAULT_EXPORT_FORMAT: str = "txt"

# ── Concurrencia (configurable, no forzado) ─────────────────────────
NETWORK_CONCURRENCY: int = 2
RATE_LIMIT_BACKOFF_STEPS: int = 10

# Persistencia de la caché de búsquedas: agrupa escrituras para no reescribir
# el JSON completo tras cada pista. El cierre de transferencia fuerza el flush.
SEARCH_CACHE_FLUSH_EVERY: int = 25
# Caché en disco de playlists de plataforma (`services/playlist_cache.py`).
# Dentro del TTL se sirve sin red; vencida se devuelve al instante y se
# refresca en segundo plano. El tope de archivos se poda al guardar.
PLAYLIST_CACHE_TTL_S: int = 600
# Tope sin descarga real aunque la plataforma no declare cambios.
PLAYLIST_CACHE_MAX_UNVERIFIED_S: int = 24 * 60 * 60
PLAYLIST_CACHE_MAX_FILES: int = 200
# Errores de red consecutivos tras agotar reintentos antes de abortar el lote.
TRANSFER_MAX_CONSECUTIVE_ERRORS: int = 8

# Transferencia: Apple más estricto, resto más paralelo
TRANSFER_CONCURRENCY: dict[str, int] = {
    "Apple Music": 2,
    "default": 3,
}

def get_transfer_concurrency(destination: str) -> int:
    return TRANSFER_CONCURRENCY.get(destination, TRANSFER_CONCURRENCY["default"])

# ── Spotify chunks ───────────────────────────────────────────────────
SPOTIFY_ADD_CHUNK: int = 50
SPOTIFY_HTTP_TIMEOUT: int = 10
# Páginas de playlist o favoritos que se piden a la vez.
SPOTIFY_PAGE_WORKERS: int = 3
YOUTUBE_HTTP_TIMEOUT: int = 30

# ── Apple Music web endpoint / protección de ráfagas ────────────────
APPLE_API_BASE: str = "https://amp-api.music.apple.com/v1"
APPLE_ISRC_BATCH: int = 25
APPLE_TRANSFER_BATCH: int = 100
APPLE_REQUEST_BURST: int = 50
APPLE_REQUEST_PAUSE: int = 60
# Páginas de playlist que se piden en paralelo (offset). 5 mantiene la
# ráfaga muy por debajo de APPLE_REQUEST_BURST y reduce ~78% el tiempo
# de lectura en playlists de 1000+ pistas.
APPLE_PAGE_WORKERS: int = 5
# Máximo de pistas por página que acepta Apple.
APPLE_PAGE_SIZE: int = 100

# ── Defaults ─────────────────────────────────────────────────────────
DEFAULT_COOLDOWN: int = 60

# ── Flow ─────────────────────────────────────────────────────────────
FLOW_MIXES: tuple[str, ...] = ("familiar", "balanced", "exploratory")
DEFAULT_FLOW_MIX: str = "balanced"

# ── Descargas (yt-dlp como librería) ─────────────────────────────────
# Directorio de caché de audio. En escritorio se resuelve contra <Música>/Melomaniac
# (conservando ~/Documentos/Melomaniac/Descargas si ya existía); en Android usa el
# almacenamiento de la app y en portable cae a ./downloads.
DOWNLOADS_DIR_NAME: str = "Descargas"
# Formatos de audio ofrecidos. Solo audio: nunca se conserva el contenedor
# de video que entrega YouTube.
# Fuente local de Biblioteca (carpetas con audio); no es una plataforma de transferencia.
LOCAL_LIBRARY_LABEL: str = "Local"
AUDIO_FORMATS: tuple[str, ...] = ("mp3", "m4a", "opus", "flac", "wav")
DEFAULT_AUDIO_FORMAT: str = "mp3"
ANDROID_AUDIO_FORMAT: str = "m4a"
# Calidades por formato. "0" es la mejor disponible en el encoder.
AUDIO_BITRATES: dict[str, str] = {
    "mp3": "192",
    "m4a": "256",
    "opus": "128",
    "flac": "0",
    "wav": "0",
}
# El cliente `android` es el único que hoy entrega URL de audio con la
# sesión SABR activa. Los formatos de audio puro quedan ocultos, así que
# se pide el contenedor con audio (18) y se extrae con FFmpeg.
YOUTUBE_PLAYER_CLIENT: str = "android"
# Clientes y selector para streaming sin descarga: `default,android_vr` expone
# audio puro progresivo (140 m4a / 251 webm) sin disparar SABR, con fallback
# a `android` (contenedor 18) y `best` para no fallar por formato ausente.
YTDLP_STREAM_PLAYER_CLIENTS: tuple[str, ...] = ("default", "android_vr")
YTDLP_STREAM_FORMAT_SELECTOR: str = (
    "ba[protocol^=http][protocol!=http_dash_segments]/"
    "ba[ext=webm][protocol^=http][protocol!=http_dash_segments]/"
    "ba[ext=m4a][protocol^=http][protocol!=http_dash_segments]/"
    "bestaudio/18/b/best"
)
# Selector de formato: primero audio puro si existe; si la sesión SABR lo
# oculta, cae al contenedor 18 (360p con audio) y a `best` como último
# recurso. El video nunca se conserva: FFmpeg extrae solo el audio.
YTDLP_FORMAT_SELECTOR: str = "bestaudio/18/best"
# Tamaño mínimo para considerar válido un archivo descargado (bytes).
DOWNLOAD_MIN_BYTES: int = 64 * 1024
# Tope de descargas simultáneas. yt-dlp ya limita por sí mismo; mantenerlo
# bajo reduce el riesgo de throttling.
DOWNLOAD_CONCURRENCY: int = 2

# ── Portadas online ──────────────────────────────────────────────────
# Tope de bytes por imagen descargada y timeout de red. Compartidos por
# `services/cover_cache.py` y `services/covers.py` para no declarar dos
# límites distintos sobre la misma descarga.
COVER_MAX_BYTES: int = 2_000_000
COVER_HTTP_TIMEOUT: int = 8
# Cadencia por proveedor. iTunes documenta ~20 req/min por IP y Deezer
# corta en ráfagas, así que se serializa con una pausa mínima entre
# peticiones en lugar de confiar en el paralelismo del semáforo global.
COVER_ITUNES_INTERVAL: float = 1.0
COVER_DEEZER_INTERVAL: float = 0.5
# Búsquedas en masa (playlists de texto): iTunes, a unas 20/min.
COVER_ITUNES_BULK_INTERVAL: float = 3.0
# MusicBrainz exige 1 req/s y un User-Agent propio identificable.
COVER_MUSICBRAINZ_INTERVAL: float = 1.1
COVER_USER_AGENT: str = f"Melomaniac/{APP_VERSION} ( {REPO_URL} )"
# Umbral de coincidencia de álbum/artista del proveedor contra el Track.
COVER_ALBUM_MIN_RATIO: int = 80
COVER_ARTIST_MIN_RATIO: int = 70
# Penalización del breaker cuando un proveedor responde 429.
COVER_RATE_LIMIT_COOLDOWN: int = 120

# ── Re-export umbrales fuzzy para conveniencia ───────────────────────
try:
    from engine.normalizer import (
        FUZZY_IDEAL,
        FUZZY_LOG_BAND_LOW,
        FUZZY_REVISION_THRESHOLD,
        FUZZY_TITLE_IDEAL_WHEN_ARTIST_EXACT,
        ARTIST_EXACT_MIN,
        ARTIST_PERFECT,
    )
except ImportError:
    FUZZY_IDEAL = 85
    FUZZY_LOG_BAND_LOW = 70
    FUZZY_REVISION_THRESHOLD = 40
    FUZZY_TITLE_IDEAL_WHEN_ARTIST_EXACT = 60
    ARTIST_EXACT_MIN = 99
    ARTIST_PERFECT = 100
