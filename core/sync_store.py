"""Persistencia de vínculos y altas pendientes en el diario de trabajos."""

from __future__ import annotations

import json
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from core.jobs import JobJournal, opaque_id, track_snapshot
from core.models import Track
from core.playlist_sync import (
    OPEN_STATES, DownloadTarget, PlaylistRef, SyncBlocked, SyncItem, SyncLink,
    SyncResult, SyncStatus,
)


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class SyncStore:
    def __init__(self, journal: JobJournal) -> None:
        self.journal = journal

    @contextmanager
    def _connect(self, *, write: bool = False):
        with self.journal._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS sync_links (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL, observed INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS sync_items (
                    link_id TEXT NOT NULL, key TEXT NOT NULL, position INTEGER NOT NULL,
                    track TEXT NOT NULL, recording_key TEXT NOT NULL, state TEXT NOT NULL,
                    match_id TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
                    job_id TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (link_id, key)
                );
                CREATE TABLE IF NOT EXISTS sync_runs (
                    id TEXT PRIMARY KEY, link_id TEXT NOT NULL, started_at REAL NOT NULL,
                    finished_at REAL NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL, counts TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sync_runs_link_time ON sync_runs(link_id, started_at);
                -- Tablas aparte: la versión anterior inserta en sync_runs por posición.
                CREATE TABLE IF NOT EXISTS sync_run_changes (
                    run_id TEXT PRIMARY KEY, changes TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sync_names (
                    link_id TEXT PRIMARY KEY, source TEXT NOT NULL, target TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sync_assets (
                    key TEXT PRIMARY KEY, job_id TEXT NOT NULL
                );
            """)
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def _encode(link: SyncLink) -> str:
        return _dump(asdict(link))

    @staticmethod
    def _decode(raw: str) -> SyncLink:
        data = json.loads(raw)
        data["source"] = PlaylistRef(**data["source"])
        target = data["target"]
        data["target"] = DownloadTarget(**target) if "manifest_id" in target else PlaylistRef(**target)
        data.setdefault("mirror_deletions", False)
        return SyncLink(**data)

    def add(self, link: SyncLink, *, baseline: list[SyncItem] | None = None) -> SyncLink:
        """Propiedad única del destino y detección de ciclos en la misma transacción."""
        with self._connect(write=True) as db:
            links = [self._decode(row[0]) for row in db.execute("SELECT payload FROM sync_links")]
            def endpoint(ref):
                if isinstance(ref, PlaylistRef):
                    return (ref.platform, ref.playlist_id)
                return ("local", ref.manifest_id)
            edge: dict[tuple, list[tuple]] = {}
            target = endpoint(link.target)
            for other in links:
                if (baseline is not None and link.source == other.source
                        and isinstance(link.target, DownloadTarget)
                        and isinstance(other.target, DownloadTarget)
                        and Path(link.target.directory) == Path(other.target.directory)):
                    raise SyncBlocked(SyncStatus.ERROR, "download_follow_exists")
                if endpoint(other.target) == target:
                    raise ValueError("El destino ya tiene un vínculo")
                edge.setdefault(endpoint(other.source), []).append(endpoint(other.target))
            todo = [target]
            visited = set()
            while todo:
                node = todo.pop()
                if node == endpoint(link.source):
                    raise ValueError("Vínculo circular")
                if node not in visited:
                    visited.add(node)
                    todo.extend(edge.get(node, ()))
            db.execute("INSERT INTO sync_links(id, payload) VALUES (?, ?)",
                       (link.link_id, self._encode(link)))
            if baseline is not None:
                self._observe(db, link, baseline)
        return link

    def links(self) -> list[SyncLink]:
        with self._connect() as db:
            return [self._decode(row[0]) for row in db.execute("SELECT payload FROM sync_links ORDER BY rowid")]

    def _get(self, db, link_id: str) -> tuple[SyncLink, bool]:
        row = db.execute("SELECT payload, observed FROM sync_links WHERE id = ?", (link_id,)).fetchone()
        if row is None:
            raise SyncBlocked(SyncStatus.ERROR, "unknown_link")
        return self._decode(row[0]), bool(row[1])

    def get(self, link_id: str) -> SyncLink:
        with self._connect() as db:
            return self._get(db, link_id)[0]

    def _require(self, db, link: SyncLink) -> bool:
        current, observed = self._get(db, link.link_id)
        if not current.enabled or current.version != link.version:
            raise SyncBlocked(SyncStatus.DEFERRED, "link_changed")
        return observed

    def require_current(self, link: SyncLink) -> None:
        with self._connect() as db:
            self._require(db, link)

    @contextmanager
    def effect(self, link: SyncLink):
        """Un cambio de versión y el inicio de un efecto son mutuamente excluyentes."""
        with self.journal.claim(f"sync-effect-{link.link_id}") as locked:
            if not locked:
                raise SyncBlocked(SyncStatus.DEFERRED, "sync_effect_busy")
            self.require_current(link)
            yield

    def set_enabled(self, link_id: str, enabled: bool) -> SyncLink:
        return self._reschedule(link_id, enabled=bool(enabled))

    def set_schedule(self, link_id: str, schedule: str) -> SyncLink:
        from core.playlist_sync import SYNC_INTERVALS

        interval = SYNC_INTERVALS["hour" if schedule == "startup" else schedule]
        return self._reschedule(link_id, while_open=schedule != "startup", interval_seconds=interval)

    def set_mirror_deletions(self, link_id: str, enabled: bool) -> SyncLink:
        return self._reschedule(link_id, mirror_deletions=bool(enabled))

    def include_baseline(self, link_id: str) -> SyncLink:
        """Deja pendientes las pistas que el vínculo tomó como referencia inicial."""
        return self._reschedule(link_id, include_existing=True, then="""
            UPDATE sync_items SET state = 'pending', reason = '' WHERE link_id = ? AND state = 'baseline'
        """)

    def _reschedule(self, link_id: str, *, then: str = "", **changes) -> SyncLink:
        # Lee primero el identificador almacenado para no construir rutas con entradas arbitrarias.
        saved = self.get(link_id)
        with self.journal.claim(f"sync-effect-{saved.link_id}") as locked, self._connect(write=True) as db:
            if not locked:
                raise SyncBlocked(SyncStatus.DEFERRED, "sync_effect_busy")
            current, _ = self._get(db, link_id)
            due = 0
            if "interval_seconds" in changes and current.last_checked is not None:
                due = current.last_checked + changes["interval_seconds"]
            link = replace(current, version=current.version + 1, next_due=due, **changes)
            db.execute("UPDATE sync_links SET payload = ? WHERE id = ?", (self._encode(link), link_id))
            if then:
                db.execute(then, (link_id,))
        return link

    def remove(self, link_id: str) -> None:
        """Desvincula y conserva sus ejecuciones y archivos."""
        with self.journal.claim("playlist-sync") as locked:
            if not locked:
                raise SyncBlocked(SyncStatus.DEFERRED, "sync_busy")
            with self._connect(write=True) as db:
                db.execute("DELETE FROM sync_items WHERE link_id = ?", (link_id,))
                db.execute("DELETE FROM sync_links WHERE id = ?", (link_id,))

    def _items(self, db, link_id: str) -> list[SyncItem]:
        rows = db.execute("""
            SELECT key, position, track, recording_key, state, match_id, reason, job_id
            FROM sync_items WHERE link_id = ? ORDER BY rowid
        """, (link_id,))
        return [SyncItem(key, pos, Track(**json.loads(track)), recording, state, match, reason, job)
                for key, pos, track, recording, state, match, reason, job in rows]

    def items(self, link_id: str) -> list[SyncItem]:
        with self._connect() as db:
            return self._items(db, link_id)

    def counts(self, link_id: str) -> dict[str, int]:
        with self._connect() as db:
            return dict(db.execute(
                "SELECT state, count(*) FROM sync_items WHERE link_id = ? GROUP BY state", (link_id,),
            ))

    def review_counts(self, *, enabled_only: bool = False) -> dict[str, int]:
        """Pistas que esperan una decisión, por vínculo, en una sola consulta."""
        with self._connect() as db:
            return dict(db.execute("""
                SELECT i.link_id, count(*) FROM sync_items i JOIN sync_links l ON l.id = i.link_id
                WHERE i.state = 'review' AND (? = 0 OR json_extract(l.payload, '$.enabled') = 1)
                GROUP BY i.link_id
            """, (int(enabled_only),)))

    def names(self) -> dict[str, tuple[str, str]]:
        """Nombres de origen y destino leídos en la última ejecución de cada vínculo."""
        with self._connect() as db:
            return {row[0]: (row[1], row[2]) for row in db.execute("SELECT link_id, source, target FROM sync_names")}

    def save_names(self, link_id: str, source: str, target: str) -> None:
        if not source and not target:
            return
        with self._connect(write=True) as db:
            db.execute("""
                INSERT INTO sync_names VALUES (?, ?, ?) ON CONFLICT(link_id) DO UPDATE SET
                    source = CASE WHEN excluded.source = '' THEN source ELSE excluded.source END,
                    target = CASE WHEN excluded.target = '' THEN target ELSE excluded.target END
            """, (link_id, source, target))

    @staticmethod
    def _plan(link, observed, previous, current):
        past = {item.key: item for item in previous}
        repeated = Counter(item.recording_key for item in previous)
        for item in current:
            earlier = past.get(item.key)
            if earlier:
                if earlier.state == "absent":
                    yield replace(item, state="review", reason="returned")
                elif earlier.state in OPEN_STATES:
                    yield replace(earlier, track=item.track)
                continue
            if not observed and not link.include_existing:
                state = "baseline"
            elif repeated[item.recording_key]:
                state = "review"
            else:
                state = "pending"
            repeated[item.recording_key] += 1
            yield replace(item, state=state, reason="repeated_recording" if state == "review" else "")

    def preview(self, link: SyncLink, current: list[SyncItem]) -> list[SyncItem]:
        with self._connect() as db:
            observed = self._require(db, link)
            return list(self._plan(link, observed, self._items(db, link.link_id), current))

    def observe(self, link: SyncLink, current: list[SyncItem]) -> None:
        with self._connect(write=True) as db:
            self._observe(db, link, current)

    def _observe(self, db, link: SyncLink, current: list[SyncItem]) -> None:
        observed = self._require(db, link)
        previous = self._items(db, link.link_id)
        plan = list(self._plan(link, observed, previous, current))
        db.executemany("""
            INSERT INTO sync_items(link_id, key, position, track, recording_key, state, match_id, reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(link_id, key) DO UPDATE SET
                track = excluded.track, state = excluded.state,
                match_id = excluded.match_id, reason = excluded.reason
        """, [(link.link_id, i.key, i.position, _dump(track_snapshot(i.track)), i.recording_key,
               i.state, i.match_id, i.reason) for i in plan])
        active = {item.key for item in current}
        db.executemany("""
            UPDATE sync_items SET state = 'absent', reason = 'removed_from_source'
            WHERE link_id = ? AND key = ?
        """, [(link.link_id, item.key) for item in previous
              if item.key not in active and item.state in ("baseline", "pending", "retry", "review")])
        db.execute("UPDATE sync_links SET observed = 1 WHERE id = ?", (link.link_id,))

    def set_item(self, link: SyncLink, item: SyncItem, state: str, *,
                 match_id: str = "", reason: str = "", job_id: str = "") -> None:
        with self._connect(write=True) as db:
            self._require(db, link)
            db.execute("""
                UPDATE sync_items SET state = ?, match_id = ?, reason = ?, job_id = ?
                WHERE link_id = ? AND key = ?
            """, (state, match_id, reason, job_id or item.job_id, link.link_id, item.key))

    def mark_sending(self, link: SyncLink, batch: list[tuple[SyncItem, str]]) -> None:
        with self._connect(write=True) as db:
            self._require(db, link)
            db.executemany("""
                UPDATE sync_items SET state = 'sending', match_id = ?, reason = ''
                WHERE link_id = ? AND key = ?
            """, [(match_id, link.link_id, item.key) for item, match_id in batch])

    def review(self, link_id: str, key: str, match_id: str | None, *, retry_uncertain: bool = False) -> None:
        """Confirma un candidato concreto o descarta una alta sin tocar el destino."""
        if match_id is not None and not opaque_id(match_id):
            raise ValueError("Identificador inválido")
        with self.journal.claim("playlist-sync") as locked:
            if not locked:
                raise SyncBlocked(SyncStatus.DEFERRED, "sync_busy")
            with self._connect(write=True) as db:
                row = db.execute("SELECT state FROM sync_items WHERE link_id = ? AND key = ?",
                                 (link_id, key)).fetchone()
                if row is None or row[0] not in ({"review", "uncertain"} if retry_uncertain else {"review"}):
                    raise ValueError("La pista no espera revisión")
                db.execute("""
                    UPDATE sync_items SET state = ?, match_id = ?, reason = ''
                    WHERE link_id = ? AND key = ?
                """, ("pending" if match_id else "skipped", match_id or "", link_id, key))

    def asset_job(self, key: str, payload: dict) -> str:
        """Reserva un único trabajo de audio por grabación, formato y ubicación."""
        with self._connect(write=True) as db:
            row = db.execute("SELECT job_id FROM sync_assets WHERE key = ?", (key,)).fetchone()
            if row is not None:
                return row[0]
            job_id = uuid4().hex
            db.execute("INSERT INTO jobs VALUES (?, 'sync-download', 'pending', ?)", (job_id, _dump(payload)))
            db.execute("INSERT INTO sync_assets VALUES (?, ?)", (key, job_id))
            return job_id

    def find_asset_job(self, key: str) -> str | None:
        with self._connect() as db:
            row = db.execute("SELECT job_id FROM sync_assets WHERE key = ?", (key,)).fetchone()
            return row[0] if row else None

    def record_run(self, link: SyncLink, result: SyncResult, started: float) -> SyncResult:
        finished = time.time()
        run = replace(result, run_id=uuid4().hex, started_at=started, finished_at=finished)
        with self._connect(write=True) as db:
            # Un problema de acceso se avisa una vez, hasta que el vínculo vuelva a funcionar.
            last = db.execute("""
                SELECT status FROM sync_runs WHERE link_id = ? AND status NOT IN ('deferred', 'error')
                ORDER BY started_at DESC, rowid DESC LIMIT 1
            """, (run.link_id,)).fetchone()
            names = db.execute("SELECT source, target FROM sync_names WHERE link_id = ?",
                               (run.link_id,)).fetchone() or ("", "")
            reviews = db.execute("SELECT count(*) FROM sync_items WHERE link_id = ? AND state = 'review'",
                                 (run.link_id,)).fetchone()[0]
            run = replace(
                run, reviews=reviews, name=names[0] or link.source.platform, target_name=names[1],
                remote=isinstance(link.target, PlaylistRef),
                alert=run.status is SyncStatus.PERMISSION and (last is None or last[0] != "permission"),
            )
            db.execute("INSERT INTO sync_runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (run.run_id, run.link_id, started, finished, run.status.value, run.reason, _dump(run.counts)))
            if run.changes is not None:
                db.execute("INSERT INTO sync_run_changes VALUES (?, ?)", (run.run_id, _dump(run.changes)))
            current, _ = self._get(db, link.link_id)
            if current.version == link.version:
                current = replace(current, last_checked=finished,
                                  last_success=finished if run.status is SyncStatus.COMPLETE else current.last_success,
                                  next_due=finished + (min(300, current.interval_seconds)
                                                       if run.status is SyncStatus.DEFERRED else current.interval_seconds))
                db.execute("UPDATE sync_links SET payload = ? WHERE id = ?",
                           (self._encode(current), run.link_id))
        return run

    def runs(self, link_id: str | None = None, *, limit: int = 100, offset: int = 0) -> list[SyncResult]:
        with self._connect() as db:
            rows = db.execute("""
                SELECT r.id, r.link_id, r.started_at, r.finished_at, r.status, r.reason, r.counts, c.changes,
                       COALESCE(n.source, ''), COALESCE(n.target, ''), l.payload
                FROM sync_runs r
                LEFT JOIN sync_run_changes c ON c.run_id = r.id
                LEFT JOIN sync_names n ON n.link_id = r.link_id
                LEFT JOIN sync_links l ON l.id = r.link_id
                WHERE (? IS NULL OR r.link_id = ?) ORDER BY r.started_at DESC, r.id LIMIT ? OFFSET ?
            """, (link_id, link_id, max(0, limit), max(0, offset)))
            result = []
            for run_id, link, started, finished, status, reason, counts, changes, source, target, payload in rows:
                saved = self._decode(payload) if payload else None
                if saved:
                    source = source or saved.source.platform
                    target = target or getattr(saved.target, "platform", "")
                result.append(SyncResult(
                    SyncStatus(status), link, json.loads(counts), run_id, reason,
                    started_at=started, finished_at=finished,
                    changes=json.loads(changes) if changes else None, name=source, target_name=target,
                ))
            return result
