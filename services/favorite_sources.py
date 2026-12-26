"""Lectura de favoritos explícitos sin modificar cuentas en las plataformas."""

from __future__ import annotations

import asyncio
import csv
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

from core.models import Track
from engine.normalizer import normalize_isrc
from services.authentication import SessionRejectedError
from services.listening_import import account_reference
from services.platforms._common import GLOBAL_API_SEMAPHORE
from services.platforms.apple import AppleAuthError
from services.sync_identity import AccountVerifier, account_id_for

SPOTIFY_EXPORT = "spotify-export"
APPLE_CSV = "apple-csv"
SPOTIFY = "spotify"
APPLE_MUSIC = "apple-music"
YOUTUBE_MUSIC = "youtube-music"
ALL_CONNECTED = "all-connected"
DIRECT_SOURCES = frozenset({SPOTIFY, APPLE_MUSIC, YOUTUBE_MUSIC})
_DIRECT_ORDER = (SPOTIFY, YOUTUBE_MUSIC, APPLE_MUSIC)
_YOUTUBE_PLATFORM = "YouTube Music"
_MAX_BYTES = 32 * 1024 * 1024
_SPOTIFY_URI = re.compile(r"spotify:track:([A-Za-z0-9]{22})")
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_FAVORITE_MARKS = {"1", "true", "yes", "sí", "si", "favorite", "favorito", "loved"}


@dataclass(frozen=True)
class FavoriteSourceBatch:
    source: str
    account_ref: str
    tracks: tuple[Track, ...]
    skipped: int
    session_marker: object | None = None


@dataclass(frozen=True)
class ConnectedFavoritesBatch:
    batches: tuple[FavoriteSourceBatch, ...]
    errors: tuple[tuple[str, str], ...] = ()


class FavoritePlaylistUnavailable(ValueError):
    """La sesión de Apple Music no muestra una lista automática inequívoca."""


def _text(value: object) -> str:
    return value.strip()[:2048] if isinstance(value, str) else ""


def _spotify_track(row: object) -> Track | None:
    if not isinstance(row, dict):
        return None
    match = _SPOTIFY_URI.fullmatch(_text(row.get("uri")))
    title, artist = _text(row.get("track")), _text(row.get("artist"))
    if not match or not title or not artist:
        return None
    return Track(match[1], title, artist, _text(row.get("album")), "", "", "Spotify",
                 source_url=f"https://open.spotify.com/track/{match[1]}")


def _apple_csv(content: str) -> tuple[list[Track], int]:
    try:
        dialect = csv.Sniffer().sniff(content.splitlines()[0], delimiters=",;\t")
        reader = csv.DictReader(io.StringIO(content, newline=""), dialect=dialect, strict=True)
    except (IndexError, csv.Error) as exc:
        raise ValueError("CSV inválido") from exc
    fields = {field.strip().casefold(): field for field in reader.fieldnames or ()}
    title_field = next((fields[k] for k in ("title", "name", "track name", "título") if k in fields), None)
    artist_field = fields.get("artist") or fields.get("artista")
    favorite_field = next((fields[k] for k in ("favorite", "favourite", "favorited", "favorito", "loved") if k in fields), None)
    if not (title_field and artist_field and favorite_field) or len(fields) != len(reader.fieldnames or ()):
        raise ValueError("Se requieren columnas únicas de título, artista y favorito")

    tracks = []
    skipped = 0
    for row in reader:
        title, artist = _text(row.get(title_field)), _text(row.get(artist_field))
        marked = _text(row.get(favorite_field)).casefold()
        if None in row or not title or not artist or marked not in _FAVORITE_MARKS:
            skipped += 1
            continue
        track_id = _text(row.get(fields.get("apple music id", "")))
        if not re.fullmatch(r"[0-9]{1,20}", track_id):
            track_id = ""
        tracks.append(Track(
            track_id, title, artist, _text(row.get(fields.get("album", fields.get("álbum", "")))),
            "", "", "Apple Music", isrc=normalize_isrc(_text(row.get(fields.get("isrc", "")))),
        ))
    return tracks, skipped


