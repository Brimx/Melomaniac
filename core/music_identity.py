"""Identidades locales opacas. Nunca se usan por sí solas para autorizar una escritura."""
from __future__ import annotations

import hashlib
import json
import os
import re
import unicodedata
from collections.abc import Iterable

from core.models import Track
from engine.classical import classical_match
from engine.download_matching import _artist_parts, _fold_match_text, _recording_qualifiers
from engine.normalizer import core_title, normalize_isrc

_ISRC_RE = re.compile(r"[A-Z]{2}[A-Z0-9]{3}\d{7}")
# Marcadores que solo nombran una edición: no convierten la canción en otra.
_WEAK_VERSIONS = frozenset({"version", "edit", "edition"})
_SUFFIX_RE = re.compile(r"[\[(]|\s+[-–—]\s+")
_CREDIT_RE = re.compile(r"\s*[\[(]([^\[\]()]+)[\])]")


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
    if not isrc or not _ISRC_RE.fullmatch(isrc) or not artist:
        return source_ref(track)
    title = canonical(track.name)
    variants = re.findall(r"\b(?:live|directo|remix|remaster(?:ed)?|acoustic|instrumental|demo|clean|edit)\b", title)
    return _key("isrc", isrc, artist, title if variants else "", bool(track.is_explicit))


def _valid_isrc(track: Track) -> str:
    isrc = normalize_isrc(track.isrc) or ""
    return isrc if _ISRC_RE.fullmatch(isrc) else ""


def _plain(text: str) -> str:
    """Solo letras y números separados por un espacio, en cualquier escritura."""
    folded = _fold_match_text(text).replace("'", "").replace("’", "")
    return " ".join("".join(
        c if c.isalnum() or unicodedata.category(c).startswith("M") else " " for c in folded
    ).split())


def _title_keys(track: Track) -> tuple[str, str, frozenset[str]]:
    """Título núcleo, título base sin sufijos y calificadores que distinguen grabaciones."""
    credited = set(map("".join, _artists(track.artist)))
    # Un paréntesis que solo repite artistas de la pista es un crédito, no parte del título.
    name = _CREDIT_RE.sub(
        lambda m: "" if set(map("".join, _artists(m[1]))) <= credited else m[0], track.name or "",
    ).strip() or track.name
    strong = {"live" if q in ("en vivo", "directo") else q for q in _recording_qualifiers(name)}
    key = _plain(core_title(name)) or canonical(name)
    base = _plain(core_title(_SUFFIX_RE.split(name or "")[0]))
    return key, base, frozenset(strong - _WEAK_VERSIONS)


def _artists(raw: str) -> list[tuple[str, ...]]:
    """Artistas acreditados, cada uno como sus palabras."""
    parts = _artist_parts(re.sub(r"\bfeaturing\b", ",", raw or "", flags=re.IGNORECASE))
    return [tuple(_plain(part).split()) or (part,) for part in parts]


def _compare(source: Track, other: Track) -> str | None:
    """``same`` u ``edition`` para dos pistas con título y calificadores compatibles."""
    ours, theirs = _artists(source.artist), _artists(other.artist)
    if not ours or not theirs:
        return None
    lead, other_lead = "".join(ours[0]), "".join(theirs[0])
    known = bool(source.duration_ms and other.duration_ms)
    gap = abs(source.duration_ms - other.duration_ms) if known else 0
    # Misma obra con otros intérpretes: el compositor en común no la hace la misma pista.
    # La duración se juzga abajo, con el margen propio de la sincronización.
    if classical_match(source.name, source.artist, other.name, other.artist, 0.0) is False:
        return None
    if lead not in map("".join, theirs) and other_lead not in map("".join, ours):
        # «Juan Luis Guerra» y «Juan Luis Guerra 4.40»: solo con la duración casi exacta.
        short, long = sorted((ours[0], theirs[0]), key=len)
        return "same" if known and gap <= 2000 and long[:len(short)] == short else None
    if known:
        return "same" if gap <= max(2000, source.duration_ms * 0.03) else "edition"
    a, b = _valid_isrc(source), _valid_isrc(other)
    if (not (a and b and a != b) and canonical(source.name) == canonical(other.name)
            and canonical(source.artist) == canonical(other.artist)):
        return "same"
    return None


class PresenceIndex:
    """Responde si una canción ya está en una lista, sin recorrerla por cada consulta."""

    def __init__(self, entries: Iterable[tuple[str, Track]] = ()) -> None:
        self._exact: dict[object, str] = {}
        self._titles: dict[str, list[tuple]] = {}
        self._bases: dict[str, list[tuple]] = {}
        for ident, track in entries:
            self.add(ident, track)

    @staticmethod
    def _exact_keys(ident: str, track: Track) -> list[object]:
        platform = canonical(track.platform)
        keys: list[object] = [recording_ref(track)]
        keys.extend((platform, value) for value in (ident, track.id) if value)
        if isrc := _valid_isrc(track):
            keys.append(("isrc", isrc))
        return keys

    def add(self, ident: str, track: Track) -> None:
        for key in self._exact_keys(ident, track):
            self._exact.setdefault(key, ident)
        key, base, strong = _title_keys(track)
        entry = (ident, track, key, strong, key == base)
        self._titles.setdefault(key, []).append(entry)
        if base:
            self._bases.setdefault(base, []).append(entry)

    def _compare_titles(self, track: Track):
        key, base, strong = _title_keys(track)
        for ident, other, _, qualifiers, _ in self._titles.get(key, ()):
            if qualifiers == strong:
                yield ident, _compare(track, other)
        # Mismo título base: uno de los dos debe ser el título sin añadidos, para no unir
        # dos subtítulos distintos, y la duración tiene que coincidir casi exactamente.
        for ident, other, other_key, qualifiers, bare in self._bases.get(base, ()):
            if other_key == key or qualifiers != strong or not (bare or key == base):
                continue
            verdict = _compare(track, other)
            if verdict == "same" and not (
                track.duration_ms and other.duration_ms
                and abs(track.duration_ms - other.duration_ms) <= 2000
            ):
                verdict = "edition" if track.duration_ms and other.duration_ms else None
            yield ident, verdict

    def find(self, track: Track) -> str | None:
        """Identificador en la lista de la misma grabación, o ``None``. El aviso explícito no cuenta."""
        for key in self._exact_keys(track.id, track):
            if key in self._exact:
                return self._exact[key]
        return next((ident for ident, verdict in self._compare_titles(track) if verdict == "same"), None)

    def has_other_edition(self, track: Track) -> bool:
        """La lista tiene esta canción con otra duración: añadirla o no lo decide la persona."""
        return self.find(track) is None and any(v == "edition" for _, v in self._compare_titles(track))
