"""Shared transfer helpers used by :mod:`core.state`.

This module contains transfer concerns that do not need to own ``AppState``:
rate-limit aware searches and compact error descriptions.  The state object
remains the workflow coordinator; these helpers only receive their explicit
service and logging dependencies.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable, Optional

from core.i18n import t, tn
from core.models import SearchResult, Track
from engine.normalizer import normalize_playlist_id
from services.circuit_breaker import RateLimitError


# ══════════════════════════════════════════════════════════════════════
# REPORTE DE TRANSFERENCIA
# ══════════════════════════════════════════════════════════════════════

# ``unverified``: se buscó y puede que esté en la playlist, pero no hay prueba.
KIND_PRIORITY = {"error": 4, "api_rejected": 3, "not_found": 2, "revision": 1, "unverified": 0}
KIND_ORDER = ("not_found", "revision", "api_rejected", "error", "unverified")


def kind_label(kind: str) -> str:
    return t(f"dialogs.transfer_report.kind_{kind}")


def kind_reason(kind: str) -> str:
    """Motivo genérico en el idioma activo (``""`` si el tipo es desconocido)."""
    return t(f"dialogs.transfer_report.kind_reason_{kind}") if kind in KIND_PRIORITY else ""


def _track_payload(track: Track) -> dict:
    """Serializa solo metadatos públicos de una pista (sin credenciales)."""
    return {
        "id": str(track.id or ""),
        "name": track.name,
        "artist": track.artist,
        "album": track.album,
        "platform": track.platform,
        "duration_ms": int(getattr(track, "duration_ms", 0) or 0),
        "isrc": track.isrc or "",
        "source_url": track.source_url or "",
    }


@dataclass
class TransferIssue:
    """Una pista que no quedó confirmada en la playlist de destino."""

    track: Track
    kind: str
    reason: str = ""
    resolved: bool = False

    def to_dict(self) -> dict:
        return {
            **_track_payload(self.track),
            "kind": self.kind,
            "reason": self.reason,
            "resolved": self.resolved,
        }


@dataclass
class TransferReport:
    """Resumen persistible de una transferencia y sus incidencias."""

    started_at: str
    finished_at: str
    elapsed_s: float
    destination: str
    status: str
    title: str
    description: str
    playlist_id: str
    detected: int
    processed: int
    confirmed: int
    issues: list[TransferIssue] = field(default_factory=list)
    verification_pending: bool = False
    recovery_id: str = ""
    recovery_phase: str = ""
    operation_id: str = ""
    no_matches: bool = False
    # Añadir a una playlist existente: ``already`` son las comprobadas como presentes.
    added_to_existing: bool = False
    already: int = 0
    repeated: int = 0
    # Las confirmadas, cuando se sabe cuáles son (no se persisten).
    added_tracks: list[Track] = field(default_factory=list)

    @property
    def missing(self) -> list[TransferIssue]:
        return [issue for issue in self.issues if not issue.resolved]

    @property
    def attention(self) -> list[TransferIssue]:
        """Pistas que seguro no entraron y piden una decisión."""
        return [issue for issue in self.missing if issue.kind != "unverified"]

    @property
    def resolved(self) -> list[TransferIssue]:
        return [issue for issue in self.issues if issue.resolved]

    @property
    def unverified(self) -> int:
        """Resto sin prueba: así todos los números suman lo elegido."""
        known = self.confirmed + self.already + self.repeated + len(self.attention)
        return max(0, self.detected - known)

    @property
    def all_ok(self) -> bool:
        return not self.attention and not self.unverified and self.outcome in ("all_added", "existing")

    @property
    def outcome(self) -> str:
        if self.added_to_existing:
            return "existing"
        if self.no_matches:
            return "no_matches"
        if self.verification_pending and not self.confirmed:
            return "unverified"
        if self.status == "ERROR":
            return "interrupted"
        if (not self.confirmed and not self.playlist_id
                and any(issue.kind == "revision" for issue in self.attention)):
            return "review_only"
        if not self.attention and not self.unverified:
            return "all_added"
        return "partial"

    def counts(self) -> dict:
        return {
            "detected": self.detected,
            "processed": self.processed,
            "confirmed": self.confirmed,
            "missing": len(self.attention),
            "unverified": self.unverified,
        }

    def to_dict(self) -> dict:
        data = {
            "schema": 1,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "elapsed_s": round(self.elapsed_s, 3),
            "destination": self.destination,
            "status": self.status,
            "title": self.title,
            "description": self.description,
            "playlist_id": self.playlist_id,
            "counts": self.counts(),
            # Las «sin confirmar» van aparte: el historial no las cuenta como fallo.
            "issues": [i.to_dict() for i in self.issues if i.kind != "unverified"],
        }
        unverified = [i.to_dict() for i in self.issues if i.kind == "unverified"]
        if unverified:
            data["unverified"] = unverified
        if self.verification_pending:
            data["verification_pending"] = True
        if self.operation_id:
            data["operation_id"] = self.operation_id
        return data


def _issue_key(track: Track) -> tuple:
    return (
        str(track.platform or ""),
        str(track.id or ""),
        (track.name or "").strip().lower(),
        (track.artist or "").strip().lower(),
    )


def build_transfer_report(
    *,
    started_at: str,
    finished_at: str,
    elapsed_s: float,
    destination: str,
    status: str,
    title: str,
    description: str,
    playlist_id: str,
    detected: int,
    processed: int,
    confirmed: int,
    failed: Iterable[Track] = (),
    pending_review: Iterable[Track] = (),
    api_rejected: Iterable[Track] = (),
    errored: Iterable[Track] = (),
    unverified: Iterable[Track] = (),
    no_matches: bool = False,
    verification_pending: bool = False,
    by_occurrence: bool = False,
) -> TransferReport:
    """Construye el reporte deduplicado con prioridad de motivo.

    Una misma pista puede aparecer en varias listas (por ejemplo, un fallo
    de red y luego un error de inserción). Se conserva una sola incidencia
    con el motivo más informativo: error > rechazo API > no encontrada >
    revisión.
    """
    issues: dict[tuple, TransferIssue] = {}

    def add(tracks: Iterable[Track], kind: str) -> None:
        for track in tracks:
            if track is None:
                continue
            key = (id(track),) if by_occurrence else _issue_key(track)
            reason = (getattr(track, "failure_reason", "") or "").strip()
            if not reason:
                reason = kind_reason(kind)
            current = issues.get(key)
            if current is None or KIND_PRIORITY.get(kind, 0) > KIND_PRIORITY.get(current.kind, 0):
                issues[key] = TransferIssue(track=track, kind=kind, reason=reason)

    add(failed, "not_found")
    add(pending_review, "revision")
    add(api_rejected, "api_rejected")
    add(errored, "error")
    add(unverified, "unverified")

    ordered = sorted(
        issues.values(),
        key=lambda issue: (-KIND_PRIORITY.get(issue.kind, 0), issue.track.name.lower()),
    )
    # Refleja el motivo elegido en la pista para que la telemetría y el
    # export existentes lo muestren sin duplicar lógica.
    for issue in ordered:
        if not (getattr(issue.track, "failure_reason", "") or "").strip():
            try:
                issue.track.failure_reason = issue.reason
            except Exception:  # pylint: disable=broad-exception-caught
                pass
    return TransferReport(
        started_at=started_at,
        finished_at=finished_at,
        elapsed_s=elapsed_s,
        destination=destination,
        status=status,
        title=title,
        description=description,
        playlist_id=normalize_playlist_id(destination, playlist_id),
        detected=detected,
        processed=processed,
        confirmed=confirmed,
        issues=ordered,
        verification_pending=bool(verification_pending),
        no_matches=bool(no_matches),
    )


def format_elapsed(seconds: float) -> str:
    """Formatea segundos como mm:ss (o h:mm:ss si supera la hora)."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _append_jsonl(path: str | Path, record: dict) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def append_transfer_log(report: TransferReport, path: str | Path) -> None:
    """Añade una línea JSONL con el reporte completo de la transferencia."""
    record = {"type": "transfer", "ts": report.finished_at, **report.to_dict()}
    _append_jsonl(path, record)


