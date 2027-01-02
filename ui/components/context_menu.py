"""Menús contextuales OLED bajo demanda para filas, tarjetas y enlaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Sequence

import flet as ft

from core.i18n import t
from ui.components.widgets import (
    control_page,
    paper_border,
    paper_shadow,
    popover_shadow,
    safe_update,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    BG_HOVER,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_ROW,
    DECOR_LINE,
    ERROR_COL,
    FS_META,
    MOTION_HOVER_MS,
    OVERLAY_14,
    PAPER_LIFT_SM,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_0,
    SPACE_2,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


@dataclass(frozen=True)
class ContextMenuAction:
    """Acción declarativa para menús contextuales OLED."""

    label: str
    icon: str | None = None
    on_click: Callable[[], Any] | None = None
    disabled: bool = False
    danger: bool = False
    visible: bool = True
    divider_before: bool = False
    heading_before: str | None = None
    opens_app: bool = False  # abre una vista o un diálogo: no cabe en el mini


def _menu_heading(label: str) -> ft.Text:
    return ft.Text(
        label, size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE,
        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
    )


def _resolve_actions(
    actions: Sequence[ContextMenuAction] | Callable[[], Sequence[ContextMenuAction]],
) -> list[ContextMenuAction]:
    resolved = actions() if callable(actions) else actions
    return [a for a in resolved if a.visible]


def _invoke_menu_action(action: ContextMenuAction) -> None:
    if action.disabled or action.on_click is None:
        return
    action.on_click()


def _menu_action_color(action: ContextMenuAction) -> str:
    if action.disabled:
        return DECOR_LINE
    if action.danger:
        return ERROR_COL
    return TEXT_PRIMARY


def _menu_action_icon(action: ContextMenuAction, color: str) -> ft.Control | None:
    if not action.icon:
        return None
    is_glyph = len(action.icon) == 1 and ord(action.icon) >= 0xE000
    if is_glyph:
        return app_icon(action.icon, size=15, color=color)
    return ft.Icon(action.icon, size=15, color=color)


def build_popup_menu_items(
    actions: Sequence[ContextMenuAction],
) -> list[ft.PopupMenuItem]:
    """Construye ``PopupMenuItem`` estilizados con tokens OLED e iconos Phosphor."""
    items: list[ft.PopupMenuItem] = []
    for action in actions:
        if not action.visible:
            continue
        if action.divider_before and items:
            items.append(
                ft.PopupMenuItem(
                    content=ft.Divider(height=1, color=BORDER_ROW),
                    height=9,
                    disabled=True,
                )
            )
        if action.heading_before:
            items.append(ft.PopupMenuItem(
                content=_menu_heading(action.heading_before),
                disabled=True,
            ))
        color = _menu_action_color(action)
        row_controls: list[ft.Control] = []
        ico = _menu_action_icon(action, color)
        if ico is not None:
            row_controls.append(ico)
        row_controls.append(
            ft.Text(
                action.label,
                size=12,
                color=color,
                font_family=FONT_TEXT,
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            )
        )
        items.append(
            ft.PopupMenuItem(
                content=ft.Row(
                    controls=row_controls,
                    spacing=SPACE_2,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                height=34,
                padding=ft.Padding.symmetric(horizontal=12, vertical=4),
                disabled=action.disabled,
                on_click=lambda _e, act=action: _invoke_menu_action(act),
            )
        )
    return items


_DEFAULT_TOOLTIP = object()


def build_context_menu_button(
    actions: Sequence[ContextMenuAction] | Callable[[], Sequence[ContextMenuAction]],
    *,
    tooltip: Any = _DEFAULT_TOOLTIP,
    icon: str = PIcons.DOTS_THREE_VERTICAL,
    icon_size: float = 16,
    icon_color: str = TEXT_MUTED,
    width: float = 28,
    height: float = 28,
    compact_target: bool = True,
    visible: bool = True,
    title: str | None = None,
    get_page: Callable[[], ft.Page | None] | None = None,
) -> ft.GestureDetector:
    """Botón «⋮» OLED ligero que abre ``show_context_menu`` bajo demanda."""
    if tooltip is _DEFAULT_TOOLTIP:
        tooltip = t("components.context_menu.more_options")
    from ui.mobile import is_compact
    from ui.theme.tokens import MOBILE_TOUCH_TARGET

    _pg = get_page() if get_page is not None else None
    if is_compact(_pg) and compact_target:
        width = max(float(width), float(MOBILE_TOUCH_TARGET))
        height = max(float(height), float(MOBILE_TOUCH_TARGET))
        visible = True
    ico_ctrl = app_icon(icon, size=icon_size, color=icon_color)
    tap_pos: dict[str, float | None] = {"x": None, "y": None}

    def _open_menu(
        page: ft.Page | None = None,
        *,
        x: float | None = None,
        y: float | None = None,
    ) -> ft.Control | None:
        target_page = (
            page
            or (get_page() if get_page is not None else None)
            or control_page(btn)
            or control_page(box)
        )
        return show_context_menu(
            target_page,
            actions,
            title=title,
            x=tap_pos["x"] if x is None else x,
            y=tap_pos["y"] if y is None else y,
        )

    def _on_tap_down(e: ft.TapEvent) -> None:
        pos = getattr(e, "global_position", None)
        tap_pos["x"] = getattr(pos, "x", None)
        tap_pos["y"] = getattr(pos, "y", None)

    def _on_click(_e=None) -> None:
        _open_menu()

    box = ft.Container(
        content=ico_ctrl,
        width=width,
        height=height,
        alignment=ft.Alignment.CENTER,
        border_radius=RADIUS_SHARP,
        bgcolor=ft.Colors.TRANSPARENT,
        tooltip=tooltip,
        scale=1.0,
        animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
        animate_scale=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
    )

    def _on_hover(e: ft.HoverEvent) -> None:
        hovering = e.data == "true" or e.data is True
        box.bgcolor = OVERLAY_14 if hovering else ft.Colors.TRANSPARENT
        box.scale = 1.08 if hovering else 1.0
        ico_ctrl.color = TEXT_PRIMARY if hovering else icon_color
        safe_update(box)

    box.on_hover = _on_hover

    def _on_tap(e) -> None:
        # La posición del toque viene en el propio evento de tap: el
        # on_tap_down del GestureDetector no siempre se dispara antes del
        # clic (en Flet web/deskop el menú abría centrado, sin anclar).
        pos = getattr(e, "global_position", None)
        if pos is not None:
            tap_pos["x"] = getattr(pos, "x", None)
            tap_pos["y"] = getattr(pos, "y", None)
        _open_menu()

    btn = ft.GestureDetector(
        content=box,
        on_tap_down=_on_tap_down,
        on_tap=_on_tap,
        visible=visible,
    )
    btn.actions = actions  # type: ignore[attr-defined]
    btn.open_menu = _open_menu  # type: ignore[attr-defined]
    btn.refresh_items = lambda _e=None: None  # type: ignore[attr-defined]
    return btn


def show_context_menu(
    page: ft.Page | None,
    actions: Sequence[ContextMenuAction] | Callable[[], Sequence[ContextMenuAction]],
    *,
    title: str | None = None,
    x: float | None = None,
    y: float | None = None,
    width: float = 224,
) -> ft.Control | None:
    """Muestra un menú contextual OLED propio en ``page.overlay``.

    Si se pasan coordenadas ``(x, y)`` (por ejemplo desde ``on_secondary_tap_down``),
    posiciona el menú anclado junto al puntero evitando desbordes de ventana.
    """
    visible_actions = _resolve_actions(actions)
    if not visible_actions:
        return None

    # Cierra cualquier menú contextual previo abierto en esta página.
    if page is not None:
        prev = getattr(page, "_active_context_menu", None)
        if prev is not None and hasattr(prev, "dismiss"):
            try:
                prev.dismiss(update_page=False)
            except TypeError:
                try:
                    prev.dismiss()
                except Exception:
                    pass
            except Exception:
                pass

    overlay_holder: dict[str, ft.Control | None] = {"control": None}
    host_holder: dict[str, ft.Container | None] = {"host": None}

    def _dismiss(_e=None, *, update_page: bool = True, disable_auto: bool = False) -> None:
        if disable_auto:
            try:
                ft.context.disable_auto_update()
            except Exception:
                pass
        ctrl = overlay_holder["control"]
        host = host_holder["host"]
        if page is not None:
            if getattr(page, "_active_context_menu", None) is ctrl:
                try:
                    setattr(page, "_active_context_menu", None)
                except Exception:
                    pass
            if host is not None:
                if host.content is not ctrl:
                    return
                host.content = None
                host.visible = False
                if update_page:
                    try:
                        host.update()
                    except Exception:
                        pass
            else:
                overlay = getattr(page, "overlay", None)
                if overlay is not None and ctrl in overlay:
                    try:
                        overlay.remove(ctrl)
                    except ValueError:
                        pass
                if update_page:
                    try:
                        page.update()
                    except Exception:
                        pass

    from ui.mobile import is_compact

    compact_sheet = page is not None and is_compact(page)

    card_controls: list[ft.Control] = []
    if compact_sheet:
        from ui.components.widgets import sheet_drag_handle
        card_controls.append(sheet_drag_handle(on_dismiss=_dismiss))
    if title:
        card_controls.append(
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=16 if compact_sheet else 12, vertical=8 if compact_sheet else 6),
                content=_menu_heading(title),
            )
        )
        card_controls.append(ft.Divider(height=1, color=BORDER_ROW))

    item_height = 44 if compact_sheet else 34
    heading_height = 30 if compact_sheet else 28
    est_h = (heading_height if title else 0) + (28 if compact_sheet else 14)
    has_action_item = False
    for action in visible_actions:
        if action.divider_before and has_action_item:
            card_controls.append(ft.Divider(height=1, color=BORDER_ROW))
            est_h += 1
        if action.heading_before:
            card_controls.append(ft.Container(
                height=heading_height,
                padding=ft.Padding.symmetric(horizontal=SPACE_2),
                alignment=ft.Alignment.CENTER_LEFT,
                content=_menu_heading(action.heading_before),
            ))
            est_h += heading_height
        est_h += item_height
        color = _menu_action_color(action)
        row_controls: list[ft.Control] = []
        ico = _menu_action_icon(action, color)
        if ico is not None:
            row_controls.append(ico)
        row_controls.append(
            ft.Text(
                action.label,
                size=12,
                color=color,
                font_family=FONT_TEXT,
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
                expand=True,
            )
        )

        item_ctrl = ft.Container(
            height=item_height,
            margin=ft.Margin.symmetric(horizontal=8 if compact_sheet else 4),
            padding=ft.Padding.symmetric(horizontal=12 if compact_sheet else 10, vertical=8 if compact_sheet else 6),
            border_radius=RADIUS_SM,
            bgcolor=ft.Colors.TRANSPARENT,
            ink=compact_sheet and not action.disabled,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            content=ft.Row(
                controls=row_controls,
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        def _make_hover(ctrl: ft.Container, is_disabled: bool):
            def _on_hover(e: ft.HoverEvent) -> None:
                if is_disabled:
                    return
                ctrl.bgcolor = BG_HOVER if (e.data == "true" or e.data is True) else ft.Colors.TRANSPARENT
                try:
                    ctrl.update()
                except Exception:
                    pass
            return _on_hover

        def _make_click(act: ContextMenuAction):
            def _on_click(_e=None) -> None:
                _dismiss()
                _invoke_menu_action(act)
            return _on_click

        if not action.disabled:
            item_ctrl.on_hover = _make_hover(item_ctrl, False)
            item_ctrl.on_click = _make_click(action)
        card_controls.append(item_ctrl)
        has_action_item = True

    if compact_sheet:
        page_h = float(getattr(page, "height", None) or 760)
        max_sheet_h = max(240.0, page_h * 0.65)
        use_scroll = est_h > max_sheet_h
        list_col = ft.Column(
            controls=card_controls,
            spacing=SPACE_0,
            tight=not use_scroll,
            scroll=ft.ScrollMode.AUTO if use_scroll else None,
            height=max_sheet_h if use_scroll else None,
        )
        menu_card = ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=ft.BorderRadius.only(
                top_left=RADIUS_SM,
                top_right=RADIUS_SM,
                bottom_left=0,
                bottom_right=0,
            ),
            padding=ft.Padding.only(top=4, bottom=14),
            shadow=[popover_shadow()],
            on_click=lambda _e: None,
            content=list_col,
        )
        from ui.components.surfaces import apply_surface_style, outer_margin
        from ui.theme import tokens as _tok

        apply_surface_style(menu_card, kind="sheet", is_mobile=True)
        backdrop_alpha = 0.28 if _tok.ACTIVE_GLASS_EFFECT else 0.55
        backdrop = ft.Container(
            left=0,
            top=0,
            right=0,
            bottom=0,
            content=ft.GestureDetector(
                on_tap=lambda _e: _dismiss(_e, disable_auto=True),
                on_tap_down=lambda _e: _dismiss(_e, disable_auto=True),
                on_secondary_tap_down=lambda _e: _dismiss(_e, disable_auto=True),
                content=ft.Container(expand=True, bgcolor=ft.Colors.with_opacity(backdrop_alpha, ft.Colors.BLACK)),
            ),
        )
        positioned = ft.Container(
            content=ft.SafeArea(avoid_intrusions_top=False, content=menu_card),
            padding=outer_margin(menu_card),
            left=0,
            right=0,
            bottom=0,
        )
    else:
        menu_card = ft.Container(
            width=width,
            bgcolor=BG_SURFACE,
            border=paper_border(BORDER_CONTROL, canto_color=BORDER_LIGHT),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(vertical=6),
            shadow=[popover_shadow(), *paper_shadow(layers=1, lift=PAPER_LIFT_SM)],
            on_click=lambda _e: None,
            content=ft.Column(controls=card_controls, spacing=SPACE_0, tight=True),
        )
        from ui.components.surfaces import apply_surface_style

        apply_surface_style(menu_card, kind="popover", is_mobile=False)

        backdrop = ft.Container(
            left=0,
            top=0,
            right=0,
            bottom=0,
            content=ft.GestureDetector(
                on_tap=lambda _e: _dismiss(_e, disable_auto=True),
                on_tap_down=lambda _e: _dismiss(_e, disable_auto=True),
                on_secondary_tap_down=lambda _e: _dismiss(_e, disable_auto=True),
                content=ft.Container(expand=True, bgcolor=ft.Colors.TRANSPARENT),
            ),
        )

        if x is not None and y is not None:
            page_w = float(getattr(page, "width", None) or 1200)
            page_h = float(getattr(page, "height", None) or 650)
            left = max(8.0, min(float(x), max(8.0, page_w - width - 8.0)))
            top = max(8.0, min(float(y), max(8.0, page_h - est_h - 8.0)))
            positioned = ft.Container(content=menu_card, left=left, top=top)
        else:
            positioned = ft.Container(
                content=menu_card,
                left=0,
                right=0,
                top=0,
                bottom=0,
                alignment=ft.Alignment.CENTER,
                on_click=_dismiss,
            )

    overlay_ctrl = ft.Stack(
        controls=[backdrop, positioned],
        expand=True,
        fit=ft.StackFit.EXPAND,
    )
    overlay_ctrl.dismiss = _dismiss  # type: ignore[attr-defined]
    overlay_ctrl.menu_card = menu_card  # type: ignore[attr-defined]
    overlay_holder["control"] = overlay_ctrl

    if page is not None and hasattr(page, "overlay"):
        try:
            setattr(page, "_active_context_menu", overlay_ctrl)
        except Exception:
            pass
        host = getattr(page, "_context_menu_host", None)
        if not isinstance(host, ft.Container):
            host = ft.Container(visible=False, left=0, top=0, right=0, bottom=0)
            try:
                setattr(page, "_context_menu_host", host)
            except Exception:
                pass
        else:
            host.left = 0
            host.top = 0
            host.right = 0
            host.bottom = 0
        host_holder["host"] = host
        overlay = page.overlay
        if host not in overlay:
            overlay.append(host)
            host.content = overlay_ctrl
            host.visible = True
            try:
                page.update()
            except Exception:
                pass
        else:
            # Solo reordena el overlay (coste de page.update) si hay otro control
            # visual visible encima; ignora servicios invisibles y diálogos cerrados.
            host_idx = overlay.index(host)
            above = overlay[host_idx + 1 :]
            service_cls = getattr(ft, "Service", ())
            closed_modal_types = tuple(
                cls
                for cls in (
                    getattr(ft, "AlertDialog", None),
                    getattr(ft, "BottomSheet", None),
                    getattr(ft, "SnackBar", None),
                    getattr(ft, "Banner", None),
                )
                if isinstance(cls, type)
            )
            needs_z_bump = any(
                bool(getattr(ctrl, "visible", True))
                and not (
                    (isinstance(service_cls, type) and isinstance(ctrl, service_cls))
                    or type(ctrl).__name__ in ("Media3Audio", "MediaSession", "FilePicker", "Audio")
                    or (closed_modal_types and isinstance(ctrl, closed_modal_types) and not getattr(ctrl, "open", False))
                )
                for ctrl in above
            )
            if needs_z_bump:
                try:
                    overlay.remove(host)
                    overlay.append(host)
                except ValueError:
                    pass
            else:
                try:
                    ft.context.disable_auto_update()
                except Exception:
                    pass
            host.content = overlay_ctrl
            host.visible = True
            try:
                (page if needs_z_bump else host).update()
            except Exception:
                try:
                    page.update()
                except Exception:
                    pass
    return overlay_ctrl


def dismiss_context_menu(page: ft.Page | None) -> bool:
    """Cierra el menú contextual o la hoja inferior de ``page``; False si no había."""
    menu = getattr(page, "_active_context_menu", None)
    if isinstance(menu, ft.Control) and callable(getattr(menu, "dismiss", None)):
        menu.dismiss()
        return True
    overlay = getattr(page, "overlay", None)
    for ctrl in reversed(overlay if isinstance(overlay, list) else []):
        if isinstance(ctrl, ft.BottomSheet) and ctrl.open:
            ctrl.open = False
            page.update()
            return True
    return False


def wrap_with_context_menu(
    control: ft.Control,
    actions: Sequence[ContextMenuAction] | Callable[[], Sequence[ContextMenuAction]],
    *,
    title: str | None = None,
    get_page: Callable[[], ft.Page | None] | None = None,
) -> ft.GestureDetector:
    """Envuelve un control para abrir ``show_context_menu`` con clic secundario."""

    def _on_secondary(e: ft.TapEvent) -> None:
        target_page = get_page() if get_page is not None else control_page(control)
        pos = getattr(e, "global_position", None)
        show_context_menu(
            target_page,
            actions,
            title=title,
            x=getattr(pos, "x", None),
            y=getattr(pos, "y", None),
        )

    def _on_long_press(e=None) -> None:
        from ui.components.widgets import haptic

        target_page = get_page() if get_page is not None else control_page(control)
        haptic(target_page, "medium")
        pos = getattr(e, "global_position", None) if e is not None else None
        show_context_menu(
            target_page,
            actions,
            title=title,
            x=getattr(pos, "x", None),
            y=getattr(pos, "y", None),
        )

    return ft.GestureDetector(
        content=control,
        on_secondary_tap_down=_on_secondary,
        on_long_press=_on_long_press,
    )


