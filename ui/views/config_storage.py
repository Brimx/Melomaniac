"""ui/views/config_storage.py — Carpetas locales, portadas, cachés e índice."""

from __future__ import annotations

import asyncio
import os

import flet as ft

from core.i18n import t, tn
from services import settings_store
from services.authentication import SEARCH_CACHE_JSON
from ui.components.widgets import app_text, notify, safe_update
from ui.theme.fonts import FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    BG_LIST,
    BORDER_ROW,
    FS_META,
    RADIUS_SM,
    SPACE_2,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def _render_local_folders_list(view) -> None:
    if view._local_folders_col is None:
        return
    folders = settings_store.get_local_folders()
    if not folders:
        view._local_folders_col.controls = [
            app_text(t("config.library.folders.empty"), size=11, color=TEXT_MUTED, font_family=FONT_TEXT)
        ]
        return
    rows: list[ft.Control] = []
    for folder in folders:
        count = view._folder_counts.get(folder)
        count_str = (
            tn("config.library.folders.track_count.one", "config.library.folders.track_count.other", count)
            if count is not None
            else "…"
        )
        row = ft.Container(
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            bgcolor=BG_LIST,
            border=ft.Border.all(0.6, BORDER_ROW),
            border_radius=RADIUS_SM,
            content=ft.Row(
                controls=[
                    app_icon(PIcons.FOLDER, size=16, color=TEXT_MUTED),
                    app_text(
                        folder, size=11, color=TEXT_PRIMARY, font_family=mono_family("regular"),
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True,
                    ),
                    app_text(count_str, size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")),
                    app_icon_button(
                        PIcons.X,
                        size=14,
                        width=28,
                        height=28,
                        tooltip=t("config.library.folders.tooltip_remove"),
                        on_click=lambda _e, f=folder: view._on_remove_local_folder(f),
                    ),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        row._isolated = True
        rows.append(row)
    view._local_folders_col.controls = rows


async def _on_add_local_folder(view, e=None) -> None:
    try:
        path = await view._picker.get_directory_path(dialog_title=t("config.library.folders.picker_title"))
    except Exception as exc:  # noqa: BLE001
        notify(view._page_ref, t("config.common.picker_error", error=exc), kind="error")
        return
    if not path:
        return
    added = settings_store.add_local_folder(path)
    if not added:
        notify(view._page_ref, t("config.library.folders.notify_duplicate"))
        return
    view._render_local_folders_list()
    safe_update(view)
    view._schedule_probe()
    view._changed()


def _on_remove_local_folder(view, folder: str) -> None:
    try:
        view._page_ref.run_task(view._remove_local_folder_async, folder)
    except Exception:
        asyncio.create_task(view._remove_local_folder_async(folder))


async def _remove_local_folder_async(view, folder: str) -> None:
    confirmed = await view._ask_confirm(
        t("config.library.folders.remove_title"),
        t("config.library.folders.remove_message", folder=folder),
        confirm_label=t("config.library.folders.remove_confirm"),
    )
    if not confirmed:
        return
    if settings_store.remove_local_folder(folder):
        view._folder_counts.pop(folder, None)
        view._render_local_folders_list()
        safe_update(view)
        notify(view._page_ref, t("config.library.folders.notify_removed"))
        view._changed()


async def _on_reindex_folders(view, e=None) -> None:
    folders = settings_store.get_local_folders()
    if not folders:
        notify(view._page_ref, t("config.library.folders.notify_none_to_reindex"))
        return
    from services.local_index import save_shared_index, scan_folder_async

    if view._reindex_btn is not None:
        view._reindex_btn.disabled = True
    if view._reindex_status is not None:
        view._reindex_status.visible = True
        view._reindex_status.value = t("config.library.folders.reindexing")
    safe_update(view)

    total_tracks = 0
    try:
        for folder in folders:
            tracks = await scan_folder_async(folder)
            view._folder_counts[folder] = len(tracks)
            total_tracks += len(tracks)
        await asyncio.to_thread(save_shared_index)
        if view._reindex_status is not None:
            view._reindex_status.value = tn(
                "config.library.folders.reindexed_status.one",
                "config.library.folders.reindexed_status.other",
                total_tracks,
            )
        view._render_local_folders_list()
        notify(
            view._page_ref,
            tn(
                "config.library.folders.notify_reindexed.one",
                "config.library.folders.notify_reindexed.other",
                total_tracks,
            ),
        )
    except Exception as exc:  # noqa: BLE001
        if view._reindex_status is not None:
            view._reindex_status.value = t("config.library.folders.reindex_error", error=exc)
        notify(view._page_ref, t("config.library.folders.reindex_error", error=exc), kind="error")
    finally:
        if view._reindex_btn is not None:
            view._reindex_btn.disabled = False
        safe_update(view)


def _on_covers_change(view, e=None) -> None:
    settings_store.set_covers_online(bool(getattr(e.control, "value", False)))
    view._changed()


async def _on_clear_cache(view, e=None) -> None:
    from services import cover_cache

    def _clear() -> int:
        removed = 0
        try:
            for entry in cover_cache.CACHE_DIR.iterdir():
                if entry.is_file():
                    entry.unlink(missing_ok=True)
                    removed += 1
        except OSError:
            pass
        return removed

    removed = await asyncio.to_thread(_clear)
    view._schedule_probe()
    notify(
        view._page_ref,
        tn("config.library.cache.notify_cleared.one", "config.library.cache.notify_cleared.other", removed)
        if removed
        else t("config.library.cache.notify_already_empty"),
    )


async def _on_cover_preview(view, e=None) -> None:
    """Calcula qué portadas cambiarían antes de escribir nada."""
    from services.covers import refresh_downloaded_covers

    folder = view._download_dir
    if not folder or not os.path.isdir(folder):
        notify(view._page_ref, t("config.library.covers.notify_no_download_dir"), kind="error")
        return
    if view._cover_refresh_btn is not None:
        view._cover_refresh_btn.disabled = True
    if view._cover_refresh_text is not None:
        view._cover_refresh_text.visible = True
        view._cover_refresh_text.value = t("config.library.covers.searching")
    safe_update(view)
    try:
        report = await asyncio.to_thread(refresh_downloaded_covers, folder, apply=False)
    except Exception as exc:  # noqa: BLE001
        notify(view._page_ref, t("config.library.covers.notify_preview_error", error=exc), kind="error")
        if view._cover_refresh_btn is not None:
            view._cover_refresh_btn.disabled = False
        safe_update(view)
        return

    pending = len(report.previews)
    if view._cover_refresh_text is not None:
        if not report.total:
            view._cover_refresh_text.value = t("config.library.covers.no_audio_files")
        elif not pending:
            view._cover_refresh_text.value = t(
                "config.library.covers.summary_unchanged",
                total=report.total,
                unchanged=report.unchanged,
                missing=report.missing,
            )
        else:
            view._cover_refresh_text.value = t(
                "config.library.covers.summary_pending",
                pending=pending,
                total=report.total,
            )
    if pending:
        await view._confirm_cover_apply(folder, report.previews)
    if view._cover_refresh_btn is not None:
        view._cover_refresh_btn.disabled = False
    safe_update(view)


async def _confirm_cover_apply(view, folder: str, previews: list) -> None:
    from engine.audio_metadata import write_cover

    sources: dict[str, int] = {}
    unknown_src = t("config.library.covers.unknown_source")
    for _, _, source in previews:
        key = source or unknown_src
        sources[key] = sources.get(key, 0) + 1
    detail = ", ".join(
        t("config.library.covers.source_count", count=n, source=s)
        for s, n in sorted(sources.items(), key=lambda kv: -kv[1])
    )

    confirmed = await view._ask_confirm(
        t("config.library.covers.overwrite_title"),
        t(
            "config.library.covers.overwrite_message",
            count=len(previews),
            folder=folder,
            detail=detail,
        ),
        confirm_label=t("config.library.covers.overwrite_confirm"),
    )
    if not confirmed:
        if view._cover_refresh_text is not None:
            view._cover_refresh_text.value = t("config.library.covers.cancelled")
        return

    def _write() -> tuple[int, int]:
        ok = failed = 0
        for path, data, _ in previews:
            if write_cover(path, data):
                ok += 1
            else:
                failed += 1
        return ok, failed

    ok, failed = await asyncio.to_thread(_write)
    if view._cover_refresh_text is not None:
        ok_txt = tn("config.library.covers.updated_count.one", "config.library.covers.updated_count.other", ok)
        view._cover_refresh_text.value = (
            f"{ok_txt} · {t('config.library.covers.failed_count', failed=failed)}"
            if failed
            else ok_txt
        )
    notify(
        view._page_ref,
        tn("config.library.covers.updated_count.one", "config.library.covers.updated_count.other", ok),
        kind="info" if not failed else "error",
    )


async def _on_clear_search_cache(view, e=None) -> None:
    confirmed = await view._ask_confirm(
        t("config.data.clear_search.title"),
        t("config.data.clear_search.message"),
        confirm_label=t("config.data.clear_search.confirm"),
    )
    if not confirmed:
        return

    svc = view._resolve_service() if callable(getattr(view, "_resolve_service", None)) else getattr(view, "_service", None)

    def _clear() -> bool:
        if svc is not None and callable(getattr(svc, "clear_search_cache", None)):
            return bool(svc.clear_search_cache())
        if svc is not None and isinstance(getattr(svc, "_search_cache", None), dict):
            svc._search_cache.clear()
            svc._search_cache_dirty = 0
        try:
            if SEARCH_CACHE_JSON.is_file():
                SEARCH_CACHE_JSON.unlink()
                return True
        except OSError:
            pass
        return False

    removed = await asyncio.to_thread(_clear)
    view._schedule_probe()
    notify(
        view._page_ref,
        t("config.data.clear_search.notify_cleared")
        if removed
        else t("config.data.clear_search.notify_already_empty"),
    )


async def _on_clear_releases_cache(view, e=None) -> None:
    confirmed = await view._ask_confirm(
        t("config.data.clear_releases.title"),
        t("config.data.clear_releases.message"),
        confirm_label=t("config.data.clear_releases.confirm"),
    )
    if not confirmed:
        return

    paths = view._releases_cache_paths()

    def _unlink() -> bool:
        removed_any = False
        for path in paths:
            try:
                if path.is_file():
                    path.unlink()
                    removed_any = True
            except OSError:
                pass
        return removed_any

    removed = await asyncio.to_thread(_unlink)
    view._schedule_probe()
    notify(
        view._page_ref,
        t("config.data.clear_releases.notify_cleared")
        if removed
        else t("config.data.clear_releases.notify_already_empty"),
    )


async def _on_rebuild_local_index(view, e=None) -> None:
    from services import local_index as svc_idx

    confirmed = await view._ask_confirm(
        t("config.data.rebuild_index.title"),
        t("config.data.rebuild_index.message"),
        confirm_label=t("config.data.rebuild_index.confirm"),
    )
    if not confirmed:
        return
    if view._rebuild_index_btn is not None:
        view._rebuild_index_btn.disabled = True
    safe_update(view)

    def _reset_file() -> None:
        for path in (svc_idx.LOCAL_INDEX_JSON, svc_idx.LOCAL_THUMBNAILS_JSON):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        svc_idx._index = None

    try:
        await asyncio.to_thread(_reset_file)
        total = 0
        for folder in settings_store.get_local_folders():
            tracks = await svc_idx.scan_folder_async(folder)
            total += len(tracks)
        await asyncio.to_thread(svc_idx.save_shared_index)
        view._schedule_probe()
        notify(
            view._page_ref,
            tn("config.data.rebuild_index.notify.one", "config.data.rebuild_index.notify.other", total),
        )
    finally:
        if view._rebuild_index_btn is not None:
            view._rebuild_index_btn.disabled = False
        safe_update(view)
