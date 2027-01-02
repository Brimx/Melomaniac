"""Mini reproductor: ventana, disposición, aislamiento de la app y estado compartido."""

from __future__ import annotations

import asyncio
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

import flet as ft
import flet_audio as fta

from core.i18n import t
from services import desktop_window, favorites_store, settings_store
from services.lyrics import LyricLine, LyricsResult, LyricWord
from tests.test_player_transport_fixes import _BarCase, _drag, _track
from ui.components.widgets import notify
from ui.player import bar_playback
from ui.player.lyrics_pane import LyricsPane
from ui.player.mini_window import pick_layout
from ui.shell import mini_mode
from ui.theme import tokens as _tok
from ui.theme.icons import PIcons

_CHROME = (13, 7)  # borde invisible de Windows sin barra de título


def _key(key: str, **mods) -> SimpleNamespace:
    return SimpleNamespace(
        key=key, control=None, ctrl=mods.get("ctrl", False), shift=mods.get("shift", False),
        alt=False, meta=False,
    )


class _Page(SimpleNamespace):
    """Cliente simulado: cada parche aplica el tamaño pedido a la página."""

    def __init__(self) -> None:
        super().__init__(
            services=[], overlay=[], title="Melomaniac", width=1187.0, height=643.0, web=False,
            media=None, _dialogs=SimpleNamespace(controls=[]), _ui_scale_host=ft.Container(),
            _mini_host=ft.Container(visible=False),
        )
        self.window = SimpleNamespace(
            width=1200.0, height=650.0, left=40.0, top=30.0, maximized=False, minimized=False,
            min_width=960, min_height=640, max_width=None, max_height=None, alignment=None,
            always_on_top=False, title_bar_buttons_hidden=True, visible=True,
        )
        self.sizes: list[tuple] = []
        self.forced: tuple[float, float] | None = None  # tamaño que impone el escritorio
        self.tasks: list = []
        self.frames: list[tuple] = []  # (visible, título, ancho, mínimo) de cada parche

    def update(self, *_a) -> None:
        win = self.window
        self.sizes.append((win.width, win.height, win.min_width))
        self.frames.append((win.visible, self.title, win.width, win.min_width))
        width, height = self.forced or (win.width, win.height)
        self.width, self.height = width - _CHROME[0], height - _CHROME[1]

    def run_task(self, fn, *args):
        task = asyncio.get_running_loop().create_task(fn(*args))
        self.tasks.append(task)
        return task


class _MiniCase(_BarCase):
    def setUp(self) -> None:
        super().setUp()
        self.visible = True
        for patch in (
            # Sin red ni lecturas del archivo de prueba en segundo plano.
            mock.patch("services.lyrics.get_lyrics", return_value=None),
            mock.patch.object(favorites_store, "FAVORITES_JSON", self.tmp / "favorites.json"),
            mock.patch.object(_tok, "MINI_STEP_MS", 0),
            mock.patch.object(_tok, "MINI_CHECK_MS", 0),
            mock.patch.object(mini_mode, "_MAXIMIZE_SETTLE_S", 0),
            mock.patch.object(desktop_window, "is_wayland", lambda: False),
            mock.patch.object(desktop_window, "is_position_visible", lambda *_a: self.visible),
            mock.patch.object(desktop_window, "fit_below", lambda _l, top, *_a: top),
        ):
            patch.start()
            self.addCleanup(patch.stop)
        self.page = _Page()
        self.bar._page_ref = self.page
        self.ui = SimpleNamespace(
            player_bar=self.bar, player_queue=None, _mobile_shell=None, _panel_descargas=None,
            _panel_inicio=None, _on_page_resize=mock.Mock(), _on_state_changed=mock.Mock(),
            state=SimpleNamespace(log=mock.Mock()),
        )
        self.mini = mini_mode.MiniMode(self.page, self.ui)
        self.bar.queue.set_tracks([self._local("uno"), self._local("dos")])
        self.bar._load_and_play_current()
        self.bar._call_audio = mock.Mock()

    async def asyncTearDown(self) -> None:
        if self.mini.view is not None:
            self.mini.view._cancel_notice()
        await super().asyncTearDown()


