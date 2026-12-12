"""services/mobile/auth_webview.py — Especificaciones y persistencia de cookies WebView móvil.

Extrae y guarda credenciales obtenidas desde el ``CookieManager`` nativo de Android
(incluidas cookies ``HttpOnly`` como ``sp_dc`` y ``SAPISID``/``__Secure-3PAPISID``)
usando las rutas single-source de ``services/authentication.py``. Nunca loguea secretos.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any, Callable
from urllib.parse import urlparse

from core.i18n import t
from core.platform import classify_ca_path
from services import authentication as auth


def tls_ca_diagnostic() -> str:
    """Resume el estado de CA por pila (persistente/temporal/ausente) sin rutas ni secretos."""
    try:
        import certifi
        certifi_state = classify_ca_path(certifi.where())
    except Exception:
        certifi_state = "no disponible"
    try:
        from requests.utils import DEFAULT_CA_BUNDLE_PATH
        requests_state = classify_ca_path(DEFAULT_CA_BUNDLE_PATH)
    except Exception:
        requests_state = "no disponible"
    try:
        from curl_cffi.requests import session as _curl_sess
        curl_state = classify_ca_path(getattr(_curl_sess, "DEFAULT_CACERT", None))
    except Exception:
        curl_state = "no disponible"
    variables = ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE")
    return "\n".join([
        f"TLS: certifi={certifi_state}; requests={requests_state}; curl_cffi={curl_state}",
        *(f"{name}={classify_ca_path(os.environ.get(name))}" for name in variables),
    ])


def format_nav_diagnostic(data: Any) -> str:
    """Formatea un evento de navegación WebView con solo tipo/esquema/host (sin URL completa)."""
    if not isinstance(data, dict):
        return ""
    kind = str(data.get("kind") or "").strip().lower()
    if kind not in ("blocked_scheme", "create_window", "main_error", "http_error"):
        return ""
    raw_scheme = str(data.get("scheme") or "").strip().lower()
    raw_host = str(data.get("host") or "").strip().lower()
    if "://" in raw_host:
        parsed = urlparse(raw_host)
        raw_scheme = raw_scheme or (parsed.scheme or "").lower()
        raw_host = (parsed.hostname or "").lower()
    else:
        raw_host = raw_host.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    parts = [f"kind={kind}"]
    if raw_scheme:
        parts.append(f"scheme={raw_scheme[:24]}")
    if raw_host:
        parts.append(f"host={raw_host[:80]}")
    if "has_url" in data:
        parts.append(f"has_url={bool(data.get('has_url'))}")
    code = data.get("code")
    if isinstance(code, int) and code:
        parts.append(f"code={code}")
    return " ".join(parts)


@dataclass(frozen=True)
class WebViewAuthSpec:
    platform: str
    login_url: str
    cookie_urls: tuple[str, ...]
    hint: str
    recovery_url: str = ""
    recovery_label: str = ""


AUTH_SPECS: dict[str, WebViewAuthSpec] = {
    "YouTube Music": WebViewAuthSpec(
        platform="YouTube Music",
        login_url="https://music.youtube.com/",
        # De menos específica a más específica: music.youtube.com gana en merged.update().
        cookie_urls=(
            "https://google.com/",
            "https://accounts.google.com/",
            "https://youtube.com/",
            "https://m.youtube.com/",
            "https://www.youtube.com/",
            "https://music.youtube.com/",
        ),
        hint="mobile.auth.hint_youtube",
    ),
    "Spotify": WebViewAuthSpec(
        platform="Spotify",
        login_url="https://accounts.spotify.com/login?continue=https%3A%2F%2Fopen.spotify.com%2F",
        cookie_urls=(
            "https://spotify.com/",
            "https://www.spotify.com/",
            "https://accounts.spotify.com/",
            "https://open.spotify.com/",
        ),
        hint="mobile.auth.hint_spotify",
    ),
    "Apple Music": WebViewAuthSpec(
        platform="Apple Music",
        login_url="https://music.apple.com/",
        cookie_urls=(
            "https://authorize.music.apple.com/",
            "https://amp-api.music.apple.com/",
            "https://music.apple.com/",
        ),
        hint="mobile.auth.hint_apple",
        # La raíz de iforgot es el flujo de restablecimiento («¿Olvidaste tu
        # contraseña?»); la entrada de verificación es donde Apple detecta la
        # cuenta bloqueada y ofrece desbloquearla.
        recovery_url="https://iforgot.apple.com/password/verify/appleid",
        recovery_label="mobile.auth.recovery_button",
    ),
}

_YT_REQUIRED_COOKIES = ("SAPISID", "__Secure-3PAPISID")


def is_webview_available() -> bool:
    """Indica si la extensión ``flet_auth_webview`` está instalada en el entorno actual."""
    try:
        import flet_auth_webview  # noqa: F401
        return True
    except Exception:
        return False


def get_auth_spec(platform: str) -> WebViewAuthSpec | None:
    return AUTH_SPECS.get(platform)


def extract_platform_credentials(platform: str, cookies: dict[str, str]) -> dict[str, Any] | None:
    """Valida y normaliza cookies capturadas para ``platform``. Devuelve ``None`` si faltan."""
    clean = {str(k).strip(): str(v).strip() for k, v in (cookies or {}).items() if k and v}
    if not clean:
        return None

    if platform == "YouTube Music":
        if not any(clean.get(k) for k in _YT_REQUIRED_COOKIES):
            return None
        cookie_header = "; ".join(f"{k}={v}" for k, v in sorted(clean.items()))
        return {"cookie_header": cookie_header}

    if platform == "Spotify":
        sp_dc = clean.get("sp_dc", "")
        if not sp_dc:
            return None
        sp_cookies = {"sp_dc": sp_dc}
        if clean.get("sp_key"):
            sp_cookies["sp_key"] = clean["sp_key"]
        return {"identifier": "android_webview", "cookies": sp_cookies}

    if platform == "Apple Music":
        mut = clean.get("media-user-token", "")
        if not mut:
            return None
        return {"media_user_token": mut}

    return None


def persist_webview_cookies(platform: str, cookies: dict[str, str]) -> tuple[bool, str]:
    """Persiste las credenciales capturadas en ``CONFIG_DIR`` sin registrar secretos."""
    creds = extract_platform_credentials(platform, cookies)
    if creds is None:
        return False, t("mobile.auth.not_detected", platform=platform)

    auth.ensure_config_dir()

    if platform == "YouTube Music":
        auth.write_browser_json(cookie=creds["cookie_header"])
        return True, t("mobile.auth.saved", platform=platform)

    if platform == "Spotify":
        sp_cookies = creds.get("cookies") or {}
        auth.write_spotify_cookies(
            identifier=str(creds.get("identifier") or "android_webview"),
            sp_dc=str(sp_cookies.get("sp_dc") or ""),
            sp_key=str(sp_cookies.get("sp_key") or ""),
        )
        return True, t("mobile.auth.saved", platform=platform)

    if platform == "Apple Music":
        auth.write_env_values({"APPLE_MUSIC_USER_TOKEN": creds["media_user_token"]})
        return True, t("mobile.auth.saved", platform=platform)

    return False, t("mobile.auth.unsupported", platform=platform)


def save_webview_session(
    platform: str, cookies: dict[str, str],
) -> tuple[bool, str, Callable[[], None]]:
    """Keep a guarded undo operation for confirmed credential rejection."""
    path = {
        "YouTube Music": auth.BROWSER_JSON,
        "Spotify": auth.SPOTIFY_COOKIES_JSON,
    }.get(platform)
    apple_key = "APPLE_MUSIC_USER_TOKEN"

    def snapshot() -> bytes | str | None:
        if platform == "Apple Music":
            return auth.read_env_values().get(apple_key) or ""
        if path is None:
            return None
        try:
            return path.read_bytes()
        except FileNotFoundError:
            return None

    before = snapshot()
    ok, message = persist_webview_cookies(platform, cookies)
    after = snapshot() if ok else before

    def restore() -> None:
        if not ok or before == after or snapshot() != after:
            return
        if platform == "Apple Music" and isinstance(before, str):
            auth.write_env_values({apple_key: before})
        elif path is not None:
            if isinstance(before, bytes):
                path.write_bytes(before)
            else:
                path.unlink(missing_ok=True)

    return ok, message, restore
