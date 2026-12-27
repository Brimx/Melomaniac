"""ui/views/playlist_detail_selection.py — Selección múltiple, filtro y acciones por lote del detalle de playlist."""

from __future__ import annotations

import asyncio
import os

import flet as ft

from core.i18n import t, tn
from core.models import Track, TransferState
from core.playback import is_streamable_track
from services import settings_store
from ui.components.song_row import ITEM_H
from ui.components.widgets import _ghost_btn, notify, safe_update
from ui.theme.icons import PIcons, set_icon_button_state
from ui.theme.tokens import ACCENT, ACCENT_HALO, BG_PANEL, BORDER_MUTED, TEXT_MUTED

_INITIAL_ROW_BATCH = 40
_ROW_CHUNK_SIZE = 40
_DESKTOP_ROW_PAGE_SIZE = 80
_SCROLL_LOAD_THRESHOLD_PX = ITEM_H * 6


def _reset_selection_state(view) -> None:
    view._selection_mode = False
    view._selected_ids.clear()
    view._row_checkboxes.clear()
    view._row_containers.clear()
    view._action_containers.clear()
    view._downloading_track_ids.clear()
    if hasattr(view, "_batch_bar"):
        view._batch_bar.visible = False
    if hasattr(view, "_select_all_chk"):
        view._select_all_chk.value = False
    if hasattr(view, "_select_mode_btn"):
        view._select_mode_btn.disabled = True
    view._sync_selection_ui(notify_ui=False)


def set_selection_mode(view, enabled: bool) -> None:
    """Activa o desactiva el modo de selección múltiple."""
    target = bool(enabled) and bool(view._tracks)
    view._selection_mode = target
    if not target:
        view._selected_ids.clear()
    native_list = getattr(view, "_native_list", None)
    if native_list is not None:
        from ui.views import playlist_detail_native

        playlist_detail_native.sync_native_state(view, update_ui=False)
    elif getattr(view, "_compact_view", False) and not getattr(view, "_loading", False):
        prev_rendered = max(
            _INITIAL_ROW_BATCH,
            int(getattr(view, "_paged_rendered", _INITIAL_ROW_BATCH) or _INITIAL_ROW_BATCH),
        )
        _render_visible_tracks(view, update_ui=False, initial_limit=prev_rendered)
    else:
        for tid, chk in view._row_checkboxes.items():
            is_sel = tid in view._selected_ids if target else False
            chk.visible = target
            chk.value = is_sel
            row = view._row_containers.get(tid)
            if row is not None:
                view._apply_row_visual_state(row, selected=is_sel)
                safe_update(row)
    view._batch_bar.visible = target
    view._header_chk_spacer.visible = target
    if hasattr(view, "_select_mode_btn"):
        set_icon_button_state(
            view._select_mode_btn,
            color=ACCENT if target else TEXT_MUTED,
            fill=target,
        )
        view._select_mode_btn.bgcolor = ACCENT_HALO if target else BG_PANEL
        view._select_mode_btn.border = ft.Border.all(1, ACCENT if target else BORDER_MUTED)
        safe_update(view._select_mode_btn)
    view._sync_selection_ui(notify_ui=False)
    list_ctrl = native_list if native_list is not None else view._list_view
    for ctrl in (view._batch_bar, view._header_chk_spacer, list_ctrl):
        try:
            ctrl.update()
        except Exception:
            pass
    safe_update(view)


def toggle_track_selection(view, track: Track) -> None:
    """Alterna la selección de una pista individual."""
    tid = id(track)
    if tid in view._selected_ids:
        view._selected_ids.remove(tid)
    else:
        view._selected_ids.add(tid)
    is_sel = tid in view._selected_ids
    native_list = getattr(view, "_native_list", None)
    if native_list is not None:
        from ui.views import playlist_detail_native

        playlist_detail_native.sync_native_state(view, update_ui=True)
    else:
        chk = view._row_checkboxes.get(tid)
        if chk is not None:
            chk.value = is_sel
        row = view._row_containers.get(tid)
        if row is not None:
            view._apply_row_visual_state(row, selected=is_sel)
            try:
                row.update()
            except Exception:
                pass
    view._sync_selection_ui(notify_ui=False)
    try:
        view._batch_bar.update()
    except Exception:
        pass


def _start_selection_with(view, track: Track) -> None:
    if not view._selection_mode:
        view.set_selection_mode(True)
    if id(track) not in view._selected_ids:
        view.toggle_track_selection(track)


def _on_search_change(view, e) -> None:
    view._search_query = str(getattr(e.control, "value", "") or "")
    if not view._loading:
        if len(view._tracks) > 40:
            from ui.components.widgets import debounce

            debounce(
                f"pl_detail_search_{id(view)}",
                lambda: view._render_visible_tracks(update_ui=True) if not view._loading else None,
                0.18,
            )
        else:
            view._render_visible_tracks(update_ui=True)


