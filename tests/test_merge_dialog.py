from __future__ import annotations

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import flet as ft

from core.i18n import t, tn
from core.models import LoadState, Track
from core.state import AppState
from ui.dialogs.merge_dialog import open_merge_dialog


def track(track_id: str) -> Track:
    return Track(track_id, track_id, "Artist", "", "", "", "Spotify")


async def click(button: ft.Control) -> None:
    await button.on_click(SimpleNamespace(control=button))


class TestMergeDialog(unittest.IsolatedAsyncioTestCase):
    async def open_dialog(self, fetch_playlist: AsyncMock):
        state = AppState(service=SimpleNamespace(fetch_playlist=fetch_playlist))
        state.tracks = [track("original")]
        state.playlist_name = "Original"
        state.load_state = LoadState.READY
        playlists = [
            SimpleNamespace(id="middle", name="Middle playlist", track_count=1),
            SimpleNamespace(id="last", name="Last playlist", track_count=1),
        ]
        host = SimpleNamespace(
            state=state, page=Mock(),
            library_state=SimpleNamespace(
                get_playlists=lambda platform: playlists if platform == "Spotify" else [],
                local_summaries=lambda: [],
            ),
            _snack=Mock(),
            _close_dlg=Mock(),
        )
        with patch("ui.dialogs.merge_dialog.show_dialog", side_effect=lambda _, dlg: setattr(dlg, "open", True)) as show:
            open_merge_dialog(host)
        dlg = show.call_args.args[1]
        source_list = next(
            control.content for control in dlg.content.content.controls
            if isinstance(control, ft.Container) and isinstance(control.content, ft.ListView)
        )
        for source in source_list.controls[1:]:
            source.value = True
            await source.on_change(SimpleNamespace(control=source))

        return host, dlg, source_list

    async def test_partial_merge_requires_explicit_confirmation(self) -> None:
        fetch = AsyncMock(side_effect=[OSError("offline"), (None, [track("last")])])
        host, dlg, sources = await self.open_dialog(fetch)
        cancel, merge, partial = dlg.actions
        self.assertTrue(cancel.visible)

        await click(merge)

        self.assertEqual([track.id for track in host.state.tracks], ["original"])
        self.assertEqual(host.state.load_state, LoadState.READY)
        self.assertTrue(all(source.value for source in sources.controls))
        self.assertTrue(partial.visible)
        self.assertEqual(partial.content.value, t("dialogs.merge.partial_btn", loaded=2, total=3))
        self.assertTrue(any(
            control.visible and "Middle playlist" in getattr(control, "value", "")
            for control in dlg.content.content.controls if isinstance(control, ft.Text)
        ))
        self.assertEqual(merge.content.controls[-1].value, t("dialogs.merge.retry_btn"))
        self.assertEqual(host._close_dlg.call_count, 0)

        await click(partial)
        await click(partial)

        self.assertEqual([track.id for track in host.state.tracks], ["original", "last"])
        host._close_dlg.assert_called_once()
        host._snack.assert_called_once_with(tn(
            "dialogs.merge.done_dedup.one", "dialogs.merge.done_dedup.other", 2, total=2
        ))

    async def test_retry_loads_only_unavailable_sources_and_preserves_order(self) -> None:
        fetch = AsyncMock(side_effect=[
            OSError("offline"), (None, [track("last")]), (None, [track("middle")])
        ])
        host, dlg, _ = await self.open_dialog(fetch)

        await click(dlg.actions[1])
        await click(dlg.actions[1])

        self.assertEqual([call.args[1] for call in fetch.await_args_list], ["middle", "last", "middle"])
        self.assertEqual([track.id for track in host.state.tracks], ["original", "middle", "last"])
        host._close_dlg.assert_called_once()

    async def test_one_available_source_cannot_be_merged(self) -> None:
        fetch = AsyncMock(side_effect=[OSError("offline"), (None, [])])
        host, dlg, _ = await self.open_dialog(fetch)

        await click(dlg.actions[1])

        self.assertFalse(dlg.actions[2].visible)
        self.assertEqual([track.id for track in host.state.tracks], ["original"])
        self.assertEqual(host._close_dlg.call_count, 0)

    async def test_second_click_while_loading_and_dismiss_are_safe(self) -> None:
        started = asyncio.Event()
        release = asyncio.Event()

        async def slow_fetch(*_args):
            started.set()
            await release.wait()
            return None, [track("middle")]

        fetch = AsyncMock(side_effect=slow_fetch)
        host, dlg, _ = await self.open_dialog(fetch)
        pending = asyncio.create_task(click(dlg.actions[1]))
        await started.wait()
        await click(dlg.actions[1])
        await dlg.on_dismiss(None)
        release.set()
        await pending

        fetch.assert_awaited_once()
        self.assertEqual([track.id for track in host.state.tracks], ["original"])
        host._snack.assert_not_called()
