"""
services/library_state.py — Coordinador Biblioteca (inyección service)
Independiente de AppState, no contamina transfer. Observer simple.
"""

from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, Optional

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER, PLAYLIST_CACHE_MAX_UNVERIFIED_S
from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
from core.library_store import (
    clear_library_platform,
    load_library,
    load_library_account,
    save_library,
)
from engine.parsers import _folder_cover, _sidecar_data_uri
from services import playlist_cache, settings_store
from services.circuit_breaker import RateLimitError
from services.sync_identity import account_id_for


def _resolve_managed_download_root(download_dir: str | Path | None = None) -> Path:
    from engine.download_paths import resolve_download_dir

    preferred = (
        download_dir
        if download_dir is not None
        else (settings_store.get_download_dir() or None)
    )
    return resolve_download_dir(preferred, create=False)


def is_managed_download(
    path: str | Path | None,
    *,
    download_dir: str | Path | None = None,
) -> bool:
    """Devuelve True si ``path`` es un archivo existente dentro de la carpeta de descargas."""
    from engine.download_paths import is_path_inside_dir

    if not path:
        return False
    try:
        path_str = os.fspath(path)
    except TypeError:
        return False
    if not path_str or not os.path.isfile(path_str):
        return False
    base = _resolve_managed_download_root(download_dir)
    return is_path_inside_dir(path_str, base)


def delete_downloaded_tracks(
    paths: Iterable[str | Path],
    *,
    download_dir: str | Path | None = None,
    manifests_dir: str | Path | None = None,
) -> int:
    """Elimina archivos descargados dentro de la carpeta de descargas de forma segura.

    Nunca borra archivos fuera de ``resolve_download_dir()``, elimina el ``.lrc``
    hermano si existe, limpia carpetas hijas vacías (nunca la raíz de descargas),
    limpia ``source_path`` en manifiestos locales y actualiza el índice local.
    """
    from engine.download_paths import is_path_inside_dir
    from engine.local_manifests import clear_source_paths_in_manifests
    from services.local_index import save_shared_index, shared_index

    base = _resolve_managed_download_root(download_dir)
    base_real = os.path.normcase(os.path.realpath(str(base)))
    seen: set[str] = set()
    deleted_paths: list[str] = []
    candidate_dirs: set[Path] = set()

    for raw in paths:
        if not raw:
            continue
        try:
            p_str = os.fspath(raw)
        except TypeError:
            continue
        if not is_managed_download(p_str, download_dir=base):
            continue
        norm_real = os.path.normcase(os.path.realpath(p_str))
        if norm_real in seen:
            continue
        seen.add(norm_real)
        file_path = Path(p_str)
        try:
            file_path.unlink()
        except OSError:
            continue
        deleted_paths.append(p_str)
        candidate_dirs.add(file_path.parent)

        lrc_path = file_path.with_suffix(".lrc")
        if lrc_path.is_file() and is_path_inside_dir(lrc_path, base):
            try:
                lrc_path.unlink()
            except OSError:
                pass

        try:
            shared_index().drop(p_str)
        except Exception:
            pass

    if not deleted_paths:
        return 0

    for start_dir in sorted(candidate_dirs, key=lambda d: len(d.parts), reverse=True):
        cur = start_dir
        while True:
            try:
                cur_real = os.path.normcase(os.path.realpath(str(cur)))
            except OSError:
                break
            if cur_real == base_real or not is_path_inside_dir(cur, base):
                break
            try:
                if any(cur.iterdir()):
                    break
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent

    try:
        clear_source_paths_in_manifests(deleted_paths, manifests_dir=manifests_dir)
    except Exception:
        pass
    try:
        save_shared_index(include_thumbnails=False)
    except Exception:
        pass
    return len(deleted_paths)


def delete_downloaded_track(
    path: str | Path | None,
    *,
    download_dir: str | Path | None = None,
    manifests_dir: str | Path | None = None,
) -> bool:
    """Wrapper para eliminar un único archivo descargado gestionado."""
    if not path:
        return False
    return (
        delete_downloaded_tracks(
            [path],
            download_dir=download_dir,
            manifests_dir=manifests_dir,
        )
        > 0
    )


def visible_library_sources(app_state=None, library_state=None) -> list[str]:
    """Plataformas visibles en Biblioteca según sesión activa o caché previa + Local.

    Cuando ``app_state`` está disponible, solo muestra las plataformas de
    ``PLATFORM_ORDER`` que tienen sesión activa (``auth_session_ok[p] is True``)
    o playlists ya cacheadas en ``library_state``; siempre incluye ``Local`` al
    final para que el usuario sin cuentas conectadas abra directo en ``Local``.
    """
    if app_state is None:
        return [*sorted(PLATFORM_ORDER, key=str.casefold), LOCAL_LIBRARY_LABEL]
    auth_ok = getattr(app_state, "auth_session_ok", None) or {}
    no_creds = getattr(app_state, "auth_no_credentials", None) or {}
    visible: list[str] = []
    for plat in sorted(PLATFORM_ORDER, key=str.casefold):
        has_session = auth_ok.get(plat) is True
        has_cache = False
        if library_state is not None:
            try:
                snap = library_state.get_snapshot(plat)
                has_cache = bool(snap and getattr(snap, "items", None))
            except Exception:
                has_cache = False
        if has_session or has_cache:
            visible.append(plat)
        elif settings_store.is_platform_signed_out(plat) or no_creds.get(plat) is True:
            continue
    visible.append(LOCAL_LIBRARY_LABEL)
    return visible


@dataclass
class ImportStats:
    """Qué pasó en la última importación; viaja en ``manifest.import_stats``."""

    read: int = 0
    added: int = 0
    already: int = 0
    skipped: list[tuple[int, str]] = field(default_factory=list)
    incomplete: bool = False
    missing: int = 0  # cuántas faltan por leer, si la plataforma dio el total


