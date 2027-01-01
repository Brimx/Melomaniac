"""Perfil y recomendaciones reproducibles a partir de evidencia personal."""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from itertools import islice
from math import log1p
from typing import Iterable, Mapping
import re

from core.models import Track
from core.music_identity import recording_ref, source_ref
from engine.flow import (
    AcousticFeatures, MusicalContent, artist_key, listening_weight, shuffle_indices, similarity, style_keys,
)
from engine.normalizer import normalize_isrc

_REISSUE = re.compile(r"remaster|reissue|reedici[oó]n|anniversary|deluxe|expanded|re.recording", re.I)
_CATALOG_DATES = frozenset({"apple music", "spotify"})
FLOW_MIXES = ("familiar", "balanced", "exploratory")
DEFAULT_FLOW_MIX = "balanced"
FLOW_SHELF_SIZE = 10
# Tope de canciones de un mismo artista y de un mismo disco en una lista. Solo se
# supera para que la lista no baje de FLOW_SHELF_SIZE cuando faltan alternativas.
FLOW_MAX_PER_ARTIST = 3
FLOW_MAX_PER_ALBUM = 2

# En descubrimiento solo hay grabaciones nuevas. 1 = artista conocido, 2 = nuevo.
_DISCOVERY_PATTERNS = {
    "familiar": (1, 1, 2, 1, 1),
    "balanced": (1, 2),
    "exploratory": (2, 2, 1, 2, 2),
}

def discovery_new_percent(mix: str) -> int:
    pattern = _DISCOVERY_PATTERNS.get(mix, _DISCOVERY_PATTERNS[DEFAULT_FLOW_MIX])
    return round(100 * pattern.count(2) / len(pattern))


# Grabación conocida, novedad de artista familiar, novedad de artista nuevo.
_MIX_PATTERNS = {
    "familiar": (0, 1, 0, 1, 0, 2),
    "balanced": (0, 1, 2),
    "exploratory": (2, 2, 1, 2, 2, 0),
}


@dataclass(frozen=True)
class FlowReason:
    code: str
    evidence: str
    reference: Track
    sources: tuple[str, ...]


@dataclass(frozen=True)
class FlowRecommendation:
    track: Track
    score: float
    reason: FlowReason


@dataclass(frozen=True)
class FlowGroup:
    key: tuple[str, ...]
    label: str
    representative: FlowRecommendation


@dataclass(frozen=True)
class FlowAffinity:
    recording_ref: str
    track: Track
    weight: float
    sources: tuple[str, ...]


@dataclass(frozen=True)
class FlowProfile:
    affinities: tuple[FlowAffinity, ...]
    known_recordings: frozenset[str]
    listening_days: int
    source_counts: tuple[tuple[str, int], ...]
    updated_at: datetime
    version: int = 1


@dataclass(frozen=True)
class FlowResult:
    profile: FlowProfile
    songs: tuple[FlowRecommendation, ...]
    artists: tuple[FlowGroup, ...]
    albums: tuple[FlowGroup, ...]
    rotation: tuple[FlowRecommendation, ...]
    new_releases: tuple[FlowGroup, ...]
    # Discos que el usuario ya empezó y a los que les faltan canciones.
    completions: tuple[FlowGroup, ...] = ()


@dataclass(frozen=True)
class FlowFeedback:
    hidden: frozenset[str] = frozenset()
    rejected: frozenset[str] = frozenset()
    artist_seeds: frozenset[str] = frozenset()
    excluded_artists: frozenset[str] = frozenset()
    excluded_albums: frozenset[str] = frozenset()


@dataclass(frozen=True)
class _Listen:
    ref: str
    source: str
    at: datetime
    day: date
    track: Track
    counted: bool
    bonus: bool
    skip: bool


def _aware(value: datetime) -> datetime:
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def _date(value: object) -> datetime | None:
    if not isinstance(value, (str, datetime)):
        return None
    try:
        return _aware(datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None


def _number(value: object) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError, OverflowError):
        return 0


def _text(row: Mapping[str, object], key: str) -> str:
    value = row.get(key)
    return value.strip() if isinstance(value, str) else ""


def _track_from_listen(row: Mapping[str, object]) -> Track:
    return Track(
        id="", name=_text(row, "title"), artist=_text(row, "artist"), album=_text(row, "album"),
        duration="", img_url="", platform="", genre=_text(row, "genre"),
        duration_ms=_number(row.get("duration_ms")), isrc=_text(row, "isrc") or None,
        release_date=_text(row, "release_date"),
    )


