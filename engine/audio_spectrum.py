"""
engine/audio_spectrum.py — Extracción ligera de espectro real por pista (Opción A)
═══════════════════════════════════════════════════════════════════════════════
Decodifica audio local a PCM mono 8 kHz vía FFmpeg (sin archivos temporales ni
dependencias externas como NumPy) y calcula bandas de frecuencia logarítmicas
mediante Goertzel a 12 fps para sincronizarlas con ``position_ms``.
"""

from __future__ import annotations

from array import array
from dataclasses import dataclass
import math
import os
import shutil
import subprocess
import sys

from engine.download_paths import resolve_ffmpeg_path

SPECTRUM_FPS = 12
SPECTRUM_BANDS = 16
_SAMPLE_RATE = 8000
_FFT_WIN = 192  # muestras por frame analizadas con Goertzel (~24 ms a 8 kHz)
_MIN_HZ = 65.0
_MAX_HZ = 3700.0
_MAX_DURATION_S = 15 * 60  # cota de seguridad (15 min)


@dataclass(frozen=True)
class TrackSpectrum:
    """Matriz compacta de energía normalizada [0, 1] por frame y banda."""

    fps: int
    bands: int
    frames: tuple[tuple[float, ...], ...]

    def sample_at(self, pos_ms: int, count: int) -> list[float] | None:
        """Devuelve ``count`` niveles normalizados para el instante ``pos_ms``."""
        if not self.frames or count <= 0:
            return None
        frame_idx = int((max(0, int(pos_ms)) / 1000.0) * self.fps)
        if frame_idx >= len(self.frames):
            frame_idx = len(self.frames) - 1
        src = self.frames[frame_idx]
        n_src = len(src)
        if n_src == 0:
            return None
        if count == n_src:
            return list(src)
        if count == 1:
            return [sum(src) / n_src]
        out: list[float] = []
        scale = (n_src - 1) / float(count - 1)
        for i in range(count):
            pos = i * scale
            lo = int(pos)
            hi = min(n_src - 1, lo + 1)
            frac = pos - lo
            out.append(src[lo] * (1.0 - frac) + src[hi] * frac)
        return out


def _band_coeffs(bands: int, sample_rate: int) -> list[float]:
    """Coeficientes ``2 * cos(2π f / fs)`` de Goertzel en escala logarítmica."""
    ratio = _MAX_HZ / _MIN_HZ
    coeffs: list[float] = []
    for i in range(bands):
        frac = i / max(1, bands - 1)
        freq = _MIN_HZ * (ratio ** frac)
        omega = 2.0 * math.pi * freq / float(sample_rate)
        coeffs.append(2.0 * math.cos(omega))
    return coeffs


def _hann_window(n: int) -> list[float]:
    if n <= 1:
        return [1.0] * max(1, n)
    return [0.5 * (1.0 - math.cos(2.0 * math.pi * i / (n - 1))) for i in range(n)]


_DEFAULT_COEFFS = _band_coeffs(SPECTRUM_BANDS, _SAMPLE_RATE)
_DEFAULT_HANN = _hann_window(_FFT_WIN)


def compute_spectrum_from_pcm(
    pcm_s16le: bytes,
    *,
    sample_rate: int = _SAMPLE_RATE,
    bands: int = SPECTRUM_BANDS,
    fps: int = SPECTRUM_FPS,
) -> TrackSpectrum | None:
    """Calcula un ``TrackSpectrum`` desde PCM mono s16le."""
    n_bytes = len(pcm_s16le) - (len(pcm_s16le) % 2)
    if n_bytes < _FFT_WIN * 2:
        return None
    samples = array("h")
    samples.frombytes(pcm_s16le[:n_bytes])
    if sys.byteorder != "little":
        samples.byteswap()

    hop = max(1, int(round(sample_rate / float(fps))))
    win_n = min(_FFT_WIN, hop)
    coeffs = _DEFAULT_COEFFS if (bands == SPECTRUM_BANDS and sample_rate == _SAMPLE_RATE) else _band_coeffs(bands, sample_rate)
    hann = _DEFAULT_HANN if win_n == _FFT_WIN else _hann_window(win_n)

    raw_frames: list[list[float]] = []
    all_vals: list[float] = []
    total = len(samples)
    inv_scale = 1.0 / 32768.0

    for start in range(0, total - win_n + 1, hop):
        windowed = [samples[start + k] * inv_scale * hann[k] for k in range(win_n)]
        frame_vals: list[float] = []
        for coeff in coeffs:
            s1 = 0.0
            s2 = 0.0
            for x in windowed:
                s0 = x + coeff * s1 - s2
                s2 = s1
                s1 = s0
            power = s1 * s1 + s2 * s2 - coeff * s1 * s2
            mag = math.sqrt(power) if power > 0.0 else 0.0
            # Compresión logarítmica suave para lectura musical (estilo CAVA)
            val = math.log1p(mag * 4.5)
            frame_vals.append(val)
        raw_frames.append(frame_vals)
        all_vals.extend(frame_vals)

    if not raw_frames or not all_vals:
        return None

    sorted_vals = sorted(all_vals)
    p96 = sorted_vals[int(len(sorted_vals) * 0.96)]
    norm = p96 if p96 > 1e-6 else max(sorted_vals[-1], 1e-6)

    frames = tuple(
        tuple(max(0.05, min(1.0, v / norm)) for v in fv)
        for fv in raw_frames
    )
    return TrackSpectrum(fps=fps, bands=bands, frames=frames)


def extract_track_spectrum(
    audio_path: str,
    *,
    bands: int = SPECTRUM_BANDS,
    fps: int = SPECTRUM_FPS,
    ffmpeg_path: str | None = None,
) -> TrackSpectrum | None:
    """Extrae el espectro real de un archivo local usando FFmpeg (``None`` si falla)."""
    path = (audio_path or "").strip()
    if not path or not os.path.isfile(path):
        return None
    ffmpeg = ffmpeg_path or resolve_ffmpeg_path() or shutil.which("ffmpeg")
    if not ffmpeg:
        return None

    cmd = [
        ffmpeg,
        "-v", "error",
        "-t", str(_MAX_DURATION_S),
        "-i", path,
        "-vn",
        "-ac", "1",
        "-ar", str(_SAMPLE_RATE),
        "-f", "s16le",
        "pipe:1",
    ]
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=12,
            check=False,
            creationflags=creationflags,
        )
    except Exception:
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    return compute_spectrum_from_pcm(proc.stdout, sample_rate=_SAMPLE_RATE, bands=bands, fps=fps)
