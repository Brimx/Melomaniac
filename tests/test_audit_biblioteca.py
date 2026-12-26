"""Pruebas de regresión de auditoría fase 2 para Biblioteca y catálogo."""

from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core.library_catalog import (
    build_library_catalog,
    catalog_letter_bucket,
    _extract_year,
)
from core.listening import ExternalListen
from core.models import Track
from core.statistics import (
    _norm_artist_stat,
    _norm_genre_stat,
    listening_statistics,
)


def _mk_track(
    name: str,
    artist: str = "",
    *,
    album: str = "",
    genre: str = "",
    release_date: str = "",
    source_path: str = "",
    platform: str = "Local",
    track_id: str = "",
) -> Track:
    return Track(
        id=track_id or f"{artist}-{name}",
        name=name,
        artist=artist,
        album=album,
        duration="3:00",
        img_url="",
        genre=genre,
        release_date=release_date,
        source_path=source_path,
        platform=platform,
    )


class TestCoreStatisticsAndCatalog(unittest.TestCase):
    def test_artist_and_genre_preserve_band_and_compound_names(self) -> None:
        self.assertEqual(_norm_artist_stat("Earth, Wind & Fire"), "earth wind & fire")
        self.assertEqual(_norm_artist_stat("Simon & Garfunkel"), "simon & garfunkel")
        self.assertEqual(_norm_artist_stat("Tyler, The Creator"), "tyler the creator")
        self.assertEqual(_norm_artist_stat("Artist A feat. Artist B"), "artist a | artist b")
        self.assertEqual(_norm_artist_stat("Artist A ft. Artist B"), "artist a | artist b")

        self.assertEqual(_norm_genre_stat("Drum and Bass"), "drum and bass")
        self.assertEqual(_norm_genre_stat("Rock & Roll"), "rock & roll")
        self.assertEqual(_norm_genre_stat("Rock / Pop"), "pop | rock")

        cat = build_library_catalog([
            _mk_track("September", "Earth, Wind & Fire", genre="Drum and Bass"),
            _mk_track("Sound of Silence", "Simon & Garfunkel"),
            _mk_track("Earfquake", "Tyler, The Creator"),
        ])
        labels = [g.label for g in cat.artists]
        self.assertIn("Earth, Wind & Fire", labels)
        self.assertIn("Simon & Garfunkel", labels)
        self.assertIn("Tyler, The Creator", labels)
        self.assertNotIn("Fire", labels)
        self.assertNotIn("Garfunkel", labels)
        self.assertNotIn("The Creator", labels)
        self.assertEqual([g.label for g in cat.genres], ["Drum and Bass"])

    def test_external_listen_uses_local_timezone_by_default(self) -> None:
        # 2026-02-03 02:00 UTC es 2026-02-02 21:00 en UTC-5.
        utc_instant = datetime(2026, 2, 3, 2, 0, tzinfo=timezone.utc)
        ext = ExternalListen("lastfm", "acc", "ref-1", utc_instant, anchor="started")
        fake_local_tz = timezone(timedelta(hours=-5))
        with patch("core.statistics._default_local_tz", return_value=fake_local_tz):
            stats = listening_statistics([ext])
        self.assertEqual(stats.days, {"2026-02-02": 1})
        self.assertEqual(stats.hours, {21: 1})

    def test_catalog_unknown_artist_historical_and_yyyymmdd_years_and_eszett(self) -> None:
        self.assertEqual(_extract_year("1895"), "1895")
        self.assertEqual(_extract_year("1750-03-21"), "1750")
        self.assertEqual(_extract_year("20240512"), "2024")
        self.assertEqual(catalog_letter_bucket("ßeta"), "S")
        self.assertEqual(len(catalog_letter_bucket("ßeta")), 1)

        tracks = [
            _mk_track("Sin Artista", "", release_date="1895"),
            _mk_track("Fecha Compacta", "ßeta", release_date="20240512"),
        ]
        cat = build_library_catalog(tracks)
        artist_tracks_total = sum(g.track_count for g in cat.artists)
        self.assertEqual(artist_tracks_total, 2)
        unknown_groups = [g for g in cat.artists if g.key == "__unknown_artist__"]
        self.assertEqual(len(unknown_groups), 1)
        self.assertEqual(unknown_groups[0].track_count, 1)

        year_labels = [g.label for g in cat.years]
        self.assertIn("1895", year_labels)
        self.assertIn("2024", year_labels)


if __name__ == "__main__":
    unittest.main()
