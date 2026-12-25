"""
core/audio_quality.py — Perfiles de calidad por red y cálculo de consumo
════════════════════════════════════════════════════════════════════════
Dominio puro (sin imports de Flet/UI):
- Niveles de calidad para streaming y descargas (``auto``, ``low``, ``medium``, ``high``).
- Resolución de calidad efectiva según red medida/no medida y ahorro de datos.
- Selectores de formato para ``yt-dlp`` y bitrates objetivo.
- Cálculo de consumo estimado en ``MB/h`` y ``MB`` por pista (``kbps × s / 8000``).
"""

from __future__ import annotations

from dataclasses import dataclass

from core.config import AUDIO_BITRATES, YTDLP_FORMAT_SELECTOR, YTDLP_STREAM_FORMAT_SELECTOR

AUDIO_QUALITY_TIERS: tuple[str, ...] = ("auto", "lossless", "high", "medium", "low")
DOWNLOAD_QUALITY_TIERS: tuple[str, ...] = ("lossless", "high", "medium", "low")

# Límites superiores aproximados en kbps para los flujos de YouTube/Innertube.
QUALITY_MAX_KBPS: dict[str, int | None] = {
    "low": 72,
    "medium": 140,
    "high": None,
    "lossless": None,
}

# Bitrates nominales para estimaciones rápidas en UI cuando aún no se conoce el real.
QUALITY_NOMINAL_KBPS: dict[str, int] = {
    "low": 64,
    "medium": 128,
    "high": 135,
    "lossless": 1000,
}

_AUDIO_ONLY_HIGH = (
    "bestaudio[acodec!=none][vcodec=none]"
    "/bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio[ext=mp4][acodec^=mp4a]"
)
_AUDIO_ONLY_MEDIUM = (
    "bestaudio[acodec!=none][vcodec=none][abr<=140]"
    "/bestaudio[ext=webm][abr<=140]/bestaudio[ext=m4a][abr<=140]"
    "/bestaudio[ext=mp4][acodec^=mp4a][abr<=140]"
    f"/{_AUDIO_ONLY_HIGH}"
)
_AUDIO_ONLY_LOW = (
    "bestaudio[acodec!=none][vcodec=none][abr<=72]"
    "/bestaudio[ext=webm][abr<=72]/bestaudio[ext=m4a][abr<=72]"
    "/bestaudio[ext=mp4][acodec^=mp4a][abr<=72]"
    "/worstaudio[acodec!=none][vcodec=none]"
    f"/{_AUDIO_ONLY_HIGH}"
)


@dataclass(frozen=True)
class NetworkState:
    """Estado de conectividad reportado por el SO."""

    transport: str = "unknown"  # wifi | cellular | ethernet | none | unknown
    metered: bool = False
    connected: bool = True


def normalize_quality(value: str | None, *, allow_auto: bool = True, default: str = "high") -> str:
    raw = str(value or "").strip().lower()
    allowed = AUDIO_QUALITY_TIERS if allow_auto else DOWNLOAD_QUALITY_TIERS
    return raw if raw in allowed else default


def resolve_effective_quality(
    *,
    wifi_quality: str = "high",
    cellular_quality: str = "medium",
    metered: bool = False,
    data_saver: bool = False,
    lossless_available: bool = True,
) -> str:
    """Devuelve la calidad concreta (``low`` | ``medium`` | ``high`` | ``lossless``) para el siguiente stream."""
    chosen = normalize_quality(cellular_quality if metered else wifi_quality, allow_auto=True, default="high")
    if chosen == "auto":
        if data_saver and metered:
            return "low"
        return "medium" if metered else "high"
    if data_saver and metered and chosen in ("high", "lossless"):
        return "medium"
    if chosen == "lossless" and not lossless_available:
        return "high"
    return chosen


def is_quality_degraded(
    requested_quality: str | None,
    *,
    lossless: bool,
    is_stream: bool = True,
) -> bool:
    """True cuando se pidió ``lossless`` en streaming pero el audio real no es lossless."""
    raw = str(requested_quality or "").strip().lower()
    return bool(is_stream and raw == "lossless" and not lossless)


