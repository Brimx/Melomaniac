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
import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path
from string import Formatter
from typing import Any

SUPPORTED_LANGUAGES: tuple[str, ...] = ("auto", "es", "en")
_CATALOG_LANGUAGES: tuple[str, ...] = ("es", "en")
_DEFAULT_LANGUAGE = "es"

_LOCK = threading.RLock()
_ACTIVE_LANGUAGE: str | None = None
_CATALOGS: dict[str, dict[str, str]] = {}
_LOGGER = logging.getLogger(__name__)
_FORMATTER = Formatter()
_FORMAT_ERRORS = (ValueError, KeyError, IndexError, AttributeError, TypeError)


class _SafeFormatDict(dict):
    """Mantiene ``{clave}`` intacto si falta algún placeholder en ``kwargs``."""

    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _locale_base(value: str | None) -> str:
    return re.split(r"[-_.@]", str(value or "").strip().lower(), maxsplit=1)[0]


def normalize_language(value: str | None) -> str:
    """Normaliza la preferencia persistida y acepta variantes regionales."""
    base = _locale_base(value)
    return base if base in _CATALOG_LANGUAGES else "auto"


def _command_output(*args: str) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=2, check=False).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _platform_language() -> str:
    """Idioma de la interfaz del SO donde ``locale`` no lo da en formato ISO.

    ``locale.getlocale()`` devuelve ``English_United States`` en Windows (y la
    región, no el idioma de la interfaz) y nada en Android ni en apps de macOS.
    """
    if sys.platform == "win32":
        import ctypes

        try:
            return _locale_base(locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage()))
        except (AttributeError, OSError):
            return ""
    if hasattr(sys, "getandroidapilevel"):
        for prop in ("persist.sys.locale", "ro.product.locale"):
            if base := _locale_base(_command_output("/system/bin/getprop", prop)):
                return base
    elif sys.platform == "darwin":
        languages = re.findall(r"[A-Za-z][\w-]*", _command_output("defaults", "read", "-g", "AppleLanguages"))
        return _locale_base(languages[0]) if languages else ""
    return ""


def _resolve_system_language() -> str:
    for candidate in os.environ.get("LANGUAGE", "").split(":"):
        base = _locale_base(candidate)
        if base in _CATALOG_LANGUAGES:
            return base
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        base = _locale_base(os.environ.get(key))
        if base and base not in ("c", "posix"):
            return base if base in _CATALOG_LANGUAGES else _DEFAULT_LANGUAGE
    if base := _platform_language():
        return base if base in _CATALOG_LANGUAGES else _DEFAULT_LANGUAGE
    try:
        lang_code = locale.getlocale()[0]
    except ValueError:
        lang_code = None
    base = _locale_base(lang_code)
    return base if base in _CATALOG_LANGUAGES else _DEFAULT_LANGUAGE


def _resolve_language(lang: str) -> str:
    """Normaliza ``lang`` a un código de catálogo activo ('es' o 'en')."""
    norm = normalize_language(lang)
    return _resolve_system_language() if norm == "auto" else norm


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

        paths = _candidate_catalog_paths(lang)
        for path in paths:
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict) or not raw or not all(
                    isinstance(value, str) and value.strip() for value in raw.values()
                ):
                    raise ValueError("expected a nonempty object of translation strings")
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as exc:
                _LOGGER.warning("Could not read translation catalog %s: %s", path, exc)
                continue
            _CATALOGS[lang] = raw
            return raw

        _LOGGER.error("Translation catalog %r unavailable. Searched: %s", lang, paths)
        _CATALOGS[lang] = {}
        return _CATALOGS[lang]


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
    arguments = _SafeFormatDict(kwargs)
    try:
        return template.format_map(arguments)
    except _FORMAT_ERRORS:
        pass
    try:
        fields = list(_FORMATTER.parse(template))
    except ValueError:
        return template
    parts = []
    for literal, field, spec, conversion in fields:
        parts.append(literal)
        if field is None:
            continue
        placeholder = "{" + field
        if conversion:
            placeholder += "!" + conversion
        if spec:
            placeholder += ":" + spec
        placeholder += "}"
        try:
            value = placeholder.format_map(arguments)
        except _FORMAT_ERRORS:
            value = placeholder
        parts.append(value)
    return "".join(parts)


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
    if isinstance(n, bool) or (isinstance(n, float) and n.is_integer()):
        n = int(n)
    key = key_one if n == 1 else key_other
    return t(key, n=n, **kwargs)
