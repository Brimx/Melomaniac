"""ui/player/bar_radio.py — Autoplay y radio: solicitud, candidatos y encadenado al terminar."""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import flet_audio as fta

from core.i18n import t
from core.models import Track
from core.playback import PlayableTrack, RepeatMode, build_playable_for_track
from core.radio import select_radio_tracks
from services import settings_store
from services.audio_extensions import resolve_stream_with_extensions
from ui.components.widgets import notify
from ui.player.bar_playback import _header_options


@dataclass
class _RadioRequest:
    anchor: Track
    seed: PlayableTrack
    explicit: bool = False
    advance: bool = False
    candidates: list[Track] | None = None


def start_radio(bar, track: Track) -> None:
    current = bar.queue.current
    seed = current if current is not None and current.track is track else None
    if seed is None:
        seed = build_playable_for_track(
            track, include_remote=settings_store.get_stream_without_download(),
        )
    if seed is None:
        notify(bar._page_ref, t("player.bar.track_unavailable"), kind="warn")
        return
    bar._reset_radio_context()
    bar._radio_seed = seed.track
    seed_name = (getattr(seed.track, "name", "") or "").strip()
    seed_artist = (getattr(seed.track, "artist", "") or "").strip()
    bar._active_radio_label = seed_name or seed_artist
    if seed_name:
        try:
            settings_store.record_recent_radio(
                seed_name,
                seed_artist,
                platform=str(getattr(seed.track, "platform", "") or ""),
                track_id=str(getattr(seed.track, "id", "") or ""),
                img_url=str(getattr(seed.track, "img_url", "") or ""),
                source_path=str(getattr(seed, "path", "") or getattr(seed.track, "source_path", "") or ""),
                source_url=str(getattr(seed.track, "source_url", "") or ""),
            )
        except Exception:
            pass
    if bar._active_radio_label:
        notify(bar._page_ref, t("player.radio.started", seed=bar._active_radio_label))
    bar.queue.set_tracks([seed])
    bar._load_and_play_current()


def _reset_radio_context(bar) -> None:
    bar._context_autoplay = None
    bar._radio_request = None
    bar._radio_seed = None
    bar._last_radio_seed = None
    bar._active_radio_label = ""


def _radio_track_started(bar, item: PlayableTrack) -> None:
    if not bar._recent_radio_tracks or bar._recent_radio_tracks[-1] is not item.track:
        bar._recent_radio_tracks.append(item.track)
    bar._radio_started_at = time.monotonic()
    bar._radio_listened_s = 0.0
    if bar._radio_request is not None and (
        bar._radio_request.anchor is not item.track or bar._radio_request.advance
    ):
        bar._radio_request = None
    explicit = bar._radio_seed is item.track
    bar._radio_seed = None
    if explicit:
        bar._request_radio(item, explicit=True)
    else:
        bar._prepare_autoplay()


def _radio_listen_pause(bar) -> None:
    if bar._radio_started_at is not None:
        bar._radio_listened_s += time.monotonic() - bar._radio_started_at
        bar._radio_started_at = None


def _radio_pending_at_end(bar) -> bool:
    request = bar._radio_request
    current = bar.queue.current
    return bool(
        request is not None and request.explicit and current is not None
        and request.anchor is current.track and not bar.queue.has_next()
    )


def _effective_autoplay(bar) -> bool:
    """Lo que de verdad se aplicará: el contexto o Repetir pueden desactivarlo."""
    if bar.queue.repeat is not RepeatMode.OFF:
        return False
    return bar.autoplay if bar._context_autoplay is None else bar._context_autoplay


def _can_autoplay(bar) -> bool:
    return (
        bar._effective_autoplay()
        and bar.queue.repeat is RepeatMode.OFF
        and bar.queue.current is not None
        and not bar.queue.has_next()
    )


def _prepare_autoplay(bar) -> None:
    if bar._can_autoplay() and bar._audio_state is fta.AudioState.PLAYING:
        bar._request_radio(bar.queue.current)


def _request_radio(
    bar, seed: PlayableTrack, *, explicit: bool = False, advance: bool = False,
) -> None:
    current = bar.queue.current
    if current is None:
        return
    request = bar._radio_request
    if (
        request is not None
        and request.anchor is current.track
        and (request.seed.track is seed.track or request.explicit)
    ):
        request.advance |= advance
        if request.candidates is not None and request.advance:
            bar._apply_radio(request)
        return
    request = _RadioRequest(current.track, seed, explicit, advance)
    bar._radio_request = request
    request._task = bar._spawn_ui_task(bar._fetch_radio(request))


