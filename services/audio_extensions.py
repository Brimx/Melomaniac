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
import secrets
import shutil
import tempfile
import threading
import time
from typing import TYPE_CHECKING, Any
from urllib.parse import urlencode, urlsplit
import zipfile

if TYPE_CHECKING:
    import httpx

from core.audio_extensions import (
    AudioExtensionManifest,
    ExtensionRepositoryIndex,
    HttpStepSpec,
    ResolvedExtensionStream,
    adapt_external_addon_manifest,
    decode_stream_url_field,
    extract_json_path,
    infer_lossless,
    is_private_url,
    parse_extension_manifest,
    parse_repository_index,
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
MAX_JSON_BYTES: int = 4 * 1024 * 1024  # respuesta de búsqueda o de enlace
COOLDOWN_ERROR_S: float = 30.0
COOLDOWN_HTML_S: float = 60.0
COOLDOWN_RATE_LIMIT_S: float = 60.0
COOLDOWN_PLAYBACK_S: float = 600.0  # pista cuyo stream de extensión no llegó a sonar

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
        if target.name == "credentials.json" and os.name == "posix":
            tmp.chmod(0o600)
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


def _credentials_path(ext_id: str, base_dir: Path | str | None = None) -> Path:
    safe_id = str(ext_id or "").strip().lower()
    return extensions_dir(base_dir) / safe_id / "credentials.json"


def load_extension_credentials(
    ext_id: str,
    *,
    base_dir: Path | str | None = None,
) -> dict[str, str]:
    """Lee credenciales locales de una extensión (nunca incluidas en el manifiesto)."""
    path = _credentials_path(ext_id, base_dir)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {str(k).strip().lower(): str(v or "").strip() for k, v in raw.items() if str(k).strip()}
    except Exception:
        pass
    return {}


def save_extension_credentials(
    ext_id: str,
    creds: dict[str, str],
    *,
    base_dir: Path | str | None = None,
) -> None:
    """Guarda credenciales locales (p. ej. servidor/usuario/token OpenSubsonic)."""
    clean = {str(k).strip().lower(): str(v or "").strip() for k, v in (creds or {}).items() if str(k).strip()}
    if "endpoint" in clean and clean["endpoint"]:
        clean["endpoint"] = validate_endpoint_url(clean["endpoint"])
    if base_dir is None:
        ensure_config_dir()
    _atomic_write_json(_credentials_path(ext_id, base_dir), clean)


def _repos_file(base_dir: Path | str | None = None) -> Path:
    return extensions_dir(base_dir) / "_repositories.json"


def list_extension_repositories(base_dir: Path | str | None = None) -> list[dict[str, str]]:
    """Lista los repositorios externos ``index.json`` añadidos por el usuario."""
    path = _repos_file(base_dir)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [
                {
                    "url": str(item.get("url") or "").strip(),
                    "name": str(item.get("name") or "").strip(),
                }
                for item in raw
                if isinstance(item, dict) and str(item.get("url") or "").strip()
            ]
    except Exception:
        pass
    return []


def remove_extension_repository(url: str, *, base_dir: Path | str | None = None) -> bool:
    target = str(url or "").strip().rstrip("/")
    items = list_extension_repositories(base_dir)
    kept = [r for r in items if r["url"].rstrip("/") != target]
    if len(kept) == len(items):
        return False
    _atomic_write_json(_repos_file(base_dir), kept)  # type: ignore[arg-type]
    return True


async def fetch_repository_index(
    url: str,
    *,
    timeout_s: float = 15.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> tuple[ExtensionRepositoryIndex | None, str]:
    """Descarga y valida un índice de repositorio externo ``index.json``."""
    try:
        safe_url = validate_endpoint_url(url)
    except ValueError as exc:
        return None, str(exc)
    headers = {"User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})", "Accept": "application/json"}
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=timeout_s,
            follow_redirects=True,
            event_hooks={"request": [_guard_request_async]},
            headers=headers,
            transport=transport,
            verify=shared_httpx_verify(),
        ) as client:
            async with client.stream("GET", safe_url) as resp:
                if resp.status_code != 200:
                    return None, f"El repositorio devolvió HTTP {resp.status_code}."
                if _is_html_headers(resp.headers):
                    return None, "La URL devolvió HTML en lugar de un índice JSON."
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_EXTENSION_PACKAGE_BYTES:
                        return None, "El índice supera el tamaño máximo permitido."
            raw = json.loads(bytes(body))
    except Exception as exc:
        return None, f"No se pudo leer el repositorio: {exc}"
    try:
        return parse_repository_index(raw, repo_url=safe_url), ""
    except Exception as exc:
        return None, f"Índice inválido: {exc}"


async def add_extension_repository(
    url: str,
    *,
    timeout_s: float = 15.0,
    transport: httpx.AsyncBaseTransport | None = None,
    base_dir: Path | str | None = None,
) -> tuple[ExtensionRepositoryIndex | None, str]:
    """Valida y guarda un repositorio externo en ``CONFIG_DIR/extensions/_repositories.json``."""
    index, err = await fetch_repository_index(url, timeout_s=timeout_s, transport=transport)
    if index is None:
        return None, err
    if base_dir is None:
        ensure_config_dir()
    items = [r for r in list_extension_repositories(base_dir) if r["url"].rstrip("/") != index.repo_url.rstrip("/")]
    items.append({"url": index.repo_url, "name": index.name})
    _atomic_write_json(_repos_file(base_dir), items)  # type: ignore[arg-type]
    return index, ""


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
        if isinstance(raw_json, dict) and "schema_version" not in raw_json:
            addon_base = ""
            if source_url:
                clean_src = source_url.split("?", 1)[0].rstrip("/")
                addon_base = (
                    clean_src[: -len("/manifest.json")]
                    if clean_src.lower().endswith("/manifest.json")
                    else clean_src
                )
            adapted = adapt_external_addon_manifest(raw_json, base_url=addon_base)
            if adapted is not None:
                raw_json = adapted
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
    if mf_path.is_file():
        try:
            existing_raw = json.loads(mf_path.read_text(encoding="utf-8"))
            if isinstance(existing_raw, dict):
                overrides: dict[str, Any] = {}
                if "enabled" in existing_raw:
                    overrides["enabled"] = bool(existing_raw["enabled"])
                if "priority" in existing_raw:
                    try:
                        overrides["priority"] = int(existing_raw["priority"])
                    except (TypeError, ValueError):
                        pass
                if overrides:
                    manifest = replace(manifest, **overrides)
        except Exception:
            pass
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
    """Descarga, valida e instala una extensión o addon HTTP desde una URL externa.

    Acepta tanto enlaces directos a ``manifest.json`` / ``.zip`` como la URL base
    de un addon HTTP (p. ej. ``https://host/slug/secret``), intentando
    ``<url>/manifest.json`` automáticamente si la URL base no termina en archivo.
    """
    try:
        safe_url = validate_endpoint_url(url)
    except ValueError as exc:
        return ExtensionInstallResult(ok=False, error=str(exc))

    parsed = urlsplit(safe_url)
    last_seg = parsed.path.rstrip("/").rsplit("/", 1)[-1] if parsed.path.strip("/") else ""
    candidates = [safe_url]
    if not Path(last_seg).suffix:
        # Primero el manifiesto: la portada de un addon puede responder cualquier cosa.
        base_no_q = safe_url.split("?", 1)[0].rstrip("/")
        candidates.insert(0, f"{base_no_q}/manifest.json")

    headers = {"User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})", "Accept": "application/json, */*"}
    last_err = "No se pudo descargar la extensión."
    final_url = safe_url
    downloaded: bytes | None = None
    import httpx

    try:
        async with httpx.AsyncClient(
            timeout=timeout_s,
            follow_redirects=True,
            event_hooks={"request": [_guard_request_async]},
            headers=headers,
            transport=transport,
            verify=shared_httpx_verify(),
        ) as client:
            for cand_url in candidates:
                async with client.stream("GET", cand_url) as resp:
                    if resp.status_code != 200:
                        last_err = f"La URL devolvió HTTP {resp.status_code}."
                        continue
                    if _is_html_headers(resp.headers):
                        last_err = "La URL devolvió HTML en lugar de un manifiesto JSON o paquete zip."
                        continue
                    buf = bytearray()
                    too_big = False
                    async for chunk in resp.aiter_bytes():
                        buf.extend(chunk)
                        if len(buf) > MAX_EXTENSION_PACKAGE_BYTES:
                            last_err = "La descarga supera el límite permitido para una extensión."
                            too_big = True
                            break
                    if too_big:
                        return ExtensionInstallResult(ok=False, error=last_err)
                    downloaded = bytes(buf)
                    final_url = cand_url
                    break
    except Exception as exc:
        return ExtensionInstallResult(ok=False, error=f"Error al descargar la extensión: {exc}")

    if downloaded is None:
        return ExtensionInstallResult(ok=False, error=last_err)

    filename = Path(final_url.split("?", 1)[0]).name or "manifest.json"
    return _install_from_bytes(
        downloaded,
        filename,
        expected_sha256=expected_sha256,
        source_url=final_url,
        base_dir=base_dir,
    )


def verify_opensubsonic_credentials(
    endpoint: str,
    username: str,
    password: str,
    *,
    timeout_s: float = 5.0,
    client: httpx.Client | None = None,
) -> tuple[bool, str]:
    """Comprueba la conexión y credenciales contra ``/rest/ping.view``."""
    try:
        safe_ep = validate_endpoint_url(endpoint)
    except ValueError as exc:
        return False, str(exc)
    user = str(username or "").strip()
    pwd = str(password or "").strip()
    if not user or not pwd:
        return False, "Introduce usuario y contraseña/token del servidor."
    salt = secrets.token_hex(6)
    token = hashlib.md5(f"{pwd}{salt}".encode("utf-8")).hexdigest()
    params = {
        "u": user,
        "t": token,
        "s": salt,
        "v": "1.16.1",
        "c": "Melomaniac",
        "f": "json",
    }
    ping_url = f"{safe_ep.rstrip('/')}/rest/ping.view?{urlencode(params)}"
    owns = client is None
    http = client or _new_client(timeout_s)
    try:
        resp = _request_limited(http, "GET", ping_url, timeout=timeout_s)
    except Exception as exc:
        return False, f"No se pudo conectar con el servidor: {exc}"
    finally:
        if owns:
            http.close()
    if resp.status_code != 200 or _is_html_response(resp):
        return False, f"El servidor respondió con HTTP {resp.status_code}."
    try:
        data = resp.json()
    except Exception:
        return False, "El servidor no devolvió una respuesta OpenSubsonic válida."
    sub_resp = data.get("subsonic-response") if isinstance(data, dict) else None
    if not isinstance(sub_resp, dict):
        return False, "Respuesta OpenSubsonic inesperada."
    if sub_resp.get("status") == "ok":
        return True, ""
    err = sub_resp.get("error") or {}
    code = err.get("code")
    msg = str(err.get("message") or "").strip()
    if code == 40:
        return False, "Usuario o contraseña incorrectos en el servidor OpenSubsonic."
    return False, f"Error del servidor OpenSubsonic: {msg or code or 'autenticación fallida'}."


def install_opensubsonic_server(
    *,
    endpoint: str,
    username: str,
    password: str,
    name: str = "Navidrome / OpenSubsonic",
    base_dir: Path | str | None = None,
    verify: bool = False,
    timeout_s: float = 5.0,
    client: httpx.Client | None = None,
) -> ExtensionInstallResult:
    """Instala en 1 paso un servidor personal OpenSubsonic (Navidrome, Gonic, etc.)."""
    try:
        safe_ep = validate_endpoint_url(endpoint)
    except ValueError as exc:
        return ExtensionInstallResult(ok=False, error=str(exc))
    user = str(username or "").strip()
    pwd = str(password or "").strip()
    if not user or not pwd:
        return ExtensionInstallResult(ok=False, error="Introduce usuario y contraseña/token del servidor.")
    if verify:
        ok, err_msg = verify_opensubsonic_credentials(
            safe_ep, user, pwd, timeout_s=timeout_s, client=client
        )
        if not ok:
            return ExtensionInstallResult(ok=False, error=err_msg)

    display = str(name or "").strip()[:80] or "Navidrome / OpenSubsonic"
    host_slug = "".join(ch if ch.isalnum() else "-" for ch in safe_ep.split("://", 1)[-1].lower()).strip("-")
    ext_id = f"subsonic-{host_slug[:32]}".rstrip("-")
    manifest_raw = {
        "schema_version": 1,
        "protocol": "opensubsonic",
        "id": ext_id,
        "name": display,
        "version": "1.0.0",
        "description": "Servidor personal OpenSubsonic (FLAC original sin transcodificar).",
        "capabilities": ["stream", "download"],
        "qualities": ["high", "lossless", "hires"],
        "endpoints": [safe_ep],
    }
    res = _install_from_bytes(
        json.dumps(manifest_raw).encode("utf-8"),
        "manifest.json",
        base_dir=base_dir,
    )
    if not res.ok or res.manifest is None:
        return res
    save_extension_credentials(
        res.manifest.id,
        {"endpoint": safe_ep, "username": user, "password": pwd},
        base_dir=base_dir,
    )
    return res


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


def _guard_request(request: httpx.Request) -> None:
    """Se ejecuta en cada petición, también tras una redirección.

    Impide que un servidor remoto lleve a la app a HTTP sin cifrar.
    """
    validate_endpoint_url(str(request.url.copy_with(username=None, password=None)))


async def _guard_request_async(request: httpx.Request) -> None:
    _guard_request(request)


def _new_client(timeout_s: float) -> httpx.Client:
    import httpx

    return httpx.Client(
        timeout=timeout_s,
        follow_redirects=True,
        verify=shared_httpx_verify(),
        event_hooks={"request": [_guard_request]},
    )


def _request_limited(client: httpx.Client, method: str, url: str, **kwargs: Any) -> httpx.Response:
    """Petición cuyo cuerpo no puede llenar la memoria."""
    import httpx

    with client.stream(method, url, **kwargs) as resp:
        body = bytearray()
        for chunk in resp.iter_bytes():
            body.extend(chunk)
            if len(body) > MAX_JSON_BYTES:
                raise ValueError("La respuesta de la extensión es demasiado grande.")
    headers = [
        (k, v) for k, v in resp.headers.multi_items()
        if k.lower() not in ("content-encoding", "content-length", "transfer-encoding")
    ]
    return httpx.Response(resp.status_code, headers=headers, content=bytes(body), request=resp.request)


class ExtensionStreamResolver:
    """Ejecuta extensiones declarativas con pool de endpoints y failover anti-HTML."""

    def __init__(self, *, base_dir: Path | str | None = None) -> None:
        self._base_dir = base_dir
        self._lock = threading.Lock()
        self._cooldowns: dict[str, float] = {}
        self._failed_streams: dict[tuple[str, str], float] = {}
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
            self._failed_streams.clear()
            self._remote_pools.clear()

    @staticmethod
    def _track_key(track: Any) -> str:
        return "|".join(
            str(getattr(track, name, "") or "") for name in ("platform", "id", "name", "artist")
        ).casefold()

    def report_stream_failure(
        self, extension_id: str, track: Any, seconds: float = COOLDOWN_PLAYBACK_S
    ) -> None:
        """No vuelve a ofrecer esta extensión para reproducir ``track`` durante un rato."""
        with self._lock:
            self._failed_streams[(extension_id, self._track_key(track))] = time.monotonic() + seconds

    def _stream_failed(self, extension_id: str, track: Any) -> bool:
        with self._lock:
            until = self._failed_streams.get((extension_id, self._track_key(track)), 0.0)
        return until > time.monotonic()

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
                fetch_ok = False
                try:
                    resp = _request_limited(
                        client, "GET", manifest.endpoints_url,
                        headers=manifest.headers,
                        timeout=min(timeout_s, 5.0),
                    )
                    if resp.status_code == 200 and not _is_html_response(resp):
                        payload = resp.json()
                        raw_list = extract_json_path(payload, manifest.endpoints_json_path)
                        if isinstance(raw_list, list):
                            fetch_ok = True
                            for item in raw_list:
                                raw_u = item.get("url") if isinstance(item, dict) else item
                                try:
                                    fetched.append(validate_endpoint_url(str(raw_u or "")))
                                except ValueError:
                                    continue
                except Exception:
                    fetched = []
                    fetch_ok = False
                cached = tuple(dict.fromkeys(fetched))
                if fetch_ok:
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
                resp = _request_limited(
                    client, "POST", url, params=params, json=body, headers=headers, timeout=eff_timeout
                )
            else:
                if params:
                    sep = "&" if "?" in url else "?"
                    url = f"{url}{sep}{urlencode(params)}"
                resp = _request_limited(client, "GET", url, headers=headers, timeout=eff_timeout)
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
        use_head: bool = True,
    ) -> tuple[bool, float]:
        """Comprueba que la URL final responda 2xx sin ser página HTML/Cloudflare.

        Muchas URLs firmadas rechazan HEAD (403/400/404/501) y sirven GET: ante
        cualquier HEAD fallido se confirma con un GET parcial en streaming, que no
        baja el archivo entero aunque el servidor ignore ``Range``.
        """
        req_headers = {
            "User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})",
            **headers,
        }
        limit = min(timeout_s, 4.0)
        sample = b""
        try:
            resp = client.head(stream_url, headers=req_headers, timeout=limit) if use_head else None
            if resp is None or (
                not resp.is_success
                and resp.status_code != 429
                and not _is_html_headers(resp.headers)
            ):
                with client.stream(
                    "GET",
                    stream_url,
                    headers={**req_headers, "Range": "bytes=0-63"},
                    timeout=limit,
                ) as resp:
                    if resp.status_code in (200, 206):
                        sample = next(resp.iter_bytes(64), b"")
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
        if sample.lstrip().lower().startswith((b"<!doctype html", b"<html", b"<!--")):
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
        allow_headers: bool = True,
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
        matched_step: HttpStepSpec | None = None
        matched_row: Any = None
        tolerance_s = manifest.duration_tolerance_s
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
                    matched_step, matched_row = manifest.match_isrc, hit["_raw"]
                    if hit["isrc"] == isrc:
                        tolerance_s = 15.0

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
                    matched_step, matched_row = manifest.match_query, hit["_raw"]
                    if isrc and hit["isrc"] == isrc:
                        tolerance_s = 15.0

        if (manifest.match_isrc is not None or manifest.match_query is not None) and not matched_id:
            return None

        variables["id"] = matched_id
        step = manifest.resolve
        if matched_step is not None and matched_step.url_path and extract_json_path(matched_row, matched_step.url_path):
            # El propio resultado trae el enlace: no hace falta pedirlo.
            step, res_data = matched_step, matched_row
        else:
            res_data, pen = self._run_json_step(
                client, endpoint, step, manifest.headers, variables, timeout_s=timeout_s
            )
            if pen > 0:
                self._penalize(endpoint, pen)
                return None
        if res_data is None:
            return None
        if isinstance(res_data, dict) and res_data.get("encrypted") in (True, 1, "true", "1"):
            return None  # audio con DRM: no se puede reproducir

        raw_url_val = extract_json_path(res_data, step.url_path)
        raw_url = decode_stream_url_field(
            raw_url_val,
            url_encoding=step.url_encoding,
            inner_url_path=step.inner_url_path,
        )
        if not raw_url:
            return None
        if raw_url.startswith("/"):
            raw_url = f"{endpoint.rstrip('/')}{raw_url}"
        try:
            stream_url = validate_endpoint_url(raw_url)
        except ValueError:
            self._penalize(endpoint, COOLDOWN_ERROR_S)
            return None
        if is_private_url(stream_url) and not is_private_url(endpoint):
            # Un servidor de internet no tiene por qué mandar a la app a tu red local.
            self._penalize(endpoint, COOLDOWN_ERROR_S)
            return None

        stream_headers = dict(manifest.headers)
        if step.headers_path:
            extra_hdrs = extract_json_path(res_data, step.headers_path)
            if isinstance(extra_hdrs, dict):
                for k, v in extra_hdrs.items():
                    key = str(k or "").strip()
                    if key and "\r" not in key and "\n" not in key:
                        stream_headers[key] = str(v or "").strip()

        if not allow_headers and stream_headers:
            # El reproductor no puede enviarlas: solo sirve si la URL responde sin
            # ellas. No se penaliza al endpoint, que está sano.
            ok, _ = self._verify_audio_url(
                client, stream_url, {}, timeout_s=timeout_s, use_head=False
            )
            if not ok:
                return None
            stream_headers = {}
        elif verify_stream:
            ok, pen = self._verify_audio_url(client, stream_url, stream_headers, timeout_s=timeout_s)
            if not ok:
                if pen > 0:
                    self._penalize(endpoint, pen)
                return None

        container = (
            str(extract_json_path(res_data, step.container_path) or "").strip().lower().lstrip(".")
            if step.container_path
            else ""
        ) or step.default_container or "flac"
        codec = (
            str(extract_json_path(res_data, step.codec_path) or "").strip().lower()
            if step.codec_path
            else ""
        ) or step.default_codec or container
        abr = (
            _safe_int(extract_json_path(res_data, step.bitrate_path))
            if step.bitrate_path
            else None
        )
        if abr is not None and abr > 5000:
            abr = int(round(abr / 1000))
        asr = (
            _safe_int(extract_json_path(res_data, step.sample_rate_path))
            if step.sample_rate_path
            else None
        )
        bit_depth = (
            _safe_int(extract_json_path(res_data, step.bit_depth_path))
            if step.bit_depth_path
            else None
        )
        explicit_lossless = (
            extract_json_path(res_data, step.lossless_path)
            if step.lossless_path
            else None
        )
        is_lossless = infer_lossless(
            container, explicit_lossless, step.default_lossless, codec
        )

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
            duration_tolerance_s=tolerance_s,
        )

    def _opensubsonic_auth_params(self, creds: dict[str, str]) -> dict[str, str]:
        user = str(creds.get("username") or "").strip()
        pwd = str(creds.get("password") or "").strip()
        salt = secrets.token_hex(6)
        token = hashlib.md5(f"{pwd}{salt}".encode("utf-8")).hexdigest()
        return {
            "u": user,
            "t": token,
            "s": salt,
            "v": "1.16.1",
            "c": "Melomaniac",
            "f": "json",
        }

    def _opensubsonic_endpoints(self, manifest: AudioExtensionManifest) -> tuple[list[str], dict[str, str]]:
        creds = load_extension_credentials(manifest.id, base_dir=self._base_dir)
        urls: list[str] = []
        if creds.get("endpoint"):
            try:
                urls.append(validate_endpoint_url(creds["endpoint"]))
            except ValueError:
                pass
        for ep in manifest.endpoints:
            if ep not in urls:
                urls.append(ep)
        return urls, creds

    def _try_opensubsonic_endpoint(
        self,
        client: httpx.Client,
        manifest: AudioExtensionManifest,
        endpoint: str,
        creds: dict[str, str],
        track: Any,
        *,
        timeout_s: float,
    ) -> ResolvedExtensionStream | None:
        if not creds.get("username") or not creds.get("password"):
            return None
        title = str(getattr(track, "name", "") or "").strip()
        artist = str(getattr(track, "artist", "") or "").strip()
        clean_t, clean_a = clean_metadata(title, artist)
        search_t = title if _recording_qualifiers(title) else core_title(clean_t)
        lead_a = next((p.strip() for p in clean_a.split(",") if p.strip()), clean_a)
        query = f"{lead_a or artist} {search_t or title}".strip()
        if not query:
            return None

        params = {
            **self._opensubsonic_auth_params(creds),
            "query": query,
            "songCount": "10",
            "artistCount": "0",
            "albumCount": "0",
        }
        url = f"{endpoint.rstrip('/')}/rest/search3.view?{urlencode(params)}"
        try:
            resp = _request_limited(
                client, "GET", url,
                headers={"Accept": "application/json", **manifest.headers}, timeout=timeout_s,
            )
        except Exception:
            self._penalize(endpoint, COOLDOWN_ERROR_S)
            return None
        if resp.status_code == 429:
            self._penalize(endpoint, COOLDOWN_RATE_LIMIT_S)
            return None
        if resp.status_code >= 500 or _is_html_response(resp):
            self._penalize(endpoint, COOLDOWN_HTML_S if _is_html_response(resp) else COOLDOWN_ERROR_S)
            return None
        if resp.status_code != 200:
            return None
        try:
            data = resp.json()
        except Exception:
            self._penalize(endpoint, COOLDOWN_HTML_S)
            return None

        sub_resp = data.get("subsonic-response") or {}
        if sub_resp.get("status") != "ok":
            err = sub_resp.get("error") or {}
            code = err.get("code")
            msg = str(err.get("message") or "").strip()
            logger.warning(
                "OpenSubsonic %s rechazó la consulta (código=%s, mensaje=%s)",
                manifest.id,
                code,
                msg or "sin detalle",
            )
            if code == 40:
                self._penalize(endpoint, COOLDOWN_ERROR_S)
            return None
        songs = (sub_resp.get("searchResult3") or {}).get("song") or []
        if not isinstance(songs, list) or not songs:
            return None

        sub_step = HttpStepSpec(
            path="/rest/search3.view",
            id_path="id",
            title_path="title",
            artist_path="artist",
            duration_path="duration",
            duration_unit="s",
            isrc_path="isrc",
            explicit_path="explicitStatus",
        )
        hit = pick_best_match(songs, track, sub_step, tolerance_s=manifest.duration_tolerance_s)
        if not hit:
            return None
        raw_song = hit["_raw"]
        song_id = hit["id"]
        stream_params = {
            **self._opensubsonic_auth_params(creds),
            "id": song_id,
            "format": "raw",
        }
        stream_url = f"{endpoint.rstrip('/')}/rest/stream.view?{urlencode(stream_params)}"
        ext = str(raw_song.get("suffix") or "flac").strip().lower().lstrip(".")
        abr = _safe_int(raw_song.get("bitRate"))
        asr = _safe_int(raw_song.get("samplingRate"))
        bit_depth = _safe_int(raw_song.get("bitDepth"))
        is_lossless = ext in ("flac", "alac", "wav", "aiff")
        return ResolvedExtensionStream(
            url=stream_url,
            ext=ext,
            acodec=ext,
            abr=abr,
            asr=asr,
            bit_depth=bit_depth,
            lossless=is_lossless,
            provider=manifest.name,
            extension_id=manifest.id,
            headers=dict(manifest.headers),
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
        allow_headers: bool = True,
    ) -> ResolvedExtensionStream | None:
        """Consulta extensiones habilitadas por prioridad con failover multi-endpoint."""
        manifests = [
            m for m in list_installed_extensions(self._base_dir)
            if m.enabled and m.supports_capability(capability) and m.supports_quality(quality)
        ]
        if not manifests:
            return None

        owns_client = client is None
        http = client or _new_client(timeout_s)
        try:
            for manifest in manifests:
                if capability == "stream" and self._stream_failed(manifest.id, track):
                    continue
                if manifest.protocol == "opensubsonic":
                    endpoints, creds = self._opensubsonic_endpoints(manifest)
                    for endpoint in endpoints:
                        if self._in_cooldown(endpoint):
                            continue
                        resolved = self._try_opensubsonic_endpoint(
                            http, manifest, endpoint, creds, track, timeout_s=timeout_s
                        )
                        if resolved is not None:
                            return resolved
                    continue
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
                        allow_headers=allow_headers,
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
        http = client or _new_client(timeout_s)
        results: list[dict[str, Any]] = []
        try:
            if manifest.protocol == "opensubsonic":
                endpoints, creds = self._opensubsonic_endpoints(manifest)
                for endpoint in endpoints:
                    t0 = time.monotonic()
                    try:
                        ping_url = f"{endpoint.rstrip('/')}/rest/ping.view?{urlencode(self._opensubsonic_auth_params(creds))}"
                        resp = _request_limited(http, "GET", ping_url, headers=manifest.headers, timeout=timeout_s)
                        ms = int((time.monotonic() - t0) * 1000)
                        html = _is_html_response(resp)
                        sub_ok = False
                        if resp.status_code == 200 and not html:
                            try:
                                sub_ok = (resp.json().get("subsonic-response") or {}).get("status") == "ok"
                            except Exception:
                                sub_ok = False
                        results.append(
                            {
                                "endpoint": endpoint,
                                "ok": sub_ok,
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
                return results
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


def report_stream_failure(extension_id: str, track: Any) -> None:
    _DEFAULT_RESOLVER.report_stream_failure(extension_id, track)


def resolve_stream_with_extensions(
    track: Any,
    timeout_s: int = 20,
    *,
    force_refresh: bool = False,
    quality: str = "high",
    resolver: ExtensionStreamResolver | None = None,
    fallback_resolver: Any = None,
    allow_headers: bool = True,
    use_extensions: bool = True,
) -> dict[str, Any]:
    """Escalera de streaming: extensiones declarativas primero, respaldo YouTube después."""
    req_q = str(quality or "high").strip().lower()
    active_resolver = resolver or _DEFAULT_RESOLVER
    if use_extensions and req_q in ("lossless", "high"):
        try:
            ext_stream = active_resolver.resolve_track(
                track,
                quality=req_q,
                capability="stream",
                timeout_s=min(float(timeout_s or 20), 5.0),
                allow_headers=allow_headers,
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
    "add_extension_repository",
    "extensions_dir",
    "fetch_repository_index",
    "get_extension_resolver",
    "has_download_extension",
    "has_lossless_extension",
    "install_extension_from_file",
    "install_extension_from_url",
    "install_opensubsonic_server",
    "list_extension_repositories",
    "list_installed_extensions",
    "load_extension_credentials",
    "remove_extension_repository",
    "report_stream_failure",
    "resolve_download_with_extensions",
    "resolve_stream_with_extensions",
    "save_extension_credentials",
    "set_extension_enabled",
    "set_extension_priority",
    "uninstall_extension",
    "verify_opensubsonic_credentials",
]
