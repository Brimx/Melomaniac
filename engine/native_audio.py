"""Carga opcional de la extensión Rust `melomaniac_native`.

Si el artefacto no existe o falla, toda la aplicación sigue usando Mutagen.
La extensión solo lee tags y portada; la escritura no depende de ella.
"""

from __future__ import annotations

import logging
import os
import sys
from importlib.machinery import ExtensionFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path
from typing import Any, Optional

_MODULE_NAME = "melomaniac_native"
_ENV_VAR = "MELOMANIAC_NATIVE"
_LOG = logging.getLogger(__name__)

_LOADED = False
_MODULE: Optional[Any] = None


def _artifact_names() -> tuple[str, ...]:
    if sys.platform == "win32":
        return (f"{_MODULE_NAME}.pyd", f"{_MODULE_NAME}.dll")
    return (f"{_MODULE_NAME}.so",)


def _search_dirs() -> list[Path]:
    dirs: list[Path] = []
    override = os.environ.get(_ENV_VAR, "").strip()
    if override:
        path = Path(override).expanduser()
        dirs.append(path if path.is_dir() else path.parent)
    frozen_base = getattr(sys, "_MEIPASS", "")
    if frozen_base:
        dirs.append(Path(frozen_base))
    if getattr(sys, "frozen", False):
        dirs.append(Path(sys.executable).resolve().parent)
    root = Path(__file__).resolve().parent.parent
    dirs.extend((root / "native", root / "native" / "target" / "release"))

    unique: list[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        key = os.path.normcase(os.path.abspath(str(directory)))
        if key not in seen:
            seen.add(key)
            unique.append(directory)
    return unique


def _candidates() -> list[Path]:
    candidates: list[Path] = []
    override = os.environ.get(_ENV_VAR, "").strip()
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            candidates.append(path)
    for directory in _search_dirs():
        for name in _artifact_names():
            candidate = directory / name
            if candidate.is_file():
                candidates.append(candidate)
    return candidates


def load() -> Optional[Any]:
    """Devuelve el módulo nativo cargado, o ``None`` si no está disponible."""
    global _LOADED, _MODULE
    if _LOADED:
        return _MODULE
    _LOADED = True
    for path in _candidates():
        try:
            loader = ExtensionFileLoader(_MODULE_NAME, str(path))
            spec = spec_from_loader(_MODULE_NAME, loader)
            if spec is None:
                continue
            module = module_from_spec(spec)
            loader.exec_module(module)
        except Exception as exc:  # frontera opcional: nunca debe impedir arrancar
            _LOG.warning("No se pudo cargar %s: %s", path, exc)
            continue
        if callable(getattr(module, "read_track", None)):
            _MODULE = module
            break
    return _MODULE


def is_available() -> bool:
    return load() is not None


def read_track(path: str) -> Optional[tuple[dict[str, Any], Optional[bytes]]]:
    """Lee tags y portada en una sola apertura, o ``None`` si no aplica.

    ``None`` significa que el llamador debe usar Mutagen: no hay módulo,
    la ruta está vacía o la extensión rechazó el archivo.
    """
    module = load()
    if module is None or not path:
        return None
    try:
        fields, cover = module.read_track(str(path))
    except Exception:  # archivo inválido o formato no soportado por Lofty
        return None
    if not isinstance(fields, dict):
        return None
    metadata = {str(key): value for key, value in fields.items() if value not in (None, "")}
    raw_cover = bytes(cover) if cover else None
    return metadata, raw_cover


def reset_for_tests() -> None:
    """Permite a las pruebas simular presencia o ausencia del artefacto."""
    global _LOADED, _MODULE
    _LOADED = False
    _MODULE = None
