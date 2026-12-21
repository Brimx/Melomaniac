"""Identidad y proyección de favoritos manuales e importados."""
from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from core.config import LOCAL_LIBRARY_LABEL
from core.models import Track
from core.music_identity import canonical, recording_ref, source_ref
from engine.match import duration_to_seconds
from engine.normalizer import normalize_isrc

_DURATION_TOLERANCE_MS = 3000


@dataclass(frozen=True)
class FavoriteImportSummary:
    added: int = 0
    already_present: int = 0
    skipped: int = 0
    conflicts: int = 0
    removed: int = 0


def favorite_duration_ms(track: Track) -> int:
    return max(0, track.duration_ms or (duration_to_seconds(track.duration) or 0) * 1000)


def entry_to_track(entry: dict[str, Any]) -> Track:
    try:
        duration_ms = max(0, int(entry.get("duration_ms") or 0))
    except (TypeError, ValueError, OverflowError):
        duration_ms = 0
    return Track(
        id=str(entry.get("id") or ""),
        name=str(entry.get("name") or entry.get("title") or ""),
        artist=str(entry.get("artist") or ""),
        album=str(entry.get("album") or ""),
        duration=str(entry.get("duration") or ""),
        img_url=str(entry.get("img_url") or ""),
        platform=str(entry.get("platform") or ""),
        duration_ms=duration_ms,
        is_explicit=bool(entry.get("is_explicit")),
        isrc=normalize_isrc(entry.get("isrc")),
        source_path=str(entry.get("source_path") or entry.get("path") or ""),
        source_url=str(entry.get("source_url") or ""),
        genre=str(entry.get("genre") or ""),
        album_artist=str(entry.get("album_artist") or ""),
        release_date=str(entry.get("release_date") or ""),
    )


def exact_ref(track: Track, scope: tuple[str, str] = ("", "")) -> tuple[str, ...]:
    if track.source_path and "://" not in track.source_path:
        return "file", os.path.normcase(os.path.abspath(track.source_path))
    platform = canonical(track.platform)
    if track.id and "://" not in track.id and platform and platform != canonical(LOCAL_LIBRARY_LABEL):
        return "track", platform, track.id
    return (
        "metadata", *scope, platform, canonical(track.name), canonical(track.artist),
        canonical(track.album), str(track.duration_ms), str(track.is_explicit),
    )


def import_entry(
    track: Track, scope: tuple[str, str],
) -> tuple[dict[str, Any], Track, tuple[str, ...]] | None:
    if not canonical(track.name):
        return None
    duration_ms = favorite_duration_ms(track)
    entry = {
        "id": track.id.strip(),
        "name": track.name.strip(),
        "artist": track.artist.strip(),
        "album": track.album.strip(),
        "img_url": track.img_url,
        "platform": track.platform.strip(),
        "duration_ms": duration_ms,
        "is_explicit": track.is_explicit,
        "isrc": normalize_isrc(track.isrc),
        "source_path": track.source_path if "://" not in track.source_path else "",
        "source_url": track.source_url,
        "genre": track.genre,
        "album_artist": track.album_artist,
        "release_date": track.release_date,
    }
    clean = entry_to_track(entry)
    ref = exact_ref(clean, scope)
    if ref[0] == "metadata":
        if not clean.artist:
            return None
        # Los parsers locales asignan un identificador nuevo en cada lectura.
        clean.id = entry["id"] = ""
    entry["key"] = storage_key(clean, scope)
    return entry, clean, ref


def storage_key(track: Track, scope: tuple[str, str]) -> str:
    return source_ref(track, account_ref=f"{scope[0]}/{scope[1]}/{int(track.is_explicit)}")