def _read_listens(
    rows: Iterable[Mapping[str, object]], catalog: dict[str, Track], now: datetime,
    aliases: Mapping[str, str],
) -> list[_Listen]:
    records = []
    seen = set()
    for row in rows:
        at = _date(row.get("started_at_utc") or row.get("happened_at_utc"))
        if at is None or at > now or row.get("anchor") == "observed":
            continue
        track = _track_from_listen(row)
        ref = _text(row, "recording_ref") or (recording_ref(track) if track.name and track.artist else "")
        ref = aliases.get(ref, ref)
        source = _text(row, "source") or _text(row, "source_id") or "local"
        account = _text(row, "account_ref")
        event = _text(row, "event_id") or _text(row, "attempt_id") or _text(row, "source_event_id")
        stamp = (source, account, event) if event else (source, account, ref, at)
        if not ref or stamp in seen:
            continue
        played = _number(row.get("played_ms"))
        covered = _number(row.get("covered_ms"))
        duration = track.duration_ms
        ended = row.get("ended_naturally") is True
        local = source == "local"
        if "counted" in row:
            counted = row["counted"] is True
        elif local:
            counted = played >= 30_000 or (ended and 0 < duration < 60_000 and covered * 2 >= duration)
        else:
            counted = played >= 30_000 or row.get("evidence") == "declared"
        coverage_high = duration > 0 and covered * 5 > duration * 4
        measured = row.get("quality") == "measured"
        skip = (local and measured and row.get("end_reason") == "next"
                and not ended and 0 < played < 30_000 and not coverage_high
                and (duration == 0 or duration >= 60_000))
        if not (counted or played or skip):
            continue
        seen.add(stamp)
        offset = row.get("offset_min")
        day = (at + timedelta(minutes=offset)).date() if type(offset) is int and abs(offset) < 1440 else at.date()
        records.append(_Listen(
            ref, source, at, day, catalog.get(ref, track), counted,
            bool(local and measured and coverage_high), bool(skip),
        ))
    return sorted(records, key=lambda item: (item.at, item.source, item.ref))


def _track_order(track: Track) -> tuple:
    # Los metadatos y la disponibilidad local resuelven copias, nunca el orden externo.
    return (
        not bool(track.source_path), -sum(bool(value) for value in (
            track.artist, track.album, track.genre, track.release_date, track.isrc, track.duration_ms,
        )),
        track.platform.casefold(), track.id, track.name, track.artist, track.album,
        track.genre, track.album_artist, track.release_date, track.source_path, track.source_url,
        track.duration_ms, track.duration, track.track_number, track.img_url,
    )


def _catalog(tracks: Iterable[Track]) -> dict[str, Track]:
    result: dict[str, Track] = {}
    for track in tracks:
        ref = recording_ref(track)
        if ref and track.name and track.artist and (
            ref not in result or _track_order(track) < _track_order(result[ref])
        ):
            result[ref] = track
    return result


def _excluded_artist_keys(feedback: FlowFeedback) -> frozenset[str]:
    return frozenset(key for name in feedback.excluded_artists if (key := artist_key(name)))


def _excluded_album_matchers(feedback: FlowFeedback) -> tuple[frozenset[str], frozenset[tuple[str, str]]]:
    album_only: set[str] = set()
    artist_albums: set[tuple[str, str]] = set()
    for raw in feedback.excluded_albums:
        text = str(raw or "").strip()
        if not text:
            continue
        if "::" in text:
            art_part, alb_part = text.split("::", 1)
            art_k = artist_key(art_part)
            alb_k = artist_key(alb_part)
            if art_k and alb_k:
                artist_albums.add((art_k, alb_k))
            elif alb_k:
                album_only.add(alb_k)
        else:
            alb_k = artist_key(text)
            if alb_k:
                album_only.add(alb_k)
    return frozenset(album_only), frozenset(artist_albums)


def _is_album_excluded(
    track: Track,
    album_only: frozenset[str],
    artist_albums: frozenset[tuple[str, str]],
) -> bool:
    if not album_only and not artist_albums:
        return False
    alb_k = artist_key(track.album)
    if not alb_k:
        return False
    if alb_k in album_only:
        return True
    if artist_albums:
        if (artist_key(track.artist), alb_k) in artist_albums:
            return True
        if track.album_artist and (artist_key(track.album_artist), alb_k) in artist_albums:
            return True
    return False


