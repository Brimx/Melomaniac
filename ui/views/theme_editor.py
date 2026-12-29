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
from ui.components.color_field import ColorField
from ui.components.dialogs import fit_scroll
from ui.mobile import is_compact
from ui.theme import custom
from ui.theme import tokens as tk
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons

_PICKER_W = 288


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


def _samples(key: str) -> list[str]:
    """El mismo papel en los temas incluidos, como sugerencias."""
    return [core_colors(theme_id)[key] for theme_id in tk.IMPLEMENTED_THEMES]


def _preview(palette: dict[str, str], *, compact: bool = False) -> ft.Control:
    """Mini ventana: rail, tarjeta, fila seleccionada y barra del reproductor."""
    def c(key: str) -> str:
        return palette[key]

    def label(text: str, color: str, size: int = tk.FS_SM) -> ft.Text:
        return ft.Text(text, color=color, size=size, font_family=FONT_TEXT, no_wrap=True)

    def bar(color: str, **kw) -> ft.Container:
        return ft.Container(bgcolor=color, border_radius=tk.RADIUS_SHARP, **kw)

    pad = tk.SPACE_2 if compact else tk.SPACE_3
    rail = ft.Container(
        bgcolor=c("SIDEBAR_BG"), width=40, padding=tk.SPACE_2,
        content=ft.Column([
            bar(c("ACCENT") if i == 0 else c("BORDER_LIGHT"), width=24, height=10) for i in range(4)
        ], spacing=tk.SPACE_2, tight=True),
    )
    card = ft.Container(
        expand=True,
        bgcolor=c("BG_SURFACE"),
        border=ft.Border.all(1, c("BORDER_CONTROL")),
        border_radius=tk.RADIUS_SM,
        padding=pad,
        content=ft.Row([
            ft.Column([
                label(t("config.theme.custom.preview_title"), c("TEXT_PRIMARY"), tk.FS_BODY),
                label(t("config.theme.custom.preview_note"), c("TEXT_MUTED")),
            ], spacing=tk.SPACE_1, tight=True, expand=True),
            ft.Container(
                content=label(t("config.theme.custom.preview_button"), c("ON_ACCENT")),
                bgcolor=c("ACCENT"),
                border_radius=tk.RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=tk.SPACE_3, vertical=tk.SPACE_1),
            ),
        ], vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )
    player = ft.Container(
        bgcolor=c("BG_PANEL"),
        border=ft.Border.only(top=ft.BorderSide(1, c("BORDER_MUTED"))),
        padding=ft.Padding.symmetric(horizontal=tk.SPACE_3, vertical=tk.SPACE_1 if compact else tk.SPACE_2),
        content=ft.Row([
            bar(c("ACCENT_HALO"), width=22, height=22),
            bar(c("ACCENT"), height=4, expand=2),
            bar(c("BORDER_LIGHT"), height=4, expand=3),
        ], spacing=tk.SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
    )
    return ft.Container(
        bgcolor=c("BG_DEEP"),
        border=ft.Border.all(1, tk.BORDER_MUTED),
        border_radius=tk.RADIUS_SM,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=ft.Column([
            ft.Row([rail, ft.Container(card, expand=True, padding=pad)], spacing=0,
                   vertical_alignment=ft.CrossAxisAlignment.CENTER),
            player,
        ], spacing=0, tight=True),
    )


def open_theme_editor(view, theme_id: str | None = None, *, create: bool = False) -> ft.AlertDialog:
    """Edita el tema personalizado ``theme_id``; con ``create`` parte de él y guarda uno nuevo."""
    page = view._page_ref
    existing = None if create else next(
        (th for th in settings_store.get_custom_themes() if th["id"] == theme_id), None)
    source = theme_id or settings_store.get_theme()
    colors = core_colors(source)
    name = app_text_field(
        label=t("config.theme.custom.name"),
        value=existing["name"] if existing else t("config.theme.custom.default_name"),
    )
    compact = is_compact(page)
    if compact:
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
        eff_screen = raw_w if raw_w > 0 else 390.0
        dialog_w = max(240.0, eff_screen - max(float(tk.MOBILE_DIALOG_MARGIN), 28.0) - 32.0)
        picker_w = int(max(200.0, dialog_w - 2 * tk.SPACE_3 - 2))
    else:
        picker_w = _PICKER_W
    preview_host = ft.Container()
    active = {"key": "accent"}
    rows: dict[str, ft.Container] = {}
    swatches: dict[str, ft.Container] = {}
    codes: dict[str, ft.Text] = {}
    descs: dict[str, ft.Text] = {}
    notes: dict[str, ft.Text] = {}

    def refresh(*, update: bool = True) -> None:
        palette = custom.derive_palette(*(colors[k] for k in custom.CORE_KEYS))
        adjusted = {
            key: palette[token][-6:] != colors[key][-6:]
            for key, token in (("accent", "ACCENT"), ("text", "TEXT_PRIMARY"))
        }
        for key, row in rows.items():
            selected = key == active["key"]
            swatches[key].bgcolor = codes[key].value = colors[key]
            row.bgcolor = tk.ACCENT_HALO if selected else None
            row.border = ft.Border.all(1, tk.ACCENT if selected else tk.BORDER_MUTED)
            # Sobre el halo de selección el gris no llega a 4,5:1.
            codes[key].color = tk.TEXT_PRIMARY if selected else tk.TEXT_MUTED
            if key in descs:
                descs[key].color = tk.TEXT_PRIMARY if selected else tk.TEXT_MUTED
            if key in notes:
                notes[key].color = tk.TEXT_PRIMARY if selected else tk.WARNING
                notes[key].visible = adjusted.get(key, False)
        cur_key = active["key"]
        role.value = t(f"config.theme.custom.{cur_key}")
        if compact:
            active_desc.value = t(f"config.theme.custom.{cur_key}_desc")
            active_note.visible = adjusted.get(cur_key, False)
        preview_host.content = _preview(palette, compact=compact)
        if update:
            targets = (
                (*rows.values(), role, active_desc, active_note, preview_host)
                if compact
                else (*rows.values(), role, preview_host)
            )
            for control in targets:
                safe_update(control)

    def set_color(value: object, *, from_field: bool = False) -> None:
        color = custom.normalize_hex(value)
        if color is None:
            return
        colors[active["key"]] = color
        if from_field:
            picker.set_color(color)
        else:
            code_field.value = color
            safe_update(code_field)
        refresh()

    def select(key: str) -> None:
        active["key"] = key
        picker.set_samples(_samples(key))
        picker.set_color(colors[key])
        code_field.value = colors[key]
        safe_update(code_field)
        refresh()

    picker = ColorField(colors["accent"], set_color, width=picker_w)
    picker.set_samples(_samples("accent"))
    role = app_text("", size=tk.FS_BODY, color=tk.TEXT_PRIMARY, font_family=FONT_HEADLINE)
    active_desc = app_text("", size=tk.FS_META, color=tk.TEXT_MUTED, font_family=FONT_TEXT)
    active_note = app_text(
        t("config.theme.custom.adjusted"), size=tk.FS_META, color=tk.WARNING,
        font_family=FONT_TEXT, visible=False,
    )
    code_field = app_text_field(
        value=colors["accent"], width=112,
        on_change=lambda e: set_color(e.control.value, from_field=True),
    )
    swatch_size = 24 if compact else 32
    for key in custom.CORE_KEYS:
        swatches[key] = ft.Container(
            width=swatch_size, height=swatch_size, border_radius=tk.RADIUS_SHARP,
            border=ft.Border.all(1, tk.BORDER_CONTROL),
        )
        codes[key] = app_text("", size=tk.FS_META, color=tk.TEXT_MUTED, font_family=mono_family("regular"))
        if compact:
            cell_body: ft.Control = ft.Column([
                app_text(
                    t(f"config.theme.custom.{key}"), size=tk.FS_SM, color=tk.TEXT_PRIMARY,
                    font_family=FONT_HEADLINE, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                ),
                codes[key],
            ], spacing=0, tight=True, expand=True)
        else:
            descs[key] = app_text(
                t(f"config.theme.custom.{key}_desc"), size=tk.FS_META, color=tk.TEXT_MUTED, font_family=FONT_TEXT,
            )
            notes[key] = app_text(
                t("config.theme.custom.adjusted"), size=tk.FS_META, color=tk.WARNING,
                font_family=FONT_TEXT, visible=False,
            )
            cell_body = ft.Column([
                ft.Row([
                    app_text(t(f"config.theme.custom.{key}"), size=tk.FS_SM, color=tk.TEXT_PRIMARY,
                             font_family=FONT_HEADLINE, expand=True),
                    codes[key],
                ]),
                descs[key],
                notes[key],
            ], spacing=0, tight=True, expand=True)
        rows[key] = ft.Container(
            ink=True,
            expand=True if compact else None,
            tooltip=t("config.theme.custom.pick"),
            border_radius=tk.RADIUS_SHARP,
            padding=tk.SPACE_2,
            on_click=lambda _e, k=key: select(k),
            content=ft.Row([
                swatches[key],
                cell_body,
            ], spacing=tk.SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        )
    if compact:
        keys = custom.CORE_KEYS
        roles_col = ft.Column([
            ft.Row([rows[keys[0]], rows[keys[1]]], spacing=tk.SPACE_2),
            ft.Row([rows[keys[2]], rows[keys[3]]], spacing=tk.SPACE_2),
        ], spacing=tk.SPACE_2, tight=True)
    else:
        roles_col = ft.Column(list(rows.values()), spacing=tk.SPACE_2, tight=True)
    picker_header: list[ft.Control] = [
        ft.Row([role, code_field], alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
               vertical_alignment=ft.CrossAxisAlignment.CENTER),
    ]
    if compact:
        picker_header.append(ft.Column([active_desc, active_note], spacing=tk.SPACE_1, tight=True))
    picker_panel = ft.Container(
        bgcolor=tk.BG_INSET,
        border=ft.Border.all(1, tk.BORDER_MUTED),
        border_radius=tk.RADIUS_SM,
        padding=tk.SPACE_3,
        width=None if compact else _PICKER_W + 2 * tk.SPACE_3 + 2,
        content=ft.Column([
            *picker_header,
            picker,
        ], spacing=tk.SPACE_2 if compact else tk.SPACE_3, tight=True),
    )
    editor: ft.Control
    if compact:
        editor = ft.Column([roles_col, picker_panel], spacing=tk.SPACE_3, tight=True)
    else:
        roles_col.expand = True
        editor = ft.Row([roles_col, picker_panel], spacing=tk.SPACE_3,
                        vertical_alignment=ft.CrossAxisAlignment.START)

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
    body: list[ft.Control] = [name, editor]
    if existing:
        body.append(_ghost_btn(t("config.theme.custom.delete"), PIcons.TRASH, delete, height=36))
    # La vista previa queda fija: el selector de color se desplaza por debajo.
    scroll = fit_scroll(ft.Column(body, spacing=tk.SPACE_3, tight=True))
    dlg = app_dialog(
        t("config.theme.custom.title"),
        ft.Column([preview_host, scroll], spacing=tk.SPACE_3, tight=True),
        [
            dialog_action(t("dialogs.common.close"), lambda _e: close_dialog(page, dlg), kind="muted"),
            dialog_action(t("config.theme.custom.save"), save),
        ],
        width=680,
        icon=PIcons.SLIDERS_HORIZONTAL,
        page=page,
    )
    # Tras ``app_dialog``: en compacto su saneado habría quitado el ``expand``.
    scroll.expand = scroll.expand_loose = True
    dlg._own_scroll = dlg._bounded_content = True
    dlg.scrollable = False
    show_dialog(page, dlg)
    return dlg
