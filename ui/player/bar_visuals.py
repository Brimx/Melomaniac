"""ui/player/bar_visuals.py — Marquesina, CAVA, reloj de progreso, ambiente y sincronización visual."""

from __future__ import annotations

import asyncio
import os
import threading

import flet as ft
import flet_audio as fta

from core.i18n import t
from core.playback import RepeatMode
from services import settings_store
from ui.components.song_row import update_thumb_content
from ui.components.widgets import fmt_ms as _fmt_ms, sync_explicit_badge
from ui.player import cover_art
from ui.player.bar_playback import _to_ms
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_PHOSPHOR_FILL, FONT_TEXT, font_family_for
from ui.theme.icons import PIcons, set_icon_button_state
from ui.theme.tokens import (
    ACCENT,
    PLAYER_THUMB_SIZE,
    PLAYER_TITLE_MARQUEE_HOLD_MS,
    PLAYER_TITLE_MARQUEE_PARK_MS,
    PLAYER_TITLE_MARQUEE_SLIDE_MS,
    TEXT_MUTED,
)

_TICKER_INTERVAL_S = 0.25
_TICKER_IDLE_INTERVAL_S = 1.0
_PROGRESS_MIN_DELTA_PX = 0.75
_CAVA_INTERVAL_S = 1.0 / 12.0
_SPECTRUM_CACHE_MAX = 12
_AMBIENT_CACHE_MAX = 64


def _title_marquee_can_run(bar) -> bool:
    if (
        bar._disposed
        or not getattr(bar, "_window_focused", True)
        or bar._is_scene_covering_bar()
        or getattr(getattr(bar, "queue", None), "current", None) is None
    ):
        return False
    if bool(getattr(settings_store, "get_reduce_motion", lambda: False)()):
        return False
    return True


def _stop_title_marquee(bar) -> None:
    bar._title_marquee_seq = getattr(bar, "_title_marquee_seq", 0) + 1
    task = getattr(bar, "_title_marquee_task", None)
    if task is not None and not task.done():
        task.cancel()
    bar._title_marquee_task = None


def _sync_title_marquee(bar) -> None:
    if bar._title_marquee_can_run():
        if bar._title_marquee_task is None or bar._title_marquee_task.done():
            bar._restart_title_marquee()
    else:
        bar._stop_title_marquee()


def _restart_title_marquee(bar) -> None:
    """Recorre el título cuando no cabe, sin exigir scroll manual.

    ``scroll_to(offset=-1)`` no hace nada si el texto cabe, así que el
    recorrido solo se ve en nombres largos.
    """
    bar._stop_title_marquee()
    if not bar._title_marquee_can_run():
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        schedule = getattr(bar._page_ref, "run_task", None)
        if callable(schedule):
            try:
                bar._title_marquee_task = schedule(bar._run_title_marquee, bar._title_marquee_seq)
            except Exception:
                bar._title_marquee_task = None
    else:
        bar._title_marquee_task = bar._track_task(
            loop.create_task(bar._run_title_marquee(bar._title_marquee_seq))
        )


async def _run_title_marquee(bar, seq: int) -> None:
    row = getattr(bar, "_title_row", None)
    if row is None:
        return
    try:
        await asyncio.sleep(PLAYER_TITLE_MARQUEE_PARK_MS / 1000.0)
        while (
            not bar._disposed
            and seq == bar._title_marquee_seq
            and bar._title_marquee_can_run()
        ):
            await row.scroll_to(
                offset=-1,
                duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                curve=ft.AnimationCurve.EASE_IN_OUT,
            )
            await asyncio.sleep(
                (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_HOLD_MS) / 1000.0
            )
            if (
                bar._disposed
                or seq != bar._title_marquee_seq
                or not bar._title_marquee_can_run()
            ):
                return
            await row.scroll_to(
                offset=0,
                duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                curve=ft.AnimationCurve.EASE_IN_OUT,
            )
            await asyncio.sleep(
                (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_PARK_MS) / 1000.0
            )
    except asyncio.CancelledError:
        raise
    except Exception:
        return
    finally:
        if bar._title_marquee_task is asyncio.current_task():
            bar._title_marquee_task = None


