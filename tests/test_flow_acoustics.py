"""Verifica el piloto sin importar bibliotecas nativas ni usar audio del usuario."""

from pathlib import Path
from subprocess import TimeoutExpired
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from engine.flow import AcousticFeatures
from engine.flow_acoustics import AcousticPilot, MAX_PCM_BYTES, SAMPLE_RATE, _decode_pcm, _load_essentia


PCM = bytes(SAMPLE_RATE * 4)
FEATURES = AcousticFeatures("pipeline:v1", (0.5, 0.5, 0.3, 0.2))


class TestFlowAcoustics(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.allowed = self.directory / "allow"
        self.allowed.mkdir()
        self.song = self.allowed / "track.flac"
        self.song.write_bytes(b"fake audio fixture")
        self.decode = mock.Mock(return_value=PCM)
        self.extract = mock.Mock(return_value=FEATURES)
        self.load = mock.Mock(return_value=self.extract)

    def _pilot(self):
        return AcousticPilot([self.allowed], decode=self.decode, load_extractor=self.load)

    def test_lazy_optional_dependency_and_authorized_root(self):
        self.load.return_value = None
        pilot = self._pilot()
        outside = self.directory / "other.flac"
        outside.write_bytes(b"outside")
        self.assertIsNone(pilot.analyze(outside))
        self.assertIsNone(pilot.analyze("https://example.invalid/audio.wav"))
        self.load.assert_not_called()
        self.assertIsNone(pilot.analyze(self.song))
        self.assertIsNone(pilot.analyze(self.song))
        self.load.assert_called_once()
        self.decode.assert_not_called()

    def test_symlink_cannot_leave_the_authorized_root(self):
        outside = self.directory / "other.flac"
        outside.write_bytes(b"outside")
        link = self.allowed / "link.flac"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Permiso para crear enlaces simbólicos no disponible")
        self.assertIsNone(self._pilot().analyze(link))
        self.load.assert_not_called()

    def test_file_replacement_invalidates_in_memory_cache(self):
        pilot = self._pilot()
        self.assertEqual(pilot.analyze(self.song), FEATURES)
        self.assertEqual(pilot.analyze(self.song), FEATURES)
        self.decode.assert_called_once_with(self.song)
        self.extract.assert_called_once_with(PCM)
        replacement = self.allowed / "replacement.flac"
        replacement.write_bytes(b"new fixture")
        replacement.replace(self.song)
        self.assertEqual(pilot.analyze(self.song), FEATURES)
        self.assertEqual(self.decode.call_count, 2)
        self.load.assert_called_once()

    def test_short_oversized_and_interrupted_samples_fall_back(self):
        self.decode.side_effect = [b"x", bytes(MAX_PCM_BYTES + 2), TimeoutExpired("ffmpeg", 15)]
        pilot = self._pilot()
        for _ in range(3):
            self.assertIsNone(pilot.analyze(self.song))
        self.extract.assert_not_called()

    def test_decoder_limits_execution_and_protocols(self):
        with mock.patch("engine.flow_acoustics.resolve_ffmpeg_path", return_value="ffmpeg"), mock.patch(
            "engine.flow_acoustics.subprocess.run", return_value=mock.Mock(stdout=PCM),
        ) as run:
            self.assertEqual(_decode_pcm(self.song), PCM)
        args, kwargs = run.call_args
        command = args[0]
        self.assertEqual(command[command.index("-protocol_whitelist") + 1], "file,pipe")
        self.assertEqual(command[command.index("-map") + 1], "0:a:0")
        self.assertEqual(command[command.index("-fs") + 1], str(MAX_PCM_BYTES))
        self.assertTrue(kwargs["check"])
        self.assertEqual(kwargs["timeout"], 15)

    def test_tempo_folds_at_the_octave_and_low_confidence_is_ignored(self):
        essentia = mock.Mock(__version__="simulated")
        numpy = mock.Mock()
        audio = mock.MagicMock()
        audio.__len__.return_value = 5000
        audio.__imul__.return_value = audio
        numpy.frombuffer.return_value.astype.return_value = audio
        numpy.max.return_value = 0.5
        standard = mock.Mock()
        rhythm = standard.RhythmExtractor2013.return_value
        rhythm.side_effect = [(65, (), 2.0, (), ()), (130, (), 2.5, (), ()), (130, (), 1.0, (), ())]
        standard.Centroid.return_value.return_value = 1600.0
        standard.PitchSalience.return_value.return_value = 0.2
        with mock.patch("engine.flow_acoustics.importlib.import_module", side_effect=[essentia, standard, numpy]):
            extract = _load_essentia()
        first, second = extract(PCM), extract(PCM)
        self.assertEqual(first.schema, "essentia:simulated:44100hz:30s:v1")
        self.assertEqual(first.values[-2:], (0.4, 0.2))
        self.assertAlmostEqual(first.similarity(second), 1.0)
        self.assertIsNone(extract(PCM))
