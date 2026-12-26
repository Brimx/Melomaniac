"""Un addon es un servidor ajeno: lo que responde no se da por bueno."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path

import httpx

from core.audio_extensions import adapt_external_addon_manifest, parse_extension_manifest
from core.models import Track
from services import audio_extensions as ext

BASE = "https://addon.example"
SONG = {"id": "7", "title": "Tema", "artist": "Banda", "duration": 200}
TRACK = Track(id="s", name="Tema", artist="Banda", album="", duration="", img_url="",
              platform="Spotify", duration_ms=200_000)


def _resolve(stream=None, *, song=None, manifest=None, seen=None, redirect=None, search_body=None):
    raw = {"id": "addon", "name": "Addon", "resources": ["search", "stream"], **(manifest or {})}
    parsed = parse_extension_manifest(adapt_external_addon_manifest(raw, base_url=BASE))

    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(str(request.url))
        if request.url.path == "/search":
            return httpx.Response(200, content=search_body or json.dumps({"tracks": [song or SONG]}))
        if request.url.path.startswith("/stream/"):
            return httpx.Response(404) if stream is None else httpx.Response(200, json=stream)
        if redirect:
            return httpx.Response(302, headers={"Location": redirect})
        return httpx.Response(200, headers={"Content-Type": "audio/flac"}, content=b"fLaC")

    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True,
                          event_hooks={"request": [ext._guard_request]})
    with client:
        return ext.ExtensionStreamResolver()._try_extension_endpoint(
            client, parsed, BASE, TRACK, "lossless", timeout_s=5, verify_stream=True)


class HostileAnswerTests(unittest.TestCase):
    def test_audio_link_must_be_safe(self) -> None:
        for url in ("file:///C:/Windows/win.ini", "javascript:alert(1)", "http://example.com/a.flac",
                    "https://192.168.1.1/a.flac", "http://127.0.0.1:8080/a.flac", "https://localhost/a"):
            with self.subTest(url):
                self.assertIsNone(_resolve({"url": url}))
        self.assertIsNotNone(_resolve({"url": f"{BASE}/a.flac", "format": "flac"}))

    def test_redirect_to_plain_http_is_not_followed(self) -> None:
        seen: list[str] = []
        self.assertIsNone(_resolve({"url": f"{BASE}/a.flac"}, redirect="http://evil.example/x", seen=seen))
        self.assertFalse([u for u in seen if "evil.example" in u])

    def test_huge_answer_is_cut(self) -> None:
        body = b'{"tracks":["' + b"x" * (ext.MAX_JSON_BYTES + 10) + b'"]}'
        self.assertIsNone(_resolve({"url": f"{BASE}/a.flac"}, search_body=body))

    def test_encrypted_audio_is_skipped(self) -> None:
        self.assertIsNone(_resolve({"url": f"{BASE}/a.flac", "encrypted": True}))


class AddonVariantsTests(unittest.TestCase):
    def test_link_inside_the_search_result(self) -> None:
        found = _resolve(None, song={**SONG, "streamURL": f"{BASE}/a.flac", "format": "flac"})
        self.assertEqual((found.url, found.lossless), (f"{BASE}/a.flac", True))

    def test_lossy_format_is_never_lossless(self) -> None:
        found = _resolve({"url": f"{BASE}/a", "format": "mp3", "quality": "LOSSLESS"})
        self.assertEqual((found.ext, found.lossless), ("mp3", False))

    def test_declared_settings_and_quality_names_are_sent(self) -> None:
        seen: list[str] = []
        _resolve({"url": f"{BASE}/a.flac"}, seen=seen, manifest={"allowDownloads": 0, "settings": [
            {"key": "region", "default": "co"},
            {"key": "quality", "default": "high", "options": [{"value": "hifi-24"}, {"value": "high"}]},
        ]})
        self.assertIn("region=co", seen[0])
        self.assertIn("region=co", seen[1])
        self.assertIn("quality=hifi-24", seen[1])

    def test_no_downloads_is_respected(self) -> None:
        raw = {"id": "addon", "name": "Addon", "resources": ["search", "stream"], "allowDownloads": 0}
        self.assertEqual(adapt_external_addon_manifest(raw, base_url=BASE)["capabilities"], ["stream"])

    def test_base_address_works_even_if_the_front_page_is_not_html(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/manifest.json"):
                return httpx.Response(200, json={"id": "addon", "name": "Addon", "resources": ["search", "stream"]})
            return httpx.Response(200, json={"status": "running"})

        with tempfile.TemporaryDirectory() as tmp:
            result = asyncio.run(ext.install_extension_from_url(
                f"{BASE}/clave", transport=httpx.MockTransport(handler), base_dir=Path(tmp)))
        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.manifest.endpoints, (f"{BASE}/clave",))


if __name__ == "__main__":
    unittest.main()
