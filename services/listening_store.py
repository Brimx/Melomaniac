"""Almacén SQLite de escuchas importadas y permisos por finalidad."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from contextlib import closing, contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from typing import Iterable, Iterator
from uuid import uuid4

from core.listening import ExternalListen, opaque_ref, utc_datetime

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    source_id TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    generation INTEGER NOT NULL,
    enabled INTEGER NOT NULL,
    allow_stats INTEGER NOT NULL,
    allow_flow INTEGER NOT NULL,
    cursor TEXT,
    PRIMARY KEY (source_id, account_ref)
);
CREATE TABLE IF NOT EXISTS imports (
    batch_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    imported_ts INTEGER NOT NULL,
    FOREIGN KEY (source_id, account_ref) REFERENCES sources(source_id, account_ref)
);
CREATE TABLE IF NOT EXISTS external_events (
    event_id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    happened_ts INTEGER NOT NULL,
    recording_ref TEXT NOT NULL,
    payload TEXT NOT NULL,
    FOREIGN KEY (source_id, account_ref) REFERENCES sources(source_id, account_ref)
);
CREATE INDEX IF NOT EXISTS external_by_source
    ON external_events(source_id, account_ref, happened_ts DESC);
CREATE INDEX IF NOT EXISTS external_by_recording ON external_events(recording_ref, happened_ts DESC);
CREATE TABLE IF NOT EXISTS import_events (
    batch_id TEXT NOT NULL REFERENCES imports(batch_id) ON DELETE CASCADE,
    event_id TEXT NOT NULL REFERENCES external_events(event_id) ON DELETE CASCADE,
    PRIMARY KEY (batch_id, event_id)
);
CREATE INDEX IF NOT EXISTS import_events_reverse ON import_events(event_id, batch_id);
"""
_DELETED_SCHEMA = """
CREATE TABLE IF NOT EXISTS deleted_ranges (
    source_id TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    started_ts REAL NOT NULL,
    ended_ts REAL NOT NULL,
    PRIMARY KEY (source_id, account_ref, started_ts),
    FOREIGN KEY (source_id, account_ref) REFERENCES sources(source_id, account_ref)
);
"""
_USE_COLUMNS = {"history": "enabled", "stats": "allow_stats", "flow": "allow_flow"}
_CURSOR_UNCHECKED = object()


class ImportRevokedError(ValueError):
    """Se desconectó o cambió el permiso antes de aplicar la importación."""


@dataclass(frozen=True)
class ListeningSource:
    source_id: str
    account_ref: str
    generation: int
    enabled: bool
    allow_stats: bool
    allow_flow: bool
    cursor: str | None


@dataclass(frozen=True)
class ImportResult:
    batch_id: str
    seen: int
    added: int
    cursor: str | None


def _fingerprint(row: ExternalListen) -> str:
    if row.source_event_id is not None:
        key = ("native", row.source_event_id)
    else:
        key = ("inferred", row.recording_ref, row.happened_at_utc.isoformat(),
               row.anchor, row.precision, row.played_ms, row.duration_ms)
    return sha256(json.dumps((row.source_id, row.account_ref, key), separators=(",", ":")).encode()).hexdigest()


