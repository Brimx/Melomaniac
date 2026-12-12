import asyncio
import unittest
from unittest.mock import AsyncMock, MagicMock, call

from core.models import TransferState
from ui.mobile.background_jobs import BackgroundJobs


class BackgroundJobsTest(unittest.IsolatedAsyncioTestCase):
    async def test_hidden_start_waits_for_resume_then_shares_service(self):
        state = MagicMock(download_state=TransferState.RUNNING, transfer_state=TransferState.DONE)
        page = MagicMock(app_visible=False)
        send = AsyncMock(return_value=True)
        jobs = BackgroundJobs(state, page, send)
        try:
            await asyncio.sleep(0)
            send.assert_not_awaited()
            page.app_visible = True
            jobs.changed()
            for _ in range(10):
                await asyncio.sleep(0)
            send.assert_awaited_once_with("start")
            page.app_visible = False
            state.transfer_state = TransferState.RUNNING
            state.download_state = TransferState.DONE
            jobs.changed()
            for _ in range(10):
                await asyncio.sleep(0)
            send.assert_awaited_once_with("start")
            state.transfer_state = TransferState.DONE
            jobs.changed()
            for _ in range(10):
                await asyncio.sleep(0)
            self.assertEqual(send.await_args_list, [call("start"), call("stop")])
        finally:
            await jobs.close()

    async def test_denial_does_not_restart_in_loop(self):
        state = MagicMock(download_state=TransferState.RUNNING, transfer_state=TransferState.DONE)
        send = AsyncMock(return_value=False)
        jobs = BackgroundJobs(state, MagicMock(app_visible=True), send)
        for _ in range(5):
            jobs.changed()
            await asyncio.sleep(0)
        await jobs.close()
        send.assert_awaited_once_with("start")
