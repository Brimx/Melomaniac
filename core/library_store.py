"""
core/library_store.py — Persistencia atómica de metadatos Biblioteca
Solo metadatos de playlists, nunca tracks. Atomic tmp+os.replace, JSON corrupto -> vacío sin crash.
"""

from __future__ import annotations

import json
from threading import RLock
from typing import Dict

from core.config import PLATFORM_ORDER
from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
from services.authentication import CONFIG_DIR, ensure_config_dir, write_credential_bytes

LIBRARY_JSON = CONFIG_DIR / "library_playlists.json"
VERSION = 2
_lock = RLock()


def _summary_to_dict(s: PlaylistSummary) -> dict:
    return {
        "platform": s.platform,
        "id": s.id,
        "name": s.name,
        "description": s.description or "",
        "track_count": int(s.track_count) if s.track_count is not None else None,
        "cover_urls": list(s.cover_urls or []),
        "external_url": s.external_url or "",
        "synced_at": s.synced_at or "",
        "total_duration_ms": int(getattr(s, "total_duration_ms", 0) or 0),
        "is_owned": s.is_owned,
        "profile_kind": s.profile_kind,
    }


def _safe_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (TypeError, ValueError):
        return default


def _summary_from_dict(d: dict, platform_fallback: str = "") -> PlaylistSummary:
    raw_tc = d.get("track_count")
    if raw_tc is not None:
        track_count: int | None = _safe_int(raw_tc, 0)
    else:
        track_count = None if "track_count" in d else 0
    return PlaylistSummary(
        platform=d.get("platform") or platform_fallback,
        id=str(d.get("id") or ""),
        name=str(d.get("name") or "Playlist"),
        description=str(d.get("description") or ""),
        track_count=track_count,
        cover_urls=list(d.get("cover_urls") or ([d["cover_url"]] if d.get("cover_url") else [])),
        external_url=str(d.get("external_url") or d.get("url") or ""),
        synced_at=str(d.get("synced_at") or ""),
        total_duration_ms=max(0, _safe_int(d.get("total_duration_ms") or 0, 0)),
        is_owned=d.get("is_owned") if isinstance(d.get("is_owned"), bool) else None,
        profile_kind=str(d.get("profile_kind") or ""),
    )


def _read_index() -> dict:
    try:
        raw = json.loads(LIBRARY_JSON.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_snapshot(platform: str, entry: dict) -> LibrarySnapshot:
    items = entry.get("items")
    synced_at = str(entry.get("synced_at") or "")
    account_ref = str(entry.get("account_ref") or "")
    snapshot = LibrarySnapshot(
        platform=platform,
        synced_at=synced_at,
        items=[_summary_from_dict(it, platform) for it in items
               if isinstance(it, dict) and it.get("id")] if isinstance(items, list) else [],
        state=LibraryLoadState.READY if synced_at or items else LibraryLoadState.IDLE,
        account_ref=account_ref,
    )
    for item in snapshot.items:
        item.account_ref = account_ref
    return snapshot


def load_library_account(platform: str, account_ref: str) -> LibrarySnapshot:
    raw = _read_index()
    accounts = raw.get("accounts")
    sources = accounts.get(platform) if isinstance(accounts, dict) else None
    entry = sources.get(account_ref) if isinstance(sources, dict) else None
    return _read_snapshot(platform, entry) if isinstance(entry, dict) else LibrarySnapshot(
        platform=platform, account_ref=account_ref,
    )


def load_library() -> Dict[str, LibrarySnapshot]:
    """Carga desde disco. JSON inexistente/corrupto -> snapshots vacíos IDLE."""
    snapshots: Dict[str, LibrarySnapshot] = {
        p: LibrarySnapshot(platform=p) for p in PLATFORM_ORDER
    }
    sources = _read_index().get("sources")
    if not isinstance(sources, dict):
        return snapshots
    for platform, entry in sources.items():
        if platform not in snapshots or not isinstance(entry, dict):
            continue
        snapshots[platform] = _read_snapshot(platform, entry)
    return snapshots


def save_library(snapshots: Dict[str, LibrarySnapshot], *, activate: bool = True) -> None:
    """Persistencia atómica versionada."""
    with _lock:
        raw = _read_index()
        sources = raw.get("sources") if isinstance(raw.get("sources"), dict) else {}
        accounts = raw.get("accounts") if isinstance(raw.get("accounts"), dict) else {}
        for platform, snap in snapshots.items():
            if platform not in PLATFORM_ORDER:
                continue
            entry = {
                "synced_at": snap.synced_at or "",
                "items": [_summary_to_dict(s) for s in snap.items],
                "account_ref": snap.account_ref,
            }
            active = sources.get(platform)
            if activate or (isinstance(active, dict) and active.get("account_ref") == snap.account_ref):
                sources[platform] = entry
            if snap.account_ref:
                if not isinstance(accounts.get(platform), dict):
                    accounts[platform] = {}
                accounts[platform][snap.account_ref] = entry
        payload = {"version": VERSION, "sources": sources, "accounts": accounts}
        try:
            ensure_config_dir()
            write_credential_bytes(LIBRARY_JSON, json.dumps(payload, ensure_ascii=False).encode())
        except OSError:
            pass


def clear_library_platform(platform: str) -> None:
    """Elimina del índice en disco el snapshot remoto de ``platform``."""
    if platform not in PLATFORM_ORDER:
        return
    with _lock:
        raw = _read_index()
        sources = raw.get("sources") if isinstance(raw.get("sources"), dict) else {}
        accounts = raw.get("accounts") if isinstance(raw.get("accounts"), dict) else {}
        removed = False
        if platform in sources:
            sources.pop(platform, None)
            removed = True
        if platform in accounts:
            accounts.pop(platform, None)
            removed = True
        if not removed:
            return
        payload = {"version": VERSION, "sources": sources, "accounts": accounts}
        try:
            ensure_config_dir()
            write_credential_bytes(LIBRARY_JSON, json.dumps(payload, ensure_ascii=False).encode())
        except OSError:
            pass
