"""Ajustes que contienen RAM y CPU en Windows."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class RendererTest(unittest.TestCase):
    def _renderer(self, **extra: str) -> str:
        env = {k: v for k, v in os.environ.items() if k != "FLET_NO_IMPELLER"} | extra
        code = "import app, os; print(os.environ.get('FLET_NO_IMPELLER'))"
        return subprocess.run(
            [sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True,
        ).stdout.split()[-1]

    @unittest.skipUnless(sys.platform == "win32", "solo Windows")
    def test_windows_uses_skia_but_respects_override(self) -> None:
        self.assertEqual(self._renderer(), "true")
        self.assertEqual(self._renderer(FLET_NO_IMPELLER="false"), "false")


class SharedTlsTest(unittest.TestCase):
    def test_httpx_context_is_created_once(self) -> None:
        from core import platform

        with mock.patch.object(platform, "_HTTPX_CONTEXT", None), \
             mock.patch.object(platform, "is_android", return_value=False), \
             mock.patch("httpx.create_ssl_context", side_effect=object) as create:
            self.assertIs(platform.shared_httpx_verify(), platform.shared_httpx_verify())
        create.assert_called_once()

    def test_requests_sessions_share_verifying_context(self) -> None:
        import ssl

        import requests

        from core import platform

        clean = {k: v for k, v in os.environ.items() if k not in platform._CA_ENV_VARS}
        contexts = []
        for _ in range(2):
            with mock.patch.object(platform, "is_android", return_value=False), \
                 mock.patch.dict(os.environ, clean, clear=True):
                session = platform.share_requests_tls(requests.Session())
            adapter = session.get_adapter("https://img.example")
            contexts.append(adapter.poolmanager.connection_pool_kw["ssl_context"])
            with self.assertRaises(ValueError):
                adapter.cert_verify(mock.Mock(), "https://img.example", False, None)
        self.assertIs(contexts[0], contexts[1])
        self.assertEqual(contexts[0].verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(contexts[0].check_hostname)

    def test_covers_reuse_session_and_release_connection(self) -> None:
        from services import cover_cache

        resp = mock.MagicMock(status_code=404)
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(cover_cache, "_SESSION", None), \
             mock.patch.object(cover_cache.requests, "Session") as factory:
            factory.return_value.get.return_value = resp
            for stem in ("a", "b"):
                self.assertIsNone(cover_cache.download_image_to("https://img.example/x", tmp, stem))
        factory.assert_called_once()
        factory.return_value.close.assert_not_called()
        self.assertEqual(resp.close.call_count, 2)


class ProfileScanTest(unittest.TestCase):
    def test_known_location_skips_walk_and_unknown_falls_back(self) -> None:
        from services.browser_session import _limit_ytdlp_profile_scan

        original = mock.Mock(spec=[], return_value=iter(["recorrido"]))
        module = SimpleNamespace(_find_files=original)
        _limit_ytdlp_profile_scan(module)
        limited = module._find_files
        _limit_ytdlp_profile_scan(module)
        self.assertIs(module._find_files, limited)

        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(list(limited(tmp, "Cookies", None)), ["recorrido"])
            db = Path(tmp) / "Network" / "Cookies"
            db.parent.mkdir()
            db.touch()
            self.assertEqual(list(limited(tmp, "Cookies", None)), [str(db)])
        original.assert_called_once()

    def test_ytdlp_still_exposes_the_patched_function(self) -> None:
        import inspect

        from yt_dlp import cookies

        self.assertIn("_find_files(", inspect.getsource(cookies._extract_chrome_cookies))


if __name__ == "__main__":
    unittest.main()
