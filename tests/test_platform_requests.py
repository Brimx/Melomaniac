"""Peticiones a plataformas: reloj, límites y lecturas que se pueden ahorrar."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import httpx

from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
from core.models import PlaylistMeta, Track
from services import playlist_cache
from services.api_service import MusicApiService
from services.library_state import LibraryState
from services.platforms import _spotapi_runtime as runtime
from services.platforms.apple import AppleClient, AppleRequestLimiter
from services.platforms.spotify import SpotifyClient

APPLE = "Apple Music"
HASH = "a" * 64


class AppleRequestsTest(unittest.TestCase):
    def test_burst_counts_only_recent_requests(self) -> None:
        clock = [1000.0]
        slept: list[float] = []

        def sleep(seconds: float) -> None:
            slept.append(seconds)
            clock[0] += seconds

        with mock.patch("services.platforms.apple.time.monotonic", side_effect=lambda: clock[0]), \
             mock.patch("services.platforms.apple.time.sleep", side_effect=sleep):
            limiter = AppleRequestLimiter(burst=3, pause=60)
            for _ in range(10):  # espaciadas: nunca hay tres en 60 s
                limiter.wait_turn()
                clock[0] += 31
            self.assertEqual(slept, [])
            clock[0] += 60
            for _ in range(4):  # seguidas: la cuarta espera la pausa completa
                limiter.wait_turn()
            self.assertEqual(slept, [60.0])

    def test_library_listing_gets_totals_in_one_request(self) -> None:
        client = AppleClient(mock.Mock())
        client._am_headers = {"media-user-token": "mock"}
        response = mock.Mock(status_code=200)
        response.json.return_value = {"data": [{"id": "p.1", "attributes": {
            "name": "Lista", "trackCount": 7, "lastModifiedDate": "2026-01-01T00:00:00Z"}}]}
        with mock.patch.object(client, "_am_request", return_value=response) as request:
            [summary] = client._sync_list_apple()
        request.assert_called_once()
        self.assertEqual(httpx.URL(request.call_args.args[1]).params["extend"], "trackCount")
        self.assertEqual((summary.track_count, summary.modified_at), (7, "2026-01-01T00:00:00Z"))


    def test_every_library_page_keeps_limit_and_extend(self) -> None:
        client = AppleClient(mock.Mock())
        client._am_headers = {"media-user-token": "mock"}

        def page(pid: str, cursor: str | None):
            response = mock.Mock(status_code=200)
            response.json.return_value = {"next": cursor, "data": [
                {"id": pid, "attributes": {"name": pid, "trackCount": 1}}]}
            return response

        pages = [page("p.1", "/v1/me/library/playlists?offset=100"), page("p.2", None)]
        with mock.patch.object(client, "_am_request", side_effect=pages) as request, \
             mock.patch.object(client, "_apple_playlist_total") as total:
            self.assertEqual(len(client._sync_list_apple()), 2)
        urls = [httpx.URL(call.args[1]) for call in request.call_args_list]
        self.assertEqual([url.params.get("offset") for url in urls], [None, "100"])
        for url in urls:
            self.assertEqual((url.params["limit"], url.params["extend"]), ("100", "trackCount"))
        total.assert_not_called()


class SpotifyRuntimeTest(unittest.TestCase):
    def _module(self, authenticate):
        undefined = object()

        class BaseClientError(Exception):
            pass

        class BaseClient:
            js_pack = undefined
            raw_hashes = undefined
            access_token_expires_at_ms = 0
            _get_auth_vars = authenticate

        class TOTP:
            def at(self, when: int) -> int:
                return when

        return SimpleNamespace(
            BaseClient=BaseClient, BaseClientError=BaseClientError, _Undefined=undefined,
            pyotp=SimpleNamespace(TOTP=TOTP),
            extract_mappings=lambda _text: ({}, {}), combine_chunks=lambda *_: ["b.js", "c.js"],
        )

    def test_wrong_clock_is_corrected_and_token_is_not_renewed_each_time(self) -> None:
        offset = -5 * 3600

        def authenticate(client) -> None:
            server_now = time.time() + offset
            if abs(module.pyotp.TOTP().now() - server_now) > 30:
                raise RuntimeError("400")
            client.access_token_expires_at_ms = (server_now + 3600) * 1000

        module = self._module(authenticate)
        with mock.patch.object(runtime, "_clock_offset", 0.0), \
             mock.patch.object(runtime, "_measure_clock_offset", return_value=offset), \
             mock.patch("builtins.print"):
            runtime.install(module)
            client = module.BaseClient()
            client._get_auth_vars()
            self.assertAlmostEqual(client.access_token_expires_at_ms / 1000, time.time() + 3600, delta=5)

    def test_real_auth_error_is_not_hidden_when_clock_is_right(self) -> None:
        def authenticate(_client) -> None:
            raise RuntimeError("400")

        module = self._module(authenticate)
        with mock.patch.object(runtime, "_clock_offset", 0.0), \
             mock.patch.object(runtime, "_measure_clock_offset", return_value=1.0) as measure:
            runtime.install(module)
            with self.assertRaisesRegex(RuntimeError, "400"):
                module.BaseClient()._get_auth_vars()
        measure.assert_called_once()

    def test_operation_hashes_are_kept_on_disk_per_web_player_build(self) -> None:
        module = self._module(lambda _client: None)
        runtime.install(module)
        text = {"main.js": f'x"libraryV3","query","{HASH}"y', "b.js": "sin datos",
                "c.js": f'"addToPlaylist","mutation","{HASH}"'}
        http = mock.Mock()
        http.get.side_effect = lambda url: SimpleNamespace(fail=False, response=text[url.rsplit("/", 1)[-1]])
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(runtime, "HASHES_JSON", Path(tmp) / "hashes.json"), \
             mock.patch.object(runtime, "ensure_config_dir"):
            results = []
            for build, expected in (("v1/main.js", 3), ("v1/main.js", 3), ("v2/main.js", 6)):
                client = module.BaseClient()
                client.client, client.js_pack = http, build
                client.get_sha256_hash()
                results.append(client.raw_hashes)
                self.assertEqual(http.get.call_count, expected)
        self.assertEqual(set(results), {f'"libraryV3","query","{HASH}","addToPlaylist","mutation","{HASH}"'})

    def test_favorites_keep_order_and_recover_from_a_short_page(self) -> None:
        def row(number: int) -> dict:
            return {"track": {"_uri": f"spotify:track:{number:022d}", "data": {
                "name": f"T{number}", "artists": {"items": [{"profile": {"name": "A"}}]}}}}

        for short_at in (None, 2):
            client, login = SpotifyClient(), object()
            client._sp_login = login

            def page(_login, offset: int) -> dict:
                size = 1 if offset == short_at else 2
                return {"totalCount": 9, "items": [row(n) for n in range(offset, min(9, offset + size))]}

            client._spotify_favorite_page = page
            tracks, skipped = client._spotify_favorite_tracks(login, client.library_session)
            self.assertEqual([t.name for t in tracks], [f"T{n}" for n in range(9)])
            self.assertEqual(skipped, 0)


class SpotifyShareBaseTest(unittest.TestCase):
    def test_base_is_shared_only_on_the_same_tls_client(self) -> None:
        class Base:
            def __init__(self, client) -> None:
                self.client = client
                self._auth_rule, self._handle_auth_failure = object(), object()

        tls = SimpleNamespace(authenticate=None, on_auth_failure=None)
        client = SpotifyClient()
        client._sp_base = shared = Base(tls)

        song = client._sp_share_base(SimpleNamespace(base=Base(tls)))
        self.assertIs(song.base, shared)
        self.assertIs(tls.authenticate, shared._auth_rule)
        self.assertIs(tls.on_auth_failure, shared._handle_auth_failure)

        tls.authenticate = None
        other = Base(SimpleNamespace())
        self.assertIs(client._sp_share_base(SimpleNamespace(base=other)).base, other)
        self.assertIsNone(tls.authenticate)


class InvalidationTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for name in ("CACHE_DIR", "LIBRARY_DETAIL_DIR"):
            patcher = mock.patch.object(playlist_cache, name, Path(tmp.name) / name)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(playlist_cache, "ensure_config_dir")
        patcher.start()
        self.addCleanup(patcher.stop)

    async def _add(self) -> int:
        service = MusicApiService(mock.MagicMock())
        self.addCleanup(service.cleanup_sessions)
        client = SimpleNamespace(add_tracks=lambda _pid, ids: len(ids), cleanup=lambda: None)
        with mock.patch.object(service, "_require_client", return_value=client):
            return await service.add_tracks_to_playlist(
                APPLE, "p.1", [Track("2", "T", "A", "", "", "", APPLE)])

    async def test_add_expires_every_copy_but_keeps_the_tracks(self) -> None:
        meta = PlaylistMeta("Lista", source_total=1, read_complete=True)
        tracks = [Track("1", "T", "A", "", "", "", APPLE)]
        for account in ("yo", "otra", ""):
            playlist_cache.save(APPLE, "p.1", meta, tracks, account_ref=account, modified_at="lunes")
        self.assertEqual(await self._add(), 1)
        for account in ("yo", "otra", ""):
            copy = playlist_cache.load(APPLE, "p.1", account_ref=account)
            self.assertEqual([t.id for t in copy.tracks], ["1"])
            self.assertFalse(copy.is_fresh())
            self.assertEqual(copy.modified_at, "")

    async def test_failed_invalidation_does_not_fail_the_add(self) -> None:
        with mock.patch.object(playlist_cache, "invalidate", side_effect=OSError) as invalidate:
            self.assertEqual(await self._add(), 1)
        invalidate.assert_called_once_with(APPLE, "p.1")


class HydrationTest(unittest.IsolatedAsyncioTestCase):
    async def _fetches(self, *, modified: str, owned: bool = True, hours: float = 1) -> int:
        marker = object()
        service = SimpleNamespace(library_session_marker=lambda _platform: marker)
        library = LibraryState(service)
        summary = PlaylistSummary(APPLE, "p.1", "Lista", track_count=1, account_ref="yo",
                                  is_owned=owned, modified_at=modified)
        library._snapshots[APPLE] = LibrarySnapshot(
            APPLE, items=[summary], state=LibraryLoadState.READY, account_ref="yo")
        cached = playlist_cache.CachedPlaylist(
            PlaylistMeta("Lista", source_total=1, read_complete=True),
            [Track("1", "T", "A", "", "", "", APPLE)], time.time() - 3600, "lunes",
            time.time() - hours * 3600)
        with mock.patch.object(playlist_cache, "load", return_value=cached), \
             mock.patch.object(playlist_cache, "save") as self.save, \
             mock.patch.object(library, "fetch_playlist_detail",
                               new=mock.AsyncMock(return_value=(cached.meta, cached.tracks))) as fetch:
            await library.hydrate_source(APPLE)
        return fetch.await_count

    async def test_only_changed_or_foreign_playlists_are_downloaded(self) -> None:
        self.assertEqual(await self._fetches(modified="lunes"), 0)
        self.assertEqual(await self._fetches(modified="martes"), 1)
        self.assertEqual(await self._fetches(modified=""), 1)
        self.assertEqual(await self._fetches(modified="lunes", owned=False), 1)

    async def test_renewal_without_download_expires_after_a_day(self) -> None:
        self.assertEqual(await self._fetches(modified="lunes", hours=23), 0)
        kept = self.save.call_args.kwargs["downloaded_at"]
        self.assertAlmostEqual(kept, time.time() - 23 * 3600, delta=5)
        self.assertEqual(await self._fetches(modified="lunes", hours=25), 1)
        self.assertEqual(await self._fetches(modified="lunes", hours=-1), 1)

    def test_renewal_keeps_downloaded_at_on_disk_and_old_files_use_fetched_at(self) -> None:
        with tempfile.TemporaryDirectory() as tmp, \
             mock.patch.object(playlist_cache, "LIBRARY_DETAIL_DIR", Path(tmp)):
            meta = PlaylistMeta("Lista", source_total=0, read_complete=True)
            playlist_cache.save(APPLE, "p.1", meta, [], account_ref="yo", downloaded_at=123.0)
            self.assertEqual(playlist_cache.load(APPLE, "p.1", account_ref="yo").downloaded_at, 123.0)
            [path] = Path(tmp).glob("*.json")
            raw = json.loads(path.read_text(encoding="utf-8"))
            del raw["downloaded_at"]
            path.write_text(json.dumps(raw), encoding="utf-8")
            copy = playlist_cache.load(APPLE, "p.1", account_ref="yo")
            self.assertEqual(copy.downloaded_at, copy.fetched_at)

    def test_copy_saved_with_a_fast_clock_is_not_fresh(self) -> None:
        meta = PlaylistMeta("Lista")
        self.assertTrue(playlist_cache.CachedPlaylist(meta, [], time.time()).is_fresh())
        self.assertFalse(playlist_cache.CachedPlaylist(meta, [], time.time() + 18000).is_fresh())


if __name__ == "__main__":
    unittest.main()
