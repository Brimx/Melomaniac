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
from services.listening_import import PERSONAL_EXPORTS, personal_export_ref, save_personal_export
from services.listening_recorder import ListeningRecorder
from services.listening_store import ListeningStore
from services.listening_sync import ListeningSync
from services.play_history import PlayHistory
from services.scrobbling import ScrobbleOutbox


def library_collections(*, snapshots=None, verified_details=None, for_flow=False,
                        library_tracks=None, playlist_weights=None):
    """Consulta el índice y las copias completas correspondientes a cada cuenta."""
    from core.library_store import load_library
    from services import playlist_cache
    from services.library_state import LibraryState
    from services.local_index import shared_index

    from core.music_identity import recording_ref
    from services.playlist_profile import profile_weight

    groups = []

    def collect(group, summary, *, verified=True):
        if library_tracks is not None:
            library_tracks.extend(group.tracks or ())
        if group.platform == "Spotify" and not for_flow:
            return
        if for_flow:
            weight = profile_weight(summary) if verified else 0
            if not weight:
                return
            if playlist_weights is not None:
                for track in group.tracks or ():
                    ref = recording_ref(track)
                    playlist_weights[ref] = max(playlist_weights.get(ref, 0), weight)
        groups.append(group)

    snapshots = load_library() if snapshots is None else snapshots
    details = verified_details or {}
    for platform, snapshot in snapshots.items():
        if settings_store.is_platform_signed_out(platform):
            continue
        # Estadísticas/inventario mantienen fuera el catálogo remoto de Spotify;
        # Flow lo usa como fuente de perfil para playlists y favoritos.
        if platform == "Spotify" and not for_flow:
            continue
        for summary in snapshot.items:
            cached = (playlist_cache.load(platform, summary.id, account_ref=snapshot.account_ref)
                      if snapshot.account_ref else None)
            rows = cached.tracks if cached is not None else None
            if rows is None and not for_flow and not snapshot.account_ref:
                rows = details.get((platform, summary.id))
            if rows is None and library_tracks is not None:
                library_tracks.extend(details.get((platform, summary.id), ()))
            collect(Collection(platform, summary.id, summary.track_count,
                               None if rows is None else tuple(rows)), summary,
                    verified=bool(snapshot.account_ref))
    for item in list_local_manifests():
        collect(Collection("manifest", item.manifest_id or item.path, len(item.tracks), tuple(item.tracks)),
                LibraryState._summary_for_manifest(item) if for_flow else None)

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
        collect(Collection("local", str(root), summary.track_count,
                           tracks if tracks or not summary.track_count else None), summary)
    return groups, files


def _downloaded_tracks():
    """Lo que hay en la carpeta de descargas, esté o no ya indexado por Biblioteca."""
    from engine.download_paths import resolve_download_dir
    from engine.parsers import scan_audio_folder
    from services.local_index import save_shared_index, shared_index

    folder = resolve_download_dir(settings_store.get_download_dir() or None, create=False)
    # El índice evita releer etiquetas de los archivos que no cambiaron.
    tracks = scan_audio_folder(str(folder), index=shared_index())
    save_shared_index()
    return tracks


