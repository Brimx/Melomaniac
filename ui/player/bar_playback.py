"""ui/player/bar_playback.py — Carga de pistas, streaming, precarga y fundidos."""

from __future__ import annotations

import asyncio
import os
from dataclasses import replace

import flet as ft
import flet_audio as fta

from core.i18n import t
from core.models import Track
from core.playback import (
    PlayableTrack,
    RepeatMode,
    build_pending_stream_track,
    build_playable_for_track,
    build_playable_track,
    build_stream_playable_track,
)
from services import settings_store
from services.audio_extensions import report_stream_failure, resolve_stream_with_extensions
from ui.components.widgets import notify, safe_update


def resolve_stream_info(*args, **kwargs):
    from engine.download_search import resolve_stream_info as _impl

    return _impl(*args, **kwargs)


def invalidate_stream_cache(*args, **kwargs):
    from engine.download_search import invalidate_stream_cache as _impl

    return _impl(*args, **kwargs)


def search_playback_candidates(*args, **kwargs):
    from engine.download_search import search_playback_candidates as _impl

    return _impl(*args, **kwargs)

_STREAM_PREFETCH_AHEAD = 4
_STREAM_PREFETCH_CONCURRENCY = 2
_STREAM_PREFETCH_DELAY_S = 0.35


def _to_ms(value) -> int:
    """Normaliza ``int | float | ft.Duration`` a milisegundos enteros."""
    if value is None:
        return 0
    in_ms = getattr(value, "in_milliseconds", None)
    if in_ms is not None:
        try:
            return max(0, int(in_ms))
        except (TypeError, ValueError):
            return 0
    total_sec = getattr(value, "total_seconds", None)
    if callable(total_sec):
        try:
            return max(0, int(total_sec() * 1000))
        except Exception:
            return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _header_options(bar) -> dict:
    """Sin soporte de cabeceras en el backend, las extensiones que las exijan se saltan."""
    if getattr(getattr(bar, "audio", None), "supports_http_headers", False) is True:
        return {}
    return {"allow_headers": False}


def play_stream(
    bar,
    stream_url: str,
    track: Track,
    info: dict | None = None,
    *,
    enqueue_only: bool = False,
) -> bool:
    """Reproduce o encola una pista remota por streaming sin descargar."""
    playable = build_stream_playable_track(stream_url, track, info)
    if playable is None:
        notify(bar._page_ref, t("player.bar.stream_invalid_url"), kind="error")
        return False
    was_empty = bar.queue.current is None
    bar.queue.enqueue(playable, play_now=(not enqueue_only) or was_empty)
    if not enqueue_only or was_empty:
        bar._load_and_play_current()
    else:
        bar._sync_ui()
        bar._notify_listeners()
    return True


async def _open_playback_review(bar, track: Track, reason: str = "") -> Track | None:
    """Abre búsqueda manual de candidatos cuando el matching no es seguro."""
    from ui.components.widgets import (
        app_dialog, close_dialog, dialog_action, show_dialog,
    )
    from ui.dialogs.recovery_panel import (
        AlternativeSearchPanel, RecoveryCandidate, default_search_query,
    )
    from ui.theme.icons import PIcons

    mini = getattr(bar, "_mini_view", None)
    # El diálogo no cabe en el mini: espera a que el usuario vuelva a la app.
    if mini is not None and not await mini.ask_review():
        return None

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[Track | None] = loop.create_future()
    panel_ref: dict[str, AlternativeSearchPanel] = {}
    dlg_ref: dict[str, ft.AlertDialog] = {}

    def _finish(value: Track | None) -> None:
        if not fut.done():
            fut.set_result(value)

    async def _search(query: str):
        raw = await asyncio.to_thread(search_playback_candidates, query, 15)
        return [bar._track_from_review_candidate(entry) for entry in raw]

    def _pick(candidate: RecoveryCandidate) -> None:
        _finish(candidate.track)
        panel = panel_ref.get("panel")
        if panel is not None:
            panel.close()
        close_dialog(bar._page_ref, dlg_ref.get("dlg"))

    def _close(_event=None) -> None:
        _finish(None)
        panel = panel_ref.get("panel")
        if panel is not None:
            panel.close()
        close_dialog(bar._page_ref, dlg_ref.get("dlg"))

    panel = AlternativeSearchPanel(
        bar._page_ref,
        track,
        reason=reason,
        search_fn=_search,
        on_select=_pick,
        action_label=t("player.bar.review_play"),
        action_icon=PIcons.PLAY,
        initial_query=default_search_query(track.name, track.artist),
    )
    panel_ref["panel"] = panel
    dlg = app_dialog(
        t("player.bar.review_title"),
        panel,
        [dialog_action(t("dialogs.common.close"), _close, kind="muted")],
        width=560,
        icon=PIcons.MAGNIFYING_GLASS,
        scrollable=True,
        page=bar._page_ref,
    )
    dlg_ref["dlg"] = dlg
    dlg.on_dismiss = lambda _event: _finish(None)
    show_dialog(bar._page_ref, dlg)
    run_task = getattr(bar._page_ref, "run_task", None)
    if callable(run_task):
        try:
            run_task(panel.run_search)
        except Exception:
            pass
    else:
        bar._spawn_ui_task(panel.run_search())
    try:
        selected = await fut
        if selected is not None and track.img_url:
            # Es la misma canción de la cola: conserva su carátula de álbum.
            selected = replace(selected, img_url=track.img_url, album=selected.album or track.album)
        return selected
    finally:
        panel.close()
        close_dialog(bar._page_ref, dlg)


