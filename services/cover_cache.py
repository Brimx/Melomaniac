"""
services/cover_cache.py — Caché común portadas playlists/álbumes
Archivos hash en config/cover_cache/ + índice JSON atómico. Deduplica por URL, límite tamaño, fallback remoto.
"""

from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Optional

if TYPE_CHECKING:
    import requests


def __getattr__(name: str):
    if name == "requests":
        import requests

        globals()["requests"] = requests
        return requests
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

from core.config import COVER_HTTP_TIMEOUT as TIMEOUT
from core.config import COVER_MAX_BYTES as MAX_BYTES
from core.platform import share_requests_tls
from services.authentication import CONFIG_DIR, ensure_config_dir

CACHE_DIR = CONFIG_DIR / "cover_cache"
THUMB_CACHE_DIR = CACHE_DIR / "thumbs"
INDEX_JSON = CACHE_DIR / "index.json"

_LOCK = threading.RLock()
# Aparte: crear la sesión importa ``requests`` y carga certificados (segundos en un móvil).
_SESSION_LOCK = threading.Lock()

# El índice se lee una vez por mtime/tamaño: `cached_path_for_url` se llama por
# cada miniatura y releer el JSON completo en cada fila es O(n) por fila.
_INDEX_MEMO: tuple[Path, int, int, dict] | None = None

# Data URIs / bytes ya cargados, por archivo+mtime: acotados con FIFO (64) para
# evitar picos de RAM en Python y recodificación repetida.
_MEMO_MAX = 64
_DATA_URI_MEMO: dict[tuple[str, int, int], str] = {}
_BYTES_MEMO: dict[tuple[str, int, int], bytes] = {}
# Miniaturas locales materializadas en disco (data URI -> ruta absoluta en THUMB_CACHE_DIR).
_THUMB_MEMO_MAX = 512
_THUMB_PATH_MEMO: dict[str, str] = {}

# Sesión común: abrir una por portada relee los certificados CA (~0,3 s de CPU
# en Windows) y repite el saludo TLS con el mismo CDN.
_SESSION: Optional[requests.Session] = None

# Ext por MIME
MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


def _index_read() -> dict:
    """Índice para consultar, sin candado y sin copiar: no modificar el resultado.

    La interfaz lo pide por cada portada que dibuja, y quien escribe retiene
    ``_LOCK`` mientras guarda o poda. El archivo se sustituye de una vez, así que
    leerlo a la vez es seguro.
    """
    global _INDEX_MEMO
    path = Path(INDEX_JSON)
    try:
        st = path.stat()
    except OSError:
        return {}
    memo = _INDEX_MEMO
    if memo is not None and memo[:3] == (path, st.st_mtime_ns, st.st_size):
        return memo[3]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raw = {}
    idx = raw if isinstance(raw, dict) else {}
    _INDEX_MEMO = (path, st.st_mtime_ns, st.st_size, idx)
    return idx


def _index_load() -> dict:
    global _INDEX_MEMO
    with _LOCK:
        path = Path(INDEX_JSON)
        try:
            st = path.stat()
        except OSError:
            _INDEX_MEMO = None
            return {}
        memo = _INDEX_MEMO
        if (
            memo is not None
            and memo[0] == path
            and memo[1] == st.st_mtime_ns
            and memo[2] == st.st_size
        ):
            return dict(memo[3])
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            idx = raw if isinstance(raw, dict) else {}
        except Exception:
            idx = {}
        _INDEX_MEMO = (path, st.st_mtime_ns, st.st_size, idx)
        return dict(idx)


def _index_save(idx: dict) -> None:
    global _INDEX_MEMO
    with _LOCK:
        ensure_config_dir()
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = INDEX_JSON.with_suffix(".tmp")
        try:
            serialized = json.dumps(idx, ensure_ascii=False, indent=2)
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(serialized)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, INDEX_JSON)
            try:
                st = Path(INDEX_JSON).stat()
                _INDEX_MEMO = (Path(INDEX_JSON), st.st_mtime_ns, st.st_size, dict(idx))
            except OSError:
                _INDEX_MEMO = None
        except Exception:
            try:
                if tmp.exists():
                    tmp.unlink()
            except Exception:
                pass


def _hash_url(url: str) -> str:
    return hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]


