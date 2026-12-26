"""Lanzamientos recientes (álbumes, EPs y sencillos) de artistas del perfil con caché en disco."""
from __future__ import annotations

import json
import logging
import os
import re
import tempfile
import threading
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Iterable, Sequence

import requests

from core.platform import share_requests_tls
from engine.flow import artist_key
from services.authentication import CONFIG_DIR, RELEASES_CACHE_JSON

_DEEZER_ARTIST_SEARCH = "https://api.deezer.com/search/artist"
_DEEZER_ARTIST_ALBUMS = "https://api.deezer.com/artist/{artist_id}/albums"
_REISSUE = re.compile(
    r"remaster|reissue|reedici[oó]n|anniversary|deluxe|expanded|re-?recording"
    r"|sped\s*up|slowed|instrumental|karaoke|commentary",
    re.I,
)
_CACHE_VERSION = 1
_DEFAULT_TTL_S = 86400.0
_ARTIST_IMAGE_TTL_S = 7 * 86400.0
_ARTIST_IMAGE_MISS_TTL_S = 6 * 3600.0
_MAX_ARTISTS_PER_REFRESH = 8
_MAX_PER_ARTIST = 2
_ARTIST_IMAGE_MEM: dict[str, str] = {}
_ARTIST_IMAGE_MISS_MEM: dict[tuple[Path, str], float] = {}
_CACHE_LOCK = threading.RLock()
_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ArtistRelease:
    artist: str
    title: str
    release_date: str
    record_type: str  # "album" | "ep" | "single"
    img_url: str
    platform: str = ""
    release_id: str = ""


def _norm_album(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", (text or "").casefold()).split())


def _parse_iso_date(raw: str) -> date | None:
    text = str(raw or "").strip()
    if len(text) != 10:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _normalize_record_type(raw: str) -> str:
    kind = str(raw or "").strip().casefold()
    if kind in ("single", "ep", "album"):
        return kind
    return "album"


def _load_cache(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("version") == _CACHE_VERSION:
            entries = data.get("artists")
            if isinstance(entries, dict):
                return entries
    except Exception:
        pass
    return {}


def _load_cache_with_legacy(path: Path, *, allow_legacy: bool) -> dict[str, dict]:
    entries = _load_cache(path)
    if not allow_legacy:
        return entries
    legacy = CONFIG_DIR / "releases_cache.json"
    if legacy == path or not legacy.exists():
        return entries
    merged = dict(_load_cache(legacy))
    for key, value in entries.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    return merged


def _save_cache(path: Path, artists_map: dict[str, dict]) -> None:
    try:
        with _CACHE_LOCK:
            existing = _load_cache(path)
            merged: dict[str, dict] = {
                k: dict(v) for k, v in existing.items() if isinstance(v, dict)
            }
            for key, fields in artists_map.items():
                if not isinstance(fields, dict):
                    continue
                prior = merged.get(key)
                merged[key] = {**(prior if isinstance(prior, dict) else {}), **fields}
            path.parent.mkdir(parents=True, exist_ok=True)
            handle = tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", prefix=f".{path.name}.", suffix=".tmp",
                dir=path.parent, delete=False,
            )
            tmp = Path(handle.name)
            try:
                with handle:
                    json.dump(
                        {"version": _CACHE_VERSION, "artists": merged},
                        handle,
                        ensure_ascii=False,
                    )
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp, path)
            finally:
                tmp.unlink(missing_ok=True)
    except Exception as exc:
        _logger.warning("No se pudo guardar caché de lanzamientos (%s): %s", path, exc)


def _fetch_deezer_artist_info(
    artist_name: str,
    *,
    session: requests.Session,
    timeout: float = 5.0,
) -> tuple[int | None, str, str]:
    """Devuelve ``(artist_id, canonical_name, picture_url)`` desde Deezer."""
    want_key = artist_key(artist_name)
    if not want_key:
        return None, artist_name, ""
    resp = session.get(_DEEZER_ARTIST_SEARCH, params={"q": artist_name, "limit": 5}, timeout=timeout)
    if not resp.ok:
        raise RuntimeError(f"Deezer artist search HTTP {resp.status_code}")
    rows = (resp.json() or {}).get("data") or []
    best = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        if artist_key(str(row.get("name") or "")) == want_key:
            best = row
            break
    if best is None:
        return None, artist_name, ""
    aid = best.get("id")
    cname = str(best.get("name") or artist_name)
    pic = str(best.get("picture_big") or best.get("picture_medium") or best.get("picture") or "").strip()
    return (int(aid) if aid is not None else None), cname, pic


