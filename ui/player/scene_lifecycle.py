"""ui/player/scene_lifecycle.py — Apertura, cierre, eventos de página y estado de movimiento."""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft

from services import settings_store
from ui.components.widgets import safe_update
from ui.player.player_queue import _TAB_LETRA, _read_setting
from ui.theme.tokens import MOTION_ENTER_MS, MOTION_EXIT_MS, MOTION_PANEL_MS, is_light_theme


def _install_page_hooks(scene) -> None:
    if scene._handlers_installed:
        return
    scene._handlers_installed = True
    win = getattr(scene._page_ref, "window", None)
    if win is not None:
        scene._prev_win_handler = getattr(win, "on_event", None)
        win.on_event = scene._on_window_event
    scene._prev_key_handler = getattr(scene._page_ref, "on_keyboard_event", None)
    scene._page_ref.on_keyboard_event = scene._on_keyboard_event


def _uninstall_page_hooks(scene) -> None:
    if not scene._handlers_installed:
        return
    scene._handlers_installed = False
    win = getattr(scene._page_ref, "window", None)
    if win is not None and getattr(win, "on_event", None) == scene._on_window_event:
        win.on_event = scene._prev_win_handler
    if getattr(scene._page_ref, "on_keyboard_event", None) == scene._on_keyboard_event:
        scene._page_ref.on_keyboard_event = scene._prev_key_handler


def _on_window_event(scene, e: Any) -> None:
    if callable(scene._prev_win_handler):
        try:
            scene._prev_win_handler(e)
        except Exception:
            pass
    ev_type = getattr(e, "type", None) or getattr(e, "data", None)
    ev_name = str(getattr(ev_type, "value", ev_type) or "").lower()
    if ev_name in ("blur", "hide", "minimize"):
        scene._window_focused = False
        scene._sync_motion_state()
    elif ev_name in ("focus", "show", "restore"):
        scene._window_focused = True
        scene._sync_motion_state(force_disc=True)


def _on_keyboard_event(scene, e: ft.KeyboardEvent) -> None:
    if scene._is_open and getattr(e, "key", None) == "Escape":
        from ui.components.context_menu import dismiss_context_menu

        if not dismiss_context_menu(scene._page_ref):
            scene.close()
        return
    if callable(scene._prev_key_handler):
        scene._prev_key_handler(e)


def _reload_motion_settings(scene) -> None:
    from ui.mobile import is_compact

    scene._show_disc_setting = bool(_read_setting("get_scene_show_disc", "scene_show_disc", True))
    scene._show_amb_setting = bool(_read_setting("get_scene_ambient_bg", "scene_ambient_bg", True))
    scene._reduce_motion_setting = bool(_read_setting("get_reduce_motion", "reduce_motion", False))
    if is_compact(scene._page_ref):
        # En pantallas móviles empezamos mostrando portada + controles verticales;
        # el usuario alterna a Letra o Cola desde el dock inferior.
        scene._show_right_setting = False
    else:
        scene._show_right_setting = bool(
            _read_setting("get_scene_right_open", "scene_right_panel_open", True)
        )


def _set_background_host_visible(scene, visible: bool) -> None:
    """Oculta visualmente la app de fondo sin desmontar ni reinflar el árbol.

    Usar ``opacity=0`` en escritorio y Android evita reconstruir miles de
    controles al abrir y cerrar Reproduciendo, y conserva el scroll.
    """
    host = getattr(scene._page_ref, "_ui_scale_host", None)
    if host is None:
        return
    value = 1.0 if visible else 0.0
    if getattr(host, "opacity", None) != value:
        host.opacity = value
        safe_update(host)


