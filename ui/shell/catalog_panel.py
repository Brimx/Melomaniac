"""ui/shell/catalog_panel.py — Panel y controlador de búsqueda en catálogo (Canciones/Álbumes/Artistas)."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t, tn
from core.models import LoadState, Track, TransferState
from core.state import AppState
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    _section_label,
    app_text_field,
    organize_dropdown,
    safe_update,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_LIST,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    FS_META,
    ON_ACCENT,
    RADIUS_SHARP,
    RADIUS_SM,
    SKELETON_DARK,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def _catalog_thumb(img_url: str, *, box: int = 44, radius: int = RADIUS_SM, icon_size: int = 18) -> ft.Container:
    return ft.Container(
        width=box,
        height=box,
        border_radius=radius,
        bgcolor=SKELETON_DARK,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(img_url, box=box, icon_size=icon_size),
    )


class CatalogController:
    """Controlador de búsqueda en catálogo para ``PlaylistManagerUI``."""

    def __init__(self, ui) -> None:
        self._ui = ui

    def build_catalog_panel(self) -> ft.Container:
        """Panel de búsqueda en catálogo con pestañas Canciones/Álbumes/Artistas (2.11)."""
        ui = self._ui
        default_plat = (
            ui.state.source
            if ui.state.source in AppState.PLATFORMS
            else AppState.PLATFORMS[0]
        )
        ui._catalog_platform_dd = organize_dropdown(
            [(p, p) for p in AppState.PLATFORMS],
            default_plat,
            t("manage.catalog.platform_label"),
            width=170,
            height=38,
            on_select=self._on_catalog_platform_change,
        )
        ui._catalog_query_field = app_text_field(
            hint_text=t("manage.catalog.search_hint"),
            prefix_icon=PIcons.MAGNIFYING_GLASS,
            expand=True,
            height=38,
            clearable=True,
            on_submit=lambda _: asyncio.create_task(self._on_catalog_search_submit()),
        )
        ui._catalog_run_btn = _primary_btn(
            t("manage.catalog.search_btn"),
            PIcons.MAGNIFYING_GLASS,
            lambda _: asyncio.create_task(self._on_catalog_search_submit()),
            height=38,
        )
        ui._catalog_close_btn = app_icon_button(
            glyph=PIcons.X,
            icon_color=TEXT_MUTED,
            hover_color_icon=TEXT_PRIMARY,
            size=16,
            tooltip=t("manage.catalog.close_tooltip"),
            on_click=lambda _: ui._toggle_catalog_panel(False),
            width=32,
            height=32,
        )
        from ui.components.widgets import app_segmented_toggle

        ui._catalog_tabs = app_segmented_toggle(
            [
                ("songs", t("manage.catalog.tab_songs")),
                ("albums", t("manage.catalog.tab_albums")),
                ("artists", t("manage.catalog.tab_artists")),
            ],
            "songs",
            on_change=self._on_catalog_tab_change,
            height=34,
        )

        ui._catalog_detail_title = ft.Text(
            "",
            size=13,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            expand=True,
        )
        ui._catalog_detail_load_btn = _primary_btn(
            t("manage.catalog.load_in_manage"),
            PIcons.PLAYLIST,
            lambda _: ui._on_catalog_detail_load(),
            height=32,
        )
        ui._catalog_detail_dl_btn = _ghost_btn(
            t("manage.actions.download"),
            PIcons.DOWNLOAD_SIMPLE,
            lambda _: self._on_catalog_detail_download(),
            height=32,
        )
        ui._catalog_detail_add_btn = _ghost_btn(
            t("manage.catalog.add_to_playlist"),
            PIcons.PLUS,
            lambda _: asyncio.create_task(self._on_catalog_detail_add()),
            height=32,
        )
        ui._catalog_detail_bar = ft.Container(
            visible=False,
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_2),
            content=ft.Row(
                [
                    _ghost_btn(t("manage.catalog.back"), PIcons.ARROW_LEFT, lambda _: self._on_catalog_back(), height=32),
                    ui._catalog_detail_title,
                    ui._catalog_detail_load_btn,
                    ui._catalog_detail_dl_btn,
                    ui._catalog_detail_add_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        ui._catalog_status = ft.Text(
            t("manage.catalog.status_initial"),
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        ui._catalog_results_lv = ft.ListView(
            spacing=SPACE_2,
            expand=True,
            padding=ft.Padding.only(bottom=12),
        )
        return ft.Container(
            visible=False,
            expand=True,
            bgcolor=BG_LIST,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.all(SPACE_3),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            ui._catalog_platform_dd,
                            ui._catalog_query_field,
                            ui._catalog_run_btn,
                            ui._catalog_close_btn,
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        [ui._catalog_tabs, ft.Container(expand=True), ui._catalog_status],
                        spacing=SPACE_3,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ui._catalog_detail_bar,
                    ui._catalog_results_lv,
                ],
                spacing=SPACE_3,
                expand=True,
            ),
        )

    def _on_toggle_catalog_search(self, _=None) -> None:
        self._ui._toggle_catalog_panel(not getattr(self._ui, "_catalog_open", False))

    def _toggle_catalog_panel(self, open_panel: bool | None = None) -> None:
        ui = self._ui
        target = (
            not getattr(ui, "_catalog_open", False)
            if open_panel is None
            else bool(open_panel)
        )
        ui._catalog_open = target
        has_ready = (
            getattr(ui.state, "load_state", LoadState.IDLE) == LoadState.READY
            and len(getattr(ui.state, "tracks", []) or []) > 0
        )
        if hasattr(ui, "_catalog_panel"):
            ui._catalog_panel.visible = target
        if hasattr(ui, "_col_headers"):
            ui._col_headers.visible = has_ready and not target
        if hasattr(ui, "_contextual_bar"):
            ui._contextual_bar.visible = has_ready and not target
        if hasattr(ui, "_list_area"):
            ui._list_area.visible = not target
        if getattr(ui, "_mode_bar", None) is not None:
            has_transform = bool(
                getattr(ui.state, "segments", {})
                or getattr(ui.state, "show_dual", False)
                or getattr(ui.state, "dual_mode", "lista") in ("doble", "preview")
            )
            ui._mode_bar.visible = bool(has_transform and not target)
        layout = getattr(ui, "_layout", None)
        if layout is not None and hasattr(layout, "_apply_contextual_actions_state"):
            from ui.shell.main_layout import compute_contextual_actions_state

            layout._apply_contextual_actions_state(compute_contextual_actions_state(ui.state))
        try:
            panel = getattr(ui, "_panel_gestion", None) or getattr(ui, "_content", None)
            if not safe_update(panel):
                ui.page.update()
        except Exception:
            pass

    def _on_catalog_platform_change(self, _e=None) -> None:
        query = (getattr(self._ui._catalog_query_field, "value", "") or "").strip()
        if query:
            asyncio.create_task(self._on_catalog_search_submit())

    def _on_catalog_tab_change(self, e) -> None:
        ui = self._ui
        try:
            val = (
                list(e.control.selected)[0]
                if hasattr(e.control, "selected") and e.control.selected
                else e.control.value
            )
        except Exception:
            val = getattr(e.control, "value", "songs")
        if val not in ("songs", "albums", "artists"):
            return
        ui._catalog_tab = val
        ui._catalog_detail_stack.clear()
        if hasattr(ui, "_catalog_detail_bar"):
            ui._catalog_detail_bar.visible = False
        query = (getattr(ui._catalog_query_field, "value", "") or "").strip()
        if query:
            asyncio.create_task(self._on_catalog_search_submit())
        else:
            ui._catalog_results_lv.controls.clear()
            ui._catalog_status.value = t("manage.catalog.status_write_term")
            safe_update(ui._catalog_panel)

    async def _on_catalog_search_submit(self, _=None) -> None:
        ui = self._ui
        query = (getattr(ui._catalog_query_field, "value", "") or "").strip()
        if not query:
            ui._catalog_status.value = t("manage.catalog.status_enter_text")
            safe_update(ui._catalog_status)
            return
        platform = str(getattr(ui._catalog_platform_dd, "value", "") or AppState.PLATFORMS[0])
        kind = getattr(ui, "_catalog_tab", "songs")
        await ui._run_catalog_search(query, kind=kind, platform=platform)

    async def _run_catalog_search(
        self, query: str, *, kind: str = "songs", platform: str = ""
    ) -> None:
        ui = self._ui
        plat = platform or AppState.PLATFORMS[0]
        service = getattr(ui.state, "service", None)
        ui._catalog_detail_stack.clear()
        if hasattr(ui, "_catalog_detail_bar"):
            ui._catalog_detail_bar.visible = False
        ui._catalog_status.value = t(
            "manage.catalog.status_searching",
            kind=t(f"manage.catalog.kind_{kind}"),
            platform=plat,
        )
        safe_update(ui._catalog_status)

        if service is None:
            ui._catalog_status.value = t("manage.catalog.service_unavailable")
            safe_update(ui._catalog_status)
            return

        results: list[dict] = []
        search_catalog = getattr(service, "search_catalog", None)
        try:
            if callable(search_catalog):
                results = list(await search_catalog(plat, query, kind=kind, limit=20) or [])
            elif kind == "songs" and callable(getattr(service, "search_candidates", None)):
                cands = await service.search_candidates(plat, query, limit=20)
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
                ui._catalog_results_lv.controls.clear()
                ui._catalog_status.value = t("manage.catalog.search_unavailable")
                safe_update(ui._catalog_panel)
                return
        except Exception as exc:  # pylint: disable=broad-exception-caught
            ui._catalog_status.value = t("manage.catalog.search_error", platform=plat, error=exc)
            safe_update(ui._catalog_status)
            return

        ui._catalog_results = results
        self._render_catalog_results(results, kind=kind, platform=plat)

    def _render_catalog_results(
        self, results: list[dict], *, kind: str, platform: str
    ) -> None:
        ui = self._ui
        lv = ui._catalog_results_lv
        lv.controls.clear()
        if not results:
            ui._catalog_status.value = t("manage.catalog.no_results", platform=platform)
            safe_update(ui._catalog_panel)
            return
        ui._catalog_status.value = tn(
            "manage.catalog.results_one",
            "manage.catalog.results_other",
            len(results),
            platform=platform,
        )
        for item in results:
            item_id = str(item.get("id") or "")
            name = str(item.get("name") or t("manage.catalog.untitled"))
            subtitle = str(item.get("subtitle") or item.get("artist") or "")
            img_url = str(item.get("img_url") or "")
            thumb = _catalog_thumb(img_url, box=44, radius=8, icon_size=18)
            info = ft.Column(
                [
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
                spacing=SPACE_1,
                expand=True,
            )
            actions: list[ft.Control] = []
            if kind == "songs":
                tr = item.get("track")
                if not isinstance(tr, Track):
                    tr = Track(
                        id=item_id,
                        name=name,
                        artist=str(item.get("artist") or subtitle),
                        album="",
                        duration="",
                        platform=platform,
                        img_url=img_url,
                        source_url=str(item.get("external_url") or ""),
                    )
                actions = [
                    _ghost_btn(
                        t("manage.sidebar.load_btn"),
                        PIcons.PLAYLIST,
                        lambda _, track=tr, p=platform: self._load_catalog_tracks_into_gestion(
                            [track], track.name, platform=p
                        ),
                        height=30,
                    ),
                    _ghost_btn(
                        t("manage.actions.download"),
                        PIcons.DOWNLOAD_SIMPLE,
                        lambda _, track=tr: self._download_catalog_tracks([track], track.name),
                        height=30,
                    ),
                    _ghost_btn(
                        t("manage.catalog.add_btn"),
                        PIcons.PLUS,
                        lambda _, track=tr: self._open_unified_add_dialog([track]),
                        height=30,
                    ),
                ]
                from ui.components.context_menu import (
                    ContextMenuAction,
                    build_context_menu_button,
                    wrap_with_context_menu,
                )

                def _song_ctx_actions(track=tr, p=platform) -> list[ContextMenuAction]:
                    pb = getattr(ui, "player_bar", None)
                    ctx_items: list[ContextMenuAction] = []
                    if pb is not None:
                        ctx_items.extend([
                            ContextMenuAction(
                                t("components.song_row.action_play"),
                                icon=PIcons.PLAY,
                                on_click=lambda tr_=track: ui._on_row_play(tr_),
                            ),
                            ContextMenuAction(
                                t("components.song_row.action_play_next"),
                                icon=PIcons.SKIP_FORWARD,
                                on_click=lambda tr_=track: ui._on_row_play_next(tr_),
                            ),
                            ContextMenuAction(
                                t("components.song_row.action_add_queue"),
                                icon=PIcons.QUEUE,
                                on_click=lambda tr_=track: ui._on_row_enqueue(tr_),
                            ),
                        ])
                    ctx_items.extend([
                        ContextMenuAction(
                            t("components.song_row.action_add_playlist"),
                            icon=PIcons.PLAYLIST,
                            on_click=lambda tr_=track: self._open_unified_add_dialog([tr_]),
                        ),
                        ContextMenuAction(
                            t("components.song_row.action_download"),
                            icon=PIcons.DOWNLOAD_SIMPLE,
                            on_click=lambda tr_=track: self._download_catalog_tracks([tr_], tr_.name),
                        ),
                        ContextMenuAction(
                            t("manage.catalog.load_in_manage"),
                            icon=PIcons.ARROWS_LEFT_RIGHT,
                            on_click=lambda tr_=track, pl_=p: self._load_catalog_tracks_into_gestion(
                                [tr_], tr_.name, platform=pl_
                            ),
                        ),
                    ])
                    return ctx_items

                actions.append(
                    build_context_menu_button(
                        _song_ctx_actions,
                        width=28,
                        height=28,
                        icon_size=16,
                        title=tr.name,
                        get_page=lambda: ui.page,
                    )
                )
            elif kind == "albums":
                actions = [
                    _ghost_btn(
                        t("manage.catalog.view_album"),
                        PIcons.DISC,
                        lambda _, aid=item_id, aname=name, p=platform: asyncio.create_task(
                            ui._open_catalog_album(p, aid, aname)
                        ),
                        height=30,
                    ),
                ]
            elif kind == "artists":
                actions = [
                    _ghost_btn(
                        t("manage.catalog.view_artist"),
                        PIcons.MUSIC_NOTES,
                        lambda _, arid=item_id, arname=name, p=platform: asyncio.create_task(
                            ui._open_catalog_artist(p, arid, arname)
                        ),
                        height=30,
                    ),
                ]

            row_body: ft.Control = ft.Row(
                [thumb, info, *actions],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            if kind == "songs":
                row_body = wrap_with_context_menu(
                    row_body,
                    _song_ctx_actions,
                    title=name,
                    get_page=lambda: ui.page,
                )
            lv.controls.append(
                ft.Container(
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(0.6, BORDER_MUTED),
                    border_radius=RADIUS_SHARP,
                    padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                    content=row_body,
                )
            )
        safe_update(ui._catalog_panel)

    def _open_unified_add_dialog(self, tracks: list[Track]) -> None:
        from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog

        ui = self._ui
        show_add_to_playlist_dialog(
            ui.page,
            tracks,
            app_state=ui.state,
            library_state=getattr(ui, "library_state", None),
        )

    async def _open_catalog_album(
        self, platform: str, album_id: str, fallback_name: str = ""
    ) -> None:
        ui = self._ui
        service = getattr(ui.state, "service", None)
        fetch_fn = getattr(service, "fetch_album_tracks", None) if service is not None else None
        if not callable(fetch_fn):
            ui._snack(t("manage.catalog.album_detail_unavailable"), error=True)
            return
        ui._catalog_status.value = t("manage.catalog.loading_album", name=fallback_name or album_id)
        safe_update(ui._catalog_status)
        try:
            meta, tracks = await fetch_fn(platform, album_id)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            ui._snack(t("manage.catalog.album_load_error", error=exc), error=True)
            return
        title = str(getattr(meta, "name", "") or fallback_name or t("manage.catalog.album_default"))
        ui._catalog_detail_stack.append(
            {
                "kind": "results",
                "tab": ui._catalog_tab,
                "platform": platform,
                "results": list(ui._catalog_results),
            }
        )
        self._render_catalog_tracks_detail(
            title=title, platform=platform, tracks=list(tracks or [])
        )

    async def _open_catalog_artist(
        self, platform: str, artist_id: str, fallback_name: str = ""
    ) -> None:
        ui = self._ui
        service = getattr(ui.state, "service", None)
        fetch_fn = getattr(service, "fetch_artist_overview", None) if service is not None else None
        if not callable(fetch_fn):
            ui._snack(t("manage.catalog.artist_detail_unavailable"), error=True)
            return
        ui._catalog_status.value = t("manage.catalog.loading_artist", name=fallback_name or artist_id)
        safe_update(ui._catalog_status)
        try:
            overview = await fetch_fn(platform, artist_id) or {}
        except Exception as exc:  # pylint: disable=broad-exception-caught
            ui._snack(t("manage.catalog.artist_load_error", error=exc), error=True)
            return
        artist_info = overview.get("artist")
        if isinstance(artist_info, dict):
            artist_name = str(artist_info.get("name") or fallback_name or t("manage.catalog.artist_default"))
        else:
            artist_name = str(artist_info or fallback_name or t("manage.catalog.artist_default"))
        top_tracks = list(overview.get("top_tracks") or [])
        albums = list(overview.get("albums") or [])

        ui._catalog_detail_stack.append(
            {
                "kind": "results",
                "tab": ui._catalog_tab,
                "platform": platform,
                "results": list(ui._catalog_results),
            }
        )
        ui._catalog_detail_tracks = top_tracks
        ui._catalog_detail_title_str = f"Top · {artist_name}"
        ui._catalog_detail_platform = platform
        ui._catalog_detail_title.value = t(
            "manage.catalog.artist_detail_title",
            artist=artist_name,
            top_count=len(top_tracks),
            album_count=len(albums),
        )
        ui._catalog_detail_bar.visible = True
        lv = ui._catalog_results_lv
        lv.controls.clear()
        if top_tracks:
            lv.controls.append(_section_label(t("manage.catalog.top_songs_section")))
            for idx, tr in enumerate(top_tracks, 1):
                lv.controls.append(self._build_catalog_track_row(tr, idx, platform))
        if albums:
            lv.controls.append(_section_label(t("manage.catalog.albums_section")))
            for alb in albums:
                aid = str(alb.get("id") or "")
                aname = str(alb.get("name") or t("manage.catalog.album_default"))
                asub = str(alb.get("subtitle") or alb.get("artist") or "")
                lv.controls.append(
                    ft.Container(
                        bgcolor=BG_SURFACE,
                        border=ft.Border.all(0.6, BORDER_MUTED),
                        border_radius=RADIUS_SHARP,
                        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                        content=ft.Row(
                            [
                                _catalog_thumb(str(alb.get("img_url") or ""), box=40, radius=8, icon_size=16),
                                ft.Column(
                                    [
                                        ft.Text(aname, size=12, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                                        ft.Text(asub, size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT),
                                    ],
                                    spacing=SPACE_1,
                                    expand=True,
                                ),
                                _ghost_btn(
                                    t("manage.catalog.open_album"),
                                    PIcons.DISC,
                                    lambda _, a_id=aid, a_name=aname, p=platform: asyncio.create_task(
                                        ui._open_catalog_album(p, a_id, a_name)
                                    ),
                                    height=30,
                                ),
                            ],
                            spacing=SPACE_3,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    )
                )
        ui._catalog_status.value = tn(
            "manage.catalog.artist_tracks_one",
            "manage.catalog.artist_tracks_other",
            len(top_tracks),
            artist=artist_name,
        )
        safe_update(ui._catalog_panel)

    def _build_catalog_track_row(self, tr: Track, idx: int, platform: str) -> ft.Container:
        ui = self._ui
        return ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.6, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            content=ft.Row(
                [
                    ft.Text(str(idx), size=11, color=TEXT_MUTED, font_family=mono_family("light"), width=24),
                    _catalog_thumb(tr.img_url, box=38, radius=6, icon_size=16),
                    ft.Column(
                        [
                            ft.Text(
                                tr.name,
                                size=12,
                                color=TEXT_PRIMARY,
                                font_family=FONT_HEADLINE,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            ft.Text(
                                tr.artist,
                                size=FS_META,
                                color=TEXT_MUTED,
                                font_family=FONT_TEXT,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                        ],
                        spacing=SPACE_0,
                        expand=True,
                    ),
                    ft.Text(tr.duration or "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")),
                    _ghost_btn(
                        t("manage.actions.download"),
                        PIcons.DOWNLOAD_SIMPLE,
                        lambda _, track=tr: self._download_catalog_tracks([track], track.name),
                        height=28,
                    ),
                    _ghost_btn(
                        t("manage.catalog.add_btn"),
                        PIcons.PLUS,
                        lambda _, track=tr: asyncio.create_task(
                            ui._open_add_to_playlist_dialog([track])
                        ),
                        height=28,
                    ),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    def _render_catalog_tracks_detail(
        self, *, title: str, platform: str, tracks: list[Track]
    ) -> None:
        ui = self._ui
        ui._catalog_detail_tracks = list(tracks)
        ui._catalog_detail_title_str = title
        ui._catalog_detail_platform = platform
        ui._catalog_detail_title.value = tn(
            "manage.catalog.detail_title_one",
            "manage.catalog.detail_title_other",
            len(tracks),
            title=title,
        )
        ui._catalog_detail_bar.visible = True
        lv = ui._catalog_results_lv
        lv.controls.clear()
        for idx, tr in enumerate(tracks, 1):
            lv.controls.append(self._build_catalog_track_row(tr, idx, platform))
        ui._catalog_status.value = tn(
            "manage.catalog.tracks_count_one",
            "manage.catalog.tracks_count_other",
            len(tracks),
        )
        safe_update(ui._catalog_panel)

    def _on_catalog_back(self) -> None:
        ui = self._ui
        if not ui._catalog_detail_stack:
            ui._catalog_detail_bar.visible = False
            safe_update(ui._catalog_panel)
            return
        prev = ui._catalog_detail_stack.pop()
        ui._catalog_detail_bar.visible = False
        self._render_catalog_results(
            prev.get("results") or [],
            kind=str(prev.get("tab") or ui._catalog_tab),
            platform=str(prev.get("platform") or AppState.PLATFORMS[0]),
        )

    def _on_catalog_detail_load(self) -> None:
        ui = self._ui
        tracks = list(getattr(ui, "_catalog_detail_tracks", []) or [])
        if not tracks:
            ui._snack(t("manage.catalog.no_tracks_to_load"), error=True)
            return
        self._load_catalog_tracks_into_gestion(
            tracks,
            ui._catalog_detail_title_str or t("manage.catalog.catalog_default"),
            platform=ui._catalog_detail_platform,
        )

    def _on_catalog_detail_download(self) -> None:
        ui = self._ui
        tracks = list(getattr(ui, "_catalog_detail_tracks", []) or [])
        if not tracks:
            ui._snack(t("manage.catalog.no_tracks_to_download"), error=True)
            return
        self._download_catalog_tracks(tracks, ui._catalog_detail_title_str or t("manage.catalog.catalog_default"))

    async def _on_catalog_detail_add(self) -> None:
        ui = self._ui
        tracks = list(getattr(ui, "_catalog_detail_tracks", []) or [])
        if not tracks:
            ui._snack(t("manage.catalog.no_tracks_to_add"), error=True)
            return
        await ui._open_add_to_playlist_dialog(tracks)

    def _load_catalog_tracks_into_gestion(
        self, tracks: list[Track], title: str, *, platform: str = ""
    ) -> None:
        ui = self._ui
        ui._completion_snack_shown = False
        ui._pm_cleared_for_load = True
        if hasattr(ui, "_telemetry"):
            ui._telemetry.clear_postmortem()
        ui.state.load_local_tracks(list(tracks), playlist_name=title or t("manage.catalog.catalog_default"))
        ui._toggle_catalog_panel(False)
        ui._snack(
            tn(
                "manage.catalog.loaded_into_manage_one",
                "manage.catalog.loaded_into_manage_other",
                len(tracks),
                source=platform or t("manage.catalog.catalog_source_fallback"),
            )
        )

    def _download_catalog_tracks(self, tracks: list[Track], title: str) -> None:
        ui = self._ui
        was_running = getattr(ui.state, "download_state", None) == TransferState.RUNNING
        from services import settings_store

        platforms = {t.platform for t in tracks if getattr(t, "platform", "")}
        ui.state.download_tracks(
            list(tracks),
            destination_dir=settings_store.get_download_dir(),
            playlist_name=title or "",
            platform=platforms.pop() if len(platforms) == 1 else "",
        )
        ui._snack(
            tn("manage.actions.batch_queued_one", "manage.actions.batch_queued_other", len(tracks))
            if was_running
            else tn("manage.actions.batch_downloading_one", "manage.actions.batch_downloading_other", len(tracks))
        )