def fetch_artist_images(
    artist_names: Sequence[str],
    *,
    cache_path: Path | None = None,
    ttl_seconds: float = _ARTIST_IMAGE_TTL_S,
    now_ts: float | None = None,
    session: requests.Session | None = None,
    timeout: float = 5.0,
) -> dict[str, str]:
    """Resuelve fotos reales de artistas vía Deezer con caché en memoria y disco."""
    unique: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in artist_names:
        name = str(raw or "").strip()
        key = artist_key(name)
        if key and key not in seen:
            seen.add(key)
            unique.append((key, name))
    if not unique:
        return {}

    now = float(now_ts if now_ts is not None else time.time())
    resolved: dict[str, str] = {}
    pending: list[tuple[str, str]] = []
    use_legacy = cache_path is None
    path = Path(cache_path) if cache_path is not None else RELEASES_CACHE_JSON
    with _CACHE_LOCK:
        for key, name in unique:
            cached_mem = _ARTIST_IMAGE_MEM.get(key)
            if cached_mem:
                resolved[key] = cached_mem
            elif _ARTIST_IMAGE_MISS_MEM.get((path, key), 0.0) > now:
                continue
            else:
                _ARTIST_IMAGE_MISS_MEM.pop((path, key), None)
                pending.append((key, name))
        if not pending:
            return resolved

        disk_cache = _load_cache_with_legacy(path, allow_legacy=use_legacy)
        to_fetch: list[tuple[str, str]] = []
        for key, name in pending:
            entry = disk_cache.get(key)
            if isinstance(entry, dict) and entry.get("picture_url"):
                fetched_at = float(entry.get("picture_fetched_at") or entry.get("fetched_at") or 0.0)
                if (now - fetched_at) < ttl_seconds:
                    pic = str(entry["picture_url"]).strip()
                    if pic:
                        _ARTIST_IMAGE_MEM[key] = pic
                        resolved[key] = pic
                        continue
            elif isinstance(entry, dict) and entry.get("picture_missing_at"):
                missing_at = float(entry.get("picture_missing_at") or 0.0)
                if (now - missing_at) < _ARTIST_IMAGE_MISS_TTL_S:
                    _ARTIST_IMAGE_MISS_MEM[(path, key)] = missing_at + _ARTIST_IMAGE_MISS_TTL_S
                    continue
            to_fetch.append((key, name))

    if not to_fetch:
        return resolved

    own_session = session is None
    sess = session or share_requests_tls(requests.Session())
    updates: dict[str, dict] = {}
    misses: dict[str, float] = {}
    try:
        for key, name in to_fetch:
            try:
                _aid, _cname, pic = _fetch_deezer_artist_info(name, session=sess, timeout=timeout)
            except Exception:
                continue
            if pic:
                resolved[key] = pic
                updates[key] = {"picture_url": pic, "picture_fetched_at": now}
            else:
                misses[key] = now + _ARTIST_IMAGE_MISS_TTL_S
                updates[key] = {"picture_missing_at": now}
    finally:
        if own_session:
            try:
                sess.close()
            except Exception:
                pass
    if updates or misses:
        with _CACHE_LOCK:
            for key, entry in updates.items():
                if entry.get("picture_url"):
                    _ARTIST_IMAGE_MEM[key] = entry["picture_url"]
                    _ARTIST_IMAGE_MISS_MEM.pop((path, key), None)
            for key, exp in misses.items():
                _ARTIST_IMAGE_MISS_MEM[(path, key)] = exp
            if updates:
                _save_cache(path, updates)
    return resolved


def _fetch_deezer_artist_releases(
    artist_name: str,
    *,
    session: requests.Session,
    timeout: float = 6.0,
) -> list[dict]:
    want_key = artist_key(artist_name)
    if not want_key:
        return []
    resp = session.get(_DEEZER_ARTIST_SEARCH, params={"q": artist_name, "limit": 5}, timeout=timeout)
    if not resp.ok:
        raise RuntimeError(f"Deezer artist search HTTP {resp.status_code}")
    rows = (resp.json() or {}).get("data") or []
    artist_id = None
    canonical_name = artist_name
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if artist_key(name) == want_key and row.get("id"):
            artist_id = row["id"]
            canonical_name = name
            break
    if artist_id is None:
        return []
    alb_resp = session.get(
        _DEEZER_ARTIST_ALBUMS.format(artist_id=artist_id),
        params={"limit": 20},
        timeout=timeout,
    )
    if not alb_resp.ok:
        raise RuntimeError(f"Deezer artist albums HTTP {alb_resp.status_code}")
    items = (alb_resp.json() or {}).get("data") or []
    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        rdate = str(item.get("release_date") or "").strip()
        if not title or not _parse_iso_date(rdate):
            continue
        img = str(item.get("cover_big") or item.get("cover_medium") or item.get("cover") or "").strip()
        out.append({
            "artist": canonical_name,
            "title": title,
            "release_date": rdate,
            "record_type": _normalize_record_type(item.get("record_type")),
            "img_url": img,
            "release_id": str(item.get("id") or ""),
        })
    return out