@dataclass(eq=False)
class _Recording:
    entry: dict[str, Any]
    min_duration: int = 0
    max_duration: int = 0
    provenance: list[dict[str, str]] = field(default_factory=list)
    manual_entries: list[dict[str, Any]] = field(default_factory=list)

    def accepts(self, duration: int) -> bool:
        return not self.min_duration or not duration or (
            self.max_duration - _DURATION_TOLERANCE_MS <= duration
            <= self.min_duration + _DURATION_TOLERANCE_MS
        )

    def include_duration(self, duration: int) -> None:
        if duration:
            self.min_duration = min(self.min_duration or duration, duration)
            self.max_duration = max(self.max_duration, duration)


class FavoriteIndex:
    """Vincula referencias exactas o ISRC con metadatos compatibles."""

    def __init__(self) -> None:
        self.recordings: list[_Recording] = []
        self._exact: dict[tuple[str, ...], _Recording] = {}
        self._by_recording: dict[tuple[str, str], list[_Recording]] = defaultdict(list)
        self._seen_codes: set[str] = set()

    @staticmethod
    def _strong_ref(track: Track) -> tuple[str, str] | None:
        if not track.isrc or not track.artist or not track.name:
            return None
        key = recording_ref(track)
        # El título también conserva diferencias de versión en cualquier idioma.
        return (key, canonical(track.name)) if key.startswith("isrc:") else None

    def _find(self, track: Track, exact: tuple[str, ...], strong: tuple[str, str] | None) -> _Recording | None:
        if exact in self._exact:
            return self._exact[exact]
        if strong:
            matches = [
                recording for recording in self._by_recording.get(strong, ())
                if recording.accepts(track.duration_ms)
            ]
            if len(matches) == 1:
                return matches[0]
        return None

    def library_recordings(self) -> list[_Recording]:
        """Agrupa solo para mostrar. Cada origen sigue siendo revocable por separado."""
        groups = defaultdict(list)
        for row in self.recordings:
            fields = tuple(canonical(row.entry.get(field) or "") for field in ("name", "artist", "album"))
            if all(fields):
                groups[(*fields, bool(row.entry.get("is_explicit")))].append(row)
        combined = {}
        hidden = set()
        for rows in groups.values():
            if len(rows) < 2 or any(not r.min_duration for r in rows):
                continue
            if max(r.max_duration for r in rows) - min(r.min_duration for r in rows) > 2000:
                continue
            codes = {r.entry["isrc"] for r in rows if r.entry.get("isrc")}
            if len(codes) > 1:
                continue
            # Una segunda edición del mismo proveedor hace ambigua toda la agrupación.
            platforms = [
                {canonical(ref.get("platform") or "") for ref in (r.provenance + r.manual_entries)}
                for r in rows
            ]
            sources = set.union(*platforms)
            if not sources <= {"spotify", "apple music", "youtube music"} or len(sources) != sum(map(len, platforms)):
                continue
            combined[rows[0]] = _Recording(
                entry=rows[0].entry,
                provenance=[ref for row in rows for ref in row.provenance],
                manual_entries=[entry for row in rows for entry in row.manual_entries],
            )
            hidden.update(rows[1:])
        return [combined.get(row, row) for row in self.recordings if row not in hidden]

    def find(self, track: Track, scope: tuple[str, str] = ("", "")) -> _Recording | None:
        return self._find(track, exact_ref(track, scope), self._strong_ref(track))

    def add(
        self, entry: dict[str, Any], track: Track, scope: tuple[str, str] = ("", ""),
    ) -> tuple[bool, bool]:
        exact = exact_ref(track, scope)
        strong = self._strong_ref(track)
        recording = self._find(track, exact, strong)
        added = recording is None
        conflict = added and bool(track.isrc and track.isrc in self._seen_codes)
        if recording is None:
            recording = _Recording(entry)
            self.recordings.append(recording)
        self._exact[exact] = recording
        if strong:
            if recording not in self._by_recording[strong]:
                self._by_recording[strong].append(recording)
            self._seen_codes.add(track.isrc)
        recording.include_duration(track.duration_ms)
        if scope[0]:
            recording.provenance.append({
                "source": scope[0], "account_ref": scope[1],
                "platform": track.platform, "id": track.id,
            })
        else:
            recording.manual_entries.append(entry)
        return added, conflict
