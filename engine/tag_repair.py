"""Detección y propuesta de reparación de metadatos (tags) locales.

Dominio puro: no importa Flet ni módulos de UI/servicios. Nunca escribe en
disco por su cuenta; genera propuestas ``Antes -> Después`` para que el usuario
las revise antes de guardarlas con ``engine.audio_metadata.write_audio_metadata``.
"""

from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Iterable

REPAIRABLE_FIELDS: tuple[str, ...] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "date",
    "track_number",
    "genre",
)

# Géneros estándar ID3v1 + extensiones Winamp (0..147) usados en MP3 antiguos.
# Muchos ripeos viejos guardan "(17)" o "(124)" en TCON en lugar del texto.
_ID3V1_GENRES: dict[int, str] = {
    0: "Blues", 1: "Classic Rock", 2: "Country", 3: "Dance", 4: "Disco",
    5: "Funk", 6: "Grunge", 7: "Hip-Hop", 8: "Jazz", 9: "Metal",
    10: "New Age", 11: "Oldies", 12: "Other", 13: "Pop", 14: "R&B",
    15: "Rap", 16: "Reggae", 17: "Rock", 18: "Techno", 19: "Industrial",
    20: "Alternative", 21: "Ska", 22: "Death Metal", 23: "Pranks",
    24: "Soundtrack", 25: "Euro-Techno", 26: "Ambient", 27: "Trip-Hop",
    28: "Vocal", 29: "Jazz+Funk", 30: "Fusion", 31: "Trance", 32: "Classical",
    33: "Instrumental", 34: "Acid", 35: "House", 36: "Game", 37: "Sound Clip",
    38: "Gospel", 39: "Noise", 40: "Alternative Rock", 41: "Bass", 42: "Soul",
    43: "Punk", 44: "Space", 45: "Meditative", 46: "Instrumental Pop",
    47: "Instrumental Rock", 48: "Ethnic", 49: "Gothic", 50: "Darkwave",
    51: "Techno-Industrial", 52: "Electronic", 53: "Pop-Folk", 54: "Eurodance",
    55: "Dream", 56: "Southern Rock", 57: "Comedy", 58: "Cult", 59: "Gangsta",
    60: "Top 40", 61: "Christian Rap", 62: "Pop/Funk", 63: "Jungle",
    64: "Native American", 65: "Cabaret", 66: "New Wave", 67: "Psychedelic",
    68: "Rave", 69: "Showtunes", 70: "Trailer", 71: "Lo-Fi", 72: "Tribal",
    73: "Acid Punk", 74: "Acid Jazz", 75: "Polka", 76: "Retro", 77: "Musical",
    78: "Rock & Roll", 79: "Hard Rock", 80: "Folk", 81: "Folk-Rock",
    82: "National Folk", 83: "Swing", 84: "Fast Fusion", 85: "Bebop",
    86: "Latin", 87: "Revival", 88: "Celtic", 89: "Bluegrass", 90: "Avantgarde",
    91: "Gothic Rock", 92: "Progressive Rock", 93: "Psychedelic Rock",
    94: "Symphonic Rock", 95: "Slow Rock", 96: "Big Band", 97: "Chorus",
    98: "Easy Listening", 99: "Acoustic", 100: "Humour", 101: "Speech",
    102: "Chanson", 103: "Opera", 104: "Chamber Music", 105: "Sonata",
    106: "Symphony", 107: "Booty Bass", 108: "Primus", 109: "Porn Groove",
    110: "Satire", 111: "Slow Jam", 112: "Club", 113: "Tango", 114: "Samba",
    115: "Folklore", 116: "Ballad", 117: "Power Ballad", 118: "Rhythmic Soul",
    119: "Freestyle", 120: "Duet", 121: "Punk Rock", 122: "Drum Solo",
    123: "A Cappella", 124: "Euro-House", 125: "Dance Hall", 126: "Goa",
    127: "Drum & Bass", 128: "Club-House", 129: "Hardcore", 130: "Terror",
    131: "Indie", 132: "BritPop", 133: "Negerpunk", 134: "Polsk Punk",
    135: "Beat", 136: "Christian Gangsta Rap", 137: "Heavy Metal",
    138: "Black Metal", 139: "Crossover", 140: "Contemporary Christian",
    141: "Christian Rock", 142: "Merengue", 143: "Salsa", 144: "Thrash Metal",
    145: "Anime", 146: "JPop", 147: "Synthpop",
}

