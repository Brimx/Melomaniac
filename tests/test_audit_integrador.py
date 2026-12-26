"""Pruebas de regresión de integración (i18n de áreas previamente solo en español)."""

from __future__ import annotations

import ast
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

import core.i18n as i18n
from core.models import Track
from core.state import LoadState
from ui.mobile.manage_mobile import MobileManageView
from ui.player.scene_actions import _on_more_options_click
from ui.setup.config_wizard import ConfigWizard
from ui.views.config_sections import build_accesibilidad_section

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _collect_texts(control: object) -> list[str]:
    """Recorre recursivamente un árbol Flet y recopila textos y tooltips visibles."""
    out: list[str] = []
    seen: set[int] = set()

    def _walk(obj: object) -> None:
        if obj is None or id(obj) in seen:
            return
        seen.add(id(obj))
        if isinstance(obj, (list, tuple)):
            for item in obj:
                _walk(item)
            return
        for attr in ("value", "tooltip", "label", "text", "hint_text"):
            val = getattr(obj, attr, None)
            if isinstance(val, str) and val.strip():
                out.append(val)
        for child_attr in ("content", "controls", "actions", "title", "leading", "trailing"):
            child = getattr(obj, child_attr, None)
            if child is not None:
                _walk(child)

    _walk(control)
    return out


