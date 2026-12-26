"""Regresión: el arranque no debe cargar clientes de plataforma ni yt-dlp."""

from __future__ import annotations

import subprocess
import sys
import unittest


_CHECK = r"""
import sys

import app  # noqa: F401

forbidden = (
    "spotapi",
    "services.platforms.spotify",
    "services.platforms.apple",
    "services.platforms.youtube",
    "engine.downloader",
    "yt_dlp",
    "ui.setup",
    "ui.setup.auth_manager",
)
loaded = [name for name in forbidden if name in sys.modules]
assert not loaded, f"imports de arranque inesperados: {loaded}"
"""


_LOCAL_INDEX_CHECK = r"""
import sys
import tempfile

from core.models import Track
from services import library_state, local_index

with tempfile.TemporaryDirectory() as tmp:
    tr = Track(id="1", name="Song", artist="Band", album="", duration="", img_url="", platform="")
    local_index.match_tracks_against_library([tr], download_dir=tmp)
    ls = library_state.LibraryState(service=None)
    ls.local_summaries()

forbidden = ("engine.downloader", "yt_dlp", "spotapi", "ytmusicapi")
loaded = [name for name in forbidden if name in sys.modules]
assert not loaded, f"índice local importó módulos pesados: {loaded}"
"""


_FULL_ANDROID_UI_CHECK = r"""
import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import app
from core.insights import MusicInsights
from core.jobs import JobJournal
from core.state import AppState
from core.sync_runtime import make_runner
from services.api_service import MusicApiService
from ui.shell.main_ui import PlaylistManagerUI


async def _run():
    with tempfile.TemporaryDirectory() as tmp:
        page = SimpleNamespace(
            width=390.0,
            height=844.0,
            platform=app.ft.PagePlatform.ANDROID,
            overlay=[],
            controls=[],
            services=[],
            fonts={},
            update=MagicMock(),
            run_task=lambda c, *a, **kw: None,
            window=SimpleNamespace(),
        )
        state = AppState(service=None, job_journal=JobJournal(Path(tmp) / "jobs.sqlite3"))
        service = MusicApiService(state.cb)
        state.service = service
        state.insights = MusicInsights(state.job_journal, session_details=service.session_details)
        state.playlist_sync = make_runner(service, state.job_journal)
        PlaylistManagerUI(page, state)


asyncio.run(_run())
forbidden = (
    "yt_dlp",
    "ytmusicapi",
    "spotapi",
    "mutagen",
    "cryptography",
    "httpx",
    "requests",
    "dbus_next",
)
loaded = [name for name in forbidden if name in sys.modules]
assert not loaded, f"imports pesados al montar la UI inicial Android: {loaded}"
"""


class StartupImportTest(unittest.TestCase):
    def test_startup_does_not_load_platform_clients(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", _CHECK],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_local_index_and_library_do_not_load_ytdlp(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", _LOCAL_INDEX_CHECK],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_android_initial_ui_mount_defers_heavy_runtime_libraries(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", _FULL_ANDROID_UI_CHECK],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_startup_check_resolves_every_platform_status(self) -> None:
        import asyncio
        from unittest import mock

        from core.state import AppState
        from core.config import PLATFORM_ORDER
        from ui.setup.auth_manager import AuthManager

        class _FakeService:
            def __init__(self) -> None:
                self.called: list[str] = []
                self.apple_auth_error = ""
                self.apple_session_source = "browser"
                self.youtube_auth_error = ""
                self.youtube_session_source = ""
                self.spotify_auth_error = ""
                self.spotify_session_source = ""

            async def init_apple(self) -> bool:
                self.called.append("Apple Music")
                return True

            async def init_youtube(self) -> bool:
                self.called.append("YouTube Music")
                return True

            async def init_spotify(self) -> bool:
                self.called.append("Spotify")
                return False

        state = AppState(service=None)
        svc = _FakeService()
        fake_page = mock.MagicMock()
        with mock.patch("ui.setup.auth_manager.ConfigWizard"):
            mgr = AuthManager(fake_page, svc, state)
            results = asyncio.run(mgr.run_startup_check())

        self.assertCountEqual(svc.called, PLATFORM_ORDER)
        self.assertEqual([r.platform for r in results], list(PLATFORM_ORDER))
        self.assertIs(state.auth_session_ok["Apple Music"], True)
        self.assertIs(state.auth_session_ok["YouTube Music"], True)
        self.assertIs(state.auth_session_ok["Spotify"], False)


if __name__ == "__main__":
    unittest.main()
