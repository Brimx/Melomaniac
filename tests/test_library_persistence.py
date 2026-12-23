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
    async def test_flow_learns_from_owned_spotify_but_still_excludes_library_songs(self):
        from core.library_models import LibrarySnapshot
        from services import favorites_store
        from services.flow import FlowService

        def song(key, name, platform=PLATFORM):
            return Track(key, name, "Artist", name, "3:00", "", platform)

        playlists = {
            PLATFORM: [PlaylistSummary(PLATFORM, "own", "Own", is_owned=True, account_ref="a"),
                       PlaylistSummary(PLATFORM, "foreign", "Other", is_owned=False, account_ref="a")],
            "Spotify": [PlaylistSummary("Spotify", "sp", "Saved", is_owned=True, account_ref="b")],
        }
        snapshots = {p: LibrarySnapshot(p, items=rows, account_ref=rows[0].account_ref)
                     for p, rows in playlists.items()}
        details = {(p, r.id): [song(r.id, r.name, p)] for p, rows in playlists.items() for r in rows}
        from types import SimpleNamespace

        def _cached(platform, playlist_id, *, account_ref=""):
            tracks = details.get((platform, playlist_id))
            return SimpleNamespace(tracks=tracks) if tracks is not None else None

        self.enterContext(patch.object(library_store, "load_library", return_value=snapshots))
        self.enterContext(patch.object(playlist_cache, "load", side_effect=_cached))
        self.enterContext(patch.object(insights, "list_local_manifests", return_value=[]))
        self.enterContext(patch.object(LibraryState, "local_folder_summaries", return_value=[]))
        self.enterContext(patch.object(LibraryState, "downloaded_playlist_summaries", return_value=[]))
        self.enterContext(patch("services.settings_store.playlist_profile_inclusion", return_value=None))
        self.enterContext(patch.object(favorites_store, "favorite_tracks_for_flow", return_value=[]))
        self.enterContext(patch.object(favorites_store, "favorite_tracks_for_exclusion", return_value=[]))
        service = insights.MusicInsights(None, session_details=lambda: details)
        service.flow = FlowService(Path(self.enterContext(TemporaryDirectory())) / "feedback.json")
        candidates = [song("new" + name, name) for name in ("Own", "Other", "Saved", "Fresh")]
        catalog = service.catalog(extra_candidates=candidates, seeds=[song("seed", "Seed")], use_local=False)
        self.assertEqual([r.track.name for r in catalog.build().songs], ["Fresh"])
        self.assertEqual({a.track.name for a in catalog.profile.affinities}, {"Seed", "Own", "Saved"})

    async def test_flow_includes_spotify_collections_without_library_tracks_argument(self):
        from core.library_models import LibrarySnapshot
        from services import favorites_store

        spotify_track = Track("sp1", "Spotify Song", "Spotify Artist", "Album", "3:00", "", "Spotify")
        summary = PlaylistSummary(
            "Spotify", "sp-own", "Spotify Owned", is_owned=True, account_ref="spotify-account",
        )
        snapshots = {
            "Spotify": LibrarySnapshot("Spotify", items=[summary], account_ref="spotify-account"),
        }
        from types import SimpleNamespace

        self.enterContext(patch.object(library_store, "load_library", return_value=snapshots))
        self.enterContext(patch.object(
            playlist_cache, "load",
            return_value=SimpleNamespace(tracks=[spotify_track]),
        ))
        self.enterContext(patch.object(insights, "list_local_manifests", return_value=[]))
        self.enterContext(patch.object(LibraryState, "local_folder_summaries", return_value=[]))
        self.enterContext(patch.object(LibraryState, "downloaded_playlist_summaries", return_value=[]))
        self.enterContext(patch("services.settings_store.playlist_profile_inclusion", return_value=None))
        self.enterContext(patch.object(favorites_store, "favorite_tracks_for_flow", return_value=[]))
        self.enterContext(patch.object(favorites_store, "favorite_tracks_for_exclusion", return_value=[]))
        service = insights.MusicInsights(
            None, session_details=lambda: {("Spotify", "sp-own"): [spotify_track]},
        )

        groups, _ = insights.library_collections(for_flow=True)
        self.assertEqual([group.platform for group in groups], ["Spotify"])
        self.assertEqual([track.id for track in groups[0].tracks], ["sp1"])

        profile_playlists = service.flow_profile_playlists()
        self.assertEqual([(item.id, included) for item, included in profile_playlists],
                         [("sp-own", True)])
        # Estadísticas/inventario siguen sin derivar del catálogo remoto de Spotify.
        stats_groups, _ = insights.library_collections(verified_details={("Spotify", "sp-own"): [spotify_track]})
        self.assertEqual(stats_groups, [])

    async def test_remote_copy_requires_a_complete_refresh(self):
        from unittest.mock import AsyncMock
        from engine.local_manifests import load_local_manifest

        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(library_store, "LIBRARY_JSON", root / "library.json"))
        self.enterContext(patch.object(library_store, "ensure_config_dir"))
        self.enterContext(patch.object(playlist_cache, "LIBRARY_DETAIL_DIR", root / "details"))
        self.enterContext(patch("services.favorites_store.refresh_favorite_playlists"))
        self.enterContext(patch("engine.local_manifests.LOCAL_PLAYLISTS_DIR", root / "copies"))
        service = LibraryService()
        library = LibraryState(service)
        summary = (await library.sync_source(PLATFORM)).items[0]
        saved = await library.import_summary_as_manifest(summary)
        changed = Track("new", "New", "Artist", "", "", "", PLATFORM)
        meta = PlaylistMeta(summary.id, read_complete=False, source_total=2)
        service.fetch_playlist = AsyncMock(return_value=(meta, [changed]))
        await library.fetch_playlist_detail(summary, refresh=True)
        self.assertEqual(load_local_manifest(saved.path).tracks[0].id, saved.tracks[0].id)
        meta.read_complete = True
        meta.source_total = 1
        await library.fetch_playlist_detail(summary, refresh=True)
        self.assertEqual(load_local_manifest(saved.path).tracks[0].id, "new")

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
