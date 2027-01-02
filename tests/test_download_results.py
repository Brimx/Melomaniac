"""
tests/test_download_results.py — Panel de resultados de Descargas (unittest)
════════════════════════════════════════════════════════════════════════
Sin red, sin Flet renderizado y sin yt-dlp real: valida cómo se agrupan las
pistas de la última cola (exitosas, omitidas, fallidas y faltantes) y la
reconstrucción de ``Track`` que hace el reintento desde una entrada del panel.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.models import Track
from core.i18n import t
from core.state import AppState
from engine import download_search, downloader


def _state() -> AppState:
    """``AppState`` sin servicios: el panel y los reintentos no los tocan."""
    return AppState(service=None)


class DownloadMissingTest(unittest.TestCase):
    def test_missing_lists_only_unfinished_tracks(self) -> None:
        st = _state()
        a = Track(id="a", name="A", artist="X", album="", duration="", img_url="", platform="Local")
        b = Track(id="b", name="B", artist="X", album="", duration="", img_url="", platform="Local")
        c = Track(id="c", name="C", artist="X", album="", duration="", img_url="", platform="Local")
        st.download_done = [{"id": "a", "path": "/tmp/a.mp3"}]
        st.download_skipped = []
        st._download_pending_tracks = [b]

        st._collect_download_missing([a, b, c])

        ids = [m["id"] for m in st.download_missing]
        self.assertEqual(ids, ["b", "c"])
        reasons = {m["id"]: m["error"] for m in st.download_missing}
        self.assertEqual(reasons["b"], t("downloads.queue.paused"))
        self.assertEqual(reasons["c"], t("downloads.result.not_attempted"))

    def test_skipped_tracks_do_not_count_as_missing(self) -> None:
        st = _state()
        a = Track(id="a", name="A", artist="", album="", duration="", img_url="", platform="")
        st.download_skipped = [{"id": "a", "path": "/tmp/a.mp3"}]

        st._collect_download_missing([a])

        self.assertEqual(st.download_missing, [])

    def test_empty_queue_clears_missing(self) -> None:
        st = _state()
        st.download_missing = [{"id": "old"}]

        st._collect_download_missing([])

        self.assertEqual(st.download_missing, [])


class RetryDownloadsTest(unittest.TestCase):
    def test_retry_rebuilds_track_from_entry(self) -> None:
        st = _state()
        st.audio_format = "flac"
        created: list[list[Track]] = []

        def _fake_download(tracks, **kwargs):
            created.append(list(tracks))
            return mock.MagicMock()

        with mock.patch.object(st, "download_tracks", side_effect=_fake_download):
            st.retry_downloads([{
                "id": "7", "name": "Song", "artist": "Band", "album": "LP",
                "platform": "Local", "duration_ms": 185000, "isrc": "USABC1234567",
                "error": "boom", "format": "mp3",
            }])

        self.assertEqual(len(created), 1)
        track = created[0][0]
        self.assertEqual((track.id, track.name, track.artist), ("7", "Song", "Band"))
        self.assertEqual(track.duration_ms, 185000)
        self.assertEqual(track.isrc, "USABC1234567")

    def test_retry_uses_attached_track_when_present(self) -> None:
        st = _state()
        track = Track(id="z", name="Z", artist="Y", album="", duration="", img_url="", platform="")
        created: list[list[Track]] = []

        with mock.patch.object(
            st, "download_tracks",
            side_effect=lambda tracks, **kw: created.append(list(tracks)) or mock.MagicMock(),
        ):
            st.retry_downloads([{"_track": track}])

        self.assertIs(created[0][0], track)

    def test_retry_without_entries_returns_none(self) -> None:
        st = _state()
        self.assertIsNone(st.retry_downloads([]))

    def test_retry_honours_alternate_format(self) -> None:
        st = _state()
        st.audio_format = "mp3"
        captured: dict = {}

        def _fake_download(tracks, **kwargs):
            captured.update(kwargs)
            return mock.MagicMock()

        with mock.patch.object(st, "download_tracks", side_effect=_fake_download):
            st.retry_downloads([{"id": "1", "name": "N", "artist": "A"}],
                               audio_format="opus")

        self.assertEqual(captured["audio_format"], "opus")


class SearchCandidatesTest(unittest.TestCase):
    def _entry(self, video_id: str, title: str, duration: int) -> dict:
        return {
            "id": video_id, "title": title, "channel": "Band - Topic",
            "duration": duration, "is_live": False,
        }

    def test_candidates_are_ranked_and_described(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        entries = [
            self._entry("aaa", "Song (Official Video)", 200),
            self._entry("bbb", "Song", 199),
            self._entry("ccc", "Song live", 9000),
        ]
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            found = downloader.search_candidates(track)

        self.assertEqual(found["error"], "")
        ids = [c["video_id"] for c in found["candidates"]]
        self.assertNotIn("ccc", ids, "un vídeo de 2.5 h debe descartarse")
        self.assertEqual(len(ids), 2)
        self.assertIn("url", found["candidates"][0])
        scores = [c["score"] for c in found["candidates"]]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_no_candidates_reports_reason(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="")
        with mock.patch.object(
            download_search, "_search_entries", return_value=([], "Sin resultados en YouTube")
        ):
            found = downloader.search_candidates(track)

        self.assertEqual(found["candidates"], [])
        self.assertIn("Sin resultados", found["error"])

    def test_packaging_qualifiers_are_neutral_for_acceptance(self) -> None:
        # «(Single Version)» de Spotify y «(Official Video)» de YouTube son la
        # misma grabación sin el sufijo; no deben contar como edición distinta.
        single = Track(id="t", name="Billie Jean (Single Version)", artist="Michael Jackson",
                       album="", duration="", img_url="", platform="Spotify", duration_ms=294000)
        self.assertTrue(download_search._accept_result(
            single, "Billie Jean", 295, ["Michael Jackson"]))
        plain = Track(id="t", name="Hotline Bling", artist="Drake",
                      album="", duration="", img_url="", platform="Spotify", duration_ms=267000)
        self.assertTrue(download_search._accept_result(
            plain, "Hotline Bling (Official Video)", 269, ["Drake"]))
        # Como en transferencia: «Radio Edit» vale solo si la duración acompaña.
        self.assertTrue(download_search._accept_result(
            plain, "Hotline Bling (Radio Edit)", 267, ["Drake"]))
        self.assertFalse(download_search._accept_result(
            plain, "Hotline Bling (Radio Edit)", 230, ["Drake"]))

    def test_loose_best_entry_picks_official_video_over_reaction(self) -> None:
        # Reproducir ≠ transferir: sin «Canción» estricta vale el vídeo oficial
        # para escuchar ahora; la reacción con otro canal queda última.
        track = Track(id="t", name="Hotline Bling", artist="Drake", album="",
                      duration="", img_url="", platform="Spotify", duration_ms=267000)
        entries = [
            {"id": "react1", "title": "Hotline Bling REACTION", "channel": "Random Dude",
             "duration": 600},
            {"id": "offvid", "title": "Hotline Bling (Official Video)", "channel": "Drake",
             "duration": 269},
        ]
        best = download_search._loose_best_entry(track, entries)
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "offvid")
        self.assertIsNone(download_search._loose_best_entry(
            track, [{"id": "live1", "title": "Hotline Bling live stream", "channel": "Drake",
                     "duration": 3600, "is_live": True}],
        ))

    def test_loose_best_entry_rejects_cover_instrumental_and_other_song(self) -> None:
        # Los falsos positivos que motivaron alinear la excepción con same_song
        # de ytm-rs: mismo título pero cover/instrumental, otro artista u otra
        # duración no son la pista aunque el score fuzzy sea alto.
        despacito = Track(id="t1", name="Despacito", artist="Luis Fonsi, Daddy Yankee",
                          album="", duration="", img_url="", platform="Spotify",
                          duration_ms=229000, is_explicit=False)
        self.assertIsNone(download_search._loose_best_entry(despacito, [{
            "id": "instr", "title": "Despacito (Instrumental)", "channel": "The Muses - Topic",
            "duration": 232, "is_ytmusic_song": True,
        }]))
        alright = Track(id="t2", name="Alright", artist="Kendrick Lamar", album="",
                        duration="", img_url="", platform="Spotify", duration_ms=219000)
        self.assertIsNone(download_search._loose_best_entry(alright, [{
            "id": "logic", "title": "Alright", "channel": "Logic - Topic",
            "duration": 218, "is_ytmusic_song": True,
        }]))
        danza = Track(id="t3", name="Danza Kuduro", artist="Don Omar, Lucenzo", album="",
                      duration="", img_url="", platform="Spotify", duration_ms=199000)
        self.assertIsNone(download_search._loose_best_entry(danza, [{
            "id": "cover", "title": "Danza Kuduro", "channel": "Julio Martinez - Topic",
            "duration": 198, "is_ytmusic_song": True,
        }]))
        traenen = Track(id="t4", name="Tränen", artist="Lucio101, Brasco", album="",
                        duration="", img_url="", platform="Spotify", duration_ms=100000)
        self.assertIsNone(download_search._loose_best_entry(traenen, [{
            "id": "ambient", "title": "Tränen (Marcielo Ambient Mix Instrumental)",
            "channel": "Pacator - Topic", "duration": 386, "is_ytmusic_song": True,
        }]))
        # Con acentos, otro guion gráfico y duración compatible sí es la misma pista.
        queres = Track(id="t5", name="¿Quien Tu Eres?", artist="Bad Bunny", album="",
                       duration="", img_url="", platform="Spotify", duration_ms=159000,
                       is_explicit=True)
        best = download_search._loose_best_entry(queres, [{
            "id": "ok", "title": "¿Quién Tú Eres?", "channel": "Bad Bunny - Topic",
            "duration": 160, "is_ytmusic_song": True,
        }])
        self.assertIsNotNone(best)
        self.assertEqual(best["id"], "ok")

    def test_loose_resolve_rejects_candidate_with_wrong_artist(self) -> None:
        class _FakeYDL:
            def __init__(self, opts):
                self.cookiejar = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                return {
                    "url": "https://cdn.example/x.m4a", "ext": "m4a", "duration": 269,
                    "title": "Hotline Bling (Official Video)", "artists": ["Someone Else"],
                }

        track = Track(id="t", name="Hotline Bling", artist="Drake", album="",
                      duration="", img_url="", platform="Spotify", duration_ms=267000,
                      is_explicit=True)
        url = "https://www.youtube.com/watch?v=abc12345678"
        with (
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _FakeYDL),
            mock.patch("engine.download_search._verify_stream_url", return_value=True),
            mock.patch("engine.download_search._ensure_android_tls", return_value=None),
        ):
            loose, err, _hard = download_search._resolve_watch_url(
                url, track, is_direct=False, timeout_s=10, jar=None, loose=True,
            )
        self.assertIsNone(loose)
        self.assertIn("Ningún candidato verificado", err)

    def test_wide_retry_recovers_candidate_when_first_pass_empty(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        good = self._entry("good1", "Song", 200)
        with mock.patch.object(
            download_search, "_search_entries",
            side_effect=[([], ""), ([good], "")],
        ) as mocked:
            found = downloader.search_candidates(track)
        self.assertEqual([c["video_id"] for c in found["candidates"]], ["good1"])
        self.assertEqual(mocked.call_count, 2)
        self.assertFalse(mocked.call_args_list[1].kwargs["prefer_ytmusic"])
        self.assertEqual(mocked.call_args_list[1].kwargs["result_count"], 15)

    def test_search_video_id_reuses_candidate_ranking(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        entries = [self._entry("aaa", "Otra cosa", 30), self._entry("bbb", "Song", 200)]
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            result = downloader.search_video_id(track)

        self.assertTrue(result.ok)
        self.assertEqual(result.video_id, "bbb")
        self.assertEqual(result.duration_s, 200)

    def test_topic_and_audio_outrank_official_video(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        entries = [
            {"id": "vid1", "title": "Band - Song (Official Music Video)", "channel": "BandVEVO", "duration": 200, "is_live": False},
            {"id": "aud1", "title": "Song", "channel": "Band - Topic", "duration": 200, "is_live": False},
            {"id": "rem1", "title": "Song (Slowed Remix)", "channel": "Random", "duration": 200, "is_live": False},
        ]
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            found = downloader.search_candidates(track)

        self.assertEqual(found["candidates"][0]["video_id"], "aud1")
        self.assertGreater(found["candidates"][0]["score"], found["candidates"][1]["score"] + 30)

    def test_live_track_does_not_penalize_live_marker(self) -> None:
        track = Track(id="t", name="Song (Live)", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        entry = {"id": "liv1", "title": "Song (Live)", "channel": "Band - Topic", "duration": 200, "is_live": False}
        self.assertFalse(download_search._has_unwanted_version_marker(entry["title"], track.name))

    def test_search_entries_prefers_ytmusic_songs_before_ytdlp(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        ytm_hit = [
            {"id": "ytm12345678", "title": "Song", "channel": "Band", "duration": 200, "is_live": False, "is_ytmusic_song": True}
        ]
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=ytm_hit),
            mock.patch.object(download_search.yt_dlp, "YoutubeDL") as ydl_mock,
        ):
            entries, err = download_search._search_entries(track, timeout_s=10)

        self.assertEqual(err, "")
        self.assertEqual(entries[0]["id"], "ytm12345678")
        ydl_mock.assert_not_called()

    def test_ytmusic_search_uses_lead_artist_before_full_credit_list(self) -> None:
        track = Track(id="t", name="Kemba Walker", artist="Eladio Carrion, Bad Bunny",
                      album="", duration="", img_url="", platform="Spotify", duration_ms=153000)
        good = [{
            "id": "kemba123456", "title": "Kemba Walker", "channel": "Eladio Carrion, Bad Bunny",
            "artists": ["Eladio Carrion", "Bad Bunny"], "duration": 153,
            "is_live": False, "is_ytmusic_song": True,
        }]
        junk = [{
            "id": "other123456", "title": "Sauceboy (Freestyle)", "channel": "Eladio Carrion",
            "artists": ["Eladio Carrion"], "duration": 143,
            "is_live": False, "is_ytmusic_song": True,
        }]
        calls: list[str] = []

        def _fake_search(query: str, _timeout: int):
            calls.append(query)
            return good if query == "Eladio Carrion Kemba Walker" else junk

        with mock.patch.object(download_search, "_search_ytmusic_songs", side_effect=_fake_search):
            result = downloader.search_candidates(track)

        self.assertEqual([c["video_id"] for c in result["candidates"]], ["kemba123456"])
        self.assertEqual(calls, ["Eladio Carrion Kemba Walker"])

    def test_unrelated_ytmusic_results_do_not_hide_verified_ytdlp_match(self) -> None:
        track = Track(id="t", name="Aerodynamic", artist="Daft Punk", album="Discovery",
                      duration="3:32", img_url="", platform="Spotify", duration_ms=212000)
        unrelated = [
            {"id": "wrong-song", "title": "Aerodynamite", "channel": "Daft Punk", "duration": 212},
            {"id": "wrong-artist", "title": "Aerodynamic", "channel": "Another Artist", "duration": 212},
            {"id": "wrong-version", "title": "Aerodynamic (Remix)", "channel": "Daft Punk", "duration": 212},
        ]
        correct = {"id": "right", "title": "Daft Punk - Aerodynamic (Official Audio)",
                   "channel": "Daft Punk - Topic", "duration": 212}
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=unrelated),
            mock.patch.object(download_search, "_load_cookie_jar", return_value=None),
            mock.patch.object(download_search.yt_dlp, "YoutubeDL") as ydl_mock,
        ):
            ydl_mock.return_value.__enter__.return_value.extract_info.return_value = {"entries": [correct]}
            result = downloader.search_video_id(track)

        self.assertTrue(result.ok, result.error)
        self.assertEqual(result.video_id, "right")

    def test_requested_edition_must_match(self) -> None:
        track = Track(id="t", name="Love Story (Taylor’s Version)", artist="Taylor Swift",
                      album="", duration="", img_url="", platform="Spotify", duration_ms=235000)
        entries = [
            {"id": "old", "title": "Love Story", "channel": "Taylor Swift", "duration": 235},
            {"id": "new", "title": "Love Story (Taylor's Version)", "channel": "Taylor Swift", "duration": 235},
        ]
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            result = downloader.search_candidates(track)

        self.assertEqual([candidate["video_id"] for candidate in result["candidates"]], ["new"])

    def test_candidates_keep_the_requested_explicit_or_clean_edition(self) -> None:
        track = Track(id="t", name="squabble up", artist="Kendrick Lamar", album="GNX",
                      duration="2:38", img_url="", platform="Spotify", duration_ms=158000,
                      is_explicit=True)
        base = {"title": track.name, "channel": track.artist, "duration": 158}
        entries = [
            {**base, "id": "clean", "isExplicit": False},
            {**base, "id": "unknown", "is_ytmusic_song": True},
            {**base, "id": "explicit", "isExplicit": True},
        ]
        explicit_key = download_search._stream_cache_key(track, "")
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            result = downloader.search_candidates(track)
            self.assertEqual([candidate["video_id"] for candidate in result["candidates"]], ["explicit"])
            track.is_explicit = False
            result = downloader.search_candidates(track)
            self.assertEqual([candidate["video_id"] for candidate in result["candidates"]], ["clean", "unknown"])
        self.assertNotEqual(explicit_key, download_search._stream_cache_key(track, ""))

    def test_catalog_song_with_opposite_explicit_flag_is_not_vetoed(self) -> None:
        # Spotify marca la pista no-explícita y la «Canción» de YouTube Music
        # explícita (misma grabación): no debe vetarla el flag; el ranking sí
        # prefiere la edición coincidente cuando existe.
        track = Track(id="t", name="Uno por Ellas", artist="Canserbero, Apache", album="",
                      duration="", img_url="", platform="Spotify", duration_ms=198000,
                      is_explicit=False)
        entries = [
            {"id": "expl", "title": "Uno por Ellas", "channel": "Canserbero y Apache",
             "artists": ["Canserbero", "Apache"],
             "duration": 198, "is_ytmusic_song": True, "isExplicit": True},
            {"id": "clean", "title": "Uno por Ellas", "channel": "Canserbero y Apache",
             "artists": ["Canserbero", "Apache"],
             "duration": 198, "is_ytmusic_song": True, "isExplicit": False},
            {"id": "video", "title": "Uno por Ellas", "channel": "Canserbero y Apache",
             "duration": 198, "isExplicit": True},
        ]
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            result = downloader.search_candidates(track)
        self.assertEqual(
            [candidate["video_id"] for candidate in result["candidates"]],
            ["clean", "expl"],
        )

    def test_same_title_by_another_artist_is_not_a_match(self) -> None:
        track = Track(id="t", name="Gimme Love", artist="Joji", album="Nectar", duration="3:35",
                      img_url="", platform="Spotify", duration_ms=215000)
        entries = [
            {"id": "homonym", "title": "Gimme Love", "channel": "Middle C", "duration": 202},
            {"id": "studio", "title": "Gimme Love", "channel": "Joji - Topic", "duration": 215},
        ]
        with mock.patch.object(download_search, "_search_entries", return_value=(entries, "")):
            result = downloader.search_candidates(track)

        self.assertEqual([candidate["video_id"] for candidate in result["candidates"]], ["studio"])

    def test_playback_exception_rejects_unverified_translated_title(self) -> None:
        # La excepción de reproducción amplía la búsqueda, no la validación.
        # Un título traducido con otro crédito y sin señal de artista/título
        # equivalente queda para revisión manual en vez de sonar otra orquesta
        # (mismo criterio que `same_song` de ytm-rs).
        track = Track(
            id="t", name="Concierto Para Piano N°2 En DO Menor Op. 18. Adagio Sostenuto",
            artist="Orquesta Sinfónica de Radio Berlin", album="Rachmaninov",
            duration="10:30", img_url="", platform="Spotify", duration_ms=630000,
        )
        ytm = [{
            "id": "KtsXkr9onMY",
            "title": "Piano Concerto No. 2 in C Minor, Op. 18: II. Adagio sostenuto",
            "channel": "Münchner Symphoniker, Henry Adolph, Dieter Goldmann, Sergei Rachmaninov",
            "artists": ["Münchner Symphoniker", "Henry Adolph", "Dieter Goldmann", "Sergei Rachmaninov"],
            "duration": 630,
            "is_live": False,
            "is_ytmusic_song": True,
        }]
        wide = [{
            "id": "fullconcert1", "title": "Rachmaninoff Piano Concerto No. 2 Full Concert",
            "channel": "Some Channel", "duration": 2300, "is_live": False,
        }]
        attempts: list[tuple[str, bool]] = []

        def _fake_resolve(url, *_args, **kwargs):
            attempts.append((url, bool(kwargs.get("loose"))))
            return {"url": "https://cdn.example/audio.m4a", "error": ""}, "", False

        self.addCleanup(download_search.clear_stream_cache)
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=ytm),
            mock.patch.object(download_search, "_search_entries", return_value=(wide, "")),
            mock.patch.object(download_search, "_load_cookie_jar", return_value=None),
            mock.patch.object(download_search, "_resolve_watch_url", side_effect=_fake_resolve),
        ):
            strict = downloader.search_candidates(track)
            result = download_search.resolve_stream_info(track, timeout_s=5, force_refresh=True)

        self.assertEqual(strict["candidates"], [])
        self.assertIn("Ningún resultado coincide", strict["error"])
        self.assertEqual(attempts, [])
        self.assertEqual(result["url"], "")
        self.assertTrue(result["error"])
        self.assertTrue(result.get("needs_review"))

    def test_weak_remasterizado_title_still_matches(self) -> None:
        track = Track(id="t", name="Oye Mi Amor", artist="Maná", album="",
                      duration="4:23", img_url="", platform="Spotify", duration_ms=263000)
        self.assertTrue(download_search._accept_result(
            track, "Oye Mi Amor (2019 Remasterizado)", 274, ["Maná"],
        ))

    def test_search_entries_retries_once_when_ytmusic_results_are_unstable(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="", duration_ms=200000)
        unrelated = [{
            "id": "wrong", "title": "Other Song", "channel": "Other Artist",
            "duration": 180, "is_live": False, "is_ytmusic_song": True,
        }]
        good = [{
            "id": "right", "title": "Song", "channel": "Band",
            "artists": ["Band"], "duration": 200, "is_live": False,
            "is_ytmusic_song": True,
        }]
        calls: list[str] = []

        def _fake_ytm(query: str, _timeout: int):
            calls.append(query)
            return good if len(calls) == 3 else unrelated

        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", side_effect=_fake_ytm),
            mock.patch.object(download_search, "_search_ytdlp_query") as ytdlp_mock,
        ):
            entries, err = download_search._search_entries(track, timeout_s=10)

        self.assertEqual(err, "")
        self.assertEqual([e["id"] for e in entries], ["right"])
        self.assertEqual(calls[-1], calls[0])
        self.assertEqual(len(calls), 3)
        ytdlp_mock.assert_not_called()

    def test_search_playback_candidates_filters_live_and_long_only(self) -> None:
        ytm = [
            {"id": "ok1", "title": "Song", "channel": "Band", "duration": 200,
             "is_live": False, "is_ytmusic_song": True},
            {"id": "live", "title": "Song live", "channel": "Band", "duration": 200,
             "is_live": True, "is_ytmusic_song": True},
            {"id": "long", "title": "Song full concert", "channel": "Band", "duration": 2400,
             "is_live": False, "is_ytmusic_song": True},
        ]
        wide = [{"id": "ok2", "title": "Song (video)", "channel": "BandVEVO", "duration": 201}]
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=ytm),
            mock.patch.object(download_search, "_search_ytdlp_query", return_value=(wide, "")),
        ):
            candidates = download_search.search_playback_candidates("Band Song", 5)
        self.assertEqual([c["video_id"] for c in candidates], ["ok1", "ok2"])
        self.assertEqual(candidates[0]["url"], "https://www.youtube.com/watch?v=ok1")

    def test_loose_accepts_valid_candidate_by_equivalent_title_and_artist(self) -> None:
        track = Track(id="t", name="¿Quien Tu Eres?", artist="Bad Bunny", album="",
                      duration="", img_url="", platform="Spotify", duration_ms=159000,
                      is_explicit=True)
        ytm = [{
            "id": "kk0paA3Q1wA", "title": "¿Quién Tú Eres?", "channel": "Bad Bunny",
            "artists": ["Bad Bunny"], "duration": 160, "is_live": False,
            "is_ytmusic_song": True,
        }]
        attempts: list[tuple[str, bool]] = []

        def _fake_resolve(url, *_args, **kwargs):
            attempts.append((url, bool(kwargs.get("loose"))))
            return {"url": "https://cdn.example/audio.m4a", "error": ""}, "", False

        self.addCleanup(download_search.clear_stream_cache)
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=ytm),
            mock.patch.object(download_search, "_search_entries", return_value=([], "")),
            mock.patch.object(download_search, "_load_cookie_jar", return_value=None),
            mock.patch.object(download_search, "_resolve_watch_url", side_effect=_fake_resolve),
        ):
            result = download_search.resolve_stream_info(track, timeout_s=5, force_refresh=True)

        self.assertEqual(attempts, [("https://www.youtube.com/watch?v=kk0paA3Q1wA", True)])
        self.assertEqual(result["url"], "https://cdn.example/audio.m4a")
        self.assertEqual(result["error"], "")

    def test_loose_innertube_rejects_wrong_song_and_accepts_verified_metadata(self) -> None:
        track = Track(
            id="t", name="Concierto Para Piano N°2 En DO Menor Op. 18. Adagio Sostenuto",
            artist="Orquesta Sinfónica de Radio Berlin", album="Rachmaninov",
            duration="10:30", img_url="", platform="Spotify", duration_ms=630000,
        )
        innertube = {
            "url": "https://rr1.googlevideo.com/videoplayback?expire=9999999999",
            "ext": "m4a", "acodec": "mp4a.40.2", "abr": 128,
            "title": "Piano Concerto No. 2 in C Minor, Op. 18: II. Adagio sostenuto",
            "author": "Münchner Symphoniker, Sergei Rachmaninov", "duration_s": 630,
        }

        class _NoYDL:
            def __init__(self, _opts):
                raise AssertionError("yt-dlp no debía invocarse si Innertube resuelve el flujo laxo")

        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=innertube),
            mock.patch.object(download_search.yt_dlp, "YoutubeDL", _NoYDL),
        ):
            payload, err, _hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=KtsXkr9onMY", track,
                is_direct=False, timeout_s=5, jar=None, loose=True,
            )
        self.assertIsNone(payload)
        self.assertTrue(err)

        # La misma ruta acepta cuando Innertube confirma título y artista.
        verified = dict(innertube, title="Hotline Bling", author="Drake", duration_s=267)
        hotline = Track(id="t2", name="Hotline Bling", artist="Drake", album="",
                        duration="", img_url="", platform="Spotify", duration_ms=267000)
        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=verified),
            mock.patch.object(download_search.yt_dlp, "YoutubeDL", _NoYDL),
        ):
            payload, err, hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=abc12345678", hotline,
                is_direct=False, timeout_s=5, jar=None, loose=True,
            )
        self.assertIsNotNone(payload)
        self.assertEqual(payload["url"], verified["url"])
        self.assertEqual(err, "")
        self.assertFalse(hard)

    def test_stream_uses_ytdlp_search_when_verified_ytmusic_match_cannot_play(self) -> None:
        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="Spotify", duration_ms=200000)
        initial = dict(self._entry("preferred", "Song", 200), is_ytmusic_song=True)
        backup = self._entry("fallback", "Song", 200)
        attempts = []

        def resolve(url, *_args, **_kwargs):
            attempts.append(url.rsplit("=", 1)[-1])
            if url.endswith("fallback"):
                return {"url": "https://cdn.example/audio.m4a", "error": ""}, "", False
            return None, "Audio inaccesible", False

        self.addCleanup(download_search.clear_stream_cache)
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=[initial]) as ytm,
            mock.patch.object(download_search, "_load_cookie_jar", return_value=None),
            mock.patch.object(download_search, "_resolve_watch_url", side_effect=resolve),
            mock.patch.object(download_search.yt_dlp, "YoutubeDL") as ydl,
        ):
            ydl.return_value.__enter__.return_value.extract_info.return_value = {"entries": [initial, backup]}
            result = download_search.resolve_stream_info(track, timeout_s=5, force_refresh=True)

        self.assertEqual(result["url"], "https://cdn.example/audio.m4a")
        self.assertEqual(attempts, ["preferred", "fallback"])
        ytm.assert_called_once_with("Band Song", 5)

    def test_artist_matching_accepts_collaborations_band_suffix_and_compact_channel(self) -> None:
        # Colaboraciones "&" vs "," y canal oficial del artista principal
        big_dawgs = Track(id="t1", name="Big Dawgs", artist="Hanumankind & Kalmi", album="",
                          duration="3:10", img_url="", platform="Apple Music", duration_ms=190000)
        self.assertTrue(download_search._entry_matches_track(
            big_dawgs, {"title": "Big Dawgs", "artists": ["Hanumankind", "Kalmi"], "duration": 191},
        ))
        self.assertTrue(download_search._entry_matches_track(
            big_dawgs, {"title": "Big Dawgs", "channel": "Hanumankind", "duration": 191},
        ))
        self.assertFalse(download_search._entry_matches_track(
            big_dawgs, {"title": "Big Dawgs", "channel": "Pizza Music", "duration": 191},
        ))

        still_hot = Track(id="t2", name="Still Hot", artist="Nic D & Connor Price", album="",
                          duration="2:11", img_url="", platform="Apple Music", duration_ms=131000)
        self.assertTrue(download_search._entry_matches_track(
            still_hot, {"title": "Still Hot", "artists": ["Nic D", "Connor Price"], "duration": 131},
        ))

        # Sufijo de banda ("Juan Luis Guerra" vs "Juan Luis Guerra 4.40")
        jlg = Track(id="t3", name="A Pedir Su Mano", artist="Juan Luis Guerra", album="",
                    duration="4:54", img_url="", platform="Apple Music", duration_ms=294000)
        self.assertTrue(download_search._entry_matches_track(
            jlg, {"title": "A Pedir Su Mano", "artists": ["Juan Luis Guerra 4.40"], "duration": 296},
        ))
        self.assertFalse(download_search._entry_matches_track(
            jlg, {"title": "A Pedir Su Mano", "artists": ["Hugo Liscano", "Javier Galué"], "duration": 296},
        ))

        # Canal sin espacios ("Imagine Dragons" vs "ImagineDragons")
        sharks = Track(id="t4", name="Sharks", artist="Imagine Dragons", album="",
                       duration="3:10", img_url="", platform="Apple Music", duration_ms=190000)
        self.assertTrue(download_search._entry_matches_track(
            sharks, {"title": "Sharks", "channel": "ImagineDragons", "duration": 191},
        ))

        # "(Album Version)" es grabación estándar de estudio, no versión alterna
        qotsa = Track(id="t5", name="God Is In The Radio", artist="Queens of the Stone Age", album="",
                      duration="6:04", img_url="", platform="Apple Music", duration_ms=364000)
        self.assertTrue(download_search._accept_result(
            qotsa, "God Is In The Radio (Album Version)", 365, ["Queens Of The Stone Age"],
        ))

        # Varianzas menores de título (remaster, acentos/apóstrofos) sí pasan;
        # otros títulos parecidos ("Sharks" vs "Shark", "Aerodynamic" vs "Aerodynamite") no.
        queen = Track(id="t6", name="Bohemian Rhapsody", artist="Queen", album="",
                      duration="5:55", img_url="", platform="Spotify", duration_ms=355000)
        self.assertTrue(download_search._accept_result(
            queen, "Bohemian Rhapsody (Remastered 2011)", 355, ["Queen"],
        ))
        accents = Track(id="t7", name="A Dónde se Fue", artist="Canserbero", album="",
                        duration="3:50", img_url="", platform="Spotify", duration_ms=230000)
        self.assertTrue(download_search._accept_result(
            accents, "A Donde Se Fue", 230, ["Canserbero"],
        ))
        self.assertFalse(download_search._accept_result(
            sharks, "Shark", 190, ["Imagine Dragons"],
        ))

        # Sufijo tras guion en el ORIGINAL (origen Spotify): el candidato con
        # el calificador entre paréntesis es la misma grabación y debe pasar;
        # la versión sin calificador sigue rechazándose por calificadores.
        miranda = Track(id="t8", name="Miranda - Demo Version", artist="Slowdive", album="",
                        duration="3:49", img_url="", platform="Spotify", duration_ms=229000)
        self.assertTrue(download_search._accept_result(
            miranda, "Miranda (Demo Version)", 230, ["Slowdive"], is_ytmusic_song=True,
        ))
        self.assertFalse(download_search._accept_result(
            miranda, "Miranda", 288, ["Slowdive"], is_ytmusic_song=True,
        ))
        deluxe = Track(id="t9", name="De-Luxe - 2025 Remaster", artist="Lush", album="",
                       duration="3:29", img_url="", platform="Spotify", duration_ms=209000)
        self.assertTrue(download_search._accept_result(
            deluxe, "De-Luxe (2025 Remaster)", 212, ["Lush"], is_ytmusic_song=True,
        ))


    def test_feat_credit_position_does_not_reject_same_recording(self) -> None:
        # Apple pone el feat en el título; YouTube en la lista de artistas.
        # Sin tratarlo como crédito, el título puntuaba ~59 y ningún
        # candidato verificado coincidía («peekaboo (feat. AZ Chike)» real).
        apple = Track(id="p1", name="peekaboo (feat. AZ Chike)", artist="Kendrick Lamar",
                      album="GNX", duration="2:55", img_url="", platform="Apple Music",
                      duration_ms=175000)
        self.assertTrue(download_search._entry_matches_track(
            apple,
            {"title": "peekaboo", "artists": ["Kendrick Lamar", "AZ Chike"],
             "duration": 175, "is_ytmusic_song": True},
        ))
        self.assertTrue(download_search._accept_result(
            apple, "peekaboo", 175, ["Kendrick Lamar"], is_ytmusic_song=True,
        ))
        # Inverso: origen limpio (Spotify) y candidato con feat en el título.
        spotify = Track(id="p2", name="peekaboo", artist="Kendrick Lamar, AZ Chike",
                        album="GNX", duration="2:55", img_url="", platform="Spotify",
                        duration_ms=175000)
        self.assertTrue(download_search._accept_result(
            spotify, "peekaboo (feat. AZ Chike)", 175,
            ["Kendrick Lamar", "AZ Chike"], is_ytmusic_song=True,
        ))
        # Un título realmente distinto sigue rechazándose.
        self.assertFalse(download_search._accept_result(
            apple, "peekaboo - AZ Chike Remix", 175, ["Kendrick Lamar"],
            is_ytmusic_song=True,
        ))


class CrossDownloadManifestTest(unittest.TestCase):
    def test_write_download_manifest_clears_external_source_path(self) -> None:
        import tempfile
        from pathlib import Path
        from engine.downloader import read_playlist_manifest, write_playlist_manifest

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target_dir = root / "FM [Spotify]"
            other_dir = root / "MM [Apple Music]"
            target_dir.mkdir()
            other_dir.mkdir()

            ext_file = other_dir / "Artist A - External.mp3"
            ext_file.write_bytes(b"mp3")
            own_file = target_dir / "Artist B - Local.mp3"
            own_file.write_bytes(b"mp3")

            ext_track = Track(
                id="ext_1", name="External", artist="Artist A", album="Alb A",
                duration="3:10", img_url="", platform="Spotify",
                isrc="USABC2400001", duration_ms=190000, source_path=str(ext_file),
            )
            own_track = Track(
                id="own_1", name="Local", artist="Artist B", album="Alb B",
                duration="2:50", img_url="", platform="Spotify",
                isrc="USABC2400002", duration_ms=170000, source_path=str(own_file),
            )

            state = AppState(service=None)
            state._download_runner._write_download_manifest(
                target_dir,
                "FM",
                "Spotify",
                [ext_track, own_track],
                write_playlist_manifest,
                read_playlist_manifest,
            )

            manifest = read_playlist_manifest(target_dir)
            self.assertIsNotNone(manifest)
            by_id = {e["id"]: e for e in manifest["tracks"]}
            self.assertEqual(by_id["ext_1"]["path"], "")
            self.assertEqual(by_id["ext_1"]["isrc"], "USABC2400001")
            self.assertEqual(by_id["ext_1"]["duration_ms"], 190000)
            self.assertEqual(by_id["own_1"]["path"], str(own_file))


class DynamicDownloadQueueTest(unittest.TestCase):
    def test_android_queue_uses_m4a_with_no_ffmpeg(self) -> None:
        import asyncio
        import tempfile
        from types import SimpleNamespace

        async def run() -> None:
            with tempfile.TemporaryDirectory() as folder:
                state = _state()
                track = Track(id="t1", name="Song", artist="Artist", album="",
                              duration="", img_url="", platform="Spotify")
                with (
                    mock.patch("core.platform._android_runtime", True),
                    mock.patch("engine.downloader.ffmpeg_available", return_value=False),
                    mock.patch("services.settings_store.get_covers_online", return_value=False),
                    mock.patch("engine.downloader.download_audio") as download,
                ):
                    download.return_value = SimpleNamespace(
                        ok=True, path=str(Path(folder) / "Song.m4a"),
                        video_id="fixture", skipped=False, code="", error="",
                    )
                    await state.download_tracks([track], audio_format="mp3", destination_dir=folder)
                    self.assertEqual(download.call_args.kwargs["audio_format"], "m4a")
                    self.assertEqual(state.download_done[0]["format"], "m4a")
                    download.reset_mock()
                    await state.retry_downloads([{"_track": track}], audio_format="mp3")
                    self.assertEqual(download.call_args.kwargs["audio_format"], "m4a")

        asyncio.run(run())

    def test_enqueues_tracks_while_running_and_completes_per_batch(self) -> None:
        import asyncio
        import tempfile
        import time
        from types import SimpleNamespace
        from core.models import TransferState

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                st = _state()
                t1 = Track(id="t1", name="Song 1", artist="Art 1", album="", duration="3:00", img_url="", platform="Spotify")
                t2 = Track(id="t2", name="Song 2", artist="Art 2", album="", duration="3:00", img_url="", platform="Spotify")
                t3 = Track(id="t3", name="Song 3", artist="Art 3", album="", duration="3:00", img_url="", platform="Spotify")

                active_now = 0
                max_parallel = 0

                def _fake_download_audio(track, destination_dir=None, audio_format="mp3", **_kw):
                    nonlocal active_now, max_parallel
                    active_now += 1
                    max_parallel = max(max_parallel, active_now)
                    try:
                        # t1 termina rápido, t2 y t3 tardan un poco más
                        time.sleep(0.03 if track.id == "t1" else 0.08)
                        out = Path(destination_dir) / f"{track.id}.{audio_format}"
                        out.write_bytes(b"audio")
                        return SimpleNamespace(ok=True, path=str(out), video_id=f"vid_{track.id}", skipped=False, code="", error="")
                    finally:
                        active_now -= 1

                with mock.patch("engine.downloader.ffmpeg_available", return_value=True), \
                     mock.patch("engine.downloader.download_audio", side_effect=_fake_download_audio), \
                     mock.patch("services.settings_store.get_covers_online", return_value=False):
                    task1 = st.download_tracks([t1], destination_dir=tmp, playlist_name="Lista", platform="Spotify")
                    await asyncio.sleep(0.005)
                    # Mientras t1 está corriendo, encolamos t2 y t3 individualmente
                    self.assertEqual(st.download_state, TransferState.RUNNING)
                    task2 = st.download_tracks([t2], destination_dir=tmp, playlist_name="Lista", platform="Spotify")
                    task3 = st.download_tracks([t3], destination_dir=tmp, playlist_name="Lista", platform="Spotify")
                    # Duplicado en caliente reutiliza el mismo future sin inflar download_total
                    task2_dup = st.download_tracks([t2], destination_dir=tmp, playlist_name="Lista", platform="Spotify")
                    self.assertEqual(st.download_total, 3)

                    await task1
                    # Cuando task1 retorna, t1 ya tiene archivo en disco aunque t3 siga en curso
                    self.assertTrue(bool(t1.source_path and Path(t1.source_path).is_file()))

                    await asyncio.gather(task2, task3, task2_dup)
                    self.assertEqual(st.download_state, TransferState.DONE)
                    self.assertEqual(len(st.download_done), 3)
                    self.assertGreaterEqual(max_parallel, 2)
                    self.assertLessEqual(max_parallel, 2)

        asyncio.run(_run())


class DownloadQueueLifecycleTest(unittest.TestCase):
    """Regresiones del encolado en caliente: pausa, cancelación, mezcla y dedup."""

    def _patches(self, fake):
        return (
            mock.patch("engine.downloader.ffmpeg_available", return_value=True),
            mock.patch("engine.downloader.download_audio", side_effect=fake),
            mock.patch("services.settings_store.get_covers_online", return_value=False),
            mock.patch("services.local_index.match_tracks_against_library", return_value=[]),
        )

    @staticmethod
    def _track(tid: str, name: str = "", artist: str = "") -> Track:
        return Track(
            id=tid, name=name or f"Song {tid}", artist=artist or f"Art {tid}",
            album="", duration="3:00", img_url="", platform="Spotify",
        )

    def test_enqueue_while_paused_does_not_clobber_the_new_queue(self) -> None:
        """Encolar en pausa abre sesión nueva sin que la vieja pise su estado."""
        import asyncio
        import tempfile
        import time
        from types import SimpleNamespace
        from engine.downloader import DOWNLOAD_PAUSED

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                st = _state()
                t1 = self._track("t1")
                t2 = self._track("t2")

                def _fake(track, destination_dir=None, audio_format="mp3", **kw):
                    pause = kw.get("pause_event")
                    for _ in range(30):
                        if pause is not None and pause.is_set():
                            return SimpleNamespace(
                                ok=False, path="", video_id="", skipped=False,
                                code=DOWNLOAD_PAUSED, error="Pausada",
                            )
                        time.sleep(0.01)
                    out = Path(destination_dir) / f"{track.id}.{audio_format}"
                    out.write_bytes(b"audio")
                    return SimpleNamespace(
                        ok=True, path=str(out), video_id=f"v_{track.id}",
                        skipped=False, code="", error="",
                    )

                p1, p2, p3, p4 = self._patches(_fake)
                with p1, p2, p3, p4:
                    task1 = st.download_tracks(
                        [t1], destination_dir=tmp, playlist_name="A", platform="Spotify"
                    )
                    await asyncio.sleep(0.02)
                    st.pause_downloads()

                    task2 = st.download_tracks(
                        [t2], destination_dir=tmp, playlist_name="A", platform="Spotify"
                    )
                    await asyncio.gather(task1, task2)

                # La cola nueva nace pausada y queda pendiente, no fallida.
                self.assertTrue(st.download_paused)
                self.assertIn(t2, st._download_pending_tracks)
                self.assertFalse(any(e.get("id") == "t2" for e in st.download_failed))
                self.assertEqual(
                    [m["id"] for m in st.download_missing if m["id"] == "t2"], ["t2"]
                )

        asyncio.run(_run())

    def test_enqueue_after_cancel_is_not_discarded(self) -> None:
        """Lo encolado justo después de cancelar no sale como «Cancelada»."""
        import asyncio
        import tempfile
        import time
        from types import SimpleNamespace

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                st = _state()
                t1 = self._track("t1")
                t2 = self._track("t2")

                def _fake(track, destination_dir=None, audio_format="mp3", **_kw):
                    time.sleep(0.06)
                    out = Path(destination_dir) / f"{track.id}.{audio_format}"
                    out.write_bytes(b"audio")
                    return SimpleNamespace(
                        ok=True, path=str(out), video_id=f"v_{track.id}",
                        skipped=False, code="", error="",
                    )

                p1, p2, p3, p4 = self._patches(_fake)
                with p1, p2, p3, p4:
                    task1 = st.download_tracks(
                        [t1], destination_dir=tmp, playlist_name="A", platform="Spotify"
                    )
                    await asyncio.sleep(0.02)
                    st.cancel_downloads()
                    task2 = st.download_tracks(
                        [t2], destination_dir=tmp, playlist_name="A", platform="Spotify"
                    )
                    await asyncio.gather(task1, task2)

                self.assertTrue(bool(t2.source_path and Path(t2.source_path).is_file()))
                self.assertFalse(any(e.get("id") == "t2" for e in st.download_failed))
                self.assertIn("t2", [e["id"] for e in st.download_done])

        asyncio.run(_run())

    def test_cancel_marks_waiting_tracks_without_recording_a_failure(self) -> None:
        import asyncio
        import tempfile
        import threading
        from types import SimpleNamespace

        async def _run() -> None:
            started = threading.Event()
            release = threading.Event()
            state = _state()
            first = self._track("first")
            waiting = self._track("waiting")

            def _fake(track, destination_dir=None, **_kwargs):
                self.assertIs(track, first)
                started.set()
                self.assertTrue(release.wait(2))
                out = Path(destination_dir) / "first.mp3"
                out.write_bytes(b"audio")
                return SimpleNamespace(ok=True, path=str(out), video_id="first", skipped=False, code="", error="")

            p1, p2, p3, p4 = self._patches(_fake)
            with tempfile.TemporaryDirectory() as tmp, p1, p2, p3, p4, mock.patch(
                "core.config.DOWNLOAD_CONCURRENCY", 1
            ):
                task = state.download_tracks([first, waiting], destination_dir=tmp)
                try:
                    self.assertTrue(await asyncio.to_thread(started.wait, 2))
                    state.cancel_downloads()
                finally:
                    release.set()
                    await asyncio.wait_for(task, timeout=5)

            self.assertEqual(state.download_items[1]["status"], "cancelled")
            self.assertEqual(state.download_items[1]["error"], "")
            self.assertEqual(state.download_failed, [])
            self.assertEqual([entry["id"] for entry in state.download_missing], ["waiting"])

        asyncio.run(_run())

    def test_cancel_restored_paused_queue_clears_state_and_journal(self) -> None:
        import tempfile
        from core.jobs import JobJournal, track_snapshot
        from ui.views.downloads_view import DownloadsView

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "jobs.db"
            journal = JobJournal(db_path)
            t1 = self._track("p1")
            t2 = self._track("p2")
            j1 = journal.create(
                "download",
                {
                    "track": track_snapshot(t1),
                    "context": {
                        "format": "mp3",
                        "destination_dir": tmp,
                        "playlist_name": "Mix",
                        "platform": "Spotify",
                    },
                },
            )
            j2 = journal.create(
                "download",
                {
                    "track": track_snapshot(t2),
                    "context": {
                        "format": "mp3",
                        "destination_dir": tmp,
                        "playlist_name": "Mix",
                        "platform": "Spotify",
                    },
                },
            )
            st = _state()
            st.job_journal = journal
            st._download_runner.restore(journal.recoverable("download"))
            self.assertTrue(st.download_paused)
            self.assertEqual(len(st._download_pending_tracks), 2)

            page = mock.MagicMock(width=1200, height=760, overlay=[], services=[])
            page.platform = "linux"
            dv = DownloadsView(page, st, library_state=None)
            dv._refresh()
            self.assertFalse(dv._cancel_btn.disabled)

            dv._on_cancel()
            self.assertFalse(st.download_paused)
            self.assertEqual(st._download_pending_tracks, [])
            self.assertEqual(st.download_missing, [])
            self.assertTrue(all(it["status"] == "cancelled" for it in st.download_items))
            self.assertEqual(journal.recoverable("download"), [])
            self.assertTrue(dv._cancel_btn.disabled)
            self.assertTrue(dv._pause_btn.disabled)
            self.assertIsNotNone(j1)
            self.assertIsNotNone(j2)

    def test_resume_keeps_each_track_context_when_playlists_are_mixed(self) -> None:
        """Reanudar devuelve cada pista a su carpeta y a su playlist."""
        import asyncio

        async def _run() -> None:
            st = _state()
            a = self._track("a")
            b = self._track("b")
            runner = st._download_runner
            runner._track_ctx[id(a)] = {
                "format": "mp3", "destination_dir": "/tmp/A",
                "playlist_name": "PlA", "platform": "Spotify",
            }
            runner._track_ctx[id(b)] = {
                "format": "mp3", "destination_dir": "/tmp/B",
                "playlist_name": "PlB", "platform": "Spotify",
            }

            groups = runner._group_by_ctx([a, b])
            self.assertEqual(
                sorted(n for _, trs in groups for n in [len(trs)]), [1, 1]
            )
            self.assertEqual(
                sorted(ctx["playlist_name"] for ctx, _ in groups), ["PlA", "PlB"]
            )

            st._download_pending_tracks = [a, b]
            st.download_paused = True
            st._download_task = None
            with mock.patch.object(st, "download_tracks") as dl:
                await st.resume_downloads()

            self.assertEqual(dl.call_count, 2)
            names = sorted(
                c.kwargs.get("playlist_name", "") for c in dl.call_args_list
            )
            self.assertEqual(names, ["PlA", "PlB"])

        asyncio.run(_run())

    def test_dedup_by_key_copies_source_path_to_every_track_object(self) -> None:
        """Dos objetos Track de la misma canción reciben el mismo archivo."""
        import asyncio
        import tempfile
        import time
        from types import SimpleNamespace

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                st = _state()
                a = self._track("dup", "Same Song", "Same Artist")
                b = self._track("dup", "Same Song", "Same Artist")

                def _fake(track, destination_dir=None, audio_format="mp3", **_kw):
                    time.sleep(0.06)
                    out = Path(destination_dir) / f"{track.id}.{audio_format}"
                    out.write_bytes(b"audio")
                    return SimpleNamespace(
                        ok=True, path=str(out), video_id="v_dup",
                        skipped=False, code="", error="",
                    )

                p1, p2, p3, p4 = self._patches(_fake)
                with p1, p2, p3, p4:
                    task_a = st.download_tracks(
                        [a], destination_dir=tmp, playlist_name="A", platform="Spotify"
                    )
                    await asyncio.sleep(0.01)
                    task_b = st.download_tracks(
                        [b], destination_dir=tmp, playlist_name="A", platform="Spotify"
                    )
                    await asyncio.gather(task_a, task_b)

                self.assertEqual(st.download_total, 1)
                self.assertTrue(a.source_path)
                self.assertEqual(a.source_path, b.source_path)

        asyncio.run(_run())

    def test_flat_download_store_and_playlist_audio_export(self) -> None:
        import asyncio
        import tempfile
        from types import SimpleNamespace
        from engine.downloader import export_playlist_audio_files
        from services import settings_store

        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                dl_root = Path(tmp) / "downloads"
                dl_root.mkdir()
                st = _state()
                t1 = self._track("p1", "Song One", "Artist A")
                t2 = self._track("p2", "Song Two", "Artist B")
                t3 = self._track("p3", "Not Downloaded", "Artist C")
                seen_dirs: list[Path] = []

                def _fake(track, destination_dir=None, audio_format="mp3", **_kw):
                    seen_dirs.append(Path(destination_dir))
                    out = Path(destination_dir) / f"{track.artist} - {track.name}.{audio_format}"
                    out.write_bytes(f"data:{track.id}".encode())
                    return SimpleNamespace(
                        ok=True, path=str(out), video_id=f"v_{track.id}",
                        skipped=False, code="", error="",
                    )

                p1, p2, p3, p4 = self._patches(_fake)
                with p1, p2, p3, p4:
                    await st.download_tracks(
                        [t1], destination_dir=str(dl_root), playlist_name="Lista A", platform="Spotify",
                    )
                    await st.download_tracks(
                        [t2], destination_dir=str(dl_root), playlist_name="Lista B", platform="YouTube Music",
                    )

                self.assertEqual(seen_dirs, [dl_root, dl_root])
                self.assertFalse((dl_root / "playlist.json").exists())
                self.assertEqual(Path(t1.source_path).parent, dl_root)
                self.assertEqual(Path(t2.source_path).parent, dl_root)

                export_base = Path(tmp) / "usb"
                res = export_playlist_audio_files(
                    [t1, t3, t2], export_base, playlist_name="Mi Viaje", numbered=True,
                )
                self.assertEqual(res["copied"], 2)
                self.assertEqual(res["skipped"], 1)
                self.assertEqual(res["errors"], [])
                out_dir = Path(res["dest_dir"])
                self.assertEqual(out_dir, export_base / "Mi Viaje")
                exported_names = sorted(p.name for p in out_dir.iterdir())
                self.assertEqual(
                    exported_names,
                    ["01 - Artist A - Song One.mp3", "02 - Artist B - Song Two.mp3"],
                )

                # Cambiar download_dir conserva la carpeta anterior en local_folders
                from unittest.mock import patch

                new_dl = Path(tmp) / "downloads_v2"
                new_dl.mkdir()
                settings_file = Path(tmp) / "settings.json"
                with (
                    patch.object(settings_store, "SETTINGS_JSON", settings_file),
                    patch.object(settings_store, "ensure_config_dir", lambda: settings_file.parent.mkdir(parents=True, exist_ok=True)),
                    patch.object(settings_store, "_CACHE", None),
                ):
                    settings_store.set_download_dir(dl_root)
                    settings_store.set_download_dir(new_dl)
                    self.assertEqual(settings_store.get_download_dir(), str(new_dl))
                    self.assertIn(str(dl_root), settings_store.get_local_folders())

        asyncio.run(_run())


class Ola4AudioAndSettingsTest(unittest.TestCase):
    """Pruebas de Ola 4: sidecar por pista, streaming sin FFmpeg y settings_store."""

    def test_opus_wav_sidecar_uses_per_track_stem_not_shared_cover_jpg(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p1 = root / "Artist A - Track One.opus"
            p2 = root / "Artist B - Track Two.wav"
            p3 = root / "Artist C - Track Three.mp3"
            for p in (p1, p2, p3):
                p.write_bytes(b"audio")

            downloader._write_sidecar_if_needed(p1, b"\xff\xd8\xffcover1")
            downloader._write_sidecar_if_needed(p2, b"\xff\xd8\xffcover2")
            downloader._write_sidecar_if_needed(p3, b"\xff\xd8\xffcover3")

            self.assertFalse((root / "cover.jpg").exists())
            self.assertEqual((root / "Artist A - Track One.jpg").read_bytes(), b"\xff\xd8\xffcover1")
            self.assertEqual((root / "Artist B - Track Two.jpg").read_bytes(), b"\xff\xd8\xffcover2")
            self.assertFalse((root / "Artist C - Track Three.jpg").exists())

    def test_stream_without_ffmpeg_prefers_audio_only_and_rejects_video(self) -> None:
        download_search.clear_stream_cache()
        seen_formats: list[str] = []

        class _VideoThenAudioYDL:
            def __init__(self, opts):
                seen_formats.append(str(opts.get("format") or ""))
                self._clients = opts["extractor_args"]["youtube"]["player_client"]
                self.cookiejar = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                if "android_vr" in self._clients:
                    return {
                        "url": "https://cdn.example/itag18.mp4",
                        "ext": "mp4",
                        "vcodec": "avc1.42001E",
                        "acodec": "mp4a.40.2",
                        "duration": 180,
                    }
                return {
                    "url": "https://cdn.example/audio140.m4a",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "duration": 180,
                }

        tr = Track(
            id="yt_noff",
            name="Audio Only",
            artist="Artist",
            album="",
            duration="3:00",
            img_url="",
            platform="YouTube Music",
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        with (
            mock.patch("engine.download_search.shutil.which", return_value=None),
            mock.patch("engine.download_search.resolve_ffmpeg_path", return_value=None),
            mock.patch("engine.download_search._requires_ffmpeg_remux", return_value=True),
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _VideoThenAudioYDL),
            mock.patch("engine.download_search._load_cookie_jar", return_value=None),
            mock.patch("engine.download_search._direct_innertube_audio_url", return_value=None),
            mock.patch("engine.download_search._verify_stream_url", return_value=True),
            self.assertLogs("engine.download_search", level="WARNING") as logs,
        ):
            res = download_search.resolve_stream_info(tr)

        self.assertEqual(res["url"], "https://cdn.example/audio140.m4a")
        self.assertTrue(all("/18/" not in f for f in seen_formats))
        self.assertTrue(any("FFmpeg" in msg for msg in logs.output))
        download_search.clear_stream_cache()

        class _VideoOnlyYDL:
            def __init__(self, opts):
                self.cookiejar = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                return {
                    "url": "https://cdn.example/only18.mp4",
                    "ext": "mp4",
                    "vcodec": "avc1.42001E",
                    "acodec": "mp4a.40.2",
                    "duration": 180,
                }

        with (
            mock.patch("engine.download_search.shutil.which", return_value=None),
            mock.patch("engine.download_search.resolve_ffmpeg_path", return_value=None),
            mock.patch("engine.download_search._requires_ffmpeg_remux", return_value=True),
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _VideoOnlyYDL),
            mock.patch("engine.download_search._load_cookie_jar", return_value=None),
            mock.patch("engine.download_search._direct_innertube_audio_url", return_value=None),
            mock.patch("engine.download_search._verify_stream_url", return_value=True),
            self.assertLogs("engine.download_search", level="WARNING"),
        ):
            res_fail = download_search.resolve_stream_info(tr, force_refresh=True)

        self.assertEqual(res_fail["url"], "")
        self.assertIn("FFmpeg", res_fail["error"])
        download_search.clear_stream_cache()

        with (
            mock.patch("engine.download_search.shutil.which", return_value="/usr/bin/ffmpeg"),
            mock.patch("engine.download_search._requires_ffmpeg_remux", return_value=True),
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _VideoOnlyYDL),
            mock.patch("engine.download_search._load_cookie_jar", return_value=None),
            mock.patch("engine.download_search._direct_innertube_audio_url", return_value=None),
            mock.patch("engine.download_search._verify_stream_url", return_value=True),
            mock.patch("engine.download_search._remux_audio_only", return_value=""),
            self.assertLogs("engine.download_search", level="WARNING"),
        ):
            res_remux_failed = download_search.resolve_stream_info(tr, force_refresh=True)

        self.assertEqual(res_remux_failed["url"], "")
        self.assertIn("FFmpeg", res_remux_failed["error"])

        # En Windows/macOS sin FFmpeg (sin ventana emergente de GStreamer), itag 18 se reproduce directo.
        with (
            mock.patch("engine.download_search.shutil.which", return_value=None),
            mock.patch("engine.download_search.resolve_ffmpeg_path", return_value=None),
            mock.patch("engine.download_search._requires_ffmpeg_remux", return_value=False),
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _VideoOnlyYDL),
            mock.patch("engine.download_search._load_cookie_jar", return_value=None),
            mock.patch("engine.download_search._direct_innertube_audio_url", return_value=None),
            mock.patch("engine.download_search._verify_stream_url", return_value=True),
        ):
            res_win = download_search.resolve_stream_info(tr, force_refresh=True)

        self.assertEqual(res_win["url"], "https://cdn.example/only18.mp4")
        self.assertEqual(res_win["error"], "")
        download_search.clear_stream_cache()

    def test_check_external_dependencies_reports_ffmpeg_and_zstd(self) -> None:
        from engine import download_paths

        with (
            mock.patch.object(download_paths, "_ffmpeg_path_cache", False),
            mock.patch("engine.download_paths.shutil.which", side_effect=lambda name: None if name == "ffmpeg" else "/usr/bin/zstd"),
        ):
            deps = download_paths.check_external_dependencies()

        by_name = {d.name: d for d in deps}
        self.assertIn("FFmpeg", by_name)
        self.assertFalse(by_name["FFmpeg"].available)
        self.assertTrue(by_name["FFmpeg"].required)
        self.assertIn("zstd", by_name)
        self.assertTrue(by_name["zstd"].available)
        self.assertFalse(by_name["zstd"].required)

    def test_settings_store_fade_float_strings_and_unknown_format_warning(self) -> None:
        import json
        import tempfile
        from services import settings_store

        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_file),
                mock.patch.object(
                    settings_store,
                    "ensure_config_dir",
                    lambda: settings_file.parent.mkdir(parents=True, exist_ok=True),
                ),
                mock.patch.object(settings_store, "_CACHE", None),
            ):
                def store(values):
                    # En Windows dos archivos de igual tamaño pueden compartir
                    # mtime. Esta prueba aísla el parseo de la caché de disco.
                    settings_file.write_text(json.dumps(values), encoding="utf-8")
                    settings_store._CACHE = None

                store({"fade_seconds": "2.0"})
                self.assertEqual(settings_store.get_fade_seconds(), 2)

                store({"fade_seconds": "1.6"})
                self.assertEqual(settings_store.get_fade_seconds(), 2)

                store({"fade_seconds": "nan"})
                self.assertEqual(settings_store.get_fade_seconds(), 0)

                store({"fade_seconds": True})
                self.assertEqual(settings_store.get_fade_seconds(), 0)

                store({"download_format": "aac_invalid"})
                with self.assertLogs("services.settings_store", level="WARNING") as logs:
                    fmt = settings_store.get_download_format()
                self.assertEqual(fmt, "mp3")
                self.assertTrue(any("aac_invalid" in m for m in logs.output))

                with self.assertLogs("services.settings_store", level="WARNING") as logs_set:
                    settings_store.set_download_format("ogg_unknown")
                self.assertEqual(settings_store.get_download_format(), "mp3")
                self.assertTrue(any("ogg_unknown" in m for m in logs_set.output))

    def test_windows_dash_m4a_cache_is_remuxed_and_rejected_without_ffmpeg(self) -> None:
        import hashlib
        import tempfile
        from engine import download_search

        dash_payload = b"\x00\x00\x00\x18ftypdash\x00\x00\x00\x00iso6mp41" + b"\x00" * 64
        m4a_payload = b"\x00\x00\x00\x18ftypM4A \x00\x00\x00\x00M4A mp42" + b"\x00" * 64
        watch_url = "https://www.youtube.com/watch?v=L93-7vRfxNs"
        stream_url = "https://rr1---sn-test.googlevideo.com/videoplayback?itag=140"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dash_file = tmp_path / "sample_dash.m4a"
            m4a_file = tmp_path / "sample_m4a.m4a"
            dash_file.write_bytes(dash_payload)
            m4a_file.write_bytes(m4a_payload)

            self.assertTrue(download_search._is_dash_mp4_file(dash_file))
            self.assertFalse(download_search._is_dash_mp4_file(m4a_file))

            class _FakeResp:
                status_code = 200
                content = dash_payload

            class _FakeClient:
                def __init__(self, *args, **kwargs):
                    pass

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

                def get(self, url, headers=None):
                    return _FakeResp()

            ffmpeg_calls: list[list[str]] = []

            def _fake_ffmpeg_run(cmd, **kwargs):
                ffmpeg_calls.append(list(cmd))
                out_path = Path(cmd[-1])
                out_path.write_bytes(m4a_payload)
                return mock.Mock(returncode=0)

            # 1. Windows con FFmpeg: remuxea el .m4a DASH descargado a M4A estándar con +faststart.
            cache_dir = tmp_path / "cache_win"
            with (
                mock.patch("engine.download_search._stream_temp_dir", return_value=cache_dir),
                mock.patch("engine.download_search._needs_dash_remux", return_value=True),
                mock.patch("engine.download_search.httpx.Client", _FakeClient),
                mock.patch("engine.download_search.resolve_ffmpeg_path", return_value="C:/ffmpeg.exe"),
                mock.patch("engine.download_search.subprocess.run", side_effect=_fake_ffmpeg_run),
            ):
                cached = download_search._cache_audio_stream(watch_url, stream_url, "m4a")

            self.assertTrue(cached)
            self.assertFalse(download_search._is_dash_mp4_file(Path(cached)))
            self.assertEqual(len(ffmpeg_calls), 1)
            self.assertIn("-movflags", ffmpeg_calls[0])
            self.assertIn("+faststart", ffmpeg_calls[0])

            # 2. Windows con caché previa DASH en disco: la repara in-place en lugar de devolverla rota.
            digest = hashlib.sha1(watch_url.encode("utf-8")).hexdigest()[:16]
            stale_dst = cache_dir / f"{digest}.m4a"
            stale_dst.write_bytes(dash_payload)
            ffmpeg_calls.clear()
            with (
                mock.patch("engine.download_search._stream_temp_dir", return_value=cache_dir),
                mock.patch("engine.download_search._needs_dash_remux", return_value=True),
                mock.patch("engine.download_search.resolve_ffmpeg_path", return_value="C:/ffmpeg.exe"),
                mock.patch("engine.download_search.subprocess.run", side_effect=_fake_ffmpeg_run),
            ):
                repaired = download_search._cache_audio_stream(watch_url, stream_url, "m4a")

            self.assertEqual(Path(repaired), stale_dst)
            self.assertFalse(download_search._is_dash_mp4_file(stale_dst))
            self.assertEqual(len(ffmpeg_calls), 1)

            # 3. Windows sin FFmpeg: no entrega ni conserva un .m4a DASH roto.
            cache_no_ff = tmp_path / "cache_no_ff"
            with (
                mock.patch("engine.download_search._stream_temp_dir", return_value=cache_no_ff),
                mock.patch("engine.download_search._needs_dash_remux", return_value=True),
                mock.patch("engine.download_search.httpx.Client", _FakeClient),
                mock.patch("engine.download_search.resolve_ffmpeg_path", return_value=None),
                mock.patch("engine.download_search.shutil.which", return_value=None),
                mock.patch("engine.download_search.yt_dlp.YoutubeDL", side_effect=RuntimeError("no fallback")),
            ):
                rejected = download_search._cache_audio_stream(watch_url, stream_url, "m4a")

            self.assertEqual(rejected, "")
            self.assertFalse((cache_no_ff / f"{digest}.m4a").exists())

            # 4. Linux (_needs_dash_remux=False): no invoca FFmpeg para .m4a DASH.
            cache_linux = tmp_path / "cache_linux"
            ffmpeg_calls.clear()
            with (
                mock.patch("engine.download_search._stream_temp_dir", return_value=cache_linux),
                mock.patch("engine.download_search._needs_dash_remux", return_value=False),
                mock.patch("engine.download_search.httpx.Client", _FakeClient),
                mock.patch("engine.download_search.subprocess.run", side_effect=_fake_ffmpeg_run),
            ):
                linux_cached = download_search._cache_audio_stream(watch_url, stream_url, "m4a")

            self.assertTrue(linux_cached)
            self.assertTrue(download_search._is_dash_mp4_file(Path(linux_cached)))
            self.assertEqual(len(ffmpeg_calls), 0)


class DirectInnertubeTest(unittest.TestCase):
    def test_innertube_clients_include_ios_producer_fallback(self) -> None:
        names = [client[0] for client in download_search._INNERTUBE_CLIENTS]
        self.assertEqual(names[0], "VISIONOS")
        ios = next(client for client in download_search._INNERTUBE_CLIENTS
                   if client[0] == "IOS_PRODUCER")
        self.assertEqual(ios[2], "92")
        self.assertIn("com.google.ios.youtubeproducer", ios[4])

    def test_pick_prefers_higher_bitrate_opus_and_skips_ciphered(self) -> None:
        data = {"playabilityStatus": {"status": "OK"}, "streamingData": {"adaptiveFormats": [
            {"url": "https://cdn.example/hi.webm", "mimeType": 'audio/webm; codecs="opus"', "bitrate": 160000},
            {"url": "https://cdn.example/lo.m4a", "mimeType": 'audio/mp4; codecs="mp4a.40.2"', "bitrate": 128000},
            {"url": "https://cdn.example/ciphered.m4a", "mimeType": 'audio/mp4; codecs="mp4a.40.2"',
             "bitrate": 256000, "signatureCipher": "s=abc"},
        ]}}
        picked = download_search._pick_innertube_audio(data)
        self.assertIsNotNone(picked)
        self.assertEqual(picked["url"], "https://cdn.example/hi.webm")
        self.assertEqual(picked["ext"], "webm")
        self.assertEqual(picked["acodec"], "opus")

    def test_resolve_tries_direct_innertube_before_ytdlp(self) -> None:
        class _ExplodingYDL:
            def __init__(self, opts):
                raise AssertionError("yt-dlp no debía invocarse")

        track = Track(id="t", name="Song", artist="Band", album="", duration="",
                      img_url="", platform="Spotify", duration_ms=200000)
        direct = {
            "url": "https://cdn.example/direct.m4a", "ext": "m4a", "acodec": "mp4a.40.2",
            "abr": 128, "title": "Song", "author": "Band", "duration_s": 200,
        }
        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=direct),
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _ExplodingYDL),
        ):
            payload, err, hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=abc12345678", track,
                is_direct=True, timeout_s=10, jar=None,
            )
        self.assertIsNotNone(payload)
        self.assertEqual(payload["url"], "https://cdn.example/direct.m4a")
        self.assertFalse(hard)

    def test_windows_caches_and_remuxes_direct_innertube_youtube_m4a(self) -> None:
        class _ExplodingYDL:
            def __init__(self, opts):
                raise AssertionError("yt-dlp no debía invocarse cuando Innertube + caché remuxean bien")

        track = Track(id="t", name="Tempest", artist="Deftones", album="", duration="",
                      img_url="", platform="Apple Music", duration_ms=365000)
        direct = {
            "url": "https://rr1---sn-abc.googlevideo.com/videoplayback?itag=140",
            "ext": "m4a",
            "acodec": "mp4a.40.2",
            "abr": 128,
            "title": "Tempest",
            "author": "Deftones",
            "duration_s": 365,
        }
        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=direct),
            mock.patch.object(download_search, "_needs_dash_remux", return_value=True),
            mock.patch.object(download_search, "resolve_ffmpeg_path", return_value="C:/bin/ffmpeg.exe"),
            mock.patch.object(download_search, "_cache_audio_stream", return_value="C:/tmp/remuxed.m4a") as cache_mock,
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _ExplodingYDL),
        ):
            payload, err, hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=_wwVwldpXkk", track,
                is_direct=True, timeout_s=10, jar=None,
            )
        self.assertIsNotNone(payload)
        self.assertEqual(payload["url"], "C:/tmp/remuxed.m4a")
        self.assertEqual(payload["ext"], "m4a")
        self.assertEqual(err, "")
        self.assertFalse(hard)
        cache_mock.assert_called_once()

    def test_windows_rejects_raw_direct_innertube_m4a_when_ffmpeg_missing_or_cache_fails(self) -> None:
        track = Track(id="t", name="Tempest", artist="Deftones", album="", duration="",
                      img_url="", platform="Apple Music", duration_ms=365000)
        direct = {
            "url": "https://rr1---sn-abc.googlevideo.com/videoplayback?itag=140",
            "ext": "m4a",
            "acodec": "mp4a.40.2",
            "abr": 128,
            "title": "Tempest",
            "author": "Deftones",
            "duration_s": 365,
        }
        # Sin FFmpeg en Windows: no devuelve la URL DASH cruda ni intenta descargarla en vano.
        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=direct),
            mock.patch.object(download_search, "_needs_dash_remux", return_value=True),
            mock.patch.object(download_search, "resolve_ffmpeg_path", return_value=None),
            mock.patch("engine.download_search.shutil.which", return_value=None),
            mock.patch.object(download_search, "_cache_audio_stream") as cache_mock,
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", side_effect=RuntimeError("yt-dlp fail")),
        ):
            payload, err, hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=_wwVwldpXkk", track,
                is_direct=True, timeout_s=10, jar=None,
            )
        self.assertIsNone(payload)
        self.assertEqual(err, "player.bar.stream_ffmpeg_windows")
        self.assertFalse(hard)
        cache_mock.assert_not_called()

        # Con FFmpeg pero fallo al cachear/remuxear: tampoco entrega la URL DASH cruda.
        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=direct),
            mock.patch.object(download_search, "_needs_dash_remux", return_value=True),
            mock.patch.object(download_search, "resolve_ffmpeg_path", return_value="C:/bin/ffmpeg.exe"),
            mock.patch.object(download_search, "_cache_audio_stream", return_value="") as cache_mock,
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", side_effect=RuntimeError("yt-dlp fail")),
        ):
            payload, err, hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=_wwVwldpXkk", track,
                is_direct=True, timeout_s=10, jar=None,
            )
        self.assertIsNone(payload)
        self.assertFalse(hard)
        cache_mock.assert_called_once()

    def test_non_windows_keeps_direct_innertube_youtube_m4a_url(self) -> None:
        class _ExplodingYDL:
            def __init__(self, opts):
                raise AssertionError("yt-dlp no debía invocarse")

        track = Track(id="t", name="Tempest", artist="Deftones", album="", duration="",
                      img_url="", platform="Apple Music", duration_ms=365000)
        direct = {
            "url": "https://rr1---sn-abc.googlevideo.com/videoplayback?itag=140",
            "ext": "m4a",
            "acodec": "mp4a.40.2",
            "abr": 128,
            "title": "Tempest",
            "author": "Deftones",
            "duration_s": 365,
        }
        with (
            mock.patch.object(download_search, "_direct_innertube_audio_url", return_value=direct),
            mock.patch.object(download_search, "_needs_dash_remux", return_value=False),
            mock.patch.object(download_search, "_cache_audio_stream") as cache_mock,
            mock.patch("engine.download_search.yt_dlp.YoutubeDL", _ExplodingYDL),
        ):
            payload, err, hard = download_search._resolve_watch_url(
                "https://www.youtube.com/watch?v=_wwVwldpXkk", track,
                is_direct=True, timeout_s=10, jar=None,
            )
        self.assertIsNotNone(payload)
        self.assertEqual(payload["url"], direct["url"])
        self.assertEqual(err, "")
        self.assertFalse(hard)
        cache_mock.assert_not_called()


class StreamStrategyOrderTest(unittest.TestCase):
    def tearDown(self) -> None:
        with download_search._STREAM_CACHE_LOCK:
            download_search._STREAM_STRATEGY_WINNER.clear()

    def test_winner_goes_first_within_its_context_only(self) -> None:
        with download_search._STREAM_CACHE_LOCK:
            download_search._STREAM_STRATEGY_WINNER.clear()
        download_search._remember_stream_strategy(None, 1)
        ordered = download_search._ordered_stream_strategies(None)
        self.assertEqual(ordered[0][0], 1)
        self.assertEqual([i for i, _, _ in ordered], [1, 0])
        # El contexto con cookies no hereda la ganadora anónima.
        jar = object()
        ordered_cookies = download_search._ordered_stream_strategies(jar)
        self.assertEqual(ordered_cookies[0][0], 0)
        download_search._remember_stream_strategy(jar, 3)
        ordered_cookies = download_search._ordered_stream_strategies(jar)
        self.assertEqual([i for i, _, _ in ordered_cookies], [3, 0, 1, 2])

    def test_ytdlp_calls_use_quiet_logger(self) -> None:
        from engine import download_cookies

        opts = downloader.build_audio_opts(out_stem=str(Path("track")), audio_format="m4a", cookies=False)
        self.assertIs(opts.get("logger"), download_cookies.YDL_QUIET_LOGGER)
        captured: list[dict] = []

        class FakeYDL:
            def __init__(self, opts):
                captured.append(opts)

            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def extract_info(self, *_args, **_kwargs):
                raise RuntimeError("stop")

        with mock.patch("engine.download_search.yt_dlp.YoutubeDL", FakeYDL):
            download_search._search_ytdlp_query("query", 5)
        self.assertTrue(captured)
        self.assertTrue(all(o.get("logger") is download_cookies.YDL_QUIET_LOGGER for o in captured))


class ReviewCandidateCoverTest(unittest.TestCase):
    def test_manual_pick_carries_a_cover(self) -> None:
        import asyncio
        from types import SimpleNamespace
        from ui.player import bar_playback
        from ui.player.player_bar import PlayerBar

        song = {"id": "a", "title": "X", "duration": 200, "is_ytmusic_song": True,
                "thumbnails": [{"url": "https://yt3.googleusercontent.com/z=w60-h60-l90-rj", "width": 60},
                               {"url": "https://yt3.googleusercontent.com/z=w120-h120-l90-rj", "width": 120}]}
        with (
            mock.patch.object(download_search, "_search_ytmusic_songs", return_value=[song]),
            mock.patch.object(download_search, "_search_ytdlp_query", return_value=([], "")),
        ):
            entry = download_search.search_playback_candidates("x")[0]
        picked = PlayerBar._track_from_review_candidate(entry)
        self.assertEqual(picked.img_url, "https://yt3.googleusercontent.com/z=w544-h544-l90-rj")

        def review(original_cover: str) -> str:
            original = Track(id="o", name="X", artist="Y", album="Z", duration="",
                             img_url=original_cover, platform="Spotify")
            page = SimpleNamespace(run_task=None)
            bar = SimpleNamespace(_page_ref=page, _track_from_review_candidate=None,
                                  _spawn_ui_task=lambda coro: coro.close())

            class _Panel:
                def __init__(self, *_a, on_select, **_k):
                    asyncio.get_running_loop().call_soon(on_select, SimpleNamespace(track=picked))

                async def run_search(self):
                    pass

                def close(self):
                    pass

            with (
                mock.patch("ui.dialogs.recovery_panel.AlternativeSearchPanel", _Panel),
                mock.patch("ui.components.widgets.app_dialog", return_value=SimpleNamespace()),
                mock.patch("ui.components.widgets.show_dialog"),
                mock.patch("ui.components.widgets.close_dialog"),
            ):
                return asyncio.run(bar_playback._open_playback_review(bar, original)).img_url

        self.assertEqual(review("https://album/cover.jpg"), "https://album/cover.jpg")
        self.assertEqual(review(""), picked.img_url)



if __name__ == "__main__":
    unittest.main()
