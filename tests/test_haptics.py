"""Háptica: vibrador nativo primero, ``HapticFeedback`` de respaldo, preferencia respetada."""

from __future__ import annotations

import asyncio
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft

from ui.components.base import haptic

_ROOT = Path(__file__).resolve().parents[1]


def _page(*, android: bool = True) -> SimpleNamespace:
    tasks: list = []
    return SimpleNamespace(
        platform=ft.PagePlatform.ANDROID if android else ft.PagePlatform.LINUX,
        services=[],
        update=MagicMock(),
        tasks=tasks,
        run_task=lambda coro, *a: tasks.append(coro(*a)),
    )


class HapticRoutingTest(unittest.TestCase):
    def _fire(self, *, native_result=True, native_missing=False, enabled=True, android=True):
        calls: list[str] = []

        class FakeNative:
            async def vibrate(self, kind):
                calls.append(f"native:{kind}")
                if isinstance(native_result, Exception):
                    raise native_result
                return native_result

        class FakeFallback:
            async def medium_impact(self):
                calls.append("fallback:medium")

        module = ModuleType("flet_media3_audio")
        if not native_missing:
            module.NativeHaptics = FakeNative
        page = _page(android=android)
        with (
            patch.dict(sys.modules, {"flet_media3_audio": module}),
            patch("core.platform._android_runtime", False),
            patch("core.platform.os.environ", {}),
            patch("core.platform.sys.platform", "linux"),
            patch.object(ft, "HapticFeedback", FakeFallback),
            patch("services.settings_store.get_haptic_feedback", return_value=enabled),
        ):
            haptic(page, "medium")

            async def _drain() -> None:
                for coro in page.tasks:
                    await coro

            asyncio.run(_drain())
        return calls

    def test_native_only_when_it_vibrates(self) -> None:
        self.assertEqual(self._fire(), ["native:medium"])

    def test_falls_back_when_native_returns_false_or_fails(self) -> None:
        for result in (False, RuntimeError("sin canal")):
            with self.subTest(result=result):
                self.assertEqual(self._fire(native_result=result), ["native:medium", "fallback:medium"])

    def test_falls_back_when_extension_is_unavailable(self) -> None:
        self.assertEqual(self._fire(native_missing=True), ["fallback:medium"])

    def test_disabled_preference_and_desktop_are_noops(self) -> None:
        self.assertEqual(self._fire(enabled=False), [])
        self.assertEqual(self._fire(android=False), [])


class AndroidVibratorPackagingTest(unittest.TestCase):
    def test_permission_and_native_handler_are_present(self) -> None:
        self.assertIn(
            '"android.permission.VIBRATE" = true',
            (_ROOT / "pyproject.toml").read_text(encoding="utf-8"),
        )
        ext = _ROOT / "extensions" / "flet_media3_audio" / "flutter" / "flet_media3_audio"
        plugin = next(ext.rglob("Media3AudioPlugin.kt")).read_text(encoding="utf-8")
        self.assertIn('"vibrate" ->', plugin)

    def test_dart_list_long_press_vibrates_once_and_honours_preference(self) -> None:
        dart = next((_ROOT / "extensions" / "flet_track_list").rglob("track_list.dart")).read_text(encoding="utf-8")
        self.assertIn('if (hapticsEnabled) _vibrate("medium");', dart)
        self.assertEqual(dart.count('_vibrate("medium")'), 1)
        adapter = (_ROOT / "ui" / "views" / "playlist_detail_native.py").read_text(encoding="utf-8")
        self.assertNotIn("haptic(", adapter)


if __name__ == "__main__":
    unittest.main()