async def play_remote_track(bar, track: Track) -> bool:
    """Resuelve con yt-dlp el stream de ``track`` sin descargar y lo reproduce."""
    if not bool(getattr(settings_store, "get_stream_without_download", lambda: True)()):
        notify(bar._page_ref, t("player.bar.stream_disabled_warn"), kind="warn")
        return False
    bar._reset_radio_context()
    bar._stream_req_seq += 1
    req_seq = bar._stream_req_seq
    quality = bar._active_stream_quality()
    info = await asyncio.to_thread(
        resolve_stream_with_extensions,
        track,
        quality=quality,
        fallback_resolver=resolve_stream_info,
        **_header_options(bar),
    )
    if bar._disposed or req_seq != bar._stream_req_seq:
        return False
    url = str(info.get("url") or "")
    if not url:
        if info.get("needs_review"):
            selected = await bar._open_playback_review(
                track, t("player.bar.stream_review_reason"),
            )
            if bar._disposed or req_seq != bar._stream_req_seq:
                return False
            if selected is not None:
                return await bar.play_remote_track(selected)
        err = t(str(info.get("error") or "player.bar.stream_resolve_failed"))
        notify(bar._page_ref, err, kind="error")
        return False
    return bar.play_stream(url, track, info)


def play_file(bar, path: str, track: Track | None = None) -> bool:
    playable = build_playable_track(path, track)
    if playable is None:
        notify(bar._page_ref, t("player.bar.file_unavailable"), kind="error")
        return False
    bar.queue.enqueue(playable, play_now=True)
    bar._load_and_play_current()
    return True


def enqueue_file(bar, path: str, track: Track | None = None, *, play_now: bool = False) -> bool:
    playable = build_playable_track(path, track)
    if playable is None:
        notify(bar._page_ref, t("player.bar.file_unavailable"), kind="error")
        return False
    was_empty = bar.queue.current is None
    bar.queue.enqueue(playable, play_now=play_now or was_empty)
    if play_now or was_empty:
        bar._load_and_play_current()
    else:
        bar._sync_ui()
        bar._notify_listeners()
    return True


def play_files(
    bar,
    items: list[tuple[str, Track | None]] | list[str],
    *,
    start_index: int = 0,
) -> int:
    playables: list[PlayableTrack] = []
    for idx, entry in enumerate(items):
        if isinstance(entry, tuple):
            p, tr = entry
        else:
            p, tr = str(entry), None
        pt = build_playable_track(p, tr, probe_file=(idx == start_index))
        if pt is not None:
            playables.append(pt)
    if not playables:
        notify(bar._page_ref, t("player.bar.no_playable_local_files"), kind="error")
        return 0
    bar._reset_radio_context()
    bar.queue.set_tracks(playables, start_index=start_index)
    bar._load_and_play_current()
    return len(playables)