def load_favorite_file(source: str, alias: str, path: str) -> FavoriteSourceBatch:
    with Path(path).open("rb") as file:
        payload = file.read(_MAX_BYTES + 1)
    if len(payload) > _MAX_BYTES:
        raise ValueError("Tamaño máximo de archivo excedido")
    content = payload.decode("utf-8-sig")
    if source == SPOTIFY_EXPORT:
        data = json.loads(content)
        rows = data.get("tracks") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise ValueError("Se requiere YourLibrary.json con una lista de pistas")
        tracks = [track for row in rows if (track := _spotify_track(row)) is not None]
        skipped = len(rows) - len(tracks)
    elif source == APPLE_CSV:
        tracks, skipped = _apple_csv(content)
    else:
        raise ValueError("Fuente de archivo desconocida")
    return FavoriteSourceBatch(source, account_reference(source, alias), tuple(tracks), skipped)


def _youtube_track(row: object) -> Track | None:
    if (not isinstance(row, dict) or row.get("isAvailable") is False
            or row.get("likeStatus") not in (None, "LIKE")):
        return None
    video_id, title = _text(row.get("videoId")), _text(row.get("title"))
    artists = row["artists"] if isinstance(row.get("artists"), list) else []
    names = [_text(a.get("name")) for a in artists if isinstance(a, dict)]
    artist = ", ".join(filter(None, names))
    if not _YOUTUBE_ID.fullmatch(video_id) or not title or not artist:
        return None
    album, seconds = row.get("album"), row.get("duration_seconds")
    return Track(
        video_id, title, artist, _text(album.get("name")) if isinstance(album, dict) else "",
        _text(row.get("duration")), "", _YOUTUBE_PLATFORM,
        duration_ms=seconds * 1000 if type(seconds) is int and 0 < seconds <= 86400 else 0,
        is_explicit=row.get("isExplicit") is True,
        isrc=normalize_isrc(_text(row.get("isrc"))),
        source_url=f"https://music.youtube.com/watch?v={video_id}",
    )


async def load_youtube_favorites(service) -> FavoriteSourceBatch:
    """Vincula la lectura al mismo cliente y canal verificados antes y después."""
    if service is None:
        raise PermissionError("Se requiere una sesión verificada")
    client = service._youtube
    session, marker = client._ytm, client.library_session
    verifier = AccountVerifier(service)
    account = await verifier.account_for(_YOUTUBE_PLATFORM)
    if not account or session is None or not callable(getattr(session, "get_liked_songs", None)):
        raise PermissionError("Se requiere una sesión verificada")
    async with GLOBAL_API_SEMAPHORE:
        if client._ytm is not session or client.library_session is not marker:
            raise PermissionError("La sesión de YouTube Music cambió")
        data = await asyncio.to_thread(session.get_liked_songs, limit=None)
    if (await verifier.account_for(_YOUTUBE_PLATFORM) != account
            or client._ytm is not session or client.library_session is not marker):
        raise PermissionError("La sesión de YouTube Music cambió")
    rows = data.get("tracks") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("YouTube Music no devolvió una lista de favoritos")
    expected = data.get("trackCount")
    if type(expected) is int and expected > len(rows):
        raise ValueError("YouTube Music devolvió una lista incompleta")
    tracks = tuple(track for row in rows if (track := _youtube_track(row)) is not None)
    return FavoriteSourceBatch(YOUTUBE_MUSIC, account, tracks, len(rows) - len(tracks), marker)


async def verify_youtube_favorite_account(service, batch: FavoriteSourceBatch) -> None:
    account = await AccountVerifier(service).account_for(_YOUTUBE_PLATFORM)
    if account != batch.account_ref or service._youtube.library_session is not batch.session_marker:
        raise PermissionError("La sesión de YouTube Music cambió")


async def _apple_favorite_account(client, headers) -> tuple[str, str]:
    async with GLOBAL_API_SEMAPHORE:
        playlist = await asyncio.to_thread(client._apple_favorite_playlist, headers)
    if not playlist:
        raise FavoritePlaylistUnavailable("Apple Music no devolvió su lista automática de favoritos")
    # El identificador privado de la lista acredita esta fuente, no otras operaciones de la cuenta.
    return account_id_for("Apple Music", playlist), playlist