def append_resolution_log(
    report: TransferReport,
    issue: TransferIssue,
    alternative: Track,
    path: str | Path,
    *,
    query: str = "",
) -> None:
    """Registra la inserción manual de una alternativa en la playlist."""
    original = issue.to_dict()
    original["resolved"] = False
    record = {
        "type": "resolution",
        "operation_id": report.operation_id or report.recovery_id,
        "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
        "playlist_id": report.playlist_id,
        "destination": report.destination,
        "title": report.title,
        "original": original,
        "alternative": _track_payload(alternative),
        "query": query,
    }
    _append_jsonl(path, record)


def _count(name: str, n: int, **kwargs) -> str:
    key = f"dialogs.transfer_report.{name}"
    return tn(f"{key}_one", f"{key}_other", n, **kwargs)


def existing_summary(report: TransferReport) -> str:
    """«12 añadidas · 3 ya estaban · 2 no encontradas…» sin omitir categorías."""
    parts = [_count("part_added", report.confirmed)]
    if report.already:
        parts.append(_count("part_already", report.already))
    kinds = [issue.kind for issue in report.attention]
    for kind in KIND_ORDER:
        if kind in kinds:
            parts.append(_count(f"part_{kind}", kinds.count(kind)))
    if report.unverified:
        parts.append(_count("part_unverified", report.unverified))
    if report.repeated:
        parts.append(_count("part_repeated", report.repeated))
    return " · ".join(parts)