def play_tracks(
    bar,
    tracks: list[Track],
    *,
    start_index: int = 0,
    include_remote: bool | None = None,
    shuffle: bool = False,
    autoplay: bool | None = None,
) -> int:
    """Encola la playlist completa: archivos locales y pistas remotas por streaming.

    Las pistas sin archivo entran como pendientes y se resuelven con yt-dlp
    cuando les toca sonar. ``start_index`` se interpreta sobre ``tracks``
    cuando no se solicita barajar el contexto completo.
    """
    if include_remote is None:
        include_remote = bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
    playables: list[PlayableTrack] = []
    start_pos = 0
    for idx, tr in enumerate(tracks):
        pt = build_playable_for_track(
            tr,
            include_remote=include_remote,
            probe_file=(not shuffle and idx == start_index),
        )
        if pt is None:
            continue
        if idx <= start_index:
            start_pos = len(playables)
        playables.append(pt)
    if not playables:
        notify(bar._page_ref, t("player.bar.no_playable_tracks"), kind="error")
        return 0
    bar._reset_radio_context()
    bar._context_autoplay = autoplay
    if shuffle:
        current = bar.queue.shuffle_from_context(playables, smart=settings_store.get_smart_shuffle())
        if current is not None and not current.is_stream:
            probed = build_playable_track(current.path, current.track)
            if probed is not None:
                bar.queue.tracks[bar.queue.order[bar.queue.pos]] = probed
        try:
            settings_store.set_shuffle(True)
        except OSError as exc:
            bar._log(f"[AUDIO] No se pudo guardar el ajuste de Aleatorio: {exc}")
    else:
        bar.queue.set_tracks(playables, start_index=start_pos)
    bar._load_and_play_current()
    return len(playables)


def enqueue_track(bar, track: Track, *, include_remote: bool | None = None) -> bool:
    """Añade ``track`` (local o streaming pendiente) al bloque encolado tras la actual."""
    if include_remote is None:
        include_remote = bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
    playable = build_playable_for_track(track, include_remote=include_remote)
    if playable is None:
        notify(bar._page_ref, t("player.bar.track_unavailable"), kind="error")
        return False
    was_empty = bar.queue.current is None
    bar.queue.enqueue(playable, play_now=was_empty)
    if was_empty:
        bar._load_and_play_current()
    else:
        bar._sync_ui()
        bar._notify_listeners()
        bar._schedule_stream_prefetch()
    return True


def play_next(bar, track: Track, *, include_remote: bool | None = None) -> bool:
    """Inserta ``track`` (local o streaming) como siguiente pista en la cola."""
    if include_remote is None:
        include_remote = bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
    playable = build_playable_for_track(track, include_remote=include_remote)
    if playable is None:
        notify(bar._page_ref, t("player.bar.track_unavailable"), kind="error")
        return False
    was_empty = bar.queue.current is None
    if was_empty:
        bar.queue.enqueue(playable, play_now=True)
        bar._load_and_play_current()
    else:
        bar.queue.insert_next(playable)
        bar._sync_ui()
        bar._notify_listeners()
        bar._schedule_stream_prefetch()
    return True


def _cancel_fade(bar) -> None:
    task = getattr(bar, "_fade_task", None)
    if task is not None and not task.done():
        task.cancel()
    bar._fade_task = None
    if bar._crossfade_triggered and bar._xfade_audio is not None and not bar._disposed:
        bar._schedule_audio(bar._xfade_audio.pause)
    bar._crossfade_triggered = False


def _start_fade_in(bar, audio: fta.Audio, duration_s: float) -> None:
    bar._cancel_fade()
    steps = 20
    step_s = max(0.02, float(duration_s) / steps)

    async def _fade() -> None:
        try:
            for i in range(1, steps + 1):
                await asyncio.sleep(step_s)
                if bar._disposed or bar.audio is not audio or bar._audio_state != fta.AudioState.PLAYING:
                    return
                target = 0.0 if bar._muted else bar._volume
                audio.volume = round(target * (i / steps), 4)
                try:
                    audio.update()
                except Exception:
                    return
        except asyncio.CancelledError:
            return

    bar._fade_task = bar._spawn_ui_task(_fade())


def _start_fade_out_pause(bar, audio: fta.Audio, duration_s: float) -> None:
    bar._cancel_fade()
    steps = 12
    fade_len = min(0.45, max(0.12, float(duration_s) * 0.35))
    step_s = fade_len / steps
    start_vol = float(getattr(audio, "volume", bar._volume) or 0.0)

    async def _fade_out() -> None:
        try:
            for i in range(1, steps + 1):
                await asyncio.sleep(step_s)
                if bar._disposed or bar._audio_state != fta.AudioState.PAUSED:
                    return
                audio.volume = round(max(0.0, start_vol * (1.0 - (i / steps))), 4)
                try:
                    audio.update()
                except Exception:
                    break
            bar._schedule_audio(audio.pause)
            audio.volume = 0.0 if bar._muted else bar._volume
            try:
                audio.update()
            except Exception:
                pass
        except asyncio.CancelledError:
            return

    bar._fade_task = bar._spawn_ui_task(_fade_out())


