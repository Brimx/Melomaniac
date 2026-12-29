"""Pruebas unitarias para MpvAudioBackend (buffer/caché/log_handler/diagnóstico)."""

from __future__ import annotations

import logging
from types import SimpleNamespace
import unittest
from unittest import mock

from services import mpv_audio_backend as mab


class _FakeMPV:
    """Mock ligero de ``mpv.MPV`` que registra kwargs y expone propiedades."""

    def __init__(self, **kwargs) -> None:
        self.init_kwargs = dict(kwargs)
        self.volume = 100.0
        self.pause = False
        self.current_ao = "wasapi"
        self.ao = "wasapi"
        self.audio_buffer = kwargs.get("audio_buffer", 0.6)
        self.cache = kwargs.get("cache", "yes")
        self.demuxer_cache_duration = 19.25
        self.paused_for_cache = False
        self.terminated = False

    def property_observer(self, _name: str):
        def _decorator(fn):
            return fn

        return _decorator

    def event_callback(self, _name: str):
        def _decorator(fn):
            return fn

        return _decorator

    def terminate(self) -> None:
        self.terminated = True


class _DeviceFakeMPV(_FakeMPV):
    """Con lista de salidas, manejadores de eventos y registro de cargas."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.audio_device = "auto"
        self.audio_device_list = [{"name": "auto"}, {"name": "wasapi/presente"}]
        self.events: dict = {}
        self.loaded: list[str] = []

    def event_callback(self, name: str):
        def _decorator(fn):
            self.events[name] = fn
            return fn

        return _decorator

    def play(self, src: str) -> None:
        self.loaded.append(src)


class TestMissingOutputDevice(unittest.TestCase):
    """Una salida guardada que ya no existe no debe saltar canciones."""

    def setUp(self) -> None:
        with mock.patch.object(mab, "_import_mpv", return_value=SimpleNamespace(MPV=_DeviceFakeMPV)):
            self.backend = mab.MpvAudioBackend()
        self.states: list[str] = []
        self.backend._on_state_change = lambda e: self.states.append(e.state)
        self.addCleanup(self.backend.release)

    def _fail_output(self) -> None:
        data = SimpleNamespace(reason=4, error=-14)
        self.backend._mpv.events["end-file"](SimpleNamespace(data=data))

    def test_missing_saved_device_uses_system_output_and_keeps_preference(self) -> None:
        from core.audio_effects import AudioEffectsConfig

        cfg = AudioEffectsConfig(audio_device="wasapi/desconectado")
        self.backend.apply_effects(cfg)
        self.assertEqual(self.backend._mpv.audio_device, "auto")
        self.assertEqual(cfg.audio_device, "wasapi/desconectado")

    def test_reconnected_device_is_used_again_on_next_track(self) -> None:
        self.backend.set_audio_device("wasapi/auriculares")
        self.assertEqual(self.backend._mpv.audio_device, "auto")
        self.backend._mpv.audio_device_list.append({"name": "wasapi/auriculares"})
        self.backend.src = "pista.flac"
        self.backend.play(0)
        self.assertEqual(self.backend._mpv.audio_device, "wasapi/auriculares")

    def test_device_lost_while_playing_retries_instead_of_skipping(self) -> None:
        self.backend.set_audio_device("wasapi/presente")
        self.backend.src = "pista.flac"
        self.backend.play(0)
        self._fail_output()
        self.assertEqual(self.backend._mpv.audio_device, "auto")
        self.assertEqual(self.backend._mpv.loaded, ["pista.flac", "pista.flac"])
        self.assertEqual(self.states, [])
        # Si la salida del sistema tampoco abre, el error sigue su curso.
        self._fail_output()
        self.assertEqual(self.states, ["stopped"])


class TestMpvAudioBackend(unittest.TestCase):
    def tearDown(self) -> None:
        mab._ACTIVE_BACKEND_REF = None

    def test_init_passes_buffer_cache_readahead_and_log_handler(self) -> None:
        created: list[_FakeMPV] = []

        def _factory(**kwargs):
            inst = _FakeMPV(**kwargs)
            created.append(inst)
            return inst

        fake_module = SimpleNamespace(MPV=_factory)
        with mock.patch.object(mab, "_import_mpv", return_value=fake_module):
            backend = mab.MpvAudioBackend()
            try:
                self.assertEqual(len(created), 1)
                kwargs = created[0].init_kwargs
                self.assertEqual(kwargs["audio_buffer"], 0.6)
                self.assertEqual(kwargs["cache"], "yes")
                self.assertEqual(kwargs["demuxer_max_bytes"], "64MiB")
                self.assertEqual(kwargs["demuxer_readahead_secs"], 20)
                self.assertEqual(kwargs["audio_stream_silence"], "yes")
                self.assertTrue(callable(kwargs["log_handler"]))
            finally:
                backend.release()

    def test_init_fallback_when_extended_option_fails(self) -> None:
        calls: list[dict] = []

        class _StrictFakeMPV(_FakeMPV):
            def __init__(self, **kwargs) -> None:
                calls.append(dict(kwargs))
                if "audio_stream_silence" in kwargs:
                    raise ValueError("unknown option audio_stream_silence")
                super().__init__(**kwargs)

        fake_module = SimpleNamespace(MPV=_StrictFakeMPV)
        with mock.patch.object(mab, "_import_mpv", return_value=fake_module):
            backend = mab.MpvAudioBackend()
            try:
                self.assertGreaterEqual(len(calls), 2)
                self.assertIsNotNone(backend._mpv)
                self.assertEqual(backend._mpv.audio_buffer, 0.6)
                self.assertEqual(backend._mpv.cache, "yes")
                self.assertEqual(backend._mpv.demuxer_max_bytes, "64MiB")
                self.assertEqual(backend._mpv.demuxer_readahead_secs, 20)
            finally:
                backend.release()

    def test_mpv_log_handler_forwards_warn_error_fatal_and_redacts(self) -> None:
        with self.assertLogs("melomaniac.audio.mpv", level="WARNING") as cm:
            mab._mpv_log_handler("info", "cplayer", "ignored info message")
            mab._mpv_log_handler("debug", "ao/wasapi", "ignored debug message")
            mab._mpv_log_handler("warn", "ao/wasapi", "underrun Bearer top_secret_123")
            mab._mpv_log_handler("error", "ffmpeg", "stream failed for /home/alice/file.mp3")
            mab._mpv_log_handler("fatal", "cplayer", "fatal audio error sp_dc=cookie_xyz")

        self.assertEqual(len(cm.output), 3)
        joined = "\n".join(cm.output)
        self.assertIn("WARNING:melomaniac.audio.mpv:[ao/wasapi] underrun", joined)
        self.assertIn("ERROR:melomaniac.audio.mpv:[ffmpeg] stream failed", joined)
        self.assertIn("CRITICAL:melomaniac.audio.mpv:[cplayer] fatal audio error", joined)
        self.assertNotIn("top_secret_123", joined)
        self.assertNotIn("/home/alice/", joined)
        self.assertNotIn("cookie_xyz", joined)

    def test_get_diagnostics_initialized_lazy_and_broken_props(self) -> None:
        # Caso lazy_init sin instancia _mpv aún
        lazy = mab.MpvAudioBackend(lazy_init=True)
        diag_lazy = lazy.get_diagnostics()
        self.assertEqual(
            diag_lazy,
            {
                "backend": "libmpv",
                "ao": None,
                "audio_buffer": None,
                "cache": None,
                "demuxer_cache_duration": None,
                "paused_for_cache": None,
            },
        )
        lazy.release()

        # Caso inicializado
        fake_module = SimpleNamespace(MPV=_FakeMPV)
        with mock.patch.object(mab, "_import_mpv", return_value=fake_module):
            backend = mab.MpvAudioBackend()
            try:
                diag = backend.get_diagnostics()
                self.assertEqual(diag["backend"], "libmpv")
                self.assertEqual(diag["ao"], "wasapi")
                self.assertEqual(diag["audio_buffer"], 0.6)
                self.assertEqual(diag["cache"], "yes")
                self.assertEqual(diag["demuxer_cache_duration"], 19.25)
                self.assertIs(diag["paused_for_cache"], False)

                active = mab.get_active_audio_diagnostics()
                self.assertEqual(active, diag)

                # Propiedades que lanzan excepción no deben romper get_diagnostics()
                class _BrokenMPV:
                    @property
                    def current_ao(self):
                        raise RuntimeError("boom")

                    @property
                    def ao(self):
                        raise RuntimeError("boom")

                    @property
                    def audio_buffer(self):
                        raise RuntimeError("boom")

                    @property
                    def cache(self):
                        raise RuntimeError("boom")

                    @property
                    def demuxer_cache_duration(self):
                        raise RuntimeError("boom")

                    @property
                    def paused_for_cache(self):
                        raise RuntimeError("boom")

                    def terminate(self):
                        pass

                backend._mpv = _BrokenMPV()
                safe_diag = backend.get_diagnostics()
                self.assertEqual(safe_diag["backend"], "libmpv")
                self.assertIsNone(safe_diag["ao"])
                self.assertIsNone(safe_diag["audio_buffer"])
            finally:
                backend.release()

        self.assertIsNone(mab.get_active_audio_diagnostics())


if __name__ == "__main__":
    unittest.main()
