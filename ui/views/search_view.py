"""
ui/views/search_view.py — Vista dedicada «Buscar» (3.11)
════════════════════════════════════════════════════════
Explora canciones, álbumes y artistas en las plataformas configuradas con
acciones completas: streaming, Reproducir siguiente, Añadir a la cola,
descargar, guardar colección en Biblioteca Local, Añadir a playlist… y
Cargar en Gestión.
"""

from __future__ import annotations

import asyncio
from typing import Callable, Optional

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t, tn
from core.models import Track, TransferState
from engine.local_manifests import save_local_manifest
from services.ui_hibernation import remember_scroll
from ui.components.surfaces import reserve_overlay
from ui.views.playlist_sticky_bar import PlaylistStickyBar
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
)
from ui.components.song_row import ITEM_H
from ui.components.widgets import (
    _primary_btn,
    app_segmented_toggle,
    app_text,
    app_text_field,
    empty_state,
    kicker,
    notify,
    organize_dropdown,
    safe_update,
    scaled_height,
    spawn_task,
)
from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    MOTION_PANEL_MS,
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    FS_META,
    RADIUS_SHARP,
    RADIUS_SM,
    SKELETON_DARK,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.views import search_results, search_detail
from ui.views.search_results import (
    _PLATFORM_ICONS,
    _search_thumb,
)


