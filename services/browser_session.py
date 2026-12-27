"""Detección de sesiones del navegador y extracción de credenciales en memoria.

Este módulo lee las cookies activas de navegadores Firefox-family (con ``sqlite3``
de la stdlib sobre una copia temporal en RAM incluyendo ``-wal`` y ``-shm``) y
Chromium-family (delegado en ``yt_dlp.cookies.extract_cookies_from_browser`` en
rutas estándar). No persiste nada en disco. Los archivos de ``config/`` actúan
como último candidato (override manual).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
from typing import Callable, Iterator

from core.i18n import t


def __getattr__(name: str):
    if name == "httpx":
        import httpx

        globals()["httpx"] = httpx
        return httpx
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
from core.platform import is_android, shared_httpx_verify
from services.authentication import (
    BROWSER_JSON_FIXED,
    read_browser_json,
    read_env_values,
    read_spotify_cookies,
)

# Nombres permitidos en la consulta SQLite de Firefox y en la extracción general.
# Además de los 8 base de YouTube, se incluyen las cookies Google `__Secure-1P*`,
# `__Secure-3PSIDTS` y `*SIDCC` que YouTube Music exige en sesiones modernas para
# no degradar `browse` a respuesta anónima (`messageRenderer` de inicio de sesión).
YOUTUBE_ALLOWED_COOKIES: tuple[str, ...] = (
    "SAPISID",
    "__Secure-3PAPISID",
    "LOGIN_INFO",
    "SID",
    "HSID",
    "SSID",
    "APISID",
    "__Secure-3PSID",
    "__Secure-1PAPISID",
    "__Secure-1PSID",
    "__Secure-1PSIDTS",
    "__Secure-3PSIDTS",
    "SIDCC",
    "__Secure-1PSIDCC",
    "__Secure-3PSIDCC",
)

SPOTIFY_ALLOWED_COOKIES: tuple[str, ...] = (
    "sp_dc",
    "sp_key",
)

APPLE_ALLOWED_COOKIES: tuple[str, ...] = (
    "media-user-token",
)

ALL_ALLOWED_COOKIES: tuple[str, ...] = (
    *YOUTUBE_ALLOWED_COOKIES,
    *SPOTIFY_ALLOWED_COOKIES,
    *APPLE_ALLOWED_COOKIES,
)

# Raíces Firefox-family en orden de prioridad.
_FIREFOX_ROOT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("firefox", "Firefox", "~/.mozilla/firefox"),
    ("firefox", "Firefox", "~/.config/mozilla/firefox"),
    ("firefox", "Firefox", "~/.var/app/org.mozilla.firefox/config/mozilla/firefox"),
    ("firefox", "Firefox", "~/.var/app/org.mozilla.firefox/.mozilla/firefox"),
    ("firefox", "Firefox", "~/snap/firefox/common/.mozilla/firefox"),
    ("zen", "Zen", "~/.config/zen"),
    ("librewolf", "LibreWolf", "~/.librewolf"),
    ("librewolf", "LibreWolf", "~/.var/app/io.gitlab.librewolf-community/.librewolf"),
    ("floorp", "Floorp", "~/.floorp"),
    ("waterfox", "Waterfox", "~/.waterfox"),
    ("mullvad", "Mullvad Browser", "~/.mullvad/mullvad-browser"),
    ("tor", "Tor Browser", "~/tor-browser/Browser/TorBrowser/Data/Browser"),
)

# Los 7 navegadores Chromium de yt_dlp/cookies.py:234.
_CHROMIUM_DISPLAY_NAMES: dict[str, str] = {
    "brave": "Brave",
    "chrome": "Chrome",
    "chromium": "Chromium",
    "edge": "Edge",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "whale": "Whale",
}

# Flatpak de Chromium-family: el perfil vive en ~/.var/app/<id>/config/<ruta nativa>.
_FLATPAK_CHROMIUM_SPECS: tuple[tuple[str, str, str], ...] = (
    ("brave", "com.brave.Browser", "BraveSoftware/Brave-Browser"),
    ("chrome", "com.google.Chrome", "google-chrome"),
    ("chromium", "org.chromium.Chromium", "chromium"),
    ("edge", "com.microsoft.Edge", "microsoft-edge"),
    ("vivaldi", "com.vivaldi.Vivaldi", "vivaldi"),
    ("opera", "com.opera.Opera", "opera"),
)

# Rutas Snap de Chromium-family no soportadas (solo reportar).
_UNSUPPORTED_CHROMIUM_SPECS: tuple[tuple[str, str], ...] = (
    ("Chromium (Snap)", "~/snap/chromium"),
    ("Brave (Snap)", "~/snap/brave"),
    ("Opera (Snap)", "~/snap/opera"),
)

_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]+\.eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+")
_APPLE_ASSET_RE = re.compile(r"""src=["'](/assets/[^"']+\.js)["']""")

# Caché en memoria por proceso (nunca a disco).
_DETECTED_PROFILES: list["BrowserProfile"] | None = None
_UNSUPPORTED_NOTES: list[str] = []
_PROFILE_COOKIE_CACHE: dict[tuple[str, str], list[tuple[str, str, str]]] = {}
_PROFILE_READ_ERRORS: dict[str, str] = {}
# Lecturas fallidas: (instante monotónico para reintentar, filas parciales).
_PROFILE_RETRY: dict[tuple[str, str], tuple[float, list[tuple[str, str, str]]]] = {}
_FAILED_READ_COOLDOWN_S = 20.0
_COOKIE_LOCK = threading.Lock()
_CACHE_GENERATION = 0
_APPLE_BUNDLE_BEARER: str | None = None


@dataclass(frozen=True)
class BrowserProfile:
    engine: str        # "firefox" | "chromium"
    browser: str       # "firefox", "zen", "chrome", "brave"…
    label: str         # "Firefox · default-release"
    root: Path
    profile: str | None
    flatpak: str = ""  # app id si el navegador es un Flatpak Chromium


def invalidate_cookies() -> None:
    """Descarta solo las cookies leídas; conserva perfiles y bearer de Apple."""
    global _CACHE_GENERATION
    _CACHE_GENERATION += 1
    _PROFILE_COOKIE_CACHE.clear()
    _PROFILE_RETRY.clear()
    _PROFILE_READ_ERRORS.clear()


def clear_cache() -> None:
    """Vacía toda la caché en memoria de perfiles, cookies y bearer de Apple."""
    global _DETECTED_PROFILES, _APPLE_BUNDLE_BEARER
    _DETECTED_PROFILES = None
    _UNSUPPORTED_NOTES.clear()
    invalidate_cookies()
    _APPLE_BUNDLE_BEARER = None


def unsupported_browsers() -> list[str]:
    """Devuelve la lista de navegadores Chromium en Snap detectados y omitidos."""
    if _DETECTED_PROFILES is None:
        detect()
    return list(_UNSUPPORTED_NOTES)


def browser_read_errors() -> dict[str, str]:
    """Devuelve los motivos de fallo al leer cookies por perfil (sin datos sensibles)."""
    return dict(_PROFILE_READ_ERRORS)


def browser_diagnostic_note(preferred_source: str | None = None) -> str:
    """Resume el fallo de lectura del navegador relevante para diagnósticos de UI."""
    for label, reason in browser_read_errors().items():
        if not preferred_source or _source_matches(label, preferred_source):
            return f"{label}: {reason}"
    return ""


def _clean_firefox_profile_label(dirname: str) -> str:
    """Convierte p. ej. ``a90u8jiw.default-release`` en ``default-release``."""
    if "." in dirname:
        prefix, _, rest = dirname.partition(".")
        if len(prefix) == 8 and prefix.isalnum() and rest:
            return rest
    return dirname


def _windows_appdata_dirs() -> tuple[Path, Path]:
    """Devuelve ``(LOCALAPPDATA, APPDATA)`` con fallback seguro a ``Path.home()``."""
    local_raw = os.environ.get("LOCALAPPDATA") or os.path.expandvars("%LOCALAPPDATA%")
    roaming_raw = os.environ.get("APPDATA") or os.path.expandvars("%APPDATA%")
    local = (
        Path(local_raw)
        if local_raw and not local_raw.startswith("%")
        else Path.home() / "AppData" / "Local"
    )
    roaming = (
        Path(roaming_raw)
        if roaming_raw and not roaming_raw.startswith("%")
        else Path.home() / "AppData" / "Roaming"
    )
    return local, roaming


def _firefox_root_specs() -> list[tuple[str, str, Path]]:
    """Raíces de navegadores Firefox-family según el sistema operativo."""
    if sys.platform in ("cygwin", "win32"):
        local, roaming = _windows_appdata_dirs()
        specs: list[tuple[str, str, Path]] = [
            ("firefox", "Firefox", roaming / "Mozilla" / "Firefox"),
        ]
        # Paquete Microsoft Store / MSIX de Firefox
        packages_dir = local / "Packages"
        if packages_dir.is_dir():
            try:
                for pkg in packages_dir.iterdir():
                    if pkg.is_dir() and pkg.name.startswith("Mozilla.Firefox_"):
                        specs.append(
                            ("firefox", "Firefox", pkg / "LocalCache" / "Roaming" / "Mozilla" / "Firefox")
                        )
            except OSError:
                pass
        specs.extend(
            [
                ("zen", "Zen", roaming / "zen"),
                ("librewolf", "LibreWolf", roaming / "librewolf"),
                ("floorp", "Floorp", roaming / "Floorp"),
                ("waterfox", "Waterfox", roaming / "Waterfox"),
                ("mullvad", "Mullvad Browser", roaming / "Mullvad" / "MullvadBrowser"),
                (
                    "tor",
                    "Tor Browser",
                    Path.home() / "Desktop" / "Tor Browser" / "Browser" / "TorBrowser" / "Data" / "Browser",
                ),
            ]
        )
        return specs
    if sys.platform == "darwin":
        appdata = Path("~/Library/Application Support").expanduser()
        return [
            ("firefox", "Firefox", appdata / "Firefox"),
            ("zen", "Zen", appdata / "zen"),
            ("librewolf", "LibreWolf", appdata / "librewolf"),
            ("floorp", "Floorp", appdata / "Floorp"),
            ("waterfox", "Waterfox", appdata / "Waterfox"),
            ("mullvad", "Mullvad Browser", appdata / "MullvadBrowser"),
            ("tor", "Tor Browser", appdata / "TorBrowser-Data" / "Browser"),
        ]
    return [
        (browser_key, display, Path(raw_root).expanduser())
        for browser_key, display, raw_root in _FIREFOX_ROOT_SPECS
    ]


def _discover_firefox_profiles() -> list[tuple[float, BrowserProfile]]:
    found: list[tuple[float, BrowserProfile]] = []
    seen_dbs: set[Path] = set()
    for browser_key, display, root in _firefox_root_specs():
        if not root.is_dir():
            continue
        candidates: list[Path] = []
        try:
            for child in root.iterdir():
                if child.is_dir():
                    db = child / "cookies.sqlite"
                    if db.is_file():
                        candidates.append(db)
            profiles_sub = root / "Profiles"
            if profiles_sub.is_dir():
                for child in profiles_sub.iterdir():
                    if child.is_dir():
                        db = child / "cookies.sqlite"
                        if db.is_file():
                            candidates.append(db)
        except OSError:
            continue

        for db in candidates:
            try:
                resolved = db.resolve()
                if resolved in seen_dbs:
                    continue
                seen_dbs.add(resolved)
                mtime = db.stat().st_mtime
            except OSError:
                continue
            prof_dir = db.parent
            short_prof = _clean_firefox_profile_label(prof_dir.name)
            label = f"{display} · {short_prof}"
            found.append(
                (
                    mtime,
                    BrowserProfile(
                        engine="firefox",
                        browser=browser_key,
                        label=label,
                        root=prof_dir,
                        profile=prof_dir.name,
                    ),
                )
            )
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def _chromium_standard_roots() -> dict[str, Path]:
    if sys.platform in ("cygwin", "win32"):
        local, roaming = _windows_appdata_dirs()
        return {
            "brave": local / "BraveSoftware" / "Brave-Browser" / "User Data",
            "chrome": local / "Google" / "Chrome" / "User Data",
            "chromium": local / "Chromium" / "User Data",
            "edge": local / "Microsoft" / "Edge" / "User Data",
            "opera": roaming / "Opera Software" / "Opera Stable",
            "vivaldi": local / "Vivaldi" / "User Data",
            "whale": local / "Naver" / "Naver Whale" / "User Data",
        }
    if sys.platform == "darwin":
        appdata = Path("~/Library/Application Support").expanduser()
        return {
            "brave": appdata / "BraveSoftware" / "Brave-Browser",
            "chrome": appdata / "Google" / "Chrome",
            "chromium": appdata / "Chromium",
            "edge": appdata / "Microsoft Edge",
            "opera": appdata / "com.operasoftware.Opera",
            "vivaldi": appdata / "Vivaldi",
            "whale": appdata / "Naver" / "Whale",
        }
    xdg = os.environ.get("XDG_CONFIG_HOME")
    config = Path(xdg).expanduser() if xdg else Path("~/.config").expanduser()
    return {
        "brave": config / "BraveSoftware" / "Brave-Browser",
        "chrome": config / "google-chrome",
        "chromium": config / "chromium",
        "edge": config / "microsoft-edge",
        "opera": config / "opera",
        "vivaldi": config / "vivaldi",
        "whale": config / "naver-whale",
    }


def _discover_chromium_profiles() -> list[tuple[float, BrowserProfile]]:
    found: list[tuple[float, BrowserProfile]] = []
    roots = _chromium_standard_roots()
    targets = [
        (key, display, roots.get(key), "")
        for key, display in _CHROMIUM_DISPLAY_NAMES.items()
    ]
    if sys.platform.startswith("linux"):
        targets.extend(
            (
                key,
                f"{_CHROMIUM_DISPLAY_NAMES[key]} (Flatpak)",
                Path(f"~/.var/app/{app_id}/config/{rel}").expanduser(),
                app_id,
            )
            for key, app_id, rel in _FLATPAK_CHROMIUM_SPECS
        )
    for browser_key, display, root, app_id in targets:
        if root is None or not root.is_dir():
            continue
        if browser_key == "opera":
            profile_dirs = [(root, None)]
        else:
            try:
                profile_dirs = [
                    (child, child.name)
                    for child in root.iterdir()
                    if child.is_dir()
                    and (child.name == "Default" or child.name.startswith("Profile "))
                ]
            except OSError:
                continue
        for directory, name in profile_dirs:
            for rel in (Path("Cookies"), Path("Network") / "Cookies"):
                db = directory / rel
                try:
                    if not db.is_file():
                        continue
                    mtime = db.stat().st_mtime
                except OSError:
                    continue
                found.append(
                    (
                        mtime,
                        BrowserProfile(
                            engine="chromium",
                            browser=browser_key,
                            label=f"{display} · {name}" if name else display,
                            root=root,
                            profile=name,
                            flatpak=app_id,
                        ),
                    )
                )
                break
    found.sort(key=lambda item: item[0], reverse=True)
    return found


def detect() -> list[BrowserProfile]:
    """Detecta perfiles de Firefox y Chromium instalados en rutas estándar."""
    if is_android():
        return []
    global _DETECTED_PROFILES
    if _DETECTED_PROFILES is not None:
        return list(_DETECTED_PROFILES)

    _UNSUPPORTED_NOTES.clear()
    for label, raw_path in _UNSUPPORTED_CHROMIUM_SPECS:
        if Path(raw_path).expanduser().exists():
            _UNSUPPORTED_NOTES.append(label)

    ff = [prof for _, prof in _discover_firefox_profiles()]
    cr = [prof for _, prof in _discover_chromium_profiles()]
    _DETECTED_PROFILES = ff + cr
    return list(_DETECTED_PROFILES)


def read_firefox_cookies(
    db_dir_or_file: Path,
    allowed_names: tuple[str, ...] = ALL_ALLOWED_COOKIES,
    on_error: Callable[[], None] | None = None,
) -> list[tuple[str, str, str]]:
    """Copia ``cookies.sqlite`` (+ ``-wal`` y ``-shm``) a RAM, lee y borra siempre.

    Filtra por ``originAttributes = ''`` y ``name IN allowed_names``.
    Nunca usa ``nolock=1`` ni ``immutable=1`` sobre el archivo original.
    """
    if is_android():
        return []
    db_path = (
        db_dir_or_file / "cookies.sqlite"
        if db_dir_or_file.is_dir()
        else db_dir_or_file
    )
    if not db_path.is_file() or not allowed_names:
        return []

    shm_root = Path("/dev/shm")
    tmp_base = str(shm_root) if shm_root.is_dir() and os.access(shm_root, os.W_OK) else None
    tmpdir = tempfile.TemporaryDirectory(dir=tmp_base, prefix="melo_ff_")
    conn: sqlite3.Connection | None = None
    try:
        tmp_path = Path(tmpdir.name)
        for suffix in ("", "-wal", "-shm"):
            src = db_path.parent / f"{db_path.name}{suffix}"
            if src.is_file():
                shutil.copy2(src, tmp_path / src.name)
        copied_db = tmp_path / db_path.name
        conn = sqlite3.connect(f"{copied_db.as_uri()}?mode=ro", uri=True)
        placeholders = ",".join("?" for _ in allowed_names)
        query = (
            "SELECT host, name, value FROM moz_cookies "
            f"WHERE originAttributes = '' AND name IN ({placeholders})"
        )
        cur = conn.execute(query, tuple(allowed_names))
        rows = [
            (str(host or ""), str(name or ""), str(value or ""))
            for host, name, value in cur.fetchall()
            if name and value
        ]
        return rows
    except Exception:
        if on_error is not None:
            on_error()
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        try:
            tmpdir.cleanup()
        except Exception:
            pass


class _ChromiumCookieLogger:
    """Conserva el tipo de fallo del llavero sin guardar mensajes del lector."""

    def __init__(self) -> None:
        self.keyring_failed = False
        self.kwallet_query_missing = False
        self.v12 = False

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str, *args, **kwargs) -> None:
        if msg == "cannot decrypt v11 cookies: no key found" or "Possibly the key is wrong" in msg:
            self.keyring_failed = True
        elif msg.startswith("unknown cookie version") and "v12" in msg:
            self.v12 = True

    def error(self, msg: str) -> None:
        if msg.startswith("kwallet-query command not found"):
            self.kwallet_query_missing = True
        if msg.startswith(("secretstorage not available", "failed to read from keyring", "kwallet-query")):
            self.keyring_failed = True


def _is_keyring_exception(exc: BaseException) -> bool:
    """Fallo del Secret Service (llavero bloqueado o sin DBus), no de la base."""
    module = type(exc).__module__ or ""
    low = str(exc).lower()
    return module.startswith(("secretstorage", "jeepney")) or any(
        marker in low for marker in ("item is locked", "collection is locked", "secret service")
    )


def _classify_chromium_read_error(exc: BaseException) -> str:
    """Clasifica el error de lectura Chromium sin exponer datos sensibles."""
    msg = str(exc or "")
    low = msg.lower()
    if (
        isinstance(exc, PermissionError)
        or "could not copy chrome cookie database" in low
        or "permission denied" in low
        or "issues/7271" in low
    ):
        return t("services.auth.cookie_db_locked")
    if (
        "dpapi" in low
        or "issues/10927" in low
        or "app-bound" in low
        or "v20" in low
    ):
        return t("services.auth.cookie_db_encrypted")
    return t("services.auth.cookie_read_failed")


def _limit_ytdlp_profile_scan(cookies_module) -> None:
    """Evita que yt-dlp recorra el perfil Chromium entero para hallar dos archivos.

    ``Cookies`` y ``Local State`` tienen ubicación fija; el recorrido abarca
    miles de archivos de caché. Si no están ahí, se usa la búsqueda original.
    """
    original = getattr(cookies_module, "_find_files", None)
    if original is None or getattr(original, "_melomaniac_limited", False):
        return

    def _find_files(root, filename, logger):
        known = [
            path
            for path in (os.path.join(root, filename), os.path.join(root, "Network", filename))
            if os.path.isfile(path)
        ]
        return iter(known) if known else original(root, filename, logger)

    _find_files._melomaniac_limited = True  # type: ignore[attr-defined]
    cookies_module._find_files = _find_files


def _is_kde_session() -> bool:
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower()
    return "kde" in desktop or bool(os.environ.get("KDE_FULL_SESSION"))


def _has_kwallet_file() -> bool:
    data = os.environ.get("XDG_DATA_HOME") or "~/.local/share"
    try:
        return any((Path(data).expanduser() / "kwalletd").glob("*.kwl"))
    except OSError:
        return False


def _keyring_retry_order(ytdlp_cookies) -> list[str]:
    """Backends alternativos, sin repetir el que yt-dlp ya eligió solo."""
    kwallet = ["KWALLET6", "KWALLET5"]
    if _is_kde_session():
        order = [*kwallet, "GNOMEKEYRING"]
    else:
        # Sin cartera creada, consultar KWallet abriría su asistente fuera de KDE.
        order = ["GNOMEKEYRING", *(kwallet if _has_kwallet_file() else [])]
    try:
        chosen = ytdlp_cookies._choose_linux_keyring(_ChromiumCookieLogger()).name
    except Exception:
        chosen = ""
    return [name for name in order if name != chosen]


def _has_every_session_cookie(rows: list[tuple[str, str, str]]) -> bool:
    names = {name for _, name, _ in rows}
    return (
        bool(names & {"SAPISID", "__Secure-3PAPISID"})
        and "sp_dc" in names
        and "media-user-token" in names
    )


def _read_chromium_cookies(
    profile: BrowserProfile,
    allowed_names: tuple[str, ...] = ALL_ALLOWED_COOKIES,
) -> list[tuple[str, str, str]]:
    """Lee las cookies permitidas; un fallo queda en ``_PROFILE_READ_ERRORS``."""
    if is_android():
        return []
    try:
        from yt_dlp import cookies as ytdlp_cookies

        _limit_ytdlp_profile_scan(ytdlp_cookies)
        extract_cookies_from_browser = ytdlp_cookies.extract_cookies_from_browser
    except Exception:
        _PROFILE_READ_ERRORS[profile.label] = t("services.auth.cookie_read_failed")
        return []

    profile_dir = str(profile.root / (profile.profile or ""))
    allowed = set(allowed_names)

    def _attempt(**kwargs):
        logger = _ChromiumCookieLogger()
        try:
            jar = extract_cookies_from_browser(profile.browser, profile_dir, logger, **kwargs)
        except Exception as exc:
            return [], logger, exc
        rows: list[tuple[str, str, str]] = []
        for cookie in jar:
            name = str(getattr(cookie, "name", "") or "")
            val = str(getattr(cookie, "value", "") or "")
            domain = str(getattr(cookie, "domain", "") or "")
            if name in allowed and val:
                rows.append((domain, name, val))
        return rows, logger, None

    def _keyring_problem(logger, exc) -> bool:
        return logger.keyring_failed or (exc is not None and _is_keyring_exception(exc))

    rows, logger, error = _attempt()
    keyring_problem = _keyring_problem(logger, error)
    kwallet_missing = logger.kwallet_query_missing

    if (
        keyring_problem
        and sys.platform.startswith("linux")
        and not _has_every_session_cookie(rows)
    ):
        # El backend automático puede no ser el que usa el navegador (p. ej. en un compositor).
        for keyring in _keyring_retry_order(ytdlp_cookies):
            found, retry_logger, retry_error = _attempt(keyring=keyring)
            kwallet_missing = kwallet_missing or retry_logger.kwallet_query_missing
            clean = retry_error is None and not retry_logger.keyring_failed
            if len(found) > len(rows) or (found and clean and len(found) == len(rows)):
                rows, logger, error = found, retry_logger, retry_error
            if found and clean:
                break
        keyring_problem = not rows or _keyring_problem(logger, error)

    reason = ""
    if logger.v12:
        reason = t("services.auth.cookie_v12")
    elif keyring_problem:
        if kwallet_missing and _is_kde_session():
            reason = t("services.auth.cookie_kwallet_query_missing")
        elif any(name in ("SAPISID", "__Secure-3PAPISID", "sp_dc", "media-user-token") for _, name, _ in rows):
            reason = t("services.auth.cookie_keyring_failed")
        else:
            reason = t("services.auth.cookie_keyring_locked")
    elif error is not None:
        reason = _classify_chromium_read_error(error)

    if reason:
        _PROFILE_READ_ERRORS[profile.label] = reason
    else:
        _PROFILE_READ_ERRORS.pop(profile.label, None)
    return rows


def _profile_cookies(profile: BrowserProfile) -> list[tuple[str, str, str]]:
    """Cookies del perfil; solo las lecturas correctas quedan en caché.

    Una lectura fallida (llavero bloqueado, base ilegible) se reintenta pasado
    ``_FAILED_READ_COOLDOWN_S``.
    """
    cache_key = (profile.engine, f"{profile.root}::{profile.profile or ''}")
    with _COOKIE_LOCK:
        if cache_key in _PROFILE_COOKIE_CACHE:
            return _PROFILE_COOKIE_CACHE[cache_key]
        pending = _PROFILE_RETRY.get(cache_key)
        if pending is not None and time.monotonic() < pending[0]:
            return pending[1]
        generation = _CACHE_GENERATION
        _PROFILE_READ_ERRORS.pop(profile.label, None)
        if profile.engine == "firefox":
            def _failed() -> None:
                _PROFILE_READ_ERRORS[profile.label] = t("services.auth.cookie_read_failed")

            rows = read_firefox_cookies(profile.root, ALL_ALLOWED_COOKIES, on_error=_failed)
        elif profile.engine == "chromium":
            rows = _read_chromium_cookies(profile, ALL_ALLOWED_COOKIES)
        else:
            rows = []
        # Si la caché se invalidó durante la lectura, este resultado ya es viejo.
        if generation == _CACHE_GENERATION:
            if profile.label in _PROFILE_READ_ERRORS:
                _PROFILE_RETRY[cache_key] = (time.monotonic() + _FAILED_READ_COOLDOWN_S, rows)
            else:
                _PROFILE_RETRY.pop(cache_key, None)
                _PROFILE_COOKIE_CACHE[cache_key] = rows
        return rows


def compute_sapisidhash(
    sapisid: str,
    ts: int | None = None,
    origin: str = "https://music.youtube.com",
) -> str:
    """Calcula ``SAPISIDHASH <ts>_<sha1>`` desde ``SAPISID`` sin persistir."""
    now = int(time.time()) if ts is None else int(ts)
    digest = hashlib.sha1(f"{now} {sapisid} {origin}".encode("utf-8")).hexdigest()
    return f"SAPISIDHASH {now}_{digest}"


def parse_cookie_header(raw_cookie: str) -> dict[str, str]:
    """Convierte un header ``Cookie`` en un diccionario ``{nombre: valor}``."""
    out: dict[str, str] = {}
    for chunk in str(raw_cookie or "").split(";"):
        piece = chunk.strip()
        if not piece or "=" not in piece:
            continue
        k, _, v = piece.partition("=")
        k = k.strip()
        v = v.strip()
        if k and v:
            out[k] = v
    return out


def build_youtube_headers_from_cookies(cookies: dict[str, str]) -> dict[str, str] | None:
    """Construye los headers de ``YTMusic`` recalculando ``SAPISIDHASH``."""
    sapisid = (cookies.get("SAPISID") or cookies.get("__Secure-3PAPISID") or "").strip()
    if not sapisid:
        return None
    cookie_Map = dict(cookies)
    if "SAPISID" not in cookie_Map:
        cookie_Map["SAPISID"] = sapisid
    if "__Secure-3PAPISID" not in cookie_Map:
        cookie_Map["__Secure-3PAPISID"] = sapisid
    cookie_str = "; ".join(f"{k}={v}" for k, v in cookie_Map.items() if k and v)
    if not cookie_str:
        return None
    return {
        "Accept": BROWSER_JSON_FIXED["Accept"],
        "Authorization": compute_sapisidhash(sapisid),
        "Content-Type": BROWSER_JSON_FIXED["Content-Type"],
        "X-Goog-AuthUser": BROWSER_JSON_FIXED["X-Goog-AuthUser"],
        "x-origin": BROWSER_JSON_FIXED["x-origin"],
        "Cookie": cookie_str,
    }


def _extract_youtube_cookie_map(rows: list[tuple[str, str, str]]) -> dict[str, str]:
    allowed = set(YOUTUBE_ALLOWED_COOKIES)
    cookies: dict[str, str] = {}
    for host, name, val in rows:
        host_l = host.lower()
        if name not in allowed:
            continue
        if not (
            host_l == "youtube.com"
            or host_l.endswith(".youtube.com")
            or host_l == "google.com"
            or host_l.endswith(".google.com")
        ):
            continue
        # Preferir el valor de youtube.com cuando exista en ambos dominios.
        if "youtube.com" in host_l or name not in cookies:
            cookies[name] = val
    return cookies


def select_apple_jwt(js_text: str) -> str | None:
    """Elige del bundle JS el único JWT con ``kid == 'WebPlayKid'`` e ``iss == 'AMPWebPlay'``."""
    for token in _JWT_RE.findall(js_text or ""):
        parts = token.split(".")
        if len(parts) != 3:
            continue
        try:
            hdr_raw = base64.urlsafe_b64decode(parts[0] + "===")
            pay_raw = base64.urlsafe_b64decode(parts[1] + "===")
            hdr = json.loads(hdr_raw.decode("utf-8"))
            pay = json.loads(pay_raw.decode("utf-8"))
        except Exception:
            continue
        if (
            isinstance(hdr, dict)
            and isinstance(pay, dict)
            and hdr.get("kid") == "WebPlayKid"
            and pay.get("iss") == "AMPWebPlay"
        ):
            return token
    return None


def _apple_bearer_expired(bearer: str, *, leeway_s: float = 300.0) -> bool:
    """``True`` si el JWT del bearer ya caducó (o caduca dentro del margen).

    Apple rota el JWT público ``WebPlayKid``/``AMPWebPlay``; un valor viejo en
    ``config/.env`` provoca 401 aunque la cookie ``media-user-token`` siga
    activa. Un token opaco o sin ``exp`` no se descarta aquí.
    """
    raw = str(bearer or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    parts = raw.split(".")
    if len(parts) != 3:
        return False
    try:
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "==="))
        exp = payload.get("exp") if isinstance(payload, dict) else None
    except Exception:
        return False
    if not isinstance(exp, (int, float)):
        return False
    return float(exp) <= time.time() + max(0.0, leeway_s)


def derive_apple_public_bearer() -> str | None:
    """Obtiene un bearer válido de ``config/.env`` o del bundle público actual."""
    env = read_env_values()
    env_bearer = env.get("APPLE_AUTH_BEARER", "").strip()
    if env_bearer and not _apple_bearer_expired(env_bearer):
        return env_bearer

    global _APPLE_BUNDLE_BEARER
    if _APPLE_BUNDLE_BEARER is not None:
        if not _apple_bearer_expired(_APPLE_BUNDLE_BEARER):
            return _APPLE_BUNDLE_BEARER
        _APPLE_BUNDLE_BEARER = None

    ua = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    )
    try:
        with __getattr__("httpx").Client(
            timeout=8.0,
            follow_redirects=True,
            headers={"User-Agent": ua},
            verify=shared_httpx_verify(),
        ) as client:
            resp = client.get("https://music.apple.com/")
            if not resp.is_success:
                return None
            assets = _APPLE_ASSET_RE.findall(resp.text)
            for asset in assets:
                js_resp = client.get(f"https://music.apple.com{asset}")
                if not js_resp.is_success:
                    continue
                jwt = select_apple_jwt(js_resp.text)
                if jwt:
                    _APPLE_BUNDLE_BEARER = jwt
                    return jwt
    except Exception:
        return None
    return None


def _browser_allowed(platform: str) -> bool:
    """Devuelve False si el usuario cerró sesión en ``platform`` y no se ha reconectado."""
    try:
        from services import settings_store

        return not settings_store.is_platform_signed_out(platform)
    except Exception:
        return True


def youtube_candidates(
    preferred_source: str | None = None,
) -> Iterator[tuple[str, dict]]:
    """Itera candidatos ``(origen, headers)`` para YouTube Music: navegador primero, archivo después."""
    items: list[tuple[str, dict]] = []
    if _browser_allowed("YouTube Music"):
        for prof in detect():
            cookies = _extract_youtube_cookie_map(_profile_cookies(prof))
            headers = build_youtube_headers_from_cookies(cookies)
            if headers is not None:
                items.append((prof.label, headers))

    bj = read_browser_json()
    raw_cookie = str(bj.get("Cookie", "") or "").strip()
    if raw_cookie:
        cookies = parse_cookie_header(raw_cookie)
        headers = build_youtube_headers_from_cookies(cookies)
        if headers is None and bj.get("Authorization"):
            headers = dict(bj)
        if headers is not None:
            items.append(("config/browser.json", headers))

    yield from _order_candidates(items, preferred_source, platform="YouTube Music")


def spotify_candidates(
    preferred_source: str | None = None,
) -> Iterator[tuple[str, dict]]:
    """Itera candidatos ``(origen, dump)`` para Spotify: navegador primero, archivo después."""
    items: list[tuple[str, dict]] = []
    if _browser_allowed("Spotify"):
        for prof in detect():
            sp_cookies: dict[str, str] = {}
            for host, name, val in _profile_cookies(prof):
                host_l = host.lower()
                if name in SPOTIFY_ALLOWED_COOKIES and (
                    host_l == "spotify.com" or host_l.endswith(".spotify.com")
                ):
                    sp_cookies[name] = val
            if sp_cookies.get("sp_dc"):
                cookie_dump = {"sp_dc": sp_cookies["sp_dc"]}
                if sp_cookies.get("sp_key"):
                    cookie_dump["sp_key"] = sp_cookies["sp_key"]
                items.append(
                    (
                        prof.label,
                        {
                            "identifier": "browser",
                            "cookies": cookie_dump,
                        },
                    )
                )

    sc = read_spotify_cookies()
    cookies = sc.get("cookies", {})
    if isinstance(cookies, str):
        cookies = parse_cookie_header(cookies)
    if isinstance(cookies, dict) and cookies.get("sp_dc"):
        ident = str(sc.get("identifier", "") or "").strip() or "manual"
        cookie_dump = {"sp_dc": str(cookies["sp_dc"]).strip()}
        if cookies.get("sp_key"):
            cookie_dump["sp_key"] = str(cookies["sp_key"]).strip()
        items.append(
            (
                "config/spotify_cookies.json",
                {
                    "identifier": ident,
                    "cookies": cookie_dump,
                },
            )
        )

    yield from _order_candidates(items, preferred_source, platform="Spotify")


def apple_candidates(
    preferred_source: str | None = None,
) -> Iterator[tuple[str, dict]]:
    """Itera candidatos ``(origen, {'bearer', 'user_token'})`` para Apple Music."""
    profile_tokens: list[tuple[str, str]] = []
    if _browser_allowed("Apple Music"):
        for prof in detect():
            token = ""
            for host, name, val in _profile_cookies(prof):
                host_l = host.lower()
                if name == "media-user-token" and "music.apple.com" in host_l:
                    if host_l in (".music.apple.com", "music.apple.com") or not token:
                        token = val
            if token:
                profile_tokens.append((prof.label, token))

    env = read_env_values()
    env_bearer = env.get("APPLE_AUTH_BEARER", "").strip()
    if env_bearer and _apple_bearer_expired(env_bearer):
        env_bearer = ""
    env_utok = env.get("APPLE_MUSIC_USER_TOKEN", "").strip()

    items: list[tuple[str, dict]] = []
    bearer = env_bearer or (derive_apple_public_bearer() if profile_tokens or env_utok else None)
    if bearer:
        for label, utok in profile_tokens:
            items.append((label, {"bearer": bearer, "user_token": utok}))
        if env_utok:
            items.append(("config/.env", {"bearer": bearer, "user_token": env_utok}))
    elif env_utok:
        # El token de usuario existe, pero falló la descarga del bearer público de music.apple.com.
        items.append(("config/.env", {"bearer": "", "user_token": env_utok, "bearer_unavailable": True}))

    yield from _order_candidates(items, preferred_source, platform="Apple Music")


_MANUAL_SOURCES = frozenset({
    "config/browser.json",
    "config/.env",
    "config/spotify_cookies.json",
})

_BROWSER_EXEC_LINUX: dict[str, tuple[str, ...]] = {
    "firefox": ("firefox", "firefox-esr"),
    "zen": ("zen-browser", "zen", "zen-bin"),
    "librewolf": ("librewolf",),
    "floorp": ("floorp",),
    "waterfox": ("waterfox",),
    "mullvad": ("mullvad-browser",),
    "tor": ("tor-browser", "torbrowser-launcher"),
    "brave": ("brave-browser", "brave", "brave-browser-stable"),
    "chrome": ("google-chrome", "google-chrome-stable", "chrome"),
    "chromium": ("chromium", "chromium-browser"),
    "edge": ("microsoft-edge", "microsoft-edge-stable"),
    "opera": ("opera",),
    "vivaldi": ("vivaldi", "vivaldi-stable"),
    "whale": ("naver-whale", "naver-whale-stable"),
}

_BROWSER_EXEC_WINDOWS: dict[str, tuple[str, ...]] = {
    "firefox": ("firefox.exe", r"Mozilla Firefox\firefox.exe"),
    "zen": ("zen.exe", r"Zen Browser\zen.exe"),
    "librewolf": ("librewolf.exe", r"LibreWolf\librewolf.exe"),
    "floorp": ("floorp.exe", r"Ablaze Floorp\floorp.exe"),
    "waterfox": ("waterfox.exe", r"Waterfox\waterfox.exe"),
    "brave": ("brave.exe", r"BraveSoftware\Brave-Browser\Application\brave.exe"),
    "chrome": ("chrome.exe", r"Google\Chrome\Application\chrome.exe"),
    "chromium": ("chrome.exe", r"Chromium\Application\chrome.exe"),
    "edge": ("msedge.exe", r"Microsoft\Edge\Application\msedge.exe"),
    "opera": ("opera.exe", r"Programs\Opera\opera.exe"),
    "vivaldi": ("vivaldi.exe", r"Vivaldi\Application\vivaldi.exe"),
    "whale": ("whale.exe", r"Naver\Naver Whale\Application\whale.exe"),
}

_BROWSER_APP_MACOS: dict[str, str] = {
    "firefox": "Firefox",
    "zen": "Zen",
    "librewolf": "LibreWolf",
    "floorp": "Floorp",
    "waterfox": "Waterfox",
    "mullvad": "Mullvad Browser",
    "tor": "Tor Browser",
    "brave": "Brave Browser",
    "chrome": "Google Chrome",
    "chromium": "Chromium",
    "edge": "Microsoft Edge",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "whale": "Whale",
}


def _resolve_preferred_source(
    preferred_source: str | None,
    platform: str | None = None,
) -> str | None:
    if preferred_source == "__auto__":
        return None
    try:
        from services import settings_store

        if preferred_source == "__global__":
            return settings_store.get_preferred_browser() or None
        if preferred_source:
            return preferred_source
        return settings_store.get_effective_preferred_browser(platform) or None
    except Exception:
        return preferred_source if (preferred_source and preferred_source != "__global__") else None


def _source_matches(source_label: str, pref_raw: str) -> bool:
    if source_label == pref_raw:
        return True
    label_l, pref_l = source_label.lower(), pref_raw.lower()
    # «Opera» (nativo) no debe arrastrar a «Opera (Flatpak)».
    return label_l.startswith(f"{pref_l} ") and not label_l.startswith(f"{pref_l} (flatpak)")


def _profile_matches(prof: BrowserProfile, pref_raw: str) -> bool:
    return _source_matches(prof.label, pref_raw) or prof.browser == pref_raw


def _order_candidates(
    items: list[tuple[str, dict]],
    preferred_source: str | None,
    *,
    platform: str | None = None,
) -> Iterator[tuple[str, dict]]:
    pref_raw = _resolve_preferred_source(preferred_source, platform=platform)
    if not pref_raw:
        yield from items
        return
    preferred = [it for it in items if _source_matches(it[0], pref_raw)]
    is_available = (pref_raw in _MANUAL_SOURCES) or any(
        _profile_matches(prof, pref_raw) for prof in detect()
    )
    if is_available:
        yield from preferred
        return
    pref_set = {id(it) for it in preferred}
    others = [it for it in items if id(it) not in pref_set]
    yield from preferred
    yield from others


def _find_browser_executable(browser_key: str) -> str | None:
    if sys.platform == "darwin":
        app_name = _BROWSER_APP_MACOS.get(browser_key)
        if not app_name:
            return None
        for base in (Path("/Applications"), Path("~/Applications").expanduser()):
            if (base / f"{app_name}.app").exists():
                return app_name
        return None
    if sys.platform in ("cygwin", "win32"):
        specs = _BROWSER_EXEC_WINDOWS.get(browser_key, ())
        roots = [
            os.environ.get("ProgramFiles", ""),
            os.environ.get("ProgramFiles(x86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        for spec in specs:
            if "\\" not in spec:
                hit = shutil.which(spec)
                if hit:
                    return hit
            else:
                for root in roots:
                    if not root:
                        continue
                    candidate = Path(root) / spec
                    if candidate.is_file():
                        return str(candidate)
        return None
    for name in _BROWSER_EXEC_LINUX.get(browser_key, (browser_key,)):
        hit = shutil.which(name)
        if hit:
            return hit
    return None


def resolve_browser_launch_command(
    url: str,
    preferred_source: str | None = None,
    *,
    platform: str | None = None,
) -> tuple[list[str] | None, str | None]:
    """Construye el comando para abrir ``url`` en el navegador preferido.

    Devuelve ``(argv, etiqueta)`` si debe lanzarse un navegador concreto y está
    instalado; ``(None, etiqueta)`` si el navegador elegido no está disponible;
    o ``(None, None)`` en modo automático o manual.
    """
    if is_android():
        return (None, None)
    pref_raw = _resolve_preferred_source(preferred_source, platform=platform)
    if not pref_raw or pref_raw in _MANUAL_SOURCES:
        return (None, None)

    matched = next((p for p in detect() if _profile_matches(p, pref_raw)), None)
    if matched is None:
        return (None, pref_raw)

    if matched.flatpak:
        flatpak = shutil.which("flatpak")
        if not flatpak:
            return (None, matched.label)
        cmd = [flatpak, "run", matched.flatpak]
        if matched.profile:
            cmd.append(f"--profile-directory={matched.profile}")
        cmd.append(url)
        return (cmd, matched.label)

    exe = _find_browser_executable(matched.browser)
    if not exe:
        return (None, matched.label)

    if sys.platform == "darwin":
        cmd = ["open", "-a", exe, url]
        if matched.engine == "chromium" and matched.profile:
            cmd = ["open", "-a", exe, "--args", f"--profile-directory={matched.profile}", url]
        return (cmd, matched.label)

    cmd = [exe]
    if matched.engine == "chromium" and matched.profile:
        cmd.append(f"--profile-directory={matched.profile}")
    cmd.append(url)
    return (cmd, matched.label)


def effective_preferred_source(
    preferred_source: str | None = None,
    platform: str | None = None,
) -> str | None:
    """Expone el origen efectivo resuelto para diagnósticos y mensajes de error."""
    return _resolve_preferred_source(preferred_source, platform=platform)


def youtube_cookies() -> dict[str, str]:
    """Devuelve las cookies de YouTube en memoria para ``engine/downloader.py``."""
    for _, headers in youtube_candidates():
        parsed = parse_cookie_header(headers.get("Cookie", ""))
        if parsed:
            return parsed
    return {}


__all__ = [
    "ALL_ALLOWED_COOKIES",
    "APPLE_ALLOWED_COOKIES",
    "BrowserProfile",
    "SPOTIFY_ALLOWED_COOKIES",
    "YOUTUBE_ALLOWED_COOKIES",
    "apple_candidates",
    "browser_diagnostic_note",
    "browser_read_errors",
    "build_youtube_headers_from_cookies",
    "clear_cache",
    "compute_sapisidhash",
    "derive_apple_public_bearer",
    "detect",
    "effective_preferred_source",
    "invalidate_cookies",
    "parse_cookie_header",
    "read_firefox_cookies",
    "resolve_browser_launch_command",
    "select_apple_jwt",
    "spotify_candidates",
    "unsupported_browsers",
    "youtube_candidates",
    "youtube_cookies",
]
