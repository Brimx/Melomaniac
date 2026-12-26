"""ui/components/scaling.py — Escala de interfaz, tipografía y tema de accesibilidad."""

from __future__ import annotations

from typing import Any

import flet as ft

from ui.components.base import safe_update
from ui.theme.fonts import (
    FONT_HEADLINE,
    FONT_HEADLINE_BOLD,
    FONT_TEXT,
    FONT_TEXT_MEDIUM,
    FONT_TEXT_SEMI,
)
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_HOVER,
    BG_INPUT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_LIGHT,
    BORDER_MUTED,
    ERROR_COL,
    FOCUS_RING_WIDTH,
    FS_META,
    ON_ACCENT,
    RADIUS_SHARP,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

FONT = FONT_TEXT

FONT_BOLD = FONT_HEADLINE_BOLD

FONT_MEDIUM = FONT_TEXT_MEDIUM

FONT_SEMI = FONT_TEXT_SEMI


def _is_mobile_scale_active(page: ft.Page | None = None) -> bool:
    """Devuelve True si debe aplicarse la escala base móvil (Android o vista compacta)."""
    try:
        from ui.mobile import is_android, is_compact, is_mobile_preview
        if page is not None:
            return bool(is_compact(page))
        return bool(is_android() or is_mobile_preview())
    except Exception:
        return False


def ui_scale_factor(ui_scale: int | None = None, *, page: ft.Page | None = None) -> float:
    """Factor de escala general de interfaz desde ``ui_scale`` (80–150 %).

    En Android / modo compacto aplica ``MOBILE_BASE_UI_SCALE`` como base del 100 %
    para que los controles diseñados para escritorio no se vean sobredimensionados.
    """
    if ui_scale is None:
        try:
            from services import settings_store
            ui_scale = settings_store.get_ui_scale()
        except Exception:
            ui_scale = 100
    raw = max(0.8, min(1.5, float(ui_scale) / 100.0))
    if _is_mobile_scale_active(page):
        from ui.theme.tokens import MOBILE_BASE_UI_SCALE
        return round(max(0.65, min(1.5, raw * MOBILE_BASE_UI_SCALE)), 3)
    return raw


def scaled_height(
    base_height: int | float | None,
    *,
    ui_scale: int | None = None,
    page: ft.Page | None = None,
) -> int | float | None:
    """Escala una altura base de control según ``ui_scale`` (80–150 %)."""
    if base_height is None:
        return None
    factor = ui_scale_factor(ui_scale, page=page)
    if factor == 1.0:
        return base_height
    return max(24, int(round(float(base_height) * factor)))


def scaled_font_size(
    base_size: int | float,
    *,
    font_scale: int | None = None,
    page: ft.Page | None = None,
) -> int | float:
    """Escala ``base_size`` según ``font_scale`` (90–130 %), independiente de ``ui_scale``.

    En móvil aplica una reducción suave adicional a títulos grandes (>= ``FS_ROW``)
    para evitar encabezados desproporcionados en pantallas estrechas (20:9 / 21:9)
    sin comprometer la legibilidad de ``FS_META``/``FS_SM``.
    """
    if font_scale is None:
        try:
            from services import settings_store
            font_scale = settings_store.get_font_scale()
        except Exception:
            font_scale = 100
    from ui.theme.tokens import FS_BODY, FS_ROW, FS_SEC, FS_SM, MOBILE_BASE_FONT_SCALE

    mobile_mul = 1.0
    if _is_mobile_scale_active(page):
        if base_size >= FS_SEC:
            mobile_mul = MOBILE_BASE_FONT_SCALE
        elif base_size >= FS_ROW:
            mobile_mul = round((1.0 + MOBILE_BASE_FONT_SCALE) / 2.0, 2)

    if font_scale == 100 and mobile_mul == 1.0:
        return base_size

    font_factor = max(0.8, min(1.5, float(font_scale) / 100.0)) * mobile_mul
    scaled = round(float(base_size) * font_factor, 1)
    if base_size <= FS_META:
        floor = float(FS_META)
    elif base_size <= FS_SM:
        floor = float(FS_META) + 0.5
    elif base_size <= FS_BODY:
        floor = float(FS_META) + 1.5
    else:
        floor = float(FS_META) + 2.5
    result = max(floor, scaled)
    return int(result) if result.is_integer() else result


