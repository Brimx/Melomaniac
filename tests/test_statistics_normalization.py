"""Pruebas de normalización de texto, artistas, álbumes y géneros en core/statistics.py."""
from __future__ import annotations

import unittest

from core.models import Track
from core.statistics import (
    Collection,
    _norm_album_stat,
    _norm_artist_stat,
    _norm_genre_stat,
    _norm_track_stat_key,
    inventory,
)


class TestStatisticsNormalization(unittest.TestCase):
    def test_album_edition_preserves_sleep_and_strips_real_editions(self) -> None:
        self.assertEqual(_norm_album_stat("Dreams (Sleep)"), "dreams (sleep)")
        self.assertEqual(_norm_album_stat("Discovery (Deluxe Edition)"), "discovery")
        self.assertEqual(_norm_album_stat("Midnight (EP)"), "midnight")
        self.assertEqual(_norm_album_stat("Classic (2020 Remastered)"), "classic")
        self.assertEqual(_norm_album_stat("Album (Unclean)"), "album (unclean)")

    def test_title_noise_preserves_words_and_strips_feat_variants(self) -> None:
        key_feat = _norm_track_stat_key(Track("1", "Song (feat. Artist)", "Main", "Alb", "3:00", "", "Spotify"))
        key_ft = _norm_track_stat_key(Track("2", "Song (ft. Artist)", "Main", "Alb", "3:00", "", "Spotify"))
        key_plain = _norm_track_stat_key(Track("3", "Song", "Main", "Alb", "3:00", "", "Spotify"))
        self.assertEqual(key_feat, key_plain)
        self.assertEqual(key_ft, key_plain)

        key_left = _norm_track_stat_key(Track("4", "Song (Left)", "Main", "Alb", "3:00", "", "Spotify"))
        key_defeated = _norm_track_stat_key(Track("5", "Song (Defeated)", "Main", "Alb", "3:00", "", "Spotify"))
        key_audio = _norm_track_stat_key(Track("6", "Song (Official Audio)", "Main", "Alb", "3:00", "", "Spotify"))
        self.assertEqual(key_left[1], "song (left)")
        self.assertEqual(key_defeated[1], "song (defeated)")
        self.assertEqual(key_audio[1], "song")

    def test_artist_split_preserves_x_ambassadors_and_splits_collaborations(self) -> None:
        self.assertEqual(_norm_artist_stat("X Ambassadors"), "x ambassadors")
        self.assertEqual(_norm_artist_stat("Lil Nas X"), "lil nas x")
        self.assertEqual(_norm_artist_stat("With Confidence"), "with confidence")
        self.assertEqual(_norm_artist_stat("Canserbero & Apache"), "canserbero & apache")
        self.assertEqual(_norm_artist_stat("Apache y Canserbero"), "apache y canserbero")
        self.assertEqual(_norm_artist_stat("Artist A x Artist B"), "artist a | artist b")
        self.assertEqual(_norm_artist_stat("Main feat. Guest"), "guest | main")

    def test_genre_split_preserves_r_and_b_and_splits_compounds(self) -> None:
        self.assertEqual(_norm_genre_stat("R&B"), "r&b")
        self.assertEqual(_norm_genre_stat("Hip-Hop & Rap"), "hip hop & rap")
        self.assertEqual(_norm_genre_stat("R&B / Soul"), "r&b | soul")
        self.assertEqual(_norm_genre_stat("Indie y Folk"), "indie y folk")

    def test_inventory_preserves_expected_normalized_buckets(self) -> None:
        tracks = (
            Track("1", "Renegades (feat. Guest)", "X Ambassadors", "Dreams (Sleep)", "3:15", "", "Spotify",
                  duration_ms=195000, genre="R&B"),
            Track("2", "Otra", "Canserbero & Apache", "Vida", "3:00", "", "Spotify",
                  duration_ms=180000, genre="Hip-Hop & Rap"),
        )
        inv = inventory([Collection("Spotify", "pl-1", 2, tracks)])
        self.assertEqual(inv.artists, {"X Ambassadors": 1, "Canserbero & Apache": 1})
        self.assertEqual(inv.genres, {"R&B": 1, "Hip-Hop & Rap": 1})
        self.assertIn(("X Ambassadors", "Dreams (Sleep)"), inv.albums)


if __name__ == "__main__":
    unittest.main()
