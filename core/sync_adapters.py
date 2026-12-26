"""Adaptadores de seguimiento para MusicApiService y el almacén local de audio."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from threading import Event

from core.config import ANDROID_AUDIO_FORMAT, DOWNLOAD_MIN_BYTES
from core.download_flow import _file_digest, _run_durable_download
from core.jobs import opaque_id, track_snapshot
from core.models import PlaylistMeta, Track
from core.music_identity import canonical, recording_ref
from core.platform import is_android
from core.playlist_sync import (
    DownloadOutcome, DownloadTarget, PlaylistRef, PlaylistSnapshot, SnapshotEntry,
    SyncBlocked, SyncItem, SyncLink, SyncStatus, _shared_manifest_recordings,
)
from core.sync_store import SyncStore
from engine.audio_metadata import read_stream_info
from engine.download_paths import ffmpeg_available
from engine.local_manifests import load_local_manifest, mutate_local_manifest
from engine.normalizer import normalize_isrc
from services.platforms._common import GLOBAL_API_SEMAPHORE


class MusicSyncAdapter:
    def __init__(self, api, account_for: Callable[[str], Awaitable[str | None]]) -> None:
        self.api = api
        self.account_for = account_for
        self.names: dict[tuple[str, str], str] = {}

    async def verify_account(self, ref: PlaylistRef) -> None:
        account = await self.account_for(ref.platform)
        if account == ref.account_id:
            return
        # Apple Music: la referencia deriva de un token que rota con cada renovación de sesión.
        if (account and ref.platform == "Apple Music"
                and await self.api.owns_library_playlist(ref.platform, ref.playlist_id)):
            return
        raise SyncBlocked(SyncStatus.PERMISSION, "account_changed_or_unverified")

    async def _read(self, ref: PlaylistRef) -> tuple[PlaylistMeta, list[Track]]:
        await self.verify_account(ref)
        async with GLOBAL_API_SEMAPHORE:
            meta, tracks = await self.api.fetch_playlist(ref.platform, ref.playlist_id, use_cache=False)
        await self.verify_account(ref)
        if (
            meta.from_stale_cache or meta.read_complete is not True or meta.source_total != len(tracks)
            or any(not opaque_id(track.id) or track.platform != ref.platform for track in tracks)
            or (meta.entry_ids and len(meta.entry_ids) != len(tracks))
        ):
            raise SyncBlocked(SyncStatus.DEFERRED, "incomplete_playlist")
        if meta.name:
            self.names[(ref.platform, ref.playlist_id)] = meta.name
        return meta, tracks

    async def snapshot(self, ref: PlaylistRef) -> PlaylistSnapshot:
        meta, tracks = await self._read(ref)
        entries = tuple(SnapshotEntry(track, meta.entry_ids[index] if meta.entry_ids else "")
                        for index, track in enumerate(tracks))
        return PlaylistSnapshot(ref.account_id, entries)

    @staticmethod
    def _require_editable(ref: PlaylistRef, meta: PlaylistMeta) -> None:
        if meta.can_edit is True:
            return
        if meta.can_edit is None and ref.platform == "Spotify" and meta.owner_id:
            from services.sync_identity import account_id_for

            if account_id_for(ref.platform, meta.owner_id) == ref.account_id:
                return
        raise SyncBlocked(SyncStatus.PERMISSION, "target_not_editable")

    async def validate(self, ref: PlaylistRef) -> None:
        meta, _ = await self._read(ref)
        self._require_editable(ref, meta)

    async def target_ids(self, ref: PlaylistRef) -> tuple[str, ...]:
        return tuple(ident for ident, _ in await self.target_entries(ref))

    async def target_entries(self, ref: PlaylistRef) -> tuple[tuple[str, Track], ...]:
        """Pistas del destino en orden, con el identificador que acepta la escritura."""
        meta, tracks = await self._read(ref)
        self._require_editable(ref, meta)
        if ref.platform == "Apple Music":
            ids = tuple(await self.api.read_playlist_ids(ref.platform, ref.playlist_id))
            await self.verify_account(ref)
            if len(ids) != len(tracks) or any(not opaque_id(tid) for tid in ids):
                raise SyncBlocked(SyncStatus.DEFERRED, "incomplete_target")
            return tuple(zip(ids, tracks))
        return tuple((track.id, track) for track in tracks)

    async def resolve(self, track: Track, platform: str) -> str | None:
        if track.platform == platform and opaque_id(track.id):
            # Los IDs de biblioteca Apple carecen de portabilidad entre cuentas.
            if platform != "Apple Music" or track.id.isdecimal():
                return track.id
        if not track.name.strip() or not track.artist.strip():
            return None
        result = await self.api.search_with_fallback(
            platform, track.name, track.artist, local_duration_ms=track.duration_ms,
            local_is_explicit=track.is_explicit, local_isrc=track.isrc,
        )
        if result.needs_review or result.low_confidence:
            return None
        matched_id = opaque_id(result.track_id)
        provided_isrc = normalize_isrc(track.isrc)
        resolved_isrc = normalize_isrc(result.isrc)
        if not matched_id or (provided_isrc and resolved_isrc and provided_isrc != resolved_isrc):
            return None
        candidates = await self.api.search_candidates(platform, f"{track.artist} {track.name}", limit=8)
        compatible = [
            candidate for candidate in candidates
            if candidate.platform == platform and opaque_id(candidate.id)
            and self._compatible(track, candidate)
        ]
        # Edición del álbum como desempate, cuando la fuente y el destino la acreditan.
        album = canonical(track.album)
        if album and len({candidate.id for candidate in compatible}) > 1:
            same_album = [candidate for candidate in compatible if canonical(candidate.album) == album]
            if same_album:
                compatible = same_album
        return matched_id if {candidate.id for candidate in compatible} == {matched_id} else None

    @staticmethod
    def _compatible(source: Track, candidate: Track) -> bool:
        if not (
            canonical(source.name) == canonical(candidate.name)
            and canonical(source.artist) == canonical(candidate.artist)
            and source.is_explicit == candidate.is_explicit
        ):
            return False
        a, b = normalize_isrc(source.isrc), normalize_isrc(candidate.isrc)
        if a and b and a != b:
            return False
        if source.duration_ms and candidate.duration_ms:
            return abs(source.duration_ms - candidate.duration_ms) <= max(2000, source.duration_ms * 0.03)
        return bool(a and b and a == b)

    async def append(self, ref: PlaylistRef, ids: list[str]) -> None:
        if not ids or any(not opaque_id(tid) for tid in ids):
            raise ValueError("Identificadores de escritura inválidos")
        session = self.api.sync_session(ref.platform)
        await self.verify_account(ref)
        if session is None or session is not self.api.sync_session(ref.platform):
            raise SyncBlocked(SyncStatus.PERMISSION, "account_changed_or_unverified")
        await self.api.add_verified_tracks(ref.platform, ref.playlist_id, ids, session)


class LocalDownloadSyncAdapter:
    def __init__(self, store: SyncStore, music: MusicSyncAdapter, manifests_dir: Path,
                 *, download=None) -> None:
        self.store = store
        self.music = music
        self.manifests_dir = Path(manifests_dir)
        self._download = download

    def _resolve_download(self):
        if self._download is not None:
            return self._download
        from engine.downloader import download_audio

        return download_audio

    async def validate(self, target: DownloadTarget) -> None:
        await asyncio.to_thread(self._target, target)
        if is_android():
            if target.audio_format != ANDROID_AUDIO_FORMAT:
                raise SyncBlocked(SyncStatus.ERROR, "unsupported_android_format")
        elif self._download is None and not await asyncio.to_thread(ffmpeg_available):
            raise SyncBlocked(SyncStatus.ERROR, "ffmpeg_unavailable")

    def _target(self, target: DownloadTarget):
        root = Path(target.directory)
        if root.resolve() != root or not root.is_dir() or not os.access(root, os.W_OK):
            raise SyncBlocked(SyncStatus.PERMISSION, "download_directory_unavailable")
        manifest = load_local_manifest(target.manifest_id, manifests_dir=self.manifests_dir)
        if (
            manifest is None or manifest.manifest_id != target.manifest_id
            or Path(manifest.path).resolve().parent != self.manifests_dir.resolve()
        ):
            raise SyncBlocked(SyncStatus.PERMISSION, "manifest_unavailable")
        names = getattr(self.music, "names", None)
        if names is not None and manifest.name:
            names[("local", target.manifest_id)] = manifest.name
        return manifest

    async def download(self, link: SyncLink, item: SyncItem) -> DownloadOutcome:
        target = link.target
        assert isinstance(target, DownloadTarget)
        # Al reanudar se conserva el vídeo ya elegido y la misma intención de publicación.
        key = "\0".join((item.recording_key, target.directory, target.audio_format, item.match_id))
        job = await asyncio.to_thread(self.store.find_asset_job, key)
        if not job:
            video_id = item.match_id or await self.music.resolve(item.track, "YouTube Music")
            if not video_id or not opaque_id(video_id):
                return DownloadOutcome("review", "match_required")
            job = await asyncio.to_thread(self.store.asset_job, key, {
                "track": track_snapshot(item.track), "video_id": video_id, "format": target.audio_format,
            })
        pause = Event()
        work = asyncio.create_task(asyncio.to_thread(self._execute, link, target, item, job, pause))
        try:
            return await asyncio.shield(work)
        except asyncio.CancelledError:
            pause.set()
            await asyncio.gather(work, return_exceptions=True)
            raise

    def _execute(self, link: SyncLink, target: DownloadTarget, item: SyncItem, job: str,
                 pause: Event) -> DownloadOutcome:
        journal = self.store.journal
        root = Path(target.directory)
        self._target(target)
        phase, _ = journal.get(job)
        if phase not in ("confirmed", "prepared") and shutil.disk_usage(root).free < DOWNLOAD_MIN_BYTES:
            return DownloadOutcome("retry", "not_enough_disk_space", job)
        self.store.require_current(link)

        download_fn = self._resolve_download()

        def checked_download(track, **kwargs):
            result = download_fn(track, **kwargs)
            if result.ok and not self._usable(Path(result.path), target, track):
                raise SyncBlocked(SyncStatus.REVIEW, "unexpected_audio")
            return result

        try:
            result = _run_durable_download(
                journal, job, item.track, root, checked_download, pause, Event(),
                skip_existing=False, audio_format=target.audio_format,
            )
        except SyncBlocked as exc:
            return DownloadOutcome("review", exc.reason, job)
        if not result.ok:
            return DownloadOutcome("retry", "download_unfinished", job)

        path = Path(result.path)
        if path.resolve().parent != root or not self._usable(path, target, item.track):
            return DownloadOutcome("review", "download_missing_or_changed", job)
        _, payload = journal.get(job)
        if payload.get("digest") and _file_digest(path) != payload["digest"]:
            return DownloadOutcome("review", "download_missing_or_changed", job)

        outcome = DownloadOutcome("confirmed", "", job)

        def attach(manifest) -> bool:
            nonlocal outcome
            if manifest.manifest_id != target.manifest_id:
                raise SyncBlocked(SyncStatus.PERMISSION, "manifest_unavailable")
            for track in manifest.tracks:
                if track.source_path and Path(track.source_path).resolve() == path.resolve():
                    outcome = DownloadOutcome("present", "", job)
                    return False
                if track.source_path and recording_ref(track) == item.recording_key:
                    outcome = DownloadOutcome("review", "manifest_recording_conflict", job)
                    return False
            manifest.tracks.append(replace(item.track, source_path=str(path)))
            return True

        with self.store.effect(link):
            manifest, _ = mutate_local_manifest(target.manifest_id, attach, manifests_dir=self.manifests_dir)
            if manifest is None:
                raise SyncBlocked(SyncStatus.PERMISSION, "manifest_unavailable")
        return outcome

    async def prune(self, link: SyncLink, active_recording_keys: set[str]) -> int:
        """Retira del manifiesto local las pistas ausentes en el origen sin borrar audio en disco."""
        target = link.target
        assert isinstance(target, DownloadTarget)
        return await asyncio.to_thread(self._prune_manifest, link, target, active_recording_keys)

    def _prune_manifest(self, link: SyncLink, target: DownloadTarget, active_recording_keys: set[str]) -> int:
        self._target(target)
        kept_keys = set(active_recording_keys)
        added_by_link: set[str] = set()
        removed = 0

        def detach(manifest) -> bool:
            nonlocal removed
            if manifest.manifest_id != target.manifest_id:
                raise SyncBlocked(SyncStatus.PERMISSION, "manifest_unavailable")
            kept = [
                track for track in manifest.tracks
                if (rec := recording_ref(track)) in kept_keys or rec not in added_by_link
            ]
            removed = len(manifest.tracks) - len(kept)
            if removed <= 0:
                return False
            manifest.tracks[:] = kept
            return True

        with self.store.effect(link):
            kept_keys |= _shared_manifest_recordings(self.store, link)
            added_by_link.update(
                item.recording_key
                for item in self.store.items(link.link_id)
                if item.state == "confirmed" and item.recording_key
            )
            manifest, _ = mutate_local_manifest(target.manifest_id, detach, manifests_dir=self.manifests_dir)
            if manifest is None:
                raise SyncBlocked(SyncStatus.PERMISSION, "manifest_unavailable")
        return removed

    @staticmethod
    def _usable(path: Path, target: DownloadTarget, track: Track) -> bool:
        try:
            if path.is_symlink() or path.suffix.lower() != f".{target.audio_format}":
                return False
            if not path.is_file() or path.stat().st_size < DOWNLOAD_MIN_BYTES:
                return False
        except OSError:
            return False
        metadata = read_stream_info(str(path))
        actual = metadata.get("duration_ms")
        expected = track.duration_ms
        return bool(
            metadata.get("container") == target.audio_format
            and actual and (not expected or abs(actual - expected) <= max(3000, expected * 0.05))
        )
