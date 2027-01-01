"""
ui/library_view.py — Contenedor Biblioteca: selector plataforma + grid + detail
"""

from __future__ import annotations

import asyncio

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t
from core.library_models import LibraryLoadState
from core.models import PlaylistMeta
from services import settings_store
from services.library_state import LibraryState, visible_library_sources
from services.ui_hibernation import remember_scroll
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.views.playlist_detail_view import PlaylistDetailView
from ui.theme.tokens import (
    ACCENT, ACCENT_HALO, ACTION_BTN_H, BG_HOVER, BG_SURFACE,
    BORDER_CONTROL, BORDER_MUTED, RADIUS_SHARP, SPACE_0,
    SPACE_2, SPACE_3, SPACE_5, TEXT_MUTED, TEXT_PRIMARY,
)
from ui.theme.icons import PIcons, app_icon_button
from ui.components.surfaces import reserve_overlay
from ui.components.widgets import (
    _ghost_btn,
    app_text,
    app_text_field,
    empty_state,
    notify,
    safe_update,
    spawn_task,
)


from ui.views.library_catalog_view import (
    CATALOG_TAB_KIND,
    open_library_menu_editor_dialog,
)
from ui.views import library_filters, library_dialogs, library_cards, library_sections
from ui.views.library_filters import (
    HOME_TAB_KEY,
    ALL_PLAYLISTS_TAB_KEY,
    _FILTER_DEFS,
    _sort_mode_from_settings,
)

SOURCES = (*PLATFORM_ORDER, LOCAL_LIBRARY_LABEL)