def fetch_recent_releases(
    artists: Sequence[str],
    *,
    owned_albums: Iterable[tuple[str, str]] = (),
    window_days: int = 120,
    limit: int = 10,
    cache_path: Path | None = None,
    ttl_s: float = _DEFAULT_TTL_S,
    today: date | None = None,
    session: requests.Session | None = None,
    timeout: float = 6.0,
) -> list[ArtistRelease]:
    """Obtiene álbumes, EPs y sencillos recientes de los artistas del perfil (con caché 24 h)."""
    if not artists or limit <= 0:
        return []
    now_ts = time.time()
    ref_day = today or date.today()
    min_day = ref_day - timedelta(days=max(1, int(window_days)))

    unique_artists: list[tuple[str, str]] = []
    seen_keys: set[str] = set()
    for raw in artists:
        name = " ".join(str(raw or "").split())
        key = artist_key(name)
        if not key or key in seen_keys:
            continue
        seen_keys.add(key)
        unique_artists.append((key, name))
        if len(unique_artists) >= _MAX_ARTISTS_PER_REFRESH:
            break

    use_legacy = cache_path is None
    path = Path(cache_path) if cache_path is not None else RELEASES_CACHE_JSON
    owned = {(artist_key(a), _norm_album(alb)) for a, alb in owned_albums if a and alb}

    raw_items: list[dict] = []
    to_fetch: list[tuple[str, str, dict | None]] = []
    with _CACHE_LOCK:
        cache = _load_cache_with_legacy(path, allow_legacy=use_legacy)
        for key, name in unique_artists:
            entry = cache.get(key)
            fresh = (
                isinstance(entry, dict)
                and isinstance(entry.get("items"), list)
                and (now_ts - float(entry.get("ts") or 0.0)) < ttl_s
            )
            if fresh:
                raw_items.extend(entry["items"])
            else:
                to_fetch.append((key, name, entry if isinstance(entry, dict) else None))

    updates: dict[str, dict] = {}
    if to_fetch:
        own_session = session is None
        http = session or share_requests_tls(requests.Session())
        try:
            for key, name, stale_entry in to_fetch:
                try:
                    fetched = _fetch_deezer_artist_releases(name, session=http, timeout=timeout)
                    updates[key] = {"ts": now_ts, "items": fetched}
                    raw_items.extend(fetched)
                except Exception:
                    # Si falla la red, usar caché vencida si existe
                    if stale_entry is not None and isinstance(stale_entry.get("items"), list):
                        raw_items.extend(stale_entry["items"])
        finally:
            if own_session:
                try:
                    http.close()
                except Exception:
                    pass
    if updates:
        _save_cache(path, updates)

    filtered: list[ArtistRelease] = []
    seen_releases: set[tuple[str, str]] = set()
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()
        artist = str(item.get("artist") or "").strip()
        rdate_str = str(item.get("release_date") or "").strip()
        rdate = _parse_iso_date(rdate_str)
        if not title or not artist or rdate is None:
            continue
        if not (min_day <= rdate <= ref_day):
            continue
        if _REISSUE.search(title):
            continue
        rel_key = (artist_key(artist), _norm_album(title))
        if not rel_key[0] or not rel_key[1] or rel_key in seen_releases or rel_key in owned:
            continue
        seen_releases.add(rel_key)
        filtered.append(
            ArtistRelease(
                artist=artist,
                title=title,
                release_date=rdate_str,
                record_type=_normalize_record_type(item.get("record_type")),
                img_url=str(item.get("img_url") or ""),
                release_id=str(item.get("release_id") or ""),
            )
        )

    filtered.sort(key=lambda r: (r.release_date, r.artist.casefold(), r.title.casefold()), reverse=True)
    # Limitar a máx. 2 lanzamientos por artista para conservar variedad
    per_artist: Counter[str] = Counter()
    result: list[ArtistRelease] = []
    for rel in filtered:
        ak = artist_key(rel.artist)
        if per_artist[ak] >= _MAX_PER_ARTIST:
            continue
        per_artist[ak] += 1
        result.append(rel)
        if len(result) >= limit:
            break
    return result
