"""
services/settings_store.py — Preferencias persistentes del usuario
══════════════════════════════════════════════════════════════════
Lee y escribe ``config/settings.json`` (ruta en ``services.authentication``)
con escritura atómica ``.tmp`` + ``os.replace``. Hoy guarda la carpeta de
descargas y las carpetas locales de Biblioteca; Config reutilizará este
módulo para el resto de ajustes. Nunca guarda credenciales.
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable

from core.config import DEFAULT_FLOW_MIX, FLOW_MIXES
from core.i18n import SUPPORTED_LANGUAGES, normalize_language
from services.authentication import CONFIG_DIR, SETTINGS_JSON, ensure_config_dir

logger = logging.getLogger(__name__)

_KEY_DOWNLOAD_DIR = "download_dir"
_KEY_LOCAL_FOLDERS = "local_folders"
_KEY_VOLUME = "volume"
_KEY_MUTE = "mute"
_KEY_SHUFFLE = "shuffle"
_KEY_REPEAT = "repeat"
_KEY_AUTOPLAY = "autoplay"
_KEY_DOWNLOAD_FORMAT = "download_format"
_KEY_DOWNLOAD_SKIP_EXISTING = "download_skip_existing"
_KEY_COVERS_ONLINE = "covers_online"
_KEY_ONBOARDING_DONE = "onboarding_done"
_KEY_LAST_SEEN_WHATS_NEW = "last_seen_whats_new_version"
_KEY_QUEUE_OPEN = "queue_panel_open"
_KEY_QUEUE_TAB = "queue_panel_tab"
_KEY_LAST_MODULE = "last_active_module"
_KEY_MINI = "mini_player"
_KEY_STREAM_QUALITY_WIFI = "stream_quality_wifi"
_KEY_STREAM_QUALITY_CELLULAR = "stream_quality_cellular"
_KEY_DOWNLOAD_QUALITY = "download_quality"
_KEY_DOWNLOAD_ONLY_UNMETERED = "download_only_unmetered"
_KEY_DATA_SAVER = "data_saver"
from core.audio_quality import AUDIO_QUALITY_TIERS, DOWNLOAD_QUALITY_TIERS

_VALID_STREAM_QUALITIES = AUDIO_QUALITY_TIERS
_VALID_DOWNLOAD_QUALITIES = DOWNLOAD_QUALITY_TIERS
_KEY_LYRICS_ENABLED = "lyrics_enabled"
_KEY_LYRICS_PROVIDER = "lyrics_provider"
_KEY_LYRICS_SAVE_LRC = "lyrics_save_lrc"
_KEY_LYRICS_EMBED_TAGS = "lyrics_embed_tags"
_KEY_LYRICS_MP4_MODE = "lyrics_mp4_mode"
_KEY_SCENE_SHOW_DISC = "scene_show_disc"
_KEY_SCENE_AMBIENT_BG = "scene_ambient_bg"
_KEY_SCENE_BLUR_BG = "scene_blur_bg"
_KEY_SCENE_RIGHT_OPEN = "scene_right_panel_open"
_KEY_MPRIS_ENABLED = "mpris_enabled"
_KEY_DISCORD_PRESENCE = "discord_presence"
_KEY_REDUCE_MOTION = "reduce_motion"
_KEY_ENHANCED_FOCUS = "enhanced_focus"
_KEY_HIGH_CONTRAST = "high_contrast"
_KEY_UI_SCALE = "ui_scale"
_KEY_FONT_SCALE = "font_scale"
_KEY_THEME = "theme"
_KEY_UI_RADIUS_PRESET = "ui_radius_preset"
_KEY_UI_SURFACE_STYLE = "ui_surface_style"
_KEY_UI_GLASS_EFFECT = "ui_glass_effect"
_KEY_UI_GLASS_GRAIN = "ui_glass_grain"
_KEY_UI_QUEUE_OVERLAY = "ui_queue_overlay"
_KEY_CUSTOM_THEMES = "custom_themes"
_KEY_MOBILE_DOCK_JOINED = "ui_mobile_dock_joined"
_KEY_MOBILE_COMPACT_NAV_SCROLL = "ui_mobile_compact_nav_scroll"
_KEY_LANGUAGE = "language"
_KEY_BG_TEXTURE = "bg_texture"
_KEY_BG_TEXTURE_INTENSITY = "bg_texture_intensity"
_KEY_HOME_SHOW_RELEASES = "home_show_releases"
_KEY_EXPLICIT_BADGE_STYLE = "explicit_badge_style"
_KEY_PREFERRED_BROWSER = "preferred_browser"
_KEY_SIGNED_OUT_PLATFORMS = "signed_out_platforms"
_KEY_PREFERRED_BROWSERS = "preferred_browsers"
_KEY_FADE_SECONDS = "fade_seconds"
_KEY_RESUME_ON_OPEN = "resume_on_open"
_KEY_SMART_SHUFFLE = "smart_shuffle"
_KEY_FLOW_MIX = "flow_mix"
_KEY_FLOW_SOURCES = "flow_sources"
_KEY_LISTENING = "record_listening"
_KEY_STREAM_WITHOUT_DOWNLOAD = "stream_without_download"
_KEY_LAST_PLAYBACK = "last_playback"
_KEY_RECENT_PLAYLISTS = "recent_playlists"
_KEY_RECENT_ALBUMS = "recent_albums"
_KEY_RECENT_RADIOS = "recent_radios"
_KEY_LIBRARY_SORT_ORDER = "library_sort_order"
_KEY_PLAYLIST_PROFILE = "playlist_profile"
_KEY_CHECK_UPDATES_ON_START = "check_updates_on_start"
_KEY_FFMPEG_AUTO_INSTALL_FAIL_DATE = "ffmpeg_auto_install_fail_date"
_RECENT_PLAYLISTS_MAX = 24
_RECENT_ALBUMS_MAX = 12
_RECENT_RADIOS_MAX = 8

_VALID_REPEAT = ("off", "all", "one")
_VALID_QUEUE_TABS = ("cola", "letra")
_VALID_LYRICS_PROVIDERS = ("lrclib", "lrclib_only", "local", "off")
_VALID_LYRICS_MP4_MODES = ("lrc", "plain")
VALID_THEMES = ("system", "sala", "bermellon", "matcha", "valvula", "glicina", "hielo", "washi")
VALID_UI_RADIUS_PRESETS = ("neo_ukiyo", "soft", "round")
VALID_UI_SURFACE_STYLES = ("docked", "floating")
VALID_UI_GLASS_GRAINS = ("none", "subtle", "acrylic")
VALID_BG_TEXTURES = ("sei", "asanoha", "kikko", "uroko", "tatewaku", "none")
_VALID_BG_TEXTURES = VALID_BG_TEXTURES
_VALID_BG_TEXTURE_INTENSITIES = ("subtle", "normal", "vivid")
BG_TEXTURE_OPACITIES: dict[str, float] = {
    "subtle": 0.18,
    "normal": 0.34,
    "vivid": 0.52,
}
_VALID_EXPLICIT_BADGE_STYLES = ("hanko", "letter")
_VALID_LIBRARY_SORT_ORDERS = ("recent", "az", "za")
_DEFAULT_FLOW_SOURCES = {
    "local_listening": True,
    "favorites": True,
    "playlists": True,
    "statsfm": True,
}
VALID_UI_SCALES = (80, 90, 100, 115, 130, 150)
VALID_FONT_SCALES = (90, 100, 110, 120, 130)


_LOCK = threading.RLock()
_CACHE: tuple[Path, int, int, dict[str, Any]] | None = None
_LISTENERS: list[Callable[[], None]] = []


def subscribe(cb: Callable[[], None]) -> None:
    """Registra un callback notificado cuando cambian los ajustes."""
    with _LOCK:
        if cb not in _LISTENERS:
            _LISTENERS.append(cb)


def unsubscribe(cb: Callable[[], None]) -> None:
    """Anula un callback registrado con ``subscribe``."""
    with _LOCK:
        if cb in _LISTENERS:
            _LISTENERS.remove(cb)


def _coerce_bool(raw: Any, default: bool) -> bool:
    if raw is None:
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, (int, float)):
        return bool(raw)
    if isinstance(raw, str):
        norm = raw.strip().lower()
        if norm in ("1", "true", "yes", "on", "si", "sí"):
            return True
        if norm in ("0", "false", "no", "off", ""):
            return False
        return default
    return bool(raw)


_LAST_READ_ERROR: Path | None = None


def _backup_corrupt_settings(path: Path, reason: str) -> bool:
    """Respalda un ``settings.json`` corrupto antes de escribir encima."""
    try:
        backup = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
        if backup.exists():
            backup = path.with_name(f"{path.name}.corrupt.{time.time_ns()}")
        os.replace(path, backup)
        logger.warning(
            "settings.json corrupto (%s); respaldo guardado en %s", reason, backup
        )
        return True
    except OSError as exc:
        logger.warning(
            "settings.json corrupto (%s) y no se pudo respaldar: %s", reason, exc
        )
        return False


def load_settings() -> dict[str, Any]:
    """Devuelve los ajustes guardados; un archivo ausente o corrupto da ``{}``."""
    global _CACHE, _LAST_READ_ERROR
    with _LOCK:
        path = Path(SETTINGS_JSON)
        try:
            st = path.stat()
        except FileNotFoundError:
            _CACHE = None
            _LAST_READ_ERROR = None
            return {}
        except OSError:
            _CACHE = None
            _LAST_READ_ERROR = path
            return {}
        if (
            _CACHE is not None
            and _CACHE[0] == path
            and _CACHE[1] == st.st_mtime_ns
            and _CACHE[2] == st.st_size
        ):
            _LAST_READ_ERROR = None
            return dict(_CACHE[3])
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            _CACHE = None
            _LAST_READ_ERROR = None
            return {}
        except OSError:
            _CACHE = None
            _LAST_READ_ERROR = path
            return {}
        if not isinstance(data, dict):
            _CACHE = None
            _LAST_READ_ERROR = None
            return {}
        _LAST_READ_ERROR = None
        _CACHE = (path, st.st_mtime_ns, st.st_size, dict(data))
        return dict(data)


def save_settings(data: dict[str, Any], *, notify: bool = True) -> None:
    """Persiste los ajustes de forma atómica con ``fsync``, sin pisar lecturas fallidas."""
    global _CACHE, _LAST_READ_ERROR
    with _LOCK:
        ensure_config_dir()
        path = Path(SETTINGS_JSON)
        if _LAST_READ_ERROR is not None and _LAST_READ_ERROR == path and path.exists():
            raise OSError("settings.json no se pudo leer; se evita sobrescribirlo")
        if path.exists() and (_CACHE is None or _CACHE[0] != path):
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
            except ValueError as exc:
                if not _backup_corrupt_settings(path, str(exc)):
                    _LAST_READ_ERROR = path
                    raise OSError("settings.json corrupto y no se pudo respaldar") from exc
            except OSError:
                _LAST_READ_ERROR = path
                raise
            else:
                if not isinstance(existing, dict):
                    if not _backup_corrupt_settings(path, f"raíz {type(existing).__name__}"):
                        _LAST_READ_ERROR = path
                        raise OSError("settings.json corrupto y no se pudo respaldar")
        tmp = path.with_suffix(".json.tmp")
        payload = dict(data)
        serialized = json.dumps(payload, ensure_ascii=False, indent=2)
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, path)
        except OSError:
            tmp.unlink(missing_ok=True)
            raise
        _LAST_READ_ERROR = None
        try:
            st = path.stat()
            _CACHE = (path, st.st_mtime_ns, st.st_size, payload)
        except OSError:
            _CACHE = None
        listeners = list(_LISTENERS) if notify else []
    for cb in listeners:
        try:
            cb()
        except Exception:
            pass


def _get_bool(key: str, default: bool) -> bool:
    return _coerce_bool(load_settings().get(key), default)


def playlist_profile_inclusion(platform: str, account: str, playlist_id: str) -> bool | None:
    key = json.dumps([platform, account, playlist_id])
    entries = load_settings().get(_KEY_PLAYLIST_PROFILE)
    value = entries.get(key) if isinstance(entries, dict) else None
    return value if isinstance(value, bool) else None


def set_playlist_profile_inclusion(
    platform: str, account: str, playlist_id: str, included: bool,
) -> None:
    key = json.dumps([platform, account, playlist_id])
    with _LOCK:
        data = load_settings()
        raw = data.get(_KEY_PLAYLIST_PROFILE)
        entries = dict(raw) if isinstance(raw, dict) else {}
        entries[key] = included
        data[_KEY_PLAYLIST_PROFILE] = entries
        save_settings(data)


def _set_bool(key: str, value: bool) -> None:
    with _LOCK:
        data = load_settings()
        data[key] = bool(value)
        save_settings(data)


def _get_choice(key: str, default: str, valid: tuple[str, ...]) -> str:
    raw = str(load_settings().get(key) or "").strip().lower()
    return raw if raw in valid else default


def _set_choice(key: str, value: str, default: str, valid: tuple[str, ...]) -> None:
    val = str(value or "").strip().lower()
    with _LOCK:
        data = load_settings()
        data[key] = val if val in valid else default
        save_settings(data)


def reset_settings(*, preserve_onboarding: bool = True) -> None:
    """Restablece las preferencias del usuario conservando carpetas de música y descargas."""
    with _LOCK:
        current = load_settings()
        data: dict[str, Any] = {}
        if preserve_onboarding and get_onboarding_done():
            data[_KEY_ONBOARDING_DONE] = True
        download_dir = str(current.get(_KEY_DOWNLOAD_DIR) or "").strip()
        if download_dir:
            data[_KEY_DOWNLOAD_DIR] = download_dir
        raw_folders = current.get(_KEY_LOCAL_FOLDERS)
        if isinstance(raw_folders, list):
            folders = [str(p) for p in raw_folders if p]
            if folders:
                data[_KEY_LOCAL_FOLDERS] = folders
        # Los temas propios son contenido del usuario, no una preferencia.
        if current.get(_KEY_CUSTOM_THEMES):
            data[_KEY_CUSTOM_THEMES] = current[_KEY_CUSTOM_THEMES]
        save_settings(data)


def get_download_dir() -> str:
    """Carpeta de descargas elegida por el usuario; vacío si usa la por defecto."""
    return str(load_settings().get(_KEY_DOWNLOAD_DIR) or "")


def set_download_dir(path: str | Path) -> None:
    """Guarda la carpeta de descargas; una ruta vacía restablece la por defecto.

    Si había una carpeta anterior existente y distinta de la nueva, se conserva
    en ``local_folders`` para seguir detectando las canciones ya descargadas.
    """
    value = str(Path(path).expanduser()) if path else ""
    with _LOCK:
        data = load_settings()
        prev = str(data.get(_KEY_DOWNLOAD_DIR) or "").strip()
        if prev and prev != value and os.path.isdir(prev):
            raw_folders = data.get(_KEY_LOCAL_FOLDERS)
            folders = [str(p) for p in raw_folders if p] if isinstance(raw_folders, list) else []
            if prev not in folders:
                data[_KEY_LOCAL_FOLDERS] = [*folders, prev]
        if value:
            data[_KEY_DOWNLOAD_DIR] = value
        else:
            data.pop(_KEY_DOWNLOAD_DIR, None)
        save_settings(data)


def get_local_folders() -> list[str]:
    """Carpetas locales agregadas a la Biblioteca, en orden de inserción."""
    raw = load_settings().get(_KEY_LOCAL_FOLDERS)
    return [str(p) for p in raw if p] if isinstance(raw, list) else []


def add_local_folder(path: str | Path) -> bool:
    """Agrega una carpeta a la Biblioteca. Devuelve False si ya estaba."""
    value = str(Path(path).expanduser())
    with _LOCK:
        folders = get_local_folders()
        if value in folders:
            return False
        data = load_settings()
        data[_KEY_LOCAL_FOLDERS] = [*folders, value]
        save_settings(data)
        return True


def remove_local_folder(path: str | Path) -> bool:
    """Quita una carpeta de la Biblioteca. Devuelve False si no estaba."""
    value = str(Path(path).expanduser())
    with _LOCK:
        folders = get_local_folders()
        if value not in folders:
            return False
        data = load_settings()
        data[_KEY_LOCAL_FOLDERS] = [f for f in folders if f != value]
        save_settings(data)
        return True


def get_volume() -> float:
    """Volumen del reproductor entre 0.0 y 1.0 (por defecto 1.0)."""
    raw = load_settings().get(_KEY_VOLUME, 1.0)
    try:
        return max(0.0, min(1.0, float(raw)))
    except (TypeError, ValueError):
        return 1.0


def set_volume(volume: float) -> None:
    """Persiste el volumen del reproductor entre 0.0 y 1.0."""
    try:
        val = max(0.0, min(1.0, float(volume)))
    except (TypeError, ValueError):
        val = 1.0
    with _LOCK:
        data = load_settings()
        data[_KEY_VOLUME] = round(val, 4)
        save_settings(data)


def get_mute() -> bool:
    """Estado de silencio del reproductor (por defecto False)."""
    return _get_bool(_KEY_MUTE, False)


def set_mute(muted: bool) -> None:
    """Persiste el estado de silencio del reproductor."""
    _set_bool(_KEY_MUTE, muted)


def _coerce_fade_seconds(raw: Any) -> int:
    if isinstance(raw, bool):
        return 0
    try:
        num = float(raw)
    except (TypeError, ValueError):
        return 0
    if not math.isfinite(num):
        return 0
    val = int(round(num))
    return val if val in (0, 1, 2, 3) else 0


def get_fade_seconds() -> int:
    """Duración del fundido de audio en segundos (0, 1, 2 o 3; por defecto 0)."""
    return _coerce_fade_seconds(load_settings().get(_KEY_FADE_SECONDS, 0))


def set_fade_seconds(seconds: int) -> None:
    """Persiste la duración del fundido de audio (0, 1, 2 o 3 segundos)."""
    with _LOCK:
        data = load_settings()
        data[_KEY_FADE_SECONDS] = _coerce_fade_seconds(seconds)
        save_settings(data)


def get_resume_on_open() -> bool:
    """Si debe recordarse la última pista, cola y posición en pausa al abrir (por defecto True)."""
    return _get_bool(_KEY_RESUME_ON_OPEN, True)


def set_resume_on_open(enabled: bool) -> None:
    """Persiste si se debe reanudar la última pista al abrir."""
    _set_bool(_KEY_RESUME_ON_OPEN, enabled)


def get_record_listening() -> bool:
    """Solo una elección booleana explícita habilita el registro local."""
    return load_settings().get(_KEY_LISTENING) is True


def set_record_listening(enabled: bool) -> None:
    _set_bool(_KEY_LISTENING, enabled is True)


def get_smart_shuffle() -> bool:
    """Si True, el modo aleatorio evita artistas consecutivos cuando es posible."""
    return _get_bool(_KEY_SMART_SHUFFLE, True)


def set_smart_shuffle(enabled: bool) -> None:
    """Persiste la preferencia de aleatorio inteligente."""
    _set_bool(_KEY_SMART_SHUFFLE, enabled)


def get_flow_mix() -> str:
    return _get_choice(_KEY_FLOW_MIX, DEFAULT_FLOW_MIX, FLOW_MIXES)


def set_flow_mix(mix: str) -> None:
    _set_choice(_KEY_FLOW_MIX, mix, DEFAULT_FLOW_MIX, FLOW_MIXES)


def get_flow_sources() -> dict[str, bool]:
    """Devuelve qué fuentes alimentan el perfil de Flow (todas activas por defecto)."""
    raw = load_settings().get(_KEY_FLOW_SOURCES)
    entries = raw if isinstance(raw, dict) else {}
    return {
        key: _coerce_bool(entries.get(key), default)
        for key, default in _DEFAULT_FLOW_SOURCES.items()
    }


def set_flow_source(source: str, enabled: bool) -> None:
    """Persiste si una fuente concreta alimenta el perfil de Flow."""
    if source not in _DEFAULT_FLOW_SOURCES:
        raise ValueError(f"Fuente de Flow desconocida: {source}")
    with _LOCK:
        data = load_settings()
        raw = data.get(_KEY_FLOW_SOURCES)
        entries = dict(raw) if isinstance(raw, dict) else {}
        entries[source] = bool(enabled)
        data[_KEY_FLOW_SOURCES] = entries
        save_settings(data)


def get_stream_without_download() -> bool:
    """Si las pistas remotas se reproducen por streaming sin descargar (por defecto True)."""
    return _get_bool(_KEY_STREAM_WITHOUT_DOWNLOAD, True)


def set_stream_without_download(enabled: bool) -> None:
    """Persiste la preferencia de reproducción sin descarga."""
    _set_bool(_KEY_STREAM_WITHOUT_DOWNLOAD, enabled)


def get_last_playback() -> dict[str, Any]:
    """Devuelve el último estado de reproducción guardado para reanudar."""
    raw = load_settings().get(_KEY_LAST_PLAYBACK)
    return dict(raw) if isinstance(raw, dict) else {}


def get_audio_effects() -> dict[str, Any]:
    """Devuelve la configuración persistida de ecualizador, efectos y salida."""
    raw = load_settings().get("audio_effects")
    return dict(raw) if isinstance(raw, dict) else {}


def set_audio_effects(payload: dict[str, Any]) -> None:
    """Persiste la configuración de ecualizador, efectos y salida de audio."""
    with _LOCK:
        data = load_settings()
        data["audio_effects"] = dict(payload or {})
        save_settings(data)


def set_last_playback(payload: dict[str, Any] | None) -> None:
    """Guarda o limpia la última pista, cola local y posición en milisegundos."""
    with _LOCK:
        data = load_settings()
        if payload:
            data[_KEY_LAST_PLAYBACK] = dict(payload)
        else:
            data.pop(_KEY_LAST_PLAYBACK, None)
        save_settings(data)


def get_recent_playlists() -> list[dict[str, Any]]:
    """Devuelve las playlists/carpetas abiertas o reproducidas recientemente."""
    raw = load_settings().get(_KEY_RECENT_PLAYLISTS)
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        plat = str(item.get("platform") or "").strip()
        pid = str(item.get("id") or "").strip()
        if not plat or not pid:
            continue
        key = (plat, pid)
        if key in seen:
            continue
        seen.add(key)
        try:
            ts = float(item.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        cleaned.append({"platform": plat, "id": pid, "ts": ts})
    return cleaned


def record_recent_playlist(platform: str, playlist_id: str) -> None:
    """Registra una playlist o carpeta como reciente (más nueva primero)."""
    plat = str(platform or "").strip()
    pid = str(playlist_id or "").strip()
    if not plat or not pid:
        return
    with _LOCK:
        data = load_settings()
        existing = data.get(_KEY_RECENT_PLAYLISTS)
        entries: list[dict[str, Any]] = [
            {"platform": plat, "id": pid, "ts": time.time()}
        ]
        if isinstance(existing, list):
            for item in existing:
                if not isinstance(item, dict):
                    continue
                ep = str(item.get("platform") or "").strip()
                eid = str(item.get("id") or "").strip()
                if not ep or not eid or (ep, eid) == (plat, pid):
                    continue
                entries.append({"platform": ep, "id": eid, "ts": item.get("ts") or 0.0})
                if len(entries) >= _RECENT_PLAYLISTS_MAX:
                    break
        data[_KEY_RECENT_PLAYLISTS] = entries
        save_settings(data)


def _normalize_recent_album_id(album_id: str, name: str, artist: str) -> str:
    aid = str(album_id or "").strip()
    if aid:
        return aid
    clean_name = str(name or "").strip()
    if not clean_name:
        return ""
    clean_artist = str(artist or "").strip()
    return f"name:{clean_name.casefold()}:{clean_artist.casefold()}"


def get_recent_albums() -> list[dict[str, Any]]:
    """Devuelve los álbumes abiertos recientemente (más nuevo primero)."""
    raw = load_settings().get(_KEY_RECENT_ALBUMS)
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        plat = str(item.get("platform") or "").strip()
        name = str(item.get("name") or "").strip()
        artist = str(item.get("artist") or "").strip()
        aid = _normalize_recent_album_id(str(item.get("id") or ""), name, artist)
        if not plat or not aid or not name:
            continue
        key = (plat, aid)
        if key in seen:
            continue
        seen.add(key)
        try:
            ts = float(item.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        cleaned.append(
            {
                "platform": plat,
                "id": aid,
                "name": name,
                "artist": artist,
                "img_url": str(item.get("img_url") or "").strip(),
                "ts": ts,
            }
        )
    return cleaned


def record_recent_album(
    platform: str,
    album_id: str,
    name: str,
    artist: str = "",
    img_url: str = "",
) -> None:
    """Registra un álbum como reciente (acceso reciente, nunca escucha)."""
    plat = str(platform or "").strip()
    clean_name = str(name or "").strip()
    clean_artist = str(artist or "").strip()
    clean_img = str(img_url or "").strip()
    aid = _normalize_recent_album_id(album_id, clean_name, clean_artist)
    if not plat or not aid or not clean_name:
        return
    with _LOCK:
        data = load_settings()
        existing = data.get(_KEY_RECENT_ALBUMS)
        entries: list[dict[str, Any]] = [
            {
                "platform": plat,
                "id": aid,
                "name": clean_name,
                "artist": clean_artist,
                "img_url": clean_img,
                "ts": time.time(),
            }
        ]
        if isinstance(existing, list):
            for item in existing:
                if not isinstance(item, dict):
                    continue
                ep = str(item.get("platform") or "").strip()
                en = str(item.get("name") or "").strip()
                ea = str(item.get("artist") or "").strip()
                eid = _normalize_recent_album_id(str(item.get("id") or ""), en, ea)
                if not ep or not eid or not en or (ep, eid) == (plat, aid):
                    continue
                entries.append(
                    {
                        "platform": ep,
                        "id": eid,
                        "name": en,
                        "artist": ea,
                        "img_url": str(item.get("img_url") or "").strip(),
                        "ts": item.get("ts") or 0.0,
                    }
                )
                if len(entries) >= _RECENT_ALBUMS_MAX:
                    break
        data[_KEY_RECENT_ALBUMS] = entries
        save_settings(data)


def _recent_radio_key(name: str, artist: str) -> tuple[str, str]:
    return (str(name or "").strip().casefold(), str(artist or "").strip().casefold())


def get_recent_radios() -> list[dict[str, Any]]:
    """Devuelve hasta 8 estaciones de radio recientes (más nueva primero)."""
    raw = load_settings().get(_KEY_RECENT_RADIOS)
    if not isinstance(raw, list):
        return []
    cleaned: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        artist = str(item.get("artist") or "").strip()
        if not name:
            continue
        key = _recent_radio_key(name, artist)
        if key in seen:
            continue
        seen.add(key)
        try:
            ts = float(item.get("ts") or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        cleaned.append(
            {
                "name": name,
                "artist": artist,
                "platform": str(item.get("platform") or "").strip(),
                "id": str(item.get("id") or "").strip(),
                "img_url": str(item.get("img_url") or "").strip(),
                "source_path": str(item.get("source_path") or "").strip(),
                "source_url": str(item.get("source_url") or "").strip(),
                "ts": ts,
            }
        )
        if len(cleaned) >= _RECENT_RADIOS_MAX:
            break
    return cleaned


def record_recent_radio(
    name: str,
    artist: str = "",
    *,
    platform: str = "",
    track_id: str = "",
    img_url: str = "",
    source_path: str = "",
    source_url: str = "",
) -> None:
    """Registra una semilla de radio reciente (máx. 8, deduplicada por nombre+artista)."""
    clean_name = str(name or "").strip()
    clean_artist = str(artist or "").strip()
    if not clean_name:
        return
    target_key = _recent_radio_key(clean_name, clean_artist)
    with _LOCK:
        data = load_settings()
        existing = data.get(_KEY_RECENT_RADIOS)
        entries: list[dict[str, Any]] = [
            {
                "name": clean_name,
                "artist": clean_artist,
                "platform": str(platform or "").strip(),
                "id": str(track_id or "").strip(),
                "img_url": str(img_url or "").strip(),
                "source_path": str(source_path or "").strip(),
                "source_url": str(source_url or "").strip(),
                "ts": time.time(),
            }
        ]
        if isinstance(existing, list):
            for item in existing:
                if not isinstance(item, dict):
                    continue
                en = str(item.get("name") or "").strip()
                ea = str(item.get("artist") or "").strip()
                if not en or _recent_radio_key(en, ea) == target_key:
                    continue
                entries.append(
                    {
                        "name": en,
                        "artist": ea,
                        "platform": str(item.get("platform") or "").strip(),
                        "id": str(item.get("id") or "").strip(),
                        "img_url": str(item.get("img_url") or "").strip(),
                        "source_path": str(item.get("source_path") or "").strip(),
                        "source_url": str(item.get("source_url") or "").strip(),
                        "ts": item.get("ts") or 0.0,
                    }
                )
                if len(entries) >= _RECENT_RADIOS_MAX:
                    break
        data[_KEY_RECENT_RADIOS] = entries
        save_settings(data)


def remove_recent_radio(name: str, artist: str = "") -> bool:
    """Elimina una estación de radio del historial reciente."""
    target_key = _recent_radio_key(name, artist)
    if not target_key[0]:
        return False
    with _LOCK:
        data = load_settings()
        existing = data.get(_KEY_RECENT_RADIOS)
        if not isinstance(existing, list):
            return False
        kept = [
            item
            for item in existing
            if isinstance(item, dict)
            and _recent_radio_key(str(item.get("name") or ""), str(item.get("artist") or "")) != target_key
        ]
        if len(kept) == len(existing):
            return False
        data[_KEY_RECENT_RADIOS] = kept
        save_settings(data)
        return True


def get_shuffle() -> bool:
    """Estado de reproducción aleatoria (por defecto False)."""
    return _get_bool(_KEY_SHUFFLE, False)


def set_shuffle(enabled: bool) -> None:
    """Persiste el estado de reproducción aleatoria."""
    _set_bool(_KEY_SHUFFLE, enabled)


def get_download_format() -> str:
    """Formato de audio por defecto para Descargas."""
    from core.config import AUDIO_FORMATS, DEFAULT_AUDIO_FORMAT

    raw = str(load_settings().get(_KEY_DOWNLOAD_FORMAT) or "").strip().lower()
    if not raw:
        return DEFAULT_AUDIO_FORMAT
    if raw in AUDIO_FORMATS:
        return raw
    logger.warning(
        "Formato de descarga desconocido %r en ajustes; usando '%s'",
        raw,
        DEFAULT_AUDIO_FORMAT,
    )
    return DEFAULT_AUDIO_FORMAT


def set_download_format(fmt: str) -> None:
    """Persiste el formato de audio por defecto; un valor inválido cae al default."""
    from core.config import AUDIO_FORMATS, DEFAULT_AUDIO_FORMAT

    value = str(fmt or "").strip().lower()
    if value in AUDIO_FORMATS:
        chosen = value
    else:
        if value:
            logger.warning(
                "Formato de descarga desconocido %r; usando '%s'",
                value,
                DEFAULT_AUDIO_FORMAT,
            )
        chosen = DEFAULT_AUDIO_FORMAT
    with _LOCK:
        data = load_settings()
        data[_KEY_DOWNLOAD_FORMAT] = chosen
        save_settings(data)


def get_download_skip_existing() -> bool:
    """Si las descargas omiten pistas ya existentes en destino (por defecto sí)."""
    return _get_bool(_KEY_DOWNLOAD_SKIP_EXISTING, True)


def set_download_skip_existing(enabled: bool) -> None:
    """Persiste si las descargas omiten pistas ya existentes."""
    _set_bool(_KEY_DOWNLOAD_SKIP_EXISTING, enabled)


def get_discord_presence() -> bool:
    """Publicar lo que suena en Discord; opt-in porque lo ven terceros."""
    return _get_bool(_KEY_DISCORD_PRESENCE, False)


def set_discord_presence(enabled: bool) -> None:
    _set_bool(_KEY_DISCORD_PRESENCE, enabled)


def get_covers_online() -> bool:
    """Si se permite consultar proveedores de portada en red (por defecto sí)."""
    return _get_bool(_KEY_COVERS_ONLINE, True)


def set_covers_online(enabled: bool) -> None:
    """Persiste el permiso para resolver portadas online."""
    _set_bool(_KEY_COVERS_ONLINE, enabled)


def get_onboarding_done() -> bool:
    """Si el usuario ya completó u omitió la bienvenida de primera ejecución."""
    return _get_bool(_KEY_ONBOARDING_DONE, False)


def set_onboarding_done(done: bool = True) -> None:
    """Persiste que la bienvenida ya se mostró."""
    _set_bool(_KEY_ONBOARDING_DONE, done)


def get_last_seen_whats_new_version() -> str:
    """Última versión cuyo diálogo de novedades ya vio el usuario."""
    return str(load_settings().get(_KEY_LAST_SEEN_WHATS_NEW) or "").strip()


def set_last_seen_whats_new_version(version: str) -> None:
    """Persiste la versión de novedades ya vista para no repetir el aviso."""
    clean = str(version or "").strip()
    data = load_settings()
    if data.get(_KEY_LAST_SEEN_WHATS_NEW) == clean:
        return
    data[_KEY_LAST_SEEN_WHATS_NEW] = clean
    save_settings(data)


def get_autoplay() -> bool:
    return _get_bool(_KEY_AUTOPLAY, False)


def set_autoplay(enabled: bool) -> None:
    _set_bool(_KEY_AUTOPLAY, enabled)


def get_ffmpeg_auto_install_fail_date() -> str:
    """Fecha (YYYY-MM-DD) del último fallo de la instalación automática de FFmpeg."""
    return str(load_settings().get(_KEY_FFMPEG_AUTO_INSTALL_FAIL_DATE) or "").strip()


def set_ffmpeg_auto_install_fail_date(value: str) -> None:
    """Persiste la fecha del último fallo para no reintentar en cada arranque."""
    with _LOCK:
        data = load_settings()
        data[_KEY_FFMPEG_AUTO_INSTALL_FAIL_DATE] = str(value or "").strip()
        save_settings(data)


def get_repeat() -> str:
    """Modo de repetición ('off', 'all', 'one')."""
    raw = str(load_settings().get(_KEY_REPEAT, "off") or "off").lower()
    return raw if raw in _VALID_REPEAT else "off"


def set_repeat(mode: str) -> None:
    """Persiste el modo de repetición ('off', 'all', 'one')."""
    _set_choice(_KEY_REPEAT, mode, "off", _VALID_REPEAT)


# ── Cola lateral, Letras y Escena Reproduciendo ────────────────────────


def get_queue_open() -> bool:
    """Si el panel lateral de cola/letra inicia abierto."""
    return _get_bool(_KEY_QUEUE_OPEN, False)


def set_queue_open(is_open: bool) -> None:
    """Persiste si el panel lateral de cola/letra está abierto."""
    _set_bool(_KEY_QUEUE_OPEN, is_open)


def get_queue_tab() -> str:
    """Pestaña activa del panel lateral ('cola' o 'letra')."""
    return _get_choice(_KEY_QUEUE_TAB, "cola", _VALID_QUEUE_TABS)


def set_queue_tab(tab: str) -> None:
    """Persiste la pestaña activa del panel lateral ('cola' o 'letra')."""
    _set_choice(_KEY_QUEUE_TAB, tab, "cola", _VALID_QUEUE_TABS)


def get_last_module(default: int = 4) -> int:
    """Último módulo principal abierto (por defecto Inicio = 4)."""
    raw = load_settings().get(_KEY_LAST_MODULE)
    try:
        idx = int(raw)
    except (TypeError, ValueError):
        return default
    return idx if 0 <= idx <= 10 else default


def set_last_module(idx: int) -> None:
    """Persiste el último módulo principal abierto."""
    try:
        val = int(idx)
    except (TypeError, ValueError):
        return
    if not (0 <= val <= 10):
        return
    data = load_settings()
    if data.get(_KEY_LAST_MODULE) == val:
        return
    data[_KEY_LAST_MODULE] = val
    save_settings(data, notify=False)


def get_stream_quality_wifi() -> str:
    """Calidad de streaming en Wi-Fi / red no medida."""
    return _get_choice(_KEY_STREAM_QUALITY_WIFI, "high", _VALID_STREAM_QUALITIES)


def set_stream_quality_wifi(quality: str) -> None:
    """Persiste la calidad de streaming en Wi-Fi / red no medida."""
    _set_choice(_KEY_STREAM_QUALITY_WIFI, quality, "high", _VALID_STREAM_QUALITIES)


def get_stream_quality_cellular() -> str:
    """Calidad de streaming en datos móviles / red medida."""
    return _get_choice(_KEY_STREAM_QUALITY_CELLULAR, "medium", _VALID_STREAM_QUALITIES)


def set_stream_quality_cellular(quality: str) -> None:
    """Persiste la calidad de streaming en datos móviles / red medida."""
    _set_choice(_KEY_STREAM_QUALITY_CELLULAR, quality, "medium", _VALID_STREAM_QUALITIES)


def get_download_quality() -> str:
    """Calidad de audio para descargas ('high', 'medium' o 'low')."""
    return _get_choice(_KEY_DOWNLOAD_QUALITY, "high", _VALID_DOWNLOAD_QUALITIES)


def set_download_quality(quality: str) -> None:
    """Persiste la calidad de audio para descargas."""
    _set_choice(_KEY_DOWNLOAD_QUALITY, quality, "high", _VALID_DOWNLOAD_QUALITIES)


def get_download_only_unmetered() -> bool:
    """Si está activo, pausa descargas en redes medidas (datos móviles/hotspot)."""
    return _get_bool(_KEY_DOWNLOAD_ONLY_UNMETERED, True)


def set_download_only_unmetered(enabled: bool) -> None:
    """Persiste la restricción de descargas solo en redes no medidas."""
    _set_bool(_KEY_DOWNLOAD_ONLY_UNMETERED, enabled)


def get_data_saver() -> bool:
    """Ahorro de datos: reduce calidad automática y evita precarga en red medida."""
    return _get_bool(_KEY_DATA_SAVER, False)


def set_data_saver(enabled: bool) -> None:
    """Persiste el modo ahorro de datos."""
    _set_bool(_KEY_DATA_SAVER, enabled)


def get_lyrics_enabled() -> bool:
    """Si se muestran letras sincronizadas en Cola/Escena (por defecto sí)."""
    return _get_bool(_KEY_LYRICS_ENABLED, True)


def set_lyrics_enabled(enabled: bool) -> None:
    """Persiste si se muestran letras sincronizadas."""
    _set_bool(_KEY_LYRICS_ENABLED, enabled)


def get_lyrics_provider() -> str:
    """Proveedor de letras ('lrclib', 'local' o 'off')."""
    return _get_choice(_KEY_LYRICS_PROVIDER, "lrclib", _VALID_LYRICS_PROVIDERS)


def set_lyrics_provider(provider: str) -> None:
    """Persiste el proveedor de letras ('lrclib', 'local' o 'off')."""
    _set_choice(_KEY_LYRICS_PROVIDER, provider, "lrclib", _VALID_LYRICS_PROVIDERS)


def get_lyrics_save_lrc() -> bool:
    """Si las descargas guardan un archivo .lrc junto al audio (por defecto no)."""
    return _get_bool(_KEY_LYRICS_SAVE_LRC, False)


def set_lyrics_save_lrc(enabled: bool) -> None:
    """Persiste si las descargas guardan archivo .lrc junto al audio."""
    _set_bool(_KEY_LYRICS_SAVE_LRC, enabled)


def get_lyrics_embed_tags() -> bool:
    """Si las descargas incrustan la letra en metadatos del audio (por defecto no)."""
    return _get_bool(_KEY_LYRICS_EMBED_TAGS, False)


def set_lyrics_embed_tags(enabled: bool) -> None:
    """Persiste si las descargas incrustan la letra en tags del audio."""
    _set_bool(_KEY_LYRICS_EMBED_TAGS, enabled)


def get_lyrics_mp4_mode() -> str:
    """Formato de letra embebida en M4A/MP4 ('lrc' o 'plain'; por defecto 'lrc')."""
    return _get_choice(_KEY_LYRICS_MP4_MODE, "lrc", _VALID_LYRICS_MP4_MODES)


def set_lyrics_mp4_mode(mode: str) -> None:
    """Persiste el formato de letra embebida en M4A/MP4 ('lrc' o 'plain')."""
    _set_choice(_KEY_LYRICS_MP4_MODE, mode, "lrc", _VALID_LYRICS_MP4_MODES)


def get_scene_show_disc() -> bool:
    """Si la escena Reproduciendo muestra el vinilo girando junto a la portada."""
    return _get_bool(_KEY_SCENE_SHOW_DISC, True)


def set_scene_show_disc(enabled: bool) -> None:
    """Persiste la visibilidad del disco en la escena Reproduciendo."""
    _set_bool(_KEY_SCENE_SHOW_DISC, enabled)


def get_scene_ambient_bg() -> bool:
    """Si la escena Reproduciendo usa tinte OLED ambiental extraído de la portada."""
    return _get_bool(_KEY_SCENE_AMBIENT_BG, True)


def set_scene_ambient_bg(enabled: bool) -> None:
    """Persiste el fondo ambiental en la escena Reproduciendo."""
    _set_bool(_KEY_SCENE_AMBIENT_BG, enabled)


def get_mini_prefs() -> dict[str, Any]:
    """Último tamaño (nunca el panel), posición, fijado y avisos de primer plano del mini."""
    raw = load_settings().get(_KEY_MINI)
    raw = raw if isinstance(raw, dict) else {}
    prefs: dict[str, Any] = {
        "mode": raw.get("mode") if raw.get("mode") in ("pill", "card", "cover") else "card",
        "pinned": _coerce_bool(raw.get("pinned"), True),
        # Compositor para el que el usuario dijo «Ya lo configuré», y si ya se avisó.
        "pin_done": str(raw.get("pin_done") or ""),
        "pin_notice": _coerce_bool(raw.get("pin_notice"), False),
    }
    for key in ("left", "top"):
        val = raw.get(key)
        ok = isinstance(val, (int, float)) and not isinstance(val, bool)
        prefs[key] = float(val) if ok else None
    return prefs


def set_mini_prefs(**changes: Any) -> None:
    """Fusiona ``changes`` (mode, pinned, left, top, pin_done, pin_notice) sin avisar a los suscriptores."""
    with _LOCK:
        data = load_settings()
        old = data.get(_KEY_MINI) if isinstance(data.get(_KEY_MINI), dict) else {}
        new = {**old, **changes}
        if new != old:
            data[_KEY_MINI] = new
            save_settings(data, notify=False)


def get_scene_blur_bg() -> bool:
    """Si la escena Reproduciendo muestra el fondo gaussiano animado."""
    return _get_bool(_KEY_SCENE_BLUR_BG, True)


def set_scene_blur_bg(enabled: bool) -> None:
    """Persiste el fondo gaussiano animado en la escena Reproduciendo."""
    _set_bool(_KEY_SCENE_BLUR_BG, enabled)


def get_scene_right_open() -> bool:
    """Si la escena Reproduciendo muestra el panel derecho (Letra/Cola)."""
    return _get_bool(_KEY_SCENE_RIGHT_OPEN, True)


def set_scene_right_open(enabled: bool) -> None:
    """Persiste la visibilidad del panel derecho en la escena Reproduciendo."""
    _set_bool(_KEY_SCENE_RIGHT_OPEN, enabled)


# ── Reproducción, Accesibilidad, Apariencia y Conexiones ───────────────


def get_mpris_enabled() -> bool:
    """Si se expone control multimedia MPRIS en D-Bus (Linux)."""
    return _get_bool(_KEY_MPRIS_ENABLED, True)


def set_mpris_enabled(enabled: bool) -> None:
    """Persiste si se habilita MPRIS en el escritorio."""
    _set_bool(_KEY_MPRIS_ENABLED, enabled)


def get_reduce_motion() -> bool:
    """Si el usuario activó Reducir movimiento (detiene animaciones decorativas)."""
    return _get_bool(_KEY_REDUCE_MOTION, False)


def set_reduce_motion(enabled: bool) -> None:
    """Persiste la preferencia de reducir movimiento."""
    _set_bool(_KEY_REDUCE_MOTION, enabled)


def get_enhanced_focus() -> bool:
    """Preferencia de foco reforzado (2 px de acento)."""
    return _get_bool(_KEY_ENHANCED_FOCUS, False)


def set_enhanced_focus(enabled: bool) -> None:
    """Persiste la preferencia de foco reforzado."""
    _set_bool(_KEY_ENHANCED_FOCUS, enabled)


def get_high_contrast() -> bool:
    """Refuerza bordes estructurales y contornos de cristal para mayor contraste."""
    return _get_bool(_KEY_HIGH_CONTRAST, False)


def set_high_contrast(enabled: bool) -> None:
    """Persiste la preferencia de alto contraste."""
    _set_bool(_KEY_HIGH_CONTRAST, enabled)


def _coerce_scale(raw: Any, default: int, valid: tuple[int, ...]) -> int:
    if isinstance(raw, bool):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return val if val in valid else default


def get_ui_scale() -> int:
    """Escala de interfaz en porcentaje (80–150; por defecto 100)."""
    return _coerce_scale(load_settings().get(_KEY_UI_SCALE, 100), 100, VALID_UI_SCALES)


def set_ui_scale(scale: int) -> None:
    """Persiste la escala de interfaz."""
    with _LOCK:
        data = load_settings()
        data[_KEY_UI_SCALE] = _coerce_scale(scale, 100, VALID_UI_SCALES)
        save_settings(data)


def get_font_scale() -> int:
    """Escala tipográfica en porcentaje (90–130; por defecto 100)."""
    return _coerce_scale(load_settings().get(_KEY_FONT_SCALE, 100), 100, VALID_FONT_SCALES)


def set_font_scale(scale: int) -> None:
    """Persiste la escala tipográfica."""
    with _LOCK:
        data = load_settings()
        data[_KEY_FONT_SCALE] = _coerce_scale(scale, 100, VALID_FONT_SCALES)
        save_settings(data)


def get_custom_themes() -> list[dict[str, str]]:
    """Temas creados por el usuario (cuatro colores base cada uno)."""
    from ui.theme.custom import clean_theme

    raw = load_settings().get(_KEY_CUSTOM_THEMES)
    return [th for th in map(clean_theme, raw if isinstance(raw, list) else []) if th]


def save_custom_theme(theme: dict[str, str]) -> None:
    """Crea o reemplaza (por ``id``) un tema personalizado."""
    from ui.theme.custom import clean_theme

    cleaned = clean_theme(theme)
    if cleaned is None:
        raise ValueError("Tema personalizado incompleto")
    with _LOCK:
        themes = get_custom_themes()
        ids = [th["id"] for th in themes]
        if cleaned["id"] in ids:
            themes[ids.index(cleaned["id"])] = cleaned
        else:
            themes.append(cleaned)
        data = load_settings()
        data[_KEY_CUSTOM_THEMES] = themes
        save_settings(data)


def delete_custom_theme(theme_id: str) -> None:
    with _LOCK:
        themes = [th for th in get_custom_themes() if th["id"] != theme_id]
        data = load_settings()
        data[_KEY_CUSTOM_THEMES] = themes
        if data.get(_KEY_THEME) == theme_id:
            data[_KEY_THEME] = "sala"
        save_settings(data)


def _valid_themes() -> tuple[str, ...]:
    return (*VALID_THEMES, *(th["id"] for th in get_custom_themes()))


def get_theme() -> str:
    """Identificador del tema visual elegido ('system', 'sala', 'custom:…', etc.)."""
    return _get_choice(_KEY_THEME, "system", _valid_themes())


def set_theme(theme_id: str) -> None:
    """Persiste el tema visual elegido."""
    _set_choice(_KEY_THEME, theme_id, "system", _valid_themes())


def get_ui_radius_preset() -> str:
    """Preset de redondeado de bordes ('neo_ukiyo', 'soft' o 'round')."""
    return _get_choice(_KEY_UI_RADIUS_PRESET, "neo_ukiyo", VALID_UI_RADIUS_PRESETS)


def set_ui_radius_preset(preset: str) -> None:
    """Persiste el preset de redondeado de bordes."""
    _set_choice(_KEY_UI_RADIUS_PRESET, preset, "neo_ukiyo", VALID_UI_RADIUS_PRESETS)


def get_ui_surface_style() -> str:
    """Disposición de barra y paneles ('docked' o 'floating')."""
    raw = str(load_settings().get(_KEY_UI_SURFACE_STYLE) or "").strip().lower()
    if raw == "glass":
        return "floating"
    return raw if raw in VALID_UI_SURFACE_STYLES else "docked"


def set_ui_surface_style(style: str) -> None:
    """Persiste la disposición de barra y paneles ('docked' o 'floating')."""
    norm = str(style or "").strip().lower()
    if norm == "glass":
        norm = "floating"
    _set_choice(_KEY_UI_SURFACE_STYLE, norm, "docked", VALID_UI_SURFACE_STYLES)


def get_ui_glass_effect() -> bool:
    """Activa el acabado de cristal translúcido sobre barras, menús y avisos."""
    data = load_settings()
    if _KEY_UI_GLASS_EFFECT in data:
        return _coerce_bool(data.get(_KEY_UI_GLASS_EFFECT), False)
    return str(data.get(_KEY_UI_SURFACE_STYLE) or "").strip().lower() == "glass"


def set_ui_glass_effect(enabled: bool) -> None:
    """Persiste el acabado de cristal translúcido."""
    with _LOCK:
        data = load_settings()
        data[_KEY_UI_GLASS_EFFECT] = bool(enabled)
        save_settings(data)


def get_ui_glass_grain() -> str:
    """Textura de grano del cristal ('none', 'subtle' o 'acrylic')."""
    return _get_choice(_KEY_UI_GLASS_GRAIN, "none", VALID_UI_GLASS_GRAINS)


def set_ui_glass_grain(grain: str) -> None:
    """Persiste la textura de grano del cristal."""
    _set_choice(_KEY_UI_GLASS_GRAIN, grain, "none", VALID_UI_GLASS_GRAINS)


def get_ui_queue_overlay() -> bool:
    """En escritorio, el panel Cola/Letra tapa el contenido en vez de empujarlo."""
    return _coerce_bool(load_settings().get(_KEY_UI_QUEUE_OVERLAY), False)


def set_ui_queue_overlay(enabled: bool) -> None:
    """Persiste la disposición del panel Cola/Letra."""
    with _LOCK:
        data = load_settings()
        data[_KEY_UI_QUEUE_OVERLAY] = bool(enabled)
        save_settings(data)


def get_mobile_dock_joined() -> bool:
    """En móvil, une reproductor y navegación en una sola cápsula."""
    return _coerce_bool(load_settings().get(_KEY_MOBILE_DOCK_JOINED), False)


def set_mobile_dock_joined(enabled: bool) -> None:
    with _LOCK:
        data = load_settings()
        data[_KEY_MOBILE_DOCK_JOINED] = bool(enabled)
        save_settings(data)


def get_mobile_compact_nav_on_scroll() -> bool:
    """En móvil (flotante/cristal), compacta la barra inferior al desplazarse."""
    return _coerce_bool(load_settings().get(_KEY_MOBILE_COMPACT_NAV_SCROLL), True)


def set_mobile_compact_nav_on_scroll(enabled: bool) -> None:
    with _LOCK:
        data = load_settings()
        data[_KEY_MOBILE_COMPACT_NAV_SCROLL] = bool(enabled)
        save_settings(data)


def get_language() -> str:
    """Idioma preferido de la interfaz ('auto', 'es' o 'en')."""
    return normalize_language(str(load_settings().get(_KEY_LANGUAGE) or ""))


def set_language(lang: str) -> None:
    """Persiste el idioma preferido de la interfaz ('auto', 'es' o 'en')."""
    _set_choice(_KEY_LANGUAGE, normalize_language(lang), "auto", SUPPORTED_LANGUAGES)


def get_bg_texture() -> str:
    """Patrón de fondo (ver ``VALID_BG_TEXTURES``). Seigaiha ('sei') por defecto."""
    return _get_choice(_KEY_BG_TEXTURE, "sei", _VALID_BG_TEXTURES)


def set_bg_texture(texture: str) -> None:
    """Persiste la textura de fondo elegida."""
    _set_choice(_KEY_BG_TEXTURE, texture, "sei", _VALID_BG_TEXTURES)


def get_bg_texture_intensity() -> str:
    """Intensidad del patrón Seigaiha ('subtle', 'normal' o 'vivid')."""
    return _get_choice(_KEY_BG_TEXTURE_INTENSITY, "normal", _VALID_BG_TEXTURE_INTENSITIES)


def set_bg_texture_intensity(intensity: str) -> None:
    """Persiste la intensidad del patrón Seigaiha."""
    _set_choice(_KEY_BG_TEXTURE_INTENSITY, intensity, "normal", _VALID_BG_TEXTURE_INTENSITIES)


def get_bg_texture_opacity() -> float:
    """Devuelve la opacidad numérica para la intensidad de Seigaiha configurada."""
    return BG_TEXTURE_OPACITIES.get(get_bg_texture_intensity(), 0.34)


def get_home_show_releases() -> bool:
    """Si Inicio muestra la sección de Nuevos lanzamientos."""
    return _get_bool(_KEY_HOME_SHOW_RELEASES, True)


def set_home_show_releases(enabled: bool) -> None:
    """Persiste la visibilidad de Nuevos lanzamientos en Inicio."""
    _set_bool(_KEY_HOME_SHOW_RELEASES, enabled)


def get_explicit_badge_style() -> str:
    """Estilo de la etiqueta de contenido explícito ('hanko' o 'letter')."""
    return _get_choice(_KEY_EXPLICIT_BADGE_STYLE, "hanko", _VALID_EXPLICIT_BADGE_STYLES)


def set_explicit_badge_style(style: str) -> None:
    """Persiste el estilo de la etiqueta de contenido explícito."""
    _set_choice(_KEY_EXPLICIT_BADGE_STYLE, style, "hanko", _VALID_EXPLICIT_BADGE_STYLES)


def get_preferred_browser(platform: str | None = None) -> str:
    """Etiqueta del navegador/perfil preferido global o override por plataforma."""
    data = load_settings()
    if platform:
        raw_map = data.get(_KEY_PREFERRED_BROWSERS)
        if isinstance(raw_map, dict):
            return str(raw_map.get(platform) or "").strip()
        return ""
    return str(data.get(_KEY_PREFERRED_BROWSER) or "").strip()


def get_effective_preferred_browser(platform: str | None = None) -> str:
    """Resuelve el navegador preferido efectivo (override por plataforma → global)."""
    if platform:
        override = get_preferred_browser(platform)
        if override == "__auto__":
            return ""
        if override and override != "__global__":
            return override
    return get_preferred_browser()


def set_preferred_browser(browser_label: str, platform: str | None = None) -> None:
    """Persiste el navegador preferido global o el override/excepción por plataforma."""
    val = str(browser_label or "").strip()
    with _LOCK:
        data = load_settings()
        if platform:
            raw_map = data.get(_KEY_PREFERRED_BROWSERS)
            overrides = dict(raw_map) if isinstance(raw_map, dict) else {}
            if val and val != "__global__":
                overrides[platform] = val
            else:
                overrides.pop(platform, None)
            if overrides:
                data[_KEY_PREFERRED_BROWSERS] = overrides
            else:
                data.pop(_KEY_PREFERRED_BROWSERS, None)
        else:
            if val and val not in ("__auto__", "__global__"):
                data[_KEY_PREFERRED_BROWSER] = val
            else:
                data.pop(_KEY_PREFERRED_BROWSER, None)
        save_settings(data)


def get_library_sort_order() -> str:
    """Orden por defecto de estantes en Biblioteca ('recent', 'az' o 'za')."""
    return _get_choice(_KEY_LIBRARY_SORT_ORDER, "recent", _VALID_LIBRARY_SORT_ORDERS)


def set_library_sort_order(order: str) -> None:
    """Persiste el orden por defecto de estantes en Biblioteca."""
    _set_choice(_KEY_LIBRARY_SORT_ORDER, order, "recent", _VALID_LIBRARY_SORT_ORDERS)


_KEY_CLOSE_TO_TRAY = "close_to_tray"


def get_close_to_tray() -> bool:
    return _get_bool(_KEY_CLOSE_TO_TRAY, False)


def set_close_to_tray(enabled: bool) -> None:
    _set_bool(_KEY_CLOSE_TO_TRAY, enabled)


_KEY_BACKGROUND_SYNC = "background_sync"


def get_background_sync() -> bool:
    """Residente sin ventana que ejecuta las sincronizaciones automáticas."""
    return _get_bool(_KEY_BACKGROUND_SYNC, False)


def set_background_sync(enabled: bool) -> None:
    _set_bool(_KEY_BACKGROUND_SYNC, enabled)


def get_check_updates_on_start() -> bool:
    """Si debe buscar actualizaciones automáticamente al abrir (por defecto False)."""
    return _get_bool(_KEY_CHECK_UPDATES_ON_START, False)


def set_check_updates_on_start(enabled: bool) -> None:
    """Persiste si se comprueban actualizaciones al abrir."""
    _set_bool(_KEY_CHECK_UPDATES_ON_START, enabled)


_KEY_PROFILE_NICK = "profile_nick"
_KEY_PROFILE_AVATAR = "profile_avatar"
_KEY_HAPTIC_FEEDBACK = "haptic_feedback"
_KEY_SWIPE_ACTIONS = "swipe_actions"


def get_haptic_feedback() -> bool:
    """Si la respuesta háptica en móvil/Android está activa (por defecto True)."""
    return _get_bool(_KEY_HAPTIC_FEEDBACK, True)


def set_haptic_feedback(enabled: bool) -> None:
    """Persiste la preferencia de respuesta háptica en móvil."""
    _set_bool(_KEY_HAPTIC_FEEDBACK, enabled)


def get_swipe_actions() -> bool:
    """Si deslizar una canción añade a la cola o marca favorito (por defecto True)."""
    return _get_bool(_KEY_SWIPE_ACTIONS, True)


def set_swipe_actions(enabled: bool) -> None:
    """Persiste la preferencia de acciones al deslizar."""
    _set_bool(_KEY_SWIPE_ACTIONS, enabled)


def get_profile_nick() -> str:
    """Apodo o nick local del usuario (cadena vacía si no está definido)."""
    return str(load_settings().get(_KEY_PROFILE_NICK) or "").strip()


def set_profile_nick(nick: str) -> None:
    """Persiste el nick local del usuario (máximo 32 caracteres)."""
    clean = str(nick or "").strip()[:32]
    with _LOCK:
        data = load_settings()
        if clean:
            data[_KEY_PROFILE_NICK] = clean
        else:
            data.pop(_KEY_PROFILE_NICK, None)
        save_settings(data)


def get_profile_avatar() -> str:
    """Ruta local de la foto de perfil guardada (vacía si no existe en disco)."""
    raw = str(load_settings().get(_KEY_PROFILE_AVATAR) or "").strip()
    if raw and os.path.isfile(raw):
        return raw
    return ""


def set_profile_avatar(path: str) -> None:
    """Persiste la ruta de la foto de perfil local."""
    clean = str(path or "").strip()
    with _LOCK:
        data = load_settings()
        if clean:
            data[_KEY_PROFILE_AVATAR] = clean
        else:
            data.pop(_KEY_PROFILE_AVATAR, None)
        save_settings(data)


def save_profile_avatar_from_file(src_path: str) -> str:
    """Copia la imagen seleccionada a ``CONFIG_DIR/profile_avatar_<ts>.<ext>`` y la guarda."""
    import shutil

    src = Path(str(src_path or "").strip())
    if not src.is_file():
        return ""
    ext = src.suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".png"
    ensure_config_dir()
    dest = CONFIG_DIR / f"profile_avatar_{int(time.time() * 1000)}{ext}"
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    for old in CONFIG_DIR.glob("profile_avatar*"):
        if old != dest:
            try:
                old.unlink()
            except OSError:
                pass
    set_profile_avatar(str(dest))
    return str(dest)


def clear_profile_avatar() -> None:
    """Elimina la foto de perfil local y limpia la preferencia."""
    for old in CONFIG_DIR.glob("profile_avatar*"):
        try:
            old.unlink()
        except OSError:
            pass
    set_profile_avatar("")


_KEY_LIBRARY_PINNED = "library_pinned"
_KEY_PLAYLIST_COVERS = "playlist_custom_covers"
_MAX_LIBRARY_PINNED = 6


def _pin_key(platform: str, item_id: str) -> tuple[str, str]:
    return (str(platform or "").strip(), str(item_id or "").strip())


def get_pinned_library_items() -> list[dict[str, str]]:
    """Lista de playlists/álbumes fijados en Biblioteca → Inicio (máx. 6)."""
    raw = load_settings().get(_KEY_LIBRARY_PINNED)
    if not isinstance(raw, list):
        return []
    out: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        plat, iid = _pin_key(entry.get("platform", ""), entry.get("id", ""))
        if not plat or not iid or (plat, iid) in seen:
            continue
        seen.add((plat, iid))
        out.append(
            {
                "platform": plat,
                "id": iid,
                "name": str(entry.get("name") or "").strip(),
                "cover_url": str(entry.get("cover_url") or "").strip(),
                "kind": str(entry.get("kind") or "playlist").strip() or "playlist",
            }
        )
        if len(out) >= _MAX_LIBRARY_PINNED:
            break
    return out


def is_library_item_pinned(platform: str, item_id: str) -> bool:
    target = _pin_key(platform, item_id)
    if not target[0] or not target[1]:
        return False
    return any(_pin_key(it["platform"], it["id"]) == target for it in get_pinned_library_items())


def toggle_pinned_library_item(
    platform: str,
    item_id: str,
    *,
    name: str = "",
    cover_url: str = "",
    kind: str = "playlist",
) -> bool:
    """Fija o desfija un elemento en Biblioteca → Inicio. Devuelve True si quedó fijado."""
    plat, iid = _pin_key(platform, item_id)
    if not plat or not iid:
        return False
    with _LOCK:
        items = get_pinned_library_items()
        filtered = [it for it in items if _pin_key(it["platform"], it["id"]) != (plat, iid)]
        if len(filtered) < len(items):
            new_items = filtered
            pinned = False
        else:
            new_entry = {
                "platform": plat,
                "id": iid,
                "name": str(name or "").strip(),
                "cover_url": str(cover_url or "").strip(),
                "kind": str(kind or "playlist").strip() or "playlist",
            }
            new_items = [new_entry, *filtered][:_MAX_LIBRARY_PINNED]
            pinned = True
        data = load_settings()
        if new_items:
            data[_KEY_LIBRARY_PINNED] = new_items
        else:
            data.pop(_KEY_LIBRARY_PINNED, None)
        save_settings(data)
    return pinned


def _cover_map_key(platform: str, playlist_id: str) -> str:
    return f"{str(platform or '').strip()}|{str(playlist_id or '').strip()}"


def get_playlist_custom_cover(platform: str, playlist_id: str) -> str:
    """Devuelve la ruta local de portada personalizada para una playlist si existe en disco."""
    key = _cover_map_key(platform, playlist_id)
    if key == "|":
        return ""
    raw = load_settings().get(_KEY_PLAYLIST_COVERS)
    if not isinstance(raw, dict):
        return ""
    path = str(raw.get(key) or "").strip()
    if path and os.path.isfile(path):
        return path
    return ""


def save_playlist_cover_from_file(platform: str, playlist_id: str, src_path: str) -> str:
    """Copia una imagen elegida a ``CONFIG_DIR/playlist_covers/`` y la asocia a la playlist."""
    import hashlib
    import shutil

    key = _cover_map_key(platform, playlist_id)
    src = Path(str(src_path or "").strip())
    if key == "|" or not src.is_file():
        return ""
    ext = src.suffix.lower()
    if ext not in (".png", ".jpg", ".jpeg", ".webp"):
        ext = ".png"
    ensure_config_dir()
    covers_dir = CONFIG_DIR / "playlist_covers"
    covers_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
    dest = covers_dir / f"pl_{digest}_{int(time.time() * 1000)}{ext}"
    if src.resolve() != dest.resolve():
        shutil.copy2(src, dest)
    for old in covers_dir.glob(f"pl_{digest}_*"):
        if old != dest:
            try:
                old.unlink()
            except OSError:
                pass
    with _LOCK:
        data = load_settings()
        mapping = dict(data.get(_KEY_PLAYLIST_COVERS) or {}) if isinstance(data.get(_KEY_PLAYLIST_COVERS), dict) else {}
        mapping[key] = str(dest)
        data[_KEY_PLAYLIST_COVERS] = mapping
        save_settings(data)
    return str(dest)


def clear_playlist_custom_cover(platform: str, playlist_id: str) -> None:
    """Elimina la portada local personalizada asociada a una playlist."""
    key = _cover_map_key(platform, playlist_id)
    if key == "|":
        return
    with _LOCK:
        data = load_settings()
        mapping = dict(data.get(_KEY_PLAYLIST_COVERS) or {}) if isinstance(data.get(_KEY_PLAYLIST_COVERS), dict) else {}
        old_path = str(mapping.pop(key, "") or "").strip()
        if mapping:
            data[_KEY_PLAYLIST_COVERS] = mapping
        else:
            data.pop(_KEY_PLAYLIST_COVERS, None)
        save_settings(data)
    if old_path and os.path.isfile(old_path):
        try:
            os.unlink(old_path)
        except OSError:
            pass


_KEY_LIBRARY_HOME_MENU = "library_home_menu"

DEFAULT_LIBRARY_HOME_MENU: tuple[str, ...] = (
    "playlists",
    "artists",
    "albums",
    "genres",
    "years",
    "favorite_songs",
    "downloads",
    "local",
)


def get_library_home_menu() -> list[dict[str, Any]]:
    """Orden y visibilidad de accesos en Biblioteca → Inicio (estilo Apple Music)."""
    raw = load_settings().get(_KEY_LIBRARY_HOME_MENU)
    valid = set(DEFAULT_LIBRARY_HOME_MENU)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(raw, list):
        for entry in raw:
            if not isinstance(entry, dict):
                continue
            item_id = str(entry.get("id") or "").strip()
            if item_id not in valid or item_id in seen:
                continue
            seen.add(item_id)
            out.append({"id": item_id, "visible": bool(entry.get("visible", True))})
    for item_id in DEFAULT_LIBRARY_HOME_MENU:
        if item_id not in seen:
            out.append({"id": item_id, "visible": True})
    return out


def set_library_home_menu(entries: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Guarda orden y visibilidad del menú de Biblioteca → Inicio (``None`` restablece)."""
    valid = set(DEFAULT_LIBRARY_HOME_MENU)
    with _LOCK:
        data = load_settings()
        if not entries:
            data.pop(_KEY_LIBRARY_HOME_MENU, None)
            save_settings(data)
            return [{"id": i, "visible": True} for i in DEFAULT_LIBRARY_HOME_MENU]
        clean: list[dict[str, Any]] = []
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            item_id = str(entry.get("id") or "").strip()
            if item_id not in valid or item_id in seen:
                continue
            seen.add(item_id)
            clean.append({"id": item_id, "visible": bool(entry.get("visible", True))})
        for item_id in DEFAULT_LIBRARY_HOME_MENU:
            if item_id not in seen:
                clean.append({"id": item_id, "visible": True})
        data[_KEY_LIBRARY_HOME_MENU] = clean
        save_settings(data)
        return clean


