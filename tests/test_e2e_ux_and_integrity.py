"""tests/test_e2e_ux_and_integrity.py — E2E de gestos/dock/radio + integridad de imports/i18n."""

from __future__ import annotations

import ast
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from core.models import Track
from core.playback import PlayQueue, PlayableTrack

REPO_ROOT = Path(__file__).resolve().parents[1]


def _fake_page(width: int = 390, height: int = 844, platform: str = "android") -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.window = SimpleNamespace(width=width, height=height)
    page.platform = platform
    page.overlay = []
    page.services = []
    page.controls = []
    page.update = MagicMock()
    page.show_dialog = MagicMock()
    page._on_mobile_scroll = None
    return page


class TestMiniPlayerAndDesktopGesturesE2E(unittest.TestCase):
    """E2E: long-press, clic derecho y swipe horizontal en MobileMiniPlayer y PlayerBar."""

    def _make_bar(self, page: MagicMock, track: Track | None = None) -> SimpleNamespace:
        queue = PlayQueue()
        if track is not None:
            queue.set_tracks([PlayableTrack(track=track, path="", container="m4a", codec="aac", is_stream=True)])
        bar = SimpleNamespace(
            _page_ref=page,
            queue=queue,
            is_playing=True,
            _position_ms=30_000,
            _duration_ms=180_000,
            _app_state=None,
            _on_play_pause_click=MagicMock(),
            _on_next_click=MagicMock(),
            _on_prev_click=MagicMock(),
            open_now_playing_scene=MagicMock(),
            start_radio=MagicMock(),
            download_active_track=MagicMock(),
            subscribe=MagicMock(),
            subscribe_position=MagicMock(),
            subscribe_disc=MagicMock(),
            unsubscribe=MagicMock(),
            unsubscribe_position=MagicMock(),
            unsubscribe_disc=MagicMock(),
            disc_should_spin=lambda: True,
        )
        from ui.player.bar_actions import build_active_track_actions

        bar.build_active_track_actions = lambda: build_active_track_actions(bar)
        return bar

    def test_mini_player_long_press_opens_context_menu_with_haptic(self) -> None:
        from ui.mobile.mini_player import MobileMiniPlayer

        page = _fake_page()
        tr = Track(name="Nude", artist="Radiohead", album="In Rainbows", duration="4:15", img_url="", platform="spotify", id="t1")
        bar = self._make_bar(page, tr)
        mini = MobileMiniPlayer(page, bar)

        with (
            patch("ui.components.context_menu.show_context_menu") as show_menu,
            patch("ui.components.widgets.haptic") as mock_haptic,
        ):
            mini._on_long_press(None)

        mock_haptic.assert_called_once_with(page, "medium")
        show_menu.assert_called_once()
        args, kwargs = show_menu.call_args
        self.assertIs(args[0], page)
        self.assertEqual(kwargs.get("title"), "Nude")
        actions = args[1]() if callable(args[1]) else args[1]
        self.assertGreaterEqual(len(actions), 3)

    def test_mini_player_long_press_empty_queue_is_noop(self) -> None:
        from ui.mobile.mini_player import MobileMiniPlayer

        page = _fake_page()
        bar = self._make_bar(page, None)
        mini = MobileMiniPlayer(page, bar)

        with patch("ui.components.context_menu.show_context_menu") as show_menu:
            mini._on_long_press(None)

        show_menu.assert_not_called()

    def test_mini_player_horizontal_swipe_next_prev_and_threshold(self) -> None:
        from ui.mobile.mini_player import MobileMiniPlayer

        page = _fake_page()
        tr = Track(name="Reckoner", artist="Radiohead", album="In Rainbows", duration="4:50", img_url="", platform="spotify", id="t2")
        bar = self._make_bar(page, tr)
        mini = MobileMiniPlayer(page, bar)

        with patch("ui.components.widgets.haptic") as mock_haptic:
            # Swipe izquierda -> siguiente pista
            mini._on_horizontal_drag_end(SimpleNamespace(primary_velocity=-420.0))
            bar._on_next_click.assert_called_once()
            # Swipe derecha -> pista anterior
            mini._on_horizontal_drag_end(SimpleNamespace(primary_velocity=380.0))
            bar._on_prev_click.assert_called_once()
            # Arrastre lento -> ignorado
            mini._on_horizontal_drag_end(SimpleNamespace(primary_velocity=90.0))
            self.assertEqual(bar._on_next_click.call_count, 1)
            self.assertEqual(bar._on_prev_click.call_count, 1)
            self.assertEqual(mock_haptic.call_count, 2)

    def test_desktop_bar_right_click_opens_anchored_menu(self) -> None:
        from ui.player.bar_layout import _assemble_bar_row

        page = _fake_page(width=1280, height=800, platform="windows")
        tr = Track(name="Weird Fishes", artist="Radiohead", album="In Rainbows", duration="5:18", img_url="", platform="spotify", id="t3")
        bar = self._make_bar(page, tr)
        bar._center_host = ft.Container()
        bar._fav_btn = ft.Container()
        bar._metadata_btn = ft.Container()
        bar._track_menu_btn = ft.Container()
        bar._title_txt = ft.Text("Weird Fishes")
        bar._page_ref = page

        _assemble_bar_row(bar, ft.Stack(), ft.Container(), ft.Row())
        self.assertIsInstance(bar._track_info_gesture, ft.GestureDetector)

        evt = SimpleNamespace(global_position=SimpleNamespace(x=180.0, y=740.0))
        with patch("ui.components.context_menu.show_context_menu") as show_menu:
            bar._track_info_gesture.on_secondary_tap_down(evt)

        show_menu.assert_called_once()
        _, kwargs = show_menu.call_args
        self.assertEqual(kwargs.get("x"), 180.0)
        self.assertEqual(kwargs.get("y"), 740.0)
        self.assertEqual(kwargs.get("title"), "Weird Fishes")


