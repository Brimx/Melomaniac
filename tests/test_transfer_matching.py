"""Matching al transferir: búsqueda anónima, identidad de la grabación y caché v3."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.cache import make_cache_key
from engine.match import _yt_select_best, pack_search_result, same_recording
from services import api_service
from services.platforms import youtube as yt_mod


def _pack(want, found, want_s=None, found_s=None):
    return pack_search_result(
        "id", found[0], found[1], want[0], want[1],
        orig_duration_s=want_s, found_duration_s=found_s,
    )


class SameRecordingTest(unittest.TestCase):
    def test_other_takes_never_replace_the_song_when_streaming_or_transferring(self) -> None:
        """Mismo artista, título y duración: un karaoke o un cover no son la canción."""
        from types import SimpleNamespace

        from engine.download_matching import _entry_matches_track, _entry_playback_matches

        track = SimpleNamespace(name="Hello", artist="Adele", duration_ms=295_000, is_explicit=False, album="25")

        def verdicts(title: str, channel: str = "Adele") -> list[bool]:
            entry = {"id": "x", "title": title, "duration": 295, "artist": channel, "artists": [channel],
                     "is_ytmusic_song": True, "rank": 0}
            return [_entry_matches_track(track, entry), _entry_playback_matches(track, entry),
                    same_recording("Hello", "Adele", title, channel, 295, 295)]

        for version in ("Karaoke Version", "Cover", "Tribute", "Originally Performed by Adele", "Loop", "Rehearsal",
                        "Spanish Version", "Versión en Español", "Reprise", "Alternate Take", "Live", "Instrumental"):
            with self.subTest(version):
                self.assertEqual(verdicts(f"Hello ({version})"), [False] * 3)
        self.assertFalse(verdicts("Adele - Hello (Karaoke Version)", "Sing King")[1])
        for same in ("Hello", "Hello (Remastered)", "Hello (Official Video)"):
            with self.subTest(same):
                self.assertEqual(verdicts(same), [True] * 3)
        self.assertTrue(same_recording("Cover Me", "Bruce Springsteen", "Cover Me", "Bruce Springsteen", 206, 206))
        self.assertTrue(same_recording("Dynamite (Japanese ver.)", "BTS", "Dynamite (Japanese Version)", "BTS"))

    def test_wrong_song_needs_review(self) -> None:
        cases = [
            (("Save Your Tears", "The Weeknd"), ("Take My Breath", "The Weeknd"), 215, 340),
            (("Welcome to the Black Parade", "My Chemical Romance"), ("To the End", "My Chemical Romance"), 311, 182),
            (("Bring Me to Life", "Evanescence"), ("Bring Me to Life", "Eminescence"), 235, 238),
            (("El Triste", "José José"), ("El Triste", "Jose Joel"), None, None),
            (("Jingle Bells", "Frank Sinatra"), ("Jingle Bells", "Frank Sinatra"), 120, 156),
            (("vampire", "Olivia Rodrigo"), ("vampire", "Olivia Rodrigo"), 219, 245),
            (("So Good (feat. Kendrick Lamar)", "Jhené Aiko"), ("So Good", ""), 237, 167),
            (("Shout!", "The Isley Brothers"), ("Shout! 2", "The Isley Brothers"), None, None),
            (("Back In Black", "AC/DC"), ("Back In Black", "AC/DC Tribute"), 256, 256),
        ]
        for want, found, want_s, found_s in cases:
            with self.subTest(want=want, found=found):
                result = _pack(want, found, want_s, found_s)
                self.assertTrue(result.needs_review)
                self.assertFalse(result.low_confidence)

    def test_same_song_written_differently_is_accepted(self) -> None:
        cases = [
            (("LOVE. (feat. Zacari)", "Kendrick Lamar"), ("LOVE. FEAT. ZACARI.", "Kendrick Lamar")),
            (("Neat na Gogo 3 Ji", "Artist"), ("ニートな午後3時 - Neat na Gogo 3 Ji", "Artist")),
            (("Aishite Aishite Aishite", "Ado"), ("愛して愛して愛して - Aishite Aishite Aishite", "Ado")),
            (("Clarinet Concerto in A Major, K. 622: II. Adagio", "Wolfgang Amadeus Mozart, Sabine Meyer"),
             ("Mozart: Clarinet Concerto in A Major, K. 622: II. Adagio", "Sabine Meyer, Wolfgang Amadeus Mozart")),
            (("Benzi Box", "DANGERDOOM"), ("Benzi Box (feat. CeeLo Green)", "DANGERDOOM")),
            (("Umbrella (with 21 Savage & Young Nudy)", "Metro Boomin"), ("Umbrella", "Metro Boomin")),
            (("Enemy - From the series Arcane", "Imagine Dragons, Arcane"),
             ("Enemy (From Arcane: League of Legends)", "Imagine Dragons & JID")),
            (("From the Start", "Good Kid"), ("From the Start", "Good Kid")),
            (("Watchtower", "Jimi Hendrix"), ("Watchtower", "The Jimi Hendrix Experience")),
            (("Smack That", "Akon, Eminem"), ("Smack That (feat. Eminem)", "Akon featuring Eminem")),
        ]
        for want, found in cases:
            with self.subTest(want=want, found=found):
                self.assertTrue(same_recording(*want, *found, 200, 204))
                self.assertFalse(_pack(want, found, 200, 204).needs_review)

    def test_youtube_selection_prefers_equivalent_title(self) -> None:
        other = {"videoId": "a", "title": "Song Reprise Theme", "artists": [{"name": "Band"}], "resultType": "song"}
        right = {"videoId": "b", "title": "Song", "artists": [{"name": "Band"}], "resultType": "song"}
        self.assertEqual(_yt_select_best("Song", "Band", [other, right], None)["videoId"], "b")


class GuestCreditsTest(unittest.TestCase):
    def test_guests_listed_as_artists_do_not_force_a_review(self) -> None:
        title = "Surround Sound (feat. 21 Savage & Baby Tate)"
        self.assertFalse(_pack((title, "JID"), (title, "JID, 21 Savage, Baby Tate"), 229, 229).needs_review)
        # Sin artista con el que comparar no se asciende nada.
        self.assertTrue(_pack(("Riptide", "Vance Joy"), ("Riptide", "Treat"), 202, 202).needs_review)


class SessionRecordingTest(unittest.TestCase):
    def test_session_take_goes_to_review(self) -> None:
        take = _pack(("Think About You", "Guns N' Roses"),
                     ("Think About You (1986 Sound City Session)", "Guns N' Roses"), 231, 230)
        self.assertTrue(take.needs_review)
        same = _pack(("Shakira: Bzrp Music Sessions, Vol. 53", "Bizarrap, Shakira"),
                     ("Shakira: Bzrp Music Sessions, Vol. 53", "Shakira, Bizarrap"), 218, 218)
        self.assertFalse(same.needs_review)


class AnonymousSearchTest(unittest.TestCase):
    def _client(self, anon, signed):
        client = yt_mod.YouTubeClient()
        self.addCleanup(client.cleanup)
        client._ytm_anon, client._ytm = anon, signed
        return client

    def _search(self, client):
        with mock.patch.object(yt_mod, "HAS_YTMUSIC", True):
            return client._yt_search_songs_sync("q")

    def test_anonymous_answer_wins_and_has_its_own_session(self) -> None:
        anon, signed = mock.Mock(), mock.Mock()
        anon.search.return_value = [{"videoId": "a"}]
        client = self._client(anon, signed)
        self.assertEqual(self._search(client), [{"videoId": "a"}])
        signed.search.assert_not_called()
        self.assertIsNot(client._yt_anon_session, client._yt_http_session)

    def test_signed_is_the_fallback_on_empty_or_error(self) -> None:
        for effect in ([[]], RuntimeError("consent wall")):
            anon, signed = mock.Mock(), mock.Mock()
            anon.search.side_effect = effect
            signed.search.return_value = [{"videoId": "s"}]
            self.assertEqual(self._search(self._client(anon, signed)), [{"videoId": "s"}])

    def test_rate_limit_is_not_retried_with_the_account(self) -> None:
        anon, signed = mock.Mock(), mock.Mock()
        anon.search.side_effect = RuntimeError("Server returned HTTP 429: Too Many Requests")
        with self.assertRaises(RuntimeError):
            self._search(self._client(anon, signed))
        signed.search.assert_not_called()


class SearchCacheMigrationTest(unittest.TestCase):
    def test_old_youtube_hits_are_dropped_but_manual_choices_survive(self) -> None:
        v2 = "v2:YouTube Music|||{}|||artist|||0|||0|||"
        cache = {
            v2.format("auto"): {"track_id": "wrong"},
            v2.format("manual"): {"track_id": "chosen"},
            "v2:Spotify|||auto|||artist|||0|||0|||": {"track_id": "sp"},
        }
        event = {
            "type": "resolution", "destination": "YouTube Music",
            "original": {"name": "Manual", "artist": "Artist"}, "alternative": {"id": "chosen"},
        }
        with tempfile.TemporaryDirectory() as folder:
            cache_path, history = Path(folder) / "c.json", Path(folder) / "h.jsonl"
            cache_path.write_text(json.dumps(cache), encoding="utf-8")
            history.write_text("no-json\n" + json.dumps(event) + "\n", encoding="utf-8")
            with mock.patch.object(api_service, "SEARCH_CACHE_JSON", str(cache_path)), \
                    mock.patch.object(api_service, "TRANSFER_HISTORY_JSONL", history):
                loaded = api_service.MusicApiService._load_search_cache(api_service.MusicApiService)
        self.assertEqual(
            {key: value.track_id for key, value in loaded.items()},
            {
                make_cache_key("Manual", "Artist", "YouTube Music"): "chosen",
                make_cache_key("auto", "artist", "Spotify"): "sp",
            },
        )


class VariantCheckTest(unittest.TestCase):
    def test_title_only_search_is_checked_against_the_original_song(self) -> None:
        """La última variante va sin artista: no puede colar a otro ni una toma de estudio."""
        for name, artist, found in (
            ("Riptide", "Vance Joy", ("Riptide", "Taylor Cover Band")),
            ("Song (Live)", "Band", ("Song", "Band")),
            ("Mazurkas, Op. 24: No. 4", "Arthur Rubinstein", ("Mazurkas, Op. 24: No. 4", "Charles Rosen, Frédéric Chopin")),
        ):
            with self.subTest(name):
                service = api_service.MusicApiService.__new__(api_service.MusicApiService)

                async def search(_platform, title, credit, _s, **_kwargs):
                    if credit and "(Live)" in title:
                        return api_service.SearchResult(None, False)
                    return _pack((found[0], credit), found, 200, 200)

                service.search_track = search
                result = asyncio.run(service._search_with_variants(
                    "YouTube Music", name, artist, 200, 200000, False, None))
                self.assertTrue(result.needs_review)


class DurationTest(unittest.TestCase):
    def test_milliseconds_alone_reach_the_hunters_as_seconds(self) -> None:
        service = api_service.MusicApiService.__new__(api_service.MusicApiService)
        service._search_flights = api_service.SingleFlight()
        service._search_with_variants = mock.AsyncMock()
        asyncio.run(service.search_with_fallback("YouTube Music", "Pony", "Ginuwine", local_duration_ms=251900))
        self.assertEqual(service._search_with_variants.await_args.args[3], 251)


class AppleVariantsTest(unittest.TestCase):
    def test_demoted_apple_result_does_not_spend_more_searches(self) -> None:
        service = api_service.MusicApiService.__new__(api_service.MusicApiService)
        demoted = _pack(("Song", "Band"), ("Song", "Band"), 100, 200)
        service.search_track = mock.AsyncMock(return_value=demoted)
        for platform, calls in (("Apple Music", 1), ("Spotify", None)):
            service.search_track.reset_mock()
            result = asyncio.run(service._search_with_variants(
                platform, "Song (x)", "Band", 100, 100000, False, None,
            ))
            self.assertTrue(result.needs_review)
            if calls:
                self.assertEqual(service.search_track.await_count, calls)
            else:
                self.assertGreater(service.search_track.await_count, 1)


if __name__ == "__main__":
    unittest.main()
