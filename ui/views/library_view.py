"""
ui/library_view.py — Contenedor Biblioteca: selector plataforma + grid + detail
"""

from __future__ import annotations

import asyncio
from datetime import date
from typing import Any

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t, tn
from core.library_models import LibraryLoadState
from core.models import PlaylistMeta
from engine.local_manifests import detect_platform_from_url
from services import settings_store
from services.library_state import LibraryState, visible_library_sources
from services.playlist_profile import can_set_profile_inclusion, profile_weight, toggle_profile_inclusion
from ui.components.context_menu import ContextMenuAction, show_context_menu
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.components.playlist_card import PlaylistCard
from ui.views.playlist_detail_view import PlaylistDetailView
from ui.theme.tokens import (
    ACCENT, ACCENT_HALO, ACTION_BTN_H, BG_HOVER, BG_PANEL, BG_SURFACE,
    BORDER_CONTROL, BORDER_LIGHT, BORDER_MUTED, ERROR_COL, FS_META, FS_SM, ROW_DIVIDER_W,
    PAPER_LIFT_SM, RADIUS_PILL, RADIUS_SHARP, RADIUS_SM, SPACE_0,
    SPACE_1, SPACE_2, SPACE_3, SPACE_5, TEXT_MUTED, TEXT_PRIMARY,
)
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.components.widgets import (
    _ghost_btn,
    app_dialog,
    app_text,
    app_text_field,
    apply_paper_relief,
    close_dialog,
    dialog_action,
    empty_state,
    notify,
    organize_dropdown,
    safe_update,
    section_label,
    show_dialog,
    spawn_task,
)


from ui.views.library_catalog_view import (
    ALBUMS_TAB_KEY,
    ARTISTS_TAB_KEY,
    CATALOG_TAB_KIND,
    GENRES_TAB_KEY,
    HOME_MENU_ITEMS_META,
    HOME_MENU_SECTION_ORDER,
    YEARS_TAB_KEY,
    build_alphabet_scrubber,
    build_catalog_header,
    build_catalog_sectioned_rows,
    compute_catalog_layout,
    default_sort_for_kind,
    hydrate_artist_photos,
    make_catalog_summary_and_loader,
    open_library_menu_editor_dialog,
)

HOME_TAB_KEY = "__home__"
ALL_PLAYLISTS_TAB_KEY = "__all_playlists__"
PLATFORM_ICONS = {
    HOME_TAB_KEY: PIcons.HOUSE,
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
    LOCAL_LIBRARY_LABEL: PIcons.FOLDER,
}
SOURCES = (*PLATFORM_ORDER, LOCAL_LIBRARY_LABEL)

# Etiquetas cortas para el control segmentado (una sola fila).
_SHORT_LABELS = {
    HOME_TAB_KEY: "library.home.tab",
    "YouTube Music": "YouTube",
    "Apple Music": "Apple",
    "Spotify": "Spotify",
    LOCAL_LIBRARY_LABEL: "library.source.local",
}


def _short_label(plat: str) -> str:
    if plat == HOME_TAB_KEY:
        return t("library.home.tab")
    if plat == LOCAL_LIBRARY_LABEL:
        return t("library.source.local")
    return _SHORT_LABELS.get(plat, plat)


_FILTER_DEFS = (
    ("fav", "library.filter.fav"),
    ("any", "library.filter.with_tracks"),
    ("big", "library.filter.over_100"),
    ("today", "library.filter.synced_today"),
)
_SORT_KEYS = ("recent", "az", "za")


def _sort_label(mode: int) -> str:
    key = _SORT_KEYS[mode] if 0 <= mode < len(_SORT_KEYS) else "recent"
    return t(f"library.sort.{key}")


def _sort_mode_from_settings() -> int:
    getter = getattr(settings_store, "get_library_sort_order", None)
    key = getter() if callable(getter) else "recent"
    return _SORT_KEYS.index(key) if key in _SORT_KEYS else 0


