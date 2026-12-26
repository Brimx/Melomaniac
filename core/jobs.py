"""Diario SQLite para trabajos interrumpibles."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from core.models import Track


def opaque_id(value: str) -> str:
    """Solo admite identificadores, sin URLs ni parámetros de sesión."""
    value = str(value or "")
    return value if re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) else ""


def track_snapshot(track: Track) -> dict:
    return {
        "id": opaque_id(track.id), "name": track.name, "artist": track.artist,
        "album": track.album, "duration": track.duration, "img_url": "",
        "platform": track.platform, "duration_ms": track.duration_ms,
        "is_explicit": track.is_explicit, "isrc": opaque_id(track.isrc),
        "genre": track.genre, "album_artist": track.album_artist,
        "track_number": track.track_number, "release_date": track.release_date,
    }


def _is_corrupt_sqlite_error(exc: BaseException) -> bool:
    """True solo cuando SQLite reporta corrupción real, no bloqueos ni disco lleno."""
    if not isinstance(exc, sqlite3.DatabaseError):
        return False
    msg = str(exc).lower()
    return "file is not a database" in msg or "malformed" in msg


class JobJournal:
    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _quarantine_corrupt_db(self) -> None:
        stamp = int(time.time())
        backup = self.path.with_name(f"{self.path.name}.corrupt.{stamp}")
        if backup.exists():
            backup = self.path.with_name(f"{self.path.name}.corrupt.{time.time_ns()}")
        if self.path.exists():
            # Si no se puede respaldar, propagar el error y nunca borrar el original.
            os.replace(self.path, backup)
        for suffix in ("-wal", "-shm", "-journal"):
            sidecar = Path(f"{self.path}{suffix}")
            try:
                sidecar.unlink(missing_ok=True)
            except OSError:
                pass

    def _open_initialized(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for attempt in range(2):
            db = sqlite3.connect(self.path)
            try:
                with db:
                    db.execute("""
                        CREATE TABLE IF NOT EXISTS jobs (
                            id TEXT PRIMARY KEY,
                            kind TEXT NOT NULL,
                            state TEXT NOT NULL,
                            payload TEXT NOT NULL
                        )
                    """)
                    db.execute("""
                        CREATE TABLE IF NOT EXISTS job_activity (
                            job_id TEXT PRIMARY KEY, operation_id TEXT NOT NULL,
                            started REAL NOT NULL, updated REAL NOT NULL
                        )
                    """)
                return db
            except sqlite3.DatabaseError as exc:
                db.close()
                if attempt == 0 and _is_corrupt_sqlite_error(exc):
                    self._quarantine_corrupt_db()
                    continue
                raise
        raise sqlite3.DatabaseError("No se pudo abrir jobs.sqlite3")

    @contextmanager
    def _connect(self):
        with closing(self._open_initialized()) as db, db:
            yield db

    def create(self, kind: str, payload: dict) -> str:
        return self.create_many(kind, [payload])[0]

    def create_many(self, kind: str, payloads: list[dict]) -> list[str]:
        rows = [(uuid4().hex, kind, json.dumps(payload, ensure_ascii=False))
                for payload in payloads]
        with self._connect() as db:
            db.executemany("INSERT INTO jobs VALUES (?, ?, 'pending', ?)", rows)
            if rows and kind in ("download", "transfer"):
                now = time.time()
                db.executemany("INSERT INTO job_activity VALUES (?, ?, ?, ?)",
                               [(row[0], rows[0][0], now, now) for row in rows])
        return [row[0] for row in rows]

    def get(self, job_id: str) -> tuple[str, dict]:
        with self._connect() as db:
            state, payload = db.execute(
                "SELECT state, payload FROM jobs WHERE id = ?", (job_id,),
            ).fetchone()
        return state, json.loads(payload)

    def update(self, job_id: str, state: str, **fields) -> None:
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            raw, = db.execute(
                "SELECT payload FROM jobs WHERE id = ?", (job_id,),
            ).fetchone()
            payload = json.loads(raw)
            payload.update(fields)
            db.execute("UPDATE jobs SET state = ?, payload = ? WHERE id = ?",
                       (state, json.dumps(payload, ensure_ascii=False), job_id))
            db.execute("UPDATE job_activity SET updated = ? WHERE job_id = ?", (time.time(), job_id))

    def operations(self):
        """El payload se proyecta antes de salir del dominio. Incluye filas previas sin fecha."""
        with self._connect() as db:
            for op, kind, state, start, updated, raw in db.execute("""
                SELECT COALESCE(a.operation_id, j.id), j.kind, j.state, a.started, a.updated, j.payload
                FROM jobs j LEFT JOIN job_activity a ON j.id = a.job_id
                WHERE j.kind IN ('download', 'transfer') ORDER BY j.rowid
            """):
                try:
                    payload = json.loads(raw)
                except (ValueError, TypeError):
                    continue
                if isinstance(payload, dict):
                    yield op, kind, state, start, updated, payload

    def recoverable(self, kind: str) -> list[tuple[str, str, dict]]:
        with self._connect() as db:
            rows = db.execute("""
                SELECT id, state, payload FROM jobs
                WHERE kind = ? AND state IN ('pending', 'running', 'paused',
                    'prepared', 'submitted', 'review')
                ORDER BY rowid
            """, (kind,)).fetchall()
        return [(job_id, state, json.loads(payload)) for job_id, state, payload in rows]

    @contextmanager
    def claim(self, scope: str):
        """Exclusión por proceso, liberada automáticamente al morir su dueño."""
        lock = self.path.with_name(f"{self.path.name}.{scope}.lock")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        acquired = False
        try:
            with lock.open("a+b") as handle:
                handle.seek(0)
                try:
                    if os.name == "nt":
                        import msvcrt
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    yield False
                else:
                    acquired = True
                    try:
                        yield True
                    finally:
                        if os.name == "nt":
                            try:
                                handle.seek(0)
                                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                            except OSError:
                                pass
        finally:
            # Solo los de cada descarga, que son de un uso. Borrar uno compartido
            # («transfer», «app-instance») permitiría dos dueños a la vez en Linux y Android.
            if acquired and re.fullmatch(r"[0-9a-f]{32}", scope):
                try:
                    lock.unlink(missing_ok=True)
                except OSError:
                    pass
