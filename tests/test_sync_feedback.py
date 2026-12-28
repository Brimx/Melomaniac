"""Qué se le cuenta al usuario después de sincronizar, sin red ni cuentas."""

import asyncio
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core.activity import activity_page, notice_text, sync_notices
from core.i18n import get_language, set_language
from core.jobs import JobJournal
from core.playlist_sync import PlaylistRef, PlaylistSync, SyncLink, SyncResult, SyncStatus
from core.state import AppState
from core.sync_adapters import MusicSyncAdapter
from core.sync_store import SyncStore
from services import authentication, settings_store
from services.circuit_breaker import RateLimitError
from services.tray_runtime import TrayRuntime
from tests.test_playlist_sync import Provider, song
from ui.dialogs.sync_link import checkbox_row, open_link_dialog, set_checkbox_label
from ui.shell.nav_rail import SYNC_MODULE_IDX, build_nav_rail
from ui.views.home_view import HomeView
from ui.views.insights_view import InsightsView
from ui.views.sync_view import SyncView, announce_runs


def texts(control):
    """Todo el texto visible de un árbol de controles."""
    for attr in ("value", "text"):
        if isinstance(getattr(control, attr, None), str):
            yield getattr(control, attr)
    for attr in ("content", "title"):
        child = getattr(control, attr, None)
        if isinstance(child, ft.Control):
            yield from texts(child)
        elif isinstance(child, str):
            yield child
    for child in (*(getattr(control, "controls", None) or ()), *(getattr(control, "actions", None) or ())):
        yield from texts(child)


