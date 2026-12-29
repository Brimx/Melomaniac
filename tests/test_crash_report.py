"""Pruebas unitarias para captura de tracebacks y diagnóstico enriquecido."""

from __future__ import annotations

from pathlib import Path
import logging
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

from services import crash_report, diag_log
from services.feedback_client import collect_context
from services.media3_audio_backend import Media3AudioBackend


class TestCrashReport(unittest.TestCase):
    def test_record_and_read_redacted_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            try:
                raise RuntimeError("Fallo con Bearer secret_token_123 en /home/alice/musica y alice@example.com")
            except RuntimeError as exc:
                written = crash_report.record_exception("unit.test", exc, config_dir=cfg)

            self.assertIn("RuntimeError", written)
            self.assertIn("Traceback:", written)
            self.assertNotIn("secret_token_123", written)
            self.assertNotIn("alice@example.com", written)
            self.assertNotIn("/home/alice/", written)

            loaded = crash_report.read_last_crash(config_dir=cfg)
            self.assertIn("Source: unit.test", loaded)
            self.assertIn("RuntimeError", loaded)

    def test_record_asyncio_exception(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            err = ValueError("boom async")
            crash_report.record_asyncio_exception(
                {"message": "Task exception was never retrieved", "exception": err},
                config_dir=cfg,
            )
            loaded = crash_report.read_last_crash(config_dir=cfg)
            self.assertIn("Source: asyncio", loaded)
            self.assertIn("ValueError: boom async", loaded)

    def test_read_last_fault_falls_back_to_prev(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            crash_report.fault_log_path(cfg).write_text("", encoding="utf-8")
            crash_report.prev_fault_log_path(cfg).write_text(
                "Fatal Python error: Segmentation fault\nCurrent thread 0x1",
                encoding="utf-8",
            )
            loaded = crash_report.read_last_fault(config_dir=cfg)
            self.assertIn("Segmentation fault", loaded)

    def test_build_diagnostics_text_includes_android_and_tracebacks(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            try:
                raise KeyError("missing_stream")
            except KeyError as exc:
                crash_report.record_exception("player", exc, config_dir=cfg)

            android_diag = {
                "device": "Xiaomi Redmi Note 12",
                "android": "14 (API 34)",
                "abi": "arm64-v8a",
                "mem_avail_mb": 420,
                "mem_total_mb": 4096,
                "low_memory": True,
                "exit_reasons": [
                    "[2026-12-24T12:00:00Z] LOW_MEMORY (pss=310MB, rss=480MB) — lmkd kill"
                ],
                "media3_errors": [
                    "[2026-12-24T11:59:50Z] exo_player — ERROR_CODE_IO_NETWORK_CONNECTION_FAILED"
                ],
                "native_crash": "java.lang.IllegalStateException: ForegroundServiceStartNotAllowedException\n\tat com.brimx.media3.MelomaniacMediaService.onCreate",
            }
            text = crash_report.build_diagnostics_text(
                log_lines=["[AUDIO] Reproduciendo pista", "[WARN] Bearer tok_xyz"],
                audio_backend="Media3AudioBackend",
                android_diag=android_diag,
                config_dir=cfg,
            )
            self.assertIn("Audio backend: Media3AudioBackend", text)
            self.assertIn("Android device: Xiaomi Redmi Note 12", text)
            self.assertIn("Android RAM: 420 MB avail / 4096 MB total [LOW MEMORY]", text)
            self.assertIn("LOW_MEMORY (pss=310MB, rss=480MB)", text)
            self.assertIn("ERROR_CODE_IO_NETWORK_CONNECTION_FAILED", text)
            self.assertIn("ForegroundServiceStartNotAllowedException", text)
            self.assertIn("--- Last Python traceback ---", text)
            self.assertIn("KeyError: 'missing_stream'", text)
            self.assertIn("--- Recent session log ---", text)
            self.assertNotIn("tok_xyz", text)

    def test_collect_context_includes_android_diag(self) -> None:
        ctx = collect_context(
            log_lines=["[AUDIO] Start"],
            last_action="Play",
            android_diag={
                "device": "Samsung SM-A245M",
                "android": "14 (API 34)",
                "exit_reasons": ["[2026-12-24T12:00:00Z] CRASH (pss=220MB, rss=300MB)"],
                "media3_errors": ["[2026-12-24T11:59:00Z] exo_player — ERROR_CODE_DECODER_INIT_FAILED"],
            },
        )
        self.assertIn("Android 14 (API 34)", ctx.so)
        self.assertIn("CRASH (pss=220MB, rss=300MB)", ctx.log_tail)
        self.assertIn("ERROR_CODE_DECODER_INIT_FAILED", ctx.log_tail)


class TestMedia3DiagnosticsWiring(unittest.IsolatedAsyncioTestCase):
    async def test_player_error_event_and_get_diagnostics(self) -> None:
        errors: list[dict] = []

        class _Ctrl:
            async def get_diagnostics(self) -> dict:
                return {"device": "Pixel 7", "android": "15 (API 35)"}

        fake_page = SimpleNamespace(overlay=[], update=lambda: None)
        backend = Media3AudioBackend(
            fake_page,
            on_player_error=errors.append,
            control=_Ctrl(),
        )
        backend._handle_player_error_event(
            SimpleNamespace(code="ERROR_CODE_AUDIO_TRACK_INIT_FAILED", message="AudioTrack init failed")
        )
        self.assertEqual(len(errors), 1)
        self.assertEqual(errors[0]["code"], "ERROR_CODE_AUDIO_TRACK_INIT_FAILED")

        diag = await backend.get_diagnostics()
        self.assertEqual(diag["device"], "Pixel 7")

    async def test_volume_sync_and_pushed_position_cache(self) -> None:
        volumes: list[float] = []
        positions: list[int] = []
        set_vol_calls: list[float] = []
        rpc_pos_calls: list[int] = []

        class _Ctrl:
            async def set_volume(self, volume: float) -> bool:
                set_vol_calls.append(volume)
                return True

            async def get_position(self) -> int:
                rpc_pos_calls.append(1)
                return 999

        fake_page = SimpleNamespace(overlay=[], update=lambda: None)
        backend = Media3AudioBackend(
            fake_page,
            on_position_change=lambda e: positions.append(e.position),
            on_volume_change=volumes.append,
            control=_Ctrl(),
        )
        self.assertTrue(backend.uses_system_volume)

        # Asignar .volume o .update() NO debe sobrescribir el volumen del sistema Android.
        backend.volume = 1.0
        backend.update()
        self.assertEqual(set_vol_calls, [])

        # Evento de volumen del hardware Android actualiza la UI.
        backend._handle_volume_event(SimpleNamespace(volume=0.35))
        self.assertEqual(volumes, [0.35])
        self.assertAlmostEqual(backend.volume, 0.35)

        # Posición empujada por EventChannel evita RPC bloqueante en get_current_position().
        backend._handle_position_event(SimpleNamespace(position_ms=42000, duration_ms=180000))
        self.assertEqual(positions, [42000])
        self.assertEqual(await backend.get_current_position(), 42000)
        self.assertEqual(rpc_pos_calls, [])


class TestDiagLog(unittest.TestCase):
    def setUp(self) -> None:
        diag_log.shutdown_diag_logging(clear_buffer=True)

    def tearDown(self) -> None:
        diag_log.shutdown_diag_logging(clear_buffer=True)

    def test_redaction_in_ring_buffer_and_rotating_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            diag_log.install_diag_logging(cfg, level=logging.INFO)
            logger = logging.getLogger("melomaniac.test.redact")
            logger.warning(
                "Auth Bearer tok_secret_999 SAPISIDHASH 12345_abc sp_dc=cookie_val "
                "path=/home/alice/music win=C:\\Users\\bob\\music mail=alice@example.com"
            )

            recent = diag_log.get_recent_logs(limit=20)
            self.assertTrue(any("melomaniac.test.redact" in line for line in recent))
            joined_mem = "\n".join(recent)
            for secret in (
                "tok_secret_999",
                "12345_abc",
                "cookie_val",
                "/home/alice/",
                "C:\\Users\\bob\\",
                "alice@example.com",
            ):
                self.assertNotIn(secret, joined_mem)

            # Cerrar handlers antes de salir del TemporaryDirectory en Windows.
            log_file = cfg / "melomaniac.log"
            self.assertTrue(log_file.is_file())
            file_text = log_file.read_text(encoding="utf-8")
            self.assertIn("melomaniac.test.redact", file_text)
            for secret in (
                "tok_secret_999",
                "12345_abc",
                "cookie_val",
                "/home/alice/",
                "C:\\Users\\bob\\",
                "alice@example.com",
            ):
                self.assertNotIn(secret, file_text)
            diag_log.shutdown_diag_logging(clear_buffer=True)

    def test_install_diag_logging_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            root = logging.getLogger()
            before = len(root.handlers)
            diag_log.install_diag_logging(cfg, level=logging.INFO)
            after_first = len(root.handlers)
            diag_log.install_diag_logging(cfg, level=logging.INFO)
            after_second = len(root.handlers)

            self.assertEqual(after_first, before + 2)
            self.assertEqual(after_second, after_first)

            marker = "idempotency-marker-42"
            logging.getLogger("melomaniac.test.idem").info(marker)
            matches = [line for line in diag_log.get_recent_logs() if marker in line]
            self.assertEqual(len(matches), 1)
            diag_log.shutdown_diag_logging(clear_buffer=True)

    def test_install_degrades_silently_without_write_permission(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            with mock.patch.object(
                diag_log,
                "_SafeRotatingFileHandler",
                side_effect=PermissionError("read-only"),
            ):
                diag_log.install_diag_logging(cfg, level=logging.INFO)

            logging.getLogger("melomaniac.test.ro").info("ring-still-works")
            recent = diag_log.get_recent_logs()
            self.assertTrue(any("ring-still-works" in line for line in recent))

    def test_build_diagnostics_text_includes_diag_log_tail_and_audio_diag(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            diag_log.install_diag_logging(cfg, level=logging.INFO)
            logging.getLogger("melomaniac.audio.mpv").warning(
                "[ao/wasapi] buffer underrun Bearer secret_abc"
            )
            text = crash_report.build_diagnostics_text(
                audio_backend="MpvAudioBackend",
                audio_diag={
                    "backend": "libmpv",
                    "ao": "wasapi",
                    "audio_buffer": 0.6,
                    "cache": "yes",
                    "demuxer_cache_duration": 18.5,
                    "paused_for_cache": False,
                },
                config_dir=cfg,
            )
            self.assertIn("Audio diagnostics: backend=libmpv, ao=wasapi, audio_buffer=0.6", text)
            self.assertIn("cache=yes", text)
            self.assertIn("demuxer_cache_duration=18.5", text)
            self.assertIn("paused_for_cache=False", text)
            self.assertIn("--- Recent diagnostic log ---", text)
            self.assertIn("buffer underrun", text)
            self.assertNotIn("secret_abc", text)
            diag_log.shutdown_diag_logging(clear_buffer=True)


if __name__ == "__main__":
    unittest.main()
