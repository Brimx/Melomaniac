"""ui/views/library_dialogs.py — Crear, importar, borrar y añadir canciones a playlists."""

from __future__ import annotations

import asyncio

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t, tn
from engine.local_manifests import detect_platform_from_url
from ui.components.context_menu import ContextMenuAction, show_context_menu
from ui.components.widgets import (
    app_dialog,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    organize_dropdown,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import ERROR_COL, FS_SM, SPACE_3, TEXT_MUTED, TEXT_PRIMARY
from ui.views.library_filters import HOME_TAB_KEY


def _open_create_playlist_dialog(view) -> None:
    from ui.dialogs.create_playlist_dialog import show_create_playlist_dialog

    default_plat = (
        view._platform
        if view._platform and view._platform != HOME_TAB_KEY
        else (view._visible_sources()[0] if view._visible_sources() else LOCAL_LIBRARY_LABEL)
    )
    show_create_playlist_dialog(
        view._page_ref,
        service=view.service,
        library_state=view.library_state,
        default_platform=default_plat,
        picker=view._picker,
        on_created=view._on_created_playlist,
    )


def _on_created_playlist(view, platform, _pid) -> None:
    if platform == LOCAL_LIBRARY_LABEL:
        view._local_tab = "playlists"
    view._on_platform_select(platform)


def _open_top_import_menu(view, e=None) -> None:
    """Menú rápido de importación (playlist o favoritas) accesible desde cualquier pestaña."""
    actions = [
        ContextMenuAction(
            t("library.local.import_playlist_btn"),
            icon=PIcons.PLAYLIST,
            on_click=view._open_import_dialog,
        ),
        ContextMenuAction(
            t("library.favorite_import.title"),
            icon=PIcons.HEART,
            on_click=view._open_favorite_import,
        ),
    ]
    gx, gy = None, None
    if e is not None:
        pos = getattr(e, "global_position", None)
        if pos is not None:
            gx, gy = getattr(pos, "x", None), getattr(pos, "y", None)
    show_context_menu(view._page_ref, actions, x=gx, y=gy)


def _open_favorite_import(view) -> None:
    from ui.dialogs.favorite_import import show_favorite_import

    show_favorite_import(view._page_ref, view._picker, view.service)


def _can_remove_local_item(view, summary) -> bool:
    kind = view._local_item_kind(summary)
    return kind in ("manifest", "downloaded") or (
        kind == "folder" and str(summary.id) in view._local_registered_folders
    )


def _confirm_delete_playlist(view, summary, *, from_detail: bool = False) -> None:
    """Confirma y elimina una playlist local o remota (E3)."""
    from ui.components.widgets import app_dialog, close_dialog, dialog_action, show_dialog

    is_local = summary.platform == LOCAL_LIBRARY_LABEL
    is_manifest = view._local_item_kind(summary) == "manifest"
    dlg_ref: list[ft.AlertDialog | None] = [None]

    def _cancel(_e=None) -> None:
        close_dialog(view._page_ref, dlg_ref[0])

    def _confirm(_e=None) -> None:
        close_dialog(view._page_ref, dlg_ref[0])
        if is_manifest:
            removed = view._remove_manifest(summary)
            if from_detail and removed:
                view._on_back_from_detail()
            return
        if is_local:
            kind = view._local_item_kind(summary)
            removed = False
            if kind == "downloaded":
                removed = view.library_state.remove_downloaded_playlist(summary.id)
            elif kind == "folder" and view._can_remove_local_item(summary):
                removed = view.library_state.remove_local_folder(summary.id)
            if not removed:
                notify(view._page_ref, t("library.delete.error", name=summary.name,
                                         error=t("library.notify.manifest_remove_error")), kind="error")
                return
            if from_detail:
                view._on_back_from_detail()
            else:
                view._refresh()
            notify(view._page_ref, t("library.delete.success", name=summary.name))
            return

        async def _delete_remote() -> None:
            if view.app_state is None or not hasattr(view.app_state, "delete_remote_playlist"):
                return
            if not view._can_edit_remote(summary):
                notify(view._page_ref, t("library.notify.verify_account"), kind="warn")
                return
            ok, msg = await view.app_state.delete_remote_playlist(summary.platform, summary.id)
            if ok:
                snap = view.library_state.get_snapshot(summary.platform)
                if snap is not None and isinstance(getattr(snap, "items", None), list):
                    snap.items = [it for it in snap.items if str(it.id) != str(summary.id)]
                if from_detail:
                    view._on_back_from_detail()
                else:
                    view._refresh()
                notify(view._page_ref, t("library.delete.success", name=summary.name))
            else:
                notify(
                    view._page_ref,
                    t("library.delete.error", name=summary.name, error=msg or "error"),
                    kind="error",
                )

        try:
            view._page_ref.run_task(_delete_remote)
        except Exception:
            try:
                asyncio.get_running_loop().create_task(_delete_remote())
            except RuntimeError:
                pass

    dlg = app_dialog(
        t("library.delete.confirm_title"),
        app_text(
            t("library.delete.confirm_body", name=summary.name, platform=summary.platform),
            size=FS_SM,
            color=TEXT_PRIMARY,
        ),
        [
            dialog_action(t("dialogs.common.cancel"), _cancel, kind="muted"),
            dialog_action(t("library.delete.confirm_btn"), _confirm, kind="danger", icon=PIcons.TRASH),
        ],
        width=420,
        icon=PIcons.TRASH,
        page=view._page_ref,
    )
    dlg_ref[0] = dlg
    show_dialog(view._page_ref, dlg)


def _open_add_songs_dialog(view, summary) -> None:
    """Abre búsqueda rápida para añadir canciones directamente a ``summary`` (E3)."""
    from types import SimpleNamespace
    from core.models import Track
    from engine.local_manifests import append_tracks_to_manifest
    from ui.components.widgets import app_dialog, close_dialog, dialog_action, show_dialog
    from ui.dialogs.recovery_panel import AlternativeSearchPanel, RecoveryCandidate
    from ui.dialogs.transfer_helpers import add_tracks_to_existing_destination

    is_manifest = view._local_item_kind(summary) == "manifest"
    search_platform = "YouTube Music" if is_manifest else summary.platform
    dlg_ref: list[ft.AlertDialog | None] = [None]

    async def _search(query: str) -> list[Track]:
        if view.app_state is None:
            return []
        if hasattr(view.app_state, "search_candidates"):
            return list(await view.app_state.search_candidates(search_platform, query, 8) or [])
        return []

    async def _add(cand: RecoveryCandidate) -> None:
        if is_manifest:
            updated, added = await asyncio.to_thread(append_tracks_to_manifest, summary.id, [cand.track])
            if updated is not None and added > 0:
                if hasattr(view.library_state, "notify"):
                    view.library_state.notify()
                notify(view._page_ref, t("dialogs.add_to_playlist.local_added.one", n=added, playlist=summary.name))
            else:
                notify(view._page_ref, t("dialogs.add_to_playlist.already_in_playlist", playlist=summary.name))
            return
        if not view._can_edit_remote(summary):
            notify(view._page_ref, t("library.notify.verify_account"), kind="warn")
            return
        host = SimpleNamespace(
            state=view.app_state,
            page=view._page_ref,
            _snack=lambda msg, error=False: notify(view._page_ref, msg, kind="error" if error else "info"),
        )
        added = await add_tracks_to_existing_destination(
            host, summary.platform, summary.id, summary.name, [cand.track]
        )
        if added > 0 and hasattr(view.library_state, "notify"):
            try:
                meta, _ = await view.library_state.fetch_playlist_detail(summary, refresh=True)
                if meta.from_stale_cache:
                    notify(view._page_ref, t("library.notify.saved_stale"), kind="warn")
            except Exception:
                # La escritura ya se confirmó. No ofrecer repetirla si falla la lectura.
                notify(view._page_ref, t("library.notify.saved_stale"), kind="warn")
            view.library_state.notify()

    panel = AlternativeSearchPanel(
        view._page_ref,
        Track(id="", name=summary.name, artist=summary.platform, album="", duration="", img_url="", platform=search_platform),
        search_fn=_search,
        on_select=_add,
        initial_query="",
        action_label=t("dialogs.add_to_playlist.add_btn"),
        action_icon=PIcons.PLUS,
    )

    def _close(_e=None) -> None:
        panel.close()
        close_dialog(view._page_ref, dlg_ref[0])

    dlg = app_dialog(
        t("components.playlist_card.action_add_songs"),
        panel,
        [dialog_action(t("dialogs.common.close"), _close, kind="muted")],
        width=560,
        icon=PIcons.PLUS,
        scrollable=True,
        page=view._page_ref,
    )
    dlg.on_dismiss = lambda _e: panel.close()
    dlg_ref[0] = dlg
    show_dialog(view._page_ref, dlg)


def _remove_manifest(view, summary) -> bool:
    """Elimina un manifiesto local importado desde la vista Local."""
    if not hasattr(view.library_state, "remove_local_manifest"):
        return False
    removed = view.library_state.remove_local_manifest(summary.id)
    if removed:
        if view._detail is None:
            view._refresh()
        try:
            notify(view._page_ref, t("library.notify.manifest_removed", name=summary.name))
        except Exception:
            pass
    else:
        try:
            notify(view._page_ref, t("library.notify.manifest_remove_error"), kind="error")
        except Exception:
            pass

    return removed


def _save_remote_as_manifest(view, summary) -> None:
    """Guarda una playlist remota como manifiesto local sin descargar audio."""
    if not hasattr(view.library_state, "import_summary_as_manifest"):
        return
    if view.service is None:
        notify(view._page_ref, t("library.notify.service_unavailable_import"), kind="error")
        return

    async def _do_save() -> None:
        try:
            manifest = await view.library_state.import_summary_as_manifest(summary)
        except Exception as exc:  # noqa: BLE001
            notify(view._page_ref, t("library.notify.import_error", error=exc), kind="error")
            return
        notify(
            view._page_ref,
            tn(
                "library.notify.saved_manifest_one",
                "library.notify.saved_manifest_other",
                len(manifest.tracks),
                name=manifest.name,
            ),
        )

    try:
        view._page_ref.run_task(_do_save)
    except Exception:
        spawn_task(_do_save())


def _open_import_dialog(view) -> None:
    """Abre diálogo para importar una playlist remota como manifiesto local."""
    entries_by_plat: dict[str, list[tuple[str, object]]] = {}
    cached_by_key: dict[str, object] = {}
    for plat in PLATFORM_ORDER:
        snap = view.library_state.get_snapshot(plat)
        plat_entries: list[tuple[str, object]] = []
        for summ in snap.items:
            key = f"{plat}::{summ.id}"
            plat_entries.append((key, summ))
            cached_by_key[key] = summ
        if plat_entries:
            entries_by_plat[plat] = plat_entries

    default_plat = (
        view._platform
        if getattr(view, "_platform", None) in PLATFORM_ORDER
        else (PLATFORM_ORDER[0] if PLATFORM_ORDER else "Spotify")
    )
    platform_dd = organize_dropdown(
        [(p, p) for p in PLATFORM_ORDER],
        value=default_plat,
        label=t("library.import_dialog.platform_label"),
        width=380,
    )
    url_input = app_text_field(
        label=t("library.import_dialog.url_label"),
        hint_text=t("library.import_dialog.url_hint"),
        autofocus=True,
    )
    owner_input = app_text_field(
        label=t("library.import_dialog.owner_label"),
        hint_text=t("library.import_dialog.owner_hint"),
    )
    status_txt = app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT)

    selected_summary: dict[str, object | None] = {"item": None}

    def _options_for_platform(plat: str) -> list[tuple[str, str]]:
        plat_items = entries_by_plat.get(plat, [])
        return [("", t("library.import_dialog.manual_option"))] + [
            (key, s.name) for key, s in plat_items
        ]

    has_any_cached = bool(cached_by_key)
    cached_dd = organize_dropdown(
        _options_for_platform(default_plat),
        value="",
        label=t("library.import_dialog.cached_label"),
        width=380,
    )
    cached_dd.visible = has_any_cached

    def _sync_cached_for_platform(plat: str, *, clear_pick: bool = True) -> None:
        if not has_any_cached:
            return
        plat_opts = _options_for_platform(plat)
        cached_dd.options = [
            ft.dropdown.Option(key=k, text=lbl) for k, lbl in plat_opts
        ]
        cached_dd.visible = len(plat_opts) > 1
        if clear_pick:
            cached_dd.value = ""
            selected_summary["item"] = None
        try:
            cached_dd.update()
        except Exception:
            pass

    def _on_platform_change(e) -> None:
        plat = str(getattr(e.control, "value", "") or default_plat)
        _sync_cached_for_platform(plat, clear_pick=True)

    def _on_pick_cached(e) -> None:
        chosen = cached_by_key.get(str(e.control.value or ""))
        selected_summary["item"] = chosen
        if chosen is None:
            return
        url_input.value = chosen.external_url or chosen.id
        try:
            url_input.update()
        except Exception:
            pass

    def _on_url_change(_e) -> None:
        selected_summary["item"] = None
        detected = detect_platform_from_url(url_input.value or "")
        if detected and detected in PLATFORM_ORDER and platform_dd.value != detected:
            platform_dd.value = detected
            try:
                platform_dd.update()
            except Exception:
                pass
            _sync_cached_for_platform(detected, clear_pick=True)

    platform_dd.on_select = _on_platform_change
    cached_dd.on_select = _on_pick_cached
    url_input.on_change = _on_url_change

    controls: list[ft.Control] = [platform_dd]
    if has_any_cached:
        controls.append(cached_dd)
    controls.extend([url_input, owner_input, status_txt])
    dlg_body = ft.Column(controls=controls, spacing=SPACE_3, tight=True)

    dlg: ft.AlertDialog | None = None
    busy = False

    def _close(_e=None) -> None:
        close_dialog(view._page_ref, dlg)

    def _on_submit(_e=None) -> None:
        nonlocal busy
        if busy:
            return
        raw_id = (url_input.value or "").strip()
        plat = str(platform_dd.value or default_plat)
        owner = (owner_input.value or "").strip()
        if not raw_id:
            status_txt.value = t("library.import_dialog.error_empty_id")
            status_txt.color = ERROR_COL
            try:
                status_txt.update()
            except Exception:
                pass
            return
        if view.service is None:
            status_txt.value = t("library.import_dialog.error_no_service")
            status_txt.color = ERROR_COL
            try:
                status_txt.update()
            except Exception:
                pass
            return

        busy = True
        import_btn.disabled = True
        status_txt.value = t("library.import_dialog.importing")
        status_txt.color = TEXT_MUTED
        try:
            import_btn.update()
            status_txt.update()
        except Exception:
            pass

        async def _run_import() -> None:
            nonlocal busy
            chosen = selected_summary["item"]
            try:
                manifest = await view.library_state.import_playlist_manifest(
                    plat,
                    raw_id,
                    owner=owner,
                    name=str(getattr(chosen, "name", "") or "") if chosen is not None else "",
                    cover_urls=list(getattr(chosen, "cover_urls", None) or []) if chosen is not None else None,
                    external_url=str(getattr(chosen, "external_url", "") or "") if chosen is not None else "",
                )
            except Exception as exc:  # noqa: BLE001
                busy = False
                import_btn.disabled = False
                status_txt.value = t("library.import_dialog.error_import", error=exc)
                status_txt.color = ERROR_COL
                try:
                    import_btn.update()
                    status_txt.update()
                except Exception:
                    pass
                return
            close_dialog(view._page_ref, dlg)
            notify(
                view._page_ref,
                tn(
                    "library.notify.imported_manifest_one",
                    "library.notify.imported_manifest_other",
                    len(manifest.tracks),
                    name=manifest.name,
                ),
            )

        try:
            view._page_ref.run_task(_run_import)
        except Exception:
            spawn_task(_run_import())

    cancel_btn = dialog_action(t("library.import_dialog.cancel"), _close, kind="muted", icon=PIcons.X)
    import_btn = dialog_action(t("library.import_dialog.confirm"), _on_submit, kind="primary", icon=PIcons.FLOPPY_DISK)
    dlg = app_dialog(
        t("library.import_dialog.title"),
        dlg_body,
        [cancel_btn, import_btn],
        width=400,
        icon=PIcons.PLAYLIST,
    )
    show_dialog(view._page_ref, dlg)
