"""
core/audio_extensions.py — Contrato declarativo v1 para extensiones de audio
═════════════════════════════════════════════════════════════════════════════
Dominio puro (sin imports de Flet, UI ni ``services/``):
- Valida y modela manifiestos ``manifest.json`` declarativos (sin ejecución
  de código arbitrario; compatibles de forma idéntica en escritorio y Android).
- Soporta pools de múltiples endpoints con failover, pasos HTTP declarativos
  (match por ISRC / texto + resolución de stream) y verificación segura de URL.
- No incluye ninguna URL de terceros, proxy ni catálogo externo en el core.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import base64
import ipaddress
import json
import re
from typing import Any
from urllib.parse import quote, urljoin, urlparse

from engine.download_matching import (
    _accept_result,
    _explicit_edition,
    _fold_match_text,
    _track_edition,
)
from engine.normalizer import core_title as _core_title, normalize_isrc

EXTENSION_SCHEMA_VERSION: int = 1
VALID_PROTOCOLS: tuple[str, ...] = ("http_json", "opensubsonic")
VALID_CAPABILITIES: tuple[str, ...] = ("stream", "download")
VALID_EXT_QUALITIES: tuple[str, ...] = ("high", "lossless", "hires")
VALID_HTTP_METHODS: tuple[str, ...] = ("GET", "POST")
VALID_URL_ENCODINGS: tuple[str, ...] = ("", "base64_json", "base64_text")

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
_PATH_TOKEN_RE = re.compile(r"([^\.\[\]]+)|\[(\d+)\]")
_FORBIDDEN_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection"})
_LOSSLESS_CONTAINERS = frozenset({"flac", "alac", "wav", "aiff"})
_LOSSY_FORMATS = frozenset({"mp3", "aac", "ogg", "oga", "opus", "vorbis", "webm", "wma", "ac3", "eac3"})
_ALLOWED_TEMPLATE_VARS = frozenset(
    {"isrc", "query", "artist", "title", "id", "quality", "duration_s", "duration_ms"}
)


def _is_private_or_local_host(hostname: str) -> bool:
    host = (hostname or "").strip().lower().rstrip(".")
    if not host:
        return False
    if host == "localhost" or host.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return bool(ip.is_loopback or ip.is_private or ip.is_link_local)


def is_private_url(url: str) -> bool:
    """La dirección apunta a este equipo o a la red local."""
    return _is_private_or_local_host(urlparse(str(url or "")).hostname or "")


def validate_endpoint_url(url: str, *, allow_private_http: bool = True) -> str:
    """Valida que una URL sea HTTPS o HTTP únicamente en loopback/LAN privada."""
    raw = str(url or "").strip()
    if not raw or any(ch.isspace() for ch in raw):
        raise ValueError("La URL del endpoint está vacía o contiene espacios.")
    parsed = urlparse(raw)
    scheme = (parsed.scheme or "").lower()
    if parsed.username or parsed.password:
        raise ValueError("No se permiten credenciales embebidas en la URL del endpoint.")
    host = (parsed.hostname or "").strip()
    if not host:
        raise ValueError(f"URL de endpoint sin host válido: {raw}")
    if scheme == "https":
        return raw.rstrip("/")
    if scheme == "http" and allow_private_http and _is_private_or_local_host(host):
        return raw.rstrip("/")
    raise ValueError(
        f"Esquema no permitido ({scheme or 'sin esquema'}): usa HTTPS "
        "o HTTP únicamente en localhost/LAN privada."
    )


def _clean_headers(raw: Any) -> dict[str, str]:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError("headers debe ser un objeto JSON clave-valor.")
    cleaned: dict[str, str] = {}
    for k, v in raw.items():
        key = str(k or "").strip()
        if not key or key.lower() in _FORBIDDEN_HEADERS:
            continue
        if "\r" in key or "\n" in key:
            continue
        val = str(v or "").strip()
        if "\r" in val or "\n" in val:
            continue
        cleaned[key] = val
    return cleaned


def _clean_str_map(raw: Any, field_name: str) -> dict[str, str]:
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{field_name} debe ser un objeto JSON.")
    return {str(k).strip(): str(v) for k, v in raw.items() if str(k).strip()}


def extract_json_path(data: Any, path: str) -> Any:
    """Extrae un valor anidado de dict/list usando rutas tipo ``data.items[0].url``.

    ``a|b`` prueba cada ruta y devuelve la primera con valor.
    """
    expr = str(path or "").strip()
    if "|" in expr:
        for option in expr.split("|"):
            value = extract_json_path(data, option)
            if value not in (None, ""):
                return value
        return None
    if not expr or expr == "$":
        return data
    cur = data
    for key, idx in _PATH_TOKEN_RE.findall(expr):
        if key:
            if isinstance(cur, dict) and key in cur:
                cur = cur[key]
            else:
                return None
        elif idx:
            pos = int(idx)
            if isinstance(cur, (list, tuple)) and 0 <= pos < len(cur):
                cur = cur[pos]
            else:
                return None
    return cur


def render_template(
    template: str,
    variables: dict[str, str],
    *,
    url_encode: bool = False,
) -> str:
    """Sustituye placeholders ``{var}`` permitidos sin exponer ``str.format``."""
    raw = str(template or "")

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in _ALLOWED_TEMPLATE_VARS:
            return match.group(0)
        val = str(variables.get(name, "") or "")
        return quote(val, safe="") if url_encode else val

    return _PLACEHOLDER_RE.sub(_replace, raw)


def _text_similarity(a: str, b: str) -> float:
    left = re.sub(r"\s+", " ", str(a or "").strip().casefold())
    right = re.sub(r"\s+", " ", str(b or "").strip().casefold())
    if not left or not right:
        return 0.0
    if left == right:
        return 100.0
    try:
        from rapidfuzz import fuzz

        return float(fuzz.token_sort_ratio(left, right))
    except Exception:
        left_tokens = set(left.split())
        right_tokens = set(right.split())
        if not left_tokens or not right_tokens:
            return 0.0
        overlap = len(left_tokens & right_tokens)
        return 100.0 * (2.0 * overlap) / (len(left_tokens) + len(right_tokens))


@dataclass(frozen=True)
class HttpStepSpec:
    """Paso HTTP declarativo para buscar una pista o resolver su URL de audio."""

    path: str
    method: str = "GET"
    query: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    body: dict[str, Any] = field(default_factory=dict)
    timeout_s: float = 4.5
    # Campos para pasos de búsqueda/match
    items_path: str = ""
    id_path: str = "id"
    title_path: str = "title"
    artist_path: str = "artist"
    duration_path: str = "duration"
    duration_unit: str = "s"  # "s" | "ms"
    isrc_path: str = "isrc"
    explicit_path: str = "explicit"
    # Campos para paso de resolución de stream
    url_path: str = "url"
    url_encoding: str = ""  # "" | "base64_json" | "base64_text"
    inner_url_path: str = ""
    headers_path: str = ""
    container_path: str = ""
    codec_path: str = ""
    bitrate_path: str = ""
    sample_rate_path: str = ""
    bit_depth_path: str = ""
    lossless_path: str = ""
    default_container: str = "flac"
    default_codec: str = ""
    default_lossless: bool = False

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"path": self.path, "method": self.method}
        if self.query:
            out["query"] = dict(self.query)
        if self.headers:
            out["headers"] = dict(self.headers)
        if self.body:
            out["body"] = dict(self.body)
        if self.timeout_s != 4.5:
            out["timeout_s"] = self.timeout_s
        for attr in (
            "items_path",
            "id_path",
            "title_path",
            "artist_path",
            "duration_path",
            "duration_unit",
            "isrc_path",
            "explicit_path",
            "url_path",
            "url_encoding",
            "inner_url_path",
            "headers_path",
            "container_path",
            "codec_path",
            "bitrate_path",
            "sample_rate_path",
            "bit_depth_path",
            "lossless_path",
            "default_container",
            "default_codec",
            "default_lossless",
        ):
            val = getattr(self, attr)
            if val not in ("", False):
                out[attr] = val
        return out


@dataclass(frozen=True)
class AudioExtensionManifest:
    """Manifiesto validado de una extensión declarativa de audio v1."""

    id: str
    name: str
    version: str
    schema_version: int
    capabilities: tuple[str, ...]
    qualities: tuple[str, ...]
    endpoints: tuple[str, ...]
    resolve: HttpStepSpec
    protocol: str = "http_json"
    description: str = ""
    priority: int = 100
    enabled: bool = True
    endpoints_url: str = ""
    endpoints_json_path: str = ""
    endpoints_ttl_s: int = 1800
    headers: dict[str, str] = field(default_factory=dict)
    quality_map: dict[str, str] = field(default_factory=dict)
    match_isrc: HttpStepSpec | None = None
    match_query: HttpStepSpec | None = None
    duration_tolerance_s: float = 4.0
    source_url: str = ""
    sha256: str = ""
    user_fields: tuple[dict[str, Any], ...] = ()

    def supports_capability(self, capability: str) -> bool:
        return str(capability or "").strip().lower() in self.capabilities

    def supports_quality(self, quality: str) -> bool:
        q = str(quality or "").strip().lower()
        if q == "lossless":
            return "lossless" in self.qualities or "hires" in self.qualities
        return q in self.qualities

    def map_quality(self, quality: str) -> str:
        q = str(quality or "").strip().lower()
        if q in self.quality_map:
            return self.quality_map[q]
        if q == "lossless" and "hires" in self.quality_map:
            return self.quality_map["hires"]
        return q.upper()

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "schema_version": self.schema_version,
            "protocol": self.protocol,
            "id": self.id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "capabilities": list(self.capabilities),
            "qualities": list(self.qualities),
            "priority": self.priority,
            "enabled": self.enabled,
            "endpoints": list(self.endpoints),
            "resolve": self.resolve.to_dict(),
        }
        if self.endpoints_url:
            out["endpoints_url"] = self.endpoints_url
        if self.endpoints_json_path:
            out["endpoints_json_path"] = self.endpoints_json_path
        if self.endpoints_ttl_s != 1800:
            out["endpoints_ttl_s"] = self.endpoints_ttl_s
        if self.headers:
            out["headers"] = dict(self.headers)
        if self.quality_map:
            out["quality_map"] = dict(self.quality_map)
        if self.match_isrc is not None:
            out["match_isrc"] = self.match_isrc.to_dict()
        if self.match_query is not None:
            out["match_query"] = self.match_query.to_dict()
        if self.duration_tolerance_s != 4.0:
            out["duration_tolerance_s"] = self.duration_tolerance_s
        if self.source_url:
            out["source_url"] = self.source_url
        if self.sha256:
            out["sha256"] = self.sha256
        if self.user_fields:
            out["user_fields"] = [dict(f) for f in self.user_fields]
        return out


@dataclass(frozen=True)
class ExtensionRepoEntry:
    """Entrada individual listada en un índice externo ``index.json``."""

    id: str
    name: str
    version: str
    manifest_url: str
    description: str = ""
    capabilities: tuple[str, ...] = ("stream",)
    qualities: tuple[str, ...] = ("lossless",)
    sha256: str = ""


@dataclass(frozen=True)
class ExtensionRepositoryIndex:
    """Índice externo de extensiones instalables en 1 clic."""

    name: str
    repo_url: str
    extensions: tuple[ExtensionRepoEntry, ...]
    description: str = ""
    schema_version: int = EXTENSION_SCHEMA_VERSION


@dataclass(frozen=True)
class ResolvedExtensionStream:
    """Resultado normalizado de una extensión para reproducción o descarga."""

    url: str
    ext: str
    acodec: str
    abr: int | None = None
    asr: int | None = None
    bit_depth: int | None = None
    lossless: bool = False
    provider: str = ""
    extension_id: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    can_download: bool = False
    endpoint: str = ""
    # Desfase de duración que el matching admitió; la descarga no debe ser más estricta.
    duration_tolerance_s: float = 0.0

    def to_stream_info(
        self,
        *,
        duration_ms: int = 0,
        requested_quality: str = "",
    ) -> dict[str, Any]:
        """Convierte al dict esperado por ``build_stream_playable_track``."""
        return {
            "url": self.url,
            "ext": self.ext,
            "acodec": self.acodec,
            "abr": self.abr,
            "asr": self.asr,
            "bit_depth": self.bit_depth,
            "duration_ms": int(duration_ms or 0),
            "lossless": bool(self.lossless),
            "provider": self.provider or self.extension_id,
            "extension_id": self.extension_id,
            "requested_quality": str(requested_quality or "").strip().lower(),
            "http_headers": dict(self.headers),
            "can_download": bool(self.can_download),
            "error": "",
        }


def _parse_step(raw: Any, name: str, *, require_url_path: bool = False) -> HttpStepSpec:
    if not isinstance(raw, dict):
        raise ValueError(f"{name} debe ser un objeto JSON.")
    path = str(raw.get("path") or "").strip()
    if not path:
        raise ValueError(f"{name}.path es obligatorio.")
    if not path.startswith("/"):
        path = "/" + path
    method = str(raw.get("method") or "GET").strip().upper()
    if method not in VALID_HTTP_METHODS:
        raise ValueError(f"{name}.method inválido: {method}")
    try:
        timeout_s = max(1.0, min(15.0, float(raw.get("timeout_s", 4.5))))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name}.timeout_s inválido.") from exc
    duration_unit = str(raw.get("duration_unit") or "s").strip().lower()
    if duration_unit not in ("s", "ms"):
        duration_unit = "s"
    url_path = str(raw.get("url_path") or ("url" if require_url_path else "")).strip()
    if require_url_path and not url_path:
        raise ValueError(f"{name}.url_path es obligatorio.")
    body = raw.get("body") if isinstance(raw.get("body"), dict) else {}
    url_encoding = str(raw.get("url_encoding") or "").strip().lower()
    if url_encoding not in VALID_URL_ENCODINGS:
        raise ValueError(f"{name}.url_encoding inválido: {url_encoding}")
    return HttpStepSpec(
        path=path,
        method=method,
        query=_clean_str_map(raw.get("query"), f"{name}.query"),
        headers=_clean_headers(raw.get("headers")),
        body=dict(body),
        timeout_s=timeout_s,
        items_path=str(raw.get("items_path") or "").strip(),
        id_path=str(raw.get("id_path") or "id").strip(),
        title_path=str(raw.get("title_path") or "title").strip(),
        artist_path=str(raw.get("artist_path") or "artist").strip(),
        duration_path=str(raw.get("duration_path") or "duration").strip(),
        duration_unit=duration_unit,
        isrc_path=str(raw.get("isrc_path") or "isrc").strip(),
        explicit_path=str(raw.get("explicit_path") or "explicit").strip(),
        url_path=url_path,
        url_encoding=url_encoding,
        inner_url_path=str(raw.get("inner_url_path") or "").strip(),
        headers_path=str(raw.get("headers_path") or "").strip(),
        container_path=str(raw.get("container_path") or "").strip(),
        codec_path=str(raw.get("codec_path") or "").strip(),
        bitrate_path=str(raw.get("bitrate_path") or "").strip(),
        sample_rate_path=str(raw.get("sample_rate_path") or "").strip(),
        bit_depth_path=str(raw.get("bit_depth_path") or "").strip(),
        lossless_path=str(raw.get("lossless_path") or "").strip(),
        default_container=str(raw.get("default_container") or "flac").strip().lower().lstrip("."),
        default_codec=str(raw.get("default_codec") or "").strip().lower(),
        default_lossless=bool(raw.get("default_lossless", False)),
    )


def parse_extension_manifest(raw: dict[str, Any]) -> AudioExtensionManifest:
    """Valida un diccionario JSON y construye un ``AudioExtensionManifest`` seguro."""
    if not isinstance(raw, dict):
        raise ValueError("El manifiesto debe ser un objeto JSON.")
    try:
        schema_version = int(raw.get("schema_version", 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("schema_version debe ser un entero.") from exc
    if schema_version != EXTENSION_SCHEMA_VERSION:
        raise ValueError(
            f"schema_version={schema_version} no soportada "
            f"(se requiere {EXTENSION_SCHEMA_VERSION})."
        )

    ext_id = str(raw.get("id") or "").strip().lower()
    if not _ID_RE.match(ext_id):
        raise ValueError(
            "id inválido: usa 2–48 caracteres en minúsculas [a-z0-9_-] "
            "empezando por letra o dígito."
        )
    name = str(raw.get("name") or "").strip()
    if not name or len(name) > 80:
        raise ValueError("name es obligatorio (máximo 80 caracteres).")
    version = str(raw.get("version") or "1.0.0").strip()[:32]

    raw_caps = raw.get("capabilities") or ["stream"]
    if not isinstance(raw_caps, list):
        raise ValueError("capabilities debe ser una lista.")
    caps = tuple(
        dict.fromkeys(
            str(c).strip().lower()
            for c in raw_caps
            if str(c).strip().lower() in VALID_CAPABILITIES
        )
    )
    if not caps:
        raise ValueError(f"capabilities debe incluir al menos uno de {VALID_CAPABILITIES}.")

    raw_quals = raw.get("qualities") or ["lossless"]
    if not isinstance(raw_quals, list):
        raise ValueError("qualities debe ser una lista.")
    quals = tuple(
        dict.fromkeys(
            str(q).strip().lower()
            for q in raw_quals
            if str(q).strip().lower() in VALID_EXT_QUALITIES
        )
    )
    if not quals:
        raise ValueError(f"qualities debe incluir al menos uno de {VALID_EXT_QUALITIES}.")

    protocol = str(raw.get("protocol") or "http_json").strip().lower()
    if protocol not in VALID_PROTOCOLS:
        raise ValueError(f"protocol={protocol} no soportado ({VALID_PROTOCOLS}).")

    raw_endpoints = raw.get("endpoints") or []
    if not isinstance(raw_endpoints, list):
        raise ValueError("endpoints debe ser una lista de URLs.")
    endpoints = tuple(dict.fromkeys(validate_endpoint_url(u) for u in raw_endpoints if str(u or "").strip()))

    endpoints_url = str(raw.get("endpoints_url") or "").strip()
    if endpoints_url:
        endpoints_url = validate_endpoint_url(endpoints_url)

    if protocol != "opensubsonic" and not endpoints and not endpoints_url:
        raise ValueError("Debes definir al menos una URL en endpoints o endpoints_url.")

    try:
        priority = max(0, min(9999, int(raw.get("priority", 100))))
    except (TypeError, ValueError) as exc:
        raise ValueError("priority debe ser un entero.") from exc
    try:
        endpoints_ttl_s = max(60, min(86_400, int(raw.get("endpoints_ttl_s", 1800))))
    except (TypeError, ValueError) as exc:
        raise ValueError("endpoints_ttl_s inválido.") from exc
    try:
        tolerance_s = max(1.0, min(15.0, float(raw.get("duration_tolerance_s", 4.0))))
    except (TypeError, ValueError) as exc:
        raise ValueError("duration_tolerance_s inválido.") from exc

    if protocol == "opensubsonic" and raw.get("resolve") is None:
        resolve_step = HttpStepSpec(path="/rest/stream.view", default_container="flac", default_lossless=True)
    else:
        resolve_step = _parse_step(raw.get("resolve"), "resolve", require_url_path=True)
    match_isrc = (
        _parse_step(raw["match_isrc"], "match_isrc")
        if raw.get("match_isrc") is not None
        else None
    )
    match_query = (
        _parse_step(raw["match_query"], "match_query")
        if raw.get("match_query") is not None
        else None
    )
    source_url = str(raw.get("source_url") or "").strip()
    if source_url:
        source_url = validate_endpoint_url(source_url)

    raw_fields = raw.get("user_fields") or []
    user_fields: list[dict[str, Any]] = []
    if isinstance(raw_fields, list):
        for f in raw_fields:
            if not isinstance(f, dict):
                continue
            fkey = str(f.get("key") or "").strip().lower()
            if not fkey or not _ID_RE.match(fkey):
                continue
            user_fields.append(
                {
                    "key": fkey,
                    "label": str(f.get("label") or fkey).strip()[:60],
                    "secret": bool(f.get("secret", False)),
                    "required": bool(f.get("required", False)),
                }
            )
    if protocol == "opensubsonic" and not user_fields:
        user_fields = [
            {"key": "endpoint", "label": "Server URL", "secret": False, "required": True},
            {"key": "username", "label": "Username", "secret": False, "required": True},
            {"key": "password", "label": "Password / Token", "secret": True, "required": True},
        ]

    return AudioExtensionManifest(
        id=ext_id,
        name=name,
        version=version,
        schema_version=schema_version,
        protocol=protocol,
        description=str(raw.get("description") or "").strip()[:240],
        capabilities=caps,
        qualities=quals,
        priority=priority,
        enabled=bool(raw.get("enabled", True)),
        endpoints=endpoints,
        endpoints_url=endpoints_url,
        endpoints_json_path=str(raw.get("endpoints_json_path") or "").strip(),
        endpoints_ttl_s=endpoints_ttl_s,
        headers=_clean_headers(raw.get("headers")),
        quality_map={
            k.lower(): v
            for k, v in _clean_str_map(raw.get("quality_map"), "quality_map").items()
        },
        match_isrc=match_isrc,
        match_query=match_query,
        resolve=resolve_step,
        duration_tolerance_s=tolerance_s,
        source_url=source_url,
        sha256=str(raw.get("sha256") or "").strip().lower(),
        user_fields=tuple(user_fields),
    )


def decode_stream_url_field(
    raw_value: Any,
    *,
    url_encoding: str = "",
    inner_url_path: str = "",
) -> str:
    """Extrae la URL final de audio soportando respuestas directas o ``base64_json``."""
    enc = str(url_encoding or "").strip().lower()
    if not enc:
        return str(raw_value or "").strip()
    text = str(raw_value or "").strip()
    if not text:
        return ""
    padded = text + ("=" * ((4 - len(text) % 4) % 4))
    try:
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
    except Exception:
        try:
            decoded = base64.b64decode(padded.encode("ascii")).decode("utf-8")
        except Exception:
            return ""
    if enc == "base64_text":
        return decoded.strip()
    if enc == "base64_json":
        try:
            payload = json.loads(decoded)
        except Exception:
            return ""
        if inner_url_path:
            val = extract_json_path(payload, inner_url_path)
            return str(val or "").strip()
        for candidate in ("urls[0]", "url", "streamUrl"):
            val = extract_json_path(payload, candidate)
            if val:
                return str(val).strip()
    return ""


def parse_repository_index(
    raw: dict[str, Any],
    *,
    repo_url: str = "",
) -> ExtensionRepositoryIndex:
    """Valida un índice de repositorio externo ``index.json`` v1."""
    if not isinstance(raw, dict):
        raise ValueError("El índice del repositorio debe ser un objeto JSON.")
    try:
        schema_version = int(raw.get("schema_version", 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("schema_version del índice debe ser un entero.") from exc
    if schema_version != EXTENSION_SCHEMA_VERSION:
        raise ValueError(f"schema_version={schema_version} no soportada.")
    name = str(raw.get("name") or "").strip()[:80]
    if not name:
        raise ValueError("El repositorio debe incluir un campo name.")
    raw_exts = raw.get("extensions")
    if not isinstance(raw_exts, list) or not raw_exts:
        raise ValueError("El repositorio debe listar al menos una extensión en extensions.")

    safe_repo = validate_endpoint_url(repo_url) if repo_url else ""
    entries: list[ExtensionRepoEntry] = []
    seen_ids: set[str] = set()
    for item in raw_exts:
        if not isinstance(item, dict):
            continue
        eid = str(item.get("id") or "").strip().lower()
        ename = str(item.get("name") or "").strip()[:80]
        if not _ID_RE.match(eid) or not ename or eid in seen_ids:
            continue
        raw_murl = str(item.get("manifest_url") or "").strip()
        if not raw_murl:
            continue
        if safe_repo and not raw_murl.startswith(("http://", "https://")):
            raw_murl = urljoin(safe_repo + ("/" if not safe_repo.endswith(".json") else ""), raw_murl)
        murl = validate_endpoint_url(raw_murl)
        caps = tuple(
            dict.fromkeys(
                str(c).strip().lower()
                for c in (item.get("capabilities") or ["stream"])
                if str(c).strip().lower() in VALID_CAPABILITIES
            )
        ) or ("stream",)
        quals = tuple(
            dict.fromkeys(
                str(q).strip().lower()
                for q in (item.get("qualities") or ["lossless"])
                if str(q).strip().lower() in VALID_EXT_QUALITIES
            )
        ) or ("lossless",)
        seen_ids.add(eid)
        entries.append(
            ExtensionRepoEntry(
                id=eid,
                name=ename,
                version=str(item.get("version") or "1.0.0").strip()[:32],
                manifest_url=murl,
                description=str(item.get("description") or "").strip()[:240],
                capabilities=caps,
                qualities=quals,
                sha256=str(item.get("sha256") or "").strip().lower(),
            )
        )
    if not entries:
        raise ValueError("El repositorio no contiene entradas válidas.")
    return ExtensionRepositoryIndex(
        name=name,
        repo_url=safe_repo,
        extensions=tuple(entries),
        description=str(raw.get("description") or "").strip()[:240],
        schema_version=schema_version,
    )


def _extract_duration_s(item: Any, step: HttpStepSpec) -> float | None:
    if not step.duration_path:
        return None
    raw = extract_json_path(item, step.duration_path)
    if raw is None or raw == "":
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if val <= 0:
        return None
    return val / 1000.0 if step.duration_unit == "ms" else val


def _extract_artists(raw_val: Any) -> list[str]:
    if isinstance(raw_val, list):
        out: list[str] = []
        for entry in raw_val:
            if isinstance(entry, dict):
                name = str(entry.get("name") or "").strip()
            else:
                name = str(entry or "").strip()
            if name and name not in out:
                out.append(name)
        return out
    if isinstance(raw_val, dict):
        name = str(raw_val.get("name") or "").strip()
        return [name] if name else []
    text = str(raw_val or "").strip()
    return [text] if text else []


def pick_best_match(
    items: list[Any],
    track: Any,
    step: HttpStepSpec,
    *,
    tolerance_s: float = 4.0,
) -> dict[str, Any] | None:
    """Selecciona el candidato más seguro reutilizando las reglas de matching del motor.

    1. Prioriza ISRC exacto (y descarta si ambos declaran ISRCs distintos).
    2. Exige coincidencia de grabación vía ``engine.download_matching._accept_result``
       (calificadores Live/Remix/Cover/Karaoke/Acoustic/Demo/Version, núcleo de
       título, plegado de acentos y artista) + edición Clean/Explicit + duración.
    """
    if not items:
        return None
    target_isrc = normalize_isrc(str(getattr(track, "isrc", "") or ""))
    target_title = str(getattr(track, "name", "") or "").strip()
    target_artist = str(getattr(track, "artist", "") or "").strip()
    target_dur_ms = int(getattr(track, "duration_ms", 0) or 0)
    target_dur_s = target_dur_ms / 1000.0 if target_dur_ms > 0 else 0.0
    requested_edition = _track_edition(track)

    best_score = -1.0
    best_payload: dict[str, Any] | None = None

    for item in items:
        if not isinstance(item, dict):
            continue
        cand_id = str(extract_json_path(item, step.id_path) or "").strip()
        if not cand_id:
            continue
        cand_isrc = normalize_isrc(str(extract_json_path(item, step.isrc_path) or ""))
        cand_title = str(extract_json_path(item, step.title_path) or "").strip()
        cand_artists = _extract_artists(extract_json_path(item, step.artist_path))
        cand_artist = ", ".join(cand_artists)
        cand_dur_s = _extract_duration_s(item, step)
        cand_exp_raw = (
            extract_json_path(item, step.explicit_path)
            if step.explicit_path
            else None
        )
        cand_edition = _explicit_edition(cand_title, cand_exp_raw)

        # Rechazar edición contraria (Clean cuando se pide Explicit, o viceversa)
        if (
            requested_edition is not None
            and cand_edition is not None
            and cand_edition != requested_edition
        ):
            continue

        # 1) Match exacto por ISRC (y veto si ambos tienen ISRC pero no coinciden)
        if target_isrc and cand_isrc:
            if cand_isrc != target_isrc:
                continue
            if target_dur_s > 0 and cand_dur_s is not None and abs(target_dur_s - cand_dur_s) > 15.0:
                continue
            return {
                "id": cand_id,
                "title": cand_title,
                "artist": cand_artist,
                "duration_s": cand_dur_s,
                "isrc": cand_isrc,
                "_raw": item,
            }

        # 2) Match por metadatos con las mismas reglas estrictas que YouTube/transferencias
        if target_dur_s > 0 and cand_dur_s is not None:
            if abs(target_dur_s - cand_dur_s) > float(tolerance_s):
                continue

        if target_title and cand_title:
            if not _accept_result(
                track,
                cand_title,
                int(round(cand_dur_s or 0)),
                cand_artists or None,
            ):
                continue

        title_sim = (
            _text_similarity(_core_title(_fold_match_text(target_title)), _core_title(_fold_match_text(cand_title)))
            if target_title and cand_title
            else 0.0
        )
        artist_sim = (
            _text_similarity(_fold_match_text(target_artist), _fold_match_text(cand_artist))
            if target_artist and cand_artist
            else 0.0
        )
        score = title_sim * 0.65 + artist_sim * 0.35
        if cand_dur_s is not None and target_dur_s > 0:
            score += max(0.0, 10.0 - abs(target_dur_s - cand_dur_s) * 2.0)
        if requested_edition is not None and cand_edition == requested_edition:
            score += 5.0
        if score > best_score:
            best_score = score
            best_payload = {
                "id": cand_id,
                "title": cand_title,
                "artist": cand_artist,
                "duration_s": cand_dur_s,
                "isrc": cand_isrc or "",
                "_raw": item,
            }

    return best_payload


def _slugify_extension_id(raw_id: str) -> str:
    slug = re.sub(r"[^a-z0-9_-]+", "-", str(raw_id or "").strip().lower()).strip("-_")
    slug = re.sub(r"-{2,}", "-", slug)[:48].rstrip("-_")
    if len(slug) < 2 or not slug[0].isalnum():
        slug = f"addon-{slug}" if slug else "external-addon"
    return slug[:48]


def _addon_settings(raw: Any) -> tuple[dict[str, str], dict[str, str]]:
    """Ajustes que declara un addon: valores por defecto y nombres de sus calidades.

    El protocolo espera que se manden siempre. Si enumera calidades, la primera es la
    mejor y mandarle otra palabra lo haría caer en su valor de reserva.
    """
    query: dict[str, str] = {}
    quality_map = {"high": "HIGH", "lossless": "LOSSLESS", "hires": "HI_RES"}
    for setting in raw if isinstance(raw, list) else []:
        if not isinstance(setting, dict):
            continue
        key = str(setting.get("key") or "").strip()
        if not key or key == "q":
            continue
        if key == "quality":
            options = [
                str(o.get("value")).strip() for o in setting.get("options") or []
                if isinstance(o, dict) and o.get("value") not in (None, "")
            ]
            if options:
                high = next((o for o in options if "high" in o.lower() or "320" in o), options[-1])
                quality_map = {"high": high, "lossless": options[0], "hires": options[0]}
            continue
        default = setting.get("default")
        if isinstance(default, bool):
            default = str(default).lower()
        if isinstance(default, (str, int, float)) and str(default):
            query[key] = str(default)
    return query, quality_map


def adapt_external_addon_manifest(
    raw: dict[str, Any],
    *,
    base_url: str,
) -> dict[str, Any] | None:
    """Adapta un ``manifest.json`` de addon HTTP de música (formato BitChord) a esquema v1.

    Devuelve ``None`` si el objeto no parece un addon HTTP externo.
    Lanza ``ValueError`` si el addon exige autenticación exclusiva de la app oficial
    de BitChord (``bitchordAuth: true``).
    """
    if not isinstance(raw, dict) or "schema_version" in raw:
        return None
    resources = raw.get("resources")
    if not isinstance(resources, list):
        return None
    res_set = {str(r).strip().lower() for r in resources if r}
    # Sin ``stream`` aún puede servir: cada resultado trae su propio ``streamURL``.
    if "search" not in res_set:
        return None
    if bool(raw.get("bitchordAuth")):
        raise ValueError(
            "Este addon exige autenticación exclusiva de la app oficial de BitChord "
            "(bitchordAuth=true) y rechaza clientes externos."
        )
    if not base_url:
        raise ValueError(
            "Los addons HTTP externos deben instalarse desde su URL para conocer el endpoint base."
        )
    safe_base = validate_endpoint_url(base_url)
    ext_id = _slugify_extension_id(str(raw.get("id") or raw.get("name") or "addon"))
    name = str(raw.get("name") or ext_id).strip()[:80]
    version = str(raw.get("version") or "1.0.0").strip()[:32]
    description = str(raw.get("description") or "").strip()[:240]
    settings_query, quality_map = _addon_settings(raw.get("settings"))
    no_downloads = str(raw.get("allowDownloads", "1")).strip().lower() in ("0", "false")
    return {
        "schema_version": EXTENSION_SCHEMA_VERSION,
        "protocol": "http_json",
        "id": ext_id,
        "name": name,
        "version": version,
        "description": description,
        "capabilities": ["stream"] if no_downloads else ["stream", "download"],
        "qualities": ["high", "lossless", "hires"],
        "endpoints": [safe_base],
        "quality_map": quality_map,
        "match_query": {
            "path": "/search",
            "query": {**settings_query, "q": "{query}"},
            "url_path": "streamURL",
            "container_path": "format",
            "lossless_path": "audioQuality",
            "items_path": "tracks",
            "id_path": "id",
            "title_path": "title",
            "artist_path": "artist",
            "duration_path": "duration",
            "duration_unit": "s",
            "isrc_path": "isrc",
            "explicit_path": "explicit",
        },
        "resolve": {
            "path": "/stream/{id}",
            "query": {**settings_query, "quality": "{quality}"},
            "url_path": "url",
            "container_path": "container|containerFormat|format|fileCodec|codec",
            "codec_path": "codec|fileCodec|format",
            "bitrate_path": "bitrate",
            "sample_rate_path": "sampleRate",
            "bit_depth_path": "bitDepth",
            "lossless_path": "quality|streamQuality|audioQuality",
            "default_container": "flac",
            "default_lossless": False,
        },
    }


def infer_lossless(container: str, explicit: Any, default_lossless: bool, codec: str = "") -> bool:
    """Determina si el stream devuelto es realmente lossless.

    Un contenedor o códec con pérdida nunca lo es, diga lo que diga el manifiesto.
    ``m4a``/``mp4`` exige códec ALAC/FLAC o que la respuesta lo declare.
    """
    cont = str(container or "").strip().lower()
    cod = str(codec or "").strip().lower()
    if cont in _LOSSY_FORMATS or cod in _LOSSY_FORMATS or cod.startswith(("mp4a", "he-aac")):
        return False
    flag: bool | None = explicit if isinstance(explicit, bool) else None
    if isinstance(explicit, str):
        low = explicit.strip().lower()
        if (
            low in ("true", "1", "yes", "lossless", "hi_res", "hires", "hi-res")
            or low.startswith("lossless")
            or "hi-res" in low
            or "hi_res" in low
        ):
            flag = True
        elif (
            low in ("false", "0", "no", "lossy", "high", "medium", "low")
            or low.endswith("kbps")
        ):
            flag = False
    if flag is not None:
        return flag
    if cont in ("m4a", "mp4"):
        return cod in ("alac", "flac")
    return default_lossless or cont in _LOSSLESS_CONTAINERS


__all__ = [
    "AudioExtensionManifest",
    "EXTENSION_SCHEMA_VERSION",
    "ExtensionRepoEntry",
    "ExtensionRepositoryIndex",
    "HttpStepSpec",
    "ResolvedExtensionStream",
    "VALID_CAPABILITIES",
    "VALID_EXT_QUALITIES",
    "VALID_HTTP_METHODS",
    "VALID_PROTOCOLS",
    "VALID_URL_ENCODINGS",
    "adapt_external_addon_manifest",
    "decode_stream_url_field",
    "extract_json_path",
    "infer_lossless",
    "is_private_url",
    "parse_extension_manifest",
    "parse_repository_index",
    "pick_best_match",
    "render_template",
    "validate_endpoint_url",
]
