from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from core import insights, library_store
from core.library_models import PlaylistSummary
from core.models import PlaylistMeta, Track
from services import playlist_cache
from services.library_state import LibraryState


PLATFORM = "YouTube Music"


class LibraryService:
    def __init__(self):
        self.account = "first"
        self.marker = object()
        self.fetches = []

    async def library_account(self, platform):
        return self.account

    def known_library_account(self, platform):
        return self.account

    def library_session_marker(self, platform):
        return self.marker

    async def list_library_playlists(self, platform):
        return [PlaylistSummary(platform, key, key, track_count=1) for key in ("own", "other")]

    async def fetch_playlist(self, platform, playlist_id, *, use_cache, persist_cache):
        self.fetches.append((self.account, playlist_id))
        assert not use_cache and not persist_cache
        track = Track(f"{self.account}-{playlist_id}", "Track", "Artist", "", "", "", platform)
        return PlaylistMeta(playlist_id, read_complete=True, source_total=1,
                            can_edit=playlist_id == "own"), [track]


class TestLibraryPersistence(unittest.IsolatedAsyncioTestCase):
    async def test_offline_details_and_ownership_are_isolated_by_account(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(library_store, "LIBRARY_JSON", root / "library.json"))
        self.enterContext(patch.object(library_store, "ensure_config_dir"))
        self.enterContext(patch.object(playlist_cache, "LIBRARY_DETAIL_DIR", root / "details"))
        self.enterContext(patch("services.favorites_store.refresh_favorite_playlists"))
        self.enterContext(patch.object(insights, "list_local_manifests", return_value=[]))
        self.enterContext(patch.object(LibraryState, "local_folder_summaries", return_value=[]))
        self.enterContext(patch.object(LibraryState, "downloaded_playlist_summaries", return_value=[]))

        service = LibraryService()
        library = LibraryState(service)
        snapshot = await library.sync_source(PLATFORM)
        await library.hydrate_source(PLATFORM)
        await library.hydrate_source(PLATFORM)
        self.assertEqual(service.fetches, [("first", "own"), ("first", "other")])

        offline = LibraryState()
        own, other = offline.get_playlists(PLATFORM)
        self.assertTrue(own.is_owned)
        self.assertFalse(other.is_owned)
        meta, tracks = await offline.fetch_playlist_detail(other)
        self.assertTrue(meta.from_stale_cache)
        self.assertEqual(tracks[0].id, "first-other")
        groups, _ = insights.library_collections(for_flow=True)
        self.assertEqual([group.tracks[0].id for group in groups], ["first-own"])

        with patch.object(playlist_cache.CachedPlaylist, "is_fresh", return_value=False):
            await library.hydrate_source(PLATFORM)
            self.assertEqual(len(service.fetches), 4)

        original_load = playlist_cache.load

        def switch_on_read(*args, **kwargs):
            service.marker = object()
            return original_load(*args, **kwargs)

        with patch.object(playlist_cache, "load", side_effect=switch_on_read):
            with self.assertRaises(ValueError):
                await library.fetch_playlist_detail(own)

        async def partial(*args, **kwargs):
            return PlaylistMeta("partial", read_complete=False), [Track("p", "P", "A", "", "", "", PLATFORM)]

        with patch.object(service, "fetch_playlist", side_effect=partial):
            meta, tracks = await library.fetch_playlist_detail(own, refresh=True)
            self.assertTrue(meta.from_stale_cache)
            self.assertEqual(tracks[0].id, "first-own")
            unknown = PlaylistSummary(PLATFORM, "partial", "partial")
            meta, tracks = await library.fetch_playlist_detail(unknown)
            self.assertEqual(tracks[0].id, "p")
            self.assertIsNone(playlist_cache.load(PLATFORM, "partial", account_ref="first"))

        service.account = "second"
        service.marker = object()
        service.has_library_session = lambda _: True
        await library.ensure_synced(PLATFORM)
        with self.assertRaises(ValueError):
            await library.fetch_playlist_detail(snapshot.items[0])
        await library.hydrate_source(PLATFORM)
        offline = LibraryState()
        _, tracks = await offline.fetch_playlist_detail(offline.get_playlists(PLATFORM)[0])
        self.assertEqual(tracks[0].id, "second-own")
        self.assertEqual(library_store.load_library_account(PLATFORM, "first").items[0].id, "own")
