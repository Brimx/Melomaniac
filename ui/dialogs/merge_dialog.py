"""ui/dialogs/merge_dialog.py — Diálogo de fusión de playlists locales y remotas."""

from __future__ import annotations

import asyncio
from functools import partial

import flet as ft

from core.i18n import t, tn
from core.models import Track
from core.state import AppState
from engine.parsers import build_local_tracks, parse_local_playlist_with_paths, read_playlist_text
from services.local_index import scan_folder_async
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    app_text_field,
    debounce,
    limit_label,
    paper_shadow,
    safe_update,
    set_button_text,
)
from ui.dialogs.transfer_helpers import get_synced_playlists_for
from ui.theme.fonts import FONT_TEXT, mono_family
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    ACCENT,
    BORDER_LIGHT,
    CHIP_BG,
    DIALOG_OPTION_LIMIT,
    FS_META,
    RADIUS_SHARP,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def open_merge_dialog(host) -> None:
    """Diálogo de fusión de playlists locales/remotas con deduplicación (2.2)."""
    sources: list[dict] = []
    if host.state.tracks:
        sources.append(
            {
                "kind": "current",
                "label": t("dialogs.merge.source_current", name=host.state.playlist_name, count=len(host.state.tracks)),
                "platform": host.state.source,
                "tracks": list(host.state.tracks),
                "selected": True,
            }
        )
    lib = getattr(host, "library_state", None)
    if lib is not None:
        for plat in AppState.PLATFORMS:
            for p in get_synced_playlists_for(host, plat):
                sources.append(
                    {
                        "kind": "remote",
                        "label": f"{p.name or p.id} · {plat} ({p.track_count})",
                        "platform": plat,
                        "playlist_id": str(p.id),
                        "selected": False,
                    }
                )
        try:
            local_items = list(lib.local_summaries() or [])
        except Exception:
            local_items = []
        for p in local_items:
            sources.append(
                {
                    "kind": "local_summary",
                    "label": t("dialogs.merge.source_local", name=p.name or p.id, count=p.track_count),
                    "summary_id": str(p.id),
                    "selected": False,
                }
            )

    default_merged_name = t("dialogs.merge.default_name")
    name_field = app_text_field(
        value=default_merged_name,
        label=t("dialogs.merge.name_label"),
        hint_text=t("dialogs.merge.name_hint"),
    )
    filter_field = app_text_field(
        hint_text=t("dialogs.merge.filter_hint"),
        prefix_icon=PIcons.MAGNIFYING_GLASS,
        height=36,
        expand=True,
    )
    limit_txt = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
    lv = ft.ListView(spacing=SPACE_1, height=230)
    status = app_text("", size=FS_META, color=TEXT_MUTED, visible=False)
    dedup_chk = ft.Checkbox(
        value=True,
        fill_color={ft.ControlState.SELECTED: ACCENT},
        check_color=TEXT_PRIMARY,
    )
    def _toggle_dedup(_e=None) -> None:
        dedup_chk.value = not bool(dedup_chk.value)
        safe_update(dedup_chk)

    dedup_row = ft.Container(
        ink=True,
        on_click=_toggle_dedup,
        content=ft.Row(
            controls=[
                dedup_chk,
                app_text(
                    t("dialogs.merge.dedup_label"),
                    size=12,
                    color=TEXT_PRIMARY,
                    font_family=FONT_TEXT,
                    expand=True,
                ),
            ],
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )
    busy = False
    closed = False
    resolved: dict[int, list[Track]] = {}

    def _clear_resolution() -> None:
        resolved.clear()
        status.visible = False
        partial_btn.visible = False
        set_button_text(merge_btn, t("dialogs.merge.merge_btn"))
        safe_update(dlg)

    async def _select_source(e, item: dict) -> None:
        if not busy and not closed and dlg.open:
            item["selected"] = bool(e.control.value)
            _clear_resolution()

    def _rebuild_list(query: str = "") -> None:
        q = (query or "").strip().lower()
        matched = [it for it in sources if not q or q in it["label"].lower()]
        shown = matched[:DIALOG_OPTION_LIMIT]
        limit_txt.value = limit_label(len(shown), len(matched))
        lv.controls = [
            ft.Checkbox(
                label=it["label"],
                value=bool(it["selected"]),
                fill_color={ft.ControlState.SELECTED: ACCENT},
                check_color=TEXT_PRIMARY,
                label_style=ft.TextStyle(color=TEXT_PRIMARY, size=12, font_family=FONT_TEXT),
                on_change=partial(_select_source, item=it),
            )
            for it in shown
        ]
        if not shown:
            lv.controls = [
                ft.Text(
                    t("dialogs.merge.no_sources"),
                    size=11,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                )
            ]
        safe_update(limit_txt)
        safe_update(lv)

    filter_field.on_change = lambda e: debounce(
        ("merge_filter", id(host)),
        lambda: _rebuild_list(e.control.value or ""),
    )

    async def _add_local_file(_e) -> None:
        if busy or closed or not dlg.open:
            return
        try:
            files = await host._file_picker.pick_files(
                dialog_title=t("dialogs.merge.pick_file_title"),
                allowed_extensions=["txt", "csv", "m3u", "m3u8", "pls", "wpl", "xspf", "xml"],
            )
        except Exception:
            files = None
        if not files or busy or closed or not dlg.open:
            return
        f = files[0]
        order = host.state.local_parse_order

        def _read_local_file() -> list[Track]:
            text = read_playlist_text(f.path)
            pairs = parse_local_playlist_with_paths(
                text, filename=f.path, order=order
            )
            return build_local_tracks(pairs)

        _set_busy(True)
        try:
            tracks = await asyncio.to_thread(_read_local_file)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            host._snack(t("dialogs.merge.read_error", name=f.name, error=exc), error=True)
            return
        finally:
            if not closed and dlg.open:
                _set_busy(False)
        if closed or not dlg.open:
            return
        if not tracks:
            host._snack(t("dialogs.merge.no_tracks_in_file", name=f.name), error=True)
            return
        sources.append(
            {
                "kind": "current",
                "label": t("dialogs.merge.source_file", name=f.name, count=len(tracks)),
                "tracks": tracks,
                "selected": True,
            }
        )
        _rebuild_list(filter_field.value or "")
        _clear_resolution()

    async def _on_dismiss(_e=None) -> None:
        nonlocal closed
        closed = True

    async def _cancel(_e=None) -> None:
        await _on_dismiss()
        host._close_dlg(dlg)

    def _set_busy(value: bool) -> None:
        nonlocal busy
        busy = value
        merge_btn.disabled = partial_btn.disabled = add_file_btn.disabled = lv.disabled = value
        safe_update(dlg)

    def _commit_merge(track_lists: list[list[Track]]) -> None:
        nonlocal closed
        try:
            merged = host.state.merge_sources(
                track_lists,
                name=(name_field.value or "").strip() or default_merged_name,
                deduplicate=bool(dedup_chk.value),
            )
            covers = getattr(host, "import_covers", None)
            if covers is not None and merged:
                covers.start_for_loaded(host.state, merged)  # solo pistas de texto
            if not merged:
                host._snack(t("dialogs.transfer_helpers.transfer_busy"), error=True)
                return
            closed = True
            host._close_dlg(dlg)
            if dedup_chk.value:
                msg = tn(
                    "dialogs.merge.done_dedup.one",
                    "dialogs.merge.done_dedup.other",
                    len(merged),
                    total=sum(map(len, track_lists)),
                )
            else:
                msg = tn("dialogs.merge.done_raw.one", "dialogs.merge.done_raw.other", len(merged))
            host._snack(msg)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            host._snack(t("dialogs.merge.merge_error", error=exc), error=True)

    async def _continue_partial(_e=None) -> None:
        if not closed and dlg.open and not busy and partial_btn.visible:
            _commit_merge([resolved[id(item)] for item in sources if id(item) in resolved])

    async def _execute_merge(_e=None) -> None:
        if busy or closed or not dlg.open:
            return
        picked = [it for it in sources if it.get("selected")]
        if len(picked) < 2:
            host._snack(t("dialogs.merge.min_sources_pick"), error=True)
            return
        status.value = t("dialogs.merge.loading_sources")
        status.visible = True
        partial_btn.visible = False
        _set_busy(True)
        service = getattr(host.state, "service", None)
        try:
            for it in picked:
                key = id(it)
                if key in resolved:
                    continue
                tracks = []
                try:
                    if it["kind"] == "current":
                        tracks = it["tracks"]
                    elif it["kind"] == "remote" and hasattr(service, "fetch_playlist"):
                        _meta, tracks = await service.fetch_playlist(it["platform"], it["playlist_id"], None)
                    elif it["kind"] == "local_summary" and lib is not None:
                        sid = it["summary_id"]
                        manifest = await asyncio.to_thread(lib.load_local_manifest, sid)
                        tracks = getattr(manifest, "tracks", None) or await scan_folder_async(sid)
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    host.state.log(f"[WARN] Error cargando '{it['label']}': {exc}")
                if closed or not dlg.open:
                    return
                if tracks:
                    resolved[key] = list(tracks)

            missing = [it["label"] for it in picked if id(it) not in resolved]
            if not missing:
                status.visible = False
                _commit_merge([resolved[id(it)] for it in picked])
                return

            status.value = t("dialogs.merge.sources_unavailable", sources=", ".join(missing))
            if len(resolved) < 2:
                status.value += "\n" + t("dialogs.merge.min_sources_loaded")
            else:
                set_button_text(partial_btn, t("dialogs.merge.partial_btn", loaded=len(resolved), total=len(picked)))
                partial_btn.visible = True
            set_button_text(merge_btn, t("dialogs.merge.retry_btn"))
        finally:
            if not closed and dlg.open:
                _set_busy(False)

    _rebuild_list("")
    action_height = 36
    add_file_btn = _ghost_btn(t("dialogs.merge.add_file_btn"), PIcons.FOLDER_OPEN, _add_local_file, height=action_height)
    merge_btn = _primary_btn(t("dialogs.merge.merge_btn"), PIcons.QUEUE, _execute_merge, height=action_height)
    partial_btn = _ghost_btn("", None, _continue_partial, height=action_height)
    partial_btn.visible = False

    dlg = app_dialog(
        t("dialogs.merge.title"),
        ft.Column(
            [
                name_field,
                ft.Row(
                    [filter_field, add_file_btn],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                limit_txt,
                ft.Container(
                    content=lv,
                    bgcolor=CHIP_BG,
                    border=ft.Border.all(1, BORDER_LIGHT),
                    border_radius=RADIUS_SHARP,
                    shadow=paper_shadow(),
                    padding=ft.Padding.all(SPACE_2),
                ),
                dedup_row,
                status,
            ],
            spacing=SPACE_3,
            tight=True,
        ),
        [
            _ghost_btn(t("dialogs.common.cancel"), None, _cancel, height=action_height),
            merge_btn,
            partial_btn,
        ],
        width=540,
        icon=PIcons.QUEUE,
        scrollable=True,
    )
    dlg.on_dismiss = _on_dismiss
    show_dialog(host.page, dlg)


__all__ = ["open_merge_dialog"]
