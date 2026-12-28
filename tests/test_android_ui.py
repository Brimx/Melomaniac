"""tests/test_android_ui.py — Pruebas unitarias de la capa UI móvil y compacta."""

from __future__ import annotations

import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core.i18n import t
from core.models import LoadState, Track, TransferState
from ui.components.widgets import app_dialog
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
    MobileNavBar,
    MobileShell,
    bind_android_back,
    handle_mobile_back,
)
from ui.shell.catalog_panel import CatalogController
from ui.shell.main_layout import LayoutController
from ui.shell.nav_rail import FLOW_MODULE_IDX, HOME_MODULE_IDX, SEARCH_MODULE_IDX, SYNC_MODULE_IDX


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
    def test_root_back_confirms_exit_only_after_shell_reaches_home(self) -> None:
        import asyncio

        view = SimpleNamespace(confirm_pop=AsyncMock())
        outcomes = iter(("dialog", "home", "exit"))
        bind_android_back(view, lambda: next(outcomes))
        self.assertFalse(view.can_pop)
        for _ in range(3):
            asyncio.run(view.on_confirm_pop(None))
        self.assertEqual([call.args for call in view.confirm_pop.await_args_list], [(False,), (False,), (True,)])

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
        self.assertIsInstance(shell.nav_bar, MobileNavBar)
        self.assertEqual(len(shell.nav_bar.destinations), 5)
        self.assertEqual(
            [m for m, _, _ in MOBILE_NAV_DESTS],
            [HOME_MODULE_IDX, SEARCH_MODULE_IDX, 0, 1, FLOW_MODULE_IDX],
        )
        self.assertIsInstance(shell.mini_player, MobileMiniPlayer)
        self.assertTrue(hasattr(shell.mini_player, "_disc"))
        self.assertTrue(hasattr(shell.mini_player, "_next_btn"))

        # Config gear icon navigates to Config (idx 3), unselects bottom nav, and toggles back
        shell._on_config_tap()
        self.assertEqual(ui._current_module, CONFIG_MODULE_IDX)
        shell.sync_module(CONFIG_MODULE_IDX)
        self.assertEqual(shell.nav_bar.selected_index, -1)
        shell.sync_module(CONFIG_MODULE_IDX)
        shell._on_config_tap()
        self.assertEqual(ui._current_module, HOME_MODULE_IDX)

    def test_secondary_navigation_restores_origin_and_download_indicator(self):
        ui = self._make_ui_stub(current_module=1)
        shell = MobileShell(ui, ft.Stack(), ui.player_bar, on_select_module=ui._select_module)
        ui._mobile_shell = shell
        actions = shell._secondary_actions()
        self.assertEqual(
            [action.heading_before for action in actions],
            [
                t("nav.group.music"), None,
                t("nav.group.operations"), None, None,
                t("nav.group.application"),
            ],
        )
        menu = shell._more_btn.open_menu()
        self.assertEqual(
            [item.content.value for item in menu.menu_card.content.controls
             if isinstance(item.content, ft.Text)],
            [t("nav.group.music"), t("nav.group.operations"), t("nav.group.application")],
        )
        self.assertEqual(handle_mobile_back(ui), "dialog")
        actions[3].on_click()
        self.assertEqual(ui._current_module, SYNC_MODULE_IDX)
        shell.sync_module(ui._current_module)
        self.assertEqual(shell.nav_bar.selected_index, -1)
        actions[2].on_click()
        shell.sync_module(ui._current_module)
        self.assertEqual(handle_mobile_back(ui), "module")
        self.assertEqual(ui._current_module, SYNC_MODULE_IDX)
        shell.sync_module(ui._current_module)
        self.assertTrue(shell.back_to_origin())
        self.assertEqual(ui._current_module, 1)
        shell.sync_module(1)
        self.assertEqual(shell.nav_bar.selected_index, 3)
        shell.sync_downloads(1)
        self.assertTrue(shell._download_btn.visible)
        shell.sync_downloads(0)
        self.assertFalse(shell._download_btn.visible)
        actions[-1].on_click()
        self.assertEqual(ui._current_module, CONFIG_MODULE_IDX)
        shell.sync_module(ui._current_module)
        self.assertTrue(shell.back_to_origin())
        self.assertEqual(ui._current_module, 1)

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
        row = CompactTrackRow(track, draggable=True)
        self.assertTrue(getattr(row, "_isolated", False))
        self.assertIs(row.track, track)
        self.assertTrue(
            any(isinstance(c, ft.ReorderableDragHandle) for c in row.content.controls)
        )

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
        self.assertEqual(mm._btn_more_wrap.height, mm._btn_transfer.height)
        self.assertEqual(mm._btn_more_wrap.width, mm._btn_more_wrap.height)

        mm.open_source_dest_sheet()
        page.show_dialog.assert_called_once()
        self.assertIsInstance(mm._sheet, ft.BottomSheet)
        self.assertTrue(mm._sheet.draggable)
        self.assertTrue(mm._sheet.dismissible)
        self.assertTrue(mm._sheet.use_safe_area)
        self.assertIsInstance(mm._sheet.content, ft.SafeArea)
        self.assertIsNone(mm._sheet.content.top)
        self.assertFalse(mm._sheet.content.avoid_intrusions_top)
        self.assertTrue(mm._sheet.content.avoid_intrusions_bottom)
        # C3: hoja Fuente -> Playlist -> Destino con selectores estilo PC (PopupMenuButton)
        sheet_col = mm._sheet.content.content.content
        pickers = [
            ctrl
            for block in sheet_col.controls
            for row_c in (getattr(block, "controls", None) or [])
            for ctrl in (getattr(row_c, "controls", None) or [])
            if isinstance(ctrl, ft.PopupMenuButton)
        ]
        self.assertEqual(len(pickers), 2)
        self.assertTrue(all(p.expand for p in pickers))
        # Orden PC: header(0), fuente(1), divider(2), playlist(3), divider(4), destino(5)
        self.assertIsInstance(sheet_col.controls[1], ft.Column)
        self.assertIsInstance(sheet_col.controls[3], ft.Column)
        self.assertIsInstance(sheet_col.controls[5], ft.Column)
        # C4: swipe-down sobre la cabecera cierra la hoja conservando la «×» accesible
        header_gd = sheet_col.controls[0]
        self.assertIsInstance(header_gd, ft.GestureDetector)
        header_gd.on_vertical_drag_update(SimpleNamespace(delta_y=60.0, local_delta=None))
        header_gd.on_vertical_drag_end(SimpleNamespace(primary_velocity=0.0))
        self.assertIsNone(mm._sheet)

        mm.open_source_dest_sheet()
        self.assertTrue(mm.close_source_dest_sheet())

        # A1/F2: adapt_dialog_for_compact acota campos anchos y mantiene botones a ACTION_BTN_H
        from ui.components.widgets import _ghost_btn, _primary_btn, adapt_dialog_for_compact, app_dialog
        from ui.theme.tokens import ACTION_BTN_H

        wide_dd = ft.Dropdown(width=480, options=[])
        dlg = app_dialog(
            "Test",
            ft.Column([wide_dd]),
            [_ghost_btn("Cancelar", None, lambda _: None, height=34), _primary_btn("Aplicar", None, lambda _: None, height=36)],
            width=560,
            page=page,
        )
        adapt_dialog_for_compact(page, dlg)
        self.assertLessEqual(wide_dd.width, 390 - 32 - 24)
        self.assertTrue(all(a.height == ACTION_BTN_H for a in dlg.actions))


