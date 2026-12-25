"""Cierre de operaciones: las cuentas suman, nada desaparece y el texto no engaña."""

import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core import i18n
from core.i18n import t
from core.models import SearchResult, Track, TransferState
from core.state import AppState
from core.transfer import TransferIssue, TransferReport, report_headline, report_to_text
from services import favorites_store
from services.library_state import ImportStats, LibraryState
from ui.dialogs import transfer_helpers, transfer_report
from ui.dialogs.favorite_import import applied_message
from ui.dialogs.import_report import ImportReportDialog
from ui.dialogs.recovery_panel import RecoveryCandidate
from ui.dialogs.transfer_report import TransferReportDialog
from ui.views import library_dialogs


def _track(name, platform="Spotify", tid=None):
    return Track(tid or name, name, "Artista", "", "3:00", "", platform)


def _report(**over):
    data = dict(
        started_at="", finished_at="", elapsed_s=0.0, destination="YouTube Music",
        status="DONE", title="Lista", description="", playlist_id="PL1",
        detected=2, processed=2, confirmed=1,
        issues=[TransferIssue(_track("Falta"), "not_found", "No aparece en el destino")],
    )
    data.update(over)
    return TransferReport(**data)


def _texts(control):
    """Todos los textos visibles de un árbol de controles."""
    found, stack = [], [control]
    while stack:
        node = stack.pop()
        if isinstance(node, ft.Text):
            found.append(str(node.value))
        for attr in ("content", "title", "subtitle", "header", "leading"):
            child = getattr(node, attr, None)
            if isinstance(child, ft.Control):
                stack.append(child)
        stack.extend(c for c in (getattr(node, "controls", None) or []) if isinstance(c, ft.Control))
    return found


def _buttons(control, label):
    found, stack = [], [control]
    while stack:
        node = stack.pop()
        if isinstance(node, (ft.TextButton, ft.Button)) and label in _texts(node) + [str(node.content)]:
            found.append(node)
        for attr in ("content", "header"):
            child = getattr(node, attr, None)
            if isinstance(child, ft.Control):
                stack.append(child)
        stack.extend(c for c in (getattr(node, "controls", None) or []) if isinstance(c, ft.Control))
    return found


class _Page:
    def __init__(self, width=1200):
        self.width = width
        self.shown = []
        self.tasks = []

    def run_task(self, handler, *args):
        self.tasks.append(handler)

    def show_dialog(self, dlg):
        self.shown.append(dlg)

    def update(self):
        pass


class _Language(unittest.TestCase):
    def setUp(self):
        i18n.set_language("es")
        self.addCleanup(i18n.set_language, "es")