def _build_profile(
    catalog: dict[str, Track], favorites: dict[str, Track], seeds: dict[str, Track],
    records: list[_Listen], feedback: FlowFeedback, now: datetime,
    playlist_weights: Mapping[str, float],
) -> FlowProfile:
    excluded_artists = _excluded_artist_keys(feedback)
    excluded_alb_only, excluded_art_albs = _excluded_album_matchers(feedback)
    contribution: dict[tuple[str, str, object], Counter[str]] = defaultdict(Counter)
    skip_days: dict[tuple[str, object], float] = defaultdict(float)
    skips: Counter[str] = Counter()
    sources: dict[str, Counter[str]] = defaultdict(Counter)
    details = {item.ref: item.track for item in records}
    counts = Counter()
    for item in records:
        if excluded_artists and artist_key(item.track.artist) in excluded_artists:
            continue
        if _is_album_excluded(item.track, excluded_alb_only, excluded_art_albs):
            continue
        if item.counted:
            counts[item.source] += 1
        if item.ref in feedback.rejected:
            continue
        day = item.day
        artist = artist_key(item.track.artist) or item.ref
        if item.counted:
            contribution[item.source, artist, day][item.ref] += 1.0 + (0.5 if item.bonus else 0.0)
        elif item.skip:
            skips[item.ref] += 1
            if skips[item.ref] >= 2:
                penalty = min(0.25, 0.5 - skip_days[artist, day])
                skip_days[artist, day] += penalty
                sources[item.source][item.ref] -= penalty * listening_weight((now - item.at).total_seconds() / 86400)
    for (source, _, day), tracks in contribution.items():
        total = tracks.total()
        days = max(0, (now.date() - day).days)
        factor = min(3.0, log1p(total)) * listening_weight(days) / total
        for ref, weight in tracks.items():
            sources[source][ref] += weight * factor
    external_total = sum(
        min(4.0, sum(max(0.0, value) for value in signal.values()))
        for source, signal in sources.items() if source != "local"
    )
    weights: Counter[str] = Counter()
    provenance: dict[str, set[str]] = defaultdict(set)
    for source, signal in sources.items():
        positive = sum(max(0.0, value) for value in signal.values())
        factor = min(1.0, (12.0 if source == "local" else 4.0) / max(1.0, positive))
        if source != "local":
            factor *= min(1.0, 6.0 / max(1.0, external_total))
        for ref, weight in signal.items():
            weights[ref] += weight * factor
            if weight > 0:
                provenance[ref].add(source)
    for source, entries, weight in (("favorite", favorites, 3.0), ("seed", seeds, 4.0)):
        for ref, entry_track in entries.items():
            if ref not in feedback.rejected and (
                not excluded_artists or artist_key(entry_track.artist) not in excluded_artists
            ) and not _is_album_excluded(entry_track, excluded_alb_only, excluded_art_albs):
                weights[ref] += weight
                provenance[ref].add(source)
    favorite_keys = {key for track in favorites.values() for key in _library_recording_keys(track)}
    for ref, weight in playlist_weights.items():
        track = catalog.get(ref)
        if (track and ref not in favorites and ref not in feedback.rejected and weight > 0
                and (not excluded_artists or artist_key(track.artist) not in excluded_artists)
                and not _is_album_excluded(track, excluded_alb_only, excluded_art_albs)
                and favorite_keys.isdisjoint(_library_recording_keys(track))):
            weights[ref] += weight
            provenance[ref].add("playlist")
    details.update(catalog)
    details.update(favorites)
    details.update(seeds)
    affinities = tuple(
        FlowAffinity(ref, details[ref], value, tuple(sorted(provenance[ref])))
        for ref, value in sorted(weights.items(), key=lambda item: (-item[1], item[0]))
        if value > 0 and ref in details and details[ref].artist
        and (not excluded_artists or artist_key(details[ref].artist) not in excluded_artists)
        and not _is_album_excluded(details[ref], excluded_alb_only, excluded_art_albs)
    )
    return FlowProfile(
        affinities, frozenset(item.ref for item in records) | frozenset(favorites),
        len({item.day for item in records if item.counted}), tuple(sorted(counts.items())), now,
    )


def _content(track: Track, acoustic: AcousticFeatures | None = None, artist_ref: str = "") -> MusicalContent:
    return MusicalContent(
        artist_key(track.artist), artist_key(track.album), artist_key(track.album_artist),
        style_keys(track.genre or ""), acoustic, artist_ref,
    )


def _library_text(value: str) -> str:
    # Conserva los calificadores de versión aunque cambien sus separadores.
    return " ".join(re.findall(r"[^\W_]+", artist_key(value)))


def _library_album(track: Track) -> tuple[str, str]:
    return _library_text(track.album_artist or track.artist), _library_text(track.album)


def _library_recording_keys(track: Track) -> Iterable[tuple[str, ...]]:
    platform = artist_key(track.platform)
    if track.source_path and "://" not in track.source_path:
        yield ("source", source_ref(track))
    if platform and platform != "local" and track.id and "://" not in str(track.id):
        yield ("provider", platform, str(track.id))
    code = normalize_isrc(track.isrc)
    if code and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{3}\d{7}", code):
        yield ("isrc", code)
    title, artist = _library_text(track.name), _library_text(track.artist)
    if title and artist:
        yield ("metadata", artist, title)


