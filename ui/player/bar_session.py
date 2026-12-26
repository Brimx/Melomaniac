"""ui/player/bar_session.py — Persistencia y restauración de la última reproducción."""

from __future__ import annotations

import asyncio
import os

import flet_audio as fta

from core.playback import PlayableTrack, build_playable_track
from services import settings_store

_MAX_PERSISTED_QUEUE = 2000


def _persist_playback_state(bar, *, sync: bool = False) -> None:
    if not bool(getattr(settings_store, "get_resume_on_open", lambda: True)()):
        return
    cur = bar.queue.current
    if cur is None:
        return
    cur_item = bar._serialize_playback_item(cur)
    if cur_item is None:
        return
    cur_is_stream = bool(getattr(cur, "is_stream", False))
    abs_path = "" if cur_is_stream else os.path.abspath(cur.path)

    ordered = bar.queue.ordered_tracks()[:_MAX_PERSISTED_QUEUE]
    snapshot_items: list[tuple[bool, PlayableTrack]] = [(it is cur, it) for it in ordered]

    pos_ms = max(0, int(bar._position_ms))
    setter = getattr(settings_store, "set_last_playback", None)
    if not callable(setter):
        return

    src_pl = getattr(bar, "_source_playlist", None)
    pl_payload = None
    if src_pl is not None:
        pl_id = str(getattr(src_pl, "id", "") or "").strip()
        pl_plat = str(getattr(src_pl, "platform", "") or "").strip()
        pl_name = str(getattr(src_pl, "name", "") or "").strip()
        if pl_id and pl_plat:
            pl_payload = {"platform": pl_plat, "id": pl_id, "name": pl_name}

    bar._persist_seq += 1
    seq = bar._persist_seq

    def _write() -> None:
        with bar._persist_lock:
            if seq < bar._persist_seq:
                return
            if not cur_is_stream and not os.path.isfile(abs_path):
                return
            raw_items: list[tuple[bool, dict]] = []
            for is_cur, it in snapshot_items:
                serialized = bar._serialize_playback_item(it)
                if serialized is not None:
                    raw_items.append((is_cur, serialized))
            if not any(is_cur for is_cur, _ in raw_items):
                raw_items.insert(0, (True, cur_item))
            valid_items: list[dict] = []
            q_paths: list[str] = []
            cur_index = 0
            for is_cur, entry in raw_items:
                if entry.get("kind") == "local":
                    p = str(entry.get("path") or "")
                    if not p or not os.path.isfile(p):
                        continue
                    q_paths.append(p)
                if is_cur:
                    cur_index = len(valid_items)
                valid_items.append(entry)
            if not valid_items:
                return
            if seq < bar._persist_seq:
                return
            try:
                setter({
                    "path": abs_path,
                    "position_ms": pos_ms,
                    "queue_paths": q_paths,
                    "current": cur_item,
                    "queue_items": valid_items,
                    "current_index": cur_index,
                    "source_playlist": pl_payload,
                })
            except Exception:
                pass

    if sync:
        _write()
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _write()
        return

    if bar._persist_task is not None and not bar._persist_task.done():
        bar._persist_task.cancel()

    async def _run_bg() -> None:
        try:
            await asyncio.to_thread(_write)
        except asyncio.CancelledError:
            return

    bar._persist_task = bar._track_task(loop.create_task(_run_bg()))


