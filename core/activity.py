"""Cronología de operaciones. No consume eventos de reproducción."""
from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from core.i18n import t, tn
from core.jobs import JobJournal
from core.playlist_sync import CHANGE_KEYS


@dataclass(frozen=True)
class Activity:
    operation_id: str
    kind: str
    state: str
    started: float | None
    updated: float | None
    counts: dict[str, int]
    destination: str = ""
    resumable: bool = False

    @property
    def total(self) -> int:
        return sum(self.counts.values())


def change_parts(changes: dict[str, int]) -> list[str]:
    """Cambios de una ejecución en palabras; los mismos rótulos en tarjeta, avisos y actividad."""
    return [tn(f"sync.change.{key}_one", f"sync.change.{key}_other", changes[key])
            for key in CHANGE_KEYS if changes.get(key)]


def sync_notices(runs) -> list[dict]:
    """Ejecuciones que merecen aviso: altas, decisiones nuevas o un problema de acceso sin avisar."""
    notices = []
    for run in runs:
        changes = run.changes or {}
        notice = {"link_id": run.link_id, "name": run.name, "added": changes.get("added", 0),
                  "review": changes.get("review", 0), "alert": run.alert}
        if notice["added"] or notice["review"] or notice["alert"]:
            notices.append(notice)
    return notices


def notice_text(notices: list[dict]) -> str:
    """Una sola línea, aunque haya varios vínculos."""
    totals = {key: sum(n[key] for n in notices) for key in ("added", "review")}
    parts = change_parts(totals)
    alerts = sum(bool(n["alert"]) for n in notices)
    if len(notices) == 1:
        if alerts:
            parts.append(t("sync.notice.access"))
        return t("sync.notice.one", name=notices[0]["name"], detail=" · ".join(parts))
    if alerts:
        parts.append(t("sync.notice.access_many", n=alerts))
    return t("sync.notice.many", n=len(notices), detail=" · ".join(parts))


def _time(value):
    try:
        return datetime.fromisoformat(value).timestamp()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _count(value) -> int:
    return max(0, value) if type(value) is int else 0


def _issue_key(issue: dict) -> tuple:
    return tuple(str(issue.get(k, "")) for k in ("id", "platform", "name", "artist", "kind"))


def _reports(path: Path):
    if not path.exists():
        return
    entries = {}
    legacy = {}
    with path.open("rb") as lines:
        for line_no, line in enumerate(lines):
            try:
                row = json.loads(line)
            except (ValueError, UnicodeError):
                continue
            if not isinstance(row, dict) or row.get("schema", 1) != 1:
                continue
            op = row.get("operation_id")
            op = op if isinstance(op, str) else ""
            target = (str(row.get("destination", "")), str(row.get("playlist_id", "")))
            if row.get("type") == "resolution" and isinstance(row.get("original"), dict):
                if not op and target[1]:
                    op = legacy.get(target)
                if op in entries:
                    report, issues = entries[op]
                    key = _issue_key(row["original"])
                    if key in issues and issues[key]:
                        issues[key] -= 1
                        report["resolved_count"] += 1
                        report["updated"] = row.get("ts")
            elif row.get("type") == "transfer" and isinstance(row.get("counts"), dict):
                op = op or f"legacy:{line_no}"
                row["resolved_count"] = 0
                raw = row.get("issues")
                issues = Counter(_issue_key(x) for x in (raw if isinstance(raw, list) else [])
                                 if isinstance(x, dict) and not x.get("resolved"))
                entries[op] = row, issues
                if target[1]:
                    legacy[target] = op if legacy.get(target, op) == op else None

    for op, (row, issues) in entries.items():
        counts = row["counts"]
        total = _count(counts.get("detected"))
        confirmed = min(total, _count(counts.get("confirmed")) + row["resolved_count"])
        review = min(total - confirmed, sum(n for k, n in issues.items() if k[-1] == "revision"))
        failed = min(total - confirmed - review, sum(n for k, n in issues.items() if k[-1] != "revision"))
        remaining = total - confirmed - review - failed
        yield Activity(op, "transfer", str(row.get("status", "")).lower(),
                       _time(row.get("started_at")), _time(row.get("updated") or row.get("finished_at")),
                       dict(confirmed=confirmed, review=review, failed=failed, pending=remaining),
                       str(row.get("destination", "")))


def activity_page(journal: JobJournal, reports: Path, *, runs=(), kind: str | None = None,
                  limit: int = 50, offset: int = 0) -> list[Activity]:
    """Reunir trabajos de un lote. Un informe final prevalece sobre su reserva."""
    if limit < 1 or offset < 0:
        raise ValueError("Página inválida")
    result = {}
    batches = {}
    for op, job_kind, phase, start, updated, data in journal.operations():
        if job_kind == "download":
            counts, _, last = batches.setdefault(op, (Counter(), start, updated))
            counts[phase] += 1
            batches[op] = counts, start, max(last or 0, updated or 0) or None
        elif isinstance(data.get("tracks"), list):
            n = len(data["tracks"])
            confirmed = min(n, _count(data.get("confirmed")))
            result[op] = Activity(op, job_kind, phase, start or _time(data.get("started_at")),
                                  updated, {"confirmed": confirmed, "pending": n - confirmed},
                                  str(data.get("destination", "")), phase in ("paused", "pending", "running"))
    for op, (counts, start, updated) in batches.items():
        state = next((key for key in ("running", "prepared", "pending", "paused", "failed", "cancelled")
                      if counts[key]), "confirmed")
        result[op] = Activity(op, "download", state, start, updated, dict(counts),
                              resumable=bool(counts["paused"] or counts["pending"]))
    for report in _reports(reports):
        job = result.get(report.operation_id)
        if job and job.state in ("review", "submitted", "pending", "running", "paused", "cancelled"):
            report = replace(report, state=job.state, resumable=job.resumable,
                             updated=max(job.updated or 0, report.updated or 0))
        result[report.operation_id] = report
    for run in runs:
        if run.run_id:
            route = " → ".join(part for part in (run.name, run.target_name) if part)
            result[run.run_id] = Activity(run.run_id, "sync", run.status.value, run.started_at,
                                           run.finished_at, dict(run.changes or {}), route)
    rows = [r for r in result.values() if kind is None or r.kind == kind]
    rows.sort(key=lambda r: (r.updated or r.started or 0, r.operation_id), reverse=True)
    return rows[offset:offset + limit]
