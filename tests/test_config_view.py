"""Tests unitarios para settings_store (claves de Config/Escena/Letras) y ConfigView."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

import services.settings_store as settings_store
import ui.views.config_view as config_view_mod
from ui.components.widgets import AppSwitch
from ui.views.config_sections import CONFIG_SECTIONS
from ui.views.config_view import ConfigView


def _mock_page(width: float = 1280.0, height: float = 800.0) -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.overlay = []
    page.services = []
    page.window = MagicMock()
    page.window.width = width

    def _run_task(coro_fn, *args, **kwargs):
        # Evita RuntimeWarning en tests síncronos cerrando corrutinas no ejecutadas.
        coro = coro_fn(*args, **kwargs)
        if hasattr(coro, "close"):
            coro.close()
        return MagicMock()

    page.run_task = MagicMock(side_effect=_run_task)
    return page


def _walk_controls(root: ft.Control) -> list[ft.Control]:
    found: list[ft.Control] = []
    stack: list[Any] = [root]
    while stack:
        ctrl = stack.pop()
        if ctrl is None:
            continue
        if isinstance(ctrl, ft.Control):
            found.append(ctrl)
        for attr in ("content",):
            child = getattr(ctrl, attr, None)
            if child is not None:
                stack.append(child)
        for attr in ("controls", "segments"):
            children = getattr(ctrl, attr, None)
            if isinstance(children, (list, tuple)):
                stack.extend(children)
    return found


class SettingsStoreConfigTests(unittest.TestCase):
    """Verifica persistencia, validaciones y reset de claves en settings_store."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._path)
        self._p2 = patch.object(settings_store, "ensure_config_dir", lambda: self._path.parent.mkdir(parents=True, exist_ok=True))
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def test_defaults_and_roundtrip_for_lyrics_scene_and_appearance(self) -> None:
        self.assertTrue(settings_store.get_lyrics_enabled())
        self.assertEqual(settings_store.get_lyrics_provider(), "lrclib")
        self.assertFalse(settings_store.get_lyrics_save_lrc())
        self.assertFalse(settings_store.get_lyrics_embed_tags())
        self.assertEqual(settings_store.get_lyrics_mp4_mode(), "lrc")
        self.assertTrue(settings_store.get_scene_show_disc())
        self.assertTrue(settings_store.get_scene_ambient_bg())
        self.assertFalse(settings_store.get_reduce_motion())
        self.assertEqual(settings_store.get_theme(), "system")

        settings_store.set_lyrics_enabled(False)
        settings_store.set_lyrics_provider("local")
        settings_store.set_lyrics_save_lrc(True)
        settings_store.set_lyrics_embed_tags(True)
        settings_store.set_lyrics_mp4_mode("plain")
        settings_store.set_scene_show_disc(False)
        settings_store.set_scene_ambient_bg(False)
        settings_store.set_reduce_motion(True)
        settings_store.set_mpris_enabled(False)
        settings_store.set_theme("matcha")
        settings_store.set_preferred_browser("firefox")

        self.assertFalse(settings_store.get_lyrics_enabled())
        self.assertEqual(settings_store.get_lyrics_provider(), "local")
        self.assertTrue(settings_store.get_lyrics_save_lrc())
        self.assertTrue(settings_store.get_lyrics_embed_tags())
        self.assertEqual(settings_store.get_lyrics_mp4_mode(), "plain")
        settings_store.set_lyrics_mp4_mode("invalid")
        self.assertEqual(settings_store.get_lyrics_mp4_mode(), "lrc")
        self.assertFalse(settings_store.get_scene_show_disc())
        self.assertFalse(settings_store.get_scene_ambient_bg())
        self.assertTrue(settings_store.get_reduce_motion())
        self.assertFalse(settings_store.get_mpris_enabled())
        self.assertEqual(settings_store.get_theme(), "matcha")
        self.assertEqual(settings_store.get_preferred_browser(), "firefox")

    def test_theme_validation_and_reset(self) -> None:
        settings_store.set_theme("desconocido")
        self.assertEqual(settings_store.get_theme(), "system")

        settings_store.set_onboarding_done(True)
        settings_store.set_theme("washi")
        settings_store.reset_settings(preserve_onboarding=True)
        self.assertTrue(settings_store.get_onboarding_done())
        self.assertEqual(settings_store.get_theme(), "system")


