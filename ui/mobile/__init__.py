"""ui/mobile — Capa de interfaz compacta y Android para Melomaniac.

Centraliza la detección defensiva de plataforma/modo compacto (delegando a
``core.platform`` cuando esté disponible, con fallback de firma idéntica para
entornos aislados) y expone los componentes del shell móvil.
"""

from __future__ import annotations

import os
import re
import sys
from typing import Any, Sequence

from ui.theme.tokens import MOBILE_COMPACT_BP

_MOBILE_PREVIEW_FALLBACK: bool = False
_MOBILE_ARG_RE = re.compile(r"^--mobile(?:=(\d+)x(\d+))?$", re.IGNORECASE)


def _fallback_is_android(page: Any = None) -> bool:
    if page is not None:
        plat = getattr(page, "platform", None)
        plat_name = str(getattr(plat, "value", plat) or "").lower()
        if plat_name == "android":
            return True
    if os.environ.get("FLET_APP_STORAGE_DATA"):
        return True
    if sys.platform == "android" or os.environ.get("ANDROID_ROOT"):
        return True
    return False


def _fallback_parse_mobile_args(argv: Sequence[str] | None = None) -> tuple[int, int] | None:
    args = list(sys.argv[1:] if argv is None else argv)
    for arg in args:
        m = _MOBILE_ARG_RE.match(str(arg).strip())
        if not m:
            continue
        if m.group(1) and m.group(2):
            w = max(280, int(m.group(1)))
            h = max(480, int(m.group(2)))
            return (w, h)
        return (390, 844)
    return None


def _fallback_set_mobile_preview(enabled: bool) -> None:
    global _MOBILE_PREVIEW_FALLBACK
    _MOBILE_PREVIEW_FALLBACK = bool(enabled)


def _fallback_is_mobile_preview() -> bool:
    return _MOBILE_PREVIEW_FALLBACK


def _fallback_is_compact(page: Any = None, threshold: int = MOBILE_COMPACT_BP) -> bool:
    if is_android(page):
        return True
    if is_mobile_preview():
        return True
    if page is not None:
        raw_w = getattr(page, "width", None)
        if not raw_w:
            win = getattr(page, "window", None)
            raw_w = getattr(win, "width", None)
        try:
            w = float(raw_w or 0)
        except (TypeError, ValueError):
            w = 0.0
        if 0 < w < threshold:
            return True
    return False


try:
    from core.platform import (
        is_android,
        is_compact,
        is_mobile_preview,
        parse_mobile_args,
        set_mobile_preview,
    )
except ImportError:
    is_android = _fallback_is_android
    is_compact = _fallback_is_compact
    is_mobile_preview = _fallback_is_mobile_preview
    parse_mobile_args = _fallback_parse_mobile_args
    set_mobile_preview = _fallback_set_mobile_preview


__all__ = [
    "is_android",
    "is_compact",
    "is_mobile_preview",
    "parse_mobile_args",
    "set_mobile_preview",
]
