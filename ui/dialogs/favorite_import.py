"""Importa o revoca favoritos de una cuenta desde Biblioteca."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t
from services import favorites_store
from services.authentication import SessionRejectedError
from services.favorite_sources import (
    APPLE_CSV, APPLE_MUSIC, DIRECT_SOURCES, SPOTIFY, SPOTIFY_EXPORT, YOUTUBE_MUSIC,
    FavoritePlaylistUnavailable, FavoriteSourceBatch, load_direct_favorites,
    load_favorite_file, verify_direct_favorite_account,
)
from services.platforms.apple import AppleAuthError
from ui.components.widgets import (
    _ghost_btn, app_dialog, app_text, app_text_field, close_dialog, dialog_action,
    notify, organize_dropdown, safe_update, show_dialog,
)
from ui.theme.fonts import font_family_for
from ui.theme.icons import PIcons
from ui.theme.tokens import ACCENT, ACTION_BTN_H, ERROR_COL, FS_META, SPACE_2, SPACE_3, TEXT_MUTED

_KEY = "library.favorite_import."


def show_favorite_import(page: ft.Page, picker: ft.FilePicker, service) -> None:
    labels = {
        SPOTIFY: t(_KEY + "spotify_direct_label"),
        APPLE_MUSIC: t(_KEY + "apple_direct_label"),
        YOUTUBE_MUSIC: "YouTube Music",
        SPOTIFY_EXPORT: t(_KEY + "spotify_file_label"),
        APPLE_CSV: t(_KEY + "apple_file_label"),
    }
    help_keys = {
        SPOTIFY_EXPORT: "spotify_help",
        APPLE_CSV: "apple_help",
        YOUTUBE_MUSIC: "youtube_help",
        SPOTIFY: "spotify_direct_help",
        APPLE_MUSIC: "apple_direct_help",
    }
    source = organize_dropdown(list(labels.items()), SPOTIFY, t(_KEY + "source"), width=None)
    alias = app_text_field(label=t(_KEY + "alias"), hint_text=t(_KEY + "alias_hint"), max_length=80,
                           visible=False)
    help_text = app_text(t(_KEY + "spotify_direct_help"), size=FS_META, color=TEXT_MUTED)
    status = app_text("", size=FS_META, color=TEXT_MUTED, visible=False)
    progress = ft.ProgressBar(color=ACCENT, visible=False)
    preview = ft.Column(spacing=SPACE_2, tight=True, visible=False)
    import_choice = organize_dropdown([], None, t(_KEY + "import_choice"), width=None)
    batch: FavoriteSourceBatch | None = None
    imports: list[tuple[str, str]] = []
    busy = False
    managing = False
    dismissed = False

    def set_status(key: str = "", *, error: bool = False, **kwargs) -> None:
        status.value = t(_KEY + key, **kwargs) if key else ""
        status.visible = bool(key)
        status.color = ERROR_COL if error else TEXT_MUTED

    def render() -> None:
        if dismissed:
            return
        form.visible = not managing
        manager.visible = managing
        progress.visible = busy
        source.disabled = alias.disabled = busy
        alias.visible = source.value not in DIRECT_SOURCES
        help_text.value = t(_KEY + help_keys[source.value])
        preview.visible = not managing and batch is not None
        preview_action.visible = not managing and batch is None
        apply_action.visible = not managing and batch is not None
        apply_action.disabled = busy or not (batch and batch.tracks)
        revoke_action.visible = managing
        revoke_action.disabled = busy or import_choice.value is None
        import_choice.disabled = busy
        manage_btn.disabled = back_btn.disabled = close_action.disabled = preview_action.disabled = busy
        safe_update(dialog)

    async def read_preview(_e=None) -> None:
        nonlocal batch, busy
        if busy:
            return
        selected = source.value
        direct = selected in DIRECT_SOURCES
        account_alias = (alias.value or "").strip()
        if not direct and not account_alias:
            set_status("missing_alias", error=True)
            render()
            await alias.focus()
            return
        busy = True
        set_status("reading")
        render()
        try:
            if direct:
                result = await load_direct_favorites(service, selected)
            else:
                files = await picker.pick_files(
                    dialog_title=t(_KEY + "pick_file"), file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=["json" if selected == SPOTIFY_EXPORT else "csv"],
                )
                if not files:
                    set_status()
                    return
                if not files[0].path:
                    set_status("file_error", error=True)
                    return
                result = await asyncio.to_thread(load_favorite_file, selected, account_alias, files[0].path)
            if dismissed:
                return
            report = await asyncio.to_thread(
                favorites_store.preview_favorite_import, result.source, result.account_ref, result.tracks,
            )
            preview.controls = [
                app_text(t(_KEY + "batch", source=labels[result.source], ref=result.account_ref[:10])),
                app_text(t(
                    _KEY + "counts", added=report.added, existing=report.already_present, removed=report.removed,
                    skipped=report.skipped + result.skipped, conflicts=report.conflicts,
                ), size=FS_META),
            ]
            for track in result.tracks[:5]:
                label = f"{track.name} — {track.artist}"
                preview.controls.append(app_text(label, size=FS_META, font_family=font_family_for(label)))
            batch = result
            set_status("" if batch.tracks else "empty")
        except FavoritePlaylistUnavailable:
            set_status("apple_unavailable", error=True)
        except (PermissionError, AppleAuthError, SessionRejectedError):
            set_status("session_error" if direct else "file_error", error=True)
        except Exception:
            set_status("network_error" if direct else "file_error", error=True)
        finally:
            busy = False
            render()

    async def apply(_e=None) -> None:
        nonlocal batch, busy
        if busy or batch is None or not batch.tracks:
            return
        busy = True
        set_status("saving")
        render()
        try:
            if batch.source in DIRECT_SOURCES:
                try:
                    await verify_direct_favorite_account(service, batch)
                except (PermissionError, AppleAuthError, SessionRejectedError):
                    batch = None
                    set_status("session_error", error=True)
                    return
            if dismissed:
                return
            await asyncio.to_thread(
                favorites_store.apply_favorite_import, batch.source, batch.account_ref, batch.tracks,
                notify_on=asyncio.get_running_loop().call_soon_threadsafe,
            )
        except Exception:
            set_status("save_error", error=True)
        else:
            close_dialog(page, dialog)
            notify(page, t(_KEY + "saved"), kind="success")
        finally:
            busy = False
            render()

    def set_import_choices(rows: list[tuple[str, str]]) -> None:
        nonlocal imports
        imports = [(origin, ref) for origin, ref in rows if origin in labels]
        import_choice.options = [
            ft.dropdown.Option(key=str(index), text=t(_KEY + "batch", source=labels[origin], ref=ref[:10]))
            for index, (origin, ref) in enumerate(imports)
        ]
        import_choice.value = None
        import_choice.visible = bool(imports)

    async def open_manager(_e=None) -> None:
        nonlocal batch, busy, managing
        if busy:
            return
        batch = None
        managing = busy = True
        import_choice.visible = False
        set_status("reading")
        render()
        try:
            set_import_choices(await asyncio.to_thread(favorites_store.list_favorite_imports))
            set_status("" if imports else "no_imports")
        except Exception:
            set_status("manage_error", error=True)
        finally:
            busy = False
            render()

    async def revoke(_e=None) -> None:
        nonlocal busy
        if busy or import_choice.value is None:
            return
        origin, account = imports[int(import_choice.value)]
        busy = True
        set_status("saving")
        render()
        try:
            removed = await asyncio.to_thread(
                favorites_store.revoke_favorite_import, origin, account,
                notify_on=asyncio.get_running_loop().call_soon_threadsafe,
            )
            set_import_choices([(src, ref) for src, ref in imports if (src, ref) != (origin, account)])
            set_status("revoked", n=removed)
        except Exception:
            set_status("save_error", error=True)
        finally:
            busy = False
            render()

    async def on_input(_e=None) -> None:
        nonlocal batch
        if not busy:
            batch = None
            set_status()
            render()

    async def back(_e=None) -> None:
        nonlocal managing
        if not busy:
            managing = False
            set_status()
            render()

    async def close(_e=None) -> None:
        if not busy:
            close_dialog(page, dialog)

    async def dismiss(_e=None) -> None:
        nonlocal dismissed
        dismissed = True

    async def select_import(_e=None) -> None:
        render()

    source.on_select = alias.on_change = on_input
    import_choice.on_select = select_import
    manage_btn = _ghost_btn(t(_KEY + "manage"), None, open_manager, height=ACTION_BTN_H)
    back_btn = _ghost_btn(t("nav.back"), None, back, height=ACTION_BTN_H)
    close_action = dialog_action(t("dialogs.common.close"), close, kind="muted")
    preview_action = dialog_action(t(_KEY + "preview"), read_preview)
    apply_action = dialog_action(t(_KEY + "apply"), apply)
    apply_action.visible = False
    revoke_action = dialog_action(t(_KEY + "revoke"), revoke, kind="danger")
    revoke_action.visible = False
    form = ft.Column([source, help_text, alias, preview, manage_btn], spacing=SPACE_3, tight=True)
    manager = ft.Column(
        [app_text(t(_KEY + "revoke_help"), size=FS_META), import_choice, back_btn],
        spacing=SPACE_3, tight=True, visible=False,
    )
    dialog = app_dialog(
        t(_KEY + "title"),
        ft.Column([form, manager, progress, status], spacing=SPACE_3, tight=True),
        [close_action, preview_action, apply_action, revoke_action],
        icon=PIcons.HEART, scrollable=True, page=page,
    )
    dialog.on_dismiss = dismiss
    show_dialog(page, dialog)