def open(scene) -> None:
    if scene._disposed:
        return
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    scene._open_gen += 1
    gen = scene._open_gen
    scene._is_open = True
    scene._window_focused = True
    scene._set_background_host_visible(True)
    sync_bar = getattr(scene.player_bar, "_sync_bar_motion", None)
    if callable(sync_bar):
        sync_bar()
    scene._install_page_hooks()
    scene._reload_motion_settings()

    overlay = getattr(scene._page_ref, "overlay", None)
    was_in_overlay = isinstance(overlay, list) and scene in overlay
    if isinstance(overlay, list) and not was_in_overlay:
        menu_host = getattr(scene._page_ref, "_context_menu_host", None)
        if menu_host is not None and menu_host in overlay:
            overlay.insert(overlay.index(menu_host), scene)
        else:
            overlay.append(scene)

    reduce = scene._reduce_motion_setting
    scene.animate_opacity = (
        ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
        if scene._fade_scene and not reduce
        else None
    )
    scene._set_body_motion(None if reduce else MOTION_ENTER_MS, opening=True)
    scene.visible = True
    scene.opacity = 0.0 if scene.animate_opacity else 1.0
    if reduce:
        scene._reset_body_motion()
    else:
        scene._body.offset = ft.Offset(0, 0.04)
        scene._body.scale = ft.Scale(scale_x=0.97, scale_y=0.97)
    if hasattr(scene, "_ensure_ambient_layout"):
        scene._ensure_ambient_layout(update=False)
    prev_amb_gen = scene._amb_gen
    scene.refresh(publish=False)
    # Al reabrir (p. ej. tras pausar fuera de Reproduciendo o remontar el overlay),
    # garantiza que las manchas se re-sincronicen aunque track_sig no haya cambiado.
    if scene._amb_gen == prev_amb_gen:
        cur_item = getattr(getattr(scene.player_bar, "queue", None), "current", None)
        cur_tr = getattr(cur_item, "track", None) if cur_item is not None else None
        cur_cover = ""
        if cur_tr is not None:
            from ui.player.now_playing_scene import _display_cover_src

            cur_cover = _display_cover_src(cur_tr.img_url, cur_item.path) or (cur_tr.img_url or "")
        if cur_cover:
            scene._refresh_ambient_for_cover(cur_cover, force=True, publish=False)
    scene._apply_right_panel(animate=False, publish=False)
    scene._apply_tab_styles()
    scene._letra_view.set_active_visibility(
        scene._show_right_setting and scene._active_tab == _TAB_LETRA, publish=False
    )
    scene._sync_motion_state(reload_settings=False, publish=False, start_drivers=reduce)
    try:
        cur_scales = (settings_store.get_font_scale(), settings_store.get_ui_scale())
        if getattr(scene, "_applied_scales", None) != cur_scales:
            from ui.components.widgets import _rescale_control_tree

            _rescale_control_tree([scene], cur_scales[0], cur_scales[1])
            scene._applied_scales = cur_scales
    except Exception:
        pass
    if was_in_overlay:
        scene._safe_update()
    else:
        scene._safe_page_update()

    if reduce:
        scene._sync_motion_state(reload_settings=False, force_disc=True, publish=True)
        scene._set_background_host_visible(False)
    else:
        run_task = getattr(scene._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(scene._reveal_open, gen)
                return
            except Exception:
                pass
        scene.opacity = 1.0
        scene._reset_body_motion()
        scene._sync_motion_state(reload_settings=False, force_disc=True, publish=True)
        scene._set_background_host_visible(False)


async def _reveal_open(scene, gen: int) -> None:
    await asyncio.sleep(0.016)
    if gen != scene._open_gen or not scene._is_open:
        return
    scene.opacity = 1.0
    scene._reset_body_motion()
    scene._sync_motion_state(reload_settings=False, publish=True)
    # El giro y la deriva no esperan aquí: MotionDriver confirma el montaje.
    await asyncio.sleep(MOTION_ENTER_MS / 1000.0)
    if gen == scene._open_gen and scene._is_open:
        scene._set_background_host_visible(False)


def _set_body_motion(scene, duration_ms: int | None, *, opening: bool = True) -> None:
    """Anima posición y escala sin añadir otra capa de opacidad."""
    scene._body.animate_opacity = None
    if duration_ms is None:
        scene._body.animate_offset = None
        scene._body.animate_scale = None
        return
    curve = ft.AnimationCurve.EASE_OUT if opening else ft.AnimationCurve.EASE_IN_OUT
    anim = ft.Animation(duration_ms, curve)
    scene._body.animate_offset = anim
    scene._body.animate_scale = anim


def _reset_body_motion(scene) -> None:
    scene._body.offset = ft.Offset(0, 0)
    scene._body.scale = ft.Scale(scale_x=1.0, scale_y=1.0)


def close(scene) -> None:
    if not scene._is_open:
        return
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    scene._open_gen += 1
    gen = scene._open_gen
    scene._is_open = False
    scene._set_background_host_visible(True)
    scene._stop_title_marquee()
    scene._letra_view.set_active_visibility(False)
    scene._sync_motion_state()
    sync_bar = getattr(scene.player_bar, "_sync_bar_motion", None)
    if callable(sync_bar):
        sync_bar(refresh_progress=True)

    reduce = bool(_read_setting("get_reduce_motion", "reduce_motion", False))
    scene.animate_opacity = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT) if scene._fade_scene and not reduce else None
    scene._set_body_motion(None if reduce else MOTION_EXIT_MS, opening=False)
    scene.opacity = 0.0 if scene.animate_opacity else 1.0
    if not reduce:
        scene._body.offset = ft.Offset(0, 0.03)
        scene._body.scale = ft.Scale(scale_x=0.97, scale_y=0.97)
    scene._safe_update()
    if reduce:
        scene._detach_from_overlay()
        return
    run_task = getattr(scene._page_ref, "run_task", None)
    if callable(run_task):
        try:
            run_task(scene._hide_after_close, gen, MOTION_EXIT_MS)
            return
        except Exception:
            pass
    scene._detach_from_overlay()


