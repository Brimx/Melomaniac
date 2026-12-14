"""Cobertura del destino elegido mientras se sincroniza Biblioteca."""

from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from core.library_models import PlaylistSummary
from core.models import Track
from ui.dialogs import add_to_playlist_dialog as dialog


class TestAddToPlaylistDialog(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        platform = "Apple Music"
        self.playlists = [
            PlaylistSummary(platform=platform, id="first", name="Primera"),
            PlaylistSummary(platform=platform, id="second", name="Segunda"),
        ]
        self.spotify_playlists = [
            PlaylistSummary(platform="Spotify", id="second", name="Otra"),
            PlaylistSummary(platform="Spotify", id="spotify", name="Spotify"),
        ]
        self.synced = asyncio.Event()
        self.tasks = []

        def schedule(coro) -> None:
            self.tasks.append(asyncio.create_task(coro))

        async def ensure_sync(_library, _platform) -> None:
            await self.synced.wait()

        self.append = AsyncMock(return_value=1)
        self.on_saved = MagicMock()
        self.refresh_library = MagicMock()
        self.notice = MagicMock()
        self.page = MagicMock()
        self.page.run_task.side_effect = lambda callback: schedule(callback())
        opened = MagicMock()
        for name, args in {
            "list_local_manifests": {"return_value": []},
            "show_dialog": {"new": opened},
            "close_dialog": {"new": MagicMock()},
            "notify": {"new": self.notice},
            "spawn_task": {"new": schedule},
            "ensure_lib_synced": {"new": ensure_sync},
            "add_tracks_to_existing_destination": {"new": self.append},
        }.items():
            patcher = patch.object(dialog, name, **args)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.track = Track("track", "Pista", "Artista", "", "", "", platform)
        dialog.show_add_to_playlist_dialog(
            self.page,
            [self.track],
            app_state=SimpleNamespace(auth_session_ok={platform: True, "Spotify": True}),
            library_state=SimpleNamespace(
                get_playlists=lambda platform: (
                    self.playlists if platform == "Apple Music" else self.spotify_playlists
                ),
                notify=self.refresh_library,
            ),
            on_saved=self.on_saved,
        )
        dlg = opened.call_args.args[1]
        content = dlg.content.content.content
        platform_tab = content.controls[1].controls[0].content.controls[-1]
        platform_tab.on_click(None)
        self.platform, self.playlist = content.controls[-1].controls
        self.submit = dlg.actions[-1]
        self.playlist.value = "second"
        self.playlist.on_select(SimpleNamespace(control=self.playlist))

    async def test_refresh_keeps_destination_used_by_submit(self) -> None:
        self.synced.set()
        await self.tasks[0]
        await self.submit.on_click(None)
        await self.tasks[-1]

        self.assertEqual(self.playlist.value, "second")
        self.assertEqual(
            self.append.await_args.args[1:], ("Apple Music", "second", "Segunda", [self.track])
        )
        self.on_saved.assert_called_once()
        self.refresh_library.assert_called_once()

    async def test_removed_destination_requires_new_selection(self) -> None:
        self.playlists.pop()
        self.synced.set()
        await self.tasks[0]
        await self.submit.on_click(None)
        await self.tasks[-1]

        self.assertFalse(self.playlist.value)
        self.append.assert_not_awaited()
        self.assertEqual(self.notice.call_args.kwargs["kind"], "error")


    async def test_late_refresh_does_not_replace_new_platform_choice(self) -> None:
        self.platform.value = "Spotify"
        self.platform.on_select(SimpleNamespace(control=self.platform))
        self.playlist.value = "spotify"
        self.playlist.on_select(SimpleNamespace(control=self.playlist))

        self.synced.set()
        await asyncio.gather(*self.tasks)
        await self.submit.on_click(None)
        await self.tasks[-1]

        self.assertEqual(self.playlist.value, "spotify")
        self.assertEqual(
            self.append.await_args.args[1:], ("Spotify", "spotify", "Spotify", [self.track])
        )


    async def test_zero_remote_writes_do_not_trigger_saved_callbacks(self) -> None:
        self.append.return_value = 0
        self.synced.set()
        await self.tasks[0]
        await self.submit.on_click(None)
        await self.tasks[-1]

        self.append.assert_awaited_once()
        self.on_saved.assert_not_called()
        self.refresh_library.assert_not_called()

    async def test_remote_exception_does_not_trigger_saved_callbacks(self) -> None:
        self.append.side_effect = RuntimeError("fallo de sesión")
        self.synced.set()
        await self.tasks[0]
        await self.submit.on_click(None)
        with self.assertRaisesRegex(RuntimeError, "fallo de sesión"):
            await self.tasks[-1]

        self.on_saved.assert_not_called()
        self.refresh_library.assert_not_called()


class TestCreatePlaylistDialog(unittest.IsolatedAsyncioTestCase):
    async def test_cover_error_after_creation_does_not_enable_another_post(self):
        from ui.dialogs import create_playlist_dialog as create

        page = MagicMock(width=1280, height=720)
        tasks = []
        page.run_task.side_effect = lambda callback: tasks.append(callback)
        service = SimpleNamespace(create_playlist=AsyncMock(return_value=(True, "pid", 0, [])))
        picker = SimpleNamespace(pick_files=AsyncMock(return_value=[SimpleNamespace(path="image.png")]))
        created = MagicMock()
        with (
            patch.object(create, "show_dialog"),
            patch.object(create, "close_dialog") as close,
            patch.object(create, "notify") as notice,
            patch.object(create.settings_store, "save_playlist_cover_from_file", side_effect=OSError()),
        ):
            dlg = create.show_create_playlist_dialog(
                page, service=service, library_state=None, default_platform="Spotify",
                on_created=created, picker=picker,
            )
            body = dlg.content.content
            body.controls[3].value = "Jazz"
            pick = body.controls[0].controls[1].controls[0].controls[0]
            pick.on_click(None)
            await tasks.pop()()
            cancel, submit = dlg.actions
            submit.on_click(None)
            self.assertTrue(cancel.disabled)
            dlg._on_request_close()
            close.assert_not_called()
            await tasks.pop()()
            submit.on_click(None)
            self.assertFalse(tasks)
            service.create_playlist.assert_awaited_once()
            created.assert_called_once_with("Spotify", "pid")
            close.assert_called_once()
            self.assertEqual(notice.call_args.kwargs["kind"], "warn")