class ListeningStore:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    @contextmanager
    def _connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA secure_delete = ON")
            version, = db.execute("PRAGMA user_version").fetchone()
            if version == 0:
                db.executescript("BEGIN IMMEDIATE;" + _SCHEMA + _DELETED_SCHEMA + "PRAGMA user_version = 2; COMMIT;")
            elif version == 1:
                db.executescript("BEGIN IMMEDIATE;" + _DELETED_SCHEMA + "PRAGMA user_version = 2; COMMIT;")
            elif version != 2:
                raise ValueError("Esquema de escucha desconocido")
            yield db

    @staticmethod
    def _source_row(db: sqlite3.Connection, source_id: str, account_ref: str) -> ListeningSource | None:
        row = db.execute(
            "SELECT generation, enabled, allow_stats, allow_flow, cursor FROM sources "
            "WHERE source_id = ? AND account_ref = ?", (source_id, account_ref),
        ).fetchone()
        if row is None:
            return None
        generation, enabled, stats, flow, cursor = row
        return ListeningSource(source_id, account_ref, generation, bool(enabled), bool(stats), bool(flow), cursor)

    def get_source(self, source_id: str, account_ref: str) -> ListeningSource | None:
        with self._connect() as db:
            return self._source_row(db, opaque_ref(source_id), opaque_ref(account_ref))

    def count(self, source_id: str, account_ref: str) -> int:
        with self._connect() as db:
            return db.execute(
                "SELECT COUNT(*) FROM external_events WHERE source_id = ? AND account_ref = ?",
                (opaque_ref(source_id), opaque_ref(account_ref)),
            ).fetchone()[0]

    def history_sources(self) -> list[ListeningSource]:
        with self._connect() as db:
            return [ListeningSource(source, account, generation, True, bool(stats), bool(flow), cursor)
                    for source, account, generation, stats, flow, cursor in db.execute(
                        "SELECT source_id, account_ref, generation, allow_stats, allow_flow, cursor "
                        "FROM sources s WHERE enabled = 1 AND EXISTS (SELECT 1 FROM external_events e "
                        "WHERE e.source_id = s.source_id AND e.account_ref = s.account_ref) ORDER BY source_id"
                    )]

    def upsert_source(
        self, source_id: str, account_ref: str, *, allow_stats: bool = False, allow_flow: bool = False,
    ) -> ListeningSource:
        source_id, account_ref = opaque_ref(source_id), opaque_ref(account_ref)
        if source_id == "spotify_api":
            raise ValueError("La API de Spotify no es una fuente de importación de escucha")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._upsert_source(db, source_id, account_ref, allow_stats, allow_flow)

    def _upsert_source(self, db, source_id, account_ref, allow_stats, allow_flow):
        row = self._source_row(db, source_id, account_ref)
        if row and row.enabled and row.allow_stats == allow_stats and row.allow_flow == allow_flow:
            return row
        generation = row.generation + 1 if row else 1
        cursor = row.cursor if row else None
        db.execute(
            "INSERT INTO sources VALUES (?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT(source_id, account_ref) DO UPDATE SET generation = excluded.generation, "
            "enabled = 1, allow_stats = excluded.allow_stats, allow_flow = excluded.allow_flow",
            (source_id, account_ref, generation, bool(allow_stats), bool(allow_flow), cursor),
        )
        return ListeningSource(source_id, account_ref, generation, True, allow_stats, allow_flow, cursor)

    def disconnect(self, source_id: str, account_ref: str, *, keep_data: bool = True) -> None:
        """Retira la fuente de Flow. keep_data conserva los eventos y el permiso de estadísticas."""
        key = opaque_ref(source_id), opaque_ref(account_ref)
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if keep_data:
                db.execute(
                    "UPDATE sources SET enabled = 0, allow_flow = 0, generation = generation + 1 "
                    "WHERE source_id = ? AND account_ref = ?", key,
                )
            else:
                db.execute(
                    "UPDATE sources SET enabled = 0, generation = generation + 1, "
                    "allow_stats = 0, allow_flow = 0, cursor = NULL WHERE source_id = ? AND account_ref = ?", key,
                )
                db.execute("DELETE FROM imports WHERE source_id = ? AND account_ref = ?", key)
                db.execute("DELETE FROM external_events WHERE source_id = ? AND account_ref = ?", key)
                db.execute("DELETE FROM deleted_ranges WHERE source_id = ? AND account_ref = ?", key)

    def import_events(
        self, source_id: str, account_ref: str, rows: Iterable[ExternalListen], *, cursor: str | None = None,
        expected_generation: int | None = None, expected_cursor: str | None | object = _CURSOR_UNCHECKED,
        allow_deleted_range: bool = False, manual_stats: bool | None = None,
    ) -> ImportResult:
        key = opaque_ref(source_id), opaque_ref(account_ref)
        if cursor is not None:
            opaque_ref(cursor)
            if expected_generation is None:
                raise ValueError("Se requiere la generación anterior a la consulta")
        batch = uuid4().hex
        ordinals: Counter = Counter()
        seen = added = 0
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            source = self._source_row(db, *key)
            if manual_stats is not None and source_id != "spotify_api" and cursor is None:
                source = self._upsert_source(db, *key, manual_stats, False)
            if not source or not source.enabled or (
                expected_generation is not None and expected_generation != source.generation
            ) or (expected_cursor is not _CURSOR_UNCHECKED and expected_cursor != source.cursor):
                raise ImportRevokedError("La fuente de escucha ya no admite este lote")
            db.execute("INSERT INTO imports VALUES (?, ?, ?, ?)",
                       (batch, *key, int(datetime.now(timezone.utc).timestamp())))
            blocked = [] if allow_deleted_range else db.execute(
                "SELECT started_ts, ended_ts FROM deleted_ranges WHERE source_id = ? AND account_ref = ?", key,
            ).fetchall()
            for row in rows:
                if not isinstance(row, ExternalListen) or (row.source_id, row.account_ref) != key:
                    raise ValueError("El lote contiene escuchas de otra cuenta o fuente")
                seen += 1
                timestamp = int(row.happened_at_utc.timestamp())
                if any(lo <= timestamp < hi for lo, hi in blocked):
                    continue
                fingerprint = _fingerprint(row)
                ordinal = 0 if row.source_event_id else ordinals[fingerprint]
                ordinals[fingerprint] += 1
                event_id = f"{fingerprint}:{ordinal}"
                result = db.execute(
                    "INSERT INTO external_events VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(event_id) DO NOTHING",
                    (event_id, *key, timestamp, row.recording_ref,
                     json.dumps(row.to_dict(), ensure_ascii=False, separators=(",", ":"))),
                )
                added += result.rowcount
                db.execute("INSERT OR IGNORE INTO import_events VALUES (?, ?)", (batch, event_id))
            if cursor is not None:
                db.execute("UPDATE sources SET cursor = ? WHERE source_id = ? AND account_ref = ?", (cursor, *key))
        return ImportResult(batch, seen, added, cursor)

    def delete_range(self, source_id: str, account_ref: str, start: datetime, end: datetime) -> int:
        """Borra eventos y bloquea su reimportación automática en el intervalo."""
        key = opaque_ref(source_id), opaque_ref(account_ref)
        lo, hi = utc_datetime(start).timestamp(), utc_datetime(end).timestamp()
        if lo >= hi:
            raise ValueError("Intervalo de borrado inválido")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if self._source_row(db, *key) is None:
                return 0
            touching = db.execute(
                "SELECT MIN(started_ts), MAX(ended_ts) FROM deleted_ranges WHERE source_id = ? "
                "AND account_ref = ? AND started_ts <= ? AND ended_ts >= ?",
                (*key, hi, lo),
            ).fetchone()
            db.execute(
                "DELETE FROM deleted_ranges WHERE source_id = ? AND account_ref = ? "
                "AND started_ts <= ? AND ended_ts >= ?", (*key, hi, lo),
            )
            if touching[0] is not None:
                lo, hi = min(lo, touching[0]), max(hi, touching[1])
            db.execute("INSERT INTO deleted_ranges VALUES (?, ?, ?, ?)", (*key, lo, hi))
            db.execute("UPDATE sources SET generation = generation + 1 WHERE source_id = ? AND account_ref = ?", key)
            return db.execute(
                "DELETE FROM external_events WHERE source_id = ? AND account_ref = ? "
                "AND happened_ts >= ? AND happened_ts < ?", (*key, lo, hi),
            ).rowcount

    def delete_batch(self, batch_id: str) -> int:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                "DELETE FROM external_events WHERE event_id IN (SELECT event_id FROM import_events WHERE batch_id = ?) "
                "AND NOT EXISTS (SELECT 1 FROM import_events WHERE event_id = external_events.event_id AND batch_id != ?)",
                (batch_id, batch_id),
            )
            return db.execute("DELETE FROM imports WHERE batch_id = ?", (batch_id,)).rowcount

    def iter_events(self, **filters) -> Iterator[ExternalListen]:
        for _, event in self.iter_identified(**filters):
            yield event

    def iter_identified(
        self, *, purpose: str = "stats", from_ts: int | datetime | None = None,
        to_ts: int | datetime | None = None, source_id: str | None = None, account_ref: str | None = None,
        limit: int = -1, offset: int = 0,
    ) -> Iterator[tuple[str, ExternalListen]]:
        column = _USE_COLUMNS.get(purpose)
        if column is None:
            raise ValueError("Finalidad de escucha desconocida")
        filters = [f"s.{column} = 1"]
        params: list = []
        for condition, value in (
            ("e.happened_ts >= ?", from_ts), ("e.happened_ts < ?", to_ts),
            ("s.source_id = ?", source_id), ("s.account_ref = ?", account_ref),
        ):
            if value is not None:
                filters.append(condition)
                params.append(int(utc_datetime(value).timestamp()) if isinstance(value, datetime) else value)
        with self._connect() as db:
            query = ("SELECT e.event_id, e.payload FROM external_events e JOIN sources s USING(source_id, account_ref) "
                     f"WHERE {' AND '.join(filters)} ORDER BY e.happened_ts DESC, e.event_id LIMIT ? OFFSET ?")
            for event_id, payload in db.execute(query, (*params, limit, offset)):
                yield event_id, ExternalListen.from_dict(json.loads(payload))
