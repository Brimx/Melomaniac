"""ui/views/home_view.py — Inicio 3.1: hero compacto 176 px, Continuar, Conexiones y Recientes con lomo obi."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import os
from typing import Any, Callable, Optional

import flet as ft

from core.i18n import t, tn
from core.library_models import PlaylistSummary
from core.models import Track
from services import settings_store
from services.ui_hibernation import remember_scroll
from ui.components.surfaces import reserve_header, reserve_overlay
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    apply_paper_relief,
    fmt_ms,
    safe_update,
    mini_view,
)
from ui.shell.nav_rail import FLOW_MODULE_IDX, SYNC_MODULE_IDX
from ui.theme.fonts import (
    FONT_HEADLINE_BOLD,
    FONT_HEADLINE_MEDIUM,
    FONT_TEXT,
    brand_family,
    mono_family,
)
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_META,
    FS_PAGE,
    FS_SEC,
    FS_SM,
    HOME_CONTINUAR_ART,
    HOME_HERO_H,
    MOBILE_TOUCH_TARGET,
    PAPER_BG,
    PAPER_LIFT,
    PAPER_LIFT_SM,
    RADIUS_PILL,
    RADIUS_SHARP,
    SEAL_COLOR,
    SPACE_0,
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
from ui.views import home_recents, home_recommendations

_PLATFORM_META: tuple[tuple[str, str, str | None], ...] = (
    ("YouTube Music", PIcons.YOUTUBE_LOGO, None),
    ("Apple Music", PIcons.APPLE_LOGO, "Apple Music"),
    ("Spotify", PIcons.SPOTIFY_LOGO, "Spotify"),
)


def _greeting_for_hour(hour: int | None = None) -> str:
    h = datetime.now().hour if hour is None else hour
    if 5 <= h < 12:
        base = t("home.greeting.morning")
    elif 12 <= h < 20:
        base = t("home.greeting.afternoon")
    else:
        base = t("home.greeting.evening")
    try:
        nick = settings_store.get_profile_nick()
    except Exception:
        nick = ""
    if nick:
        clean = base.rstrip(".!?¡¿ ")
        return f"{clean}, {nick}."
    return base


def _section_header(num: str, title: str, trailing: ft.Control | None = None) -> ft.Container:
    controls: list[ft.Control] = []
    if num:
        controls.append(
            ft.Text(
                num,
                size=FS_META,
                color=ACCENT,
                font_family=mono_family("regular"),
                no_wrap=True,
            )
        )
    controls.append(
        ft.Text(
            title,
            size=FS_SEC,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_MEDIUM,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )
    )
    if trailing is not None:
        controls.append(trailing)
    return ft.Container(
        content=ft.Row(
            controls=controls,
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.only(bottom=SPACE_2),
        border=ft.Border.only(bottom=ft.BorderSide(0.8, BORDER_MUTED)),
    )


class HomeView(ft.Container):
    """Vista Inicio (3.1): hero compacto, Continuar, Conexiones y Recientes con obi."""

    # Su lista empieza bajo la cabecera móvil de cristal (ver MobileShell).
    scrolls_under_header = True

    def __init__(
        self,
        page: ft.Page,
        app_state: Any,
        *,
        library_state: Any = None,
        player_bar: Any = None,
        on_navigate: Optional[Callable[[int], None]] = None,
        on_open_playlist: Optional[Callable[[PlaylistSummary], None]] = None,
        on_open_album: Optional[Callable[[str, str, str], None]] = None,
        on_open_artist: Optional[Callable[[str, str], None]] = None,
        on_open_wizard: Optional[Callable[[Optional[str]], None]] = None,
        on_new_sync: Optional[Callable[[], None]] = None,
        on_import_favorites: Optional[Callable[[], None]] = None,
        on_create_playlist: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(expand=True, bgcolor=ft.Colors.TRANSPARENT)
        self._page_ref = page
        self.app_state = app_state
        self.library_state = library_state
        self.player_bar = player_bar
        self._on_navigate = on_navigate
        self._on_open_playlist = on_open_playlist
        self._on_open_album = on_open_album
        self._on_open_artist = on_open_artist
        self._on_open_wizard = on_open_wizard
        self._on_new_sync = on_new_sync
        self._on_import_favorites = on_import_favorites
        self._on_create_playlist = on_create_playlist
        self._home_dirty = False
        self._disposed = False
        self._recs_loading = False
        self._recs_dirty = True
        self._recs_gen = 0
        self._last_recs_inputs_sig: tuple | None = None
        self._last_recs_at: float = 0.0
        self._station_loading = False
        self._subscribed_lib = None
        self._subscribed_player = None
        self._last_playback: dict[str, Any] | None = self._load_last_playback()
        self._last_cont_cover_key: tuple[str, int, int] | None = None
        self._last_favorites_sig: tuple | None = None
        self._last_recents_sig: tuple | None = None
        self._last_foryou_sig: tuple | None = None
        self._last_rotation_sig: tuple | None = None
        self._last_releases_sig: tuple | None = None
        self._resolved_track_covers: dict[str, str] = {}

        self._build_ui()
        self._bind_sources()
        self.refresh(update=False)

    # ── Suscripciones y ciclo de vida ──────────────────────────────────

    def _bind_sources(self) -> None:
        if self.app_state is not None and hasattr(self.app_state, "subscribe"):
            self.app_state.subscribe(self._on_external_change)
        try:
            from services import favorites_store
            favorites_store.subscribe(self._on_external_change)
        except Exception:
            pass
        self.set_library_state(self.library_state)
        self.set_player_bar(self.player_bar)

    def dispose(self) -> None:
        """Libera suscripciones globales para evitar fugas al reconstruir la vista."""
        self._disposed = True
        try:
            from services import favorites_store
            favorites_store.unsubscribe(self._on_external_change)
        except Exception:
            pass
        if self.app_state is not None and hasattr(self.app_state, "unsubscribe"):
            try:
                self.app_state.unsubscribe(self._on_external_change)
            except Exception:
                pass
        if self._subscribed_lib is not None and hasattr(self._subscribed_lib, "unsubscribe"):
            try:
                self._subscribed_lib.unsubscribe(self._on_external_change)
            except Exception:
                pass
            self._subscribed_lib = None
        if self._subscribed_player is not None:
            if hasattr(self._subscribed_player, "unsubscribe"):
                try:
                    self._subscribed_player.unsubscribe(self._on_player_change)
                except Exception:
                    pass
            if hasattr(self._subscribed_player, "unsubscribe_position"):
                try:
                    self._subscribed_player.unsubscribe_position(self._on_player_position)
                except Exception:
                    pass
            self._subscribed_player = None

    def set_library_state(self, library_state: Any) -> None:
        if library_state is self._subscribed_lib:
            return
        self.library_state = library_state
        if library_state is not None and hasattr(library_state, "subscribe"):
            library_state.subscribe(self._on_external_change)
            self._subscribed_lib = library_state

    def set_player_bar(self, player_bar: Any) -> None:
        if player_bar is self._subscribed_player:
            return
        if self._subscribed_player is not None:
            if hasattr(self._subscribed_player, "unsubscribe"):
                self._subscribed_player.unsubscribe(self._on_player_change)
            if hasattr(self._subscribed_player, "unsubscribe_position"):
                self._subscribed_player.unsubscribe_position(self._on_player_position)
        self.player_bar = player_bar
        if player_bar is not None:
            if hasattr(player_bar, "subscribe"):
                player_bar.subscribe(self._on_player_change)
            if hasattr(player_bar, "subscribe_position"):
                player_bar.subscribe_position(self._on_player_position)
            self._subscribed_player = player_bar

    def did_mount(self) -> None:
        super().did_mount()
        self._disposed = False
        if self.player_bar is not None and self._subscribed_player is None:
            self.set_player_bar(self.player_bar)
        if getattr(self, "_home_dirty", False):
            self.refresh(update=True)

    def will_unmount(self) -> None:
        self._disposed = True
        self._persist_last_playback()
        if self._subscribed_player is not None:
            if hasattr(self._subscribed_player, "unsubscribe"):
                self._subscribed_player.unsubscribe(self._on_player_change)
            if hasattr(self._subscribed_player, "unsubscribe_position"):
                self._subscribed_player.unsubscribe_position(self._on_player_position)
            self._subscribed_player = None
        super().will_unmount()

    def _on_external_change(self) -> None:
        if not self.visible or mini_view(self._page_ref) is not None:
            self._home_dirty = True
            return
        self.refresh(update=True)

    def _on_player_change(self) -> None:
        self._capture_last_playback(persist=True)
        if not self.visible or mini_view(self._page_ref) is not None:
            self._home_dirty = True
            return
        self._sync_continuar(update=True)

    def _on_player_position(self, pos_ms: int, dur_ms: int) -> None:
        if self._last_playback is not None:
            self._last_playback["position_ms"] = int(pos_ms or 0)
            self._last_playback["duration_ms"] = int(dur_ms or 0)
        if not self.visible or mini_view(self._page_ref) is not None:
            return
        self._sync_progress_bar(pos_ms, dur_ms, update=True)

    # ── Construcción estática ──────────────────────────────────────────

    def _build_ui(self) -> None:
        self._hero = self._build_hero()

        from ui.mobile import is_compact

        compact_home = is_compact(self._page_ref)
        cont_art_sz = 76 if compact_home else HOME_CONTINUAR_ART
        self._cont_art_sz = cont_art_sz
        cont_ico_sz = 26 if compact_home else 32
        self._last_cont_cover_key = ("", cont_art_sz, cont_ico_sz)
        # 01 Continuar reproducción (2 hojas apiladas a 3 px y 6 px + canto 2 px)
        self._cont_cover_wrap = ft.Container(
            width=cont_art_sz,
            height=cont_art_sz,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for("", box=cont_art_sz, icon_size=cont_ico_sz),
        )
        self._cont_kicker = ft.Text(
            t("home.continue.kicker.idle"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
            style=ft.TextStyle(letter_spacing=1.2),
            no_wrap=True,
        )
        self._cont_title = ft.Text(
            t("home.continue.title.idle"),
            size=FS_SEC,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._cont_sub = ft.Text(
            t("home.continue.sub.initial"),
            size=FS_SM,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._cont_progress = ft.ProgressBar(
            value=0.0,
            height=2,
            color=ACCENT,
            bgcolor=BORDER_MUTED,
        )
        self._cont_pos_txt = ft.Text(
            "0:00", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")
        )
        self._cont_dur_txt = ft.Text(
            "0:00", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")
        )
        self._cont_primary_btn = _primary_btn(
            t("home.continue.btn.resume"),
            PIcons.PLAY,
            self._on_continuar_click,
            height=34,
        )
        self._cont_scene_btn = _ghost_btn(
            t("home.continue.btn.scene"),
            PIcons.ARROW_SQUARE_OUT,
            self._on_open_scene,
            height=34,
        )
        self._cont_scene_btn.visible = False

        self._platter_card = ft.Container(
            bgcolor=BG_PANEL,
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.all(SPACE_3),
            content=ft.Row(
                controls=[
                    self._cont_cover_wrap,
                    ft.Column(
                        controls=[
                            self._cont_kicker,
                            self._cont_title,
                            self._cont_sub,
                            ft.Container(height=2),
                            self._cont_progress,
                            ft.Row(
                                controls=[
                                    self._cont_pos_txt,
                                    ft.Container(expand=True),
                                    self._cont_dur_txt,
                                ],
                                spacing=SPACE_0,
                            ),
                            ft.Container(height=2),
                            ft.Row(
                                controls=[self._cont_primary_btn, self._cont_scene_btn],
                                spacing=SPACE_2,
                            ),
                        ],
                        spacing=SPACE_1,
                        expand=True,
                        tight=True,
                    ),
                ],
                spacing=SPACE_4,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        apply_paper_relief(
            self._platter_card,
            layers=2,
            lift=PAPER_LIFT,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )

        continuar_sec = ft.Column(
            controls=[
                _section_header("", t("home.section.continue")),
                self._platter_card,
            ],
            spacing=SPACE_3,
            tight=True,
        )

        # Favoritos (playlists y pistas marcadas)
        self._favorites_row = ft.Row(
            spacing=SPACE_4,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        self._favorites_sec = ft.Column(
            controls=[
                _section_header(
                    "",
                    t("home.section.favorites"),
                    trailing=_ghost_btn(
                        t("home.btn.view_library"),
                        PIcons.HEART,
                        lambda _: self._go(1),
                        height=30,
                    ),
                ),
                self._favorites_row,
            ],
            spacing=SPACE_3,
            tight=True,
            visible=False,
        )

        # Para ti (Flow Familiar / canciones de tus propias playlists)
        self._foryou_row = ft.Row(
            spacing=SPACE_4,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        self._foryou_sec = ft.Column(
            controls=[
                _section_header(
                    "",
                    t("flow.for_you"),
                    trailing=_ghost_btn(
                        t("home.btn.view_flow"),
                        PIcons.ARROW_RIGHT,
                        lambda _: self._go(FLOW_MODULE_IDX),
                        height=30,
                    ),
                ),
                self._foryou_row,
            ],
            spacing=SPACE_3,
            tight=True,
            visible=False,
        )

        # En rotación (diferido desde insights local/cacheado)
        self._rotation_row = ft.Row(
            spacing=SPACE_4,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        self._rotation_sec = ft.Column(
            controls=[
                _section_header(
                    "",
                    t("flow.rotation"),
                    trailing=_ghost_btn(
                        t("home.btn.view_flow"),
                        PIcons.ARROW_RIGHT,
                        lambda _: self._go(FLOW_MODULE_IDX),
                        height=30,
                    ),
                ),
                self._rotation_row,
            ],
            spacing=SPACE_3,
            tight=True,
            visible=False,
        )

        # Nuevos lanzamientos (diferido desde insights local/cacheado)
        self._releases_row = ft.Row(
            spacing=SPACE_4,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        self._releases_sec = ft.Column(
            controls=[
                _section_header("", t("flow.releases")),
                self._releases_row,
            ],
            spacing=SPACE_3,
            tight=True,
            visible=False,
        )

        # Recientes (playlists + álbumes) con lomo obi
        self._recents_row = ft.Row(
            spacing=SPACE_4,
            scroll=ft.ScrollMode.AUTO,
            vertical_alignment=ft.CrossAxisAlignment.START,
        )
        self._recents_empty_box = ft.Container(
            bgcolor=BG_PANEL,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3 if compact_home else SPACE_4, vertical=SPACE_3),
            visible=False,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            app_icon(PIcons.DISC, size=20, color=TEXT_MUTED),
                            ft.Text(
                                t("home.recents.empty"),
                                size=FS_SM,
                                color=TEXT_MUTED,
                                font_family=FONT_TEXT,
                                expand=True,
                            ),
                        ],
                        spacing=SPACE_3,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    _ghost_btn(t("home.recents.btn.go_library"), PIcons.BOOKS, lambda _: self._go(1), height=30),
                ],
                spacing=SPACE_2,
                tight=True,
            )
            if compact_home
            else ft.Row(
                controls=[
                    app_icon(PIcons.DISC, size=20, color=TEXT_MUTED),
                    ft.Text(
                        t("home.recents.empty"),
                        size=FS_SM,
                        color=TEXT_MUTED,
                        font_family=FONT_TEXT,
                        expand=True,
                    ),
                    _ghost_btn(t("home.recents.btn.go_library"), PIcons.BOOKS, lambda _: self._go(1), height=30),
                ],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        self._recents_header = _section_header(
            "",
            t("home.section.recents"),
            trailing=_ghost_btn(
                t("home.btn.view_library"),
                PIcons.ARROW_RIGHT,
                lambda _: self._go(1),
                height=30,
            ),
        )
        recents_sec = ft.Column(
            controls=[
                self._recents_header,
                self._recents_empty_box,
                self._recents_row,
            ],
            spacing=SPACE_3,
            tight=True,
        )

        new_sync_card = self._quick_action_card(
            t("home.action.new_sync.title"),
            t("home.action.new_sync.sub_short" if compact_home else "home.action.new_sync.sub"),
            PIcons.LINK,
            self._on_new_sync_click,
        )
        self._new_sync_sub = new_sync_card.content.controls[1].controls[1]

        # Grid 2×2 de acciones directas útiles (no redundantes con el sidebar)
        self._quick_actions_grid = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        self._quick_action_card(
                            t("home.action.station.title"),
                            t("home.action.station.sub_short" if compact_home else "home.action.station.sub"),
                            PIcons.BROADCAST,
                            self._on_start_station,
                        ),
                        new_sync_card,
                    ],
                    spacing=SPACE_3,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    controls=[
                        self._quick_action_card(
                            t("home.action.import_favorites.title"),
                            t("home.action.import_favorites.sub_short" if compact_home else "home.action.import_favorites.sub"),
                            PIcons.HEART,
                            self._on_import_favorites_click,
                        ),
                        self._quick_action_card(
                            t("home.action.create_playlist.title"),
                            t("home.action.create_playlist.sub_short" if compact_home else "home.action.create_playlist.sub"),
                            PIcons.LIST_PLUS,
                            self._on_create_playlist_click,
                        ),
                    ],
                    spacing=SPACE_3,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=SPACE_3,
            tight=True,
        )

        from ui.mobile.shell import notify_mobile_scroll

        self._body = ft.ListView(
            scroll=ft.ScrollMode.ALWAYS,
            on_scroll=lambda e: notify_mobile_scroll(self._page_ref, e),
            scroll_interval=120,
            controls=[
                self._hero,
                ft.Container(
                    padding=ft.Padding.symmetric(
                        horizontal=SPACE_4 if compact_home else SPACE_5,
                        vertical=SPACE_4,
                    ),
                    content=ft.Column(
                        controls=[
                            continuar_sec,
                            self._quick_actions_grid,
                            recents_sec,
                            self._favorites_sec,
                            self._foryou_sec,
                            self._releases_sec,
                            self._rotation_sec,
                        ],
                        spacing=SPACE_4,
                        tight=True,
                    ),
                ),
            ],
            spacing=SPACE_0,
            padding=ft.Padding.only(bottom=SPACE_5),
            expand=True,
        )
        reserve_overlay(self._body, self._page_ref)
        remember_scroll(self._body)
        reserve_header(self._hero, self._page_ref)
        self.content = self._body

    def _build_hero(self) -> ft.Container:
        self._hero_kicker = ft.Text(
            t("home.hero.kicker"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
            style=ft.TextStyle(letter_spacing=1.4),
        )
        hanko = ft.Container(
            width=18,
            height=18,
            bgcolor=SEAL_COLOR,
            border_radius=RADIUS_SHARP,
            rotate=ft.Rotate(-0.07),
            alignment=ft.Alignment.CENTER,
            content=ft.Text(
                "音",
                size=11,
                color=PAPER_BG,
                font_family=brand_family("bold"),
            ),
        )
        self._hero_title = ft.Text(
            _greeting_for_hour(),
            size=FS_PAGE,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            no_wrap=True,
        )
        self._hero_status_txt = ft.Text(
            t("home.hero.ready"),
            size=FS_SM,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        self._conn_strip = ft.Row(
            spacing=SPACE_2,
            run_spacing=SPACE_2,
            wrap=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        from ui.mobile import is_compact

        compact = is_compact(self._page_ref)
        left = ft.Column(
            controls=[
                ft.Row([self._hero_kicker, hanko], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self._hero_title,
                self._hero_status_txt,
                self._conn_strip,
            ],
            spacing=SPACE_1,
            alignment=ft.MainAxisAlignment.END,
            tight=True,
            expand=True if not compact else None,
        )
        actions = ft.Row(
            controls=[
                _primary_btn(t("home.hero.btn.manage_playlist"), PIcons.ARROWS_LEFT_RIGHT, lambda _: self._go(0), height=34),
                _ghost_btn(t("home.hero.btn.library"), PIcons.BOOKS, lambda _: self._go(1), height=34),
            ],
            spacing=SPACE_2,
            run_spacing=SPACE_2,
            wrap=compact,
            vertical_alignment=ft.CrossAxisAlignment.END,
        )
        from ui.theme.tokens import ACCENT_HALO, is_light_theme

        # Sin textura propia: el degradado deja ver la general y se verían dos.
        hero_glow = ft.RadialGradient(
            center=ft.Alignment(0.75, -0.65),
            radius=1.35,
            colors=[
                ft.Colors.with_opacity(0.08 if is_light_theme() else 0.18, ACCENT),
                ft.Colors.with_opacity(0.03 if is_light_theme() else 0.06, ACCENT_HALO),
                ft.Colors.TRANSPARENT,
            ],
            stops=[0.0, 0.45, 1.0],
        )
        if compact:
            # En compacto MobileShell ya muestra el título «Inicio» y la barra
            # inferior expone Gestión/Biblioteca: ahorramos espacio vertical y
            # evitamos duplicación para dejar «Continuar» sobre el pliegue.
            raw_kicker = str(self._hero_kicker.value or "")
            if "·" in raw_kicker:
                self._hero_kicker.value = raw_kicker.split("·", 1)[0].strip()
            return ft.Container(
                bgcolor=BG_PANEL,
                gradient=hero_glow,
                padding=ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_3),
                border=ft.Border.only(bottom=ft.BorderSide(1.0, BORDER_LIGHT)),
                content=left,
            )
        return ft.Container(
            height=HOME_HERO_H,
            bgcolor=BG_PANEL,
            gradient=hero_glow,
            padding=ft.Padding.symmetric(horizontal=SPACE_5, vertical=SPACE_4),
            border=ft.Border.only(bottom=ft.BorderSide(1.0, BORDER_LIGHT)),
            content=ft.Row(
                controls=[left, actions],
                spacing=SPACE_4,
                vertical_alignment=ft.CrossAxisAlignment.END,
            ),
        )

    def _quick_action_card(
        self,
        title: str,
        subtitle: str,
        icon: str,
        on_click: Callable[[Any], None],
    ) -> ft.Container:
        card = ft.Container(
            expand=True,
            bgcolor=BG_PANEL,
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
            ink=True,
            on_click=on_click,
            content=ft.Row(
                controls=[
                    app_icon(icon, size=20, color=ACCENT),
                    ft.Column(
                        controls=[
                            ft.Text(
                                title,
                                size=FS_SM,
                                color=TEXT_PRIMARY,
                                font_family=FONT_HEADLINE_MEDIUM,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                            ft.Text(
                                subtitle,
                                size=FS_META,
                                color=TEXT_MUTED,
                                font_family=FONT_TEXT,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                        ],
                        spacing=2,
                        tight=True,
                        expand=True,
                    ),
                ],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        apply_paper_relief(
            card,
            layers=1,
            lift=PAPER_LIFT_SM,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )
        return card

    # ── Sincronización en memoria (cero I/O síncrono) ──────────────────

    def refresh(self, *, update: bool = True) -> None:
        self._home_dirty = False
        self._hero_title.value = _greeting_for_hour()
        self._sync_hero_status()
        self._sync_continuar(update=False)
        self._sync_connections(update=False)
        self._sync_favorites(update=False)
        self._sync_recents(update=False)
        self.sync_new_sync_card(update=False)
        if update:
            safe_update(self)
        self._schedule_home_recommendations()

    def _pending_reviews(self) -> int:
        count = getattr(self.app_state, "sync_reviews", 0)
        return count if isinstance(count, int) else 0

    def sync_new_sync_card(self, *, update: bool = True) -> None:
        """Con canciones por revisar, el acceso rápido lo dice y lleva a Sincronizaciones."""
        from ui.mobile import is_compact

        count = self._pending_reviews()
        if is_compact(self._page_ref):
            keys = ("home.action.new_sync.review_short_one", "home.action.new_sync.review_short_other")
            idle = "home.action.new_sync.sub_short"
        else:
            keys = ("home.action.new_sync.review_one", "home.action.new_sync.review_other")
            idle = "home.action.new_sync.sub"
        self._new_sync_sub.value = tn(*keys, count) if count else t(idle)
        if update:
            safe_update(self._new_sync_sub)

    def _sync_hero_status(self) -> None:
        s = self.app_state
        if s is None:
            return
        auth_ok = getattr(s, "auth_session_ok", {}) or {}
        pending = [p for p, ok in auth_ok.items() if ok is False]
        dl_total = int(getattr(s, "download_total", 0) or 0)
        dl_prog = int(getattr(s, "download_progress", 0) or 0)
        parts: list[str] = []
        if dl_total > dl_prog:
            parts.append(
                tn(
                    "home.hero.downloads_in_progress.one",
                    "home.hero.downloads_in_progress.other",
                    dl_total - dl_prog,
                )
            )
        if pending:
            parts.append(t("home.hero.session_check_needed", platforms=", ".join(pending)))
        self._hero_status_txt.value = (
            " · ".join(parts) if parts else t("home.hero.ready")
        )

    _load_last_playback = home_recents._load_last_playback
    _capture_last_playback = home_recents._capture_last_playback
    _persist_last_playback = home_recents._persist_last_playback
    _set_cont_cover = home_recents._set_cont_cover
    refresh_surface_style = home_recents._refresh_cont_backdrop
    _sync_continuar = home_recents._sync_continuar

    def _set_primary_btn_label(self, label: str, icon: str) -> None:
        from ui.components.widgets import set_button_text

        set_button_text(self._cont_primary_btn, label, icon=icon)

    def _sync_progress_bar(self, pos_ms: int, dur_ms: int, *, update: bool = True) -> None:
        frac = min(1.0, max(0.0, pos_ms / dur_ms)) if dur_ms > 0 else 0.0
        self._cont_progress.value = frac
        self._cont_pos_txt.value = fmt_ms(pos_ms)
        self._cont_dur_txt.value = fmt_ms(dur_ms)
        if update:
            safe_update(self._cont_progress)
            safe_update(self._cont_pos_txt)
            safe_update(self._cont_dur_txt)

    def _sync_connections(self, *, update: bool = True) -> None:
        from ui.mobile import is_compact

        compact = is_compact(self._page_ref)
        s = self.app_state
        auth_ok = getattr(s, "auth_session_ok", {}) or {}
        auth_hint = getattr(s, "auth_session_hint", {}) or {}
        conn_sig = (
            compact,
            tuple((plat, auth_ok.get(plat), str(auth_hint.get(plat) or "").strip()) for plat, _, _ in _PLATFORM_META),
        )
        if getattr(self, "_last_connections_sig", None) == conn_sig and self._conn_strip.controls:
            return
        self._last_connections_sig = conn_sig
        pills: list[ft.Control] = []
        for plat, icon_glyph, static_label in _PLATFORM_META:
            short_label = (
                t("home.connections.short.youtube")
                if static_label is None
                else static_label
            )
            ok = auth_ok.get(plat)
            hint = str(auth_hint.get(plat) or "").strip()
            for sep in (" · ", " — ", " - "):
                if hint.casefold().startswith((plat + sep).casefold()):
                    hint = hint[len(plat) + len(sep) :].strip()
                    break
            if ok is True:
                dot_color = SUCCESS
                status_label = t("home.connections.status.valid")
                sub = hint or t("home.connections.sub.active")
            elif ok is False:
                dot_color = WARNING
                status_label = t("home.connections.status.check")
                sub = hint or t("home.connections.sub.needs_check")
            else:
                dot_color = TEXT_MUTED
                status_label = t("home.connections.status.unverified")
                sub = hint or t("home.connections.sub.pending")

            pill_controls: list[ft.Control] = [
                app_icon(icon_glyph, size=14, color=TEXT_PRIMARY if ok else TEXT_MUTED),
                ft.Container(
                    width=6,
                    height=6,
                    border_radius=RADIUS_PILL,
                    bgcolor=dot_color,
                ),
            ]
            if not compact:
                pill_controls.append(
                    ft.Text(
                        short_label,
                        size=FS_META,
                        color=TEXT_PRIMARY if ok else TEXT_MUTED,
                        font_family=FONT_HEADLINE_MEDIUM,
                        no_wrap=True,
                    )
                )
            pill = ft.Container(
                height=26,
                padding=ft.Padding.symmetric(horizontal=SPACE_2),
                bgcolor=BG_SURFACE,
                border=ft.Border.all(0.8, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
                content=ft.Row(
                    controls=pill_controls,
                    spacing=SPACE_1,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            # En compacto la zona táctil crece alrededor; la píldora se ve igual.
            target = (
                ft.Container(
                    content=pill,
                    width=MOBILE_TOUCH_TARGET,
                    height=MOBILE_TOUCH_TARGET,
                    alignment=ft.Alignment.CENTER,
                )
                if compact
                else pill
            )
            target.tooltip = f"{plat}: {status_label} — {sub}"
            target.ink = True
            target.on_click = lambda _, p=plat, is_bad=(ok is False): self._on_connection_click(p, is_bad)
            pills.append(target)
        self._conn_strip.spacing = SPACE_0 if compact else SPACE_2
        self._conn_strip.controls = pills
        if update:
            safe_update(self._conn_strip)

    _collect_recent_summaries = home_recents._collect_recent_summaries
    _sync_favorites = home_recents._sync_favorites

    @staticmethod
    def _track_cover_cache_key(platform: str, tid: str, name: str, artist: str, source_path: str) -> str:
        if source_path:
            return f"path:{source_path}"
        if platform and tid:
            return f"id:{platform}:{tid}"
        return f"meta:{artist.casefold()}:{name.casefold()}"

    _build_favorite_track_card = home_recents._build_favorite_track_card
    _collect_recent_items = home_recents._collect_recent_items
    _sync_recents = home_recents._sync_recents
    _build_recent_album_card = home_recents._build_recent_album_card
    _compute_recs_inputs_sig = home_recommendations._compute_recs_inputs_sig
    _schedule_home_recommendations = home_recommendations._schedule_home_recommendations

    @staticmethod
    def _collect_release_seed_artists(result: Any) -> tuple[list[str], set[tuple[str, str]]]:
        """Reúne favoritos y artistas del perfil (sin recortar a los primeros ocho)."""
        artists: list[str] = []
        seen: set[str] = set()
        owned: set[tuple[str, str]] = set()

        def _add_artist(raw: str) -> None:
            name = " ".join(str(raw or "").split())
            if not name:
                return
            key = name.casefold()
            if key not in seen:
                seen.add(key)
                artists.append(name)

        # Los favoritos van primero: son la señal explícita y antes quedaban
        # fuera cuando el perfil ya tenía ocho artistas.
        try:
            from services import favorites_store
            for fav in favorites_store.list_favorite_tracks():
                a = str(fav.get("artist") or "")
                alb = str(fav.get("album") or "")
                _add_artist(a)
                if a and alb:
                    owned.add((a, alb))
        except Exception:
            pass

        profile = getattr(result, "profile", None)
        for entry in tuple(getattr(profile, "affinities", ()) or ()):
            tr = getattr(entry, "track", None)
            if tr is not None:
                _add_artist(getattr(tr, "artist", ""))
                if getattr(tr, "artist", "") and getattr(tr, "album", ""):
                    owned.add((str(tr.artist), str(tr.album)))

        return artists[:120], owned

    @staticmethod
    def _resolve_tracks_missing_covers(entries: list[tuple[str, Track]]) -> dict[str, str]:
        """Resuelve portadas locales embebidas (MP3/FLAC/M4A), caché de disco y CoverResolver."""
        if not entries:
            return {}
        resolved: dict[str, str] = {}
        try:
            from engine.parsers import local_cover_data_uri
        except Exception:
            local_cover_data_uri = None
        try:
            from services import cover_cache
            from services.covers import CoverResolver, album_key
        except Exception:
            cover_cache = None
            CoverResolver = None
            album_key = None

        pending: list[tuple[str, Track]] = []
        for ckey, tr in entries:
            src = str(getattr(tr, "source_path", "") or "").strip()
            if src and local_cover_data_uri is not None and os.path.isfile(src):
                try:
                    uri = local_cover_data_uri(src, target_px=264)
                    if uri:
                        resolved[ckey] = uri
                        continue
                except Exception:
                    pass
            if cover_cache is not None and album_key is not None:
                try:
                    key = album_key(tr)
                except Exception:
                    key = ""
                if key:
                    try:
                        cached = cover_cache.get_album_cover(key)
                        if cached is not None and cached.is_file():
                            raw = cached.read_bytes()
                            if raw:
                                resolved[ckey] = "data:image/jpeg;base64," + base64.b64encode(raw).decode("ascii")
                                continue
                    except Exception:
                        pass
            pending.append((ckey, tr))

        try:
            allow_online = bool(settings_store.get_covers_online())
        except Exception:
            allow_online = True

        if pending and allow_online and CoverResolver is not None:
            resolver = CoverResolver(timeout=4.0)
            try:
                for ckey, tr in pending[:8]:
                    try:
                        res = resolver.resolve(tr)
                        if res and getattr(res, "data", None):
                            resolved[ckey] = "data:image/jpeg;base64," + base64.b64encode(res.data).decode("ascii")
                    except Exception:
                        continue
            finally:
                try:
                    resolver.close()
                except Exception:
                    pass
        return resolved

    _load_home_recommendations = home_recommendations._load_home_recommendations
    _apply_home_recommendations = home_recommendations._apply_home_recommendations
    _build_release_item_card = home_recommendations._build_release_item_card
    _build_rotation_card = home_recommendations._build_rotation_card
    _build_recent_card = home_recents._build_recent_card

    # ── Acciones ───────────────────────────────────────────────────────

    def _go(self, module_idx: int) -> None:
        if self._on_navigate is not None:
            self._on_navigate(module_idx)

    def _on_continuar_click(self, _e=None) -> None:
        pb = self.player_bar
        current = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
        if current is None:
            saved = self._last_playback
            src = str(saved.get("source_path") or "") if saved else ""
            if pb is not None and src and os.path.isfile(src) and hasattr(pb, "play_track"):
                tr = Track(
                    id=str(saved.get("id") or src),
                    name=str(saved.get("title") or t("home.continue.track_fallback")),
                    artist=str(saved.get("artist") or ""),
                    album=str(saved.get("album") or ""),
                    duration=str(saved.get("duration") or ""),
                    img_url=str(saved.get("img_url") or ""),
                    platform=str(saved.get("platform") or "Local"),
                    source_path=src,
                )
                pb.play_track(tr)
                pos_ms = int(saved.get("position_ms") or 0)
                if pos_ms > 0 and hasattr(pb, "seek_ms"):
                    pb.seek_ms(pos_ms)
                return
            self._go(1)
            return
        toggle = getattr(pb, "toggle_play_pause", None) or getattr(
            pb, "_on_play_pause_click", None
        )
        if callable(toggle):
            toggle()

    def _on_open_scene(self, _e=None) -> None:
        pb = self.player_bar
        if pb is not None and hasattr(pb, "open_now_playing_scene"):
            pb.open_now_playing_scene()

    def _on_connection_click(self, platform: str, is_bad: bool) -> None:
        if is_bad and self._on_open_wizard is not None:
            self._on_open_wizard(platform)
            return
        self._go(3)

    def _open_recent(self, summary: PlaylistSummary) -> None:
        if self._on_open_playlist is not None:
            self._on_open_playlist(summary)
        else:
            self._go(1)

    def _open_recent_album(self, album_name: str, artist_name: str = "", platform: str = "") -> None:
        if self._on_open_album is not None:
            self._on_open_album(album_name, artist_name, platform)
        else:
            self._go(1)

    def _open_profile_artist(self, artist_name: str, platform: str = "") -> None:
        if self._on_open_artist is not None:
            self._on_open_artist(artist_name, platform)
        else:
            self._go(FLOW_MODULE_IDX)

    def _on_start_station(self, _e=None) -> None:
        if self._disposed or self._station_loading:
            return
        insights = getattr(self.app_state, "insights", None)
        run_task = getattr(self._page_ref, "run_task", None)
        if insights is None or not callable(getattr(insights, "catalog", None)) or not callable(run_task):
            self._go(FLOW_MODULE_IDX)
            return
        try:
            run_task(self._start_personal_station)
        except Exception:
            self._go(FLOW_MODULE_IDX)

    async def _start_personal_station(self) -> None:
        if self._disposed or self._station_loading:
            return
        insights = getattr(self.app_state, "insights", None)
        if insights is None or not callable(getattr(insights, "catalog", None)):
            self._go(FLOW_MODULE_IDX)
            return
        self._station_loading = True
        try:
            recs = await asyncio.to_thread(lambda: insights.catalog().station("personal", limit=20))
        except Exception:
            self._go(FLOW_MODULE_IDX)
            return
        finally:
            self._station_loading = False
        if self._disposed:
            return
        tracks = [getattr(item, "track", item) for item in (recs or ()) if getattr(item, "track", item) is not None]
        pb = self.player_bar
        if tracks and pb is not None and hasattr(pb, "play_tracks"):
            pb.play_tracks(tracks, start_index=0)
        else:
            self._go(FLOW_MODULE_IDX)

    def _on_new_sync_click(self, _e=None) -> None:
        if self._pending_reviews():
            self._go(SYNC_MODULE_IDX)
        elif self._on_new_sync is not None:
            self._on_new_sync()

    def _on_import_favorites_click(self, _e=None) -> None:
        if self._on_import_favorites is not None:
            self._on_import_favorites()

    def _on_create_playlist_click(self, _e=None) -> None:
        if self._on_create_playlist is not None:
            self._on_create_playlist()
