import asyncio
import unittest
from unittest import mock

from core.library_models import LibraryLoadState
from services.library_state import LibraryState


class TestLibrarySyncCancellation(unittest.IsolatedAsyncioTestCase):
    async def test_cancelled_first_waiter_does_not_cancel_shared_sync(self):
        started = asyncio.Event()
        finish = asyncio.Event()

        async def list_playlists(_platform):
            started.set()
            await finish.wait()
            return []

        service = mock.Mock()
        service.list_library_playlists = mock.AsyncMock(side_effect=list_playlists)
        with mock.patch("services.library_state.load_library", return_value={}), \
             mock.patch("services.library_state.save_library"), \
             mock.patch("services.favorites_store.refresh_favorite_playlists"):
            lib = LibraryState(service)
            first = asyncio.create_task(lib.sync_source("Spotify"))
            await started.wait()
            self.assertEqual(lib.load_state("Spotify"), LibraryLoadState.LOADING)
            first.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await first
            second = asyncio.create_task(lib.sync_source("Spotify"))
            await asyncio.sleep(0)
            finish.set()
            self.assertEqual((await second).state, LibraryLoadState.READY)
            service.list_library_playlists.assert_awaited_once()
            self.assertEqual(lib._sync_inflight, {})

    async def test_direct_sync_cancellation_restores_state(self):
        started = asyncio.Event()

        async def list_playlists(_platform):
            started.set()
            await asyncio.Future()

        service = mock.Mock()
        service.list_library_playlists = list_playlists
        with mock.patch("services.library_state.load_library", return_value={}):
            lib = LibraryState(service)
            caller = asyncio.create_task(lib.sync_source("Spotify"))
            await started.wait()
            lib._sync_inflight["Spotify"].cancel()
            with self.assertRaises(asyncio.CancelledError):
                await caller
            self.assertEqual(lib.load_state("Spotify"), LibraryLoadState.IDLE)
            self.assertEqual(lib._sync_inflight, {})
