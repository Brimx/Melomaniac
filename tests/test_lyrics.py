"""Tests unitarios offline para backend de letras (services/lyrics, audio_metadata, downloader)."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from engine.audio_metadata import read_lyrics, write_lyrics
from engine.downloader import _apply_lyrics
from services import lyrics as lyrics_svc
from services.lyrics import (
    LyricLine,
    LyricWord,
    LyricsResult,
    active_line_index,
    fetch_lyrics,
    get_lyrics,
    load_local_lyrics,
    parse_lrc,
    reset_rate_limit,
    save_lrc_file,
    serialize_lrc,
)

try:
    from mutagen.id3 import ID3
    HAS_MUTAGEN = True
except ImportError:  # pragma: no cover
    HAS_MUTAGEN = False


class TestLrcParserAndSerializer(unittest.TestCase):
    def test_parse_lrc_formats_and_multiple_timestamps(self) -> None:
        raw = (
            "[ar:Daft Punk]\n"
            "[ti:Around the World]\n"
            "[00:20.50][00:05.100]Around the world\n"
            "[01:02]Second line\n"
            "[00:10.5]Half second\n"
        )
        lines = parse_lrc(raw)
        self.assertEqual(
            lines,
            [
                LyricLine(5100, "Around the world"),
                LyricLine(10500, "Half second"),
                LyricLine(20500, "Around the world"),
                LyricLine(62000, "Second line"),
            ],
        )

    def test_serialize_lrc_roundtrip(self) -> None:
        lines = [LyricLine(12340, "Line A"), LyricLine(65000, "Line B")]
        text = serialize_lrc(lines, title="Song", artist="Band", album="LP", duration_ms=180000)
        self.assertIn("[ti:Song]", text)
        self.assertIn("[ar:Band]", text)
        self.assertIn("[length:03:00]", text)
        self.assertEqual(parse_lrc(text), [LyricLine(12340, "Line A"), LyricLine(65000, "Line B")])

    def test_active_line_index(self) -> None:
        lines = [LyricLine(1000, "A"), LyricLine(5000, "B"), LyricLine(9000, "C")]
        self.assertEqual(active_line_index([], 1000), -1)
        self.assertEqual(active_line_index(lines, 500), -1)
        self.assertEqual(active_line_index(lines, 1000), 0)
        self.assertEqual(active_line_index(lines, 4999), 0)
        self.assertEqual(active_line_index(lines, 5000), 1)
        self.assertEqual(active_line_index(lines, 99999), 2)


class TestLocalAndEmbeddedLyrics(unittest.TestCase):
    def test_sidecar_lrc_and_priority_over_embedded(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "track.mp3"
            audio.write_bytes(b"")
            if HAS_MUTAGEN:
                ID3().save(str(audio))
                write_lyrics(str(audio), plain_text="Embedded plain")

            res_embed = load_local_lyrics(audio)
            if HAS_MUTAGEN:
                self.assertIsNotNone(res_embed)
                self.assertEqual(res_embed.source, "embedded")
                self.assertEqual(res_embed.plain_text, "Embedded plain")

            saved = save_lrc_file(
                audio,
                LyricsResult(lines=[LyricLine(2000, "Sidecar line")], synced=True),
            )
            self.assertIsNotNone(saved)
            res_lrc = load_local_lyrics(audio)
            self.assertIsNotNone(res_lrc)
            self.assertEqual(res_lrc.source, "local_lrc")
            self.assertTrue(res_lrc.synced)
            self.assertEqual(res_lrc.lines, [LyricLine(2000, "Sidecar line")])

    @unittest.skipUnless(HAS_MUTAGEN, "mutagen requerido")
    def test_id3_uslt_and_sylt_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "song.mp3"
            ID3().save(str(mp3))
            ok = write_lyrics(
                str(mp3),
                plain_text="Hello\nWorld",
                synced_lines=[(1500, "Hello"), (3200, "World")],
            )
            self.assertTrue(ok)
            raw = read_lyrics(str(mp3))
            self.assertEqual(raw["synced"], [(1500, "Hello"), (3200, "World")])
            self.assertEqual(raw["plain"], "Hello\nWorld")

            loaded = load_local_lyrics(mp3)
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded.source, "embedded")
            self.assertTrue(loaded.synced)
            self.assertEqual(loaded.lines, [LyricLine(1500, "Hello"), LyricLine(3200, "World")])

    def test_vorbis_flac_lyrics_tags_with_mocked_mutagen(self) -> None:
        class FakeVorbisAudio:
            def __init__(self) -> None:
                self.tags: dict[str, list[str]] = {}
                self.saved = False

            def save(self) -> None:
                self.saved = True

        fake = FakeVorbisAudio()
        with tempfile.TemporaryDirectory() as tmp:
            flac = Path(tmp) / "song.flac"
            flac.write_bytes(b"fLaC")
            with patch("mutagen.File", return_value=fake):
                ok = write_lyrics(
                    str(flac),
                    plain_text="Plain text",
                    lrc_text="[00:01.00]Synced line\n",
                )
                self.assertTrue(ok)
                self.assertTrue(fake.saved)
                self.assertEqual(fake.tags["LYRICS"], ["[00:01.00]Synced line\n"])
                self.assertEqual(fake.tags["UNSYNCEDLYRICS"], ["Plain text"])

                read_back = read_lyrics(str(flac))
                self.assertEqual(read_back["lrc"], "[00:01.00]Synced line")
                self.assertEqual(read_back["plain"], "Plain text")

    @unittest.skipUnless(HAS_MUTAGEN, "mutagen requerido")
    def test_id3_lang_xxx_plain_fallback_and_clear(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "song.mp3"
            ID3().save(str(mp3))
            ok = write_lyrics(
                str(mp3),
                plain_text="",
                synced_lines=[(1000, "Primera"), (2500, "Segunda")],
            )
            self.assertTrue(ok)
            tags = ID3(str(mp3))
            uslt = tags.getall("USLT")
            sylt = tags.getall("SYLT")
            self.assertEqual(len(uslt), 1)
            self.assertEqual(len(sylt), 1)
            self.assertEqual(uslt[0].lang, "XXX")
            self.assertEqual(sylt[0].lang, "XXX")
            self.assertEqual(uslt[0].text, "Primera\nSegunda")

            cleared = write_lyrics(str(mp3), clear=True)
            self.assertTrue(cleared)
            tags_after = ID3(str(mp3))
            self.assertEqual(tags_after.getall("USLT"), [])
            self.assertEqual(tags_after.getall("SYLT"), [])

    @unittest.skipUnless(HAS_MUTAGEN, "mutagen requerido")
    def test_mp4_lyrics_mode_lrc_plain_and_clear(self) -> None:
        from mutagen.mp4 import MP4

        class FakeMP4(MP4):
            def __init__(self) -> None:
                self.tags: dict[str, list[str]] = {}
                self.saved = False

            def save(self) -> None:
                self.saved = True

        fake = FakeMP4()
        with tempfile.TemporaryDirectory() as tmp:
            m4a = Path(tmp) / "song.m4a"
            m4a.write_bytes(b"ftypM4A ")
            with patch("mutagen.File", return_value=fake):
                ok_lrc = write_lyrics(
                    str(m4a),
                    plain_text="Linea 1",
                    lrc_text="[00:01.00]Linea 1\n",
                    mp4_lyrics_mode="lrc",
                )
                self.assertTrue(ok_lrc)
                self.assertEqual(fake.tags["©lyr"], ["[00:01.00]Linea 1\n"])

                ok_plain = write_lyrics(
                    str(m4a),
                    plain_text="Linea 1",
                    lrc_text="[00:01.00]Linea 1\n",
                    mp4_lyrics_mode="plain",
                )
                self.assertTrue(ok_plain)
                self.assertEqual(fake.tags["©lyr"], ["Linea 1"])

                ok_clear = write_lyrics(str(m4a), clear=True)
                self.assertTrue(ok_clear)
                self.assertNotIn("©lyr", fake.tags)

    def test_vorbis_flac_clear_lyrics(self) -> None:
        class FakeVorbisAudio:
            def __init__(self) -> None:
                self.tags: dict[str, list[str]] = {
                    "LYRICS": ["[00:01.00]A"],
                    "UNSYNCEDLYRICS": ["A"],
                    "TITLE": ["Keep"],
                }
                self.saved = False

            def save(self) -> None:
                self.saved = True

        fake = FakeVorbisAudio()
        with tempfile.TemporaryDirectory() as tmp:
            flac = Path(tmp) / "song.flac"
            flac.write_bytes(b"fLaC")
            with patch("mutagen.File", return_value=fake):
                self.assertTrue(write_lyrics(str(flac), clear=True))
                self.assertTrue(fake.saved)
                self.assertNotIn("LYRICS", fake.tags)
                self.assertNotIn("UNSYNCEDLYRICS", fake.tags)
                self.assertEqual(fake.tags["TITLE"], ["Keep"])


class TestLrclibFetchAndCache(unittest.TestCase):
    def setUp(self) -> None:
        reset_rate_limit()

    def tearDown(self) -> None:
        reset_rate_limit()

    def test_fetch_caches_and_reuses_disk_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            resp = MagicMock()
            resp.status_code = 200
            resp.json.return_value = {
                "syncedLyrics": "[00:04.00]First\n[00:08.50]Second",
                "plainLyrics": "First\nSecond",
                "instrumental": False,
            }
            track = SimpleNamespace(name="Song", artist="Artist", album="Album", duration_ms=120000)

            with patch("services.lyrics.requests.get", return_value=resp) as mock_get:
                res1 = fetch_lyrics(track)
                self.assertIsNotNone(res1)
                self.assertEqual(res1.source, "lrclib")
                self.assertTrue(res1.synced)
                self.assertEqual(len(res1.lines), 2)
                self.assertEqual(mock_get.call_count, 1)

                res2 = fetch_lyrics(track)
                self.assertIsNotNone(res2)
                self.assertEqual(res2.source, "cache")
                self.assertEqual(res2.lines, res1.lines)
                self.assertEqual(mock_get.call_count, 1)

    def test_fetch_respects_retry_after_header(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            resp_429 = MagicMock()
            resp_429.status_code = 429
            resp_429.headers = {"Retry-After": "30"}

            with patch("services.lyrics.requests.get", return_value=resp_429) as mock_get, \
                 patch("services.lyrics.time.monotonic", side_effect=[100.0, 100.0, 110.0, 131.0, 131.0]):
                self.assertIsNone(fetch_lyrics(title="A", artist="B"))
                # Dentro de la ventana Retry-After de LRCLIB: solo intenta el
                # respaldo NetEase (proveedor independiente), que también da 429.
                self.assertIsNone(fetch_lyrics(title="C", artist="D"))
                self.assertEqual(mock_get.call_count, 2)
                # Pasados 30s vuelve a intentar LRCLIB
                self.assertIsNone(fetch_lyrics(title="C", artist="D"))
                self.assertEqual(mock_get.call_count, 3)

    def test_fetch_handles_404_and_network_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            resp_404 = MagicMock()
            resp_404.status_code = 404

            def _dispatch(url, **_kw):
                if "music.163.com" in str(url):
                    return _fake_resp(200, {"result": {"songs": []}})
                return resp_404

            with patch("services.lyrics.requests.get", side_effect=_dispatch) as mock_get:
                self.assertIsNone(fetch_lyrics(title="Missing", artist="Artist"))
                # Negative cache (404 LRCLIB + NetEase sin candidatas) evita
                # repetir la cadena: get + 2 búsquedas de respaldo + 1 NetEase.
                self.assertIsNone(fetch_lyrics(title="Missing", artist="Artist"))
                self.assertEqual(mock_get.call_count, 4)

            with patch("services.lyrics.requests.get", side_effect=requests.Timeout("timeout")):
                self.assertIsNone(fetch_lyrics(title="NetErr", artist="Artist", use_cache=False))

    def test_404_with_album_retries_without_album(self) -> None:
        # Caso real: album_name de Apple («Alright - Single») no existe en
        # LRCLIB y /api/get da 404, pero sin album_name hay letra sincronizada.
        class _Resp:
            def __init__(self, status_code: int, payload: object = None) -> None:
                self.status_code = status_code
                self._payload = payload or {}
                self.headers: dict[str, str] = {}

            def json(self) -> object:
                return self._payload

        def _fake_get(url: str, params=None, **_kwargs):
            if url == lyrics_svc.LRCLIB_GET_URL and (params or {}).get("album_name"):
                return _Resp(404)
            return _Resp(200, {
                "syncedLyrics": "[00:04.00]We gon' be alright",
                "plainLyrics": "We gon' be alright",
                "instrumental": False,
                "duration": 194,
            })

        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            with patch("services.lyrics.requests.get", side_effect=_fake_get):
                res = fetch_lyrics(
                    title="Alright",
                    artist="Kendrick Lamar",
                    album="Alright - Single",
                    duration_ms=194_000,
                    use_cache=False,
                )
        self.assertIsNotNone(res)
        assert res is not None
        self.assertTrue(res.synced)
        self.assertIn("be alright", res.plain_text)

    def test_404_falls_back_to_search_with_lyrics(self) -> None:
        class _Resp:
            def __init__(self, status_code: int, payload: object = None) -> None:
                self.status_code = status_code
                self._payload = payload or {}
                self.headers: dict[str, str] = {}

            def json(self) -> object:
                return self._payload

        def _fake_get(url: str, **_kwargs):
            if url == lyrics_svc.LRCLIB_GET_URL:
                return _Resp(404)
            return _Resp(200, [{
                "trackName": "Alright",
                "artistName": "Kendrick Lamar",
                "duration": 194,
                "instrumental": False,
                "syncedLyrics": "[00:04.00]We gon' be alright",
                "plainLyrics": "We gon' be alright",
            }])

        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            with patch("services.lyrics.requests.get", side_effect=_fake_get):
                res = fetch_lyrics(
                    title="Alright",
                    artist="Kendrick Lamar",
                    album="Alright - Single",
                    duration_ms=194_000,
                    use_cache=False,
                )
        self.assertIsNotNone(res)
        assert res is not None
        self.assertTrue(res.synced)

    def test_404_fallback_network_error_does_not_negative_cache(self) -> None:
        class _Resp:
            status_code = 404
            headers: dict[str, str] = {}

            def json(self) -> object:
                return {}

        def _fake_get(url: str, **_kwargs):
            if url == lyrics_svc.LRCLIB_GET_URL:
                return _Resp()
            raise requests.Timeout("timeout")

        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            with patch("services.lyrics.requests.get", side_effect=_fake_get) as mock_get:
                kwargs = dict(
                    title="Alright",
                    artist="Kendrick Lamar",
                    album="Alright - Single",
                    duration_ms=194_000,
                )
                self.assertIsNone(fetch_lyrics(**kwargs))
                calls_first = mock_get.call_count
                # Sin caché negativa: la segunda llamada vuelve a la red.
                self.assertIsNone(fetch_lyrics(**kwargs))
                self.assertGreater(mock_get.call_count, calls_first)

    def test_get_lyrics_offline_and_allow_network_false(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            with patch("services.lyrics.requests.get") as mock_get:
                self.assertIsNone(get_lyrics(title="Song", artist="Artist", allow_network=False))
                mock_get.assert_not_called()

    def test_false_instrumental_falls_back_to_lrclib_search(self) -> None:
        class _Resp:
            def __init__(self, status_code: int, payload: object) -> None:
                self.status_code = status_code
                self._payload = payload
                self.headers: dict[str, str] = {}

            def json(self) -> object:
                return self._payload

        def _fake_get(url: str, **_kwargs):
            if url == lyrics_svc.LRCLIB_GET_URL:
                return _Resp(200, {"instrumental": True, "syncedLyrics": "", "plainLyrics": ""})
            return _Resp(
                200,
                [
                    {
                        "trackName": "Level",
                        "artistName": "Canserbero & Apache",
                        "duration": 210,
                        "instrumental": False,
                        "syncedLyrics": "[00:05.00]Subiendo el nivel",
                        "plainLyrics": "Subiendo el nivel",
                    }
                ],
            )

        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            with patch("services.lyrics.requests.get", side_effect=_fake_get):
                res = fetch_lyrics(
                    title="Level",
                    artist="Canserbero, Apache",
                    duration_ms=210_000,
                    use_cache=False,
                )
        self.assertIsNotNone(res)
        assert res is not None
        self.assertFalse(res.instrumental)
        self.assertTrue(res.synced)
        self.assertIn("Subiendo el nivel", res.plain_text)


_LYRICSFILE = """version: '1.0'
metadata:
  title: Prueba
