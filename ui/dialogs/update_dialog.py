"""
ui/dialogs/update_dialog.py — Diálogo de actualización in-app
═════════════════════════════════════════════════════════════
Presenta el plan de actualización resuelto por ``services/update_flow.py``:
versión, canal, verificación de firma minisign, tamaño (delta o completo),
aviso UAC si aplica, barra de progreso cancelable y reinicio para aplicar.
"""

from __future__ import annotations

import asyncio
from typing import Any, Callable

import flet as ft

from services.update_flow import (
    ApplyResult,
    UpdatePlan,
    UpdateProgress,
    download_and_apply,
    format_bytes,
    relaunch_app,
)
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
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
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


def _badge(label: str, color: str) -> ft.Container:
    return ft.Container(
        bgcolor=BG_LIST,
        border=ft.Border.all(1, color),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
        content=app_text(label, size=FS_META, color=color, font_family=mono_family("light")),
    )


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

    cancel_event = asyncio.Event()
    running: list[bool] = [False]
    last_result: list[ApplyResult | None] = [None]
    dlg_ref: list[ft.AlertDialog | None] = [None]

    # ── Badges de resumen ──────────────────────────────────────────────
    badges: list[ft.Control] = [_badge(plan.channel_label, TEXT_MUTED)]
    if plan.signed:
        badges.append(_badge("Firma verificada", SUCCESS))
    else:
        badges.append(_badge("Sin firma · solo manual", WARNING))

    if plan.can_auto_update:
        size_txt = format_bytes(plan.effective_download_size)
        mode_lbl = "Delta" if plan.uses_delta else "Completa"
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
                            font_family=mono_family("light"),
                        ),
                        app_icon(PIcons.ARROW_RIGHT, size=14, color=ACCENT),
                        app_text(
                            f"v{plan.latest_version}",
                            size=FS_SM,
                            color=TEXT_PRIMARY,
                            font_family=mono_family("light"),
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
                    "Instalación para todos los usuarios: Windows pedirá confirmación de administrador (UAC).",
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
    progress_msg = app_text("Preparando…", size=FS_META, color=TEXT_PRIMARY, expand=True)
    progress_bytes = app_text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light"))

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

    def _close(_e: Any = None) -> None:
        if running[0]:
            cancel_event.set()
        _clear_active()
        close_dialog(page, dlg_ref[0])

    def _set_actions(actions: list[ft.Control]) -> None:
        dlg = dlg_ref[0]
        if dlg is None:
            return
        dlg.actions = actions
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

    def _on_progress(prog: UpdateProgress) -> None:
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

    def _on_restart(_e: Any = None) -> None:
        res = last_result[0]
        if res is not None and not res.elevated_started:
            relaunch_app(
                plan.install_root,
                appimage_path=res.launcher_path if plan.channel.value == "appimage" else None,
            )
        _clear_active()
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

    def _on_start_update(_e: Any = None) -> None:
        if running[0]:
            return
        cancel_event.clear()
        running[0] = True
        result_box.visible = False
        safe_update(result_box)
        progress_box.visible = True
        progress_bar.value = None
        progress_msg.value = "Iniciando descarga…"
        progress_bytes.value = ""
        safe_update(progress_box)

        _set_actions([
            dialog_action("Cancelar", lambda _ev: cancel_event.set(), kind="danger"),
        ])

        async def _run() -> None:
            try:
                res = await download_and_apply(
                    plan,
                    on_progress=_on_progress,
                    cancel_event=cancel_event,
                )
            finally:
                running[0] = False

            last_result[0] = res
            progress_box.visible = False
            safe_update(progress_box)

            if res.ok:
                suffix = " (delta)" if res.used_delta else ""
                if res.elevated_started:
                    msg = f"Instalador de v{plan.latest_version} iniciado. Cierra la app si te lo solicita."
                else:
                    msg = f"v{plan.latest_version} lista{suffix}. Reinicia Melomaniac para aplicarla."
                _show_result(True, msg)
                _set_actions([
                    dialog_action("Más tarde", _close, kind="muted"),
                    _primary_btn("Reiniciar ahora", PIcons.ARROWS_CLOCKWISE, _on_restart, height=36),
                ])
                return

            if res.cancelled:
                notify(page, "Actualización cancelada.", kind="info")
                _set_actions([
                    dialog_action("Cerrar", _close, kind="muted"),
                    _primary_btn("Actualizar ahora", PIcons.DOWNLOAD_SIMPLE, _on_start_update, height=36),
                ])
                return

            _show_result(False, res.error or "No se pudo aplicar la actualización.")
            _set_actions([
                dialog_action("Cerrar", _close, kind="muted"),
                _ghost_btn(
                    "Abrir en GitHub",
                    PIcons.ARROW_SQUARE_OUT,
                    lambda _ev: open_external(page, plan.notes_url or plan.asset_url),
                    height=34,
                ),
                _primary_btn("Reintentar", PIcons.ARROWS_CLOCKWISE, _on_start_update, height=36),
            ])

        spawn_task(_run())

    notes_link = ft.TextButton(
        content=ft.Row(
            controls=[
                app_icon(PIcons.ARROW_SQUARE_OUT, size=14, color=TEXT_MUTED),
                app_text(
                    "Ver notas de la versión en GitHub",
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
    )

    if plan.can_auto_update:
        initial_actions: list[ft.Control] = [
            dialog_action("Más tarde", _close, kind="muted"),
            _primary_btn("Actualizar ahora", PIcons.DOWNLOAD_SIMPLE, _on_start_update, height=36),
        ]
    else:
        initial_actions = [
            dialog_action("Cerrar", _close, kind="muted"),
            _primary_btn(
                "Abrir en GitHub",
                PIcons.ARROW_SQUARE_OUT,
                lambda _e: open_external(page, plan.asset_url or plan.notes_url),
                height=36,
            ),
        ]

    dlg = app_dialog(
        title="Actualización disponible",
        content=body_col,
        actions=initial_actions,
        width=_DIALOG_WIDTH,
        icon=PIcons.DOWNLOAD_SIMPLE,
        radius=RADIUS_SM,
    )
    dlg.on_dismiss = lambda _e: _clear_active()
    dlg_ref[0] = dlg

    try:
        setattr(page, "_update_dialog_active", dlg)
    except Exception:
        pass

    show_dialog(page, dlg)
    return dlg


__all__ = ["open_update_dialog"]
