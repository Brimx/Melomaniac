"""Unit tests for Android core platform detection, storage paths, no-ops and session transfer."""

from __future__ import annotations

import asyncio
import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from zipfile import ZipFile

import httpx

from core import platform as core_platform
from engine import download_paths
from services import (
    authentication as auth,
    browser_session,
    desktop_integration,
    ffmpeg_installer,
    mpris_service,
    update_flow,
    updater,
)
from services.mobile import SESSION_CODE_PREFIX, export_session_code, import_session_code


def _clean_android_env() -> dict[str, str]:
    env = dict(os.environ)
    for key in (
        "FLET_APP_STORAGE_DATA",
        "FLET_APP_STORAGE_CACHE",
        "FLET_APP_STORAGE_TEMP",
        "ANDROID_ROOT",
        "MELOMANIAC_CONFIG_DIR",
    ):
        env.pop(key, None)
    return env


class PackagedYtMusicLocalesTest(unittest.TestCase):
    def test_real_catalog_in_zip_for_anonymous_and_authenticated_clients(self) -> None:
        import ytmusicapi

        package = Path(ytmusicapi.__file__).parent
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "ytmusic.zip"
            with ZipFile(archive, "w") as zipped:
                for resource in package.rglob("*"):
                    if resource.is_file() and resource.suffix in (".py", ".mo", ".json"):
                        zipped.write(resource, resource.relative_to(package.parent).as_posix())

            script = """
import sys

sys.path.insert(0, sys.argv[1])
from ytmusicapi import YTMusic
from services.mobile.ytmusic_locales import enable_packaged_ytmusic_locales

try:
    YTMusic(language="es")
except FileNotFoundError:
    pass
else:
    raise AssertionError("Expected regular gettext to fail inside the archive")

enable_packaged_ytmusic_locales()
headers = {
    "Cookie": "__Secure-3PAPISID=fixture",
    "Authorization": "SAPISIDHASH fixture",
    "x-origin": "https://music.youtube.com",
}
for auth in (None, headers):
    assert YTMusic(auth=auth, language="es").lang.gettext("artist") == "artista"
"""
            subprocess.run([sys.executable, "-B", "-c", script, str(archive)], check=True)


class AndroidSessionRestoreTest(unittest.TestCase):
    def test_restoring_rejected_apple_token_preserves_other_settings(self) -> None:
        from services.mobile.auth_webview import save_webview_session

        with tempfile.TemporaryDirectory() as directory, mock.patch.dict(os.environ):
            root = Path(directory)
            with mock.patch.object(auth, "CONFIG_DIR", root), mock.patch.object(auth, "ENV_FILE", root / ".env"):
                auth.write_env_values({"APPLE_MUSIC_USER_TOKEN": "previous", "APPLE_AUTH_BEARER": "first"})
                ok, _, restore = save_webview_session("Apple Music", {"media-user-token": "rejected"})
                self.assertTrue(ok)
                auth.write_env_values({"APPLE_AUTH_BEARER": "updated"})
                restore()
                self.assertEqual(
                    auth.read_env_values(),
                    {"APPLE_MUSIC_USER_TOKEN": "previous", "APPLE_AUTH_BEARER": "updated"},
                )


