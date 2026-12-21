"""Pruebas del diario de seguimiento y de sus adaptadores sin red."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from core.config import DOWNLOAD_MIN_BYTES
from core.jobs import JobJournal
from core.models import PlaylistMeta, SearchResult, Track
from core.music_identity import recording_ref
from core.playlist_sync import DownloadTarget, PlaylistRef, PlaylistSync, SyncBlocked, SyncLink, SyncStatus
from core.sync_adapters import LocalDownloadSyncAdapter, MusicSyncAdapter
from core.sync_store import SyncStore
from engine.downloader import DownloadResult
from engine.local_manifests import load_local_manifest, save_local_manifest


def song(tid, platform="Spotify"):
    return Track(tid, f"Pista {tid}", "Artista", "Disco", "3:00", "", platform, duration_ms=180_000)


class Provider:
    def __init__(self):
        self.accounts = {"Spotify": "spotify-acct", "YouTube Music": "ytm-acct"}
        self.source = [song("a"), song("b"), song("b")]
        self.target = [song("y-a", "YouTube Music"), song("y-b", "YouTube Music")]
        self.writes = []
        self.drop_response = False
        self.incomplete = False
        self.editable = True
        self.fail_match = set()
        self.ambiguous = set()

    async def account_for(self, platform):
        return self.accounts.get(platform)

    async def fetch_playlist(self, platform, pid, *, use_cache):
        assert use_cache is False
        items = self.source if pid == "source" else self.target
        return PlaylistMeta(pid, source_total=len(items), read_complete=not self.incomplete,
                            can_edit=self.editable), [replace(track) for track in items]

    async def search_with_fallback(self, platform, name, artist, **kwargs):
        tid = name.removeprefix("Pista ")
        return SearchResult("y-" + tid, low_confidence=tid in self.fail_match)

    async def search_candidates(self, platform, query, *, limit):
        tid = query.removeprefix("Artista Pista ")
        candidate = replace(song(tid, platform), id="y-" + tid)
        if tid in self.ambiguous:
            return [candidate, replace(candidate, id="alt-" + tid)]
        return [candidate]

    def sync_session(self, platform):
        return self.accounts.get(platform)

    async def add_verified_tracks(self, platform, pid, ids, session):
        tracks = [song(tid, platform) for tid in ids]
        self.writes.append([tr.id for tr in tracks])
        self.target.extend(tracks)
        if self.drop_response:
            raise ConnectionResetError
        return len(tracks)


class TestPlaylistSync(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = SyncStore(JobJournal(self.root / "jobs.sqlite3"))
        self.provider = Provider()
        self.adapter = MusicSyncAdapter(self.provider, self.provider.account_for)
        self.source = PlaylistRef("Spotify", "source", "spotify-acct")
        self.target = PlaylistRef("YouTube Music", "target", "ytm-acct")
        self.runner = PlaylistSync(self.store, self.adapter, remote=self.adapter)

    async def test_download_follow_stores_activation_baseline_and_rejects_duplicate(self):
        baseline = await self.runner.capture_baseline(self.source)
        link = SyncLink(self.source, DownloadTarget("copy", str(self.root)))
        self.store.add(link, baseline=baseline)

        self.provider.source.append(song("new"))
        current = await self.runner.capture_baseline(self.source)
        self.assertEqual(self.store.counts(link.link_id), {"baseline": 3})
        self.assertEqual([item.track.id for item in self.store.preview(link, current)], ["new"])

        duplicate = SyncLink(self.source, DownloadTarget("other", str(self.root), "mp3"))
        with self.assertRaisesRegex(SyncBlocked, "download_follow_exists"):
            self.store.add(duplicate, baseline=current)
        self.assertEqual(self.store.links(), [link])

    async def test_timed_checks_skip_legacy_links_and_respect_deadlines(self):
        from time import time
        link = self.store.add(SyncLink(self.source, self.target, while_open=True, interval_seconds=21600))
        self.assertTrue(self.store.get(link.link_id).while_open)
        before = time()
        result, = await self.runner.run_due(while_open=True)
        self.assertEqual(result.counts, {"baseline": 3})
        self.assertGreaterEqual(self.store.get(link.link_id).next_due, before + 21600)
        changed = self.store.set_schedule(link.link_id, "day")
        self.assertEqual(changed.schedule, "day")
        self.assertEqual(changed.next_due, changed.last_checked + 86400)
        self.store.set_enabled(link.link_id, False)
        self.assertFalse(self.store.set_schedule(link.link_id, "hour").enabled)
        self.assertEqual(await self.runner.run_due(while_open=True), [])
        self.assertFalse(self.provider.writes)

    async def test_session_replaced_during_verification(self):
        from core.playlist_sync import SyncBlocked

        async def switch(platform):
            self.provider.accounts[platform] = "other"
            return self.target.account_id

        self.adapter.account_for = switch
        with self.assertRaises(SyncBlocked):
            await self.adapter.append(self.target, ["y-c"])
        self.assertFalse(self.provider.writes)

    async def test_baseline_doubtful_and_lost_response(self):
        link = self.store.add(SyncLink(self.source, self.target))
        self.assertEqual(await self.runner.run_due(while_open=True), [])
        first = await self.runner.run_once(link.link_id)
        self.assertEqual(first.counts, {"baseline": 3})
        self.provider.fail_match.add("d")
        self.provider.source = [song("b"), song("a"), song("c"), song("b"), song("d")]
        self.provider.drop_response = True
        second = await self.runner.run_once(link.link_id)
        self.assertEqual(second.status, SyncStatus.REVIEW)
        self.assertEqual(second.counts, {"baseline": 3, "confirmed": 1, "review": 1})
        self.provider.target = [tr for tr in self.provider.target if tr.id != "y-b"]
        third = await self.runner.run_once(link.link_id)
        self.assertEqual(third.counts, second.counts)
        self.assertEqual(self.provider.writes, [["y-c"]])

        waiting = next(i for i in self.store.items(link.link_id) if i.state == "review")
        self.store.review(link.link_id, waiting.key, "y-d-correct")
        final = await self.runner.run_once(link.link_id)
        self.assertEqual(final.status, SyncStatus.COMPLETE)
        self.assertEqual(self.provider.writes, [["y-c"], ["y-d-correct"]])
        self.assertEqual(len(self.store.runs(link.link_id)), 4)
        self.assertIsNotNone(self.store.get(link.link_id).last_success)

    async def test_pending_after_lost_response_never_reposts_automatically(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        self.provider.target = []
        self.provider.add_verified_tracks = AsyncMock(side_effect=ConnectionResetError)
        with patch("core.playlist_sync.asyncio.sleep", new_callable=AsyncMock):
            first = await self.runner.run_once(link.link_id)
            second = await self.runner.run_once(link.link_id)
        self.assertEqual(first.status, SyncStatus.REVIEW)
        self.assertEqual(second.counts["uncertain"], 2)
        self.provider.add_verified_tracks.assert_awaited_once()
        self.provider.target = [song("y-a", "YouTube Music"), song("y-b", "YouTube Music")]
        third = await self.runner.run_once(link.link_id)
        self.assertNotIn("uncertain", third.counts)

    async def test_preview_account_changed_permission_and_partial_read(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        preview = await self.runner.run_once(link.link_id, dry_run=True)
        self.assertEqual(preview.counts, {"pending": 2, "review": 1})
        self.assertEqual(self.store.items(link.link_id), [])
        self.assertEqual(self.store.runs(link.link_id), [])
        self.provider.incomplete = True
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(result.status, SyncStatus.DEFERRED)
        self.provider.incomplete = False
        self.provider.editable = False
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(result.status, SyncStatus.PERMISSION)
        self.provider.editable = True
        self.provider.accounts["Spotify"] = "other"
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(result.status, SyncStatus.PERMISSION)
        self.assertEqual(self.provider.writes, [])
        self.assertEqual(self.store.items(link.link_id), [])

    async def test_source_changed_after_proposals(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        self.provider.target = []
        original = self.provider.search_with_fallback

        async def mutate(*args, **kwargs):
            self.provider.source = [song("a")]
            return await original(*args, **kwargs)

        self.provider.search_with_fallback = mutate
        report = await self.runner.run_once(link.link_id)
        self.assertEqual(report.reason, "source_changed_before_write")
        self.assertEqual(self.provider.writes, [])

    async def test_candidates_with_two_valid_editions_require_review(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        self.provider.source = [song("c")]
        self.provider.ambiguous.add("c")
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(result.status, SyncStatus.REVIEW)
        self.assertEqual(result.counts, {"review": 1})
        self.assertEqual(self.provider.writes, [])

    async def test_download_manifest_failure_replays_publication_without_redownload(self):
        manifests = self.root / "manifests"
        library = self.root / "library"
        library.mkdir()
        save_local_manifest(name="Mi colección", description="Edición manual",
                            manifest_id="list-1", manifests_dir=manifests)
        link = self.store.add(SyncLink(self.source, DownloadTarget("list-1", str(library)),
                                      include_existing=True))
        self.provider.source = [song("a")]

        def retrieve(track, *, staging_dir, **kwargs):
            staging_dir.mkdir(parents=True)
            path = staging_dir / "audio.m4a"
            path.write_bytes(b"x" * DOWNLOAD_MIN_BYTES)
            return DownloadResult(ok=True, path=str(path), video_id=kwargs["video_id"])

        transfer = Mock(side_effect=retrieve)
        downloads = LocalDownloadSyncAdapter(self.store, self.adapter, manifests, download=transfer)
        runner = PlaylistSync(self.store, self.adapter, downloads=downloads)
        with patch("core.sync_adapters.read_stream_info",
                   return_value={"container": "m4a", "duration_ms": 180_000}):
            with patch("core.sync_adapters.mutate_local_manifest", side_effect=OSError):
                first = await runner.run_once(link.link_id)
            self.assertEqual(first.status, SyncStatus.DEFERRED)
            second = await runner.run_once(link.link_id)
            self.assertEqual(second.counts, {"confirmed": 1})
            third = await runner.run_once(link.link_id)
            self.assertEqual(third.counts, second.counts)
            self.assertEqual((second.downloaded, third.downloaded), (1, 0))
            transfer.assert_called_once()
            save_local_manifest(name="Segunda colección", manifest_id="list-2", manifests_dir=manifests)
            second_link = self.store.add(SyncLink(self.source, DownloadTarget("list-2", str(library)),
                                                 include_existing=True))
            fourth = await runner.run_once(second_link.link_id)
            self.assertEqual(fourth.counts, {"confirmed": 1})
            transfer.assert_called_once()
        first_list = load_local_manifest("list-1", manifests_dir=manifests)
        second_list = load_local_manifest("list-2", manifests_dir=manifests)
        self.assertEqual(first_list.description, "Edición manual")
        self.assertEqual(first_list.tracks[0].source_path, second_list.tracks[0].source_path)
        self.assertEqual(self.store.items(link.link_id)[0].job_id,
                         self.store.items(second_link.link_id)[0].job_id)

    async def test_mirror_deletions_prunes_manifest_without_deleting_audio_files(self):
        manifests = self.root / "manifests"
        library = self.root / "library"
        library.mkdir()
        save_local_manifest(name="Espejo", manifest_id="mirror-1", manifests_dir=manifests)
        link = self.store.add(SyncLink(
            self.source,
            DownloadTarget("mirror-1", str(library)),
            include_existing=True,
            mirror_deletions=True,
        ))
        self.provider.source = [song("a"), song("b")]

        def retrieve(track, *, staging_dir, **kwargs):
            staging_dir.mkdir(parents=True)
            path = staging_dir / f"{track.id}.m4a"
            path.write_bytes(b"x" * DOWNLOAD_MIN_BYTES)
            return DownloadResult(ok=True, path=str(path), video_id=kwargs["video_id"])

        transfer = Mock(side_effect=retrieve)
        downloads = LocalDownloadSyncAdapter(self.store, self.adapter, manifests, download=transfer)
        runner = PlaylistSync(self.store, self.adapter, downloads=downloads)
        with patch("core.sync_adapters.read_stream_info",
                   return_value={"container": "m4a", "duration_ms": 180_000}):
            first = await runner.run_once(link.link_id)
            self.assertEqual(first.counts, {"confirmed": 2})
            before = load_local_manifest("mirror-1", manifests_dir=manifests)
            self.assertEqual(len(before.tracks), 2)
            audio_files_before = sorted(p.name for p in library.glob("*.m4a"))
            self.assertEqual(len(audio_files_before), 2)

            # El origen elimina la pista "b"; modo espejo la retira del manifiesto pero conserva el archivo en disco.
            self.provider.source = [song("a")]
            second = await runner.run_once(link.link_id)
            self.assertEqual(second.status, SyncStatus.COMPLETE)
            after = load_local_manifest("mirror-1", manifests_dir=manifests)
            self.assertEqual([tr.id for tr in after.tracks], ["a"])
            self.assertEqual(sorted(p.name for p in library.glob("*.m4a")), audio_files_before)

    def test_mirror_deletions_rejected_for_remote_targets(self):
        with self.assertRaises(ValueError):
            SyncLink(self.source, self.target, mirror_deletions=True)

    async def test_mirror_deletions_preserves_tracks_from_sibling_links_sharing_manifest(self):
        manifests = self.root / "manifests"
        library = self.root / "library"
        library.mkdir()
        save_local_manifest(name="Compartida", manifest_id="shared-1", manifests_dir=manifests)

        source_a = PlaylistRef("Spotify", "source-a", "spotify-acct")
        source_b = PlaylistRef("Spotify", "source-b", "spotify-acct")
        tracks_by_playlist = {
            "source-a": [song("a"), song("b")],
            "source-b": [song("c")],
        }

        async def fetch_by_pid(platform, pid, *, use_cache):
            items = tracks_by_playlist[pid]
            return PlaylistMeta(pid, source_total=len(items), read_complete=True, can_edit=True), [
                replace(tr) for tr in items
            ]

        self.provider.fetch_playlist = fetch_by_pid
        link_a = self.store.add(SyncLink(
            source_a,
            DownloadTarget("shared-1", str(library)),
            include_existing=True,
            mirror_deletions=True,
        ))
        link_b = SyncLink(
            source_b,
            DownloadTarget("shared-1", str(library)),
            include_existing=True,
            mirror_deletions=True,
        )
        with self.store._connect(write=True) as db:
            db.execute(
                "INSERT INTO sync_links(id, payload) VALUES (?, ?)",
                (link_b.link_id, self.store._encode(link_b)),
            )

        def retrieve(track, *, staging_dir, **kwargs):
            staging_dir.mkdir(parents=True)
            path = staging_dir / f"{track.id}.m4a"
            path.write_bytes(b"x" * DOWNLOAD_MIN_BYTES)
            return DownloadResult(ok=True, path=str(path), video_id=kwargs["video_id"])

        downloads = LocalDownloadSyncAdapter(self.store, self.adapter, manifests, download=retrieve)
        runner = PlaylistSync(self.store, self.adapter, downloads=downloads)
        with patch("core.sync_adapters.read_stream_info",
                   return_value={"container": "m4a", "duration_ms": 180_000}):
            await runner.run_once(link_a.link_id)
            await runner.run_once(link_b.link_id)
            before = load_local_manifest("shared-1", manifests_dir=manifests)
            self.assertEqual([tr.id for tr in before.tracks], ["a", "b", "c"])
            audio_files_before = sorted(p.name for p in library.glob("*.m4a"))

            # link_a pierde "b": prune retira "b", pero mantiene "a" y "c" (de link_b) y el audio en disco.
            tracks_by_playlist["source-a"] = [song("a")]
            res = await runner.run_once(link_a.link_id)
            self.assertEqual(res.status, SyncStatus.COMPLETE)
            after = load_local_manifest("shared-1", manifests_dir=manifests)
            self.assertEqual([tr.id for tr in after.tracks], ["a", "c"])
            self.assertEqual(sorted(p.name for p in library.glob("*.m4a")), audio_files_before)

            # Defensa en profundidad: prune directo sobre el adaptador también protege "c" de link_b.
            removed = await downloads.prune(link_a, {recording_ref(song("a"))})
            self.assertEqual(removed, 0)
            after_direct = load_local_manifest("shared-1", manifests_dir=manifests)
            self.assertEqual([tr.id for tr in after_direct.tracks], ["a", "c"])
