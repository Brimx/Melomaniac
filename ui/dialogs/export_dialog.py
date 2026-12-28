"""ui/dialogs/export_dialog.py — Diálogo de exportación local o añadir a playlist."""

from __future__ import annotations

import asyncio

import flet as ft

from core.config import EXPORT_FORMATS
from core.i18n import t, tn
from core.library_models import LibraryLoadState
from core.models import Track
from core.state import AppState
from engine.exporters import default_export_path, export_tracks, resolve_export_path
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_segmented_toggle,
    app_text_field,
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
from ui.theme.fonts import FONT_TEXT, mono_family
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    BG_INPUT,
    FS_META,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
)


async def open_export_dialog(
    host,
    *,
    initial_mode: str = "file",
    custom_tracks: list[Track] | None = None,
    playlist_name: str | None = None,
) -> None:
    """Diálogo de exportación local o inserción en una playlist destino (2.4/2.5)."""
    # Una lista de Biblioteca se exporta con su nombre, sin tocar la cargada en Gestión.
    list_name = playlist_name or host.state.playlist_name
    if custom_tracks is not None:
        src_tracks = list(custom_tracks)
    else:
        if not host.state.tracks:
            host._snack(t("dialogs.export.no_playlist"), error=True)
            return
        src_tracks = [t for t in host.state.tracks if t.selected]
        if not src_tracks:
            src_tracks = (
                list(host.state.display_tracks)
                if hasattr(host.state, "display_tracks")
                else list(host.state.tracks)
            )
    if not src_tracks:
        host._snack(t("dialogs.export.no_tracks"), error=True)
        return

    mode_state = {"mode": "playlist" if initial_mode == "playlist" else "file"}
    fmt_val = getattr(host.state, "local_export_format", "txt")
    order_val = getattr(host.state, "local_export_order", "artist-title")

    def _on_fmt_change(e) -> None:
        fmt = e.control.value
        host.state.local_export_format = fmt
        current = (path_field.value or "").strip()
        new_default = str(default_export_path(list_name, fmt))
        path_field.hint_text = new_default
        if not current or current == last_suggested[0]:
            path_field.value = new_default
        else:
            path_field.value = str(resolve_export_path(current, fmt))
        last_suggested[0] = new_default
        safe_update(path_field)

    def _on_order_change_exp(e) -> None:
        try:
            val = (
                list(e.control.selected)[0]
                if hasattr(e.control, "selected") and e.control.selected
                else e.control.value
            )
        except Exception:
            val = getattr(e.control, "value", "artist-title")
        if val in ("artist-title", "title-artist"):
            host.state.local_export_order = val

    from ui.mobile import is_compact as _is_compact_exp

    compact_exp = _is_compact_exp(host.page)
    fmt_dd = organize_dropdown(
        [(k, k.upper()) for k in EXPORT_FORMATS],
        fmt_val,
        t("dialogs.export.format_label"),
        width=None if compact_exp else 160,
        bgcolor=BG_INPUT,
        on_select=_on_fmt_change,
    )
    if compact_exp:
        fmt_dd.expand = True
    order_seg = host._make_order_segmented(order_val, on_change=_on_order_change_exp)

    default_path = str(default_export_path(list_name, fmt_val))
    last_suggested = [default_path]
    path_field = app_text_field(
        value=default_path,
        label=t("dialogs.export.dest_path_label"),
        hint_text=str(default_path),
        prefix_icon=PIcons.FOLDER,
        expand=True,
    )

    async def _pick_save(_e) -> None:
        try:
            res = await host._save_picker.save_file(
                dialog_title=t("dialogs.export.save_dialog_title"),
                file_name=path_field.value.split("/")[-1].split("\\")[-1] or "playlist.txt",
                allowed_extensions=list(EXPORT_FORMATS),
            )
            if res and getattr(res, "path", None):
                path_field.value = res.path
                safe_update(path_field)
            elif isinstance(res, str) and res:
                path_field.value = res
                safe_update(path_field)
        except Exception:
            pass

    pick_btn = _ghost_btn(
        t("dialogs.export.choose_btn"),
        PIcons.FOLDER_OPEN,
        lambda e: host.page.run_task(_pick_save, e),
        width=None if compact_exp else 110,
        height=40 if compact_exp else 46,
    )
    fmt_and_order: list[ft.Control] = (
        [
            ft.Row([fmt_dd], spacing=SPACE_2),
            order_seg,
        ]
        if compact_exp
        else [
            ft.Row(
                [fmt_dd, ft.Container(expand=True), order_seg],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ]
    )
    file_box = ft.Column(
        [
            ft.Text(
                t("dialogs.export.file_box_help"),
                size=FS_META,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            *fmt_and_order,
            ft.Row(
                [path_field, pick_btn],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ],
        spacing=SPACE_3,
        tight=True,
        visible=(mode_state["mode"] == "file"),
    )

    # Modo «Añadir a playlist»
    default_plat = (
        host.state.destination
        if host.state.destination in AppState.PLATFORMS
        else AppState.PLATFORMS[0]
    )
    target_playlist_dd = organize_dropdown(
        [],
        "",
        t("dialogs.export.dest_playlist_label"),
        width=480,
    )
    target_help = ft.Text(
        "",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
        visible=False,
    )
    new_name_field = app_text_field(
        value=list_name or t("dialogs.export.default_exported_name"),
        label=t("dialogs.export.or_create_new_label"),
        hint_text=t("dialogs.export.or_create_new_hint"),
        visible=False,
    )

    primary_btn = _primary_btn(t("dialogs.export.export_btn"), PIcons.EXPORT, lambda _: None, height=36)

    def _on_pf(ok: bool | None) -> None:
        if mode_state["mode"] == "playlist":
            primary_btn.disabled = ok is False
            safe_update(primary_btn)

    pf_banner, pf_state, run_pf = make_preflight_status_row(host, on_status_change=_on_pf)

    def _editable_target_playlists(plat: str) -> list:
        return [
            p for p in get_synced_playlists_for(host, plat)
            if not str(getattr(p, "id", "") or "").startswith("collection:")
            and getattr(p, "is_owned", None) is not False
        ]

    def _fill_target_playlists(plat: str) -> None:
        items = _editable_target_playlists(plat)
        target_playlist_dd.options = [
            ft.dropdown.Option(key=str(p.id), text=f"{p.name or p.id} ({p.track_count})")
            for p in items
        ]
        target_playlist_dd.value = str(items[0].id) if items else ""
        target_playlist_dd.visible = bool(items)
        target_help.visible = not items
        new_name_field.visible = not items
        if not items:
            target_help.value = t("dialogs.export.no_synced_playlists", plat=plat)

    async def _ensure_target_then_fill(plat: str) -> None:
        if _editable_target_playlists(plat) or get_synced_playlists_for(host, plat):
            return
        lib = getattr(host, "library_state", None)
        get_snap = getattr(lib, "get_snapshot", None) if lib is not None else None
        if callable(get_snap):
            try:
                snap = get_snap(plat)
                if getattr(snap, "state", None) == LibraryLoadState.READY:
                    return
            except Exception:
                pass
        target_help.visible = True
        target_help.value = t("dialogs.export.syncing_playlists", plat=plat)
        safe_update(target_help)
        await ensure_synced_for_host(host, plat)
        if str(getattr(target_plat_dd, "value", "") or default_plat) != plat:
            return
        _fill_target_playlists(plat)
        safe_update(playlist_box)

    def _on_plat_select(e) -> None:
        plat = str(e.control.value or default_plat)
        _fill_target_playlists(plat)
        safe_update(playlist_box)
        asyncio.create_task(run_pf(plat))
        if mode_state["mode"] == "playlist":
            asyncio.create_task(_ensure_target_then_fill(plat))

    target_plat_dd = organize_dropdown(
        [(p, p) for p in AppState.PLATFORMS],
        default_plat,
        t("dialogs.export.dest_platform_label"),
        width=480,
        on_select=_on_plat_select,
    )
    _fill_target_playlists(default_plat)

    playlist_box = ft.Column(
        [
            target_plat_dd,
            pf_banner,
            target_playlist_dd,
            target_help,
            new_name_field,
        ],
        spacing=SPACE_2,
        tight=True,
        visible=(mode_state["mode"] == "playlist"),
    )

    def _sync_exp_mode(new_mode: str) -> None:
        mode_state["mode"] = new_mode
        file_box.visible = new_mode == "file"
        playlist_box.visible = new_mode == "playlist"
        if new_mode == "playlist":
            primary_btn.disabled = pf_state["ok"] is False
            plat_now = str(target_plat_dd.value or default_plat)
            if pf_state["dest"] != plat_now:
                asyncio.create_task(run_pf(plat_now))
            asyncio.create_task(_ensure_target_then_fill(plat_now))
        else:
            primary_btn.disabled = False
        safe_update(file_box)
        safe_update(playlist_box)
        safe_update(primary_btn)

    def _on_exp_mode_change(e) -> None:
        try:
            val = (
                list(e.control.selected)[0]
                if hasattr(e.control, "selected") and e.control.selected
                else e.control.value
            )
        except Exception:
            val = getattr(e.control, "value", "file")
        if val in ("file", "playlist"):
            _sync_exp_mode(val)

    try:
        exp_mode_seg: ft.Control = app_segmented_toggle(
            [
                ("file", t("dialogs.export.mode_file")),
                ("playlist", t("dialogs.export.mode_playlist")),
            ],
            mode_state["mode"],
            on_change=_on_exp_mode_change,
            height=36,
        )
    except Exception:
        exp_mode_seg = organize_dropdown(
            [
                ("file", t("dialogs.export.mode_file")),
                ("playlist", t("dialogs.export.mode_playlist")),
            ],
            mode_state["mode"],
            t("dialogs.export.mode_label"),
            width=220,
            on_select=_on_exp_mode_change,
        )

    info_txt = ft.Text(
        tn(
            "dialogs.export.info_summary.one",
            "dialogs.export.info_summary.other",
            len(src_tracks),
            name=(list_name or t("dialogs.export.selection_fallback"))[:30],
        ),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
    )
    dlg_ref: dict = {}

    async def _submit_export(_e=None) -> None:
        if mode_state["mode"] == "file":
            fmt = getattr(host.state, "local_export_format", "txt")
            order = getattr(host.state, "local_export_order", "artist-title")
            path = (path_field.value or "").strip() or str(
                default_export_path(list_name, fmt)
            )
            p = resolve_export_path(path, fmt)
            try:
                out = export_tracks(
                    src_tracks,
                    p,
                    fmt=fmt,
                    order=order,
                    playlist_name=list_name,
                )
                host._close_dlg(dlg_ref["dlg"])
                host._snack(
                    tn(
                        "dialogs.export.exported_success.one",
                        "dialogs.export.exported_success.other",
                        len(src_tracks),
                        out=out,
                    )
                )
                host.state.log(t("dialogs.export.log_exported", count=len(src_tracks), path=out, format=fmt, order=order))
            except Exception as exc:  # pylint: disable=broad-exception-caught
                host._snack(t("dialogs.export.export_error", error=exc), error=True)
                host.state.log(t("dialogs.export.log_export_failed", error=exc))
            return

        try:
            dest = str(target_plat_dd.value or default_plat)
            ok = await run_pf(dest) if pf_state["ok"] is None else bool(pf_state["ok"])
            if not ok:
                host._snack(t("dialogs.export.invalid_session", dest=dest), error=True)
                return
            pid = str(target_playlist_dd.value or "").strip()
            if pid:
                items = get_synced_playlists_for(host, dest)
                match = next((p for p in items if str(p.id) == pid), None)
                pname = str(getattr(match, "name", "") or pid)
                host._close_dlg(dlg_ref["dlg"])
                await add_tracks_to_existing_destination(host, dest, pid, pname, src_tracks)
                return

            new_title = (new_name_field.value or "").strip()
            if not new_title:
                host._snack(t("dialogs.export.dest_or_name_required"), error=True)
                return
            host._close_dlg(dlg_ref["dlg"])
            resolved = await resolve_tracks_for_destination(host, dest, src_tracks)
            if not resolved:
                host._snack(t("dialogs.export.no_compatible_tracks", dest=dest), error=True)
                return
            ok_create, msg, confirmed, _rej = await host.state.create_remote_playlist(
                dest, new_title, [t.id for t in resolved if t.id], ("" if playlist_name else host.state.playlist_description)
            )
            if ok_create:
                host._snack(
                    tn(
                        "dialogs.export.playlist_created.one",
                        "dialogs.export.playlist_created.other",
                        confirmed,
                        title=new_title,
                        dest=dest,
                    )
                )
            else:
                host._snack(t("dialogs.export.playlist_create_error", error=msg), error=True)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            host.state.log(f"[ERROR] _submit_export: {exc}")
            host._snack(t("dialogs.transfer_helpers.add_error", error=exc), error=True)

    def _launch_submit(e=None) -> None:
        if hasattr(host.page, "run_task"):
            host.page.run_task(_submit_export, e)
        else:
            asyncio.create_task(_submit_export(e))

    primary_btn.on_click = _launch_submit

    dlg = app_dialog(
        t("dialogs.export.title"),
        ft.Column(
            [exp_mode_seg, info_txt, file_box, playlist_box],
            spacing=SPACE_3,
            tight=True,
        ),
        [
            _ghost_btn(t("dialogs.common.cancel"), None, lambda _: host._close_dlg(dlg), height=36),
            primary_btn,
        ],
        width=560,
        icon=PIcons.EXPORT,
    )
    dlg_ref["dlg"] = dlg
    show_dialog(host.page, dlg)
    if mode_state["mode"] == "playlist":
        asyncio.create_task(run_pf(default_plat))


__all__ = ["open_export_dialog"]
