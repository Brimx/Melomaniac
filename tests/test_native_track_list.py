"""Pruebas completas para la extensión nativa flet_track_list y la caché de miniaturas en disco."""

from __future__ import annotations

import asyncio
import base64
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft
import msgpack
from PIL import Image

from core.library_models import PlaylistSummary
from core.models import PlaylistMeta, Track

_EXT_DIR = str(Path(__file__).resolve().parents[1] / "extensions" / "flet_track_list")


def _with_extension_on_path():
    """Context manager que expone ``extensions/flet_track_list`` sin contaminar otros tests."""
    from contextlib import contextmanager

    @contextmanager
    def _cm():
        added = _EXT_DIR not in sys.path
        if added:
            sys.path.insert(0, _EXT_DIR)
        try:
            yield
        finally:
            if added and _EXT_DIR in sys.path:
                sys.path.remove(_EXT_DIR)
            for mod in [k for k in sys.modules if k == "flet_track_list" or k.startswith("flet_track_list.")]:
                sys.modules.pop(mod, None)

    return _cm()


def _make_jpeg_data_uri(seed: int, size: int = 96) -> str:
    img = Image.new("RGB", (size, size), ((seed * 37) % 256, (seed * 73) % 256, (seed * 19) % 256))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _fake_page(*, width: float = 390.0, height: float = 844.0, android: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        width=width,
        height=height,
        platform=ft.PagePlatform.ANDROID if android else ft.PagePlatform.LINUX,
        overlay=[],
        controls=[],
        services=[],
        update=MagicMock(),
        run_task=lambda coro, *a, **kw: asyncio.ensure_future(coro(*a, **kw)),
    )


def _make_tracks(count: int, *, local_albums: int = 0) -> list[Track]:
    uris = [_make_jpeg_data_uri(i) for i in range(local_albums)] if local_albums else []
    out: list[Track] = []
    for i in range(count):
        img = uris[i % local_albums] if uris else f"https://cdn.example.test/art/{i % 50}.jpg"
        out.append(
            Track(
                id=f"tr_{i}",
                name=f"Cancion {i}",
                artist=f"Artista {i % 25}",
                album=f"Album {i % 15}",
                duration=f"{2 + (i % 4)}:{(i * 7) % 60:02d}",
                duration_ms=180_000 + i * 1000,
                img_url=img,
                platform="Local" if uris else "Spotify",
                is_explicit=(i % 7 == 0),
                source_path=f"/tmp/fake_{i}.m4a" if uris else None,
            )
        )
    return out