def _clear_search(view) -> None:
    view._search_query = ""
    view._search_field.value = ""
    if not view._loading:
        view._render_visible_tracks(update_ui=True)
    else:
        safe_update(view._search_field)


def _page_size_for(view) -> int:
    return _INITIAL_ROW_BATCH if getattr(view, "_compact_view", False) else _DESKTOP_ROW_PAGE_SIZE


def _build_load_more_control(view, remaining: int) -> ft.Container:
    btn = _ghost_btn(
        t("player.queue.show_more", n=remaining),
        PIcons.CARET_DOWN,
        lambda _e: _append_next_page(view),
    )
    box = ft.Container(
        height=ITEM_H,
        alignment=ft.Alignment.CENTER,
        content=btn,
    )
    box._isolated = True
    return box


def _append_next_page(view) -> int:
    """Anexa el siguiente bloque de pistas bajo demanda sin saturar el puente."""
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    if getattr(view, "_unmounted", False) or getattr(view, "_loading_more_rows", False):
        return 0
    tracks = getattr(view, "_paged_tracks", None) or []
    start = int(getattr(view, "_paged_rendered", 0) or 0)
    if start >= len(tracks):
        return 0
    view._loading_more_rows = True
    try:
        step = _page_size_for(view)
        end = min(len(tracks), start + step)
        chunk = tracks[start:end]
        has_file_map = getattr(view, "_paged_has_file", None) or getattr(view, "_has_file_by_id", {})
        footer = getattr(view, "_load_more_ctrl", None)
        controls = view._list_view.controls
        if footer is not None and controls and controls[-1] is footer:
            controls.pop()
        new_rows = [
            view._build_track_row(tr, i, has_file=has_file_map.get(id(tr), False))
            for i, tr in enumerate(chunk, start + 1)
        ]
        controls.extend(new_rows)
        view._paged_rendered = end
        remaining = len(tracks) - end
        if remaining > 0:
            view._load_more_ctrl = _build_load_more_control(view, remaining)
            controls.append(view._load_more_ctrl)
        else:
            view._load_more_ctrl = None
        safe_update(view._list_view)
        return len(new_rows)
    finally:
        view._loading_more_rows = False


def _on_list_scroll(view, e) -> None:
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    sticky = getattr(view, "_sticky_bar", None)
    if sticky is not None:
        sticky.follow(e)
    if getattr(view, "_loading_more_rows", False) or getattr(view, "_loading", False):
        return
    tracks = getattr(view, "_paged_tracks", None) or []
    rendered = int(getattr(view, "_paged_rendered", 0) or 0)
    if rendered >= len(tracks):
        return
    try:
        pixels = float(getattr(e, "pixels", 0) or 0)
        max_ext = float(getattr(e, "max_scroll_extent", 0) or 0)
    except (TypeError, ValueError):
        return
    if max_ext > 0 and pixels >= max_ext - _SCROLL_LOAD_THRESHOLD_PX:
        _append_next_page(view)


