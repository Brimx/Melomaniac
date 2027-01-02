"""Credential storage and platform pre-flight checks.

This module owns the runtime configuration contract.  Credentials and the
search cache live exclusively under the project-level ``config/`` directory;
no legacy root-level paths are consulted.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

from core.config import PLATFORM_ORDER
from core.i18n import t
from core.platform import get_storage_cache_dir, get_storage_data_dir

PROJECT_DIR = Path(__file__).resolve().parent.parent


def _resolve_config_dir() -> Path:
    """Resuelve la ruta del directorio de configuración según el modo de ejecución.

    1. Si se define la variable de entorno ``MELOMANIAC_CONFIG_DIR``, se usa esa ruta.
    2. Si la app corre empaquetada (PyInstaller / binario standalone):
       - Si no es AppImage y existe ``portable.flag`` o una carpeta ``config/`` escribible
         en la raíz de la instalación, se mantiene el modo portátil entre versiones.
       - En Windows (instalado): ``%APPDATA%\\Melomaniac``.
       - En macOS: ``~/Library/Application Support/Melomaniac``.
       - En Linux (AppImage o paquete de sistema): ``$XDG_CONFIG_HOME/melomaniac``
         (por defecto ``~/.config/melomaniac``).
    3. En desarrollo / ejecución directa desde script:
       - Carpeta ``config/`` en la raíz del proyecto.

    Si Android expone ``FLET_APP_STORAGE_DATA``, se usa su subcarpeta
    ``config/`` antes de evaluar el modo empaquetado de escritorio.
    """
    custom = os.environ.get("MELOMANIAC_CONFIG_DIR")
    if custom:
        return Path(custom).resolve()

    storage_data = get_storage_data_dir()
    if storage_data is not None:
        return storage_data / "config"

    if getattr(sys, "frozen", False):
        from services.updater import resolve_install_root

        install_root = resolve_install_root()
        portable_config = install_root / "config"
        portable_flag = install_root / "portable.flag"
        is_appimage = bool(os.environ.get("APPIMAGE"))

        # En modo portátil (carpeta config/ escribible o portable.flag junto al binario fuera de AppImage)
        if not is_appimage and (portable_flag.is_file() or portable_config.is_dir()):
            try:
                portable_config.mkdir(parents=True, exist_ok=True)
                test_file = portable_config / ".write_test"
                test_file.touch()
                test_file.unlink()
                return portable_config
            except OSError:
                pass  # Fallback a directorio del sistema si no hay permisos de escritura

        # Directorio estándar del sistema operativo
        if sys.platform == "win32":
            appdata = os.environ.get("APPDATA")
            base = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
            return base / "Melomaniac"
        if sys.platform == "darwin":
            return Path.home() / "Library" / "Application Support" / "Melomaniac"
        xdg = os.environ.get("XDG_CONFIG_HOME")
        base = Path(xdg) if xdg else Path.home() / ".config"
        return base / "melomaniac"

    # Modo estándar en desarrollo / repo local
    return PROJECT_DIR / "config"


CONFIG_DIR = _resolve_config_dir()
ENV_FILE = CONFIG_DIR / ".env"
BROWSER_JSON = CONFIG_DIR / "browser.json"
SPOTIFY_COOKIES_JSON = CONFIG_DIR / "spotify_cookies.json"
SEARCH_CACHE_JSON = CONFIG_DIR / "search_cache.json"
# Preferencias del usuario (carpeta de descargas, carpetas locales de Biblioteca).
SETTINGS_JSON = CONFIG_DIR / "settings.json"
# Historial append-only de transferencias y resoluciones manuales (JSONL).
TRANSFER_HISTORY_JSONL = CONFIG_DIR / "transfer_history.jsonl"
PLAY_HISTORY_JSONL = CONFIG_DIR / "play_history.jsonl"
LISTENING_DB = CONFIG_DIR / "listening.sqlite3"
FLOW_FEEDBACK_JSON = CONFIG_DIR / "flow_feedback.json"
# Cuentas de servicios opcionales (ListenBrainz, stats.fm). Contiene un token.
INTEGRATIONS_JSON = CONFIG_DIR / "integrations.json"
TRANSFER_REPORTS_DIR = CONFIG_DIR / "transfer_reports"

BROWSER_JSON_FIXED: dict[str, str] = {
    "Accept": "*/*",
    "Content-Type": "application/json",
    "X-Goog-AuthUser": "0",
    "x-origin": "https://music.youtube.com",
}

ENV_KEYS_APPLE = [
    "APPLE_AUTH_BEARER",
    "APPLE_MUSIC_USER_TOKEN",
]
ENV_KEYS_ALL = ENV_KEYS_APPLE


def ensure_config_dir() -> Path:
    """Create and return the runtime configuration directory."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    return CONFIG_DIR


