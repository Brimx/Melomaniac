"""core/platform.py — Detección de plataforma móvil/Android y helpers de almacenamiento.

Módulo puro (sin importar Flet al cargar) consumido por ``ui``, ``core``,
``services`` y ``engine`` para adaptar comportamiento entre escritorio y Android,
así como el modo vista previa móvil (``--mobile`` / ``--mobile=WxH``).
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Any, Sequence

DEFAULT_MOBILE_SIZE: tuple[int, int] = (390, 844)
_MOBILE_DIM_RE = re.compile(r"^(\d+)[xX](\d+)$")
_mobile_preview: bool = False


def get_storage_data_dir() -> Path | None:
    """Devuelve la ruta de ``FLET_APP_STORAGE_DATA`` si está definida."""
    raw = os.environ.get("FLET_APP_STORAGE_DATA", "").strip()
    return Path(raw) if raw else None


def get_storage_cache_dir() -> Path | None:
    """Devuelve la ruta de ``FLET_APP_STORAGE_CACHE`` si está definida."""
    raw = os.environ.get("FLET_APP_STORAGE_CACHE", "").strip()
    return Path(raw) if raw else None


def get_storage_temp_dir() -> Path | None:
    """Devuelve la ruta de ``FLET_APP_STORAGE_TEMP`` si está definida."""
    raw = os.environ.get("FLET_APP_STORAGE_TEMP", "").strip()
    return Path(raw) if raw else None


def _page_is_android(page: Any) -> bool:
    if page is None:
        return False
    platform = getattr(page, "platform", None)
    if platform is None:
        return False
    value = getattr(platform, "value", platform)
    return str(value).strip().lower() in ("android", "pageplatform.android")


def is_android(page: Any = None) -> bool:
    """Detecta si la aplicación corre en Android.

    Comprueba ``page.platform == ft.PagePlatform.ANDROID`` (cuando se pasa
    ``page``), la variable ``FLET_APP_STORAGE_DATA``, ``sys.platform == "android"``
    o la variable ``ANDROID_ROOT``.
    """
    if _page_is_android(page):
        return True
    if os.environ.get("FLET_APP_STORAGE_DATA", "").strip():
        return True
    if sys.platform == "android":
        return True
    if os.environ.get("ANDROID_ROOT", "").strip():
        return True
    return False


def parse_mobile_args(argv: Sequence[str] | None = None) -> tuple[int, int] | None:
    """Parsea ``--mobile`` y ``--mobile=WxH`` desde argumentos CLI.

    Devuelve ``(390, 844)`` para ``--mobile``, ``(W, H)`` para ``--mobile=WxH``
    con dimensiones positivas, o ``None`` si la bandera no está presente.
    """
    args = sys.argv[1:] if argv is None else list(argv)
    for arg in args:
        if arg == "--mobile":
            return DEFAULT_MOBILE_SIZE
        if arg.startswith("--mobile="):
            spec = arg.split("=", 1)[1].strip()
            match = _MOBILE_DIM_RE.match(spec)
            if match:
                width = int(match.group(1))
                height = int(match.group(2))
                if width > 0 and height > 0:
                    return (width, height)
            return DEFAULT_MOBILE_SIZE
    return None


def set_mobile_preview(enabled: bool) -> None:
    """Activa o desactiva el modo vista previa móvil en escritorio."""
    global _mobile_preview
    _mobile_preview = bool(enabled)


def is_mobile_preview() -> bool:
    """Indica si el modo vista previa móvil está activo."""
    return _mobile_preview


def is_compact(page: Any = None, threshold: int = 600) -> bool:
    """Indica si la UI debe usar diseño compacto (móvil/ventana estrecha)."""
    if is_android(page) or is_mobile_preview():
        return True
    if page is not None:
        width = getattr(page, "width", None)
        if not width:
            win = getattr(page, "window", None)
            width = getattr(win, "width", None) if win is not None else None
        if isinstance(width, (int, float)) and width > 0 and width < threshold:
            return True
    return False


__all__ = [
    "DEFAULT_MOBILE_SIZE",
    "get_storage_cache_dir",
    "get_storage_data_dir",
    "get_storage_temp_dir",
    "is_android",
    "is_compact",
    "is_mobile_preview",
    "parse_mobile_args",
    "set_mobile_preview",
]