class CorePlatformTest(unittest.TestCase):
    def tearDown(self) -> None:
        core_platform.set_mobile_preview(False)

    def test_is_android_detection_variants(self) -> None:
        clean = _clean_android_env()
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(
            core_platform.sys, "platform", "linux"
        ):
            self.assertFalse(core_platform.is_android())
            self.assertFalse(core_platform.is_android(SimpleNamespace(platform=SimpleNamespace(value="linux"))))
            self.assertTrue(core_platform.is_android(SimpleNamespace(platform=SimpleNamespace(value="android"))))

        with mock.patch.dict(os.environ, {**clean, "FLET_APP_STORAGE_DATA": "/data/user/0/app/files"}, clear=True):
            self.assertTrue(core_platform.is_android())

        with mock.patch.dict(os.environ, {**clean, "ANDROID_ROOT": "/system"}, clear=True):
            self.assertTrue(core_platform.is_android())

        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(
            core_platform.sys, "platform", "android"
        ):
            self.assertTrue(core_platform.is_android())

    def test_parse_mobile_args(self) -> None:
        self.assertIsNone(core_platform.parse_mobile_args([]))
        self.assertIsNone(core_platform.parse_mobile_args(["--debug"]))
        self.assertEqual(core_platform.parse_mobile_args(["--mobile"]), (390, 844))
        self.assertEqual(core_platform.parse_mobile_args(["--mobile=360x800"]), (360, 800))
        self.assertEqual(core_platform.parse_mobile_args(["--foo", "--mobile=412X915"]), (412, 915))
        self.assertEqual(core_platform.parse_mobile_args(["--mobile=invalid"]), (390, 844))
        self.assertEqual(core_platform.parse_mobile_args(["--mobile=0x800"]), (390, 844))

    def test_mobile_preview_and_is_compact(self) -> None:
        clean = _clean_android_env()
        with mock.patch.dict(os.environ, clean, clear=True), mock.patch.object(
            core_platform.sys, "platform", "linux"
        ):
            self.assertFalse(core_platform.is_mobile_preview())
            self.assertFalse(core_platform.is_compact())
            self.assertFalse(core_platform.is_compact(SimpleNamespace(platform="linux", width=1024)))
            self.assertTrue(core_platform.is_compact(SimpleNamespace(platform="linux", width=480)))
            self.assertFalse(core_platform.is_compact(SimpleNamespace(platform="linux", width=600)))

            core_platform.set_mobile_preview(True)
            self.assertTrue(core_platform.is_mobile_preview())
            self.assertTrue(core_platform.is_compact(SimpleNamespace(platform="linux", width=1280)))

    def test_storage_dir_helpers(self) -> None:
        clean = _clean_android_env()
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertIsNone(core_platform.get_storage_data_dir())
            self.assertIsNone(core_platform.get_storage_cache_dir())
            self.assertIsNone(core_platform.get_storage_temp_dir())

        with mock.patch.dict(
            os.environ,
            {
                **clean,
                "FLET_APP_STORAGE_DATA": "/tmp/melo_data",
                "FLET_APP_STORAGE_CACHE": "/tmp/melo_cache",
                "FLET_APP_STORAGE_TEMP": "/tmp/melo_temp",
            },
            clear=True,
        ):
            self.assertEqual(core_platform.get_storage_data_dir(), Path("/tmp/melo_data"))
            self.assertEqual(core_platform.get_storage_cache_dir(), Path("/tmp/melo_cache"))
            self.assertEqual(core_platform.get_storage_temp_dir(), Path("/tmp/melo_temp"))


class AndroidStoragePathsTest(unittest.TestCase):
    def test_auth_config_and_cache_dirs_on_android(self) -> None:
        clean = _clean_android_env()
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "data"
            cache_dir = Path(tmp) / "cache"
            env = {
                **clean,
                "FLET_APP_STORAGE_DATA": str(data_dir),
                "FLET_APP_STORAGE_CACHE": str(cache_dir),
            }
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(auth._resolve_config_dir(), data_dir / "config")
                self.assertEqual(auth.resolve_cache_dir(), cache_dir)
                self.assertEqual(auth.resolve_cache_dir("covers"), cache_dir / "covers")
                created = auth.ensure_cache_dir("covers")
                self.assertTrue(created.is_dir())

            # Explicit MELOMANIAC_CONFIG_DIR still takes precedence
            override_dir = Path(tmp) / "custom_cfg"
            with mock.patch.dict(
                os.environ,
                {**env, "MELOMANIAC_CONFIG_DIR": str(override_dir)},
                clear=True,
            ):
                self.assertEqual(auth._resolve_config_dir(), override_dir.resolve())

    def test_auth_cache_dir_falls_back_to_config_dir_on_desktop(self) -> None:
        clean = _clean_android_env()
        with mock.patch.dict(os.environ, clean, clear=True):
            self.assertEqual(auth.resolve_cache_dir(), auth.CONFIG_DIR)
            self.assertEqual(auth.resolve_cache_dir("covers"), auth.CONFIG_DIR / "covers")

    def test_download_paths_on_android(self) -> None:
        clean = _clean_android_env()
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp) / "android_data"
            env = {**clean, "FLET_APP_STORAGE_DATA": str(data_dir)}
            with mock.patch.dict(os.environ, env, clear=True):
                resolved = download_paths.resolve_download_dir(create=False)
                self.assertEqual(resolved, data_dir / "downloads")
                self.assertFalse(resolved.exists())

                created = download_paths.resolve_download_dir(create=True)
                self.assertEqual(created, data_dir / "downloads")
                self.assertTrue(created.is_dir())

                with mock.patch.object(download_paths.subprocess, "Popen") as popen_mock:
                    self.assertFalse(download_paths.open_in_file_manager(created))
                    popen_mock.assert_not_called()


class AndroidNoOpServicesTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._env_patch = mock.patch.dict(
            os.environ,
            {**_clean_android_env(), "FLET_APP_STORAGE_DATA": self._tmp.name},
            clear=True,
        )
        self._env_patch.start()

    def tearDown(self) -> None:
        self._env_patch.stop()
        self._tmp.cleanup()

    def test_browser_session_noops_on_android(self) -> None:
        browser_session.clear_cache()
        self.assertEqual(browser_session.detect(), [])
        self.assertEqual(browser_session.read_firefox_cookies(Path(self._tmp.name)), [])
        self.assertEqual(
            browser_session.resolve_browser_launch_command("https://music.youtube.com", "Firefox"),
            (None, None),
        )

    def test_mpris_service_noops_on_android(self) -> None:
        svc = mpris_service.MPRISService()
        self.assertFalse(svc.is_available)
        self.assertFalse(asyncio.run(svc.start()))
        svc.set_current_track("Song", "Artist", img_url="data:image/png;base64,AAAA")
        self.assertIsNone(svc._track)

    def test_desktop_integration_noops_on_android(self) -> None:
        env = desktop_integration.get_runtime_environment()
        self.assertEqual(env.os_name, "android")
        self.assertEqual(env.label, "Android")
        self.assertIsNone(desktop_integration.ensure_icon_installed())
        status = desktop_integration.get_shortcut_status()
        self.assertFalse(status.supported)
        self.assertFalse(status.installed)
        ok_install, _ = desktop_integration.install_shortcut()
        self.assertFalse(ok_install)
        ok_remove, _ = desktop_integration.remove_shortcut()
        self.assertFalse(ok_remove)
        self.assertFalse(desktop_integration.auto_sync_if_installed())

    def test_ffmpeg_installer_noops_on_android(self) -> None:
        self.assertIsNone(ffmpeg_installer.asset_name_for_platform())
        self.assertFalse(ffmpeg_installer.can_auto_install_ffmpeg())
        res = asyncio.run(ffmpeg_installer.install_ffmpeg())
        self.assertFalse(res.ok)
        self.assertIn("Android", res.error)

    def test_updater_and_update_flow_on_android(self) -> None:
        self.assertIs(updater.detect_channel(), updater.Channel.ANDROID)
        self.assertIs(updater.policy_for(updater.Channel.ANDROID), updater.Policy.NOTIFY)
        self.assertFalse(updater.relaunch_app(Path(self._tmp.name)))
        self.assertFalse(updater.requires_elevation(Path(self._tmp.name)))

        apk_url = "https://github.com/Brimx/Melomaniac/releases/download/v9.9.9/Melomaniac-v9.9.9.apk"
        payload = {
            "version": "9.9.9",
            "notes_url": "https://github.com/Brimx/Melomaniac/releases/tag/v9.9.9",
            "platforms": {
                "android-apk": {
                    "url": apk_url,
                    "sha256": "deadbeef",
                    "size": 12345678,
                }
            },
        }

        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, json=payload)

        transport = httpx.MockTransport(handler)
        plan = asyncio.run(
            update_flow.check_update(current_ver="5.3.1", transport=transport)
        )
        self.assertTrue(plan.checked)
        self.assertTrue(plan.has_update)
        self.assertIs(plan.channel, updater.Channel.ANDROID)
        self.assertIs(plan.policy, updater.Policy.NOTIFY)
        self.assertFalse(plan.can_auto_update)
        self.assertFalse(plan.uses_delta)
        self.assertEqual(plan.asset_url, apk_url)

        apply_res = asyncio.run(update_flow.download_and_apply(plan, transport=transport))
        self.assertFalse(apply_res.ok)

    def test_update_flow_android_fallback_to_releases_url(self) -> None:
        payload = {
            "version": "9.9.9",
            "platforms": {},
        }

        transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
        plan = asyncio.run(
            update_flow.check_update(current_ver="5.3.1", transport=transport)
        )
        self.assertTrue(plan.has_update)
        self.assertIs(plan.channel, updater.Channel.ANDROID)
        self.assertEqual(plan.asset_url, "https://github.com/Brimx/Melomaniac/releases/tag/v9.9.9")