def _missing_count(meta, tracks) -> int:
    total = getattr(meta, "source_total", None)
    return max(0, total - len(tracks)) if isinstance(total, int) else 0


def _is_incomplete(meta, tracks) -> bool:
    """La plataforma reconoce que faltan pistas por leer."""
    total = getattr(meta, "source_total", None)
    return (getattr(meta, "read_complete", None) is False
            or getattr(meta, "from_stale_cache", False) is True
            or (isinstance(total, int) and len(tracks) < total))


class LibraryState:
    """Coordina sync_source / get_playlists / refresh. Persistencia atómica."""

    def __init__(self, service=None, cover_jobs=None):
        self.service = service
        self._cover_jobs = cover_jobs
        self._cover_listeners: list[Callable[[str, str, dict], None]] = []
        self._snapshots: Dict[str, LibrarySnapshot] = load_library()
        self._listeners: list[Callable[[], None]] = []
        self._selected_platform: Optional[str] = None
        self._sync_inflight: Dict[str, asyncio.Task] = {}
        self._detail_inflight: dict[tuple, asyncio.Task] = {}
        self._hydrating: set[tuple] = set()
        # Nota: no purgar snapshots en __init__ solo por is_platform_signed_out;
        # «Solo cerrar sesión» conserva la caché local y «Cerrar y borrar caché» la limpia explícitamente.

    # Observer
    def subscribe(self, cb: Callable[[], None]) -> None:
        self._listeners.append(cb)

    def notify(self) -> None:
        for cb in self._listeners:
            try:
                cb()
            except Exception:
                pass

    def subscribe_covers(self, cb: Callable[[str, str, dict], None]) -> None:
        """``cb(path, manifest_id, {track_id: url})`` al encontrar portadas importadas."""
        self._cover_listeners.append(cb)

    def unsubscribe_covers(self, cb: Callable[[str, str, dict], None]) -> None:
        if cb in self._cover_listeners:
            self._cover_listeners.remove(cb)

    def resume_import_covers(self, manifest) -> None:
        """Al abrir una importación de archivo sin portadas, reintenta una vez por sesión."""
        if not manifest.platform and not manifest.linked_account:
            self._find_import_covers(manifest, once=True)

    def _find_import_covers(self, manifest, *, once: bool = False) -> None:
        """Busca en segundo plano las portadas que faltan y las guarda por lotes."""
        if getattr(self, "_cover_jobs", None) is None or not manifest.path:
            return
        from engine.local_manifests import fill_manifest_covers

        path, manifest_id = manifest.path, manifest.manifest_id
        covers: dict[str, str] = {}

        async def _apply(found) -> bool:
            entries = {tr.id: (tr.name, tr.artist, url) for tr, url in found if tr.id}
            for tr, url in found:
                if not tr.img_url:
                    tr.img_url = url
            try:
                card_changed = await asyncio.to_thread(fill_manifest_covers, path, entries)
            except OSError:
                return False
            if card_changed is None:
                return False
            covers.update((tid, entry[2]) for tid, entry in entries.items())
            for cb in list(self._cover_listeners):
                try:
                    cb(path, manifest_id, dict(covers))
                except Exception:
                    pass
            if card_changed:
                self.notify()
            return True

        self._cover_jobs.start(f"library:{path}", manifest.tracks, _apply, once=once)

    # Accessors
    @property
    def selected_platform(self) -> Optional[str]:
        return self._selected_platform

    def get_snapshot(self, platform: str) -> LibrarySnapshot:
        return self._snapshots.get(platform) or LibrarySnapshot(platform=platform)

    def clear_platform_snapshot(self, platform: str) -> None:
        """Limpia el snapshot remoto en memoria y en disco al cerrar sesión.

        No toca las carpetas locales, playlists descargadas ni favoritos.
        """
        if platform not in PLATFORM_ORDER:
            return
        task = self._sync_inflight.pop(platform, None)
        if task is not None and not task.done():
            try:
                task.cancel()
            except Exception:
                pass
        for key in list(self._detail_inflight):
            if isinstance(key, tuple) and key and key[0] == platform:
                d_task = self._detail_inflight.pop(key, None)
                if d_task is not None and not d_task.done():
                    try:
                        d_task.cancel()
                    except Exception:
                        pass
        self._snapshots[platform] = LibrarySnapshot(platform=platform)
        clear_library_platform(platform)
        playlist_cache.clear_platform(platform)
        self.notify()

    def get_playlists(self, platform: str) -> list[PlaylistSummary]:
        return list(self.get_snapshot(platform).items)

    def load_state(self, platform: str) -> LibraryLoadState:
        return self.get_snapshot(platform).state

    # Fuente local: carpetas con audio agregadas por el usuario + carpeta de descargas si tiene audios
    @property
    def local_folders(self) -> list[str]:
        return settings_store.get_local_folders()

    def _effective_local_folders(self) -> list[str]:
        """Carpetas locales del usuario más el directorio de descargas si contiene audio/playlists."""
        import os
        from engine.download_paths import resolve_download_dir
        from services.local_index import quick_count

        folders: list[str] = []
        seen: set[str] = set()
        for raw in self.local_folders:
            if not raw:
                continue
            norm = os.path.normcase(os.path.abspath(str(raw)))
            if norm not in seen:
                seen.add(norm)
                folders.append(str(raw))
        try:
            dl_dir = resolve_download_dir(create=False)
            dl_str = str(dl_dir) if dl_dir else ""
            if dl_str and os.path.isdir(dl_str):
                norm_dl = os.path.normcase(os.path.abspath(dl_str))
                if norm_dl not in seen and (
                    quick_count(dl_str, limit=1) > 0 or bool(self._playlist_subfolders(dl_str))
                ):
                    seen.add(norm_dl)
                    folders.append(dl_str)
        except Exception:
            pass
        return folders

    def local_folder_summaries(self) -> list[PlaylistSummary]:
        """Tarjetas de las carpetas locales configuradas y de descargas con audio."""
        return [self._summary_for(folder) for folder in self._effective_local_folders()]

    def downloaded_playlist_summaries(self) -> list[PlaylistSummary]:
        """Tarjetas de subcarpetas descargadas con ``playlist.json``."""
        from services.local_index import quick_count

        out: list[PlaylistSummary] = []
        seen_ids: set[str] = set()
        for folder in self._effective_local_folders():
            for child in self._playlist_subfolders(folder):
                if child in seen_ids or quick_count(child) <= 0:
                    continue
                seen_ids.add(child)
                out.append(self._summary_for(child, playlist_folder=True))
        return out

    def remove_downloaded_playlist(self, folder: str) -> bool:
        """Quita el manifiesto ``playlist.json`` de una subcarpeta descargada sin borrar audios."""
        from engine.download_paths import PLAYLIST_MANIFEST_NAME

        target = Path(folder) / PLAYLIST_MANIFEST_NAME
        if not target.is_file():
            return False
        try:
            target.unlink()
        except OSError:
            return False
        try:
            if Path(folder).is_dir() and not any(Path(folder).iterdir()):
                Path(folder).rmdir()
        except OSError:
            pass
        self.notify()
        return True

    def imported_manifest_summaries(self) -> list[PlaylistSummary]:
        """Tarjetas de playlists importadas como manifiesto local (sin audio)."""
        from engine.local_manifests import list_local_manifests

        out: list[PlaylistSummary] = []
        for manifest in list_local_manifests():
            out.append(self._summary_for_manifest(manifest))
        return out

    @staticmethod
    def _summary_for_manifest(manifest) -> PlaylistSummary:
        """Construye la tarjeta de Biblioteca para un manifiesto local importado."""
        display_name = manifest.name or "Playlist importada"
        if manifest.platform:
            display_name = f"{display_name} · {manifest.platform}"
        desc_parts = ["Sin audio descargado"]
        if manifest.owner:
            desc_parts.append(f"Por {manifest.owner}")
        if manifest.description:
            desc_parts.append(manifest.description)
        covers = manifest.resolved_cover_sources()
        total_ms = sum(max(0, int(getattr(t, "duration_ms", 0) or 0)) for t in manifest.tracks)
        return PlaylistSummary(
            platform=LOCAL_LIBRARY_LABEL,
            id=manifest.path or manifest.manifest_id,
            name=display_name,
            description=" · ".join(desc_parts),
            track_count=len(manifest.tracks),
            cover_urls=covers,
            external_url=manifest.external_url or "",
            synced_at=manifest.created_at or "",
            total_duration_ms=total_ms,
        )

    def local_summaries(self) -> list[PlaylistSummary]:
        """Carpetas locales, playlists descargadas y manifiestos importados.

        Incluye las subcarpetas creadas por Descargas que llevan
        ``playlist.json``: son playlists descargadas, no carpetas sueltas. La
        carpeta raíz sigue apareciendo para no perder las descargas antiguas,
        que se hicieron en plano.

        El recuento sale del manifiesto cuando existe; si no, de un recorrido
        que se detiene en ``SYNC_SCAN_LIMIT``. Antes se listaba la carpeta
        entera en cada refresco, con varios ``stat`` por archivo.
        """
        return [
            *self.local_folder_summaries(),
            *self.downloaded_playlist_summaries(),
            *self.imported_manifest_summaries(),
        ]

    def list_local_manifests(self):
        """Lista los manifiestos locales guardados en ``local_playlists``."""
        from engine.local_manifests import list_local_manifests

        return list_local_manifests()

    def load_local_manifest(self, identifier: str):
        """Carga un manifiesto local por ``manifest_id`` o ruta JSON."""
        from engine.local_manifests import load_local_manifest

        return load_local_manifest(identifier)

    def is_imported_manifest(self, summary_or_id: PlaylistSummary | str) -> bool:
        """Indica si ``summary_or_id`` corresponde a un manifiesto importado sin audio."""
        ident = summary_or_id.id if isinstance(summary_or_id, PlaylistSummary) else str(summary_or_id or "")
        if not ident:
            return False
        return self.load_local_manifest(ident) is not None

    def save_local_manifest(self, **kwargs):
        """Guarda un manifiesto local y notifica a los suscriptores."""
        from engine.local_manifests import save_local_manifest

        manifest = save_local_manifest(**kwargs)
        self.notify()
        return manifest

    def remove_local_manifest(self, identifier: str) -> bool:
        """Elimina un manifiesto local y notifica si existía."""
        from engine.local_manifests import remove_local_manifest

        removed = remove_local_manifest(identifier)
        if removed:
            self.notify()
        return removed

    @staticmethod
    def _download_manifest_covers(
        urls: list[str],
        covers_dir: Path,
        manifest_id: str,
        manifests_dir: Path,
    ) -> list[str]:
        """Descarga hasta 4 portadas en ``covers_dir`` y devuelve rutas relativas a ``manifests_dir``."""
        if not urls:
            return []
        import requests

        from services.cover_cache import download_image_to

        rel_paths: list[str] = []
        sess = requests.Session()
        try:
            for idx, url in enumerate(urls[:4]):
                if not url:
                    continue
                saved = download_image_to(url, covers_dir, f"{manifest_id}_{idx}", session=sess)
                if saved is not None and saved.is_file():
                    try:
                        rel_paths.append(saved.relative_to(manifests_dir).as_posix())
                    except ValueError:
                        rel_paths.append(f"covers/{saved.name}")
        finally:
            try:
                sess.close()
            except Exception:
                pass
        return rel_paths

    async def import_playlist_manifest(
        self,
        platform: str,
        playlist_id_or_url: str,
        *,
        owner: str = "",
        name: str = "",
        img_url: str = "",
        cover_urls: Optional[list[str]] = None,
        external_url: str = "",
        summary: PlaylistSummary | None = None,
    ):
        """Importa una playlist remota como manifiesto local sin descargar audio."""
        from core.i18n import t
        from engine.local_manifests import (ManifestConflictError, get_local_manifests_dir,
                                            manifest_key, save_local_manifest)
        from engine.normalizer import normalize_playlist_id

        if self.service is None:
            raise RuntimeError("service no disponible")
        pid = normalize_playlist_id(platform, playlist_id_or_url)
        if not pid:
            raise ValueError(t("library.error.invalid_id"))

        source = playlist_id_or_url if platform == "Apple Music" else pid
        snap = self.get_snapshot(platform)
        if summary is None:
            summary = next((item for item in snap.items if item.id == pid), None)
        account = snap.account_ref if summary is not None else ""
        if account:
            meta, tracks = await self.fetch_playlist_detail(summary, refresh=True)
            if (meta.read_complete is not True or meta.source_total != len(tracks)
                    or meta.from_stale_cache or self.get_snapshot(platform).account_ref != account):
                raise ValueError(t("sync.reason.incomplete_playlist"))
        else:
            meta, tracks = await self.service.fetch_playlist(platform, source, None, use_cache=False)
        if not tracks:
            raise ValueError(t("library.error.empty_playlist"))
        incomplete = _is_incomplete(meta, tracks)
        meta_name = str(getattr(meta, "name", "") or "") if meta is not None else ""
        meta_desc = str(getattr(meta, "description", "") or "") if meta is not None else ""
        resolved_name = name or meta_name or f"Playlist {pid}"

        resolved_covers: list[str] = [str(u) for u in (cover_urls or []) if str(u or "").strip()]
        resolved_img = str(img_url or "").strip()
        if resolved_img and not resolved_covers:
            resolved_covers = [resolved_img]

        if not resolved_covers:
            snap = self._snapshots.get(platform)
            if snap is not None:
                for summ in snap.items:
                    summ_ext_id = normalize_playlist_id(platform, summ.external_url or "") if summ.external_url else ""
                    if summ.id == pid or summ_ext_id == pid:
                        resolved_covers = [str(u) for u in (summ.cover_urls or []) if str(u or "").strip()]
                        if not external_url and summ.external_url:
                            external_url = summ.external_url
                        break

        if not resolved_covers and meta is not None:
            meta_covers = getattr(meta, "cover_urls", None) or []
            resolved_covers = [str(u) for u in meta_covers if str(u or "").strip()]
            if not resolved_covers:
                meta_img = str(getattr(meta, "img_url", "") or "").strip()
                if meta_img:
                    resolved_covers = [meta_img]

        if not resolved_covers:
            seen_urls: set[str] = set()
            for tr in tracks:
                u = str(getattr(tr, "img_url", "") or "").strip()
                if u and u not in seen_urls:
                    seen_urls.add(u)
                    resolved_covers.append(u)
                    if len(resolved_covers) >= 4:
                        break

        if resolved_covers and not resolved_img:
            resolved_img = resolved_covers[0]

        key = manifest_key(platform, pid, resolved_name)
        manifests_dir = get_local_manifests_dir()
        if await asyncio.to_thread((manifests_dir / f"{key}.json").exists):
            raise ManifestConflictError(t("library.notify.copy_exists"))
        cover_files = await asyncio.to_thread(
            self._download_manifest_covers,
            resolved_covers[:4],
            manifests_dir / "covers",
            key,
            manifests_dir,
        )

        manifest = await asyncio.to_thread(
            save_local_manifest, linked_account=account, create_only=True,
            platform=platform,
            playlist_id=pid,
            name=resolved_name,
            owner=owner,
            description=meta_desc,
            img_url=resolved_img,
            cover_urls=resolved_covers,
            cover_files=cover_files,
            external_url=external_url,
            tracks=tracks,
            manifest_id=key,
        )
        manifest.import_stats = ImportStats(
            read=len(tracks), added=len(manifest.tracks), incomplete=incomplete,
            missing=_missing_count(meta, tracks),
        )
        self.notify()
        return manifest

    async def import_or_sync_playlist_manifest(
        self,
        platform: str,
        playlist_id_or_url: str,
        *,
        owner: str = "",
        name: str = "",
        img_url: str = "",
        cover_urls: Optional[list[str]] = None,
        external_url: str = "",
        summary: PlaylistSummary | None = None,
        target_manifest_id: str = "",
    ) -> tuple[object, int, int, bool]:
        """Importa una playlist remota o añade solo las canciones nuevas si ya existe.

        Devuelve ``(manifest, added_count, existing_count, was_updated)``.
        Si el manifiesto no existía (y no se indicó ``target_manifest_id``), lo
        crea completo (``was_updated=False``). Si ya existía, compara antes y
        después de la lectura remota para contar las pistas nuevas reales —
        incluyendo copias vinculadas cuya lectura ya actualizó el archivo — y
        evita duplicar canciones.
        """
        from core.i18n import t
        from engine.local_manifests import (
            _track_digest,
            append_tracks_to_manifest,
            count_new_tracks,
            get_local_manifests_dir,
            load_local_manifest,
            manifest_key,
        )
        from engine.normalizer import normalize_playlist_id

        if self.service is None:
            raise RuntimeError("service no disponible")
        pid = normalize_playlist_id(platform, playlist_id_or_url)
        if not pid and not target_manifest_id:
            raise ValueError(t("library.error.invalid_id"))

        manifests_dir = get_local_manifests_dir()
        if target_manifest_id:
            existing = await asyncio.to_thread(
                load_local_manifest, target_manifest_id, manifests_dir=manifests_dir
            )
            if existing is None:
                raise FileNotFoundError(t("library.error.manifest_missing"))
            target_key = existing.manifest_id
            pid = existing.id or pid
        else:
            target_key = manifest_key(platform, pid, name)
            existing = await asyncio.to_thread(
                load_local_manifest, target_key, manifests_dir=manifests_dir
            )
            if existing is None:
                manifest = await self.import_playlist_manifest(
                    platform,
                    playlist_id_or_url,
                    owner=owner,
                    name=name,
                    img_url=img_url,
                    cover_urls=cover_urls,
                    external_url=external_url,
                    summary=summary,
                )
                return manifest, len(manifest.tracks), 0, False

        before_tracks = list(existing.tracks)
        before_count = len(before_tracks)
        before_digest = _track_digest(before_tracks, platform)

        source = playlist_id_or_url if platform == "Apple Music" else pid
        snap = self.get_snapshot(platform)
        if summary is None:
            summary = next((item for item in snap.items if item.id == pid), None)
        account = snap.account_ref if summary is not None else ""
        if account and summary is not None:
            meta, tracks = await self.fetch_playlist_detail(summary, refresh=True)
            if (
                meta.read_complete is not True
                or meta.source_total != len(tracks)
                or meta.from_stale_cache
                or self.get_snapshot(platform).account_ref != account
            ):
                raise ValueError(t("sync.reason.incomplete_playlist"))
        else:
            meta, tracks = await self.service.fetch_playlist(platform, source, None, use_cache=False)
        # Vacío o a medias: no se puede afirmar que la copia esté al día.
        incomplete = not tracks or _is_incomplete(meta, tracks)

        def _with_stats(manifest, added: int):
            manifest.import_stats = ImportStats(
                read=len(tracks), added=added, already=max(0, len(tracks) - added),
                incomplete=incomplete, missing=_missing_count(meta, tracks),
            )
            return manifest

        # ``fetch_playlist_detail`` ya puede haber actualizado una copia vinculada
        # sin editar vía ``refresh_linked_manifest``: releemos para detectarlo y
        # comparar contra ``before_tracks``.
        after_fetch = await asyncio.to_thread(
            load_local_manifest, target_key, manifests_dir=manifests_dir
        )
        linked_refreshed = (
            after_fetch is not None
            and _track_digest(after_fetch.tracks, platform) != before_digest
        )

        if linked_refreshed and after_fetch is not None:
            final_manifest = after_fetch
            added = count_new_tracks(
                before_tracks,
                final_manifest.tracks,
                default_platform=platform,
                match_fuzzy=True,
            )
            self.notify()
            return _with_stats(final_manifest, added), added, before_count, True

        if not tracks:
            return _with_stats(existing, 0), 0, before_count, True

        updated, added = await asyncio.to_thread(
            append_tracks_to_manifest,
            target_key,
            tracks,
            manifests_dir=manifests_dir,
            match_fuzzy=True,
        )
        final_manifest = updated or existing
        if added > 0:
            self.notify()
        return _with_stats(final_manifest, added), added, before_count, True

    def can_sync_manifest(self, identifier: str) -> bool:
        """Indica si un manifiesto local proviene de una plataforma remota sincronizable."""
        manifest = self.load_local_manifest(identifier)
        if manifest is None:
            return False
        return (
            manifest.platform in PLATFORM_ORDER
            and bool(str(manifest.id or manifest.external_url or "").strip())
        )

    async def sync_imported_manifest(self, identifier: str) -> tuple[object, int, int]:
        """Actualiza el manifiesto abierto añadiendo pistas nuevas sin crear copias."""
        from core.i18n import t

        manifest = await asyncio.to_thread(self.load_local_manifest, identifier)
        if manifest is None:
            raise FileNotFoundError(t("library.error.manifest_missing"))
        if manifest.platform not in PLATFORM_ORDER:
            raise ValueError(t("library.error.not_remote"))
        source = (
            manifest.external_url
            if manifest.platform == "Apple Music" and manifest.external_url
            else (manifest.id or manifest.external_url)
        )
        if not source:
            raise ValueError(t("library.error.no_remote_id"))
        updated, added, existing_count, _ = await self.import_or_sync_playlist_manifest(
            manifest.platform,
            source,
            name=manifest.name,
            owner=manifest.owner,
            external_url=manifest.external_url,
            target_manifest_id=manifest.manifest_id,
        )
        return updated, added, existing_count

    def find_existing_file_manifest(self, file_path: str, *, name: str = ""):
        """Devuelve el manifiesto existente para un archivo local si ya existe."""
        from engine.local_manifests import get_local_manifests_dir, load_local_manifest, manifest_key

        path_str = str(file_path or "").strip()
        if not path_str:
            return None
        src = Path(path_str)
        resolved_name = (name or "").strip() or src.stem or "Playlist importada"
        pid = f"file_{resolved_name}_{src.name}"
        key = manifest_key("", pid, resolved_name)
        return load_local_manifest(key, manifests_dir=get_local_manifests_dir())

    async def import_playlist_from_file(
        self,
        file_path: str,
        *,
        name: str = "",
        owner: str = "",
        order: str = "artist-title",
        conflict_mode: str = "error",
    ):
        """Importa un archivo de playlist (M3U/M3U8/TXT/CSV/PLS/WPL/XSPF/XML) como manifiesto local.

        ``conflict_mode`` controla qué hacer si ya existe un manifiesto con el mismo nombre/archivo:
        - ``"error"`` (defecto): lanza ``ManifestConflictError`` y devuelve ``manifest``.
        - ``"merge"``: añade solo pistas nuevas al manifiesto existente y devuelve
          ``(manifest, added, existing_count, True)``.
        - ``"create_new"``: crea un manifiesto independiente y devuelve
          ``(manifest, len(tracks), 0, False)``.
        """
        from uuid import uuid4
        from core.i18n import t
        from engine.local_manifests import (
            ManifestConflictError,
            append_tracks_to_manifest,
            get_local_manifests_dir,
            list_local_manifests,
            load_local_manifest,
            manifest_key,
            save_local_manifest,
        )
        from engine.parsers import (build_local_tracks, parse_local_playlist_with_paths,
                                    read_playlist_text, unreadable_playlist_entries)

        path_str = str(file_path or "").strip()
        if not path_str:
            raise ValueError(t("library.import_dialog.error_empty_file"))
        src = Path(path_str)
        if not src.is_file():
            raise FileNotFoundError(path_str)

        def _parse_file() -> tuple[str, list, list]:
            text = read_playlist_text(src)
            pairs = parse_local_playlist_with_paths(
                text,
                filename=str(src),
                order=order or "artist-title",
            )
            parsed_tracks = build_local_tracks(pairs) if pairs else []
            resolved_name = (name or "").strip() or src.stem or "Playlist importada"
            unreadable = unreadable_playlist_entries(
                text, filename=str(src), order=order or "artist-title"
            )
            return resolved_name, parsed_tracks, unreadable

        resolved_name, tracks, unreadable = await asyncio.to_thread(_parse_file)
        if not tracks:
            raise ValueError(t("manage.actions.no_tracks_in_file"))

        pid = f"file_{resolved_name}_{src.name}"
        key = manifest_key("", pid, resolved_name)
        manifests_dir = get_local_manifests_dir()
        existing = await asyncio.to_thread(load_local_manifest, key, manifests_dir=manifests_dir)
        if existing is not None:
            if conflict_mode == "merge":
                existing_count = len(existing.tracks)
                updated, added = await asyncio.to_thread(
                    append_tracks_to_manifest,
                    existing.manifest_id,
                    tracks,
                    manifests_dir=manifests_dir,
                    match_fuzzy=True,
                )
                if added > 0:
                    self.notify()
                final = updated or existing
                self._find_import_covers(final)
                final.import_stats = ImportStats(
                    read=len(tracks), added=added, already=len(tracks) - added, skipped=unreadable,
                )
                return final, added, existing_count, True
            if conflict_mode == "create_new":
                existing_names = {
                    m.name.casefold()
                    for m in await asyncio.to_thread(list_local_manifests, manifests_dir=manifests_dir)
                }
                suffix_n = 2
                cand_name = f"{resolved_name} ({suffix_n})"
                while cand_name.casefold() in existing_names:
                    suffix_n += 1
                    cand_name = f"{resolved_name} ({suffix_n})"
                resolved_name = cand_name
                pid = f"file_{resolved_name}_{src.name}_{uuid4().hex[:6]}"
                key = manifest_key("", pid, resolved_name)
            else:
                raise ManifestConflictError(t("library.notify.copy_exists"))

        manifest = await asyncio.to_thread(
            save_local_manifest,
            create_only=True,
            platform="",
            playlist_id=pid,
            name=resolved_name,
            owner=(owner or "").strip(),
            description=src.name,
            tracks=tracks,
            manifest_id=key,
        )
        manifest.import_stats = ImportStats(
            read=len(tracks), added=len(manifest.tracks), skipped=unreadable,
        )
        self.notify()
        self._find_import_covers(manifest)
        if conflict_mode in ("merge", "create_new"):
            return manifest, len(manifest.tracks), 0, False
        return manifest

    async def import_or_sync_summary_as_manifest(self, summary: PlaylistSummary):
        """Importa o actualiza incrementalmente una playlist sincronizada en Biblioteca."""
        return await self.import_or_sync_playlist_manifest(
            summary.platform,
            summary.id,
            summary=summary,
            name=summary.name,
            cover_urls=list(summary.cover_urls or []),
            external_url=summary.external_url or "",
        )

    async def import_summary_as_manifest(self, summary: PlaylistSummary):
        """Importa una playlist ya sincronizada en Biblioteca como manifiesto local."""
        return await self.import_playlist_manifest(
            summary.platform,
            summary.id,
            summary=summary,
            name=summary.name,
            cover_urls=list(summary.cover_urls or []),
            external_url=summary.external_url or "",
        )

    def forget_local_index(self) -> None:
        """Persiste el índice local; se llama al cerrar la app."""
        from services.local_index import save_shared_index

        save_shared_index()

    @staticmethod
    def _playlist_subfolders(folder: str) -> list[str]:
        """Subcarpetas de ``folder`` que contienen un manifiesto de playlist."""
        from engine.download_paths import PLAYLIST_MANIFEST_NAME

        try:
            return sorted(
                str(child) for child in Path(folder).iterdir()
                if child.is_dir() and (child / PLAYLIST_MANIFEST_NAME).is_file()
            )
        except OSError:
            return []

    @staticmethod
    def _summary_for(folder: str, *, playlist_folder: bool = False) -> PlaylistSummary:
        """Tarjeta de una carpeta; con manifiesto usa su nombre y su orden."""
        from engine.download_paths import read_playlist_manifest
        from services.local_index import quick_count, shared_index

        manifest = read_playlist_manifest(folder) if playlist_folder else {}
        name = str(manifest.get("name") or "") or Path(folder).name or folder
        if manifest.get("platform"):
            name = f"{name} · {manifest['platform']}"
        sidecar = _folder_cover(folder)
        index = shared_index()
        # El builder recibe la ruta del sidecar, no la carpeta.
        cover = (
            index.folder_cover(folder, sidecar, _sidecar_data_uri) if sidecar else ""
        )
        count = manifest.get("count") if manifest else None
        raw_tracks = manifest.get("tracks") if isinstance(manifest, dict) else None
        total_ms = 0
        if isinstance(raw_tracks, list):
            for entry in raw_tracks:
                if isinstance(entry, dict):
                    try:
                        total_ms += max(0, int(entry.get("duration_ms") or 0))
                    except (TypeError, ValueError):
                        pass
        return PlaylistSummary(
            platform=LOCAL_LIBRARY_LABEL, id=folder,
            name=name, description=folder,
            track_count=int(count) if isinstance(count, int) and count
            else quick_count(folder),
            cover_urls=[cover] if cover else [],
            total_duration_ms=total_ms,
        )

    def add_local_folder(self, path: str) -> bool:
        added = settings_store.add_local_folder(path)
        if added:
            self.notify()
        return added

    def remove_local_folder(self, path: str) -> bool:
        removed = settings_store.remove_local_folder(path)
        if removed:
            self.notify()
        return removed

    def set_service(self, service) -> None:
        self.service = service

    def select_platform(self, platform: str) -> None:
        if platform in PLATFORM_ORDER:
            self._selected_platform = platform
            self.notify()

    async def ensure_synced(self, platform: str) -> LibrarySnapshot:
        """Sincroniza bajo demanda solo si no hay caché de ``platform``.

        Es el punto único para selectores fuera de Biblioteca (Gestión,
        diálogos): no resincroniza si ya hay playlists cacheadas y comparte
        una sincronización en curso en lugar de lanzar otra.
        """
        if platform not in PLATFORM_ORDER:
            return self.get_snapshot(platform)
        snapshot = self.get_snapshot(platform)
        if snapshot.items:
            if getattr(self.service, "has_library_session", lambda _: False)(platform) is not True:
                return snapshot
            if snapshot.account_ref and snapshot.account_ref == self.service.known_library_account(platform):
                return snapshot
        return await self.sync_source(platform)

    async def cancel_pending(self) -> None:
        pending = list(self._sync_inflight.values()) + list(self._detail_inflight.values())
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    async def sync_source(self, platform: str) -> LibrarySnapshot:
        inflight = self._sync_inflight.get(platform)
        if inflight is not None and not inflight.done():
            return await asyncio.shield(inflight)
        task = asyncio.create_task(self._sync_source(platform))
        self._sync_inflight[platform] = task
        def _finished(done):
            if self._sync_inflight.get(platform) is done:
                del self._sync_inflight[platform]
            if not done.cancelled():
                done.exception()  # retrieve even if all callers cancelled

        task.add_done_callback(_finished)
        return await asyncio.shield(task)

    async def _sync_source(self, platform: str) -> LibrarySnapshot:
        snap = self._snapshots.get(platform) or LibrarySnapshot(platform=platform)
        self._snapshots[platform] = snap
        snap.state = LibraryLoadState.LOADING
        snap.error = ""
        self.notify()
        if self.service is None:
            snap.state = LibraryLoadState.ERROR
            snap.error = "service no disponible"
            # conserva último válido si existe
            if snap.items:
                snap.state = LibraryLoadState.STALE
            self.notify()
            return snap
        try:
            account_for = getattr(type(self.service), "library_account", None)
            marker_for = getattr(self.service, "library_session_marker", None)
            marker = marker_for(platform) if marker_for is not None else None
            account = await account_for(self.service, platform) if account_for is not None else ""
            if marker_for and marker is not marker_for(platform):
                raise RuntimeError("La sesión cambió al identificar la cuenta")
            if account and account != snap.account_ref:
                snap = await asyncio.to_thread(load_library_account, platform, account)
                if marker is not marker_for(platform):
                    raise RuntimeError("La sesión cambió al cargar la cuenta")
                self._snapshots[platform] = snap
                snap.state = LibraryLoadState.LOADING
                self.notify()
                await asyncio.to_thread(save_library, {platform: snap})
            items = await self.service.list_library_playlists(platform)
            if account_for is not None:
                confirmed = await account_for(self.service, platform)
                if marker is not marker_for(platform) or (account and account != confirmed):
                    raise RuntimeError("La sesión cambió durante la sincronización")
                account = confirmed
            if snap.account_ref and not account:
                raise RuntimeError("No se pudo identificar la cuenta de Biblioteca")
            if account and snap.account_ref != account:
                snap = await asyncio.to_thread(load_library_account, platform, account)
            previous = {item.id: item.is_owned for item in snap.items} if account else {}
            for item in items:
                item.account_ref = account
                if item.is_owned is None and platform != "Apple Music":
                    item.is_owned = previous.get(item.id)
            snap.items = items
            snap.account_ref = account
            snap.synced_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            snap.state = LibraryLoadState.READY
            snap.error = ""
            self._snapshots[platform] = snap
            await asyncio.to_thread(save_library, {platform: snap})
            try:
                from services import favorites_store

                favorites_store.refresh_favorite_playlists(items)
            except Exception:
                pass
        except asyncio.CancelledError:
            snap.state = LibraryLoadState.STALE if snap.items else LibraryLoadState.IDLE
            self.notify()
            raise
        except RateLimitError as e:
            # conserva catálogo válido y marca STALE
            snap.error = f"Rate limit {e.retry_after}s"
            snap.state = LibraryLoadState.STALE if snap.items else LibraryLoadState.ERROR
            try:
                e_platform = getattr(e, "platform", platform)
                if self.service and hasattr(self.service, "_cb"):
                    self.service._cb.get(e_platform or platform, self.service._cb[platform]).trip(e.retry_after)  # type: ignore
            except Exception:
                pass
        except Exception as exc:
            msg = str(exc)[:300]
            auth_manager = getattr(self.service, "auth_manager", None)
            if auth_manager is not None:
                auth_manager.record_operation_failure(platform, exc)
            # auth/network falla -> STALE si había caché
            if snap.items:
                snap.state = LibraryLoadState.STALE
                snap.error = msg
            else:
                snap.state = LibraryLoadState.ERROR
                snap.error = msg
        self.notify()
        return snap

    async def refresh_source(self, platform: str) -> LibrarySnapshot:
        return await self.sync_source(platform)

    def open_playlist_detail(self, summary: PlaylistSummary) -> PlaylistSummary:
        # tracks se cargan bajo demanda vía service.fetch_playlist en detail view
        return summary

    async def fetch_playlist_detail(self, summary: PlaylistSummary, *, refresh: bool = False):
        """Abre la copia de Biblioteca y comparte las cargas de red concurrentes."""
        platform = summary.platform
        snap = self.get_snapshot(platform)
        account = snap.account_ref
        marker_for = getattr(self.service, "library_session_marker", lambda _: None)
        marker = marker_for(platform)
        known = getattr(self.service, "known_library_account", lambda _: "")(platform)
        if not known and getattr(self.service, "has_library_session", lambda _: False)(platform) is True:
            known = await self.service.library_account(platform)
            if not known or marker is not marker_for(platform):
                raise ValueError("No se pudo verificar la cuenta de Biblioteca")
        if ((summary.account_ref and summary.account_ref != account)
                or (known and account and known != account)):
            raise ValueError("La playlist pertenece a otra cuenta de Biblioteca")
        cached = (await asyncio.to_thread(playlist_cache.load, platform, summary.id, account_ref=account)
                  if account else None)
        if marker is not marker_for(platform) or self.get_snapshot(platform).account_ref != account:
            raise ValueError("La sesión cambió durante la lectura de Biblioteca")
        if cached is not None and not refresh and (not known or cached.is_fresh()):
            cached.meta.from_stale_cache = not known
            return cached.meta, cached.tracks
        if self.service is None:
            raise RuntimeError("Servicio de Biblioteca no disponible")
        key = platform, account, summary.id, marker
        task = self._detail_inflight.get(key)
        if task is None:
            task = asyncio.create_task(self._fetch_playlist_detail(summary, account, marker, refresh))
            self._detail_inflight[key] = task

            def finished(done):
                self._detail_inflight.pop(key, None)
                if not done.cancelled():
                    done.exception()

            task.add_done_callback(finished)
        try:
            meta, tracks = await asyncio.shield(task)
            if marker is not marker_for(platform):
                raise ValueError("La sesión cambió durante la lectura de Biblioteca")
            if cached is not None and (not meta.read_complete or meta.source_total != len(tracks)):
                cached.meta.from_stale_cache = True
                return cached.meta, cached.tracks
            return meta, tracks
        except Exception:
            if cached is None or marker is not marker_for(platform):
                raise
            cached.meta.from_stale_cache = True
            return cached.meta, cached.tracks

    async def _fetch_playlist_detail(self, summary, account, marker, refresh):
        platform = summary.platform
        account_for = getattr(self.service, "library_account", None)
        marker_for = getattr(self.service, "library_session_marker", lambda _: None)
        if account and await account_for(platform) != account:
            raise ValueError("No se pudo confirmar la cuenta de Biblioteca")
        if not account:
            return await self.service.fetch_playlist(platform, summary.id, use_cache=not refresh)
        meta, tracks = await self.service.fetch_playlist(
            platform, summary.id, use_cache=False, persist_cache=False,
        )
        if marker is not marker_for(platform) or await account_for(platform) != account:
            raise ValueError("La sesión cambió durante la lectura de Biblioteca")
        if meta.read_complete is not True or meta.source_total != len(tracks) or meta.from_stale_cache:
            return meta, tracks  # Mostrar lo disponible sin sustituir la copia completa.
        await asyncio.to_thread(playlist_cache.save, platform, summary.id, meta, tracks, account_ref=account,
                                modified_at=summary.modified_at)
        snap = self.get_snapshot(platform)
        if snap.account_ref == account:
            from engine.local_manifests import refresh_linked_manifest
            try:
                changed = await asyncio.to_thread(refresh_linked_manifest, platform, summary.id, account, tracks)
            except OSError:
                changed = False
            if changed:
                self.notify()
            # En Apple poder editar una lista compartida no demuestra autoría.
            owned = summary.is_owned if platform == "Apple Music" else meta.can_edit
            if platform == "Spotify" and meta.owner_id:
                owned = account_id_for(platform, meta.owner_id) == account
            for item in snap.items:
                if item.id == summary.id:
                    if item.is_owned != owned:
                        item.is_owned = owned
                        await asyncio.to_thread(save_library, {platform: snap}, activate=False)
                    break
        return meta, tracks

    async def hydrate_source(self, platform: str, *, refresh: bool = False) -> None:
        """Completa en serie las playlists de la cuenta sincronizada."""
        snap = self.get_snapshot(platform)
        if self.service is None or not snap.account_ref or snap.state is not LibraryLoadState.READY:
            return
        marker = self.service.library_session_marker(platform)
        key = platform, snap.account_ref, marker
        if key in self._hydrating:
            return
        self._hydrating.add(key)
        try:
            for summary in list(snap.items):
                if (self.service.library_session_marker(platform) is not marker
                        or self.get_snapshot(platform).account_ref != snap.account_ref):
                    return
                cached = await asyncio.to_thread(playlist_cache.load, platform, summary.id,
                                                 account_ref=snap.account_ref)
                if self.service.library_session_marker(platform) is not marker:
                    return
                if not refresh and cached is not None and cached.is_fresh() and (
                    summary.track_count is None or summary.track_count == len(cached.tracks)
                ):
                    continue
                if (not refresh and cached is not None and summary.is_owned and summary.modified_at
                        and cached.modified_at == summary.modified_at
                        and summary.track_count == len(cached.tracks)
                        and 0 <= time.time() - cached.downloaded_at < PLAYLIST_CACHE_MAX_UNVERIFIED_S):
                    # La plataforma no registra cambios: renovar la copia sin volver a pedirla.
                    await asyncio.to_thread(
                        playlist_cache.save, platform, summary.id, cached.meta, cached.tracks,
                        account_ref=snap.account_ref, modified_at=cached.modified_at,
                        downloaded_at=cached.downloaded_at,
                    )
                    continue
                try:
                    meta, _ = await self.fetch_playlist_detail(summary, refresh=True)
                    if meta.from_stale_cache:
                        return
                except RateLimitError:
                    return
                except Exception:
                    continue
        finally:
            self._hydrating.remove(key)
