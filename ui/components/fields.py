"""ui/components/fields.py — Campos de texto y desplegables."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Callable, Sequence

import flet as ft

from core.i18n import t
from ui.components.base import safe_update
from ui.components.scaling import FONT, FONT_MEDIUM, input_border
from ui.components.surfaces import kicker, paper_border, paper_shadow
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_META,
    PAPER_LIFT_SM,
    RADIUS_SHARP,
    SPACE_2,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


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
    border_radius: float | None = None,
    **kwargs,
) -> ft.TextField:
    """TextField canónico OLED. Base: playlist_meta (radius dinámico, dense).

    Unifica playlist_meta._field_style + wizard._field_style/_make_field
    + main_ui paste/id/name fields y se alinea con InputDecorationTheme.
    """
    from ui.theme import tokens as _tok

    eff_radius = _tok.RADIUS_SHARP if border_radius is None else border_radius
    # Traduce props deprecadas si algún caller aún las pasa
    _bc = kwargs.pop("border_color", BORDER_CONTROL)
    _fbc = kwargs.pop("focused_border_color", ACCENT)
    _br = kwargs.pop("border", None)
    _bg = kwargs.pop("bgcolor", BG_INSET)
    border = _br if _br is not None else input_border(_bc, _fbc, eff_radius)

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
                    expand=True if expand else None,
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
