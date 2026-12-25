"""core/platform.py — Detección de plataforma móvil/Android y helpers de almacenamiento.

Módulo puro (sin importar Flet al cargar) consumido por ``ui``, ``core``,
``services`` y ``engine`` para adaptar comportamiento entre escritorio y Android,
así como el modo vista previa móvil (``--mobile`` / ``--mobile=WxH``).
"""

from __future__ import annotations

import os
import re
import sys
import threading
from pathlib import Path
from typing import Any, Sequence

DEFAULT_MOBILE_SIZE: tuple[int, int] = (390, 844)
_MOBILE_DIM_RE = re.compile(r"^(\d+)[xX](\d+)$")
_mobile_preview: bool = False
_android_runtime: bool = False


def get_storage_data_dir() -> Path | None:
    """Devuelve la ruta de ``FLET_APP_STORAGE_DATA`` si está definida."""
    raw = os.environ.get("FLET_APP_STORAGE_DATA", "").strip()
    return Path(raw) if raw else None


def get_storage_cache_dir() -> Path | None:
    """Devuelve la ruta de ``FLET_APP_STORAGE_CACHE`` si está definida."""
    raw = os.environ.get("FLET_APP_STORAGE_CACHE", "").strip()
    return Path(raw) if raw else None


def get_storage_temp_dir() -> Path | None:
    """Devuelve la ruta de ``FLET_APP_STORAGE_TEMP`` si está definida."""
    raw = os.environ.get("FLET_APP_STORAGE_TEMP", "").strip()
    return Path(raw) if raw else None


def _page_is_android(page: Any) -> bool:
    if page is None:
        return False
    platform = getattr(page, "platform", None)
    if platform is None:
        return False
    value = getattr(platform, "value", platform)
    return str(value).strip().lower() in ("android", "pageplatform.android")


def is_android(page: Any = None) -> bool:
    """Detecta si la aplicación corre en Android.

    Comprueba ``page.platform == ft.PagePlatform.ANDROID`` (cuando se pasa
    ``page``), la variable ``FLET_APP_STORAGE_DATA``, ``sys.platform == "android"``
    o la variable ``ANDROID_ROOT``.
    """
    if _android_runtime or _page_is_android(page):
        return True
    if os.environ.get("FLET_APP_STORAGE_DATA", "").strip():
        return True
    if sys.platform == "android":
        return True
    if os.environ.get("ANDROID_ROOT", "").strip():
        return True
    return False


def set_android_runtime(enabled: bool) -> None:
    """Propaga la detección de la página a servicios y trabajadores sin Flet."""
    global _android_runtime
    _android_runtime = enabled


_M_MMAP_THRESHOLD = -3  # malloc.h de glibc


def return_freed_memory_to_os() -> bool:
    """Hace que glibc devuelva al sistema los bloques grandes al liberarlos.

    glibc sube solo su umbral de ``mmap`` (hasta 32 MiB) cuando se liberan
    bloques grandes: portadas y JSON de catálogo pasan entonces a los heaps, que
    quedan fragmentados y no se devuelven. Fijarlo en 128 KiB redujo a la mitad
    la memoria retenida en la prueba con hilos; limitar las arenas no ayudó.
    """
    if not sys.platform.startswith("linux") or is_android():
        return False
    try:
        import ctypes

        return ctypes.CDLL(None).mallopt(_M_MMAP_THRESHOLD, 128 * 1024) == 1
    except (AttributeError, OSError):  # musl no tiene mallopt
        return False


_CA_ENV_VARS = ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE")
_ANDROID_CA_DIRS = (
    "/apex/com.android.conscrypt/cacerts",
    "/system/etc/security/cacerts",
)
_PERSISTENT_CA_PATH: str | None = None
_ORIG_CERTIFI_WHERE: Any = None


def _is_under_dir(path: Path, base: Path | None) -> bool:
    if base is None:
        return False
    try:
        path.resolve().relative_to(base.resolve())
        return True
    except (OSError, ValueError):
        return False


def is_ephemeral_ca_path(path: str | Path | None) -> bool:
    """Indica si ``path`` vive en ``cache/`` o un directorio temporal purgable por Android."""
    if not path:
        return False
    raw = str(path).strip()
    if not raw:
        return False
    p = Path(raw)
    data_dir = get_storage_data_dir()
    if _is_under_dir(p, data_dir):
        return False
    if _is_under_dir(p, get_storage_cache_dir()) or _is_under_dir(p, get_storage_temp_dir()):
        return True
    lower_parts = [part.lower() for part in p.parts]
    if "cache" in lower_parts:
        return True
    name_low = p.name.lower()
    if name_low.startswith("tmp") and name_low.endswith("cacert.pem"):
        return True
    return False


def classify_ca_path(path: str | None) -> str:
    """Clasifica una ruta CA sin divulgar la ruta: persistente, temporal, ausente o sin definir."""
    if not path or not str(path).strip():
        return "sin definir"
    if not os.path.isfile(path):
        return "ausente"
    return "temporal" if is_ephemeral_ca_path(path) else "persistente"