def restore_last_playback(bar) -> bool:
    """Restaura la última pista, cola y posición en pausa si ``resume_on_open`` está activo."""
    if not bool(getattr(settings_store, "get_resume_on_open", lambda: True)()):
        return False
    getter = getattr(settings_store, "get_last_playback", None)
    saved = getter() if callable(getter) else {}
    if not isinstance(saved, dict):
        return False
    try:
        raw_pos = saved.get("position_ms") or 0
        pos_ms = 0 if isinstance(raw_pos, bool) else max(0, int(raw_pos))
    except (TypeError, ValueError):
        pos_ms = 0

    playables: list[PlayableTrack] = []
    start_idx = 0
    raw_items = saved.get("queue_items")
    raw_current = saved.get("current")
    if isinstance(raw_items, list) or isinstance(raw_current, dict):
        try:
            raw_idx = saved.get("current_index")
            want_idx = None if raw_idx is None or isinstance(raw_idx, bool) else int(raw_idx)
        except (TypeError, ValueError):
            want_idx = None
        idx_map: dict[int, int] = {}
        for orig_i, entry in enumerate(raw_items or []):
            pt = bar._deserialize_playback_item(entry)
            if pt is not None:
                idx_map[orig_i] = len(playables)
                playables.append(pt)
        if want_idx is not None and want_idx in idx_map:
            start_idx = idx_map[want_idx]
        elif not playables and isinstance(raw_current, dict):
            pt = bar._deserialize_playback_item(raw_current)
            if pt is not None:
                playables = [pt]
                start_idx = 0
        elif playables and isinstance(raw_current, dict):
            cur_id = str(raw_current.get("id") or "")
            cur_path = os.path.abspath(str(raw_current.get("path") or "")) if raw_current.get("path") else ""
            for i, pt in enumerate(playables):
                if cur_path and not pt.is_stream and os.path.abspath(pt.path) == cur_path:
                    start_idx = i
                    break
                if cur_id and pt.is_stream and pt.track.id == cur_id:
                    start_idx = i
                    break
    else:
        last_path = str(saved.get("path") or "")
        if not last_path or not os.path.isfile(last_path):
            return False
        abs_last = os.path.abspath(last_path)
        raw_q = saved.get("queue_paths")
        raw_paths = raw_q if isinstance(raw_q, list) and raw_q else [abs_last]
        for p in raw_paths:
            if not isinstance(p, (str, os.PathLike)):
                continue
            p_str = str(p)
            if not p_str or not os.path.isfile(p_str):
                continue
            pt = build_playable_track(p_str)
            if pt is not None:
                if os.path.abspath(pt.path) == abs_last:
                    start_idx = len(playables)
                playables.append(pt)
        if not playables:
            pt = build_playable_track(abs_last)
            if pt is None:
                return False
            playables = [pt]
            start_idx = 0

    if not playables:
        return False
    raw_pl = saved.get("source_playlist")
    if isinstance(raw_pl, dict) and raw_pl.get("id") and raw_pl.get("platform"):
        try:
            from core.library_models import PlaylistSummary

            bar._source_playlist = PlaylistSummary(
                platform=str(raw_pl["platform"]),
                id=str(raw_pl["id"]),
                name=str(raw_pl.get("name") or ""),
            )
        except Exception:
            from types import SimpleNamespace

            bar._source_playlist = SimpleNamespace(
                platform=str(raw_pl["platform"]),
                id=str(raw_pl["id"]),
                name=str(raw_pl.get("name") or ""),
            )
    bar.queue.set_tracks(playables, start_index=start_idx)
    cur = bar.queue.current
    if cur is None:
        return False
    dur_ms = max(0, int(cur.duration_ms or 0))
    if dur_ms > 0:
        pos_ms = min(pos_ms, max(0, dur_ms - 1000))
    bar._position_ms = pos_ms
    bar._pending_seek_ms = pos_ms
    bar._duration_ms = dur_ms
    bar._crossfade_triggered = False
    bar._backend_loaded_src: str | None = None
    bar._audio_state = fta.AudioState.PAUSED
    bar._ensure_audio(None if cur.is_stream else os.path.abspath(cur.path))
    bar._sync_ui()
    bar._notify_listeners()
    # Precargar en segundo plano la pista restaurada (si es remota/stream) y las
    # próximas en cola para que al pulsar Reproducir arranque de inmediato.
    if cur.is_stream and cur.is_stream_expired():
        bar._schedule_stream_prefetch(delay_s=0.35, include_current=True)
    else:
        bar._schedule_stream_prefetch()
    return True