def cached_bytes(url: str) -> Optional[bytes]:
    """Bytes crudos de la portada cacheada en disco, o ``None`` si no existe.

    En Flet 1.x ``ft.Image.src`` acepta ``bytes`` por MessagePack binario,
    evitando el +33 % de tamaño y el coste de codificar/decodificar base64.
    """
    path = cached_path_for_url(url)
    if path is None or not path.is_file():
        return None
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    hit = _BYTES_MEMO.get(key)
    if hit is not None:
        return hit
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if len(_BYTES_MEMO) >= _MEMO_MAX:
        _BYTES_MEMO.pop(next(iter(_BYTES_MEMO)), None)
    _BYTES_MEMO[key] = raw
    return raw


def cached_data_uri(url: str) -> Optional[str]:
    """Data URI de la portada ya cacheada, o ``None`` si no está en disco.

    ``ft.Image`` acepta URL, asset, base64 o bytes, pero no rutas absolutas
    (``flet/controls/core/image.py``). Mantenida para consumidores que exigen
    string ``data:``; las miniaturas UI prefieren ``cached_bytes``.
    """
    path = cached_path_for_url(url)
    if path is None or not path.is_file():
        return None
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        return None
    hit = _DATA_URI_MEMO.get(key)
    if hit is not None:
        return hit
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    mime = mimetypes.guess_type(path.name)[0] or "image/jpeg"
    uri = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
    if len(_DATA_URI_MEMO) >= _MEMO_MAX:
        _DATA_URI_MEMO.pop(next(iter(_DATA_URI_MEMO)), None)
    _DATA_URI_MEMO[key] = uri
    return uri


def cached_path_for_url(url: str) -> Optional[Path]:
    """Ruta local si existe en índice y archivo presente, si no None (caller usa URL remota)."""
    if not url:
        return None
    h = _hash_url(url)
    idx = _index_read()
    entry = idx.get(h) or idx.get(url)
    if not isinstance(entry, dict):
        return None
    p = entry.get("local_path") or entry.get("path") or ""
    if not p:
        return None
    path = Path(p) if Path(p).is_absolute() else CACHE_DIR / Path(p).name
    # índice legacy guarda solo filename
    if not path.exists():
        # busca por hash prefijo
        for cand in CACHE_DIR.glob(f"{h}.*"):
            if cand.exists():
                return cand
        return None
    return path


def _album_index_key(album_key: str) -> str:
    """Clave de índice para un álbum ya normalizado por el llamador.

    Se guarda con prefijo para no colisionar con los hashes de URL.
    """
    return f"album:{album_key}"


def _artist_index_key(artist_key: str) -> str:
    """Clave de índice para la foto de perfil de un artista."""
    return f"artist:{artist_key}"


def get_artist_cover(artist_key: str) -> Optional[Path]:
    """Foto cacheada para ``artist_key``, o ``None`` si no existe."""
    if not artist_key:
        return None
    entry = _index_read().get(_artist_index_key(artist_key))
    if not isinstance(entry, dict):
        return None
    p = entry.get("local_path") or ""
    if not p:
        return None
    path = Path(p) if Path(p).is_absolute() else CACHE_DIR / Path(p).name
    return path if path.exists() else None