def get_signed_out_platforms() -> set[str]:
    """Plataformas donde el usuario cerró sesión explícitamente."""
    raw = load_settings().get(_KEY_SIGNED_OUT_PLATFORMS)
    if not isinstance(raw, list):
        return set()
    return {str(p).strip() for p in raw if isinstance(p, str) and p.strip()}


def is_platform_signed_out(platform: str) -> bool:
    """Indica si ``platform`` fue desconectada manualmente por el usuario."""
    key = str(platform or "").strip()
    if not key:
        return False
    return key in get_signed_out_platforms()


def set_platform_signed_out(platform: str, signed_out: bool) -> None:
    """Recuerda o limpia el cierre de sesión manual de ``platform``."""
    key = str(platform or "").strip()
    if not key:
        return
    with _LOCK:
        data = load_settings()
        raw = data.get(_KEY_SIGNED_OUT_PLATFORMS)
        current = {str(p).strip() for p in raw if isinstance(p, str) and p.strip()} if isinstance(raw, list) else set()
        if signed_out:
            if key in current:
                return
            current.add(key)
        else:
            if key not in current:
                return
            current.discard(key)
        if current:
            data[_KEY_SIGNED_OUT_PLATFORMS] = sorted(current)
        else:
            data.pop(_KEY_SIGNED_OUT_PLATFORMS, None)
        save_settings(data)
