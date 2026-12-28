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

import httpx

import core.i18n as i18n
import services.settings_store as settings_store
from core.state import AppState
from services.authentication import AuthFailureCode, missing_session_error, preflight_result
from services.desktop_integration import get_shortcut_status
from services.feedback_client import submit_feedback
from services.update_checker import system_package_update_hint
from services.update_flow import _download_file
from services.updater import Channel
from ui.dialogs.organize_panel import show_group_dialog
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
        env = patch.dict("core.i18n.os.environ", {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        platform = patch("core.i18n._platform_language", return_value="")
        platform.start()
        self.addCleanup(platform.stop)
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

    @unittest.skipUnless(sys.platform == "win32", "API de Windows")
    def test_windows_auto_uses_interface_language_not_region(self) -> None:
        import ctypes

        with (
            patch.dict("core.i18n.os.environ", {}, clear=True),
            patch("core.i18n.locale.getlocale", return_value=("English_United States", "1252")),
        ):
            for lang_id, expected in ((0x080A, "es"), (0x0409, "en"), (0x0809, "en")):
                with patch.object(ctypes.windll.kernel32, "GetUserDefaultUILanguage", return_value=lang_id):
                    self.assertEqual(i18n.set_language("auto"), expected)

    def test_android_auto_reads_the_system_property(self) -> None:
        with (
            patch.dict("core.i18n.os.environ", {}, clear=True),
            patch("core.i18n.sys.platform", "android"),
            patch.object(sys, "getandroidapilevel", lambda: 34, create=True),
            patch("core.i18n._command_output", side_effect=lambda _cmd, prop: {
                "persist.sys.locale": "", "ro.product.locale": "en-US"}[prop]),
        ):
            self.assertEqual(i18n.set_language("auto"), "en")

    def test_explicit_and_invalid_language(self) -> None:
        for value in ("en", "en-US", "en_US.UTF-8"):
            self.assertEqual(i18n.set_language(value), "en")
            self.assertEqual(i18n.get_language(), "en")
        self.assertEqual(i18n.set_language("es"), "es")
        self.assertEqual(i18n.get_language(), "es")
        with patch.dict("core.i18n.os.environ", {"LC_ALL": "en_GB"}, clear=True):
            self.assertEqual(i18n.set_language("fr"), "en")

    def test_auto_uses_language_list_and_lc_all_when_lang_is_c(self) -> None:
        with patch.dict("core.i18n.os.environ", {"LANG": "C", "LANGUAGE": "fr:en-GB:es"}, clear=True):
            self.assertEqual(i18n.set_language("auto"), "en")
        with patch.dict("core.i18n.os.environ", {"LANG": "C", "LC_ALL": "en_GB.UTF-8"}, clear=True):
            self.assertEqual(i18n.set_language("auto"), "en")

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

    def test_bad_format_fields_do_not_block_other_values(self) -> None:
        i18n.set_language("en")
        i18n._CATALOGS["en"] = {
            "broken_fields": "{name}: {item.attr} {data[missing]} {n:,} {absent}",
            "broken_template": "Hello {",
        }
        self.assertEqual(
            i18n.t("broken_fields", name="Ana", item=object(), data={}, n="many"),
            "Ana: {item.attr} {data[missing]} {n:,} {absent}",
        )
        self.assertEqual(i18n.t("broken_template", name="Ana"), "Hello {")

    def test_tn_pluralization(self) -> None:
        i18n._CATALOGS["es"] = {
            "items.one": "{n} elemento ({kind})",
            "items.other": "{n} elementos ({kind})",
        }
        i18n.set_language("es")
        self.assertEqual(i18n.tn("items.one", "items.other", 1, kind="audio"), "1 elemento (audio)")
        self.assertEqual(i18n.tn("items.one", "items.other", 0, kind="audio"), "0 elementos (audio)")
        self.assertEqual(i18n.tn("items.one", "items.other", 3, kind="audio"), "3 elementos (audio)")
        self.assertEqual(i18n.tn("items.one", "items.other", True, kind="audio"), "1 elemento (audio)")
        self.assertEqual(i18n.tn("items.one", "items.other", 1.0, kind="audio"), "1 elemento (audio)")

    def test_invalid_catalog_is_logged_and_falls_back_to_spanish(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "en.json"
            broken.write_text('{"invalid": 3}', encoding="utf-8")
            paths = {"en": [broken, Path(tmp) / "missing.json"], "es": [_I18N_DIR / "es.json"]}
            with patch.object(i18n, "_candidate_catalog_paths", side_effect=paths.__getitem__):
                i18n.set_language("en")
                with self.assertLogs("core.i18n", level="WARNING") as logs:
                    self.assertEqual(i18n.t("downloads.queue.cancelled"), "cancelada")
                self.assertIn(str(broken), logs.output[0])
                self.assertIn("'en' unavailable", logs.output[1])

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
            self.assertNotIn("禁", es_data[key], f"Carácter '禁' no permitido en es.json para {key}")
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
        settings_store.set_language("en_US")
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

        i18n.set_language("es")
        view = ConfigView(page)
        view.select_section("general", update=False)
        self.assertIsNotNone(view._language_seg)

        with patch("ui.views.config_preferences.notify") as mock_notify:
            view._on_language_change(SimpleNamespace(control=SimpleNamespace(value="en", selected=["en"])))
            self.assertEqual(settings_store.get_language(), "en")
            self.assertEqual(i18n.get_language(), "es")
            mock_notify.assert_called_once_with(
                page, i18n.t("config.appearance.language.restart_notice", language="English")
            )
        self.assertEqual(i18n.set_language(settings_store.get_language()), "en")


class OnboardingLanguageTests(I18nSettingsAndConfigTests):
    """El idioma se elige primero, antes de construir la app."""

    test_settings_store_language_roundtrip = None
    test_config_view_language_selector_persists_and_notifies = None

    def _view(self, phase: str):
        from ui.setup.onboarding import OnboardingView

        page = MagicMock(width=1280.0, height=800.0, overlay=[], services=[])
        page.window.width, page.window.height = 1280.0, 800.0
        closed = []
        view = OnboardingView(page, on_close=lambda: closed.append(True), bg_mode="none", phase=phase)
        view.update = lambda: None
        return view, closed

    def test_language_phase_switches_texts_live_and_keeps_onboarding_pending(self) -> None:
        import asyncio

        i18n.set_language("es")
        view, closed = self._view("language")
        self.assertEqual(view._title.value, "Elige tu idioma")
        self.assertEqual(view._counter.value.split("/")[0], "1")
        self.assertGreater(int(view._counter.value.split("/")[1]), 1)

        view._items.controls[1].on_click(None)
        self.assertEqual(view._title.value, "Choose your language")
        self.assertEqual((settings_store.get_language(), i18n.get_language()), ("en", "en"))
        self.assertTrue(all(c.opacity == 1 for c in view._items.controls))

        asyncio.run(view._close())
        self.assertEqual(closed, [True])
        self.assertFalse(settings_store.get_onboarding_done())

    def test_tour_continues_after_language_and_full_guide_includes_it(self) -> None:
        import asyncio

        tour, _closed = self._view("tour")
        full, _closed = self._view("full")
        self.assertEqual(tour._steps[0].key, "welcome")
        self.assertTrue(tour._counter.value.startswith("2/"))
        self.assertEqual(full._steps[0].key, "language")
        asyncio.run(tour._close())
        self.assertTrue(settings_store.get_onboarding_done())


class I18nIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        language = patch.object(i18n, "_ACTIVE_LANGUAGE", "en")
        language.start()
        self.addCleanup(language.stop)

    async def test_visible_service_messages_use_the_active_language(self) -> None:
        error = missing_session_error("Firefox · Default", "config/browser.json", "cookie file is locked")
        result = preflight_result("YouTube Music", False, error)
        self.assertEqual(result.code, AuthFailureCode.NO_CREDENTIALS)
        self.assertEqual(result.error, "No session in Firefox · Default · cookie file is locked")
        with patch("services.desktop_integration.get_runtime_environment", return_value=SimpleNamespace(
            os_name="other", is_windows_installer=False,
        )):
            self.assertEqual(get_shortcut_status().summary, "Launcher integration is unavailable on this platform.")
        self.assertIn("Download the .deb", system_package_update_hint(Channel.APT))
        self.assertEqual((await submit_feedback("invalid", "report")).error, "Invalid report type.")

    def test_manual_division_keeps_its_key_when_renamed(self) -> None:
        state = AppState(service=None)
        page = MagicMock()
        show_group_dialog(page, state)
        dialog = page.show_dialog.call_args.args[0]
        dialog.actions[-1].on_click(None)

        first, second = state.segments
        self.assertEqual(state.segment_name(first), "Division 1")
        self.assertEqual(state.segment_name(second), "Division 2")
        self.assertEqual(state.active_segment_keys, {first})
        self.assertNotEqual(first, "Division 1")
        self.assertEqual(state.rename_segment(first, "Favorites"), first)
        self.assertEqual(state.rename_segment(first, "Division 2"), first)
        self.assertEqual(state.segment_name(first), "Favorites")
        self.assertEqual(list(state.segments), [first, second])
        self.assertEqual(state.active_segment_keys, {first})

        state.load_local_tracks([])
        self.assertEqual(state.playlist_name, "Local Playlist")
        self.assertEqual(state.segment_name(first), first)
        state.merge_sources([])
        self.assertEqual(state.playlist_name, "Merged Playlist")

    async def test_update_download_progress_is_localized(self) -> None:
        transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"update"))
        progress = []
        with tempfile.TemporaryDirectory() as tmp:
            async with httpx.AsyncClient(transport=transport) as client:
                await _download_file(
                    client, "https://example.org/update", Path(tmp) / "update",
                    on_progress=progress.append,
                )
        self.assertEqual([step.message for step in progress], ["Downloading update…"])

    def test_all_static_i18n_keys_exist_in_es_and_en_catalogs(self) -> None:
        import ast

        root_dir = Path(__file__).resolve().parent.parent
        es = json.loads((root_dir / "resources/i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((root_dir / "resources/i18n/en.json").read_text(encoding="utf-8"))
        missing: list[str] = []
        for entry in ("app.py", "core", "engine", "services", "ui"):
            rp = root_dir / entry
            files = [rp] if rp.is_file() else sorted(rp.rglob("*.py"))
            for fp in files:
                tree = ast.parse(fp.read_text(encoding="utf-8"))
                for node in ast.walk(tree):
                    if not isinstance(node, ast.Call):
                        continue
                    fn = (
                        node.func.id
                        if isinstance(node.func, ast.Name)
                        else (node.func.attr if isinstance(node.func, ast.Attribute) else "")
                    )
                    keys: list[str] = []
                    if fn == "t" and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                        keys.append(node.args[0].value)
                    elif fn == "tn" and len(node.args) >= 2:
                        for idx in (0, 1):
                            if isinstance(node.args[idx], ast.Constant) and isinstance(node.args[idx].value, str):
                                keys.append(node.args[idx].value)
                    for k in keys:
                        if k not in es or k not in en:
                            missing.append(f"{fp.relative_to(root_dir)}:{node.lineno} -> {k}")
        self.assertEqual(missing, [], f"Claves i18n faltantes: {missing}")
