"""Rutas y utilidades de descarga sin cargar ``yt_dlp``.

Estas funciones las usa la UI al arrancar (destino de descargas, abrir carpeta,
comprobar FFmpeg). Vivían en :mod:`engine.downloader`, que importa ``yt_dlp``
al cargarse; separarlas evita pagar ese import hasta que se descarga algo.
``engine.downloader`` las reexporta para no romper imports existentes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

__all__ = [
    "ExternalDependency",
    "check_external_dependencies",
    "ffmpeg_available",
    "open_in_file_manager",
    "register_bin_dir",
    "reset_ffmpeg_cache",
    "resolve_download_dir",
    "resolve_ffmpeg_path",
    "resolve_zstd_path",
]


@dataclass(frozen=True)
class ExternalDependency:
    """Estado de una dependencia externa en el PATH o en el directorio gestionado."""

    name: str
    available: bool
    required: bool
    purpose: str


_ffmpeg_path_cache: str | None | bool = False
_extra_bin_dirs: list[Path] = []


def register_bin_dir(path: Path | str) -> None:
    """Registra un directorio adicional donde buscar binarios gestionados (ffmpeg/zstd)."""
    target = Path(path).expanduser()
    if target not in _extra_bin_dirs:
        _extra_bin_dirs.append(target)
    reset_ffmpeg_cache()


def reset_ffmpeg_cache() -> None:
    """Limpia la caché de resolución de FFmpeg (p. ej. tras instalarlo en caliente)."""
    global _ffmpeg_path_cache
    _ffmpeg_path_cache = False


def _find_managed_binary(base_name: str) -> str | None:
    exe_name = f"{base_name}.exe" if os.name == "nt" else base_name
    candidates: list[Path] = list(_extra_bin_dirs)
    if getattr(sys, "frozen", False):
        try:
            exe_dir = Path(sys.executable).resolve().parent
            candidates.extend([exe_dir, exe_dir / "_internal", exe_dir / "bin"])
        except OSError:
            pass
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            candidates.append(Path(meipass))
    for directory in candidates:
        candidate = directory / exe_name
        if candidate.is_file() and (os.name == "nt" or os.access(candidate, os.X_OK)):
            return str(candidate)
    return None


def resolve_ffmpeg_path() -> str | None:
    """Devuelve la ruta ejecutable de ``ffmpeg`` (gestionado, empaquetado o ``PATH``)."""
    global _ffmpeg_path_cache
    if _ffmpeg_path_cache is False:
        _ffmpeg_path_cache = _find_managed_binary("ffmpeg") or shutil.which("ffmpeg")
    return _ffmpeg_path_cache if isinstance(_ffmpeg_path_cache, str) else None


def resolve_zstd_path() -> str | None:
    """Devuelve la ruta ejecutable de ``zstd`` (empaquetado, gestionado o ``PATH``)."""
    return _find_managed_binary("zstd") or shutil.which("zstd")


def ffmpeg_available() -> bool:
    """Indica si ``ffmpeg`` está disponible en el directorio gestionado o en ``PATH``."""
    return bool(resolve_ffmpeg_path())


def check_external_dependencies() -> list[ExternalDependency]:
    """Comprueba dependencias externas del sistema sin importar ``yt_dlp``."""
    return [
        ExternalDependency(
            name="FFmpeg",
            available=ffmpeg_available(),
            required=True,
            purpose="downloads_and_linux_remux",
        ),
        ExternalDependency(
            name="zstd",
            available=bool(resolve_zstd_path()),
            required=False,
            purpose="delta_updates",
        ),
    ]


def resolve_download_dir(preferred: Path | str | None = None, *, create: bool = True) -> Path:
    """Devuelve el directorio de caché de audio, creándolo si no existe.

    Sigue la misma resolución que ``engine.exporters``: prefiere
    ``~/Documentos/Melomaniac/Descargas`` y cae a ``./downloads`` cuando
    ``~/Documentos`` no existe (entornos portables).

    Args:
        preferred: Ruta preferida (directorio o archivo). Vacío usa el default.
        create: Si False solo calcula la ruta; no toca el disco. La UI lo usa
            para mostrar el destino sin crear carpetas vacías al arrancar.
    """
    if preferred:
        target = Path(preferred).expanduser()
        if target.suffix:
            # Es un archivo: el directorio es su padre.
            target = target.parent
    else:
        preferred_dir = Path.home() / "Documentos" / "Melomaniac" / "Descargas"
        target = (
            preferred_dir
            if preferred_dir.parent.exists()
            else Path.cwd() / "downloads"
        )
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def open_in_file_manager(path: Path | str) -> bool:
    """Abre una carpeta en el explorador del sistema. Devuelve False si falla."""
    target = Path(path).expanduser()
    if target.is_file():
        target = target.parent
    try:
        if not target.is_dir():
            return False
        if sys.platform.startswith("win"):
            os.startfile(str(target))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(target)])
        else:
            subprocess.Popen(["xdg-open", str(target)])
        return True
    except OSError:
        return False