class TestMobileScrollDockAndRetapE2E(unittest.TestCase):
    """E2E: compactado del dock móvil al hacer scroll, guardias a11y y re-tap en nav."""

    def _make_shell(self, *, surface: str = "floating", glass: bool = False, reduce_motion: bool = False, width: int = 390, height: int = 844):
        from ui.mobile.shell import MobileShell
        from ui.theme import tokens as tok

        page = _fake_page(width=width, height=height, platform="android")
        home_body = SimpleNamespace(scroll_to=MagicMock())
        ui_stub = SimpleNamespace(
            page=page,
            state=None,
            _current_module=4,
            _panel_inicio=SimpleNamespace(_body=home_body),
            _panel_biblioteca=None,
            _panel_buscar=None,
            _panel_flow=None,
            _entity_view=None,
        )
        stack = ft.Stack(controls=[ft.Container(data="module_host", content=ft.Stack(controls=[]))])
        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", surface),
            patch.object(tok, "ACTIVE_GLASS_EFFECT", glass),
            patch("services.settings_store.get_reduce_motion", return_value=reduce_motion),
            patch("services.settings_store.get_mobile_dock_joined", return_value=False),
        ):
            shell = MobileShell(ui_stub, stack, None, on_select_module=MagicMock())
        return shell, page, ui_stub

    def test_scroll_down_compacts_and_scroll_up_or_tap_expands(self) -> None:
        from ui.theme import tokens as tok

        shell, page, _ = self._make_shell(surface="floating", reduce_motion=False)
        self.assertEqual(page._on_mobile_scroll, shell.on_content_scroll)
        self.assertFalse(shell._dock_compacted)

        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "floating"),
            patch.object(tok, "ACTIVE_GLASS_EFFECT", False),
            patch("services.settings_store.get_reduce_motion", return_value=False),
            patch("services.settings_store.get_mobile_dock_joined", return_value=False),
        ):
            shell.on_content_scroll(SimpleNamespace(pixels=20.0))
            shell.on_content_scroll(SimpleNamespace(pixels=80.0))
            self.assertTrue(shell._dock_compacted)
            # Verifica capas animadas Tier A con márgenes simétricos y cero margin duplicado
            self.assertTrue(shell._dock_anim_mode)
            self.assertIsNone(shell._compact_nav_btn.margin)
            self.assertIsNone(shell.mini_player.margin)
            self.assertEqual(shell._nav_layer.opacity, 0.0)
            self.assertEqual(shell._compact_pill_layer.opacity, 1.0)
            self.assertEqual(shell._nav_layer.left, shell._nav_layer.right)
            self.assertGreater(shell._mini_layer.left, shell._nav_layer.left)

            # Tocar la cápsula compacta restaura la barra completa conservando márgenes laterales
            with patch("ui.components.widgets.haptic"):
                shell._on_expand_dock_tap()
            self.assertFalse(shell._dock_compacted)
            self.assertEqual(shell._nav_layer.opacity, 1.0)
            self.assertEqual(shell._compact_pill_layer.opacity, 0.0)
            self.assertEqual(shell._mini_layer.left, shell._nav_layer.left)

            # Volver a bajar compacta, subir expande
            shell.on_content_scroll(SimpleNamespace(pixels=140.0))
            self.assertTrue(shell._dock_compacted)
            shell.on_content_scroll(SimpleNamespace(pixels=100.0))
            self.assertFalse(shell._dock_compacted)

    def test_scroll_dock_respects_reduce_motion_docked_and_landscape(self) -> None:
        from ui.theme import tokens as tok

        # 1. Reduce motion activo -> nunca compacta
        shell, _, _ = self._make_shell(surface="floating", reduce_motion=True)
        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "floating"),
            patch("services.settings_store.get_reduce_motion", return_value=True),
        ):
            shell.on_content_scroll(SimpleNamespace(pixels=120.0))
            self.assertFalse(shell._dock_compacted)

        # 2. Modo docked sin cristal -> nunca compacta
        shell_d, _, _ = self._make_shell(surface="docked", glass=False)
        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "docked"),
            patch.object(tok, "ACTIVE_GLASS_EFFECT", False),
            patch("services.settings_store.get_reduce_motion", return_value=False),
        ):
            shell_d.on_content_scroll(SimpleNamespace(pixels=120.0))
            self.assertFalse(shell_d._dock_compacted)

        # 3. Horizontal -> nunca compacta
        shell_l, _, _ = self._make_shell(surface="floating", width=844, height=390)
        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "floating"),
            patch("services.settings_store.get_reduce_motion", return_value=False),
        ):
            shell_l.on_content_scroll(SimpleNamespace(pixels=120.0))
            self.assertFalse(shell_l._dock_compacted)

        # 4. Preferencia de Config apagada -> nunca compacta
        shell_off, _, _ = self._make_shell(surface="floating")
        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "floating"),
            patch("services.settings_store.get_reduce_motion", return_value=False),
            patch("services.settings_store.get_mobile_compact_nav_on_scroll", return_value=False),
        ):
            shell_off.on_content_scroll(SimpleNamespace(pixels=120.0))
            self.assertFalse(shell_off._dock_compacted)

    def test_retap_active_tab_closes_detail_or_scrolls_top(self) -> None:
        shell, _, ui_stub = self._make_shell(surface="floating")
        closed = MagicMock()
        ui_stub._entity_view = SimpleNamespace(visible=True, _on_detail_back=closed)

        with patch("ui.components.widgets.haptic"):
            shell._on_nav_reselect(0)
        closed.assert_called_once()


