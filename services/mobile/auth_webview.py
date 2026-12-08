"""services/mobile/auth_webview.py — Especificaciones y persistencia de cookies WebView móvil.

Extrae y guarda credenciales obtenidas desde el ``CookieManager`` nativo de Android
(incluidas cookies ``HttpOnly`` como ``sp_dc`` y ``SAPISID``/``__Secure-3PAPISID``)
usando las rutas single-source de ``services/authentication.py``. Nunca loguea secretos.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any

from services import authentication as auth


@dataclass(frozen=True)
class WebViewAuthSpec:
    platform: str
    login_url: str
    cookie_urls: tuple[str, ...]
    hint: str


AUTH_SPECS: dict[str, WebViewAuthSpec] = {
    "YouTube Music": WebViewAuthSpec(
        platform="YouTube Music",
        login_url="https://music.youtube.com/",
        cookie_urls=("https://music.youtube.com/", "https://youtube.com/", "https://accounts.google.com/"),
        hint="Inicia sesión en tu cuenta de Google en YouTube Music y pulsa Guardar sesión.",
    ),
    "Spotify": WebViewAuthSpec(
        platform="Spotify",
        login_url="https://accounts.spotify.com/login?continue=https%3A%2F%2Fopen.spotify.com%2F",
        cookie_urls=("https://open.spotify.com/", "https://accounts.spotify.com/"),
        hint="Inicia sesión en Spotify hasta abrir el reproductor web y pulsa Guardar sesión.",
    ),
    "Apple Music": WebViewAuthSpec(
        platform="Apple Music",
        login_url="https://music.apple.com/",
        cookie_urls=("https://music.apple.com/", "https://amp-api.music.apple.com/"),
        hint="Inicia sesión con tu Apple ID en Apple Music y pulsa Guardar sesión.",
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


def _upsert_env_key(env_path, key: str, value: str) -> None:
    """Actualiza o añade ``key=value`` en ``config/.env`` preservando el resto de claves."""
    lines: list[str] = []
    if env_path.exists():
        lines = env_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    prefix = f"{key}="
    replaced = False
    out: list[str] = []
    for line in lines:
        if line.strip().startswith(prefix):
            out.append(f"{key}={value}")
            replaced = True
        else:
            out.append(line)
    if not replaced:
        out.append(f"{key}={value}")
    env_path.write_text("\n".join(out).rstrip() + "\n", encoding="utf-8")


def persist_webview_cookies(platform: str, cookies: dict[str, str]) -> tuple[bool, str]:
    """Persiste las credenciales capturadas en ``CONFIG_DIR`` sin registrar secretos."""
    creds = extract_platform_credentials(platform, cookies)
    if creds is None:
        return False, f"Aún no se detecta una sesión activa para {platform}."

    auth.ensure_config_dir()

    if platform == "YouTube Music":
        payload = dict(getattr(auth, "YT_DEFAULT_HEADERS", {}))
        payload["Cookie"] = creds["cookie_header"]
        payload.pop("Authorization", None)
        payload.pop("authorization", None)
        auth.BROWSER_JSON.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return True, "Sesión de YouTube Music guardada."

    if platform == "Spotify":
        auth.SPOTIFY_COOKIES_JSON.write_text(
            json.dumps(creds, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        return True, "Sesión de Spotify guardada."

    if platform == "Apple Music":
        _upsert_env_key(auth.ENV_FILE, "APPLE_MUSIC_USER_TOKEN", creds["media_user_token"])
        auth.load_runtime_env(override=True)
        return True, "Token de Apple Music guardado."

    return False, f"Plataforma no soportada: {platform}"
