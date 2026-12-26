"""Regresiones de la auditoría 2026-12-25 (Fase 1)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from core.models import Track
from core.playback import PlayableTrack, PlayQueue
from services import authentication, favorites_store, settings_store
from ui.theme.tokens import ACCENT, TEXT_MUTED


class _IsolatedConfigTestCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.cfg_dir = Path(self._tmp.name)
        settings_store._CACHE = None
        favorites_store._CACHE = None
        favorites_store._TRACK_VIEW = None
        patches = [
            patch.object(authentication, "CONFIG_DIR", self.cfg_dir),
            patch.object(settings_store, "CONFIG_DIR", self.cfg_dir),
            patch.object(settings_store, "SETTINGS_JSON", self.cfg_dir / "settings.json"),
            patch.object(
                settings_store,
                "ensure_config_dir",
                lambda: self.cfg_dir.mkdir(parents=True, exist_ok=True),
            ),
            patch.object(favorites_store, "FAVORITES_JSON", self.cfg_dir / "favorites.json"),
            patch.object(
                favorites_store,
                "ensure_config_dir",
                lambda: self.cfg_dir.mkdir(parents=True, exist_ok=True),
            ),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, settings_store, "_CACHE", None)
        self.addCleanup(setattr, favorites_store, "_CACHE", None)
        self.addCleanup(setattr, favorites_store, "_TRACK_VIEW", None)


class TestBug01PlayerFavorites(_IsolatedConfigTestCase):
    def test_favorites_work_in_bar_queue_and_now_playing_scene(self) -> None:
        from ui.player import bar_actions, scene_actions
        from ui.player.player_bar import PlayerBar
        from ui.theme.icons import PIcons, app_icon_button

        tr = Track(
            id="sp_1",
            name="Digital Love",
            artist="Daft Punk",
            album="Discovery",
            duration="4:58",
            img_url="",
            platform="Spotify",
            isrc="GBDUW0000059",
        )
        item = PlayableTrack(track=tr, path="", container="m4a", codec="aac", is_stream=True)
        queue = PlayQueue()
        queue.set_tracks([item], start_index=0)

        page = MagicMock()
        page.overlay = []
        bar = SimpleNamespace(
            queue=queue,
            _page_ref=page,
            _sync_ui=MagicMock(),
            _notify_listeners=MagicMock(),
        )

        # 1) Barra: _on_favorite_click guarda, avisa con el título y _is_current_favorite devuelve True
        notices: list[str] = []
        with patch("ui.player.bar_actions.notify", side_effect=lambda _p, msg, **_kw: notices.append(msg)):
            bar_actions._on_favorite_click(bar)
        self.assertTrue(PlayerBar._is_current_favorite(bar))
        self.assertTrue(any("Digital Love" in m for m in notices), notices)
        self.assertTrue(PlayerBar.is_item_favorite(bar, item))

        # 2) Cola: toggle_favorite_for_item quita y vuelve a añadir el favorito
        bar_actions.toggle_favorite_for_item(bar, item)
        self.assertFalse(PlayerBar.is_item_favorite(bar, item))
        bar_actions.toggle_favorite_for_item(bar, item)
        self.assertTrue(PlayerBar.is_item_favorite(bar, item))

        # 3) Escena Reproduciendo: _sync_track_actions refleja el estado y _on_fav_click alterna
        fav_btn = app_icon_button(PIcons.HEART, icon_color=TEXT_MUTED)
        scene = SimpleNamespace(
            _page_ref=page,
            player_bar=bar,
            _fav_btn=fav_btn,
            _more_btn=ft.Container(),
            _edit_meta_btn=ft.Container(visible=False),
        )
        scene._sync_track_actions = lambda cur: scene_actions._sync_track_actions(scene, cur)

        scene_actions._sync_track_actions(scene, item)
        self.assertEqual(fav_btn.content.color, ACCENT)

        scene_actions._on_fav_click(scene)
        self.assertFalse(PlayerBar.is_item_favorite(bar, item))
        self.assertEqual(fav_btn.content.color, TEXT_MUTED)

        scene_actions._on_fav_click(scene)
        self.assertTrue(PlayerBar.is_item_favorite(bar, item))
        self.assertEqual(fav_btn.content.color, ACCENT)


if __name__ == "__main__":
    unittest.main()