def effective_focus_ring_width(base_width: float = FOCUS_RING_WIDTH) -> float:
    """Devuelve el grosor efectivo del anillo de foco según ``enhanced_focus``."""
    try:
        from services import settings_store
        if settings_store.get_enhanced_focus():
            return max(float(base_width), float(FOCUS_RING_WIDTH)) + 1.0
    except Exception:
        pass
    return float(base_width)


def app_text(
    text: str,
    size: int = 12,
    color: str = TEXT_PRIMARY,
    font_family: str = FONT,
    **kwargs,
) -> ft.Text:
    """Texto canónico para no repetir font_family/size/color inline."""
    txt = ft.Text(
        text,
        size=scaled_font_size(size),
        color=color,
        font_family=font_family,
        **kwargs,
    )
    txt._base_font_size = size
    return txt


def input_border(
    border_color: str = BORDER_LIGHT,
    focused_color: str = ACCENT,
    radius: float | None = None,
    width: float = 1.0,
    focused_width: float | None = None,
) -> dict:
    """Borde canónico OLED para TextField/Dropdown y Theme.input_decoration_theme.

    Reemplaza las props deprecadas border_color/focused_border_color/border_radius.
    """
    from ui.theme import tokens as _tok

    eff_r = _tok.RADIUS_SHARP if radius is None else radius
    f_width = width if focused_width is None else focused_width
    return {
        ft.ControlState.DEFAULT: ft.OutlineInputBorder(
            side=ft.BorderSide(color=border_color, width=width),
            border_radius=eff_r,
        ),
        ft.ControlState.FOCUSED: ft.OutlineInputBorder(
            side=ft.BorderSide(color=focused_color, width=f_width),
            border_radius=eff_r,
        ),
        ft.ControlState.DISABLED: ft.OutlineInputBorder(
            side=ft.BorderSide(color=BORDER_MUTED, width=width),
            border_radius=eff_r,
        ),
        ft.ControlState.ERROR: ft.OutlineInputBorder(
            side=ft.BorderSide(color=ERROR_COL, width=width),
            border_radius=eff_r,
        ),
    }


def build_input_decoration_theme(
    *,
    enhanced_focus: bool = False,
    ui_scale: int | None = None,
    font_scale: int | None = None,
) -> ft.InputDecorationTheme:
    """Tema centralizado OLED para TextField/Dropdown (usado en app.py)."""
    ui_factor = ui_scale_factor(ui_scale)
    pad_h = max(8, int(round(12 * ui_factor)))
    pad_v = max(4, int(round(8 * ui_factor)))
    meta_sz = scaled_font_size(FS_META, font_scale=font_scale)
    return ft.InputDecorationTheme(
        border=input_border(
            BORDER_LIGHT,
            ACCENT,
            RADIUS_SHARP,
            width=1.0,
            focused_width=float(FOCUS_RING_WIDTH) if enhanced_focus else 1.0,
        ),
        filled=True,
        fill_color=BG_INPUT,
        dense=True,
        content_padding=ft.Padding.symmetric(horizontal=pad_h, vertical=pad_v),
        hint_style=ft.TextStyle(color=TEXT_MUTED, size=meta_sz),
        label_style=ft.TextStyle(color=TEXT_MUTED, size=meta_sz, font_family=FONT_HEADLINE),
        floating_label_style=ft.TextStyle(color=ACCENT, size=meta_sz, font_family=FONT_HEADLINE),
    )


