"""
ui/dialogs/whats_new_dialog.py — Diálogo «Novedades» tras actualizar
════════════════════════════════════════════════════════════════════
Presenta las novedades de la versión en tarjetas enmarcadas con relieve de papel
Neo-Ukiyo (similar a los marcos de portada), clasificadas por categoría
(``feat`` / ``fix`` / ``improvement``) y cargadas desde
``resources/whats_new/<lang>.json``. Cada versión anterior tiene su
propia página, que se construye al visitarla.
"""

from __future__ import annotations

import logging
from typing import Callable, Sequence

import flet as ft

from core.config import APP_VERSION, REPO_URL
from core.i18n import t
from core.whats_new import (
    WhatsNewHistoryEntry,
    WhatsNewItem,
    WhatsNewRelease,
    get_whats_new_history,
)
from ui.components.dialogs import fit_scroll
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    apply_paper_relief,
    open_external,
    safe_update,
    status_chip,
)
from ui.theme.fonts import FONT_HEADLINE_BOLD, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    DISABLED_OPACITY,
    FS_BODY,
    FS_META,
    FS_SM,
    MOBILE_TOUCH_TARGET,
    MOTION_ENTER_MS,
    MOTION_EXIT_MS,
    PAPER_LIFT_SM,
    RADIUS_PILL,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

_LOG = logging.getLogger(__name__)
# px/s: un desplazamiento vertical algo torcido no cambia de versión.
_SWIPE_MIN_SPEED = 250.0

_KIND_STYLE: dict[str, tuple[str, str]] = {
    "feat": ("whats_new.kind.feat", ACCENT),
    "fix": ("whats_new.kind.fix", SUCCESS),
    "improvement": ("whats_new.kind.improvement", WARNING),
}


def _resolve_icon(name: str) -> str:
    glyph = getattr(PIcons, str(name or "").strip().upper(), None)
    return glyph if isinstance(glyph, str) and glyph else PIcons.SPARKLE


def _kind_badge(kind: str) -> tuple[ft.Control, str]:
    key, accent = _KIND_STYLE.get(kind, _KIND_STYLE["improvement"])
    badge = ft.Container(
        bgcolor=BG_INSET,
        border=ft.Border.all(0.8, accent),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=6, vertical=2),
        content=app_text(
            t(key),
            size=FS_META - 1,
            color=accent,
            font_family=mono_family("medium"),
        ),
    )
    return badge, accent


