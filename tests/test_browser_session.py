"""Pruebas offline (stdlib) para services.browser_session."""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from services import browser_session, settings_store
from services.browser_session import (
    BrowserProfile,
    compute_sapisidhash,
    read_firefox_cookies,
    resolve_browser_launch_command,
    select_apple_jwt,
)


def _make_jwt(header: dict, payload: dict, sig: str = "c2lnbmF0dXJl") -> str:
    def _b64(obj: dict) -> str:
        raw = json.dumps(obj, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")

    return f"{_b64(header)}.{_b64(payload)}.{sig}"


class TestBrowserSessionOffline(unittest.TestCase):
    def test_sapisidhash_fixed_values(self) -> None:
        ts = 1700000000
        sapisid = "AbCdEfGhIjKlMnOpQrStUvWxYz12345678"
        expected_sha = hashlib.sha1(
            f"{ts} {sapisid} https://music.youtube.com".encode("utf-8")
        ).hexdigest()
        result = compute_sapisidhash(sapisid, ts=ts)
        self.assertEqual(result, f"SAPISIDHASH {ts}_{expected_sha}")

    def test_select_apple_jwt_matches_only_webplaykid_and_ampwebplay(self) -> None:
        jwt_wrong_kid = _make_jwt(
            {"alg": "ES256", "kid": "LT2ZDZSXNQ"},
            {"iss": "AMPWebPlay", "iat": 1700000000},
        )
        jwt_wrong_iss = _make_jwt(
            {"alg": "ES256", "kid": "WebPlayKid"},
            {"iss": "5IKPP2IECQ", "iat": 1700000000},
        )
        jwt_valid = _make_jwt(
            {"alg": "ES256", "kid": "WebPlayKid"},
            {"iss": "AMPWebPlay", "iat": 1700000000},
        )

        bundle_with_valid = f'const a="{jwt_wrong_kid}"; const b="{jwt_valid}"; const c="{jwt_wrong_iss}";'
        self.assertEqual(select_apple_jwt(bundle_with_valid), jwt_valid)

        bundle_without_valid = f'const a="{jwt_wrong_kid}"; const c="{jwt_wrong_iss}";'
        self.assertIsNone(select_apple_jwt(bundle_without_valid))

    def test_firefox_reader_filters_wal_and_cleans_temp_files(self) -> None:
        shm_root = Path("/dev/shm") if Path("/dev/shm").is_dir() else Path(tempfile.gettempdir())
        before_temp = set(shm_root.glob("melo_ff_*"))

        with tempfile.TemporaryDirectory() as prof_dir_str:
            prof_dir = Path(prof_dir_str)
            db_path = prof_dir / "cookies.sqlite"

            conn = sqlite3.connect(str(db_path))
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute(
                    """
                    CREATE TABLE moz_cookies (
                        id INTEGER PRIMARY KEY,
                        originAttributes TEXT NOT NULL,
                        name TEXT NOT NULL,
                        value TEXT NOT NULL,
                        host TEXT NOT NULL
                    )
                    """
                )
                # 1. Cookie permitida en contenedor por defecto
                conn.execute(
                    "INSERT INTO moz_cookies (originAttributes, name, value, host) VALUES ('', 'SAPISID', 'sapisid_main', '.youtube.com')"
                )
                # 2. Cookie en otro contenedor (originAttributes != '') -> debe filtrarse
                conn.execute(
                    "INSERT INTO moz_cookies (originAttributes, name, value, host) VALUES ('^userContextId=1', 'SAPISID', 'sapisid_container', '.youtube.com')"
                )
                # 3. Cookie con nombre NO permitido -> debe filtrarse
                conn.execute(
                    "INSERT INTO moz_cookies (originAttributes, name, value, host) VALUES ('', 'PREF', 'pref_ignored', '.youtube.com')"
                )
                conn.commit()
                # Forzar checkpoint inicial y luego insertar una fila que quede SOLO en el WAL
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                conn.execute("PRAGMA wal_autocheckpoint=0;")
                conn.execute(
                    "INSERT INTO moz_cookies (originAttributes, name, value, host) VALUES ('', 'sp_dc', 'wal_only_sp_dc', '.spotify.com')"
                )
                conn.commit()

                wal_file = prof_dir / "cookies.sqlite-wal"
                self.assertTrue(wal_file.exists() and wal_file.stat().st_size > 0)

                # Leer mientras la conexión original sigue abierta con la fila en el WAL
                rows = read_firefox_cookies(prof_dir)
            finally:
                conn.close()

        after_temp = set(shm_root.glob("melo_ff_*"))
        self.assertEqual(before_temp, after_temp, "No deben quedar directorios temporales melo_ff_*")

        by_name = {name: (host, val) for host, name, val in rows}
        self.assertIn("SAPISID", by_name)
        self.assertEqual(by_name["SAPISID"], (".youtube.com", "sapisid_main"))
        self.assertIn("sp_dc", by_name)
        self.assertEqual(by_name["sp_dc"], (".spotify.com", "wal_only_sp_dc"))
        self.assertNotIn("PREF", by_name)
        self.assertEqual(len(rows), 2)


class TestPreferredBrowserAndLaunch(unittest.TestCase):
    def _with_temp_settings(self, fn) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            settings_path = Path(tmp) / "settings.json"
            with (
                mock.patch.object(settings_store, "SETTINGS_JSON", settings_path),
                mock.patch.object(settings_store, "ensure_config_dir", lambda: None),
                mock.patch.object(settings_store, "_CACHE", None),
            ):
                fn()

    def test_settings_per_platform_override_and_auto_exception(self) -> None:
        def _run() -> None:
            settings_store.set_preferred_browser("Firefox · default-release")
            self.assertEqual(
                settings_store.get_effective_preferred_browser("YouTube Music"),
                "Firefox · default-release",
            )
            settings_store.set_preferred_browser("Brave · Default", platform="YouTube Music")
            settings_store.set_preferred_browser("__auto__", platform="Spotify")

            self.assertEqual(
                settings_store.get_effective_preferred_browser("YouTube Music"),
                "Brave · Default",
            )
            self.assertEqual(
                settings_store.get_effective_preferred_browser("Apple Music"),
                "Firefox · default-release",
            )
            self.assertEqual(
                settings_store.get_effective_preferred_browser("Spotify"),
                "",
            )

            settings_store.set_preferred_browser("__global__", platform="YouTube Music")
            self.assertEqual(
                settings_store.get_effective_preferred_browser("YouTube Music"),
                "Firefox · default-release",
            )

        self._with_temp_settings(_run)

    def test_order_candidates_strict_when_installed_fallback_when_missing(self) -> None:
        from unittest import mock

        brave = BrowserProfile("chromium", "brave", "Brave · Default", Path("/tmp/brave"), "Default")
        firefox = BrowserProfile("firefox", "firefox", "Firefox · default-release", Path("/tmp/ff"), "default")
        items = [("Firefox · default-release", {"k": "ff"})]

        def _run() -> None:
            # Brave instalado, pero sin sesión para esta plataforma → estricto (no cae a Firefox)
            with mock.patch.object(browser_session, "detect", return_value=[brave, firefox]):
                res = list(browser_session._order_candidates(items, "Brave · Default", platform="YouTube Music"))
                self.assertEqual(res, [])

            # Brave guardado ya no está instalado/detectado → fallback al resto
            with mock.patch.object(browser_session, "detect", return_value=[firefox]):
                res = list(browser_session._order_candidates(items, "Brave · Default", platform="YouTube Music"))
                self.assertEqual(res, [("Firefox · default-release", {"k": "ff"})])

            # Excepción __auto__ ignora global y devuelve todos
            settings_store.set_preferred_browser("Brave · Default")
            with mock.patch.object(browser_session, "detect", return_value=[brave, firefox]):
                res = list(browser_session._order_candidates(items, "__auto__", platform="YouTube Music"))
                self.assertEqual(res, [("Firefox · default-release", {"k": "ff"})])

        self._with_temp_settings(_run)

    def test_apple_candidates_honors_saved_preferred_browser(self) -> None:
        from unittest import mock

        brave = BrowserProfile("chromium", "brave", "Brave · Default", Path("/tmp/brave"), "Default")
        firefox = BrowserProfile("firefox", "firefox", "Firefox · default-release", Path("/tmp/ff"), "default")

        def _fake_cookies(prof: BrowserProfile):
            if prof.browser == "firefox":
                return [(".music.apple.com", "media-user-token", "ff_tok")]
            return [(".music.apple.com", "media-user-token", "brave_tok")]

        def _run() -> None:
            settings_store.set_preferred_browser("Brave · Default")
            with (
                mock.patch.object(browser_session, "detect", return_value=[firefox, brave]),
                mock.patch.object(browser_session, "_profile_cookies", side_effect=_fake_cookies),
                mock.patch.object(browser_session, "derive_apple_public_bearer", return_value="jwt_bearer"),
                mock.patch.object(browser_session, "read_env_values", return_value={}),
            ):
                cands = list(browser_session.apple_candidates(None))
                self.assertEqual(len(cands), 1)
                self.assertEqual(cands[0][0], "Brave · Default")
                self.assertEqual(cands[0][1]["user_token"], "brave_tok")

        self._with_temp_settings(_run)

    def test_resolve_browser_launch_command_and_fallback(self) -> None:
        from unittest import mock

        brave = BrowserProfile("chromium", "brave", "Brave · Default", Path("/tmp/brave"), "Default")

        def _run() -> None:
            with (
                mock.patch.object(browser_session, "detect", return_value=[brave]),
                mock.patch.object(browser_session, "_find_browser_executable", return_value="/usr/bin/brave-browser"),
                mock.patch.object(browser_session.sys, "platform", "linux"),
            ):
                cmd, label = resolve_browser_launch_command("https://music.youtube.com", "Brave · Default")
                self.assertEqual(label, "Brave · Default")
                self.assertEqual(
                    cmd,
                    ["/usr/bin/brave-browser", "--profile-directory=Default", "https://music.youtube.com"],
                )

            # Navegador no instalado → devuelve (None, etiqueta) para activar fallback
            with (
                mock.patch.object(browser_session, "detect", return_value=[brave]),
                mock.patch.object(browser_session, "_find_browser_executable", return_value=None),
            ):
                cmd, label = resolve_browser_launch_command("https://music.youtube.com", "Brave · Default")
                self.assertIsNone(cmd)
                self.assertEqual(label, "Brave · Default")

            # Modo automático → (None, None)
            cmd, label = resolve_browser_launch_command("https://music.youtube.com", "__auto__")
            self.assertEqual((cmd, label), (None, None))

        self._with_temp_settings(_run)

    def test_config_wizard_apply_save_persists_per_platform_sources(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from unittest import mock
        from ui.setup.config_wizard import ConfigWizard

        def _run() -> None:
            wiz = ConfigWizard.__new__(ConfigWizard)
            wiz._yt_fields = {}
            wiz._am_fields = {}
            wiz._sp_fields = {}
            wiz._source_dropdowns = {
                "YouTube Music": SimpleNamespace(value="Brave · Default"),
                "Apple Music": SimpleNamespace(value="__global__"),
                "Spotify": SimpleNamespace(value="__auto__"),
            }
            settings_store.set_preferred_browser("Firefox · default-release")
            vals = wiz._collect_form_values()
            with mock.patch("ui.setup.config_wizard.write_browser_json"), \
                 mock.patch("ui.setup.config_wizard.write_env_values"), \
                 mock.patch("ui.setup.config_wizard.write_spotify_cookies"):
                wiz._apply_save(vals)

            self.assertEqual(settings_store.get_effective_preferred_browser("YouTube Music"), "Brave · Default")
            self.assertEqual(settings_store.get_effective_preferred_browser("Apple Music"), "Firefox · default-release")
            self.assertEqual(settings_store.get_effective_preferred_browser("Spotify"), "")

        self._with_temp_settings(_run)


class TestWindowsDiscoveryAndPublicPlaylists(unittest.TestCase):
    def tearDown(self) -> None:
        browser_session.clear_cache()

    def test_discover_firefox_profiles_on_windows_roaming_and_msix(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            roaming = base / "Roaming"
            local = base / "Local"
            ff_prof = roaming / "Mozilla" / "Firefox" / "Profiles" / "abcd1234.default-release"
            ff_prof.mkdir(parents=True)
            (ff_prof / "cookies.sqlite").write_bytes(b"sqlite")

            msix_prof = (
                local
                / "Packages"
                / "Mozilla.Firefox_n80bbvh6b1yt2"
                / "LocalCache"
                / "Roaming"
                / "Mozilla"
                / "Firefox"
                / "Profiles"
                / "efgh5678.default-esr"
            )
            msix_prof.mkdir(parents=True)
            (msix_prof / "cookies.sqlite").write_bytes(b"sqlite")

            env_patch = {"APPDATA": str(roaming), "LOCALAPPDATA": str(local)}
            with (
                mock.patch.object(browser_session.sys, "platform", "win32"),
                mock.patch.dict(browser_session.os.environ, env_patch, clear=False),
            ):
                found = [prof for _, prof in browser_session._discover_firefox_profiles()]

            labels = {p.label for p in found}
            self.assertIn("Firefox · default-release", labels)
            self.assertIn("Firefox · default-esr", labels)

    def test_chromium_read_error_diagnostics_lock_and_dpapi(self) -> None:
        from unittest import mock

        edge = BrowserProfile("chromium", "edge", "Edge · Default", Path("/tmp/edge"), "Default")
        browser_session.clear_cache()

        with mock.patch(
            "yt_dlp.cookies.extract_cookies_from_browser",
            side_effect=RuntimeError("Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271"),
        ):
            self.assertEqual(browser_session._read_chromium_cookies(edge), [])
            note = browser_session.browser_diagnostic_note("Edge · Default")
            self.assertIn("Edge · Default", note)
            self.assertIn("bloqueado", note)
            self.assertEqual(browser_session.browser_diagnostic_note(), note)
            self.assertEqual(browser_session.browser_diagnostic_note("Firefox · default-release"), "")
            self.assertEqual(browser_session.browser_diagnostic_note("config/browser.json"), "")

        with mock.patch(
            "yt_dlp.cookies.extract_cookies_from_browser",
            side_effect=RuntimeError("Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927"),
        ):
            self.assertEqual(browser_session._read_chromium_cookies(edge), [])
            note = browser_session.browser_diagnostic_note("Edge · Default")
            self.assertIn("App-Bound/DPAPI", note)

        browser_session.clear_cache()
        self.assertEqual(browser_session.browser_read_errors(), {})

    def test_chromium_retries_linux_keyring_for_youtube_session(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch
        from unittest import mock

        for browser_id, label, root in (
            ("brave", "Brave · Profile 1", Path("/tmp/brave")),
            ("chrome", "Chrome · Default", Path("/tmp/chrome")),
        ):
            prof = BrowserProfile("chromium", browser_id, label, root, label.split("· ")[1])
            self.addCleanup(browser_session.clear_cache)
            browser_session.clear_cache()

            def extract(browser, profile, logger, *, keyring=None):
                if keyring is None:
                    logger.warning("cannot decrypt v11 cookies: no key found", only_once=True)
                    return []
                self.assertEqual(keyring, "GNOMEKEYRING")
                return [SimpleNamespace(domain=".youtube.com", name="SAPISID", value="synthetic")]

            with mock.patch.object(browser_session.sys, "platform", "linux"), \
                 mock.patch.object(browser_session, "is_android", return_value=False), \
                 mock.patch.object(browser_session, "detect", return_value=[prof]), \
                 mock.patch.object(browser_session, "read_browser_json", return_value={}), \
                 mock.patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=extract) as reader:
                candidates = list(browser_session.youtube_candidates(prof.label))

            self.assertEqual([lbl for lbl, _ in candidates], [prof.label])
            self.assertEqual(reader.call_count, 2)
            self.assertEqual(reader.call_args.args[:2], (browser_id, str(prof.root / prof.profile)))
            self.assertEqual(browser_session.browser_diagnostic_note(prof.label), "")

    def test_chromium_logs_missing_secret_service_as_safe_diagnostic(self) -> None:
        from unittest import mock

        brave = BrowserProfile("chromium", "brave", "Brave · Default", Path("/tmp/brave"), "Default")
        self.addCleanup(browser_session.clear_cache)
        browser_session.clear_cache()

        def extract(browser, profile, logger, *, keyring=None):
            logger.error("secretstorage not available (private path)")
            return []

        with mock.patch.object(browser_session, "is_android", return_value=False), \
             mock.patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=extract) as reader:
            self.assertEqual(browser_session._read_chromium_cookies(brave), [])

        tried = [call.kwargs.get("keyring") for call in reader.call_args_list]
        self.assertEqual(len(tried), len(set(tried)))
        note = browser_session.browser_diagnostic_note(brave.label)
        self.assertIn("llavero", note)
        self.assertNotIn("private path", note)

    def test_youtube_public_playlist_works_without_session_but_lm_requires_it(self) -> None:
        from unittest import mock
        from services.platforms import youtube as yt_mod

        client = yt_mod.YouTubeClient()
        fake_ytm = mock.MagicMock()
        fake_ytm.get_playlist.return_value = {
            "title": "Public Mix",
            "description": "Desc",
            "tracks": [
                {
                    "videoId": "vid1",
                    "title": "Song 1",
                    "artists": [{"name": "Artist 1"}],
                    "album": {"name": "Album 1"},
                    "duration": "3:10",
                    "thumbnails": [{"url": "https://img/1.jpg"}],
                }
            ],
        }

        with (
            mock.patch.object(client, "_sync_init_youtube", return_value=False),
            mock.patch.object(yt_mod, "HAS_YTMUSIC", True),
            mock.patch.object(yt_mod, "YTMusic", return_value=fake_ytm) as ytm_cls,
        ):
            meta, tracks = client._sync_fetch_youtube("PLpublic123", None)
            self.assertEqual(meta.name, "Public Mix")
            self.assertEqual(len(tracks), 1)
            self.assertEqual(tracks[0].id, "vid1")
            ytm_cls.assert_called_once_with(requests_session=client._yt_http_session)

            with self.assertRaises(RuntimeError):
                client._sync_fetch_youtube("LM", None)

    def test_youtube_retries_anonymously_once_on_expired_session(self) -> None:
        from unittest import mock
        from services.platforms import youtube as yt_mod

        client = yt_mod.YouTubeClient()
        self.addCleanup(client.cleanup)
        client._ytm = mock.Mock()
        client._ytm.get_playlist.side_effect = RuntimeError("HTTP 401 Unauthorized")

        with mock.patch.object(yt_mod, "YTMusic") as constructor:
            anonymous = constructor.return_value
            anonymous.get_playlist.return_value = {"title": "Public Mix", "tracks": []}
            meta, _ = client.fetch_playlist("PLpublic123", None)
            self.assertEqual(meta.name, "Public Mix")
            constructor.assert_called_once_with(requests_session=client._yt_http_session)
            anonymous.get_playlist.assert_called_once_with("PLpublic123", limit=None)

            with self.assertRaisesRegex(RuntimeError, "401"):
                client.fetch_playlist("VLLM", None)
            self.assertEqual(constructor.call_count, 1)

    def test_apple_public_bearer_can_retry_after_timeout(self) -> None:
        from unittest import mock
        import httpx

        browser_session.clear_cache()
        token = _make_jwt({"kid": "WebPlayKid"}, {"iss": "AMPWebPlay"})
        with (
            mock.patch.object(browser_session, "read_env_values", return_value={}),
            mock.patch.object(browser_session.httpx, "Client") as constructor,
        ):
            http = constructor.return_value.__enter__.return_value
            http.get.side_effect = [
                httpx.ConnectTimeout("offline"),
                httpx.Response(200, text='<script src="/assets/music.js"></script>'),
                httpx.Response(200, text=token),
            ]
            self.assertIsNone(browser_session.derive_apple_public_bearer())
            self.assertEqual(browser_session.derive_apple_public_bearer(), token)
            self.assertEqual(browser_session.derive_apple_public_bearer(), token)
            self.assertEqual(http.get.call_count, 3)

    def test_apple_public_bearer_ignores_expired_env_token(self) -> None:
        from unittest import mock
        import httpx
        import time

        browser_session.clear_cache()
        expired = _make_jwt(
            {"kid": "WebPlayKid"},
            {"iss": "AMPWebPlay", "exp": int(time.time()) - 60},
        )
        fresh = _make_jwt(
            {"kid": "WebPlayKid"},
            {"iss": "AMPWebPlay", "exp": int(time.time()) + 3600},
        )
        with (
            mock.patch.object(
                browser_session, "read_env_values",
                return_value={"APPLE_AUTH_BEARER": expired},
            ),
            mock.patch.object(browser_session.httpx, "Client") as constructor,
        ):
            http = constructor.return_value.__enter__.return_value
            http.get.side_effect = [
                httpx.Response(200, text='<script src="/assets/music.js"></script>'),
                httpx.Response(200, text=fresh),
            ]
            self.assertEqual(browser_session.derive_apple_public_bearer(), fresh)

    def test_apple_public_bearer_uses_valid_env_token_without_fetching_bundle(self) -> None:
        from unittest import mock
        import time

        browser_session.clear_cache()
        valid = _make_jwt(
            {"kid": "WebPlayKid"},
            {"iss": "AMPWebPlay", "exp": int(time.time()) + 3600},
        )
        with (
            mock.patch.object(
                browser_session, "read_env_values",
                return_value={"APPLE_AUTH_BEARER": valid},
            ),
            mock.patch.object(browser_session.httpx, "Client") as constructor,
        ):
            self.assertEqual(browser_session.derive_apple_public_bearer(), valid)
            constructor.assert_not_called()

    def test_apple_candidates_replaces_expired_env_bearer_with_fresh(self) -> None:
        from unittest import mock
        import time

        browser_session.clear_cache()
        expired = _make_jwt(
            {"kid": "WebPlayKid"},
            {"iss": "AMPWebPlay", "exp": int(time.time()) - 60},
        )
        firefox = BrowserProfile("firefox", "firefox", "Firefox · default-release", Path("/tmp/ff"), "default")
        with (
            mock.patch.object(browser_session, "detect", return_value=[firefox]),
            mock.patch.object(
                browser_session, "_profile_cookies",
                return_value=[(".music.apple.com", "media-user-token", "ff_tok")],
            ),
            mock.patch.object(
                browser_session, "read_env_values",
                return_value={"APPLE_AUTH_BEARER": expired},
            ),
            mock.patch.object(
                browser_session, "derive_apple_public_bearer",
                return_value="fresh_bundle_bearer",
            ) as derive,
        ):
            cands = list(browser_session.apple_candidates(None))
        self.assertEqual(len(cands), 1)
        self.assertEqual(cands[0][1]["bearer"], "fresh_bundle_bearer")
        self.assertEqual(cands[0][1]["user_token"], "ff_tok")
        derive.assert_called_once_with()

    def test_apple_public_catalog_playlist_uses_public_bearer_without_session(self) -> None:
        from unittest import mock
        from services.platforms import apple as am_mod

        fake_http = mock.MagicMock()
        resp = mock.MagicMock()
        resp.status_code = 200
        resp.is_success = True
        resp.json.return_value = {
            "data": [
                {
                    "id": "pl.pub1",
                    "attributes": {"name": "Apple Public", "description": {"standard": "Public desc"}},
                    "relationships": {
                        "tracks": {
                            "meta": {"total": 1},
                            "data": [
                                {
                                    "id": "101",
                                    "attributes": {
                                        "name": "Track A",
                                        "artistName": "Artist A",
                                        "albumName": "Album A",
                                        "durationInMillis": 180000,
                                    },
                                }
                            ],
                        }
                    },
                }
            ]
        }
        fake_http.get.return_value = resp

        client = am_mod.AppleClient(http_session=fake_http)
        with (
            mock.patch.object(client, "_sync_init_apple", return_value=False) as init,
            mock.patch.object(browser_session, "derive_apple_public_bearer", return_value="pub_jwt"),
        ):
            progress = mock.Mock()
            meta, tracks = client.fetch_playlist("pl.pub1", progress, storefront="jp")
            self.assertEqual(meta.name, "Apple Public")
            self.assertEqual([track.id for track in tracks], ["101"])
            self.assertEqual(client._am_headers, {})
            fake_http.get.assert_called_once_with(
                f"{am_mod.APPLE_API_BASE}/catalog/jp/playlists/pl.pub1",
                params={"include": "tracks"},
                timeout=10,
                headers=client._am_public_headers,
            )
            self.assertEqual(fake_http.get.call_args.kwargs["headers"]["Authorization"], "Bearer pub_jwt")
            progress.assert_called_once_with(1, 1, "Apple Public")

            # Una página corta no demuestra que el catálogo esté completo.
            tracks_rel = resp.json.return_value["data"][0]["relationships"]["tracks"]
            del tracks_rel["meta"]
            fake_http.get.reset_mock()
            fake_http.get.side_effect = [resp, mock.Mock(status_code=200, json=lambda: {"data": tracks_rel["data"]})]
            _, tracks = client.fetch_playlist("pl.pub1", None)
            self.assertEqual([track.id for track in tracks], ["101"])
            self.assertEqual(
                [call.args[0] for call in fake_http.get.call_args_list],
                [
                    f"{am_mod.APPLE_API_BASE}/catalog/us/playlists/pl.pub1",
                    f"{am_mod.APPLE_API_BASE}/catalog/us/playlists/pl.pub1/tracks",
                ],
            )
            init.assert_not_called()
            # Playlist privada de biblioteca (p.*) sigue exigiendo sesión
            with self.assertRaises(am_mod.AppleAuthError):
                client._sync_fetch_apple("p.private1", None)
            init.assert_called_once_with()


def _sapisid_cookie():
    from types import SimpleNamespace

    return SimpleNamespace(domain=".youtube.com", name="SAPISID", value="synthetic")


class TestFlatpakAndKeyringRecovery(unittest.TestCase):
    def setUp(self) -> None:
        from unittest import mock

        browser_session.clear_cache()
        self.addCleanup(browser_session.clear_cache)
        for patcher in (
            mock.patch.object(browser_session.sys, "platform", "linux"),
            mock.patch.object(browser_session, "is_android", return_value=False),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.brave = BrowserProfile(
            "chromium", "brave", "Brave · Default", Path("/tmp/melo-test-brave"), "Default"
        )

    def test_discovers_flatpak_profiles_and_launches_them_with_flatpak(self) -> None:
        from unittest import mock

        with tempfile.TemporaryDirectory() as home:
            app = Path(home) / ".var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser"
            (app / "Default" / "Network").mkdir(parents=True)
            (app / "Default" / "Network" / "Cookies").write_bytes(b"sqlite")
            (Path(home) / ".var/app/com.google.Chrome").mkdir(parents=True)
            with mock.patch.dict(browser_session.os.environ, {"HOME": home}, clear=False):
                browser_session.os.environ.pop("XDG_CONFIG_HOME", None)
                profiles = browser_session.detect()
                unsupported = browser_session.unsupported_browsers()

            self.assertEqual([p.label for p in profiles], ["Brave (Flatpak) · Default"])
            self.assertEqual(profiles[0].root, app)
            self.assertEqual(unsupported, [])

            with mock.patch.object(browser_session, "detect", return_value=profiles), \
                 mock.patch.object(browser_session.shutil, "which", return_value="/usr/bin/flatpak"):
                cmd, label = resolve_browser_launch_command(
                    "https://music.youtube.com", "Brave (Flatpak) · Default"
                )
        self.assertEqual(label, "Brave (Flatpak) · Default")
        self.assertEqual(
            cmd,
            ["/usr/bin/flatpak", "run", "com.brave.Browser",
             "--profile-directory=Default", "https://music.youtube.com"],
        )
        self.assertFalse(browser_session._source_matches("Opera (Flatpak)", "Opera"))

    def test_locked_keyring_is_read_again_after_cooldown_without_clear_cache(self) -> None:
        from unittest import mock

        state = {"locked": True, "now": 100.0}
        calls: list = []

        def extract(browser, profile, logger, *, keyring=None):
            calls.append(keyring)
            if state["locked"]:
                raise RuntimeError("Item is locked!")
            return [_sapisid_cookie()]

        with mock.patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=extract), \
             mock.patch.object(browser_session.time, "monotonic", side_effect=lambda: state["now"]):
            self.assertEqual(browser_session._profile_cookies(self.brave), [])
            self.assertIn("bloqueado", browser_session.browser_diagnostic_note(self.brave.label))
            attempts = len(calls)
            self.assertEqual(len(calls), len(set(calls)), "ningún backend se repite")

            state["locked"] = False
            self.assertEqual(browser_session._profile_cookies(self.brave), [])
            self.assertEqual(len(calls), attempts, "dentro del cooldown no se relee")

            state["now"] += 21.0
            self.assertEqual(len(browser_session._profile_cookies(self.brave)), 1)
            self.assertEqual(browser_session.browser_diagnostic_note(self.brave.label), "")
            browser_session._profile_cookies(self.brave)
        self.assertEqual(len(calls), attempts + 1)

    def test_kde_retries_kwallet_first(self) -> None:
        from unittest import mock

        calls: list = []

        def extract(browser, profile, logger, *, keyring=None):
            calls.append(keyring)
            if keyring is None:
                logger.warning("cannot decrypt v11 cookies: no key found", only_once=True)
                return []
            return [_sapisid_cookie()] if keyring == "KWALLET5" else []

        env = {"XDG_CURRENT_DESKTOP": "KDE", "KDE_SESSION_VERSION": "4"}
        with mock.patch.dict(browser_session.os.environ, env), \
             mock.patch("yt_dlp.cookies._choose_linux_keyring") as chosen, \
             mock.patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=extract):
            chosen.return_value.name = "BASICTEXT"
            rows = browser_session._read_chromium_cookies(self.brave)

        self.assertEqual(len(rows), 1)
        self.assertEqual(calls, [None, "KWALLET6", "KWALLET5"])
        self.assertEqual(browser_session.browser_read_errors(), {})

    def test_v12_and_missing_kwallet_query_diagnostics(self) -> None:
        from unittest import mock

        def v12(browser, profile, logger):
            logger.warning('unknown cookie version: "b\'v12\'"', only_once=True)
            return []

        with mock.patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=v12) as reader:
            self.assertEqual(browser_session._read_chromium_cookies(self.brave), [])
        reader.assert_called_once()
        self.assertIn("Firefox", browser_session.browser_diagnostic_note(self.brave.label))

        def no_tool(browser, profile, logger, *, keyring=None):
            logger.error("kwallet-query command not found. KWallet ...")
            logger.warning("failed to decrypt cookie (AES-CBC). Possibly the key is wrong?")
            return []

        with mock.patch.dict(browser_session.os.environ, {"XDG_CURRENT_DESKTOP": "KDE"}), \
             mock.patch("yt_dlp.cookies.extract_cookies_from_browser", side_effect=no_tool):
            browser_session._read_chromium_cookies(self.brave)
        self.assertIn("kwallet-query", browser_session.browser_diagnostic_note(self.brave.label))