def _begin_crossfade_to_next(bar, fade_s: int) -> bool:
    """Crossfade real entre el deck activo y el siguiente tema en la cola."""
    if bar._disposed or fade_s <= 0 or bar.audio is None or not bar.queue.has_next():
        return False
    if not getattr(bar.audio, "supports_crossfade", True):
        return False
    nxt_peek = bar.queue.peek_next()
    if nxt_peek is None or (nxt_peek.is_stream and nxt_peek.is_stream_expired()):
        return False
    if not bar._playable_src(nxt_peek):
        return False
    nxt = bar.queue.next()
    if nxt is None:
        bar._stop_playback()
        return True
    next_src = bar._playable_src(nxt)
    if not next_src:
        bar._load_and_play_current()
        return True

    bar._cancel_fade()
    bar._on_new_playback()
    bar._stream_req_seq += 1
    bar._crossfade_triggered = True
    bar._expected_playing_stream = nxt if nxt.is_stream else None
    outgoing = bar.audio
    incoming = bar._ensure_xfade_audio()
    bar.audio = incoming
    bar._xfade_audio = outgoing
    if bar.listening:
        bar.listening.finish("replaced")
        bar.listening.begin(nxt.track)

    bar._pending_seek_ms = None
    bar._position_ms = 0
    bar._duration_ms = max(0, int(nxt.duration_ms or 0))
    incoming.src = next_src
    if getattr(incoming, "supports_http_headers", False) is True:
        incoming.http_headers = dict(nxt.http_headers)
    incoming.volume = 0.0
    incoming.release_mode = fta.ReleaseMode.STOP
    try:
        incoming.update()
    except Exception as exc:  # noqa: BLE001
        bar._log(f"[AUDIO] No se pudo preparar crossfade: {exc}")

    bar._audio_state = fta.AudioState.PLAYING
    bar._schedule_audio(incoming.play, 0)

    steps = 20
    step_s = max(0.03, float(fade_s) / steps)
    out_start = float(getattr(outgoing, "volume", 0.0) or 0.0)

    async def _xfade() -> None:
        try:
            for i in range(1, steps + 1):
                await asyncio.sleep(step_s)
                if bar._disposed or bar.audio is not incoming:
                    return
                frac = i / steps
                target = 0.0 if bar._muted else bar._volume
                outgoing.volume = round(max(0.0, out_start * (1.0 - frac)), 4)
                incoming.volume = round(target * frac, 4)
                try:
                    outgoing.update()
                    incoming.update()
                except Exception:
                    break
        except asyncio.CancelledError:
            return
        finally:
            if not bar._disposed and bar.audio is not outgoing:
                bar._schedule_audio(outgoing.pause)
            if bar._fade_task is asyncio.current_task():
                bar._crossfade_triggered = False

    bar._fade_task = bar._spawn_ui_task(_xfade())
    bar._ensure_ticker()
    bar._sync_ui()
    bar._notify_listeners()
    bar._notify_mpris_playing(nxt)
    bar._persist_playback_state()
    bar._schedule_stream_prefetch()
    bar._radio_track_started(nxt)
    return True


def _skip_unresolvable(bar, message: str) -> None:
    """Una pista remota no se pudo resolver: avisa y salta a la siguiente de la cola.

    Acota los saltos consecutivos a 4 pistas para evitar congelar la UI
    iterando toda una playlist larga cuando falla la red o yt-dlp.
    """
    notify(bar._page_ref, message, kind="error")
    bar._stream_fail_streak += 1
    max_streak = min(4, max(1, len(bar.queue.order)))
    if (
        bar._stream_fail_streak >= max_streak
        or getattr(bar, "_resolve_paused", False)  # pidió pausa: la siguiente no debe sonar
        or bar.queue.repeat == RepeatMode.ONE
        or bar.queue.next() is None
    ):
        if bar._stream_fail_streak >= max_streak and len(bar.queue.order) > max_streak:
            notify(
                bar._page_ref,
                t("player.notify.stopped_consecutive_errors"),
                kind="warn",
            )
        bar._stream_fail_streak = 0
        bar._stop_playback()
        return
    try:
        asyncio.get_running_loop().call_soon(bar._load_and_play_current)
    except RuntimeError:
        bar._load_and_play_current()


