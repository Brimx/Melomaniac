"""ui/dialogs/create_playlist_dialog.py — Diálogo para crear playlist en plataforma o Local."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable, Optional

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t
from engine.local_manifests import save_local_manifest
from services import settings_store
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import (
    _ghost_btn,
    app_dialog,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    organize_dropdown,
    safe_update,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    ACTION_BTN_H,
    BORDER_MUTED,
    ERROR_COL,
    FS_META,
    RADIUS_SM,
    SKELETON_DARK,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def show_create_playlist_dialog(
    page: ft.Page,
    *,
    service: Any,
    library_state: Any,
    default_platform: str = "",
    picker: ft.FilePicker | None = None,
    on_created: Optional[Callable[[str, str], None]] = None,
) -> ft.AlertDialog:
    """Abre un diálogo para crear una playlist con nombre, descripción y portada local."""
    ordered_plats = [*sorted(PLATFORM_ORDER, key=str.casefold), LOCAL_LIBRARY_LABEL]
    init_plat = default_platform if default_platform in ordered_plats else ordered_plats[0]

    plat_opts = [
        (p, t("library.source.local") if p == LOCAL_LIBRARY_LABEL else p)
        for p in ordered_plats
    ]
    plat_dd = organize_dropdown(
        plat_opts,
        init_plat,
        t("library.create_dialog.platform_label"),
        width=360,
    )
    privacy_dd = organize_dropdown(
        [
            ("PRIVATE", t("library.create_dialog.privacy_private")),
            ("UNLISTED", t("library.create_dialog.privacy_unlisted")),
            ("PUBLIC", t("library.create_dialog.privacy_public")),
        ],
        "PRIVATE",
        t("library.create_dialog.privacy_label"),
        width=360,
    )
    privacy_dd.visible = init_plat == "YouTube Music"

    name_field = app_text_field(
        label=t("library.create_dialog.name_label"),
        hint_text=t("library.create_dialog.name_hint"),
        autofocus=True,
    )
    desc_field = app_text_field(
        label=t("library.create_dialog.desc_label"),
        hint_text=t("library.create_dialog.desc_hint"),
        multiline=True,
        min_lines=2,
        max_lines=3,
    )

    chosen_cover: list[str] = [""]
    cover_box = ft.Container(
        width=68,
        height=68,
        border_radius=RADIUS_SM,
        bgcolor=SKELETON_DARK,
        border=ft.Border.all(1, BORDER_MUTED),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        alignment=ft.Alignment.CENTER,
        content=_thumb_content_for("", box=68, icon_size=24),
    )
    clear_cover_btn = _ghost_btn(
        t("library.create_dialog.clear_cover"),
        PIcons.X,
        lambda _e: _set_cover(""),
        height=ACTION_BTN_H,
    )
    clear_cover_btn.visible = False

    def _set_cover(path: str) -> None:
        chosen_cover[0] = str(path or "").strip()
        cover_box.content = _thumb_content_for(chosen_cover[0], box=68, icon_size=24)
        clear_cover_btn.visible = bool(chosen_cover[0])
        safe_update(cover_box)
        safe_update(clear_cover_btn)

    async def _pick_cover() -> None:
        fp = picker
        owned_fp = False
        services = getattr(page, "services", None)
        if fp is None and isinstance(services, list):
            fp = next((s for s in services if isinstance(s, ft.FilePicker)), None)
        if fp is None:
            fp = ft.FilePicker()
            if isinstance(services, list):
                services.append(fp)
                owned_fp = True
        try:
            files = await fp.pick_files(
                dialog_title=t("library.create_dialog.pick_cover"),
                allow_multiple=False,
                file_type=ft.FilePickerFileType.IMAGE,
            )
        except Exception:
            files = None
        finally:
            if owned_fp and isinstance(services, list) and fp in services:
                try:
                    services.remove(fp)
                except ValueError:
                    pass
        if files and getattr(files[0], "path", ""):
            _set_cover(str(files[0].path))

    pick_cover_btn = _ghost_btn(
        t("library.create_dialog.pick_cover"),
        PIcons.IMAGE,
        lambda _e: page.run_task(_pick_cover) if hasattr(page, "run_task") else spawn_task(_pick_cover()),
        height=ACTION_BTN_H,
    )
    cover_note = app_text(
        t("library.create_dialog.cover_note"),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
    )
    cover_row = ft.Row(
        controls=[
            cover_box,
            ft.Column(
                controls=[
                    ft.Row(controls=[pick_cover_btn, clear_cover_btn], spacing=SPACE_2, wrap=True),
                    cover_note,
                ],
                spacing=SPACE_2,
                expand=True,
                tight=True,
            ),
        ],
        spacing=SPACE_3,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    def _on_plat_select(e) -> None:
        val = str(getattr(e.control, "value", "") or init_plat)
        privacy_dd.visible = val == "YouTube Music"
        safe_update(privacy_dd)

    plat_dd.on_select = _on_plat_select

    status_txt = app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT)
    dlg_ref: dict[str, ft.AlertDialog | None] = {"dlg": None}
    busy = [False]

    def _close(_e=None) -> None:
        if not busy[0]:
            close_dialog(page, dlg_ref["dlg"])

    def _on_submit(_e=None) -> None:
        if busy[0]:
            return
        title = str(name_field.value or "").strip()
        desc = str(desc_field.value or "").strip()
        plat = str(plat_dd.value or init_plat)
        priv = str(privacy_dd.value or "PRIVATE")
        if not title:
            status_txt.value = t("library.create_dialog.error_empty_name")
            status_txt.color = ERROR_COL
            safe_update(status_txt)
            return
        busy[0] = True
        cover = chosen_cover[0]
        body.disabled = create_btn.disabled = cancel_btn.disabled = True
        status_txt.value = t("library.create_dialog.creating")
        status_txt.color = TEXT_MUTED
        safe_update(dlg_ref["dlg"])

        async def _run() -> None:
            try:
                if plat == LOCAL_LIBRARY_LABEL:
                    created_id = f"local_{int(time.time() * 1000)}"
                    saved_cover = ""
                    if cover:
                        saved_cover = await asyncio.to_thread(
                            settings_store.save_playlist_cover_from_file, plat, created_id, cover
                        )
                    await asyncio.to_thread(
                        save_local_manifest, platform=plat, playlist_id=created_id,
                        name=title, img_url=saved_cover, tracks=[],
                    )
                else:
                    if service is None or not hasattr(service, "create_playlist"):
                        raise RuntimeError(t("library.create_dialog.error_no_service"))
                    ok, pl_id, _added, _rej = await service.create_playlist(
                        plat, title, [], desc,
                        privacy_status=priv if plat == "YouTube Music" else None,
                    )
                    if not ok or not str(pl_id or "").strip():
                        raise RuntimeError(str(pl_id or t("library.create_dialog.error_generic")))
                    created_id = str(pl_id).strip()
            except Exception as exc:
                busy[0] = False
                body.disabled = create_btn.disabled = cancel_btn.disabled = False
                status_txt.value = t("library.create_dialog.error_failed", error=exc)
                status_txt.color = ERROR_COL
                safe_update(dlg_ref["dlg"])
                return

            # Tras recibir el ID no se debe volver a enviar el POST, aunque falle la portada.
            cover_failed = False
            if plat != LOCAL_LIBRARY_LABEL and cover:
                try:
                    cover_failed = not await asyncio.to_thread(
                        settings_store.save_playlist_cover_from_file, plat, created_id, cover
                    )
                except Exception:
                    cover_failed = True
            close_dialog(page, dlg_ref["dlg"])
            if cover_failed:
                notify(page, t("library.create_dialog.cover_failed", name=title), kind="warn")
            else:
                notify(page, t("library.create_dialog.created", name=title))
            if plat == LOCAL_LIBRARY_LABEL and hasattr(library_state, "notify"):
                library_state.notify()
            elif hasattr(library_state, "refresh_source"):
                spawn_task(library_state.refresh_source(plat))
            if callable(on_created):
                on_created(plat, created_id)

        if hasattr(page, "run_task"):
            page.run_task(_run)
        else:
            spawn_task(_run())

    create_btn = dialog_action(
        t("library.create_dialog.create_btn"),
        _on_submit,
        kind="primary",
        icon=PIcons.LIST_PLUS,
    )
    cancel_btn = dialog_action(t("dialogs.common.cancel"), _close, kind="muted")

    body = ft.Column(
        controls=[
            cover_row,
            plat_dd,
            privacy_dd,
            name_field,
            desc_field,
            status_txt,
        ],
        spacing=SPACE_3,
        tight=True,
    )
    dlg = app_dialog(
        t("library.create_dialog.title"),
        body,
        [cancel_btn, create_btn],
        width=440,
        icon=PIcons.LIST_PLUS,
        page=page,
    )
    dlg._on_request_close = _close
    dlg_ref["dlg"] = dlg
    show_dialog(page, dlg)
    return dlg