class TransferOutcomes(unittest.IsolatedAsyncioTestCase):
    async def _run(self, matches, create=None):
        i18n.set_language("es")

        async def search(service, platform, name, artist, **_):
            result = matches[name]
            if isinstance(result, Exception):
                raise result
            return result

        service = SimpleNamespace(
            search_cache={}, mark_search_cache_dirty=lambda: None, save_search_cache=lambda: None,
            create_playlist=AsyncMock(side_effect=create or (
                lambda dest, title, ids, desc: (True, "PL1", len(ids), []))),
        )
        state = AppState(service, job_journal=None)
        state.job_journal = None
        state.tracks = [_track(name) for name in matches]
        state.destination = "YouTube Music"
        state.playlist_name = "Lista"
        with tempfile.TemporaryDirectory() as folder, patch.object(
            state._transfer_runner, "_ensure_auth", return_value=True,
        ), patch("core.transfer_flow.search_with_rate_limit_backoff", side_effect=search), patch(
            "core.transfer_flow.TRANSFER_HISTORY_JSONL", Path(folder) / "h.jsonl",
        ):
            await state.transfer_playlist()
        report = state.last_report
        self.assertEqual(
            report.confirmed + len(report.attention) + report.unverified, report.detected,
        )
        return report

    async def test_all_added(self):
        report = await self._run({"a": SearchResult("1"), "b": SearchResult("2")})
        self.assertEqual(report.outcome, "all_added")
        self.assertEqual(report_headline(report), "Se añadieron las 2 canciones")

    async def test_each_error_counted_once(self):
        report = await self._run({"a": SearchResult("1"), "b": ValueError("boom interno")})
        self.assertEqual([i.kind for i in report.attention], ["error"])
        self.assertEqual(report_headline(report), "Se añadió 1 de 2 · 1 necesita tu atención")
        self.assertNotIn("boom", report.attention[0].reason)

    async def test_no_matches_is_not_an_interruption(self):
        report = await self._run({"a": SearchResult(None), "b": SearchResult(None)})
        self.assertEqual(report.outcome, "no_matches")
        self.assertIn("No se encontró ninguna canción", report_headline(report))
        self.assertNotIn("interrump", report_to_text(report))

    async def test_only_review_creates_no_playlist_and_says_so(self):
        report = await self._run({"a": SearchResult("1", needs_review=True)})
        self.assertEqual((report.outcome, report.playlist_id), ("review_only", ""))
        self.assertIn("No se creó la playlist", report_headline(report))

    async def test_unverified_creation_lists_nothing_as_added(self):
        report = await self._run(
            {"a": SearchResult("1"), "b": SearchResult(None)},
            create=lambda dest, title, ids, desc: (True, "PL1", -1, []),
        )
        self.assertEqual((report.outcome, report.unverified, len(report.attention)),
                         ("unverified", 1, 1))
        self.assertIn("no se pudo verificar", report_headline(report))

    async def test_added_songs_are_listed_only_when_confirmed(self):
        report = await self._run({"a": SearchResult("1"), "b": SearchResult(None)})
        self.assertEqual([tr.name for tr in report.added_tracks], ["a"])
        dlg = TransferReportDialog(_Page(), None, report)
        dlg.show()
        self.assertIn("Añadidas (1)", _texts(dlg._body))
        self.assertIn("No encontradas (1)", _texts(dlg._body))
        unsure = await self._run(
            {"a": SearchResult("1")}, create=lambda *_: (True, "PL1", -1, []))
        self.assertEqual(unsure.added_tracks, [])

    def test_the_four_sections_remain(self):
        dlg = TransferReportDialog(_Page(), None, _report(detected=5, confirmed=1, issues=[
            TransferIssue(_track(kind), kind)
            for kind in ("not_found", "revision", "api_rejected", "error")
        ]))
        dlg.show()
        texts = _texts(dlg._body)
        for title in ("No encontradas (1)", "Coincidencia dudosa (1)",
                      "La plataforma no la aceptó (1)", "No se procesaron por un error (1)"):
            self.assertIn(title, texts)

    async def test_failed_creation_is_an_interruption(self):
        def _fail(*_args):
            raise RuntimeError("500")

        report = await self._run({"a": SearchResult("1"), "b": SearchResult("2")}, create=_fail)
        self.assertEqual(report.outcome, "interrupted")
        self.assertIn("se interrumpió", report_headline(report))
        self.assertEqual(len(report.attention), 2)


