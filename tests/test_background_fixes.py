"""Identidad de Apple Music, salidas de audio, Escape y arranque del residente."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import flet as ft

from core.playlist_sync import PlaylistRef, SyncBlocked
from core.sync_adapters import MusicSyncAdapter
from services import desktop_integration
from services.mpv_audio_backend import _native_outputs
from services.platforms.apple import AppleAuthError, AppleClient


def reply(playlist_id="p.mine", **attrs):
    payload = {"data": [{"id": playlist_id, "attributes": {"canEdit": True, "hasCollaboration": False, **attrs}}]}
    return SimpleNamespace(status_code=200, json=lambda: payload, raise_for_status=lambda: None)


class AppleOwnershipTests(unittest.IsolatedAsyncioTestCase):
    def client(self, response):
        client = AppleClient()
        client._am_headers = {"media-user-token": "t"}
        client._am_request = Mock(side_effect=response if isinstance(response, Exception) else None,
                                  return_value=response)
        return client

    def test_own_playlist_is_checked_once_per_session(self):
        client = self.client(reply())
        self.assertTrue(client.owns_library_playlist("p.mine"))
        self.assertTrue(client.owns_library_playlist("p.mine"))
        client._am_request.assert_called_once()
        client.library_session = object()
        self.assertTrue(client.owns_library_playlist("p.mine"))
        self.assertEqual(client._am_request.call_count, 2)

    def test_foreign_shared_or_catalog_playlists_are_rejected(self):
        for response in (reply(canEdit=False), reply(hasCollaboration=True), reply("p.other"),
                         SimpleNamespace(status_code=404), AppleAuthError(401, "x")):
            self.assertFalse(self.client(response).owns_library_playlist("p.mine"))
        client = self.client(reply("pl.x"))
        self.assertFalse(client.owns_library_playlist("pl.x"))
        client._am_request.assert_not_called()

    async def test_rotated_token_passes_only_for_owned_apple_playlist(self):
        api = SimpleNamespace(owns_library_playlist=AsyncMock(return_value=True))
        adapter = MusicSyncAdapter(api, AsyncMock(return_value="new"))
        await adapter.verify_account(PlaylistRef("Apple Music", "p.mine", "old"))
        with self.assertRaises(SyncBlocked):
            await adapter.verify_account(PlaylistRef("Spotify", "x", "old"))
        api.owns_library_playlist.return_value = False
        with self.assertRaises(SyncBlocked):
            await adapter.verify_account(PlaylistRef("Apple Music", "p.mine", "old"))
        adapter.account_for = AsyncMock(return_value=None)
        api.owns_library_playlist.return_value = True
        with self.assertRaises(SyncBlocked):
            await adapter.verify_account(PlaylistRef("Apple Music", "p.mine", "old"))


class DesktopFixesTests(unittest.TestCase):
    def test_outputs_keep_one_native_driver(self):
        devices = [("pipewire", "Default"), ("pipewire/a", "A"), ("pulse/a", "A"), ("alsa/jack", "JACK")]
        self.assertEqual(_native_outputs(devices), [("pipewire/a", "A")])
        self.assertEqual(_native_outputs(devices[3:]), devices[3:])

    def test_outputs_of_one_card_keep_the_distinctive_part(self):
        card = "Core Ultra 200V Series Processors HD Audio"
        devices = [("pipewire/m", "Mono"), ("pipewire/h", f"{card} HDMI 1"), ("pipewire/s", f"{card} Speaker")]
        self.assertEqual([d for _n, d in _native_outputs(devices)], ["Mono", "HDMI 1", "Speaker"])

    def test_switch_runs_async_handlers(self):
        from ui.components.buttons import app_switch

        async def handler(_event):
            return None

        page = Mock()
        with patch("ui.components.buttons.control_page", return_value=page):
            app_switch(False, on_change=handler)._toggle()
        page.run_task.assert_called_once()
        self.assertIs(page.run_task.call_args.args[0], handler)
        self.assertTrue(page.run_task.call_args.args[1].data)

    def test_escape_closes_menu_before_scene(self):
        from ui.components.context_menu import dismiss_context_menu
        from ui.player.now_playing_scene import NowPlayingScene

        page = SimpleNamespace()
        self.assertFalse(dismiss_context_menu(page))
        menu = ft.Stack()
        menu.dismiss = lambda: setattr(page, "_active_context_menu", None)
        page._active_context_menu = menu
        scene = SimpleNamespace(_is_open=True, _page_ref=page, close=Mock())
        press = SimpleNamespace(key="Escape")
        NowPlayingScene._on_keyboard_event(scene, press)
        scene.close.assert_not_called()
        sheet = ft.BottomSheet(content=ft.Text("x"), open=True)
        page.overlay, page.update = [sheet], Mock()
        NowPlayingScene._on_keyboard_event(scene, press)
        self.assertFalse(sheet.open)
        scene.close.assert_not_called()
        NowPlayingScene._on_keyboard_event(scene, press)
        scene.close.assert_called_once()

    @unittest.skipUnless(desktop_integration.sys.platform.startswith("linux"), "XDG autostart")
    def test_background_entry_is_independent_from_window_autostart(self):
        with tempfile.TemporaryDirectory() as folder, \
                patch.dict("os.environ", {"XDG_CONFIG_HOME": folder, "HOME": folder}):
            self.assertEqual(desktop_integration.set_autostart_enabled(True, background=True)[0], True)
            path = desktop_integration.get_linux_autostart_path(background=True)
            self.assertTrue(path.is_relative_to(Path(folder)))
            self.assertIn("--background", path.read_text())
            self.assertFalse(desktop_integration.get_linux_autostart_path().exists())
            desktop_integration.set_autostart_enabled(False, background=True)
            self.assertFalse(path.exists())

    def test_theme_defaults_are_remapped_once_for_shared_methods(self):
        from ui.theme.tokens import _remap_module_function_defaults
        from ui.views import library_cards, library_view

        wrap = library_cards._wrap_card
        original = dict(wrap.__kwdefaults__)
        self.addCleanup(lambda: wrap.__kwdefaults__.update(original))
        colors = {original["badge_border"]: "#111111", "#111111": "#222222"}
        for module in (library_cards, library_view):
            _remap_module_function_defaults(module.__name__, vars(module), colors)
        self.assertEqual(wrap.__kwdefaults__["badge_border"], "#111111")