def artist_essentials(tracks: Iterable[Track]) -> list[Track]:
    """Selección local del top del proveedor, una primera vuelta por álbum."""
    seen, albums = set(), set()
    first, rest = [], []
    for track in tracks:
        keys = set(_library_recording_keys(track))
        if not track.name or not keys or not seen.isdisjoint(keys):
            continue
        seen.update(keys)
        album = _library_text(track.album or "")
        (first if album not in albums else rest).append(track)
        albums.add(album)
    selection = first + rest
    return selection[:12] if len(selection) >= 3 else []


def discovery_seeds(profile: FlowProfile, turn=0, *, limit=4, describe=None, mix=DEFAULT_FLOW_MIX) -> list[Track]:
    """Combina afinidad por artista, géneros y escuchas sin favorecer listas enormes."""
    artists = defaultdict(list)
    for entry in profile.affinities:
        key = artist_key(entry.track.artist)
        if key:
            artists[key].append(entry)
    if not artists or limit <= 0:
        return []

    def priority(key):
        rows = artists[key]
        # Las afinidades ya incorporan recencia, saltos y escuchas completas.
        return rows[0].weight + sum(r.weight for r in rows[1:5]) / 4

    ordered = sorted(artists, key=priority, reverse=True)
    # La mezcla central conserva la selección original. Explorar abre otra ventana.
    if mix == "exploratory":
        turn += 1
    offset = (turn * limit) % len(ordered)
    pool = ordered[offset:] + ordered[:offset]
    listened = next((k for k in ordered if any("local" in r.sources for r in artists[k])), None)
    choices = {k: artists[k][turn % len(artists[k])].track for k in pool}
    if mix == "familiar":
        return [artists[k][(turn + 1) % len(artists[k])].track for k in pool[:limit]]
    genres = {k: style_keys(choices[k].genre or "") for k in pool}
    sounds = {}
    if describe:
        for key in [k for k in pool if choices[k].source_path][:6]:
            sound = describe(choices[key])
            if sound:
                sounds[key] = sound
    result, styles, selected_sounds = [], set(), []
    while pool and len(result) < limit:
        def value(key):
            novel = bool(genres[key] - styles)
            distance = 0
            if key in sounds and selected_sounds:
                distance = 1 - max(sounds[key].similarity(s) for s in selected_sounds)
            return (not result and key == listened, bool(result) and novel,
                    bool(result) and bool(genres[key]) and not (genres[key] & styles),
                    distance, priority(key) if not turn else 0)
        key = max(pool, key=value)
        pool.remove(key)
        styles.update(genres[key])
        if key in sounds:
            selected_sounds.append(sounds[key])
        result.append(choices[key])
    return result


def _references(affinities: tuple[FlowAffinity, ...]) -> list[FlowAffinity]:
    """Reparte el presupuesto de referencias entre gustos antes de comparar."""
    artists: dict[str, deque[FlowAffinity]] = defaultdict(deque)
    for entry in affinities:
        artists[artist_key(entry.track.artist)].append(entry)
    entries = []
    for _ in range(3):
        for queue in artists.values():
            if queue:
                entries.append(queue.popleft())
                if len(entries) == 72:
                    return entries
    return entries


def _rank(
    candidates: dict[str, Track], profile: FlowProfile, feedback: FlowFeedback,
    acoustics: Mapping[str, AcousticFeatures], artist_refs: Mapping[str, str],
    related: Mapping[str, str] | None = None,
) -> list[FlowRecommendation]:
    related = related or {}

    def describe(ref: str, track: Track) -> MusicalContent:
        return _content(track, acoustics.get(ref), artist_refs.get(ref, ""))

    anchors = _references(profile.affinities)
    # Una radio minoritaria puede estar fuera de las primeras 72 referencias.
    missing = set(related.values()) - {artist_key(a.track.artist) for a in anchors}
    for affinity in profile.affinities:
        if not missing:
            break
        artist = artist_key(affinity.track.artist)
        if artist in missing:
            anchors.append(affinity)
            missing.remove(artist)
    references = [(entry, describe(entry.recording_ref, entry.track)) for entry in anchors]
    excluded_artists = _excluded_artist_keys(feedback)
    excluded_alb_only, excluded_art_albs = _excluded_album_matchers(feedback)
    ranked = []
    for ref, track in candidates.items():
        if ref in feedback.hidden or ref in feedback.rejected:
            continue
        if excluded_artists and artist_key(track.artist) in excluded_artists:
            continue
        if _is_album_excluded(track, excluded_alb_only, excluded_art_albs):
            continue
        candidate = describe(ref, track)
        related_artist = related.get(candidate.artist_ref or candidate.artist)
        best: FlowRecommendation | None = None
        for entry, content in references:
            musical, code, evidence = similarity(candidate, content)
            if ref == entry.recording_ref:
                musical, code, evidence = 1.0, "same_recording", entry.track.name
            # Un artista relacionado con una semilla hereda parte de su afinidad;
            # nunca se presenta como si fuera la misma grabación o el mismo artista.
            if (0.7 > musical and related_artist == content.artist
                    and candidate.artist != content.artist):
                musical, code, evidence = 0.7, "related", entry.track.artist
            score = musical * entry.weight
            if score > 0 and (best is None or score > best.score):
                best = FlowRecommendation(
                    track, score, FlowReason(code, evidence, entry.track, entry.sources),
                )
        if best is not None:
            ranked.append(best)
    return sorted(ranked, key=lambda item: (-item.score, recording_ref(item.track)))