class ReportDialog(_Language):
    def _open(self, report, width=1200, state=None):
        page = _Page(width)
        dlg = TransferReportDialog(page, state, report)
        dlg.show()
        return page, dlg

    def test_no_search_without_destination_playlist_and_reason_shown(self):
        _, dlg = self._open(_report(playlist_id="", confirmed=0, detected=1,
                                    issues=[TransferIssue(_track("x"), "revision")]))
        self.assertIn(t("dialogs.transfer_report.search_no_playlist"), _texts(dlg._body))
        self.assertFalse(_buttons(dlg._body, t("dialogs.recovery.search_btn")))

    def test_resolved_songs_stay_visible(self):
        report = _report()
        report.issues[0].resolved = True
        report.confirmed = 2
        _, dlg = self._open(report)
        self.assertIn("Resueltas (1)", _texts(dlg._body))
        self.assertEqual(report.outcome, "all_added")

    def test_unverified_does_not_paint_green_zero(self):
        report = _report(confirmed=0, issues=[], verification_pending=True)
        _, dlg = self._open(report)
        texts = _texts(dlg._body)
        self.assertIn("Pendiente", texts)
        self.assertIn("Sin verificar: 2", texts)

    def test_compact_320_stats_wrap_and_no_raw_status(self):
        report = _report(status="ERROR")
        _, dlg = self._open(report, width=320)
        texts = _texts(dlg._body)
        self.assertFalse([x for x in texts if "ERROR" in x or "DONE" in x])
        self.assertLessEqual(dlg._dlg.content.width or 0, 320)

    def test_four_boxes_always_in_order(self):
        labels = ["Añadidas", "Elegidas", "Tiempo", "Por revisar"]
        for width, rows in ((1200, 1), (320, 2)):
            _, dlg = self._open(_report(elapsed_s=15, already=1, detected=3), width=width)
            stats = dlg._build_stats()
            self.assertEqual(len(stats.controls), 4 if rows == 1 else 2)
            boxes = stats.controls if rows == 1 else [b for r in stats.controls for b in r.controls]
            self.assertEqual([b.content.controls[1].value for b in boxes], labels)
            self.assertEqual(boxes[2].content.controls[0].value, "00:15")
            self.assertIn("Ya estaban: 1", _texts(dlg._body))

    def test_review_box_expands_first_section(self):
        _, dlg = self._open(_report())
        panels = next(c for c in dlg._body.controls if isinstance(c, ft.ExpansionPanelList))
        panels.controls[0].expanded = False
        dlg._build_stats().controls[3].on_click(None)
        self.assertTrue(panels.controls[0].expanded)

    def test_compact_actions_survive_a_repaint(self):
        _, dlg = self._open(_report(), width=320)
        footer = dlg._body.controls[-1]
        dlg._render_report()
        self.assertIs(dlg._body.controls[-1], footer)

    def test_close_with_pending_items_offers_to_reopen(self):
        page, dlg = self._open(_report())
        dlg._on_close_button()
        toast = page.shown[-1]
        self.assertIsInstance(toast, ft.SnackBar)
        self.assertEqual(toast.action, t("manage.progress.view_details"))
        toast.on_action(None)
        self.assertIsInstance(page.shown[-1], ft.AlertDialog)

    def test_export_follows_language_with_same_numbers(self):
        report = _report()
        spanish = report_to_text(report)
        i18n.set_language("en")
        english = report_to_text(report)
        self.assertIn("1 of 2 added · 1 needs your attention", english)
        self.assertIn("Added: 1 · Selected: 2 · Time: — · To review: 1", english)
        self.assertIn("Añadidas: 1 · Elegidas: 2 · Tiempo: — · Por revisar: 1", spanish)
        self.assertIn("[Not found] (1)", english)


