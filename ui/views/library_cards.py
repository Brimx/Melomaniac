"""ui/views/library_cards.py — Tarjetas de playlist, rejilla y sus acciones."""

from __future__ import annotations

import asyncio

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from core.library_models import LibraryLoadState
from services import settings_store
from services.playlist_profile import (
    can_set_profile_inclusion,
    profile_weight,
    toggle_profile_inclusion,
)
from ui.components.context_menu import ContextMenuAction
from ui.components.playlist_card import PlaylistCard
from ui.components.widgets import (
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    section_label,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_HEADLINE_BOLD
from ui.theme.icons import PIcons, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_HOVER,
    BG_PANEL,
    BORDER_MUTED,
    ERROR_COL,
    FS_META,
    RADIUS_PILL,
    RADIUS_SM,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.views.library_catalog_view import CATALOG_TAB_KIND
from ui.views.library_filters import ALL_PLAYLISTS_TAB_KEY, HOME_TAB_KEY, _sort_mode_from_settings


def _on_toggle_pin_playlist(view, summary) -> None:
    cov = summary.cover_urls[0] if getattr(summary, "cover_urls", None) else ""
    pinned = settings_store.toggle_pinned_library_item(
        summary.platform,
        summary.id,
        name=summary.name,
        cover_url=cov,
    )
    notify(
        view._page_ref,
        t("library.notify.pin_added", name=summary.name)
        if pinned
        else t("library.notify.pin_removed", name=summary.name),
    )
    view._refresh()


def _on_toggle_favorite_playlist(view, summary) -> None:
    from services import favorites_store

    marked = favorites_store.toggle_favorite_playlist(summary)
    notify(
        view._page_ref,
        t("library.notify.fav_added", name=summary.name) if marked else t("library.notify.fav_removed", name=summary.name),
    )


def _on_import_card_to_library(view, summary) -> None:
    """Importa una playlist remota directamente a la Biblioteca local de Melomaniac."""
    view._save_remote_as_manifest(summary)


def _on_send_card_to_gestion(view, summary) -> None:
    """Carga cualquier playlist/carpeta de Biblioteca directamente en Gestión."""
    if view._on_open_gestion is None:
        return
    local = summary.platform == LOCAL_LIBRARY_LABEL
    is_manifest = view._local_item_kind(summary) == "manifest"

    async def _load_and_send() -> None:
        tracks = []
        try:
            if is_manifest:
                tracks = await asyncio.to_thread(view.library_state.read_manifest_tracks, summary.id)
            elif local:
                tracks = await asyncio.to_thread(view.library_state.read_local_folder_tracks, summary.id)
            elif view.service is not None:
                _, tracks = await view.library_state.fetch_playlist_detail(summary)
        except Exception as exc:  # noqa: BLE001
            notify(view._page_ref, t("library.notify.import_error", error=exc), kind="error")
            return
        if not tracks:
            notify(view._page_ref, t("playlist_detail.notify.no_tracks_for_playlist"), kind="warn")
            return
        plat = "" if (local or is_manifest) else str(summary.platform or "")
        try:
            view._on_open_gestion(summary.name, list(tracks), platform=plat)
        except TypeError:
            view._on_open_gestion(summary.name, list(tracks))

    spawn_task(_load_and_send())


def _managed_paths_for_card(view, summary, *, is_local_item: bool, is_manifest_item: bool) -> list[str]:
    import os
    from engine.download_paths import is_path_inside_dir
    from engine.parsers import list_audio_files
    from services.library_state import _resolve_managed_download_root, is_managed_download

    paths: list[str] = []
    seen: set[str] = set()
    base = _resolve_managed_download_root()
    if is_manifest_item:
        manifest = view.library_state.load_local_manifest(summary.id)
        for tr in getattr(manifest, "tracks", ()) or ():
            sp = str(getattr(tr, "source_path", "") or "").strip()
            if sp and is_path_inside_dir(sp, base) and is_managed_download(sp):
                key = os.path.normcase(os.path.realpath(sp))
                if key not in seen:
                    seen.add(key)
                    paths.append(sp)
    elif is_local_item and summary.id and os.path.isdir(summary.id):
        # Cortocircuito: nunca recorrer carpetas fuera del directorio de descargas en el hilo UI.
        folder_real = os.path.normcase(os.path.realpath(summary.id))
        base_real = os.path.normcase(os.path.realpath(base))
        if folder_real != base_real and not is_path_inside_dir(summary.id, base):
            return []
        for fp in list_audio_files(summary.id):
            if is_path_inside_dir(fp, base):
                key = os.path.normcase(os.path.realpath(fp))
                if key not in seen:
                    seen.add(key)
                    paths.append(fp)
    return paths


def _confirm_delete_card_downloads(view, paths: list[str]) -> None:
    import os
    from services.library_state import delete_downloaded_tracks

    if not paths:
        return
    dlg_ref: list[ft.AlertDialog] = []

    def _close(_e=None) -> None:
        if dlg_ref:
            close_dialog(view._page_ref, dlg_ref[0])

    def _confirm(_e=None) -> None:
        _close()

        async def _run() -> None:
            pb = getattr(view, "player_bar", None)
            cur = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
            stopped = False
            if cur is not None and not getattr(cur, "is_stream", False):
                cur_path = str(getattr(cur, "path", "") or getattr(getattr(cur, "track", None), "source_path", "") or "")
                if cur_path:
                    try:
                        targets = {os.path.normcase(os.path.realpath(p)) for p in paths if p}
                        if os.path.normcase(os.path.realpath(cur_path)) in targets:
                            stop_fn = getattr(pb, "stop", None) or getattr(pb, "_stop_playback", None)
                            if callable(stop_fn):
                                stop_fn()
                                stopped = True
                    except OSError:
                        pass
            if stopped:
                await asyncio.sleep(0.05)
            removed = await asyncio.to_thread(delete_downloaded_tracks, paths)
            if removed <= 0:
                notify(view._page_ref, t("downloads.delete.none_deleted"), kind="warn")
                return
            if getattr(view, "library_state", None) is not None:
                view.library_state.notify()
            notify(
                view._page_ref,
                tn("downloads.delete.deleted_one", "downloads.delete.deleted_other", removed),
            )

        try:
            view._page_ref.run_task(_run)
        except Exception:
            spawn_task(_run())

    body = tn("downloads.delete.confirm_body_one", "downloads.delete.confirm_body_other", len(paths))
    dlg = app_dialog(
        title=t("downloads.delete.confirm_title"),
        content=app_text(body, size=12, color=TEXT_MUTED),
        actions=[
            dialog_action(t("config.connections.sign_out.cancel"), _close, kind="muted"),
            dialog_action(t("downloads.delete.confirm_btn"), _confirm, kind="danger"),
        ],
        page=view._page_ref,
    )
    dlg_ref.append(dlg)
    show_dialog(view._page_ref, dlg)


def _card_width(view) -> int:
    """Ancho fluido a 3 columnas en móvil (4+ en tablet) y 160 px en PC compensando escala (B1)."""
    from ui.components.widgets import ui_scale_factor
    from ui.mobile import is_compact

    if not is_compact(view._page_ref):
        return 160
    try:
        page_w = float(getattr(view._page_ref, "width", 0) or 0)
    except Exception:
        page_w = 0.0
    raw_w = page_w if page_w > 0 else 390.0
    scale_f = ui_scale_factor(page=view._page_ref) or 1.0
    eff_w = raw_w / max(0.5, float(scale_f))
    avail = max(300, int(eff_w) - 28)
    cols = 3 if raw_w < 540 else max(4, (avail + SPACE_3) // 160)
    return max(120, (avail - SPACE_3 * (cols - 1)) // cols)


def _grid_page(view) -> tuple[int, int] | None:
    """Tarjetas en móvil: ``(primer pintado, pantalla)``. ``None`` en escritorio (todas)."""
    from ui.mobile import is_compact

    if not is_compact(view._page_ref):
        return None
    card_w = view._card_width()
    try:
        width = float(getattr(view._page_ref, "width", 0) or 390)
        height = float(getattr(view._page_ref, "height", 0) or 800)
    except (TypeError, ValueError):
        width, height = 390.0, 800.0
    cols = max(3, int(width // (card_w + SPACE_3)))
    return cols * 2, cols * (int(max(width, height) // (card_w + 40)) + 1)


def _fill_grid(view, row: ft.Row, items: list, make, key: tuple = ()) -> None:
    """Monta dos filas al momento, completa la pantalla enseguida y el resto al desplazarse.

    Construir decenas de tarjetas de golpe congela la interfaz en un móvil.
    Con la misma ``key`` (misma lista) conserva las que ya estaban a la vista.
    """
    page = _grid_page(view)
    # El ancho forma parte de la lista: al girar el teléfono cambian todas o ninguna.
    view._grid_card_w = view._card_width()
    count = target = len(items) if page is None else page[1]
    if page is not None:
        if key and getattr(view, "_grid_key", None) == key:
            count = target = max(target, len(row.controls))
        elif callable(getattr(view._page_ref, "run_task", None)):
            count = page[0]
    view._grid_key = key
    row.controls = [make(item) for item in items[:count]]
    view._grid_pending = (row, list(items[count:]), make) if len(items) > count else None
    if view._grid_pending is not None and count < target:
        try:
            view._page_ref.run_task(_complete_screen, view, view._grid_pending, target)
        except Exception:
            _append_cards(view, target - count)


def _append_cards(view, amount: int) -> None:
    row, rest, make = view._grid_pending
    row.controls.extend(make(item) for item in rest[:amount])
    view._grid_pending = (row, rest[amount:], make) if len(rest) > amount else None


async def _complete_screen(view, pending: tuple, target: int) -> None:
    """Añade fila a fila lo que falta de pantalla, cediendo el paso a los toques."""
    row = pending[0]
    while view._grid_pending is pending and len(row.controls) < target:
        await asyncio.sleep(0.02)
        if view._grid_pending is not pending or row not in view._grid.controls:
            return
        _append_cards(view, max(1, min(3, target - len(row.controls))))
        pending = view._grid_pending
        safe_update(row)
        if pending is None:
            return


def _on_grid_scroll(view, e) -> None:
    """Añade la siguiente tanda al acercarse al final de la rejilla."""
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    pending = getattr(view, "_grid_pending", None)
    if pending is None:
        return
    if pending[0] not in view._grid.controls:
        view._grid_pending = None
        return
    if view._card_width() != view._grid_card_w:
        view._refresh()
        return
    viewport = float(getattr(e, "viewport_dimension", 0) or 800)
    if float(getattr(e, "max_scroll_extent", 0) or 0) - float(getattr(e, "pixels", 0) or 0) > viewport:
        return
    page = _grid_page(view)
    _append_cards(view, page[1] if page else len(pending[1]))
    safe_update(pending[0])


def _wrap_card(
    view,
    summary,
    state: LibraryLoadState,
    *,
    badge_text: str = "",
    badge_bgcolor: str = ACCENT_HALO,
    badge_border: str = ACCENT,
    subtitle_line2: str | None = None,
    on_save_manifest=None,
    on_remove_manifest=None,
    fav_keys: set[tuple[str, str]] | None = None,
    card_width: int | None = None,
    cache_scope: str = "grid",
) -> ft.Container:
    """Envuelve la tarjeta con ancho fluido en compacto (2 cols) o 160 px en PC."""
    from services import favorites_store

    resolved_w = card_width if card_width is not None else view._card_width()

    if fav_keys is not None:
        is_fav = (
            favorites_store.playlist_favorite_key(summary.platform, summary.id)
            in fav_keys
        )
    else:
        is_fav = favorites_store.is_favorite_playlist(summary.platform, summary.id)
    is_local_item = summary.platform == LOCAL_LIBRARY_LABEL
    is_manifest_item = view._local_item_kind(summary) == "manifest"
    can_add = is_manifest_item or view._can_edit_remote(summary)
    can_delete = view._can_remove_local_item(summary) if is_local_item else can_add and view.app_state is not None
    from ui.mobile import is_compact as _is_compact_card

    is_pinned = settings_store.is_library_item_pinned(summary.platform, summary.id)
    compact_footer = _is_compact_card(view._page_ref)
    custom_cover = settings_store.get_playlist_custom_cover(summary.platform, summary.id)
    if state == LibraryLoadState.LOADING:
        # Sincronizar no cambia la tarjeta: rehacerlas todas congelaba el móvil.
        state = LibraryLoadState.READY
    cache_key = (cache_scope, str(summary.platform), str(summary.id))
    card_sig = (
        state,
        summary.name,
        tuple(summary.cover_urls or ()),
        summary.track_count,
        str(getattr(summary, "account_ref", "") or ""),
        str(getattr(summary, "synced_at", "") or "")[:10],
        str(getattr(summary, "external_url", "") or ""),
        custom_cover,
        badge_text,
        badge_bgcolor,
        badge_border,
        subtitle_line2,
        is_fav,
        is_pinned,
        can_add,
        can_delete,
        on_save_manifest is not None,
        on_remove_manifest is not None,
        resolved_w,
        compact_footer,
    )
    cached_entry = view._card_cache.get(cache_key)
    if cached_entry is not None and cached_entry[0] == card_sig:
        return cached_entry[1]
    extra_card_actions = []
    if not is_local_item and view.service is not None:
        extra_card_actions = [
            ContextMenuAction(
                t("nav.follow_playlist"), icon=PIcons.ARROWS_CLOCKWISE,
                on_click=lambda s=summary: view._on_follow(s), visible=view._on_follow is not None,
            ),
            ContextMenuAction(
                t("search.detail.save_to_library"),
                icon=PIcons.BOOKS,
                on_click=lambda s=summary: view._on_import_card_to_library(s),
            )
        ]

    def card_actions():
        actions = list(extra_card_actions)
        if can_set_profile_inclusion(summary):
            included = profile_weight(summary) > 0
            actions.append(
                ContextMenuAction(
                    t("library.profile.include"),
                    icon=PIcons.CHECK_CIRCLE if included else PIcons.CIRCLE,
                    on_click=lambda: toggle_profile_inclusion(summary),
                )
            )
        if is_local_item or is_manifest_item:
            managed_paths = _managed_paths_for_card(
                view,
                summary,
                is_local_item=is_local_item,
                is_manifest_item=is_manifest_item,
            )
            if managed_paths:
                actions.append(
                    ContextMenuAction(
                        t("downloads.delete.action_many", n=len(managed_paths)),
                        icon=PIcons.TRASH,
                        danger=True,
                        on_click=lambda paths=managed_paths: _confirm_delete_card_downloads(view, paths),
                        divider_before=bool(actions),
                    )
                )
        return actions

    card = PlaylistCard(
        summary,
        state=state,
        on_tap=view._on_open_playlist,
        on_toggle_favorite=view._on_toggle_favorite_playlist,
        on_toggle_pin=view._on_toggle_pin_playlist,
        is_pinned=is_pinned,
        on_add_songs=(view._open_add_songs_dialog if can_add else None),
        on_load_in_gestion=(view._on_send_card_to_gestion if view._on_open_gestion is not None else None),
        on_remove=(view._confirm_delete_playlist if can_delete else None),
        is_favorite=is_fav,
        subtitle_line2=subtitle_line2,
        extra_actions=card_actions,
        card_width=resolved_w,
        compact_footer=compact_footer,
        touch_menu=compact_footer,
    )
    overlays: list[ft.Control] = []

    if badge_text:
        overlays.append(
            ft.Container(
                content=ft.Text(
                    badge_text,
                    size=FS_META,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE_BOLD,
                ),
                bgcolor=badge_bgcolor,
                border=ft.Border.all(0.8, badge_border),
                padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                border_radius=RADIUS_SM,
                left=14,
                top=14,
            )
        )

    if on_save_manifest is not None:
        overlays.append(
            ft.Container(
                content=app_icon_button(
                    PIcons.FLOPPY_DISK,
                    size=14,
                    width=26,
                    height=26,
                    bgcolor=BG_PANEL,
                    hover_bgcolor=BG_HOVER,
                    border=ft.Border.all(0.8, BORDER_MUTED),
                    hover_border=ft.Border.all(0.8, ACCENT),
                    border_radius=RADIUS_PILL,
                    icon_color=TEXT_MUTED,
                    hover_color_icon=ACCENT,
                    tooltip=t("library.card.import_tooltip"),
                    on_click=on_save_manifest,
                ),
                left=14,
                top=14,
            )
        )

    if on_remove_manifest is not None:
        overlays.append(
            ft.Container(
                content=app_icon_button(
                    PIcons.TRASH,
                    size=14,
                    width=26,
                    height=26,
                    bgcolor=BG_PANEL,
                    hover_bgcolor=BG_HOVER,
                    border=ft.Border.all(0.8, BORDER_MUTED),
                    hover_border=ft.Border.all(0.8, ERROR_COL),
                    border_radius=RADIUS_PILL,
                    icon_color=TEXT_MUTED,
                    hover_color_icon=ERROR_COL,
                    tooltip=t("library.card.remove_tooltip"),
                    on_click=on_remove_manifest,
                ),
                right=14,
                top=14,
            )
        )

    content: ft.Control = ft.Stack(controls=[card, *overlays]) if overlays else card
    wrapped = ft.Container(
        width=resolved_w,
        alignment=ft.Alignment.TOP_LEFT,
        content=content,
    )
    if cache_key not in view._card_cache:
        while len(view._card_cache) >= 256:
            view._card_cache.pop(next(iter(view._card_cache)))
    view._card_cache[cache_key] = (card_sig, wrapped)
    return wrapped


def _render_grid(view) -> None:
    stored_sort = _sort_mode_from_settings()
    if stored_sort != view._sort_mode:
        view._sort_mode = stored_sort
        view._sync_filter_btn_label()
    view._grid_card_w = view._card_width()
    # rebuild grid for selected platform
    plat = view._platform or HOME_TAB_KEY
    if getattr(view, "_edit_home_menu_btn", None) is not None:
        view._edit_home_menu_btn.visible = plat == HOME_TAB_KEY
    if getattr(view, "_catalog_pane", None) is not None and plat not in CATALOG_TAB_KIND:
        view._catalog_pane.visible = False
    if plat == HOME_TAB_KEY:
        view._last_remote_sig = None
        view._refresh_home()
        return
    view._last_home_sig = None
    if plat == ALL_PLAYLISTS_TAB_KEY:
        view._last_remote_sig = None
        view._refresh_all_playlists()
        return
    if plat in CATALOG_TAB_KIND:
        view._last_remote_sig = None
        view._refresh_catalog(plat)
        return
    view._lib_bar.visible = True
    if getattr(view, "_sort_btn", None) is not None:
        view._sort_btn.visible = True
    if plat == LOCAL_LIBRARY_LABEL:
        view._last_remote_sig = None
        view._refresh_local()
        return
    view._rebuild_platform_selector()
    view._add_folder_btn.visible = False
    view._import_manifest_btn.visible = False
    view._local_seg.visible = False
    view._local_legend.visible = False
    for btn in view._filter_chip_btns.values():
        btn.visible = True
    if "today" in view._filter_chip_btns:
        view._filter_chip_btns["today"].visible = True
    view._empty_title.value = t("library.empty.title")
    view._empty_sub.value = t("library.empty.subtitle")
    snap = view.library_state.get_snapshot(plat)
    state = snap.state
    # status
    if state == LibraryLoadState.LOADING:
        view._loading_bar.value = None
        view._loading_bar.visible = True
        view._status_text.value = t("library.status.syncing")
    elif state == LibraryLoadState.STALE:
        view._loading_bar.value = 0
        view._loading_bar.visible = False
        view._status_text.value = (
            t("library.status.stale_error", error=snap.error[:80])
            if snap.error
            else t("library.status.stale")
        )
    elif state == LibraryLoadState.ERROR:
        view._loading_bar.value = 0
        view._loading_bar.visible = False
        view._status_text.value = snap.error[:120] if snap.error else t("library.status.error")
    elif state == LibraryLoadState.READY:
        view._loading_bar.value = 0
        view._loading_bar.visible = False
        count_txt = tn("library.status.playlists_one", "library.status.playlists_other", len(snap.items))
        view._status_text.value = f"{count_txt} · {snap.synced_at[:10] if snap.synced_at else ''}"
    else:
        view._loading_bar.value = 0
        view._loading_bar.visible = False
        view._status_text.value = ""
    if getattr(view, "_status_row", None) is not None:
        view._status_row.visible = bool(str(view._status_text.value or "").strip())

    filtered = view._filter_and_sort_items(snap.items, is_local=False)
    view._result_count_text.value = tn(
        "library.results.one", "library.results.other", len(filtered)
    )
    from services import favorites_store

    fav_keys = favorites_store.favorite_playlist_keys()
    can_save = hasattr(view.library_state, "import_summary_as_manifest")
    list_key = (plat, view._search_query, tuple(sorted(view._active_filters)), view._sort_mode)
    remote_sig = (
        plat,
        view._card_width(),
        # Solo estos dos estados se ven en la tarjeta.
        state if state in (LibraryLoadState.STALE, LibraryLoadState.ERROR) else None,
        view._search_query,
        tuple(sorted(view._active_filters)),
        view._sort_mode,
        tuple(view._recent_opened_ids),
        tuple(sorted(fav_keys)),
        tuple(
            (s.platform, s.id, s.name, s.track_count, tuple(s.cover_urls or ()), s.account_ref, str(s.synced_at or "")[:10])
            for s in filtered
        ),
    )
    if getattr(view, "_last_remote_sig", None) == remote_sig and view._grid.controls:
        has_source_items = bool(snap.items)
        show_empty = not has_source_items and state != LibraryLoadState.LOADING
        show_filter_empty = has_source_items and not filtered and state != LibraryLoadState.LOADING
        view._grid.visible = not show_empty and not show_filter_empty
        view._empty.visible = show_empty
        view._filter_empty.visible = show_filter_empty
        return
    view._last_remote_sig = remote_sig
    _fill_grid(
        view,
        view._grid_row,
        filtered,
        lambda summ: view._wrap_card(
            summ,
            state,
            subtitle_line2="",
            on_save_manifest=(lambda _e, s=summ: view._save_remote_as_manifest(s)) if can_save else None,
            fav_keys=fav_keys,
        ),
        list_key,
    )

    sections: list[ft.Control] = []
    if (
        view._recent_opened_ids
        and not view._search_query.strip()
        and not view._active_filters
        and view._sort_mode == 0
    ):
        by_id = {(s.platform, s.id): s for s in snap.items}
        recents = [by_id[k] for k in view._recent_opened_ids if k in by_id]
        if recents:
            sections.append(section_label(t("library.section.recents")))
            sections.append(
                ft.Row(
                    controls=[
                        view._wrap_card(
                            summ,
                            state,
                            subtitle_line2="",
                            on_save_manifest=(lambda _e, s=summ: view._save_remote_as_manifest(s)) if can_save else None,
                            fav_keys=fav_keys,
                            cache_scope="remote_recent",
                        )
                        for summ in recents
                    ],
                    scroll=ft.ScrollMode.AUTO,
                    spacing=SPACE_3,
                )
            )
            sections.append(section_label(t("library.section.all_playlists")))
    sections.append(view._grid_row)
    view._grid.controls = sections

    has_source_items = bool(snap.items)
    show_empty = not has_source_items and state != LibraryLoadState.LOADING
    show_filter_empty = has_source_items and not filtered and state != LibraryLoadState.LOADING
    view._grid.visible = not show_empty and not show_filter_empty
    view._empty.visible = show_empty
    view._filter_empty.visible = show_filter_empty
