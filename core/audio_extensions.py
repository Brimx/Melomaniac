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
import ipaddress
import re
from typing import Any
from urllib.parse import quote, urlparse

from engine.download_matching import (
    _accept_result,
    _explicit_edition,
    _fold_match_text,
    _track_edition,
)
from engine.normalizer import core_title as _core_title, normalize_isrc

EXTENSION_SCHEMA_VERSION: int = 1
VALID_CAPABILITIES: tuple[str, ...] = ("stream", "download")
VALID_EXT_QUALITIES: tuple[str, ...] = ("high", "lossless", "hires")
VALID_HTTP_METHODS: tuple[str, ...] = ("GET", "POST")

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,47}$")
_PLACEHOLDER_RE = re.compile(r"\{([a-z_]+)\}")
_PATH_TOKEN_RE = re.compile(r"([^\.\[\]]+)|\[(\d+)\]")
_FORBIDDEN_HEADERS = frozenset({"host", "content-length", "transfer-encoding", "connection"})
_LOSSLESS_CONTAINERS = frozenset({"flac", "alac", "wav", "aiff"})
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
    """Extrae un valor anidado de dict/list usando rutas tipo ``data.items[0].url``."""
    expr = str(path or "").strip()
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
        return out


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

    raw_endpoints = raw.get("endpoints") or []
    if not isinstance(raw_endpoints, list):
        raise ValueError("endpoints debe ser una lista de URLs.")
    endpoints = tuple(dict.fromkeys(validate_endpoint_url(u) for u in raw_endpoints if str(u or "").strip()))

    endpoints_url = str(raw.get("endpoints_url") or "").strip()
    if endpoints_url:
        endpoints_url = validate_endpoint_url(endpoints_url)

    if not endpoints and not endpoints_url:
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

    return AudioExtensionManifest(
        id=ext_id,
        name=name,
        version=version,
        schema_version=schema_version,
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


def infer_lossless(container: str, explicit: Any, default_lossless: bool) -> bool:
    """Determina si el stream devuelto es realmente lossless."""
    if isinstance(explicit, bool):
        return explicit
    if isinstance(explicit, str) and explicit.strip():
        low = explicit.strip().lower()
        if low in ("true", "1", "yes", "lossless", "hi_res", "hires", "hi-res"):
            return True
        if low in ("false", "0", "no", "lossy", "high", "medium", "low"):
            return False
    if default_lossless:
        return True
    return str(container or "").strip().lower() in _LOSSLESS_CONTAINERS


__all__ = [
    "AudioExtensionManifest",
    "EXTENSION_SCHEMA_VERSION",
    "HttpStepSpec",
    "ResolvedExtensionStream",
    "VALID_CAPABILITIES",
    "VALID_EXT_QUALITIES",
    "VALID_HTTP_METHODS",
    "extract_json_path",
    "infer_lossless",
    "parse_extension_manifest",
    "pick_best_match",
    "render_template",
    "validate_endpoint_url",
]