class MainWindow(_Language):
    def _ui(self):
        from ui.shell.main_ui import PlaylistManagerUI

        ui = PlaylistManagerUI.__new__(PlaylistManagerUI)
        ui._report_dialog_shown, ui._report_seen_running = False, True
        ui.page = _Page()
        ui.state = SimpleNamespace(log=lambda *_a, **_k: None)
        return ui

    def test_full_success_also_opens_the_report(self):
        ui = self._ui()
        report = _report(confirmed=2, issues=[])
        ui._sync_report_dialog(SimpleNamespace(transfer_state=TransferState.DONE, last_report=report))
        self.assertEqual(len(ui.page.shown), 1)
        dlg = ui.page.shown[0]
        self.assertIsInstance(dlg, ft.AlertDialog)
        self.assertIn("Se añadieron las 2 canciones", _texts(dlg.content))

    def test_progress_bar_uses_the_report_sentence_when_nothing_matched(self):
        ui = self._ui()
        for name in ("_content_progress", "_content_progress_bar", "_content_prog_label", "_content_eta_label"):
            setattr(ui, name, MagicMock())
        ui._transfer_start = 0.0
        report = _report(status="ERROR", playlist_id="", confirmed=0, detected=1, no_matches=True)
        state = SimpleNamespace(
            transfer_state=TransferState.ERROR, transfer_total=1, transfer_progress=1, last_report=report,
            failed_tracks=[1], api_rejected_tracks=[], transfer_error_tracks=[], tracks=[],
        )
        ui._sync_progress(state, False, True, False, False, False, True)
        self.assertEqual(ui._content_prog_label.value, report_headline(report))

    def test_search_starts_by_itself(self):
        page = _Page()
        dlg = TransferReportDialog(page, None, _report())
        dlg._show_search(dlg.report.issues[0])
        self.assertEqual(page.tasks, [dlg._search_panel.run_search])

    def test_pending_items_open_the_dialog(self):
        ui = self._ui()
        ui._sync_report_dialog(SimpleNamespace(transfer_state=TransferState.DONE, last_report=_report()))
        self.assertIsInstance(ui.page.shown[0], ft.AlertDialog)

    def test_registro_never_says_clean_when_confirmations_are_missing(self):
        from ui.shell.registro_drawer import _RegistroDrawer

        drawer = _RegistroDrawer(MagicMock(width=1200))
        drawer.update_postmortem([], destination="Spotify", confirmed=1, detected=3)
        self.assertNotIn("Sin fallos", drawer._pm_text.value)
        self.assertIn("Sin verificar: 2", drawer._pm_text.value)
        opened = []
        drawer.report, drawer.on_view_report = _report(), lambda: opened.append(True)
        drawer.show_postmortem()
        self.assertTrue(drawer._pm_report_btn.visible)
        drawer._pm_report_btn.on_click(None)
        self.assertEqual(opened, [True])


class AddToExisting(unittest.IsolatedAsyncioTestCase):
    async def test_unresolved_songs_are_reported_over_the_requested_total(self):
        i18n.set_language("es")

        async def search(platform, name, artist, **_):
            return {"sin": SearchResult(None), "dudosa": SearchResult("z", needs_review=True)}[name]

        service = MagicMock()
        service.init_spotify = AsyncMock(return_value=True)
        service.search_with_fallback = search
        service.read_playlist_ids = AsyncMock(return_value=["b"])
        service.add_tracks_to_playlist = AsyncMock(return_value=1)
        state = AppState(service=service)
        state.job_journal = None
        host = MagicMock(state=state, page=_Page())
        tracks = [_track("a"), _track("b"), _track("sin", "local"), _track("dudosa", "local")]
        with patch.object(transfer_helpers, "TransferReportDialog") as dialog:
            added = await transfer_helpers.add_tracks_to_existing_destination(
                host, "Spotify", "pl", "Destino", tracks)
            toast = host.page.shown[-1]
            toast.on_action(None)
        self.assertEqual(added, 1)
        self.assertEqual(
            toast.content.value,
            "«Destino»: 1 añadida · 1 ya estaba · 1 no encontrada · 1 dudosa",
        )
        report = dialog.call_args.args[2]
        self.assertEqual((report.detected, report.confirmed, report.already,
                          len(report.attention), report.unverified), (4, 1, 1, 2, 0))
        self.assertEqual(report.playlist_id, "pl")