class Spanish(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        previous = get_language()
        set_language("es")
        self.addCleanup(set_language, previous)
        self.temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        settings_store._CACHE = None
        for p in (
            patch.object(authentication, "CONFIG_DIR", self.root),
            patch.object(settings_store, "CONFIG_DIR", self.root),
            patch.object(settings_store, "SETTINGS_JSON", self.root / "settings.json"),
            patch.object(settings_store, "ensure_config_dir", lambda: self.root.mkdir(parents=True, exist_ok=True)),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(setattr, settings_store, "_CACHE", None)


class RunSummaryTest(Spanish):
    def setUp(self):
        super().setUp()
        self.journal = JobJournal(self.root / "jobs.sqlite3")
        self.store = SyncStore(self.journal)
        self.provider = Provider()
        adapter = MusicSyncAdapter(self.provider, self.provider.account_for)
        self.runner = PlaylistSync(self.store, adapter, remote=adapter)
        self.link = self.store.add(SyncLink(
            PlaylistRef("Spotify", "source", "spotify-acct"),
            PlaylistRef("YouTube Music", "target", "ytm-acct"), include_existing=True,
        ))
        self.provider.source = [song("a"), song("new")]
        self.provider.target = [song("y-a", "YouTube Music")]

    async def test_changes_belong_to_the_run_and_counts_stay_totals(self):
        first = await self.runner.run_once(self.link.link_id)
        self.assertEqual(first.changes, {"added": 1, "present": 1})
        second = await self.runner.run_once(self.link.link_id)
        self.assertEqual(second.changes, {})
        self.assertEqual(second.counts, {"confirmed": 1, "present": 1})
        self.assertEqual(self.store.runs(limit=1)[0].changes, {})
        self.assertEqual(sync_notices([second]), [])

    async def test_new_decisions_are_notified_once_and_counted_while_enabled(self):
        self.provider.fail_match = {"new"}
        first = await self.runner.run_once(self.link.link_id)
        self.assertEqual((first.changes["review"], first.reviews), (1, 1))
        self.assertEqual(notice_text(sync_notices([first])), "«source»: 1 por revisar")
        second = await self.runner.run_once(self.link.link_id)
        self.assertEqual((sync_notices([second]), second.reviews), ([], 1))
        self.assertEqual(self.store.review_counts(enabled_only=True), {self.link.link_id: 1})
        self.store.set_enabled(self.link.link_id, False)
        self.assertEqual(self.store.review_counts(enabled_only=True), {})

    async def test_access_problem_is_announced_once_until_the_link_works_again(self):
        async def run():
            return await self.runner.run_once(self.link.link_id)

        self.provider.accounts["Spotify"] = "otra"
        self.assertTrue((await run()).alert)
        self.assertFalse((await run()).alert)
        self.provider.accounts["Spotify"] = "spotify-acct"
        with patch.object(self.provider, "fetch_playlist", side_effect=RateLimitError("Spotify", 60)):
            limited = await run()
        self.assertEqual((limited.reason, limited.alert, sync_notices([limited])), ("rate_limited", False, []))
        self.provider.accounts["Spotify"] = "otra"
        self.assertFalse((await run()).alert)  # Un aplazamiento no cuenta como recuperación.
        self.provider.accounts["Spotify"] = "spotify-acct"
        self.assertIs((await run()).status, SyncStatus.COMPLETE)
        self.provider.accounts["Spotify"] = "otra"
        self.assertTrue((await run()).alert)

    async def test_previous_version_can_keep_using_the_database(self):
        await self.runner.run_once(self.link.link_id)
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            # Sentencias y decodificación tal como las tiene la versión anterior.
            db.execute("INSERT INTO sync_runs VALUES (?, ?, ?, ?, ?, ?, ?)",
                       ("previous", self.link.link_id, 1, 2, "complete", "", "{}"))
            payload = json.loads(db.execute("SELECT payload FROM sync_links").fetchone()[0])
        self.assertEqual(set(payload), {
            "source", "target", "include_existing", "interval_seconds", "link_id", "enabled",
            "version", "last_checked", "last_success", "next_due", "while_open", "mirror_deletions",
        })
        self.assertEqual([run.changes is None for run in self.store.runs()], [False, True])

    async def test_database_of_the_previous_version_is_readable(self):
        with closing(sqlite3.connect(self.journal.path)) as db, db:
            db.execute("DROP TABLE sync_run_changes")
            db.execute("DROP TABLE sync_names")
            db.execute("INSERT INTO sync_runs VALUES ('old', ?, 1, 2, 'complete', '', '{}')", (self.link.link_id,))
        run = self.store.runs()[0]
        self.assertEqual((run.run_id, run.changes, run.name), ("old", None, "Spotify"))

    async def test_activity_names_the_link_and_shows_the_run(self):
        await self.runner.run_once(self.link.link_id)
        self.store.save_names(self.link.link_id, "Rock", "Copia")
        self.store.save_names(self.link.link_id, "", "")  # Una lectura fallida no borra nombres.
        rows = activity_page(self.journal, self.root / "none.jsonl", runs=self.store.runs(), kind="sync")
        self.assertEqual((rows[0].destination, rows[0].counts), ("Rock → Copia", {"added": 1, "present": 1}))
        shown = list(texts(InsightsView._activity_row(rows[0])))
        self.assertTrue(any(text.startswith("Al día · Rock → Copia") for text in shown), shown)
        self.assertIn("1 añadida · 1 ya estaba", shown)


class NoticeTest(Spanish):
    def run_result(self, link_id, name, alert=False, **changes):
        return SyncResult(SyncStatus.COMPLETE, link_id, {}, changes=changes, name=name, alert=alert)

    def test_silence_single_line_and_aggregation(self):
        ui = SimpleNamespace(page=object(), _panel_sync=MagicMock(visible=False), _select_module=MagicMock())
        with patch("ui.views.sync_view.notify") as notify:
            announce_runs(ui, [self.run_result("a", "Rock", present=2)])
            notify.assert_not_called()
            announce_runs(ui, [self.run_result("a", "Rock", added=3, review=2)])
            self.assertEqual(notify.call_args.args[1], "«Rock»: 3 añadidas · 2 por revisar")
            self.assertEqual(notify.call_args.kwargs["action"], "Ver")
            notify.call_args.kwargs["on_action"]()
            ui._select_module.assert_called_once_with(SYNC_MODULE_IDX)
            ui._panel_sync.open_details.assert_called_once_with("a")
            announce_runs(ui, [self.run_result("a", "Rock", added=3), self.run_result("b", "Pop", alert=True)])
            self.assertEqual(notify.call_args.args[1],
                             "2 sincronizaciones: 3 añadidas · 1 con problema de acceso")
            self.assertEqual(notify.call_count, 2)

    def test_tray_notifies_remote_links_and_leaves_downloads_to_their_notice(self):
        sent = MagicMock()
        tray = TrayRuntime(self.root, ["melomaniac"], notify=sent)
        tray._notify_links([{"name": "Carpeta", "remote": False, "changes": {"added": 2}},
                            {"downloaded": 2}])
        sent.assert_not_called()
        tray._notify_links([{"name": "Rock", "remote": True, "changes": {"added": 1, "review": 2}}])
        sent.assert_called_once_with("config.tray.notice", text="«Rock»: 1 añadida · 2 por revisar")


class ViewTest(Spanish):
    def setUp(self):
        super().setUp()
        self.link = SyncLink(PlaylistRef("Spotify", "source", "a"), PlaylistRef("YouTube Music", "dest", "b"))
        self.runner = SimpleNamespace(store=MagicMock(), run_once=AsyncMock())
        self.page = SimpleNamespace(services=[], run_task=MagicMock(), width=390)
        with patch("ui.views.sync_view.is_compact", return_value=True):
            self.view = SyncView(self.page, SimpleNamespace(playlist_sync=self.runner),
                                 library_state=MagicMock(), on_activity=MagicMock(), on_downloads=MagicMock())

    def result(self, counts=None, status=SyncStatus.COMPLETE, **kwargs):
        return SyncResult(status, self.link.link_id, counts or {}, **kwargs)

    def test_card_says_what_happened_and_offers_the_review(self):
        self.view._latest = {self.link.link_id: self.result(changes={"added": 3}, finished_at=1.0)}
        self.view._reviews = {self.link.link_id: 2}
        shown = list(texts(self.view._card(self.link)))
        self.assertIn("2 POR REVISAR", shown)
        self.assertIn("Revisar 2 canciones", shown)
        self.assertTrue(any("3 añadidas" in text for text in shown), shown)
        self.view._reviews = {}
        self.view._latest = {self.link.link_id: self.result(changes={}, finished_at=1.0)}
        shown = list(texts(self.view._card(self.link)))
        self.assertIn("AL DÍA", shown)
        self.assertTrue(any("Sin cambios" in text for text in shown), shown)

    def test_manual_run_with_nothing_new_is_a_toast(self):
        with patch("ui.views.sync_view.notify") as notify, patch("ui.views.sync_view.show_dialog") as show:
            self.view._show_result(self.result({"confirmed": 40}, changes={}), False, self.link)
        self.assertEqual(notify.call_args.args[1], "Todo al día")
        show.assert_not_called()

    def test_manual_run_lists_only_what_matters_and_offers_review(self):
        result = self.result({"confirmed": 9, "retry": 1}, SyncStatus.REVIEW, changes={"added": 3}, reviews=2)
        with patch("ui.views.sync_view.show_dialog") as show, patch("ui.views.sync_view.close_dialog"):
            self.view._show_result(result, False, self.link)
            dialog = show.call_args.args[1]
            shown = list(texts(dialog.content))
            self.assertIn("Resultado de la sincronización", texts(dialog.title))
            self.assertNotIn("2 por revisar", shown)
            self.assertEqual([text for text in shown if " · " in text],
                             ["Añadidas · 3", "Por revisar · 2", "Pendientes (se reintentan solas) · 1"])
            self.assertEqual(len(dialog.actions), 2)
            dialog.actions[-1].on_click(None)
        self.assertEqual(self.page.run_task.call_args.args, (self.view._details, self.link, 0, None, True))

    def test_simulation_says_nothing_changed(self):
        with patch("ui.views.sync_view.show_dialog") as show:
            self.view._show_result(self.result({"pending": 5}), True, self.link)
        shown = list(texts(show.call_args.args[1].content))
        self.assertIn("Simulación: no se ha cambiado nada. Las coincidencias se comprueban al aplicar.", shown)
        self.assertIn("Se añadirían 5", shown)

        def item(state):
            return SimpleNamespace(state=state, track=song(state))

        preview = (item("present"), item("review"), item("pending"))
        with patch("ui.views.sync_view.show_dialog") as show:
            self.view._show_result(self.result({"pending": 1, "review": 1, "present": 1}, preview=preview),
                                   True, self.link)
        self.assertIn("Simulación", texts(show.call_args.args[1].title))
        listed = [text for text in texts(show.call_args.args[1].content) if text.startswith("Pista ")]
        self.assertEqual(listed, ["Pista pending · Se añadiría", "Pista review · Por revisar",
                                  "Pista present · Ya estaba"])

    async def test_link_dialog_reports_a_load_failure(self):
        with patch("ui.dialogs.sync_link._download_settings", side_effect=OSError), \
             patch("ui.dialogs.sync_link.notify", autospec=True) as notify:
            await open_link_dialog(self.page, self.runner, MagicMock(), MagicMock())
        self.assertEqual(notify.call_args.kwargs, {"kind": "error"})

    async def test_details_separate_decisions_progress_and_unconfirmed(self):
        def item(state, reason=""):
            return SimpleNamespace(state=state, reason=reason, track=song(state))

        self.runner.store.get.return_value = self.link
        self.runner.store.runs.return_value = []
        self.runner.store.names.return_value = {self.link.link_id: ("Rock", "Copia")}
        self.runner.store.items.return_value = [
            item("retry"), item("uncertain", "unconfirmed"), item("review", "match_required"), item("baseline"),
            item("confirmed"), item("present"),
        ]
        with patch("ui.views.sync_view.show_dialog") as show:
            await self.view._details(self.link)
            shown = list(texts(show.call_args.args[1].content))
            order = [shown.index(text) for text in (
                "Rock · Spotify", "Por revisar · 1", "Sin confirmar · 1", "En curso · 1", "Totales del vínculo",
                "PAUSAR",
            ) if text in shown]
            self.assertEqual((len(order) >= 5, order), (True, sorted(order)))
            self.assertIn("Añadidas · 1", shown)
            self.assertIn("Ya estaban · 1", shown)
            self.assertFalse(any(text.startswith("Última ejecución completa") for text in shown))
            self.assertIn("No encontramos una coincidencia segura: elige la grabación.", shown)
            self.assertIn("Volver a comprobar", shown)
            self.assertIn("Ya estaban en el origen al crear el vínculo y no se comprueban · 1", shown)
            await self.view._details(self.link, only_review=True)
            shown = list(texts(show.call_args.args[1].content))
            self.assertIn("Por revisar · 1", shown)
            self.assertNotIn("En curso · 1", shown)


class HomeAndCardTest(Spanish):
    def test_home_shortcut_leads_to_the_pending_reviews(self):
        state = AppState(service=None)
        navigate, new_sync = MagicMock(), MagicMock()
        home = HomeView(MagicMock(width=1280.0), state, on_navigate=navigate, on_new_sync=new_sync)
        self.assertEqual(home._new_sync_sub.value, "Vincula una playlist a otro destino.")
        home._on_new_sync_click()
        new_sync.assert_called_once()
        state.sync_reviews = 2
        home.sync_new_sync_card(update=False)
        self.assertEqual(home._new_sync_sub.value, "2 canciones por revisar")
        home._on_new_sync_click()
        navigate.assert_called_once_with(SYNC_MODULE_IDX)
        new_sync.assert_called_once()
        home.dispose()

    def test_compact_home_shortcuts_use_one_line_subtitles(self):
        state = AppState(service=None)
        home = HomeView(MagicMock(width=390.0), state)
        self.assertEqual(home._new_sync_sub.value, "Vincula playlists")
        state.sync_reviews = 2
        home.sync_new_sync_card(update=False)
        self.assertEqual(home._new_sync_sub.value, "2 por revisar")
        subtitles = [
            card.content.controls[1].controls[1].value
            for row in home._quick_actions_grid.controls
            for card in row.controls
        ]
        self.assertTrue(all(len(text) <= 18 for text in subtitles), subtitles)
        home.dispose()

    def test_card_keeps_one_primary_button_and_uses_saved_names(self):
        link = SyncLink(PlaylistRef("Spotify", "source", "a"), PlaylistRef("YouTube Music", "dest", "b"))
        store = MagicMock()
        store.links.return_value = [link]
        store.runs.return_value = []
        store.names.return_value = {link.link_id: ("Rock", "Copia")}
        store.review_counts.return_value = {link.link_id: 2}
        library = MagicMock()
        library.get_playlists.return_value = []
        view = SyncView(SimpleNamespace(services=[], run_task=MagicMock(), width=900),
                        SimpleNamespace(playlist_sync=SimpleNamespace(store=store)),
                        library_state=library, on_activity=MagicMock(), on_downloads=MagicMock())
        view._links, view._latest, view._names, view._reviews = view._read()
        card = view._card(link)
        self.assertIn("Rock", texts(card))
        buttons = card.content.controls[-1].controls
        self.assertEqual([type(b) for b in buttons if isinstance(b, ft.Button)], [ft.Button])


class RailScrollTest(Spanish):
    async def test_scrolls_only_as_far_as_needed_and_never_on_click(self):
        state = AppState(service=None)
        panels = [ft.Container() for _ in range(SYNC_MODULE_IDX + 1)]
        page = MagicMock(width=1280.0, height=2000)
        ui = SimpleNamespace(page=page, state=state, _current_module=0, _module_panels=panels,
                             _module_stack=ft.Stack(controls=panels), _sync_skeleton_count=lambda: None,
                             _on_state_changed=lambda: None, _gestion_dirty=False)
        build_nav_rail(ui)
        column = ui._rail_scroll
        column.scroll_to = AsyncMock()
        sync = next(i for i in ui._rail_item_refs if i._rail_mod_idx == SYNC_MODULE_IDX)
        above = column.controls[:column.controls.index(sync)]
        top = sum(control.height + column.spacing for control in above)

        async def select(position, viewport, click=False):
            ui._current_module = 0
            column.on_scroll(SimpleNamespace(pixels=position, viewport_dimension=viewport, max_scroll_extent=999))
            page.run_task.reset_mock()
            column.scroll_to.reset_mock()
            if click:
                sync.on_click(SimpleNamespace(control=sync))
            else:
                ui._select_module(SYNC_MODULE_IDX)
            for call in page.run_task.call_args_list:
                if call.args[0].__name__ == "scroll":
                    await call.args[0]()
            return [call.kwargs for call in column.scroll_to.await_args_list]

        with patch("ui.shell.nav_rail.safe_update"), patch("ui.shell.nav_rail.settings_store"):
            self.assertEqual(await select(0, top + sync.height), [])
            self.assertEqual(await select(0, 200), [{"offset": top + sync.height - 200, "duration": 0}])
            self.assertEqual(await select(top + 30, 200), [{"offset": top, "duration": 0}])
            self.assertEqual(await select(0, 100, click=True), [])
            self.assertEqual(ui._current_module, SYNC_MODULE_IDX)
            # Sin eventos todavía, con la ventana alta todo cabe.
            self.assertEqual(await select(0, 0), [])


class CheckboxRowTest(unittest.TestCase):
    def test_compact_label_wraps_and_toggles_like_the_box(self):
        changed = MagicMock()
        box = ft.Checkbox(value=False, on_change=changed)
        with patch("ui.dialogs.sync_link.is_compact", return_value=False):
            self.assertIs(checkbox_row(None, box, "Texto"), box)
        with patch("ui.dialogs.sync_link.is_compact", return_value=True):
            row = checkbox_row(None, box, "Texto")
        area = row.controls[1]
        self.assertTrue(area.expand)
        area.on_click(None)
        self.assertTrue(box.value)
        self.assertIs(changed.call_args.args[0].control, box)
        set_checkbox_label(row, "Otro")
        self.assertEqual((area.content.value, box.semantics_label), ("Otro", "Otro"))


class BadgeTest(Spanish):
    async def test_rail_badge_counts_pending_decisions_off_the_ui_thread(self):
        tasks = []
        store = MagicMock()
        store.review_counts.return_value = {"a": 2, "b": 1}
        state = AppState(service=None)
        state.playlist_sync = SimpleNamespace(store=store)
        panels = [ft.Container(visible=(i == 0)) for i in range(SYNC_MODULE_IDX + 1)]
        page = MagicMock(width=1280.0)
        page.run_task.side_effect = lambda fn, *args: tasks.append(fn(*args))
        ui = SimpleNamespace(page=page, state=state, _current_module=0, _module_panels=panels,
                             _module_stack=ft.Stack(controls=panels), _sync_skeleton_count=lambda: None,
                             _on_state_changed=lambda: None, _gestion_dirty=False)
        build_nav_rail(ui)
        store.review_counts.assert_not_called()
        for task in tasks:
            await task
        store.review_counts.assert_called_once_with(enabled_only=True)
        text, pill, dot = ui._rail_sync_badge
        self.assertEqual(text.value, "3")
        ui._set_rail_collapsed(False, persist=False, update=False)
        self.assertEqual((pill.visible, dot.visible), (not ui._rail_collapsed, ui._rail_collapsed))
        ui._set_rail_collapsed(True, persist=False, update=False)
        self.assertTrue(dot.visible)
        item = next(i for i in ui._rail_item_refs if i._rail_mod_idx == SYNC_MODULE_IDX)
        self.assertTrue(item.tooltip.endswith("3 por revisar"), item.tooltip)
        self.assertEqual(state.sync_reviews, 3)
        column = ui._rail_scroll
        column.scroll_to = AsyncMock()
        tasks.clear()
        with patch("ui.shell.nav_rail.safe_update"), patch("ui.shell.nav_rail.settings_store"):
            ui._select_module(SYNC_MODULE_IDX)
        for task in tasks:
            await task
        state.on_sync_reviews(0)
        self.assertFalse(dot.visible or pill.visible)


if __name__ == "__main__":
    unittest.main()
