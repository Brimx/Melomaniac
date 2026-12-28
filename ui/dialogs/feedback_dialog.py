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
from core.i18n import t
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
from ui.components.dialogs import apply_glass_dialog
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
    scaled_font_size,
    scaled_height,
    set_button_text,
    spawn_task,
    ui_scale_factor,
)
from ui.mobile import is_compact
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    ACTION_BTN_H,
    BG_INSET,
    BG_LIST,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    ERROR_COL,
    FS_BODY,
    FS_META,
    FS_ROW,
    FS_SM,
    ON_ACCENT,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_7,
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
    android_diag_loader: Callable[[], Any] | None = None,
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
    compact = is_compact(page)
    scale = ui_scale_factor(page=page) if compact else 1.0

    def metric(base: float) -> float:
        return round(base * scale, 1)

    def text_size(base: int) -> float:
        return max(FS_META, metric(scaled_font_size(base, page=page)))

    def form_text(value: str, *, size: int = FS_SM, **kwargs: Any) -> ft.Text:
        control = app_text(value, size=size, **kwargs)
        control.size = text_size(size)
        return control

    def form_field(*, size: int = FS_SM, font_family: str = FONT_TEXT, **kwargs: Any) -> ft.TextField:
        return app_text_field(
            text_size=text_size(size),
            text_style=ft.TextStyle(size=text_size(size), font_family=font_family, color=TEXT_PRIMARY),
            label_style=ft.TextStyle(size=text_size(FS_META), font_family=FONT_HEADLINE, color=TEXT_MUTED),
            hint_style=ft.TextStyle(size=text_size(FS_META), color=TEXT_MUTED),
            content_padding=ft.Padding.symmetric(horizontal=metric(SPACE_3), vertical=metric(SPACE_2)),
            **kwargs,
        )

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
        lbl = form_text(
            t(f"dialogs.feedback.type_{key}"),
            size=FS_SM,
            color=TEXT_MUTED,
            font_family=FONT_HEADLINE,
            text_align=ft.TextAlign.CENTER,
        )
        chip_labels[key] = lbl
        chip_containers[key] = ft.Container(
            content=lbl,
            alignment=ft.Alignment.CENTER,
            bgcolor=BG_INSET,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            min_height=metric(SPACE_7) if compact else None,
            padding=ft.Padding.symmetric(horizontal=metric(SPACE_2), vertical=metric(SPACE_1 if compact else SPACE_2)),
            ink=True,
            expand=True,
            on_click=lambda _e, k=key: _on_select_tipo(k),
        )

    _style_tipo_chips()
    tipo_row = ft.Row(
        controls=[chip_containers[k] for k in FEEDBACK_TYPES],
        spacing=metric(SPACE_2),
    )

    msg_field = form_field(
        label=t("dialogs.feedback.msg_label"),
        hint_text=t("dialogs.feedback.msg_hint"),
        multiline=True,
        min_lines=3 if compact else 4,
        max_lines=7,
    )

    counter_text = form_text(
        t("dialogs.feedback.counter", current=0, max=FEEDBACK_MAX_MESSAGE_CHARS, min=FEEDBACK_MIN_MESSAGE_CHARS),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
        text_align=ft.TextAlign.RIGHT,
    )

    # ── Consentimiento y previsualización editable ─────────────────────
    diagnostic_label = t("dialogs.feedback.include_diag_label")
    include_ctx_cb = ft.Checkbox(
        semantics_label=diagnostic_label,
        value=True,
        active_color=ACCENT,
    )
    diagnostic_label_button = ft.Container(content=form_text(diagnostic_label), expand=True, ink=True)
    diagnostic_option = ft.Row(
        controls=[include_ctx_cb, diagnostic_label_button],
        spacing=metric(SPACE_1),
    )

    env_summary_text = form_text(
        ctx.format_summary(),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
    )

    last_action_field = form_field(
        label=t("dialogs.feedback.last_action_label"),
        value=ctx.ultima_accion,
        size=FS_META,
        font_family=mono_family("regular"),
    )

    log_preview_field = form_field(
        label=t("dialogs.feedback.log_preview_label"),
        value=ctx.log_tail,
        hint_text=t("dialogs.feedback.log_preview_hint"),
        multiline=True,
        min_lines=3,
        max_lines=5,
        size=FS_META,
        font_family=mono_family("regular"),
    )

    preview_panel = ft.Container(
        visible=False,
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=metric(SPACE_3),
        content=ft.Column(
            controls=[
                env_summary_text,
                last_action_field,
                log_preview_field,
                form_text(
                    t("dialogs.feedback.privacy_note"),
                    size=FS_META,
                    color=TEXT_MUTED,
                ),
            ],
            spacing=metric(SPACE_2),
            tight=True,
        ),
    )

    toggle_preview_btn = ft.TextButton(
        disabled=False,
        content=ft.Row(
            controls=[
                app_icon(PIcons.CARET_RIGHT, size=metric(FS_BODY), color=TEXT_MUTED),
                form_text(
                    t("dialogs.feedback.preview_diag_btn"),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                    expand=True,
                ),
            ],
            spacing=metric(SPACE_1),
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    # ── Banner de estado (enviando / éxito / error) ────────────────────
    # Row normal (sin wrap=True): los mensajes usan expand=True y un Wrap
    # de Flutter rechaza hijos Expanded pintando ErrorWidget en release.
    status_row = ft.Row(
        controls=[],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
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
                form_text(message, color=TEXT_PRIMARY, expand=True),
            ]
        elif kind == "success":
            border_col = SUCCESS
            controls: list[ft.Control] = [
                app_icon(PIcons.CHECK_CIRCLE, size=16, color=SUCCESS),
                form_text(message, color=SUCCESS, expand=True),
            ]
            if issue_url:
                controls.append(
                    _ghost_btn(
                        t("dialogs.feedback.view_issue_btn"),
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
                form_text(message, color=ERROR_COL, expand=True),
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
                msg_ok = t("dialogs.feedback.duplicate_issue", issue=num_str)
            else:
                msg_ok = t("dialogs.feedback.success_issue", issue=num_str)
            _set_status("success", msg_ok, issue_url=res.issue_url)
            set_button_text(submit_btn, t("dialogs.feedback.sent_btn"), icon=PIcons.CHECK)
            submit_btn.disabled = True
            safe_update(submit_btn)
        else:
            _set_status("error", res.error or t("dialogs.feedback.send_error"))
            set_button_text(submit_btn, t("dialogs.feedback.retry_btn"), icon=PIcons.ARROWS_CLOCKWISE)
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
        counter_text.value = t(
            "dialogs.feedback.counter",
            current=length,
            max=FEEDBACK_MAX_MESSAGE_CHARS,
            min=FEEDBACK_MIN_MESSAGE_CHARS,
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

    def _on_diagnostic_label_click(e: Any) -> None:
        include_ctx_cb.value = not include_ctx_cb.value
        safe_update(include_ctx_cb)
        _on_include_ctx_change(e)

    def _on_toggle_preview(_e: Any) -> None:
        preview_open[0] = not preview_open[0]
        preview_panel.visible = preview_open[0]
        _sync_preview_caret()
        safe_update(toggle_preview_btn)
        safe_update(preview_panel)

    msg_field.on_change = _update_counter
    include_ctx_cb.on_change = _on_include_ctx_change
    diagnostic_label_button.on_click = _on_diagnostic_label_click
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
                notify(page, t("dialogs.feedback.copied_notice"), kind="success")
            except Exception as exc:
                notify(page, t("dialogs.feedback.copy_failed", error=exc), kind="error")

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
        t("dialogs.feedback.open_github_btn"),
        PIcons.ARROW_SQUARE_OUT,
        _on_open_github_issue,
        height=ACTION_BTN_H,
    )
    open_gh_btn.tooltip = t("dialogs.feedback.open_github_tooltip")

    fallback_actions = [
        _ghost_btn(t("dialogs.feedback.copy_report_btn"), PIcons.EXPORT, _on_copy_report, height=ACTION_BTN_H),
        open_gh_btn,
        _ghost_btn(t("dialogs.feedback.discussions_btn"), PIcons.GLOBE, _on_open_discussions, height=ACTION_BTN_H),
    ]
    fallback_bar = ft.Container(
        bgcolor=BG_LIST,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=metric(SPACE_3), vertical=metric(SPACE_2)),
        content=ft.Column(
            controls=[
                form_text(
                    t("dialogs.feedback.manual_alternatives"),
                    size=FS_META,
                    color=TEXT_MUTED,
                ),
                ft.Column(fallback_actions, spacing=metric(SPACE_2), horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
                if compact else ft.Row(fallback_actions, spacing=SPACE_2, wrap=True),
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
                t("dialogs.feedback.min_chars_error", min=FEEDBACK_MIN_MESSAGE_CHARS),
            )
            return
        if len(raw_msg) > FEEDBACK_MAX_MESSAGE_CHARS:
            _set_status(
                "error",
                t("dialogs.feedback.max_chars_error", max=FEEDBACK_MAX_MESSAGE_CHARS),
            )
            return

        _set_page_attr(page, "_feedback_sending", True)
        _set_page_attr(page, "_feedback_last_result", None)
        _set_page_attr(page, "_feedback_result_pending", False)
        submit_btn.disabled = True
        set_button_text(submit_btn, t("dialogs.feedback.sending_btn"))
        safe_update(submit_btn)
        _set_status("loading", t("dialogs.feedback.sending_status"))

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
        t("dialogs.feedback.submit_btn"),
        PIcons.CHECK,
        _on_submit,
        height=ACTION_BTN_H,
    )
    close_btn = (
        _ghost_btn(t("dialogs.common.close"), None, _on_close, height=ACTION_BTN_H)
        if compact else dialog_action(t("dialogs.common.close"), _on_close, kind="muted")
    )

    # Restaurar estado si ya hay un envío en curso o un resultado pendiente
    _set_page_attr(page, "_feedback_on_done", _apply_result)
    if bool(getattr(page, "_feedback_sending", False)):
        submit_btn.disabled = True
        set_button_text(submit_btn, t("dialogs.feedback.sending_btn"))
        _set_status("loading", t("dialogs.feedback.sending_status"))
    elif bool(getattr(page, "_feedback_result_pending", False)):
        pending_res = getattr(page, "_feedback_last_result", None)
        _set_page_attr(page, "_feedback_result_pending", False)
        if isinstance(pending_res, FeedbackResult):
            _apply_result(pending_res)

    # ── Cuerpo scrollable del diálogo ──────────────────────────────────
    format_hint = form_text(
        t("dialogs.feedback.format_hint"), size=FS_META, color=TEXT_MUTED, expand=None if compact else True,
    )
    message_help = (
        ft.Column([format_hint, counter_text], spacing=metric(SPACE_1), horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        if compact else ft.Row([format_hint, counter_text], alignment=ft.MainAxisAlignment.SPACE_BETWEEN)
    )
    body_col = ft.Column(
        controls=[
            form_text(
                t("dialogs.feedback.intro_note"),
                size=FS_SM,
                color=TEXT_MUTED,
            ),
            tipo_row,
            msg_field,
            message_help,
            ft.Column(
                controls=[diagnostic_option, toggle_preview_btn, preview_panel],
                spacing=metric(SPACE_1),
                tight=True,
            ),
            status_box,
            fallback_bar,
        ],
        spacing=metric(SPACE_3),
        tight=True,
        scroll=None if compact else ft.ScrollMode.AUTO,
    )

    body_wrap = ft.Container(
        content=body_col,
        max_height=None if compact else _DIALOG_MAX_H,
    )

    dlg = app_dialog(
        title=ft.Row(
            [
                app_icon(PIcons.QUESTION, size=metric(FS_ROW), color=ACCENT),
                form_text(t("dialogs.feedback.title"), size=FS_BODY, font_family=FONT_HEADLINE_BOLD, expand=True),
            ],
            spacing=metric(SPACE_2),
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        content=body_wrap,
        actions=[close_btn, submit_btn],
        width=_DIALOG_WIDTH,
        icon=PIcons.QUESTION,
        radius=RADIUS_SM,
        page=page,
    )
    if compact:
        dlg.title_padding = ft.Padding.only(left=SPACE_4, top=SPACE_4, right=SPACE_4)
        for button in (*dlg.actions, *fallback_actions):
            button.height = scaled_height(ACTION_BTN_H, page=page)
            label = button.content.controls[-1] if isinstance(button.content, ft.Row) else button.content
            label.size = text_size(label._base_font_size)
    dlg.on_dismiss = _detach_dialog
    dlg_ref[0] = dlg

    _set_page_attr(page, "_feedback_dialog_active", dlg)
    # Sin show_dialog(): volvería a encoger los botones ya escalados arriba.
    apply_glass_dialog(page, dlg)
    page.show_dialog(dlg)

    if callable(android_diag_loader):
        async def _enrich_android_diag() -> None:
            try:
                diag = await android_diag_loader()
            except Exception:
                return
            if not isinstance(diag, dict) or not diag:
                return
            if getattr(page, "_feedback_dialog_active", None) is not dlg:
                return
            updated = collect_context(
                log_lines=log_lines,
                last_action=last_action,
                android_diag=diag,
            )
            ctx.so = updated.so
            env_summary_text.value = ctx.format_summary()
            if (log_preview_field.value or "") == ctx.log_tail and updated.log_tail:
                ctx.log_tail = updated.log_tail
                log_preview_field.value = updated.log_tail
            safe_update(preview_panel)

        spawn_task(_enrich_android_diag())

    return dlg


__all__ = ["open_feedback_dialog"]
