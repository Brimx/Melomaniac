"""Comprueba el entorno que Flet hereda antes de iniciar su shell."""
import os
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "linux", "AppImage requiere Linux")
class AppImageLaunchTests(unittest.TestCase):
    def test_library_path_at_flet_startup(self):
        entrypoint = Path(__file__).resolve().parents[1] / "app.py"
        bundled = "/bundle/usr/bin/_internal"
        for host, expected in [(None, bundled), ("", None), ("/host/lib", "/host/lib")]:
            with self.subTest(host=host), patch.dict(os.environ), patch.object(sys, "argv", ["app.py"]):
                os.environ["LD_LIBRARY_PATH"] = bundled
                if host is None:
                    os.environ.pop("MELOMANIAC_HOST_LIBRARY_PATH", None)
                else:
                    os.environ["MELOMANIAC_HOST_LIBRARY_PATH"] = host

                def check_environment(main):
                    self.assertEqual(os.environ.get("LD_LIBRARY_PATH"), expected)
                    self.assertEqual(os.environ["FLET_DESKTOP_FLAVOR"], "full")

                with patch("flet.run", side_effect=check_environment) as start:
                    runpy.run_path(str(entrypoint), run_name="__main__")
                    start.assert_called_once()