class TestRadioStationsAndGhostDisabledE2E(unittest.TestCase):
    """E2E: radio toast + badge en Cola + recent_radios + _ghost_btn disabled."""

    def test_radio_start_persists_recent_and_shows_queue_badge(self) -> None:
        from services import settings_store
        from ui.player import bar_radio
        from ui.player.player_queue import PlayerQueuePanel

        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "settings.json")
            with patch.object(settings_store, "SETTINGS_JSON", cfg):
                page = _fake_page(width=1280, height=800, platform="windows")
                queue = PlayQueue()
                bar = SimpleNamespace(
                    _page_ref=page,
                    queue=queue,
                    _context_autoplay=None,
                    _radio_request=None,
                    _radio_seed=None,
                    _last_radio_seed=None,
                    _active_radio_label="",
                    _effective_autoplay=lambda: True,
                    _reset_radio_context=lambda: bar_radio._reset_radio_context(bar),
                    _load_and_play_current=MagicMock(),
                    subscribe=MagicMock(),
                    subscribe_position=MagicMock(),
                    unsubscribe=MagicMock(),
                    unsubscribe_position=MagicMock(),
                    is_playing=False,
                    _position_ms=0,
                    _duration_ms=0,
                )
                tr = Track(name="Jigsaw Falling Into Place", artist="Radiohead", album="In Rainbows", duration="4:09", img_url="", platform="spotify", id="r1")

                with (
                    patch("ui.player.bar_radio.build_playable_for_track", return_value=PlayableTrack(track=tr, path="", container="m4a", codec="aac", is_stream=True)),
                    patch("ui.player.bar_radio.notify") as mock_notify,
                ):
                    bar_radio.start_radio(bar, tr)

                mock_notify.assert_called_once()
                self.assertEqual(bar._active_radio_label, "Jigsaw Falling Into Place")
                recents = settings_store.get_recent_radios()
                self.assertEqual(len(recents), 1)
                self.assertEqual(recents[0]["name"], "Jigsaw Falling Into Place")

                panel = PlayerQueuePanel(page, bar)
                panel._refresh_queue_view(update=False)
                self.assertTrue(panel._radio_badge.visible)
                self.assertIn("Jigsaw Falling Into Place", panel._radio_badge_txt.value)

                # Al limpiar contexto radio, el badge desaparece
                bar_radio._reset_radio_context(bar)
                panel._refresh_queue_view(update=False)
                self.assertFalse(panel._radio_badge.visible)

                # Eliminar del historial reciente
                self.assertTrue(settings_store.remove_recent_radio("Jigsaw Falling Into Place", "Radiohead"))
                self.assertEqual(settings_store.get_recent_radios(), [])

    def test_ghost_btn_disabled_has_distinct_opacity_and_color(self) -> None:
        from ui.components.buttons import _ghost_btn
        from ui.theme.tokens import DISABLED_OPACITY

        enabled = _ghost_btn("Ok", None, lambda _e: None, disabled=False)
        disabled = _ghost_btn("Ok", None, lambda _e: None, disabled=True)
        self.assertEqual(enabled.opacity, 1.0)
        self.assertEqual(disabled.opacity, DISABLED_OPACITY)
        self.assertNotEqual(
            disabled.style.color[ft.ControlState.DEFAULT],
            disabled.style.color[ft.ControlState.DISABLED],
        )


