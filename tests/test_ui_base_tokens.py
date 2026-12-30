import sys
import unittest
from pathlib import Path

import flet as ft

from ui.components import widgets as w
from ui.theme import tokens as t
from ui.theme.icons import PIcons

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import audit_ui  # noqa: E402


class TokensTest(unittest.TestCase):
    def test_tokens(self):
        self.assertEqual(t._BASE_THEME_TOKENS["TEXT_PRIMARY"], "#FFF2EDE4")
        self.assertEqual((t.RADIUS_NONE, t.RADIUS_SHARP, t.RADIUS_SM), (0, 3, 6))
        self.assertEqual(t.HANKO, "#FFD9443B")
        self.assertEqual(t.ONBOARDING_DISC_SEAL, t.SEAL_COLOR)
        self.assertEqual((t.MOTION_PRESS_MS, t.MOTION_EXIT_MS), (90, 167))
        for n in ("PAPER_BG", "BORDER_CONTROL", "SHADOW_INK", "ON_ACCENT"):
            self.assertTrue(hasattr(t, n))


class HelpersTest(unittest.TestCase):
    def test_helpers_build(self):
        noop = lambda *a: None
        self.assertIsInstance(w.kicker("hola"), ft.Text)
        self.assertEqual(w.kicker("hola").value, "HOLA")
        tabs = w.tab_underline([("a", "A"), ("b", "B")], "a", noop)
        self.assertEqual(len(tabs.controls), 2)
        self.assertEqual(tabs.controls[0].border.bottom.width, 2)

        # Cambiar de activo muta los mismos controles: sin reconstruir el Row,
        # el animate de 120 ms del subrayado sí interpola.
        first = tabs.controls[0]
        tabs.set_active("b", update=False)
        self.assertIs(tabs.controls[0], first)
        self.assertEqual(tabs.active, "b")
        self.assertEqual(first.border.bottom.color, ft.Colors.TRANSPARENT)
        self.assertEqual(tabs.controls[1].border.bottom.color, t.ACCENT)
        self.assertIsInstance(w.table_header(["TÍTULO", ("DUR", None)]), ft.Container)
        es = w.empty_state(PIcons.INFO, "Vacío", "Nada", "Ir", noop)
        self.assertEqual(len(es.controls), 4)
        self.assertEqual(w.hanko_seal("音").border_radius, t.RADIUS_SHARP)
        d = w.collapsible_drawer("REGISTRO", "3 eventos", ft.Text("x"))
        self.assertFalse(d.content.controls[1].visible)
        opts = [("yt", "YouTube", PIcons.YOUTUBE_LOGO), ("sp", "Spotify", PIcons.SPOTIFY_LOGO)]
        self.assertEqual(len(w.platform_select(opts, "yt", noop).items), 2)

    def test_buttons(self):
        b = w._primary_btn("Ok", PIcons.PLAY, lambda e: None)
        self.assertEqual(b.style.shape.radius, t.RADIUS_SHARP)
        self.assertEqual(b.style.animation_duration, t.MOTION_PRESS_MS)
        g = w._ghost_btn("No", None, lambda e: None)
        self.assertEqual(g.style.shape.radius, t.RADIUS_SHARP)

    def test_ghost_btn_inherits_state_colors_and_disabled_border(self):
        expected_colors = {
            ft.ControlState.DEFAULT: t.TEXT_MUTED,
            ft.ControlState.HOVERED: t.TEXT_PRIMARY,
            ft.ControlState.DISABLED: ft.Colors.with_opacity(t.DISABLED_OPACITY, t.TEXT_MUTED),
        }
        expected_disabled_side = ft.BorderSide(
            1, ft.Colors.with_opacity(t.DISABLED_OPACITY, t.BORDER_MUTED)
        )
        g_plain = w._ghost_btn("Cancelar", None, lambda e: None)
        self.assertEqual(g_plain.style.color, expected_colors)
        self.assertEqual(g_plain.style.side[ft.ControlState.DISABLED], expected_disabled_side)
        self.assertIsNone(g_plain.content.color)

        g_icon = w._ghost_btn("Cancelar", PIcons.X, lambda e: None)
        self.assertEqual(g_icon.style.color, expected_colors)
        self.assertEqual(g_icon.style.side[ft.ControlState.DISABLED], expected_disabled_side)
        self.assertIsNone(g_icon.content.controls[0].color)
        self.assertIsNone(g_icon.content.controls[-1].color)

    def test_app_switch(self):
        events: list[bool] = []
        sw = w.app_switch(value=False, label="Prueba", on_change=lambda e: events.append(e.control.value))
        self.assertIsInstance(sw, w.AppSwitch)
        self.assertFalse(sw.value)
        self.assertFalse(sw.disabled)
        self.assertEqual(sw._box.width, 36)
        self.assertEqual(sw._box.height, 18)
        self.assertEqual(sw._box.border_radius, t.RADIUS_SHARP)
        self.assertEqual(sw._thumb.width, 12)
        self.assertEqual(sw._thumb.height, 12)
        self.assertEqual(sw._thumb.left, 2)

        sw._box.on_click(None)
        self.assertTrue(sw.value)
        self.assertEqual(events, [True])
        self.assertEqual(sw._thumb.left, 20)
        self.assertEqual(sw._thumb.bgcolor, t.ACCENT)

        sw_disabled = w.app_switch(value=True, disabled=True, on_change=lambda e: events.append(e.control.value))
        self.assertTrue(sw_disabled.value)
        self.assertTrue(sw_disabled.disabled)
        self.assertEqual(sw_disabled.opacity, t.DISABLED_OPACITY)
        sw_disabled._box.on_click(None)
        self.assertTrue(sw_disabled.value)
        self.assertEqual(events, [True])


