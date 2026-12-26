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
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Iterable

from core.library_models import PlaylistSummary
from core.listening import opaque_ref
from core.models import Track
from core.music_identity import recording_ref
from engine.normalizer import normalize_isrc
from services.authentication import CONFIG_DIR, ensure_config_dir
from services.favorite_import import (
    FavoriteImportSummary, FavoriteIndex, entry_to_track, exact_ref, favorite_duration_ms,
    import_entry, storage_key,
)

_LOG = logging.getLogger(__name__)

FAVORITES_JSON = CONFIG_DIR / "favorites.json"

_LOCK = threading.RLock()
_CACHE: tuple[Path, int, int, dict[str, Any]] | None = None
_TRACK_VIEW: tuple[object, list[dict[str, Any]]] | None = None
_LAST_READ_ERROR: Path | None = None
_LISTENERS: list[Callable[[], None]] = []
_COLLECTIONS = ("playlists", "tracks", "track_imports")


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


def _backup_corrupt_file(path: Path, reason: str) -> bool:
    """Respalda un ``favorites.json`` corrupto antes de devolver estado vacío."""
    try:
        backup = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
        if backup.exists():
            backup = path.with_name(f"{path.name}.corrupt.{time.time_ns()}")
        os.replace(path, backup)
        _LOG.warning(
            "favorites.json corrupto (%s); respaldo guardado en %s", reason, backup
        )
        return True
    except OSError as exc:
        _LOG.warning(
            "favorites.json corrupto (%s) y no se pudo respaldar: %s", reason, exc
        )
        return False


def _notify_listeners(listeners: list[Callable[[], None]]) -> None:
    for cb in listeners:
        try:
            cb()
        except Exception:
            pass


def _copy_collections(data: dict[str, Any]) -> dict[str, list]:
    return {
        key: list(data[key]) if isinstance(data.get(key), list) else []
        for key in _COLLECTIONS
    }


def _load_raw(*, repair: bool = True, strict: bool = False) -> dict[str, Any]:
    global _CACHE, _TRACK_VIEW, _LAST_READ_ERROR
    with _LOCK:
        path = Path(FAVORITES_JSON)
        try:
            st = path.stat()
        except FileNotFoundError:
            _CACHE = None
            _TRACK_VIEW = None
            _LAST_READ_ERROR = None
            return _copy_collections({})
        except OSError:
            _CACHE = None
            _TRACK_VIEW = None
            _LAST_READ_ERROR = path
            if strict:
                raise
            return _copy_collections({})
        if (
            _CACHE is not None
            and _CACHE[0] == path
            and _CACHE[1] == st.st_mtime_ns
            and _CACHE[2] == st.st_size
        ):
            _LAST_READ_ERROR = None
            return _copy_collections(_CACHE[3])
        _TRACK_VIEW = None
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            _CACHE = None
            if repair:
                backed_up = _backup_corrupt_file(path, str(exc))
                if not backed_up and strict:
                    _LAST_READ_ERROR = path
                    raise OSError("favorites.json corrupto y no se pudo respaldar") from exc
            _LAST_READ_ERROR = None
            return _copy_collections({})
        except OSError:
            _CACHE = None
            _LAST_READ_ERROR = path
            if strict:
                raise
            return _copy_collections({})
        if not isinstance(raw, dict):
            _CACHE = None
            if repair:
                backed_up = _backup_corrupt_file(path, f"raíz {type(raw).__name__}")
                if not backed_up and strict:
                    _LAST_READ_ERROR = path
                    raise OSError("favorites.json corrupto y no se pudo respaldar")
            _LAST_READ_ERROR = None
            return _copy_collections({})
        data = _copy_collections(raw)
        _LAST_READ_ERROR = None
        _CACHE = (path, st.st_mtime_ns, st.st_size, data)
        return _copy_collections(data)


def _save_raw(data: dict[str, Any]) -> list[Callable[[], None]]:
    """Persiste de forma atómica con ``fsync`` y devuelve los listeners a notificar."""
    global _CACHE, _TRACK_VIEW, _LAST_READ_ERROR
    with _LOCK:
        ensure_config_dir()
        path = Path(FAVORITES_JSON)
        if _LAST_READ_ERROR is not None and _LAST_READ_ERROR == path and path.exists():
            raise OSError("favorites.json no se pudo leer; se evita sobrescribirlo")
        tmp = path.with_suffix(".json.tmp")
        payload = {"version": 1, **_copy_collections(data)}
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
        _LAST_READ_ERROR = None
        _TRACK_VIEW = None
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
        isrc = normalize_isrc(track_or_dict.get("isrc"))
        src = str(track_or_dict.get("source_path") or track_or_dict.get("path") or "").strip()
        plat = str(track_or_dict.get("platform") or "").strip().lower()
        tid = str(track_or_dict.get("id") or "").strip()
        artist = str(track_or_dict.get("artist") or "").strip().lower()
        name = str(track_or_dict.get("name") or track_or_dict.get("title") or "").strip().lower()
    else:
        isrc = normalize_isrc(getattr(track_or_dict, "isrc", None))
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
        data = _load_raw(strict=True)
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
        data = _load_raw(strict=True)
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


