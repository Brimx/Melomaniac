"""ui/shell/main_layout.py — Controlador de layout principal de Gestión y ensamblaje raíz."""

from __future__ import annotations

import asyncio

import flet as ft

from core.config import EXPORT_DEST_LABEL
from core.i18n import t, tn
from core.models import LoadState, TransferState
from core.transfer import KIND_DEFAULT_REASON, _track_payload
from ui.components.skeletons import PreviewSkeletonRow, SkeletonRow
from ui.components.song_row import ITEM_H
from ui.components.widgets import (
    _ghost_btn,
    app_text_field,
    collapsible_drawer,
    empty_state,
    input_border,
    kicker,
    notify,
    safe_update,
    set_button_text,
    status_chip,
    tab_underline,
    table_header,
)
from ui.shell.nav_rail import SYNC_MODULE_IDX, build_nav_rail
from ui.shell.sidebar import build_sidebar, platform_icon
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_DEEP,
    BG_INSET,
    BG_INPUT,
    BG_LIST,
    BG_PANEL,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    CHIP_BG,
    DECOR_LINE,
    ERROR_COL,
    FS_META,
    FS_SEC,
    FS_SM,
    MOTION_PANEL_MS,
    ON_ACCENT,
    RADIUS_NONE,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_5,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TRACK_POSITION_W,
)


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
            font_family=mono_family("light"),
        )
        self._pm_text = ft.Text(
            t("manage.log_drawer.no_issues"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("light"),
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
                    [self._tabs_wrap, ft.Container(expand=True), self._pm_export_btn],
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
                font_family=mono_family("light"),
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
                reason = KIND_DEFAULT_REASON.get(str(row.get("kind") or ""), "")
            row["reason"] = reason
            row.setdefault("name", "?")
            row.setdefault("artist", "?")
            return row
        if hasattr(item, "to_dict") and hasattr(item, "track"):
            row = dict(item.to_dict())
            reason = str(row.get("reason") or getattr(item.track, "failure_reason", "") or "").strip()
            if not reason:
                reason = KIND_DEFAULT_REASON.get(str(row.get("kind") or ""), "")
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
        if not rows:
            self._pm_text.value = t(
                "manage.log_drawer.pm_summary_ok",
                dest=destination or "—",
                confirmed=confirmed,
                attempted=total_attempted,
            )
        else:
            no_detail = t("manage.log_drawer.pm_no_detail")
            preview = [
                f"• {r.get('name') or '?'} — {r.get('artist') or '?'} ({r.get('reason') or no_detail})"
                for r in rows[:20]
            ]
            self._pm_text.value = (
                t(
                    "manage.log_drawer.pm_summary_fail",
                    dest=destination or "—",
                    confirmed=confirmed,
                    attempted=total_attempted,
                    failed=len(rows),
                )
                + "\n"
                + "\n".join(preview)
            )
        self._pm_export_btn.visible = bool(rows) and self._tab == "postmortem"
        safe_update(self._pm_text)
        safe_update(self._pm_export_btn)


def compute_contextual_actions_state(
    state, *, net_blocked: bool = False
) -> dict[str, dict[str, object]]:
    """Calcula visibilidad, estado habilitado y tooltip de la barra contextual.

    Mantiene la regla de 2.10: mostrar/habilitar solo acciones aplicables a la
    fuente cargada (por ejemplo, ocultar ``Descargar`` si todas las pistas ya
    son archivos de audio locales en disco, y ocultar la barra completa cuando
    no hay playlist cargada).
    """
    tracks = list(getattr(state, "tracks", []) or [])
    load_state = getattr(state, "load_state", LoadState.IDLE)
    is_ready = load_state == LoadState.READY and len(tracks) > 0
    is_transferring = getattr(state, "transfer_state", TransferState.IDLE) == TransferState.RUNNING
    download_busy = getattr(state, "download_state", TransferState.IDLE) == TransferState.RUNNING
    all_local_audio = bool(tracks) and all(bool(getattr(t, "source_path", "")) for t in tracks)

    return {
        "transfer": {
            "visible": is_ready,
            "disabled": (not is_ready) or is_transferring or net_blocked,
            "tooltip": (
                t("manage.ctx_bar.transfer_running_tooltip")
                if is_transferring
                else (
                    t("manage.ctx_bar.net_blocked_tooltip")
                    if net_blocked
                    else t("manage.sidebar.transfer_btn_tooltip")
                )
            ),
        },
        "organize": {
            "visible": is_ready,
            "disabled": not is_ready,
            "tooltip": t("manage.ctx_bar.organize_tooltip"),
        },
        "split": {
            "visible": is_ready,
            "disabled": not is_ready,
            "tooltip": t("manage.ctx_bar.split_tooltip"),
        },
        "reorganize": {
            "visible": is_ready,
            "disabled": not is_ready,
            "tooltip": t("manage.ctx_bar.reorganize_tooltip"),
        },
        "download": {
            "visible": is_ready and not all_local_audio,
            "disabled": (not is_ready) or all_local_audio,
            "tooltip": (
                t("manage.ctx_bar.download_queue_tooltip")
                if download_busy
                else t("manage.ctx_bar.download_tooltip")
            ),
        },
        "export": {
            "visible": is_ready,
            "disabled": not is_ready,
            "tooltip": t("manage.ctx_bar.export_tooltip"),
        },
    }


def _make_segmented_control(
    current: str,
    options: list[tuple[str, str]],
    *,
    dd_width: int,
    on_change=None,
) -> ft.Control:
    """Construye un control segmentado afilado (``app_segmented_toggle``)."""
    from ui.components.widgets import app_segmented_toggle

    del dd_width
    return app_segmented_toggle(options, current, on_change=on_change, height=34)


class LayoutController:
    """Controlador de construcción y sincronización de layout para ``PlaylistManagerUI``."""

    def __init__(self, ui) -> None:
        self._ui = ui
        self._last_chip_counts: tuple[int, int, int] | None = None
        self._last_footer_btn_label: str | None = None
        self._telemetry_manual_open: bool | None = None
        self._last_telemetry_xfer_state: TransferState = TransferState.IDLE

    def _make_order_segmented(self, current: str, on_change=None) -> ft.Control:
        """Control segmentado para elegir Artista-Título vs Título-Artista."""
        return _make_segmented_control(
            current,
            [
                ("artist-title", t("manage.paste.order_artist_title")),
                ("title-artist", t("manage.paste.order_title_artist")),
            ],
            dd_width=200,
            on_change=on_change,
        )

    def _make_mode_segmented(self, current: str, on_change=None) -> ft.Control:
        """Control segmentado Lista|Doble|Preview."""
        return _make_segmented_control(
            current,
            [
                ("lista", t("manage.mode.list")),
                ("doble", t("manage.mode.dual")),
                ("preview", t("manage.mode.preview")),
            ],
            dd_width=180,
            on_change=on_change,
        )

    def _make_cono_empty(self, title: str, subtitle: str, visible: bool = True) -> ft.Container:
        """Empty con icono para placeholders de módulo y preview."""
        return ft.Container(
            bgcolor=BG_LIST,
            content=ft.Column(
                controls=[
                    ft.Container(
                        content=app_icon(PIcons.WRENCH, size=52, color=DECOR_LINE),
                        bgcolor=CHIP_BG,
                        border=ft.Border.all(0.8, BORDER_LIGHT),
                        border_radius=RADIUS_SM,
                        padding=ft.Padding.all(20),
                    ),
                    ft.Text(
                        title,
                        size=18,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE_BOLD,
                        opacity=1.0,
                    ),
                    ft.Text(
                        subtitle,
                        size=12,
                        color=TEXT_MUTED,
                        font_family=FONT_TEXT,
                        opacity=1.0,
                        text_align=ft.TextAlign.CENTER,
                    ),
                    ft.Text(
                        t("manage.common.in_development"),
                        size=11,
                        color=TEXT_MUTED,
                        font_family=FONT_TEXT,
                        opacity=0.8,
                    ),
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=SPACE_2,
            ),
            alignment=ft.Alignment.CENTER,
            visible=visible,
            expand=True,
        )

    def _build_sidebar(self) -> None:
        build_sidebar(self._ui)

    def _build_content(self) -> None:
        ui = self._ui
        self._build_mode_bar()
        header_bar = self._build_content_header()
        ui._contextual_bar = self._build_contextual_bar()
        ui._catalog_panel = ui._catalog.build_catalog_panel()
        ui._col_headers = self._build_col_headers()
        self._build_list_and_preview_panels()
        ui._telemetry = _RegistroDrawer(ui.page)
        ui._telemetry.container.visible = False
        self._assemble_content_area(header_bar, ui._col_headers)

    def _build_contextual_bar(self) -> ft.Container:
        """Barra contextual unificada encima de la tabla."""
        from ui.theme.tokens import ACTION_BTN_H

        ui = self._ui
        ui._ctx_organize_btn = _ghost_btn(
            t("manage.ctx_bar.organize"), PIcons.SLIDERS_HORIZONTAL, ui._on_organize, height=ACTION_BTN_H
        )
        ui._ctx_split_btn = _ghost_btn(
            t("manage.ctx_bar.split"), PIcons.GIT_BRANCH, ui._on_split, height=ACTION_BTN_H
        )
        ui._ctx_reorganize_btn = _ghost_btn(
            t("manage.ctx_bar.reorganize"), PIcons.ARROWS_CLOCKWISE, ui._on_reorganize, height=ACTION_BTN_H, disabled=True
        )
        ui._organize_btn = ui._ctx_organize_btn
        ui._split_btn = ui._ctx_split_btn
        ui._reorganize_btn = ui._ctx_reorganize_btn
        ui._ctx_action_buttons = {
            "transfer": ui._transfer_btn,
            "organize": ui._ctx_organize_btn,
            "split": ui._ctx_split_btn,
            "reorganize": ui._ctx_reorganize_btn,
            "download": ui._ctx_download_btn,
            "export": ui._ctx_export_btn,
        }

        actions_row = ft.Row(
            controls=[
                ui._mode_seg,
                ui._merge_btn,
                ui._ctx_organize_btn,
                ui._ctx_reorganize_btn,
                ui._ctx_split_btn,
                ui._division_popup,
                ui._edit_division_btn,
            ],
            spacing=SPACE_2,
            wrap=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        ui._mode_seg.visible = False
        ui._status_chips_row = ft.Row(
            controls=[
                status_chip(t("manage.chips.ready", count=0), kind="ok"),
                status_chip(t("manage.chips.review", count=0), kind="warn"),
                status_chip(t("manage.chips.no_match", count=0), kind="err"),
            ],
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            visible=False,
        )
        right_row = ft.Row(
            controls=[
                ui._search_field,
                ui._select_all_chk,
                ui._status_chips_row,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        bar = ft.Container(
            content=ft.Row(
                controls=[actions_row, ft.Container(expand=True), right_row],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=BG_PANEL,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            visible=False,
        )
        ui._contextual_bar = bar
        self._apply_contextual_actions_state(compute_contextual_actions_state(ui.state))
        return bar

    def _apply_contextual_actions_state(
        self, states: dict[str, dict[str, object]]
    ) -> None:
        """Aplica visibilidad, habilitación, tooltips y sincroniza las 3 franjas."""
        buttons = getattr(self._ui, "_ctx_action_buttons", {})
        any_visible = False
        for key, btn in buttons.items():
            spec = states.get(key)
            if not spec:
                continue
            vis = bool(spec.get("visible", True))
            btn.visible = vis
            if vis:
                any_visible = True
            btn.disabled = bool(spec.get("disabled", False))
            tip = str(spec.get("tooltip", "") or "")
            if tip:
                btn.tooltip = tip
        catalog_open = bool(getattr(self._ui, "_catalog_open", False))
        bar = getattr(self._ui, "_contextual_bar", None)
        if bar is not None:
            bar.visible = any_visible and not catalog_open
        sb_sec = getattr(self._ui, "_sidebar_actions_section", None)
        sb_div = getattr(self._ui, "_sidebar_actions_divider", None)
        if sb_sec is not None:
            sb_sec.visible = any_visible and not catalog_open
        if sb_div is not None:
            sb_div.visible = any_visible and not catalog_open
        self._sync_workflow_ui(states)

    def _build_content_header(self) -> ft.Container:
        ui = self._ui

        def _make_step_tab(num: str, label: str):
            num_txt = ft.Text(
                num,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("light"),
                opacity=1.0,
            )
            lbl_txt = ft.Text(
                label,
                size=FS_SM,
                color=TEXT_MUTED,
                font_family=FONT_HEADLINE,
                opacity=1.0,
            )
            box = ft.Container(
                content=ft.Row(
                    controls=[num_txt, lbl_txt],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                expand=True,
                bgcolor=BG_PANEL,
                border=ft.Border(bottom=ft.BorderSide(2, BORDER_MUTED)),
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            )
            return box, num_txt, lbl_txt

        step_specs = [
            ("01", t("manage.steps.source")),
            ("02", t("manage.steps.review")),
            ("03", t("manage.steps.dest")),
            ("04", t("manage.steps.transfer")),
        ]
        ui._step_items = [_make_step_tab(n, lbl) for n, lbl in step_specs]
        ui._steps_strip = ft.Row(
            controls=[box for box, _, _ in ui._step_items],
            spacing=SPACE_0,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        ui._playlist_title = ft.Text(
            t("manage.header.load_playlist"),
            size=FS_SEC,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            opacity=1.0,
        )
        ui._track_count = ft.Text(
            "", size=FS_SM, color=TEXT_MUTED, font_family=mono_family("light"), opacity=1.0
        )
        from ui.theme.tokens import ACTION_BTN_H

        ui._search_field = app_text_field(
            hint_text=t("manage.header.search_hint"),
            prefix_icon=PIcons.MAGNIFYING_GLASS,
            width=210,
            height=ACTION_BTN_H,
            content_padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=0),
            clearable=True,
            on_change=ui._on_search_change,
        )
        ui._merge_btn = _ghost_btn(
            t("manage.header.merge"),
            PIcons.QUEUE,
            lambda _: ui._open_merge_dialog(),
            height=ACTION_BTN_H,
        )
        ui._merge_btn.tooltip = t("manage.header.merge_tooltip")
        ui._catalog_search_btn = _ghost_btn(
            t("manage.header.catalog"),
            PIcons.GLOBE,
            lambda _: ui._on_toggle_catalog_search(),
            height=ACTION_BTN_H,
        )
        ui._catalog_search_btn.tooltip = t("manage.header.catalog_tooltip")
        ui._segment_dd = ft.Dropdown(
            width=160,
            height=36,
            bgcolor=BG_INPUT,
            border=input_border(),
            text_style=ft.TextStyle(color=TEXT_PRIMARY, size=FS_SM, font_family=FONT_TEXT),
            content_padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=0),
            on_select=lambda e: ui.state.set_active_segment(e.control.value),
            visible=False,
            hint_text=t("manage.header.segment_hint"),
        )

        ui._auth_yt = app_icon_button(
            glyph=PIcons.YOUTUBE_LOGO,
            icon_color=DECOR_LINE,
            size=16,
            tooltip=t("manage.header.auth_tooltip", platform="YouTube Music"),
            on_click=lambda _: asyncio.create_task(ui._on_auth_probe("YouTube Music")),
            width=26,
            height=26,
        )
        ui._auth_am = app_icon_button(
            glyph=PIcons.APPLE_LOGO,
            icon_color=DECOR_LINE,
            size=16,
            tooltip=t("manage.header.auth_tooltip", platform="Apple Music"),
            on_click=lambda _: asyncio.create_task(ui._on_auth_probe("Apple Music")),
            width=26,
            height=26,
        )
        ui._auth_sp = app_icon_button(
            glyph=PIcons.SPOTIFY_LOGO,
            icon_color=DECOR_LINE,
            size=16,
            tooltip=t("manage.header.auth_tooltip", platform="Spotify"),
            on_click=lambda _: asyncio.create_task(ui._on_auth_probe("Spotify")),
            width=26,
            height=26,
        )
        ui._auth_strip = ft.Row(
            controls=[ui._auth_yt, ui._auth_am, ui._auth_sp],
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        ui._select_all_chk = ft.Checkbox(
            label=t("manage.header.select_all"),
            label_style=ft.TextStyle(color=TEXT_MUTED, size=FS_META, font_family=FONT_HEADLINE),
            fill_color={ft.ControlState.SELECTED: ACCENT},
            check_color=ON_ACCENT,
            border_side=ft.BorderSide(1.5, DECOR_LINE),
            on_change=lambda _: ui.state.toggle_select_all(),
        )

        ui._content_progress_bar = ft.ProgressBar(
            value=0, bgcolor=BG_SURFACE, color=ACCENT, border_radius=RADIUS_SHARP
        )
        ui._content_prog_label = ft.Text(
            "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light"), opacity=0.8
        )
        ui._content_eta_label = ft.Text(
            "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light"), opacity=0.65
        )
        ui._content_progress = ft.Container(
            content=ft.Column(
                [
                    ui._content_progress_bar,
                    ft.Row(
                        [ui._content_prog_label, ft.Container(expand=True), ui._content_eta_label],
                        spacing=SPACE_0,
                    ),
                ],
                spacing=SPACE_1,
            ),
            visible=False,
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        )

        ui._clear_session_btn = app_icon_button(
            glyph=PIcons.TRASH,
            icon_color=DECOR_LINE,
            size=16,
            tooltip=t("manage.header.clear_session_tooltip"),
            on_click=ui._on_clear_session,
            width=28,
            height=28,
        )
        ui._telemetry_toggle_btn = app_icon_button(
            glyph=PIcons.LIST_DASHES,
            icon_color=DECOR_LINE,
            size=16,
            tooltip=t("manage.header.toggle_log_tooltip"),
            on_click=self._toggle_telemetry_manual,
            width=28,
            height=28,
        )

        from ui.mobile import is_compact

        compact_hdr = is_compact(ui.page)
        if compact_hdr:
            ui._steps_strip.scroll = ft.ScrollMode.AUTO
            ui._playlist_title.expand = True
            title_row: ft.Control = ft.Column(
                controls=[
                    kicker(t("manage.header.kicker")),
                    ft.Row(
                        controls=[ui._playlist_title, ui._track_count],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.BASELINE,
                    ),
                    ft.Row(
                        controls=[
                            ui._auth_strip,
                            ui._catalog_search_btn,
                            ui._segment_dd,
                            ui._telemetry_toggle_btn,
                            ui._clear_session_btn,
                        ],
                        spacing=SPACE_2,
                        scroll=ft.ScrollMode.AUTO,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            )
        else:
            title_row = ft.Row(
                controls=[
                    ft.Column(
                        controls=[
                            kicker(t("manage.header.kicker")),
                            ft.Row(
                                controls=[ui._playlist_title, ui._track_count],
                                spacing=SPACE_2,
                                vertical_alignment=ft.CrossAxisAlignment.BASELINE,
                            ),
                        ],
                        spacing=SPACE_0,
                        tight=True,
                        expand=True,
                    ),
                    ui._auth_strip,
                    ui._catalog_search_btn,
                    ui._segment_dd,
                    ui._telemetry_toggle_btn,
                    ui._clear_session_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        return ft.Container(
            content=ft.Column(
                controls=[ui._steps_strip, title_row],
                spacing=SPACE_2,
                tight=True,
            ),
        )

    def _toggle_telemetry_manual(self, _e=None) -> None:
        if getattr(self._ui, "_catalog_open", False):
            return
        tel = getattr(self._ui, "_telemetry", None)
        if tel is None:
            return
        cur = bool(tel.container.visible)
        self._telemetry_manual_open = not cur
        tel.container.visible = not cur
        safe_update(tel.container)

    def open_postmortem(self) -> None:
        if getattr(self._ui, "_catalog_open", False):
            return
        tel = getattr(self._ui, "_telemetry", None)
        if tel is None:
            return
        self._telemetry_manual_open = True
        tel.show_postmortem()

    def _build_col_headers(self) -> ft.Container:
        ui = self._ui
        hdr = table_header(
            [
                ("", None),
                (t("manage.table.col_num"), None),
                (t("manage.table.col_cover"), None),
                (t("manage.table.col_title_artist"), 3),
                (t("manage.table.col_album"), 2),
                (t("manage.table.col_duration"), None),
                (t("manage.table.col_status"), None),
            ]
        )
        cells = hdr.content.controls
        cells[0].width = 32
        cells[1].width = TRACK_POSITION_W
        cells[2].width = 55
        cells[5].width = 48
        cells[6].width = 64
        ui._album_col_header = cells[4]
        hdr.bgcolor = BG_INSET
        hdr.padding = ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_2)
        hdr.border_radius = ft.BorderRadius.only(
            top_left=RADIUS_SHARP,
            top_right=RADIUS_SHARP,
            bottom_left=RADIUS_NONE,
            bottom_right=RADIUS_NONE,
        )
        hdr.border = ft.Border.all(0.8, BORDER_CONTROL)
        hdr.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        hdr.visible = False
        return hdr

    def _sync_queue_album_column(self, queue_open: bool, *, update: bool = True) -> None:
        """Oculta la columna Álbum en Gestión cuando el panel de cola está abierto (D26)."""
        ui = self._ui
        show_album = not bool(queue_open)
        album_hdr = getattr(ui, "_album_col_header", None)
        if album_hdr is not None and album_hdr.visible != show_album:
            album_hdr.visible = show_album
            if update:
                try:
                    album_hdr.update()
                except Exception:
                    pass
        for sk in getattr(ui, "_skeletons", ()):
            setter = getattr(sk, "set_album_visible", None)
            if callable(setter):
                setter(show_album, update=update)
        lv = getattr(ui, "_list_view", None)
        if lv is None:
            return
        for row in getattr(lv, "controls", ()):
            setter = getattr(row, "set_album_visible", None)
            if callable(setter):
                setter(show_album, update=update)

    def _build_list_and_preview_panels(self) -> None:
        ui = self._ui
        ui._list_view = ft.ReorderableListView(
            item_extent=ITEM_H,
            cache_extent=ITEM_H * 8,
            spacing=SPACE_0,
            expand=True,
            padding=ft.Padding.only(bottom=20),
            show_default_drag_handles=False,
            on_reorder=getattr(ui, "_on_reorder_track", None),
        )
        _sf = dict(left=0, top=0, right=0, bottom=0)
        ui._list_view_wrap = ft.Container(
            content=ui._list_view, bgcolor=ft.Colors.TRANSPARENT, visible=False, **_sf
        )
        init_cnt = ui._calc_skeleton_count() if hasattr(ui, "_calc_skeleton_count") else ui.SKELETON_COUNT
        ui._skeletons = [SkeletonRow(i) for i in range(init_cnt)]
        ui._skeleton_view = ft.ListView(
            item_extent=ITEM_H,
            cache_extent=ITEM_H * 8,
            spacing=SPACE_0,
            expand=True,
            controls=ui._skeletons,
            visible=True,
        )
        ui._skeleton_view_wrap = ft.Container(
            content=ui._skeleton_view, bgcolor=ft.Colors.TRANSPARENT, visible=False, **_sf
        )

        empty_col = empty_state(
            PIcons.PLAYLIST,
            t("manage.empty.title"),
            subtitle=t("manage.empty.subtitle"),
            action_label=t("manage.empty.search_catalog"),
            on_action=lambda _: ui._on_toggle_catalog_search(),
        )
        cat_btn = empty_col.controls.pop()
        empty_col.controls.append(
            ft.Row(
                controls=[
                    cat_btn,
                    _ghost_btn(
                        t("manage.empty.merge_playlists"),
                        PIcons.QUEUE,
                        lambda _: ui._open_merge_dialog(),
                        height=32,
                    ),
                    _ghost_btn(
                        t("manage.empty.sync_playlists"),
                        PIcons.ARROWS_CLOCKWISE,
                        lambda _: ui._select_module(SYNC_MODULE_IDX),
                        height=32,
                    ),
                ],
                spacing=SPACE_2,
                run_spacing=SPACE_2,
                wrap=True,
            )
        )
        ui._empty_hint_text = empty_col.controls[2]
        ui._empty_state = ft.Container(
            bgcolor=ft.Colors.TRANSPARENT,
            content=empty_col,
            padding=ft.Padding.all(SPACE_5),
            alignment=ft.Alignment.CENTER_LEFT,
            visible=True,
            **_sf,
        )

        ui._error_text = ft.Text("", size=13, color=ERROR_COL, font_family=FONT_TEXT, opacity=1.0)
        ui._error_state = ft.Container(
            bgcolor=ft.Colors.TRANSPARENT,
            content=ft.Column(
                [
                    app_icon(PIcons.WARNING_CIRCLE, size=48, color=ERROR_COL, fill=True),
                    ui._error_text,
                ],
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=SPACE_2,
            ),
            alignment=ft.Alignment.CENTER,
            visible=False,
            **_sf,
        )

        ui._preview_list_view = ft.ListView(
            item_extent=ITEM_H,
            cache_extent=ITEM_H * 8,
            spacing=SPACE_0,
            expand=True,
            padding=ft.Padding.only(bottom=20),
        )
        ui._preview_count = ft.Text(
            "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light"), opacity=1.0
        )
        ui._preview_empty = self._make_cono_empty(
            t("manage.preview.empty_title"),
            t("manage.preview.empty_subtitle"),
            visible=False,
        )
        ui._preview_empty_wrap = ft.Container(
            content=ui._preview_empty, bgcolor=ft.Colors.TRANSPARENT, visible=False, **_sf
        )
        ui._preview_view_wrap = ft.Container(
            content=ui._preview_list_view, bgcolor=ft.Colors.TRANSPARENT, visible=False, **_sf
        )
        ui._preview_skeletons = [PreviewSkeletonRow(i) for i in range(len(ui._skeletons))]
        ui._preview_skeleton_view = ft.ListView(
            item_extent=ITEM_H,
            cache_extent=ITEM_H * 8,
            spacing=SPACE_0,
            expand=True,
            controls=ui._preview_skeletons,
            visible=True,
        )
        ui._preview_skeleton_wrap = ft.Container(
            content=ui._preview_skeleton_view, bgcolor=ft.Colors.TRANSPARENT, visible=False, **_sf
        )
        ui._preview_stack = ft.Stack(
            controls=[ui._preview_view_wrap, ui._preview_skeleton_wrap, ui._preview_empty_wrap],
            expand=True,
        )
        ui._preview_header_text = ft.Text(
            t("manage.preview.header"),
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_HEADLINE_BOLD,
        )
        ui._preview_header_icon = app_icon(PIcons.EYE, size=14, color=TEXT_MUTED)
        ui._preview_panel = ft.Container(
            expand=True,
            bgcolor=ft.Colors.TRANSPARENT,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=ft.BorderRadius.only(
                top_left=RADIUS_NONE,
                top_right=RADIUS_NONE,
                bottom_left=RADIUS_SHARP,
                bottom_right=RADIUS_SHARP,
            ),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ui._preview_header_icon,
                            ui._preview_header_text,
                            ft.Container(expand=True),
                            ui._preview_count,
                        ],
                        spacing=SPACE_1,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Divider(height=1, color=BORDER_MUTED, thickness=1),
                    ui._preview_stack,
                ],
                spacing=SPACE_2,
                expand=True,
            ),
            padding=ft.Padding.all(SPACE_2),
            visible=True,
        )

        list_stack = ft.Stack(
            controls=[ui._list_view_wrap, ui._skeleton_view_wrap, ui._empty_state, ui._error_state],
            expand=True,
        )
        ui._lista_header_text = ft.Text(
            t("manage.list.editable_header"), size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE_BOLD
        )
        ui._lista_header_icon = app_icon(PIcons.LIST_BULLETS, size=14, color=TEXT_MUTED)
        ui._lista_subheader = ft.Container(
            content=ft.Column(
                [
                    ft.Row([ui._lista_header_icon, ui._lista_header_text], spacing=SPACE_1),
                    ft.Divider(height=1, color=BORDER_MUTED, thickness=1),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
            padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_1),
            visible=False,
        )
        ui._lista_panel = ft.Container(
            expand=True,
            bgcolor=ft.Colors.TRANSPARENT,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=ft.BorderRadius.only(
                top_left=RADIUS_NONE,
                top_right=RADIUS_NONE,
                bottom_left=RADIUS_SHARP,
                bottom_right=RADIUS_SHARP,
            ),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=ft.Column(
                [
                    ui._lista_subheader,
                    list_stack,
                ],
                spacing=SPACE_0,
                expand=True,
            ),
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=0),
            visible=True,
        )

    def _build_mode_bar(self) -> None:
        ui = self._ui

        def _on_mode_change(e):
            try:
                v = (
                    list(e.control.selected)[0]
                    if hasattr(e.control, "selected") and e.control.selected
                    else e.control.value
                )
            except Exception:
                v = getattr(e.control, "value", "lista")
            ui.state.set_dual_mode(v)

        ui._mode_seg = self._make_mode_segmented(
            getattr(ui.state, "dual_mode", "lista"), on_change=_on_mode_change
        )
        ui._division_btn_text = ft.Text(t("manage.division.default_name", n=1), size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE)
        ui._division_label = ft.Text(t("manage.division.label"), size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE_BOLD)
        ui._division_popup = ft.PopupMenuButton(
            content=ft.Row(
                [
                    app_icon(PIcons.FUNNEL, size=14, color=DECOR_LINE),
                    ui._division_btn_text,
                    app_icon(PIcons.CARET_DOWN, size=14, color=DECOR_LINE),
                ],
                spacing=SPACE_1,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            items=[],
            style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=6),
                side={ft.ControlState.DEFAULT: ft.BorderSide(0.8, BORDER_CONTROL)},
                shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
                bgcolor={ft.ControlState.DEFAULT: ft.Colors.TRANSPARENT},
            ),
            tooltip=t("manage.division.active_tooltip"),
            visible=False,
        )
        ui._division_col = ft.Column([ui._division_label, ui._division_popup], spacing=SPACE_0, tight=True)
        from ui.theme.tokens import ACTION_BTN_H

        ui._partition_dd = None
        ui._partition_btn = _ghost_btn(
            t("manage.division.all"), PIcons.FUNNEL, lambda _: ui._open_partition_picker(), height=ACTION_BTN_H
        )
        ui._partition_btn.visible = False
        ui._partition_btn.tooltip = t("manage.division.all_tooltip")
        ui._edit_division_btn = _ghost_btn(
            t("manage.division.edit"), PIcons.PENCIL_SIMPLE, lambda _: ui._open_edit_division_dialog(), height=ACTION_BTN_H
        )
        ui._edit_division_btn.visible = False
        ui._edit_division_btn.tooltip = t("manage.division.edit_tooltip")
        ui._mode_bar = None

    def _sync_workflow_ui(self, states: dict[str, dict[str, object]] | None = None) -> None:
        """Sincroniza tira de pasos, ruta origen->destino, chips y pie fijo 56 px."""
        ui = self._ui
        s = ui.state
        tracks = list(getattr(s, "tracks", []) or [])
        load_state = getattr(s, "load_state", LoadState.IDLE)
        transfer_state = getattr(s, "transfer_state", TransferState.IDLE)
        has_tracks = len(tracks) > 0 and load_state == LoadState.READY
        is_transferring = transfer_state == TransferState.RUNNING
        has_report = getattr(s, "last_report", None) is not None
        catalog_open = bool(getattr(ui, "_catalog_open", False))

        # 1. Tira de pasos: 01 Origen -> 02 Revisar -> 03 Destino -> 04 Transferir
        step_items = getattr(ui, "_step_items", None)
        if step_items and len(step_items) == 4:
            if not has_tracks:
                active_idx = 0
            elif is_transferring or has_report:
                active_idx = 3
            elif getattr(s, "destination_confirmed", False):
                active_idx = 2
            else:
                active_idx = 1
            for idx, (box, num_txt, lbl_txt) in enumerate(step_items):
                if idx < active_idx or (idx == 3 and has_report and not is_transferring):
                    box.bgcolor = BG_PANEL
                    box.border = ft.Border(bottom=ft.BorderSide(2, SUCCESS))
                    num_txt.color = SUCCESS
                    lbl_txt.color = TEXT_PRIMARY
                elif idx == active_idx:
                    box.bgcolor = BG_LIST
                    box.border = ft.Border(bottom=ft.BorderSide(2, ACCENT))
                    num_txt.color = ACCENT
                    lbl_txt.color = TEXT_PRIMARY
                else:
                    box.bgcolor = BG_PANEL
                    box.border = ft.Border(bottom=ft.BorderSide(2, BORDER_MUTED))
                    num_txt.color = TEXT_MUTED
                    lbl_txt.color = TEXT_MUTED

        # 2. Destino en sidebar
        dst_raw = getattr(s, "destination", "") or ""
        dst_display = (
            t("manage.dest.local_export")
            if dst_raw == EXPORT_DEST_LABEL
            else (dst_raw or t("manage.sidebar.choose_on_transfer"))
        )
        route_dst_icon = getattr(ui, "_route_dst_icon", None)
        if route_dst_icon is not None:
            route_dst_icon.value = platform_icon(dst_raw or dst_display)
            route_dst_icon.color = ACCENT if has_tracks else TEXT_MUTED
        route_dst = getattr(ui, "_route_dst_text", None)
        if route_dst is not None:
            route_dst.value = dst_display
        route_dst_btn = getattr(ui, "_route_dst_btn", None)
        if route_dst_btn is not None:
            route_dst_btn.border = ft.Border.all(
                0.8, ACCENT if has_tracks and not is_transferring else BORDER_CONTROL
            )

        # 3. Chips LISTA / REVISAR / SIN MATCH (solo tras transferencia o incidencias)
        rev_cnt = sum(
            1 for t in tracks if getattr(t, "transfer_status", "pending") == "revision_necesaria"
        )
        no_cnt = sum(
            1
            for t in tracks
            if getattr(t, "transfer_status", "pending") in ("not_found", "error")
        )
        ok_cnt = max(0, len(tracks) - rev_cnt - no_cnt)
        has_xfer_result = (
            has_report
            or transfer_state in (TransferState.DONE, TransferState.ERROR)
            or rev_cnt > 0
            or no_cnt > 0
        )
        chips_row = getattr(ui, "_status_chips_row", None)
        counts = (ok_cnt, rev_cnt, no_cnt)
        if chips_row is not None:
            chips_row.visible = has_xfer_result
            if has_xfer_result and self._last_chip_counts != counts:
                self._last_chip_counts = counts
                chips_row.controls = [
                    status_chip(t("manage.chips.ready", count=ok_cnt), kind="ok" if ok_cnt else "neutral"),
                    status_chip(t("manage.chips.review", count=rev_cnt), kind="warn" if rev_cnt else "neutral"),
                    status_chip(t("manage.chips.no_match", count=no_cnt), kind="err" if no_cnt else "neutral"),
                ]

        # 3b. Selector Lista | Doble | Preview solo si hay transformación/vista doble
        mode_seg = getattr(ui, "_mode_seg", None)
        if mode_seg is not None:
            src_tracks = list(getattr(s, "source_tracks", []) or [])
            has_dual_result = (
                bool(getattr(s, "segments", None))
                or bool(getattr(s, "show_dual", False))
                or getattr(s, "dual_mode", "lista") in ("doble", "preview")
                or (
                    len(tracks) == len(src_tracks)
                    and [t.id for t in tracks] != [t.id for t in src_tracks]
                )
            )
            mode_seg.visible = has_dual_result

        # 3c. Registro visible solo si hay actividad/reporte o apertura manual
        if transfer_state != self._last_telemetry_xfer_state:
            if transfer_state in (TransferState.RUNNING, TransferState.ERROR) or (
                transfer_state == TransferState.IDLE and not has_report
            ):
                self._telemetry_manual_open = None
            self._last_telemetry_xfer_state = transfer_state
        tel = getattr(ui, "_telemetry", None)
        if tel is not None:
            if self._telemetry_manual_open is not None:
                tel.container.visible = self._telemetry_manual_open and not catalog_open
            else:
                tel.container.visible = (
                    is_transferring
                    or has_report
                    or transfer_state in (TransferState.DONE, TransferState.ERROR)
                ) and not catalog_open

        # 4. Subcabecera de lista editable solo en vista doble/preview
        subheader = getattr(ui, "_lista_subheader", None)
        preview_panel = getattr(ui, "_preview_panel", None)
        if subheader is not None and preview_panel is not None:
            subheader.visible = bool(getattr(preview_panel, "visible", False))

        # 5. Botón Transferir en sidebar
        footer_btn = getattr(ui, "_footer_transfer_btn", None)
        if footer_btn is not None:
            spec = (states or {}).get("transfer") or {}
            footer_btn.disabled = bool(spec.get("disabled", (not has_tracks) or is_transferring))
            tip = str(spec.get("tooltip", "") or "")
            if tip:
                footer_btn.tooltip = tip
            desired_label = (
                t("manage.actions.transferring")
                if is_transferring
                else (
                    t("manage.actions.export")
                    if dst_raw == EXPORT_DEST_LABEL
                    else t("manage.actions.transfer")
                )
            )
            if self._last_footer_btn_label != desired_label:
                self._last_footer_btn_label = desired_label
                btn_icon = (
                    PIcons.EXPORT
                    if dst_raw == EXPORT_DEST_LABEL and not is_transferring
                    else PIcons.ARROWS_LEFT_RIGHT
                )
                set_button_text(footer_btn, desired_label, icon=btn_icon)

    def _assemble_content_area(self, header_bar: ft.Control, col_headers: ft.Container) -> None:
        ui = self._ui
        ui._dual_row = ft.Row(
            controls=[ui._lista_panel, ui._preview_panel],
            spacing=SPACE_2,
            expand=True,
            visible=True,
        )
        ui._preview_panel.visible = False
        ui._lista_panel.visible = True
        ui._list_area = ft.Container(
            content=ui._dual_row,
            expand=True,
            margin=ft.Margin.only(top=-SPACE_2),
            animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            animate_scale=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            opacity=1.0,
            scale=1.0,
        )
        from ui.mobile import is_compact as _is_compact_layout

        _compact_content = _is_compact_layout(ui.page)
        content_controls = (
            [
                ui._content_progress,
                ui._catalog_panel,
                ui._list_area,
                ui._telemetry.container,
            ]
            if _compact_content
            else [
                ui._content_progress,
                header_bar,
                ui._contextual_bar,
                ui._catalog_panel,
                col_headers,
                ui._list_area,
                ui._telemetry.container,
            ]
        )
        ui._content = ft.Container(
            expand=True,
            bgcolor=ft.Colors.TRANSPARENT,
            padding=(
                ft.Padding.all(SPACE_0)
                if _compact_content
                else ft.Padding.only(left=SPACE_5, right=SPACE_5, top=SPACE_3, bottom=SPACE_2)
            ),
            content=ft.Column(
                controls=content_controls,
                spacing=SPACE_0 if _compact_content else SPACE_2,
                expand=True,
            ),
        )
        self._sync_workflow_ui()

    def _build_nav_rail(self) -> None:
        build_nav_rail(self._ui)

    def _build_modules_and_root(self) -> None:
        ui = self._ui
        from ui.mobile import is_android, is_compact

        compact = is_compact(ui.page)
        on_android = is_android(ui.page)
        ui._mobile_shell = None
        ui._mobile_manage = None

        if compact:
            from ui.mobile.manage_mobile import MobileManageView

            ui._mobile_manage = MobileManageView(ui)
            ui._panel_gestion = ui._mobile_manage
        else:
            ui._panel_gestion = ft.Row(
                controls=[ui._sidebar, ui._content],
                spacing=SPACE_0,
                expand=True,
                vertical_alignment=ft.CrossAxisAlignment.STRETCH,
            )
        try:
            from services.library_state import LibraryState
            from ui.views.library_view import LibraryView

            lib_state = LibraryState(service=getattr(ui.state, "service", None))
            ui.library_state = lib_state  # type: ignore[attr-defined]
            ui._panel_biblioteca = LibraryView(
                ui.page,
                lib_state,
                getattr(ui.state, "service", None),
                app_state=ui.state,
                on_open_downloads=lambda: ui._select_module(2),
                on_follow=getattr(ui, "_follow_playlist", None),
                on_open_gestion=ui._open_folder_in_gestion,
                on_open_wizard=ui._open_wizard_for_platform,
            )
        except Exception as exc:
            try:
                ui.state.log(f"[WARN] Biblioteca fallback: {exc}")
            except Exception:
                pass
            ui._panel_biblioteca = ft.Container(
                expand=True,
                bgcolor=BG_LIST,
                alignment=ft.Alignment.CENTER,
                content=self._make_cono_empty(
                    t("manage.fallback.library_title"),
                    t("manage.fallback.library_subtitle"),
                    visible=True,
                ),
            )

        ui._auto_play_download_ids = set()
        from services import settings_store
        from ui.player.player_bar import PlayerBar
        from ui.player.player_queue import PlayerQueuePanel

        ui.player_bar = PlayerBar(
            ui.page,
            ui.state,
            on_toggle_queue=lambda: ui.player_queue.toggle(),
        )
        if not on_android and settings_store.get_mpris_enabled():
            import sys as _sys

            if _sys.platform == "win32":
                # Windows usa MediaSessionController (WindowsMediaSession) como
                # único puente SMTC; adjuntar también SMTCService creaba una
                # segunda sesión SMTC que competía en el flyout del sistema.
                pass
            elif _sys.platform.startswith("linux"):
                from services.mpris_service import MPRISService

                ui.player_bar.attach_mpris(MPRISService())
        def _on_queue_open_change(is_open: bool) -> None:
            self._sync_queue_album_column(is_open, update=True)
            sync_compact = getattr(ui, "_sync_queue_compact_layout", None)
            if callable(sync_compact):
                sync_compact()

        ui.player_queue = PlayerQueuePanel(
            ui.page,
            ui.player_bar,
            on_open_change=_on_queue_open_change,
        )
        self._sync_queue_album_column(ui.player_queue.is_open or compact, update=False)
        ui.player_bar.log_audio_services_count("init")
        if hasattr(ui, "_panel_biblioteca") and ui._panel_biblioteca is not None:
            ui._panel_biblioteca.player_bar = ui.player_bar

        lib_for_picker = getattr(ui, "library_state", None)
        if lib_for_picker is not None and hasattr(lib_for_picker, "subscribe"):
            def _on_library_change() -> None:
                try:
                    ui._refresh_playlist_picker(ui.state.source)
                except Exception:
                    pass

            lib_for_picker.subscribe(_on_library_change)
            try:
                ui._refresh_playlist_picker(ui.state.source)
            except Exception:
                pass

        try:
            from ui.views.downloads_view import DownloadsView

            ui._panel_descargas = DownloadsView(
                ui.page, ui.state, library_state=getattr(ui, "library_state", None)
            )
            ui._panel_descargas.player_bar = ui.player_bar  # type: ignore[attr-defined]
        except Exception as exc:
            try:
                ui.state.log(f"[WARN] Descargas fallback: {exc}")
            except Exception:
                pass
            ui._panel_descargas = ft.Container(
                expand=True,
                bgcolor=BG_LIST,
                alignment=ft.Alignment.CENTER,
                content=self._make_cono_empty(
                    t("manage.fallback.downloads_title"),
                    t("manage.fallback.downloads_subtitle"),
                    visible=True,
                ),
            )

        try:
            from ui.views.config_view import ConfigView

            ui._panel_config = ConfigView(
                ui.page,
                on_change=ui._on_config_changed,
                on_welcome=lambda: ui.on_show_welcome and ui.on_show_welcome(),
                on_feedback=ui.open_feedback,
            )
        except Exception as exc:
            try:
                ui.state.log(f"[WARN] Config fallback: {exc}")
            except Exception:
                pass
            ui._panel_config = ft.Container(
                expand=True,
                bgcolor=BG_LIST,
                alignment=ft.Alignment.CENTER,
                content=self._make_cono_empty(
                    t("manage.fallback.config_title"),
                    t("manage.fallback.config_subtitle"),
                    visible=True,
                ),
            )

        ui._module_panels = [
            ui._panel_gestion,
            ui._panel_biblioteca,
            ui._panel_descargas,
            ui._panel_config,
        ]
        for i, p in enumerate(ui._module_panels):
            p.visible = (i == 0)
        ui._module_stack = ft.Stack(
            controls=[ui._module_panels[0]],
            expand=True,
            fit=ft.StackFit.EXPAND,
        )

        from ui.shell.nav_rail import apply_bg_texture

        ui._bg_texture_layer = ft.Container(
            expand=True,
            ignore_interactions=True,
        )
        apply_bg_texture(ui._bg_texture_layer)

        if compact:
            from ui.mobile.shell import MobileShell, bind_android_back

            ui._title_bar = None
            mobile_body = ft.Stack(
                controls=[
                    ui._bg_texture_layer,
                    ui._module_stack,
                ],
                expand=True,
                fit=ft.StackFit.EXPAND,
            )
            ui._mobile_shell = MobileShell(
                ui,
                mobile_body,
                ui.player_bar,
                on_select_module=ui._select_module,
            )
            ui.root = ui._mobile_shell
            if on_android and getattr(ui.page, "views", None):
                bind_android_back(ui.page.views[0], ui._mobile_shell.on_back)
            return

        from ui.shell.title_bar import CustomTitleBar

        ui._title_bar = CustomTitleBar(ui.page)

        # Layout principal: textura sutil de fondo + barra de título + rail flotante + módulo + cola lateral por empuje, y reproductor abajo.
        ui.root = ft.Container(
            content=ft.Stack(
                controls=[
                    ui._bg_texture_layer,
                    ft.Column(
                        controls=[
                            ui._title_bar,
                            ft.Row(
                                controls=[
                                    ui._nav_rail,
                                    ui._module_stack,
                                    ui.player_queue,
                                ],
                                spacing=SPACE_0,
                                expand=True,
                                vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                            ),
                            ui.player_bar,
                        ],
                        spacing=SPACE_0,
                        expand=True,
                    ),
                ],
                expand=True,
                fit=ft.StackFit.EXPAND,
            ),
            bgcolor=BG_DEEP,
            expand=True,
        )
