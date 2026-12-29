"""
Detalle de playlist en Biblioteca con carga de pistas bajo demanda.

Para playlists de plataforma ofrece «Descargar» (cola yt-dlp de ``AppState``).
Para carpetas locales (``loader``) ofrece abrir la carpeta y quitarla de la
Biblioteca.
"""

from __future__ import annotations

import asyncio
import os
from typing import Callable, Optional

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from core.library_models import PlaylistSummary
from core.models import Track, filter_tracks
from core.playback import is_streamable_track
from engine.download_paths import open_in_file_manager
from services import settings_store
from ui.views.playlist_detail_rows import (
    apply_row_visual_state,
    build_detail_track_row,
    build_track_context_actions,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.components.surfaces import reserve_overlay
from ui.views.playlist_sticky_bar import attach_sticky_bar
from ui.components.song_row import (
    ITEM_H,
    _thumb_content_for,
    update_thumb_content,
)
from ui.components.skeletons import LibrarySkeletonRow
from ui.theme.tokens import (
    ACCENT, BG_HOVER, BG_PANEL, BG_SURFACE,
    BORDER_CONTROL, BORDER_MUTED, BORDER_ROW,
    DECOR_LINE, FS_META, RADIUS_SHARP, RADIUS_SM, SKELETON_DARK,
    SPACE_0, SPACE_1, SPACE_2, SPACE_4, TEXT_MUTED, TEXT_PRIMARY,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    app_text_field,
    apply_paper_relief,
    close_dialog,
    dialog_action,
    empty_state,
    kicker,
    notify,
    open_external,
    safe_update,
    set_button_text,
    show_dialog,
    spawn_task,
)
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
)
from ui.views import playlist_detail_downloads, playlist_detail_native, playlist_detail_selection


_DETAIL_PLATFORM_ICONS = {
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
    LOCAL_LIBRARY_LABEL: PIcons.FOLDER,
}


def _clean_detail_description(desc: str) -> str:
    """Elimina sufijos redundantes tipo '· 14 tracks' o '14 canciones' que ya muestra el conteo."""
    import re

    txt = str(desc or "").strip()
    if not txt:
        return ""
    cleaned = re.sub(
        r"(?:\s*[·•—-]\s*)?\b\d+\s+(?:tracks?|songs?|canciones?|pistas?)\b",
        "",
        txt,
        flags=re.IGNORECASE,
    ).strip(" ·•—-")
    return cleaned


