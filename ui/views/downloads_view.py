"""
ui/downloads_view.py — Módulo Descargas: cola de audio con yt-dlp
════════════════════════════════════════════════════════════════════
Vista pura sobre ``AppState``: elige formato y carpeta de destino, lanza la
descarga de las pistas seleccionadas y muestra progreso por pista. Sin
descargas activas muestra el historial de archivos de la carpeta y permite
indexarla en la Biblioteca.

Cada pista se resuelve como coincidencia en YouTube; nunca se descarga
desde la plataforma de origen y solo se conserva el audio.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import flet as ft

from core.config import ANDROID_AUDIO_FORMAT, AUDIO_FORMATS, DEFAULT_AUDIO_FORMAT
from core.platform import is_android
from core.i18n import t, tn
from core.models import Track, TransferState
from engine.download_paths import ffmpeg_available, open_in_file_manager, resolve_download_dir
from engine.parsers import list_audio_files
from services import settings_store
from ui.theme.fonts import (
    FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_PHOSPHOR, FONT_PHOSPHOR_FILL, FONT_TEXT,
    mono_family,
)
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT, BG_LIST, BG_PANEL, BG_SURFACE, BORDER_MUTED, BORDER_ROW, ERROR_COL,
    FS_META, FS_PAGE, RADIUS_SHARP, SPACE_0, SPACE_1, SPACE_2, SPACE_3, SPACE_4,
    SUCCESS, TEXT_MUTED, TEXT_PRIMARY,
)
from ui.dialogs.recovery_panel import (
    AlternativeSearchPanel,
    RecoveryCandidate,
    track_from_entry,
)
from ui.views.download_recovery import (
    build_history_row,
    build_result_row,
    candidate_to_recovery,
    entry_meta as _entry_meta,
    entry_title as _entry_title,
    extract_youtube_video_id,
    fmt_path as _fmt_path,
    open_youtube_recovery_dialog,
    results_signature as _results_signature,
    search_youtube_alternatives,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_text,
    close_dialog,
    empty_state,
    fmt_ms,
    kicker,
    notify,
    organize_dropdown,
    safe_update,
    section_label,
    set_button_text,
    status_banner,
    status_chip,
)

_HISTORY_LIMIT = 500


class DownloadsView(ft.Container):
    """Cola de descargas de audio con destino configurable e historial.

    Args:
        page: Página Flet.
        app_state: ``AppState`` con ``download_*`` y ``download_selected()``.
        library_state: ``LibraryState`` opcional; habilita «Indexar a Biblioteca».
    """

    def __init__(self, page: ft.Page, app_state, library_state=None, player_bar=None) -> None:
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT)
        self._page_ref = page
        self.app_state = app_state
        self.library_state = library_state
        self.player_bar = player_bar
        self._cancel_requested = False
        self._was_running = False
        self._queue_started_at: float | None = None
        self._queue_eta_total: int = 0
        self._items_key: tuple[int, int] = (-1, -1)
        self._item_widgets: list[tuple[dict, ft.ProgressBar, ft.Text, ft.Icon]] = []
        self._session_done_sig: tuple = ()
        self._jobs_sig: tuple = ()
        self._history_dir = ""
        self._history_paths: list[str] = []
        self._results_sig: tuple | None = None
        self._collapsed_groups: set[str] = set()
        try:
            self._default_dir = str(resolve_download_dir(create=False))
        except Exception:
            self._default_dir = ""
        self._custom_dir = settings_store.get_download_dir()
        self._picker = ft.FilePicker()
        page.services.append(self._picker)
        self._build()
        self.app_state.subscribe(self._refresh)
        self._refresh()

    @property
    def _dir(self) -> str:
        """Carpeta efectiva: la elegida por el usuario o la por defecto."""
        return self._custom_dir or self._default_dir

    # ── construcción ───────────────────────────────────────────────────

    def _build(self) -> None:
        self._format_dd = organize_dropdown(
            [(fmt, fmt.upper()) for fmt in AUDIO_FORMATS],
            settings_store.get_download_format(),
            t("downloads.format.label"),
            width=116,
        )
        self._format_dd.tooltip = t("downloads.format.tooltip")
        self._format_dd.on_select = self._on_format_change
        self._dir_text = app_text("", size=11, color=TEXT_PRIMARY, font_family=mono_family("light"),
                                  max_lines=1, overflow=ft.TextOverflow.ELLIPSIS)
        self._count_text = app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT)

        self._start_btn = _primary_btn(
            t("downloads.btn.start"), PIcons.DOWNLOAD_SIMPLE, self._on_start, width=160
        )
        self._start_btn.disabled = True
        self._pause_btn = _ghost_btn(
            t("downloads.btn.pause"), PIcons.PAUSE, self._on_pause,
            width=110, disabled=True,
        )
        self._cancel_btn = _ghost_btn(
            t("downloads.btn.cancel"), PIcons.X, self._on_cancel,
            width=120, disabled=True,
        )

        from ui.mobile import is_compact, is_mobile_preview
        from ui.theme.tokens import MOBILE_TOUCH_TARGET

        _on_android = is_android(self._page_ref)
        _compact = is_compact(self._page_ref)
        _btn_sz = MOBILE_TOUCH_TARGET if _compact else 32
        self._open_dir_btn = app_icon_button(
            PIcons.FOLDER_OPEN, icon_color=TEXT_MUTED, hover_color_icon=TEXT_PRIMARY, size=18,
            tooltip=t("downloads.dir.open_tooltip"), on_click=self._on_open_dir, width=_btn_sz, height=_btn_sz,
        )
        self._open_dir_btn.visible = not (_on_android or is_mobile_preview())
        self._pick_dir_btn = app_icon_button(
            PIcons.PENCIL_SIMPLE, icon_color=TEXT_MUTED, hover_color_icon=TEXT_PRIMARY, size=18,
            tooltip=t("downloads.dir.pick_tooltip"),
            on_click=lambda e: self._page_ref.run_task(self._pick_dir), width=_btn_sz, height=_btn_sz,
        )
        self._reset_dir_btn = app_icon_button(
            PIcons.ARROWS_CLOCKWISE, icon_color=TEXT_MUTED, hover_color_icon=TEXT_PRIMARY, size=18,
            tooltip=t("downloads.dir.reset_tooltip"), on_click=self._on_reset_dir, width=_btn_sz, height=_btn_sz,
        )
        self._dir_text.expand = True
        if _compact:
            strip_content: ft.Control = ft.Column(
                controls=[
                    ft.Row(
                        controls=[kicker(t("downloads.strip.format_kicker")), self._format_dd],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        controls=[
                            kicker(t("downloads.strip.dest_kicker")),
                            self._dir_text,
                            self._open_dir_btn,
                            self._pick_dir_btn,
                            self._reset_dir_btn,
                        ],
                        spacing=SPACE_1,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            )
        else:
            strip_content = ft.Row(
                controls=[
                    kicker(t("downloads.strip.format_kicker")),
                    self._format_dd,
                    ft.Container(width=SPACE_2),
                    kicker(t("downloads.strip.dest_kicker")),
                    self._dir_text,
                    self._open_dir_btn,
                    self._pick_dir_btn,
                    self._reset_dir_btn,
                ],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        config_strip = ft.Container(
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=14, vertical=8),
            content=strip_content,
        )

        # tarjeta de descarga activa
        self._progress_icon = app_icon(PIcons.DOWNLOAD_SIMPLE, size=20, color=TEXT_MUTED)
        self._progress = ft.ProgressBar(
            value=0, color=ACCENT, bgcolor=BORDER_MUTED, height=4, border_radius=RADIUS_SHARP,
            expand=True,
        )
        self._progress_pct_text = app_text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._progress_text = app_text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._current_text = app_text("", size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD,
                                      max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True)
        self._status_chip_slot = ft.Container(visible=False)
        self._progress_area = ft.Container(
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=16, vertical=12),
            visible=False,
            content=ft.Row(
                controls=[
                    self._progress_icon,
                    ft.Column(
                        controls=[
                            ft.Row(
                                controls=[self._current_text, self._status_chip_slot],
                                spacing=SPACE_2,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            ft.Row(
                                controls=[self._progress, self._progress_pct_text],
                                spacing=SPACE_2,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            self._progress_text,
                        ],
                        spacing=SPACE_1,
                        expand=True,
                    ),
                    self._pause_btn,
                    self._cancel_btn,
                ],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        # estado A: trabajos/playlists en descarga + cola activa + completados de la sesión
        self._jobs_col = ft.Column(spacing=SPACE_2, tight=True)
        self._jobs_section = ft.Column(
            controls=[
                section_label(t("downloads.section.jobs")),
                self._jobs_col,
            ],
            spacing=SPACE_2,
            visible=False,
        )

        self._queue_list = ft.ListView(expand=True, spacing=SPACE_0, padding=SPACE_0)
        self._queue_count_text = app_text("0", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._queue_caret = app_icon(PIcons.CARET_DOWN, size=14, color=TEXT_PRIMARY)
        self._queue_header = ft.Container(
            ink=True,
            padding=ft.Padding.symmetric(vertical=SPACE_1),
            on_click=lambda _e: self._toggle_group("queue"),
            content=ft.Row(
                controls=[
                    self._queue_caret,
                    app_text(t("downloads.section.queue"), size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
                    self._queue_count_text,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
        )
        self._session_done_list = ft.Column(spacing=SPACE_0, tight=True)
        self._session_done_count = app_text("0", size=FS_META, color=SUCCESS, font_family=mono_family("regular"))
        self._session_done_caret = app_icon(PIcons.CARET_DOWN, size=14, color=TEXT_PRIMARY)
        self._session_done_header = ft.Container(
            ink=True,
            padding=ft.Padding.symmetric(vertical=SPACE_1),
            on_click=lambda _e: self._toggle_group("session_done"),
            content=ft.Row(
                controls=[
                    self._session_done_caret,
                    app_text(t("downloads.section.session_done"), size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
                    self._session_done_count,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
        )
        self._session_done_section = ft.Column(
            controls=[self._session_done_header, self._session_done_list],
            spacing=SPACE_1,
            visible=False,
        )
        self._queue_section = ft.Column(
            controls=[
                self._jobs_section,
                self._queue_header,
                self._queue_list,
                self._session_done_section,
            ],
            spacing=SPACE_2, expand=True, visible=False,
        )

        # estado B: historial de la carpeta
        self._play_all_btn = _ghost_btn(
            t("downloads.btn.play_downloaded", count=0),
            PIcons.PLAY,
            self._on_play_downloaded,
            height=36,
            disabled=True,
        )
        self._index_btn = _ghost_btn(
            t("downloads.btn.index_to_library"), PIcons.PLUS, self._on_index, height=36,
        )
        self._index_btn.visible = self.library_state is not None
        self._history_list = ft.ListView(expand=True, spacing=SPACE_0, padding=SPACE_0)
        self._history_empty = ft.Container(
            expand=True,
            alignment=ft.Alignment.TOP_LEFT,
            padding=ft.Padding.symmetric(vertical=SPACE_4),
            content=empty_state(
                PIcons.DOWNLOAD_SIMPLE,
                t("downloads.empty.title"),
                t("downloads.empty.subtitle"),
            ),
        )
        self._done_col = ft.Column(spacing=SPACE_0)
        self._failed_col = ft.Column(spacing=SPACE_0)
        self._missing_col = ft.Column(spacing=SPACE_0)
        self._results_panel = ft.Column(controls=[
            self._done_col,
            self._failed_col,
            self._missing_col,
        ], spacing=SPACE_3, expand=True, scroll=ft.ScrollMode.AUTO, visible=False)
        self._history_stack = ft.Column(
            controls=[self._history_list, self._history_empty],
            expand=True,
            spacing=SPACE_0,
        )
        if is_compact(self._page_ref):
            summary_bar: ft.Control = ft.Column(
                controls=[
                    section_label(t("downloads.section.summary")),
                    ft.Row(
                        controls=[self._play_all_btn, self._index_btn],
                        spacing=SPACE_2,
                        run_spacing=SPACE_2,
                        wrap=True,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            )
        else:
            summary_bar = ft.Row(
                controls=[
                    section_label(t("downloads.section.summary")),
                    ft.Container(expand=True),
                    self._play_all_btn,
                    self._index_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        self._history_section = ft.Column(controls=[
            summary_bar,
            self._results_panel,
            self._history_stack,
        ], spacing=SPACE_2, expand=True)

        from ui.components.widgets import seigaiha_decoration

        header_titles = ft.Column(
            controls=[
                kicker(t("downloads.header.kicker")),
                app_text(t("downloads.header.title"), size=FS_PAGE, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
                app_text(
                    t("downloads.header.subtitle"),
                    size=12,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                ),
            ],
            spacing=SPACE_0,
            tight=True,
            expand=not _compact,
        )
        if _compact:
            header_inner: ft.Control = ft.Column(
                controls=[
                    header_titles,
                    ft.Row(
                        controls=[self._count_text, ft.Container(expand=True), self._start_btn],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            )
        else:
            header_inner = ft.Row(
                controls=[header_titles, self._count_text, self._start_btn],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        header = ft.Container(
            bgcolor=BG_PANEL,
            image=seigaiha_decoration(opacity=0.06),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            content=header_inner,
        )

        # Condición persistente que el usuario debe resolver; no un toast.
        self._installing_ffmpeg = False
        self._install_ffmpeg_btn = _ghost_btn(
            t("config.about.deps_install_ffmpeg_btn"),
            PIcons.DOWNLOAD_SIMPLE,
            self._on_install_ffmpeg,
            height=28,
        )
        self._ffmpeg_banner = status_banner(
            t("downloads.ffmpeg.banner"),
            icon=PIcons.WARNING,
            kind="warning",
            action=self._install_ffmpeg_btn,
        )

        self.content = ft.Container(
            content=ft.Column(controls=[
                header,
                self._ffmpeg_banner,
                self._progress_area,
                config_strip,
                self._queue_section,
                self._history_section,
            ], spacing=SPACE_3, expand=True),
            padding=ft.Padding.all(16), expand=True,
        )

    # ── acciones ───────────────────────────────────────────────────────

    def _on_install_ffmpeg(self, _e=None) -> None:
        if self._installing_ffmpeg:
            return
        self._installing_ffmpeg = True
        self._install_ffmpeg_btn.disabled = True
        banner_txt = self._ffmpeg_banner.content.controls[1]
        banner_txt.value = t("config.about.deps_installing_ffmpeg")
        safe_update(self._ffmpeg_banner)

        async def _run() -> None:
            from services.ffmpeg_installer import install_ffmpeg

            last_pct = [-1]

            def _prog(done: int, total: int) -> None:
                if total <= 0:
                    return
                pct = min(100, int(done * 100 / total))
                if pct - last_pct[0] >= 5 or pct == 100:
                    last_pct[0] = pct
                    banner_txt.value = t("config.about.deps_install_ffmpeg_progress", pct=pct)
                    safe_update(self._ffmpeg_banner)

            res = await install_ffmpeg(on_progress=_prog)
            self._installing_ffmpeg = False
            self._install_ffmpeg_btn.disabled = False
            if res.ok:
                notify(self._page_ref, t("config.about.deps_install_ffmpeg_done"), kind="success")
                self._refresh()
            else:
                banner_txt.value = t("downloads.ffmpeg.banner")
                safe_update(self._ffmpeg_banner)
                notify(self._page_ref, res.error or t("downloads.ffmpeg.banner"), kind="error")

        self._page_ref.run_task(_run)

    def _on_format_change(self, e=None) -> None:
        """Persiste el formato elegido para que Config y la próxima cola lo usen."""
        settings_store.set_download_format(
            str(getattr(e.control, "value", "") or "")
        )

    def _on_start(self, e=None) -> None:
        fmt = (self._format_dd.value or DEFAULT_AUDIO_FORMAT).lower()
        self._cancel_requested = False
        try:
            self.app_state.download_selected(audio_format=fmt, destination_dir=self._custom_dir)
        except Exception as exc:  # noqa: BLE001 - la UI no debe caerse
            self.app_state.log(f"[ERROR] No se pudo iniciar la descarga: {exc}")
        self._refresh()

    def _on_pause(self, e=None) -> None:
        """Pausa la cola; si ya estaba pausada, la reanuda."""
        if getattr(self.app_state, "download_paused", False):
            try:
                self.app_state.resume_downloads()
            except Exception as exc:  # noqa: BLE001 - la UI no debe caerse
                self.app_state.log(f"[ERROR] No se pudo reanudar: {exc}")
        else:
            try:
                self.app_state.pause_downloads()
            except Exception as exc:  # noqa: BLE001
                self.app_state.log(f"[ERROR] No se pudo pausar: {exc}")
        self._refresh()

    def _on_cancel(self, e=None) -> None:
        self._cancel_requested = True
        try:
            self.app_state.cancel_downloads()
        except Exception as exc:  # noqa: BLE001
            self.app_state.log(f"[ERROR] No se pudo cancelar la descarga: {exc}")
        self._refresh()

    def _on_open_dir(self, e=None) -> None:
        target = resolve_download_dir(self._custom_dir or None)
        if not open_in_file_manager(target):
            notify(self._page_ref, t("downloads.notify.open_dir_error"), kind="error")

    async def _pick_dir(self) -> None:
        try:
            initial = self._dir if os.path.isdir(self._dir) else None
            path = await self._picker.get_directory_path(
                dialog_title=t("downloads.dialog.pick_dir_title"), initial_directory=initial,
            )
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("downloads.notify.picker_error", error=exc), kind="error")
            return
        if path:
            self._set_dir(path)

    def _on_reset_dir(self, e=None) -> None:
        self._set_dir("")

    def _set_dir(self, path: str) -> None:
        settings_store.set_download_dir(path)
        self._custom_dir = settings_store.get_download_dir()
        self._history_dir = ""  # fuerza recarga del historial
        self._refresh()

    def _on_index(self, e=None) -> None:
        if self.library_state is None:
            return
        target = str(resolve_download_dir(self._custom_dir or None))
        if self.library_state.add_local_folder(target):
            notify(self._page_ref, t("downloads.notify.indexed"))
        self._refresh()

    def _play_path(self, path: str) -> None:
        if not path or not os.path.isfile(path):
            notify(self._page_ref, t("downloads.notify.file_unavailable"), kind="error")
            return
        if self.player_bar is not None and hasattr(self.player_bar, "play_file"):
            self.player_bar.play_file(path)

    def _on_play_downloaded(self, _e=None) -> None:
        valid = [p for p in self._history_paths if p and os.path.isfile(p)]
        if not valid:
            notify(self._page_ref, t("downloads.notify.no_files_to_play"), kind="error")
            return
        if self.player_bar is not None and hasattr(self.player_bar, "play_files"):
            self.player_bar.play_files(valid, start_index=0)

    # ── historial ──────────────────────────────────────────────────────

    async def _load_history(self) -> None:
        folder = self._dir
        self._history_dir = folder

        def _scan() -> list[tuple[str, str, str, int, float]]:
            rows = []
            for path in list_audio_files(folder, limit=_HISTORY_LIMIT):
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                name, ext = os.path.splitext(os.path.basename(path))
                rows.append((path, name, ext.lstrip(".").upper(), st.st_size, st.st_mtime))
            return rows

        rows = await asyncio.to_thread(_scan)
        if folder != self._dir:
            return  # el usuario cambió de carpeta mientras se escaneaba
        self._history_paths = [r[0] for r in rows]
        set_button_text(
            self._play_all_btn,
            t("downloads.btn.play_downloaded", count=len(self._history_paths)),
        )
        self._play_all_btn.disabled = not self._history_paths
        self._history_list.controls = [self._history_row(*r) for r in rows]
        self._sync_history_visibility()
        try:
            self._play_all_btn.update()
            self._history_section.update()
        except Exception:
            try:
                self.update()
            except Exception:
                pass

    def _sync_history_visibility(self) -> None:
        """Única fuente de verdad para visibilidad de resultados, historial y estado vacío."""
        has_results = bool(self._results_panel.visible)
        has_history = bool(self._history_list.controls)
        self._history_stack.visible = not has_results
        self._history_list.visible = (not has_results) and has_history
        self._history_empty.visible = (not has_results) and (not has_history)

    def _history_row(self, path: str, name: str, ext: str, size: int, mtime: float) -> ft.Container:
        return build_history_row(path, name, ext, size, mtime, on_play=self._play_path)

    # ── cola activa ────────────────────────────────────────────────────

    def _toggle_group(self, key: str) -> None:
        if key in self._collapsed_groups:
            self._collapsed_groups.remove(key)
        else:
            self._collapsed_groups.add(key)
        collapsed = key in self._collapsed_groups
        if key == "queue":
            self._queue_list.visible = not collapsed
            self._queue_caret.value = PIcons.CARET_RIGHT if collapsed else PIcons.CARET_DOWN
        elif key == "session_done":
            self._session_done_list.visible = not collapsed
            self._session_done_caret.value = PIcons.CARET_RIGHT if collapsed else PIcons.CARET_DOWN
        else:
            col_map = {
                "done": self._done_col,
                "failed": self._failed_col,
                "missing": self._missing_col,
            }
            col = col_map.get(key)
            if col is not None and col.controls:
                for row in col.controls[1:]:
                    row.visible = not collapsed
                hdr = col.controls[0]
                caret = getattr(hdr, "data", None)
                if caret is not None:
                    caret.value = PIcons.CARET_RIGHT if collapsed else PIcons.CARET_DOWN
        try:
            self.update()
        except Exception:
            pass

    def _rebuild_queue(self, items: list[dict]) -> None:
        self._item_widgets = []
        self._session_done_sig = ()
        self._jobs_sig = ()
        rows: list[ft.Control] = []
        for item in items:
            bar = ft.ProgressBar(value=0, color=ACCENT, bgcolor=BORDER_MUTED, height=2, border_radius=RADIUS_SHARP, visible=False)
            pct = app_text(t("downloads.queue.queued"), size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
            icon = app_icon(PIcons.CLOCK, size=16, color=TEXT_MUTED)
            row = ft.Container(
                border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_ROW)),
                padding=ft.Padding.symmetric(horizontal=8, vertical=10),
                content=ft.Row(controls=[
                    icon,
                    ft.Column(controls=[
                        app_text(item["title"], size=13, color=TEXT_PRIMARY, font_family=FONT_TEXT,
                                 max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                        bar,
                    ], spacing=SPACE_1, expand=True),
                    ft.Container(width=64, alignment=ft.Alignment.CENTER_RIGHT, content=pct),
                ], spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            )
            row._isolated = True
            rows.append(row)
            self._item_widgets.append((item, bar, pct, icon))
        self._queue_list.controls = rows
        self._queue_count_text.value = str(len(items))

    def _sync_queue(self) -> None:
        from core.download_flow import summarize_download_groups

        active_count = 0
        done_items: list[dict] = []
        items_all = [item for item, _bar, _pct, _icon in self._item_widgets]

        for idx, (item, bar, pct, icon) in enumerate(self._item_widgets):
            status = item["status"]
            row_ctrl = self._queue_list.controls[idx] if idx < len(self._queue_list.controls) else None
            is_finished = status in ("done", "skipped")
            if row_ctrl is not None:
                row_ctrl.visible = not is_finished
            if not is_finished:
                active_count += 1
            if status == "done":
                bar.visible = False
                bar.value, bar.color = 1, SUCCESS
                pct.value = t("downloads.queue.done")
                icon.value, icon.color = PIcons.CHECK_CIRCLE, SUCCESS
                icon.font_family = FONT_PHOSPHOR_FILL
                done_items.append(item)
            elif status == "paused":
                bar.visible = True
                bar.color = TEXT_MUTED
                bar.value = (item["percent"] / 100) if item["percent"] > 0 else None
                pct.value = t("downloads.queue.paused")
                icon.value, icon.color = PIcons.PAUSE, TEXT_MUTED
                icon.font_family = FONT_PHOSPHOR
            elif status in ("failed", "cancelled"):
                bar.visible = False
                bar.value, bar.color = 0, ERROR_COL
                pct.value = t("downloads.queue.cancelled") if status == "cancelled" else t("downloads.queue.error")
                icon.value, icon.color = PIcons.WARNING_CIRCLE, ERROR_COL
                icon.font_family = FONT_PHOSPHOR_FILL
            elif status == "skipped":
                bar.visible = False
                bar.value, bar.color = 1, TEXT_MUTED
                pct.value = t("downloads.queue.skipped")
                icon.value, icon.color = PIcons.SKIP_FORWARD, TEXT_MUTED
                icon.font_family = FONT_PHOSPHOR
                done_items.append(item)
            elif status == "running":
                bar.visible = True
                bar.color = ACCENT
                bar.value = (item["percent"] / 100) if item["percent"] > 0 else None
                pct.value = f"{item['percent']:.0f}%" if item["percent"] > 0 else "…"
                icon.value, icon.color = PIcons.DOWNLOAD_SIMPLE, ACCENT
                icon.font_family = FONT_PHOSPHOR
            else:
                bar.visible = False
                bar.value, pct.value = 0, t("downloads.queue.queued")
                icon.value, icon.color = PIcons.CLOCK, TEXT_MUTED
                icon.font_family = FONT_PHOSPHOR

        self._queue_count_text.value = str(active_count)
        self._session_done_count.value = str(len(done_items))
        done_sig = tuple(
            (id(it), it.get("status"), it.get("path"), it.get("title"), it.get("playlist_name"))
            for it in done_items
        )
        if done_sig != self._session_done_sig:
            self._session_done_sig = done_sig
            self._session_done_list.controls = [
                self._build_session_done_row(it) for it in done_items
            ]
        self._session_done_section.visible = bool(done_items)
        self._session_done_list.visible = "session_done" not in self._collapsed_groups

        groups = summarize_download_groups(items_all)
        show_groups = any(g["playlist_name"] for g in groups) or len(groups) > 1
        self._jobs_section.visible = show_groups
        if show_groups:
            jobs_sig = tuple(
                (
                    g["playlist_name"],
                    g["platform"],
                    g["total"],
                    g["running"],
                    g["queued"],
                    g["paused"],
                    g["done"],
                    g["skipped"],
                    g["failed"],
                    g["cancelled"],
                )
                for g in groups
            )
            if jobs_sig != self._jobs_sig:
                self._jobs_sig = jobs_sig
                self._jobs_col.controls = [self._build_job_group_card(g) for g in groups]

    def _build_job_group_card(self, grp: dict) -> ft.Container:
        total = max(1, int(grp.get("total") or 0))
        finished = int(grp.get("done") or 0) + int(grp.get("skipped") or 0)
        failed = int(grp.get("failed") or 0)
        cancelled = int(grp.get("cancelled") or 0)
        running = int(grp.get("running") or 0)
        pending = int(grp.get("queued") or 0) + int(grp.get("paused") or 0)
        plat = str(grp.get("platform") or "")
        title = str(grp.get("label") or t("downloads.job.individual_tracks"))
        parts = [t("downloads.job.completed", finished=finished, total=total)]
        if running:
            parts.append(t("downloads.job.downloading", count=running))
        if pending:
            parts.append(t("downloads.job.pending", count=pending))
        if failed:
            parts.append(t("downloads.job.failed", count=failed))
        if cancelled:
            parts.append(t("downloads.job.cancelled", count=cancelled))
        return ft.Container(
            bgcolor=BG_PANEL,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            app_icon(PIcons.PLAYLIST if grp.get("playlist_name") else PIcons.MUSIC_NOTES, size=16, color=ACCENT),
                            app_text(title, size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True),
                            status_chip(plat, kind="neutral") if plat else ft.Container(),
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.ProgressBar(
                        value=min(1.0, (finished + failed + cancelled) / total),
                        height=3,
                        color=SUCCESS if finished == total else ACCENT,
                        bgcolor=BORDER_MUTED,
                        border_radius=RADIUS_SHARP,
                    ),
                    app_text(" · ".join(parts), size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _build_session_done_row(self, item: dict) -> ft.Container:
        is_skipped = item.get("status") == "skipped"
        path = str(item.get("path") or "")
        pl_name = str(item.get("playlist_name") or "")
        play_btn = app_icon_button(
            PIcons.PLAY,
            size=16,
            icon_color=TEXT_MUTED,
            hover_color_icon=ACCENT,
            tooltip=t("downloads.btn.play"),
            on_click=lambda _e, p=path: self._play_path(p),
            width=28,
            height=28,
        )
        play_btn.visible = bool(path)
        meta = f"{pl_name} · " if pl_name else ""
        meta += t("downloads.queue.skipped") if is_skipped else t("downloads.queue.done")
        return ft.Container(
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_ROW)),
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
            content=ft.Row(
                controls=[
                    app_icon(
                        PIcons.SKIP_FORWARD if is_skipped else PIcons.CHECK_CIRCLE,
                        size=16,
                        color=TEXT_MUTED if is_skipped else SUCCESS,
                    ),
                    app_text(
                        str(item.get("title") or ""),
                        size=12,
                        color=TEXT_PRIMARY,
                        font_family=FONT_TEXT,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                        expand=True,
                    ),
                    app_text(meta, size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")),
                    play_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    # ── refresco ───────────────────────────────────────────────────────

    def refresh(self, *, update: bool = True) -> None:
        """Recarga preferencias externas (formato por defecto desde Config)."""
        self._downloads_dirty = False
        self._format_dd.value = settings_store.get_download_format()
        self._refresh(update=update)

    def _refresh(self, *, update: bool = True) -> None:
        if not getattr(self, "visible", True):
            self._downloads_dirty = True
            return
        self._downloads_dirty = False
        st = self.app_state
        state = st.download_state
        running = state == TransferState.RUNNING
        total = st.download_total
        progress = st.download_progress
        done = st.download_done
        failed = st.download_failed


        on_android = is_android(self._page_ref)
        ffmpeg_ok = ffmpeg_available()
        can_download = ffmpeg_ok or on_android
        self._ffmpeg_banner.visible = not can_download
        if on_android:
            self._format_dd.value = ANDROID_AUDIO_FORMAT
        self._format_dd.disabled = running or on_android
        self._start_btn.disabled = running or st.selected_count == 0 or not can_download
        self._start_btn.tooltip = (
            None if can_download else t("downloads.btn.start_no_ffmpeg_tooltip")
        )
        paused = bool(getattr(st, "download_paused", False))
        self._pause_btn.disabled = not running and not paused
        self._pause_btn.tooltip = (
            t("downloads.btn.resume_tooltip") if paused else t("downloads.btn.pause_tooltip")
        )
        try:
            self._pause_btn.content.controls[1].value = t("downloads.btn.resume") if paused else t("downloads.btn.pause")
        except Exception:
            pass
        self._cancel_btn.disabled = not running or self._cancel_requested
        self._pick_dir_btn.disabled = running
        self._reset_dir_btn.disabled = running
        self._reset_dir_btn.visible = bool(self._custom_dir)
        self._count_text.value = (
            tn("downloads.selected_one", "downloads.selected_other", st.selected_count)
            if st.selected_count
            else ""
        )
        self._dir_text.value = self._dir

        indexed = (
            self.library_state is not None
            and str(Path(self._dir).expanduser()) in self.library_state.local_folders
        )
        if getattr(self, "_indexed_btn_state", None) != indexed:
            self._indexed_btn_state = indexed
            indexed_text = t("downloads.btn.indexed") if indexed else t("downloads.btn.index_to_library")
            indexed_glyph = PIcons.CHECK if indexed else PIcons.PLUS
            self._index_btn.content = ft.Row(
                [app_icon(indexed_glyph, size=18, color=TEXT_MUTED if not indexed else SUCCESS),
                 ft.Text(indexed_text, opacity=1.0, font_family=FONT_HEADLINE)],
                alignment=ft.MainAxisAlignment.CENTER,
                tight=True,
                spacing=SPACE_2,
            )
        self._index_btn.disabled = indexed or running

        self._progress_area.visible = running or (state != TransferState.IDLE and total > 0)
        self._progress.value = (progress / total) if total else 0

        if running and not paused:
            if self._queue_started_at is None or total != self._queue_eta_total:
                self._queue_started_at = time.monotonic()
                self._queue_eta_total = total
        elif not running and not paused:
            self._queue_started_at = None
            self._queue_eta_total = 0

        eta_suffix = ""
        if (
            running
            and not paused
            and progress > 0
            and total > progress
            and self._queue_started_at is not None
        ):
            elapsed = time.monotonic() - self._queue_started_at
            if elapsed >= 1.0:
                eta_s = max(1, int(round((total - progress) * (elapsed / progress))))
                eta_str = f"{eta_s // 60}m {eta_s % 60:02d}s" if eta_s >= 60 else f"{eta_s}s"
                eta_suffix = f" · ETA ~{eta_str}"

        pct_val = int(round((progress / total) * 100)) if total else 0
        self._progress_pct_text.value = f"{pct_val} %" if total else ""
        fmt_label = (self._format_dd.value or DEFAULT_AUDIO_FORMAT).upper()
        speed_val = str(getattr(st, "download_speed", "") or "").strip()
        meta_parts = [fmt_label]
        if speed_val:
            meta_parts.append(speed_val.upper())
        if total:
            meta_parts.append(t("downloads.progress.of", progress=progress, total=total))
        if eta_suffix:
            meta_parts.append(eta_suffix.lstrip(" ·"))
        self._progress_text.value = " · ".join(meta_parts) if total else ""

        if paused:
            self._progress_icon.value = PIcons.PAUSE
            self._progress_icon.color = TEXT_MUTED
            self._status_chip_slot.content = status_chip(t("downloads.chip.paused"), kind="warn")
            self._status_chip_slot.visible = True
        elif running:
            self._progress_icon.value = PIcons.DOWNLOAD_SIMPLE
            self._progress_icon.color = ACCENT
            self._status_chip_slot.content = status_chip(t("downloads.chip.running"), kind="accent")
            self._status_chip_slot.visible = True
        elif state == TransferState.DONE:
            cancelled = total > 0 and progress < total
            self._progress_icon.value = PIcons.CHECK_CIRCLE
            self._progress_icon.color = SUCCESS
            self._status_chip_slot.content = status_chip(
                t("downloads.chip.cancelled") if cancelled else t("downloads.chip.done"),
                kind="warn" if cancelled else "ok",
            )
            self._status_chip_slot.visible = True
        elif state == TransferState.ERROR:
            self._progress_icon.value = PIcons.WARNING_CIRCLE
            self._progress_icon.color = ERROR_COL
            self._status_chip_slot.content = status_chip(t("downloads.chip.error"), kind="err")
            self._status_chip_slot.visible = True
        else:
            self._progress_icon.value = PIcons.DOWNLOAD_SIMPLE
            self._progress_icon.color = TEXT_MUTED
            self._status_chip_slot.visible = False

        if paused and running:
            # yt-dlp tarda un instante en abortar la pista activa; sin esto el
            # encabezado seguiría diciendo «Descargando» y parecería que la
            # pausa no se aplicó.
            self._current_text.value = t("downloads.status.pausing")
        elif paused:
            pending = len(getattr(st, "_download_pending_tracks", []) or [])
            self._current_text.value = (
                t("downloads.status.paused_pending", count=pending) if pending else t("downloads.chip.paused")
            )
        elif running and self._cancel_requested:
            self._current_text.value = t("downloads.status.cancelling")
        elif running:
            self._current_text.value = (
                t("downloads.status.downloading_current", current=st.download_current)
                if st.download_current
                else t("downloads.status.preparing")
            )
        elif state == TransferState.DONE:
            cancelled = total > 0 and progress < total
            omitted = len(getattr(st, "download_skipped", []) or [])
            tail = (
                t("downloads.status.done_tail", ok=len(done), failed=len(failed))
                + (t("downloads.status.done_omitted", omitted=omitted) if omitted else "")
            )
            self._current_text.value = (t("downloads.chip.cancelled") if cancelled else t("downloads.status.completed")) + tail
        elif state == TransferState.ERROR:
            self._current_text.value = t("downloads.status.interrupted")
        else:
            self._current_text.value = ""
        if not running:
            self._cancel_requested = False

        # estado A (cola) vs estado B (historial). Una cola pausada sigue
        # siendo la tarea en curso: ocultarla al pausar hacía parecer que el
        # trabajo había terminado y saltaba al inventario de la carpeta.
        show_queue = running or paused
        self._queue_section.visible = show_queue
        self._history_section.visible = not show_queue
        items = st.download_items
        if show_queue:
            items_key = (id(items), len(items))
            if items_key != self._items_key:
                self._items_key = items_key
                self._rebuild_queue(items)
            self._sync_queue()

        # Panel de resultados de la última tanda: exitosas, omitidas, fallidas
        # y faltantes, cada una con formato, duración, ruta y motivo.
        skipped = list(getattr(st, "download_skipped", []) or [])
        missing = list(getattr(st, "download_missing", []) or [])
        signature = _results_signature(done, skipped, failed, missing)
        if not show_queue and signature != self._results_sig:
            self._results_sig = signature
            self._rebuild_results(done, skipped, failed, missing)

        # recarga el historial al terminar una cola o al cambiar de carpeta
        if (self._was_running and not running) or (not running and self._history_dir != self._dir):
            self._history_dir = self._dir
            try:
                self._page_ref.run_task(self._load_history)
            except Exception:
                pass
        self._was_running = running

        if update:
            try:
                self.update()
            except Exception:
                pass

    # ── panel de resultados ────────────────────────────────────────────

    def _rebuild_results(
        self,
        done: list[dict],
        skipped: list[dict],
        failed: list[dict],
        missing: list[dict],
    ) -> None:
        """Repinta el panel de la última tanda con sus cuatro grupos.

        Cada grupo lleva su encabezado solo si tiene entradas: una cola de 40
        pistas correctas no debe pagar el ruido de tres títulos vacíos.
        """
        self._results_panel.visible = bool(done or skipped or failed or missing)
        self._sync_history_visibility()
        if not self._results_panel.visible:
            return

        # Omitidas primero: son las que el usuario ya tenía y no se tocaron.
        finished = [(d, "skipped") for d in skipped] + [(d, "done") for d in done]
        done_collapsed = "done" in self._collapsed_groups
        done_rows = [
            self._result_row(
                title=_entry_title(d),
                meta=_entry_meta(d),
                detail=_fmt_path(str(d.get("path", "") or "")),
                kind=kind,
                on_play=(
                    (lambda _e, p=str(d.get("path", "")): self._play_path(p))
                    if d.get("path") else None
                ),
                entry=d if kind == "skipped" else None,
            )
            for d, kind in finished
        ]
        for r in done_rows:
            r.visible = not done_collapsed
        self._done_col.controls = (
            [self._group_label(t("downloads.section.session_done"), len(finished), group_key="done")] if finished else []
        ) + done_rows

        retry_all_btn = (
            _ghost_btn(
                t("downloads.btn.retry_all"),
                PIcons.ARROWS_CLOCKWISE,
                lambda _e, entries=list(failed): self._retry(entries),
                height=28,
            )
            if failed
            else None
        )
        failed_collapsed = "failed" in self._collapsed_groups
        failed_rows = [
            self._result_row(
                title=_entry_title(f),
                meta=_entry_meta(f),
                detail=str(f.get("error") or t("downloads.result.unknown_error")),
                kind="failed",
                entry=f,
            )
            for f in failed
        ]
        for r in failed_rows:
            r.visible = not failed_collapsed
        self._failed_col.controls = (
            [self._group_label(t("downloads.section.failed"), len(failed), is_error=True, trailing=retry_all_btn, group_key="failed")]
            if failed
            else []
        ) + failed_rows

        missing_collapsed = "missing" in self._collapsed_groups
        missing_rows = [
            self._result_row(
                title=_entry_title(m),
                meta=_entry_meta(m),
                detail=str(m.get("error") or t("downloads.result.not_attempted")),
                kind="missing",
                entry=m,
            )
            for m in missing
        ]
        for r in missing_rows:
            r.visible = not missing_collapsed
        self._missing_col.controls = (
            [self._group_label(t("downloads.section.missing"), len(missing), group_key="missing")] if missing else []
        ) + missing_rows

    def _group_label(
        self,
        text: str,
        count: int,
        *,
        is_error: bool = False,
        trailing: ft.Control | None = None,
        group_key: str | None = None,
    ) -> ft.Control:
        collapsed = group_key in self._collapsed_groups if group_key else False
        caret = app_icon(
            PIcons.CARET_RIGHT if collapsed else PIcons.CARET_DOWN,
            size=14,
            color=ERROR_COL if is_error else TEXT_PRIMARY,
        )
        controls: list[ft.Control] = [
            caret,
            app_text(
                text,
                size=14,
                color=ERROR_COL if is_error else TEXT_PRIMARY,
                font_family=FONT_HEADLINE_BOLD,
            ),
            app_text(str(count), size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")),
            ft.Container(expand=True),
        ]
        if trailing is not None:
            controls.append(trailing)
        return ft.Container(
            data=caret,
            ink=bool(group_key),
            padding=ft.Padding.only(top=4, bottom=6),
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
            on_click=(lambda _e, k=group_key: self._toggle_group(k)) if group_key else None,
            content=ft.Row(
                controls=controls,
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _result_row(
        self,
        *,
        title: str,
        meta: str,
        detail: str,
        kind: str = "done",
        on_play=None,
        entry: dict | None = None,
    ) -> ft.Container:
        """Fila del panel de resultados."""
        return build_result_row(
            title=title,
            meta=meta,
            detail=detail,
            kind=kind,
            on_play=on_play,
            entry=entry,
            alt_formats=self._alt_formats(entry) if entry is not None else None,
            on_open_recovery=(
                lambda e, k: self._page_ref.run_task(self._open_recovery, e, kind=k)
            ),
            on_retry=(
                lambda e, fmt: self._enqueue_recovery(e, audio_format=fmt)
            ),
        )

    def _alt_formats(self, entry: dict) -> list[str]:
        """Formatos alternativos al de la entrada, sin repetirlo."""
        current = str(entry.get("format") or "").lower()
        formats = (ANDROID_AUDIO_FORMAT,) if is_android(self._page_ref) else AUDIO_FORMATS
        return [f for f in formats if f != current]

    def _retry(self, entries: list[dict], audio_format: str = "") -> None:
        """Reintenta las entradas conservando el contexto por pista."""
        retry_fn = getattr(self.app_state, "retry_downloads", None)
        if not callable(retry_fn):
            if len(entries) == 1:
                self._enqueue_recovery(entries[0], audio_format=audio_format)
                return
            notify(self._page_ref, t("downloads.notify.no_multi_retry"), kind="error")
            return
        try:
            task = retry_fn(entries, audio_format=audio_format)
        except Exception as exc:  # noqa: BLE001 - la UI no debe caerse
            notify(self._page_ref, t("downloads.notify.retry_error", error=exc), kind="error")
            return
        if task is None:
            notify(self._page_ref, t("downloads.notify.no_tracks_to_retry"), kind="error")
            return
        self._refresh()

    def _enqueue_recovery(
        self,
        entry: dict,
        *,
        video_id: str = "",
        candidate_url: str = "",
        audio_format: str = "",
        dlg: ft.AlertDialog | None = None,
    ) -> bool:
        """Reencola una pista recuperada en ``app_state.download_tracks(...)``."""
        if getattr(self.app_state, "download_state", None) == TransferState.RUNNING:
            notify(
                self._page_ref,
                t("downloads.notify.queue_busy"),
                kind="error",
            )
            return False

        track = track_from_entry(entry)
        target_url = (candidate_url or "").strip()
        if not target_url and video_id:
            target_url = f"https://www.youtube.com/watch?v={video_id}"
        if target_url:
            track.source_url = target_url

        fmt = (
            audio_format
            or str((entry or {}).get("format") or "")
            or str(self._format_dd.value or "")
            or DEFAULT_AUDIO_FORMAT
        ).lower().lstrip(".")
        if fmt not in AUDIO_FORMATS:
            fmt = DEFAULT_AUDIO_FORMAT

        entry_dict = entry if isinstance(entry, dict) else {}
        orig_track = entry_dict.get("_track")
        flow = getattr(self.app_state, "_download_flow", None)
        if orig_track is not None and flow is not None and hasattr(flow, "_ctx_for"):
            ctx = dict(flow._ctx_for(orig_track) or {})
        else:
            ctx = dict(getattr(self.app_state, "_download_resume_ctx", {}) or {})
        dest_dir = (
            entry_dict.get("destination_dir")
            if "destination_dir" in entry_dict
            else (ctx.get("destination_dir") if "destination_dir" in ctx else self._custom_dir)
        )
        playlist_name = str(entry_dict.get("playlist_name") or ctx.get("playlist_name") or "")
        platform = str(entry_dict.get("platform") or ctx.get("platform") or "")

        try:
            task = self.app_state.download_tracks(
                [track],
                audio_format=fmt,
                destination_dir=str(dest_dir or ""),
                playlist_name=playlist_name,
                platform=platform,
            )
        except Exception as exc:  # noqa: BLE001 - la UI no debe caerse
            notify(self._page_ref, t("downloads.notify.requeue_error", error=exc), kind="error")
            return False
        if task is None:
            notify(self._page_ref, t("downloads.notify.no_tracks_to_requeue"), kind="error")
            return False

        if dlg is not None:
            close_dialog(self._page_ref, dlg)
        notify(self._page_ref, t("downloads.notify.requeued", name=track.name, fmt=fmt.upper()))
        self._refresh()
        return True

    async def _research(self, entry: dict, *, kind: str = "failed") -> None:
        """Compatibilidad: abre el diálogo compartido de recuperación."""
        await self._open_recovery(entry, kind=kind)

    async def _open_recovery(self, entry: dict, *, kind: str = "failed") -> AlternativeSearchPanel:
        """Abre el diálogo de recuperación: búsqueda alternativa + formato + reencolado."""
        original = track_from_entry(entry)
        initial_fmt = str(
            (entry or {}).get("format") or self._format_dd.value or DEFAULT_AUDIO_FORMAT
        )
        default_reason = (
            t("downloads.result.already_on_disk") if kind == "skipped"
            else t("downloads.result.not_attempted") if kind == "missing"
            else t("downloads.result.unknown_error")
        )
        reason = str((entry or {}).get("error") or default_reason)
        used_video_id = str((entry or {}).get("video_id") or "")

        async def _search(query: str) -> tuple[list[RecoveryCandidate], str]:
            found = await search_youtube_alternatives(
                original, query, entry=entry, app_state=self.app_state,
            )
            candidates = [
                candidate_to_recovery(c, used_video_id=used_video_id)
                for c in (found.get("candidates") or [])[:5]
            ]
            return candidates, str(found.get("error") or "")

        def _pick(cand: RecoveryCandidate, fmt: str, dlg: ft.AlertDialog) -> None:
            payload = cand.payload if isinstance(cand.payload, dict) else {}
            vid = str(payload.get("video_id") or cand.track.id or "")
            url = str(payload.get("url") or cand.track.source_url or "")
            self._enqueue_recovery(
                entry, video_id=vid, candidate_url=url, audio_format=fmt, dlg=dlg,
            )

        dlg, panel = await open_youtube_recovery_dialog(
            self._page_ref,
            original,
            initial_format=initial_fmt,
            reason=reason,
            search_fn=_search,
            on_select=_pick,
            on_retry_format=lambda fmt, dlg: self._enqueue_recovery(
                entry, audio_format=fmt, dlg=dlg,
            ),
        )
        self._recovery_dialog = dlg
        self._recovery_panel = panel
        return panel
