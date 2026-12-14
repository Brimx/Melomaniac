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
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    wrap_with_context_menu,
)
from ui.components.song_row import ITEM_H, _thumb_content_for
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_segmented_toggle,
    app_text,
    app_text_field,
    empty_state,
    kicker,
    make_scroll_collapse_handler,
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
    ACTION_BTN_H,
    BG_INSET,
    BG_LIST,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    BORDER_ROW,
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
    ) -> None:
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT)
        self._page_ref = page
        self.app_state = app_state
        self.library_state = library_state
        self.player_bar = player_bar
        self._on_load_in_gestion = on_load_in_gestion
        self._on_open_downloads = on_open_downloads

        self._platform: str = PLATFORM_ORDER[0] if PLATFORM_ORDER else "YouTube Music"
        self._kind: str = "songs"
        self._search_task: Optional[asyncio.Task] = None
        self._debounce_task: Optional[asyncio.Task] = None
        self._detail_tracks: list[Track] = []
        self._detail_title_str: str = ""
        self._detail_platform: str = self._platform
        self._detail_cover: str = ""
        self._detail_id: str = ""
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

        self._results_lv = ft.ListView(expand=True, spacing=0)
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

        # Detalle de álbum / artista (cabecera visual con portada, plataforma y conteo)
        from ui.mobile import is_compact as _is_compact_search

        _compact_search = _is_compact_search(page)
        self._detail_cover_size = 84 if _compact_search else 104
        self._detail_cover_box = ft.Container(
            width=self._detail_cover_size,
            height=self._detail_cover_size,
            border_radius=RADIUS_SM,
            bgcolor=SKELETON_DARK,
            border=ft.Border.all(1, BORDER_MUTED),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=_search_thumb("", box=self._detail_cover_size, icon_size=28),
        )
        self._detail_kicker = kicker("")
        self._detail_title = ft.Text(
            "",
            size=16 if _compact_search else 18,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._detail_count = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("light"),
        )
        self._detail_lv = ft.ListView(cache_extent=ITEM_H * 8, expand=True, spacing=0)
        detail_actions_row = ft.Row(
            controls=[
                _primary_btn(
                    t("search.detail.play_all"),
                    PIcons.PLAY,
                    lambda _e: self._play_detail_all(),
                    height=ACTION_BTN_H,
                ),
                _ghost_btn(
                    t("search.detail.save_to_library"),
                    PIcons.BOOKS,
                    lambda _e: self._save_detail_to_library(),
                    height=ACTION_BTN_H,
                ),
                _ghost_btn(
                    t("search.detail.add_to_playlist"),
                    PIcons.PLAYLIST,
                    lambda _e: self._open_add_dialog(list(self._detail_tracks)),
                    height=ACTION_BTN_H,
                ),
                _ghost_btn(
                    t("search.detail.download"),
                    PIcons.DOWNLOAD_SIMPLE,
                    lambda _e: self._download_tracks(
                        list(self._detail_tracks),
                        self._detail_title_str,
                        self._detail_platform,
                    ),
                    height=ACTION_BTN_H,
                ),
                _ghost_btn(
                    t("search.detail.load_in_gestion"),
                    PIcons.ARROWS_LEFT_RIGHT,
                    lambda _e: self._send_to_gestion(
                        list(self._detail_tracks),
                        self._detail_title_str,
                        self._detail_platform,
                    ),
                    height=ACTION_BTN_H,
                ),
            ],
            spacing=SPACE_2,
            run_spacing=SPACE_2,
            wrap=True,
        )
        detail_header_card = ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SM,
            padding=ft.Padding.all(SPACE_3),
            content=ft.Row(
                controls=[
                    self._detail_cover_box,
                    ft.Column(
                        controls=[
                            self._detail_kicker,
                            self._detail_title,
                            self._detail_count,
                        ],
                        spacing=SPACE_1,
                        expand=True,
                        tight=True,
                    ),
                ],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        self._detail_header_block = ft.Container(
            margin=ft.Margin.only(bottom=SPACE_2),
            content=ft.Column(
                controls=[
                    detail_header_card,
                    detail_actions_row,
                    ft.Divider(height=1, color=BORDER_MUTED),
                ],
                spacing=SPACE_2,
                tight=True,
            ),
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
                                on_click=lambda _e: self._close_detail(),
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
            from ui.components.context_menu import ContextMenuAction, build_context_menu_button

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
            from ui.components.context_menu import ContextMenuAction, show_context_menu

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

        from ui.components.widgets import seigaiha_decoration

        header_panel = ft.Container(
            bgcolor=BG_PANEL,
            image=seigaiha_decoration(opacity=0.06),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            content=ft.Column(controls=controls_header, spacing=SPACE_2, tight=True),
        )

        self.content = ft.Container(
            expand=True,
            padding=ft.Padding.symmetric(
                horizontal=SPACE_3 if compact else SPACE_4,
                vertical=SPACE_3 if compact else SPACE_4,
            ),
            content=ft.Column(
                controls=[
                    header_panel,
                    ft.Divider(height=1, color=BORDER_MUTED),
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

    def _close_detail(self) -> None:
        self._detail_box.visible = False
        self._results_stack.visible = True
        safe_update(self)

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
                    bgcolor=BG_LIST,
                    border=ft.Border.only(bottom=ft.BorderSide(0.5, BORDER_ROW)),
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
        self, tr: Track, *, platform: str, collection_index: int | None = None,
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
        row_inner = ft.Row(
            controls=[thumb, info, add_btn, menu_btn],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        from ui.mobile import is_compact as _is_compact_row

        return ft.Container(
            height=ITEM_H,
            bgcolor=BG_LIST,
            border=ft.Border.only(bottom=ft.BorderSide(0.5, BORDER_ROW)),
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

    async def _open_album(self, platform: str, album_id: str, fallback_name: str, cover: str) -> None:
        service = getattr(self.app_state, "service", None)
        fn = getattr(service, "fetch_album_tracks", None) if service is not None else None
        if not callable(fn):
            notify(self._page_ref, t("search.notify.album_unavailable"), kind="error")
            return
        self._set_status(t("search.status.loading_album", name=fallback_name))
        safe_update(self._status_txt)
        try:
            meta, tracks = await fn(platform, album_id)
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
            return
        title = getattr(meta, "name", "") or fallback_name or t("search.detail.album_fallback")
        self._show_detail(title, list(tracks or ()), platform=platform, cover=cover, item_id=album_id)

    async def _open_artist(self, platform: str, artist_id: str, fallback_name: str, cover: str) -> None:
        service = getattr(self.app_state, "service", None)
        fn = getattr(service, "fetch_artist_top_tracks", None) if service is not None else None
        if not callable(fn):
            notify(self._page_ref, t("search.notify.artist_unavailable"), kind="error")
            return
        self._set_status(t("search.status.loading_artist", name=fallback_name))
        safe_update(self._status_txt)
        try:
            meta, tracks = await fn(platform, artist_id)
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("search.notify.artist_load_error", error=exc), kind="error")
            return
        title = getattr(meta, "name", "") or fallback_name or t("search.detail.artist_fallback")
        self._show_detail(title, list(tracks or ()), platform=platform, cover=cover, item_id=artist_id)

    def _show_detail(
        self,
        title: str,
        tracks: list[Track],
        *,
        platform: str,
        cover: str = "",
        item_id: str = "",
    ) -> None:
        self._detail_tracks = list(tracks)
        self._detail_title_str = title
        self._detail_platform = platform
        self._detail_cover = cover
        self._detail_id = item_id
        self._detail_kicker.value = str(platform or "").upper()
        self._detail_title.value = title
        self._detail_count.value = tn(
            "playlist_detail.header.tracks_one",
            "playlist_detail.header.tracks_other",
            len(tracks),
        )
        cov_src = cover or next((getattr(tr, "img_url", "") for tr in tracks if getattr(tr, "img_url", "")), "")
        self._detail_cover_box.content = _search_thumb(cov_src, box=self._detail_cover_size, icon_size=28)
        self._detail_lv.controls = [
            self._detail_header_block,
            *[
                self._build_song_result_row(tr, platform=platform, collection_index=index)
                for index, tr in enumerate(tracks)
            ],
        ]
        self._results_stack.visible = False
        self._detail_box.visible = True
        safe_update(self)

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
