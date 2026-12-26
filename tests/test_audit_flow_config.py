"""Pruebas de regresión de auditoría fase 2 (Flow, Buscar y Configuración)."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock


class TestBatch1SettingsDialogsNetwork(unittest.TestCase):
    def test_reset_settings_preserves_music_and_download_folders(self) -> None:
        from services import settings_store

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "CONFIG_DIR", Path(tmp)),
                mock.patch.object(settings_store, "_CACHE", None),
                mock.patch.object(settings_store, "_LAST_READ_ERROR", None),
            ):
                settings_store.set_download_dir(str(Path(tmp) / "dl"))
                settings_store.add_local_folder(str(Path(tmp) / "music"))
                settings_store.set_theme("bermellon")
                settings_store.set_volume(0.42)
                settings_store.set_onboarding_done(True)

                settings_store.reset_settings()

                self.assertEqual(settings_store.get_download_dir(), str(Path(tmp) / "dl"))
                self.assertEqual(settings_store.get_local_folders(), [str(Path(tmp) / "music")])
                self.assertTrue(settings_store.get_onboarding_done())
                self.assertEqual(settings_store.get_theme(), "sala")
                self.assertEqual(settings_store.get_volume(), 1.0)

    def test_unused_queue_mode_removed(self) -> None:
        from services import settings_store

        self.assertFalse(hasattr(settings_store, "set_queue_mode"))
        self.assertFalse(hasattr(settings_store, "get_queue_mode"))

    def test_whats_new_open_release_url_uses_open_external(self) -> None:
        from ui.dialogs import whats_new_dialog

        fake_page = SimpleNamespace()
        with mock.patch.object(whats_new_dialog, "open_external") as mock_open:
            whats_new_dialog._open_release_url(fake_page, "1.2.3")
            mock_open.assert_called_once()
            args = mock_open.call_args[0]
            self.assertIs(args[0], fake_page)
            self.assertTrue(args[1].endswith("/releases/tag/v1.2.3"))

    def test_update_dialog_notifies_when_closed_before_completion(self) -> None:
        from services.update_flow import ApplyResult
        from services.updater import Channel
        from ui.dialogs import update_dialog

        tasks: list[asyncio.Task] = []

        class _FakePage:
            def __init__(self) -> None:
                self.overlay = []
                self.updated = False

            def show_dialog(self, dlg) -> None:
                self._dlg = dlg

            def pop_dialog(self) -> None:
                pass

            def update(self) -> None:
                self.updated = True

        async def _scenario() -> list[tuple]:
            page = _FakePage()
            gate = asyncio.Event()
            plan = SimpleNamespace(
                current_version="1.0.0",
                latest_version="1.1.0",
                channel=Channel.PORTABLE,
                channel_label="Portable",
                can_auto_update=True,
                signed=True,
                uses_delta=False,
                effective_download_size=1024,
                needs_elevation=False,
                asset_url="https://example.test/app.zip",
                notes_url="https://example.test/notes",
                instructions="Actualizar",
                install_root=Path(tempfile.gettempdir()),
            )

            async def _fake_download(_plan, *, on_progress=None, cancel_event=None):
                await gate.wait()
                return ApplyResult(ok=True, used_delta=False, installer_started=False)

            notices: list[tuple] = []

            def _fake_notify(_page, message, *, kind="info", **_kw):
                notices.append((message, kind))

            def _spawn(coro):
                t = asyncio.create_task(coro)
                tasks.append(t)
                return t

            with (
                mock.patch.object(update_dialog, "download_and_apply", side_effect=_fake_download),
                mock.patch.object(update_dialog, "notify", side_effect=_fake_notify),
                mock.patch.object(update_dialog, "spawn_task", side_effect=_spawn),
                mock.patch.object(update_dialog, "show_dialog", lambda _p, _d: None),
                mock.patch.object(update_dialog, "close_dialog", lambda _p, _d: None),
                mock.patch.object(update_dialog, "safe_update", lambda _c: None),
            ):
                dlg = update_dialog.open_update_dialog(page, plan)
                assert dlg is not None
                # Pulsar "Actualizar ahora" (segundo botón)
                start_btn = dlg.actions[-1]
                start_btn.on_click(None)
                await asyncio.sleep(0)
                # Cerrar diálogo antes de que termine la descarga
                dlg.on_dismiss(None)
                gate.set()
                await asyncio.gather(*tasks)
            return notices

        notices = asyncio.run(_scenario())
        self.assertTrue(notices, "Debe notificar al usuario al terminar si el diálogo se cerró")
        self.assertTrue(any("1.1.0" in msg for msg, _kind in notices))

    def test_network_metered_visibility_and_linux_refresh(self) -> None:
        from services import network_state

        with (
            mock.patch.object(network_state.sys, "platform", "win32"),
            mock.patch.object(network_state, "is_android", return_value=False),
        ):
            self.assertFalse(network_state.supports_metered_network_detection())

        with (
            mock.patch.object(network_state.sys, "platform", "darwin"),
            mock.patch.object(network_state, "is_android", return_value=False),
        ):
            self.assertFalse(network_state.supports_metered_network_detection())

        with (
            mock.patch.object(network_state.sys, "platform", "linux"),
            mock.patch.object(network_state, "is_android", return_value=False),
        ):
            self.assertTrue(network_state.supports_metered_network_detection())

        # En Linux con nmcli, current_network_state consulta refresh_desktop
        mon = network_state.NetworkMonitor()
        nmcli_out = "GENERAL.TYPE:wifi\nGENERAL.METERED:yes (guessed)\n"
        with (
            mock.patch.object(network_state, "_MONITOR", mon),
            mock.patch.object(network_state.sys, "platform", "linux"),
            mock.patch.object(network_state, "is_android", return_value=False),
            mock.patch.object(network_state.shutil, "which", return_value="/usr/bin/nmcli"),
            mock.patch.object(network_state.subprocess, "check_output", return_value=nmcli_out) as mock_sub,
        ):
            st = network_state.current_network_state()
            self.assertEqual(mock_sub.call_count, 1)
            self.assertTrue(st.metered)
            self.assertEqual(st.transport, "wifi")


if __name__ == "__main__":
    unittest.main()
