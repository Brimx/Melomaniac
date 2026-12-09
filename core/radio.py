"""Selección sin E/S de recomendaciones para la cola de radio."""
from collections import Counter
from os.path import abspath, expanduser, normcase

from engine.normalizer import _normalize_title


def _keys(track):
    keys = set()
    if track.source_path:
        keys.add(('path', normcase(abspath(expanduser(track.source_path)))))
    if track.id:
        keys.add(('id', (track.platform or '').casefold(), str(track.id)))
    title, artist = _normalize_title(track.name or ''), _normalize_title(track.artist or '')
    if title and artist:
        keys.add(('metadata', title, artist))
    return keys


def select_radio_tracks(candidates, *, seed, excluded=(), previous=None, limit=12):
    """Conserva el orden del proveedor con diversidad y exclusiones por identidad."""
    seen = set()
    for track in (seed, *excluded):
        seen.update(_keys(track))
    counts = Counter()
    last_artist = _normalize_title((previous or seed).artist or '')
    pool = list(candidates)
    selected = []
    while pool and len(selected) < limit:
        chosen = None
        for index, track in enumerate(pool):
            artist = _normalize_title(track.artist or '')
            keys = _keys(track)
            if not keys or keys & seen or not artist or artist == last_artist or counts[artist] >= 2:
                continue
            chosen = index
            break
        if chosen is None:
            break
        track = pool.pop(chosen)
        artist = _normalize_title(track.artist or '')
        counts[artist] += 1
        last_artist = artist
        seen.update(_keys(track))
        selected.append(track)
    return selected
