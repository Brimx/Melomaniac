"""core/transfer_flow.py — Transferencia entre plataformas: búsqueda, creación, verificación y reporte.

Mixin de `AppState` (core/state.py): los métodos se mezclan en la clase
y comparten su `self`.
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import time
from collections import Counter
from dataclasses import replace
from sqlite3 import Error as JournalError
from typing import Optional

from core.transfer import (
    TransferIssue,
    append_transfer_log,
    build_transfer_report,
    kind_reason,
    search_with_rate_limit_backoff,
)
from core.i18n import t
from core.config import TRANSFER_MAX_CONSECUTIVE_ERRORS, get_transfer_concurrency
from core.cache import make_cache_key, unwrap_search_result
from core.jobs import opaque_id, track_snapshot
from engine.match import FUZZY_IDEAL, duration_to_seconds
from services.authentication import TRANSFER_HISTORY_JSONL, youtube_http_status
from core.models import SearchResult, Track, TransferState
from datetime import datetime
from services.circuit_breaker import RateLimitError
from engine.normalizer import clean_metadata, normalize_isrc


# Sentinela interno: la pista no llegó a procesarse porque el lote abortó.
_TRANSFER_ABORTED = object()


def _append_occurrence(tracks: list[Track], track: Track) -> None:
    if all(candidate is not track for candidate in tracks):
        tracks.append(track)


def _extract_http_status(exc: BaseException) -> Optional[int]:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int):
        return status
    resp = getattr(exc, "response", None)
    resp_status = getattr(resp, "status_code", None)
    if isinstance(resp_status, int):
        return resp_status
    return youtube_http_status(exc)


def _is_auth_error(exc: BaseException) -> bool:
    """Detecta errores HTTP 401/403 sin depender de un solo tipo de cliente."""
    return _extract_http_status(exc) in (401, 403)


def _is_network_error(exc: BaseException) -> bool:
    """Distingue fallos transitorios de red/5xx de errores locales de parseo/código."""
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    mod = type(exc).__module__ or ""
    name = type(exc).__name__
    if mod.startswith(("httpx", "requests", "urllib3", "httpcore")) and (
        "Timeout" in name or "Connect" in name or "Network" in name
        or "Transport" in name or "Request" in name or "Proxy" in name
        or "SSL" in name or "ReadError" in name
    ):
        return True
    status = _extract_http_status(exc)
    if status is not None:
        return status >= 500
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("timed out", "timeout", "connection", "temporarily unavailable", "502", "503", "504")
    )


def _reason(name: str, **kwargs) -> str:
    """Motivo llano y traducido; el detalle técnico queda solo en el registro."""
    return t(f"dialogs.transfer_report.reason_{name}", **kwargs)


class TransferRunner:
    """Coordinador de transferencias compuesto por `AppState`."""

    def __init__(self, state) -> None:
        self._state = state

    async def transfer_playlist(self, title_override: Optional[str] = None,
                                  description_override: Optional[str] = None,
                                  *, recovery_id: str = "") -> None:
        if self._state.transfer_state == TransferState.RUNNING:
            self._state._log("[WARN] Ya hay una transferencia en curso.")
            return
        selected = [t for t in self._state.tracks if t.selected]
        seen = set()
        for ordinal, track in enumerate(selected):
            if id(track) in seen:
                selected[ordinal] = replace(track)
            seen.add(id(track))
        dest = self._state.destination
        title = (title_override if title_override is not None
                 else self._state.playlist_name).strip()
        description = (description_override if description_override is not None
                       else self._state.playlist_description)
        journal = self._state.job_journal
        if journal is None or not (recovery_id or (selected and title)):
            await self._transfer_playlist(selected, dest, title, description)
            return
        try:
            with journal.claim("transfer") as claimed:
                if not claimed:
                    self._state._log("[WARN] Otra instancia tiene una transferencia activa.")
                    return
                if recovery_id:
                    phase, snapshot = journal.get(recovery_id)
                    if phase in ("submitted", "review") and snapshot.get("playlist_id"):
                        await self._verify_recovered_transfer(recovery_id, phase, snapshot)
                        return
                    if phase not in ("pending", "running", "prepared"):
                        self._restore_report(recovery_id, phase, snapshot)
                        self._state.notify()
                        return
                    selected = [Track(**row) for row in snapshot["tracks"]]
                    dest, title, description = (
                        snapshot["destination"], snapshot["title"], snapshot["description"],
                    )
                else:
                    snapshot = {
                        "destination": dest, "title": title, "description": description,
                        "tracks": [track_snapshot(track) for track in selected],
                        "started_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    }
                    for job_id, phase, prior in journal.recoverable("transfer"):
                        if phase in ("submitted", "review") and all(
                            prior[key] == snapshot[key]
                            for key in ("destination", "title", "tracks")
                        ):
                            self._restore_report(job_id, phase, prior)
                            self._state.notify()
                            return
                    recovery_id = journal.create("transfer", snapshot)
                journal.update(recovery_id, "running")
                await self._transfer_playlist(selected, dest, title, description, recovery_id)
        except (OSError, JournalError):
            self._state._log("[ERROR] No se pudo guardar la transferencia en el diario.")
            self._state.notify()

    def restore(self, rows: list[tuple[str, str, dict]]) -> None:
        if rows and self._state.last_report is None and self._state.transfer_state != TransferState.RUNNING:
            self._restore_report(*rows[0])

    async def _verify_recovered_transfer(self, job_id: str, phase: str, snapshot: dict) -> None:
        """Lee el destino conocido. Una discrepancia mantiene la revisión."""
        destination, playlist_id = snapshot["destination"], snapshot["playlist_id"]
        expected = [row["destination_id"] for row in snapshot.get("intent", [])]
        if expected and all(expected):
            try:
                if await self._ensure_auth(destination):
                    read = self._state.service.read_playlist_ids
                    observed = await read(destination, playlist_id)
                    if len(observed) < len(expected) and observed == expected[:len(observed)]:
                        await asyncio.sleep(0.5)
                        observed = await read(destination, playlist_id)
                    if observed == expected:
                        self._state.job_journal.update(job_id, "confirmed", confirmed=len(observed))
                        phase = "confirmed"
                        snapshot["confirmed"] = len(observed)
            except Exception:
                self._state._log("[WARN] No se pudo verificar la transferencia interrumpida.")
        self._restore_report(job_id, phase, snapshot)
        self._state.notify()

    def _restore_report(self, job_id: str, phase: str, snapshot: dict) -> None:
        from core.transfer import TransferReport

        issues = [
            TransferIssue(Track(**snapshot["tracks"][item["ordinal"]]), item["kind"])
            for item in snapshot.get("issues", [])
        ]
        self._state.last_report = TransferReport(
            started_at=snapshot["started_at"], finished_at="", elapsed_s=0.0,
            destination=snapshot["destination"], status="DONE" if phase == "confirmed" else "ERROR",
            title=snapshot["title"], description=snapshot["description"],
            playlist_id=snapshot.get("playlist_id", ""),
            detected=len(snapshot["tracks"]), processed=len(snapshot.get("intent", [])),
            confirmed=snapshot.get("confirmed", 0),
            issues=issues,
            verification_pending=phase in ("submitted", "review"),
            recovery_id=job_id, recovery_phase="" if phase == "confirmed" else phase,
            operation_id=job_id,
        )
        self._state.transfer_state = TransferState.DONE if phase == "confirmed" else TransferState.ERROR

    async def _transfer_playlist(self, selected: list[Track], dest: str, eff_title: str,
                                 eff_description: str, job_id: str = "") -> None:
        if not selected:
            return
        journal = self._state.job_journal if job_id else None
        self._state.transfer_started_at  = time.monotonic()
        self._state.transfer_finished_at = 0.0
        self._state.transfer_started_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        self._state.last_report = None
        self._state.last_created_playlist_id = ""
        self._state.last_created_title       = eff_title
        self._state.last_created_description = eff_description
        if not eff_title:
            self._state._log("[ERROR] Título de playlist vacío; se cancela la transferencia.")
            self._state.transfer_total = len(selected)
            self._state.transfer_progress = 0
            self._prepare_transfer_tracks(selected)
            for track in selected:
                track.transfer_status = "error"
                track.failure_reason = _reason("no_playlist_title")
                self._state.transfer_error_tracks.append(track)
            self._state.transfer_state = TransferState.ERROR
            self._finalize_transfer_report(
                detected=len(selected),
                operation_id=job_id,
                destination=dest,
                tracks=selected,
                title=eff_title,
                description=eff_description,
            )
            self._state.notify()
            return

        self._state.cancel_lazy_scan()
        self._state.lazy_scan_running = False
        self._state.lazy_scan_done    = False

        self._state.transfer_state        = TransferState.RUNNING
        self._state.transfer_progress     = 0
        self._state.transfer_total        = len(selected)
        self._prepare_transfer_tracks(selected)
        self._state._log(
            f"[INFO] Iniciando transferencia · "
            f"{self._state.count_detected} detectadas → {dest}"
        )
        self._state.notify()

        dest_ids: list[str]          = []
        dest_id_to_tracks: dict[str, list[Track]] = {}
        intent = []
        submitted = False
        response_confirmed = False
        verification_pending = False
        completed_count = 0
        no_matches = False
        # BatchedNotifier: notifica cada 10 items para no saturar UI (regla 6)
        BATCH_SIZE = 10
        batch_pending = [0]  # lista para mutar en closure

        # Corte temprano ante una racha de errores de red: las pistas que
        # todavía no entraron a _transfer_one quedan "pending" y el reporte
        # las marca como interrumpidas, en vez de llenarse de not_found falsos.
        abort_event = asyncio.Event()
        network_error_streak = [0]

        def _note_network_error() -> None:
            network_error_streak[0] += 1
            if (network_error_streak[0] >= TRANSFER_MAX_CONSECUTIVE_ERRORS
                    and not abort_event.is_set()):
                abort_event.set()
                self._state._log(
                    f"[ERROR] {network_error_streak[0]} errores de red "
                    f"consecutivos; se aborta la transferencia."
                )

        def _batched_notify() -> None:
            batch_pending[0] += 1
            if batch_pending[0] >= BATCH_SIZE:
                batch_pending[0] = 0
                self._state.notify()

        transfer_sem = asyncio.Semaphore(get_transfer_concurrency(dest))

        def _classify_match(track: Track, match: SearchResult, *, from_cache: bool) -> Optional[str]:
            suffix = " (caché)" if from_cache else ""
            if match.track_id and match.needs_review:
                track.transfer_status = "revision_necesaria"
                track.failure_reason = kind_reason("revision")
                _append_occurrence(self._state.pending_review_tracks, track)
                self._state._log(
                    f"[WARN]  ⚠ Revisión necesaria{suffix}: {track.name[:42]}"
                )
            elif match.track_id and match.low_confidence:
                if getattr(track, "platform", "") == "local":
                    track.transfer_status = "not_found"
                    track.failure_reason = _reason("local_low")
                    self._state._log(
                        f"[WARN]  ✗ Local · fuzzy <{FUZZY_IDEAL}% rechazado{suffix}: {track.name[:42]}"
                    )
                    _append_occurrence(self._state.failed_tracks, track)
                else:
                    track.transfer_status = "found"
                    self._state.count_processed += 1
                    self._state._log(
                        f"[INFO]  Hunter · fuzzy <{FUZZY_IDEAL}% (aceptado{suffix}): {track.name[:42]}"
                    )
            elif match.track_id:
                track.transfer_status = "found"
                self._state.count_processed += 1
                if not from_cache:
                    self._state._log(f"[SUCCESS] ✓ Encontrada: {track.name[:42]}")
            else:
                track.transfer_status = "not_found"
                track.failure_reason = kind_reason("not_found")
                if not from_cache:
                    self._state._log(f"[ERROR]   ✗ No encontrada: {track.name[:42]}")
                _append_occurrence(self._state.failed_tracks, track)
            if from_cache:
                self._state._log(f"[INFO]  ⚡ Caché: {track.name[:42]}")
            return match.track_id if track.transfer_status == "found" else None

        async def _transfer_one(track: Track) -> Optional[str] | object:
            nonlocal completed_count

            if abort_event.is_set():
                return _TRANSFER_ABORTED

            cn, ca = clean_metadata(track.name, track.artist)
            if not cn.strip():
                track.transfer_status = "error"
                track.failure_reason = _reason("no_title")
                self._state._log(f"[ERROR] Metadatos vacíos, saltando: '{track.name[:42]}'")
                _append_occurrence(self._state.failed_tracks, track)
                completed_count += 1
                self._state.transfer_progress = completed_count
                _batched_notify()
                return None

            self._state.count_candidates += 1
            cache_key = make_cache_key(track.name, track.artist, dest, source=track)
            # Preferir duration_ms (ms exacto) si existe, fallback a parsing string
            local_dur_s = (track.duration_ms // 1000) if getattr(track, "duration_ms", 0) else duration_to_seconds(track.duration)

            if cache_key in self._state.service.search_cache:
                cached = unwrap_search_result(self._state.service.search_cache[cache_key])
                chosen_id = _classify_match(track, cached, from_cache=True)
                completed_count += 1
                self._state.transfer_progress = completed_count
                _batched_notify()
                return chosen_id

            track.transfer_status = "searching"
            self._state._log(f"[INFO]  🔍 Buscando: {track.name[:42]}")

            match     = SearchResult(None, False)
            last_exc: Optional[BaseException] = None
            for attempt in range(3):
                try:
                    match = await search_with_rate_limit_backoff(
                        self._state.service, dest,
                        track.name, track.artist,
                        local_duration_s=local_dur_s,
                        local_duration_ms=track.duration_ms,
                        local_is_explicit=track.is_explicit,
                        # Apple ISRCs were already checked in batches above.
                        local_isrc=None if dest == "Apple Music" else track.isrc,
                        log=self._state._log,
                    )
                    break
                except RateLimitError:
                    abort_event.set()
                    raise
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    auth_rejected = self._record_auth_operation_failure(dest, exc)
                    if auth_rejected or _is_auth_error(exc):
                        abort_event.set()
                        raise
                    if not _is_network_error(exc):
                        completed_count += 1
                        self._state.transfer_progress = completed_count
                        _batched_notify()
                        raise
                    last_exc = exc
                    wait_s = 2 ** attempt
                    if attempt < 2:
                        self._state._log(
                            f"[ERROR] Intento {attempt+1}/3 · "
                            f"{track.name[:30]} — reintentando en {wait_s}s"
                        )
                        await asyncio.sleep(wait_s)

            if last_exc is not None:
                # Los errores de red no se cachean: un fallo transitorio no
                # debe convertirse en "not_found" permanente ni reanudarse
                # como si la búsqueda hubiera terminado.
                _note_network_error()
                completed_count += 1
                self._state.transfer_progress = completed_count
                _batched_notify()
                raise last_exc

            network_error_streak[0] = 0
            self._state.service.search_cache[cache_key] = match
            self._state.service.mark_search_cache_dirty()

            chosen_id = _classify_match(track, match, from_cache=False)

            completed_count += 1
            self._state.transfer_progress = completed_count
            _batched_notify()

            return chosen_id

        try:
            init_ok = await self._ensure_auth(dest)
            if not init_ok:
                raise RuntimeError(f"No se pudo autenticar en {dest}")

            # Resuelve primero los ISRC disponibles en lotes de 25. Los
            # faltantes no se cachean para que sigan al fallback fuzzy.
            if dest == "Apple Music":
                isrcs_to_lookup = [
                    norm for norm in (normalize_isrc(t.isrc) for t in selected) if norm
                ]
                exact_matches = await self._state.service.search_by_isrcs(isrcs_to_lookup)
                for track in selected:
                    norm_isrc = normalize_isrc(track.isrc)
                    if not norm_isrc:
                        continue
                    exact = exact_matches.get(norm_isrc)
                    if exact and exact.track_id:
                        self._state.service.search_cache[make_cache_key(
                            track.name, track.artist, dest, source=track
                        )] = exact
                if exact_matches:
                    self._state.service.save_search_cache()

            async def _bounded(track: Track):
                async with transfer_sem:
                    return await _transfer_one(track)

            if dest == "Apple Music":
                # Una búsqueda termina antes de iniciar la siguiente: el
                # semáforo global por sí solo no evita ráfagas entre tasks.
                results = []
                for track in selected:
                    try:
                        results.append(await _transfer_one(track))
                    except RateLimitError:
                        raise
                    except Exception as exc:  # se procesa en el resumen común
                        if _is_auth_error(exc):
                            raise
                        results.append(exc)
            else:
                results = list(await asyncio.gather(
                    *(_bounded(t) for t in selected),
                    return_exceptions=True,
                ))

            first_rate_limit: Optional[RateLimitError] = None
            first_auth_error: Optional[Exception] = None
            for ordinal, (track, result) in enumerate(zip(selected, results)):
                if result is _TRANSFER_ABORTED:
                    continue
                if isinstance(result, RateLimitError):
                    if first_rate_limit is None:
                        first_rate_limit = result
                    track.transfer_status = "error"
                    track.failure_reason  = _reason("rate_limit")
                    _append_occurrence(self._state.failed_tracks, track)
                    _append_occurrence(self._state.transfer_error_tracks, track)
                elif isinstance(result, Exception):
                    if first_auth_error is None and (
                        self._record_auth_operation_failure(dest, result)
                        or _is_auth_error(result)
                    ):
                        first_auth_error = result
                    track.transfer_status = "error"
                    track.failure_reason  = _reason(
                        "auth" if _is_auth_error(result)
                        else "network" if _is_network_error(result) else "generic"
                    )
                    self._state._log(f"[ERROR] Excepción en '{track.name[:30]}': {result}")
                    _append_occurrence(self._state.failed_tracks, track)
                    _append_occurrence(self._state.transfer_error_tracks, track)
                elif result:
                    prior = dest_id_to_tracks.get(result, ())
                    if prior and (
                        not track.id
                        or (prior[0].platform, prior[0].id) != (track.platform, track.id)
                    ):
                        track.transfer_status = "revision_necesaria"
                        track.failure_reason = _reason("same_match")
                        self._state.pending_review_tracks.append(track)
                        continue
                    dest_ids.append(result)
                    intent.append({"ordinal": ordinal, "destination_id": opaque_id(result)})
                    dest_id_to_tracks.setdefault(result, []).append(track)

            if first_rate_limit is not None:
                raise first_rate_limit
            if first_auth_error is not None:
                raise first_auth_error

            if abort_event.is_set():
                raise RuntimeError(
                    f"Transferencia abortada tras {network_error_streak[0]} "
                    f"errores de red consecutivos"
                )

            self._state._log(
                f"[INFO]  🔎 Resumen pre-insert · "
                f"Detectadas: {self._state.count_detected} · "
                f"Candidatas: {self._state.count_candidates} · "
                f"Procesadas: {self._state.count_processed}"
            )
            if self._state.pending_review_tracks:
                names = ", ".join(t.name[:36] for t in self._state.pending_review_tracks[:15])
                if len(self._state.pending_review_tracks) > 15:
                    names += "…"
                self._state._log(f"[INFO]  📋 Pendientes de revisión ({len(self._state.pending_review_tracks)}): {names}")

            if dest_ids:
                self._state._log(f"[INFO]  📁 Creando '{eff_title[:60]}' con {len(dest_ids)} canciones…")
                if dest == "Spotify" and eff_description.strip():
                    self._state._log("[WARN]  Spotify (SpotAPI) no soporta descripción; se crea solo con título.")
                self._state.notify()
                options = {}
                if journal is not None:
                    issue_kinds = {"not_found": "not_found", "revision_necesaria": "revision",
                                   "pending": "error", "error": "error"}
                    journal.update(job_id, "prepared", intent=intent, issues=[
                        {"ordinal": ordinal, "kind": issue_kinds[track.transfer_status]}
                        for ordinal, track in enumerate(selected)
                        if track.transfer_status in issue_kinds
                    ])
                    journal.update(job_id, "submitted", attempt=1)
                    submitted = True

                    def _record_remote_id(playlist_id: str) -> None:
                        journal.update(job_id, "submitted", playlist_id=opaque_id(playlist_id))

                    options["on_created"] = _record_remote_id
                ok, msg, confirmed_count, rejected_ids = await self._state.service.create_playlist(
                    dest, eff_title, dest_ids, eff_description, **options,
                )
                if ok:
                    if confirmed_count < 0 or confirmed_count + len(rejected_ids) != len(dest_ids):
                        verification_pending = True
                        self._state.count_confirmed = 0
                        self._state.transfer_progress = len(dest_ids)
                        self._state._log(
                            f"[WARN]  ⚠ Playlist creada en {dest}, pero no se pudo "
                            f"verificar qué pistas entraron."
                        )
                    else:
                        response_confirmed = True
                        self._state.count_confirmed   = confirmed_count
                        self._state.transfer_progress = confirmed_count
                    if msg and msg != "Playlist creada":
                        self._state.last_created_playlist_id = msg
                    offset_by_id: dict[str, int] = {}
                    for vid in rejected_ids:
                        matching = dest_id_to_tracks.get(vid, ())
                        rejected_offset = offset_by_id.get(vid, 0) + 1
                        offset_by_id[vid] = rejected_offset
                        if rejected_offset <= len(matching):
                            t = matching[-rejected_offset]
                            t.transfer_status = "error"
                            t.failure_reason  = kind_reason("api_rejected")
                            self._state._log(f"[ERROR] ⚠ No insertada por API ({dest}): {t.name[:42]}")
                            _append_occurrence(self._state.api_rejected_tracks, t)
                    self._state._log(
                        f"[SUCCESS] ✅ Transferencia completa · "
                        f"Detectadas: {self._state.count_detected} · "
                        f"Procesadas: {self._state.count_processed} · "
                        f"Confirmadas: {'pendiente' if verification_pending else self._state.count_confirmed} · "
                        f"Rechazadas API: {len(rejected_ids)} · "
                        f"No encontradas: {len(self._state.failed_tracks)}"
                    )
                    self._state.transfer_state = TransferState.DONE
                else:
                    raise RuntimeError(msg)
            elif any(t.transfer_status == "revision_necesaria" for t in selected):
                self._state._log("[WARN]  Solo coincidencias con baja confianza (revisión); no se creó playlist.")
                self._state.transfer_state = TransferState.DONE
            else:
                no_matches = True
                raise RuntimeError("No se encontraron coincidencias en el destino.")

        except asyncio.CancelledError:
            self._state.transfer_state = TransferState.ERROR
            raise
        except RateLimitError as e:
            self._state.cb[e.platform].trip(e.retry_after)
            self._absorb_partial_playlist(e, dest_id_to_tracks)
            self._state._log(f"[ERROR] ⚠ Rate limit en {e.platform}: espera {e.retry_after}s")
            self._state.transfer_state = TransferState.ERROR
        except Exception as e:  # pylint: disable=broad-exception-caught
            self._record_auth_operation_failure(dest, e)
            self._absorb_partial_playlist(e, dest_id_to_tracks)
            self._state._log(f"[ERROR] ✗ Error general: {e}")
            self._state.transfer_state = TransferState.ERROR
        finally:
            recovery_phase = ""
            if journal is not None:
                if submitted:
                    recovery_phase = "confirmed" if response_confirmed else "review"
                elif self._state.transfer_state == TransferState.DONE:
                    recovery_phase = "confirmed"
                else:
                    recovery_phase = "pending"
                if submitted and not response_confirmed:
                    verification_pending = True
                fields = {"confirmed": self._state.count_confirmed}
                try:
                    if not self._state.last_created_playlist_id:
                        _, saved = journal.get(job_id)
                        self._state.last_created_playlist_id = saved.get("playlist_id", "")
                    if self._state.last_created_playlist_id:
                        fields["playlist_id"] = opaque_id(self._state.last_created_playlist_id)
                    journal.update(job_id, recovery_phase, **fields)
                except (OSError, JournalError):
                    self._state._log("[WARN] No se pudo cerrar el diario de la transferencia.")
            # Persiste lo acumulado aunque la transferencia haya abortado.
            self._state.service.save_search_cache()
            self._finalize_transfer_report(
                destination=dest,
                operation_id=job_id,
                tracks=selected,
                title=eff_title,
                description=eff_description,
                verification_pending=verification_pending,
                no_matches=no_matches,
            )
            if self._state.last_report is not None and recovery_phase in ("pending", "review"):
                self._state.last_report.recovery_id = job_id
                self._state.last_report.recovery_phase = recovery_phase
            self._state.notify()

    def _prepare_transfer_tracks(self, selected: list[Track]) -> None:
        """Limpia contadores y estados de una transferencia anterior.

        Sin este reset, una pista que quedó ``found`` en un intento previo
        podría no listarse en el reporte si el nuevo intento se interrumpe
        antes de volver a procesarla.
        """
        self._state.failed_tracks         = []
        self._state.api_rejected_tracks   = []
        self._state.pending_review_tracks = []
        self._state.transfer_error_tracks = []
        self._state.count_detected        = len(selected)
        self._state.count_candidates      = 0
        self._state.count_processed       = 0
        self._state.count_confirmed       = 0
        for track in selected:
            track.transfer_status = "pending"
            track.failure_reason = ""

    def _absorb_partial_playlist(self, exc: BaseException,
                                 dest_id_to_tracks: dict[str, list[Track]]) -> None:
        """Recupera el contexto de una playlist creada antes de un fallo.

        ``_am_create`` adjunta ``playlist_id``/``confirmed_ids``/``pending_ids``
        cuando un lote posterior falla. Así el reporte conserva el enlace y
        puede listar y resolver las pistas que no llegaron a insertarse.
        """
        playlist_id = getattr(exc, "playlist_id", "")
        if playlist_id:
            self._state.last_created_playlist_id = playlist_id
        confirmed_ids = getattr(exc, "confirmed_ids", None)
        if confirmed_ids is None:
            return
        self._state.count_confirmed = len(confirmed_ids)
        for vid, count in Counter(getattr(exc, "pending_ids", [])).items():
            for track in dest_id_to_tracks.get(vid, ())[-count:]:
                track.transfer_status = "error"
                track.failure_reason = _reason("insert_interrupted")
                _append_occurrence(self._state.api_rejected_tracks, track)

    def _finalize_transfer_report(
        self,
        detected: Optional[int] = None,
        *,
        operation_id: str = "",
        destination: Optional[str] = None,
        tracks: Optional[list[Track]] = None,
        title: Optional[str] = None,
        description: Optional[str] = None,
        verification_pending: bool = False,
        no_matches: bool = False,
    ) -> None:
        """Construye y persiste el reporte al cerrar la transferencia.

        Se ejecuta tanto en DONE como en ERROR para no perder las
        incidencias parciales. ``last_report`` hace de snapshot estable:
        las listas de trabajo pueden limpiarse después sin afectarlo.
        """
        if self._state.last_report is not None:
            return
        if self._state.transfer_state not in (TransferState.DONE, TransferState.ERROR):
            return
        finished_mono = time.monotonic()
        self._state.transfer_finished_at = finished_mono
        started_mono = self._state.transfer_started_at or finished_mono
        finished_iso = datetime.now().astimezone().isoformat(timespec="seconds")
        status = "DONE" if self._state.transfer_state == TransferState.DONE else "ERROR"
        session_tracks = self._state.tracks if tracks is None else tracks
        errored = list(self._state.transfer_error_tracks)
        unconfirmed: list[Track] = []
        if self._state.transfer_state == TransferState.ERROR:
            # Un corte a mitad deja pistas sin procesar: se listan también
            # para que el reporte no parezca más limpio de lo que fue.
            known = {
                id(track)
                for track in (
                    *self._state.failed_tracks,
                    *self._state.pending_review_tracks,
                    *self._state.api_rejected_tracks,
                    *errored,
                )
            }
            for track in session_tracks:
                if not track.selected or id(track) in known:
                    continue
                if track.transfer_status in ("pending", "searching"):
                    track.failure_reason = _reason("not_processed")
                    errored.append(track)
                elif track.transfer_status == "found" and not self._state.last_created_playlist_id:
                    # Se encontró en el destino pero la playlist no llegó a
                    # crearse (o se desconoce su ID): no está en ningún lado.
                    if verification_pending:
                        track.failure_reason = kind_reason("unverified")
                        unconfirmed.append(track)
                        continue
                    track.transfer_status = "error"
                    track.failure_reason = _reason("not_inserted")
                    errored.append(track)
        report = build_transfer_report(
            started_at=self._state.transfer_started_iso or finished_iso,
            finished_at=finished_iso,
            elapsed_s=max(0.0, finished_mono - started_mono),
            destination=destination if destination is not None else self._state.destination,
            status=status,
            title=self._state.last_created_title or (title if title is not None else self._state.playlist_name),
            description=(
                self._state.last_created_description
                or (description if description is not None else self._state.playlist_description)
            ),
            playlist_id=self._state.last_created_playlist_id,
            detected=self._state.count_detected if detected is None else detected,
            processed=self._state.count_processed,
            confirmed=self._state.count_confirmed,
            failed=self._state.failed_tracks,
            pending_review=self._state.pending_review_tracks,
            api_rejected=self._state.api_rejected_tracks,
            errored=errored,
            unverified=unconfirmed,
            no_matches=no_matches,
            verification_pending=verification_pending,
            by_occurrence=tracks is not None,
        )
        report.operation_id = operation_id
        if not verification_pending:
            listed = {id(issue.track) for issue in report.issues}
            added = [track for track in session_tracks
                     if track.selected and track.transfer_status == "found" and id(track) not in listed]
            # Solo si coinciden con lo confirmado por la plataforma.
            if len(added) == report.confirmed:
                report.added_tracks = added
        self._state.last_report = report
        try:
            append_transfer_log(report, TRANSFER_HISTORY_JSONL)
        except OSError as exc:
            self._state._log(f"[WARN] No se pudo escribir el historial de transferencia: {exc}")

    def _record_auth_operation_failure(self, platform: str, error: BaseException) -> bool:
        if getattr(self._state, "on_auth_failure", None) is not None:
            return self._state.on_auth_failure(platform, error)
        auth_manager = getattr(self._state.service, "auth_manager", None)
        if auth_manager is not None:
            return auth_manager.record_operation_failure(platform, error)
        return False

    async def search_candidates(self, platform: str, query: str, limit: int = 5) -> list[Track]:
        """Busca pistas candidatas en la plataforma de destino."""
        return await self._state.service.search_candidates(platform, query, limit)

    async def add_track_to_remote(
        self, platform: str, playlist_id: str, track_id: str
    ) -> tuple[bool, str]:
        """Inserta una pista en una playlist remota ya existente."""
        return await self._state.service.add_track(platform, playlist_id, track_id)

    def remember_resolution(
        self, name: str, artist: str, platform: str, track_id: str, *, isrc: str = "",
        source: Track | None = None,
    ) -> None:
        """Persiste en caché una resolución manual de alternativa."""
        self._state.service.remember_resolution(name, artist, platform, track_id, isrc=isrc, source=source)

    async def _write_resolved(self, platform: str, ids: list[str], *, title: str = "",
                              description: str = "", playlist_id: str = "", tracks=None):
        """Divisiones, exportaciones y anexos. Tras una duda solo permite releer."""
        service, journal = self._state.service, self._state.job_journal
        if not ids or not all(opaque_id(tid) for tid in ids):
            raise ValueError("Identificadores de destino inválidos")
        if tracks is not None and not opaque_id(playlist_id):
            raise ValueError("Playlist de destino inválida")

        def digest(items):
            return hashlib.sha256(json.dumps(items).encode()).hexdigest()

        def _is_partial_subset(observed_ids: list[str], prior_data: dict) -> bool:
            before_ids = prior_data.get("before_ids")
            req_ids = prior_data.get("requested_ids")
            if not isinstance(before_ids, list) or not isinstance(req_ids, list):
                return False
            obs_c = Counter(observed_ids)
            bef_c = Counter(before_ids)
            req_c = Counter(req_ids)
            # Todo lo previo sigue ahí y lo añadido desde entonces es un subconjunto de lo pedido.
            return bef_c <= obs_c and (obs_c - bef_c) <= req_c

        async def _list_named_ids() -> list[str] | None:
            lister = getattr(service, "list_library_playlists", None)
            if not callable(lister):
                return None
            try:
                res = lister(platform)
                if not inspect.isawaitable(res):
                    return None
                pls = await res
            except Exception:
                return None
            if not isinstance(pls, list):
                return None
            return [
                str(p.id)
                for p in pls
                if getattr(p, "name", None) == title and getattr(p, "id", "")
            ]

        target = {"platform": platform, "playlist": playlist_id, "title": title}
        reused_remote_id = ""
        with journal.claim("transfer") as claimed:
            if not claimed:
                raise RuntimeError("Otra transferencia está activa")
            for job, phase, prior in await asyncio.to_thread(journal.recoverable, "mutation"):
                if prior["target"] != target:
                    continue
                if phase == "pending":
                    # Aún no se había autorizado el primer POST.
                    await asyncio.to_thread(journal.update, job, "cancelled")
                    continue
                remote = prior.get("remote")
                if not remote and not playlist_id:
                    # Creación fallida antes de recibir ID remoto: reutilizar solo
                    # una playlist con ese nombre que no existiera antes del intento.
                    preexisting = prior.get("preexisting_ids")
                    if isinstance(preexisting, list):
                        current_ids = await _list_named_ids()
                        if isinstance(current_ids, list):
                            preexisting_set = set(preexisting)
                            new_id = next(
                                (pid for pid in current_ids if pid not in preexisting_set),
                                None,
                            )
                            if new_id is not None:
                                remote = new_id
                            else:
                                await asyncio.to_thread(journal.update, job, "cancelled")
                                continue
                    else:
                        await asyncio.to_thread(journal.update, job, "cancelled")
                        continue
                if remote:
                    observed = await service.read_playlist_ids(platform, remote)
                    # Orden insensible además del exacto: algunas plataformas
                    # reordenan o deduplican al insertar.
                    if (
                        digest(observed) == prior["expected"]
                        or digest(sorted(observed)) == prior.get("expected_sorted")
                    ):
                        await asyncio.to_thread(journal.update, job, "confirmed")
                        if prior["request"] == digest(ids):
                            return True, remote, len(ids), []
                    elif (
                        (
                            prior.get("before")
                            and (
                                digest(observed) == prior["before"]
                                or digest(sorted(observed)) == prior.get("before_sorted")
                            )
                        )
                        or _is_partial_subset(observed, prior)
                    ):
                        # El destino sigue igual o solo recibió una parte de nuestra petición:
                        # se cancela el trabajo incompleto y se continúa con las pistas faltantes.
                        await asyncio.to_thread(journal.update, job, "cancelled")
                        if not playlist_id:
                            # La playlist nueva ya se creó: reutilizarla sin crear duplicados.
                            reused_remote_id = str(remote)
                        continue
                if phase in ("review", "submitted") and playlist_id and remote == playlist_id:
                    # La verificación falló o el destino cambió por fuera tras un
                    # corte: el llamante vuelve a leer el destino y anexa solo las
                    # pistas que faltan, así que el trabajo anterior se cancela en
                    # vez de bloquear la playlist para siempre.
                    await asyncio.to_thread(journal.update, job, "cancelled")
                    continue
                raise RuntimeError("Comprueba el destino antes de repetir la operación anterior")

            if not playlist_id and reused_remote_id:
                playlist_id = reused_remote_id
                if tracks is None:
                    tracks = [
                        Track(
                            id=tid,
                            name="",
                            artist="",
                            album="",
                            duration="",
                            img_url="",
                            platform=platform,
                        )
                        for tid in ids
                    ]

            before_sets: list[set[str]] | None = None
            if playlist_id:
                use_apple_sets = (
                    platform == "Apple Music"
                    and callable(getattr(type(service), "read_playlist_id_sets", None))
                )
                if use_apple_sets:
                    before_sets = await service.read_playlist_id_sets(platform, playlist_id)
                    before = [next(iter(sorted(s)), "") for s in before_sets]
                    present = {alias for aliases in before_sets for alias in aliases}
                else:
                    before = await service.read_playlist_ids(platform, playlist_id)
                    present = set(before)
                # El destino puede cambiar entre la prelectura de UI y el bloqueo.
                tracks = [tr for tr in (tracks or []) if tr.id not in present]
                ids = [tr.id for tr in tracks]
                if not ids:
                    return True, playlist_id, 0, []
            else:
                before = []
            preexisting_ids = None if playlist_id else await _list_named_ids()
            job = await asyncio.to_thread(journal.create, "mutation", {
                "target": target, "remote": playlist_id, "request": digest(ids),
                "before": digest(before),
                "before_sorted": digest(sorted(before)),
                "before_ids": list(before),
                "requested_ids": list(ids),
                "preexisting_ids": preexisting_ids,
                "expected": digest(before + ids),
                "expected_sorted": digest(sorted(before + ids)),
            })
            await asyncio.to_thread(journal.update, job, "submitted")
            if playlist_id:
                await service.add_tracks_to_playlist(platform, playlist_id, tracks)

                def _matches_tail(obs_ids: list[str], obs_sets: list[set[str]] | None) -> bool:
                    if obs_sets is not None and before_sets is not None:
                        if len(obs_sets) != len(before_sets) + len(ids):
                            return False
                        # Aceptar inserción al final o al inicio usando cualquier alias Apple (i.xxx / catalogId).
                        if all(b & o for b, o in zip(before_sets, obs_sets[:len(before_sets)])):
                            tail_sets = obs_sets[len(before_sets):]
                        elif all(b & o for b, o in zip(before_sets, obs_sets[len(ids):])):
                            tail_sets = obs_sets[:len(ids)]
                        else:
                            return False
                        remaining = list(tail_sets)
                        for tid in ids:
                            idx = next((i for i, aliases in enumerate(remaining) if tid in aliases), -1)
                            if idx < 0:
                                return False
                            remaining.pop(idx)
                        return True
                    tail = obs_ids[len(before):] if obs_ids[:len(before)] == before else None
                    if tail is not None and Counter(tail) == Counter(ids):
                        return True
                    # Algunas playlists (ordenadas por fecha reciente) insertan al principio.
                    if obs_ids[len(ids):] == before:
                        head = obs_ids[:len(ids)]
                        if Counter(head) == Counter(ids):
                            return True
                    return False

                async def _read_after() -> tuple[list[str], list[set[str]] | None]:
                    if before_sets is not None:
                        sets = await service.read_playlist_id_sets(platform, playlist_id)
                        return [next(iter(sorted(s)), "") for s in sets], sets
                    return await service.read_playlist_ids(platform, playlist_id), None

                observed, observed_sets = await _read_after()
                confirmed_ok = _matches_tail(observed, observed_sets)
                if platform == "Apple Music" and not confirmed_ok:
                    # Apple refleja POST /tracks con consistencia eventual (~1.5–3.5 s en listas grandes).
                    for delay in (1.5, 2.0):
                        await asyncio.sleep(delay)
                        observed, observed_sets = await _read_after()
                        if _matches_tail(observed, observed_sets):
                            confirmed_ok = True
                            break
                        if len(observed) != len(before):
                            # Ya cambió el tamaño sin coincidir; no repetir espera innecesaria.
                            break
                if not confirmed_ok:
                    await asyncio.to_thread(journal.update, job, "review")
                    raise RuntimeError("La playlist cambió o no confirmó todas las inserciones")
                result = (True, playlist_id, len(ids), [])
            else:
                def created(pid):
                    journal.update(job, "submitted", remote=opaque_id(pid))

                result = await service.create_playlist(
                    platform, title, ids, description, on_created=created,
                )
            ok, remote, count, rejected = result
            if not ok or count != len(ids) or rejected:
                await asyncio.to_thread(journal.update, job, "review")
                raise RuntimeError("Inserción sin confirmar. Revisa la playlist de destino")
            await asyncio.to_thread(journal.update, job, "confirmed")
            return result

    async def append_remote_tracks(self, platform: str, playlist_id: str, tracks: list[Track]) -> int:
        if self._state.job_journal is None:
            return await self._state.service.add_tracks_to_playlist(platform, playlist_id, tracks)
        _, _, count, _ = await self._write_resolved(
            platform, [tr.id for tr in tracks], playlist_id=playlist_id, tracks=tracks,
        )
        return count

    async def create_remote_playlist(
        self, platform: str, title: str, track_ids: list[str], description: str = ""
    ) -> tuple[bool, str, int, list[str]]:
        """Crea una playlist remota en la plataforma indicada."""
        if self._state.job_journal is None:
            return await self._state.service.create_playlist(platform, title, track_ids, description)
        try:
            return await self._write_resolved(platform, track_ids, title=title, description=description)
        except Exception as exc:
            self._state._log(f"[WARN] {platform}: {type(exc).__name__}")
            return False, "No se pudo confirmar la creación. Revisa el destino", 0, []

    async def delete_remote_playlist(self, platform: str, playlist_id: str) -> tuple[bool, str]:
        """Elimina una playlist remota en la plataforma indicada."""
        return await self._state.service.delete_playlist(platform, playlist_id)

    # Despacho por plataforma: un dict evita repetir la cadena de comparaciones.
    _INIT_METHODS = {
        "YouTube Music": "init_youtube",
        "Apple Music": "init_apple",
        "Spotify": "init_spotify",
    }

    async def _ensure_auth(self, platform: str) -> bool:
        method = self._INIT_METHODS.get(platform)
        if method is None:
            return False
        return await getattr(self._state.service, method)()
