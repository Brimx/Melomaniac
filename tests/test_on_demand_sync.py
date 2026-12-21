"""Sincronización bajo demanda en Gestión y anexo a playlist existente."""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from core.i18n import t
from core.jobs import JobJournal
from core.library_models import LibrarySnapshot, PlaylistSummary
from core.models import Track, TransferState
from core.state import AppState
from core.transfer_flow import TransferRunner
from services.library_state import LibraryState
from ui.dialogs.transfer_helpers import add_tracks_to_existing_destination, ensure_lib_synced


class TestEnsureSynced(unittest.IsolatedAsyncioTestCase):
    def _lib(self, items):
        # Aislar de la caché real en disco de Biblioteca.
        from unittest.mock import patch

        for target, value in (
            ("services.library_state.load_library", {}),
            ("services.library_state.save_library", None),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)
        service = MagicMock()
        self._calls = 0

        async def _list(platform):
            self._calls += 1
            await asyncio.sleep(0.01)
            return items

        service.list_library_playlists = AsyncMock(side_effect=_list)
        lib = LibraryState(service=service)
        lib._snapshots = {}
        return lib

    async def test_ensure_syncs_when_cache_empty(self) -> None:
        summary = PlaylistSummary(platform="Spotify", id="p1", name="Una")
        lib = self._lib([summary])
        await lib.ensure_synced("Spotify")
        self.assertEqual([p.id for p in lib.get_playlists("Spotify")], ["p1"])
        self.assertEqual(self._calls, 1)

    async def test_ensure_skips_when_cache_present(self) -> None:
        lib = self._lib([])
        lib._snapshots["Spotify"] = LibrarySnapshot(
            platform="Spotify",
            items=[PlaylistSummary(platform="Spotify", id="p1", name="Una")],
        )
        await ensure_lib_synced(lib, "Spotify")
        self.assertEqual(self._calls, 0)

    async def test_ensure_dedups_concurrent_syncs(self) -> None:
        lib = self._lib([PlaylistSummary(platform="Spotify", id="p1", name="Una")])
        await asyncio.gather(
            lib.ensure_synced("Spotify"), lib.ensure_synced("Spotify")
        )
        self.assertEqual(self._calls, 1)


class TestAddToExistingProgress(unittest.IsolatedAsyncioTestCase):
    def _host(self, present):
        service = MagicMock()
        service.init_spotify = AsyncMock(return_value=True)
        service.read_playlist_ids = AsyncMock(return_value=present)
        state = AppState(service=service)
        host = MagicMock()
        host.state = state
        host._snack = MagicMock()
        return service, state, host

    async def test_unknown_destination_never_writes(self) -> None:
        service, state, host = self._host([])
        service.read_playlist_ids.side_effect = TimeoutError()
        service.add_tracks_to_playlist = AsyncMock()
        track = Track("a", "A", "Art", "", "3:00", "", "Spotify")
        self.assertEqual(await add_tracks_to_existing_destination(
            host, "Spotify", "pl1", "Destino", [track]
        ), 0)
        service.add_tracks_to_playlist.assert_not_awaited()
        self.assertEqual(state.transfer_state, TransferState.IDLE)

    async def test_only_missing_tracks_are_appended(self) -> None:
        service, state, host = self._host(["b"])
        service.add_tracks_to_playlist = AsyncMock(return_value=2)
        tracks = [
            Track("a", "A", "Art", "", "3:00", "", "Spotify"),
            Track("b", "B", "Art", "", "3:00", "", "Spotify"),
            Track("c", "C", "Art", "", "3:00", "", "Spotify"),
        ]
        added = await add_tracks_to_existing_destination(
            host, "Spotify", "pl1", "Destino", tracks
        )
        self.assertEqual(added, 2)
        appended = service.add_tracks_to_playlist.await_args.args[2]
        self.assertEqual([t.id for t in appended], ["a", "c"])
        self.assertEqual(state.transfer_state, TransferState.IDLE)
        self.assertEqual(state.transfer_total, 2)

    async def test_zero_or_partial_write_is_reported_as_error(self) -> None:
        for count in (0, 1):
            with self.subTest(added=count):
                service, state, host = self._host(["b"])
                service.init_apple = AsyncMock(return_value=True)
                service.add_tracks_to_playlist = AsyncMock(return_value=count)
                tracks = [
                    Track(tid, tid.upper(), "Art", "", "3:00", "", "Apple Music")
                    for tid in ("a", "b", "c")
                ]

                added = await add_tracks_to_existing_destination(
                    host, "Apple Music", "pl1", "Destino", tracks
                )

                self.assertEqual(added, count)
                host._snack.assert_called_with(
                    t(
                        "dialogs.transfer_helpers.add_incomplete",
                        added=count, total=2, playlist="Destino", dest="Apple Music",
                    ),
                    error=True,
                )
                self.assertEqual(state.transfer_state, TransferState.IDLE)

    async def test_all_present_short_circuits_without_append(self) -> None:
        service, state, host = self._host(["a"])
        service.add_tracks_to_playlist = AsyncMock(return_value=1)
        tracks = [Track("a", "A", "Art", "", "3:00", "", "Spotify")]
        added = await add_tracks_to_existing_destination(
            host, "Spotify", "pl1", "Destino", tracks
        )
        self.assertEqual(added, 0)
        service.add_tracks_to_playlist.assert_not_awaited()
        host._snack.assert_called_with(t("dialogs.add_to_playlist.already_in_playlist", playlist="Destino"))
        self.assertEqual(state.transfer_state, TransferState.IDLE)