class TestManageCatalogLayout(unittest.IsolatedAsyncioTestCase):
    def _build_manage_content(self, page):
        search = AsyncMock(return_value=[{"id": "track", "name": "Test song"}])
        ui = SimpleNamespace(
            page=page,
            state=SimpleNamespace(
                source="YouTube Music",
                destination="Spotify",
                tracks=[],
                load_state=LoadState.IDLE,
                service=SimpleNamespace(search_catalog=search),
            ),
            SKELETON_COUNT=0,
            _sidebar=ft.Container(),
            _content_progress=ft.Container(),
            _contextual_bar=ft.Container(),
            _col_headers=ft.Container(),
            _telemetry=SimpleNamespace(container=ft.Container(visible=False)),
            _catalog_detail_stack=[],
            _catalog_tab="songs",
        )
        catalog = CatalogController(ui)
        ui._on_toggle_catalog_search = catalog._on_toggle_catalog_search
        ui._toggle_catalog_panel = catalog._toggle_catalog_panel
        ui._run_catalog_search = catalog._run_catalog_search
        ui._catalog_panel = catalog.build_catalog_panel()
        layout = LayoutController(ui)
        layout._build_list_and_preview_panels()
        with patch.object(layout, "_sync_workflow_ui"):
            layout._assemble_content_area(ft.Container(), ui._col_headers)
        return ui, search

    async def test_compact_catalog_opens_from_empty_manage_searches_and_closes(self) -> None:
        ui, search = self._build_manage_content(_fake_page(width=360))
        ui._panel_gestion = MobileManageView(ui)
        mounted = ui._panel_gestion.controls[1].content.content.controls
        self.assertTrue(ui._list_area.visible)
        self.assertFalse(ui._catalog_panel.visible)

        explore = ui._empty_state.content.controls[-1].controls[0]
        explore.on_click(None)

        self.assertFalse(ui._list_area.visible)
        self.assertTrue(ui._catalog_panel.visible)
        self.assertTrue(any(control is ui._catalog_panel and control.visible for control in mounted))

        ui._catalog_query_field.value = "Test song"
        await ui._catalog_run_btn.on_click(None)
        search.assert_awaited_once_with("YouTube Music", "Test song", kind="songs", limit=20)
        self.assertEqual(len(ui._catalog_results_lv.controls), 1)

        ui._catalog_close_btn.on_click(None)
        self.assertFalse(ui._catalog_panel.visible)
        self.assertTrue(ui._list_area.visible)
        self.assertTrue(ui._empty_state.visible)

    def test_catalog_is_mounted_once_on_desktop(self) -> None:
        ui, _ = self._build_manage_content(_fake_page(width=1280))
        self.assertEqual(sum(control is ui._catalog_panel for control in ui._content.content.controls), 1)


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

    def test_auth_webview_event_handlers_resolve(self) -> None:
        """Evita IndexError en Flet get_event_field_type por __future__.annotations."""
        import sys
        from flet.controls.control_event import get_event_field_type

        ext_dir = str(Path(__file__).resolve().parents[1] / "extensions" / "flet_auth_webview")
        if ext_dir not in sys.path:
            sys.path.insert(0, ext_dir)
        from flet_auth_webview import AuthWebView

        wv = AuthWebView(url="https://music.youtube.com")
        for field_name in ("on_page_started", "on_page_ended", "on_web_resource_error"):
            ev_type = get_event_field_type(wv, field_name)
            self.assertIsNotNone(ev_type, f"{field_name} no resolvió tipo de evento")

    def test_mobile_base_scale_and_onboarding_compact(self) -> None:
        from ui.components.widgets import scaled_font_size, sync_ui_scale_viewport, ui_scale_factor
        from ui.setup.onboarding import OnboardingView
        from ui.theme.tokens import FS_BODY, FS_SEC, MOBILE_BASE_UI_SCALE

        android_page = _fake_page(width=384, height=832, platform="android")
        desktop_page = _fake_page(width=1280, height=720, platform="linux")
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("FLET_APP_STORAGE_DATA", None)
            os.environ.pop("ANDROID_ROOT", None)
            set_mobile_preview(False)
            self.assertEqual(ui_scale_factor(100, page=desktop_page), 1.0)
            self.assertEqual(ui_scale_factor(100, page=android_page), MOBILE_BASE_UI_SCALE)
            self.assertLess(scaled_font_size(FS_SEC, font_scale=100, page=android_page), FS_SEC)
            self.assertEqual(scaled_font_size(FS_BODY, font_scale=100, page=android_page), FS_BODY)

            # En primer frame Android con width=0 no debe aplicar fallback 1200x650
            zero_android = _fake_page(width=0, height=0, platform="android")
            host = ft.Container()
            zero_android._ui_scale_host = host
            sync_ui_scale_viewport(zero_android, ui_scale=100)
            self.assertIsNone(host.scale)
            self.assertIsNone(host.width)

        ob = OnboardingView(android_page, on_connect=lambda: None, on_close=lambda: None, bg_mode="none")
        self.assertNotIn("system", [s.key for s in ob._steps])
        self.assertAlmostEqual(ob._fill_width(len(ob._steps) - 1), ob._track_w, places=2)
        self.assertIsNone(ob._next_slot.content.width)

    def test_recolor_control_tree_updates_button_style_and_canvas(self) -> None:
        import flet.canvas as cv
        from ui.theme.tokens import _recolor_control_tree

        btn = ft.Button(
            content=ft.Text("Transferir"),
            style=ft.ButtonStyle(
                bgcolor={ft.ControlState.DEFAULT: "#4C82F7", ft.ControlState.HOVERED: "#6B9BFF"},
                side={ft.ControlState.DEFAULT: ft.BorderSide(1.0, "#4C82F7")},
            ),
        )
        canvas = cv.Canvas(shapes=[cv.Circle(10, 10, 5, ft.Paint(color="#804C82F7"))])
        updated = _recolor_control_tree([btn, canvas], {"#4C82F7": "#D94A38", "#6B9BFF": "#E86A5A"})
        self.assertGreater(updated, 0)
        self.assertEqual(btn.style.bgcolor[ft.ControlState.DEFAULT], "#D94A38")
        self.assertEqual(btn.style.side[ft.ControlState.DEFAULT].color, "#D94A38")
        self.assertEqual(canvas.shapes[0].paint.color, "#80D94A38")

    def test_back_consumes_contextual_history_above_home(self) -> None:
        calls = []
        entity = SimpleNamespace(visible=True, _on_detail_back=lambda: calls.append("entity"))
        ui = SimpleNamespace(_entity_view=entity, _current_module=4, page=_fake_page())
        self.assertEqual(handle_mobile_back(ui), "detail")
        self.assertEqual(calls, ["entity"])
        self.assertEqual(ui._current_module, 4)

    def test_mobile_back_closes_library_and_search_details(self) -> None:
        from ui.mobile.shell import handle_mobile_back

        lib_closed: list[bool] = []
        lib_panel = SimpleNamespace(
            _detail=object(),
            _on_back_from_detail=lambda: lib_closed.append(True),
        )
        ui_lib = SimpleNamespace(
            _panel_biblioteca=lib_panel,
            _panel_buscar=None,
            _current_module=1,
            page=_fake_page(),
        )
        self.assertEqual(handle_mobile_back(ui_lib), "detail")
        self.assertEqual(lib_closed, [True])

        search_closed: list[bool] = []
        search_panel = SimpleNamespace(
            _detail_box=SimpleNamespace(visible=True),
            _close_detail=lambda: search_closed.append(True),
        )
        ui_search = SimpleNamespace(
            _panel_biblioteca=None,
            _panel_buscar=search_panel,
            _current_module=5,
            page=_fake_page(),
        )
        self.assertEqual(handle_mobile_back(ui_search), "detail")
        self.assertEqual(search_closed, [True])

    def test_manage_mobile_transfer_uses_run_task_and_actions_sheet_cleans_overlay(self) -> None:
        from ui.mobile.manage_mobile import MobileManageView

        scheduled: list[tuple] = []
        called: list[str] = []
        page = _fake_page()
        page.run_task = lambda fn, *args: scheduled.append((fn, args))

        async def _fake_transfer(_e=None):
            called.append("transfer")

        async def _fake_export():
            called.append("export")

        ui = SimpleNamespace(
            page=page,
            state=SimpleNamespace(source="Spotify", destination="YouTube Music", tracks=[], playlist_meta=None),
            _content=ft.Container(),
            _on_transfer=_fake_transfer,
            _on_organize=lambda _e: called.append("organize"),
            _on_split=lambda _e: called.append("split"),
            _open_merge_dialog=lambda: called.append("merge"),
            _open_export_dialog=_fake_export,
            _on_batch_download=lambda: called.append("download"),
            _on_clear_session=lambda _e: called.append("clear"),
        )
        shell = MobileManageView(ui)
        shell._btn_transfer.on_click(None)
        self.assertEqual(len(scheduled), 1)
        self.assertIs(scheduled[0][0], _fake_transfer)

        shell.open_actions_sheet()
        self.assertEqual(len(page.overlay), 1)
        sheet = page.overlay[0]
        sheet.on_dismiss(None)
        self.assertEqual(len(page.overlay), 0)

    def test_auth_webview_full_flow_for_all_three_platforms_and_back_button(self) -> None:
        import asyncio
        import sys
        import tempfile
        from pathlib import Path
        from services import authentication as auth
        from ui.mobile.auth_webview_dialog import open_auth_webview_dialog
        from ui.mobile.shell import handle_mobile_back

        created_views: list[object] = []

        class _FakeAuthWebView(ft.Container):
            def __init__(self, *, url="", expand=True, on_page_ended=None, on_web_resource_error=None):
                super().__init__(expand=expand)
                self.url = url
                self.on_page_ended = on_page_ended
                self.on_web_resource_error = on_web_resource_error
                self.cookies_to_return: dict[str, str] = {}
                self.cleared = False
                created_views.append(self)

            async def get_cookies(self, _url=None):
                return dict(self.cookies_to_return)

            async def clear_cookies(self):
                self.cleared = True
                return True

        fake_mod = SimpleNamespace(AuthWebView=_FakeAuthWebView)
        platform_cookies = {
            "Spotify": {"sp_dc": "tok_sp_123", "sp_key": "key_456"},
            "Apple Music": {"media-user-token": "mut_abc_789"},
            "YouTube Music": {"SAPISID": "sapi_xyz", "SID": "sid_123"},
        }

        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            with (
                patch.dict(sys.modules, {"flet_auth_webview": fake_mod}),
                patch.object(auth, "CONFIG_DIR", cfg),
                patch.object(auth, "BROWSER_JSON", cfg / "browser.json"),
                patch.object(auth, "ENV_FILE", cfg / ".env"),
                patch.object(auth, "SPOTIFY_COOKIES_JSON", cfg / "spotify_cookies.json"),
            ):
                for plat, cookies in platform_cookies.items():
                    created_views.clear()
                    page = _fake_page()
                    tasks: list = []
                    page.run_task = lambda fn, *a: tasks.append(fn(*a))
                    authed: list[str] = []

                    async def _verify_fail(p):
                        return auth.preflight_result(p, False, auth.RejectedCredentialsMessage("401 fixture"))

                    async def _verify_ok(p):
                        return auth.preflight_result(p, True)

                    # 1) Probe on_page_ended no cierra el WebView; si verify falla, tampoco cierra.
                    ok_open = open_auth_webview_dialog(
                        page, plat, on_authenticated=authed.append, verify_session=_verify_fail
                    )
                    self.assertTrue(ok_open)
                    self.assertEqual(len(page.overlay), 1)
                    wv = created_views[0]
                    wv.cookies_to_return = cookies
                    wv.on_page_ended(None)
                    asyncio.run(tasks.pop())
                    self.assertEqual(len(page.overlay), 1)  # no se cerró solo
                    top_bar = page.overlay[0].content.content.controls[0]
                    top_bar.content.controls[0].controls[-1].on_click(None)
                    asyncio.run(tasks.pop())
                    self.assertEqual(len(page.overlay), 1)
                    self.assertEqual(authed, [])
                    self.assertFalse(auth.read_spotify_cookies() if plat == "Spotify" else (
                        auth.read_env_values()["APPLE_MUSIC_USER_TOKEN"] if plat == "Apple Music"
                        else auth.read_browser_json()
                    ))

                    # Botón Atrás de Android cierra el overlay full-screen
                    ui_stub = SimpleNamespace(page=page, player_bar=None)
                    self.assertEqual(handle_mobile_back(ui_stub), "dialog")
                    self.assertEqual(len(page.overlay), 0)
                    for coro in tasks:
                        asyncio.run(coro)
                    tasks.clear()

                    # 2) Guardar con verificación OK persiste, limpia y cierra
                    created_views.clear()
                    open_auth_webview_dialog(
                        page, plat, on_authenticated=authed.append, verify_session=_verify_ok
                    )
                    wv = created_views[0]
                    wv.cookies_to_return = cookies
                    host = page.overlay[0]
                    top_bar = host.content.content.controls[0]
                    save_btn = top_bar.content.controls[0].controls[-1]
                    save_btn.on_click(None)
                    asyncio.run(tasks.pop())
                    self.assertEqual(len(page.overlay), 0)
                    self.assertTrue(wv.cleared)
                    self.assertEqual(authed, [plat])

                    async def _verify_temporarily_unavailable(p):
                        return auth.preflight_result(p, False, "TLS invalid path")

                    created_views.clear()
                    open_auth_webview_dialog(
                        page, plat, on_authenticated=authed.append,
                        verify_session=_verify_temporarily_unavailable,
                    )
                    wv = created_views[0]
                    wv.cookies_to_return = {k: v + "_new" for k, v in cookies.items()}
                    top_bar = page.overlay[0].content.content.controls[0]
                    top_bar.content.controls[0].controls[-1].on_click(None)
                    asyncio.run(tasks.pop())
                    self.assertEqual(page.overlay, [])
                    self.assertEqual(authed, [plat, plat])
                    if plat == "Spotify":
                        self.assertEqual(auth.read_spotify_cookies()["cookies"]["sp_dc"], "tok_sp_123_new")
                    elif plat == "Apple Music":
                        self.assertEqual(auth.read_env_values()["APPLE_MUSIC_USER_TOKEN"], "mut_abc_789_new")
                    else:
                        self.assertIn("sapi_xyz_new", auth.read_browser_json()["Cookie"])

                self.assertTrue((cfg / "spotify_cookies.json").is_file())
                self.assertTrue((cfg / ".env").is_file())
                self.assertTrue((cfg / "browser.json").is_file())


