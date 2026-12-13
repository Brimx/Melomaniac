import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from core.models import Track, TransferState
from core.transfer import TransferIssue, TransferReport
from ui.dialogs.transfer_report import TransferReportDialog
from ui.shell.main_ui import PlaylistManagerUI


class _PageStub:
    def __init__(self):
        self.dlg = None

    def show_dialog(self, dlg):
        self.dlg = dlg


class SectionsRegression(unittest.TestCase):
    def test_build_sections_no_nameerror(self):
        dlg = TransferReportDialog.__new__(TransferReportDialog)
        dlg._build_issue_row = lambda issue: None
        issue = TransferIssue(track=Track(id="1", name="t", artist="a", album="", duration="", img_url="", platform="ytmusic"), kind="not_found")
        dlg._build_sections([issue])

    def test_body_has_no_fixed_height_and_dialog_scrolls(self):
        report = TransferReport(
            started_at="",
            finished_at="",
            elapsed_s=1.0,
            destination="YouTube Music",
            status="DONE",
            title="Lista",
            description="",
            playlist_id="PL1",
            detected=1,
            processed=1,
            confirmed=1,
        )
        page = _PageStub()
        dlg = TransferReportDialog(page, None, report)
        dlg.show()
        # Sin expand ni scroll propio: el AlertDialog mide el contenido y
        # desplaza el conjunto solo cuando excede la pantalla.
        self.assertFalse(dlg._body.expand)
        self.assertIsNone(dlg._body.scroll)
        self.assertIsNone(dlg._body.height)
        self.assertTrue(dlg._dlg.scrollable)


class ReportDialogAtStartup(unittest.TestCase):
    def _stub(self):
        ui = PlaylistManagerUI.__new__(PlaylistManagerUI)
        ui._report_dialog_shown = False
        ui._report_seen_running = False
        ui.page = _PageStub()
        ui.state = SimpleNamespace(log=lambda *_a, **_k: None)
        return ui

    def test_terminal_state_restored_at_startup_does_not_open(self):
        ui = self._stub()
        state = SimpleNamespace(transfer_state=TransferState.ERROR, last_report=MagicMock())
        with patch("ui.shell.main_ui.TransferReportDialog") as show:
            ui._sync_report_dialog(state)
            show.assert_not_called()

    def test_opens_once_after_running_in_this_session(self):
        ui = self._stub()
        running = SimpleNamespace(transfer_state=TransferState.RUNNING, last_report=None)
        done = SimpleNamespace(transfer_state=TransferState.ERROR, last_report=MagicMock())
        with patch("ui.shell.main_ui.TransferReportDialog") as show:
            ui._sync_report_dialog(running)
            ui._sync_report_dialog(done)
            ui._sync_report_dialog(done)
            self.assertEqual(show.call_count, 1)


if __name__ == "__main__":
    unittest.main()