class WindowTests(_MiniCase):
    async def test_enter_and_exit_restore_the_window(self):
        win = self.page.window
        await self.mini.enter()
        self.assertTrue(self.mini.active)
        self.assertEqual(self.page.title, "Melomaniac Mini")
        self.assertFalse(self.page._ui_scale_host.visible)
        self.assertTrue(self.page._mini_host.visible)
        width, height = _tok.MINI_SIZES["card"]
        self.assertEqual((win.width, win.height), (width + _CHROME[0], height + _CHROME[1]))
        self.assertEqual((win.min_width, win.max_width), (win.width, win.width))
        self.assertTrue(win.always_on_top)
        self.assertEqual(win.alignment.x, 1.0)  # sin posición guardada
        # Tamaño y mínimo nunca viajan juntos por primera vez.
        target = [s for s in self.page.sizes if s[0] == width + _CHROME[0]]
        self.assertIsNone(target[0][2])

        await self.mini.exit()
        self.assertFalse(self.mini.active)
        self.assertEqual(self.page.title, "Melomaniac")
        self.assertTrue(self.page._ui_scale_host.visible)
        self.assertFalse(self.page._mini_host.visible)
        self.assertIsNone(self.bar._mini_view)
        self.assertEqual((round(win.width), round(win.height)), (1200, 650))
        self.assertEqual((round(win.left), round(win.top)), (40, 30))
        self.assertEqual((win.min_width, win.max_width), (_tok.WINDOW_MIN_W, None))
        self.assertFalse(win.always_on_top)
        self.ui._on_page_resize.assert_called()

    async def test_maximized_window_comes_back_maximized(self):
        self.page.window.maximized = True
        await self.mini.enter()
        self.assertFalse(self.page.window.maximized)
        await self.mini.exit()
        self.assertTrue(self.page.window.maximized)

    async def test_second_press_during_the_change_is_ignored(self):
        await asyncio.gather(self.mini.toggle(), self.mini.toggle())
        self.assertTrue(self.mini.active)

    async def test_failure_halfway_returns_to_the_main_window(self):
        with mock.patch.object(self.mini, "_layout_to", side_effect=RuntimeError("boom")):
            await self.mini.enter()
        self.assertFalse(self.mini.active)
        self.assertFalse(self.mini.transitioning)
        self.assertTrue(self.page._ui_scale_host.visible)
        self.assertFalse(self.page._mini_host.visible)
        self.assertEqual(self.page.title, "Melomaniac")
        self.assertIsNone(self.bar._mini_view)
        self.assertEqual(round(self.page.window.width), 1200)

    async def test_size_is_requested_once_more_and_then_accepted(self):
        self.page.forced = (960.0, 640.0)
        with mock.patch.object(self.mini, "_apply", wraps=self.mini._apply) as apply:
            await self.mini.enter()
        self.assertEqual(apply.await_count, 2)
        self.assertTrue(self.mini.active)
        self.assertEqual(self.mini.view.mode, "panel")  # la mayor que cabe en lo impuesto

    async def test_does_not_open_over_a_dialog_or_the_welcome(self):
        self.page._dialogs.controls.append(ft.AlertDialog(open=True))
        await self.mini.enter()
        self.assertFalse(self.mini.active)
        self.page._dialogs.controls.clear()
        self.ui._dismiss_onboarding = lambda: None
        await self.mini.enter()
        self.assertFalse(self.mini.active)

    async def test_saved_position_off_screen_falls_back_to_the_corner(self):
        settings_store.set_mini_prefs(left=-5000.0, top=-5000.0)
        self.visible = False
        await self.mini.enter()
        self.assertIsInstance(self.page.window.alignment, ft.Alignment)
        self.assertEqual(self.page.window.left, 40.0)
        await self.mini.exit()
        settings_store.set_mini_prefs(left=100.0, top=80.0)
        self.visible = True
        self.page.window.alignment = None
        with mock.patch.object(self.mini, "_apply", wraps=self.mini._apply) as apply:
            await self.mini.enter()
        self.assertEqual(apply.await_args_list[0].args[1], (100.0, 80.0))

    async def test_remembers_size_and_pin(self):
        await self.mini.enter()
        await self.mini.set_mode("pill")
        self.mini.toggle_pin()
        await self.mini.exit()
        await self.mini.enter()
        self.assertEqual(self.mini.view.mode, "pill")
        self.assertFalse(self.page.window.always_on_top)

    async def test_cover_goes_back_to_the_previous_size(self):
        await self.mini.enter()
        await self.mini.set_mode("pill")
        await self.mini.set_mode("cover")
        self.mini.handle_key(_key("Escape"))
        await asyncio.gather(*self.page.tasks)
        self.assertEqual(self.mini.view.mode, "pill")
        self.mini.handle_key(_key("Escape"))
        self.assertTrue(self.mini.active)  # Esc no sale del mini


