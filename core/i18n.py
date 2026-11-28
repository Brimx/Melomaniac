"""
core/i18n.py — Motor mínimo de internacionalización (ES / EN)
═════════════════════════════════════════════════════════════
Dominio puro sin dependencias de Flet, UI ni servicios. Carga de forma perezosa
los catálogos JSON en ``resources/i18n/<lang>.json`` (compatible con
``sys._MEIPASS`` en builds empaquetados), resuelve ``"auto"`` contra el locale
del sistema y expone ``t()`` y ``tn()`` con fallback seguro a ``"es"``.
"""

from __future__ import annotations

import json
import locale
import sys
import threading
from pathlib import Path
from typing import Any

SUPPORTED_LANGUAGES: tuple[str, ...] = ("auto", "es", "en")
_CATALOG_LANGUAGES: tuple[str, ...] = ("es", "en")
_DEFAULT_LANGUAGE = "es"

_LOCK = threading.RLock()
_ACTIVE_LANGUAGE: str | None = None
_CATALOGS: dict[str, dict[str, str]] = {}


class _SafeFormatDict(dict):
    """Mantiene ``{clave}`` intacto si falta algún placeholder en ``kwargs``."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _resolve_system_language() -> str:
    """Resuelve el idioma del sistema vía ``locale.getlocale()`` ('en' o 'es')."""
    try:
        lang_code = locale.getlocale()[0]
    except Exception:
        lang_code = None
    if lang_code and str(lang_code).strip().lower().startswith("en"):
        return "en"
    return _DEFAULT_LANGUAGE


def _resolve_language(lang: str) -> str:
    """Normaliza ``lang`` a un código de catálogo activo ('es' o 'en')."""
    norm = str(lang or "auto").strip().lower()
    if norm == "auto":
        return _resolve_system_language()
    if norm in _CATALOG_LANGUAGES:
        return norm
    return _DEFAULT_LANGUAGE


def _candidate_catalog_paths(lang: str) -> list[Path]:
    """Rutas candidatas para ``resources/i18n/<lang>.json`` en dev y empaquetado."""
    filename = f"{lang}.json"
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "resources" / "i18n" / filename)
    candidates.append(Path(__file__).resolve().parent.parent / "resources" / "i18n" / filename)
    try:
        candidates.append(Path(sys.executable).resolve().parent / "resources" / "i18n" / filename)
    except Exception:
        pass
    return candidates


def _load_catalog(lang: str) -> dict[str, str]:
    """Carga perezosa y cacheada del catálogo ``lang``."""
    with _LOCK:
        cached = _CATALOGS.get(lang)
        if cached is not None:
            return cached

    loaded: dict[str, str] = {}
    for path in _candidate_catalog_paths(lang):
        try:
            if not path.is_file():
                continue
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                loaded = {str(k): str(v) for k, v in raw.items()}
                break
        except (OSError, ValueError):
            continue

    with _LOCK:
        _CATALOGS[lang] = loaded
        return loaded


def set_language(lang: str) -> str:
    """Fija el idioma activo ('auto', 'es', 'en') y devuelve el resuelto ('es'|'en')."""
    resolved = _resolve_language(lang)
    with _LOCK:
        global _ACTIVE_LANGUAGE
        _ACTIVE_LANGUAGE = resolved
    return resolved


def get_language() -> str:
    """Devuelve el idioma activo resuelto ('es' o 'en')."""
    with _LOCK:
        global _ACTIVE_LANGUAGE
        if _ACTIVE_LANGUAGE is None:
            _ACTIVE_LANGUAGE = _resolve_system_language()
        return _ACTIVE_LANGUAGE


def _format_safe(template: str, kwargs: dict[str, Any]) -> str:
    if not kwargs:
        return template
    try:
        return template.format_map(_SafeFormatDict(kwargs))
    except (ValueError, IndexError):
        return template


def t(key: str, **kwargs: Any) -> str:
    """Traduce ``key`` usando el catálogo activo con fallback a ``es`` y a ``key``."""
    lang = get_language()
    catalog = _load_catalog(lang)
    text = catalog.get(key)
    if text is None and lang != _DEFAULT_LANGUAGE:
        text = _load_catalog(_DEFAULT_LANGUAGE).get(key)
    if text is None:
        text = key
    return _format_safe(text, kwargs)


def tn(key_one: str, key_other: str, n: int, **kwargs: Any) -> str:
    """Selecciona forma singular (``n == 1``) o plural e interpola ``n``."""
    key = key_one if n == 1 else key_other
    merged = {**kwargs, "n": n}
    return t(key, **merged)
