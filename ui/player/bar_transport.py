"""ui/player/bar_transport.py — Controles: reproducir, saltar, volumen, repetición y barra de progreso."""

from __future__ import annotations

import os
import time

import flet as ft
import flet_audio as fta

from core.playback import PlayQueue, RepeatMode
from services import settings_store
from ui.components.widgets import safe_update
from ui.theme.tokens import PLAYER_PROGRESS_ANIM_MS


def _on_new_playback(bar) -> None:
    """Empieza otra reproducción: el arrastre y la pausa pedida a la anterior no aplican."""
    bar._resolve_paused = False
    for view in (bar, bar._now_playing_scene):
        if view is not None and view._scrubbing:
            view._scrubbing = False
            view._progress_fill.animate = ft.Animation(
                PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT
            )
            bar._last_notified_pos = (-1, -1)
    if bar._mini_view is not None:
        bar._mini_view.cancel_scrub()


def _toggle_resolve_intent(bar) -> None:
    """Play/pausa mientras se resuelve el stream: cambia la intención sin relanzar nada."""
    bar._resolve_paused = not bar._resolve_paused
    if bar._resolve_paused and bar._audio_state == fta.AudioState.PLAYING:
        # Reintento de un stream caído: el audio atascado no debe arrancar por su cuenta.
        bar._media_session.begin_transition()
        bar._discord.begin_transition()
        bar._call_audio("pause")
        bar._audio_state = fta.AudioState.STOPPED
        bar._stop_ticker()
    bar._sync_ui()
    bar._notify_listeners()
    bar._notify_mpris()


def _on_play_pause_click(bar, _e=None) -> None:
    cur = bar.queue.current
    if cur is None:
        if bar.queue.order:
            bar.queue.select(0)
            bar._load_and_play_current()
        return
    if bar.resolution_pending:
        _toggle_resolve_intent(bar)
        return
    fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
    if bar._audio_state == fta.AudioState.PLAYING:
        if bar.listening:
            bar.listening.boundary(save=True)
        bar._radio_listen_pause()
        bar._cancel_fade()
        bar._audio_state = fta.AudioState.PAUSED
        bar._expected_playing_stream = None
        bar._stop_ticker()
        bar._persist_playback_state()
        if fade_s > 0 and bar.audio is not None and not bar._muted and bar._volume > 0.0:
            bar._start_fade_out_pause(bar.audio, fade_s)
        else:
            bar._call_audio("pause")
    elif bar._audio_state == fta.AudioState.PAUSED:
        audio_src = getattr(bar.audio, "src", None) if bar.audio is not None else None
        expected_src = cur.path if cur.is_stream else os.path.abspath(cur.path)
        backend_unloaded = getattr(bar, "_backend_loaded_src", None) != expected_src
        if (
            (cur.is_stream and (cur.is_stream_expired() or not audio_src or audio_src != cur.path))
            or backend_unloaded
        ):
            resume_pos = (
                int(bar._pending_seek_ms)
                if bar._pending_seek_ms is not None
                else max(0, int(bar._position_ms))
            )
            bar._pending_seek_ms = None
            bar._load_and_play_current(
                seek_ms=resume_pos, _is_retry=bool(cur.is_stream), _same_track=True
            )
            return
        bar._cancel_fade()
        bar._audio_state = fta.AudioState.PLAYING
        bar._radio_started_at = time.monotonic()
        bar._expected_playing_stream = cur if cur.is_stream else None
        audio = bar.audio
        bar._playback_load_id += 1
        resume_load_id = bar._playback_load_id
        bar._playback_confirmed_playing = False
        use_fade = fade_s > 0 and audio is not None and not bar._muted and bar._volume > 0.0
        if use_fade and audio is not None:
            audio.volume = 0.0
            try:
                audio.update()
            except Exception:
                pass
        elif audio is not None:
            bar._apply_volume()
        target_pos = max(0, int(bar._position_ms or 0))
        if bar._pending_seek_ms is not None and audio is not None:
            seek_pos = max(0, int(bar._pending_seek_ms))
            bar._pending_seek_ms = None
            target_pos = seek_pos
            bar._pending_play_start_pos = seek_pos
            bar._post_play_seek_ms = seek_pos if seek_pos > 0 else None
            bar._schedule_audio(audio.play, seek_pos)
        else:
            bar._pending_play_start_pos = target_pos
            bar._post_play_seek_ms = None
            bar._call_audio("resume")
        if audio is not None:
            bar._spawn_ui_task(
                bar._ensure_playback_started(
                    resume_load_id,
                    audio,
                    target_pos,
                    is_stream=bool(cur.is_stream),
                )
            )
        if use_fade and audio is not None:
            bar._start_fade_in(audio, min(1.0, float(fade_s)))
        bar._ensure_ticker()
    else:
        bar._load_and_play_current()
        return
    bar._sync_ui()
    bar._notify_listeners()
    bar._notify_mpris()