def _manual_entry(track: Any, source_path: str | None = None) -> dict[str, Any]:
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
    entry = {
        "id": str(getattr(obj, "id", "") or ""),
        "name": str(getattr(obj, "name", "") or getattr(track, "title", "") or ""),
        "artist": str(getattr(obj, "artist", "") or getattr(track, "artist", "") or ""),
        "album": str(getattr(obj, "album", "") or ""),
        "platform": str(getattr(obj, "platform", "") or ""),
        "img_url": str(getattr(obj, "img_url", "") or getattr(track, "img_url", "") or ""),
        "duration": str(getattr(obj, "duration", "") or ""),
        "duration_ms": getattr(obj, "duration_ms", 0) or getattr(track, "duration_ms", 0),
        "is_explicit": bool(getattr(obj, "is_explicit", False)),
        "isrc": normalize_isrc(getattr(obj, "isrc", None)),
        "source_path": path_val if "://" not in path_val else "",
        "source_url": str(getattr(obj, "source_url", "") or ""),
        "genre": str(getattr(obj, "genre", "") or ""),
        "album_artist": str(getattr(obj, "album_artist", "") or ""),
        "release_date": str(getattr(obj, "release_date", "") or ""),
    }
    entry["duration_ms"] = favorite_duration_ms(entry_to_track(entry))
    return entry


