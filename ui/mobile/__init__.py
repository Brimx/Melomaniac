"""ui/mobile — Capa de interfaz compacta y Android para Melomaniac.

Re-exporta la detección canónica de plataforma/modo compacto desde
``core.platform`` (fuente única).
"""

from __future__ import annotations

from core.platform import (
    is_android,
    is_compact,
    is_mobile_preview,
    parse_mobile_args,
    set_mobile_preview,
)

__all__ = [
    "is_android",
    "is_compact",
    "is_mobile_preview",
    "parse_mobile_args",
    "set_mobile_preview",
]