class TestRejectedYouTubeSession(unittest.TestCase):
    def setUp(self) -> None:
        from unittest import mock
        from services.authentication import SessionRejectedError
        from services.platforms import youtube as yt_mod

        self.client = yt_mod.YouTubeClient()
        self.addCleanup(self.client.cleanup)
        self.rejected = SessionRejectedError("Sign in required")
        patches = {
            "candidates": mock.patch.object(
                browser_session, "youtube_candidates",
                side_effect=lambda _pref: iter([("Brave · Default", {"Cookie": "x"})]),
            ),
            "invalidate": mock.patch.object(browser_session, "invalidate_cookies"),
            "ytmusic": mock.patch.object(yt_mod, "YTMusic"),
            "has": mock.patch.object(yt_mod, "HAS_YTMUSIC", True),
        }
        self.mocks = {}
        for name, patcher in patches.items():
            self.mocks[name] = patcher.start()
            self.addCleanup(patcher.stop)

    def test_init_rereads_cookies_and_retries_once(self) -> None:
        with mock_library(self.client, [self.rejected, []]) as library:
            self.assertTrue(self.client._sync_init_youtube())
        self.assertEqual(library.call_count, 2)
        self.mocks["invalidate"].assert_called_once()

        self.mocks["invalidate"].reset_mock()
        with mock_library(self.client, [self.rejected] * 5) as library:
            self.assertFalse(self.client._sync_init_youtube())
        self.assertEqual(library.call_count, 2)
        self.mocks["invalidate"].assert_called_once()

    def test_explicit_credentials_are_not_retried(self) -> None:
        with mock_library(self.client, [self.rejected] * 2) as library:
            self.assertFalse(self.client._sync_init_youtube({"Cookie": "x"}))
        self.assertEqual(library.call_count, 1)
        self.mocks["invalidate"].assert_not_called()

    def test_library_read_is_repeated_with_a_new_session(self) -> None:
        from unittest import mock

        self.client._ytm = mock.Mock()
        self.client.session_source = "Brave · Default"
        before = self.client.library_session
        # lectura rechazada, comprobación del nuevo init, lectura repetida
        with mock_library(self.client, [self.rejected, [], []]) as library:
            self.assertEqual(self.client._sync_list_ytm(), [])
        self.assertEqual(library.call_count, 3)
        self.assertIsNot(self.client.library_session, before)

    def test_writes_rebuild_the_session_without_repeating(self) -> None:
        from unittest import mock

        old = mock.Mock()
        old.add_playlist_items.side_effect = self.rejected
        old.create_playlist.side_effect = self.rejected
        for write in (
            lambda: self.client._yt_add_track("PL", "v"),
            lambda: self.client._yt_add_tracks("PL", ["v"]),
            lambda: self.client._yt_create("t", ["v"]),
        ):
            old.reset_mock()
            self.client._ytm = old
            self.client.session_source = "Brave · Default"
            new = self.mocks["ytmusic"].return_value
            new.reset_mock()
            with mock_library(self.client, [[]]), self.assertRaisesRegex(RuntimeError, "401"):
                write()
            self.assertIs(self.client._ytm, new)
            self.assertEqual(old.add_playlist_items.call_count + old.create_playlist.call_count, 1)
            new.add_playlist_items.assert_not_called()
            new.create_playlist.assert_not_called()


def mock_library(client, results):
    from unittest import mock

    return mock.patch.object(client, "_ytm_library_playlists", side_effect=results)


class KeyringRetryOrderTests(unittest.TestCase):
    def test_kwallet_is_only_tried_outside_kde_when_a_wallet_exists(self) -> None:
        from types import SimpleNamespace
        from unittest.mock import patch

        chosen = SimpleNamespace(_choose_linux_keyring=lambda _l: SimpleNamespace(name="BASICTEXT"))
        with patch.object(browser_session, "_is_kde_session", return_value=False):
            with patch.object(browser_session, "_has_kwallet_file", return_value=False):
                self.assertEqual(browser_session._keyring_retry_order(chosen), ["GNOMEKEYRING"])
            with patch.object(browser_session, "_has_kwallet_file", return_value=True):
                self.assertIn("KWALLET6", browser_session._keyring_retry_order(chosen))


if __name__ == "__main__":
    unittest.main()
