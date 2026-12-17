"""Pruebas unitarias para el adaptador AndroidX Media3/ExoPlayer."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from core.audio_effects import AudioEffectsConfig
from core.playback import PlaybackState
from engine.audio_spectrum import LiveSpectrumAnalyzer
from services.media3_audio_backend import Media3AudioBackend


class _FakeMedia3Control:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def play(self, src: str, **kw) -> bool:
        self.calls.append(("play", {"src": src, **kw}))
        return True

    async def pause(self) -> bool:
        self.calls.append(("pause", {}))
        return True

    async def resume(self) -> bool:
        self.calls.append(("resume", {}))
        return True

    async def seek(self, position_ms: int) -> bool:
        self.calls.append(("seek", {"position_ms": position_ms}))
        return True

    async def set_volume(self, volume: float) -> bool:
        self.calls.append(("set_volume", {"volume": volume}))
        return True

    async def set_speed(self, speed: float, *, pitch_correction: bool = True) -> bool:
        self.calls.append(("set_speed", {"speed": speed, "pitch_correction": pitch_correction}))
        return True

    async def set_eq(self, *, enabled: bool, bands_db: list[float]) -> bool:
        self.calls.append(("set_eq", {"enabled": enabled, "bands_db": bands_db}))
        return True

    async def set_audio_device(self, device_id: str) -> bool:
        self.calls.append(("set_audio_device", {"device_id": device_id}))
        return True

    async def list_audio_devices(self) -> list[dict]:
        return [
            {"id": "auto", "label": "Automático (sistema)"},
            {"id": "7", "label": "Bluetooth · Buds"},
        ]

    async def get_position(self) -> int:
        return 12345

    async def get_duration(self) -> int:
        return 180000

    async def set_pcm_enabled(self, enabled: bool) -> bool:
        self.calls.append(("set_pcm_enabled", {"enabled": enabled}))
        return True

    async def release(self) -> bool:
        self.calls.append(("release", {}))
        return True


class TestMedia3AudioBackend(unittest.IsolatedAsyncioTestCase):
    async def test_playback_effects_pcm_and_devices(self) -> None:
        ctrl = _FakeMedia3Control()
        analyzer = LiveSpectrumAnalyzer(bands=16)
        states: list[str] = []
        durs: list[int] = []
        fake_page = SimpleNamespace(overlay=[], update=lambda: None)

        backend = Media3AudioBackend(
            fake_page,
            volume=0.8,
            on_state_change=lambda e: states.append(e.state),
            on_duration_change=lambda e: durs.append(e.duration),
            on_pcm_bands=analyzer.feed_bands,
            control=ctrl,
        )
        self.assertTrue(backend.supports_live_pcm)

        backend.set_metadata(title="Tempest", artist="Deftones", album="Koi No Yokan")
        backend.src = "https://example.invalid/audio.m4a"
        await backend.play(1500)
        backend.apply_effects(
            AudioEffectsConfig(
                eq_enabled=True,
                eq_preset="bass_boost",
                eq_bands=(6.0, 4.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0),
                speed=1.15,
                pitch_correction=True,
                audio_device="7",
            )
        )
        devices = await backend.refresh_audio_devices()
        self.assertIn(("7", "Bluetooth · Buds"), devices)
        self.assertEqual(await backend.get_current_position(), 12345)
        self.assertEqual(await backend.get_duration(), 180000)

        # Simula eventos nativos tanto como dict como como JSON string
        backend._handle_duration_event(SimpleNamespace(data='{"duration_ms": 180000}'))
        backend._handle_state_event(SimpleNamespace(data='{"state": "playing"}'))
        backend._handle_pcm_event(SimpleNamespace(data='{"bands": [0.2, 0.9, 0.5, 0.7]}'))

        self.assertEqual(durs, [180000])
        self.assertEqual(states, [PlaybackState.PLAYING.value])
        sampled = analyzer.sample(8)
        self.assertIsNotNone(sampled)
        self.assertEqual(len(sampled or []), 8)

        backend.release()
        self.assertEqual(backend._state, PlaybackState.DISPOSED)

    def test_media_session_controller_skips_android_when_media3_active(self) -> None:
        from ui.player.player_media_session import MediaSessionController

        fake_page = SimpleNamespace(web=False, platform="android", overlay=[])
        fake_player = SimpleNamespace(_page_ref=fake_page)
        controller = MediaSessionController(fake_player)

        with mock.patch("ui.player.player_media_session.is_android", return_value=True), mock.patch(
            "services.media3_audio_backend.media3_backend_requested", return_value=True
        ):
            controller.attach()

        self.assertIsNone(controller._control)
        self.assertEqual(len(fake_page.overlay), 0)


if __name__ == "__main__":
    unittest.main()