def set_artist_cover(artist_key: str, local_path: Path | str, *, source: str = "") -> None:
    """Asocia ``artist_key`` a una foto de perfil ya guardada en ``CACHE_DIR``."""
    if not artist_key:
        return
    path = Path(local_path)
    if not path.exists():
        return
    with _LOCK:
        idx = _index_load()
        idx[_artist_index_key(artist_key)] = {
            "local_path": str(path),
            "source": source,
            "cached_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _index_save(idx)


def get_album_cover(album_key: str) -> Optional[Path]:
    """Portada cacheada para ``album_key``, o ``None`` si no hay o el archivo faltó."""
    if not album_key:
        return None
    entry = _index_read().get(_album_index_key(album_key))
    if not isinstance(entry, dict):
        return None
    p = entry.get("local_path") or ""
    if not p:
        return None
    path = Path(p) if Path(p).is_absolute() else CACHE_DIR / Path(p).name
    return path if path.exists() else None


def set_album_cover(album_key: str, local_path: Path | str, *, source: str = "") -> None:
    """Asocia ``album_key`` a una portada ya presente en el caché.

    El archivo debe existir ya; esta función solo escribe el puntero, no copia.
    """
    if not album_key:
        return
    path = Path(local_path)
    if not path.exists():
        return
    with _LOCK:
        idx = _index_load()
        idx[_album_index_key(album_key)] = {
            "local_path": str(path),
            "source": source,
            "cached_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _index_save(idx)


def _shared_session() -> requests.Session:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = share_requests_tls(__getattr__("requests").Session())
        return _SESSION


def download_image_to(
    url: str,
    dest_dir: Path | str,
    stem: str,
    session: Optional[requests.Session] = None,
) -> Optional[Path]:
    """Descarga una imagen HTTP(S) de forma atómica en ``dest_dir / <stem><ext>``.

    Devuelve la ruta final o ``None`` si la URL es inválida, falla la descarga,
    supera ``MAX_BYTES`` o está vacía. No modifica ``INDEX_JSON``.
    """
    if not url or not url.startswith(("http://", "https://")):
        return None
    target_dir = Path(dest_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    sess = session or _shared_session()
    resp = None
    tmp_path: Optional[Path] = None
    try:
        resp = sess.get(url, timeout=TIMEOUT, stream=True)
        if resp.status_code != 200:
            return None
        ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = MIME_EXT.get(ctype) or mimetypes.guess_extension(ctype) or ".jpg"
        clen = resp.headers.get("Content-Length")
        if clen and clen.isdigit() and int(clen) > MAX_BYTES:
            return None
        tmp_path = target_dir / f".tmp_{stem}{ext}"
        final_path = target_dir / f"{stem}{ext}"
        total = 0
        with open(tmp_path, "wb") as f:
            for chunk in resp.iter_content(8192):
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_BYTES:
                    return None
                f.write(chunk)
        try:
            sz = tmp_path.stat().st_size
            if sz == 0 or sz > MAX_BYTES:
                tmp_path.unlink(missing_ok=True)
                return None
        except OSError:
            return None
        os.replace(tmp_path, final_path)
        tmp_path = None
        return final_path
    except Exception:
        return None
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        if resp is not None:
            resp.close()  # devuelve la conexión aunque el cuerpo no se leyera


def ensure_cached(url: str, session: Optional[requests.Session] = None) -> Optional[Path]:
    """Descarga si no existe, retorna path local o None si falla/límite (fallback remoto)."""
    if not url or not url.startswith(("http://", "https://")):
        return None
    h = _hash_url(url)
    # dedup: ya cacheado
    existing = cached_path_for_url(url)
    if existing and existing.exists():
        return existing
    final_path = download_image_to(url, CACHE_DIR, h, session=session)
    if final_path is None:
        return None
    try:
        total = final_path.stat().st_size
    except OSError:
        total = 0
    mime = mimetypes.guess_type(final_path.name)[0] or "image/jpeg"
    # actualiza índice bajo lock para no competir con prune_cover_cache.
    with _LOCK:
        idx = _index_load()
        idx[h] = {
            "url": url,
            "local_path": str(final_path),
            "mime": mime,
            "size": total,
            "cached_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        _index_save(idx)
    return final_path


def prune_cover_cache(
    *,
    max_entries: int = 500,
    max_bytes: int = 100 * 1024 * 1024,
) -> int:
    """Poda ``config/cover_cache`` eliminando huérfanos y entradas más antiguas.

    Respeta ambos límites (``max_entries`` y ``max_bytes``). Nunca lanza
    excepciones al llamador y actualiza ``index.json`` solo si hubo cambios.
    Devuelve la cantidad de entradas eliminadas.
    """
    with _LOCK:
        if not CACHE_DIR.exists():
            return 0
        idx = _index_load()
        if not idx:
            return 0

        removed = 0
        live: list[tuple[str, str, Path, int]] = []

        for key, entry in list(idx.items()):
            if not isinstance(entry, dict):
                idx.pop(key, None)
                removed += 1
                continue
            raw_path = entry.get("local_path") or entry.get("path") or ""
            if not raw_path:
                idx.pop(key, None)
                removed += 1
                continue
            path = Path(raw_path) if Path(raw_path).is_absolute() else CACHE_DIR / Path(raw_path).name
            try:
                st = path.stat()
            except OSError:
                idx.pop(key, None)
                removed += 1
                continue
            cached_at = str(entry.get("cached_at") or "")
            live.append((cached_at, key, path, st.st_size))

        # Ordena de más antiguo a más reciente por cached_at (ISO8601 ordenable).
        live.sort(key=lambda item: item[0])
        total_bytes = sum(item[3] for item in live)
        keep_count = len(live)

        evicted_paths: list[Path] = []
        for _ts, key, path, size in live:
            if keep_count <= max_entries and total_bytes <= max_bytes:
                break
            idx.pop(key, None)
            keep_count -= 1
            total_bytes -= size
            removed += 1
            evicted_paths.append(path)

        if evicted_paths:
            still_referenced = set()
            for entry in idx.values():
                if isinstance(entry, dict):
                    rp = entry.get("local_path") or entry.get("path") or ""
                    if rp:
                        still_referenced.add(
                            Path(rp) if Path(rp).is_absolute() else CACHE_DIR / Path(rp).name
                        )
            for path in evicted_paths:
                if path not in still_referenced:
                    try:
                        path.unlink(missing_ok=True)
                    except OSError:
                        pass

        if removed > 0:
            _index_save(idx)
            _DATA_URI_MEMO.clear()
        removed += prune_thumb_cache()
        return removed


def ensure_local_thumb_file(data_uri: str) -> str:
    """Materializa un ``data:image/...;base64,...`` en ``THUMB_CACHE_DIR`` por hash de contenido.

    Las rutas viven en el almacenamiento privado de la app (accesible con ``Image.file``
    en Android sin Scoped Storage) y usan hash de contenido para invalidación automática.
    """
    if not data_uri or not data_uri.startswith("data:image/"):
        return ""
    sep = data_uri.find(";base64,")
    if sep <= 0:
        return ""
    cached = _THUMB_PATH_MEMO.get(data_uri)
    if cached and os.path.isfile(cached):
        return cached
    mime = data_uri[5:sep].strip().lower()
    b64_part = data_uri[sep + 8 :]
    if not b64_part:
        return ""
    ext = MIME_EXT.get(mime, ".jpg")
    digest = hashlib.sha1(b64_part.encode("ascii", "ignore")).hexdigest()[:20]
    target = THUMB_CACHE_DIR / f"{digest}{ext}"
    if not target.is_file():
        try:
            raw = base64.b64decode(b64_part, validate=False)
        except Exception:
            return ""
        if not raw or len(raw) > MAX_BYTES:
            return ""
        try:
            ensure_config_dir()
            THUMB_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
            with open(tmp, "wb") as fh:
                fh.write(raw)
            os.replace(tmp, target)
        except OSError:
            try:
                if "tmp" in locals() and tmp.exists():
                    tmp.unlink(missing_ok=True)
            except OSError:
                pass
            return ""
    resolved = str(target)
    if len(_THUMB_PATH_MEMO) >= _THUMB_MEMO_MAX:
        _THUMB_PATH_MEMO.pop(next(iter(_THUMB_PATH_MEMO)), None)
    _THUMB_PATH_MEMO[data_uri] = resolved
    return resolved


def resolve_native_thumb(img_url: str) -> tuple[str, str]:
    """Resuelve ``(file_path, remote_url)`` para listas nativas (``Image.file`` / ``Image.network``)."""
    raw = str(img_url or "").strip()
    if not raw:
        return "", ""
    if raw.startswith("data:image/"):
        return ensure_local_thumb_file(raw), ""
    if raw.startswith(("http://", "https://")):
        cached = cached_path_for_url(raw)
        if cached is not None and cached.is_file():
            return str(cached), raw
        return "", raw
    if "://" not in raw and os.path.isfile(raw):
        return raw, ""
    return "", ""


def prune_thumb_cache(
    *,
    max_files: int = 2500,
    max_bytes: int = 20 * 1024 * 1024,
) -> int:
    """Poda ``cover_cache/thumbs`` eliminando las miniaturas más antiguas si superan los límites."""
    with _LOCK:
        if not THUMB_CACHE_DIR.exists():
            return 0
        entries: list[tuple[float, int, Path]] = []
        try:
            for item in THUMB_CACHE_DIR.iterdir():
                if not item.is_file():
                    continue
                if item.name.endswith(".tmp"):
                    try:
                        item.unlink(missing_ok=True)
                    except OSError:
                        pass
                    continue
                try:
                    st = item.stat()
                except OSError:
                    continue
                entries.append((st.st_mtime, st.st_size, item))
        except OSError:
            return 0
        total_bytes = sum(e[1] for e in entries)
        keep_count = len(entries)
        if keep_count <= max_files and total_bytes <= max_bytes:
            return 0
        entries.sort(key=lambda e: e[0])
        removed = 0
        for _mtime, size, path in entries:
            if keep_count <= max_files and total_bytes <= max_bytes:
                break
            try:
                path.unlink(missing_ok=True)
                keep_count -= 1
                total_bytes -= size
                removed += 1
            except OSError:
                pass
        if removed > 0:
            _THUMB_PATH_MEMO.clear()
        return removed
