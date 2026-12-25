"""
ui/views/config_view.py — Módulo Config: 8 secciones con construcción perezosa
═════════════════════════════════════════════════════════════════════════════
Navegación lateral de 8 secciones (Conexiones, Reproducción, Descargas,
Biblioteca, Accesibilidad, Apariencia, Datos, Acerca de) con construcción bajo
demanda (solo instancia la sección visible), layout responsivo (<1100 px nav
horizontal superior, >1440 px cuerpo centrado y 2 columnas en Acerca de) y
probes de disco/red fuera del hilo UI.
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, Callable

import flet as ft

from core.config import APP_VERSION, PLATFORM_ORDER, REPO_URL
from core.i18n import t, tn
from services import browser_session, desktop_integration, settings_store, update_flow
from services.authentication import (
    CONFIG_DIR,
    PreFlightResult,
    RELEASES_CACHE_JSON,
    SEARCH_CACHE_JSON,
    TRANSFER_HISTORY_JSONL,
    preflight_result,
    read_browser_json,
    read_env_values,
    read_spotify_cookies,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    AppSwitch,
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    kicker,
    notify,
    open_external,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_INSET,
    BG_LIST,
    BG_PANEL,
    BORDER_CONTROL,
    BORDER_MUTED,
    BORDER_ROW,
    FS_BODY,
    FS_META,
    MOTION_HOVER_MS,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_5,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)
from ui.views.config_sections import (
    CONFIG_SECTIONS,
    build_acerca_section,
    build_accesibilidad_section,
    build_apariencia_section,
    build_biblioteca_section,
    build_conexiones_section,
    build_datos_section,
    build_descargas_section,
    build_reproduccion_section,
    cfg_badge,
)

_COMPACT_PAGE_BP = 1100.0
_COMPACT_VIEW_BP = 1010.0
_WIDE_PAGE_BP = 1440.0
_WIDE_VIEW_BP = 1320.0
_BODY_MAX_W = 780
_BODY_WIDE_ACERCA_W = 980


class _StandaloneAuthAdapter:
    """Adaptador mínimo cuando ConfigView abre ConfigWizard sin AuthManager inyectado."""

    def __init__(self, get_service: Callable[[], Any]) -> None:
        self._get_service = get_service
        self.state = None

    @property
    def service(self):
        return self._get_service()

    def state_log_fn(self, _msg: str) -> None:
        pass

    async def check_sessions(self, platforms: list[str]) -> list[PreFlightResult]:
        svc = self._get_service()
        out: list[PreFlightResult] = []
        for plat in platforms:
            out.append(await _probe_platform_session(svc, plat))
        return out

    def ingest_preflight_results(self, _results: list[PreFlightResult]) -> None:
        pass


async def _probe_platform_session(service: Any, platform: str) -> PreFlightResult:
    """Ejecuta init_* de una plataforma sobre ``MusicApiService`` y devuelve ``PreFlightResult``."""
    if service is None:
        return preflight_result(platform, False, t("config.connections.probe.no_service"))
    try:
        if platform == "YouTube Music":
            ok = await service.init_youtube()
            return preflight_result(platform, ok, service.youtube_auth_error, service.youtube_session_source)
        if platform == "Apple Music":
            ok = await service.init_apple()
            return preflight_result(platform, ok, service.apple_auth_error, service.apple_session_source)
        if platform == "Spotify":
            ok = await service.init_spotify()
            return preflight_result(platform, ok, service.spotify_auth_error, service.spotify_session_source)
    except Exception as exc:  # noqa: BLE001
        return preflight_result(platform, False, str(exc))
    return preflight_result(platform, False, t("config.connections.probe.unsupported_platform"))


class ConfigView(ft.Container):
    """Vista completa de Configuración dividida en 8 secciones perezosas."""

    def __init__(
        self,
        page: ft.Page,
        on_change=None,
        on_welcome=None,
        *,
        on_feedback=None,
        auth_manager=None,
        service=None,
        library_state=None,
        on_open_wizard=None,
        player_bar=None,
    ) -> None:
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT, on_size_change=self._on_size_change)
        self._page_ref = page
        self._on_change = on_change
        self._on_welcome = on_welcome
        self._on_feedback = on_feedback
        self._auth_manager = auth_manager
        self._service = service
        self._library_state = library_state
        self._on_open_wizard = on_open_wizard
        self._player_bar = player_bar

        self._picker = ft.FilePicker()
        if hasattr(page, "services") and isinstance(page.services, list):
            page.services.append(self._picker)

        self._active_section: str = CONFIG_SECTIONS[0][0]
        self._refresh_gen: int = 0
        self._view_width: float = 0.0
        self._is_compact, self._is_wide = self._compute_breakpoints()

        # Caché en memoria de probes asíncronos (sin I/O en __init__)
        self._browser_profiles: list[Any] = []
        self._unsupported_browsers: list[str] = []
        self._provider_status: dict[str, dict[str, str]] = {
            p: {
                "kind": "muted",
                "label": t("config.connections.status.unchecked"),
                "meta": t("config.connections.meta.checking_config"),
            }
            for p in PLATFORM_ORDER
        }
        self._last_cache_text: str = ""
        self._folder_counts: dict[str, int] = {}
        self._data_stats: dict[str, str] = {}

        # Referencias mutables de la sección activa (se reasignan al construir la sección)
        self._provider_ui: dict[str, dict[str, Any]] = {}
        self._browser_dd: ft.Dropdown | None = None
        self._browser_note: ft.Text | None = None
        self._vol_label: ft.Text | None = None
        self._format_dd: ft.Dropdown | None = None
        self._mp4_lyrics_dd: ft.Dropdown | None = None
        self._dir_text: ft.Text | None = None
        self._dir_reset_btn: ft.Control | None = None
        self._local_folders_col: ft.Column | None = None
        self._reindex_btn: ft.Control | None = None
        self._reindex_status: ft.Text | None = None
        self._covers_sw: AppSwitch | None = None
        self._cover_refresh_text: ft.Text | None = None
        self._cover_refresh_btn: ft.Control | None = None
        self._cache_text: ft.Text | None = None
        self._cache_btn: ft.Control | None = None
        self._theme_grid: ft.Row | None = None
        self._theme_tiles: dict[str, ft.Container] = {}
        self._theme_indicators: dict[str, tuple[ft.Container, ft.Container]] = {}
        self._selected_theme_id: str = settings_store.get_theme()
        self._theme_apply_note: ft.Text | None = None
        self._language_seg: Any = None
        self._texture_intensity_seg: Any = None
        self._search_cache_text: ft.Text | None = None
        self._releases_cache_text: ft.Text | None = None
        self._local_index_text: ft.Text | None = None
        self._history_text: ft.Text | None = None
        self._rebuild_index_btn: ft.Control | None = None
        self._version_text: ft.Text | None = None
        self._update_check_btn: ft.Control | None = None
        self._update_result_col: ft.Column | None = None
        self._shortcut_status_text: ft.Text | None = None
        self._deps_status_text: ft.Text | None = None
        self._deps_install_btn: ft.Control | None = None
        self._installing_ffmpeg: bool = False
        self._shortcut_location_text: ft.Text | None = None
        self._shortcut_warning_text: ft.Text | None = None
        self._shortcut_actions_row: ft.Row | None = None

        self._nav_items: dict[str, dict[str, Any]] = {}
        self.content = self._build()

    @property
    def auth_manager(self):
        return self._auth_manager

    @auth_manager.setter
    def auth_manager(self, value) -> None:
        self._auth_manager = value

    @property
    def service(self):
        return self._service

    @service.setter
    def service(self, value) -> None:
        self._service = value

    @property
    def player_bar(self):
        return self._find_player_bar()

    @player_bar.setter
    def player_bar(self, value) -> None:
        self._player_bar = value

    def _find_player_bar(self):
        if self._player_bar is not None:
            return self._player_bar
        roots = list(getattr(self._page_ref, "controls", None) or [])
        seen: set[int] = set()
        while roots:
            node = roots.pop()
            if node is None:
                continue
            nid = id(node)
            if nid in seen:
                continue
            seen.add(nid)
            if callable(getattr(node, "set_volume_level", None)):
                self._player_bar = node
                return node
            child = getattr(node, "content", None)
            if child is not None:
                roots.append(child)
            children = getattr(node, "controls", None)
            if isinstance(children, (list, tuple)):
                roots.extend(children)
        return None

    # ── Responsividad y estructura ─────────────────────────────────────

    def _compute_breakpoints(self, view_width: float = 0.0) -> tuple[bool, bool]:
        page_w = float(getattr(self._page_ref, "width", 0) or 0)
        if page_w <= 0:
            win = getattr(self._page_ref, "window", None)
            page_w = float(getattr(win, "width", 0) or 0)
        if view_width > 0:
            compact = view_width < _COMPACT_VIEW_BP or (0 < page_w < _COMPACT_PAGE_BP)
            wide = (view_width > _WIDE_VIEW_BP or page_w > _WIDE_PAGE_BP) and not compact
            return compact, wide
        if page_w > 0:
            return page_w < _COMPACT_PAGE_BP, page_w > _WIDE_PAGE_BP
        return False, False

    def _on_size_change(self, e: ft.LayoutSizeChangeEvent) -> None:
        try:
            w = float(getattr(e, "width", 0) or 0)
        except (TypeError, ValueError):
            return
        if w <= 0:
            return
        self._view_width = w
        compact, wide = self._compute_breakpoints(w)
        if compact == self._is_compact and wide == self._is_wide:
            return
        self._is_compact = compact
        self._is_wide = wide
        self._rebuild_shell_layout()
        if self._active_section == "acerca":
            self._rebuild_active_section()
        safe_update(self)

    def _build_nav_controls(self, *, horizontal: bool) -> ft.Control:
        self._nav_items = {}
        items: list[ft.Control] = []
        for sec_id, num, label_key, icon_glyph in CONFIG_SECTIONS:
            active = sec_id == self._active_section
            num_txt = app_text(
                num, size=FS_META, color=ACCENT if active else TEXT_MUTED,
                font_family=mono_family("light"), visible=not horizontal,
            )
            ico_ctrl = app_icon(
                icon_glyph, size=15, color=ACCENT if active else TEXT_MUTED, fill=active,
            )
            lbl_txt = app_text(
                t(label_key), size=12, color=TEXT_PRIMARY if active else TEXT_MUTED,
                font_family=FONT_HEADLINE if active else FONT_TEXT,
                no_wrap=True,
            )
            row = ft.Row(
                controls=[num_txt, ico_ctrl, lbl_txt] if not horizontal else [ico_ctrl, lbl_txt],
                spacing=SPACE_2 if not horizontal else SPACE_1,
                tight=horizontal,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            btn = ft.Container(
                content=row,
                bgcolor=ACCENT_HALO if (active and horizontal) else (BG_LIST if active else ft.Colors.TRANSPARENT),
                border=(
                    ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
                    if horizontal
                    else ft.Border.only(left=ft.BorderSide(2.0, ACCENT if active else ft.Colors.TRANSPARENT))
                ),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=10 if horizontal else 12, vertical=7 if horizontal else 9),
                data=sec_id,
                on_click=lambda _e, sid=sec_id: self.select_section(sid),
                animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            )
            self._nav_items[sec_id] = {
                "btn": btn,
                "num": num_txt,
                "icon": ico_ctrl,
                "label": lbl_txt,
            }
            items.append(btn)

        if horizontal:
            cur_meta = next((s for s in CONFIG_SECTIONS if s[0] == self._active_section), CONFIG_SECTIONS[0])
            _, cur_num, cur_lbl_key, cur_glyph = cur_meta
            self._compact_nav_num = app_text(
                cur_num, size=FS_META, color=ACCENT, font_family=mono_family("regular"), no_wrap=True,
            )
            self._compact_nav_ico = app_icon(cur_glyph, size=18, color=ACCENT, fill=True)
            self._compact_nav_lbl = app_text(
                t(cur_lbl_key), size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD,
                expand=True, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
            )
            return ft.Container(
                bgcolor=BG_PANEL,
                border=ft.Border.all(1.0, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
                ink=True,
                on_click=self._open_sections_sheet,
                content=ft.Row(
                    controls=[
                        self._compact_nav_num,
                        self._compact_nav_ico,
                        self._compact_nav_lbl,
                        app_icon(PIcons.CARET_DOWN, size=16, color=TEXT_MUTED),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        return ft.Container(
            width=210,
            content=ft.Column(
                controls=[
                    ft.Container(
                        padding=ft.Padding.only(left=12, bottom=4),
                        content=kicker(t("config.nav.sections_kicker")),
                    ),
                    *items,
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _open_sections_sheet(self, _e=None) -> None:
        """Abre un BottomSheet vertical para elegir sección en modo compacto."""
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        page = self._page_ref
        if page is None:
            return
        sheet_ref: dict[str, ft.BottomSheet | None] = {"sheet": None}

        def _cleanup_sheet() -> None:
            sh = sheet_ref["sheet"]
            if sh is None:
                return
            if hasattr(page, "overlay") and isinstance(page.overlay, list) and sh in page.overlay:
                try:
                    page.overlay.remove(sh)
                except ValueError:
                    pass
            sheet_ref["sheet"] = None

        def _close_sheet() -> None:
            sh = sheet_ref["sheet"]
            if sh is not None:
                sh.open = False
                safe_update(sh)
            _cleanup_sheet()

        def _pick(sid: str) -> None:
            _close_sheet()
            self.select_section(sid)

        rows: list[ft.Control] = []
        for sec_id, num, label_key, glyph in CONFIG_SECTIONS:
            active = sec_id == self._active_section
            rows.append(
                ft.Container(
                    bgcolor=ACCENT_HALO if active else ft.Colors.TRANSPARENT,
                    border=ft.Border.only(
                        left=ft.BorderSide(2.5, ACCENT if active else ft.Colors.TRANSPARENT)
                    ),
                    border_radius=RADIUS_SHARP,
                    padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2 + 2),
                    ink=True,
                    on_click=lambda _ev, sid=sec_id: _pick(sid),
                    content=ft.Row(
                        controls=[
                            app_text(num, size=FS_META, color=ACCENT if active else TEXT_MUTED, font_family=mono_family("light")),
                            app_icon(glyph, size=18, color=ACCENT if active else TEXT_MUTED, fill=active),
                            app_text(
                                t(label_key),
                                size=14,
                                color=TEXT_PRIMARY if active else TEXT_MUTED,
                                font_family=FONT_HEADLINE_BOLD if active else FONT_TEXT,
                                expand=True,
                            ),
                            app_icon(PIcons.CHECK, size=16, color=ACCENT) if active else ft.Container(width=16),
                        ],
                        spacing=SPACE_3,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        from ui.components.widgets import sheet_drag_handle

        sheet = ft.BottomSheet(
            bgcolor=BG_PANEL,
            dismissible=True,
            draggable=True,
            show_drag_handle=False,
            use_safe_area=True,
            on_dismiss=lambda _e: _cleanup_sheet(),
            content=ft.SafeArea(
                avoid_intrusions_top=False,
                content=ft.Container(
                    bgcolor=BG_PANEL,
                    padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_1, bottom=SPACE_4),
                    content=ft.Column(controls=[sheet_drag_handle(on_dismiss=_close_sheet), *rows], spacing=SPACE_1, tight=True, scroll=ft.ScrollMode.AUTO),
                ),
            ),
        )
        sheet_ref["sheet"] = sheet
        if hasattr(page, "overlay") and isinstance(page.overlay, list):
            page.overlay.append(sheet)
        sheet.open = True
        safe_update(page)

    def _sync_nav_selection(self) -> None:
        horizontal = self._is_compact
        if horizontal and hasattr(self, "_compact_nav_lbl"):
            cur_meta = next((s for s in CONFIG_SECTIONS if s[0] == self._active_section), CONFIG_SECTIONS[0])
            _, cur_num, cur_lbl_key, cur_glyph = cur_meta
            self._compact_nav_num.value = cur_num
            self._compact_nav_ico.value = cur_glyph
            self._compact_nav_lbl.value = t(cur_lbl_key)
        for sec_id, refs in self._nav_items.items():
            active = sec_id == self._active_section
            btn: ft.Container = refs["btn"]
            btn.bgcolor = ACCENT_HALO if (active and horizontal) else (BG_LIST if active else ft.Colors.TRANSPARENT)
            btn.border = (
                ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
                if horizontal
                else ft.Border.only(left=ft.BorderSide(2.0, ACCENT if active else ft.Colors.TRANSPARENT))
            )
            refs["num"].color = ACCENT if active else TEXT_MUTED
            refs["icon"].color = ACCENT if active else TEXT_MUTED
            refs["label"].color = TEXT_PRIMARY if active else TEXT_MUTED
            refs["label"].font_family = FONT_HEADLINE if active else FONT_TEXT

    def _body_max_width(self) -> int:
        if self._is_wide and self._active_section == "acerca":
            return _BODY_WIDE_ACERCA_W
        return _BODY_MAX_W

    def _build_section_controls(self, section_id: str) -> list[ft.Control]:
        if section_id == "conexiones":
            return build_conexiones_section(self)
        if section_id == "reproduccion":
            return build_reproduccion_section(self)
        if section_id == "descargas":
            return build_descargas_section(self)
        if section_id == "biblioteca":
            return build_biblioteca_section(self)
        if section_id == "accesibilidad":
            return build_accesibilidad_section(self)
        if section_id == "apariencia":
            return build_apariencia_section(self)
        if section_id == "datos":
            return build_datos_section(self)
        return build_acerca_section(self, wide=self._is_wide)

    def _rebuild_active_section(self) -> None:
        self._body_col.controls = self._build_section_controls(self._active_section)
        self._body_frame.width = None if self._is_compact else self._body_max_width()
        self._body_align.alignment = ft.Alignment.TOP_CENTER if self._is_wide else ft.Alignment.TOP_LEFT

    def _rebuild_shell_layout(self) -> None:
        self._nav_ctrl = self._build_nav_controls(horizontal=self._is_compact)
        self._body_frame.width = None if self._is_compact else self._body_max_width()
        self._body_align.alignment = ft.Alignment.TOP_CENTER if self._is_wide else ft.Alignment.TOP_LEFT
        if self._is_compact:
            self._layout_host.content = ft.Column(
                controls=[self._nav_ctrl, self._body_scroll],
                spacing=SPACE_3,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            )
        else:
            self._layout_host.content = ft.Row(
                controls=[self._nav_ctrl, self._body_scroll],
                spacing=SPACE_5,
                expand=True,
                vertical_alignment=ft.CrossAxisAlignment.START,
            )

    def _build(self) -> ft.Control:
        from ui.components.widgets import seigaiha_decoration

        header = ft.Container(
            bgcolor=BG_PANEL,
            image=seigaiha_decoration(opacity=0.06),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            content=ft.Row(
                controls=[
                    app_icon(PIcons.GEAR, size=18, color=TEXT_MUTED),
                    app_text(t("config.title"), size=16, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                ],
                spacing=SPACE_2,
            ),
        )
        self._body_col = ft.Column(
            controls=self._build_section_controls(self._active_section),
            spacing=SPACE_3,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self._body_frame = ft.Container(
            content=self._body_col,
            width=None if self._is_compact else self._body_max_width(),
        )
        self._body_align = ft.Container(
            content=self._body_frame,
            alignment=ft.Alignment.TOP_CENTER if self._is_wide else ft.Alignment.TOP_LEFT,
        )
        self._body_scroll = ft.Column(
            controls=[self._body_align],
            scroll=ft.ScrollMode.AUTO,
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
        self._layout_host = ft.Container(expand=True)
        self._rebuild_shell_layout()

        body_controls: list[ft.Control] = []
        if not self._is_compact:
            body_controls.extend([
                header,
                ft.Divider(height=1, color=BORDER_MUTED),
            ])
        body_controls.append(self._layout_host)

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(12 if self._is_compact else 16),
            content=ft.Column(
                controls=body_controls,
                spacing=SPACE_3,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )

    def select_section(self, section_id: str, *, update: bool = True) -> None:
        """Cambia la sección visible instanciando solo sus controles."""
        valid_ids = {s[0] for s in CONFIG_SECTIONS}
        if section_id not in valid_ids or section_id == self._active_section:
            return
        self._active_section = section_id
        self._sync_nav_selection()
        self._rebuild_active_section()
        self._schedule_probe()
        if update:
            safe_update(self)

    # ── Estado y probes asíncronos ─────────────────────────────────────

    @property
    def _download_dir(self) -> str:
        from engine.download_paths import resolve_download_dir

        try:
            return str(resolve_download_dir(settings_store.get_download_dir() or None, create=False))
        except Exception:
            return settings_store.get_download_dir() or ""

    @staticmethod
    def _cache_size_text() -> str:
        from services import cover_cache

        try:
            total = sum(f.stat().st_size for f in cover_cache.CACHE_DIR.iterdir() if f.is_file())
        except OSError:
            return t("config.library.cache.empty")
        if not total:
            return t("config.library.cache.empty")
        return t("config.library.cache.size", mb=f"{total / (1024 * 1024):.1f}")

    def _is_mounted(self) -> bool:
        try:
            return self.page is not None
        except RuntimeError:
            return False

    def refresh(self, *, update: bool = True) -> None:
        """Recarga controles visibles desde ``settings_store`` y lanza probe en segundo plano."""
        self._sync_visible_controls()
        if update:
            safe_update(self)
        self._schedule_probe()

    def _sync_visible_controls(self) -> None:
        if self._format_dd is not None:
            self._format_dd.value = settings_store.get_download_format()
        if self._mp4_lyrics_dd is not None:
            self._mp4_lyrics_dd.value = settings_store.get_lyrics_mp4_mode()
        if self._covers_sw is not None:
            self._covers_sw.value = settings_store.get_covers_online()
        if self._dir_text is not None:
            self._dir_text.value = self._download_dir
        if self._dir_reset_btn is not None:
            self._dir_reset_btn.visible = bool(settings_store.get_download_dir())
        if self._language_seg is not None:
            self._language_seg.value = settings_store.get_language()
        if self._active_section == "biblioteca" and self._local_folders_col is not None:
            self._render_local_folders_list()
        if self._active_section == "conexiones":
            if self._browser_dd is not None:
                self._browser_dd.value = settings_store.get_preferred_browser() or "__auto__"
            for plat in PLATFORM_ORDER:
                self._apply_provider_status_ui(plat)

    def _schedule_probe(self) -> None:
        if self._active_section not in {"conexiones", "biblioteca", "datos", "acerca"}:
            return
        self._refresh_gen += 1
        gen = self._refresh_gen
        try:
            self._page_ref.run_task(self._refresh_async, gen, self._active_section)
        except Exception:
            try:
                asyncio.get_running_loop().create_task(self._refresh_async(gen, self._active_section))
            except Exception:
                pass

    async def _refresh_async(self, gen: int, section: str) -> None:
        if section == "conexiones":
            profiles, unsupported, overrides = await asyncio.to_thread(self._probe_connections)
            if gen != self._refresh_gen or not self._is_mounted() or self._active_section != "conexiones":
                return
            self._browser_profiles = profiles
            self._unsupported_browsers = unsupported
            self._ingest_connection_probe(profiles, overrides)
            self._refresh_connections_ui()
        elif section == "biblioteca":
            cache_text, counts = await asyncio.to_thread(self._probe_library)
            if gen != self._refresh_gen or not self._is_mounted() or self._active_section != "biblioteca":
                return
            self._last_cache_text = cache_text
            self._folder_counts = counts
            if self._cache_text is not None:
                self._cache_text.value = cache_text
            self._render_local_folders_list()
        elif section == "datos":
            stats = await asyncio.to_thread(self._probe_data_stats)
            if gen != self._refresh_gen or not self._is_mounted() or self._active_section != "datos":
                return
            self._data_stats = stats
            if self._search_cache_text is not None:
                self._search_cache_text.value = stats["search_cache"]
            if self._releases_cache_text is not None:
                self._releases_cache_text.value = stats.get("releases_cache", "")
            if self._local_index_text is not None:
                self._local_index_text.value = stats["local_index"]
            if self._history_text is not None:
                self._history_text.value = stats["history"]
        elif section == "acerca":
            from engine.download_paths import check_external_dependencies

            env, st, deps = await asyncio.to_thread(
                lambda: (
                    desktop_integration.get_runtime_environment(),
                    desktop_integration.get_shortcut_status(),
                    check_external_dependencies(),
                )
            )
            if gen != self._refresh_gen or not self._is_mounted() or self._active_section != "acerca":
                return
            self._apply_shortcut_ui(env, st)
            self._apply_deps_ui(deps)
        safe_update(self)

    # ── Probes síncronos ejecutados en asyncio.to_thread ───────────────

    def _probe_connections(self) -> tuple[list[Any], list[str], dict[str, bool]]:
        profiles = browser_session.detect()
        unsupported = browser_session.unsupported_browsers()
        bj = read_browser_json()
        env = read_env_values()
        sc = read_spotify_cookies()
        sp_c = sc.get("cookies", {}) if isinstance(sc, dict) else {}
        overrides = {
            "YouTube Music": bool(str(bj.get("Cookie", "") or "").strip() or str(bj.get("Authorization", "") or "").strip()),
            "Apple Music": bool(env.get("APPLE_MUSIC_USER_TOKEN", "").strip()),
            "Spotify": bool(isinstance(sp_c, dict) and sp_c.get("sp_dc") and sp_c.get("sp_key")),
        }
        return profiles, unsupported, overrides

    def _ingest_connection_probe(self, profiles: list[Any], overrides: dict[str, bool]) -> None:
        last_results = {
            r.platform: r
            for r in (getattr(self._auth_manager, "_last_results", None) or [])
        }
        prof_label = profiles[0].label if profiles else ""
        for plat in PLATFORM_ORDER:
            res = last_results.get(plat)
            eff_pref = settings_store.get_effective_preferred_browser(plat)
            if res is not None:
                self._provider_status[plat] = {
                    "kind": "ok" if res.ok else ("warn" if not res.expired else "err"),
                    "label": t("config.connections.status.valid") if res.ok else t("config.connections.status.check"),
                    "meta": t("config.connections.meta.source", source=res.source) if (res.ok and res.source) else (res.error[:90] or t("config.connections.status.unverified")),
                }
            elif overrides.get(plat):
                self._provider_status[plat] = {
                    "kind": "ok",
                    "label": t("config.connections.status.override"),
                    "meta": t("config.connections.meta.override"),
                }
            elif eff_pref:
                self._provider_status[plat] = {
                    "kind": "warn",
                    "label": t("config.connections.status.preferred"),
                    "meta": t("config.connections.meta.preferred", browser=eff_pref),
                }
            elif prof_label:
                self._provider_status[plat] = {
                    "kind": "warn",
                    "label": t("config.connections.status.browser"),
                    "meta": t("config.connections.meta.browser_profile", profile=prof_label),
                }
            else:
                self._provider_status[plat] = {
                    "kind": "muted",
                    "label": t("config.connections.status.no_session"),
                    "meta": t("config.connections.meta.no_session"),
                }

    def _probe_library(self) -> tuple[str, dict[str, int]]:
        from services.local_index import SYNC_SCAN_LIMIT, quick_count

        counts: dict[str, int] = {}
        for folder in settings_store.get_local_folders():
            try:
                counts[folder] = quick_count(folder, limit=SYNC_SCAN_LIMIT)
            except Exception:
                counts[folder] = 0
        return self._cache_size_text(), counts

    @staticmethod
    def _probe_data_stats() -> dict[str, str]:
        from services.local_index import LOCAL_INDEX_JSON, LOCAL_THUMBNAILS_JSON

        def _fmt_bytes(num: int) -> str:
            if num < 1024:
                return f"{num} B"
            if num < 1024 * 1024:
                return f"{num / 1024:.1f} KB"
            return f"{num / (1024 * 1024):.1f} MB"

        search_txt = t("config.data.search_cache.empty")
        if SEARCH_CACHE_JSON.is_file():
            try:
                sz = SEARCH_CACHE_JSON.stat().st_size
                raw = json.loads(SEARCH_CACHE_JSON.read_text(encoding="utf-8"))
                n = len(raw) if isinstance(raw, dict) else 0
                search_txt = tn(
                    "config.data.search_cache.stats.one",
                    "config.data.search_cache.stats.other",
                    n,
                    size=_fmt_bytes(sz),
                )
            except (OSError, ValueError):
                search_txt = t("config.data.file_unreadable")

        idx_txt = t("config.data.local_index.empty")
        if LOCAL_INDEX_JSON.is_file():
            try:
                sz = LOCAL_INDEX_JSON.stat().st_size
                if LOCAL_THUMBNAILS_JSON.is_file():
                    sz += LOCAL_THUMBNAILS_JSON.stat().st_size
                raw = json.loads(LOCAL_INDEX_JSON.read_text(encoding="utf-8"))
                entries = raw.get("files", raw.get("entries", raw)) if isinstance(raw, dict) else {}
                n = len(entries) if isinstance(entries, dict) else 0
                idx_txt = tn(
                    "config.data.local_index.stats.one",
                    "config.data.local_index.stats.other",
                    n,
                    size=_fmt_bytes(sz),
                )
            except (OSError, ValueError):
                idx_txt = t("config.data.file_unreadable")

        hist_txt = tn("config.data.history.count.one", "config.data.history.count.other", 0)
        if TRANSFER_HISTORY_JSONL.is_file():
            try:
                with TRANSFER_HISTORY_JSONL.open(encoding="utf-8") as fh:
                    n = sum(1 for ln in fh if ln.strip())
                hist_txt = tn("config.data.history.count.one", "config.data.history.count.other", n)
            except OSError:
                hist_txt = t("config.data.history.unreadable")

        releases_txt = t("config.data.releases_cache.empty")
        release_files = [p for p in ConfigView._releases_cache_paths() if p.is_file()]
        if release_files:
            try:
                sz = sum(p.stat().st_size for p in release_files)
                releases_txt = _fmt_bytes(sz)
            except OSError:
                releases_txt = t("config.data.file_unreadable")

        return {
            "search_cache": search_txt,
            "releases_cache": releases_txt,
            "local_index": idx_txt,
            "history": hist_txt,
        }

    @staticmethod
    def _releases_cache_paths() -> tuple[Path, ...]:
        legacy = CONFIG_DIR / "releases_cache.json"
        if legacy != RELEASES_CACHE_JSON:
            return (RELEASES_CACHE_JSON, legacy)
        return (RELEASES_CACHE_JSON,)

    # ── Conexiones helpers & handlers ──────────────────────────────────

    def _browser_dropdown_options(self) -> list[tuple[str, str]]:
        opts = [("__auto__", t("config.connections.browser.auto"))]
        seen = {"__auto__"}
        for prof in self._browser_profiles:
            if prof.label not in seen:
                seen.add(prof.label)
                opts.append((prof.label, prof.label))
        saved = settings_store.get_preferred_browser()
        if saved and saved not in seen:
            opts.append((saved, t("config.connections.browser.saved", browser=saved)))
        return opts

    def _browser_note_value(self) -> str:
        parts: list[str] = []
        if self._unsupported_browsers:
            parts.append(
                t(
                    "config.connections.browser.unsupported",
                    browsers=", ".join(self._unsupported_browsers[:3]),
                )
            )
        diag = browser_session.browser_diagnostic_note(settings_store.get_preferred_browser() or None)
        if diag:
            parts.append(diag)
        return " · ".join(parts)

    def _apply_provider_status_ui(self, platform: str) -> None:
        refs = self._provider_ui.get(platform)
        if not refs:
            return
        st = self._provider_status.get(platform) or {
            "kind": "muted",
            "label": t("config.connections.status.unchecked"),
            "meta": "",
        }
        refs["badge"].content = cfg_badge(st["label"], st["kind"])
        refs["meta"].value = st["meta"]

    def _refresh_connections_ui(self) -> None:
        for plat in PLATFORM_ORDER:
            self._apply_provider_status_ui(plat)
        if self._browser_dd is not None:
            self._browser_dd.options = [ft.dropdown.Option(key=k, text=t) for k, t in self._browser_dropdown_options()]
            self._browser_dd.value = settings_store.get_preferred_browser() or "__auto__"
        if self._browser_note is not None:
            note = self._browser_note_value()
            self._browser_note.value = note
            self._browser_note.visible = bool(note)

    def _resolve_service(self):
        if self._auth_manager is not None and getattr(self._auth_manager, "service", None) is not None:
            return self._auth_manager.service
        return self._service

    def _on_verify_platform(self, platform: str) -> None:
        try:
            self._page_ref.run_task(self._verify_platform_async, platform)
        except Exception:
            asyncio.create_task(self._verify_platform_async(platform))

    async def _verify_platform_async(self, platform: str) -> None:
        refs = self._provider_ui.get(platform)
        if refs:
            refs["spinner"].visible = True
            refs["verify_btn"].disabled = True
            safe_update(self)
        try:
            browser_session.clear_cache()
            if self._auth_manager is not None:
                results = await self._auth_manager.check_sessions([platform])
                self._auth_manager.ingest_preflight_results(results)
            else:
                svc = self._resolve_service()
                if svc is None:
                    self._provider_status[platform] = {
                        "kind": "warn",
                        "label": t("config.connections.status.no_service"),
                        "meta": t("config.connections.meta.no_service"),
                    }
                    self._apply_provider_status_ui(platform)
                    notify(self._page_ref, t("config.connections.notify.no_service", platform=platform), kind="error")
                    return
                results = [await _probe_platform_session(svc, platform)]
            for res in results:
                if res.platform != platform:
                    continue
                self._provider_status[platform] = {
                    "kind": "ok" if res.ok else ("err" if res.expired else "warn"),
                    "label": t("config.connections.status.valid") if res.ok else t("config.connections.status.check"),
                    "meta": (
                        t("config.connections.meta.active_source", source=res.source) if (res.ok and res.source)
                        else (res.error[:100] or t("config.connections.meta.unconfirmed"))
                    ),
                }
                self._apply_provider_status_ui(platform)
                notify(
                    self._page_ref,
                    t("config.connections.notify.valid", platform=platform)
                    if res.ok
                    else t("config.connections.notify.error", platform=platform, error=res.error[:120] or t("config.connections.notify.check_fallback")),
                    kind="info" if res.ok else "error",
                )
        finally:
            if refs:
                refs["spinner"].visible = False
                refs["verify_btn"].disabled = False
            safe_update(self)

    def _on_sign_out_platform(self, platform: str) -> None:
        try:
            self._page_ref.run_task(self._sign_out_platform_async, platform)
        except Exception:
            asyncio.create_task(self._sign_out_platform_async(platform))

    async def _sign_out_platform_async(self, platform: str) -> None:
        from services.authentication import clear_platform_credentials

        def _clear() -> None:
            clear_platform_credentials(platform)
            browser_session.clear_cache()

        await asyncio.to_thread(_clear)
        svc = self._resolve_service()
        clients = getattr(svc, "_clients", None) if svc is not None else None
        if isinstance(clients, dict) and platform in clients:
            cl = clients[platform]
            for attr in ("_ytm", "_sp_login", "_apple_headers", "_apple_token"):
                if hasattr(cl, attr):
                    setattr(cl, attr, None)
        if self._auth_manager is not None:
            st = getattr(self._auth_manager, "state", None)
            if st is not None and hasattr(st, "auth_session_ok"):
                st.auth_session_ok[platform] = False
        self._provider_status[platform] = {
            "ok": False,
            "source": "",
            "error": t("manage.sidebar.signed_out_one", platform=platform),
        }
        self._apply_provider_status_ui(platform)
        safe_update(self)
        notify(self._page_ref, t("manage.sidebar.signed_out_one", platform=platform), kind="info")

    def _on_open_platform_wizard(self, platform: str | None) -> None:
        if self._on_open_wizard is not None:
            self._on_open_wizard(platform)
            return
        if self._auth_manager is not None:
            self._auth_manager.open_wizard(platform)
            return
        if self._resolve_service() is None:
            notify(self._page_ref, t("config.connections.notify.wizard_no_service"), kind="error")
            return
        from ui.setup.config_wizard import ConfigWizard

        def _on_standalone_saved() -> None:
            self._schedule_probe()
            self._changed()

        adapter = _StandaloneAuthAdapter(self._resolve_service)
        wiz = ConfigWizard(self._page_ref, adapter, on_saved=_on_standalone_saved)  # type: ignore[arg-type]
        wiz.open(initial_platform=platform)

    def _on_preferred_browser_change(self, e=None) -> None:
        val = str(getattr(e.control, "value", "") or "")
        pref = "" if val == "__auto__" else val
        settings_store.set_preferred_browser(pref)
        svc = self._resolve_service()
        if svc is not None:
            for attr in ("youtube_preferred_source", "apple_preferred_source", "spotify_preferred_source"):
                if hasattr(svc, attr):
                    setattr(svc, attr, None)
        browser_session.clear_cache()
        self._schedule_probe()
        self._changed()

    # ── Reproducción, Descargas, Accesibilidad y Apariencia handlers ───

    def _persist_bool(self, setter: Callable[[bool], None], value: Any) -> None:
        setter(bool(value))
        self._changed()

    def _on_lyrics_provider_change(self, e=None) -> None:
        sel = list(getattr(e.control, "selected", None) or [])
        if sel:
            settings_store.set_lyrics_provider(str(sel[0]))
            self._changed()

    def _on_volume_sliding(self, e=None) -> None:
        frac = max(0.0, min(1.0, float(getattr(e.control, "value", 0) or 0)))
        pct = int(round(frac * 100))
        if self._vol_label is not None:
            self._vol_label.value = f"{pct} %"
            safe_update(self._vol_label)
        pb = self._find_player_bar()
        if pb is not None:
            try:
                pb.set_volume_level(frac, persist=False)
            except Exception:
                pass

    def _on_volume_commit(self, e=None) -> None:
        frac = max(0.0, min(1.0, float(getattr(e.control, "value", 0) or 0)))
        pct = int(round(frac * 100))
        if self._vol_label is not None:
            self._vol_label.value = f"{pct} %"
            safe_update(self._vol_label)
        pb = self._find_player_bar()
        if pb is not None:
            try:
                pb.set_volume_level(frac, persist=True)
            except Exception:
                pass
        settings_store.set_volume(frac)
        self._changed()

    def _on_format_change(self, e=None) -> None:
        settings_store.set_download_format(str(getattr(e.control, "value", "") or ""))
        self._changed()

    def _on_embed_lyrics_change(self, e=None) -> None:
        enabled = bool(getattr(e.control, "value", False))
        settings_store.set_lyrics_embed_tags(enabled)
        self._changed()

    def _on_lyrics_mp4_mode_change(self, e=None) -> None:
        settings_store.set_lyrics_mp4_mode(str(getattr(e.control, "value", "") or ""))
        self._changed()

    def _on_fade_change(self, e=None) -> None:
        try:
            sec = int(getattr(e.control, "value", 0) or 0)
        except (TypeError, ValueError):
            sec = 0
        settings_store.set_fade_seconds(sec)
        self._changed()

    def _open_audio_effects(self) -> None:
        pb = self._find_player_bar()
        if pb is not None and callable(getattr(pb, "open_audio_effects_dialog", None)):
            pb.open_audio_effects_dialog()

    async def _on_pick_dir(self, e=None) -> None:
        try:
            current = self._download_dir
            path = await self._picker.get_directory_path(
                dialog_title=t("config.downloads.dest.picker_title"),
                initial_directory=current if os.path.isdir(current) else None,
            )
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("config.common.picker_error", error=exc), kind="error")
            return
        if path:
            settings_store.set_download_dir(path)
            self._sync_visible_controls()
            safe_update(self)
            self._changed()

    def _on_reset_dir(self, e=None) -> None:
        settings_store.set_download_dir("")
        self._sync_visible_controls()
        safe_update(self)
        self._changed()

    def _on_library_sort_change(self, e=None) -> None:
        settings_store.set_library_sort_order(str(getattr(e.control, "value", "") or ""))
        self._changed()

    def _on_texture_change(self, e) -> None:
        if e.control.selected:
            val = next(iter(e.control.selected))
            settings_store.set_bg_texture(val)
            if self._texture_intensity_seg is not None:
                self._texture_intensity_seg.disabled = val != "sei"
                safe_update(self._texture_intensity_seg)
            self._changed()

    def _on_texture_intensity_change(self, e) -> None:
        if getattr(e.control, "disabled", False) or settings_store.get_bg_texture() != "sei":
            return
        if e.control.selected:
            settings_store.set_bg_texture_intensity(next(iter(e.control.selected)))
            self._changed()

    def _on_scene_blur_change(self, e=None) -> None:
        val = bool(getattr(e.control, "value", True)) if e is not None else True
        settings_store.set_scene_blur_bg(val)
        self._changed()

    def _on_flow_mix_change(self, e) -> None:
        if e.control.selected:
            settings_store.set_flow_mix(next(iter(e.control.selected)))
            self._changed()

    def _on_home_releases_change(self, e=None) -> None:
        val = bool(getattr(e.control, "value", True)) if e is not None else True
        settings_store.set_home_show_releases(val)
        self._changed()

    def _on_explicit_badge_change(self, e) -> None:
        raw = getattr(e.control, "value", None)
        if not raw and getattr(e.control, "selected", None):
            raw = next(iter(e.control.selected), "hanko")
        settings_store.set_explicit_badge_style(str(raw or "hanko"))
        self._changed()

    def _on_language_change(self, e) -> None:
        raw = getattr(e.control, "value", None)
        if not raw and getattr(e.control, "selected", None):
            raw = next(iter(e.control.selected), "auto")
        settings_store.set_language(str(raw or "auto"))
        lang = settings_store.get_language()
        notify(
            self._page_ref,
            t("config.appearance.language.restart_notice", language=t(f"config.appearance.language.{lang}")),
        )
        self._changed()

    def _on_theme_change(self, e=None, *, theme_id: str | None = None) -> None:
        val = str(
            theme_id
            if theme_id is not None
            else (getattr(e.control, "value", "sala") if e is not None else "sala")
        ).strip().lower() or "sala"
        self._selected_theme_id = val
        for tid, tile in self._theme_tiles.items():
            sel = tid == val
            tile.bgcolor = ACCENT_HALO if sel else BG_INSET
            tile.border = ft.Border.all(
                1.5 if sel else 0.8,
                ACCENT if sel else BORDER_CONTROL,
            )
            ind = self._theme_indicators.get(tid)
            if ind is not None:
                ind_box, ind_dot = ind
                ind_box.border = ft.Border.all(1.2, ACCENT if sel else BORDER_CONTROL)
                ind_dot.bgcolor = ACCENT if sel else ft.Colors.TRANSPARENT
        safe_update(self._theme_grid)

    def _on_apply_theme(self, e=None) -> None:
        from ui.theme.tokens import reload_theme_live
        from ui.views.config_sections import THEMES

        val = (self._selected_theme_id or settings_store.get_theme() or "sala").strip().lower()
        settings_store.set_theme(val)
        resolved = reload_theme_live(self._page_ref, val)
        self._selected_theme_id = resolved
        self._rebuild_shell_layout()
        self._rebuild_active_section()
        safe_update(self)
        safe_update(self._page_ref)
        name = next((t(th["name"]) for th in THEMES if th["id"] == resolved), resolved)
        notify(self._page_ref, t("config.appearance.theme.notify_applied", name=name))
        self._changed()

    def _on_enhanced_focus_change(self, e=None) -> None:
        from ui.components.widgets import apply_accessibility_theme

        val = bool(getattr(e.control, "value", False))
        settings_store.set_enhanced_focus(val)
        apply_accessibility_theme(self._page_ref)
        notify(
            self._page_ref,
            t("config.accessibility.focus.notify_on") if val else t("config.accessibility.focus.notify_off"),
        )
        self._changed()

    def _on_ui_scale_change(self, e=None) -> None:
        from ui.components.widgets import apply_accessibility_theme

        raw = getattr(e.control, "value", "100") if e is not None else "100"
        try:
            scale = int(raw or 100)
        except (TypeError, ValueError):
            scale = 100
        settings_store.set_ui_scale(scale)
        apply_accessibility_theme(self._page_ref)
        notify(self._page_ref, t("config.accessibility.scale.notify_ui", scale=settings_store.get_ui_scale()))
        self._changed()

    def _on_font_scale_change(self, e=None) -> None:
        from ui.components.widgets import apply_accessibility_theme

        raw = getattr(e.control, "value", "100") if e is not None else "100"
        try:
            scale = int(raw or 100)
        except (TypeError, ValueError):
            scale = 100
        settings_store.set_font_scale(scale)
        apply_accessibility_theme(self._page_ref)
        notify(self._page_ref, t("config.accessibility.scale.notify_font", scale=settings_store.get_font_scale()))
        self._changed()

    # ── Biblioteca handlers (carpetas con confirmación, caché, portadas)

    def _render_local_folders_list(self) -> None:
        if self._local_folders_col is None:
            return
        folders = settings_store.get_local_folders()
        if not folders:
            self._local_folders_col.controls = [
                app_text(t("config.library.folders.empty"), size=11, color=TEXT_MUTED, font_family=FONT_TEXT)
            ]
            return
        rows: list[ft.Control] = []
        for folder in folders:
            count = self._folder_counts.get(folder)
            count_str = (
                tn("config.library.folders.track_count.one", "config.library.folders.track_count.other", count)
                if count is not None
                else "…"
            )
            row = ft.Container(
                padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                bgcolor=BG_LIST,
                border=ft.Border.all(0.6, BORDER_ROW),
                border_radius=RADIUS_SM,
                content=ft.Row(
                    controls=[
                        app_icon(PIcons.FOLDER, size=16, color=TEXT_MUTED),
                        app_text(
                            folder, size=11, color=TEXT_PRIMARY, font_family=mono_family("light"),
                            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True,
                        ),
                        app_text(count_str, size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")),
                        app_icon_button(
                            PIcons.X,
                            size=14,
                            width=28,
                            height=28,
                            tooltip=t("config.library.folders.tooltip_remove"),
                            on_click=lambda _e, f=folder: self._on_remove_local_folder(f),
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            row._isolated = True
            rows.append(row)
        self._local_folders_col.controls = rows

    async def _on_add_local_folder(self, e=None) -> None:
        try:
            path = await self._picker.get_directory_path(dialog_title=t("config.library.folders.picker_title"))
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("config.common.picker_error", error=exc), kind="error")
            return
        if not path:
            return
        added = settings_store.add_local_folder(path)
        if not added:
            notify(self._page_ref, t("config.library.folders.notify_duplicate"))
            return
        self._render_local_folders_list()
        safe_update(self)
        self._schedule_probe()
        self._changed()

    def _on_remove_local_folder(self, folder: str) -> None:
        try:
            self._page_ref.run_task(self._remove_local_folder_async, folder)
        except Exception:
            asyncio.create_task(self._remove_local_folder_async(folder))

    async def _remove_local_folder_async(self, folder: str) -> None:
        confirmed = await self._ask_confirm(
            t("config.library.folders.remove_title"),
            t("config.library.folders.remove_message", folder=folder),
            confirm_label=t("config.library.folders.remove_confirm"),
        )
        if not confirmed:
            return
        if settings_store.remove_local_folder(folder):
            self._folder_counts.pop(folder, None)
            self._render_local_folders_list()
            safe_update(self)
            notify(self._page_ref, t("config.library.folders.notify_removed"))
            self._changed()

    async def _on_reindex_folders(self, e=None) -> None:
        folders = settings_store.get_local_folders()
        if not folders:
            notify(self._page_ref, t("config.library.folders.notify_none_to_reindex"))
            return
        from services.local_index import save_shared_index, scan_folder_async

        if self._reindex_btn is not None:
            self._reindex_btn.disabled = True
        if self._reindex_status is not None:
            self._reindex_status.visible = True
            self._reindex_status.value = t("config.library.folders.reindexing")
        safe_update(self)

        total_tracks = 0
        try:
            for folder in folders:
                tracks = await scan_folder_async(folder)
                self._folder_counts[folder] = len(tracks)
                total_tracks += len(tracks)
            await asyncio.to_thread(save_shared_index)
            if self._reindex_status is not None:
                self._reindex_status.value = tn(
                    "config.library.folders.reindexed_status.one",
                    "config.library.folders.reindexed_status.other",
                    total_tracks,
                )
            self._render_local_folders_list()
            notify(
                self._page_ref,
                tn(
                    "config.library.folders.notify_reindexed.one",
                    "config.library.folders.notify_reindexed.other",
                    total_tracks,
                ),
            )
        except Exception as exc:  # noqa: BLE001
            if self._reindex_status is not None:
                self._reindex_status.value = t("config.library.folders.reindex_error", error=exc)
            notify(self._page_ref, t("config.library.folders.reindex_error", error=exc), kind="error")
        finally:
            if self._reindex_btn is not None:
                self._reindex_btn.disabled = False
            safe_update(self)

    def _on_covers_change(self, e=None) -> None:
        settings_store.set_covers_online(bool(getattr(e.control, "value", False)))
        self._changed()

    async def _on_clear_cache(self, e=None) -> None:
        from services import cover_cache

        def _clear() -> int:
            removed = 0
            try:
                for entry in cover_cache.CACHE_DIR.iterdir():
                    if entry.is_file():
                        entry.unlink(missing_ok=True)
                        removed += 1
            except OSError:
                pass
            return removed

        removed = await asyncio.to_thread(_clear)
        self._schedule_probe()
        notify(
            self._page_ref,
            tn("config.library.cache.notify_cleared.one", "config.library.cache.notify_cleared.other", removed)
            if removed
            else t("config.library.cache.notify_already_empty"),
        )

    async def _on_cover_preview(self, e=None) -> None:
        """Calcula qué portadas cambiarían antes de escribir nada."""
        from services.covers import refresh_downloaded_covers

        folder = self._download_dir
        if not folder or not os.path.isdir(folder):
            notify(self._page_ref, t("config.library.covers.notify_no_download_dir"), kind="error")
            return
        if self._cover_refresh_btn is not None:
            self._cover_refresh_btn.disabled = True
        if self._cover_refresh_text is not None:
            self._cover_refresh_text.visible = True
            self._cover_refresh_text.value = t("config.library.covers.searching")
        safe_update(self)
        try:
            report = await asyncio.to_thread(refresh_downloaded_covers, folder, apply=False)
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("config.library.covers.notify_preview_error", error=exc), kind="error")
            if self._cover_refresh_btn is not None:
                self._cover_refresh_btn.disabled = False
            safe_update(self)
            return

        pending = len(report.previews)
        if self._cover_refresh_text is not None:
            if not report.total:
                self._cover_refresh_text.value = t("config.library.covers.no_audio_files")
            elif not pending:
                self._cover_refresh_text.value = t(
                    "config.library.covers.summary_unchanged",
                    total=report.total,
                    unchanged=report.unchanged,
                    missing=report.missing,
                )
            else:
                self._cover_refresh_text.value = t(
                    "config.library.covers.summary_pending",
                    pending=pending,
                    total=report.total,
                )
        if pending:
            await self._confirm_cover_apply(folder, report.previews)
        if self._cover_refresh_btn is not None:
            self._cover_refresh_btn.disabled = False
        safe_update(self)

    async def _confirm_cover_apply(self, folder: str, previews: list) -> None:
        from engine.audio_metadata import write_cover

        sources: dict[str, int] = {}
        unknown_src = t("config.library.covers.unknown_source")
        for _, _, source in previews:
            key = source or unknown_src
            sources[key] = sources.get(key, 0) + 1
        detail = ", ".join(
            t("config.library.covers.source_count", count=n, source=s)
            for s, n in sorted(sources.items(), key=lambda kv: -kv[1])
        )

        confirmed = await self._ask_confirm(
            t("config.library.covers.overwrite_title"),
            t(
                "config.library.covers.overwrite_message",
                count=len(previews),
                folder=folder,
                detail=detail,
            ),
            confirm_label=t("config.library.covers.overwrite_confirm"),
        )
        if not confirmed:
            if self._cover_refresh_text is not None:
                self._cover_refresh_text.value = t("config.library.covers.cancelled")
            return

        def _write() -> tuple[int, int]:
            ok = failed = 0
            for path, data, _ in previews:
                if write_cover(path, data):
                    ok += 1
                else:
                    failed += 1
            return ok, failed

        ok, failed = await asyncio.to_thread(_write)
        if self._cover_refresh_text is not None:
            ok_txt = tn("config.library.covers.updated_count.one", "config.library.covers.updated_count.other", ok)
            self._cover_refresh_text.value = (
                f"{ok_txt} · {t('config.library.covers.failed_count', failed=failed)}"
                if failed
                else ok_txt
            )
        notify(
            self._page_ref,
            tn("config.library.covers.updated_count.one", "config.library.covers.updated_count.other", ok),
            kind="info" if not failed else "error",
        )

    # ── Datos handlers ─────────────────────────────────────────────────

    async def _on_clear_search_cache(self, e=None) -> None:
        confirmed = await self._ask_confirm(
            t("config.data.clear_search.title"),
            t("config.data.clear_search.message"),
            confirm_label=t("config.data.clear_search.confirm"),
        )
        if not confirmed:
            return

        def _unlink() -> bool:
            try:
                if SEARCH_CACHE_JSON.is_file():
                    SEARCH_CACHE_JSON.unlink()
                    return True
            except OSError:
                pass
            return False

        removed = await asyncio.to_thread(_unlink)
        self._schedule_probe()
        notify(
            self._page_ref,
            t("config.data.clear_search.notify_cleared")
            if removed
            else t("config.data.clear_search.notify_already_empty"),
        )

    async def _on_clear_releases_cache(self, e=None) -> None:
        confirmed = await self._ask_confirm(
            t("config.data.clear_releases.title"),
            t("config.data.clear_releases.message"),
            confirm_label=t("config.data.clear_releases.confirm"),
        )
        if not confirmed:
            return

        paths = self._releases_cache_paths()

        def _unlink() -> bool:
            removed_any = False
            for path in paths:
                try:
                    if path.is_file():
                        path.unlink()
                        removed_any = True
                except OSError:
                    pass
            return removed_any

        removed = await asyncio.to_thread(_unlink)
        self._schedule_probe()
        notify(
            self._page_ref,
            t("config.data.clear_releases.notify_cleared")
            if removed
            else t("config.data.clear_releases.notify_already_empty"),
        )

    async def _on_rebuild_local_index(self, e=None) -> None:
        from services import local_index as svc_idx

        confirmed = await self._ask_confirm(
            t("config.data.rebuild_index.title"),
            t("config.data.rebuild_index.message"),
            confirm_label=t("config.data.rebuild_index.confirm"),
        )
        if not confirmed:
            return
        if self._rebuild_index_btn is not None:
            self._rebuild_index_btn.disabled = True
        safe_update(self)

        def _reset_file() -> None:
            for path in (svc_idx.LOCAL_INDEX_JSON, svc_idx.LOCAL_THUMBNAILS_JSON):
                try:
                    path.unlink(missing_ok=True)
                except OSError:
                    pass
            svc_idx._index = None

        try:
            await asyncio.to_thread(_reset_file)
            total = 0
            for folder in settings_store.get_local_folders():
                tracks = await svc_idx.scan_folder_async(folder)
                total += len(tracks)
            await asyncio.to_thread(svc_idx.save_shared_index)
            self._schedule_probe()
            notify(
                self._page_ref,
                tn("config.data.rebuild_index.notify.one", "config.data.rebuild_index.notify.other", total),
            )
        finally:
            if self._rebuild_index_btn is not None:
                self._rebuild_index_btn.disabled = False
            safe_update(self)

    async def _on_reset_settings(self, e=None) -> None:
        confirmed = await self._ask_confirm(
            t("config.data.reset.confirm_title"),
            t("config.data.reset.confirm_message"),
            confirm_label=t("config.data.reset.confirm_btn"),
        )
        if not confirmed:
            return
        await asyncio.to_thread(settings_store.reset_settings)
        self._rebuild_active_section()
        safe_update(self)
        self._schedule_probe()
        notify(self._page_ref, t("config.data.reset.notify_done"))
        self._changed()

    # ── Acerca de, Bienvenida, Accesos directos y Actualizaciones ──────

    def _on_show_welcome(self, e=None) -> None:
        if self._on_welcome is not None:
            self._on_welcome()

    def _on_show_whats_new(self, e=None) -> None:
        from ui.dialogs.whats_new_dialog import open_whats_new_dialog

        open_whats_new_dialog(self._page_ref, version=APP_VERSION)

    def _on_show_legal_notice(self, e=None) -> None:
        sections = [
            (
                t("config.about.legal.section_use_title"),
                t("config.about.legal.section_use_body"),
            ),
            (
                t("config.about.legal.section_local_data_title"),
                t("config.about.legal.section_local_data_body"),
            ),
            (
                t("config.about.legal.section_external_title"),
                t("config.about.legal.section_external_body"),
            ),
            (
                t("config.about.legal.section_feedback_title"),
                t("config.about.legal.section_feedback_body"),
            ),
        ]
        try:
            license_text = (Path(__file__).resolve().parents[2] / "LICENSE").read_text(encoding="utf-8")
        except OSError:
            license_text = ""
        if license_text:
            sections.append((t("config.about.legal.section_license_title"), license_text.strip()))

        body = ft.Column(
            controls=[
                ft.Column(
                    controls=[
                        app_text(title, size=FS_BODY, font_family=FONT_HEADLINE),
                        app_text(description, size=FS_BODY, color=TEXT_MUTED, selectable=True),
                    ],
                    spacing=SPACE_1,
                )
                for title, description in sections
            ],
            spacing=SPACE_3,
            tight=True,
        )
        actions = [dialog_action(t("config.dialog.close"), lambda _: close_dialog(self._page_ref, dlg))]
        if not license_text:
            actions.insert(0, dialog_action(
                t("config.about.legal.btn_view_license"),
                lambda _: open_external(self._page_ref, f"{REPO_URL}/blob/main/LICENSE"),
                kind="muted",
            ))
        dlg = app_dialog(t("config.about.legal.dialog_title"), body, actions, width=520)
        dlg.scrollable = True
        show_dialog(self._page_ref, dlg)

    def _on_open_feedback(self, e=None) -> None:
        if self._on_feedback is not None:
            self._on_feedback()
            return
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        open_feedback_dialog(self._page_ref)

    @staticmethod
    def _build_diagnostics_text(
        *,
        log_lines: list[str] | None = None,
        audio_backend: str = "",
        android_diag: dict[str, Any] | None = None,
    ) -> str:
        """Recopila entorno, tracebacks de fallos recientes y log sin credenciales."""
        from services.crash_report import build_diagnostics_text

        return build_diagnostics_text(
            log_lines=log_lines,
            audio_backend=audio_backend,
            android_diag=android_diag,
        )

    async def _on_copy_diagnostics(self, e=None) -> None:
        from ui.dialogs.feedback_dialog import _ensure_clipboard

        try:
            pb = self._player_bar
            audio_obj = getattr(pb, "audio", None) if pb is not None else None
            audio_backend = type(audio_obj).__name__ if audio_obj is not None else ""
            app_state = getattr(pb, "app_state", None) if pb is not None else None
            log_lines = list(getattr(app_state, "log_lines", ()) or ())
            android_diag: dict[str, Any] | None = None
            diag_fn = getattr(pb, "get_android_diagnostics", None) if pb is not None else None
            if callable(diag_fn):
                try:
                    android_diag = await diag_fn()
                except Exception:
                    android_diag = None
            text = await asyncio.to_thread(
                self._build_diagnostics_text,
                log_lines=log_lines,
                audio_backend=audio_backend,
                android_diag=android_diag,
            )
            clip = _ensure_clipboard(self._page_ref)
            await clip.set(text)
            notify(self._page_ref, t("config.about.diagnostics.copied"))
        except Exception:
            notify(self._page_ref, t("config.about.diagnostics.copy_failed"), kind="error")

    def _on_open_data_dir(self, e=None) -> None:
        from engine.download_paths import open_in_file_manager
        from services.authentication import CONFIG_DIR, ensure_config_dir

        ensure_config_dir()
        open_in_file_manager(str(CONFIG_DIR))

    async def _on_autostart_change(self, e) -> None:
        enabled = bool(getattr(e.control, "value", False))
        ok, err = await asyncio.to_thread(desktop_integration.set_autostart_enabled, enabled)
        if not ok:
            e.control.value = not enabled
            safe_update(e.control)
            notify(
                self._page_ref,
                t("config.playback.system.autostart_error", error=err or "error"),
                kind="error",
            )
            return
        notify(
            self._page_ref,
            t("config.playback.system.autostart_on" if enabled else "config.playback.system.autostart_off"),
        )

    async def _on_background_sync_change(self, e) -> None:
        enabled = bool(getattr(e.control, "value", False))
        ok, err = await asyncio.to_thread(
            desktop_integration.set_autostart_enabled, enabled, background=True,
        )
        if not ok:
            e.control.value = not enabled
            safe_update(e.control)
            notify(
                self._page_ref,
                t("config.playback.system.autostart_error", error=err or "error"),
                kind="error",
            )
            return
        settings_store.set_background_sync(enabled)
        notify(
            self._page_ref,
            t("config.playback.system.background_sync_on" if enabled
              else "config.playback.system.background_sync_off"),
        )

    async def _on_install_shortcut(self, e=None) -> None:
        ok, msg = await asyncio.to_thread(desktop_integration.install_shortcut)
        notify(self._page_ref, msg, kind="info" if ok else "error")
        env, st = await asyncio.to_thread(
            lambda: (desktop_integration.get_runtime_environment(), desktop_integration.get_shortcut_status())
        )
        self._apply_shortcut_ui(env, st)
        safe_update(self)

    async def _on_remove_shortcut(self, e=None) -> None:
        ok, msg = await asyncio.to_thread(desktop_integration.remove_shortcut)
        notify(self._page_ref, msg, kind="info" if ok else "error")
        env, st = await asyncio.to_thread(
            lambda: (desktop_integration.get_runtime_environment(), desktop_integration.get_shortcut_status())
        )
        self._apply_shortcut_ui(env, st)
        safe_update(self)

    def _apply_deps_ui(self, deps: list[Any]) -> None:
        from ui.mobile import is_android

        if is_android(self._page_ref) or self._deps_status_text is None:
            return
        from services.ffmpeg_installer import can_auto_install_ffmpeg

        parts = [
            f"{d.name}: {t('config.about.deps_available') if d.available else t('config.about.deps_missing')}"
            for d in deps
        ]
        ffmpeg_missing = any(d.name == "FFmpeg" and not d.available for d in deps)
        missing_req = any(d.required and not d.available for d in deps)
        self._deps_status_text.value = " · ".join(parts)
        self._deps_status_text.color = WARNING if missing_req else TEXT_MUTED
        if self._deps_install_btn is not None:
            self._deps_install_btn.visible = ffmpeg_missing and can_auto_install_ffmpeg()

    def _on_install_ffmpeg(self, _e=None) -> None:
        if self._installing_ffmpeg:
            return
        self._installing_ffmpeg = True
        if self._deps_install_btn is not None:
            self._deps_install_btn.disabled = True
        if self._deps_status_text is not None:
            self._deps_status_text.value = t("config.about.deps_installing_ffmpeg")
            self._deps_status_text.color = TEXT_MUTED
        safe_update(self)

        async def _run() -> None:
            from engine.download_paths import check_external_dependencies
            from services.ffmpeg_installer import install_ffmpeg

            last_pct = [-1]

            def _prog(done: int, total: int) -> None:
                if total <= 0 or self._deps_status_text is None:
                    return
                pct = min(100, int(done * 100 / total))
                if pct - last_pct[0] >= 5 or pct == 100:
                    last_pct[0] = pct
                    self._deps_status_text.value = t("config.about.deps_install_ffmpeg_progress", pct=pct)
                    safe_update(self._deps_status_text)

            res = await install_ffmpeg(on_progress=_prog)
            self._installing_ffmpeg = False
            if self._deps_install_btn is not None:
                self._deps_install_btn.disabled = False
            deps = await asyncio.to_thread(check_external_dependencies)
            self._apply_deps_ui(deps)
            safe_update(self)
            if res.ok:
                notify(self._page_ref, t("config.about.deps_install_ffmpeg_done"), kind="success")
            else:
                notify(self._page_ref, res.error or t("config.about.deps_missing"), kind="error")

        self._page_ref.run_task(_run)

    def _apply_shortcut_ui(
        self,
        env: desktop_integration.RuntimeEnvironment,
        st: desktop_integration.ShortcutStatus,
    ) -> None:
        if self._shortcut_status_text is None:
            return
        self._shortcut_status_text.value = st.summary
        if st.installed and st.is_current:
            self._shortcut_status_text.color = SUCCESS
        elif st.is_broken or (st.installed and not st.is_current):
            self._shortcut_status_text.color = WARNING
        else:
            self._shortcut_status_text.color = TEXT_PRIMARY

        loc = st.location_path or ""
        if st.target_path:
            loc = f"{loc} → {st.target_path}"
        if self._shortcut_location_text is not None:
            self._shortcut_location_text.value = loc
            self._shortcut_location_text.visible = bool(loc)

        warn = st.warning or ""
        if self._shortcut_warning_text is not None:
            self._shortcut_warning_text.value = warn
            self._shortcut_warning_text.visible = bool(warn)

        actions: list[ft.Control] = []
        if env.is_windows_installer:
            actions.append(
                app_text(
                    t("config.about.shortcut.windows_installer"),
                    size=11, color=TEXT_MUTED, font_family=FONT_TEXT,
                )
            )
        elif st.installed and st.is_current:
            actions.extend([
                _ghost_btn(t("config.about.shortcut.btn_reinstall"), PIcons.ARROWS_CLOCKWISE, self._on_install_shortcut, width=130, height=34),
                _ghost_btn(t("config.about.shortcut.btn_remove"), PIcons.TRASH, self._on_remove_shortcut, width=110, height=34),
            ])
        elif st.installed and not st.is_current:
            actions.extend([
                _primary_btn(t("config.about.shortcut.btn_update"), PIcons.ARROWS_CLOCKWISE, self._on_install_shortcut, width=220, height=34),
                _ghost_btn(t("config.about.shortcut.btn_remove"), PIcons.TRASH, self._on_remove_shortcut, width=110, height=34),
            ])
        else:
            actions.append(
                _primary_btn(t("config.about.shortcut.btn_create"), PIcons.PLUS, self._on_install_shortcut, width=200, height=34)
            )
        if self._shortcut_actions_row is not None:
            self._shortcut_actions_row.controls = actions

    async def _on_check_updates(self, e=None) -> None:
        if self._update_check_btn is None:
            return
        from ui.components.widgets import set_button_text

        set_button_text(self._update_check_btn, t("config.about.updates.checking"))
        self._update_check_btn.disabled = True
        safe_update(self._update_check_btn)
        try:
            plan = await update_flow.check_update()
            self._render_update_result(plan)
        finally:
            set_button_text(self._update_check_btn, t("config.about.updates.btn_check"))
            self._update_check_btn.disabled = False
            safe_update(self._update_check_btn)

    def _render_update_result(self, plan: update_flow.UpdatePlan) -> None:
        if self._update_result_col is None:
            return
        from ui.dialogs.update_dialog import open_update_dialog

        ctrls: list[ft.Control] = []
        if not plan.checked:
            detail = " · ".join(part for part in (plan.instructions, plan.error_message) if part)
            ctrls.append(
                app_text(
                    t("config.about.updates.check_error", error=detail),
                    size=11, color=WARNING, font_family=FONT_TEXT,
                )
            )
        elif plan.has_update:
            size_txt = update_flow.format_bytes(plan.effective_download_size)
            mode_txt = ""
            if plan.can_auto_update:
                mode_kind = t("config.about.updates.mode_delta") if plan.uses_delta else t("config.about.updates.mode_full")
                mode_txt = f" · {mode_kind} ({size_txt})" if size_txt else f" · {mode_kind}"
            sig_txt = t("config.about.updates.sig_verified") if plan.signed else t("config.about.updates.sig_unsigned")

            if plan.can_auto_update:
                primary_action = _primary_btn(
                    t("config.about.updates.btn_update_now"),
                    PIcons.DOWNLOAD_SIMPLE,
                    lambda _, p=plan: open_update_dialog(self._page_ref, p),
                    width=190,
                    height=34,
                )
            else:
                primary_action = _primary_btn(
                    t("config.about.updates.btn_open_download"),
                    PIcons.DOWNLOAD_SIMPLE,
                    lambda _, p=plan: open_external(self._page_ref, p.asset_url or p.notes_url),
                    width=190,
                    height=34,
                )

            ctrls.extend([
                app_text(
                    t(
                        "config.about.updates.available",
                        version=plan.latest_version,
                        channel=plan.channel_label,
                        mode=mode_txt,
                    ),
                    size=12, color=SUCCESS, font_family=FONT_HEADLINE,
                ),
                app_text(
                    f"{sig_txt} · {plan.instructions}",
                    size=11, color=TEXT_PRIMARY, font_family=FONT_TEXT,
                ),
                ft.Row(
                    controls=[
                        primary_action,
                        _ghost_btn(
                            t("config.about.updates.btn_release_notes"), PIcons.ARROW_SQUARE_OUT,
                            lambda _, p=plan: open_external(self._page_ref, p.notes_url or p.asset_url),
                            width=180, height=34,
                        ),
                    ],
                    spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ])
        else:
            ctrls.extend([
                app_text(
                    t(
                        "config.about.updates.up_to_date",
                        version=plan.current_version,
                        channel=plan.channel_label,
                    ),
                    size=11, color=SUCCESS, font_family=FONT_TEXT,
                ),
                app_text(plan.instructions, size=11, color=TEXT_MUTED, font_family=FONT_TEXT),
            ])
        self._update_result_col.controls = ctrls
        safe_update(self._update_result_col)

    # ── Utilidades comunes ─────────────────────────────────────────────

    def _changed(self) -> None:
        if self._on_change is not None:
            try:
                self._on_change()
            except Exception:
                pass

    async def _ask_confirm(
        self,
        title: str,
        message: str,
        *,
        confirm_label: str | None = None,
    ) -> bool:
        """Diálogo modal de confirmación; devuelve ``False`` si se cancela o descarta."""
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()

        def _close(value: bool) -> None:
            if not future.done():
                future.set_result(value)
            close_dialog(self._page_ref, dlg)

        resolved_confirm = confirm_label or t("config.dialog.confirm")
        dlg = app_dialog(
            title,
            app_text(message, size=12, color=TEXT_MUTED, font_family=FONT_TEXT),
            actions=[
                _ghost_btn(t("config.dialog.cancel"), PIcons.X, lambda _: _close(False), width=110, height=34),
                _primary_btn(resolved_confirm, PIcons.CHECK, lambda _: _close(True), width=150, height=34),
            ],
            width=420,
        )
        dlg.on_dismiss = lambda _: _close(False)
        try:
            show_dialog(self._page_ref, dlg)
        except Exception:
            if hasattr(self._page_ref, "overlay") and isinstance(self._page_ref.overlay, list):
                self._page_ref.overlay.append(dlg)
                dlg.open = True
                safe_update(self._page_ref)
            else:
                return False
        return await future