class TestDiskThumbCacheForAndroid(unittest.TestCase):
    def test_deduplicates_by_content_invalidates_on_change_and_prunes(self) -> None:
        from services import cover_cache

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cache_dir = tmp_path / "cover_cache"
            thumb_dir = cache_dir / "thumbs"
            index_json = cache_dir / "index.json"
            with (
                patch.object(cover_cache, "CACHE_DIR", cache_dir),
                patch.object(cover_cache, "THUMB_CACHE_DIR", thumb_dir),
                patch.object(cover_cache, "INDEX_JSON", index_json),
                patch.object(cover_cache, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
            ):
                cover_cache._THUMB_PATH_MEMO.clear()
                cover_cache._INDEX_MEMO = None

                uri_a = _make_jpeg_data_uri(1)
                uri_b = _make_jpeg_data_uri(2)

                # Misma portada en 10 pistas -> 1 solo archivo en disco.
                paths = {cover_cache.ensure_local_thumb_file(uri_a) for _ in range(10)}
                self.assertEqual(len(paths), 1)
                path_a = next(iter(paths))
                self.assertTrue(Path(path_a).is_file())
                self.assertTrue(path_a.endswith(".jpg"))
                self.assertEqual(len(list(thumb_dir.iterdir())), 1)

                # Portada cambiada -> nuevo nombre content-addressed (invalida caché FileImage).
                path_b = cover_cache.ensure_local_thumb_file(uri_b)
                self.assertNotEqual(path_a, path_b)
                self.assertTrue(Path(path_b).is_file())

                # Entradas inválidas o corruptas nunca lanzan excepción.
                self.assertEqual(cover_cache.ensure_local_thumb_file(""), "")
                self.assertEqual(cover_cache.ensure_local_thumb_file("https://example.com/a.jpg"), "")
                self.assertEqual(cover_cache.ensure_local_thumb_file("data:image/jpeg;base64,!!!"), "")

                # resolve_native_thumb: remota no cacheada, remota cacheada y archivo local.
                self.assertEqual(
                    cover_cache.resolve_native_thumb("https://cdn.test/x.jpg"),
                    ("", "https://cdn.test/x.jpg"),
                )
                # Registrar URL remota en índice de cover_cache -> devuelve (file, url) con fallback.
                cached_remote = cache_dir / "remote_cached.jpg"
                cached_remote.write_bytes(Path(path_a).read_bytes())
                url_remote = "https://cdn.test/cached.jpg"
                cover_cache._index_save({
                    cover_cache._hash_url(url_remote): {
                        "url": url_remote,
                        "local_path": str(cached_remote),
                        "cached_at": "2026-12-26T00:00:00Z",
                    }
                })
                self.assertEqual(
                    cover_cache.resolve_native_thumb(url_remote),
                    (str(cached_remote), url_remote),
                )

                # Crear .tmp huérfano y 3 miniaturas más, luego podar a max_files=2.
                (thumb_dir / ".orphan.tmp").write_bytes(b"tmp")
                for seed in (3, 4, 5):
                    p = Path(cover_cache.ensure_local_thumb_file(_make_jpeg_data_uri(seed)))
                    os.utime(p, (time.time() + seed, time.time() + seed))
                # Hacer path_a y path_b las más antiguas.
                os.utime(path_a, (1000.0, 1000.0))
                os.utime(path_b, (2000.0, 2000.0))

                removed = cover_cache.prune_thumb_cache(max_files=2, max_bytes=10 * 1024 * 1024)
                self.assertEqual(removed, 3)
                remaining = [p.name for p in thumb_dir.iterdir()]
                self.assertEqual(len(remaining), 2)
                self.assertFalse(Path(path_a).exists())
                self.assertFalse(Path(path_b).exists())
                self.assertFalse((thumb_dir / ".orphan.tmp").exists())


class TestNativeTrackListControlAndPlaylistDetail(unittest.TestCase):
    def test_flet_event_types_serialization_and_lightweight_state_patch(self) -> None:
        from flet.controls.control_event import get_event_field_type
        from flet.controls.object_patch import ObjectPatch
        from flet.messaging.protocol import configure_encode_object_for_msgpack
        from services import cover_cache
        from ui.views import playlist_detail_native

        with _with_extension_on_path():
            from flet_track_list import NativeTrackList

            nl = NativeTrackList()
            for field in ("on_row_tap", "on_row_long_press", "on_row_action", "on_row_menu", "on_row_swipe"):
                get_event_field_type(nl, field)

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                thumb_dir = tmp_path / "cover_cache" / "thumbs"
                with (
                    patch.object(cover_cache, "CACHE_DIR", tmp_path / "cover_cache"),
                    patch.object(cover_cache, "THUMB_CACHE_DIR", thumb_dir),
                    patch.object(cover_cache, "INDEX_JSON", tmp_path / "cover_cache" / "index.json"),
                    patch.object(cover_cache, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
                ):
                    cover_cache._THUMB_PATH_MEMO.clear()
                    tracks = _make_tracks(500, local_albums=25)
                    t0 = time.perf_counter()
                    thumb_map = playlist_detail_native.materialize_native_thumbs(tracks)
                    items = playlist_detail_native.build_native_items(
                        tracks,
                        {id(tr): True for tr in tracks},
                        thumb_map,
                    )
                    nl = NativeTrackList(
                        header=ft.Container(content=ft.Text("Playlist local 500")),
                        sub_header=ft.Container(content=ft.Text("Header columnas")),
                        items=items,
                        theme=playlist_detail_native.build_native_theme_tokens(),
                        item_extent=64.0,
                        cache_extent=512.0,
                        expand=True,
                    )
                    patch_obj, added, _removed = ObjectPatch.from_diff(
                        None, nl, control_cls=ft.BaseControl
                    )
                    payload = msgpack.packb(
                        patch_obj.to_message(),
                        default=configure_encode_object_for_msgpack(ft.BaseControl),
                        use_bin_type=True,
                    )
                    elapsed_ms = (time.perf_counter() - t0) * 1000.0

                    # 25 álbumes -> 25 archivos en disco, 0 base64 en el payload Flet!
                    self.assertEqual(len(list(thumb_dir.iterdir())), 25)
                    self.assertNotIn(b"data:image/", payload)
                    self.assertIn(b"NativeTrackList", payload)
                    # Menos de 10 controles totales (vs 10.502 en rc3) y < 180 KB (vs 3,53 MB en rc3).
                    self.assertLess(len(added), 10)
                    self.assertLess(len(payload), 180 * 1024)
                    self.assertLess(elapsed_ms, 1500.0)

    def test_playlist_detail_uses_native_list_on_android_and_listview_on_desktop(self) -> None:
        from services import cover_cache
        from ui.views import playlist_detail_native
        from ui.views.playlist_detail_view import PlaylistDetailView

        tracks = _make_tracks(120, local_albums=5)
        summary = PlaylistSummary(
            platform="Spotify",
            id="pl_native_1",
            name="Playlist grande",
            track_count=len(tracks),
        )
        meta = PlaylistMeta(name=summary.name, source_total=len(tracks), read_complete=True)

        with _with_extension_on_path():
            # Escritorio: _native_list es None, mantiene ListView normal.
            desktop_page = _fake_page(width=1280.0, height=800.0, android=False)
            with patch("core.platform._android_runtime", False):
                desk_view = PlaylistDetailView(
                    desktop_page,
                    summary,
                    service=SimpleNamespace(),
                    on_back=lambda: None,
                    loader=lambda: asyncio.sleep(0, result=(meta, list(tracks))),
                )
                self.assertIsNone(desk_view._native_list)

            # Android: monta NativeTrackList con todas las pistas virtualizadas, selección y menú.
            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                thumb_dir = tmp_path / "cover_cache" / "thumbs"
                with (
                    patch.object(cover_cache, "CACHE_DIR", tmp_path / "cover_cache"),
                    patch.object(cover_cache, "THUMB_CACHE_DIR", thumb_dir),
                    patch.object(cover_cache, "INDEX_JSON", tmp_path / "cover_cache" / "index.json"),
                    patch.object(cover_cache, "ensure_config_dir", lambda: tmp_path.mkdir(exist_ok=True)),
                    patch("ui.views.playlist_detail_native.show_context_menu") as show_menu_mock,
                ):
                    cover_cache._THUMB_PATH_MEMO.clear()
                    android_page = _fake_page(width=390.0, height=844.0, android=True)
                    played: list[tuple[Track, int]] = []
                    downloaded: list[Track] = []
                    app_state = SimpleNamespace(
                        download_state=None,
                        download_tracks=MagicMock(return_value=None),
                    )

                    async def _run() -> None:
                        view = PlaylistDetailView(
                            android_page,
                            summary,
                            service=SimpleNamespace(),
                            app_state=app_state,
                            on_back=lambda: None,
                            loader=lambda: asyncio.sleep(0, result=(meta, list(tracks))),
                        )
                        self.assertIsNotNone(view._native_list)
                        # Header vive únicamente en _native_list, no duplicado en _list_view.
                        self.assertEqual(view._list_view.controls, [])
                        self.assertIs(view._native_list.header, view._detail_header)

                        await view.reload()
                        self.assertEqual(len(view._native_list.items), 120)
                        self.assertIs(view._native_list.sub_header, view._tracks_header)
                        self.assertTrue(view._native_list.items[0]["f"].endswith(".jpg"))

                        # Tap en fila con archivo reproduce la pista.
                        view._has_file_by_id[id(tracks[3])] = True
                        view._play_single_track = lambda tr, idx: played.append((tr, idx))
                        view._download_single_track = lambda tr, _ic: downloaded.append(tr)
                        view._native_list.on_row_tap(SimpleNamespace(data={"index": 3, "id": str(id(tracks[3]))}))
                        self.assertEqual(len(played), 1)
                        self.assertIs(played[0][0], tracks[3])
                        self.assertEqual(played[0][1], 4)

                        # Acción de fila sin archivo dispara descarga; con archivo reproduce.
                        view._has_file_by_id[id(tracks[2])] = False
                        tracks[2].source_path = None
                        view._native_list.on_row_action(SimpleNamespace(data={"index": 2}))
                        self.assertEqual(downloaded, [tracks[2]])

                        # Menú ⋮ abre show_context_menu con «Descargar canción» habilitada.
                        view._native_list.on_row_menu(SimpleNamespace(data={"index": 2, "x": 340.0, "y": 210.0}))
                        show_menu_mock.assert_called_once()
                        actions_factory = show_menu_mock.call_args.args[1]
                        actions = actions_factory()
                        dl_actions = [a for a in actions if "Descargar" in a.label or "Download" in a.label]
                        self.assertTrue(dl_actions)
                        self.assertFalse(dl_actions[0].disabled)

                        # Selección múltiple actualiza selected_ids sin reconstruir items.
                        items_ref = view._native_list.items
                        view.set_selection_mode(True)
                        self.assertTrue(view._native_list.selection_mode)
                        view._native_list.on_row_tap(SimpleNamespace(data={"index": 5}))
                        self.assertEqual(view._native_list.selected_ids, [str(id(tracks[5]))])
                        view.select_all(True)
                        self.assertEqual(len(view._native_list.selected_ids), 120)
                        self.assertIs(view._native_list.items, items_ref)
                        view.set_selection_mode(False)
                        self.assertFalse(view._native_list.selection_mode)
                        self.assertEqual(view._native_list.selected_ids, [])

                        # Descargando -> descargada sincroniza downloading_ids y downloaded_ids.
                        view._mark_tracks_downloading([tracks[2]])
                        self.assertIn(str(id(tracks[2])), view._native_list.downloading_ids)
                        fake_audio = tmp_path / "downloaded.m4a"
                        fake_audio.write_bytes(b"audio")
                        tracks[2].source_path = str(fake_audio)
                        view._apply_downloaded_tracks([tracks[2]])
                        self.assertNotIn(str(id(tracks[2])), view._native_list.downloading_ids)
                        self.assertIn(str(id(tracks[2])), view._native_list.downloaded_ids)

                        # Búsqueda filtra items y sin resultados muestra _filter_empty_box.
                        view._search_query = "Cancion 119"
                        view._render_visible_tracks(update_ui=False)
                        self.assertEqual(len(view._native_list.items), 1)
                        view._search_query = "no-existe-zzz"
                        view._render_visible_tracks(update_ui=False)
                        self.assertEqual(view._native_list.items, [])
                        self.assertIs(view._native_list.sub_header, view._filter_empty_box)

                    asyncio.run(_run())

    def test_haptics_preference_reaches_dart(self) -> None:
        from ui.views import playlist_detail_native

        with _with_extension_on_path(), patch("core.platform._android_runtime", False):
            page = _fake_page()
            view = SimpleNamespace(_page_ref=page)
            with patch("services.settings_store.get_haptic_feedback", return_value=False):
                view._native_list = playlist_detail_native.create_native_track_list(view)
                self.assertFalse(view._native_list.haptics_enabled)
            with patch("services.settings_store.get_haptic_feedback", return_value=True):
                playlist_detail_native.sync_native_prefs(view, update_ui=False)
            self.assertTrue(view._native_list.haptics_enabled)

    def _swipe_view(self, **overrides):
        from ui.views import playlist_detail_native

        tracks = _make_tracks(4)
        for tr in tracks:
            tr.source_path = None
        view = SimpleNamespace(
            _page_ref=_fake_page(),
            _selection_mode=False,
            _native_tracks=tracks,
            _has_file_by_id={},
            player_bar=SimpleNamespace(),
            _enqueue_single_track=MagicMock(),
            _toggle_favorite_track=MagicMock(),
            _stream_single_track=MagicMock(),
        )
        view.__dict__.update(overrides)
        view._native_list = playlist_detail_native.create_native_track_list(view)
        return view, tracks

    def _swipe(self, view, **data) -> None:
        view._native_list.on_row_swipe(SimpleNamespace(data=data))

    def test_row_swipe_routes_by_id_not_by_stale_index(self) -> None:
        with _with_extension_on_path(), patch("core.platform._android_runtime", False), patch(
            "services.settings_store.get_swipe_actions", return_value=True
        ), patch("services.settings_store.get_stream_without_download", return_value=True):
            view, tracks = self._swipe_view()
            self.assertTrue(view._native_list.swipe_enabled)
            self.assertTrue(view._native_list.swipe_queue_label)
            self.assertTrue(view._native_list.swipe_favorite_label)
            # El índice apunta a otra pista: manda el id.
            self._swipe(view, index=0, id=str(id(tracks[2])), action="queue")
            view._enqueue_single_track.assert_called_once_with(tracks[2])
            view._toggle_favorite_track.assert_not_called()
            self._swipe(view, index=3, id=str(id(tracks[1])), action="favorite")
            view._toggle_favorite_track.assert_called_once_with(tracks[1])
            # Id desconocido: no cae en la pista del índice.
            self._swipe(view, index=0, id="999", action="queue")
            view._enqueue_single_track.assert_called_once()

    def test_events_reach_python_through_the_real_flet_dispatch(self) -> None:
        """Lo que envía Dart, con el despacho de Flet: un mapa perdía los datos de la fila."""
        import asyncio
        import json

        dart = (Path(_EXT_DIR) / "flutter/flet_track_list/lib/src/track_list.dart").read_text(encoding="utf-8")
        self.assertEqual(dart.count("triggerEvent("), 1)
        self.assertIn("triggerEvent(name, jsonEncode(data))", dart)

        with _with_extension_on_path(), patch("core.platform._android_runtime", False), patch(
            "services.settings_store.get_swipe_actions", return_value=True
        ), patch("services.settings_store.get_stream_without_download", return_value=True), patch(
            "ui.views.playlist_detail_native.show_context_menu"
        ) as menu:
            view, tracks = self._swipe_view()
            native = view._native_list
            page = SimpleNamespace(session=SimpleNamespace(index={}, after_event=lambda *_a: asyncio.sleep(0)))
            with patch.object(type(native), "page", new=property(lambda _self: page)):
                def send(name: str, **data) -> None:
                    asyncio.run(native._trigger_event(name, json.dumps(data)))

                send("row_swipe", index=0, id=str(id(tracks[2])), action="queue")
                view._enqueue_single_track.assert_called_once_with(tracks[2])
                send("row_swipe", index=0, id=str(id(tracks[1])), action="favorite")
                view._toggle_favorite_track.assert_called_once_with(tracks[1])
                send("row_menu", index=1, id=str(id(tracks[1])), x=378.0, y=50.0)
                self.assertEqual(menu.call_args.kwargs["title"], tracks[1].name)
                menu.reset_mock()
                send("row_long_press", index=2, id=str(id(tracks[2])), x=200.0, y=160.0)
                self.assertEqual(menu.call_args.kwargs["title"], tracks[2].name)

    def test_tap_streams_remote_tracks_and_plays_local_ones(self) -> None:
        """Tocar siempre buscaba el archivo: en playlists remotas salía «no encontrado en disco»."""
        import json
        import tempfile

        with _with_extension_on_path(), patch("core.platform._android_runtime", False), patch(
            "services.settings_store.get_stream_without_download", return_value=True
        ) as stream, tempfile.NamedTemporaryFile(suffix=".mp3") as audio:
            view, tracks = self._swipe_view(
                _play_single_track=MagicMock(), _download_single_track=MagicMock(),
                player_bar=SimpleNamespace(play_remote_track=MagicMock(), play_tracks=MagicMock()),
            )

            def tap(i: int) -> None:
                view._native_list.on_row_tap(
                    SimpleNamespace(data=json.dumps({"index": i, "id": str(id(tracks[i]))}))
                )

            tap(1)
            view._stream_single_track.assert_called_once_with(tracks[1])
            view._play_single_track.assert_not_called()

            tracks[2].source_path = audio.name
            tap(2)
            view._play_single_track.assert_called_once_with(tracks[2], 3)

            # Sin streaming ni archivo se descarga, igual que en escritorio.
            stream.return_value = False
            tap(3)
            view._download_single_track.assert_called_once_with(tracks[3], None)

    def test_compact_header_follows_native_scroll(self) -> None:
        import json

        with _with_extension_on_path(), patch("core.platform._android_runtime", False):
            view, _tracks = self._swipe_view()
            native = view._native_list
            from ui.views.playlist_sticky_bar import PlaylistStickyBar

            view._sticky_bar = PlaylistStickyBar("Mix", lambda _e: None, lambda _e: None)
            self.assertGreater(native.sticky_threshold, 0)
            self.assertFalse(view._sticky_bar.visible)
            for past in (True, False):
                native.on_scroll_past(SimpleNamespace(data=json.dumps({"past": past})))
                self.assertEqual(view._sticky_bar.visible, past)

    def test_row_swipe_unavailable_track_setting_off_and_selection_mode(self) -> None:
        with _with_extension_on_path(), patch("core.platform._android_runtime", False), patch(
            "ui.views.playlist_detail_native.notify"
        ) as notify_mock:
            with patch("services.settings_store.get_swipe_actions", return_value=True), patch(
                "services.settings_store.get_stream_without_download", return_value=False
            ):
                view, tracks = self._swipe_view()
                self._swipe(view, id=str(id(tracks[0])), action="queue")
                view._enqueue_single_track.assert_not_called()
                self.assertEqual(notify_mock.call_args.kwargs, {"kind": "error"})
                view._selection_mode = True
                self._swipe(view, id=str(id(tracks[0])), action="favorite")
                view._toggle_favorite_track.assert_not_called()
            with patch("services.settings_store.get_swipe_actions", return_value=False):
                view, tracks = self._swipe_view()
                self.assertFalse(view._native_list.swipe_enabled)
                self._swipe(view, id=str(id(tracks[0])), action="favorite")
                view._toggle_favorite_track.assert_not_called()

    def test_swipe_favorite_uses_store_and_notifies(self) -> None:
        from ui.views.playlist_detail_view import PlaylistDetailView

        track = _make_tracks(1)[0]
        view = SimpleNamespace(_page_ref=None, player_bar=SimpleNamespace(_sync_ui=MagicMock()))
        with patch("services.favorites_store.toggle_favorite_track", return_value=True) as toggle, patch(
            "ui.views.playlist_detail_view.notify"
        ) as notify_mock:
            PlaylistDetailView._toggle_favorite_track(view, track)
        toggle.assert_called_once_with(track)
        view.player_bar._sync_ui.assert_called_once()
        self.assertIn(track.name, notify_mock.call_args.args[1])

    def test_theme_tokens_track_runtime_theme_changes(self) -> None:
        from ui.theme import tokens
        from ui.views.playlist_detail_native import build_native_theme_tokens

        prev_bg = tokens.BG_HOVER
        prev_txt = tokens.TEXT_PRIMARY
        try:
            tokens.BG_HOVER = "#FFECE6D8"
            tokens.TEXT_PRIMARY = "#FF181A20"
            theme = build_native_theme_tokens()
            self.assertEqual(theme["bg_hover"], "#FFECE6D8")
            self.assertEqual(theme["text_primary"], "#FF181A20")
            self.assertIn(theme["explicit_style"], ("hanko", "letter"))
        finally:
            tokens.BG_HOVER = prev_bg
            tokens.TEXT_PRIMARY = prev_txt


if __name__ == "__main__":
    unittest.main()
