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
from services import settings_store
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    wrap_with_context_menu,
)
from ui.components.song_row import ITEM_H, _thumb_content_for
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
    title_line_with_explicit,
)
from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    BORDER_ROW,
    ROW_DIVIDER_W,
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


_PLATFORM_ICONS = {
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
}


def _search_thumb(img_url: str, *, box: int = 44, icon_size: int = 18) -> ft.Container:
    return ft.Container(
        width=box,
        height=box,
        border_radius=RADIUS_SM,
        bgcolor=SKELETON_DARK,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(img_url, box=box, icon_size=icon_size),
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
        from ui.components.widgets import seigaiha_decoration
        from ui.theme.tokens import ACCENT_HALO, BG_DEEP, is_light_theme

        overlay_bg = ft.Colors.with_opacity(0.94, BG_DEEP) if on_close_overlay is not None else ft.Colors.TRANSPARENT
        overlay_img = seigaiha_decoration(opacity=0.22) if on_close_overlay is not None else None
        overlay_grad = (
            ft.RadialGradient(
                center=ft.Alignment(0.75, -0.7),
                radius=1.2,
                colors=[
                    ft.Colors.with_opacity(0.05 if is_light_theme() else 0.12, ACCENT),
                    ft.Colors.with_opacity(0.02 if is_light_theme() else 0.04, ACCENT_HALO),
                    ft.Colors.TRANSPARENT,
                ],
                stops=[0.0, 0.45, 1.0],
            )
            if on_close_overlay is not None
            else None
        )
        super().__init__(
            expand=True,
            bgcolor=overlay_bg,
            image=overlay_img,
            gradient=overlay_grad,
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
            font_family=mono_family("light"),
            visible=False,
        )

        self._results_lv = ft.ListView(expand=True, spacing=0, cache_extent=384)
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
            font_family=mono_family("light"),
        )
        self._detail_lv = ft.ListView(cache_extent=ITEM_H * 8, expand=True, spacing=0)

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
                    lambda _e: self._download_tracks(
                        list(self._detail_tracks),
                        self._detail_title_str,
                        self._detail_platform,
                    ),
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
                    self._detail_lv,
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

        from ui.mobile import is_compact

        compact = is_compact(self._page_ref)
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
            controls_header: list[ft.Control] = [
                ft.Row(
                    controls=[self._search_field],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ]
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

    def _restore_failed_detail(self) -> None:
        """Restaura la pantalla anterior si falla la solicitud de detalle vigente."""
        self._detail_loading = False
        if self._detail_current is not None:
            self._restore_detail_snapshot(dict(self._detail_current))
        else:
            self._close_detail()

    def _show_detail_loading(self, status_msg: str) -> None:
        """Limpia contenido previo del detalle y muestra carga inmediata mientras se consulta."""
        self._detail_loading = True
        self._detail_lv.controls = [
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_4),
                content=ft.Row(
                    controls=[
                        ft.ProgressRing(width=18, height=18, stroke_width=2, color=ACCENT),
                        app_text(status_msg, size=13, color=TEXT_MUTED, font_family=FONT_TEXT),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        ]
        self._results_stack.visible = False
        if getattr(self, "_search_header_panel", None) is not None:
            self._search_header_panel.visible = False
        if getattr(self, "_search_header_div", None) is not None:
            self._search_header_div.visible = False
        self._publish_detail()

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

    def _build_album_card(
        self,
        alb: dict,
        *,
        platform: str,
        card_width: int,
        compact_footer: bool,
    ) -> ft.Control:
        from core.library_models import PlaylistSummary
        from ui.components.playlist_card import PlaylistCard

        aid = str(alb.get("id") or "")
        aname = str(alb.get("name") or "")
        yr = self._extract_release_year(alb)
        sub_raw = str(alb.get("year") or alb.get("subtitle") or "").strip()
        year_label = yr or sub_raw
        acov = str(alb.get("img_url") or "")
        alb_summary = PlaylistSummary(
            platform=platform,
            id=aid,
            name=aname,
            cover_urls=[acov] if acov else [],
            track_count=None,
            external_url=str(alb.get("external_url") or ""),
        )
        extra: list[ContextMenuAction] = []
        if aid:
            extra.append(
                ContextMenuAction(
                    t("search.detail.save_to_library"),
                    icon=PIcons.BOOKS,
                    on_click=lambda xid=aid, xname=aname, xcov=acov, xp=platform: spawn_task(
                        self._import_album_to_library(xp, xid, xname, xcov)
                    ),
                )
            )
        if aid and callable(self._on_load_in_gestion):
            extra.append(
                ContextMenuAction(
                    t("search.detail.load_in_gestion"),
                    icon=PIcons.ARROWS_LEFT_RIGHT,
                    on_click=lambda xid=aid, xname=aname, xp=platform: spawn_task(
                        self._send_album_to_gestion(xp, xid, xname)
                    ),
                )
            )
        return PlaylistCard(
            alb_summary,
            on_tap=lambda _s, xid=aid, xname=aname, xcov=acov, xp=platform: spawn_task(
                self._open_album(xp, xid, xname, xcov, push_history=True)
            ),
            subtitle_line2=year_label,
            compact_subtitle=year_label,
            show_count=False,
            extra_actions=extra,
            card_width=card_width,
            compact_footer=compact_footer,
        )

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

    def open_album_by_name(self, album_name: str, artist_name: str = "", platform: str = "") -> None:
        """Entrada pública para navegar desde cualquier vista al detalle de un álbum."""
        alb = str(album_name or "").strip()
        if not alb:
            return
        self._detail_stack.clear()
        self._detail_current = None
        plat = self._resolve_catalog_platform(platform)
        spawn_task(self._open_album_by_name(plat, alb, artist_name, push_history=False))

    async def _run_search(self) -> None:
        self._reset_compact_header()
        query = str(self._search_field.value or "").strip()
        if not query:
            notify(self._page_ref, t("search.notify.empty_query"), kind="warn")
            return
        service = getattr(self.app_state, "service", None)
        if service is None:
            notify(self._page_ref, t("search.notify.service_unavailable"), kind="error")
            return

        plat = self._platform
        kind = self._kind
        self._close_detail()
        self._set_status(t("search.status.searching", query=query, platform=plat))
        self._empty_box.visible = False
        safe_update(self)

        try:
            search_catalog = getattr(service, "search_catalog", None)
            if callable(search_catalog):
                results = await search_catalog(plat, query, kind=kind, limit=25)
            elif kind == "songs" and callable(getattr(service, "search_candidates", None)):
                cands = await service.search_candidates(plat, query, limit=15)
                results = [
                    {
                        "id": tr.id,
                        "name": tr.name,
                        "subtitle": tr.artist,
                        "artist": tr.artist,
                        "img_url": tr.img_url,
                        "kind": "songs",
                        "external_url": tr.source_url,
                        "track": tr,
                    }
                    for tr in (cands or [])
                ]
            else:
                results = []
        except asyncio.CancelledError:
            return
        except Exception as exc:  # noqa: BLE001
            self._set_status(t("search.status.error", platform=plat, error=exc))
            safe_update(self._status_txt)
            return

        self._render_results(results or [], kind=kind, platform=plat)

    def _render_results(self, results: list[dict], *, kind: str, platform: str) -> None:
        lv = self._results_lv
        lv.controls.clear()
        if self._compact_filter_wrap is not None:
            lv.controls.append(self._compact_filter_wrap)
        if not results:
            self._set_status(t("search.status.no_results", platform=platform))
            self._empty_box.visible = True
            if self._compact_filter_wrap is not None:
                lv.controls.append(self._empty_box)
            safe_update(self)
            return

        self._empty_box.visible = False
        self._set_status(tn(
            "search.status.results_one",
            "search.status.results_other",
            len(results),
            platform=platform,
        ))
        for item in results:
            item_id = str(item.get("id") or "")
            name = str(item.get("name") or t("search.item.untitled"))
            subtitle = str(item.get("subtitle") or item.get("artist") or "")
            img_url = str(item.get("img_url") or "")
            thumb = _search_thumb(img_url, box=44, icon_size=18)
            info = ft.Column(
                controls=[
                    ft.Text(
                        name,
                        size=13,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        subtitle,
                        size=11,
                        color=TEXT_MUTED,
                        font_family=FONT_TEXT,
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_0,
                expand=True,
                tight=True,
            )

            if kind == "songs":
                tr = item.get("track")
                if not isinstance(tr, Track):
                    tr = Track(
                        id=item_id,
                        name=name,
                        artist=str(item.get("artist") or subtitle),
                        album=str(item.get("album") or ""),
                        duration=str(item.get("duration") or ""),
                        platform=platform,
                        img_url=img_url,
                        source_url=str(item.get("external_url") or ""),
                    )
                lv.controls.append(self._build_song_result_row(tr, platform=platform))
                continue

            if kind == "albums":
                on_open_row = lambda _e, aid=item_id, aname=name, p=platform, cov=img_url: spawn_task(
                    self._open_album(p, aid, aname, cov)
                )
                row_tip = t("search.btn.view_album")
            else:
                on_open_row = lambda _e, arid=item_id, arname=name, p=platform, cov=img_url: spawn_task(
                    self._open_artist(p, arid, arname, cov)
                )
                row_tip = t("search.btn.view_artist")

            chevron = ft.Container(
                width=32,
                height=32,
                alignment=ft.Alignment.CENTER,
                tooltip=row_tip,
                content=app_icon(PIcons.CARET_RIGHT, size=16, color=TEXT_MUTED),
            )

            lv.controls.append(
                ft.Container(
                    height=ITEM_H,
                    bgcolor=ft.Colors.TRANSPARENT,
                    border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
                    padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                    ink=True,
                    on_click=on_open_row,
                    content=ft.Row(
                        controls=[thumb, info, chevron],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        safe_update(self)

    def _build_song_result_row(
        self,
        tr: Track,
        *,
        platform: str,
        collection_index: int | None = None,
        rank_number: int | None = None,
    ) -> ft.Container:
        def _play(_e=None) -> None:
            if collection_index is None:
                self._play_single_track(tr)
            else:
                self._play_detail_all(start_index=collection_index)

        thumb = _search_thumb(tr.img_url, box=44, icon_size=18)
        title_text = ft.Text(
            tr.name,
            size=13,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        artist_text = ft.Text(
            tr.artist or platform,
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        info = ft.Column(
            controls=[
                title_line_with_explicit(title_text, bool(tr.is_explicit)),
                artist_text,
            ],
            spacing=SPACE_0,
            expand=True,
            tight=True,
        )

        def _ctx_actions() -> list[ContextMenuAction]:
            items: list[ContextMenuAction] = []
            if self.player_bar is not None:
                items.extend([
                    ContextMenuAction(
                        t("search.menu.play"),
                        icon=PIcons.PLAY,
                        on_click=_play,
                    ),
                    ContextMenuAction(
                        t("player.radio.start"),
                        icon=PIcons.BROADCAST,
                        on_click=lambda: self.player_bar.start_radio(tr),
                    ),
                    ContextMenuAction(
                        t("search.menu.play_next"),
                        icon=PIcons.SKIP_FORWARD,
                        on_click=lambda: self._play_next_track(tr),
                    ),
                    ContextMenuAction(
                        t("search.menu.enqueue"),
                        icon=PIcons.QUEUE,
                        on_click=lambda: self._enqueue_track(tr),
                    ),
                ])
            items.extend([
                ContextMenuAction(
                    t("search.menu.add_to_playlist"),
                    icon=PIcons.PLAYLIST,
                    on_click=lambda: self._open_add_dialog([tr]),
                ),
                ContextMenuAction(
                    t("search.menu.download_track"),
                    icon=PIcons.DOWNLOAD_SIMPLE,
                    on_click=lambda: self._download_tracks([tr], tr.name, platform),
                ),
                ContextMenuAction(
                    t("search.menu.load_in_gestion"),
                    icon=PIcons.ARROWS_LEFT_RIGHT,
                    on_click=lambda: self._send_to_gestion([tr], tr.name, platform),
                ),
            ])
            if tr.artist:
                items.append(
                    ContextMenuAction(
                        t("search.btn.view_artist"),
                        icon=PIcons.MUSIC_NOTES,
                        on_click=lambda a=tr.artist, p=platform: spawn_task(self._open_artist_by_name(p, a)),
                        divider_before=True,
                    )
                )
            if tr.album:
                items.append(
                    ContextMenuAction(
                        t("search.btn.view_album"),
                        icon=PIcons.DISC,
                        on_click=lambda alb=tr.album, a=tr.artist, p=platform: spawn_task(
                            self._open_album_by_name(p, alb, a)
                        ),
                    )
                )
            return items

        add_btn = app_icon_button(
            PIcons.PLUS,
            size=16,
            icon_color=TEXT_MUTED,
            hover_color_icon=TEXT_PRIMARY,
            tooltip=t("search.btn.add"),
            on_click=lambda _e: self._open_add_dialog([tr]),
            width=30,
            height=30,
        )
        menu_btn = build_context_menu_button(
            _ctx_actions,
            width=30,
            height=30,
            compact_target=False,
            icon_size=16,
            title=tr.name,
            get_page=lambda: self._page_ref,
        )
        row_controls: list[ft.Control] = []
        if rank_number is not None:
            row_controls.append(
                ft.Container(
                    width=22,
                    alignment=ft.Alignment.CENTER,
                    content=app_text(
                        str(rank_number),
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("medium"),
                    ),
                )
            )
        row_controls.extend([thumb, info, add_btn, menu_btn])
        row_inner = ft.Row(
            controls=row_controls,
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        from ui.mobile import is_compact as _is_compact_row

        return ft.Container(
            height=ITEM_H,
            bgcolor=ft.Colors.TRANSPARENT,
            border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
            padding=ft.Padding.symmetric(horizontal=8 if _is_compact_row(self._page_ref) else 12, vertical=8),
            ink=True,
            on_click=_play,
            content=wrap_with_context_menu(
                row_inner,
                _ctx_actions,
                title=tr.name,
                get_page=lambda: self._page_ref,
            ),
        )

    async def _open_album(
        self,
        platform: str,
        album_id: str,
        fallback_name: str,
        cover: str,
        *,
        push_history: bool = False,
        _req_seq: int | None = None,
    ) -> None:
        service = getattr(self.app_state, "service", None)
        fn = getattr(service, "fetch_album_tracks", None) if service is not None else None
        if not callable(fn):
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="error")
            return
        if _req_seq is None:
            self._detail_req_seq += 1
            req_seq = self._detail_req_seq
        else:
            req_seq = _req_seq
        prev_snap = dict(self._detail_current) if (push_history and self._detail_current is not None) else None
        status_msg = t("search.status.loading_album", name=fallback_name)
        self._set_status(status_msg)
        self._show_detail_loading(status_msg)
        try:
            meta, tracks = await fn(platform, album_id)
        except Exception as exc:  # noqa: BLE001
            if req_seq == self._detail_req_seq:
                self._restore_failed_detail()
                notify(self._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
            return
        if req_seq != self._detail_req_seq:
            return
        if push_history and prev_snap is not None:
            self._detail_stack.append(prev_snap)
        elif not push_history:
            self._detail_stack.clear()
        title = getattr(meta, "name", "") or fallback_name or t("search.detail.album_fallback")
        track_list = list(tracks or ())
        album_artist = ""
        if track_list:
            album_artist = str(
                getattr(track_list[0], "album_artist", "") or getattr(track_list[0], "artist", "") or ""
            )
        if not album_artist:
            album_artist = str(getattr(meta, "owner", "") or getattr(meta, "artist", "") or "")
        album_cover = str(cover or (getattr(track_list[0], "img_url", "") if track_list else "") or "")
        try:
            settings_store.record_recent_album(
                platform,
                album_id,
                title,
                artist=album_artist,
                img_url=album_cover,
            )
        except Exception:
            pass
        self._show_detail(title, track_list, platform=platform, cover=album_cover, item_id=album_id)

    async def _open_artist(
        self,
        platform: str,
        artist_id: str,
        fallback_name: str,
        cover: str,
        *,
        push_history: bool = False,
        _req_seq: int | None = None,
    ) -> None:
        service = getattr(self.app_state, "service", None)
        overview_fn = getattr(service, "fetch_artist_overview", None) if service is not None else None
        legacy_fn = getattr(service, "fetch_artist_top_tracks", None) if service is not None else None
        if not callable(overview_fn) and not callable(legacy_fn):
            notify(self._page_ref, t("search.notify.artist_unavailable"), kind="error")
            return
        if _req_seq is None:
            self._detail_req_seq += 1
            req_seq = self._detail_req_seq
        else:
            req_seq = _req_seq
        prev_snap = dict(self._detail_current) if (push_history and self._detail_current is not None) else None
        status_msg = t("search.status.loading_artist", name=fallback_name)
        self._set_status(status_msg)
        self._show_detail_loading(status_msg)
        try:
            if callable(overview_fn):
                data = await overview_fn(platform, artist_id)
                if req_seq != self._detail_req_seq:
                    return
                if push_history and prev_snap is not None:
                    self._detail_stack.append(prev_snap)
                elif not push_history:
                    self._detail_stack.clear()
                art_meta = (data or {}).get("artist") or {}
                title = str(art_meta.get("name") or fallback_name or t("search.detail.artist_fallback"))
                art_cover = str(art_meta.get("img_url") or cover or "")
                tracks = list((data or {}).get("top_tracks") or ())
                albums = list((data or {}).get("albums") or ())
                self._detail_artist_external_url = str(art_meta.get("external_url") or "").strip()
                self._show_detail(
                    title,
                    tracks,
                    platform=platform,
                    cover=art_cover,
                    item_id=artist_id,
                    albums=albums,
                    related=list((data or {}).get("related_artists") or ()),
                    is_artist=True,
                    artist_subtitle=str(art_meta.get("subtitle") or art_meta.get("description") or "").strip(),
                )
            else:
                meta, tracks = await legacy_fn(platform, artist_id)
                if req_seq != self._detail_req_seq:
                    return
                if push_history and prev_snap is not None:
                    self._detail_stack.append(prev_snap)
                elif not push_history:
                    self._detail_stack.clear()
                title = getattr(meta, "name", "") or fallback_name or t("search.detail.artist_fallback")
                self._show_detail(
                    title, list(tracks or ()), platform=platform, cover=cover, item_id=artist_id, is_artist=True
                )
        except Exception as exc:  # noqa: BLE001
            if req_seq == self._detail_req_seq:
                self._restore_failed_detail()
                notify(self._page_ref, t("search.notify.artist_load_error", error=exc), kind="error")
            return

    def _detail_more_actions(self) -> list[ContextMenuAction]:
        return [
            ContextMenuAction(
                t("search.detail.save_to_library"),
                icon=PIcons.BOOKS,
                on_click=self._save_detail_to_library,
            ),
            ContextMenuAction(
                t("search.detail.add_to_playlist"),
                icon=PIcons.PLAYLIST,
                on_click=lambda: self._open_add_dialog(list(self._detail_tracks)),
            ),
            ContextMenuAction(
                t("search.detail.load_in_gestion"),
                icon=PIcons.ARROWS_LEFT_RIGHT,
                on_click=lambda: self._send_to_gestion(
                    list(self._detail_tracks),
                    self._detail_title_str,
                    self._detail_platform,
                ),
            ),
        ]

    def _play_detail_shuffle(self) -> None:
        pb = self.player_bar
        if pb is None or not self._detail_tracks or not hasattr(pb, "play_tracks"):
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

    async def _open_artist_by_name(
        self,
        platform: str,
        artist_name: str,
        *,
        push_history: bool = True,
    ) -> None:
        service = getattr(self.app_state, "service", None)
        search_fn = getattr(service, "search_catalog", None) if service is not None else None
        if not callable(search_fn):
            notify(self._page_ref, t("search.notify.artist_unavailable"), kind="error")
            return
        self._detail_req_seq += 1
        req_seq = self._detail_req_seq
        was_detail_open = bool(self._detail_box.visible and self._detail_current is not None)
        plat = self._resolve_catalog_platform(platform)
        primary_artist = artist_name.split(",")[0].split("&")[0].strip() or artist_name.strip()
        status_msg = t("search.status.loading_artist", name=primary_artist)
        self._set_status(status_msg)
        self._show_detail_loading(status_msg)
        try:
            items = await search_fn(plat, primary_artist, kind="artists", limit=5)
        except Exception as exc:  # noqa: BLE001
            if req_seq == self._detail_req_seq:
                self._restore_failed_detail()
                notify(self._page_ref, t("search.notify.artist_load_error", error=exc), kind="error")
            return
        if req_seq != self._detail_req_seq:
            return
        if not items:
            self._restore_failed_detail()
            notify(self._page_ref, t("search.notify.artist_unavailable"), kind="warn")
            return
        best = self._pick_best_catalog_match(items, primary_artist)
        aid = str(best.get("id") or "")
        aname = str(best.get("name") or primary_artist)
        acov = str(best.get("img_url") or "")
        if aid:
            await self._open_artist(
                plat,
                aid,
                aname,
                acov,
                push_history=bool(push_history and was_detail_open),
                _req_seq=req_seq,
            )
        else:
            self._restore_failed_detail()
            notify(self._page_ref, t("search.notify.artist_unavailable"), kind="warn")

    def _artist_more_actions(self) -> list[ContextMenuAction]:
        """Acciones propias del perfil de artista (radio, abrir en plataforma, ver todas)."""
        from ui.components.widgets import open_external

        actions: list[ContextMenuAction] = []
        if self.player_bar is not None and self._detail_tracks and hasattr(self.player_bar, "start_radio"):
            actions.append(
                ContextMenuAction(
                    t("player.radio.start"),
                    icon=PIcons.BROADCAST,
                    on_click=lambda: self.player_bar.start_radio(self._detail_tracks[0]),
                )
            )
        if self._detail_title_str:
            actions.append(
                ContextMenuAction(
                    t("search.tab.songs"),
                    icon=PIcons.MUSIC_NOTES,
                    on_click=lambda: spawn_task(self._open_artist_section("songs")),
                )
            )
            actions.append(
                ContextMenuAction(
                    t("search.tab.albums"),
                    icon=PIcons.DISC,
                    on_click=lambda: spawn_task(self._open_artist_section("albums")),
                )
            )
        if self._detail_artist_external_url:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.menu.open_origin"),
                    icon=PIcons.ARROW_SQUARE_OUT,
                    on_click=lambda url=self._detail_artist_external_url: open_external(self._page_ref, url),
                    divider_before=bool(actions),
                )
            )
        return actions

    async def _collect_artist_songs(self) -> list[Track]:
        """Top del perfil más la búsqueda ampliada del catálogo, sin duplicados.

        Es la base de Canciones y de Esenciales: el botón de Esenciales no puede
        quedarse en el top de cinco que trae la ficha.
        """
        artist_name = (self._detail_title_str or "").strip()
        platform = self._resolve_catalog_platform(self._detail_platform or self._platform)
        merged: list[Track] = list(self._detail_tracks)
        seen_keys = {
            (str(getattr(tr, "id", "") or ""), str(getattr(tr, "name", "") or "").lower())
            for tr in merged
        }
        service = getattr(self.app_state, "service", None)
        search_fn = getattr(service, "search_catalog", None) if service is not None else None
        norm_artist = artist_name.lower()
        if not callable(search_fn) or not artist_name:
            return merged
        try:
            raw = await search_fn(platform, artist_name, kind="songs", limit=40)
        except Exception:
            return merged
        for item in raw or ():
            tr = item.get("track") if isinstance(item, dict) else None
            if tr is None and isinstance(item, dict):
                tr = Track(
                    id=str(item.get("id") or ""),
                    name=str(item.get("name") or ""),
                    artist=str(item.get("artist") or item.get("subtitle") or artist_name),
                    album=str(item.get("album") or ""),
                    duration=str(item.get("duration") or ""),
                    img_url=str(item.get("img_url") or ""),
                    platform=platform,
                    source_url=str(item.get("external_url") or ""),
                )
            if tr is None:
                continue
            tr_art = str(getattr(tr, "artist", "") or "").lower()
            if norm_artist and tr_art and norm_artist not in tr_art:
                continue
            key = (str(getattr(tr, "id", "") or ""), str(getattr(tr, "name", "") or "").lower())
            if key in seen_keys:
                continue
            seen_keys.add(key)
            merged.append(tr)
        return merged

    async def _open_artist_section(self, kind: str) -> None:
        """Abre una subvista dedicada de Canciones o Álbumes dentro del perfil del artista."""
        artist_name = (self._detail_title_str or "").strip()
        platform = self._resolve_catalog_platform(self._detail_platform or self._platform)
        if not artist_name:
            return
        base_albums = list(self._detail_albums)
        if self._detail_current is not None:
            self._detail_stack.append(dict(self._detail_current))

        service = getattr(self.app_state, "service", None)
        search_fn = getattr(service, "search_catalog", None) if service is not None else None
        norm_artist = artist_name.lower()

        if kind == "songs":
            merged = await self._collect_artist_songs()
            self._show_artist_section_view(artist_name, platform, kind="songs", tracks=merged, albums=[])
            return

        merged_albums: list[dict] = list(base_albums)
        seen_alb = {
            (str(a.get("id") or ""), str(a.get("name") or "").lower())
            for a in merged_albums
            if isinstance(a, dict)
        }
        if callable(search_fn):
            try:
                raw = await search_fn(platform, artist_name, kind="albums", limit=40)
                for alb in raw or ():
                    if not isinstance(alb, dict):
                        continue
                    sub = str(alb.get("artist") or alb.get("subtitle") or "").lower()
                    if norm_artist and sub and norm_artist not in sub and "single" not in sub and "ep" not in sub:
                        continue
                    key = (str(alb.get("id") or ""), str(alb.get("name") or "").lower())
                    if key in seen_alb:
                        continue
                    seen_alb.add(key)
                    merged_albums.append(alb)
            except Exception:
                pass
        merged_albums = self._sort_releases_newest_first(merged_albums)
        self._show_artist_section_view(artist_name, platform, kind="albums", tracks=[], albums=merged_albums)

    def _show_artist_section_view(
        self,
        artist_name: str,
        platform: str,
        *,
        kind: str,
        tracks: list[Track],
        albums: list[dict],
    ) -> None:
        """Renderiza la subvista completa de Canciones o Álbumes dentro del detalle del artista."""
        from ui.mobile import is_compact as _is_compact_sec

        self._detail_current = {
            "mode": "artist_section",
            "title": artist_name,
            "platform": platform,
            "kind": kind,
            "tracks": list(tracks),
            "albums": list(albums),
        }
        self._detail_loading = False
        self._detail_tracks = list(tracks)
        self._detail_albums = list(albums)
        self._detail_title_str = artist_name
        self._detail_platform = platform
        self._detail_is_artist = False

        sec_title = t("search.tab.songs") if kind != "albums" else t("search.tab.albums")
        count_n = len(tracks) if kind != "albums" else len(albums)
        header_controls: list[ft.Control] = [
            kicker(artist_name.upper()),
            ft.Text(
                f"{sec_title} ({count_n})",
                size=20,
                color=TEXT_PRIMARY,
                font_family=FONT_HEADLINE_BOLD,
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
        ]
        if kind != "albums" and tracks:
            btn_h = int(scaled_height(40) or 40)
            header_controls.append(
                ft.Row(
                    controls=[
                        _primary_btn(
                            t("playlist_detail.btn.play"),
                            PIcons.PLAY,
                            lambda _e: self._play_detail_all(),
                            height=40,
                        ),
                        app_icon_button(
                            PIcons.SHUFFLE,
                            size=18,
                            icon_color=TEXT_MUTED,
                            hover_color_icon=TEXT_PRIMARY,
                            tooltip=t("playlist_detail.btn.shuffle"),
                            on_click=lambda _e: self._play_detail_shuffle(),
                            width=btn_h,
                            height=btn_h,
                            bgcolor=BG_PANEL,
                            hover_bgcolor=BG_INSET,
                            border=ft.Border.all(1, BORDER_MUTED),
                            border_radius=RADIUS_SHARP,
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )
        rows: list[ft.Control] = [
            ft.Container(
                bgcolor=BG_SURFACE,
                border=ft.Border.all(1, BORDER_MUTED),
                border_radius=RADIUS_SM,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
                margin=ft.Margin.only(bottom=SPACE_2),
                content=ft.Column(controls=header_controls, spacing=SPACE_2, tight=True),
            )
        ]
        if kind != "albums":
            rows.extend(
                self._build_song_result_row(tr, platform=platform, collection_index=index)
                for index, tr in enumerate(tracks)
            )
        else:
            compact = _is_compact_sec(self._page_ref)
            card_w = 132 if compact else 156
            sorted_albs = self._sort_releases_newest_first(albums)
            cards = [
                self._build_album_card(
                    alb,
                    platform=platform,
                    card_width=card_w,
                    compact_footer=compact,
                )
                for alb in sorted_albs
            ]
            rows.append(
                ft.Container(
                    padding=ft.Padding.only(bottom=SPACE_3),
                    content=ft.Row(
                        controls=cards,
                        wrap=True,
                        spacing=SPACE_3,
                        run_spacing=SPACE_3,
                    ),
                )
            )
        self._detail_lv.controls = rows
        self._results_stack.visible = False
        if getattr(self, "_search_header_panel", None) is not None:
            self._search_header_panel.visible = False
        if getattr(self, "_search_header_div", None) is not None:
            self._search_header_div.visible = False
        self._publish_detail()

    def _restore_detail_snapshot(self, snap: dict) -> None:
        if snap.get("mode") == "artist_section":
            self._show_artist_section_view(
                str(snap.get("title") or ""),
                str(snap.get("platform") or self._platform),
                kind=str(snap.get("kind") or "songs"),
                tracks=list(snap.get("tracks") or ()),
                albums=list(snap.get("albums") or ()),
            )
            return
        self._detail_artist_external_url = str(snap.get("external_url") or "")
        self._show_detail(
            str(snap.get("title") or ""),
            list(snap.get("tracks") or ()),
            platform=str(snap.get("platform") or self._platform),
            cover=str(snap.get("cover") or ""),
            item_id=str(snap.get("item_id") or ""),
            albums=list(snap.get("albums") or ()) or None,
            related=snap.get("related"),
            is_artist=bool(snap.get("is_artist", False)),
            artist_subtitle=str(snap.get("artist_subtitle") or ""),
        )

    async def _open_album_by_name(
        self,
        platform: str,
        album_name: str,
        artist_name: str = "",
        *,
        push_history: bool = True,
    ) -> None:
        service = getattr(self.app_state, "service", None)
        search_fn = getattr(service, "search_catalog", None) if service is not None else None
        if not callable(search_fn):
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="error")
            return
        self._detail_req_seq += 1
        req_seq = self._detail_req_seq
        was_detail_open = bool(self._detail_box.visible and self._detail_current is not None)
        plat = self._resolve_catalog_platform(platform)
        q = f"{album_name} {artist_name}".strip()
        status_msg = t("search.status.loading_album", name=album_name)
        self._set_status(status_msg)
        self._show_detail_loading(status_msg)
        try:
            items = await search_fn(plat, q, kind="albums", limit=5)
            if not items and artist_name:
                items = await search_fn(plat, album_name, kind="albums", limit=5)
        except Exception as exc:  # noqa: BLE001
            if req_seq == self._detail_req_seq:
                self._restore_failed_detail()
                notify(self._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
            return
        if req_seq != self._detail_req_seq:
            return
        if not items:
            self._restore_failed_detail()
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="warn")
            return
        best = self._pick_best_catalog_match(items, album_name, artist_name)
        aid = str(best.get("id") or "")
        aname = str(best.get("name") or album_name)
        acov = str(best.get("img_url") or "")
        if aid:
            await self._open_album(
                plat,
                aid,
                aname,
                acov,
                push_history=bool(push_history and was_detail_open),
                _req_seq=req_seq,
            )
        else:
            self._restore_failed_detail()
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="warn")

    def _build_related_artist_card(self, platform: str, artist: dict) -> ft.Control:
        """Tarjeta con portada y nombre; abre el perfil igual que el icono del artista."""
        artist_id = str(artist.get("id") or "")
        name = str(artist.get("name") or artist_id)
        image = str(artist.get("img_url") or "")
        return ft.Container(
            width=128,
            padding=ft.Padding.all(SPACE_2),
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            ink=True,
            on_click=lambda _e, a=artist: spawn_task(self._open_artist(
                platform, str(a.get("id") or ""), str(a.get("name") or ""),
                str(a.get("img_url") or ""), push_history=True)),
            content=ft.Column(
                controls=[
                    _search_thumb(image, box=96, icon_size=32),
                    app_text(name, size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE,
                             max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                ],
                spacing=SPACE_2,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _build_artist_hero(self, name: str, cover: str, platform: str, subtitle: str) -> ft.Container:
        """Cabecera de artista coherente con el estilo afilado Neo-Ukiyo de Melomaniac (B3)."""
        plat_glyph = _PLATFORM_ICONS.get(platform, PIcons.MUSIC_NOTE)
        btn_h = int(scaled_height(40) or 40)
        cover_sz = 136
        avatar = ft.Container(
            width=cover_sz,
            height=cover_sz,
            border_radius=RADIUS_SM,
            bgcolor=SKELETON_DARK,
            border=ft.Border.all(1, BORDER_MUTED),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=_search_thumb(cover, box=cover_sz, icon_size=40),
        )
        controls_col: list[ft.Control] = [
            avatar,
            ft.Text(
                name,
                size=22,
                color=TEXT_PRIMARY,
                font_family=FONT_HEADLINE_BOLD,
                text_align=ft.TextAlign.CENTER,
                max_lines=2,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
        ]
        if subtitle:
            controls_col.append(
                app_text(
                    subtitle,
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                    max_lines=2,
                    overflow=ft.TextOverflow.ELLIPSIS,
                    text_align=ft.TextAlign.CENTER,
                )
            )
        artist_actions = self._artist_more_actions()
        action_btns: list[ft.Control] = [
            _primary_btn(
                t("playlist_detail.btn.play"),
                PIcons.PLAY,
                lambda _e: self._play_detail_all(),
                height=40,
            ),
            app_icon_button(
                PIcons.SHUFFLE,
                size=18,
                icon_color=TEXT_MUTED,
                hover_color_icon=TEXT_PRIMARY,
                tooltip=t("playlist_detail.btn.shuffle"),
                on_click=lambda _e: self._play_detail_shuffle(),
                width=btn_h,
                height=btn_h,
                bgcolor=BG_PANEL,
                hover_bgcolor=BG_INSET,
                border=ft.Border.all(1, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
            ),
        ]
        if artist_actions:
            action_btns.append(
                ft.Container(
                    width=btn_h,
                    height=btn_h,
                    bgcolor=BG_PANEL,
                    border=ft.Border.all(1, BORDER_MUTED),
                    border_radius=RADIUS_SHARP,
                    alignment=ft.Alignment.CENTER,
                    content=build_context_menu_button(
                        self._artist_more_actions,
                        tooltip=t("playlist_detail.btn.more_options"),
                        width=max(24, btn_h - 2),
                        height=max(24, btn_h - 2),
                        icon_size=18,
                        compact_target=False,
                    ),
                )
            )
        controls_col.append(
            ft.Row(
                controls=action_btns,
                spacing=SPACE_2,
                alignment=ft.MainAxisAlignment.CENTER,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        )
        return ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SM,
            padding=ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_4),
            margin=ft.Margin.only(bottom=SPACE_2),
            content=ft.Stack(
                controls=[
                    ft.Column(
                        controls=controls_col,
                        spacing=SPACE_2,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        tight=True,
                    ),
                    ft.Container(
                        right=0,
                        top=0,
                        tooltip=platform,
                        content=app_icon(plat_glyph, size=15, color=TEXT_MUTED),
                    ),
                ],
            ),
        )

    def _show_detail(
        self,
        title: str,
        tracks: list[Track],
        *,
        platform: str,
        cover: str = "",
        item_id: str = "",
        albums: list[dict] | None = None,
        related: list[dict] | None = None,
        is_artist: bool = False,
        artist_subtitle: str = "",
    ) -> None:
        self._detail_loading = False
        self._detail_tracks = list(tracks)
        self._detail_albums = list(albums or ())
        self._detail_title_str = title
        self._detail_platform = platform
        self._detail_cover = cover
        self._detail_id = item_id
        self._detail_current = {
            "mode": "detail",
            "title": title,
            "tracks": list(tracks),
            "platform": platform,
            "cover": cover,
            "item_id": item_id,
            "albums": list(albums or ()),
            "related": list(related or ()),
            "is_artist": bool(is_artist),
            "artist_subtitle": artist_subtitle,
            "external_url": self._detail_artist_external_url if is_artist else "",
        }
        self._detail_kicker.value = str(platform or "").upper()
        self._detail_platform_icon.value = _PLATFORM_ICONS.get(platform, PIcons.MUSIC_NOTE)
        self._detail_platform_badge.tooltip = str(platform or "")
        self._detail_title.value = title
        self._detail_count.value = tn(
            "playlist_detail.header.tracks_one",
            "playlist_detail.header.tracks_other",
            len(tracks),
        )
        inferred_artist = (
            ""
            if is_artist
            else next((str(getattr(tr, "artist", "") or "").strip() for tr in tracks if getattr(tr, "artist", "")), "")
        )
        self._detail_artist_name = inferred_artist
        self._detail_artist_txt.value = inferred_artist
        self._detail_artist_btn.visible = bool(inferred_artist)
        cov_src = cover or next((getattr(tr, "img_url", "") for tr in tracks if getattr(tr, "img_url", "")), "")
        self._detail_cover_box.content = _search_thumb(cov_src, box=self._detail_cover_size, icon_size=38)

        self._detail_is_artist = bool(is_artist)
        header_ctrl: ft.Control = (
            self._build_artist_hero(title, cov_src, platform, artist_subtitle)
            if is_artist
            else self._detail_header_block
        )
        rows: list[ft.Control] = [header_ctrl]
        if is_artist and tracks:
            rows.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_2),
                    ink=True,
                    on_click=lambda _e: spawn_task(self._open_artist_section("songs")),
                    content=ft.Row(
                        controls=[
                            kicker(f"TOP {len(tracks)} · {t('search.tab.songs').upper()}"),
                            ft.Container(expand=True),
                            app_icon(PIcons.CARET_RIGHT, size=14, color=TEXT_MUTED),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        rows.extend(
            self._build_song_result_row(
                tr,
                platform=platform,
                collection_index=index,
                rank_number=(index + 1) if is_artist else None,
            )
            for index, tr in enumerate(tracks)
        )
        if albums:
            sorted_albs = self._sort_releases_newest_first(albums)
            rows.append(
                ft.Container(
                    padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_3, bottom=SPACE_2),
                    ink=True,
                    on_click=lambda _e: spawn_task(self._open_artist_section("albums")),
                    content=ft.Row(
                        controls=[
                            kicker(f"{t('search.tab.albums')} ({len(sorted_albs)})"),
                            ft.Container(expand=True),
                            app_icon(PIcons.CARET_RIGHT, size=14, color=TEXT_MUTED),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
            album_cards = [
                self._build_album_card(
                    alb,
                    platform=platform,
                    card_width=142,
                    compact_footer=False,
                )
                for alb in sorted_albs
            ]
            rows.append(
                ft.Container(
                    padding=ft.Padding.only(bottom=SPACE_3),
                    content=ft.Row(
                        controls=album_cards,
                        spacing=SPACE_3,
                        scroll=ft.ScrollMode.AUTO,
                    ),
                )
            )
        if is_artist and related:
            cards = []
            seen = {item_id}
            for artist in related:
                aid = str(artist.get("id") or "")
                if not aid or aid in seen:
                    continue
                seen.add(aid)
                cards.append(self._build_related_artist_card(platform, artist))
            if cards:
                rows.extend([
                    kicker(t("manage.catalog.related_artists_section")),
                    ft.Container(
                        padding=ft.Padding.only(bottom=SPACE_3),
                        content=ft.Row(cards, spacing=SPACE_3, scroll=ft.ScrollMode.AUTO),
                    ),
                ])
        self._detail_lv.controls = rows
        self._results_stack.visible = False
        if getattr(self, "_search_header_panel", None) is not None:
            self._search_header_panel.visible = False
        if getattr(self, "_search_header_div", None) is not None:
            self._search_header_div.visible = False
        self._publish_detail()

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
