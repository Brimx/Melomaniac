"""ui/views/home_view.py — Inicio 3.1: hero compacto 176 px, Continuar, Conexiones y Recientes con lomo obi."""

from __future__ import annotations

import asyncio
import base64
from datetime import datetime
import os
import time
from typing import Any, Callable, Optional, Sequence

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t, tn
from core.library_models import PlaylistSummary
from core.models import Track
from services import settings_store
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    apply_paper_relief,
    fmt_ms,
    safe_update,
)
from ui.shell.nav_rail import FLOW_MODULE_IDX
from ui.theme.fonts import (
    FONT_HEADLINE_BOLD,
    FONT_HEADLINE_MEDIUM,
    FONT_TEXT,
    brand_family,
    font_family_for,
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

_PLATFORM_META: tuple[tuple[str, str, str | None], ...] = (
    ("YouTube Music", PIcons.YOUTUBE_LOGO, None),
    ("Apple Music", PIcons.APPLE_LOGO, "Apple Music"),
    ("Spotify", PIcons.SPOTIFY_LOGO, "Spotify"),
)
_RECENT_LIMIT = 6
_RECENT_CARD_W = 136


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
        if not self.visible:
            self._home_dirty = True
            return
        self.refresh(update=True)

    def _on_player_change(self) -> None:
        self._capture_last_playback(persist=True)
        if not self.visible:
            self._home_dirty = True
            return
        self._sync_continuar(update=True)

    def _on_player_position(self, pos_ms: int, dur_ms: int) -> None:
        if self._last_playback is not None:
            self._last_playback["position_ms"] = int(pos_ms or 0)
            self._last_playback["duration_ms"] = int(dur_ms or 0)
        if not self.visible:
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
            "0:00", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")
        )
        self._cont_dur_txt = ft.Text(
            "0:00", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light")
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

        # Grid 2×2 de acciones directas útiles (no redundantes con el sidebar)
        self._quick_actions_grid = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        self._quick_action_card(
                            t("home.action.station.title"),
                            t("home.action.station.sub"),
                            PIcons.BROADCAST,
                            self._on_start_station,
                        ),
                        self._quick_action_card(
                            t("home.action.new_sync.title"),
                            t("home.action.new_sync.sub"),
                            PIcons.LINK,
                            self._on_new_sync_click,
                        ),
                    ],
                    spacing=SPACE_3,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    controls=[
                        self._quick_action_card(
                            t("home.action.import_favorites.title"),
                            t("home.action.import_favorites.sub"),
                            PIcons.HEART,
                            self._on_import_favorites_click,
                        ),
                        self._quick_action_card(
                            t("home.action.create_playlist.title"),
                            t("home.action.create_playlist.sub"),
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

        self._body = ft.ListView(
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
        from ui.components.widgets import seigaiha_decoration
        from ui.theme.tokens import ACCENT_HALO, is_light_theme

        hero_tex = seigaiha_decoration(opacity=0.22)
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
                image=hero_tex,
                padding=ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_3),
                border=ft.Border.only(bottom=ft.BorderSide(1.0, BORDER_LIGHT)),
                content=left,
            )
        return ft.Container(
            height=HOME_HERO_H,
            bgcolor=BG_PANEL,
            gradient=hero_glow,
            image=hero_tex,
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
        if update:
            safe_update(self)
        self._schedule_home_recommendations()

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

    def _load_last_playback(self) -> dict[str, Any] | None:
        getter = getattr(settings_store, "get_last_playback", None)
        if callable(getter):
            try:
                val = getter()
                return dict(val) if isinstance(val, dict) and (val.get("title") or val.get("name")) else None
            except Exception:
                return None
        try:
            data = settings_store.load_settings().get("last_playback")
            if isinstance(data, dict) and (data.get("title") or data.get("name")):
                return dict(data)
        except Exception:
            pass
        return None

    def _capture_last_playback(self, *, persist: bool = False) -> None:
        pb = self.player_bar
        current = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
        if current is None:
            return
        tr = getattr(current, "track", current)
        title = getattr(tr, "title", "") or getattr(tr, "name", "") or getattr(current, "title", "") or getattr(current, "name", "")
        if not title:
            return
        prev_id = (self._last_playback or {}).get("id")
        prev_title = (self._last_playback or {}).get("title")
        cur_id = getattr(tr, "id", "") or getattr(current, "id", "") or ""
        snap = {
            "id": cur_id,
            "title": title,
            "artist": getattr(tr, "artist", "") or "",
            "album": getattr(tr, "album", "") or "",
            "duration": getattr(tr, "duration", "") or "",
            "img_url": getattr(tr, "img_url", "") or "",
            "platform": getattr(tr, "platform", "") or "LOCAL",
            "source_path": getattr(tr, "source_path", "") or getattr(current, "path", "") or "",
            "position_ms": int(getattr(pb, "position_ms", 0) or 0),
            "duration_ms": int(getattr(pb, "duration_ms", 0) or 0),
        }
        self._last_playback = snap
        if persist and (cur_id != prev_id or title != prev_title):
            self._persist_last_playback()

    def _persist_last_playback(self) -> None:
        if not self._last_playback:
            return
        setter = getattr(settings_store, "set_last_playback", None)
        if callable(setter):
            try:
                setter(dict(self._last_playback))
            except Exception:
                pass
            return
        try:
            data = settings_store.load_settings()
            data["last_playback"] = dict(self._last_playback)
            settings_store.save_settings(data)
        except Exception:
            pass

    def _set_cont_cover(self, img_url: str, art_sz: int, ico_sz: int) -> None:
        key = (str(img_url or ""), art_sz, ico_sz)
        if key == self._last_cont_cover_key:
            return
        self._last_cont_cover_key = key
        update_thumb_content(self._cont_cover_wrap, key[0], box=art_sz, icon_size=ico_sz)

    def _sync_continuar(self, *, update: bool = True) -> None:
        pb = self.player_bar
        current = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
        art_sz = getattr(self, "_cont_art_sz", HOME_CONTINUAR_ART)
        ico_sz = 26 if art_sz < 100 else 32
        if current is None and self._last_playback is not None:
            saved = self._last_playback
            self._cont_kicker.value = t("home.continue.kicker.last_track")
            self._cont_title.value = saved.get("title") or t("home.continue.saved_track")
            artist = saved.get("artist") or ""
            album = saved.get("album") or ""
            self._cont_sub.value = f"{artist} · {album}".strip(" ·") or t("home.continue.local_audio")
            self._set_cont_cover(saved.get("img_url") or "", art_sz, ico_sz)
            self._sync_progress_bar(int(saved.get("position_ms") or 0), int(saved.get("duration_ms") or 0), update=False)
            self._cont_scene_btn.visible = False
            can_resume = bool(saved.get("source_path") and os.path.isfile(str(saved["source_path"])))
            self._set_primary_btn_label(
                t("home.continue.btn.resume") if can_resume else t("home.continue.btn.explore_library"),
                PIcons.PLAY if can_resume else PIcons.BOOKS,
            )
        elif current is None:
            self._cont_kicker.value = t("home.continue.kicker.idle")
            self._cont_title.value = t("home.continue.title.idle")
            self._cont_sub.value = t("home.continue.sub.idle")
            self._set_cont_cover("", art_sz, ico_sz)
            self._cont_progress.value = 0.0
            self._cont_pos_txt.value = "0:00"
            self._cont_dur_txt.value = "0:00"
            self._cont_scene_btn.visible = False
            self._set_primary_btn_label(t("home.continue.btn.explore_library"), PIcons.BOOKS)
        else:
            tr = getattr(current, "track", current)
            playing = bool(getattr(pb, "is_playing", False))
            self._cont_kicker.value = t("home.continue.kicker.playing") if playing else t("home.continue.kicker.paused")
            self._cont_title.value = (
                getattr(tr, "title", "")
                or getattr(tr, "name", "")
                or getattr(current, "title", "")
                or getattr(current, "name", "")
                or t("home.continue.current_track")
            )
            artist = getattr(tr, "artist", "") or ""
            album = getattr(tr, "album", "") or ""
            self._cont_sub.value = f"{artist} · {album}".strip(" ·") or t("home.continue.local_audio")
            img_url = getattr(tr, "img_url", "") or ""
            self._set_cont_cover(img_url, art_sz, ico_sz)
            pos_ms = int(getattr(pb, "position_ms", 0) or 0)
            dur_ms = int(getattr(pb, "duration_ms", 0) or 0)
            self._sync_progress_bar(pos_ms, dur_ms, update=False)
            self._cont_scene_btn.visible = True
            self._set_primary_btn_label(
                t("home.continue.btn.pause") if playing else t("home.continue.btn.resume"),
                PIcons.PAUSE if playing else PIcons.PLAY,
            )
        if update:
            safe_update(self._platter_card)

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
            pills.append(
                ft.Container(
                    height=26,
                    padding=ft.Padding.symmetric(horizontal=SPACE_2),
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(0.8, BORDER_MUTED),
                    border_radius=RADIUS_SHARP,
                    tooltip=f"{plat}: {status_label} — {sub}",
                    ink=True,
                    on_click=lambda _, p=plat, is_bad=(ok is False): self._on_connection_click(p, is_bad),
                    content=ft.Row(
                        controls=pill_controls,
                        spacing=SPACE_1,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        self._conn_strip.controls = pills
        if update:
            safe_update(self._conn_strip)

    def _collect_recent_summaries(self) -> list[PlaylistSummary]:
        lib = self.library_state
        if lib is None:
            return []
        per_platform: list[list[PlaylistSummary]] = []
        by_key: dict[tuple[str, str], PlaylistSummary] = {}
        for plat in (*PLATFORM_ORDER, LOCAL_LIBRARY_LABEL):
            try:
                items = list(lib.get_playlists(plat) or [])
            except Exception:
                items = []
            if items:
                per_platform.append(items)
                for item in items:
                    by_key.setdefault((item.platform, item.id), item)

        collected: list[PlaylistSummary] = []
        seen_keys: set[tuple[str, str]] = set()
        # 1) Primero las playlists/carpetas realmente abiertas o reproducidas recientemente
        try:
            persisted = settings_store.get_recent_playlists()
        except Exception:
            persisted = []
        for entry in persisted:
            key = (entry["platform"], entry["id"])
            if key in seen_keys or key not in by_key:
                continue
            seen_keys.add(key)
            collected.append(by_key[key])
            if len(collected) >= _RECENT_LIMIT:
                return collected

        # 2) Si faltan espacios, completar en round-robin entre todas las fuentes
        #    para no llenar la fila solo con la primera plataforma.
        idx = 0
        while len(collected) < _RECENT_LIMIT and per_platform:
            progressed = False
            for bucket in per_platform:
                if idx < len(bucket):
                    progressed = True
                    item = bucket[idx]
                    key = (item.platform, item.id)
                    if key not in seen_keys:
                        seen_keys.add(key)
                        collected.append(item)
                        if len(collected) >= _RECENT_LIMIT:
                            return collected
            if not progressed:
                break
            idx += 1
        return collected

    def _sync_favorites(self, *, update: bool = True) -> None:
        from services import favorites_store

        fav_playlists = favorites_store.list_favorite_playlists()[:_RECENT_LIMIT]
        fav_tracks = favorites_store.list_favorite_tracks()[: max(0, _RECENT_LIMIT - len(fav_playlists))]
        sig = (
            tuple(
                ("pl", s.platform, s.id, s.name, tuple(s.cover_urls or ()), s.track_count)
                for s in fav_playlists
            ),
            tuple(
                (
                    "tr",
                    str(e.get("platform") or ""),
                    str(e.get("id") or ""),
                    str(e.get("name") or ""),
                    str(e.get("artist") or ""),
                    str(e.get("album") or ""),
                    str(e.get("img_url") or "")
                    or self._resolved_track_covers.get(
                        self._track_cover_cache_key(
                            str(e.get("platform") or LOCAL_LIBRARY_LABEL),
                            str(e.get("id") or ""),
                            str(e.get("name") or ""),
                            str(e.get("artist") or ""),
                            str(e.get("source_path") or ""),
                        ),
                        "",
                    ),
                    str(e.get("source_path") or ""),
                    str(e.get("source_url") or ""),
                    int(e.get("duration_ms") or 0),
                )
                for e in fav_tracks
            ),
        )
        if sig == self._last_favorites_sig:
            return
        self._last_favorites_sig = sig
        cards: list[ft.Control] = [self._build_recent_card(s) for s in fav_playlists]
        for entry in fav_tracks:
            cards.append(self._build_favorite_track_card(entry))
        self._favorites_row.controls = cards
        has_favs = bool(cards)
        self._favorites_sec.visible = has_favs
        if update:
            safe_update(self._favorites_sec)

    @staticmethod
    def _track_cover_cache_key(platform: str, tid: str, name: str, artist: str, source_path: str) -> str:
        if source_path:
            return f"path:{source_path}"
        if platform and tid:
            return f"id:{platform}:{tid}"
        return f"meta:{artist.casefold()}:{name.casefold()}"

    def _build_favorite_track_card(self, entry: dict[str, Any]) -> ft.Container:
        plat = str(entry.get("platform") or LOCAL_LIBRARY_LABEL)
        ckey = self._track_cover_cache_key(
            plat,
            str(entry.get("id") or ""),
            str(entry.get("name") or ""),
            str(entry.get("artist") or ""),
            str(entry.get("source_path") or ""),
        )
        cover_url = str(entry.get("img_url") or "") or self._resolved_track_covers.get(ckey, "")
        cover_box = ft.Container(
            width=_RECENT_CARD_W,
            height=_RECENT_CARD_W,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28),
        )
        apply_paper_relief(
            cover_box,
            layers=1,
            lift=PAPER_LIFT_SM,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )
        title = str(entry.get("name") or t("home.favorites.untitled"))
        artist = str(entry.get("artist") or t("home.favorites.unknown_artist"))

        def _play_fav(_e=None) -> None:
            pb = self.player_bar
            if pb is None:
                return
            src = str(entry.get("source_path") or "")
            tr = Track(
                id=str(entry.get("id") or ""),
                name=title,
                artist=artist,
                album=str(entry.get("album") or ""),
                duration="",
                img_url=cover_url,
                platform=plat,
                duration_ms=max(0, int(entry.get("duration_ms") or 0)),
                isrc=entry.get("isrc"),
                source_path=src,
                source_url=str(entry.get("source_url") or ""),
            )
            if src and os.path.isfile(src):
                pb.play_single_track(tr)
            else:
                pb.play_tracks([tr])

        return ft.Container(
            width=_RECENT_CARD_W,
            ink=True,
            on_click=_play_fav,
            content=ft.Column(
                controls=[
                    cover_box,
                    ft.Text(
                        title,
                        size=FS_SM,
                        color=TEXT_PRIMARY,
                        font_family=font_family_for(title, "semibold"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        artist,
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("light"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _collect_recent_items(self) -> list[tuple[str, Any]]:
        lib = self.library_state
        per_platform: list[list[PlaylistSummary]] = []
        by_key: dict[tuple[str, str], PlaylistSummary] = {}
        if lib is not None:
            for plat in (*PLATFORM_ORDER, LOCAL_LIBRARY_LABEL):
                try:
                    items = list(lib.get_playlists(plat) or [])
                except Exception:
                    items = []
                if items:
                    per_platform.append(items)
                    for item in items:
                        by_key.setdefault((item.platform, item.id), item)

        merged: list[tuple[float, str, Any]] = []
        seen_pl: set[tuple[str, str]] = set()
        try:
            persisted_pl = settings_store.get_recent_playlists()
        except Exception:
            persisted_pl = []
        for entry in persisted_pl:
            key = (entry["platform"], entry["id"])
            if key in seen_pl or key not in by_key:
                continue
            seen_pl.add(key)
            merged.append((float(entry.get("ts") or 0.0), "playlist", by_key[key]))

        try:
            persisted_albums = settings_store.get_recent_albums()
        except Exception:
            persisted_albums = []
        for entry in persisted_albums:
            merged.append((float(entry.get("ts") or 0.0), "album", entry))

        merged.sort(key=lambda item: item[0], reverse=True)
        collected: list[tuple[str, Any]] = [(kind, obj) for _, kind, obj in merged[:_RECENT_LIMIT]]

        idx = 0
        while len(collected) < _RECENT_LIMIT and per_platform:
            progressed = False
            for bucket in per_platform:
                if idx < len(bucket):
                    progressed = True
                    item = bucket[idx]
                    key = (item.platform, item.id)
                    if key not in seen_pl:
                        seen_pl.add(key)
                        collected.append(("playlist", item))
                        if len(collected) >= _RECENT_LIMIT:
                            return collected
            if not progressed:
                break
            idx += 1
        return collected

    def _sync_recents(self, *, update: bool = True) -> None:
        items = self._collect_recent_items()
        sig_parts: list[tuple] = []
        for kind, obj in items:
            if kind == "album":
                sig_parts.append(
                    (
                        "album",
                        str(obj.get("platform") or ""),
                        str(obj.get("id") or ""),
                        str(obj.get("name") or ""),
                        str(obj.get("artist") or ""),
                        str(obj.get("img_url") or ""),
                    )
                )
            else:
                sig_parts.append(
                    ("pl", obj.platform, obj.id, obj.name, tuple(obj.cover_urls or ()), obj.track_count)
                )
        sig = tuple(sig_parts)
        if sig == self._last_recents_sig:
            return
        self._last_recents_sig = sig
        if not items:
            self._recents_row.controls = []
            self._recents_row.visible = False
            self._recents_empty_box.visible = True
        else:
            self._recents_empty_box.visible = False
            self._recents_row.visible = True
            self._recents_row.controls = [
                self._build_recent_album_card(obj) if kind == "album" else self._build_recent_card(obj)
                for kind, obj in items
            ]
        if update:
            safe_update(self._recents_empty_box)
            safe_update(self._recents_row)

    def _build_recent_album_card(self, entry: dict[str, Any]) -> ft.Container:
        name = str(entry.get("name") or t("search.detail.album_fallback"))
        artist = str(entry.get("artist") or "")
        platform = str(entry.get("platform") or "")
        cover_url = str(entry.get("img_url") or "")
        album_label = t("search.detail.album_fallback")
        meta_txt = f"{artist} · {album_label}" if artist else album_label
        cover_box = ft.Container(
            width=_RECENT_CARD_W,
            height=_RECENT_CARD_W,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28),
        )
        apply_paper_relief(
            cover_box,
            layers=1,
            lift=PAPER_LIFT_SM,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )
        return ft.Container(
            width=_RECENT_CARD_W,
            ink=True,
            on_click=lambda _, n=name, a=artist, p=platform: self._open_recent_album(n, a, p),
            content=ft.Column(
                controls=[
                    cover_box,
                    ft.Text(
                        name,
                        size=FS_SM,
                        color=TEXT_PRIMARY,
                        font_family=font_family_for(name, "semibold"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        meta_txt,
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("light"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _compute_recs_inputs_sig(self) -> tuple:
        lib_parts: list[tuple[str, int, str]] = []
        lib = self.library_state
        if lib is not None:
            for plat in PLATFORM_ORDER:
                snap = None
                if hasattr(lib, "get_snapshot"):
                    try:
                        snap = lib.get_snapshot(plat)
                    except Exception:
                        snap = None
                if snap is not None:
                    items = getattr(snap, "items", None) or ()
                    synced_at = str(getattr(snap, "synced_at", "") or "")
                    lib_parts.append((plat, len(items), synced_at))
                elif hasattr(lib, "get_playlists"):
                    try:
                        items = lib.get_playlists(plat) or ()
                    except Exception:
                        items = ()
                    lib_parts.append((plat, len(items), ""))
            local_pl = len(getattr(lib, "local_playlists", None) or ())
            local_fld = len(getattr(lib, "local_folders", None) or ())
            lib_parts.append((LOCAL_LIBRARY_LABEL, local_pl, str(local_fld)))

        fav_keys: tuple = ()
        fav_count = 0
        try:
            from services import favorites_store
            fav_pls = tuple(sorted(favorites_store.favorite_playlist_keys()))
            fav_tracks = favorites_store.list_favorite_tracks()
            fav_count = len(fav_tracks)
            fav_keys = (
                fav_pls,
                tuple(
                    (
                        str(e.get("platform") or ""),
                        str(e.get("id") or ""),
                        str(e.get("source_path") or ""),
                    )
                    for e in fav_tracks
                ),
            )
        except Exception:
            pass

        try:
            show_releases = bool(settings_store.get_home_show_releases())
        except Exception:
            show_releases = True
        try:
            flow_mix = str(settings_store.get_flow_mix())
        except Exception:
            flow_mix = "balanced"
        try:
            flow_sources = tuple(sorted((settings_store.get_flow_sources() or {}).items()))
        except Exception:
            flow_sources = ()
        excluded: tuple = ()
        getter_excl = getattr(settings_store, "get_excluded_artists", None)
        if callable(getter_excl):
            try:
                excluded = tuple(sorted(str(a) for a in (getter_excl() or ())))
            except Exception:
                excluded = ()
        else:
            insights = getattr(self.app_state, "insights", None)
            flow = getattr(insights, "flow", None)
            fb_fn = getattr(flow, "feedback", None)
            if callable(fb_fn):
                try:
                    fb = fb_fn()
                    excluded = (
                        tuple(sorted(str(a) for a in (getattr(fb, "excluded_artists", ()) or ()))),
                        tuple(sorted(str(a) for a in (getattr(fb, "artist_seeds", ()) or ()))),
                    )
                except Exception:
                    excluded = ()

        return (
            tuple(lib_parts),
            fav_count,
            fav_keys,
            show_releases,
            flow_mix,
            flow_sources,
            excluded,
        )

    def _schedule_home_recommendations(self) -> None:
        if self._disposed or self._recs_loading:
            return
        insights = getattr(self.app_state, "insights", None)
        if insights is None or not callable(getattr(insights, "catalog", None)):
            return
        inputs_sig = self._compute_recs_inputs_sig()
        now = time.monotonic()
        if not (
            self._recs_dirty
            or inputs_sig != self._last_recs_inputs_sig
            or self._last_recs_at == 0.0
            or (now - self._last_recs_at) >= 300.0
        ):
            return
        run_task = getattr(self._page_ref, "run_task", None)
        if not callable(run_task):
            return
        try:
            run_task(self._load_home_recommendations)
        except Exception:
            pass

    @staticmethod
    def _collect_release_seed_artists(result: Any) -> tuple[list[str], set[tuple[str, str]]]:
        """Reúne artistas del perfil, favoritos y playlists cacheadas (no solo locales)."""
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

        profile = getattr(result, "profile", None)
        for entry in tuple(getattr(profile, "affinities", ()) or ()):
            tr = getattr(entry, "track", None)
            if tr is not None:
                _add_artist(getattr(tr, "artist", ""))
                if getattr(tr, "artist", "") and getattr(tr, "album", ""):
                    owned.add((str(tr.artist), str(tr.album)))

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

        return artists[:8], owned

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

    async def _load_home_recommendations(self) -> None:
        if self._disposed or self._recs_loading:
            return
        insights = getattr(self.app_state, "insights", None)
        if insights is None or not callable(getattr(insights, "catalog", None)):
            return
        inputs_sig = self._compute_recs_inputs_sig()
        self._recs_loading = True
        try:
            def _fetch():
                from services import favorites_store
                from services.releases import fetch_recent_releases

                catalog = insights.catalog()
                result = catalog.build(limit=8)
                foryou: list[Any] = []
                if callable(getattr(catalog, "station", None)):
                    foryou = list(catalog.station("personal", limit=10, mix="familiar") or ())
                if not foryou:
                    foryou = list(getattr(result, "songs", ()) or ())
                if not foryou:
                    profile = getattr(result, "profile", None)
                    foryou = list(getattr(profile, "affinities", ()) or ())[:10]

                # Resolver portadas faltantes (locales embebidas o caché/API) para Para ti y Favoritos
                missing: list[tuple[str, Track]] = []
                seen_keys: set[str] = set()
                for item in foryou[:10]:
                    tr = getattr(item, "track", None)
                    if tr is None or str(getattr(tr, "img_url", "") or "").strip():
                        continue
                    ckey = self._track_cover_cache_key(
                        str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""),
                        str(tr.artist or ""), str(getattr(tr, "source_path", "") or ""),
                    )
                    if ckey not in seen_keys and ckey not in self._resolved_track_covers:
                        seen_keys.add(ckey)
                        missing.append((ckey, tr))
                for fav in favorites_store.list_favorite_tracks()[:_RECENT_LIMIT]:
                    if str(fav.get("img_url") or "").strip():
                        continue
                    plat = str(fav.get("platform") or LOCAL_LIBRARY_LABEL)
                    ckey = self._track_cover_cache_key(
                        plat, str(fav.get("id") or ""), str(fav.get("name") or ""),
                        str(fav.get("artist") or ""), str(fav.get("source_path") or ""),
                    )
                    if ckey not in seen_keys and ckey not in self._resolved_track_covers:
                        seen_keys.add(ckey)
                        missing.append((
                            ckey,
                            Track(
                                id=str(fav.get("id") or ""),
                                name=str(fav.get("name") or ""),
                                artist=str(fav.get("artist") or ""),
                                album=str(fav.get("album") or ""),
                                duration="",
                                img_url="",
                                platform=plat,
                                source_path=str(fav.get("source_path") or ""),
                            ),
                        ))
                resolved_covers = self._resolve_tracks_missing_covers(missing) if missing else {}

                if settings_store.get_home_show_releases():
                    seed_artists, owned_albums = self._collect_release_seed_artists(result)
                    live_releases = fetch_recent_releases(
                        seed_artists,
                        owned_albums=owned_albums,
                        window_days=120,
                        limit=10,
                    )
                else:
                    live_releases = ()
                return result, tuple(foryou[:10]), live_releases, resolved_covers

            result, foryou_items, live_releases, resolved_covers = await asyncio.to_thread(_fetch)
        except Exception:
            self._recs_dirty = True
            return
        finally:
            self._recs_loading = False
        if self._disposed:
            return
        if resolved_covers:
            self._resolved_track_covers.update(resolved_covers)
            self._sync_favorites(update=True)
        self._apply_home_recommendations(
            result,
            foryou_items=foryou_items,
            live_releases=live_releases,
            update=True,
        )
        self._last_recs_inputs_sig = inputs_sig
        self._last_recs_at = time.monotonic()
        self._recs_dirty = False

    def _apply_home_recommendations(
        self,
        result: Any,
        *,
        foryou_items: Sequence[Any] = (),
        live_releases: Sequence[Any] = (),
        update: bool = True,
    ) -> None:
        rotation = tuple(getattr(result, "rotation", ()) or ()) if result is not None else ()
        releases = tuple(getattr(result, "new_releases", ()) or ()) if result is not None else ()
        changed_visibility = False

        foryou_tracks = [
            item.track for item in foryou_items if getattr(item, "track", None) is not None
        ]
        if not foryou_tracks and result is not None:
            foryou_tracks = [
                item.track
                for item in tuple(getattr(result, "songs", ()) or ())[:10]
                if getattr(item, "track", None) is not None
            ]
        foryou_sig = tuple(
            (
                str(tr.platform or ""),
                str(tr.id or ""),
                str(tr.name or ""),
                str(tr.artist or ""),
                str(tr.img_url or "")
                or self._resolved_track_covers.get(
                    self._track_cover_cache_key(
                        str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""),
                        str(tr.artist or ""), str(getattr(tr, "source_path", "") or ""),
                    ),
                    "",
                ),
            )
            for tr in foryou_tracks
        )
        if foryou_sig != self._last_foryou_sig:
            self._last_foryou_sig = foryou_sig
            self._foryou_row.controls = [
                self._build_rotation_card(
                    foryou_tracks,
                    i,
                    tr,
                    cover_override=str(tr.img_url or "")
                    or self._resolved_track_covers.get(
                        self._track_cover_cache_key(
                            str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""),
                            str(tr.artist or ""), str(getattr(tr, "source_path", "") or ""),
                        ),
                        "",
                    ),
                )
                for i, tr in enumerate(foryou_tracks)
            ]
            want_vis = bool(foryou_tracks)
            if self._foryou_sec.visible != want_vis:
                changed_visibility = True
            self._foryou_sec.visible = want_vis
            if update:
                safe_update(self._foryou_sec)

        rot_tracks = [item.track for item in rotation if getattr(item, "track", None) is not None]
        rot_sig = tuple(
            (str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""), str(tr.artist or ""), str(tr.img_url or ""))
            for tr in rot_tracks
        )
        if rot_sig != self._last_rotation_sig:
            self._last_rotation_sig = rot_sig
            self._rotation_row.controls = [
                self._build_rotation_card(rot_tracks, i, tr)
                for i, tr in enumerate(rot_tracks)
            ]
            want_vis = bool(rot_tracks)
            if self._rotation_sec.visible != want_vis:
                changed_visibility = True
            self._rotation_sec.visible = want_vis
            if update:
                safe_update(self._rotation_sec)

        # Combinar lanzamientos en vivo (álbumes/EPs/sencillos con fecha) y los del catálogo
        merged_releases: list[tuple[str, str, str, str, str, str]] = []
        if settings_store.get_home_show_releases():
            seen_rel: set[tuple[str, str]] = set()
            for rel in live_releases:
                title = str(getattr(rel, "title", "") or "").strip()
                artist = str(getattr(rel, "artist", "") or "").strip()
                if not title or not artist:
                    continue
                rk = (artist.casefold(), title.casefold())
                if rk in seen_rel:
                    continue
                seen_rel.add(rk)
                merged_releases.append((
                    title,
                    artist,
                    str(getattr(rel, "platform", "") or ""),
                    str(getattr(rel, "img_url", "") or ""),
                    str(getattr(rel, "record_type", "album") or "album"),
                    str(getattr(rel, "release_date", "") or ""),
                ))
            for group in releases:
                rep = getattr(group, "representative", None)
                tr = getattr(rep, "track", None)
                if tr is None:
                    continue
                title = str(getattr(group, "label", "") or getattr(tr, "album", "") or getattr(tr, "name", "")).strip()
                artist = str(getattr(tr, "album_artist", "") or getattr(tr, "artist", "")).strip()
                if not title or not artist:
                    continue
                rk = (artist.casefold(), title.casefold())
                if rk in seen_rel:
                    continue
                seen_rel.add(rk)
                merged_releases.append((
                    title,
                    artist,
                    str(getattr(tr, "platform", "") or ""),
                    str(getattr(tr, "img_url", "") or ""),
                    "album",
                    str(getattr(tr, "release_date", "") or ""),
                ))

        rel_sig = tuple(merged_releases)
        if rel_sig != self._last_releases_sig:
            self._last_releases_sig = rel_sig
            self._releases_row.controls = [
                self._build_release_item_card(title, artist, plat, img, rtype, rdate)
                for title, artist, plat, img, rtype, rdate in merged_releases
            ]
            want_vis = bool(self._releases_row.controls)
            if self._releases_sec.visible != want_vis:
                changed_visibility = True
            self._releases_sec.visible = want_vis
            if update:
                safe_update(self._releases_sec)

        if update and changed_visibility:
            safe_update(self._body)

    def _build_release_item_card(
        self,
        title: str,
        artist: str,
        platform: str,
        cover_url: str,
        record_type: str,
        release_date: str,
    ) -> ft.Container:
        type_key = f"home.release.type.{record_type if record_type in ('album', 'ep', 'single') else 'album'}"
        type_label = t(type_key)
        date_short = release_date[:7] if len(release_date) >= 7 else release_date
        meta = " · ".join(part for part in (artist, type_label, date_short) if part)
        cover_box = ft.Container(
            width=_RECENT_CARD_W,
            height=_RECENT_CARD_W,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28),
        )
        apply_paper_relief(
            cover_box,
            layers=1,
            lift=PAPER_LIFT_SM,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )
        return ft.Container(
            width=_RECENT_CARD_W,
            ink=True,
            on_click=lambda _, a=title, ar=artist, p=platform: self._open_recent_album(a, ar, p),
            content=ft.Column(
                controls=[
                    cover_box,
                    ft.Text(
                        title,
                        size=FS_SM,
                        color=TEXT_PRIMARY,
                        font_family=font_family_for(title, "semibold"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        meta,
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("light"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _build_rotation_card(
        self,
        tracks: list[Track],
        index: int,
        track: Track,
        *,
        cover_override: str = "",
    ) -> ft.Container:
        cover_box = ft.Container(
            width=_RECENT_CARD_W,
            height=_RECENT_CARD_W,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(cover_override or str(track.img_url or ""), box=_RECENT_CARD_W, icon_size=28),
        )
        apply_paper_relief(
            cover_box,
            layers=1,
            lift=PAPER_LIFT_SM,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )

        def _play(_e=None) -> None:
            pb = self.player_bar
            if pb is not None and hasattr(pb, "play_tracks"):
                pb.play_tracks(tracks, start_index=index, autoplay=False)

        title = str(track.name or t("home.favorites.untitled"))
        artist = str(track.artist or t("home.favorites.unknown_artist"))
        return ft.Container(
            width=_RECENT_CARD_W,
            ink=True,
            on_click=_play,
            content=ft.Column(
                controls=[
                    cover_box,
                    ft.Text(
                        title,
                        size=FS_SM,
                        color=TEXT_PRIMARY,
                        font_family=font_family_for(title, "semibold"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        artist,
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("light"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _build_recent_card(self, summary: PlaylistSummary) -> ft.Container:
        cover_url = summary.cover_urls[0] if summary.cover_urls else ""
        cover_box = ft.Container(
            width=_RECENT_CARD_W,
            height=_RECENT_CARD_W,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28),
        )
        apply_paper_relief(
            cover_box,
            layers=1,
            lift=PAPER_LIFT_SM,
            border_color=BORDER_MUTED,
            canto_color=BORDER_LIGHT,
        )

        count_txt = (
            tn("home.recents.track_count.one", "home.recents.track_count.other", summary.track_count)
            if summary.track_count is not None
            else t("home.recents.open_to_view")
        )
        card = ft.Container(
            width=_RECENT_CARD_W,
            ink=True,
            on_click=lambda _, s=summary: self._open_recent(s),
            content=ft.Column(
                controls=[
                    cover_box,
                    ft.Text(
                        summary.name,
                        size=FS_SM,
                        color=TEXT_PRIMARY,
                        font_family=font_family_for(summary.name, "semibold"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                    ft.Text(
                        f"{summary.platform} · {count_txt}",
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("light"),
                        max_lines=1,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
        )
        return card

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
        if self._on_new_sync is not None:
            self._on_new_sync()

    def _on_import_favorites_click(self, _e=None) -> None:
        if self._on_import_favorites is not None:
            self._on_import_favorites()

    def _on_create_playlist_click(self, _e=None) -> None:
        if self._on_create_playlist is not None:
            self._on_create_playlist()