def _spawn_stream_refresh(bar, item: PlayableTrack, **kwargs) -> None:
    """Lanza la resolución de ``item`` y la marca como vigente para play/pausa."""
    bar._resolving_seq = bar._stream_req_seq
    bar._spawn_ui_task(bar._refresh_stream_and_play(item, bar._stream_req_seq, **kwargs))


async def _refresh_stream_and_play(
    bar,
    item: PlayableTrack,
    req_seq: int,
    **kwargs,
) -> None:
    try:
        await _resolve_and_play(bar, item, req_seq, **kwargs)
    finally:
        # También si el resolutor falla: play/pausa debe poder reintentar.
        if getattr(bar, "_resolving_seq", None) == req_seq:
            bar._resolving_seq = None


async def _resolve_and_play(
    bar,
    item: PlayableTrack,
    req_seq: int,
    *,
    seek_ms: int = 0,
    is_retry: bool = False,
    extension_failed: bool = False,
) -> None:
    """``extension_failed``: el stream no sonó; si venía de una extensión, ir a YouTube.

    Un ``is_retry`` por URL caducada sí puede volver a usar la extensión.
    """
    if is_retry:
        invalidate_stream_cache(item.track)
    skip = extension_failed and bool(item.extension_id)
    if skip:
        report_stream_failure(item.extension_id, item.track)
    quality = bar._active_stream_quality()
    info = await asyncio.to_thread(
        resolve_stream_with_extensions,
        item.track,
        quality=quality,
        fallback_resolver=resolve_stream_info,
        **_header_options(bar),
        **({"use_extensions": False} if skip else {}),
    )
    if bar._disposed or req_seq != bar._stream_req_seq or bar.queue.current is not item:
        return
    url = str(info.get("url") or "")
    if not url:
        if info.get("needs_review"):
            selected = await bar._open_playback_review(
                item.track, t("player.bar.stream_review_reason"),
            )
            if (
                bar._disposed
                or req_seq != bar._stream_req_seq
                or bar.queue.current is not item
            ):
                return
            if selected is not None:
                replacement = build_pending_stream_track(selected)
                if item.queued_by_user:
                    replacement = replace(replacement, queued_by_user=True)
                idx = bar.queue._find_track_index(item)
                if idx >= 0:
                    bar.queue.tracks[idx] = replacement
                bar._load_and_play_current(seek_ms=seek_ms, _same_track=True)
                return
        err = t(str(info.get("error") or "player.bar.stream_resolve_failed"))
        bar._skip_unresolvable(f"{item.track.name}: {err}")
        return
    fresh = build_stream_playable_track(url, item.track, info)
    if fresh is None:
        bar._skip_unresolvable(f"{item.track.name}: {t('player.bar.stream_invalid_url')}")
        return
    idx = bar.queue._find_track_index(item)
    if idx >= 0:
        bar.queue.tracks[idx] = fresh
    if getattr(bar, "_resolve_paused", False):
        _hold_resolved_paused(bar, fresh, seek_ms)
        return
    bar._load_and_play_current(seek_ms=seek_ms, _is_retry=is_retry, _same_track=True)


def _hold_resolved_paused(bar, item: PlayableTrack, seek_ms: int) -> None:
    """Deja la pista resuelta en pausa sin cargarla; Reproducir la carga como al restaurar."""
    dur_ms = max(0, int(item.duration_ms or 0))
    pos_ms = max(0, int(seek_ms or 0))
    if dur_ms > 0:
        pos_ms = min(pos_ms, max(0, dur_ms - 1000))
    bar._resolve_paused = False
    bar._resolving_seq = None
    bar._position_ms = pos_ms
    bar._pending_seek_ms = pos_ms
    bar._duration_ms = dur_ms
    bar._backend_loaded_src = None
    bar._audio_state = fta.AudioState.PAUSED
    bar._stop_ticker()
    bar._discord.end_transition()
    bar._sync_ui()
    bar._notify_listeners()
    bar._notify_mpris_playing(item)
    bar._persist_playback_state()
    bar._schedule_stream_prefetch()


def _cancel_stream_prefetch(bar) -> None:
    bar._prefetch_seq += 1
    if bar._prefetch_task is not None and not bar._prefetch_task.done():
        bar._prefetch_task.cancel()
    bar._prefetch_task = None


