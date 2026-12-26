"""Fallos reproducibles sin credenciales, endpoints reales ni configuración del usuario."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

from core.jobs import JobJournal
from core.transfer_flow import TransferRunner

from core.cache import make_cache_key
from core.models import Track
from engine.match import _yt_select_best
from services import authentication as auth, lyrics
from services.mobile.auth_webview import save_webview_session
from services.platforms.apple import AppleClient
from services.platforms.spotify import HAS_SPOTIFY, SpotifyClient, _is_spotify_auth_exc
from services.platforms.youtube import YouTubeClient


class TestCredentialWrites(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        config = patch.multiple(
            auth, CONFIG_DIR=self.root, ENV_FILE=self.root / ".env",
            BROWSER_JSON=self.root / "browser.json",
            SPOTIFY_COOKIES_JSON=self.root / "spotify.json",
            load_runtime_env=MagicMock(),
        )
        config.start()
        self.addCleanup(config.stop)

    def test_full_disk_preserves_last_good_file(self):
        for path, save in (
            (auth.BROWSER_JSON, lambda: auth.write_browser_json(cookie="test")),
            (auth.SPOTIFY_COOKIES_JSON, lambda: auth.write_spotify_cookies("local", "test", "")),
            (auth.ENV_FILE, lambda: auth.write_env_values({"APPLE_MUSIC_USER_TOKEN": "test"})),
        ):
            with self.subTest(path=path.name):
                path.write_bytes(b"previous=1")
                with patch.object(auth.os, "fsync", side_effect=OSError(28, "disk full")):
                    with self.assertRaises(OSError):
                        save()
                self.assertEqual(path.read_bytes(), b"previous=1")
                self.assertFalse(list(self.root.glob(".auth-*")))

    def test_apple_update_is_all_or_nothing(self):
        auth.ENV_FILE.write_text("other=keep", encoding="utf-8")
        values = dict.fromkeys(auth.ENV_KEYS_APPLE, "test")
        with patch.object(auth, "set_key", side_effect=[None, OSError("interrupted")]):
            with self.assertRaises(OSError):
                auth.write_env_values(values)
        self.assertEqual(auth.ENV_FILE.read_bytes(), b"other=keep")
        auth.write_env_values(values)
        self.assertIn("other=keep", auth.ENV_FILE.read_text())
        for key in values:
            self.assertEqual(auth.read_env_values()[key], "test")

    def test_apple_logout_removes_credentials_from_env_file(self):
        auth.ENV_FILE.write_text("other=keep\n", encoding="utf-8")
        with patch.dict(auth.os.environ):
            auth.write_env_values(dict.fromkeys(auth.ENV_KEYS_APPLE, "secret"))
            auth.clear_platform_credentials("Apple Music")
        text = auth.ENV_FILE.read_text(encoding="utf-8")
        self.assertNotIn("secret", text)
        self.assertIn("other=keep", text)

    def test_stale_undo_cannot_overwrite_newer_session(self):
        ok, _, undo = save_webview_session("Spotify", {"sp_dc": "first"})
        self.assertTrue(ok)
        save_webview_session("Spotify", {"sp_dc": "second"})
        undo()
        self.assertEqual(auth.read_spotify_cookies()["cookies"]["sp_dc"], "second")

    def test_probe_transport_and_schema_errors_are_not_rejections(self):
        for platform in ("Apple Music", "Spotify"):
            for error in ("missing libraryV3", "invalid response", "token HTTP 503", "401 bearer"):
                result = auth.preflight_result(platform, False, error)
                self.assertFalse(result.expired)
                self.assertFalse(result.rejected)
            rejection = auth.RejectedCredentialsMessage("denied")
            self.assertTrue(auth.preflight_result(platform, False, rejection).expired)

    def test_spotify_revoked_refresh_token_marks_auth_error_rejected(self):
        class FakeBaseClientError(Exception):
            def __init__(self, message: str, error: str | None = None) -> None:
                super().__init__(message)
                self.error = error

        FakeBaseClientError.__name__ = "BaseClientError"

        revoked = FakeBaseClientError("Could not get session auth tokens", error="Status Code: 400")
        self.assertTrue(_is_spotify_auth_exc(revoked))
        self.assertFalse(_is_spotify_auth_exc(FakeBaseClientError("Invalid JSON")))
        self.assertFalse(_is_spotify_auth_exc(RuntimeError("token HTTP 503")))

        client = SpotifyClient()
        client._sp_login = MagicMock()
        client._sp_song = MagicMock()
        client._sp_song.add_songs_to_playlist.side_effect = revoked
        with patch("services.platforms.spotify.PrivatePlaylist", return_value=MagicMock()), patch(
            "services.platforms.spotify.HAS_SPOTIFY", True
        ):
            with self.assertRaises(FakeBaseClientError):
                client._sp_add_tracks_to_playlist("37i9dQZF1DXcBWIGoYBM5M", ["track1"])

        self.assertIsInstance(client.auth_error, auth.RejectedCredentialsMessage)
        res = auth.preflight_result("Spotify", False, client.auth_error)
        self.assertTrue(res.rejected)
        self.assertTrue(res.expired)
        self.assertEqual(res.code, auth.AuthFailureCode.SPOTIFY_EXPIRED)

        if HAS_SPOTIFY:
            from spotapi import BaseClientError, LoginError

            self.assertTrue(_is_spotify_auth_exc(BaseClientError("Could not get client token", error="400")))
            self.assertTrue(_is_spotify_auth_exc(LoginError("Session revoked")))
            self.assertFalse(_is_spotify_auth_exc(BaseClientError("Invalid JSON")))

        # En búsqueda/creación los errores no-auth no contaminan auth_error con RejectedCredentialsMessage.
        client_other = SpotifyClient()
        client_other._sp_login = MagicMock()
        with patch("services.platforms.spotify.PrivatePlaylist") as pl_cls, patch(
            "services.platforms.spotify.HAS_SPOTIFY", True
        ):
            pl_cls.return_value.create_playlist.side_effect = RuntimeError("token HTTP 503")
            with self.assertRaises(RuntimeError):
                client_other._sp_create("Mi lista", ["t1"])
        self.assertEqual(client_other.auth_error, "")


class TestLibraryFailures(unittest.TestCase):
    def test_cache_distinguishes_editions_and_recordings(self):
        track = Track("id", "One", "Artist", "Album", "3:00", "", "local")

        def key():
            return make_cache_key(track.name, track.artist, "Spotify", source=track)

        keys = [key()]
        for field, value in (("duration_ms", 181000), ("is_explicit", True),
                             ("isrc", "USABC1200001"), ("name", "One (Instrumental)")):
            setattr(track, field, value)
            keys.append(key())
        self.assertEqual(len(set(keys)), len(keys))

    def test_fifth_song_can_be_exact(self):
        song = {"videoId": "v", "title": "One", "artists": [{"name": "Artist"}]}
        self.assertIs(_yt_select_best("One", "Artist", [None, {}, {}, {}, song], None), song)

    def test_youtube_id_saved_before_readback_and_duplicates_counted(self):
        client = YouTubeClient()
        client._ytm = MagicMock()
        client._ytm.create_playlist.return_value = "id"
        created = []

        def readback(*args, **kwargs):
            self.assertEqual(created, ["id"])
            return {"tracks": [{"videoId": "v"}]}

        client._ytm.get_playlist.side_effect = readback
        result = client.create_playlist("t", ["v", "v"], on_created=created.append)
        self.assertEqual(result, (True, "id", 1, ["v"]))

    def test_apple_library_alias_is_one_occurrence(self):
        client = AppleClient(MagicMock())
        client._http_session.post.return_value.json.return_value = {"data": [{"id": "p"}]}
        items = [{"id": "i.1", "attributes": {"playParams": {"catalogId": "a", "id": "a"}}}]
        with patch.object(client, "_apple_track_page", return_value=items), patch(
            "services.platforms.apple.time.sleep"
        ):
            self.assertEqual(client.create_playlist("t", ["a", "a"]), (True, "p", 1, ["a"]))

    def test_apple_cannot_use_one_row_for_two_aliases(self):
        self.assertEqual(AppleClient._missing_tracks(["a", "i.1"], [{"a", "i.1"}]), ["i.1"])
        with self.assertRaises(ValueError):
            AppleClient._missing_tracks(["a", "b"], [{"b"}, {"a"}])

    def test_failed_lyrics_fallback_never_poisons_cache(self):
        self.addCleanup(lyrics.reset_rate_limit)
        for album in ("", "Other"):
            for status in (200, 429, 503, 500):
                lyrics.reset_rate_limit()
                response = MagicMock(status_code=status, headers={"Retry-After": "60"})
                response.json.side_effect = ValueError("not JSON")
                sequence = iter([MagicMock(status_code=404)] + [response] * 6)
                netease_down = MagicMock(status_code=500, headers={})

                def _dispatch(url, **_kw):
                    return netease_down if "music.163.com" in str(url) else next(sequence)

                with self.subTest(album=album, status=status), patch.object(
                    lyrics, "_read_cache", return_value=(False, None)
                ), patch.object(lyrics, "_write_cache") as save, patch.object(
                    lyrics.requests, "get", side_effect=_dispatch
                ) as get:
                    with self.assertRaises(lyrics.LyricsFetchError):
                        lyrics.fetch_lyrics(title="One", artist="Artist", album=album, raise_on_error=True)
                    if status in (429, 503):
                        lyrics.fetch_lyrics(title="Two", artist="Artist")
                        # LRCLIB (404 + reintento sin album si aplica, hasta
                        # saturar) + intentos NetEase (fallo técnico, sin
                        # escribir caché) en la 1.ª y en la 2.ª llamada.
                        self.assertEqual(get.call_count, 4)
                    save.assert_not_called()

class TestResolvedWrites(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "jobs.sqlite3"
        self.service = MagicMock()
        self.service.read_playlist_ids = AsyncMock()
        self.runner = TransferRunner(MagicMock(service=self.service, job_journal=JobJournal(self.path)))
        self.tracks = [Track("id", "One", "Artist", "", "3:00", "", "Spotify")]

    async def test_append_lost_response_is_read_back_not_repeated(self):
        self.service.add_tracks_to_playlist = AsyncMock(side_effect=TimeoutError)
        self.service.read_playlist_ids.side_effect = [["orig"], ["orig", "id"]]
        with self.assertRaises(TimeoutError):
            await self.runner.append_remote_tracks("Spotify", "pl", self.tracks)
        restarted = TransferRunner(MagicMock(service=self.service, job_journal=JobJournal(self.path)))
        self.assertEqual(await restarted.append_remote_tracks("Spotify", "pl", self.tracks), 1)
        self.service.add_tracks_to_playlist.assert_awaited_once()

    async def test_remote_mutation_avoids_duplicate_replay_without_blocking(self):
        self.service.add_tracks_to_playlist = AsyncMock(side_effect=TimeoutError)
        self.service.read_playlist_ids.side_effect = [
            ["orig"],
            ["another", "id"],
            ["another", "id"],
        ]
        with self.assertRaises(TimeoutError):
            await self.runner.append_remote_tracks("Spotify", "pl", self.tracks)
        added = await self.runner.append_remote_tracks("Spotify", "pl", self.tracks)
        self.assertEqual(added, 0)
        self.service.add_tracks_to_playlist.assert_awaited_once()

    async def test_division_lost_response_after_creation_only_reads(self):
        async def create(*args, on_created):
            on_created("pl")
            raise TimeoutError

        self.service.create_playlist = AsyncMock(side_effect=create)
        self.service.read_playlist_ids.return_value = ["id"]
        first = await self.runner.create_remote_playlist("Spotify", "division", ["id"])
        self.assertFalse(first[0])
        second = await self.runner.create_remote_playlist("Spotify", "division", ["id"])
        self.assertEqual(second, (True, "pl", 1, []))
        self.service.create_playlist.assert_awaited_once()

    async def test_changed_source_is_not_deleted(self):
        from types import SimpleNamespace
        from ui.dialogs.transfer_dialog import execute_new_playlist_transfer

        track = self.tracks[0]
        track.selected = True
        state = MagicMock(source="Spotify", playlist_id="original", source_tracks=[track],
                          tracks=[track], last_report=None)

        async def transfer(**_kwargs):
            state.last_report = SimpleNamespace(status="DONE", playlist_id="created",
                verification_pending=False, missing=[], confirmed=1, detected=1)

        state.transfer_playlist = transfer
        state.service.fetch_playlist = AsyncMock(return_value=(None, [track, track]))
        state.delete_remote_playlist = AsyncMock()
        await execute_new_playlist_transfer(MagicMock(state=state), dest="YouTube Music",
            title="test", description="", delete_original=True, has_divisions=False)
        state.service.fetch_playlist.assert_awaited_once_with("Spotify", "original", use_cache=False)
        state.delete_remote_playlist.assert_not_awaited()
