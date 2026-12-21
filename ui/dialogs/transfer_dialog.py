"""ui/dialogs/transfer_dialog.py — Diálogo unificado de transferencia y ejecución."""

from __future__ import annotations

import asyncio
from collections import Counter

import flet as ft

from core.config import EXPORT_DEST_LABEL
from core.i18n import t
from core.state import AppState
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_segmented_toggle,
    app_text_field,
    kicker,
    organize_dropdown,
    safe_update,
)
from ui.dialogs.transfer_helpers import (
    add_tracks_to_existing_destination,
    ensure_synced_for_host,
    get_synced_playlists_for,
    make_preflight_status_row,
    resolve_tracks_for_destination,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    ACCENT,
    DECOR_LINE,
    FS_META,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


async def execute_new_playlist_transfer(
    host,
    *,
    dest: str,
    title: str,
    description: str,
    delete_original: bool,
    has_divisions: bool,
    per_div_dests: dict[str, str] | None = None,
) -> None:
    """Ejecuta la creación de una o varias playlists según divisiones activas."""
    s = host.state
    source, source_id = s.source, s.playlist_id
    original_order = [(track.platform, track.id) for track in s.source_tracks]
    original_tracks = Counter(original_order)
    if has_divisions:
        sel_divs = (
            s.active_segment_keys
            if s.active_segment_keys is not None
            else set(s.segments.keys())
        )
        overrides = per_div_dests or {}
        successes = 0
        planned = 0
        covered = Counter()
        seg_keys = list(s.segments.keys())
        for div in sorted(sel_divs, key=lambda k: seg_keys.index(k) if k in s.segments else 9999):
            div_tracks = s.segments.get(div, [])
            div_selected = (
                [t for t in div_tracks if t.selected]
                if any(t.selected for t in div_tracks)
                else div_tracks
            )
            if not div_selected:
                continue
            planned += 1
            name = s.segment_name(div)
            div_dest = overrides.get(div, "Mantener")
            if not div_dest or div_dest == "Mantener":
                div_dest = dest
            try:
                resolved = await resolve_tracks_for_destination(host, div_dest, div_selected)
                if not resolved:
                    continue
                ok, msg, confirmed, _rejected = await s.create_remote_playlist(
                    div_dest,
                    f"{title} — {name}",
                    [track.id for track in resolved],
                    description,
                )
                if ok:
                    if confirmed == len(div_selected) == len(resolved) and not _rejected:
                        successes += 1
                        covered.update((track.platform, track.id) for track in div_selected)
                    s.log(t("dialogs.transfer.log_division_success", division=name, destination=div_dest, count=confirmed))
                else:
                    s.log(t("dialogs.transfer.log_division_failed", division=name, error=msg))
            except Exception as exc:  # pylint: disable=broad-exception-caught
                s.log(t("dialogs.transfer.log_division_exception", division=name, error=exc))
        host._snack(
            t("dialogs.transfer.divisions_transferred", ok=successes, total=len(sel_divs))
        )
        if overrides:
            s.division_destinations.update(overrides)
        replacement_confirmed = bool(
            planned and successes == planned and original_tracks and covered == original_tracks
        )
    else:
        previous_report = s.last_report
        covered = Counter((track.platform, track.id) for track in s.tracks if track.selected)
        await s.transfer_playlist(
            title_override=title,
            description_override=description,
        )
        report = s.last_report
        replacement_confirmed = bool(
            report and report is not previous_report and report.status == "DONE" and report.playlist_id
            and not report.verification_pending and not report.missing
            and report.confirmed == report.detected
            and original_tracks and covered == original_tracks
        )

    if delete_original and source_id and source not in AppState.LOCAL_SOURCES:
        if replacement_confirmed:
            try:
                _, current = await s.service.fetch_playlist(source, source_id, use_cache=False)
                replacement_confirmed = [(tr.platform, tr.id) for tr in current] == original_order
            except Exception:
                replacement_confirmed = False
        if not replacement_confirmed:
            host._snack(t("dialogs.transfer.original_kept_unconfirmed"), error=True)
            return
        try:
            ok, msg = await s.delete_remote_playlist(source, source_id)
            if ok:
                host._snack(t("dialogs.transfer.original_deleted", source=source))
                s.log(f"[INFO] Original {source_id} eliminada tras reemplazo")
            else:
                host._snack(t("dialogs.transfer.original_delete_failed", error=msg), error=True)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            host._snack(t("dialogs.transfer.original_delete_error", error=exc), error=True)


async def open_transfer_dialog(host, *, has_divisions: bool = False) -> None:
    """Diálogo de ejecución de transferencia: destino, playlist existente o nueva y preflight."""
    s = host.state
    has_transform = bool(
        s.segments
        or getattr(s, "show_dual", False)
        or (getattr(s, "source_tracks", None) and s.tracks != s.source_tracks)
    )
    is_local_or_merged = (
        s.source in AppState.LOCAL_SOURCES
        or str(getattr(s, "playlist_id", "")).startswith(("local_", "merged_"))
    )
    default_dest = (
        s.destination
        if s.destination in (*AppState.PLATFORMS, EXPORT_DEST_LABEL)
        else AppState.PLATFORMS[0]
    )
    if default_dest == s.source and not has_transform and not is_local_or_merged:
        other = [p for p in AppState.PLATFORMS if p != s.source]
        if other:
            default_dest = other[0]

    dest_opts = [*AppState.PLATFORMS, EXPORT_DEST_LABEL]
    mode_state = {"mode": "new"}  # "new" | "existing"
    per_div_override: dict[str, str] = {}

    title_field = app_text_field(
        value=s.playlist_name,
        hint_text=t("dialogs.transfer.title_hint"),
        label=t("dialogs.transfer.title_label"),
        autofocus=True,
    )
    desc_field = app_text_field(
        value=s.playlist_description,
        hint_text=t("dialogs.transfer.desc_hint"),
        label=t("dialogs.transfer.desc_label"),
        multiline=True,
        min_lines=2,
        max_lines=3,
    )
    src_requires_auth = (
        s.source not in AppState.LOCAL_SOURCES
        and s.auth_session_ok.get(s.source) is True
    )
    delete_chk = ft.Checkbox(
        label=(
            t("dialogs.transfer.delete_original_auth")
            if src_requires_auth
            else t("dialogs.transfer.delete_original_local")
        ),
        value=False,
        disabled=not src_requires_auth,
        fill_color={ft.ControlState.SELECTED: ACCENT},
        check_color=TEXT_PRIMARY,
        label_style=ft.TextStyle(color=TEXT_MUTED, size=11, font_family=FONT_TEXT),
        border_side=ft.BorderSide(1.2, DECOR_LINE),
    )
    existing_dd = organize_dropdown(
        [],
        "",
        t("dialogs.transfer.existing_playlist_label"),
        width=None,
    )
    existing_dd.expand = True
    existing_help = ft.Text(
        "",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
        visible=False,
    )
    new_box = ft.Column(
        [title_field, desc_field, delete_chk],
        spacing=SPACE_2,
        tight=True,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )
    existing_box = ft.Column(
        [ft.Row([existing_dd]), existing_help],
        spacing=SPACE_2,
        tight=True,
        visible=False,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )

    confirm_btn = _primary_btn(
        t("dialogs.transfer.transfer_btn"),
        PIcons.ARROWS_LEFT_RIGHT,
        lambda _: None,
        height=36,
    )

    def _on_preflight_status(ok: bool | None) -> None:
        confirm_btn.disabled = ok is False
        safe_update(confirm_btn)

    preflight_banner, preflight_state, run_preflight = make_preflight_status_row(
        host,
        on_status_change=_on_preflight_status,
    )

    def _refresh_existing_options(dest: str) -> None:
        items = get_synced_playlists_for(host, dest)
        existing_dd.options = [
            ft.dropdown.Option(key=str(p.id), text=f"{p.name or p.id} ({p.track_count})")
            for p in items
        ]
        existing_dd.value = str(items[0].id) if items else ""
        existing_help.visible = not items
        if not items:
            existing_help.value = t("dialogs.transfer.no_synced_playlists", dest=dest)

    def _sync_mode_visibility(dest: str) -> None:
        is_export = dest == EXPORT_DEST_LABEL
        is_existing = mode_state["mode"] == "existing" and not is_export
        mode_row.visible = not is_export and not has_divisions
        new_box.visible = not is_export and not is_existing
        existing_box.visible = is_existing
        if is_export:
            confirm_btn.disabled = False
        safe_update(mode_row)
        safe_update(new_box)
        safe_update(existing_box)
        safe_update(confirm_btn)

    async def _ensure_existing(dest: str) -> None:
        """Sincroniza el destino bajo demanda y repuebla el selector."""
        if get_synced_playlists_for(host, dest):
            return
        existing_help.visible = True
        existing_help.value = t("dialogs.transfer.syncing_playlists", dest=dest)
        safe_update(existing_help)
        await ensure_synced_for_host(host, dest)
        if str(dest_dd.value or default_dest) != dest:
            return
        _refresh_existing_options(dest)
        safe_update(existing_box)

    def _on_dest_select(e) -> None:
        dest = str(e.control.value or default_dest)
        _refresh_existing_options(dest)
        _sync_mode_visibility(dest)
        asyncio.create_task(run_preflight(dest))
        if mode_state["mode"] == "existing":
            asyncio.create_task(_ensure_existing(dest))

    dest_dd = organize_dropdown(
        [
            (p, t("dialogs.transfer.dest_export_local") if p == EXPORT_DEST_LABEL else p)
            for p in dest_opts
        ],
        default_dest,
        t("dialogs.transfer.dest_platform_label"),
        width=None,
        on_select=_on_dest_select,
    )
    dest_dd.expand = True

    def _on_mode_change(e) -> None:
        try:
            val = (
                list(e.control.selected)[0]
                if hasattr(e.control, "selected") and e.control.selected
                else e.control.value
            )
        except Exception:
            val = getattr(e.control, "value", "new")
        if val in ("new", "existing"):
            mode_state["mode"] = val
        dest_now = str(dest_dd.value or default_dest)
        _sync_mode_visibility(dest_now)
        if mode_state["mode"] == "existing":
            asyncio.create_task(_ensure_existing(dest_now))

    try:
        mode_seg: ft.Control = app_segmented_toggle(
            [("new", t("dialogs.transfer.mode_new")), ("existing", t("dialogs.transfer.mode_existing"))],
            "new",
            on_change=_on_mode_change,
            height=34,
        )
    except Exception:
        mode_seg = organize_dropdown(
            [("new", t("dialogs.transfer.mode_new")), ("existing", t("dialogs.transfer.mode_existing"))],
            "new",
            t("dialogs.transfer.mode_dropdown_label"),
            width=220,
            on_select=_on_mode_change,
        )

    mode_row = ft.Row(
        [ft.Text(t("dialogs.transfer.mode_label"), size=11, color=TEXT_MUTED, font_family=FONT_HEADLINE), mode_seg],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        visible=not has_divisions,
    )

    dlg_ref: dict = {}

    async def _confirm_transfer(_e=None) -> None:
        dest = str(dest_dd.value or default_dest)
        if dest == EXPORT_DEST_LABEL:
            host._close_dlg(dlg_ref["dlg"])
            s.set_destination(dest)
            await host._open_export_dialog()
            return
        if preflight_state["ok"] is None:
            ok = await run_preflight(dest)
        else:
            ok = bool(preflight_state["ok"])
        if not ok:
            host._snack(
                t("dialogs.transfer.invalid_session", dest=dest),
                error=True,
            )
            return

        mode = "new" if has_divisions else mode_state["mode"]
        if mode == "existing":
            target_pid = str(existing_dd.value or "").strip()
            if not target_pid:
                await _ensure_existing(dest)
                target_pid = str(existing_dd.value or "").strip()
            if not target_pid:
                host._snack(
                    t("dialogs.transfer.pick_synced_or_new", dest=dest),
                    error=True,
                )
                return
            items = get_synced_playlists_for(host, dest)
            match = next((p for p in items if str(p.id) == target_pid), None)
            target_name = str(getattr(match, "name", "") or target_pid)
            selected_tracks = [t for t in s.tracks if t.selected]
            host._close_dlg(dlg_ref["dlg"])
            s.set_destination(dest)
            await add_tracks_to_existing_destination(
                host, dest, target_pid, target_name, selected_tracks
            )
            return

        if s.source == dest and not has_transform and not is_local_or_merged:
            host._snack(
                t("dialogs.transfer.same_source_dest"),
                error=True,
            )
            return
        clean_title = (title_field.value or "").strip()
        if not clean_title:
            host._snack(t("dialogs.transfer.empty_title"), error=True)
            return
        clean_desc = (desc_field.value or "").strip()
        delete_orig = bool(delete_chk.value) and src_requires_auth
        host._close_dlg(dlg_ref["dlg"])
        s.set_destination(dest)
        await execute_new_playlist_transfer(
            host,
            dest=dest,
            title=clean_title,
            description=clean_desc,
            delete_original=delete_orig,
            has_divisions=has_divisions,
            per_div_dests=per_div_override,
        )

    def _launch_confirm(e=None) -> None:
        if hasattr(host.page, "run_task"):
            host.page.run_task(_confirm_transfer, e)
        else:
            asyncio.create_task(_confirm_transfer(e))

    confirm_btn.on_click = _launch_confirm

    _refresh_existing_options(default_dest)
    _sync_mode_visibility(default_dest)

    dlg = app_dialog(
        t("dialogs.transfer.title"),
        ft.Column(
            [
                kicker(t("dialogs.transfer.kicker_dest_session")),
                ft.Row([dest_dd]),
                preflight_banner,
                mode_row,
                new_box,
                existing_box,
            ],
            spacing=SPACE_3,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        [
            _ghost_btn(t("dialogs.common.cancel"), None, lambda _: host._close_dlg(dlg), height=36),
            confirm_btn,
        ],
        width=480,
        icon=PIcons.ARROWS_LEFT_RIGHT,
        scrollable=True,
        page=host.page,
    )
    dlg_ref["dlg"] = dlg
    show_dialog(host.page, dlg)
    asyncio.create_task(run_preflight(default_dest))


__all__ = ["execute_new_playlist_transfer", "open_transfer_dialog"]