class TouchTargetTest(unittest.TestCase):
    """En compacto crece la zona táctil, no lo que se ve."""

    def setUp(self):
        from core.platform import set_mobile_preview

        set_mobile_preview(True)
        self.addCleanup(set_mobile_preview, False)

    def test_segmented_toggle_keeps_its_drawn_frame(self):
        from ui.components.scaling import _rescale_control_tree

        seg = w.app_segmented_toggle([("a", "A"), ("b", "B")], "a")
        frame = seg.content.controls[0].content
        hit, _txt = seg._item_controls["b"]
        self.assertEqual((seg.height, hit.height), (48, 48))
        self.assertLess(frame.height, 48)
        hit.on_click(None)
        self.assertEqual(seg.value, "b")
        self.assertEqual(seg._faces["b"].bgcolor, t.ACCENT_HALO)
        self.assertIsNone(hit.bgcolor)
        # El cambio de escala en vivo no encoge la zona.
        _rescale_control_tree([seg], 100, 100)
        self.assertEqual((seg.height, hit.height), (48, 48))

    def test_switch_is_wrapped_without_resizing(self):
        sw = w.app_switch(value=False)
        hit = sw.controls[0]
        self.assertEqual((hit.width, hit.height), (48, 48))
        self.assertEqual((sw._box.width, sw._box.height), (36, 18))
        hit.on_click(None)
        self.assertTrue(sw.value)


class SelectedChoiceContrastTest(unittest.TestCase):
    def test_description_is_not_muted_on_the_selection_halo(self):
        from ui.setup.onboarding import _choice_tile

        for active, color in ((True, t.TEXT_PRIMARY), (False, t.TEXT_MUTED)):
            tile, _check = _choice_tile("Tema", "Detalle", active=active, on_click=None)
            self.assertEqual(tile.data.color, color)


class AuditTest(unittest.TestCase):
    def test_scan_and_strict(self):
        res = audit_ui.scan()
        self.assertIn("hex fuera de tokens", res)
        self.assertEqual(audit_ui.main([]), 0)


if __name__ == "__main__":
    unittest.main()
