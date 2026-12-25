"""Pruebas del diario de seguimiento y de sus adaptadores sin red."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from core.config import DOWNLOAD_MIN_BYTES
from core.jobs import JobJournal
from core.models import PlaylistMeta, SearchResult, Track
from core.music_identity import PresenceIndex, recording_ref
from core.library_models import PlaylistSummary
from core.playlist_sync import DownloadTarget, PlaylistRef, PlaylistSync, SyncBlocked, SyncLink, SyncStatus
from core.sync_adapters import LocalDownloadSyncAdapter, MusicSyncAdapter
from core.sync_store import SyncStore
from engine.downloader import DownloadResult
from engine.local_manifests import load_local_manifest, save_local_manifest
from ui.dialogs.sync_link import _register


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


def named(tid, platform="Spotify", **changes):
    return replace(song(tid, platform), **changes)


class TestDestinationPresence(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        TestPlaylistSync.setUp(self)
        self.provider.source = [named(f"s{n}", artist="Artista, Invitado", is_explicit=True) for n in range(10)]
        self.provider.source[2] = replace(self.provider.source[2], isrc="USAAA2400001")
        separators = ("Artista & Invitado", "Artista feat. Invitado", "Artista", "Invitado, Artista", "Artista x Invitado")
        self.provider.target = [
            named(f"other-{n}", "YouTube Music", name=f"Pista s{n}", artist=artist, duration_ms=182_000)
            for n, artist in zip((0, 2, 4, 6, 8), separators)
        ]
        self.provider.target[1] = replace(self.provider.target[1], isrc="GBBBB2400002")
        self.adapter.resolve = AsyncMock(side_effect=lambda track, platform: "y-" + track.id)
        self.missing = [f"y-s{n}" for n in (1, 3, 5, 7, 9)]

    async def test_only_missing_songs_are_added_once_and_deletions_are_respected(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        preview = await self.runner.run_once(link.link_id, dry_run=True)
        self.assertEqual(preview.counts, {"present": 5, "pending": 5})
        self.assertEqual(self.store.items(link.link_id), [])
        first = await self.runner.run_once(link.link_id)
        self.assertEqual(first.counts, {"present": 5, "confirmed": 5})
        self.assertEqual(self.provider.writes, [self.missing])
        self.assertEqual(self.adapter.resolve.await_count, 5)
        del self.provider.target[0]
        self.adapter.target_entries = AsyncMock()
        second = await self.runner.run_once(link.link_id)
        await self.runner.run_once(link.link_id, dry_run=True)
        self.assertEqual(second.counts, first.counts)
        self.assertEqual(self.provider.writes, [self.missing])
        self.adapter.target_entries.assert_not_awaited()

    async def test_live_version_does_not_count_and_same_song_is_added_once(self):
        self.provider.source = [named("s1"), named("s1-single", name="Pista s1")]
        self.provider.target = [named("live", "YouTube Music", name="Pista s1 (Live)")]
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(self.provider.writes, [["y-s1"]])
        self.assertEqual(result.counts, {"confirmed": 1, "skipped": 1})

    async def test_unchecked_link_takes_the_baseline_at_creation(self):
        link = await _register(self.runner, PlaylistSummary("Spotify", "source", "Origen"),
                               PlaylistSummary("YouTube Music", "target", "Destino"), False)
        self.assertEqual(self.store.counts(link.link_id), {"baseline": 10})
        self.provider.source.append(named("late"))
        await self.runner.run_once(link.link_id)
        self.assertEqual(self.provider.writes, [["y-late"]])

        updated = self.store.include_baseline(link.link_id)
        self.assertTrue(self.store.get(link.link_id).include_existing)
        self.assertEqual((updated.version, updated.next_due), (link.version + 1, 0))
        self.assertEqual(self.store.counts(link.link_id), {"pending": 10, "confirmed": 1})
        del self.provider.source[9]
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(result.counts, {"present": 5, "confirmed": 5, "absent": 1})
        self.assertEqual(self.provider.writes[1], self.missing[:-1])


class TestPresenceRule(unittest.TestCase):
    def test_versions_artists_durations_and_isrc(self):
        base = named("a", name="Tema", artist="Uno")

        def found(**changes):
            other = replace(base, id="z", platform="YouTube Music", **changes)
            return PresenceIndex([("z", other)]).find(base) == "z"

        self.assertTrue(found(name="TEMA (Official Audio)", artist="Uno featuring Dos"))
        self.assertTrue(found(duration_ms=185_000))
        self.assertTrue(found(duration_ms=0))
        self.assertFalse(found(duration_ms=0, artist="Uno & Dos"))
        self.assertFalse(found(duration_ms=190_000))
        self.assertFalse(found(artist="Otro"))
        for suffix in ("Remastered 2011", "2012 Remaster", "Clean", "Radio Edit", "Single Version"):
            with self.subTest(suffix=suffix):
                self.assertTrue(found(name=f"Tema - {suffix}"))
                self.assertTrue(found(name=f"Tema ({suffix})"))
        for suffix in ("Live", "En Vivo", "Remix", "Acoustic", "Instrumental", "Demo", "Karaoke",
                       "Cover", "Sped Up", "Slowed", "Part 2"):
            with self.subTest(suffix=suffix):
                self.assertFalse(found(name=f"Tema - {suffix}"))
                self.assertFalse(found(name=f"Tema ({suffix})"))
        base = replace(base, isrc="USAAA2400001")
        self.assertTrue(found(isrc="GBBBB2400002"))
        self.assertFalse(found(isrc="GBBBB2400002", duration_ms=0))
        self.assertTrue(found(name="Otro título", artist="Otro", duration_ms=0))

    @staticmethod
    def pair(name, artist, seconds, other_name, other_artist, other_seconds):
        ours = named("a", name=name, artist=artist, duration_ms=seconds * 1000)
        theirs = named("z", "YouTube Music", name=other_name, artist=other_artist,
                       duration_ms=other_seconds * 1000)
        index = PresenceIndex([("z", theirs)])
        return "present" if index.find(ours) else "review" if index.has_other_edition(ours) else "add"

    def test_catalogue_differences_between_platforms(self):
        cases = [
            ("present", "Enter Sandman", "Metallica", 331, "Enter Sandman - Remastered 2021", "Metallica", 331),
            ("present", "Man in the Mirror", "Michael Jackson", 318,
             "Man in the Mirror (2012 Remaster)", "Michael Jackson", 318),
            ("present", "Harder Better Faster Stronger", "Daft Punk", 224,
             "Harder, Better, Faster, Stronger", "Daft Punk", 226),
            ("present", "Stayin Alive", "Bee Gees", 285, "Stayin' Alive", "Bee Gees", 284),
            ("present", "Father Stretch My Hands Pt. 1", "Kanye West", 135,
             "Father Stretch My Hands, Pt. 1", "Kanye West", 135),
            ("present", "La Bilirrubina", "Juan Luis Guerra", 245,
             "La Bilirrubina", "Juan Luis Guerra 4.40", 245),
            ("present", "Cama y Mesa", "Roberto Carlos Braga", 196,
             "Cama y Mesa - Cama e Mesa", "Roberto Carlos", 195),
            ("present", "Self Love", "Metro Boomin & Coi Leray", 189, "Self Love", "Metro Boomin, Coi Leray", 189),
            ("present", "Sunflower (Spider-Man: Into the Spider-Verse)", "Post Malone & Swae Lee", 158,
             "Sunflower (Spider-Man: Into the Spider-Verse) (Post Malone & Swae Lee)", "Post Malone, Swae Lee", 158),
            ("present", "Lose Yourself (Soundtrack Version)", "Eminem", 326, "Lose Yourself", "Eminem", 326),
            ("present", "This Place Hotel", "The Jacksons", 343,
             "This Place Hotel (a.k.a. Heartbreak Hotel)", "The Jacksons", 343),
            ("present", "Tokyo Drift", "Teriyaki Boyz", 255,
             'Tokyo Drift (Fast & Furious) - From "The Fast and the Furious"', "Teriyaki Boyz", 255),
            ("review", "Adventure of a Lifetime", "Coldplay", 263,
             "Adventure of a Lifetime (Radio Edit)", "Coldplay", 223),
            ("review", "Alright", "Kendrick Lamar", 219, "Alright", "Kendrick Lamar", 197),
            ("add", "Yellow", "Coldplay", 266, "Yellow (Live)", "Coldplay", 266),
            ("add", "Levitating", "Dua Lipa", 203, "Levitating - Remix", "Dua Lipa", 203),
            ("add", "La Bilirrubina", "Juan Luis Guerra", 245, "La Bilirrubina", "Juan Luis Guerra 4.40", 260),
            ("add", "Suite - The Arrival", "Autor", 200, "Suite - Playing With Fire", "Autor", 200),
            ("add", "Tema (Acto uno)", "Autor", 200, "Tema (Acto dos)", "Autor", 200),
            # Título sin añadidos frente a subtítulo y otra duración: decide la persona.
            ("review", "Tema", "Autor", 200, "Tema (Acto dos)", "Autor", 220),
            ("add", "Группа крови", "Кино", 285, "Звезда по имени Солнце", "Кино", 285),
        ]
        for expected, *case in cases:
            with self.subTest(case=case):
                self.assertEqual(self.pair(*case), expected)


class TestOtherEditionReview(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        TestPlaylistSync.setUp(self)
        self.provider.source = [named("s1", duration_ms=263_000)]
        self.provider.target = [named("edit", "YouTube Music", name="Pista s1 (Radio Edit)", duration_ms=223_000)]
        self.adapter.resolve = AsyncMock(return_value="y-s1")

    async def test_other_edition_waits_for_review_and_the_decision_sticks(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        preview = await self.runner.run_once(link.link_id, dry_run=True)
        self.assertEqual(preview.counts, {"review": 1})
        first = await self.runner.run_once(link.link_id)
        self.assertEqual((first.status, first.counts), (SyncStatus.REVIEW, {"review": 1}))
        item, = self.store.items(link.link_id)
        self.assertEqual(item.reason, "possible_duplicate")
        self.assertEqual(self.provider.writes, [])
        self.adapter.resolve.assert_not_awaited()

        self.store.review(link.link_id, item.key, "y-s1")
        self.assertEqual((await self.runner.run_once(link.link_id, dry_run=True)).counts, {"pending": 1})
        second = await self.runner.run_once(link.link_id)
        self.assertEqual(second.counts, {"confirmed": 1})
        self.assertEqual(self.provider.writes, [["y-s1"]])

    async def test_skipped_other_edition_is_never_added(self):
        link = self.store.add(SyncLink(self.source, self.target, include_existing=True))
        await self.runner.run_once(link.link_id)
        item, = self.store.items(link.link_id)
        self.store.review(link.link_id, item.key, None)
        result = await self.runner.run_once(link.link_id)
        self.assertEqual(result.counts, {"skipped": 1})
        self.assertEqual(self.provider.writes, [])
