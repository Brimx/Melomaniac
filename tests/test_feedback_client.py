"""Pruebas unitarias para el cliente de feedback in-app (F2) y el atajo F2."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
import hashlib
import json
import threading
import types
import unittest
from urllib.parse import parse_qs, urlparse

import flet as ft
import httpx

from core.config import (
    APP_VERSION,
    FEEDBACK_MAX_LAST_ACTION_CHARS,
    FEEDBACK_MAX_LOG_CHARS,
)
from services.feedback_client import (
    FeedbackContext,
    PowCancelledError,
    _parse_retry_after,
    build_github_issue_url,
    collect_context,
    format_fallback_report,
    leading_zero_bits,
    redact_text,
    solve_pow,
    submit_feedback,
)
from ui.shell.keymap import format_shortcut_hint, match_shortcut


class RedactAndContextTests(unittest.TestCase):
    def test_redact_text_masks_secrets_paths_and_emails(self) -> None:
        raw = (
            "Token github_pat_1234567890abcdefghijklmno y ghp_1234567890abcdefghij\n"
            "Authorization: Bearer eyJhbGciOi.payload.sig\n"
            "Cookie: sp_dc=supersecreto123; sp_key=otrosecreto456\n"
            "Ruta Linux /home/santi/Musica y macOS /Users/ana/Audio y Win C:\\Users\\luis\\Docs\n"
            "Contacto: usuario@ejemplo.com"
        )
        cleaned = redact_text(raw)
        self.assertNotIn("1234567890abcdefghij", cleaned)
        self.assertNotIn("eyJhbGciOi", cleaned)
        self.assertNotIn("supersecreto123", cleaned)
        self.assertNotIn("otrosecreto456", cleaned)
        self.assertNotIn("/home/santi", cleaned)
        self.assertNotIn("/Users/ana", cleaned)
        self.assertNotIn("C:\\Users\\luis", cleaned)
        self.assertNotIn("usuario@ejemplo.com", cleaned)
        self.assertIn("/home/[redactado]/Musica", cleaned)
        self.assertIn("/Users/[redactado]/Audio", cleaned)
        self.assertIn("C:\\Users\\[redactado]\\Docs", cleaned)
        self.assertIn("Bearer [redactado]", cleaned)

    def test_redact_text_hides_private_servers_and_every_query(self) -> None:
        out = redact_text(
            "ConnectError http://192.168.1.5:4533/rest/stream.view?u=ana&t=9f86d0818&s=abc123 "
            "url='https://addon.example/CLAVESECRETA/stream/7' https://user:pw@casa.example/x "
            "https://music.youtube.com/watch?v=abc https://api.deezer.com/track/7"
        )
        for secret in ("192.168", "ana", "9f86d0818", "addon.example", "CLAVESECRETA", "pw", "casa", "v=abc"):
            self.assertNotIn(secret, out)
        self.assertIn("https://music.youtube.com/watch?", out)
        self.assertIn("https://api.deezer.com/track/7", out)

    def test_redact_text_masks_run_media_media_and_var_home(self) -> None:
        raw = (
            "USB en /run/media/santi/DiscoExterno/album.flac\n"
            "Montaje en /media/ana/Musica/tema.mp3\n"
            "Silverblue en /var/home/luis/Descargas/lista.m3u8"
        )
        cleaned = redact_text(raw)
        self.assertNotIn("santi", cleaned)
        self.assertNotIn("ana", cleaned)
        self.assertNotIn("luis", cleaned)
        self.assertIn("/run/media/[redactado]/DiscoExterno/album.flac", cleaned)
        self.assertIn("/media/[redactado]/Musica/tema.mp3", cleaned)
        self.assertIn("/var/home/[redactado]/Descargas/lista.m3u8", cleaned)

    def test_build_github_issue_url_respects_encoded_limit_for_cyrillic_and_cjk(self) -> None:
        cyrillic_msg = "Ошибка воспроизведения " + ("Кириллица " * 250)
        url_cyr = build_github_issue_url("bug", cyrillic_msg, None, include_context=False)
        self.assertLessEqual(len(url_cyr), 6000)
        self.assertIn("Recortado", parse_qs(urlparse(url_cyr).query)["body"][0])

        cjk_msg = "再生エラー " + ("日本語テスト漢字" * 200)
        url_cjk = build_github_issue_url("bug", cjk_msg, None, include_context=False)
        self.assertLessEqual(len(url_cjk), 6000)
        self.assertIn("Recortado", parse_qs(urlparse(url_cjk).query)["body"][0])

    def test_collect_context_respects_worker_limits(self) -> None:
        long_lines = [f"[INFO] línea {i} /home/alice/file.mp3 " + ("x" * 120) for i in range(60)]
        ctx = collect_context(log_lines=long_lines, last_action="a" * 500)
        payload = ctx.to_payload()
        self.assertEqual(payload["version"], APP_VERSION)
        self.assertLessEqual(len(payload["log_tail"]), FEEDBACK_MAX_LOG_CHARS)
        self.assertLessEqual(len(payload["ultima_accion"]), FEEDBACK_MAX_LAST_ACTION_CHARS)
        self.assertNotIn("alice", payload["log_tail"])

    def test_fallback_report_and_github_url_respect_consent(self) -> None:
        ctx = FeedbackContext(
            version="4.12.0",
            so="Linux 6.12",
            arch="x86_64",
            canal="appimage",
            idioma="es-CO",
            log_tail="ERROR en /home/santi/test.mp3",
            ultima_accion="Cargar playlist",
        )
        with_ctx = format_fallback_report("bug", "Falla al abrir cola", ctx, include_context=True)
        self.assertIn("### Entorno", with_ctx)
        self.assertIn("/home/[redactado]/test.mp3", with_ctx)

        without_ctx = format_fallback_report("idea", "Añadir modo compacto", ctx, include_context=False)
        self.assertNotIn("### Entorno", without_ctx)
        self.assertNotIn("Log reciente", without_ctx)

        url = build_github_issue_url("question", "¿Cómo exportar a M3U?\nMás detalle", ctx, include_context=False)
        parsed = urlparse(url)
        qs = parse_qs(parsed.query)
        self.assertEqual(qs["labels"], ["from-app,question"])
        self.assertEqual(qs["title"], ["¿Cómo exportar a M3U?"])


class PowTests(unittest.TestCase):
    def test_solve_pow_meets_difficulty(self) -> None:
        challenge = "eyJ0cyI6MSwibm9uY2VTZXJ2ZXIiOiJhYmNkIn0=.0123456789abcdef"
        nonce = solve_pow(challenge, 10)
        self.assertIsInstance(nonce, str)
        digest = hashlib.sha256(f"{challenge}:{nonce}".encode("utf-8")).digest()
        self.assertGreaterEqual(leading_zero_bits(digest), 10)

    def test_solve_pow_rejects_invalid_difficulty(self) -> None:
        with self.assertRaises(ValueError):
            solve_pow("abc.def", 0)
        with self.assertRaises(ValueError):
            solve_pow("abc.def", 40)

    def test_solve_pow_cancels_cleanly_via_event(self) -> None:
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(PowCancelledError):
            solve_pow("cancel.test", 22, cancel_event=cancel)


class SubmitFeedbackTests(unittest.IsolatedAsyncioTestCase):
    async def test_submit_success_and_headers(self) -> None:
        captured: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/challenge":
                captured["ch_ua"] = request.headers.get("user-agent")
                return httpx.Response(200, json={"challenge": "c1.sig", "difficulty": 8})
            if request.url.path == "/feedback":
                captured["post_ua"] = request.headers.get("user-agent")
                captured["client"] = request.headers.get("x-melomaniac-client")
                captured["body"] = json.loads(request.content.decode("utf-8"))
                return httpx.Response(
                    200,
                    json={"number": 42, "url": "https://github.com/Brimx/Melomaniac/issues/42"},
                )
            return httpx.Response(404, json={"error": "no encontrado"})

        ctx = FeedbackContext(version=APP_VERSION, so="Linux", arch="x86_64", canal="source", idioma="es")
        res = await submit_feedback(
            "bug",
            "Se congela al abrir la vista de Biblioteca",
            ctx,
            include_context=True,
            transport=httpx.MockTransport(handler),
        )
        self.assertTrue(res.ok)
        self.assertEqual(res.issue_number, 42)
        self.assertFalse(res.duplicate)
        self.assertEqual(captured["ch_ua"], f"Melomaniac/{APP_VERSION}")
        self.assertEqual(captured["post_ua"], f"Melomaniac/{APP_VERSION}")
        self.assertEqual(captured["client"], f"app/{APP_VERSION}")
        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(body["hp"], "")
        self.assertEqual(body["tipo"], "bug")
        self.assertIn("contexto", body)
        nonce = body["pow"]["nonce"]
        self.assertIsInstance(nonce, str)
        digest = hashlib.sha256(f"c1.sig:{nonce}".encode("utf-8")).digest()
        self.assertGreaterEqual(leading_zero_bits(digest), 8)

    async def test_submit_without_context_omits_context_field(self) -> None:
        captured_body: dict[str, object] = {}

        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/challenge":
                return httpx.Response(200, json={"challenge": "c2.sig", "difficulty": 6})
            captured_body.update(json.loads(request.content.decode("utf-8")))
            return httpx.Response(200, json={"number": 7, "url": "https://example.test/7", "duplicate": True})

        ctx = FeedbackContext(version=APP_VERSION, log_tail="algo privado")
        res = await submit_feedback(
            "idea",
            "Agregar filtro por duración en la vista de gestión",
            ctx,
            include_context=False,
            transport=httpx.MockTransport(handler),
        )
        self.assertTrue(res.ok)
        self.assertTrue(res.duplicate)
        self.assertNotIn("contexto", captured_body)

    async def test_submit_rate_limit_and_502(self) -> None:
        def handler_429(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/challenge":
                return httpx.Response(200, json={"challenge": "c3.sig", "difficulty": 6})
            return httpx.Response(
                429,
                headers={"retry-after": "60"},
                json={"error": "demasiadas solicitudes"},
            )

        res_429 = await submit_feedback(
            "bug",
            "Error reproducible al pulsar reproducir",
            transport=httpx.MockTransport(handler_429),
        )
        self.assertFalse(res_429.ok)
        self.assertEqual(res_429.status_code, 429)
        self.assertEqual(res_429.retry_after, 60)
        self.assertIn("60 s", res_429.error)

        def handler_502(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/challenge":
                return httpx.Response(200, json={"challenge": "c4.sig", "difficulty": 6})
            return httpx.Response(502, json={"error": "GitHub no disponible"})

        res_502 = await submit_feedback(
            "question",
            "¿Cuál es la diferencia entre exportar M3U y M3U8?",
            transport=httpx.MockTransport(handler_502),
        )
        self.assertFalse(res_502.ok)
        self.assertEqual(res_502.status_code, 502)

    async def test_submit_rejects_short_message_locally(self) -> None:
        called = False

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(500)

        res = await submit_feedback("bug", "corto", transport=httpx.MockTransport(handler))
        self.assertFalse(res.ok)
        self.assertFalse(called)

    async def test_submit_handles_network_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("sin red", request=request)

        res = await submit_feedback(
            "bug",
            "Mensaje suficientemente largo para pasar validación",
            transport=httpx.MockTransport(handler),
        )
        self.assertFalse(res.ok)
        self.assertIn("Copiar informe", res.error)

    async def test_parse_retry_after_http_date_and_429(self) -> None:
        future_dt = datetime.now(timezone.utc) + timedelta(seconds=90)
        future_hdr = format_datetime(future_dt, usegmt=True)
        resp_future = httpx.Response(429, headers={"retry-after": future_hdr})
        parsed = _parse_retry_after(resp_future)
        self.assertIsNotNone(parsed)
        assert parsed is not None
        self.assertGreaterEqual(parsed, 80)
        self.assertLessEqual(parsed, 95)

        past_dt = datetime.now(timezone.utc) - timedelta(seconds=30)
        resp_past = httpx.Response(429, headers={"retry-after": format_datetime(past_dt, usegmt=True)})
        self.assertIsNone(_parse_retry_after(resp_past))

        def handler_429_date(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/challenge":
                return httpx.Response(200, json={"challenge": "c5.sig", "difficulty": 6})
            return httpx.Response(
                429,
                headers={"retry-after": future_hdr},
                json={"error": "demasiadas solicitudes"},
            )

        res = await submit_feedback(
            "bug",
            "Error reproducible con fecha HTTP en Retry-After",
            transport=httpx.MockTransport(handler_429_date),
        )
        self.assertFalse(res.ok)
        self.assertEqual(res.status_code, 429)
        self.assertIsNotNone(res.retry_after)

    async def test_submit_post_timeout_warns_possible_registration(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path == "/challenge":
                return httpx.Response(200, json={"challenge": "c6.sig", "difficulty": 6})
            raise httpx.ReadTimeout("timeout en post", request=request)

        res = await submit_feedback(
            "bug",
            "Mensaje suficientemente largo para probar timeout en POST",
            transport=httpx.MockTransport(handler),
        )
        self.assertFalse(res.ok)
        self.assertIn("pudo haberse registrado", res.error)

    async def test_submit_respects_cancel_event(self) -> None:
        cancel = threading.Event()
        cancel.set()
        called = False

        def handler(_request: httpx.Request) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(500)

        res = await submit_feedback(
            "bug",
            "Mensaje suficientemente largo para probar cancelación",
            transport=httpx.MockTransport(handler),
            cancel_event=cancel,
        )
        self.assertFalse(res.ok)
        self.assertFalse(called)
        self.assertIn("cancelado", res.error.lower())


class KeymapF2Tests(unittest.TestCase):
    def test_f2_shortcut_matches_even_inside_input(self) -> None:
        ev = types.SimpleNamespace(key="F2", ctrl=False, shift=False, alt=False, meta=False)
        sc_outside = match_shortcut(ev, in_text_input=False)
        sc_inside = match_shortcut(ev, in_text_input=True)
        self.assertIsNotNone(sc_outside)
        self.assertIsNotNone(sc_inside)
        assert sc_outside is not None and sc_inside is not None
        self.assertEqual(sc_outside.action, "open_feedback")
        self.assertEqual(sc_inside.action, "open_feedback")
        self.assertEqual(format_shortcut_hint("open_feedback"), "F2")


class FeedbackDialogSmokeTests(unittest.TestCase):
    @staticmethod
    def _walk_controls(ctrl: object) -> list[object]:
        found: list[object] = []
        if ctrl is None:
            return found
        found.append(ctrl)
        content = getattr(ctrl, "content", None)
        if content is not None:
            found.extend(FeedbackDialogSmokeTests._walk_controls(content))
        controls = getattr(ctrl, "controls", None)
        if isinstance(controls, (list, tuple)):
            for child in controls:
                found.extend(FeedbackDialogSmokeTests._walk_controls(child))
        actions = getattr(ctrl, "actions", None)
        if isinstance(actions, (list, tuple)):
            for act in actions:
                found.extend(FeedbackDialogSmokeTests._walk_controls(act))
        return found

    def test_open_feedback_dialog_constructs_and_deduplicates(self) -> None:
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        shown: list[object] = []
        page = types.SimpleNamespace(
            services=[],
            overlay=[],
            show_dialog=lambda d: (setattr(d, "open", True), shown.append(d)),
            update=lambda: None,
        )
        dlg1 = open_feedback_dialog(
            page,
            log_lines=["[INFO] prueba /home/santi/audio.mp3"],
            last_action="Cargar playlist",
        )
        dlg2 = open_feedback_dialog(page, log_lines=[], last_action="")
        self.assertIsNotNone(dlg1)
        self.assertIs(dlg1, dlg2)
        self.assertEqual(len(shown), 1)

    def test_feedback_dialog_checkbox_unchecked_by_default(self) -> None:
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        page = types.SimpleNamespace(
            services=[],
            overlay=[],
            show_dialog=lambda d: setattr(d, "open", True),
            update=lambda: None,
        )
        dlg = open_feedback_dialog(page, log_lines=["[INFO] linea"], last_action="Acción")
        self.assertIsNotNone(dlg)
        checkboxes = [c for c in self._walk_controls(dlg) if isinstance(c, ft.Checkbox)]
        self.assertEqual(len(checkboxes), 1)
        self.assertTrue(checkboxes[0].value)

    def test_mobile_feedback_scales_actions_and_wraps_diagnostic_label(self) -> None:
        from unittest.mock import patch

        from core.i18n import t
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        for scale in (100, 130):
            page = types.SimpleNamespace(width=360, height=740, show_dialog=lambda d: setattr(d, "open", True))
            with (
                patch("ui.dialogs.feedback_dialog.is_compact", return_value=True),
                patch("ui.mobile.is_compact", return_value=True),
                patch("ui.components.scaling._is_mobile_scale_active", return_value=True),
                patch("services.settings_store.get_ui_scale", return_value=scale),
            ):
                dialog = open_feedback_dialog(page)
            self.assertTrue(dialog.scrollable)
            heights = [action.height for action in dialog.actions]
            controls = self._walk_controls(dialog)
            field = next(control for control in controls if isinstance(control, ft.TextField))
            submit_label = dialog.actions[-1].content.controls[-1]
            self.assertEqual(heights[0], heights[1])
            if scale == 100:
                compact_height = heights[0]
                compact_field_size = field.text_size
                compact_action_size = submit_label.size
            else:
                self.assertGreater(heights[0], compact_height)
                self.assertGreater(field.text_size, compact_field_size)
                self.assertGreater(submit_label.size, compact_action_size)

            label = t("dialogs.feedback.include_diag_label")
            checkbox = next(control for control in controls if isinstance(control, ft.Checkbox))
            label_button = next(
                control for control in controls
                if isinstance(control, ft.Container) and getattr(control.content, "value", None) == label
            )
            preview_button = next(control for control in controls if isinstance(control, ft.TextButton))
            self.assertEqual(checkbox.semantics_label, label)
            self.assertTrue(label_button.expand)
            self.assertTrue(checkbox.value)
            self.assertFalse(preview_button.disabled)
            label_button.on_click(None)
            self.assertFalse(checkbox.value)
            self.assertTrue(preview_button.disabled)
            label_button.on_click(None)
            self.assertTrue(checkbox.value)
            self.assertFalse(preview_button.disabled)

    def test_feedback_dialog_does_not_open_over_other_modal(self) -> None:
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        other_dlg = ft.AlertDialog(open=True)
        page = types.SimpleNamespace(
            services=[],
            overlay=[other_dlg],
            show_dialog=lambda d: setattr(d, "open", True),
            update=lambda: None,
        )
        self.assertIsNone(open_feedback_dialog(page, log_lines=[], last_action=""))

        page_update = types.SimpleNamespace(
            services=[],
            overlay=[],
            _update_dialog_active=ft.AlertDialog(open=True),
            show_dialog=lambda d: setattr(d, "open", True),
            update=lambda: None,
        )
        self.assertIsNone(open_feedback_dialog(page_update, log_lines=[], last_action=""))

    def test_feedback_dialog_blocks_double_submit_across_reopen(self) -> None:
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        page = types.SimpleNamespace(
            services=[],
            overlay=[],
            _feedback_sending=True,
            show_dialog=lambda d: setattr(d, "open", True),
            update=lambda: None,
        )
        dlg = open_feedback_dialog(page, log_lines=[], last_action="")
        self.assertIsNotNone(dlg)
        assert dlg is not None
        submit_btn = dlg.actions[-1]
        self.assertTrue(submit_btn.disabled)

        # Cerrar y reabrir mientras sigue enviando mantiene el bloqueo
        dlg.open = False
        dlg.on_dismiss(None)
        dlg2 = open_feedback_dialog(page, log_lines=[], last_action="")
        self.assertIsNotNone(dlg2)
        assert dlg2 is not None
        self.assertIsNot(dlg, dlg2)
        self.assertTrue(dlg2.actions[-1].disabled)


if __name__ == "__main__":
    unittest.main()
