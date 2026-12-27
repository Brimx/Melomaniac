"""Temas personalizados: cuatro colores base y el resto de la paleta derivado.

Puro (sin Flet ni ``tokens``): ``tokens`` importa este módulo y aplica el
resultado como cualquier otro tema.
"""

from __future__ import annotations

import re

CUSTOM_PREFIX = "custom:"
# Orden en el editor. Cada color tiene una sola responsabilidad.
CORE_KEYS: tuple[str, ...] = ("bg", "surface", "accent", "text")
_LIGHT_LUMINANCE = 0.35
_HEX_RE = re.compile(r"^#?(?:[0-9a-fA-F]{2})?([0-9a-fA-F]{6})$")


def normalize_hex(value: object) -> str | None:
    """``#RRGGBB`` desde ``RRGGBB``, ``#AARRGGBB`` o ``#RRGGBB``; ``None`` si no es un color."""
    found = _HEX_RE.match(str(value or "").strip())
    return f"#{found.group(1).upper()}" if found else None


def _rgb(color: str) -> tuple[int, int, int]:
    raw = color[-6:]
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def mix(a: str, b: str, weight_b: float) -> str:
    pairs = zip(_rgb(a), _rgb(b))
    return "#" + "".join(f"{round(x * (1 - weight_b) + y * weight_b):02X}" for x, y in pairs)


def luminance(color: str) -> float:
    def channel(v: int) -> float:
        c = v / 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(v) for v in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def ensure_contrast(color: str, backgrounds: tuple[str, ...], minimum: float) -> str:
    """Acerca ``color`` a blanco o negro hasta leerse sobre todos los ``backgrounds``."""
    def worst(c: str) -> float:
        return min(contrast(c, bg) for bg in backgrounds)

    if worst(color) >= minimum:
        return color
    target = max(("#FFFFFF", "#000000"), key=worst)
    for step in range(1, 21):
        candidate = mix(color, target, step / 20)
        if worst(candidate) >= minimum:
            return candidate
    return target


def is_light(bg: str) -> bool:
    return luminance(bg) > _LIGHT_LUMINANCE


def derive_palette(bg: str, surface: str, accent: str, text: str) -> dict[str, str]:
    """Overrides de tokens (``#FFRRGGBB``) a partir de los cuatro colores base."""
    light = is_light(bg)
    toward = "#000000" if light else "#FFFFFF"
    # Superficie igual al fondo dejaría tarjetas invisibles y colores repetidos.
    if contrast(surface, bg) < 1.05:
        surface = mix(surface, toward, 0.07)
    text = ensure_contrast(text, (bg, surface), 4.5)
    accent = ensure_contrast(accent, (surface,), 3.0)
    on_accent = max(("#FFFFFF", "#0B0B10"), key=lambda c: contrast(c, accent))
    palette = {
        "ACCENT": accent,
        "ACCENT_HOVER": mix(accent, toward, 0.20),
        "ACCENT_DIM": mix(accent, "#FFFFFF" if light else "#000000", 0.28),
        "ACCENT_HALO": mix(surface, accent, 0.18 if light else 0.28),
        "ON_ACCENT": on_accent,
        "BG_DEEP": bg,
        "BG_INSET": bg,
        "BG_PANEL": mix(bg, surface, 0.5),
        "BG_SURFACE": surface,
        "SIDEBAR_BG": mix(bg, surface, 0.7),
        "SKELETON_DARK": mix(bg, surface, 0.7),
        "BG_LIST": mix(surface, text, 0.03),
        "BG_INPUT": mix(surface, text, 0.03),
        "BG_HOVER": mix(surface, text, 0.08),
        "CHIP_BG": mix(surface, text, 0.08),
        "BORDER_CONTROL": ensure_contrast(mix(surface, text, 0.40), (surface,), 3.0),
        "BORDER_LIGHT": mix(surface, text, 0.28),
        "BORDER_MUTED": mix(surface, text, 0.17),
        "BORDER_ROW": mix(surface, text, 0.12),
        "TEXT_PRIMARY": text,
        "TEXT_MUTED": ensure_contrast(mix(text, surface, 0.40), (surface,), 4.5),
        "TEXT_DIM": mix(text, surface, 0.65),
        "DECOR_LINE": mix(text, surface, 0.65),
        "SHADOW_INK": mix(accent, bg, 0.45),
        "SHADOW_INK_2": mix(accent, bg, 0.72),
    }
    out = {key: f"#FF{value[1:]}" for key, value in palette.items()}
    if light:
        ink = text[1:]
        out.update({
            "PAPER_BG": f"#FF{surface[1:]}",
            "OVERLAY_06": f"#0A{ink}", "OVERLAY_08": f"#0F{ink}", "OVERLAY_10": f"#14{ink}",
            "OVERLAY_14": f"#1F{ink}", "OVERLAY_18": f"#29{ink}",
            "SUCCESS": "#FF0F7A52", "WARNING": "#FFA66300", "ERROR_COL": "#FFC42B2B",
            "WARN_BG": "#1AA66300", "WARN_BORDER": "#55A66300",
        })
    return out


def clean_theme(raw: object) -> dict[str, str] | None:
    """Valida una entrada guardada; ``None`` si le falta un color o el id."""
    if not isinstance(raw, dict):
        return None
    theme_id = str(raw.get("id") or "").strip().lower()
    colors = {key: normalize_hex(raw.get(key)) for key in CORE_KEYS}
    if not theme_id.startswith(CUSTOM_PREFIX) or not all(colors.values()):
        return None
    return {"id": theme_id, "name": str(raw.get("name") or "").strip()[:32] or theme_id, **colors}