class PlaylistDetailView(ft.Container):
    def __init__(self, page: ft.Page, summary: PlaylistSummary, service, on_back: Callable[[], None],
                 app_state=None, library_state=None, loader: Optional[Callable] = None,
                 on_remove: Optional[Callable[[], None]] = None,
                 on_add_songs: Optional[Callable[[], None]] = None,
                 on_open_downloads: Optional[Callable[[], None]] = None,
                 on_open_gestion: Optional[Callable[[str, list], None]] = None,
                 player_bar=None,
                 is_imported_manifest: bool = False,
                 on_export_list: Optional[Callable[[str, list], None]] = None,
                 empty_title: str = "",
                 empty_subtitle: str = "",
                 empty_action_label: str = "",
                 on_empty_action: Optional[Callable[[], None]] = None):
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT)
        self.app_state = app_state
        self.library_state = library_state
        self.player_bar = player_bar
        self._loader = loader
        self._on_open_downloads = on_open_downloads
        self._on_open_gestion = on_open_gestion
        self._on_export_list = on_export_list
        self._empty_title = empty_title
        self._empty_subtitle = empty_subtitle
        self._empty_action_label = empty_action_label
        self._on_empty_action = on_empty_action
        self._is_manifest = bool(is_imported_manifest)
        self._is_local = summary.platform == LOCAL_LIBRARY_LABEL
        self._page_ref = page
        self.summary = summary
        self.service = service
        self.on_back = on_back
        self._tracks: list[Track] = []
        self._loading = True
        self._error = ""
        self._load_gen: int = 0
        self._unmounted: bool = False
        self._batch_task: Optional[asyncio.Task] = None
        self._init_reload_task: Optional[asyncio.Task] = None
        self._has_file_by_id: dict[int, bool] = {}
        self._selection_mode: bool = False
        self._selected_ids: set[int] = set()
        self._row_checkboxes: dict[int, ft.Checkbox] = {}
        self._row_containers: dict[int, ft.Container] = {}
        self._action_containers: dict[int, ft.Control] = {}
        self._row_thumbs: dict[int, ft.Container] = {}
        self._import_covers_shown: set[str] = set()
        self._downloading_track_ids: set[int] = set()
        self._manifest_base_name: str = ""
        self._search_query: str = ""

        from ui.components.widgets import scaled_height
        from ui.mobile import is_compact

        self._compact_view = is_compact(page)
        self._on_add_songs_cb = on_add_songs

        # header (B2: portada +30 %, icono pequeño de plataforma, botones a igual altura)
        cover_size = 140 if self._compact_view else 180
        custom_cover = ""
        try:
            custom_cover = settings_store.get_playlist_custom_cover(summary.platform, summary.id)
        except Exception:
            custom_cover = ""
        cover_url = custom_cover or (summary.cover_urls[0] if summary.cover_urls else "")
        cover_box = ft.Container(
            width=cover_size,
            height=cover_size,
            border_radius=RADIUS_SM,
            bgcolor=SKELETON_DARK,
            border=ft.Border.all(1, BORDER_MUTED),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=_thumb_content_for(cover_url, box=cover_size, icon_size=38),
        )
        plat_glyph = _DETAIL_PLATFORM_ICONS.get(str(summary.platform or ""), PIcons.MUSIC_NOTE)
        header_kicker = ft.Container(
            tooltip=str(summary.platform or ""),
            content=app_icon(plat_glyph, size=15, color=TEXT_MUTED),
        )
        self._title = app_text(summary.name, size=20, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD)
        clean_desc = _clean_detail_description(summary.description or "")
        self._desc = (
            app_text(clean_desc, size=11, color=TEXT_MUTED, font_family=FONT_TEXT, max_lines=3, overflow=ft.TextOverflow.ELLIPSIS)
            if clean_desc
            else ft.Container()
        )
        count_label = (
            tn("playlist_detail.header.tracks_one", "playlist_detail.header.tracks_other", summary.track_count)
            if summary.track_count is not None
            else t("playlist_detail.header.count_on_open")
        )
        sync_suffix = (
            t("playlist_detail.header.sync_suffix", date=summary.synced_at[:10])
            if getattr(summary, "synced_at", "")
            else ""
        )
        self._count = app_text(
            f"{count_label}{sync_suffix}",
            size=11,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
        )

        btn_h = int(scaled_height(40) or 40)
        self._header_btn_h = btn_h

        def _header_icon_btn(
            glyph: str,
            tooltip_txt: str,
            on_click,
            *,
            disabled: bool = False,
            visible: bool = True,
        ) -> ft.Container:
            return app_icon_button(
                glyph,
                size=18,
                icon_color=TEXT_MUTED,
                hover_color_icon=TEXT_PRIMARY,
                tooltip=tooltip_txt,
                on_click=on_click,
                width=btn_h,
                height=btn_h,
                bgcolor=BG_PANEL,
                hover_bgcolor=BG_HOVER,
                border=ft.Border.all(1, BORDER_MUTED),
                hover_border=ft.Border.all(1, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
                disabled=disabled,
                visible=visible,
            )

        if summary.external_url:
            open_icon = app_icon(PIcons.ARROW_SQUARE_OUT, size=15, color=TEXT_MUTED)

            def _on_open_hover(e: ft.HoverEvent) -> None:
                is_h = e.data == "true" or e.data is True
                open_icon.color = TEXT_PRIMARY if is_h else TEXT_MUTED
                safe_update(self._open_btn)

            self._open_btn = ft.Container(
                width=28,
                height=28,
                alignment=ft.Alignment.CENTER,
                border_radius=RADIUS_SHARP,
                tooltip=t("playlist_detail.btn.open_platform"),
                ink=True,
                on_click=lambda _e: self._launch(summary.external_url),
                on_hover=_on_open_hover,
                content=open_icon,
            )
        else:
            self._open_btn = ft.Container()

        self._shuffle_btn = _header_icon_btn(PIcons.SHUFFLE, t("playlist_detail.btn.shuffle"), self._on_shuffle_play)
        self._shuffle_btn.disabled = True
        self._select_mode_btn = _header_icon_btn(
            PIcons.CHECK_CIRCLE,
            t("playlist_detail.btn.select"),
            lambda _e: self._toggle_selection_mode(),
            disabled=True,
        )
        self._export_audio_btn = _header_icon_btn(
            PIcons.EXPORT,
            t("playlist_detail.btn.export_audios"),
            self._on_export_audios,
            visible=False,
        )
        self._repair_tags_btn = _header_icon_btn(
            PIcons.WRENCH,
            t("playlist_detail.btn.repair_tags"),
            self._on_repair_tags,
            visible=False,
        )

        self._covers_btn = _header_icon_btn(
            PIcons.IMAGE,
            t("playlist_detail.btn.find_covers"),
            self._on_find_covers,
            visible=False,
        )

        self._sync_manifest_btn: Optional[ft.Container] = None
        right_actions: list[ft.Control] = []
        if self._is_manifest:
            self._play_all_btn = _primary_btn(t("playlist_detail.btn.play"), PIcons.PLAY, self._on_play_all, height=40)
            self._play_all_btn.visible = False
            self._shuffle_btn.visible = False
            can_sync_manifest = (
                self.service is not None
                and self.library_state is not None
                and callable(getattr(self.library_state, "can_sync_manifest", None))
                and bool(self.library_state.can_sync_manifest(self.summary.id))
            )
            self._sync_manifest_btn = _header_icon_btn(
                PIcons.ARROWS_CLOCKWISE,
                t("playlist_detail.btn.sync_manifest"),
                self._on_sync_manifest,
                visible=can_sync_manifest,
            )
            self._download_btn = _header_icon_btn(
                PIcons.DOWNLOAD_SIMPLE,
                t("playlist_detail.btn.download_playlist"),
                self._on_download,
                disabled=True,
            )
            self._create_btn = _header_icon_btn(
                PIcons.PLAYLIST,
                t("playlist_detail.btn.create_playlist"),
                lambda _e: self._on_create_playlist(),
                disabled=True,
            )
            right_actions = [
                self._sync_manifest_btn,
                self._download_btn,
                self._select_mode_btn,
                self._create_btn,
            ]
            if self._on_empty_action is not None and self._empty_action_label:
                right_actions.insert(
                    0,
                    _header_icon_btn(
                        PIcons.DOWNLOAD_SIMPLE,
                        self._empty_action_label,
                        lambda _e: self._on_empty_action(),
                    ),
                )
        elif self._is_local:
            self._play_all_btn = _primary_btn(t("playlist_detail.btn.play"), PIcons.PLAY, self._on_play_all, height=40)
            self._play_all_btn.disabled = True
            self._create_btn = _header_icon_btn(
                PIcons.PLAYLIST,
                t("playlist_detail.btn.create_playlist"),
                lambda _e: self._on_create_playlist(),
                disabled=True,
            )
            right_actions = [
                self._select_mode_btn,
                self._create_btn,
            ]
            self._download_btn = None
        else:
            self._create_btn = None
            self._play_all_btn = _primary_btn(t("playlist_detail.btn.play"), PIcons.PLAY, self._on_play_all, height=40)
            self._play_all_btn.visible = False
            self._shuffle_btn.visible = False
            self._download_btn = _header_icon_btn(
                PIcons.DOWNLOAD_SIMPLE,
                t("playlist_detail.btn.download_playlist"),
                self._on_download,
                disabled=True,
            )
            right_actions = [
                self._download_btn,
                self._select_mode_btn,
            ]

        self._on_remove_cb = on_remove
        if self._on_add_songs_cb is not None and not self._compact_view:
            right_actions.insert(
                0,
                _header_icon_btn(
                    PIcons.PLUS,
                    t("components.playlist_card.action_add_songs"),
                    lambda _e: self._on_add_songs_cb(),
                ),
            )
        self._more_actions_btn = ft.Container(
            width=btn_h,
            height=btn_h,
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            alignment=ft.Alignment.CENTER,
            content=build_context_menu_button(
                self._detail_more_actions,
                tooltip=t("playlist_detail.btn.more_options"),
                width=max(24, btn_h - 2),
                height=max(24, btn_h - 2),
                icon_size=18,
                compact_target=False,
                get_page=lambda: self._page_ref,
            ),
        )

        if self._compact_view:
            # En compacto (B3): izquierda [Reproducir, Aleatorio, Descargar] y [⋮] a la derecha.
            compact_left: list[ft.Control] = [self._play_all_btn, self._shuffle_btn]
            if self._download_btn is not None:
                compact_left.append(self._download_btn)
            actions_row = ft.Row(
                controls=[*compact_left, ft.Container(expand=True), self._more_actions_btn],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        else:
            right_actions.append(self._more_actions_btn)
            left_actions = ft.Row(
                controls=[self._play_all_btn, self._shuffle_btn],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            )
            right_actions_row = ft.Row(
                controls=right_actions,
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            )
            actions_row = ft.Row(
                controls=[left_actions, right_actions_row],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=SPACE_2,
            )
        if self._compact_view:
            self._open_btn.visible = False
        corner_items: list[ft.Control] = [header_kicker]
        if not self._compact_view and summary.external_url:
            corner_items.append(self._open_btn)
        corner_badge = ft.Container(
            right=0,
            top=0,
            content=ft.Row(
                controls=corner_items,
                spacing=SPACE_1,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        header = ft.Container(
            bgcolor=BG_SURFACE,
            border_radius=RADIUS_SM,
            padding=ft.Padding.all(14),
            margin=ft.Margin.only(bottom=SPACE_2),
            content=ft.Stack(
                controls=[
                    ft.Row(
                        controls=[
                            cover_box,
                            ft.Container(
                                height=cover_size,
                                expand=True,
                                content=ft.Column(
                                    controls=[
                                        ft.Column(
                                            controls=[
                                                ft.Container(
                                                    padding=ft.Padding.only(right=24),
                                                    content=self._title,
                                                ),
                                                self._count,
                                                self._desc,
                                            ],
                                            spacing=SPACE_1,
                                            tight=True,
                                        ),
                                        actions_row,
                                    ],
                                    spacing=SPACE_1,
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                            ),
                        ],
                        spacing=SPACE_4,
                        vertical_alignment=ft.CrossAxisAlignment.START,
                    ),
                    corner_badge,
                ],
            ),
        )
        apply_paper_relief(header, border_color=BORDER_MUTED)

        # Barra de acciones por lote (modo selección múltiple)
        self._select_all_chk = ft.Checkbox(
            value=False,
            fill_color={
                ft.ControlState.SELECTED: ACCENT,
                ft.ControlState.DEFAULT: BG_SURFACE,
            },
            check_color=TEXT_PRIMARY,
            border_side=ft.BorderSide(1.5, DECOR_LINE),
            on_change=self._on_select_all_change,
        )
        self._selected_count_label = app_text(
            tn("playlist_detail.batch.selected_one", "playlist_detail.batch.selected_other", 0),
            size=12, color=TEXT_PRIMARY, font_family=FONT_HEADLINE,
        )
        self._batch_play_btn = _primary_btn(t("playlist_detail.btn.play"), PIcons.PLAY, self._on_batch_play, height=34)
        self._batch_play_btn.disabled = True
        self._batch_queue_btn = _ghost_btn(t("playlist_detail.batch.enqueue"), PIcons.QUEUE, self._on_batch_enqueue, height=34, disabled=True)
        self._batch_download_btn = _ghost_btn(t("playlist_detail.batch.download"), PIcons.DOWNLOAD_SIMPLE, self._on_batch_download, height=34, disabled=True)
        self._batch_cancel_btn = app_icon_button(
            PIcons.X,
            size=16,
            icon_color=TEXT_MUTED,
            tooltip=t("playlist_detail.batch.exit_tooltip"),
            width=30,
            height=30,
            on_click=lambda _e: self.set_selection_mode(False),
        )
        batch_controls: list[ft.Control] = [
            self._select_all_chk,
            app_text(t("playlist_detail.batch.all"), size=11, color=TEXT_MUTED, font_family=FONT_HEADLINE),
            self._selected_count_label,
        ]
        if not self._compact_view:
            batch_controls.append(ft.Container(expand=True))
        batch_controls.extend([
            self._batch_play_btn,
            self._batch_queue_btn,
            self._batch_download_btn,
            self._batch_cancel_btn,
        ])
        self._batch_bar = ft.Container(
            visible=False,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, ACCENT),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            content=ft.Row(
                controls=batch_controls,
                spacing=SPACE_2,
                run_spacing=SPACE_1,
                wrap=self._compact_view,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        # list area — skeletons dinámicos según altura disponible (paridad Gestión)
        self._skeletons: list[LibrarySkeletonRow] = []
        self._skeleton_tasks: list[asyncio.Task] = []
        self._press_tasks: set[asyncio.Task] = set()
        self._manifest_cache: dict[str, dict] = {}
        self._paged_tracks: list[Track] = []
        self._paged_rendered: int = 0
        self._paged_has_file: dict[int, bool] = {}
        self._load_more_ctrl: ft.Container | None = None
        self._loading_more_rows: bool = False
        self._native_tracks: list[Track] = []
        self._native_thumb_map: dict[int, tuple[str, str]] = {}
        self._native_list = playlist_detail_native.create_native_track_list(self)
        self._skeleton_list = ft.ListView(
            item_extent=ITEM_H,
            cache_extent=ITEM_H * 8,
            expand=True,
            spacing=SPACE_0,
        )
        self._loading_progress = ft.ProgressBar(
            height=2, value=0, visible=False, color=ACCENT, bgcolor=BG_SURFACE
        )
        self._loading_banner = ft.Column(
            controls=[
                self._loading_progress,
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                    content=app_text(
                        t("playlist_detail.loading"),
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=FONT_TEXT,
                    ),
                ),
            ],
            spacing=SPACE_1,
            tight=True,
        )
        self._skeleton_wrap = ft.Container(
            content=ft.Column(
                controls=[self._loading_banner, self._skeleton_list],
                spacing=SPACE_1,
                expand=True,
            ),
            expand=True,
            visible=True,
        )
        self._sync_skeleton_count()
        self._list_view = ft.ListView(
            cache_extent=ITEM_H * 8,
            expand=True,
            spacing=SPACE_0,
            scroll=ft.ScrollMode.ALWAYS,
            on_scroll=self._on_list_scroll,
            scroll_interval=120,
            visible=True,
        )
        reserve_overlay(self._list_view, self._page_ref)
        self._error_box = ft.Container(visible=False, bgcolor=BG_SURFACE, border=ft.Border.all(0.8, BORDER_MUTED), border_radius=RADIUS_SM, padding=ft.Padding.all(12), content=ft.Column(controls=[
            app_text(t("playlist_detail.error.load_failed"), size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
            app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT),
            _ghost_btn(t("playlist_detail.btn.retry"), PIcons.ARROWS_CLOCKWISE, lambda e: self.reload()),
        ], spacing=SPACE_2))
        self._filter_empty_box = ft.Container(
            visible=False,
            bgcolor=ft.Colors.TRANSPARENT,
            padding=ft.Padding.all(SPACE_4),
            alignment=ft.Alignment.CENTER_LEFT,
            content=empty_state(
                PIcons.MAGNIFYING_GLASS,
                t("playlist_detail.filter_empty.title"),
                t("playlist_detail.filter_empty.subtitle"),
                action_label=t("playlist_detail.filter_empty.action"),
                on_action=lambda _e: self._clear_search(),
            ),
        )
        self._search_count = app_text("", size=11, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._search_field = app_text_field(
            value="",
            hint_text=t("playlist_detail.search.hint"),
            prefix_icon=PIcons.MAGNIFYING_GLASS,
            width=None if self._compact_view else 240,
            height=34,
            content_padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=0),
            clearable=True,
            on_change=self._on_search_change,
        )
        if self._compact_view:
            self._search_field.expand = True

        self._header_chk_spacer = ft.Container(width=32, visible=self._selection_mode)
        from ui.theme.tokens import MOBILE_TOUCH_TARGET

        _compact_view = self._compact_view
        _back_sz = MOBILE_TOUCH_TARGET if _compact_view else 28
        tracks_header = ft.Container(
            height=30,
            padding=ft.Padding.symmetric(horizontal=12),
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_ROW)),
            content=ft.Row(
                controls=[
                    self._header_chk_spacer,
                    ft.Container(
                        content=kicker("#"),
                        width=28,
                        alignment=ft.Alignment.CENTER,
                        visible=not _compact_view,
                    ),
                    ft.Container(width=48),
                    ft.Container(
                        content=kicker(t("playlist_detail.col.title")),
                        expand=3,
                        alignment=ft.Alignment.CENTER_LEFT,
                    ),
                    ft.Container(
                        content=kicker(t("playlist_detail.col.album")),
                        expand=2,
                        alignment=ft.Alignment.CENTER_LEFT,
                        visible=not _compact_view,
                    ),
                    ft.Container(
                        content=kicker(t("playlist_detail.col.duration")),
                        width=48,
                        alignment=ft.Alignment.CENTER,
                    ),
                    ft.Container(width=28 if _compact_view else 32),
                    ft.Container(width=28 if _compact_view else _back_sz),
                ],
                spacing=SPACE_2 if _compact_view else SPACE_4,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        top_controls: list[ft.Control] = [
            app_icon_button(
                PIcons.ARROW_LEFT,
                size=18 if _compact_view else 16,
                icon_color=TEXT_MUTED,
                tooltip=t("playlist_detail.btn.back"),
                on_click=lambda e: on_back(),
                width=_back_sz,
                height=_back_sz,
            ),
        ]
        if not _compact_view:
            top_controls.append(ft.GestureDetector(
                content=app_text(t("playlist_detail.btn.back"), size=12, color=TEXT_MUTED),
                mouse_cursor=ft.MouseCursor.CLICK,
                on_tap=lambda e: on_back(),
            ))
            top_controls.append(ft.Container(expand=True))
        top_controls.extend([self._search_count, self._search_field])
        top_row = ft.Row(
            controls=top_controls,
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self._detail_header = header
        self._tracks_header = tracks_header
        self._reset_compact_header = lambda: None
        if self._native_list is not None:
            self._native_list.header = self._detail_header
            self._native_list.sub_header = ft.Column(
                controls=[self._tracks_header, self._loading_banner, *self._skeletons],
                spacing=SPACE_0,
                tight=True,
            )
            list_host: ft.Control = self._native_list
        else:
            self._list_view.controls = [
                self._detail_header,
                self._tracks_header,
                self._loading_banner,
                *self._skeletons,
            ]
            list_host = self._list_view

        body = ft.Column(controls=[
            top_row,
            self._batch_bar,
            attach_sticky_bar(self, list_host),
        ], spacing=SPACE_2, expand=True)

        self.content = ft.Container(content=body, padding=ft.Padding.all(12), expand=True)
        # Si se construye sin loop, diferir la primera lectura hasta el montaje.
        self._init_reload_task = spawn_task(self.reload())

    def _detail_more_actions(self) -> list[ContextMenuAction]:
        """Acciones secundarias agrupadas en ⋮ (móvil y escritorio)."""
        actions: list[ContextMenuAction] = []
        if self._compact_view:
            if self._on_add_songs_cb is not None:
                actions.append(
                    ContextMenuAction(
                        t("components.playlist_card.action_add_songs"),
                        icon=PIcons.PLUS,
                        on_click=self._on_add_songs_cb,
                    )
                )
            if not self._select_mode_btn.disabled:
                actions.append(
                    ContextMenuAction(
                        t("playlist_detail.btn.select"),
                        icon=PIcons.CHECK_CIRCLE,
                        on_click=self._toggle_selection_mode,
                    )
                )
        if self._on_empty_action is not None and self._empty_action_label:
            actions.append(
                ContextMenuAction(
                    self._empty_action_label,
                    icon=PIcons.HEART,
                    on_click=self._on_empty_action,
                )
            )
        has_disk = any(self._has_file_by_id.values())
        if has_disk:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.repair_tags"),
                    icon=PIcons.WRENCH,
                    on_click=lambda: self._on_repair_tags(None),
                )
            )
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.find_covers"),
                    icon=PIcons.IMAGE,
                    on_click=lambda: self._on_find_covers(None),
                )
            )
        if self._on_export_list is not None and self._tracks:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.export_list"),
                    icon=PIcons.LIST_BULLETS,
                    on_click=lambda: self._on_export_list_click(None),
                )
            )
        if has_disk and self._tracks:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.export_audios"),
                    icon=PIcons.EXPORT,
                    on_click=lambda: self._on_export_audios(None),
                )
            )
        if self._compact_view and self._on_open_gestion is not None and self._tracks:
            actions.append(
                ContextMenuAction(
                    t("search.detail.load_in_gestion"),
                    icon=PIcons.ARROWS_LEFT_RIGHT,
                    on_click=self._on_create_playlist,
                )
            )
        if self.summary.id and self.summary.id not in ("__favorites__", "__downloads__"):
            is_pinned = settings_store.is_library_item_pinned(self.summary.platform, self.summary.id)

            def _toggle_pin() -> None:
                cov = self.summary.cover_urls[0] if self.summary.cover_urls else ""
                pinned_now = settings_store.toggle_pinned_library_item(
                    self.summary.platform,
                    self.summary.id,
                    name=self.summary.name,
                    cover_url=cov,
                )
                notify(
                    self._page_ref,
                    t("library.notify.pin_added", name=self.summary.name)
                    if pinned_now
                    else t("library.notify.pin_removed", name=self.summary.name),
                )

            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_unpin")
                    if is_pinned
                    else t("components.playlist_card.action_pin"),
                    icon=PIcons.PUSH_PIN_SLASH if is_pinned else PIcons.PUSH_PIN,
                    on_click=_toggle_pin,
                )
            )
        if self._compact_view and self._sync_manifest_btn is not None and self._sync_manifest_btn.visible:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.sync_manifest"),
                    icon=PIcons.ARROWS_CLOCKWISE,
                    on_click=self._on_sync_manifest,
                )
            )
        if self._compact_view and self.summary.external_url:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.open_platform"),
                    icon=PIcons.ARROW_SQUARE_OUT,
                    on_click=lambda: self._launch(self.summary.external_url),
                )
            )
        if self._is_local and not self._is_manifest:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.btn.open_folder"),
                    icon=PIcons.FOLDER_OPEN,
                    on_click=self._open_folder,
                )
            )
        managed_paths = self._managed_download_paths()
        if managed_paths:
            actions.append(
                ContextMenuAction(
                    t("downloads.delete.action_many", n=len(managed_paths)),
                    icon=PIcons.TRASH,
                    danger=True,
                    on_click=lambda paths=list(managed_paths): self._confirm_delete_downloaded_collection(paths),
                    divider_before=True,
                )
            )
        if self._on_remove_cb is not None:
            rm_label = (
                t("playlist_detail.btn.remove_from_library")
                if (self._is_manifest or self._is_local)
                else t("library.delete.confirm_title")
            )
            actions.append(
                ContextMenuAction(
                    rm_label,
                    icon=PIcons.TRASH,
                    danger=True,
                    on_click=self._on_remove_cb,
                )
            )
        return actions

    def _open_folder(self) -> None:
        if not open_in_file_manager(self.summary.id):
            notify(self._page_ref, t("playlist_detail.notify.open_folder_error"), kind="error")

    _on_create_playlist = playlist_detail_downloads._on_create_playlist
    _playlist_download_identity = playlist_detail_downloads._playlist_download_identity
    _persist_manifest_downloads = playlist_detail_downloads._persist_manifest_downloads
    _mark_tracks_downloading = playlist_detail_downloads._mark_tracks_downloading
    _apply_downloaded_tracks = playlist_detail_downloads._apply_downloaded_tracks
    _watch_download_task = playlist_detail_downloads._watch_download_task
    _download_context = playlist_detail_downloads._download_context
    _on_download = playlist_detail_downloads._on_download
    _download_once = playlist_detail_downloads._download_once
    _on_sync_manifest = playlist_detail_downloads._on_sync_manifest

    def _launch(self, url: str) -> None:
        """Delega en ``ui.components.widgets.open_external``."""
        open_external(getattr(self, "_page_ref", None), url)

    def _calc_detail_skeleton_count(self) -> int:
        """Cuántos LibrarySkeletonRow caben — espejo de main_ui._calc_skeleton_count.

        Resta breadcrumb + header (~150) + divider + padding para overfill.
        """
        try:
            page = getattr(self, "_page_ref", None)
            h = (page.height if page else None) or (page.window.height if page and getattr(page, "window", None) else None) or 900
            if not h or h < 600:
                h = 900
        except Exception:
            h = 900
        header_h = 200  # breadcrumb 36 + header card ~150 + divider/pad
        avail = max(180, h - header_h - 48)
        return max(8, min(20, int(avail // ITEM_H)))

    def _sync_skeleton_count(self) -> None:
        """Recrea skeletons si cambió el count (on_resize) — paridad Gestión."""
        try:
            new_cnt = self._calc_detail_skeleton_count()
            if new_cnt != len(self._skeletons):
                self._stop_skeleton_pulse()
                self._skeletons = [LibrarySkeletonRow(i, compact=self._compact_view) for i in range(new_cnt)]
                if self._skeleton_wrap.visible and hasattr(self, "_detail_header"):
                    if self._native_list is not None:
                        self._native_list.header = self._detail_header
                        self._native_list.sub_header = ft.Column(
                            controls=[self._tracks_header, self._loading_banner, *self._skeletons],
                            spacing=SPACE_0,
                            tight=True,
                        )
                        self._native_list.items = []
                        safe_update(self._native_list)
                    else:
                        self._list_view.controls = [
                            self._detail_header,
                            self._tracks_header,
                            self._loading_banner,
                            *self._skeletons,
                        ]
                        try:
                            self._list_view.update()
                        except Exception:
                            pass
                    self._ensure_skeletons_pulsing()
        except Exception:
            pass

    def _ensure_skeletons_pulsing(self) -> None:
        from ui.components.skeletons import start_skeleton_pulse_tasks
        start_skeleton_pulse_tasks(self._skeletons, self._skeleton_tasks)

    def _stop_skeleton_pulse(self) -> None:
        from ui.components.skeletons import stop_skeleton_pulse_tasks
        stop_skeleton_pulse_tasks(self._skeletons, self._skeleton_tasks)

    def did_mount(self) -> None:
        self._unmounted = False
        if self._init_reload_task is None and (self._load_gen == 0 or self._loading):
            self._init_reload_task = spawn_task(self.reload())
            if self._init_reload_task is None:
                self._page_ref.run_task(self.reload)

    def will_unmount(self) -> None:
        self._unmounted = True
        self._load_gen += 1
        if self._init_reload_task is not None and not self._init_reload_task.done():
            try:
                self._init_reload_task.cancel()
            except Exception:
                pass
        self._init_reload_task = None
        self._cancel_batch_task()
        self._stop_skeleton_pulse()
        for task in list(self._press_tasks):
            if not task.done():
                try:
                    task.cancel()
                except Exception:
                    pass

    def _cancel_batch_task(self) -> None:
        task = self._batch_task
        self._batch_task = None
        if task is not None and not task.done():
            try:
                task.cancel()
            except Exception:
                pass

    async def reload(self) -> None:
        current = asyncio.current_task()
        if (
            self._init_reload_task is not None
            and self._init_reload_task is not current
            and not self._init_reload_task.done()
        ):
            try:
                self._init_reload_task.cancel()
            except Exception:
                pass
        if self._init_reload_task is current:
            self._init_reload_task = None
        self._load_gen += 1
        gen = self._load_gen
        self._cancel_batch_task()
        self._reset_selection_state()
        self._loading = True
        self._error = ""
        self._sync_skeleton_count()
        self._loading_progress.value = None
        self._loading_progress.visible = True
        self._skeleton_wrap.visible = True
        self._filter_empty_box.visible = False
        self._error_box.visible = False
        if self._native_list is not None:
            self._native_tracks = []
            self._native_thumb_map = {}
            self._native_list.header = self._detail_header
            self._native_list.sub_header = ft.Column(
                controls=[self._tracks_header, self._loading_banner, *self._skeletons],
                spacing=SPACE_0,
                tight=True,
            )
            self._native_list.items = []
            playlist_detail_native.sync_native_state(self, update_ui=False)
        else:
            self._list_view.visible = True
            self._list_view.controls = [
                self._detail_header,
                self._tracks_header,
                self._loading_banner,
                *self._skeletons,
            ]
        try:
            self.update()
        except Exception:
            pass
        self._ensure_skeletons_pulsing()
        try:
            if self._loader is not None:
                res = await self._loader()
                if isinstance(res, tuple) and len(res) == 2:
                    _meta, tracks = res
                else:
                    _meta, tracks = None, res
            elif not self._is_local and hasattr(self.library_state, "fetch_playlist_detail"):
                _meta, tracks = await self.library_state.fetch_playlist_detail(self.summary)
            else:
                _meta, tracks = await self.service.fetch_playlist(self.summary.platform, self.summary.id, None)
            if gen != self._load_gen or self._unmounted:
                return
            self._tracks = self._apply_manifest_order(tracks)
            tracks = self._tracks
            self._manifest_base_name = str(getattr(_meta, "name", "") or "").strip() if _meta is not None else ""

            # Mapear pistas descargadas:
            # - Carpetas locales (_is_local y no _is_manifest) ya traen source_path del escaneo.
            # - Manifiestos importados buscan solo sus descargas propias o su subcarpeta dedicada.
            # - Playlists de plataforma buscan además en descarga general y carpetas locales.
            self._has_file_by_id = {}
            if not self._is_local or self._is_manifest:
                await asyncio.to_thread(self._match_local_files)
                if len(self._has_file_by_id) != len(tracks):
                    self._has_file_by_id = await asyncio.to_thread(
                        self._compute_has_file_map, tracks
                    )
            else:
                self._has_file_by_id = await asyncio.to_thread(
                    self._compute_has_file_map, tracks
                )
            if self._native_list is not None:
                self._native_thumb_map = await asyncio.to_thread(
                    playlist_detail_native.materialize_native_thumbs, tracks
                )
            if gen != self._load_gen or self._unmounted:
                return

            if self._download_btn is not None:
                self._download_btn.disabled = not tracks
            self._update_header_play_count(self._has_file_by_id)
            self._loading = False
            self.summary.track_count = len(tracks)
            # header count real tras cargar (fix Apple count 0 en summary)
            try:
                tracks_lbl = tn("playlist_detail.header.tracks_one", "playlist_detail.header.tracks_other", len(tracks))
                self._count.value = tracks_lbl
            except Exception:
                pass
            self._stop_skeleton_pulse()
            self._loading_progress.value = 0
            self._loading_progress.visible = False
            self._skeleton_wrap.visible = False
            self._render_visible_tracks(gen=gen, update_ui=False)
        except Exception as exc:
            if gen != self._load_gen or self._unmounted:
                return
            auth_manager = getattr(self.service, "auth_manager", None)
            if auth_manager is not None and self._loader is None:
                auth_manager.record_operation_failure(self.summary.platform, exc)
            self._loading = False
            self._error = str(exc)[:400]
            self._stop_skeleton_pulse()
            self._loading_progress.value = 0
            self._loading_progress.visible = False
            self._skeleton_wrap.visible = False
            self._error_box.visible = True
            if self._native_list is not None:
                self._native_tracks = []
                self._native_list.header = self._detail_header
                self._native_list.sub_header = self._error_box
                self._native_list.items = []
            else:
                self._list_view.visible = True
                self._list_view.controls = [self._detail_header, self._error_box]
            try:
                self._error_box.content.controls[1].value = self._error  # type: ignore
            except Exception:
                pass
        if gen != self._load_gen or self._unmounted:
            return
        try:
            self.update()
        except Exception:
            pass

    _on_list_scroll = playlist_detail_selection._on_list_scroll
    _append_next_page = playlist_detail_selection._append_next_page

    def apply_import_covers(self, covers: dict) -> None:
        """Pinta portadas halladas en segundo plano sin reconstruir la lista."""
        if self._unmounted or self._loading:
            return
        todo = [tr for tr in self._tracks if tr.id in covers and tr.id not in self._import_covers_shown]
        for tr in todo:
            self._import_covers_shown.add(tr.id)
            tr.img_url = tr.img_url or covers[tr.id]
        if not todo:
            return
        if self._native_list is not None:
            for tr in todo:
                self._native_thumb_map.pop(id(tr), None)
            if self._native_tracks:
                self._native_list.items = playlist_detail_native.build_native_items(
                    self._native_tracks, getattr(self, "_paged_has_file", self._has_file_by_id),
                    self._native_thumb_map,
                )
                safe_update(self._native_list)
            return
        for tr in todo:
            thumb = self._row_thumbs.get(id(tr))
            if thumb is not None:
                update_thumb_content(thumb, tr.img_url, box=48, icon_size=16)
                safe_update(thumb)

    def _apply_manifest_order(self, tracks: list[Track]) -> list[Track]:
        """Ordena una carpeta descargada según el ``playlist.json``.

        ``list_audio_files`` devuelve los archivos por fecha de modificación,
        así que sin manifiesto una playlist descargada se ve desordenada. Si
        no hay manifiesto o no se puede emparejar nada, se respeta el orden
        del sistema de archivos.
        """
        from engine.download_paths import read_playlist_manifest

        variant = self.summary.id
        if variant not in self._manifest_cache:
            self._manifest_cache[variant] = read_playlist_manifest(variant)
        manifest = self._manifest_cache[variant]
        entries = manifest.get("tracks") if isinstance(manifest, dict) else None
        if not isinstance(entries, list) or not entries:
            return tracks

        by_path = {
            os.path.normpath(str(t.source_path)): t
            for t in tracks if t.source_path
        }
        ordered: list[Track] = []
        used: set[int] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            path = str(entry.get("path") or "")
            track = by_path.get(os.path.normpath(path)) if path else None
            if track is not None and id(track) not in used:
                ordered.append(track)
                used.add(id(track))
        # Lo que el manifiesto no cubre (archivos añadidos después) va al final
        # en su orden original, sin duplicar.
        ordered.extend(t for t in tracks if id(t) not in used)
        return ordered

    @staticmethod
    def _compute_has_file_map(tracks: list[Track]) -> dict[int, bool]:
        return {
            id(tr): bool(tr.source_path and os.path.isfile(tr.source_path))
            for tr in tracks
        }

    def _match_local_files(self) -> int:
        """Asocia ``source_path`` cruzando carpeta propia, otras playlists y locales."""
        try:
            from services.local_index import match_tracks_against_library

            pl_name, pl_plat = self._playlist_download_identity()
            matched = match_tracks_against_library(
                self._tracks,
                download_dir=settings_store.get_download_dir(),
                local_folders=settings_store.get_local_folders(),
                playlist_name=pl_name,
                platform=pl_plat,
            )
            self._has_file_by_id = self._compute_has_file_map(self._tracks)
            return matched
        except Exception:
            self._has_file_by_id = {}
            return 0

    def _stream_enabled(self) -> bool:
        return bool(getattr(settings_store, "get_stream_without_download", lambda: True)())

    def _has_disk_file(self, track: Track) -> bool:
        return bool(track.source_path and os.path.isfile(track.source_path))

    def _track_has_file(self, track: Track) -> bool:
        cached = self._has_file_by_id.get(id(track))
        if cached is not None:
            return cached
        return self._has_disk_file(track)

    def _playable_context(self) -> tuple[list[Track], bool]:
        """Pistas a encolar al reproducir la playlist y si incluyen remotas por streaming.

        Con streaming activo la cola refleja la playlist completa: las pistas sin
        archivo entran como pendientes y se resuelven cuando les toca sonar.
        """
        has_file_flags = [(t, self._track_has_file(t)) for t in self._tracks]
        local = [t for t, has_file in has_file_flags if has_file]
        if not self._stream_enabled():
            return local, False
        is_pure_local = self._is_local and not self._is_manifest
        full: list[Track] = []
        has_remote = False
        for t, has_file in has_file_flags:
            if has_file:
                full.append(t)
            elif is_streamable_track(t) and not (is_pure_local and bool(t.source_path)):
                full.append(t)
                has_remote = True
        return (full, True) if has_remote else (local, False)

    def _update_header_play_count(self, has_file_map: Optional[dict[int, bool]] = None) -> None:
        """Actualiza el botón Reproducir y Aleatorio en la cabecera según las pistas reproducibles."""
        if self._play_all_btn is None:
            return
        file_map = has_file_map if has_file_map is not None else self._has_file_by_id
        downloaded = sum(1 for t in self._tracks if file_map.get(id(t), False))
        total = len(self._tracks)
        streamable = (
            sum(1 for t in self._tracks if not file_map.get(id(t), False) and is_streamable_track(t))
            if self._stream_enabled() else 0
        )
        playable = downloaded + streamable
        if (sticky := getattr(self, "_sticky_bar", None)) is not None:
            sticky.set_playable(playable > 0)
        if playable > 0:
            self._play_all_btn.visible = True
            self._play_all_btn.disabled = False
            self._shuffle_btn.visible = True
            self._shuffle_btn.disabled = False
            try:
                txt = (
                    t("playlist_detail.btn.play")
                    if (playable == total or (self._is_local and not self._is_manifest))
                    else t("playlist_detail.btn.play_count", count=playable)
                )
                set_button_text(self._play_all_btn, txt)
            except Exception:
                pass
        else:
            if not self._is_local or self._is_manifest:
                self._play_all_btn.visible = False
                self._shuffle_btn.visible = False
            else:
                self._play_all_btn.disabled = True
                self._shuffle_btn.disabled = True
        if self._create_btn is not None:
            self._create_btn.disabled = total == 0
        if getattr(self, "_export_audio_btn", None) is not None:
            self._export_audio_btn.visible = downloaded > 0
            self._export_audio_btn.disabled = downloaded == 0
        if getattr(self, "_repair_tags_btn", None) is not None:
            self._repair_tags_btn.visible = downloaded > 0
            self._repair_tags_btn.disabled = downloaded == 0
        if getattr(self, "_covers_btn", None) is not None:
            self._covers_btn.visible = downloaded > 0
            self._covers_btn.disabled = downloaded == 0
        self._select_mode_btn.disabled = total == 0

    _on_repair_tags = playlist_detail_downloads._on_repair_tags
    _on_export_audios = playlist_detail_downloads._on_export_audios
    _on_find_covers = playlist_detail_downloads._on_find_covers
    _on_export_list_click = playlist_detail_downloads._on_export_list_click
    _download_recovered_track = playlist_detail_downloads._download_recovered_track
    _open_track_recovery = playlist_detail_downloads._open_track_recovery
    _download_single_track = playlist_detail_downloads._download_single_track

    def _record_recent(self) -> None:
        try:
            settings_store.record_recent_playlist(self.summary.platform, self.summary.id)
        except Exception:
            pass
        if self.player_bar is not None:
            self.player_bar._source_playlist = self.summary

    def refresh_surface_style(self, *, update: bool = True) -> None:
        self._sticky_bar.refresh_surface_style(update=update)

    def _on_play_all(self, _e=None) -> None:
        """Reproduce la playlist: locales en disco y, con streaming activo, también las remotas."""
        tracks, with_remote = self._playable_context()
        pb = self.player_bar
        if with_remote and pb is not None and hasattr(pb, "play_tracks"):
            n = pb.play_tracks(tracks, start_index=0, include_remote=True)
            if n:
                self._record_recent()
                notify(self._page_ref, tn("playlist_detail.notify.playing_one", "playlist_detail.notify.playing_other", n))
            return
        items = [(t.source_path, t) for t in tracks if self._track_has_file(t)]
        if not items:
            notify(self._page_ref, t("playlist_detail.notify.no_files_on_disk"), kind="error")
            return
        if pb is not None and hasattr(pb, "play_files"):
            pb.play_files(items, start_index=0)
            self._record_recent()
            notify(self._page_ref, tn("playlist_detail.notify.playing_one", "playlist_detail.notify.playing_other", len(items)))
        elif pb is not None and hasattr(pb, "play_file"):
            pb.play_file(items[0][0])
            self._record_recent()

    def _on_shuffle_play(self, _e=None) -> None:
        """Carga la playlist o carpeta en modo aleatorio."""
        playable_tracks, with_remote = self._playable_context()
        if not playable_tracks:
            notify(self._page_ref, t("playlist_detail.notify.no_files_on_disk"), kind="error")
            return
        pb = self.player_bar
        if pb is None or not hasattr(pb, "play_tracks"):
            return
        n = pb.play_tracks(playable_tracks, include_remote=with_remote, shuffle=True)
        if n:
            if with_remote:
                self._record_recent()
            notify(self._page_ref, tn("playlist_detail.notify.playing_shuffle_one", "playlist_detail.notify.playing_shuffle_other", n))

    # ── Selección múltiple y acciones por lote ─────────────────────────

    _reset_selection_state = playlist_detail_selection._reset_selection_state

    def selected_tracks(self) -> list[Track]:
        """Devuelve las pistas seleccionadas preservando su orden en la lista."""
        return [t for t in self._tracks if id(t) in self._selected_ids]

    @staticmethod
    def _apply_row_visual_state(row: ft.Container, *, selected: bool, hovering: bool = False) -> None:
        apply_row_visual_state(row, selected=selected, hovering=hovering)

    set_selection_mode = playlist_detail_selection.set_selection_mode

    def _toggle_selection_mode(self) -> None:
        self.set_selection_mode(not self._selection_mode)

    toggle_track_selection = playlist_detail_selection.toggle_track_selection
    _start_selection_with = playlist_detail_selection._start_selection_with

    def _visible_tracks(self) -> list[Track]:
        return filter_tracks(self._tracks, self._search_query)

    _on_search_change = playlist_detail_selection._on_search_change
    _clear_search = playlist_detail_selection._clear_search
    _render_visible_tracks = playlist_detail_selection._render_visible_tracks
    select_all = playlist_detail_selection.select_all
    _on_select_all_change = playlist_detail_selection._on_select_all_change
    _sync_selection_ui = playlist_detail_selection._sync_selection_ui
    _on_batch_play = playlist_detail_selection._on_batch_play
    _on_batch_enqueue = playlist_detail_selection._on_batch_enqueue
    _on_batch_download = playlist_detail_selection._on_batch_download

    # ── Acciones contextuales por pista ────────────────────────────────

    def _enqueue_single_track(self, track: Track) -> None:
        pb = self.player_bar
        if pb is None:
            return
        if track.source_path and os.path.isfile(track.source_path):
            if hasattr(pb, "enqueue_file"):
                if pb.enqueue_file(track.source_path, track=track, play_now=False):
                    notify(self._page_ref, t("playlist_detail.notify.enqueued_single", name=track.name))
                return
        if hasattr(pb, "enqueue_track"):
            if pb.enqueue_track(track):
                notify(self._page_ref, t("playlist_detail.notify.enqueued_single", name=track.name))
            return
        notify(self._page_ref, t("playlist_detail.notify.file_not_found"), kind="error")

    def _toggle_favorite_track(self, track: Track) -> None:
        from services import favorites_store

        try:
            marked = favorites_store.toggle_favorite_track(track)
        except Exception as exc:
            notify(self._page_ref, t("player.bar.favorite_error", error=exc), kind="error")
            return
        pb = self.player_bar
        if pb is not None:
            # El corazón de la barra puede estar mostrando esta misma pista.
            for name in ("_sync_ui", "_notify_listeners"):
                if callable(getattr(pb, name, None)):
                    getattr(pb, name)()
        key = "player.bar.favorite_added" if marked else "player.bar.favorite_removed"
        notify(self._page_ref, t(key, title=track.name))

    def _flow_service(self):
        from services.flow import FlowService

        insights = getattr(self.app_state, "insights", None)
        flow = getattr(insights, "flow", None)
        return flow if flow is not None else FlowService()

    def _hide_track_in_flow(self, track: Track) -> None:
        async def _run() -> None:
            flow = self._flow_service()
            changed = await asyncio.to_thread(flow.set_feedback, "hidden", track, active=True)
            if changed:
                notify(self._page_ref, t("flow.feedback.hidden", song=track.name))

        self._page_ref.run_task(_run)

    def _exclude_artist_in_flow(self, artist: str) -> None:
        if not artist:
            return

        async def _run() -> None:
            flow = self._flow_service()
            changed = await asyncio.to_thread(flow.set_artist_excluded, artist, active=True)
            if changed:
                notify(self._page_ref, t("flow.profile.artist_excluded_notice", artist=artist))

        self._page_ref.run_task(_run)

    def _exclude_album_in_flow(self, album: str, artist: str = "") -> None:
        if not album:
            return

        async def _run() -> None:
            flow = self._flow_service()
            changed = await asyncio.to_thread(flow.set_album_excluded, album, artist, active=True)
            if changed:
                notify(self._page_ref, t("flow.profile.album_excluded_notice", album=album))

        self._page_ref.run_task(_run)

    def _managed_download_paths(self) -> list[str]:
        from engine.download_paths import is_path_inside_dir
        from services.library_state import _resolve_managed_download_root

        base = _resolve_managed_download_root()
        seen: set[str] = set()
        paths: list[str] = []
        for tr in self._tracks:
            sp = str(getattr(tr, "source_path", "") or "").strip()
            if not sp or not self._has_file_by_id.get(id(tr), True):
                continue
            if not is_path_inside_dir(sp, base):
                continue
            key = os.path.normcase(os.path.realpath(sp))
            if key not in seen:
                seen.add(key)
                paths.append(sp)
        return paths

    def _release_player_if_active(self, paths: list[str]) -> bool:
        pb = self.player_bar
        cur = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
        if cur is None or not paths:
            return False
        cur_path = str(getattr(cur, "path", "") or getattr(getattr(cur, "track", None), "source_path", "") or "")
        if not cur_path or getattr(cur, "is_stream", False):
            return False
        try:
            cur_real = os.path.normcase(os.path.realpath(cur_path))
            targets = {os.path.normcase(os.path.realpath(p)) for p in paths if p}
        except OSError:
            return False
        if cur_real not in targets:
            return False
        stop_fn = getattr(pb, "stop", None) or getattr(pb, "_stop_playback", None)
        if callable(stop_fn):
            stop_fn()
            return True
        return False

    def _delete_downloaded_track(self, track: Track) -> None:
        from services.library_state import delete_downloaded_track

        sp = str(getattr(track, "source_path", "") or "").strip()
        if not sp:
            return

        async def _run() -> None:
            if self._release_player_if_active([sp]):
                await asyncio.sleep(0.05)
            deleted = await asyncio.to_thread(delete_downloaded_track, sp)
            if not deleted:
                notify(self._page_ref, t("downloads.delete.none_deleted"), kind="warn")
                return
            track.source_path = ""
            self._has_file_by_id[id(track)] = False
            if self._is_local and not self._is_manifest:
                self._tracks = [tr for tr in self._tracks if tr is not track]
                self.summary.track_count = len(self._tracks)
                self._count.value = tn(
                    "playlist_detail.header.tracks_one",
                    "playlist_detail.header.tracks_other",
                    len(self._tracks),
                )
            self._update_header_play_count(self._has_file_by_id)
            if not self._unmounted and not self._loading:
                self._render_visible_tracks(update_ui=True)
            if self.library_state is not None and callable(getattr(self.library_state, "notify", None)):
                self.library_state.notify()
            notify(self._page_ref, t("downloads.delete.deleted_one"))

        self._page_ref.run_task(_run)

    def _confirm_delete_downloaded_collection(self, paths: list[str]) -> None:
        from services.library_state import delete_downloaded_tracks

        if not paths:
            return
        dlg_ref: list[ft.AlertDialog] = []

        def _close(_e=None) -> None:
            if dlg_ref:
                close_dialog(self._page_ref, dlg_ref[0])

        def _confirm(_e=None) -> None:
            _close()

            async def _run() -> None:
                if self._release_player_if_active(paths):
                    await asyncio.sleep(0.05)
                removed = await asyncio.to_thread(delete_downloaded_tracks, paths)
                if removed <= 0:
                    notify(self._page_ref, t("downloads.delete.none_deleted"), kind="warn")
                    return
                deleted_keys = {os.path.normcase(os.path.realpath(p)) for p in paths if p and not os.path.isfile(p)}
                kept: list[Track] = []
                for tr in self._tracks:
                    sp = str(getattr(tr, "source_path", "") or "").strip()
                    if sp and os.path.normcase(os.path.realpath(sp)) in deleted_keys:
                        tr.source_path = ""
                        self._has_file_by_id[id(tr)] = False
                        if self._is_local and not self._is_manifest:
                            continue
                    kept.append(tr)
                self._tracks = kept
                self.summary.track_count = len(self._tracks)
                self._count.value = tn(
                    "playlist_detail.header.tracks_one",
                    "playlist_detail.header.tracks_other",
                    len(self._tracks),
                )
                self._update_header_play_count(self._has_file_by_id)
                if not self._unmounted and not self._loading:
                    self._render_visible_tracks(update_ui=True)
                if self.library_state is not None and callable(getattr(self.library_state, "notify", None)):
                    self.library_state.notify()
                notify(
                    self._page_ref,
                    tn("downloads.delete.deleted_one", "downloads.delete.deleted_other", removed),
                )

            self._page_ref.run_task(_run)

        body = tn("downloads.delete.confirm_body_one", "downloads.delete.confirm_body_other", len(paths))
        dlg = app_dialog(
            title=t("downloads.delete.confirm_title"),
            content=app_text(body, size=12, color=TEXT_MUTED),
            actions=[
                dialog_action(t("config.connections.sign_out.cancel"), _close, kind="muted"),
                dialog_action(t("downloads.delete.confirm_btn"), _confirm, kind="danger"),
            ],
            page=self._page_ref,
        )
        dlg_ref.append(dlg)
        show_dialog(self._page_ref, dlg)

    def _remove_track_from_manifest(self, track: Track, display_index: int) -> None:
        from engine.local_manifests import remove_track_from_manifest

        if not self._is_manifest:
            return
        try:
            real_idx: int | None = next(i for i, tr in enumerate(self._tracks) if tr is track)
        except StopIteration:
            real_idx = max(0, display_index - 1) if display_index > 0 else None

        async def _run() -> None:
            _manifest, removed = await asyncio.to_thread(
                remove_track_from_manifest,
                self.summary.id,
                index=real_idx,
                track_id=str(getattr(track, "id", "") or "") or None,
            )
            if not removed:
                return
            self._tracks = [tr for tr in self._tracks if tr is not track]
            self._has_file_by_id.pop(id(track), None)
            self._selected_ids.discard(id(track))
            self.summary.track_count = len(self._tracks)
            self._count.value = tn(
                "playlist_detail.header.tracks_one",
                "playlist_detail.header.tracks_other",
                len(self._tracks),
            )
            self._update_header_play_count(self._has_file_by_id)
            if not self._unmounted and not self._loading:
                self._render_visible_tracks(update_ui=True)
            if self.library_state is not None and callable(getattr(self.library_state, "notify", None)):
                self.library_state.notify()
            notify(self._page_ref, t("playlist_detail.notify.removed_from_playlist", name=track.name))

        self._page_ref.run_task(_run)

    def _play_next_track(self, track: Track) -> None:
        pb = self.player_bar
        if pb is None:
            return
        has_file = bool(track.source_path and os.path.isfile(track.source_path))
        if not has_file and hasattr(pb, "play_next"):
            if pb.play_next(track):
                notify(self._page_ref, t("playlist_detail.notify.play_next", name=track.name))
            return
        if not has_file:
            notify(self._page_ref, t("playlist_detail.notify.file_not_found"), kind="error")
            return
        if not hasattr(pb, "enqueue_file"):
            if hasattr(pb, "play_next") and pb.play_next(track):
                notify(self._page_ref, t("playlist_detail.notify.play_next", name=track.name))
            return
        q = getattr(pb, "queue", None)
        had_current = q is not None and getattr(q, "current", None) is not None
        if not pb.enqueue_file(track.source_path, track=track, play_now=False):
            return
        if had_current and q is not None and hasattr(pb, "move_queue_item"):
            abs_target = os.path.abspath(track.source_path)
            ordered = q.ordered_tracks()
            idx = next(
                (i for i, item in enumerate(ordered) if item.path == abs_target or item.track is track),
                -1,
            )
            cur_pos = getattr(q, "pos", -1)
            if idx >= 0 and cur_pos >= 0 and idx != cur_pos and idx != cur_pos + 1:
                dest = cur_pos + 1 if idx > cur_pos else cur_pos
                pb.move_queue_item(idx, dest)
        notify(self._page_ref, t("playlist_detail.notify.play_next", name=track.name))

    def _add_track_to_playlist(self, track: Track) -> None:
        from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog

        show_add_to_playlist_dialog(
            self._page_ref,
            [track],
            app_state=self.app_state,
            library_state=getattr(self, "library_state", None),
        )

    def _edit_track_metadata(self, track: Track) -> None:
        if not self._has_disk_file(track):
            notify(self._page_ref, t("playlist_detail.notify.file_not_found"), kind="error")
            return
        from ui.dialogs.metadata_editor import open_metadata_editor_dialog

        open_metadata_editor_dialog(
            self._page_ref,
            track,
            on_saved=self._on_track_metadata_saved,
            service=self.service,
        )

    def _on_track_metadata_saved(self, _track: Track) -> None:
        """Refresca las filas visibles tras editar una pista."""
        if not self._unmounted and not self._loading:
            self._render_visible_tracks(update_ui=True)

    def _track_context_actions(self, track: Track, index: int, action_icon: ft.Control | None = None) -> list[ContextMenuAction]:
        actions = build_track_context_actions(self, track, index, action_icon)
        if self._track_has_file(track):
            edit_action = ContextMenuAction(
                t("playlist_detail.menu.edit_metadata"),
                icon=PIcons.PENCIL_SIMPLE,
                on_click=lambda: self._edit_track_metadata(track),
            )
            insert_at = next(
                (i + 1 for i, act in enumerate(actions) if act.label == t("playlist_detail.menu.show_in_folder")),
                len(actions),
            )
            actions.insert(insert_at, edit_action)
        return actions

    def _stream_single_track(self, track: Track) -> None:
        """Reproduce una pista remota por streaming con la playlist completa en la cola."""
        pb = self.player_bar
        if pb is None:
            return
        self._record_recent()
        if hasattr(pb, "play_tracks"):
            tracks, _with_remote = self._playable_context()
            if track in tracks:
                async def _run_ctx() -> None:
                    notify(self._page_ref, t("playlist_detail.notify.resolving_audio", name=track.name))
                    pb.play_tracks(tracks, start_index=tracks.index(track), include_remote=True)

                try:
                    self._page_ref.run_task(_run_ctx)
                except Exception:
                    if spawn_task(_run_ctx()) is None:
                        notify(self._page_ref, t("playlist_detail.notify.remote_play_error"), kind="error")
                return
        if not hasattr(pb, "play_remote_track"):
            return

        async def _run() -> None:
            notify(self._page_ref, t("playlist_detail.notify.resolving_audio", name=track.name))
            await pb.play_remote_track(track)

        try:
            self._page_ref.run_task(_run)
        except Exception:
            if spawn_task(_run()) is None:
                notify(self._page_ref, t("playlist_detail.notify.remote_play_error"), kind="error")

    def _play_single_track(self, track: Track, index: int) -> None:
        """Reproduce una sola pista local en el reproductor encolando la lista."""
        if not track.source_path or not os.path.isfile(track.source_path):
            notify(self._page_ref, t("playlist_detail.notify.file_not_found"), kind="error")
            return
        self._record_recent()
        pb = self.player_bar
        tracks, with_remote = self._playable_context()
        if with_remote and pb is not None and hasattr(pb, "play_tracks") and track in tracks:
            pb.play_tracks(tracks, start_index=tracks.index(track), include_remote=True)
            return
        items = [(t.source_path, t) for t in self._tracks if t.source_path and os.path.isfile(t.source_path)]
        if self.player_bar is not None and hasattr(self.player_bar, "play_files") and items:
            try:
                start_idx = next(i for i, (p, _t) in enumerate(items) if p == track.source_path)
            except StopIteration:
                start_idx = max(0, min(len(items) - 1, index - 1))
            self.player_bar.play_files(items, start_index=start_idx)
        elif self.player_bar is not None and hasattr(self.player_bar, "play_file"):
            self.player_bar.play_file(track.source_path)

    def _open_track(self, track: Track) -> None:
        """Pista local → reproducir si hay archivo; si no, abrir explorador. Plataforma → su URL."""
        if self._is_local and track.source_path and os.path.isfile(track.source_path):
            self._play_single_track(track, 1)
        elif self._is_local and track.source_path:
            open_in_file_manager(track.source_path)
        else:
            self._launch(track.source_url or "")

    def _build_track_row(self, track: Track, index: int, *, has_file: Optional[bool] = None) -> ft.Container:
        """Fila Biblioteca construida vía ``playlist_detail_rows.build_detail_track_row``."""
        return build_detail_track_row(self, track, index, has_file=has_file)
