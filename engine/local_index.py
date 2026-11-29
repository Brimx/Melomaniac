"""
engine/local_index.py — Índice persistente de audio local
════════════════════════════════════════════════════════════════════
Evita volver a leer los metadatos y las portadas al reabrir el detalle.

Clave de validez: ``path + mtime + size``. Si el archivo cambió, la entrada
se descarta y se vuelve a leer. El índice no conoce rutas de configuración:
`services/local_index.py` decide dónde vive el JSON y lo inyecta.

Qué se persiste:
    - Metadatos por archivo (los mismos campos que usa ``build_local_tracks``).
    - Portada de carpeta (sidecar ``cover.jpg``/``folder.jpg``/``front.jpg``),
      que es una por carpeta y por eso no infla el archivo.

Las miniaturas por pista usan una caché acotada, opcionalmente persistida
en un archivo separado del índice de metadatos.
"""

from __future__ import annotations

import json
import os
import threading
from contextlib import suppress
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Optional

INDEX_VERSION = 1
LOCAL_THUMBNAIL_PX = 96

# Tope del caché en memoria de portadas incrustadas: ~2000 pistas visibles.
_COVER_CACHE_MAX = 2000
_DISK_COVER_CACHE_MAX = 5000
_DISK_COVER_BYTES_MAX = 16 * 1024 * 1024
_THUMBNAIL_PREFIX = "data:image/jpeg;base64,"
_THUMBNAIL_VERSION = 1


