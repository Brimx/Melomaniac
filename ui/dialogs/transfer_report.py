"""ui/transfer_report.py — Reporte de cierre y búsqueda de alternativas.

Se abre siempre al terminar una transferencia (DONE o ERROR). Reutiliza
los controles canónicos del proyecto: ``app_dialog``/``dialog_action``,
``app_text_field``, ``build_preview_row`` y ``_status_icon``.

Flujo:
    1. Cabecera con nombre, descripción, confirmadas/tiempo/faltantes.
    2. Incidencias agrupadas por motivo en ``ExpansionPanelList``.
    3. "Buscar" abre una consulta editable y muestra hasta 5 candidatos.
    4. "Insertar" añade la alternativa a la playlist recién creada y deja
       un evento ``resolution`` en el historial JSONL.
"""

from __future__ import annotations

from datetime import datetime

import flet as ft

from core.i18n import t
from core.models import Track
from core.transfer import (
    KIND_DEFAULT_REASON,
    KIND_LABELS,
    TransferIssue,
    TransferReport,
    append_resolution_log,
    format_elapsed,
    playlist_url,
    report_to_text,
)
from services.authentication import TRANSFER_HISTORY_JSONL, TRANSFER_REPORTS_DIR
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    _status_icon,
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    kicker,
    notify,
    open_external,
    paper_shadow,
)
from ui.dialogs.recovery_panel import (
    AlternativeSearchPanel,
    RecoveryCandidate,
    build_original_track_card,
    compute_match_score,
    default_search_query,
    track_from_entry,
)
from ui.theme.fonts import (
    FONT_HEADLINE,
    FONT_HEADLINE_BOLD,
    FONT_HEADLINE_SEMI,
    FONT_TEXT,
    mono_family,
)
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_LIGHT,
    BORDER_CONTROL,
    BORDER_ROW,
    ERROR_COL,
    FS_META,
    MOBILE_DIALOG_MARGIN,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARN_BG,
    WARN_BORDER,
    WARNING,
)

_KIND_ORDER = ("not_found", "revision", "api_rejected", "error")
_KIND_ICON_STATUS = {
    "not_found": "not_found",
    "revision": "revision_necesaria",
    "api_rejected": "error",
    "error": "error",
}