def report_headline(report: TransferReport) -> str:
    """Frase principal del resultado; la usan pantalla, aviso, Registro y TXT."""
    outcome = report.outcome
    total, added = report.detected, report.confirmed
    if outcome == "existing":
        return existing_summary(report)
    if outcome == "all_added":
        return _count("head_all", added)
    if outcome == "review_only":
        return t("dialogs.transfer_report.head_review_only")
    if outcome == "no_matches":
        return t("dialogs.transfer_report.head_no_matches", dest=report.destination)
    if outcome == "unverified":
        key = "head_unverified" if report.playlist_id else "head_unverified_unknown"
        parts = [t(f"dialogs.transfer_report.{key}")]
    else:
        parts = [_count("head_added", added, total=total)]
        if outcome == "interrupted":
            parts[0] = t("dialogs.transfer_report.head_interrupted", result=parts[0])
    if report.attention:
        parts.append(_count("head_attention", len(report.attention)))
    if report.unverified and outcome != "unverified":
        parts.append(_count("head_unverified_count", report.unverified))
    return " · ".join(parts)


def report_detail(report: TransferReport) -> str:
    """Qué puede hacer el usuario ahora (``""`` si no hay nada que hacer)."""
    outcome = report.outcome
    if report.all_ok:
        return ""
    if outcome == "interrupted":
        phase = report.recovery_phase
        if phase in ("pending", "running", "prepared"):
            key = "detail_resume"
        elif phase in ("submitted", "review") or report.verification_pending:
            key = "detail_verify"
        else:
            key = "detail_interrupted"
    elif outcome == "unverified":
        key = "detail_verify"
    elif outcome in ("review_only", "no_matches"):
        key = f"detail_{outcome}"
    else:
        key = "detail_partial"
    # Sin listas abajo, lo único que queda es mirar la playlist.
    if not report.attention and key in ("detail_partial", "detail_interrupted"):
        key = "detail_verify"
    return t(f"dialogs.transfer_report.{key}")


def added_label(report: TransferReport) -> str:
    """Sin verificación no se pinta un cero: no se sabe cuántas entraron."""
    if report.verification_pending and not report.confirmed:
        return t("dialogs.transfer_report.stat_pending")
    return str(report.confirmed)


def summary_figures(report: TransferReport) -> list[tuple[str, str]]:
    """Los cuatro recuadros, siempre los mismos y en este orden."""
    return [
        ("confirmed", added_label(report)),
        ("detected", str(report.detected)),
        # Un informe restaurado o de «añadir» no midió tiempo.
        ("time", format_elapsed(report.elapsed_s) if report.elapsed_s > 0 else "—"),
        ("missing", str(len(report.attention))),
    ]