def _upcoming_pending_streams(bar, limit: int = _STREAM_PREFETCH_AHEAD) -> list[PlayableTrack]:
    """Devuelve hasta ``limit`` próximas pistas remotas pendientes/expiradas en la cola."""
    q = bar.queue
    if not q.order or q.pos < 0 or q.repeat == RepeatMode.ONE:
        return []
    total = len(q.order)
    cur = q.current
    pending: list[PlayableTrack] = []
    seen: set[int] = {id(cur)} if cur is not None else set()
    for step in range(1, min(limit, total) + 1):
        nxt_pos = q.pos + step
        if nxt_pos >= total and q.shuffle:
            if step != 1:
                break
            item = q.peek_next()
        else:
            if nxt_pos >= total:
                if q.repeat != RepeatMode.ALL:
                    break
                nxt_pos %= total
            track_idx = q.order[nxt_pos]
            if not (0 <= track_idx < len(q.tracks)):
                continue
            item = q.tracks[track_idx]
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        if item.is_stream and item.is_stream_expired():
            pending.append(item)
    return pending


def _schedule_stream_prefetch(
    bar,
    *,
    delay_s: float = _STREAM_PREFETCH_DELAY_S,
    include_current: bool = False,
) -> None:
    """Precarga en segundo plano las próximas pistas remotas (búsqueda + URL de audio).

    Con ``include_current=True`` (p. ej. tras restaurar la última pista en pausa
    al abrir la app) resuelve también ``queue.current`` primero para que al
    pulsar Play arranque sin esperar búsqueda ni extracción.
    """
    bar._cancel_stream_prefetch()
    if bar._disposed:
        return
    if not bool(getattr(settings_store, "get_stream_without_download", lambda: True)()):
        return
    if not include_current and bool(getattr(settings_store, "get_data_saver", lambda: False)()):
        from services.network_state import current_network_state

        if current_network_state().metered:
            return
    candidates = bar._upcoming_pending_streams(_STREAM_PREFETCH_AHEAD)
    if include_current:
        cur = bar.queue.current
        if cur is not None and cur.is_stream and cur.is_stream_expired():
            candidates = [cur, *[c for c in candidates if c is not cur]]
    if not candidates:
        return
    seq = bar._prefetch_seq

    async def _resolve_one(item: PlayableTrack) -> None:
        if bar._disposed or seq != bar._prefetch_seq:
            return
        idx = bar.queue._find_track_index(item)
        if idx < 0 or bar.queue.tracks[idx] is not item:
            return
        if not (item.is_stream and item.is_stream_expired()):
            return
        try:
            q = bar._active_stream_quality()
            info = await asyncio.to_thread(
                resolve_stream_with_extensions,
                item.track,
                quality=q,
                fallback_resolver=resolve_stream_info,
                **_header_options(bar),
            )
        except asyncio.CancelledError:
            return
        except Exception:
            return
        if bar._disposed or seq != bar._prefetch_seq:
            return
        url = str((info or {}).get("url") or "")
        if not url:
            return
        fresh = build_stream_playable_track(url, item.track, info)
        if fresh is None:
            return
        idx = bar.queue._find_track_index(item)
        if idx >= 0 and bar.queue.tracks[idx] is item:
            if item.queued_by_user:
                fresh = replace(fresh, queued_by_user=True)
            bar.queue.tracks[idx] = fresh

    async def _prefetch() -> None:
        semaphore = asyncio.Semaphore(_STREAM_PREFETCH_CONCURRENCY)
        try:
            if delay_s > 0:
                await asyncio.sleep(delay_s)

            async def _run(item: PlayableTrack) -> None:
                async with semaphore:
                    await _resolve_one(item)

            await asyncio.gather(*(_run(item) for item in candidates))
        except asyncio.CancelledError:
            return
        finally:
            if bar._prefetch_task is asyncio.current_task():
                bar._prefetch_task = None

    bar._prefetch_task = bar._spawn_ui_task(_prefetch())


