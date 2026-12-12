import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core import platform as core_platform
from services.mobile.auth_webview import (
    format_nav_diagnostic,
    get_auth_spec,
    tls_ca_diagnostic,
)


class MobileTlsDiagnosticTests(unittest.TestCase):
    def test_reports_ca_state_without_exposing_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            cache_dir = Path(tmp) / "cache"
            data_dir.mkdir()
            cache_dir.mkdir()
            persist_pem = data_dir / "cacert.pem"
            temp_pem = cache_dir / "tmp99cacert.pem"
            persist_pem.write_text("PEM", encoding="ascii")
            temp_pem.write_text("PEM", encoding="ascii")
            with patch.dict(os.environ, {
                "FLET_APP_STORAGE_DATA": str(data_dir),
                "FLET_APP_STORAGE_CACHE": str(cache_dir),
                "REQUESTS_CA_BUNDLE": "/private/secret-value/missing.pem",
                "CURL_CA_BUNDLE": str(persist_pem),
                "SSL_CERT_FILE": str(temp_pem),
            }), patch("certifi.where", return_value=str(persist_pem)):
                result = tls_ca_diagnostic()
        self.assertIn("certifi=persistente", result)
        self.assertIn("REQUESTS_CA_BUNDLE=ausente", result)
        self.assertIn("CURL_CA_BUNDLE=persistente", result)
        self.assertIn("SSL_CERT_FILE=temporal", result)
        self.assertNotIn("secret-value", result)
        self.assertNotIn(str(persist_pem), result)
        self.assertNotIn(str(temp_pem), result)

    def test_certifi_failure_is_reported_without_exception_details(self):
        with patch("certifi.where", side_effect=RuntimeError("private-secret")):
            result = tls_ca_diagnostic()
        self.assertIn("certifi=no disponible", result)
        self.assertNotIn("private-secret", result)

    def test_desktop_android_tls_verify_returns_true(self):
        with patch.object(core_platform, "is_android", return_value=False):
            self.assertIs(core_platform.android_tls_verify(), True)

    def test_subprocess_materializes_persistent_ca_and_survives_cache_purge(self):
        """Repro en subproceso: borra el temporal tras arrancar y verifica persistencia en todas las pilas."""
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "files_data"
            cache_dir = Path(tmp) / "cache"
            data_dir.mkdir()
            cache_dir.mkdir()
            # Pre-sembrar un PEM viejo para comprobar también la renovación por contenido.
            (data_dir / "cacert.pem").write_text("STALE_PEM", encoding="ascii")
            ephemeral = cache_dir / "tmp12345cacert.pem"
            ephemeral.write_text("TEMP_PEM", encoding="ascii")

            code = """
import os
from pathlib import Path
import certifi
import requests
import requests.utils
import requests.adapters
from core.platform import ensure_android_ca_bundle
from services.mobile.auth_webview import tls_ca_diagnostic

try:
    from curl_cffi.requests import session as curl_sess
except Exception:
    curl_sess = None

ephemeral = Path(os.environ["TEST_EPHEMERAL"])
ca = ensure_android_ca_bundle()
assert ca and Path(ca).is_file(), f"CA faltante: {ca}"
assert Path(ca).parent.resolve() == Path(os.environ["FLET_APP_STORAGE_DATA"]).resolve(), ca
assert Path(ca).read_text(encoding="ascii") == certifi.contents()

# Simular purga de cache/ de Android en segundo plano.
ephemeral.unlink()
assert not ephemeral.exists()

for var in ("REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE", "SSL_CERT_FILE"):
    assert os.environ.get(var) == ca, (var, os.environ.get(var))

assert certifi.where() == ca, certifi.where()
assert requests.utils.DEFAULT_CA_BUNDLE_PATH == ca
assert requests.adapters.DEFAULT_CA_BUNDLE_PATH == ca
if curl_sess is not None and hasattr(curl_sess, "DEFAULT_CACERT"):
    assert curl_sess.DEFAULT_CACERT == ca

diag = tls_ca_diagnostic()
assert "certifi=persistente" in diag, diag
assert "requests=persistente" in diag, diag
assert "REQUESTS_CA_BUNDLE=persistente" in diag, diag
assert "CURL_CA_BUNDLE=persistente" in diag, diag
assert "SSL_CERT_FILE=persistente" in diag, diag
print("SUBPROCESS_OK")
"""
            env = os.environ.copy()
            env.update({
                "FLET_APP_STORAGE_DATA": str(data_dir),
                "FLET_APP_STORAGE_CACHE": str(cache_dir),
                "REQUESTS_CA_BUNDLE": str(ephemeral),
                "CURL_CA_BUNDLE": str(ephemeral),
                "SSL_CERT_FILE": str(ephemeral),
                "TEST_EPHEMERAL": str(ephemeral),
            })
            proc = subprocess.run(
                [sys.executable, "-c", code],
                cwd=str(Path(__file__).resolve().parent.parent),
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(proc.returncode, 0, f"stdout={proc.stdout}\nstderr={proc.stderr}")
            self.assertIn("SUBPROCESS_OK", proc.stdout)


class AppleWebViewRecoveryTests(unittest.TestCase):
    def test_apple_spec_exposes_iforgot_recovery_url(self):
        apple = get_auth_spec("Apple Music")
        self.assertIsNotNone(apple)
        self.assertEqual(
            apple.recovery_url,
            "https://iforgot.apple.com/password/verify/appleid",
        )
        self.assertTrue(apple.recovery_label)
        self.assertEqual(get_auth_spec("Spotify").recovery_url, "")
        self.assertEqual(get_auth_spec("YouTube Music").recovery_url, "")

    def test_format_nav_diagnostic_redacts_paths_and_queries(self):
        msg = format_nav_diagnostic({
            "kind": "blocked_scheme",
            "scheme": "itms-apps",
            "host": "https://iforgot.apple.com/password/verify?token=SECRET123#frag",
            "code": 403,
            "has_url": True,
        })
        self.assertIn("kind=blocked_scheme", msg)
        self.assertIn("scheme=itms-apps", msg)
        self.assertIn("host=iforgot.apple.com", msg)
        self.assertIn("code=403", msg)
        self.assertNotIn("SECRET123", msg)
        self.assertNotIn("verify", msg)
        self.assertEqual(format_nav_diagnostic({"kind": "unknown"}), "")

    def test_apple_webview_dialog_loads_recovery_in_same_webview(self):
        import ui.mobile.auth_webview_dialog as dlg

        created_webviews: list[object] = []

        class _FakeAuthWebView:
            on_nav_diagnostic = None

            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.loaded_urls: list[str] = []
                created_webviews.append(self)

            async def get_cookies(self, url: str):
                return {}

            async def clear_cookies(self):
                return True

            async def load_url(self, url: str) -> None:
                self.loaded_urls.append(url)

            async def reload(self):
                return None

            async def go_back(self):
                return False

        tasks = []

        class _FakePage:
            def __init__(self):
                self.overlay = []

            def run_task(self, coro, *args):
                tasks.append((coro, args))

            def update(self):
                pass

        page = _FakePage()
        fake_mod = SimpleNamespace(AuthWebView=_FakeAuthWebView)
        with patch.dict(sys.modules, {"flet_auth_webview": fake_mod}):
            ok = dlg.open_auth_webview_dialog(page, "Apple Music")
            self.assertTrue(ok)
            self.assertEqual(len(page.overlay), 1)
            self.assertEqual(len(created_webviews), 1)
            self.assertIn("on_nav_diagnostic", created_webviews[0].kwargs)

            # Buscar el botón de recuperación en el árbol del overlay y simular clic.
            def _find_buttons(ctrl):
                out = []
                if getattr(ctrl, "on_click", None) is not None:
                    out.append(ctrl)
                content = getattr(ctrl, "content", None)
                if content is not None:
                    out.extend(_find_buttons(content))
                for child in getattr(ctrl, "controls", None) or []:
                    out.extend(_find_buttons(child))
                return out

            buttons = _find_buttons(page.overlay[0])
            recovery_btn = None
            for b in buttons:
                if "Desbloquear cuenta" in repr(b):
                    recovery_btn = b
                    break
            self.assertIsNotNone(recovery_btn)
            recovery_btn.on_click(None)
            self.assertEqual(len(tasks), 1)
            coro_fn, args = tasks[0]
            asyncio.run(coro_fn(*args))
            # La recuperación se carga dentro del mismo WebView (no sale al navegador).
            self.assertEqual(created_webviews[0].loaded_urls, ["https://iforgot.apple.com/password/verify/appleid"])
            # El overlay permanece abierto para volver e iniciar sesión tras desbloquear.
            self.assertEqual(len(page.overlay), 1)

            # Evento de diagnóstico sin URL completa no falla y registra el resumen seguro.
            on_diag = created_webviews[0].kwargs["on_nav_diagnostic"]
            with self.assertLogs("ui.mobile.auth_webview_dialog", level="INFO") as logs:
                on_diag(SimpleNamespace(data={
                    "kind": "create_window",
                    "scheme": "",
                    "host": "",
                    "has_url": False,
                }))
            self.assertTrue(any("kind=create_window" in m for m in logs.output))


if __name__ == "__main__":
    unittest.main()
