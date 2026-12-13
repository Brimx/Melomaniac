"""La ✕ de limpieza de ``app_text_field(clearable=True)`` (F3)."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

from ui.components.widgets import app_text_field


class TestTextFieldClear(unittest.TestCase):
    def test_clear_empties_and_fires_on_change(self):
        seen = []
        field = app_text_field(value="consulta", clearable=True, on_change=seen.append)
        btn = field.suffix
        self.assertIsNotNone(btn)
        self.assertTrue(btn.visible)
        btn.on_click(SimpleNamespace(control=btn))
        self.assertEqual(field.value, "")
        self.assertEqual(len(seen), 1)
        self.assertIs(seen[0].control, field)

    def test_clear_button_hidden_without_text_and_shows_on_change(self):
        field = app_text_field(value="", clearable=True)
        self.assertFalse(field.suffix.visible)
        field.value = "abc"
        field.on_change(SimpleNamespace(control=field))
        self.assertTrue(field.suffix.visible)

    def test_no_clear_button_by_default(self):
        field = app_text_field(value="abc")
        self.assertIsNone(field.suffix)


if __name__ == "__main__":
    unittest.main()
