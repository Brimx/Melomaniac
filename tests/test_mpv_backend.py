"""Pruebas unitarias y de integración ligera para MpvAudioBackend y PlaybackState."""

from __future__ import annotations

import asyncio
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from core.playback import AudioBackend, PlaybackState, normalize_playback_state
from services.mpv_audio_backend import MpvAudioBackend, mpv_available


class TestPlaybackStateContract(unittest.TestCase):
    def test_normalize_playback_state_accepts_enum_flet_and_str(self) -> None:
        import flet_audio as fta

        self.assertEqual(normalize_playback_state(PlaybackState.PLAYING), PlaybackState.PLAYING)
        self.assertEqual(normalize_playback_state(fta.AudioState.PAUSED), PlaybackState.PAUSED)
        self.assertEqual(normalize_playback_state("completed"), PlaybackState.COMPLETED)
        self.assertEqual(normalize_playback_state("unknown"), PlaybackState.STOPPED)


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

                backend.set_equalizer("equalizer=f=1000:t=q:w=1:g=-6")
                backend.pause()
                await asyncio.sleep(0.1)
                self.assertIn(PlaybackState.PAUSED, states)
                backend.resume()
                await asyncio.sleep(0.1)
            finally:
                backend.release()
            self.assertEqual(backend._state, PlaybackState.DISPOSED)


if __name__ == "__main__":
    unittest.main()
