"""ui/mobile/auth_webview_dialog.py — Overlay full-screen efímero de login WebView en Android."""

from __future__ import annotations

from typing import Callable, Optional

import flet as ft

from services.mobile.auth_webview import (
    get_auth_spec,
    persist_webview_cookies,
)
from ui.components.widgets import (
    _primary_btn,
    app_text,
    notify,
    safe_update,
)
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_TEXT
from ui.theme.icons import PIcons, app_icon_button
from ui.theme.tokens import (
    BG_DEEP,
    BG_PANEL,
    BORDER_MUTED,
    FS_BODY,
    FS_META,
    SPACE_1,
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
    """Abre un overlay full-screen con ``AuthWebView`` para iniciar sesión en Android.

    Evita anidar ``AlertDialog`` sobre ``ConfigWizard`` y evita ``SingleChildScrollView``
    sobre el PlatformView nativo (causa habitual de pantalla blanca y teclado roto).
    """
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
        max_lines=2,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    saved_flag = {"done": False, "saving": False}
    host_ref: dict[str, ft.Container | None] = {"host": None}

    def _remove_overlay() -> None:
        host = host_ref["host"]
        if host is None:
            return
        host_ref["host"] = None
        if hasattr(page, "overlay") and isinstance(page.overlay, list) and host in page.overlay:
            try:
                page.overlay.remove(host)
            except ValueError:
                pass
        safe_update(page)

    async def _collect_and_save(manual: bool = False) -> None:
        if saved_flag["done"] or saved_flag["saving"]:
            return
        saved_flag["saving"] = True
        try:
            merged: dict[str, str] = {}
            errors: list[str] = []
            for url in spec.cookie_urls:
                try:
                    chunk = await webview.get_cookies(url)
                    merged.update(chunk)
                except Exception as exc:
                    errors.append(type(exc).__name__)
                    continue
            if saved_flag["done"]:
                return
            ok, msg = persist_webview_cookies(platform, merged)
            if not ok:
                if manual:
                    detail = f" ({len(merged)} cookies leídas)" if not errors else f" (err: {errors[0]})"
                    status_txt.value = f"{msg}{detail}"
                    safe_update(status_txt)
                return

            saved_flag["done"] = True
            try:
                await webview.clear_cookies()
            except Exception:
                pass
            _remove_overlay()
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

    def _on_web_error(e) -> None:
        desc = ""
        data = getattr(e, "data", None)
        if isinstance(data, dict):
            desc = str(data.get("description") or "")
        elif data:
            desc = str(data)
        if desc:
            status_txt.value = f"Error de carga: {desc[:100]}"
            safe_update(status_txt)

    def _on_save_click(_e) -> None:
        page.run_task(_collect_and_save, True)

    def _on_reload_click(_e) -> None:
        async def _do_reload() -> None:
            try:
                await webview.reload()
            except Exception:
                pass

        page.run_task(_do_reload)

    def _on_close(_e) -> None:
        async def _cleanup() -> None:
            try:
                await webview.clear_cookies()
            except Exception:
                pass

        page.run_task(_cleanup)
        _remove_overlay()

    webview = AuthWebView(
        url=spec.login_url,
        expand=True,
        on_page_ended=_on_page_ended,
        on_web_resource_error=_on_web_error,
    )

    top_bar = ft.Container(
        bgcolor=BG_PANEL,
        border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
        padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_3, bottom=SPACE_2),
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_icon_button(
                            PIcons.X,
                            icon_color=TEXT_PRIMARY,
                            size=20,
                            tooltip="Cancelar",
                            on_click=_on_close,
                            width=40,
                            height=40,
                        ),
                        app_text(
                            f"Iniciar sesión — {platform}",
                            size=FS_BODY,
                            color=TEXT_PRIMARY,
                            font_family=FONT_HEADLINE_BOLD,
                            expand=True,
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                        app_icon_button(
                            PIcons.ARROWS_CLOCKWISE,
                            icon_color=TEXT_MUTED,
                            size=18,
                            tooltip="Recargar",
                            on_click=_on_reload_click,
                            width=38,
                            height=38,
                        ),
                        _primary_btn("Guardar", PIcons.CHECK, _on_save_click, height=36),
                    ],
                    spacing=SPACE_1,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=SPACE_2),
                    content=status_txt,
                ),
            ],
            spacing=SPACE_1,
            tight=True,
        ),
    )

    host = ft.Container(
        left=0,
        top=0,
        right=0,
        bottom=0,
        bgcolor=BG_DEEP,
        content=ft.SafeArea(
            expand=True,
            content=ft.Column(
                controls=[
                    top_bar,
                    ft.Container(expand=True, content=webview),
                ],
                spacing=0,
                expand=True,
            ),
        ),
    )
    host_ref["host"] = host
    if hasattr(page, "overlay") and isinstance(page.overlay, list):
        page.overlay.append(host)
    safe_update(page)
    return True
