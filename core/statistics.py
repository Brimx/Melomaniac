"""Proyecciones independientes de inventario y escucha. Sin cachés ni acceso a disco."""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Iterable

from core.listening import ExternalListen, ListenEvent, utc_datetime
from core.models import Track
from core.music_identity import canonical, recording_ref, source_ref


_ALBUM_EDITION_RE = re.compile(
    r"\s*(?:"
    r"[\(\[](?:[^)\]]*?\b(?:deluxe|remaster(?:ed)?|expanded|anniversary|explicit|clean|bonus|special|collector|edition|version|single|ep|complete)\b)[^)\]]*[\)\]]"
    r"|-\s*(?:single|ep|remaster(?:ed)?(?:\s+\d{4})?|deluxe(?:\s+edition)?|expanded(?:\s+edition)?)\s*$"
    r")",
    re.I,
)
_TITLE_NOISE_RE = re.compile(
    r"\s*(?:"
    r"[\(\[](?:[^)\]]*?\b(?:(?:official\s+(?:music\s+)?(?:video|audio|lyric\s+video|visualizer)|lyric\s+video|visualizer|audio|video|explicit|clean|remaster(?:ed)?|radio\s+edit|single\s+version|album\s+version)\b|(?:feat|ft)\b\.?))[^)\]]*[\)\]]"
    r"|-\s*(?:remaster(?:ed)?(?:\s+\d{4})?|radio\s+edit|single\s+version|album\s+version)\s*$"
    r")",
    re.I,
)
_TITLE_VARIANT_RE = re.compile(
    r"\b(?:live|directo|en\s+vivo|remix|acoustic|acustico|unplugged|instrumental|demo|karaoke|sped\s+up|slowed)\b",
    re.I,
)
_PUNCT_SPACE_RE = re.compile(r"[-/_·•'’`\".,:;!?]+")
_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:;|\+|\s+/\s+|(?<=\S)\s+\b(?:(?:feat|ft)\b\.?\s*|featuring\b\s+|(?:with|x)\b\s+)(?=\S))\s*",
    re.I,
)
# Solo para claves: une «A, B» (Spotify) con «A & B» (Apple). Nunca se muestra.
_ARTIST_KEY_SPLIT_RE = re.compile(
    r"\s*(?:,|;|\+|\s+&\s+|\s+/\s+|(?<=\S)\s+\b(?:(?:feat|ft)\b\.?\s*|featuring\b\s+|(?:with|and|y|x)\b\s+)(?=\S))\s*",
    re.I,
)
_GENRE_SPLIT_RE = re.compile(
    r"\s*(?:,|;|/)\s*",
    re.I,
)