class LayoutTests(unittest.TestCase):
    def test_largest_layout_that_fits(self):
        for size, expected in (
            ((380, 72), "pill"), ((360, 136), "card"), ((320, 320), "cover"),
            ((359.1, 135.2), "card"), ((2560, 1440), "panel"), ((640, 200), "card"),
            ((360, 560), "panel"), ((640, 400), "cover"),
            ((300, 112), "line"), ((44, 32), "line"),
        ):
            self.assertEqual(pick_layout(*size), expected, size)

    @unittest.skipUnless(sys.platform == "win32", "consulta de monitores de Windows")
    def test_work_area_rejects_positions_outside_every_monitor(self):
        self.assertFalse(desktop_window.is_position_visible(-50_000, -50_000, 360, 136))
        self.assertTrue(desktop_window.is_position_visible(100, 100, 360, 136))


class PlaybackTests(_MiniCase):
    async def test_positions_reach_the_mini_without_focus_and_not_when_minimized(self):
        await self.mini.enter()
        view, bar = self.mini.view, self.bar
        bar._duration_ms = 180_000
        bar.set_window_focused(False)
        bar._position_ms = 60_000
        bar._update_progress_visual(60_000)
        self.assertEqual(view._time_pos.value, "1:00")
        bar.set_ui_suspended(True)
        bar._position_ms = 90_000
        bar._update_progress_visual(90_000)
        self.assertEqual(view._time_pos.value, "1:00")
        bar.set_ui_suspended(False)
        self.assertEqual(view._time_pos.value, "1:30")

    async def test_covered_bar_is_not_repainted_but_catches_up_on_exit(self):
        await self.mini.enter()
        self.bar._on_next_click()
        self.assertEqual(self.mini.view._title.value, "dos")
        self.assertEqual(self.bar._title_txt.value, "uno")
        await self.mini.exit()
        self.assertEqual(self.bar._title_txt.value, "dos")

    async def test_drag_is_cancelled_when_the_track_changes(self):
        await self.mini.enter()
        view = self.mini.view
        self.bar._duration_ms = 180_000
        view._track_width = 100.0
        view._on_scrub_start(None)
        view._on_scrub_update(_drag(50))
        self.bar._on_next_click()
        self.assertFalse(view._scrubbing)
        view._on_scrub_update(_drag(80))
        view._on_scrub_end(None)
        self.assertNotIn("seek", [c.args[0] for c in self.bar._call_audio.call_args_list])

    async def test_keyboard_only_drives_playback(self):
        await self.mini.enter()
        self.bar._duration_ms = 180_000
        self.bar._position_ms = 10_000
        self.bar.set_volume_level(0.5)
        self.mini.handle_key(_key("Arrow Right"))
        self.assertEqual(self.bar.position_ms, 15_000)
        self.mini.handle_key(_key("Arrow Up"))
        self.assertAlmostEqual(self.bar._volume, 0.55)
        self.mini.handle_key(_key("n"))
        self.assertEqual(self.mini.view._title.value, "dos")
        with mock.patch.object(self.bar, "_on_play_pause_click") as play:
            self.mini.handle_key(_key(" "))
            self.assertEqual(play.call_count, 1)
            self.mini.view._focused.add(1)  # el botón enfocado ya responde a Espacio
            self.mini.handle_key(_key(" "))
            self.assertEqual(play.call_count, 1)
        for key in (_key("3", ctrl=True), _key("f", ctrl=True), _key("Delete")):
            self.mini.handle_key(key)
        self.assertTrue(self.mini.active)
        self.mini.handle_key(_key("M", ctrl=True, shift=True))
        await asyncio.gather(*self.page.tasks)
        self.assertFalse(self.mini.active)

    async def test_resolving_shows_in_the_artist_line_and_keeps_the_intent(self):
        await self.mini.enter()
        release = threading.Event()

        def resolve(*_a, **_k):
            release.wait(5)
            return {"url": "https://example.com/a.m4a"}

        with mock.patch.object(bar_playback, "resolve_stream_with_extensions", resolve):
            self.bar.play_tracks([_track("tres")], include_remote=True)
            view = self.mini.view
            self.assertEqual(view._artist.value, t("player.bar.resolving_audio"))
            self.assertEqual(view._play.icon_text.value, PIcons.PAUSE)
            self.bar._on_play_pause_click()
            self.assertEqual(view._play.icon_text.value, PIcons.PLAY)
            release.set()
            await asyncio.gather(*list(self.bar._bg_tasks)[:1])

    async def test_notices_take_the_artist_line(self):
        await self.mini.enter()
        with mock.patch.object(_tok, "MINI_NOTICE_MS", 0):
            notify(self.page, "Guardado")
            self.assertEqual(self.mini.view._artist.value, "Guardado")
            await self.mini.view._notice_task
        self.assertEqual(self.mini.view._artist.value, "Artista")

    async def test_version_choice_waits_for_the_main_window(self):
        await self.mini.enter()
        waiting = asyncio.create_task(self.mini.view.ask_review())
        await asyncio.sleep(0)
        self.assertTrue(self.mini.view._review_btn.visible)
        await self.mini.exit()
        self.assertTrue(await waiting)

    async def test_version_choice_is_dropped_by_another_track(self):
        await self.mini.enter()
        waiting = asyncio.create_task(self.mini.view.ask_review())
        await asyncio.sleep(0)
        self.bar._on_next_click()
        self.assertFalse(await waiting)


