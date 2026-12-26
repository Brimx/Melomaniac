"""tests/test_audit_reproductor.py — Pruebas de regresión de auditoría fase 2 (reproductor)."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import flet as ft
import flet_audio as fta

from core.audio_effects import AudioEffectsConfig
from core.audio_quality import NetworkState
from core.models import Track
from core.playback import (
    PlayableTrack,
    RepeatMode,
    build_stream_playable_track,
    deserialize_playback_item,
    serialize_playback_item,
)


def _make_page() -> SimpleNamespace:
    return SimpleNamespace(
        services=[],
        overlay=[],
        width=1200,
        height=800,
        update=lambda *_a, **_kw: None,
    )


def _make_bar(page: SimpleNamespace | None = None):
    from ui.player.player_bar import PlayerBar

    pg = page or _make_page()
    bar = PlayerBar(pg)
    calls: list[tuple[object, tuple]] = []
    bar._schedule_audio = lambda fn, *args, **kwargs: calls.append((fn, args))  # type: ignore[method-assign]
    return bar, calls


def _make_local_file(tmp: Path, idx: int) -> PlayableTrack:
    p = tmp / f"song_{idx}.mp3"
    p.write_bytes(b"ID3" + b"\x00" * 32)
    tr = Track(
        id=f"loc_{idx}",
        name=f"Saved Title {idx}",
        artist=f"Saved Artist {idx}",
        album="Saved Album",
        duration="3:15",
        img_url="",
        platform="local",
        duration_ms=195_000,
        source_path=str(p),
    )
    return PlayableTrack(
        track=tr,
        path=str(p),
        container="mp3",
        codec="mp3",
        duration_ms=195_000,
        bitrate_kbps=320,
        sample_rate=44100,
    )


class TestAuditReproductor(unittest.IsolatedAsyncioTestCase):
    async def test_14_restore_large_local_queue_avoids_sync_mutagen(self) -> None:
        from services import settings_store

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            items = [_make_local_file(tmp, i) for i in range(5)]
            serialized = [serialize_playback_item(it) for it in items]
            # La serialización debe conservar metadatos básicos para restaurar sin Mutagen.
            self.assertEqual(serialized[0]["name"], "Saved Title 0")
            self.assertEqual(serialized[0]["artist"], "Saved Artist 0")
            self.assertEqual(serialized[0]["duration_ms"], 195_000)

            settings_store.set_resume_on_open(True)
            settings_store.set_last_playback({
                "path": items[0].path,
                "position_ms": 12_000,
                "queue_paths": [it.path for it in items],
                "current": serialized[0],
                "queue_items": serialized,
                "current_index": 0,
            })

            bar, _ = _make_bar()
            # Durante la restauración síncrona no debe invocarse lectura Mutagen en el hilo de UI.
            with patch(
                "engine.audio_metadata.read_stream_info",
                side_effect=AssertionError("sync mutagen read_stream_info on UI thread"),
            ), patch(
                "engine.parsers.build_local_tracks",
                side_effect=AssertionError("sync mutagen build_local_tracks on UI thread"),
            ), patch.object(bar, "_spawn_ui_task", side_effect=lambda coro: coro.close()):
                self.assertTrue(bar.restore_last_playback())

            self.assertEqual(len(bar.queue.tracks), 5)
            self.assertEqual(bar.queue.current.track.name, "Saved Title 0")
            self.assertEqual(bar.queue.current.track.artist, "Saved Artist 0")
            self.assertEqual(bar.queue.current.duration_ms, 195_000)

            # deserialize_playback_item(probe_file=False) tampoco debe tocar Mutagen.
            with patch(
                "engine.audio_metadata.read_stream_info",
                side_effect=AssertionError("sync mutagen"),
            ):
                pt = deserialize_playback_item(serialized[1], probe_file=False)
                self.assertIsNotNone(pt)
                self.assertEqual(pt.track.name, "Saved Title 1")
            bar.release()

    async def test_15_corrupt_file_and_second_stream_drop_skip_and_prev_reloads(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            local_a = _make_local_file(tmp, 1)
            local_b = _make_local_file(tmp, 2)

            # Caso A1: archivo local dañado (STOPPED inesperado desde PLAYING) avisa y salta.
            bar, _ = _make_bar()
            bar.queue.set_tracks([local_a, local_b], start_index=0)
            bar._audio_state = fta.AudioState.PLAYING
            bar._position_ms = 0
            bar._duration_ms = 195_000
            with patch.object(bar, "_skip_unresolvable") as skip_mock:
                bar._on_state_change(SimpleNamespace(state=fta.AudioState.STOPPED))
                skip_mock.assert_called_once()
            bar.release()

            # Caso A2: segundo corte de stream (_stream_retry_count >= 1) avisa y salta.
            bar2, _ = _make_bar()
            st_tr = Track(
                id="st1", name="Stream A", artist="Art", album="", duration="3:00",
                img_url="", platform="YouTube Music", duration_ms=180_000,
            )
            st_item = build_stream_playable_track("https://cdn.example/a.opus", st_tr)
            self.assertIsNotNone(st_item)
            bar2.queue.set_tracks([st_item, local_b], start_index=0)
            bar2._audio_state = fta.AudioState.PLAYING
            bar2._expected_playing_stream = st_item
            bar2._stream_retry_count = 1
            bar2._position_ms = 40_000
            bar2._duration_ms = 180_000
            with patch.object(bar2, "_skip_unresolvable") as skip_mock2:
                bar2._on_state_change(SimpleNamespace(state=fta.AudioState.STOPPED))
                skip_mock2.assert_called_once()
            bar2.release()

            # Caso B: tras STOPPED, pulsar ⏮ (>3s) recarga con _load_and_play_current(seek_ms=0)
            # en lugar de dejar PLAYING llamando resume() en silencio.
            bar3, _ = _make_bar()
            bar3.queue.set_tracks([local_a], start_index=0)
            bar3._audio_state = fta.AudioState.STOPPED
            bar3._position_ms = 15_000
            with patch.object(bar3, "_load_and_play_current") as load_mock:
                bar3._on_prev_click()
                load_mock.assert_called_once_with(seek_ms=0)
            bar3.release()

    def test_16_invalidate_stream_cache_removes_all_qualities(self) -> None:
        from engine import download_search as ds

        tr = Track(
            id="dQw4w9WgXcQ", name="Song", artist="Artist", album="", duration="3:30",
            img_url="", platform="YouTube Music", duration_ms=210_000,
            source_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        ds.clear_stream_cache()
        vid = ds._youtube_video_id(tr)
        for q in ("high", "medium", "low"):
            key = ds._stream_cache_key(tr, vid, q)
            ds._put_cached_stream(key, {"url": f"https://cdn.example/{q}.opus"})
            self.assertIsNotNone(ds._get_cached_stream(key))

        ds.invalidate_stream_cache(tr)

        for q in ("high", "medium", "low"):
            key = ds._stream_cache_key(tr, vid, q)
            self.assertIsNone(ds._get_cached_stream(key), msg=f"quality={q} was not invalidated")

    def test_17_queue_panel_indicates_and_expands_beyond_render_window(self) -> None:
        from ui.player.player_queue import QUEUE_RENDER_WINDOW, PlayerQueuePanel

        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            items = [_make_local_file(tmp, i) for i in range(QUEUE_RENDER_WINDOW + 25)]
            page = _make_page()
            bar, _ = _make_bar(page)
            bar.queue.set_tracks(items, start_index=0)

            panel = PlayerQueuePanel(page, bar)
            panel._is_open = True
            panel._active_tab = "cola"
            panel._queue_dirty = True
            panel._refresh_queue_view(update=False)

            self.assertEqual(len(panel._list_view.controls), QUEUE_RENDER_WINDOW)
            self.assertTrue(hasattr(panel, "_show_more_btn"))
            self.assertTrue(panel._show_more_btn.visible)

            # Pulsar "Mostrar más" amplía la ventana y muestra las pistas restantes.
            panel._on_show_more_click(None)
            self.assertEqual(len(panel._list_view.controls), QUEUE_RENDER_WINDOW + 24)
            self.assertFalse(panel._show_more_btn.visible)
            bar.release()

    def test_18_repeat_click_disables_autoplay_indicator(self) -> None:
        bar, _ = _make_bar()
        bar.autoplay = True
        bar.queue.repeat = RepeatMode.OFF
        self.assertTrue(bar._effective_autoplay())

        with patch("services.settings_store.set_repeat"), patch("services.settings_store.set_autoplay"):
            bar._on_repeat_click()

        self.assertEqual(bar.queue.repeat, RepeatMode.ALL)
        self.assertFalse(bar._effective_autoplay())
        bar.release()

    async def test_48_media3_release_executes_native_release(self) -> None:
        from services.media3_audio_backend import Media3AudioBackend

        released = asyncio.Event()

        class _FakeMedia3Control:
            async def release(self) -> None:
                released.set()

        tasks: list[asyncio.Task] = []

        def _run_task(fn, *args, **kwargs):
            tasks.append(asyncio.get_running_loop().create_task(fn(*args, **kwargs)))

        page = SimpleNamespace(overlay=[], run_task=_run_task, update=lambda: None)
        backend = Media3AudioBackend(page, control=_FakeMedia3Control())
        backend.release()
        if tasks:
            await asyncio.gather(*tasks)
        self.assertTrue(released.is_set(), "Native Media3Audio.release() was never awaited")

    async def test_59_fast_track_switch_to_cached_cover_does_not_apply_stale_color(self) -> None:
        bar, _ = _make_bar()
        gate = asyncio.Event()
        applied: list[tuple[str, str] | None] = []
        orig_apply = bar._apply_bar_ambient

        def _spy_apply(pair, **kwargs):
            applied.append(pair)
            return orig_apply(pair, **kwargs)

        bar._apply_bar_ambient = _spy_apply  # type: ignore[method-assign]
        bar._ambient_cache["https://img/cached_b.jpg"] = ("#112233", "#223344")

        def _slow_extract(src, max_y=0.28):
            # Simula extracción lenta de portada A
            import time
            time.sleep(0.05)
            return ("#aa0000", "#bb0000")

        with patch("ui.player.cover_art.resolve_local_cover", return_value="fake_a.jpg"), \
                patch("ui.player.cover_art.extract_ambient_pair", side_effect=_slow_extract):
            # 1) Empieza pista A (no cacheada)
            bar._refresh_bar_ambient("https://img/uncached_a.jpg", has_track=True, playing=True)
            # 2) Cambia rápido a pista B (cacheada) antes de que termine A
            bar._refresh_bar_ambient("https://img/cached_b.jpg", has_track=True, playing=True)
            # 3) Espera a que termine el worker de A
            await asyncio.sleep(0.12)

        self.assertEqual(applied[-1], ("#112233", "#223344"))
        self.assertEqual(bar._ambient_loaded_url, "https://img/cached_b.jpg")
        bar.release()

    def test_62_reset_eq_preserves_audio_output_device(self) -> None:
        from ui.dialogs.audio_effects_dialog import open_audio_effects_dialog

        page = _make_page()
        applied: list[AudioEffectsConfig] = []
        current_cfg = AudioEffectsConfig(
            eq_enabled=True,
            eq_preset="rock",
            speed=1.35,
            audio_device="wasapi/{headphones-123}",
        )

        class _FakeAudio:
            def apply_effects(self, cfg):
                pass

            def list_audio_devices(self):
                return [("auto", "Auto"), ("wasapi/{headphones-123}", "Headphones")]

        bar = SimpleNamespace(
            audio=_FakeAudio(),
            _audio_popover=None,
            _ab_a_ms=None,
            _ab_b_ms=None,
            get_audio_effects=lambda: current_cfg,
            apply_audio_effects=lambda cfg, persist=True: applied.append(cfg),
        )

        popover = open_audio_effects_dialog(page, bar)
        self.assertIsNotNone(popover)
        card = popover._card_ref
        header = card.content.controls[0]
        # El penúltimo control del header es el botón de restablecer (ARROWS_CLOCKWISE)
        reset_btn = header.controls[-2]
        reset_btn.on_click(None)

        self.assertTrue(applied)
        new_cfg = applied[-1]
        self.assertFalse(new_cfg.eq_enabled)
        self.assertEqual(new_cfg.speed, 1.0)
        self.assertEqual(new_cfg.audio_device, "wasapi/{headphones-123}")

    async def test_64_similar_offline_and_translate_error_notify_user(self) -> None:
        from services.lyrics import LyricsResult, LyricsTranslation
        from ui.player.lyrics_pane import LyricsPane
        from ui.player.scene_actions import _show_similar_tracks

        # Parte A: Similares sin red notifica sin conexión, no "vacía".
        with tempfile.TemporaryDirectory() as td:
            tmp = Path(td)
            seed = _make_local_file(tmp, 1)
            page = _make_page()
            bar, _ = _make_bar(page)
            bar.queue.set_tracks([seed], start_index=0)
            scene = SimpleNamespace(_page_ref=page, player_bar=bar)
            notices: list[tuple[str, str]] = []

            async def _fake_similar(_item):
                return []

            bar.similar_tracks = _fake_similar  # type: ignore[method-assign]
            with patch(
                "services.network_state.current_network_state",
                return_value=NetworkState(transport="none", metered=False, connected=False),
            ), patch(
                "ui.components.widgets.notify",
                side_effect=lambda _pg, msg, kind="info", **_kw: notices.append((str(msg), str(kind))),
            ):
                _show_similar_tracks(scene, seed)
                await asyncio.sleep(0.05)

            self.assertTrue(notices, "Expected offline notification for similar tracks")
            self.assertNotIn("No hay pistas similares", notices[-1][0])
            self.assertNotIn("player.radio.empty", notices[-1][0])

            # Parte B: Traducir letra que devuelve error notifica al usuario.
            pane = LyricsPane(page, bar, initially_visible=True)
            pane._result = LyricsResult(plain_text="Hello world\nSecond line", source="lrclib")
            tr_notices: list[tuple[str, str]] = []
            fake_svc = SimpleNamespace(
                translate_lyrics_lines=lambda _lines, _lang: LyricsTranslation(
                    lines=[], target_lang="es", error="ConnectionError"
                )
            )
            with patch("ui.player.lyrics_pane._import_lyrics_service", return_value=fake_svc), \
                    patch(
                        "ui.components.widgets.notify",
                        side_effect=lambda _pg, msg, kind="info", **_kw: tr_notices.append((str(msg), str(kind))),
                    ):
                pane._on_translate_click()
                await asyncio.sleep(0.05)

            self.assertFalse(pane._translating)
            self.assertTrue(tr_notices, "Expected user notification when lyrics translation fails")
            bar.release()


if __name__ == "__main__":
    unittest.main()
