"""Pruebas unitarias para ui/shell/title_bar.py (CustomTitleBar)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import flet as ft

from ui.shell.title_bar import CustomTitleBar
from ui.theme.icons import PIcons
from ui.theme.tokens import TITLE_BAR_H


class TestCustomTitleBar(unittest.TestCase):
    def _make_page(self) -> SimpleNamespace:
        win = SimpleNamespace(
            minimized=False,
            maximized=False,
            close=MagicMock(),
        )
        return SimpleNamespace(window=win, update=MagicMock())

    def test_layout_and_window_controls(self) -> None:
        page = self._make_page()
        bar = CustomTitleBar(page)  # type: ignore[arg-type]

        self.assertEqual(bar.height, TITLE_BAR_H)
        self.assertIsInstance(bar._drag_area, ft.WindowDragArea)
        self.assertTrue(bar._drag_area.maximizable)
        self.assertEqual(bar._max_ico.value, PIcons.SQUARE)

        bar._on_minimize()
        self.assertTrue(page.window.minimized)

        bar._on_toggle_maximize()
        self.assertTrue(page.window.maximized)
        self.assertEqual(bar._max_ico.value, PIcons.COPY)

        bar._on_toggle_maximize()
        self.assertFalse(page.window.maximized)
        self.assertEqual(bar._max_ico.value, PIcons.SQUARE)

        bar._on_close()
        page.window.close.assert_called_once()

    def test_on_close_callback_takes_precedence(self) -> None:
        page = self._make_page()
        called = MagicMock()
        bar = CustomTitleBar(page, on_close=called)  # type: ignore[arg-type]
        bar._on_close()
        called.assert_called_once()
        page.window.close.assert_not_called()


if __name__ == "__main__":
    unittest.main()
