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

    def test_flet_event_deserialization_preserves_payload_fields(self) -> None:
        """Regresión: Flet 1.1.4 descarta claves de dict si el handler usa ControlEventHandler[Self]."""
        import sys
        from pathlib import Path

        from flet.controls.base_control import get_event_field_type
        from flet.utils.from_dict import from_dict

        root = Path(__file__).resolve().parents[1]
        added_paths: list[str] = []
        added_mods: list[str] = []
        for ext in ("extensions/flet_media3_audio", "extensions/flet_media_session"):
            p = str(root / ext)
            if p not in sys.path:
                sys.path.insert(0, p)
                added_paths.append(p)
        for mod_prefix in ("flet_media3_audio", "flet_media_session"):
            if mod_prefix not in sys.modules:
                added_mods.append(mod_prefix)

        try:
            from flet_media3_audio import Media3Audio
            from flet_media_session import MediaSession

            ctrl = Media3Audio()
            states: list[str] = []
            durs: list[int] = []
            actions: list[dict] = []
            pcm: list[list[float]] = []
            fake_page = SimpleNamespace(overlay=[], update=lambda: None)
            backend = Media3AudioBackend(
                fake_page,
                on_state_change=lambda e: states.append(e.state),
                on_duration_change=lambda e: durs.append(e.duration),
                on_pcm_bands=lambda b: pcm.append(b),
                on_media_action=lambda d: actions.append(d),
                control=ctrl,
            )

            def _make(control, field_name: str, payload: dict):
                et = get_event_field_type(control, field_name)
                return from_dict(et, {"control": control, "name": field_name.removeprefix("on_"), **payload})

            backend._handle_state_event(_make(ctrl, "on_state_change", {"state": "playing"}))
            backend._handle_state_event(_make(ctrl, "on_state_change", {"state": "paused"}))
            # Un evento vacío/malformado nunca debe traducirse a STOPPED
            backend._handle_state_event(SimpleNamespace(data=None))
            backend._handle_duration_event(_make(ctrl, "on_duration_change", {"duration_ms": 245000}))
            backend._handle_pcm_event(_make(ctrl, "on_pcm_bands", {"bands": [0.1, 0.8]}))
            backend._handle_media_action_event(
                _make(ctrl, "on_media_action", {"action": "next", "position_ms": 5000})
            )

            self.assertEqual(states, [PlaybackState.PLAYING.value, PlaybackState.PAUSED.value])
            self.assertEqual(durs, [245000])
            self.assertEqual(pcm, [[0.1, 0.8]])
            self.assertEqual(actions, [{"action": "next", "position_ms": 5000}])

            ms = MediaSession()
            ms_ev = _make(ms, "on_action", {"action": "skip_to_next", "position_ms": 1200})
            self.assertEqual(ms_ev.action, "skip_to_next")
            self.assertEqual(ms_ev.position_ms, 1200)
        finally:
            for p in added_paths:
                if p in sys.path:
                    sys.path.remove(p)
            for mod_prefix in added_mods:
                for key in [k for k in list(sys.modules) if k == mod_prefix or k.startswith(f"{mod_prefix}.")]:
                    sys.modules.pop(key, None)

    def test_player_bar_notifies_scene_listeners_on_external_state_change(self) -> None:
        """Pausar/reanudar desde la notificación Media3 debe refrescar NowPlayingScene."""
        import flet_audio as fta
        from ui.player.player_bar import PlayerBar

        bar = object.__new__(PlayerBar)
        bar._disposed = False
        bar._audio_state = fta.AudioState.PLAYING
        bar._expected_playing_stream = None
        bar._stream_retry_count = 0
        bar._stream_req_seq = 0
        bar._duration_ms = 200_000
        bar._position_ms = 15_000
        bar._playback_confirmed_playing = True
        bar._post_play_seek_ms = None
        bar._radio_started_at = 1.0
        bar._radio_listened_s = 0.0
        bar.queue = SimpleNamespace(current=None, repeat=None)
        bar.audio = _FakeMedia3Control()
        bar._media_session = SimpleNamespace(begin_transition=lambda: None)
        bar._notify_mpris = lambda: None
        bar._ensure_ticker = mock.Mock()
        bar._stop_ticker = mock.Mock()
        bar._sync_ui = mock.Mock()
        bar._notify_listeners = mock.Mock()

        bar._on_state_change(SimpleNamespace(control=bar.audio, state="paused"))
        self.assertEqual(bar._audio_state, fta.AudioState.PAUSED)
        bar._stop_ticker.assert_called_once()
        bar._notify_listeners.assert_called_once()

        bar._on_state_change(SimpleNamespace(control=bar.audio, state="playing"))
        self.assertEqual(bar._audio_state, fta.AudioState.PLAYING)
        bar._ensure_ticker.assert_called_once()
        self.assertEqual(bar._notify_listeners.call_count, 2)

    def test_android_media3_kotlin_and_lifecycle_guards(self) -> None:
        """Verifica orden playWhenReady->prepare, limpieza onTaskRemoved y manejo de DETACH."""
        from pathlib import Path

        root = Path(__file__).resolve().parent.parent
        media_svc = (
            root
            / "extensions/flet_media3_audio/flutter/flet_media3_audio/android/src/main/kotlin/com/brimx/media3/MelomaniacMediaService.kt"
        ).read_text(encoding="utf-8")
        plugin_kt = (
            root
            / "extensions/flet_media3_audio/flutter/flet_media3_audio/android/src/main/kotlin/com/brimx/media3/Media3AudioPlugin.kt"
        ).read_text(encoding="utf-8")
        manifest_xml = (
            root
            / "extensions/flet_media3_audio/flutter/flet_media3_audio/android/src/main/AndroidManifest.xml"
        ).read_text(encoding="utf-8")
        app_py = (root / "app.py").read_text(encoding="utf-8")

        # Sesión con ícono propio y apertura de la app al tocar los controles.
        self.assertIn("setSmallIcon(R.drawable.melomaniac_notification)", media_svc)
        self.assertIn("setSessionActivity(", media_svc)
        self.assertLess(media_svc.index("exo.playWhenReady = true"), media_svc.index("exo.prepare()"))
        self.assertIn("!preparingNewItem && !exo.playWhenReady", media_svc)
        self.assertIn("com.brimx.jobs.JobService", media_svc)
        self.assertIn("Process.killProcess", media_svc)
        self.assertIn("attachedActivity?.isFinishing", plugin_kt)
        self.assertIn("AppLifecycleState.DETACH", app_py)
        # stopWithTask=false garantiza que Android invoque onTaskRemoved al deslizar desde Recientes,
        # y onDetachedFromEngine siempre cierra el PID para evitar pantalla negra al reabrir Flet.
        self.assertIn('android:stopWithTask="false"', manifest_xml)
        detach_fn = plugin_kt.split("override fun onDetachedFromEngine", 1)[1].split("private fun ", 1)[0]
        self.assertIn("Process.killProcess", detach_fn)
        self.assertNotIn("if (!Media3AudioEngine.isPlaying())", detach_fn)
        # Blindajes preventivos Motorola G22/G32 (PCM 16-bit, sin offload, EQ en STATE_READY,
        # WAKE_MODE_LOCAL y artwork base64).
        self.assertIn("setEnableFloatOutput(false)", media_svc)
        self.assertIn("AudioOffloadPreferences.DEFAULT", media_svc)
        self.assertIn("WAKE_MODE_LOCAL", media_svc)
        self.assertNotIn("WAKE_MODE_NETWORK", media_svc)
        self.assertIn("player?.playbackState != Player.STATE_READY", media_svc)
        self.assertIn("PICTURE_TYPE_FRONT_COVER", media_svc)

    def test_media3_rpc_position_and_duration_timeout_safely(self) -> None:
        import asyncio

        class _HungCtrl(_FakeMedia3Control):
            async def get_position(self):
                await asyncio.sleep(5)
                return 999

            async def get_duration(self):
                await asyncio.sleep(5)
                return 999

        fake_page = SimpleNamespace(overlay=[], update=lambda: None)
        backend = Media3AudioBackend(fake_page, control=_HungCtrl())
        backend._last_pos_ms = 4200
        backend._last_dur_ms = 0

        async def _run():
            def _timeout_close(coro, **_kw):
                coro.close()
                raise asyncio.TimeoutError

            with mock.patch("services.media3_audio_backend.asyncio.wait_for", side_effect=_timeout_close):
                pos = await backend.get_current_position()
                dur = await backend.get_duration()
            self.assertEqual(pos, 4200)
            self.assertEqual(dur, 0)

        asyncio.run(_run())


if __name__ == "__main__":
    unittest.main()