async def _settle(page) -> None:
    """Espera los cambios de tamaño y las tareas que lancen."""
    for _ in range(4):
        pending = [task for task in page.tasks if not task.done()]
        if pending:
            await asyncio.gather(*pending)
        await asyncio.sleep(0)


def _texts(control) -> list[str]:
    found, stack = [], [control]
    while stack:
        node = stack.pop()
        if isinstance(node, ft.Text):
            found.append(node.value)
        for name in ("content", "controls"):
            child = getattr(node, name, None)
            if isinstance(child, list):
                stack.extend(reversed(child))
            elif child is not None:
                stack.append(child)
    return found


_SYNCED = LyricsResult(
    lines=[LyricLine(0, "una", (LyricWord(0, "una"),)), LyricLine(5_000, "dos")], synced=True,
)


class _PanelCase(_MiniCase):
    async def _open(self, tab: str) -> None:
        if not self.mini.active:
            await self.mini.enter()
        self.mini.open_panel(tab)
        await _settle(self.page)

    def _cache_lyrics(self) -> None:
        for item in self.bar.queue.ordered_tracks():
            self.bar._lyrics_cache[LyricsPane._track_key(item)] = _SYNCED


class PanelTests(_PanelCase):
    async def test_buttons_open_their_tab_and_closing_returns_to_the_size_before(self):
        await self.mini.enter()
        for size in ("card", "pill", "cover"):
            await self.mini.set_mode(size)
            self.mini.view._more.on_click(None)
            await _settle(self.page)
            self.assertEqual((self.mini.view.mode, self.mini.view.panel.tab), ("panel", "acciones"))
            width, height = _tok.MINI_SIZES["panel"]
            self.assertEqual(
                (self.page.window.width, self.page.window.height),
                (width + _CHROME[0], height + _CHROME[1]),
            )
            self.mini.handle_key(_key("Escape"))
            await _settle(self.page)
            self.assertEqual(self.mini.view.mode, size)
            self.assertIsNone(self.mini.view.panel)

    async def test_the_panel_is_not_the_size_to_come_back_to(self):
        await self.mini.enter()
        await self.mini.set_mode("pill")
        await self._open("cola")
        self.assertEqual(settings_store.get_mini_prefs()["mode"], "pill")
        await self.mini.exit()
        await self.mini.enter()
        self.assertEqual(self.mini.view.mode, "pill")

    async def test_q_opens_the_queue(self):
        await self.mini.enter()
        self.mini.handle_key(_key("q"))
        await _settle(self.page)
        self.assertEqual(self.mini.view.panel.tab, "cola")

    async def test_lyrics_live_only_while_their_tab_is_open(self):
        self._cache_lyrics()
        self.bar._audio_state = fta.AudioState.PLAYING
        await self.mini.enter()
        before = len(self.bar._pos_listeners)
        self.bar.set_window_focused(False)
        self.assertFalse(self.bar._needs_fast_ticker())
        await self._open("letra")
        pane = self.mini.view.panel.lyrics
        self.assertTrue(pane.actively_visible)
        self.assertEqual(len(self.bar._pos_listeners), before + 1)
        self.assertTrue(self.bar._needs_fast_ticker())  # palabra a palabra, también sin foco
        self.bar._duration_ms = 180_000
        self.bar._position_ms = 6_000
        self.bar._update_progress_visual(6_000)
        self.assertEqual(pane._active_idx, 1)
        await self._open("cola")
        self.assertIsNone(self.mini.view.panel.lyrics)
        self.assertFalse(pane.actively_visible)
        self.assertEqual(len(self.bar._pos_listeners), before)
        self.assertFalse(self.bar._needs_fast_ticker())
        await self._open("letra")
        await self.mini.exit()
        self.assertEqual(len(self.bar._pos_listeners), 0)

    async def test_lyrics_follow_the_next_track(self):
        self._cache_lyrics()
        await self._open("letra")
        first = self.mini.view.panel.lyrics._loaded_key
        self.bar._on_next_click()
        self.assertNotEqual(self.mini.view.panel.lyrics._loaded_key, first)

    async def test_growing_upwards_is_undone_when_shrinking(self):
        win = self.page.window
        settings_store.set_mini_prefs(left=100.0, top=850.0)
        with mock.patch.object(desktop_window, "fit_below", lambda _l, top, _w, h, *_a: min(top, 1040 - h)):
            await self.mini.enter()
            win.top = 850.0
            await self._open("cola")
            self.assertAlmostEqual(win.top, 1040 - 567, delta=1)
            self.mini.save_geometry()
            self.assertEqual(settings_store.get_mini_prefs()["top"], 850.0)
            await self.mini.set_mode("back")
            self.assertAlmostEqual(win.top, 850, delta=1)

    async def test_light_follows_the_settings_and_only_drifts_under_the_pointer(self):
        await self._open("cola")
        layer = self.mini.view._layer
        layer.stack.visible = True  # la portada de prueba no tiene colores
        self.assertFalse(any(d.wanted for d in layer.drivers))
        self.mini.view.set_drift(True)
        self.assertTrue(all(d.wanted for d in layer.drivers))
        self.mini.view.set_drift(False)
        self.assertFalse(any(d.wanted for d in layer.drivers))
        with mock.patch.object(settings_store, "get_reduce_motion", return_value=True):
            self.mini.view.set_drift(True)
            self.assertFalse(any(d.wanted for d in layer.drivers))
        self.mini.view.set_drift(True)
        await self.mini.set_mode("card")
        self.assertFalse(any(d.wanted for d in layer.drivers))
        for name in ("get_high_contrast", "get_scene_ambient_bg"):
            with mock.patch.object(settings_store, name, return_value=name == "get_high_contrast"):
                await self._open("cola")
                self.assertIsNone(self.mini.view._layer, name)
                await self.mini.set_mode("card")