def _manual_tracks(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [e for e in data["tracks"] if isinstance(e, dict) and e.get("key")]


def _import_snapshots(data: dict[str, Any]):
    for snapshot in data["track_imports"]:
        if not isinstance(snapshot, dict) or not isinstance(snapshot.get("tracks"), list):
            continue
        try:
            scope = opaque_ref(snapshot.get("source")), opaque_ref(snapshot.get("account_ref"))
        except ValueError:
            continue
        yield scope, snapshot


def _favorite_index(
    data: dict[str, Any], *, include_imports: bool = True, for_flow: bool = False,
    excluding: tuple[str, str] | None = None,
) -> FavoriteIndex:
    index = FavoriteIndex()
    for entry in _manual_tracks(data):
        index.add(entry, entry_to_track(entry))
    if include_imports:
        for scope, snapshot in _import_snapshots(data):
            if scope == excluding:
                continue
            for entry in snapshot["tracks"]:
                if not isinstance(entry, dict) or not entry.get("key"):
                    continue
                index.add(entry, entry_to_track(entry), scope)
    return index


def is_favorite_track(track_or_key: Any) -> bool:
    """Consulta la marca manual del corazón del reproductor."""
    data = _load_raw()
    if isinstance(track_or_key, str):
        return any(entry["key"] == track_or_key for entry in _manual_tracks(data))
    if track_or_key is None:
        return False
    entry = track_or_key if isinstance(track_or_key, dict) else _manual_entry(track_or_key)
    if not track_favorite_key(entry):
        return False
    return _favorite_index(data, include_imports=False).find(entry_to_track(entry)) is not None


def toggle_favorite_track(track: Any, *, source_path: str | None = None) -> bool:
    """Alterna la marca manual de un ``Track`` o ``PlayableTrack``."""
    entry = _manual_entry(track, source_path)
    key = track_favorite_key(entry)
    if not key:
        return False
    with _LOCK:
        data = _load_raw(strict=True)
        items = _manual_tracks(data)
        existing = _favorite_index(data, include_imports=False).find(entry_to_track(entry))
        if existing is not None:
            removed = {id(item) for item in existing.manual_entries}
            data["tracks"] = [item for item in items if id(item) not in removed]
        else:
            if any(item["key"] == key for item in items):
                key = storage_key(entry_to_track(entry), ("manual", "local"))
            entry.update(key=key, name=entry["name"] or "Sin título", added_at=time.time())
            data["tracks"] = [entry, *items]
        listeners = _save_raw(data)
    _notify_listeners(listeners)
    return existing is None


def list_manual_favorite_tracks() -> list[dict[str, Any]]:
    """Devuelve las marcas manuales persistidas, separadas de las importaciones."""
    return [dict(entry) for entry in _manual_tracks(_load_raw())]


def favorite_track_count() -> int:
    """Evita copiar todas las procedencias al actualizar el contador de Biblioteca."""
    with _LOCK:
        data = _load_raw()
        if _TRACK_VIEW is None or _TRACK_VIEW[0] is not _CACHE:
            _remember_track_view(data)
        return len(_TRACK_VIEW[1])


def list_favorite_tracks() -> list[dict[str, Any]]:
    """Proyecta las grabaciones favoritas con todas sus procedencias importadas."""
    with _LOCK:
        data = _load_raw()
        if _TRACK_VIEW is None or _TRACK_VIEW[0] is not _CACHE:
            _remember_track_view(data)
        view = _TRACK_VIEW[1]
    return [
        dict(entry, provenance=[dict(origin) for origin in entry["provenance"]])
        for entry in view
    ]


def _remember_track_view(data: dict[str, Any]) -> list[dict[str, Any]]:
    global _TRACK_VIEW
    view = [
        dict(
            recording.entry, manual=bool(recording.manual_entries),
            isrc=normalize_isrc(recording.entry.get("isrc")), provenance=recording.provenance,
        )
        for recording in _favorite_index(data).library_recordings()
    ]
    _TRACK_VIEW = (_CACHE, view)
    return view


def favorite_tracks_for_exclusion() -> list[Track]:
    """Todas las identidades originales, incluso si Biblioteca agrupó varias."""
    data = _load_raw()
    tracks = [entry_to_track(entry) for entry in _manual_tracks(data)]
    for _, snapshot in _import_snapshots(data):
        tracks.extend(entry_to_track(entry) for entry in snapshot["tracks"]
                      if isinstance(entry, dict) and entry.get("key"))
    return tracks


def favorite_tracks_for_flow() -> list[Track]:
    """Devuelve favoritos elegibles para el perfil musical."""
    tracks = [entry_to_track(item.entry) for item in _favorite_index(_load_raw(), for_flow=True).recordings]
    projected = [(recording_ref(track), track) for track in tracks]
    counts = Counter(ref for ref, _ in projected)
    return [track for ref, track in projected if counts[ref] == 1]


def list_favorite_imports() -> list[tuple[str, str]]:
    return [scope for scope, _ in _import_snapshots(_load_raw())]


def _plan_import(data: dict[str, Any], scope: tuple[str, str], tracks: Iterable[Track]):
    previous = dict(_import_snapshots(data)).get(scope)
    previous_refs: set[tuple[str, ...]] = set()
    previous_index = FavoriteIndex()
    if previous:
        for entry in previous["tracks"]:
            if isinstance(entry, dict):
                track = entry_to_track(entry)
                previous_refs.add(exact_ref(track, scope))
                previous_index.add(entry, track, scope)
    index = _favorite_index(data, excluding=scope)
    refs: set[tuple[str, ...]] = set()
    entries: list[dict[str, Any]] = []
    added = already_present = skipped = conflicts = 0
    for track in tracks:
        parsed = import_entry(track, scope)
        if parsed is None:
            skipped += 1
            continue
        entry, clean, ref = parsed
        if ref in refs:
            already_present += 1
            continue
        refs.add(ref)
        entries.append(entry)
        is_new, conflict = index.add(entry, clean, scope)
        newly_added = is_new and ref not in previous_refs and previous_index.find(clean, scope) is None
        added += newly_added
        already_present += not newly_added
        conflicts += conflict and newly_added
    if previous is not None and skipped and not entries:
        return FavoriteImportSummary(skipped=skipped), previous, previous
    summary = FavoriteImportSummary(added, already_present, skipped, conflicts, len(previous_refs - refs))
    snapshot = {"source": scope[0], "account_ref": scope[1], "tracks": entries}
    return summary, previous, snapshot


def preview_favorite_import(source: str, account_ref: str, tracks: Iterable[Track]) -> FavoriteImportSummary:
    """Calcula el efecto local de reemplazar el snapshot completo."""
    scope = opaque_ref(source), opaque_ref(account_ref)
    summary, _, _ = _plan_import(_load_raw(repair=False), scope, tracks)
    return summary


def _notify_import(
    listeners: list[Callable[[], None]],
    notify_on: Callable[[Callable[[], None]], None] | None,
) -> None:
    if listeners:
        if notify_on is None:
            _notify_listeners(listeners)
        else:
            notify_on(lambda: _notify_listeners(listeners))


def apply_favorite_import(
    source: str, account_ref: str, tracks: Iterable[Track], *,
    notify_on: Callable[[Callable[[], None]], None] | None = None,
) -> FavoriteImportSummary:
    """Reemplaza el snapshot de la fuente y cuenta en una escritura atómica."""
    scope = opaque_ref(source), opaque_ref(account_ref)
    listeners = []
    with _LOCK:
        data = _load_raw(strict=True)
        summary, previous, snapshot = _plan_import(data, scope, tracks)
        if previous is None and snapshot["tracks"]:
            data["track_imports"].append(snapshot)
            listeners = _save_raw(data)
        elif previous is not None and previous != snapshot:
            if snapshot["tracks"]:
                data["track_imports"][data["track_imports"].index(previous)] = snapshot
            else:
                data["track_imports"].remove(previous)
            listeners = _save_raw(data)
        if listeners:
            _remember_track_view(data)
    _notify_import(listeners, notify_on)
    return summary


def revoke_favorite_import(
    source: str, account_ref: str, *,
    notify_on: Callable[[Callable[[], None]], None] | None = None,
) -> int:
    """Retira las referencias importadas para una sola fuente y cuenta."""
    scope = opaque_ref(source), opaque_ref(account_ref)
    with _LOCK:
        data = _load_raw(strict=True)
        previous = dict(_import_snapshots(data)).get(scope)
        if previous is None:
            return 0
        data["track_imports"].remove(previous)
        listeners = _save_raw(data)
        if listeners:
            _remember_track_view(data)
    _notify_import(listeners, notify_on)
    return len(previous["tracks"])
