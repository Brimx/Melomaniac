"""
tests/test_context_menus.py — Pruebas para menús contextuales, selección múltiple y Aleatorio en detalle
"""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path


def _run_in_subprocess(code: str) -> None:
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", "-"],
        input=code,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Subprocess check failed (rc={proc.returncode}):\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )


_SUBPROC_TESTS = """
import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from core.library_models import LibraryLoadState, PlaylistSummary
from core.models import Track, TransferState
from core.playback import PlayQueue, build_playable_track
from ui.theme import tokens
from ui.theme.icons import PIcons
from ui.components.playlist_card import PlaylistCard
from ui.views.playlist_detail_view import PlaylistDetailView
from ui.views.search_view import SearchView
from ui.components.song_row import SongRow
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    build_popup_menu_items,
    show_context_menu,
    wrap_with_context_menu,
)


class _DummyPage:
    def __init__(self, width: float = 1200, height: float = 700) -> None:
        self.width = width
        self.height = height
        self.overlay: list[ft.Control] = []
        self.update_calls = 0

    def update(self) -> None:
        self.update_calls += 1

    def launch_url(self, _url: str):
        return True


def _make_track(idx: int, *, source_path: str = "", source_url: str = "", selected: bool = True) -> Track:
    return Track(
        id=f"tr_{idx}",
        name=f"Canción {idx}",
        artist=f"Artista {idx}",
        album=f"Álbum {idx}",
        duration="3:10",
        img_url="",
        platform="spotify",
        duration_ms=190_000,
        selected=selected,
        source_url=source_url,
        source_path=source_path,
    )


class TestContextMenuHelpers(unittest.TestCase):
    def test_popup_items_filter_dividers_and_invoke(self) -> None:
        called: list[str] = []
        actions = [
            ContextMenuAction("Oculta", visible=False, on_click=lambda: called.append("hidden")),
            ContextMenuAction("Reproducir", icon=PIcons.PLAY, on_click=lambda: called.append("play")),
            ContextMenuAction("Deshabilitada", icon=PIcons.QUEUE, disabled=True, on_click=lambda: called.append("disabled")),
            ContextMenuAction("Eliminar", icon=PIcons.TRASH, danger=True, divider_before=True, on_click=lambda: called.append("del")),
        ]
        items = build_popup_menu_items(actions)
        self.assertEqual(len(items), 4)
        self.assertTrue(items[2].disabled)
        self.assertIsInstance(items[2].content, ft.Divider)

        items[0].on_click(None)
        items[1].on_click(None)
        items[3].on_click(None)
        self.assertEqual(called, ["play", "del"])

        del_text = items[3].content.controls[-1]
        dis_text = items[1].content.controls[-1]
        self.assertEqual(del_text.color, tokens.ERROR_COL)
        self.assertEqual(dis_text.color, tokens.TEXT_DIM)

    def test_build_context_menu_button_dynamic_provider(self) -> None:
        state = {"label": "Seleccionar"}
        page = _DummyPage(width=800, height=500)
        btn = build_context_menu_button(
            lambda: [ContextMenuAction(state["label"], icon=PIcons.CHECK_CIRCLE)],
            get_page=lambda: page,
        )
        self.assertIsInstance(btn, ft.GestureDetector)
        ov1 = btn.open_menu()
        self.assertIsNotNone(ov1)
        self.assertEqual(ov1.menu_card.content.controls[0].content.controls[-1].value, "Seleccionar")

        state["label"] = "Deseleccionar"
        ov2 = btn.open_menu()
        self.assertIsNotNone(ov2)
        self.assertEqual(ov2.menu_card.content.controls[0].content.controls[-1].value, "Deseleccionar")

    def test_show_context_menu_clamps_replaces_and_dismisses(self) -> None:
        page = _DummyPage(width=800, height=500)
        self.assertIsNone(show_context_menu(page, [ContextMenuAction("X", visible=False)]))
        self.assertEqual(len(page.overlay), 0)

        hits: list[str] = []
        ov1 = show_context_menu(
            page,
            [ContextMenuAction("Uno", icon=PIcons.PLAY, on_click=lambda: hits.append("uno"))],
            title="Menú",
            x=790,
            y=490,
            width=220,
        )
        self.assertIsNotNone(ov1)
        self.assertEqual(len(page.overlay), 1)
        positioned = ov1.controls[1]
        self.assertLessEqual(positioned.left, 800 - 220 - 8)
        self.assertLessEqual(positioned.top, 500 - 8)

        ov2 = show_context_menu(
            page,
            [
                ContextMenuAction("Dos", icon=PIcons.QUEUE, on_click=lambda: hits.append("dos")),
                ContextMenuAction("Bloqueada", disabled=True, on_click=lambda: hits.append("no")),
            ],
        )
        self.assertIsNot(page._context_menu_host.content, ov1)
        self.assertIs(page._context_menu_host.content, ov2)
        self.assertTrue(page._context_menu_host.visible)

        menu_col = ov2.menu_card.content
        item_dos = menu_col.controls[0]
        item_dos.on_click(None)
        self.assertEqual(hits, ["dos"])
        self.assertFalse(page._context_menu_host.visible)
        self.assertIsNone(page._context_menu_host.content)

    def test_wrap_with_context_menu_secondary_tap(self) -> None:
        page = _DummyPage()
        inner = ft.Container(width=100, height=40)
        gd = wrap_with_context_menu(
            inner,
            [ContextMenuAction("Acción", icon=PIcons.PLAY)],
            title="Tarjeta",
            get_page=lambda: page,
        )
        self.assertIsInstance(gd, ft.GestureDetector)
        evt = SimpleNamespace(global_position=SimpleNamespace(x=120.0, y=80.0))
        gd.on_secondary_tap_down(evt)
        self.assertEqual(len(page.overlay), 1)
        ov = page.overlay[0].content
        self.assertEqual(ov.controls[1].left, 120.0)
        self.assertEqual(ov.controls[1].top, 80.0)

    def test_backdrop_is_full_bleed_tap_down_and_skips_page_update_for_service_overlays(self) -> None:
        page = _DummyPage()
        page.width = 400
        page.height = 800
        page.update = lambda: setattr(page, "_updates", getattr(page, "_updates", 0) + 1)

        # Primer despliegue registra el host en overlay (1 page.update).
        ov1 = show_context_menu(
            page,
            [ContextMenuAction("Uno", icon=PIcons.PLAY)],
        )
        self.assertIsNotNone(ov1)
        self.assertEqual(ov1.fit, ft.StackFit.EXPAND)
        backdrop_wrap = ov1.controls[0]
        self.assertEqual((backdrop_wrap.left, backdrop_wrap.top, backdrop_wrap.right, backdrop_wrap.bottom), (0, 0, 0, 0))
        self.assertIsInstance(backdrop_wrap.content, ft.GestureDetector)
        self.assertIsNotNone(backdrop_wrap.content.on_tap_down)

        # Un control de servicio invisible encima del host no debe forzar page.update.
        host_updates = [0]
        page._context_menu_host.update = lambda: host_updates.__setitem__(0, host_updates[0] + 1)
        Media3Audio = type("Media3Audio", (ft.Container,), {})
        page.overlay.append(Media3Audio())
        updates_before = getattr(page, "_updates", 0)
        ov2 = show_context_menu(
            page,
            [ContextMenuAction("Dos", icon=PIcons.QUEUE)],
        )
        self.assertIsNotNone(ov2)
        self.assertEqual(getattr(page, "_updates", 0), updates_before)
        self.assertGreaterEqual(host_updates[0], 1)

        # Tocar fuera (on_tap_down) cierra el menú de inmediato.
        ov2.controls[0].content.on_tap_down(None)
        self.assertFalse(page._context_menu_host.visible)


class TestCardAndSongRowContextMenus(unittest.TestCase):
    def test_playlist_card_context_actions_and_secondary_tap(self) -> None:
        summary = PlaylistSummary(
            id="pl_1",
            name="Favoritas",
            platform="Spotify",
            track_count=12,
            external_url="https://open.spotify.com/playlist/pl_1",
        )
        events: list[tuple[str, str]] = []
        card = PlaylistCard(
            summary,
            state=LibraryLoadState.READY,
            on_tap=lambda s: events.append(("tap", s.id)),
            on_play=lambda s: events.append(("play", s.id)),
            on_shuffle_play=lambda s: events.append(("shuffle", s.id)),
            on_add_to_queue=lambda s: events.append(("queue", s.id)),
            on_download=lambda s: events.append(("download", s.id)),
            on_open_external=lambda s: events.append(("external", s.id)),
            on_add_songs=lambda s: events.append(("add_songs", s.id)),
            on_remove=lambda s: events.append(("remove", s.id)),
        )
        self.assertIsInstance(card.content, ft.GestureDetector)
        self.assertIsInstance(card._menu_btn, ft.GestureDetector)

        actions = card.context_actions()
        labels = [a.label for a in actions]
        self.assertEqual(
            labels,
            [
                "Abrir playlist",
                "Reproducir",
                "Aleatorio",
                "Añadir a la cola",
                "Descargar playlist",
                "Ver en plataforma",
                "Añadir canciones…",
                "Eliminar de Spotify",
            ],
        )
        for act in actions:
            act.on_click()
        self.assertEqual(
            events,
            [
                ("tap", "pl_1"),
                ("play", "pl_1"),
                ("shuffle", "pl_1"),
                ("queue", "pl_1"),
                ("download", "pl_1"),
                ("external", "pl_1"),
                ("add_songs", "pl_1"),
                ("remove", "pl_1"),
            ],
        )

    def test_song_row_context_actions_and_refresh(self) -> None:
        tr = _make_track(1, source_url="https://open.spotify.com/track/tr_1", selected=False)
        events: list[tuple[str, str]] = []
        row = SongRow(
            tr,
            1,
            on_toggle=lambda tid: events.append(("toggle", tid)),
            on_download=lambda tid: events.append(("download", tid)),
            on_play=lambda t: events.append(("play", t.id)),
            on_play_next=lambda t: events.append(("next", t.id)),
            on_add_to_queue=lambda t: events.append(("queue", t.id)),
            on_open_external=lambda t: events.append(("external", t.id)),
        )
        self.assertIsInstance(row.content, ft.GestureDetector)
        self.assertIsInstance(row._menu_btn, ft.GestureDetector)

        actions = row.context_actions()
        labels = [a.label for a in actions]
        self.assertEqual(
            labels,
            [
                "Reproducir",
                "Reproducir siguiente",
                "Añadir a la cola",
                "Descargar canción",
                "Abrir en plataforma",
                "Seleccionar",
            ],
        )
        for act in actions:
            act.on_click()
        self.assertEqual(
            events,
            [
                ("play", "tr_1"),
                ("next", "tr_1"),
                ("queue", "tr_1"),
                ("download", "tr_1"),
                ("external", "tr_1"),
                ("toggle", "tr_1"),
            ],
        )

        tr_done = _make_track(1, source_url="https://open.spotify.com/track/tr_1", selected=True)
        row.refresh(tr_done, notify=False, download_done=True)
        refreshed = row.context_actions()
        dl_act = next(a for a in refreshed if "descargada" in a.label.lower())
        sel_act = refreshed[-1]
        self.assertTrue(dl_act.disabled)
        self.assertEqual(sel_act.label, "Deseleccionar")

    def test_song_row_context_actions_include_move_when_enabled(self) -> None:
        tr = _make_track(2, selected=False)
        moves: list[tuple[str, int]] = []
        row = SongRow(
            tr,
            2,
            on_toggle=lambda _tid: None,
            on_move=lambda tid, delta: moves.append((tid, delta)),
        )
        actions = row.context_actions()
        move_acts = [a for a in actions if a.label in ("Mover arriba", "Mover abajo")]
        self.assertEqual([a.label for a in move_acts], ["Mover arriba", "Mover abajo"])
        for act in move_acts:
            act.on_click()
        self.assertEqual(moves, [("tr_2", 1), ("tr_2", 3)])


class TestPlaylistDetailViewFeatures(unittest.TestCase):
    def _build_detail_with_tracks(self, tracks: list[Track], *, local: bool = True):
        page = _DummyPage()
        summary = PlaylistSummary(
            id="/tmp/local" if local else "remote_1",
            name="Mi Playlist",
            platform="Local" if local else "Spotify",
            track_count=len(tracks),
            external_url="" if local else "https://open.spotify.com/playlist/remote_1",
        )
        queue = PlayQueue()
        player_bar = MagicMock()
        player_bar.queue = queue

        def _play_files(items, start_index=0):
            playables = [build_playable_track(p, t) for p, t in items]
            playables = [pt for pt in playables if pt is not None]
            queue.set_tracks(playables, start_index=start_index)
            return len(playables)

        def _enqueue_file(path, track=None, play_now=False):
            pt = build_playable_track(path, track)
            if pt is None:
                return False
            queue.enqueue(pt, play_now=play_now or queue.current is None)
            return True

        def _move_queue_item(old_pos, new_pos):
            queue.move(old_pos, new_pos)

        player_bar.play_files.side_effect = _play_files
        player_bar.enqueue_file.side_effect = _enqueue_file
        player_bar.move_queue_item.side_effect = _move_queue_item

        app_state = MagicMock()
        app_state.download_state = TransferState.IDLE

        async def _loader():
            return None, list(tracks)

        service = MagicMock()
        view = PlaylistDetailView(
            page,
            summary,
            service,
            on_back=lambda: None,
            app_state=app_state,
            loader=_loader if local else None,
            player_bar=player_bar,
        )
        return view, page, player_bar, queue, app_state

    def test_local_shuffle_button_uses_player_context(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                tracks = []
                for i in range(4):
                    p = Path(tmp) / f"song_{i}.mp3"
                    p.write_bytes(b"ID3")
                    tracks.append(_make_track(i, source_path=str(p)))

                view, _page, player_bar, _queue, _app_state = self._build_detail_with_tracks(tracks)
                try:
                    await view.reload()
                    self.assertFalse(view._shuffle_btn.disabled)
                    self.assertTrue(view._shuffle_btn.visible)

                    view._on_shuffle_play()

                    player_bar.play_tracks.assert_called_once_with(tracks, include_remote=False, shuffle=True)
                finally:
                    view.will_unmount()

        asyncio.run(_run())

    def test_remote_playlist_and_catalog_shuffle_use_same_player_context(self) -> None:
        tracks = [_make_track(i) for i in range(4)]
        view, page, player_bar, _queue, _app_state = self._build_detail_with_tracks(tracks, local=False)
        view._playable_context = lambda: (tracks, True)
        catalog = SimpleNamespace(
            player_bar=player_bar, _detail_tracks=tracks, _page_ref=page, _detail_is_artist=False,
        )
        player_bar.play_tracks.return_value = len(tracks)

        with patch.object(view, "_record_recent"):
            view._on_shuffle_play()
        player_bar.play_tracks.assert_called_once_with(tracks, include_remote=True, shuffle=True)

        player_bar.play_tracks.reset_mock()
        SearchView._play_detail_shuffle(catalog)
        player_bar.play_tracks.assert_called_once_with(tracks, include_remote=True, shuffle=True)

    def test_multi_selection_and_batch_actions(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                p0 = Path(tmp) / "song_0.mp3"
                p1 = Path(tmp) / "song_1.mp3"
                p0.write_bytes(b"ID3")
                p1.write_bytes(b"ID3")
                tracks = [
                    _make_track(0, source_path=str(p0)),
                    _make_track(1, source_path=str(p1)),
                    _make_track(2, source_url="https://open.spotify.com/track/tr_2"),
                ]
                view, _page, player_bar, queue, app_state = self._build_detail_with_tracks(tracks)
                try:
                    await view.reload()
                    self.assertFalse(view._selection_mode)
                    self.assertFalse(view._batch_bar.visible)
                    self.assertFalse(view._select_mode_btn.disabled)

                    view.set_selection_mode(True)
                    self.assertTrue(view._selection_mode)
                    self.assertTrue(view._batch_bar.visible)
                    self.assertTrue(all(chk.visible for chk in view._row_checkboxes.values()))
                    self.assertTrue(view._batch_play_btn.disabled)

                    view.toggle_track_selection(tracks[1])
                    view.toggle_track_selection(tracks[2])
                    self.assertEqual(view.selected_tracks(), [tracks[1], tracks[2]])
                    self.assertEqual(view._selected_count_label.value, "2 seleccionadas")
                    self.assertFalse(view._batch_play_btn.disabled)
                    self.assertFalse(view._batch_queue_btn.disabled)
                    self.assertFalse(view._batch_download_btn.disabled)

                    view._on_batch_play()
                    played_items = player_bar.play_files.call_args[0][0]
                    self.assertEqual([tr for _p, tr in played_items], [tracks[1]])

                    view.select_all(True)
                    self.assertTrue(view._select_all_chk.value)
                    self.assertEqual(len(view.selected_tracks()), 3)
                    view._on_batch_enqueue()
                    self.assertEqual(len(queue.tracks), 2)

                    view._on_batch_download()
                    app_state.download_tracks.assert_called_once()
                    dl_tracks = app_state.download_tracks.call_args[0][0]
                    self.assertEqual(dl_tracks, tracks)

                    view.set_selection_mode(False)
                    self.assertFalse(view._selection_mode)
                    self.assertFalse(view._batch_bar.visible)
                    self.assertEqual(view.selected_tracks(), [])
                finally:
                    view.will_unmount()

        asyncio.run(_run())

    def test_selection_under_filter_tracks_visible_partial_and_hidden(self) -> None:
        async def _run() -> None:
            tracks = [_make_track(i) for i in range(10)]
            for i, tr in enumerate(tracks):
                tr.name = f"{'Alpha' if i < 2 else 'Beta'} Track {i}"
            view, _page, _player_bar, _queue, app_state = self._build_detail_with_tracks(tracks)
            try:
                await view.reload()
                view.set_selection_mode(True)

                # Filtrar 2 de 10 ("Alpha")
                view._search_query = "alpha"
                view._render_visible_tracks(update_ui=False)
                self.assertEqual(len(view._visible_tracks()), 2)
                self.assertIs(view._select_all_chk.value, False)

                # Seleccionar 1 de 2 visibles -> estado parcial (None)
                view.toggle_track_selection(tracks[0])
                self.assertIsNone(view._select_all_chk.value)
                self.assertEqual(view._selected_count_label.value, "1 seleccionada")

                # Clic en casilla maestra -> selecciona las 2 visibles -> True (no False por total=10)
                view._on_select_all_change(None)
                self.assertIs(view._select_all_chk.value, True)
                self.assertEqual([t.id for t in view.selected_tracks()], ["tr_0", "tr_1"])

                # Cambiar filtro a "beta" oculta las 2 seleccionadas
                view._search_query = "beta"
                view._render_visible_tracks(update_ui=False)
                self.assertIs(view._select_all_chk.value, False)
                self.assertEqual(view._selected_count_label.value, "2 seleccionadas (2 ocultas)")

                # Marcar 1 visible de "beta" -> parcial + 2 ocultas; descarga envía los 3 IDs
                view.toggle_track_selection(tracks[2])
                self.assertIsNone(view._select_all_chk.value)
                self.assertEqual(view._selected_count_label.value, "3 seleccionadas (2 ocultas)")
                view._on_batch_download()
                sent_before = [t.id for t in app_state.download_tracks.call_args[0][0]]
                self.assertEqual(sent_before, ["tr_0", "tr_1", "tr_2"])

                # Quitar filtro -> desaparece el aviso de ocultas y coinciden los 3 IDs
                view._search_query = ""
                view._render_visible_tracks(update_ui=False)
                self.assertIsNone(view._select_all_chk.value)
                self.assertEqual(view._selected_count_label.value, "3 seleccionadas")
                self.assertEqual([t.id for t in view.selected_tracks()], sent_before)

                # Con todas las visibles filtradas marcadas, otro clic desmarca solo las visibles
                view._search_query = "alpha"
                view._render_visible_tracks(update_ui=False)
                self.assertIs(view._select_all_chk.value, True)
                view._on_select_all_change(None)
                self.assertIs(view._select_all_chk.value, False)
                self.assertEqual([t.id for t in view.selected_tracks()], ["tr_2"])
                self.assertEqual(view._selected_count_label.value, "1 seleccionada (1 oculta)")
            finally:
                view.will_unmount()

        asyncio.run(_run())

    def test_row_context_menu_play_next_and_selection(self) -> None:
        async def _run() -> None:
            with tempfile.TemporaryDirectory() as tmp:
                paths = []
                tracks = []
                for i in range(3):
                    p = Path(tmp) / f"s_{i}.mp3"
                    p.write_bytes(b"ID3")
                    paths.append(str(p))
                    tracks.append(_make_track(i, source_path=str(p)))

                view, _page, player_bar, queue, _app_state = self._build_detail_with_tracks(tracks)
                try:
                    await view.reload()
                    player_bar.enqueue_file(paths[0], track=tracks[0], play_now=True)
                    player_bar.enqueue_file(paths[1], track=tracks[1], play_now=False)

                    actions_2 = view._track_context_actions(tracks[2], 3)
                    next_act = next(a for a in actions_2 if a.label == "Reproducir siguiente")
                    next_act.on_click()
                    ordered_tracks = [pt.track for pt in queue.ordered_tracks()]
                    self.assertEqual(ordered_tracks, [tracks[0], tracks[2], tracks[1]])

                    sel_act = next(a for a in actions_2 if "Seleccionar" in a.label)
                    sel_act.on_click()
                    self.assertTrue(view._selection_mode)
                    self.assertEqual(view.selected_tracks(), [tracks[2]])
                finally:
                    view.will_unmount()

        asyncio.run(_run())

    def test_missing_track_context_has_recovery_and_requeues_format(self) -> None:
        async def _run() -> None:
            tracks = [_make_track(1, source_path="")]
            view, page, _pb, _q, app_state = self._build_detail_with_tracks(tracks)
            page.show_dialog = MagicMock()
            page.run_task = lambda fn, *a, **kw: asyncio.create_task(fn(*a, **kw))
            async def _fake_dl(tr_list, **kwargs):
                return None
            app_state.download_tracks = MagicMock(side_effect=_fake_dl)
            try:
                await view.reload()
                actions = view._track_context_actions(tracks[0], 1)
                rec_act = next((a for a in actions if "Buscar alternativa" in a.label), None)
                self.assertIsNotNone(rec_act)
                async def _fake_search(*_a, **_kw):
                    return {
                        "candidates": [{
                            "video_id": "yt_alt_9",
                            "title": "Track 1 (Live)",
                            "artist": "Artist 1",
                            "duration": "3:10",
                            "duration_ms": 190000,
                            "url": "https://www.youtube.com/watch?v=yt_alt_9",
                        }],
                        "error": "",
                    }

                with patch(
                    "ui.views.playlist_detail_downloads.search_youtube_alternatives",
                    side_effect=_fake_search,
                ):
                    panel = await view._open_track_recovery(tracks[0])
                    self.assertTrue(page.show_dialog.called)
                    self.assertEqual(len(panel.results_column.controls), 1)
                    view._download_recovered_track(
                        tracks[0],
                        video_id="yt_alt_9",
                        candidate_url="https://www.youtube.com/watch?v=yt_alt_9",
                        audio_format="flac",
                    )
                    await asyncio.sleep(0)
                    app_state.download_tracks.assert_called_once()
                    _, dl_kwargs = app_state.download_tracks.call_args
                    self.assertEqual(dl_kwargs.get("audio_format"), "flac")
            finally:
                view.will_unmount()

        asyncio.run(_run())

    def test_hover_boolean_manifest_actions_and_hidden_updates(self) -> None:
        from ui.views.downloads_view import DownloadsView
        from ui.shell.main_ui import PlaylistManagerUI

        async def _run() -> None:
            summary = PlaylistSummary(
                id="local_pl",
                name="M.M.",
                platform="Local",
                track_count=2,
                external_url="https://music.apple.com/playlist/pl.u-123",
            )
            card = PlaylistCard(summary, state=LibraryLoadState.READY, on_tap=lambda _s: None)
            card._on_hover(type("E", (), {"data": True})())
            self.assertEqual(card.scale, 1.02)
            card._on_hover(type("E", (), {"data": False})())
            self.assertEqual(card.scale, 1.0)

            page = _DummyPage()
            tracks = [_make_track(1), _make_track(2)]
            detail = PlaylistDetailView(
                page,
                summary,
                MagicMock(),
                on_back=lambda: None,
                is_imported_manifest=True,
            )
            try:
                await asyncio.sleep(0)
                self.assertTrue(detail._download_btn.visible)
                row1 = detail._build_track_row(tracks[0], 1)
                self.assertIsNone(row1.animate_scale)
                self.assertIsNone(row1.on_hover)
                self.assertIsNone(row1.scale)
                action_btn = detail._action_containers[id(tracks[0])]
                self.assertEqual(action_btn.tooltip, "Descargar")
                action_btn.on_hover(type("E", (), {"data": True})())
                self.assertEqual(action_btn.scale, 1.12)
                self.assertEqual(action_btn.bgcolor, tokens.OVERLAY_14)
                action_btn.on_hover(type("E", (), {"data": False})())
                self.assertEqual(action_btn.scale, 1.0)
                self.assertEqual(action_btn.bgcolor, ft.Colors.TRANSPARENT)
                menu_btn = row1.content.content.controls[-1]
                self.assertIsNone(menu_btn.content.tooltip)
                menu_btn.content.on_hover(type("E", (), {"data": True})())
                self.assertEqual(menu_btn.content.scale, 1.08)
                self.assertEqual(menu_btn.content.bgcolor, tokens.OVERLAY_14)
                menu_btn.content.on_hover(type("E", (), {"data": False})())
                self.assertEqual(menu_btn.content.scale, 1.0)
                self.assertEqual(menu_btn.content.bgcolor, ft.Colors.TRANSPARENT)
                detail._tracks = tracks
                detail.toggle_track_selection(tracks[0])
                self.assertIsNotNone(row1.border)
                self.assertEqual(row1.bgcolor, tokens.BG_HOVER)
                detail.toggle_track_selection(tracks[0])
                self.assertIsNotNone(row1.border)
                self.assertEqual(row1.bgcolor, ft.Colors.TRANSPARENT)
            finally:
                detail.will_unmount()

            dv = DownloadsView.__new__(DownloadsView)
            ft.Container.__init__(dv)
            dv.visible = False
            dv._downloads_dirty = False
            dv.update = MagicMock()
            dv._refresh()
            self.assertTrue(dv._downloads_dirty)
            dv.update.assert_not_called()

            ui = PlaylistManagerUI.__new__(PlaylistManagerUI)
            ui.state = MagicMock(transfer_state=None)
            ui._current_module = 1
            ui._gestion_dirty = False
            ui.page = MagicMock()
            ui._sync_report_dialog = MagicMock()
            ui._on_state_changed()
            self.assertTrue(ui._gestion_dirty)
            ui.page.update.assert_not_called()

        asyncio.run(_run())

    def test_cross_playlist_recognition_routes_downloads_and_merges_manifest(self) -> None:
        async def _run() -> None:
            import types
            from engine.downloader import read_playlist_manifest, write_playlist_manifest
            from core.state import AppState
            from services import settings_store

            with tempfile.TemporaryDirectory() as tmp:
                tmp_path = Path(tmp)
                dl_dir = tmp_path / "Descargas"
                dl_dir.mkdir()
                other_local = tmp_path / "MiMusica"
                other_local.mkdir()

                # Pista ya descargada en otra playlist y otra en carpeta local:
                # deben reconocerse de forma cruzada sin duplicar descargas.
                other_pl = dl_dir / "Otra Playlist [Spotify]"
                other_pl.mkdir()
                t3_file = other_pl / "Artist 3 - Track 3.mp3"
                t3_file.write_bytes(b"mp3")
                write_playlist_manifest(
                    other_pl,
                    name="Otra Playlist",
                    platform="Spotify",
                    entries=[{"id": "id_3", "name": "Track 3", "artist": "Artist 3", "path": str(t3_file)}],
                )
                t4_file = other_local / "Artist 4 - Track 4.mp3"
                t4_file.write_bytes(b"mp3")

                # Archivo descargado específicamente para la playlist actual:
                pl_sub = dl_dir / "Mi Manifiesto [Apple Music]"
                pl_sub.mkdir()
                t2_file = pl_sub / "Artist 2 - Track 2.mp3"
                t2_file.write_bytes(b"mp3")
                write_playlist_manifest(
                    pl_sub,
                    name="Mi Manifiesto",
                    platform="Apple Music",
                    entries=[{"id": "id_2", "name": "Track 2", "artist": "Artist 2", "path": str(t2_file)}],
                )

                t1 = Track(id="id_1", name="Track 1", artist="Artist 1", album="Alb 1", duration="3:00", img_url="", platform="Apple Music")
                t2 = Track(id="id_2", name="Track 2", artist="Artist 2", album="Alb 2", duration="3:00", img_url="", platform="Apple Music")
                t3 = Track(id="id_3", name="Track 3", artist="Artist 3", album="Alb 3", duration="3:00", img_url="", platform="Apple Music")
                t4 = Track(id="id_4", name="Track 4", artist="Artist 4", album="Alb 4", duration="3:00", img_url="", platform="Apple Music")
                summary = PlaylistSummary(
                    id="apple_music__pl1",
                    name="Mi Manifiesto · Apple Music",
                    platform="Local",
                    track_count=4,
                )
                page = _DummyPage()
                app_state = MagicMock()
                app_state.download_state = TransferState.IDLE

                async def _dl_complete(tracks, **_kwargs):
                    dest = pl_sub / "Artist 1 - Track 1.mp3"
                    dest.write_bytes(b"mp3")
                    for tr in tracks:
                        tr.source_path = str(dest)
                    return None

                app_state.download_tracks.side_effect = (
                    lambda tracks, **kwargs: asyncio.create_task(_dl_complete(tracks, **kwargs))
                )

                with patch.object(settings_store, "get_download_dir", return_value=str(dl_dir)), \
                     patch.object(settings_store, "get_stream_without_download", return_value=False), \
                     patch.object(settings_store, "get_local_folders", return_value=[str(other_local)]):
                    async def _loader():
                        return types.SimpleNamespace(name="Mi Manifiesto"), [t1, t2, t3, t4]

                    detail = PlaylistDetailView(
                        page,
                        summary,
                        MagicMock(),
                        on_back=lambda: None,
                        app_state=app_state,
                        loader=_loader,
                        is_imported_manifest=True,
                    )
                    try:
                        if detail._init_reload_task is not None:
                            await detail._init_reload_task
                        else:
                            await detail.reload()
                        self.assertFalse(detail._has_file_by_id.get(id(t1), False))
                        self.assertTrue(detail._has_file_by_id.get(id(t2), False))
                        self.assertTrue(detail._has_file_by_id.get(id(t3), False))
                        self.assertTrue(detail._has_file_by_id.get(id(t4), False))
                        self.assertEqual(detail._playlist_download_identity(), ("Mi Manifiesto", "Apple Music"))
                        # Regresión: _batch_bar no debe usar wrap=True con Container(expand=True)
                        self.assertFalse(bool(getattr(detail._batch_bar.content, "wrap", False)))
                        # Regresión: set_button_text actualiza el texto dentro de ft.Row
                        self.assertEqual(detail._play_all_btn.content.controls[-1].value, "Reproducir (3)")

                        # Lote: solo pide la pista faltante hacia su subcarpeta de playlist
                        detail._on_download()
                        await asyncio.sleep(0.05)
                        dl_args, dl_kw = app_state.download_tracks.call_args
                        self.assertEqual([t.id for t in dl_args[0]], ["id_1"])
                        self.assertEqual(dl_kw.get("playlist_name"), "Mi Manifiesto")
                        self.assertEqual(dl_kw.get("platform"), "Apple Music")
                        await asyncio.sleep(0.05)
                        self.assertTrue(detail._has_file_by_id.get(id(t1), False))

                        # Descarga individual: permite encolar aun con RUNNING activo
                        app_state.download_tracks.reset_mock()
                        app_state.download_state = TransferState.RUNNING
                        t_single = Track(id="id_5", name="Track 5", artist="Artist 5", album="Alb 5", duration="3:00", img_url="", platform="Apple Music")
                        detail._download_single_track(t_single, ft.Container())
                        await asyncio.sleep(0.05)
                        _, single_kw = app_state.download_tracks.call_args
                        self.assertEqual(single_kw.get("playlist_name"), "Mi Manifiesto")
                        self.assertEqual(single_kw.get("platform"), "Apple Music")

                        # Merge de manifiesto: descargar una pista no borra las previas
                        real_state = AppState(service=None)
                        real_state._write_download_manifest(
                            pl_sub, "Mi Manifiesto", "Apple Music", [t_single],
                            write_playlist_manifest, read_playlist_manifest,
                        )
                        merged = read_playlist_manifest(pl_sub)
                        merged_ids = [e.get("id") for e in merged.get("tracks", [])]
                        self.assertEqual(merged_ids, ["id_2", "id_5"])
                    finally:
                        detail.will_unmount()

        asyncio.run(_run())


suite = unittest.defaultTestLoader.loadTestsFromTestCase(TestContextMenuHelpers)
suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(TestCardAndSongRowContextMenus))
suite.addTests(unittest.defaultTestLoader.loadTestsFromTestCase(TestPlaylistDetailViewFeatures))
result = unittest.TextTestRunner(verbosity=2).run(suite)
if not result.wasSuccessful():
    raise SystemExit(1)
"""