def _load_and_play_current(
    bar, *, seek_ms: int = 0, _is_retry: bool = False, _same_track: bool = False
) -> None:
    if not _same_track:
        bar._on_new_playback()
    if bar.listening:
        if _is_retry:
            bar.listening.boundary()
        else:
            bar.listening.finish("replaced")
    bar._crossfade_triggered = False
    bar.clear_ab_repeat()
    bar._cancel_stream_prefetch()
    bar._stream_req_seq += 1
    req_seq = bar._stream_req_seq
    if not _is_retry:
        bar._stream_retry_count = 0
    visited_positions: set[int] = set()
    max_attempts = min(4, max(1, len(bar.queue.order)))
    cur: PlayableTrack | None = None
    src: str | None = None
    missing_notified = False

    for _ in range(max_attempts):
        cur = bar.queue.current
        if cur is None:
            bar._stop_playback()
            return
        if cur.is_stream and cur.is_pending and cur.track.source_path and os.path.isfile(cur.track.source_path):
            promoted = build_playable_track(cur.track.source_path, cur.track, probe_file=False)
            if promoted is not None:
                idx = bar.queue._find_track_index(cur)
                if idx >= 0:
                    bar.queue.tracks[idx] = promoted
                cur = promoted
        if cur.is_stream and cur.is_stream_expired():
            bar._media_session.begin_transition()
            bar._discord.begin_transition()
            bar._cancel_fade()
            bar._pending_seek_ms = None
            bar._expected_playing_stream = None
            bar._position_ms = max(0, int(seek_ms or 0))
            bar._duration_ms = max(0, int(cur.duration_ms or 0))
            if bar._audio_state == fta.AudioState.PLAYING:
                # El audio anterior no debe seguir sonando mientras se resuelve el siguiente.
                bar._call_audio("pause")
            bar._audio_state = fta.AudioState.STOPPED
            # Antes de pintar: el botón y la sesión ya deben saber que hay resolución.
            bar._resolving_seq = req_seq
            bar._media_session.notify()
            bar._sync_ui()
            try:
                bar._artist_txt.value = t("player.bar.resolving_audio")
                safe_update(bar._artist_txt)
            except Exception:
                pass
            bar._notify_listeners()
            bar._spawn_stream_refresh(cur, seek_ms=seek_ms, is_retry=_is_retry)
            return
        src = bar._playable_src(cur)
        if src:
            break
        if not missing_notified:
            missing_notified = True
            notify(
                bar._page_ref,
                t("player.bar.file_not_found", filename=os.path.basename(cur.path)),
                kind="error",
            )
        if bar.queue.repeat == RepeatMode.ONE or bar.queue.pos in visited_positions:
            bar._stop_playback()
            return
        visited_positions.add(bar.queue.pos)
        if bar.queue.next() is None:
            bar._stop_playback()
            return

    if cur is None or not src:
        bar._stop_playback()
        return

    try:
        from engine.download_search import mark_active_stream_file

        mark_active_stream_file(cur.path if cur.is_stream else None)
    except Exception:
        pass

    bar._cancel_fade()
    bar._pending_seek_ms = None
    bar._expected_playing_stream = cur if cur.is_stream else None
    dur_ms = max(0, int(cur.duration_ms or 0))
    start_pos = max(0, int(seek_ms or 0))
    if dur_ms > 0:
        start_pos = min(start_pos, max(0, dur_ms - 1000))
    bar._position_ms = start_pos
    bar._duration_ms = dur_ms
    bar._playback_load_id += 1
    load_id = bar._playback_load_id
    bar._playback_confirmed_playing = False
    bar._pending_play_start_pos = start_pos
    fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
    use_fade = fade_s > 0 and not bar._muted and bar._volume > 0.0
    audio = bar._ensure_audio(
        src, initial_volume=0.0 if use_fade else None, http_headers=cur.http_headers
    )
    bar._post_play_seek_ms = (
        start_pos
        if start_pos > 0 and not getattr(audio, "manages_own_startup", False)
        else None
    )
    if bar.listening:
        bar.listening.begin(cur.track, retry=_is_retry)
    set_meta = getattr(audio, "set_metadata", None)
    if callable(set_meta) and cur is not None:
        tr = cur.track
        art_url = str(getattr(tr, "img_url", "") or "").strip()
        try:
            set_meta(
                title=str(getattr(tr, "name", "") or ""),
                artist=str(getattr(tr, "artist", "") or ""),
                album=str(getattr(tr, "album", "") or ""),
                artwork_url=art_url,
            )
        except Exception:
            pass
    bar._audio_state = fta.AudioState.PLAYING

    async def _retry_or_revert_play(_exc: Exception) -> None:
        if (
            bar._disposed
            or load_id != bar._playback_load_id
            or bar._audio_state != fta.AudioState.PLAYING
            or bar.audio is not audio
        ):
            return
        try:
            audio.update()
        except Exception:
            pass
        await asyncio.sleep(0.14)
        if (
            bar._disposed
            or load_id != bar._playback_load_id
            or bar._audio_state != fta.AudioState.PLAYING
            or bar.audio is not audio
            or bar._playback_confirmed_playing
        ):
            return
        try:
            if start_pos <= 0:
                res = audio.resume()
            else:
                res = audio.play(start_pos)
            if asyncio.iscoroutine(res):
                await res
            return
        except Exception as retry_exc:  # noqa: BLE001
            bar._log(f"[AUDIO] Reintento de reproducción fallido: {retry_exc}")
        if (
            not bar._disposed
            and load_id == bar._playback_load_id
            and not bar._playback_confirmed_playing
            and bar._audio_state == fta.AudioState.PLAYING
        ):
            bar._audio_state = fta.AudioState.PAUSED
            bar._stop_ticker()
            bar._sync_ui()
            bar._notify_listeners()
            bar._notify_mpris()

    bar._schedule_audio(audio.play, start_pos, on_error=_retry_or_revert_play)
    bar._backend_loaded_src = src
    bar._spawn_ui_task(
        bar._ensure_playback_started(load_id, audio, start_pos, is_stream=bool(cur.is_stream))
    )
    if use_fade:
        bar._start_fade_in(audio, fade_s)
    bar._ensure_ticker()
    bar._sync_ui()
    bar._notify_listeners()
    bar._notify_mpris_playing(cur)
    bar._persist_playback_state()
    bar._schedule_stream_prefetch()
    bar._radio_track_started(cur)