def _ensure_ticker(bar) -> None:
    bar._sync_cava_state()
    if bar._disposed:
        return
    if bar._ticker_task is not None and not bar._ticker_task.done():
        return
    try:
        bar._ticker_task = bar._track_task(asyncio.get_running_loop().create_task(bar._ticker_loop()))
    except RuntimeError:
        pass


def _stop_ticker(bar) -> None:
    if bar._ticker_task is not None and not bar._ticker_task.done():
        bar._ticker_task.cancel()
    bar._ticker_task = None
    bar._stop_cava()


def _disc_should_spin(bar) -> bool:
    """Condición única de giro del disco compacto (barra y mini reproductor)."""
    return bool(
        bar.is_playing
        and not bar._disposed
        and bar._window_focused
        and not getattr(bar, "_ui_suspended", False)
        and not bar._is_scene_covering_bar()
        and not bool(getattr(settings_store, "get_reduce_motion", lambda: False)())
    )


def _sync_disc_motion(bar) -> None:
    want_disc = _disc_should_spin(bar)
    disc = getattr(bar, "_disc_peek", None)
    if disc is not None:
        ensure_fn = getattr(disc, "ensure_spinning", None)
        if callable(ensure_fn):
            ensure_fn(want_disc)
        else:
            disc.set_spinning(want_disc)
    for cb in list(getattr(bar, "_disc_listeners", ())):
        cb(want_disc)


def _sync_bar_motion(bar, *, refresh_progress: bool = False) -> None:
    _sync_disc_motion(bar)
    bar._sync_cava_state()
    bar._sync_title_marquee()
    if refresh_progress and not bar._scrubbing and not bar._is_scene_covering_bar():
        bar._last_rendered_fill_w = -1.0
        bar._update_progress_visual(bar._position_ms)


def _cava_can_animate(bar) -> bool:
    from ui.mobile import is_android, is_compact

    if is_android(bar._page_ref) or is_compact(bar._page_ref):
        return False
    if bar._disposed or bar._audio_state != fta.AudioState.PLAYING:
        return False
    if not bar._window_focused or bar._is_scene_covering_bar():
        return False
    if bool(getattr(settings_store, "get_reduce_motion", lambda: False)()):
        return False
    vl = getattr(bar, "_viz_left", None)
    vr = getattr(bar, "_viz_right", None)
    return bool((vl is not None and vl.visible) or (vr is not None and vr.visible))


def _sync_cava_state(bar) -> None:
    if bar._cava_can_animate():
        if bar._cava_task is None or bar._cava_task.done():
            try:
                bar._cava_task = bar._track_task(
                    asyncio.get_running_loop().create_task(bar._cava_loop())
                )
            except RuntimeError:
                run_task = getattr(bar._page_ref, "run_task", None)
                if callable(run_task):
                    try:
                        run_task(bar._cava_loop)
                    except Exception:
                        pass
    else:
        bar._stop_cava()


def _stop_cava(bar) -> None:
    if bar._cava_task is not None and not bar._cava_task.done():
        bar._cava_task.cancel()
    bar._cava_task = None
    has_track = bar.queue.current is not None
    for viz in (getattr(bar, "_viz_left", None), getattr(bar, "_viz_right", None)):
        if viz is not None and viz.visible:
            viz.set_resting(active=has_track)
            try:
                viz.update()
            except Exception:
                pass


def _refresh_track_spectrum(bar, path: str) -> None:
    """Extrae en segundo plano el espectro real (local o stream HTTP)."""
    norm = (path or "").strip()
    if norm == bar._spectrum_path:
        return
    if bar._spectrum_cancel is not None:
        bar._spectrum_cancel.set()
        bar._spectrum_cancel = None
    bar._spectrum_path = norm
    bar._spectrum_gen += 1
    gen = bar._spectrum_gen
    if not norm:
        bar._current_spectrum = None
        return
    # Si el backend entrega bandas PCM en vivo (p. ej. Android Media3 TeeAudioProcessor),
    # no hace falta lanzar FFmpeg secundario.
    if getattr(bar.audio, "supports_live_pcm", False):
        bar._current_spectrum = None
        return
    if norm in bar._spectrum_cache:
        bar._current_spectrum = bar._spectrum_cache[norm]
        return
    bar._current_spectrum = None
    cancel_ev = threading.Event()
    bar._spectrum_cancel = cancel_ev

    async def _load() -> None:
        from engine.audio_spectrum import extract_track_spectrum

        spec = await asyncio.to_thread(extract_track_spectrum, norm, cancel_event=cancel_ev)
        if gen != bar._spectrum_gen or bar._disposed or cancel_ev.is_set():
            return
        if len(bar._spectrum_cache) >= _SPECTRUM_CACHE_MAX:
            oldest = next(iter(bar._spectrum_cache))
            bar._spectrum_cache.pop(oldest, None)
        bar._spectrum_cache[norm] = spec
        bar._current_spectrum = spec

    bar._spawn_ui_task(_load())


