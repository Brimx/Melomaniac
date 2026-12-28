"""Temas personalizados: paleta derivada, persistencia y controles de Apariencia."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from services import settings_store
from ui.theme import custom
from ui.theme import tokens


class DerivedPaletteTests(unittest.TestCase):
    def test_unreadable_choices_are_corrected(self):
        for bg, surface, accent, text in (
            ("#000000", "#000000", "#010101", "#020202"),
            ("#FFFFFF", "#FFFFFF", "#FEFEFE", "#FDFDFD"),
            ("#777777", "#888888", "#808080", "#7F7F7F"),
        ):
            p = custom.derive_palette(bg, surface, accent, text)
            self.assertGreaterEqual(custom.contrast(p["TEXT_PRIMARY"], p["BG_SURFACE"]), 4.5)
            self.assertGreaterEqual(custom.contrast(p["ACCENT"], p["BG_SURFACE"]), 3.0)
            self.assertNotEqual(p["BG_DEEP"], p["BG_SURFACE"])
            self.assertLessEqual(set(p), set(tokens._BASE_THEME_TOKENS))

    def test_hex_accepts_picker_values_and_rejects_junk(self):
        self.assertEqual(custom.normalize_hex("#ff3366cc"), "#3366CC")
        self.assertEqual(custom.normalize_hex("3366cc"), "#3366CC")
        self.assertIsNone(custom.normalize_hex("#12"))


class CustomThemeStorageTests(unittest.TestCase):
    def setUp(self):
        self.data = {}
        for name, fn in (("load_settings", lambda: dict(self.data)),
                         ("save_settings", lambda d: (self.data.clear(), self.data.update(d)))):
            patcher = patch.object(settings_store, name, fn)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(tokens.register_custom_themes, [])

    def test_save_apply_and_delete(self):
        theme = {"id": "custom:abc", "name": "Día", "bg": "#F5F0E8", "surface": "#FFFFFF",
                 "accent": "#2F5D8A", "text": "#1B1814"}
        settings_store.save_custom_theme(theme)
        settings_store.set_theme("custom:abc")
        self.assertEqual(settings_store.get_theme(), "custom:abc")
        tokens.register_custom_themes(settings_store.get_custom_themes())
        self.assertEqual(tokens.resolve_effective_theme("custom:abc"), "custom:abc")
        self.assertTrue(tokens.is_light_theme("custom:abc"))
        settings_store.delete_custom_theme("custom:abc")
        self.assertEqual(settings_store.get_theme(), "sala")

    def test_broken_entries_are_ignored(self):
        self.data["custom_themes"] = [{"id": "custom:x", "bg": "nope"}, "basura"]
        self.assertEqual(settings_store.get_custom_themes(), [])


class OptionPreviewTests(unittest.TestCase):
    def test_picking_an_option_reports_the_new_value_once(self):
        from ui.components.option_previews import OptionPreviews

        seen = []
        row = OptionPreviews("surface", [("docked", "A"), ("floating", "B")], "docked",
                             lambda e: seen.append(e.control.value))
        row.pick("floating")
        row.pick("floating")
        self.assertEqual(seen, ["floating"])


class TextureTests(unittest.TestCase):
    def test_every_pattern_has_a_tile(self):
        from ui.components.surfaces import texture_decoration

        for pattern in settings_store.VALID_BG_TEXTURES:
            if pattern != "none":
                self.assertIsNotNone(texture_decoration(pattern, 0.3), pattern)


class ColorFieldTests(unittest.TestCase):
    def test_dragging_and_hex_round_trip(self):
        from ui.components.color_field import ColorField

        seen = []
        field = ColorField("#A78BFA", seen.append)
        self.assertEqual(field.color, "#A78BFA")
        at = lambda x, y: SimpleNamespace(local_position=SimpleNamespace(x=x, y=y))
        field._pick_area(at(9999, -50))
        r, g, b = (int(seen[-1][i:i + 2], 16) for i in (1, 3, 5))
        self.assertEqual((max(r, g, b), min(r, g, b)), (255, 0))
        field._pick_hue(at(0, 5))
        self.assertEqual(seen[-1], "#FF0000")
        hue = field._hue_thumb.left
        field.set_color("#808080")
        self.assertEqual(field._hue_thumb.left, hue)


class EditorTests(unittest.TestCase):
    def test_editor_saves_the_chosen_colors(self):
        from ui.views import theme_editor

        saved, opened = [], []
        page = SimpleNamespace(show_dialog=opened.append, width=1200, platform=None)
        view = SimpleNamespace(_page_ref=page, _on_apply_theme=lambda: None, _selected_theme_id="sala")
        with patch.object(settings_store, "save_custom_theme", saved.append), \
             patch.object(settings_store, "get_custom_themes", return_value=[]), \
             patch.object(theme_editor, "close_dialog"):
            dlg = theme_editor.open_theme_editor(view, "glicina")
            dlg.actions[-1].on_click(None)
        self.assertEqual(saved[0]["accent"], "#A78BFA")
        self.assertEqual(view._selected_theme_id, saved[0]["id"])

    def test_preview_stays_put_and_adjusted_colors_are_flagged(self):
        from ui.theme import tokens as tk
        from ui.views import theme_editor

        # Texto casi igual al fondo: ``derive_palette`` lo corrige; el acento ya se lee.
        dim = {"id": "custom:dim", "name": "Dim", "bg": "#101010", "surface": "#202020",
               "accent": "#30A0F0", "text": "#222222"}
        page = SimpleNamespace(show_dialog=lambda _d: None, width=390.0, platform=None)
        view = SimpleNamespace(_page_ref=page, _on_apply_theme=lambda: None, _selected_theme_id=dim["id"])
        with patch.object(settings_store, "get_custom_themes", return_value=[dim]):
            dlg = theme_editor.open_theme_editor(view, dim["id"])
        preview, scroll = dlg.content.content.controls
        self.assertIsNotNone(preview.content)
        self.assertTrue(scroll.expand and scroll.expand_loose)
        self.assertFalse(dlg.scrollable)

        roles = scroll.content.controls[0].content.controls[1].controls[0].controls
        rows = {}
        for key, row in zip(custom.CORE_KEYS, [r for r in roles]):
            head, desc, notice = row.content.controls[1].controls
            rows[key] = (head.controls[1], desc, notice)
        self.assertEqual([k for k, v in rows.items() if v[2].visible], ["text"])
        self.assertEqual(rows["accent"][1].color, tk.TEXT_PRIMARY)  # fila seleccionada
        self.assertEqual(rows["bg"][1].color, tk.TEXT_MUTED)

    def test_creating_a_theme_never_overwrites_the_selected_one(self):
        from ui.views import theme_editor

        mine = {"id": "custom:mio", "name": "Mío", "bg": "#101010", "surface": "#202020",
                "accent": "#30A0F0", "text": "#F0F0F0"}
        saved = []
        page = SimpleNamespace(show_dialog=lambda _d: None, width=1200, platform=None)
        view = SimpleNamespace(_page_ref=page, _on_apply_theme=lambda: None, _selected_theme_id=mine["id"])
        with patch.object(settings_store, "save_custom_theme", saved.append), \
             patch.object(settings_store, "get_custom_themes", return_value=[mine]), \
             patch.object(theme_editor, "close_dialog"):
            for create in (True, False):
                theme_editor.open_theme_editor(view, mine["id"], create=create).actions[-1].on_click(None)
        self.assertNotEqual(saved[0]["id"], mine["id"])
        self.assertEqual(saved[1]["id"], mine["id"])


if __name__ == "__main__":
    unittest.main()