class TestReviewSupersede(unittest.IsolatedAsyncioTestCase):
    def test_apple_empty_playlist_omits_relationships(self):
        from services.platforms.apple import AppleClient

        client = AppleClient.__new__(AppleClient)
        response = MagicMock(content=b"json")
        response.json.return_value = {"data": [{"id": "p.abc"}]}
        client._am_request = MagicMock(return_value=response)
        client._am_playlist_track_ids = MagicMock()
        created = MagicMock()
        result = client.create_playlist("Jazz", [], "Desc", on_created=created)
        self.assertEqual(result, (True, "p.abc", 0, []))
        self.assertEqual(client._am_request.call_args.kwargs["json"],
                         {"attributes": {"name": "Jazz", "description": "Desc"}})
        created.assert_called_once_with("p.abc")
        client._am_playlist_track_ids.assert_not_called()

    async def test_journal_rechecks_late_additions(self):
        with tempfile.TemporaryDirectory() as folder:
            journal = JobJournal(Path(folder) / "jobs.sqlite3")
            service = MagicMock()
            service.read_playlist_ids = AsyncMock(side_effect=[["a"], ["a", "b"]])
            service.add_tracks_to_playlist = AsyncMock(return_value=1)
            runner = TransferRunner(MagicMock(service=service, job_journal=journal))
            tracks = [Track(key, key, "Art", "", "", "", "Spotify") for key in ("a", "b")]
            self.assertEqual(await runner.append_remote_tracks("Spotify", "pl", tracks), 1)
            service.add_tracks_to_playlist.assert_awaited_once_with("Spotify", "pl", tracks[1:])

    async def test_review_does_not_block_appending_missing(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        journal = JobJournal(Path(tmp.name) / "jobs.sqlite3")
        service = MagicMock()
        service.read_playlist_ids = AsyncMock(side_effect=[
            ["orig"],               # before, primer intento
            ["orig", "id"],         # verificación: solo entró una
            ["orig", "id"],         # revisión del diario en el reintento
            ["orig", "id"],         # before del reintento
            ["orig", "id", "id2"],  # verificación del reintento
        ])
        service.add_tracks_to_playlist = AsyncMock(return_value=1)
        runner = TransferRunner(MagicMock(service=service, job_journal=journal))
        t_id = Track("id", "One", "Artist", "", "3:00", "", "Spotify")
        t_id2 = Track("id2", "Two", "Artist", "", "3:00", "", "Spotify")
        with self.assertRaises(RuntimeError):
            await runner.append_remote_tracks("Spotify", "pl", [t_id, t_id2])
        # El llamante ya filtró las presentes: solo falta id2.
        self.assertEqual(
            await runner.append_remote_tracks("Spotify", "pl", [t_id2]), 1
        )

    async def test_apple_append_retries_eventual_consistency_before_review(self) -> None:
        from unittest.mock import patch

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        journal = JobJournal(Path(tmp.name) / "jobs.sqlite3")
        service = MagicMock()
        service.read_playlist_ids = AsyncMock(side_effect=[
            ["orig"],              # before
            ["orig"],              # primera lectura inmediata: Apple aún no propagó
            ["orig", "1440857781"],  # segunda lectura tras 1.5 s: confirmada
        ])
        service.add_tracks_to_playlist = AsyncMock(return_value=1)
        runner = TransferRunner(MagicMock(service=service, job_journal=journal))
        track = Track("1440857781", "Song", "Artist", "", "3:00", "", "Apple Music")
        with patch("core.transfer_flow.asyncio.sleep", new=AsyncMock()) as sleep_mock:
            count = await runner.append_remote_tracks("Apple Music", "p.abc", [track])
        self.assertEqual(count, 1)
        sleep_mock.assert_awaited_once_with(1.5)

    async def test_apple_append_confirms_library_song_alias_via_id_sets(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        journal = JobJournal(Path(tmp.name) / "jobs.sqlite3")

        class _AppleService:
            def __init__(self) -> None:
                self.calls = 0
                self.add_tracks_to_playlist = AsyncMock(return_value=1)

            async def read_playlist_id_sets(self, _platform: str, _pid: str):
                self.calls += 1
                if self.calls == 1:
                    return [{"i.orig", "1001"}]
                return [{"i.orig", "1001"}, {"i.lib999", "1440857781"}]

        service = _AppleService()
        runner = TransferRunner(MagicMock(service=service, job_journal=journal))
        track = Track("i.lib999", "Song", "Artist", "", "3:00", "", "Apple Music")
        count = await runner.append_remote_tracks("Apple Music", "p.abc", [track])
        self.assertEqual(count, 1)
        service.add_tracks_to_playlist.assert_awaited_once()

    def test_apple_empty_playlist_404_and_library_song_type(self) -> None:
        from services.platforms.apple import AppleClient

        client = AppleClient.__new__(AppleClient)
        sent_payloads = []

        class _FakeResp:
            def __init__(self, status_code: int, body=None) -> None:
                self.status_code = status_code
                self._body = body or {}

            def json(self):
                return self._body

            def raise_for_status(self) -> None:
                if self.status_code >= 400:
                    err = RuntimeError(f"HTTP {self.status_code}")
                    err.response = self
                    raise err

        def _fake_request(method, url, **kwargs):
            if method == "get" and url.endswith("/tracks"):
                return _FakeResp(404, {"errors": [{"code": "40403", "detail": "No related resources found for tracks"}]})
            if method == "post":
                sent_payloads.append(kwargs.get("json"))
                return _FakeResp(204)
            return _FakeResp(200, {"data": []})

        client._am_request = _fake_request
        client._am_check_status = lambda _r: None

        # Playlist vacía de biblioteca devuelve [] en vez de lanzar 404
        self.assertEqual(client.playlist_ids("p.empty"), [])

        # IDs de catálogo usan "songs" y los de biblioteca "library-songs"
        self.assertEqual(client._am_add_tracks("p.empty", ["1440857781", "i.lib123"]), 2)
        self.assertEqual(
            sent_payloads[0],
            {"data": [
                {"id": "1440857781", "type": "songs"},
                {"id": "i.lib123", "type": "library-songs"},
            ]},
        )


if __name__ == "__main__":
    unittest.main()
