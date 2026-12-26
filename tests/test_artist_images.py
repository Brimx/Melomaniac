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

    def test_deezer_prefers_highest_fan_count_and_rejects_placeholders_and_generics(self):
        resolver = covers.CoverResolver()
        self.assertIsNone(resolver.resolve_artist_photo("Unknown Artist"))
        self.assertIsNone(resolver.resolve_artist_photo("Desconocido"))
        self.assertIsNone(resolver.resolve_artist_photo("Various Artists"))

        picked_urls: list[str] = []
        fake_img = b"\xff\xd8\xff\xe0REAL"

        def _fake_bytes(url: str, **_kw) -> bytes:
            picked_urls.append(url)
            return fake_img

        with (
            mock.patch.object(
                resolver,
                "_get_json",
                return_value={
                    "data": [
                        {
                            "name": "Phoenix",
                            "type": "artist",
                            "nb_fan": 80,
                            "picture_big": "https://cdn.deezer.com/artist/small.jpg",
                        },
                        {
                            "name": "Phoenix",
                            "type": "artist",
                            "nb_fan": 900000,
                            "picture_big": "https://e-cdns-images.dzcdn.net/images/artist/d41d8cd98f00b204e9800998ecf8427e/500x500.jpg",
                        },
                        {
                            "name": "Phoenix",
                            "type": "artist",
                            "nb_fan": 750000,
                            "picture_big": "https://cdn.deezer.com/artist/canonical.jpg",
                        },
                    ]
                },
            ),
            mock.patch.object(resolver, "_get_bytes", side_effect=_fake_bytes),
            mock.patch.object(covers, "normalize_cover", return_value=fake_img),
        ):
            path = resolver.resolve_artist_photo("Phoenix")
            self.assertIsNotNone(path)
            self.assertEqual(picked_urls, ["https://cdn.deezer.com/artist/canonical.jpg"])

    def test_catalog_card_keys_and_hydrate_guard(self):
        import asyncio
        import flet as ft
        from core.library_catalog import CatalogGroup
        from ui.views.library_catalog_view import build_catalog_card, hydrate_artist_photos

        g1 = CatalogGroup(kind="artists", key="k_daft", label="Daft Punk", subtitle="", tracks=(), cover_urls=("https://a/1.jpg",))
        g2 = CatalogGroup(kind="artists", key="k_justice", label="Justice", subtitle="", tracks=(), cover_urls=("https://a/2.jpg",))
        slots: list[tuple[str, ft.Container]] = []
        c1 = build_catalog_card(g1, on_open=lambda _g: None, pending_artist_slots=slots, art_box=126)
        c2 = build_catalog_card(g2, on_open=lambda _g: None, pending_artist_slots=slots, art_box=126)
        self.assertNotEqual(c1.key, c2.key)
        self.assertEqual(len(slots), 2)
        holder1 = slots[0][1]
        self.assertFalse(holder1.content.gapless_playback)
        self.assertEqual(holder1._art_box, 126)

        # Si el slot ahora pertenece a otro artista, hydrate_artist_photos no debe sobrescribirlo.
        fake_file = Path(self._tmp.name) / "justice.jpg"
        fake_file.write_bytes(b"img")
        holder1._artist_key = covers.artist_key("Otro Artista")
        orig_content = holder1.content

        async def _run():
            with mock.patch("services.covers.resolve_artist_photo_path", return_value=fake_file):
                await hydrate_artist_photos([("Daft Punk", holder1)], is_stale=lambda: False)

        asyncio.run(_run())
        self.assertIs(holder1.content, orig_content)


if __name__ == "__main__":
    unittest.main()