_PLACEHOLDER_ARTISTS = frozenset({
    "",
    "unknown",
    "unknown artist",
    "desconocido",
    "artista desconocido",
    "sin artista",
    "n/a",
    "none",
    "null",
    "various",
    "various artists",
    "varios artistas",
    "track",
})

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f\u200b-\u200f\ufeff]+")

# Prefijo numérico de playlist con separador explícito:
# "01 - Artista - Título", "01. Título", "12) Título", "#03 Título", "[04] Título", "02_Título"
# Nunca coincide con "1979", "21 Guns", "7 Rings", "505" ni "24K Magic".
_TRACK_PREFIX_RE = re.compile(
    r"^\s*(?:"
    r"#\s*(?P<num_hash>\d{1,3})\s*(?:[-–—.):]|\s+)\s*"
    r"|\[\s*(?P<num_brk>\d{1,3})\s*\]\s*(?:[-–—.):]|\s)*\s*"
    r"|(?P<num_sep>\d{1,3})\s*(?:[.)]|\s+[-–—]\s+|[-–—]\s+|_)\s*"
    r")(?P<rest>.+?)\s*$"
)

# Etiquetas de ruido de descarga/YouTube/ripping que NO forman parte del título real.
# Conserva (Remix), (Live), (Acoustic), (Instrumental), (Demo), (feat. ...), (Remastered), etc.
_DOWNLOAD_NOISE_BRACKET_RE = re.compile(
    r"\s*[\(\[]"
    r"\s*(?:"
    r"(?:official\s+)?(?:music\s+|lyric\s+|lyrics\s+|hd\s+|4k\s+|hq\s+)?(?:video|audio|visualizer|mv|m/v)"
    r"|video\s+oficial|audio\s+oficial|letra\s+oficial|con\s+letra|letra|lyrics?"
    r"|hd|hq|4k|uhd|1080p|720p|480p|320\s*kbps|256\s*kbps|192\s*kbps|128\s*kbps|mp3|flac|wav|m4a"
    r"|free\s+download|descarga\s+gratis|download|www\.[^\)\]]+|https?://[^\)\]]+"
    r"|topic|vevo|sub\s+espa[ñn]ol|subtitulada(?:\s+al\s+espa[ñn]ol)?"
    r")\s*"
    r"[\)\]]",
    re.I,
)

_URL_FRAGMENT_RE = re.compile(r"(?:https?://\S+|www\.\S+)", re.I)

# Paréntesis o corchetes vacíos o con solo puntuación basura: "()", "[]", "( )", "(-)", "(/)".
_EMPTY_BRACKETS_RE = re.compile(r"\s*[\(\[]\s*[-–—_/\\|#.,:;]*\s*[\)\]]")

# Símbolos basura claramente no musicales al inicio o final de un campo.
# Conserva signos válidos de puntuación final (?, !, ., ', ") y paréntesis cerrados.
_EDGE_JUNK_PREFIX_RE = re.compile(r"^\s*[#/|\\~•·*]+(?:\s*[-–—]+\s*)?")
_EDGE_JUNK_SUFFIX_RE = re.compile(r"(?:\s*[-–—]+\s*)?[#/|\\~•·*]+\s*$")
_DANGLING_DASH_PREFIX_RE = re.compile(r"^\s*[-–—]\s+")
_DANGLING_DASH_SUFFIX_RE = re.compile(r"\s+[-–—]\s*$")

# Separador "Artista - Título" (requiere espacios alrededor del guion para no
# partir palabras compuestas como "Blink-182", "Jay-Z" o "Spider-Man").
_ARTIST_TITLE_SEP_RE = re.compile(r"\s+[-–—]\s+")

# Códigos ID3v1 de género: "(17)", "(124)", "(17)Rock", "124", "#()/124"
_ID3_GENRE_CODE_RE = re.compile(r"^\s*(?:[#/|\\()\[\]\s]*)\(?(\d{1,3})\)?\s*(.*)$")
_TRACK_NUM_EXTRACT_RE = re.compile(r"^\s*[#(\[]*\s*(\d{1,4})(?:\s*/\s*(\d{1,4}))?\s*[)\]]*\s*$")
_DATE_YEAR_RE = re.compile(r"\b((?:19|20)\d{2})\b")
_ISO_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b")


@dataclass(frozen=True)
class TagRepairOptions:
    """Reglas activables para la propuesta de reparación de metadatos."""

    strip_track_prefix: bool = True
    split_artist_title: bool = True
    invert_split_order: bool = False
    clean_noise: bool = True
    normalize_fields: bool = True


