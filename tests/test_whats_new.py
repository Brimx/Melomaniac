"""Tests unitarios para el catálogo y diálogo «Novedades / What's New»."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest import mock

import flet as ft

from core.config import APP_VERSION
from core.i18n import set_language
from core.whats_new import (
    VALID_WHATS_NEW_KINDS,
    clear_whats_new_cache,
    get_whats_new,
    get_whats_new_history,
    should_show_whats_new,
)
from ui.dialogs.whats_new_dialog import build_whats_new_dialog, open_whats_new_dialog
from ui.theme.icons import PIcons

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


def _headers(dlg):
    return [n for n in _walk(dlg.content) if isinstance(n, ft.Container) and n.data]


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
        self.assertEqual([h.data for h in _headers(dlg)], ["5.11.0", "5.10.2", "5.10.0"])
        self.assertIn("v5.11.5", _texts(dlg.title))

    def test_previous_sections_build_cards_on_first_expansion(self) -> None:
        dlg = open_whats_new_dialog(
            _fake_page(), version="5.12.0", last_seen_version="5.10.2"  # type: ignore[arg-type]
        )
        assert dlg is not None
        headers = _headers(dlg)
        self.assertEqual([h.data for h in headers], ["5.11.0", "5.10.2"])
        self.assertIn("SIN VER", _texts(headers[0]))
        self.assertNotIn("SIN VER", _texts(headers[1]))
        bodies = [
            n.content.controls[1]
            for n in _walk(dlg.content)
            if isinstance(n, ft.Container)
            and isinstance(n.content, ft.Column)
            and any(c is headers[0] for c in n.content.controls)
        ]
        self.assertEqual(len(bodies), 1)
        body = bodies[0]
        self.assertFalse(body.visible)
        self.assertEqual(body.controls, [])
        headers[0].on_click(None)
        self.assertTrue(body.visible)
        built = list(body.controls)
        self.assertIn("T", _texts(body))
        headers[0].on_click(None)
        headers[0].on_click(None)
        self.assertTrue(body.visible)
        self.assertEqual(body.controls, built)


class TestWhatsNewAllEntries(unittest.TestCase):
    def test_every_entry_is_complete_and_uses_known_icons(self) -> None:
        for lang in ("es", "en"):
            raw = json.loads((_WHATS_NEW_DIR / f"{lang}.json").read_text("utf-8"))
            for version, entry in raw.items():
                for item in entry["items"]:
                    with self.subTest(lang=lang, version=version, title=item["title"]):
                        self.assertIn(item["kind"], VALID_WHATS_NEW_KINDS)
                        self.assertIsInstance(getattr(PIcons, item["icon"], None), str)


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