class ConfigViewTests(unittest.TestCase):
    """Verifica construcción perezosa, responsividad, controles nativos y guardas."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._path)
        self._p2 = patch.object(settings_store, "ensure_config_dir", lambda: self._path.parent.mkdir(parents=True, exist_ok=True))
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def test_about_opens_legal_notice_with_bundled_license(self) -> None:
        page = _mock_page()
        view = ConfigView(page)
        view.select_section("acerca")
        button = next(
            control for control in _walk_controls(view)
            if getattr(getattr(control, "on_click", None), "__name__", "") == "_on_show_legal_notice"
        )
        button.on_click(None)

        dlg = page.show_dialog.call_args.args[0]
        values = [control.value for control in _walk_controls(dlg.content) if isinstance(control, ft.Text)]
        self.assertTrue(dlg.scrollable)
        self.assertIn("Datos en tu equipo", values)
        self.assertTrue(any("issue público en GitHub" in value for value in values))
        license_text = (Path(__file__).resolve().parents[1] / "LICENSE").read_text(encoding="utf-8")
        self.assertIn(license_text.strip(), values)
        dlg.actions[-1].on_click(None)
        self.assertFalse(dlg.open)

    def test_lazy_section_construction_only_instantiates_active_section(self) -> None:
        page = _mock_page(1280)
        with (
            patch.object(config_view_mod, "build_general_section", wraps=config_view_mod.build_general_section) as b_gen,
            patch.object(config_view_mod, "build_conexiones_section", wraps=config_view_mod.build_conexiones_section) as b_con,
            patch.object(config_view_mod, "build_reproduccion_section", wraps=config_view_mod.build_reproduccion_section) as b_rep,
            patch.object(config_view_mod, "build_apariencia_section", wraps=config_view_mod.build_apariencia_section) as b_apa,
            patch.object(config_view_mod, "build_acerca_section", wraps=config_view_mod.build_acerca_section) as b_ace,
        ):
            view = ConfigView(page)
            self.assertEqual(view._active_section, "general")
            self.assertEqual(b_gen.call_count, 1)
            self.assertEqual(b_con.call_count, 0)
            self.assertEqual(b_rep.call_count, 0)
            self.assertEqual(b_apa.call_count, 0)
            self.assertEqual(b_ace.call_count, 0)

            view.select_section("apariencia", update=False)
            self.assertEqual(b_apa.call_count, 1)
            self.assertEqual(b_con.call_count, 0)
            self.assertEqual(b_rep.call_count, 0)
            self.assertEqual(b_ace.call_count, 0)

            for sec_id, _num, _label, _icon in CONFIG_SECTIONS:
                view.select_section(sec_id, update=False)
                self.assertEqual(view._active_section, sec_id)
                self.assertGreater(len(view._body_col.controls), 0)

    def test_responsive_breakpoints_compact_normal_wide_and_acerca_split(self) -> None:
        view_compact = ConfigView(_mock_page(960))
        self.assertTrue(view_compact._is_compact)
        self.assertFalse(view_compact._is_wide)
        self.assertIsInstance(view_compact._layout_host.content, ft.Column)

        view = ConfigView(_mock_page(1280))
        self.assertFalse(view._is_compact)
        self.assertFalse(view._is_wide)
        self.assertIsInstance(view._layout_host.content, ft.Row)

        view.select_section("acerca", update=False)
        controls_normal = _walk_controls(view._body_col)
        self.assertTrue(any(isinstance(c, ft.ExpansionTile) for c in controls_normal))

        # Simula evento de tamaño > 1440 px en el propio contenedor.
        view._on_size_change(SimpleNamespace(width=1520.0))  # type: ignore[arg-type]
        self.assertFalse(view._is_compact)
        self.assertTrue(view._is_wide)
        controls_wide = _walk_controls(view._body_col)
        # En wide las atajos van en columna lateral (sin desplegable), pero
        # el desplegable de créditos/licencias sí permanece.
        self.assertEqual(sum(isinstance(c, ft.ExpansionTile) for c in controls_wide), 1)
        self.assertIsInstance(view._body_col.controls[0], ft.Row)

        # Al encoger <= 1024 px la navegación pasa arriba como Column sin ancho fijo de cuerpo.
        view._on_size_change(SimpleNamespace(width=980.0))  # type: ignore[arg-type]
        self.assertTrue(view._is_compact)
        self.assertIsNone(view._body_frame.width)
        self.assertIsInstance(view._layout_host.content, ft.Column)

    def test_no_duplicate_reduce_motion_in_apariencia(self) -> None:
        view = ConfigView(_mock_page(1280))
        view.select_section("apariencia", update=False)
        ap_controls = _walk_controls(view._body_col)
        switches = [c for c in ap_controls if isinstance(c, (ft.Switch, AppSwitch))]
        self.assertEqual(
            {s._on_change for s in switches},
            {view._on_scene_blur_change},
        )
        texts = [getattr(c, "value", "") for c in ap_controls if isinstance(c, ft.Text)]
        self.assertFalse(any("Ir a Accesibilidad" in str(t) for t in texts))
        # B9: sin tarjeta «Próximamente» ni motivos de deshabilitado en Apariencia.
        self.assertFalse(any("No disponible:" in str(t) for t in texts))

        view.select_section("accesibilidad", update=False)
        acc_switches = [c for c in _walk_controls(view._body_col) if isinstance(c, (ft.Switch, AppSwitch))]
        # En Accesibilidad tanto Reducir movimiento como Foco reforzado están activos.
        self.assertEqual(sum(1 for sw in acc_switches if not sw.disabled), 2)

    def test_mobile_landscape_uses_narrow_sidebar_and_on_page_resize(self) -> None:
        from ui.views.config_sections import cfg_card

        page = _mock_page(390, 844)
        page.platform = ft.PagePlatform.ANDROID
        view = ConfigView(page)
        self.assertTrue(view._is_compact)
        self.assertIsInstance(view._layout_host.content, ft.Column)
        # Sin numeración 01..09 en el selector compacto ni en navegación lateral
        nav_texts = [c.value for c in _walk_controls(view._nav_ctrl) if isinstance(c, ft.Text)]
        self.assertFalse(any(str(v).isdigit() and len(str(v)) == 2 for v in nav_texts))

        # Rotación a horizontal (>= 680 y w > h): pasa a 2 columnas con barra de 176 px
        page.width = 844.0
        page.height = 390.0
        view.on_page_resize()
        self.assertFalse(view._is_compact)
        self.assertTrue(view._is_landscape_compact)
        self.assertIsInstance(view._layout_host.content, ft.Row)
        self.assertEqual(view._nav_ctrl.width, 176)
        self.assertIsNone(view._body_frame.width)
        side_texts = [c.value for c in _walk_controls(view._nav_ctrl) if isinstance(c, ft.Text)]
        self.assertFalse(any(str(v).isdigit() and len(str(v)) == 2 for v in side_texts))

        # Vuelta a vertical: vuelve a compact=True
        page.width = 390.0
        page.height = 844.0
        view.on_page_resize()
        self.assertTrue(view._is_compact)
        self.assertIsInstance(view._layout_host.content, ft.Column)

        # cfg_card oculta el separador si el control inicia visible=False
        hidden_ctrl = ft.Text("oculto", visible=False)
        cfg_card("T", "", [ft.Text("a"), hidden_ctrl])
        self.assertFalse(hidden_ctrl._separator.visible)

    def test_native_controls_persist_volume_lyrics_provider_sort_and_theme(self) -> None:
        on_change = MagicMock()
        view = ConfigView(_mock_page(1280), on_change=on_change)

        view.select_section("reproduccion", update=False)
        view._on_volume_sliding(SimpleNamespace(control=SimpleNamespace(value=0.42)))
        self.assertEqual(view._vol_label.value, "42 %")
        self.assertNotAlmostEqual(settings_store.get_volume(), 0.42, places=2)

        view._on_volume_commit(SimpleNamespace(control=SimpleNamespace(value=0.42)))
        self.assertAlmostEqual(settings_store.get_volume(), 0.42, places=2)

        view._on_lyrics_provider_change(SimpleNamespace(control=SimpleNamespace(selected=["off"])))
        self.assertEqual(settings_store.get_lyrics_provider(), "off")

        view._on_library_sort_change(SimpleNamespace(control=SimpleNamespace(value="az")))
        self.assertEqual(settings_store.get_library_sort_order(), "az")

        view.select_section("apariencia", update=False)
        ap_controls = _walk_controls(view._body_col)
        self.assertFalse(any(isinstance(c, (ft.Radio, ft.RadioGroup)) for c in ap_controls))
        self.assertIn("washi", view._theme_tiles)
        from ui.theme import tokens as tok_mod
        from ui.theme.tokens import is_light_theme, reload_theme_live
        orig_theme = tok_mod.ACTIVE_THEME
        try:
            view._on_theme_change(SimpleNamespace(control=SimpleNamespace(value="bermellon")))
            view._on_apply_theme()
            self.assertEqual(settings_store.get_theme(), "bermellon")
            self.assertFalse(is_light_theme())
            self.assertGreaterEqual(on_change.call_count, 4)

            view._on_theme_change(theme_id="washi")
            view._on_apply_theme()
            self.assertEqual(settings_store.get_theme(), "washi")
            self.assertTrue(is_light_theme())
            self.assertEqual(view._page_ref.theme_mode, ft.ThemeMode.LIGHT)
            self.assertEqual(tok_mod.BG_DEEP, "#FFF6F1E6")
        finally:
            reload_theme_live(view._page_ref, "sala")
            self.assertEqual(view._page_ref.theme_mode, ft.ThemeMode.DARK)
            if orig_theme != "sala":
                reload_theme_live(view._page_ref, orig_theme)

    def test_selection_accent_updates_live_across_sala_matcha_washi_and_back(self) -> None:
        from ui.components.widgets import app_dialog, app_text, input_border, selection_border
        from ui.theme import tokens as tok_mod
        from ui.theme.tokens import DARK_THEME_OVERRIDES, reload_theme_live
        from ui.views.playlist_detail_rows import apply_row_visual_state

        page = _mock_page(1280)
        page.controls = []
        orig_theme = tok_mod.ACTIVE_THEME
        reload_theme_live(page, "sala")
        try:
            # Panel no montado aún en page.controls (p. ej. HomeView/SearchView en _module_panels)
            unmounted_card = ft.Container(
                bgcolor=tok_mod.BG_PANEL,
                shadow=[ft.BoxShadow(blur_radius=0, spread_radius=0, offset=ft.Offset(2, 2), color=tok_mod.SHADOW_INK)],
                content=ft.Text("Unmounted", color=tok_mod.ACCENT),
            )
            page._get_theme_roots = lambda: [unmounted_card]
            # Controles montados en Sala de escucha
            mounted_row = ft.Container(
                bgcolor=tok_mod.BG_HOVER,
                border=selection_border(True),
                content=ft.Checkbox(
                    value=True,
                    fill_color={ft.ControlState.SELECTED: tok_mod.ACCENT, ft.ControlState.DEFAULT: tok_mod.BG_SURFACE},
                    border_side=ft.BorderSide(1.5, tok_mod.DECOR_LINE),
                ),
            )
            page.controls.append(mounted_row)

            # Sala -> Matcha: tanto montados como recién seleccionados/creados usan Matcha
            reload_theme_live(page, "matcha")
            matcha_accent = DARK_THEME_OVERRIDES["matcha"]["ACCENT"]
            matcha_hover = DARK_THEME_OVERRIDES["matcha"]["BG_HOVER"]
            self.assertEqual(mounted_row.border.left.color, matcha_accent)
            self.assertEqual(mounted_row.bgcolor, matcha_hover)
            self.assertEqual(mounted_row.content.fill_color[ft.ControlState.SELECTED], matcha_accent)
            self.assertEqual(unmounted_card.content.color, matcha_accent)
            self.assertEqual(unmounted_card.shadow[0].color, DARK_THEME_OVERRIDES["matcha"]["SHADOW_INK"])

            fresh_row = ft.Container()
            apply_row_visual_state(fresh_row, selected=True)
            self.assertEqual(fresh_row.border.left.color, matcha_accent)
            self.assertEqual(fresh_row.bgcolor, matcha_hover)
            ib = input_border()
            self.assertEqual(ib[ft.ControlState.DEFAULT].side.color, DARK_THEME_OVERRIDES["matcha"]["BORDER_LIGHT"])
            self.assertEqual(ib[ft.ControlState.FOCUSED].side.color, matcha_accent)
            self.assertEqual(app_text("x").color, DARK_THEME_OVERRIDES["matcha"]["TEXT_PRIMARY"])
            expected_dlg_bg = (
                tok_mod.GLASS_SURFACE
                if tok_mod.ACTIVE_GLASS_EFFECT
                else DARK_THEME_OVERRIDES["matcha"]["BG_PANEL"]
            )
            self.assertEqual(app_dialog("t", ft.Text("b"), []).bgcolor, expected_dlg_bg)

            # Matcha -> Washi: sin fugas de Sala ni Matcha
            page.controls.append(fresh_row)
            reload_theme_live(page, "washi")
            washi_accent = DARK_THEME_OVERRIDES["washi"]["ACCENT"]
            washi_hover = DARK_THEME_OVERRIDES["washi"]["BG_HOVER"]
            washi_decor = DARK_THEME_OVERRIDES["washi"]["DECOR_LINE"]
            self.assertEqual(mounted_row.border.left.color, washi_accent)
            self.assertIn(
                mounted_row.content.border_side.color,
                (washi_decor, DARK_THEME_OVERRIDES["washi"]["BORDER_LIGHT"]),
            )
            self.assertEqual(fresh_row.border.left.color, washi_accent)
            self.assertIn(
                fresh_row.bgcolor,
                (washi_hover, DARK_THEME_OVERRIDES["washi"]["CHIP_BG"]),
            )
            washi_new_row = ft.Container()
            apply_row_visual_state(washi_new_row, selected=True)
            self.assertEqual(washi_new_row.border.left.color, washi_accent)
            self.assertEqual(washi_new_row.bgcolor, washi_hover)
            self.assertEqual(selection_border(True).left.color, washi_accent)
        finally:
            reload_theme_live(page, "sala")
            self.assertEqual(selection_border(True).left.color, tok_mod._BASE_THEME_TOKENS["ACCENT"])
            if orig_theme != "sala":
                reload_theme_live(page, orig_theme)

    def test_descargas_mp4_lyrics_dropdown_persists_even_when_download_embed_off(self) -> None:
        on_change = MagicMock()
        view = ConfigView(_mock_page(1280), on_change=on_change)
        view.select_section("descargas", update=False)

        self.assertIsNotNone(view._mp4_lyrics_dd)
        self.assertFalse(view._mp4_lyrics_dd.disabled)
        self.assertEqual(view._mp4_lyrics_dd.value, "lrc")

        view._on_lyrics_mp4_mode_change(SimpleNamespace(control=SimpleNamespace(value="plain")))
        self.assertEqual(settings_store.get_lyrics_mp4_mode(), "plain")

        view._on_embed_lyrics_change(SimpleNamespace(control=SimpleNamespace(value=True)))
        self.assertTrue(settings_store.get_lyrics_embed_tags())
        self.assertFalse(view._mp4_lyrics_dd.disabled)

        view._on_embed_lyrics_change(SimpleNamespace(control=SimpleNamespace(value=False)))
        self.assertFalse(settings_store.get_lyrics_embed_tags())
        self.assertFalse(view._mp4_lyrics_dd.disabled)

    def test_ui_scale_viewport_compensates_dimensions_and_resets_at_100(self) -> None:
        from ui.components.widgets import sync_ui_scale_viewport

        page = _mock_page(1200)
        page.height = 800
        host = ft.Container(left=0, right=0, top=0, bottom=0)
        page._ui_scale_host = host

        factor = sync_ui_scale_viewport(page, 125)
        self.assertAlmostEqual(factor, 1.25)
        self.assertAlmostEqual(host.width, 960.0)
        self.assertAlmostEqual(host.height, 640.0)
        self.assertIsInstance(host.scale, ft.Scale)
        self.assertAlmostEqual(host.scale.scale, 1.25)

        factor_reset = sync_ui_scale_viewport(page, 100)
        self.assertAlmostEqual(factor_reset, 1.0)
        self.assertIsNone(host.scale)
        self.assertIsNone(host.width)
        self.assertEqual(host.right, 0)


class ConfigViewAsyncTests(unittest.IsolatedAsyncioTestCase):
    """Verifica confirmaciones asíncronas (quitar carpeta local)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._path)
        self._p2 = patch.object(settings_store, "ensure_config_dir", lambda: self._path.parent.mkdir(parents=True, exist_ok=True))
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    async def test_remove_local_folder_requires_confirmation_and_isolates_rows(self) -> None:
        folder = str(Path(self._tmp.name) / "musica-uno")
        settings_store.add_local_folder(folder)
        view = ConfigView(_mock_page(1280))
        view.select_section("biblioteca", update=False)

        self.assertTrue(all(ctrl.is_isolated() for ctrl in view._local_folders_col.controls))

        with patch.object(view, "_ask_confirm", new=AsyncMock(return_value=False)) as ask_mock:
            await view._remove_local_folder_async(folder)
            ask_mock.assert_awaited_once()
            self.assertEqual(settings_store.get_local_folders(), [folder])

        with patch.object(view, "_ask_confirm", new=AsyncMock(return_value=True)) as ask_mock:
            await view._remove_local_folder_async(folder)
            ask_mock.assert_awaited_once()
            self.assertEqual(settings_store.get_local_folders(), [])

    async def test_verify_without_service_does_not_instantiate_api_service_and_ask_confirm_uses_app_dialog(self) -> None:
        view = ConfigView(_mock_page(1280))
        self.assertIsNone(view.auth_manager)
        self.assertIsNone(view.service)

        await view._verify_platform_async("YouTube Music")
        self.assertEqual(view._provider_status["YouTube Music"]["label"], "Sin servicio")

        with patch.object(config_view_mod, "app_dialog", wraps=config_view_mod.app_dialog) as dlg_spy, \
             patch.object(config_view_mod, "show_dialog") as show_mock:
            def _dismiss_first(page, dlg):
                dlg.on_dismiss(None)

            show_mock.side_effect = _dismiss_first
            res = await view._ask_confirm("Título", "Mensaje")
            self.assertFalse(res)
            dlg_spy.assert_called_once()


if __name__ == "__main__":
    unittest.main()
