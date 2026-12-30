"""core/download_flow.py — Descargas con yt-dlp: cola, pausa, reintentos y manifiesto.

Coordinador de descargas compuesto por `AppState` (core/state.py).
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import logging
import os
import time
import shutil
from pathlib import Path
from sqlite3 import Error as JournalError

from core.config import ANDROID_AUDIO_FORMAT
from core.i18n import t as translate
from core.jobs import opaque_id, track_snapshot
from core.models import Track, TransferState
from core.platform import get_storage_data_dir, is_android

_LOG = logging.getLogger(__name__)

_STORAGE_ERRNOS = frozenset({
    errno.ENOSPC,
    errno.EACCES,
    errno.EPERM,
    errno.EROFS,
})

_STORAGE_ERROR_TOKENS = (
    *(f"[errno {code}]" for code in sorted(_STORAGE_ERRNOS)),
    "no space left on device",
    "read-only file system",
)

_TRANSIENT_SEARCH_TOKENS = (
    "búsqueda fallida:",
    "timed out",
    "timeout",
    "connection",
    "network",
    "unreachable",
    "temporary failure",
    "name or service not known",
    "getaddrinfo",
    "nodename nor servname",
    "failed to resolve",
    "dns",
    "ssl",
    "eof occurred",
    "reset by peer",
    "broken pipe",
    "remote disconnected",
    "urlerror",
    "urlopen error",
    "http error 5",
    "http error 429",
    "offline",
    "sin conexión",
    "no internet",
)


def _is_storage_error(exc: BaseException) -> bool:
    return isinstance(exc, PermissionError) or (
        isinstance(exc, OSError) and getattr(exc, "errno", None) in _STORAGE_ERRNOS
    )


def _is_storage_error_text(error: object) -> bool:
    """yt-dlp entrega disco lleno y permisos como texto, no como ``OSError``."""
    low = str(error or "").lower()
    return any(tok in low for tok in _STORAGE_ERROR_TOKENS)


def _is_transient_search_error(error: object) -> bool:
    low = str(error or "").strip().lower()
    if not low:
        return False
    return any(tok in low for tok in _TRANSIENT_SEARCH_TOKENS)


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _publish_exclusively(source: Path, target: Path) -> None:
    try:
        os.link(source, target)
    except OSError as exc:
        if exc.errno not in (errno.EACCES, errno.EPERM, errno.ENOSYS, errno.ENOTSUP, errno.EXDEV):
            raise
        if os.name == "nt":
            os.rename(source, target)
            return
        if os.uname().sysname != "Linux":
            raise
        import ctypes

        rename = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
        if rename is None:
            raise
        # AT_FDCWD + RENAME_NOREPLACE permite publicar en FUSE sin enlace duro.
        if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1) != 0:
            code = ctypes.get_errno()
            raise OSError(code, os.strerror(code), str(target))


def _run_durable_download(journal, job_id, track, target_dir, download, pause, cancel, **kwargs):
    from engine.downloader import DOWNLOAD_PAUSED, DownloadResult

    with journal.claim(job_id) as claimed:
        if not claimed:
            return DownloadResult(False, error="El trabajo sigue en uso", code=DOWNLOAD_PAUSED)
        phase, saved = journal.get(job_id)
        if phase == "confirmed":
            return DownloadResult(True, path=saved["final_path"], skipped=True)
        if phase == "cancelled":
            return DownloadResult(False, error="Descarga cancelada")

        staged_dir = target_dir / ".melomaniac-jobs" / job_id
        if phase != "prepared":
            if cancel.is_set():
                journal.update(job_id, "cancelled")
                shutil.rmtree(staged_dir, ignore_errors=True)
                return DownloadResult(False, error="Descarga cancelada", code=DOWNLOAD_PAUSED)
            if pause.is_set():
                journal.update(job_id, "paused")
                return DownloadResult(False, code=DOWNLOAD_PAUSED)

            video_id = saved.get("video_id", "")
            local = Path(track.source_path) if track.source_path else None
            if (
                phase == "pending" and not video_id and kwargs["skip_existing"]
                and local is not None and local.is_file()
                and local.suffix.lower() == f".{kwargs['audio_format']}"
            ):
                journal.update(job_id, "confirmed", final_path=str(local))
                return DownloadResult(True, path=str(local), skipped=True)
            attempt = int(saved.get("attempt", 0)) + 1
            journal.update(job_id, "running", attempt=attempt)

            def on_resolved(resolved_id):
                nonlocal video_id
                video_id = opaque_id(resolved_id)
                if not video_id:
                    raise ValueError("Identificador de vídeo inválido")
                journal.update(job_id, "running", video_id=video_id)

            class StopSignal:
                def is_set(self):
                    return pause.is_set() or cancel.is_set()

            try:
                result = download(track, destination_dir=target_dir, staging_dir=staged_dir,
                                  video_id=video_id, pause_event=StopSignal(),
                                  on_resolved=on_resolved, **{
                                      **kwargs, "skip_existing": kwargs["skip_existing"]
                                      and phase == "pending" and not video_id,
                                  })
            except OSError as exc:
                if _is_storage_error(exc):
                    try:
                        journal.update(job_id, "failed", error=str(exc))
                    except JournalError:
                        pass
                    shutil.rmtree(staged_dir, ignore_errors=True)
                    return DownloadResult(False, error=str(exc))
                raise
            if cancel.is_set():
                journal.update(job_id, "cancelled")
                shutil.rmtree(staged_dir, ignore_errors=True)
                return DownloadResult(False, code=DOWNLOAD_PAUSED)
            if not result.ok:
                if pause.is_set() or result.code == DOWNLOAD_PAUSED:
                    journal.update(job_id, "paused", error="interrupted")
                    result.code = DOWNLOAD_PAUSED
                    return result
                if _is_storage_error_text(result.error):
                    journal.update(job_id, "failed", error=result.error)
                    shutil.rmtree(staged_dir, ignore_errors=True)
                    return result
                if not video_id:
                    err_detail = (
                        result.error
                        if _is_transient_search_error(result.error) and result.error
                        else "no_match"
                    )
                    journal.update(job_id, "failed", error=err_detail)
                    shutil.rmtree(staged_dir, ignore_errors=True)
                    return result
                journal.update(job_id, "failed", error=result.error or "download_failed")
                shutil.rmtree(staged_dir, ignore_errors=True)
                return result
            if result.skipped:
                journal.update(job_id, "confirmed", final_path=result.path)
                return result

            staged = Path(result.path)
            final = target_dir / staged.name
            staged_digest = _file_digest(staged)
            journal.update(job_id, "prepared", staged_name=staged.name,
                           final_path=str(final), bytes=staged.stat().st_size,
                           digest=staged_digest)
        else:
            staged = staged_dir / saved["staged_name"]
            final = Path(saved["final_path"])
            video_id = saved.get("video_id", "")
            staged_digest = saved.get("digest", "")
            if staged.is_file() and staged_digest and _file_digest(staged) != staged_digest:
                return DownloadResult(False, error="El archivo preparado cambió",
                                      code=DOWNLOAD_PAUSED)

        collision = 0
        if not staged.exists() and (
            not staged_digest or not final.is_file() or _file_digest(final) != staged_digest
        ):
            return DownloadResult(False, error="No se encontró el archivo preparado",
                                  code=DOWNLOAD_PAUSED)
        while staged.exists():
            try:
                _publish_exclusively(staged, final)
                break
            except FileExistsError:
                if staged.samefile(final):
                    break
                collision += 1
                final = target_dir / f"{staged.stem} ({job_id[:8]}-{collision}){staged.suffix}"
                journal.update(job_id, "prepared", final_path=str(final))
            except OSError as exc:
                if _is_storage_error(exc):
                    try:
                        journal.update(job_id, "failed", error=str(exc))
                    except JournalError:
                        pass
                    shutil.rmtree(staged_dir, ignore_errors=True)
                    return DownloadResult(False, error=str(exc))
                raise
        for suffix in (".lrc", ".jpg"):
            sidecar = staged.with_suffix(suffix)
            if sidecar.is_file():
                try:
                    _publish_exclusively(sidecar, final.with_suffix(suffix))
                except FileExistsError:
                    pass
        journal.update(job_id, "confirmed", final_path=str(final))
        shutil.rmtree(staged_dir, ignore_errors=True)
        return DownloadResult(True, path=str(final), video_id=video_id)


def build_lyrics_download_options() -> dict:
    """Kwargs de letras para ``download_audio`` según ``settings_store``.

    Devuelve ``{}`` si ni ``.lrc`` ni incrustar están activos; nunca lanza.
    """
    try:
        from services import settings_store

        save_lrc = bool(settings_store.get_lyrics_save_lrc())
        embed = bool(settings_store.get_lyrics_embed_tags())
        if not (save_lrc or embed):
            return {}
        from services import lyrics as lyrics_svc

        def _fetch(t):
            return lyrics_svc.get_lyrics(
                t,
                title=t.name,
                artist=t.artist,
                album=getattr(t, "album", ""),
                duration_ms=int(getattr(t, "duration_ms", 0) or 0),
                allow_network=True,
            )

        mp4_lyrics_mode = settings_store.get_lyrics_mp4_mode()
        return {
            "lyrics_fetcher": _fetch,
            "save_lrc": save_lrc,
            "embed_lyrics": embed,
            "mp4_lyrics_mode": mp4_lyrics_mode,
        }
    except Exception:  # noqa: BLE001 - las letras nunca bloquean la cola
        return {}


def summarize_download_groups(items: list[dict]) -> list[dict]:
    """Agrupa los ítems de descarga por ``(playlist_name, platform)`` en orden.

    Cada grupo expone conteos separados por estado (``running``, ``queued``,
    ``paused``, ``done``, ``skipped``, ``failed``, ``cancelled``) para que la vista muestre
    playlists en descarga como unidad y separe activos de completados.
    """
    groups: dict[tuple[str, str], dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        pl_name = str(item.get("playlist_name") or "").strip()
        plat = str(item.get("platform") or "").strip()
        key = (pl_name, plat)
        grp = groups.get(key)
        if grp is None:
            grp = {
                "playlist_name": pl_name,
                "platform": plat,
                "label": pl_name or translate("downloads.job.individual_tracks"),
                "total": 0,
                "running": 0,
                "queued": 0,
                "paused": 0,
                "done": 0,
                "skipped": 0,
                "failed": 0,
                "cancelled": 0,
                "items": [],
            }
            groups[key] = grp
        grp["total"] += 1
        st = str(item.get("status") or "queued")
        if st in ("running", "queued", "paused", "done", "skipped", "failed", "cancelled"):
            grp[st] += 1
        else:
            _LOG.warning("Estado de descarga desconocido %r; mapeado a 'queued'", st)
            grp["queued"] += 1
        grp["items"].append(item)
    return list(groups.values())


class DownloadRunner:
    """Descargas con yt-dlp: cola, pausa, reintentos y manifiesto."""

    def __init__(self, state) -> None:
        self._state = state
        self._active_session: dict | None = None
        self._resume_task: asyncio.Task | None = None
        # Contexto de descarga por pista (formato, carpeta, playlist y
        # plataforma). Una sesión puede mezclar pistas de varias playlists, así
        # que reanudar y reintentar no pueden depender del contexto inicial.
        self._track_ctx: dict[int, dict] = {}
        self._paused_by_network: bool = False
        try:
            from services.network_state import get_network_monitor

            get_network_monitor().subscribe(self._on_network_change)
        except Exception:
            pass

    def _on_network_change(self, net_state) -> None:
        """Pausa descargas al entrar en red medida y las reanuda al volver a red no medida."""
        # NetworkMonitor puede invocar desde un hilo worker (p. ej. network-state-linux):
        # cruzar al loop asyncio de la UI si estamos fuera de él.
        try:
            asyncio.get_running_loop()
            self._apply_network_change(net_state)
            return
        except RuntimeError:
            pass
        task = getattr(self._state, "_download_task", None)
        loop = task.get_loop() if task is not None and not task.done() else None
        if loop is not None and loop.is_running():
            loop.call_soon_threadsafe(self._apply_network_change, net_state)
            return
        # Sin loop activo en curso: solo permitir pausa segura sin asyncio.create_task.
        from services import settings_store

        if settings_store.get_download_only_unmetered() and net_state.metered:
            if self._state.download_state == TransferState.RUNNING:
                self._paused_by_network = True

    def _apply_network_change(self, net_state) -> None:
        from services import settings_store

        if not settings_store.get_download_only_unmetered():
            return
        if net_state.metered and self._state.download_state == TransferState.RUNNING:
            self._paused_by_network = True
            self._state.log("[WARN] Descargas pausadas automáticamente por red medida (datos móviles).")
            self.pause_downloads()
        elif not net_state.metered and net_state.connected and self._paused_by_network:
            self._paused_by_network = False
            if self._state.download_paused:
                self._state.log("[INFO] Red no medida disponible; reanudando descargas.")
                try:
                    self.resume_downloads()
                except Exception:
                    pass

    def restore(self, rows: list[tuple[str, str, dict]]) -> None:
        if not rows or self._state._download_task is not None:
            return
        for job_id, _, payload in rows:
            track = Track(**payload["track"])
            ctx = payload["context"]
            self._track_ctx[id(track)] = {**ctx, "job_id": job_id}
            self._state._download_pending_tracks.append(track)
            self._state.download_items.append({
                "id": track.id, "title": f"{track.artist} — {track.name}",
                "status": "paused", "percent": 0.0, "error": "",
                "playlist_name": ctx["playlist_name"], "platform": ctx["platform"],
                "format": ctx["format"], "path": "",
            })
        self._state.download_total = len(self._state._download_pending_tracks)
        self._state.download_state = TransferState.DONE
        self._state.download_paused = True

    def _resolve_fmt_and_dir(
        self,
        audio_format: str,
        destination_dir: str,
        playlist_name: str,
        platform: str,
    ):
        from core.config import AUDIO_BITRATES, DEFAULT_AUDIO_FORMAT
        from engine.download_paths import resolve_download_dir

        del playlist_name, platform
        fmt = (audio_format or DEFAULT_AUDIO_FORMAT).lower().lstrip(".")
        if is_android():
            from services.audio_extensions import has_download_extension

            if not (fmt in ("flac", "mp3", "opus", "wav", "m4a") and has_download_extension()):
                fmt = ANDROID_AUDIO_FORMAT
        if fmt not in AUDIO_BITRATES:
            fmt = DEFAULT_AUDIO_FORMAT
        target_dir = resolve_download_dir(destination_dir or None,
                                          create=self._state.job_journal is None)
        if self._state.job_journal is not None:
            target_dir = target_dir.absolute()
        return fmt, target_dir

    def _enqueue_into_session(
        self,
        session: dict,
        tracks: list[Track],
        *,
        audio_format: str = "",
        destination_dir: str = "",
        playlist_name: str = "",
        platform: str = "",
        pinned_video_id: str = "",
        is_initial: bool = False,
    ) -> list[asyncio.Future]:
        loop = asyncio.get_running_loop()
        fmt, target_dir = self._resolve_fmt_and_dir(
            audio_format, destination_dir, playlist_name, platform
        )
        batch_futures: list[asyncio.Future] = []
        new_jobs = []
        added_count = 0
        for t in tracks:
            tid = id(t)
            existing_fut = session["track_futures"].get(tid)
            existing_item = session["items"].get(tid)
            if (
                existing_fut is not None
                and not existing_fut.done()
                and existing_item is not None
                and existing_item.get("status") in ("queued", "running")
            ):
                # Mismo objeto Track: el future ya es suyo, no hay nada que
                # propagar al terminar.
                batch_futures.append(existing_fut)
                continue
            if not pinned_video_id and not session["recovering"].get(tid):
                t_key = (
                    str(t.id or "").strip(),
                    str(t.name or "").strip().lower(),
                    str(t.artist or "").strip().lower(),
                )
                dup_tid = session["active_keys"].get(t_key) if any(t_key) else None
                if dup_tid is not None:
                    dup_fut = session["track_futures"].get(dup_tid)
                    dup_item = session["items"].get(dup_tid)
                    if (
                        dup_fut is not None
                        and not dup_fut.done()
                        and dup_item is not None
                        and dup_item.get("status") in ("queued", "running")
                    ):
                        # Otro objeto Track con la misma canción (por ejemplo al
                        # recargar el detalle): comparte la descarga, pero
                        # necesita recibir el source_path cuando acabe.
                        session["alias_tracks"].setdefault(dup_tid, []).append(t)
                        batch_futures.append(dup_fut)
                        continue
                if any(t_key):
                    session["active_keys"][t_key] = tid

            self._track_ctx[tid] = {
                "format": fmt,
                "destination_dir": str(destination_dir or ""),
                "playlist_name": playlist_name,
                "platform": platform,
            }
            ctx = self._track_ctx[tid]
            journal = self._state.job_journal
            if journal is not None:
                recovered_id = session["recovering"].get(tid)
                if recovered_id:
                    ctx["job_id"] = recovered_id
                else:
                    new_jobs.append((ctx, {
                        "track": track_snapshot(t),
                        "context": {**ctx, "destination_dir": str(target_dir.absolute())},
                        "video_id": opaque_id(pinned_video_id),
                    }))
            fut = loop.create_future()
            session["track_futures"][tid] = fut
            item = {
                "id": t.id,
                "title": f"{t.artist} — {t.name}",
                "status": "queued",
                "percent": 0.0,
                "error": "",
                "playlist_name": playlist_name or "",
                "platform": platform or getattr(t, "platform", "") or "",
                "format": fmt,
                "path": "",
            }
            session["items"][tid] = item
            self._state.download_items.append(item)
            session["queued"].append(t)
            if playlist_name:
                grp_key = (str(target_dir), playlist_name, platform)
                session["manifest_groups"].setdefault(grp_key, (target_dir, []))[1].append(t)
            self._state.download_total += 1
            session["pending_jobs"].append(
                (t, target_dir, fmt, playlist_name, platform, pinned_video_id, destination_dir)
            )
            batch_futures.append(fut)
            added_count += 1

        if new_jobs:
            contexts, payloads = zip(*new_jobs)
            try:
                job_ids = journal.create_many("download", list(payloads))
            except (OSError, JournalError):
                self._state._log("[ERROR] No se pudieron guardar las descargas en el diario.")
            else:
                for ctx, job_id in zip(contexts, job_ids):
                    ctx["job_id"] = job_id
        if not is_initial and added_count > 0:
            self._state._log(
                f"[INFO] Cola de descargas · +{added_count} pista(s) encolada(s) "
                f"(total: {self._state.download_total})"
            )
            session["wake_event"].set()
            self._state.notify()
        return batch_futures

    def _start_or_enqueue(
        self,
        tracks: list[Track],
        *,
        audio_format: str = "",
        destination_dir: str = "",
        playlist_name: str = "",
        platform: str = "",
        pinned_video_id: str = "",
    ) -> asyncio.Task:
        selected = list(tracks or [])
        if not selected:
            if self._state._download_task is not None and not self._state._download_task.done():
                return self._state._download_task
            self._state._download_task = asyncio.create_task(
                self._run_downloads(
                    [],
                    audio_format=audio_format,
                    destination_dir=destination_dir,
                    playlist_name=playlist_name,
                    platform=platform,
                    pinned_video_id=pinned_video_id,
                )
            )
            return self._state._download_task

        if (
            self._state._download_task is not None
            and not self._state._download_task.done()
            and self._active_session is not None
        ):
            session = self._active_session
            if self._session_is_closing(session):
                # Pausada o cancelada: sus pistas nuevas saldrían como
                # «Pausada» o «Cancelada» sin intentarse, y al cerrar pisaría
                # el estado de la sesión siguiente. Se espera y se abre otra.
                return self._start_after_previous(
                    selected,
                    audio_format=audio_format,
                    destination_dir=destination_dir,
                    playlist_name=playlist_name,
                    platform=platform,
                    pinned_video_id=pinned_video_id,
                )
            batch_futures = self._enqueue_into_session(
                session,
                selected,
                audio_format=audio_format or self._state.audio_format,
                destination_dir=destination_dir,
                playlist_name=playlist_name,
                platform=platform,
                pinned_video_id=pinned_video_id,
                is_initial=False,
            )
            return self._build_batch_wait_task(session, batch_futures)

        fmt, target_dir = self._resolve_fmt_and_dir(
            audio_format, destination_dir, playlist_name, platform
        )
        self._state.audio_format      = fmt
        self._state.download_dir      = str(target_dir)
        self._state.download_state    = TransferState.RUNNING
        self._state.download_progress = 0
        self._state.download_total    = 0
        self._state.download_current  = ""
        self._state.download_done     = []
        self._state.download_skipped  = []
        self._state.download_failed   = []
        self._state.download_missing  = []
        self._state.download_items    = []
        self._state._download_cancel  = asyncio.Event()
        self._state._download_pause   = asyncio.Event()
        self._state.download_paused   = False
        recovering = {
            id(track): self._ctx_for(track).get("job_id")
            for track in self._state._download_pending_tracks
        }
        held_tracks = [track for track in self._state._download_pending_tracks
                       if all(track is not queued for queued in selected)]
        self._state._download_pending_tracks = held_tracks if self._state.job_journal else []
        self._state._download_resume_ctx = {
            "format": fmt,
            "destination_dir": str(destination_dir or ""),
            "playlist_name": playlist_name,
            "platform": platform,
        }
        session = {
            "items": {},
            "track_futures": {},
            "alias_tracks": {},
            "active_keys": {},
            "queued": [],
            "pending_jobs": [],
            "manifest_groups": {},
            "wake_event": asyncio.Event(),
            "cancel": self._state._download_cancel,
            "pause": self._state._download_pause,
            "initial_fmt": fmt,
            "initial_target_dir": target_dir,
            "recovering": recovering,
        }
        self._active_session = session
        batch_futures = self._enqueue_into_session(
            session,
            selected,
            audio_format=fmt,
            destination_dir=destination_dir,
            playlist_name=playlist_name,
            platform=platform,
            pinned_video_id=pinned_video_id,
            is_initial=True,
        )
        self._state._download_task = asyncio.create_task(
            self._run_downloads(
                selected,
                audio_format=fmt,
                destination_dir=destination_dir,
                playlist_name=playlist_name,
                platform=platform,
                pinned_video_id=pinned_video_id,
                _session=session,
            )
        )
        return self._build_batch_wait_task(session, batch_futures)

    def _session_is_closing(self, session: dict) -> bool:
        """Una sesión pausada o cancelada no admite encolado en caliente.

        Sus pistas nuevas saldrían marcadas como «Pausada» o «Cancelada» sin
        intentarse: la descarga la hará la sesión siguiente.
        """
        return bool(self._state.download_paused or session["cancel"].is_set())

    def _start_after_previous(self, tracks: list[Track], **kwargs) -> asyncio.Task:
        """Espera a que la sesión anterior cierre y arranca una nueva.

        La sesión pausada o cancelada sigue viva unos instantes mientras
        yt-dlp aborta. Abrir otra encima compartiría ``download_items``,
        ``download_state`` y los eventos de cancelación, y la vieja los
        pisaría al terminar. Si la anterior estaba pausada, la nueva cola
        nace pausada para no descargar sin que el usuario lo pida.
        """
        previous = self._state._download_task
        was_paused = bool(self._state.download_paused)

        async def _after_previous() -> None:
            if previous is not None and not previous.done():
                try:
                    await previous
                except Exception:
                    pass
            self._state._download_task = None
            task = self._start_or_enqueue(tracks, **kwargs)
            if was_paused and self._state._download_pause is not None:
                self._state.download_paused = True
                self._state._download_pause.set()
                self._state.notify()
            try:
                await task
            except Exception:
                pass

        return asyncio.create_task(_after_previous())

    def _ctx_for(self, track: Track) -> dict:
        """Contexto de descarga de una pista, con la sesión inicial de respaldo."""
        ctx = self._track_ctx.get(id(track))
        if ctx:
            return dict(ctx)
        return dict(self._state._download_resume_ctx)

    def _group_by_ctx(self, tracks: list[Track]) -> list[tuple[dict, list[Track]]]:
        """Agrupa pistas por contexto, conservando el orden de llegada.

        Una sesión puede mezclar playlists; reanudar y reintentar tienen que
        devolver cada pista a su carpeta y a su manifiesto.
        """
        groups: list[tuple[dict, list[Track]]] = []
        index: dict[tuple, int] = {}
        for track in tracks:
            ctx = self._ctx_for(track)
            key = (
                ctx.get("format", ""),
                ctx.get("destination_dir", ""),
                ctx.get("playlist_name", ""),
                ctx.get("platform", ""),
            )
            pos = index.get(key)
            if pos is None:
                index[key] = len(groups)
                groups.append((ctx, [track]))
            else:
                groups[pos][1].append(track)
        return groups

    def _build_batch_wait_task(
        self, session: dict, batch_futures: list[asyncio.Future]
    ) -> asyncio.Task:
        async def _wait_batch() -> None:
            if batch_futures:
                await asyncio.gather(*batch_futures, return_exceptions=True)
            if not session["pending_jobs"] and all(
                f.done() for f in session["track_futures"].values()
            ):
                dl_task = self._state._download_task
                if dl_task is not None and not dl_task.done():
                    try:
                        await dl_task
                    except Exception:
                        pass

        return asyncio.create_task(_wait_batch())

    def download_tracks(
        self,
        tracks: list[Track],
        *,
        audio_format: str = "",
        destination_dir: str = "",
        playlist_name: str = "",
        platform: str = "",
    ) -> asyncio.Task:
        """Lanza o encola la descarga de una lista arbitraria de pistas.

        Si ya hay una sesión de descarga activa, encola las pistas nuevas en
        caliente sobre el mismo semáforo de concurrencia (``DOWNLOAD_CONCURRENCY``)
        y devuelve una tarea que se completa en cuanto este lote termina.
        """
        return self._start_or_enqueue(
            list(tracks),
            audio_format=audio_format,
            destination_dir=destination_dir,
            playlist_name=playlist_name,
            platform=platform,
        )

    def _cancel_journal_tracks(self, tracks: list[Track]) -> None:
        journal = self._state.job_journal
        if journal is None or not tracks:
            return
        for track in tracks:
            ctx = self._track_ctx.get(id(track)) or {}
            job_id = str(ctx.get("job_id") or "")
            if not job_id:
                continue
            try:
                with journal.claim(job_id) as claimed:
                    if claimed:
                        journal.update(job_id, "cancelled")
                        dest = str(ctx.get("destination_dir") or "")
                        if dest:
                            shutil.rmtree(
                                Path(dest) / ".melomaniac-jobs" / job_id,
                                ignore_errors=True,
                            )
            except Exception:
                pass

    def cancel_downloads(self) -> None:
        """Detiene la descarga en curso o cancela una cola pausada/restaurada."""
        if self._state._download_cancel is not None:
            self._state._download_cancel.set()
            return
        if not self._state.download_paused and not self._state._download_pending_tracks:
            return
        pending = list(self._state._download_pending_tracks)
        self._cancel_journal_tracks(pending)
        self._state._download_pending_tracks.clear()
        self._state.download_paused = False
        for item in self._state.download_items:
            if item.get("status") in ("pending", "paused", "running"):
                item["status"] = "cancelled"
                item["error"] = ""
        self._state.download_missing = []
        self._state.download_current = ""
        self._state.download_state = TransferState.DONE
        self._state._log("[INFO] Descargas canceladas")
        self._state.notify()

    def pause_downloads(self) -> None:
        """Pausa la cola, incluida la pista que se está descargando.

        No se limita a esperar a que termine la pista: la aborta desde el
        progress hook y deja el ``.part`` en disco para reanudar desde ahí.
        """
        if self._state.download_state != TransferState.RUNNING:
            return
        if self._state._download_pause is not None:
            self._state._download_pause.set()
        self._state.download_paused = True
        # La pista activa se marca como pausada en el acto. yt-dlp tarda un
        # momento en abortar, y hasta ahora la fila pasaba por «Error» antes
        # de llegar al estado correcto, que se lee como un fallo real.
        for item in self._state.download_items:
            if item.get("status") == "running":
                item["status"] = "paused"
                item["error"] = "Pausada"
        self._state._log("[INFO] Descargas en pausa")
        self._state.notify()

    def resume_downloads(self) -> asyncio.Task | None:
        """Reanuda la cola pausada desde donde se quedó.

        Relanza las pistas que no terminaron conservando formato, carpeta y
        nombre de playlist. Los archivos ya completos se omiten por
        ``skip_existing`` y la pista interrumpida se reanuda desde su
        ``.part``.
        """
        if not self._state.download_paused:
            return None
        if self._resume_task is not None and not self._resume_task.done():
            return self._resume_task
        # Reanudar a mano en red medida anula la pausa automática: si no, una
        # pausa posterior del usuario se desharía sola al volver al Wi-Fi.
        self._paused_by_network = False

        async def _resume_after_pause() -> None:
            # El task pausado puede seguir vivo unos instantes mientras las
            # tareas en espera ven el evento. ``download_tracks`` devolvería
            # ese task sin arrancar nada, así que primero se deja terminar y
            # recién ahí se limpia ``download_paused`` para evitar encolar en
            # la sesión saliente.
            previous = self._state._download_task
            if previous is not None and not previous.done():
                try:
                    await previous
                except Exception:
                    pass
            self._state._download_task = None
            self._state.download_paused = False
            pending = list(self._state._download_pending_tracks)
            if not pending:
                self._state._log("[WARN] No hay pistas pendientes para reanudar")
                self._state.notify()
                return
            self._state._log(f"[INFO] Reanudando descargas · {len(pending)} pistas pendientes")
            groups = self._group_by_ctx(pending)
            # Un grupo por carpeta y playlist: el primero abre la sesión y el
            # resto entra en caliente con su propio contexto.
            tasks = [
                self._state.download_tracks(
                    tracks,
                    audio_format=ctx.get("format", ""),
                    destination_dir=ctx.get("destination_dir", ""),
                    playlist_name=ctx.get("playlist_name", ""),
                    platform=ctx.get("platform", ""),
                )
                for ctx, tracks in groups
            ]
            for task in tasks:
                try:
                    await task
                except Exception:
                    pass

        self._resume_task = asyncio.create_task(_resume_after_pause())
        return self._resume_task

    async def _run_downloads(
        self, selected: list[Track], *, audio_format: str = "", destination_dir: str = "",
        playlist_name: str = "", platform: str = "", pinned_video_id: str = "",
        _session: dict | None = None,
    ) -> None:
        """Ejecuta la cola de descargas con concurrencia acotada y encolado dinámico."""
        from core.config import DOWNLOAD_CONCURRENCY
        from engine.downloader import (
            download_audio, ffmpeg_available,
        )

        if not selected and (_session is None or not _session.get("queued")):
            return

        # ``_start_or_enqueue`` siempre entrega la sesión ya creada y con su
        # estado inicial escrito. Reconstruirlo aquí duplicaba esa lógica y
        # nunca se ejecutaba.
        if _session is None:
            return
        session = _session
        fmt = session["initial_fmt"]
        target_dir = session["initial_target_dir"]

        items = session["items"]
        queued = session["queued"]
        cancel = session["cancel"]
        pause = session["pause"]

        # Sin FFmpeg toda la cola fallaría igual pista por pista. Se marca de
        # una vez para que la UI muestre un solo diagnóstico accionable.
        if not is_android() and not ffmpeg_available():
            message = "FFmpeg no está instalado o no está en PATH"
            for item in self._state.download_items:
                item["status"] = "failed"
                item["error"] = message
            self._state.download_failed = [
                {
                    "id": t.id, "name": t.name, "artist": t.artist,
                    "album": t.album, "platform": t.platform,
                    "duration_ms": t.duration_ms, "isrc": t.isrc, "is_explicit": t.is_explicit,
                    "error": message, "format": fmt, "_track": t,
                }
                for t in queued
            ]
            self._state.download_progress = self._state.download_total
            self._state.download_state    = TransferState.DONE
            self._state._log(f"[ERROR] Descargas canceladas · {message}")
            for fut in session["track_futures"].values():
                if not fut.done():
                    fut.set_result(False)
            if self._active_session is session:
                self._active_session = None
            self._state.notify()
            return

        self._state._log(
            f"[INFO] Descargas · {len(queued)} pistas → {fmt.upper()} en {target_dir}"
        )
        self._state.notify()

        cover_resolver = None
        artwork_fetcher = None
        try:
            from services import settings_store
            if settings_store.get_covers_online():
                from services.covers import CoverResolver
                cover_resolver = CoverResolver()
                artwork_fetcher = lambda t: cover_resolver.resolve(  # noqa: E731
                    t, allow_youtube_thumb=True
                ).data or None
        except Exception as exc:  # noqa: BLE001 - portadas nunca bloquean la cola
            self._state._log(f"[WARN] Portadas online no disponibles: {exc}")

        lyrics_opts = build_lyrics_download_options()

        local_folders_arg: tuple[str, ...] = ()
        default_dl_dir = ""
        skip_existing = True
        try:
            from services import settings_store

            def _read_session_settings() -> tuple[tuple[str, ...], str, bool]:
                return (
                    tuple(settings_store.get_local_folders()),
                    str(settings_store.get_download_dir() or ""),
                    bool(settings_store.get_download_skip_existing()),
                )

            local_folders_arg, default_dl_dir, skip_existing = await asyncio.to_thread(
                _read_session_settings
            )
        except Exception:
            pass

        semaphore = asyncio.Semaphore(max(1, DOWNLOAD_CONCURRENCY))
        lock = asyncio.Lock()

        loop = asyncio.get_running_loop()
        last_push = [0.0]

        def _push() -> None:
            now = time.monotonic()
            if now - last_push[0] >= 0.25:
                last_push[0] = now
                self._state.notify()

        async def _one(
            track: Track,
            job_target_dir,
            job_fmt: str,
            job_playlist_name: str,
            job_platform: str,
            job_pinned_video_id: str,
            job_dl_dir_arg: str,
        ) -> None:
            item = items[id(track)]
            fut = session["track_futures"].get(id(track))
            journal = self._state.job_journal
            job_id = self._track_ctx[id(track)].get("job_id", "")

            def _apply_progress(pct: float) -> None:
                item["percent"] = pct
                _push()

            def _hook(info: dict) -> None:
                if info.get("status") != "downloading":
                    return
                total = info.get("total_bytes") or info.get("total_bytes_estimate") or 0
                if total:
                    pct = min(95.0, 100.0 * (info.get("downloaded_bytes") or 0) / total)
                    try:
                        if not loop.is_closed():
                            loop.call_soon_threadsafe(_apply_progress, pct)
                    except RuntimeError:
                        pass

            try:
                async with semaphore:
                    if cancel.is_set():
                        if journal is not None and job_id:
                            with journal.claim(job_id) as claimed:
                                if claimed:
                                    journal.update(job_id, "cancelled")
                                    shutil.rmtree(job_target_dir / ".melomaniac-jobs" / job_id,
                                                  ignore_errors=True)
                        item["status"] = "cancelled"
                        return
                    if pause.is_set():
                        item["status"] = "paused"
                        item["error"] = "Pausada"
                        if track not in self._state._download_pending_tracks:
                            self._state._download_pending_tracks.append(track)
                        return
                    want_ext = job_fmt.lower().lstrip(".")
                    if skip_existing and not job_pinned_video_id and not (
                        track.source_path
                        and os.path.isfile(track.source_path)
                        and os.path.splitext(track.source_path)[1].lower().lstrip(".") == want_ext
                    ):
                        try:
                            from services.local_index import match_tracks_against_library

                            await asyncio.to_thread(
                                match_tracks_against_library,
                                [track],
                                download_dir=job_dl_dir_arg or default_dl_dir,
                                local_folders=local_folders_arg,
                                playlist_name=job_playlist_name,
                                platform=job_platform,
                                preferred_ext=want_ext,
                            )
                        except Exception:
                            pass
                    if (
                        journal is None and skip_existing
                        and not job_pinned_video_id
                        and track.source_path
                        and os.path.isfile(track.source_path)
                        and os.path.splitext(track.source_path)[1].lower().lstrip(".") == want_ext
                    ):
                        async with lock:
                            item["status"], item["percent"] = "skipped", 100.0
                            item["path"] = track.source_path or ""
                            for alias in session["alias_tracks"].get(id(track), ()):
                                alias.source_path = track.source_path
                            self._state.download_skipped.append(
                                {
                                    "id": track.id,
                                    "name": track.name,
                                    "artist": track.artist,
                                    "path": track.source_path,
                                    "video_id": "",
                                    "format": job_fmt,
                                    "duration_ms": track.duration_ms,
                                }
                            )
                            self._state.download_progress += 1
                            self._state.notify()
                        return
                    async with lock:
                        item["status"] = "running"
                        self._state.download_current = f"{track.artist} — {track.name}"[:80]
                        self._state.notify()
                    try:
                        from services.audio_extensions import (
                            has_download_extension,
                            resolve_download_with_extensions,
                        )

                        options = {
                            "audio_format": job_fmt, "progress_hook": _hook,
                            "artwork_fetcher": artwork_fetcher, "skip_existing": skip_existing,
                            "quality": settings_store.get_download_quality(),
                            **lyrics_opts,
                        }
                        if not job_pinned_video_id and has_download_extension():
                            options["direct_stream_resolver"] = resolve_download_with_extensions
                        if journal is not None:
                            if not job_id:
                                raise OSError("No se pudo guardar la descarga en el diario")
                            if is_android() and get_storage_data_dir() is None:
                                raise OSError("Falta almacenamiento durable para la descarga")
                            result = await asyncio.to_thread(
                                _run_durable_download, journal, job_id, track, job_target_dir,
                                download_audio, pause, cancel, **options,
                            )
                        else:
                            result = await asyncio.to_thread(
                                download_audio, track, destination_dir=job_target_dir,
                                pause_event=pause, video_id=job_pinned_video_id, **options,
                            )
                    except Exception as exc:  # noqa: BLE001 - nunca debe tumbar la cola
                        result = None
                        error = str(exc)
                        if journal is not None and job_id:
                            try:
                                journal.update(job_id, "failed", error=error)
                            except Exception:
                                pass
                    else:
                        error = translate(str(getattr(result, "error", "") or ""))

                    from engine.downloader import DOWNLOAD_PAUSED as _PAUSED_CODE

                    if result is not None and result.code == _PAUSED_CODE:
                        async with lock:
                            if cancel.is_set():
                                item["status"] = "cancelled"
                                return
                            item["status"] = "paused"
                            item["error"] = error or "Pausada"
                            if track not in self._state._download_pending_tracks:
                                self._state._download_pending_tracks.append(track)
                            self._state.download_progress += 1
                            self._state.notify()
                        return

                    async with lock:
                        if result is not None and result.ok:
                            track.source_path = result.path
                            entry = {
                                "id": track.id,
                                "name": track.name,
                                "artist": track.artist,
                                "path": result.path,
                                "video_id": result.video_id,
                                "format": job_fmt,
                                "duration_ms": track.duration_ms,
                            }
                            if getattr(result, "skipped", False):
                                item["status"], item["percent"] = "skipped", 100.0
                                item["path"] = result.path or ""
                                self._state.download_skipped.append(entry)
                            else:
                                item["status"], item["percent"] = "done", 100.0
                                item["path"] = result.path or ""
                                self._state.download_done.append(entry)
                            # Otros objetos ``Track`` de la misma canción (el
                            # detalle recargado) reciben también el archivo.
                            for alias in session["alias_tracks"].get(id(track), ()):
                                alias.source_path = result.path
                        else:
                            item["status"], item["error"] = "failed", error or "Error desconocido"
                            self._state.download_failed.append(
                                {
                                    "id": track.id,
                                    "name": track.name,
                                    "artist": track.artist,
                                    "album": track.album,
                                    "platform": track.platform,
                                    "duration_ms": track.duration_ms,
                                    "isrc": track.isrc,
                                    "is_explicit": track.is_explicit,
                                    "error": error or "Error desconocido",
                                    "format": job_fmt,
                                    "video_id": str(getattr(result, "video_id", "") or ""),
                                    "_track": track,
                                }
                            )
                            self._state._log(
                                f"[ERROR] ✗ Descarga · {track.name[:42]}: {error[:90]}"
                            )
                        self._state.download_progress += 1
                        self._state.notify()
            finally:
                if fut is not None and not fut.done():
                    fut.set_result(True)

        try:
            in_flight: set[asyncio.Task] = set()
            while session["pending_jobs"] or in_flight:
                while session["pending_jobs"]:
                    job = session["pending_jobs"].pop(0)
                    t_task = asyncio.create_task(_one(*job))
                    in_flight.add(t_task)
                    t_task.add_done_callback(in_flight.discard)
                if in_flight:
                    wake_task = asyncio.create_task(session["wake_event"].wait())
                    await asyncio.wait(
                        [*in_flight, wake_task],
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    if not wake_task.done():
                        wake_task.cancel()
                    session["wake_event"].clear()

            cancelled = cancel.is_set()
            if cancelled:
                self._cancel_journal_tracks(list(self._state._download_pending_tracks))
                self._state._download_pending_tracks.clear()
                self._state.download_paused = False
                for item in self._state.download_items:
                    if item.get("status") in ("pending", "paused"):
                        item["status"] = "cancelled"
                        item["error"] = ""
            elif pause.is_set() and self._state._download_pending_tracks:
                self._state.download_paused = True
            if pause.is_set() and not cancelled:
                finished = {
                    str(e.get("id")) for e in (*self._state.download_done, *self._state.download_skipped)
                    if isinstance(e, dict)
                }
                for t in queued:
                    if t.id in finished:
                        continue
                    if t not in self._state._download_pending_tracks:
                        self._state._download_pending_tracks.append(t)
                self._state._log(
                    f"[INFO] Descargas pausadas · {len(self._state._download_pending_tracks)} pendientes"
                )
            if self._active_session is session:
                self._state.download_state = TransferState.DONE
            self._collect_download_missing(queued)
            skipped = len(self._state.download_skipped)
            missing = len(self._state.download_missing)
            summary = (
                f"Descargas {'canceladas' if cancelled else 'completas'} · "
                f"OK: {len(self._state.download_done)} · Fallidas: {len(self._state.download_failed)}"
                + (f" · Omitidas: {skipped}" if skipped else "")
                + (f" · Faltantes: {missing}" if missing else "")
            )
            self._state._log(f"[INFO] {summary}")
            # Los audios se guardan en un almacén plano único; los manifiestos de
            # playlist viven en config/local_playlists (no en un playlist.json
            # compartido en la raíz de descargas, que se pisaría entre listas).
        except Exception as exc:  # noqa: BLE001
            if self._active_session is session:
                self._state.download_state = TransferState.ERROR
            self._state._log(f"[ERROR] Descargas interrumpidas: {exc}")
        finally:
            if self._active_session is session:
                self._active_session = None
                self._state.download_current = ""
            for fut in session["track_futures"].values():
                if not fut.done():
                    fut.set_result(False)
            # Solo se limpian los eventos de esta sesión: si otra ya arrancó,
            # los suyos son otros objetos y borrarlos dejaba la cola nueva sin
            # pausa ni cancelación.
            if self._state._download_cancel is session["cancel"]:
                self._state._download_cancel = None
            if self._state._download_pause is session["pause"]:
                self._state._download_pause = None
            self._state.notify()

    def _collect_download_missing(self, selected: list[Track]) -> None:
        """Pistas de la cola que quedaron sin archivo y sin error propio.

        Canciones canceladas o que nunca llegaron a arrancar no son fallos de
        descarga: nadie intentó resolverlas. Se listan aparte para que el
        usuario pueda reintentarlas o rebuscarlas sin confundirlas con un
        error del extractor.
        """
        finished = {
            str(e.get("id")) for e in (*self._state.download_done, *self._state.download_skipped)
            if isinstance(e, dict)
        }
        pending = {id(t) for t in self._state._download_pending_tracks}
        self._state.download_missing = [
            {
                "id": track.id,
                "name": track.name,
                "artist": track.artist,
                "album": track.album,
                "platform": track.platform,
                "duration_ms": track.duration_ms,
                "isrc": track.isrc,
                "is_explicit": track.is_explicit,
                "src_url": track.source_url,
                "error": translate("downloads.queue.paused" if id(track) in pending else "downloads.result.not_attempted"),
                "format": self._state.audio_format,
                "_track": track,
            }
            for track in selected
            if track.id not in finished
        ]

    def retry_downloads(self, entries: list[dict], *, audio_format: str = "") -> asyncio.Task | None:
        """Relanza la descarga de pistas fallidas o faltantes.

        Reutiliza la cola normal: conserva carpeta, playlist y plataforma del
        último intento. ``audio_format`` permite probar otro contenedor sin
        tocar la preferencia persistida.

        Args:
            entries: Entradas de ``download_failed``/``download_missing``; se
                acepta cualquier dict con ``_track`` o con los metadatos
                mínimos para reconstruir la pista.
            audio_format: Formato para este reintento; vacío usa el último.

        Returns:
            La tarea creada, o ``None`` si no hay nada que reintentar.
        """
        tracks: list[Track] = []
        for entry in entries or []:
            track = entry.get("_track") if isinstance(entry, dict) else None
            if track is None and isinstance(entry, dict):
                track = Track(
                    id=str(entry.get("id") or ""),
                    name=str(entry.get("name") or ""),
                    artist=str(entry.get("artist") or ""),
                    album=str(entry.get("album") or ""),
                    duration="",
                    img_url="",
                    platform=str(entry.get("platform") or ""),
                    duration_ms=int(entry.get("duration_ms") or 0),
                    isrc=entry.get("isrc") or None,
                    is_explicit=bool(entry.get("is_explicit")),
                    source_url=str(entry.get("src_url") or ""),
                )
            if track is not None:
                tracks.append(track)
        if not tracks:
            return None
        self._state.download_paused = False
        groups = self._group_by_ctx(tracks)
        base_fmt = (audio_format or self._state.audio_format or "").lower().lstrip(".")
        formats = {ANDROID_AUDIO_FORMAT.upper()} if is_android() else {
            str(ctx.get("format") or base_fmt).upper() for ctx, _ in groups
        }
        detail = f" en {next(iter(formats))}" if len(formats) == 1 and base_fmt else ""
        self._state._log(
            f"[INFO] Reintentando descargas · {len(tracks)} pistas{detail}"
        )

        # Se encola un grupo por carpeta y playlist. La primera llamada abre la
        # sesión y las siguientes entran en caliente con su propio contexto, así
        # que el reintento no devuelve todas las pistas a la carpeta de la
        # primera.
        tasks = [
            self._state.download_tracks(
                group,
                audio_format=(
                    audio_format or ctx.get("format") or base_fmt
                ).lower().lstrip("."),
                destination_dir=ctx.get("destination_dir", ""),
                playlist_name=ctx.get("playlist_name", ""),
                platform=ctx.get("platform", ""),
            )
            for ctx, group in groups
        ]
        return tasks[0] if tasks else None

    async def research_download(self, entry: dict, *, audio_format: str = "") -> dict:
        """Rebusca una pista en YouTube y devuelve los mejores candidatos.

        Sin descargar nada: el usuario ve qué encontró el extractor, con su
        video y duración, antes de decidir. Corrige el caso típico de una
        búsqueda que eligió mal el resultado.

        Args:
            entry: Entrada de ``download_failed``/``download_missing``.
            audio_format: Formato de destino para el candidato elegido.

        Returns:
            ``{"query": str, "candidates": [...]}``; ``candidates`` puede ir
            vacío y entonces ``error`` explica por qué.
        """
        from engine.downloader import search_candidates

        track = entry.get("_track") if isinstance(entry, dict) else None
        if track is None:
            track = Track(
                id=str((entry or {}).get("id") or ""),
                name=str((entry or {}).get("name") or ""),
                artist=str((entry or {}).get("artist") or ""),
                album=str((entry or {}).get("album") or ""),
                duration="", img_url="",
                platform=str((entry or {}).get("platform") or ""),
                duration_ms=int((entry or {}).get("duration_ms") or 0),
                isrc=(entry or {}).get("isrc") or None,
                is_explicit=bool((entry or {}).get("is_explicit")),
                source_url=str((entry or {}).get("src_url") or ""),
            )
        found = await asyncio.to_thread(search_candidates, track)
        found["format"] = (
            ANDROID_AUDIO_FORMAT if is_android()
            else (audio_format or self._state.audio_format or "").lower().lstrip(".")
        )
        found["track"] = track
        return found

    def download_candidate(
        self, track: Track, video_id: str, *, audio_format: str = "",
    ) -> asyncio.Task | None:
        """Descarga un candidato concreto elegido por el usuario.

        Comparte carpeta, playlist y plataforma del último intento; solo
        cambia el video y, opcionalmente, el contenedor.
        """
        if not video_id:
            return None
        ctx = self._ctx_for(track)
        fmt = (audio_format or ctx.get("format") or self._state.audio_format or "").lower().lstrip(".")
        self._state._log(f"[INFO] Descargando candidato {video_id} · {track.name[:42]} en {fmt.upper()}")
        return self._download_video_task(track, video_id, fmt, ctx)

    def _download_video_task(
        self, track: Track, video_id: str, fmt: str, ctx: dict,
    ) -> asyncio.Task | None:
        """Cola o encolado en caliente de una pista con ``video_id`` ya resuelto."""
        return self._start_or_enqueue(
            [track],
            audio_format=fmt,
            destination_dir=ctx.get("destination_dir", ""),
            playlist_name=ctx.get("playlist_name", ""),
            platform=ctx.get("platform", ""),
            pinned_video_id=video_id,
        )

    def _write_download_manifest(
        self, target_dir, playlist_name: str, platform: str,
        selected: list[Track], writer, reader=None,
    ) -> None:
        """Actualiza ``playlist.json`` fusionando pistas nuevas sin borrar el resto.

        Conserva el orden previo cuando se descarga una canción suelta o un lote
        parcial dentro de una playlist ya existente, y enriquece las entradas
        nuevas o descargadas con ``id``, ``isrc``, ``duration_ms`` y ``path``.
        """
        try:
            target_resolved = os.path.normcase(os.path.realpath(str(target_dir)))
        except OSError:
            target_resolved = ""

        def _in_target_dir(path_str: str) -> bool:
            if not path_str or not target_resolved:
                return False
            try:
                file_resolved = os.path.normcase(os.path.realpath(path_str))
                return os.path.commonpath([target_resolved, file_resolved]) == target_resolved
            except (OSError, ValueError):
                return False

        new_entries = [
            {
                "position": i,
                "id": t.id,
                "name": t.name,
                "artist": t.artist,
                "album": t.album,
                "platform": t.platform,
                "isrc": t.isrc,
                "duration_ms": t.duration_ms,
                "path": t.source_path if _in_target_dir(t.source_path or "") else "",
            }
            for i, t in enumerate(selected, 1)
        ]

        def _entry_key(entry: dict) -> tuple[str, str]:
            eid = str(entry.get("id") or "").strip()
            if eid:
                return ("id", eid)
            name = str(entry.get("name") or entry.get("title") or "").strip().lower()
            artist = str(entry.get("artist") or "").strip().lower()
            return ("pair", f"{name}::{artist}")

        existing_raw = reader(target_dir) if callable(reader) else {}
        existing_list = existing_raw.get("tracks") if isinstance(existing_raw, dict) else None
        if isinstance(existing_list, list) and existing_list:
            merged: list[dict] = [dict(e) for e in existing_list if isinstance(e, dict)]
            idx_by_key = {_entry_key(e): idx for idx, e in enumerate(merged)}
            for entry in new_entries:
                key = _entry_key(entry)
                idx = idx_by_key.get(key)
                if idx is None and key[0] == "id":
                    pair_key = (
                        "pair",
                        f"{str(entry.get('name') or '').strip().lower()}::{str(entry.get('artist') or '').strip().lower()}",
                    )
                    idx = idx_by_key.get(pair_key)
                if idx is not None:
                    cur = merged[idx]
                    for field in ("id", "name", "artist", "album", "platform", "isrc", "duration_ms"):
                        if entry.get(field) and not cur.get(field):
                            cur[field] = entry[field]
                    if entry.get("path"):
                        cur["path"] = entry["path"]
                else:
                    idx_by_key[key] = len(merged)
                    merged.append(entry)
            for pos, entry in enumerate(merged, 1):
                entry["position"] = pos
            entries = merged
        else:
            entries = new_entries

        written = writer(
            target_dir, name=playlist_name, platform=platform, entries=entries
        )
        if written:
            self._state._log(f"[INFO] Manifiesto de playlist: {written}")
        else:
            self._state._log("[WARN] No se pudo escribir el manifiesto de la playlist")
