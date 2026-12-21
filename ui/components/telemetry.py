"""TelemetryDrawer — panel de monitoreo, consola y post-mortem"""
from __future__ import annotations

import flet as ft

from core.i18n import t
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_SEMI, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    BG_PANEL, BG_HOVER, BORDER_LIGHT, BORDER_MUTED,
    ACCENT, SUCCESS, ERROR_COL,
    TEXT_PRIMARY, TEXT_MUTED, DECOR_LINE,
    FS_META, MOTION_PANEL_MS,
    RADIUS_SHARP, RADIUS_SM, SPACE_0, SPACE_1,
)

_TELE_HANDLE_H      = 35
_TELE_PANEL_H       = 300
_TELE_OVERLAY_MIN_W = 400
_TELE_OVERLAY_MAX_W = 560
_TELE_OVERLAY_DEF_W = 480
_TELE_DOCKED_MIN    = 700
_TELE_ANIM          = ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.DECELERATE)


class TelemetryDrawer:
    """
    DOCKED   (window >= 700 px): panel integrado en la columna del sidebar.
    OVERLAY  (window < 700 px): handle de 35 px anclado al fondo del sidebar;
      al hacer clic el panel se expande hacia la derecha via page.overlay.
    """

    _TAB_KEYS = (
        "components.telemetry.tab_monitor",
        "components.telemetry.tab_console",
        "components.telemetry.tab_postmortem",
    )
    _DEFAULT_TAB = 1  # Consola

    def __init__(self, page: ft.Page, sidebar_width: int = 300) -> None:
        self.page          = page
        self.sidebar_width = sidebar_width
        self._open         = False

        self._d_log   = ft.ListView(spacing=SPACE_0, expand=True)
        self._o_log   = ft.ListView(spacing=SPACE_0, expand=True)
        self._d_pm    = ft.ListView(spacing=SPACE_0, expand=True)
        self._o_pm    = ft.ListView(spacing=SPACE_0, expand=True)
        self._d_pm_ph = self._mk_placeholder()
        self._o_pm_ph = self._mk_placeholder()
        self._d_cnts = self._mk_cnts()
        self._o_cnts = self._mk_cnts()

        self._last_failed: list = []
        self._pm_meta:     dict = {}
        # Firmas para evitar reconstruir listas cuando el estado no cambió.
        self._counter_sig: tuple | None = None
        self._log_snapshot: tuple[str, ...] | None = None
        self._pm_signature: tuple | None = None

        d_body, self._d_panels, self._d_tab_btns = self._build_body(
            self._d_cnts, self._d_log, self._d_pm, self._d_pm_ph)
        o_body, self._o_panels, self._o_tab_btns = self._build_body(
            self._o_cnts, self._o_log, self._o_pm, self._o_pm_ph)

        self.container = ft.Container(
            content=d_body,
            bgcolor=BG_PANEL,
            border=ft.Border.all(0.8, BORDER_LIGHT),
            border_radius=RADIUS_SM,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            height=_TELE_PANEL_H,
            min_height=220,
            max_height=_TELE_PANEL_H,
            visible=True,
        )

        self._overlay_panel = ft.Container(
            content=o_body,
            left=sidebar_width, bottom=0,
            width=0, height=_TELE_PANEL_H,
            min_width=0,
            max_width=_TELE_OVERLAY_MAX_W,
            min_height=_TELE_PANEL_H,
            max_height=_TELE_PANEL_H,
            bgcolor=BG_PANEL,
            border=ft.Border(
                top=ft.BorderSide(0.8, BORDER_LIGHT),
                right=ft.BorderSide(0.8, BORDER_LIGHT),
            ),
            border_radius=ft.BorderRadius.only(top_right=12),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            animate_size=_TELE_ANIM,
        )

        self._arrow = app_icon(PIcons.ARROW_RIGHT, color=DECOR_LINE, size=14)
        self.handle = ft.Container(
            content=ft.Row(
                controls=[
                    ft.Container(width=15, height=2, bgcolor=DECOR_LINE, border_radius=RADIUS_SHARP, opacity=0.5),
                    ft.Container(width=5),
                    ft.Container(width=15, height=2, bgcolor=DECOR_LINE, border_radius=RADIUS_SHARP, opacity=0.5),
                    ft.Container(width=6),
                    self._arrow,
                ],
                spacing=SPACE_0,
                alignment=ft.MainAxisAlignment.CENTER,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            width=80, height=_TELE_HANDLE_H,
            bottom=0, left=0,
            bgcolor=BG_PANEL,
            border_radius=ft.BorderRadius.only(top_left=12, top_right=12),
            border=ft.Border(
                top=ft.BorderSide(0.8, BORDER_LIGHT),
                left=ft.BorderSide(0.8, BORDER_LIGHT),
                right=ft.BorderSide(0.8, BORDER_LIGHT),
            ),
            on_click=self._toggle,
            ink=True,
            alignment=ft.Alignment.CENTER,
            visible=False,
        )

    @staticmethod
    def _mk_placeholder() -> ft.Text:
        """Placeholder único para Post-Mortem vacío. Evita duplicar ft.Text."""
        return ft.Text(t("components.telemetry.empty_postmortem"), size=FS_META, color=TEXT_MUTED,
                       font_family=FONT_TEXT, opacity=0.6,
                       text_align=ft.TextAlign.CENTER)

    def _mk_cnts(self) -> dict:
        def _t(color):
            return ft.Text("—", size=11, color=color, font_family=mono_family(), opacity=1.0)
        return {
            "detected":   _t(TEXT_MUTED),
            "candidates": _t(TEXT_MUTED),
            "processed":  _t(ACCENT),
            "confirmed":  _t(SUCCESS),
            "rejected":   _t(ERROR_COL),
        }

    def _log_pairs(self):
        """Pares (log_docked, log_overlay). Un solo punto para iterar vistas."""
        return (self._d_log, self._o_log)

    def _pm_pairs(self):
        """Pares (lista, placeholder) docked/overlay."""
        return ((self._d_pm, self._d_pm_ph), (self._o_pm, self._o_pm_ph))

    def _cnt_pairs(self):
        return (self._d_cnts, self._o_cnts)

    def _build_body(self, cnts, log_list, pm_list, pm_ph) -> tuple:
        def _crow(label, val_node):
            return ft.Row([
                ft.Text(label, size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE, opacity=1.0),
                ft.Container(expand=True),
                val_node,
            ], spacing=SPACE_0)

        panel_monitor = ft.Container(
            content=ft.Column([
                _crow(t("components.telemetry.cnt_detected"),   cnts["detected"]),
                _crow(t("components.telemetry.cnt_candidates"), cnts["candidates"]),
                _crow(t("components.telemetry.cnt_processed"),  cnts["processed"]),
                _crow(t("components.telemetry.cnt_confirmed"),  cnts["confirmed"]),
                _crow(t("components.telemetry.cnt_rejected"),   cnts["rejected"]),
            ], spacing=SPACE_1),
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            expand=True, visible=(self._DEFAULT_TAB == 0),
        )
        panel_consola = ft.Container(
            content=log_list,
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            expand=True, visible=(self._DEFAULT_TAB == 1),
        )
        export_btn = ft.Container(
            content=ft.Row([
                app_icon(PIcons.DOWNLOAD_SIMPLE, size=11, color=ACCENT),
                ft.Text(t("components.telemetry.export_txt"), size=FS_META, color=ACCENT, font_family=FONT_HEADLINE, opacity=1.0),
            ], spacing=SPACE_1, tight=True),
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            border_radius=RADIUS_SM,
            border=ft.Border.all(0.8, ACCENT),
            on_click=lambda _: self._do_export(),
            ink=True,
        )
        panel_postmortem = ft.Container(
            content=ft.Column([
                ft.Stack([
                    ft.Container(content=pm_ph, alignment=ft.Alignment.CENTER, expand=True),
                    pm_list,
                ], expand=True),
                ft.Container(
                    content=ft.Row([export_btn], alignment=ft.MainAxisAlignment.END),
                    padding=ft.Padding.only(right=4, bottom=4, top=2),
                ),
            ], spacing=SPACE_0, expand=True),
            padding=ft.Padding.symmetric(horizontal=6, vertical=6),
            expand=True, visible=(self._DEFAULT_TAB == 2),
        )
        panels = [panel_monitor, panel_consola, panel_postmortem]

        tab_btns: list[ft.Container] = []
        for i, tab_key in enumerate(self._TAB_KEYS):
            active = (i == self._DEFAULT_TAB)
            btn = ft.Container(
                content=ft.Text(
                    t(tab_key), size=FS_META,
                    color=TEXT_PRIMARY if active else TEXT_MUTED,
                    font_family=(FONT_HEADLINE_SEMI if active else FONT_HEADLINE),
                    opacity=1.0,
                ),
                padding=ft.Padding.symmetric(horizontal=8, vertical=5),
                border_radius=ft.BorderRadius.only(top_left=5, top_right=5),
                bgcolor=BG_HOVER if active else ft.Colors.TRANSPARENT,
                border=ft.Border(bottom=ft.BorderSide(
                    1.5 if active else 0, ACCENT if active else ft.Colors.TRANSPARENT
                )),
                ink=True,
            )
            tab_btns.append(btn)

        def _make_on_click(idx, _panels, _btns):
            def _on_click(_):
                self._switch_to_tab(idx, _panels, _btns)
                target = self.container if _panels is self._d_panels else self._overlay_panel
                try:
                    if target is not None and target.page is not None:
                        target.update()
                        return
                except Exception:
                    pass
                self.page.update()
            return _on_click

        for i, btn in enumerate(tab_btns):
            btn.on_click = _make_on_click(i, panels, tab_btns)

        tab_row = ft.Container(
            content=ft.Row(tab_btns, spacing=SPACE_1),
            border=ft.Border(bottom=ft.BorderSide(0.8, BORDER_MUTED)),
            padding=ft.Padding.only(left=6, right=6, top=4, bottom=0),
        )
        body = ft.Column(controls=[tab_row, ft.Stack(controls=panels, expand=True)], spacing=SPACE_0, expand=True)
        return body, panels, tab_btns

    def _switch_to_tab(self, idx: int, panels: list, btns: list) -> None:
        for j, (p, b) in enumerate(zip(panels, btns)):
            is_sel = (j == idx)
            p.visible        = is_sel
            b.bgcolor        = BG_HOVER if is_sel else ft.Colors.TRANSPARENT
            b.content.color  = TEXT_PRIMARY if is_sel else TEXT_MUTED
            b.content.font_family = FONT_HEADLINE_SEMI if is_sel else FONT_HEADLINE
            b.border = ft.Border(bottom=ft.BorderSide(
                1.5 if is_sel else 0, ACCENT if is_sel else ft.Colors.TRANSPARENT
            ))

    def show_postmortem(self) -> None:
        self._switch_to_tab(2, self._d_panels, self._d_tab_btns)
        self._switch_to_tab(2, self._o_panels, self._o_tab_btns)
        h = self.page.height or 720
        if h < _TELE_DOCKED_MIN and not self._open:
            self._open_overlay()
        else:
            self.page.update()

    def clear_postmortem(self) -> None:
        self._last_failed = []
        self._pm_meta     = {}
        self._pm_signature = None
        for lst, ph in self._pm_pairs():
            lst.controls.clear()
            ph.visible = True

    def _snack(self, msg: str) -> None:
        from ui.components.widgets import notify
        notify(self.page, msg)

    def _do_export(self) -> None:
        import datetime as _dt
        from services.authentication import TRANSFER_REPORTS_DIR

        tracks = self._last_failed
        if not tracks:
            self._snack(t("components.telemetry.export_empty"))
            return
        meta = self._pm_meta
        stamp = _dt.datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = TRANSFER_REPORTS_DIR / f"postmortem_{stamp}.txt"
        elapsed = meta.get("elapsed_s") or 0
        lines = [
            f"{t('components.telemetry.report_header')}\n",
            f"{t('components.telemetry.report_date', date=_dt.datetime.now().isoformat())}\n",
            f"{t('components.telemetry.report_dest', dest=meta.get('destination', '?'))}\n",
            f"{t('components.telemetry.report_playlist', title=meta.get('title', '?'))}\n",
            f"{t('components.telemetry.report_time', time=f'{int(elapsed // 60):02d}:{int(elapsed % 60):02d}')}\n",
            f"{t('components.telemetry.report_summary', confirmed=meta.get('confirmed', 0), detected=meta.get('detected', 0))}\n\n",
        ]
        for track in tracks:
            reason = (getattr(track, "failure_reason", "") or "").strip()
            lines.append(f"{track.name} | {track.artist} | {reason or '—'}\n")
        try:
            TRANSFER_REPORTS_DIR.mkdir(parents=True, exist_ok=True)
            with open(log_path, "w", encoding="utf-8") as f:
                f.writelines(lines)
            self._snack(t("components.telemetry.export_saved", path=log_path))
        except OSError as exc:
            self._snack(t("components.telemetry.export_error", error=exc))

    def sync_mode(self) -> None:
        h      = self.page.height or 720
        docked = h >= _TELE_DOCKED_MIN
        if docked:
            self.container.visible = True
            self.handle.visible    = False
            if self._open:
                self._close_overlay()
        else:
            self.container.visible = False
            self.handle.visible    = True

    def _toggle(self, _=None) -> None:
        if self._open:
            self._close_overlay()
        else:
            self._open_overlay()

    def _open_overlay(self) -> None:
        self._open = True
        if self._overlay_panel not in self.page.overlay:
            self.page.overlay.append(self._overlay_panel)
        self._overlay_panel.min_width = _TELE_OVERLAY_MIN_W
        self._overlay_panel.width = _TELE_OVERLAY_DEF_W
        self._arrow.value = PIcons.ARROW_LEFT
        self.page.update()

    def _close_overlay(self) -> None:
        self._open                    = False
        self._overlay_panel.min_width = 0
        self._overlay_panel.width     = 0
        self._arrow.value             = PIcons.ARROW_RIGHT
        if self._overlay_panel in self.page.overlay:
            try:
                self.page.overlay.remove(self._overlay_panel)
            except ValueError:
                pass
        self.page.update()

    def update_counters(self, detected: int, candidates: int, processed: int,
                        confirmed: int, rejected: int) -> None:
        signature = (detected, candidates, processed, confirmed, rejected)
        if signature == self._counter_sig:
            return
        self._counter_sig = signature

        def _f(n): return str(n) if n else "—"
        for c in self._cnt_pairs():
            c["detected"].value   = _f(detected)
            c["candidates"].value = _f(candidates)
            c["processed"].value  = _f(processed)
            c["confirmed"].value  = _f(confirmed)
            c["rejected"].value   = _f(rejected)

    def update_log(self, log_lines: list[str]) -> None:
        snapshot = tuple(log_lines[-80:])
        if snapshot == self._log_snapshot:
            return
        self._log_snapshot = snapshot
        for lst in self._log_pairs():
            lst.controls.clear()
            for line in snapshot:
                col = (SUCCESS if "[SUCCESS]" in line else ERROR_COL if "[ERROR]" in line else TEXT_MUTED)
                lst.controls.append(
                    ft.Text(
                        f"› {line}", size=FS_META, color=col,
                        font_family=mono_family(), opacity=1.0,
                        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
                        tooltip=line,
                    )
                )

    def update_postmortem(self, failed_tracks, *, destination="", confirmed=0,
                          detected=0, elapsed_s=0.0, title="") -> None:
        failed = list(failed_tracks)
        signature = (
            tuple(
                (
                    getattr(t, "id", ""),
                    getattr(t, "name", ""),
                    getattr(t, "artist", ""),
                    (getattr(t, "failure_reason", "") or "").strip(),
                )
                for t in failed
            ),
            destination, confirmed, detected, elapsed_s, title,
        )
        if signature == self._pm_signature:
            return
        self._pm_signature = signature
        self._last_failed = failed
        self._pm_meta = dict(
            destination=destination, confirmed=confirmed, detected=detected,
            elapsed_s=elapsed_s, title=title,
        )
        has = bool(self._last_failed)
        for lst, ph in self._pm_pairs():
            lst.controls.clear()
            ph.visible = not has
            for track in self._last_failed:
                reason = (getattr(track, "failure_reason", "") or "").strip()
                label  = f"✗  {track.name}  —  {track.artist}"
                if reason:
                    label += f"  ·  {reason[:48]}"
                lst.controls.append(
                    ft.Text(label, size=FS_META, color=ERROR_COL, font_family=mono_family(), opacity=1.0)
                )
