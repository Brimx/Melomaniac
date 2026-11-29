import unittest

from core.download_flow import summarize_download_groups
from core.i18n import t


class DownloadGroupsTests(unittest.TestCase):
    def test_groups_by_playlist_and_separates_statuses(self) -> None:
        items = [
            {"id": "1", "title": "A — One", "status": "done", "playlist_name": "Rock 90s", "platform": "Spotify"},
            {"id": "2", "title": "B — Two", "status": "running", "playlist_name": "Rock 90s", "platform": "Spotify"},
            {"id": "3", "title": "C — Three", "status": "queued", "playlist_name": "Rock 90s", "platform": "Spotify"},
            {"id": "4", "title": "D — Four", "status": "failed", "playlist_name": "", "platform": "YouTube Music"},
            {"id": "5", "title": "E — Five", "status": "cancelled", "playlist_name": "", "platform": "YouTube Music"},
        ]
        groups = summarize_download_groups(items)
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0]["label"], "Rock 90s")
        self.assertEqual(groups[0]["total"], 3)
        self.assertEqual(groups[0]["done"], 1)
        self.assertEqual(groups[0]["running"], 1)
        self.assertEqual(groups[0]["queued"], 1)
        self.assertEqual(groups[1]["label"], t("downloads.job.individual_tracks"))
        self.assertEqual(groups[1]["failed"], 1)
        self.assertEqual(groups[1]["cancelled"], 1)
        self.assertEqual(groups[1]["queued"], 0)


if __name__ == "__main__":
    unittest.main()
