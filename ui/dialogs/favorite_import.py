"""Importa o revoca favoritos de una cuenta desde Biblioteca."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t, tn
from services import favorites_store
from services.authentication import SessionRejectedError
from services.favorite_sources import (
    ALL_CONNECTED, APPLE_CSV, APPLE_MUSIC, DIRECT_SOURCES, SPOTIFY, SPOTIFY_EXPORT, YOUTUBE_MUSIC,
    FavoritePlaylistUnavailable, FavoriteSourceBatch, connected_direct_sources,
    load_all_connected_favorites, load_direct_favorites, load_favorite_file,
    verify_direct_favorite_account,
)
from services.platforms.apple import AppleAuthError
from ui.components.widgets import (
    _ghost_btn, app_dialog, app_text, app_text_field, close_dialog, dialog_action,
    notify, organize_dropdown, platform_select, safe_update, show_dialog,
)
from ui.theme.fonts import font_family_for
from ui.theme.icons import PIcons
from ui.theme.tokens import ACCENT, ACTION_BTN_H, ERROR_COL, FS_META, SPACE_2, SPACE_3, TEXT_MUTED

_KEY = "library.favorite_import."


def applied_message(summaries: list) -> str:
    """«12 nuevas · 200 ya guardadas · 3 retiradas», o «Sin cambios»."""
    if not all(isinstance(s, favorites_store.FavoriteImportSummary) for s in summaries):
        return t(_KEY + "saved")
    totals = {
        name: sum(getattr(s, name) for s in summaries)
        for name in ("added", "already_present", "removed", "skipped", "conflicts")
    }
    changed = totals["added"] or totals["removed"]
    parts = [] if changed else [t(_KEY + "no_changes")]
    for name, value in totals.items():
        # Sin cambios, «N ya guardadas» no añade nada.
        if value and (changed or name in ("skipped", "conflicts")):
            parts.append(tn(f"{_KEY}applied_{name}_one", f"{_KEY}applied_{name}_other", value))
    return " · ".join(parts)


def show_favorite_import(
    page: ft.Page,
    picker: ft.FilePicker,
    service,
    *,
    on_imported=None,
) -> None:
    connected = list(connected_direct_sources(service))
    direct_labels = {
        SPOTIFY: t(_KEY + "spotify_direct_label"),
        APPLE_MUSIC: t(_KEY + "apple_direct_label"),
        YOUTUBE_MUSIC: t(_KEY + "youtube_direct_label"),
    }
    all_origin_labels: dict[str, str] = {
        ALL_CONNECTED: t(_KEY + "all_connected_label"),
        **direct_labels,
        SPOTIFY_EXPORT: t(_KEY + "spotify_file_label"),
        APPLE_CSV: t(_KEY + "apple_file_label"),
    }
    labels: dict[str, str] = {}
    if len(connected) >= 2:
        labels[ALL_CONNECTED] = all_origin_labels[ALL_CONNECTED]
    for src in (SPOTIFY, APPLE_MUSIC, YOUTUBE_MUSIC):
        if src in connected:
            labels[src] = direct_labels[src]
    labels.update({
        SPOTIFY_EXPORT: all_origin_labels[SPOTIFY_EXPORT],
        APPLE_CSV: all_origin_labels[APPLE_CSV],
    })
    help_keys = {
        ALL_CONNECTED: "all_connected_help",
        SPOTIFY_EXPORT: "spotify_help",
        APPLE_CSV: "apple_help",
        YOUTUBE_MUSIC: "youtube_help",
        SPOTIFY: "spotify_direct_help",
        APPLE_MUSIC: "apple_direct_help",
    }
    if len(connected) >= 2:
        default_source = ALL_CONNECTED
    elif len(connected) == 1:
        default_source = connected[0]
    else:
        default_source = SPOTIFY_EXPORT
    source_icons = {
        ALL_CONNECTED: PIcons.SPARKLE,
        SPOTIFY: PIcons.SPOTIFY_LOGO,
        YOUTUBE_MUSIC: PIcons.YOUTUBE_LOGO,
        APPLE_MUSIC: PIcons.APPLE_LOGO,
        SPOTIFY_EXPORT: PIcons.EXPORT,
        APPLE_CSV: PIcons.EXPORT,
    }
    source_options = [(key, lbl, source_icons.get(key, PIcons.MUSIC_NOTES)) for key, lbl in labels.items()]
    selected_source = default_source
    source_holder = ft.Container()
    alias = app_text_field(label=t(_KEY + "alias"), hint_text=t(_KEY + "alias_hint"), max_length=80,
                           visible=False)
    help_text = app_text(t(_KEY + help_keys[default_source]), size=FS_META, color=TEXT_MUTED)
    status = app_text("", size=FS_META, color=TEXT_MUTED, visible=False)
    progress = ft.ProgressBar(color=ACCENT, visible=False)
    preview = ft.Column(spacing=SPACE_2, tight=True, visible=False)
    import_choice = organize_dropdown([], None, t(_KEY + "import_choice"), width=None)
    batch: FavoriteSourceBatch | None = None
    multi_batches: tuple[FavoriteSourceBatch, ...] | None = None
    imports: list[tuple[str, str]] = []
    busy = False
    managing = False
    dismissed = False

    def rebuild_source() -> None:
        source_holder.content = platform_select(
            source_options,
            selected_source,
            on_source_select,
            label=t(_KEY + "source"),
            expand=True,
            disabled=busy,
        )

    def on_source_select(key: str) -> None:
        nonlocal selected_source, batch, multi_batches
        if busy:
            return
        selected_source = key
        batch = None
        multi_batches = None
        set_status()
        render()

    def set_status(key: str = "", *, error: bool = False, **kwargs) -> None:
        status.value = t(_KEY + key, **kwargs) if key else ""
        status.visible = bool(key)
        status.color = ERROR_COL if error else TEXT_MUTED

    def _format_errors(errors: list[tuple[str, str]] | tuple[tuple[str, str], ...]) -> str:
        return ", ".join(f"{all_origin_labels.get(src, src)} ({t(_KEY + code)})" for src, code in errors)

    def render() -> None:
        if dismissed:
            return
        has_preview = batch is not None or multi_batches is not None
        has_tracks = bool((batch and batch.tracks) or (multi_batches and any(b.tracks for b in multi_batches)))
        form.visible = not managing
        manager.visible = managing
        progress.visible = busy
        rebuild_source()
        alias.disabled = busy
        alias.visible = selected_source not in DIRECT_SOURCES and selected_source != ALL_CONNECTED
        help_text.value = t(_KEY + help_keys[selected_source])
        preview.visible = not managing and has_preview
        preview_action.visible = not managing and not has_preview
        apply_action.visible = not managing and has_preview
        apply_action.disabled = busy or not has_tracks
        revoke_action.visible = managing
        revoke_action.disabled = busy or import_choice.value is None
        import_choice.disabled = busy
        manage_btn.disabled = back_btn.disabled = close_action.disabled = preview_action.disabled = busy
        safe_update(dialog)

    async def read_preview(_e=None) -> None:
        nonlocal batch, multi_batches, busy
        if busy:
            return
        selected = selected_source
        is_all = selected == ALL_CONNECTED
        direct = is_all or selected in DIRECT_SOURCES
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
            if is_all:
                connected_result = await load_all_connected_favorites(service)
                if dismissed:
                    return
                if not connected_result.batches:
                    multi_batches = None
                    batch = None
                    if connected_result.errors:
                        set_status("all_connected_partial", error=True, errors=_format_errors(connected_result.errors))
                    else:
                        set_status("all_connected_empty")
                    return
                added = existing = removed = skipped = conflicts = 0
                lines: list[ft.Control] = []
                for item in connected_result.batches:
                    report = await asyncio.to_thread(
                        favorites_store.preview_favorite_import, item.source, item.account_ref, item.tracks,
                    )
                    added += report.added
                    existing += report.already_present
                    removed += report.removed
                    skipped += report.skipped + item.skipped
                    conflicts += report.conflicts
                    lines.append(app_text(
                        t(_KEY + "all_connected_platform_line", source=labels.get(item.source, item.source),
                          added=report.added, existing=report.already_present),
                        size=FS_META,
                    ))
                preview.controls = [
                    app_text(t(_KEY + "all_connected_summary", added=added, existing=existing, removed=removed,
                               skipped=skipped, conflicts=conflicts), size=FS_META),
                    *lines,
                ]
                if connected_result.errors:
                    preview.controls.append(app_text(
                        t(_KEY + "all_connected_partial", errors=_format_errors(connected_result.errors)),
                        size=FS_META, color=ERROR_COL,
                    ))
                batch = None
                multi_batches = connected_result.batches
                set_status("" if any(b.tracks for b in multi_batches) else "empty")
                return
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
            multi_batches = None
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
        nonlocal batch, multi_batches, busy
        if busy:
            return
        if multi_batches is not None:
            if not any(b.tracks for b in multi_batches):
                return
            busy = True
            set_status("saving")
            render()
            applied = 0
            summaries = []
            failed: list[tuple[str, str]] = []
            try:
                for item in multi_batches:
                    if not item.tracks:
                        continue
                    try:
                        await verify_direct_favorite_account(service, item)
                        if dismissed:
                            return
                        summaries.append(await asyncio.to_thread(
                            favorites_store.apply_favorite_import, item.source, item.account_ref, item.tracks,
                            notify_on=asyncio.get_running_loop().call_soon_threadsafe,
                        ))
                        applied += 1
                    except (PermissionError, AppleAuthError, SessionRejectedError):
                        failed.append((item.source, "session_error"))
                        continue
                    except Exception:
                        failed.append((item.source, "network_error"))
                        continue
                if applied == 0 and failed:
                    multi_batches = None
                    set_status("all_connected_partial", error=True, errors=_format_errors(failed))
                    return
            except Exception:
                set_status("save_error", error=True)
            else:
                close_dialog(page, dialog)
                if callable(on_imported):
                    try:
                        on_imported()
                    except Exception:
                        pass
                if failed:
                    notify(
                        page,
                        f"{applied_message(summaries)}. "
                        + t(_KEY + "all_connected_partial", errors=_format_errors(failed)),
                        kind="warning",
                    )
                else:
                    notify(page, applied_message(summaries), kind="success")
            finally:
                busy = False
                render()
            return
        if batch is None or not batch.tracks:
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
            summary = await asyncio.to_thread(
                favorites_store.apply_favorite_import, batch.source, batch.account_ref, batch.tracks,
                notify_on=asyncio.get_running_loop().call_soon_threadsafe,
            )
        except Exception:
            set_status("save_error", error=True)
        else:
            close_dialog(page, dialog)
            if callable(on_imported):
                try:
                    on_imported()
                except Exception:
                    pass
            notify(page, applied_message([summary]), kind="success")
        finally:
            busy = False
            render()

    def set_import_choices(rows: list[tuple[str, str]]) -> None:
        nonlocal imports
        imports = [(origin, ref) for origin, ref in rows if origin in all_origin_labels]
        import_choice.options = [
            ft.dropdown.Option(key=str(index), text=t(_KEY + "batch", source=all_origin_labels[origin], ref=ref[:10]))
            for index, (origin, ref) in enumerate(imports)
        ]
        import_choice.value = None
        import_choice.visible = bool(imports)

    async def open_manager(_e=None) -> None:
        nonlocal batch, multi_batches, busy, managing
        if busy:
            return
        batch = None
        multi_batches = None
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
        nonlocal batch, multi_batches
        if not busy:
            batch = None
            multi_batches = None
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

    rebuild_source()
    alias.on_change = on_input
    import_choice.on_select = select_import
    manage_btn = _ghost_btn(t(_KEY + "manage"), None, open_manager, height=ACTION_BTN_H)
    back_btn = _ghost_btn(t("nav.back"), None, back, height=ACTION_BTN_H)
    close_action = dialog_action(t("dialogs.common.close"), close, kind="muted")
    preview_action = dialog_action(t(_KEY + "preview"), read_preview)
    apply_action = dialog_action(t(_KEY + "apply"), apply)
    apply_action.visible = False
    revoke_action = dialog_action(t(_KEY + "revoke"), revoke, kind="danger")
    revoke_action.visible = False
    form = ft.Column([source_holder, help_text, alias, preview, manage_btn], spacing=SPACE_3, tight=True)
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
