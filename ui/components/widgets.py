"""
Widgets UI Reutilizables.
Descripción: Biblioteca de componentes UI reutilizables para la interfaz
            de Melomaniac. Proporciona botones, labels e iconos con
            estilos consistentes siguiendo el sistema de diseño OLED.

Componentes:
    - _section_label: Labels de sección con tipografía uppercase y tracking
    - _primary_btn: Botón primario con fondo de acento y elevación
    - _ghost_btn: Botón secundario con borde y fondo transparente
    - _status_icon: Iconos de estado para tracking de transferencias
    - debounce: Agrupador de eventos para buscadores que reconstruyen listas
    - limit_label: Texto de ayuda para listas de diálogo truncadas

Sistema de Diseño:
    Implementa un sistema de tokens de diseño consistente con:
    - Paleta de colores optimizada para OLED (negros profundos)
    - Tipografía IBM Plex Sans con pesos y tamaños específicos
    - Animaciones sutiles (120ms) para feedback táctil
    - Estados interactivos (default, hover, pressed, disabled)
    - Elevación y sombras para jerarquía visual

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, Callable, Sequence

import flet as ft

from core.i18n import t
from ui.theme.fonts import (
    FONT_HEADLINE, FONT_HEADLINE_BOLD,
    FONT_TEXT, FONT_TEXT_MEDIUM, FONT_TEXT_SEMI, font_family_for, mono_family,
)
from ui.theme.icons import app_icon, app_icon_button, PIcons

from ui.theme.tokens import (
    TEXT_PRIMARY, TEXT_MUTED,
    ACCENT, ACCENT_HOVER, ACCENT_DIM, ACCENT_HALO, BG_HOVER,
    BG_DEEP, BG_SURFACE, BORDER_ROW, BORDER_CONTROL,
    SUCCESS, ERROR_COL, WARNING, BORDER_MUTED, BORDER_LIGHT,
    BG_INPUT, BG_PANEL, WARN_BG, WARN_BORDER,
    ON_ACCENT, PAPER_BG, SHADOW_INK, SHADOW_INK_2,
    PAPER_LIFT, PAPER_LIFT_SM, PAPER_CANTO_PX,
    POPOVER_BLUR, POPOVER_SPREAD, POPOVER_OFFSET_Y, POPOVER_OPACITY,
    SWIPE_MIN_VELOCITY, SWIPE_MIN_DISTANCE,
    FOCUS_RING_WIDTH, FOCUS_RING_OFFSET, SELECTION_BAR_W, ROW_DIVIDER_W,
    FS_META, RADIUS_NONE, RADIUS_SHARP, RADIUS_SM, HANKO, SEAL_COLOR, BG_INSET,
    SPACE_0, SPACE_1, SPACE_2, SPACE_3, SPACE_5,
    MOTION_HOVER_MS, MOTION_PRESS_MS,
)

FONT = FONT_TEXT
FONT_BOLD = FONT_HEADLINE_BOLD
FONT_MEDIUM = FONT_TEXT_MEDIUM
FONT_SEMI = FONT_TEXT_SEMI

_DEBOUNCE_TASKS: dict[Any, asyncio.Task] = {}
_BG_TASKS: set[asyncio.Task] = set()
_SEIGAIHA_BYTES: bytes | None = None


def haptic(page: ft.Page | None, kind: str = "light") -> None:
    """Dispara respuesta háptica nativa en Android (no-op seguro en escritorio).

    Intensidades soportadas: ``"selection"``, ``"light"``, ``"medium"``, ``"heavy"``.
    Registra una única instancia de ``ft.HapticFeedback`` en ``page.services`` y
    respeta la preferencia ``settings_store.get_haptic_feedback()``.
    """
    if page is None:
        return
    try:
        from services import settings_store as _ss
        from ui.mobile import is_android

        if not is_android(page) or not _ss.get_haptic_feedback():
            return
    except Exception:
        return
    hf = getattr(page, "_haptic_service", None)
    if hf is None:
        hf_cls = getattr(ft, "HapticFeedback", None)
        if hf_cls is None:
            return
        try:
            hf = hf_cls()
            services = getattr(page, "services", None)
            if isinstance(services, list):
                services.append(hf)
            setattr(page, "_haptic_service", hf)
            safe_update(page)
        except Exception:
            return
    method_name = {
        "selection": "selection_click",
        "light": "light_impact",
        "medium": "medium_impact",
        "heavy": "heavy_impact",
    }.get(kind, "light_impact")
    fn = getattr(hf, method_name, None)
    if not callable(fn):
        return
    try:
        if asyncio.iscoroutinefunction(fn):
            run_task = getattr(page, "run_task", None)
            if callable(run_task):
                run_task(fn)
            else:
                spawn_task(fn())
        else:
            res = fn()
            if asyncio.iscoroutine(res):
                spawn_task(res)
    except Exception:
        pass


def seigaiha_decoration(opacity: float = 0.08) -> ft.DecorationImage | None:
    """Devuelve ``DecorationImage`` con el patrón Seigaiha tiled (0 CPU/frame)."""
    global _SEIGAIHA_BYTES
    if _SEIGAIHA_BYTES is None:
        from pathlib import Path

        tile = Path(__file__).resolve().parents[2] / "resources" / "seigaiha.png"
        if not tile.is_file():
            return None
        try:
            _SEIGAIHA_BYTES = tile.read_bytes()
        except OSError:
            return None
    return ft.DecorationImage(
        src=_SEIGAIHA_BYTES,
        fit=ft.BoxFit.NONE,
        repeat=ft.ImageRepeat.REPEAT,
        opacity=max(0.0, min(1.0, float(opacity))),
    )


def spawn_task(coro: Any) -> asyncio.Task | None:
    """Crea una tarea asyncio reteniendo su referencia hasta que finalice."""
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        if hasattr(coro, "close"):
            try:
                coro.close()
            except Exception:
                pass
        return None
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task


def control_page(ctrl: ft.Control | None) -> ft.Page | None:
    """Devuelve ``ctrl.page`` o ``None`` si el control aún no está montado en Flet."""
    if ctrl is None:
        return None
    try:
        return ctrl.page
    except Exception:
        return None


def is_mounted(control: object) -> bool:
    """Devuelve True solo si el control sigue adjunto a una Page de Flet."""
    return control_page(control) is not None  # type: ignore[arg-type]


def safe_update(control: object) -> bool:
    """Actualiza el control solo si está montado en una Page; ignora desconexiones."""
    if not is_mounted(control):
        return False
    try:
        control.update()
        return True
    except Exception:
        return False


def debounce(key: Any, fn: Callable[[], None], delay: float = 0.25) -> None:
    """Ejecuta ``fn`` una vez tras ``delay``; cancela la llamada previa de ``key``.

    Se usa en buscadores de diálogos que reconstruyen listas de controles.
    Si no hay loop activo, ejecuta de inmediato para no perder el evento.
    """
    previous = _DEBOUNCE_TASKS.get(key)
    if previous is not None and not previous.done():
        previous.cancel()

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        fn()
        return

    async def _run() -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        finally:
            if _DEBOUNCE_TASKS.get(key) is asyncio.current_task():
                _DEBOUNCE_TASKS.pop(key, None)
        try:
            fn()
        except Exception:
            pass

    _DEBOUNCE_TASKS[key] = loop.create_task(_run())


def fmt_ms(ms: int | None) -> str:
    """Duración ``m:ss`` a partir de milisegundos (``0:00`` si es 0)."""
    sec = max(0, int(ms or 0) // 1000)
    minutes, seconds = divmod(sec, 60)
    return f"{minutes}:{seconds:02d}"


def limit_label(shown: int, total: int) -> str:
    """Texto de ayuda canónico para listas de diálogo truncadas."""
    return (
        t("components.widgets.limit_label", shown=shown, total=total)
        if shown < total else ""
    )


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


def _as_icon(value, height: float | None = None) -> ft.Control:
    """Convierte un glifo suelto en un icono de prefijo/sufijo alineado.

    Los glifos de Phosphor son caracteres sueltos en el rango privado, así que
    se distinguen por ``str`` y longitud. Un ``ft.Control`` ya construido se
    devuelve tal cual.

    Material alinea el ``prefixIcon``/``suffixIcon`` al techo del hueco, así que
    el glifo queda desviado hacia arriba aunque su caja de línea esté bien
    centrada. Envolverlo en un ``Container`` con ``alignment=CENTER`` y la
    altura del campo lo devuelve al centro vertical.
    """
    if isinstance(value, str) and len(value) == 1 and ord(value) >= 0xE000:
        return ft.Container(
            content=app_icon(value, size=16, color=TEXT_MUTED),
            alignment=ft.Alignment.CENTER,
            width=20, height=height,
        )
    return value


def input_border(
    border_color: str = BORDER_LIGHT,
    focused_color: str = ACCENT,
    radius: float = RADIUS_SHARP,
    width: float = 1.0,
    focused_width: float | None = None,
) -> dict:
    """Borde canónico OLED para TextField/Dropdown y Theme.input_decoration_theme.

    Reemplaza las props deprecadas border_color/focused_border_color/border_radius.
    """
    f_width = width if focused_width is None else focused_width
    return {
        ft.ControlState.DEFAULT: ft.OutlineInputBorder(
            side=ft.BorderSide(color=border_color, width=width),
            border_radius=radius,
        ),
        ft.ControlState.FOCUSED: ft.OutlineInputBorder(
            side=ft.BorderSide(color=focused_color, width=f_width),
            border_radius=radius,
        ),
        ft.ControlState.DISABLED: ft.OutlineInputBorder(
            side=ft.BorderSide(color=BORDER_MUTED, width=width),
            border_radius=radius,
        ),
        ft.ControlState.ERROR: ft.OutlineInputBorder(
            side=ft.BorderSide(color=ERROR_COL, width=width),
            border_radius=radius,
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


_FOCUSED_INPUT: ft.TextField | None = None


def track_input_focus(field: ft.TextField) -> ft.TextField:
    """Registra foco/desenfoque del campo.

    En Flet 1.1.2 ``KeyboardEvent.control`` siempre es la ``Page``, por lo que
    el foco de entrada se rastrea con ``on_focus``/``on_blur`` de cada campo.
    """
    prev_focus, prev_blur = field.on_focus, field.on_blur

    def _focus(e):
        global _FOCUSED_INPUT
        _FOCUSED_INPUT = field
        if prev_focus is not None:
            return prev_focus(e)

    def _blur(e):
        global _FOCUSED_INPUT
        if _FOCUSED_INPUT is field:
            _FOCUSED_INPUT = None
        if prev_blur is not None:
            return prev_blur(e)

    field.on_focus, field.on_blur = _focus, _blur
    return field


def focused_input() -> ft.TextField | None:
    """Campo de texto con foco actual (o ``None``)."""
    return _FOCUSED_INPUT


def app_text_field(
    label: str | None = None,
    hint_text: str | None = None,
    value: str = "",
    *,
    password: bool = False,
    can_reveal_password: bool = False,
    multiline: bool = False,
    min_lines: int | None = None,
    max_lines: int | None = None,
    width: float | None = None,
    expand: bool = False,
    autofocus: bool = False,
    on_submit=None,
    clearable: bool = False,
    content_padding=None,
    text_style: ft.TextStyle | None = None,
    border_radius: float = RADIUS_SHARP,
    **kwargs,
) -> ft.TextField:
    """TextField canónico OLED. Base: playlist_meta (radius 3, dense).

    Unifica playlist_meta._field_style + wizard._field_style/_make_field
    + main_ui paste/id/name fields y se alinea con InputDecorationTheme.
    """
    # Traduce props deprecadas si algún caller aún las pasa
    _bc = kwargs.pop("border_color", BORDER_CONTROL)
    _fbc = kwargs.pop("focused_border_color", ACCENT)
    _br = kwargs.pop("border", None)
    _bg = kwargs.pop("bgcolor", BG_INSET)
    border = _br if _br is not None else input_border(_bc, _fbc, border_radius)

    # La altura del campo es la referencia para centrar sus iconos.
    _icon_h = kwargs.get("height")

    prefix_icon = kwargs.pop("prefix_icon", None)
    if prefix_icon:
        kwargs["prefix_icon"] = _as_icon(prefix_icon, _icon_h)

    suffix_icon = kwargs.pop("suffix_icon", None)
    if suffix_icon:
        kwargs["suffix_icon"] = _as_icon(suffix_icon, _icon_h)
    _user_on_change = kwargs.pop("on_change", None)
    _has_suffix = suffix_icon is not None or kwargs.get("suffix") is not None
    field = track_input_focus(ft.TextField(
        label=label,
        hint_text=hint_text,
        value=value,
        password=password,
        can_reveal_password=can_reveal_password,
        multiline=multiline,
        min_lines=min_lines,
        max_lines=max_lines,
        width=width,
        # Flet 1.1.2: `expand=False` se serializa y rompe el layout si el
        # campo acaba dentro de un Row(wrap=True); None equivale a no expandir.
        expand=expand or None,
        autofocus=autofocus,
        on_submit=on_submit,
        bgcolor=_bg,
        filled=kwargs.pop("filled", True),
        fill_color=kwargs.pop("fill_color", _bg),
        border=border,
        hint_style=kwargs.pop("hint_style", ft.TextStyle(color=TEXT_MUTED, size=11)),
        label_style=kwargs.pop(
            "label_style",
            ft.TextStyle(color=TEXT_MUTED, size=FS_META, font_family=FONT_HEADLINE),
        ),
        text_style=text_style or ft.TextStyle(color=TEXT_PRIMARY, size=12, font_family=FONT_TEXT),
        text_size=kwargs.pop("text_size", 12),
        dense=kwargs.pop("dense", True),
        content_padding=content_padding or ft.Padding.symmetric(horizontal=12, vertical=8),
        on_change=_user_on_change,
        **kwargs,
    ))
    if clearable and not _has_suffix:
        def _clear_field(_e):
            field.value = ""
            safe_update(field)
            if callable(_user_on_change):
                _user_on_change(SimpleNamespace(control=field))

        _clear_btn = app_icon_button(
            PIcons.X,
            icon_color=TEXT_MUTED,
            hover_color_icon=TEXT_PRIMARY,
            size=12,
            width=24,
            height=24,
            tooltip=t("common.clear"),
            visible=bool(field.value),
            on_click=_clear_field,
        )
        field.suffix = _clear_btn

        def _on_change_wrapped(e):
            _clear_btn.visible = bool(field.value)
            safe_update(_clear_btn)
            if callable(_user_on_change):
                _user_on_change(e)

        field.on_change = _on_change_wrapped
    return field



def dialog_action(
    text: str,
    on_click,
    kind: str = "primary",
    icon: str | None = None,
) -> ft.TextButton:
    """Acción de diálogo canónica. kind: primary/muted/danger."""
    from ui.theme.tokens import ACTION_BTN_H

    color = {"primary": ACCENT, "muted": TEXT_MUTED, "danger": WARNING}.get(kind, ACCENT)
    is_glyph = bool(icon and len(icon) == 1 and ord(icon) >= 0xE000)
    btn_style = ft.ButtonStyle(
        color={ft.ControlState.DEFAULT: color},
        shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
        animation_duration=MOTION_PRESS_MS,
    )
    if is_glyph:
        content = ft.Row(
            [app_icon(icon, size=16, color=color), ft.Text(text, color=color, font_family=FONT_HEADLINE)],
            alignment=ft.MainAxisAlignment.CENTER,
            tight=True,
            spacing=SPACE_2,
        )
        return ft.TextButton(
            content=content,
            on_click=on_click,
            height=ACTION_BTN_H,
            style=btn_style,
        )
    return ft.TextButton(
        text,
        icon=icon,
        on_click=on_click,
        height=ACTION_BTN_H,
        style=btn_style,
    )


def _sanitize_scrollable_tree(
    node: Any,
    *,
    bounded_h: bool = False,
    parent_axis: str = "vertical",
    inside_wrap: bool = False,
) -> None:
    """Evita ErrorWidget de Flutter limpiando ``expand`` en hijos no acotados o ``Row(wrap=True)``."""
    if node is None:
        return
    if inside_wrap and getattr(node, "expand", None) is not None:
        try:
            node.expand = None
        except Exception:
            pass
    elif parent_axis == "vertical" and not bounded_h and getattr(node, "expand", None) is not None:
        try:
            node.expand = None
        except Exception:
            pass

    has_height = isinstance(getattr(node, "height", None), (int, float))
    next_bounded = bounded_h or has_height
    is_row = isinstance(node, ft.Row)
    is_wrap = is_row and bool(getattr(node, "wrap", False))
    is_scroll = getattr(node, "scroll", None) not in (None, False)
    child_bounded = False if (is_scroll and not is_row) else next_bounded
    child_axis = "horizontal" if is_row else "vertical"

    inner = getattr(node, "content", None)
    if inner is not None:
        _sanitize_scrollable_tree(
            inner,
            bounded_h=child_bounded,
            parent_axis="vertical",
            inside_wrap=False,
        )
    controls = getattr(node, "controls", None)
    if isinstance(controls, (list, tuple)):
        for child in controls:
            _sanitize_scrollable_tree(
                child,
                bounded_h=child_bounded,
                parent_axis=child_axis,
                inside_wrap=is_wrap,
            )


def adapt_dialog_for_compact(
    page: ft.Page | None,
    dlg: ft.AlertDialog,
) -> ft.AlertDialog:
    """Acota ancho, paddings y botones de diálogo para compacto sin escala colosal (A1/F2)."""
    from ui.mobile import is_compact
    from ui.theme.tokens import ACTION_BTN_H, MOBILE_DIALOG_MARGIN

    if not is_compact(page):
        return dlg

    raw_w = 0.0
    if page is not None:
        try:
            raw_w = float(
                getattr(page, "width", 0)
                or getattr(getattr(page, "window", None), "width", 0)
                or 0
            )
        except (TypeError, ValueError):
            raw_w = 0.0

    # Margen e inset compactos para aprovechar todo el ancho útil de 360-390 px.
    try:
        dlg.inset_padding = ft.Padding.symmetric(horizontal=14, vertical=18)
        dlg.content_padding = ft.Padding.only(left=16, top=12, right=16, bottom=10)
        dlg.actions_padding = ft.Padding.only(left=14, right=14, bottom=12)
    except Exception:
        pass

    eff_screen = raw_w if raw_w > 0 else 390.0
    max_w = max(240.0, eff_screen - max(float(MOBILE_DIALOG_MARGIN), 28.0) - 32.0)

    # Acota tanto el contenedor exterior de app_dialog como un posible contenedor interior.
    content = getattr(dlg, "content", None)
    for node in (content, getattr(content, "content", None)):
        if node is None:
            continue
        cur_w = getattr(node, "width", None)
        if isinstance(cur_w, (int, float)) and cur_w > max_w:
            try:
                node.width = max_w
            except Exception:
                pass
    try:
        dlg.scrollable = True
    except Exception:
        pass
    _sanitize_scrollable_tree(content, bounded_h=False)

    field_max_w = max(200.0, max_w - 8.0)
    stack = [content]
    while stack:
        cur = stack.pop()
        if cur is None:
            continue
        if isinstance(cur, (ft.Dropdown, ft.TextField)):
            w = getattr(cur, "width", None)
            if isinstance(w, (int, float)) and w > field_max_w:
                try:
                    cur.width = field_max_w
                except Exception:
                    pass
        inner = getattr(cur, "content", None)
        if inner is not None:
            stack.append(inner)
        ctrls = getattr(cur, "controls", None)
        if isinstance(ctrls, (list, tuple)):
            stack.extend(ctrls)

    # Botones de diálogo proporcionados (ACTION_BTN_H = 36) fuera de _ui_scale_host:
    # evita botones gigantes de 48 px que desproporcionan el diálogo en móvil.
    for act in list(getattr(dlg, "actions", None) or []):
        if isinstance(act, (ft.Button, ft.OutlinedButton, ft.TextButton)):
            try:
                act.height = ACTION_BTN_H
            except Exception:
                pass
    return dlg


def app_dialog(
    title: str | ft.Control,
    content: ft.Control,
    actions: list[ft.Control],
    *,
    width: float = 400,
    icon: str | None = None,
    actions_alignment: ft.MainAxisAlignment = ft.MainAxisAlignment.END,
    bgcolor: str = BG_PANEL,
    radius: float = RADIUS_SM,
    scrollable: bool = False,
    page: ft.Page | None = None,
) -> ft.AlertDialog:
    """AlertDialog canónico OLED: modal + BG_PANEL + radius 6."""
    if isinstance(title, str):
        ic = icon or PIcons.INFO
        is_glyph = bool(ic and len(ic) == 1 and ord(ic) >= 0xE000)
        ico_ctrl = app_icon(ic, color=ACCENT, size=18) if is_glyph else ft.Icon(ic, color=ACCENT, size=18)
        title_ctrl: ft.Control = ft.Row(
            controls=[
                ico_ctrl,
                ft.Text(title, size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
            ],
            spacing=SPACE_2,
        )
    else:
        title_ctrl = title
    dlg = ft.AlertDialog(
        modal=True,
        title=title_ctrl,
        content=ft.Container(content=content, width=width, padding=ft.Padding.only(top=6)),
        actions=actions,
        actions_alignment=actions_alignment,
        bgcolor=bgcolor,
        shape=ft.RoundedRectangleBorder(radius=radius),
        scrollable=scrollable,
    )
    return adapt_dialog_for_compact(page, dlg)


def organize_dropdown(
    options: list[tuple[str, str]],
    value: str,
    label: str,
    width: float = 200,
    **kwargs,
) -> ft.Dropdown:
    """Dropdown canónico para Organizar/Dividir. Alineado con InputDecorationTheme y SHRINK_WRAP."""
    _bc = kwargs.pop("border_color", BORDER_CONTROL)
    _fbc = kwargs.pop("focused_border_color", ACCENT)
    _br = kwargs.pop("border", None)
    _bg = kwargs.pop("bgcolor", BG_INSET)
    return ft.Dropdown(
        options=[ft.dropdown.Option(key=k, text=t) for k, t in options],
        value=value,
        label=label,
        width=width,
        bgcolor=_bg,
        filled=kwargs.pop("filled", True),
        fill_color=kwargs.pop("fill_color", _bg),
        dense=kwargs.pop("dense", True),
        content_padding=kwargs.pop(
            "content_padding", ft.Padding.symmetric(horizontal=12, vertical=8)
        ),
        border=_br if _br is not None else input_border(_bc, _fbc, RADIUS_SHARP),
        label_style=kwargs.pop(
            "label_style",
            ft.TextStyle(color=TEXT_MUTED, size=FS_META, font_family=FONT_HEADLINE),
        ),
        text_style=kwargs.pop(
            "text_style",
            ft.TextStyle(color=TEXT_PRIMARY, size=12, font_family=FONT_TEXT),
        ),
        text_size=kwargs.pop("text_size", 12),
        **kwargs,
    )


def show_dialog(page: ft.Page, dlg: ft.AlertDialog) -> None:
    """Abre ``dlg`` usando el canal estándar de ``page.show_dialog`` (adaptado a compacto)."""
    adapt_dialog_for_compact(page, dlg)
    page.show_dialog(dlg)


def close_dialog(page: ft.Page, dlg: ft.AlertDialog | None) -> None:
    """Cierra ``dlg`` actualizando solo el diálogo (evita ``page.update()`` completo)."""
    if dlg is None:
        return
    try:
        dlg.open = False
        if control_page(dlg) is not None:
            dlg.update()
        else:
            page.update()
    except Exception:
        try:
            page.update()
        except Exception:
            pass


def notify(
    page: ft.Page,
    msg: str,
    kind: str = "info",
    *,
    action: str | None = None,
    on_action=None,
    duration: int | None = None,
) -> ft.SnackBar:
    """Toast flotante en esquina inferior derecha con duración máxima garantizada."""
    from ui.theme.tokens import BG_PANEL as _BG_PANEL, ERROR_COL as _ERR

    bgcolor = _ERR if kind == "error" else _BG_PANEL
    max_ms = int(duration) if duration else (4500 if action else 3000)
    raw_w = getattr(page, "width", None)
    page_w = int(raw_w) if isinstance(raw_w, (int, float)) and raw_w > 0 else 0
    toast_w = 400 if action else 340
    left_margin = max(24, page_w - toast_w - 20) if page_w > toast_w + 44 else 24
    snack = ft.SnackBar(
        content=ft.Text(msg, color=TEXT_PRIMARY, font_family=FONT_TEXT, size=12, opacity=1.0),
        bgcolor=bgcolor,
        duration=max_ms,
        persist=False,
        behavior=ft.SnackBarBehavior.FLOATING,
        margin=ft.Margin.only(left=left_margin, right=20, bottom=92),
        shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
        dismiss_direction=ft.DismissDirection.HORIZONTAL,
        action=action,
        on_action=on_action,
        show_close_icon=True,
        close_icon_color=ACCENT,
    )
    show_fn = getattr(page, "show_dialog", None)
    if callable(show_fn):
        try:
            show_fn(snack)
            return snack
        except Exception:
            pass
    page.overlay[:] = [
        c for c in page.overlay
        if not (isinstance(c, ft.SnackBar) and not getattr(c, "open", False))
    ]
    page.overlay.append(snack)
    snack.open = True
    page.update()
    return snack


def status_banner(
    message: str,
    *,
    icon: str = PIcons.INFO,
    kind: str = "warning",
    action: ft.Control | None = None,
) -> ft.Container:
    """Banner persistente de estado, con acción opcional.

    A diferencia de ``notify`` no desaparece solo: sirve para condiciones que
    el usuario debe resolver (FFmpeg ausente, rate limit en curso). El texto
    queda en ``container.content.controls[1]`` para poder actualizarlo sin
    reconstruir el banner.
    """
    accent = WARNING if kind == "warning" else ERROR_COL
    is_glyph = bool(icon and len(icon) == 1 and ord(icon) >= 0xE000)
    icon_ctrl = (
        app_icon(icon, color=accent, size=14)
        if is_glyph
        else ft.Icon(icon, color=accent, size=14)
    )
    row_controls: list[ft.Control] = [
        icon_ctrl,
        ft.Text(
            message,
            size=FS_META,
            color=accent,
            font_family=mono_family("light"),
            opacity=1.0,
            expand=True,
        ),
    ]
    if action is not None:
        row_controls.append(action)
    return ft.Container(
        content=ft.Row(row_controls, spacing=SPACE_2,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=WARN_BG if kind == "warning" else BG_PANEL,
        border=ft.Border.all(0.8, WARN_BORDER if kind == "warning" else accent),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        visible=False,
    )


def _section_label(text: str) -> ft.Text:
    """
    Crea un label de sección con tipografía uppercase y letter-spacing.
    
    Utilizado para encabezados de secciones y categorías en la UI.
    Implementa tipografía condensada con tracking amplio (1.4px) para
    máxima legibilidad en tamaños pequeños.
    
    Args:
        text: Texto del label (se renderiza en uppercase automáticamente).
    
    Returns:
        Componente ft.Text configurado con estilos de sección.
    
    Example:
        >>> label = _section_label("PLAYLISTS")
        >>> # Renderiza: "PLAYLISTS" en gris dim con tracking amplio
    
    Note:
        El letter-spacing de 1.4px es crítico para legibilidad en
        tamaños de fuente pequeños (9pt). Sin tracking, las letras
        uppercase se perciben aglomeradas.
    """
    return ft.Text(
        text, size=FS_META, color=TEXT_MUTED,
        font_family=FONT_HEADLINE_BOLD,
        style=ft.TextStyle(letter_spacing=1.4),
        opacity=1.0,
    )


def section_label(text: str) -> ft.Text:
    """Alias público de _section_label para reutilizar sin guion bajo."""
    return _section_label(text)


def _primary_btn(
    text: str,
    icon: str,
    on_click,
    width=None,
    height=None,
    *,
    disabled: bool = False,
    expand: bool = False,
) -> ft.Button:
    """
    Crea un botón primario con fondo de acento y elevación en hover.
    
    Botón de acción principal con estados interactivos completos:
    - Default: Fondo azul acento sin elevación
    - Hover: Fondo azul claro con elevación 6 y sombra de halo
    - Pressed: Fondo azul oscuro sin elevación
    - Disabled: Fondo gris atenuado y texto muted
    
    Args:
        text: Texto del botón.
        icon: Glifo Unicode de Phosphor (ej: PIcons.PLAY) o icono de Flet.
        on_click: Callback ejecutado al hacer clic.
        width: Ancho opcional del botón en píxeles.
        height: Alto opcional del botón en píxeles.
    
    Returns:
        Componente ft.Button configurado con estilos primarios.
    
    Example:
        >>> btn = _primary_btn(
        ...     "Transferir",
        ...     PIcons.ARROWS_LEFT_RIGHT,
        ...     on_click=lambda e: print("Transferir")
        ... )
    
    Note:
        La elevación en hover (6px) con sombra de halo proporciona feedback
        táctil visual que indica interactividad. La animación de 120ms
        es suficientemente rápida para sentirse responsiva sin ser abrupta.
    """
    is_glyph = bool(icon and len(icon) == 1 and ord(icon) >= 0xE000)
    lbl = app_text(text, size=13, color=ON_ACCENT, font_family=FONT_HEADLINE, opacity=1.0)
    if is_glyph:
        btn_content = ft.Row(
            [app_icon(icon, size=18, color=ON_ACCENT), lbl],
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
            spacing=SPACE_2,
        )
        btn_icon = None
    else:
        btn_content = lbl
        btn_icon = icon

    eff_height = scaled_height(height) if height is not None else None
    pad_v = SPACE_0 if (eff_height is not None and eff_height <= 42) else SPACE_3
    btn = ft.Button(
        content=btn_content,
        icon=btn_icon,
        on_click=on_click,
        style=ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: ACCENT,
                ft.ControlState.HOVERED: ACCENT_HOVER,
                ft.ControlState.PRESSED: ACCENT_DIM,
                ft.ControlState.DISABLED: BG_HOVER,
            },
            color={ft.ControlState.DEFAULT: ON_ACCENT, ft.ControlState.DISABLED: TEXT_MUTED},
            # Relieve de papel: sombra dura de tinta que se hunde al pulsar.
            elevation={
                ft.ControlState.DEFAULT: PAPER_LIFT,
                ft.ControlState.HOVERED: PAPER_LIFT + 2,
                ft.ControlState.PRESSED: 0,
                ft.ControlState.DISABLED: 0,
            },
            side={
                ft.ControlState.DEFAULT: None,
                ft.ControlState.HOVERED: ft.BorderSide(1, BORDER_LIGHT),
                ft.ControlState.PRESSED: None,
                ft.ControlState.DISABLED: None,
            },
            shadow_color=SHADOW_INK,
            shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
            padding=ft.Padding.symmetric(horizontal=16, vertical=pad_v),
            animation_duration=MOTION_PRESS_MS,
        ),
        width=width,
        height=eff_height,
        disabled=disabled,
        expand=True if expand else None,
    )
    if height is not None:
        btn._base_height = height
    return btn


def _ghost_btn(text: str, icon: str | None, on_click, width=None, height=None, disabled: bool = False, expand: bool = False) -> ft.OutlinedButton:
    """
    Crea un botón secundario con borde y fondo transparente.
    
    Botón de acción secundaria con énfasis visual reducido:
    - Default: Borde gris oscuro, texto muted
    - Hover: Borde azul acento, texto primary
    - Disabled: Opacidad reducida, no interactivo
    
    Args:
        text: Texto del botón.
        icon: Nombre del icono de Flet o glifo Unicode de PIcons.
        on_click: Callback ejecutado al hacer clic.
        width: Ancho opcional del botón en píxeles.
        height: Alto opcional del botón en píxeles.
        disabled: Si True, el botón se renderiza deshabilitado.
    
    Returns:
        Componente ft.OutlinedButton configurado con estilos ghost.
    
    Example:
        >>> btn = _ghost_btn(
        ...     "Cancelar",
        ...     PIcons.X,
        ...     on_click=lambda e: print("Cancelar"),
        ...     disabled=False
        ... )
    
    Note:
        Los botones ghost son ideales para acciones secundarias o
        destructivas que no deben competir visualmente con la acción
        primaria. El cambio de borde a acento en hover proporciona
        feedback claro sin ser intrusivo.
    """
    is_glyph = bool(icon and len(icon) == 1 and ord(icon) >= 0xE000)
    lbl = app_text(text, size=13, color=TEXT_MUTED, font_family=FONT_HEADLINE, opacity=1.0)
    if is_glyph:
        btn_content = ft.Row(
            [app_icon(icon, size=18, color=TEXT_MUTED), lbl],
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
            spacing=SPACE_2,
        )
        btn_icon = None
    else:
        btn_content = lbl
        btn_icon = icon

    eff_height = scaled_height(height) if height is not None else None
    pad_v = SPACE_0 if (eff_height is not None and eff_height <= 42) else SPACE_3
    btn = ft.OutlinedButton(
        content=btn_content,
        icon=btn_icon,
        on_click=on_click,
        disabled=disabled,
        style=ft.ButtonStyle(
            bgcolor={
                ft.ControlState.DEFAULT: BG_SURFACE,
                ft.ControlState.HOVERED: BG_HOVER,
                ft.ControlState.PRESSED: BG_INSET,
                ft.ControlState.DISABLED: ft.Colors.TRANSPARENT,
            },
            color={
                ft.ControlState.DEFAULT: TEXT_MUTED,
                ft.ControlState.HOVERED: TEXT_PRIMARY,
            },
            elevation={
                ft.ControlState.DEFAULT: PAPER_LIFT_SM,
                ft.ControlState.HOVERED: PAPER_LIFT,
                ft.ControlState.PRESSED: 0,
                ft.ControlState.DISABLED: 0,
            },
            shadow_color=SHADOW_INK,
            side={
                ft.ControlState.DEFAULT: ft.BorderSide(1, BORDER_CONTROL),
                ft.ControlState.HOVERED: ft.BorderSide(1, ACCENT),
                ft.ControlState.PRESSED: ft.BorderSide(1, ACCENT_DIM),
            },
            shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
            padding=ft.Padding.symmetric(horizontal=14, vertical=pad_v),
            animation_duration=MOTION_PRESS_MS,
        ),
        width=width,
        height=eff_height,
        expand=True if expand else None,
    )
    if height is not None:
        btn._base_height = height
    return btn


def set_button_text(btn: ft.Control | None, text: str, *, icon: str | None = None) -> None:
    """Actualiza el texto (y opcionalmente el glifo) de un botón creado con ``_primary_btn``, ``_ghost_btn`` o ``dialog_action``."""
    if btn is None:
        return
    content = getattr(btn, "content", None)
    if isinstance(content, ft.Row) and content.controls:
        if icon is not None and len(content.controls) >= 2 and hasattr(content.controls[0], "value"):
            content.controls[0].value = icon
        last = content.controls[-1]
        if hasattr(last, "value"):
            last.value = text
            return
    if hasattr(content, "value"):
        content.value = text
        return
    try:
        btn.text = text  # type: ignore[attr-defined]
    except Exception:
        pass



def _status_icon(status: str) -> ft.Control:
    """
    Retorna un icono de estado para tracking visual de transferencias.
    
    Mapea estados de transferencia a iconos y colores semánticos:
    - found: Check verde (canción encontrada en plataforma destino)
    - not_found: X roja (canción no encontrada)
    - searching: Loop azul (búsqueda en progreso)
    - transferred: Cloud verde (transferencia completada)
    - error: Error rojo (fallo en transferencia)
    - pending: Radio button gris (pendiente de procesar)
    - local_pending: Folder naranja (cargado desde archivo local)
    - revision_necesaria: Flag naranja (requiere revisión manual)
    
    Args:
        status: String identificando el estado de la canción.
    
    Returns:
        Componente ft.Icon con icono y color apropiados.
    
    Example:
        >>> icon = _status_icon("found")
        >>> # Retorna: Icono de check verde
        >>> icon = _status_icon("revision_necesaria")
        >>> # Retorna: Icono de flag naranja
    
    Note:
        Los colores semánticos son críticos para escaneo visual rápido
        en listas largas de canciones. Verde = éxito, Rojo = error,
        Naranja = atención requerida, Azul = en progreso, Gris = pendiente.
        
        El tamaño de 15px está optimizado para alineación vertical con
        texto de 13-14px en filas de canciones.
    """
    icons = {
        "found":                (PIcons.CHECK_CIRCLE,     SUCCESS,   True),
        "not_found":            (PIcons.X,                ERROR_COL, False),
        "searching":            (PIcons.ARROWS_CLOCKWISE, ACCENT,    False),
        "transferred":          (PIcons.CHECK_CIRCLE,     SUCCESS,   True),
        "error":                (PIcons.WARNING_CIRCLE,   ERROR_COL, True),
        "pending":              (PIcons.CLOCK,            TEXT_MUTED, False),
        "local_pending":        (PIcons.FOLDER,           WARNING,   False),
        "revision_necesaria":   (PIcons.WARNING,          WARNING,   True),
    }
    ico, col, fill = icons.get(status, (PIcons.CLOCK, TEXT_MUTED, False))
    return app_icon(ico, color=col, size=15, fill=fill)


def make_scroll_collapse_handler(
    targets,
    *,
    collapse_at: float = 28.0,
    expand_at: float = 8.0,
    up_delta: float = 16.0,
    min_extent: float = 120.0,
    cooldown_s: float = 0.25,
):
    """Devuelve ``(on_scroll, reset)`` para colapsar cabeceras al scrollear en móvil.

    Conserva ``item_extent`` en listas virtualizadas sin meter la cabecera dentro
    del ``ListView`` y evita rebotes de layout tras ocultar/mostrar controles.
    """
    import time as _time

    target_list = list(targets)
    state = {"collapsed": False, "last_px": 0.0, "toggled_at": 0.0}

    def _apply(collapsed: bool) -> None:
        state["collapsed"] = collapsed
        state["toggled_at"] = _time.monotonic()
        for ctrl in target_list:
            ctrl.visible = not collapsed
            safe_update(ctrl)

    def _on_scroll(e) -> None:
        pixels = float(getattr(e, "pixels", 0.0) or 0.0)
        raw_delta = getattr(e, "scroll_delta", None)
        delta = float(raw_delta) if raw_delta is not None else (pixels - state["last_px"])
        state["last_px"] = pixels
        max_ext = getattr(e, "max_scroll_extent", None)

        if pixels <= expand_at:
            if state["collapsed"]:
                _apply(False)
            return

        now = _time.monotonic()
        if (now - state["toggled_at"]) < cooldown_s:
            return

        if not state["collapsed"]:
            if max_ext is not None and float(max_ext) < min_extent:
                return
            if pixels >= collapse_at and delta > 4.0:
                _apply(True)
        elif delta <= -up_delta:
            _apply(False)

    def _reset() -> None:
        state["last_px"] = 0.0
        if state["collapsed"]:
            _apply(False)

    return _on_scroll, _reset


def wrap_swipe_down_dismiss(
    content: ft.Control,
    on_dismiss,
    *,
    on_tap=None,
    threshold: float = SWIPE_MIN_DISTANCE,
    velocity: float = SWIPE_MIN_VELOCITY,
) -> ft.GestureDetector:
    """Envuelve un tirador o cabecera de hoja para cerrar por swipe-down."""
    drag = {"dy": 0.0}

    def _on_update(e: ft.DragUpdateEvent) -> None:
        local = getattr(e, "local_delta", None)
        dy = float(local.y if local is not None else getattr(e, "delta_y", 0.0) or 0.0)
        drag["dy"] = max(0.0, drag["dy"] + dy)

    def _on_end(e: ft.DragEndEvent) -> None:
        vel = float(getattr(e, "primary_velocity", 0.0) or 0.0)
        moved = drag["dy"]
        drag["dy"] = 0.0
        if moved >= threshold or vel >= velocity:
            on_dismiss()

    def _on_cancel(_e=None) -> None:
        drag["dy"] = 0.0

    return ft.GestureDetector(
        content=content,
        on_tap=on_tap,
        on_vertical_drag_update=_on_update,
        on_vertical_drag_end=_on_end,
        on_vertical_drag_cancel=_on_cancel,
        drag_interval=16,
    )


def sheet_drag_handle(
    *,
    on_tap=None,
    on_dismiss=None,
    on_vertical_drag_update=None,
    on_vertical_drag_end=None,
    tooltip: str | None = None,
    subtle: bool = False,
) -> ft.Control:
    """Tirador superior para BottomSheets y escenas móviles."""
    if subtle:
        pill = ft.Container(
            width=36,
            height=4,
            bgcolor=BORDER_CONTROL,
            border_radius=RADIUS_SHARP,
            tooltip=tooltip,
        )
    else:
        pill = ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3 + SPACE_1, vertical=7),
            tooltip=tooltip,
            content=ft.Row(
                controls=[
                    ft.Container(width=12, height=2, bgcolor=BORDER_CONTROL),
                    ft.Container(width=38, height=3.5, bgcolor=ACCENT, border_radius=RADIUS_SHARP),
                    ft.Container(width=12, height=2, bgcolor=BORDER_CONTROL),
                ],
                spacing=SPACE_2,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
    bar = ft.Container(
        alignment=ft.Alignment.CENTER,
        padding=ft.Padding.symmetric(vertical=SPACE_2),
        content=pill,
    )
    if on_dismiss is not None and on_vertical_drag_update is None and on_vertical_drag_end is None:
        return wrap_swipe_down_dismiss(
            bar,
            on_dismiss,
            on_tap=on_tap if on_tap is not None else (lambda _e: on_dismiss()),
        )
    if on_tap is not None or on_vertical_drag_update is not None or on_vertical_drag_end is not None:
        return ft.GestureDetector(
            content=bar,
            on_tap=on_tap,
            on_vertical_drag_update=on_vertical_drag_update,
            on_vertical_drag_end=on_vertical_drag_end,
            drag_interval=16,
        )
    return bar


def _ensure_url_launcher(page: ft.Page) -> Any | None:
    """Obtiene o registra una instancia única de ``ft.UrlLauncher`` en ``page.services``."""
    launcher_cls = getattr(ft, "UrlLauncher", None)
    if launcher_cls is None:
        return None
    existing = getattr(page, "_url_launcher_service", None)
    if isinstance(existing, launcher_cls):
        return existing
    try:
        launcher = launcher_cls()
    except Exception:
        return None
    services = getattr(page, "services", None)
    if isinstance(services, list):
        services.append(launcher)
    try:
        setattr(page, "_url_launcher_service", launcher)
    except Exception:
        pass
    return launcher


def open_external(page: ft.Page | None, url: str) -> None:
    """Abre una URL externa usando ``ft.UrlLauncher`` (Flet 1.1.4+) o ``page.launch_url``.

    Cae a ``webbrowser.open`` en escritorio cuando no hay servicio Flet disponible.
    """
    if not url:
        return
    if page is not None:
        launcher = _ensure_url_launcher(page)
        if launcher is not None and hasattr(launcher, "launch_url"):
            async def _launch() -> None:
                try:
                    await launcher.launch_url(url)
                except Exception:
                    pass

            if hasattr(page, "run_task"):
                try:
                    page.run_task(_launch)
                    return
                except Exception:
                    pass
            try:
                asyncio.get_running_loop().create_task(_launch())
                return
            except RuntimeError:
                pass
    result = None
    try:
        if page is not None and hasattr(page, "launch_url"):
            result = page.launch_url(url)
    except Exception:
        result = None
    if asyncio.iscoroutine(result):
        try:
            asyncio.get_running_loop().create_task(result)
            return
        except RuntimeError:
            try:
                result.close()
            except Exception:
                pass
    elif result is not None:
        return
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        pass


def open_in_preferred_browser(
    page: ft.Page | None,
    url: str,
    preferred_source: str | None = None,
    *,
    platform: str | None = None,
) -> None:
    """Abre ``url`` en el navegador elegido si está instalado; si falla, cae al del sistema."""
    if not url:
        return
    try:
        from services.browser_session import resolve_browser_launch_command

        cmd, target_label = resolve_browser_launch_command(
            url, preferred_source, platform=platform
        )
    except Exception:
        cmd, target_label = None, None

    if cmd:
        try:
            import subprocess

            subprocess.Popen(
                cmd,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass

    open_external(page, url)
    if target_label and page is not None:
        notify(
            page,
            t("components.widgets.browser_fallback", browser=target_label),
            kind="info",
        )


# ── Relieve de papel, selección, chips y foco ─────────────────────


def popover_shadow() -> ft.BoxShadow:
    """Sombra ambiental de menús superpuestos al lienzo."""
    return ft.BoxShadow(
        blur_radius=POPOVER_BLUR,
        spread_radius=POPOVER_SPREAD,
        color=ft.Colors.with_opacity(POPOVER_OPACITY, BG_DEEP),
        offset=ft.Offset(0, POPOVER_OFFSET_Y),
    )


def paper_shadow(
    layers: int = 1,
    lift: float = PAPER_LIFT,
    *,
    pressed: bool = False,
) -> list[ft.BoxShadow]:
    """Sombra dura con luz única arriba-izquierda (+x, +y) según gramática del demo."""
    if pressed:
        return [
            ft.BoxShadow(
                blur_radius=0,
                spread_radius=0,
                offset=ft.Offset(1, 1),
                color=SHADOW_INK,
            )
        ]
    shadows = [
        ft.BoxShadow(
            blur_radius=0,
            spread_radius=0,
            offset=ft.Offset(lift, lift),
            color=SHADOW_INK,
        )
    ]
    if layers >= 2:
        shadows.append(
            ft.BoxShadow(
                blur_radius=0,
                spread_radius=0,
                offset=ft.Offset(lift * 2, lift * 2),
                color=SHADOW_INK_2,
            )
        )
    return shadows


def paper_border(
    color: str = BORDER_CONTROL,
    *,
    canto_color: str = BORDER_LIGHT,
    side_width: float = 0.8,
    canto_width: float = PAPER_CANTO_PX,
) -> ft.Border:
    """Borde de hoja con filete inferior (canto de 2 px) para tarjetas y platters."""
    return ft.Border(
        left=ft.BorderSide(side_width, color),
        top=ft.BorderSide(side_width, color),
        right=ft.BorderSide(side_width, color),
        bottom=ft.BorderSide(canto_width, canto_color),
    )


def apply_paper_relief(
    control: ft.Container,
    *,
    layers: int = 1,
    lift: float = PAPER_LIFT,
    border_color: str = BORDER_CONTROL,
    canto_color: str = BORDER_LIGHT,
    side_width: float = 0.8,
    canto: bool = True,
    pressed: bool = False,
) -> ft.Container:
    """Aplica sombra dura (+x, +y) y canto inferior de 2 px a un ``ft.Container``."""
    control.shadow = paper_shadow(layers=layers, lift=lift, pressed=pressed)
    if canto:
        control.border = paper_border(
            border_color,
            canto_color=canto_color,
            side_width=side_width,
        )
    return control


def selection_border(
    selected: bool,
    *,
    base_color: str | None = None,
    bar_color: str | None = None,
    bar_width: float = SELECTION_BAR_W,
    bottom_width: float = ROW_DIVIDER_W,
) -> ft.Border:
    """Marca de selección de 2 px a la izquierda sin fondo tintado en filas."""
    resolved_base = BORDER_ROW if base_color is None else base_color
    resolved_bar = ACCENT if bar_color is None else bar_color
    if not selected:
        return ft.Border(
            left=ft.BorderSide(bar_width, ft.Colors.TRANSPARENT),
            bottom=ft.BorderSide(bottom_width, resolved_base),
        )
    return ft.Border(
        left=ft.BorderSide(bar_width, resolved_bar),
        bottom=ft.BorderSide(bottom_width, resolved_base),
    )


EXPLICIT_GLYPH = "禁"
EXPLICIT_LETTER = "E"


def _resolve_explicit_badge_style(style: str | None = None) -> str:
    if style in ("hanko", "letter"):
        return style
    from services import settings_store
    return settings_store.get_explicit_badge_style()


def sync_explicit_badge(badge: ft.Container, *, style: str | None = None) -> ft.Container:
    """Aplica el estilo activo (``hanko`` 禁 o ``letter`` E) y tooltip a un badge explícito."""
    resolved = _resolve_explicit_badge_style(style)
    badge.tooltip = t("components.explicit_badge.tooltip")
    if resolved == "letter":
        badge.bgcolor = BG_SURFACE
        badge.border = ft.Border.all(0.8, BORDER_LIGHT)
        badge.rotate = ft.Rotate(0.0)
        glyph_ctrl = ft.Text(
            EXPLICIT_LETTER,
            size=9,
            color=TEXT_MUTED,
            font_family=mono_family("bold"),
        )
    else:
        badge.bgcolor = SEAL_COLOR
        badge.border = None
        badge.rotate = ft.Rotate(-0.05)
        glyph_ctrl = ft.Text(
            EXPLICIT_GLYPH,
            size=9,
            color=PAPER_BG,
            font_family=font_family_for(EXPLICIT_GLYPH, "bold"),
        )
    badge.content = glyph_ctrl
    return badge


def explicit_badge(*, style: str | None = None, visible: bool = True) -> ft.Container:
    """Etiqueta compacta de contenido explícito (sello hanko 禁 o letra E)."""
    badge = ft.Container(
        width=15,
        height=15,
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment.CENTER,
        visible=visible,
    )
    return sync_explicit_badge(badge, style=style)


def title_line_with_explicit(title_text: ft.Text, is_explicit: bool) -> ft.Control:
    """Devuelve ``title_text`` o una fila con la etiqueta explícita junto al título."""
    if not is_explicit:
        return title_text
    title_text.expand = True
    return ft.Row(
        controls=[explicit_badge(), title_text],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def status_chip(
    label: str,
    *,
    kind: str = "neutral",
    icon: str | None = None,
) -> ft.Container:
    """Chip de estado compacto (``ok``/``warn``/``err``/``accent``/``neutral``)."""
    palette = {
        "ok": SUCCESS,
        "warn": WARNING,
        "err": ERROR_COL,
        "accent": ACCENT,
        "neutral": TEXT_MUTED,
    }
    fg = palette.get(kind, TEXT_MUTED)
    border_col = fg if kind != "neutral" else BORDER_LIGHT
    controls: list[ft.Control] = []
    if icon:
        is_glyph = len(icon) == 1 and ord(icon) >= 0xE000
        controls.append(
            app_icon(icon, size=12, color=fg)
            if is_glyph
            else ft.Icon(icon, size=12, color=fg)
        )
    controls.append(
        ft.Text(
            label.upper(),
            size=FS_META,
            color=fg,
            font_family=mono_family("regular"),
            no_wrap=True,
            style=ft.TextStyle(letter_spacing=1.1),
        )
    )
    return ft.Container(
        content=ft.Row(
            controls,
            spacing=SPACE_1,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.symmetric(horizontal=6, vertical=3),
        border=ft.Border.all(0.8, border_col),
        border_radius=RADIUS_SHARP,
        bgcolor=ft.Colors.TRANSPARENT,
    )


def focus_ring_container(
    content: ft.Control,
    *,
    focused: bool = False,
    radius: float = RADIUS_SHARP,
    expand: bool = False,
    padding: float = FOCUS_RING_OFFSET,
    ring_width: float | None = None,
    ring_color: str = ACCENT,
) -> ft.Container:
    """Envuelve un control con anillo de foco externo 2+2 px a 0 ms."""
    eff_w = effective_focus_ring_width() if ring_width is None else ring_width
    return ft.Container(
        content=content,
        padding=ft.Padding.all(padding),
        border=ft.Border.all(
            eff_w,
            ring_color if focused else ft.Colors.TRANSPARENT,
        ),
        border_radius=radius,
        expand=expand or None,
        animate=None,
    )


def set_focus_ring_container(
    wrapper: ft.Container,
    focused: bool,
    *,
    ring_color: str = ACCENT,
    ring_width: float | None = None,
    update: bool = False,
) -> ft.Container:
    """Actualiza el anillo de foco 2+2 px de ``focus_ring_container`` sin animar."""
    eff_w = effective_focus_ring_width() if ring_width is None else ring_width
    wrapper.border = ft.Border.all(
        eff_w,
        ring_color if focused else ft.Colors.TRANSPARENT,
    )
    wrapper.animate = None
    if update:
        safe_update(wrapper)
    return wrapper


def apply_region_focus(
    control: ft.Container,
    focused: bool,
    *,
    base_border: ft.Border | None = None,
    base_color: str = BORDER_MUTED,
    base_width: float = 0.8,
    ring_color: str = ACCENT,
    ring_width: float | None = None,
    inset: bool = False,
    update: bool = False,
) -> ft.Container:
    """Pinta el anillo de foco visible de región (0 ms, sin halo difuso en filas)."""
    eff_w = effective_focus_ring_width() if ring_width is None else ring_width
    if focused:
        control.border = ft.Border.all(eff_w, ring_color)
    else:
        control.border = (
            base_border
            if base_border is not None
            else ft.Border.all(base_width, base_color)
        )
    if inset:
        control.shadow = []
    control.animate = None
    if update:
        safe_update(control)
    return control




# ── Helpers Sala de escucha (Ola 1) ──────────────────────────────────────────

def kicker(text: str, color: str = TEXT_MUTED) -> ft.Text:
    """Etiqueta mono 11 px en mayúsculas con letter-spacing amplio."""
    return ft.Text(
        (text or "").upper(),
        size=11,
        color=color,
        font_family=mono_family("regular"),
        no_wrap=True,
        style=ft.TextStyle(letter_spacing=1.3),
    )


class TabUnderline(ft.Row):
    """Pestañas subrayadas que se construyen una vez y solo cambian de activo.

    Reconstruir el ``Row`` en cada cambio reemplaza el subárbol y reinicia el
    ``animate`` de 120 ms, así que el subrayado aparecía de golpe. Mutando los
    mismos controles, el motor interpola el borde y también el color.
    """

    def __init__(
        self,
        items: Sequence[tuple[str, str]],
        active_key: str,
        on_change: Callable[[str], None],
    ) -> None:
        self._on_change = on_change
        self._tabs: dict[str, tuple[ft.Container, ft.Text]] = {}
        self._order: list[str] = []
        self._active = ""
        controls: list[ft.Control] = []
        for key, label in items:
            k = str(key)
            txt = ft.Text(label, size=13, color=TEXT_MUTED, font_family=FONT_MEDIUM)
            box = ft.Container(
                content=txt,
                padding=ft.Padding.only(left=2, right=2, top=6, bottom=8),
                border=ft.Border(bottom=ft.BorderSide(2, ft.Colors.TRANSPARENT)),
                ink=True,
                on_click=lambda _e, kk=k: self._select(kk),
                animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            )
            self._tabs[k] = (box, txt)
            self._order.append(k)
            controls.append(box)
        super().__init__(controls=controls, spacing=SPACE_5, tight=True)
        self.set_active(active_key, update=False)

    @property
    def active(self) -> str:
        return self._active

    def set_active(self, key: str, *, update: bool = True) -> None:
        k = str(key)
        if k not in self._tabs:
            k = self._order[0] if self._order else ""
        self._active = k
        for tab_key, (box, txt) in self._tabs.items():
            active = tab_key == k
            box.border = ft.Border(
                bottom=ft.BorderSide(2, ACCENT if active else ft.Colors.TRANSPARENT)
            )
            txt.color = TEXT_PRIMARY if active else TEXT_MUTED
            txt.font_family = FONT_SEMI if active else FONT_MEDIUM
        if update:
            safe_update(self)

    def _select(self, key: str) -> None:
        changed = key != self._active
        self.set_active(key)
        if changed and callable(self._on_change):
            self._on_change(key)


def tab_underline(
    items: Sequence[tuple[str, str]],
    active_key: str,
    on_change: Callable[[str], None],
) -> TabUnderline:
    """Pestañas subrayadas: ``items`` = [(clave, etiqueta)]; activa con línea ACCENT de 2 px."""
    return TabUnderline(items, active_key, on_change)


class SegmentedToggle(ft.Container):
    """Control segmentado afilado (Neo-Ukiyo, ``RADIUS_SHARP``) compatible con ``.selected`` y ``.value``."""

    def __init__(
        self,
        options: Sequence[tuple[str, str]],
        value: str,
        on_change: Callable | None = None,
        *,
        height: int = 34,
        expand: bool = False,
        text_size: int = 11,
        item_padding_h: int = SPACE_3,
        disabled: bool = False,
    ) -> None:
        self._options = [(str(k), str(lbl)) for k, lbl in options]
        valid_keys = [k for k, _ in self._options]
        self._value = str(value) if str(value) in valid_keys else (valid_keys[0] if valid_keys else "")
        self._on_change_cb = on_change
        self._text_size = text_size
        self._item_controls: dict[str, tuple[ft.Container, ft.Text]] = {}
        self._expand_items = bool(expand)
        self._disabled_val = bool(disabled)
        eff_height = int(scaled_height(height) or height)

        row_controls: list[ft.Control] = []
        for idx, (key, label) in enumerate(self._options):
            txt = app_text(
                label,
                size=text_size,
                color=TEXT_MUTED,
                font_family=FONT_HEADLINE,
                no_wrap=True,
            )
            seg = ft.Container(
                content=txt,
                height=eff_height - 2,
                padding=ft.Padding.symmetric(horizontal=item_padding_h),
                alignment=ft.Alignment.CENTER,
                border_radius=RADIUS_NONE,
                # Flet 1.1.2 envuelve en Expanded cualquier `expand` no nulo,
                # incluso False; dentro de un Row(wrap=True) eso rompe Flutter.
                expand=True if self._expand_items else None,
                ink=not self._disabled_val,
                disabled=self._disabled_val,
                animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
                on_click=lambda _e, k=key: self._select(k, emit=True),
            )
            seg._base_height = max(24, height - 2)
            self._item_controls[key] = (seg, txt)
            if idx > 0:
                row_controls.append(ft.Container(width=1, height=max(16, eff_height - 8), bgcolor=BORDER_MUTED))
            row_controls.append(seg)

        super().__init__(
            content=ft.Row(
                controls=row_controls,
                spacing=SPACE_0,
                tight=not self._expand_items,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            height=eff_height,
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            expand=True if expand else None,
            disabled=self._disabled_val,
            opacity=0.45 if self._disabled_val else 1.0,
        )
        self._base_height = height
        self._apply_styles()

    @property
    def disabled(self) -> bool:
        return bool(getattr(self, "_disabled_val", False))

    @disabled.setter
    def disabled(self, val: bool) -> None:
        self._disabled_val = bool(val)
        self.opacity = 0.45 if self._disabled_val else 1.0
        self._apply_styles()

    @property
    def value(self) -> str:
        return self._value

    @value.setter
    def value(self, val: str) -> None:
        self._select(str(val), emit=False)

    @property
    def selected(self) -> list[str]:
        return [self._value] if self._value else []

    @selected.setter
    def selected(self, vals) -> None:
        if isinstance(vals, (list, tuple, set)):
            picked = next(iter(vals), "")
        else:
            picked = vals or ""
        self._select(str(picked), emit=False)

    def _apply_styles(self) -> None:
        is_disabled = self.disabled
        for key, (seg, txt) in self._item_controls.items():
            active = key == self._value
            seg.bgcolor = ACCENT_HALO if active else ft.Colors.TRANSPARENT
            seg.border = ft.Border.only(
                bottom=ft.BorderSide(2, ACCENT if active else ft.Colors.TRANSPARENT),
            )
            seg.ink = not is_disabled
            seg.disabled = is_disabled
            txt.color = TEXT_PRIMARY if active else TEXT_MUTED
            txt.font_family = FONT_HEADLINE_BOLD if active else FONT_HEADLINE

    def _select(self, key: str, *, emit: bool) -> None:
        if emit and self.disabled:
            return
        if key not in self._item_controls:
            return
        changed = key != self._value
        self._value = key
        self._apply_styles()
        if emit:
            safe_update(self)
            if changed and callable(self._on_change_cb):
                self._on_change_cb(SimpleNamespace(control=self))


def app_segmented_control(
    options: Sequence[tuple[str, str]],
    selected: str,
    on_change: Callable | None = None,
    *,
    height: int = 34,
    expand: bool = False,
    text_size: int = 11,
    item_padding_h: int = SPACE_3,
    disabled: bool = False,
) -> SegmentedToggle:
    """Control segmentado canónico (``RADIUS_SHARP``, ``BG_INSET``, sin pills Material)."""
    return SegmentedToggle(
        options,
        selected,
        on_change=on_change,
        height=height,
        expand=expand,
        text_size=text_size,
        item_padding_h=item_padding_h,
        disabled=disabled,
    )


def app_segmented_toggle(
    options: Sequence[tuple[str, str]],
    value: str,
    on_change: Callable | None = None,
    *,
    height: int = 34,
    expand: bool = False,
    text_size: int = 11,
    item_padding_h: int = SPACE_3,
    disabled: bool = False,
) -> SegmentedToggle:
    """Alias compatible de ``app_segmented_control``."""
    return app_segmented_control(
        options,
        value,
        on_change=on_change,
        height=height,
        expand=expand,
        text_size=text_size,
        item_padding_h=item_padding_h,
        disabled=disabled,
    )


def segmented_row(control: ft.Control) -> ft.Row:
    """Envuelve un segmentado ``expand=True`` para un ``Column``.

    Dentro de una Column, ``expand`` reparte el alto disponible y el control se
    estira hasta el fondo del contenedor. En una Row el ``expand`` es horizontal,
    así que el segmentado conserva su alto y sigue llenando el ancho.
    """
    return ft.Row([control])


def table_header(columns: Sequence[str | tuple[str, int | None]]) -> ft.Container:
    """Cabecera fija de tabla. Columna = ``"TÍTULO"`` o ``("TÍTULO", expand)``; sin expand se ajusta al contenido."""
    cells: list[ft.Control] = []
    for col in columns:
        label, expand = (col, 1) if isinstance(col, str) else col
        cells.append(ft.Container(content=kicker(label), expand=expand))
    return ft.Container(
        content=ft.Row(cells, spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border=ft.Border(bottom=ft.BorderSide(1, BORDER_ROW)),
    )


def empty_state(
    icon: str,
    title: str,
    subtitle: str = "",
    action_label: str | None = None,
    on_action=None,
) -> ft.Column:
    """Estado vacío alineado a la izquierda: icono Phosphor 24 px, título, frase y botón opcional."""
    controls: list[ft.Control] = [
        app_icon(icon, size=24, color=TEXT_MUTED),
        ft.Text(title, size=15, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
    ]
    if subtitle:
        controls.append(ft.Text(subtitle, size=12, color=TEXT_MUTED, font_family=FONT))
    if action_label and on_action:
        controls.append(_ghost_btn(action_label, None, on_action, height=32))
    return ft.Column(
        controls,
        spacing=SPACE_2,
        horizontal_alignment=ft.CrossAxisAlignment.START,
        tight=True,
    )


def hanko_seal(glyph: str, size: float = 18) -> ft.Container:
    """Sello cuadrado bermellón (radio 2 px) con un glifo."""
    return ft.Container(
        content=ft.Text(
            glyph,
            size=max(8, int(size * 0.6)),
            color=PAPER_BG,
            font_family=FONT_HEADLINE_BOLD,
            text_align=ft.TextAlign.CENTER,
        ),
        width=size,
        height=size,
        bgcolor=HANKO,
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment.CENTER,
    )


def collapsible_drawer(
    title: str,
    subtitle: str,
    content: ft.Control,
    expanded: bool = False,
) -> ft.Container:
    """Cajón colapsable de una línea («REGISTRO · N eventos»); clic en la cabecera alterna el contenido."""
    body = ft.Container(content=content, visible=expanded, padding=ft.Padding.only(top=8))
    caret = app_icon(PIcons.CARET_UP if expanded else PIcons.CARET_DOWN, size=14, color=TEXT_MUTED)

    def _toggle(e=None):
        body.visible = not body.visible
        caret.value = PIcons.CARET_UP if body.visible else PIcons.CARET_DOWN
        safe_update(body)
        safe_update(caret)

    header = ft.Container(
        content=ft.Row(
            [kicker(title), ft.Text(subtitle, size=11, color=TEXT_MUTED, font_family=FONT), ft.Container(expand=True), caret],
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        ink=True,
        on_click=_toggle,
    )
    return ft.Container(
        content=ft.Column([header, body], spacing=SPACE_0, tight=True),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border=ft.Border.all(1, BORDER_ROW),
        border_radius=RADIUS_SHARP,
    )


def platform_select(
    options: Sequence[tuple[str, str, str]],
    value: str | None,
    on_change: Callable[[str], None],
    label: str | None = None,
    expand: bool = False,
    placeholder: str = "",
    disabled: bool = False,
) -> ft.PopupMenuButton:
    """Selector de plataforma: ``options`` = [(clave, etiqueta, glifo PIcons)]; kicker + icono + caret."""
    if label is None:
        label = t("components.widgets.platform_label")
    by_key = {k: (l, g) for k, l, g in options}
    if value in by_key:
        cur_label, cur_glyph = by_key[value]
        is_placeholder = False
    elif placeholder:
        cur_label, cur_glyph = placeholder, PIcons.LINK
        is_placeholder = True
    else:
        cur_label, cur_glyph = next(iter(by_key.values()), ("", PIcons.INFO))
        is_placeholder = False
    icon_color = TEXT_MUTED if (disabled or is_placeholder) else ACCENT
    text_color = TEXT_MUTED if (disabled or is_placeholder) else TEXT_PRIMARY
    face = ft.Container(
        content=ft.Row(
            [
                app_icon(cur_glyph, size=16, color=icon_color),
                kicker(label),
                ft.Text(
                    cur_label,
                    size=12,
                    color=text_color,
                    font_family=FONT_MEDIUM,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    expand=expand,
                ),
                app_icon(PIcons.CARET_DOWN, size=14, color=TEXT_MUTED),
            ],
            spacing=SPACE_2,
            tight=not expand,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        bgcolor=BG_INSET,
        border=(
            paper_border(BORDER_MUTED, canto_color=BORDER_MUTED)
            if disabled
            else paper_border(BORDER_CONTROL, canto_color=BORDER_LIGHT)
        ),
        border_radius=RADIUS_SHARP,
        shadow=None if disabled else paper_shadow(layers=1, lift=PAPER_LIFT_SM),
    )
    return ft.PopupMenuButton(
        content=face,
        bgcolor=BG_PANEL,
        disabled=disabled,
        items=[
            ft.PopupMenuItem(
                content=ft.Row(
                    [app_icon(g, size=16, color=ACCENT if k == value else TEXT_MUTED),
                     ft.Text(l, size=12, color=TEXT_PRIMARY, font_family=FONT)],
                    spacing=SPACE_2,
                ),
                on_click=lambda e, key=k: on_change(key),
            )
            for k, l, g in options
        ],
    )


class AppSwitch(ft.Row):
    """Toggle cuadrado estilo Sala de escucha compatible con la API básica de ``ft.Switch``."""

    def __init__(
        self,
        value: bool = False,
        label: str = "",
        on_change=None,
        disabled: bool = False,
        width: int = 36,
        height: int = 18,
    ) -> None:
        self._value = bool(value)
        self._on_change = on_change
        self._width = width
        self._height = height
        self._thumb_size = max(8, height - 6)
        self._thumb_top = max(1, (height - 2 - self._thumb_size) // 2)

        self._thumb = ft.Container(
            width=self._thumb_size,
            height=self._thumb_size,
            border_radius=RADIUS_SHARP,
            bgcolor=ACCENT if self._value else TEXT_MUTED,
            top=self._thumb_top,
            left=self._thumb_left(),
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            animate_position=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
        )
        self._box = ft.Container(
            width=width,
            height=height,
            border_radius=RADIUS_SHARP,
            border=ft.Border.all(1, ACCENT if self._value else BORDER_CONTROL),
            bgcolor=BG_INSET,
            content=ft.Stack([self._thumb]),
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_click=self._toggle,
        )
        controls: list[ft.Control] = [self._box]
        if label:
            controls.append(
                ft.Container(
                    content=app_text(label, size=12, color=TEXT_PRIMARY),
                    on_click=self._toggle,
                )
            )
        super().__init__(
            controls=controls,
            spacing=SPACE_2,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            disabled=disabled,
            opacity=0.45 if disabled else 1.0,
        )

    def _thumb_left(self) -> int:
        return (self._width - self._thumb_size - 4) if self._value else 2

    def _sync_visuals(self) -> None:
        self._box.border = ft.Border.all(1, ACCENT if self._value else BORDER_CONTROL)
        self._thumb.bgcolor = ACCENT if self._value else TEXT_MUTED
        self._thumb.left = self._thumb_left()
        self.opacity = 0.45 if self.disabled else 1.0

    @property
    def value(self) -> bool:
        return self._value

    @value.setter
    def value(self, val: bool) -> None:
        self._value = bool(val)
        self._sync_visuals()
        safe_update(self)

    def _toggle(self, _e=None) -> None:
        if self.disabled:
            return
        self.value = not self._value
        if self._on_change is not None:
            self._on_change(SimpleNamespace(control=self, page=control_page(self), data=self._value))


def fade_hairline(
    *,
    center_color: str = BORDER_CONTROL,
    halo_color: str = ACCENT_HALO,
    height: int = 1,
) -> ft.Container:
    """Filete horizontal con degradado lineal suave (sin línea dura en bordes)."""
    return ft.Container(
        height=height,
        gradient=ft.LinearGradient(
            begin=ft.Alignment.CENTER_LEFT,
            end=ft.Alignment.CENTER_RIGHT,
            colors=[
                ft.Colors.TRANSPARENT,
                halo_color,
                center_color,
                halo_color,
                ft.Colors.TRANSPARENT,
            ],
            stops=[0.0, 0.2, 0.5, 0.8, 1.0],
        ),
    )


def app_switch(
    value: bool = False,
    label: str = "",
    on_change=None,
    disabled: bool = False,
    width: int = 36,
    height: int = 18,
) -> AppSwitch:
    """Crea un toggle cuadrado estilo Sala de escucha."""
    return AppSwitch(
        value=value,
        label=label,
        on_change=on_change,
        disabled=disabled,
        width=width,
        height=height,
    )
