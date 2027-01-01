"""Contratos de integración entre cola, consultas, actividad, perfil y sincronización."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import wave
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from mutagen.id3 import TALB, TIT2, TPE1
from mutagen.wave import WAVE

from core.activity import activity_page
from core.insights import MusicInsights
from core.jobs import JobJournal
from core.listening import ExternalListen, ListenEvent
from core.models import Track
from core.music_identity import recording_ref, source_ref
from core.playlist_sync import PlaylistRef, SyncLink, SyncResult, SyncStatus
from core.statistics import Collection, inventory, listening_statistics
from core.sync_runtime import EXIT, run_scheduled
from core.transfer import TransferIssue, TransferReport, append_resolution_log, append_transfer_log
from services import authentication, favorites_store, local_index, settings_store
from services.sync_identity import AccountVerifier, account_id_for


def song(i="a", **fields):
    return replace(Track(i, "Tema", "A, B", "Disco", "03:00", "", "Spotify",
                         duration_ms=180000, genre="Rock"), **fields)


def event(i, stamp, ms=35000):
    return ListenEvent(i, i, "source", "recording", stamp, -300, stamp + timedelta(milliseconds=ms),
                       ms, ms, 180000, "next", title="Tema", artist="A, B", album="Disco")


class TestProjections(unittest.TestCase):
    def test_inventory_separates_lists_occurrences_recordings_and_files(self):
        a = song(isrc="US-ABC-22-00001")
        b = replace(a, id="other", platform="Apple Music")
        c = replace(b, id="live", name="Tema (Live)")
        self.assertEqual(recording_ref(a), recording_ref(b))
        self.assertNotEqual(source_ref(a), source_ref(b))
        self.assertNotEqual(recording_ref(a), recording_ref(c))
        result = inventory([Collection("local", "a", 4, (a, b, c, song(""))),
                            Collection("Spotify", "b", 100)], physical_files=["x", "x", "y"])
        self.assertEqual((result.materialized, result.announced, result.occurrences), (1, 104, 4))
        self.assertEqual((result.recordings, result.unresolved, result.files), (2, 1, 2))
        self.assertEqual(result.duration_ms, 360000)
        self.assertEqual(result.artists, {"A, B": 2})

    def test_rankings_group_case_insensitively_but_keep_original_names(self):
        tracks = (song("1"), replace(song("2"), artist="A, B", album="Disco", genre="Rock"),
                  replace(song("3"), artist="a, b", album="disco", genre="rock"))
        result = inventory([Collection("local", "a", 3, tracks)])
        self.assertEqual(result.artists, {"A, B": 3})
        self.assertEqual(result.albums, {("A, B", "Disco"): 3})
        self.assertEqual(result.genres, {"Rock": 3})
        stats = listening_statistics([event("a", datetime(2026, 2, 3, tzinfo=timezone.utc))])
        self.assertEqual(stats.artists, {"A, B": 1})
        self.assertEqual(stats.albums, {("A, B", "Disco"): 1})

    def test_conflicting_isrc_groups_are_order_independent(self):
        tracks = tuple(song(str(ms), duration_ms=ms, isrc="US-ABC-22-00001")
                       for ms in (170000, 190000, 190001))
        stats = inventory([Collection("local", "a", 3, tracks)])
        self.assertEqual(stats, inventory([Collection("local", "a", 3, tracks[::-1])]))
        self.assertEqual((stats.recordings, stats.conflicts), (2, 1))

    def test_inventory_deduplicates_tracks_and_normalizes_artist_album_genre_across_platforms(self):
        sp = Track("sp1", "Crying Lightning", "Arctic Monkeys", "Humbug", "3:43", "", "Spotify",
                   duration_ms=223000, isrc="GBCEL0900321", genre="Indie Rock")
        am = Track("am1", "Crying Lightning (Remastered)", "Arctic Monkeys", "Humbug (Deluxe Edition)",
                   "3:44", "", "Apple Music", duration_ms=224000, genre="Indie-Rock")
        yt = Track("yt1", "Crying Lightning (Official Video)", "arctic monkeys", "Humbug",
                   "3:42", "", "YouTube Music", duration_ms=222000, genre="indie rock")
        other = Track("sp2", "505", "Arctic Monkeys", "Favourite Worst Nightmare", "4:13", "", "Spotify",
                      duration_ms=253000, genre="Indie Rock")
        result = inventory([
            Collection("Spotify", "pl-sp", 2, (sp, other)),
            Collection("Apple Music", "pl-am", 1, (am,)),
            Collection("YouTube Music", "pl-yt", 1, (yt,)),
        ])
        self.assertEqual(result.occurrences, 4)
        self.assertEqual(result.recordings, 2)
        self.assertEqual(result.artists, {"Arctic Monkeys": 2})
        self.assertEqual(result.albums, {("Arctic Monkeys", "Humbug"): 1, ("Arctic Monkeys", "Favourite Worst Nightmare"): 1})
        self.assertEqual(result.genres, {"Indie Rock": 2})

    def test_inventory_merges_collaborations_with_ampersand_comma_or_order(self):
        a = Track("am1", "Ready", "Canserbero feat. Apache", "Apa y Can", "3:10", "", "Apple Music",
                  duration_ms=190000, genre="Hip-Hop/Rap")
        b = Track("sp1", "Ready", "Canserbero; Apache", "Apa y Can", "3:10", "", "Spotify",
                  duration_ms=190000, genre="Hip Hop, Rap")
        c = Track("yt1", "Stupid Love Story", "Apache ft. Canserbero", "Apa y Can", "4:00", "", "YouTube Music",
                  duration_ms=240000, genre="Rap / Hip-Hop")
        result = inventory([
            Collection("Apple Music", "pl1", 1, (a,)),
            Collection("Spotify", "pl2", 1, (b,)),
            Collection("YouTube Music", "pl3", 1, (c,)),
        ])
        self.assertEqual(result.recordings, 2)
        self.assertEqual(len(result.artists), 1)
        self.assertEqual(next(iter(result.artists.values())), 2)
        self.assertEqual(len(result.albums), 1)
        self.assertEqual(next(iter(result.albums.values())), 2)
        self.assertEqual(len(result.genres), 1)
        self.assertEqual(next(iter(result.genres.values())), 2)

    def test_time_windows_streak_and_unknown_external_duration(self):
        start = datetime(2026, 2, 3, 2, tzinfo=timezone.utc)
        a = event("a", start)
        b = event("b", start + timedelta(days=1))
        c = event("c", start + timedelta(hours=2), 5000)
        stats = listening_statistics([a, a, b, c], start=start)
        self.assertEqual((stats.attempts, stats.plays, stats.played_ms), (3, 2, 75000))
        self.assertEqual(stats.days, {"2026-02-02": 1, "2026-02-03": 1})
        self.assertEqual(stats.hours, {21: 2})
        self.assertEqual(stats.longest_streak, 2)
        self.assertEqual(listening_statistics([a, b], end=b.started_at_utc).plays, 1)
        ext = ExternalListen("lastfm", "acc", "ref", start)
        self.assertIsNone(listening_statistics([ext]).played_ms)
        self.assertEqual(listening_statistics([replace(ext, anchor="observed")]).attempts, 0)
        with self.assertRaises(ValueError):
            listening_statistics([a, ext])
        with self.assertRaises(ValueError):
            listening_statistics([a], start=datetime(2026, 2, 3))

    def test_activity_merges_reports_resolutions_and_jobs(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = JobJournal(Path(folder) / "jobs.sqlite3")
            path = Path(folder) / "reports.jsonl"
            op = journal.create("transfer", {"tracks": [{}, {}]})
            journal.update(op, "confirmed")
            a, b = journal.create_many("download", [{"video_id": "private"}, {}])
            journal.update(a, "confirmed", final_path="secret.mp3")
            journal.update(b, "paused")
            issue = TransferIssue(song(), "revision")
            stamp = datetime.now(timezone.utc).isoformat()
            report = TransferReport(stamp, stamp, 0, "Spotify", "DONE", "Lista", "", "id",
                                    2, 2, 1, [issue], operation_id=op)
            path.write_bytes(b"truncated\n")
            append_transfer_log(report, path)
            for _ in range(2):
                append_resolution_log(report, issue, song("b"), path)
            run = SyncResult(SyncStatus.REVIEW, "link", {"review": 1}, "run")
            rows = activity_page(journal, path, runs=[run])
            self.assertEqual(len(rows), 3)
            self.assertNotIn("secret.mp3", str(rows))
            transfer = next(row for row in rows if row.operation_id == op)
            self.assertEqual(transfer.total, 2)
            self.assertEqual(transfer.counts["confirmed"], 2)
            batch, = activity_page(journal, path, kind="download")
            self.assertTrue(batch.resumable)
            self.assertEqual(batch.counts, {"confirmed": 1, "paused": 1})
            self.assertEqual(activity_page(journal, path, runs=[run], offset=1, limit=1), rows[1:2])


class TestDownloadedIsOwned(unittest.TestCase):
    def test_a_finished_download_is_no_longer_recommended(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "descargas"
            folder.mkdir()
            wanted = Track("yt1", "Recién bajada", "Banda", "Disco", "", "", "YouTube Music", genre="rock")
            with (patch.object(settings_store, "SETTINGS_JSON", root / "settings.json"),
                  patch.object(authentication, "FLOW_FEEDBACK_JSON", root / "feedback.json"),
                  patch.object(authentication, "PLAY_HISTORY_JSONL", root / "history.jsonl"),
                  patch.object(authentication, "LISTENING_DB", root / "listening.sqlite3"),
                  patch.object(local_index, "LOCAL_INDEX_JSON", root / "index.json"),
                  patch.object(local_index, "LOCAL_THUMBNAILS_JSON", root / "thumbs.json"),
                  patch.object(local_index, "_index", None)):
                settings_store.set_download_dir(folder)
                insights = MusicInsights(JobJournal(root / "jobs.sqlite3"))
                self.addCleanup(insights.recorder.close)
                catalog = insights.catalog([wanted])
                self.assertIn(recording_ref(wanted), catalog._discoverable)
                _tagged_wav(folder / "Banda - Recién bajada.wav", wanted)
                catalog = insights.catalog([wanted])
                self.assertNotIn(recording_ref(wanted), catalog._discoverable)


def _tagged_wav(path, track):
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\0\0" * 800)
    tagged = WAVE(str(path))
    tagged.add_tags()
    tagged.tags.add(TIT2(encoding=3, text=track.name))
    tagged.tags.add(TPE1(encoding=3, text=track.artist))
    tagged.tags.add(TALB(encoding=3, text=track.album))
    tagged.save()


class TestRecorder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for module, name, filename in [
            (authentication, "PLAY_HISTORY_JSONL", "play_history.jsonl"),
            (authentication, "TRANSFER_HISTORY_JSONL", "transfer_history.jsonl"),
            (authentication, "LISTENING_DB", "listening.sqlite3"),
            (authentication, "FLOW_FEEDBACK_JSON", "feedback.json"),
            (settings_store, "SETTINGS_JSON", "settings.json"),
        ]:
            p = patch.object(module, name, self.root / filename)
            p.start()
            self.addCleanup(p.stop)
        self.insights = MusicInsights(JobJournal(self.root / "jobs.sqlite3"))
        self.addCleanup(self.insights.recorder.close)

    def test_opt_in_retry_pause_skip_revocation_and_flow(self):
        service = self.insights
        recorder = service.recorder
        clock = [0]
        recorder._clock = lambda: clock[0]
        track = song(source_path=str(self.root / "private.mp3"), img_url="https://host/image?token=test")
        service.start()
        recorder.begin(track)
        recorder.observe(track, 1000, 180000, 1)
        self.assertFalse(recorder.enabled)
        self.assertFalse(service.history.path.exists())
        service.set_recording(True)
        recorder.begin(track)
        for i in range(21):
            clock[0] = i
            recorder.observe(track, i * 1000, 180000, 1)
        recorder.boundary(save=True)
        recorder.begin(track, retry=True)
        for i in range(16):
            clock[0] = 80 + i
            recorder.observe(track, 90000 + i * 1000, 180000, 2)
        recorder.finish("next")
        recorder.finish("natural")
        recorder.begin(song("b"))
        for i in range(17):
            clock[0] += 1
            recorder.observe(song("b"), i * 1000, 180000, 3)
        recorder.checkpoint()
        service.set_recording(False)
        self.assertFalse(recorder.degraded)
        service.history.recover()
        entry, = service.listening_page()
        self.assertEqual((entry.played_ms, entry.covered_ms, entry.end_reason.value), (35000, 35000, "next"))
        self.assertNotIn("private.mp3", service.history.path.read_text("utf-8"))
        self.assertEqual(service.listening().plays, 1)
        self.assertEqual(service.activity(), [])
        with patch.object(favorites_store, "favorite_tracks_for_flow", return_value=[]):
            profile = service.catalog([track]).build().profile
            self.assertIn(recording_ref(track), profile.known_recordings)

    def test_erasure_cancels_queued_publication_and_active_checkpoint(self):
        from services.scrobbling import ScrobbleOutbox

        service = self.insights
        box = ScrobbleOutbox(service.imports, clock=lambda: 1000)
        box.set_enabled("lastfm", "acc", True)
        service.set_recording(True)
        recorder = service.recorder
        clock = [0]
        recorder._clock = lambda: clock[0]
        for i in range(2):
            recorder.begin(song(str(i)))
            attempt = recorder._attempt.attempt_id
            for sec in range(96):
                clock[0] += 1
                recorder.observe(song(str(i)), sec * 1000, 180000, i)
            if i == 0:
                first = attempt
                recorder.finish("next")
        with self.assertRaises(ValueError):
            service.delete_local_listens()
        service.delete_local_listens(start=datetime.now(timezone.utc) - timedelta(days=1))
        self.assertEqual(box.state("lastfm", "acc", first), "cancelled")
        self.assertTrue(recorder.enabled)
        recorder.close()
        self.assertEqual(service.history.recover(), 0)
        self.assertEqual(service.listening().attempts, 0)
        service.delete_local_listens(all_history=True)

    def test_external_permissions_do_not_leak_between_views(self):
        service = self.insights
        pair = ("lastfm", "acc")
        store = service.imports
        store.upsert_source(*pair, allow_stats=True)
        row = ExternalListen(*pair, recording_ref(song()), datetime.now(timezone.utc) - timedelta(days=1),
                             title="Tema", artist="A, B", album="Disco")
        store.import_events(*pair, [row])
        self.assertEqual(service.listening(source=pair).plays, 1)
        self.assertFalse(service.listening_page())
        with patch.object(favorites_store, "favorite_tracks_for_flow", return_value=[]):
            self.assertFalse(service.catalog([song()], external_source=pair).build().profile.known_recordings)
            store.upsert_source(*pair, allow_stats=False, allow_flow=True)
            self.assertEqual(service.listening(source=pair).attempts, 0)
            self.assertTrue(service.catalog([song()], external_source=pair).build().profile.known_recordings)


class TestHeadless(unittest.IsolatedAsyncioTestCase):
    async def test_library_details_expire_with_session_and_ignore_partial_results(self):
        from services.api_service import MusicApiService
        from core.models import PlaylistMeta

        service = MusicApiService({})
        self.addCleanup(service.cleanup_sessions)
        client = service._spotify
        key = ("Spotify", "source")
        marker = client.library_session
        meta = PlaylistMeta("Lista", source_total=1, read_complete=True)
        service._remember_detail(key, marker, meta, [song()])
        self.assertEqual(service.session_details()[key][0].id, "a")
        service._remember_detail(key, marker, replace(meta, read_complete=False), [song()])
        self.assertFalse(service.session_details())
        service._remember_detail(key, marker, meta, [song()])
        client.cleanup()
        service._remember_detail(key, marker, meta, [song()])
        self.assertFalse(service.session_details())

    async def test_credentials_and_storefront_are_not_account_ids(self):
        login = SimpleNamespace(logged_in=True)
        yt = SimpleNamespace(_ytm=object(), current_account_id=AsyncMock(return_value="UCverified"))
        api = SimpleNamespace(_spotify=SimpleNamespace(_sp_login=login), spotify_auth_error="",
                              _youtube=yt, youtube_auth_error="", apple_auth_error="")
        verifier = AccountVerifier(api)
        with patch.object(verifier, "_spotify_username", side_effect=["a", "b"]):
            self.assertEqual(await verifier.account_for("Spotify"), account_id_for("Spotify", "a"))
            api._spotify._sp_login = SimpleNamespace(logged_in=True)
            self.assertEqual(await verifier.account_for("Spotify"), account_id_for("Spotify", "b"))
        self.assertEqual(await verifier.account_for("YouTube Music"), account_id_for("YouTube Music", "UCverified"))
        self.assertIsNone(await verifier.account_for("Apple Music"))
        api._apple = SimpleNamespace(_am_headers={"media-user-token": "am-session-token"})
        self.assertEqual(
            await verifier.account_for("Apple Music"),
            account_id_for("Apple Music/library", "am-session-token"),
        )

    async def test_scheduler_sleeps_until_local_signal_and_cancels_cleanly(self):
        import asyncio
        from core.sync_runtime import watch_schedule

        checked = asyncio.Event()
        runner = SimpleNamespace(store=SimpleNamespace(links=lambda: []),
                                 schedule_changed=asyncio.Event(),
                                 run_due=AsyncMock(return_value=[]))
        runner.run_due.side_effect = lambda **_: checked.set()
        task = asyncio.create_task(watch_schedule(runner, None))
        try:
            await asyncio.sleep(0)
            runner.schedule_changed.set()
            await asyncio.wait_for(checked.wait(), timeout=3)
            runner.run_due.assert_awaited_once_with(while_open=True)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    async def test_only_due_platforms_are_initialized(self):
        link = SyncLink(PlaylistRef("Spotify", "a", "acc"), PlaylistRef("Spotify", "b", "acc"))
        runner = SimpleNamespace(store=SimpleNamespace(links=lambda: [link]),
                                 scheduled_links=AsyncMock(return_value=[link]),
                                 run_due=AsyncMock(return_value=[]))
        api = SimpleNamespace(init_spotify=AsyncMock())
        await run_scheduled(runner, api, dry_run=True, initialize=True)
        api.init_spotify.assert_awaited_once()
        runner.run_due.assert_awaited_once_with(dry_run=True, while_open=False, force=False)
        self.assertEqual(max(EXIT.values()), 40)

    def test_cli_no_jobs_does_not_start_flet(self):
        with tempfile.TemporaryDirectory() as folder:
            result = subprocess.run([sys.executable, "-B", "app.py", "--sync-once", "--dry-run"],
                                    cwd=Path(__file__).resolve().parents[1], text=True,
                                    capture_output=True, timeout=30,
                                    env=dict(os.environ, MELOMANIAC_CONFIG_DIR=folder))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"dry_run": True, "runs": []})
