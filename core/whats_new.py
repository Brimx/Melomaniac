"""
core/whats_new.py — Catálogo y reglas del diálogo «Novedades» por versión
═════════════════════════════════════════════════════════════════════════
Dominio puro sin dependencias de Flet, UI ni servicios. Lee los archivos
``resources/whats_new/<lang>.json`` (compatible con ``sys._MEIPASS`` en builds
empaquetados) y resuelve el idioma activo con fallback seguro a ``en`` y ``es``,
listo para incorporar nuevos locales (``pt``, ``it``, etc.) sin tocar código.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import logging
from pathlib import Path
import re
import sys
import threading
from typing import Any

from core.config import APP_VERSION
from core.i18n import get_language

VALID_WHATS_NEW_KINDS: tuple[str, ...] = ("feat", "fix", "improvement")
_FALLBACK_LANGUAGES: tuple[str, ...] = ("en", "es")

_LOCK = threading.RLock()
_CATALOGS: dict[str, dict[str, Any]] = {}
_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True)
class WhatsNewItem:
    """Una tarjeta individual dentro del diálogo de novedades."""

    kind: str
    title: str
    body: str
    icon: str = "SPARKLE"


@dataclass(frozen=True)
class WhatsNewRelease:
    """Conjunto de novedades orientadas al usuario para una versión dada."""

    version: str
    headline: str
    summary: str
    items: tuple[WhatsNewItem, ...]


@dataclass(frozen=True)
class WhatsNewHistoryEntry:
    """Una versión del historial de novedades y su estado para el usuario."""

    release: WhatsNewRelease
    is_current: bool
    unseen: bool


def _version_key(version: str) -> tuple[int, ...] | None:
    """Parte numérica comparable de ``version``; ignora sufijos como ``-rc7``."""
    match = re.match(r"\s*[vV]?(\d+(?:\.\d+)*)", str(version or ""))
    if match is None:
        return None
    parts = tuple(int(part) for part in match.group(1).split("."))
    return parts + (0,) * (3 - len(parts))


def _candidate_catalog_paths(lang: str) -> list[Path]:
    """Rutas candidatas para ``resources/whats_new/<lang>.json`` en dev y builds."""
    filename = f"{lang}.json"
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "resources" / "whats_new" / filename)
    candidates.append(
        Path(__file__).resolve().parent.parent / "resources" / "whats_new" / filename
    )
    try:
        candidates.append(
            Path(sys.executable).resolve().parent / "resources" / "whats_new" / filename
        )
    except Exception:
        pass
    return candidates


def _load_catalog(lang: str) -> dict[str, Any]:
    """Carga perezosa y cacheada del catálogo ``resources/whats_new/<lang>.json``."""
    norm = str(lang or "").strip().lower()
    if not norm:
        return {}
    with _LOCK:
        cached = _CATALOGS.get(norm)
        if cached is not None:
            return cached
        for path in _candidate_catalog_paths(norm):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("expected a JSON object keyed by version")
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as exc:
                _LOGGER.warning("Could not read whats_new catalog %s: %s", path, exc)
                continue
            _CATALOGS[norm] = raw
            return raw
        _CATALOGS[norm] = {}
        return {}


def clear_whats_new_cache() -> None:
    """Limpia la caché en memoria (útil en tests)."""
    with _LOCK:
        _CATALOGS.clear()


def _parse_release(version: str, raw: Any) -> WhatsNewRelease | None:
    if not isinstance(raw, dict):
        return None
    headline = str(raw.get("headline") or "").strip()
    summary = str(raw.get("summary") or "").strip()
    raw_items = raw.get("items")
    if not headline or not isinstance(raw_items, list):
        return None
    items: list[WhatsNewItem] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        body = str(entry.get("body") or "").strip()
        if not title or not body:
            continue
        kind = str(entry.get("kind") or "improvement").strip().lower()
        if kind not in VALID_WHATS_NEW_KINDS:
            kind = "improvement"
        icon = str(entry.get("icon") or "SPARKLE").strip().upper() or "SPARKLE"
        items.append(WhatsNewItem(kind=kind, title=title, body=body, icon=icon))
    if not items:
        return None
    return WhatsNewRelease(
        version=version,
        headline=headline,
        summary=summary,
        items=tuple(items),
    )


def get_whats_new(
    version: str | None = None,
    lang: str | None = None,
) -> WhatsNewRelease | None:
    """Resuelve las novedades para ``version`` (default ``APP_VERSION``) y ``lang``."""
    target_version = str(version or APP_VERSION).strip()
    if not target_version:
        return None
    active_lang = str(lang or get_language()).strip().lower()
    probe_order: list[str] = []
    for code in (active_lang, *_FALLBACK_LANGUAGES):
        if code and code not in probe_order:
            probe_order.append(code)
    for code in probe_order:
        catalog = _load_catalog(code)
        parsed = _parse_release(target_version, catalog.get(target_version))
        if parsed is not None:
            return parsed
    return None


def get_whats_new_history(
    current_version: str,
    last_seen_version: str = "",
    lang: str | None = None,
    limit: int = 3,
) -> tuple[WhatsNewHistoryEntry, ...]:
    """Versión instalada y anteriores catalogadas, de la más nueva a la más antigua.

    ``limit`` es el total de entradas. Sin ``last_seen_version`` solo la
    instalada cuenta como no vista.
    """
    current = _version_key(current_version)
    if current is None:
        return ()
    seen = _version_key(last_seen_version)
    active_lang = str(lang or get_language()).strip().lower()
    candidates: dict[tuple[int, ...], str] = {}
    for code in (active_lang, *_FALLBACK_LANGUAGES):
        for version in _load_catalog(code):
            key = _version_key(version)
            if key is not None and key <= current:
                candidates.setdefault(key, version)
    entries: list[WhatsNewHistoryEntry] = []
    for key in sorted(candidates, reverse=True):
        if len(entries) >= limit:
            break
        release = get_whats_new(candidates[key], lang=active_lang)
        if release is None:
            continue
        is_current = key == current
        unseen = is_current if seen is None else key > seen
        entries.append(WhatsNewHistoryEntry(release, is_current, unseen))
    return tuple(entries)


def should_show_whats_new(
    current_version: str,
    last_seen_version: str,
    *,
    onboarding_done: bool,
    lang: str | None = None,
) -> bool:
    """Indica si debe abrirse automáticamente el diálogo de novedades al iniciar."""
    if not onboarding_done:
        return False
    cur = str(current_version or "").strip()
    seen = str(last_seen_version or "").strip()
    if not cur or seen == cur:
        return False
    return get_whats_new(cur, lang=lang) is not None
