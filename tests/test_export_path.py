"""Resolución del sufijo de exportación (G1): sin mutilar nombres con puntos."""

import tempfile
import unittest
from pathlib import Path

from core.models import Track
from engine.exporters import export_tracks, resolve_export_path
from engine.parsers import parse_local_playlist


class TestResolveExportPath(unittest.TestCase):
    def test_no_suffix_appends_format(self):
        self.assertEqual(resolve_export_path("/x/lista", "txt"), Path("/x/lista.txt"))

    def test_m3u_maps_to_m3u8_not_m3u88(self):
        self.assertEqual(resolve_export_path("/x/lista", "m3u"), Path("/x/lista.m3u8"))
        self.assertEqual(resolve_export_path("/x/lista.m3u8", "m3u8"), Path("/x/lista.m3u8"))

    def test_known_wrong_suffix_is_replaced(self):
        self.assertEqual(resolve_export_path("/x/lista.csv", "txt"), Path("/x/lista.txt"))

    def test_dotted_names_are_preserved(self):
        self.assertEqual(resolve_export_path("/x/M.M", "txt"), Path("/x/M.M.txt"))
        self.assertEqual(resolve_export_path("/x/M.M.", "xspf"), Path("/x/M.M.xspf"))
        self.assertEqual(resolve_export_path("/x/Vol. 1", "csv"), Path("/x/Vol. 1.csv"))

    def test_export_and_reimport_roundtrip_all_formats(self):
        tracks = [
            Track(id="1", name="Song One", artist="Artist A", album="Album X", duration="3:20", img_url="", platform="Local", duration_ms=200000),
            Track(id="2", name="Song Two", artist="Artist B", album="Album Y", duration="4:05", img_url="", platform="Local", duration_ms=245000),
        ]
        with tempfile.TemporaryDirectory() as tmpdir:
            for fmt, expected_ext in (("txt", ".txt"), ("csv", ".csv"), ("m3u", ".m3u8"), ("m3u8", ".m3u8"), ("xspf", ".xspf")):
                target = resolve_export_path(Path(tmpdir) / "Vol. 1", fmt)
                self.assertEqual(target.name, f"Vol. 1{expected_ext}")
                out = export_tracks(tracks, target, fmt=fmt, order="artist-title", playlist_name="Vol. 1")
                self.assertTrue(out.exists())
                parsed = parse_local_playlist(out.read_text(encoding="utf-8"), filename=out.name, order="artist-title")
                self.assertEqual(parsed, [("Artist A", "Song One"), ("Artist B", "Song Two")], f"roundtrip failed for {fmt}")


if __name__ == "__main__":
    unittest.main()
