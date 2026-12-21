"""Identidades locales opacas. Nunca se usan por sí solas para autorizar una escritura."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata

from core.models import Track
from engine.normalizer import normalize_isrc


def canonical(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _key(kind: str, *parts: object) -> str:
    data = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode()
    return f"{kind}:" + hashlib.sha256(data).hexdigest()


def source_ref(track: Track, *, account_ref: str = "") -> str:
    """La ruta local prevalece sobre los índices numéricos de parsers de playlist."""
    platform = canonical(track.platform)
    path = track.source_path or ""
    if path and "://" not in path:
        return _key("file", os.path.normcase(os.path.normpath(path)))
    if track.id and "://" not in str(track.id):
        return _key("track", platform, account_ref, str(track.id))
    return _key("unresolved", platform, account_ref, canonical(track.name),
                canonical(track.artist), canonical(track.album), track.duration_ms)


def recording_ref(track: Track) -> str:
    """Agrupa códigos compatibles. Sin código fiable conserva el espacio del proveedor."""
    isrc = normalize_isrc(track.isrc)
    artist = canonical(track.artist)
    if not isrc or not re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", isrc) or not artist:
        return source_ref(track)
    title = canonical(track.name)
    variants = re.findall(r"\b(?:live|directo|remix|remaster(?:ed)?|acoustic|instrumental|demo|clean|edit)\b", title)
    return _key("isrc", isrc, artist, title if variants else "", bool(track.is_explicit))
