"""Verifica el transporte seleccionado por la fábrica con HTTP local simulado."""
import os
import tempfile
import threading
import unittest
from types import SimpleNamespace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import certifi
import requests

from core.platform import ensure_android_ca_bundle
from services.authentication import SessionRejectedError
from services.platforms import spotify


class SpotifyAndroidTransportTest(unittest.TestCase):
    def test_library_probe_preserves_the_android_http_401(self):
        with patch("core.platform.is_android", return_value=True):
            transport = spotify._make_spotify_config().client
        self.addCleanup(transport.close)
        transport.fail_exception = RuntimeError
        client = spotify.SpotifyClient()
        client._sp_login = SimpleNamespace(client=transport)
        response = requests.Response()
        response.status_code = 401
        response._content = b"{}"
        with (
            patch.object(spotify, "PrivatePlaylist", return_value=SimpleNamespace(
                base=SimpleNamespace(part_hash=lambda _: "fixture-hash"),
            )),
            patch.object(transport, "build_request", return_value=response),
            self.assertRaises(SessionRejectedError),
        ):
            client._spotify_library_page(limit=1, offset=0)

    def test_public_playlist_without_login_retains_explicit_flag_across_pages(self):
        def page(track_id, explicit):
            return {"data": {"playlistV2": {
                "name": "Public mix",
                "content": {"totalCount": 2, "items": [{"itemV2": {"data": {
                    "__typename": "Track", "uri": f"spotify:track:{track_id}",
                    "name": track_id, "contentRating": {"label": "EXPLICIT" if explicit else "NONE"},
                }}}]},
            }}}

        with (
            patch("core.platform.is_android", return_value=True),
            patch.object(spotify.browser_session, "spotify_candidates", return_value=()),
            patch.object(spotify, "PublicPlaylist") as public,
        ):
            public.return_value.get_playlist_info.side_effect = [page("a", True), page("b", False)]
            client = spotify.SpotifyClient()
            meta, tracks = client.fetch_playlist("playlist-id", None)
            self.addCleanup(client._sp_cfg.client.close)
        self.assertEqual(meta.name, "Public mix")
        self.assertIsNone(client._sp_login)
        self.assertEqual([(track.id, track.is_explicit) for track in tracks], [("a", True), ("b", False)])
        self.assertEqual(
            [call.kwargs["offset"] for call in public.return_value.get_playlist_info.call_args_list],
            [0, 1],
        )

    def test_redirect_is_not_a_successful_write(self):
        with patch("core.platform.is_android", return_value=True):
            client = spotify._make_spotify_config().client
        self.addCleanup(client.close)
        response = requests.Response()
        response.status_code = 302
        response._content = b""
        with patch.object(client, "build_request", return_value=response) as send:
            with self.assertRaises(RuntimeError):
                client.post("https://example.invalid")
            send.assert_called_once()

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

    def test_android_does_not_fall_back_to_default_transport(self):
        with patch("core.platform.is_android", return_value=True), \
             patch("spotapi.http.request.StdClient.__init__", side_effect=RuntimeError("private-fixture")), \
             patch.object(spotify, "Config") as config, \
             self.assertRaisesRegex(RuntimeError, "private-fixture"):
            spotify._make_spotify_config()
        config.assert_not_called()

    def test_android_does_not_replay_a_post_after_a_transport_failure(self):
        from spotapi.exceptions import RequestError

        with patch("core.platform.is_android", return_value=True):
            client = spotify._make_spotify_config().client
        self.addCleanup(client.close)
        url = "https://example.invalid/"
        with patch.object(client._client, "request", side_effect=requests.Timeout) as send:
            with self.assertRaises(RequestError):
                client.post(url, authenticate=True, json={})
            send.assert_called_once()
            self.assertFalse(send.call_args.kwargs["allow_redirects"])

    def test_sanitizes_invalid_ca_env_and_passes_explicit_verify(self):
        broken = "/nonexistent/sitepackages.zip/certifi/cacert.pem"
        real_ca = certifi.where()
        env = {
            "REQUESTS_CA_BUNDLE": broken,
            "CURL_CA_BUNDLE": broken,
            "SSL_CERT_FILE": broken,
        }
        with patch.dict(os.environ, env, clear=False), \
             patch("core.platform.is_android", return_value=True):
            client = spotify._make_spotify_config().client
            self.addCleanup(client.close)
            self.assertEqual(os.environ.get("REQUESTS_CA_BUNDLE"), real_ca)
            self.assertEqual(os.environ.get("CURL_CA_BUNDLE"), real_ca)
            self.assertEqual(os.environ.get("SSL_CERT_FILE"), real_ca)
            with patch.object(client._client, "request") as req:
                client.build_request("GET", "https://example.invalid/", danger=True)
                self.assertEqual(req.call_args.kwargs["verify"], real_ca)

    def test_materializes_certifi_when_where_path_missing(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            env = {
                "FLET_APP_STORAGE_DATA": tmpdir,
                "REQUESTS_CA_BUNDLE": "/missing/cacert.pem",
                "CURL_CA_BUNDLE": "/missing/cacert.pem",
                "SSL_CERT_FILE": "/missing/cacert.pem",
            }
            with patch.dict(os.environ, env, clear=False), \
                 patch("certifi.where", return_value="/missing/sitepackages.zip/certifi/cacert.pem"), \
                 patch("certifi.contents", return_value="-----BEGIN CERTIFICATE-----\nFAKE\n-----END CERTIFICATE-----\n"):
                resolved = ensure_android_ca_bundle()
                expected = str(Path(tmpdir) / "cacert.pem")
                self.assertEqual(resolved, expected)
                self.assertTrue(os.path.isfile(expected))
                self.assertEqual(os.environ.get("REQUESTS_CA_BUNDLE"), expected)
                self.assertEqual(os.environ.get("SSL_CERT_FILE"), expected)
                self.assertEqual(os.environ.get("CURL_CA_BUNDLE"), expected)