def build_accessibility_theme() -> ft.Theme:
    """Construye el ``ft.Theme`` OLED aplicando foco reforzado y escalas persistidas."""
    from services import settings_store
    from ui.theme.tokens import (
        FS_BODY,
        FS_DISPLAY,
        FS_PAGE,
        FS_ROW,
        FS_SEC,
        FS_SM,
        MOBILE_NAV_BAR_H,
    )

    enhanced_focus = settings_store.get_enhanced_focus()
    ui_scale = settings_store.get_ui_scale()
    font_scale = settings_store.get_font_scale()

    def _scaled(base: int) -> float:
        return float(scaled_font_size(base, font_scale=font_scale))

    density = (
        ft.VisualDensity.COMPACT
        if ui_scale <= 90
        else (ft.VisualDensity.COMFORTABLE if ui_scale >= 115 else ft.VisualDensity.STANDARD)
    )
    return ft.Theme(
        font_family=FONT_TEXT,
        hover_color=ft.Colors.TRANSPARENT,
        splash_color=ft.Colors.TRANSPARENT,
        highlight_color=ft.Colors.TRANSPARENT,
        focus_color=ft.Colors.with_opacity(0.32, ACCENT) if enhanced_focus else None,
        visual_density=density,
        material_tap_target_size=ft.MaterialTapTargetSize.SHRINK_WRAP,
        input_decoration_theme=build_input_decoration_theme(
            enhanced_focus=enhanced_focus,
            ui_scale=ui_scale,
            font_scale=font_scale,
        ),
        text_theme=ft.TextTheme(
            display_small=ft.TextStyle(size=_scaled(FS_DISPLAY), font_family=FONT_HEADLINE),
            headline_medium=ft.TextStyle(size=_scaled(FS_PAGE), font_family=FONT_HEADLINE),
            title_large=ft.TextStyle(size=_scaled(FS_SEC), font_family=FONT_HEADLINE),
            title_medium=ft.TextStyle(size=_scaled(FS_ROW), font_family=FONT_TEXT),
            body_large=ft.TextStyle(size=_scaled(FS_BODY), font_family=FONT_TEXT),
            body_medium=ft.TextStyle(size=_scaled(FS_BODY), font_family=FONT_TEXT),
            body_small=ft.TextStyle(size=_scaled(FS_SM), font_family=FONT_TEXT),
            label_small=ft.TextStyle(size=_scaled(FS_META), font_family=FONT_TEXT),
        ),
        color_scheme=ft.ColorScheme(
            primary=ACCENT,
            surface=BG_SURFACE,
            on_primary=ON_ACCENT,
            on_surface=TEXT_PRIMARY,
        ),
        scrollbar_theme=ft.ScrollbarTheme(
            thumb_visibility=True,
            track_visibility={
                ft.ControlState.HOVERED: True,
                ft.ControlState.DRAGGED: True,
                ft.ControlState.DEFAULT: False,
            },
            thickness={
                ft.ControlState.HOVERED: 10,
                ft.ControlState.DRAGGED: 10,
                ft.ControlState.DEFAULT: 7,
            },
            radius=RADIUS_SHARP,
            interactive=True,
            thumb_color={
                ft.ControlState.DRAGGED: ACCENT,
                ft.ControlState.HOVERED: TEXT_MUTED,
                ft.ControlState.DEFAULT: ft.Colors.with_opacity(0.48, TEXT_MUTED),
            },
            track_color={
                ft.ControlState.HOVERED: ft.Colors.with_opacity(0.18, BORDER_MUTED),
                ft.ControlState.DRAGGED: ft.Colors.with_opacity(0.24, BORDER_MUTED),
            },
            track_border_color=ft.Colors.TRANSPARENT,
            min_thumb_length=40,
            cross_axis_margin=2,
        ),
        navigation_bar_theme=ft.NavigationBarTheme(
            bgcolor=BG_PANEL,
            indicator_color=ACCENT_HALO,
            indicator_shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
            overlay_color={
                ft.ControlState.HOVERED: BG_HOVER,
                ft.ControlState.PRESSED: ACCENT_HALO,
            },
            elevation=0,
            height=MOBILE_NAV_BAR_H,
            label_text_style={
                ft.ControlState.SELECTED: ft.TextStyle(
                    size=_scaled(FS_META),
                    color=ACCENT,
                    font_family=FONT_TEXT_SEMI,
                ),
                ft.ControlState.DEFAULT: ft.TextStyle(
                    size=_scaled(FS_META),
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                ),
            },
        ),
    )


