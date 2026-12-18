import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from services.favorite_sources import (
    APPLE_CSV, SPOTIFY_EXPORT, load_favorite_file, load_youtube_favorites,
    verify_youtube_favorite_account,
)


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