class TestContextMenus(unittest.TestCase):
    def test_context_menus_and_detail_features_in_subprocess(self) -> None:
        _run_in_subprocess(_SUBPROC_TESTS)

    def test_radio_action_and_album_play_context(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from core.i18n import t
        from core.models import Track
        from ui.components.song_row import SongRow
        from ui.views.search_view import SearchView

        track = Track("id", "Song", "Artist", "Album", "3:00", "", "YouTube Music")
        radio = Mock()
        row = SongRow(track, 1, on_toggle=Mock(), on_start_radio=radio)
        action = next(item for item in row.context_actions() if item.label == t("player.radio.start"))
        action.on_click()
        radio.assert_called_once_with(track)

        view = SearchView(SimpleNamespace(width=390), None, player_bar=Mock())
        with patch.object(view, "_play_detail_all") as play_album, patch.object(
            view, "_play_single_track",
        ) as play_single:
            view._build_song_result_row(track, platform=track.platform, collection_index=0).on_click(None)
            view._build_song_result_row(track, platform=track.platform).on_click(None)
        play_album.assert_called_once_with(start_index=0)
        play_single.assert_called_once_with(track)

    def test_owned_ui_files_follow_token_and_animation_rules(self) -> None:
        root = Path(__file__).resolve().parent.parent
        owned = [
            root / "ui/components/widgets.py",
            root / "ui/components/base.py",
            root / "ui/components/scaling.py",
            root / "ui/components/buttons.py",
            root / "ui/components/surfaces.py",
            root / "ui/components/fields.py",
            root / "ui/components/dialogs.py",
            root / "ui/components/context_menu.py",
            root / "ui/components/song_row.py",
            root / "ui/components/skeletons.py",
            root / "ui/components/playlist_card.py",
            root / "ui/views/playlist_detail_view.py",
            root / "ui/views/playlist_detail_downloads.py",
            root / "ui/views/playlist_detail_selection.py",
            root / "ui/views/playlist_detail_rows.py",
        ]
        hex_pat = re.compile(r"""["']#[0-9A-Fa-f]{6,8}["']""")
        anim_pat = re.compile(r"""ft\.Animation\(\s*\d+""")
        for path in owned:
            text = path.read_text(encoding="utf-8")
            self.assertIsNone(hex_pat.search(text), f"Hardcoded hex color in {path}")
            self.assertIsNone(anim_pat.search(text), f"Hardcoded ft.Animation literal in {path}")


class PlaylistCardFooterTest(unittest.TestCase):
    """La tarjeta única de Inicio y Biblioteca."""

    def setUp(self):
        from core.i18n import get_language, set_language

        previous = get_language()
        set_language("es")
        self.addCleanup(set_language, previous)

    @staticmethod
    def _texts(node):
        import flet as ft

        if isinstance(node, ft.Text):
            yield node.value
        for child in (getattr(node, "content", None), *(getattr(node, "controls", None) or ())):
            if isinstance(child, ft.Control):
                yield from PlaylistCardFooterTest._texts(child)

    def _card(self, **kwargs):
        from core.library_models import PlaylistSummary
        from ui.components.playlist_card import PlaylistCard

        summary = PlaylistSummary(id="p1", name="Ruta", platform="Apple Music", track_count=kwargs.pop("count", 7))
        return PlaylistCard(summary, on_tap=lambda _s: None, compact_footer=True, **kwargs)

    def test_footer_counts_songs_and_falls_back_to_the_service(self):
        self.assertIn("7 canciones", list(self._texts(self._card())))
        unknown = list(self._texts(self._card(count=None)))
        self.assertIn("Apple", unknown)
        self.assertNotIn("Apple Music", unknown)

    def test_touch_menu_floats_without_making_the_card_taller(self):
        import flet as ft

        desktop, touch = self._card(), self._card(touch_menu=True)
        overlay = touch.content.content
        self.assertIsInstance(overlay, ft.Stack)
        self.assertGreaterEqual((touch._menu_btn.content.width, touch._menu_btn.content.height), (40, 44))
        # Mismas tres filas que en escritorio: el ⋮ va encima y en su sitio queda un hueco.
        before = desktop.content.content.controls
        after = overlay.controls[0].content.controls
        self.assertEqual([c.height for c in before], [c.height for c in after])
        self.assertEqual(desktop._menu_btn.content.height, 24)


if __name__ == "__main__":
    unittest.main()