def _detach_from_overlay(scene) -> None:
    scene.visible = False
    scene._safe_update()


async def _hide_after_close(scene, gen: int, delay_ms: int = MOTION_PANEL_MS) -> None:
    await asyncio.sleep(delay_ms / 1000)
    if gen != scene._open_gen or scene._is_open:
        return
    scene._detach_from_overlay()


def dispose(scene) -> None:
    scene._disposed = True
    scene._is_open = False
    scene._set_background_host_visible(True)
    overlay = getattr(scene._page_ref, "overlay", None)
    if isinstance(overlay, list) and scene in overlay:
        try:
            overlay.remove(scene)
        except ValueError:
            pass
    cava_task = getattr(scene, "_scene_cava_task", None)
    if cava_task is not None and not cava_task.done():
        cava_task.cancel()
    scene._scene_cava_task = None
    scene._stop_title_marquee()
    scene._disc.set_spinning(False)
    scene._sync_ambient_motion(False)
    scene._uninstall_page_hooks()
    scene.player_bar.unsubscribe(scene.refresh)
    unsub_pos = getattr(scene.player_bar, "unsubscribe_position", None)
    if callable(unsub_pos):
        unsub_pos(scene._on_position)
    scene._letra_view.dispose()


def _should_spin_disc(scene) -> bool:
    return (
        scene._is_open
        and scene._window_focused
        and bool(getattr(scene.player_bar, "is_playing", False))
        and scene._show_disc_setting
        and not scene._reduce_motion_setting
        and bool(getattr(scene._left_col, "visible", True))
    )


def _ensure_disc_state(scene) -> None:
    """Vigilante único del disco (A3): garantiza giro siempre que suene con foco y disco visible."""
    want = scene._should_spin_disc()
    ensure_fn = getattr(scene._disc, "ensure_spinning", None)
    if callable(ensure_fn):
        ensure_fn(want)
    else:
        scene._disc.set_spinning(want)


def _sync_motion_state(
    scene,
    *,
    force_disc: bool = False,
    reload_settings: bool = True,
    publish: bool = True,
    start_drivers: bool = True,
) -> None:
    if reload_settings:
        scene._reload_motion_settings()
    show_disc = scene._show_disc_setting
    scene._disc_holder.visible = show_disc
    if start_drivers:
        want_spin = scene._should_spin_disc()
        scene._ensure_disc_state()
        if force_disc and want_spin and hasattr(scene._disc, "refresh_spin"):
            scene._disc.refresh_spin()
    if hasattr(scene, "_sleeve_scale_wrap"):
        playing_now = bool(getattr(scene.player_bar, "is_playing", False))
        target_scale = 1.0 if (playing_now or scene._reduce_motion_setting) else 0.92
        cur_s = getattr(scene._sleeve_scale_wrap.scale, "scale", None)
        if cur_s != target_scale:
            scene._sleeve_scale_wrap.scale = ft.Scale(target_scale)
            if publish:
                safe_update(scene._sleeve_scale_wrap)
    if start_drivers:
        scene._sync_scene_cava()

    show_amb = scene._show_amb_setting and not is_light_theme()
    reduce = scene._reduce_motion_setting
    scene._cover_switcher.duration = 0 if reduce else MOTION_ENTER_MS
    scene._cover_switcher.reverse_duration = 0 if reduce else MOTION_EXIT_MS
    scene._ascii_layer.visible = show_amb and bool(scene._ascii_txt.value)
    has_glow = show_amb and scene._amb_active_pair is not None
    scene._amb_blobs.visible = has_glow
    scene._amb_host.visible = show_amb and bool(scene._amb_blur_img.visible)
    if start_drivers:
        scene._sync_ambient_motion(
            has_glow
            and scene._is_open
            and scene._window_focused
            and bool(getattr(scene.player_bar, "is_playing", False))
            and not reduce
        )
    if publish:
        scene._safe_update()
