"""Cola persistente de publicación voluntaria de escuchas locales."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from core.jobs import JobJournal
from core.listening import ListenEvent, opaque_ref, utc_datetime
from core.music_identity import canonical
from services.listening_network import LastFMClient, ListenBrainzClient, ListeningNetworkError
from services.listening_store import ListeningStore

_SCHEMA = """
CREATE TABLE IF NOT EXISTS scrobble_permissions (
    provider TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    activated REAL NOT NULL,
    generation INTEGER NOT NULL,
    PRIMARY KEY (provider, account_ref)
);
CREATE TABLE IF NOT EXISTS scrobble_outbox (
    provider TEXT NOT NULL,
    account_ref TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    state TEXT NOT NULL,
    event TEXT,
    ready_at INTEGER NOT NULL,
    generation INTEGER NOT NULL,
    PRIMARY KEY (provider, account_ref, attempt_id)
);
CREATE INDEX IF NOT EXISTS scrobble_work ON scrobble_outbox(provider, account_ref, state, ready_at);
"""


@dataclass(frozen=True)
class ScrobbleResult:
    attempt_id: str
    state: str


class ScrobbleOutbox:
    def __init__(self, store: ListeningStore, *, clock: Callable[[], float] = time.time) -> None:
        self.store = store
        self._clock = clock
        self._lock = JobJournal(store.path)
        with self.store._connect() as db:
            db.executescript(_SCHEMA)

    @staticmethod
    def _key(provider: str, account_ref: str) -> tuple[str, str]:
        if provider not in ("lastfm", "listenbrainz"):
            raise ValueError("Destino de scrobbling desconocido")
        return provider, opaque_ref(account_ref)

    @staticmethod
    def _permission(db, key: tuple[str, str]) -> tuple[int, float, int] | None:
        return db.execute(
            "SELECT enabled, activated, generation FROM scrobble_permissions "
            "WHERE provider = ? AND account_ref = ?", key,
        ).fetchone()

    def set_enabled(self, provider: str, account_ref: str, enabled: bool) -> None:
        key = self._key(provider, account_ref)
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = self._permission(db, key)
            if current is not None and bool(current[0]) == enabled:
                return
            db.execute(
                "INSERT INTO scrobble_permissions VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(provider, account_ref) DO UPDATE SET enabled = excluded.enabled, "
                "activated = excluded.activated, generation = excluded.generation",
                (*key, enabled, self._clock(), current[2] + 1 if current else 1),
            )
            if not enabled:
                self._cancel_pending(db, key)

    @staticmethod
    def _cancel_pending(db, key: tuple[str, str] | None = None) -> None:
        scope = " AND provider = ? AND account_ref = ?" if key else ""
        db.execute(
            "UPDATE scrobble_outbox SET state = CASE WHEN state IN ('sending','uncertain') "
            "THEN 'uncertain' ELSE 'cancelled' END, event = NULL WHERE event IS NOT NULL" + scope, key or (),
        )

    def revoke_all(self) -> None:
        """Revoca las autorizaciones locales y elimina contenido de los envíos pendientes."""
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE scrobble_permissions SET enabled = 0, generation = generation + 1 WHERE enabled = 1")
            self._cancel_pending(db)

    def delete_range(self, start: datetime | None, end: datetime | None) -> int:
        """Retira el contenido pendiente de publicación. Conserva recibos mínimos."""
        start = utc_datetime(start) if start is not None else None
        end = utc_datetime(end) if end is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("Intervalo de borrado inválido")
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                "SELECT provider, account_ref, attempt_id, event FROM scrobble_outbox WHERE event IS NOT NULL"
            )
            selected = []
            for provider, account_ref, attempt_id, raw in pending:
                timestamp = ListenEvent.from_dict(json.loads(raw)).started_at_utc
                if (start is None or start <= timestamp) and (end is None or timestamp < end):
                    selected.append((provider, account_ref, attempt_id))
            db.executemany(
                "UPDATE scrobble_outbox SET state = CASE WHEN state IN ('sending','uncertain') "
                "THEN 'uncertain' ELSE 'cancelled' END, event = NULL "
                "WHERE provider = ? AND account_ref = ? AND attempt_id = ?", selected,
            )
            return len(selected)

    @staticmethod
    def _enqueue(db, key: tuple[str, str], event: ListenEvent, activated: float, generation: int) -> bool:
        provider, _ = key
        duration = event.duration_ms
        min_duration = LastFMClient.min_duration_ms if provider == "lastfm" else ListenBrainzClient.min_duration_ms
        if (
            duration is None or duration < min_duration or not event.title or not event.artist
            or min(event.played_ms, event.covered_ms) * 2 < min(duration, 480_000)
            or event.started_at_utc.timestamp() < activated
        ):
            return False
        result = db.execute(
            "INSERT OR IGNORE INTO scrobble_outbox VALUES (?, ?, ?, 'pending', ?, 0, ?)",
            (*key, event.attempt_id, json.dumps(event.to_dict(), ensure_ascii=False), generation),
        )
        return result.rowcount == 1

    def enqueue(self, provider: str, account_ref: str, event: ListenEvent) -> bool:
        """Admite escuchas locales elegibles iniciadas después de activar este destino."""
        key = self._key(provider, account_ref)
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            allowed = self._permission(db, key)
            return bool(allowed and allowed[0] and self._enqueue(db, key, event, allowed[1], allowed[2]))

    def enqueue_enabled(self, event: ListenEvent) -> int:
        """Encola solo en los destinos previamente activados por el usuario."""
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT provider, account_ref, activated, generation FROM scrobble_permissions WHERE enabled = 1",
            ).fetchall()
            return sum(
                self._enqueue(db, (provider, account_ref), event, activated, generation)
                for provider, account_ref, activated, generation in rows
            )

    def is_enabled(self, provider: str, account_ref: str) -> bool:
        with self.store._connect() as db:
            row = self._permission(db, self._key(provider, account_ref))
            return bool(row and row[0])

    def next_ready(self, provider: str, account_ref: str) -> int | None:
        """Instante del próximo envío reintentable. Un token rechazado no programa reintentos."""
        with self.store._connect() as db:
            return db.execute(
                "SELECT MIN(ready_at) FROM scrobble_outbox WHERE provider = ? AND account_ref = ? "
                "AND event IS NOT NULL AND state IN ('pending','waiting','sending','uncertain')",
                self._key(provider, account_ref),
            ).fetchone()[0]

    def state(self, provider: str, account_ref: str, attempt_id: str) -> str | None:
        with self.store._connect() as db:
            row = db.execute(
                "SELECT state FROM scrobble_outbox WHERE provider = ? AND account_ref = ? AND attempt_id = ?",
                (*self._key(provider, account_ref), opaque_ref(attempt_id)),
            ).fetchone()
            return row[0] if row else None

    def drain(
        self, client: LastFMClient | ListenBrainzClient, *, recording_allowed: Callable[[], bool],
        limit: int = 25,
    ) -> list[ScrobbleResult]:
        """Ejecuta envíos autorizados. El llamador aporta el estado de privacidad vigente."""
        if not 1 <= limit <= 100:
            raise ValueError("Límite de publicaciones inválido")
        key = self._key(client.source_id, client.account_ref)
        result = []
        with self._lock.claim("scrobble") as acquired:
            if not acquired or not recording_allowed():
                return result
            with self.store._connect() as db:
                permission = self._permission(db, key)
                if not permission or not permission[0]:
                    return result
                version = permission[2]
                db.execute(
                    "UPDATE scrobble_outbox SET state = 'uncertain' "
                    "WHERE provider = ? AND account_ref = ? AND state = 'sending'", key,
                )
                rows = db.execute(
                    "SELECT attempt_id, state, event FROM scrobble_outbox WHERE provider = ? "
                    "AND account_ref = ? AND generation = ? AND event IS NOT NULL "
                    "AND state IN ('pending','waiting','session','uncertain') AND ready_at <= ? "
                    "ORDER BY ready_at, rowid LIMIT ?",
                    (*key, version, int(self._clock()), limit),
                ).fetchall()
            if not rows:
                return result
            try:
                client.verify()
            except ListeningNetworkError as exc:
                self._defer(key, version, exc.state)
                return result
            for attempt_id, state, raw in rows:
                if not recording_allowed():
                    break
                event = ListenEvent.from_dict(json.loads(raw))
                if not self._claim(key, version, attempt_id, state):
                    break
                outcome = self._publish(client, event, state)
                self._finish(key, version, attempt_id, outcome)
                result.append(ScrobbleResult(attempt_id, outcome))
                if outcome in ("session", "waiting"):
                    self._defer(key, version, outcome)
                    break
        return result

    def _claim(self, key, version, attempt_id, state) -> bool:
        with self.store._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            allowed = self._permission(db, key)
            if not allowed or not allowed[0] or allowed[2] != version:
                return False
            if state == "uncertain":
                return db.execute(
                    "SELECT 1 FROM scrobble_outbox WHERE provider = ? AND account_ref = ? AND attempt_id = ? "
                    "AND generation = ? AND event IS NOT NULL AND state = 'uncertain'",
                    (*key, attempt_id, version),
                ).fetchone() is not None
            return db.execute(
                "UPDATE scrobble_outbox SET state = 'sending' WHERE provider = ? AND account_ref = ? "
                "AND attempt_id = ? AND generation = ? AND state = ?",
                (*key, attempt_id, version, state),
            ).rowcount == 1

    @staticmethod
    def _publish(client, event: ListenEvent, state: str) -> str:
        try:
            if state != "uncertain":
                return client.submit(event)
            instant = int(event.started_at_utc.timestamp())
            window = client.window(instant, instant)
            if window.complete and sum(
                canonical(row.title) == canonical(event.title) and canonical(row.artist) == canonical(event.artist)
                for row in window.events
            ) == 1:
                return "observed"
            return "uncertain"
        except ListeningNetworkError as exc:
            return "uncertain" if state == "uncertain" else exc.state

    def _finish(self, key, version, attempt_id, state) -> None:
        terminal = state in ("accepted", "ignored", "observed")
        delay = 0 if terminal else 60
        with self.store._connect() as db:
            db.execute(
                "UPDATE scrobble_outbox SET state = ?, ready_at = ?, "
                "event = CASE WHEN ? THEN NULL ELSE event END WHERE provider = ? AND account_ref = ? "
                "AND attempt_id = ? AND generation = ? AND event IS NOT NULL",
                (state, int(self._clock()) + delay, terminal, *key, attempt_id, version),
            )

    def _defer(self, key, version, state) -> None:
        state = "session" if state == "session" else "waiting"
        with self.store._connect() as db:
            db.execute(
                "UPDATE scrobble_outbox SET ready_at = ?, state = CASE WHEN state = 'uncertain' "
                "THEN state ELSE ? END WHERE provider = ? AND account_ref = ? AND generation = ? "
                "AND state IN ('pending','waiting','session','uncertain')",
                (int(self._clock()) + 60, state, *key, version),
            )
