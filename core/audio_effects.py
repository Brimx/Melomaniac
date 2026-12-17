"""
core/audio_effects.py — Modelo puro de ecualizador, efectos y salida de audio
═════════════════════════════════════════════════════════════════════════════
Sin dependencias de Flet ni de red. Genera cadenas de filtros ``lavfi`` para
``libmpv`` y normaliza/persiste la configuración de audio.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from typing import Any

EQ_FREQS: tuple[int, ...] = (32, 64, 125, 250, 500, 1000, 2000, 4000, 8000, 16000)
EQ_LABELS: tuple[str, ...] = ("32", "64", "125", "250", "500", "1k", "2k", "4k", "8k", "16k")
EQ_MIN_DB: float = -12.0
EQ_MAX_DB: float = 12.0

EQ_PRESETS: dict[str, tuple[float, ...]] = {
    "flat": (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
    "bass_boost": (6.0, 5.0, 4.0, 2.0, 0.0, 0.0, 0.0, 0.0, 1.0, 1.0),
    "vocal": (-2.0, -1.0, 0.0, 2.0, 4.0, 4.0, 3.0, 1.0, 0.0, -1.0),
    "acoustic": (3.0, 2.0, 1.0, 0.0, 1.0, 1.0, 2.0, 3.0, 2.0, 1.0),
    "rock": (4.0, 3.0, 1.0, -1.0, -1.0, 1.0, 2.0, 3.0, 4.0, 3.0),
    "electronic": (5.0, 4.0, 2.0, 0.0, -1.0, 0.0, 2.0, 3.0, 4.0, 5.0),
}

NORMALIZE_MODES: tuple[str, ...] = ("off", "track", "album", "dynamic")


def _clamp_float(raw: Any, lo: float, hi: float, default: float) -> float:
    if isinstance(raw, bool):
        return default
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(val):
        return default
    return max(lo, min(hi, val))


@dataclass(frozen=True)
class AudioEffectsConfig:
    """Configuración persistible de ecualizador, efectos y salida."""

    eq_enabled: bool = False
    eq_preset: str = "flat"
    eq_bands: tuple[float, ...] = EQ_PRESETS["flat"]
    normalize_mode: str = "off"
    speed: float = 1.0
    pitch_correction: bool = True
    balance: float = 0.0
    mono: bool = False
    audio_device: str = "auto"

    @property
    def is_active(self) -> bool:
        """True si hay algún efecto o ajuste no neutro activo."""
        if self.eq_enabled and any(abs(g) >= 0.1 for g in self.eq_bands):
            return True
        if self.normalize_mode != "off":
            return True
        if abs(self.speed - 1.0) >= 0.01 or not self.pitch_correction:
            return True
        if abs(self.balance) >= 0.02 or self.mono:
            return True
        return False

    def with_preset(self, preset: str) -> "AudioEffectsConfig":
        key = str(preset or "flat").strip().lower()
        if key in EQ_PRESETS:
            return replace(self, eq_preset=key, eq_bands=EQ_PRESETS[key])
        return replace(self, eq_preset="custom")


def coerce_audio_effects(raw: Any) -> AudioEffectsConfig:
    """Normaliza un dict persistido a ``AudioEffectsConfig`` válido."""
    if isinstance(raw, AudioEffectsConfig):
        return raw
    if not isinstance(raw, dict):
        return AudioEffectsConfig()
    eq_enabled = bool(raw.get("eq_enabled", False))
    preset = str(raw.get("eq_preset") or "flat").strip().lower()
    if preset not in EQ_PRESETS and preset != "custom":
        preset = "flat"
    raw_bands = raw.get("eq_bands")
    if isinstance(raw_bands, (list, tuple)) and len(raw_bands) == len(EQ_FREQS):
        bands = tuple(round(_clamp_float(v, EQ_MIN_DB, EQ_MAX_DB, 0.0), 1) for v in raw_bands)
    else:
        bands = EQ_PRESETS.get(preset, EQ_PRESETS["flat"])
    norm = str(raw.get("normalize_mode") or "off").strip().lower()
    if norm not in NORMALIZE_MODES:
        norm = "off"
    speed = round(_clamp_float(raw.get("speed", 1.0), 0.5, 2.0, 1.0), 2)
    pitch_correction = bool(raw.get("pitch_correction", True))
    balance = round(_clamp_float(raw.get("balance", 0.0), -1.0, 1.0, 0.0), 2)
    mono = bool(raw.get("mono", False))
    device = str(raw.get("audio_device") or "auto").strip() or "auto"
    return AudioEffectsConfig(
        eq_enabled=eq_enabled,
        eq_preset=preset,
        eq_bands=bands,
        normalize_mode=norm,
        speed=speed,
        pitch_correction=pitch_correction,
        balance=balance,
        mono=mono,
        audio_device=device,
    )


def serialize_audio_effects(cfg: AudioEffectsConfig) -> dict[str, Any]:
    """Convierte ``AudioEffectsConfig`` a dict JSON-serializable."""
    return {
        "eq_enabled": bool(cfg.eq_enabled),
        "eq_preset": str(cfg.eq_preset),
        "eq_bands": [round(float(v), 1) for v in cfg.eq_bands],
        "normalize_mode": str(cfg.normalize_mode),
        "speed": round(float(cfg.speed), 2),
        "pitch_correction": bool(cfg.pitch_correction),
        "balance": round(float(cfg.balance), 2),
        "mono": bool(cfg.mono),
        "audio_device": str(cfg.audio_device or "auto"),
    }


def build_mpv_af_chain(cfg: AudioEffectsConfig) -> str:
    """Construye la cadena ``lavfi`` para ``mpv.af`` (o ``""`` si no hay filtros)."""
    filters: list[str] = []
    max_boost = 0.0
    if cfg.eq_enabled:
        eq_filters: list[str] = []
        for freq, gain in zip(EQ_FREQS, cfg.eq_bands):
            if abs(gain) >= 0.1:
                # 1 octava (t=o:w=1.0) cubre exactamente el espaciado 32..16k Hz sin huecos.
                eq_filters.append(f"equalizer=f={freq}:t=o:w=1.0:g={gain:.1f}")
                if gain > max_boost:
                    max_boost = float(gain)
        if eq_filters:
            # Preamp automático proporcional al pico positivo: evita que el limitador
            # aplaste el balance tonal cuando el usuario sube graves o agudos.
            if max_boost > 0.5:
                preamp_db = -round(min(max_boost * 0.75, 9.0), 1)
                filters.append(f"volume={preamp_db:.1f}dB")
            filters.extend(eq_filters)
    if cfg.normalize_mode == "dynamic":
        filters.append("dynaudnorm=f=150:g=15")
    if not cfg.mono and abs(cfg.balance) >= 0.02:
        left_g = min(1.0, 1.0 - cfg.balance)
        right_g = min(1.0, 1.0 + cfg.balance)
        filters.append(f"pan=stereo|c0={left_g:.3f}*c0|c1={right_g:.3f}*c1")
    if max_boost > 0.5:
        # level=disabled evita auto-gain/bombeo del limitador.
        filters.append("alimiter=limit=0.98:level=disabled:attack=5:release=50")
    if not filters:
        return ""
    return f"lavfi=[{','.join(filters)}]"