async def load_direct_favorites(service, source: str) -> FavoriteSourceBatch:
    if service is None:
        raise PermissionError("Se requiere una sesión verificada")
    if source == YOUTUBE_MUSIC:
        return await load_youtube_favorites(service)
    if source == SPOTIFY:
        client = service._spotify
        login, marker = client._sp_login, client.library_session
        account = await AccountVerifier(service).account_for("Spotify")
        if not account or client.library_session is not marker or client._sp_login is not login:
            raise PermissionError("Se requiere una sesión de Spotify")
        async with GLOBAL_API_SEMAPHORE:
            tracks, skipped = await asyncio.to_thread(client._spotify_favorite_tracks, login, marker)
    elif source == APPLE_MUSIC:
        client = service._apple
        headers, marker = client._am_headers, client.library_session
        if not headers or service.apple_auth_error:
            raise PermissionError("Se requiere una sesión de Apple Music")
        account, playlist = await _apple_favorite_account(client, headers)
        async with GLOBAL_API_SEMAPHORE:
            if client.library_session is not marker or client._am_headers is not headers:
                raise PermissionError("La sesión de Apple Music cambió")
            tracks, skipped = await asyncio.to_thread(client._apple_favorite_tracks, playlist, headers)
    else:
        raise ValueError("Fuente directa desconocida")
    batch = FavoriteSourceBatch(source, account, tuple(tracks), skipped, marker)
    await verify_direct_favorite_account(service, batch)
    return batch


async def verify_direct_favorite_account(service, batch: FavoriteSourceBatch) -> None:
    if batch.source == YOUTUBE_MUSIC:
        await verify_youtube_favorite_account(service, batch)
        return
    if batch.source == SPOTIFY:
        client = service._spotify
        account = await AccountVerifier(service).account_for("Spotify")
    elif batch.source == APPLE_MUSIC:
        client = service._apple
        headers = client._am_headers
        if not headers or service.apple_auth_error or client.library_session is not batch.session_marker:
            raise PermissionError("La sesión de Apple Music cambió")
        try:
            account, _ = await _apple_favorite_account(client, headers)
        except FavoritePlaylistUnavailable:
            raise PermissionError("No se pudo confirmar la sesión de Apple Music") from None
        if client._am_headers is not headers or service.apple_auth_error:
            raise PermissionError("La sesión de Apple Music cambió")
    else:
        raise ValueError("Fuente directa desconocida")
    if account != batch.account_ref or client.library_session is not batch.session_marker:
        raise PermissionError("La cuenta de favoritos cambió")


def connected_direct_sources(service) -> list[str]:
    """Detecta qué fuentes directas tienen sesión activa en ``service`` sin login interactivo."""
    if service is None:
        return []
    clients_obj = getattr(service, "_clients", None)
    clients_data = getattr(clients_obj, "data", None)
    has_lazy_map = isinstance(clients_data, dict)

    def _peek_client(platform: str, attr: str):
        if has_lazy_map:
            return clients_data.get(platform)
        return getattr(service, attr, None)

    connected: list[str] = []
    for source in _DIRECT_ORDER:
        if source == SPOTIFY:
            client = _peek_client("Spotify", "_spotify")
            login = getattr(client, "_sp_login", None)
            if (
                login
                and getattr(login, "logged_in", False)
                and not getattr(service, "spotify_auth_error", "")
            ):
                connected.append(source)
        elif source == YOUTUBE_MUSIC:
            client = _peek_client("YouTube Music", "_youtube")
            session = getattr(client, "_ytm", None)
            if (
                session is not None
                and callable(getattr(session, "get_liked_songs", None))
                and not getattr(service, "youtube_auth_error", "")
            ):
                connected.append(source)
        elif source == APPLE_MUSIC:
            client = _peek_client("Apple Music", "_apple")
            headers = getattr(client, "_am_headers", None)
            if headers and not getattr(service, "apple_auth_error", ""):
                connected.append(source)
    return connected


async def load_all_connected_favorites(service) -> ConnectedFavoritesBatch:
    """Lee favoritos de todas las plataformas conectadas tolerando fallos parciales."""
    batches: list[FavoriteSourceBatch] = []
    errors: list[tuple[str, str]] = []
    for source in connected_direct_sources(service):
        try:
            batches.append(await load_direct_favorites(service, source))
        except FavoritePlaylistUnavailable:
            errors.append((source, "apple_unavailable"))
        except (PermissionError, AppleAuthError, SessionRejectedError):
            errors.append((source, "session_error"))
        except Exception:
            errors.append((source, "network_error"))
    return ConnectedFavoritesBatch(tuple(batches), tuple(errors))