def extra_figures(report: TransferReport) -> str:
    """Lo demás que hace cuadrar lo elegido; vacío si todo es cero."""
    extras = (("already", report.already), ("unverified", report.unverified),
              ("repeated", report.repeated))
    return " · ".join(
        f"{t(f'dialogs.transfer_report.stat_{key}')}: {value}" for key, value in extras if value
    )


def report_to_text(report: TransferReport) -> str:
    """Representación legible del reporte para exportación TXT."""
    lines = [
        f"# Melomaniac — {t('dialogs.transfer_report.title')}\n",
        f"# {t('dialogs.transfer_report.txt_date')}: {report.finished_at}\n",
        f"# {t('dialogs.transfer_report.txt_destination')}: {report.destination}\n",
        f"# Playlist: {report.title}\n",
    ]
    if report.description:
        lines.append(f"# {t('dialogs.transfer_report.txt_description')}: {report.description}\n")
    if report.playlist_id:
        lines.append(f"# Playlist ID: {report.playlist_id}\n")
    lines.append(f"# {report_headline(report)}\n")
    if detail := report_detail(report):
        lines.append(f"# {detail}\n")
    figures = [
        f"{t(f'dialogs.transfer_report.stat_{key}')}: {value}"
        for key, value in summary_figures(report)
    ]
    if extras := extra_figures(report):
        figures.append(extras)
    lines.append(f"# {' · '.join(figures)}\n\n")
    groups = [(kind_label(kind), [i for i in report.missing if i.kind == kind]) for kind in KIND_ORDER]
    groups.append((t("dialogs.transfer_report.resolved_section"), report.resolved))
    for label, group in groups:
        if not group:
            continue
        lines.append(f"[{label}] ({len(group)})\n")
        for issue in group:
            track = issue.track
            mark = "✓" if issue.resolved else "✗"
            reason = (t("dialogs.transfer_report.resolved_reason") if issue.resolved
                      else issue.reason or kind_reason(issue.kind) or "—")
            lines.append(f"{mark} {track.name} | {track.artist} | {reason}\n")
        lines.append("\n")
    return "".join(lines)


def failure_reason_from_exc(exc: BaseException) -> str:
    """Return a short, user-facing description for a failed operation."""
    msg = str(exc)
    return msg[:300] + ("…" if len(msg) > 300 else "")


async def search_with_rate_limit_backoff(
    service,
    platform: str,
    name: str,
    artist: str,
    *,
    local_duration_s: Optional[int] = None,
    local_duration_ms: int = 0,
    local_is_explicit: bool = False,
    local_isrc: str | None = None,
    log: Optional[Callable[[str], None]] = None,
    backoff_steps: int = 1,
) -> SearchResult:
    """Search through the service and trip the platform breaker on HTTP 429.

    The default strategy is fail-fast: the circuit breaker owns the cooldown,
    so this helper does not issue extra requests after a rate-limit response.
    ``backoff_steps`` remains available for compatibility with the existing
    caller contract.
    """
    rl_backoff: Optional[float] = None
    for _step in range(backoff_steps):
        try:
            return await service.search_with_fallback(
                platform,
                name,
                artist,
                local_duration_s=local_duration_s,
                local_duration_ms=local_duration_ms,
                local_is_explicit=local_is_explicit,
                local_isrc=local_isrc,
            )
        except RateLimitError as exc:
            retry_after = max(1, int(exc.retry_after))
            if rl_backoff is None:
                rl_backoff = float(retry_after)
            breaker = getattr(service, "_cb", {}).get(platform)
            if breaker is not None:
                breaker.trip(retry_after)
            if log:
                log(
                    f"[WARN] 429 {platform}: abriendo breaker ~{retry_after}s · "
                    f"búsqueda abortada para '{name}'"
                )
            raise

    if log:
        log(f"[ERROR] 429: reintentos agotados en {platform}")
    raise RateLimitError(platform, int(rl_backoff or 60))
