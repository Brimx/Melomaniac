import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ui.theme.fonts import enable_linux_cjk_fallback


class LinuxCjkFallbackTest(unittest.TestCase):
    def _run(self, fc_output: bytes):
        with tempfile.TemporaryDirectory() as tmp:
            fonts = Path(tmp) / "fonts-linux"
            fonts.mkdir()
            (fonts / "NotoSansCJK-Regular.ttc").touch()
            conf = Path(tmp) / "cache" / "fonts.conf"
            with mock.patch.dict(os.environ, {}, clear=False), mock.patch(
                "ui.theme.fonts.subprocess.run", return_value=mock.Mock(stdout=fc_output)
            ):
                os.environ.pop("FONTCONFIG_FILE", None)
                added = enable_linux_cjk_fallback(fonts, conf)
                return added, os.environ.get("FONTCONFIG_FILE"), conf.is_file()

    def test_adds_bundled_font_when_system_has_none(self) -> None:
        added, env, written = self._run(b"")
        self.assertTrue(added and written)
        self.assertTrue(env.endswith("fonts.conf"))

    def test_leaves_system_alone_when_it_covers_cjk(self) -> None:
        self.assertEqual(self._run(b"/usr/share/fonts/x.ttc:\n"), (False, None, False))


if __name__ == "__main__":
    unittest.main()