def stream_format_selector(quality: str, *, allow_video: bool = True) -> str:
    """Selector de formato ``yt-dlp`` acotado al nivel de calidad pedido."""
    tier = normalize_quality(quality, allow_auto=False, default="high")
    if tier == "low":
        return f"{_AUDIO_ONLY_LOW}/18" if allow_video else _AUDIO_ONLY_LOW
    if tier == "medium":
        return f"{_AUDIO_ONLY_MEDIUM}/18" if allow_video else _AUDIO_ONLY_MEDIUM
    return YTDLP_STREAM_FORMAT_SELECTOR if allow_video else _AUDIO_ONLY_HIGH


def download_format_selector(quality: str, *, no_ffmpeg: bool = False) -> str:
    """Selector de formato ``yt-dlp`` para descargas."""
    tier = normalize_quality(quality, allow_auto=False, default="high")
    if no_ffmpeg:
        if tier == "low":
            return (
                "bestaudio[ext=m4a][abr<=72]/bestaudio[ext=mp4][acodec^=mp4a][abr<=72]"
                "/bestaudio[ext=m4a]/bestaudio[ext=mp4][acodec^=mp4a]"
            )
        if tier == "medium":
            return (
                "bestaudio[ext=m4a][abr<=140]/bestaudio[ext=mp4][acodec^=mp4a][abr<=140]"
                "/bestaudio[ext=m4a]/bestaudio[ext=mp4][acodec^=mp4a]"
            )
        return "bestaudio[ext=m4a]/bestaudio[ext=mp4][acodec^=mp4a]"

    if tier == "low":
        return f"bestaudio[abr<=72]/worstaudio/{YTDLP_FORMAT_SELECTOR}"
    if tier == "medium":
        return f"bestaudio[abr<=140]/{YTDLP_FORMAT_SELECTOR}"
    return YTDLP_FORMAT_SELECTOR


def download_preferred_bitrate(quality: str, fmt: str) -> str:
    """Bitrate objetivo para el postprocesador FFmpeg respetando FLAC lossless."""
    fmt_low = str(fmt or "mp3").strip().lower()
    if fmt_low == "flac":
        return AUDIO_BITRATES.get("flac", "0")
    tier = normalize_quality(quality, allow_auto=False, default="high")
    if tier == "low":
        return "64"
    if tier == "medium":
        return "128"
    return AUDIO_BITRATES.get(fmt_low, "192")


def estimate_mb_per_hour(bitrate_kbps: float | int | None) -> float | None:
    """Estima consumo en MB decimales por hora: ``kbps × 3600 / 8000``."""
    if bitrate_kbps is None:
        return None
    try:
        kbps = float(bitrate_kbps)
    except (TypeError, ValueError):
        return None
    if kbps <= 0:
        return None
    return round(kbps * 3600.0 / 8000.0, 1)


def estimate_track_mb(bitrate_kbps: float | int | None, duration_ms: int | None) -> float | None:
    """Estima tamaño en MB decimales para una pista: ``kbps × segundos / 8000``."""
    if bitrate_kbps is None or not duration_ms or duration_ms <= 0:
        return None
    try:
        kbps = float(bitrate_kbps)
        secs = float(duration_ms) / 1000.0
    except (TypeError, ValueError):
        return None
    if kbps <= 0 or secs <= 0:
        return None
    return round(kbps * secs / 8000.0, 2)


def format_mb_per_hour(bitrate_kbps: float | int | None) -> str:
    """Formatea consumo estimado para la UI (p. ej. ``≈58 MB/h``)."""
    mb_h = estimate_mb_per_hour(bitrate_kbps)
    if mb_h is None:
        return ""
    if mb_h >= 10:
        return f"≈{round(mb_h)} MB/h"
    return f"≈{mb_h:.1f} MB/h"


__all__ = [
    "AUDIO_QUALITY_TIERS",
    "DOWNLOAD_QUALITY_TIERS",
    "NetworkState",
    "QUALITY_MAX_KBPS",
    "QUALITY_NOMINAL_KBPS",
    "download_format_selector",
    "download_preferred_bitrate",
    "estimate_mb_per_hour",
    "estimate_track_mb",
    "format_mb_per_hour",
    "is_quality_degraded",
    "normalize_quality",
    "resolve_effective_quality",
    "stream_format_selector",
]
