"""Punto de entrada para las consultas de música. Ejecutar las lecturas en un worker."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from pathlib import Path

from core.activity import activity_page
from core.jobs import JobJournal
from core.listening import ListenEvent, utc_datetime
from core.statistics import Collection, inventory, listening_statistics
from core.sync_store import SyncStore
from engine.local_manifests import list_local_manifests, track_from_manifest_dict
from services import authentication, favorites_store, settings_store
from services.flow import FlowService
from services.listening_recorder import ListeningRecorder
from services.listening_store import ListeningStore
from services.play_history import PlayHistory
from services.scrobbling import ScrobbleOutbox


def library_collections(*, snapshots=None, verified_details=None):
    """Solo listas vigentes. El caché legado sin identidad de dueño no acredita canciones."""
    from core.library_store import load_library
    from services.library_state import LibraryState
    from services.local_index import shared_index

    groups = []
    snapshots = load_library() if snapshots is None else snapshots
    details = verified_details or {}
    for platform, snapshot in snapshots.items():
        for summary in snapshot.items:
            rows = details.get((platform, summary.id))
            groups.append(Collection(platform, summary.id, summary.track_count,
                                     None if rows is None else tuple(rows)))
    for item in list_local_manifests():
        groups.append(Collection("manifest", item.manifest_id or item.path, len(item.tracks), tuple(item.tracks)))

    library = LibraryState()
    folders = library.local_folder_summaries() + library.downloaded_playlist_summaries()
    index = shared_index()
    by_folder = defaultdict(list)
    roots = {Path(f.id).resolve() for f in folders}
    files = set()
    for path in index.snapshot_files() if roots else ():
        try:
            resolved = Path(path).resolve()
            if resolved.parent not in roots or resolved in files:
                continue
            meta = index.metadata_for(path)
            if not meta:
                continue
            track = track_from_manifest_dict({**meta, "source_path": str(resolved)}, "local")
        except (OSError, ValueError, TypeError, RuntimeError):
            continue
        files.add(resolved)
        by_folder[resolved.parent].append(track)
    for summary in folders:
        root = Path(summary.id).resolve()
        tracks = tuple(by_folder[root])
        groups.append(Collection("local", str(root), summary.track_count,
                                 tracks if tracks or not summary.track_count else None))
    return groups, files


class MusicInsights:
    def __init__(self, journal: JobJournal, *, session_details=dict):
        self._session_details = session_details
        self.journal = journal
        self.history = PlayHistory(authentication.PLAY_HISTORY_JSONL)
        self.recorder = ListeningRecorder(self.history)
        self.imports = ListeningStore(authentication.LISTENING_DB)
        self.flow = FlowService(authentication.FLOW_FEEDBACK_JSON)

    def _enqueue(self, event: ListenEvent):
        if self.imports.path.exists() and settings_store.get_record_listening():
            ScrobbleOutbox(self.imports).enqueue_enabled(event)

    def start(self):
        if settings_store.get_record_listening():
            self.recorder.enable(on_append=self._enqueue)

    def set_recording(self, enabled: bool):
        if enabled is True:
            settings_store.set_record_listening(True)
            self.start()
        else:
            try:
                settings_store.set_record_listening(False)
                if self.imports.path.exists():
                    ScrobbleOutbox(self.imports).revoke_all()
            finally:
                self.recorder.disable()

    def delete_local_listens(self, *, start=None, end=None, all_history=False):
        """Elimina datos locales y envíos pendientes, sin tocar importaciones ni recibos."""
        start = utc_datetime(start) if start is not None else None
        end = utc_datetime(end) if end is not None else None
        if (all_history is True) != (start is None and end is None) or (start and end and start >= end):
            raise ValueError("Especifica un intervalo válido o confirma el borrado total")

        def matches(event):
            return self.history.in_range(event, start, end)

        def erase():
            if self.imports.path.exists():
                ScrobbleOutbox(self.imports).delete_range(start, end)
            if all_history is True:
                self.history.purge()
            else:
                self.history.delete_range(start, end)

        self.recorder.erase(matches, erase)

    def activity(self, *, kind=None, limit=50, offset=0):
        runs = SyncStore(self.journal).runs(limit=offset + limit) if kind in (None, "sync") else ()
        return activity_page(self.journal, authentication.TRANSFER_HISTORY_JSONL, runs=runs,
                             kind=kind, limit=limit, offset=offset)

    def library(self, **sources):
        if "verified_details" not in sources:
            sources["verified_details"] = self._session_details()
        groups, files = library_collections(**sources)
        return inventory(groups, physical_files=files)

    def _events(self, purpose: str, source: tuple[str, str] | None = None):
        if source is None:
            yield from self.history.read()
        elif self.imports.path.exists():
            yield from self.imports.iter_events(purpose=purpose, source_id=source[0], account_ref=source[1])

    def listening(self, *, source=None, start=None, end=None, zone=None):
        return listening_statistics(self._events("stats", source), start=start, end=end, zone=zone)

    def listening_page(self, *, source=None, limit=50, offset=0):
        if limit < 1 or offset < 0:
            raise ValueError("Página inválida")
        events = self._events("stats", source)
        return sorted(events, key=lambda e: e.started_at_utc if isinstance(e, ListenEvent)
                      else e.happened_at_utc, reverse=True)[offset:offset + limit]

    def catalog(self, candidates=None, *, seeds=(), external_source=None,
                use_local=True, now: datetime | None = None, **features):
        """Un único historial externo elegido para cubrir el período previo al registro local."""
        favorites = [track_from_manifest_dict(item) for item in favorites_store.list_favorite_tracks()]
        if candidates is None:
            groups, _ = library_collections(verified_details=self._session_details())
            candidates = [track for group in groups for track in (group.tracks or ())]
            candidates.extend(favorites)
        rows = []
        first = None
        if use_local:
            for event in self._events("flow"):
                first = min(first, event.started_at_utc) if first else event.started_at_utc
                rows.append({**event.to_dict(), "counted": event.counted, "source": "local"})
        if external_source is not None and self.imports.path.exists():
            for event_id, event in self.imports.iter_identified(
                purpose="flow", source_id=external_source[0], account_ref=external_source[1]
            ):
                if first is None or event.happened_at_utc < first:
                    rows.append({**event.to_dict(), "event_id": event_id})
        return self.flow.catalog(candidates, favorites=favorites, seeds=seeds, listens=rows,
                                 now=now, **features)
