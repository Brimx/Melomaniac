"""Comparación musical y pesos de escucha, sin E/S."""

from __future__ import annotations

from dataclasses import dataclass
import heapq
from math import isfinite
from statistics import mean
import unicodedata

from engine.normalizer import _normalize_title

_BROAD_GENRES = frozenset({
    "music", "musica", "música", "pop", "rock", "jazz", "country", "classical",
    "alternative", "alternativa", "electronic", "electrónica", "hip hop", "rap",
    "latin", "latina", "latino", "metal", "punk", "folk", "r b", "r&b", "world",
    "soundtrack", "various", "other", "otros", "unknown", "desconocido",
})
_COMPILATIONS = frozenset({"various", "various artists", "varios artistas", "v a"})


def artist_key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def style_keys(value: str) -> frozenset[str]:
    genres = value.replace(";", ",").replace("|", ",").split(",")
    return frozenset(
        key for genre in genres
        if (key := _normalize_title(genre)) and key not in _BROAD_GENRES
    )


@dataclass(frozen=True)
class AcousticFeatures:
    """Descriptores unitarios con firma de extractor, parámetros y revisión."""

    schema: str
    values: tuple[float, ...]

    def similarity(self, other: AcousticFeatures) -> float:
        if not self.schema or self.schema != other.schema or len(self.values) != len(other.values):
            return 0.0
        if not self.values or not all(
            isfinite(value) and 0 <= value <= 1 for value in (*self.values, *other.values)
        ):
            return 0.0
        return 1.0 - mean(abs(left - right) for left, right in zip(self.values, other.values))


@dataclass(frozen=True)
class MusicalContent:
    artist: str
    album: str = ""
    album_artist: str = ""
    styles: frozenset[str] = frozenset()
    acoustics: AcousticFeatures | None = None
    artist_ref: str = ""

    @property
    def album_key(self) -> tuple[str, str] | None:
        credit = self.album_artist or self.artist
        if self.album and credit and credit not in _COMPILATIONS:
            return self.artist_ref if credit == self.artist and self.artist_ref else credit, self.album
        return None


def similarity(candidate: MusicalContent, reference: MusicalContent) -> tuple[float, str, str]:
    """Devuelve el motivo más fuerte de los rasgos comparados."""
    evidence = []
    if candidate.album_key and candidate.album_key == reference.album_key:
        evidence.append((0.98, "album", candidate.album))
    if candidate.artist and (
        candidate.artist_ref == reference.artist_ref and candidate.artist == reference.artist
    ):
        evidence.append((0.92, "artist", candidate.artist))
    styles = candidate.styles & reference.styles
    if styles:
        evidence.append((0.62, "style", sorted(styles)[0]))
    if candidate.acoustics and reference.acoustics:
        match = candidate.acoustics.similarity(reference.acoustics)
        if match >= 0.80:
            evidence.append((0.84 * match, "acoustic", candidate.acoustics.schema))
    return max(evidence, default=(0.0, "", ""))


def listening_weight(age_days: float) -> float:
    """Combina memoria larga y reciente con semividas independientes."""
    return 0.75 * (2 ** (-age_days / 180)) + 0.25 * (2 ** (-age_days / 14))


def shuffle_indices(artists: list[str], scores: list[float], last_artist: str | None) -> list[int]:
    """Conserva cada ocurrencia y elige por afinidad cuando la mezcla lo permite."""
    members: dict[str, list[int]] = {}
    for index in sorted(range(len(artists)), key=lambda index: scores[index]):
        members.setdefault(artists[index], []).append(index)
    by_priority = []
    by_size = []

    def push(artist: str, group: list[int]) -> None:
        front = group[-1]
        heapq.heappush(by_priority, (-scores[front], front, artist))
        heapq.heappush(by_size, (-len(group), front, artist))

    def top(heap: list[tuple], exclude: str | None) -> tuple:
        parked = None
        while heap:
            _, front, artist = heap[0]
            group = members.get(artist)
            if not group or group[-1] != front:
                heapq.heappop(heap)
            elif artist == exclude:
                parked = heapq.heappop(heap)
            else:
                break
        best = heap[0]
        if parked is not None:
            heapq.heappush(heap, parked)
        return best

    for artist, items in members.items():
        push(artist, items)
    order = []
    for remaining in range(len(artists), 0, -1):
        exclude = last_artist if len(members) > 1 else None
        size, _, artist = top(by_size, exclude)
        if -size <= remaining // 2:
            _, _, artist = top(by_priority, exclude)
        group = members[artist]
        order.append(group.pop())
        if group:
            push(artist, group)
        else:
            del members[artist]
        last_artist = artist
    return order
