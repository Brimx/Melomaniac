"""De extremo a extremo: gesto en la lista nativa → Flet → vista real → cola del reproductor real.

Los eventos salen de ``fixtures/native_track_list_events.json``, que el test de
Flutter ``test/list_test.dart`` comprueba haciendo los gestos sobre la lista.
Solo se sustituyen la red y la salida de audio.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, PropertyMock, patch

from core.config import LOCAL_LIBRARY_LABEL
from core.library_models import PlaylistSummary
from core.models import PlaylistMeta, Track
from tests.test_native_track_list import _fake_page, _with_extension_on_path

_EVENTS = json.loads(
    (Path(__file__).parent / "fixtures/native_track_list_events.json").read_text(encoding="utf-8")
)
# tipo de lista -> (plataforma, es manifiesto importado, pistas con archivo)
_LISTS = {
    "Spotify": ("Spotify", False, False),
    "Apple Music": ("Apple Music", False, False),
    "YouTube Music": ("YouTube Music", False, False),
    "importada": (LOCAL_LIBRARY_LABEL, True, False),
    "descargada": (LOCAL_LIBRARY_LABEL, False, True),
    "importada con audio": (LOCAL_LIBRARY_LABEL, True, True),
}


class TrackListEndToEndTests(unittest.TestCase):
    def _run(self, kind: str, check, *, streaming: bool = True, missing_files: bool = False) -> None:
        from ui.player.player_bar import PlayerBar
        from ui.views.playlist_detail_view import PlaylistDetailView

        platform, manifest, with_files = _LISTS[kind]
        notices: list[tuple[str, str]] = []

        def note(_page, text, *_a, kind="info", **_kw) -> None:
            notices.append((kind, str(text)))

        async def main(folder: Path) -> None:
            tracks = []
            for i in range(6):
                path = folder / f"{i}.mp3"
                if with_files and not missing_files:
                    path.write_bytes(b"ID3" + b"\x00" * 32)
                tracks.append(Track(
                    id=f"t{i}", name=f"Canción {i}", artist="Artista", album="Álbum", duration="3:00",
                    img_url="", platform=platform, duration_ms=180_000,
                    source_path=str(path) if with_files else None,
                ))
            page = _fake_page()
            bar = PlayerBar(SimpleNamespace(
                services=[], overlay=[], width=1200, height=800, update=lambda *_a, **_k: None,
            ))
            bar._load_and_play_current = MagicMock()
            bar._schedule_stream_prefetch = MagicMock()
            summary = PlaylistSummary(platform=platform, id="p", name="Lista", track_count=6)
            meta = PlaylistMeta(name="Lista", source_total=6, read_complete=True)
            view = PlaylistDetailView(
                page, summary, service=SimpleNamespace(), on_back=lambda: None, player_bar=bar,
                app_state=SimpleNamespace(download_state=None, download_tracks=MagicMock(return_value=None)),
                loader=lambda: asyncio.sleep(0, result=(meta, list(tracks))), is_imported_manifest=manifest,
            )
            await view.reload()
            view._record_recent = MagicMock()
            view._download_single_track = MagicMock()
            native = view._native_list
            session = SimpleNamespace(index={}, after_event=lambda *_a: asyncio.sleep(0))

            async def gesture(name: str, action: str | None = None) -> Track | None:
                payload = next(
                    json.loads(raw) for event, raw in _EVENTS
                    if event == name and (action is None or json.loads(raw).get("action") == action)
                )
                shown = view._native_tracks
                track = shown[payload["index"]] if "index" in payload else None
                if track is not None:
                    payload["id"] = str(id(track))
                with patch.object(
                    type(native), "page", new_callable=PropertyMock,
                    return_value=SimpleNamespace(session=session),
                ):
                    await native._trigger_event(name, json.dumps(payload))
                for _ in range(5):
                    await asyncio.sleep(0)
                return track

            await check(SimpleNamespace(view=view, bar=bar, gesture=gesture, notices=notices, menu=menu))

        with (
            tempfile.TemporaryDirectory() as folder, _with_extension_on_path(),
            patch("services.settings_store.get_stream_without_download", return_value=streaming),
            patch("services.settings_store.get_swipe_actions", return_value=True),
            patch("ui.views.playlist_detail_view.notify", note),
            patch("ui.views.playlist_detail_native.notify", note),
            patch("ui.player.bar_playback.notify", note),
            patch("services.favorites_store.toggle_favorite_track", return_value=True) as self.favorite,
            patch("ui.views.playlist_detail_native.show_context_menu") as menu,
        ):
            asyncio.run(main(Path(folder)))

    def _assert_playing(self, app, track: Track) -> None:
        self.assertEqual([n for n in app.notices if n[0] == "error"], [])
        app.bar._load_and_play_current.assert_called_once()
        self.assertIs(app.bar.queue.current.track, track)
        self.assertEqual(len(app.bar.queue.tracks), 6, "la cola lleva la lista completa")

    def test_tap_plays_the_song_in_every_kind_of_list(self) -> None:
        async def check(app) -> None:
            self._assert_playing(app, await app.gesture("row_tap"))

        for kind in _LISTS:
            with self.subTest(kind):
                self._run(kind, check)

    def test_menu_and_long_press_play_from_every_kind_of_list(self) -> None:
        for kind in _LISTS:
            for name in ("row_menu", "row_long_press"):
                async def check(app, name=name) -> None:
                    track = await app.gesture(name)
                    app.menu.assert_called_once()
                    self.assertEqual(app.menu.call_args.kwargs["title"], track.name)
                    app.menu.call_args.args[1]()[0].on_click()
                    for _ in range(5):
                        await asyncio.sleep(0)
                    self._assert_playing(app, track)

                with self.subTest(f"{kind}: {name}"):
                    self._run(kind, check)

    def test_swipes_queue_and_favorite_with_a_notice(self) -> None:
        async def check(app) -> None:
            await app.gesture("row_tap")
            app.notices.clear()
            queued = await app.gesture("row_swipe", "queue")
            self.assertTrue(any(p.track is queued for p in app.bar.queue.tracks[1:]))
            self.assertEqual([k for k, _t in app.notices], ["info"])
            app.notices.clear()
            loved = await app.gesture("row_swipe", "favorite")
            self.favorite.assert_called_once_with(loved)
            self.assertEqual([k for k, _t in app.notices], ["info"])

        for kind in _LISTS:
            with self.subTest(kind):
                self._run(kind, check)

    def test_side_button_downloads_remote_songs_and_plays_local_ones(self) -> None:
        for kind, (_platform, _manifest, with_files) in _LISTS.items():
            async def check(app, with_files=with_files) -> None:
                track = await app.gesture("row_action")
                if with_files:
                    self._assert_playing(app, track)
                else:
                    app.view._download_single_track.assert_called_once_with(track, None)

            with self.subTest(kind):
                self._run(kind, check)

    def test_tap_selects_while_selecting(self) -> None:
        async def check(app) -> None:
            app.view.set_selection_mode(True)
            track = await app.gesture("row_tap")
            self.assertEqual(app.view._selected_ids, {id(track)})
            app.bar._load_and_play_current.assert_not_called()

        self._run("Spotify", check)

    def test_tap_after_searching_plays_the_visible_song(self) -> None:
        async def check(app) -> None:
            app.view._native_tracks = list(reversed(app.view._tracks))
            self._assert_playing(app, await app.gesture("row_tap"))

        self._run("Spotify", check)

    def test_tap_downloads_when_streaming_is_off(self) -> None:
        async def check(app) -> None:
            track = await app.gesture("row_tap")
            app.view._download_single_track.assert_called_once_with(track, None)
            app.bar._load_and_play_current.assert_not_called()

        self._run("Spotify", check, streaming=False)

    def test_deleted_local_file_is_reported(self) -> None:
        async def check(app) -> None:
            await app.gesture("row_tap")
            self.assertEqual([k for k, _t in app.notices], ["error"])
            app.bar._load_and_play_current.assert_not_called()

        self._run("descargada", check, missing_files=True)

    def test_sticky_header_follows_the_scroll(self) -> None:
        async def check(app) -> None:
            await app.gesture("scroll_past")
            self.assertTrue(app.view._sticky_bar.visible)

        self._run("Spotify", check)


if __name__ == "__main__":
    unittest.main()
