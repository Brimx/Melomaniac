"""Recomendaciones públicas para radio, sin requerir una sesión de usuario."""
import logging
from urllib.parse import parse_qs, urlparse

import requests
from ytmusicapi import YTMusic

from core.models import Track
from core.radio import select_radio_tracks
from engine.match import duration_to_seconds
from engine.normalizer import _normalize_title
from services.local_index import match_radio_tracks


logger = logging.getLogger(__name__)


class _TimedSession(requests.Session):
    def request(self, method, url, **kwargs):
        kwargs.setdefault('timeout', 8)
        return super().request(method, url, **kwargs)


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


def _youtube(seed, webpage_url, radio):
    with _TimedSession() as session:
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


def _deezer(seed):
    with _TimedSession() as session:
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


def get_radio_candidates(seed: Track, *, webpage_url: str = '', radio: bool = False) -> list[Track]:
    """Busca una tanda; ejecutar fuera del hilo de interfaz."""
    try:
        tracks = _youtube(seed, webpage_url, radio)
    except Exception as exc:
        logger.debug("Radio YouTube: %s", type(exc).__name__)
        tracks = []
    if not select_radio_tracks(tracks, seed=seed, limit=1):
        try:
            tracks = _deezer(seed)
        except Exception as exc:
            logger.debug("Radio Deezer: %s", type(exc).__name__)
            tracks = []
    if tracks:
        try:
            match_radio_tracks(tracks)
        except (OSError, ValueError, TypeError) as exc:
            logger.debug("Radio local: %s", type(exc).__name__)
    return tracks