class TestStaticIntegrityAndI18nGate(unittest.TestCase):
    """Gate anti-regresión: claves i18n completas y módulos UI importables sin errores."""

    def test_all_literal_i18n_keys_in_modified_areas_exist_in_es_and_en(self) -> None:
        es = json.loads((REPO_ROOT / "resources" / "i18n" / "es.json").read_text(encoding="utf-8"))
        en = json.loads((REPO_ROOT / "resources" / "i18n" / "en.json").read_text(encoding="utf-8"))

        target_files = [
            REPO_ROOT / "ui" / "mobile" / "mini_player.py",
            REPO_ROOT / "ui" / "mobile" / "shell.py",
            REPO_ROOT / "ui" / "player" / "bar_layout.py",
            REPO_ROOT / "ui" / "player" / "bar_radio.py",
            REPO_ROOT / "ui" / "player" / "player_queue.py",
            REPO_ROOT / "ui" / "views" / "library_sections.py",
            REPO_ROOT / "ui" / "views" / "config_sections.py",
            REPO_ROOT / "ui" / "components" / "buttons.py",
        ]
        missing: list[str] = []
        for path in target_files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
                if name == "t" and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                    key = node.args[0].value
                    if key not in es or key not in en:
                        missing.append(f"{path.name}:{node.lineno} -> {key}")
                elif name == "tn" and len(node.args) >= 2:
                    for arg in node.args[:2]:
                        if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                            if arg.value not in es or arg.value not in en:
                                missing.append(f"{path.name}:{node.lineno} -> {arg.value}")
        self.assertEqual(missing, [], f"Claves i18n faltantes: {missing}")

    def test_dotted_folder_names_not_truncated_and_unused_deps_absent(self) -> None:
        from engine.download_paths import resolve_download_dir

        with tempfile.TemporaryDirectory() as tmp:
            for folder in ("Dr. Dre", "AC.DC", "Vol. 2"):
                target = Path(tmp) / folder
                resolved = resolve_download_dir(target, create=False)
                self.assertEqual(resolved, target)
            audio_file = Path(tmp) / "track.mp3"
            self.assertEqual(resolve_download_dir(audio_file, create=False), Path(tmp))

        reqs = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        self.assertNotIn("pymongo==", reqs)
        self.assertNotIn("redis==", reqs)

    def test_fader_slider_adapts_radius_and_knob_across_presets(self) -> None:
        from ui.player.bar_layout import NeoVolumeFader
        from ui.theme import tokens as tok

        with patch.object(tok, "ACTIVE_RADIUS_PRESET", "neo_ukiyo"):
            fader = NeoVolumeFader(value=0.5, width=160, knob_width=8, knob_height=18)
            self.assertEqual(fader._rail.border_radius, tok.RADIUS_NONE)
            self.assertEqual(fader._knob.border_radius, tok.RADIUS_NONE)
            self.assertEqual(fader._knob.width, 8.0)

        with patch.object(tok, "ACTIVE_RADIUS_PRESET", "soft"), patch.object(tok, "RADIUS_SHARP", 8):
            fader.sync_radius_preset()
            self.assertEqual(fader._rail.border_radius, tok.RADIUS_PILL)
            self.assertEqual(fader._knob.border_radius, 8)
            self.assertEqual(fader._knob.width, 8.0)

        with patch.object(tok, "ACTIVE_RADIUS_PRESET", "round"):
            fader.sync_radius_preset()
            self.assertEqual(fader._rail.border_radius, tok.RADIUS_PILL)
            self.assertEqual(fader._fill.border_radius, tok.RADIUS_PILL)
            self.assertEqual(fader._knob.border_radius, tok.RADIUS_PILL)
            self.assertEqual(fader._knob.width, 4.0)
            self.assertGreater(fader._rail.left, fader._knob.left + fader._knob.width)
            self.assertLess(fader._fill.width, fader._knob.left)

    def test_high_contrast_borders_active_nav_and_wcag_text_muted(self) -> None:
        from ui.components.surfaces import active_nav_decoration, structural_border_color
        from ui.components.skeletons import PreviewSkeletonRow, SkeletonRow
        from ui.theme import tokens as tok

        # 1. Bordes estructurales sutiles por defecto vs Alto contraste
        self.addCleanup(tok.apply_high_contrast_tokens, False)
        tok.apply_high_contrast_tokens(False)
        self.assertEqual(structural_border_color(), tok.BORDER_MUTED)
        self.assertEqual(tok.GLASS_BORDER, tok.GLASS_BORDER_DARK)

        tok.apply_high_contrast_tokens(True)
        self.assertEqual(structural_border_color(), tok.BORDER_CONTROL)
        self.assertEqual(tok.GLASS_BORDER, tok.GLASS_BORDER_DARK_HC)
        tok.apply_high_contrast_tokens(False)

        # 2. Indicador activo: barra izquierda en Neo-Ukiyo vs píldora uniforme en Redondo
        with patch.object(tok, "ACTIVE_RADIUS_PRESET", "neo_ukiyo"):
            bdr, rad, _ = active_nav_decoration(True)
            self.assertEqual(rad, 0.0)
            self.assertGreater(bdr.left.width, 0.0)
            self.assertEqual(bdr.right.width, 0.0)

        with patch.object(tok, "ACTIVE_RADIUS_PRESET", "round"), patch.object(tok, "RADIUS_SHARP", 12):
            bdr, rad, _ = active_nav_decoration(True)
            self.assertEqual(rad, 12.0)
            self.assertIsNotNone(bdr.left)
            self.assertIsNotNone(bdr.right)

        # 3. Skeletons responsive (compacto no desborda en móvil) y color base unificado
        sk_desktop = SkeletonRow(0, compact=False, reduced_motion=True)
        sk_mobile = SkeletonRow(0, compact=True, reduced_motion=True)
        self.assertEqual(len(sk_desktop.content.controls), 7)
        self.assertEqual(len(sk_mobile.content.controls), 4)
        p_mobile = PreviewSkeletonRow(0, compact=True, reduced_motion=True)
        self.assertEqual(len(p_mobile.content.controls), 3)
        base_colors = {c.span_left.style.color for c in sk_mobile._ascii_cells}
        self.assertEqual(len(base_colors), 1)

        # 4. WCAG AA (>= 4.5:1) para TEXT_MUTED en los 7 temas integrados
        def _lum(h: str) -> float:
            s = h.strip().lstrip("#")
            if len(s) == 8:
                s = s[2:]
            r, g, b = (int(s[i : i + 2], 16) / 255.0 for i in (0, 2, 4))
            conv = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
            return 0.2126 * conv(r) + 0.7152 * conv(g) + 0.0722 * conv(b)

        def _contrast(a: str, b: str) -> float:
            la, lb = _lum(a), _lum(b)
            return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)

        prev_theme = tok.ACTIVE_THEME
        self.addCleanup(tok.apply_theme_tokens, prev_theme)
        for th in ("sala", "bermellon", "matcha", "valvula", "glicina", "hielo", "washi"):
            tok.apply_theme_tokens(th)
            self.assertGreaterEqual(_contrast(tok.TEXT_MUTED, tok.BG_PANEL), 4.5, f"{th} BG_PANEL")
            self.assertGreaterEqual(_contrast(tok.TEXT_MUTED, tok.BG_SURFACE), 4.5, f"{th} BG_SURFACE")
            self.assertGreaterEqual(_contrast(tok.TEXT_MUTED, tok.BG_LIST), 4.5, f"{th} BG_LIST")

    def test_all_ui_internal_imports_resolve_without_missing_symbols(self) -> None:
        """Recorre todo ui/ por AST y valida que cada `from X import sym` interno existe."""
        import importlib

        internal_roots = ("ui.", "core.", "services.", "engine.")
        os_specific = {
            "services.macos_media_session",
            "services.windows_media_session",
            "services.linux_tray",
            "services.mpris_service",
            "services.smtc_service",
        }
        broken: list[str] = []
        mod_cache: dict[str, object] = {}
        for py_file in sorted((REPO_ROOT / "ui").rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if not isinstance(node, ast.ImportFrom) or not node.module or node.level != 0:
                    continue
                if not node.module.startswith(internal_roots) or node.module in os_specific:
                    continue
                try:
                    mod = mod_cache.get(node.module)
                    if mod is None:
                        mod = mod_cache[node.module] = importlib.import_module(node.module)
                except Exception as exc:
                    broken.append(f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} import {node.module} -> {exc}")
                    continue
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    if not hasattr(mod, alias.name):
                        try:
                            importlib.import_module(f"{node.module}.{alias.name}")
                        except Exception:
                            broken.append(
                                f"{py_file.relative_to(REPO_ROOT)}:{node.lineno} missing {node.module}.{alias.name}"
                            )
        self.assertEqual(broken, [], f"Imports internos rotos en ui/: {broken}")

    def test_all_new_settings_persist_roundtrip_and_apply_live(self) -> None:
        """Valida persistencia en disco y efecto en vivo de los toggles nuevos."""
        from services import settings_store
        from ui.theme import tokens as tok
        from ui.mobile.shell import MobileShell

        with tempfile.TemporaryDirectory() as tmp:
            cfg = os.path.join(tmp, "settings.json")
            with patch.object(settings_store, "SETTINGS_JSON", cfg):
                # 1. high_contrast roundtrip + sync live de GLASS_BORDER
                self.addCleanup(tok.apply_high_contrast_tokens, False)
                settings_store.set_high_contrast(True)
                self.assertTrue(settings_store.get_high_contrast())
                tok.reload_appearance_live(None, high_contrast=True)
                self.assertTrue(tok.ACTIVE_HIGH_CONTRAST)
                self.assertEqual(tok.GLASS_BORDER, tok.GLASS_BORDER_DARK_HC)

                settings_store.set_high_contrast(False)
                self.assertFalse(settings_store.get_high_contrast())
                tok.reload_appearance_live(None, high_contrast=False)
                self.assertFalse(tok.ACTIVE_HIGH_CONTRAST)
                self.assertEqual(tok.GLASS_BORDER, tok.GLASS_BORDER_DARK)

                # 2. mobile_compact_nav_on_scroll roundtrip + reset de _dock_compacted al refrescar
                settings_store.set_mobile_compact_nav_on_scroll(False)
                self.assertFalse(settings_store.get_mobile_compact_nav_on_scroll())
                settings_store.set_mobile_compact_nav_on_scroll(True)
                self.assertTrue(settings_store.get_mobile_compact_nav_on_scroll())

                page = _fake_page(width=390, height=844, platform="android")
                ui_stub = SimpleNamespace(
                    page=page, state=None, _current_module=4,
                    _panel_inicio=None, _panel_biblioteca=None, _panel_buscar=None, _panel_flow=None, _entity_view=None,
                )
                stack = ft.Stack(controls=[ft.Container(data="module_host", content=ft.Stack(controls=[]))])
                with (
                    patch.object(tok, "ACTIVE_SURFACE_STYLE", "floating"),
                    patch.object(tok, "ACTIVE_GLASS_EFFECT", False),
                    patch("services.settings_store.get_reduce_motion", return_value=False),
                    patch("services.settings_store.get_mobile_dock_joined", return_value=False),
                ):
                    shell = MobileShell(ui_stub, stack, None, on_select_module=MagicMock())
                    shell.set_dock_compacted(True, update=False)
                    self.assertTrue(shell._dock_compacted)
                    shell.refresh_surface_chrome(update=False)
                    self.assertFalse(shell._dock_compacted)


class TestStabilityConcurrencyAndLifecycleE2E(unittest.TestCase):
    """Regresión para disabled states, concurrencia sin bloqueo, BoxDecoration y ciclo de vida."""

    def test_app_icon_button_disabled_init_mutation_and_click_guard(self) -> None:
        from ui.theme.icons import PIcons, app_icon_button
        from ui.theme.tokens import DISABLED_OPACITY

        clicked: list[object] = []
        btn = app_icon_button(PIcons.PLAY, on_click=clicked.append, disabled=True)
        self.assertTrue(btn.disabled)
        self.assertEqual(btn.opacity, DISABLED_OPACITY)
        btn.on_click(SimpleNamespace())
        self.assertEqual(clicked, [])

        btn.disabled = False
        self.assertFalse(btn.disabled)
        self.assertEqual(btn.opacity, 1.0)
        btn.on_click(SimpleNamespace())
        self.assertEqual(len(clicked), 1)

        btn.disabled = True
        self.assertEqual(btn.opacity, DISABLED_OPACITY)
        btn.on_click(SimpleNamespace())
        self.assertEqual(len(clicked), 1)

    def test_app_switch_disabled_mutation_updates_opacity(self) -> None:
        from ui.components.buttons import AppSwitch
        from ui.theme.tokens import DISABLED_OPACITY

        sw = AppSwitch(value=True, disabled=False)
        self.assertFalse(sw.disabled)
        self.assertEqual(sw.opacity, 1.0)

        sw.disabled = True
        self.assertTrue(sw.disabled)
        self.assertEqual(sw.opacity, DISABLED_OPACITY)

        sw.disabled = False
        self.assertFalse(sw.disabled)
        self.assertEqual(sw.opacity, 1.0)

    def test_apple_request_limiter_does_not_hold_lock_while_sleeping(self) -> None:
        import threading
        from services.platforms.apple import AppleRequestLimiter

        limiter = AppleRequestLimiter()
        entered_sleep = threading.Event()
        release_sleep = threading.Event()

        def _fake_sleep(secs: float) -> None:
            entered_sleep.set()
            release_sleep.wait(timeout=2.0)

        limiter.penalize(5)
        with patch("services.platforms.apple.time.sleep", side_effect=_fake_sleep):
            t = threading.Thread(target=limiter.wait_turn, daemon=True)
            t.start()
            self.assertTrue(entered_sleep.wait(timeout=1.5), "wait_turn no entró a sleep")
            # Mientras wait_turn duerme, otro hilo debe poder adquirir el lock vía penalize() sin bloquearse.
            penalize_done = threading.Event()

            def _do_penalize() -> None:
                limiter.penalize(1)
                penalize_done.set()

            t2 = threading.Thread(target=_do_penalize, daemon=True)
            t2.start()
            self.assertTrue(penalize_done.wait(timeout=1.0), "penalize() se bloqueó esperando self._lock")
            # Permitir que wait_turn termine limpiando cooldown
            with limiter._lock:
                limiter._cooldown_until = 0.0
            release_sleep.set()
            t.join(timeout=2.0)
            t2.join(timeout=2.0)

    def test_download_runner_network_change_is_thread_safe_from_worker(self) -> None:
        import asyncio
        import threading
        from core.download_flow import DownloadRunner

        state = MagicMock()
        state.download_queue = []
        runner = DownloadRunner(state)
        called_from_loop: list[bool] = []

        async def _scenario() -> None:
            loop = asyncio.get_running_loop()
            # Simular _download_task activa en el loop para que call_soon_threadsafe lo encuentre
            hold = asyncio.Event()
            state._download_task = asyncio.create_task(hold.wait())
            orig_apply = runner._apply_network_change

            def _spy_apply(net_state) -> None:
                called_from_loop.append(asyncio.get_running_loop() is loop)
                orig_apply(net_state)

            runner._apply_network_change = _spy_apply  # type: ignore[method-assign]
            err: list[Exception] = []

            def _worker() -> None:
                try:
                    runner._on_network_change(SimpleNamespace(metered=False, connected=True))
                except Exception as exc:
                    err.append(exc)

            th = threading.Thread(target=_worker, daemon=True)
            th.start()
            th.join(timeout=2.0)
            await asyncio.sleep(0.05)
            hold.set()
            await state._download_task
            self.assertEqual(err, [])
            self.assertEqual(called_from_loop, [True])

        asyncio.run(_scenario())

    def test_box_decoration_uniform_borders_on_rounded_surfaces(self) -> None:
        from tests.test_expand_false_wrap import find_flutter_layout_traps
        from ui.components.surfaces import apply_surface_style
        from ui.components.telemetry import TelemetryDrawer
        from ui.theme import tokens as tok

        # 1. apply_surface_style kind='sheet' en docked con border_radius > 0
        c = ft.Container(width=300, height=120)
        with patch.object(tok, "ACTIVE_SURFACE_STYLE", "docked"), patch.object(tok, "RADIUS_SM", 8):
            apply_surface_style(c, kind="sheet")
        self.assertEqual(find_flutter_layout_traps(c, label="sheet_docked"), [])

        # 2. TelemetryDrawer y su handle/panel con border_radius=12
        page = _fake_page(width=1280, height=800, platform="windows")
        tp = TelemetryDrawer(page)
        self.assertEqual(find_flutter_layout_traps(tp._overlay_panel, label="telemetry_panel"), [])
        self.assertEqual(find_flutter_layout_traps(tp.container, label="telemetry_container"), [])

    def test_animation_lifecycle_will_unmount_and_whats_new_reduce_motion(self) -> None:
        from core.whats_new import WhatsNewHistoryEntry, WhatsNewItem, WhatsNewRelease
        from ui.dialogs.whats_new_dialog import ReleasePager
        from ui.player.bar_layout import VinylDisc
        from ui.setup.onboarding_bg import OnboardingBackground

        # 1. VinylDisc.will_unmount detiene su driver
        disc = VinylDisc(size=44)
        disc._driver = MagicMock()
        disc.will_unmount()
        disc._driver.stop.assert_called_once()

        # 2. OnboardingBackground.will_unmount detiene su loop
        bg = OnboardingBackground(reduced_motion=True)
        bg.stop = MagicMock()
        bg.will_unmount()
        bg.stop.assert_called_once()

        # 3. ReleasePager respeta reduce_motion=True (duration=0)
        entry = WhatsNewHistoryEntry(
            release=WhatsNewRelease(
                version="5.14.0",
                headline="Novedades",
                summary="Test",
                items=(WhatsNewItem(kind="feat", title="A", body="B"),),
            ),
            is_current=True,
            unseen=False,
        )
        with patch("services.settings_store.get_reduce_motion", return_value=True):
            pager = ReleasePager([entry])
        self.assertEqual(pager._switcher.duration, 0)
        self.assertEqual(pager._switcher.reverse_duration, 0)

    def test_tag_repair_dialog_recovers_controls_on_write_error(self) -> None:
        import asyncio
        from core.models import Track
        from ui.dialogs.tag_repair_dialog import open_tag_repair_dialog

        page = _fake_page(width=1280, height=800, platform="windows")
        shown: list[ft.AlertDialog] = []
        page.show_dialog.side_effect = shown.append
        scheduled: list[object] = []

        def _capture_task(coro):
            scheduled.append(coro)
            return MagicMock()

        track = Track(
            id="1",
            name="Song",
            artist="Artist",
            album="Album",
            duration="3:00",
            img_url="",
            platform="Local",
            source_path="C:/fake/song.mp3",
        )
        prop = SimpleNamespace(
            path="C:/fake/song.mp3",
            filename="song.mp3",
            before={"title": "01 - Song"},
            after={"title": "Song"},
            changed_fields=("title",),
            reasons=("strip_prefix",),
            has_changes=True,
        )

        with (
            patch("ui.dialogs.tag_repair_dialog.spawn_task", side_effect=_capture_task),
            patch("os.path.isfile", return_value=True),
            patch("engine.audio_metadata.read_audio_metadata", return_value={"title": "01 - Song"}),
            patch("ui.dialogs.tag_repair_dialog.propose_metadata_repair", return_value=prop),
            patch("engine.audio_metadata.write_audio_metadata", side_effect=OSError("disk full")),
            patch("ui.dialogs.tag_repair_dialog.notify") as mock_notify,
        ):
            open_tag_repair_dialog(page, [track])
            self.assertEqual(len(shown), 1)
            # Ejecutar _scan_disk
            self.assertEqual(len(scheduled), 1)
            asyncio.run(scheduled.pop(0))
            dlg = shown[0]
            apply_btn = dlg.actions[-1]
            # Simular clic en Aplicar
            apply_btn.on_click(SimpleNamespace())
            self.assertEqual(len(scheduled), 1)
            asyncio.run(scheduled.pop(0))
            # Tras fallo en escritura, los botones deben volver a habilitarse (no quedarse congelados)
            self.assertFalse(apply_btn.disabled)
            mock_notify.assert_called()

    def test_song_row_rebuild_does_not_freeze_on_diff(self) -> None:
        from flet.controls.object_patch import ObjectPatch
        from core.models import Track
        from ui.components.song_row import SongRow

        tr = Track(id="t1", name="Song", artist="Artist", album="Album", duration="3:00", img_url="", platform="Spotify")
        r1 = SongRow(tr, 1, lambda _id: None)
        r2 = SongRow(tr, 1, lambda _id: None)
        self.assertNotEqual(r1.key, r2.key)
        ObjectPatch.from_diff([r1], [r2], control_cls=ft.Control)
        self.assertFalse(getattr(r2, "_frozen", False))
        r2.bgcolor = "#121212"
        self.assertEqual(r2.bgcolor, "#121212")

    def test_catalog_rows_rebuild_does_not_freeze_on_diff(self) -> None:
        from flet.controls.object_patch import ObjectPatch
        from core.library_catalog import CatalogGroup
        from core.models import Track
        from ui.views.library_catalog_view import build_catalog_sectioned_rows

        tr = Track(id="t1", name="Song", artist="Artist A", album="Alb", duration="3:00", img_url="", platform="Local")
        grp = CatalogGroup(
            kind="artists",
            key="artist_a",
            label="Artist A",
            subtitle="",
            year="",
            cover_urls=[],
            tracks=[tr],
        )
        cache: dict = {}
        rows1, _, _ = build_catalog_sectioned_rows(
            [grp], cols=2, art_box=120, use_letter_headers=False,
            on_open=lambda _g: None, card_cache=cache,
        )
        rows2, _, _ = build_catalog_sectioned_rows(
            [grp], cols=2, art_box=120, use_letter_headers=False,
            on_open=lambda _g: None, card_cache=cache,
        )
        ObjectPatch.from_diff(rows1, rows2, control_cls=ft.Control)
        self.assertFalse(getattr(rows2[0], "_frozen", False))
        # Una tercera pasada reutilizando card_cache no debe fallar al actualizar on_click
        rows3, _, _ = build_catalog_sectioned_rows(
            [grp], cols=2, art_box=120, use_letter_headers=False,
            on_open=lambda _g: None, card_cache=cache,
        )
        self.assertEqual(len(rows3), 1)

    def test_reserve_overlay_deduplicates_base_and_supports_glass_only_and_margin(self) -> None:
        from ui.components import surfaces
        from ui.theme import tokens as tok

        page = _fake_page(width=1280, height=800, platform="windows")
        lv = ft.ListView(padding=ft.Padding.only(right=0))
        drawer = ft.Container(margin=ft.Margin.all(0))

        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "docked"),
            patch.object(tok, "ACTIVE_GLASS_EFFECT", True),
        ):
            surfaces.reserve_overlay(lv, page)
            self.assertEqual(lv.padding.bottom, tok.PLAYER_BAR_H)
            # Re-registrar con nuevo padding derecho debe conservar bottom y no duplicar entrada
            surfaces.reserve_overlay(lv, page, base=ft.Padding.only(right=30))
            self.assertEqual(lv.padding.right, 30)
            self.assertEqual(lv.padding.bottom, tok.PLAYER_BAR_H)
            lv_entries = [e for e in surfaces._OVERLAY_TARGETS if e[0]() is lv]
            self.assertEqual(len(lv_entries), 1)

            surfaces.reserve_overlay(drawer, page, use_margin=True)
            self.assertEqual(drawer.margin.bottom, tok.PLAYER_BAR_H)

        with (
            patch.object(tok, "ACTIVE_SURFACE_STYLE", "docked"),
            patch.object(tok, "ACTIVE_GLASS_EFFECT", False),
        ):
            surfaces.refresh_overlay_clearance()
            self.assertEqual(lv.padding.right, 30)
            self.assertEqual(lv.padding.bottom, 0)
            self.assertEqual(drawer.margin.bottom, 0)

    def test_visual_only_config_change_batches_chrome_without_refreshing_data_panels(self) -> None:
        from ui.shell.main_ui import PlaylistManagerUI
        from ui.theme import tokens as tok

        page = _fake_page(width=1280, height=800, platform="windows")
        data_panel = MagicMock()
        config_panel = MagicMock()
        synced: list[bool] = []
        ui_stub = SimpleNamespace(
            page=page,
            _bg_texture_layer=ft.Container(),
            _nav_rail=ft.Container(),
            _panel_config=config_panel,
            _module_panels=[data_panel, config_panel],
            player_queue=MagicMock(),
            player_bar=MagicMock(_now_playing_scene=None),
            _sync_desktop_body_layout=lambda: synced.append(True),
            _mobile_shell=None,
        )
        ui_stub.refresh_surface_chrome = PlaylistManagerUI.refresh_surface_chrome.__get__(ui_stub, SimpleNamespace)

        with patch.object(tok, "ACTIVE_SURFACE_STYLE", "floating"):
            PlaylistManagerUI._on_config_changed(ui_stub, visual_only=True)

        self.assertEqual(synced, [True])
        ui_stub.player_bar.refresh_surface_style.assert_called_once_with(update=False)
        ui_stub.player_queue.refresh_surface_style.assert_called_once_with(update=False)
        data_panel.refresh.assert_not_called()
        page.update.assert_called_once()