async def _ensure_playback_started(
    bar,
    load_id: int,
    audio: fta.Audio,
    start_pos: int,
    *,
    is_stream: bool = False,
) -> None:
    """Verifica que el backend nativo arrancó realmente; destraba GStreamer/Android si quedó pausado."""
    if getattr(audio, "manages_own_startup", False):
        # Watchdog ligero para Media3 / libmpv: evita que la UI quede en
        # PLAYING indefinidamente si el backend nunca arrancó realmente.
        try:
            await asyncio.sleep(6.0 if is_stream else 2.5)
        except asyncio.CancelledError:
            return
        if (
            bar._disposed
            or load_id != bar._playback_load_id
            or bar._audio_state != fta.AudioState.PLAYING
            or bar._playback_confirmed_playing
            or bar.audio is not audio
        ):
            return
        try:
            pos = await asyncio.wait_for(audio.get_current_position(), timeout=1.0)
            if _to_ms(pos) > start_pos:
                bar._playback_confirmed_playing = True
                return
        except Exception:
            pass
        cur_item = bar.queue.current
        if is_stream and cur_item is not None and bar._stream_retry_count < 1:
            bar._stream_retry_count += 1
            bar._expected_playing_stream = None
            bar._stream_req_seq += 1
            bar._log("[AUDIO] Stream sin avance inicial; reintentando resolución.")
            bar._spawn_stream_refresh(
                cur_item, seek_ms=start_pos, is_retry=True, extension_failed=True
            )
            return
        bar._log("[AUDIO] La reproducción no arrancó a tiempo; revirtiendo a pausa.")
        bar._audio_state = fta.AudioState.PAUSED
        bar._expected_playing_stream = None
        bar._backend_loaded_src = None
        bar._stop_ticker()
        bar._sync_ui()
        bar._notify_listeners()
        bar._notify_mpris()
        return
    def _still_waiting() -> bool:
        return (
            not bar._disposed
            and load_id == bar._playback_load_id
            and bar._audio_state == fta.AudioState.PLAYING
            and not bar._playback_confirmed_playing
            and bar.audio is audio
        )

    async def _position_advanced() -> bool:
        try:
            pos = await asyncio.wait_for(audio.get_current_position(), timeout=1.0)
            if _to_ms(pos) > start_pos:
                bar._playback_confirmed_playing = True
                return True
        except Exception:
            pass
        return False

    try:
        await asyncio.sleep(1.1 if is_stream else 0.45)
    except asyncio.CancelledError:
        return
    if not _still_waiting() or await _position_advanced():
        return
    # Primer impulso: resume directo (evita seek(0) bloqueante en GStreamer).
    if start_pos > 0:
        bar._post_play_seek_ms = start_pos
    bar._schedule_audio(audio.resume)
    try:
        await asyncio.sleep(0.5)
    except asyncio.CancelledError:
        return
    if not _still_waiting() or await _position_advanced():
        return
    # Segundo impulso: ciclo limpio pause -> resume para destrabar pipeline atascado.
    bar._schedule_audio(audio.pause)
    try:
        await asyncio.sleep(0.08)
    except asyncio.CancelledError:
        return
    if not _still_waiting():
        return
    if start_pos > 0:
        bar._post_play_seek_ms = start_pos
    bar._schedule_audio(audio.resume)
