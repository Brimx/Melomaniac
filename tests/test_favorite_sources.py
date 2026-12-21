import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx

from core.models import Track
from services import favorites_store
from services.favorite_sources import (
    ALL_CONNECTED, APPLE_CSV, APPLE_MUSIC, SPOTIFY, SPOTIFY_EXPORT, YOUTUBE_MUSIC,
    FavoritePlaylistUnavailable, FavoriteSourceBatch, connected_direct_sources,
    load_all_connected_favorites, load_direct_favorites, load_favorite_file,
    load_youtube_favorites, verify_direct_favorite_account, verify_youtube_favorite_account,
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


class AllConnectedFavoritesTest(unittest.IsolatedAsyncioTestCase):
    def _service(self, *, spotify=False, youtube=False, apple=False, errors=()):
        return SimpleNamespace(
            _spotify=SimpleNamespace(_sp_login=SimpleNamespace(logged_in=True) if spotify else None,
                                     library_session=object()),
            _youtube=SimpleNamespace(_ytm=SimpleNamespace(get_liked_songs=Mock()) if youtube else None,
                                     library_session=object()),
            _apple=SimpleNamespace(_am_headers={"media-user-token": "t"} if apple else None,
                                   library_session=object()),
            spotify_auth_error="err" if SPOTIFY in errors else "",
            youtube_auth_error="err" if YOUTUBE_MUSIC in errors else "",
            apple_auth_error="err" if APPLE_MUSIC in errors else "",
        )

    def test_connected_direct_sources_detects_zero_one_and_multiple(self):
        self.assertEqual(connected_direct_sources(None), [])
        self.assertEqual(connected_direct_sources(self._service()), [])
        self.assertEqual(connected_direct_sources(self._service(youtube=True)), [YOUTUBE_MUSIC])
        self.assertEqual(
            connected_direct_sources(self._service(spotify=True, youtube=True, apple=True)),
            [SPOTIFY, YOUTUBE_MUSIC, APPLE_MUSIC],
        )
        self.assertEqual(
            connected_direct_sources(self._service(spotify=True, youtube=True, apple=True, errors=(APPLE_MUSIC,))),
            [SPOTIFY, YOUTUBE_MUSIC],
        )
        self.assertEqual(ALL_CONNECTED, "all-connected")

    async def test_load_all_connected_returns_all_valid_batches(self):
        service = self._service(spotify=True, youtube=True, apple=True)
        batches_by_source = {
            SPOTIFY: FavoriteSourceBatch(SPOTIFY, "sp-ref", (Track("sp1", "Song", "Artist", "", "", "", "Spotify"),), 0),
            YOUTUBE_MUSIC: FavoriteSourceBatch(YOUTUBE_MUSIC, "yt-ref", (Track("yt1", "Song", "Artist", "", "", "", "YouTube Music"),), 1),
            APPLE_MUSIC: FavoriteSourceBatch(APPLE_MUSIC, "am-ref", (Track("am1", "Song", "Artist", "", "", "", "Apple Music"),), 0),
        }

        async def fake_load(_service, source):
            return batches_by_source[source]

        with patch("services.favorite_sources.load_direct_favorites", side_effect=fake_load):
            result = await load_all_connected_favorites(service)

        self.assertEqual([b.source for b in result.batches], [SPOTIFY, YOUTUBE_MUSIC, APPLE_MUSIC])
        self.assertEqual(result.errors, ())

    async def test_load_all_connected_tolerates_partial_platform_failure(self):
        service = self._service(spotify=True, youtube=True, apple=True)

        async def fake_load(_service, source):
            if source == APPLE_MUSIC:
                raise FavoritePlaylistUnavailable("no playlist")
            return FavoriteSourceBatch(source, f"{source}-ref", (), 0)

        with patch("services.favorite_sources.load_direct_favorites", side_effect=fake_load):
            result = await load_all_connected_favorites(service)

        self.assertEqual([b.source for b in result.batches], [SPOTIFY, YOUTUBE_MUSIC])
        self.assertEqual(result.errors, ((APPLE_MUSIC, "apple_unavailable"),))

    def test_applying_multiple_platform_batches_deduplicates_without_losing_versions(self):
        studio_sp = Track("sp1", "Song", "Artist", "Album", "3:00", "", "Spotify",
                          duration_ms=180000, isrc="USRC17607839")
        studio_yt = Track("yt1", "Song", "Artist", "Album", "3:00", "", "YouTube Music",
                          duration_ms=181000, isrc="us-rc1-76-07839")
        live_am = Track("am1", "Song (en vivo)", "Artist", "Live", "3:00", "", "Apple Music",
                        duration_ms=180000, isrc="USRC17607839")
        batches = (
            FavoriteSourceBatch(SPOTIFY, "sp-ref", (studio_sp,), 0),
            FavoriteSourceBatch(YOUTUBE_MUSIC, "yt-ref", (studio_yt,), 0),
            FavoriteSourceBatch(APPLE_MUSIC, "am-ref", (live_am,), 0),
        )
        with tempfile.TemporaryDirectory() as directory:
            fav_path = Path(directory) / "favorites.json"
            with patch.object(favorites_store, "FAVORITES_JSON", fav_path), \
                    patch.object(favorites_store, "ensure_config_dir", lambda: None):
                favorites_store._CACHE = None
                try:
                    for item in batches:
                        favorites_store.apply_favorite_import(item.source, item.account_ref, item.tracks)
                    entries = favorites_store.list_favorite_tracks()
                finally:
                    favorites_store._CACHE = None

        self.assertEqual(len(entries), 2)
        self.assertEqual({e["id"] for e in entries}, {"sp1", "am1"})
        studio_entry = next(e for e in entries if e["id"] == "sp1")
        self.assertEqual({p["source"] for p in studio_entry["provenance"]}, {SPOTIFY, YOUTUBE_MUSIC})

    def test_platform_select_expand_placeholder_and_disabled(self):
        from ui.components.widgets import platform_select
        from ui.theme.icons import PIcons
        from ui.theme.tokens import BORDER_CONTROL, BORDER_MUTED, TEXT_MUTED

        opts = [("sp", "Spotify", PIcons.SPOTIFY_LOGO), ("yt", "YouTube Music", PIcons.YOUTUBE_LOGO)]
        empty = platform_select(opts, None, lambda _k: None, label="ORIGEN", expand=True, placeholder="Elegir...")
        row = empty.content.content
        self.assertFalse(row.tight)
        self.assertTrue(row.controls[2].expand)
        self.assertEqual(row.controls[2].value, "Elegir...")
        self.assertEqual(row.controls[2].color, TEXT_MUTED)
        self.assertEqual(row.controls[0].value, PIcons.LINK)
        self.assertEqual(row.controls[0].color, TEXT_MUTED)
        self.assertEqual(empty.content.border.left.color, BORDER_CONTROL)
        self.assertTrue(bool(empty.content.shadow))
        self.assertFalse(empty.disabled)

        off = platform_select(opts, "sp", lambda _k: None, label="ORIGEN", expand=True, disabled=True)
        self.assertTrue(off.disabled)
        self.assertEqual(off.content.border.left.color, BORDER_MUTED)
        self.assertIsNone(off.content.shadow)
        self.assertEqual(off.content.content.controls[2].color, TEXT_MUTED)