def _spread_keys(item: FlowRecommendation) -> tuple[str, tuple[str, str] | None]:
    """Artista y disco a efectos de variedad; sin nombre de disco no hay disco que repetir."""
    album = _library_album(item.track)
    return artist_key(item.track.artist), album if album[1] else None


class _Quota:
    """Cuenta artistas y discos ya presentes en una lista."""

    def __init__(self, items: Iterable[FlowRecommendation] = ()) -> None:
        self.artists: Counter = Counter()
        self.albums: Counter = Counter()
        for item in items:
            self.add(item)

    def add(self, item: FlowRecommendation) -> None:
        artist, album = _spread_keys(item)
        self.artists[artist] += 1
        if album:
            self.albums[album] += 1

    def fits(self, item: FlowRecommendation, extra: int = 0) -> bool:
        artist, album = _spread_keys(item)
        return (self.artists[artist] < FLOW_MAX_PER_ARTIST + extra
                and (not album or self.albums[album] < FLOW_MAX_PER_ALBUM + extra))


def _alternate(recommendations: Iterable[FlowRecommendation], limit: int) -> tuple[FlowRecommendation, ...]:
    pool = list(recommendations)
    result = []
    artists, albums, origins = Counter(), Counter(), Counter()
    keys = [(*_spread_keys(item), artist_key(item.reason.reference.artist)) for item in pool]
    for _ in range(min(max(0, limit), len(pool))):
        index = min(range(len(keys)), key=lambda i: (
            artists[keys[i][0]], albums[keys[i][1]] if keys[i][1] else 0, origins[keys[i][2]],
        ))
        artist, album, origin = keys.pop(index)
        artists[artist] += 1
        albums[album] += 1
        origins[origin] += 1
        result.append(pool.pop(index))
    return tuple(result)


def _interleave(
    queues: Mapping[int, Iterable[FlowRecommendation]], pattern: tuple[int, ...], limit: int,
) -> tuple[FlowRecommendation, ...]:
    """Recorre el patrón de mezcla saltando lo que supera el tope por artista o disco."""
    pending = {index: list(queue) for index, queue in queues.items()}
    result: list[FlowRecommendation] = []
    quota = _Quota()
    extra, stop = 0, limit
    while len(result) < stop and any(pending.values()):
        before = len(result)
        for index in pattern:
            queue = pending.get(index, [])
            position = next((i for i, item in enumerate(queue) if quota.fits(item, extra)), None)
            if position is None:
                continue
            item = queue.pop(position)
            quota.add(item)
            result.append(item)
            if len(result) == stop:
                break
        if len(result) == before:
            # Nadie más cabe en el tope: repetir solo hasta no dejar la lista casi vacía.
            stop = min(limit, FLOW_SHELF_SIZE)
            extra += 1
    return tuple(result)


def _groups(
    ranked: Iterable[FlowRecommendation], *, album: bool, limit: int, artist_refs: Mapping[str, str],
) -> tuple[FlowGroup, ...]:
    groups: dict[tuple[str, ...], FlowGroup] = {}
    for item in ranked:
        track = item.track
        content = _content(track, artist_ref=artist_refs.get(recording_ref(track), ""))
        if album:
            if not content.album_key:
                continue
            key = content.album_key
            label = track.album
        else:
            key, label = (content.artist_ref or content.artist,), track.artist
        groups.setdefault(key, FlowGroup(key, label, item))
        if not album and len(groups) >= limit:
            break
    if album:
        # Mostrar primero un disco por artista antes de repetir su discografía.
        seen = set()
        first, rest = [], []
        for group in groups.values():
            artist = group.key[0]
            (rest if artist in seen else first).append(group)
            seen.add(artist)
        return tuple((first + rest)[:limit])
    return tuple(islice(groups.values(), limit))