class QueueTests(_PanelCase):
    def _many(self, count: int) -> None:
        self.bar.queue.set_tracks([self._local(f"p{i}") for i in range(count)])

    async def test_long_queue_builds_only_the_rows_near_the_view(self):
        self._many(1000)
        self.bar.queue.select(500)
        await self._open("cola")
        queue = self.mini.view.panel.queue
        row_h = _tok.MINI_QUEUE_ROW_H

        def height():
            return queue.list.header.height + len(queue.list.controls) * row_h + queue.list.footer.height

        self.assertLess(len(queue.list.controls), 80)
        self.assertEqual(height(), 1000 * row_h)  # el desplazamiento es el de la cola entera
        self.assertIsNotNone(queue.row(500))
        self.assertEqual(queue.selected, 500)
        self.assertEqual(queue.list.item_extent, _tok.MINI_QUEUE_ROW_H)
        queue._on_scroll(SimpleNamespace(pixels=0.0, viewport_dimension=384.0))
        self.assertIsNotNone(queue.row(0))
        self.assertEqual((queue.list.header.height, height()), (0, 1000 * row_h))
        queue._on_scroll(SimpleNamespace(pixels=999.0 * row_h, viewport_dimension=384.0))
        self.assertIsNotNone(queue.row(999))
        self.assertEqual((queue.list.footer.height, height()), (0, 1000 * row_h))

    async def test_rows_play_remove_and_reorder(self):
        self._many(5)
        await self._open("cola")
        queue = self.mini.view.panel.queue

        def names():
            return [item.track.name for item in self.bar.queue.ordered_tracks()]

        def controls(index):
            return queue.row(index).content.controls

        controls(2)[0].on_click(None)
        self.assertEqual(self.bar.queue.current.track.name, "p2")
        self.assertEqual(self.mini.view._title.value, "p2")
        self.assertEqual(queue.selected, 2)
        self.assertEqual(controls(2)[0].tooltip, t("player.mini.queue_current", title="p2", artist="Artista"))
        button = controls(2)[0]
        controls(3)[0].on_click(None)
        self.assertIs(controls(2)[0], button)  # sustituirla perdería el foco
        self.assertEqual(button.tooltip, t("player.mini.queue_play", title="p2", artist="Artista"))
        controls(0)[2].on_click(None)
        self.assertEqual(names(), ["p1", "p2", "p3", "p4"])
        queue._on_reorder(SimpleNamespace(old_index=3, new_index=0))
        self.assertEqual(names(), ["p4", "p1", "p2", "p3"])
        self.assertIn("p4", _texts(queue.row(0)))

    async def test_arrows_move_the_selection_and_not_the_volume(self):
        self._many(5)
        await self._open("cola")
        queue = self.mini.view.panel.queue
        self.mini.view._focused.clear()
        self.bar.set_volume_level(0.5)
        self.mini.handle_key(_key("Arrow Down"))
        self.mini.handle_key(_key("Arrow Down"))
        self.assertEqual((queue.selected, self.bar._volume), (2, 0.5))
        self.mini.handle_key(SimpleNamespace(
            key="Arrow Up", control=None, ctrl=False, shift=False, alt=True, meta=False))
        self.assertEqual(
            [i.track.name for i in self.bar.queue.ordered_tracks()], ["p0", "p2", "p1", "p3", "p4"])
        self.assertEqual(queue.selected, 1)
        self.mini.handle_key(_key("Delete"))
        self.assertEqual(
            [i.track.name for i in self.bar.queue.ordered_tracks()], ["p0", "p1", "p3", "p4"])
        self.mini.handle_key(_key("Enter"))
        self.assertEqual(self.bar.queue.current.track.name, "p1")
        # En otra pestaña las flechas vuelven a ser el volumen.
        await self._open("acciones")
        self.mini.handle_key(_key("Arrow Up"))
        self.assertAlmostEqual(self.bar._volume, 0.55)

    async def test_empty_queue_says_so(self):
        self.bar.queue.set_tracks([])
        await self._open("cola")
        queue = self.mini.view.panel.queue
        self.assertTrue(queue._empty.visible)
        self.assertFalse(queue.list.visible)
        self.mini.handle_key(_key("Arrow Down"))
        self.mini.handle_key(_key("Enter"))

    async def test_tabs_are_reachable_and_move_with_the_arrows(self):
        await self._open("cola")
        view = self.mini.view
        view.panel.tab_buttons["cola"].on_focus(None)
        self.mini.handle_key(_key("Arrow Right"))
        await _settle(self.page)
        self.assertEqual(view.panel.tab, "acciones")


