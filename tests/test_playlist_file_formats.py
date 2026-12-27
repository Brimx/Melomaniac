"""Archivos de playlist reales de otras apps: cada canción debe llegar con su artista y título."""

from __future__ import annotations

import csv
import io
import plistlib
import tempfile
import unittest
from pathlib import Path

from core.models import Track
from engine.exporters import _tracks_to_csv, _tracks_to_m3u, _tracks_to_txt, _tracks_to_xspf
from engine.parsers import parse_local_playlist, read_playlist_text, unreadable_playlist_entries

SONGS = [
    ("Björk", "Jóga"), ("AC/DC", "T.N.T."), ("50 Cent", "In Da Club"), ("311", "Amber"),
    ("3 Doors Down", "Kryptonite"), ("Tyler, The Creator", "EARFQUAKE"),
    ("Taylor Swift", "Love Story (Taylor's Version)"), ("Simon & Garfunkel", 'Mrs. Robinson - From "The Graduate"'),
    ("宇多田ヒカル", "First Love"), ("Кино", "Группа крови"), ("a-ha", "Take On Me"), ("Jay-Z", "99 Problems"),
]


def _table(header: list[str], row, delimiter: str = ",") -> str:
    out = io.StringIO()
    writer = csv.writer(out, delimiter=delimiter)
    writer.writerows([header, *(row(i, a, t) for i, (a, t) in enumerate(SONGS))])
    return out.getvalue()


class PlaylistFileFormatTests(unittest.TestCase):
    def _read(self, name: str, content: str | bytes) -> list[tuple[str, str]]:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
            text = read_playlist_text(path)
            self.assertEqual(unreadable_playlist_entries(text, filename=str(path)), [])
            return parse_local_playlist(text, filename=str(path))

    def test_files_from_other_apps_keep_artist_and_title(self) -> None:
        lines = "\n".join(f"{a} - {t}" for a, t in SONGS)
        plist = {
            "Tracks": {str(i): {"Track ID": i, "Name": t, "Artist": a} for i, (a, t) in enumerate(SONGS)},
            "Playlists": [{"Playlist Items": [{"Track ID": i} for i in range(len(SONGS))]}],
        }
        cases = {
            "exportify.csv": _table(
                ["Track URI", "Track Name", "Album Name", "Artist Name(s)", "Release Date"],
                lambda i, a, t: [f"spotify:track:{i}", t, "Al", a, "2001"]),
            "exportify-viejo.csv": _table(
                ["Spotify ID", "Artist IDs", "Track Name", "Album Name", "Artist Name(s)"],
                lambda i, a, t: [i, i, t, "Al", a]),
            "tunemymusic.csv": _table(
                ["Track name", "Artist name", "Album", "Playlist name", "Type", "ISRC"],
                lambda i, a, t: [t, a, "Al", "P", "Playlist", ""]),
            "soundiiz.csv": _table(["title", "artist", "album"], lambda i, a, t: [t, a, "Al"], ";"),
            "itunes.txt": _table(["Name", "Artist", "Album"], lambda i, a, t: [t, a, "Al"], "\t").encode("utf-16"),
            "itunes.xml": plistlib.dumps(plist),
            "bom.txt": lines.encode("utf-8-sig"),
            "windows.txt": lines.replace("\n", "\r\n").encode("utf-16"),
            "numerada.txt": "\n".join(f"{i} {a} - {t}" for i, (a, t) in enumerate(SONGS, 1)),
            "con-puntos.txt": "\n".join(f"{i}. {a} - {t}" for i, (a, t) in enumerate(SONGS, 1)),
            "lista.pls": "[playlist]\n" + "\n".join(f"Title{i}={a} - {t}" for i, (a, t) in enumerate(SONGS, 1)),
        }
        for name, content in cases.items():
            with self.subTest(name):
                self.assertEqual(self._read(name, content), SONGS)

    def test_own_exports_come_back_unchanged(self) -> None:
        tracks = [Track(id=str(i), name=t, artist=a, album="", duration="", img_url="", platform="Spotify")
                  for i, (a, t) in enumerate(SONGS)]
        for name, content in {
            "a.txt": _tracks_to_txt(tracks, "artist-title"), "a.csv": _tracks_to_csv(tracks, "artist-title"),
            "a.m3u": _tracks_to_m3u(tracks, "artist-title"), "a.xspf": _tracks_to_xspf(tracks, "a"),
        }.items():
            with self.subTest(name):
                self.assertEqual(self._read(name, content), SONGS)

    def test_windows_ansi_text_and_noise(self) -> None:
        text = "Björk - Jóga\n01 Queen - Innuendo\n02-ABBA - SOS (Official Video).mp3"
        self.assertEqual(self._read("ansi.txt", text.encode("cp1252")),
                         [("Björk", "Jóga"), ("Queen", "Innuendo"), ("ABBA", "SOS")])

    def test_broken_xml_is_rejected_instead_of_imported_as_text(self) -> None:
        for name in ("rota.xspf", "rota.xml", "rota.wpl"):
            with self.subTest(name):
                self.assertEqual(self._read(name, "<playlist><trackList><track><title>a"), [])


if __name__ == "__main__":
    unittest.main()
