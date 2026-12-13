from __future__ import annotations

import asyncio
import unittest
from contextlib import ExitStack
from functools import partial
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.i18n import t
from core.models import Track
from engine.local_manifests import list_local_manifests, save_local_manifest
from ui.dialogs import add_to_playlist_dialog as dialog


class TestAddToPlaylistLocal(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.open_dialog = stack.enter_context(patch.object(dialog, "show_dialog"))
        self.close_dialog = stack.enter_context(patch.object(dialog, "close_dialog"))
        self.notify = stack.enter_context(patch.object(dialog, "notify"))
        self.manifests = stack.enter_context(patch.object(dialog, "list_local_manifests"))
        self.manifests_dir = stack.enter_context(TemporaryDirectory())
        self.track = Track("song", "Track", "Artist", "", "", "", "local")
        self.on_saved = Mock()
        self.page = SimpleNamespace()

    def open_local(self, manifests=()):
        self.manifests.return_value = manifests
        dialog.show_add_to_playlist_dialog(self.page, [self.track], on_saved=self.on_saved)
        return self.open_dialog.call_args.args[1]

    def assert_error_banner(self, local_panel, key) -> None:
        banner = local_panel.controls[-1]
        self.assertTrue(banner.visible)
        self.assertEqual(banner.content.controls[1].value, t(f"dialogs.add_to_playlist.{key}"))

    async def test_create_keeps_form_on_write_failure_and_can_retry(self) -> None:
        dlg = self.open_local()
        local_panel = dlg.content.content.content.controls[2]
        name_field = local_panel.controls[1].content
        name_field.value = "Nueva lista"
        submit = dlg.actions[-1]
        loop = asyncio.get_running_loop()
        started = asyncio.Event()
        release = Event()

        def fail_write(**_kwargs) -> None:
            loop.call_soon_threadsafe(started.set)
            release.wait(timeout=3)
            raise PermissionError

        with patch.object(dialog, "save_local_manifest", side_effect=fail_write) as save:
            saving = asyncio.create_task(submit.on_click(None))
            try:
                await asyncio.wait_for(started.wait(), timeout=3)
                self.assertTrue(submit.disabled)
                await submit.on_click(None)
                self.assertEqual(save.call_count, 1)
            finally:
                release.set()
                await saving
            self.close_dialog.assert_not_called()
            self.on_saved.assert_not_called()
            self.assertEqual(name_field.value, "Nueva lista")
            self.assertFalse(submit.disabled)
            self.assert_error_banner(local_panel, "local_write_error")

            save.side_effect = partial(save_local_manifest, manifests_dir=self.manifests_dir)
            await submit.on_click(None)
            self.assertEqual(save.call_count, 2)
            self.assertEqual(save.call_args.kwargs["name"], "Nueva lista")
            self.assertEqual(save.call_args.kwargs["tracks"], [self.track])

        self.close_dialog.assert_called_once_with(self.page, dlg)
        self.on_saved.assert_called_once_with()
        saved, = list_local_manifests(manifests_dir=self.manifests_dir)
        self.assertEqual(saved.name, "Nueva lista")
        self.assertEqual([track.id for track in saved.tracks], [self.track.id])

    async def test_append_keeps_destination_on_failure_and_distinguishes_missing_or_duplicate(self) -> None:
        existing = SimpleNamespace(manifest_id="dest", name="Destino", tracks=[self.track])
        dlg = self.open_local([existing])
        local_panel = dlg.content.content.content.controls[2]
        submit = dlg.actions[-1]
        with patch.object(
            dialog, "append_tracks_to_manifest", side_effect=[OSError(), (None, 0), (existing, 0)]
        ) as append:
            for key in ("local_write_error", "local_not_found"):
                await submit.on_click(None)
                self.close_dialog.assert_not_called()
                self.on_saved.assert_not_called()
                self.assertFalse(submit.disabled)
                self.assert_error_banner(local_panel, key)

            await submit.on_click(None)
            self.assertEqual(append.call_count, 3)
            append.assert_called_with("dest", [self.track])

        self.close_dialog.assert_called_once_with(self.page, dlg)
        self.on_saved.assert_called_once_with()
        self.notify.assert_called_with(
            self.page, t("dialogs.add_to_playlist.already_in_playlist", playlist=existing.name)
        )