class TestMobileScrollCollapseB2(unittest.TestCase):
    def test_scroll_collapse_handler_hides_on_down_and_restores_on_top_or_up(self) -> None:
        from ui.components.widgets import make_scroll_collapse_handler

        hdr = ft.Container(visible=True)
        on_scroll, reset = make_scroll_collapse_handler([hdr], cooldown_s=0.0)

        # Lista corta (max_scroll_extent < min_extent) no colapsa
        on_scroll(SimpleNamespace(pixels=40.0, scroll_delta=20.0, max_scroll_extent=60.0))
        self.assertTrue(hdr.visible)

        # Scroll hacia abajo con recorrido suficiente colapsa
        on_scroll(SimpleNamespace(pixels=60.0, scroll_delta=20.0, max_scroll_extent=400.0))
        self.assertFalse(hdr.visible)

        # Scroll hacia arriba con intención vuelve a mostrar
        on_scroll(SimpleNamespace(pixels=35.0, scroll_delta=-25.0, max_scroll_extent=400.0))
        self.assertTrue(hdr.visible)

        # Colapsa de nuevo y al volver arriba (<= 8 px) reaparece siempre
        on_scroll(SimpleNamespace(pixels=80.0, scroll_delta=45.0, max_scroll_extent=400.0))
        self.assertFalse(hdr.visible)
        on_scroll(SimpleNamespace(pixels=0.0, scroll_delta=-2.0, max_scroll_extent=400.0))
        self.assertTrue(hdr.visible)

        # Reset fuerza visible
        on_scroll(SimpleNamespace(pixels=80.0, scroll_delta=80.0, max_scroll_extent=400.0))
        self.assertFalse(hdr.visible)
        reset()
        self.assertTrue(hdr.visible)

    def test_search_view_embeds_filters_in_listview_in_compact_keeping_search_fixed(self) -> None:
        from ui.views.search_view import SearchView

        compact_page = _fake_page(width=390, height=844)
        compact_view = SearchView(compact_page, None, player_bar=MagicMock())
        self.assertIsNotNone(compact_view._compact_filter_wrap)
        self.assertIs(compact_view._results_lv.controls[0], compact_view._compact_filter_wrap)
        self.assertIsNone(compact_view._results_lv.on_scroll)
        self.assertTrue(compact_view._search_field.visible)

        desktop_page = _fake_page(width=1280, height=800)
        desktop_view = SearchView(desktop_page, None, player_bar=MagicMock())
        self.assertIsNone(desktop_view._compact_filter_wrap)
        self.assertIsNone(desktop_view._results_lv.on_scroll)

    def test_playlist_detail_embeds_header_in_listview_for_natural_scroll_a2(self) -> None:
        from core.library_models import PlaylistSummary
        from ui.views.playlist_detail_view import PlaylistDetailView

        summary = PlaylistSummary(platform="Spotify", id="p1", name="Mix", track_count=50)
        compact_page = _fake_page(width=390, height=844)
        detail = PlaylistDetailView(compact_page, summary, service=None, on_back=lambda: None, loader=lambda: [])
        self.assertIsNone(detail._list_view.item_extent)
        self.assertIsNotNone(detail._list_view.on_scroll)
        self.assertIs(detail._list_view.controls[0], detail._detail_header)
        self.assertIs(detail._list_view.controls[1], detail._tracks_header)

        desktop_page = _fake_page(width=1280, height=800)
        desktop_detail = PlaylistDetailView(desktop_page, summary, service=None, on_back=lambda: None, loader=lambda: [])
        self.assertIs(desktop_detail._list_view.controls[0], desktop_detail._detail_header)
        self.assertIsNotNone(desktop_detail._list_view.on_scroll)