def _build_item_card(item: WhatsNewItem) -> ft.Container:
    badge, accent = _kind_badge(item.kind)
    icon_frame = ft.Container(
        width=36,
        height=36,
        bgcolor=BG_INSET,
        border=ft.Border.all(0.8, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment(0, 0),
        content=app_icon(_resolve_icon(item.icon), color=accent, size=18),
    )
    header_row = ft.Row(
        controls=[
            ft.Container(
                expand=True,
                content=app_text(
                    item.title,
                    size=FS_BODY - 1,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE_BOLD,
                ),
            ),
            badge,
        ],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    body_col = ft.Column(
        controls=[
            header_row,
            app_text(item.body, size=FS_SM, color=TEXT_MUTED),
        ],
        spacing=SPACE_1,
        expand=True,
        tight=True,
    )
    card = ft.Container(
        bgcolor=BG_SURFACE,
        border_radius=RADIUS_SM,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
        content=ft.Row(
            controls=[icon_frame, body_col],
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.START,
        ),
    )
    return apply_paper_relief(
        card,
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_CONTROL,
        canto_color=BORDER_LIGHT,
    )


def _open_release_url(page: ft.Page, version: str) -> None:
    url = f"{REPO_URL}/releases/tag/v{version}"
    open_external(page, url)


def _version_pill(version: str) -> ft.Container:
    return ft.Container(
        bgcolor=BG_INSET,
        border=ft.Border.all(0.8, ACCENT),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=8, vertical=2),
        content=app_text(
            f"v{version}",
            size=FS_META,
            color=ACCENT,
            font_family=mono_family("medium"),
        ),
    )


def _release_body(release: WhatsNewRelease) -> list[ft.Control]:
    controls: list[ft.Control] = []
    if release.summary:
        controls.append(app_text(release.summary, size=FS_SM, color=TEXT_MUTED))
    controls.append(ft.Container(height=SPACE_1))
    controls.extend(_build_item_card(item) for item in release.items)
    return controls


class ReleasePager:
    """Una versión por página, en orden: a la izquierda lo anterior, al final la actual."""

    def __init__(self, entries: Sequence[WhatsNewHistoryEntry]) -> None:
        self._entries = list(reversed(entries))
        self._pages: dict[int, ft.Container] = {}
        self.index = len(self._entries) - 1
        self._pill = ft.Container()
        self._prev = self._arrow(PIcons.CARET_LEFT, -1)
        self._next = self._arrow(PIcons.CARET_RIGHT, 1)
        self._dots = ft.Row(spacing=SPACE_1, tight=True)
        self.title = ft.Row(
            controls=[
                app_icon(PIcons.SPARKLE, color=ACCENT, size=18),
                ft.Text(t("whats_new.title"), size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
                self._pill,
                ft.Container(expand=True),
                self._prev,
                self._dots,
                self._next,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        from services import settings_store as _ss

        rm = False
        try:
            rm = bool(_ss.get_reduce_motion())
        except Exception:
            rm = False
        self._switcher = ft.AnimatedSwitcher(
            ft.Container(),
            duration=0 if rm else MOTION_ENTER_MS,
            reverse_duration=0 if rm else MOTION_EXIT_MS,
            transition=ft.AnimatedSwitcherTransition.FADE,
        )
        self.body = ft.Container(
            content=ft.GestureDetector(on_horizontal_drag_end=self._on_swipe, content=self._switcher),
        )
        self._show()

    @property
    def release(self) -> WhatsNewRelease:
        return self._entries[self.index].release

    def _arrow(self, glyph: str, step: int) -> ft.Container:
        return app_icon_button(
            glyph, lambda _e: self.go(self.index + step), size=18, icon_color=TEXT_PRIMARY,
            width=MOBILE_TOUCH_TARGET, height=MOBILE_TOUCH_TARGET,
        )

    def _on_swipe(self, e) -> None:
        speed = float(getattr(e, "primary_velocity", 0) or 0)
        if abs(speed) >= _SWIPE_MIN_SPEED:
            self.go(self.index + (1 if speed < 0 else -1))

    def go(self, index: int) -> None:
        if index == self.index or not 0 <= index < len(self._entries):
            return
        self.index = index
        self._show()
        safe_update(self.title)
        safe_update(self.body)

    def _show(self) -> None:
        self._pill.content = _version_pill(self.release.version)
        for arrow, target in ((self._prev, self.index - 1), (self._next, self.index + 1)):
            exists = 0 <= target < len(self._entries)
            arrow.disabled = not exists
            arrow.opacity = 1.0 if exists else DISABLED_OPACITY
            arrow.tooltip = f"v{self._entries[target].release.version}" if exists else None
            arrow.visible = len(self._entries) > 1
        self._dots.controls = [
            ft.Container(
                width=14 if n == self.index else 6, height=6, border_radius=RADIUS_PILL,
                bgcolor=ACCENT if n == self.index else BORDER_CONTROL,
            )
            for n in range(len(self._entries))
        ] if len(self._entries) > 1 else []
        self._switcher.content = self._page(self.index)

    def _page(self, index: int) -> ft.Container:
        """Las tarjetas de cada versión se crean al visitarla por primera vez."""
        if index not in self._pages:
            entry = self._entries[index]
            heading: list[ft.Control] = [
                app_text(entry.release.headline, size=15, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
            ]
            if entry.unseen and not entry.is_current:
                heading.insert(0, ft.Row([status_chip(t("whats_new.unseen"), kind="accent")], tight=True))
            page = fit_scroll(ft.Column([*heading, *_release_body(entry.release)], spacing=SPACE_2, tight=True))
            page.key = f"release-{entry.release.version}"
            self._pages[index] = page
        return self._pages[index]


def build_whats_new_dialog(
    page: ft.Page,
    entries: Sequence[WhatsNewHistoryEntry],
    *,
    on_dismiss: Callable[[], None] | None = None,
) -> ft.AlertDialog:
    """Construye el diálogo con una página por versión, de la más nueva a la más antigua."""
    pager = ReleasePager(entries)

    dismissed = [False]

    def _finish() -> None:
        if dismissed[0]:
            return
        dismissed[0] = True
        if on_dismiss is not None:
            try:
                on_dismiss()
            except Exception as exc:
                _LOG.debug("Error en on_dismiss de whats_new: %s", exc)

    def _close(_e=None) -> None:
        _finish()
        try:
            page.pop_dialog()
        except Exception:
            try:
                dlg.open = False
                page.update()
            except Exception:
                pass

    dlg = app_dialog(
        title=pager.title,
        content=pager.body,
        actions=[
            _ghost_btn(
                t("whats_new.btn_github"),
                PIcons.ARROW_SQUARE_OUT,
                lambda _e: _open_release_url(page, pager.release.version),
                height=34,
            ),
            _primary_btn(
                t("whats_new.btn_close"),
                PIcons.CHECK,
                _close,
                height=34,
            ),
        ],
        width=520,
        actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        page=page,
    )
    dlg.on_dismiss = lambda _e: _finish()
    dlg.data = pager
    dlg._own_scroll = True
    return dlg


def open_whats_new_dialog(
    page: ft.Page,
    *,
    version: str | None = None,
    last_seen_version: str = "",
    on_dismiss: Callable[[], None] | None = None,
) -> ft.AlertDialog | None:
    """Abre las novedades de ``version`` (default ``APP_VERSION``) y anteriores."""
    history = get_whats_new_history(version or APP_VERSION, last_seen_version)
    if not history:
        return None
    dlg = build_whats_new_dialog(page, history, on_dismiss=on_dismiss)
    show_dialog(page, dlg)
    return dlg
