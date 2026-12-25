"""services/audio_extensions.py — Instalador y resolvedor multi-endpoint de extensiones.

Gestiona extensiones declarativas (``manifest.json``) instaladas manualmente por
el usuario en ``CONFIG_DIR/extensions/<id>/``:
- Sin URLs de terceros ni catálogos externos hardcodeados en el core.
- Sin ejecución de código arbitrario ni binarios (funciona igual en escritorio
  y en Android).
- Pool de endpoints con failover automático, caché TTL para ``endpoints_url``,
  cooldown por instancia caída y rechazo inmediato de páginas HTML/Cloudflare.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time
from typing import Any
from urllib.parse import urlencode
import zipfile

import httpx

from core.audio_extensions import (
    AudioExtensionManifest,
    HttpStepSpec,
    ResolvedExtensionStream,
    extract_json_path,
    infer_lossless,
    parse_extension_manifest,
    pick_best_match,
    render_template,
    validate_endpoint_url,
)
from core.config import APP_VERSION, REPO_URL
from core.platform import shared_httpx_verify
from engine.download_matching import _recording_qualifiers
from engine.normalizer import clean_metadata, core_title, normalize_isrc
from services.authentication import CONFIG_DIR, ensure_config_dir

logger = logging.getLogger(__name__)

MAX_EXTENSION_PACKAGE_BYTES: int = 2 * 1024 * 1024  # 2 MiB (solo manifiestos/datos)
COOLDOWN_ERROR_S: float = 30.0
COOLDOWN_HTML_S: float = 60.0
COOLDOWN_RATE_LIMIT_S: float = 60.0

_FORBIDDEN_ZIP_SUFFIXES = frozenset(
    {
        ".py", ".pyc", ".pyd", ".pyo",
        ".so", ".dll", ".dylib", ".exe",
        ".bat", ".cmd", ".ps1", ".sh", ".bash",
        ".js", ".mjs", ".cjs", ".jar", ".dex", ".apk",
    }
)
_ALLOWED_ZIP_SUFFIXES = frozenset({".json", ".md", ".txt", ".png", ".jpg", ".jpeg", ".webp", ".svg"})


@dataclass(frozen=True)
class ExtensionInstallResult:
    ok: bool
    manifest: AudioExtensionManifest | None = None
    path: str = ""
    error: str = ""


def extensions_dir(base_dir: Path | str | None = None) -> Path:
    """Directorio gestionado donde viven las extensiones del usuario."""
    if base_dir is not None:
        return Path(base_dir)
    return Path(CONFIG_DIR) / "extensions"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest().lower()


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / f".{target.name}.{os.getpid()}.tmp"
    text = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def list_installed_extensions(
    base_dir: Path | str | None = None,
) -> list[AudioExtensionManifest]:
    """Lista todas las extensiones válidas ordenadas por ``(priority, id)``."""
    root = extensions_dir(base_dir)
    if not root.is_dir():
        return []
    found: list[AudioExtensionManifest] = []
    for entry in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if not entry.is_dir():
            continue
        mf_path = entry / "manifest.json"
        if not mf_path.is_file():
            continue
        try:
            raw = json.loads(mf_path.read_text(encoding="utf-8"))
            found.append(parse_extension_manifest(raw))
        except Exception as exc:
            logger.warning("Extensión ignorada en %s: %s", mf_path, exc)
    found.sort(key=lambda m: (m.priority, m.id))
    return found


def has_lossless_extension(base_dir: Path | str | None = None) -> bool:
    """True si existe al menos una extensión habilitada con capacidad lossless."""
    return any(
        ext.enabled and ext.supports_quality("lossless")
        for ext in list_installed_extensions(base_dir)
    )


def has_download_extension(base_dir: Path | str | None = None) -> bool:
    """True si existe al menos una extensión habilitada con capacidad de descarga."""
    return any(
        ext.enabled and ext.supports_capability("download")
        for ext in list_installed_extensions(base_dir)
    )


def _update_manifest_fields(
    ext_id: str,
    *,
    base_dir: Path | str | None = None,
    **changes: Any,
) -> AudioExtensionManifest | None:
    mf_path = extensions_dir(base_dir) / str(ext_id or "").strip().lower() / "manifest.json"
    if not mf_path.is_file():
        return None
    raw = json.loads(mf_path.read_text(encoding="utf-8"))
    manifest = parse_extension_manifest(raw)
    updated = replace(manifest, **changes)
    _atomic_write_json(mf_path, updated.to_dict())
    return updated


def set_extension_enabled(
    ext_id: str,
    enabled: bool,
    *,
    base_dir: Path | str | None = None,
) -> AudioExtensionManifest | None:
    return _update_manifest_fields(ext_id, base_dir=base_dir, enabled=bool(enabled))


def set_extension_priority(
    ext_id: str,
    priority: int,
    *,
    base_dir: Path | str | None = None,
) -> AudioExtensionManifest | None:
    clamped = max(0, min(9999, int(priority)))
    return _update_manifest_fields(ext_id, base_dir=base_dir, priority=clamped)


def uninstall_extension(
    ext_id: str,
    *,
    base_dir: Path | str | None = None,
) -> bool:
    """Elimina la carpeta de una extensión instalada."""
    safe_id = str(ext_id or "").strip().lower()
    if not safe_id or "/" in safe_id or "\\" in safe_id or ".." in safe_id:
        return False
    target = extensions_dir(base_dir) / safe_id
    if not target.is_dir():
        return False
    shutil.rmtree(target)
    return True


def _install_from_bytes(
    data: bytes,
    filename: str,
    *,
    expected_sha256: str = "",
    source_url: str = "",
    base_dir: Path | str | None = None,
) -> ExtensionInstallResult:
    if not data:
        return ExtensionInstallResult(ok=False, error="El archivo de extensión está vacío.")
    if len(data) > MAX_EXTENSION_PACKAGE_BYTES:
        return ExtensionInstallResult(
            ok=False,
            error=f"El paquete supera el límite seguro de {MAX_EXTENSION_PACKAGE_BYTES // (1024 * 1024)} MB.",
        )

    actual_sha = _sha256_bytes(data)
    want_sha = str(expected_sha256 or "").strip().lower()
    if want_sha and actual_sha != want_sha:
        return ExtensionInstallResult(
            ok=False,
            error="SHA-256 no coincide con el esperado.",
        )

    is_zip = filename.lower().endswith(".zip") or data[:4] == b"PK\x03\x04"
    extra_assets: dict[str, bytes] = {}
    if is_zip:
        try:
            with tempfile.TemporaryFile() as fh:
                fh.write(data)
                fh.seek(0)
                with zipfile.ZipFile(fh, "r") as zf:
                    manifest_bytes: bytes | None = None
                    total_uncompressed = 0
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        norm_name = info.filename.replace("\\", "/")
                        parts = [p for p in norm_name.split("/") if p and p != "."]
                        if norm_name.startswith("/") or ".." in parts or not parts:
                            return ExtensionInstallResult(
                                ok=False,
                                error="Archivo zip rechazado: contiene rutas fuera del destino.",
                            )
                        base_name = parts[-1]
                        suffix = Path(base_name).suffix.lower()
                        if suffix in _FORBIDDEN_ZIP_SUFFIXES or suffix not in _ALLOWED_ZIP_SUFFIXES:
                            return ExtensionInstallResult(
                                ok=False,
                                error=f"Archivo no permitido en extensión declarativa: {base_name}",
                            )
                        total_uncompressed += info.file_size
                        if total_uncompressed > MAX_EXTENSION_PACKAGE_BYTES:
                            return ExtensionInstallResult(
                                ok=False,
                                error="El contenido descomprimido supera el límite permitido.",
                            )
                        content = zf.read(info)
                        if base_name.lower() == "manifest.json" and manifest_bytes is None:
                            manifest_bytes = content
                        else:
                            extra_assets[base_name] = content
        except zipfile.BadZipFile:
            return ExtensionInstallResult(ok=False, error="El archivo zip está dañado o es inválido.")
        if manifest_bytes is None:
            return ExtensionInstallResult(
                ok=False,
                error="El paquete zip no contiene un archivo manifest.json.",
            )
        raw_text = manifest_bytes.decode("utf-8", errors="strict")
    else:
        try:
            raw_text = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            return ExtensionInstallResult(ok=False, error="El manifiesto no es texto UTF-8 válido.")

    try:
        raw_json = json.loads(raw_text)
        manifest = parse_extension_manifest(raw_json)
    except Exception as exc:
        return ExtensionInstallResult(ok=False, error=f"Manifiesto inválido: {exc}")

    if source_url:
        manifest = replace(manifest, source_url=validate_endpoint_url(source_url))
    manifest = replace(manifest, sha256=actual_sha)

    if base_dir is None:
        ensure_config_dir()
    dest_dir = extensions_dir(base_dir) / manifest.id
    dest_dir.mkdir(parents=True, exist_ok=True)
    for asset_name, asset_bytes in extra_assets.items():
        asset_path = dest_dir / asset_name
        tmp_asset = dest_dir / f".{asset_name}.{os.getpid()}.tmp"
        tmp_asset.write_bytes(asset_bytes)
        os.replace(tmp_asset, asset_path)
    mf_path = dest_dir / "manifest.json"
    _atomic_write_json(mf_path, manifest.to_dict())
    return ExtensionInstallResult(ok=True, manifest=manifest, path=str(mf_path))


def install_extension_from_file(
    src_path: Path | str,
    *,
    expected_sha256: str = "",
    base_dir: Path | str | None = None,
) -> ExtensionInstallResult:
    """Instala una extensión declarativa desde un ``manifest.json`` o ``.zip`` local."""
    path = Path(src_path)
    if not path.is_file():
        return ExtensionInstallResult(ok=False, error=f"Archivo no encontrado: {path}")
    try:
        data = path.read_bytes()
    except OSError as exc:
        return ExtensionInstallResult(ok=False, error=f"No se pudo leer el archivo: {exc}")
    return _install_from_bytes(
        data,
        path.name,
        expected_sha256=expected_sha256,
        base_dir=base_dir,
    )


async def install_extension_from_url(
    url: str,
    *,
    expected_sha256: str = "",
    timeout_s: float = 20.0,
    transport: httpx.AsyncBaseTransport | None = None,
    base_dir: Path | str | None = None,
) -> ExtensionInstallResult:
    """Descarga, valida e instala una extensión declarativa desde una URL externa."""
    try:
        safe_url = validate_endpoint_url(url)
    except ValueError as exc:
        return ExtensionInstallResult(ok=False, error=str(exc))

    headers = {"User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})"}
    try:
        async with httpx.AsyncClient(
            timeout=timeout_s,
            follow_redirects=True,
            headers=headers,
            transport=transport,
            verify=shared_httpx_verify(),
        ) as client:
            async with client.stream("GET", safe_url) as resp:
                if resp.status_code != 200:
                    return ExtensionInstallResult(
                        ok=False,
                        error=f"La URL devolvió HTTP {resp.status_code}.",
                    )
                if _is_html_headers(resp.headers):
                    return ExtensionInstallResult(
                        ok=False,
                        error="La URL devolvió HTML en lugar de un manifiesto JSON o paquete zip.",
                    )
                buf = bytearray()
                async for chunk in resp.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > MAX_EXTENSION_PACKAGE_BYTES:
                        return ExtensionInstallResult(
                            ok=False,
                            error="La descarga supera el límite permitido para una extensión.",
                        )
    except Exception as exc:
        return ExtensionInstallResult(ok=False, error=f"Error al descargar la extensión: {exc}")

    filename = Path(safe_url.split("?", 1)[0]).name or "manifest.json"
    return _install_from_bytes(
        bytes(buf),
        filename,
        expected_sha256=expected_sha256,
        source_url=safe_url,
        base_dir=base_dir,
    )


def _is_html_headers(headers: Any) -> bool:
    ctype = str(headers.get("content-type") or "").lower()
    return "text/html" in ctype or "application/xhtml" in ctype


def _is_html_response(resp: httpx.Response) -> bool:
    if _is_html_headers(resp.headers):
        return True
    sample = (resp.content[:128] or b"").lstrip().lower()
    return sample.startswith((b"<!doctype html", b"<html", b"<!--"))


def _safe_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        num = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return num if num > 0 else None


class ExtensionStreamResolver:
    """Ejecuta extensiones declarativas con pool de endpoints y failover anti-HTML."""

    def __init__(self, *, base_dir: Path | str | None = None) -> None:
        self._base_dir = base_dir
        self._lock = threading.Lock()
        self._cooldowns: dict[str, float] = {}
        self._remote_pools: dict[str, tuple[float, tuple[str, ...]]] = {}

    def _in_cooldown(self, endpoint: str, *, now: float | None = None) -> bool:
        ts = time.monotonic() if now is None else now
        with self._lock:
            until = self._cooldowns.get(endpoint, 0.0)
            if until <= ts:
                self._cooldowns.pop(endpoint, None)
                return False
            return True

    def _penalize(self, endpoint: str, seconds: float) -> None:
        until = time.monotonic() + max(1.0, float(seconds))
        with self._lock:
            self._cooldowns[endpoint] = until

    def clear_state(self) -> None:
        with self._lock:
            self._cooldowns.clear()
            self._remote_pools.clear()

    def _endpoints_for(
        self,
        manifest: AudioExtensionManifest,
        client: httpx.Client,
        *,
        timeout_s: float,
    ) -> list[str]:
        urls: list[str] = list(manifest.endpoints)
        if manifest.endpoints_url:
            now = time.monotonic()
            cached: tuple[str, ...] | None = None
            with self._lock:
                entry = self._remote_pools.get(manifest.id)
                if entry and entry[0] > now:
                    cached = entry[1]
            if cached is None:
                fetched: list[str] = []
                try:
                    resp = client.get(
                        manifest.endpoints_url,
                        headers=manifest.headers,
                        timeout=min(timeout_s, 5.0),
                    )
                    if resp.status_code == 200 and not _is_html_response(resp):
                        payload = resp.json()
                        raw_list = extract_json_path(payload, manifest.endpoints_json_path)
                        if isinstance(raw_list, list):
                            for item in raw_list:
                                raw_u = item.get("url") if isinstance(item, dict) else item
                                try:
                                    fetched.append(validate_endpoint_url(str(raw_u or "")))
                                except ValueError:
                                    continue
                except Exception:
                    fetched = []
                cached = tuple(dict.fromkeys(fetched))
                with self._lock:
                    self._remote_pools[manifest.id] = (now + manifest.endpoints_ttl_s, cached)
            for u in cached:
                if u not in urls:
                    urls.append(u)
        return urls

    def _run_json_step(
        self,
        client: httpx.Client,
        endpoint: str,
        step: HttpStepSpec,
        base_headers: dict[str, str],
        variables: dict[str, str],
        *,
        timeout_s: float,
    ) -> tuple[Any | None, float]:
        """Ejecuta un paso HTTP JSON; devuelve ``(json_data, cooldown_s_si_fallo)``."""
        rel_path = render_template(step.path, variables, url_encode=True)
        url = f"{endpoint.rstrip('/')}{rel_path}"
        params = {
            k: render_template(v, variables, url_encode=False)
            for k, v in step.query.items()
        }
        headers = {
            "Accept": "application/json",
            "User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})",
            **base_headers,
            **step.headers,
        }
        eff_timeout = min(float(timeout_s), float(step.timeout_s))
        try:
            if step.method == "POST":
                body = {
                    k: (render_template(v, variables) if isinstance(v, str) else v)
                    for k, v in step.body.items()
                }
                resp = client.post(url, params=params, json=body, headers=headers, timeout=eff_timeout)
            else:
                if params:
                    sep = "&" if "?" in url else "?"
                    url = f"{url}{sep}{urlencode(params)}"
                resp = client.get(url, headers=headers, timeout=eff_timeout)
        except Exception:
            return None, COOLDOWN_ERROR_S

        if resp.status_code == 429:
            return None, COOLDOWN_RATE_LIMIT_S
        if resp.status_code >= 500:
            return None, COOLDOWN_ERROR_S
        if _is_html_response(resp):
            return None, COOLDOWN_HTML_S
        if resp.status_code == 404:
            # 404 = pista ausente en el catálogo; el endpoint está sano.
            return None, 0.0
        if resp.status_code != 200:
            return None, COOLDOWN_ERROR_S
        try:
            return resp.json(), 0.0
        except Exception:
            return None, COOLDOWN_HTML_S

    def _verify_audio_url(
        self,
        client: httpx.Client,
        stream_url: str,
        headers: dict[str, str],
        *,
        timeout_s: float,
    ) -> tuple[bool, float]:
        """Comprueba que la URL final responda 2xx sin ser página HTML/Cloudflare."""
        req_headers = {
            "User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})",
            **headers,
        }
        try:
            resp = client.head(stream_url, headers=req_headers, timeout=min(timeout_s, 4.0))
            if resp.status_code == 405:
                resp = client.get(
                    stream_url,
                    headers={**req_headers, "Range": "bytes=0-63"},
                    timeout=min(timeout_s, 4.0),
                )
        except Exception:
            return False, COOLDOWN_ERROR_S
        if resp.status_code == 429:
            return False, COOLDOWN_RATE_LIMIT_S
        if resp.status_code >= 500:
            return False, COOLDOWN_ERROR_S
        if _is_html_headers(resp.headers):
            return False, COOLDOWN_HTML_S
        if resp.status_code not in (200, 206):
            return False, COOLDOWN_ERROR_S
        if resp.content and _is_html_response(resp):
            return False, COOLDOWN_HTML_S
        return True, 0.0

    def _try_extension_endpoint(
        self,
        client: httpx.Client,
        manifest: AudioExtensionManifest,
        endpoint: str,
        track: Any,
        quality: str,
        *,
        timeout_s: float,
        verify_stream: bool,
    ) -> ResolvedExtensionStream | None:
        title = str(getattr(track, "name", "") or "").strip()
        artist = str(getattr(track, "artist", "") or "").strip()
        isrc = normalize_isrc(str(getattr(track, "isrc", "") or "")) or ""
        dur_ms = int(getattr(track, "duration_ms", 0) or 0)
        clean_t, clean_a = clean_metadata(title, artist)
        search_t = title if _recording_qualifiers(title) else core_title(clean_t)
        lead_a = next((p.strip() for p in clean_a.split(",") if p.strip()), clean_a)
        variables: dict[str, str] = {
            "isrc": isrc,
            "title": search_t or title,
            "artist": lead_a or artist,
            "query": f"{lead_a or artist} {search_t or title}".strip(),
            "quality": manifest.map_quality(quality),
            "duration_ms": str(dur_ms),
            "duration_s": str(dur_ms // 1000 if dur_ms else 0),
            "id": "",
        }

        matched_id = ""
        if manifest.match_isrc is not None and isrc:
            data, pen = self._run_json_step(
                client, endpoint, manifest.match_isrc, manifest.headers, variables, timeout_s=timeout_s
            )
            if pen > 0:
                self._penalize(endpoint, pen)
                return None
            if data is not None:
                raw_items = extract_json_path(data, manifest.match_isrc.items_path)
                items = raw_items if isinstance(raw_items, list) else ([raw_items] if isinstance(raw_items, dict) else [])
                hit = pick_best_match(items, track, manifest.match_isrc, tolerance_s=manifest.duration_tolerance_s)
                if hit:
                    matched_id = hit["id"]

        if not matched_id and manifest.match_query is not None:
            data, pen = self._run_json_step(
                client, endpoint, manifest.match_query, manifest.headers, variables, timeout_s=timeout_s
            )
            if pen > 0:
                self._penalize(endpoint, pen)
                return None
            if data is not None:
                raw_items = extract_json_path(data, manifest.match_query.items_path)
                items = raw_items if isinstance(raw_items, list) else ([raw_items] if isinstance(raw_items, dict) else [])
                hit = pick_best_match(items, track, manifest.match_query, tolerance_s=manifest.duration_tolerance_s)
                if hit:
                    matched_id = hit["id"]

        if (manifest.match_isrc is not None or manifest.match_query is not None) and not matched_id:
            return None

        variables["id"] = matched_id
        res_data, pen = self._run_json_step(
            client, endpoint, manifest.resolve, manifest.headers, variables, timeout_s=timeout_s
        )
        if pen > 0:
            self._penalize(endpoint, pen)
            return None
        if res_data is None:
            return None

        raw_url = str(extract_json_path(res_data, manifest.resolve.url_path) or "").strip()
        if not raw_url:
            return None
        if raw_url.startswith("/"):
            raw_url = f"{endpoint.rstrip('/')}{raw_url}"
        try:
            stream_url = validate_endpoint_url(raw_url)
        except ValueError:
            self._penalize(endpoint, COOLDOWN_ERROR_S)
            return None

        stream_headers = dict(manifest.headers)
        if manifest.resolve.headers_path:
            extra_hdrs = extract_json_path(res_data, manifest.resolve.headers_path)
            if isinstance(extra_hdrs, dict):
                for k, v in extra_hdrs.items():
                    key = str(k or "").strip()
                    if key and "\r" not in key and "\n" not in key:
                        stream_headers[key] = str(v or "").strip()

        if verify_stream:
            ok, pen = self._verify_audio_url(client, stream_url, stream_headers, timeout_s=timeout_s)
            if not ok:
                if pen > 0:
                    self._penalize(endpoint, pen)
                return None

        container = (
            str(extract_json_path(res_data, manifest.resolve.container_path) or "").strip().lower().lstrip(".")
            if manifest.resolve.container_path
            else ""
        ) or manifest.resolve.default_container or "flac"
        codec = (
            str(extract_json_path(res_data, manifest.resolve.codec_path) or "").strip().lower()
            if manifest.resolve.codec_path
            else ""
        ) or manifest.resolve.default_codec or container
        abr = (
            _safe_int(extract_json_path(res_data, manifest.resolve.bitrate_path))
            if manifest.resolve.bitrate_path
            else None
        )
        asr = (
            _safe_int(extract_json_path(res_data, manifest.resolve.sample_rate_path))
            if manifest.resolve.sample_rate_path
            else None
        )
        bit_depth = (
            _safe_int(extract_json_path(res_data, manifest.resolve.bit_depth_path))
            if manifest.resolve.bit_depth_path
            else None
        )
        explicit_lossless = (
            extract_json_path(res_data, manifest.resolve.lossless_path)
            if manifest.resolve.lossless_path
            else None
        )
        is_lossless = infer_lossless(container, explicit_lossless, manifest.resolve.default_lossless)

        return ResolvedExtensionStream(
            url=stream_url,
            ext=container,
            acodec=codec,
            abr=abr,
            asr=asr,
            bit_depth=bit_depth,
            lossless=is_lossless,
            provider=manifest.name,
            extension_id=manifest.id,
            headers=stream_headers,
            can_download=manifest.supports_capability("download"),
            endpoint=endpoint,
        )

    def resolve_track(
        self,
        track: Any,
        *,
        quality: str = "lossless",
        capability: str = "stream",
        timeout_s: float = 4.5,
        verify_stream: bool = True,
        client: httpx.Client | None = None,
    ) -> ResolvedExtensionStream | None:
        """Consulta extensiones habilitadas por prioridad con failover multi-endpoint."""
        manifests = [
            m for m in list_installed_extensions(self._base_dir)
            if m.enabled and m.supports_capability(capability) and m.supports_quality(quality)
        ]
        if not manifests:
            return None

        owns_client = client is None
        http = client or httpx.Client(
            timeout=timeout_s,
            follow_redirects=True,
            verify=shared_httpx_verify(),
        )
        try:
            for manifest in manifests:
                endpoints = self._endpoints_for(manifest, http, timeout_s=timeout_s)
                for endpoint in endpoints:
                    if self._in_cooldown(endpoint):
                        continue
                    resolved = self._try_extension_endpoint(
                        http,
                        manifest,
                        endpoint,
                        track,
                        quality,
                        timeout_s=timeout_s,
                        verify_stream=verify_stream,
                    )
                    if resolved is not None:
                        return resolved
        finally:
            if owns_client:
                http.close()
        return None

    def probe_extension(
        self,
        manifest: AudioExtensionManifest,
        *,
        timeout_s: float = 4.0,
        client: httpx.Client | None = None,
    ) -> list[dict[str, Any]]:
        """Prueba cada endpoint de una extensión (diagnóstico en Config)."""
        owns_client = client is None
        http = client or httpx.Client(
            timeout=timeout_s,
            follow_redirects=True,
            verify=shared_httpx_verify(),
        )
        results: list[dict[str, Any]] = []
        try:
            endpoints = self._endpoints_for(manifest, http, timeout_s=timeout_s)
            for endpoint in endpoints:
                t0 = time.monotonic()
                try:
                    resp = http.head(endpoint, headers=manifest.headers, timeout=timeout_s)
                    ms = int((time.monotonic() - t0) * 1000)
                    html = _is_html_headers(resp.headers)
                    ok = resp.status_code < 500 and resp.status_code != 429 and not html
                    results.append(
                        {
                            "endpoint": endpoint,
                            "ok": ok,
                            "status": resp.status_code,
                            "html_challenge": html,
                            "latency_ms": ms,
                        }
                    )
                except Exception as exc:
                    ms = int((time.monotonic() - t0) * 1000)
                    results.append(
                        {
                            "endpoint": endpoint,
                            "ok": False,
                            "status": 0,
                            "html_challenge": False,
                            "latency_ms": ms,
                            "error": type(exc).__name__,
                        }
                    )
        finally:
            if owns_client:
                http.close()
        return results


_DEFAULT_RESOLVER = ExtensionStreamResolver()


def get_extension_resolver() -> ExtensionStreamResolver:
    return _DEFAULT_RESOLVER


def resolve_stream_with_extensions(
    track: Any,
    timeout_s: int = 20,
    *,
    force_refresh: bool = False,
    quality: str = "high",
    resolver: ExtensionStreamResolver | None = None,
    fallback_resolver: Any = None,
) -> dict[str, Any]:
    """Escalera de streaming: extensiones declarativas primero, respaldo YouTube después."""
    req_q = str(quality or "high").strip().lower()
    active_resolver = resolver or _DEFAULT_RESOLVER
    if req_q in ("lossless", "high"):
        try:
            ext_stream = active_resolver.resolve_track(
                track,
                quality=req_q,
                capability="stream",
                timeout_s=min(float(timeout_s or 20), 5.0),
            )
        except Exception:
            ext_stream = None
        if ext_stream is not None:
            return ext_stream.to_stream_info(
                duration_ms=int(getattr(track, "duration_ms", 0) or 0),
                requested_quality=req_q,
            )

    if fallback_resolver is None:
        from engine.download_search import resolve_stream_info as _yt_resolve

        fallback_resolver = _yt_resolve

    kwargs: dict[str, Any] = {}
    if force_refresh:
        kwargs["force_refresh"] = True
    if req_q != "high":
        kwargs["quality"] = req_q
    info = fallback_resolver(track, **kwargs)
    if isinstance(info, dict) and req_q == "lossless" and not info.get("requested_quality"):
        info = {**info, "requested_quality": "lossless"}
    return info


def resolve_download_with_extensions(
    track: Any,
    quality: str = "high",
    *,
    resolver: ExtensionStreamResolver | None = None,
) -> ResolvedExtensionStream | None:
    """Busca una fuente directa descargable en las extensiones habilitadas."""
    req_q = str(quality or "high").strip().lower()
    if req_q not in ("lossless", "high"):
        return None
    active_resolver = resolver or _DEFAULT_RESOLVER
    try:
        return active_resolver.resolve_track(
            track,
            quality=req_q,
            capability="download",
            timeout_s=6.0,
        )
    except Exception:
        return None


__all__ = [
    "COOLDOWN_ERROR_S",
    "COOLDOWN_HTML_S",
    "COOLDOWN_RATE_LIMIT_S",
    "ExtensionInstallResult",
    "ExtensionStreamResolver",
    "MAX_EXTENSION_PACKAGE_BYTES",
    "extensions_dir",
    "get_extension_resolver",
    "has_download_extension",
    "has_lossless_extension",
    "install_extension_from_file",
    "install_extension_from_url",
    "list_installed_extensions",
    "resolve_download_with_extensions",
    "resolve_stream_with_extensions",
    "set_extension_enabled",
    "set_extension_priority",
    "uninstall_extension",
]