class ActionTests(_PanelCase):
    async def _rows(self) -> dict:
        self.bar._on_view_artist = mock.Mock()
        self.bar._on_view_album = mock.Mock()
        self.bar._on_add_to_playlist = mock.Mock()
        await self._open("acciones")
        panel = self.mini.view.panel
        labels = [a.label for a in self.bar.build_active_track_actions()]
        return dict(zip(labels, panel._actions.controls))

    async def test_actions_that_need_the_app_go_back_first(self):
        for key, name in (
            ("search.btn.view_artist", "_on_view_artist"),
            ("search.btn.view_album", "_on_view_album"),
            ("search.detail.add_to_playlist", "_on_add_to_playlist"),
        ):
            rows = await self._rows()
            seen: list[bool] = []
            getattr(self.bar, name).side_effect = lambda *_a: seen.append(self.mini.active)
            self.assertIn(t("player.mini.opens_app"), _texts(rows[t(key)]))
            rows[t(key)].on_click(None)
            for _ in range(20):
                await asyncio.sleep(0.01)
            self.assertEqual(seen, [False], key)

    async def test_favorite_and_remove_stay_in_the_mini(self):
        rows = await self._rows()
        self.assertNotIn(t("player.mini.opens_app"), _texts(rows[t("player.bar.favorite_add")]))
        rows[t("player.bar.favorite_add")].on_click(None)
        await asyncio.sleep(0.01)
        self.assertTrue(self.mini.active)
        self.assertIn(
            t("player.bar.favorite_remove"), _texts(self.mini.view.panel._actions))
        labels = [a.label for a in self.bar.build_active_track_actions()]
        row = self.mini.view.panel._actions.controls[labels.index(t("player.queue.remove"))]
        row.on_click(None)
        await asyncio.sleep(0.01)
        self.assertTrue(self.mini.active)
        self.assertEqual(self.bar.queue.current.track.name, "dos")
        self.assertEqual(self.mini.view._title.value, "dos")


