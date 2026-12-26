"""Recomendaciones públicas para radio, sin requerir una sesión de usuario."""
import json
import logging
import os
from pathlib import Path
import tempfile
import threading
import time
from urllib.parse import parse_qs, urlparse

import requests
from ytmusicapi import YTMusic

from core.models import Track
from core.music_identity import recording_ref
from core.radio import select_radio_tracks
from engine.match import duration_to_seconds
from engine.normalizer import _normalize_title
from services.authentication import CONFIG_DIR
from services.local_index import match_radio_tracks


logger = logging.getLogger(__name__)

RADIO_CACHE_JSON = CONFIG_DIR / "radio_cache.json"
_RADIO_CACHE_VERSION = 1
_RADIO_CACHE_TTL_S = 6 * 3600.0
_RADIO_CACHE_MAX = 64
_SEED_BUDGET_S = 10.0
_CACHE_LOCK = threading.RLock()


class _TimedSession(requests.Session):
    def __init__(self, deadline: float | None = None):
        super().__init__()
        self._deadline = deadline

    def request(self, method, url, **kwargs):
        if self._deadline is not None:
            remaining = self._deadline - time.monotonic()
            if remaining <= 0.0:
                raise TimeoutError("Límite de tiempo por semilla de radio excedido")
            kwargs['timeout'] = min(float(kwargs.get('timeout', 8)), max(0.5, remaining))
        else:
            kwargs.setdefault('timeout', 8)
        return super().request(method, url, **kwargs)


def _seed_cache_key(seed: Track, *, radio: bool) -> str:
    ref = recording_ref(seed) or f"{(seed.artist or '').casefold()}|{(seed.name or '').casefold()}"
    return f"{ref}:radio" if radio else ref


def _track_to_cache(track: Track) -> dict:
    return {
        "id": track.id,
        "name": track.name,
        "artist": track.artist,
        "album": track.album,
        "duration": track.duration,
        "img_url": track.img_url,
        "platform": track.platform,
        "duration_ms": int(track.duration_ms or 0),
        "is_explicit": bool(track.is_explicit),
        "source_url": track.source_url,
    }


def _track_from_cache(raw: dict) -> Track | None:
    if not isinstance(raw, dict):
        return None
    name = str(raw.get("name") or "").strip()
    artist = str(raw.get("artist") or "").strip()
    if not name or not artist:
        return None
    return Track(
        id=str(raw.get("id") or ""),
        name=name,
        artist=artist,
        album=str(raw.get("album") or ""),
        duration=str(raw.get("duration") or ""),
        img_url=str(raw.get("img_url") or ""),
        platform=str(raw.get("platform") or ""),
        duration_ms=int(raw.get("duration_ms") or 0),
        is_explicit=bool(raw.get("is_explicit")),
        source_url=str(raw.get("source_url") or ""),
    )


def _load_radio_cache(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("version") == _RADIO_CACHE_VERSION:
            entries = data.get("seeds")
            if isinstance(entries, dict):
                return entries
    except Exception:
        pass
    return {}


def _read_cached_tracks(key: str, *, now: float) -> list[Track] | None:
    with _CACHE_LOCK:
        entries = _load_radio_cache(Path(RADIO_CACHE_JSON))
        entry = entries.get(key)
        if not isinstance(entry, dict):
            return None
        ts = float(entry.get("ts") or 0.0)
        if (now - ts) >= _RADIO_CACHE_TTL_S:
            return None
        raw_tracks = entry.get("tracks")
        if not isinstance(raw_tracks, list) or not raw_tracks:
            return None
        parsed = [tr for item in raw_tracks if (tr := _track_from_cache(item)) is not None]
        return parsed or None


def _write_cached_tracks(key: str, tracks: list[Track], *, now: float) -> None:
    if not tracks:
        return
    path = Path(RADIO_CACHE_JSON)
    try:
        with _CACHE_LOCK:
            entries = _load_radio_cache(path)
            entries[key] = {
                "ts": now,
                "tracks": [_track_to_cache(tr) for tr in tracks],
            }
            if len(entries) > _RADIO_CACHE_MAX:
                ordered = sorted(entries.items(), key=lambda kv: float((kv[1] or {}).get("ts") or 0.0), reverse=True)
                entries = dict(ordered[:_RADIO_CACHE_MAX])
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix=f".{path.name}.", suffix=".tmp",
                dir=path.parent, delete=False,
            )
            tmp = Path(handle.name)
            try:
                with handle:
                    json.dump({"version": _RADIO_CACHE_VERSION, "seeds": entries}, handle, ensure_ascii=False)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    except Exception as exc:
        logger.debug("No se pudo guardar caché de radio: %s", exc)


def _video_id(url):
    parsed = urlparse(url or '')
    host = (parsed.hostname or '').lower()
    if host in ('youtube.com', 'www.youtube.com', 'music.youtube.com', 'm.youtube.com'):
        return (parse_qs(parsed.query).get('v') or [''])[0]
    if host == 'youtu.be':
        return parsed.path.strip('/').split('/')[0]
    return ''


