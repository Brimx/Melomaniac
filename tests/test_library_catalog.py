"""Pruebas del catálogo agrupado de biblioteca (Artistas, Álbumes, Géneros, Años)."""

from __future__ import annotations

import unittest

from core.library_catalog import (
    build_library_catalog,
    filter_catalog_groups,
    sort_catalog_groups,
)
from core.models import Track


def _mk_track(
    name: str,
    artist: str,
    *,
    album: str = "",
    genre: str = "",
    release_date: str = "",
    img_url: str = "",
    source_path: str = "",
    platform: str = "Local",
) -> Track:
    return Track(
        id=f"{artist}-{name}",
        name=name,
        artist=artist,
        album=album,
        duration="3:00",
        genre=genre,
        release_date=release_date,
        img_url=img_url,
        source_path=source_path,
        platform=platform,
    )


class TestLibraryCatalog(unittest.TestCase):
    def test_groups_and_normalizes_artists_albums_genres_and_years(self):
        tracks = [
            _mk_track(
                "Canción Uno",
                "Árbol",
                album="Guau! (Deluxe Edition)",
                genre="Rock, Alternative",
                release_date="2004-05-01",
                img_url="https://img/1.jpg",
            ),
            _mk_track(
                "Canción Dos",
                "arbol",
                album="Guau!",
                genre="rock",
                release_date="2004",
                img_url="https://img/2.jpg",
            ),
            _mk_track(
                "Otra Pista",
                "Soda Stereo & Gustavo Cerati",
                album="Signos (Remastered)",
                genre="Rock / Pop",
                release_date="1986-11-10",
                img_url="https://img/3.jpg",
            ),
        ]

        cat = build_library_catalog(tracks)
        self.assertEqual(cat.total_tracks, 3)

        # Artistas: "Árbol" y "arbol" se unifican; "Soda Stereo & Gustavo Cerati" se conserva intacto.
        artist_labels = [g.label for g in cat.artists]
        self.assertEqual(artist_labels, ["Árbol", "Soda Stereo & Gustavo Cerati"])
        self.assertEqual(cat.artists[0].track_count, 2)

        # Álbumes: "Guau! (Deluxe Edition)" y "Guau!" se unifican por _norm_album_stat.
        album_labels = [g.label for g in cat.albums]
        self.assertEqual(album_labels, ["Guau!", "Signos (Remastered)"])
        self.assertEqual(cat.albums[0].track_count, 2)
        self.assertEqual(cat.albums[0].year, "2004")

        # Géneros: "Rock, Alternative", "rock", "Rock / Pop" -> Alternative, Pop, Rock.
        genre_map = {g.label: g.track_count for g in cat.genres}
        self.assertEqual(genre_map["Rock"], 3)
        self.assertEqual(genre_map["Alternative"], 1)
        self.assertEqual(genre_map["Pop"], 1)

        # Años ordenados por defecto de más reciente a más antiguo.
        self.assertEqual([g.label for g in cat.years], ["2004", "1986"])
        self.assertEqual(cat.years[0].track_count, 2)

    def test_deduplicates_tracks_preferring_local_and_richer_metadata(self):
        remote = _mk_track("Dear Mama", "2Pac", album="", platform="Spotify")
        local = _mk_track(
            "Dear Mama",
            "2Pac",
            album="Me Against the World",
            genre="Hip-Hop",
            release_date="1995",
            source_path="/tmp/dear_mama.mp3",
            platform="Local",
        )
        cat = build_library_catalog([remote, local])
        self.assertEqual(cat.total_tracks, 1)
        self.assertEqual(cat.artists[0].tracks[0].source_path, "/tmp/dear_mama.mp3")
        self.assertEqual(len(cat.albums), 1)
        self.assertEqual(cat.albums[0].label, "Me Against the World")

    def test_alphabetical_sorting_and_accent_insensitive_filtering(self):
        tracks = [
            _mk_track("A", "Zoe"),
            _mk_track("B", "Álvaro"),
            _mk_track("C", "Babasónicos"),
        ]
        cat = build_library_catalog(tracks)
        self.assertEqual([g.label for g in sort_catalog_groups(cat.artists, mode="alpha_asc")], ["Álvaro", "Babasónicos", "Zoe"])
        self.assertEqual([g.label for g in sort_catalog_groups(cat.artists, mode="alpha_desc")], ["Zoe", "Babasónicos", "Álvaro"])

        filtered = filter_catalog_groups(cat.artists, "alvaro", sort_mode="alpha_asc")
        self.assertEqual([g.label for g in filtered], ["Álvaro"])

    def test_letter_bucketing_normalizes_accents_and_numbers(self):
        from core.library_catalog import catalog_letter_bucket, group_catalog_by_letter

        self.assertEqual(catalog_letter_bucket("Álvaro"), "A")
        self.assertEqual(catalog_letter_bucket("éxito"), "E")
        self.assertEqual(catalog_letter_bucket("2Pac"), "#")
        self.assertEqual(catalog_letter_bucket("!Hero"), "#")

        tracks = [
            _mk_track("T1", "2Pac"),
            _mk_track("T2", "Álvaro"),
            _mk_track("T3", "Arctic Monkeys"),
            _mk_track("T4", "Zoe"),
        ]
        cat = build_library_catalog(tracks)
        sections = group_catalog_by_letter(cat.artists)
        self.assertEqual([sec[0] for sec in sections], ["#", "A", "Z"])
        self.assertEqual([g.label for g in sections[1][1]], ["Álvaro", "Arctic Monkeys"])

    def test_catalog_loader_returns_valid_playlist_meta(self):
        import asyncio
        from ui.views.library_catalog_view import make_catalog_summary_and_loader

        cat = build_library_catalog([_mk_track("Dear Mama", "2Pac", album="Me Against the World", release_date="1995")])
        summary, loader = make_catalog_summary_and_loader(cat.albums[0])
        meta, tracks = asyncio.run(loader())
        self.assertEqual(meta.name, "Me Against the World")
        self.assertEqual(meta.description, summary.description)
        self.assertEqual(len(tracks), 1)

    def test_library_home_menu_order_and_visibility_persistence(self):
        import tempfile
        from pathlib import Path
        from services import settings_store

        orig_path = settings_store.SETTINGS_JSON
        with tempfile.TemporaryDirectory() as tmp:
            settings_store.SETTINGS_JSON = Path(tmp) / "settings.json"
            try:
                default = settings_store.get_library_home_menu()
                self.assertEqual([e["id"] for e in default], list(settings_store.DEFAULT_LIBRARY_HOME_MENU))
                self.assertTrue(all(e["visible"] for e in default))

                custom = [
                    {"id": "artists", "visible": True},
                    {"id": "playlists", "visible": False},
                    {"id": "years", "visible": False},
                ]
                saved = settings_store.set_library_home_menu(custom)
                self.assertEqual(saved[0], {"id": "artists", "visible": True})
                self.assertEqual(saved[1], {"id": "playlists", "visible": False})
                # Los demás ítems se conservan al final con visible=True
                reloaded = settings_store.get_library_home_menu()
                self.assertEqual(reloaded[0]["id"], "artists")
                self.assertFalse(next(e["visible"] for e in reloaded if e["id"] == "years"))
                self.assertEqual(len(reloaded), len(settings_store.DEFAULT_LIBRARY_HOME_MENU))
            finally:
                settings_store.SETTINGS_JSON = orig_path


if __name__ == "__main__":
    unittest.main()
