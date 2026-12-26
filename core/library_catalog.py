"""Proyección de catálogo de biblioteca agrupada por Artistas, Álbumes, Géneros y Años.

Reutiliza la misma normalización de ``core.statistics`` y las colecciones de
``core.insights.library_collections`` para que las vistas de biblioteca sean
100% coherentes con Estadísticas y Flow.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Iterable

from core.i18n import t
from core.models import Track
from core.music_identity import recording_ref
from core.statistics import (
    _ARTIST_SPLIT_RE,
    _GENRE_SPLIT_RE,
    _norm_album_stat,
    _norm_artist_stat,
    _norm_genre_stat,
    _norm_stat_text,
    _norm_track_stat_key,
    _prefer_album_display,
    _prefer_display_text,
    _strip_accents,
)

_YEAR_YYYYMMDD_RE = re.compile(r"(?<!\d)([12]\d{3})(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)")
_YEAR_4D_RE = re.compile(r"(?<!\d)([12]\d{3})(?!\d)")
_COMMA_RE = re.compile(r"\s*,\s*")
_CONJUNCTION_RE = re.compile(r"\s+(?:&|and|y)\s+", re.I)
_UNKNOWN_ARTIST_KEY = "__unknown_artist__"

CATALOG_KINDS: tuple[str, ...] = ("artists", "albums", "genres", "years")


@dataclass(frozen=True)
class CatalogGroup:
    """Grupo navegable de biblioteca (un artista, álbum, género o año)."""

    kind: str
    key: str
    label: str
    subtitle: str
    tracks: tuple[Track, ...]
    cover_urls: tuple[str, ...] = ()
    year: str = ""

    @property
    def track_count(self) -> int:
        return len(self.tracks)


@dataclass(frozen=True)
class LibraryCatalog:
    """Catálogo completo proyectado desde la biblioteca del usuario."""

    artists: tuple[CatalogGroup, ...]
    albums: tuple[CatalogGroup, ...]
    genres: tuple[CatalogGroup, ...]
    years: tuple[CatalogGroup, ...]
    total_tracks: int

    def for_kind(self, kind: str) -> tuple[CatalogGroup, ...]:
        return getattr(self, kind, ())


def _sort_key_alpha(text: str) -> str:
    base = _strip_accents(unicodedata.normalize("NFKC", text or "")).casefold().strip()
    return base


def _track_richness(track: Track) -> tuple[int, int, int, int, int]:
    """Puntúa qué copia de una misma grabación conservar al deduplicar."""
    has_local = 1 if (track.source_path and "://" not in track.source_path) else 0
    has_cover = 1 if track.img_url else 0
    has_genre = 1 if (track.genre or "").strip() else 0
    has_year = 1 if _extract_year(track.release_date) else 0
    has_album = 1 if (track.album or "").strip() else 0
    return (has_local, has_cover, has_genre, has_year, has_album)


def _extract_year(raw: str | None) -> str:
    if not raw:
        return ""
    text = str(raw)
    m = _YEAR_YYYYMMDD_RE.search(text)
    if m:
        return m.group(1)
    m = _YEAR_4D_RE.search(text)
    return m.group(1) if m else ""


def _split_display_artists(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in _ARTIST_SPLIT_RE.split(text) if p and p.strip()]
    return parts or [text]


def _split_known_artists(name: str, known: set[str]) -> list[str]:
    """Separa «A, B» o «A & B» solo si la colección confirma que son artistas distintos.

    Con comas basta con que uno aparezca solo en otra pista; con «&» o «and» deben
    aparecer todos. Así «Bad Bunny, Drake» se separa y «Earth, Wind & Fire» no.
    """
    def is_known(part: str) -> bool:
        return all(_norm_stat_text(p) in known for p in _CONJUNCTION_RE.split(part))

    for pattern, required in ((_COMMA_RE, any), (_CONJUNCTION_RE, all)):
        parts = [p.strip() for p in pattern.split(name) if p.strip()]
        if len(parts) > 1 and required(is_known(p) for p in parts):
            return [piece for part in parts for piece in _split_known_artists(part, known)]
    return [name]


def _split_display_genres(raw: str) -> list[str]:
    text = (raw or "").strip()
    if not text:
        return []
    parts = [p.strip() for p in _GENRE_SPLIT_RE.split(text) if p and p.strip()]
    return parts or [text]


def _collect_covers(tracks: Iterable[Track], *, limit: int = 4) -> tuple[str, ...]:
    seen: set[str] = set()
    out: list[str] = []
    for tr in tracks:
        url = (tr.img_url or "").strip()
        if not url or url in seen:
            continue
        seen.add(url)
        out.append(url)
        if len(out) >= limit:
            break
    return tuple(out)


def deduplicate_tracks(tracks: Iterable[Track]) -> list[Track]:
    """Deduplica pistas usando la misma clave canónica que ``core.statistics``."""
    best_by_key: dict[object, Track] = {}
    order: list[object] = []
    for tr in tracks:
        if not tr or not (tr.name or "").strip():
            continue
        stat_key = _norm_track_stat_key(tr)
        key: object = ("stat", stat_key) if stat_key is not None else ("ref", recording_ref(tr))
        prev = best_by_key.get(key)
        if prev is None:
            best_by_key[key] = tr
            order.append(key)
        elif _track_richness(tr) > _track_richness(prev):
            best_by_key[key] = tr
    return [best_by_key[k] for k in order]


def build_library_catalog(tracks: Iterable[Track]) -> LibraryCatalog:
    """Agrupa las pistas deduplicadas en Artistas, Álbumes, Géneros y Años."""
    unique = deduplicate_tracks(tracks)

    artist_tracks: dict[str, list[Track]] = {}
    artist_display: dict[str, str] = {}

    album_tracks: dict[tuple[str, str], list[Track]] = {}
    album_display: dict[tuple[str, str], tuple[str, str]] = {}
    album_years: dict[tuple[str, str], str] = {}

    genre_tracks: dict[str, list[Track]] = {}
    genre_display: dict[str, str] = {}

    year_tracks: dict[str, list[Track]] = {}

    known_artists = {
        _norm_stat_text(piece)
        for tr in unique
        for piece in _split_display_artists((tr.album_artist or tr.artist or "").strip())
        if not _COMMA_RE.search(piece) and not _CONJUNCTION_RE.search(piece)
    }

    for tr in unique:
        # 1. Artistas (separa colaboraciones igual que statistics)
        raw_artist = (tr.album_artist or tr.artist or "").strip()
        seen_artist_keys: set[str] = set()
        for piece in (
            name
            for part in _split_display_artists(raw_artist)
            for name in _split_known_artists(part, known_artists)
        ):
            a_key = _norm_stat_text(piece)
            if not a_key or a_key in seen_artist_keys:
                continue
            seen_artist_keys.add(a_key)
            artist_tracks.setdefault(a_key, []).append(tr)
            artist_display[a_key] = _prefer_display_text(artist_display.get(a_key), piece)
        if not seen_artist_keys:
            artist_tracks.setdefault(_UNKNOWN_ARTIST_KEY, []).append(tr)
            if _UNKNOWN_ARTIST_KEY not in artist_display:
                lbl = t("library.catalog.unknown_artist")
                artist_display[_UNKNOWN_ARTIST_KEY] = (
                    "Artista desconocido" if lbl == "library.catalog.unknown_artist" else lbl
                )

        # 2. Álbumes (normaliza ediciones Deluxe/Remaster igual que statistics)
        raw_album = (tr.album or "").strip()
        if raw_album:
            al_artist_raw = (tr.album_artist or tr.artist or "").strip()
            al_key = (_norm_artist_stat(al_artist_raw) if al_artist_raw else "", _norm_album_stat(raw_album))
            if al_key[1]:
                album_tracks.setdefault(al_key, []).append(tr)
                album_display[al_key] = _prefer_album_display(album_display.get(al_key), al_artist_raw, raw_album)
                yr = _extract_year(tr.release_date)
                if yr and not album_years.get(al_key):
                    album_years[al_key] = yr

        # 3. Géneros (separa multi-género igual que statistics)
        raw_genre = (tr.genre or "").strip()
        if raw_genre:
            seen_genre_keys: set[str] = set()
            for g_piece in _split_display_genres(raw_genre):
                g_key = _norm_genre_stat(g_piece)
                if not g_key or g_key in seen_genre_keys:
                    continue
                seen_genre_keys.add(g_key)
                genre_tracks.setdefault(g_key, []).append(tr)
                genre_display[g_key] = _prefer_display_text(genre_display.get(g_key), g_piece)

        # 4. Años
        year = _extract_year(tr.release_date)
        if year:
            year_tracks.setdefault(year, []).append(tr)

    artists = tuple(
        CatalogGroup(
            kind="artists",
            key=k,
            label=artist_display[k],
            subtitle="",
            tracks=tuple(trs),
            cover_urls=_collect_covers(trs, limit=1),
        )
        for k, trs in artist_tracks.items()
    )

    albums = tuple(
        CatalogGroup(
            kind="albums",
            key=f"{k[0]}::{k[1]}",
            label=album_display[k][1],
            subtitle=album_display[k][0],
            tracks=tuple(trs),
            cover_urls=_collect_covers(trs, limit=1),
            year=album_years.get(k, ""),
        )
        for k, trs in album_tracks.items()
    )

    genres = tuple(
        CatalogGroup(
            kind="genres",
            key=k,
            label=genre_display[k],
            subtitle="",
            tracks=tuple(trs),
            cover_urls=_collect_covers(trs, limit=4),
        )
        for k, trs in genre_tracks.items()
    )

    years = tuple(
        CatalogGroup(
            kind="years",
            key=yr,
            label=yr,
            subtitle="",
            tracks=tuple(trs),
            cover_urls=_collect_covers(trs, limit=4),
            year=yr,
        )
        for yr, trs in year_tracks.items()
    )

    return LibraryCatalog(
        artists=sort_catalog_groups(artists, mode="alpha_asc"),
        albums=sort_catalog_groups(albums, mode="alpha_asc"),
        genres=sort_catalog_groups(genres, mode="alpha_asc"),
        years=sort_catalog_groups(years, mode="year_desc"),
        total_tracks=len(unique),
    )


def sort_catalog_groups(
    groups: Iterable[CatalogGroup],
    *,
    mode: str = "alpha_asc",
) -> tuple[CatalogGroup, ...]:
    """Ordena grupos por orden alfabético (A-Z / Z-A), cantidad o año."""
    items = list(groups)
    if mode == "alpha_desc":
        items.sort(key=lambda g: _sort_key_alpha(g.label), reverse=True)
    elif mode == "count_desc":
        items.sort(key=lambda g: (-g.track_count, _sort_key_alpha(g.label)))
    elif mode == "year_desc":
        items.sort(key=lambda g: (g.year or g.label, _sort_key_alpha(g.label)), reverse=True)
    elif mode == "year_asc":
        items.sort(key=lambda g: (g.year or g.label, _sort_key_alpha(g.label)))
    else:  # alpha_asc (default)
        items.sort(key=lambda g: _sort_key_alpha(g.label))
    return tuple(items)


def filter_catalog_groups(
    groups: Iterable[CatalogGroup],
    query: str = "",
    *,
    sort_mode: str = "alpha_asc",
) -> list[CatalogGroup]:
    """Filtra por texto (label o subtitle, insensible a tildes) y ordena."""
    q = _sort_key_alpha(query)
    if q:
        matched = [
            g for g in groups
            if q in _sort_key_alpha(g.label) or (g.subtitle and q in _sort_key_alpha(g.subtitle))
        ]
    else:
        matched = list(groups)
    return list(sort_catalog_groups(matched, mode=sort_mode))


def catalog_letter_bucket(label: str) -> str:
    """Devuelve la letra inicial A-Z sin tilde, o ``'#'`` para números/símbolos."""
    base = _strip_accents(unicodedata.normalize("NFKC", label or "")).strip()
    if not base:
        return "#"
    ch = base[0].upper()[:1]
    return ch if len(ch) == 1 and "A" <= ch <= "Z" else "#"


def group_catalog_by_letter(
    groups: Iterable[CatalogGroup],
) -> list[tuple[str, list[CatalogGroup]]]:
    """Agrupa una lista ya ordenada en secciones ``(letra, grupos)`` preservando orden."""
    sections: list[tuple[str, list[CatalogGroup]]] = []
    by_letter: dict[str, list[CatalogGroup]] = {}
    for g in groups:
        letter = catalog_letter_bucket(g.label)
        bucket = by_letter.get(letter)
        if bucket is None:
            bucket = []
            by_letter[letter] = bucket
            sections.append((letter, bucket))
        bucket.append(g)
    return sections


def load_library_catalog(*, snapshots=None, verified_details=None) -> LibraryCatalog:
    """Construye el catálogo desde el mismo índice que usan Estadísticas y Flow."""
    from core.insights import library_collections

    collected: list[Track] = []
    library_collections(
        snapshots=snapshots,
        verified_details=verified_details,
        for_flow=False,
        library_tracks=collected,
    )
    return build_library_catalog(collected)
