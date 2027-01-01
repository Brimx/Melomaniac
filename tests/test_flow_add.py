"""Reemplazo inmediato en Flow al guardar con el diálogo real de playlists."""
from __future__ import annotations

import asyncio
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from core.library_models import PlaylistSummary
from core.models import Track
from core.state import AppState
from engine import local_manifests
from services.flow import FlowService
from ui.dialogs import add_to_playlist_dialog as dialog
from ui.shell.ui_track_list import _on_row_add_to_playlist
from ui.views.flow_view import FlowView


def track(i, name, artist, album):
    return Track(i, name, artist, album, "", "", "YouTube Music", genre="synthwave")


class FlowAddTest(IsolatedAsyncioTestCase):
    def setUp(self):
        folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(local_manifests, "LOCAL_PLAYLISTS_DIR", folder / "playlists"))
        self.flow = FlowService(folder / "feedback.json")
        favorite = track("fav", "Referencia", "Artista", "Álbum")
        self.songs = [track(f"s{i}", f"Canción {i}", f"Banda {i}", f"Disco {i}") for i in range(30)]
        self.tasks = []
        self.page = MagicMock()
        self.page.width = 1200
        self.page.run_task.side_effect = lambda fn, *args: self.tasks.append(asyncio.create_task(fn(*args)))
        self.state = AppState(service=None)
        self.state.insights = SimpleNamespace(
            flow=self.flow, catalog=lambda: self.flow.catalog(self.songs, favorites=[favorite]),
        )
        self.state.auth_session_ok = {"YouTube Music": True}
        library = SimpleNamespace(
            get_playlists=lambda _: [PlaylistSummary(platform="YouTube Music", id="remota", name="Remota")],
            notify=Mock(),
        )
        ui = SimpleNamespace(page=self.page, state=self.state, library_state=library)
        for name in ("get_flow_mix", "get_reduce_motion"):
            self.enterContext(patch(f"ui.views.flow_view.settings_store.{name}",
                                    return_value="balanced" if name == "get_flow_mix" else False))
        self.view = FlowView(
            self.page, self.state, player_bar=Mock(), on_artist=Mock(), on_album=Mock(),
            on_listening=Mock(), on_statistics=Mock(), on_add=partial(_on_row_add_to_playlist, ui),
        )
        self.opened = MagicMock()
        for name, new in (("show_dialog", self.opened), ("close_dialog", MagicMock()), ("notify", MagicMock()),
                          ("ensure_lib_synced", AsyncMock()),
                          ("spawn_task", lambda coro: self.tasks.append(asyncio.create_task(coro)))):
            self.enterContext(patch.object(dialog, name, new))
        self.enterContext(patch("ui.dialogs.transfer_helpers.notify"))

    async def drain(self):
        while self.tasks:
            await self.tasks.pop()

    async def load(self):
        self.view.refresh()
        await self.drain()

    def shown(self):
        return [item.track for item in self.view._result.songs]

    def open_dialog(self):
        actions = self.view._switcher.content.content.controls[1].controls[-1].controls
        actions[0].on_click(None)
        return self.opened.call_args.args[1]

    async def add_remote(self, *, result=1):
        self.state.service = SimpleNamespace(
            add_tracks_to_playlist=AsyncMock(return_value=result),
            read_playlist_ids=AsyncMock(return_value=[]),
        )
        dlg = self.open_dialog()
        content = dlg.content.content.content
        content.controls[1].controls[0].content.controls[-1].on_click(None)
        await dlg.actions[-1].on_click(None)

    def assert_replaced(self, before, position):
        after = self.shown()
        self.assertNotEqual(after[position], before[position])
        self.assertNotIn(after[position], before)
        self.assertEqual(after[:position] + after[position + 1:], before[:position] + before[position + 1:])

    async def test_local_and_remote_saves_replace_only_that_slot_without_reloading(self):
        local_manifests.save_local_manifest(platform="Local", name="Mía", tracks=[])
        await self.load()
        for position, remote in ((0, False), (3, True)):
            self.view._select(position)
            before = self.shown()
            if remote:
                await self.add_remote()
            else:
                await self.open_dialog().actions[-1].on_click(None)
            await self.drain()
            self.assert_replaced(before, position)
            self.assertEqual(self.view._selected, position)
        self.assertEqual(self.state.service.add_tracks_to_playlist.await_count, 1)
        # La playlist remota sigue sin caché local: lo recuerda la sesión.
        gone = before[3]
        self.view._rotate_radio()
        await self.drain()
        self.assertNotIn(gone, self.shown())

    async def test_selection_follows_the_card_the_user_moved_to(self):
        await self.load()
        before = self.shown()
        await self.add_remote()
        self.view._select(5)
        await self.drain()
        self.assert_replaced(before, 0)
        self.assertIs(self.view._current().track, before[5])

    async def test_cancelled_or_failed_add_changes_nothing(self):
        await self.load()
        before = self.shown()
        self.open_dialog().actions[0].on_click(None)
        await self.add_remote(result=0)
        await self.drain()
        await self.add_remote()
        self.state.service.add_tracks_to_playlist.side_effect = RuntimeError("sin sesión")
        await self.drain()
        self.assertEqual(self.shown(), before)
        self.assertEqual(self.flow._saved, [])

    async def test_hidden_view_applies_the_replacement_on_return(self):
        await self.load()
        before = self.shown()
        await self.add_remote()
        self.view.visible = False
        runs = self.page.run_task.call_count
        with patch.object(self.view, "_apply_loaded_state") as paint:
            await self.drain()
        paint.assert_not_called()
        self.assertEqual(self.page.run_task.call_count, runs)
        self.view.visible = True
        await self.load()
        self.assert_replaced(before, 0)

    async def test_without_on_add_the_player_dialog_is_used(self):
        self.view._on_add = None
        await self.load()
        self.view._add_to_playlist(self.songs[0])
        self.view._player.open_add_to_playlist.assert_called_once_with(self.songs[0])