async def _cava_loop(bar) -> None:
    loop = asyncio.get_running_loop()
    frame_at = anchor_at = previous_at = loop.time()
    anchor_ms = bar._position_ms
    try:
        while bar._cava_can_animate():
            now = loop.time()
            bar._cava_phase += (now - previous_at) * 1.8
            previous_at = now
            spec = bar._current_spectrum
            if bar._position_ms != anchor_ms:
                anchor_ms = bar._position_ms
                anchor_at = now
            # El ticker sondea a 4 Hz; avanza entre lecturas sin extrapolar un hueco largo.
            pos_ms = anchor_ms + round(min(now - anchor_at, _TICKER_INTERVAL_S) * 1000)
            for viz in (getattr(bar, "_viz_left", None), getattr(bar, "_viz_right", None)):
                if viz is not None and viz.visible:
                    targets = bar._live_spectrum.sample(viz._bar_count)
                    if targets is None and spec is not None and viz._bar_count > 0:
                        targets = spec.sample_at(pos_ms, viz._bar_count)
                    viz.step(bar._cava_phase, playing=True, targets=targets)
                    try:
                        if hasattr(viz, "update_canvas"):
                            viz.update_canvas()
                        else:
                            viz.update()
                    except Exception:
                        pass
            frame_at = max(frame_at + _CAVA_INTERVAL_S, loop.time())
            await asyncio.sleep(frame_at - loop.time())
    except asyncio.CancelledError:
        pass
    finally:
        bar._cava_task = None


def _needs_fast_ticker(bar) -> bool:
    """Usa 250 ms solo cuando hace falta precisión sub-segundo; si no, 1 s."""
    if bar._ab_a_ms is not None and bar._ab_b_ms is not None:
        return True
    if not getattr(bar, "_ui_suspended", False):
        if bar._cava_can_animate():
            return True
        for cb in list(bar._pos_listeners):
            owner = getattr(cb, "__self__", None)
            if getattr(owner, "actively_visible", False) and getattr(owner, "_status", "") == "synced":
                return True
    fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
    if (
        fade_s > 0
        and not bar._crossfade_triggered
        and (
            bar._position_ms == 0
            or bar._duration_ms <= 0
            or bar._position_ms >= bar._duration_ms - (fade_s * 1000 + 2500)
        )
    ):
        return True
    return False


