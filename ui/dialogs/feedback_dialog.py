"""
ui/dialogs/feedback_dialog.py — Diálogo de feedback in-app (F2)
═══════════════════════════════════════════════════════════════
Formulario ligero para reportar bugs, proponer ideas o hacer preguntas sin
exigir cuenta de GitHub. Incluye consentimiento explícito, previsualización
editable del contexto técnico ya redactado, envío asíncrono con PoW y respaldo
offline (copiar informe + enlaces a GitHub Issues y Discussions).
"""

from __future__ import annotations

from typing import Any, Callable, Sequence

import flet as ft

from core.config import (
    FEEDBACK_MAX_MESSAGE_CHARS,
    FEEDBACK_MIN_MESSAGE_CHARS,
    REPO_DISCUSSIONS_URL,
)
from services.feedback_client import (
    FEEDBACK_TYPES,
    FEEDBACK_TYPE_LABELS,
    FeedbackContext,
    FeedbackResult,
    build_github_issue_url,
    collect_context,
    format_fallback_report,
    submit_feedback,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    open_external,
    safe_update,
    set_button_text,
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
    ON_ACCENT,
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

_DIALOG_WIDTH = 560
_DIALOG_MAX_H = 540


def _ensure_clipboard(page: ft.Page) -> ft.Clipboard:
    """Obtiene o registra una instancia única de ``ft.Clipboard`` en ``page.services``."""
    existing = getattr(page, "_clipboard_service", None)
    if isinstance(existing, ft.Clipboard):
        return existing
    clip = ft.Clipboard()
    services = getattr(page, "services", None)
    if isinstance(services, list):
        services.append(clip)
    try:
        setattr(page, "_clipboard_service", clip)
    except Exception:
        pass
    return clip


def _has_open_modal_dialog(page: ft.Page) -> bool:
    """Devuelve True si ya existe otro diálogo modal abierto en ``page``."""
    update_dlg = getattr(page, "_update_dialog_active", None)
    if update_dlg is not None and bool(getattr(update_dlg, "open", False)):
        return True
    overlay = getattr(page, "overlay", None)
    if isinstance(overlay, (list, tuple)):
        for ctrl in overlay:
            if isinstance(ctrl, ft.AlertDialog) and bool(getattr(ctrl, "open", False)):
                return True
    page_dlg = getattr(page, "dialog", None)
    if isinstance(page_dlg, ft.AlertDialog) and bool(getattr(page_dlg, "open", False)):
        return True
    return False


def _set_page_attr(page: ft.Page, name: str, value: Any) -> None:
    try:
        setattr(page, name, value)
    except Exception:
        pass


def open_feedback_dialog(
    page: ft.Page,
    *,
    log_lines: Sequence[str] | None = None,
    last_action: str = "",
    on_log: Callable[[str], None] | None = None,
) -> ft.AlertDialog | None:
    """Abre el diálogo modal de feedback in-app, evitando instancias duplicadas."""
    active_dlg = getattr(page, "_feedback_dialog_active", None)
    if active_dlg is not None and bool(getattr(active_dlg, "open", False)):
        return active_dlg

    if _has_open_modal_dialog(page):
        return None

    ctx = collect_context(log_lines=log_lines, last_action=last_action)
    selected_tipo: list[str] = ["bug"]
    sent_ok: list[bool] = [False]
    preview_open: list[bool] = [False]

    # ── Selector compacto de tipo (3 chips con tokens OLED, sin pills) ─
    chip_containers: dict[str, ft.Container] = {}
    chip_labels: dict[str, ft.Text] = {}

    def _style_tipo_chips() -> None:
        current = selected_tipo[0]
        for key, box in chip_containers.items():
            is_active = key == current
            box.bgcolor = ACCENT if is_active else BG_INSET
            box.border = ft.Border.all(1, ACCENT if is_active else BORDER_CONTROL)
            chip_labels[key].color = ON_ACCENT if is_active else TEXT_MUTED

    def _on_select_tipo(key: str) -> None:
        if key not in FEEDBACK_TYPE_LABELS or key == selected_tipo[0]:
            return
        selected_tipo[0] = key
        _style_tipo_chips()
        safe_update(tipo_row)

    for key in FEEDBACK_TYPES:
        lbl = app_text(
            FEEDBACK_TYPE_LABELS[key],
            size=FS_SM,
            color=TEXT_MUTED,
            font_family=FONT_HEADLINE,
        )
        chip_labels[key] = lbl
        chip_containers[key] = ft.Container(
            content=lbl,
            alignment=ft.Alignment.CENTER,
            bgcolor=BG_INSET,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            ink=True,
            expand=True,
            on_click=lambda _e, k=key: _on_select_tipo(k),
        )

    _style_tipo_chips()
    tipo_row = ft.Row(
        controls=[chip_containers[k] for k in FEEDBACK_TYPES],
        spacing=SPACE_2,
    )

    msg_field = app_text_field(
        label="Describe qué pasó o qué propones",
        hint_text=(
            "Primera línea = título breve del reporte.\n"
            "Puedes añadir opcionalmente:\n"
            "Esperaba: ...\n"
            "Pasos: ..."
        ),
        multiline=True,
        min_lines=4,
        max_lines=7,
    )

    counter_text = app_text(
        f"0 / {FEEDBACK_MAX_MESSAGE_CHARS} (mín. {FEEDBACK_MIN_MESSAGE_CHARS})",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("light"),
    )

    # ── Consentimiento y previsualización editable ─────────────────────
    include_ctx_cb = ft.Checkbox(
        label="Adjuntar diagnóstico técnico (entorno y log reciente)",
        value=False,
        active_color=ACCENT,
        label_style=ft.TextStyle(color=TEXT_PRIMARY, size=FS_SM, font_family=FONT_TEXT),
    )

    env_summary_text = app_text(
        ctx.format_summary(),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("light"),
    )

    last_action_field = app_text_field(
        label="Última acción (editable)",
        value=ctx.ultima_accion,
        text_size=FS_META,
        text_style=ft.TextStyle(font_family=mono_family("light"), color=TEXT_PRIMARY, size=FS_META),
    )

    log_preview_field = app_text_field(
        label="Log reciente redactado (editable)",
        value=ctx.log_tail,
        hint_text="Sin líneas recientes en el log.",
        multiline=True,
        min_lines=3,
        max_lines=5,
        text_size=FS_META,
        text_style=ft.TextStyle(font_family=mono_family("light"), color=TEXT_PRIMARY, size=FS_META),
    )

    preview_panel = ft.Container(
        visible=False,
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=SPACE_3,
        content=ft.Column(
            controls=[
                env_summary_text,
                last_action_field,
                log_preview_field,
                app_text(
                    "Privacidad: tokens, cookies, rutas de usuario y correos se ocultan "
                    "automáticamente. El log reciente puede contener nombres de pistas o "
                    "playlists; revísalo en esta previsualización antes de enviarlo.",
                    size=FS_META,
                    color=TEXT_MUTED,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )

    toggle_preview_btn = ft.TextButton(
        disabled=True,
        content=ft.Row(
            controls=[
                app_icon(PIcons.CARET_RIGHT, size=14, color=TEXT_MUTED),
                app_text(
                    "Previsualizar / editar diagnóstico",
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                ),
            ],
            tight=True,
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    # ── Banner de estado (enviando / éxito / error) ────────────────────
    status_row = ft.Row(
        controls=[],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        wrap=True,
    )
    status_box = ft.Container(
        visible=False,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=status_row,
    )

    # ── Helpers de estado interno ──────────────────────────────────────
    def _current_context() -> FeedbackContext:
        return FeedbackContext(
            version=ctx.version,
            so=ctx.so,
            arch=ctx.arch,
            canal=ctx.canal,
            idioma=ctx.idioma,
            log_tail=log_preview_field.value or "",
            ultima_accion=last_action_field.value or "",
        )

    def _set_status(
        kind: str,
        message: str,
        *,
        issue_url: str = "",
    ) -> None:
        if kind == "loading":
            border_col = BORDER_CONTROL
            status_row.controls = [
                ft.ProgressRing(width=14, height=14, stroke_width=2, color=ACCENT),
                app_text(message, size=FS_SM, color=TEXT_PRIMARY),
            ]
        elif kind == "success":
            border_col = SUCCESS
            controls: list[ft.Control] = [
                app_icon(PIcons.CHECK_CIRCLE, size=16, color=SUCCESS),
                app_text(message, size=FS_SM, color=SUCCESS, expand=True),
            ]
            if issue_url:
                controls.append(
                    _ghost_btn(
                        "Ver issue",
                        PIcons.ARROW_SQUARE_OUT,
                        lambda _e, u=issue_url: open_external(page, u),
                        height=30,
                    )
                )
            status_row.controls = controls
        elif kind == "error":
            border_col = ERROR_COL
            status_row.controls = [
                app_icon(PIcons.WARNING_CIRCLE, size=16, color=ERROR_COL),
                app_text(message, size=FS_SM, color=ERROR_COL, expand=True),
            ]
        else:
            status_box.visible = False
            safe_update(status_box)
            return

        status_box.border = ft.Border.all(1, border_col)
        status_box.visible = True
        safe_update(status_box)

    def _apply_result(res: FeedbackResult) -> None:
        if res.ok:
            sent_ok[0] = True
            num_str = f" #{res.issue_number}" if res.issue_number is not None else ""
            if res.duplicate:
                msg_ok = f"Este reporte ya existía (Issue{num_str})."
            else:
                msg_ok = f"¡Gracias! Reporte registrado (Issue{num_str})."
            _set_status("success", msg_ok, issue_url=res.issue_url)
            set_button_text(submit_btn, "Enviado", icon=PIcons.CHECK)
            submit_btn.disabled = True
            safe_update(submit_btn)
        else:
            _set_status("error", res.error or "No se pudo enviar el reporte.")
            set_button_text(submit_btn, "Reintentar", icon=PIcons.ARROWS_CLOCKWISE)
            submit_btn.disabled = False
            safe_update(submit_btn)

    def _update_counter(_e: Any = None) -> None:
        text = (msg_field.value or "").strip()
        length = len(text)
        if length > FEEDBACK_MAX_MESSAGE_CHARS:
            col = ERROR_COL
        elif 0 < length < FEEDBACK_MIN_MESSAGE_CHARS:
            col = WARNING
        else:
            col = TEXT_MUTED
        counter_text.value = (
            f"{length} / {FEEDBACK_MAX_MESSAGE_CHARS} (mín. {FEEDBACK_MIN_MESSAGE_CHARS})"
        )
        counter_text.color = col
        safe_update(counter_text)

    def _sync_preview_caret() -> None:
        row = toggle_preview_btn.content
        if isinstance(row, ft.Row) and row.controls:
            row.controls[0].value = PIcons.CARET_DOWN if preview_open[0] else PIcons.CARET_RIGHT

    def _on_include_ctx_change(_e: Any) -> None:
        enabled = bool(include_ctx_cb.value)
        toggle_preview_btn.disabled = not enabled
        if not enabled and preview_open[0]:
            preview_open[0] = False
            preview_panel.visible = False
            _sync_preview_caret()
        safe_update(toggle_preview_btn)
        safe_update(preview_panel)

    def _on_toggle_preview(_e: Any) -> None:
        preview_open[0] = not preview_open[0]
        preview_panel.visible = preview_open[0]
        _sync_preview_caret()
        safe_update(toggle_preview_btn)
        safe_update(preview_panel)

    msg_field.on_change = _update_counter
    include_ctx_cb.on_change = _on_include_ctx_change
    toggle_preview_btn.on_click = _on_toggle_preview

    # ── Acciones de respaldo sin backend ───────────────────────────────
    def _on_copy_report(_e: Any) -> None:
        report_text = format_fallback_report(
            selected_tipo[0],
            msg_field.value or "",
            _current_context(),
            include_context=bool(include_ctx_cb.value),
        )

        async def _copy() -> None:
            try:
                clip = _ensure_clipboard(page)
                await clip.set(report_text)
                notify(page, "Informe copiado al portapapeles.", kind="success")
            except Exception as exc:
                notify(page, f"No se pudo copiar al portapapeles: {exc}", kind="error")

        spawn_task(_copy())

    def _on_open_github_issue(_e: Any) -> None:
        url = build_github_issue_url(
            selected_tipo[0],
            msg_field.value or "",
            _current_context(),
            include_context=bool(include_ctx_cb.value),
        )
        open_external(page, url)

    def _on_open_discussions(_e: Any) -> None:
        open_external(page, REPO_DISCUSSIONS_URL)

    open_gh_btn = _ghost_btn(
        "Abrir en GitHub",
        PIcons.ARROW_SQUARE_OUT,
        _on_open_github_issue,
        height=32,
    )
    open_gh_btn.tooltip = "Abre un borrador de issue público en GitHub en tu navegador"

    fallback_bar = ft.Container(
        bgcolor=BG_LIST,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=ft.Column(
            controls=[
                app_text(
                    "Alternativas manuales (sin depender del servidor; «Abrir en GitHub» abre un borrador público):",
                    size=FS_META,
                    color=TEXT_MUTED,
                ),
                ft.Row(
                    controls=[
                        _ghost_btn("Copiar informe", PIcons.EXPORT, _on_copy_report, height=32),
                        open_gh_btn,
                        _ghost_btn(
                            "Discussions",
                            PIcons.GLOBE,
                            _on_open_discussions,
                            height=32,
                        ),
                    ],
                    spacing=SPACE_2,
                    wrap=True,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )

    # ── Envío al Worker y estado compartido en page ────────────────────
    dlg_ref: list[ft.AlertDialog | None] = [None]

    def _detach_dialog(_e: Any = None) -> None:
        if getattr(page, "_feedback_dialog_active", None) is dlg_ref[0]:
            _set_page_attr(page, "_feedback_dialog_active", None)
        if getattr(page, "_feedback_on_done", None) is _apply_result:
            _set_page_attr(page, "_feedback_on_done", None)

    def _on_close(_e: Any = None) -> None:
        _detach_dialog()
        close_dialog(page, dlg_ref[0])

    def _on_submit(_e: Any) -> None:
        if bool(getattr(page, "_feedback_sending", False)) or sent_ok[0]:
            return
        raw_msg = (msg_field.value or "").strip()
        if len(raw_msg) < FEEDBACK_MIN_MESSAGE_CHARS:
            _set_status(
                "error",
                f"Escribe al menos {FEEDBACK_MIN_MESSAGE_CHARS} caracteres para enviar el reporte.",
            )
            return
        if len(raw_msg) > FEEDBACK_MAX_MESSAGE_CHARS:
            _set_status(
                "error",
                f"El mensaje excede el límite de {FEEDBACK_MAX_MESSAGE_CHARS} caracteres.",
            )
            return

        _set_page_attr(page, "_feedback_sending", True)
        _set_page_attr(page, "_feedback_last_result", None)
        _set_page_attr(page, "_feedback_result_pending", False)
        submit_btn.disabled = True
        set_button_text(submit_btn, "Enviando…")
        safe_update(submit_btn)
        _set_status("loading", "Completando verificación y enviando reporte…")

        tipo_snap = selected_tipo[0]
        include_snap = bool(include_ctx_cb.value)
        ctx_snap = _current_context()

        async def _send() -> None:
            try:
                res = await submit_feedback(
                    tipo_snap,
                    raw_msg,
                    ctx_snap,
                    include_context=include_snap,
                )
            finally:
                _set_page_attr(page, "_feedback_sending", False)

            _set_page_attr(page, "_feedback_last_result", res)
            if res.ok and callable(on_log):
                num_str = f" #{res.issue_number}" if res.issue_number is not None else ""
                try:
                    on_log(f"[INFO] Feedback enviado correctamente{num_str}.")
                except Exception:
                    pass

            cb = getattr(page, "_feedback_on_done", None)
            if callable(cb):
                _set_page_attr(page, "_feedback_result_pending", False)
                cb(res)
            else:
                _set_page_attr(page, "_feedback_result_pending", True)

        spawn_task(_send())

    submit_btn = _primary_btn(
        "Enviar reporte",
        PIcons.CHECK,
        _on_submit,
        height=36,
    )
    close_btn = dialog_action("Cerrar", _on_close, kind="muted")

    # Restaurar estado si ya hay un envío en curso o un resultado pendiente
    _set_page_attr(page, "_feedback_on_done", _apply_result)
    if bool(getattr(page, "_feedback_sending", False)):
        submit_btn.disabled = True
        set_button_text(submit_btn, "Enviando…")
        _set_status("loading", "Completando verificación y enviando reporte…")
    elif bool(getattr(page, "_feedback_result_pending", False)):
        pending_res = getattr(page, "_feedback_last_result", None)
        _set_page_attr(page, "_feedback_result_pending", False)
        if isinstance(pending_res, FeedbackResult):
            _apply_result(pending_res)

    # ── Cuerpo scrollable del diálogo ──────────────────────────────────
    body_col = ft.Column(
        controls=[
            app_text(
                "Si envías el reporte, el mensaje se publicará en un issue de GitHub. "
                "El diagnóstico solo se adjunta si lo activas.",
                size=FS_SM,
                color=TEXT_MUTED,
            ),
            tipo_row,
            msg_field,
            ft.Row(
                controls=[
                    app_text(
                        "Primera línea = título. Bloques opcionales: «Esperaba:» y «Pasos:».",
                        size=FS_META,
                        color=TEXT_MUTED,
                        expand=True,
                    ),
                    counter_text,
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Column(
                controls=[include_ctx_cb, toggle_preview_btn, preview_panel],
                spacing=SPACE_1,
                tight=True,
            ),
            status_box,
            fallback_bar,
        ],
        spacing=SPACE_3,
        tight=True,
        scroll=ft.ScrollMode.AUTO,
    )

    body_wrap = ft.Container(
        content=body_col,
        max_height=_DIALOG_MAX_H,
    )

    dlg = app_dialog(
        title="Enviar feedback (F2)",
        content=body_wrap,
        actions=[close_btn, submit_btn],
        width=_DIALOG_WIDTH,
        icon=PIcons.QUESTION,
        radius=RADIUS_SM,
    )
    dlg.on_dismiss = _detach_dialog
    dlg_ref[0] = dlg

    _set_page_attr(page, "_feedback_dialog_active", dlg)
    show_dialog(page, dlg)
    return dlg


__all__ = ["open_feedback_dialog"]