def resolve_cache_dir(subdir: str | None = None) -> Path:
    """Resolve the cache directory (``FLET_APP_STORAGE_CACHE`` on Android, ``CONFIG_DIR`` on desktop)."""
    storage_cache = get_storage_cache_dir()
    base = storage_cache if storage_cache is not None else CONFIG_DIR
    return base / subdir if subdir else base


RELEASES_CACHE_JSON = resolve_cache_dir() / "releases_cache.json"


def ensure_cache_dir(subdir: str | None = None) -> Path:
    """Create and return the runtime cache directory."""
    target = resolve_cache_dir(subdir)
    target.mkdir(parents=True, exist_ok=True)
    return target


def load_runtime_env(*, override: bool = False) -> None:
    """Load only ``config/.env`` into the current process environment."""
    from dotenv import load_dotenv

    ensure_config_dir()
    load_dotenv(str(ENV_FILE), override=override)


def _recalc_sapisidhash_from_cookie(raw_cookie: str) -> str:
    """Recalcula ``SAPISIDHASH`` desde ``SAPISID`` o ``__Secure-3PAPISID`` en memoria."""
    cookies: dict[str, str] = {}
    for chunk in str(raw_cookie or "").split(";"):
        piece = chunk.strip()
        if not piece or "=" not in piece:
            continue
        k, _, v = piece.partition("=")
        cookies[k.strip()] = v.strip()
    sapisid = cookies.get("SAPISID") or cookies.get("__Secure-3PAPISID") or ""
    if not sapisid:
        return ""
    ts = int(time.time())
    digest = hashlib.sha1(f"{ts} {sapisid} https://music.youtube.com".encode("utf-8")).hexdigest()
    return f"SAPISIDHASH {ts}_{digest}"