async def _ticker_loop(bar) -> None:
    try:
        while not bar._disposed and bar._audio_state == fta.AudioState.PLAYING:
            interval = _TICKER_INTERVAL_S if bar._needs_fast_ticker() else _TICKER_IDLE_INTERVAL_S
            await asyncio.sleep(interval)
            if bar._disposed or bar._audio_state != fta.AudioState.PLAYING:
                break
            audio = bar.audio
            if audio is None:
                break
            cur_before = bar.queue.current
            load_before = bar._playback_load_id
            generation = bar.listening.generation if bar.listening else None
            try:
                pos = await audio.get_current_position()
                if (
                    bar._disposed
                    or load_before != bar._playback_load_id
                    or bar.audio is not audio
                    or bar.queue.current is not cur_before
                    or bar._audio_state != fta.AudioState.PLAYING
                ):
                    continue
                ms = _to_ms(pos)
                if ms > bar._pending_play_start_pos:
                    bar._playback_confirmed_playing = True
                if ms > bar._pending_play_start_pos + 1000:
                    # Solo el audio que avanza corta la racha de fallos: «playing» llega
                    # antes de abrir la salida y la reiniciaba en cada salto.
                    bar._stream_fail_streak = 0
                if ms >= 0 and bar._accept_polled_position(ms):
                    bar._position_ms = ms
                    # libmpv no emite eventos de posición: sin esto MPRIS se queda
                    # en el instante en que empezó a sonar.
                    if bar._dbus_mpris is not None:
                        bar._dbus_mpris.set_position(ms)
                    if (bar.listening and generation == bar.listening.generation
                            and cur_before is not None and not bar._scrubbing):
                        bar.listening.observe(cur_before.track, ms, bar._duration_ms, load_before)
                if bar._duration_ms <= 0:
                    dur = await audio.get_duration()
                    if (
                        bar._disposed
                        or bar.audio is not audio
                        or bar.queue.current is not cur_before
                        or bar._audio_state != fta.AudioState.PLAYING
                    ):
                        continue
                    dms = _to_ms(dur)
                    if dms > 0:
                        bar._duration_ms = dms
            except Exception:
                pass
            if (
                bar._disposed
                or bar.audio is not audio
                or bar.queue.current is not cur_before
                or bar._audio_state != fta.AudioState.PLAYING
            ):
                continue
            if not bar._scrubbing:
                if (
                    bar._ab_a_ms is not None
                    and bar._ab_b_ms is not None
                    and bar._position_ms >= bar._ab_b_ms
                ):
                    bar.seek_to(bar._ab_a_ms)
                    continue
                bar._update_progress_visual(bar._position_ms)
            fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
            if (
                fade_s > 0
                and not bar._crossfade_triggered
                and not bar._muted
                and bar._volume > 0.0
                and bar.queue.repeat != RepeatMode.ONE
                and bar._duration_ms > (fade_s * 1000 + 500)
                and bar._position_ms >= bar._duration_ms - (fade_s * 1000)
            ):
                outgoing = bar.queue.current
                if bar._begin_crossfade_to_next(fade_s):
                    bar._last_radio_seed = outgoing
                    continue
    except asyncio.CancelledError:
        return


def _update_progress_visual(bar, pos_ms: int) -> None:
    if getattr(bar, "_ui_suspended", False):
        return
    dur = bar._duration_ms
    if bar._is_scene_covering_bar():
        bar._notify_position_listeners(pos_ms, dur)
        return
    frac = max(0.0, min(1.0, pos_ms / dur)) if dur > 0 else 0.0
    new_w = frac * bar._track_width
    pos_s = _fmt_ms(pos_ms)
    dur_s = f"−{_fmt_ms(max(0, dur - pos_ms))}" if dur > 0 else "0:00"
    fill_changed = (
        bar._scrubbing
        or pos_ms == 0
        or bar._last_rendered_fill_w < 0.0
        or abs(new_w - bar._last_rendered_fill_w) >= _PROGRESS_MIN_DELTA_PX
    )
    pos_changed = pos_s != bar._last_rendered_pos_txt
    dur_changed = dur_s != bar._last_rendered_dur_txt
    if fill_changed:
        bar._progress_fill.width = new_w
        bar._last_rendered_fill_w = new_w
    if pos_changed:
        bar._time_pos_txt.value = pos_s
        bar._last_rendered_pos_txt = pos_s
    if dur_changed:
        bar._time_dur_txt.value = dur_s
        bar._last_rendered_dur_txt = dur_s
    _sync_disc_motion(bar)
    try:
        if fill_changed:
            bar._progress_fill.update()
        if pos_changed:
            bar._time_pos_txt.update()
        if dur_changed:
            bar._time_dur_txt.update()
    except Exception:
        pass
    bar._notify_position_listeners(pos_ms, dur)


def _sync_volume_icon(bar) -> None:
    if bar._muted or bar._volume <= 0.0:
        bar._mute_btn.icon_text.value = PIcons.SPEAKER_SLASH
        bar._mute_btn.icon_text.color = ACCENT if bar._muted else TEXT_MUTED
    elif bar._volume < 0.5:
        bar._mute_btn.icon_text.value = PIcons.SPEAKER_LOW
        bar._mute_btn.icon_text.color = TEXT_MUTED
    else:
        bar._mute_btn.icon_text.value = PIcons.SPEAKER_HIGH
        bar._mute_btn.icon_text.color = TEXT_MUTED
    try:
        bar._mute_btn.update()
    except Exception:
        pass


