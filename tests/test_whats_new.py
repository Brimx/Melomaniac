"""Tests unitarios para el catálogo y diálogo «Novedades / What's New»."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import unittest

import flet as ft

from core.config import APP_VERSION
from core.i18n import set_language
from core.whats_new import (
    VALID_WHATS_NEW_KINDS,
    clear_whats_new_cache,
    get_whats_new,
    should_show_whats_new,
)
from ui.dialogs.whats_new_dialog import build_whats_new_dialog, open_whats_new_dialog
from ui.theme.icons import PIcons

_WHATS_NEW_DIR = Path(__file__).resolve().parent.parent / "resources" / "whats_new"


class TestWhatsNewCatalog(unittest.TestCase):
    def setUp(self) -> None:
        clear_whats_new_cache()
        set_language("es")

    def tearDown(self) -> None:
        clear_whats_new_cache()
        set_language("es")

    def test_catalogs_cover_app_version_with_valid_schema(self) -> None:
        for lang in ("es", "en"):
            path = _WHATS_NEW_DIR / f"{lang}.json"
            self.assertTrue(path.exists(), f"Falta {path}")
            raw = json.loads(path.read_text(encoding="utf-8"))
            self.assertIn(APP_VERSION, raw, f"{lang}.json no documenta {APP_VERSION}")
            entry = raw[APP_VERSION]
            self.assertTrue(str(entry.get("headline", "")).strip())
            items = entry.get("items")
            self.assertIsInstance(items, list)
            self.assertGreaterEqual(len(items), 1)
            for item in items:
                self.assertIn(item.get("kind"), VALID_WHATS_NEW_KINDS)
                self.assertTrue(str(item.get("title", "")).strip())
                self.assertTrue(str(item.get("body", "")).strip())
                icon_name = str(item.get("icon", "")).strip().upper()
                self.assertIsInstance(
                    getattr(PIcons, icon_name, None),
                    str,
                    f"Icono inválido {icon_name!r} en {lang}.json",
                )

    def test_parity_of_versions_and_item_counts_between_es_and_en(self) -> None:
        es = json.loads((_WHATS_NEW_DIR / "es.json").read_text(encoding="utf-8"))
        en = json.loads((_WHATS_NEW_DIR / "en.json").read_text(encoding="utf-8"))
        self.assertEqual(set(es.keys()), set(en.keys()))
        for version in es:
            self.assertEqual(
                len(es[version]["items"]),
                len(en[version]["items"]),
                f"Cantidad distinta de ítems en versión {version}",
            )

    def test_unknown_locale_falls_back_to_english(self) -> None:
        pt_rel = get_whats_new(APP_VERSION, lang="pt")
        en_rel = get_whats_new(APP_VERSION, lang="en")
        self.assertIsNotNone(pt_rel)
        self.assertEqual(pt_rel, en_rel)

    def test_should_show_whats_new_rules(self) -> None:
        self.assertFalse(
            should_show_whats_new(APP_VERSION, "", onboarding_done=False)
        )
        self.assertFalse(
            should_show_whats_new(APP_VERSION, APP_VERSION, onboarding_done=True)
        )
        self.assertTrue(
            should_show_whats_new(APP_VERSION, "5.8.1", onboarding_done=True)
        )
        self.assertTrue(
            should_show_whats_new(APP_VERSION, "", onboarding_done=True)
        )
        self.assertFalse(
            should_show_whats_new("99.99.99", "5.8.1", onboarding_done=True)
        )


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
        self.assertEqual(len(dlg.actions), 2)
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
        dlg = build_whats_new_dialog(fake_page, rel)  # type: ignore[arg-type]
        self.assertIsInstance(dlg, ft.AlertDialog)


if __name__ == "__main__":
    unittest.main()
