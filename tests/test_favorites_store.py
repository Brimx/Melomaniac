import json
import tempfile
import unittest
from dataclasses import replace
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

    def test_preview_and_retry_preserve_legacy_manual_with_normalized_isrc(self) -> None:
        manual = {"key": "isrc:US-RC1-76-07839", "isrc": "US-RC1-76-07839",
                  "id": "old", "name": "Song", "artist": "Artist", "duration_ms": 180000}
        self._fav_path.write_text(json.dumps({"playlists": [], "tracks": [manual]}), encoding="utf-8")
        original = self._fav_path.read_bytes()
        tracks = [self._track()]
        preview = favorites_store.preview_favorite_import("youtube-music", "first", tracks)
        self.assertEqual((preview.added, preview.already_present), (0, 1))
        self.assertEqual(self._fav_path.read_bytes(), original)
        self.assertEqual(favorites_store.apply_favorite_import("youtube-music", "first", tracks), preview)

        with mock.patch.object(favorites_store, "_save_raw", wraps=favorites_store._save_raw) as save:
            repeated = favorites_store.apply_favorite_import("youtube-music", "first", tracks)
        self.assertEqual(repeated, preview)
        save.assert_not_called()
        self.assertEqual(favorites_store.list_manual_favorite_tracks(), [manual])
        [entry] = favorites_store.list_favorite_tracks()
        self.assertEqual(entry["id"], "old")
        self.assertEqual(entry["provenance"], [
            {"source": "youtube-music", "account_ref": "first", "id": "video", "platform": "YouTube Music"},
        ])
        self.assertTrue(favorites_store.is_favorite_track(tracks[0]))
        self.assertEqual(favorites_store.revoke_favorite_import("youtube-music", "first"), 1)
        self.assertEqual(favorites_store.revoke_favorite_import("youtube-music", "first"), 0)
        self.assertEqual(favorites_store.list_manual_favorite_tracks(), [manual])

    def test_replace_and_revoke_are_scoped_and_keep_manual_likes_separate(self) -> None:
        track = self._track()
        replacement = replace(track, id="new", name="Other", isrc=None)
        favorites_store.apply_favorite_import("youtube-music", "first", [track, track])
        favorites_store.apply_favorite_import("youtube-music", "second", [track])
        self.assertFalse(favorites_store.is_favorite_track(track))
        self.assertTrue(favorites_store.toggle_favorite_track(track))

        summary = favorites_store.apply_favorite_import("youtube-music", "first", [replacement])
        self.assertEqual((summary.added, summary.removed), (1, 1))
        self.assertEqual(favorites_store.list_favorite_imports(), [("youtube-music", "first"), ("youtube-music", "second")])
        self.assertEqual(favorites_store.revoke_favorite_import("youtube-music", "second"), 1)
        self.assertTrue(favorites_store.is_favorite_track(track))
        self.assertEqual({item["id"] for item in favorites_store.list_favorite_tracks()}, {"video", "new"})
        self.assertFalse(favorites_store.toggle_favorite_track(track))
        self.assertEqual([item["id"] for item in favorites_store.list_favorite_tracks()], ["new"])

    def test_isrc_version_and_duration_conflicts_are_kept_separate(self) -> None:
        studio = self._track()
        tracks = [
            studio,
            replace(studio, id="equivalent", isrc="us-rc1-76-07839", duration_ms=181000),
            replace(studio, id="long", duration_ms=190000),
            replace(studio, id="live", name="Song (en vivo)"),
        ]
        summary = favorites_store.apply_favorite_import("youtube-music", "first", tracks)
        self.assertEqual((summary.added, summary.already_present, summary.conflicts), (3, 1, 2))
        self.assertEqual({item["id"] for item in favorites_store.list_favorite_tracks()}, {"video", "long", "live"})
        self.assertEqual(favorites_store.favorite_tracks_for_flow(), [])
        for track in (studio, tracks[2], tracks[3]):
            self.assertTrue(favorites_store.toggle_favorite_track(track))
        self.assertEqual(len({entry["key"] for entry in favorites_store.list_manual_favorite_tracks()}), 3)

    def test_names_alone_do_not_link_accounts_and_ephemeral_ids_stay_idempotent(self) -> None:
        track = replace(self._track(), id="local_generated1", platform="Local", isrc=None)
        rebuilt = replace(track, id="local_generated2")
        favorites_store.apply_favorite_import("user-file", "first", [track])
        result = favorites_store.apply_favorite_import("user-file", "first", [rebuilt])
        self.assertEqual((result.added, result.already_present, result.removed), (0, 1, 0))
        favorites_store.apply_favorite_import("user-file", "second", [rebuilt])
        self.assertEqual(len(favorites_store.list_favorite_tracks()), 2)

    def test_flow_includes_spotify_favorites_when_library_chooses_it_as_representative(self) -> None:
        youtube = self._track()
        spotify = replace(youtube, id="spotify", platform="Spotify")
        favorites_store.toggle_favorite_track(spotify)
        favorites_store.apply_favorite_import("spotify-export", "first", [spotify])
        favorites_store.apply_favorite_import("youtube-music", "second", [youtube])

        self.assertEqual([item["id"] for item in favorites_store.list_favorite_tracks()], ["spotify"])
        self.assertEqual([track.id for track in favorites_store.favorite_tracks_for_flow()], ["spotify"])
        favorites_store.revoke_favorite_import("youtube-music", "second")
        self.assertEqual([track.id for track in favorites_store.favorite_tracks_for_flow()], ["spotify"])
        favorites_store.revoke_favorite_import("spotify-export", "first")
        self.assertEqual([track.id for track in favorites_store.favorite_tracks_for_flow()], ["spotify"])

    def test_batch_uses_one_atomic_write_and_schedules_notification(self) -> None:
        template = self._track()
        tracks = [replace(template, id=f"video-{i}", isrc=f"USRC100{i:05d}") for i in range(3000)]
        with mock.patch.object(favorites_store, "_save_raw", wraps=favorites_store._save_raw) as save:
            with mock.patch.object(favorites_store, "_LISTENERS", [mock.Mock()]) as listeners:
                dispatch = mock.Mock()
                result = favorites_store.apply_favorite_import("youtube-music", "first", tracks, notify_on=dispatch)
                dispatch.assert_called_once()
                listeners[0].assert_not_called()
                dispatch.call_args.args[0]()
                listeners[0].assert_called_once_with()
            save.assert_called_once()
        self.assertEqual(result.added, len(tracks))
        self.assertEqual(len(favorites_store.list_favorite_tracks()), len(tracks))

    def test_catalog_match_is_reversible_and_ambiguous_editions_stay_separate(self):
        apple = replace(self._track(), platform="Apple Music")
        spotify = replace(apple, id="sp", platform="Spotify", duration_ms=182000, isrc=None)
        for order in ((apple, spotify), (spotify, apple)):
            for song in order:
                favorites_store.apply_favorite_import(song.platform.lower().replace(" ", "-"), "account", [song])
            self.assertEqual(favorites_store.favorite_track_count(), 1)
            row, = favorites_store.list_favorite_tracks()
            self.assertEqual({p["id"] for p in row["provenance"]}, {"video", "sp"})
            favorites_store.revoke_favorite_import("spotify", "account")
            self.assertEqual(favorites_store.list_favorite_tracks()[0]["id"], "video")
            favorites_store.revoke_favorite_import("apple-music", "account")

        favorites_store.apply_favorite_import("apple-music", "account", [apple])
        for change in (dict(album="Other"), dict(duration_ms=182001), dict(is_explicit=True),
                       dict(isrc="USAAA1200001"), dict(duration_ms=0, duration="")):
            favorites_store.apply_favorite_import("spotify", "account", [replace(spotify, **change)])
            self.assertEqual(favorites_store.favorite_track_count(), 2)
        favorites_store.apply_favorite_import("spotify", "account", [spotify, replace(spotify, id="sp2")])
        self.assertEqual(favorites_store.favorite_track_count(), 3)

    def test_invalid_batch_and_failed_commit_preserve_snapshot(self) -> None:
        track = self._track()
        favorites_store.apply_favorite_import("youtube-music", "first", [track])
        result = favorites_store.apply_favorite_import("youtube-music", "first", [replace(track, name="")])
        self.assertEqual((result.skipped, result.removed), (1, 0))
        original = self._fav_path.read_bytes()
        with mock.patch.object(favorites_store.os, "replace", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                favorites_store.apply_favorite_import("youtube-music", "first", [replace(track, id="new")])
        self.assertEqual(self._fav_path.read_bytes(), original)
        self.assertFalse(self._fav_path.with_suffix(".json.tmp").exists())

    @mock.patch.object(favorites_store, "_LISTENERS", [])  # Sin precarga para suscriptores de UI.
    def test_library_projection_is_cached_and_invalidated_by_external_write(self) -> None:
        favorites_store.apply_favorite_import("youtube-music", "first", [self._track()])
        with mock.patch.object(favorites_store, "_favorite_index", wraps=favorites_store._favorite_index) as rebuild:
            first = favorites_store.list_favorite_tracks()
            first[0]["provenance"][0]["id"] = "changed by caller"
            self.assertEqual(favorites_store.list_favorite_tracks()[0]["provenance"][0]["id"], "video")
            rebuild.assert_called_once()
            self._fav_path.write_text("{}", encoding="utf-8")
            self.assertEqual(favorites_store.list_favorite_tracks(), [])
            self.assertEqual(rebuild.call_count, 2)

    @staticmethod
    def _track() -> Track:
        return Track(
            id="video", name="Song", artist="Artist", album="Album", duration="3:00", img_url="",
            platform="YouTube Music", duration_ms=180000, isrc="USRC17607839",
        )


if __name__ == "__main__":
    unittest.main()