def ambient_gradient(pair: tuple[str, str] | None) -> ft.LinearGradient:
    """Degradado lateral con los dos colores de la portada (acento si no los hay)."""
    from ui.theme.tokens import is_light_theme

    light = is_light_theme()
    if pair is not None:
        c1, c2 = pair
        a1, a2 = (0.28, 0.12) if light else (0.45, 0.20)
        colors = [
            ft.Colors.with_opacity(a1, c1),
            ft.Colors.with_opacity(a2, c2),
            ft.Colors.TRANSPARENT,
        ]
    else:
        a1 = 0.16 if light else 0.26
        colors = [
            ft.Colors.with_opacity(a1, ACCENT),
            ft.Colors.with_opacity(a1 * 0.45, ACCENT),
            ft.Colors.TRANSPARENT,
        ]
    return ft.LinearGradient(
        begin=ft.Alignment.CENTER_LEFT,
        end=ft.Alignment.CENTER_RIGHT,
        colors=colors,
        stops=[0.0, 0.55, 1.0],
    )


def load_ambient_pair(img_url: str) -> tuple[bool, tuple[str, str] | None]:
    """(portada resuelta, colores) para el degradado. Bloquea: llamar en un hilo."""
    try:
        cover_src = cover_art.resolve_local_cover(img_url)
        if cover_src is None:
            return False, None
        return True, cover_art.extract_ambient_pair(cover_src, max_y=0.28)
    except Exception:
        return False, None


def _apply_bar_ambient(
    bar,
    pair: tuple[str, str] | None,
    *,
    has_track: bool,
    playing: bool = False,
    update_now: bool = True,
) -> None:
    wash = getattr(bar, "_ambient_wash", None)
    if wash is None:
        return
    enabled = bool(getattr(settings_store, "get_scene_ambient_bg", lambda: True)())
    if not has_track or not enabled:
        wash.opacity = 0.0
        wash.gradient = None
        if update_now:
            try:
                wash.update()
            except Exception:
                pass
        return
    wash.gradient = ambient_gradient(pair)
    wash.opacity = 1.0 if playing else 0.45
    for viz in (getattr(bar, "_viz_left", None), getattr(bar, "_viz_right", None)):
        if viz is not None:
            viz.set_palette(pair)
            if update_now and viz.visible:
                try:
                    viz.update()
                except Exception:
                    pass
    if update_now:
        try:
            wash.update()
        except Exception:
            pass