def _on_prev_click(bar, _e=None) -> None:
    if not bar.queue.order:
        return
    bar._stream_req_seq += 1
    if bar._position_ms > PlayQueue.RESTART_THRESHOLD_MS and bar.queue.current is not None:
        if bar.listening:
            bar.listening.boundary()
        bar._crossfade_triggered = False
        bar._position_ms = 0
        was_paused = bar._audio_state == fta.AudioState.PAUSED
        if not was_paused and bar._audio_state != fta.AudioState.PLAYING:
            bar._pending_seek_ms = None
            bar._load_and_play_current(seek_ms=0)
            return
        if was_paused and bar._pending_seek_ms is not None:
            bar._pending_seek_ms = 0
        else:
            bar._pending_seek_ms = None
            bar._call_audio("seek", 0)
        bar._sync_ui()
        return
    prev_cur = bar.queue.current
    target = bar.queue.prev(elapsed_ms=bar._position_ms)
    if target is not None:
        if bar.listening:
            if target is prev_cur:
                bar.listening.boundary()
            else:
                bar.listening.finish("previous")
        if target is prev_cur:
            bar._crossfade_triggered = False
            bar._position_ms = 0
            if bar._audio_state == fta.AudioState.PAUSED and bar._pending_seek_ms is not None:
                bar._pending_seek_ms = 0
            else:
                bar._pending_seek_ms = None
                bar._call_audio("seek", 0)
            bar._sync_ui()
        else:
            bar._load_and_play_current()


def _on_next_click(bar, _e=None) -> None:
    if not bar.queue.order:
        return
    if bar.listening:
        bar.listening.finish("next")
    cur = bar.queue.current
    bar._radio_listen_pause()
    if cur is not None and bar._radio_listened_s >= 30:
        bar._last_radio_seed = cur
    seed = None
    if bar._radio_pending_at_end():
        seed = cur
    elif bar._can_autoplay():
        seed = bar._last_radio_seed or cur
    if seed is not None:
        if bar._audio_state is fta.AudioState.PLAYING:
            bar._call_audio("pause")
        bar._finish_with_autoplay(seed)
        return
    fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
    if (
        fade_s > 0
        and bar._audio_state == fta.AudioState.PLAYING
        and not bar._muted
        and bar._volume > 0.0
        and bar._begin_crossfade_to_next(fade_s)
    ):
        return
    target = bar.queue.next()
    if target is not None:
        bar._load_and_play_current()
    else:
        bar._stop_playback()


def _on_shuffle_click(bar, _e=None) -> None:
    new_val = not bar.queue.shuffle
    smart_getter = getattr(settings_store, "get_smart_shuffle", None)
    smart_val = bool(smart_getter()) if callable(smart_getter) else True
    bar.queue.set_shuffle(new_val, smart=smart_val)
    setter = getattr(settings_store, "set_shuffle", None)
    if callable(setter):
        setter(new_val)
    bar._sync_ui()
    bar._notify_listeners()
    bar._schedule_stream_prefetch()


def _on_repeat_click(bar, _e=None) -> None:
    mode = bar.queue.cycle_repeat()
    setter = getattr(settings_store, "set_repeat", None)
    if callable(setter):
        setter(mode.name.lower())
    if mode is not RepeatMode.OFF and (bar.autoplay or bar._context_autoplay):
        # Con repetir activo la cola nunca termina y ∞ quedaría encendido sin efecto.
        bar._context_autoplay = None
        bar.autoplay = False
        ap_setter = getattr(settings_store, "set_autoplay", None)
        if callable(ap_setter):
            ap_setter(False)
    bar._sync_ui()
    bar._notify_listeners()
    request = bar._radio_request
    if mode is not RepeatMode.OFF and request is not None and not request.explicit:
        bar._radio_request = None
        if request.advance:
            bar._advance_after_finish()
    bar._schedule_stream_prefetch()
    bar._prepare_autoplay()


def clear_ab_repeat(bar) -> None:
    """Limpia los marcadores A-B activos."""
    bar._ab_a_ms = None
    bar._ab_b_ms = None


def _on_ab_repeat_click(bar, _e=None) -> None:
    if bar.queue.current is None:
        return
    pos = max(0, int(bar._position_ms))
    if bar._ab_a_ms is None:
        bar._ab_a_ms = pos
        bar._ab_b_ms = None
    elif bar._ab_b_ms is None:
        a = bar._ab_a_ms
        b = pos
        if b < a:
            a, b = b, a
        if b - a < 500:
            b = a + 500
        bar._ab_a_ms = a
        bar._ab_b_ms = b
    else:
        bar.clear_ab_repeat()
    bar._sync_ui()


def _on_mute_click(bar, _e=None) -> None:
    bar._muted = not bar._muted
    bar._apply_volume(user_initiated=True)
    bar._vol_slider.value = 0.0 if bar._muted else bar._volume
    setter = getattr(settings_store, "set_mute", None)
    if callable(setter):
        setter(bar._muted)
    bar._sync_ui()
    bar._notify_listeners()


