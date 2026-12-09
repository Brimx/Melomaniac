"""Verifica el transporte seleccionado por la fábrica con HTTP local simulado."""
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import requests

from services.platforms import spotify


class SpotifyAndroidTransportTest(unittest.TestCase):
    def test_timeout_and_cookie_session(self):
        cookies = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                cookies.append(self.headers.get("Cookie"))
                self.send_response(200)
                self.send_header("Set-Cookie", "fixture=sample; Path=/")
                self.end_headers()

            def log_message(self, *args):
                pass

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with patch("core.platform.is_android", return_value=True):
                    client = spotify._make_spotify_config().client
                self.addCleanup(client.close)
                self.assertIsInstance(client._client, requests.Session)
                url = f"http://127.0.0.1:{server.server_port}/"
                with patch.object(client._client, "send", wraps=client._client.send) as send:
                    for _ in range(2):
                        self.assertEqual(client.get(url, danger=True).status_code, 200)
                self.assertEqual([c.kwargs["timeout"] for c in send.call_args_list],
                                 [spotify.CFG_SPOTIFY_HTTP_TIMEOUT] * 2)
                self.assertEqual(cookies, [None, "fixture=sample"])
            finally:
                server.shutdown()
                thread.join()

    def test_fallback_logs_only_exception_type(self):
        with patch("core.platform.is_android", return_value=True), \
             patch("spotapi.http.request.StdClient.__init__", side_effect=RuntimeError("private-fixture")), \
             self.assertLogs(spotify.__name__, level="WARNING") as logs:
            config = spotify._make_spotify_config()
        self.assertIsNotNone(config.client)
        self.assertIn("curl_cffi (RuntimeError)", logs.output[0])
        self.assertNotIn("private-fixture", logs.output[0])