def _rotation(
    records: list[_Listen], candidates: dict[str, Track], feedback: FlowFeedback, now: datetime,
) -> list[FlowRecommendation]:
    dates: dict[str, set] = defaultdict(set)
    sources: dict[str, set[str]] = defaultdict(set)
    counts: Counter[str] = Counter()
    since = now - timedelta(days=30)
    for event in records:
        if event.counted and event.at >= since:
            dates[event.ref].add(event.day)
            sources[event.ref].add(event.source)
            counts[event.ref] += 1
    result = []
    excluded_artists = _excluded_artist_keys(feedback)
    excluded_alb_only, excluded_art_albs = _excluded_album_matchers(feedback)
    for ref, count in counts.items():
        track = candidates.get(ref)
        if (track and len(dates[ref]) >= 2 and ref not in feedback.hidden and ref not in feedback.rejected
                and (not excluded_artists or artist_key(track.artist) not in excluded_artists)
                and not _is_album_excluded(track, excluded_alb_only, excluded_art_albs)):
            reason = FlowReason("rotation", str(len(dates[ref])), track, tuple(sorted(sources[ref])))
            result.append(FlowRecommendation(track, float(count), reason))
    return sorted(result, key=lambda item: (-item.score, recording_ref(item.track)))


def _release_candidates(
    candidates: Iterable[Track], known: frozenset[str], now: datetime,
) -> list[Track]:
    result = []
    for track in candidates:
        date = _date(track.release_date)
        if (track.platform.casefold() in _CATALOG_DATES and date and len(track.release_date) == 10
                and now.date() - timedelta(days=45) <= date.date() <= now.date()
                and recording_ref(track) not in known and not _REISSUE.search(f"{track.album} {track.name}")):
            result.append(track)
    return result


