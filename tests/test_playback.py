"""
tests/test_playback.py — Pruebas unitarias de PlayQueue (stdlib unittest)
════════════════════════════════════════════════════════════════════════
Sin Flet y sin audio: valida aleatorio por identidad, modos de repetición,
eliminación, reordenamiento e historial de reproducción.
"""

from __future__ import annotations

import asyncio
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.models import Track
from core.playback import PlayableTrack, PlayQueue, RepeatMode


def _make_item(idx: int, name: str | None = None) -> PlayableTrack:
    label = name or f"Track {idx}"
    tr = Track(
        id=f"id_{idx}",
        name=label,
        artist=f"Artist {idx}",
        album="Album",
        duration="3:00",
        img_url="",
        platform="local",
        duration_ms=180_000,
        source_path=f"/tmp/track_{idx}.flac",
    )
    return PlayableTrack(
        track=tr,
        path=tr.source_path,
        container="flac",
        codec="flac",
        duration_ms=180_000,
        bitrate_kbps=900,
        sample_rate=44100,
    )


class TestPlayQueue(unittest.TestCase):
    def setUp(self) -> None:
        self.items = [_make_item(i) for i in range(5)]

    def test_no_flet_imported_by_playback(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", "import core.playback, sys; assert 'flet' not in sys.modules"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_enqueue_lands_after_current_and_appends_to_user_block(self) -> None:
        q = PlayQueue(self.items, rng=random.Random(42))
        extra_a, extra_b, extra_c = _make_item(10), _make_item(11), _make_item(12)
        q.enqueue(extra_a)
        q.enqueue(extra_b)
        # Primera encolada tras la actual; la segunda al final del bloque, no de la lista.
        names = [t.track.name for t in q.ordered_tracks()]
        self.assertEqual(names[:3], ["Track 0", "Track 10", "Track 11"])
        self.assertEqual(q.pos, 0)
        # Al avanzar, el resto del bloque sigue siendo lo siguiente.
        q.enqueue(extra_c)
        self.assertIs(q.next(), extra_a)
        names = [t.track.name for t in q.ordered_tracks()]
        self.assertEqual(names[1:4], ["Track 10", "Track 11", "Track 12"])

    def test_enqueue_after_insert_next_appends_to_block(self) -> None:
        q = PlayQueue(self.items, rng=random.Random(42))
        nxt, queued = _make_item(20), _make_item(21)
        q.insert_next(nxt)
        q.enqueue(queued)
        names = [t.track.name for t in q.ordered_tracks()]
        self.assertEqual(names[:3], ["Track 0", "Track 20", "Track 21"])

    def test_shuffle_preserves_user_queued_block(self) -> None:
        q = PlayQueue(self.items, rng=random.Random(42))
        extra = _make_item(30)
        q.enqueue(extra)
        q.set_shuffle(True)
        self.assertIs(q.current, self.items[0])
        self.assertIs(q.ordered_tracks()[1], extra)
        q.set_shuffle(False)
        self.assertIs(q.current, self.items[0])
        self.assertIs(q.ordered_tracks()[1], extra)

    def test_normal_shuffle_reactivation_excludes_played_tracks(self) -> None:
        items = [_make_item(i) for i in range(20)]
        queue = PlayQueue(items, rng=random.Random(35))
        queue.set_shuffle(True, smart=False)
        played = [queue.current, queue.next(), queue.next()]
        current = queue.current
        manual = _make_item(21)
        queue.enqueue(manual)

        queue.set_shuffle(False)
        queue.set_shuffle(True, smart=False)

        self.assertIs(queue.current, current)
        self.assertIs(queue.next(), manual)
        upcoming = queue.ordered_tracks()[queue.pos + 1:]
        self.assertCountEqual(upcoming, [item for item in items if item not in played])

    def test_normal_shuffle_permutates_the_whole_context(self) -> None:
        items = [_make_item(i) for i in range(12)]
        for seed in range(8):
            expected = list(items)
            random.Random(seed).shuffle(expected)
            queue = PlayQueue(rng=random.Random(seed))

            self.assertIs(queue.shuffle_from_context(items, smart=False), expected[0])
            self.assertEqual(queue.ordered_tracks(), expected)

    def test_smart_shuffle_varies_early_artists_in_unbalanced_playlist(self) -> None:
        artists = ["A"] * 16 + ["B"] * 12 + ["C"] * 10 + [f"Artist {i}" for i in range(42)]
        items = [_make_item(i) for i in range(len(artists))]
        for item, artist in zip(items, artists):
            item.track.artist = artist
        for seed in range(8):
            queue = PlayQueue(rng=random.Random(seed))
            queue.shuffle_from_context(items, smart=True)
            ordered_artists = [item.track.artist for item in queue.ordered_tracks()]

            self.assertCountEqual(queue.ordered_tracks(), items)
            self.assertGreaterEqual(len(set(ordered_artists[:12])), 7)
            self.assertTrue(all(a != b for a, b in zip(ordered_artists, ordered_artists[1:])))

    def test_consumed_queue_items_lose_priority(self) -> None:
        q = PlayQueue(self.items)
        first, second = _make_item(10), _make_item(11)
        q.enqueue(first)
        q.enqueue(second)
        self.assertIs(q.next(), first)
        self.assertFalse(first.queued_by_user)
        self.assertIs(q.next(), second)
        self.assertFalse(second.queued_by_user)
        q.next()
        self.assertEqual(q._queued_block_after_current(), [])

    def test_insert_existing_next_keeps_priority_over_later_requests(self) -> None:
        q = PlayQueue(self.items)
        q.insert_next(_make_item(3))
        extra = _make_item(10)
        q.enqueue(extra)
        for enabled in (False, True, False):
            q.set_shuffle(enabled)
            self.assertEqual(q.ordered_tracks()[1:3], [self.items[3], extra])

    def test_enqueue_stream_duplicate_does_not_duplicate(self) -> None:
        from core.playback import build_pending_stream_track

        q = PlayQueue(self.items, rng=random.Random(42))
        tr = Track(
            id="s_dup", name="Stream", artist="Artist", album="",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )
        q.enqueue(build_pending_stream_track(tr))
        q.enqueue(build_pending_stream_track(tr))
        hits = [t for t in q.tracks if t.track.id == "s_dup"]
        self.assertEqual(len(hits), 1)

    def test_enqueue_existing_moves_into_user_block_without_duplicating(self) -> None:
        # Reproducido por el autor (2026-12-13): encolar una pista que ya
        # está en la cola no reflejaba nada (quedaba en su sitio).
        q = PlayQueue(self.items, rng=random.Random(42))
        q.enqueue(_make_item(3))
        names = [t.track.name for t in q.ordered_tracks()]
        self.assertEqual(names[:2], ["Track 0", "Track 3"])
        self.assertEqual(len([t for t in q.tracks if t.track.id == "id_3"]), 1)
        self.assertTrue(q.ordered_tracks()[1].queued_by_user)
        self.assertEqual(q.pos, 0)

    def test_shuffle_twice_preserves_current_and_restores_original_order_by_identity(self) -> None:
        # Dos instancias distintas con los mismos metadatos para verificar identidad (`is`)
        dup_a = _make_item(1, name="Same Song")
        dup_b = _make_item(1, name="Same Song")
        items = [self.items[0], dup_a, self.items[2], dup_b, self.items[4]]
        q = PlayQueue(items, rng=random.Random(42))

        q.select(3)
        self.assertIs(q.current, dup_b)

        # Primera pasada: activar y desactivar aleatorio
        q.set_shuffle(True)
        self.assertEqual(q.ordered_tracks()[:q.pos], [items[0]])
        self.assertIs(q.current, dup_b)
        q.set_shuffle(False)
        self.assertIs(q.current, dup_b)
        self.assertEqual(q.pos, 3)
        for a, b in zip(q.ordered_tracks(), items):
            self.assertIs(a, b)

        # Segunda pasada: activar y desactivar aleatorio de nuevo
        q.set_shuffle(True)
        self.assertEqual(q.ordered_tracks()[:q.pos], [items[0]])
        self.assertIs(q.current, dup_b)
        q.set_shuffle(False)
        self.assertIs(q.current, dup_b)
        self.assertEqual(q.pos, 3)
        for a, b in zip(q.ordered_tracks(), items):
            self.assertIs(a, b)

    def test_next_and_prev_repeat_off(self) -> None:
        q = PlayQueue(self.items[:3], repeat=RepeatMode.OFF)
        self.assertIs(q.current, self.items[0])
        self.assertIs(q.next(), self.items[1])
        self.assertIs(q.next(), self.items[2])
        # Al llegar al final con OFF termina
        self.assertIsNone(q.next())
        self.assertIsNone(q.current)
        self.assertEqual(q.pos, -1)
        # prev() desde estado detenido recupera la última reproducida del historial
        self.assertIs(q.prev(), self.items[2])

    def test_next_and_prev_repeat_all(self) -> None:
        q = PlayQueue(self.items[:3], repeat=RepeatMode.ALL)
        # prev en pos=0 sin historial envuelve al final con ALL
        self.assertIs(q.prev(), self.items[2])
        # next en el final envuelve a 0 con ALL
        self.assertIs(q.next(), self.items[0])
        self.assertEqual(q.pos, 0)

    def test_next_and_prev_repeat_one(self) -> None:
        q = PlayQueue(self.items[:3], repeat=RepeatMode.ONE)
        q.select(2)
        self.assertIs(q.next(), self.items[2])
        self.assertEqual(q.pos, 2)
        self.assertIs(q.prev(), self.items[2])
        self.assertEqual(q.pos, 2)

    def test_prev_restarts_when_elapsed_over_3s(self) -> None:
        q = PlayQueue(self.items[:3])
        q.next()
        self.assertIs(q.current, self.items[1])
        # Más de 3 s reinicia el tema actual sin retroceder de pista
        self.assertIs(q.prev(elapsed_ms=3500), self.items[1])
        self.assertEqual(q.pos, 1)
        # 3 s o menos retrocede a la pista anterior
        self.assertIs(q.prev(elapsed_ms=1200), self.items[0])
        self.assertEqual(q.pos, 0)

    def test_remove_other_current_and_last_remaining(self) -> None:
        q = PlayQueue(self.items[:4], repeat=RepeatMode.OFF)
        q.select(1)  # actual: items[1]
        self.assertIs(q.current, self.items[1])

        # 1) Eliminar una pista anterior a la actual conserva la identidad de la actual
        res = q.remove(0)
        self.assertIs(res, self.items[1])
        self.assertEqual(q.pos, 0)
        self.assertEqual(len(q.ordered_tracks()), 3)

        # 2) Eliminar una pista posterior a la actual conserva la actual
        res = q.remove(2)
        self.assertIs(res, self.items[1])
        self.assertEqual(q.pos, 0)
        self.assertEqual(len(q.ordered_tracks()), 2)

        # 3) Eliminar la pista actual avanza a la siguiente disponible
        res = q.remove(0)
        self.assertIs(res, self.items[2])
        self.assertEqual(q.pos, 0)
        self.assertEqual(len(q.ordered_tracks()), 1)

        # 4) Eliminar la última que queda detiene la cola sin excepción
        res = q.remove(0)
        self.assertIsNone(res)
        self.assertIsNone(q.current)
        self.assertEqual(q.pos, -1)
        self.assertEqual(q.ordered_tracks(), [])

    def test_move_preserves_current_identity(self) -> None:
        q = PlayQueue(self.items)
        q.select(2)  # actual: items[2]
        cur = q.current
        self.assertIs(cur, self.items[2])

        # Mover una pista de antes hacia después de la actual
        q.move(0, 3)
        self.assertIs(q.current, cur)
        self.assertEqual(q.pos, 1)

        # Mover la pista actual directamente a otra posición
        q.move(q.pos, 4)
        self.assertIs(q.current, cur)
        self.assertEqual(q.pos, 4)

    def test_history_returns_to_actually_played_track_with_shuffle(self) -> None:
        q = PlayQueue(self.items, shuffle=True, rng=random.Random(7))
        played_first = q.current
        self.assertIsNotNone(played_first)

        played_second = q.next()
        self.assertIsNotNone(played_second)
        self.assertIsNot(played_first, played_second)

        played_third = q.next()
        self.assertIsNotNone(played_third)

        # Reordenar o volver a barajar mientras tanto no rompe el historial real
        q.set_shuffle(True)
        self.assertIs(q.current, played_third)

        back_one = q.prev()
        self.assertIs(back_one, played_second)

        back_two = q.prev()
        self.assertIs(back_two, played_first)


class TestPlayerBarEnsureAudio(unittest.TestCase):
    """Valida el ciclo de vida simplificado de ``PlayerBar._ensure_audio`` (Flet 1.1.2)."""

    def setUp(self) -> None:
        import tempfile
        from unittest.mock import patch
        from services import settings_store

        # Las páginas simuladas no deben publicar controles en el escritorio real.
        env_patch = patch.dict(os.environ, {"MELOMANIAC_AUDIO_BACKEND": "flet"})
        env_patch.start()
        self.addCleanup(env_patch.stop)
        if sys.platform == "win32":
            native = patch("services.windows_media_session.WindowsMediaSession", return_value=None)
            native.start()
            self.addCleanup(native.stop)

        self._tmp = tempfile.TemporaryDirectory()
        self._settings_path = Path(self._tmp.name) / "settings.json"
        settings_store._CACHE = None
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._settings_path)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._settings_path.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()
        from engine import download_search

        with download_search._STREAM_CACHE_LOCK:
            download_search._STREAM_STRATEGY_WINNER.clear()
            download_search._STREAM_CACHE.clear()
        self._direct_patch = patch.object(
            download_search, "_direct_innertube_audio_url", return_value=None,
        )
        self._direct_patch.start()

    def tearDown(self) -> None:
        from services import settings_store

        self._direct_patch.stop()
        self._p2.stop()
        self._p1.stop()
        settings_store._CACHE = None
        self._tmp.cleanup()

    def test_init_creates_single_audio_service_without_src(self) -> None:
        from types import SimpleNamespace
        import flet_audio as fta
        from ui.player.player_bar import PlayerBar

        page = SimpleNamespace(services=[])
        bar = PlayerBar(page)

        self.assertIsNotNone(bar.audio)
        self.assertIsInstance(bar.audio, fta.Audio)
        self.assertIsNone(bar.audio.src)
        self.assertFalse(bar.audio.autoplay)
        self.assertEqual(len(page.services), 1)
        self.assertIs(page.services[0], bar.audio)

        # Llamar de nuevo sin src reutiliza la misma instancia sin duplicados
        same = bar._ensure_audio()
        self.assertIs(same, bar.audio)
        self.assertEqual(len(page.services), 1)

    def test_ensure_audio_updates_src_and_volume_in_place(self) -> None:
        from types import SimpleNamespace
        from ui.player.player_bar import PlayerBar

        page = SimpleNamespace(services=[])
        bar = PlayerBar(page)
        initial_audio = bar.audio
        bar._volume = 0.65
        bar._muted = False

        first = bar._ensure_audio("/tmp/track_a.flac")
        self.assertIs(first, initial_audio)
        self.assertEqual(first.src, "/tmp/track_a.flac")
        self.assertAlmostEqual(float(first.volume), 0.65)
        self.assertEqual(len(page.services), 1)

        bar._muted = True
        second = bar._ensure_audio("/tmp/track_b.flac")
        self.assertIs(second, initial_audio)
        self.assertEqual(second.src, "/tmp/track_b.flac")
        self.assertAlmostEqual(float(second.volume), 0.0)
        self.assertEqual(len(page.services), 1)

    def test_load_and_play_current_uses_same_service_and_plays_from_zero(self) -> None:
        import tempfile
        from types import SimpleNamespace
        from ui.player.player_bar import PlayerBar

        page = SimpleNamespace(services=[])
        bar = PlayerBar(page)
        play_calls: list[tuple[object, tuple]] = []

        def _capture_schedule(fn, *args, **kwargs) -> None:
            play_calls.append((fn, args))

        bar._schedule_audio = _capture_schedule  # type: ignore[method-assign]

        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = Path(tmpdir) / "one.flac"
            p2 = Path(tmpdir) / "two.flac"
            p1.write_bytes(b"RIFF")
            p2.write_bytes(b"RIFF")

            t1 = _make_item(1)
            t2 = _make_item(2)
            t1 = PlayableTrack(
                track=t1.track,
                path=str(p1),
                container="flac",
                codec="flac",
                duration_ms=180_000,
                bitrate_kbps=900,
                sample_rate=44100,
            )
            t2 = PlayableTrack(
                track=t2.track,
                path=str(p2),
                container="flac",
                codec="flac",
                duration_ms=180_000,
                bitrate_kbps=900,
                sample_rate=44100,
            )

            bar.queue.set_tracks([t1, t2], start_index=0)
            bar._load_and_play_current()
            self.assertEqual(bar.audio.src, str(p1.resolve()))
            self.assertEqual(len(play_calls), 1)
            self.assertEqual(play_calls[0], (bar.audio.play, (0,)))

            bar.queue.next()
            bar._load_and_play_current()
            self.assertEqual(bar.audio.src, str(p2.resolve()))
            self.assertEqual(len(play_calls), 2)
            self.assertEqual(play_calls[1], (bar.audio.play, (0,)))
            self.assertEqual(len(page.services), 1)

    def test_play_stream_and_resume_on_open_persistence(self) -> None:
        import tempfile
        from types import SimpleNamespace
        from core.playback import build_stream_playable_track
        from services import settings_store
        from ui.player.player_bar import PlayerBar

        tr = Track(
            id="yt1",
            name="Remote Song",
            artist="Remote Artist",
            album="Remote Album",
            duration="3:00",
            img_url="",
            platform="YouTube Music",
            duration_ms=180_000,
        )
        stream_pt = build_stream_playable_track(
            "https://example.com/audio.webm",
            tr,
            {"ext": "webm", "acodec": "opus", "abr": 128, "asr": 48000},
        )
        self.assertIsNotNone(stream_pt)
        self.assertTrue(stream_pt.is_stream)

        page = SimpleNamespace(services=[])
        bar = PlayerBar(page)
        play_calls: list[tuple[object, tuple]] = []
        bar._schedule_audio = lambda fn, *args, **kwargs: play_calls.append((fn, args))  # type: ignore[method-assign]

        self.assertTrue(bar.play_stream("https://example.com/audio.webm", tr))
        self.assertEqual(bar.audio.src, "https://example.com/audio.webm")
        self.assertEqual(play_calls[-1], (bar.audio.play, (0,)))

        with tempfile.TemporaryDirectory() as tmpdir:
            audio_file = Path(tmpdir) / "saved.mp3"
            audio_file.write_bytes(b"ID3")
            settings_store.set_fade_seconds(2)
            self.assertEqual(settings_store.get_fade_seconds(), 2)
            settings_store.set_stream_without_download(False)
            self.assertFalse(settings_store.get_stream_without_download())
            settings_store.set_resume_on_open(True)
            self.assertTrue(settings_store.get_resume_on_open())

            bar.play_file(str(audio_file))
            bar._position_ms = 42_000
            bar._persist_playback_state()

            bar2 = PlayerBar(SimpleNamespace(services=[]))
            bar2._schedule_audio = lambda fn, *args, **kwargs: None  # type: ignore[method-assign]
            self.assertTrue(bar2.restore_last_playback())
            self.assertIsNotNone(bar2.queue.current)
            self.assertEqual(bar2.position_ms, 42_000)
            self.assertEqual(bar2._pending_seek_ms, 42_000)

    def test_resolve_stream_info_uses_ytdlp_without_download(self) -> None:
        from unittest.mock import patch
        from core.config import (
            YTDLP_STREAM_FORMAT_SELECTOR,
            YTDLP_STREAM_PLAYER_CLIENTS,
        )
        from engine.download_search import clear_stream_cache, resolve_stream_info

        clear_stream_cache()
        captured: dict = {}

        class _FakeYDL:
            def __init__(self, opts):
                captured["opts"] = opts
                self.cookiejar = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                captured["url"] = url
                captured["download"] = download
                captured["cookiejar"] = self.cookiejar
                return {
                    "url": "https://cdn.example/stream.opus",
                    "ext": "webm",
                    "acodec": "opus",
                    "abr": 160,
                    "asr": 48000,
                    "duration": 185,
                }

        tr = Track(
            id="yt9",
            name="Test Song",
            artist="Test Artist",
            album="",
            duration="3:05",
            img_url="",
            platform="YouTube Music",
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        with (
            patch("engine.download_search.shutil.which", return_value="/usr/bin/ffmpeg"),
            patch("engine.download_search.yt_dlp.YoutubeDL", _FakeYDL),
            patch("engine.download_search._load_cookie_jar", return_value=object()),
            patch("engine.download_search._verify_stream_url", return_value=True),
        ):
            res = resolve_stream_info(tr)
        self.assertEqual(res["error"], "")
        self.assertEqual(res["url"], "https://cdn.example/stream.opus")
        self.assertFalse(captured["download"])
        self.assertIsNone(captured["cookiejar"])
        self.assertEqual(captured["opts"]["format"], YTDLP_STREAM_FORMAT_SELECTOR)

        self.assertEqual(
            captured["opts"]["extractor_args"]["youtube"]["player_client"],
            list(YTDLP_STREAM_PLAYER_CLIENTS),
        )
        clear_stream_cache()

    def test_resolve_stream_info_fallbacks_and_ui_hides_stream_badge(self) -> None:
        from unittest.mock import patch
        from core.playback import build_pending_stream_track, build_stream_playable_track
        from engine.download_search import (
            clear_stream_cache,
            invalidate_stream_cache,
            resolve_stream_info,
        )
        from ui.player.player_queue import build_queue_row

        clear_stream_cache()
        attempts: list[tuple[list[str], bool]] = []
        fake_jar = object()

        class _FallbackYDL:
            def __init__(self, opts):
                self._clients = opts["extractor_args"]["youtube"]["player_client"]
                self.cookiejar = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                attempts.append((list(self._clients), self.cookiejar is not None))
                # Falla el cliente primario anónimo y el secundario anónimo;
                # solo resuelve al caer al intento con cookies.
                if self.cookiejar is None:
                    raise RuntimeError("Requested format is not available")
                return {
                    "url": "https://cdn.example/auth-audio.m4a",
                    "ext": "m4a",
                    "acodec": "mp4a.40.2",
                    "duration": 180,
                }

        tr = Track(
            id="yt_fb",
            name="Fallback Song",
            artist="Artist",
            album="",
            duration="3:00",
            img_url="",
            platform="YouTube Music",
            source_url="https://www.youtube.com/watch?v=9bZkp7q19f0",
        )
        with (
            patch("engine.download_search.yt_dlp.YoutubeDL", _FallbackYDL),
            patch("engine.download_search._load_cookie_jar", return_value=fake_jar),
            patch("engine.download_search._verify_stream_url", return_value=True),
        ):
            res = resolve_stream_info(tr)
            # Segunda llamada usa caché en memoria sin tocar yt-dlp.
            res_cached = resolve_stream_info(tr)
            self.assertEqual(len(attempts), 3)
            self.assertFalse(attempts[0][1])
            self.assertFalse(attempts[1][1])
            self.assertTrue(attempts[2][1])
            self.assertEqual(res["url"], "https://cdn.example/auth-audio.m4a")
            self.assertEqual(res_cached["url"], res["url"])

            invalidate_stream_cache(tr)
            resolve_stream_info(tr)
            # Con memoria de estrategia ganadora, la segunda resolución va
            # directa a cookies (índice 2) sin repetir los dos fallos anónimos.
            self.assertEqual(len(attempts), 4)
            self.assertTrue(attempts[3][1])

        # La verificación rechaza 403 y prueba el siguiente intento.
        clear_stream_cache()
        verify_calls: list[str] = []

        class _MultiYDL:
            def __init__(self, opts):
                self._clients = opts["extractor_args"]["youtube"]["player_client"]
                self.cookiejar = None

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def extract_info(self, url, download=True):
                if "android_vr" in self._clients:
                    return {"url": "https://cdn.example/forbidden.m4a", "ext": "m4a", "duration": 180}
                return {"url": "https://cdn.example/ok18.mp4", "ext": "mp4", "duration": 180}

        def _fake_verify(url: str) -> bool:
            verify_calls.append(url)
            return "ok18" in url

        with (
            patch("engine.download_search.yt_dlp.YoutubeDL", _MultiYDL),
            patch("engine.download_search._load_cookie_jar", return_value=None),
            patch("engine.download_search._verify_stream_url", side_effect=_fake_verify),
        ):
            res_v = resolve_stream_info(tr)
        self.assertEqual(res_v["url"], "https://cdn.example/ok18.mp4")
        self.assertEqual(verify_calls, ["https://cdn.example/forbidden.m4a", "https://cdn.example/ok18.mp4"])
        clear_stream_cache()

        # UI: el badge de formato se oculta para pistas de streaming (no muestra "STREAM").
        from ui.player.player_bar import PlayerBar

        bar = PlayerBar(SimpleNamespace(services=[]))
        pending = build_pending_stream_track(tr)
        bar.queue.set_tracks([pending], start_index=0)
        bar._sync_ui()
        self.assertFalse(bar._badge_box.visible)
        stream_pt = build_stream_playable_track("https://cdn.example/ok.m4a", tr, {"ext": "m4a", "acodec": "mp4a.40.2"})
        self.assertIsNotNone(stream_pt)
        bar.queue.set_tracks([stream_pt], start_index=0)
        bar._sync_ui()
        self.assertFalse(bar._badge_box.visible)

        qrow_stream = build_queue_row(0, pending, True, bar, reorderable=False)
        inner_row = qrow_stream.content.content
        self.assertEqual(len(inner_row.controls), 3)  # thumb, meta, remove (sin botón ▶ ni chip STREAM)
        bar.release()


class TestPlayerBarLifecycleAndEdgeCases(unittest.IsolatedAsyncioTestCase):
    """Cubre crossfade, ticker, pending seek, pistas ausentes, streaming y errores."""

    def setUp(self) -> None:
        import tempfile
        from unittest.mock import patch
        from services import settings_store

        # Las páginas simuladas no deben publicar controles en el escritorio real.
        if sys.platform == "win32":
            native = patch("services.windows_media_session.WindowsMediaSession", return_value=None)
            native.start()
            self.addCleanup(native.stop)

        self._tmp = tempfile.TemporaryDirectory()
        self._settings_path = Path(self._tmp.name) / "settings.json"
        settings_store._CACHE = None
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._settings_path)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._settings_path.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()
        from engine import download_search

        with download_search._STREAM_CACHE_LOCK:
            download_search._STREAM_STRATEGY_WINNER.clear()
            download_search._STREAM_CACHE.clear()
        self._direct_patch = patch.object(
            download_search, "_direct_innertube_audio_url", return_value=None,
        )
        self._direct_patch.start()

    def tearDown(self) -> None:
        from services import settings_store

        self._direct_patch.stop()
        self._p2.stop()
        self._p1.stop()
        settings_store._CACHE = None
        self._tmp.cleanup()

    def _make_bar(self):
        from types import SimpleNamespace
        from ui.player.player_bar import PlayerBar

        page = SimpleNamespace(services=[], overlay=[], update=lambda: None)
        bar = PlayerBar(page)
        calls: list[tuple[object, tuple]] = []
        bar._schedule_audio = lambda fn, *args, **kwargs: calls.append((fn, args))  # type: ignore[method-assign]
        return bar, calls

    def _make_files(self, count: int = 2) -> list[PlayableTrack]:
        items: list[PlayableTrack] = []
        for i in range(count):
            p = Path(self._tmp.name) / f"song_{i}.flac"
            p.write_bytes(b"RIFF")
            tr = Track(
                id=f"f_{i}",
                name=f"Song {i}",
                artist=f"Artist {i}",
                album="Album",
                duration="3:00",
                img_url="",
                platform="local",
                duration_ms=180_000,
                source_path=str(p),
            )
            items.append(
                PlayableTrack(
                    track=tr,
                    path=str(p),
                    container="flac",
                    codec="flac",
                    duration_ms=180_000,
                )
            )
        return items

    def test_media3_transport_controls_use_the_active_queue(self) -> None:
        from unittest.mock import Mock, patch

        import flet_audio as fta
        from services.media3_audio_backend import Media3AudioBackend

        bar, _ = self._make_bar()
        first, second, third = self._make_files(3)
        bar.queue.set_tracks([first, second, third])
        bar._audio_state = fta.AudioState.PLAYING
        bar.audio = Media3AudioBackend(
            bar._page_ref, control=Mock(), on_media_action=bar._on_media3_action,
        )
        send = bar.audio._handle_media_action_event
        with patch.object(bar, "_load_and_play_current") as load, patch.object(
            bar, "_call_audio",
        ) as call_audio, patch("services.settings_store.get_fade_seconds", return_value=0):
            send(SimpleNamespace(action="next"))
            self.assertIs(bar.queue.current, second)
            load.assert_called_once_with()
            bar._position_ms = PlayQueue.RESTART_THRESHOLD_MS + 1
            send(SimpleNamespace(action="previous"))
            self.assertIs(bar.queue.current, second)
            call_audio.assert_called_once_with("seek", 0)
            send(SimpleNamespace(action="previous"))
            self.assertIs(bar.queue.current, first)
            self.assertEqual(load.call_count, 2)

        with patch.object(bar, "_on_play_pause_click") as toggle:
            send(SimpleNamespace(action="play"))
            toggle.assert_not_called()
            send(SimpleNamespace(action="pause"))
            toggle.assert_called_once_with()
            bar._audio_state = fta.AudioState.PAUSED
            send(SimpleNamespace(action="pause"))
            send(SimpleNamespace(action="play"))
            self.assertEqual(toggle.call_count, 2)
            bar._disposed = True
            send(SimpleNamespace(action="next"))
            self.assertIs(bar.queue.current, first)

    async def test_media3_next_with_fade_keeps_one_native_player(self) -> None:
        from unittest.mock import AsyncMock, patch

        import flet_audio as fta
        from services.media3_audio_backend import Media3AudioBackend

        bar, calls = self._make_bar()
        first, second = self._make_files()
        bar.queue.set_tracks([first, second])
        bar._audio_state = fta.AudioState.PLAYING
        control = AsyncMock()
        backend = Media3AudioBackend(
            bar._page_ref, control=control, on_media_action=bar._on_media3_action,
        )
        bar.audio = backend
        with patch("services.settings_store.get_fade_seconds", return_value=3), patch.object(
            bar, "_spawn_ui_task", side_effect=lambda coro: coro.close(),
        ), patch.object(bar, "_ensure_ticker"), patch.object(
            bar, "_persist_playback_state",
        ), patch.object(bar, "_notify_mpris_playing"):
            backend._handle_media_action_event(SimpleNamespace(action="next"))
        self.assertIs(bar.queue.current, second)
        self.assertIs(bar.audio, backend)
        self.assertIsNone(bar._xfade_audio)
        self.assertEqual(calls, [(backend.play, (0,))])
        await backend.play(0)
        control.play.assert_awaited_once_with(
            second.path, position_ms=0, title=second.track.name, artist=second.track.artist,
            album=second.track.album, artwork_url=second.track.img_url,
        )

    def test_autoplay_toggle_reactivates_a_suppressed_context(self):
        from unittest.mock import patch

        bar, _ = self._make_bar()
        item, = self._make_files(1)
        bar.autoplay = True
        bar.queue.repeat = RepeatMode.OFF
        with patch.object(bar, "_load_and_play_current"), patch.object(bar, "_prepare_autoplay"), \
                patch.object(bar, "_sync_ui"), patch("services.settings_store.set_autoplay") as save:
            bar.play_tracks([item.track], autoplay=False)
            self.assertFalse(bar._effective_autoplay())
            bar.toggle_autoplay()
            self.assertTrue(bar._effective_autoplay())
            self.assertTrue(bar.autoplay)
            save.assert_called_once_with(True)
            bar.toggle_autoplay()
            self.assertFalse(bar._effective_autoplay())
            self.assertFalse(bar.autoplay)

    def test_autoplay_toggle_repaints_queue_and_next_works_without_listening(self):
        from unittest.mock import Mock, patch

        bar, _ = self._make_bar()
        item, = self._make_files(1)
        bar.autoplay = False
        bar.queue.repeat = RepeatMode.ALL
        bar.queue.set_tracks([item])
        repaint = Mock()
        bar._listeners.append(repaint)
        with patch("services.settings_store.set_autoplay"), patch("services.settings_store.set_repeat") as repeat, \
                patch.object(bar, "_finish_with_autoplay") as finish:
            bar.toggle_autoplay()
            repeat.assert_called_once_with("off")
            repaint.assert_called()
            bar._last_radio_seed = None
            bar._on_next_click()
            finish.assert_called_once_with(item)

    def test_flow_station_suppresses_radio_only_for_its_queue(self):
        from unittest.mock import patch

        bar, _ = self._make_bar()
        item, = self._make_files(1)
        bar.autoplay = True
        bar.queue.repeat = RepeatMode.OFF
        with patch.object(bar, "_load_and_play_current"):
            bar.play_tracks([item.track], autoplay=False)
            self.assertFalse(bar._can_autoplay())
            self.assertTrue(bar.autoplay)
            bar.play_tracks([item.track])
            self.assertTrue(bar._can_autoplay())

    def test_autoplay_preserves_collection_and_respects_repeat(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        import flet_audio as fta

        bar, _ = self._make_bar()
        first, last, local = self._make_files(3)
        bar.autoplay = True
        bar.queue.set_tracks([first, last])
        complete = SimpleNamespace(state=fta.AudioState.COMPLETED)
        with patch.object(bar, "_load_and_play_current"), patch.object(
            bar, "_spawn_ui_task", side_effect=lambda coro: coro.close(),
        ):
            bar._radio_track_started(first)
            self.assertIsNone(bar._radio_request)
            bar._on_state_change(complete)
            self.assertIs(bar.queue.current, last)

            bar._audio_state = fta.AudioState.PLAYING
            for mode in (RepeatMode.ONE, RepeatMode.ALL):
                bar.queue.repeat = mode
                bar._radio_track_started(last)
                self.assertIsNone(bar._radio_request)

            bar.queue.repeat = RepeatMode.OFF
            bar._radio_track_started(last)
            request = bar._radio_request
            request.candidates = [local.track]
            self.assertEqual(bar.queue.ordered_tracks(), [first, last])
            bar._on_state_change(complete)

        self.assertEqual(bar.queue.current.path, local.path)
        self.assertFalse(bar.queue.current.is_stream)
        self.assertIsNone(bar._radio_request)

    def test_explicit_radio_replaces_queue_and_survives_seed_end_with_autoplay_off(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        import flet_audio as fta

        bar, _ = self._make_bar()
        old, seed, suggestion = self._make_files(3)
        self.assertFalse(bar.autoplay)
        bar.queue.set_tracks([old, seed])
        with patch.object(bar, "_load_and_play_current"), patch.object(
            bar, "_spawn_ui_task", side_effect=lambda coro: coro.close(),
        ):
            bar.start_radio(seed.track)
            self.assertEqual([item.track for item in bar.queue.ordered_tracks()], [seed.track])
            bar._radio_track_started(bar.queue.current)
            request = bar._radio_request
            self.assertTrue(request.explicit)
            bar._on_state_change(SimpleNamespace(state=fta.AudioState.COMPLETED))
            self.assertTrue(request.advance)
            request.candidates = [suggestion.track]
            bar._apply_radio(request)

        self.assertEqual(bar.queue.current.path, suggestion.path)

    def test_early_skip_uses_previous_seed_and_discards_old_response(self) -> None:
        from unittest.mock import patch

        import flet_audio as fta

        bar, _ = self._make_bar()
        previous, current, replacement = self._make_files(3)
        bar.autoplay = True
        bar.queue.set_tracks([previous, current], start_index=1)
        bar._audio_state = fta.AudioState.PLAYING
        with patch.object(bar, "_load_and_play_current"), patch.object(
            bar, "_spawn_ui_task", side_effect=lambda coro: coro.close(),
        ):
            bar._radio_track_started(current)
            stale = bar._radio_request
            bar._last_radio_seed = previous
            bar._position_ms = 90_000  # Seek does not count as listening time.
            bar._on_next_click()
            self.assertIs(bar._radio_request.seed, previous)
            stale.candidates = [replacement.track]
            bar._apply_radio(stale)
            self.assertEqual(bar.queue.ordered_tracks(), [previous, current])

    async def test_cancel_crossfade_pauses_outgoing_and_stop_releases_both(self) -> None:
        bar, calls = self._make_bar()
        items = self._make_files(2)
        bar.queue.set_tracks(items, start_index=0)
        bar._load_and_play_current()
        first_deck = bar.audio
        calls.clear()

        self.assertTrue(bar._begin_crossfade_to_next(2))
        outgoing = bar._xfade_audio
        self.assertIs(outgoing, first_deck)
        self.assertIsNot(bar.audio, outgoing)

        # Pausar a mitad del fundido debe pausar el deck saliente inmediatamente
        bar._on_play_pause_click()
        paused_fns = [fn for fn, _ in calls]
        self.assertIn(outgoing.pause, paused_fns)
        self.assertFalse(bar._crossfade_triggered)

        # Limpiar cola detiene ambos decks sin desechar el backend reutilizable
        calls.clear()
        bar.clear_queue()
        stopped_fns = [fn for fn, _ in calls]
        self.assertIn(getattr(bar.audio, "stop", bar.audio.release), stopped_fns)
        self.assertIn(getattr(outgoing, "stop", outgoing.release), stopped_fns)
        self.assertFalse(getattr(bar.audio, "_disposed", False))
        bar.release()

    async def test_position_events_do_not_fight_ticker_and_backsteps_are_ignored(self) -> None:
        import flet_audio as fta

        bar, _calls = self._make_bar()
        bar._audio_state = fta.AudioState.PLAYING
        bar._position_ms = 2000
        bar._ticker_task = asyncio.create_task(asyncio.sleep(10))
        try:
            # Con el ticker vivo, un evento atrasado del plugin no mueve el contador
            bar._on_position_change(SimpleNamespace(control=None, position=1000))
            self.assertEqual(bar._position_ms, 2000)
        finally:
            bar._ticker_task.cancel()
            bar._ticker_task = None

        # Sin ticker, el evento sí actualiza
        bar._on_position_change(SimpleNamespace(control=None, position=3000))
        self.assertEqual(bar._position_ms, 3000)

        # Lecturas que retroceden menos de 1.5 s son jitter; un salto grande es un seek
        self.assertFalse(bar._accept_polled_position(2200))
        self.assertTrue(bar._accept_polled_position(3500))
        self.assertTrue(bar._accept_polled_position(500))

    async def test_play_tracks_queues_full_playlist_and_resolves_pending_lazily(self) -> None:
        from unittest.mock import patch

        bar, _calls = self._make_bar()
        files = self._make_files(2)
        t_remote = Track(
            "r1", "Remote", "Artist", "", "3:00", "", "Spotify", duration_ms=180_000,
        )
        resolved: list[str] = []

        def _fake_resolve(tr):
            resolved.append(tr.id)
            return {"url": "https://cdn.example/r1.webm", "ext": "webm", "acodec": "opus", "error": ""}

        with patch("ui.player.bar_playback.resolve_stream_info", side_effect=_fake_resolve):
            n = bar.play_tracks(
                [files[0].track, t_remote, files[1].track], start_index=0, include_remote=True,
            )
            self.assertEqual(n, 3)
            self.assertEqual(len(bar.queue.order), 3)
            self.assertTrue(bar.queue.tracks[1].is_pending)
            self.assertEqual(resolved, [])  # nada se resuelve hasta que toca sonar

            bar._on_next_click()
            await asyncio.sleep(0.1)

        self.assertEqual(resolved, ["r1"])
        self.assertFalse(bar.queue.current.is_pending)
        self.assertEqual(bar.audio.src, "https://cdn.example/r1.webm")
        self.assertEqual(len(bar.queue.order), 3)

    def test_play_tracks_shuffles_an_entire_album_with_either_mode(self) -> None:
        from unittest.mock import patch

        bar, _calls = self._make_bar()
        tracks = [Track(str(i), f"Song {i}", "One artist", "Album", "3:00", "", "Spotify") for i in range(8)]

        for smart in (False, True):
            starts = set()
            for seed in range(8):
                bar.queue._rng.seed(seed)
                with (
                    patch.object(bar, "_load_and_play_current") as load,
                    patch("services.settings_store.get_smart_shuffle", return_value=smart),
                    patch("services.settings_store.set_shuffle") as persist,
                ):
                    self.assertEqual(bar.play_tracks(tracks, include_remote=True, shuffle=True), len(tracks))

                load.assert_called_once_with()
                persist.assert_called_once_with(True)
                self.assertTrue(bar.queue.shuffle)
                self.assertEqual(bar.queue.smart_shuffle, smart)
                self.assertCountEqual([item.track.id for item in bar.queue.ordered_tracks()], [t.id for t in tracks])
                starts.add(bar.queue.current.track.id)
            self.assertGreater(len(starts), 3)

    async def test_unresolvable_remote_is_skipped_to_next_track(self) -> None:
        from unittest.mock import patch

        bar, _calls = self._make_bar()
        files = self._make_files(1)
        t_remote = Track("r2", "Broken", "Artist", "", "3:00", "", "Spotify")

        with patch(
            "ui.player.bar_playback.resolve_stream_info",
            return_value={"url": "", "error": "sin resultados"},
        ):
            bar.play_tracks([t_remote, files[0].track], include_remote=True)
            await asyncio.sleep(0.1)

        self.assertIs(bar.queue.current.track, files[0].track)
        self.assertEqual(bar.audio.src, files[0].path)

    async def test_playing_followed_by_error_stops_after_a_few_skips(self) -> None:
        import flet_audio as fta

        bar, _calls = self._make_bar()
        files = self._make_files(8)
        bar.play_tracks([item.track for item in files])
        skips = 0
        # La salida no abre: cada pista anuncia «playing» y se detiene sin avanzar.
        while skips < 8 and bar._audio_state != fta.AudioState.STOPPED:
            current = bar.queue.current
            for state in (fta.AudioState.PLAYING, fta.AudioState.STOPPED):
                bar._on_state_change(SimpleNamespace(control=bar.audio, state=state))
            await asyncio.sleep(0.02)
            if bar.queue.current is current:
                break
            skips += 1
        self.assertGreaterEqual(skips, 1)
        self.assertLessEqual(skips, 3)

    async def test_last_track_not_cut_off_by_crossfade_and_ticker_stays_alive(self) -> None:
        import flet_audio as fta
        from services import settings_store

        settings_store.set_fade_seconds(3)
        bar, _calls = self._make_bar()
        items = self._make_files(2)
        bar.queue.set_tracks(items, start_index=0)

        # Sin repetir en la última pista: has_next() es False y _begin_crossfade_to_next devuelve False
        bar.queue.select(1)
        self.assertFalse(bar.queue.has_next())
        bar._load_and_play_current()
        self.assertFalse(bar._begin_crossfade_to_next(3))
        self.assertIs(bar.queue.current, items[1])

        # Con pista siguiente: el ticker dispara crossfade y NO muere (sigue vivo en el nuevo deck)
        bar.queue.select(0)
        bar._load_and_play_current()
        bar.audio.get_current_position = lambda: asyncio.sleep(0, result=177_500)  # type: ignore[method-assign]
        bar.audio.get_duration = lambda: asyncio.sleep(0, result=180_000)  # type: ignore[method-assign]

        # Asegurar un segundo ciclo después del crossfade
        await asyncio.sleep(0.35)
        self.assertIs(bar.queue.current, items[1])
        self.assertEqual(bar._audio_state, fta.AudioState.PLAYING)
        self.assertIsNotNone(bar._ticker_task)
        self.assertFalse(bar._ticker_task.done())
        bar.release()

    def test_pending_seek_cleared_by_seek_to_and_prev_and_zero_restore(self) -> None:
        from services import settings_store

        settings_store.set_resume_on_open(True)
        items = self._make_files(2)
        settings_store.set_last_playback({
            "path": items[0].path,
            "position_ms": 42_000,
            "queue_paths": [items[0].path, items[1].path],
        })

        bar, calls = self._make_bar()
        self.assertTrue(bar.restore_last_playback())
        self.assertEqual(bar._pending_seek_ms, 42_000)
        bar._duration_ms = 180_000

        # Seek mientras está pausado tras restaurar actualiza pending seek a 10s
        bar.seek_to(10_000)
        self.assertEqual(bar._pending_seek_ms, 10_000)
        bar._on_play_pause_click()  # Reanuda -> play(10_000)
        self.assertEqual(calls[-1], (bar.audio.play, (10_000,)))
        self.assertIsNone(bar._pending_seek_ms)

        # Pausar y reanudar otra vez no vuelve a 42s
        calls.clear()
        bar._on_play_pause_click()
        bar._on_play_pause_click()
        self.assertEqual(calls[-1], (bar.audio.resume, ()))

        # Restaurar en posición 0 usa play(0) en el primer play (no resume())
        settings_store.set_last_playback({
            "path": items[0].path,
            "position_ms": 0,
            "queue_paths": [items[0].path],
        })
        bar2, calls2 = self._make_bar()
        self.assertTrue(bar2.restore_last_playback())
        self.assertEqual(bar2._pending_seek_ms, 0)
        bar2._on_play_pause_click()
        self.assertEqual(calls2[-1], (bar2.audio.play, (0,)))

        # Prev en pausa (>3 s) reinicia posición a 0 sin reanudar la reproducción
        import flet_audio as fta

        bar3, calls3 = self._make_bar()
        settings_store.set_last_playback({
            "path": items[0].path,
            "position_ms": 42_000,
            "queue_paths": [items[0].path],
        })
        bar3.restore_last_playback()
        bar3._on_prev_click()
        self.assertEqual(bar3._position_ms, 0)
        self.assertEqual(bar3._pending_seek_ms, 0)
        self.assertEqual(bar3._audio_state, fta.AudioState.PAUSED)

    def test_restore_with_corrupt_settings_and_fade_zero_resume_volume(self) -> None:
        from services import settings_store

        settings_store.set_resume_on_open(True)
        items = self._make_files(1)
        settings_store.set_last_playback({
            "path": items[0].path,
            "position_ms": "corrupto",
            "queue_paths": "not-a-list",
        })
        bar, _calls = self._make_bar()
        self.assertTrue(bar.restore_last_playback())
        self.assertIs(bar.queue.current.path, bar.queue.tracks[0].path)
        self.assertEqual(bar.position_ms, 0)

        # Cambiar fundido a 0 entre pausa y reanudación restaura volumen completo
        settings_store.set_fade_seconds(2)
        bar._on_play_pause_click()
        bar.audio.volume = 0.25  # simula volumen parcial tras fade-out interrumpido
        bar._on_play_pause_click()
        settings_store.set_fade_seconds(0)
        bar._on_play_pause_click()
        self.assertAlmostEqual(float(bar.audio.volume), bar._volume)

    def test_missing_file_skips_to_next_or_stops_cleanly(self) -> None:
        import flet_audio as fta

        bar, calls = self._make_bar()
        items = self._make_files(2)
        Path(items[0].path).unlink()  # primera pista borrada en disco
        bar.queue.set_tracks(items, start_index=0)
        bar._load_and_play_current()
        # Debe saltar a la segunda pista válida
        self.assertIs(bar.queue.current, items[1])
        self.assertEqual(bar._audio_state, fta.AudioState.PLAYING)

        # Si todas faltan (incluso con RepeatMode.ALL), se detiene sin bucle infinito
        Path(items[1].path).unlink()
        bar.queue.repeat = RepeatMode.ALL
        calls.clear()
        bar._load_and_play_current()
        self.assertEqual(bar._audio_state, fta.AudioState.STOPPED)
        self.assertIn(getattr(bar.audio, "stop", bar.audio.release), [fn for fn, _ in calls])
        self.assertFalse(getattr(bar.audio, "_disposed", False))

    async def test_stream_expiry_and_remote_race_and_search_fallback(self) -> None:
        import time
        from unittest.mock import patch
        from core.playback import build_stream_playable_track
        from engine.download_search import (
            clear_stream_cache,
            resolve_stream_info,
            search_candidates,
        )
        clear_stream_cache()

        tr = Track(
            id="s1",
            name="Test Song",
            artist="Test Artist",
            album="",
            duration="3:00",
            img_url="",
            platform="Spotify",
            duration_ms=180_000,
        )
        expired_pt = build_stream_playable_track(
            f"https://cdn.example/videoplayback?expire={int(time.time()) - 10}",
            tr,
        )
        self.assertIsNotNone(expired_pt)
        self.assertTrue(expired_pt.is_stream_expired())

        fresh_pt = build_stream_playable_track(
            f"https://cdn.example/videoplayback?expire={int(time.time()) + 7200}",
            tr,
        )
        self.assertIsNotNone(fresh_pt)
        self.assertFalse(fresh_pt.is_stream_expired())

        # Dos clics rápidos en play_remote_track: solo el último gana
        bar, _calls = self._make_bar()
        tr2 = Track(id="s2", name="Second", artist="Artist", album="", duration="3:00", img_url="", platform="Spotify")

        def _fake_resolve(track_arg):
            if track_arg.id == "s1":
                time.sleep(0.08)
                return {"url": "https://cdn.example/first.opus", "ext": "webm", "acodec": "opus", "error": ""}
            return {"url": "https://cdn.example/second.opus", "ext": "webm", "acodec": "opus", "error": ""}

        with patch("ui.player.bar_playback.resolve_stream_info", side_effect=_fake_resolve):
            t1 = asyncio.create_task(bar.play_remote_track(tr))
            await asyncio.sleep(0.01)
            t2 = asyncio.create_task(bar.play_remote_track(tr2))
            r1, r2 = await asyncio.gather(t1, t2)
        self.assertFalse(r1)
        self.assertTrue(r2)
        self.assertEqual(bar.audio.src, "https://cdn.example/second.opus")

        # resolve_stream_info rechaza directos en source_url y hace fallback al 2do candidato
        live_tr = Track(
            id="yt_live",
            name="Live",
            artist="Artist",
            album="",
            duration="0:00",
            img_url="",
            platform="YouTube Music",
            source_url="https://www.youtube.com/watch?v=abcdefghijk",
        )

        class _LiveYDL:
            def __init__(self, _opts):
                self.cookiejar = None
            def __enter__(self):
                return self
            def __exit__(self, *args):
                return False
            def extract_info(self, url, download=True):
                if "abcdefghijk" in url:
                    return {"is_live": True, "url": "https://cdn.example/live.m3u8"}
                return {"url": "https://cdn.example/fallback.opus", "duration": 180, "title": "Test Song"}

        with patch("engine.download_search.yt_dlp.YoutubeDL", _LiveYDL):
            res_live = resolve_stream_info(live_tr)
        self.assertEqual(res_live["url"], "")
        self.assertIn("Directo", res_live["error"])

        with (
            patch(
                "engine.download_search.search_candidates",
                return_value={
                    "query": "Test Artist Test Song",
                    "candidates": [
                        {"url": "https://www.youtube.com/watch?v=abcdefghijk"},
                        {"url": "https://www.youtube.com/watch?v=12345678901"},
                    ],
                    "error": "",
                },
            ),
            patch("engine.download_search.yt_dlp.YoutubeDL", _LiveYDL),
            patch("engine.download_search._verify_stream_url", return_value=True),
        ):
            res_fb = resolve_stream_info(tr)
        clear_stream_cache()
        self.assertEqual(res_fb["error"], "")
        self.assertEqual(res_fb["url"], "https://cdn.example/fallback.opus")

        # search_candidates con metadatos vacíos retorna error limpio
        empty_tr = Track(id="e1", name="", artist="", album="", duration="0:00", img_url="", platform="Spotify")
        err_res = search_candidates(empty_tr)
        self.assertEqual(err_res["candidates"], [])
        self.assertTrue(err_res["error"])

    def test_crossfade_skips_pending_next_without_mutating_queue(self) -> None:
        import flet_audio as fta
        from core.config import LOCAL_LIBRARY_LABEL
        from core.playback import build_pending_stream_track, is_remote_track

        self.assertFalse(
            is_remote_track(Track(id="loc1", name="Local", artist="A", album="", duration="3:00", img_url="", platform=LOCAL_LIBRARY_LABEL))
        )
        self.assertTrue(
            is_remote_track(Track(id="rem1", name="Remote", artist="A", album="", duration="3:00", img_url="", platform="Spotify"))
        )

        bar, _calls = self._make_bar()
        local_item = self._make_files(1)[0]
        pending_tr = Track(
            id="s_pend", name="Pending", artist="Artist", album="", duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )
        pending_item = build_pending_stream_track(pending_tr)
        bar.queue.set_tracks([local_item, pending_item], start_index=0)
        bar._load_and_play_current()
        bar._audio_state = fta.AudioState.PLAYING

        self.assertIs(bar.queue.peek_next(), pending_item)
        self.assertFalse(bar._begin_crossfade_to_next(3))
        self.assertIs(bar.queue.current, local_item)

    async def test_double_next_cancellation_does_not_reset_new_crossfade_flag(self) -> None:
        import flet_audio as fta
        from services import settings_store

        settings_store.set_fade_seconds(2)
        bar, _calls = self._make_bar()
        items = self._make_files(3)
        bar.queue.set_tracks(items, start_index=0)
        bar._load_and_play_current()
        bar._audio_state = fta.AudioState.PLAYING

        self.assertTrue(bar._begin_crossfade_to_next(2))
        first_task = bar._fade_task
        self.assertTrue(bar._crossfade_triggered)
        self.assertIsNotNone(first_task)

        # Segundo Siguiente inmediato reemplaza la tarea anterior antes de que termine su finally
        bar._on_next_click()
        await asyncio.sleep(0.05)
        self.assertIsNot(bar._fade_task, first_task)
        self.assertTrue(bar._crossfade_triggered)
        bar.release()

    async def test_stream_last_playback_persists_restores_and_respects_sequence_order(self) -> None:
        import flet_audio as fta
        from unittest.mock import patch
        from services import settings_store
        from core.playback import build_stream_playable_track

        settings_store.set_resume_on_open(True)
        bar, _calls = self._make_bar()
        local_item = self._make_files(1)[0]
        stream_tr = Track(
            id="st_res", name="Restorable Stream", artist="Artist", album="Alb",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )
        stream_item = build_stream_playable_track("https://cdn.example/old.opus", stream_tr)
        self.assertIsNotNone(stream_item)
        bar.queue.set_tracks([local_item, stream_item], start_index=1)
        bar._position_ms = 55_000
        bar._persist_playback_state(sync=True)

        saved = settings_store.get_last_playback()
        self.assertEqual(saved.get("position_ms"), 55_000)
        self.assertEqual(len(saved.get("queue_items") or []), 2)
        self.assertEqual(saved.get("current_index"), 1)

        # Restaurar en nueva instancia restaura pista remota como pendiente y resuelve al pulsar Play
        bar2, calls2 = self._make_bar()
        self.assertTrue(bar2.restore_last_playback())
        self.assertEqual(bar2._audio_state, fta.AudioState.PAUSED)
        self.assertIsNotNone(bar2.queue.current)
        self.assertTrue(bar2.queue.current.is_stream)
        self.assertTrue(bar2.queue.current.is_pending)
        self.assertEqual(bar2.position_ms, 55_000)

        with patch(
            "ui.player.bar_playback.resolve_stream_info",
            return_value={"url": "https://cdn.example/fresh.opus", "ext": "webm", "acodec": "opus", "duration_ms": 180_000, "error": ""},
        ):
            bar2._on_play_pause_click()
            await asyncio.sleep(0.05)
        self.assertEqual(bar2.audio.src, "https://cdn.example/fresh.opus")
        self.assertEqual(calls2[-1], (bar2.audio.play, (55_000,)))

        # Orden monótono: una escritura más nueva no se pisa por secuencia vieja
        bar2._position_ms = 12_000
        bar2._persist_playback_state(sync=True)
        stale_seq = bar2._persist_seq
        bar2._position_ms = 80_000
        bar2._persist_playback_state(sync=True)
        self.assertGreater(bar2._persist_seq, stale_seq)
        self.assertEqual(settings_store.get_last_playback().get("position_ms"), 80_000)
        bar2.release()

    async def test_stream_retry_resets_on_fresh_load_and_recovers_mid_track_drop(self) -> None:
        import flet_audio as fta
        from unittest.mock import patch
        from core.playback import build_stream_playable_track

        bar, calls = self._make_bar()
        tr = Track(
            id="st_mid", name="Mid Drop", artist="Artist", album="",
            duration="3:00", img_url="", platform="YouTube Music", duration_ms=180_000,
        )
        initial = build_stream_playable_track("https://cdn.example/v1.opus", tr)
        self.assertIsNotNone(initial)
        bar.queue.set_tracks([initial], start_index=0)
        bar._load_and_play_current()
        bar._position_ms = 45_000

        with patch(
            "ui.player.bar_playback.resolve_stream_info",
            return_value={"url": "https://cdn.example/v2.opus", "ext": "webm", "acodec": "opus", "duration_ms": 180_000, "error": ""},
        ):
            bar._on_state_change(SimpleNamespace(control=bar.audio, state=fta.AudioState.STOPPED))
            await asyncio.sleep(0.05)

        self.assertEqual(bar.audio.src, "https://cdn.example/v2.opus")
        self.assertEqual(calls[-1], (bar.audio.play, (45_000,)))
        self.assertEqual(bar._stream_retry_count, 1)

        # Segundo fallo consecutivo en la misma carga no reintenta en bucle
        calls.clear()
        bar._position_ms = 50_000
        bar._on_state_change(SimpleNamespace(control=bar.audio, state=fta.AudioState.STOPPED))
        await asyncio.sleep(0.02)
        self.assertEqual(bar._audio_state, fta.AudioState.STOPPED)

        # Una carga nueva (_is_retry=False) resetea el contador incluso para el mismo id(track)
        bar._load_and_play_current()
        self.assertEqual(bar._stream_retry_count, 0)
        bar.release()

    def test_pending_stream_promotes_to_local_when_file_appears_on_disk(self) -> None:
        from unittest.mock import patch
        from core.playback import build_pending_stream_track

        bar, _calls = self._make_bar()
        audio_path = self._make_files(1)[0].path
        tr = Track(
            id="prom_1", name="Downloaded Meanwhile", artist="Artist", album="",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000, source_path=audio_path,
        )
        pending = build_pending_stream_track(tr)
        bar.queue.set_tracks([pending], start_index=0)

        with patch("ui.player.bar_playback.resolve_stream_info") as mock_resolve:
            bar._load_and_play_current()
        mock_resolve.assert_not_called()
        self.assertIsNotNone(bar.queue.current)
        self.assertFalse(bar.queue.current.is_stream)
        self.assertEqual(bar.audio.src, audio_path)

    def test_stream_without_download_works_for_platform_and_local_manifest_rows(self) -> None:
        from unittest.mock import MagicMock, patch
        from core.config import LOCAL_LIBRARY_LABEL
        from core.playback import build_playable_for_track, is_streamable_track
        from ui.views.playlist_detail_rows import _can_stream_track, build_detail_track_row

        local_manifest_tr = Track(
            id="man_1", name="Imported Track", artist="Artist", album="",
            duration="3:10", img_url="", platform=LOCAL_LIBRARY_LABEL,
        )
        platform_tr = Track(
            id="plat_1", name="Platform Track", artist="Artist", album="",
            duration="3:10", img_url="", platform="Spotify",
        )
        self.assertTrue(is_streamable_track(local_manifest_tr))
        self.assertIsNotNone(build_playable_for_track(local_manifest_tr, include_remote=True))

        def _fake_view(*, is_local: bool, is_manifest: bool) -> SimpleNamespace:
            return SimpleNamespace(
                _is_local=is_local,
                _is_manifest=is_manifest,
                _has_file_by_id={},
                _selected_ids=set(),
                _selection_mode=False,
                _row_checkboxes={},
                _action_containers={},
                _row_containers={},
                _downloading_track_ids=set(),
                _press_tasks=set(),
                _page_ref=None,
                app_state=object(),
                player_bar=object(),
                _stream_single_track=MagicMock(),
                _download_single_track=MagicMock(),
                _play_single_track=MagicMock(),
                _track_context_actions=lambda *_a, **_kw: [],
                toggle_track_selection=MagicMock(),
            )

        with patch("ui.views.playlist_detail_rows.settings_store.get_stream_without_download", return_value=True):
            for view, tr in (
                (_fake_view(is_local=False, is_manifest=False), platform_tr),
                (_fake_view(is_local=True, is_manifest=True), local_manifest_tr),
            ):
                self.assertTrue(_can_stream_track(view, tr))
                row = build_detail_track_row(view, tr, 1, has_file=False)
                row.on_click(None)
                view._stream_single_track.assert_called_once_with(tr)
                view._download_single_track.assert_not_called()
                action_btn = view._action_containers[id(tr)]
                action_btn.on_click(None)
                view._download_single_track.assert_called_once_with(tr, action_btn)

        with patch("ui.views.playlist_detail_rows.settings_store.get_stream_without_download", return_value=False):
            view = _fake_view(is_local=False, is_manifest=False)
            self.assertFalse(_can_stream_track(view, platform_tr))
            build_detail_track_row(view, platform_tr, 1, has_file=False)
            action_btn = view._action_containers[id(platform_tr)]
            action_btn.on_click(None)
            view._stream_single_track.assert_not_called()
            view._download_single_track.assert_called_once_with(platform_tr, action_btn)

    def test_stream_strategies_prioritize_android_and_verify_plain_get(self) -> None:
        from unittest.mock import patch
        from core.config import YOUTUBE_PLAYER_CLIENT, YTDLP_STREAM_PLAYER_CLIENTS
        from engine.download_search import _stream_strategies, _verify_stream_url

        strats = _stream_strategies(None)
        self.assertEqual(strats[0], (list(YTDLP_STREAM_PLAYER_CLIENTS), None))
        self.assertEqual(strats[1], ([YOUTUBE_PLAYER_CLIENT], None))

        seen_kwargs: list[dict] = []

        class _FakeResp:
            status_code = 200
            def __enter__(self): return self
            def __exit__(self, *a): return False

        class _FakeClient:
            def __init__(self, **_kw): pass
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def stream(self, method, url, **kw):
                seen_kwargs.append({"method": method, "url": url, "kw": kw})
                return _FakeResp()

        with patch("engine.download_search.httpx.Client", _FakeClient):
            self.assertTrue(_verify_stream_url("https://example.com/audio.mp4"))
        self.assertEqual(seen_kwargs[0]["method"], "GET")
        self.assertNotIn("headers", seen_kwargs[0]["kw"])

    def test_insert_next_and_enqueue_track_support_local_and_stream(self) -> None:
        bar, _calls = self._make_bar()
        files = self._make_files(2)
        bar.queue.set_tracks(files, start_index=0)

        stream_next = Track(
            id="s_next", name="Next Stream", artist="Artist", album="",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )
        stream_end = Track(
            id="s_end", name="End Stream", artist="Artist", album="",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )

        self.assertTrue(bar.play_next(stream_next, include_remote=True))
        self.assertTrue(bar.enqueue_track(stream_end, include_remote=True))

        ordered_names = [bar.queue.tracks[i].track.name for i in bar.queue.order]
        # Encolar va tras el bloque «siguiente» recién insertado, no al final de la lista.
        self.assertEqual(
            ordered_names,
            [files[0].track.name, "Next Stream", "End Stream", files[1].track.name],
        )
        # Re-invocar play_next sobre "End Stream" la mueve justo después de la actual
        self.assertTrue(bar.play_next(stream_end, include_remote=True))
        ordered_names_after = [bar.queue.tracks[i].track.name for i in bar.queue.order]
        self.assertEqual(
            ordered_names_after,
            [files[0].track.name, "End Stream", "Next Stream", files[1].track.name],
        )

    def test_queue_panel_shuffle_does_not_freeze_rows_and_skips_rebuild_when_lyrics_or_closed(self) -> None:
        import flet as ft
        from flet.controls.object_patch import ObjectPatch
        from core.playback import build_pending_stream_track
        from ui.player.player_queue import PlayerQueuePanel, QUEUE_RENDER_WINDOW

        bar, _calls = self._make_bar()
        tracks = [
            Track(
                id=f"q_{i}", name=f"Song {i}", artist=f"Artist {i}", album="Alb",
                duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
            )
            for i in range(QUEUE_RENDER_WINDOW + 35)
        ]
        bar.queue.set_tracks([build_pending_stream_track(tr) for tr in tracks], start_index=0)

        panel = PlayerQueuePanel(bar._page_ref, bar)
        panel._is_open = True
        panel._active_tab = "cola"
        panel._queue_dirty = True
        panel.refresh()

        self.assertEqual(len(panel._list_view.controls), QUEUE_RENDER_WINDOW)
        first_rows = list(panel._list_view.controls)

        # Al barajar, las filas nuevas deben tener keys de nueva generación y no quedar _frozen
        bar.queue.set_shuffle(True)
        panel.refresh()
        second_rows = list(panel._list_view.controls)
        ObjectPatch.from_diff(first_rows, second_rows, control_cls=ft.Control)
        self.assertEqual(sum(1 for r in second_rows if getattr(r, "_frozen", False)), 0)

        # Con la pestaña Letra activa, un refresh de cola no debe reconstruir _list_view
        panel.set_tab("letra")
        gen_before = panel._row_gen
        bar.queue.set_shuffle(False)
        panel.refresh()
        self.assertEqual(panel._row_gen, gen_before)
        self.assertTrue(panel._queue_dirty)

        # Al volver a Cola, sí se refresca con la generación nueva
        panel.set_tab("cola")
        self.assertGreater(panel._row_gen, gen_before)
        self.assertFalse(panel._queue_dirty)

        # Con el panel cerrado, tampoco reconstruye
        panel.set_open(False)
        gen_closed = panel._row_gen
        bar.queue.set_shuffle(True)
        panel.refresh()
        self.assertEqual(panel._row_gen, gen_closed)
        bar.release()

    async def test_play_remote_track_opens_manual_review_when_ambiguous(self) -> None:
        from unittest.mock import patch

        bar, _calls = self._make_bar()
        tr = Track(
            id="amb1", name="Ambiguous", artist="Artist", album="",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )
        chosen = Track(
            id="ytpick", name="Ambiguous", artist="Artist", album="",
            duration="3:00", img_url="", platform="YouTube", duration_ms=180_000,
            source_url="https://www.youtube.com/watch?v=abcdefghijk",
        )
        reviewed: list[Track] = []

        async def _fake_review(track_arg, _reason=""):
            reviewed.append(track_arg)
            return chosen

        def _fake_resolve(track_arg):
            if track_arg.id == "amb1":
                return {"url": "", "error": "Ningún resultado coincide", "needs_review": True}
            return {"url": "https://cdn.example/manual.opus", "ext": "webm",
                    "acodec": "opus", "error": ""}

        with (
            patch("ui.player.bar_playback.resolve_stream_info", side_effect=_fake_resolve),
            patch.object(bar, "_open_playback_review", side_effect=_fake_review),
        ):
            ok = await bar.play_remote_track(tr)
        self.assertTrue(ok)
        self.assertEqual(len(reviewed), 1)
        self.assertEqual(reviewed[0].id, "amb1")
        self.assertEqual(bar.audio.src, "https://cdn.example/manual.opus")
        bar.release()

    async def test_stream_prefetch_resolves_upcoming_tracks_in_background(self) -> None:
        from unittest.mock import patch
        from core.playback import build_pending_stream_track

        bar, _calls = self._make_bar()
        local_item = self._make_files(1)[0]
        pending_tracks = [
            Track(
                id=f"pf_{i}", name=f"Next {i}", artist="Artist", album="",
                duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
            )
            for i in range(5)
        ]
        items = [local_item] + [build_pending_stream_track(tr) for tr in pending_tracks]
        bar.queue.set_tracks(items, start_index=0)

        resolved_ids: list[str] = []

        def _fake_resolve(tr):
            resolved_ids.append(tr.id)
            return {
                "url": f"https://cdn.example/{tr.id}.opus",
                "ext": "webm",
                "acodec": "opus",
                "duration_ms": 180_000,
                "error": "",
            }

        with patch("ui.player.bar_playback.resolve_stream_info", side_effect=_fake_resolve):
            bar._schedule_stream_prefetch(delay_s=0)
            self.assertIsNotNone(bar._prefetch_task)
            await bar._prefetch_task

        # Precarga las próximas 4 pistas (pf_0..pf_3) con 2 en paralelo; pf_4 sigue pendiente.
        self.assertEqual(sorted(resolved_ids), ["pf_0", "pf_1", "pf_2", "pf_3"])
        nxt = bar.queue.peek_next()
        self.assertIsNotNone(nxt)
        self.assertFalse(nxt.is_pending)
        self.assertEqual(nxt.path, "https://cdn.example/pf_0.opus")
        for i in range(4):
            self.assertEqual(bar.queue.tracks[i + 1].path, f"https://cdn.example/pf_{i}.opus")
        self.assertTrue(bar.queue.tracks[5].is_pending)
        bar.release()

    async def test_stream_prefetch_cancelled_on_stop(self) -> None:
        from unittest.mock import patch
        from core.playback import build_pending_stream_track

        bar, _calls = self._make_bar()
        local_item = self._make_files(1)[0]
        tr = Track(
            id="pf_cancel", name="Cancel Me", artist="Artist", album="",
            duration="3:00", img_url="", platform="Spotify", duration_ms=180_000,
        )
        bar.queue.set_tracks([local_item, build_pending_stream_track(tr)], start_index=0)

        with patch("ui.player.bar_playback.resolve_stream_info") as mock_resolve:
            bar._schedule_stream_prefetch(delay_s=0.2)
            task = bar._prefetch_task
            self.assertIsNotNone(task)
            bar._stop_playback()
            await asyncio.sleep(0.05)
            self.assertTrue(task.cancelled() or task.done())
            mock_resolve.assert_not_called()
        bar.release()

    def test_smart_shuffle_avoids_consecutive_same_artist(self) -> None:
        import random
        from core.playback import PlayQueue, PlayableTrack

        tracks = []
        for artist in ("Alpha", "Beta", "Gamma"):
            for i in range(4):
                tr = Track(
                    id=f"{artist}_{i}",
                    name=f"Song {i}",
                    artist=artist,
                    album="",
                    duration="3:00",
                    img_url="",
                    platform="Local",
                )
                tracks.append(PlayableTrack(track=tr, path=f"/tmp/{artist}_{i}.mp3", container="mp3", codec="mp3"))

        q = PlayQueue(rng=random.Random(42))
        q.set_tracks(tracks, start_index=0)
        q.set_shuffle(True)
        ordered = q.ordered_tracks()
        self.assertEqual(len(ordered), len(tracks))
        self.assertIs(ordered[0], tracks[0])
        for a, b in zip(ordered, ordered[1:]):
            self.assertNotEqual(a.track.artist, b.track.artist)

    def test_smart_shuffle_groups_variants_of_same_primary_artist(self) -> None:
        # «Kendrick Lamar», «Kendrick Lamar, SZA» y «… feat. …» son el mismo
        # artista principal: sin agruparlos, el inteligente los repetía seguidos.
        from core.playback import PlayQueue, PlayableTrack

        artists = [
            "Kendrick Lamar", "Kendrick Lamar, SZA", "Kendrick Lamar feat. AZ Chike",
            "Arctic Monkeys", "Arctic Monkeys", "The Weeknd", "Michael Jackson",
        ]
        tracks = []
        for i, artist in enumerate(artists):
            tr = Track(
                id=f"pa_{i}", name=f"Song {i}", artist=artist, album="",
                duration="3:00", img_url="", platform="Spotify",
            )
            tracks.append(PlayableTrack(track=tr, path="", container="stream", codec="", is_stream=True))

        def primary(artist: str) -> str:
            return artist.split(",")[0].split(" feat")[0].strip()

        q = PlayQueue(tracks, rng=random.Random(42))
        q.set_shuffle(True)
        ordered = q.ordered_tracks()
        self.assertEqual(len(ordered), len(tracks))
        for a, b in zip(ordered, ordered[1:]):
            self.assertNotEqual(primary(a.track.artist), primary(b.track.artist))

    def test_repeat_all_reshuffles_on_wrap_when_shuffle_on(self) -> None:
        from core.playback import PlayQueue, RepeatMode

        items = [_make_item(i) for i in range(6)]
        q = PlayQueue(
            items, smart_shuffle=False, repeat=RepeatMode.ALL, rng=random.Random(7)
        )
        q.set_shuffle(True)
        first_order = list(q.order)
        for _ in range(len(items) - 1):
            q.next()
        finished = q.current
        upcoming = q.peek_next()
        self.assertIs(upcoming, q.peek_next())
        self.assertIs(q.current, finished)
        self.assertEqual(q.order, first_order)
        wrapped = q.next()
        self.assertIsNotNone(wrapped)
        self.assertIs(wrapped, upcoming)
        self.assertIsNot(wrapped, finished)
        self.assertEqual(sorted(q.order), list(range(len(items))))
        self.assertNotEqual(q.order, first_order)
        self.assertEqual(q.pos, 0)

    def test_shuffle_from_context_applies_smart_setting(self) -> None:
        from core.playback import PlayQueue

        q = PlayQueue(rng=random.Random(3))
        picked = q.shuffle_from_context([_make_item(i) for i in range(4)], smart=False)
        self.assertTrue(q.shuffle)
        self.assertFalse(q.smart_shuffle)
        self.assertIsNotNone(picked)

    def test_ab_repeat_cycle_and_clear_on_track_change(self) -> None:
        bar, _calls = self._make_bar()
        items = self._make_files(2)
        bar.queue.set_tracks(items, start_index=0)
        bar._position_ms = 10_000
        bar._on_ab_repeat_click()
        self.assertEqual(bar._ab_a_ms, 10_000)
        self.assertIsNone(bar._ab_b_ms)
        self.assertEqual(bar._ab_txt.value, "A–")

        bar._position_ms = 25_000
        bar._on_ab_repeat_click()
        self.assertEqual((bar._ab_a_ms, bar._ab_b_ms), (10_000, 25_000))
        self.assertEqual(bar._ab_txt.value, "A–B")

        bar._on_ab_repeat_click()
        self.assertIsNone(bar._ab_a_ms)
        self.assertIsNone(bar._ab_b_ms)
        self.assertEqual(bar._ab_txt.value, "A-B")
        bar.release()


if __name__ == "__main__":
    unittest.main()