@dataclass(frozen=True)
class TagRepairProposal:
    """Propuesta inmutable de cambios ``before -> after`` para una pista local."""

    path: str
    filename: str
    before: dict[str, str]
    after: dict[str, str]
    changed_fields: tuple[str, ...]
    reasons: tuple[str, ...] = field(default_factory=tuple)

    @property
    def has_changes(self) -> bool:
        return bool(self.changed_fields)


def _norm_str(value: Any) -> str:
    if value is None:
        return ""
    return unicodedata.normalize("NFC", str(value)).strip()


def _is_placeholder_artist(value: str) -> bool:
    return _norm_str(value).casefold() in _PLACEHOLDER_ARTISTS


def _extract_track_prefix(text: str) -> tuple[str, str]:
    """Quita un prefijo numérico de playlist seguro y devuelve ``(texto_limpio, track_num)``.

    Si el prefijo parece parte del título real (p. ej. un número de teléfono
    ``1 - 800 - ...`` o dejaría el texto vacío), devuelve ``(text, "")``.
    """
    m = _TRACK_PREFIX_RE.match(text)
    if not m:
        return text, ""
    num_raw = m.group("num_hash") or m.group("num_brk") or m.group("num_sep") or ""
    rest = (m.group("rest") or "").strip()
    if not rest:
        return text, ""
    # Proteger títulos numéricos/teléfonos tipo "1 - 800 - 273 - 8255" o "1.000".
    if rest[0].isdigit() and re.match(r"^\d{2,4}(?:\s*[-–—.]\s*\d+|$)", rest):
        return text, ""
    # Un prefijo numérico de playlist tiene al menos una letra en el resto.
    if not any(ch.isalpha() for ch in rest):
        return text, ""
    try:
        num = int(num_raw)
    except ValueError:
        return text, ""
    if num <= 0 or num > 999:
        return text, ""
    return rest, str(num)


def _replace_underscores_if_encoded(text: str) -> str:
    """Convierte guiones bajos a espacios solo cuando el texto no usa espacios reales."""
    if "_" not in text:
        return text
    if " " not in text and len(text.split("_")) >= 2:
        return text.replace("_", " ")
    if "_-_" in text:
        return text.replace("_-_", " - ").replace("_", " ")
    return text


def _clean_text_field(text: str) -> str:
    """Limpia basura evidente sin eliminar símbolos legítimos del título/artista."""
    if not text:
        return ""
    cleaned = _CONTROL_CHARS_RE.sub(" ", text)
    cleaned = _replace_underscores_if_encoded(cleaned)
    cleaned = _URL_FRAGMENT_RE.sub("", cleaned)
    # Quitar sufijos de descarga conocidos entre paréntesis/corchetes.
    prev = None
    while cleaned != prev:
        prev = cleaned
        cleaned = _DOWNLOAD_NOISE_BRACKET_RE.sub("", cleaned)
        cleaned = _EMPTY_BRACKETS_RE.sub("", cleaned)
    cleaned = _EDGE_JUNK_PREFIX_RE.sub("", cleaned)
    cleaned = _EDGE_JUNK_SUFFIX_RE.sub("", cleaned)
    cleaned = _DANGLING_DASH_PREFIX_RE.sub("", cleaned)
    cleaned = _DANGLING_DASH_SUFFIX_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    # Protección defensiva: nunca vaciar un campo que originalmente tenía texto útil.
    return cleaned if cleaned else text.strip()


def _split_artist_and_title(raw: str, *, invert: bool = False) -> tuple[str, str] | None:
    """Parte ``'Artista - Título'`` (o invertido) solo si ambos lados son válidos."""
    parts = _ARTIST_TITLE_SEP_RE.split(raw.strip(), maxsplit=1)
    if len(parts) != 2:
        return None
    left, right = parts[0].strip(), parts[1].strip()
    if not left or not right:
        return None
    if invert:
        return right, left
    return left, right