def _patch_loaded_tls_defaults(ca_path: str) -> None:
    """Actualiza defaults CA ya importados en ``certifi``, ``requests`` y ``curl_cffi``."""
    global _PERSISTENT_CA_PATH, _ORIG_CERTIFI_WHERE
    _PERSISTENT_CA_PATH = ca_path

    certifi_mod = sys.modules.get("certifi")
    if certifi_mod is not None and _ORIG_CERTIFI_WHERE is None:
        _ORIG_CERTIFI_WHERE = getattr(certifi_mod, "where", None)

    def _where() -> str:
        if _PERSISTENT_CA_PATH and os.path.isfile(_PERSISTENT_CA_PATH):
            return _PERSISTENT_CA_PATH
        if callable(_ORIG_CERTIFI_WHERE):
            return str(_ORIG_CERTIFI_WHERE())
        return ca_path

    if certifi_mod is not None:
        try:
            certifi_mod.where = _where  # type: ignore[attr-defined]
        except Exception:
            pass
        core_mod = sys.modules.get("certifi.core")
        if core_mod is not None:
            try:
                core_mod.where = _where  # type: ignore[attr-defined]
            except Exception:
                pass

    req_certs = sys.modules.get("requests.certs")
    if req_certs is not None:
        try:
            req_certs.where = _where  # type: ignore[attr-defined]
        except Exception:
            pass
    for mod_name in ("requests.utils", "requests.adapters"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "DEFAULT_CA_BUNDLE_PATH"):
            try:
                setattr(mod, "DEFAULT_CA_BUNDLE_PATH", ca_path)
            except Exception:
                pass

    for mod_name in ("curl_cffi.curl", "curl_cffi.requests.session", "curl_cffi.requests"):
        mod = sys.modules.get(mod_name)
        if mod is not None and hasattr(mod, "DEFAULT_CACERT"):
            try:
                setattr(mod, "DEFAULT_CACERT", ca_path)
            except Exception:
                pass


def _materialize_certifi_bundle() -> str | None:
    """Materializa ``certifi.contents()`` de forma atómica en almacenamiento persistente.

    Nunca acepta una ruta temporal (``cache/tmp*cacert.pem``) aunque exista al arrancar,
    porque Android puede purgar ``cache/`` con la app en segundo plano.
    """
    try:
        import certifi
    except Exception:
        return None

    data_dir = get_storage_data_dir()
    if data_dir is not None:
        try:
            pem_text = certifi.contents()
            if pem_text:
                pem_bytes = pem_text.encode("ascii")
                data_dir.mkdir(parents=True, exist_ok=True)
                dest = data_dir / "cacert.pem"
                needs_write = True
                if dest.is_file():
                    try:
                        needs_write = dest.read_bytes() != pem_bytes
                    except OSError:
                        needs_write = True
                if needs_write:
                    tmp = data_dir / f"cacert.pem.{os.getpid()}.tmp"
                    tmp.write_bytes(pem_bytes)
                    os.replace(tmp, dest)
                if dest.is_file() and dest.stat().st_size > 0:
                    return str(dest)
        except Exception:
            pass

    try:
        where_path = certifi.where()
        if (
            where_path
            and os.path.isfile(where_path)
            and os.path.getsize(where_path) > 0
            and not is_ephemeral_ca_path(where_path)
        ):
            return where_path
    except Exception:
        pass

    fallback_storage = get_storage_cache_dir() or get_storage_temp_dir()
    if fallback_storage is None:
        return None
    try:
        pem_text = certifi.contents()
        if not pem_text:
            return None
        pem_bytes = pem_text.encode("ascii")
        fallback_storage.mkdir(parents=True, exist_ok=True)
        dest = fallback_storage / "cacert.pem"
        if not dest.is_file() or dest.read_bytes() != pem_bytes:
            tmp = fallback_storage / f"cacert.pem.{os.getpid()}.tmp"
            tmp.write_bytes(pem_bytes)
            os.replace(tmp, dest)
        if dest.is_file() and dest.stat().st_size > 0:
            return str(dest)
    except Exception:
        return None
    return None


def ensure_android_ca_bundle() -> str | None:
    """Sanea variables CA rotas o temporales y fija un bundle PEM persistente en Android.

    Elimina ``REQUESTS_CA_BUNDLE``, ``CURL_CA_BUNDLE`` y ``SSL_CERT_FILE`` si
    apuntan a rutas inexistentes o temporales (``cache/tmp*cacert.pem``),
    materializa ``cacert.pem`` en datos privados persistentes y actualiza los
    defaults ya importados de ``certifi``, ``requests`` y ``curl_cffi``.
    """
    for var in _CA_ENV_VARS:
        val = os.environ.get(var, "").strip()
        if var in os.environ and (not val or not os.path.exists(val) or is_ephemeral_ca_path(val)):
            os.environ.pop(var, None)

    ca_path = _materialize_certifi_bundle()
    if ca_path and os.path.isfile(ca_path):
        for var in _CA_ENV_VARS:
            os.environ[var] = ca_path
        _patch_loaded_tls_defaults(ca_path)
        return ca_path

    for ca_dir in _ANDROID_CA_DIRS:
        if os.path.isdir(ca_dir):
            os.environ.setdefault("SSL_CERT_DIR", ca_dir)
            os.environ.setdefault("REQUESTS_CA_BUNDLE", ca_dir)
            os.environ.setdefault("CURL_CA_BUNDLE", ca_dir)
            return ca_dir
    return None