class MobileSessionTransferTest(unittest.TestCase):
    def _patch_auth_paths(self, root: Path):
        return mock.patch.multiple(
            auth,
            CONFIG_DIR=root,
            ENV_FILE=root / ".env",
            BROWSER_JSON=root / "browser.json",
            SPOTIFY_COOKIES_JSON=root / "spotify_cookies.json",
        )

    def test_export_and_import_roundtrip_all_platforms_without_logging_secrets(self) -> None:
        yt_cookie = "SAPISID=yt_secret_sapisid_value; SID=yt_secret_sid"
        apple_bearer = "apple_secret_bearer_jwt_12345"
        apple_user_token = "apple_secret_user_token_67890"
        sp_dc = "spotify_secret_sp_dc_token"
        sp_key = "spotify_secret_sp_key_token"

        with tempfile.TemporaryDirectory() as src_tmp, tempfile.TemporaryDirectory() as dst_tmp:
            src_dir = Path(src_tmp) / "config"
            dst_dir = Path(dst_tmp) / "config"

            with self._patch_auth_paths(src_dir):
                auth.write_browser_json(cookie=yt_cookie)
                auth.write_env_values(
                    {
                        "APPLE_AUTH_BEARER": apple_bearer,
                        "APPLE_MUSIC_USER_TOKEN": apple_user_token,
                    }
                )
                auth.write_spotify_cookies("user@example.com", sp_dc, sp_key)

                with self.assertLogs("services.mobile.session_transfer", level="INFO") as export_logs:
                    code = export_session_code()

            self.assertTrue(code.startswith(SESSION_CODE_PREFIX))
            export_log_text = "\n".join(export_logs.output)
            for secret in (yt_cookie, apple_bearer, apple_user_token, sp_dc, sp_key, code):
                self.assertNotIn(secret, export_log_text)

            with self._patch_auth_paths(dst_dir):
                with self.assertLogs("services.mobile.session_transfer", level="INFO") as import_logs:
                    imported = import_session_code(code)

                self.assertEqual(
                    imported,
                    {
                        "YouTube Music": True,
                        "Apple Music": True,
                        "Spotify": True,
                    },
                )
                self.assertEqual(auth.read_browser_json().get("Cookie"), yt_cookie)
                env_vals = auth.read_env_values()
                self.assertEqual(env_vals["APPLE_AUTH_BEARER"], apple_bearer)
                self.assertEqual(env_vals["APPLE_MUSIC_USER_TOKEN"], apple_user_token)
                sp_vals = auth.read_spotify_cookies()
                self.assertEqual(sp_vals["identifier"], "user@example.com")
                self.assertEqual(sp_vals["cookies"]["sp_dc"], sp_dc)
                self.assertEqual(sp_vals["cookies"]["sp_key"], sp_key)

            import_log_text = "\n".join(import_logs.output)
            for secret in (yt_cookie, apple_bearer, apple_user_token, sp_dc, sp_key, code):
                self.assertNotIn(secret, import_log_text)

    def test_selective_export_and_aliases(self) -> None:
        with tempfile.TemporaryDirectory() as src_tmp, tempfile.TemporaryDirectory() as dst_tmp:
            src_dir = Path(src_tmp) / "config"
            dst_dir = Path(dst_tmp) / "config"

            with self._patch_auth_paths(src_dir):
                auth.write_browser_json(cookie="SAPISID=only_yt")
                auth.write_spotify_cookies("u", "dc_val", "key_val")
                code = export_session_code(platforms=["spotify"])

            with self._patch_auth_paths(dst_dir):
                imported = import_session_code(code)
                self.assertEqual(
                    imported,
                    {
                        "YouTube Music": False,
                        "Apple Music": False,
                        "Spotify": True,
                    },
                )
                self.assertFalse((dst_dir / "browser.json").exists())
                self.assertTrue((dst_dir / "spotify_cookies.json").is_file())

    def test_validation_errors(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with self._patch_auth_paths(Path(tmp) / "empty"):
                with self.assertRaises(ValueError):
                    export_session_code()

        for bad_code in (
            "",
            "BADPREFIX:abc",
            "MELO1:",
            "MELO1:!!!not-base64!!!",
            "MELO1:" + base64.urlsafe_b64encode(b"not-zlib").decode("ascii"),
        ):
            with self.assertRaises(ValueError):
                import_session_code(bad_code)

        # Unsupported version
        bad_ver = base64.urlsafe_b64encode(
            zlib.compress(json.dumps({"v": 99, "platforms": {}}).encode("utf-8"))
        ).decode("ascii")
        with self.assertRaises(ValueError):
            import_session_code(f"{SESSION_CODE_PREFIX}{bad_ver}")

        # Oversized payload guard
        huge = base64.urlsafe_b64encode(zlib.compress(b"A" * (300 * 1024))).decode("ascii")
        with self.assertRaises(ValueError):
            import_session_code(f"{SESSION_CODE_PREFIX}{huge}")


class SpotapiOptionalStubsTest(unittest.TestCase):
    def test_spotify_import_leaves_database_backends_unloaded(self) -> None:
        import subprocess
        import sys
        from pathlib import Path

        code = (
            "import sys, services.platforms.spotify as sp; "
            "print(sp.HAS_SPOTIFY, sorted({m.split('.')[0] for m in sys.modules} & {'pymongo', 'redis', 'bson'}))"
        )
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).resolve().parent.parent,
            capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(result.stdout.strip(), "True []", result.stderr)

    def test_stub_missing_spotapi_optionals_injects_only_missing_modules(self) -> None:
        import sys
        from services.platforms import spotify as sp_mod

        fake_modules: dict = {}
        with mock.patch.dict(sys.modules, fake_modules, clear=False):
            for name in (
                "pymongo",
                "redis",
                "readerwriterlock",
                "readerwriterlock.rwlock",
                "websockets",
                "websockets.sync",
                "websockets.sync.client",
                "colorama",
            ):
                sys.modules.pop(name, None)

            with mock.patch.object(sp_mod.importlib.util, "find_spec", return_value=None):
                sp_mod._stub_missing_spotapi_optionals()

            self.assertIn("pymongo", sys.modules)
            self.assertIn("redis", sys.modules)
            self.assertIn("readerwriterlock.rwlock", sys.modules)
            self.assertIn("websockets.sync.client", sys.modules)
            self.assertIn("colorama", sys.modules)
            self.assertTrue(hasattr(sys.modules["readerwriterlock"], "rwlock"))
            self.assertTrue(hasattr(sys.modules["websockets.sync.client"], "connect"))


