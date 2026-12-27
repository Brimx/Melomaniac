"""Tests unitarios para el catálogo y diálogo «Novedades / What's New»."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import flet as ft

from core.config import APP_VERSION
from core.i18n import set_language
from core.whats_new import (
    clear_whats_new_cache,
    get_whats_new,
    get_whats_new_history,
)
from ui.components.dialogs import dialog_actions
from ui.dialogs.whats_new_dialog import build_whats_new_dialog, open_whats_new_dialog

_WHATS_NEW_DIR = Path(__file__).resolve().parent.parent / "resources" / "whats_new"


def _release(headline: str) -> dict:
    return {
        "headline": headline,
        "items": [{"kind": "fix", "title": "T", "body": "B"}],
    }


def _walk(node):
    if node is None or isinstance(node, str):
        return
    yield node
    yield from _walk(getattr(node, "content", None))
    for child in getattr(node, "controls", None) or []:
        yield from _walk(child)


def _texts(node) -> list[str]:
    return [n.value for n in _walk(node) if isinstance(n, ft.Text)]


def _fake_page(width: int = 390):
    return SimpleNamespace(
        width=width,
        height=844,
        platform=ft.PagePlatform.ANDROID,
        show_dialog=lambda dlg: None,
        update=lambda: None,
    )


class TestWhatsNewHistory(unittest.TestCase):
    def setUp(self) -> None:
        set_language("es")
        es = {v: _release(f"es {v}") for v in ("5.9.0", "5.10.2", "5.11.0", "5.12.0")}
        en = {v: _release(f"en {v}") for v in (*es, "5.10.0")}
        patcher = mock.patch(
            "core.whats_new._load_catalog",
            lambda lang: {"es": es, "en": en}.get(lang, {}),
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _versions(self, *args, **kwargs) -> list[str]:
        return [e.release.version for e in get_whats_new_history(*args, **kwargs)]

    def test_numeric_order_limit_and_no_future_versions(self) -> None:
        self.assertEqual(self._versions("5.11.0"), ["5.11.0", "5.10.2", "5.10.0"])
        self.assertEqual(self._versions("5.11.0", limit=2), ["5.11.0", "5.10.2"])

    def test_unseen_flags(self) -> None:
        def flags(seen: str) -> list[bool]:
            return [e.unseen for e in get_whats_new_history("5.12.0", seen)]

        self.assertEqual(flags("5.10.2"), [True, True, False])
        self.assertEqual(flags(""), [True, False, False])
        self.assertEqual(flags("5.12.0"), [False, False, False])

    def test_rc_suffix(self) -> None:
        history = get_whats_new_history("5.11.0-rc7", "5.10.2-rc1")
        self.assertEqual(history[0].release.version, "5.11.0")
        self.assertTrue(history[0].is_current)
        self.assertEqual([e.unseen for e in history], [True, False, False])

    def test_language_fallback_per_release(self) -> None:
        history = get_whats_new_history("5.11.0", lang="es")
        self.assertEqual(
            [e.release.headline for e in history],
            ["es 5.11.0", "es 5.10.2", "en 5.10.0"],
        )

    def test_current_without_entry_still_opens_history(self) -> None:
        dlg = open_whats_new_dialog(_fake_page(), version="5.11.5")  # type: ignore[arg-type]
        assert dlg is not None
        self.assertEqual([e.release.version for e in dlg.data._entries], ["5.10.0", "5.10.2", "5.11.0"])
        self.assertEqual(dlg.data.release.version, "5.11.0")

    def test_one_page_per_release_with_arrows_and_swipe(self) -> None:
        dlg = open_whats_new_dialog(
            _fake_page(), version="5.12.0", last_seen_version="5.10.2"  # type: ignore[arg-type]
        )
        assert dlg is not None
        pager = dlg.data
        # La actual es el último punto; hacia la izquierda, las anteriores.
        self.assertEqual(pager.release.version, "5.12.0")
        self.assertEqual(list(pager._pages), [pager.index])  # las demás, al visitarlas
        self.assertTrue(pager._next.disabled)
        self.assertEqual(pager._prev.tooltip, "v5.11.0")
        self.assertNotIn("SIN VER", _texts(pager._pages[pager.index]))
        pager._prev.on_click(None)
        self.assertEqual(pager.release.version, "5.11.0")
        self.assertIn("SIN VER", _texts(pager._pages[pager.index]))
        self.assertIn("v5.11.0", _texts(pager.title))
        swipe = lambda speed: pager._on_swipe(SimpleNamespace(primary_velocity=speed))
        swipe(900)
        self.assertEqual(pager.release.version, "5.10.2")
        self.assertTrue(pager._prev.disabled)
        swipe(900)
        swipe(-100)  # demasiado lento: era scroll
        self.assertEqual(pager.release.version, "5.10.2")
        swipe(-900)
        self.assertEqual(pager.release.version, "5.11.0")



class TestWhatsNewDialog(unittest.TestCase):
    def setUp(self) -> None:
        clear_whats_new_cache()
        set_language("es")

    def test_build_and_open_dialog(self) -> None:
        shown: list[ft.AlertDialog] = []
        popped = [0]
        fake_page = SimpleNamespace(
            width=1200,
            height=800,
            platform=ft.PagePlatform.LINUX,
            show_dialog=lambda dlg: shown.append(dlg),
            pop_dialog=lambda: popped.__setitem__(0, popped[0] + 1),
            update=lambda: None,
        )
        dismissed = [0]
        dlg = open_whats_new_dialog(
            fake_page,  # type: ignore[arg-type]
            version=APP_VERSION,
            on_dismiss=lambda: dismissed.__setitem__(0, dismissed[0] + 1),
        )
        self.assertIsInstance(dlg, ft.AlertDialog)
        self.assertEqual(len(shown), 1)
        assert dlg is not None
        self.assertEqual(len(dialog_actions(dlg)), 2)
        # Invocar on_dismiss solo dispara el callback una vez
        if dlg.on_dismiss is not None:
            dlg.on_dismiss(None)
            dlg.on_dismiss(None)
        self.assertEqual(dismissed[0], 1)

    def test_build_dialog_in_english(self) -> None:
        set_language("en")
        rel = get_whats_new(APP_VERSION, lang="en")
        self.assertIsNotNone(rel)
        fake_page = SimpleNamespace(
            width=390,
            height=844,
            platform=ft.PagePlatform.ANDROID,
            update=lambda: None,
        )
        assert rel is not None
        dlg = build_whats_new_dialog(fake_page, get_whats_new_history(APP_VERSION, lang="en"))  # type: ignore[arg-type]
        self.assertIsInstance(dlg, ft.AlertDialog)


if __name__ == "__main__":
    unittest.main()
