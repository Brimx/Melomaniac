"""Pruebas unitarias para parse_semver y política de aviso de arranque."""

from __future__ import annotations

import asyncio
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app
from services import settings_store
from services.update_checker import parse_semver
from services.updater import Channel


class ParseSemverTest(unittest.TestCase):
    def test_prerelease_orders_below_stable(self) -> None:
        self.assertLess(parse_semver("4.13.0-rc1"), parse_semver("4.13.0"))
        self.assertLess(parse_semver("4.13.0-beta.1"), parse_semver("4.13.0"))
        self.assertLess(parse_semver("4.13.0-alpha.1"), parse_semver("4.13.0-beta.1"))
        self.assertLess(parse_semver("4.13.0-beta.1"), parse_semver("4.13.0-rc1"))
        self.assertLess(parse_semver("4.13.0-rc1"), parse_semver("4.13.0-rc2"))
        self.assertLess(parse_semver("4.13.0-rc2"), parse_semver("4.13.0-rc10"))
        self.assertLess(parse_semver("4.12.0"), parse_semver("4.13.0-rc1"))

    def test_prefix_and_build_metadata_and_invalid(self) -> None:
        self.assertEqual(parse_semver("v4.13.0"), parse_semver("4.13.0"))
        self.assertEqual(parse_semver("4.13.0+build.42"), parse_semver("4.13.0"))
        self.assertLess(parse_semver("invalid"), parse_semver("0.0.1"))
        self.assertLess(parse_semver(""), parse_semver("0.0.0"))


class StartupUpdateCheckSignatureTest(unittest.TestCase):
    def _run_with_plan(self, plan) -> tuple[bool, mock.MagicMock]:
        page = SimpleNamespace(
            overlay=[],
            show_dialog=mock.MagicMock(),
            update=mock.MagicMock(),
        )
        with tempfile.TemporaryDirectory() as tmp:
            settings_file = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_file),
                mock.patch.object(
                    settings_store,
                    "ensure_config_dir",
                    lambda: settings_file.parent.mkdir(parents=True, exist_ok=True),
                ),
                mock.patch.object(settings_store, "_CACHE", None),
                mock.patch("services.update_flow.check_update", new=mock.AsyncMock(return_value=plan)),
                mock.patch("ui.components.widgets.notify") as mock_notify,
            ):
                settings_store.set_check_updates_on_start(True)
                res = asyncio.run(app.run_startup_update_check(page))
                return res, mock_notify

    def test_release_candidate_is_offered_the_final_version(self) -> None:
        from core import config
        from services.update_checker import parse_semver

        marker = Path(config.__file__).resolve().parents[1] / "resources" / "BUILD_VERSION"
        real = Path.read_text

        def build(text: str) -> str:
            def fake(path, *args, **kwargs):
                return text if path == marker else real(path, *args, **kwargs)
            with mock.patch.object(Path, "read_text", fake):
                return config._build_version()

        candidate = build(f"{config.APP_VERSION}-rc4\n")
        self.assertEqual(candidate, f"{config.APP_VERSION}-rc4")
        self.assertGreater(parse_semver(config.APP_VERSION), parse_semver(candidate))
        # Un archivo de otra versión no debe engañar al paquete.
        self.assertEqual(build("4.0.0-rc1"), config.APP_VERSION)
        self.assertEqual(build(config.APP_VERSION), config.APP_VERSION)

    def test_unsigned_auto_update_channel_does_not_notify(self) -> None:
        for ch in (Channel.TARBALL, Channel.APPIMAGE, Channel.INNO, Channel.PORTABLE):
            plan = SimpleNamespace(
                checked=True,
                has_update=True,
                latest_version="4.13.0",
                signed=False,
                can_auto_update=False,
                channel=ch,
            )
            res, mock_notify = self._run_with_plan(plan)
            self.assertFalse(res, f"canal {ch} sin firma no debe notificar al arranque")
            mock_notify.assert_not_called()

    def test_signed_auto_update_channel_notifies(self) -> None:
        plan = SimpleNamespace(
            checked=True,
            has_update=True,
            latest_version="4.13.0",
            signed=True,
            can_auto_update=True,
            channel=Channel.TARBALL,
        )
        res, mock_notify = self._run_with_plan(plan)
        self.assertTrue(res)
        mock_notify.assert_called_once()
        self.assertEqual(mock_notify.call_args.kwargs.get("action"), "Actualizar")

    def test_manual_channels_notify_even_without_signature(self) -> None:
        for ch in (Channel.AUR, Channel.APT, Channel.SOURCE):
            plan = SimpleNamespace(
                checked=True,
                has_update=True,
                latest_version="4.13.0",
                signed=False,
                can_auto_update=False,
                channel=ch,
            )
            res, mock_notify = self._run_with_plan(plan)
            self.assertTrue(res, f"canal manual {ch} debe seguir notificando")
            mock_notify.assert_called_once()
            self.assertEqual(mock_notify.call_args.kwargs.get("action"), "Ver")


if __name__ == "__main__":
    unittest.main()
