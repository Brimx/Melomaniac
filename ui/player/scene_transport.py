"""ui/player/scene_transport.py — Progreso, volumen, marquesina del título y espectro."""

from __future__ import annotations

import asyncio

import flet as ft

from ui.components.widgets import fmt_ms as _fmt_ms, safe_update
from ui.theme.tokens import (
    PLAYER_PROGRESS_ANIM_MS,
    PLAYER_TITLE_MARQUEE_HOLD_MS,
    PLAYER_TITLE_MARQUEE_PARK_MS,
    PLAYER_TITLE_MARQUEE_SLIDE_MS,
)

_SCENE_PROGRESS_MIN_DELTA_PX = 0.75
_SCENE_CAVA_INTERVAL_S = 1.0 / 10.0


def _stop_title_marquee(scene) -> None:
    scene._title_marquee_seq += 1
    task = scene._title_marquee_task
    if task is not None and not task.done():
        task.cancel()
    scene._title_marquee_task = None


def _restart_title_marquee(scene) -> None:
    scene._stop_title_marquee()
    if scene._disposed or not scene._is_open or scene._reduce_motion_setting:
        return
    run_task = getattr(scene._page_ref, "run_task", None)
    if callable(run_task):
        try:
            scene._title_marquee_task = run_task(
                scene._run_title_marquee, scene._title_marquee_seq
            )
        except Exception:
            scene._title_marquee_task = None


async def _run_title_marquee(scene, seq: int) -> None:
    row = getattr(scene, "_title_row", None)
    if row is None:
        return
    try:
        await asyncio.sleep(PLAYER_TITLE_MARQUEE_PARK_MS / 1000.0)
        while not scene._disposed and scene._is_open and seq == scene._title_marquee_seq:
            await row.scroll_to(
                offset=-1,
                duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                curve=ft.AnimationCurve.EASE_IN_OUT,
            )
            await asyncio.sleep(
                (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_HOLD_MS) / 1000.0
            )
            if scene._disposed or not scene._is_open or seq != scene._title_marquee_seq:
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
        if scene._title_marquee_task is asyncio.current_task():
            scene._title_marquee_task = None


def _on_position(scene, pos_ms: int, dur_ms: int) -> None:
    if not scene._is_open or scene._scrubbing:
        return
    scene._update_progress(pos_ms, dur_ms)
    if scene.visible and (scene.opacity or 0.0) > 0.0:
        scene._ensure_disc_state()


def _update_progress(scene, pos_ms: int, dur_ms: int) -> None:
    frac = max(0.0, min(1.0, pos_ms / dur_ms)) if dur_ms > 0 else 0.0
    new_w = frac * scene._track_width
    pos_s = _fmt_ms(pos_ms)
    rem = max(0, dur_ms - pos_ms)
    rem_s = f"-{_fmt_ms(rem)}" if dur_ms > 0 else "-0:00"
    fill_changed = (
        scene._scrubbing
        or pos_ms == 0
        or scene._last_rendered_fill_w < 0.0
        or abs(new_w - scene._last_rendered_fill_w) >= _SCENE_PROGRESS_MIN_DELTA_PX
    )
    pos_changed = pos_s != scene._last_rendered_pos_txt
    rem_changed = rem_s != scene._last_rendered_rem_txt
    if fill_changed:
        scene._progress_fill.width = new_w
        scene._last_rendered_fill_w = new_w
    if pos_changed:
        scene._pos_txt.value = pos_s
        scene._last_rendered_pos_txt = pos_s
    if rem_changed:
        scene._rem_txt.value = rem_s
        scene._last_rendered_rem_txt = rem_s
    if fill_changed or pos_changed or rem_changed:
        if fill_changed and not pos_changed and not rem_changed:
            safe_update(scene._progress_fill)
        else:
            parent = getattr(scene, "_progress_row", None)
            if parent is not None and safe_update(parent):
                return
            if fill_changed:
                safe_update(scene._progress_fill)
            if pos_changed:
                safe_update(scene._pos_txt)
            if rem_changed:
                safe_update(scene._rem_txt)


def _on_track_size_change(scene, e: ft.LayoutSizeChangeEvent) -> None:
    try:
        w = float(e.width or 0.0)
    except (TypeError, ValueError):
        w = 0.0
    if w > 0:
        scene._track_width = w
        scene._last_rendered_fill_w = -1.0
        pos = scene._scrub_ms if scene._scrubbing else int(getattr(scene.player_bar, "position_ms", 0) or 0)
        dur = int(getattr(scene.player_bar, "duration_ms", 0) or 0)
        scene._update_progress(pos, dur)