class MobileAuthWebViewTest(unittest.TestCase):
    def test_extract_and_persist_all_platforms(self) -> None:
        from services import authentication as auth
        from services.mobile.auth_webview import (
            extract_platform_credentials,
            persist_webview_cookies,
        )

        self.assertIsNone(extract_platform_credentials("Spotify", {}))
        self.assertIsNone(extract_platform_credentials("YouTube Music", {"PREF": "1"}))
        self.assertIsNone(extract_platform_credentials("Apple Music", {"foo": "bar"}))

        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td)
            with (
                mock.patch.object(auth, "CONFIG_DIR", cfg),
                mock.patch.object(auth, "BROWSER_JSON", cfg / "browser.json"),
                mock.patch.object(auth, "SPOTIFY_COOKIES_JSON", cfg / "spotify_cookies.json"),
                mock.patch.object(auth, "ENV_FILE", cfg / ".env"),
            ):
                # YouTube Music: persists Cookie header without Authorization/SAPISIDHASH
                ok, _ = persist_webview_cookies(
                    "YouTube Music",
                    {"SAPISID": "sap_test_123", "SID": "sid_abc"},
                )
                self.assertTrue(ok)
                yt_data = json.loads((cfg / "browser.json").read_text(encoding="utf-8"))
                self.assertIn("SAPISID=sap_test_123", yt_data["Cookie"])
                self.assertNotIn("Authorization", yt_data)

                # Spotify: persists sp_dc + sp_key
                ok, _ = persist_webview_cookies(
                    "Spotify",
                    {"sp_dc": "dc_secret", "sp_key": "key_secret"},
                )
                self.assertTrue(ok)
                sp_data = json.loads((cfg / "spotify_cookies.json").read_text(encoding="utf-8"))
                self.assertEqual(sp_data["cookies"]["sp_dc"], "dc_secret")
                self.assertEqual(sp_data["cookies"]["sp_key"], "key_secret")

                # Apple Music: preserves existing APPLE_AUTH_BEARER in .env
                (cfg / ".env").write_text("APPLE_AUTH_BEARER=existing_bearer\n", encoding="utf-8")
                ok, _ = persist_webview_cookies(
                    "Apple Music",
                    {"media-user-token": "mut_token_xyz"},
                )
                self.assertTrue(ok)
                env_txt = (cfg / ".env").read_text(encoding="utf-8")
                self.assertIn("APPLE_AUTH_BEARER=existing_bearer", env_txt)
                self.assertEqual(auth.read_env_values()["APPLE_MUSIC_USER_TOKEN"], "mut_token_xyz")


if __name__ == "__main__":
    unittest.main()