class LibraryView(ft.Container):
    def __init__(self, page: ft.Page, library_state: LibraryState, service,
                 app_state=None, on_open_downloads=None, on_open_gestion=None, on_follow=None,
                 player_bar=None, on_open_wizard=None):
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT)
        self._on_open_gestion = on_open_gestion
        self._on_open_wizard = on_open_wizard
        self._page_ref = page
        self.library_state = library_state
        self.service = service
        self.app_state = app_state
        self._on_open_downloads = on_open_downloads
        self._on_follow = on_follow
        self.player_bar = player_bar
        self._picker = ft.FilePicker()
        page.services.append(self._picker)
        self.library_state.set_service(service)
        self._platform: str | None = None
        self._visible_sources_cache: tuple[str, ...] = ()
        self._detail = None  # PlaylistDetailView
        self._search_query: str = ""
        self._active_filters: set[str] = set()
        self._sort_mode: int = _sort_mode_from_settings()
        self._local_tab: str = "carpetas"
        self._recent_opened_ids: list[tuple[str, str]] = [
            (r["platform"], r["id"])
            for r in settings_store.get_recent_playlists()
        ][:6]
        # inicial: pestaña Inicio de Biblioteca (Fijados, Accesos y Recientes globales)
        self._platform = HOME_TAB_KEY
        self._local_sections = ([], [], [])
        self._local_kinds: dict[str, str] = {}
        self._local_registered_folders: set[str] = set()
        self._local_dirty = True
        self._local_loading = False
        self._catalog = None
        self._catalog_loading = False
        self._catalog_dirty = True
        self._catalog_sort: dict[str, str] = {}
        self._catalog_limit: dict[str, int] = {}
        self._catalog_query_sig: tuple[str, str, str] = ("", "", "")
        self._catalog_gen: int = 0
        self._card_cache: dict[tuple[str, str, str], tuple[tuple, ft.Container]] = {}
        self._last_home_sig: tuple | None = None
        self._build()
        self.library_state.subscribe(self._invalidate_local)
        if self.app_state is not None and hasattr(self.app_state, "subscribe"):
            self.app_state.subscribe(self._on_app_state_changed)
        self._on_fav_changed = self._refresh
        try:
            from services import favorites_store
            favorites_store.subscribe(self._on_fav_changed)
        except Exception:
            pass
        self._refresh()

    def dispose(self) -> None:
        """Libera suscripciones globales para evitar fugas al reconstruir la vista."""
        try:
            from services import favorites_store
            favorites_store.unsubscribe(self._on_fav_changed)
        except Exception:
            pass
        unsub_lib = getattr(self.library_state, "unsubscribe", None)
        if callable(unsub_lib):
            try:
                unsub_lib(self._invalidate_local)
            except Exception:
                pass
        if self.app_state is not None and hasattr(self.app_state, "unsubscribe"):
            try:
                self.app_state.unsubscribe(self._on_app_state_changed)
            except Exception:
                pass

    def _build(self) -> None:
        from ui.mobile import is_compact

        compact = is_compact(self._page_ref)
        # selector plataforma (tab_underline compacto)
        self._platform_btns = {}
        self._platform_tabs = None
        self._platform_tabs_key: tuple = ()
        self._platform_row = ft.Row(
            spacing=SPACE_3 if compact else SPACE_5,
            tight=not compact,
            scroll=ft.ScrollMode.AUTO if compact else None,
        )
        self._top_import_btn = app_icon_button(
            PIcons.FOLDER_PLUS,
            size=18,
            icon_color=TEXT_PRIMARY,
            hover_color_icon=ACCENT,
            tooltip=t("library.home.import_menu_tooltip"),
            on_click=self._open_top_import_menu,
            width=36,
            height=36,
            bgcolor=BG_SURFACE,
            hover_bgcolor=BG_HOVER,
            border=ft.Border.all(1, BORDER_MUTED),
            hover_border=ft.Border.all(1, ACCENT),
            border_radius=RADIUS_SHARP,
        )
        self._edit_home_menu_btn = app_icon_button(
            PIcons.SLIDERS_HORIZONTAL,
            size=18,
            icon_color=TEXT_PRIMARY,
            hover_color_icon=ACCENT,
            tooltip=t("library.home.edit_menu_title"),
            on_click=lambda _e: open_library_menu_editor_dialog(
                self._page_ref,
                on_saved=lambda: self._refresh(),
            ),
            width=36,
            height=36,
            bgcolor=BG_SURFACE,
            hover_bgcolor=BG_HOVER,
            border=ft.Border.all(1, BORDER_MUTED),
            hover_border=ft.Border.all(1, ACCENT),
            border_radius=RADIUS_SHARP,
        )
        self._create_playlist_btn = app_icon_button(
            PIcons.LIST_PLUS,
            size=18,
            icon_color=TEXT_PRIMARY,
            hover_color_icon=ACCENT,
            tooltip=t("library.create_dialog.title"),
            on_click=lambda _e: self._open_create_playlist_dialog(),
            width=36,
            height=36,
            bgcolor=BG_SURFACE,
            hover_bgcolor=BG_HOVER,
            border=ft.Border.all(1, BORDER_MUTED),
            hover_border=ft.Border.all(1, ACCENT),
            border_radius=RADIUS_SHARP,
        )
        self._top_tabs_bar = ft.Row(
            controls=[
                ft.Container(content=self._platform_row, expand=True),
                self._edit_home_menu_btn,
                self._top_import_btn,
                self._create_playlist_btn,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._rebuild_platform_selector()

        self._status_text = app_text("", size=11, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._refresh_btn = _ghost_btn(t("library.btn.refresh"), PIcons.ARROWS_CLOCKWISE, lambda e: self._on_refresh(), width=128, height=ACTION_BTN_H)
        self._import_manifest_btn = _ghost_btn(
            t("library.btn.import_playlist"),
            PIcons.PLAYLIST,
            lambda e: self._open_import_dialog(),
            height=ACTION_BTN_H,
        )
        self._import_manifest_btn.visible = self._platform == LOCAL_LIBRARY_LABEL
        self._add_folder_btn = _ghost_btn(t("library.btn.add_folder"), PIcons.FOLDER_PLUS,
                                          lambda e: self._page_ref.run_task(self._pick_folder), height=ACTION_BTN_H)
        self._add_folder_btn.visible = self._platform == LOCAL_LIBRARY_LABEL

        # Barra 3.2: sub-pestañas Local (3.3), búsqueda, filtros acumulativos y orden 3 estados
        self._local_tab_btns: dict[str, ft.Container] = {}
        for tab_key, tab_lbl in (("carpetas", t("library.local_tab.folders")), ("playlists", t("library.local_tab.playlists"))):
            btn = ft.Container(
                content=app_text(tab_lbl, size=11, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                height=34,
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.symmetric(horizontal=SPACE_3),
                border_radius=RADIUS_SHARP,
                bgcolor=ACCENT_HALO if self._local_tab == tab_key else BG_SURFACE,
                border=ft.Border.all(0.8, ACCENT if self._local_tab == tab_key else BORDER_CONTROL),
                ink=True,
                on_click=lambda _e, k=tab_key: self._set_local_tab(k),
            )
            self._local_tab_btns[tab_key] = btn
        self._local_seg = ft.Row(
            controls=list(self._local_tab_btns.values()),
            spacing=SPACE_2,
            visible=self._platform == LOCAL_LIBRARY_LABEL,
        )

        self._search_field = app_text_field(
            value=self._search_query,
            hint_text=t("library.search.hint"),
            width=230,
            height=40,
            dense=True,
            prefix_icon=PIcons.MAGNIFYING_GLASS,
            on_change=self._on_search_change,
        )

        self._filter_chip_btns: dict[str, ft.Container] = {}
        for fkey, flbl_key in _FILTER_DEFS:
            active = fkey in self._active_filters
            chip = ft.Container(
                content=app_text(t(flbl_key), size=11, color=TEXT_PRIMARY if active else TEXT_MUTED, font_family=FONT_HEADLINE),
                height=34,
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.symmetric(horizontal=SPACE_3),
                border_radius=RADIUS_SHARP,
                bgcolor=ACCENT_HALO if active else BG_SURFACE,
                border=ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL),
                ink=True,
                on_click=lambda _e, k=fkey: self._toggle_filter(k),
            )
            self._filter_chip_btns[fkey] = chip

        self._result_count_text = app_text("", size=11, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._sort_btn = _ghost_btn(
            self._filter_menu_label(),
            PIcons.SLIDERS_HORIZONTAL,
            lambda e: self._open_filter_menu(e),
            height=40,
        )
        if compact:
            self._search_field.width = None
            self._search_field.expand = True
            self._lib_bar: ft.Control = ft.Column(
                controls=[
                    ft.Row(
                        controls=[self._search_field, self._sort_btn],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        controls=[
                            self._local_seg,
                            self._import_manifest_btn,
                            self._add_folder_btn,
                        ],
                        spacing=SPACE_2,
                        run_spacing=SPACE_2,
                        wrap=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            )
        else:
            self._lib_bar = ft.Row(
                controls=[
                    self._local_seg,
                    self._search_field,
                    self._sort_btn,
                    ft.Container(expand=True),
                    self._result_count_text,
                    self._import_manifest_btn,
                    self._add_folder_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        self._local_legend = ft.Text(
            t("library.local.legend"),
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            visible=self._platform == LOCAL_LIBRARY_LABEL and self._local_tab == "playlists",
        )

        self._playlists_row = ft.Row(wrap=True, spacing=SPACE_3, run_spacing=SPACE_3)
        self._grid_row = ft.Row(wrap=True, spacing=SPACE_3, run_spacing=SPACE_3)
        self._grid = ft.Column(
            controls=[self._grid_row],
            scroll=ft.ScrollMode.AUTO,
            expand=True,
            spacing=SPACE_3,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            visible=True,
        )
        # Lista virtualizada por filas para Artistas, Álbumes, Géneros y Años:
        # soporta separadores por letra (A-Z #) y salto rápido con barra lateral.
        self._catalog_list = ft.ListView(
            expand=True,
            spacing=SPACE_3,
            cache_extent=360,
        )
        self._catalog_stack = ft.Stack(
            controls=[self._catalog_list],
            expand=True,
        )
        self._catalog_pane = ft.Column(
            controls=[self._catalog_stack],
            expand=True,
            spacing=SPACE_2,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            visible=False,
        )
        empty_col = empty_state(
            PIcons.BOOKS,
            t("library.empty.title"),
            t("library.empty.subtitle"),
        )
        self._empty_title = empty_col.controls[1]
        self._empty_sub = empty_col.controls[2]
        self._empty = ft.Container(
            expand=True,
            visible=False,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
            content=empty_col,
        )
        self._filter_empty = ft.Container(
            expand=True,
            visible=False,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
            content=empty_state(
                PIcons.MAGNIFYING_GLASS,
                t("library.filter_empty.title"),
                t("library.filter_empty.subtitle"),
                action_label=t("library.filter_empty.action"),
                on_action=lambda _e: self._clear_filters(),
            ),
        )
        self._loading_bar = ft.ProgressBar(value=0, visible=False, color=ACCENT, bgcolor=BG_SURFACE)

        self._list_stack = ft.Column(
            controls=[self._grid, self._catalog_pane, self._empty, self._filter_empty],
            expand=True,
            spacing=SPACE_0,
        )

        self._status_row: ft.Row | None = None
        self._compact_header_group = None
        self._reset_compact_header = lambda: None
        self._grid_row.spacing = SPACE_3
        self._grid_row.run_spacing = SPACE_3
        body = ft.Column(
            controls=[
                self._top_tabs_bar,
                self._lib_bar,
                self._local_legend,
                self._loading_bar,
                ft.Container(expand=True, content=self._list_stack),
            ],
            spacing=SPACE_3,
            expand=True,
        )

        self._root_body = ft.Container(content=body, padding=ft.Padding.all(14 if compact else 16), expand=True)
        self.content = self._root_body

    def _platform_count(self, plat: str) -> int:
        if plat == HOME_TAB_KEY:
            return 0
        if plat == LOCAL_LIBRARY_LABEL:
            return sum(len(items) for items in self._local_sections)
        snap = self.library_state.get_snapshot(plat)
        return len(snap.items) if snap and snap.items else 0

    def _visible_sources(self) -> list[str]:
        return visible_library_sources(self.app_state, self.library_state)

    def _on_app_state_changed(self) -> None:
        sources = tuple(self._visible_sources())
        if sources == self._visible_sources_cache:
            return
        self._rebuild_platform_selector()
        if self._detail is None:
            safe_update(self._platform_row)

    def _filter_menu_label(self) -> str:
        """Etiqueta compacta del botón de filtros y orden (B1)."""
        base = _sort_label(self._sort_mode)
        n_flt = len(self._active_filters)
        return f"{base} · {n_flt}" if n_flt else base

    def _sync_filter_btn_label(self) -> None:
        from ui.components.widgets import set_button_text

        set_button_text(self._sort_btn, self._filter_menu_label())

    def _set_sort_mode(self, mode: int) -> None:
        self._sort_mode = int(mode) % 3
        try:
            settings_store.set_library_sort_order(_SORT_KEYS[self._sort_mode])
        except Exception:
            pass
        self._sync_filter_btn_label()
        self._refresh()

    def _open_filter_menu(self, e=None) -> None:
        """Abre menú unificado de filtros, orden y sincronización manual discreta (B1)."""
        from ui.components.context_menu import ContextMenuAction, show_context_menu

        is_local = self._platform == LOCAL_LIBRARY_LABEL
        actions: list[ContextMenuAction] = []
        for fkey, flbl_key in _FILTER_DEFS:
            if is_local and fkey == "today":
                continue
            active = fkey in self._active_filters
            actions.append(
                ContextMenuAction(
                    t(flbl_key),
                    icon=PIcons.CHECK_CIRCLE if active else PIcons.CIRCLE,
                    on_click=lambda k=fkey: (self._toggle_filter(k), self._sync_filter_btn_label()),
                )
            )
        if self._active_filters:
            actions.append(
                ContextMenuAction(
                    t("library.filter_empty.action"),
                    icon=PIcons.X,
                    on_click=lambda: (self._clear_filters(), self._sync_filter_btn_label()),
                )
            )
        for idx in range(3):
            active = self._sort_mode == idx
            actions.append(
                ContextMenuAction(
                    _sort_label(idx),
                    icon=PIcons.CHECK_CIRCLE if active else PIcons.SLIDERS_HORIZONTAL,
                    divider_before=(idx == 0),
                    on_click=lambda m=idx: self._set_sort_mode(m),
                )
            )
        if not is_local:
            actions.append(
                ContextMenuAction(
                    t("library.btn.refresh"),
                    icon=PIcons.ARROWS_CLOCKWISE,
                    divider_before=True,
                    on_click=lambda: self._on_refresh(),
                )
            )
        gx = gy = None
        if e is not None:
            pos = getattr(e, "global_position", None)
            if pos is not None:
                gx, gy = getattr(pos, "x", None), getattr(pos, "y", None)
        show_context_menu(self._page_ref, actions, x=gx, y=gy)

    def _rebuild_platform_selector(self) -> None:
        """Pestañas subrayadas: Inicio + plataformas alfabéticas + Local + botón crear (E)."""
        from ui.mobile import is_compact

        compact = is_compact(self._page_ref)
        sources = self._visible_sources()
        all_tabs = [HOME_TAB_KEY, *sources]
        self._visible_sources_cache = tuple(sources)
        is_home_sub = self._platform == ALL_PLAYLISTS_TAB_KEY or self._platform in CATALOG_TAB_KIND
        if not self._platform or (self._platform not in all_tabs and not is_home_sub):
            self._platform = HOME_TAB_KEY
        active_key = HOME_TAB_KEY if is_home_sub else self._platform
        controls: list[ft.Control] = []
        for plat in all_tabs:
            active = plat == active_key
            glyph = PLATFORM_ICONS.get(plat, PIcons.FOLDER)
            count = self._platform_count(plat)
            row_items: list[ft.Control] = [
                app_icon(glyph, size=16, color=ACCENT if active else TEXT_MUTED),
            ]
            if not compact:
                row_items.append(
                    ft.Text(
                        _short_label(plat),
                        size=12,
                        color=TEXT_PRIMARY if active else TEXT_MUTED,
                        font_family=FONT_HEADLINE if active else FONT_TEXT,
                    )
                )
            if count > 0:
                row_items.append(
                    ft.Text(
                        str(count),
                        size=FS_META,
                        color=TEXT_PRIMARY if active else TEXT_MUTED,
                        font_family=mono_family("medium" if active else "regular"),
                    )
                )
            tab_btn = ft.Container(
                tooltip=_short_label(plat) if plat == HOME_TAB_KEY else plat,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
                border=ft.Border.only(
                    bottom=ft.BorderSide(2.0 if active else 0.0, ACCENT if active else ft.Colors.TRANSPARENT)
                ),
                ink=True,
                on_click=lambda _e, p=plat: self._on_platform_select(p),
                content=ft.Row(
                    controls=row_items,
                    spacing=SPACE_2 if not compact else SPACE_1,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            controls.append(tab_btn)
        missing = [p for p in PLATFORM_ORDER if p not in sources]
        if missing and callable(self._on_open_wizard):
            controls.append(
                ft.Container(
                    content=ft.Row(
                        controls=[
                            app_icon(PIcons.PLUS, size=12, color=TEXT_MUTED),
                            app_text(t("library.btn.connect_account"), size=11, color=TEXT_MUTED, font_family=FONT_HEADLINE),
                        ],
                        spacing=SPACE_1,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                    border_radius=RADIUS_SHARP,
                    ink=True,
                    on_click=lambda _e, p=missing[0]: self._on_open_wizard(p),
                )
            )
        self._platform_row.controls[:] = controls
        self._platform_row.spacing = SPACE_3
        self._platform_row.tight = True
        self._platform_btns = {plat: ctrl for plat, ctrl in zip(all_tabs, controls[: len(all_tabs)])}

    def _on_platform_select(self, plat: str) -> None:
        if plat != self._platform:
            self._reset_filters_state()
        self._platform = plat
        if plat not in (HOME_TAB_KEY, ALL_PLAYLISTS_TAB_KEY, LOCAL_LIBRARY_LABEL) and plat not in CATALOG_TAB_KIND:
            self.library_state.select_platform(plat)
            if getattr(self.app_state, "auth_session_ok", {}).get(plat) is not False:
                spawn_task(self.library_state.ensure_synced(plat))
        self._refresh()

    def _on_platform_click(self, e) -> None:
        self._on_platform_select(str(e.control.data))

    async def _pick_folder(self) -> None:
        try:
            path = await self._picker.get_directory_path(dialog_title=t("library.dialog.add_folder_title"))
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("library.notify.picker_error", error=exc), kind="error")
            return
        if path and not self.library_state.add_local_folder(path):
            notify(self._page_ref, t("library.notify.folder_already_added"))

    def _on_refresh(self) -> None:
        if self._platform in (LOCAL_LIBRARY_LABEL, HOME_TAB_KEY, ALL_PLAYLISTS_TAB_KEY) or self._platform in CATALOG_TAB_KIND:
            self._catalog_dirty = True
            self._invalidate_local()
            if self._platform in CATALOG_TAB_KIND:
                self._request_catalog(force=True)
            return
        if not self._platform:
            return
        async def refresh(platform):
            snapshot = await self.library_state.refresh_source(platform)
            if snapshot.state == LibraryLoadState.READY:
                await self.library_state.hydrate_source(platform, refresh=True)

        spawn_task(refresh(self._platform))

    def _set_local_tab(self, tab_key: str) -> None:
        if tab_key not in ("carpetas", "playlists") or self._local_tab == tab_key:
            return
        self._local_tab = tab_key
        for k, btn in self._local_tab_btns.items():
            active = k == tab_key
            btn.bgcolor = ACCENT_HALO if active else BG_SURFACE
            btn.border = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
        self._refresh()

    def _on_search_change(self, e) -> None:
        self._search_query = str(getattr(e.control, "value", "") or "")
        self._refresh()

    def _toggle_filter(self, key: str) -> None:
        if key in self._active_filters:
            self._active_filters.remove(key)
        else:
            self._active_filters.add(key)
        for k, chip in self._filter_chip_btns.items():
            active = k in self._active_filters
            chip.bgcolor = ACCENT_HALO if active else BG_SURFACE
            chip.border = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
            if isinstance(chip.content, ft.Text):
                chip.content.color = TEXT_PRIMARY if active else TEXT_MUTED
        self._refresh()

    def _cycle_sort_mode(self) -> None:
        self._sort_mode = (self._sort_mode + 1) % len(_SORT_KEYS)
        setter = getattr(settings_store, "set_library_sort_order", None)
        if callable(setter):
            setter(_SORT_KEYS[self._sort_mode])
        from ui.components.widgets import set_button_text
        set_button_text(self._sort_btn, _sort_label(self._sort_mode))
        self._refresh()

    def _reset_filters_state(self) -> None:
        self._search_query = ""
        self._active_filters.clear()
        if hasattr(self, "_search_field"):
            self._search_field.value = ""
        for chip in self._filter_chip_btns.values():
            chip.bgcolor = BG_SURFACE
            chip.border = ft.Border.all(0.8, BORDER_CONTROL)
            if isinstance(chip.content, ft.Text):
                chip.content.color = TEXT_MUTED

    def _clear_filters(self) -> None:
        self._reset_filters_state()
        self._refresh()

    def _filter_and_sort_items(self, items: list, *, is_local: bool) -> list:
        out = list(items)
        q = self._search_query.strip().casefold()
        if q:
            out = [s for s in out if q in str(getattr(s, "name", "") or "").casefold()]
        if "fav" in self._active_filters:
            from services import favorites_store
            fav_keys = favorites_store.favorite_playlist_keys()
            out = [
                s for s in out
                if favorites_store.playlist_favorite_key(
                    getattr(s, "platform", ""), getattr(s, "id", "")
                ) in fav_keys
            ]
        if "any" in self._active_filters:
            out = [s for s in out if (getattr(s, "track_count", None) or 0) > 0]
        if "big" in self._active_filters:
            out = [s for s in out if (getattr(s, "track_count", None) or 0) > 100]
        if "today" in self._active_filters and not is_local:
            today = date.today().isoformat()
            out = [
                s for s in out
                if str(getattr(s, "synced_at", "") or "")[:10] == today
            ]
        if self._sort_mode == 0:
            recent_rank = {k: i for i, k in enumerate(self._recent_opened_ids)}
            out.sort(key=lambda s: str(getattr(s, "name", "") or "").casefold())
            out.sort(key=lambda s: str(getattr(s, "synced_at", "") or ""), reverse=True)
            out.sort(
                key=lambda s: (
                    0 if (getattr(s, "platform", ""), getattr(s, "id", "")) in recent_rank else 1,
                    recent_rank.get((getattr(s, "platform", ""), getattr(s, "id", "")), 0),
                )
            )
        elif self._sort_mode == 1:
            out.sort(key=lambda s: str(getattr(s, "name", "") or "").casefold())
        elif self._sort_mode == 2:
            out.sort(key=lambda s: str(getattr(s, "name", "") or "").casefold(), reverse=True)
        return out

    def _can_edit_remote(self, summary) -> bool:
        if summary.platform == LOCAL_LIBRARY_LABEL or summary.id == "collection:tracks":
            return False
        if getattr(self.app_state, "auth_session_ok", {}).get(summary.platform) is False:
            return False
        account = getattr(summary, "account_ref", "")
        return not account or getattr(self.service, "known_library_account", lambda _: "")(summary.platform) == account

    def _on_open_playlist(self, summary) -> None:
        # registrar en Recientes (persistido + máx 6 en carrusel)
        key = (summary.platform, summary.id)
        self._recent_opened_ids = [key] + [k for k in self._recent_opened_ids if k != key]
        self._recent_opened_ids = self._recent_opened_ids[:6]
        try:
            settings_store.record_recent_playlist(summary.platform, summary.id)
        except Exception:
            pass
        # push detail
        is_manifest = self._local_item_kind(summary) == "manifest"
        local = summary.platform == LOCAL_LIBRARY_LABEL

        async def _load_manifest():
            manifest = await asyncio.to_thread(self.library_state.load_local_manifest, summary.id)
            if manifest is None:
                raise FileNotFoundError(t("library.error.manifest_missing"))
            meta = PlaylistMeta(name=manifest.name, description=manifest.description)
            return meta, list(manifest.tracks)

        async def _load_local():
            # Con índice, solo se lee Mutagen de lo nuevo o modificado; las
            # pistas ya conocidas vuelven con sus tags y su portada.
            from services.local_index import scan_folder_async

            tracks = await scan_folder_async(summary.id)
            return None, tracks

        loader = _load_manifest if is_manifest else (_load_local if local else None)
        can_remove_remote = self.app_state is not None and self._can_edit_remote(summary)
        on_remove = (
            (lambda: self._confirm_delete_playlist(summary, from_detail=True))
            if (self._can_remove_local_item(summary) or can_remove_remote)
            else None
        )

        can_add = is_manifest or self._can_edit_remote(summary)
        self._detail = PlaylistDetailView(
            self._page_ref, summary, self.service, on_back=self._on_back_from_detail,
            app_state=self.app_state,
            library_state=self.library_state,
            loader=loader,
            on_remove=on_remove,
            on_add_songs=(lambda: self._open_add_songs_dialog(summary)) if can_add else None,
            on_open_downloads=self._on_open_downloads,
            on_open_gestion=self._on_open_gestion,
            player_bar=getattr(self, "player_bar", None),
            is_imported_manifest=is_manifest,
        )
        self._show_playlist_detail()

    def _show_playlist_detail(self) -> None:
        self.content = self._detail
        safe_update(self)

    def _on_back_from_detail(self) -> None:
        detail = self._detail
        self._detail = None
        if detail is not None:
            detail._unmounted = True
            stop_sk = getattr(detail, "_stop_skeleton_pulse", None)
            if callable(stop_sk):
                try:
                    stop_sk()
                except Exception:
                    pass
            batch = getattr(detail, "_batch_task", None)
            if batch is not None and not batch.done():
                batch.cancel()
        if getattr(self, "_root_body", None) is not None:
            self.content = self._root_body
        else:
            self._build()
        self._refresh()

    def _on_toggle_pin_playlist(self, summary) -> None:
        cov = summary.cover_urls[0] if getattr(summary, "cover_urls", None) else ""
        pinned = settings_store.toggle_pinned_library_item(
            summary.platform,
            summary.id,
            name=summary.name,
            cover_url=cov,
        )
        notify(
            self._page_ref,
            t("library.notify.pin_added", name=summary.name)
            if pinned
            else t("library.notify.pin_removed", name=summary.name),
        )
        self._refresh()

    def _open_create_playlist_dialog(self) -> None:
        from ui.dialogs.create_playlist_dialog import show_create_playlist_dialog

        default_plat = (
            self._platform
            if self._platform and self._platform != HOME_TAB_KEY
            else (self._visible_sources()[0] if self._visible_sources() else LOCAL_LIBRARY_LABEL)
        )
        show_create_playlist_dialog(
            self._page_ref,
            service=self.service,
            library_state=self.library_state,
            default_platform=default_plat,
            picker=self._picker,
            on_created=self._on_created_playlist,
        )

    def _on_created_playlist(self, platform, _pid) -> None:
        if platform == LOCAL_LIBRARY_LABEL:
            self._local_tab = "playlists"
        self._on_platform_select(platform)

    def _open_top_import_menu(self, e=None) -> None:
        """Menú rápido de importación (playlist o favoritas) accesible desde cualquier pestaña."""
        actions = [
            ContextMenuAction(
                t("library.local.import_playlist_btn"),
                icon=PIcons.PLAYLIST,
                on_click=self._open_import_dialog,
            ),
            ContextMenuAction(
                t("library.favorite_import.title"),
                icon=PIcons.HEART,
                on_click=self._open_favorite_import,
            ),
        ]
        gx, gy = None, None
        if e is not None:
            pos = getattr(e, "global_position", None)
            if pos is not None:
                gx, gy = getattr(pos, "x", None), getattr(pos, "y", None)
        show_context_menu(self._page_ref, actions, x=gx, y=gy)

    def _open_favorite_import(self) -> None:
        from ui.dialogs.favorite_import import show_favorite_import

        show_favorite_import(self._page_ref, self._picker, self.service)

    def _open_favorite_tracks(self) -> None:
        """Abre vista de detalle dedicada exclusivamente a las canciones favoritas."""
        from core.library_models import PlaylistSummary
        from services import favorites_store

        raw_favs = favorites_store.list_favorite_tracks()
        summary = PlaylistSummary(
            platform=LOCAL_LIBRARY_LABEL,
            id="__favorites__",
            name=t("library.home.favorite_songs"),
            description=t("library.home.favorite_songs_desc"),
            track_count=len(raw_favs),
            cover_urls=[
                str(e.get("img_url") or "")
                for e in raw_favs[:4]
                if str(e.get("img_url") or "").strip()
            ],
        )

        def _favorite_tracks():
            from services.favorite_import import entry_to_track

            tracks = []
            for entry in raw_favs:
                track = entry_to_track(entry)
                track.id = track.id or entry.get("key") or ""
                if not track.duration and track.duration_ms:
                    mins, secs = divmod(track.duration_ms // 1000, 60)
                    track.duration = f"{mins}:{secs:02d}"
                tracks.append(track)
            return tracks

        async def _load_favorites():
            tracks = await asyncio.to_thread(_favorite_tracks)
            return PlaylistMeta(name=summary.name, description=summary.description), tracks

        self._detail = PlaylistDetailView(
            self._page_ref,
            summary,
            self.service,
            on_back=self._on_back_from_detail,
            app_state=self.app_state,
            library_state=self.library_state,
            loader=_load_favorites,
            on_open_downloads=self._on_open_downloads,
            on_open_gestion=self._on_open_gestion,
            player_bar=getattr(self, "player_bar", None),
            is_imported_manifest=True,
        )
        self._show_playlist_detail()

    def _open_all_downloaded_tracks(self) -> None:
        """Abre vista unificada con todas las canciones descargadas en disco (sin importar carpeta/playlist)."""
        import os
        from core.library_models import PlaylistSummary
        from engine.download_paths import resolve_download_dir
        from services.local_index import save_shared_index, scan_folder_async

        summary = PlaylistSummary(
            platform=LOCAL_LIBRARY_LABEL,
            id="__downloads__",
            name=t("library.home.downloads"),
            description=t("library.home.downloads_desc"),
            track_count=None,
            cover_urls=[],
        )

        async def _load_all_downloads():
            raw_candidates: list[str] = []
            try:
                dl_root = resolve_download_dir(create=False)
                if dl_root and os.path.isdir(str(dl_root)):
                    raw_candidates.append(os.path.abspath(str(dl_root)))
            except Exception:
                pass
            for lf in getattr(self.library_state, "local_folders", None) or ():
                if lf and os.path.isdir(str(lf)):
                    raw_candidates.append(os.path.abspath(str(lf)))
            if hasattr(self.library_state, "downloaded_playlist_summaries"):
                for s in self._local_sections[1]:
                    folder = str(getattr(s, "id", "") or "").strip()
                    if folder and os.path.isdir(folder):
                        raw_candidates.append(os.path.abspath(folder))
            for done_entry in getattr(self.app_state, "download_done", None) or ():
                if isinstance(done_entry, dict):
                    p = str(done_entry.get("path") or "").strip()
                    if p and os.path.isfile(p):
                        parent = os.path.dirname(os.path.abspath(p))
                        if os.path.isdir(parent):
                            raw_candidates.append(parent)
            # Ordenar de rutas más cortas a más largas para omitir subcarpetas ya cubiertas
            roots: list[str] = []
            for cand in sorted(set(raw_candidates), key=len):
                if not any(cand == r or cand.startswith(r + os.sep) for r in roots):
                    roots.append(cand)
            all_tracks = []
            seen_paths: set[str] = set()
            for root in roots:
                try:
                    found = await scan_folder_async(root, limit=5000)
                except Exception:
                    found = []
                for tr in found:
                    sp = str(getattr(tr, "source_path", "") or "").strip()
                    key = os.path.normcase(os.path.abspath(sp)) if sp else f"{tr.artist}|{tr.name}"
                    if key in seen_paths:
                        continue
                    seen_paths.add(key)
                    all_tracks.append(tr)
            try:
                await asyncio.to_thread(save_shared_index)
            except Exception:
                pass
            return PlaylistMeta(name=summary.name, description=summary.description), all_tracks

        self._detail = PlaylistDetailView(
            self._page_ref,
            summary,
            self.service,
            on_back=self._on_back_from_detail,
            app_state=self.app_state,
            library_state=self.library_state,
            loader=_load_all_downloads,
            on_open_downloads=self._on_open_downloads,
            on_open_gestion=self._on_open_gestion,
            player_bar=getattr(self, "player_bar", None),
            is_imported_manifest=False,
        )
        self._show_playlist_detail()

    def _on_toggle_favorite_playlist(self, summary) -> None:
        from services import favorites_store

        marked = favorites_store.toggle_favorite_playlist(summary)
        notify(
            self._page_ref,
            t("library.notify.fav_added", name=summary.name) if marked else t("library.notify.fav_removed", name=summary.name),
        )

    def _on_import_card_to_library(self, summary) -> None:
        """Importa una playlist remota directamente a la Biblioteca local de Melomaniac."""
        self._save_remote_as_manifest(summary)

    def _on_send_card_to_gestion(self, summary) -> None:
        """Carga cualquier playlist/carpeta de Biblioteca directamente en Gestión."""
        if self._on_open_gestion is None:
            return
        local = summary.platform == LOCAL_LIBRARY_LABEL
        is_manifest = self._local_item_kind(summary) == "manifest"

        async def _load_and_send() -> None:
            tracks = []
            try:
                if is_manifest:
                    tracks = await asyncio.to_thread(self.library_state.read_manifest_tracks, summary.id)
                elif local:
                    tracks = await asyncio.to_thread(self.library_state.read_local_folder_tracks, summary.id)
                elif self.service is not None:
                    _, tracks = await self.library_state.fetch_playlist_detail(summary)
            except Exception as exc:  # noqa: BLE001
                notify(self._page_ref, t("library.notify.import_error", error=exc), kind="error")
                return
            if not tracks:
                notify(self._page_ref, t("playlist_detail.notify.no_tracks_for_playlist"), kind="warn")
                return
            plat = "" if (local or is_manifest) else str(summary.platform or "")
            try:
                self._on_open_gestion(summary.name, list(tracks), platform=plat)
            except TypeError:
                self._on_open_gestion(summary.name, list(tracks))

        spawn_task(_load_and_send())

    def _card_width(self) -> int:
        """Ancho fluido a 3 columnas en móvil (4+ en tablet) y 160 px en PC compensando escala (B1)."""
        from ui.components.widgets import ui_scale_factor
        from ui.mobile import is_compact

        if not is_compact(self._page_ref):
            return 160
        try:
            page_w = float(getattr(self._page_ref, "width", 0) or 0)
        except Exception:
            page_w = 0.0
        raw_w = page_w if page_w > 0 else 390.0
        scale_f = ui_scale_factor(page=self._page_ref) or 1.0
        eff_w = raw_w / max(0.5, float(scale_f))
        avail = max(300, int(eff_w) - 28)
        cols = 3 if raw_w < 540 else max(4, (avail + SPACE_3) // 160)
        return max(120, (avail - SPACE_3 * (cols - 1)) // cols)

    def _wrap_card(
        self,
        summary,
        state: LibraryLoadState,
        *,
        badge_text: str = "",
        badge_bgcolor: str = ACCENT_HALO,
        badge_border: str = ACCENT,
        subtitle_line2: str | None = None,
        on_save_manifest=None,
        on_remove_manifest=None,
        fav_keys: set[tuple[str, str]] | None = None,
        card_width: int | None = None,
        cache_scope: str = "grid",
    ) -> ft.Container:
        """Envuelve la tarjeta con ancho fluido en compacto (2 cols) o 160 px en PC."""
        from services import favorites_store

        resolved_w = card_width if card_width is not None else self._card_width()

        if fav_keys is not None:
            is_fav = (
                favorites_store.playlist_favorite_key(summary.platform, summary.id)
                in fav_keys
            )
        else:
            is_fav = favorites_store.is_favorite_playlist(summary.platform, summary.id)
        is_local_item = summary.platform == LOCAL_LIBRARY_LABEL
        is_manifest_item = self._local_item_kind(summary) == "manifest"
        can_add = is_manifest_item or self._can_edit_remote(summary)
        can_delete = self._can_remove_local_item(summary) if is_local_item else can_add and self.app_state is not None
        from ui.mobile import is_compact as _is_compact_card

        is_pinned = settings_store.is_library_item_pinned(summary.platform, summary.id)
        compact_footer = _is_compact_card(self._page_ref)
        custom_cover = settings_store.get_playlist_custom_cover(summary.platform, summary.id)
        cache_key = (cache_scope, str(summary.platform), str(summary.id))
        card_sig = (
            state,
            summary.name,
            tuple(summary.cover_urls or ()),
            summary.track_count,
            str(getattr(summary, "synced_at", "") or "")[:10],
            str(getattr(summary, "external_url", "") or ""),
            custom_cover,
            badge_text,
            badge_bgcolor,
            badge_border,
            subtitle_line2,
            is_fav,
            is_pinned,
            can_add,
            can_delete,
            on_save_manifest is not None,
            on_remove_manifest is not None,
            resolved_w,
            compact_footer,
        )
        cached_entry = self._card_cache.get(cache_key)
        if cached_entry is not None and cached_entry[0] == card_sig:
            return cached_entry[1]
        extra_card_actions = []
        if not is_local_item and self.service is not None:
            extra_card_actions = [
                ContextMenuAction(
                    t("nav.follow_playlist"), icon=PIcons.ARROWS_CLOCKWISE,
                    on_click=lambda s=summary: self._on_follow(s), visible=self._on_follow is not None,
                ),
                ContextMenuAction(
                    t("search.detail.save_to_library"),
                    icon=PIcons.BOOKS,
                    on_click=lambda s=summary: self._on_import_card_to_library(s),
                )
            ]

        def card_actions():
            if not can_set_profile_inclusion(summary):
                return extra_card_actions
            included = profile_weight(summary) > 0
            return [
                *extra_card_actions,
                ContextMenuAction(
                    t("library.profile.include"),
                    icon=PIcons.CHECK_CIRCLE if included else PIcons.CIRCLE,
                    on_click=lambda: toggle_profile_inclusion(summary),
                ),
            ]

        card = PlaylistCard(
            summary,
            state=state,
            on_tap=self._on_open_playlist,
            on_toggle_favorite=self._on_toggle_favorite_playlist,
            on_toggle_pin=self._on_toggle_pin_playlist,
            is_pinned=is_pinned,
            on_add_songs=(self._open_add_songs_dialog if can_add else None),
            on_load_in_gestion=(self._on_send_card_to_gestion if self._on_open_gestion is not None else None),
            on_remove=(self._confirm_delete_playlist if can_delete else None),
            is_favorite=is_fav,
            subtitle_line2=subtitle_line2,
            extra_actions=card_actions,
            card_width=resolved_w,
            compact_footer=compact_footer,
        )
        overlays: list[ft.Control] = []

        if badge_text:
            overlays.append(
                ft.Container(
                    content=ft.Text(
                        badge_text,
                        size=FS_META,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE_BOLD,
                    ),
                    bgcolor=badge_bgcolor,
                    border=ft.Border.all(0.8, badge_border),
                    padding=ft.Padding.symmetric(horizontal=6, vertical=2),
                    border_radius=RADIUS_SM,
                    left=14,
                    top=14,
                )
            )

        if on_save_manifest is not None:
            overlays.append(
                ft.Container(
                    content=app_icon_button(
                        PIcons.FLOPPY_DISK,
                        size=14,
                        width=26,
                        height=26,
                        bgcolor=BG_PANEL,
                        hover_bgcolor=BG_HOVER,
                        border=ft.Border.all(0.8, BORDER_MUTED),
                        hover_border=ft.Border.all(0.8, ACCENT),
                        border_radius=RADIUS_PILL,
                        icon_color=TEXT_MUTED,
                        hover_color_icon=ACCENT,
                        tooltip=t("library.card.import_tooltip"),
                        on_click=on_save_manifest,
                    ),
                    left=14,
                    top=14,
                )
            )

        if on_remove_manifest is not None:
            overlays.append(
                ft.Container(
                    content=app_icon_button(
                        PIcons.TRASH,
                        size=14,
                        width=26,
                        height=26,
                        bgcolor=BG_PANEL,
                        hover_bgcolor=BG_HOVER,
                        border=ft.Border.all(0.8, BORDER_MUTED),
                        hover_border=ft.Border.all(0.8, ERROR_COL),
                        border_radius=RADIUS_PILL,
                        icon_color=TEXT_MUTED,
                        hover_color_icon=ERROR_COL,
                        tooltip=t("library.card.remove_tooltip"),
                        on_click=on_remove_manifest,
                    ),
                    right=14,
                    top=14,
                )
            )

        content: ft.Control = ft.Stack(controls=[card, *overlays]) if overlays else card
        wrapped = ft.Container(
            width=resolved_w,
            alignment=ft.Alignment.TOP_LEFT,
            content=content,
        )
        if cache_key not in self._card_cache:
            while len(self._card_cache) >= 256:
                self._card_cache.pop(next(iter(self._card_cache)))
        self._card_cache[cache_key] = (card_sig, wrapped)
        return wrapped

    def _can_remove_local_item(self, summary) -> bool:
        kind = self._local_item_kind(summary)
        return kind in ("manifest", "downloaded") or (
            kind == "folder" and str(summary.id) in self._local_registered_folders
        )

    def _confirm_delete_playlist(self, summary, *, from_detail: bool = False) -> None:
        """Confirma y elimina una playlist local o remota (E3)."""
        from ui.components.widgets import app_dialog, close_dialog, dialog_action, show_dialog

        is_local = summary.platform == LOCAL_LIBRARY_LABEL
        is_manifest = self._local_item_kind(summary) == "manifest"
        dlg_ref: list[ft.AlertDialog | None] = [None]

        def _cancel(_e=None) -> None:
            close_dialog(self._page_ref, dlg_ref[0])

        def _confirm(_e=None) -> None:
            close_dialog(self._page_ref, dlg_ref[0])
            if is_manifest:
                removed = self._remove_manifest(summary)
                if from_detail and removed:
                    self._on_back_from_detail()
                return
            if is_local:
                kind = self._local_item_kind(summary)
                removed = False
                if kind == "downloaded":
                    removed = self.library_state.remove_downloaded_playlist(summary.id)
                elif kind == "folder" and self._can_remove_local_item(summary):
                    removed = self.library_state.remove_local_folder(summary.id)
                if not removed:
                    notify(self._page_ref, t("library.delete.error", name=summary.name,
                                             error=t("library.notify.manifest_remove_error")), kind="error")
                    return
                if from_detail:
                    self._on_back_from_detail()
                else:
                    self._refresh()
                notify(self._page_ref, t("library.delete.success", name=summary.name))
                return

            async def _delete_remote() -> None:
                if self.app_state is None or not hasattr(self.app_state, "delete_remote_playlist"):
                    return
                if not self._can_edit_remote(summary):
                    notify(self._page_ref, t("library.notify.verify_account"), kind="warn")
                    return
                ok, msg = await self.app_state.delete_remote_playlist(summary.platform, summary.id)
                if ok:
                    snap = self.library_state.get_snapshot(summary.platform)
                    if snap is not None and isinstance(getattr(snap, "items", None), list):
                        snap.items = [it for it in snap.items if str(it.id) != str(summary.id)]
                    if from_detail:
                        self._on_back_from_detail()
                    else:
                        self._refresh()
                    notify(self._page_ref, t("library.delete.success", name=summary.name))
                else:
                    notify(
                        self._page_ref,
                        t("library.delete.error", name=summary.name, error=msg or "error"),
                        kind="error",
                    )

            try:
                self._page_ref.run_task(_delete_remote)
            except Exception:
                try:
                    asyncio.get_running_loop().create_task(_delete_remote())
                except RuntimeError:
                    pass

        dlg = app_dialog(
            t("library.delete.confirm_title"),
            app_text(
                t("library.delete.confirm_body", name=summary.name, platform=summary.platform),
                size=FS_SM,
                color=TEXT_PRIMARY,
            ),
            [
                dialog_action(t("dialogs.common.cancel"), _cancel, kind="muted"),
                dialog_action(t("library.delete.confirm_btn"), _confirm, kind="danger", icon=PIcons.TRASH),
            ],
            width=420,
            icon=PIcons.TRASH,
            page=self._page_ref,
        )
        dlg_ref[0] = dlg
        show_dialog(self._page_ref, dlg)

    def _open_add_songs_dialog(self, summary) -> None:
        """Abre búsqueda rápida para añadir canciones directamente a ``summary`` (E3)."""
        from types import SimpleNamespace
        from core.models import Track
        from engine.local_manifests import append_tracks_to_manifest
        from ui.components.widgets import app_dialog, close_dialog, dialog_action, show_dialog
        from ui.dialogs.recovery_panel import AlternativeSearchPanel, RecoveryCandidate
        from ui.dialogs.transfer_helpers import add_tracks_to_existing_destination

        is_manifest = self._local_item_kind(summary) == "manifest"
        search_platform = "YouTube Music" if is_manifest else summary.platform
        dlg_ref: list[ft.AlertDialog | None] = [None]

        async def _search(query: str) -> list[Track]:
            if self.app_state is None:
                return []
            if hasattr(self.app_state, "search_candidates"):
                return list(await self.app_state.search_candidates(search_platform, query, 8) or [])
            return []

        async def _add(cand: RecoveryCandidate) -> None:
            if is_manifest:
                updated, added = await asyncio.to_thread(append_tracks_to_manifest, summary.id, [cand.track])
                if updated is not None and added > 0:
                    if hasattr(self.library_state, "notify"):
                        self.library_state.notify()
                    notify(self._page_ref, t("dialogs.add_to_playlist.local_added.one", n=added, playlist=summary.name))
                else:
                    notify(self._page_ref, t("dialogs.add_to_playlist.already_in_playlist", playlist=summary.name))
                return
            if not self._can_edit_remote(summary):
                notify(self._page_ref, t("library.notify.verify_account"), kind="warn")
                return
            host = SimpleNamespace(
                state=self.app_state,
                page=self._page_ref,
                _snack=lambda msg, error=False: notify(self._page_ref, msg, kind="error" if error else "info"),
            )
            added = await add_tracks_to_existing_destination(
                host, summary.platform, summary.id, summary.name, [cand.track]
            )
            if added > 0 and hasattr(self.library_state, "notify"):
                try:
                    meta, _ = await self.library_state.fetch_playlist_detail(summary, refresh=True)
                    if meta.from_stale_cache:
                        notify(self._page_ref, t("library.notify.saved_stale"), kind="warn")
                except Exception:
                    # La escritura ya se confirmó. No ofrecer repetirla si falla la lectura.
                    notify(self._page_ref, t("library.notify.saved_stale"), kind="warn")
                self.library_state.notify()

        panel = AlternativeSearchPanel(
            self._page_ref,
            Track(id="", name=summary.name, artist=summary.platform, album="", duration="", img_url="", platform=search_platform),
            search_fn=_search,
            on_select=_add,
            initial_query="",
            action_label=t("dialogs.add_to_playlist.add_btn"),
            action_icon=PIcons.PLUS,
        )

        def _close(_e=None) -> None:
            panel.close()
            close_dialog(self._page_ref, dlg_ref[0])

        dlg = app_dialog(
            t("components.playlist_card.action_add_songs"),
            panel,
            [dialog_action(t("dialogs.common.close"), _close, kind="muted")],
            width=560,
            icon=PIcons.PLUS,
            scrollable=True,
            page=self._page_ref,
        )
        dlg.on_dismiss = lambda _e: panel.close()
        dlg_ref[0] = dlg
        show_dialog(self._page_ref, dlg)

    def _remove_manifest(self, summary) -> bool:
        """Elimina un manifiesto local importado desde la vista Local."""
        if not hasattr(self.library_state, "remove_local_manifest"):
            return False
        removed = self.library_state.remove_local_manifest(summary.id)
        if removed:
            if self._detail is None:
                self._refresh()
            try:
                notify(self._page_ref, t("library.notify.manifest_removed", name=summary.name))
            except Exception:
                pass
        else:
            try:
                notify(self._page_ref, t("library.notify.manifest_remove_error"), kind="error")
            except Exception:
                pass

        return removed

    def _save_remote_as_manifest(self, summary) -> None:
        """Guarda una playlist remota como manifiesto local sin descargar audio."""
        if not hasattr(self.library_state, "import_summary_as_manifest"):
            return
        if self.service is None:
            notify(self._page_ref, t("library.notify.service_unavailable_import"), kind="error")
            return

        async def _do_save() -> None:
            try:
                manifest = await self.library_state.import_summary_as_manifest(summary)
            except Exception as exc:  # noqa: BLE001
                notify(self._page_ref, t("library.notify.import_error", error=exc), kind="error")
                return
            notify(
                self._page_ref,
                tn(
                    "library.notify.saved_manifest_one",
                    "library.notify.saved_manifest_other",
                    len(manifest.tracks),
                    name=manifest.name,
                ),
            )

        try:
            self._page_ref.run_task(_do_save)
        except Exception:
            spawn_task(_do_save())

    def _open_import_dialog(self) -> None:
        """Abre diálogo para importar una playlist remota como manifiesto local."""
        entries_by_plat: dict[str, list[tuple[str, object]]] = {}
        cached_by_key: dict[str, object] = {}
        for plat in PLATFORM_ORDER:
            snap = self.library_state.get_snapshot(plat)
            plat_entries: list[tuple[str, object]] = []
            for summ in snap.items:
                key = f"{plat}::{summ.id}"
                plat_entries.append((key, summ))
                cached_by_key[key] = summ
            if plat_entries:
                entries_by_plat[plat] = plat_entries

        default_plat = (
            self._platform
            if getattr(self, "_platform", None) in PLATFORM_ORDER
            else (PLATFORM_ORDER[0] if PLATFORM_ORDER else "Spotify")
        )
        platform_dd = organize_dropdown(
            [(p, p) for p in PLATFORM_ORDER],
            value=default_plat,
            label=t("library.import_dialog.platform_label"),
            width=380,
        )
        url_input = app_text_field(
            label=t("library.import_dialog.url_label"),
            hint_text=t("library.import_dialog.url_hint"),
            autofocus=True,
        )
        owner_input = app_text_field(
            label=t("library.import_dialog.owner_label"),
            hint_text=t("library.import_dialog.owner_hint"),
        )
        status_txt = app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT)

        selected_summary: dict[str, object | None] = {"item": None}

        def _options_for_platform(plat: str) -> list[tuple[str, str]]:
            plat_items = entries_by_plat.get(plat, [])
            return [("", t("library.import_dialog.manual_option"))] + [
                (key, s.name) for key, s in plat_items
            ]

        has_any_cached = bool(cached_by_key)
        cached_dd = organize_dropdown(
            _options_for_platform(default_plat),
            value="",
            label=t("library.import_dialog.cached_label"),
            width=380,
        )
        cached_dd.visible = has_any_cached

        def _sync_cached_for_platform(plat: str, *, clear_pick: bool = True) -> None:
            if not has_any_cached:
                return
            plat_opts = _options_for_platform(plat)
            cached_dd.options = [
                ft.dropdown.Option(key=k, text=lbl) for k, lbl in plat_opts
            ]
            cached_dd.visible = len(plat_opts) > 1
            if clear_pick:
                cached_dd.value = ""
                selected_summary["item"] = None
            try:
                cached_dd.update()
            except Exception:
                pass

        def _on_platform_change(e) -> None:
            plat = str(getattr(e.control, "value", "") or default_plat)
            _sync_cached_for_platform(plat, clear_pick=True)

        def _on_pick_cached(e) -> None:
            chosen = cached_by_key.get(str(e.control.value or ""))
            selected_summary["item"] = chosen
            if chosen is None:
                return
            url_input.value = chosen.external_url or chosen.id
            try:
                url_input.update()
            except Exception:
                pass

        def _on_url_change(_e) -> None:
            selected_summary["item"] = None
            detected = detect_platform_from_url(url_input.value or "")
            if detected and detected in PLATFORM_ORDER and platform_dd.value != detected:
                platform_dd.value = detected
                try:
                    platform_dd.update()
                except Exception:
                    pass
                _sync_cached_for_platform(detected, clear_pick=True)

        platform_dd.on_select = _on_platform_change
        cached_dd.on_select = _on_pick_cached
        url_input.on_change = _on_url_change

        controls: list[ft.Control] = [platform_dd]
        if has_any_cached:
            controls.append(cached_dd)
        controls.extend([url_input, owner_input, status_txt])
        dlg_body = ft.Column(controls=controls, spacing=SPACE_3, tight=True)

        dlg: ft.AlertDialog | None = None
        busy = False

        def _close(_e=None) -> None:
            close_dialog(self._page_ref, dlg)

        def _on_submit(_e=None) -> None:
            nonlocal busy
            if busy:
                return
            raw_id = (url_input.value or "").strip()
            plat = str(platform_dd.value or default_plat)
            owner = (owner_input.value or "").strip()
            if not raw_id:
                status_txt.value = t("library.import_dialog.error_empty_id")
                status_txt.color = ERROR_COL
                try:
                    status_txt.update()
                except Exception:
                    pass
                return
            if self.service is None:
                status_txt.value = t("library.import_dialog.error_no_service")
                status_txt.color = ERROR_COL
                try:
                    status_txt.update()
                except Exception:
                    pass
                return

            busy = True
            import_btn.disabled = True
            status_txt.value = t("library.import_dialog.importing")
            status_txt.color = TEXT_MUTED
            try:
                import_btn.update()
                status_txt.update()
            except Exception:
                pass

            async def _run_import() -> None:
                nonlocal busy
                chosen = selected_summary["item"]
                try:
                    manifest = await self.library_state.import_playlist_manifest(
                        plat,
                        raw_id,
                        owner=owner,
                        name=str(getattr(chosen, "name", "") or "") if chosen is not None else "",
                        cover_urls=list(getattr(chosen, "cover_urls", None) or []) if chosen is not None else None,
                        external_url=str(getattr(chosen, "external_url", "") or "") if chosen is not None else "",
                    )
                except Exception as exc:  # noqa: BLE001
                    busy = False
                    import_btn.disabled = False
                    status_txt.value = t("library.import_dialog.error_import", error=exc)
                    status_txt.color = ERROR_COL
                    try:
                        import_btn.update()
                        status_txt.update()
                    except Exception:
                        pass
                    return
                close_dialog(self._page_ref, dlg)
                notify(
                    self._page_ref,
                    tn(
                        "library.notify.imported_manifest_one",
                        "library.notify.imported_manifest_other",
                        len(manifest.tracks),
                        name=manifest.name,
                    ),
                )

            try:
                self._page_ref.run_task(_run_import)
            except Exception:
                spawn_task(_run_import())

        cancel_btn = dialog_action(t("library.import_dialog.cancel"), _close, kind="muted", icon=PIcons.X)
        import_btn = dialog_action(t("library.import_dialog.confirm"), _on_submit, kind="primary", icon=PIcons.FLOPPY_DISK)
        dlg = app_dialog(
            t("library.import_dialog.title"),
            dlg_body,
            [cancel_btn, import_btn],
            width=400,
            icon=PIcons.PLAYLIST,
        )
        show_dialog(self._page_ref, dlg)

    def refresh(self, *, update: bool = True) -> None:
        """Refresca la vista al volver desde el rail sin pisar detalles abiertos."""
        self._local_dirty = True
        self._refresh(update=update)

    def _invalidate_local(self) -> None:
        self._local_dirty = True
        self._catalog_dirty = True
        if self.visible and self._platform in CATALOG_TAB_KIND and self._detail is None:
            self._request_catalog(force=True)
            return
        if self.visible and self._platform == LOCAL_LIBRARY_LABEL and self._detail is None:
            # Conservar las tarjetas hasta que la lectura confirme cambios locales.
            self._request_local_sections()
            return
        self._refresh()

    def _request_local_sections(self) -> None:
        if not self._local_dirty or self._local_loading:
            return
        self._local_loading = True
        self._local_dirty = False
        previous = self._local_sections, self._local_registered_folders

        def collect():
            lib = self.library_state
            if hasattr(lib, "local_folder_summaries"):
                sections = (lib.local_folder_summaries(), lib.downloaded_playlist_summaries(),
                            lib.imported_manifest_summaries())
            else:
                sections = (lib.local_summaries(), [], [])
            registered = set(getattr(lib, "local_folders", ()) or ())
            if (sections, registered) == previous:
                return None
            folders, downloads, manifests = sections
            kinds = {item.id: "downloaded" for item in downloads}
            kinds.update((item.id, "folder") for item in folders)
            kinds.update((item.id, "manifest") for item in manifests)
            return sections, registered, kinds

        async def load():
            try:
                result = await asyncio.to_thread(collect)
            except Exception:
                self._local_dirty = True
                return
            finally:
                self._local_loading = False
            if self._local_dirty:
                self._request_local_sections()
            elif result is not None:
                self._local_sections, self._local_registered_folders, self._local_kinds = result
                self._refresh()

        try:
            self._page_ref.run_task(load)
        except RuntimeError:
            self._local_loading = False
            self._local_dirty = True

    def _local_item_kind(self, summary) -> str:
        if summary.platform != LOCAL_LIBRARY_LABEL:
            return ""
        return self._local_kinds.get(summary.id, "")

    def _refresh(self, *, update: bool = True) -> None:
        if self.visible is False:
            self._lib_dirty = True
            return
        self._lib_dirty = False
        self._request_local_sections()
        if self._detail is not None:
            return
        self._render_grid()
        if update:
            safe_update(self)

    def _render_grid(self) -> None:
        stored_sort = _sort_mode_from_settings()
        if stored_sort != self._sort_mode:
            self._sort_mode = stored_sort
            self._sync_filter_btn_label()
        # rebuild grid for selected platform
        plat = self._platform or HOME_TAB_KEY
        if getattr(self, "_edit_home_menu_btn", None) is not None:
            self._edit_home_menu_btn.visible = plat == HOME_TAB_KEY
        if getattr(self, "_catalog_pane", None) is not None and plat not in CATALOG_TAB_KIND:
            self._catalog_pane.visible = False
        if plat == HOME_TAB_KEY:
            self._refresh_home()
            return
        self._last_home_sig = None
        if plat == ALL_PLAYLISTS_TAB_KEY:
            self._refresh_all_playlists()
            return
        if plat in CATALOG_TAB_KIND:
            self._refresh_catalog(plat)
            return
        self._lib_bar.visible = True
        if plat == LOCAL_LIBRARY_LABEL:
            self._refresh_local()
            return
        self._rebuild_platform_selector()
        self._add_folder_btn.visible = False
        self._import_manifest_btn.visible = False
        self._local_seg.visible = False
        self._local_legend.visible = False
        for btn in self._filter_chip_btns.values():
            btn.visible = True
        if "today" in self._filter_chip_btns:
            self._filter_chip_btns["today"].visible = True
        self._empty_title.value = t("library.empty.title")
        self._empty_sub.value = t("library.empty.subtitle")
        snap = self.library_state.get_snapshot(plat)
        state = snap.state
        # status
        if state == LibraryLoadState.LOADING:
            self._loading_bar.value = None
            self._loading_bar.visible = True
            self._status_text.value = t("library.status.syncing")
        elif state == LibraryLoadState.STALE:
            self._loading_bar.value = 0
            self._loading_bar.visible = False
            self._status_text.value = (
                t("library.status.stale_error", error=snap.error[:80])
                if snap.error
                else t("library.status.stale")
            )
        elif state == LibraryLoadState.ERROR:
            self._loading_bar.value = 0
            self._loading_bar.visible = False
            self._status_text.value = snap.error[:120] if snap.error else t("library.status.error")
        elif state == LibraryLoadState.READY:
            self._loading_bar.value = 0
            self._loading_bar.visible = False
            count_txt = tn("library.status.playlists_one", "library.status.playlists_other", len(snap.items))
            self._status_text.value = f"{count_txt} · {snap.synced_at[:10] if snap.synced_at else ''}"
        else:
            self._loading_bar.value = 0
            self._loading_bar.visible = False
            self._status_text.value = ""
        if getattr(self, "_status_row", None) is not None:
            self._status_row.visible = bool(str(self._status_text.value or "").strip())

        filtered = self._filter_and_sort_items(snap.items, is_local=False)
        self._result_count_text.value = tn(
            "library.results.one", "library.results.other", len(filtered)
        )
        from services import favorites_store

        fav_keys = favorites_store.favorite_playlist_keys()
        can_save = hasattr(self.library_state, "import_summary_as_manifest")
        self._grid_row.controls = [
            self._wrap_card(
                summ,
                state,
                subtitle_line2="",
                on_save_manifest=(lambda _e, s=summ: self._save_remote_as_manifest(s)) if can_save else None,
                fav_keys=fav_keys,
            )
            for summ in filtered
        ]

        sections: list[ft.Control] = []
        if (
            self._recent_opened_ids
            and not self._search_query.strip()
            and not self._active_filters
            and self._sort_mode == 0
        ):
            by_id = {(s.platform, s.id): s for s in snap.items}
            recents = [by_id[k] for k in self._recent_opened_ids if k in by_id]
            if recents:
                sections.append(section_label(t("library.section.recents")))
                sections.append(
                    ft.Row(
                        controls=[
                            self._wrap_card(
                                summ,
                                state,
                                subtitle_line2="",
                                on_save_manifest=(lambda _e, s=summ: self._save_remote_as_manifest(s)) if can_save else None,
                                fav_keys=fav_keys,
                                card_width=160,
                                cache_scope="remote_recent",
                            )
                            for summ in recents
                        ],
                        scroll=ft.ScrollMode.AUTO,
                        spacing=SPACE_3,
                    )
                )
                sections.append(section_label(t("library.section.all_playlists")))
        sections.append(self._grid_row)
        self._grid.controls = sections

        has_source_items = bool(snap.items)
        show_empty = not has_source_items and state != LibraryLoadState.LOADING
        show_filter_empty = has_source_items and not filtered and state != LibraryLoadState.LOADING
        self._grid.visible = not show_empty and not show_filter_empty
        self._empty.visible = show_empty
        self._filter_empty.visible = show_filter_empty

    def _all_known_summaries_by_key(self) -> dict[tuple[str, str], object]:
        by_key: dict[tuple[str, str], object] = {}
        for p in self._visible_sources():
            if p == LOCAL_LIBRARY_LABEL:
                items = [s for section in self._local_sections for s in section]
            else:
                get_pl = getattr(self.library_state, "get_playlists", None)
                if callable(get_pl):
                    items = list(get_pl(p) or [])
                elif hasattr(self.library_state, "get_snapshot"):
                    snap = self.library_state.get_snapshot(p)
                    items = list(getattr(snap, "items", None) or [])
                else:
                    items = []
            for s in items:
                by_key[(s.platform, s.id)] = s
        return by_key

    def _refresh_home(self) -> None:
        """Vista Inicio de Biblioteca: Fijados + Accesos rápidos + Recientes globales (Bloque E)."""
        from core.library_models import PlaylistSummary
        from services import favorites_store

        self._rebuild_platform_selector()
        self._lib_bar.visible = False
        self._local_legend.visible = False
        self._loading_bar.value = 0
        self._loading_bar.visible = False
        self._empty.visible = False
        self._filter_empty.visible = False
        self._grid.visible = True

        all_by_key = self._all_known_summaries_by_key()
        fav_keys = favorites_store.favorite_playlist_keys()
        fav_tracks_count = favorites_store.favorite_track_count()
        sources = self._visible_sources()
        total_playlists = sum(self._platform_count(p) for p in sources if p != LOCAL_LIBRARY_LABEL)
        local_count = self._platform_count(LOCAL_LIBRARY_LABEL)

        sections: list[ft.Control] = []

        # 1. Fijados (grilla 3 columnas, máx. 6)
        pinned_raw = settings_store.get_pinned_library_items()
        pinned_summaries: list[PlaylistSummary] = []
        for entry in pinned_raw:
            key = (entry["platform"], entry["id"])
            found = all_by_key.get(key)
            if found is not None:
                pinned_summaries.append(found)
            else:
                pinned_summaries.append(
                    PlaylistSummary(
                        platform=entry["platform"],
                        id=entry["id"],
                        name=entry["name"] or entry["id"],
                        cover_urls=[entry["cover_url"]] if entry.get("cover_url") else [],
                        track_count=None,
                    )
                )
        if pinned_summaries:
            pinned_items = pinned_summaries[:6]
        else:
            pinned_items = []

        # 2. Accesos rápidos (estilo filas limpias con separadores, sin mezclar canciones y playlists)
        def _access_row(glyph: str, label: str, count: int | None, on_click, *, divider: bool = True) -> ft.Container:
            row_ctrls: list[ft.Control] = [
                app_icon(glyph, size=18, color=ACCENT),
                app_text(label, size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE, expand=True),
            ]
            if count is not None and count > 0:
                row_ctrls.append(
                    app_text(str(count), size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
                )
            row_ctrls.append(app_icon(PIcons.CARET_RIGHT, size=15, color=TEXT_MUTED))
            return ft.Container(
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2 + 3),
                border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_MUTED)) if divider else None,
                ink=True,
                on_click=lambda _e: on_click(),
                content=ft.Row(
                    controls=row_ctrls,
                    spacing=SPACE_3,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )

        cat = self._catalog
        menu_cfg = settings_store.get_library_home_menu()
        item_handlers: dict[str, tuple[int | None, Any]] = {
            "playlists": (
                total_playlists if total_playlists > 0 else local_count,
                lambda: self._on_platform_select(ALL_PLAYLISTS_TAB_KEY),
            ),
            "artists": (
                len(cat.artists) if cat is not None else None,
                lambda: self._on_platform_select(ARTISTS_TAB_KEY),
            ),
            "albums": (
                len(cat.albums) if cat is not None else None,
                lambda: self._on_platform_select(ALBUMS_TAB_KEY),
            ),
            "genres": (
                len(cat.genres) if cat is not None else None,
                lambda: self._on_platform_select(GENRES_TAB_KEY),
            ),
            "years": (
                len(cat.years) if cat is not None else None,
                lambda: self._on_platform_select(YEARS_TAB_KEY),
            ),
            "favorite_songs": (fav_tracks_count, self._open_favorite_tracks),
            "downloads": (None, self._open_all_downloaded_tracks),
            "local": (local_count, lambda: self._on_platform_select(LOCAL_LIBRARY_LABEL)),
        }

        for sec_key, sec_i18n in HOME_MENU_SECTION_ORDER:
            sec_visible = [
                it["id"] for it in menu_cfg
                if it.get("visible", True)
                and HOME_MENU_ITEMS_META.get(it["id"], ("", "", "catalog"))[2] == sec_key
                and it["id"] in item_handlers
            ]
            if not sec_visible:
                continue
            rows_ctrl: list[ft.Control] = []
            for idx_r, item_id in enumerate(sec_visible):
                glyph, lbl_i18n, _ = HOME_MENU_ITEMS_META[item_id]
                count_val, handler = item_handlers[item_id]
                rows_ctrl.append(
                    _access_row(
                        glyph,
                        t(lbl_i18n),
                        count_val,
                        handler,
                        divider=idx_r < len(sec_visible) - 1,
                    )
                )
            sections.append(section_label(t(sec_i18n)))
            sections.append(
                apply_paper_relief(
                    ft.Container(
                        bgcolor=BG_SURFACE,
                        border_radius=RADIUS_SM,
                        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                        content=ft.Column(controls=rows_ctrl, spacing=SPACE_0, tight=True),
                    ),
                    layers=1,
                    lift=PAPER_LIFT_SM,
                    border_color=BORDER_MUTED,
                    canto_color=BORDER_LIGHT,
                )
            )

        # 3. Recientes globales (últimas playlists abiertas o sincronizadas en todas las plataformas)
        recent_items: list[PlaylistSummary] = []
        seen_rec: set[tuple[str, str]] = set()
        for entry in settings_store.get_recent_playlists():
            k = (str(entry.get("platform") or ""), str(entry.get("id") or ""))
            s = all_by_key.get(k)
            if s is not None and k not in seen_rec:
                seen_rec.add(k)
                recent_items.append(s)
            if len(recent_items) >= 6:
                break
        if len(recent_items) < 6:
            fallback_all = sorted(
                all_by_key.values(),
                key=lambda s: str(getattr(s, "synced_at", "") or ""),
                reverse=True,
            )
            for s in fallback_all:
                k = (s.platform, s.id)
                if k not in seen_rec:
                    seen_rec.add(k)
                    recent_items.append(s)
                if len(recent_items) >= 6:
                    break
        home_sig = (
            tuple(
                (
                    s.platform,
                    s.id,
                    s.name,
                    tuple(s.cover_urls or ()),
                    s.track_count,
                    settings_store.get_playlist_custom_cover(s.platform, s.id),
                    favorites_store.playlist_favorite_key(s.platform, s.id) in fav_keys,
                    settings_store.is_library_item_pinned(s.platform, s.id),
                )
                for s in pinned_items
            ),
            total_playlists if total_playlists > 0 else local_count,
            fav_tracks_count,
            local_count,
            tuple((it["id"], bool(it.get("visible", True))) for it in menu_cfg),
            (
                (len(cat.artists), len(cat.albums), len(cat.genres), len(cat.years))
                if cat is not None
                else None
            ),
            tuple(
                (
                    s.platform,
                    s.id,
                    s.name,
                    tuple(s.cover_urls or ()),
                    s.track_count,
                    settings_store.get_playlist_custom_cover(s.platform, s.id),
                    favorites_store.playlist_favorite_key(s.platform, s.id) in fav_keys,
                    settings_store.is_library_item_pinned(s.platform, s.id),
                )
                for s in recent_items
            ),
            self._card_width(),
        )
        if home_sig == self._last_home_sig and self._grid.controls:
            return
        self._last_home_sig = home_sig

        if pinned_items:
            sections.insert(0, ft.Row(
                controls=[
                    self._wrap_card(
                        summ,
                        LibraryLoadState.READY,
                        subtitle_line2="",
                        fav_keys=fav_keys,
                        cache_scope="home_pinned",
                    )
                    for summ in pinned_items
                ],
                wrap=True,
                spacing=SPACE_3,
                run_spacing=SPACE_3,
            ))
            sections.insert(0, section_label(t("library.home.pinned")))

        if recent_items:
            sections.append(section_label(t("library.section.recents")))
            sections.append(
                ft.Row(
                    controls=[
                        self._wrap_card(
                            summ,
                            LibraryLoadState.READY,
                            subtitle_line2="",
                            fav_keys=fav_keys,
                            cache_scope="home_recent",
                        )
                        for summ in recent_items
                    ],
                    wrap=True,
                    spacing=SPACE_3,
                    run_spacing=SPACE_3,
                )
            )

        self._grid.controls = sections

    def _refresh_all_playlists(self) -> None:
        """Subvista unificada de Playlists: combina las 3 plataformas (y manifiestos locales)."""
        from services import favorites_store

        self._rebuild_platform_selector()
        self._lib_bar.visible = True
        self._add_folder_btn.visible = False
        self._import_manifest_btn.visible = False
        self._local_seg.visible = False
        self._local_legend.visible = False
        self._loading_bar.value = 0
        self._loading_bar.visible = False
        if "today" in self._filter_chip_btns:
            self._filter_chip_btns["today"].visible = True

        all_items = []
        seen_keys: set[tuple[str, str]] = set()
        for plat in self._visible_sources():
            if plat == LOCAL_LIBRARY_LABEL:
                extra = self._local_sections[1] + self._local_sections[2]
            else:
                get_pl = getattr(self.library_state, "get_playlists", None)
                if callable(get_pl):
                    extra = list(get_pl(plat) or [])
                elif hasattr(self.library_state, "get_snapshot"):
                    snap = self.library_state.get_snapshot(plat)
                    extra = list(getattr(snap, "items", None) or [])
                else:
                    extra = []
            for s in extra:
                k = (s.platform, s.id)
                if k not in seen_keys:
                    seen_keys.add(k)
                    all_items.append(s)

        filtered = self._filter_and_sort_items(all_items, is_local=False)
        self._result_count_text.value = tn("library.results.one", "library.results.other", len(filtered))
        fav_keys = favorites_store.favorite_playlist_keys()
        can_save = hasattr(self.library_state, "import_summary_as_manifest")

        back_header = ft.Row(
            controls=[
                app_icon_button(
                    PIcons.ARROW_LEFT,
                    size=18,
                    icon_color=TEXT_PRIMARY,
                    tooltip=t("library.home.tab"),
                    on_click=lambda _e: self._on_platform_select(HOME_TAB_KEY),
                    width=34,
                    height=34,
                ),
                app_text(
                    t("library.home.playlists"),
                    size=16,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE_BOLD,
                    expand=True,
                ),
                app_text(
                    str(len(filtered)),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=mono_family("regular"),
                ),
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._grid_row.controls = [
            self._wrap_card(
                summ,
                LibraryLoadState.READY,
                subtitle_line2=_short_label(summ.platform),
                on_save_manifest=(
                    (lambda _e, s=summ: self._save_remote_as_manifest(s))
                    if (can_save and summ.platform != LOCAL_LIBRARY_LABEL)
                    else None
                ),
                fav_keys=fav_keys,
                cache_scope="all_playlists",
            )
            for summ in filtered
        ]
        self._grid.controls = [back_header, self._grid_row]
        has_any = bool(all_items)
        show_empty = not has_any
        show_filter_empty = has_any and not filtered
        self._empty_title.value = t("library.empty.title")
        self._empty_sub.value = t("library.empty.subtitle")
        self._grid.visible = not show_empty and not show_filter_empty
        self._empty.visible = show_empty
        self._filter_empty.visible = show_filter_empty

    def _request_catalog(self, *, force: bool = False) -> None:
        if self._catalog_loading:
            return
        if not force and not self._catalog_dirty and self._catalog is not None:
            return
        self._catalog_loading = True

        async def _load() -> None:
            from core.library_catalog import load_library_catalog

            try:
                catalog = await asyncio.to_thread(load_library_catalog)
            except Exception:
                catalog = None
            finally:
                self._catalog_loading = False
            if catalog is not None:
                self._catalog = catalog
                self._catalog_dirty = False
            if self.visible and self._detail is None and (
                self._platform in CATALOG_TAB_KIND or self._platform == HOME_TAB_KEY
            ):
                self._refresh()

        spawn_task(_load())

    def _set_catalog_sort(self, tab_key: str, mode: str) -> None:
        self._catalog_sort[tab_key] = mode
        if self._platform == tab_key:
            self._refresh()

    def _open_catalog_group(self, group) -> None:
        summary, loader = make_catalog_summary_and_loader(group)
        self._detail = PlaylistDetailView(
            self._page_ref,
            summary,
            self.service,
            on_back=self._on_back_from_detail,
            app_state=self.app_state,
            library_state=self.library_state,
            loader=loader,
            on_open_downloads=self._on_open_downloads,
            on_open_gestion=self._on_open_gestion,
            player_bar=getattr(self, "player_bar", None),
            is_imported_manifest=True,
        )
        self._show_playlist_detail()

    def _refresh_catalog(self, tab_key: str) -> None:
        """Vista agrupada de Biblioteca (Artistas, Álbumes, Géneros o Años) con orden alfabético."""
        from core.library_catalog import filter_catalog_groups

        self._rebuild_platform_selector()
        self._lib_bar.visible = True
        self._add_folder_btn.visible = False
        self._import_manifest_btn.visible = False
        self._local_seg.visible = False
        self._local_legend.visible = False
        for btn in self._filter_chip_btns.values():
            btn.visible = False

        kind = CATALOG_TAB_KIND[tab_key]
        sort_mode = self._catalog_sort.get(tab_key) or default_sort_for_kind(kind)

        if self._catalog is None or self._catalog_dirty:
            self._loading_bar.value = None
            self._loading_bar.visible = True
            self._status_text.value = t("library.catalog.loading")
            if getattr(self, "_status_row", None) is not None:
                self._status_row.visible = True
            self._request_catalog()
            if self._catalog is None:
                self._catalog_list.controls = []
                self._catalog_stack.controls = [self._catalog_list]
                self._catalog_pane.controls = [
                    build_catalog_header(
                        tab_key,
                        0,
                        sort_mode=sort_mode,
                        on_back=lambda: self._on_platform_select(HOME_TAB_KEY),
                        on_sort_change=lambda m, k=tab_key: self._set_catalog_sort(k, m),
                    ),
                    self._catalog_stack,
                ]
                self._grid.visible = False
                self._catalog_pane.visible = True
                self._empty.visible = False
                self._filter_empty.visible = False
                return
        else:
            self._loading_bar.value = 0
            self._loading_bar.visible = False
            self._status_text.value = ""
            if getattr(self, "_status_row", None) is not None:
                self._status_row.visible = False

        from ui.mobile import is_compact

        all_groups = self._catalog.for_kind(kind)
        filtered = filter_catalog_groups(all_groups, self._search_query, sort_mode=sort_mode)
        self._result_count_text.value = tn("library.results.one", "library.results.other", len(filtered))

        header = build_catalog_header(
            tab_key,
            len(filtered),
            sort_mode=sort_mode,
            on_back=lambda: self._on_platform_select(HOME_TAB_KEY),
            on_sort_change=lambda m, k=tab_key: self._set_catalog_sort(k, m),
        )

        self._catalog_gen += 1
        gen = self._catalog_gen
        pending_artists: list[tuple[str, ft.Container]] = []
        cols, art_box = compute_catalog_layout(self._page_ref)
        use_letter_headers = kind in ("artists", "albums", "genres") and sort_mode in ("alpha_asc", "alpha_desc")
        rows_ctrl, letters, section_offsets = build_catalog_sectioned_rows(
            filtered,
            cols=cols,
            art_box=art_box,
            use_letter_headers=use_letter_headers,
            on_open=self._open_catalog_group,
            pending_artist_slots=pending_artists if kind == "artists" else None,
        )
        show_scrubber = use_letter_headers and len(letters) >= 2
        compact = is_compact(self._page_ref)
        self._catalog_list.padding = ft.Padding.only(right=(34 if compact else 30) if show_scrubber else 0)
        self._catalog_list.controls = rows_ctrl

        stack_controls: list[ft.Control] = [self._catalog_list]
        if show_scrubber:
            strip, bubble = build_alphabet_scrubber(
                self._page_ref,
                self._catalog_list,
                letters,
                section_offsets,
                haptic_enabled=compact,
            )
            stack_controls.extend([strip, bubble])
        self._catalog_stack.controls = stack_controls
        self._catalog_pane.controls = [header, self._catalog_stack]

        has_any = bool(all_groups)
        show_empty = not has_any
        show_filter_empty = has_any and not filtered
        self._empty_title.value = t("library.catalog.empty_title")
        self._empty_sub.value = t("library.catalog.empty_subtitle")
        self._grid.visible = False
        self._catalog_pane.visible = not show_empty and not show_filter_empty
        self._empty.visible = show_empty
        self._filter_empty.visible = show_filter_empty

        if pending_artists:
            spawn_task(
                hydrate_artist_photos(
                    pending_artists,
                    is_stale=lambda g=gen, k=tab_key: (
                        self._catalog_gen != g or self._platform != k or self._detail is not None
                    ),
                )
            )

    def _refresh_local(self) -> None:
        """Fuente Local: separa Carpetas (3.3) y Playlists locales (descargadas + importadas)."""
        self._rebuild_platform_selector()
        folders, downloaded, imported = self._local_sections

        self._add_folder_btn.visible = True
        self._import_manifest_btn.visible = True
        self._local_seg.visible = True
        self._local_legend.visible = self._local_tab == "playlists"
        for k_chip, btn in self._filter_chip_btns.items():
            btn.visible = k_chip != "today"
        self._loading_bar.value = 0
        self._loading_bar.visible = False

        for k, btn in self._local_tab_btns.items():
            active = k == self._local_tab
            btn.bgcolor = ACCENT_HALO if active else BG_SURFACE
            btn.border = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)

        status_parts: list[str] = []
        if imported:
            status_parts.append(
                tn("library.local_status.imported_one", "library.local_status.imported_other", len(imported))
            )
        if downloaded:
            status_parts.append(
                tn("library.local_status.downloaded_one", "library.local_status.downloaded_other", len(downloaded))
            )
        if folders:
            status_parts.append(
                tn("library.local_status.folders_one", "library.local_status.folders_other", len(folders))
            )
        self._status_text.value = " · ".join(status_parts) if status_parts else t("library.local_status.empty")
        if getattr(self, "_status_row", None) is not None:
            self._status_row.visible = bool(str(self._status_text.value or "").strip())

        self._empty_title.value = t("library.local_empty.title")
        self._empty_sub.value = t("library.local_empty.subtitle")

        f_imp = self._filter_and_sort_items(imported, is_local=True)
        f_dl = self._filter_and_sort_items(downloaded, is_local=True)
        f_folders = self._filter_and_sort_items(folders, is_local=True)

        from services import favorites_store

        fav_keys = favorites_store.favorite_playlist_keys()
        playlist_cards: list[ft.Control] = [
            self._wrap_card(
                summ,
                LibraryLoadState.READY,
                subtitle_line2=t("library.local_card.imported"),
                on_remove_manifest=lambda _e, s=summ: self._remove_manifest(s),
                fav_keys=fav_keys,
            )
            for summ in f_imp
        ] + [
            self._wrap_card(
                summ,
                LibraryLoadState.READY,
                subtitle_line2=t("library.local_card.downloaded"),
                on_remove_manifest=(
                    (lambda _e, s=summ: self._confirm_delete_playlist(s))
                    if hasattr(self.library_state, "remove_downloaded_playlist")
                    else None
                ),
                fav_keys=fav_keys,
            )
            for summ in f_dl
        ]
        self._playlists_row.controls = playlist_cards
        self._grid_row.controls = [
            self._wrap_card(
                summ,
                LibraryLoadState.READY,
                subtitle_line2=t("library.local_card.folder"),
                fav_keys=fav_keys,
            )
            for summ in f_folders
        ]

        if self._local_tab == "playlists":
            total_src = len(imported) + len(downloaded)
            total_shown = len(f_imp) + len(f_dl)
            self._grid.controls = (
                [section_label(t("library.section.local_playlists")), self._playlists_row]
                if playlist_cards
                else [self._playlists_row]
            )
        else:
            total_src = len(folders)
            total_shown = len(f_folders)
            self._grid.controls = (
                [section_label(t("library.section.local_folders")), self._grid_row]
                if f_folders
                else [self._grid_row]
            )
        self._result_count_text.value = tn(
            "library.results.one", "library.results.other", total_shown
        )

        has_any_overall = bool(folders or downloaded or imported)
        show_empty = not has_any_overall or (total_src == 0)
        show_filter_empty = total_src > 0 and total_shown == 0
        self._grid.visible = not show_empty and not show_filter_empty
        self._empty.visible = show_empty
        self._filter_empty.visible = show_filter_empty
