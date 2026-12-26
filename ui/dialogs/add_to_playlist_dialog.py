"""
ui/dialogs/add_to_playlist_dialog.py — Diálogo unificado «Añadir a playlist…»
═════════════════════════════════════════════════════════════════════════════
Dos pestañas:
- **Local** (siempre disponible sin sesión): añade a una playlist local/importada
  existente en ``Local > Playlists`` o crea una nueva.
- **Plataformas** (filtrada solo a cuentas con sesión activa): añade a una
  playlist sincronizada vía ``add_tracks_to_existing_destination``.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Callable, Sequence

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t, tn
from core.models import Track
from engine.local_manifests import (
    ManifestConflictError,
    append_tracks_to_manifest,
    list_local_manifests,
    save_local_manifest,
)
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_segmented_toggle,
    app_text_field,
    close_dialog,
    notify,
    organize_dropdown,
    safe_update,
    segmented_row,
    set_button_text,
    spawn_task,
    status_banner,
)
from ui.dialogs.transfer_helpers import add_tracks_to_existing_destination, ensure_lib_synced
from ui.theme.fonts import FONT_TEXT
from ui.theme.tokens import (
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    FS_META,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
)


def _connected_platforms(app_state) -> list[str]:
    if app_state is None:
        return []
    auth_ok = getattr(app_state, "auth_session_ok", None) or {}
    return [p for p in PLATFORM_ORDER if auth_ok.get(p) is True]


def show_add_to_playlist_dialog(
    page: ft.Page | None,
    tracks: Sequence[Track],
    *,
    app_state=None,
    library_state=None,
    on_saved: Callable[[], None] | None = None,
) -> None:
    """Abre el diálogo unificado «Añadir a playlist…» (Local y Plataformas)."""
    track_list = list(tracks or ())
    if page is None or not track_list:
        return

    manifests = list_local_manifests()
    connected = _connected_platforms(app_state)

    tab_state = {"value": "local"}
    local_mode = {"value": "existing" if manifests else "new"}
    selected_manifest_id = {"value": manifests[0].manifest_id if manifests else ""}
    selected_platform = {"value": connected[0] if connected else ""}
    # None permite el destino inicial; "" exige una nueva elección tras perderlo.
    selected_dest_pl: dict[str, str | None] = {"value": None}
    dest_pl_names: dict[str, str] = {}

    # ── Pestaña Local ──────────────────────────────────────────────────
    manifest_options = [
        (m.manifest_id, f"{m.name} ({len(m.tracks)})")
        for m in manifests
    ]
    dd_local = organize_dropdown(
        manifest_options or [("", t("dialogs.add_to_playlist.no_local_playlists"))],
        selected_manifest_id["value"],
        t("dialogs.add_to_playlist.local_playlist_label"),
        width=360,
    )
    dd_local.on_select = lambda e: selected_manifest_id.__setitem__("value", str(e.control.value or ""))  # type: ignore

    tf_new_name = app_text_field(
        hint_text=t("dialogs.add_to_playlist.new_name_hint"),
        width=360,
        height=38,
    )

    local_existing_wrap = ft.Container(content=dd_local, visible=(local_mode["value"] == "existing"))
    local_new_wrap = ft.Container(content=tf_new_name, visible=(local_mode["value"] == "new"))

    def _on_local_mode_change(e) -> None:
        local_mode["value"] = e.control.value
        local_existing_wrap.visible = local_mode["value"] == "existing"
        local_new_wrap.visible = local_mode["value"] == "new"
        safe_update(local_existing_wrap)
        safe_update(local_new_wrap)

    local_controls: list[ft.Control] = []
    if manifests:
        seg_local_mode = app_segmented_toggle(
            [
                ("existing", t("dialogs.add_to_playlist.mode_existing")),
                ("new", t("dialogs.add_to_playlist.mode_new")),
            ],
            local_mode["value"],
            on_change=_on_local_mode_change,
            height=34,
            expand=True,
        )
        local_controls.append(segmented_row(seg_local_mode))
    local_controls.extend([local_existing_wrap, local_new_wrap])
    local_error = status_banner("", kind="error")
    local_controls.append(local_error)
    local_panel = ft.Column(local_controls, tight=True, spacing=SPACE_2, visible=True)

    # ── Pestaña Plataformas ────────────────────────────────────────────
    dd_plat_pl = organize_dropdown(
        [("", t("dialogs.add_to_playlist.no_synced_playlists"))],
        "",
        t("dialogs.add_to_playlist.dest_playlist_label"),
        width=360,
    )

    def _refresh_platform_playlists(plat: str) -> None:
        dest_pl_names.clear()
        opts: list[tuple[str, str]] = []
        if library_state is not None and plat:
            try:
                for summ in library_state.get_playlists(plat) or []:
                    if str(getattr(summ, "id", "") or "").startswith("collection:"):
                        continue
                    if getattr(summ, "is_owned", None) is False:
                        continue
                    opts.append((summ.id, f"{summ.name} ({summ.track_count})"))
                    dest_pl_names[summ.id] = summ.name
            except Exception:
                opts = []
        dd_plat_pl.options = [
            ft.dropdown.Option(k, lbl)
            for k, lbl in (opts or [("", t("dialogs.add_to_playlist.sync_in_library_hint"))])
        ]
        choice = selected_dest_pl["value"]
        if choice is None and opts:
            selected_dest_pl["value"] = opts[0][0]
        elif choice and choice not in dest_pl_names:
            selected_dest_pl["value"] = ""
        dd_plat_pl.value = selected_dest_pl["value"] or ""
        safe_update(dd_plat_pl)

    dd_plat_pl.on_select = lambda e: selected_dest_pl.__setitem__("value", str(e.control.value or ""))  # type: ignore

    if connected:
        dd_plat = organize_dropdown(
            [(p, p) for p in connected],
            selected_platform["value"],
            t("dialogs.add_to_playlist.connected_platform_label"),
            width=360,
        )

        def _on_plat_change(e) -> None:
            plat = str(e.control.value or "")
            if plat != selected_platform["value"]:
                selected_dest_pl["value"] = None
            selected_platform["value"] = plat
            _refresh_platform_playlists(plat)
            if plat:
                spawn_task(_ensure_platform_then_refresh(plat))

        dd_plat.on_select = _on_plat_change  # type: ignore
        _refresh_platform_playlists(selected_platform["value"])
        platform_panel = ft.Column(
            [dd_plat, dd_plat_pl],
            tight=True,
            spacing=SPACE_2,
            visible=False,
        )
    else:
        platform_panel = ft.Container(
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.all(SPACE_3),
            visible=False,
            content=ft.Text(
                t("dialogs.add_to_playlist.no_connected_accounts"),
                size=FS_META,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
        )

    async def _ensure_platform_then_refresh(plat: str) -> None:
        await ensure_lib_synced(library_state, plat)
        if selected_platform["value"] == plat:
            _refresh_platform_playlists(plat)

    def _on_tab_change(e) -> None:
        tab_state["value"] = e.control.value
        local_panel.visible = tab_state["value"] == "local"
        platform_panel.visible = tab_state["value"] == "platform"
        safe_update(local_panel)
        safe_update(platform_panel)
        if tab_state["value"] == "platform" and selected_platform["value"]:
            spawn_task(_ensure_platform_then_refresh(selected_platform["value"]))

    seg_tab = app_segmented_toggle(
        [
            ("local", t("dialogs.add_to_playlist.tab_local")),
            ("platform", t("dialogs.add_to_playlist.tab_platforms")),
        ],
        tab_state["value"],
        on_change=_on_tab_change,
        height=36,
        expand=True,
    )

    subtitle = ft.Text(
        tn(
            "dialogs.add_to_playlist.selected_count.one",
            "dialogs.add_to_playlist.selected_count.other",
            len(track_list),
        ),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
    )

    content = ft.Column(
        [subtitle, segmented_row(seg_tab), local_panel, platform_panel],
        tight=True,
        spacing=SPACE_3,
    )

    dlg_ref: dict[str, ft.AlertDialog] = {}

    def _finish_local_save() -> None:
        if library_state is not None and hasattr(library_state, "notify"):
            try:
                library_state.notify()
            except Exception:
                pass
        if callable(on_saved):
            try:
                on_saved()
            except Exception:
                pass

    async def _on_submit(_e) -> None:
        if add_btn.disabled:
            return
        if tab_state["value"] == "local":
            mid = selected_manifest_id["value"]
            create_new = local_mode["value"] == "new" or not mid
            name = str(tf_new_name.value or "").strip()
            if create_new and not name:
                notify(page, t("dialogs.add_to_playlist.enter_local_name"), kind="error")
                return
            content.disabled = add_btn.disabled = cancel_btn.disabled = True
            local_error.visible = False
            set_button_text(add_btn, t("dialogs.add_to_playlist.local_saving"))
            safe_update(dlg)
            error = ""
            try:
                if create_new:
                    await asyncio.to_thread(
                        save_local_manifest,
                        platform=LOCAL_LIBRARY_LABEL,
                        name=name,
                        tracks=track_list,
                        create_only=True,
                    )
                    message = t("dialogs.add_to_playlist.local_created", name=name, count=len(track_list))
                else:
                    updated, added = await asyncio.to_thread(append_tracks_to_manifest, mid, track_list)
                    if updated is None:
                        error = t("dialogs.add_to_playlist.local_not_found")
                    elif added > 0:
                        message = tn(
                            "dialogs.add_to_playlist.local_added.one",
                            "dialogs.add_to_playlist.local_added.other",
                            added,
                            playlist=updated.name,
                        )
                    else:
                        message = t("dialogs.add_to_playlist.already_in_playlist", playlist=updated.name)
            except ManifestConflictError:
                error = t("dialogs.add_to_playlist.local_already_exists", name=name)
            except Exception:
                error = t("dialogs.add_to_playlist.local_write_error")
            if error:
                local_error.content.controls[1].value = error
                local_error.visible = True
                content.disabled = add_btn.disabled = cancel_btn.disabled = False
                set_button_text(add_btn, t("dialogs.add_to_playlist.add_btn"))
                safe_update(dlg)
                return
            close_dialog(page, dlg)
            _finish_local_save()
            notify(page, message)
            return

        # Pestaña Plataformas
        plat = selected_platform["value"]
        pl_id = selected_dest_pl["value"]
        if not plat or not pl_id or pl_id not in dest_pl_names:
            notify(page, t("dialogs.add_to_playlist.select_platform_and_playlist"), kind="error")
            return
        pl_name = dest_pl_names[pl_id]
        close_dialog(page, dlg_ref.get("dlg"))

        async def _add_remote() -> None:
            host = SimpleNamespace(
                state=app_state,
                page=page,
                _snack=lambda msg, error=False: notify(page, msg, kind="error" if error else "info"),
            )
            added = await add_tracks_to_existing_destination(host, plat, pl_id, pl_name, track_list)
            if added > 0:
                _finish_local_save()

        try:
            page.run_task(_add_remote)
        except Exception:
            spawn_task(_add_remote())

    cancel_btn = _ghost_btn(t("dialogs.common.cancel"), None, lambda _: close_dialog(page, dlg), height=36)
    add_btn = _primary_btn(t("dialogs.add_to_playlist.add_btn"), None, _on_submit, height=36)
    dlg = app_dialog(
        t("dialogs.add_to_playlist.title"),
        ft.Container(content=content, width=380, padding=ft.Padding.all(SPACE_2)),
        [cancel_btn, add_btn],
        width=420,
        bgcolor=BG_SURFACE,
        radius=RADIUS_SM,
    )
    dlg_ref["dlg"] = dlg
    show_dialog(page, dlg)
