"""ui/shell/registro_drawer.py — Cajón «REGISTRO»: telemetría y resumen de errores."""

from __future__ import annotations

import flet as ft

from core.i18n import t, tn
from core.transfer import TransferReport, _track_payload, kind_reason, report_headline
from ui.components.widgets import _ghost_btn, collapsible_drawer, notify, safe_update, tab_underline
from ui.theme.fonts import mono_family
from ui.theme.icons import PIcons
from ui.theme.tokens import FS_META, SPACE_1, SPACE_2, TEXT_MUTED


class _RegistroDrawer:
    """Adaptador de telemetría sobre ``collapsible_drawer`` («REGISTRO · N eventos»)."""

    def __init__(self, page: ft.Page) -> None:
        self._page = page
        self._tab = "log"
        self._log_lines: list[str] = []
        self._monitor_text = ft.Text(
            t("manage.log_drawer.no_active_ops"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
        )
        self._pm_text = ft.Text(
            t("manage.log_drawer.no_issues"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
        )
        self._log_list = ft.ListView(
            spacing=SPACE_1,
            auto_scroll=True,
            height=130,
        )
        self._tabs_wrap = ft.Container()
        self._body_panel = ft.Container(content=self._log_list)
        self._pm_export_btn = _ghost_btn(
            t("manage.log_drawer.export_report"),
            PIcons.EXPORT,
            lambda _: self._export_postmortem(),
            height=30,
        )
        self._pm_export_btn.visible = False
        # La ventana principal asigna el reporte y cómo reabrirlo.
        self.report = None
        self.on_view_report = None
        self._pm_report_btn = _ghost_btn(
            t("manage.progress.view_details"),
            PIcons.LIST,
            lambda _: self.on_view_report() if self.on_view_report else None,
            height=30,
        )
        self._pm_report_btn.visible = False
        self._pm_rows: list[dict] = []
        self._pm_meta: dict[str, object] = {}

        self._tabs_control = None

        def _render_tabs() -> None:
            if self._tabs_control is None:
                self._tabs_control = tab_underline(
                    [
                        ("log", t("manage.log_drawer.tab_log")),
                        ("monitor", t("manage.log_drawer.tab_monitor")),
                        ("postmortem", t("manage.log_drawer.tab_postmortem")),
                    ],
                    self._tab,
                    self._set_tab,
                )
                self._tabs_wrap.content = self._tabs_control
                return
            self._tabs_control.set_active(self._tab)

        self._render_tabs = _render_tabs
        _render_tabs()

        drawer_content = ft.Column(
            controls=[
                ft.Row(
                    [self._tabs_wrap, ft.Container(expand=True), self._pm_report_btn, self._pm_export_btn],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self._body_panel,
            ],
            spacing=SPACE_2,
            tight=True,
        )
        self.container = collapsible_drawer(
            t("manage.log_drawer.title"),
            tn("manage.log_drawer.events_one", "manage.log_drawer.events_other", 0),
            drawer_content,
            expanded=False,
        )
        # Referencias internas del collapsible_drawer para actualizar subtítulo y expansión
        col = self.container.content
        header = col.controls[0]
        self._subtitle_ctrl = header.content.controls[1]
        self._body_wrap = col.controls[1]
        self._caret_ctrl = header.content.controls[3]

    def _set_tab(self, key: str) -> None:
        self._tab = key
        self._render_tabs()
        if key == "log":
            self._body_panel.content = self._log_list
            self._pm_export_btn.visible = False
        elif key == "monitor":
            self._body_panel.content = self._monitor_text
            self._pm_export_btn.visible = False
        else:
            self._body_panel.content = self._pm_text
            self._pm_export_btn.visible = bool(self._pm_rows)
        self._pm_report_btn.visible = key == "postmortem" and self.report is not None
        safe_update(self._pm_report_btn)
        safe_update(self._tabs_wrap)
        safe_update(self._body_panel)
        safe_update(self._pm_export_btn)

    def _export_postmortem(self) -> None:
        if not self._pm_rows:
            notify(self._page, t("components.telemetry.export_empty"))
            return
        try:
            from datetime import datetime
            import json
            from services.authentication import TRANSFER_REPORTS_DIR

            out_dir = TRANSFER_REPORTS_DIR
            out_dir.mkdir(parents=True, exist_ok=True)
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = out_dir / f"postmortem_{stamp}.json"
            payload = {"meta": self._pm_meta, "failed": self._pm_rows}
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
            notify(self._page, t("manage.log_drawer.report_saved", path=out_path))
        except Exception as exc:  # noqa: BLE001
            notify(self._page, t("manage.log_drawer.report_export_error", error=exc), kind="error")

    def show_postmortem(self) -> None:
        self.container.visible = True
        self._body_wrap.visible = True
        self._caret_ctrl.value = PIcons.CARET_UP
        self._set_tab("postmortem")
        safe_update(self.container)
        safe_update(self._body_wrap)
        safe_update(self._caret_ctrl)

    def clear_postmortem(self) -> None:
        self._pm_rows = []
        self._pm_meta = {}
        self._pm_text.value = t("manage.log_drawer.no_issues")
        self._pm_export_btn.visible = False
        self.report = None
        self._pm_report_btn.visible = False
        safe_update(self._pm_report_btn)
        safe_update(self._pm_text)
        safe_update(self._pm_export_btn)

    def sync_mode(self) -> None:
        pass

    def update_counters(
        self,
        detected: int,
        candidates: int,
        processed: int,
        ok: int,
        not_found: int,
        errors: int = 0,
        *,
        eta_str: str = "",
        active_platform: str = "",
    ) -> None:
        parts = [
            t("manage.log_drawer.cnt_detected", val=detected or "—"),
            t("manage.log_drawer.cnt_candidates", val=candidates or "—"),
            t("manage.log_drawer.cnt_processed", val=processed or "—"),
            t("manage.log_drawer.cnt_ok", val=ok or "—"),
            t("manage.log_drawer.cnt_no_match", val=not_found or "—"),
            t("manage.log_drawer.cnt_errors", val=errors or "—"),
        ]
        if active_platform:
            parts.append(t("manage.log_drawer.cnt_platform", val=active_platform))
        if eta_str:
            parts.append(t("manage.log_drawer.cnt_eta", val=eta_str))
        val = " · ".join(parts)
        if self._monitor_text.value != val:
            self._monitor_text.value = val
            safe_update(self._monitor_text)

    def update_log(self, log_lines: list[str]) -> None:
        lines = list(log_lines or ())
        sub = tn("manage.log_drawer.events_one", "manage.log_drawer.events_other", len(lines))
        if self._subtitle_ctrl.value != sub:
            self._subtitle_ctrl.value = sub
            safe_update(self._subtitle_ctrl)
        if lines == self._log_lines:
            return
        self._log_lines = lines
        self._log_list.controls = [
            ft.Text(
                line,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("regular"),
                selectable=True,
            )
            for line in lines[-80:]
        ]
        safe_update(self._log_list)

    @staticmethod
    def _normalize_pm_row(item) -> dict[str, object]:
        if isinstance(item, dict):
            row = dict(item)
            reason = str(row.get("reason") or row.get("failure_reason") or "").strip()
            if not reason:
                reason = kind_reason(str(row.get("kind") or ""))
            row["reason"] = reason
            row.setdefault("name", "?")
            row.setdefault("artist", "?")
            return row
        if hasattr(item, "to_dict") and hasattr(item, "track"):
            row = dict(item.to_dict())
            reason = str(row.get("reason") or getattr(item.track, "failure_reason", "") or "").strip()
            if not reason:
                reason = kind_reason(str(row.get("kind") or ""))
            row["reason"] = reason
            return row
        row = _track_payload(item)
        reason = str(getattr(item, "reason", "") or getattr(item, "failure_reason", "") or "").strip()
        row["reason"] = reason
        return row

    def update_postmortem(
        self,
        failed_tracks,
        *,
        destination: str = "",
        confirmed: int = 0,
        attempted: int = 0,
        detected: int | None = None,
        elapsed_s: float = 0.0,
        title: str = "",
        playlist_url: str = "",
    ) -> None:
        total_attempted = int(detected if detected is not None else attempted)
        rows = [self._normalize_pm_row(item) for item in (failed_tracks or ())]
        self._pm_rows = rows
        self._pm_meta = {
            "destination": destination,
            "confirmed": confirmed,
            "attempted": total_attempted,
            "elapsed_s": elapsed_s,
            "title": title,
            "playlist_url": playlist_url,
        }
        no_detail = t("manage.log_drawer.pm_no_detail")
        preview = [
            f"• {r.get('name') or '?'} — {r.get('artist') or '?'} ({r.get('reason') or no_detail})"
            for r in rows[:20]
        ]
        figures = {"dest": destination or "—", "confirmed": confirmed, "attempted": total_attempted}
        if isinstance(self.report, TransferReport):
            summary = f"{figures['dest']} · {report_headline(self.report)}"
        elif rows:
            summary = t("manage.log_drawer.pm_summary_fail", failed=len(rows), **figures)
        elif confirmed < total_attempted:
            summary = t("manage.log_drawer.pm_summary_unconfirmed",
                        missing=total_attempted - confirmed, **figures)
        else:
            summary = t("manage.log_drawer.pm_summary_ok", **figures)
        self._pm_text.value = "\n".join([summary, *preview])
        self._pm_report_btn.visible = self.report is not None and self._tab == "postmortem"
        safe_update(self._pm_report_btn)
        self._pm_export_btn.visible = bool(rows) and self._tab == "postmortem"
        safe_update(self._pm_text)
        safe_update(self._pm_export_btn)
