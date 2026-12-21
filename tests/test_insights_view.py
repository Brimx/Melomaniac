import asyncio
import threading
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from core.activity import Activity
from core.statistics import inventory, listening_statistics
from services.listening_import import personal_export_ref
from ui.dialogs.listening_import import open_listening_import
from ui.views.insights_view import InsightsView, _PAGE_SIZE


class InsightsViewTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        settings = patch("ui.views.insights_view.settings_store.get_record_listening", return_value=False)
        self.recording = settings.start()
        self.addCleanup(settings.stop)
        self.page = Mock(width=390, platform=None, window=None)
        self.tasks = []
        self.page.run_task.side_effect = self.schedule
        self.insights = Mock()
        self.insights.activity.return_value = []
        self.insights.listening_page.return_value = []
        self.insights.library.return_value = inventory([])
        self.insights.listening.return_value = listening_statistics([])
        self.insights.listening_import_sources.return_value = []
        self.on_listening = Mock()
        self.on_statistics = Mock()

    def view(self, mode):
        return InsightsView(self.page, SimpleNamespace(insights=self.insights), mode=mode,
                            player_bar=None, on_listening=self.on_listening,
                            on_statistics=self.on_statistics)

    async def load(self, view):
        view.refresh()
        await self.drain()

    def schedule(self, fn, *args):
        task = asyncio.create_task(fn(*args))
        self.tasks.append(task)
        return task

    async def drain(self):
        while self.tasks:
            await self.tasks.pop(0)

    async def test_activity_pages_and_filters_without_querying_listens(self):
        foreground = threading.get_ident()
        row = Activity("op", "transfer", "confirmed", 10, 20, {"confirmed": 12}, "Spotify")

        def activity(*, kind, limit, offset):
            self.assertNotEqual(threading.get_ident(), foreground)
            return [row] * (_PAGE_SIZE + 1 if not offset else 1)

        self.insights.activity.side_effect = activity
        view = self.view("activity")
        self.insights.activity.assert_not_called()
        await self.load(view)
        self.insights.activity.assert_called_once_with(kind=None, limit=_PAGE_SIZE + 1, offset=0)
        rows, pagination = view._body.controls
        self.assertEqual(len(rows.controls), _PAGE_SIZE)
        self.assertTrue(pagination.controls[0].disabled)
        await pagination.controls[-1].on_click(None)
        await self.drain()
        self.insights.activity.assert_called_with(kind=None, limit=_PAGE_SIZE + 1, offset=_PAGE_SIZE)
        self.assertTrue(view._body.controls[-1].controls[-1].disabled)
        kind_filter = view.content.controls[1].controls[0]
        kind_filter.value = "download"
        await kind_filter.on_select(SimpleNamespace(control=kind_filter))
        await self.drain()
        self.insights.activity.assert_called_with(kind="download", limit=_PAGE_SIZE + 1, offset=0)
        self.insights.listening_page.assert_not_called()

    async def test_listening_is_opt_in_and_deletion_requires_confirmation(self):
        self.insights.listening_page.return_value = [SimpleNamespace(
            title="Pista de prueba", artist="Artista", album="Disco", counted=True,
            played_ms=50000, started_at_utc=datetime(2026, 12, 17, tzinfo=timezone.utc),
        )]
        view = self.view("listening")
        await self.load(view)
        self.insights.activity.assert_not_called()
        self.insights.set_recording.assert_not_called()
        await view._body.controls[0].content.controls[-1].controls[0].on_click(None)
        await self.drain()
        self.insights.set_recording.assert_called_once_with(True)
        await view._body.controls[0].content.controls[-1].controls[1].on_click(None)
        dialog = self.page.show_dialog.call_args.args[0]
        self.assertTrue(dialog.modal)
        await dialog.actions[0].on_click(None)
        self.insights.delete_local_listens.assert_not_called()
        await view._body.controls[0].content.controls[-1].controls[1].on_click(None)
        dialog = self.page.show_dialog.call_args.args[0]
        await dialog.actions[1].on_click(None)
        await self.drain()
        self.insights.delete_local_listens.assert_called_once_with(all_history=True)
        await view.content.controls[1].controls[0].on_click(None)
        self.on_statistics.assert_called_once_with()

    async def test_statistics_queries_only_the_selected_projection(self):
        view = self.view("statistics")
        await self.load(view)
        self.insights.library.assert_called_once_with()
        self.insights.listening.assert_not_called()
        links = view.content.controls[1].controls
        await links[0].on_click(None)
        self.on_listening.assert_called_once_with()
        toggle, period = links[1:3]
        self.assertFalse(period.visible)
        toggle.content.controls[-1].on_click(None)
        await self.drain()
        self.assertTrue(period.visible)
        self.insights.listening.assert_called_once_with(start=None)
        period.value = "7"
        await period.on_select(SimpleNamespace(control=period))
        await self.drain()
        start = self.insights.listening.call_args.kwargs["start"]
        self.assertIsNotNone(start.utcoffset())
        self.assertEqual((datetime.now().date() - start.date()).days, 6)
        self.insights.library.assert_called_once_with()
        self.insights.activity.assert_not_called()

    async def test_statistics_rankings_keep_original_names_and_show_units(self):
        from core.i18n import t
        from core.models import Track
        from core.statistics import Collection

        tracks = (
            Track("1", "Tema", "Arctic Monkeys", "AM", "", "", "Spotify", duration_ms=180000, genre="Rock"),
            Track("2", "Otra", "arctic monkeys", "am", "", "", "Spotify", duration_ms=170000, genre="rock"),
        )
        self.insights.library.return_value = inventory([Collection("local", "a", 2, tracks)])
        view = self.view("statistics")
        await self.load(view)
        artists = view._body.controls[-1].controls[0].content.controls
        self.assertEqual(artists[1].controls[0].value, "Arctic Monkeys")
        self.assertEqual(artists[1].controls[1].value, t("insights.rank.count_other", n=2))

    async def test_render_failure_shows_error_instead_of_staying_loading(self):
        view = self.view("statistics")
        with patch.object(InsightsView, "_library_statistics", side_effect=RuntimeError("boom")):
            await self.load(view)
        self.assertEqual(len(view._body.controls), 1)
        self.assertNotIn("ProgressBar", type(view._body.controls[0]).__name__)

    async def test_selecting_and_deleting_import_only_queries_that_source(self):
        source = "spotify_export"
        self.insights.listening_import_sources.return_value = [source]
        view = self.view("listening")
        await self.load(view)
        selector = view.content.controls[1].controls[-1]
        selector.value = source
        await selector.on_select(SimpleNamespace(control=selector))
        await self.drain()
        self.insights.listening_page.assert_called_with(source=(source, personal_export_ref(source)),
                                                           limit=_PAGE_SIZE + 1, offset=0)
        await view._body.controls[0].controls[0].on_click(None)
        dialog = self.page.show_dialog.call_args.args[0]
        self.insights.delete_listening_import.assert_not_called()
        self.insights.listening_import_sources.return_value = []
        await dialog.actions[1].on_click(None)
        await self.drain()
        self.insights.delete_listening_import.assert_called_once_with(source)
        self.insights.delete_local_listens.assert_not_called()
        self.insights.listening_page.assert_called_with(limit=_PAGE_SIZE + 1, offset=0)

    async def test_dialog_keeps_preview_out_of_storage_until_confirmed(self):
        with tempfile.TemporaryDirectory() as folder:
            file = Path(folder) / "StreamingHistory.json"
            file.write_text('[{"endTime":"2026-12-14 12:13","trackName":"Tema","artistName":"Artista"}]',
                            encoding="utf-8")
            picker = Mock(pick_files=AsyncMock(return_value=[SimpleNamespace(path=str(file))]))
            stored = SimpleNamespace(seen=1, added=1)
            save, imported = Mock(return_value=stored), Mock()
            open_listening_import(self.page, picker, save, imported)
            dialog = self.page.show_dialog.call_args.args[0]
            confirm = dialog.actions[1]
            self.assertTrue(confirm.disabled)
            await dialog.content.content.controls[2].on_click(None)
            save.assert_not_called()
            self.assertFalse(confirm.disabled)
            await confirm.on_click(None)
        preview, = save.call_args.args
        self.assertEqual(len(preview.events), 1)
        imported.assert_called_once_with("spotify_export", stored)
