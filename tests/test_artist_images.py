"""Pruebas de resolución y caché local de fotos de perfil de artista."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services import cover_cache, covers


class TestArtistImages(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_cache_dir = cover_cache.CACHE_DIR
        self._orig_index_json = cover_cache.INDEX_JSON
        self._orig_memo = cover_cache._INDEX_MEMO
        cover_cache.CACHE_DIR = Path(self._tmp.name)
        cover_cache.INDEX_JSON = Path(self._tmp.name) / "index.json"
        cover_cache._INDEX_MEMO = None
        covers._ARTIST_NEGATIVE_CACHE.clear()

    def tearDown(self):
        cover_cache.CACHE_DIR = self._orig_cache_dir
        cover_cache.INDEX_JSON = self._orig_index_json
        cover_cache._INDEX_MEMO = self._orig_memo
        covers._ARTIST_NEGATIVE_CACHE.clear()
        self._tmp.cleanup()

    def test_resolves_and_caches_artist_photo_via_deezer(self):
        resolver = covers.CoverResolver()
        fake_img = b"\xff\xd8\xff\xe0FAKEJPEG"
        with (
            mock.patch.object(
                resolver,
                "_get_json",
                return_value={
                    "data": [
                        {
                            "name": "Daft Punk",
                            "nb_fan": 5000000,
                            "picture_big": "https://cdn.deezer.com/artist/daft.jpg",
                        }
                    ]
                },
            ) as mock_json,
            mock.patch.object(resolver, "_get_bytes", return_value=fake_img),
            mock.patch.object(covers, "normalize_cover", return_value=fake_img),
        ):
            first = resolver.resolve_artist_photo("Daft Punk")
            self.assertIsNotNone(first)
            self.assertTrue(first.is_file())
            self.assertEqual(first.read_bytes(), fake_img)

            # Segunda llamada debe salir de la caché sin consultar red.
            second = resolver.resolve_artist_photo("daft punk")
            self.assertEqual(first, second)
            self.assertEqual(mock_json.call_count, 1)

    def test_negative_cache_prevents_repeated_misses(self):
        resolver = covers.CoverResolver()
        with (
            mock.patch.object(resolver, "_get_json", return_value={"data": []}) as mock_json,
            mock.patch.object(resolver, "_from_ytmusic_artist", return_value=covers.CoverResolution()),
        ):
            self.assertIsNone(resolver.resolve_artist_photo("Artista Inexistente XYZ"))
            self.assertIsNone(resolver.resolve_artist_photo("Artista Inexistente XYZ"))
            self.assertEqual(mock_json.call_count, 1)

    def test_rejects_low_fan_or_fuzzy_mismatch_artist_profiles(self):
        resolver = covers.CoverResolver()
        with (
            mock.patch.object(
                resolver,
                "_get_json",
                return_value={
                    "data": [
                        {"name": "Abtmelody", "nb_fan": 2, "picture_big": "https://cdn.deezer.com/meme.jpg"},
                        {"name": "Abtmelody Remix", "nb_fan": 5000, "picture_big": "https://cdn.deezer.com/other.jpg"},
                    ]
                },
            ),
            mock.patch.object(resolver, "_from_ytmusic_artist", return_value=covers.CoverResolution()),
        ):
            self.assertIsNone(resolver.resolve_artist_photo("Abtmelody"))

    def test_falls_back_to_ytmusic_artist_when_deezer_misses(self):
        resolver = covers.CoverResolver()
        fake_img = b"\xff\xd8\xff\xe0YTMARTIST"
        with (
            mock.patch.object(resolver, "_from_deezer_artist", return_value=covers.CoverResolution()),
            mock.patch.object(
                resolver,
                "_from_ytmusic_artist",
                return_value=covers.CoverResolution(fake_img, "ytmusic_artist"),
            ),
        ):
            path = resolver.resolve_artist_photo("Artista Indie")
            self.assertIsNotNone(path)
            self.assertEqual(path.read_bytes(), fake_img)


if __name__ == "__main__":
    unittest.main()
