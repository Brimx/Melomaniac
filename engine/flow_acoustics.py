"""Análisis acústico local, opcional y acotado para Flow."""

from __future__ import annotations

import importlib
import math
import stat
import subprocess
from collections import OrderedDict
from collections.abc import Callable, Iterable
from pathlib import Path
from statistics import median
from threading import Lock

from engine.download_paths import resolve_ffmpeg_path
from engine.flow import AcousticFeatures

SAMPLE_RATE = 44_100
MAX_SECONDS = 30
MAX_PCM_BYTES = SAMPLE_RATE * MAX_SECONDS * 2
_MIN_PCM_BYTES = SAMPLE_RATE * 2 * 2
_CACHE_LIMIT = 256
_FRAME_SIZE = 4096
_AUDIO_SUFFIXES = frozenset({".aac", ".aiff", ".flac", ".m4a", ".mp3", ".ogg", ".opus", ".wav", ".webm"})
_AUDIO_FORMATS = "aac,aiff,flac,mov,mp3,ogg,wav,matroska,webm"


def _local_path(value: Path | str) -> Path:
    path = Path(value).expanduser()
    if path.drive.startswith("\\\\") or "://" in str(value):
        raise ValueError("Se requiere una ruta de dispositivo local")
    resolved = path.resolve(strict=True)
    if resolved.drive.startswith("\\\\"):
        raise ValueError("Se requiere una ruta de dispositivo local")
    return resolved


def _file_stamp(path: Path) -> tuple[int, ...]:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
        raise ValueError("Se requiere un archivo de audio regular")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _decode_pcm(path: Path) -> bytes:
    ffmpeg = resolve_ffmpeg_path()
    if not ffmpeg:
        return b""
    result = subprocess.run(
        [
            ffmpeg, "-nostdin", "-v", "error", "-max_alloc", str(32 * 1024 * 1024),
            "-protocol_whitelist", "file,pipe", "-format_whitelist", _AUDIO_FORMATS,
            "-threads", "1", "-i", str(path), "-map", "0:a:0", "-t", str(MAX_SECONDS),
            "-ac", "1", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le",
            "-f", "s16le", "-fs", str(MAX_PCM_BYTES), "pipe:1",
        ],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=15, check=True,
    )
    return result.stdout


def _load_essentia() -> Callable[[bytes], AcousticFeatures | None] | None:
    try:
        essentia = importlib.import_module("essentia")
        standard = importlib.import_module("essentia.standard")
        numpy = importlib.import_module("numpy")
    except (ImportError, OSError, RuntimeError, ValueError):
        return None
    schema = f"essentia:{essentia.__version__}:44100hz:30s:v1"

    def describe(pcm: bytes) -> AcousticFeatures | None:
        audio = numpy.frombuffer(pcm, dtype="<i2").astype(numpy.float32)
        audio *= 1 / 32768
        if float(numpy.max(numpy.abs(audio))) < 0.01:
            return None
        bpm, _, confidence, _, _ = standard.RhythmExtractor2013(method="multifeature")(audio)
        if not math.isfinite(bpm) or not math.isfinite(confidence) or confidence <= 1.5 or bpm <= 0:
            return None
        # Reduce las diferencias de tempo a mitad o doble velocidad.
        tempo = math.log2(bpm / 60) % 1.0
        window = standard.Windowing(type="hann")
        spectrum = standard.Spectrum(size=_FRAME_SIZE)
        centroid = standard.Centroid(range=SAMPLE_RATE / 2)
        salience = standard.PitchSalience(sampleRate=SAMPLE_RATE)
        brightness, tonal = [], []
        for start in range(0, len(audio) - _FRAME_SIZE + 1, SAMPLE_RATE // 2):
            frame = audio[start:start + _FRAME_SIZE]
            if float(numpy.max(numpy.abs(frame))) < 0.01:
                continue
            magnitudes = spectrum(window(frame))
            brightness.append(float(centroid(magnitudes)) / 4000)
            tonal.append(float(salience(magnitudes)))
        if not brightness:
            return None
        brightness_value, tonal_value = median(brightness), median(tonal)
        if not math.isfinite(brightness_value) or not math.isfinite(tonal_value):
            return None
        angle = 2 * math.pi * tempo
        return AcousticFeatures(schema, (
            (math.cos(angle) + 1) / 2, (math.sin(angle) + 1) / 2,
            min(1.0, max(0.0, brightness_value)), min(1.0, max(0.0, tonal_value)),
        ))

    return describe


class AcousticPilot:
    """Una muestra por archivo autorizado. Usar desde una tarea de fondo."""

    def __init__(
        self, allowed_roots: Iterable[Path | str], *,
        decode: Callable[[Path], bytes] = _decode_pcm,
        load_extractor: Callable[[], Callable[[bytes], AcousticFeatures | None] | None] = _load_essentia,
    ) -> None:
        roots = []
        for root in allowed_roots:
            try:
                resolved = _local_path(root)
                if resolved.is_dir():
                    roots.append(resolved)
            except (OSError, RuntimeError, ValueError):
                continue
        self._roots = tuple(roots)
        self._decode = decode
        self._load_extractor = load_extractor
        self._extract = None
        self._loaded = False
        self._lock = Lock()
        self._cache: OrderedDict[Path, tuple[tuple[int, ...], AcousticFeatures]] = OrderedDict()

    def analyze(self, path: Path | str) -> AcousticFeatures | None:
        try:
            path = _local_path(path)
            if path.suffix.lower() not in _AUDIO_SUFFIXES or not any(
                path.is_relative_to(root) for root in self._roots
            ):
                return None
            with self._lock:
                stamp = _file_stamp(path)
                previous = self._cache.get(path)
                if previous and previous[0] == stamp:
                    self._cache.move_to_end(path)
                    return previous[1]
                if not self._loaded:
                    self._extract = self._load_extractor()
                    self._loaded = True
                if not self._extract:
                    return None
                pcm = self._decode(path)
                if not _MIN_PCM_BYTES <= len(pcm) <= MAX_PCM_BYTES or len(pcm) % 2:
                    return None
                features = self._extract(pcm)
                if not features or not features.similarity(features) or _file_stamp(path) != stamp:
                    return None
                self._cache[path] = (stamp, features)
                self._cache.move_to_end(path)
                if len(self._cache) > _CACHE_LIMIT:
                    self._cache.popitem(last=False)
                return features
        except (OSError, ValueError, ImportError, AttributeError, RuntimeError, subprocess.SubprocessError):
            return None
