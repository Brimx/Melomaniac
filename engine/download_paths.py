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
    "resolve_download_dir",
]


@dataclass(frozen=True)
class ExternalDependency:
    """Estado de una dependencia externa en el PATH del sistema."""

    name: str
    available: bool
    required: bool
    purpose: str


_ffmpeg_path_cache: str | None | bool = False


def ffmpeg_available() -> bool:
    """Indica si ``ffmpeg`` está en ``PATH``. El resultado se cachea.

    La caché es por proceso: no cambia si el usuario instala FFmpeg sin
    reiniciar.
    """
    global _ffmpeg_path_cache
    if _ffmpeg_path_cache is False:
        _ffmpeg_path_cache = shutil.which("ffmpeg")
    return bool(_ffmpeg_path_cache)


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
            available=bool(shutil.which("zstd")),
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