class SearchView(ft.Container):
    """Vista dedicada de búsqueda en catálogo para el rail lateral."""

    def __init__(
        self,
        page: ft.Page,
        app_state,
        *,
        library_state=None,
        player_bar=None,
        on_load_in_gestion: Optional[Callable[[list[Track], str, str], None]] = None,
        on_open_downloads: Optional[Callable[[], None]] = None,
        on_close_overlay: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(
            expand=True,
            bgcolor=ft.Colors.TRANSPARENT,
        )
        self._page_ref = page
        self.app_state = app_state
        self.library_state = library_state
        self.player_bar = player_bar
        self._on_load_in_gestion = on_load_in_gestion
        self._on_open_downloads = on_open_downloads
        self._on_close_overlay = on_close_overlay

        self._platform: str = PLATFORM_ORDER[0] if PLATFORM_ORDER else "YouTube Music"
        self._kind: str = "songs"
        self._search_task: Optional[asyncio.Task] = None
        self._debounce_task: Optional[asyncio.Task] = None
        self._detail_tracks: list[Track] = []
        self._detail_albums: list[dict] = []
        self._detail_title_str: str = ""
        self._detail_platform: str = self._platform
        self._detail_cover: str = ""
        self._detail_id: str = ""
        self._detail_artist_external_url: str = ""
        self._detail_stack: list[dict] = []
        self._detail_current: dict | None = None
        self._detail_req_seq: int = 0
        self._artist_shuffle_loading = False
        self._platform_btn: ft.Container | None = None
        self._platform_icon: ft.Control | None = None
        self._platform_label: ft.Text | None = None

        self._platform_dd = organize_dropdown(
            [(p, p) for p in PLATFORM_ORDER],
            self._platform,
            "",
            width=170,
            on_select=self._on_platform_change,
        )
        self._search_field = app_text_field(
            hint_text=t("search.input.hint"),
            prefix_icon=PIcons.MAGNIFYING_GLASS,
            expand=True,
            height=42,
            clearable=True,
            on_change=self._on_query_change,
            on_submit=lambda _e: self._trigger_search(),
        )
        from ui.mobile import is_compact as _is_compact_tabs

        _compact_tabs = _is_compact_tabs(self._page_ref)
        self._tabs = app_segmented_toggle(
            [("songs", t("search.tab.songs")), ("albums", t("search.tab.albums")), ("artists", t("search.tab.artists"))],
            self._kind,
            on_change=self._on_tab_change,
            height=42,
            expand=_compact_tabs,
            text_size=10 if _compact_tabs else 11,
            item_padding_h=8 if _compact_tabs else SPACE_3,
        )
        self._status_txt = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
            visible=False,
        )

        self._results_lv = ft.ListView(expand=True, spacing=0, cache_extent=384, scroll=ft.ScrollMode.ALWAYS)
        reserve_overlay(self._results_lv, page)
        remember_scroll(self._results_lv)
        self._empty_box = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_4),
            content=empty_state(
                PIcons.MAGNIFYING_GLASS,
                t("search.empty.title"),
                t("search.empty.subtitle"),
            ),
        )

        # Detalle unificado de álbum / artista (B2 + B3: portada +30 %, icono plataforma, botones como Playlist)
        from ui.mobile import is_compact as _is_compact_search

        _compact_search = _is_compact_search(page)
        self._detail_cover_size = 140 if _compact_search else 180
        self._detail_cover_box = ft.Container(
            width=self._detail_cover_size,
            height=self._detail_cover_size,
            border_radius=RADIUS_SM,
            bgcolor=SKELETON_DARK,
            border=ft.Border.all(1, BORDER_MUTED),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=_search_thumb("", box=self._detail_cover_size, icon_size=38),
        )
        self._detail_kicker = kicker("")
        self._detail_platform_icon = app_icon(PIcons.MUSIC_NOTE, size=15, color=TEXT_MUTED)
        self._detail_platform_badge = ft.Container(
            tooltip="",
            content=self._detail_platform_icon,
        )
        self._detail_title = ft.Text(
            "",
            size=18 if _compact_search else 20,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._detail_artist_txt = app_text(
            "",
            size=12,
            color=ACCENT,
            font_family=FONT_HEADLINE,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._detail_artist_btn = ft.Container(
            visible=False,
            ink=True,
            on_click=self._on_detail_artist_click,
            content=self._detail_artist_txt,
        )
        self._detail_artist_external_url: str = ""
        self._detail_is_artist: bool = False
        self._detail_count = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
        )
        self._detail_lv = ft.ListView(cache_extent=ITEM_H * 8, expand=True, spacing=0, scroll=ft.ScrollMode.ALWAYS)
        reserve_overlay(self._detail_lv, page)
        self._detail_sticky = PlaylistStickyBar(
            "", lambda _e: self._play_detail_all(), lambda _e: self._scroll_detail_top(),
        )
        self._detail_lv.on_scroll = self._on_detail_scroll
        self._detail_lv.scroll_interval = 120
        remember_scroll(self._detail_lv)

        detail_btn_h = int(scaled_height(40) or 40)

        def _detail_icon_btn(glyph: str, tip: str, on_click) -> ft.Container:
            return app_icon_button(
                glyph,
                size=18,
                icon_color=TEXT_MUTED,
                hover_color_icon=TEXT_PRIMARY,
                tooltip=tip,
                on_click=on_click,
                width=detail_btn_h,
                height=detail_btn_h,
                bgcolor=BG_PANEL,
                hover_bgcolor=BG_INSET,
                border=ft.Border.all(1, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
            )

        self._detail_more_btn = ft.Container(
            width=detail_btn_h,
            height=detail_btn_h,
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            alignment=ft.Alignment.CENTER,
            content=build_context_menu_button(
                self._detail_more_actions,
                tooltip=t("playlist_detail.btn.more_options"),
                width=max(24, detail_btn_h - 2),
                height=max(24, detail_btn_h - 2),
                icon_size=18,
                compact_target=False,
            ),
        )
        detail_actions_row = ft.Row(
            controls=[
                _primary_btn(
                    t("playlist_detail.btn.play"),
                    PIcons.PLAY,
                    lambda _e: self._play_detail_all(),
                    height=40,
                ),
                _detail_icon_btn(
                    PIcons.SHUFFLE,
                    t("playlist_detail.btn.shuffle"),
                    lambda _e: self._play_detail_shuffle(),
                ),
                _detail_icon_btn(
                    PIcons.DOWNLOAD_SIMPLE,
                    t("search.detail.download"),
                    lambda _e: self._download_detail_tracks(),
                ),
                ft.Container(expand=True),
                self._detail_more_btn,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        detail_header_card = ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SM,
            padding=ft.Padding.all(14),
            content=ft.Stack(
                controls=[
                    ft.Row(
                        controls=[
                            self._detail_cover_box,
                            ft.Container(
                                height=self._detail_cover_size,
                                expand=True,
                                content=ft.Column(
                                    controls=[
                                        ft.Column(
                                            controls=[
                                                ft.Container(
                                                    padding=ft.Padding.only(right=24),
                                                    content=self._detail_title,
                                                ),
                                                self._detail_artist_btn,
                                                self._detail_count,
                                            ],
                                            spacing=SPACE_1,
                                            tight=True,
                                        ),
                                        detail_actions_row,
                                    ],
                                    spacing=SPACE_1,
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                            ),
                        ],
                        spacing=SPACE_3,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    ),
                    ft.Container(
                        right=0,
                        top=0,
                        content=self._detail_platform_badge,
                    ),
                ],
            ),
        )
        self._detail_header_block = ft.Container(
            margin=ft.Margin.only(bottom=SPACE_2),
            content=detail_header_card,
        )
        self._detail_box = ft.Container(
            expand=True,
            visible=False,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            app_icon_button(
                                PIcons.ARROW_LEFT,
                                size=18,
                                icon_color=TEXT_PRIMARY,
                                tooltip=t("search.detail.back_tooltip"),
                                on_click=lambda _e: self._on_detail_back(),
                                width=40 if _compact_search else 32,
                                height=40 if _compact_search else 32,
                            ),
                            app_text(
                                t("search.detail.back_tooltip"),
                                size=12,
                                color=TEXT_MUTED,
                                visible=not _compact_search,
                            ),
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Stack([self._detail_lv, self._detail_sticky], expand=True, fit=ft.StackFit.EXPAND),
                ],
                spacing=SPACE_2,
                expand=True,
            ),
        )

        self._results_stack = ft.Stack(
            controls=[self._results_lv, self._empty_box],
            expand=True,
            fit=ft.StackFit.EXPAND,
        )

        self._compact_filter_row: ft.Row | None = None
        self._compact_filter_wrap: ft.Container | None = None
        self._search_top_row: ft.Row | None = None
        self._compact_mode: bool = False
        self._is_landscape_bar: bool = False

        from ui.mobile import is_compact

        compact = is_compact(self._page_ref)
        self._compact_mode = compact
        if compact:
            # Móvil: selector de plataforma como botón-icono (menú anclado al
            # toque, como el «⋮» de las filas), mismo alto escalado que las
            # tabs; el desplegable de texto no cabe.
            _platform_menu_btn = build_context_menu_button(
                lambda: [
                    ContextMenuAction(
                        p,
                        icon=_PLATFORM_ICONS.get(p),
                        on_click=lambda pp=p: self._set_search_platform(pp),
                    )
                    for p in PLATFORM_ORDER
                ],
                icon=_PLATFORM_ICONS.get(self._platform, PIcons.MUSIC_NOTE),
                icon_size=20,
                icon_color=TEXT_PRIMARY,
                width=48,
                height=42,
                compact_target=False,
                tooltip=self._platform,
                title=t("search.platform.label"),
                get_page=lambda: self._page_ref,
            )
            self._platform_icon = _platform_menu_btn.content.content
            self._platform_btn = ft.Container(
                content=_platform_menu_btn,
                width=48,
                height=scaled_height(42),
                alignment=ft.Alignment.CENTER,
                bgcolor=BG_INSET,
                border=ft.Border.all(0.8, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
                tooltip=self._platform,
            )
            self._status_txt.max_lines = 1
            self._status_txt.overflow = ft.TextOverflow.ELLIPSIS
            self._compact_filter_row = ft.Row(
                controls=[self._platform_btn, self._tabs],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.START,
            )
            self._compact_filter_wrap = ft.Container(
                content=ft.Column(
                    controls=[self._compact_filter_row, self._status_txt],
                    spacing=SPACE_1,
                    tight=True,
                ),
                margin=ft.Margin.only(bottom=SPACE_2),
            )
            self._reset_compact_header = lambda: None
            self._results_lv.item_extent = None
            self._results_lv.controls = [self._compact_filter_wrap, self._empty_box]
            self._results_stack.controls = [self._results_lv]
            self._search_top_row = ft.Row(
                controls=[self._search_field],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            controls_header: list[ft.Control] = [self._search_top_row]
        else:
            from ui.components.context_menu import show_context_menu

            self._platform_icon = app_icon(
                _PLATFORM_ICONS.get(self._platform, PIcons.MUSIC_NOTE),
                size=15,
                color=TEXT_PRIMARY,
            )
            self._platform_label = app_text(
                self._platform,
                size=12,
                color=TEXT_PRIMARY,
                font_family=FONT_TEXT,
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
                expand=True,
            )
            _plat_caret = app_icon(PIcons.CARET_DOWN, size=14, color=TEXT_MUTED)
            _plat_btn_box = ft.Container(
                width=176,
                height=42,
                bgcolor=BG_INSET,
                border=ft.Border.all(0.8, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=12, vertical=0),
                alignment=ft.Alignment.CENTER_LEFT,
                ink=True,
                content=ft.Row(
                    controls=[self._platform_icon, self._platform_label, _plat_caret],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )

            _last_pos: list[tuple[float | None, float | None]] = [(None, None)]

            def _capture_desktop_plat_pos(e) -> None:
                pos = getattr(e, "global_position", None)
                gx = getattr(pos, "x", None) if pos is not None else getattr(e, "global_x", None)
                gy = getattr(pos, "y", None) if pos is not None else getattr(e, "global_y", None)
                if gx is not None and gy is not None:
                    _last_pos[0] = (float(gx), float(gy))

            def _open_desktop_plat_menu(e) -> None:
                _capture_desktop_plat_pos(e)
                gx, gy = _last_pos[0]
                show_context_menu(
                    self._page_ref,
                    [
                        ContextMenuAction(
                            p,
                            icon=_PLATFORM_ICONS.get(p),
                            on_click=lambda pp=p: self._set_search_platform(pp),
                        )
                        for p in PLATFORM_ORDER
                    ],
                    x=gx,
                    y=gy,
                    title=t("search.platform.label"),
                )

            _plat_btn_box.on_tap_down = _capture_desktop_plat_pos
            _plat_btn_box.on_click = _open_desktop_plat_menu
            self._platform_btn = _plat_btn_box
            self._compact_filter_row = None
            self._compact_filter_wrap = None
            self._reset_compact_header = lambda: None
            controls_header = [
                ft.Column(
                    controls=[
                        kicker(t("search.header.kicker")),
                        ft.Text(
                            t("search.header.title"),
                            size=22,
                            color=TEXT_PRIMARY,
                            font_family=FONT_HEADLINE_BOLD,
                        ),
                    ],
                    spacing=SPACE_0,
                    tight=True,
                ),
                ft.Row(
                    controls=[self._search_field, self._tabs, self._platform_btn],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self._status_txt,
            ]

        from ui.components.widgets import apply_paper_relief, fade_hairline, seigaiha_decoration
        from ui.theme.tokens import ACCENT_HALO, BORDER_CONTROL

        header_panel = ft.Container(
            bgcolor=BG_PANEL,
            image=seigaiha_decoration(opacity=0.06),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            content=ft.Column(controls=controls_header, spacing=SPACE_2, tight=True),
        )
        apply_paper_relief(header_panel, border_color=BORDER_MUTED)
        self._search_header_panel = header_panel
        self._search_header_div = fade_hairline(center_color=BORDER_CONTROL, halo_color=ACCENT_HALO)
        if self._on_close_overlay is not None:
            self._search_header_panel.visible = False
            self._search_header_div.visible = False
            self._results_stack.visible = False
            self._detail_box.visible = True

        self.content = ft.Container(
            expand=True,
            padding=ft.Padding.symmetric(
                horizontal=SPACE_3 if compact else SPACE_4,
                vertical=SPACE_3 if compact else SPACE_4,
            ),
            content=ft.Column(
                controls=[
                    self._search_header_panel,
                    self._search_header_div,
                    ft.Stack(
                        controls=[self._results_stack, self._detail_box],
                        expand=True,
                        fit=ft.StackFit.EXPAND,
                    ),
                ],
                spacing=SPACE_2 if compact else SPACE_3,
                expand=True,
            ),
        )
        self.on_page_resize(update=False)

    def on_page_resize(self, *, update: bool = True) -> None:
        """En modo compacto, reacomoda la barra de búsqueda en 1 fila en horizontal."""
        if not self._compact_mode or self._compact_filter_row is None or self._search_top_row is None:
            return
        raw_w = float(
            getattr(self._page_ref, "width", 0)
            or getattr(getattr(self._page_ref, "window", None), "width", 0)
            or 0
        )
        want_landscape = raw_w >= 640
        if update and want_landscape == self._is_landscape_bar:
            return
        self._is_landscape_bar = want_landscape
        if want_landscape:
            self._tabs.set_expand(False)
            self._compact_filter_row.controls = []
            self._compact_filter_row.visible = False
            self._search_top_row.controls = [
                self._search_field,
                self._platform_btn,
                self._tabs,
            ]
        else:
            self._tabs.set_expand(True)
            self._search_top_row.controls = [self._search_field]
            self._compact_filter_row.controls = [self._platform_btn, self._tabs]
            self._compact_filter_row.visible = True
        if update:
            safe_update(self)

    def focus_query(self) -> None:
        if hasattr(self._search_field, "focus"):
            try:
                self._search_field.focus()
            except Exception:
                pass

    def _on_platform_change(self, e) -> None:
        val = str(getattr(e.control, "value", "") or "")
        if val in PLATFORM_ORDER:
            self._platform = val
        if str(self._search_field.value or "").strip():
            self._trigger_search()

    def _set_search_platform(self, platform: str) -> None:
        """Fija la plataforma desde el menú-icono móvil y rebusca si hay consulta."""
        if platform not in PLATFORM_ORDER:
            return
        self._platform = platform
        self._platform_dd.value = platform
        if getattr(self, "_platform_icon", None) is not None:
            self._platform_icon.value = _PLATFORM_ICONS.get(platform, PIcons.MUSIC_NOTE)
            safe_update(self._platform_icon)
        if getattr(self, "_platform_label", None) is not None:
            self._platform_label.value = platform
            safe_update(self._platform_label)
        if getattr(self, "_platform_btn", None) is not None:
            self._platform_btn.tooltip = platform
        if str(self._search_field.value or "").strip():
            self._trigger_search()

    def _on_tab_change(self, e) -> None:
        val = str(getattr(e.control, "value", "") or "songs")
        if val in ("songs", "albums", "artists"):
            self._kind = val
        if str(self._search_field.value or "").strip():
            self._trigger_search()

    def _set_status(self, value: str) -> None:
        """Estado de búsqueda: visible solo cuando hay algo que decir."""
        self._status_txt.value = value
        self._status_txt.visible = bool(value)

    def _on_query_change(self, _e=None) -> None:
        """Debounce de búsqueda: 0,5 s tras dejar de escribir (mín. 2 caracteres).

        En móvil no hay Enter fiable (teclado suave), así que la búsqueda se
        dispara sola al pausar; la búsqueda anterior se cancela en
        ``_trigger_search`` y los límites de plataforma (p. ej. Apple) no se
        golpean por tecla.
        """
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()
        query = str(self._search_field.value or "").strip()
        if len(query) < 2:
            if not query:
                if self._search_task and not self._search_task.done():
                    self._search_task.cancel()
                if self._compact_filter_wrap is not None:
                    self._results_lv.controls = [self._compact_filter_wrap, self._empty_box]
                else:
                    self._results_lv.controls.clear()
                self._close_detail()
                self._empty_box.visible = True
                self._set_status("")
                safe_update(self)
            return

        async def _debounced() -> None:
            try:
                await asyncio.sleep(0.5)
            except asyncio.CancelledError:
                return
            if str(self._search_field.value or "").strip() == query:
                self._trigger_search()

        self._debounce_task = spawn_task(_debounced())

    def _trigger_search(self) -> None:
        if self._search_task and not self._search_task.done():
            self._search_task.cancel()
        self._search_task = spawn_task(self._run_search())

    def _on_detail_back(self) -> None:
        """Regresa a la vista anterior dentro de la pila de detalle o cierra al buscador."""
        self._detail_req_seq += 1
        if getattr(self, "_detail_loading", False):
            self._restore_failed_detail()
            return
        if self._detail_stack:
            prev = self._detail_stack.pop()
            self._restore_detail_snapshot(prev)
            return
        self._close_detail()

    def _close_detail(self) -> None:
        self._detail_req_seq += 1
        self._detail_loading = False
        self._detail_stack.clear()
        self._detail_current = None
        self._detail_box.visible = False
        if callable(self._on_close_overlay):
            self._on_close_overlay()
            return
        self._results_stack.visible = True
        if getattr(self, "_search_header_panel", None) is not None:
            self._search_header_panel.visible = True
        if getattr(self, "_search_header_div", None) is not None:
            self._search_header_div.visible = True
        safe_update(self)

    def _publish_detail(self) -> None:
        self._detail_box.visible = True
        safe_update(self)

    _restore_failed_detail = search_detail._restore_failed_detail
    _show_detail_loading = search_detail._show_detail_loading

    @staticmethod
    def _pick_best_catalog_match(
        items: list[dict],
        target_name: str,
        artist_name: str = "",
    ) -> dict:
        """Elige la mejor coincidencia por nombre (y artista si aplica) antes de caer a items[0]."""
        tgt = (target_name or "").strip().lower()
        art = (artist_name or "").strip().lower()
        primary_art = art.split(",")[0].split("&")[0].strip() if art else ""

        def _score(it: dict) -> tuple[int, int]:
            nm = str(it.get("name") or "").strip().lower()
            sub = str(it.get("artist") or it.get("subtitle") or "").strip().lower()
            name_rank = 0
            if tgt and nm == tgt:
                name_rank = 3
            elif tgt and (nm.startswith(tgt) or tgt.startswith(nm)):
                name_rank = 2
            elif tgt and (tgt in nm or nm in tgt):
                name_rank = 1
            art_rank = 0
            if primary_art and sub:
                if primary_art == sub:
                    art_rank = 2
                elif primary_art in sub or sub in primary_art:
                    art_rank = 1
            return (name_rank, art_rank)

        return max(items, key=_score)

    @staticmethod
    def _extract_release_year(alb: dict) -> str:
        import re as _re

        for key in ("release_date", "year", "subtitle"):
            raw = str(alb.get(key) or "").strip()
            if not raw:
                continue
            m = _re.search(r"\b(19\d{2}|20\d{2})\b", raw)
            if m:
                return m.group(1)
        return ""

    @classmethod
    def _sort_releases_newest_first(cls, albums: list[dict]) -> list[dict]:
        """Ordena álbumes y singles del lanzamiento más reciente al más antiguo."""
        import re as _re

        def _key(item: tuple[int, dict]) -> tuple[int, str, int]:
            idx, alb = item
            rdate = str(alb.get("release_date") or "").strip()
            if rdate and _re.match(r"^\d{4}-\d{2}-\d{2}", rdate):
                return (1, rdate[:10], -idx)
            yr = cls._extract_release_year(alb)
            if yr:
                return (1, f"{yr}-00-00", -idx)
            return (0, "", -idx)

        return [alb for _, alb in sorted(enumerate(albums), key=_key, reverse=True)]

    async def _import_album_to_library(self, platform: str, album_id: str, album_name: str, cover: str) -> None:
        service = getattr(self.app_state, "service", None)
        fn = getattr(service, "fetch_album_tracks", None) if service is not None else None
        if not callable(fn) or not album_id:
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="error")
            return
        try:
            meta, tracks = await fn(platform, album_id)
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
            return
        if not tracks:
            notify(self._page_ref, t("playlist_detail.notify.no_tracks_for_playlist"), kind="warn")
            return
        title = getattr(meta, "name", "") or album_name
        img = getattr(meta, "img_url", "") or cover
        await asyncio.to_thread(
            save_local_manifest,
            platform=LOCAL_LIBRARY_LABEL,
            playlist_id=album_id,
            name=title,
            img_url=img,
            tracks=list(tracks),
        )
        if self.library_state is not None and hasattr(self.library_state, "notify"):
            try:
                self.library_state.notify()
            except Exception:
                pass
        notify(self._page_ref, t("search.notify.saved_to_library", name=title))

    async def _send_album_to_gestion(self, platform: str, album_id: str, album_name: str) -> None:
        service = getattr(self.app_state, "service", None)
        fn = getattr(service, "fetch_album_tracks", None) if service is not None else None
        if not callable(fn) or not album_id:
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="error")
            return
        try:
            meta, tracks = await fn(platform, album_id)
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
            return
        title = getattr(meta, "name", "") or album_name
        self._send_to_gestion(list(tracks or ()), title, platform)

    _build_album_card = search_results._build_album_card

    def _resolve_catalog_platform(self, platform: str = "") -> str:
        plat = str(platform or "").strip()
        if plat in PLATFORM_ORDER:
            return plat
        if self._platform in PLATFORM_ORDER:
            return self._platform
        return PLATFORM_ORDER[0] if PLATFORM_ORDER else "YouTube Music"

    def open_artist_by_name(self, artist_name: str, platform: str = "") -> None:
        """Entrada pública para navegar desde cualquier vista al perfil de un artista."""
        name = str(artist_name or "").strip()
        if not name:
            return
        self._detail_stack.clear()
        self._detail_current = None
        plat = self._resolve_catalog_platform(platform)
        spawn_task(self._open_artist_by_name(plat, name, push_history=False))

    def open_album_by_name(
        self, album_name: str, artist_name: str = "", platform: str = "", *, missing_only: bool = False,
    ) -> None:
        """Entrada pública para navegar desde cualquier vista al detalle de un álbum."""
        alb = str(album_name or "").strip()
        if not alb:
            return
        self._detail_stack.clear()
        self._detail_current = None
        plat = self._resolve_catalog_platform(platform)
        spawn_task(self._open_album_by_name(plat, alb, artist_name, push_history=False, missing_only=missing_only))

    _run_search = search_results._run_search
    _render_results = search_results._render_results
    _build_song_result_row = search_results._build_song_result_row
    _open_album = search_detail._open_album
    _open_artist = search_detail._open_artist
    _detail_more_actions = search_detail._detail_more_actions

    def _on_detail_scroll(self, e) -> None:
        self._detail_sticky.set_title(str(self._detail_title.value or ""))
        self._detail_sticky.set_playable(bool(self._detail_tracks))
        self._detail_sticky.follow(e)

    def _scroll_detail_top(self) -> None:
        async def _go() -> None:
            try:
                await self._detail_lv.scroll_to(offset=0, duration=MOTION_PANEL_MS)
            except Exception:
                pass

        coro = _go()
        if spawn_task(coro) is None:
            coro.close()

    def _play_detail_shuffle(self) -> None:
        pb = self.player_bar
        if pb is None or not self._detail_tracks or not hasattr(pb, "play_tracks"):
            return
        if self._detail_is_artist:
            if not self._artist_shuffle_loading:
                self._artist_shuffle_loading = True
                spawn_task(self._play_artist_shuffle())
            return
        n = pb.play_tracks(list(self._detail_tracks), include_remote=True, shuffle=True)
        if n:
            notify(self._page_ref, tn("search.notify.playing_one", "search.notify.playing_other", n))

    def _on_detail_artist_click(self, _e=None) -> None:
        """Al tocar el nombre del artista en un álbum, abre su perfil (B2)."""
        name = (self._detail_artist_name or "").strip()
        plat = self._resolve_catalog_platform(self._detail_platform or self._platform)
        if name:
            spawn_task(self._open_artist_by_name(plat, name, push_history=True))

    _open_artist_by_name = search_detail._open_artist_by_name
    _artist_more_actions = search_detail._artist_more_actions
    _collect_artist_songs = search_detail._collect_artist_songs
    _play_artist_shuffle = search_detail._play_artist_shuffle
    _open_artist_section = search_detail._open_artist_section
    _show_artist_section_view = search_detail._show_artist_section_view
    _restore_detail_snapshot = search_detail._restore_detail_snapshot
    _open_album_by_name = search_detail._open_album_by_name
    _build_related_artist_card = search_detail._build_related_artist_card
    _build_artist_hero = search_detail._build_artist_hero
    _show_detail = search_detail._show_detail

    # ── Acciones sobre pistas / colecciones ────────────────────────────

    def _play_single_track(self, tr: Track) -> None:
        pb = self.player_bar
        if pb is None:
            return
        pb.play_single_track(tr)

    def _play_detail_all(self, *, start_index: int = 0) -> None:
        pb = self.player_bar
        if pb is None or not self._detail_tracks:
            return
        if hasattr(pb, "play_tracks"):
            n = pb.play_tracks(list(self._detail_tracks), start_index=start_index, include_remote=True)
            if n:
                notify(self._page_ref, tn("search.notify.playing_one", "search.notify.playing_other", n))

    def _play_next_track(self, tr: Track) -> None:
        pb = self.player_bar
        if pb is not None and hasattr(pb, "play_next"):
            if pb.play_next(tr):
                notify(self._page_ref, t("search.notify.play_next", name=tr.name))

    def _enqueue_track(self, tr: Track) -> None:
        pb = self.player_bar
        if pb is not None and hasattr(pb, "enqueue_track"):
            if pb.enqueue_track(tr):
                notify(self._page_ref, t("search.notify.enqueued", name=tr.name))

    def _open_add_dialog(self, tracks: list[Track]) -> None:
        if not tracks:
            return
        show_add_to_playlist_dialog(
            self._page_ref,
            tracks,
            app_state=self.app_state,
            library_state=self.library_state,
        )

    def _save_detail_to_library(self) -> None:
        if not self._detail_tracks:
            return
        title = self._detail_title_str or t("search.detail.collection_fallback")
        tracks = list(self._detail_tracks)
        cover = self._detail_cover
        pid = self._detail_id

        async def _save() -> None:
            await asyncio.to_thread(
                save_local_manifest,
                platform=LOCAL_LIBRARY_LABEL,
                playlist_id=pid,
                name=title,
                img_url=cover,
                tracks=tracks,
            )
            if self.library_state is not None and hasattr(self.library_state, "notify"):
                try:
                    self.library_state.notify()
                except Exception:
                    pass
            notify(self._page_ref, t("search.notify.saved_to_library", name=title))

        try:
            self._page_ref.run_task(_save)
        except Exception:
            spawn_task(_save())

    def _detail_owned(self, track: Track) -> bool:
        keys = getattr(self, "_detail_owned_keys", frozenset())
        if not keys:
            return False
        from core.flow import _library_recording_keys

        return bool(set(_library_recording_keys(track)) & keys)

    def _download_detail_tracks(self) -> None:
        missing = [tr for tr in self._detail_tracks if not self._detail_owned(tr)]
        if not missing:
            notify(self._page_ref, t("search.notify.all_in_library"))
            return
        self._download_tracks(missing, self._detail_title_str, self._detail_platform)

    def _download_tracks(self, tracks: list[Track], title: str, platform: str) -> None:
        st = self.app_state
        if st is None or not tracks:
            return
        was_running = getattr(st, "download_state", None) == TransferState.RUNNING
        try:
            st.download_tracks(tracks, playlist_name=title, platform=platform)
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("search.notify.download_start_error", error=exc), kind="error")
            return
        cb = self._on_open_downloads
        msg = (
            tn("search.notify.queued_tracks_one", "search.notify.queued_tracks_other", len(tracks))
            if was_running
            else tn("search.notify.downloading_tracks_one", "search.notify.downloading_tracks_other", len(tracks))
        )
        notify(
            self._page_ref,
            msg,
            action=t("search.notify.action_view") if cb else None,
            on_action=(lambda _e: cb()) if cb else None,
        )

    def _send_to_gestion(self, tracks: list[Track], title: str, platform: str) -> None:
        if callable(self._on_load_in_gestion) and tracks:
            self._on_load_in_gestion(tracks, title, platform)
