"""Proyecciones independientes de inventario y escucha. Sin cachés ni acceso a disco."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone, tzinfo
from typing import Iterable

from core.listening import ExternalListen, ListenEvent, utc_datetime
from core.models import Track
from core.music_identity import canonical, recording_ref, source_ref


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
    groups: dict[str, list[Track]] = {}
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
            groups.setdefault(ref, []).append(track)

    recordings = []
    for ref, tracks in groups.items():
        if len(tracks) == 1:
            recordings.append(tracks[0])
            continue
        # Usar anclas ordenadas evita que el orden de las playlists decida
        # cuántas ediciones de un mismo ISRC existen.
        ordered = sorted(tracks, key=lambda t: (
            canonical(t.name), not t.duration_ms, t.duration_ms, source_ref(t),
            canonical(t.album), canonical(t.genre)))
        if not ref.startswith("isrc:"):
            recordings.append(next((t for t in ordered if t.duration_ms), ordered[0]))
            continue
        anchor = None
        for track in ordered:
            if anchor and canonical(anchor.name) == canonical(track.name):
                if not track.duration_ms or track.duration_ms - anchor.duration_ms <= 5000:
                    continue
            if anchor:
                conflicts.add(ref)
            anchor = track
            recordings.append(track)
    duration = known = unknown_genres = 0
    artist_names, album_names, genre_names = {}, {}, {}
    for track in recordings:
        if track.duration_ms > 0:
            duration += track.duration_ms
            known += 1
        if canonical(track.artist):
            key = canonical(track.artist)
            artists[key] += 1
            artist_names.setdefault(key, track.artist.strip())
        if canonical(track.album):
            key = (canonical(track.album_artist or track.artist), canonical(track.album))
            albums[key] += 1
            album_names.setdefault(key, ((track.album_artist or track.artist).strip(), track.album.strip()))
        if canonical(track.genre):
            key = canonical(track.genre)
            genres[key] += 1
            genre_names.setdefault(key, track.genre.strip())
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
        target_zone = zone or (timezone(timedelta(minutes=event.offset_min)) if local else timezone.utc)
        date = instant.astimezone(target_zone)
        days[date.date()] += 1
        if local or event.anchor == "started":
            hours[date.hour] += 1
        tracks[event.recording_ref] += 1
        if canonical(event.artist):
            key = canonical(event.artist)
            artists[key] += 1
            artist_names.setdefault(key, event.artist.strip())
        if canonical(event.album):
            key = (canonical(event.artist), canonical(event.album))
            albums[key] += 1
            album_names.setdefault(key, (event.artist.strip(), event.album.strip()))
        if canonical(event.genre):
            key = canonical(event.genre)
            genres[key] += 1
            genre_names.setdefault(key, event.genre.strip())
    return ListeningStats(attempts, plays, duration if measured else None, measured,
                          {d.isoformat(): days[d] for d in sorted(days)}, dict(sorted(hours.items())),
                          _streak(days), _rank(tracks), _rank(_with_display(artists, artist_names)),
                          _rank(_with_display(albums, album_names)),
                          _rank(_with_display(genres, genre_names)), _rank(times), partial)
