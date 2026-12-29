"""ui/mobile/mini_player.py — Mini-reproductor compacto de una línea para móvil.

Se acopla inmediatamente encima de la ``NavigationBar`` en modo compacto:
- Barra de progreso superior delgada (``MOBILE_MINI_PROGRESS_H`` px).
- Miniatura de portada (``_thumb_content_for``), título y artista truncados.
- Botón táctil Play/Pausa de 48×48 dp (``MOBILE_TOUCH_TARGET``).
- Tocar el cuerpo abre la escena «Reproduciendo» (``open_now_playing_scene``).
- Sin control de volumen ni visualizador CAVA (reservados a escritorio).
"""

from __future__ import annotations

import os
from typing import Any

import flet as ft

from core.i18n import t
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.widgets import app_text, safe_update
from ui.theme.fonts import font_family_for
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    FS_META,
    FS_SM,
    MOBILE_MINI_PLAYER_H,
    MOBILE_MINI_PROGRESS_H,
    MOBILE_MINI_THUMB_SZ,
    MOBILE_TOUCH_TARGET,
    RADIUS_NONE,
    RADIUS_SHARP,
    SKELETON_DARK,
    SPACE_0,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


class MobileMiniPlayer(ft.Container):
    """Mini-reproductor de 1 línea acoplado sobre la barra de navegación móvil."""

    def __init__(self, page: ft.Page, player_bar: Any) -> None:
        self._page_ref = page
        self._player_bar = player_bar
        # Aviso al dock: hay o no pista que mostrar.
        self.on_visibility = None
        self._last_thumb_url: str | None = None
        self._progress_bar = ft.ProgressBar(
            value=0.0,
            height=MOBILE_MINI_PROGRESS_H,
            color=ACCENT,
            bgcolor=BORDER_MUTED,
            border_radius=RADIUS_NONE,
        )
        from ui.player.bar_layout import VinylDisc

        self._disc = VinylDisc(size=36, compact=True, left=14, top=3)
        from ui.theme import tokens as _tok

        self._thumb = ft.Container(
            width=MOBILE_MINI_THUMB_SZ,
            height=MOBILE_MINI_THUMB_SZ,
            left=0,
            top=0,
            border_radius=_tok.RADIUS_ART,
            bgcolor=SKELETON_DARK,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for("", box=MOBILE_MINI_THUMB_SZ, icon_size=18),
        )
        self._thumb_disc = ft.Stack(
            width=MOBILE_MINI_THUMB_SZ + 12,
            height=MOBILE_MINI_THUMB_SZ,
            controls=[self._disc, self._thumb],
        )
        self._title_text = app_text(
            "",
            size=FS_SM,
            color=TEXT_PRIMARY,
            font_family=font_family_for("", "semibold"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._artist_text = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=font_family_for(""),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._play_btn = app_icon_button(
            PIcons.PLAY,
            icon_color=TEXT_PRIMARY,
            size=22,
            tooltip=t("player.bar.play_pause"),
            on_click=self._on_play_pause,
            width=44,
            height=MOBILE_TOUCH_TARGET,
        )
        self._next_btn = app_icon_button(
            PIcons.SKIP_FORWARD,
            icon_color=TEXT_PRIMARY,
            size=20,
            tooltip=t("player.bar.next"),
            on_click=self._on_next_track,
            width=40,
            height=MOBILE_TOUCH_TARGET,
        )

        body_tap = ft.Container(
            ink=True,
            padding=ft.Padding.only(left=SPACE_3, right=SPACE_2),
            on_click=self._on_open_now_playing,
            content=ft.Row(
                controls=[
                    self._thumb_disc,
                    ft.Column(
                        controls=[self._title_text, self._artist_text],
                        spacing=SPACE_0,
                        tight=True,
                        expand=True,
                        alignment=ft.MainAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        self._body_gesture = ft.GestureDetector(
            content=body_tap,
            expand=True,
            on_long_press=self._on_long_press,
            on_secondary_tap_down=self._on_secondary_tap_down,
            on_horizontal_drag_end=self._on_horizontal_drag_end,
        )

        content_row = ft.Row(
            controls=[
                self._body_gesture,
                self._play_btn,
                self._next_btn,
            ],
            spacing=SPACE_0,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
        )

        from ui.components.widgets import fade_hairline
        from ui.theme.tokens import ACCENT_HALO, BORDER_LIGHT

        self._top_hairline = fade_hairline(center_color=BORDER_LIGHT, halo_color=ACCENT_HALO)
        super().__init__(
            height=MOBILE_MINI_PLAYER_H,
            bgcolor=BG_PANEL,
            gradient=ft.LinearGradient(
                begin=ft.Alignment.TOP_CENTER,
                end=ft.Alignment.BOTTOM_CENTER,
                colors=[BG_SURFACE, BG_PANEL],
            ),
            border_radius=RADIUS_NONE,
            padding=SPACE_0,
            visible=False,
            content=ft.Column(
                controls=[
                    self._top_hairline,
                    self._progress_bar,
                    ft.Container(content=content_row, expand=True),
                ],
                spacing=SPACE_0,
                expand=True,
            ),
        )

        self.refresh_surface_style(update=False)

        if player_bar is not None:
            if hasattr(player_bar, "subscribe"):
                player_bar.subscribe(self.sync_from_player)
            if hasattr(player_bar, "subscribe_position"):
                player_bar.subscribe_position(self._on_position)
            if hasattr(player_bar, "subscribe_disc"):
                player_bar.subscribe_disc(self._on_disc_motion)
            self.sync_from_player()

    def refresh_surface_style(self, *, update: bool = True) -> None:
        from ui.components.surfaces import apply_surface_style
        from ui.theme import tokens as _tok

        self._top_hairline.visible = (
            _tok.ACTIVE_SURFACE_STYLE == "docked" and not _tok.ACTIVE_GLASS_EFFECT
        )
        apply_surface_style(self, kind="mini_player", is_mobile=True)
        if update:
            safe_update(self)

    def _on_play_pause(self, _e=None) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        pb = self._player_bar
        if pb is not None and hasattr(pb, "_on_play_pause_click"):
            pb._on_play_pause_click(None)

    def _on_next_track(self, _e=None) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        pb = self._player_bar
        if pb is not None and hasattr(pb, "_on_next_click"):
            pb._on_next_click(None)

    def _on_prev_track(self, _e=None) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        pb = self._player_bar
        if pb is not None and hasattr(pb, "_on_prev_click"):
            pb._on_prev_click(None)

    def _on_horizontal_drag_end(self, e) -> None:
        vel = getattr(e, "primary_velocity", None)
        if vel is None:
            vel_obj = getattr(e, "velocity", None)
            vel = getattr(vel_obj, "x", 0.0) if vel_obj is not None else 0.0
        try:
            speed = float(vel or 0.0)
        except (TypeError, ValueError):
            return
        if speed <= -240.0:
            self._on_next_track()
        elif speed >= 240.0:
            self._on_prev_track()

    def _open_track_menu(self, *, x: float | None = None, y: float | None = None) -> None:
        pb = self._player_bar
        queue = getattr(pb, "queue", None) if pb is not None else None
        if getattr(queue, "current", None) is None:
            return
        from ui.components.context_menu import show_context_menu
        from ui.components.widgets import haptic

        haptic(self._page_ref, "medium")
        actions_fn = getattr(pb, "build_active_track_actions", None)
        if not callable(actions_fn):
            from ui.player.bar_actions import build_active_track_actions

            actions_fn = lambda: build_active_track_actions(pb)
        show_context_menu(
            self._page_ref,
            actions_fn,
            title=self._title_text.value or None,
            x=x,
            y=y,
        )

    def _on_long_press(self, _e=None) -> None:
        self._open_track_menu()

    def _on_secondary_tap_down(self, e) -> None:
        pos = getattr(e, "global_position", None)
        self._open_track_menu(
            x=getattr(pos, "x", None),
            y=getattr(pos, "y", None),
        )

    def _on_open_now_playing(self, _e=None) -> None:
        pb = self._player_bar
        if pb is not None and hasattr(pb, "open_now_playing_scene"):
            pb.open_now_playing_scene()

    def _on_position(self, pos_ms: int, dur_ms: int) -> None:
        ratio = max(0.0, min(1.0, float(pos_ms) / float(dur_ms))) if dur_ms > 0 else 0.0
        if self._progress_bar.value != ratio:
            self._progress_bar.value = ratio
            safe_update(self._progress_bar)

    def _on_disc_motion(self, spin: bool) -> None:
        self._disc.set_spinning(spin and bool(self.visible))

    def sync_from_player(self) -> None:
        """Sincroniza portada, metadatos, icono de reproducción y visibilidad."""
        pb = self._player_bar
        queue = getattr(pb, "queue", None) if pb is not None else None
        item = getattr(queue, "current", None) if queue is not None else None
        if item is None:
            self._disc.set_spinning(False)
            if self.visible:
                self.visible = False
                safe_update(self)
                if self.on_visibility is not None:
                    self.on_visibility(False)
            return

        tr = getattr(item, "track", None)
        title = (getattr(tr, "name", "") or os.path.basename(getattr(item, "path", "") or "")) or "—"
        artist = getattr(tr, "artist", "") or t("player.common.local_file")
        img_url = getattr(tr, "img_url", "") or ""
        playing = bool(getattr(pb, "is_playing", False))

        self._title_text.value = title
        self._title_text.font_family = font_family_for(title, "semibold")
        self._artist_text.value = artist
        self._artist_text.font_family = font_family_for(artist)

        if img_url != self._last_thumb_url:
            self._last_thumb_url = img_url
            update_thumb_content(self._thumb, img_url, box=MOBILE_MINI_THUMB_SZ, icon_size=18)

        glyph = PIcons.PAUSE if playing else PIcons.PLAY
        self._play_btn.content = app_icon(glyph, size=22, color=ACCENT if playing else TEXT_PRIMARY)
        self._play_btn.tooltip = t("home.continue.btn.pause") if playing else t("playlist_detail.btn.play")

        pos_ms = int(getattr(pb, "_position_ms", 0) or 0)
        dur_ms = int(getattr(pb, "_duration_ms", 0) or 0)
        self._progress_bar.value = (
            max(0.0, min(1.0, float(pos_ms) / float(dur_ms))) if dur_ms > 0 else 0.0
        )
        self.visible = True
        should_spin = getattr(pb, "disc_should_spin", None)
        self._disc.set_spinning(should_spin() if callable(should_spin) else playing)
        safe_update(self)
        if self.on_visibility is not None:
            self.on_visibility(True)

    def dispose(self) -> None:
        """Desuscribe listeners del reproductor al desmontar."""
        pb = self._player_bar
        if pb is None:
            return
        if hasattr(pb, "unsubscribe"):
            pb.unsubscribe(self.sync_from_player)
        if hasattr(pb, "unsubscribe_position"):
            pb.unsubscribe_position(self._on_position)
        if hasattr(pb, "unsubscribe_disc"):
            pb.unsubscribe_disc(self._on_disc_motion)
