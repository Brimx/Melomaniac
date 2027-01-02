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
from pathlib import Path
from typing import Any

import flet as ft

from core.config import PLATFORM_ORDER
from core.i18n import t, tn
from services import settings_store
from services.ui_hibernation import remember_scroll
from services.authentication import (
    CONFIG_DIR,
    RELEASES_CACHE_JSON,
    SEARCH_CACHE_JSON,
    TRANSFER_HISTORY_JSONL,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    AppSwitch,
    app_dialog,
    app_text,
    close_dialog,
    kicker,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_LIST,
    BG_PANEL,
    BORDER_CONTROL,
    BORDER_MUTED,
    FS_META,
    MOTION_HOVER_MS,
    RADIUS_SHARP,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_5,
    TEXT_MUTED,
    TEXT_PRIMARY,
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
    build_general_section,
    build_reproduccion_section,
)
from ui.views import config_connections, config_integrations, config_preferences, config_storage, config_system
from ui.components.surfaces import reserve_overlay

_COMPACT_PAGE_BP = 1100.0
_COMPACT_VIEW_BP = 1010.0
_LANDSCAPE_COMPACT_BP = 680.0
_WIDE_PAGE_BP = 1440.0
_WIDE_VIEW_BP = 1320.0
_NAV_WIDTH_DESKTOP = 210
_NAV_WIDTH_LANDSCAPE = 176
_BODY_MAX_W = 780
_BODY_WIDE_ACERCA_W = 980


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
        app_state=None,
    ) -> None:
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT, on_size_change=self._on_size_change)
        self._page_ref = page
        self.app_state = app_state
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

        self._active_section: str = "general"
        self._refresh_gen: int = 0
        self._view_width: float = 0.0
        self._is_landscape_compact: bool = self._is_compact_landscape()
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
        self._installed_extensions: list[Any] = []
        self._extension_probes: dict[str, list[dict[str, Any]]] = {}
        self._extensions_list_col: ft.Column | None = None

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
        self._radius_preset_seg: Any = None
        self._surface_style_seg: Any = None
        self._glass_effect_sw: Any = None
        self._glass_grain_seg: Any = None
        self._queue_overlay_sw: Any = None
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

    def _page_dimensions(self) -> tuple[float, float]:
        page_w = float(getattr(self._page_ref, "width", 0) or 0)
        page_h = float(getattr(self._page_ref, "height", 0) or 0)
        win = getattr(self._page_ref, "window", None)
        if page_w <= 0 and win is not None:
            page_w = float(getattr(win, "width", 0) or 0)
        if page_h <= 0 and win is not None:
            page_h = float(getattr(win, "height", 0) or 0)
        return page_w, page_h

    def _is_compact_landscape(self, view_width: float = 0.0) -> bool:
        from ui.mobile import is_compact

        if not is_compact(self._page_ref):
            return False
        page_w, page_h = self._page_dimensions()
        avail_w = view_width if view_width > 0 else page_w
        return avail_w >= _LANDSCAPE_COMPACT_BP and page_w > page_h > 0

    def _compute_breakpoints(self, view_width: float = 0.0) -> tuple[bool, bool]:
        from ui.mobile import is_compact

        page_w, page_h = self._page_dimensions()
        if is_compact(self._page_ref):
            avail_w = view_width if view_width > 0 else page_w
            if avail_w >= _LANDSCAPE_COMPACT_BP and page_w > page_h > 0:
                return False, False
            return True, False
        if view_width > 0:
            compact = view_width < _COMPACT_VIEW_BP or (0 < page_w < _COMPACT_PAGE_BP)
            wide = (view_width > _WIDE_VIEW_BP or page_w > _WIDE_PAGE_BP) and not compact
            return compact, wide
        if page_w > 0:
            return page_w < _COMPACT_PAGE_BP, page_w > _WIDE_PAGE_BP
        return False, False

    def _apply_responsive_layout(self, view_width: float = 0.0) -> None:
        compact, wide = self._compute_breakpoints(view_width)
        landscape = self._is_compact_landscape(view_width)
        if (
            compact == self._is_compact
            and wide == self._is_wide
            and landscape == self._is_landscape_compact
        ):
            return
        self._is_compact = compact
        self._is_wide = wide
        self._is_landscape_compact = landscape
        self._rebuild_shell_layout()
        if self._active_section in ("acerca", "apariencia", "descargas"):
            self._rebuild_active_section()
        safe_update(self)

    def on_page_resize(self) -> None:
        """Reevalúa breakpoints al rotar o redimensionar la ventana."""
        self._view_width = 0.0
        self._apply_responsive_layout(0.0)

    def _on_size_change(self, e: ft.LayoutSizeChangeEvent) -> None:
        try:
            w = float(getattr(e, "width", 0) or 0)
        except (TypeError, ValueError):
            return
        if w <= 0:
            return
        self._view_width = w
        self._apply_responsive_layout(w)

    def _build_nav_controls(self, *, horizontal: bool) -> ft.Control:
        self._nav_items = {}
        items: list[ft.Control] = []
        for sec_id, _num, label_key, icon_glyph in CONFIG_SECTIONS:
            active = sec_id == self._active_section
            ico_ctrl = app_icon(
                icon_glyph, size=15, color=ACCENT if active else TEXT_MUTED, fill=active,
            )
            lbl_txt = app_text(
                t(label_key), size=12, color=TEXT_PRIMARY if active else TEXT_MUTED,
                font_family=FONT_HEADLINE if active else FONT_TEXT,
                no_wrap=True,
            )
            row = ft.Row(
                controls=[ico_ctrl, lbl_txt],
                spacing=SPACE_2 if not horizontal else SPACE_1,
                tight=horizontal,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            from ui.components.surfaces import active_nav_decoration

            if horizontal:
                btn_bg = ACCENT_HALO if active else ft.Colors.TRANSPARENT
                btn_bdr = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
                btn_rad = RADIUS_SHARP
            else:
                btn_bdr, btn_rad, btn_bg = active_nav_decoration(
                    active,
                    bar_width=2.0,
                    active_bg=BG_LIST,
                    inactive_bg=ft.Colors.TRANSPARENT,
                )
            btn = ft.Container(
                content=row,
                bgcolor=btn_bg,
                border=btn_bdr,
                border_radius=btn_rad,
                padding=ft.Padding.symmetric(horizontal=10 if horizontal else 12, vertical=7 if horizontal else 9),
                data=sec_id,
                on_click=lambda _e, sid=sec_id: self.select_section(sid),
                animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            )
            if not horizontal:
                btn._skip_radius_remap = True  # type: ignore[attr-defined]
                btn.sync_radius_preset = self._sync_nav_selection  # type: ignore[attr-defined]
            self._nav_items[sec_id] = {
                "btn": btn,
                "icon": ico_ctrl,
                "label": lbl_txt,
            }
            items.append(btn)

        if horizontal:
            cur_meta = next((s for s in CONFIG_SECTIONS if s[0] == self._active_section), CONFIG_SECTIONS[0])
            _, _cur_num, cur_lbl_key, cur_glyph = cur_meta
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
                        self._compact_nav_ico,
                        self._compact_nav_lbl,
                        app_icon(PIcons.CARET_DOWN, size=16, color=TEXT_MUTED),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        nav_w = _NAV_WIDTH_LANDSCAPE if self._is_landscape_compact else _NAV_WIDTH_DESKTOP
        nav_col = ft.Column(
            controls=[
                ft.Container(
                    padding=ft.Padding.only(left=12, bottom=4),
                    content=kicker(t("config.nav.sections_kicker")),
                ),
                *items,
            ],
            spacing=SPACE_1,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )
        reserve_overlay(nav_col, self._page_ref)
        remember_scroll(nav_col)
        return ft.Container(
            width=nav_w,
            content=nav_col,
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
        from ui.components.surfaces import active_nav_decoration

        for sec_id, _num, label_key, glyph in CONFIG_SECTIONS:
            active = sec_id == self._active_section
            sh_bdr, sh_rad, sh_bg = active_nav_decoration(
                active,
                bar_width=2.5,
                active_bg=ACCENT_HALO,
                inactive_bg=ft.Colors.TRANSPARENT,
            )
            rows.append(
                ft.Container(
                    bgcolor=sh_bg,
                    border=sh_bdr,
                    border_radius=sh_rad,
                    padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2 + 2),
                    ink=True,
                    on_click=lambda _ev, sid=sec_id: _pick(sid),
                    content=ft.Row(
                        controls=[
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
            _, _cur_num, cur_lbl_key, cur_glyph = cur_meta
            self._compact_nav_ico.value = cur_glyph
            self._compact_nav_lbl.value = t(cur_lbl_key)
        from ui.components.surfaces import active_nav_decoration

        for sec_id, refs in self._nav_items.items():
            active = sec_id == self._active_section
            btn: ft.Container = refs["btn"]
            if horizontal:
                btn.bgcolor = ACCENT_HALO if active else ft.Colors.TRANSPARENT
                btn.border = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
            else:
                bdr, rad, bg = active_nav_decoration(
                    active,
                    bar_width=2.0,
                    active_bg=BG_LIST,
                    inactive_bg=ft.Colors.TRANSPARENT,
                )
                btn.bgcolor = bg
                btn.border = bdr
                btn.border_radius = rad
            refs["icon"].color = ACCENT if active else TEXT_MUTED
            refs["label"].color = TEXT_PRIMARY if active else TEXT_MUTED
            refs["label"].font_family = FONT_HEADLINE if active else FONT_TEXT

    def _body_max_width(self) -> int:
        if self._is_wide and self._active_section == "acerca":
            return _BODY_WIDE_ACERCA_W
        return _BODY_MAX_W

    def _build_section_controls(self, section_id: str) -> list[ft.Control]:
        if section_id == "general":
            return build_general_section(self)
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
        self._body_frame.width = None if (self._is_compact or self._is_landscape_compact) else self._body_max_width()
        self._body_align.alignment = ft.Alignment.TOP_CENTER if self._is_wide else ft.Alignment.TOP_LEFT

    def _rebuild_shell_layout(self) -> None:
        self._nav_ctrl = self._build_nav_controls(horizontal=self._is_compact)
        self._body_frame.width = None if (self._is_compact or self._is_landscape_compact) else self._body_max_width()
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
                spacing=SPACE_4 if self._is_landscape_compact else SPACE_5,
                expand=True,
                vertical_alignment=ft.CrossAxisAlignment.STRETCH,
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
            width=None if (self._is_compact or self._is_landscape_compact) else self._body_max_width(),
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
        reserve_overlay(self._body_scroll, self._page_ref)
        remember_scroll(self._body_scroll)
        self._rebuild_shell_layout()

        body_controls: list[ft.Control] = []
        is_mobile_hdr = self._is_compact or self._is_landscape_compact
        if not is_mobile_hdr:
            body_controls.extend([
                header,
                ft.Divider(height=1, color=BORDER_MUTED),
            ])
        body_controls.append(self._layout_host)

        return ft.Container(
            expand=True,
            padding=ft.Padding.all(12 if is_mobile_hdr else 16),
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
            config_integrations.schedule_load(self)
            if self._browser_dd is not None:
                self._browser_dd.value = settings_store.get_preferred_browser() or "__auto__"
            for plat in PLATFORM_ORDER:
                self._apply_provider_status_ui(plat)

    _schedule_probe = config_connections._schedule_probe
    _refresh_async = config_connections._refresh_async

    # ── Probes síncronos ejecutados en asyncio.to_thread ───────────────

    _probe_connections = config_connections._probe_connections
    _ingest_connection_probe = config_connections._ingest_connection_probe
    _probe_library = config_connections._probe_library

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

    _browser_dropdown_options = config_connections._browser_dropdown_options
    _browser_note_value = config_connections._browser_note_value
    _apply_provider_status_ui = config_connections._apply_provider_status_ui
    _refresh_connections_ui = config_connections._refresh_connections_ui
    _resolve_service = config_connections._resolve_service
    _on_verify_platform = config_connections._on_verify_platform
    _verify_platform_async = config_connections._verify_platform_async
    _on_sign_out_platform = config_connections._on_sign_out_platform
    _sign_out_platform_async = config_connections._sign_out_platform_async
    _on_open_platform_wizard = config_connections._on_open_platform_wizard
    _on_preferred_browser_change = config_connections._on_preferred_browser_change

    # ── Reproducción, Descargas, Accesibilidad y Apariencia handlers ───

    _persist_bool = config_preferences._persist_bool
    _on_lyrics_provider_change = config_preferences._on_lyrics_provider_change
    _on_volume_sliding = config_preferences._on_volume_sliding
    _on_volume_commit = config_preferences._on_volume_commit
    _on_format_change = config_preferences._on_format_change
    _on_embed_lyrics_change = config_preferences._on_embed_lyrics_change
    _on_lyrics_mp4_mode_change = config_preferences._on_lyrics_mp4_mode_change
    _on_fade_change = config_preferences._on_fade_change
    _open_audio_effects = config_preferences._open_audio_effects
    _on_pick_dir = config_preferences._on_pick_dir
    _on_reset_dir = config_preferences._on_reset_dir
    _on_library_sort_change = config_preferences._on_library_sort_change
    _on_texture_change = config_preferences._on_texture_change
    _on_texture_intensity_change = config_preferences._on_texture_intensity_change
    _on_scene_blur_change = config_preferences._on_scene_blur_change
    _on_flow_mix_change = config_preferences._on_flow_mix_change
    _on_home_releases_change = config_preferences._on_home_releases_change
    _on_discord_presence_change = config_preferences._on_discord_presence_change
    _on_explicit_badge_change = config_preferences._on_explicit_badge_change
    _on_language_change = config_preferences._on_language_change
    _on_theme_change = config_preferences._on_theme_change
    _on_apply_theme = config_preferences._on_apply_theme
    _on_radius_preset_change = config_preferences._on_radius_preset_change
    _on_surface_style_change = config_preferences._on_surface_style_change
    _on_glass_effect_change = config_preferences._on_glass_effect_change
    _on_glass_grain_change = config_preferences._on_glass_grain_change
    _on_queue_overlay_change = config_preferences._on_queue_overlay_change
    _on_mobile_dock_change = config_preferences._on_mobile_dock_change
    _on_mobile_compact_scroll_change = config_preferences._on_mobile_compact_scroll_change
    _on_enhanced_focus_change = config_preferences._on_enhanced_focus_change
    _on_high_contrast_change = config_preferences._on_high_contrast_change
    _on_ui_scale_change = config_preferences._on_ui_scale_change
    _on_font_scale_change = config_preferences._on_font_scale_change

    # ── Biblioteca handlers (carpetas con confirmación, caché, portadas)

    _render_local_folders_list = config_storage._render_local_folders_list
    _on_add_local_folder = config_storage._on_add_local_folder
    _on_remove_local_folder = config_storage._on_remove_local_folder
    _remove_local_folder_async = config_storage._remove_local_folder_async
    _on_reindex_folders = config_storage._on_reindex_folders
    _on_covers_change = config_storage._on_covers_change
    _on_clear_cache = config_storage._on_clear_cache
    _on_cover_preview = config_storage._on_cover_preview
    _confirm_cover_apply = config_storage._confirm_cover_apply

    # ── Datos handlers ─────────────────────────────────────────────────

    _on_clear_search_cache = config_storage._on_clear_search_cache
    _on_clear_releases_cache = config_storage._on_clear_releases_cache
    _on_rebuild_local_index = config_storage._on_rebuild_local_index
    _on_reset_settings = config_system._on_reset_settings

    # ── Acerca de, Bienvenida, Accesos directos y Actualizaciones ──────

    _on_show_welcome = config_system._on_show_welcome
    _on_show_whats_new = config_system._on_show_whats_new
    _on_show_legal_notice = config_system._on_show_legal_notice
    _on_open_feedback = config_system._on_open_feedback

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

    _on_copy_diagnostics = config_system._on_copy_diagnostics
    _on_open_data_dir = config_system._on_open_data_dir
    _on_autostart_change = config_system._on_autostart_change
    _on_background_sync_change = config_system._on_background_sync_change
    _on_install_shortcut = config_system._on_install_shortcut
    _on_remove_shortcut = config_system._on_remove_shortcut
    _apply_deps_ui = config_system._apply_deps_ui
    _on_install_ffmpeg = config_system._on_install_ffmpeg
    _apply_shortcut_ui = config_system._apply_shortcut_ui
    _on_check_updates = config_system._on_check_updates
    _render_update_result = config_system._render_update_result

    # ── Utilidades comunes ─────────────────────────────────────────────

    def _changed(self, *, visual_only: bool = False) -> None:
        if self._on_change is not None:
            try:
                if visual_only:
                    try:
                        self._on_change(visual_only=True)
                    except TypeError:
                        self._on_change()
                else:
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
