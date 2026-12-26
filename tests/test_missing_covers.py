"""Portadas de carpetas propias: solo se tocan los archivos que no tienen."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.models import Track
from services import covers


def _track(path: Path, name: str, artist: str = "Banda") -> Track:
    return Track(id=name, name=name, artist=artist, album="", duration="", img_url="", platform="local",
                 source_path=str(path))


class MissingCoversTests(unittest.TestCase):
    def test_only_files_without_cover_are_proposed_and_nothing_is_written(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = {n: Path(tmp) / f"{n}.mp3" for n in ("con", "sin", "nada", "anonima")}
            for path in paths.values():
                path.write_bytes(b"x")
            tracks = [_track(p, n, "" if n == "anonima" else "Banda") for n, p in paths.items()]
            tracks.append(_track(Path(tmp) / "no-existe.mp3", "fantasma"))
            resolver = mock.Mock()
            resolver.resolve.side_effect = lambda t: covers.CoverResolution(
                b"jpg" if t.name == "sin" else b"", "itunes")
            with mock.patch.object(covers, "_current_cover", side_effect=lambda p: b"y" if "con" in Path(p).name else b""), \
                    mock.patch.object(covers, "_write_cover_to_file") as write:
                report = covers.find_missing_covers(tracks, resolver=resolver)
            write.assert_not_called()
            self.assertEqual((report.total, report.unchanged, report.missing), (4, 1, 2))
            self.assertEqual(report.previews, [(str(paths["sin"]), b"jpg", "itunes")])


if __name__ == "__main__":
    unittest.main()
