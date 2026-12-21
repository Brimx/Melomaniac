"""ui/shell/title_bar.py — Barra de título personalizada integrada al tema.

Oculta la barra nativa del sistema (`page.window.title_bar_hidden = True`) y
ofrece un área de arrastre nativa (`ft.WindowDragArea`) junto a los controles
minimizar, maximizar/restaurar y cerrar con los tokens de Melomaniac.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any

import flet as ft

from core.i18n import t
from ui.components.widgets import app_text, safe_update
from ui.shell.nav_rail import brand_logo_bytes
from ui.theme import tokens
from ui.theme.fonts import brand_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    BG_PANEL,
    MOTION_HOVER_MS,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
    TITLE_BAR_BTN_W,
    TITLE_BAR_H,
)


class CustomTitleBar(ft.Container):
    """Barra superior de ventana con arrastre nativo y controles de ventana."""

    def __init__(self, page: ft.Page, *, on_close: Any = None) -> None:
        self._page_ref = page
        self._on_close_cb = on_close
        self._maximized = bool(getattr(getattr(page, "window", None), "maximized", False))

        self._brand_txt = app_text(
            "MELOMANIAC",
            size=11,
            color=TEXT_PRIMARY,
            font_family=brand_family("bold"),
            style=ft.TextStyle(letter_spacing=2.2),
        )
        drag_content = ft.Container(
            content=ft.Row(
                controls=[
                    ft.Image(
                        src=brand_logo_bytes(),
                        width=16,
                        height=16,
                        fit=ft.BoxFit.CONTAIN,
                    ),
                    self._brand_txt,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            padding=ft.Padding.only(left=SPACE_3),
            height=TITLE_BAR_H,
            alignment=ft.Alignment.CENTER_LEFT,
        )
        self._drag_area = ft.WindowDragArea(
            content=drag_content,
            maximizable=True,
            expand=True,
        )

        self._min_ico = app_icon(PIcons.MINUS, size=14, color=TEXT_MUTED)
        self._max_ico = app_icon(
            PIcons.COPY if self._maximized else PIcons.SQUARE,
            size=13,
            color=TEXT_MUTED,
        )
        self._close_ico = app_icon(PIcons.X, size=14, color=TEXT_MUTED)

        self._min_btn = self._build_win_btn(
            self._min_ico,
            t("window.minimize"),
            self._on_minimize,
            danger=False,
        )
        self._max_btn = self._build_win_btn(
            self._max_ico,
            t("window.restore") if self._maximized else t("window.maximize"),
            self._on_toggle_maximize,
            danger=False,
        )
        self._close_btn = self._build_win_btn(
            self._close_ico,
            t("window.close"),
            self._on_close,
            danger=True,
        )

        from ui.components.widgets import fade_hairline
        from ui.theme.tokens import ACCENT_HALO, BORDER_CONTROL

        super().__init__(
            height=TITLE_BAR_H,
            bgcolor=BG_PANEL,
            padding=0,
            content=ft.Column(
                controls=[
                    ft.Container(
                        expand=True,
                        content=ft.Row(
                            controls=[
                                self._drag_area,
                                self._min_btn,
                                self._max_btn,
                                self._close_btn,
                            ],
                            spacing=0,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ),
                    fade_hairline(center_color=BORDER_CONTROL, halo_color=ACCENT_HALO),
                ],
                spacing=0,
                expand=True,
            ),
        )

    def _build_win_btn(
        self,
        icon: ft.Text,
        tooltip: str,
        on_click,
        *,
        danger: bool,
    ) -> ft.Container:
        btn = ft.Container(
            content=icon,
            width=TITLE_BAR_BTN_W,
            height=TITLE_BAR_H,
            alignment=ft.Alignment.CENTER,
            tooltip=tooltip,
            bgcolor=ft.Colors.TRANSPARENT,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_click=on_click,
        )

        def _on_hover(e: ft.HoverEvent) -> None:
            hovered = e.data == "true" or e.data is True
            if hovered:
                btn.bgcolor = tokens.ERROR_COL if danger else tokens.BG_HOVER
                icon.color = tokens.ON_ACCENT if danger else tokens.TEXT_PRIMARY
            else:
                btn.bgcolor = ft.Colors.TRANSPARENT
                icon.color = tokens.TEXT_MUTED
            safe_update(btn)

        btn.on_hover = _on_hover
        return btn

    def sync_maximized(self, maximized: bool) -> None:
        """Sincroniza el icono y tooltip del botón maximizar/restaurar."""
        self._maximized = bool(maximized)
        self._max_ico.value = PIcons.COPY if self._maximized else PIcons.SQUARE
        self._max_btn.tooltip = t("window.restore") if self._maximized else t("window.maximize")
        safe_update(self._max_btn)

    def refresh_theme(self) -> None:
        """Actualiza colores al cambiar de tema en vivo."""
        self.bgcolor = tokens.BG_PANEL
        self.border = ft.Border.only(bottom=ft.BorderSide(1, tokens.BORDER_MUTED))
        self._brand_txt.color = tokens.TEXT_PRIMARY
        for ico in (self._min_ico, self._max_ico, self._close_ico):
            ico.color = tokens.TEXT_MUTED
        safe_update(self)

    def _on_minimize(self, _e: Any = None) -> None:
        win = getattr(self._page_ref, "window", None)
        if win is None:
            return
        try:
            win.minimized = True
            self._page_ref.update()
        except Exception:
            pass

    def _on_toggle_maximize(self, _e: Any = None) -> None:
        win = getattr(self._page_ref, "window", None)
        if win is None:
            return
        try:
            new_state = not bool(getattr(win, "maximized", self._maximized))
            win.maximized = new_state
            self.sync_maximized(new_state)
            self._page_ref.update()
        except Exception:
            pass

    def _on_close(self, _e: Any = None) -> None:
        if callable(self._on_close_cb):
            try:
                self._on_close_cb()
                return
            except Exception:
                pass
        win = getattr(self._page_ref, "window", None)
        close_fn = getattr(win, "close", None) if win is not None else None
        if not callable(close_fn):
            return
        if inspect.iscoroutinefunction(close_fn):
            async def _do_close() -> None:
                try:
                    await close_fn()
                except Exception:
                    pass

            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(_do_close)
                    return
                except Exception:
                    pass
            try:
                asyncio.get_running_loop().create_task(_do_close())
            except RuntimeError:
                pass
            return
        try:
            close_fn()
        except Exception:
            pass


__all__ = ["CustomTitleBar"]
