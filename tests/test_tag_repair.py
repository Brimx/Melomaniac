"""Pruebas del motor de detección y reparación de metadatos locales."""

from __future__ import annotations

import unittest

from engine.tag_repair import (
    TagRepairOptions,
    propose_metadata_repair,
)


class TestTagRepair(unittest.TestCase):
    def test_strips_playlist_prefix_and_splits_artist_title(self):
        prop = propose_metadata_repair(
            {"title": "01 - 2Pac - Dear Mama", "artist": ""},
            filename="01 - 2Pac - Dear Mama.mp3",
        )
        self.assertTrue(prop.has_changes)
        self.assertEqual(prop.after["artist"], "2Pac")
        self.assertEqual(prop.after["album_artist"], "2Pac")
        self.assertEqual(prop.after["title"], "Dear Mama")
        self.assertEqual(prop.after["track_number"], "1")
        self.assertIn("strip_prefix", prop.reasons)
        self.assertIn("split_artist_title", prop.reasons)

    def test_splits_from_filename_when_tags_are_empty_or_combined(self):
        prop = propose_metadata_repair(
            {"title": "Dear Mama", "artist": "Unknown Artist"},
            filename="03. 2Pac - Dear Mama (Official Video).mp3",
        )
        self.assertTrue(prop.has_changes)
        self.assertEqual(prop.after["artist"], "2Pac")
        self.assertEqual(prop.after["title"], "Dear Mama")
        self.assertEqual(prop.after["track_number"], "3")

    def test_invert_split_order_option(self):
        prop = propose_metadata_repair(
            {"title": "Dear Mama - 2Pac", "artist": ""},
            options=TagRepairOptions(invert_split_order=True),
        )
        self.assertEqual(prop.after["artist"], "2Pac")
        self.assertEqual(prop.after["title"], "Dear Mama")

    def test_cleans_download_noise_and_suspicious_symbols(self):
        prop = propose_metadata_repair(
            {
                "title": "Blinding Lights (Official Video) [320kbps] () #",
                "artist": "The_Weeknd",
                "genre": "#()/124",
                "track_number": "#04/12",
                "date": "2020-00-00",
            },
        )
        self.assertEqual(prop.after["title"], "Blinding Lights")
        self.assertEqual(prop.after["artist"], "The Weeknd")
        self.assertEqual(prop.after["genre"], "Euro-House")
        self.assertEqual(prop.after["track_number"], "4/12")
        self.assertEqual(prop.after["date"], "2020")

    def test_decodes_id3v1_genre_codes_and_trailing_text(self):
        p1 = propose_metadata_repair({"title": "Song", "artist": "Band", "genre": "(17)"})
        self.assertEqual(p1.after["genre"], "Rock")

        p2 = propose_metadata_repair({"title": "Song", "artist": "Band", "genre": "(17)Alternative Rock"})
        self.assertEqual(p2.after["genre"], "Alternative Rock")

        p3 = propose_metadata_repair({"title": "Song", "artist": "Band", "genre": "(999)"})
        self.assertEqual(p3.after["genre"], "")

    def test_preserves_legitimate_symbols_numbers_and_variants(self):
        safe_cases = [
            {"title": "1979", "artist": "The Smashing Pumpkins"},
            {"title": "505", "artist": "Arctic Monkeys"},
            {"title": "21 Guns", "artist": "Green Day"},
            {"title": "7 Rings", "artist": "Ariana Grande"},
            {"title": "24K Magic", "artist": "Bruno Mars"},
            {"title": "1-800-273-8255", "artist": "Logic"},
            {"title": "Back in Black", "artist": "AC/DC"},
            {"title": "So What", "artist": "P!nk"},
            {"title": "All the Small Things", "artist": "Blink-182"},
            {"title": "(Don't Fear) The Reaper", "artist": "Blue Öyster Cult"},
            {"title": "One More Time (Acoustic)", "artist": "Daft Punk"},
            {"title": "Levitating (feat. DaBaby)", "artist": "Dua Lipa"},
            {"title": "Hotel California (Live)", "artist": "Eagles"},
            {"title": "Titanium (Remix)", "artist": "David Guetta"},
            {"title": "What's Up?", "artist": "4 Non Blondes"},
        ]
        for meta in safe_cases:
            with self.subTest(meta=meta):
                prop = propose_metadata_repair(meta)
                self.assertFalse(
                    prop.has_changes,
                    f"Falso positivo para {meta}: propuso {prop.after} ({prop.reasons})",
                )

    def test_respects_disabled_options(self):
        prop = propose_metadata_repair(
            {"title": "01 - 2Pac - Dear Mama (Official Video)", "artist": "", "genre": "(17)"},
            options=TagRepairOptions(
                strip_track_prefix=False,
                split_artist_title=False,
                clean_noise=False,
                normalize_fields=False,
            ),
        )
        self.assertFalse(prop.has_changes)


if __name__ == "__main__":
    unittest.main()
