from __future__ import annotations

import errno
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core.download_flow import _file_digest, _publish_exclusively, _run_durable_download
from core.jobs import JobJournal, track_snapshot
from core.models import SearchResult, Track
from core.state import AppState
from engine.downloader import DownloadResult


def _track():
    return Track("source", "Pista", "Artista", "", "", "https://cover.invalid",
                 "Spotify", source_url="https://signed.invalid?token=secret")


class JournalRecoveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        self.journal = JobJournal(self.directory / "jobs.sqlite3")

    def test_claim_is_exclusive_and_released(self):
        with self.journal.claim("same") as first, self.journal.claim("same") as second:
            self.assertTrue(first)
            self.assertFalse(second)
        with self.journal.claim("same") as available:
            self.assertTrue(available)

    async def test_download_is_restored_paused_without_urls(self):
        ctx = {"destination_dir": str(self.directory), "playlist_name": "Lista",
               "platform": "Spotify", "format": "mp3"}
        job_id = self.journal.create("download", {
            "track": track_snapshot(_track()), "context": ctx, "video_id": "pinned",
        })
        self.journal.update(job_id, "running")
        state = AppState(service=None, job_journal=self.journal)
        await state.load_recoverable_jobs()
        self.assertTrue(state.download_paused)
        self.assertEqual(state.download_items[0]["status"], "paused")
        self.assertNotIn("secret", str(self.journal.get(job_id)))

    def test_download_reconciles_publication_after_interruption(self):
        target = self.directory
        job_id = self.journal.create("download", {"video_id": "pinned"})
        published = target / "Pista.mp3"
        staging = target / ".melomaniac-jobs" / job_id
        staging.mkdir(parents=True)
        staged = staging / published.name
        staged.write_bytes(b"verified")
        program = """
import os
import sys
from pathlib import Path
from core.jobs import JobJournal

db, job, source, target = sys.argv[1:]
JobJournal(Path(db)).update(job, "prepared", staged_name=Path(source).name, final_path=target)
os.link(source, target)
os._exit(17)
"""
        interrupted = subprocess.run(
            [sys.executable, "-B", "-c", program, str(self.journal.path), job_id,
             str(staged), str(published)],
            timeout=5,
            check=False,
        )
        self.assertEqual(interrupted.returncode, 17)
        signal = threading.Event()
        with patch("engine.downloader.download_audio") as download:
            result = _run_durable_download(self.journal, job_id, _track(), target,
                                           download, signal, signal)
        download.assert_not_called()
        self.assertEqual(result.path, str(published))
        self.assertEqual(self.journal.get(job_id)[0], "confirmed")
        self.assertEqual(published.read_bytes(), b"verified")

    def test_download_collision_keeps_unrelated_file(self):
        target = self.directory
        job_id = self.journal.create("download", {"video_id": "pinned"})
        existing = target / "Pista.mp3"
        existing.write_bytes(b"other file")

        def download(track, *, staging_dir, **kwargs):
            staging_dir.mkdir(parents=True)
            staged = staging_dir / existing.name
            staged.write_bytes(b"verified")
            return DownloadResult(True, path=str(staged))

        signal = threading.Event()
        result = _run_durable_download(self.journal, job_id, _track(), target,
                                       download, signal, signal, skip_existing=False)
        self.assertEqual(existing.read_bytes(), b"other file")
        self.assertEqual(Path(result.path).read_bytes(), b"verified")

    @unittest.skipUnless(sys.platform in ("win32", "linux"), "Prueba de publicación mediante rename exclusivo")
    def test_download_renamed_without_hard_links_is_recovered_with_sidecar(self):
        target = self.directory
        job_id = self.journal.create("download", {"video_id": "pinned"})
        published = target / "Pista.mp3"
        staging = target / ".melomaniac-jobs" / job_id
        staging.mkdir(parents=True)
        staged = staging / published.name
        staged.write_bytes(b"verified")
        staged.with_suffix(".lrc").write_bytes(b"lyrics")
        self.journal.update(job_id, "prepared", staged_name=staged.name,
                            final_path=str(published), digest=_file_digest(staged))
        signal = threading.Event()
        with patch("os.link", side_effect=PermissionError(errno.EPERM, "hard link unavailable")), patch(
            "engine.downloader.download_audio",
        ) as download:
            _publish_exclusively(staged, published)
            self.assertFalse(staged.exists())
            result = _run_durable_download(self.journal, job_id, _track(), target,
                                           download, signal, signal)
        download.assert_not_called()
        self.assertEqual(result.path, str(published))
        self.assertEqual(self.journal.get(job_id)[0], "confirmed")
        self.assertEqual(published.with_suffix(".lrc").read_bytes(), b"lyrics")

    async def test_unknown_remote_identity_never_retries_create(self):
        job_id = self.journal.create("transfer", {
            "started_at": "", "title": "Lista", "description": "", "destination": "YouTube Music",
            "tracks": [track_snapshot(_track())], "intent": [{"ordinal": 0, "destination_id": "video"}],
        })
        self.journal.update(job_id, "submitted", attempt=1)
        service = SimpleNamespace(create_playlist=AsyncMock())
        state = AppState(service, job_journal=self.journal)
        await state.load_recoverable_jobs()
        await state.resume_transfer(job_id)
        service.create_playlist.assert_not_awaited()
        self.assertTrue(state.last_report.verification_pending)

    async def test_resume_pre_submission_reuses_snapshot_and_keeps_occurrences(self):
        original = _track()
        job_id = self.journal.create("transfer", {
            "started_at": "", "title": "Original", "description": "", "destination": "Spotify",
            "tracks": [track_snapshot(original)] * 2,
        })
        self.journal.update(job_id, "running")

        async def create(destination, title, ids, description, *, on_created):
            self.assertEqual(self.journal.get(job_id)[0], "submitted")
            self.assertEqual((destination, title, ids), ("Spotify", "Original", ["match", "match"]))
            on_created("created")
            return True, "created", 2, []

        service = SimpleNamespace(search_cache={}, mark_search_cache_dirty=lambda: None,
                                  create_playlist=AsyncMock(side_effect=create),
                                  save_search_cache=lambda: None)
        state = AppState(service, job_journal=self.journal)
        state.playlist_name = "Otra selección"
        state.tracks = [Track("different", "Otra", "Otro", "", "", "", "Spotify")]
        with patch.object(state._transfer_runner, "_ensure_auth", return_value=True), patch(
            "core.transfer_flow.search_with_rate_limit_backoff", return_value=SearchResult("match"),
        ), patch("core.transfer_flow.TRANSFER_HISTORY_JSONL", self.directory / "report.jsonl"):
            await state.resume_transfer(job_id)
        phase, snapshot = self.journal.get(job_id)
        self.assertEqual(phase, "confirmed")
        self.assertEqual(snapshot["playlist_id"], "created")
        self.assertEqual([item["ordinal"] for item in snapshot["intent"]], [0, 1])
        self.assertEqual(state.tracks[0].id, "different")

    async def test_known_remote_order_and_multiplicity_are_required(self):
        job_id = self.journal.create("transfer", {
            "started_at": "", "title": "Lista", "description": "", "destination": "Spotify",
            "tracks": [track_snapshot(_track())] * 2,
            "intent": [{"ordinal": index, "destination_id": "source"} for index in range(2)],
        })
        self.journal.update(job_id, "submitted", playlist_id="remota")
        service = SimpleNamespace(read_playlist_ids=AsyncMock(side_effect=[
            ["different"], ["source", "source"],
        ]), create_playlist=AsyncMock())
        state = AppState(service, job_journal=self.journal)
        with patch.object(state._transfer_runner, "_ensure_auth", return_value=True):
            await state.resume_transfer(job_id)
            self.assertTrue(state.last_report.verification_pending)
            await state.resume_transfer(job_id)
        service.create_playlist.assert_not_awaited()
        service.read_playlist_ids.assert_awaited_with("Spotify", "remota")
        self.assertEqual(state.last_report.confirmed, 2)
        self.assertEqual(self.journal.get(job_id)[0], "confirmed")
