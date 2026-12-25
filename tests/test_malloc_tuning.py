"""El umbral de mmap de glibc se fija solo en Linux de escritorio."""

from __future__ import annotations

import sys
import unittest
from unittest.mock import patch

from core import platform


class MallocTuningTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform.startswith("linux"), "mallopt es de glibc")
    def test_applies_on_linux(self) -> None:
        with patch.object(platform, "is_android", return_value=False):
            self.assertTrue(platform.return_freed_memory_to_os())

    def test_other_platforms_and_libcs_are_untouched(self) -> None:
        with patch.object(platform.sys, "platform", "win32"), patch("ctypes.CDLL") as cdll:
            self.assertFalse(platform.return_freed_memory_to_os())
            cdll.assert_not_called()
        with (
            patch.object(platform.sys, "platform", "linux"),
            patch.object(platform, "is_android", return_value=False),
            patch("ctypes.CDLL", return_value=object()),
        ):
            self.assertFalse(platform.return_freed_memory_to_os())


if __name__ == "__main__":
    unittest.main()