class TransferReportDialog:
    """AlertDialog de cierre con resumen, incidencias y búsqueda manual."""

    def __init__(self, page: ft.Page, state, report: TransferReport) -> None:
        self.page = page
        self.state = state
        self.report = report
        self._dlg: ft.AlertDialog | None = None
        # Sin expand: el cuerpo debe medir lo que ocupa y solo desplazarse
        # cuando las incidencias superan el alto máximo del diálogo.
        # El diálogo entero es scrollable (AlertDialog.scrollable): el cuerpo
        # debe medir su contenido, sin scroll propio ni alto fijo que deje huecos.
        self._body = ft.Column(spacing=SPACE_3, tight=True)
        self._view = "report"
        self._active_issue: TransferIssue | None = None
        self._search_panel: AlternativeSearchPanel | None = None
        self._last_query = ""

    # ── API pública ────────────────────────────────────────────────

    def show(self) -> None:
        self._render_report()
        actions: list[ft.Control] = [
            _ghost_btn(
                t("dialogs.transfer_report.export_btn"), PIcons.DOWNLOAD_SIMPLE, self._on_export,
                height=36,
            ),
        ]
        if self.report.playlist_id:
            actions.append(_ghost_btn(
                t("dialogs.transfer_report.open_playlist_btn"), PIcons.ARROW_SQUARE_OUT, self._on_open_playlist,
                height=36,
            ))
        phase = getattr(self.report, "recovery_phase", "")
        if phase in ("pending", "running", "prepared"):
            actions.append(_primary_btn(
                t("dialogs.transfer_report.resume_job"), None, self._on_resume, height=36,
            ))
        elif phase in ("submitted", "review") and self.report.playlist_id:
            actions.append(_primary_btn(
                t("dialogs.transfer_report.verify_job"), None, self._on_resume, height=36,
            ))
        actions.append(_primary_btn(t("dialogs.common.close"), None, self._on_close, height=36))
        # En compacto el cuerpo debe caber en la ventana: sin page= la
        # adaptación de app_dialog no se activa y un min_width fijo de 360 px
        # desborda en móvil, aplastando estadísticas y filas.
        from ui.mobile import is_compact

        body_width: float | None = None
        body_min_width = 360
        if is_compact(self.page):
            raw_w = float(getattr(self.page, "width", 0) or 0)
            body_width = max(
                240.0,
                (raw_w if raw_w > 0 else 390.0) - float(MOBILE_DIALOG_MARGIN),
            )
            body_min_width = 0
            # F1: en compacto las acciones van en rejilla 2×2 a todo el ancho
            # dentro del cuerpo, no apiladas a la derecha por AlertDialog.
            for _a in actions:
                _a.expand = True
                _a.height = 48
            _grid_rows = [
                ft.Row(
                    controls=actions[_i : _i + 2],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
                for _i in range(0, len(actions), 2)
            ]
            self._body.controls.append(
                ft.Column(controls=_grid_rows, spacing=SPACE_2, tight=True)
            )
            actions = []
        self._dlg = app_dialog(
            t("dialogs.transfer_report.title"),
            ft.Container(
                content=self._body,
                width=body_width,
                min_width=body_min_width,
                max_width=680,
            ),
            actions,
            width=None,
            icon=PIcons.CHECK_CIRCLE,
            scrollable=True,
            page=self.page,
        )
        self._dlg.on_dismiss = lambda _e: self._search_panel.close() if self._search_panel is not None else None
        show_dialog(self.page, self._dlg)

    # ── Vistas ─────────────────────────────────────────────────────

    def _render_report(self) -> None:
        self._view = "report"
        self._active_issue = None
        if self._search_panel is not None:
            self._search_panel.close()
        self._search_panel = None
        controls: list[ft.Control] = [
            self._build_header(),
            self._build_stats(),
        ]
        phase = getattr(self.report, "recovery_phase", "")
        if phase:
            key = "review_job" if self.report.verification_pending else "resume_job_hint"
            controls.append(self._build_warning_banner(t(f"dialogs.transfer_report.{key}")))
        elif self.report.status == "ERROR":
            controls.append(self._build_error_banner())
        missing = self.report.missing
        if missing:
            controls.append(kicker(t("dialogs.transfer_report.kicker_missing", count=len(missing))))
            controls.append(self._build_sections(missing))
        elif getattr(self.report, "verification_pending", False):
            controls.append(self._build_warning_banner(
                t("dialogs.transfer_report.verification_pending")
            ))
        elif self.report.confirmed < self.report.detected:
            controls.append(self._build_warning_banner(
                t(
                    "dialogs.transfer_report.unconfirmed_warning",
                    count=self.report.detected - self.report.confirmed,
                )
            ))
        else:
            controls.append(self._build_success_banner())
        self._body.controls = controls
        self._refresh()

    def _show_search(self, issue: TransferIssue) -> None:
        if not self.report.playlist_id or getattr(self.report, "recovery_phase", ""):
            notify(
                self.page,
                t("dialogs.transfer_report.no_dest_playlist"),
                kind="error",
            )
            return
        self._view = "search"
        self._active_issue = issue
        track = issue.track
        reason = issue.reason or t(f"dialogs.transfer_report.kind_reason_{issue.kind}")
        back_bar = ft.Row([
            app_icon_button(
                PIcons.ARROW_LEFT,
                size=16,
                icon_color=TEXT_MUTED,
                tooltip=t("dialogs.transfer_report.back_tooltip"),
                on_click=lambda _e: self._render_report(),
                width=28,
                height=28,
            ),
            app_text(t("dialogs.transfer_report.back_to_report"), size=11, color=TEXT_MUTED),
        ], spacing=SPACE_1)

        async def _search(query: str) -> list[Track]:
            return await self.state.search_candidates(
                self.report.destination, query, 5
            )

        async def _pick(cand: RecoveryCandidate) -> None:
            if self._search_panel is not None:
                self._last_query = self._search_panel.last_query
            await self._insert(cand.track)

        self._search_panel = AlternativeSearchPanel(
            self.page,
            track,
            reason=reason,
            search_fn=_search,
            on_select=_pick,
            search_label=t("dialogs.transfer_report.search_in_dest", dest=self.report.destination),
            hint_text=t("dialogs.recovery.search_hint"),
            action_label=t("dialogs.recovery.action_insert"),
            action_icon=PIcons.PLUS,
            header_controls=[back_bar],
            on_refresh=self._refresh,
        )
        self._last_query = self._search_panel.last_query
        self._body.controls = [self._search_panel]
        self._refresh()

    # ── Cabecera y resumen ─────────────────────────────────────────

    def _build_header(self) -> ft.Control:
        description = (self.report.description or "").strip() or t("dialogs.transfer_report.no_description")
        return ft.Container(
            content=ft.Column([
                app_text(
                    self.report.title or t("dialogs.transfer_report.untitled_playlist"),
                    size=16, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD,
                    max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                ),
                app_text(
                    description, size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT,
                    max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                ),
                app_text(
                    f"{self.report.destination} · {self.report.status}",
                    size=FS_META, color=TEXT_MUTED, font_family=mono_family("light"),
                ),
            ], spacing=SPACE_1, tight=True),
            padding=ft.Padding.all(10),
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=RADIUS_SM,
            shadow=paper_shadow(),
        )

    def _build_stats(self) -> ft.Control:
        def _stat(label: str, value: str, color: str) -> ft.Control:
            return ft.Container(
                content=ft.Column([
                    app_text(
                        value, size=18, color=color,
                        font_family=FONT_HEADLINE_BOLD,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    app_text(
                        label, size=FS_META, color=TEXT_MUTED,
                        font_family=FONT_HEADLINE,
                        text_align=ft.TextAlign.CENTER,
                    ),
                ], spacing=SPACE_0, tight=True,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER),
                expand=True,
                padding=ft.Padding.symmetric(horizontal=8, vertical=8),
                bgcolor=BG_INSET,
                border=ft.Border.all(1, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
            )

        missing = len(self.report.missing)
        verif_pending = bool(getattr(self.report, "verification_pending", False))
        stats = [
            _stat(
                t("dialogs.transfer_report.stat_confirmed"),
                t("dialogs.transfer_report.stat_pending") if verif_pending else str(self.report.confirmed),
                WARNING if verif_pending else SUCCESS,
            ),
            _stat(t("dialogs.transfer_report.stat_detected"), str(self.report.detected), ACCENT),
            _stat(t("dialogs.transfer_report.stat_time"), format_elapsed(self.report.elapsed_s), TEXT_PRIMARY),
            _stat(t("dialogs.transfer_report.stat_missing"), str(missing), WARNING if missing else SUCCESS),
        ]
        from ui.mobile import is_compact

        if is_compact(self.page):
            # 2×2: en una sola fila cada tarjeta queda demasiado estrecha y
            # las etiquetas se parten letra a letra.
            return ft.Column([
                ft.Row(stats[:2], spacing=SPACE_2),
                ft.Row(stats[2:], spacing=SPACE_2),
            ], spacing=SPACE_2, tight=True)
        return ft.Row(stats, spacing=SPACE_2)

    def _build_success_banner(self) -> ft.Control:
        return ft.Container(
            content=ft.Row([
                app_icon(PIcons.CHECK_CIRCLE, color=SUCCESS, size=18, fill=True),
                app_text(
                    t("dialogs.transfer_report.all_confirmed"),
                    size=11, color=SUCCESS, font_family=FONT_TEXT, expand=True,
                ),
            ], spacing=SPACE_2),
            padding=SPACE_3,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            shadow=paper_shadow(),
        )

    def _build_warning_banner(self, message: str) -> ft.Control:
        return ft.Container(
            content=ft.Row([
                app_icon(PIcons.WARNING_CIRCLE, color=WARNING, size=18, fill=True),
                app_text(
                    message, size=FS_META, color=WARNING,
                    font_family=FONT_TEXT, expand=True,
                ),
            ], spacing=SPACE_2),
            padding=SPACE_3,
            bgcolor=WARN_BG,
            border=ft.Border.all(1, WARN_BORDER),
            border_radius=RADIUS_SHARP,
        )

    def _build_error_banner(self) -> ft.Control:
        return self._build_warning_banner(
            t("dialogs.transfer_report.interrupted_warning")
        )

    # ── Incidencias ────────────────────────────────────────────────

    def _build_sections(self, missing: list[TransferIssue]) -> ft.Control:
        panels: list[ft.ExpansionPanel] = []
        for kind in _KIND_ORDER:
            group = [issue for issue in missing if issue.kind == kind]
            if not group:
                continue
            kind_lbl = t(f"dialogs.transfer_report.kind_{kind}")
            header = ft.ListTile(
                leading=_status_icon(_KIND_ICON_STATUS[kind]),
                title=app_text(
                    f"{kind_lbl} ({len(group)})",
                    size=11, color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE_SEMI,
                ),
                dense=True,
            )
            panels.append(ft.ExpansionPanel(
                header=header,
                content=ft.Container(
                    content=ft.Column(
                        [self._build_issue_row(issue) for issue in group],
                        spacing=SPACE_0, tight=True,
                    ),
                    padding=ft.Padding.only(left=6, right=6, bottom=6),
                ),
                bgcolor=BG_SURFACE,
                expanded=(kind == "not_found"),
                can_tap_header=True,
            ))
        return ft.ExpansionPanelList(
            controls=panels,
            elevation=0,
            divider_color=BORDER_LIGHT,
            expand_icon_color=TEXT_MUTED,
            spacing=SPACE_2,
        )

    def _build_issue_row(self, issue: TransferIssue) -> ft.Control:
        track = issue.track
        reason = issue.reason or t(f"dialogs.transfer_report.kind_reason_{issue.kind}")
        search = dialog_action(
            t("dialogs.recovery.search_btn"),
            lambda _e: self._show_search(issue),
            kind="primary",
            icon=PIcons.MAGNIFYING_GLASS,
        )
        search.visible = not bool(getattr(self.report, "recovery_phase", ""))
        return ft.Container(
            content=ft.Row([
                _status_icon(_KIND_ICON_STATUS[issue.kind]),
                ft.Column([
                    app_text(
                        track.name, size=12, color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE_SEMI,
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    app_text(
                        f"{track.artist} · {reason}",
                        size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT,
                        max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ], spacing=SPACE_0, tight=True, expand=True),
                search,
            ], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            padding=ft.Padding.symmetric(horizontal=6, vertical=4),
            border=ft.Border.only(bottom=ft.BorderSide(0.4, BORDER_ROW)),
        )

    # ── Inserción ──────────────────────────────────────────────────

    async def _insert(self, track: Track) -> None:
        issue = self._active_issue
        if issue is None or not self.report.playlist_id:
            return
        if self._search_panel is not None:
            self._search_panel.set_status(t("dialogs.transfer_report.inserting", name=track.name[:40]))
        try:
            ok, message = await self.state.add_track_to_remote(
                self.report.destination, self.report.playlist_id, track.id
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            ok, message = False, str(exc)
        if not ok:
            if self._search_panel is not None:
                self._search_panel.set_status(
                    t("dialogs.transfer_report.insert_failed", error=message), kind="error"
                )
            return
        issue.resolved = True
        self.report.confirmed = min(
            self.report.confirmed + 1, self.report.detected
        )
        try:
            self.state.remember_resolution(
                issue.track.name, issue.track.artist,
                self.report.destination, track.id, isrc=track.isrc, source=issue.track,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.state.log(t("dialogs.transfer_report.log_cache_failed", error=exc))
        try:
            append_resolution_log(
                self.report, issue, track, TRANSFER_HISTORY_JSONL,
                query=self._last_query,
            )
        except OSError as exc:
            self.state.log(t("dialogs.transfer_report.log_resolution_failed", error=exc))
        self.state.log(
            t("dialogs.transfer_report.log_alternative_added", original=issue.track.name[:36], replacement=track.name[:36])
        )
        notify(self.page, t("dialogs.transfer_report.added_to_playlist", name=track.name))
        self._render_report()
        try:
            self.state.notify()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    # ── Acciones ───────────────────────────────────────────────────

    def _on_export(self, _e=None) -> None:
        try:
            TRANSFER_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            path = TRANSFER_REPORTS_DIR / f"transfer_report_{stamp}.txt"
            path.write_text(report_to_text(self.report), encoding="utf-8")
            notify(self.page, t("dialogs.transfer_report.report_saved", path=path))
        except OSError as exc:
            notify(self.page, t("dialogs.transfer_report.export_failed", error=exc), kind="error")

    def _on_open_playlist(self, _e=None) -> None:
        url = playlist_url(self.report.destination, self.report.playlist_id)
        if not url:
            notify(self.page, t("dialogs.transfer_report.no_playlist_url"), kind="error")
            return
        # En Android `webbrowser.open` no abre nada y no lanza error; el helper
        # del proyecto usa ft.UrlLauncher/page.launch_url y cae a webbrowser
        # solo en escritorio.
        open_external(self.page, url)

    async def _on_resume(self, e) -> None:
        self._on_close(e)
        await self.state.resume_transfer(self.report.recovery_id)
        if getattr(self.report, "recovery_phase", "") in ("submitted", "review"):
            if self.state.last_report is not None:
                self.report = self.state.last_report
                self.show()

    def _on_close(self, _e=None) -> None:
        if self._search_panel is not None:
            self._search_panel.close()
        close_dialog(self.page, self._dlg)

    # ── Utilidades ─────────────────────────────────────────────────

    def _refresh(self) -> None:
        try:
            self._body.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        try:
            self.page.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
