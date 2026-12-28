"""Tests para tokens/relieve de papel, rail colapsable, Inicio 3.1, Config DI y foco regional."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

import services.settings_store as settings_store
from core.library_models import PlaylistSummary
from core.models import TransferState
from core.state import AppState
from ui.components.widgets import (
    apply_paper_relief,
    apply_region_focus,
    focus_ring_container,
    set_focus_ring_container,
    status_chip,
)
from ui.shell.keymap import (
    FocusRegion,
    RegionFocusController,
    SHORTCUTS_BY_ACTION,
    match_shortcut,
)
from ui.shell.main_ui import PlaylistManagerUI
from ui.shell.nav_rail import HOME_MODULE_IDX, SEARCH_MODULE_IDX, _RAIL_COLLAPSED_KEY, build_nav_rail
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BORDER_CONTROL,
    DECOR_LINE,
    FOCUS_RING_OFFSET,
    FOCUS_RING_WIDTH,
    HOME_CONN_ROW_H,
    HOME_CONTINUAR_ART,
    HOME_HERO_H,
    PAPER_LIFT,
    PAPER_LIFT_SM,
    RAIL_BRAND_SLOT_SZ,
    RAIL_W_COLLAPSED,
    RAIL_W_EXPANDED,
    SHADOW_INK,
    SHADOW_INK_2,
    SPACE_1,
    SPACE_7,
)
from ui.views.home_view import HomeView


def _mock_page(width: float = 1280.0, height: float = 800.0) -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.overlay = []
    page.services = []
    page.window = MagicMock()
    page.window.width = width

    def _run_task(coro_fn, *args, **kwargs):
        coro = coro_fn(*args, **kwargs)
        if hasattr(coro, "close"):
            coro.close()
        return MagicMock()

    page.run_task = MagicMock(side_effect=_run_task)
    return page


def _key_event(key: str, *, ctrl: bool = False, shift: bool = False, alt: bool = False) -> SimpleNamespace:
    return SimpleNamespace(
        key=key,
        ctrl=ctrl,
        shift=shift,
        alt=alt,
        meta=False,
        control=None,
    )


class TestTokensAndWidgetsHelpers(unittest.TestCase):
    def test_demo_tokens_and_paper_relief_grammar(self) -> None:
        self.assertEqual((SPACE_1, SPACE_7), (4, 48))
        self.assertEqual((PAPER_LIFT_SM, PAPER_LIFT), (2, 3))
        self.assertEqual((RAIL_W_COLLAPSED, RAIL_W_EXPANDED), (68, 220))
        self.assertEqual(RAIL_BRAND_SLOT_SZ, 32)
        self.assertEqual(HOME_HERO_H, 176)
        self.assertEqual(HOME_CONTINUAR_ART, 132)
        self.assertEqual(HOME_CONN_ROW_H, 36)
        self.assertTrue(BORDER_CONTROL and DECOR_LINE and SHADOW_INK and SHADOW_INK_2)

        card = ft.Container(bgcolor=BG_PANEL)
        apply_paper_relief(card, layers=2)
        self.assertEqual(len(card.shadow), 2)
        self.assertGreater(card.shadow[0].offset.x, 0)
        self.assertGreater(card.shadow[0].offset.y, 0)
        self.assertEqual(card.shadow[0].blur_radius, 0)
        self.assertEqual(card.shadow[0].offset.x, PAPER_LIFT)
        self.assertEqual(card.shadow[1].offset.x, PAPER_LIFT * 2)
        self.assertIsNotNone(card.border)
        self.assertGreater(card.border.bottom.width, card.border.top.width)

        chip = status_chip("OK", kind="ok")
        self.assertIsInstance(chip, ft.Container)

    def test_focus_ring_container_is_2_plus_2_zero_ms(self) -> None:
        inner = ft.Container(width=40, height=20)
        wrap = focus_ring_container(inner, focused=False)
        self.assertEqual(wrap.padding, ft.Padding.all(FOCUS_RING_OFFSET))
        self.assertIsNone(wrap.animate)
        set_focus_ring_container(wrap, True)
        self.assertEqual(wrap.border.top.width, FOCUS_RING_WIDTH)
        self.assertEqual(wrap.border.top.color, ACCENT)
        apply_region_focus(inner, True, inset=True)
        self.assertEqual(inner.border.top.width, FOCUS_RING_WIDTH)
        self.assertEqual(inner.shadow, [])
        self.assertIsNone(inner.animate)

        from ui.components.widgets import build_accessibility_theme

        sb_theme = build_accessibility_theme().scrollbar_theme
        self.assertIsNotNone(sb_theme)
        self.assertTrue(sb_theme.thumb_visibility)
        self.assertTrue(sb_theme.interactive)


class TestCollapsibleNavRail(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._cfg_file)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._cfg_file.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def _build_rail_harness(self, width: float = 1280.0) -> SimpleNamespace:
        page = _mock_page(width=width)
        state = AppState(service=None)  # type: ignore[arg-type]
        panels = [ft.Container(visible=(i == 0)) for i in range(5)]
        ui = SimpleNamespace(
            page=page,
            state=state,
            _current_module=0,
            _module_panels=panels,
            _module_stack=ft.Stack(controls=panels),
            _sync_skeleton_count=lambda: None,
            _on_state_changed=lambda: None,
            _gestion_dirty=False,
        )
        build_nav_rail(ui)
        return ui

    def test_switch_publishes_visible_module_once_without_fade(self) -> None:
        ui = self._build_rail_harness()
        target = ui._module_panels[1]
        target.refresh = MagicMock()
        with (
            patch("ui.shell.nav_rail.safe_update", return_value=True) as publish,
            patch("ui.components.widgets.safe_update") as extra,
        ):
            ui._select_module(1)
            ui._select_module(1)
            target.refresh.assert_called_once_with(update=False)
            self.assertEqual(sum(c.args[0] is ui._module_stack for c in publish.call_args_list), 1)
            self.assertEqual(sum(c.args[0] is target for c in publish.call_args_list), 0)
            self.assertTrue(target.visible)
            self.assertEqual(target.opacity, 1.0)
            extra.assert_not_called()

    def test_music_destinations_brand_slot_and_persisted_collapse(self) -> None:
        ui = self._build_rail_harness(width=1280.0)
        self.assertEqual(len(ui._rail_dests), 11)
        self.assertEqual(len(ui._rail_item_refs), 11)
        self.assertEqual(ui._rail_dests[0][0], HOME_MODULE_IDX)
        self.assertEqual([item[0] for item in ui._rail_dests[:5]],
                         [HOME_MODULE_IDX, SEARCH_MODULE_IDX, 0, 1, 6])
        self.assertEqual(ui._rail_dests[-1][0], 3)
        self.assertFalse(ui._rail_collapsed)
        self.assertEqual(ui._nav_rail.width, RAIL_W_EXPANDED)
        self.assertIsNone(ui._nav_rail.shadow)
        self.assertFalse(ui._rail_brand_slot.visible)

        ui._toggle_rail()
        self.assertTrue(ui._rail_collapsed)
        self.assertEqual(ui._nav_rail.width, RAIL_W_COLLAPSED)
        self.assertTrue(ui._rail_brand_slot.visible)
        self.assertTrue(settings_store.load_settings().get(_RAIL_COLLAPSED_KEY))

        rebuilt = self._build_rail_harness(width=1280.0)
        self.assertTrue(rebuilt._rail_collapsed)
        self.assertEqual(rebuilt._nav_rail.width, RAIL_W_COLLAPSED)

        # Todos los destinos usan ranura de icono uniforme de 22 px centrada en el rail colapsado.
        from ui.theme.tokens import RAIL_PAD_H, SELECTION_BAR_W
        inner_w = RAIL_W_COLLAPSED - 2 - 2 * RAIL_PAD_H  # 42 px en flotante (borde 1+1)
        for cont in rebuilt._rail_item_refs:
            icon_slot = cont.content.controls[0]
            self.assertEqual(icon_slot.width, 22)
            center_x = SELECTION_BAR_W + cont.padding.left + icon_slot.width / 2
            self.assertEqual(center_x, inner_w / 2)

        # Submenú desplegable de Biblioteca solo se muestra expandido y se oculta al colapsar.
        rebuilt._toggle_rail()  # expandir
        self.assertFalse(rebuilt._rail_lib_submenu.visible)
        rebuilt._toggle_lib_submenu()
        self.assertTrue(rebuilt._rail_lib_submenu.visible)
        self.assertGreaterEqual(len(rebuilt._rail_lib_submenu.content.controls), 4)
        rebuilt._toggle_rail()  # colapsar oculta el submenú sin romper altura
        self.assertFalse(rebuilt._rail_lib_submenu.visible)
        self.assertEqual(rebuilt._rail_lib_submenu.height, 0)

    def test_profile_opens_music_profile_with_picker_and_identity_callback(self) -> None:
        from ui.shell.main_ui import PlaylistManagerUI

        ui = self._build_rail_harness()
        picker = object()
        ui._file_picker = picker
        ui._refresh_rail_profile = MagicMock()
        ui._mobile_shell = SimpleNamespace(refresh_profile_avatar=MagicMock(), header=ft.Container())
        ui._panel_inicio = SimpleNamespace(refresh=MagicMock())
        ui._on_profile_identity_changed = lambda: PlaylistManagerUI._on_profile_identity_changed(ui)
        ui._panel_flow = SimpleNamespace(open_profile_dialog=MagicMock())
        ui._open_profile_dialog = MagicMock(
            side_effect=lambda: PlaylistManagerUI._open_profile_dialog(ui)
        )
        profile = ui._nav_rail.content.controls[-1].controls[0]

        profile.on_click(None)
        ui._open_profile_dialog.assert_called_once_with()
        ui._panel_flow.open_profile_dialog.assert_called_once()
        kwargs = ui._panel_flow.open_profile_dialog.call_args.kwargs
        self.assertIs(kwargs["picker"], picker)
        self.assertNotIn("on_open_appearance", kwargs)

        kwargs["on_identity_changed"]()
        ui._refresh_rail_profile.assert_called_once_with(update=True)
        ui._mobile_shell.refresh_profile_avatar.assert_called_once_with()
        ui._panel_inicio.refresh.assert_called_once_with()

    def test_config_appearance_section_excludes_local_profile_card(self) -> None:
        from ui.views.config_sections import build_apariencia_section

        def _texts(ctrl):
            if isinstance(ctrl, ft.Text) and isinstance(ctrl.value, str):
                yield ctrl.value
            content = getattr(ctrl, "content", None)
            if content is not None:
                yield from _texts(content)
            for child in getattr(ctrl, "controls", None) or ():
                yield from _texts(child)

        dummy_view = SimpleNamespace(
            _page_ref=SimpleNamespace(width=1280.0),
            _selected_theme_id="sala",
            _on_select_theme=lambda _tid: None,
            _on_apply_theme=lambda _e: None,
            _on_texture_change=lambda _v: None,
            _on_explicit_badge_change=lambda _v: None,
            _on_language_change=lambda _v: None,
            select_section=lambda _s: None,
        )
        cards = build_apariencia_section(dummy_view)
        all_text = [txt for card in cards for txt in _texts(card)]
        self.assertNotIn("Perfil local", all_text)

    def test_auto_collapse_below_1100_and_active_downloads_badge(self) -> None:
        ui = self._build_rail_harness(width=1280.0)
        self.assertFalse(ui._rail_collapsed)
        ui._sync_rail_breakpoint(1024.0)
        self.assertTrue(ui._rail_collapsed)
        self.assertEqual(ui._nav_rail.width, RAIL_W_COLLAPSED)
        ui._sync_rail_breakpoint(1280.0)
        self.assertFalse(ui._rail_collapsed)

        ui.state.download_state = TransferState.RUNNING
        ui.state.download_items = [
            {"id": "1", "status": "downloading"},
            {"id": "2", "status": "pending"},
        ]
        ui._refresh_rail_downloads_badge(update=False)
        self.assertTrue(ui._rail_dl_badge_expanded.visible)
        self.assertEqual(ui._rail_dl_badge_text.value, "2")


class TestHomeViewAndMainUIIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_file = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._cfg_file)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._cfg_file.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def test_home_view_sections_player_callback_and_recents(self) -> None:
        page = _mock_page()
        state = AppState(service=None)  # type: ignore[arg-type]
        state.auth_session_ok["YouTube Music"] = True
        state.auth_session_hint["YouTube Music"] = "User"
        state.auth_session_ok["Spotify"] = False
        state.auth_session_hint["Spotify"] = "Expirada"

        recent = PlaylistSummary(
            id="pl-1",
            name="City Pop 1983",
            platform="Spotify",
            track_count=24,
            cover_urls=(),
            synced_at=1_700_000_000.0,
        )
        lib_state = SimpleNamespace(
            get_playlists=lambda _plat=None: [recent] if _plat == "Spotify" else [],
            local_playlists=[],
            local_folders=[],
            subscribe=lambda _cb: None,
        )
        play_clicks: list[int] = []
        player_bar = SimpleNamespace(
            queue=SimpleNamespace(current=SimpleNamespace(
                title="Plastic Love",
                artist="Mariya Takeuchi",
                album="Variety",
                source="LOCAL",
                img_url="",
            )),
            is_playing=False,
            position_ms=30_000,
            duration_ms=180_000,
            _on_play_pause_click=lambda _e=None: play_clicks.append(1),
            open_now_playing_scene=lambda: None,
            subscribe=lambda _cb: None,
            unsubscribe=lambda _cb: None,
            subscribe_position=lambda _cb: None,
            unsubscribe_position=lambda _cb: None,
        )
        opened: list[PlaylistSummary] = []
        wizards: list[str | None] = []
        direct_calls: list[str] = []
        home = HomeView(
            page,
            state,
            library_state=lib_state,
            player_bar=player_bar,
            on_navigate=lambda _i: None,
            on_open_playlist=opened.append,
            on_open_wizard=wizards.append,
            on_new_sync=lambda: direct_calls.append("new_sync"),
            on_import_favorites=lambda: direct_calls.append("import_favorites"),
            on_create_playlist=lambda: direct_calls.append("create_playlist"),
        )
        self.assertEqual(home._hero.height, HOME_HERO_H)
        self.assertEqual(len(home._platter_card.shadow), 2)
        self.assertEqual(len(home._conn_strip.controls), 3)
        # Desktop pills include icon + dot + short name
        self.assertEqual(len(home._conn_strip.controls[0].content.controls), 3)
        # Grid 2x2 has 2 rows x 2 cards with expand=True and no Python on_hover callback
        self.assertIsInstance(home._quick_actions_grid, ft.Column)
        self.assertEqual(len(home._quick_actions_grid.controls), 2)
        grid_cards = []
        for row in home._quick_actions_grid.controls:
            self.assertIsInstance(row, ft.Row)
            self.assertNotEqual(row.vertical_alignment, ft.CrossAxisAlignment.STRETCH)
            self.assertEqual(len(row.controls), 2)
            for card in row.controls:
                self.assertTrue(card.expand)
                self.assertIsNone(card.on_hover)
                grid_cards.append(card)
        grid_cards[1].on_click(None)
        grid_cards[2].on_click(None)
        grid_cards[3].on_click(None)
        self.assertEqual(direct_calls, ["new_sync", "import_favorites", "create_playlist"])
        self.assertEqual(len(home._recents_row.controls), 1)
        self.assertFalse(home._rotation_sec.visible)
        self.assertFalse(home._releases_sec.visible)

        home._on_continuar_click()
        self.assertEqual(play_clicks, [1])
        home._on_connection_click("Spotify", True)
        self.assertEqual(wizards, ["Spotify"])
        home._open_recent(recent)
        self.assertEqual(opened, [recent])

    def test_recent_albums_store_and_home_recommendations(self) -> None:
        from core.models import Track

        settings_store.record_recent_playlist("Spotify", "pl-1")
        settings_store.record_recent_album(
            "Apple Music",
            "alb-1",
            "Variety",
            artist="Mariya Takeuchi",
            img_url="https://example.com/variety.jpg",
        )
        # Duplicate with empty album_id deduplicates deterministically
        settings_store.record_recent_album("Spotify", "", "Plastic Love", artist="Mariya Takeuchi")
        settings_store.record_recent_album("Spotify", "", "Plastic Love", artist="Mariya Takeuchi")
        albums = settings_store.get_recent_albums()
        self.assertEqual(len(albums), 2)
        self.assertEqual(albums[0]["name"], "Plastic Love")
        self.assertTrue(albums[0]["id"].startswith("name:"))
        self.assertEqual(albums[1]["id"], "alb-1")
        # Coexists with recent_playlists without overwriting
        playlists = settings_store.get_recent_playlists()
        self.assertEqual([(p["platform"], p["id"]) for p in playlists], [("Spotify", "pl-1")])

        recent_pl = PlaylistSummary(
            id="pl-1",
            name="City Pop 1983",
            platform="Spotify",
            track_count=24,
            cover_urls=(),
            synced_at=1_700_000_000.0,
        )
        lib_state = SimpleNamespace(
            get_playlists=lambda _plat=None: [recent_pl] if _plat == "Spotify" else [],
            local_playlists=[],
            local_folders=[],
            subscribe=lambda _cb: None,
        )
        played_calls: list[tuple[list[Track], int]] = []
        player_bar = SimpleNamespace(
            queue=SimpleNamespace(current=None),
            is_playing=False,
            position_ms=0,
            duration_ms=0,
            play_tracks=lambda tracks, start_index=0, **_kw: played_calls.append((list(tracks), start_index)),
            subscribe=lambda _cb: None,
            unsubscribe=lambda _cb: None,
            subscribe_position=lambda _cb: None,
            unsubscribe_position=lambda _cb: None,
        )
        opened_albums: list[tuple[str, str, str]] = []
        opened_artists: list[tuple[str, str]] = []
        mobile_page = _mock_page(width=390.0)
        state = AppState(service=None)  # type: ignore[arg-type]
        home_mobile = HomeView(
            mobile_page,
            state,
            library_state=lib_state,
            player_bar=player_bar,
            on_open_album=lambda name, artist, plat: opened_albums.append((name, artist, plat)),
            on_open_artist=lambda artist, plat: opened_artists.append((artist, plat)),
        )
        # Compact/mobile platform pills show icon + dot only (no label text)
        self.assertEqual(len(home_mobile._conn_strip.controls), 3)
        target = home_mobile._conn_strip.controls[0]
        self.assertEqual(len(target.content.content.controls), 2)
        # La zona táctil mide 48 px y la píldora dibujada sigue en 26.
        self.assertEqual((target.width, target.height, target.content.height), (48, 48, 26))
        # Recents merges albums and playlists ordered by ts desc
        self.assertEqual(len(home_mobile._recents_row.controls), 3)
        home_mobile._recents_row.controls[0].on_click(None)
        self.assertEqual(opened_albums[-1], ("Plastic Love", "Mariya Takeuchi", "Spotify"))

        # Conditional En rotación & Nuevos lanzamientos
        rot_track = Track(
            id="t1",
            name="September",
            artist="Mariya Takeuchi",
            album="Request",
            duration="4:30",
            img_url="https://example.com/sep.jpg",
            platform="Apple Music",
        )
        rel_track = Track(
            id="t2",
            name="New Single",
            artist="Tatsuro Yamashita",
            album="Softly",
            album_artist="Tatsuro Yamashita",
            duration="3:45",
            img_url="https://example.com/softly.jpg",
            platform="Apple Music",
        )
        fake_result = SimpleNamespace(
            rotation=(SimpleNamespace(track=rot_track),),
            new_releases=(SimpleNamespace(label="Softly", representative=SimpleNamespace(track=rel_track)),),
        )
        home_mobile._apply_home_recommendations(fake_result, update=False)
        self.assertTrue(home_mobile._rotation_sec.visible)
        self.assertTrue(home_mobile._releases_sec.visible)
        rot_card_1 = home_mobile._rotation_row.controls[0]
        rel_card_1 = home_mobile._releases_row.controls[0]

        # Same signature reuses existing controls
        home_mobile._apply_home_recommendations(fake_result, update=False)
        self.assertIs(home_mobile._rotation_row.controls[0], rot_card_1)
        self.assertIs(home_mobile._releases_row.controls[0], rel_card_1)

        rot_card_1.on_click(None)
        self.assertEqual(len(played_calls), 1)
        self.assertEqual(played_calls[0][1], 0)
        rel_card_1.on_click(None)
        self.assertEqual(opened_albums[-1], ("Softly", "Tatsuro Yamashita", "Apple Music"))

        # Empty recommendations hide both sections
        home_mobile._apply_home_recommendations(
            SimpleNamespace(rotation=(), new_releases=()), update=False
        )
        self.assertFalse(home_mobile._rotation_sec.visible)
        self.assertFalse(home_mobile._releases_sec.visible)

        # Live ArtistRelease items (albums/EPs/singles) render in Nuevos lanzamientos
        from services.releases import ArtistRelease
        live = [
            ArtistRelease(
                artist="Daft Punk",
                title="Horizon",
                release_date="2026-12-10",
                record_type="single",
                img_url="https://example.com/horizon.jpg",
            )
        ]
        home_mobile._apply_home_recommendations(
            SimpleNamespace(rotation=(), new_releases=()), live_releases=live, update=False
        )
        self.assertTrue(home_mobile._releases_sec.visible)
        self.assertEqual(len(home_mobile._releases_row.controls), 1)
        rel_live_card = home_mobile._releases_row.controls[0]
        home_mobile._apply_home_recommendations(
            SimpleNamespace(rotation=(), new_releases=()), live_releases=live, update=False
        )
        self.assertIs(home_mobile._releases_row.controls[0], rel_live_card)
        rel_live_card.on_click(None)
        self.assertEqual(opened_albums[-1], ("Horizon", "Daft Punk", ""))

    def test_cover_controls_reused_across_refreshes(self) -> None:
        import flet as ft
        from ui.components.song_row import update_thumb_content

        # 1. update_thumb_content reuses the same ft.Image when src changes.
        wrap = ft.Container(width=120, height=120, content=ft.Container())
        self.assertFalse(update_thumb_content(wrap, "", box=120, icon_size=24))
        self.assertTrue(update_thumb_content(wrap, "https://example.com/a.jpg", box=120, icon_size=24))
        first_img = wrap.content
        self.assertIsInstance(first_img, ft.Image)
        self.assertTrue(first_img.gapless_playback)
        self.assertTrue(update_thumb_content(wrap, "https://example.com/b.jpg", box=120, icon_size=24))
        self.assertIs(wrap.content, first_img)
        self.assertEqual(first_img.src, "https://example.com/b.jpg")
        self.assertFalse(update_thumb_content(wrap, "https://example.com/b.jpg", box=120, icon_size=24))

        # 2. HomeView.refresh() keeps continue cover, favorites and recents intact.
        page = _mock_page()
        state = AppState(service=None)  # type: ignore[arg-type]
        recent = PlaylistSummary(
            id="pl-cover-1",
            name="Night Drive",
            platform="Spotify",
            track_count=12,
            cover_urls=["https://example.com/pl1.jpg"],
            synced_at="2026-01-01T00:00:00",
        )
        lib_state = SimpleNamespace(
            get_playlists=lambda _plat=None: [recent] if _plat == "Spotify" else [],
            local_playlists=[],
            local_folders=[],
            subscribe=lambda _cb: None,
        )
        current_track = SimpleNamespace(
            title="Song A",
            artist="Artist A",
            album="Album A",
            source="LOCAL",
            img_url="https://example.com/song-a.jpg",
        )
        player_bar = SimpleNamespace(
            queue=SimpleNamespace(current=current_track),
            is_playing=False,
            position_ms=1000,
            duration_ms=100000,
            subscribe=lambda _cb: None,
            unsubscribe=lambda _cb: None,
            subscribe_position=lambda _cb: None,
            unsubscribe_position=lambda _cb: None,
        )
        home = HomeView(
            page,
            state,
            library_state=lib_state,
            player_bar=player_bar,
            on_navigate=lambda _i: None,
            on_open_playlist=lambda _s: None,
            on_open_wizard=lambda _p: None,
        )
        cont_img_1 = home._cont_cover_wrap.content
        recent_card_1 = home._recents_row.controls[0]
        self.assertIsInstance(cont_img_1, ft.Image)

        home.refresh(update=False)
        self.assertIs(home._cont_cover_wrap.content, cont_img_1)
        self.assertIs(home._recents_row.controls[0], recent_card_1)

        # Changing the track cover mutates src on the same ft.Image.
        current_track.img_url = "https://example.com/song-b.jpg"
        home.refresh(update=False)
        self.assertIs(home._cont_cover_wrap.content, cont_img_1)
        self.assertEqual(cont_img_1.src, "https://example.com/song-b.jpg")

    def test_main_ui_config_injection_home_mount_and_keyboard(self) -> None:
        page = _mock_page(width=1280.0)
        dummy_service = MagicMock()
        state = AppState(service=dummy_service)
        ui = PlaylistManagerUI(page, state)

        self.assertEqual(ui._current_module, 0)
        self.assertIsNotNone(getattr(ui, "_panel_inicio", None))
        self.assertIsNotNone(getattr(ui, "_panel_buscar", None))
        self.assertEqual(len(ui._module_panels), 11)
        self.assertEqual(ui._module_stack.controls, [ui._module_panels[0]])
        self.assertIsNot(ui._module_stack.controls, ui._module_panels)
        self.assertNotIn(ui._entity_view, ui._module_stack.controls)
        self.assertNotIn(ui._entity_view, ui._module_panels)
        self.assertIs(ui._module_panels[HOME_MODULE_IDX], ui._panel_inicio)
        self.assertIs(ui._module_panels[SEARCH_MODULE_IDX], ui._panel_buscar)
        self.assertIs(ui._panel_config.service, dummy_service)
        self.assertIsNotNone(ui._panel_config._on_open_wizard)

        ui._select_module(HOME_MODULE_IDX)
        self.assertTrue(ui._panel_inicio.visible)
        self.assertIn(ui._panel_inicio, ui._module_stack.controls)
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._panel_inicio])
        self.assertIs(ui._open_entity_target(), ui._entity_view)
        self.assertIn(ui._entity_view, ui._module_stack.controls)
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._entity_view])
        self.assertFalse(ui._panel_inicio.visible)
        self.assertTrue(ui._entity_view.visible)
        ui._close_entity_overlay()
        self.assertFalse(ui._entity_view.visible)
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._panel_inicio])
        self.assertTrue(ui._panel_inicio.visible)
        # Reabrir overlay y volver a pulsar el mismo módulo en el rail cierra el overlay y restaura Inicio.
        ui._open_entity_target()
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._entity_view])
        ui._select_module(HOME_MODULE_IDX)
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._panel_inicio])
        self.assertTrue(ui._panel_inicio.visible)
        self.assertFalse(ui._entity_view.visible)
        ui._select_module(SEARCH_MODULE_IDX)
        self.assertTrue(ui._panel_buscar.visible)
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._panel_buscar])
        self.assertFalse(ui._panel_inicio.visible)
        ui._select_module(0)
        self.assertFalse(ui._panel_inicio.visible)
        self.assertFalse(ui._panel_buscar.visible)
        self.assertEqual([c for c in ui._module_stack.controls if c.visible], [ui._module_panels[0]])

        auth_mgr = MagicMock()
        ui.auth_manager = auth_mgr
        self.assertIs(ui._panel_config.auth_manager, auth_mgr)

        # Ctrl+6 -> Config, '[' -> colapsa rail, Ctrl+1 -> Inicio
        ui._on_keyboard_event(_key_event("6", ctrl=True))
        self.assertEqual(ui._current_module, 3)
        ui._on_keyboard_event(_key_event("["))
        self.assertTrue(ui._rail_collapsed)
        ui._on_keyboard_event(_key_event("1", ctrl=True))
        self.assertEqual(ui._current_module, HOME_MODULE_IDX)

        # Tab -> Arrow Down -> Enter en rail navega a Buscar (visual idx 1)
        ui._on_keyboard_event(_key_event("Tab"))
        self.assertEqual(ui._focus_regions.active_region, "rail")
        ui._on_keyboard_event(_key_event("Arrow Down"))
        ui._on_keyboard_event(_key_event("Enter"))
        self.assertEqual(ui._current_module, SEARCH_MODULE_IDX)

        # Abrir playlist desde Inicio salta a Biblioteca y delega al panel
        sample = PlaylistSummary(
            id="pl-home",
            name="Test Recent",
            platform="YouTube Music",
            track_count=5,
        )
        with patch.object(ui._panel_biblioteca, "_on_open_playlist") as open_mock:
            ui._open_playlist_from_home(sample)
        self.assertEqual(ui._current_module, 1)
        open_mock.assert_called_once_with(sample)


class TestKeymapAndRegionFocus(unittest.TestCase):
    def test_shortcuts_and_region_controller(self) -> None:
        self.assertIsNotNone(
            match_shortcut(_key_event("Space", ctrl=True), in_text_input=True)
        )
        self.assertEqual(
            match_shortcut(_key_event("[")).action,
            "toggle_rail",
        )
        self.assertEqual(
            match_shortcut(_key_event("a", ctrl=True)).action,
            "select_all",
        )
        for req in ("close_overlay", "play_pause", "focus_search", "toggle_queue", "mute"):
            self.assertIn(req, SHORTCUTS_BY_ACTION)

        ctrl = RegionFocusController()
        focused_a: list[int | None] = []
        focused_b: list[int | None] = []
        activated: list[int] = []
        deleted: list[int] = []
        selected: list[int] = []
        select_all_calls: list[int] = []
        ctrl.register(
            FocusRegion(
                name="rail",
                item_count=lambda: 3,
                on_focus=focused_a.append,
                on_activate=activated.append,
            )
        )
        ctrl.register(
            FocusRegion(
                name="queue",
                item_count=lambda: 2,
                on_focus=focused_b.append,
                on_select=selected.append,
                on_delete=deleted.append,
                on_select_all=lambda: select_all_calls.append(1),
            )
        )
        self.assertTrue(ctrl.handle_event(_key_event("Tab")))
        self.assertEqual(focused_a[-1], 0)
        self.assertTrue(ctrl.handle_event(_key_event("End")))
        self.assertEqual(focused_a[-1], 2)
        self.assertTrue(ctrl.handle_event(_key_event("Enter")))
        self.assertEqual(activated, [2])

        self.assertTrue(ctrl.handle_event(_key_event("Tab")))
        self.assertEqual(ctrl.active_region, "queue")
        self.assertIsNone(focused_a[-1])
        self.assertEqual(focused_b[-1], 0)
        self.assertTrue(ctrl.handle_event(_key_event("Space")))
        self.assertEqual(selected, [0])
        self.assertTrue(ctrl.handle_event(_key_event("Delete")))
        self.assertEqual(deleted, [0])
        self.assertTrue(ctrl.handle_event(_key_event("a", ctrl=True)))
        self.assertEqual(select_all_calls, [1])
        ctrl.handle_event(_key_event("Escape"))
        self.assertIsNone(ctrl.active_region)
        self.assertIsNone(focused_b[-1])


if __name__ == "__main__":
    unittest.main()