class LocalIndex:
    """Metadatos de audio local con validez por ``mtime`` y tamaño.

    Args:
        path: Archivo JSON del índice. Se crea al guardar; no es obligatorio
            que exista al construir.
    """

    def __init__(self, path: Path | str, *, thumbnail_path: Path | str | None = None) -> None:
        self.path = Path(path)
        self._thumbnail_path = Path(thumbnail_path) if thumbnail_path is not None else None
        self._lock = threading.RLock()
        self._files: dict[str, dict[str, Any]] = {}
        self._folder_covers: dict[str, dict[str, Any]] = {}
        self._cover_cache: dict[str, list] = {}
        self._cover_bytes = 0
        self._covers_loaded = False
        self._covers_dirty = False
        self._invalidated_covers: set[str] = set()
        self._dirty = False
        self.load()

    def snapshot_files(self) -> dict[str, dict[str, Any]]:
        """Devuelve una copia segura de las entradas indexadas."""
        with self._lock:
            return dict(self._files)

    # ── persistencia ──────────────────────────────────────────────────

    def load(self) -> None:
        """Carga el JSON; cualquier error deja el índice vacío sin romper."""
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        if not isinstance(raw, dict) or raw.get("version") != INDEX_VERSION:
            return
        with self._lock:
            files = raw.get("files")
            if isinstance(files, dict):
                self._files = {
                    str(k): v for k, v in files.items()
                    if isinstance(v, dict) and isinstance(v.get("meta"), dict)
                }
            covers = raw.get("folder_covers")
            if isinstance(covers, dict):
                self._folder_covers = {
                    str(k): v for k, v in covers.items()
                    if isinstance(v, dict) and isinstance(v.get("uri"), str)
                }

    def save(self, *, force: bool = False, include_thumbnails: bool = True) -> bool:
        """Escritura atómica. ``force`` guarda aunque no haya cambios."""
        covers_saved = self._save_thumbnails() if include_thumbnails else False
        with self._lock:
            if not self._dirty and not force:
                return covers_saved
            payload = {
                "version": INDEX_VERSION,
                "files": dict(self._files),
                "folder_covers": dict(self._folder_covers),
            }
        tmp = self.path.with_suffix(".json.tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            return False
        with self._lock:
            self._dirty = False
        return True

    # ── metadatos ─────────────────────────────────────────────────────

    @staticmethod
    def _stat(path: str) -> Optional[tuple[float, int]]:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_mtime, st.st_size)

    def metadata_for(self, audio_path: str) -> Optional[dict[str, Any]]:
        """Metadatos cacheados, o ``None`` si el archivo cambió o falta."""
        if not audio_path:
            return None
        with self._lock:
            entry = self._files.get(os.path.abspath(audio_path))
        if entry is None:
            return None
        current = self._stat(audio_path)
        if current is None:
            return None
        if (entry.get("mtime"), entry.get("size")) != current:
            return None
        return dict(entry["meta"])

    def remember(self, audio_path: str, metadata: dict[str, Any]) -> None:
        """Guarda los metadatos de un archivo recién leído."""
        if not audio_path:
            return
        current = self._stat(audio_path)
        if current is None:
            return
        with self._lock:
            self._files[os.path.abspath(audio_path)] = {
                "mtime": current[0],
                "size": current[1],
                "meta": dict(metadata),
            }
            self._dirty = True

    # ── portadas ──────────────────────────────────────────────────────

    def folder_cover(self, folder: str, sidecar: str, uri_builder) -> str:
        """Portada de carpeta cacheada por ``mtime`` del sidecar.

        ``uri_builder`` recibe la ruta del sidecar y devuelve el data URI; el
        índice solo decide si hace falta volver a construirlo.
        """
        if not sidecar:
            return ""
        key = os.path.abspath(folder)
        current = self._stat(sidecar)
        if current is None:
            return ""
        with self._lock:
            entry = self._folder_covers.get(key)
        if entry and entry.get("path") == sidecar and (entry.get("mtime"), entry.get("size")) == current:
            return str(entry.get("uri") or "")
        uri = uri_builder(sidecar)
        if not uri:
            return ""
        with self._lock:
            self._folder_covers[key] = {
                "path": sidecar, "mtime": current[0], "size": current[1], "uri": uri,
            }
            self._dirty = True
        return uri

    def _load_thumbnails(self) -> None:
        if self._covers_loaded:
            return
        self._covers_loaded = True
        path = self._thumbnail_path
        if path is None:
            return
        try:
            with path.open("rb") as file:
                raw = file.read(_DISK_COVER_BYTES_MAX + 1)
            if len(raw) > _DISK_COVER_BYTES_MAX:
                return
            entries = json.loads(raw)
            if isinstance(entries, dict):
                self._cover_cache = {
                    key: entry for key, entry in list(entries.items())[-_DISK_COVER_CACHE_MAX:]
                    if isinstance(entry, list) and len(entry) == 2
                    and isinstance(entry[1], str) and entry[1].startswith(_THUMBNAIL_PREFIX)
                }
                self._cover_bytes = sum(len(entry[1]) for entry in self._cover_cache.values())
                for key in self._invalidated_covers:
                    self._remove_thumbnail(key)
        except (OSError, ValueError):
            pass
        finally:
            self._invalidated_covers.clear()

    def _save_thumbnails(self) -> bool:
        path = self._thumbnail_path
        with self._lock:
            if self._invalidated_covers:
                self._load_thumbnails()
            if path is None or not self._covers_dirty:
                return False
            # Las ausencias pueden ser errores de lectura transitorios.
            entries = []
            size = 2
            for key in reversed(self._cover_cache):
                entry = self._cover_cache[key]
                if not entry[1]:
                    continue
                record = f"{json.dumps(key)}:{json.dumps(entry, separators=(',', ':'))}"
                size += len(record) + 1
                if size > _DISK_COVER_BYTES_MAX:
                    break
                entries.append(record)
            tmp = None
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile(dir=path.parent, delete=False) as file:
                    tmp = Path(file.name)
                    file.write(("{" + ",".join(reversed(entries)) + "}").encode("ascii"))
                os.replace(tmp, path)
            except OSError:
                if tmp is not None:
                    with suppress(OSError):
                        tmp.unlink(missing_ok=True)
                return False
            self._covers_dirty = False
            return True

    def _remove_thumbnail(self, key: str) -> None:
        entry = self._cover_cache.pop(key, None)
        if entry is not None:
            self._cover_bytes -= len(entry[1])
            self._covers_dirty = True

    def embedded_cover(self, audio_path: str, builder, *, sidecar: str = "") -> str:
        """Reutiliza solo miniaturas del mismo archivo y sidecar sin cambios."""
        if not audio_path:
            return ""
        key = os.path.abspath(audio_path)
        audio_stat = self._stat(key)
        if audio_stat is None:
            return ""
        sidecar_stat = self._stat(sidecar) if sidecar else None
        signature = [
            _THUMBNAIL_VERSION, LOCAL_THUMBNAIL_PX,
            *audio_stat, sidecar, list(sidecar_stat) if sidecar_stat else None,
        ]
        with self._lock:
            self._load_thumbnails()
            entry = self._cover_cache.get(key)
            if entry is not None and entry[0] == signature:
                return entry[1]
        uri = builder(key)
        with self._lock:
            limit = _DISK_COVER_CACHE_MAX if self._thumbnail_path is not None else _COVER_CACHE_MAX
            self._remove_thumbnail(key)
            self._cover_cache[key] = [signature, uri]
            self._cover_bytes += len(uri)
            while len(self._cover_cache) > limit or self._cover_bytes > _DISK_COVER_BYTES_MAX:
                self._remove_thumbnail(next(iter(self._cover_cache)))
            self._covers_dirty = True
        return uri

    # ── mantenimiento ─────────────────────────────────────────────────

    def prune_folder(self, folder: str, live_paths: set[str]) -> None:
        """Elimina entradas de ``folder`` que ya no corresponden a un archivo.

        Solo toca las rutas bajo ``folder``: podar todo el índice exigiría un
        ``stat`` por cada archivo conocido en cada escaneo.
        """
        root = os.path.abspath(folder)
        prefix = root.rstrip(os.sep) + os.sep
        with self._lock:
            dead = [
                p for p in self._files
                if (p == root or p.startswith(prefix)) and p not in live_paths
            ]
            for path in dead:
                self._files.pop(path, None)
            for path in tuple(self._cover_cache):
                if (path == root or path.startswith(prefix)) and path not in live_paths:
                    self._remove_thumbnail(path)
            if not self._covers_loaded and self._thumbnail_path is not None:
                self._invalidated_covers.update(dead)
            if dead:
                self._dirty = True

    def drop(self, audio_path: str) -> None:
        """Olvida un archivo concreto (por ejemplo, borrado o reemplazado)."""
        key = os.path.abspath(audio_path)
        with self._lock:
            if not self._covers_loaded and self._thumbnail_path is not None:
                self._invalidated_covers.add(key)
            if self._files.pop(key, None) is not None:
                self._dirty = True
            self._remove_thumbnail(key)