def _normalize_genre(raw: str) -> str:
    text = _norm_str(raw)
    if not text:
        return ""
    text = _CONTROL_CHARS_RE.sub(" ", text)
    text = _EMPTY_BRACKETS_RE.sub("", text).strip()
    # Caso clásico ID3v1: "(17)", "(124)", "(17)Rock", "#()/124"
    m = _ID3_GENRE_CODE_RE.match(text)
    if m and (text[0] in "(#/[\\" or text.isdigit()):
        code = int(m.group(1))
        trailing = _clean_text_field(m.group(2)) if m.group(2) else ""
        if trailing and any(ch.isalpha() for ch in trailing):
            return trailing
        mapped = _ID3V1_GENRES.get(code)
        if mapped:
            return mapped
        # Si es pura basura numérica fuera de rango (ej. "#()/999"), limpiar a vacío.
        return ""
    cleaned = _EDGE_JUNK_PREFIX_RE.sub("", text)
    cleaned = _EDGE_JUNK_SUFFIX_RE.sub("", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    return cleaned


def _normalize_track_number(raw: str) -> str:
    text = _norm_str(raw)
    if not text:
        return ""
    m = _TRACK_NUM_EXTRACT_RE.match(text)
    if m:
        num = int(m.group(1))
        if num <= 0:
            return ""
        total_raw = m.group(2)
        if total_raw is not None:
            total = int(total_raw)
            return f"{num}/{total}" if total > 0 else str(num)
        return str(num)
    # Caso corrupto tipo "04/12/2020" o "#04 (bonus)" -> rescatar primer par o número si es claro.
    first_num = re.match(r"^\s*[#(\[]*\s*(\d{1,3})\b", text)
    if first_num and int(first_num.group(1)) > 0:
        return str(int(first_num.group(1)))
    return text


def _normalize_date(raw: str) -> str:
    text = _norm_str(raw)
    if not text:
        return ""
    iso = _ISO_DATE_RE.search(text)
    if iso:
        year, month, day = iso.group(1), int(iso.group(2)), int(iso.group(3))
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{year}-{month:02d}-{day:02d}"
        return year
    year_m = _DATE_YEAR_RE.search(text)
    if year_m and text != year_m.group(1):
        return year_m.group(1)
    return text


def propose_metadata_repair(
    metadata: dict[str, Any],
    *,
    filename: str = "",
    path: str = "",
    options: TagRepairOptions | None = None,
) -> TagRepairProposal:
    """Genera una propuesta de reparación para un diccionario de metadatos."""
    opts = options or TagRepairOptions()
    before = {field: _norm_str(metadata.get(field, "")) for field in REPAIRABLE_FIELDS}
    after = dict(before)
    reasons: list[str] = []

    def _add_reason(code: str) -> None:
        if code not in reasons:
            reasons.append(code)

    stem = ""
    if filename:
        stem = os.path.splitext(os.path.basename(filename))[0].strip()
    elif path:
        stem = os.path.splitext(os.path.basename(path))[0].strip()

    # 1. Prefijo numérico de playlist en título (o en stem si el título está vacío).
    inferred_track_num = ""
    if opts.strip_track_prefix:
        if after["title"]:
            stripped, num = _extract_track_prefix(after["title"])
            if num and stripped != after["title"]:
                after["title"] = stripped
                inferred_track_num = num
                _add_reason("strip_prefix")
        elif stem:
            stripped_stem, num = _extract_track_prefix(stem)
            if num:
                inferred_track_num = num
                stem = stripped_stem

    # 2. Limpieza de ruido/etiquetas sospechosas en campos de texto antes de separar.
    if opts.clean_noise:
        for text_field in ("title", "artist", "album", "album_artist"):
            if not after[text_field]:
                continue
            cleaned = _clean_text_field(after[text_field])
            if cleaned != after[text_field]:
                after[text_field] = cleaned
                _add_reason("clean_noise")

    # 3. Separar "Artista - Título" cuando artist está vacío o es placeholder.
    artist_was_missing = _is_placeholder_artist(after["artist"])
    if opts.split_artist_title and artist_was_missing:
        # Primero intentar sobre el propio título (ej. tag title="2Pac - Dear Mama").
        candidate_source = after["title"]
        split = _split_artist_and_title(candidate_source, invert=opts.invert_split_order) if candidate_source else None
        # Si el título no tiene separador, intentar con el nombre del archivo.
        if split is None and stem:
            clean_stem = stem
            if opts.strip_track_prefix:
                clean_stem, stem_num = _extract_track_prefix(clean_stem)
                if stem_num and not inferred_track_num:
                    inferred_track_num = stem_num
            if opts.clean_noise:
                clean_stem = _clean_text_field(clean_stem)
            split = _split_artist_and_title(clean_stem, invert=opts.invert_split_order)
        if split is not None:
            new_artist, new_title = split
            if opts.clean_noise:
                new_artist = _clean_text_field(new_artist)
                new_title = _clean_text_field(new_title)
            if opts.strip_track_prefix:
                new_artist, extra_num = _extract_track_prefix(new_artist)
                if extra_num and not inferred_track_num:
                    inferred_track_num = extra_num
            if new_artist and new_title:
                after["artist"] = new_artist
                after["title"] = new_title
                _add_reason("split_artist_title")
                if not after["album_artist"] or _is_placeholder_artist(after["album_artist"]):
                    after["album_artist"] = new_artist
                    _add_reason("fill_album_artist")
    elif opts.split_artist_title and not artist_was_missing and after["title"]:
        split = _split_artist_and_title(after["title"], invert=False)
        if split is not None:
            left_art, right_title = split
            norm_left = left_art.casefold().strip()
            norm_art = after["artist"].casefold().strip()
            primary_art = re.split(r"[,;&]|feat\.?|ft\.?", norm_art, maxsplit=1)[0].strip()
            if (
                norm_left == norm_art
                or (primary_art and norm_left == primary_art)
                or (primary_art and len(primary_art) >= 3 and norm_left.startswith(primary_art))
            ):
                after["title"] = right_title
                _add_reason("split_artist_title")

    # 3b. Si el álbum es un placeholder ("Unknown", "Desconocido"), limpiarlo.
    if opts.normalize_fields and after["album"].casefold() in _PLACEHOLDER_ARTISTS:
        after["album"] = ""
        _add_reason("normalize_fields")

    # 4. Normalización de campos estructurados (género, número de pista, año).
    if opts.normalize_fields:
        if after["genre"]:
            norm_genre = _normalize_genre(after["genre"])
            if norm_genre != after["genre"]:
                after["genre"] = norm_genre
                _add_reason("normalize_genre")
        if after["track_number"]:
            norm_tn = _normalize_track_number(after["track_number"])
            if norm_tn != after["track_number"]:
                after["track_number"] = norm_tn
                _add_reason("normalize_track_number")
        elif inferred_track_num:
            after["track_number"] = inferred_track_num
            _add_reason("normalize_track_number")
        if after["date"]:
            norm_date = _normalize_date(after["date"])
            if norm_date != after["date"]:
                after["date"] = norm_date
                _add_reason("normalize_date")
    elif inferred_track_num and not after["track_number"]:
        after["track_number"] = inferred_track_num

    changed = tuple(f for f in REPAIRABLE_FIELDS if after[f] != before[f])
    return TagRepairProposal(
        path=path,
        filename=filename or (os.path.basename(path) if path else ""),
        before=before,
        after=after,
        changed_fields=changed,
        reasons=tuple(reasons),
    )


def propose_track_repair(
    track: Any,
    *,
    metadata: dict[str, Any] | None = None,
    options: TagRepairOptions | None = None,
) -> TagRepairProposal:
    """Construye una propuesta a partir de un ``Track`` (y sus tags en disco si se pasan)."""
    src_path = str(getattr(track, "source_path", "") or "").strip()
    meta = dict(metadata) if metadata is not None else {
        "title": getattr(track, "name", "") or "",
        "artist": getattr(track, "artist", "") or "",
        "album": getattr(track, "album", "") or "",
        "album_artist": getattr(track, "album_artist", "") or "",
        "date": getattr(track, "release_date", "") or "",
        "track_number": getattr(track, "track_number", "") or "",
        "genre": getattr(track, "genre", "") or "",
    }
    return propose_metadata_repair(
        meta,
        filename=os.path.basename(src_path) if src_path else "",
        path=src_path,
        options=options,
    )


def propose_batch_repair(
    tracks: Iterable[Any],
    *,
    read_disk: bool = True,
    only_changed: bool = True,
    options: TagRepairOptions | None = None,
) -> list[TagRepairProposal]:
    """Analiza una colección de pistas locales y devuelve propuestas de reparación."""
    from engine.audio_metadata import read_audio_metadata

    proposals: list[TagRepairProposal] = []
    seen_paths: set[str] = set()
    for track in tracks:
        src_path = str(getattr(track, "source_path", "") or "").strip()
        if not src_path or "://" in src_path or not os.path.isfile(src_path):
            continue
        norm_p = os.path.normcase(os.path.abspath(src_path))
        if norm_p in seen_paths:
            continue
        seen_paths.add(norm_p)
        disk_meta = read_audio_metadata(src_path) if read_disk else None
        proposal = propose_track_repair(track, metadata=disk_meta, options=options)
        if not only_changed or proposal.has_changes:
            proposals.append(proposal)
    return proposals
