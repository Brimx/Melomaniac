"""services/mobile/session_transfer.py — Exportación e importación de sesiones móviles.

Empaqueta las credenciales locales configuradas (``browser.json``, ``.env`` de
Apple Music y ``spotify_cookies.json``) en un código compacto y versionado
(``MELO1:<base64url(zlib(json))>``) para transferirlo de escritorio a Android
sin exponer ni registrar secretos en logs.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import zlib
from collections.abc import Iterable
from typing import Any

from core.config import PLATFORM_ORDER
from services import authentication as auth

logger = logging.getLogger(__name__)

SESSION_CODE_PREFIX: str = "MELO1:"
SESSION_CODE_VERSION: int = 1
_MAX_DECOMPRESSED_BYTES: int = 256 * 1024

_PLATFORM_ALIASES: dict[str, str] = {
    "youtube music": "YouTube Music",
    "youtube": "YouTube Music",
    "ytm": "YouTube Music",
    "yt": "YouTube Music",
    "apple music": "Apple Music",
    "apple": "Apple Music",
    "am": "Apple Music",
    "spotify": "Spotify",
    "sp": "Spotify",
}


def _normalize_platforms(platforms: Iterable[str] | None) -> list[str]:
    if platforms is None:
        return list(PLATFORM_ORDER)
    selected: list[str] = []
    for item in platforms:
        key = str(item or "").strip().lower()
        canonical = _PLATFORM_ALIASES.get(key)
        if canonical is None:
            raise ValueError(f"Plataforma no soportada para transferencia: {item!r}")
        if canonical not in selected:
            selected.append(canonical)
    return selected


def export_session_code(platforms: Iterable[str] | None = None) -> str:
    """Empaqueta las credenciales configuradas en un código ``MELO1:...``.

    Nunca imprime ni registra los valores de cookies o tokens.
    Lanza ``ValueError`` si no existen credenciales configuradas para las
    plataformas solicitadas.
    """
    selected = _normalize_platforms(platforms)
    exported: dict[str, dict[str, str]] = {}

    if "YouTube Music" in selected:
        browser_data = auth.read_browser_json()
        cookie = str(browser_data.get("Cookie", "") or "").strip()
        if cookie:
            exported["YouTube Music"] = {"cookie": cookie}

    if "Apple Music" in selected:
        env_values = auth.read_env_values()
        bearer = str(env_values.get("APPLE_AUTH_BEARER", "") or "").strip()
        user_token = str(env_values.get("APPLE_MUSIC_USER_TOKEN", "") or "").strip()
        if bearer or user_token:
            exported["Apple Music"] = {
                "bearer": bearer,
                "user_token": user_token,
            }

    if "Spotify" in selected:
        sp_data = auth.read_spotify_cookies()
        cookies = sp_data.get("cookies") if isinstance(sp_data, dict) else None
        if isinstance(cookies, dict):
            sp_dc = str(cookies.get("sp_dc", "") or "").strip()
            sp_key = str(cookies.get("sp_key", "") or "").strip()
            identifier = str(sp_data.get("identifier", "") or "").strip()
            if sp_dc:
                exported["Spotify"] = {
                    "identifier": identifier or "mobile",
                    "sp_dc": sp_dc,
                    "sp_key": sp_key,
                }

    if not exported:
        raise ValueError("No hay credenciales configuradas para exportar.")

    payload = {
        "v": SESSION_CODE_VERSION,
        "platforms": exported,
    }
    raw_json = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    compressed = zlib.compress(raw_json, level=9)
    encoded = base64.urlsafe_b64encode(compressed).decode("ascii")
    logger.info("Código de sesión exportado para: %s", ", ".join(exported.keys()))
    return f"{SESSION_CODE_PREFIX}{encoded}"


def _decode_session_payload(code: str) -> dict[str, Any]:
    if not isinstance(code, str):
        raise ValueError("El código de sesión debe ser una cadena de texto.")
    cleaned = code.strip()
    if not cleaned.startswith(SESSION_CODE_PREFIX):
        raise ValueError("Prefijo de código de sesión inválido o versión no soportada.")

    body = cleaned[len(SESSION_CODE_PREFIX):].strip()
    if not body:
        raise ValueError("El código de sesión está vacío.")

    pad = (-len(body)) % 4
    try:
        compressed = base64.b64decode(body + ("=" * pad), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("El código de sesión no tiene formato base64 válido.") from exc

    try:
        decomp = zlib.decompressobj()
        raw_bytes = decomp.decompress(compressed, _MAX_DECOMPRESSED_BYTES + 1)
        if len(raw_bytes) > _MAX_DECOMPRESSED_BYTES:
            raise ValueError("El código de sesión excede el tamaño máximo permitido.")
        if not decomp.eof:
            raise ValueError("El código de sesión está corrupto o truncado.")
    except zlib.error as exc:
        raise ValueError("El código de sesión está corrupto o truncado.") from exc

    try:
        payload = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("El contenido del código de sesión no es JSON válido.") from exc

    if not isinstance(payload, dict):
        raise ValueError("Estructura de código de sesión inválida.")
    if payload.get("v") != SESSION_CODE_VERSION:
        raise ValueError("Versión de código de sesión no soportada.")
    platforms = payload.get("platforms")
    if not isinstance(platforms, dict):
        raise ValueError("El código de sesión no contiene un mapa de plataformas válido.")
    return payload


def import_session_code(code: str) -> dict[str, bool]:
    """Valida e importa un código ``MELO1:...`` en ``CONFIG_DIR``.

    Escribe cada credencial únicamente a través de ``services.authentication``
    y devuelve un mapa ``{plataforma: bool}`` indicando cuáles se importaron.
    Nunca registra valores de credenciales en logs.
    """
    payload = _decode_session_payload(code)
    platforms_map: dict[str, Any] = payload["platforms"]

    auth.ensure_config_dir()
    imported: dict[str, bool] = {platform: False for platform in PLATFORM_ORDER}

    yt = platforms_map.get("YouTube Music")
    if isinstance(yt, dict):
        cookie = str(yt.get("cookie", "") or "").strip()
        if cookie:
            auth.write_browser_json(cookie=cookie)
            imported["YouTube Music"] = True

    apple = platforms_map.get("Apple Music")
    if isinstance(apple, dict):
        bearer = str(apple.get("bearer", "") or "").strip()
        user_token = str(apple.get("user_token", "") or "").strip()
        apple_updates: dict[str, str] = {}
        if bearer:
            apple_updates["APPLE_AUTH_BEARER"] = bearer
        if user_token:
            apple_updates["APPLE_MUSIC_USER_TOKEN"] = user_token
        if apple_updates:
            auth.write_env_values(apple_updates)
            imported["Apple Music"] = True

    spotify = platforms_map.get("Spotify")
    if isinstance(spotify, dict):
        sp_dc = str(spotify.get("sp_dc", "") or "").strip()
        sp_key = str(spotify.get("sp_key", "") or "").strip()
        identifier = str(spotify.get("identifier", "") or "").strip() or "mobile"
        if sp_dc:
            auth.write_spotify_cookies(
                identifier=identifier,
                sp_dc=sp_dc,
                sp_key=sp_key,
            )
            imported["Spotify"] = True

    imported_names = [name for name, ok in imported.items() if ok]
    if imported_names:
        logger.info("Sesión importada para: %s", ", ".join(imported_names))
    return imported


__all__ = [
    "SESSION_CODE_PREFIX",
    "SESSION_CODE_VERSION",
    "export_session_code",
    "import_session_code",
]