class LibraryImport(unittest.TestCase):
    def setUp(self):
        i18n.set_language("es")
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        patcher = patch("engine.local_manifests.get_local_manifests_dir", return_value=self.folder)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _toast(self, manifest, added, was_updated, existing=0):
        page = _Page()
        library_dialogs._notify_manifest_import_result(
            page, manifest, added=added, existing_count=existing, was_updated=was_updated)
        return page, page.shown[-1]

    def _state(self, reads):
        service = SimpleNamespace(fetch_playlist=AsyncMock(side_effect=reads))
        state = LibraryState.__new__(LibraryState)
        state.service = service
        state._snapshots = {}
        state.get_snapshot = lambda _p: SimpleNamespace(items=[], account_ref="")
        state.notify = lambda: None
        state._download_manifest_covers = lambda *_: []
        return state

    def test_partial_and_empty_reads_never_say_up_to_date(self):
        meta = SimpleNamespace(name="Rock", description="", read_complete=False,
                               source_total=3, from_stale_cache=False, cover_urls=[], img_url="")
        state = self._state([(meta, [_track("a")]), (meta, [])])

        async def _run():
            first = await state.import_or_sync_playlist_manifest("Spotify", "pl1", name="Rock")
            second = await state.import_or_sync_playlist_manifest("Spotify", "pl1", name="Rock")
            return first, second

        (created, added, _, updated), (same, again, _, updated_again) = asyncio.run(_run())
        self.assertTrue(created.import_stats.incomplete)
        _, toast = self._toast(created, added, updated)
        self.assertIn("lectura incompleta, solo se guardaron 1", toast.content.value)
        _, toast = self._toast(same, again, updated_again)
        self.assertNotIn("al día", toast.content.value)
        self.assertIn("no se pudo leer completa", toast.content.value)

    def test_duplicates_count_real_matches_not_previous_total(self):
        meta = SimpleNamespace(name="Rock", description="", read_complete=True,
                               source_total=None, from_stale_cache=False, cover_urls=[], img_url="")
        state = self._state([
            (meta, [_track("a"), _track("b"), _track("c")]),
            (meta, [_track("a"), _track("d")]),
        ])

        async def _run():
            await state.import_or_sync_playlist_manifest("Spotify", "pl1", name="Rock")
            return await state.import_or_sync_playlist_manifest("Spotify", "pl1", name="Rock")

        manifest, added, before, updated = asyncio.run(_run())
        self.assertEqual((added, before), (1, 3))
        _, toast = self._toast(manifest, added, updated, before)
        self.assertEqual(toast.content.value, "«Rock»: 1 nueva · 1 ya estaban")

    def test_unreadable_lines_are_listed(self):
        source = self.folder / "lista.txt"
        source.write_bytes("Queen - Bohemian Rhapsody\n[Official]\nBj\xf6rk - Joga\n".encode("latin-1"))
        state = self._state([])
        manifest = asyncio.run(state.import_playlist_from_file(str(source)))
        self.assertEqual([n for n, _ in manifest.import_stats.skipped], [2, 3])
        page = _Page()
        searched = []

        async def search_candidates(platform, query, limit):
            searched.append((platform, query))
            return [_track("Joga", "YouTube Music", "yt1")]

        view = SimpleNamespace(
            app_state=SimpleNamespace(search_candidates=search_candidates),
            library_state=SimpleNamespace(notify=MagicMock()),
        )
        library_dialogs._notify_manifest_import_result(
            page, manifest, added=len(manifest.tracks), existing_count=0, was_updated=False, view=view)
        self.assertIn("2 líneas sin leer bien", page.shown[-1].content.value)
        with patch.object(ImportReportDialog, "show", autospec=True) as show:
            page.shown[-1].on_action(None)
        dialog = show.call_args.args[0]
        dialog.show()
        self.assertIn("Línea 2: [Official]", _texts(dialog._body))
        self.assertIn("2 por resolver · 0 añadidas", _texts(dialog._body))
        dialog.skipped[1] = (dialog.skipped[1][0], ",Radiohead Weird Fishes")
        dialog._render()
        self.assertIn("Línea 3: Radiohead Weird Fishes", _texts(dialog._body))
        before = len(state.load_local_manifest(manifest.manifest_id).tracks)

        async def _add():
            dialog._open_search(0)
            self.assertEqual(dialog._panel.last_query, "[Official]")
            self.assertEqual(page.tasks, [dialog._panel.run_search])
            await dialog._panel.run_search()
            await dialog._add(RecoveryCandidate(track=_track("Joga", "YouTube Music", "yt1")))

        asyncio.run(_add())
        self.assertEqual(searched, [("YouTube Music", "[Official]")])
        self.assertEqual(len(state.load_local_manifest(manifest.manifest_id).tracks), before + 1)
        self.assertIn("1 por resolver · 1 añadida", _texts(dialog._body))
        view.library_state.notify.assert_called_once()

    def test_incomplete_read_offers_retry_with_known_missing(self):
        page, calls = _Page(), []
        manifest = SimpleNamespace(name="Rock", tracks=[1] * 35, import_stats=ImportStats(
            read=35, added=35, incomplete=True, missing=5))
        library_dialogs._notify_manifest_import_result(
            page, manifest, added=35, existing_count=0, was_updated=False,
            retry=lambda: calls.append(True))
        toast = page.shown[-1]
        self.assertIn("faltan 5", toast.content.value)
        self.assertEqual(toast.action, t("library.notify.retry"))
        toast.on_action(None)
        self.assertEqual(calls, [True])

    def test_clean_import_is_a_plain_toast(self):
        manifest = SimpleNamespace(name="Rock", tracks=[1] * 40,
                                   import_stats=ImportStats(read=40, added=40))
        _, toast = self._toast(manifest, 40, False)
        self.assertEqual(toast.content.value, "«Rock»: 40 canciones importadas (sin audio)")
        self.assertIsNone(toast.action)


