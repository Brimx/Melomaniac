"""Reglas de aceptación y puntuación de candidatos de YouTube para una pista."""

from __future__ import annotations

import re
from typing import Any

from core.config import ARTIST_EXACT_MIN
from engine.match import _fuzzy_scores_triple
from engine.normalizer import core_title as _core_title

# Margen de duración aceptable frente a la pista original. Un video con
# diferencia mayor suele ser otra versión (live, remix, extended).
DURATION_MARGIN_S: int = 20
# Tope de duración: por encima de esto ya no es una canción.
MAX_VIDEO_DURATION_S: int = 20 * 60


_TITLE_MATCH_MIN = 92


def _accept_result(
    track: Any,
    title: str,
    duration_s: int,
    artists: list[str] | None,
    *,
    is_ytmusic_song: bool = False,
) -> bool:
    """Exige la misma canción y grabación antes de reproducir o descargar."""
    original_title = str(getattr(track, "name", "") or "")
    original_artist = str(getattr(track, "artist", "") or "").strip()
    if not original_title or not title:
        return False
    raw_title = title
    prefix, sep, song = title.partition(" - ")
    if sep:
        if original_artist and _same_artist(original_artist, prefix):
            title = song
        else:
            _, p_score, _ = _fuzzy_scores_triple(original_title, "", prefix, "")
            _, s_score, _ = _fuzzy_scores_triple(original_title, "", song, "")
            if max(p_score, s_score) >= _TITLE_MATCH_MIN:
                title = prefix if p_score >= s_score else song
    _, title_score, _ = _fuzzy_scores_triple(
        _core_title(original_title), "", _core_title(title), ""
    )
    if title_score < _TITLE_MATCH_MIN or _recording_qualifiers(raw_title) != _recording_qualifiers(original_title):
        return False
    # None: el candidato ya fue validado y el extractor no declara artista.
    if artists is not None and original_artist and not any(
        _same_artist(original_artist, artist) for artist in [*artists, ", ".join(artists)]
    ):
        return False

    original_s = 0
    duration_ms = int(getattr(track, "duration_ms", 0) or 0)
    if duration_ms:
        original_s = duration_ms // 1000
    if original_s and duration_s:
        margin_s = DURATION_MARGIN_S
        if is_ytmusic_song and title_score >= 98 and duration_s >= 180:
            margin_s = max(DURATION_MARGIN_S, int(original_s * 0.20))
        if abs(original_s - duration_s) > margin_s:
            return False
    return True


_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:,|;|&|\bfeat\.?\b|\bft\.?\b|\band\b|\bx\b|/)\s*",
    re.IGNORECASE,
)
_ARTIST_SUFFIX_RE = re.compile(
    r"(?:\s+-\s+topic|\s*vevo|\s+official|\s+oficial)$",
    re.IGNORECASE,
)
_NEUTRAL_RECORDING_QUALIFIERS = frozenset({
    "album version",
    "original version",
    "original mix",
    "explicit",
    "explicit version",
    "clean",
    "clean version",
    "censored",
    "uncensored",
    "official audio",
    "audio",
    "audio oficial",
    # Packaging, no grabación distinta: Spotify añade «(Single Version)» y
    # YouTube publica la misma toma como vídeo oficial sin el sufijo. Tratarlos
    # como calificadores distintivos rechazaba canciones correctas enteras
    # (corpus 2026-12-12: «Billie Jean (Single Version)», «Hotline Bling»).
    "single version",
    "official video",
    "official music video",
})


def _artist_parts(raw: str) -> list[str]:
    cleaned = _ARTIST_SUFFIX_RE.sub("", str(raw or "").strip()).strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _ARTIST_SPLIT_RE.split(cleaned) if p.strip()]
    return parts or [cleaned]