async def similar_tracks(bar, item: PlayableTrack) -> list[Track]:
    request = bar._radio_request
    if request is not None and request.seed.track is item.track:
        in_flight = getattr(request, "_task", None)
        if request.candidates is None and in_flight is not None and not in_flight.done():
            try:
                await in_flight
            except Exception:
                pass
        if request.candidates is not None:
            candidates = request.candidates
        else:
            from services.radio import get_radio_candidates

            candidates = await asyncio.to_thread(
                get_radio_candidates, item.track, webpage_url=item.webpage_url,
            )
    else:
        from services.radio import get_radio_candidates

        candidates = await asyncio.to_thread(
            get_radio_candidates, item.track, webpage_url=item.webpage_url,
        )
    if not settings_store.get_stream_without_download():
        candidates = [track for track in candidates if track.source_path]
    return select_radio_tracks(candidates, seed=item.track, limit=5)


async def _fetch_radio(bar, request: _RadioRequest) -> None:
    try:
        from services.radio import get_radio_candidates

        request.candidates = await asyncio.to_thread(
            get_radio_candidates, request.seed.track,
            webpage_url=request.seed.webpage_url, radio=request.explicit,
        )
    except Exception as exc:
        bar._log(f"[RADIO] {type(exc).__name__}")
        request.candidates = []
    if request.explicit or request.advance:
        bar._apply_radio(request)
    elif bar._radio_request is request and bar._can_autoplay():
        next_tracks = bar._radio_batch(request, 1)
        if next_tracks and not next_tracks[0].source_path:
            try:
                from engine.download_search import resolve_stream_info

                quality = bar._active_stream_quality()
                await asyncio.to_thread(
                    resolve_stream_with_extensions,
                    next_tracks[0],
                    quality=quality,
                    fallback_resolver=resolve_stream_info,
                    **_header_options(bar),
                )
            except Exception as exc:
                bar._log(f"[RADIO] {type(exc).__name__}")


def _radio_batch(bar, request: _RadioRequest, limit: int) -> list[Track]:
    candidates = request.candidates or []
    if not settings_store.get_stream_without_download():
        candidates = [track for track in candidates if track.source_path]
    ordered = bar.queue.ordered_tracks()
    return select_radio_tracks(
        candidates,
        seed=request.seed.track,
        excluded=[*(item.track for item in ordered), *bar._recent_radio_tracks],
        previous=ordered[-1].track if ordered else None,
        limit=limit,
    )


def _apply_radio(bar, request: _RadioRequest) -> None:
    current = bar.queue.current
    if (
        bar._disposed or bar._radio_request is not request
        or current is None or current.track is not request.anchor
    ):
        return
    if not request.explicit and not bar._can_autoplay():
        if request.advance:
            bar._advance_after_finish()
        return
    bar._radio_request = None
    include_remote = settings_store.get_stream_without_download()
    tracks = bar._radio_batch(request, 15 if request.explicit else 12)
    added = False
    for track in tracks:
        item = build_playable_for_track(track, include_remote=include_remote, probe_file=False)
        if item is not None:
            bar.queue.enqueue(item)
            added = True
    if not added and (request.explicit or (request.advance and bar._effective_autoplay())):
        from services.network_state import current_network_state

        key = "player.radio.offline" if not current_network_state().connected else "player.radio.empty"
        notify(bar._page_ref, t(key), kind="warn")
    if request.advance:
        bar._advance_after_finish()
    elif added:
        bar._sync_ui()
        bar._notify_listeners()
        bar._schedule_stream_prefetch()


def _advance_after_finish(bar) -> None:
    if bar.queue.next() is not None:
        bar._load_and_play_current()
    else:
        bar._stop_playback()


def _finish_with_autoplay(bar, seed: PlayableTrack) -> None:
    bar._audio_state = fta.AudioState.COMPLETED
    bar._stop_ticker()
    bar._request_radio(seed, advance=True)
    bar._sync_ui()


def toggle_autoplay(bar, _e=None) -> None:
    # Alterna sobre lo que el botón muestra: si el contexto lo desactivó,
    # el primer clic lo vuelve a activar en vez de apagar el ajuste global.
    enabled = not bar._effective_autoplay()
    bar._context_autoplay = None
    bar.autoplay = enabled
    settings_store.set_autoplay(enabled)
    if enabled and bar.queue.repeat is not RepeatMode.OFF:
        # Con repetir activo la cola nunca termina y ∞ quedaría encendido sin efecto.
        bar.queue.repeat = RepeatMode.OFF
        settings_store.set_repeat(RepeatMode.OFF.name.lower())
    request = bar._radio_request
    if not enabled and request is not None and not request.explicit:
        bar._radio_request = None
        if request.advance:
            bar._advance_after_finish()
    bar._prepare_autoplay()
    bar._sync_ui()
    # El botón ∞ vive en la cola y en la escena, que solo se repintan por aviso.
    bar._notify_listeners()