class MusicInsights:
    def __init__(self, journal: JobJournal, *, session_details=dict):
        self._session_details = session_details
        self.journal = journal
        self.history = PlayHistory(authentication.PLAY_HISTORY_JSONL)
        self.recorder = ListeningRecorder(self.history)
        self.imports = ListeningStore(authentication.LISTENING_DB)
        self.flow = FlowService(authentication.FLOW_FEEDBACK_JSON)
        self.sync = ListeningSync(self)

    def _enqueue(self, event: ListenEvent):
        if self.imports.path.exists() and settings_store.get_record_listening():
            if ScrobbleOutbox(self.imports).enqueue_enabled(event):
                self.sync.wake()

    def start(self):
        if settings_store.get_record_listening():
            self.recorder.enable(on_append=self._enqueue)
        self.sync.start()

    def set_recording(self, enabled: bool):
        if enabled is True:
            settings_store.set_record_listening(True)
            self.recorder.enable(on_append=self._enqueue)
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

    def listening_import_sources(self, *, statistics=False):
        if not self.imports.path.exists():
            return []
        return [row.source_id for row in self.imports.history_sources()
                if row.account_ref == self.account_ref(row.source_id) and (not statistics or row.allow_stats)]

    def account_ref(self, source_id):
        """Cuenta visible de cada fuente externa; ``None`` si la fuente no se admite."""
        if source_id in PERSONAL_EXPORTS:
            return personal_export_ref(source_id)
        if source_id != "statsfm":
            return None
        connected = authentication.read_integrations().get("statsfm", {}).get("account_ref")
        if connected or not self.imports.path.exists():
            return connected
        # Datos conservados al desconectar.
        return next((row.account_ref for row in self.imports.history_sources() if row.source_id == "statsfm"), None)

    def save_listening_import(self, preview):
        return save_personal_export(self.imports, preview)

    def delete_listening_import(self, source_id):
        if source_id == "statsfm":
            # Sin desconectar, la siguiente actualización volvería a importar lo borrado.
            self.sync.disconnect_statsfm(delete_data=True)
        else:
            self.imports.disconnect(source_id, personal_export_ref(source_id), keep_data=False)

    def listening(self, *, source=None, start=None, end=None, zone=None):
        events = () if source and source[0] == "spotify_export" else self._events("stats", source)
        return listening_statistics(events, start=start, end=end, zone=zone)

    def listening_page(self, *, source=None, limit=50, offset=0):
        if limit < 1 or offset < 0:
            raise ValueError("Página inválida")
        if source is not None:
            if not self.imports.path.exists():
                return []
            source_id, account = source
            own = account == self.account_ref(source_id)
            return list(self.imports.iter_events(purpose="history" if own else "stats", source_id=source_id,
                                                 account_ref=account, limit=limit, offset=offset))
        return sorted(self.history.read(), key=lambda event: event.started_at_utc,
                      reverse=True)[offset:offset + limit]

    def owned_recording_keys(self):
        """Claves normalizadas de grabaciones ya presentes en favoritos, descargas o Biblioteca."""
        from core.flow import _library_recording_keys

        library_tracks = [*favorites_store.favorite_tracks_for_exclusion(), *_downloaded_tracks()]
        library_collections(
            for_flow=True, verified_details=self._session_details(),
            library_tracks=library_tracks,
        )
        keys: set[tuple[str, ...]] = set()
        for track in library_tracks:
            keys.update(_library_recording_keys(track))
        return frozenset(keys)

    def flow_profile_playlists(self):
        """Lista las playlists elegibles para incluir o excluir del perfil de Flow."""
        from core.library_store import load_library
        from services.library_state import LibraryState
        from services.playlist_profile import can_set_profile_inclusion, profile_weight

        items = []
        seen = set()

        def add(summary):
            if summary is None or not can_set_profile_inclusion(summary):
                return
            key = (summary.platform, summary.account_ref, summary.id)
            if key in seen:
                return
            seen.add(key)
            items.append((summary, profile_weight(summary) > 0))

        for snapshot in load_library().values():
            for summary in snapshot.items:
                add(summary)
        for manifest in list_local_manifests():
            add(LibraryState._summary_for_manifest(manifest))
        library = LibraryState()
        for summary in library.local_folder_summaries() + library.downloaded_playlist_summaries():
            add(summary)
        return items

    def catalog(self, candidates=None, *, seeds=(), external_source=None,
                use_local=True, now: datetime | None = None, extra_candidates=(),
                artist_refs=None, related=None, **features):
        """Un historial externo para Flow; por defecto, el de stats.fm conectado.

        stats.fm no recoge lo reproducido en Melomaniac, así que no se recorta. Las demás
        fuentes solo cubren el período anterior al registro local.
        """
        sources = settings_store.get_flow_sources()
        if external_source is None and sources.get("statsfm", True):
            account = authentication.read_integrations().get("statsfm", {}).get("account_ref")
            external_source = ("statsfm", account) if account else None
        use_local = bool(use_local and sources.get("local_listening", True))
        use_favorites = sources.get("favorites", True)
        use_playlists = sources.get("playlists", True)
        favorites = favorites_store.favorite_tracks_for_flow() if use_favorites else ()
        library_tracks = [*favorites_store.favorite_tracks_for_exclusion(), *_downloaded_tracks()]
        playlist_weights = {}
        groups, _ = library_collections(
            for_flow=True, verified_details=self._session_details(),
            library_tracks=library_tracks,
            playlist_weights=playlist_weights if use_playlists else None,
        )
        library = (
            [track for group in groups for track in (group.tracks or ())]
            if use_playlists else []
        )
        candidates = [*library, *favorites, *(candidates or ()), *extra_candidates]
        rows = []
        first = None
        if use_local:
            for event in self._events("flow"):
                first = min(first, event.started_at_utc) if first else event.started_at_utc
                rows.append({**event.to_dict(), "counted": event.counted, "source": "local"})
        if external_source is not None and external_source[0] != "spotify_export" and self.imports.path.exists():
            for event_id, event in self.imports.iter_identified(
                purpose="flow", source_id=external_source[0], account_ref=external_source[1]
            ):
                if external_source[0] == "statsfm" or first is None or event.happened_at_utc < first:
                    rows.append({**event.to_dict(), "event_id": event_id})
        return self.flow.catalog(candidates, favorites=favorites, seeds=seeds, listens=rows,
                                 now=now, artist_refs=artist_refs, related=related,
                                 library_tracks=library_tracks, playlist_weights=playlist_weights, **features)