def _x_to_ms(scene, local_x: float) -> int:
    dur = int(getattr(scene.player_bar, "duration_ms", 0) or 0)
    if dur <= 0 or scene._track_width <= 0:
        return 0
    frac = max(0.0, min(1.0, local_x / scene._track_width))
    return int(frac * dur)


def _on_progress_tap(scene, e: ft.TapEvent) -> None:
    pos = getattr(e, "local_position", None)
    x = float(getattr(pos, "x", 0.0) or 0.0)
    scene.player_bar.seek_to(scene._x_to_ms(x))


def _on_scrub_start(scene, _e) -> None:
    if int(getattr(scene.player_bar, "duration_ms", 0) or 0) <= 0:
        return
    scene._scrubbing = True
    scene._scrub_ms = int(getattr(scene.player_bar, "position_ms", 0) or 0)
    scene._progress_fill.animate = None


def _on_scrub_update(scene, e: ft.DragUpdateEvent) -> None:
    if not scene._scrubbing:
        return
    pos = getattr(e, "local_position", None)
    x = float(getattr(pos, "x", 0.0) or 0.0)
    scene._scrub_ms = scene._x_to_ms(x)
    dur = int(getattr(scene.player_bar, "duration_ms", 0) or 0)
    scene._update_progress(scene._scrub_ms, dur)


def _on_scrub_end(scene, _e) -> None:
    if not scene._scrubbing:
        return
    target = scene._scrub_ms
    scene._scrubbing = False
    scene._progress_fill.animate = ft.Animation(
        PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT
    )
    scene.player_bar.seek_to(target)


def _sync_scene_cava(scene) -> None:
    """Activa o detiene el CAVA simulado compacto (0 CPU en pausa o cerrada)."""
    cava = getattr(scene, "_scene_cava", None)
    if cava is None:
        return
    want = (
        scene._is_open
        and scene._window_focused
        and bool(getattr(scene.player_bar, "is_playing", False))
        and not scene._reduce_motion_setting
        and not scene._disposed
    )
    if not want:
        scene._scene_cava_seq += 1
        task = getattr(scene, "_scene_cava_task", None)
        if task is not None and not task.done():
            task.cancel()
        scene._scene_cava_task = None
        active = scene._is_open and not scene._reduce_motion_setting
        if scene._scene_cava_resting != active:
            scene._scene_cava_resting = active
            try:
                cava.set_resting(active=active)
                safe_update(cava)
            except Exception:
                pass
        return
    scene._scene_cava_resting = None
    task = getattr(scene, "_scene_cava_task", None)
    if task is not None and not task.done():
        return
    scene._scene_cava_seq += 1
    seq = scene._scene_cava_seq
    from ui.mobile import is_android

    cava_interval = _SCENE_CAVA_INTERVAL_S * (1.6 if is_android(scene._page_ref) else 1.0)

    async def _loop() -> None:
        phase = 0.0
        try:
            while (
                seq == scene._scene_cava_seq
                and not scene._disposed
                and scene._is_open
                and scene._window_focused
                and bool(getattr(scene.player_bar, "is_playing", False))
            ):
                spec = getattr(scene.player_bar, "_current_spectrum", None)
                pos_ms = int(getattr(scene.player_bar, "position_ms", 0) or 0)
                bar_count = getattr(cava, "_bar_count", 0)
                targets = (
                    spec.sample_at(pos_ms, bar_count)
                    if spec is not None and bar_count > 0
                    else None
                )
                cava.step(phase, playing=True, targets=targets)
                if hasattr(cava, "update_canvas"):
                    cava.update_canvas()
                else:
                    safe_update(cava)
                phase += 0.28
                await asyncio.sleep(cava_interval)
        except asyncio.CancelledError:
            return
        except Exception:
            return

    run_task = getattr(scene._page_ref, "run_task", None)
    if callable(run_task):
        try:
            scene._scene_cava_task = run_task(_loop)
        except Exception:
            scene._scene_cava_task = None


def _on_volume_change(scene, e: ft.ControlEvent) -> None:
    try:
        val = float(e.control.value or 0.0)
    except (TypeError, ValueError):
        val = 1.0
    scene.player_bar.set_volume_level(val, persist=False)


def _on_volume_change_end(scene, e: ft.ControlEvent) -> None:
    try:
        val = float(e.control.value or 0.0)
    except (TypeError, ValueError):
        val = 1.0
    scene.player_bar.set_volume_level(val, persist=True)