def _render_visible_tracks(
    view,
    *,
    gen: int | None = None,
    update_ui: bool = True,
    initial_limit: int | None = None,
) -> None:
    del gen
    view._cancel_batch_task()
    if hasattr(view, "_reset_compact_header"):
        view._reset_compact_header()
    view._row_checkboxes.clear()
    view._row_containers.clear()
    view._action_containers.clear()
    view._paged_tracks = []
    view._paged_rendered = 0
    view._load_more_ctrl = None
    view._loading_more_rows = False
    visible = view._visible_tracks()
    has_query = bool(view._search_query.strip())
    view._search_count.value = (
        t("playlist_detail.search.count", visible=len(visible), total=len(view._tracks))
        if has_query and view._tracks
        else ""
    )
    native_list = getattr(view, "_native_list", None)
    if view._tracks and not visible and has_query:
        view._filter_empty_box.visible = True
        if native_list is not None:
            view._native_tracks = []
            native_list.header = view._detail_header
            native_list.sub_header = view._filter_empty_box
            native_list.items = []
        else:
            view._list_view.visible = True
            view._list_view.controls = [view._detail_header, view._filter_empty_box]
    elif not view._tracks:
        from ui.components.widgets import empty_state
        from ui.theme.icons import PIcons

        view._filter_empty_box.visible = False
        custom_title = getattr(view, "_empty_title", "")
        if custom_title:
            icon_glyph = PIcons.HEART
            title_txt = custom_title
            sub_txt = getattr(view, "_empty_subtitle", "")
            act_lbl = getattr(view, "_empty_action_label", "") or None
            on_act = (
                (lambda _e: view._on_empty_action())
                if callable(getattr(view, "_on_empty_action", None))
                else None
            )
        else:
            summary_id = str(getattr(getattr(view, "summary", None), "id", "") or "")
            is_local_folder = (
                bool(getattr(view, "_is_local", False))
                and not bool(getattr(view, "_is_manifest", False))
                and bool(summary_id)
                and not summary_id.startswith("__")
            )
            if is_local_folder and not os.path.isdir(summary_id):
                icon_glyph = PIcons.FOLDER
                title_txt = t("playlist_detail.empty.folder_missing_title")
                sub_txt = t("playlist_detail.empty.folder_missing_subtitle", path=summary_id)
            elif is_local_folder:
                icon_glyph = PIcons.FOLDER
                title_txt = t("playlist_detail.empty.folder_title")
                sub_txt = t("playlist_detail.empty.folder_subtitle")
            else:
                icon_glyph = PIcons.MUSIC_NOTES
                title_txt = t("playlist_detail.empty.playlist_title")
                sub_txt = t("playlist_detail.empty.playlist_subtitle")
            act_lbl = None
            on_act = None
        empty_box = ft.Container(
            padding=ft.Padding.symmetric(horizontal=16, vertical=24),
            content=empty_state(
                icon_glyph,
                title_txt,
                sub_txt,
                action_label=act_lbl,
                on_action=on_act,
            ),
        )
        if native_list is not None:
            view._native_tracks = []
            native_list.header = view._detail_header
            native_list.sub_header = empty_box
            native_list.items = []
        else:
            view._list_view.visible = True
            view._list_view.controls = [view._detail_header, empty_box]
    else:
        view._filter_empty_box.visible = False
        has_file_snapshot = dict(view._has_file_by_id)
        if native_list is not None:
            from ui.views import playlist_detail_native

            view._native_tracks = list(visible)
            view._paged_tracks = list(visible)
            view._paged_has_file = has_file_snapshot
            view._paged_rendered = len(visible)
            native_list.header = view._detail_header
            native_list.sub_header = view._tracks_header
            native_list.items = playlist_detail_native.build_native_items(
                visible,
                has_file_snapshot,
                getattr(view, "_native_thumb_map", None),
            )
            playlist_detail_native.sync_native_state(view, update_ui=False)
        else:
            view._list_view.visible = True
            page_limit = initial_limit if (initial_limit and initial_limit > 0) else _page_size_for(view)
            initial_tracks = visible[:page_limit]
            view._paged_tracks = list(visible)
            view._paged_has_file = has_file_snapshot
            view._paged_rendered = len(initial_tracks)
            controls: list[ft.Control] = [
                view._detail_header,
                view._tracks_header,
                *[
                    view._build_track_row(tr, i, has_file=has_file_snapshot.get(id(tr), False))
                    for i, tr in enumerate(initial_tracks, 1)
                ],
            ]
            remaining = len(visible) - len(initial_tracks)
            if remaining > 0:
                view._load_more_ctrl = _build_load_more_control(view, remaining)
                controls.append(view._load_more_ctrl)
            view._list_view.controls = controls
    view._sync_selection_ui(notify_ui=False)
    if update_ui:
        safe_update(view)


def select_all(view, selected: bool = True) -> None:
    """Selecciona o deselecciona las pistas visibles (o todas si no hay filtro)."""
    if selected:
        view._selected_ids.update(id(t) for t in view._visible_tracks())
    else:
        visible_ids = {id(t) for t in view._visible_tracks()}
        view._selected_ids.difference_update(visible_ids)
    native_list = getattr(view, "_native_list", None)
    if native_list is not None:
        from ui.views import playlist_detail_native

        playlist_detail_native.sync_native_state(view, update_ui=False)
    else:
        for tid, chk in view._row_checkboxes.items():
            is_sel = tid in view._selected_ids
            chk.value = is_sel
            row = view._row_containers.get(tid)
            if row is not None:
                view._apply_row_visual_state(row, selected=is_sel)
    view._sync_selection_ui(notify_ui=False)
    list_ctrl = native_list if native_list is not None else view._list_view
    for ctrl in (view._batch_bar, list_ctrl):
        try:
            ctrl.update()
        except Exception:
            pass


def _on_select_all_change(view, _e=None) -> None:
    visible = view._visible_tracks()
    if not visible:
        view._sync_selection_ui(notify_ui=True)
        return
    vis_selected = sum(1 for tr in visible if id(tr) in view._selected_ids)
    all_visible_selected = vis_selected == len(visible)
    view.select_all(not all_visible_selected)


