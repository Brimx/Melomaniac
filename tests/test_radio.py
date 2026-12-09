import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.models import Track
from core.radio import select_radio_tracks
from services.local_index import match_radio_tracks
from services.radio import get_radio_candidates, _video_id, _youtube_track


def track(name, artist, *, duration=180000, platform='YouTube Music', ident=''):
    return Track(id=ident or name, name=name, artist=artist, album='', duration='3:00',
                 img_url='', platform=platform, duration_ms=duration)


class RadioTests(unittest.TestCase):
    def test_selection_excludes_identity_and_respects_artist_limits(self):
        seed = track('seed', 'A')
        queued = track('queued', 'B')
        candidates = [seed, track('queued', 'B', platform='local'), track('a1', 'A'),
                      track('b1', 'B'), track('b2', 'B'), track('c1', 'C'),
                      track('b3', 'B'), track('c2', 'C'), track('b4', 'B')]
        result = select_radio_tracks(candidates, seed=seed, excluded=[queued], previous=seed)
        self.assertEqual([t.name for t in result], ['b1', 'a1', 'b2', 'c1'])

    def test_provider_fallback(self):
        seed = track('seed', 'A')
        suggestion = track('other', 'B')
        with patch('services.radio._youtube', side_effect=RuntimeError), patch('services.radio._deezer', return_value=[suggestion]), patch('services.radio.match_radio_tracks'):
            self.assertEqual(get_radio_candidates(seed), [suggestion])

    def test_seed_only_falls_back_and_local_index_failure_preserves_remote(self):
        seed = track("seed", "A")
        suggestion = track("other", "B")
        with (
            patch("services.radio._youtube", return_value=[seed]),
            patch("services.radio._deezer", return_value=[suggestion]),
            patch("services.radio.match_radio_tracks", side_effect=OSError),
        ):
            self.assertEqual(get_radio_candidates(seed), [suggestion])

    def test_watch_playlist_fields(self):
        item = {'videoId': 'abc', 'title': 'Song', 'artists': [{'name': 'Artist'}],
                'length': '3:04', 'thumbnail': [{'url': 'https://example.test/cover'}],
                'isExplicit': True}
        result = _youtube_track(item)
        self.assertEqual(result.duration_ms, 184000)
        self.assertEqual(result.img_url, 'https://example.test/cover')
        self.assertTrue(result.is_explicit)

    def test_url_host_validation(self):
        self.assertEqual(_video_id('https://music.youtube.com/watch?v=abc'), 'abc')
        self.assertEqual(_video_id('https://youtube.com.evil.test/watch?v=abc'), '')

    def test_local_match_requires_duration_and_metadata(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'song.mp3'
            path.touch()
            index = type('Index', (), {'snapshot_files': lambda self: {str(path): {'meta': {'title': 'Song', 'artist': 'Artist', 'duration_ms': 180000}}}})()
            good = track('Song', 'Artist', duration=182999)
            bad_duration = track('Song', 'Artist', duration=184000)
            missing_duration = track('Song', 'Artist', duration=0)
            with patch('services.settings_store.get_download_dir', return_value=temp), patch('services.settings_store.get_local_folders', return_value=[]), patch('services.local_index.shared_index', return_value=index):
                self.assertEqual(match_radio_tracks([good, bad_duration, missing_duration]), 1)
            self.assertEqual(good.source_path, str(path))
            self.assertFalse(bad_duration.source_path)
            self.assertFalse(missing_duration.source_path)


if __name__ == '__main__':
    unittest.main()