def read_browser_json() -> dict:
    """Return parsed YouTube headers, recalculating SAPISIDHASH from Cookie and ignoring legacy saved Authorization."""
    if not BROWSER_JSON.exists():
        return {}
    try:
        data = json.loads(BROWSER_JSON.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            return {}
        data.pop("Authorization", None)
        raw_cookie = str(data.get("Cookie", "") or "").strip()
        if raw_cookie:
            recalc = _recalc_sapisidhash_from_cookie(raw_cookie)
            if recalc:
                data["Authorization"] = recalc
        return data
    except (json.JSONDecodeError, OSError):
        return {}


credential_lock = threading.RLock()


@contextmanager
def _credential_update(path: Path):
    """Solo publica el archivo completo, en el mismo volumen y con permisos privados."""
    with credential_lock:
        fd, name = tempfile.mkstemp(dir=path.parent, prefix=".auth-")
        os.close(fd)
        staged = Path(name)
        try:
            yield staged
            if os.name != "nt":
                staged.chmod(0o600)
            with staged.open("r+b") as stream:
                os.fsync(stream.fileno())
            os.replace(staged, path)
        finally:
            staged.unlink(missing_ok=True)


def write_credential_bytes(path: Path, data: bytes) -> None:
    with _credential_update(path) as staged:
        staged.write_bytes(data)


def write_browser_json(authorization: str = "", cookie: str = "") -> None:
    """Write the YouTube browser headers file without persisting SAPISIDHASH."""
    ensure_config_dir()
    data = {
        "Accept": BROWSER_JSON_FIXED["Accept"],
        "Content-Type": BROWSER_JSON_FIXED["Content-Type"],
        "X-Goog-AuthUser": BROWSER_JSON_FIXED["X-Goog-AuthUser"],
        "x-origin": BROWSER_JSON_FIXED["x-origin"],
        "Cookie": cookie.strip(),
    }
    write_credential_bytes(BROWSER_JSON, json.dumps(data, indent=4, ensure_ascii=False).encode())


def read_env_values() -> dict[str, str]:
    """Return the configured Apple Music values."""
    from dotenv import dotenv_values

    raw = dotenv_values(str(ENV_FILE)) if ENV_FILE.exists() else {}
    return {key: raw.get(key, "") or "" for key in ENV_KEYS_ALL}


def write_env_values(values: dict[str, str]) -> None:
    """Upsert the supported Apple Music values in ``config/.env``."""
    from dotenv import set_key

    ensure_config_dir()
    with credential_lock:
        with _credential_update(ENV_FILE) as staged:
            if ENV_FILE.exists():
                staged.write_bytes(ENV_FILE.read_bytes())
            else:
                staged.write_text(
                    "# APPLE MUSIC\n" + "".join(f'{key}=""\n' for key in ENV_KEYS_APPLE),
                    encoding="utf-8",
                )
            for key, value in values.items():
                if key in ENV_KEYS_ALL:
                    set_key(str(staged), key, value, quote_mode="always")
        load_runtime_env(override=True)


def read_spotify_cookies() -> dict:
    """Return parsed Spotify cookies, or an empty mapping if unavailable."""
    if not SPOTIFY_COOKIES_JSON.exists():
        return {}
    try:
        return json.loads(SPOTIFY_COOKIES_JSON.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}


def write_spotify_cookies(identifier: str, sp_dc: str, sp_key: str) -> None:
    """Write the cookie dump expected by ``spotapi.Login.from_cookies``."""
    ensure_config_dir()
    cookies_map: dict[str, str] = {"sp_dc": sp_dc.strip()}
    if sp_key and sp_key.strip():
        cookies_map["sp_key"] = sp_key.strip()
    data = {
        "identifier": identifier.strip(),
        "cookies": cookies_map,
    }
    write_credential_bytes(SPOTIFY_COOKIES_JSON, json.dumps(data, indent=4, ensure_ascii=False).encode())


def read_integrations() -> dict[str, dict]:
    """Cuentas conectadas por servicio. Un archivo ausente o dañado equivale a ninguna."""
    try:
        data = json.loads(INTEGRATIONS_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {name: value for name, value in data.items() if isinstance(value, dict)}


def write_integration(name: str, value: dict | None) -> None:
    """Guarda o, con ``None``, borra la cuenta de un servicio."""
    with credential_lock:
        data = read_integrations()
        if value is None:
            if data.pop(name, None) is None:
                return
        else:
            data[name] = value
        if not data:
            INTEGRATIONS_JSON.unlink(missing_ok=True)
            return
        INTEGRATIONS_JSON.parent.mkdir(parents=True, exist_ok=True)
        write_credential_bytes(INTEGRATIONS_JSON, json.dumps(data, ensure_ascii=False).encode())


def clear_platform_credentials(platform: str) -> None:
    """Borra las credenciales manuales guardadas en ``config/`` para ``platform``."""
    plat = str(platform or "").strip()
    if plat == "YouTube Music":
        try:
            if BROWSER_JSON.exists():
                BROWSER_JSON.unlink()
        except OSError:
            pass
    elif plat == "Spotify":
        try:
            if SPOTIFY_COOKIES_JSON.exists():
                SPOTIFY_COOKIES_JSON.unlink()
        except OSError:
            pass
    elif plat == "Apple Music":
        with credential_lock:
            if ENV_FILE.exists():
                try:
                    raw_lines = ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
                    kept: list[str] = []
                    has_other_keys = False
                    for line in raw_lines:
                        stripped = line.strip()
                        if stripped and not stripped.startswith("#") and "=" in stripped:
                            k = stripped.split("=", 1)[0].strip()
                            if k.startswith("export "):
                                k = k[len("export "):].strip()
                            if k in ENV_KEYS_APPLE:
                                continue
                            has_other_keys = True
                        kept.append(line)
                    if has_other_keys:
                        write_credential_bytes(ENV_FILE, "".join(kept).encode("utf-8"))
                    else:
                        ENV_FILE.unlink(missing_ok=True)
                except OSError:
                    try:
                        ENV_FILE.unlink(missing_ok=True)
                    except OSError:
                        pass
            for key in ENV_KEYS_APPLE:
                os.environ.pop(key, None)


class AuthFailureCode:
    """Stable authentication failure codes consumed by the UI."""

    NO_CREDENTIALS = "NO_CREDENTIALS"
    YT_EXPIRED = "YT_EXPIRED"
    YT_FORBIDDEN = "YT_FORBIDDEN"
    YT_RATE_LIMITED = "YT_RATE_LIMITED"
    YT_CHECK_FAILED = "YT_CHECK_FAILED"
    APPLE_EXPIRED = "APPLE_EXPIRED"
    SPOTIFY_EXPIRED = "SPOTIFY_EXPIRED"


class PreFlightResult:
    """Outcome of one platform pre-flight check."""

    def __init__(self, platform: str):
        self.platform = platform
        self.ok = False
        self.rejected = False
        self.error = ""
        self.expired = False
        self.code = ""
        self.source = ""

    def __repr__(self) -> str:
        status = "OK" if self.ok else f"FAIL({'EXPIRED' if self.expired else self.error[:30]})"
        return f"<PreFlight {self.platform}: {status}>"


class MissingCredentialsMessage(str):
    """Mensaje de autenticación con una causa independiente del idioma."""


class RejectedCredentialsMessage(str):
    """La sonda recibió un rechazo explícito de la sesión."""


class SessionRejectedError(RuntimeError):
    """Rechazo explícito de una sesión por parte de la plataforma."""


def missing_session_error(source: str | None, config_path: str, detail: str) -> str:
    message = (
        t("services.auth.no_session_in", source=source)
        if source
        else t("services.auth.no_session_browser_or_config", path=config_path)
    )
    return MissingCredentialsMessage(f"{message} · {detail}" if detail else message)


def youtube_http_status(error: BaseException | str) -> int | None:
    """Extract the HTTP status exposed by ytmusicapi or requests errors."""
    response = getattr(error, "response", None)
    status = getattr(response, "status_code", None)
    if isinstance(status, int):
        return status
    message = str(error)
    match = re.search(r"(?:http(?:/\d(?:\.\d)?)?\s+|status code:\s*)(\d{3})", message, re.I)
    if match is None:
        match = re.search(r"\b(401|403|429)\b", message)
    return int(match.group(1)) if match else None


def preflight_result(platform: str, ok: bool, error: str = "", source: str = "") -> PreFlightResult:
    """Map a platform probe result preserving 401/403/429 and AuthFailureCode."""
    result = PreFlightResult(platform)
    result.ok = ok
    result.source = source
    result.rejected = isinstance(error, RejectedCredentialsMessage)
    if ok:
        return result

    raw_error = str(error or "").strip()
    lower = raw_error.lower()

    if isinstance(error, MissingCredentialsMessage) or any(
        term in lower
        for term in (
            "missing credentials",
            "no credentials",
            "missing config/",
            "sin sesión en navegador",
            "falta sp_dc",
            "falta identifier",
            "falta authorization",
        )
    ):
        result.code = AuthFailureCode.NO_CREDENTIALS
        result.expired = True
        result.error = raw_error or t("services.auth.no_credentials", platform=platform)
        return result

    status = youtube_http_status(raw_error)

    if platform == "YouTube Music":
        result.error = raw_error or t("services.auth.check_failed", platform=platform)
        if status == 401 or (
            status is None
            and any(word in lower for word in ("unauthorized", "sign in", "login"))
        ):
            result.code = AuthFailureCode.YT_EXPIRED
            result.expired = True
            result.error = (
                t("services.auth.youtube_rejected")
                if status == 401
                else t("services.auth.youtube_sign_in")
            )
        elif status == 403:
            result.code = AuthFailureCode.YT_FORBIDDEN
            result.error = t("services.auth.youtube_forbidden", error=raw_error[:160])
        elif status == 429:
            result.code = AuthFailureCode.YT_RATE_LIMITED
            result.error = t("services.auth.youtube_rate_limited", error=raw_error[:160])
        elif any(
            term in lower
            for term in (
                "no comienza con",
                "cookie is missing",
                "cookie missing",
                "invalid cookie",
            )
        ):
            result.code = AuthFailureCode.YT_EXPIRED
            result.expired = True
        else:
            result.code = AuthFailureCode.YT_CHECK_FAILED
        return result

    if platform == "Apple Music":
        result.error = raw_error or t("services.auth.check_failed", platform=platform)
        if result.rejected:
            result.code = AuthFailureCode.APPLE_EXPIRED
            result.expired = True
        return result

    if platform == "Spotify":
        result.error = raw_error or t("services.auth.check_failed", platform=platform)
        if result.rejected:
            result.code = AuthFailureCode.SPOTIFY_EXPIRED
            result.expired = True
        return result

    result.error = raw_error or t("services.auth.check_failed", platform=platform)
    return result


def youtube_preflight_result(ok: bool, error: str = "") -> PreFlightResult:
    """Alias compatible que delega en ``preflight_result('YouTube Music', ...)``."""
    return preflight_result("YouTube Music", ok, error)


def auth_failure_tooltip(result: PreFlightResult) -> str:
    """Build the concise authentication hint displayed by the UI."""
    if result.ok:
        return ""
    if result.platform == "YouTube Music" and not result.expired:
        tag = f"[{result.code}] " if result.code else ""
        return f"{tag}YouTube Music · {result.error}"[:500]
    paths = {
        "YouTube Music": "config/browser.json",
        "Apple Music": "config/.env",
        "Spotify": "config/spotify_cookies.json",
    }
    path = paths.get(result.platform)
    hint = t("services.auth.browser_or_config_hint", path=path) if path else result.platform
    tag = f"[{result.code}] " if result.code else ""
    return f"{tag}{hint} · {result.error}"[:500]


__all__ = [
    "CONFIG_DIR",
    "ENV_FILE",
    "BROWSER_JSON",
    "SPOTIFY_COOKIES_JSON",
    "SEARCH_CACHE_JSON",
    "SETTINGS_JSON",
    "TRANSFER_HISTORY_JSONL",
    "PLAY_HISTORY_JSONL",
    "LISTENING_DB",
    "FLOW_FEEDBACK_JSON",
    "RELEASES_CACHE_JSON",
    "TRANSFER_REPORTS_DIR",
    "BROWSER_JSON_FIXED",
    "ENV_KEYS_APPLE",
    "ENV_KEYS_ALL",
    "PLATFORM_ORDER",
    "AuthFailureCode",
    "PreFlightResult",
    "auth_failure_tooltip",
    "ensure_cache_dir",
    "ensure_config_dir",
    "load_runtime_env",
    "preflight_result",
    "read_browser_json",
    "write_browser_json",
    "read_env_values",
    "write_env_values",
    "read_spotify_cookies",
    "write_spotify_cookies",
    "resolve_cache_dir",
    "youtube_http_status",
    "youtube_preflight_result",
]
