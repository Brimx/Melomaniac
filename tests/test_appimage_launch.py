"""Comprueba el entorno que Flet hereda antes de iniciar su shell."""
import os
import runpy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch


@unittest.skipUnless(sys.platform == "linux", "AppImage requiere Linux")
class AppImageLaunchTests(unittest.TestCase):
    def setUp(self):
        # Cada caso ejecuta app.py entero en este proceso: el bloqueo del anterior
        # seguiría tomado y el siguiente saldría como segunda ventana.
        for name in ("SingleInstanceGuard.start", "stop_running_tray"):
            patcher = patch(f"services.tray_runtime.{name}", return_value=True)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_library_path_at_flet_startup(self):
        entrypoint = Path(__file__).resolve().parents[1] / "app.py"
        bundled = "/bundle/usr/bin/_internal"
        for host, expected in [(None, bundled), ("", None), ("/host/lib", "/host/lib")]:
            with self.subTest(host=host), patch.dict(os.environ), patch.object(sys, "argv", ["app.py"]):
                os.environ["LD_LIBRARY_PATH"] = bundled
                os.environ.pop("FLET_NO_IMPELLER", None)
                if host is None:
                    os.environ.pop("MELOMANIAC_HOST_LIBRARY_PATH", None)
                else:
                    os.environ["MELOMANIAC_HOST_LIBRARY_PATH"] = host

                def check_environment(main):
                    self.assertEqual(os.environ.get("LD_LIBRARY_PATH"), expected)
                    self.assertEqual(os.environ["FLET_DESKTOP_FLAVOR"], "light")
                    self.assertEqual(os.environ.get("FLET_NO_IMPELLER"), "true")

                with patch("flet.run", side_effect=check_environment) as start:
                    runpy.run_path(str(entrypoint), run_name="__main__")
                    start.assert_called_once()

    def test_library_path_strips_bundled_internal_when_frozen(self):
        # Paquetes nativos: sin AppRun, el _internal de PyInstaller no debe
        # llegar al cliente Flet (su libstdc++ viejo rompe distros actuales).
        entrypoint = Path(__file__).resolve().parents[1] / "app.py"
        bundled = "/opt/melomaniac/_internal"
        with patch.dict(os.environ), patch.object(sys, "argv", ["app.py"]), \
                patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "_MEIPASS", bundled, create=True):
            os.environ.pop("MELOMANIAC_HOST_LIBRARY_PATH", None)
            os.environ["LD_LIBRARY_PATH"] = bundled + os.pathsep + "/host/lib"

            def check_environment(main):
                self.assertEqual(os.environ.get("LD_LIBRARY_PATH"), "/host/lib")

            with patch("flet.run", side_effect=check_environment) as start:
                runpy.run_path(str(entrypoint), run_name="__main__")
                start.assert_called_once()