def android_tls_verify() -> str | bool:
    """Devuelve la ruta CA persistente en Android o ``True`` en escritorio."""
    if not is_android():
        return True
    ca_path = ensure_android_ca_bundle()
    if ca_path and os.path.exists(ca_path):
        return ca_path
    return True


_HTTPX_CONTEXT: Any = None
_HTTPX_CONTEXT_LOCK = threading.Lock()


def shared_httpx_verify() -> Any:
    """Valor de ``verify`` para ``httpx`` con un único contexto TLS por proceso.

    Cada ``httpx.Client`` sin ``verify`` relee el almacén de ``certifi``: unos
    0,3 s de CPU por cliente en Windows. En Android conserva la ruta CA propia.
    """
    global _HTTPX_CONTEXT
    if is_android():
        return android_tls_verify()
    with _HTTPX_CONTEXT_LOCK:
        if _HTTPX_CONTEXT is None:
            import httpx

            _HTTPX_CONTEXT = httpx.create_ssl_context()
        return _HTTPX_CONTEXT


_REQUESTS_ADAPTER: Any = None


def share_requests_tls(session: Any) -> Any:
    """Hace que ``session`` valide TLS con un contexto común y la devuelve.

    ``requests`` relee ``certifi`` en cada conexión nueva. No se aplica en
    Android ni con un almacén CA propio en el entorno, que conservan su ruta.
    """
    global _REQUESTS_ADAPTER
    if is_android() or any(os.environ.get(var) for var in _CA_ENV_VARS):
        return session
    with _HTTPX_CONTEXT_LOCK:
        if _REQUESTS_ADAPTER is None:
            import ssl

            import certifi
            from requests.adapters import HTTPAdapter

            context = ssl.create_default_context(cafile=certifi.where())

            class _SharedTlsAdapter(HTTPAdapter):
                def init_poolmanager(self, *args: Any, **kwargs: Any) -> None:
                    super().init_poolmanager(*args, ssl_context=context, **kwargs)

                def cert_verify(self, conn: Any, url: str, verify: Any, cert: Any) -> None:
                    # Otro valor modificaría el contexto que usan las demás sesiones.
                    if verify is not True or cert:
                        raise ValueError("La sesión TLS compartida exige verify=True")
                    super().cert_verify(conn, url, verify, cert)
                    conn.ca_certs = None  # ya cargados en ``context``

            _REQUESTS_ADAPTER = _SharedTlsAdapter
        adapter = _REQUESTS_ADAPTER
    session.mount("https://", adapter())
    return session


def parse_mobile_args(argv: Sequence[str] | None = None) -> tuple[int, int] | None:
    """Parsea ``--mobile`` y ``--mobile=WxH`` desde argumentos CLI.

    Devuelve ``(390, 844)`` para ``--mobile``, ``(W, H)`` para ``--mobile=WxH``
    con dimensiones positivas, o ``None`` si la bandera no está presente.
    """
    args = sys.argv[1:] if argv is None else list(argv)
    for arg in args:
        if arg == "--mobile":
            return DEFAULT_MOBILE_SIZE
        if arg.startswith("--mobile="):
            spec = arg.split("=", 1)[1].strip()
            match = _MOBILE_DIM_RE.match(spec)
            if match:
                width = int(match.group(1))
                height = int(match.group(2))
                if width > 0 and height > 0:
                    return (width, height)
            return DEFAULT_MOBILE_SIZE
    return None


def set_mobile_preview(enabled: bool) -> None:
    """Activa o desactiva el modo vista previa móvil en escritorio."""
    global _mobile_preview
    _mobile_preview = bool(enabled)


def is_mobile_preview() -> bool:
    """Indica si el modo vista previa móvil está activo."""
    return _mobile_preview


def is_compact(page: Any = None, threshold: int = 600) -> bool:
    """Indica si la UI debe usar diseño compacto (móvil/ventana estrecha)."""
    if is_android(page) or is_mobile_preview():
        return True
    if page is not None:
        width = getattr(page, "width", None)
        if not width:
            win = getattr(page, "window", None)
            width = getattr(win, "width", None) if win is not None else None
        if isinstance(width, (int, float)) and width > 0 and width < threshold:
            return True
    return False


__all__ = [
    "DEFAULT_MOBILE_SIZE",
    "android_tls_verify",
    "share_requests_tls",
    "shared_httpx_verify",
    "classify_ca_path",
    "ensure_android_ca_bundle",
    "get_storage_cache_dir",
    "get_storage_data_dir",
    "get_storage_temp_dir",
    "is_android",
    "is_compact",
    "is_ephemeral_ca_path",
    "is_mobile_preview",
    "parse_mobile_args",
    "set_android_runtime",
    "set_mobile_preview",
]