def _rescale_control_tree(roots: list[Any], font_scale: int, ui_scale: int = 100) -> int:
    """Reescala en vivo texto y alturas base de controles montados en el árbol."""
    updated = 0
    seen: set[int] = set()
    stack: list[Any] = list(roots)
    while stack:
        node = stack.pop()
        if node is None:
            continue
        nid = id(node)
        if nid in seen:
            continue
        seen.add(nid)
        base_sz = getattr(node, "_base_font_size", None)
        if base_sz is not None and hasattr(node, "size"):
            new_sz = scaled_font_size(base_sz, font_scale=font_scale)
            if node.size != new_sz:
                node.size = new_sz
                updated += 1
        base_h = getattr(node, "_base_height", None)
        if base_h is not None and hasattr(node, "height"):
            new_h = scaled_height(base_h, ui_scale=ui_scale)
            if node.height != new_h:
                node.height = new_h
                updated += 1
        child = getattr(node, "content", None)
        if child is not None:
            stack.append(child)
        children = getattr(node, "controls", None)
        if isinstance(children, (list, tuple)):
            stack.extend(children)
        leading = getattr(node, "leading", None)
        if leading is not None:
            stack.append(leading)
        trailing = getattr(node, "trailing", None)
        if trailing is not None:
            stack.append(trailing)
    return updated


def sync_ui_scale_viewport(page: ft.Page | None, ui_scale: int | None = None) -> float:
    """Ajusta el contenedor raíz ``page._ui_scale_host`` con viewport compensado ``w/s × h/s``.

    Escala toda la interfaz en GPU con ``ft.Scale(scale=s, alignment=TOP_LEFT)`` cuando
    ``s != 1.0`` y vuelve a layout nativo sin transformación en ``100 %``.
    """
    factor = ui_scale_factor(ui_scale, page=page)
    if page is None:
        return factor
    host = getattr(page, "_ui_scale_host", None)
    if host is None:
        return factor
    if abs(factor - 1.0) < 0.005:
        host.scale = None
        host.width = None
        host.height = None
        host.left = 0
        host.right = 0
        host.top = 0
        host.bottom = 0
        return 1.0
    from ui.mobile import is_android

    win = getattr(page, "window", None)
    raw_w = getattr(page, "width", 0) or (0 if is_android(page) else getattr(win, "width", 0)) or 0
    raw_h = getattr(page, "height", 0) or (0 if is_android(page) else getattr(win, "height", 0)) or 0
    if raw_w <= 0 or raw_h <= 0:
        if _is_mobile_scale_active(page):
            host.scale = None
            host.width = None
            host.height = None
            host.left = 0
            host.right = 0
            host.top = 0
            host.bottom = 0
            return factor
        raw_w = 1200
        raw_h = 650
    pw = float(raw_w)
    ph = float(raw_h)
    host.left = 0
    host.top = 0
    host.right = None
    host.bottom = None
    host.width = max(320.0, pw / factor)
    host.height = max(240.0, ph / factor)
    host.scale = ft.Scale(scale=factor, alignment=ft.Alignment.TOP_LEFT)
    return factor


def apply_accessibility_theme(page: ft.Page | None) -> None:
    """Reaplica el tema de accesibilidad y las escalas de interfaz/texto en vivo sobre ``page``."""
    if page is None:
        return
    from services import settings_store

    theme = build_accessibility_theme()
    page.theme = theme
    page.dark_theme = theme
    has_viewport_scale = getattr(page, "_ui_scale_host", None) is not None
    if has_viewport_scale:
        sync_ui_scale_viewport(page)
    f_scale = settings_store.get_font_scale()
    u_scale = settings_store.get_ui_scale()
    controls = getattr(page, "controls", None)
    if isinstance(controls, list) and controls:
        _rescale_control_tree(
            list(controls),
            f_scale,
            100 if has_viewport_scale else u_scale,
        )
    overlay = getattr(page, "overlay", None)
    if isinstance(overlay, list) and overlay:
        _rescale_control_tree(list(overlay), f_scale, u_scale)
    safe_update(page)