def _artist_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _same_artist(original: str, candidate: str) -> bool:
    artist = _ARTIST_SUFFIX_RE.sub("", candidate.strip()).strip()
    if not artist:
        return False
    if _fuzzy_scores_triple("", original, "", artist)[2] >= ARTIST_EXACT_MIN:
        return True

    orig_words = _artist_words(original)
    cand_words = _artist_words(artist)
    if not orig_words or not cand_words:
        return False
    # Canales sin espacios (p. ej. "ImagineDragons" vs "Imagine Dragons") o
    # separadores equivalentes ("Juan Luis Guerra & 4.40" vs "Juan Luis Guerra 4.40").
    if "".join(orig_words) == "".join(cand_words):
        return True
    # Colaboraciones: "A & B" vs "A, B", lista que contiene todos los originales,
    # o canal oficial del artista principal ("Hanumankind" para "Hanumankind & Kalmi").
    orig_parts_list = ["".join(_artist_words(p)) for p in _artist_parts(original) if _artist_words(p)]
    orig_parts = set(orig_parts_list)
    cand_parts = {"".join(_artist_words(p)) for p in _artist_parts(artist) if _artist_words(p)}
    if orig_parts and cand_parts:
        if orig_parts == cand_parts or orig_parts.issubset(cand_parts):
            return True
        if len(orig_parts_list) >= 2 and cand_parts.issubset(orig_parts) and orig_parts_list[0] in cand_parts:
            return True
    # Variante con sufijo de banda (p. ej. "Juan Luis Guerra" vs "Juan Luis Guerra 4.40").
    if len(orig_words) >= 2 and cand_words[: len(orig_words)] == orig_words:
        return True
    if len(cand_words) >= 2 and orig_words[: len(cand_words)] == cand_words:
        return True
    return False


# Marcadores de video en directo o de duración anómala. Un live no tiene
# duración fija y descargar sus horas de metraje es peor que no descargar.
_LIVE_MARKERS = ("is_live", "isLive", "live_status")

# Marcadores de video musical o versión alterna que se penalizan en el ranking
# salvo que ya formen parte del título original de la pista.
_UNWANTED_VERSION_RE: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("official music video", r"\bofficial\s+music\s+video\b"),
        ("official video", r"\bofficial\s+video\b"),
        ("music video", r"\bmusic\s+video\b"),
        ("video oficial", r"\bvideo\s+oficial\b"),
        ("clip oficial", r"\bclip\s+oficial\b"),
        ("m/v", r"\bm/v\b"),
        ("mv", r"(?:^|[\s(\[-])mv(?:$|[\s)\]-])"),
        ("live", r"\blive\b"),
        ("en vivo", r"\ben\s+vivo\b"),
        ("karaoke", r"\bkaraoke\b"),
        ("cover", r"\bcover\b"),
        ("remix", r"\bremix\b"),
        ("slowed", r"\bslowed\b"),
        ("nightcore", r"\bnightcore\b"),
        ("reaction", r"\breaction\b"),
        ("teaser", r"\bteaser\b"),
    )
)
_OFFICIAL_AUDIO_RE = re.compile(
    r"\bofficial\s+audio\b|[\(\[]\s*audio\s*[\)\]]", re.IGNORECASE
)
_RECORDING_MARKER_RE = re.compile(
    r"\b(?:live|en vivo|cover|karaoke|tribute|parody|remix|mix|slowed|sped up|nightcore|"
    r"version|versión|edit|edition|part|parte|instrumental|acoustic|acústic[oa]|demo|"
    r"reaction|teaser)\b",
    re.IGNORECASE,
)


def _recording_qualifiers(title: str) -> set[str]:
    """Conserva descriptores que el normalizador general borra para transferencias."""
    parts = re.split(r"[\[\]()]|\s+[-–—]\s+", title.casefold().replace("’", "'"))
    qualifiers: set[str] = set()
    for part in parts:
        norm = " ".join(part.split())
        if norm and norm not in _NEUTRAL_RECORDING_QUALIFIERS and _RECORDING_MARKER_RE.search(norm):
            qualifiers.add(norm)
    return qualifiers


def _explicit_edition(title: str, flag: Any) -> bool | None:
    parts = re.split(r"[\[\]()]|\s+[-–—]\s+", title.casefold())
    for part in parts[1:]:
        marker = part.strip()
        if marker in ("clean", "clean version", "censored"):
            return False
        if marker in ("explicit", "explicit version", "uncensored"):
            return True
    return flag if isinstance(flag, bool) else None


def _track_edition(track: Any) -> bool | None:
    flag = getattr(track, "is_explicit", None)
    if flag is not True and getattr(track, "platform", "") not in ("Spotify", "Apple Music", "YouTube Music"):
        flag = None
    return _explicit_edition(str(getattr(track, "name", "") or ""), flag)


def _entry_matches_track(track: Any, entry: dict[str, Any]) -> bool:
    title = str(entry.get("title") or "")
    requested = _track_edition(track)
    edition = _explicit_edition(title, entry.get("isExplicit"))
    if (requested is True and edition is not True) or (requested is False and edition is True):
        # Una «Canción» del catálogo de YouTube Music con flag explícito
        # contrario no se veta: el flag varía entre plataformas para la misma
        # grabación (Spotify marca «Uno por Ellas» no-explícita y YT Music
        # explícita) y el ranking ya prefiere la edición coincidente. Sin flag
        # (None) o en resultados de búsqueda sueltos se mantiene el veto.
        if not (entry.get("is_ytmusic_song") and edition is not None):
            return False
    artist = str(entry.get("artist") or entry.get("channel") or entry.get("uploader") or "")
    artists = entry.get("artists") or [artist]
    return not _reject_live(entry) and _accept_result(
        track,
        title,
        int(entry.get("duration") or 0),
        artists,
        is_ytmusic_song=bool(entry.get("is_ytmusic_song")),
    )


