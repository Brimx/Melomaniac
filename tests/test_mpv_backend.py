"""Pruebas unitarias y de integración ligera para MpvAudioBackend y PlaybackState."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.playback import AudioBackend, PlaybackState, normalize_playback_state
from services import mpv_audio_backend
from services.mpv_audio_backend import MpvAudioBackend, mpv_available


class TestPlaybackStateContract(unittest.TestCase):
    def test_normalize_playback_state_accepts_enum_flet_and_str(self) -> None:
        import flet_audio as fta

        self.assertEqual(normalize_playback_state(PlaybackState.PLAYING), PlaybackState.PLAYING)
        self.assertEqual(normalize_playback_state(fta.AudioState.PAUSED), PlaybackState.PAUSED)
        self.assertEqual(normalize_playback_state("completed"), PlaybackState.COMPLETED)
        self.assertEqual(normalize_playback_state("unknown"), PlaybackState.STOPPED)

    def test_end_file_uses_native_data_and_ignores_replaced_track(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        events, states = {}, []
        native = Mock()
        native.event_callback.side_effect = lambda name: lambda fn: events.setdefault(name, fn)
        with patch.dict("sys.modules", mpv=SimpleNamespace(MPV=lambda **kw: native)):
            backend = MpvAudioBackend(on_state_change=lambda e: states.append(e.state))
        self.addCleanup(backend.release)

        def end(reason):
            events["end-file"](SimpleNamespace(data=SimpleNamespace(reason=reason, error=-13)))

        backend.src = "a"
        backend.play()
        events["file-loaded"](None)
        backend.src = "b"
        backend.play()
        end(2)
        self.assertNotIn(PlaybackState.STOPPED.value, states)
        events["file-loaded"](None)
        end(0)
        self.assertEqual(states[-1], PlaybackState.COMPLETED.value)
        backend.src = "c"
        backend.play()
        with self.assertLogs("services.mpv_audio_backend", level="WARNING") as logs:
            end(4)
        self.assertIn("-13", logs.output[0])
        self.assertEqual(states[-1], PlaybackState.STOPPED.value)

    def test_audio_effects_chain_and_coercion(self) -> None:
        from core.audio_effects import (
            AudioEffectsConfig,
            build_mpv_af_chain,
            coerce_audio_effects,
            serialize_audio_effects,
        )

        flat = AudioEffectsConfig()
        self.assertEqual(build_mpv_af_chain(flat), "")
        self.assertFalse(flat.is_active)

        bass = flat.with_preset("bass_boost")
        bass_on = coerce_audio_effects({**serialize_audio_effects(bass), "eq_enabled": True, "normalize_mode": "dynamic", "balance": 0.5})
        chain = build_mpv_af_chain(bass_on)
        self.assertTrue(chain.startswith("lavfi=["))
        self.assertIn("volume=-4.5dB", chain)
        self.assertIn("equalizer=f=32:t=o:w=1.0:g=6.0", chain)
        self.assertIn("dynaudnorm=f=150:g=15", chain)
        self.assertIn("pan=stereo|c0=0.500*c0|c1=1.000*c1", chain)
        self.assertIn("alimiter=limit=0.98:level=disabled:attack=5:release=50", chain)
        self.assertTrue(bass_on.is_active)

        # Clamping de entradas inválidas
        clamped = coerce_audio_effects({"speed": 99.0, "balance": -5.0, "eq_bands": [50.0] * 10})
        self.assertEqual(clamped.speed, 2.0)
        self.assertEqual(clamped.balance, -1.0)
        self.assertEqual(clamped.eq_bands[0], 12.0)

    def test_open_audio_effects_dialog_builds_dropdowns_without_error(self) -> None:
        from types import SimpleNamespace
        from core.audio_effects import AudioEffectsConfig
        from ui.dialogs.audio_effects_dialog import open_audio_effects_dialog

        shown: list[object] = []
        fake_page = SimpleNamespace(
            width=1280,
            height=800,
            overlay=[],
            show_dialog=lambda d: shown.append(d),
            update=lambda: None,
        )
        applied: list[AudioEffectsConfig] = []
        fake_audio = SimpleNamespace(
            apply_effects=lambda _c: None,
            list_audio_devices=lambda: [("auto", "Automático"), ("wasapi/out", "Altavoces")],
        )
        fake_bar = SimpleNamespace(
            audio=fake_audio,
            get_audio_effects=lambda: AudioEffectsConfig(),
            apply_audio_effects=lambda cfg, persist=True: applied.append(cfg),
        )
        popover = open_audio_effects_dialog(fake_page, fake_bar)
        self.assertIsNotNone(popover)
        self.assertEqual(len(fake_page.overlay), 1)
        self.assertIs(fake_page.overlay[0], popover)
        # Segunda llamada alterna y retira el popover de overlay (0 controles en RAM)
        closed = open_audio_effects_dialog(fake_page, fake_bar)
        self.assertIsNone(closed)
        self.assertEqual(len(fake_page.overlay), 0)

    def test_live_spectrum_analyzer_pcm_and_bands(self) -> None:
        import math
        import struct
        from engine.audio_spectrum import LiveSpectrumAnalyzer

        analyzer = LiveSpectrumAnalyzer(bands=16, sample_rate=8000)
        self.assertIsNone(analyzer.sample(12))

        # Alimentación PCM s16le real (tono 440 Hz)
        pcm = b"".join(
            struct.pack("<h", int(18000 * math.sin(2.0 * math.pi * 440.0 * i / 8000.0)))
            for i in range(256)
        )
        analyzer.feed_pcm_s16le(pcm, sample_rate=8000, channels=1)
        out = analyzer.sample(12)
        self.assertIsNotNone(out)
        self.assertEqual(len(out or []), 12)
        self.assertTrue(all(0.05 <= v <= 1.0 for v in (out or [])))

        # Alimentación directa de bandas (contrato Android Media3 TeeAudioProcessor)
        analyzer.feed_bands([0.2, 0.8, 0.4, 0.9])
        out2 = analyzer.sample(8)
        self.assertEqual(len(out2 or []), 8)
        analyzer.clear()
        self.assertIsNone(analyzer.sample(8))


class MacosLibmpvTest(unittest.TestCase):
    """El .app incluye ``libmpv.2.dylib``, que ``find_library`` no encuentra solo."""

    def test_bundled_versioned_library_reaches_python_mpv(self) -> None:
        import ctypes.util

        original = ctypes.util.find_library
        seen: list[str | None] = []
        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder) / "libmpv.2.dylib"
            library.touch()
            modules = {k: v for k, v in sys.modules.items() if k != "mpv"}
            with (
                patch.object(sys, "platform", "darwin"),
                patch.object(sys, "_MEIPASS", folder, create=True),
                patch.dict(sys.modules, modules, clear=True),
                patch.object(
                    mpv_audio_backend.importlib, "import_module",
                    side_effect=lambda _name: seen.append(ctypes.util.find_library("mpv")),
                ),
            ):
                mpv_audio_backend._import_mpv()
            self.assertEqual(seen, [str(library)])
        self.assertIs(ctypes.util.find_library, original)


@unittest.skipUnless(mpv_available(), "libmpv no disponible en este entorno")
class TestMpvAudioBackendIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_play_seek_pause_resume_eq_and_release(self) -> None:
        ffmpeg = Path("config/bin/ffmpeg.exe")
        ffmpeg_bin = str(ffmpeg) if ffmpeg.is_file() else (shutil.which("ffmpeg") or "")
        if not ffmpeg_bin:
            self.skipTest("ffmpeg no disponible para generar audio de prueba")

        with tempfile.TemporaryDirectory() as tmp:
            sample = Path(tmp) / "tone.flac"
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=8",
                    "-c:a", "flac", str(sample),
                ],
                check=True,
            )
            states: list[PlaybackState] = []
            durations: list[int] = []
            loaded = asyncio.Event()

            def _on_state(ev) -> None:
                states.append(normalize_playback_state(ev.state))

            def _on_dur(ev) -> None:
                durations.append(int(ev.duration))

            def _on_loaded(_ev) -> None:
                loaded.set()

            backend = MpvAudioBackend(
                volume=0.0,
                on_loaded=_on_loaded,
                on_duration_change=_on_dur,
                on_state_change=_on_state,
            )
            self.assertIsInstance(backend, AudioBackend)
            try:
                backend.src = str(sample)
                backend.play(0)
                await asyncio.wait_for(loaded.wait(), timeout=6.0)
                await asyncio.sleep(0.15)
                self.assertIn(PlaybackState.PLAYING, states)
                dur = await backend.get_duration()
                self.assertGreaterEqual(dur, 7500)

                backend.seek(4000)
                await asyncio.sleep(0.25)
                pos = await backend.get_current_position()
                self.assertGreaterEqual(pos, 3800)

                from core.audio_effects import AudioEffectsConfig

                devices = backend.list_audio_devices()
                self.assertGreaterEqual(len(devices), 1)
                self.assertEqual(devices[0][0], "auto")
                cfg = AudioEffectsConfig(
                    eq_enabled=True,
                    eq_preset="bass_boost",
                    eq_bands=(6.0, 4.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                    normalize_mode="dynamic",
                    speed=1.1,
                    pitch_correction=True,
                )
                backend.apply_effects(cfg)
                backend.pause()
                await asyncio.sleep(0.1)
                self.assertIn(PlaybackState.PAUSED, states)
                backend.resume()
                await asyncio.sleep(0.1)
            finally:
                backend.release()
            self.assertEqual(backend._state, PlaybackState.DISPOSED)


class PackagedLibmpvTests(unittest.TestCase):
    def test_bundled_library_wins_over_the_system_one(self) -> None:
        import tempfile
        from pathlib import Path
        from unittest.mock import patch

        from services import mpv_audio_backend as backend

        with tempfile.TemporaryDirectory() as folder:
            with patch.object(backend.sys, "platform", "linux"):
                with patch.object(backend.sys, "_MEIPASS", folder, create=True):
                    self.assertIsNone(backend._packaged_libmpv())
                    library = Path(folder) / "libmpv.so.1"
                    library.touch()
                    self.assertEqual(backend._packaged_libmpv(), str(library))
                # Desde el código fuente manda la del sistema.
                with patch.object(backend.sys, "_MEIPASS", None, create=True):
                    self.assertIsNone(backend._packaged_libmpv())


if __name__ == "__main__":
    unittest.main()
