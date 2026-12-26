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


class TestBatch2TemporaryFailuresAndExtensions(unittest.TestCase):
    def test_artist_photo_transient_failure_not_cached_as_nonexistent(self) -> None:
        from services import cover_cache, covers

        with tempfile.TemporaryDirectory() as tmp:
            orig_dir, orig_idx, orig_memo = cover_cache.CACHE_DIR, cover_cache.INDEX_JSON, cover_cache._INDEX_MEMO
            cover_cache.CACHE_DIR = Path(tmp)
            cover_cache.INDEX_JSON = Path(tmp) / "index.json"
            cover_cache._INDEX_MEMO = None
            covers._ARTIST_NEGATIVE_CACHE.clear()
            try:
                resolver = covers.CoverResolver()
                # Primera llamada: fallo de red temporal (503/excepción en ambos proveedores)
                fake_session = mock.MagicMock()
                fake_session.get.side_effect = RuntimeError("timeout")
                resolver._session = fake_session
                resolver._owns_session = False
                with mock.patch.object(resolver, "_from_ytmusic_artist", side_effect=lambda _a: (setattr(resolver, "_last_net_error", True), covers.CoverResolution())[1]):
                    self.assertIsNone(resolver.resolve_artist_photo("Transient Artist"))

                # Segunda llamada: la red se recupera y devuelve foto válida
                fake_img = b"\xff\xd8\xff\xe0OK"
                with (
                    mock.patch.object(
                        resolver,
                        "_get_json",
                        return_value={"data": [{"name": "Transient Artist", "nb_fan": 50000, "picture_big": "https://cdn.deezer.com/a.jpg"}]},
                    ),
                    mock.patch.object(resolver, "_get_bytes", return_value=fake_img),
                    mock.patch.object(covers, "normalize_cover", return_value=fake_img),
                ):
                    got = resolver.resolve_artist_photo("Transient Artist")
                    self.assertIsNotNone(got)
            finally:
                cover_cache.CACHE_DIR, cover_cache.INDEX_JSON, cover_cache._INDEX_MEMO = orig_dir, orig_idx, orig_memo
                covers._ARTIST_NEGATIVE_CACHE.clear()

    def test_releases_http_error_not_cached_as_empty(self) -> None:
        from services import releases

        class _Resp:
            def __init__(self, ok: bool, status_code: int, payload: dict) -> None:
                self.ok = ok
                self.status_code = status_code
                self._payload = payload

            def json(self) -> dict:
                return self._payload

        class _Sess:
            def __init__(self, resps: list[_Resp]) -> None:
                self._resps = list(resps)

            def get(self, *_a, **_kw) -> _Resp:
                return self._resps.pop(0)

            def close(self) -> None:
                pass

        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            # Primera llamada: HTTP 503 temporal
            sess_err = _Sess([_Resp(False, 503, {})])
            res1 = releases.fetch_recent_releases(["Daft Punk"], cache_path=cache_path, session=sess_err)
            self.assertEqual(res1, [])
            # No debe haber guardado lista vacía como fresca en disco
            self.assertFalse(cache_path.exists())

    def test_netease_error_code_not_definitive_miss(self) -> None:
        from services import lyrics

        fake_resp = mock.MagicMock()
        fake_resp.status_code = 200
        fake_resp.json.return_value = {"code": -460, "msg": "Cheating"}
        with mock.patch("services.lyrics.requests.get", return_value=fake_resp):
            res, definitive = lyrics._fetch_netease_lyrics("One More Time", "Daft Punk", 320000)
            self.assertIsNone(res)
            self.assertFalse(definitive)

    def test_extension_remote_pool_failure_not_cached_for_full_ttl(self) -> None:
        import httpx
        from core.audio_extensions import parse_extension_manifest
        from services.audio_extensions import ExtensionStreamResolver

        manifest = parse_extension_manifest({
            "schema_version": 1,
            "id": "pool-test",
            "name": "Pool Test",
            "version": "1.0.0",
            "endpoints_url": "https://pool.example.test/list.json",
            "endpoints_ttl_s": 3600,
            "resolve": {"path": "/stream/{id}", "url_path": "url"},
        })
        calls = [0]

        def _handler(_req: httpx.Request) -> httpx.Response:
            calls[0] += 1
            if calls[0] == 1:
                return httpx.Response(503)
            return httpx.Response(200, json=["https://ep1.example.test"])

        resolver = ExtensionStreamResolver()
        with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
            first = resolver._endpoints_for(manifest, client, timeout_s=2.0)
            self.assertEqual(first, [])
            second = resolver._endpoints_for(manifest, client, timeout_s=2.0)
            self.assertEqual(second, ["https://ep1.example.test"])

    def test_cover_warmer_remembers_failed_url_temporarily(self) -> None:
        from services import cover_warmer

        async def _scenario() -> int:
            cover_warmer.stop()
            cover_warmer._done.clear()
            attempts = [0]

            def _fail_cache(_url: str):
                attempts[0] += 1
                return None

            with (
                mock.patch.object(cover_warmer.cover_cache, "cached_path_for_url", return_value=None),
                mock.patch.object(cover_warmer.cover_cache, "ensure_cached", side_effect=_fail_cache),
            ):
                cover_warmer.request("https://cdn.example.test/broken.jpg")
                await asyncio.sleep(0.05)
                # Segundo intento inmediato no debe volver a descargar
                cover_warmer.request("https://cdn.example.test/broken.jpg")
                await asyncio.sleep(0.05)
            cover_warmer.stop()
            return attempts[0]

        self.assertEqual(asyncio.run(_scenario()), 1)

    def test_extension_update_preserves_enabled_and_priority(self) -> None:
        from services.audio_extensions import (
            install_extension_from_file,
            list_installed_extensions,
            set_extension_enabled,
            set_extension_priority,
        )

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"
            mf1 = Path(tmp) / "v1.json"
            mf2 = Path(tmp) / "v2.json"
            base = {
                "schema_version": 1,
                "id": "demo-ext",
                "name": "Demo Ext",
                "version": "1.0.0",
                "endpoints": ["https://demo.example.test"],
                "resolve": {"path": "/stream/{id}", "url_path": "url"},
            }
            mf1.write_text(json.dumps(base), encoding="utf-8")
            mf2.write_text(json.dumps({**base, "version": "1.1.0"}), encoding="utf-8")

            res1 = install_extension_from_file(mf1, base_dir=ext_root)
            self.assertTrue(res1.ok)
            set_extension_enabled("demo-ext", False, base_dir=ext_root)
            set_extension_priority("demo-ext", 5, base_dir=ext_root)

            res2 = install_extension_from_file(mf2, base_dir=ext_root)
            self.assertTrue(res2.ok)
            installed = list_installed_extensions(base_dir=ext_root)
            self.assertEqual(len(installed), 1)
            self.assertEqual(installed[0].version, "1.1.0")
            self.assertFalse(installed[0].enabled)
            self.assertEqual(installed[0].priority, 5)

    def test_opensubsonic_wrong_password_rejected_when_verified(self) -> None:
        import httpx
        from services.audio_extensions import install_opensubsonic_server, list_installed_extensions

        def _handler(_req: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={"subsonic-response": {"status": "failed", "error": {"code": 40, "message": "Wrong username or password"}}},
            )

        with tempfile.TemporaryDirectory() as tmp:
            ext_root = Path(tmp) / "extensions"
            with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
                res = install_opensubsonic_server(
                    endpoint="https://navidrome.example.test",
                    username="santi",
                    password="bad-password",
                    base_dir=ext_root,
                    verify=True,
                    client=client,
                )
            self.assertFalse(res.ok)
            self.assertTrue(res.error)
            self.assertEqual(list_installed_extensions(base_dir=ext_root), [])


