"""ui/player/scene_panel.py — Panel derecho: disposición, pestañas, cola y transiciones."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t, tn
from core.playback import PlayableTrack
from services import settings_store
from ui.components.widgets import safe_update
from ui.player.player_queue import (
    QUEUE_RENDER_WINDOW,
    QUEUE_ROW_H,
    _TAB_COLA,
    _TAB_LETRA,
    _VALID_TABS,
    _save_queue_prefs,
    build_queue_row,
)
from ui.player.scene_metrics import (
    _BODY_PAD_X,
    _COVER_ART_SIZE,
    _COVER_FRAME_PAD,
    _COVER_SIZE,
    _DISC_PEEK,
    _DISC_SIZE,
    _LANDSCAPE_CHROME_H,
    _LANDSCAPE_MAX_H,
    _LANDSCAPE_TOP,
    _LEFT_COL_W,
    _RIGHT_COL_W,
)
from ui.theme.fonts import FONT_TEXT
from ui.theme.tokens import (
    ACCENT,
    BORDER_MUTED,
    MOTION_ENTER_MS,
    MOTION_EXIT_MS,
    MOTION_PANEL_MS,
    SCENE_COMPACT_MAX_W,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_5,
    SPACE_7,
    TEXT_MUTED,
)


def _persist_right_open(scene, is_open: bool) -> None:
    setter = getattr(settings_store, "set_scene_right_open", None)
    if callable(setter):
        try:
            setter(is_open)
        except Exception:
            pass


def toggle_panel(scene, tab: str) -> None:
    """Alterna Letra o Cola: pulsar el activo cierra; pulsar el otro cambia."""
    normalized = str(tab or _TAB_LETRA).lower()
    if normalized not in _VALID_TABS:
        normalized = _TAB_LETRA
    if scene._show_right_setting and scene._active_tab == normalized:
        scene._close_right_panel()
        return

    was_open = scene._show_right_setting
    tab_changed = normalized != scene._active_tab
    scene._active_tab = normalized
    if tab_changed:
        _save_queue_prefs(tab=normalized)
    scene._show_right_setting = True
    if not was_open:
        scene._persist_right_open(True)

    if scene._active_tab == _TAB_COLA and scene._queue_dirty:
        scene._refresh_queue_view(update=False)
    scene._letra_view.set_active_visibility(scene._is_open and scene._active_tab == _TAB_LETRA, publish=False)

    if was_open and tab_changed:
        scene._sync_mode_dock_styles(update=False)
        scene._crossfade_tabs()
        scene._safe_update()
    else:
        scene._apply_tab_styles()
        scene._apply_right_panel()


def _close_right_panel(scene) -> None:
    if not scene._show_right_setting:
        return
    scene._show_right_setting = False
    scene._persist_right_open(False)
    scene._letra_view.set_active_visibility(False)
    scene._apply_right_panel()


def _toggle_right_panel(scene) -> None:
    """Compatibilidad: alterna la visibilidad del panel actual."""
    scene.toggle_panel(scene._active_tab)


def _on_scene_resize(scene, e: ft.LayoutSizeChangeEvent) -> None:
    """Reacomoda las columnas cuando cambia el ancho de la escena."""
    width = float(getattr(e, "width", 0) or 0)
    height = float(getattr(e, "height", 0) or 0)
    scene._layout_ambient(width, height)
    if width <= 0:
        return
    same_width = abs(width - scene._scene_w) < 4
    same_height = abs(height - scene._scene_h) < 4
    scene._scene_h = height
    # En horizontal la portada depende del alto; en vertical basta el ancho.
    if same_width and (same_height or not (scene._landscape or _wants_landscape(scene))):
        return
    scene._scene_w = width
    scene._apply_right_panel()


def _wants_landscape(scene) -> bool:
    """Móvil girado: no cabe la portada encima de los controles."""
    return (
        hasattr(scene, "_dock_center")
        and 0 < scene._scene_h < _LANDSCAPE_MAX_H
        and scene._scene_w > scene._scene_h
    )


def _sync_dock_placement(scene, *, landscape: bool, show_right: bool) -> bool:
    """Ubica ``_mode_dock`` en la columna derecha en horizontal (sin panel abierto) o abajo."""
    body_col = getattr(scene._body, "content", None)
    if not isinstance(body_col, ft.Column):
        return False
    dock = scene._mode_dock
    info_col = getattr(scene, "_landscape_info_col", None)
    dock_in_right = bool(landscape and not show_right and info_col is not None)

    changed = False
    if dock_in_right:
        if dock in body_col.controls:
            body_col.controls.remove(dock)
            changed = True
        if dock not in info_col.controls:
            info_col.controls.append(dock)
            changed = True
    else:
        if info_col is not None and dock in info_col.controls:
            info_col.controls.remove(dock)
            changed = True
        if dock not in body_col.controls:
            body_col.controls.append(dock)
            changed = True
    return changed


def _sync_orientation(scene) -> bool:
    """Portada a la izquierda y controles a la derecha al girar; devuelve si cambió."""
    landscape = _wants_landscape(scene)
    if landscape == scene._landscape:
        return False
    scene._landscape = landscape
    slot = scene._cover_slot
    scene._dock_center.content = scene._output_device_btn
    if landscape:
        slot.expand = 1
        slot.padding = ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2)
        slot.alignment = ft.Alignment.CENTER
        info_col = ft.Column(
            controls=list(scene._info_controls),
            expand=True,
            spacing=SPACE_2,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        scene._landscape_info_col = info_col
        info_wrap = ft.Container(
            expand=1,
            padding=ft.Padding.only(right=SPACE_2),
            alignment=ft.Alignment.CENTER,
            content=info_col,
        )
        content: ft.Control = ft.Row(
            controls=[slot, info_wrap],
            spacing=SPACE_4,
            expand=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    else:
        slot.expand = True
        slot.padding = ft.Padding.only(top=14)
        slot.alignment = ft.Alignment.TOP_CENTER
        scene._landscape_info_col = None
        content = ft.Column(
            controls=scene._portrait_controls,
            spacing=SPACE_1,
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
    scene._mode_dock.padding = ft.Padding.only(
        top=SPACE_1 if landscape else SPACE_3, left=SPACE_1, right=SPACE_1,
        bottom=0 if landscape else SPACE_2,
    )
    scene._left_col.max_width = None if landscape else _LEFT_COL_W
    scene._left_col.alignment = ft.Alignment.CENTER if landscape else ft.Alignment.BOTTOM_CENTER
    scene._scene_swipe_detector.content = content
    return True


def _apply_right_panel(scene, *, animate: bool = True, publish: bool = True) -> None:
    """Reparte el ancho entre reproductor y panel Letra/Cola.

    En escritorio conviven en dos columnas; por debajo de
    ``SCENE_COMPACT_MAX_W`` el panel ocupa todo el ancho con una
    mini-cabecera de pista y el mismo dock inferior de dos botones.
    """
    from ui.mobile import is_android, is_compact

    show = scene._show_right_setting
    reduce = scene._reduce_motion_setting or not animate
    col = scene._right_col
    mobile_compact = is_compact(scene._page_ref)
    compact = (0 < scene._scene_w < SCENE_COMPACT_MAX_W) or mobile_compact
    scene._right_gen += 1
    gen = scene._right_gen

    rotated = _sync_orientation(scene)
    dock_moved = _sync_dock_placement(scene, landscape=scene._landscape, show_right=show)
    scene._sync_mode_dock_styles(update=publish and not (rotated or dock_moved))

    # En pantallas estrechas escalamos funda + vinilo: en horizontal el disco
    # asoma a la derecha de la funda con aire para el scale=1.0 al reproducir;
    # en vertical asoma por debajo manteniendo simetría horizontal.
    if mobile_compact or (0 < scene._scene_w < 520):
        avail_w = scene._scene_w if scene._scene_w > 0 else float(getattr(scene._page_ref, "width", 390) or 390)
        show_disc = bool(scene._show_disc_setting)
        if scene._landscape:
            free_h = max(120.0, scene._scene_h - _LANDSCAPE_CHROME_H)
            half_w = max(140.0, (avail_w - 2 * SPACE_4 - SPACE_4) / 2.0 - 2 * SPACE_3)
            cov_sz = int(
                max(
                    120,
                    min(
                        220,
                        free_h * 0.84,
                        half_w / (1.24 if show_disc else 1.0),
                    ),
                )
            )
            art_sz = cov_sz - 2 * _COVER_FRAME_PAD
            peek = int(round(cov_sz * 0.24)) if show_disc else 0
            disc_sz = int(round(cov_sz * 0.90))
            disc_scale = disc_sz / float(_DISC_SIZE)
            scene._cover_box.width = cov_sz
            scene._cover_box.height = cov_sz
            scene._cover_box.top = 0
            scene._cover_box.left = 0
            scene._cover_thumb.width = art_sz
            scene._cover_thumb.height = art_sz
            scene._disc_holder.visible = show_disc
            scene._disc_holder.scale = disc_scale
            scene._disc_holder.left = cov_sz + peek - (_DISC_SIZE * (1.0 + disc_scale) / 2.0)
            scene._disc_holder.top = (cov_sz - _DISC_SIZE) / 2.0
            scene._sleeve_stack.width = cov_sz + peek
            scene._sleeve_stack.height = cov_sz
        else:
            cov_sz = max(196, min(300, int(avail_w - 72)))
            art_sz = cov_sz - 2 * _COVER_FRAME_PAD
            peek = int(round(cov_sz * 0.24)) if show_disc else 0
            disc_sz = int(round(cov_sz * 0.90))
            disc_scale = disc_sz / float(_DISC_SIZE)
            scene._cover_box.width = cov_sz
            scene._cover_box.height = cov_sz
            scene._cover_box.top = 0
            scene._cover_box.left = 0
            scene._cover_thumb.width = art_sz
            scene._cover_thumb.height = art_sz
            scene._disc_holder.visible = show_disc
            scene._disc_holder.scale = disc_scale
            scene._disc_holder.left = (cov_sz - _DISC_SIZE) / 2.0
            scene._disc_holder.top = cov_sz + peek - (_DISC_SIZE * (1.0 + disc_scale) / 2.0)
            scene._sleeve_stack.width = cov_sz
            scene._sleeve_stack.height = cov_sz + peek
    else:
        scene._cover_box.width = _COVER_SIZE
        scene._cover_box.height = _COVER_SIZE
        scene._cover_box.top = _DISC_PEEK
        scene._cover_box.left = 0
        scene._cover_thumb.width = _COVER_ART_SIZE
        scene._cover_thumb.height = _COVER_ART_SIZE
        scene._disc_holder.visible = scene._show_disc_setting
        scene._disc_holder.scale = 1.0
        scene._disc_holder.left = (_COVER_SIZE - _DISC_SIZE) / 2
        scene._disc_holder.top = 0
        scene._sleeve_stack.width = _COVER_SIZE
        scene._sleeve_stack.height = _COVER_SIZE + _DISC_PEEK

    # El handle superior centrado (swipe-down) es solo de móvil/Android;
    # en escritorio se mantiene siempre la × en la esquina superior
    # izquierda, también con la ventana estrecha (compact por ancho).
    from ui.mobile import is_mobile_preview

    android = is_android(scene._page_ref)
    mobile_mode = android or is_mobile_preview()
    # A4: sin «×» en móvil/Android (cierre por tirador discreto/swipe-down/Atrás)
    # y sin padding inferior manual extra — SafeArea ubica Letra/Cola automáticamente.
    scene._close_btn_wrap.visible = not mobile_mode
    scene._drag_handle_wrap.visible = mobile_mode
    scene._body.padding = (
        ft.Padding.only(left=SPACE_4, right=SPACE_4, top=36 if mobile_mode else 44, bottom=SPACE_4)
        if compact
        else ft.Padding.symmetric(horizontal=_BODY_PAD_X, vertical=SPACE_5)
    )
    if scene._landscape:
        scene._body.padding = ft.Padding.only(
            left=SPACE_4, right=SPACE_4, top=_LANDSCAPE_TOP, bottom=SPACE_2,
        )
    if (rotated or dock_moved) and publish:
        # Un solo parche: las piezas cambian de contenedor entre columna y dock.
        safe_update(scene._body)
    was_left_visible = bool(scene._left_col.visible)
    new_left_visible = not (compact and show)
    scene._columns_row.spacing = 0 if compact else SPACE_7
    scene._left_col.visible = new_left_visible
    scene._left_col.width = None if compact else _LEFT_COL_W
    scene._left_col.expand = True if compact else None
    scene._right_inner.width = None if compact else _RIGHT_COL_W
    scene._compact_header.visible = bool(compact and show)
    if publish:
        safe_update(scene._compact_header)

    if was_left_visible and not new_left_visible:
        # En compacto al abrir Letra/Cola Flutter desmonta _left_col:
        # pausar en el ángulo real evita que al volver nazca detenido o acelerado.
        scene._disc.set_spinning(False)

    def _schedule_disc_resume() -> None:
        if was_left_visible or not new_left_visible:
            return
        if not scene._should_spin_disc():
            scene._disc.set_spinning(False)
            return
        run_task = getattr(scene._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(scene._resume_disc_after_remount, gen)
                return
            except Exception:
                pass
        scene._disc.set_spinning(True)

    if show and scene._active_tab == _TAB_COLA and scene._queue_dirty:
        scene._refresh_queue_view(update=False)

    if not show:
        if not compact and col.visible and not reduce:
            run_task = getattr(scene._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    anim_out = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT)
                    col.animate = anim_out
                    col.animate_opacity = anim_out
                    col.animate_offset = anim_out
                    col.width = 0
                    col.opacity = 0.0
                    col.offset = ft.Offset(0.03, 0)
                    safe_update(col)
                    safe_update(scene._left_col)
                    run_task(scene._hide_right_panel, gen)
                    return
                except Exception:
                    pass
        col.animate = None
        col.animate_opacity = None
        col.animate_offset = None
        col.expand = True if compact else None
        col.width = None if compact else 0
        col.opacity = 0.0
        col.offset = ft.Offset(0, 0)
        col.visible = False
        if publish:
            safe_update(col)
            safe_update(scene._left_col)
        _schedule_disc_resume()
        return

    if compact:
        col.expand = True
        col.width = None
        col.animate = None
        if reduce:
            col.animate_opacity = None
            col.animate_offset = None
            col.opacity = 1.0
            col.offset = ft.Offset(0, 0)
            col.visible = True
            if publish:
                safe_update(col)
                safe_update(scene._left_col)
            return
        anim_in = ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT)
        col.animate_opacity = anim_in
        col.animate_offset = anim_in
        if not col.visible:
            col.opacity = 0.0
            col.offset = ft.Offset(0, 0.04)
            col.visible = True
            safe_update(col)
            safe_update(scene._left_col)
            run_task = getattr(scene._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(scene._reveal_compact_panel, gen)
                    return
                except Exception:
                    pass
        col.opacity = 1.0
        col.offset = ft.Offset(0, 0)
        col.visible = True
        safe_update(col)
        safe_update(scene._left_col)
        return

    col.expand = None
    if col.visible and col.width == _RIGHT_COL_W:
        col.offset = ft.Offset(0, 0)
        col.opacity = 1.0
        if publish:
            safe_update(col)
            safe_update(scene._left_col)
        return

    anim_panel = None if reduce else ft.Animation(
        MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT
    )
    col.animate = anim_panel
    col.animate_opacity = anim_panel
    col.animate_offset = anim_panel
    col.width = _RIGHT_COL_W if reduce else 0
    col.opacity = 1.0 if reduce else 0.0
    col.offset = ft.Offset(0, 0) if reduce else ft.Offset(0.03, 0)
    col.visible = True
    if publish:
        safe_update(col)
        safe_update(scene._left_col)
    if reduce:
        return
    run_task = getattr(scene._page_ref, "run_task", None)
    if callable(run_task):
        try:
            run_task(scene._reveal_right_panel, gen)
            return
        except Exception:
            pass
    scene._reveal_right_panel_now()


def _reveal_right_panel_now(scene) -> None:
    scene._right_col.width = _RIGHT_COL_W
    scene._right_col.opacity = 1.0
    scene._right_col.offset = ft.Offset(0, 0)
    safe_update(scene._right_col)


async def _reveal_right_panel(scene, gen: int) -> None:
    await asyncio.sleep(0.05)
    if gen != scene._right_gen or not scene._show_right_setting:
        return
    scene._reveal_right_panel_now()


async def _reveal_compact_panel(scene, gen: int) -> None:
    await asyncio.sleep(0.05)
    if gen != scene._right_gen or not scene._show_right_setting:
        return
    scene._right_col.opacity = 1.0
    scene._right_col.offset = ft.Offset(0, 0)
    safe_update(scene._right_col)


async def _resume_disc_after_remount(scene, gen: int) -> None:
    """Espera un frame tras remontar `_left_col` para iniciar el giro a 1x."""
    await asyncio.sleep(0.05)
    if gen != scene._right_gen or scene._disposed:
        return
    scene._disc.set_spinning(scene._should_spin_disc())


async def _hide_right_panel(scene, gen: int) -> None:
    await asyncio.sleep(MOTION_EXIT_MS / 1000)
    if gen != scene._right_gen or scene._show_right_setting:
        return
    scene._right_col.visible = False
    scene._right_col.offset = ft.Offset(0, 0)
    safe_update(scene._right_col)


def _apply_tab_styles(scene) -> None:
    scene._sync_mode_dock_styles(update=False)
    show_cola = scene._active_tab == _TAB_COLA
    scene._cola_view.visible = show_cola
    scene._cola_view.opacity = 1.0 if show_cola else 0.0
    scene._cola_view.offset = ft.Offset(0, 0)
    scene._letra_view.visible = not show_cola
    scene._letra_view.opacity = 0.0 if show_cola else 1.0
    scene._letra_view.offset = ft.Offset(0, 0)


def set_tab(scene, tab: str) -> None:
    normalized = str(tab or _TAB_LETRA).lower()
    if normalized not in _VALID_TABS:
        normalized = _TAB_LETRA
    if normalized == scene._active_tab:
        scene._sync_mode_dock_styles()
        return
    scene._active_tab = normalized
    _save_queue_prefs(tab=normalized)
    scene._sync_mode_dock_styles(update=False)
    if scene._show_right_setting and scene._active_tab == _TAB_COLA and scene._queue_dirty:
        scene._refresh_queue_view(update=False)
    scene._letra_view.set_active_visibility(
        scene._is_open and scene._show_right_setting and scene._active_tab == _TAB_LETRA, publish=False
    )
    scene._crossfade_tabs()
    scene._safe_update()


def _crossfade_tabs(scene) -> None:
    """Cruza Cola/Letra con desplazamiento corto y opacidad sin reparentar."""
    show_cola = scene._active_tab == _TAB_COLA
    incoming = scene._cola_view if show_cola else scene._letra_view
    outgoing = scene._letra_view if show_cola else scene._cola_view
    if incoming is outgoing:
        return

    scene._tab_gen += 1
    gen = scene._tab_gen
    if scene._reduce_motion_setting:
        incoming.animate_opacity = None
        incoming.animate_offset = None
        outgoing.animate_opacity = None
        outgoing.animate_offset = None
        incoming.visible = True
        incoming.opacity = 1.0
        incoming.offset = ft.Offset(0, 0)
        outgoing.visible = False
        outgoing.opacity = 0.0
        outgoing.offset = ft.Offset(0, 0)
        return

    dx = 0.03 if show_cola else -0.03
    incoming.animate_opacity = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
    incoming.animate_offset = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
    outgoing.animate_opacity = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT)
    outgoing.animate_offset = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT)
    incoming.visible = True
    incoming.opacity = 0.0
    incoming.offset = ft.Offset(dx, 0)
    outgoing.visible = True
    outgoing.opacity = 0.0
    outgoing.offset = ft.Offset(-dx, 0)

    run_task = getattr(scene._page_ref, "run_task", None)
    if callable(run_task):
        try:
            run_task(scene._reveal_tab, gen, incoming, outgoing)
            return
        except Exception:
            pass
    scene._reveal_tab_now(incoming, outgoing)


def _reveal_tab_now(scene, incoming: ft.Control, outgoing: ft.Control) -> None:
    incoming.opacity = 1.0
    incoming.offset = ft.Offset(0, 0)
    outgoing.visible = False
    outgoing.offset = ft.Offset(0, 0)
    safe_update(incoming)
    safe_update(outgoing)


async def _reveal_tab(scene, gen: int, incoming: ft.Control, outgoing: ft.Control) -> None:
    await asyncio.sleep(0.05)
    if gen != scene._tab_gen:
        return
    incoming.opacity = 1.0
    incoming.offset = ft.Offset(0, 0)
    safe_update(incoming)
    await asyncio.sleep(MOTION_EXIT_MS / 1000)
    if gen != scene._tab_gen:
        return
    outgoing.visible = False
    outgoing.offset = ft.Offset(0, 0)
    safe_update(outgoing)


def _refresh_queue_view(scene, *, update: bool = True) -> None:
    q = scene.player_bar.queue
    items = q.ordered_tracks()
    cur: PlayableTrack | None = q.current
    cur_pos = int(getattr(q, "pos", -1))

    ap_on = scene.player_bar._effective_autoplay()
    if hasattr(scene, "_queue_autoplay_btn"):
        scene._queue_autoplay_btn.icon_text.color = ACCENT if ap_on else TEXT_MUTED
        scene._queue_autoplay_btn.icon_text.font_family = FONT_TEXT
        scene._queue_autoplay_btn.border = ft.Border.all(1, ACCENT if ap_on else BORDER_MUTED)
        scene._queue_autoplay_btn.tooltip = t("player.radio.on" if ap_on else "player.radio.off")
    render_limit = int(getattr(scene, "_queue_render_limit", QUEUE_RENDER_WINDOW) or QUEUE_RENDER_WINDOW)
    queue_sig = (
        tuple((id(pt), pt.path, pt.track.id) for pt in items),
        id(cur) if cur is not None else None,
        ap_on,
        render_limit,
    )
    if not scene._queue_dirty and queue_sig == scene._last_queue_sig:
        return
    scene._queue_dirty = False
    scene._last_queue_sig = queue_sig

    scene._queue_row_gen += 1
    gen_prefix = f"np{scene._queue_row_gen}"
    scene._queue_count_txt.value = tn(
        "player.queue.track_count_one",
        "player.queue.track_count_other",
        len(items),
    )
    if not items:
        scene._queue_render_limit = QUEUE_RENDER_WINDOW
        render_limit = QUEUE_RENDER_WINDOW
    if len(items) > render_limit:
        start = max(0, cur_pos - 10) if cur_pos >= 0 else 0
        end = min(len(items), start + render_limit)
        start = max(0, end - render_limit)
    else:
        start, end = 0, len(items)
    remaining = max(0, len(items) - (end - start))
    scene._queue_window_offset = start
    rows: list[ft.Control] = []
    for idx in range(start, end):
        row_ctrl = build_queue_row(
            idx,
            items[idx],
            items[idx] is cur,
            scene.player_bar,
            reorderable=True,
            key_prefix=gen_prefix,
        )
        if cur_pos >= 0 and idx < cur_pos:
            row_ctrl.opacity = 0.55
        rows.append(row_ctrl)
    scene._queue_list.controls = rows
    scene._queue_empty.visible = not items
    scene._queue_list.visible = bool(items)
    show_more_btn = getattr(scene, "_queue_show_more_btn", None)
    show_more_txt = getattr(scene, "_queue_show_more_txt", None)
    if show_more_btn is not None:
        show_more_btn.visible = remaining > 0
        if remaining > 0 and show_more_txt is not None:
            show_more_txt.value = t("player.queue.show_more", n=remaining)
    if update:
        safe_update(scene._queue_count_txt)
        safe_update(scene._queue_list)
        safe_update(scene._queue_empty)
        if show_more_btn is not None:
            safe_update(show_more_btn)
    # Posiciona la pista actual arriba para ver las siguientes de inmediato;
    # al deslizar hacia arriba queda accesible el historial de pistas anteriores.
    if cur_pos >= start and scene._is_open:
        target_px = float((cur_pos - start) * QUEUE_ROW_H)
        run_task = getattr(scene._page_ref, "run_task", None)
        if callable(run_task):
            async def _scroll_to_current(px: float = target_px) -> None:
                try:
                    await asyncio.sleep(0.03)
                    if not scene._disposed and scene._is_open:
                        await scene._queue_list.scroll_to(offset=px, duration=0)
                except Exception:
                    pass

            try:
                run_task(_scroll_to_current)
            except Exception:
                pass


def _on_queue_show_more_click(scene, _e=None) -> None:
    scene._queue_render_limit = int(getattr(scene, "_queue_render_limit", QUEUE_RENDER_WINDOW)) + QUEUE_RENDER_WINDOW
    scene._queue_dirty = True
    scene._refresh_queue_view(update=True)


def _on_reorder(scene, e: ft.OnReorderEvent) -> None:
    from ui.components.widgets import haptic

    haptic(scene._page_ref, "medium")
    old_idx = getattr(e, "old_index", None)
    new_idx = getattr(e, "new_index", None)
    if old_idx is None or new_idx is None:
        return
    base = scene._queue_window_offset
    scene.player_bar.move_queue_item(base + int(old_idx), base + int(new_idx))
