"""Pruebas unitarias para perfiles de calidad por red, consumo MB/h y monitor de red."""

from __future__ import annotations

import unittest

from core.audio_quality import (
    AUDIO_QUALITY_TIERS,
    DOWNLOAD_QUALITY_TIERS,
    NetworkState,
    download_format_selector,
    download_preferred_bitrate,
    estimate_mb_per_hour,
    estimate_track_mb,
    format_mb_per_hour,
    is_quality_degraded,
    resolve_effective_quality,
    stream_format_selector,
)
from engine.download_search import _cache_audio_stream, _pick_innertube_audio
from services.network_state import NetworkMonitor


class TestAudioQuality(unittest.TestCase):
    def test_resolve_effective_quality_by_network_and_data_saver(self) -> None:
        self.assertEqual(
            resolve_effective_quality(wifi_quality="high", cellular_quality="medium", metered=False),
            "high",
        )
        self.assertEqual(
            resolve_effective_quality(wifi_quality="high", cellular_quality="medium", metered=True),
            "medium",
        )
        self.assertEqual(
            resolve_effective_quality(wifi_quality="auto", cellular_quality="auto", metered=False),
            "high",
        )
        self.assertEqual(
            resolve_effective_quality(wifi_quality="auto", cellular_quality="auto", metered=True),
            "medium",
        )
        self.assertEqual(
            resolve_effective_quality(
                wifi_quality="auto", cellular_quality="auto", metered=True, data_saver=True
            ),
            "low",
        )
        self.assertEqual(
            resolve_effective_quality(
                wifi_quality="high", cellular_quality="high", metered=True, data_saver=True
            ),
            "medium",
        )
        self.assertIn("lossless", AUDIO_QUALITY_TIERS)
        self.assertIn("lossless", DOWNLOAD_QUALITY_TIERS)
        self.assertEqual(
            resolve_effective_quality(wifi_quality="lossless", metered=False, lossless_available=True),
            "lossless",
        )
        self.assertEqual(
            resolve_effective_quality(wifi_quality="lossless", metered=False, lossless_available=False),
            "high",
        )
        self.assertEqual(
            resolve_effective_quality(
                wifi_quality="lossless", cellular_quality="lossless", metered=True, data_saver=True
            ),
            "medium",
        )
        self.assertTrue(is_quality_degraded("lossless", lossless=False, is_stream=True))
        self.assertFalse(is_quality_degraded("lossless", lossless=True, is_stream=True))
        self.assertFalse(is_quality_degraded("high", lossless=False, is_stream=True))

    def test_format_selectors_and_flac_preservation(self) -> None:
        self.assertIn("abr<=72", stream_format_selector("low"))
        self.assertIn("abr<=140", stream_format_selector("medium"))
        self.assertNotIn("abr<=", stream_format_selector("high"))
        self.assertIn("abr<=72", download_format_selector("low", no_ffmpeg=True))
        self.assertIn("abr<=140", download_format_selector("medium", no_ffmpeg=False))
        self.assertEqual(download_preferred_bitrate("low", "mp3"), "64")
        self.assertEqual(download_preferred_bitrate("medium", "mp3"), "128")
        self.assertEqual(download_preferred_bitrate("low", "flac"), "0")

    def test_consumption_estimates(self) -> None:
        self.assertEqual(estimate_mb_per_hour(128), 57.6)
        self.assertEqual(format_mb_per_hour(128), "≈58 MB/h")
        self.assertEqual(format_mb_per_hour(64), "≈29 MB/h")
        self.assertEqual(format_mb_per_hour(None), "")
        self.assertEqual(estimate_track_mb(128, 240_000), 3.84)

    def test_pick_innertube_audio_respects_quality_cap(self) -> None:
        data = {
            "playabilityStatus": {"status": "OK"},
            "streamingData": {
                "adaptiveFormats": [
                    {"url": "https://a/low", "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "bitrate": 48000},
                    {"url": "https://a/med", "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "bitrate": 128000},
                    {"url": "https://a/hi", "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "bitrate": 256000},
                ]
            },
        }
        self.assertEqual(_pick_innertube_audio(data, quality="low")["url"], "https://a/low")
        self.assertEqual(_pick_innertube_audio(data, quality="medium")["url"], "https://a/med")
        self.assertEqual(_pick_innertube_audio(data, quality="high")["url"], "https://a/hi")

    def test_pick_innertube_uses_average_bitrate_and_prefers_opus_48khz(self) -> None:
        # Caso real tipo Bohemian Rhapsody: itag 140 tiene peak 148.7k (>140k)
        # pero averageBitrate 129.5k; no debe caer a HE-AAC 48k en calidad medium.
        data = {
            "playabilityStatus": {"status": "OK"},
            "streamingData": {
                "adaptiveFormats": [
                    {
                        "itag": 139,
                        "url": "https://a/139.m4a",
                        "mimeType": 'audio/mp4; codecs="mp4a.40.5"',
                        "bitrate": 54800,
                        "averageBitrate": 48800,
                        "audioSampleRate": "22050",
                    },
                    {
                        "itag": 250,
                        "url": "https://a/250.webm",
                        "mimeType": 'audio/webm; codecs="opus"',
                        "bitrate": 76700,
                        "averageBitrate": 67900,
                        "audioSampleRate": "48000",
                    },
                    {
                        "itag": 140,
                        "url": "https://a/140.m4a",
                        "mimeType": 'audio/mp4; codecs="mp4a.40.2"',
                        "bitrate": 148700,
                        "averageBitrate": 129500,
                        "audioSampleRate": "44100",
                    },
                    {
                        "itag": 251,
                        "url": "https://a/251.webm",
                        "mimeType": 'audio/webm; codecs="opus"',
                        "bitrate": 148400,
                        "averageBitrate": 132600,
                        "audioSampleRate": "48000",
                    },
                ]
            },
        }
        low = _pick_innertube_audio(data, quality="low")
        med = _pick_innertube_audio(data, quality="medium")
        hi = _pick_innertube_audio(data, quality="high")
        lossless = _pick_innertube_audio(data, quality="lossless")
        assert low and med and hi and lossless
        self.assertEqual(low["itag"], 250)
        self.assertEqual(low["abr"], 68)
        self.assertEqual(low["asr"], 48000)
        self.assertEqual(med["itag"], 251)
        self.assertEqual(med["abr"], 133)
        self.assertEqual(hi["itag"], 251)
        self.assertEqual(lossless["itag"], 251)
        self.assertFalse(lossless["lossless"])
        self.assertEqual(lossless["provider"], "youtube")

        # Si existe AAC 256k Premium (itag 141), debe ganarle a Opus 133k en high
        data["streamingData"]["adaptiveFormats"].append(
            {
                "itag": 141,
                "url": "https://a/141.m4a",
                "mimeType": 'audio/mp4; codecs="mp4a.40.2"',
                "bitrate": 265000,
                "averageBitrate": 256000,
                "audioSampleRate": "44100",
            }
        )
        hi_prem = _pick_innertube_audio(data, quality="high")
        assert hi_prem
        self.assertEqual(hi_prem["itag"], 141)
        self.assertEqual(hi_prem["abr"], 256)

    def test_stream_temp_cache_separates_quality_tiers(self) -> None:
        from pathlib import Path
        import tempfile
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)

            class _Resp:
                status_code = 200
                content = b"AUDIO_BYTES"

            class _Client:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def get(self, url, headers=None):
                    return _Resp()

            with (
                mock.patch("engine.download_search._stream_temp_dir", return_value=tmp_dir),
                mock.patch("engine.download_search._finalize_cached_audio", side_effect=lambda src, dst, **_: src.replace(dst) or True),
                mock.patch("engine.download_search.httpx.Client", _Client),
            ):
                p_low = _cache_audio_stream(
                    "https://www.youtube.com/watch?v=fJ9rUzIMcZQ",
                    "https://rr1---sn.googlevideo.com/videoplayback?itag=250",
                    "webm",
                    quality="low",
                )
                p_hi = _cache_audio_stream(
                    "https://www.youtube.com/watch?v=fJ9rUzIMcZQ",
                    "https://rr1---sn.googlevideo.com/videoplayback?itag=251",
                    "webm",
                    quality="high",
                )
            self.assertTrue(p_low and p_hi)
            self.assertNotEqual(p_low, p_hi)

    def test_network_monitor_notifies_android_updates(self) -> None:
        mon = NetworkMonitor()
        seen: list[NetworkState] = []
        mon.subscribe(seen.append)
        changed = mon.update_from_android({"transport": "cellular", "metered": True, "connected": True})
        self.assertTrue(changed)
        self.assertEqual(mon.state, NetworkState(transport="cellular", metered=True, connected=True))
        self.assertEqual(len(seen), 1)
        # Duplicado no notifica dos veces
        self.assertFalse(mon.update_from_android({"transport": "cellular", "metered": True, "connected": True}))
        self.assertEqual(len(seen), 1)

    def test_play_remote_track_passes_active_stream_quality(self) -> None:
        import asyncio
        from types import SimpleNamespace
        from unittest import mock

        from core.models import Track
        from ui.player.bar_playback import play_remote_track

        captured: dict = {}

        def _fake_resolve(track, *, quality="high"):
            captured["quality"] = quality
            return {
                "url": "https://cdn.example/low.webm",
                "ext": "webm",
                "acodec": "opus",
                "abr": 68,
                "asr": 48000,
                "lossless": False,
                "provider": "youtube",
            }

        bar = SimpleNamespace(
            _page_ref=None,
            _disposed=False,
            _stream_req_seq=0,
            _reset_radio_context=lambda: None,
            _active_stream_quality=lambda: "low",
            play_stream=lambda url, tr, info: captured.setdefault("played", (url, info)) is not None,
        )
        tr = Track(
            id="t1", name="Song", artist="Artist", album="Alb",
            duration="3:00", img_url="", platform="YouTube Music",
        )
        with mock.patch("ui.player.bar_playback.resolve_stream_info", side_effect=_fake_resolve):
            ok = asyncio.run(play_remote_track(bar, tr))
        self.assertTrue(ok)
        self.assertEqual(captured["quality"], "low")
        self.assertEqual(captured["played"][1]["abr"], 68)


if __name__ == "__main__":
    unittest.main()
