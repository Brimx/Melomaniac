"""Ingesta manual de archivos de escucha fechados."""

from __future__ import annotations

import csv
import io
import json
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping, TextIO
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo
from zipfile import ZipFile

from core.listening import ExternalListen, opaque_ref
from core.models import Track
from core.music_identity import recording_ref
from services.listening_store import ImportResult, ListeningStore

_MAX_BYTES = 64 * 1024 * 1024
_MAX_RECORD = 128 * 1024
_MAX_MEMBERS = 2000
_MAX_PREVIEW_EVENTS = 200_000
_SPOTIFY_ID = re.compile(r"spotify:track:([A-Za-z0-9]{22})\Z")
_LB_MEMBER = re.compile(r"(?:[^/]+/)*listens/\d{4}/\d{1,2}\.jsonl\Z", re.IGNORECASE)
_SPOTIFY_MEMBER = re.compile(
    r"(?:[^/]+/)*(?:Streaming[_ ]?History[^/]*|endsong[^/]*)\.json\Z", re.IGNORECASE,
)
_TAKEOUT_MEMBER = re.compile(r"(?:[^/]+/)*(?:watch-history|historial-de-reproducciones)\.json\Z", re.IGNORECASE)
_YOUTUBE_ID = re.compile(r"[a-zA-Z0-9_-]{11}\Z")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.IGNORECASE)
PERSONAL_EXPORTS = {
    "spotify_export": ("json", "zip"),
    "apple_export": ("csv",),
    "youtube_export": ("json", "zip"),
}


def account_reference(source_id: str, identifier: str) -> str:
    """Conservar una clave de cuenta opaca, separada de las credenciales."""
    seed = identifier.strip().casefold()
    if not seed:
        raise ValueError("Falta el identificador de la cuenta")
    return sha256(f"{opaque_ref(source_id)}\x00{seed}".encode()).hexdigest()


def personal_export_ref(source_id: str) -> str:
    if source_id not in PERSONAL_EXPORTS:
        raise ValueError("Exportación personal sin soporte")
    return account_reference(source_id, "personal_local_export")


def _text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()[:2048]


def _ms(value: object) -> int | None:
    if type(value) is int and 0 <= value <= 2**63 - 1:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 18:
        return int(value)
    return None


