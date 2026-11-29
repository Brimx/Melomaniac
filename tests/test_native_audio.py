"""Contrato y degradación de la extensión opcional `melomaniac_native`."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from subprocess import run
from unittest import mock

from engine import native_audio, parsers
from engine.audio_metadata import read_audio_metadata, read_cover


class LoaderTest(unittest.TestCase):
    def tearDown(self) -> None:
        native_audio.reset_for_tests()

    def test_missing_artifact_degrades_to_none(self) -> None:
        native_audio.reset_for_tests()
        with mock.patch.object(native_audio, "_candidates", return_value=[]):
            self.assertIsNone(native_audio.load())
            self.assertFalse(native_audio.is_available())
            self.assertIsNone(native_audio.read_track("/tmp/cualquiera.mp3"))


class ParserIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        native_audio.reset_for_tests()

    def tearDown(self) -> None:
        self._tmp.cleanup()
        native_audio.reset_for_tests()

    def _track(self, name: str) -> Path:
        path = self.dir / name
        path.touch()
        return path

    def test_native_reader_replaces_mutagen_metadata_and_cover(self) -> None:
        audio = self._track("a.mp3")
        with (
            mock.patch.object(native_audio, "is_available", return_value=True),
            mock.patch.object(
                native_audio,
                "read_track",
                return_value=({"title": "Nativo", "artist": "Rust", "duration_ms": 1500}, b"cover"),
            ),
            mock.patch.object(parsers, "read_audio_metadata", side_effect=AssertionError("Mutagen no debe abrirse")),
            mock.patch.object(parsers, "_cover_uri_from_bytes", return_value="data:image/jpeg;base64,AA=="),
        ):
            tracks = parsers.build_local_tracks([("", "Nombre", str(audio))])

        self.assertEqual(tracks[0].name, "Nativo")
        self.assertEqual(tracks[0].artist, "Rust")
        self.assertEqual(tracks[0].duration_ms, 1500)
        self.assertEqual(tracks[0].img_url, "data:image/jpeg;base64,AA==")

    def test_native_failure_falls_back_to_mutagen(self) -> None:
        audio = self._track("a.mp3")
        with (
            mock.patch.object(native_audio, "is_available", return_value=True),
            mock.patch.object(native_audio, "read_track", return_value=None),
            mock.patch.object(parsers, "read_audio_metadata", return_value={"title": "Mutagen"}),
            mock.patch.object(parsers, "_extract_embedded_cover", return_value=""),
        ):
            tracks = parsers.build_local_tracks([("", "Nombre", str(audio))])

        self.assertEqual(tracks[0].name, "Mutagen")

    def test_wav_is_left_to_mutagen(self) -> None:
        audio = self._track("a.wav")
        with (
            mock.patch.object(native_audio, "is_available", return_value=True),
            mock.patch.object(native_audio, "read_track") as native_read,
            mock.patch.object(parsers, "read_audio_metadata", return_value={"title": "WAV"}),
            mock.patch.object(parsers, "_extract_embedded_cover", return_value=""),
        ):
            tracks = parsers.build_local_tracks([("", "Nombre", str(audio))])

        native_read.assert_not_called()
        self.assertEqual(tracks[0].name, "WAV")


@unittest.skipUnless(native_audio.is_available(), "melomaniac_native no compilado")
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg no disponible")
class NativeContractTest(unittest.TestCase):
    """Mismos campos que Mutagen en los formatos que delega la app."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _media(self, ext: str) -> Path:
        path = self.dir / f"tema.{ext}"
        run(
            [
                "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
                "-t", "1.2",
                "-metadata", "title=Tema", "-metadata", "artist=Artista",
                "-metadata", "album=Disco", "-metadata", "album_artist=Artista",
                "-metadata", "date=2024", "-metadata", "genre=Rock",
                "-metadata", "track=3", "-metadata", "ISRC=USABC1234567",
                str(path),
            ],
            check=True,
        )
        return path

    def test_fields_match_mutagen(self) -> None:
        for ext in ("mp3", "flac", "m4a", "opus"):
            with self.subTest(ext=ext):
                path = self._media(ext)
                expected = read_audio_metadata(str(path))
                result = native_audio.read_track(str(path))
                self.assertIsNotNone(result)
                metadata, _cover = result  # type: ignore[misc]

                self.assertEqual(
                    {key: value for key, value in expected.items() if key != "duration_ms"},
                    {key: value for key, value in metadata.items() if key != "duration_ms"},
                )
                self.assertLessEqual(
                    abs(int(expected.get("duration_ms", 0)) - int(metadata.get("duration_ms", 0))),
                    5,
                )

    def test_embedded_cover_matches_mutagen(self) -> None:
        from mutagen.id3 import APIC, ID3
        from PIL import Image

        path = self._media("mp3")
        image = BytesIO()
        Image.new("RGB", (300, 300), "purple").save(image, "JPEG")
        tags = ID3(str(path))
        tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=image.getvalue()))
        tags.save(str(path))

        result = native_audio.read_track(str(path))
        self.assertIsNotNone(result)
        _metadata, cover = result  # type: ignore[misc]
        self.assertEqual(cover, read_cover(str(path)))

    def test_invalid_file_returns_none(self) -> None:
        path = self.dir / "no-audio.mp3"
        path.write_text("no es audio", encoding="utf-8")
        self.assertIsNone(native_audio.read_track(str(path)))


if __name__ == "__main__":
    unittest.main()
