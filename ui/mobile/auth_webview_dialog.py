"""ui/mobile/auth_webview_dialog.py — Overlay full-screen efímero de login WebView en Android."""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional

import flet as ft

from core.i18n import t
from services.authentication import PreFlightResult

from services.mobile.auth_webview import (
    extract_platform_credentials,
    format_nav_diagnostic,
    get_auth_spec,
    save_webview_session,
    tls_ca_diagnostic,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_text,
    notify,
    safe_update,
)

logger = logging.getLogger(__name__)
_saving_platforms: set[str] = set()
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_TEXT
from ui.theme.icons import PIcons, app_icon_button
from ui.theme.tokens import (
    BG_DEEP,
    BG_PANEL,
    BORDER_MUTED,
    ERROR_COL,
    FS_BODY,
    FS_META,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)


def open_auth_webview_dialog(
    page: ft.Page,
    platform: str,
    *,
    on_authenticated: Optional[Callable[[str], None]] = None,
    verify_session: Optional[Callable[[str], Awaitable[PreFlightResult]]] = None,
) -> bool:
    """Abre un overlay full-screen con ``AuthWebView`` para iniciar sesión en Android.

    Evita anidar ``AlertDialog`` sobre ``ConfigWizard`` y evita ``SingleChildScrollView``
    sobre el PlatformView nativo (causa habitual de pantalla blanca y teclado roto).
    """
    spec = get_auth_spec(platform)
    if spec is None:
        notify(page, t("mobile.auth.unsupported", platform=platform), kind="error")
        return False

    try:
        from flet_auth_webview import AuthWebView
    except Exception:
        notify(
            page,
            t("mobile.auth.unavailable"),
            kind="error",
        )
        return False

    status_txt = app_text(
        t(spec.hint),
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

    async def _read_all_cookies() -> tuple[dict[str, str], list[str]]:
        merged: dict[str, str] = {}
        errors: list[str] = []
        for url in spec.cookie_urls:
            try:
                chunk = await webview.get_cookies(url)
                merged.update(chunk)
            except Exception as exc:
                errors.append(type(exc).__name__)
                continue
        return merged, errors

    async def _probe_cookies() -> None:
        """Solo actualiza el indicador visual al detectar cookies; nunca cierra solo."""
        if saved_flag["done"] or saved_flag["saving"]:
            return
        merged, _errors = await _read_all_cookies()
        if saved_flag["done"] or saved_flag["saving"]:
            return
        if extract_platform_credentials(platform, merged) is not None:
            status_txt.value = t("mobile.auth.detected")
            status_txt.color = SUCCESS
            safe_update(status_txt)

    async def _collect_and_save(manual: bool = True) -> None:
        if saved_flag["done"] or saved_flag["saving"] or platform in _saving_platforms:
            return
        saved_flag["saving"] = True
        _saving_platforms.add(platform)
        try:
            status_txt.value = t("mobile.auth.reading")
            status_txt.color = TEXT_MUTED
            safe_update(status_txt)

            merged, errors = await _read_all_cookies()
            if saved_flag["done"] or host_ref["host"] is None:
                return

            try:
                ok, msg, restore = await asyncio.to_thread(save_webview_session, platform, merged)
            except OSError:
                status_txt.value = t("mobile.auth.storage_error")
                status_txt.color = ERROR_COL
                safe_update(status_txt)
                return
            if not ok:
                detail = f" ({len(merged)} cookies)" if not errors else f" (err: {errors[0]})"
                status_txt.value = f"{msg}{detail}"
                status_txt.color = WARNING
                safe_update(status_txt)
                return

            verified = False
            if verify_session is not None:
                status_txt.value = t("mobile.auth.verifying")
                status_txt.color = TEXT_MUTED
                safe_update(status_txt)
                try:
                    result = await verify_session(platform)
                except Exception as exc:
                    logger.info("Mobile session verification failed (%s)", type(exc).__name__)
                    result = PreFlightResult(platform)
                if result.rejected:
                    try:
                        await asyncio.to_thread(restore)
                    except OSError:
                        status_txt.value = t("mobile.auth.storage_error")
                    else:
                        status_txt.value = t("mobile.auth.rejected", detail=(result.error or t("mobile.auth.no_detail"))[:120])
                    status_txt.color = ERROR_COL
                    safe_update(status_txt)
                    return
                verified = result.ok
                if not verified and "Could not find a suitable TLS CA certificate bundle" in result.error:
                    diagnostic = await asyncio.to_thread(tls_ca_diagnostic)
                    logger.info("Mobile session TLS diagnostic: %s", diagnostic)

            saved_flag["done"] = True
            try:
                await webview.clear_cookies()
            except Exception:
                pass
            _remove_overlay()
            notify(
                page, msg if verified else t("mobile.auth.saved_unverified"),
                kind="success" if verified else "warning",
            )
            if on_authenticated is not None:
                try:
                    on_authenticated(platform)
                except Exception:
                    pass
        finally:
            saved_flag["saving"] = False
            _saving_platforms.discard(platform)

    def _on_page_ended(_e) -> None:
        if not saved_flag["done"] and not saved_flag["saving"]:
            page.run_task(_probe_cookies)

    def _on_web_error(e) -> None:
        desc = ""
        data = getattr(e, "data", None)
        if isinstance(data, dict):
            desc = str(data.get("description") or "")
        elif data:
            desc = str(data)
        if desc:
            status_txt.value = t("mobile.auth.load_error", detail=desc[:100])
            safe_update(status_txt)

    def _on_nav_diagnostic(e) -> None:
        data = getattr(e, "data", None)
        summary = format_nav_diagnostic(data)
        if not summary:
            return
        logger.info("[AuthWebView:%s] %s", platform, summary)
        if spec.recovery_url and isinstance(data, dict):
            kind = str(data.get("kind") or "").strip().lower()
            if kind == "blocked_scheme":
                status_txt.value = t("mobile.auth.recovery_blocked")
                status_txt.color = WARNING
                safe_update(status_txt)

    def _on_recovery_click(_e) -> None:
        if not spec.recovery_url:
            return

        async def _load_recovery() -> None:
            # El desbloqueo debe completarse dentro de la app: cargar la
            # recuperación en este mismo WebView en vez de salir al navegador.
            try:
                await webview.load_url(spec.recovery_url)
                status_txt.value = t("mobile.auth.recovery_opened")
                status_txt.color = TEXT_MUTED
            except Exception:
                status_txt.value = t("mobile.auth.recovery_fallback", url=spec.recovery_url)
                status_txt.color = WARNING
            safe_update(status_txt)

        page.run_task(_load_recovery)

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

    wv_kwargs: dict[str, Any] = {
        "url": spec.login_url,
        "expand": True,
        "on_page_ended": _on_page_ended,
        "on_web_resource_error": _on_web_error,
    }
    if hasattr(AuthWebView, "on_nav_diagnostic") or "on_nav_diagnostic" in getattr(
        AuthWebView, "__annotations__", {}
    ):
        wv_kwargs["on_nav_diagnostic"] = _on_nav_diagnostic
    webview = AuthWebView(**wv_kwargs)

    top_bar_controls: list[ft.Control] = [
        ft.Row(
            controls=[
                app_icon_button(
                    PIcons.X,
                    icon_color=TEXT_PRIMARY,
                    size=20,
                    tooltip=t("dialogs.common.cancel"),
                    on_click=_on_close,
                    width=40,
                    height=40,
                ),
                app_text(
                    t("mobile.auth.title", platform=platform),
                    size=FS_BODY,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE_BOLD,
                    expand=True,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                app_icon_button(
                    PIcons.ARROWS_CLOCKWISE,
                    icon_color=TEXT_PRIMARY,
                    size=18,
                    tooltip=t("mobile.auth.reload"),
                    on_click=_on_reload_click,
                    width=38,
                    height=38,
                ),
                _primary_btn(t("dialogs.common.save"), PIcons.CHECK, _on_save_click, height=36),
            ],
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        ft.Container(
            padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_1, bottom=SPACE_1),
            content=status_txt,
        ),
    ]
    if spec.recovery_url:
        top_bar_controls.append(
            ft.Container(
                padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, bottom=SPACE_1),
                content=ft.Row(
                    controls=[
                        _ghost_btn(
                            t(spec.recovery_label),
                            PIcons.ARROW_SQUARE_OUT,
                            _on_recovery_click,
                            height=34,
                        ),
                    ],
                    spacing=SPACE_1,
                ),
            )
        )

    top_bar = ft.Container(
        bgcolor=BG_PANEL,
        border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
        padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_3, bottom=SPACE_2),
        content=ft.Column(
            controls=top_bar_controls,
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
    def _on_back_press(_e) -> None:
        """Botón Atrás de Android: retrocede en el historial del WebView antes de cerrar."""
        if not hasattr(webview, "go_back"):
            _on_close(_e)
            return

        async def _try_back() -> None:
            went_back = False
            try:
                went_back = bool(await webview.go_back())
            except Exception:
                went_back = False
            if not went_back:
                _on_close(None)

        page.run_task(_try_back)

    host_ref["host"] = host
    host.data = "__auth_webview_overlay__"
    host._webview_close = _on_back_press  # type: ignore[attr-defined]
    if hasattr(page, "overlay") and isinstance(page.overlay, list):
        page.overlay.append(host)
    safe_update(page)
    return True
