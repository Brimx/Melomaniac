import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from services.tray_runtime import TrayRuntime, next_due, stop_running_tray


class HandoffTest(unittest.IsolatedAsyncioTestCase):
    async def test_notify_only_new_downloads_before_detaching(self):
        from types import SimpleNamespace
        from services.desktop_tray import wait_for_handoff

        process = SimpleNamespace(stdin=Mock(), stdout=asyncio.StreamReader())
        state = SimpleNamespace(download_done=["old"])

        async def finish():
            state.download_done.append("new")

        state._download_task = asyncio.create_task(finish())
        self.assertEqual(await wait_for_handoff(process, state), "detach")
        process.stdin.write.assert_called_once_with(b"completed 1\n")
        self.assertEqual(await wait_for_handoff(process, state), "detach")
        process.stdin.write.assert_called_once()


class TrayRuntimeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name)
        self.database = self.config / "jobs.sqlite3"

    def test_due_query_ignores_disabled_and_startup_only_links(self):
        self.assertIsNone(next_due(self.database))
        self.assertFalse(self.database.exists())
        with closing(sqlite3.connect(self.database)) as db, db:
            db.execute("CREATE TABLE sync_links (payload TEXT NOT NULL)")
            db.executemany("INSERT INTO sync_links VALUES (?)", [
                (json.dumps(dict(enabled=True, while_open=False, next_due=1)),),
                (json.dumps(dict(enabled=False, while_open=True, next_due=2)),),
                (json.dumps(dict(enabled=True, while_open=True, next_due=3)),),
                (json.dumps(dict(enabled=True, while_open=True, next_due=4)),),
            ])
        self.assertEqual(next_due(self.database), 3)

    @patch("services.tray_runtime.subprocess.Popen")
    @patch("services.tray_runtime.subprocess.run")
    def test_external_open_waits_for_active_worker_and_releases_lock(self, run, popen):
        started, finish, exited = Event(), Event(), Event()

        def work(*args, **kwargs):
            started.set()
            finish.wait(5)

        run.side_effect = work
        tray = TrayRuntime(self.config, ["melomaniac"], on_exit=exited.set)
        self.assertTrue(tray.start())
        try:
            second = TrayRuntime(self.config, ["melomaniac"])
            self.assertFalse(second.start())
            second.join()
            tray.sync_now()
            self.assertTrue(started.wait(3))
            self.assertFalse(stop_running_tray(self.config, downloads=True))
            popen.assert_not_called()
            finish.set()
            self.assertTrue(exited.wait(3))
            self.assertTrue(stop_running_tray(self.config))
            self.assertEqual(run.call_args.args[0], ["melomaniac", "--sync-once", "--while-open", "--force"])
            self.assertEqual(popen.call_args.args[0], ["melomaniac", "--show-downloads"])
        finally:
            finish.set()
            tray.stop()
            tray.join()

    @patch("services.tray_runtime.subprocess.run")
    def test_paused_worker_exits_without_syncing(self, run):
        tray = TrayRuntime(self.config, ["melomaniac"])
        self.assertTrue(tray.start())
        tray.set_paused(True)
        tray.sync_now()
        tray.stop()
        tray.join()
        run.assert_not_called()

    @patch("services.tray_runtime.subprocess.run")
    @patch("services.tray_runtime.next_due", return_value=0)
    def test_overdue_schedule_starts_periodic_worker(self, due, run):
        scheduled = Event()
        run.return_value.stdout = b'{"runs":[{"downloaded":2},{"counts":{"confirmed":88}}]}'
        notice = Mock(side_effect=lambda key, **kw: scheduled.set() if kw else None)
        tray = TrayRuntime(self.config, ["melomaniac"], notify=notice)
        self.assertTrue(tray.start())
        try:
            self.assertTrue(scheduled.wait(3))
            notice.assert_any_call("config.tray.started")
            notice.assert_called_with("config.tray.completed", count=2)
            self.assertEqual(run.call_args.args[0], ["melomaniac", "--sync-once", "--while-open"])
        finally:
            tray.stop()
            tray.join()

    @patch("services.tray_runtime._online", side_effect=[False, True])
    @patch("services.tray_runtime._RETRY_SECONDS", 0)
    @patch("services.tray_runtime.subprocess.run")
    def test_background_start_waits_for_network_and_runs_startup_links_once(self, run, online):
        ran = Event()
        run.return_value.stdout = b""
        run.side_effect = lambda *a, **k: (ran.set(), Mock(stdout=b""))[1]
        tray = TrayRuntime(self.config, ["melomaniac"], startup=True)
        self.assertTrue(tray.start())
        try:
            self.assertTrue(ran.wait(3))
        finally:
            tray.stop()
            tray.join()
        self.assertEqual(online.call_count, 2)
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0], ["melomaniac", "--sync-once"])

    def test_second_background_resident_exits(self):
        from services.desktop_tray import Tray

        first, second = (Tray(self.config, background=True) for _ in range(2))
        for tray in (first, second):
            tray.runtime._startup = False
            tray.stop = Mock()
        first.ready()
        try:
            self.assertFalse(first.attached)
            second.ready()
            self.assertTrue(second.attached)
            second.stop.assert_called()
        finally:
            first.runtime.stop()
            first.runtime.join()
