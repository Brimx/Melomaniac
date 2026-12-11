"""Control Flet AuthWebView respaldado por flutter_inappwebview + CookieManager nativo."""

from typing import Optional

import flet as ft

# User-Agent Chrome móvil estándar (sin marcador '; wv)') para compatibilidad con OAuth/Google/Spotify.
DEFAULT_MOBILE_USER_AGENT = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Mobile Safari/537.36"
)


@ft.control("AuthWebView")
class AuthWebView(ft.LayoutControl):
    """WebView modal efímero con acceso al CookieManager nativo (incluye cookies HttpOnly)."""

    url: str = ""
    user_agent: Optional[str] = DEFAULT_MOBILE_USER_AGENT
    on_page_started: Optional[ft.ControlEventHandler["AuthWebView"]] = None
    on_page_ended: Optional[ft.ControlEventHandler["AuthWebView"]] = None
    on_web_resource_error: Optional[ft.ControlEventHandler["AuthWebView"]] = None
    on_nav_diagnostic: Optional[ft.ControlEventHandler["AuthWebView"]] = None

    async def get_cookies(self, url: Optional[str] = None) -> dict[str, str]:
        """Lee cookies (incluidas HttpOnly) desde el CookieManager nativo para ``url``."""
        target = (url or self.url or "").strip()
        if not target:
            return {}
        res = await self._invoke_method("get_cookies", {"url": target})
        if isinstance(res, dict):
            return {str(k): str(v) for k, v in res.items() if k is not None and v is not None}
        return {}

    async def clear_cookies(self) -> bool:
        """Limpia las cookies del WebView efímero."""
        res = await self._invoke_method("clear_cookies")
        return bool(res)

    async def load_url(self, url: str) -> None:
        """Navega a una nueva URL."""
        target = (url or "").strip()
        if not target:
            return
        self.url = target
        await self._invoke_method("load_url", {"url": target})

    async def reload(self) -> None:
        """Recarga la página actual."""
        await self._invoke_method("reload")

    async def go_back(self) -> bool:
        """Retrocede una página en el historial del WebView; devuelve False si no hay historial."""
        res = await self._invoke_method("go_back")
        return bool(res)