class TestBatch3SearchAndMobileManage(unittest.TestCase):
    def test_artist_section_shows_loading_and_discards_stale_response(self) -> None:
        from ui.views import search_detail

        async def _scenario() -> tuple[list[str], list[dict], int]:
            gate = asyncio.Event()
            loading_msgs: list[str] = []
            shown: list[dict] = []

            async def _slow_search(_platform, _query, *, kind="albums", limit=40):
                await gate.wait()
                return [{"id": "a1", "name": "Late Album", "artist": "Daft Punk"}]

            view = SimpleNamespace(
                _detail_title_str="Daft Punk",
                _detail_platform="Spotify",
                _platform="Spotify",
                _detail_albums=[],
                _detail_tracks=[],
                _detail_current={"mode": "artist", "title": "Daft Punk"},
                _detail_stack=[],
                _detail_req_seq=1,
                _detail_loading=False,
                _page_ref=SimpleNamespace(),
                app_state=SimpleNamespace(service=SimpleNamespace(search_catalog=_slow_search)),
                _resolve_catalog_platform=lambda p: p,
                _set_status=lambda _m: None,
                _show_detail_loading=lambda m: loading_msgs.append(m),
                _restore_failed_detail=lambda: None,
                _sort_releases_newest_first=lambda xs: xs,
                _show_artist_section_view=lambda artist, plat, **kw: shown.append({"artist": artist, **kw}),
            )

            task = asyncio.create_task(search_detail._open_artist_section(view, "albums"))
            await asyncio.sleep(0)
            # Debe mostrar indicador de carga de inmediato
            self.assertTrue(loading_msgs)
            # Usuario navega a otro detalle antes de que llegue la respuesta tardía
            view._detail_req_seq += 1
            gate.set()
            await task
            return loading_msgs, shown, len(view._detail_stack)

        loading_msgs, shown, stack_len = asyncio.run(_scenario())
        self.assertTrue(loading_msgs)
        self.assertEqual(shown, [], "La respuesta tardía no debe pisar la vista actual")
        self.assertEqual(stack_len, 0, "No debe ensuciar el historial si se canceló")

    def test_mobile_source_dest_sheet_syncs_playlists_and_explains_empty(self) -> None:
        from ui.mobile.manage_mobile import MobileManageView

        async def _scenario() -> tuple[list[str], list[str]]:
            sync_calls: list[str] = []
            playlists_by_plat: dict[str, list] = {}

            class _FakeLib:
                def get_playlists(self, plat: str):
                    return list(playlists_by_plat.get(plat, []))

            class _FakeState:
                source = "Spotify"
                destination = "YouTube Music"
                tracks = []
                selected = set()
                playlist_name = ""
                transfer_state = None

                def set_source(self, val: str) -> None:
                    self.source = val

                def set_destination(self, val: str) -> None:
                    self.destination = val

            tasks: list[asyncio.Task] = []

            class _FakePage:
                def __init__(self) -> None:
                    self.overlay = []
                    self.width = 400
                    self.opened = None

                def open(self, ctrl) -> None:
                    self.opened = ctrl

                def close(self, _ctrl) -> None:
                    self.opened = None

                def show_dialog(self, dlg) -> None:
                    self.opened = dlg

                def pop_dialog(self) -> None:
                    self.opened = None

                def update(self) -> None:
                    pass

                def run_task(self, fn, *args) -> None:
                    tasks.append(asyncio.create_task(fn(*args)))

            page = _FakePage()
            ui = SimpleNamespace(
                page=page,
                state=_FakeState(),
                library_state=_FakeLib(),
                _content=SimpleNamespace(),
                _id_field=SimpleNamespace(value=""),
                _dst_dd=SimpleNamespace(value="YouTube Music"),
                _set_source_display=lambda _v: None,
                _refresh_playlist_picker=lambda _p: None,
            )
            view = MobileManageView(ui)

            async def _fake_ensure_sync(_lib, plat: str):
                sync_calls.append(plat)

            with (
                mock.patch("ui.dialogs.transfer_helpers.ensure_lib_synced", side_effect=_fake_ensure_sync),
                mock.patch("ui.mobile.manage_mobile.safe_update", lambda _c: None),
            ):
                view.open_source_dest_sheet()
                sheet = page.opened
                # Buscar PopupMenuButton de fuente y simular selección de YouTube Music
                texts: list[str] = []

                def _walk(ctrl) -> None:
                    if ctrl is None:
                        return
                    val = getattr(ctrl, "value", None)
                    if isinstance(val, str) and val:
                        texts.append(val)
                    items = getattr(ctrl, "items", None)
                    if isinstance(items, list) and items:
                        # Elegir YouTube Music si aparece
                        for it in items:
                            if getattr(it, "on_click", None) and "YouTube" in str(getattr(it, "content", "")):
                                it.on_click(None)
                                break
                    for child in (getattr(ctrl, "controls", None) or []):
                        _walk(child)
                    _walk(getattr(ctrl, "content", None))

                # Primero recolectar textos del estado vacío inicial
                def _collect_texts(ctrl, out: list[str]) -> None:
                    if ctrl is None:
                        return
                    val = getattr(ctrl, "value", None)
                    if isinstance(val, str) and val:
                        out.append(val)
                    for child in (getattr(ctrl, "controls", None) or []):
                        _collect_texts(child, out)
                    _collect_texts(getattr(ctrl, "content", None), out)

                initial_texts: list[str] = []
                _collect_texts(sheet, initial_texts)

                # Disparar click en el item de plataforma del primer PopupMenuButton (Fuente)
                def _find_first_popup(ctrl):
                    if ctrl is None:
                        return None
                    if hasattr(ctrl, "items") and isinstance(ctrl.items, list):
                        return ctrl
                    for child in (getattr(ctrl, "controls", None) or []):
                        found = _find_first_popup(child)
                        if found is not None:
                            return found
                    return _find_first_popup(getattr(ctrl, "content", None))

                popup = _find_first_popup(sheet)
                self.assertIsNotNone(popup)
                # Seleccionar la segunda plataforma (YouTube Music)
                popup.items[1].on_click(None)
                if tasks:
                    await asyncio.gather(*tasks)
                after_texts: list[str] = []
                _collect_texts(sheet, after_texts)
                return sync_calls, after_texts

        sync_calls, after_texts = asyncio.run(_scenario())
        self.assertTrue(sync_calls, "Al elegir plataforma en Fuente debe sincronizar playlists")
        from core.i18n import t
        expected_empty = t("manage.sidebar.no_synced_playlists_platform")
        self.assertIn(expected_empty, after_texts)


if __name__ == "__main__":
    unittest.main()
