"""Reglas de aceptación y puntuación de candidatos de YouTube para una pista."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from core.config import ARTIST_EXACT_MIN
from engine.classical import classical_match
from engine.match import _fuzzy_scores_triple, _other_takes, same_recording
from engine.match import _same_artist as _shares_artist
from engine.normalizer import core_title as _core_title, guests_conflict

# Margen de duración aceptable frente a la pista original. Un video con
# diferencia mayor suele ser otra versión (live, remix, extended).
DURATION_MARGIN_S: int = 20
# Tope de duración: por encima de esto ya no es una canción.
MAX_VIDEO_DURATION_S: int = 20 * 60


_TITLE_MATCH_MIN = 92
# Títulos parecidos pero no iguales: solo pasan si duran casi lo mismo.
_TYPO_DURATION_MARGIN_S = 5


def _fold_match_text(text: str) -> str:
    """Minúsculas sin diacríticos para comparar títulos y artistas entre catálogos.

    Equivale al ``norm`` de ytm-rs: «¿Quién Tú Eres?» y «¿Quien Tu Eres?» deben
    ser la misma pista; sin esto el score de título caía a 86 y la búsqueda
    estricta la mandaba a la excepción laxa.
    """
    folded = unicodedata.normalize("NFKD", str(text or "").replace("&", " and "))
    folded = "".join(c for c in folded if not unicodedata.combining(c))
    return " ".join(folded.casefold().split())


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
    original_s = int(getattr(track, "duration_ms", 0) or 0) // 1000
    gap_s = abs(original_s - duration_s) if original_s and duration_s else None
    if artists is not None:
        found_artist = ", ".join(artists)
        verdict = classical_match(
            original_title, original_artist, title, found_artist, gap_s, original_s,
        )
        if verdict is not None:
            return verdict
        if guests_conflict(original_title, original_artist, title, found_artist):
            return False
        # Lo que transferencia y sincronización aceptan sin revisión también vale
        # aquí: sufijos y guiones de catálogo no hacen otra canción.
        if same_recording(
            original_title, original_artist, title, found_artist,
            original_s or None, duration_s or None,
        ):
            return True
    credits = [original_artist, *(artists or [])]
    original_title = _strip_composer(original_title, credits)
    title = _strip_composer(title, credits)
    raw_title = title
    fold = _fold_match_text
    prefix, sep, song = title.partition(" - ")
    if sep:
        if original_artist and _same_artist(original_artist, prefix):
            title = song
        else:
            _, p_score, _ = _fuzzy_scores_triple(fold(original_title), "", fold(prefix), "")
            _, s_score, _ = _fuzzy_scores_triple(fold(original_title), "", fold(song), "")
            if max(p_score, s_score) >= _TITLE_MATCH_MIN:
                title = prefix if p_score >= s_score else song
    _, title_score, _ = _fuzzy_scores_triple(
        _core_title(fold(original_title)), "", _core_title(fold(title)), ""
    )
    ours, theirs = _core_title(fold(original_title)), _core_title(fold(title))
    # Iguales salvo puntuación («H.I.M.»/«H.I.M»), con el título entero o ya recortado.
    same_title = bool(_letters(ours)) and _letters(ours) in (
        _letters(theirs), _letters(_core_title(fold(raw_title))),
    )
    if _recording_qualifiers(fold(raw_title)) != _recording_qualifiers(fold(original_title)):
        return False
    if not same_title:
        if title_score < _TITLE_MATCH_MIN:
            return False
        # Parecido no es igual: «Song For The Dead»/«…Deaf» o «No. 5»/«No. 6». Una
        # errata conserva los números y dura casi lo mismo.
        if re.findall(r"\d+", ours) != re.findall(r"\d+", theirs):
            return False
        if gap_s is not None and gap_s > _TYPO_DURATION_MARGIN_S:
            return False
    # None: el candidato ya fue validado y el extractor no declara artista.
    if artists is not None and original_artist and not any(
        _same_artist(original_artist, artist) for artist in [*artists, ", ".join(artists)]
    ) and not (same_title and gap_s is not None and _compatible_credit(original_artist, artists, gap_s)):
        return False

    if gap_s is not None:
        margin_s = DURATION_MARGIN_S
        if is_ytmusic_song and title_score >= 98 and duration_s >= 180:
            margin_s = max(DURATION_MARGIN_S, int(original_s * 0.20))
        if gap_s > margin_s:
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
    "stereo version",
    "mono version",
    "vocal version",
})


def _artist_parts(raw: str) -> list[str]:
    cleaned = _ARTIST_SUFFIX_RE.sub("", _fold_match_text(raw).strip()).strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _ARTIST_SPLIT_RE.split(cleaned) if p.strip()]
    return parts or [cleaned]


def _artist_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", _fold_match_text(text))


def _same_artist(original: str, candidate: str) -> bool:
    original = _fold_match_text(original)
    candidate = _fold_match_text(candidate)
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


def _letters(text: str) -> str:
    """Letras y números sin espacios ni puntuación, en cualquier escritura."""
    return "".join(c for c in text if c.isalnum())


def _strip_composer(title: str, credits: list[str]) -> str:
    """Quita «Debussy: » del principio cuando ya figura entre los artistas.

    Algunos catálogos repiten además la obra: «Suite, L. 75 : Debussy: Suite, L. 75: III…».
    """
    work, sep, rest = title.partition(" : ")
    if sep and _letters(_fold_match_text(work)) in _letters(_fold_match_text(rest)):
        title = rest
    prefix, sep, rest = title.partition(": ")
    words = _artist_words(prefix)
    if sep and rest and words and any(set(words) <= set(_artist_words(c)) for c in credits):
        return rest
    return title


def _is_latin(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and all("LATIN" in unicodedata.name(c, "") for c in letters)


def _compatible_credit(original: str, artists: list[str], gap_s: int) -> bool:
    """Créditos que no coinciden pero no se contradicen. Exige mismo título y duración."""
    names = [a for a in artists if a.strip()]
    if not names:
        return False
    # «藤井 風» y «Fujii Kaze» no se pueden comparar letra a letra.
    if gap_s <= 1 and _is_latin(original) != _is_latin(", ".join(names)):
        return True
    # El catálogo acredita solo a un colaborador o al intérprete, no al compositor.
    ours = {_letters(p) for p in _artist_parts(_fold_match_text(original))}
    theirs = {_letters(p) for n in names for p in _artist_parts(_fold_match_text(n))}
    return gap_s <= 2 and bool(theirs) and theirs <= ours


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
        ("instrumental", r"\binstrumental\b"),
        ("acoustic", r"\bacoustic\b|\bacústic[oa]\b|\bacustic[oa]?\b"),
        ("unplugged", r"\bunplugged\b"),
        ("demo", r"\bdemo\b"),
        ("sped up", r"\bsped\s*(?:up|x)?\b|\bspedup\b|\bspeed\s*up\b|\bspeedup\b"),
        ("remix", r"\bremix\b|\bmashup\b|\bbootleg\b"),
        ("slowed", r"\bslowed\b"),
        ("reverb", r"\breverb(?:ed)?\b"),
        ("nightcore", r"\bnightcore\b|\bdaycore\b"),
        ("bass boosted", r"\bbass\s*boost(?:ed)?\b|\b(?:8d|16d|3d)\s*audio\b"),
        ("acapella", r"\ba\s*cappella\b|\bacapella\b|\bvocals?\s*only\b|\bbacking\s*track\b"),
        ("reaction", r"\breaction\b|\btutorial\b|\bhow\s+to\s+play\b"),
        ("teaser", r"\bteaser\b|\bsnippet\b|\b1\s*hour\b|\b10\s*hours?\b|\bfull\s*album\b"),
    )
)
_OFFICIAL_AUDIO_RE = re.compile(
    r"\bofficial\s+audio\b|[\(\[]\s*audio\s*[\)\]]", re.IGNORECASE
)
_RECORDING_MARKER_RE = re.compile(
    r"\b(?:live|en vivo|directo|cover|karaoke|tribute|parody|remix|mix|mashup|bootleg|"
    r"slowed|sped\s*(?:up|x)?|spedup|speed\s*up|speedup|reverb(?:ed)?|nightcore|daycore|"
    r"bass\s*boost(?:ed)?|(?:8d|16d|3d)\s*audio|pitched|lo[\-\s]?fi|"
    r"version|versión|edit|edition|part|parte|instrumental|a\s*cappella|acapella|"
    r"acoustic|ac[uú]stic[oa]|unplugged|demo|sessions?|sesion(?:es)?|colors\s+show|piano|music\s*box|8[\-\s]?bit|lullaby|"
    r"reaction|tutorial|teaser|snippet|1\s*hour|10\s*hours?|full\s*album)\b",
    re.IGNORECASE,
    # `_recording_qualifiers` pliega acentos antes de buscar, pero se conserva
    # `acústic[oa]` por si se invoca con texto sin plegar desde otro lugar.
)


_MARKER_ALIASES = {
    "acustica": "acoustic", "acustico": "acoustic",
    "en vivo": "live", "directo": "live",
    "sessions": "session", "sesion": "session", "sesiones": "session",
}


def _recording_qualifiers(title: str) -> set[str]:
    """Marcadores de grabación distintos (remix, instrumental, cover…).

    Se compara el tipo de marcador, no el fragmento completo: «Loca - Remix»
    y «Loca (Remix)» son la misma grabación; «WYA REMIX RED» y
    «WYA (REMIX RED)» también. Un instrumental, un cover o un directo ausente
    en el original sí añade un marcador y rechaza el candidato.
    """
    source = _fold_match_text(title).replace("’", "'")
    parts = re.split(r"[\[\]()]|\s+[-–—]\s+", source)
    qualifiers: set[str] = set()
    for part in parts:
        norm = " ".join(part.split())
        if not norm or norm in _NEUTRAL_RECORDING_QUALIFIERS:
            continue
        for match in _RECORDING_MARKER_RE.finditer(norm):
            token = match.group(0).casefold()
            qualifiers.add(_MARKER_ALIASES.get(token, token))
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
    artists = entry.get("artists") or ([artist] if artist else None)
    return not _reject_live(entry, _track_seconds(track)) and _accept_result(
        track,
        title,
        int(entry.get("duration") or 0),
        artists,
        is_ytmusic_song=bool(entry.get("is_ytmusic_song")),
    )


_CJK_ONLY_RE = re.compile(r"^[^A-Za-z]*[\u3040-\u30ff\u3400-\u9fff][^A-Za-z]*$")
_TYPO_TITLE_MIN = 88


def _same_song_loosely(
    track: Any, entry: dict[str, Any], title: str, artists: list[str] | None, duration_s: int,
) -> bool:
    """Excepciones solo para escuchar: mismo artista y duración casi idéntica.

    Cubre una errata de catálogo («La del Estribo»/«…Estribillo») y un título
    que la plataforma traduce («ライフ・ゴーズ・オン» → «Life Goes On»), esto
    último únicamente si es la primera «Canción» que devolvió la búsqueda.
    """
    original = str(getattr(track, "name", "") or "")
    original_artist = str(getattr(track, "artist", "") or "")
    original_s = _track_seconds(track)
    if not (original_s and duration_s and artists and original_artist):
        return False
    gap_s = abs(original_s - duration_s)
    # Basta un artista en común: el catálogo puede escribir mal el otro.
    if not _shares_artist(original_artist, ", ".join(artists)):
        return False
    ours, theirs = _fold_match_text(original), _fold_match_text(title)
    if _recording_qualifiers(ours) != _recording_qualifiers(theirs) or _other_takes(original) != _other_takes(title):
        return False
    if _CJK_ONLY_RE.match(original) and not _CJK_ONLY_RE.match(title):
        return entry.get("rank") == 0 and bool(entry.get("is_ytmusic_song")) and gap_s <= 1
    return (
        gap_s <= 2
        and re.findall(r"\d+", ours) == re.findall(r"\d+", theirs)
        and _fuzzy_scores_triple(ours, "", theirs, "")[1] >= _TYPO_TITLE_MIN
    )


def _entry_playback_matches(track: Any, entry: dict[str, Any]) -> bool:
    """Valida una entrada de la excepción de reproducción igual que una búsqueda estricta.

    La excepción laxa solo amplía de dónde salen los candidatos (catálogo de
    YouTube Music y búsqueda ancha); no puede aceptar covers, instrumentales ni
    canciones de otro artista con título parecido. Mismo criterio que ``same_song``
    de ytm-rs: título, artista/duración y calificadores de grabación.
    """
    title = str(entry.get("title") or "")
    artist = str(entry.get("artist") or entry.get("channel") or entry.get("uploader") or "")
    artists = entry.get("artists") or ([artist] if artist else None)
    if _reject_live(entry, _track_seconds(track)):
        return False
    duration_s = int(entry.get("duration") or 0)
    if _accept_result(
        track, title, duration_s, artists,
        is_ytmusic_song=bool(entry.get("is_ytmusic_song")),
    ):
        return True
    if _same_song_loosely(track, entry, title, artists, duration_s):
        return True
    # Resubida «Artista - Título» en un canal ajeno: el artista está en el título.
    # Solo para escuchar, y con la duración casi exacta.
    prefix, sep, song = title.partition(" - ")
    original_artist = str(getattr(track, "artist", "") or "")
    original_s = int(getattr(track, "duration_ms", 0) or 0) // 1000
    return bool(
        sep and original_s and duration_s
        and abs(original_s - duration_s) <= _TYPO_DURATION_MARGIN_S
        and _same_artist(original_artist, prefix)
        and _accept_result(track, song, duration_s, [prefix])
    )


def _has_unwanted_version_marker(candidate_title: str, original_title: str) -> bool:
    """``True`` si el candidato contiene un marcador de video/versión ausente en el original."""
    for _label, pattern in _UNWANTED_VERSION_RE:
        if pattern.search(candidate_title) and not pattern.search(original_title):
            return True
    return False


def _reject_live(entry: dict[str, Any], original_s: int = 0) -> bool:
    """``True`` si el resultado es un directo o un video demasiado largo.

    Una pista que de verdad dura más del tope («Echoes», 23 min) pasa si el
    vídeo mide lo mismo.
    """
    if entry.get("is_live") or entry.get("was_live"):
        return True
    if str(entry.get("live_status") or "").lower() in ("is_live", "is_upcoming"):
        return True
    duration = int(entry.get("duration") or 0)
    if not duration or duration <= MAX_VIDEO_DURATION_S:
        return False
    return not (original_s and abs(original_s - duration) <= DURATION_MARGIN_S)


def _track_seconds(track: Any) -> int:
    return int(getattr(track, "duration_ms", 0) or 0) // 1000


def _score_entry(track: Any, entry: dict[str, Any]) -> float:
    """Puntúa un resultado de búsqueda contra la pista original.

    Combina similitud de título/artista con cercanía de duración, priorizando
    pistas de audio de estudio (YouTube Music ``songs``, canales ``- Topic``,
    ``Official Audio``) y penalizando videos musicales o versiones alternas.
    """
    original_title = _fold_match_text(str(getattr(track, "name", "") or ""))
    title = _fold_match_text(str(entry.get("title") or ""))
    channel = _fold_match_text(str(entry.get("channel") or entry.get("uploader") or ""))
    combined, title_score, _ = _fuzzy_scores_triple(
        original_title,
        _fold_match_text(str(getattr(track, "artist", "") or "")),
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
        if _reject_live(entry, _track_seconds(track)):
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


def _loose_best_entry(track: Any, entries: list[dict[str, Any]], *, min_score: float = 0.0) -> dict[str, Any] | None:
    """Mejor entrada para *reproducir* sin candidatas estrictas (solo streaming).

    La excepción amplía la procedencia de candidatos (catálogo de YouTube Music
    y búsqueda ancha), pero exige la misma identidad de canción que una
    búsqueda estricta: título equivalentes, artista correcto, calificadores de
    grabación compatibles y duración dentro del margen. Reproducir un cover o
    otra canción con título parecido no es una excepción válida.
    """
    usable = [
        e for e in entries
        if str(e.get("id") or "") and _entry_playback_matches(track, e)
    ]
    if not usable:
        return None
    best = max(usable, key=lambda e: _score_entry(track, e))
    return best if _score_entry(track, best) >= min_score else None
