"""
ui/dialogs/whats_new_dialog.py — Diálogo «Novedades» tras actualizar
════════════════════════════════════════════════════════════════════
Presenta las novedades de la versión en tarjetas enmarcadas con relieve de papel
Neo-Ukiyo (similar a los marcos de portada), clasificadas por categoría
(``feat`` / ``fix`` / ``improvement``) y cargadas desde
``resources/whats_new/<lang>.json``.
"""

from __future__ import annotations

import logging
from typing import Callable
import webbrowser

import flet as ft

from core.config import APP_VERSION, REPO_URL
from core.i18n import t
from core.whats_new import WhatsNewItem, WhatsNewRelease, get_whats_new
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    apply_paper_relief,
)
from ui.theme.fonts import FONT_HEADLINE_BOLD, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_BODY,
    FS_META,
    FS_SM,
    PAPER_LIFT_SM,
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
    try:
        launcher = getattr(page, "launch_url", None)
        if callable(launcher):
            res = launcher(url)
            if res is not None and hasattr(res, "__await__"):
                page.run_task(lambda: res)
            return
    except Exception as exc:
        _LOG.debug("page.launch_url falló para %s: %s", url, exc)
    try:
        webbrowser.open(url)
    except Exception as exc:
        _LOG.debug("webbrowser.open falló para %s: %s", url, exc)


def build_whats_new_dialog(
    page: ft.Page,
    release: WhatsNewRelease,
    *,
    on_dismiss: Callable[[], None] | None = None,
) -> ft.AlertDialog:
    """Construye el ``AlertDialog`` de novedades para ``release``."""
    version_pill = ft.Container(
        bgcolor=BG_INSET,
        border=ft.Border.all(0.8, ACCENT),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=8, vertical=2),
        content=app_text(
            f"v{release.version}",
            size=FS_META,
            color=ACCENT,
            font_family=mono_family("medium"),
        ),
    )
    title_ctrl = ft.Row(
        controls=[
            app_icon(PIcons.SPARKLE, color=ACCENT, size=18),
            ft.Text(
                t("whats_new.title"),
                size=14,
                color=TEXT_PRIMARY,
                font_family=FONT_HEADLINE_BOLD,
            ),
            version_pill,
        ],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    content_controls: list[ft.Control] = [
        app_text(
            release.headline,
            size=15,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
        ),
    ]
    if release.summary:
        content_controls.append(
            app_text(release.summary, size=FS_SM, color=TEXT_MUTED)
        )
    content_controls.append(ft.Container(height=SPACE_1))
    content_controls.extend(_build_item_card(item) for item in release.items)

    body = ft.Column(
        controls=content_controls,
        spacing=SPACE_2,
        tight=True,
    )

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
        title=title_ctrl,
        content=ft.Container(
            content=body,
            padding=ft.Padding.only(right=SPACE_1, bottom=SPACE_2),
        ),
        actions=[
            _ghost_btn(
                t("whats_new.btn_github"),
                PIcons.ARROW_SQUARE_OUT,
                lambda _e: _open_release_url(page, release.version),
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
        scrollable=True,
        page=page,
    )
    dlg.on_dismiss = lambda _e: _finish()
    return dlg


def open_whats_new_dialog(
    page: ft.Page,
    *,
    version: str | None = None,
    on_dismiss: Callable[[], None] | None = None,
) -> ft.AlertDialog | None:
    """Abre el diálogo de novedades para ``version`` (default ``APP_VERSION``)."""
    release = get_whats_new(version or APP_VERSION)
    if release is None:
        return None
    dlg = build_whats_new_dialog(page, release, on_dismiss=on_dismiss)
    page.show_dialog(dlg)
    return dlg