def _refresh_bar_ambient(bar, img_url: str, *, has_track: bool, playing: bool) -> None:
    bar._ambient_playing = playing
    enabled = bool(getattr(settings_store, "get_scene_ambient_bg", lambda: True)())
    if not has_track or not enabled:
        bar._ambient_gen += 1
        bar._ambient_loaded_url = None
        bar._apply_bar_ambient(None, has_track=False, playing=False, update_now=False)
        return
    if not img_url:
        bar._ambient_gen += 1
        bar._ambient_loaded_url = ""
        bar._apply_bar_ambient(None, has_track=True, playing=playing, update_now=False)
        return
    if img_url in bar._ambient_cache:
        bar._ambient_gen += 1
        bar._ambient_loaded_url = img_url
        bar._apply_bar_ambient(
            bar._ambient_cache[img_url],
            has_track=True,
            playing=playing,
            update_now=False,
        )
        return

    # Aplica un tinte inmediato con el acento mientras se extraen los dominantes
    bar._apply_bar_ambient(None, has_track=True, playing=playing, update_now=False)
    bar._ambient_gen += 1
    gen = bar._ambient_gen

    async def _load() -> None:
        resolved_ok, pair = await asyncio.to_thread(load_ambient_pair, img_url)
        if gen != bar._ambient_gen or bar._disposed:
            return
        if resolved_ok:
            if len(bar._ambient_cache) >= _AMBIENT_CACHE_MAX:
                bar._ambient_cache.pop(next(iter(bar._ambient_cache)), None)
            bar._ambient_cache[img_url] = pair
            bar._ambient_loaded_url = img_url
        else:
            bar._ambient_loaded_url = None
        bar._apply_bar_ambient(
            pair,
            has_track=bar.queue.current is not None,
            playing=bar._audio_state == fta.AudioState.PLAYING,
            update_now=True,
        )

    try:
        asyncio.get_running_loop().create_task(_load())
    except RuntimeError:
        run_task = getattr(bar._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(_load)
            except Exception:
                pass


def _sync_ui(bar) -> None:
    cur = bar.queue.current
    mini = bar._mini_view
    if mini is not None:
        # La barra está tapada: solo se pinta el mini y al salir se repinta entera.
        if cur is not None and bar._duration_ms <= 0 and cur.duration_ms > 0:
            bar._duration_ms = cur.duration_ms
        mini.refresh()
        if not bar._scrubbing:
            bar._update_progress_visual(bar._position_ms)
        return
    has_queue = bool(bar.queue.order)
    playing = bar._audio_state == fta.AudioState.PLAYING

    if cur is not None:
        tr = cur.track
        is_stream = bool(getattr(cur, "is_stream", False))
        title = tr.name or os.path.basename(cur.path)
        fallback_artist = t("player.common.unknown_artist") if is_stream else t("player.common.local_file")
        artist = tr.artist or fallback_artist
        bar._title_txt.value = title
        bar._title_txt.tooltip = title
        bar._title_txt.font_family = font_family_for(title, "bold")
        if title != bar._marquee_title:
            bar._marquee_title = title
            bar._restart_title_marquee()
        else:
            bar._sync_title_marquee()
        bar._artist_txt.value = artist
        bar._artist_txt.font_family = font_family_for(artist)
        sync_explicit_badge(bar._explicit_badge)
        bar._explicit_badge.visible = bool(getattr(tr, "is_explicit", False))
        img_url = tr.img_url or ""
        if img_url != bar._last_thumb_url:
            bar._last_thumb_url = img_url
            update_thumb_content(
                bar._thumb_box, img_url, box=PLAYER_THUMB_SIZE, icon_size=18
            )
        if img_url != bar._ambient_loaded_url or playing != bar._ambient_playing:
            bar._refresh_bar_ambient(img_url, has_track=True, playing=playing)
        if is_stream:
            bar._badge_box.visible = False
            stream_src = str(getattr(cur, "path", "") or "")
            bar._refresh_track_spectrum(stream_src if stream_src.startswith(("http://", "https://")) else "")
        else:
            bar._badge_txt.value = f"· {(cur.container or cur.codec or 'audio').upper()}"
            bar._badge_box.tooltip = cur.stream_tooltip
            bar._badge_box.visible = True
            bar._refresh_track_spectrum(cur.path)
        if bar._duration_ms <= 0 and cur.duration_ms > 0:
            bar._duration_ms = cur.duration_ms
    else:
        bar._title_txt.value = t("player.bar.no_playback")
        bar._title_txt.tooltip = None
        bar._title_txt.font_family = FONT_HEADLINE_BOLD
        bar._artist_txt.value = t("player.bar.select_downloaded_track")
        bar._artist_txt.font_family = FONT_TEXT
        bar._explicit_badge.visible = False
        if bar._marquee_title is not None:
            bar._marquee_title = None
            bar._title_marquee_seq += 1
            task = bar._title_marquee_task
            if task is not None and not task.done():
                task.cancel()
            bar._title_marquee_task = None
        if bar._last_thumb_url != "":
            bar._last_thumb_url = ""
            update_thumb_content(
                bar._thumb_box, "", box=PLAYER_THUMB_SIZE, icon_size=18
            )
        if bar._ambient_loaded_url is not None or bar._ambient_playing is not False:
            bar._refresh_bar_ambient("", has_track=False, playing=False)
        bar._badge_txt.value = ""
        bar._badge_box.tooltip = t("player.bar.format_tooltip")
        bar._badge_box.visible = False
        bar._refresh_track_spectrum("")

    bar._play_btn.icon_text.value = PIcons.PAUSE if bar.wants_playback else PIcons.PLAY
    bar._play_btn.icon_text.font_family = FONT_PHOSPHOR_FILL
    bar._play_btn.disabled = not has_queue
    bar._play_btn.opacity = 0.4 if not has_queue else 1.0
    bar._prev_btn.disabled = not has_queue
    bar._prev_btn.opacity = 0.4 if not has_queue else 1.0
    bar._next_btn.disabled = not has_queue
    bar._next_btn.opacity = 0.4 if not has_queue else 1.0

    set_icon_button_state(
        bar._shuffle_btn,
        color=ACCENT if bar.queue.shuffle else TEXT_MUTED,
        fill=bool(bar.queue.shuffle),
    )
    bar._shuffle_btn.tooltip = (
        t("player.bar.shuffle_on") if bar.queue.shuffle else t("player.bar.shuffle_off")
    )
    if hasattr(bar, "_ab_btn") and hasattr(bar, "_ab_txt"):
        ab_active = bar._ab_a_ms is not None and bar._ab_b_ms is not None
        ab_pending = bar._ab_a_ms is not None and bar._ab_b_ms is None
        bar._ab_btn.visible = ab_active or ab_pending
        bar._ab_btn.opacity = 0.4 if not has_queue else 1.0
        if ab_active:
            bar._ab_txt.value = "A–B"
            bar._ab_txt.color = ACCENT
            bar._ab_btn.border = ft.Border.all(0.8, ACCENT)
            bar._ab_btn.tooltip = t(
                "player.bar.ab_active",
                a=_fmt_ms(bar._ab_a_ms or 0),
                b=_fmt_ms(bar._ab_b_ms or 0),
            )
        elif ab_pending:
            bar._ab_txt.value = "A–"
            bar._ab_txt.color = ACCENT
            bar._ab_btn.border = ft.Border.all(0.8, ACCENT)
            bar._ab_btn.tooltip = t(
                "player.bar.ab_a_set",
                a=_fmt_ms(bar._ab_a_ms or 0),
            )
        else:
            bar._ab_txt.value = "A-B"
            bar._ab_txt.color = TEXT_MUTED
            bar._ab_btn.border = ft.Border.all(0.8, ft.Colors.TRANSPARENT)
            bar._ab_btn.tooltip = None

    if bar.queue.repeat == RepeatMode.ONE:
        set_icon_button_state(
            bar._repeat_btn,
            glyph=PIcons.REPEAT_ONCE,
            color=ACCENT,
            fill=True,
        )
        bar._repeat_btn.tooltip = t("player.bar.repeat_one")
    elif bar.queue.repeat == RepeatMode.ALL:
        set_icon_button_state(
            bar._repeat_btn,
            glyph=PIcons.REPEAT,
            color=ACCENT,
            fill=True,
        )
        bar._repeat_btn.tooltip = t("player.bar.repeat_all")
    else:
        set_icon_button_state(
            bar._repeat_btn,
            glyph=PIcons.REPEAT,
            color=TEXT_MUTED,
            fill=False,
        )
        bar._repeat_btn.tooltip = t("player.bar.repeat_off")
    if getattr(bar, "_autoplay_btn", None) is not None:
        effective = bar._effective_autoplay()
        set_icon_button_state(bar._autoplay_btn, color=ACCENT if effective else TEXT_MUTED)
        bar._autoplay_btn.icon_text.font_family = FONT_TEXT
        bar._autoplay_btn.tooltip = t("player.radio.on" if effective else "player.radio.off")
    if hasattr(bar, "_repeat_dot"):
        bar._repeat_dot.visible = bar.queue.repeat != RepeatMode.OFF

    bar._queue_count_txt.value = str(len(bar.queue.order))
    bar._metadata_btn.visible = bool(cur and not cur.is_stream and cur.path)
    if hasattr(bar, "_track_menu_btn"):
        bar._track_menu_btn.visible = cur is not None
    meta_col = getattr(bar, "_meta_col", None)
    if meta_col is not None:
        title_s = str(getattr(bar._title_txt, "value", "") or "")
        artist_s = str(getattr(bar._artist_txt, "value", "") or "")
        exp_w = 22 if getattr(bar._explicit_badge, "visible", False) else 0
        badge_w = 48 if getattr(bar._badge_box, "visible", False) else 0
        est_w = max(len(title_s) * 7.8 + exp_w, len(artist_s) * 6.6 + badge_w) + 8
        meta_col.width = min(224, max(76, int(est_w)))
    is_fav = bar._is_current_favorite()
    if hasattr(bar, "_fav_btn"):
        set_icon_button_state(
            bar._fav_btn,
            color=ACCENT if is_fav else TEXT_MUTED,
            fill=bool(is_fav),
        )
        bar._fav_btn.tooltip = (
            t("player.bar.favorite_remove") if is_fav else t("player.bar.favorite_add")
        )
    bar._sync_volume_icon()
    _sync_disc_motion(bar)
    if not bar._scrubbing:
        bar._update_progress_visual(bar._position_ms)

    try:
        bar.update()
    except Exception:
        pass
