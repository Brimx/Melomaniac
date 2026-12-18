import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from services.favorite_sources import (
    APPLE_CSV, APPLE_MUSIC, SPOTIFY, SPOTIFY_EXPORT, FavoritePlaylistUnavailable,
    load_direct_favorites, load_favorite_file, load_youtube_favorites,
    verify_direct_favorite_account, verify_youtube_favorite_account,
)
from services.platforms.apple import AppleClient
from services.platforms.spotify import SpotifyClient


class FavoriteFileTest(unittest.TestCase):
    def test_spotify_reads_only_saved_catalog_tracks_and_scopes_the_alias(self):
        spotify_id = "A" * 22
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "YourLibrary.json"
            path.write_text(json.dumps({
                "tracks": [
                    {"track": "Song", "artist": "Artist", "uri": f"spotify:track:{spotify_id}"},
                    {"track": "Episode", "artist": "Host", "uri": f"spotify:episode:{spotify_id}"},
                ],
                "albums": [{"artist": "Artist", "album": "Album"}],
            }), encoding="utf-8")
            one = load_favorite_file(SPOTIFY_EXPORT, "Uno", str(path))
            two = load_favorite_file(SPOTIFY_EXPORT, "Dos", str(path))
        self.assertEqual([track.id for track in one.tracks], [spotify_id])
        self.assertEqual(one.skipped, 1)
        self.assertNotEqual(one.account_ref, two.account_ref)
        self.assertNotIn("Uno", one.account_ref)

    def test_apple_requires_explicit_mark_per_row(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "favorites.csv"
            path.write_text("Title;Artist;Favorite;ISRC\nSaved;Band;true;USAAA1200001\nOther;Band;false;\nUnknown;Band;;\n",
                            encoding="utf-8-sig")
            batch = load_favorite_file(APPLE_CSV, "Alias", str(path))
            self.assertEqual([(track.name, track.isrc) for track in batch.tracks], [("Saved", "USAAA1200001")])
            self.assertEqual(batch.skipped, 2)
            path.write_text("Title,Artist\nOther,Band\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_favorite_file(APPLE_CSV, "Alias", str(path))


class FavoriteYouTubeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.liked = Mock(return_value={"tracks": [
            {"videoId": "abcdefghijk", "title": "Saved", "artists": [{"name": "Band"}]},
            {"videoId": None, "title": "Unavailable", "artists": []},
        ]})
        self.client = SimpleNamespace(
            _ytm=SimpleNamespace(get_liked_songs=self.liked), library_session=object(),
            current_account_id=AsyncMock(return_value="UC" + "a" * 22),
        )
        self.service = SimpleNamespace(_youtube=self.client, youtube_auth_error="")

    async def test_lists_all_likes_and_checks_same_account_again_at_confirmation(self):
        batch = await load_youtube_favorites(self.service)
        self.liked.assert_called_once_with(limit=None)
        self.assertEqual(self.client.current_account_id.await_count, 2)
        self.assertEqual([track.name for track in batch.tracks], ["Saved"])
        self.assertEqual(batch.skipped, 1)
        await verify_youtube_favorite_account(self.service, batch)
        self.client.current_account_id.return_value = "UC" + "b" * 22
        with self.assertRaises(PermissionError):
            await verify_youtube_favorite_account(self.service, batch)

    async def test_rejects_unverified_account_without_fetching_likes(self):
        self.client.current_account_id.return_value = None
        with self.assertRaises(PermissionError):
            await load_youtube_favorites(self.service)
        self.liked.assert_not_called()

    async def test_rejects_incomplete_youtube_snapshot(self):
        self.liked.return_value["trackCount"] = 12
        with self.assertRaises(ValueError):
            await load_youtube_favorites(self.service)


class DirectFavoritesTest(unittest.IsolatedAsyncioTestCase):
    def test_spotify_collection_is_read_only_and_incomplete_reads_fail(self):
        spotify = SpotifyClient()
        login = SimpleNamespace(logged_in=True)
        spotify._sp_login = login
        with self.assertRaises(PermissionError):
            spotify.add_verified_tracks("collection:tracks", ["track"], login)
        self.assertFalse(spotify.delete_playlist("collection:tracks")[0])
        spotify._spotify_favorite_page = Mock(return_value={"totalCount": 1, "items": []})
        with self.assertRaises(ValueError):
            spotify._spotify_favorite_tracks(login, spotify.library_session)

    async def test_spotify_pages_saved_tracks_and_checks_account_again(self):
        spotify = SpotifyClient()
        spotify._sp_login = SimpleNamespace(logged_in=True)
        saved_id = "A" * 22
        saved = {"track": {"_uri": f"spotify:track:{saved_id}", "data": {
            "name": "Saved", "artists": {"items": [{"profile": {"name": "Band"}}]},
            "duration": {"totalMilliseconds": 125000}, "albumOfTrack": {"name": "Album"},
        }}}
        spotify._spotify_favorite_page = Mock(side_effect=[
            {"totalCount": 2, "items": [saved]}, {"totalCount": 2, "items": [{"track": None}]},
        ])
        service = SimpleNamespace(_spotify=spotify, spotify_auth_error="")
        with patch("services.sync_identity.AccountVerifier._spotify_username",
                   side_effect=["first", "first", "second"]):
            batch = await load_direct_favorites(service, SPOTIFY)
            with self.assertRaises(PermissionError):
                await verify_direct_favorite_account(service, batch)
        self.assertEqual([(track.id, track.duration_ms) for track in batch.tracks], [(saved_id, 125000)])
        self.assertEqual(batch.skipped, 1)
        self.assertNotIn("first", batch.account_ref)
        self.assertEqual([call.args[1] for call in spotify._spotify_favorite_page.call_args_list], [0, 1])

    async def test_apple_paginates_read_only_and_preserves_catalog_isrc(self):
        requests = []
        listing_path = "/v1/me/library/playlists"
        track_path = listing_path + "/p.favorites/tracks"

        def fetch(request):
            requests.append(request)
            attrs = {"name": "Canciones favoritas", "canEdit": request.url.path != listing_path}
            if request.url.path == listing_path:
                return httpx.Response(200, json={"data": [
                    {"id": "p.regular", "type": "library-playlists", "attributes": {**attrs, "canEdit": True}},
                    {"id": "p.favorites", "type": "library-playlists", "attributes": attrs},
                ]})
            self.assertEqual(request.url.path, track_path)
            self.assertEqual(request.url.params["include"], "catalog")
            if "offset" in request.url.params:
                return httpx.Response(200, json={"data": [{"type": "library-music-videos"}]})
            return httpx.Response(200, json={"data": [{
                "id": "i.local", "type": "library-songs", "attributes": {"name": "Saved", "artistName": "Band"},
                "relationships": {"catalog": {"data": [
                    {"id": "123", "type": "songs", "attributes": {"isrc": "USAAA1200001"}},
                ]}},
            }], "next": track_path + "?offset=1"})

        with httpx.Client(transport=httpx.MockTransport(fetch)) as transport:
            apple = AppleClient(transport)
            apple._am_rate_limiter.wait_turn = Mock()
            apple._am_headers = {"media-user-token": "mock-token"}
            service = SimpleNamespace(_apple=apple, apple_auth_error="")
            batch = await load_direct_favorites(service, APPLE_MUSIC)
            await verify_direct_favorite_account(service, batch)
            apple.library_session = object()
            with self.assertRaises(PermissionError):
                await verify_direct_favorite_account(service, batch)
        self.assertEqual([(track.id, track.isrc) for track in batch.tracks], [("123", "USAAA1200001")])
        self.assertEqual(batch.skipped, 1)
        self.assertTrue(all(request.method == "GET" for request in requests))
        self.assertEqual([request.url.path for request in requests],
                         [listing_path, track_path, track_path, listing_path, listing_path])

    async def test_apple_with_no_verified_favorites_does_not_read_tracks(self):
        apple = SimpleNamespace(_am_headers={"mock": "value"}, library_session=object(),
                                _apple_favorite_playlist=Mock(return_value=""),
                                _apple_favorite_tracks=Mock())
        service = SimpleNamespace(_apple=apple, apple_auth_error="")
        with self.assertRaises(FavoritePlaylistUnavailable):
            await load_direct_favorites(service, APPLE_MUSIC)
        apple._apple_favorite_tracks.assert_not_called()
