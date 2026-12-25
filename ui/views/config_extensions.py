"""ui/views/config_extensions.py — Tarjeta y diálogo de extensiones declarativas de audio."""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft

from core.config import REPO_URL
from core.i18n import t
from services.audio_extensions import (
    extensions_dir,
    get_extension_resolver,
    install_extension_from_file,
    install_extension_from_url,
    list_installed_extensions,
    set_extension_enabled,
    uninstall_extension,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_switch,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    open_external,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    ERROR_COL,
    FS_BODY,
    FS_META,
    FS_ROW,
    FS_SEC,
    FS_SM,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

EXTENSIONS_DOCS_URL: str = f"{REPO_URL}/blob/main/docs/extensions.md"


def has_loaded_lossless_extension(view: Any) -> bool:
    """True si en la caché de vista hay al menos una extensión lossless activa."""
    exts = getattr(view, "_installed_extensions", None) or []
    return any(
        getattr(ext, "enabled", False) and ext.supports_quality("lossless")
        for ext in exts
    )


def _format_probe_summary(probe: list[dict[str, Any]]) -> tuple[str, str]:
    if not probe:
        return "", TEXT_MUTED
    ok_items = [p for p in probe if p.get("ok")]
    html_items = [p for p in probe if p.get("html_challenge")]
    if ok_items:
        best_ms = min(int(p.get("latency_ms") or 0) for p in ok_items)
        return (
            t(
                "config.playback.extensions.probe_ok",
                ok=len(ok_items),
                total=len(probe),
                ms=best_ms,
            ),
            SUCCESS,
        )
    if html_items:
        return t("config.playback.extensions.probe_html", total=len(probe)), WARNING
    return t("config.playback.extensions.probe_fail", total=len(probe)), ERROR_COL


def _build_extension_row(view: Any, ext: Any) -> ft.Container:
    caps_txt = " · ".join(
        t(f"config.playback.extensions.cap_{c}") for c in getattr(ext, "capabilities", ())
    )
    quals_txt = " / ".join(str(q).upper() for q in getattr(ext, "qualities", ()))
    ep_count = len(getattr(ext, "endpoints", ()))
    has_pool = bool(getattr(ext, "endpoints_url", ""))
    ep_label = (
        t("config.playback.extensions.endpoints_with_pool", count=ep_count)
        if has_pool
        else t("config.playback.extensions.endpoints_count", count=ep_count)
    )
    meta_parts = [p for p in (f"v{ext.version}", quals_txt, caps_txt, ep_label) if p]
    probe_map = getattr(view, "_extension_probes", {}) or {}
    probe_text, probe_color = _format_probe_summary(probe_map.get(ext.id) or [])

    info_controls: list[ft.Control] = [
        app_text(ext.name, size=FS_ROW, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
        app_text(" · ".join(meta_parts), size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")),
    ]
    if ext.description:
        info_controls.append(app_text(ext.description, size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT))
    if probe_text:
        info_controls.append(app_text(probe_text, size=FS_META, color=probe_color, font_family=FONT_TEXT))

    async def _on_toggle(e) -> None:
        new_val = bool(e.control.value)
        await asyncio.to_thread(set_extension_enabled, ext.id, new_val)
        await reload_extensions_ui(view)
        notify(
            view._page_ref,
            t(
                "config.playback.extensions.toggled_on"
                if new_val
                else "config.playback.extensions.toggled_off",
                name=ext.name,
            ),
        )

    async def _on_probe(_e=None) -> None:
        notify(view._page_ref, t("config.playback.extensions.probing", name=ext.name))
        res = await asyncio.to_thread(get_extension_resolver().probe_extension, ext)
        view._extension_probes[ext.id] = res
        render_extensions_list(view)
        summary, _ = _format_probe_summary(res)
        if summary:
            notify(view._page_ref, f"{ext.name}: {summary}")

    async def _on_delete(_e=None) -> None:
        confirmed = await view._ask_confirm(
            t("config.playback.extensions.delete_title"),
            t("config.playback.extensions.delete_message", name=ext.name),
            confirm_label=t("config.playback.extensions.delete_confirm"),
        )
        if not confirmed:
            return
        await asyncio.to_thread(uninstall_extension, ext.id)
        view._extension_probes.pop(ext.id, None)
        await reload_extensions_ui(view)
        notify(view._page_ref, t("config.playback.extensions.deleted", name=ext.name))

    actions = ft.Row(
        controls=[
            app_switch(value=bool(ext.enabled), on_change=_on_toggle),
            _ghost_btn(
                t("config.playback.extensions.btn_probe"),
                PIcons.ARROWS_CLOCKWISE,
                _on_probe,
                height=30,
            ),
            _ghost_btn(
                t("config.playback.extensions.btn_remove"),
                PIcons.TRASH,
                _on_delete,
                height=30,
            ),
        ],
        spacing=SPACE_2,
        tight=True,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    return ft.Container(
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SM,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=ft.Row(
            controls=[
                ft.Column(controls=info_controls, spacing=SPACE_1, expand=True),
                actions,
            ],
            spacing=SPACE_3,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


def _build_where_to_get_callout(view: Any) -> ft.Container:
    """Bloque visible que explica dónde conseguir o crear una extensión compatible."""
    return ft.Container(
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_CONTROL),
        border_radius=RADIUS_SM,
        padding=ft.Padding.all(SPACE_3),
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_icon(PIcons.INFO, size=16, color=ACCENT),
                        app_text(
                            t("config.playback.extensions.where_title"),
                            size=FS_ROW,
                            color=TEXT_PRIMARY,
                            font_family=FONT_HEADLINE,
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                app_text(
                    t("config.playback.extensions.where_body"),
                    size=FS_SM,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                ),
                ft.Row(
                    controls=[
                        _ghost_btn(
                            t("config.playback.extensions.btn_docs"),
                            PIcons.GLOBE,
                            lambda _e: open_external(view._page_ref, EXTENSIONS_DOCS_URL),
                            height=30,
                        ),
                        app_text(
                            str(extensions_dir()),
                            size=FS_META,
                            color=TEXT_MUTED,
                            font_family=mono_family("light"),
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )


def render_extensions_list(view: Any) -> None:
    col = getattr(view, "_extensions_list_col", None)
    if col is None:
        return
    exts = getattr(view, "_installed_extensions", None) or []
    if not exts:
        col.controls = [_build_where_to_get_callout(view)]
    else:
        col.controls = [_build_extension_row(view, ext) for ext in exts]
    safe_update(col)


async def reload_extensions_ui(view: Any) -> None:
    prev_lossless = has_loaded_lossless_extension(view)
    exts = await asyncio.to_thread(list_installed_extensions)
    view._installed_extensions = exts
    now_lossless = has_loaded_lossless_extension(view)
    if prev_lossless != now_lossless:
        view._rebuild_active_section()
        safe_update(view)
    else:
        render_extensions_list(view)
    if callable(getattr(view, "_changed", None)):
        view._changed()


def open_add_extension_dialog(view: Any, _e=None) -> None:
    """Diálogo para instalar una extensión declarativa desde URL o archivo local."""
    url_field = app_text_field(
        hint_text=t("config.playback.extensions.url_hint"),
        expand=True,
    )
    sha_field = app_text_field(
        hint_text=t("config.playback.extensions.sha_hint"),
        expand=True,
    )
    status_txt = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
    busy_flag = [False]
    dlg_ref: list[ft.AlertDialog | None] = [None]

    def _set_status(msg: str, color: str = TEXT_MUTED) -> None:
        status_txt.value = msg
        status_txt.color = color
        safe_update(status_txt)

    async def _finish_install(res) -> None:
        if not res.ok or res.manifest is None:
            _set_status(res.error or t("config.playback.extensions.install_failed"), ERROR_COL)
            return
        if dlg_ref[0] is not None:
            close_dialog(view._page_ref, dlg_ref[0])
        await reload_extensions_ui(view)
        notify(
            view._page_ref,
            t("config.playback.extensions.installed", name=res.manifest.name),
            kind="info",
        )

    async def _on_install_url(_ev=None) -> None:
        if busy_flag[0]:
            return
        raw_url = str(url_field.value or "").strip()
        if not raw_url:
            _set_status(t("config.playback.extensions.url_required"), WARNING)
            return
        busy_flag[0] = True
        _set_status(t("config.playback.extensions.installing"), TEXT_MUTED)
        try:
            res = await install_extension_from_url(
                raw_url,
                expected_sha256=str(sha_field.value or "").strip(),
            )
            await _finish_install(res)
        finally:
            busy_flag[0] = False

    async def _on_pick_file(_ev=None) -> None:
        if busy_flag[0]:
            return
        try:
            files = await view._picker.pick_files(
                dialog_title=t("config.playback.extensions.pick_title"),
                allowed_extensions=["json", "zip"],
            )
        except Exception:
            files = None
        if not files:
            return
        picked_path = getattr(files[0], "path", None)
        if not picked_path:
            return
        busy_flag[0] = True
        _set_status(t("config.playback.extensions.installing"), TEXT_MUTED)
        try:
            res = await asyncio.to_thread(
                install_extension_from_file,
                picked_path,
                expected_sha256=str(sha_field.value or "").strip(),
            )
            await _finish_install(res)
        finally:
            busy_flag[0] = False

    body = ft.Column(
        controls=[
            app_text(
                t("config.playback.extensions.dialog_intro"),
                size=FS_BODY,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            app_text(
                t("config.playback.extensions.url_label"),
                size=FS_SM,
                color=TEXT_PRIMARY,
                font_family=FONT_HEADLINE,
            ),
            url_field,
            app_text(
                t("config.playback.extensions.sha_label"),
                size=FS_SM,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            sha_field,
            ft.Row(
                controls=[
                    _ghost_btn(
                        t("config.playback.extensions.btn_pick_file"),
                        PIcons.FOLDER_OPEN,
                        _on_pick_file,
                        height=34,
                    ),
                    _ghost_btn(
                        t("config.playback.extensions.btn_docs"),
                        PIcons.GLOBE,
                        lambda _e: open_external(view._page_ref, EXTENSIONS_DOCS_URL),
                        height=34,
                    ),
                ],
                spacing=SPACE_2,
                wrap=True,
            ),
            status_txt,
        ],
        spacing=SPACE_2,
        tight=True,
    )
    dlg = app_dialog(
        t("config.playback.extensions.dialog_title"),
        body,
        [
            dialog_action(
                t("config.dialog.close"),
                lambda _e: close_dialog(view._page_ref, dlg),
                kind="muted",
            ),
            dialog_action(
                t("config.playback.extensions.btn_install_url"),
                _on_install_url,
                kind="primary",
            ),
        ],
        width=520,
        icon=PIcons.LINK,
        scrollable=True,
        page=view._page_ref,
    )
    dlg_ref[0] = dlg
    show_dialog(view._page_ref, dlg)


def build_extensions_card(view: Any) -> ft.Container:
    """Construye la tarjeta de Extensiones de audio para Config → Reproducción."""
    view._extensions_list_col = ft.Column(spacing=SPACE_2, tight=True)
    render_extensions_list(view)

    header = ft.Row(
        controls=[
            ft.Column(
                controls=[
                    app_text(
                        t("config.playback.extensions.card_title"),
                        size=FS_SEC,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE,
                    ),
                    app_text(
                        t("config.playback.extensions.card_desc"),
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=FONT_TEXT,
                    ),
                ],
                spacing=SPACE_1,
                expand=True,
            ),
            ft.Row(
                controls=[
                    _ghost_btn(
                        t("config.playback.extensions.btn_where"),
                        PIcons.GLOBE,
                        lambda _e: open_external(view._page_ref, EXTENSIONS_DOCS_URL),
                        height=32,
                    ),
                    _primary_btn(
                        t("config.playback.extensions.btn_add"),
                        PIcons.PLUS,
                        lambda _e: open_add_extension_dialog(view),
                        height=32,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            ),
        ],
        spacing=SPACE_3,
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    return ft.Container(
        bgcolor=BG_PANEL,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.all(SPACE_4),
        content=ft.Column(
            controls=[header, view._extensions_list_col],
            spacing=SPACE_3,
            tight=True,
        ),
    )


__all__ = [
    "EXTENSIONS_DOCS_URL",
    "build_extensions_card",
    "has_loaded_lossless_extension",
    "open_add_extension_dialog",
    "reload_extensions_ui",
    "render_extensions_list",
]