def _on_volume_change(bar, e: ft.ControlEvent) -> None:
    try:
        val = float(e.control.value or 0.0)
    except (TypeError, ValueError):
        val = 1.0
    bar.set_volume_level(val, persist=False)


def _apply_volume(bar, *, user_initiated: bool = False) -> None:
    """Propaga volumen/silencio al servicio; sin servicio solo guarda el valor."""
    audio = bar.audio
    if audio is None:
        return
    if getattr(audio, "uses_system_volume", False):
        if not user_initiated:
            return
        bar._volume_user_ts = time.monotonic()
        fn = getattr(audio, "set_user_volume", None)
        if callable(fn):
            fn(0.0 if bar._muted else bar._volume)
        return
    audio.volume = 0.0 if bar._muted else bar._volume
    try:
        audio.update()
    except Exception as exc:  # noqa: BLE001
        bar._log(f"[AUDIO] No se pudo aplicar volumen: {exc}")


def _on_media3_volume_change(bar, volume: float) -> None:
    """Sincroniza la UI con el volumen multimedia real del dispositivo Android."""
    if bar._disposed:
        return
    # Evita eco/parpadeo mientras el usuario arrastra el slider (cuantización 0..15 de Android).
    if (time.monotonic() - getattr(bar, "_volume_user_ts", 0.0)) < 0.45:
        return
    clamped = max(0.0, min(1.0, float(volume)))
    if abs(clamped - bar._volume) < 0.005 and bar._muted == (clamped <= 0.0):
        return
    bar._volume = clamped
    bar._muted = clamped <= 0.0
    if getattr(bar, "_vol_slider", None) is not None:
        bar._vol_slider.value = 0.0 if bar._muted else bar._volume
        safe_update(bar._vol_slider)
    bar._sync_volume_icon()
    bar._notify_listeners()


def _on_volume_change_end(bar, _e: ft.ControlEvent) -> None:
    set_vol = getattr(settings_store, "set_volume", None)
    if callable(set_vol):
        set_vol(bar._volume)
    set_mute = getattr(settings_store, "set_mute", None)
    if callable(set_mute):
        set_mute(bar._muted)
    bar._notify_listeners()


def _on_track_size_change(bar, e: ft.LayoutSizeChangeEvent) -> None:
    try:
        w = float(e.width or 0.0)
    except (TypeError, ValueError):
        w = 0.0
    if w > 0:
        bar._track_width = w
        bar._update_progress_visual(bar._scrub_ms if bar._scrubbing else bar._position_ms)


def _x_to_ms(bar, local_x: float) -> int:
    if bar._duration_ms <= 0 or bar._track_width <= 0:
        return 0
    frac = max(0.0, min(1.0, local_x / bar._track_width))
    return int(frac * bar._duration_ms)


def _on_progress_tap(bar, e: ft.TapEvent) -> None:
    if bar.queue.current is None or bar._duration_ms <= 0:
        return
    pos = getattr(e, "local_position", None)
    x = float(getattr(pos, "x", 0.0) or 0.0)
    target_ms = bar._x_to_ms(x)
    if bar._audio_state == fta.AudioState.PAUSED and bar._pending_seek_ms is not None:
        bar._pending_seek_ms = target_ms
    else:
        bar._pending_seek_ms = None
    bar._position_ms = target_ms
    bar._crossfade_triggered = False
    bar._call_audio("seek", target_ms)
    bar._update_progress_visual(target_ms)
    bar._persist_playback_state()


def _on_scrub_start(bar, _e) -> None:
    if bar.listening:
        bar.listening.boundary()
    if bar.queue.current is None or bar._duration_ms <= 0:
        return
    bar._scrubbing = True
    bar._scrub_ms = bar._position_ms
    # Suspende interpolación durante el arrastre
    bar._progress_fill.animate = None


def _on_scrub_update(bar, e: ft.DragUpdateEvent) -> None:
    if not bar._scrubbing or bar._duration_ms <= 0:
        return
    pos = getattr(e, "local_position", None)
    x = float(getattr(pos, "x", 0.0) or 0.0)
    bar._scrub_ms = bar._x_to_ms(x)
    bar._update_progress_visual(bar._scrub_ms)


def _on_scrub_end(bar, _e) -> None:
    if not bar._scrubbing:
        return
    target_ms = bar._scrub_ms
    bar._scrubbing = False
    if bar._audio_state == fta.AudioState.PAUSED and bar._pending_seek_ms is not None:
        bar._pending_seek_ms = target_ms
    else:
        bar._pending_seek_ms = None
    bar._position_ms = target_ms
    bar._crossfade_triggered = False
    bar._progress_fill.animate = ft.Animation(
        PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT
    )
    bar._call_audio("seek", target_ms)
    bar._update_progress_visual(target_ms)
    bar._persist_playback_state()
