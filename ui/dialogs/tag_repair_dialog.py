"""Diálogo de reparación de metadatos (tags) locales con vista previa Antes -> Después.

Analiza los archivos locales en ``asyncio.to_thread`` con ``engine.tag_repair``
y solo escribe en disco los campos confirmados por el usuario mediante
``engine.audio_metadata.write_audio_metadata``.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any, Callable, Iterable

import flet as ft

from core.i18n import t, tn
from engine.tag_repair import (
    TagRepairOptions,
    TagRepairProposal,
    propose_metadata_repair,
)
from ui.components.widgets import (
    _ghost_btn,
    app_dialog,
    app_switch,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    set_button_text,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_HEADLINE, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BORDER_CONTROL,
    BORDER_MUTED,
    FS_BODY,
    FS_META,
    FS_SM,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_DIALOG_WIDTH = 680

_FIELD_I18N: dict[str, str] = {
    "title": "dialogs.metadata.field_title",
    "artist": "dialogs.metadata.field_artist",
    "album": "dialogs.metadata.field_album",
    "album_artist": "dialogs.metadata.field_album_artist",
    "date": "dialogs.metadata.field_year",
    "track_number": "dialogs.metadata.field_track_number",
    "genre": "dialogs.metadata.field_genre",
}

_TRACK_ATTR_FOR_FIELD: dict[str, str] = {
    "title": "name",
    "artist": "artist",
    "album": "album",
    "album_artist": "album_artist",
    "date": "release_date",
    "track_number": "track_number",
    "genre": "genre",
}


def open_tag_repair_dialog(
    page: ft.Page,
    tracks: Iterable[Any],
    *,
    on_applied: Callable[[int], None] | None = None,
) -> None:
    """Abre el diálogo de inspección y reparación de tags locales en lote."""
    local_tracks = [
        tr for tr in tracks
        if str(getattr(tr, "source_path", "") or "").strip()
        and "://" not in str(getattr(tr, "source_path", "") or "")
    ]
    if not local_tracks:
        notify(page, t("dialogs.tag_repair.no_local_files"), kind="info")
        return

    state: dict[str, Any] = {
        "disk_entries": [],  # list[tuple[Track, str, dict[str, Any]]]
        "proposals": [],  # list[TagRepairProposal]
        "selected": set(),  # set[str] (paths)
        "loading": True,
        "applying": False,
    }
    dlg_ref: list[ft.AlertDialog | None] = [None]

    def _current_options() -> TagRepairOptions:
        return TagRepairOptions(
            strip_track_prefix=bool(sw_prefix.value),
            split_artist_title=bool(sw_split.value),
            invert_split_order=bool(sw_invert.value) and bool(sw_split.value),
            clean_noise=bool(sw_noise.value),
            normalize_fields=bool(sw_fields.value),
        )

    def _on_option_change(_e: Any = None) -> None:
        sw_invert.disabled = not bool(sw_split.value) or state["applying"]
        safe_update(sw_invert)
        if not state["loading"]:
            _recompute_proposals(update_ui=True)

    sw_prefix = app_switch(
        label=t("dialogs.tag_repair.opt_prefix"),
        value=True,
        on_change=_on_option_change,
    )
    sw_split = app_switch(
        label=t("dialogs.tag_repair.opt_split"),
        value=True,
        on_change=_on_option_change,
    )
    sw_invert = app_switch(
        label=t("dialogs.tag_repair.opt_invert"),
        value=False,
        on_change=_on_option_change,
    )
    sw_noise = app_switch(
        label=t("dialogs.tag_repair.opt_noise"),
        value=True,
        on_change=_on_option_change,
    )
    sw_fields = app_switch(
        label=t("dialogs.tag_repair.opt_fields"),
        value=True,
        on_change=_on_option_change,
    )

    options_box = ft.Container(
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=ft.Column(
            controls=[
                ft.Row([sw_prefix, sw_split], wrap=True, spacing=SPACE_3),
                ft.Row([sw_noise, sw_fields, sw_invert], wrap=True, spacing=SPACE_3),
            ],
            spacing=SPACE_1,
            tight=True,
        ),
    )

    summary_txt = app_text(
        t("dialogs.tag_repair.scanning"),
        size=FS_SM,
        color=TEXT_MUTED,
        font_family=FONT_HEADLINE,
        expand=True,
    )

    def _toggle_all(_e: Any = None) -> None:
        if state["applying"] or not state["proposals"]:
            return
        all_paths = {p.path for p in state["proposals"]}
        if len(state["selected"]) == len(all_paths):
            state["selected"].clear()
        else:
            state["selected"] = set(all_paths)
        _render_proposals(update_ui=True)

    toggle_all_btn = _ghost_btn(
        t("dialogs.tag_repair.toggle_all"),
        None,
        _toggle_all,
        height=28,
        disabled=True,
    )

    summary_row = ft.Row(
        controls=[summary_txt, toggle_all_btn],
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=SPACE_2,
    )

    list_col = ft.Column(
        controls=[
            ft.Container(
                padding=ft.Padding.symmetric(vertical=SPACE_3),
                alignment=ft.Alignment.CENTER,
                content=ft.Row(
                    controls=[
                        ft.ProgressRing(width=18, height=18, stroke_width=2, color=ACCENT),
                        app_text(t("dialogs.tag_repair.scanning"), size=FS_BODY, color=TEXT_MUTED),
                    ],
                    alignment=ft.MainAxisAlignment.CENTER,
                    spacing=SPACE_2,
                ),
            )
        ],
        spacing=SPACE_2,
        scroll=ft.ScrollMode.AUTO,
        height=320,
    )

    def _sync_apply_button(*, update_ui: bool = False) -> None:
        count = len(state["selected"])
        apply_btn.disabled = state["loading"] or state["applying"] or count == 0
        lbl = (
            tn("dialogs.tag_repair.apply_one", "dialogs.tag_repair.apply_other", count)
            if count > 0
            else t("dialogs.tag_repair.apply_empty")
        )
        set_button_text(apply_btn, lbl, icon=PIcons.FLOPPY_DISK)
        if update_ui:
            safe_update(apply_btn)

    def _make_proposal_card(prop: TagRepairProposal) -> ft.Container:
        def _on_check(e: Any) -> None:
            if e.control.value:
                state["selected"].add(prop.path)
            else:
                state["selected"].discard(prop.path)
            _sync_apply_button(update_ui=True)

        chk = ft.Checkbox(
            value=prop.path in state["selected"],
            on_change=_on_check,
            active_color=ACCENT,
        )
        diff_rows: list[ft.Control] = []
        for field_name in prop.changed_fields:
            label = t(_FIELD_I18N.get(field_name, field_name))
            old_val = prop.before.get(field_name) or "—"
            new_val = prop.after.get(field_name) or "—"
            diff_rows.append(
                ft.Row(
                    controls=[
                        app_text(
                            f"{label}:",
                            size=FS_META,
                            color=TEXT_MUTED,
                            font_family=mono_family("regular"),
                        ),
                        app_text(old_val, size=FS_META, color=TEXT_MUTED, max_lines=1),
                        app_icon(PIcons.ARROW_RIGHT, size=11, color=ACCENT),
                        app_text(
                            new_val,
                            size=FS_META,
                            color=SUCCESS,
                            weight=ft.FontWeight.W_600,
                            max_lines=1,
                        ),
                    ],
                    spacing=SPACE_1,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )

        card = ft.Container(
            bgcolor=BG_INSET,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_2),
            content=ft.Row(
                controls=[
                    chk,
                    ft.Column(
                        controls=[
                            app_text(
                                prop.filename,
                                size=FS_SM,
                                color=TEXT_PRIMARY,
                                font_family=FONT_HEADLINE,
                                weight=ft.FontWeight.W_600,
                                max_lines=1,
                            ),
                            *diff_rows,
                        ],
                        spacing=SPACE_1,
                        expand=True,
                        tight=True,
                    ),
                ],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.START,
            ),
        )
        card._isolated = True
        return card

    def _render_proposals(*, update_ui: bool = False) -> None:
        proposals: list[TagRepairProposal] = state["proposals"]
        if not proposals:
            summary_txt.value = t("dialogs.tag_repair.none_found")
            toggle_all_btn.disabled = True
            list_col.controls = [
                ft.Container(
                    padding=ft.Padding.symmetric(vertical=SPACE_3),
                    alignment=ft.Alignment.CENTER,
                    content=app_text(
                        t("dialogs.tag_repair.none_found_hint"),
                        size=FS_BODY,
                        color=TEXT_MUTED,
                    ),
                )
            ]
        else:
            summary_txt.value = tn(
                "dialogs.tag_repair.found_one",
                "dialogs.tag_repair.found_other",
                len(proposals),
            )
            toggle_all_btn.disabled = state["applying"]
            list_col.controls = [_make_proposal_card(p) for p in proposals]
        _sync_apply_button(update_ui=update_ui)
        if update_ui:
            safe_update(summary_row)
            safe_update(list_col)

    def _recompute_proposals(*, update_ui: bool = False) -> None:
        opts = _current_options()
        proposals: list[TagRepairProposal] = []
        for _tr, path, disk_meta in state["disk_entries"]:
            prop = propose_metadata_repair(
                disk_meta,
                filename=os.path.basename(path),
                path=path,
                options=opts,
            )
            if prop.has_changes:
                proposals.append(prop)
        state["proposals"] = proposals
        state["selected"] = {p.path for p in proposals}
        _render_proposals(update_ui=update_ui)

    async def _scan_disk() -> None:
        def _read_all() -> list[tuple[Any, str, dict[str, Any]]]:
            from engine.audio_metadata import read_audio_metadata

            entries: list[tuple[Any, str, dict[str, Any]]] = []
            seen: set[str] = set()
            for tr in local_tracks:
                src = str(getattr(tr, "source_path", "") or "").strip()
                if not src or not os.path.isfile(src):
                    continue
                norm = os.path.normcase(os.path.abspath(src))
                if norm in seen:
                    continue
                seen.add(norm)
                meta = read_audio_metadata(src)
                entries.append((tr, src, meta))
            return entries

        entries = await asyncio.to_thread(_read_all)
        state["disk_entries"] = entries
        state["loading"] = False
        _recompute_proposals(update_ui=True)

    def _on_apply(_e: Any = None) -> None:
        if state["applying"] or not state["selected"]:
            return
        chosen = [p for p in state["proposals"] if p.path in state["selected"]]
        if not chosen:
            return
        state["applying"] = True
        for ctrl in (sw_prefix, sw_split, sw_invert, sw_noise, sw_fields, toggle_all_btn, cancel_btn, apply_btn):
            ctrl.disabled = True
            safe_update(ctrl)
        set_button_text(apply_btn, t("dialogs.tag_repair.applying"))
        safe_update(apply_btn)

        track_by_path = {path: tr for tr, path, _ in state["disk_entries"]}

        async def _persist() -> None:
            def _write_all() -> tuple[int, int]:
                from engine.audio_metadata import read_audio_metadata, write_audio_metadata
                from services.local_index import save_shared_index, shared_index

                ok_count = 0
                err_count = 0
                idx = shared_index()
                for prop in chosen:
                    patch = {f: prop.after[f] for f in prop.changed_fields}
                    wrote = write_audio_metadata(prop.path, patch, clear_empty=True)
                    if wrote:
                        ok_count += 1
                        tr = track_by_path.get(prop.path)
                        if tr is not None:
                            for f in prop.changed_fields:
                                attr = _TRACK_ATTR_FOR_FIELD.get(f)
                                if attr and hasattr(tr, attr):
                                    setattr(tr, attr, prop.after[f])
                        try:
                            fresh = read_audio_metadata(prop.path)
                            if fresh:
                                idx.remember(prop.path, fresh)
                        except Exception:
                            pass
                    else:
                        err_count += 1
                if ok_count > 0:
                    try:
                        save_shared_index()
                    except Exception:
                        pass
                return ok_count, err_count

            try:
                ok_count, err_count = await asyncio.to_thread(_write_all)
            except Exception as exc:
                state["applying"] = False
                for ctrl in (sw_prefix, sw_split, sw_invert, sw_noise, sw_fields, toggle_all_btn, cancel_btn, apply_btn):
                    ctrl.disabled = False
                    safe_update(ctrl)
                _render_proposals(update_ui=True)
                safe_update(dlg_ref[0])
                notify(page, f"{t('dialogs.tag_repair.errors_suffix')}: {exc}", kind="error")
                return
            state["applying"] = False
            close_dialog(page, dlg_ref[0])
            if ok_count > 0:
                msg = tn("dialogs.tag_repair.applied_one", "dialogs.tag_repair.applied_other", ok_count)
                if err_count > 0:
                    msg = f"{msg} ({err_count} {t('dialogs.tag_repair.errors_suffix')})"
                notify(page, msg, kind="success" if err_count == 0 else "warning")
                if callable(on_applied):
                    try:
                        on_applied(ok_count)
                    except Exception:
                        pass
            else:
                notify(page, t("dialogs.tag_repair.apply_failed"), kind="error")

        spawn_task(_persist())

    cancel_btn = dialog_action(
        t("dialogs.common.cancel"),
        lambda _e: close_dialog(page, dlg_ref[0]),
        kind="muted",
    )
    apply_btn = dialog_action(
        t("dialogs.tag_repair.apply_empty"),
        _on_apply,
        kind="primary",
        icon=PIcons.FLOPPY_DISK,
    )
    apply_btn.disabled = True

    body = ft.Column(
        controls=[
            app_text(t("dialogs.tag_repair.subtitle"), size=FS_SM, color=TEXT_MUTED),
            options_box,
            summary_row,
            list_col,
        ],
        spacing=SPACE_2,
        tight=True,
    )

    dlg = app_dialog(
        title=t("dialogs.tag_repair.title"),
        content=body,
        actions=[cancel_btn, apply_btn],
        actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        width=_DIALOG_WIDTH,
        icon=PIcons.WRENCH,
        radius=RADIUS_SM,
        scrollable=False,
    )
    dlg_ref[0] = dlg
    show_dialog(page, dlg)
    spawn_task(_scan_disk())


__all__ = ["open_tag_repair_dialog"]
