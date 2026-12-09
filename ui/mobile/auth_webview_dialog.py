"""ui/mobile/auth_webview_dialog.py — Diálogo modal efímero de login WebView en Android."""

from __future__ import annotations

from typing import Callable, Optional

import flet as ft

from services.mobile.auth_webview import (
    get_auth_spec,
    persist_webview_cookies,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_text,
    close_dialog,
    notify,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    BG_SURFACE,
    BORDER_CONTROL,
    FS_BODY,
    FS_META,
    MOBILE_DIALOG_MARGIN,
    RADIUS_SHARP,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def open_auth_webview_dialog(
    page: ft.Page,
    platform: str,
    *,
    on_authenticated: Optional[Callable[[str], None]] = None,
) -> bool:
    """Abre un WebView modal efímero para iniciar sesión en ``platform`` en Android."""
    spec = get_auth_spec(platform)
    if spec is None:
        notify(page, f"Plataforma no soportada: {platform}", kind="error")
        return False

    try:
        from flet_auth_webview import AuthWebView
    except Exception:
        notify(
            page,
            "Extensión AuthWebView no disponible en esta compilación. Usa el código MELO1:.",
            kind="error",
        )
        return False

    status_txt = app_text(
        spec.hint,
        size=FS_META,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
    )
    saved_flag = {"done": False, "saving": False}
    dlg_ref: dict[str, ft.AlertDialog | None] = {"dlg": None}

    async def _collect_and_save(manual: bool = False) -> None:
        if saved_flag["done"] or saved_flag["saving"]:
            return
        saved_flag["saving"] = True
        try:
            merged: dict[str, str] = {}
            for url in spec.cookie_urls:
                try:
                    chunk = await webview.get_cookies(url)
                    merged.update(chunk)
                except Exception:
                    continue
            if saved_flag["done"]:
                return
            ok, msg = persist_webview_cookies(platform, merged)
            if not ok:
                if manual:
                    status_txt.value = msg
                    safe_update(status_txt)
                return

            saved_flag["done"] = True
            try:
                await webview.clear_cookies()
            except Exception:
                pass
            dlg = dlg_ref["dlg"]
            if dlg is not None:
                close_dialog(page, dlg)
            notify(page, msg, kind="success")
            if on_authenticated is not None:
                try:
                    on_authenticated(platform)
                except Exception:
                    pass
        finally:
            saved_flag["saving"] = False

    def _on_page_ended(_e) -> None:
        if not saved_flag["done"] and not saved_flag["saving"]:
            page.run_task(_collect_and_save, False)

    def _on_save_click(_e) -> None:
        page.run_task(_collect_and_save, True)

    def _on_close(_e) -> None:
        async def _cleanup() -> None:
            try:
                await webview.clear_cookies()
            except Exception:
                pass

        page.run_task(_cleanup)
        dlg = dlg_ref["dlg"]
        if dlg is not None:
            close_dialog(page, dlg)

    raw_w = float(getattr(page, "width", 0) or 360)
    raw_h = float(getattr(page, "height", 0) or 780)
    box_w = max(260, int(raw_w - MOBILE_DIALOG_MARGIN - 16))
    box_h = min(460, max(260, int(raw_h * 0.56)))

    webview = AuthWebView(
        url=spec.login_url,
        width=box_w,
        height=box_h,
        on_page_ended=_on_page_ended,
    )

    dlg = ft.AlertDialog(
        modal=True,
        scrollable=True,
        bgcolor=BG_SURFACE,
        title=app_text(
            f"Iniciar sesión — {platform}",
            size=FS_BODY,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
        ),
        content=ft.Column(
            controls=[
                status_txt,
                ft.Container(
                    width=box_w,
                    height=box_h,
                    border=ft.Border.all(1, BORDER_CONTROL),
                    border_radius=RADIUS_SHARP,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=webview,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
        actions=[
            _ghost_btn("Cancelar", PIcons.X, _on_close, height=36),
            _primary_btn("Guardar sesión", PIcons.CHECK, _on_save_click, height=36),
        ],
        actions_alignment=ft.MainAxisAlignment.END,
    )
    dlg_ref["dlg"] = dlg
    show_dialog(page, dlg)
    return True