class LibraryView(ft.Container):
    def __init__(self, page: ft.Page, library_state: LibraryState, service,
                 app_state=None, on_open_downloads=None, on_open_gestion=None, on_follow=None,
                 player_bar=None, on_open_wizard=None, on_export_list=None):
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT)
        self._on_open_gestion = on_open_gestion
        self._on_export_list = on_export_list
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
        subscribe_covers = getattr(self.library_state, "subscribe_covers", None)
        if callable(subscribe_covers):
            subscribe_covers(self._on_import_covers)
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
        unsub_covers = getattr(self.library_state, "unsubscribe_covers", None)
        if callable(unsub_covers):
            unsub_covers(self._on_import_covers)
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

    def _on_import_covers(self, path: str, manifest_id: str, covers: dict) -> None:
        detail = self._detail
        if detail is not None and getattr(detail.summary, "id", "") in (path, manifest_id):
            detail.apply_import_covers(covers)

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
        from ui.mobile.shell import notify_mobile_scroll

        def _on_grid_scroll_wrap(e) -> None:
            library_cards._on_grid_scroll(self, e)
            notify_mobile_scroll(self._page_ref, e)

        self._grid = ft.ListView(
            controls=[self._grid_row],
            expand=True,
            spacing=SPACE_3,
            visible=True,
            on_scroll=_on_grid_scroll_wrap,
            scroll_interval=120,
        )
        reserve_overlay(self._grid, self._page_ref)
        remember_scroll(self._grid)
        # Lista virtualizada por filas para Artistas, Álbumes, Géneros y Años:
        # soporta separadores por letra (A-Z #) y salto rápido con barra lateral.
        self._catalog_list = ft.ListView(
            expand=True,
            spacing=SPACE_3,
            cache_extent=360,
            scroll=ft.ScrollMode.ALWAYS,
            on_scroll=lambda e: notify_mobile_scroll(self._page_ref, e),
            scroll_interval=120,
        )
        reserve_overlay(self._catalog_list, self._page_ref)
        remember_scroll(self._catalog_list)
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

    _platform_count = library_filters._platform_count

    def _visible_sources(self) -> list[str]:
        return visible_library_sources(self.app_state, self.library_state)

    def _on_app_state_changed(self) -> None:
        sources = tuple(self._visible_sources())
        if sources == self._visible_sources_cache:
            return
        prev_platform = self._platform
        self._rebuild_platform_selector()
        if self._detail is not None:
            detail_plat = getattr(getattr(self._detail, "summary", None), "platform", "")
            if detail_plat and detail_plat != LOCAL_LIBRARY_LABEL and detail_plat not in sources:
                self._on_back_from_detail()
                return
        if self._detail is None:
            if self._platform != prev_platform:
                self._refresh()
            else:
                safe_update(self._platform_row)

    _filter_menu_label = library_filters._filter_menu_label
    _sync_filter_btn_label = library_filters._sync_filter_btn_label
    _set_sort_mode = library_filters._set_sort_mode
    _open_filter_menu = library_filters._open_filter_menu
    _rebuild_platform_selector = library_filters._rebuild_platform_selector
    _on_platform_select = library_filters._on_platform_select
    _on_platform_click = library_filters._on_platform_click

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
        prev = getattr(self, "_search_debounce_task", None)
        if prev is not None and not prev.done():
            try:
                prev.cancel()
            except Exception:
                pass
        self._search_debounce_task = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._refresh()
            return

        async def _debounced() -> None:
            try:
                await asyncio.sleep(0.25)
                self._refresh()
            except asyncio.CancelledError:
                return
            finally:
                if getattr(self, "_search_debounce_task", None) is asyncio.current_task():
                    self._search_debounce_task = None

        self._search_debounce_task = loop.create_task(_debounced())

    _toggle_filter = library_filters._toggle_filter
    _cycle_sort_mode = library_filters._cycle_sort_mode
    _reset_filters_state = library_filters._reset_filters_state
    _clear_filters = library_filters._clear_filters
    _filter_and_sort_items = library_filters._filter_and_sort_items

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
            resume = getattr(self.library_state, "resume_import_covers", None)
            if callable(resume):
                resume(manifest)
            meta = PlaylistMeta(name=manifest.name, description=manifest.description)
            return meta, list(manifest.tracks)

        async def _load_local():
            # Con índice, solo se lee Mutagen de lo nuevo o modificado; las
            # pistas ya conocidas vuelven con sus tags y su portada.
            from services.local_index import scan_folder_async

            stats: dict = {}
            tracks = await scan_folder_async(summary.id, stats_out=stats)
            if stats.get("truncated"):
                notify(
                    self._page_ref,
                    t(
                        "library.local.truncated_notice",
                        shown=stats["shown"],
                        total=stats["total"],
                    ),
                    kind="warn",
                )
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
            on_export_list=self._on_export_list,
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

    _on_toggle_pin_playlist = library_cards._on_toggle_pin_playlist
    _open_create_playlist_dialog = library_dialogs._open_create_playlist_dialog
    _on_created_playlist = library_dialogs._on_created_playlist
    _open_top_import_menu = library_dialogs._open_top_import_menu
    _open_favorite_import = library_dialogs._open_favorite_import
    _open_favorite_tracks = library_sections._open_favorite_tracks
    _open_all_downloaded_tracks = library_sections._open_all_downloaded_tracks
    _on_toggle_favorite_playlist = library_cards._on_toggle_favorite_playlist
    _on_import_card_to_library = library_cards._on_import_card_to_library
    _on_send_card_to_gestion = library_cards._on_send_card_to_gestion
    _card_width = library_cards._card_width
    _wrap_card = library_cards._wrap_card
    _can_remove_local_item = library_dialogs._can_remove_local_item
    _confirm_delete_playlist = library_dialogs._confirm_delete_playlist
    _open_add_songs_dialog = library_dialogs._open_add_songs_dialog
    _remove_manifest = library_dialogs._remove_manifest
    _save_remote_as_manifest = library_dialogs._save_remote_as_manifest
    _open_import_dialog = library_dialogs._open_import_dialog

    def refresh(self, *, update: bool = True) -> None:
        """Refresca la vista al volver desde el rail sin pisar detalles abiertos."""
        if self._detail is None:
            self._local_dirty = True
        self._refresh(update=update)

    def on_page_resize(self) -> None:
        """Rehace la rejilla solo si el nuevo ancho cambia el tamaño de las tarjetas."""
        if self._detail is None and self._card_width() != getattr(self, "_grid_card_w", None):
            self._refresh()

    _invalidate_local = library_sections._invalidate_local
    _request_local_sections = library_sections._request_local_sections

    def _local_item_kind(self, summary) -> str:
        if summary.platform != LOCAL_LIBRARY_LABEL:
            return ""
        return self._local_kinds.get(summary.id, "")

    def _refresh(self, *, update: bool = True) -> None:
        if getattr(self, "_detail", None) is not None:
            from ui.views import playlist_detail_native

            playlist_detail_native.sync_native_prefs(self._detail)
        if self.visible is False:
            self._lib_dirty = True
            return
        self._lib_dirty = False
        sources = tuple(self._visible_sources())
        if sources != self._visible_sources_cache:
            self._rebuild_platform_selector()
        if self._detail is not None:
            detail_plat = getattr(getattr(self._detail, "summary", None), "platform", "")
            if detail_plat and detail_plat != LOCAL_LIBRARY_LABEL and detail_plat not in sources:
                self._on_back_from_detail()
                return
        self._request_local_sections()
        if self._detail is not None:
            return
        self._render_grid()
        if update:
            safe_update(self)

    _render_grid = library_cards._render_grid
    _all_known_summaries_by_key = library_sections._all_known_summaries_by_key
    _refresh_home = library_sections._refresh_home
    _refresh_all_playlists = library_sections._refresh_all_playlists
    _request_catalog = library_sections._request_catalog
    _set_catalog_sort = library_sections._set_catalog_sort
    _open_catalog_group = library_sections._open_catalog_group
    _refresh_catalog = library_sections._refresh_catalog
    _refresh_local = library_sections._refresh_local
