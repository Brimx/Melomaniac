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
import threading
import time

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


class LiveSpectrumAnalyzer:
    """Analizador de espectro en vivo para PCM entrante o bandas ya calculadas.

    Usado por backends con tap PCM en tiempo real (p. ej. Android Media3
    ``TeeAudioProcessor``) para alimentar ``BarCavaVisualizer`` sin archivos
    temporales ni dependencias externas.
    """

    def __init__(
        self,
        *,
        bands: int = SPECTRUM_BANDS,
        sample_rate: int = _SAMPLE_RATE,
        stale_after_s: float = 0.65,
    ) -> None:
        self._bands = max(1, int(bands))
        self._sample_rate = max(1000, int(sample_rate))
        self._stale_after_s = max(0.1, float(stale_after_s))
        self._lock = threading.Lock()
        self._levels: list[float] = []
        self._updated_at: float = 0.0
        self._peak_env: float = 0.25

    def clear(self) -> None:
        with self._lock:
            self._levels = []
            self._updated_at = 0.0
            self._peak_env = 0.25

    def feed_bands(self, levels: list[float] | tuple[float, ...]) -> None:
        """Recibe bandas normalizadas [0, 1] desde un procesador nativo (p. ej. Kotlin)."""
        if not levels:
            return
        clamped = [max(0.05, min(1.0, float(v))) for v in levels]
        with self._lock:
            self._levels = clamped
            self._updated_at = time.monotonic()

    def feed_pcm_s16le(self, pcm_s16le: bytes, *, sample_rate: int | None = None, channels: int = 1) -> None:
        """Calcula bandas Goertzel sobre un bloque PCM s16le en tiempo real."""
        sr = int(sample_rate or self._sample_rate)
        ch = max(1, int(channels or 1))
        step_bytes = 2 * ch
        n_frames = len(pcm_s16le) // step_bytes
        if n_frames < 32:
            return
        samples = array("h")
        samples.frombytes(pcm_s16le[: n_frames * step_bytes])
        if sys.byteorder != "little":
            samples.byteswap()
        win_n = min(_FFT_WIN, n_frames)
        start_f = n_frames - win_n
        inv_scale = 1.0 / (32768.0 * ch)
        hann = _DEFAULT_HANN if win_n == _FFT_WIN else _hann_window(win_n)
        windowed: list[float] = []
        for k in range(win_n):
            base = (start_f + k) * ch
            acc = 0.0
            for c in range(ch):
                acc += samples[base + c]
            windowed.append(acc * inv_scale * hann[k])

        coeffs = (
            _DEFAULT_COEFFS
            if (self._bands == SPECTRUM_BANDS and sr == _SAMPLE_RATE)
            else _band_coeffs(self._bands, sr)
        )
        raw: list[float] = []
        for coeff in coeffs:
            s1 = 0.0
            s2 = 0.0
            for x in windowed:
                s0 = x + coeff * s1 - s2
                s2 = s1
                s1 = s0
            power = s1 * s1 + s2 * s2 - coeff * s1 * s2
            mag = math.sqrt(power) if power > 0.0 else 0.0
            raw.append(math.log1p(mag * 4.5))
        if not raw:
            return
        frame_peak = max(raw)
        with self._lock:
            self._peak_env = max(frame_peak, self._peak_env * 0.96, 0.12)
            norm = self._peak_env
            self._levels = [max(0.05, min(1.0, v / norm)) for v in raw]
            self._updated_at = time.monotonic()

    def sample(self, count: int) -> list[float] | None:
        """Devuelve ``count`` niveles interpolados o ``None`` si no hay datos frescos."""
        if count <= 0:
            return None
        with self._lock:
            if not self._levels or (time.monotonic() - self._updated_at) > self._stale_after_s:
                return None
            src = list(self._levels)
        n_src = len(src)
        if count == n_src:
            return src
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


def extract_track_spectrum(
    audio_path: str,
    *,
    bands: int = SPECTRUM_BANDS,
    fps: int = SPECTRUM_FPS,
    ffmpeg_path: str | None = None,
    cancel_event: threading.Event | None = None,
) -> TrackSpectrum | None:
    """Extrae el espectro real de un archivo local o stream HTTP usando FFmpeg."""
    path = (audio_path or "").strip()
    if not path:
        return None
    is_http = path.startswith(("http://", "https://"))
    if not is_http and not os.path.isfile(path):
        return None
    ffmpeg = ffmpeg_path or resolve_ffmpeg_path() or shutil.which("ffmpeg")
    if not ffmpeg:
        return None

    cmd = [ffmpeg, "-v", "error"]
    if is_http:
        cmd.extend(["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_delay_max", "2"])
    cmd.extend([
        "-t", str(_MAX_DURATION_S),
        "-i", path,
        "-vn",
        "-ac", "1",
        "-ar", str(_SAMPLE_RATE),
        "-f", "s16le",
        "pipe:1",
    ])
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc: subprocess.Popen | None = None
    try:
        proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        chunks: list[bytes] = []
        max_bytes = _MAX_DURATION_S * _SAMPLE_RATE * 2
        total_bytes = 0
        deadline = time.monotonic() + (20.0 if is_http else 12.0)
        assert proc.stdout is not None
        while total_bytes < max_bytes:
            if (cancel_event is not None and cancel_event.is_set()) or time.monotonic() > deadline:
                try:
                    proc.kill()
                except Exception:
                    pass
                return None
            chunk = proc.stdout.read(32768)
            if not chunk:
                break
            chunks.append(chunk)
            total_bytes += len(chunk)
        proc.wait(timeout=2)
    except Exception:
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        return None
    finally:
        if proc is not None and proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
    if proc.returncode not in (0, None) or not chunks:
        return None
    return compute_spectrum_from_pcm(b"".join(chunks), sample_rate=_SAMPLE_RATE, bands=bands, fps=fps)