def _seconds(value: object) -> datetime | None:
    stamp = _ms(value)
    if stamp is None:
        return None
    try:
        return datetime.fromtimestamp(stamp, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None


def _date(value: object, zone: ZoneInfo | timezone | None = None) -> datetime | None:
    if not isinstance(value, str) or not re.search(r"[T ]\d{2}:\d{2}", value):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed
    if zone is None:
        return None
    first, second = parsed.replace(tzinfo=zone, fold=0), parsed.replace(tzinfo=zone, fold=1)
    return first if first.utcoffset() == second.utcoffset() else None


def _listen(
    source: str, account: str, date: datetime | None, title: object, artist: object,
    *, album: object = "", genre: object = "", isrc: object = "", release_date: object = "",
    provider: str = "", track_id: str = "", source_event_id: str | None = None,
    anchor: str = "reported", precision: str = "second", played_ms: int | None = None,
    duration_ms: int | None = None,
) -> ExternalListen | None:
    name, author, release = _text(title), _text(artist), _text(album)
    if not date or not name or not author:
        return None
    # El identificador explícito de catálogo conserva el mismo espacio que Biblioteca.
    track = Track(id=track_id, name=name, artist=author, album=release, duration="", img_url="",
                  platform=provider or source, isrc=_text(isrc))
    return ExternalListen(
        source_id=source, account_ref=account, recording_ref=recording_ref(track), happened_at_utc=date,
        anchor=anchor, precision=precision, source_event_id=source_event_id, played_ms=played_ms,
        duration_ms=duration_ms, title=name, artist=author, album=release,
        genre=_text(genre), isrc=_text(isrc), release_date=_text(release_date),
        evidence="reported_time" if played_ms is not None else "declared",
    )


def parse_spotify(row: object, account_ref: str) -> ExternalListen | None:
    if not isinstance(row, dict):
        return None
    if row.get("incognito_mode") is True or row.get("spotify_episode_uri") or row.get("episode_name"):
        return None
    if "ts" in row:
        uri = row.get("spotify_track_uri")
        match = _SPOTIFY_ID.fullmatch(uri) if isinstance(uri, str) else None
        return _listen(
            "spotify_export", account_ref, _date(row["ts"]), row.get("master_metadata_track_name"),
            row.get("master_metadata_album_artist_name"), album=row.get("master_metadata_album_album_name"),
            provider="Spotify", track_id=match[1] if match else "", anchor="ended",
            played_ms=_ms(row.get("ms_played")),
        ) if match else None
    return _listen(
        "spotify_export", account_ref, _date(row.get("endTime"), timezone.utc), row.get("trackName"),
        row.get("artistName"), anchor="ended", precision="minute", played_ms=_ms(row.get("msPlayed")),
    )


def parse_youtube_takeout(row: object, account_ref: str) -> ExternalListen | None:
    if not isinstance(row, dict):
        return None
    products = row.get("products")
    music_activity = (row.get("header") == "YouTube Music" or
                      (isinstance(products, list) and "YouTube Music" in products))
    try:
        url = urlsplit(_text(row.get("titleUrl")))
    except ValueError:
        return None
    if (url.scheme != "https" or url.path != "/watch" or
            not (url.netloc == "music.youtube.com" or
                 (url.netloc == "www.youtube.com" and music_activity))):
        return None
    video_id = parse_qs(url.query).get("v", [""])[0]
    subtitles = row.get("subtitles")
    if not _YOUTUBE_ID.fullmatch(video_id) or not isinstance(subtitles, list) or len(subtitles) != 1:
        return None
    subtitle = subtitles[0]
    if not isinstance(subtitle, dict):
        return None
    title = _text(row.get("title"))
    prefix = next((p for p in ("Watched ", "Has visto ") if title.startswith(p)), None)
    if not prefix or title[len(prefix):].startswith(("http://", "https://")):
        return None
    return _listen("youtube_export", account_ref, _date(row.get("time")), title[len(prefix):],
                   _text(subtitle.get("name")).removesuffix(" - Topic"), provider="YouTube Music", track_id=video_id)


def parse_listenbrainz(row: object, account_ref: str) -> ExternalListen | None:
    if not isinstance(row, dict) or not isinstance(meta := row.get("track_metadata"), dict):
        return None
    info = meta.get("additional_info")
    info = info if isinstance(info, dict) else {}
    track_id = info.get("recording_mbid")
    track_id = track_id.lower() if isinstance(track_id, str) and _UUID.fullmatch(track_id) else ""
    played = _ms(info.get("duration_played_ms"))
    if played is None:
        seconds = _ms(info.get("duration_played"))
        if seconds is not None and seconds < 2**53:
            played = seconds * 1000
    duration = _ms(info.get("duration_ms"))
    if duration is None:
        seconds = _ms(info.get("duration"))
        if seconds is not None and seconds < 2**53:
            duration = seconds * 1000
    return _listen(
        "listenbrainz", account_ref, _seconds(row.get("listened_at")), meta.get("track_name"),
        meta.get("artist_name"), album=meta.get("release_name"), track_id=track_id, provider="MusicBrainz",
        anchor="started", played_ms=played, duration_ms=duration,
    )


def parse_statsfm(stream: Mapping, track: Mapping | None, account_ref: str) -> ExternalListen | None:
    """Une una escucha de stats.fm ya validada con los metadatos de su pista."""
    if track is None:
        return None
    spotify, apple = track["spotify"], track["apple"]
    provider, track_id = (("Spotify", spotify) if spotify else ("Apple Music", apple) if apple
                          else ("statsfm", stream["track_id"]))
    albums = track["albums"]
    return _listen(
        "statsfm", account_ref, stream["ended"], track["name"] or stream["name"], track["artists"],
        album=albums.get(stream["album_id"]) or next(iter(albums.values()), ""),
        provider=provider, track_id=str(track_id), source_event_id=stream["id"],
        anchor="ended", precision="minute", played_ms=stream["played_ms"], duration_ms=track["duration_ms"],
    )


def parse_lastfm(row: object, account_ref: str) -> ExternalListen | None:
    if not isinstance(row, dict) or not isinstance(date := row.get("date"), dict):
        return None
    artist, album = row.get("artist"), row.get("album")
    name = artist.get("#text", artist.get("name")) if isinstance(artist, dict) else artist
    release = album.get("#text") if isinstance(album, dict) else album
    mbid = row.get("mbid")
    track_id = mbid.lower() if isinstance(mbid, str) and _UUID.fullmatch(mbid) else ""
    return _listen(
        "lastfm", account_ref, _seconds(date.get("uts")), row.get("name"), name,
        album=release, track_id=track_id, provider="MusicBrainz", anchor="started",
    )


@dataclass(frozen=True)
class FileImportResult:
    stored: ImportResult
    rejected: int


@dataclass(frozen=True)
class ListeningFilePreview:
    source_id: str
    first: datetime | None
    last: datetime | None
    rejected: int
    events: tuple[ExternalListen, ...] = field(repr=False)


def preview_personal_export(path: Path, source_id: str) -> ListeningFilePreview:
    events = []
    rejected = 0
    for event in _read_listening_file(path, source_id, personal_export_ref(source_id)):
        if event is None:
            rejected += 1
        else:
            if len(events) >= _MAX_PREVIEW_EVENTS:
                raise ValueError("Demasiadas escuchas para previsualizar en un solo archivo")
            events.append(event)
    first = min((event.happened_at_utc for event in events), default=None)
    last = max((event.happened_at_utc for event in events), default=None)
    return ListeningFilePreview(source_id, first, last, rejected, tuple(events))


def save_personal_export(store: ListeningStore, preview: ListeningFilePreview) -> ImportResult:
    if not preview.events:
        raise ValueError("La exportación no contiene escuchas compatibles")
    return store.import_events(preview.source_id, personal_export_ref(preview.source_id), preview.events,
                               manual_stats=preview.source_id != "spotify_export")


def _array_rows(stream: TextIO) -> Iterable[object]:
    """Lector acotado de arrays JSON sin materializar el archivo expandido."""
    decoder = json.JSONDecoder()
    buffer, eof = "", False

    def refill() -> None:
        nonlocal buffer, eof
        block = stream.read(8192)
        eof = not block
        buffer += block

    def trim() -> None:
        nonlocal buffer
        while True:
            buffer = buffer.lstrip()
            if buffer or eof:
                return
            refill()

    trim()
    if not buffer.startswith("["):
        raise ValueError("Se esperaba un array de escuchas")
    buffer = buffer[1:]
    trim()
    if not buffer.startswith("]"):
        while True:
            while True:
                try:
                    row, end = decoder.raw_decode(buffer)
                except json.JSONDecodeError:
                    if eof or len(buffer) >= _MAX_RECORD:
                        raise ValueError("Registro JSON incompleto o demasiado grande") from None
                    refill()
                else:
                    if end >= _MAX_RECORD:
                        raise ValueError("Registro JSON demasiado grande")
                    if end == len(buffer) and not eof:
                        refill()
                        continue
                    break
            yield row
            buffer = buffer[end:]
            trim()
            if not buffer.startswith(","):
                break
            buffer = buffer[1:]
            trim()
    if not buffer.startswith("]"):
        raise ValueError("Array incompleto")
    buffer = buffer[1:]
    trim()
    if buffer:
        raise ValueError("Contenido inesperado después del array")


def _json_lines(stream: TextIO) -> Iterable[object]:
    while line := stream.readline(_MAX_RECORD + 1):
        if len(line) > _MAX_RECORD:
            raise ValueError("Registro JSONL demasiado grande")
        if line.strip():
            yield json.loads(line)


def _read_listening_file(
    path: Path, source_id: str, account_ref: str, *,
    csv_columns: Mapping[str, str] | None = None, csv_zone: ZoneInfo | timezone | None = None,
    csv_anchor: str = "reported", delimiter: str = ",",
) -> Iterable[ExternalListen | None]:
    """CSV admite columnas timestamp, title, artist y metadatos explícitos opcionales."""
    path = Path(path)
    if path.stat().st_size > _MAX_BYTES:
        raise ValueError("Exportación demasiado grande")
    if source_id not in (*PERSONAL_EXPORTS, "listenbrainz", "csv", "lastfm"):
        raise ValueError("Formato de exportación sin soporte")
    required = ("timestamp", "title", "artist")
    columns = csv_columns or {key: key for key in (*required, "album", "genre", "isrc",
                                                   "release_date", "played_ms", "duration_ms")}

    def csv_row(data: dict) -> ExternalListen | None:
        values = {key: data.get(column) for key, column in columns.items()}
        return _listen(
            source_id, account_ref, _date(values.get("timestamp"), csv_zone), values.get("title"),
            values.get("artist"), album=values.get("album"), genre=values.get("genre"),
            isrc=values.get("isrc"), release_date=values.get("release_date"), anchor=csv_anchor,
            played_ms=_ms(values.get("played_ms")), duration_ms=_ms(values.get("duration_ms")),
            precision="second" if re.search(r"[T ]\d\d:\d\d:\d\d",
                                           str(values.get("timestamp"))) else "minute",
        )

    def read(stream: TextIO, suffix: str) -> Iterable[ExternalListen | None]:
        if source_id == "spotify_export" and suffix == ".json":
            rows = _array_rows(stream)
            parse = lambda data: parse_spotify(data, account_ref)
        elif source_id == "listenbrainz" and suffix in (".json", ".jsonl"):
            rows = _array_rows(stream) if suffix == ".json" else _json_lines(stream)
            parse = lambda data: parse_listenbrainz(data, account_ref)
        elif source_id == "youtube_export" and suffix == ".json":
            rows = _array_rows(stream)
            parse = lambda data: parse_youtube_takeout(data, account_ref)
        elif suffix == ".csv" and source_id in ("csv", "apple_export", "lastfm"):
            rows = csv.DictReader(stream, delimiter=delimiter, strict=True)
            if not set(columns.get(key) for key in required).issubset(rows.fieldnames or []):
                raise ValueError("El CSV no contiene una fecha, título y artista por escucha")
            parse = csv_row
        else:
            raise ValueError("La extensión no corresponde a la fuente de escucha")
        for item in rows:
            yield parse(item)

    if path.suffix.lower() != ".zip":
        with path.open(encoding="utf-8-sig", newline="") as stream:
            yield from read(stream, path.suffix.lower())
        return
    with ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > _MAX_MEMBERS or sum(info.file_size for info in members) > _MAX_BYTES:
            raise ValueError("Exportación ZIP demasiado grande")
        pattern = {"spotify_export": _SPOTIFY_MEMBER, "listenbrainz": _LB_MEMBER,
                   "youtube_export": _TAKEOUT_MEMBER}.get(source_id)
        accepted = []
        for info in members:
            name = info.filename
            if ("\\" in name or ":" in name or name.startswith("/") or ".." in PurePosixPath(name).parts
                    or stat.S_ISLNK(info.external_attr >> 16)):
                raise ValueError("Ruta no admitida en exportación ZIP")
            if pattern and pattern.fullmatch(name):
                accepted.append(info)
        if not accepted or len({info.filename for info in accepted}) != len(accepted):
            raise ValueError("El ZIP no contiene archivos de escucha válidos y únicos")
        for info in sorted(accepted, key=lambda member: member.filename):
            with archive.open(info) as stream, io.TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
                yield from read(text, PurePosixPath(info.filename).suffix.lower())


def import_listening_file(
    store: ListeningStore, path: Path, source_id: str, account_ref: str, *,
    expected_generation: int | None = None,
    csv_columns: Mapping[str, str] | None = None, csv_zone: ZoneInfo | timezone | None = None,
    csv_anchor: str = "reported", delimiter: str = ",", allow_deleted_range: bool = False,
) -> FileImportResult:
    rejected = 0

    def events() -> Iterable[ExternalListen]:
        nonlocal rejected
        for event in _read_listening_file(path, source_id, account_ref, csv_columns=csv_columns, csv_zone=csv_zone,
                                          csv_anchor=csv_anchor, delimiter=delimiter):
            if event is None:
                rejected += 1
            else:
                yield event

    result = store.import_events(
        source_id, account_ref, events(), expected_generation=expected_generation,
        allow_deleted_range=allow_deleted_range,
    )
    return FileImportResult(result, rejected)
