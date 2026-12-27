"""
Motor de Matching Fuzzy y Validación.
Descripción: Implementa el sistema Hunter Recovery de matching fuzzy para
            validación de resultados de búsqueda entre plataformas.
            Utiliza algoritmos de similitud de cadenas (RapidFuzz) con
            umbrales adaptativos y estrategias de salvamento.

Estrategia de Diseño - Sistema Hunter Recovery:
    El motor de matching implementa un sistema de validación multi-nivel
    que balancea precisión y recall:
    
    1. NIVEL IDEAL (≥85%): Match de alta confianza, aceptado automáticamente
       - Score combinado ≥85%, o
       - Artista perfecto (100%) + título ≥60%
    
    2. NIVEL SALVAMENTO: Rescata matches con artista exacto pero título variable
       - Artista ≥99% + título ≥60%
       - Común en canciones con múltiples versiones/ediciones
    
    3. NIVEL REVISIÓN (<40%): Requiere intervención manual
       - Score combinado <40% sin salvamento posible
       - Previene falsos positivos con covers/remixes
    
    4. NIVEL LOG (70-84%): Válido pero registrado para análisis
       - Matches aceptables que merecen monitoreo
    
    El sistema usa RapidFuzz (token_sort_ratio) que es robusto ante:
    - Reordenamiento de palabras
    - Variaciones de capitalización
    - Espacios y puntuación inconsistentes

Dependencias Opcionales:
    - rapidfuzz: Librería de matching fuzzy de alto rendimiento
      Si no está disponible, retorna scores perfectos (100) como fallback

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    from core.models import SearchResult

from engine.normalizer import (
    _LETHAL_WORDS, _normalize_title, _strip_noise,
    clean_metadata, core_title,
    FUZZY_IDEAL, FUZZY_REVISION_THRESHOLD,
    FUZZY_TITLE_IDEAL_WHEN_ARTIST_EXACT, ARTIST_EXACT_MIN, ARTIST_PERFECT,
    _is_weak_qualifier, guests_conflict, transliterate_cyrillic,
)
from engine.classical import classical_match

# Filtro letal con límites de palabra: como subcadena, «cover» también
# rechazaba títulos legítimos como «Covert».
_LETHAL_RE = re.compile(r"\b(?:%s)\b" % "|".join(sorted(map(re.escape, _LETHAL_WORDS))))
# Versiones alteradas / remezclas / efectos / contenido no musical que abundan
# en YouTube y NO deben aceptarse cuando el título original no las pide.
# Regla simétrica: si el título original ya incluye la variante (p. ej. Demo,
# Acoustic, Live, Remix, Slowed + Reverb), nunca se bloquea.
_UNREQUESTED_VARIANT_RE = re.compile(
    r"\b(?:"
    r"sped\s*(?:up|x)?|spedup|speed\s*up|speedup"
    r"|slowed(?:\s*(?:down|\+?\s*reverb))?"
    r"|reverb(?:ed)?|nightcore|daycore|pitched|pitch\s*(?:up|down)"
    r"|(?:8d|16d|3d)\s*audio|bass\s*boost(?:ed)?|muffled"
    r"|chopped\s*(?:&|and)\s*screwed|lo[\-\s]?fi\s*(?:version|remix|mix)?"
    r"|mashup|bootleg|flip|fan\s*made|tiktok\s*(?:version|remix|edit)?"
    r"|remix|instrumental|a\s*cappella|acapella|vocals?\s*only|backing\s*track"
    r"|live|en\s+vivo|directo|unplugged|acoustic|ac[uú]stic[oa]|demo|sessions?"
    r"|piano\s*(?:version|cover)?|music\s*box|8[\-\s]?bit|chiptune|lullaby|ringtone|fingerstyle|orchestral"
    r"|reaction|review|tutorial|how\s+to\s+play|chords|tabs|lesson"
    r"|teaser|trailer|snippet|1\s*hour|10\s*hours?|full\s*album|podcast|interview"
    r"|kidz\s*bop"
    r")\b",
    re.I,
)


def _canonical_variant_token(raw: str) -> str:
    """Agrupa sinónimos de variantes para comparación simétrica (p. ej. acustico == acoustic)."""
    tok = unicodedata.normalize("NFKD", raw.casefold())
    tok = "".join(c for c in tok if not unicodedata.combining(c))
    tok = " ".join(tok.split())
    if tok in ("acustico", "acustica"):
        return "acoustic"
    if tok in ("en vivo", "directo"):
        return "live"
    if tok in ("spedup", "speed up", "speedup", "sped x", "sped"):
        return "sped up"
    if tok in ("reverbed",):
        return "reverb"
    if tok in ("a cappella",):
        return "acapella"
    if tok in ("bass boost",):
        return "bass boosted"
    if tok == "sessions":
        return "session"
    if tok.startswith("slowed"):
        return "slowed"
    return tok
# Piso mínimo de similitud de artista para evitar que un título largo arrastre
# `comb >= 85` cuando el artista es completamente distinto (ej. Artemas vs Abtmelody).
_ARTIST_IDEAL_MIN = 60
_TITLE_IDEAL_MIN = 55

# Intento de importación de RapidFuzz (dependencia opcional)
try:
    from rapidfuzz import fuzz as _fuzz
    HAS_RAPIDFUZZ = True
except ImportError:
    HAS_RAPIDFUZZ = False


def _fuzzy_score_pair(
    orig_title: str,
    orig_artist: str,
    found_title: str,
    found_artist: str,
) -> int:
    """
    Legacy wrapper monocanal — conservado por compatibilidad (regla 11).

    Preferir `_fuzzy_scores_triple` o `pack_search_result` para scoring
    desglosado `comb/tit/art` con salvamento elástico.
    """
    comb, _, _ = _fuzzy_scores_triple(orig_title, orig_artist, found_title, found_artist)
    return comb


def _fuzzy_scores_triple(
    orig_title: str,
    orig_artist: str,
    found_title: str,
    found_artist: str,
) -> tuple[int, int, int]:
    """
    Calcula scores fuzzy desglosados: combinado, solo título, solo artista.
    
    Proporciona granularidad para estrategias de salvamento y elasticidad.
    Permite detectar casos donde el artista es exacto pero el título varía
    (común en canciones con múltiples versiones/ediciones).
    
    Args:
        orig_title: Título original de la canción.
        orig_artist: Artista original.
        found_title: Título encontrado en la búsqueda.
        found_artist: Artista encontrado en la búsqueda.
    
    Returns:
        Tupla (combined, title_only, artist_only) con scores 0-100.
        - combined: Score del string concatenado "título artista"
        - title_only: Score comparando solo títulos
        - artist_only: Score comparando solo artistas
    
    Example:
        >>> _fuzzy_scores_triple(
        ...     "Bohemian Rhapsody", "Queen",
        ...     "Bohemian Rhapsody (Remastered)", "Queen"
        ... )
        (95, 88, 100)  # Artista perfecto, título muy similar
    
    Note:
        Esta función es el corazón del sistema Hunter Recovery. El desglose
        permite implementar lógica de salvamento para casos edge como:
        - Artista exacto + título con sufijo de versión
        - Título exacto + artista con colaboradores adicionales
    """
    if not HAS_RAPIDFUZZ:
        return 100, 100, 100
    ct, ca = clean_metadata(orig_title, orig_artist)
    found_t, fa = clean_metadata(found_title, found_artist)
    # Núcleo sin calificadores tras guion: el sufijo «- Demo Version» /
    # «- 2025» sobrevive a clean_metadata en el original pero no en el
    # candidato (entre paréntesis), y hundía tit a 48–66 en matches exactos.
    ct = core_title(ct)
    found_t = core_title(found_t)
    comb = int(_fuzz.token_sort_ratio(f"{ct} {ca}".lower(), f"{found_t} {fa}".lower()))
    tit  = int(_fuzz.token_sort_ratio(ct.lower(), found_t.lower()))
    if not ca.strip() and not fa.strip():
        art = 100
    else:
        art = int(_fuzz.token_sort_ratio(ca.lower(), fa.lower()))
    return comb, tit, art


def _ideal_pass_hunter(comb: int, tit: int, art: int) -> bool:
    """
    Determina si un match cumple criterios de paso ideal del sistema Hunter.
    
    Implementa la lógica de aceptación automática con dos estrategias:
    1. Score combinado ≥85% (FUZZY_IDEAL) con artista ≥60% y título ≥55%
    2. Artista perfecto/casi perfecto + título ≥60% (salvamento)
    """
    if comb >= FUZZY_IDEAL and art >= _ARTIST_IDEAL_MIN and tit >= _TITLE_IDEAL_MIN:
        return True
    if art == ARTIST_PERFECT and tit >= FUZZY_TITLE_IDEAL_WHEN_ARTIST_EXACT:
        return True
    if art >= ARTIST_EXACT_MIN and tit >= FUZZY_TITLE_IDEAL_WHEN_ARTIST_EXACT:
        return True
    return False


def _fuzzy_flags_elastic(comb: int, tit: int, art: int) -> tuple[bool, bool]:
    """
    Calcula flags de confianza para un match: needs_review y low_confidence.

    Implementa la lógica de clasificación de matches en tres categorías:
    1. Alta confianza: needs_review=False, low_confidence=False
    2. Confianza baja/media: needs_review=False, low_confidence=True
    3. Requiere revisión: needs_review=True (comb <40% sin salvamento, o artista <40%)
    """
    salvaged = (art >= ARTIST_EXACT_MIN and tit >= FUZZY_TITLE_IDEAL_WHEN_ARTIST_EXACT)
    artist_mismatch = art < FUZZY_REVISION_THRESHOLD
    needs_review = artist_mismatch or (comb < FUZZY_REVISION_THRESHOLD and not salvaged)
    low_conf = (
        not needs_review
        and (
            comb < FUZZY_IDEAL
            or art < _ARTIST_IDEAL_MIN
            or (art >= ARTIST_EXACT_MIN and tit < FUZZY_IDEAL)
        )
    )
    return needs_review, low_conf


def _variants(title: str) -> set[str]:
    return {_canonical_variant_token(m.group(0)) for m in _UNREQUESTED_VARIANT_RE.finditer(str(title or ""))}


def _classical(title, artist, found_title, found_artist, duration_s, found_s) -> bool | None:
    gap = abs(duration_s - found_s) if duration_s and found_s else None
    return classical_match(title, artist, found_title, found_artist, gap, duration_s or 0.0)


# ── Identidad de la grabación ───────────────────────────────────────────
# Los scores fuzzy aceptaban otra canción del mismo artista (o un tributo con
# nombre casi igual). Sin revisión solo pasa el mismo núcleo de título, un
# artista en común y una duración cercana.
_DURATION_REVIEW_S = 12
_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:[,&;+()\[\]]|\bfeat(?:uring|\.)?\s|\bft\.?\s|\band\b|\bwith\b|\sx\s)\s*", re.I,
)
_ARTIST_SAME_RATIO = 92  # erratas sí; «Eminescence» o «Jose Joel» no
_DASH_RE = re.compile(r"\s+[-–—]\s+")
# Sufijos tras guion que core_title conserva y no cambian la grabación.
_EDITION_SEGMENT_RE = re.compile(
    r"^(?:from\b.*|bonus\s+track|edited\s+version|(?:original\s+)?(?:\d{4}\s+)?version|"
    r".*\bremasters?(?:\s+\d{4})?|"
    r"(?:\d{4}\s+)?(?:digital(?:ly)?\s+)?(?:remaster(?:ed)?|stereo|mono|mix)"
    r"(?:\s+(?:version|mix|\d{4}))?)$",
    re.I,
)
_LATIN_RE = re.compile(r"[a-z]", re.I)
_CJK_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
# Trozos que describen la toma, no el título: no sirven como nombre alternativo.
_NOT_A_TITLE_RE = re.compile(
    r"\b(?:ver(?:sion|\.)?|size|(?:re)?mix|vocal|instrumental|karaoke|live|edit|remaster(?:ed)?|op|ed|ost)\b",
    re.I,
)
_BRACKET_ALT_RE = re.compile(r"^(.*?)\s*[(\[]([^()\[\]]+)[)\]]\s*$")


def _other_script_names(raw: str) -> list[str]:
    """«彼女に言って (Diz A Ela)» y «真夜中のドア - Mayonaka no Door» traen su nombre latino."""
    found = _BRACKET_ALT_RE.match(raw)
    pairs = [found.groups()] if found else []
    parts = _DASH_RE.split(raw)
    if len(parts) == 2:
        pairs.append((parts[0], parts[1]))
    names: list[str] = []
    for a, b in pairs:
        if bool(_CJK_RE.search(a)) == bool(_CJK_RE.search(b)):
            continue
        latin = b if _CJK_RE.search(a) else a
        if _LATIN_RE.search(latin) and not _NOT_A_TITLE_RE.search(latin) and not _is_weak_qualifier(latin):
            names.append(latin.strip())
    return names
# «(Taylor's Version)» es una regrabación, no una etiqueta de catálogo.
_OWNED_VERSION_RE = re.compile(r"\w['’]s\s+version\b", re.I)


# Otra toma u otro intérprete aunque coincidan título, artista y duración.
_OTHER_TAKE_RE = re.compile(
    r"\b(?:karaoke|cover(?:ed)?|tribute|tributo|homenaje|originally\s+performed|made\s+famous|"
    r"in\s+the\s+style\s+of|al\s+estilo\s+de|loop(?:ed)?|rehearsal|ensayo|reprise|alternat(?:e|ive)\s+(?:take|version)|"
    r"(?:spanish|english|french|german|italian|portuguese|japanese|korean|chinese|mandarin)\s+ver(?:sion)?|"
    r"versi[oó]n\s+en\s+\w+)\b",
    re.I,
)


def _other_takes(title: str) -> set[str]:
    return {" ".join(m.group(0).lower().split()).removesuffix("sion") for m in _OTHER_TAKE_RE.finditer(str(title or ""))}


def _loose(text: str) -> str:
    """Solo letras y números, sin acentos, mayúsculas ni alfabeto cirílico."""
    norm = unicodedata.normalize("NFKD", transliterate_cyrillic(text).casefold())
    return "".join(c for c in norm.replace("&", "and") if c.isalnum())


def _artist_parts(artist: str) -> list[str]:
    text = re.sub(r"\s+-\s+topic\b|vevo\b", "", str(artist or ""), flags=re.I)
    parts = [text, *_ARTIST_SPLIT_RE.split(text)]
    # «Default缺省»: el mismo artista escrito en dos alfabetos.
    if _CJK_RE.search(text) and _LATIN_RE.search(text):
        parts += re.findall(r"[A-Za-z][A-Za-z .'-]+", text)
        parts += ["".join(_CJK_RE.findall(text))]
    return parts


def _artist_names(artist: str) -> set[str]:
    names = {_loose(part) for part in _artist_parts(artist)}
    names |= {name[3:] for name in names if name.startswith("the") and len(name) > 5}
    names.discard("")
    return names


def _same_artist(orig_artist: str, found_artist: str) -> bool:
    if _LETHAL_RE.search(str(found_artist).casefold()) and not _LETHAL_RE.search(
        str(orig_artist).casefold()
    ):
        return False
    wanted = _artist_names(orig_artist)
    if not wanted:
        return True
    found = _artist_names(found_artist)
    if wanted & found:
        return True
    # «Juan Luis Guerra» / «Juan Luis Guerra 4.40»: mismo inicio de dos o más palabras.
    words = [[[_loose(w) for w in re.sub(r"(?i)^\s*the\s+", "", p).split()] for p in _artist_parts(a)]
             for a in (orig_artist, found_artist)]
    if any(
        min(len(a), len(b)) >= 2 and all(x == y for x, y in zip(a, b))
        for a in words[0] for b in words[1]
    ):
        return True
    return any(
        SequenceMatcher(None, a, b).ratio() * 100 >= _ARTIST_SAME_RATIO
        for a in wanted for b in found
    )


def _title_forms(title: str, artists: set[str]) -> set[str]:
    """Núcleos equivalentes de un título: sin créditos, edición ni prefijos."""
    raw = unicodedata.normalize("NFKC", str(title or ""))
    head, colon, tail = raw.partition(":")
    # «Debussy: …» — prefijo con el apellido de un artista acreditado.
    if colon and tail.strip() and not re.search(r"[(\[]", head) and any(
        len(word) >= 4 and any(_loose(word) in name for name in artists)
        for word in head.split()
    ):
        raw = tail
    first, *rest = _DASH_RE.split(raw)
    parts = [first] + [
        p for p in rest
        if not all(_EDITION_SEGMENT_RE.match(q.strip()) or _is_weak_qualifier(q) for q in p.split("/"))
    ]
    # «Artista - Título»
    if len(parts) > 1 and not re.search(r"[(\[]", parts[0]) and any(
        len(n) >= 4 and n in _loose(parts[0]) for n in artists
    ):
        parts = parts[1:]
    texts = [" - ".join(parts)]
    # «original - Romanizado»: un lado sin letras latinas y el otro con ellas.
    if len(parts) == 2 and bool(_LATIN_RE.search(parts[0])) != bool(_LATIN_RE.search(parts[1])):
        texts += parts
    texts += _other_script_names(raw)
    texts = [re.sub(r"(?i)(?<=in)(?:g\b|['’])", "", t) for t in texts]  # Rockin' = Rocking
    forms = {_loose(core_title(t)) for t in texts}
    forms |= {_loose(core_title(clean_metadata(t, "")[0])) for t in texts}
    forms.discard("")
    return forms


def same_recording(
    orig_title: str,
    orig_artist: str,
    found_title: str,
    found_artist: str,
    orig_duration_s: float | None = None,
    found_duration_s: float | None = None,
) -> bool:
    """¿El candidato puede aceptarse sin que el usuario lo revise?"""
    verdict = _classical(
        orig_title, orig_artist, found_title, found_artist, orig_duration_s, found_duration_s,
    )
    if verdict is not None:
        return verdict
    if guests_conflict(orig_title, orig_artist, found_title, found_artist):
        return False
    if _variants(orig_title) != _variants(found_title) or _other_takes(orig_title) != _other_takes(found_title):
        return False
    if bool(_OWNED_VERSION_RE.search(str(orig_title))) != bool(
        _OWNED_VERSION_RE.search(str(found_title))
    ):
        return False
    if (
        orig_duration_s and found_duration_s
        and abs(orig_duration_s - found_duration_s) > _DURATION_REVIEW_S
    ):
        return False
    if not _same_artist(orig_artist, found_artist):
        return False
    artists = _artist_names(orig_artist) | _artist_names(found_artist)
    return bool(_title_forms(orig_title, artists) & _title_forms(found_title, artists))


def demote_if_different(
    result: "SearchResult",
    orig_title: str,
    orig_artist: str,
    found_title: str,
    found_artist: str,
    orig_duration_s: float | None = None,
    found_duration_s: float | None = None,
) -> "SearchResult":
    """Manda a revisión un resultado aceptable que no es la misma grabación.

    Marca ``demoted`` para que Apple no gaste variantes extra de búsqueda. En clásica
    también acepta la misma grabación aunque el título esté escrito de otra forma.
    """
    result.found = (found_title, found_artist, found_duration_s)
    if result.track_id and _classical(
        orig_title, orig_artist, found_title, found_artist, orig_duration_s, found_duration_s,
    ):
        result.needs_review = result.low_confidence = False
        return result
    same = same_recording(
        orig_title, orig_artist, found_title, found_artist, orig_duration_s, found_duration_s,
    )
    if (
        result.track_id and same and str(orig_artist or "").strip()
        and orig_duration_s and found_duration_s and abs(orig_duration_s - found_duration_s) <= 2
    ):
        # «JID» y «JID, 21 Savage, Baby Tate»: la lista de invitados hundía el score de artista.
        result.needs_review = False
        return result
    if result.track_id and not result.needs_review and not same:
        result.needs_review = True
        result.low_confidence = False
        result.demoted = True
    return result


def pack_search_result(
    track_id: str | None,
    found_title: str,
    found_artist: str,
    orig_title: str,
    orig_artist: str,
    isrc: str | None = None,
    *,
    orig_duration_s: float | None = None,
    found_duration_s: float | None = None,
) -> "SearchResult":
    """
    Helper DRY para los 3 hunters (regla 3).

    Evita duplicar `comb,tit,art = _fuzzy_scores_triple(...) -> _fuzzy_flags_elastic`
    en `_yt_pack_result`, `_am_pack_result`, `_sp_build_result`.
    Pasa datos simples, no controles UI (regla 10).
    """
    from core.models import SearchResult as _SR  # evitar ciclo

    if not track_id:
        return _SR(None, False)
    comb, tit, art = _fuzzy_scores_triple(orig_title, orig_artist, found_title, found_artist)
    needs, low = _fuzzy_flags_elastic(comb, tit, art)
    # Simetría bidireccional de variantes: si el origen pide una variante (p. ej.
    # Reverb, Demo, Live, Acoustic) y el destino no la tiene —o viceversa—, marcar
    # revisión manual para que el reporte muestre la incertidumbre.
    if _variants(orig_title) != _variants(found_title):
        needs = True
        low = False
    return demote_if_different(
        _SR(track_id, needs, low_confidence=low, isrc=isrc),
        orig_title, orig_artist, found_title, found_artist,
        orig_duration_s, found_duration_s,
    )


def score_spotify_match(
    local_title: str,
    local_artist: str,
    local_duration_ms: int,
    local_is_explicit: bool,
    sp_title: str,
    sp_artist: str,
    sp_duration_ms: int,
    sp_is_explicit: bool,
) -> int:
    """
    Sistema de puntuacion base 100 para evaluar un resultado de Spotify
    contra un track local.

    Distribucion de pesos:
        60 pts - Fuzzy matching (40 titulo + 20 artista)
        30 pts - Delta de duracion
        10 pts - Bonus de metadata (explicit flag)

    Returns:
        Score entero 0-100. Valores negativos se clampean a 0.
    """
    if HAS_RAPIDFUZZ:
        ct, ca = clean_metadata(local_title, local_artist)
        ft, fa = clean_metadata(sp_title, sp_artist)
        title_ratio  = _fuzz.token_sort_ratio(ct.lower(), ft.lower())
        artist_ratio = _fuzz.token_sort_ratio(ca.lower(), fa.lower())
    else:
        title_ratio  = SequenceMatcher(None, local_title.lower(), sp_title.lower()).ratio() * 100
        artist_ratio = SequenceMatcher(None, local_artist.lower(), sp_artist.lower()).ratio() * 100

    fuzzy_pts = (title_ratio / 100.0) * 40 + (artist_ratio / 100.0) * 20

    if local_duration_ms > 0 and sp_duration_ms > 0:
        delta_ms = abs(local_duration_ms - sp_duration_ms)
        if delta_ms <= 2000:
            duration_pts = 30
        elif delta_ms <= 5000:
            duration_pts = 15
        else:
            duration_pts = -20
    else:
        duration_pts = 0

    metadata_pts = 10 if (local_is_explicit == sp_is_explicit) else 0

    return max(0, int(fuzzy_pts + duration_pts + metadata_pts))


def _joji_trikeyword_query(title: str, artist: str) -> str:
    """Primeras 3 palabras clave del título + artista."""
    from engine.normalizer import clean_metadata as _cm
    ct, ca = _cm(title, artist)
    words = [w for w in ct.split() if w][:3]
    if not words:
        return ""
    return f"{' '.join(words)} {ca}".strip()


def duration_to_seconds(dur: str) -> Optional[int]:
    """'4:19' → 259 | '1:04:19' → 3859 | '' → None"""
    try:
        parts = [int(p) for p in str(dur).split(':')]
        if len(parts) == 2:
            return parts[0] * 60 + parts[1]
        if len(parts) == 3:
            return parts[0] * 3600 + parts[1] * 60 + parts[2]
    except (ValueError, AttributeError):
        pass
    return None


def validar_match(
    local_title: str,
    local_artist: str,
    remote_result: dict,
    _local_duration_s: Optional[int] = None,
) -> bool:
    """
    Motor de validación multi-capa para resultados de ytmusicapi 1.12.1.

    L2 — Filtro letal     : cover / karaoke / tribute → REJECT (prioritario)
    L1 — Prueba de ácido  : substring + solapamiento de artista → MATCH
    L3 — Fuzzy safety net : SequenceMatcher ≥ 0.65 → MATCH / REJECT
    """
    raw_artists: list = remote_result.get('artists') or []
    r_artists: list[str] = [
        unicodedata.normalize("NFKC", str(a.get('name', ''))).lower()
        for a in raw_artists
        if isinstance(a, dict) and a.get('name')
    ]
    r_artist_str: str = ' '.join(r_artists)

    r_title_raw: str = remote_result.get('title', '')
    r_title: str = _strip_noise(unicodedata.normalize("NFKC", str(r_title_raw))).lower()

    l_title:  str = _normalize_title(unicodedata.normalize("NFKC", str(local_title)))
    l_artist: str = _normalize_title(unicodedata.normalize("NFKC", str(local_artist)))

    # L2: Filtro letal (antes de L1 para no aceptar covers, karaokes ni tributos).
    # Con límites de palabra: como subcadena, «cover» rechazaba «Covert».
    if _LETHAL_RE.search(r_title):
        return False
    # Regla simétrica bidireccional: las variantes del origen y del candidato
    # deben coincidir en ambos sentidos (ni el destino añade variantes no
    # pedidas ni sustituye silenciosamente una variante pedida por la normal).
    orig_variants = {
        _canonical_variant_token(m.group(0))
        for m in _UNREQUESTED_VARIANT_RE.finditer(str(local_title))
    }
    cand_variants = {
        _canonical_variant_token(m.group(0))
        for m in _UNREQUESTED_VARIANT_RE.finditer(str(r_title_raw))
    }
    if orig_variants != cand_variants:
        return False

    # Puerta de duración extrema: evita snippets (20s) o loops "1 hour" (3600s)
    # cuando conocemos la duración real de ambas pistas.
    if _local_duration_s and _local_duration_s >= 30:
        remote_s = (
            remote_result.get("duration_seconds")
            or duration_to_seconds(remote_result.get("duration", ""))
        )
        if remote_s and abs(remote_s - _local_duration_s) > 45:
            ratio = remote_s / _local_duration_s
            if ratio < 0.45 or ratio > 2.2:
                return False

    # L1: Prueba de ácido (exige título y artista no vacíos)
    title_match: bool = bool(l_title and r_title) and ((l_title in r_title) or (r_title in l_title))
    artist_match: bool = bool(l_artist and r_artist_str) and (
        l_artist in r_artist_str
        or r_artist_str in l_artist
        or any(word in r_artist_str for word in l_artist.split() if len(word) > 2)
    )
    if title_match and artist_match:
        return True

    # L3: Fuzzy safety net — si ambos artistas existen, exigir también similitud
    # mínima de artista para que un título largo no enmascare un artista ajeno.
    if l_artist and r_artist_str and not artist_match:
        if SequenceMatcher(None, l_artist, r_artist_str).ratio() < 0.50:
            return False
    l_full = unicodedata.normalize("NFKC", f"{l_title} {l_artist}")
    r_full = unicodedata.normalize("NFKC", f"{r_title} {r_artist_str}")
    return SequenceMatcher(None, l_full, r_full).ratio() >= 0.65


def _yt_select_best(
    name: str,
    artist: str,
    results: list[dict],
    local_duration_s: Optional[int],
) -> Optional[dict]:
    """
    Evalúa los resultados de ytmusicapi.search() y elige el mejor.
    Tie-breaker A: preferir resultType == 'song'.
    Tie-breaker B: duración más cercana al original (±5s).
    Devuelve el dict elegido (ya validado) para evitar re-validar en el caller.
    """
    DURATION_MARGIN_S = 5

    candidates: list[dict] = []
    for result in results:
        if not isinstance(result, dict) or not result.get('videoId'):
            continue
        if validar_match(name, artist, result, local_duration_s) or _classical(
            name, artist, result.get('title', ''),
            ", ".join(a.get('name') or '' for a in result.get('artists') or [] if isinstance(a, dict)),
            local_duration_s,
            result.get('duration_seconds') or duration_to_seconds(result.get('duration', '')),
        ):
            candidates.append(result)

    if not candidates:
        return None

    # Antes que el orden de YouTube, los que no necesitarían revisión.
    accepted = [
        c for c in candidates
        if same_recording(
            name, artist, c.get('title', ''),
            ", ".join(a.get('name') or '' for a in c.get('artists') or [] if isinstance(a, dict)),
            local_duration_s,
            c.get('duration_seconds') or duration_to_seconds(c.get('duration', '')),
        )
    ]
    candidates = accepted or candidates

    songs = [c for c in candidates if c.get('resultType') == 'song']
    pool  = songs if songs else candidates

    if local_duration_s is not None and len(pool) > 1:
        def _delta(c: dict) -> float:
            remote_s = (
                c.get('duration_seconds')
                or duration_to_seconds(c.get('duration', ''))
            )
            return abs(remote_s - local_duration_s) if remote_s is not None else float('inf')

        within_margin = [c for c in pool if _delta(c) <= DURATION_MARGIN_S]
        if within_margin:
            pool = within_margin

    return pool[0]
