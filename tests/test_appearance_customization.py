"""Pruebas unitarias para personalización visual (forma de bordes y superficies)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import flet as ft

from services import settings_store
from ui.components.dialogs import app_dialog
from ui.components.fields import app_text_field
from ui.components.surfaces import apply_surface_style
from ui.theme import tokens


class _FakePage:
    def __init__(self, controls: list | None = None, overlay: list | None = None) -> None:
        self.controls = list(controls or [])
        self.overlay = list(overlay or [])
        self.views: list = []
        self.theme = None
        self.dark_theme = None
        self.updated = 0

    def update(self) -> None:
        self.updated += 1


class TestAppearanceSettingsPersistence(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._settings_path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", str(self._settings_path))
        self._p2 = patch.object(settings_store, "CONFIG_DIR", self._tmp.name)
        self._p3 = patch.object(settings_store, "_CACHE", None)
        self._p1.start()
        self._p2.start()
        self._p3.start()

    def tearDown(self) -> None:
        self._p3.stop()
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def test_radius_preset_roundtrip_and_invalid_fallback(self) -> None:
        self.assertEqual(settings_store.get_ui_radius_preset(), "neo_ukiyo")
        for preset in ("soft", "round", "neo_ukiyo"):
            settings_store.set_ui_radius_preset(preset)
            self.assertEqual(settings_store.get_ui_radius_preset(), preset)
        settings_store.set_ui_radius_preset("invalido")
        self.assertEqual(settings_store.get_ui_radius_preset(), "neo_ukiyo")

    def test_surface_style_roundtrip_and_invalid_fallback(self) -> None:
        self.assertEqual(settings_store.get_ui_surface_style(), "docked")
        self.assertFalse(settings_store.get_ui_glass_effect())
        for style in ("floating", "docked"):
            settings_store.set_ui_surface_style(style)
            self.assertEqual(settings_store.get_ui_surface_style(), style)
        # Compatibilidad: valor antiguo 'glass' se mapea a 'floating'
        settings_store.set_ui_surface_style("glass")
        self.assertEqual(settings_store.get_ui_surface_style(), "floating")
        settings_store.set_ui_surface_style("otro")
        self.assertEqual(settings_store.get_ui_surface_style(), "docked")
        settings_store.set_ui_glass_effect(True)
        self.assertTrue(settings_store.get_ui_glass_effect())
        settings_store.set_ui_glass_effect(False)
        self.assertFalse(settings_store.get_ui_glass_effect())
        self.assertEqual(settings_store.get_ui_glass_grain(), "none")
        for g in ("subtle", "acrylic", "none"):
            settings_store.set_ui_glass_grain(g)
            self.assertEqual(settings_store.get_ui_glass_grain(), g)
        settings_store.set_ui_glass_grain("otro")
        self.assertEqual(settings_store.get_ui_glass_grain(), "none")


class TestDynamicRadiusAndGlassTokens(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_theme = tokens.ACTIVE_THEME
        self._orig_radius = tokens.ACTIVE_RADIUS_PRESET
        self._orig_surface = tokens.ACTIVE_SURFACE_STYLE
        self._orig_glass = tokens.ACTIVE_GLASS_EFFECT
        tokens.reload_theme_live(None, "sala")
        tokens.reload_appearance_live(
            None, radius_preset="neo_ukiyo", surface_style="docked", glass_effect=False
        )

    def tearDown(self) -> None:
        tokens.reload_theme_live(None, self._orig_theme)
        tokens.reload_appearance_live(
            None,
            radius_preset=self._orig_radius,
            surface_style=self._orig_surface,
            glass_effect=self._orig_glass,
        )

    def test_resolve_radius_values_presets_and_numeric_slider(self) -> None:
        self.assertEqual(tokens.resolve_radius_values("neo_ukiyo"), (3, 6, 5, 4))
        self.assertEqual(tokens.resolve_radius_values("soft"), (8, 12, 14, 6))
        self.assertEqual(tokens.resolve_radius_values("round"), (12, 18, 22, 8))
        self.assertEqual(tokens.resolve_radius_values(0), (0, 0, 0, 0))
        self.assertEqual(tokens.resolve_radius_values(6), (6, 9, 11, 4))
        # Clamp superior para evitar deformar botones/portadas
        self.assertEqual(tokens.resolve_radius_values(50), (12, 18, 22, 8))

    def test_glass_tokens_derive_from_active_theme_polarity(self) -> None:
        tokens.reload_theme_live(None, "sala")
        sala_bg, sala_border = tokens.GLASS_BG, tokens.GLASS_BORDER
        tokens.reload_theme_live(None, "bermellon")
        berm_bg, berm_border = tokens.GLASS_BG, tokens.GLASS_BORDER
        tokens.reload_theme_live(None, "washi")
        washi_bg, washi_border = tokens.GLASS_BG, tokens.GLASS_BORDER

        self.assertNotEqual(sala_bg, berm_bg)
        self.assertNotEqual(sala_bg, washi_bg)
        self.assertEqual(sala_border, berm_border)
        self.assertEqual(sala_border, tokens.GLASS_BORDER_DARK)
        self.assertEqual(washi_border, tokens.GLASS_BORDER_LIGHT)

    def test_reload_appearance_live_remaps_radii_only_and_preserves_invariants(self) -> None:
        sharp_box = ft.Container(border_radius=tokens.RADIUS_SHARP, padding=3)
        sm_box = ft.Container(border_radius=tokens.RADIUS_SM)
        sheet_box = ft.Container(
            border_radius=ft.BorderRadius.only(
                top_left=tokens.RADIUS_SM,
                top_right=tokens.RADIUS_SM,
                bottom_left=0,
                bottom_right=0,
            )
        )
        zero_box = ft.Container(border_radius=tokens.RADIUS_NONE)
        pill_box = ft.Container(border_radius=tokens.RADIUS_PILL)
        skipped_box = ft.Container(border_radius=tokens.RADIUS_SHARP)
        skipped_box._skip_radius_remap = True  # type: ignore[attr-defined]
        txt = ft.Text("demo", max_lines=3)
        btn = ft.Button(
            "OK",
            style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=tokens.RADIUS_SHARP)),
        )
        dlg = ft.AlertDialog(shape=ft.RoundedRectangleBorder(radius=tokens.RADIUS_SM))
        mounted_field = app_text_field(hint_text="mounted")

        page = _FakePage(
            controls=[
                ft.Column(
                    [sharp_box, sm_box, sheet_box, zero_box, pill_box, skipped_box, txt, btn, mounted_field]
                )
            ],
            overlay=[dlg],
        )

        rad, surf = tokens.reload_appearance_live(page, radius_preset="round", surface_style="floating")
        self.assertEqual((rad, surf), ("round", "floating"))
        self.assertEqual(tokens.RADIUS_SHARP, 12)
        self.assertEqual(tokens.RADIUS_SM, 18)
        self.assertEqual(tokens.RADIUS_FLOAT, 22)

        # Controles montados remapeados
        self.assertEqual(sharp_box.border_radius, 12)
        self.assertEqual(sm_box.border_radius, 18)
        self.assertEqual(sheet_box.border_radius.top_left, 18)
        self.assertEqual(sheet_box.border_radius.bottom_left, 0)
        self.assertEqual(btn.style.shape.radius, 12)
        self.assertEqual(dlg.shape.radius, 18)
        self.assertEqual(mounted_field.border[ft.ControlState.DEFAULT].border_radius, 12)

        # Invariantes intactos
        self.assertEqual(sharp_box.padding, 3)
        self.assertEqual(txt.max_lines, 3)
        self.assertEqual(tokens.PAPER_LIFT, 3)
        self.assertEqual(zero_box.border_radius, 0)
        self.assertEqual(pill_box.border_radius, 999)
        self.assertEqual(skipped_box.border_radius, 3)

        # Defaults dinámicos en app_dialog y app_text_field
        new_dlg = app_dialog("T", ft.Text("c"), [])
        self.assertEqual(new_dlg.shape.radius, 18)
        new_field = app_text_field(hint_text="x")
        self.assertEqual(new_field.border[ft.ControlState.DEFAULT].border_radius, 12)

    def test_paper_relief_switches_to_uniform_rounded_border_and_bijective_art_radius(self) -> None:
        from ui.components.surfaces import apply_paper_relief, paper_border

        card = apply_paper_relief(ft.Container(border_radius=tokens.RADIUS_SM))
        thumb = ft.Container(border_radius=tokens.RADIUS_ART)
        # En neo_ukiyo: canto inferior de 2 px
        self.assertEqual(card.border.bottom.width, tokens.PAPER_CANTO_PX)
        self.assertEqual(thumb.border_radius, 4)

        page = _FakePage(controls=[card, thumb])
        tokens.reload_appearance_live(page, radius_preset="round")
        self.assertEqual(card.border_radius, 18)
        # En round: borde uniforme para que Flutter respete border_radius sin esquinas cuadradas
        self.assertEqual(card.border.bottom.width, card.border.top.width)
        self.assertEqual(card.clip_behavior, ft.ClipBehavior.ANTI_ALIAS)
        self.assertEqual(paper_border().bottom.width, paper_border().top.width)
        # Miniatura acotada a 8 px (no 12 ni 18)
        self.assertEqual(thumb.border_radius, 8)

        # Volver a neo_ukiyo restaura borde editorial y radio de miniatura
        tokens.reload_appearance_live(page, radius_preset="neo_ukiyo")
        self.assertEqual(card.border.bottom.width, tokens.PAPER_CANTO_PX)
        self.assertEqual(thumb.border_radius, 4)


class TestSurfaceStyleHelper(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_theme = tokens.ACTIVE_THEME
        self._orig_radius = tokens.ACTIVE_RADIUS_PRESET
        self._orig_surface = tokens.ACTIVE_SURFACE_STYLE
        self._orig_glass = tokens.ACTIVE_GLASS_EFFECT
        tokens.reload_theme_live(None, "sala")
        tokens.reload_appearance_live(
            None, radius_preset="neo_ukiyo", surface_style="docked", glass_effect=False
        )

    def tearDown(self) -> None:
        tokens.reload_theme_live(None, self._orig_theme)
        tokens.reload_appearance_live(
            None,
            radius_preset=self._orig_radius,
            surface_style=self._orig_surface,
            glass_effect=self._orig_glass,
        )

    def test_apply_surface_style_four_combinations_and_reduce_motion(self) -> None:
        for kind in ("player_bar", "mobile_dock"):
            c = ft.Container()
            is_mob = kind == "mobile_dock"
            expected_sigma = tokens.GLASS_BLUR_SIGMA_MOBILE if is_mob else tokens.GLASS_BLUR_SIGMA

            # 1) Acoplado + sólido
            apply_surface_style(c, kind=kind, is_mobile=is_mob, surface_style="docked", glass_effect=False, reduce_motion=False)
            self.assertEqual(c.border_radius, tokens.RADIUS_NONE)
            self.assertIsNone(c.blur)

            # 2) Acoplado + cristal (mantiene border_radius=0 pero aplica blur + translucidez sin gradiente fijo arriba)
            apply_surface_style(c, kind=kind, is_mobile=is_mob, surface_style="docked", glass_effect=True, reduce_motion=False)
            self.assertEqual(c.border_radius, tokens.RADIUS_NONE)
            self.assertIsInstance(c.blur, ft.Blur)
            self.assertEqual(c.blur.sigma_x, expected_sigma)
            self.assertIsNone(c.gradient)

            # 3) Flotante + sólido (respeta RADIUS_FLOAT=5 de Neo-Ukiyo, sin forzar redondo)
            apply_surface_style(c, kind=kind, is_mobile=is_mob, surface_style="floating", glass_effect=False, reduce_motion=False)
            self.assertEqual(c.border_radius, 5)
            self.assertIsNone(c.blur)
            self.assertEqual(c.clip_behavior, ft.ClipBehavior.ANTI_ALIAS)

            # 4) Flotante + cristal
            apply_surface_style(c, kind=kind, is_mobile=is_mob, surface_style="floating", glass_effect=True, reduce_motion=False)
            self.assertEqual(c.border_radius, 5)
            self.assertIsInstance(c.blur, ft.Blur)
            self.assertEqual(c.blur.sigma_x, expected_sigma)
            self.assertIsNone(c.gradient)

            # Con reducir movimiento activo, cristal omite Blur pero conserva forma y translucidez
            apply_surface_style(c, kind=kind, is_mobile=is_mob, surface_style="floating", glass_effect=True, reduce_motion=True)
            self.assertIsNone(c.blur)
            self.assertEqual(c.border_radius, 5)

        # Rail en modo superpuesto añade padding inferior para no ocultar Perfil y Configuración detrás de PlayerBar
        rail = ft.Container()
        apply_surface_style(rail, kind="rail", surface_style="docked", glass_effect=False, reduce_motion=False)
        self.assertEqual(rail.margin.bottom, 0)
        apply_surface_style(rail, kind="rail", surface_style="docked", glass_effect=True, reduce_motion=False)
        self.assertGreaterEqual(rail.margin.bottom, tokens.PLAYER_BAR_H)
        self.assertEqual(rail.padding.bottom, tokens.RAIL_PAD_V)
        # El rail no tiene contenido detrás: se queda sólido aunque el cristal esté activo
        self.assertEqual(rail.bgcolor, tokens.SIDEBAR_BG)
        self.assertIsNone(rail.blur)

        bar = ft.Container()
        tokens.apply_glass_grain_tokens("subtle")
        apply_surface_style(bar, kind="player_bar", surface_style="docked", glass_effect=True, reduce_motion=False)
        self.assertIsNotNone(bar.image)
        tokens.apply_glass_grain_tokens("none")

        # En modo flotante, los bordes exteriores del rail y el panel de cola/letra
        # se alinean al mismo margen que la barra de reproducción (SPACE_3).
        float_bar = ft.Container()
        float_rail = ft.Container()
        float_queue = ft.Container()
        apply_surface_style(float_bar, kind="player_bar", surface_style="floating", glass_effect=False, reduce_motion=False)
        apply_surface_style(float_rail, kind="rail", surface_style="floating", glass_effect=False, reduce_motion=False)
        apply_surface_style(float_queue, kind="queue_panel", surface_style="floating", glass_effect=False, reduce_motion=False)
        self.assertEqual(float_rail.margin.left, float_bar.margin.left)
        self.assertEqual(float_queue.margin.right, float_bar.margin.right)
        self.assertEqual(float_rail.margin.left, tokens.SPACE_3)
        self.assertEqual(float_queue.margin.right, tokens.SPACE_3)

    def test_apply_surface_style_popover_sheet_and_toast(self) -> None:
        from ui.components.dialogs import notify

        pop = ft.Container()
        apply_surface_style(pop, kind="popover", surface_style="docked", glass_effect=True, reduce_motion=False)
        self.assertEqual(pop.bgcolor, tokens.GLASS_SURFACE)
        self.assertIsInstance(pop.blur, ft.Blur)
        self.assertIsNone(pop.gradient)

        sheet = ft.Container()
        apply_surface_style(sheet, kind="sheet", is_mobile=True, surface_style="floating", glass_effect=True, reduce_motion=True)
        self.assertEqual(sheet.bgcolor, tokens.GLASS_SURFACE)
        self.assertEqual(sheet.border_radius, tokens.RADIUS_FLOAT)
        self.assertIsNone(sheet.blur)

        tokens.reload_appearance_live(None, surface_style="docked", glass_effect=True)
        fake_page = _FakePage()
        snack = notify(fake_page, "Guardado")
        self.assertEqual(snack.bgcolor, ft.Colors.TRANSPARENT)
        self.assertIsInstance(snack.content, ft.Container)
        self.assertEqual(snack.content.bgcolor, tokens.GLASS_SURFACE)

    def test_apply_surface_style_queue_chip_and_solid_dialog(self) -> None:
        q = ft.Container()
        apply_surface_style(q, kind="queue_panel", surface_style="docked", glass_effect=True, reduce_motion=False)
        self.assertIsNone(q.blur)  # en la fila no hay contenido detrás
        patcher = patch("services.settings_store.get_ui_queue_overlay", return_value=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        apply_surface_style(q, kind="queue_panel", surface_style="docked", glass_effect=True, reduce_motion=False)
        self.assertEqual(q.bgcolor, tokens.GLASS_SIDEBAR)
        self.assertIsInstance(q.blur, ft.Blur)
        self.assertGreaterEqual(q.margin.bottom, tokens.PLAYER_BAR_H)
        apply_surface_style(q, kind="queue_panel", surface_style="docked", glass_effect=False, reduce_motion=False)
        self.assertEqual(q.bgcolor, tokens.BG_PANEL)
        self.assertIsNone(q.blur)

        chip = ft.Container()
        apply_surface_style(chip, kind="glass_chip", surface_style="docked", glass_effect=True, reduce_motion=False)
        self.assertEqual(chip.bgcolor, tokens.GLASS_SURFACE)
        self.assertIsInstance(chip.blur, ft.Blur)

        tokens.reload_appearance_live(None, surface_style="docked", glass_effect=True)
        dlg_glass = app_dialog("T", ft.Text("c"), [])
        self.assertEqual(dlg_glass.bgcolor, tokens.BG_PANEL)
        self.assertIsNone(dlg_glass.barrier_color)
        tokens.reload_appearance_live(None, surface_style="docked", glass_effect=False)
        dlg_solid = app_dialog("T", ft.Text("c"), [])
        self.assertIsNone(dlg_solid.barrier_color)


class TestMobileDock(unittest.TestCase):
    def _overlay(self, joined: bool):
        from ui.mobile.shell import MobileShell

        self.addCleanup(
            tokens.reload_appearance_live,
            None,
            surface_style=tokens.ACTIVE_SURFACE_STYLE,
            glass_effect=tokens.ACTIVE_GLASS_EFFECT,
        )
        tokens.reload_appearance_live(None, surface_style="floating", glass_effect=True)
        shell = SimpleNamespace(
            header=ft.Container(), _module_stack=ft.Container(), mini_player=ft.Container(), nav_bar=ft.Container(),
        )
        shell._sync_header_space = lambda **_kw: None
        shell._compose_dock = lambda: MobileShell._compose_dock(shell)
        with (
            patch("services.settings_store.get_reduce_motion", return_value=False),
            patch("services.settings_store.get_mobile_dock_joined", return_value=joined),
        ):
            apply_surface_style(shell.mini_player, kind="mini_player", is_mobile=True)
            apply_surface_style(shell.nav_bar, kind="mobile_nav", is_mobile=True)
            return shell, MobileShell._compose_body_layout(shell).controls[-1].content

    def test_separate_capsules_keep_the_blur_inside(self) -> None:
        shell, dock = self._overlay(joined=False)
        self.assertEqual([w.content for w in dock.controls], [shell.mini_player, shell.nav_bar])
        for wrapper in dock.controls:
            self.assertIsInstance(wrapper.content.blur, ft.Blur)
            # Un margen en la propia cápsula también se difuminaría.
            self.assertIsNone(wrapper.content.margin)
            self.assertGreater(wrapper.padding.left, 0)

    def test_joined_capsule_blurs_once(self) -> None:
        shell, wrapper = self._overlay(joined=True)
        self.assertIsInstance(wrapper.content.blur, ft.Blur)
        self.assertIsNone(wrapper.content.margin)
        self.assertIsNone(shell.mini_player.blur)
        self.assertIsNone(shell.nav_bar.blur)


class TestGlassSurfaces(unittest.TestCase):
    def setUp(self) -> None:
        self.addCleanup(
            tokens.reload_appearance_live,
            None,
            surface_style=tokens.ACTIVE_SURFACE_STYLE,
            glass_effect=tokens.ACTIVE_GLASS_EFFECT,
        )
        tokens.reload_appearance_live(None, surface_style="docked", glass_effect=True)

    def test_only_home_scrolls_under_the_mobile_header(self) -> None:
        from ui.mobile.shell import MobileShell
        from ui.views.home_view import HomeView

        self.assertTrue(HomeView.scrolls_under_header)
        home, other = ft.Container(), ft.Container()
        home.scrolls_under_header = True
        shell = SimpleNamespace(_page_ref=_FakePage(), _views=ft.Stack([home, other]))
        with patch("ui.mobile.is_compact", return_value=True):
            MobileShell._sync_header_space(shell)
            self.assertEqual((home.margin.top, other.margin.top), (0, tokens.MOBILE_HEADER_H))
            late = ft.Column()
            MobileShell._sync_header_space(shell, late)
            self.assertEqual(late.margin.top, tokens.MOBILE_HEADER_H)
            tokens.reload_appearance_live(None, surface_style="docked", glass_effect=False)
            MobileShell._sync_header_space(shell)
            self.assertEqual(other.margin.top, 0)

    def test_cover_backdrop_loads_once_and_goes_away_without_glass(self) -> None:
        import asyncio
        from ui.views import home_recents

        calls = []
        view = SimpleNamespace(_last_cont_cover_key=("u", 1, 1), _platter_card=ft.Container(), _disposed=False)

        async def run() -> None:
            home_recents._refresh_cont_backdrop(view)
            home_recents._refresh_cont_backdrop(view)
            await asyncio.sleep(0.1)

        with (
            patch("ui.player.cover_art.resolve_local_cover", return_value=b"x"),
            patch("ui.player.cover_art.extract_blurred_backdrop", side_effect=lambda *a, **k: calls.append(1) or b"png"),
        ):
            asyncio.run(run())
        self.assertEqual(len(calls), 1)
        self.assertEqual(view._platter_card.image.src, b"png")
        tokens.reload_appearance_live(None, surface_style="docked", glass_effect=False)
        home_recents._refresh_cont_backdrop(view)
        self.assertIsNone(view._platter_card.image)

    def test_washi_shadows_use_dark_ink_instead_of_cream_bg_deep(self) -> None:
        from ui.components.surfaces import popover_shadow

        self.addCleanup(tokens.reload_theme_live, None, tokens.ACTIVE_THEME)
        tokens.reload_theme_live(None, "washi")
        pop_sh = popover_shadow()
        bar = ft.Container()
        apply_surface_style(bar, kind="player_bar", surface_style="floating", glass_effect=True, reduce_motion=False)
        cream_pop = ft.Colors.with_opacity(tokens.POPOVER_OPACITY, tokens.BG_DEEP)
        cream_glass = ft.Colors.with_opacity(0.18, tokens.BG_DEEP)
        self.assertNotEqual(pop_sh.color, cream_pop)
        self.assertEqual(pop_sh.color, ft.Colors.with_opacity(tokens.POPOVER_OPACITY, tokens.TEXT_PRIMARY))
        self.assertNotEqual(bar.shadow[0].color, cream_glass)
        self.assertEqual(bar.shadow[0].color, ft.Colors.with_opacity(0.18, tokens.TEXT_PRIMARY))

    def test_mobile_header_glass_sets_bottom_glass_border(self) -> None:
        hdr = ft.Container()
        apply_surface_style(hdr, kind="mobile_header", is_mobile=True, surface_style="docked", glass_effect=True)
        self.assertIsInstance(hdr.border, ft.Border)
        self.assertEqual(hdr.border.bottom.color, tokens.GLASS_BORDER)
        self.assertEqual(hdr.border.bottom.width, 1)
        apply_surface_style(hdr, kind="mobile_header", is_mobile=True, surface_style="docked", glass_effect=False)
        self.assertIsNone(hdr.border)

    def test_overlay_clearance_desktop_docked_glass_matches_player_bar_height(self) -> None:
        from ui.components.surfaces import overlay_clearance

        page = _FakePage()
        with patch("ui.mobile.is_compact", return_value=False):
            tokens.reload_appearance_live(None, surface_style="docked", glass_effect=True)
            self.assertEqual(overlay_clearance(page), tokens.PLAYER_BAR_H)
            tokens.reload_appearance_live(None, surface_style="floating", glass_effect=True)
            self.assertEqual(overlay_clearance(page), tokens.PLAYER_BAR_H + tokens.SPACE_3)


class TestGlassDialog(unittest.TestCase):
    def _open(self, *, glass: bool, reduce: bool = False) -> ft.AlertDialog:
        from ui.components.dialogs import dialog_action, show_dialog

        self.addCleanup(tokens.reload_appearance_live, None, glass_effect=tokens.ACTIVE_GLASS_EFFECT)
        tokens.reload_appearance_live(None, glass_effect=glass)
        dlg = app_dialog("Título", ft.Text("c"), [dialog_action("OK", lambda _e: None)], width=300)
        page = SimpleNamespace(show_dialog=lambda _d: None, width=1200)
        with (
            patch("services.settings_store.get_reduce_motion", return_value=reduce),
            patch("ui.mobile.is_compact", return_value=False),
        ):
            show_dialog(page, dlg)
            show_dialog(page, dlg)  # reabrir no vuelve a envolver
        return dlg

    def test_glass_dialog_blurs_once_and_keeps_its_actions(self) -> None:
        from ui.components.dialogs import dialog_actions, set_dialog_actions

        dlg = self._open(glass=True)
        self.assertIsInstance(dlg.content.blur, ft.Blur)
        self.assertEqual(dlg.bgcolor, ft.Colors.TRANSPARENT)
        self.assertEqual((dlg.title, dlg.actions), (None, []))
        self.assertEqual(len(dialog_actions(dlg)), 1)
        set_dialog_actions(dlg, [ft.Text("a"), ft.Text("b")])
        self.assertEqual(len(dialog_actions(dlg)), 2)

    def test_scroll_is_limited_to_the_real_content_height(self) -> None:
        from ui.components.dialogs import fit_scroll

        box = fit_scroll(ft.Text("x"))
        inner = box.content.controls[0]
        inner.on_size_change(SimpleNamespace(height=320.0))
        self.assertEqual(box.max_height, 320.0)
        inner.on_size_change(SimpleNamespace(height=80.0))
        self.assertEqual(box.max_height, 80.0)

    def test_solid_without_glass_or_with_reduced_motion(self) -> None:
        for kwargs in ({"glass": False}, {"glass": True, "reduce": True}):
            dlg = self._open(**kwargs)
            self.assertEqual(dlg.bgcolor, tokens.BG_PANEL)
            self.assertEqual(len(dlg.actions), 1)


class TestOverlayClearance(unittest.TestCase):
    def test_scroll_areas_keep_room_under_overlaid_bars(self) -> None:
        from ui.components.surfaces import refresh_overlay_clearance, reserve_overlay

        self.addCleanup(
            tokens.reload_appearance_live,
            None,
            surface_style=tokens.ACTIVE_SURFACE_STYLE,
            glass_effect=tokens.ACTIVE_GLASS_EFFECT,
        )
        tokens.reload_appearance_live(None, surface_style="floating", glass_effect=False)
        page = _FakePage()
        lv = ft.ListView(padding=ft.Padding.only(bottom=20))
        col = ft.Column([ft.Text("a")], scroll=ft.ScrollMode.AUTO)
        reserve_overlay(lv, page)
        reserve_overlay(col, page)
        self.assertGreater(lv.padding.bottom, 20 + tokens.MOBILE_NAV_BAR_H)
        self.assertEqual(len(col.controls), 2)

        tokens.reload_appearance_live(None, surface_style="docked", glass_effect=False)
        refresh_overlay_clearance()
        self.assertEqual(lv.padding.bottom, 20)
        self.assertEqual(len(col.controls), 1)


class TestConfigAppearanceControls(unittest.TestCase):
    def test_build_apariencia_section_exposes_shape_and_surface_toggles(self) -> None:
        from ui.views.config_sections import build_apariencia_section

        noop = lambda *a, **kw: None
        dummy_view = SimpleNamespace(
            _is_compact=False,
            _selected_theme_id="sala",
            _on_theme_change=noop,
            _on_apply_theme=noop,
            _on_radius_preset_change=noop,
            _on_surface_style_change=noop,
            _on_texture_change=noop,
            _on_texture_intensity_change=noop,
            _on_scene_blur_change=noop,
            _on_explicit_badge_change=noop,
            select_section=noop,
        )
        cards = build_apariencia_section(dummy_view)
        self.assertEqual(len(cards), 4)
        self.assertIsNotNone(getattr(dummy_view, "_radius_preset_seg", None))
        self.assertIsNotNone(getattr(dummy_view, "_surface_style_seg", None))
        self.assertIsNotNone(getattr(dummy_view, "_glass_effect_sw", None))

    def test_compact_hides_rows_that_depend_on_a_disabled_option(self) -> None:
        from ui.views.config_sections import build_apariencia_section, sync_dependent_rows

        values = {"get_ui_glass_effect": False, "get_ui_surface_style": "docked", "get_bg_texture": "none"}
        patches = [patch.object(settings_store, name, lambda name=name: values[name]) for name in values]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        noop = lambda *a, **kw: None
        view = SimpleNamespace(
            _is_compact=True, _selected_theme_id="sala", _on_theme_change=noop, _on_apply_theme=noop,
            _on_texture_change=noop, _on_explicit_badge_change=noop, select_section=noop,
        )
        build_apariencia_section(view)
        rows = (view._glass_grain_row, view._texture_intensity_row, view._mobile_dock_row)
        self.assertEqual([(r.visible, r._separator.visible) for r in rows], [(False, False)] * 3)

        values.update(get_ui_glass_effect=True, get_bg_texture="sei")
        sync_dependent_rows(view)
        self.assertEqual([(r.visible, r._separator.visible) for r in rows], [(True, True)] * 3)

        values.update(get_ui_glass_effect=False, get_ui_surface_style="floating")
        sync_dependent_rows(view)
        self.assertEqual([r.visible for r in rows], [False, True, True])


class TestMobileManageFooterClearance(unittest.TestCase):
    """La barra de Transferir queda sobre el dock; sus listas no repiten el hueco."""

    def test_compact_parent_reserves_once(self):
        import flet as ft

        from ui.components import surfaces
        from ui.theme import tokens

        compact = SimpleNamespace(width=390, height=844)
        desktop = SimpleNamespace(width=1280, height=800)
        with patch.object(tokens, "ACTIVE_SURFACE_STYLE", "floating"), \
                patch.object(tokens, "ACTIVE_GLASS_EFFECT", True):
            for page, is_small in ((compact, True), (desktop, False)):
                footer = ft.Container(height=64)
                column = ft.Column([ft.ListView(), footer])
                lv = ft.ListView(padding=ft.Padding.only(bottom=20))
                lv._compact_parent_reserves = True
                surfaces.reserve_overlay(column, page)
                surfaces.reserve_overlay(lv, page)
                extra = surfaces.overlay_clearance(page)
                self.assertGreater(extra, 0)
                self.assertEqual(column.controls[-1].height, extra)
                self.assertIs(column.controls[-2], footer)
                self.assertEqual(lv.padding.bottom, 20 if is_small else 20 + extra)


if __name__ == "__main__":
    unittest.main()
