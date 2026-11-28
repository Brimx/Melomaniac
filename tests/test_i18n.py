"""Tests unitarios para core/i18n.py, catálogos ES/EN, settings_store y selector en ConfigView."""

from __future__ import annotations

import ast
import json
import string
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import core.i18n as i18n
import services.settings_store as settings_store
from ui.views.config_view import ConfigView

_REPO_ROOT = Path(__file__).resolve().parents[1]
_I18N_DIR = _REPO_ROOT / "resources" / "i18n"


def _extract_placeholders(template: str) -> set[str]:
    formatter = string.Formatter()
    fields: set[str] = set()
    for _literal, field_name, _format_spec, _conversion in formatter.parse(template):
        if field_name is not None:
            fields.add(field_name)
    return fields


class I18nCoreTests(unittest.TestCase):
    """Verifica resolución de idioma, carga perezosa, t(), tn() y fallbacks."""

    def setUp(self) -> None:
        self._orig_lang = i18n._ACTIVE_LANGUAGE
        self._orig_catalogs = dict(i18n._CATALOGS)
        i18n._CATALOGS.clear()
        i18n._ACTIVE_LANGUAGE = None

    def tearDown(self) -> None:
        i18n._CATALOGS.clear()
        i18n._CATALOGS.update(self._orig_catalogs)
        i18n._ACTIVE_LANGUAGE = self._orig_lang

    def test_supported_languages_and_pure_domain_imports(self) -> None:
        self.assertEqual(i18n.SUPPORTED_LANGUAGES, ("auto", "es", "en"))
        source = (_REPO_ROOT / "core" / "i18n.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported: list[str] = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.extend(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        for mod in imported:
            top = mod.split(".")[0]
            self.assertNotIn(top, {"flet", "ui", "services"})

    def test_auto_resolution_from_system_locale(self) -> None:
        with patch("core.i18n.locale.getlocale", return_value=("en_US", "UTF-8")):
            self.assertEqual(i18n.set_language("auto"), "en")
            self.assertEqual(i18n.get_language(), "en")

        with patch("core.i18n.locale.getlocale", return_value=("es_ES", "UTF-8")):
            self.assertEqual(i18n.set_language("auto"), "es")
            self.assertEqual(i18n.get_language(), "es")

        with patch("core.i18n.locale.getlocale", return_value=(None, None)):
            self.assertEqual(i18n.set_language("auto"), "es")

        with patch("core.i18n.locale.getlocale", side_effect=ValueError("bad locale")):
            self.assertEqual(i18n.set_language("auto"), "es")

    def test_explicit_and_invalid_language(self) -> None:
        self.assertEqual(i18n.set_language("en"), "en")
        self.assertEqual(i18n.get_language(), "en")
        self.assertEqual(i18n.set_language("es"), "es")
        self.assertEqual(i18n.get_language(), "es")
        self.assertEqual(i18n.set_language("fr"), "es")

    def test_t_translation_fallback_and_safe_formatting(self) -> None:
        i18n._CATALOGS["es"] = {
            "only.es": "Solo español",
            "greet": "Hola {name}",
        }
        i18n._CATALOGS["en"] = {
            "greet": "Hello {name}",
        }
        i18n.set_language("en")
        self.assertEqual(i18n.t("greet", name="Ana"), "Hello Ana")
        self.assertEqual(i18n.t("only.es"), "Solo español")
        self.assertEqual(i18n.t("missing.key"), "missing.key")
        # Placeholder faltante no lanza KeyError
        self.assertEqual(i18n.t("greet", other="x"), "Hello {name}")

    def test_tn_pluralization(self) -> None:
        i18n._CATALOGS["es"] = {
            "items.one": "{n} elemento ({kind})",
            "items.other": "{n} elementos ({kind})",
        }
        i18n.set_language("es")
        self.assertEqual(i18n.tn("items.one", "items.other", 1, kind="audio"), "1 elemento (audio)")
        self.assertEqual(i18n.tn("items.one", "items.other", 0, kind="audio"), "0 elementos (audio)")
        self.assertEqual(i18n.tn("items.one", "items.other", 3, kind="audio"), "3 elementos (audio)")

    def test_meipass_catalog_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            i18n_dir = Path(tmp) / "resources" / "i18n"
            i18n_dir.mkdir(parents=True)
            (i18n_dir / "en.json").write_text(
                json.dumps({"meipass.key": "Loaded from MEIPASS"}),
                encoding="utf-8",
            )
            with patch.object(sys, "_MEIPASS", tmp, create=True):
                i18n._CATALOGS.clear()
                i18n.set_language("en")
                self.assertEqual(i18n.t("meipass.key"), "Loaded from MEIPASS")


class I18nCatalogParityTests(unittest.TestCase):
    """Verifica paridad 100 % de claves, orden alfabético y placeholders entre ES y EN."""

    def test_es_and_en_catalogs_parity_and_order(self) -> None:
        es_path = _I18N_DIR / "es.json"
        en_path = _I18N_DIR / "en.json"
        self.assertTrue(es_path.is_file())
        self.assertTrue(en_path.is_file())

        es_data = json.loads(es_path.read_text(encoding="utf-8"))
        en_data = json.loads(en_path.read_text(encoding="utf-8"))
        self.assertIsInstance(es_data, dict)
        self.assertIsInstance(en_data, dict)

        es_keys = list(es_data.keys())
        en_keys = list(en_data.keys())
        self.assertEqual(es_keys, sorted(es_keys), "es.json debe estar ordenado alfabéticamente")
        self.assertEqual(en_keys, sorted(en_keys), "en.json debe estar ordenado alfabéticamente")
        self.assertEqual(set(es_keys), set(en_keys), "es.json y en.json deben tener las mismas claves")

        for key in es_keys:
            self.assertIsInstance(es_data[key], str)
            self.assertIsInstance(en_data[key], str)
            self.assertTrue(es_data[key].strip(), f"Valor vacío en es.json para {key}")
            self.assertTrue(en_data[key].strip(), f"Valor vacío en en.json para {key}")
            self.assertEqual(
                _extract_placeholders(es_data[key]),
                _extract_placeholders(en_data[key]),
                f"Placeholders distintos para {key}",
            )


class I18nSettingsAndConfigTests(unittest.TestCase):
    """Verifica persistencia de idioma en settings_store y control en ConfigView."""

    def setUp(self) -> None:
        self._orig_lang = i18n._ACTIVE_LANGUAGE
        self._tmp = tempfile.TemporaryDirectory()
        self._path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._path)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._path.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()
        i18n._ACTIVE_LANGUAGE = self._orig_lang

    def test_settings_store_language_roundtrip(self) -> None:
        self.assertEqual(settings_store.get_language(), "auto")
        settings_store.set_language("en")
        self.assertEqual(settings_store.get_language(), "en")
        settings_store.set_language("es")
        self.assertEqual(settings_store.get_language(), "es")
        settings_store.set_language("invalid")
        self.assertEqual(settings_store.get_language(), "auto")

    def test_config_view_language_selector_persists_and_notifies(self) -> None:
        page = MagicMock()
        page.width = 1280.0
        page.height = 800.0
        page.overlay = []
        page.services = []
        page.window = MagicMock()
        page.window.width = 1280.0
        page.run_task = MagicMock()

        view = ConfigView(page)
        view.select_section("apariencia", update=False)
        self.assertIsNotNone(view._language_seg)

        with patch("ui.views.config_view.notify") as mock_notify:
            view._on_language_change(SimpleNamespace(control=SimpleNamespace(value="en", selected=["en"])))
            self.assertEqual(settings_store.get_language(), "en")
            self.assertEqual(i18n.get_language(), "en")
            mock_notify.assert_called_once()