class WaylandTests(_PanelCase):
    def setUp(self) -> None:
        super().setUp()
        self.env = {"HYPRLAND_INSTANCE_SIGNATURE": "x"}
        for patch in (
            mock.patch.object(desktop_window, "is_wayland", lambda: True),
            mock.patch.object(desktop_window, "compositor", lambda: "hyprland"),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    async def test_the_window_is_hidden_while_it_changes_title_and_size(self):
        width = _tok.MINI_SIZES["card"][0] + _CHROME[0]
        self.page.frames.clear()
        await self.mini.enter()
        frames = self.page.frames
        self.assertEqual(frames[0], (False, "Melomaniac", 1200.0, 960))
        shown = next(i for i, f in enumerate(frames) if i and f[0])
        # Al mostrarse ya lleva el título y el tamaño fijo del mini.
        self.assertEqual(frames[shown][1:], ("Melomaniac Mini", width, width))
        self.assertTrue(all(not f[0] for f in frames[:shown]))
        self.assertIsNone(self.page.window.alignment)
        self.assertEqual(self.page.window.left, 40.0)  # en Wayland no hay posición
        self.assertFalse(self.page.window.always_on_top)
        frames.clear()
        await self.mini.exit()
        self.assertFalse(frames[0][0])
        self.assertEqual(frames[0][1], "Melomaniac Mini")
        self.assertTrue(self.page.window.visible)
        self.assertEqual(self.page.title, "Melomaniac")

    async def test_a_failure_while_hidden_still_shows_the_window(self):
        with mock.patch.object(self.mini, "_layout_to", side_effect=RuntimeError("boom")):
            await self.mini.enter()
        self.assertFalse(self.mini.active)
        self.assertTrue(self.page.window.visible)
        self.assertTrue(self.page.frames[-1][0])
        await self.mini.enter()
        with mock.patch.object(self.mini, "_set_limits", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                await self.mini.exit()
        self.assertTrue(self.page.window.visible)
        self.assertFalse(self.mini.active)

    async def test_pin_explains_the_rule_and_is_never_shown_as_on(self):
        await self.mini.enter()
        view = self.mini.view
        self.assertEqual(view._artist.value, t("player.mini.pin_notice"))
        self.assertEqual(view._pin.icon_text.value, PIcons.PUSH_PIN_SLASH)
        self.assertFalse(view._pin.disabled)
        view._pin.on_click(None)
        await _settle(self.page)
        self.assertEqual((view.mode, view.panel.tab), ("panel", "acciones"))
        texts = _texts(view.panel._actions)
        self.assertIn(desktop_window.PIN_RULES["hyprland"], texts)
        self.assertIn(t("player.mini.pin_help_rule", name="Hyprland"), texts)
        copy = view.panel._action_buttons[1]
        clip = SimpleNamespace(set=mock.AsyncMock())
        with mock.patch("ui.dialogs.feedback_dialog._ensure_clipboard", return_value=clip):
            copy.on_click(None)
            await asyncio.sleep(0.01)
        clip.set.assert_awaited_once_with(desktop_window.PIN_RULES["hyprland"])
        view.panel._action_buttons[2].on_click(None)  # «Ya lo configuré»
        self.assertEqual(settings_store.get_mini_prefs()["pin_done"], "hyprland")
        self.assertEqual(self.mini.pin_state, "manual")
        self.assertEqual(view._pin.icon_text.value, PIcons.PUSH_PIN)
        self.assertEqual(view._pin.tooltip, t("player.mini.pin_manual"))
        self.assertNotIn(desktop_window.PIN_RULES["hyprland"], _texts(view.panel._actions))

    async def test_the_notice_appears_only_the_first_time(self):
        await self.mini.enter()
        self.assertEqual(self.mini.view._artist.value, t("player.mini.pin_notice"))
        await self.mini.exit()
        await self.mini.enter()
        self.assertEqual(self.mini.view._artist.value, "Artista")

    def test_instructions_per_desktop(self):
        for name, text in (
            ("niri", t("player.mini.pin_help_niri")),
            ("sway", t("player.mini.pin_help_rule", name="Sway")),
            ("gnome", t("player.mini.pin_help_menu")),
            ("xfce", t("player.mini.pin_help_menu")),
            ("kde", f"{t('player.mini.pin_help_menu')} {t('player.mini.pin_help_kde')}"),
            ("unknown", t("player.mini.pin_help_unknown")),
        ):
            with mock.patch.object(desktop_window, "compositor", lambda: name):
                help_ = self.mini.pin_instructions()
            self.assertEqual(help_.text, text, name)
            self.assertEqual(help_.rule, desktop_window.PIN_RULES.get(name, ""), name)
            self.assertFalse(help_.where.startswith("player."), name)


class DesktopDetectionTests(unittest.TestCase):
    def _compositor(self, env: dict, platform: str = "linux") -> str:
        with mock.patch.object(desktop_window.sys, "platform", platform), \
                mock.patch.dict(desktop_window.os.environ, env, clear=True):
            return desktop_window.compositor()

    def test_compositor_wins_over_the_desktop(self):
        wayland = {"WAYLAND_DISPLAY": "wayland-1", "XDG_CURRENT_DESKTOP": "XFCE"}
        for variable, name in (
            ("HYPRLAND_INSTANCE_SIGNATURE", "hyprland"), ("NIRI_SOCKET", "niri"),
            ("SWAYSOCK", "sway"), ("LABWC_PID", "labwc"), ("WAYFIRE_SOCKET", "wayfire"),
        ):
            self.assertEqual(self._compositor({**wayland, variable: "1"}), name)
        self.assertEqual(self._compositor(wayland), "xfce")
        for desktop, name in (("ubuntu:GNOME", "gnome"), ("KDE", "kde"), ("LXQt", "unknown")):
            self.assertEqual(
                self._compositor({"XDG_SESSION_TYPE": "wayland", "XDG_CURRENT_DESKTOP": desktop}), name)

    def test_x11_and_other_systems_have_no_compositor(self):
        env = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "1"}
        self.assertEqual(self._compositor({**env, "GDK_BACKEND": "x11"}), "")
        self.assertEqual(self._compositor({"DISPLAY": ":0"}), "")
        self.assertEqual(self._compositor(env, "win32"), "")

    def test_x11_monitors_from_xrandr(self):
        output = (
            "Screen 0: minimum 8 x 8\n"
            "eDP-1 connected primary 1920x1080+0+0 (normal left) 344mm x 194mm\n"
            "HDMI-1 connected 2560x1440+1920+0 (normal) 600mm x 340mm\n"
            "DP-1 disconnected (normal left)\n"
        )
        run = mock.Mock(return_value=SimpleNamespace(stdout=output))
        with mock.patch.object(desktop_window.sys, "platform", "linux"), \
                mock.patch.dict(desktop_window.os.environ, {"DISPLAY": ":0"}, clear=True), \
                mock.patch.object(desktop_window.subprocess, "run", run):
            self.assertTrue(desktop_window.is_position_visible(100, 100, 360, 136))
            self.assertTrue(desktop_window.is_position_visible(2000, 1200, 360, 136))
            self.assertFalse(desktop_window.is_position_visible(100, 1200, 360, 136))
            self.assertEqual(desktop_window.fit_below(100, 900, 360, 560), 520)
            # Con escala 2 Flet habla en px lógicos.
            self.assertFalse(desktop_window.is_position_visible(2500, 100, 360, 136, 2.0))
            run.side_effect = FileNotFoundError()
            self.assertFalse(desktop_window.is_position_visible(100, 100, 360, 136))

    def test_mac_work_areas_are_turned_upside_down(self):
        def rect(x, y, w, h):
            return SimpleNamespace(
                origin=SimpleNamespace(x=x, y=y), size=SimpleNamespace(width=w, height=h))

        screen = SimpleNamespace(
            frame=lambda: rect(0, 0, 1440, 900), visibleFrame=lambda: rect(0, 70, 1440, 805))
        appkit = SimpleNamespace(NSScreen=SimpleNamespace(screens=lambda: [screen]))
        with mock.patch.object(desktop_window.sys, "platform", "darwin"), \
                mock.patch.dict(sys.modules, {"AppKit": appkit}):
            self.assertTrue(desktop_window.is_position_visible(100, 100, 360, 136))
            self.assertFalse(desktop_window.is_position_visible(100, 900, 360, 136))
            self.assertEqual(desktop_window.fit_below(100, 700, 360, 560), 830 - 560)


class HiddenAppTests(unittest.TestCase):
    def test_resize_does_not_touch_the_hidden_app(self):
        from core.state import AppState
        from ui.shell.main_ui import PlaylistManagerUI

        page = SimpleNamespace(
            width=1200.0, height=700.0, overlay=[], services=[], update=mock.Mock(),
            launch_url=lambda _u: None, run_task=mock.Mock(),
        )
        ui = PlaylistManagerUI(page, AppState(service=None))
        ui.mini.active = True
        with mock.patch.object(ui.mini, "on_page_resize") as layout, \
                mock.patch.object(ui, "_sync_rail_breakpoint", create=True) as rail:
            page.update.reset_mock()
            page.on_resize(None)
        layout.assert_called_once()
        page.update.assert_not_called()
        rail.assert_not_called()


if __name__ == "__main__":
    unittest.main()