lines:
- text: Uno dos
  start_ms: 4520
  end_ms: 7800
  words:
  - text: 'Uno '
    start_ms: 4520
  - text: dos
    start_ms: 5131
    end_ms: 5400
- text: Otra
  start_ms: 7800
  words: []
plain: |-
  Uno dos
"""


def _word_resp(payload=None, status=200):
    return MagicMock(status_code=status, headers={}, json=lambda: payload)


def _word_item(duration=120, **extra):
    return {
        "trackName": "Song", "duration": duration, "hasWordSync": True,
        "syncedLyrics": "[00:04.52]Uno dos\n[00:07.80]Otra",
        "plainLyrics": "Uno dos\nOtra", "lyricsfile": _LYRICSFILE, **extra,
    }


_PHRASE = {"syncedLyrics": "[00:04.52]Uno dos", "plainLyrics": "Uno dos", "duration": 120}
_KW = dict(title="Song", artist="Artist", duration_ms=120_000)


class TestWordParsers(unittest.TestCase):
    def test_lyricsfile_reads_words_and_empty_list(self) -> None:
        first, second = lyrics_svc._parse_lyricsfile(_LYRICSFILE)
        self.assertEqual((first.time_ms, first.text), (4520, "Uno dos"))
        self.assertEqual(first.words, (LyricWord(4520, "Uno "), LyricWord(5131, "dos")))
        self.assertEqual(second, LyricLine(7800, "Otra"))

    def test_lyricsfile_quotes_continuation_indent_and_key_order(self) -> None:
        raw = (
            "lines:\n"
            "  - words:\n"
            "      - start_ms: 10\n"
            "        text: 'it''s '\n"
            '      - text: "a\\tb"\n'
            "        start_ms: 20\n"
            "    text: 'it''s\n"
            "      a\\tb'\n"
            "    start_ms: 10\n"
        )
        # La comilla simple no escapa: el texto de línea no coincide y queda sin palabras.
        self.assertEqual(lyrics_svc._parse_lyricsfile(raw)[0].words, ())
        fixed = raw.replace("    text: 'it''s\n      a\\tb'\n", '    text: "it\'s\n      a\\tb"\n')
        line = lyrics_svc._parse_lyricsfile(fixed)[0]
        self.assertEqual([w.text for w in line.words], ["it's ", "a\tb"])

    def test_lyricsfile_garbage_never_raises(self) -> None:
        for raw in (None, "", "lines:\n- ???\n", "lines:\n- text: 'abierta\n", "\x00\n: :"):
            self.assertEqual(lyrics_svc._parse_lyricsfile(raw), [])
        broken = _LYRICSFILE.replace("start_ms: 5131", "start_ms: nunca")
        self.assertEqual(lyrics_svc._parse_lyricsfile(broken)[0].words, ())

    def test_yrc_ignores_credits(self) -> None:
        raw = '{"t":0,"c":[]}\n[1000,900](1000,400,0)Uno (1400,500,0)(dos)\n'
        self.assertEqual(
            lyrics_svc._parse_yrc(raw),
            [LyricLine(1000, "Uno (dos)", (LyricWord(1000, "Uno "), LyricWord(1400, "(dos)")))],
        )

    def test_incomplete_worded_file_does_not_cut_lyrics(self) -> None:
        lines = [LyricLine(i * 1000, f"verso numero {i}") for i in range(10)]
        word = lyrics_svc.LyricWord(0, "verso numero 0")
        worded = [LyricLine(0, "verso numero 0", (word,))]
        result = lyrics_svc._adopt_worded(lines, worded)
        self.assertEqual([line.text for line in result], [line.text for line in lines])
        self.assertTrue(result[0].words)

    def test_provider_lines_are_adopted_and_keep_pause(self) -> None:
        def _line(ms: int, text: str) -> LyricLine:
            words = tuple(LyricWord(ms + i * 100, w + " ") for i, w in enumerate(text.split()))
            return LyricLine(ms, text, words)

        worded = [_line(1000, "uno dos tres"), _line(9000, "cuatro")]
        lrc = [LyricLine(1000, "uno"), LyricLine(1050, ""), LyricLine(1100, "dos tres"),
               LyricLine(5000, ""), LyricLine(9000, "cuatro")]
        self.assertEqual(
            lyrics_svc._adopt_worded(lrc, worded), [worded[0], LyricLine(5000, ""), worded[1]]
        )

    def test_local_lines_with_other_cut_get_words(self) -> None:
        worded = [LyricLine(1000, "Uno dos tres cuatro", (
            LyricWord(1000, "Uno "), LyricWord(1500, "dos "),
            LyricWord(2000, "tres "), LyricWord(2500, "cuatro"),
        ))]
        local = [LyricLine(1100, "UNO, dos"), LyricLine(2100, "tres - cuatro"), LyricLine(9000, "uno dos")]
        first, second, far = lyrics_svc._align_words(local, worded)
        self.assertEqual(first.words, (LyricWord(1000, "UNO, "), LyricWord(1500, "dos ")))
        self.assertEqual([w.time_ms for w in second.words], [2000, 2500, 2500])
        self.assertEqual((second.time_ms, second.text, far.words), (2100, "tres - cuatro", ()))

    def test_short_key_does_not_match_inside_a_word(self) -> None:
        worded = [LyricLine(1000, "Johnny", (LyricWord(1000, "J"), LyricWord(1100, "oh"), LyricWord(1200, "nny")))]
        self.assertEqual(lyrics_svc._align_words([LyricLine(1000, "oh")], worded)[0].words, ())

    def test_cache_roundtrip_with_repeated_lines(self) -> None:
        lines = [
            LyricLine(ms, "Eco", (LyricWord(ms, "Eco"),)) for ms in (1005, 1007, 2000)
        ]
        with tempfile.TemporaryDirectory() as tmp, patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
            lyrics_svc._write_result("k", LyricsResult(lines=lines, plain_text="Eco", synced=True))
            self.assertEqual(lyrics_svc._read_cache("k")[1].lines, lines)


class TestWordFetch(unittest.TestCase):
    def setUp(self) -> None:
        reset_rate_limit()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(reset_rate_limit)
        self.dir = Path(tmp.name)
        patcher = patch.object(lyrics_svc, "CACHE_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _get(self, search, get=None):
        def _dispatch(url, **_kw):
            if "music.163.com" in url:
                return _word_resp({"result": {"songs": []}})
            if url == lyrics_svc.LRCLIB_SEARCH_URL:
                if isinstance(search, Exception):
                    raise search
                return _word_resp(search)
            return _word_resp(get or _PHRASE)

        return patch("services.lyrics.requests.get", side_effect=_dispatch)

    def test_upgrade_by_search_and_cache_roundtrip(self) -> None:
        with self._get([_word_item(121)]) as mock_get:
            res = fetch_lyrics(**_KW, want_words=True)
            self.assertEqual(mock_get.call_count, 2)
            cached = fetch_lyrics(**_KW, want_words=True)
            self.assertEqual(mock_get.call_count, 2)
        self.assertEqual(len(res.lines[0].words), 2)
        self.assertEqual(cached.source, "cache")
        self.assertEqual(cached.lines, res.lines)
        self.assertTrue(cached.words_checked)

    def test_upgrade_rejects_far_duration(self) -> None:
        with self._get([_word_item(123)]):
            res = fetch_lyrics(**_KW, want_words=True)
        self.assertEqual(res.lines, [LyricLine(4520, "Uno dos")])
        self.assertTrue(res.words_checked)

    def test_upgrade_failure_keeps_lyrics(self) -> None:
        with self._get(requests.Timeout("t")):
            res = fetch_lyrics(**_KW, want_words=True, raise_on_error=True)
        self.assertEqual(res.lines, [LyricLine(4520, "Uno dos")])
        self.assertFalse(res.words_checked)
        self.assertEqual(lyrics_svc.get_last_error(), "")

    def test_without_want_words_no_extra_requests_but_free_words_cached(self) -> None:
        with self._get([], get=_word_item()) as mock_get:
            fetch_lyrics(**_KW)
            self.assertEqual(mock_get.call_count, 1)
            self.assertTrue(fetch_lyrics(**_KW).lines[0].words)
        with self._get([_word_item()]) as mock_get:
            fetch_lyrics(title="Other", artist="Artist", duration_ms=120_000)
            self.assertEqual(mock_get.call_count, 1)

    def test_old_entry_revalidates_and_falls_back_to_cache(self) -> None:
        with self._get([]):
            fetch_lyrics(**_KW)
        with patch("services.lyrics.requests.get", side_effect=requests.Timeout("t")) as mock_get:
            res = fetch_lyrics(**_KW, want_words=True, raise_on_error=True)
            self.assertTrue(mock_get.called)
        self.assertEqual((res.source, res.lines), ("cache", [LyricLine(4520, "Uno dos")]))
        self.assertEqual(lyrics_svc.get_last_error(), "")
        with self._get([_word_item()]):
            self.assertTrue(fetch_lyrics(**_KW, want_words=True).lines[0].words)

    def test_local_lyrics_take_only_words(self) -> None:
        audio = self.dir / "a.mp3"
        audio.with_suffix(".lrc").write_text("[00:04.60]UNO DOS\n", encoding="utf-8")
        with self._get([], get=_word_item()) as mock_get:
            plain = get_lyrics(audio_path=audio, **_KW)
            self.assertEqual(mock_get.call_count, 0)
            res = get_lyrics(audio_path=audio, **_KW, want_words=True)
        self.assertEqual(plain.lines, [LyricLine(4600, "UNO DOS")])
        self.assertEqual((res.source, res.lines[0].time_ms, res.lines[0].text), ("local_lrc", 4600, "UNO DOS"))
        self.assertEqual(len(res.lines[0].words), 2)


class TestDownloaderOptInLyrics(unittest.TestCase):
    @unittest.skipUnless(HAS_MUTAGEN, "mutagen requerido")
    def test_apply_lyrics_saves_lrc_and_embeds_tags(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "Artist - Song.mp3"
            ID3().save(str(mp3))
            lyrics = LyricsResult(
                lines=[LyricLine(1000, "Line one")],
                plain_text="Line one",
                synced=True,
            )
            _apply_lyrics(
                SimpleNamespace(name="Song", artist="Artist"),
                mp3,
                lambda _t: lyrics,
                save_lrc=True,
                embed_lyrics=True,
            )
            lrc = mp3.with_suffix(".lrc")
            self.assertTrue(lrc.is_file())
            self.assertIn("[00:01.00]Line one", lrc.read_text(encoding="utf-8"))
            self.assertEqual(read_lyrics(str(mp3))["synced"], [(1000, "Line one")])

    def test_apply_lyrics_never_raises_on_missing_or_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "song.mp3"
            mp3.write_bytes(b"")
            _apply_lyrics(None, mp3, lambda _t: None, save_lrc=True, embed_lyrics=True)
            _apply_lyrics(
                None,
                mp3,
                lambda _t: (_ for _ in ()).throw(RuntimeError("boom")),
                save_lrc=True,
                embed_lyrics=True,
            )
            self.assertFalse(mp3.with_suffix(".lrc").exists())

    def test_apply_lyrics_derives_plain_and_forwards_mp4_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            m4a = Path(tmp) / "song.m4a"
            m4a.write_bytes(b"ftypM4A ")
            lyrics = LyricsResult(
                lines=[LyricLine(1000, "Uno"), LyricLine(2000, "Dos")],
                plain_text="",
                synced=True,
            )
            with patch("engine.audio_metadata.write_lyrics", return_value=True) as mock_wl:
                _apply_lyrics(
                    SimpleNamespace(name="Song", artist="Artist"),
                    m4a,
                    lambda _t: lyrics,
                    save_lrc=False,
                    embed_lyrics=True,
                    mp4_lyrics_mode="plain",
                )
                mock_wl.assert_called_once()
                _, kwargs = mock_wl.call_args
                self.assertEqual(kwargs["plain_text"], "Uno\nDos")
                self.assertEqual(kwargs["mp4_lyrics_mode"], "plain")

    def test_write_lyrics_plain_replaces_previous_synced_in_id3_and_vorbis(self) -> None:
        from mutagen.id3 import ID3

        with tempfile.TemporaryDirectory() as tmp:
            mp3 = Path(tmp) / "song.mp3"
            ID3().save(str(mp3))
            self.assertTrue(
                write_lyrics(
                    str(mp3),
                    plain_text="Vieja",
                    synced_lines=[(1000, "Vieja")],
                )
            )
            self.assertIn("synced", read_lyrics(str(mp3)))

            # Sustituir por texto plano debe eliminar SYLT anterior
            self.assertTrue(write_lyrics(str(mp3), plain_text="Nueva plana"))
            after = read_lyrics(str(mp3))
            self.assertNotIn("synced", after)
            self.assertEqual(after.get("plain"), "Nueva plana")
            loaded = load_local_lyrics(mp3)
            self.assertIsNotNone(loaded)
            self.assertFalse(loaded.synced)
            self.assertEqual(loaded.plain_text, "Nueva plana")

            # Vorbis/FLAC: sustituir sincronizada por plana elimina LYRICS anterior
            class FakeVorbis:
                def __init__(self) -> None:
                    self.tags: dict[str, list[str]] = {}

                def save(self) -> None:
                    pass

            flac = Path(tmp) / "song.flac"
            flac.write_bytes(b"fLaC")
            fake = FakeVorbis()
            with patch("mutagen.File", return_value=fake):
                self.assertTrue(
                    write_lyrics(
                        str(flac),
                        plain_text="Vieja",
                        lrc_text="[00:01.00]Vieja\n",
                    )
                )
                self.assertIn("LYRICS", fake.tags)
                self.assertTrue(write_lyrics(str(flac), plain_text="Nueva plana"))
                self.assertNotIn("LYRICS", fake.tags)
                self.assertEqual(fake.tags.get("UNSYNCEDLYRICS"), ["Nueva plana"])

    def test_translate_lyrics_lines_cache_and_same_language(self) -> None:
        from services import lyrics as lyrics_svc

        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            calls = []

            def _fake_http(text: str, target: str, _timeout: float) -> tuple[str, str]:
                calls.append((text, target))
                if "Hola mundo" in text:
                    return ("Hola mundo", "es")
                return ("Hola mundo\nBuenas noches", "en")

            with (
                patch.object(lyrics_svc, "CACHE_DIR", cache_dir),
                patch.object(lyrics_svc, "_translate_chunk_http", side_effect=_fake_http),
            ):
                r1 = lyrics_svc.translate_lyrics_lines(["Hello world", "Good night"], "es")
                self.assertFalse(r1.same_language)
                self.assertEqual(r1.lines, ["Hola mundo", "Buenas noches"])
                self.assertEqual(len(calls), 1)

                # Segunda llamada debe leer de caché sin tocar HTTP
                r2 = lyrics_svc.translate_lyrics_lines(["Hello world", "Good night"], "es")
                self.assertEqual(r2.lines, ["Hola mundo", "Buenas noches"])
                self.assertEqual(len(calls), 1)

                # Mismo idioma que la UI: no devuelve líneas redundantes
                r3 = lyrics_svc.translate_lyrics_lines(["Hola mundo"], "es")
                self.assertTrue(r3.same_language)
                self.assertEqual(r3.lines, [])


def _fake_resp(status_code=200, payload=None):
    return SimpleNamespace(
        status_code=status_code,
        headers={},
        json=lambda: payload if payload is not None else {},
    )


class TestNeteaseFallback(unittest.TestCase):
    """Respaldo NetEase: matching estricto y semántica definitivo/técnico."""

    def tearDown(self) -> None:
        reset_rate_limit()

    def test_happy_path_skips_cover_and_returns_synced(self) -> None:
        search = {
            "result": {
                "songs": [
                    {"id": 1, "name": "晴天 (原唱 周杰伦)", "artists": [{"name": "RyaVocal"}], "duration": 270738},
                    {"id": 2, "name": "晴天", "artists": [{"name": "周杰伦"}], "duration": 269000},
                ]
            }
        }
        lyric = {"code": 200, "lrc": {"lyric": "[00:01.00]故事的开头\n[00:05.00]我在想你"}}
        with patch.object(lyrics_svc.requests, "get", side_effect=[_fake_resp(200, search), _fake_resp(200, lyric)]) as get:
            result, definitive = lyrics_svc._fetch_netease_lyrics("晴天", "周杰伦", 269_000)
        self.assertTrue(definitive)
        self.assertIsNotNone(result)
        self.assertEqual(result.source, "netease")
        self.assertTrue(result.synced)
        self.assertEqual(result.lines[0].text, "故事的开头")
        # La segunda llamada (letra) pide el id bueno, no el cover.
        self.assertEqual(get.call_args_list[1].kwargs["params"]["id"], 2)

    def test_artist_mismatch_is_definitive_without_lyric_call(self) -> None:
        search = {"result": {"songs": [{"id": 9, "name": "晴天", "artists": [{"name": "Alguien Más"}], "duration": 269000}]}}
        with patch.object(lyrics_svc.requests, "get", return_value=_fake_resp(200, search)) as get:
            result, definitive = lyrics_svc._fetch_netease_lyrics("晴天", "周杰伦", 269_000)
        self.assertIsNone(result)
        self.assertTrue(definitive)
        self.assertEqual(get.call_count, 1)

    def test_http_error_is_not_definitive(self) -> None:
        with patch.object(lyrics_svc.requests, "get", return_value=_fake_resp(500)):
            result, definitive = lyrics_svc._fetch_netease_lyrics("晴天", "周杰伦", 269_000)
        self.assertIsNone(result)
        self.assertFalse(definitive)

    def test_fetch_lyrics_falls_back_to_netease_after_lrclib_404(self) -> None:
        search = {"result": {"songs": [{"id": 2, "name": "晴天", "artists": [{"name": "周杰伦"}], "duration": 269000}]}}
        lyric = {"code": 200, "lrc": {"lyric": "[00:01.00]故事的开头"}}
        with (
            patch.object(lyrics_svc.requests, "get", side_effect=[_fake_resp(404), _fake_resp(200, search), _fake_resp(200, lyric)]),
            patch.object(lyrics_svc, "_lrclib_fallback_after_404", return_value=(None, True)),
        ):
            result = fetch_lyrics(title="晴天", artist="周杰伦", duration_ms=269_000, use_cache=False)
        self.assertIsNotNone(result)
        self.assertEqual(result.source, "netease")

    def test_instrumental_placeholder_is_treated_as_instrumental(self) -> None:
        search = {"result": {"songs": [
            {"id": 3, "name": "Bfg Division", "artists": [{"name": "Mick Gordon"}], "duration": 547000}]}}
        lyric = {"code": 200, "lrc": {"lyric": "[00:00.00]纯音乐，请欣赏"}}
        with patch.object(lyrics_svc.requests, "get", side_effect=[_fake_resp(200, search), _fake_resp(200, lyric)]):
            result, definitive = lyrics_svc._fetch_netease_lyrics("Bfg Division", "Mick Gordon", 547_000)
        self.assertTrue(definitive)
        self.assertIsNotNone(result)
        self.assertTrue(result.instrumental)
        self.assertEqual(result.lines, [])
        self.assertEqual(result.plain_text, "")
        self.assertEqual(result.source, "netease")

    def test_placeholder_candidate_does_not_hide_a_later_real_lyric(self) -> None:
        search = {"result": {"songs": [
            {"id": 1, "name": "Tema", "artists": [{"name": "Banda"}], "duration": 200000},
            {"id": 2, "name": "Tema", "artists": [{"name": "Banda"}], "duration": 200000},
        ]}}
        placeholder = {"code": 200, "lrc": {"lyric": "[00:00.00]纯音乐，请欣赏"}}
        real = {"code": 200, "lrc": {"lyric": "[00:01.00]Hola\n[00:05.00]Mundo"}}
        with patch.object(lyrics_svc.requests, "get", side_effect=[
            _fake_resp(200, search), _fake_resp(200, placeholder), _fake_resp(200, real),
        ]):
            result, definitive = lyrics_svc._fetch_netease_lyrics("Tema", "Banda", 200_000)
        self.assertTrue(definitive)
        self.assertIsNotNone(result)
        self.assertFalse(result.instrumental)
        self.assertEqual([ln.text for ln in result.lines], ["Hola", "Mundo"])

    def test_word_upgrade_never_erases_existing_lyrics_with_placeholder(self) -> None:
        result = LyricsResult(
            lines=[LyricLine(0, "Hola"), LyricLine(1000, "Mundo")],
            plain_text="Hola\nMundo",
            synced=True,
            source="lrclib",
        )
        with (
            patch.object(lyrics_svc, "_lrclib_word_version", return_value=(None, True)),
            patch.object(
                lyrics_svc, "_fetch_netease_lyrics",
                return_value=(LyricsResult(instrumental=True, source="netease"), True),
            ),
        ):
            lyrics_svc._upgrade_words(result, "Tema", "Banda", 200_000, allow_netease=True)
        self.assertEqual([ln.text for ln in result.lines], ["Hola", "Mundo"])
        self.assertEqual(result.plain_text, "Hola\nMundo")
        self.assertFalse(result.instrumental)
        self.assertEqual(result.source, "lrclib")

    def test_cached_instrumental_placeholder_is_normalized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(lyrics_svc, "CACHE_DIR", Path(tmp)):
                lyrics_svc._write_result("placeholder", LyricsResult(plain_text="纯音乐，请欣赏", source="netease"))
                hit, cached = lyrics_svc._read_cache("placeholder")
        self.assertTrue(hit)
        self.assertIsNotNone(cached)
        self.assertTrue(cached.instrumental)
        self.assertEqual(cached.plain_text, "")
        self.assertEqual(cached.lines, [])


if __name__ == "__main__":
    unittest.main()
