"""Cabecera compacta del detalle de playlist: aparece al bajar, con título y reproducir."""

from __future__ import annotations

import flet as ft

from core.i18n import t
from ui.components.surfaces import apply_surface_style
from ui.components.widgets import app_text, safe_update, spawn_task
from ui.theme import tokens as tk
from ui.theme.fonts import FONT_HEADLINE_BOLD
from ui.theme.icons import PIcons, app_icon_button

# Desplazamiento a partir del cual la portada y el botón grande ya no se ven.
STICKY_THRESHOLD = 190.0


class PlaylistStickyBar(ft.Container):
    """Una sola superficie de cristal, fija sobre la lista."""

    def __init__(self, title: str, on_play, on_top) -> None:
        self._title = app_text(
            title, size=tk.FS_BODY, color=tk.TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD,
            max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._play = app_icon_button(
            PIcons.PLAY, on_play, tooltip=t("playlist_detail.btn.play"), icon_color=tk.ACCENT,
            width=tk.MOBILE_TOUCH_TARGET, height=tk.MOBILE_TOUCH_TARGET,
        )
        super().__init__(
            left=0, right=0, top=0,
            height=tk.MOBILE_TOUCH_TARGET + 2,
            visible=False,
            padding=ft.Padding.only(left=tk.SPACE_3),
            content=ft.Row([
                ft.Container(self._title, expand=True, on_click=on_top, alignment=ft.Alignment.CENTER_LEFT,
                             height=tk.MOBILE_TOUCH_TARGET),
                self._play,
            ], spacing=tk.SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        )
        self.refresh_surface_style(update=False)

    def refresh_surface_style(self, *, update: bool = True) -> None:
        apply_surface_style(self, kind="popover")
        self.border_radius = tk.RADIUS_SM
        if update:
            safe_update(self)

    def show(self, past: bool) -> None:
        if self.visible != past:
            self.visible = past
            safe_update(self)

    def follow(self, e) -> None:
        """Manejador de ``on_scroll`` para listas de Flet."""
        self.show(float(getattr(e, "pixels", 0) or 0) > STICKY_THRESHOLD)

    def set_title(self, title: str) -> None:
        self._title.value = title

    def set_playable(self, playable: bool) -> None:
        self._play.visible = playable


def attach_sticky_bar(view, list_host: ft.Control) -> ft.Control:
    """Superpone la cabecera compacta a ``list_host`` y devuelve el conjunto."""
    async def _to_top() -> None:
        try:
            if view._native_list is not None:
                await view._native_list.scroll_to_top(animate=True)
            else:
                await view._list_view.scroll_to(offset=0, duration=tk.MOTION_PANEL_MS)
        except Exception:
            pass

    def _on_top(_e=None) -> None:
        coro = _to_top()
        if spawn_task(coro) is None:
            coro.close()

    view._sticky_bar = PlaylistStickyBar(view.summary.name, view._on_play_all, _on_top)
    return ft.Stack([list_host, view._sticky_bar], expand=True, fit=ft.StackFit.EXPAND)
