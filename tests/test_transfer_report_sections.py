import unittest

from core.models import Track
from core.transfer import TransferIssue, TransferReport
from ui.dialogs.transfer_report import TransferReportDialog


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


if __name__ == "__main__":
    unittest.main()
