"""services/mobile/auth_webview.py — Especificaciones y persistencia de cookies WebView móvil.

Extrae y guarda credenciales obtenidas desde el ``CookieManager`` nativo de Android
(incluidas cookies ``HttpOnly`` como ``sp_dc`` y ``SAPISID``/``__Secure-3PAPISID``)
usando las rutas single-source de ``services/authentication.py``. Nunca loguea secretos.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from typing import Any
from urllib.parse import urlparse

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
        hint="Inicia sesión en tu cuenta de Google en YouTube Music y pulsa Guardar.",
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
        hint="Inicia sesión en Spotify hasta abrir el reproductor web y pulsa Guardar.",
    ),
    "Apple Music": WebViewAuthSpec(
        platform="Apple Music",
        login_url="https://music.apple.com/",
        cookie_urls=(
            "https://authorize.music.apple.com/",
            "https://amp-api.music.apple.com/",
            "https://music.apple.com/",
        ),
        hint="Inicia sesión con tu Apple ID en Apple Music y pulsa Guardar.",
        recovery_url="https://iforgot.apple.com/",
        recovery_label="Desbloquear en el navegador",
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
        return False, f"Aún no se detecta una sesión activa para {platform}."

    auth.ensure_config_dir()

    if platform == "YouTube Music":
        auth.write_browser_json(cookie=creds["cookie_header"])
        return True, "Sesión de YouTube Music guardada."

    if platform == "Spotify":
        sp_cookies = creds.get("cookies") or {}
        auth.write_spotify_cookies(
            identifier=str(creds.get("identifier") or "android_webview"),
            sp_dc=str(sp_cookies.get("sp_dc") or ""),
            sp_key=str(sp_cookies.get("sp_key") or ""),
        )
        return True, "Sesión de Spotify guardada."

    if platform == "Apple Music":
        auth.write_env_values({"APPLE_MUSIC_USER_TOKEN": creds["media_user_token"]})
        return True, "Token de Apple Music guardado."

    return False, f"Plataforma no soportada: {platform}"
