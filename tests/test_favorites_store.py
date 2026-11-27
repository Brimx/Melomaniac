import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.library_models import PlaylistSummary
from core.models import Track
from services import favorites_store


class FavoritesStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._fav_path = Path(self._tmp.name) / "favorites.json"
        self._patch_path = mock.patch.object(favorites_store, "FAVORITES_JSON", self._fav_path)
        self._patch_dir = mock.patch.object(favorites_store, "ensure_config_dir", lambda: None)
        self._patch_path.start()
        self._patch_dir.start()
        favorites_store._CACHE = None

    def tearDown(self) -> None:
        favorites_store._CACHE = None
        self._patch_path.stop()
        self._patch_dir.stop()
        self._tmp.cleanup()

    def test_toggle_playlist_favorite_persists_and_deduplicates(self) -> None:
        s = PlaylistSummary(platform="Spotify", id="pl_1", name="Favorita 1", track_count=12, total_duration_ms=1800000)
        self.assertFalse(favorites_store.is_favorite_playlist("Spotify", "pl_1"))
        self.assertTrue(favorites_store.toggle_favorite_playlist(s))
        self.assertTrue(favorites_store.is_favorite_playlist("Spotify", "pl_1"))

        listed = favorites_store.list_favorite_playlists()
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0].name, "Favorita 1")
        self.assertEqual(listed[0].total_duration_ms, 1800000)

        self.assertFalse(favorites_store.toggle_favorite_playlist(s))
        self.assertFalse(favorites_store.is_favorite_playlist("Spotify", "pl_1"))
        self.assertEqual(favorites_store.list_favorite_playlists(), [])

    def test_toggle_track_favorite_and_notify(self) -> None:
        calls: list[int] = []
        cb = lambda: calls.append(1)
        favorites_store.subscribe(cb)
        try:
            t = Track(id="t1", name="Song", artist="Artist", album="Alb", duration="3:00", img_url="", platform="YouTube Music", isrc="USRC17607839")
            self.assertTrue(favorites_store.toggle_favorite_track(t))
            self.assertTrue(favorites_store.is_favorite_track(t))
            self.assertEqual(len(favorites_store.list_favorite_tracks()), 1)
            self.assertEqual(len(calls), 1)

            self.assertFalse(favorites_store.toggle_favorite_track(t))
            self.assertFalse(favorites_store.is_favorite_track(t))
            self.assertEqual(len(calls), 2)
        finally:
            favorites_store.unsubscribe(cb)


if __name__ == "__main__":
    unittest.main()
