"""Tests unitarios para lectura/escritura de metadatos (genre, clear_empty) en engine/audio_metadata."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.audio_metadata import (
    read_audio_metadata,
    write_audio_metadata,
    write_track_metadata,
)

try:
    from mutagen.id3 import ID3
    from mutagen.mp4 import MP4
    HAS_MUTAGEN = True
except ImportError:  # pragma: no cover
    HAS_MUTAGEN = False


@unittest.skipUnless(HAS_MUTAGEN, "mutagen requerido")
class AudioMetadataId3Tests(unittest.TestCase):
    def test_genre_roundtrip_and_write_track_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "song.mp3"
            ID3().save(str(mp3))

            ok = write_audio_metadata(
                str(mp3),
                {
                    "title": "Track A",
                    "artist": "Artist A",
                    "album": "Album A",
                    "genre": "Electronic",
                    "date": "2024",
                    "track_number": "3",
                    "isrc": "USRC17607839",
                },
            )
            self.assertTrue(ok)
            meta = read_audio_metadata(str(mp3))
            self.assertEqual(meta["title"], "Track A")
            self.assertEqual(meta["genre"], "Electronic")
            self.assertEqual(meta["isrc"], "USRC17607839")

            track = SimpleNamespace(
                name="Track B",
                artist="Artist B",
                album="Album B",
                album_artist="Artist B",
                genre="Synthwave",
                track_number="5",
                release_date="2025",
                isrc="GBUM71505078",
                source_path=str(mp3),
            )
            self.assertTrue(write_track_metadata(track))
            meta2 = read_audio_metadata(str(mp3))
            self.assertEqual(meta2["title"], "Track B")
            self.assertEqual(meta2["genre"], "Synthwave")

    def test_clear_empty_false_keeps_existing_and_true_removes_only_present_empty_keys(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "song.mp3"
            ID3().save(str(mp3))
            write_audio_metadata(
                str(mp3),
                {
                    "title": "Keep Title",
                    "artist": "Keep Artist",
                    "album": "Old Album",
                    "genre": "Rock",
                    "date": "2020",
                },
            )

            # clear_empty=False ignora valores vacíos
            self.assertTrue(write_audio_metadata(str(mp3), {"album": "", "genre": None}))
            meta = read_audio_metadata(str(mp3))
            self.assertEqual(meta["album"], "Old Album")
            self.assertEqual(meta["genre"], "Rock")

            # clear_empty=True borra solo las claves presentes y vacías; ausentes quedan intactas
            self.assertTrue(
                write_audio_metadata(str(mp3), {"album": "", "genre": None}, clear_empty=True)
            )
            meta_after = read_audio_metadata(str(mp3))
            self.assertEqual(meta_after["title"], "Keep Title")
            self.assertEqual(meta_after["artist"], "Keep Artist")
            self.assertEqual(meta_after["date"], "2020")
            self.assertNotIn("album", meta_after)
            self.assertNotIn("genre", meta_after)

            # Dict vacío sigue devolviendo False incluso con clear_empty=True
            self.assertFalse(write_audio_metadata(str(mp3), {}, clear_empty=True))


@unittest.skipUnless(HAS_MUTAGEN, "mutagen requerido")
class AudioMetadataMp4AndVorbisTests(unittest.TestCase):
    def test_mp4_genre_and_clear_empty_including_trkn(self) -> None:
        class FakeMP4(MP4):
            def __init__(self) -> None:
                self.tags: dict = {}
                self.saved = False

            def save(self) -> None:
                self.saved = True

        fake = FakeMP4()
        with tempfile.TemporaryDirectory() as tmp:
            m4a = Path(tmp) / "song.m4a"
            m4a.write_bytes(b"ftypM4A ")
            with patch("mutagen.File", return_value=fake):
                self.assertTrue(
                    write_audio_metadata(
                        str(m4a),
                        {"title": "T", "genre": "Jazz", "track_number": "4/10"},
                    )
                )
                self.assertEqual(fake.tags["©gen"], ["Jazz"])
                self.assertEqual(fake.tags["trkn"], [(4, 10)])
                meta_read = read_audio_metadata(str(m4a))
                self.assertEqual(meta_read["genre"], "Jazz")
                self.assertEqual(meta_read["track_number"], "4/10")

                # Valor inválido de track_number en MP4 devuelve False
                self.assertFalse(
                    write_audio_metadata(str(m4a), {"track_number": "abc"})
                )
                self.assertFalse(
                    write_audio_metadata(str(m4a), {"track_number": "3/x"})
                )
                self.assertEqual(fake.tags["trkn"], [(4, 10)])

                # clear_empty=True borra ©gen y trkn, conserva ©nam ausente
                self.assertTrue(
                    write_audio_metadata(
                        str(m4a),
                        {"genre": "", "track_number": ""},
                        clear_empty=True,
                    )
                )
                self.assertNotIn("©gen", fake.tags)
                self.assertNotIn("trkn", fake.tags)
                self.assertEqual(fake.tags["©nam"], ["T"])

    def test_vorbis_flac_genre_and_clear_empty(self) -> None:
        class FakeVorbis:
            def __init__(self) -> None:
                self.tags: dict[str, list[str]] = {}
                self.saved = False

            def save(self) -> None:
                self.saved = True

        fake = FakeVorbis()
        with tempfile.TemporaryDirectory() as tmp:
            flac = Path(tmp) / "song.flac"
            flac.write_bytes(b"fLaC")
            with patch("mutagen.File", return_value=fake):
                self.assertTrue(
                    write_audio_metadata(
                        str(flac),
                        {"title": "T", "genre": "Ambient", "album": "LP"},
                    )
                )
                self.assertEqual(fake.tags["genre"], ["Ambient"])
                self.assertEqual(read_audio_metadata(str(flac))["genre"], "Ambient")

                self.assertTrue(
                    write_audio_metadata(
                        str(flac),
                        {"genre": ""},
                        clear_empty=True,
                    )
                )
                self.assertNotIn("genre", fake.tags)
                self.assertEqual(fake.tags["album"], ["LP"])

    def test_opus_and_wav_combined_metadata_and_cover_use_track_sidecar(self) -> None:
        from engine.audio_metadata import (
            SIDECAR_COVER_NAME,
            read_cover,
            track_cover_sidecar_path,
            write_cover,
        )

        class FakeOpus:
            def __init__(self) -> None:
                self.tags: dict[str, list[str]] = {}
                self.saved = False

            def save(self) -> None:
                self.saved = True

        artwork = b"\xff\xd8\xff\xe0fake-jpeg-data"
        with tempfile.TemporaryDirectory() as tmp:
            opus = Path(tmp) / "pista_uno.opus"
            opus.write_bytes(b"OggS")
            fake_opus = FakeOpus()
            with patch("mutagen.File", return_value=fake_opus):
                ok = write_audio_metadata(str(opus), {"title": "Uno"}, artwork=artwork)
                self.assertTrue(ok)
                self.assertEqual(fake_opus.tags["title"], ["Uno"])
                sidecar = Path(track_cover_sidecar_path(str(opus)))
                self.assertTrue(sidecar.is_file())
                self.assertEqual(sidecar.name, "pista_uno.jpg")
                self.assertEqual(sidecar.read_bytes(), artwork)
                self.assertFalse((Path(tmp) / SIDECAR_COVER_NAME).exists())
                self.assertEqual(read_cover(str(opus)), artwork)

            wav = Path(tmp) / "pista_dos.wav"
            wav.write_bytes(b"RIFF")
            self.assertTrue(write_cover(str(wav), artwork))
            wav_sidecar = Path(track_cover_sidecar_path(str(wav)))
            self.assertTrue(wav_sidecar.is_file())
            self.assertEqual(wav_sidecar.name, "pista_dos.jpg")
            self.assertFalse((Path(tmp) / SIDECAR_COVER_NAME).exists())
            with patch("mutagen.File", return_value=None):
                self.assertEqual(read_cover(str(wav)), artwork)


if __name__ == "__main__":
    unittest.main()
