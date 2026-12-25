"""Pruebas unitarias para perfiles de calidad por red, consumo MB/h y monitor de red."""

from __future__ import annotations

import unittest

from core.audio_quality import (
    NetworkState,
    download_format_selector,
    download_preferred_bitrate,
    estimate_mb_per_hour,
    estimate_track_mb,
    format_mb_per_hour,
    resolve_effective_quality,
    stream_format_selector,
)
from engine.download_search import _pick_innertube_audio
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


if __name__ == "__main__":
    unittest.main()
