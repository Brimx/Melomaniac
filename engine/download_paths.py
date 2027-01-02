"""Rutas y utilidades de descarga sin cargar ``yt_dlp``.

Estas funciones las usa la UI al arrancar (destino de descargas, abrir carpeta,
comprobar FFmpeg). Vivían en :mod:`engine.downloader`, que importa ``yt_dlp``
al cargarse; separarlas evita pagar ese import hasta que se descarga algo.
``engine.downloader`` las reexporta para no romper imports existentes.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.platform import get_storage_data_dir, get_storage_temp_dir, is_android

__all__ = [
    "ExternalDependency",
    "PLAYLIST_MANIFEST_NAME",
    "check_external_dependencies",
    "ffmpeg_available",
    "is_path_inside_dir",
    "open_in_file_manager",
    "playlist_folder_name",
    "read_playlist_manifest",
    "register_bin_dir",
    "reset_ffmpeg_cache",
    "resolve_download_dir",
    "resolve_ffmpeg_path",
    "resolve_playlist_dir",
    "resolve_zstd_path",
    "sanitize_filename",
    "write_playlist_manifest",
    "_target_stem",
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


_KNOWN_FILE_SUFFIXES = frozenset({
    ".mp3", ".m4a", ".flac", ".opus", ".ogg", ".wav", ".wma", ".aac", ".aif", ".aiff",
    ".m3u", ".m3u8", ".txt", ".csv", ".pls", ".wpl", ".xspf", ".xml", ".json",
})


def _frozen_appdata_downloads() -> Path:
    """Carpeta de descargas del perfil cuando la app corre instalada.

    Espejo de los directorios de ``services.authentication._resolve_config_dir``
    sin importar ``services`` desde ``engine``: nunca se escribe bajo la carpeta
    de instalación (por ejemplo ``C:\\Program Files\\...``).
    """
    custom = os.environ.get("MELOMANIAC_CONFIG_DIR")
    if custom:
        return Path(custom).expanduser() / "downloads"
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA")
        base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
        return base / "Melomaniac" / "downloads"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Melomaniac" / "downloads"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "melomaniac" / "downloads"


def _music_dir() -> Path | None:
    """Carpeta de música del usuario, respetando la carpeta conocida en Windows."""
    if sys.platform == "win32":
        try:
            import ctypes

            buf = ctypes.create_unicode_buffer(260)
            # CSIDL_MYMUSIC: funciona con nombre localizado (Music/Música) y OneDrive.
            if ctypes.windll.shell32.SHGetFolderPathW(None, 0x000D, None, 0, buf) == 0 and buf.value:
                return Path(buf.value)
        except (OSError, AttributeError):
            pass
    home = Path.home()
    for name in ("Music", "Música", "Musica"):
        candidate = home / name
        if candidate.is_dir():
            return candidate
    return home / "Music"


def resolve_download_dir(preferred: Path | str | None = None, *, create: bool = True) -> Path:
    """Devuelve el directorio de caché de audio, creándolo si no existe.

    En escritorio usa ``<Música>/Melomaniac`` (carpeta conocida de música del
    usuario). Conserva ``~/Documentos/Melomaniac/Descargas`` si ya existía de
    versiones anteriores; si no se puede escribir en Música, cae al perfil del
    usuario en builds instaladas o a ``./downloads`` en modo portable.

    Args:
        preferred: Ruta preferida (directorio o archivo). Vacío usa el default.
        create: Si False solo calcula la ruta; no toca el disco. La UI lo usa
            para mostrar el destino sin crear carpetas vacías al arrancar.
    """
    if preferred:
        target = Path(preferred).expanduser()
        if target.is_file() or (
            not target.exists() and target.suffix.lower() in _KNOWN_FILE_SUFFIXES
        ):
            # Es un archivo: el directorio es su padre (no truncar carpetas como «AC.DC» o «Vol. 2»).
            target = target.parent
    elif is_android():
        storage_data = get_storage_data_dir()
        if storage_data is not None:
            target = storage_data / "downloads"
        else:
            storage_temp = get_storage_temp_dir()
            if storage_temp is not None:
                target = storage_temp / "downloads"
            else:
                import tempfile
                target = Path(tempfile.gettempdir()) / "melomaniac" / "downloads"
    else:
        home = Path.home()
        candidates: list[Path] = []
        for docs, sub in (("Documentos", "Descargas"), ("Documents", "Downloads")):
            existing = home / docs / "Melomaniac" / sub
            if existing.is_dir():
                candidates.append(existing)
        music = _music_dir()
        if music is not None:
            candidates.append(music / "Melomaniac")
        if getattr(sys, "frozen", False):
            candidates.append(_frozen_appdata_downloads())
        else:
            candidates.append(Path.cwd() / "downloads")
        if create:
            target = candidates[-1]
            for candidate in candidates:
                try:
                    candidate.mkdir(parents=True, exist_ok=True)
                except OSError:
                    continue
                target = candidate
                break
        else:
            target = candidates[0]
    if create:
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError:
            import tempfile
            target = Path(tempfile.gettempdir()) / "melomaniac" / "downloads"
            target.mkdir(parents=True, exist_ok=True)
    return target


def is_path_inside_dir(path: Path | str, base_dir: Path | str) -> bool:
    """Devuelve True si ``path`` está estrictamente dentro de ``base_dir``.

    Resuelve symlinks con ``os.path.realpath`` y normaliza mayúsculas/minúsculas
    en Windows con ``os.path.normcase`` antes de comparar con ``commonpath``.
    """
    if not path or not base_dir:
        return False
    try:
        real_path = os.path.normcase(os.path.realpath(os.fspath(path)))
        real_base = os.path.normcase(os.path.realpath(os.fspath(base_dir)))
        common = os.path.commonpath([real_path, real_base])
    except (OSError, ValueError, TypeError):
        return False
    return common == real_base and real_path != real_base


def open_in_file_manager(path: Path | str) -> bool:
    """Abre una carpeta en el explorador del sistema. Devuelve False si falla."""
    if is_android():
        return False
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


PLAYLIST_MANIFEST_NAME = "playlist.json"
"""Manifiesto que conserva el orden original de una playlist descargada."""

_ILLEGAL_CHARS = re.compile(r'[\\/:*?"<>|]')


def sanitize_filename(name: str, fallback: str = "audio") -> str:
    """Convierte un texto en nombre de archivo seguro y estable."""
    value = unicodedata.normalize("NFC", str(name or "")).strip()
    value = _ILLEGAL_CHARS.sub("_", value)
    value = " ".join(value.split())
    return value[:120] or fallback


def playlist_folder_name(playlist_name: str, platform: str = "") -> str:
    """Nombre de subcarpeta por playlist."""
    base = sanitize_filename(playlist_name, "") or "Playlist"
    plat = sanitize_filename(platform, "")
    return f"{base} [{plat}]" if plat else base


def resolve_playlist_dir(
    base_dir: Path | str | None,
    playlist_name: str,
    platform: str = "",
    *,
    create: bool = True,
) -> Path:
    """Carpeta de destino de una playlist dentro de la carpeta configurada."""
    base = resolve_download_dir(base_dir, create=create)
    target = base / playlist_folder_name(playlist_name, platform)
    if create:
        target.mkdir(parents=True, exist_ok=True)
    return target


def write_playlist_manifest(
    folder: Path | str,
    *,
    name: str,
    platform: str = "",
    entries: list[dict[str, Any]],
) -> str:
    """Escribe ``playlist.json`` con el orden original de las pistas de forma atómica."""
    target = Path(folder) / PLAYLIST_MANIFEST_NAME
    payload = {
        "name": name,
        "platform": platform,
        "count": len(entries),
        "tracks": entries,
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
        return str(target)
    except (OSError, TypeError, ValueError):
        return ""


def read_playlist_manifest(folder: Path | str) -> dict[str, Any]:
    """Lee ``playlist.json`` de ``folder``; ``{}`` si no existe o está roto."""
    target = Path(folder) / PLAYLIST_MANIFEST_NAME
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _target_stem(track: Any) -> str:
    """Nombre base ``artista - título`` para el archivo final."""
    title = sanitize_filename(getattr(track, "name", ""), "")
    artist = sanitize_filename(
        str(getattr(track, "artist", "") or getattr(track, "album_artist", "") or ""), ""
    )
    if artist and title:
        return f"{artist} - {title}"
    return title or artist or "audio"