def _youtube_track(item):
    vid = item.get('videoId')
    if not vid:
        return None
    artists = ', '.join(a.get('name', '') for a in item.get('artists') or [] if isinstance(a, dict) and a.get('name'))
    album = item.get('album') or {}
    thumbs = item.get('thumbnails') or item.get('thumbnail') or []
    duration = item.get('duration') or item.get('length') or ''
    seconds = item.get('duration_seconds') or duration_to_seconds(duration) or 0
    return Track(id=vid, name=item.get('title') or '', artist=artists,
                 album=album.get('name', '') if isinstance(album, dict) else str(album),
                 duration=duration, img_url=thumbs[-1].get('url', '') if thumbs else '',
                 platform='YouTube Music', duration_ms=int(seconds * 1000), is_explicit=bool(item.get('isExplicit')),
                 source_url=f'https://music.youtube.com/watch?v={vid}')


def _youtube(seed, webpage_url, radio, *, deadline: float | None = None):
    with _TimedSession(deadline=deadline) as session:
        client = YTMusic(requests_session=session)
        video_id = _video_id(webpage_url) or _video_id(seed.source_url)
        if not video_id and seed.platform.casefold() == 'youtube music':
            video_id = seed.id
        if not video_id:
            for item in client.search(f'{seed.artist} {seed.name}', filter='songs', limit=10):
                candidate = _youtube_track(item)
                if (candidate and _normalize_title(candidate.name) == _normalize_title(seed.name)
                        and _normalize_title(candidate.artist) == _normalize_title(seed.artist)
                        and (not seed.duration_ms or not candidate.duration_ms
                             or abs(candidate.duration_ms - seed.duration_ms) <= 3000)):
                    video_id = candidate.id
                    break
        if not video_id:
            return []
        result = client.get_watch_playlist(videoId=video_id, limit=25, radio=radio)
        return [track for item in result.get('tracks', []) if (track := _youtube_track(item))]


def _deezer(seed, *, deadline: float | None = None):
    with _TimedSession(deadline=deadline) as session:
        response = session.get('https://api.deezer.com/search/track', params={'q': f'{seed.artist} {seed.name}', 'limit': 10})
        response.raise_for_status()
        for item in response.json().get('data', []):
            artist = item.get('artist') or {}
            if (_normalize_title(item.get('title') or '') != _normalize_title(seed.name)
                    or _normalize_title(artist.get('name') or '') != _normalize_title(seed.artist)
                    or (seed.duration_ms and item.get('duration')
                        and abs(int(item['duration']) * 1000 - seed.duration_ms) > 3000)):
                continue
            artist_id = artist.get('id')
            if not artist_id:
                continue
            response = session.get(f'https://api.deezer.com/artist/{int(artist_id)}/radio', params={'limit': 25})
            response.raise_for_status()
            data = response.json().get('data', [])
            if not data:
                response = session.get(f'https://api.deezer.com/artist/{int(artist_id)}/related', params={'limit': 1})
                response.raise_for_status()
                related = response.json().get('data', [])
                if related and related[0].get('id'):
                    response = session.get(f"https://api.deezer.com/artist/{int(related[0]['id'])}/radio", params={'limit': 25})
                    response.raise_for_status()
                    data = response.json().get('data', [])
            result = []
            for track in data:
                album = track.get('album') or {}
                seconds = int(track.get('duration') or 0)
                result.append(Track(id=str(track.get('id') or ''), name=track.get('title') or '',
                    artist=(track.get('artist') or {}).get('name') or '', album=album.get('title') or '',
                    duration=f'{seconds // 60}:{seconds % 60:02d}', img_url=album.get('cover_medium') or '',
                    platform='Deezer', duration_ms=seconds * 1000, is_explicit=bool(track.get('explicit_lyrics')), source_url=track.get('link') or ''))
            return result
    return []


def get_radio_candidates(
    seed: Track,
    *,
    webpage_url: str = '',
    radio: bool = False,
    budget_s: float = _SEED_BUDGET_S,
    use_cache: bool = True,
) -> list[Track]:
    """Busca una tanda con caché en disco y límite total por semilla; ejecutar fuera de UI."""
    cache_key = _seed_cache_key(seed, radio=radio)
    now = time.time()
    if use_cache:
        cached = _read_cached_tracks(cache_key, now=now)
        if cached:
            try:
                match_radio_tracks(cached)
            except (OSError, ValueError, TypeError) as exc:
                logger.debug("Radio local: %s", type(exc).__name__)
            return cached

    deadline = time.monotonic() + max(0.5, float(budget_s))
    try:
        tracks = _youtube(seed, webpage_url, radio, deadline=deadline)
    except TypeError:
        try:
            tracks = _youtube(seed, webpage_url, radio)
        except Exception as exc:
            logger.debug("Radio YouTube: %s", type(exc).__name__)
            tracks = []
    except Exception as exc:
        logger.debug("Radio YouTube: %s", type(exc).__name__)
        tracks = []
    if not select_radio_tracks(tracks, seed=seed, limit=1) and time.monotonic() < deadline:
        try:
            tracks = _deezer(seed, deadline=deadline)
        except TypeError:
            try:
                tracks = _deezer(seed)
            except Exception as exc:
                logger.debug("Radio Deezer: %s", type(exc).__name__)
                tracks = []
        except Exception as exc:
            logger.debug("Radio Deezer: %s", type(exc).__name__)
            tracks = []
    if tracks:
        if use_cache:
            _write_cached_tracks(cache_key, tracks, now=now)
        try:
            match_radio_tracks(tracks)
        except (OSError, ValueError, TypeError) as exc:
            logger.debug("Radio local: %s", type(exc).__name__)
    return tracks