def _has_unwanted_version_marker(candidate_title: str, original_title: str) -> bool:
    """``True`` si el candidato contiene un marcador de video/versión ausente en el original."""
    for _label, pattern in _UNWANTED_VERSION_RE:
        if pattern.search(candidate_title) and not pattern.search(original_title):
            return True
    return False


def _reject_live(entry: dict[str, Any]) -> bool:
    """``True`` si el resultado es un directo o un video demasiado largo."""
    if entry.get("is_live") or entry.get("was_live"):
        return True
    if str(entry.get("live_status") or "").lower() in ("is_live", "is_upcoming"):
        return True
    duration = int(entry.get("duration") or 0)
    return bool(duration and duration > MAX_VIDEO_DURATION_S)


def _score_entry(track: Any, entry: dict[str, Any]) -> float:
    """Puntúa un resultado de búsqueda contra la pista original.

    Combina similitud de título/artista con cercanía de duración, priorizando
    pistas de audio de estudio (YouTube Music ``songs``, canales ``- Topic``,
    ``Official Audio``) y penalizando videos musicales o versiones alternas.
    """
    original_title = str(getattr(track, "name", "") or "")
    title = str(entry.get("title") or "")
    channel = str(entry.get("channel") or entry.get("uploader") or "")
    combined, title_score, _ = _fuzzy_scores_triple(
        original_title,
        str(getattr(track, "artist", "") or ""),
        title,
        channel,
    )
    score = max(float(combined), float(title_score))

    duration_ms = int(getattr(track, "duration_ms", 0) or 0)
    original_s = duration_ms // 1000
    duration_s = int(entry.get("duration") or 0)
    if original_s and duration_s:
        delta = abs(original_s - duration_s)
        # Hasta 5 s es lo mismo; más allá, penalización proporcional.
        score += 15.0 if delta <= 5 else max(-30.0, 15.0 - delta)

    if entry.get("is_ytmusic_song"):
        score += 25.0
    elif channel.strip().lower().endswith("- topic"):
        score += 18.0
    elif _OFFICIAL_AUDIO_RE.search(title):
        score += 10.0

    if _has_unwanted_version_marker(title, original_title):
        score -= 35.0

    return score


def rank_candidates(
    track: Any, raw_entries: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Filtra y ordena las coincidencias estrictas, y cuenta los directos descartados."""
    found: list[dict[str, Any]] = []
    rejected = 0
    for entry in raw_entries:
        video_id = str(entry.get("id") or "")
        if not video_id:
            continue
        if _reject_live(entry):
            rejected += 1
            continue
        title = str(entry.get("title") or "")
        duration_s = int(entry.get("duration") or 0)
        if not _entry_matches_track(track, entry):
            continue
        found.append({
            "video_id": video_id,
            "title": title,
            "channel": str(entry.get("channel") or entry.get("uploader") or ""),
            "duration_s": duration_s,
            "score": round(_score_entry(track, entry), 1),
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "is_ytmusic_song": bool(entry.get("is_ytmusic_song")),
            "is_explicit": _explicit_edition(title, entry.get("isExplicit")),
        })
    if found:
        requested = _track_edition(track)
        found.sort(
            key=lambda c: (requested is not None and c["is_explicit"] is requested, c["score"]),
            reverse=True,
        )
    return found, rejected


def _loose_best_entry(track: Any, entries: list[dict[str, Any]], *, min_score: float = 70.0) -> dict[str, Any] | None:
    """Mejor entrada para *reproducir* sin candidatas estrictas (solo streaming).

    Reproducir no es transferir: para escuchar ahora basta la mejor versión
    disponible (vídeo oficial, lyric del canal correcto), sin exigir
    título/artista/duración de descarga. Se filtra en directo/duración anómala
    y se exige un score mínimo para no sonar cualquier cosa. Descarga y
    transferencia siguen usando el filtro estricto de ``search_candidates``.
    """
    usable = [
        e for e in entries
        if str(e.get("id") or "") and not _reject_live(e)
    ]
    if not usable:
        return None
    best = max(usable, key=lambda e: _score_entry(track, e))
    return best if _score_entry(track, best) >= min_score else None
