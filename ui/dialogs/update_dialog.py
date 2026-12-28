"""
ui/dialogs/update_dialog.py — Diálogo de actualización in-app
═════════════════════════════════════════════════════════════
Presenta el plan de actualización resuelto por ``services/update_flow.py``:
versión, canal, verificación de firma minisign, tamaño (delta o completo),
aviso UAC si aplica, barra de progreso cancelable y reinicio para aplicar.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

import flet as ft

from core.i18n import t
from services.update_flow import (
    ApplyResult,
    UpdatePlan,
    UpdateProgress,
    download_and_apply,
    format_bytes,
    relaunch_app,
)
from ui.components.dialogs import set_dialog_actions
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    open_external,
    safe_update,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_HEADLINE, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_LIST,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    ERROR_COL,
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
    WARNING,
)

_DIALOG_WIDTH = 500
_DIALOG_MAX_H = 520
_PROGRESS_THROTTLE_S = 0.1


def _badge(label: str, color: str) -> ft.Container:
    return ft.Container(
        bgcolor=BG_LIST,
        border=ft.Border.all(1, color),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
        content=app_text(label, size=FS_META, color=color, font_family=mono_family("regular")),
    )


def _get_update_state(page: ft.Page) -> dict[str, Any]:
    state = getattr(page, "_update_state", None)
    if isinstance(state, dict):
        return state
    state = {
        "running": False,
        "cancel_event": asyncio.Event(),
        "last_result": None,
        "last_progress": None,
        "on_progress": None,
        "on_done": None,
    }
    try:
        setattr(page, "_update_state", state)
    except Exception:
        pass
    return state


def open_update_dialog(
    page: ft.Page,
    plan: UpdatePlan,
    *,
    on_restart: Callable[[], None] | None = None,
) -> ft.AlertDialog | None:
    """Abre el diálogo modal de actualización evitando instancias duplicadas."""
    active_dlg = getattr(page, "_update_dialog_active", None)
    if active_dlg is not None and bool(getattr(active_dlg, "open", False)):
        return active_dlg

    state = _get_update_state(page)
    dlg_ref: list[ft.AlertDialog | None] = [None]
    last_ui_ts: list[float] = [0.0]
    last_phase: list[str] = [""]

    # ── Badges de resumen ──────────────────────────────────────────────
    badges: list[ft.Control] = [_badge(plan.channel_label, TEXT_MUTED)]
    if plan.signed:
        badges.append(_badge(t("dialogs.update.sig_verified"), SUCCESS))
    else:
        badges.append(_badge(t("dialogs.update.sig_unsigned"), WARNING))

    if plan.can_auto_update:
        size_txt = format_bytes(plan.effective_download_size)
        mode_lbl = t("dialogs.update.mode_delta") if plan.uses_delta else t("dialogs.update.mode_full")
        badges.append(_badge(f"{mode_lbl} · {size_txt}" if size_txt else mode_lbl, ACCENT))

    version_banner = ft.Container(
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=SPACE_3,
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_text(
                            f"v{plan.current_version}",
                            size=FS_SM,
                            color=TEXT_MUTED,
                            font_family=mono_family("regular"),
                        ),
                        app_icon(PIcons.ARROW_RIGHT, size=14, color=ACCENT),
                        app_text(
                            f"v{plan.latest_version}",
                            size=FS_SM,
                            color=TEXT_PRIMARY,
                            font_family=mono_family("regular"),
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(controls=badges, spacing=SPACE_2, run_spacing=SPACE_1, wrap=True),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )

    instructions_text = app_text(plan.instructions, size=FS_SM, color=TEXT_PRIMARY)

    uac_note = ft.Container(
        visible=bool(plan.can_auto_update and plan.needs_elevation),
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, WARNING),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=ft.Row(
            controls=[
                app_icon(PIcons.LOCK, size=14, color=WARNING),
                app_text(
                    t("dialogs.update.uac_note"),
                    size=FS_META,
                    color=WARNING,
                    expand=True,
                ),
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    # ── Panel de progreso ──────────────────────────────────────────────
    progress_bar = ft.ProgressBar(
        value=None,
        color=ACCENT,
        bgcolor=BG_INSET,
        bar_height=4,
    )
    progress_msg = app_text(t("dialogs.update.preparing"), size=FS_META, color=TEXT_PRIMARY, expand=True)
    progress_bytes = app_text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))

    progress_box = ft.Container(
        visible=False,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_CONTROL),
        border_radius=RADIUS_SHARP,
        padding=SPACE_3,
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[progress_msg, progress_bytes],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                progress_bar,
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )

    # ── Banner de resultado (éxito / error) ────────────────────────────
    result_row = ft.Row(
        controls=[],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    result_box = ft.Container(
        visible=False,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=result_row,
    )

    # ── Helpers de estado y acciones ───────────────────────────────────
    def _clear_active() -> None:
        if getattr(page, "_update_dialog_active", None) is dlg_ref[0]:
            try:
                setattr(page, "_update_dialog_active", None)
            except Exception:
                pass

    def _render_progress(prog: UpdateProgress, *, force: bool = False) -> None:
        now = time.monotonic()
        phase_changed = prog.phase != last_phase[0]
        completed = prog.total_bytes > 0 and prog.downloaded_bytes >= prog.total_bytes
        if not force and not phase_changed and not completed and (now - last_ui_ts[0]) < _PROGRESS_THROTTLE_S:
            return
        last_ui_ts[0] = now
        last_phase[0] = prog.phase
        progress_msg.value = prog.message
        if prog.total_bytes > 0:
            progress_bar.value = prog.fraction
            progress_bytes.value = (
                f"{format_bytes(prog.downloaded_bytes)} / {format_bytes(prog.total_bytes)}"
            )
        elif prog.downloaded_bytes > 0:
            progress_bar.value = None
            progress_bytes.value = format_bytes(prog.downloaded_bytes)
        else:
            progress_bar.value = None
            progress_bytes.value = ""
        safe_update(progress_box)

    def _on_progress_ui(prog: UpdateProgress) -> None:
        _render_progress(prog)

    def _set_actions(actions: list[ft.Control]) -> None:
        dlg = dlg_ref[0]
        if dlg is None:
            return
        set_dialog_actions(dlg, actions)
        safe_update(dlg)

    def _show_result(ok: bool, message: str) -> None:
        col = SUCCESS if ok else ERROR_COL
        ico = PIcons.CHECK_CIRCLE if ok else PIcons.WARNING_CIRCLE
        result_row.controls = [
            app_icon(ico, size=16, color=col),
            app_text(message, size=FS_SM, color=col, expand=True),
        ]
        result_box.border = ft.Border.all(1, col)
        result_box.visible = True
        safe_update(result_box)

    def _handle_dismiss(_e: Any = None) -> None:
        if state.get("on_progress") is _on_progress_ui:
            state["on_progress"] = None
        if state.get("on_done") is _apply_result_ui:
            state["on_done"] = None
        _clear_active()

    def _close(_e: Any = None) -> None:
        _handle_dismiss()
        close_dialog(page, dlg_ref[0])

    def _on_restart(_e: Any = None) -> None:
        res = state.get("last_result")
        if isinstance(res, ApplyResult) and not res.installer_started:
            relaunch_app(
                plan.install_root,
                appimage_path=res.launcher_path if plan.channel.value == "appimage" else None,
            )
        _handle_dismiss()
        close_dialog(page, dlg_ref[0])
        if callable(on_restart):
            on_restart()
            return
        win = getattr(page, "window", None)
        close_fn = getattr(win, "close", None) if win is not None else None
        if callable(close_fn):
            try:
                res_close = close_fn()
                if asyncio.iscoroutine(res_close):
                    spawn_task(res_close)
            except Exception:
                pass

    def _actions_for_result(res: ApplyResult) -> list[ft.Control]:
        if res.ok and res.installer_started:
            return [dialog_action(t("dialogs.update.close_app_btn"), _on_restart)]
        if res.ok:
            return [
                dialog_action(t("dialogs.update.later_btn"), _close, kind="muted"),
                _primary_btn(t("dialogs.update.restart_now_btn"), PIcons.ARROWS_CLOCKWISE, _on_restart, height=36),
            ]
        if res.cancelled:
            return [
                dialog_action(t("dialogs.common.close"), _close, kind="muted"),
                _primary_btn(t("dialogs.update.update_now_btn"), PIcons.DOWNLOAD_SIMPLE, _on_start_update, height=36),
            ]
        return [
            dialog_action(t("dialogs.common.close"), _close, kind="muted"),
            _ghost_btn(
                t("dialogs.update.open_github_btn"),
                PIcons.ARROW_SQUARE_OUT,
                lambda _ev: open_external(page, plan.notes_url or plan.asset_url),
                height=34,
            ),
            _primary_btn(t("dialogs.update.retry_btn"), PIcons.ARROWS_CLOCKWISE, _on_start_update, height=36),
        ]

    def _apply_result_ui(res: ApplyResult, *, update_actions: bool = True) -> None:
        progress_box.visible = False
        safe_update(progress_box)

        if res.ok:
            suffix = t("dialogs.update.delta_suffix") if res.used_delta else ""
            if res.installer_started:
                msg = t("dialogs.update.installer_started", version=plan.latest_version)
            else:
                msg = t("dialogs.update.ready_to_restart", version=plan.latest_version, suffix=suffix)
            _show_result(True, msg)
        elif not res.cancelled:
            _show_result(False, res.error or t("dialogs.update.apply_failed"))

        if update_actions:
            _set_actions(_actions_for_result(res))

    def _on_start_update(_e: Any = None) -> None:
        if state["running"]:
            return
        cancel_ev: asyncio.Event = state["cancel_event"]
        cancel_ev.clear()
        state["running"] = True
        state["last_result"] = None
        state["last_progress"] = None
        last_ui_ts[0] = 0.0
        last_phase[0] = ""
        result_box.visible = False
        safe_update(result_box)
        progress_box.visible = True
        progress_bar.value = None
        progress_msg.value = t("dialogs.update.starting_download")
        progress_bytes.value = ""
        safe_update(progress_box)

        _set_actions([
            dialog_action(t("dialogs.common.cancel"), lambda _ev: cancel_ev.set(), kind="danger"),
        ])

        def _dispatch_progress(prog: UpdateProgress) -> None:
            state["last_progress"] = prog
            cb = state.get("on_progress")
            if callable(cb):
                cb(prog)

        async def _run() -> None:
            try:
                res = await download_and_apply(
                    plan,
                    on_progress=_dispatch_progress,
                    cancel_event=cancel_ev,
                )
            finally:
                state["running"] = False

            state["last_result"] = res
            if res.cancelled:
                notify(page, t("dialogs.update.cancelled_notice"), kind="info")
            cb_done = state.get("on_done")
            if callable(cb_done):
                cb_done(res)
            elif res.ok:
                suffix = t("dialogs.update.delta_suffix") if res.used_delta else ""
                if res.installer_started:
                    msg = t("dialogs.update.installer_started", version=plan.latest_version)
                else:
                    msg = t("dialogs.update.ready_to_restart", version=plan.latest_version, suffix=suffix)
                notify(page, msg, kind="success")
            elif not res.cancelled:
                notify(page, res.error or t("dialogs.update.apply_failed"), kind="error")

        spawn_task(_run())

    notes_link = ft.TextButton(
        content=ft.Row(
            controls=[
                app_icon(PIcons.ARROW_SQUARE_OUT, size=14, color=TEXT_MUTED),
                app_text(
                    t("dialogs.update.view_release_notes"),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                ),
            ],
            tight=True,
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        on_click=lambda _e: open_external(page, plan.notes_url or plan.asset_url),
    )

    body_col = ft.Column(
        controls=[
            version_banner,
            instructions_text,
            uac_note,
            progress_box,
            result_box,
            notes_link,
        ],
        spacing=SPACE_3,
        tight=True,
        scroll=ft.ScrollMode.AUTO,
    )

    body_wrap = ft.Container(
        content=body_col,
        max_height=_DIALOG_MAX_H,
    )

    # ── Enlazar callbacks y restaurar estado compartido si aplica ──────
    state["on_progress"] = _on_progress_ui
    state["on_done"] = _apply_result_ui

    cancel_ev: asyncio.Event = state["cancel_event"]
    prev_result = state.get("last_result")
    if state["running"]:
        progress_box.visible = True
        prev_prog = state.get("last_progress")
        if isinstance(prev_prog, UpdateProgress):
            _render_progress(prev_prog, force=True)
        else:
            progress_msg.value = t("dialogs.update.downloading")
        initial_actions: list[ft.Control] = [
            dialog_action(t("dialogs.common.cancel"), lambda _ev: cancel_ev.set(), kind="danger"),
        ]
    elif isinstance(prev_result, ApplyResult) and not prev_result.cancelled:
        _apply_result_ui(prev_result, update_actions=False)
        initial_actions = _actions_for_result(prev_result)
    elif plan.can_auto_update:
        initial_actions = [
            dialog_action(t("dialogs.update.later_btn"), _close, kind="muted"),
            _primary_btn(t("dialogs.update.update_now_btn"), PIcons.DOWNLOAD_SIMPLE, _on_start_update, height=36),
        ]
    else:
        initial_actions = [
            dialog_action(t("dialogs.common.close"), _close, kind="muted"),
            _primary_btn(
                t("dialogs.update.open_github_btn"),
                PIcons.ARROW_SQUARE_OUT,
                lambda _ev: open_external(page, plan.asset_url or plan.notes_url),
                height=36,
            ),
        ]

    dlg = app_dialog(
        title=t("dialogs.update.title"),
        content=body_wrap,
        actions=initial_actions,
        width=_DIALOG_WIDTH,
        icon=PIcons.DOWNLOAD_SIMPLE,
        radius=RADIUS_SM,
    )
    dlg.on_dismiss = _handle_dismiss
    dlg_ref[0] = dlg

    try:
        setattr(page, "_update_dialog_active", dlg)
    except Exception:
        pass

    show_dialog(page, dlg)
    return dlg


__all__ = ["open_update_dialog"]
