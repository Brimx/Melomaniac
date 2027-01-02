"""tests/test_album_completion_detail.py — «Completa el álbum» conoce las canciones que ya tienes."""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock

import flet as ft

from core.flow import _library_recording_keys
from core.i18n import t
from core.models import Track
from ui.views.search_view import SearchView


def _page() -> MagicMock:
    page = MagicMock()
    page.services = []
    page.overlay = []
    page.width = 1280
    page.height = 720
    return page


def _track(tid: str, name: str, album: str = "Álbum", artist: str = "Artista") -> Track:
    return Track(tid, name, artist, album, "3:00", "", "YouTube Music")


def _texts(root: object) -> list[str]:
    found: list[str] = []
    stack = [root]
    while stack:
        node = stack.pop()
        if isinstance(node, ft.Text):
            found.append(str(node.value or ""))
        for attr in ("content", "controls"):
            child = getattr(node, attr, None)
            if isinstance(child, list):
                stack.extend(child)
            elif child is not None:
                stack.append(child)
    return found


class AlbumCompletionDetailTest(unittest.IsolatedAsyncioTestCase):
    async def test_completion_album_hides_owned_tracks_and_full_detail_marks_them(self) -> None:
        owned = _track("owned", "Ya la tengo")
        missing = _track("missing", "Me falta")
        album_meta = SimpleNamespace(name="Álbum")

        async def _search(platform, query, *, kind="albums", limit=5):
            return [{"id": "alb", "name": "Álbum", "artist": "Artista"}]

        async def _album(platform, album_id):
            return album_meta, [owned, missing]

        keys = frozenset(_library_recording_keys(owned))
        service = SimpleNamespace(search_catalog=_search, fetch_album_tracks=_album)
        insights = SimpleNamespace(owned_recording_keys=lambda: keys)
        sv = SearchView(_page(), SimpleNamespace(service=service, insights=insights))

        await sv._open_album_by_name("YouTube Music", "Álbum", "Artista", missing_only=True)
        self.assertEqual([tr.name for tr in sv._detail_tracks], ["Me falta"])
        self.assertEqual(sv._detail_count.value, t("search.detail.missing_one", n=1))

        await sv._open_album_by_name("YouTube Music", "Álbum", "Artista")
        self.assertEqual([tr.name for tr in sv._detail_tracks], ["Ya la tengo", "Me falta"])
        row = sv._build_song_result_row(owned, platform="YouTube Music")
        self.assertTrue(any(t("search.detail.owned") in value for value in _texts(row)))

        sv._download_tracks = MagicMock()
        sv._download_detail_tracks()
        self.assertEqual(sv._download_tracks.call_args.args[0], [missing])


if __name__ == "__main__":
    unittest.main()