class TestMobileManageFooterE2E(unittest.TestCase):
    """La barra real de Transferir sigue al dock en cada disposición y alto."""

    def test_footer_styles_height_and_layout(self):
        from core.state import AppState
        from ui.components import surfaces
        from tests.test_expand_false_wrap import find_flutter_layout_traps
        from ui.mobile.manage_mobile import MobileManageView
        from ui.theme import tokens

        for width, height in ((390, 844), (1280, 800)):
            for style, glass in (("docked", False), ("docked", True), ("floating", False), ("floating", True)):
                page = SimpleNamespace(width=width, height=height, overlay=[], services=[], update=MagicMock())
                ui = MagicMock(page=page, state=AppState(service=None), _content=ft.Container())
                with patch.object(tokens, "ACTIVE_SURFACE_STYLE", style), \
                        patch.object(tokens, "ACTIVE_GLASS_EFFECT", glass), \
                        patch.object(surfaces, "_MOBILE_DOCK_H", None):
                    view = MobileManageView(ui)
                    surfaces.set_mobile_dock_height(115)
                    spacers = [c.height for c in view.controls if c.data == "overlay_spacer"]
                    if style == "docked" and not glass:
                        self.assertEqual(spacers, [])
                    else:
                        self.assertEqual(spacers, [115 if width < 600 else surfaces.overlay_clearance(page)])
                    pad = view._action_dock.padding
                    self.assertEqual(bool(pad and pad.bottom), style == "floating")
                    self.assertIsNone(view._action_bar.margin)
                    view.refresh_surface_style(update=False)
                    self.assertEqual(find_flutter_layout_traps(view), [])


if __name__ == "__main__":
    unittest.main()
