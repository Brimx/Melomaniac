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


if __name__ == "__main__":
    unittest.main()