def _strip_accents(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _norm_stat_text(value: str) -> str:
    cleaned = _strip_accents(unicodedata.normalize("NFKC", value or "")).casefold()
    cleaned = _PUNCT_SPACE_RE.sub(" ", cleaned)
    return " ".join(cleaned.split())


def _norm_artist_stat(value: str) -> str:
    raw = _strip_accents(unicodedata.normalize("NFKC", value or "")).casefold()
    parts = [p for seg in _ARTIST_KEY_SPLIT_RE.split(raw) if (p := _norm_stat_text(seg))]
    if not parts:
        return _norm_stat_text(value)
    return " | ".join(sorted(set(parts)))


def _norm_album_stat(value: str) -> str:
    base = value or ""
    while True:
        stripped = _ALBUM_EDITION_RE.sub("", base).strip(" -")
        if stripped == base or not stripped:
            break
        base = stripped
    return _norm_stat_text(base or value)


def _norm_genre_stat(value: str) -> str:
    raw = _strip_accents(unicodedata.normalize("NFKC", value or "")).casefold()
    parts = [p for seg in _GENRE_SPLIT_RE.split(raw) if (p := _norm_stat_text(seg))]
    if not parts:
        return _norm_stat_text(value)
    return " | ".join(sorted(set(parts)))


def _norm_track_stat_key(track: Track) -> tuple[str, str, tuple[str, ...]] | None:
    artist = _norm_artist_stat(track.artist)
    raw_title = unicodedata.normalize("NFKC", track.name or "").strip()
    if not artist or not raw_title:
        return None
    ascii_title = _strip_accents(raw_title)
    variants = tuple(sorted({m.group(0).casefold() for m in _TITLE_VARIANT_RE.finditer(ascii_title)}))
    base = raw_title
    while True:
        stripped = _TITLE_NOISE_RE.sub("", base).strip(" -")
        if stripped == base or not stripped:
            break
        base = stripped
    norm_title = _norm_stat_text(base or raw_title)
    if not norm_title:
        return None
    return (artist, norm_title, variants)


def _prefer_display_text(current: str | None, candidate: str) -> str:
    cand = (candidate or "").strip()
    if not current:
        return cand
    if not cand:
        return current
    # Preferir la forma con mayúsculas reales frente a todo minúsculas, y la más corta/limpia.
    cur_lower = current == current.lower()
    cand_lower = cand == cand.lower()
    if cur_lower and not cand_lower:
        return cand
    if cand_lower and not cur_lower:
        return current
    if len(cand) < len(current):
        return cand
    return current


def _prefer_album_display(
    current: tuple[str, str] | None,
    artist: str,
    album: str,
) -> tuple[str, str]:
    cand_a, cand_al = (artist or "").strip(), (album or "").strip()
    if current is None:
        return (cand_a, cand_al)
    return (
        _prefer_display_text(current[0], cand_a),
        _prefer_display_text(current[1], cand_al),
    )


def _durations_compatible(a_ms: int, b_ms: int) -> bool:
    if not a_ms or not b_ms:
        return True
    return abs(a_ms - b_ms) <= 7000


@dataclass(frozen=True)
class Collection:
    platform: str
    playlist_id: str
    announced: int | None
    tracks: tuple[Track, ...] | None = None


def _with_display(counts: Counter, display: dict) -> dict:
    """Suma por clave canónica pero devuelve la forma original para mostrar."""
    out: dict = {}
    for key, count in counts.items():
        label = display.get(key, key)
        out[label] = out.get(label, 0) + count
    return out


@dataclass(frozen=True)
class Inventory:
    playlists: dict[str, int]
    materialized: int
    announced: int | None
    occurrences: int
    recordings: int
    unresolved: int
    files: int
    duration_ms: int
    known_durations: int
    artists: dict[str, int]
    albums: dict[tuple[str, str], int]
    genres: dict[str, int]
    unknown_genres: int
    conflicts: int


def inventory(collections: Iterable[Collection], *, physical_files: Iterable[str] = ()) -> Inventory:
    """Una grabación por clave salvo ediciones incompatibles. Las ocurrencias sí se repiten."""
    platforms = Counter()
    artists, albums, genres = Counter(), Counter(), Counter()
    seen = set()
    groups: dict[str, list[tuple[tuple[str, str], Track]]] = {}
    conflicts = set()
    announced = 0
    materialized = occurrences = unresolved = 0
    for group in collections:
        key = (group.platform, group.playlist_id)
        if key in seen:
            continue
        seen.add(key)
        platforms[group.platform] += 1
        if group.announced is None or group.announced < len(group.tracks or ()):
            announced = None
        elif announced is not None:
            announced += group.announced
        if group.tracks is None:
            continue
        materialized += 1
        for track in group.tracks:
            occurrences += 1
            ref = recording_ref(track)
            if ref.startswith("unresolved:"):
                unresolved += 1
                continue
            groups.setdefault(ref, []).append((key, track))

    raw_recordings: list[tuple[set[tuple[str, str]], set[str], Track]] = []
    for ref, entries in groups.items():
        if len(entries) == 1:
            col_key, tr = entries[0]
            raw_recordings.append(({col_key}, {canonical(tr.platform)}, tr))
            continue
        # Usar anclas ordenadas evita que el orden de las playlists decida
        # cuántas ediciones de un mismo ISRC existen.
        ordered = sorted(entries, key=lambda pair: (
            canonical(pair[1].name), not pair[1].duration_ms, pair[1].duration_ms, source_ref(pair[1]),
            canonical(pair[1].album), canonical(pair[1].genre)))
        if not ref.startswith("isrc:"):
            chosen = next((tr for _, tr in ordered if tr.duration_ms), ordered[0][1])
            raw_recordings.append((
                {col_key for col_key, _ in ordered},
                {canonical(tr.platform) for _, tr in ordered},
                chosen,
            ))
            continue
        anchor = None
        anchor_cols: set[tuple[str, str]] = set()
        anchor_plats: set[str] = set()
        for col_key, track in ordered:
            if anchor and canonical(anchor.name) == canonical(track.name):
                if not track.duration_ms or track.duration_ms - anchor.duration_ms <= 5000:
                    anchor_cols.add(col_key)
                    anchor_plats.add(canonical(track.platform))
                    continue
            if anchor:
                raw_recordings.append((anchor_cols, anchor_plats, anchor))
                conflicts.add(ref)
            anchor = track
            anchor_cols = {col_key}
            anchor_plats = {canonical(track.platform)}
        if anchor is not None:
            raw_recordings.append((anchor_cols, anchor_plats, anchor))

    # Deduplicación cross-platform / cross-playlist por (artista, título limpio, variantes)
    # para no sumar 2–3 veces la misma canción presente en distintas plataformas.
    raw_recordings.sort(key=lambda item: (
        not bool(item[2].isrc),
        not bool(item[2].genre),
        not bool(item[2].album),
        not bool(item[2].duration_ms),
        canonical(item[2].artist),
        canonical(item[2].name),
        source_ref(item[2]),
    ))
    recordings: list[Track] = []
    by_stat_key: dict[tuple[str, str, tuple[str, ...]], list[tuple[set[tuple[str, str]], set[str], int]]] = {}
    for col_keys, plat_keys, track in raw_recordings:
        skey = _norm_track_stat_key(track)
        merged = False
        if skey is not None:
            for existing_cols, existing_plats, rec_idx in by_stat_key.get(skey, ()):
                existing_track = recordings[rec_idx]
                cross_source = existing_plats.isdisjoint(plat_keys) or existing_cols.isdisjoint(col_keys)
                if cross_source and _durations_compatible(existing_track.duration_ms, track.duration_ms):
                    existing_cols.update(col_keys)
                    existing_plats.update(plat_keys)
                    merged = True
                    break
        if not merged:
            rec_idx = len(recordings)
            recordings.append(track)
            if skey is not None:
                by_stat_key.setdefault(skey, []).append((set(col_keys), set(plat_keys), rec_idx))

    duration = known = unknown_genres = 0
    artist_names: dict[str, str] = {}
    album_names: dict[tuple[str, str], tuple[str, str]] = {}
    genre_names: dict[str, str] = {}
    for track in recordings:
        if track.duration_ms > 0:
            duration += track.duration_ms
            known += 1
        artist_k = _norm_artist_stat(track.artist)
        if artist_k:
            artists[artist_k] += 1
            artist_names[artist_k] = _prefer_display_text(artist_names.get(artist_k), track.artist)
        album_k = _norm_album_stat(track.album)
        if album_k:
            alb_artist_raw = track.album_artist or track.artist
            key = (_norm_artist_stat(alb_artist_raw), album_k)
            albums[key] += 1
            album_names[key] = _prefer_album_display(album_names.get(key), alb_artist_raw, track.album)
        genre_k = _norm_genre_stat(track.genre)
        if genre_k:
            genres[genre_k] += 1
            genre_names[genre_k] = _prefer_display_text(genre_names.get(genre_k), track.genre)
        else:
            unknown_genres += 1
    return Inventory(dict(platforms), materialized, announced, occurrences, len(recordings), unresolved,
                     len(set(physical_files)), duration, known, _with_display(artists, artist_names),
                     _with_display(albums, album_names), _with_display(genres, genre_names),
                     unknown_genres, len(conflicts))


@dataclass(frozen=True)
class ListeningStats:
    attempts: int
    plays: int
    played_ms: int | None
    known_times: int
    days: dict[str, int]
    hours: dict[int, int]
    longest_streak: int
    tracks: dict[str, int]
    artists: dict[str, int]
    albums: dict[tuple[str, str], int]
    genres: dict[str, int]
    time_by_track: dict[str, int]
    partial: int


def _rank(values: Counter) -> dict:
    return dict(sorted(values.items(), key=lambda item: (-item[1], item[0])))


def _streak(days: Counter) -> int:
    longest = current = 0
    last = None
    for day in sorted(days):
        current = current + 1 if last and day - last == timedelta(days=1) else 1
        last = day
        longest = max(current, longest)
    return longest


def _default_local_tz() -> tzinfo:
    return datetime.now().astimezone().tzinfo or timezone.utc


def listening_statistics(events: Iterable[ListenEvent | ExternalListen], *,
                         start: datetime | None = None, end: datetime | None = None,
                         zone: tzinfo | None = None) -> ListeningStats:
    """Una sola fuente/cuenta por llamada. Fechas [inicio, fin). Un scrobble es una declaración."""
    lower = utc_datetime(start) if start else None
    upper = utc_datetime(end) if end else None
    if lower and upper and lower >= upper:
        raise ValueError("Intervalo de escucha inválido")
    series = None
    seen = set()
    attempts = plays = measured = duration = partial = 0
    days, hours, tracks, artists, albums, genres, times = (Counter() for _ in range(7))
    artist_names, album_names, genre_names = {}, {}, {}
    fallback_tz = _default_local_tz() if zone is None else zone
    for event in events:
        local = isinstance(event, ListenEvent)
        if not local and event.anchor == "observed":
            continue
        source = ("local",) if local else (event.source_id, event.account_ref)
        if series is not None and source != series:
            raise ValueError("Consultar cada fuente por separado para evitar duplicar escuchas")
        series = source
        stamp = event.started_at_utc if local else event.happened_at_utc
        instant = utc_datetime(stamp)
        if (lower and instant < lower) or (upper and instant >= upper):
            continue
        key = event.attempt_id if local else event.source_event_id
        if key and key in seen:
            continue
        if key:
            seen.add(key)
        attempts += 1
        if event.played_ms is not None:
            duration += event.played_ms
            times[event.recording_ref] += event.played_ms
            measured += 1
        if local:
            partial += int(event.quality == "partial")
            if not event.counted:
                continue
        elif event.played_ms is not None and event.played_ms < 30_000:
            continue
        plays += 1
        target_zone = zone or (timezone(timedelta(minutes=event.offset_min)) if local else fallback_tz)
        date = instant.astimezone(target_zone)
        days[date.date()] += 1
        if local or event.anchor == "started":
            hours[date.hour] += 1
        tracks[event.recording_ref] += 1
        artist_k = _norm_artist_stat(event.artist)
        if artist_k:
            artists[artist_k] += 1
            artist_names[artist_k] = _prefer_display_text(artist_names.get(artist_k), event.artist)
        album_k = _norm_album_stat(event.album)
        if album_k:
            key = (artist_k, album_k)
            albums[key] += 1
            album_names[key] = _prefer_album_display(album_names.get(key), event.artist, event.album)
        genre_k = _norm_genre_stat(event.genre)
        if genre_k:
            genres[genre_k] += 1
            genre_names[genre_k] = _prefer_display_text(genre_names.get(genre_k), event.genre)
    return ListeningStats(attempts, plays, duration if measured else None, measured,
                          {d.isoformat(): days[d] for d in sorted(days)}, dict(sorted(hours.items())),
                          _streak(days), _rank(tracks), _rank(_with_display(artists, artist_names)),
                          _rank(_with_display(albums, album_names)),
                          _rank(_with_display(genres, genre_names)), _rank(times), partial)
