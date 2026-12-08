"""tests/test_android_ui.py — Pruebas unitarias de la capa UI móvil y compacta."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from core.models import LoadState, Track, TransferState
from ui.components.widgets import adapt_dialog_for_compact, app_dialog
from ui.mobile import (
    is_android,
    is_compact,
    parse_mobile_args,
    set_mobile_preview,
)
from ui.mobile.manage_mobile import CompactTrackRow, MobileManageView
from ui.mobile.mini_player import MobileMiniPlayer
from ui.mobile.shell import (
    CONFIG_MODULE_IDX,
    MOBILE_NAV_DESTS,
    MobileShell,
    handle_mobile_back,
)
from ui.shell.nav_rail import HOME_MODULE_IDX, SEARCH_MODULE_IDX
from ui.theme.tokens import MOBILE_TOUCH_TARGET


def _fake_page(width: float = 390, height: float = 844, platform: str = "linux") -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.platform = platform
    page.window = SimpleNamespace(width=width, height=height)
    page.overlay = []
    page.services = []
    page.controls = []
    page.show_dialog = MagicMock()
    page.update = MagicMock()
    return page


class TestPlatformHelpers(unittest.TestCase):
    def tearDown(self) -> None:
        set_mobile_preview(False)

    def test_parse_mobile_args(self) -> None:
        self.assertIsNone(parse_mobile_args([]))
        self.assertEqual(parse_mobile_args(["--mobile"]), (390, 844))
        self.assertEqual(parse_mobile_args(["--mobile=360x800"]), (360, 800))

    def test_is_compact_desktop_vs_mobile(self) -> None:
        set_mobile_preview(False)
        desktop = _fake_page(width=1280, height=720, platform="linux")
        mobile = _fake_page(width=390, height=844, platform="linux")
        android = _fake_page(width=900, height=1200, platform="android")

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLET_APP_STORAGE_DATA", None)
            os.environ.pop("ANDROID_ROOT", None)
            self.assertFalse(is_android(desktop))
            self.assertFalse(is_compact(desktop))
            self.assertTrue(is_compact(mobile))
            self.assertTrue(is_android(android))
            self.assertTrue(is_compact(android))

        set_mobile_preview(True)
        self.assertTrue(is_compact(desktop))


class TestMobileShellAndBackPriority(unittest.TestCase):
    def _make_ui_stub(self, *, current_module: int = HOME_MODULE_IDX) -> SimpleNamespace:
        page = _fake_page(width=390, height=844)
        pb = MagicMock()
        pb.queue = SimpleNamespace(current=None)
        pb.is_playing = False
        pb._now_playing_scene = None
        pb.close_now_playing_scene = MagicMock()
        selected: list[int] = []

        ui = SimpleNamespace(
            page=page,
            player_bar=pb,
            player_queue=SimpleNamespace(is_open=False, set_open=MagicMock()),
            _current_module=current_module,
            _active_mobile_sheet=None,
            _panel_biblioteca=None,
            _panel_buscar=None,
        )

        def _select(idx: int) -> None:
            ui._current_module = idx
            selected.append(idx)

        ui._select_module = _select
        ui._selected_history = selected
        return ui

    def test_shell_structure_and_destinations(self) -> None:
        ui = self._make_ui_stub()
        stack = ft.Stack(controls=[], expand=True)
        shell = MobileShell(ui, stack, ui.player_bar, on_select_module=ui._select_module)

        self.assertIsInstance(shell, ft.SafeArea)
        self.assertIsInstance(shell.nav_bar, ft.NavigationBar)
        self.assertEqual(len(shell.nav_bar.destinations), 5)
        self.assertEqual(
            [m for m, _, _ in MOBILE_NAV_DESTS],
            [HOME_MODULE_IDX, SEARCH_MODULE_IDX, 0, 1, 2],
        )
        self.assertIsInstance(shell.mini_player, MobileMiniPlayer)

        # Config gear icon navigates to Config (idx 3) and toggles back
        shell._on_config_tap()
        self.assertEqual(ui._current_module, CONFIG_MODULE_IDX)
        shell.sync_module(CONFIG_MODULE_IDX)
        shell._on_config_tap()
        self.assertEqual(ui._current_module, HOME_MODULE_IDX)

    def test_back_button_strict_priority(self) -> None:
        ui = self._make_ui_stub(current_module=1)

        # 1. Now Playing tiene la máxima prioridad
        ui.player_bar._now_playing_scene = SimpleNamespace(is_open=True)
        self.assertEqual(handle_mobile_back(ui), "now_playing")
        ui.player_bar.close_now_playing_scene.assert_called_once()
        ui.player_bar._now_playing_scene = None

        # 2. Diálogos / BottomSheets abiertos
        sheet = ft.BottomSheet(content=ft.Container(), open=True)
        ui._active_mobile_sheet = sheet
        self.assertEqual(handle_mobile_back(ui), "dialog")
        self.assertFalse(sheet.open)

        dlg = ft.AlertDialog(open=True)
        ui.page.overlay.append(dlg)
        self.assertEqual(handle_mobile_back(ui), "dialog")
        self.assertFalse(dlg.open)

        # 3. Detalle de playlist abierto en Biblioteca
        closed_detail = []
        ui._panel_biblioteca = SimpleNamespace(
            _detail_open=True,
            close_detail=lambda: closed_detail.append(True),
        )
        self.assertEqual(handle_mobile_back(ui), "detail")
        self.assertEqual(closed_detail, [True])
        ui._panel_biblioteca._detail_open = False

        # 4. Otro módulo -> volver a Inicio
        self.assertEqual(handle_mobile_back(ui), "home")
        self.assertEqual(ui._current_module, HOME_MODULE_IDX)

        # 5. Ya en Inicio sin overlays -> permitir salida
        self.assertEqual(handle_mobile_back(ui), "exit")


class TestMiniPlayerAndManageMobile(unittest.TestCase):
    def test_mini_player_sync_and_actions(self) -> None:
        page = _fake_page(width=390, height=844)
        track = Track(
            id="t1",
            name="Nujabes - Luv(sic)",
            artist="Nujabes",
            album="Modal Soul",
            duration="4:46",
            img_url="",
            platform="YouTube Music",
        )
        pb = MagicMock()
        pb.queue = SimpleNamespace(current=None)
        pb.is_playing = False
        pb._position_ms = 0
        pb._duration_ms = 1000

        mini = MobileMiniPlayer(page, pb)
        self.assertFalse(mini.visible)

        pb.queue.current = SimpleNamespace(track=track, path="")
        pb.is_playing = True
        pb._position_ms = 500
        pb._duration_ms = 1000
        mini.sync_from_player()
        self.assertTrue(mini.visible)
        self.assertEqual(mini._title_text.value, "Nujabes - Luv(sic)")
        self.assertAlmostEqual(mini._progress_bar.value, 0.5)

        mini._on_play_pause()
        pb._on_play_pause_click.assert_called_once()
        mini._on_open_now_playing()
        pb.open_now_playing_scene.assert_called_once()

    def test_compact_track_row_and_manage_mobile(self) -> None:
        track = Track(
            id="t2",
            name="Track A",
            artist="Artist A",
            album="Album A",
            duration="3:12",
            img_url="",
            platform="YouTube Music",
        )
        row = CompactTrackRow(track)
        self.assertTrue(getattr(row, "_isolated", False))

        page = _fake_page(width=390, height=844)
        state = SimpleNamespace(
            source="YouTube Music",
            destination="Spotify",
            tracks=[track],
            load_state=LoadState.READY,
            transfer_state=TransferState.IDLE,
            download_state=TransferState.IDLE,
        )
        ui_stub = SimpleNamespace(
            page=page,
            state=state,
            _sidebar=ft.Container(width=280),
            _content=ft.Container(expand=True),
        )
        mm = MobileManageView(ui_stub)
        self.assertTrue(mm._action_bar.visible)
        self.assertGreaterEqual(mm._btn_transfer.height, MOBILE_TOUCH_TARGET)

        mm.open_source_dest_sheet()
        page.show_dialog.assert_called_once()
        self.assertIsInstance(mm._sheet, ft.BottomSheet)
        self.assertTrue(mm.close_source_dest_sheet())


class TestDialogsAndConfigAndroid(unittest.TestCase):
    def tearDown(self) -> None:
        set_mobile_preview(False)

    def test_dialog_width_capped_and_scrollable_on_compact(self) -> None:
        set_mobile_preview(False)
        compact_page = _fake_page(width=360, height=800)
        desktop_page = _fake_page(width=1280, height=800)

        dlg_compact = app_dialog("Título", ft.Text("Hola"), [], width=620, page=compact_page)
        self.assertTrue(dlg_compact.scrollable)
        self.assertLessEqual(dlg_compact.content.width, 360 - 32)

        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLET_APP_STORAGE_DATA", None)
            os.environ.pop("ANDROID_ROOT", None)
            dlg_desktop = app_dialog("Título", ft.Text("Hola"), [], width=620, page=desktop_page)
            self.assertFalse(dlg_desktop.scrollable)
            self.assertEqual(dlg_desktop.content.width, 620)

    def test_config_hides_desktop_only_items_on_android(self) -> None:
        from ui.views.config_sections import build_accesibilidad_section, build_acerca_section

        android_view = SimpleNamespace(
            _page_ref=_fake_page(width=390, height=844, platform="android"),
            _persist_bool=MagicMock(),
            _on_enhanced_focus_change=MagicMock(),
            _on_ui_scale_change=MagicMock(),
            _on_font_scale_change=MagicMock(),
            _on_check_updates=MagicMock(),
            _on_install_ffmpeg=MagicMock(),
            _on_show_welcome=MagicMock(),
            _on_open_feedback=MagicMock(),
            _on_show_legal_notice=MagicMock(),
            select_section=MagicMock(),
        )
        acerca_android = build_acerca_section(android_view, wide=False)
        # En Android solo se muestra about_card (sin shortcut_card ni shortcuts_disclosure)
        self.assertEqual(len(acerca_android), 1)

        desktop_view = SimpleNamespace(**{**android_view.__dict__, "_page_ref": _fake_page(width=1280, height=800, platform="linux")})
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLET_APP_STORAGE_DATA", None)
            os.environ.pop("ANDROID_ROOT", None)
            acerca_desktop = build_acerca_section(desktop_view, wide=False)
            self.assertEqual(len(acerca_desktop), 3)

        acc_android = build_accesibilidad_section(android_view)
        self.assertEqual(len(acc_android), 3)

    def test_no_hardcoded_hex_or_raw_animation_in_mobile_ui(self) -> None:
        mobile_dir = Path(__file__).resolve().parents[1] / "ui" / "mobile"
        hex_re = re.compile(r'["\']#[0-9A-Fa-f]{6,8}["\']')
        anim_re = re.compile(r"ft\.Animation\(\s*\d+")
        for py_file in mobile_dir.glob("*.py"):
            src = py_file.read_text(encoding="utf-8")
            self.assertIsNone(hex_re.search(src), f"Hardcoded hex found in {py_file.name}")
            self.assertNotIn("ft.Colors", src, f"ft.Colors found in {py_file.name}")
            self.assertIsNone(anim_re.search(src), f"Hardcoded ft.Animation(<ms>) in {py_file.name}")

    def test_no_expand_inside_wrap_or_unbounded_scrollable_on_compact(self) -> None:
        """Evita ErrorWidget gris de Flutter (Expanded dentro de Wrap o SingleChildScrollView)."""
        from ui.setup.onboarding import OnboardingView

        def _assert_tree_flutter_safe(
            node,
            *,
            inside_wrap: bool = False,
            unbounded_scroll: bool = False,
            parent_axis: str = "vertical",
        ) -> None:
            if node is None:
                return
            if inside_wrap:
                self.assertIsNone(
                    getattr(node, "expand", None),
                    f"Child {type(node).__name__} has expand inside Row(wrap=True)",
                )
            if unbounded_scroll and parent_axis == "vertical":
                self.assertIsNone(
                    getattr(node, "expand", None),
                    f"Child {type(node).__name__} has vertical expand inside unbounded scrollable",
                )
            has_h = isinstance(getattr(node, "height", None), (int, float))
            is_row = isinstance(node, ft.Row)
            is_wrap = is_row and bool(getattr(node, "wrap", False))
            is_scroll = getattr(node, "scroll", None) not in (None, False)
            next_unbounded = True if (is_scroll and not is_row) else (False if has_h else unbounded_scroll)
            child_axis = "horizontal" if is_row else "vertical"

            inner = getattr(node, "content", None)
            if inner is not None:
                _assert_tree_flutter_safe(
                    inner,
                    inside_wrap=False,
                    unbounded_scroll=next_unbounded,
                    parent_axis="vertical",
                )
            controls = getattr(node, "controls", None)
            if isinstance(controls, (list, tuple)):
                for child in controls:
                    _assert_tree_flutter_safe(
                        child,
                        inside_wrap=is_wrap,
                        unbounded_scroll=next_unbounded,
                        parent_axis=child_axis,
                    )

        # 1. OnboardingView en modo compacto/Android
        compact_page = _fake_page(width=390, height=844, platform="android")
        ob = OnboardingView(compact_page, on_connect=lambda: None, on_close=lambda: None, bg_mode="none")
        _assert_tree_flutter_safe(ob)

        # 2. adapt_dialog_for_compact sanea expand dentro de diálogo scrollable y Row(wrap=True)
        bad_child = ft.Text("A", expand=True)
        bad_wrap = ft.Row(controls=[bad_child], wrap=True)
        bad_col = ft.Column(controls=[bad_wrap, ft.Container(expand=True)], expand=True)
        dlg = app_dialog("Test", bad_col, [], width=600, page=compact_page)
        self.assertTrue(dlg.scrollable)
        _assert_tree_flutter_safe(dlg.content, unbounded_scroll=True)


if __name__ == "__main__":
    unittest.main()
