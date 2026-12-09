"""Lecturas móviles con clientes reales y respuestas HTTP sintéticas."""
import json
import unittest
from unittest.mock import patch

import httpx
import requests

from services.platforms.apple import AppleClient
from services.platforms.youtube import YouTubeClient


class MobileApiReadTests(unittest.TestCase):
    def test_youtube_library(self):
        client = YouTubeClient()
        self.addCleanup(client.cleanup)
        headers = {"Cookie": "__Secure-3PAPISID=fixture", "X-Goog-AuthUser": "0",
                   "Origin": "https://music.youtube.com", "Authorization": "SAPISIDHASH fixture"}
        response = requests.Response()
        response.status_code = 200
        response._content = b'{"contents":{"singleColumnBrowseResultsRenderer":{"tabs":[]}}}'
        with patch.object(client._yt_http_session, "send", return_value=response) as send:
            self.assertTrue(client._sync_init_youtube(headers), client.auth_error)
        request = send.call_args.args[0]
        self.assertEqual(request.method, "POST")
        self.assertIn("/youtubei/v1/browse", request.url)
        self.assertEqual(json.loads(request.body)["browseId"], "FEmusic_liked_playlists")
        self.assertIn("SAPISIDHASH", request.headers["Authorization"])

    def test_apple_storefront_and_catalog(self):
        def respond(request):
            self.assertEqual(request.method, "GET")
            self.assertEqual(request.headers["media-user-token"], "fixture-user")
            self.assertEqual(request.headers["Authorization"], "Bearer fixture")
            if request.url.path == "/v1/me/storefront":
                return httpx.Response(200, json={"data": [{"id": "co"}]})
            self.assertEqual(request.url.path, "/v1/catalog/co/search")
            return httpx.Response(200, json={"results": {"songs": {"data": [{"id": "123"}]}}})

        with httpx.Client(transport=httpx.MockTransport(respond)) as session:
            client = AppleClient(session)
            self.assertTrue(client._sync_init_apple({"bearer": "fixture", "user_token": "fixture-user"}))
            self.assertEqual(client._am_search_items("fixture"), [{"id": "123"}])
