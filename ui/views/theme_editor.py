"""Editor de temas personalizados: cuatro colores, vista previa y guardado."""

from __future__ import annotations

import uuid

import flet as ft

from core.i18n import t
from services import settings_store
from ui.components.widgets import (
    _ghost_btn,
    app_dialog,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    show_dialog,
)
from ui.theme import custom
from ui.theme import tokens as tk
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT
from ui.theme.icons import PIcons


def core_colors(theme_id: str) -> dict[str, str]:
    """Los cuatro colores base de un tema existente, como punto de partida."""
    for theme in settings_store.get_custom_themes():
        if theme["id"] == theme_id:
            return {key: theme[key] for key in custom.CORE_KEYS}
    tid = tk.resolve_effective_theme(theme_id)
    overrides = tk.DARK_THEME_OVERRIDES.get(tid) or {}
    tokens = ("BG_DEEP", "BG_SURFACE", "ACCENT", "TEXT_PRIMARY")
    return {
        key: custom.normalize_hex(overrides.get(token, tk._BASE_THEME_TOKENS[token]))
        for key, token in zip(custom.CORE_KEYS, tokens)
    }


def _picker(color: str, on_color) -> ft.Control | None:
    try:
        import flet_color_pickers as cp
    except ImportError:  # sin la extensión queda el campo hexadecimal
        return None
    return cp.ColorPicker(
        color=color,
        enable_alpha=False,
        hex_input_bar=False,
        label_types=[],
        color_picker_width=280,
        picker_area_height_percent=0.55,
        on_color_change=lambda e: on_color(e.data),
    )


def _preview(palette: dict[str, str]) -> ft.Control:
    def c(key: str) -> str:
        return palette[key]

    def label(text: str, color: str, size: int = tk.FS_SM) -> ft.Text:
        return ft.Text(text, color=color, size=size, font_family=FONT_TEXT)

    card = ft.Container(
        bgcolor=c("BG_SURFACE"),
        border=ft.Border.all(1, c("BORDER_CONTROL")),
        border_radius=tk.RADIUS_SM,
        padding=tk.SPACE_3,
        content=ft.Column([
            label(t("config.theme.custom.preview_title"), c("TEXT_PRIMARY"), tk.FS_BODY),
            label(t("config.theme.custom.preview_note"), c("TEXT_MUTED")),
            ft.Container(
                content=label(t("config.theme.custom.preview_button"), c("ON_ACCENT")),
                bgcolor=c("ACCENT"),
                border_radius=tk.RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=tk.SPACE_3, vertical=tk.SPACE_1),
            ),
        ], spacing=tk.SPACE_2, tight=True),
    )
    return ft.Container(
        bgcolor=c("BG_DEEP"), border_radius=tk.RADIUS_SM, padding=tk.SPACE_3, content=card,
        alignment=ft.Alignment.CENTER_LEFT,
    )


def open_theme_editor(view, theme_id: str | None = None) -> ft.AlertDialog:
    """Abre el editor; con ``theme_id`` personalizado edita, si no crea desde él."""
    page = view._page_ref
    existing = next((th for th in settings_store.get_custom_themes() if th["id"] == theme_id), None)
    source = theme_id or settings_store.get_theme()
    colors = core_colors(source)
    name = app_text_field(
        label=t("config.theme.custom.name"),
        value=existing["name"] if existing else t("config.theme.custom.default_name"),
    )
    preview_host = ft.Container()
    picker_host = ft.Container()
    swatches: dict[str, ft.Container] = {}
    fields: dict[str, ft.TextField] = {}
    active = {"key": "accent"}

    def refresh(*, update: bool = True) -> None:
        for key, swatch in swatches.items():
            swatch.bgcolor = colors[key]
            selected = key == active["key"]
            swatch.border = ft.Border.all(2 if selected else 1, tk.ACCENT if selected else tk.BORDER_CONTROL)
        preview_host.content = _preview(custom.derive_palette(*(colors[k] for k in custom.CORE_KEYS)))
        if update:
            for control in (*swatches.values(), preview_host):
                safe_update(control)

    def set_color(key: str, value: object, *, from_field: bool = False) -> None:
        color = custom.normalize_hex(value)
        if color is None:
            return
        colors[key] = color
        if not from_field:
            fields[key].value = color
            safe_update(fields[key])
        refresh()

    def select(key: str) -> None:
        active["key"] = key
        picker_host.content = _picker(colors[key], lambda value: set_color(active["key"], value))
        safe_update(picker_host)
        refresh()

    rows: list[ft.Control] = []
    for key in custom.CORE_KEYS:
        swatches[key] = ft.Container(
            width=40, height=40, border_radius=tk.RADIUS_SHARP, ink=True,
            tooltip=t("config.theme.custom.pick"),
            on_click=lambda _e, k=key: select(k),
        )
        fields[key] = app_text_field(
            value=colors[key], width=108,
            on_change=lambda e, k=key: set_color(k, e.control.value, from_field=True),
        )
        rows.append(ft.Row([
            swatches[key],
            ft.Column([
                app_text(t(f"config.theme.custom.{key}"), size=tk.FS_SM, color=tk.TEXT_PRIMARY, font_family=FONT_HEADLINE),
                app_text(t(f"config.theme.custom.{key}_desc"), size=tk.FS_META, color=tk.TEXT_MUTED, font_family=FONT_TEXT),
            ], spacing=0, tight=True, expand=True),
            fields[key],
        ], spacing=tk.SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER))

    dlg: ft.AlertDialog | None = None

    def finish(theme: str) -> None:
        close_dialog(page, dlg)
        view._selected_theme_id = theme
        view._on_apply_theme()

    def save(_e=None) -> None:
        theme = {
            "id": existing["id"] if existing else f"{custom.CUSTOM_PREFIX}{uuid.uuid4().hex[:8]}",
            "name": str(name.value or "").strip() or t("config.theme.custom.default_name"),
            **colors,
        }
        settings_store.save_custom_theme(theme)
        tk.register_custom_themes(settings_store.get_custom_themes())
        finish(theme["id"])

    def delete(_e=None) -> None:
        was_active = settings_store.get_theme() == existing["id"]
        settings_store.delete_custom_theme(existing["id"])
        tk.register_custom_themes(settings_store.get_custom_themes())
        notify(page, t("config.theme.custom.deleted", name=existing["name"]))
        finish("sala" if was_active else settings_store.get_theme())

    refresh(update=False)
    picker_host.content = _picker(colors[active["key"]], lambda value: set_color(active["key"], value))
    body: list[ft.Control] = [
        name, *rows, picker_host, preview_host,
        app_text(t("config.theme.custom.contrast_note"), size=tk.FS_META, color=tk.TEXT_MUTED, font_family=FONT_TEXT),
    ]
    if existing:
        body.append(_ghost_btn(t("config.theme.custom.delete"), PIcons.TRASH, delete, height=36))
    dlg = app_dialog(
        t("config.theme.custom.title"),
        ft.Column(body, spacing=tk.SPACE_2, tight=True, scroll=ft.ScrollMode.AUTO),
        [
            dialog_action(t("dialogs.common.close"), lambda _e: close_dialog(page, dlg), kind="muted"),
            dialog_action(t("config.theme.custom.save"), save),
        ],
        width=640,
        icon=PIcons.SLIDERS_HORIZONTAL,
        page=page,
    )
    show_dialog(page, dlg)
    return dlg