class CandidateOrder(_Language):
    def test_best_match_first_and_the_pressed_row_is_the_picked_one(self):
        from ui.dialogs.recovery_panel import AlternativeSearchPanel

        picked = []
        page = _Page()
        panel = AlternativeSearchPanel(
            page, _track("Joga"), search_fn=AsyncMock(), on_select=picked.append)
        panel.render_results([
            RecoveryCandidate(track=_track("Otra"), score=10.0),
            RecoveryCandidate(track=_track("Primera igual"), score=90.0),
            RecoveryCandidate(track=_track("Segunda igual"), score=90.0),
            _track("Joga", tid="exacta"),
        ], "Joga")
        rows = panel.results_column.controls
        self.assertEqual(
            [r.controls[-2].value for r in rows], ["100%", "90%", "90%", "10%"])
        for row in rows:
            row.controls[-1].on_click(None)
            panel.selecting = False
        self.assertEqual(
            [c.track.name for c in picked], ["Joga", "Primera igual", "Segunda igual", "Otra"])


class CompactEmptyHint(_Language):
    def test_compact_text_does_not_mention_the_left_panel(self):
        for lang in ("es", "en"):
            i18n.set_language(lang)
            text = t("manage.empty.subtitle_compact")
            self.assertNotEqual(text, "manage.empty.subtitle_compact")
            self.assertNotIn("panel", text.lower())

    def test_empty_hint_follows_window_width(self):
        from ui.shell.main_ui import PlaylistManagerUI

        for width, key in ((390, "manage.empty.subtitle_compact"), (1200, "manage.empty.subtitle")):
            ui = PlaylistManagerUI.__new__(PlaylistManagerUI)
            ui.page = _Page(width)
            for name in ("_playlist_section", "_playlist_divider", "_dst_dd", "_empty_hint_text",
                         "_src_dd", "_id_field", "_load_btn", "_url_section", "_paste_section",
                         "_local_section", "_src_hint"):
                setattr(ui, name, MagicMock())
            ui._url_mode = ui._catalog_open = False
            state = MagicMock(source="Spotify")
            ui._sync_platform_ui(state, False)
            self.assertEqual(ui._empty_hint_text.value, t(key))
            suffix = "_compact" if width < 600 else ""
            for source, url_mode, name in (("Archivo Local", False, "hint_local_file"),
                                           ("Pegar Texto", False, "hint_paste_text"),
                                           ("Spotify", True, "hint_url_mode")):
                state.source, ui._url_mode = source, url_mode
                ui._sync_platform_ui(state, False)
                self.assertEqual(ui._empty_hint_text.value, t(f"manage.empty.{name}{suffix}"))
                if suffix:
                    self.assertNotIn("panel", ui._empty_hint_text.value)
            ui._url_mode = False


class Favorites(_Language):
    def test_applied_counts_and_no_changes(self):
        summary = favorites_store.FavoriteImportSummary
        self.assertEqual(applied_message([summary(12, 200, 0, 0, 3)]),
                         "12 nuevas · 200 ya guardadas · 3 retiradas")
        self.assertEqual(applied_message([summary(0, 200, 0, 0, 0)]), "Sin cambios")
        self.assertEqual(applied_message([summary(0, 5, 2, 0, 0)]), "Sin cambios · 2 omitidas")


if __name__ == "__main__":
    unittest.main()