class TestAuditIntegradorI18n(unittest.TestCase):
    """Verifica que vibración Android, Gestión móvil, asistente de sesiones y Reproduciendo se traduzcan a inglés."""

    def setUp(self) -> None:
        self._orig_lang = i18n._ACTIVE_LANGUAGE
        i18n.set_language("en")

    def tearDown(self) -> None:
        i18n._ACTIVE_LANGUAGE = self._orig_lang

    def test_android_haptics_config_is_localized_in_english(self) -> None:
        view = MagicMock()
        view._page_ref = SimpleNamespace(platform=ft.PagePlatform.ANDROID)
        with patch("ui.mobile.is_android", return_value=True):
            section = build_accesibilidad_section(view)
        texts = _collect_texts(section)
        self.assertIn("Haptic feedback", texts)
        self.assertTrue(any("Subtle vibration" in s for s in texts))
        self.assertNotIn("Respuesta háptica", texts)
        self.assertFalse(any("Vibración sutil" in s for s in texts))

    def test_mobile_manage_view_is_localized_in_english(self) -> None:
        page = MagicMock()
        page.width = 400.0
        page.height = 800.0
        page.overlay = []
        state = SimpleNamespace(
            source="Spotify",
            destination="YouTube Music",
            tracks=[],
            playlist_meta=None,
            load_state=LoadState.IDLE,
            selected_indices=set(),
            segments={},
            active_segment_keys=set(),
        )
        ui = SimpleNamespace(
            page=page,
            state=state,
            _content=ft.Container(),
            _id_field=SimpleNamespace(value=""),
            _dst_dd=SimpleNamespace(value="YouTube Music"),
            library_state=None,
        )
        mm = MobileManageView(ui)
        mm.sync_from_state()
        self.assertEqual(mm._summary_sub.value, "Tap to load a playlist or choose destination")
        self.assertNotIn("Toca para cargar", mm._summary_sub.value)

        mm.open_source_dest_sheet()
        self.assertIsNotNone(mm._sheet)
        sheet_texts = _collect_texts(mm._sheet)
        self.assertIn("Source and destination", sheet_texts)
        self.assertNotIn("Fuente y destino", sheet_texts)

    def test_session_wizard_android_body_is_localized_in_english(self) -> None:
        page = MagicMock()
        page.width = 400.0
        page.height = 800.0
        page.overlay = []
        wizard = ConfigWizard(page=page, auth_manager=MagicMock())
        wizard._results_by_platform = {
            "YouTube Music": SimpleNamespace(ok=True, error=""),
            "Spotify": SimpleNamespace(ok=False, error=""),
            "Apple Music": SimpleNamespace(ok=False, error=""),
        }
        body = wizard._build_android_body()
        texts = _collect_texts(body)
        self.assertIn("Connected", texts)
        self.assertIn("No session", texts)
        self.assertIn("Connect", texts)
        self.assertIn("Export", texts)
        self.assertIn("Import", texts)
        for forbidden in ("Conectada", "Guardada (sin verificar)", "Sin sesión", "Conectar", "Exportar", "Importar"):
            self.assertNotIn(forbidden, texts)

    def test_now_playing_more_options_and_tooltips_are_localized_in_english(self) -> None:
        page = MagicMock()
        page.width = 400.0
        page.height = 800.0
        page.overlay = []
        tr = Track(
            id="local-1",
            name="Test Song",
            artist="Test Artist",
            album="Test Album",
            duration="3:00",
            img_url="",
            platform="Local",
            source_path="/tmp/test.mp3",
        )
        player_bar = SimpleNamespace(
            queue=SimpleNamespace(current=SimpleNamespace(track=tr, path=tr.source_path, is_stream=False)),
            _source_playlist=None,
            _on_open_playlist=None,
            _on_view_artist=None,
            _on_view_album=None,
            _on_add_to_playlist=None,
            _app_state=None,
            open_audio_effects_dialog=MagicMock(),
            start_radio=MagicMock(),
            _effective_autoplay=lambda: False,
            toggle_autoplay=MagicMock(),
        )
        scene = SimpleNamespace(
            _page_ref=page,
            _active_track=tr,
            player_bar=player_bar,
            _on_fav_click=MagicMock(),
            _on_edit_meta_click=MagicMock(),
            _show_similar_tracks=MagicMock(),
            close=MagicMock(),
        )
        with patch("ui.player.scene_actions.os.path.isfile", return_value=True):
            _on_more_options_click(scene)
        self.assertTrue(page.overlay)
        texts = _collect_texts(page.overlay[-1])
        self.assertIn("Add or remove from Favorites", texts)
        self.assertIn("Edit metadata", texts)
        self.assertIn("Audio & effects (EQ)", texts)
        self.assertNotIn("Añadir o quitar de Favoritos", texts)
        self.assertNotIn("Editar metadatos", texts)

        # Verify tooltips in now_playing_scene.py do not hardcode Spanish strings
        src = (_REPO_ROOT / "ui" / "player" / "now_playing_scene.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        hardcoded_tooltips = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.arg == "tooltip" and isinstance(kw.value, ast.Constant) and isinstance(kw.value.value, str):
                        hardcoded_tooltips.append(kw.value.value)
        self.assertNotIn("Favorito", hardcoded_tooltips)
        self.assertNotIn("Audio y efectos (EQ)", hardcoded_tooltips)

    def test_i18n_catalogs_have_parity_for_integrador_keys(self) -> None:
        es = json.loads((_REPO_ROOT / "resources/i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((_REPO_ROOT / "resources/i18n/en.json").read_text(encoding="utf-8"))
        self.assertEqual(set(es.keys()), set(en.keys()))
        for key in (
            "config.accessibility.motion.haptic_label",
            "config.accessibility.motion.haptic_desc",
            "manage.mobile.source_dest_title",
            "manage.mobile.tap_to_load_hint",
            "player.scene.menu.toggle_favorite",
            "player.scene.tooltip.favorite",
            "setup.wizard.mobile.connect",
            "setup.wizard.mobile.connected",
            "setup.wizard.mobile.no_session",
            "setup.wizard.mobile.saved_unverified",
            "setup.wizard.session_code.export",
            "setup.wizard.session_code.export_failed",
            "setup.wizard.session_code.import",
            "setup.wizard.session_code.imported",
            "setup.wizard.session_code.invalid_code",
        ):
            self.assertIn(key, es)
            self.assertIn(key, en)


if __name__ == "__main__":
    unittest.main()