def _sync_selection_ui(view, *, notify_ui: bool = False) -> None:
    if not hasattr(view, "_selected_count_label"):
        return
    selected = view.selected_tracks()
    count = len(selected)
    visible = view._visible_tracks()
    vis_total = len(visible)
    vis_selected = sum(1 for tr in visible if id(tr) in view._selected_ids)
    hidden_selected = max(0, count - vis_selected)

    label = tn(
        "playlist_detail.batch.selected_one",
        "playlist_detail.batch.selected_other",
        count,
    )
    if hidden_selected > 0:
        label = f"{label} {tn('playlist_detail.batch.hidden_one', 'playlist_detail.batch.hidden_other', hidden_selected)}"
    view._selected_count_label.value = label

    view._select_all_chk.disabled = vis_total == 0
    # Con tristate, Flet no envía ``False`` (valor por defecto) y el cliente pinta «parcial».
    view._select_all_chk.tristate = 0 < vis_selected < vis_total
    if vis_total == 0 or vis_selected == 0:
        view._select_all_chk.value = False
    elif vis_selected == vis_total:
        view._select_all_chk.value = True
    else:
        view._select_all_chk.value = None
    has_playable = any(
        view._has_file_by_id.get(id(t), False)
        or bool(t.source_path and os.path.isfile(t.source_path))
        for t in selected
    )
    view._batch_play_btn.disabled = not has_playable
    view._batch_queue_btn.disabled = not has_playable
    view._batch_download_btn.disabled = count == 0 or view.app_state is None
    if notify_ui:
        try:
            view.update()
        except Exception:
            pass


def _on_batch_play(view, _e=None) -> None:
    selected = view.selected_tracks()
    pb = view.player_bar
    is_pure_local = view._is_local and not view._is_manifest
    has_remote = any(
        not view._has_disk_file(t) and is_streamable_track(t)
        for t in selected
    )
    if not is_pure_local and has_remote and view._stream_enabled() and pb is not None and hasattr(pb, "play_tracks"):
        playable = [t for t in selected if view._has_disk_file(t) or is_streamable_track(t)]
        if playable:
            n = pb.play_tracks(playable, start_index=0, include_remote=True)
            if n:
                notify(view._page_ref, tn("playlist_detail.notify.playing_selected_one", "playlist_detail.notify.playing_selected_other", n))
            return
    items = [
        (t.source_path, t)
        for t in selected
        if t.source_path and os.path.isfile(t.source_path)
    ]
    if not items:
        notify(view._page_ref, t("playlist_detail.notify.selected_not_on_disk"), kind="error")
        return
    if pb is not None and hasattr(pb, "play_files"):
        pb.play_files(items, start_index=0)
        notify(view._page_ref, tn("playlist_detail.notify.playing_selected_one", "playlist_detail.notify.playing_selected_other", len(items)))
    elif pb is not None and hasattr(pb, "play_file"):
        pb.play_file(items[0][0], track=items[0][1])


def _on_batch_enqueue(view, _e=None) -> None:
    items = [
        (t.source_path, t)
        for t in view.selected_tracks()
        if t.source_path and os.path.isfile(t.source_path)
    ]
    if not items:
        notify(view._page_ref, t("playlist_detail.notify.selected_not_on_disk"), kind="error")
        return
    pb = view.player_bar
    if pb is None or not hasattr(pb, "enqueue_file"):
        return
    added = 0
    for path, tr in items:
        if pb.enqueue_file(path, track=tr, play_now=False):
            added += 1
    if added:
        notify(view._page_ref, tn("playlist_detail.notify.enqueued_count_one", "playlist_detail.notify.enqueued_count_other", added))


def _on_batch_download(view, _e=None) -> None:
    st = view.app_state
    selected = view.selected_tracks()
    if st is None or not selected:
        return
    was_running = getattr(st, "download_state", None) == TransferState.RUNNING
    pl_name, pl_plat = view._playlist_download_identity()
    view._mark_tracks_downloading(selected)
    try:
        task = st.download_tracks(
            selected,
            destination_dir=settings_store.get_download_dir(),
            playlist_name=pl_name,
            platform=pl_plat,
        )
    except Exception as exc:  # noqa: BLE001
        for tr in selected:
            view._downloading_track_ids.discard(id(tr))
        notify(view._page_ref, t("playlist_detail.notify.download_start_error", error=exc), kind="error")
        return
    if task is not None:
        view._watch_download_task(task, list(selected))
    cb = view._on_open_downloads
    msg = (
        tn("playlist_detail.notify.queued_selected_one", "playlist_detail.notify.queued_selected_other", len(selected))
        if was_running
        else tn("playlist_detail.notify.downloading_selected_one", "playlist_detail.notify.downloading_selected_other", len(selected))
    )
    notify(
        view._page_ref,
        msg,
        action=t("playlist_detail.notify.action_view") if cb else None,
        on_action=(lambda _e: cb()) if cb else None,
    )
