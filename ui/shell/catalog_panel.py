"""ui/shell/catalog_panel.py — Panel y controlador de búsqueda en catálogo (Canciones/Álbumes/Artistas)."""

from __future__ import annotations

import flet as ft

from core.i18n import t, tn
from core.models import LoadState, Track, TransferState
from core.state import AppState
from ui.components.surfaces import reserve_overlay
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    _section_label,
    app_dialog,
    app_text_field,
    dialog_action,
    app_text,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon_button
from ui.theme.tokens import (
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    FS_META,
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


def _catalog_thumb(img_url: str, *, box: int = 44, radius: int | None = None, icon_size: int = 18) -> ft.Container:
    from ui.theme import tokens as _tok

    eff_r = _tok.RADIUS_ART if radius is None else radius
    return ft.Container(
        width=box,
        height=box,
        border_radius=eff_r,
        bgcolor=SKELETON_DARK,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(img_url, box=box, icon_size=icon_size),
    )


class CatalogController:
    """Controlador de búsqueda en catálogo para ``PlaylistManagerUI``."""

    def __init__(self, ui) -> None:
        self._ui = ui
        self._request_id = 0
        self._source = ""
        self._artist_detail: tuple[str, str, dict] | None = None
        self._debounce_task = None

    def build_catalog_panel(self) -> ft.Container:
        """Panel de búsqueda en catálogo con pestañas Canciones/Álbumes/Artistas (2.11)."""
        ui = self._ui
        self._source_title = ft.Text(
            font_family=FONT_HEADLINE_BOLD,
            expand=True,
        )
        ui._catalog_query_field = app_text_field(
            hint_text=t("manage.catalog.search_hint"),
            prefix_icon=PIcons.MAGNIFYING_GLASS,
            expand=True,
            height=40,
            dense=True,
            clearable=True,
            on_change=self._on_catalog_query_change,
            on_submit=self._on_catalog_search_submit,
        )
        # Conservamos la referencia oculta para compatibilidad de callbacks/tests;
        # la búsqueda se dispara al escribir (debounce) o con Enter, igual que en Buscar.
        ui._catalog_run_btn = _ghost_btn(
            t("manage.catalog.search_btn"),
            PIcons.MAGNIFYING_GLASS,
            self._on_catalog_search_submit,
            height=40,
        )
        ui._catalog_run_btn.visible = False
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
        from ui.mobile import is_compact as _is_compact_cat

        _compact_cat = _is_compact_cat(getattr(ui, "page", None))
        ui._catalog_tabs = app_segmented_toggle(
            [
                ("songs", t("manage.catalog.tab_songs")),
                ("albums", t("manage.catalog.tab_albums")),
                ("artists", t("manage.catalog.tab_artists")),
            ],
            "songs",
            on_change=self._on_catalog_tab_change,
            height=38,
            expand=True,
            text_size=10 if _compact_cat else 11,
            item_padding_h=8 if _compact_cat else SPACE_3,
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
            height=36,
        )
        ui._catalog_detail_bar = ft.Container(
            visible=False,
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_2),
            content=ft.Column(
                [
                    ft.Row(
                        [
                            _ghost_btn(t("manage.catalog.back"), PIcons.ARROW_LEFT, lambda _: self._on_catalog_back(), height=36),
                            ui._catalog_detail_title,
                        ],
                        spacing=SPACE_2,
                    ),
                    ui._catalog_detail_load_btn,
                ],
                spacing=SPACE_2,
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
            scroll=ft.ScrollMode.ALWAYS,
            padding=ft.Padding.only(bottom=12),
        )
        ui._catalog_results_lv._compact_parent_reserves = True
        reserve_overlay(ui._catalog_results_lv, ui.page)
        return ft.Container(
            visible=False,
            expand=True,
            bgcolor=ft.Colors.TRANSPARENT,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.all(SPACE_3),
            content=ft.Column(
                [
                    ft.Row([self._source_title, ui._catalog_close_btn], spacing=SPACE_2),
                    ft.Row(
                        [ui._catalog_query_field],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row([ui._catalog_tabs], spacing=0),
                    ui._catalog_status,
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
        self._request_id += 1
        ui._catalog_open = target
        if target:
            self._sync_catalog_source(reset=True)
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

    def _sync_catalog_source(self, *, reset: bool = False) -> None:
        ui = self._ui
        source = ui.state.source
        if not reset and source == self._source:
            return
        from ui.shell.sidebar import _source_label

        self._source = source
        self._request_id += 1
        has_catalog = source in AppState.PLATFORMS
        self._source_title.value = t("manage.catalog.source_title", source=_source_label(source))
        ui._catalog_query_field.disabled = not has_catalog
        ui._catalog_run_btn.disabled = not has_catalog
        ui._catalog_tabs.visible = has_catalog
        ui._catalog_detail_bar.visible = False
        ui._catalog_results = []
        ui._catalog_detail_stack.clear()
        self._artist_detail = None
        ui._catalog_results_lv.controls.clear()
        ui._catalog_status.value = t(
            "manage.catalog.status_initial" if has_catalog else "manage.catalog.local_source"
        )

    def _request_is_current(self, request_id: int, source: str) -> bool:
        ui = self._ui
        return ui._catalog_open and request_id == self._request_id and source == ui.state.source

    def _on_catalog_tab_change(self, e) -> None:
        ui = self._ui
        ui._catalog_tab = e.control.value
        self._request_id += 1
        ui._catalog_results = []
        ui._catalog_detail_stack.clear()
        self._artist_detail = None
        ui._catalog_detail_bar.visible = False
        ui._catalog_results_lv.controls.clear()
        if (ui._catalog_query_field.value or "").strip():
            ui.page.run_task(self._on_catalog_search_submit)
        else:
            ui._catalog_status.value = t("manage.catalog.status_write_term")
            safe_update(ui._catalog_panel)

    def _on_catalog_query_change(self, _e=None) -> None:
        import asyncio
        from ui.components.widgets import spawn_task

        ui = self._ui
        if self._debounce_task and not self._debounce_task.done():
            self._debounce_task.cancel()
        query = (ui._catalog_query_field.value or "").strip()
        if len(query) < 2:
            if not query:
                self._request_id += 1
                ui._catalog_results = []
                ui._catalog_detail_stack.clear()
                self._artist_detail = None
                ui._catalog_detail_bar.visible = False
                ui._catalog_results_lv.controls.clear()
                ui._catalog_status.value = t("manage.catalog.status_initial")
                safe_update(ui._catalog_panel)
            return

        async def _debounced() -> None:
            try:
                await asyncio.sleep(0.45)
            except asyncio.CancelledError:
                return
            if (ui._catalog_query_field.value or "").strip() == query:
                await self._on_catalog_search_submit()

        self._debounce_task = spawn_task(_debounced())

    async def _on_catalog_search_submit(self, _=None) -> None:
        ui = self._ui
        if ui.state.source not in AppState.PLATFORMS:
            return
        query = (ui._catalog_query_field.value or "").strip()
        if not query:
            ui._catalog_status.value = t("manage.catalog.status_enter_text")
            safe_update(ui._catalog_status)
            return
        await ui._run_catalog_search(query, kind=ui._catalog_tab)

    async def _run_catalog_search(self, query: str, *, kind: str = "songs") -> None:
        ui = self._ui
        plat = ui.state.source
        if not ui._catalog_open or plat not in AppState.PLATFORMS:
            return
        self._request_id += 1
        request_id = self._request_id
        ui._catalog_results_lv.controls.clear()
        service = getattr(ui.state, "service", None)
        ui._catalog_detail_stack.clear()
        self._artist_detail = None
        if hasattr(ui, "_catalog_detail_bar"):
            ui._catalog_detail_bar.visible = False
        ui._catalog_status.value = t(
            "manage.catalog.status_searching",
            kind=t(f"manage.catalog.kind_{kind}"),
            platform=plat,
        )
        safe_update(ui._catalog_panel)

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
            if self._request_is_current(request_id, plat):
                ui._catalog_status.value = t("manage.catalog.search_error", platform=plat, error=exc)
                safe_update(ui._catalog_status)
            return

        if not self._request_is_current(request_id, plat):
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
            lv.controls.append(self._build_catalog_row(item, kind, platform))
        safe_update(ui._catalog_panel)

    def _build_catalog_row(self, item: dict, kind: str, platform: str) -> ft.Container:
        ui = self._ui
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
                _primary_btn(
                    t("manage.sidebar.load_btn"),
                    PIcons.PLAYLIST,
                    lambda _, track=tr, p=platform: self._request_catalog_load([track], track.name, p),
                    height=30,
                ),
            ]
            actions[0].tooltip = t("manage.catalog.load_in_manage")
        elif kind == "albums":
            actions = [
                _ghost_btn(
                    t("manage.catalog.view_album"),
                    PIcons.DISC,
                    lambda _, aid=item_id, aname=name, p=platform: ui.page.run_task(
                        self._open_catalog_album, p, aid, aname
                    ),
                    height=30,
                ),
            ]
        elif kind == "artists":
            actions = [
                _ghost_btn(
                    t("manage.catalog.view_artist"),
                    PIcons.MUSIC_NOTES,
                    lambda _, arid=item_id, arname=name, p=platform: ui.page.run_task(
                        self._open_catalog_artist, p, arid, arname
                    ),
                    height=30,
                ),
            ]

        row_body: ft.Control = ft.Row(
            [thumb, info, *actions],
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        return ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.6, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            content=row_body,
        )

    async def _open_catalog_album(
        self, platform: str, album_id: str, fallback_name: str = ""
    ) -> None:
        ui = self._ui
        if not ui._catalog_open or platform != ui.state.source:
            return
        self._request_id += 1
        request_id = self._request_id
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
            if self._request_is_current(request_id, platform):
                ui._snack(t("manage.catalog.album_load_error", error=exc), error=True)
            return
        if not self._request_is_current(request_id, platform):
            return
        title = str(getattr(meta, "name", "") or fallback_name or t("manage.catalog.album_default"))
        self._push_catalog_detail(platform)
        self._artist_detail = None
        self._render_catalog_tracks_detail(
            title=title, platform=platform, tracks=list(tracks or [])
        )

    async def _open_catalog_artist(
        self, platform: str, artist_id: str, fallback_name: str = ""
    ) -> None:
        ui = self._ui
        if not ui._catalog_open or platform != ui.state.source:
            return
        self._request_id += 1
        request_id = self._request_id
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
            if self._request_is_current(request_id, platform):
                ui._snack(t("manage.catalog.artist_load_error", error=exc), error=True)
            return
        if not self._request_is_current(request_id, platform):
            return
        self._push_catalog_detail(platform)
        self._render_catalog_artist_detail(platform, fallback_name, overview)

    def _push_catalog_detail(self, platform: str) -> None:
        ui = self._ui
        if ui._catalog_detail_bar.visible and self._artist_detail is not None:
            ui._catalog_detail_stack.append({"artist_detail": self._artist_detail})
            return
        ui._catalog_detail_stack.append(
            {
                "kind": "results",
                "tab": ui._catalog_tab,
                "platform": platform,
                "results": list(ui._catalog_results),
            }
        )

    def _render_catalog_artist_detail(self, platform: str, fallback_name: str, overview: dict) -> None:
        ui = self._ui
        self._artist_detail = (platform, fallback_name, overview)
        artist_info = overview.get("artist")
        if isinstance(artist_info, dict):
            artist_name = str(artist_info.get("name") or fallback_name or t("manage.catalog.artist_default"))
        else:
            artist_name = str(artist_info or fallback_name or t("manage.catalog.artist_default"))
        top_tracks = list(overview.get("top_tracks") or [])
        albums = list(overview.get("albums") or [])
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
                lv.controls.append(self._build_catalog_track_row(tr, idx))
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
                                    lambda _, a_id=aid, a_name=aname, p=platform: ui.page.run_task(
                                        self._open_catalog_album, p, a_id, a_name
                                    ),
                                    height=30,
                                ),
                            ],
                            spacing=SPACE_3,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    )
                )
        lv.controls.append(_section_label(t("manage.catalog.related_artists_section")))
        related_artists = overview.get("related_artists") or []
        if related_artists:
            lv.controls.extend(
                self._build_catalog_row(item, "artists", platform) for item in related_artists
            )
        else:
            lv.controls.append(app_text(t("manage.catalog.related_artists_empty"), size=FS_META, color=TEXT_MUTED))
        ui._catalog_status.value = tn(
            "manage.catalog.artist_tracks_one",
            "manage.catalog.artist_tracks_other",
            len(top_tracks),
            artist=artist_name,
        )
        safe_update(ui._catalog_panel)

    def _build_catalog_track_row(self, tr: Track, idx: int) -> ft.Container:
        return ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.6, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
            content=ft.Row(
                [
                    ft.Text(str(idx), size=11, color=TEXT_MUTED, font_family=mono_family("regular"), width=24),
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
                    ft.Text(tr.duration or "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")),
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
            lv.controls.append(self._build_catalog_track_row(tr, idx))
        ui._catalog_status.value = tn(
            "manage.catalog.tracks_count_one",
            "manage.catalog.tracks_count_other",
            len(tracks),
        )
        safe_update(ui._catalog_panel)

    def _on_catalog_back(self) -> None:
        self._request_id += 1
        ui = self._ui
        if not ui._catalog_detail_stack:
            ui._catalog_detail_bar.visible = False
            safe_update(ui._catalog_panel)
            return
        prev = ui._catalog_detail_stack.pop()
        if "artist_detail" in prev:
            self._render_catalog_artist_detail(*prev["artist_detail"])
            return
        self._artist_detail = None
        ui._catalog_detail_bar.visible = False
        self._render_catalog_results(
            prev.get("results") or [],
            kind=str(prev.get("tab") or ui._catalog_tab),
            platform=str(prev.get("platform") or ui.state.source),
        )

    def _on_catalog_detail_load(self) -> None:
        ui = self._ui
        tracks = list(getattr(ui, "_catalog_detail_tracks", []) or [])
        if not tracks:
            ui._snack(t("manage.catalog.no_tracks_to_load"), error=True)
            return
        self._request_catalog_load(
            tracks,
            ui._catalog_detail_title_str or t("manage.catalog.catalog_default"),
            ui._catalog_detail_platform,
        )

    def _request_catalog_load(self, tracks: list[Track], title: str, source: str) -> None:
        ui = self._ui
        state = ui.state
        request_id = self._request_id

        def load() -> None:
            if not self._request_is_current(request_id, source):
                return
            if state.transfer_state == TransferState.RUNNING:
                ui._snack(t("dialogs.transfer_helpers.transfer_busy"), error=True)
                return
            self._load_catalog_tracks_into_gestion(
                tracks, title, platform=source, preserve_destination=True,
            )

        if not state.tracks:
            load()
            return

        playlist_id = state.playlist_id

        async def confirm(_e) -> None:
            if dlg.open:
                ui._close_dlg(dlg)
                if state.playlist_id == playlist_id:
                    load()

        async def cancel(_e) -> None:
            ui._close_dlg(dlg)

        dlg = app_dialog(
            t("manage.catalog.replace_title"),
            app_text(t("manage.catalog.replace_message", current=state.playlist_name, new=title)),
            [
                dialog_action(t("dialogs.common.cancel"), cancel, kind="muted"),
                dialog_action(t("manage.catalog.load_in_manage"), confirm),
            ],
        )
        show_dialog(ui.page, dlg)

    def _load_catalog_tracks_into_gestion(
        self, tracks: list[Track], title: str, *, platform: str = "", preserve_destination: bool = False
    ) -> None:
        ui = self._ui
        ui._completion_snack_shown = False
        ui._pm_cleared_for_load = True
        if hasattr(ui, "_telemetry"):
            ui._telemetry.clear_postmortem()
        ui.state.load_local_tracks(
            tracks, playlist_name=title or t("manage.catalog.catalog_default"),
            preserve_destination=preserve_destination,
        )
        ui._toggle_catalog_panel(False)
        ui._snack(
            tn(
                "manage.catalog.loaded_into_manage_one",
                "manage.catalog.loaded_into_manage_other",
                len(tracks),
                source=platform or t("manage.catalog.catalog_source_fallback"),
            )
        )
