"""services/mobile — Utilidades de transferencia y soporte móvil."""

from __future__ import annotations

from services.mobile.auth_webview import (
    AUTH_SPECS,
    extract_platform_credentials,
    get_auth_spec,
    is_webview_available,
    persist_webview_cookies,
)
from services.mobile.session_transfer import (
    SESSION_CODE_PREFIX,
    export_session_code,
    import_session_code,
)

__all__ = [
    "AUTH_SPECS",
    "SESSION_CODE_PREFIX",
    "export_session_code",
    "extract_platform_credentials",
    "get_auth_spec",
    "import_session_code",
    "is_webview_available",
    "persist_webview_cookies",
]
