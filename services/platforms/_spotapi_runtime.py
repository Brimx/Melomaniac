"""services/platforms/_spotapi_runtime.py — Ajustes de SpotAPI en tiempo de ejecución.

SpotAPI firma el acceso con la hora local y descarga ~75 archivos JS en serie en
cada arranque para extraer unos 180 identificadores de operación.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from types import SimpleNamespace

from services.authentication import CONFIG_DIR, ensure_config_dir

HASHES_JSON = CONFIG_DIR / "spotify_hashes.json"
# Archivos estáticos de CDN: no cuentan para los límites de la API de Spotify.
_ASSET_WORKERS = 6
# Los códigos de acceso cambian cada 30 s; por debajo no compensa corregir.
_MIN_CLOCK_OFFSET_S = 30
_HASH_RE = re.compile(r'"[A-Za-z0-9_]+","(?:query|mutation)","[0-9a-f]{64}"')

_clock_offset = 0.0
_clock_lock = threading.Lock()


def _measure_clock_offset() -> float:
    """Segundos que hay que sumar al reloj local para obtener la hora de Spotify."""
    import httpx

    from core.platform import shared_httpx_verify

    response = httpx.head("https://open.spotify.com", timeout=5, verify=shared_httpx_verify())
    return parsedate_to_datetime(response.headers["date"]).timestamp() - time.time()


def _correct_clock_offset() -> bool:
    """Actualiza el desfase; ``True`` si cambió lo bastante para reintentar."""
    global _clock_offset
    try:
        measured = _measure_clock_offset()
    except Exception:  # noqa: BLE001 - sin medida se conserva el error original
        return False
    if abs(measured) < _MIN_CLOCK_OFFSET_S:
        measured = 0.0
    with _clock_lock:
        if abs(measured - _clock_offset) < _MIN_CLOCK_OFFSET_S:
            return False
        _clock_offset = measured
    if measured:
        print(f"[Spotify] El reloj del sistema difiere {-measured / 60:+.0f} min; se usa la hora del servidor.")
    return True


def compact_hashes(source: str) -> str:
    """Conserva solo los identificadores que consulta ``BaseClient.part_hash``."""
    return ",".join(dict.fromkeys(_HASH_RE.findall(source)))


def _load_hashes(js_pack: str) -> str:
    try:
        saved = json.loads(HASHES_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    if not isinstance(saved, dict) or saved.get("js_pack") != js_pack:
        return ""
    return compact_hashes(str(saved.get("hashes") or ""))


def _save_hashes(js_pack: str, hashes: str) -> None:
    tmp = HASHES_JSON.with_suffix(f".{threading.get_ident()}.tmp")
    try:
        ensure_config_dir()
        tmp.write_text(json.dumps({"js_pack": js_pack, "hashes": hashes}), encoding="utf-8")
        os.replace(tmp, HASHES_JSON)
    except OSError:
        tmp.unlink(missing_ok=True)


def install(client_module) -> None:
    """Aplica los ajustes a ``spotapi.client`` una sola vez."""
    base_cls = getattr(client_module, "BaseClient", None)
    if base_cls is None or getattr(base_cls, "_melomaniac_runtime", False):
        return
    original_auth = base_cls._get_auth_vars
    original_totp = client_module.pyotp.TOTP

    class _ServerTimeTOTP(original_totp):
        def now(self) -> str:
            return self.at(int(time.time() + _clock_offset))

    def _get_auth_vars(self) -> None:
        previous = self.access_token_expires_at_ms
        try:
            original_auth(self)
        except Exception:  # el tipo depende del transporte y de quién abrió la sesión
            if not _correct_clock_offset():
                raise
            original_auth(self)
        if _clock_offset and self.access_token_expires_at_ms != previous:
            # SpotAPI compara la caducidad con el reloj local.
            self.access_token_expires_at_ms -= _clock_offset * 1000

    def get_sha256_hash(self) -> None:
        if self.js_pack is client_module._Undefined:
            self.get_session()
        js_pack = str(self.js_pack)
        cached = _load_hashes(js_pack)
        if cached:
            self.raw_hashes = cached
            return

        def download(url: str) -> str:
            resp = self.client.get(url)
            if resp.fail:
                raise client_module.BaseClientError("Could not get general hashes", error=resp.error.string)
            return str(resp.response)

        main = download(js_pack)
        names, chunk_hashes = client_module.extract_mappings(main)
        urls = [
            f"https://open.spotifycdn.com/cdn/build/web-player/{chunk}"
            for chunk in client_module.combine_chunks(chunk_hashes, names)
        ]
        with ThreadPoolExecutor(max_workers=_ASSET_WORKERS, thread_name_prefix="spotify-js") as pool:
            hashes = ",".join(filter(None, map(compact_hashes, [main, *pool.map(download, urls)])))
        if not hashes:
            raise client_module.BaseClientError("Could not get general hashes")
        self.raw_hashes = hashes
        _save_hashes(js_pack, hashes)

    client_module.pyotp = SimpleNamespace(TOTP=_ServerTimeTOTP)
    base_cls._get_auth_vars = _get_auth_vars
    base_cls.get_sha256_hash = get_sha256_hash
    base_cls._melomaniac_runtime = True
