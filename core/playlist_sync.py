"""Diferencia por ocurrencia y ejecución incremental de seguimientos."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
from uuid import uuid4

from core.config import SPOTIFY_ADD_CHUNK
from core.jobs import opaque_id
from core.models import Track
from core.music_identity import recording_ref, source_ref
from services.circuit_breaker import RateLimitError

if TYPE_CHECKING:
    from core.sync_store import SyncStore


SYNC_INTERVALS = {"hour": 3600, "six_hours": 21600, "day": 86400}


class SyncStatus(str, Enum):
    COMPLETE = "complete"
    REVIEW = "review"
    DEFERRED = "deferred"
    PERMISSION = "permission"
    ERROR = "error"


class SyncBlocked(Exception):
    def __init__(self, status: SyncStatus, reason: str) -> None:
        self.status = status
        self.reason = reason
        super().__init__(reason)


@dataclass(frozen=True)
class PlaylistRef:
    platform: str
    playlist_id: str
    account_id: str

    def __post_init__(self) -> None:
        if not self.platform.strip() or not opaque_id(self.playlist_id) or not opaque_id(self.account_id):
            raise ValueError("La lista necesita plataforma, cuenta verificada e ID estable")


@dataclass(frozen=True)
class DownloadTarget:
    manifest_id: str
    directory: str
    audio_format: str = "m4a"

    def __post_init__(self) -> None:
        if (
            not opaque_id(self.manifest_id) or not Path(self.directory).is_absolute()
            or self.audio_format not in {"flac", "m4a", "mp3", "opus"}
        ):
            raise ValueError("Destino local, manifiesto o formato inválido")
        object.__setattr__(self, "directory", str(Path(self.directory).resolve()))


@dataclass(frozen=True)
class SyncLink:
    source: PlaylistRef
    target: PlaylistRef | DownloadTarget
    include_existing: bool = False
    interval_seconds: int = SYNC_INTERVALS["hour"]
    link_id: str = ""
    enabled: bool = True
    version: int = 1
    last_checked: float | None = None
    last_success: float | None = None
    next_due: float = 0.0
    while_open: bool = False

    @property
    def schedule(self):
        if self.while_open:
            return next(key for key, seconds in SYNC_INTERVALS.items() if seconds == self.interval_seconds)
        return "startup"

    def __post_init__(self) -> None:
        if not self.link_id:
            object.__setattr__(self, "link_id", uuid4().hex)
        if (
            not opaque_id(self.link_id) or self.version < 1
            or not isinstance(self.interval_seconds, int) or self.interval_seconds < 1
            or not isinstance(self.while_open, bool)
            or (self.while_open and self.interval_seconds not in SYNC_INTERVALS.values())
            or self.source == self.target
        ):
            raise ValueError("Vínculo inválido o circular")


@dataclass(frozen=True)
class SnapshotEntry:
    track: Track
    entry_id: str = ""


@dataclass(frozen=True)
class PlaylistSnapshot:
    account_id: str
    entries: tuple[SnapshotEntry, ...]
    complete: bool = True
    revision: str = ""

    def signature(self) -> tuple[tuple[str, str, str], ...]:
        return tuple((entry.entry_id, source_ref(entry.track), recording_ref(entry.track))
                     for entry in self.entries)


@dataclass(frozen=True)
class SyncItem:
    key: str
    position: int
    track: Track
    recording_key: str
    state: str = "pending"
    match_id: str = ""
    reason: str = ""
    job_id: str = ""


@dataclass(frozen=True)
class SyncResult:
    status: SyncStatus
    link_id: str
    counts: dict[str, int]
    run_id: str = ""
    reason: str = ""
    preview: tuple[SyncItem, ...] = ()
    started_at: float = 0.0
    finished_at: float = 0.0
    downloaded: int = 0


OPEN_STATES = frozenset({"pending", "review", "retry", "sending", "uncertain"})


def occurrences(snapshot: PlaylistSnapshot) -> list[SyncItem]:
    """Conserva las repeticiones dentro de cada identidad, aunque cambie el orden."""
    if not snapshot.complete:
        raise SyncBlocked(SyncStatus.DEFERRED, "incomplete_source")
    seen: Counter[str] = Counter()
    native = Counter(entry.entry_id for entry in snapshot.entries if entry.entry_id)
    items: list[SyncItem] = []
    for position, entry in enumerate(snapshot.entries):
        track = entry.track
        track_key = source_ref(track)
        seen[track_key] += 1
        if opaque_id(entry.entry_id) and native[entry.entry_id] == 1:
            key = f"entry:{entry.entry_id}:{track_key}"
        else:
            key = f"{track_key}:{seen[track_key]}"
        items.append(SyncItem(key, position, track, recording_ref(track)))
    return items


class SourceAdapter(Protocol):
    async def snapshot(self, ref: PlaylistRef) -> PlaylistSnapshot: ...


class RemoteAdapter(Protocol):
    async def validate(self, ref: PlaylistRef) -> None: ...
    async def target_ids(self, ref: PlaylistRef) -> tuple[str, ...]: ...
    async def resolve(self, track: Track, platform: str) -> str | None: ...
    async def append(self, ref: PlaylistRef, ids: list[str]) -> None: ...


@dataclass(frozen=True)
class DownloadOutcome:
    state: str
    reason: str = ""
    job_id: str = ""


class DownloadAdapter(Protocol):
    async def validate(self, target: DownloadTarget) -> None: ...
    async def download(self, link: SyncLink, item: SyncItem) -> DownloadOutcome: ...


class PlaylistSync:
    def __init__(self, store: SyncStore, source: SourceAdapter, *, remote: RemoteAdapter | None = None,
                 downloads: DownloadAdapter | None = None) -> None:
        self.store = store
        self.source = source
        self.remote = remote
        self.downloads = downloads
        self.schedule_changed = asyncio.Event()
        self.active_runs: set[asyncio.Future] = set()

    async def _snapshot(self, ref: PlaylistRef) -> PlaylistSnapshot:
        first = await self.source.snapshot(ref)
        if first.account_id != ref.account_id:
            raise SyncBlocked(SyncStatus.PERMISSION, "source_account_changed")
        if not first.complete:
            raise SyncBlocked(SyncStatus.DEFERRED, "incomplete_source")
        if first.revision:
            return first
        second = await self.source.snapshot(ref)
        if second.account_id != ref.account_id:
            raise SyncBlocked(SyncStatus.PERMISSION, "source_account_changed")
        if not second.complete or first.signature() != second.signature():
            raise SyncBlocked(SyncStatus.DEFERRED, "unstable_source")
        return second

    async def capture_baseline(self, ref: PlaylistRef) -> list[SyncItem]:
        return occurrences(await self._snapshot(ref))

    async def scheduled_links(self, *, while_open: bool = False, force: bool = False) -> list[SyncLink]:
        links = await asyncio.to_thread(self.store.links)
        now = time.time()
        return [link for link in links if link.enabled and (force or link.next_due <= now)
                and (not while_open or link.while_open)]

    async def run_due(self, *, dry_run: bool = False, while_open: bool = False,
                      force: bool = False) -> list[SyncResult]:
        links = await self.scheduled_links(while_open=while_open, force=force)
        observations: dict[PlaylistRef, PlaylistSnapshot] = {}
        results = []
        for link in links:
            results.append(await self.run_once(link.link_id, dry_run=dry_run, _observations=observations))
        return results

    async def run_once(self, link_id: str, *, dry_run: bool = False,
                       _observations: dict[PlaylistRef, PlaylistSnapshot] | None = None) -> SyncResult:
        finished = asyncio.get_running_loop().create_future()
        self.active_runs.add(finished)
        try:
            return await self._run_once(link_id, dry_run, _observations)
        finally:
            self.active_runs.discard(finished)
            finished.set_result(None)

    async def _run_once(self, link_id, dry_run, _observations):
        started = time.time()
        link = None
        result = SyncResult(SyncStatus.DEFERRED, link_id, {}, reason="sync_busy")
        with self.store.journal.claim("playlist-sync") as claimed:
            if not claimed:
                return result
            try:
                link = await asyncio.to_thread(self.store.get, link_id)
                if not link.enabled:
                    return SyncResult(SyncStatus.DEFERRED, link_id, {}, reason="paused")
                remote = isinstance(link.target, PlaylistRef)
                if remote:
                    if self.remote is None:
                        raise SyncBlocked(SyncStatus.ERROR, "remote_unavailable")
                    await self.remote.validate(link.target)
                elif self.downloads is None:
                    raise SyncBlocked(SyncStatus.ERROR, "downloads_unavailable")
                else:
                    await self.downloads.validate(link.target)
                snapshot = _observations.get(link.source) if _observations is not None else None
                if snapshot is None:
                    snapshot = await self._snapshot(link.source)
                    if _observations is not None:
                        _observations[link.source] = snapshot
                current = occurrences(snapshot)
                if dry_run:
                    preview = await asyncio.to_thread(self.store.preview, link, current)
                    return SyncResult(SyncStatus.COMPLETE, link_id, dict(Counter(i.state for i in preview)),
                                      preview=tuple(preview), started_at=started, finished_at=time.time())
                await asyncio.to_thread(self.store.observe, link, current)
                keys = {item.key for item in current}
                downloaded = 0
                if remote:
                    await self._apply_remote(link, snapshot, keys)
                else:
                    if _observations is not None:
                        await self._require_source(link, snapshot)
                    downloaded = await self._apply_downloads(link, keys)
                counts = await asyncio.to_thread(self.store.counts, link_id)
                if counts.get("review") or counts.get("uncertain") or counts.get("sending"):
                    status = SyncStatus.REVIEW
                elif counts.get("retry") or counts.get("pending"):
                    status = SyncStatus.DEFERRED
                else:
                    status = SyncStatus.COMPLETE
                result = SyncResult(status, link_id, counts, downloaded=downloaded)
            except SyncBlocked as exc:
                result = SyncResult(exc.status, link_id, {}, reason=exc.reason)
            except PermissionError:
                result = SyncResult(SyncStatus.PERMISSION, link_id, {}, reason="permission")
            except (OSError, TimeoutError, RateLimitError):
                result = SyncResult(SyncStatus.DEFERRED, link_id, {}, reason="io")
            except Exception:
                result = SyncResult(SyncStatus.ERROR, link_id, {}, reason="provider_or_storage")
            if link is not None and not dry_run:
                return await asyncio.to_thread(self.store.record_run, link, result, started)
            return result

    async def _require_source(self, link: SyncLink, planned: PlaylistSnapshot) -> None:
        current = await self.source.snapshot(link.source)
        if current.account_id != link.source.account_id:
            raise SyncBlocked(SyncStatus.PERMISSION, "source_account_changed")
        if not current.complete or current.signature() != planned.signature():
            raise SyncBlocked(SyncStatus.DEFERRED, "source_changed_before_write")

    async def _apply_remote(self, link: SyncLink, snapshot: PlaylistSnapshot, keys: set[str]) -> None:
        remote = self.remote
        assert remote is not None and isinstance(link.target, PlaylistRef)
        items = await asyncio.to_thread(self.store.items, link.link_id)
        open_items = [item for item in items if item.state in OPEN_STATES]
        if not open_items:
            return
        with self.store.journal.claim("transfer") as claimed:
            if not claimed:
                raise SyncBlocked(SyncStatus.DEFERRED, "transfer_busy")
            previous = await remote.target_ids(link.target)
            existing = set(previous)
            known_recordings = {item.recording_key for item in items if item.state in ("confirmed", "present")}
            for item in open_items:
                if item.state in ("sending", "uncertain"):
                    state = "confirmed" if item.match_id in existing else "uncertain"
                    await asyncio.to_thread(self.store.set_item, link, item, state,
                                            match_id=item.match_id, reason="" if state == "confirmed" else "unconfirmed")
                    if state == "confirmed":
                        known_recordings.add(item.recording_key)
            proposals: list[tuple[SyncItem, str]] = []
            reserved_ids = set()
            for item in open_items:
                if item.state not in ("pending", "retry") or item.key not in keys:
                    continue
                if item.recording_key in known_recordings:
                    await asyncio.to_thread(self.store.set_item, link, item, "skipped",
                                            reason="recording_already_observed")
                    continue
                match_id = item.match_id or await remote.resolve(item.track, link.target.platform)
                if not match_id or not opaque_id(match_id):
                    await asyncio.to_thread(self.store.set_item, link, item, "review", reason="match_required")
                elif match_id in existing:
                    await asyncio.to_thread(self.store.set_item, link, item, "present", match_id=match_id)
                    known_recordings.add(item.recording_key)
                elif match_id in reserved_ids:
                    await asyncio.to_thread(self.store.set_item, link, item, "review", reason="ambiguous_duplicate")
                else:
                    proposals.append((item, match_id))
                    reserved_ids.add(match_id)
                    known_recordings.add(item.recording_key)
            for offset in range(0, len(proposals), SPOTIFY_ADD_CHUNK):
                await self._require_source(link, snapshot)
                batch = proposals[offset:offset + SPOTIFY_ADD_CHUNK]
                before = await remote.target_ids(link.target)
                if before != previous:
                    raise SyncBlocked(SyncStatus.DEFERRED, "target_changed_before_write")
                ids = [match_id for _, match_id in batch]
                with self.store.effect(link):
                    await asyncio.to_thread(self.store.mark_sending, link, batch)
                    try:
                        await remote.append(link.target, ids)
                    except SyncBlocked as exc:
                        # La verificación de cuenta del adaptador ocurre antes de invocar POST.
                        if exc.status is SyncStatus.PERMISSION:
                            for item, match_id in batch:
                                await asyncio.to_thread(self.store.set_item, link, item, "retry", match_id=match_id)
                        raise
                    except Exception:
                        # La conexión pudo perderse después de aceptar el lote.
                        pass
                previous = await remote.target_ids(link.target)
                for delay in (0.15, 0.45):
                    if set(ids).issubset(previous):
                        break
                    await asyncio.sleep(delay)
                    previous = await remote.target_ids(link.target)
                existing = set(previous)
                for item, match_id in batch:
                    state = "confirmed" if match_id in existing else "uncertain"
                    await asyncio.to_thread(self.store.set_item, link, item, state,
                                            match_id=match_id, reason="" if state == "confirmed" else "unconfirmed")
                if not all(match_id in existing for match_id in ids):
                    break
                new_ids = set(ids)
                if (
                    Counter(previous) != Counter(before) + Counter(ids)
                    or tuple(tid for tid in previous if tid not in new_ids) != tuple(before)
                ):
                    raise SyncBlocked(SyncStatus.REVIEW, "target_edited_after_write")

    async def _apply_downloads(self, link: SyncLink, keys: set[str]) -> int:
        completed = 0
        downloads = self.downloads
        assert downloads is not None and isinstance(link.target, DownloadTarget)
        items = await asyncio.to_thread(self.store.items, link.link_id)
        confirmed = {i.recording_key for i in items if i.state in ("confirmed", "present")}
        for item in items:
            if item.key not in keys or item.state not in ("pending", "retry"):
                continue
            if item.recording_key in confirmed:
                await asyncio.to_thread(self.store.set_item, link, item, "skipped",
                                        reason="recording_already_observed")
                continue
            await asyncio.to_thread(self.store.require_current, link)
            result = await downloads.download(link, item)
            await asyncio.to_thread(self.store.set_item, link, item, result.state,
                                    match_id=item.match_id, reason=result.reason, job_id=result.job_id)
            if result.state in ("confirmed", "present"):
                confirmed.add(item.recording_key)
            completed += int(result.state == "confirmed")
            if result.state == "retry":
                break
        return completed
