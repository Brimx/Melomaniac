"""ui/components/buttons.py — Botones, pestañas, selectores segmentados e interruptores."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Callable, Sequence

import flet as ft

from ui.components.base import compact_ui, control_page, safe_update
from ui.components.scaling import FONT_MEDIUM, FONT_SEMI, app_text, scaled_height
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD
from ui.theme.icons import app_icon
from ui.theme.tokens import (
    ACCENT,
    ACCENT_DIM,
    ACCENT_HALO,
    ACCENT_HOVER,
    BG_HOVER,
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    DISABLED_OPACITY,
    MOBILE_TOUCH_TARGET,
    MOTION_HOVER_MS,
    MOTION_PRESS_MS,
    ON_ACCENT,
    PAPER_LIFT,
    PAPER_LIFT_SM,
    RADIUS_NONE,
    RADIUS_SHARP,
    SHADOW_INK,
    SPACE_0,
    SPACE_2,
    SPACE_3,
    SPACE_5,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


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
    lbl = app_text(text, size=13, color=None, font_family=FONT_HEADLINE, opacity=1.0)
    if is_glyph:
        icon_ctrl = app_icon(icon, size=18)
        icon_ctrl.color = None
        btn_content = ft.Row(
            [icon_ctrl, lbl],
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
        opacity=DISABLED_OPACITY if disabled else 1.0,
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
                ft.ControlState.DISABLED: ft.Colors.with_opacity(DISABLED_OPACITY, TEXT_MUTED),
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
                ft.ControlState.DISABLED: ft.BorderSide(1, ft.Colors.with_opacity(DISABLED_OPACITY, BORDER_MUTED)),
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
        # En compacto cada segmento es una zona de 48 px y dibuja dentro su cara.
        touch = compact_ui() and eff_height < MOBILE_TOUCH_TARGET
        self._faces: dict[str, ft.Container] = {}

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
            face = seg
            if touch:
                face = ft.Container(
                    content=txt,
                    height=seg.height,
                    padding=seg.padding,
                    alignment=ft.Alignment.CENTER,
                    animate=seg.animate,
                )
                face._base_height = seg._base_height
                first, last = idx == 0, idx == len(self._options) - 1
                seg.content = ft.Container(
                    content=face,
                    border_radius=ft.BorderRadius.only(
                        top_left=RADIUS_SHARP if first else RADIUS_NONE,
                        bottom_left=RADIUS_SHARP if first else RADIUS_NONE,
                        top_right=RADIUS_SHARP if last else RADIUS_NONE,
                        bottom_right=RADIUS_SHARP if last else RADIUS_NONE,
                    ),
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                )
                seg.height, seg.padding, seg.animate = MOBILE_TOUCH_TARGET, None, None
                seg._base_height = None
            self._faces[key] = face
            self._item_controls[key] = (seg, txt)
            if idx > 0:
                row_controls.append(ft.Container(width=1, height=max(16, eff_height - 8), bgcolor=BORDER_MUTED))
            row_controls.append(seg)

        row = ft.Row(
            controls=row_controls,
            spacing=SPACE_0,
            tight=not self._expand_items,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._row = row
        frame = dict(
            height=eff_height,
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
        )
        if touch:
            drawn = ft.Container(**frame)
            drawn._base_height = height
            body = dict(
                content=ft.Stack(
                    controls=[
                        ft.Container(
                            content=drawn, alignment=ft.Alignment.CENTER,
                            left=0, top=0, right=0, bottom=0,
                        ),
                        row,
                    ],
                ),
                height=MOBILE_TOUCH_TARGET,
            )
        else:
            body = dict(content=row, clip_behavior=ft.ClipBehavior.ANTI_ALIAS, **frame)
        super().__init__(
            **body,
            expand=True if expand else None,
            disabled=self._disabled_val,
            opacity=0.45 if self._disabled_val else 1.0,
        )
        if not touch:
            self._base_height = height
        self._apply_styles()

    def set_expand(self, expand: bool) -> None:
        """Alterna expansión sin dejar ``expand=False`` ni flex dentro de Row tight."""
        flag = bool(expand)
        self._expand_items = flag
        self.expand = True if flag else None
        if getattr(self, "_row", None) is not None:
            self._row.tight = not flag
        for seg, _txt in self._item_controls.values():
            seg.expand = True if flag else None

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
            face = self._faces[key]
            face.bgcolor = ACCENT_HALO if active else ft.Colors.TRANSPARENT
            face.border = ft.Border.only(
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
        box: ft.Control = self._box
        if compact_ui():
            # Zona táctil de 48 px alrededor; el interruptor se ve igual.
            box = ft.Container(
                content=self._box,
                width=MOBILE_TOUCH_TARGET,
                height=MOBILE_TOUCH_TARGET,
                alignment=ft.Alignment.CENTER_LEFT if label else ft.Alignment.CENTER_RIGHT,
                on_click=self._toggle,
            )
        controls: list[ft.Control] = [box]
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
            opacity=DISABLED_OPACITY if disabled else 1.0,
        )

    def _thumb_left(self) -> int:
        return (self._width - self._thumb_size - 4) if self._value else 2

    def _sync_visuals(self) -> None:
        self._box.border = ft.Border.all(1, ACCENT if self._value else BORDER_CONTROL)
        self._thumb.bgcolor = ACCENT if self._value else TEXT_MUTED
        self._thumb.left = self._thumb_left()
        self.opacity = DISABLED_OPACITY if self.disabled else 1.0

    @property
    def disabled(self) -> bool:
        return bool(getattr(self, "_disabled_val", False))

    @disabled.setter
    def disabled(self, val: bool) -> None:
        self._disabled_val = bool(val)
        self.opacity = DISABLED_OPACITY if self._disabled_val else 1.0
        if hasattr(self, "_box") and hasattr(self, "_thumb"):
            self._sync_visuals()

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
            page = control_page(self)
            event = SimpleNamespace(control=self, page=page, data=self._value)
            if inspect.iscoroutinefunction(self._on_change):
                if page is not None:
                    page.run_task(self._on_change, event)
            else:
                self._on_change(event)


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
