import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from core.config import LOCAL_LIBRARY_LABEL
from core.library_models import PlaylistSummary
from core.library_store import _summary_from_dict, _summary_to_dict
from services import settings_store
from services.playlist_profile import profile_weight, toggle_profile_inclusion


class PlaylistProfileTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path_patch = patch.object(settings_store, "SETTINGS_JSON", Path(tmp.name) / "settings.json")
        mkdir_patch = patch.object(settings_store, "ensure_config_dir")
        path_patch.start()
        mkdir_patch.start()
        self.addCleanup(path_patch.stop)
        self.addCleanup(mkdir_patch.stop)
        self.apple = PlaylistSummary("Apple Music", "playlist", "Lista", account_ref="a")

    def test_default_weights(self):
        for summary, expected in (
            (self.apple, 0.0),
            (replace(self.apple, is_owned=True), 1.0),
            (replace(self.apple, profile_kind="collaborative", is_owned=True), 0.5),
            (replace(self.apple, profile_kind="editorial", is_owned=True), 0.0),
            (replace(self.apple, platform="YouTube Music", id="VLLM"), 1.0),
            (replace(self.apple, platform="YouTube Music", id="RD123", is_owned=True), 0.0),
            (replace(self.apple, platform="Spotify", is_owned=True), 1.0),
            (replace(self.apple, platform="Spotify", account_ref=""), 0.0),
            (replace(self.apple, platform="Spotify", id="collection:tracks"), 1.0),
            (replace(self.apple, platform=LOCAL_LIBRARY_LABEL, account_ref=""), 1.0),
        ):
            with self.subTest(summary=summary):
                self.assertEqual(profile_weight(summary), expected)

    def test_overrides_are_scoped_to_platform_and_account(self):
        toggle_profile_inclusion(self.apple)
        self.assertEqual(profile_weight(self.apple), 1.0)
        self.assertEqual(profile_weight(replace(self.apple, account_ref="b")), 0.0)
        self.assertEqual(profile_weight(replace(self.apple, platform="YouTube Music")), 0.0)
        toggle_profile_inclusion(self.apple)
        self.assertEqual(profile_weight(replace(self.apple, is_owned=True)), 0.0)

    def test_spotify_override_can_enable_and_disable_profile_weight(self):
        spotify = replace(self.apple, platform="Spotify")
        self.assertEqual(profile_weight(spotify), 0.0)
        toggle_profile_inclusion(spotify)
        self.assertEqual(profile_weight(spotify), 1.0)
        toggle_profile_inclusion(spotify)
        self.assertEqual(profile_weight(spotify), 0.0)

    def test_profile_kind_survives_library_cache_round_trip(self):
        summary = replace(self.apple, profile_kind="collaborative")
        self.assertEqual(_summary_from_dict(_summary_to_dict(summary)).profile_kind, "collaborative")