class FlowCatalog:
    """Proyección local de un conjunto de candidatos y las fuentes autorizadas."""

    def __init__(
        self, candidates: Iterable[Track], *, favorites: Iterable[Track] = (),
        listens: Iterable[Mapping[str, object]] = (), seeds: Iterable[Track] = (),
        feedback: FlowFeedback = FlowFeedback(), now: datetime | None = None,
        acoustics: Mapping[str, AcousticFeatures] | None = None,
        artist_refs: Mapping[str, str] | None = None,
        recording_aliases: Mapping[str, str] | None = None,
        related: Mapping[str, str] | None = None,
        exclude: Iterable[str] = (),
        library_tracks: Iterable[Track] = (),
        playlist_weights: Mapping[str, float] | None = None,
    ) -> None:
        self._now = _aware(now) if now else datetime.now(timezone.utc)
        self._feedback = feedback
        self._artist_refs = dict(artist_refs or {})
        self._related = dict(related or {})
        # Lo que ya está en la biblioteca sigue alimentando el perfil, pero no se
        # recomienda: Flow debe descubrir, no repetir la colección del usuario.
        self._excluded_refs = frozenset(exclude)
        library_tracks = tuple(library_tracks)
        self._owned_recordings = {
            key for track in library_tracks for key in _library_recording_keys(track)
        }
        self._owned_albums = {key for key in map(_library_album, library_tracks) if all(key)}
        library_catalog = _catalog(library_tracks)
        self._acoustics = dict(acoustics or {})
        candidates = list(candidates)
        self._favorites = _catalog(favorites)
        self._candidates = _catalog([*candidates, *self._favorites.values()])
        self._seeds = _catalog(seeds)
        excluded_artists = _excluded_artist_keys(feedback)
        for name in sorted(feedback.artist_seeds):
            if excluded_artists and artist_key(name) in excluded_artists:
                continue
            seed = Track(id="", name=name, artist=name, album="", duration="", img_url="", platform="flow_seed")
            matches = {
                self._artist_refs[ref] for ref, track in self._candidates.items()
                if self._artist_refs.get(ref) and artist_key(track.artist) == artist_key(name)
            }
            if len(matches) > 1:
                continue
            ref = recording_ref(seed)
            if matches:
                self._artist_refs[ref] = next(iter(matches))
            self._seeds[ref] = seed
        self._records = _read_listens(
            listens, {**library_catalog, **self._favorites, **self._seeds, **self._candidates}, self._now,
            recording_aliases or {},
        )
        self.profile = _build_profile(
            {**library_catalog, **self._candidates}, self._favorites, self._seeds,
            self._records, feedback, self._now, playlist_weights or {},
        )
        self._discoverable = {
            ref: track for ref, track in self._candidates.items() if self._is_missing(ref, track)
        }
        self._ranked = _rank(self._discoverable, self.profile, feedback, self._acoustics,
                             self._artist_refs, self._related)

        def artist_identity(track: Track, ref: str) -> str:
            return self._artist_refs.get(ref) or artist_key(track.artist)

        familiar_artists = {
            artist_identity(item.track, item.recording_ref) for item in self.profile.affinities
        }
        self._buckets: tuple[list[FlowRecommendation], ...] = ([], [], [])
        for item in self._ranked:
            ref = recording_ref(item.track)
            if ref in self.profile.known_recordings:
                self._buckets[0].append(item)
            elif artist_identity(item.track, ref) in familiar_artists:
                self._buckets[1].append(item)
            else:
                self._buckets[2].append(item)
        self._release_pool = _catalog(_release_candidates(
            (track for track in self._discoverable.values() if _library_album(track) not in self._owned_albums),
            self.profile.known_recordings, self._now,
        ))

    def own(self, track: Track) -> None:
        """Da por propia una grabación recién guardada, sin reconstruir el catálogo."""
        self._owned_recordings.update(_library_recording_keys(track))
        album = _library_album(track)
        if all(album):
            self._owned_albums.add(album)

        def missing(item: FlowRecommendation) -> bool:
            return self._is_missing(recording_ref(item.track), item.track)

        self._discoverable = {r: t for r, t in self._discoverable.items() if self._is_missing(r, t)}
        self._ranked = list(filter(missing, self._ranked))
        self._buckets = tuple(list(filter(missing, bucket)) for bucket in self._buckets)
        self._release_pool = {
            r: t for r, t in self._release_pool.items()
            if self._is_missing(r, t) and _library_album(t) not in self._owned_albums
        }

    def _is_missing(self, ref: str, track: Track) -> bool:
        """La biblioteca aún no tiene esta grabación."""
        return (ref not in self._excluded_refs
                and self._owned_recordings.isdisjoint(_library_recording_keys(track)))

    def _still_wanted(self, item: FlowRecommendation) -> bool:
        ref = recording_ref(item.track)
        feedback = self._feedback
        return (
            self._is_missing(ref, item.track)
            and ref not in feedback.hidden and ref not in feedback.rejected
            and artist_key(item.track.artist) not in _excluded_artist_keys(feedback)
            and not _is_album_excluded(item.track, *_excluded_album_matchers(feedback))
        )

    def _hold(
        self, keep: tuple[FlowRecommendation, ...], songs: tuple[FlowRecommendation, ...], limit: int,
    ) -> tuple[FlowRecommendation, ...]:
        """Conserva la lista en pantalla y solo cambia los huecos.

        Cada canción que deja de servir (ya guardada, oculta o excluida) se
        sustituye en su misma posición, si es posible por otro artista y disco.
        """
        slots: list[FlowRecommendation | None] = [
            item if self._still_wanted(item) else None for item in keep[:limit]
        ]
        used = {recording_ref(item.track) for item in keep}
        spare = [
            item for item in (*songs, *self._discovery())
            if recording_ref(item.track) not in used
        ]
        spare = list({recording_ref(item.track): item for item in spare}.values())
        quota = _Quota(item for item in slots if item)
        for position, old in enumerate(keep[:limit]):
            if slots[position] or not spare:
                continue
            artist, album = _spread_keys(old)

            def preference(index: int) -> tuple:
                other_artist, other_album = _spread_keys(spare[index])
                return (other_artist == artist or bool(album) and other_album == album,
                        not quota.fits(spare[index]), index)

            item = spare.pop(min(range(len(spare)), key=preference))
            quota.add(item)
            slots[position] = item
        result = [item for item in slots if item]
        # Si la lista venía corta y ahora hay más, se añaden al final.
        for item in spare:
            if len(result) >= min(limit, len(songs)):
                break
            if quota.fits(item):
                quota.add(item)
                result.append(item)
        return tuple(result)

    def _discovery(self) -> list[FlowRecommendation]:
        return [
            item for item in self._ranked if recording_ref(item.track) not in self.profile.known_recordings
        ]

    def build(self, limit: int = 25, *, mix: str = DEFAULT_FLOW_MIX,
              previous: frozenset[str] = frozenset(),
              keep: tuple[FlowRecommendation, ...] = ()) -> FlowResult:
        fresh = self._discovery()
        limit = max(0, limit)
        songs = self.station("discovery", limit, mix=mix, previous=previous)
        if keep:
            songs = self._hold(tuple(keep), songs, limit)
        featured = {recording_ref(item.track) for item in songs}
        grouped = [*songs, *(item for item in fresh if recording_ref(item.track) not in featured)]
        releases = _rank(self._release_pool, self.profile, self._feedback, self._acoustics,
                         self._artist_refs, self._related)
        # Desacoplar «Artistas para ti» del contenido y orden exacto de la mezcla superior:
        # priorizar artistas afines distintos a los primeros puestos de la mezcla.
        top_mix_artists = {artist_key(item.track.artist) for item in songs[:5]}
        artist_pool = sorted(
            fresh,
            key=lambda item: (
                artist_key(item.track.artist) in top_mix_artists,
                -item.score,
                recording_ref(item.track),
            ),
        )
        artists = _groups(artist_pool, album=False, limit=limit, artist_refs=self._artist_refs)
        # Dar espacio a otros artistas en la segunda fila cuando hay alternativas.
        visible = {artist_key(group.label) for group in artists[:FLOW_SHELF_SIZE]}
        album_pool = [item for item in grouped if _library_album(item.track) not in self._owned_albums]
        album_pool.sort(key=lambda item: artist_key(item.track.artist) in visible)
        # _ranked ya excluye ocultos, rechazados y lo que el usuario tiene.
        missing = [item for item in self._ranked if _library_album(item.track) in self._owned_albums]
        return FlowResult(
            self.profile, songs, artists,
            _groups(album_pool, album=True, limit=limit, artist_refs=self._artist_refs),
            _alternate(_rotation(self._records, self._candidates, self._feedback, self._now), limit),
            _groups(releases, album=True, limit=limit, artist_refs=self._artist_refs),
            _groups(missing, album=True, limit=limit, artist_refs=self._artist_refs),
        )

    def station(
        self, mode: str, limit: int = 25, *, mix: str = DEFAULT_FLOW_MIX,
        previous: frozenset[str] = frozenset(),
    ) -> tuple[FlowRecommendation, ...]:
        if mode not in ("personal", "discovery"):
            raise ValueError("Modo de estación desconocido")
        patterns = _DISCOVERY_PATTERNS if mode == "discovery" else _MIX_PATTERNS
        pattern = patterns.get(mix, patterns[DEFAULT_FLOW_MIX])
        queues = {}
        for index in dict.fromkeys(pattern):
            pool = self._buckets[index]
            if mode == "discovery" and mix == "exploratory" and index == 2:
                styles = {s for entry in self.profile.affinities for s in style_keys(entry.track.genre or "")}
                pool = sorted(pool, key=lambda x: not (style_keys(x.track.genre or "") - styles))
            if previous:
                fresh, repeats = [], []
                for item in pool:
                    (repeats if recording_ref(item.track) in previous else fresh).append(item)
                # Colas completas: el tope puede saltarse muchas de las primeras.
                queues[index] = (*_alternate(fresh, len(fresh)), *_alternate(repeats, len(repeats)))
            else:
                queues[index] = _alternate(pool, len(pool))
        return _interleave(queues, pattern, limit)

    def artist_station(
        self, artist: str, limit: int = 25, *, artist_ref: str = "",
    ) -> tuple[FlowRecommendation, ...]:
        key = artist_key(artist)
        if not key or key in _excluded_artist_keys(self._feedback):
            return ()
        matches = {ref: track for ref, track in self._candidates.items() if artist_key(track.artist) == key}
        verified = {self._artist_refs[ref] for ref in matches if self._artist_refs.get(ref)}
        if not artist_ref and len(verified) > 1:
            return ()
        selected = artist_ref or next(iter(verified), "")
        excluded_alb_only, excluded_art_albs = _excluded_album_matchers(self._feedback)
        rows = (
            FlowRecommendation(track, 1.0, FlowReason("artist_station", artist, track, ("seed",)))
            for ref, track in sorted(matches.items()) if self._artist_refs.get(ref, "") == selected
            and ref in self._discoverable and ref not in self._feedback.hidden and ref not in self._feedback.rejected
            and not _is_album_excluded(track, excluded_alb_only, excluded_art_albs)
        )
        return tuple(islice(rows, max(0, limit)))

    def smart_shuffle(
        self, tracks: Iterable[Track], *, current: Track | None = None, manual_count: int = 0,
    ) -> tuple[Track, ...]:
        upcoming = list(tracks)
        fixed = upcoming[:max(0, manual_count)]
        pool = upcoming[len(fixed):]
        scores = {recording_ref(item.track): item.score for item in self._ranked}
        previous = fixed[-1] if fixed else current
        last_artist = artist_key(previous.artist) if previous else None
        order = shuffle_indices(
            [artist_key(track.artist) for track in pool], [scores.get(recording_ref(track), 0.0) for track in pool],
            last_artist,
        )
        return (*fixed, *(pool[index] for index in order))
