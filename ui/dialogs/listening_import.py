"""Vista previa y consentimiento para importar archivos de escucha."""

from __future__ import annotations

import asyncio
from pathlib import Path

import flet as ft

from core.i18n import t
from services.listening_import import PERSONAL_EXPORTS, preview_personal_export
from ui.components.widgets import (
    _ghost_btn, app_dialog, app_text, close_dialog, dialog_action, organize_dropdown, safe_update, show_dialog,
)
from ui.theme import tokens as tk
from ui.theme.icons import PIcons


def source_label(source: str) -> str:
    return t(f"insights.source.{source}")


def open_listening_import(page, picker, save, on_imported):
    active, busy, preview = True, False, None
    source = organize_dropdown(
        [(key, source_label(key)) for key in PERSONAL_EXPORTS], next(iter(PERSONAL_EXPORTS)),
        t("insights.source.label"), width=None,
    )
    format_help = app_text(t(f"insights.import.format.{source.value}"), color=tk.TEXT_MUTED)
    status = app_text("", visible=False)
    dates = app_text("", color=tk.TEXT_MUTED, visible=False)

    def update(message="", *, error=False):
        source.disabled = choose.disabled = cancel.disabled = busy
        confirm.disabled = busy or preview is None or not preview.events
        status.value, status.visible = message, bool(message)
        status.color = tk.ERROR_COL if error else tk.TEXT_PRIMARY
        dates.visible = bool(preview and preview.first and preview.last)
        if dates.visible:
            dates.value = t("insights.import.dates", first=preview.first.astimezone().date().isoformat(),
                            last=preview.last.astimezone().date().isoformat())
        safe_update(dialog)

    async def change_source(_event):
        nonlocal preview
        preview = None
        format_help.value = t(f"insights.import.format.{source.value}")
        update()

    async def choose_file(_event):
        nonlocal busy, preview
        if busy:
            return
        source_id = source.value
        preview, busy = None, True
        update(t("insights.import.reading"))
        message, error = "", False
        try:
            files = await picker.pick_files(dialog_title=t("insights.import.choose"),
                                            file_type=ft.FilePickerFileType.CUSTOM,
                                            allowed_extensions=list(PERSONAL_EXPORTS[source_id]))
            if active and files:
                preview = await asyncio.to_thread(preview_personal_export, Path(files[0].path), source_id)
                message = t("insights.import.preview", valid=len(preview.events), skipped=preview.rejected)
        except Exception:
            message, error = t("insights.import.read_error"), True
        finally:
            busy = False
            if active:
                update(message, error=error)
            else:
                preview = None

    def dismiss(_event):
        nonlocal active, preview
        active, preview = False, None

    async def cancel_import(event):
        dismiss(event)
        close_dialog(page, dialog)

    async def confirm_import(_event):
        nonlocal busy
        if busy or preview is None or not preview.events:
            return
        busy = True
        update(t("insights.import.saving"))
        source_id = preview.source_id
        try:
            result = await asyncio.to_thread(save, preview)
        except Exception:
            busy = False
            if active:
                update(t("insights.import.save_error"), error=True)
            return
        if active:
            await cancel_import(None)
        on_imported(source_id, result)

    source.on_select = change_source
    choose = _ghost_btn(t("insights.import.choose"), PIcons.FOLDER_OPEN, choose_file,
                        height=tk.MOBILE_TOUCH_TARGET)
    cancel = dialog_action(t("dialogs.common.cancel"), cancel_import, "muted")
    confirm = dialog_action(t("insights.import.confirm"), confirm_import)
    confirm.disabled = True
    content = ft.Column([source, format_help, choose, status, dates,
                         app_text(t("insights.import.privacy"), color=tk.TEXT_MUTED)],
                        spacing=tk.SPACE_2, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    dialog = app_dialog(t("insights.import.title"), content, [cancel, confirm], icon=PIcons.DOWNLOAD_SIMPLE,
                        page=page, scrollable=True)
    dialog.on_dismiss = dismiss
    show_dialog(page, dialog)
