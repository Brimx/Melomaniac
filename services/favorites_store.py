"""
services/favorites_store.py — Favoritos persistentes (playlists y pistas)
═════════════════════════════════════════════════════════════════════════
Persiste en ``config/favorites.json`` con escritura atómica ``.tmp`` +
``os.replace``, bloqueo ``RLock``, caché por ``mtime/size`` y suscripción
de listeners para refrescar Biblioteca, Inicio y PlayerBar.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from core.library_models import PlaylistSummary
from services.authentication import CONFIG_DIR, ensure_config_dir

_LOG = logging.getLogger(__name__)

FAVORITES_JSON = CONFIG_DIR / "favorites.json"

_LOCK = threading.RLock()
_CACHE: tuple[Path, int, int, dict[str, Any]] | None = None
_LISTENERS: list[Callable[[], None]] = []


def subscribe(cb: Callable[[], None]) -> None:
    """Registra un callback notificado cuando cambian los favoritos."""
    with _LOCK:
        if cb not in _LISTENERS:
            _LISTENERS.append(cb)


def unsubscribe(cb: Callable[[], None]) -> None:
    """Anula un callback registrado con ``subscribe``."""
    with _LOCK:
        if cb in _LISTENERS:
            _LISTENERS.remove(cb)


def _backup_corrupt_file(path: Path, reason: str) -> None:
    """Respalda un ``favorites.json`` corrupto antes de devolver estado vacío."""
    try:
        backup = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
        if backup.exists():
            backup = path.with_name(f"{path.name}.corrupt.{time.time_ns()}")
        os.replace(path, backup)
        _LOG.warning(
            "favorites.json corrupto (%s); respaldo guardado en %s", reason, backup
        )
    except OSError as exc:
        _LOG.warning(
            "favorites.json corrupto (%s) y no se pudo respaldar: %s", reason, exc
        )


def _notify_listeners(listeners: list[Callable[[], None]]) -> None:
    for cb in listeners:
        try:
            cb()
        except Exception:
            pass


def _load_raw() -> dict[str, Any]:
    global _CACHE
    with _LOCK:
        path = Path(FAVORITES_JSON)
        try:
            st = path.stat()
        except OSError:
            _CACHE = None
            return {"playlists": [], "tracks": []}
        if (
            _CACHE is not None
            and _CACHE[0] == path
            and _CACHE[1] == st.st_mtime_ns
            and _CACHE[2] == st.st_size
        ):
            return {
                "playlists": list(_CACHE[3].get("playlists") or []),
                "tracks": list(_CACHE[3].get("tracks") or []),
            }
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            _CACHE = None
            _backup_corrupt_file(path, str(exc))
            return {"playlists": [], "tracks": []}
        except OSError:
            _CACHE = None
            return {"playlists": [], "tracks": []}
        if not isinstance(raw, dict):
            _CACHE = None
            _backup_corrupt_file(path, f"raíz {type(raw).__name__}")
            return {"playlists": [], "tracks": []}
        data = {
            "playlists": list(raw.get("playlists") or []) if isinstance(raw.get("playlists"), list) else [],
            "tracks": list(raw.get("tracks") or []) if isinstance(raw.get("tracks"), list) else [],
        }
        _CACHE = (path, st.st_mtime_ns, st.st_size, data)
        return {
            "playlists": list(data["playlists"]),
            "tracks": list(data["tracks"]),
        }


def _save_raw(data: dict[str, Any]) -> list[Callable[[], None]]:
    """Persiste de forma atómica con ``fsync`` y devuelve los listeners a notificar."""
    global _CACHE
    with _LOCK:
        ensure_config_dir()
        path = Path(FAVORITES_JSON)
        tmp = path.with_suffix(".json.tmp")
        payload = {
            "playlists": list(data.get("playlists") or []),
            "tracks": list(data.get("tracks") or []),
        }
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(serialized)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        try:
            st = path.stat()
            _CACHE = (path, st.st_mtime_ns, st.st_size, payload)
        except OSError:
            _CACHE = None
        return list(_LISTENERS)


# ── Claves canónicas ───────────────────────────────────────────────────


def playlist_favorite_key(platform: str, playlist_id: str) -> tuple[str, str]:
    return (str(platform or "").strip(), str(playlist_id or "").strip())


def track_favorite_key(track_or_dict: Any) -> str:
    """Clave estable para una pista (ISRC > source_path > platform|id > artist|name)."""
    if track_or_dict is None:
        return ""
    if isinstance(track_or_dict, dict):
        isrc = str(track_or_dict.get("isrc") or "").strip().upper()
        src = str(track_or_dict.get("source_path") or track_or_dict.get("path") or "").strip()
        plat = str(track_or_dict.get("platform") or "").strip().lower()
        tid = str(track_or_dict.get("id") or "").strip()
        artist = str(track_or_dict.get("artist") or "").strip().lower()
        name = str(track_or_dict.get("name") or track_or_dict.get("title") or "").strip().lower()
    else:
        isrc = str(getattr(track_or_dict, "isrc", "") or "").strip().upper()
        src = str(
            getattr(track_or_dict, "source_path", "") or getattr(track_or_dict, "path", "") or ""
        ).strip()
        plat = str(getattr(track_or_dict, "platform", "") or "").strip().lower()
        tid = str(getattr(track_or_dict, "id", "") or "").strip()
        artist = str(getattr(track_or_dict, "artist", "") or "").strip().lower()
        name = str(
            getattr(track_or_dict, "name", "") or getattr(track_or_dict, "title", "") or ""
        ).strip().lower()
    if isrc:
        return f"isrc:{isrc}"
    if src and not src.startswith(("http://", "https://")):
        return f"path:{os.path.abspath(src)}"
    if plat and tid:
        return f"id:{plat}:{tid}"
    if name:
        return f"meta:{artist}|{name}"
    return ""


# ── Playlists favoritas ────────────────────────────────────────────────


def favorite_playlist_keys() -> set[tuple[str, str]]:
    """Conjunto de claves ``(platform, id)`` de playlists favoritas para consulta O(1)."""
    out: set[tuple[str, str]] = set()
    for entry in _load_raw()["playlists"]:
        if isinstance(entry, dict):
            k = playlist_favorite_key(entry.get("platform", ""), entry.get("id", ""))
            if k[0] and k[1]:
                out.add(k)
    return out


def is_favorite_playlist(platform: str, playlist_id: str) -> bool:
    key = playlist_favorite_key(platform, playlist_id)
    if not key[0] or not key[1]:
        return False
    return key in favorite_playlist_keys()


def toggle_favorite_playlist(summary: PlaylistSummary) -> bool:
    """Alterna una playlist como favorita. Devuelve ``True`` si quedó marcada."""
    key = playlist_favorite_key(summary.platform, summary.id)
    if not key[0] or not key[1]:
        return False
    marked = False
    with _LOCK:
        data = _load_raw()
        items = [e for e in data["playlists"] if isinstance(e, dict)]
        filtered = [
            e for e in items
            if playlist_favorite_key(e.get("platform", ""), e.get("id", "")) != key
        ]
        if len(filtered) < len(items):
            data["playlists"] = filtered
            listeners = _save_raw(data)
            marked = False
        else:
            entry = {
                "platform": summary.platform,
                "id": summary.id,
                "name": summary.name,
                "description": summary.description or "",
                "track_count": summary.track_count,
                "cover_urls": list(summary.cover_urls or []),
                "external_url": summary.external_url or "",
                "synced_at": summary.synced_at or "",
                "total_duration_ms": int(getattr(summary, "total_duration_ms", 0) or 0),
                "added_at": time.time(),
            }
            data["playlists"] = [entry, *filtered]
            listeners = _save_raw(data)
            marked = True
    _notify_listeners(listeners)
    return marked


def refresh_favorite_playlists(summaries: Iterable[PlaylistSummary]) -> int:
    """Actualiza metadatos de playlists favoritas ya guardadas con snapshots frescos."""
    fresh_by_key: dict[tuple[str, str], PlaylistSummary] = {}
    for s in summaries:
        k = playlist_favorite_key(getattr(s, "platform", ""), getattr(s, "id", ""))
        if k[0] and k[1]:
            fresh_by_key[k] = s
    if not fresh_by_key:
        return 0
    listeners: list[Callable[[], None]] = []
    updated = 0
    with _LOCK:
        data = _load_raw()
        items = [e for e in data["playlists"] if isinstance(e, dict)]
        new_items: list[dict[str, Any]] = []
        for entry in items:
            k = playlist_favorite_key(entry.get("platform", ""), entry.get("id", ""))
            fresh = fresh_by_key.get(k)
            if fresh is None:
                new_items.append(entry)
                continue
            refreshed = dict(entry)
            refreshed["name"] = fresh.name or refreshed.get("name", "Playlist")
            refreshed["description"] = fresh.description or ""
            refreshed["track_count"] = fresh.track_count
            refreshed["cover_urls"] = list(fresh.cover_urls or [])
            refreshed["external_url"] = fresh.external_url or refreshed.get("external_url", "")
            refreshed["synced_at"] = fresh.synced_at or refreshed.get("synced_at", "")
            refreshed["total_duration_ms"] = max(
                0, int(getattr(fresh, "total_duration_ms", 0) or 0)
            )
            if refreshed != entry:
                updated += 1
            new_items.append(refreshed)
        if updated > 0:
            data["playlists"] = new_items
            listeners = _save_raw(data)
    if listeners:
        _notify_listeners(listeners)
    return updated


def list_favorite_playlists() -> list[PlaylistSummary]:
    out: list[PlaylistSummary] = []
    for entry in _load_raw()["playlists"]:
        if not isinstance(entry, dict):
            continue
        plat = str(entry.get("platform") or "").strip()
        pid = str(entry.get("id") or "").strip()
        if not plat or not pid:
            continue
        out.append(
            PlaylistSummary(
                platform=plat,
                id=pid,
                name=str(entry.get("name") or "Playlist"),
                description=str(entry.get("description") or ""),
                track_count=entry.get("track_count"),
                cover_urls=list(entry.get("cover_urls") or []),
                external_url=str(entry.get("external_url") or ""),
                synced_at=str(entry.get("synced_at") or ""),
                total_duration_ms=max(0, int(entry.get("total_duration_ms") or 0)),
            )
        )
    return out


# ── Pistas favoritas ───────────────────────────────────────────────────


def is_favorite_track(track_or_key: Any) -> bool:
    key = track_or_key if isinstance(track_or_key, str) else track_favorite_key(track_or_key)
    if not key:
        return False
    for entry in _load_raw()["tracks"]:
        if isinstance(entry, dict) and str(entry.get("key") or "") == key:
            return True
    return False


def toggle_favorite_track(track: Any, *, source_path: str | None = None) -> bool:
    """Alterna una pista (``Track`` o ``PlayableTrack``) como favorita."""
    inner = getattr(track, "track", None)
    obj = inner if inner is not None else track
    if source_path is not None:
        path_val = str(source_path)
    elif getattr(track, "is_stream", False):
        path_val = ""
    else:
        path_val = str(
            getattr(track, "path", "") or getattr(obj, "source_path", "") or ""
        )
    probe = {
        "isrc": getattr(obj, "isrc", None),
        "source_path": path_val,
        "platform": getattr(obj, "platform", ""),
        "id": getattr(obj, "id", ""),
        "artist": getattr(obj, "artist", "") or getattr(track, "artist", ""),
        "name": getattr(obj, "name", "") or getattr(track, "title", ""),
    }
    key = track_favorite_key(probe)
    if not key:
        return False
    marked = False
    with _LOCK:
        data = _load_raw()
        items = [e for e in data["tracks"] if isinstance(e, dict)]
        filtered = [e for e in items if str(e.get("key") or "") != key]
        if len(filtered) < len(items):
            data["tracks"] = filtered
            listeners = _save_raw(data)
            marked = False
        else:
            entry = {
                "key": key,
                "id": str(getattr(obj, "id", "") or ""),
                "name": str(getattr(obj, "name", "") or getattr(track, "title", "") or "Sin título"),
                "artist": str(getattr(obj, "artist", "") or getattr(track, "artist", "") or ""),
                "album": str(getattr(obj, "album", "") or ""),
                "platform": str(getattr(obj, "platform", "") or ""),
                "img_url": str(getattr(obj, "img_url", "") or getattr(track, "img_url", "") or ""),
                "duration_ms": max(
                    0,
                    int(getattr(obj, "duration_ms", 0) or getattr(track, "duration_ms", 0) or 0),
                ),
                "isrc": getattr(obj, "isrc", None),
                "source_path": "" if path_val.startswith(("http://", "https://")) else path_val,
                "source_url": str(getattr(obj, "source_url", "") or ""),
                "added_at": time.time(),
            }
            data["tracks"] = [entry, *filtered]
            listeners = _save_raw(data)
            marked = True
    _notify_listeners(listeners)
    return marked


def list_favorite_tracks() -> list[dict[str, Any]]:
    return [dict(e) for e in _load_raw()["tracks"] if isinstance(e, dict) and e.get("key")]