class TestBlock4PolishB10B3C5I2(unittest.TestCase):
    def test_library_card_width_fills_two_columns_in_compact_b10(self) -> None:
        from core.library_models import LibraryLoadState
        from ui.theme.tokens import SPACE_3
        from ui.views.library_view import LibraryView

        snap = SimpleNamespace(state=LibraryLoadState.IDLE, items=[], synced_at="", error="")
        fake_state = SimpleNamespace(
            subscribe=lambda _cb: None,
            unsubscribe=lambda _cb: None,
            set_service=lambda _s: None,
            select_platform=lambda _p: None,
            get_snapshot=lambda _p: snap,
            local_folder_summaries=lambda: [],
            downloaded_playlist_summaries=lambda: [],
            imported_manifest_summaries=lambda: [],
            local_folders=[],
            available_platforms=lambda: ["Spotify"],
        )
        compact_page = _fake_page(width=390, height=844)
        view = LibraryView(compact_page, fake_state, service=None)
        w_phone = view._card_width()
        from ui.components.widgets import ui_scale_factor

        eff_w = int(390.0 / (ui_scale_factor(page=compact_page) or 1.0))
        self.assertEqual(w_phone, (eff_w - 28 - SPACE_3 * 2) // 3)
        self.assertGreaterEqual(w_phone, 120)

        # En tablet compacta (600 px) sube a 4+ columnas en vez de inflar tarjetas gigantes
        tablet_page = _fake_page(width=600, height=960)
        tview = LibraryView(tablet_page, fake_state, service=None)
        w_tablet = tview._card_width()
        self.assertLessEqual(w_tablet, 200)
        self.assertGreaterEqual(w_tablet, 120)

        desktop_page = _fake_page(width=1280, height=800)
        dview = LibraryView(desktop_page, fake_state, service=None)
        self.assertEqual(dview._card_width(), 160)

    def test_playlist_detail_compact_groups_secondary_actions_and_shows_loading_c5_b3(self) -> None:
        from core.library_models import PlaylistSummary
        from ui.views.playlist_detail_view import PlaylistDetailView

        summary = PlaylistSummary(
            platform="Apple Music",
            id="p1",
            name="Mix",
            track_count=20,
            external_url="https://music.apple.com/pl/p1",
        )
        compact_page = _fake_page(width=390, height=844)
        detail = PlaylistDetailView(
            compact_page,
            summary,
            service=None,
            on_back=lambda: None,
            on_remove=lambda: None,
            loader=lambda: [],
        )
        # B3: botón abrir externo oculto en cabecera compacta y agrupado en ⋮
        self.assertFalse(detail._open_btn.visible)
        more_labels = [a.label for a in detail._detail_more_actions()]
        self.assertTrue(any("plataforma" in lbl.lower() or "platform" in lbl.lower() for lbl in more_labels))
        # C5: banner de carga visible desde el primer frame
        self.assertTrue(detail._skeleton_wrap.visible)
        self.assertIsNotNone(detail._loading_banner)

    def test_onboarding_appearance_step_present_in_mobile_and_resolves_system_i2(self) -> None:
        from ui.setup.onboarding import ONBOARDING_STEPS, OnboardingView
        from ui.theme.tokens import resolve_effective_theme

        keys = [s.key for s in ONBOARDING_STEPS]
        self.assertIn("appearance", keys)

        light_page = _fake_page(width=390, height=844)
        light_page.platform_brightness = ft.Brightness.LIGHT
        dark_page = _fake_page(width=390, height=844)
        dark_page.platform_brightness = ft.Brightness.DARK
        self.assertEqual(resolve_effective_theme("system", page=light_page), "washi")
        self.assertEqual(resolve_effective_theme("system", page=dark_page), "sala")
        self.assertEqual(resolve_effective_theme("matcha", page=light_page), "matcha")

        ob = OnboardingView(light_page, on_connect=lambda: None, on_close=lambda: None, bg_mode="none")
        mobile_keys = [s.key for s in ob._steps]
        self.assertIn("appearance", mobile_keys)
        app_step = next(s for s in ob._steps if s.key == "appearance")
        opts = app_step.build(ob)
        self.assertEqual(len(opts), 8)  # system + 7 temas

    def test_audit_polish_detail_compact_home_connections_search_history_and_skeletons(self) -> None:
        from core.library_models import PlaylistSummary
        from ui.components.skeletons import SkeletonRow
        from ui.views.download_recovery import build_history_row
        from ui.views.playlist_detail_view import PlaylistDetailView
        from ui.views.search_view import SearchView

        # 1) PlaylistDetailView en compacto: buscador expandido sin overflow, botón ⋮ 40×40 y batch bar con wrap
        summary = PlaylistSummary(platform="Spotify", id="p1", name="Mix", track_count=20)
        compact_page = _fake_page(width=390, height=844)
        detail = PlaylistDetailView(compact_page, summary, service=None, on_back=lambda: None, loader=lambda: [])
        self.assertTrue(detail._search_field.expand)
        self.assertEqual(detail._more_actions_btn.width, 40)
        self.assertEqual(detail._more_actions_btn.height, 40)
        self.assertTrue(detail._batch_bar.content.wrap)

        # 2) SearchView: detalle de álbum/artista oculta barra de búsqueda, incluye portada y álbumes (B2/B3)
        sv = SearchView(compact_page, app_state=None, library_state=None, player_bar=None)
        sv._show_detail(
            "Discovery",
            [],
            platform="Spotify",
            cover="https://img/cov.jpg",
            item_id="alb1",
            albums=[{"id": "a2", "name": "Homework", "year": "1997", "img_url": ""}],
        )
        self.assertEqual(sv._detail_kicker.value, "SPOTIFY")
        self.assertEqual(sv._detail_title.value, "Discovery")
        self.assertFalse(sv._search_header_panel.visible)
        self.assertGreaterEqual(len(sv._detail_lv.controls), 3)
        sv._close_detail()
        self.assertTrue(sv._search_header_panel.visible)

        # 2b) PlaylistDetailView poda sufijo redundante '· 14 tracks' y expone 'Añadir canciones…'
        from ui.views.playlist_detail_view import _clean_detail_description

        self.assertEqual(_clean_detail_description("Santiago Montenegro · 14 tracks"), "Santiago Montenegro")
        self.assertEqual(_clean_detail_description("14 canciones"), "")
        detail_add = PlaylistDetailView(
            compact_page, summary, service=None, on_back=lambda: None, on_add_songs=lambda: None, loader=lambda: []
        )
        more_lbls = [a.label for a in detail_add._detail_more_actions()]
        self.assertTrue(any("añadir" in lbl.lower() or "add" in lbl.lower() for lbl in more_lbls))

        # 3) build_history_row compacto no usa 3 columnas fijas
        h_compact = build_history_row("/tmp/a.m4a", "Song.m4a", "M4A", 1024, 1700000000.0, on_play=lambda _p: None, compact=True)
        self.assertEqual(len(h_compact.content.controls), 2)
        h_desktop = build_history_row("/tmp/a.m4a", "Song.m4a", "M4A", 1024, 1700000000.0, on_play=lambda _p: None, compact=False)
        self.assertEqual(len(h_desktop.content.controls), 5)

        # 4) SkeletonRow coincide con orden Gestión ([chk, num, thumb, title, album, dur, status]) y oculta álbum con cola
        sk = SkeletonRow(0, show_album=True)
        self.assertIs(sk.content.controls[0], sk._chk)
        self.assertEqual(sk._status.width, 64)
        self.assertTrue(sk._album.visible)
        sk.set_album_visible(False, update=False)
        self.assertFalse(sk._album.visible)

        # 5) Offsets ASCII de SkeletonRow crecen de izquierda a derecha y FlowSkeletonCard anima celdas
        from ui.components.skeletons import FlowSkeletonCard

        offsets = [c.offset for c in sk._ascii_cells]
        self.assertEqual(offsets, sorted(offsets))
        self.assertEqual(sk._chk_cell.offset, 0)
        self.assertGreater(sk._status_cell.offset, sk._primary_cell.offset)
        self.assertEqual(sk._primary_cell.text.overflow, ft.TextOverflow.CLIP)
        self.assertEqual(sk._primary_cell.text.max_lines, 1)

        flow_sk_desk = FlowSkeletonCard(compact=False, reduced_motion=False)
        flow_sk_mob = FlowSkeletonCard(compact=True, reduced_motion=False)
        self.assertIsInstance(flow_sk_desk.content.controls[0].content, ft.Row)
        self.assertIsInstance(flow_sk_mob.content.controls[0].content, ft.Column)
        flow_sk_desk.render_ascii_frame(6)
        self.assertTrue(any(c.span_band.text for c in flow_sk_desk._ascii_cells))
        flow_sk_desk.render_ascii_frame(0, static=True)
        self.assertFalse(any(c.span_band.text for c in flow_sk_desk._ascii_cells))

        # 6) PlaylistDetailView asigna _skeletons a un solo padre (_list_view, no _skeleton_list)
        self.assertEqual(detail._skeleton_list.controls, [])
        self.assertTrue(all(sk in detail._list_view.controls for sk in detail._skeletons))

    def test_start_skeleton_pulse_tasks_restarts_after_done_task(self) -> None:
        import asyncio
        from ui.components.skeletons import SkeletonRow, start_skeleton_pulse_tasks, stop_skeleton_pulse_tasks

        async def _run() -> None:
            done_task = asyncio.create_task(asyncio.sleep(0))
            await done_task
            self.assertTrue(done_task.done())
            tasks: list[asyncio.Task] = [done_task]
            sk = SkeletonRow(0, reduced_motion=False)
            start_skeleton_pulse_tasks([sk], tasks)
            self.assertEqual(len(tasks), 1)
            self.assertIsNot(tasks[0], done_task)
            self.assertFalse(tasks[0].done())
            stop_skeleton_pulse_tasks([sk], tasks)
            self.assertEqual(tasks, [])

        asyncio.run(_run())


class TestMobileTabNames(unittest.TestCase):
    def test_only_the_active_tab_is_named_and_the_line_is_always_reserved(self):
        bar = MobileNavBar(MOBILE_NAV_DESTS, on_select=lambda _i: None)
        self.assertEqual([label.opacity for label in bar._labels], [1.0, 0.0, 0.0, 0.0, 0.0])
        bar.selected_index = 3
        self.assertEqual([label.opacity for label in bar._labels], [0.0, 0.0, 0.0, 1.0, 0.0])
        self.assertTrue(all(label.value for label in bar._labels))

    def test_library_summary_tab_is_named_on_compact(self):
        from ui.views import library_filters as filters

        for width, expected in ((390.0, True), (1280.0, False)):
            view = SimpleNamespace(
                _page_ref=SimpleNamespace(width=width, platform=None),
                _visible_sources=lambda: [],
                _platform=filters.HOME_TAB_KEY,
                _platform_count=lambda _p: 0,
                _on_open_wizard=None,
                _platform_row=ft.Row(),
            )
            filters._rebuild_platform_selector(view)
            row = view._platform_btns[filters.HOME_TAB_KEY].content.controls
            texts = [c.value for c in row if c.value in (t("library.home.tab_all"),)]
            self.assertEqual(bool(texts), expected)


class TestMobileLandscapeLayout(unittest.TestCase):
    def test_mobile_shell_on_page_resize_compacts_without_replacing_stack(self) -> None:
        from ui.theme.tokens import MOBILE_HEADER_H, MOBILE_NAV_BAR_H

        page = _fake_page(width=390, height=844)
        pb = MagicMock()
        pb.queue = SimpleNamespace(current=None)
        pb.is_playing = False
        ui = SimpleNamespace(
            page=page,
            player_bar=pb,
            _current_module=HOME_MODULE_IDX,
        )
        stack = ft.Stack(controls=[], expand=True)
        shell = MobileShell(ui, stack, pb, on_select_module=lambda _i: None)
        self.assertEqual(shell.header.height, MOBILE_HEADER_H)
        self.assertEqual(shell.nav_bar.height, MOBILE_NAV_BAR_H)
        self.assertTrue(all(lbl.visible for lbl in shell.nav_bar._labels))

        # Landscape móvil (844x390)
        page.width = 844
        page.height = 390
        page.window.width = 844
        page.window.height = 390
        shell.on_page_resize()
        self.assertIs(shell._module_stack, stack)
        self.assertEqual(shell.header.height, 42)
        self.assertEqual(shell.nav_bar.height, 44)
        self.assertTrue(all(not lbl.visible for lbl in shell.nav_bar._labels))

        # Volver a vertical (390x844)
        page.width = 390
        page.height = 844
        page.window.width = 390
        page.window.height = 844
        shell.on_page_resize()
        self.assertIs(shell._module_stack, stack)
        self.assertEqual(shell.header.height, MOBILE_HEADER_H)
        self.assertEqual(shell.nav_bar.height, MOBILE_NAV_BAR_H)
        self.assertTrue(all(lbl.visible for lbl in shell.nav_bar._labels))

    def test_search_view_on_page_resize_toggles_single_and_two_rows(self) -> None:
        from ui.views.search_view import SearchView

        page = _fake_page(width=390, height=844)
        view = SearchView(page, None, player_bar=MagicMock())
        self.assertFalse(view._is_landscape_bar)
        self.assertEqual(view._search_top_row.controls, [view._search_field])
        self.assertEqual(view._compact_filter_row.controls, [view._platform_btn, view._tabs])
        self.assertTrue(view._compact_filter_row.visible)
        self.assertTrue(view._tabs.expand)

        # Landscape móvil (844x390) -> 1 fila
        page.width = 844
        page.height = 390
        page.window.width = 844
        page.window.height = 390
        view.on_page_resize()
        self.assertTrue(view._is_landscape_bar)
        self.assertEqual(
            view._search_top_row.controls,
            [view._search_field, view._platform_btn, view._tabs],
        )
        self.assertEqual(view._compact_filter_row.controls, [])
        self.assertFalse(view._compact_filter_row.visible)
        self.assertIsNone(view._tabs.expand)

        # Volver a vertical (390x844) -> 2 filas
        page.width = 390
        page.height = 844
        page.window.width = 390
        page.window.height = 844
        view.on_page_resize()
        self.assertFalse(view._is_landscape_bar)
        self.assertEqual(view._search_top_row.controls, [view._search_field])
        self.assertEqual(view._compact_filter_row.controls, [view._platform_btn, view._tabs])
        self.assertTrue(view._compact_filter_row.visible)
        self.assertTrue(view._tabs.expand)


if __name__ == "__main__":
    unittest.main()
