"""ListenBrainz (envío) y stats.fm (lectura): conexión, sincronización, Flow y tarjeta."""

import json
import logging
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft
import httpx

from core.insights import MusicInsights
from core.jobs import JobJournal
from core.listening import ListeningAttempt
from core.models import Track
from core.music_identity import recording_ref
from services import authentication, settings_store, statsfm
from services.listening_import import account_reference
from services.listening_network import ListeningNetworkError
from services.listening_sync import ListeningSync
from services.scrobbling import ScrobbleOutbox
from ui.views import config_integrations, config_sections

TOKEN = "token-de-prueba-0000"
SPOTIFY_ID = "a" * 22


def _play(attempt_id, started):
    attempt = ListeningAttempt(recording_ref="r", source_ref="s", duration_ms=60_000, started_at=started,
                               attempt_id=attempt_id, title="Tema", artist="Artista")
    for second in range(32):
        attempt.sample(second * 1000, second)
    return attempt.finish("next")


class _Server:
    """Doble de ambos servicios; ninguna petición sale del proceso."""

    def __init__(self):
        self.submitted = []
        self.requests = []
        self.fail_submit = 0
        self.streams = []
        self.public = True
        self.fail = None
        self.unresolved = set()

    def client(self):
        return httpx.Client(transport=httpx.MockTransport(self.handle))

    def stream(self, number, *, track=1, minutes=None):
        ended = datetime(2026, 6, 1, tzinfo=timezone.utc) + timedelta(minutes=number if minutes is None else minutes)
        self.streams.append({"id": str(number), "endTime": ended.strftime("%Y-%m-%dT%H:%M:00.000Z"),
                             "playedMs": 60_000, "trackId": track, "albumId": 5, "trackName": f"Tema {track}",
                             "artistIds": [7]})

    def handle(self, request):
        self.requests.append(request)
        path, query = request.url.path, request.url.params
        if self.fail and self.fail in path:
            raise httpx.ConnectError("sin red", request=request)
        if path == "/1/validate-token":
            valid = request.headers["Authorization"] == f"Token {TOKEN}"
            return httpx.Response(200, json={"valid": valid, "user_name": "oyente"} if valid else {"valid": False})
        if path == "/1/submit-listens":
            if self.fail_submit:
                self.fail_submit -= 1
                return httpx.Response(503, json={})
            self.submitted.append(json.loads(request.content))
            return httpx.Response(200, json={"status": "ok"})
        if path.startswith("/1/user/"):
            return httpx.Response(200, json={"payload": {"user_id": "oyente", "count": 0, "listens": []}})
        if path == "/api/v1/users/nadie":
            return httpx.Response(404, json={})
        if path == "/api/v1/users/ana":
            return httpx.Response(200, json={"item": {"id": "u1", "customId": "ana",
                                                      "privacySettings": {"streams": self.public}}})
        if path == "/api/v1/users/u1/streams":
            before = int(query.get("before", 2**62))
            rows = [row for row in self.streams
                    if datetime.fromisoformat(row["endTime"].replace("Z", "+00:00")).timestamp() * 1000 < before]
            rows.sort(key=lambda row: row["endTime"], reverse=True)
            return httpx.Response(200, json={"items": rows[:int(query["limit"])]})
        if path == "/api/v1/tracks/list":
            ids = [int(value) for value in query["ids"].split(",")]
            return httpx.Response(200, json={"items": [
                {"id": ident, "name": f"Tema {ident}", "durationMs": 180_000,
                 "albums": [{"id": 5, "name": "Disco"}], "artists": [{"id": 7, "name": "Banda"}],
                 "externalIds": {"spotify": [SPOTIFY_ID] if ident == 1 else []}}
                for ident in reversed(ids) if ident not in self.unresolved]})
        raise AssertionError(path)


class _Base(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for module, name, value in (
            (settings_store, "SETTINGS_JSON", folder / "settings.json"),
            (authentication, "CONFIG_DIR", folder),
            (authentication, "INTEGRATIONS_JSON", folder / "integrations.json"),
            (authentication, "LISTENING_DB", folder / "listening.sqlite3"),
            (authentication, "PLAY_HISTORY_JSONL", folder / "play.jsonl"),
            (authentication, "FLOW_FEEDBACK_JSON", folder / "flow.json"),
        ):
            self.enterContext(patch.object(module, name, value))
        self.folder = folder
        self.server = _Server()
        self.insights = MusicInsights(JobJournal(folder / "jobs.sqlite3"))
        self.now = time.time()
        self.sync = ListeningSync(self.insights, http_factory=self.server.client, clock=lambda: self.now)
        self.insights.sync = self.sync
        self.addCleanup(self.sync.stop)
        self.addCleanup(self.insights.recorder.close)


class ListenBrainzTests(_Base):
    def setUp(self):
        super().setUp()
        self.wake = self.enterContext(patch.object(self.sync, "wake"))

    def test_invalid_token_is_not_stored_and_valid_one_stays_out_of_settings_and_logs(self):
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.connect_listenbrainz("otro-token")
        self.assertEqual(raised.exception.state, "session")
        self.assertFalse(authentication.INTEGRATIONS_JSON.exists())
        with self.assertLogs(level=logging.DEBUG) as logs:
            logging.getLogger("prueba").debug("inicio")
            self.assertEqual(self.sync.connect_listenbrainz(f"  {TOKEN} "), "oyente")
        self.assertNotIn(TOKEN, "\n".join(logs.output))
        settings_store.set_record_listening(False)
        self.assertNotIn(TOKEN, settings_store.SETTINGS_JSON.read_text(encoding="utf-8"))
        self.assertIn(TOKEN, authentication.INTEGRATIONS_JSON.read_text(encoding="utf-8"))
        self.assertNotIn(TOKEN, repr(self.sync.status()))

    def test_offline_and_rate_limit_are_distinct(self):
        self.server.fail = "validate-token"
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.connect_listenbrainz(TOKEN)
        self.assertEqual(raised.exception.state, "offline")
        self.server.handle = lambda request: httpx.Response(429)
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.connect_listenbrainz(TOKEN)
        self.assertEqual(raised.exception.state, "limited")

    def test_recording_off_never_enables_or_sends(self):
        self.sync.connect_listenbrainz(TOKEN)
        self.assertFalse(self.sync.status()["listenbrainz"]["sending"])
        with self.assertRaises(ValueError):
            self.sync.enable_sending()
        self.assertIsNone(self.sync.drain_once())
        self.assertFalse(self.server.submitted)

    def test_enqueue_wakes_retries_and_revocation_stops_sending(self):
        self.insights.set_recording(True)
        self.sync.connect_listenbrainz(TOKEN)
        self.wake.reset_mock()
        self.insights._enqueue(_play("uno", datetime.now(timezone.utc) + timedelta(seconds=1)))
        self.wake.assert_called_once()
        self.server.fail_submit = 1
        self.assertGreaterEqual(self.sync.drain_once(), 59)
        self.assertFalse(self.server.submitted)
        requests = len(self.server.requests)
        self.assertGreater(self.sync.drain_once(), 0)
        self.assertEqual(len(self.server.requests), requests, "No consulta antes de tiempo")
        self.now += 3600
        self.sync.drain_once()
        # Tras un 503 el envío es incierto: se comprueba el historial en vez de repetirlo.
        self.assertTrue(any(r.url.path.startswith("/1/user/") for r in self.server.requests))
        self.insights._enqueue(_play("dos", datetime.now(timezone.utc) + timedelta(seconds=1)))
        self.sync.drain_once()
        self.assertEqual(len(self.server.submitted), 1)
        self.insights.set_recording(False)
        self.assertFalse(self.sync.status()["listenbrainz"]["sending"])
        self.assertIsNone(self.sync.drain_once())

    def test_disconnect_cancels_pending_and_removes_the_token(self):
        self.insights.set_recording(True)
        self.sync.connect_listenbrainz(TOKEN)
        self.insights._enqueue(_play("uno", datetime.now(timezone.utc) + timedelta(seconds=1)))
        self.sync.disconnect_listenbrainz()
        ref = account_reference("listenbrainz", "oyente")
        outbox = ScrobbleOutbox(self.insights.imports)
        self.assertEqual(outbox.state("listenbrainz", ref, "uno"), "cancelled")
        self.assertFalse(outbox.is_enabled("listenbrainz", ref))
        self.assertFalse(authentication.INTEGRATIONS_JSON.exists())
        self.assertFalse(self.server.submitted)


class ListenBrainzThreadTests(_Base):
    def test_background_thread_sends_on_wake_and_stops(self):
        self.insights.set_recording(True)
        self.sync.connect_listenbrainz(TOKEN)
        sent = threading.Event()
        handle = self.server.handle

        def observed(request):
            response = handle(request)
            if request.url.path == "/1/submit-listens":
                sent.set()
            return response

        self.server.handle = observed
        self.insights._enqueue(_play("uno", datetime.now(timezone.utc) + timedelta(seconds=1)))
        self.assertTrue(sent.wait(5))
        self.sync.stop()
        self.assertFalse(self.sync._thread.is_alive())


class StatsFMTests(_Base):
    def connect(self, **flags):
        self.sync.connect_statsfm("https://stats.fm/ana", **flags)
        return self.sync.refresh_statsfm()

    def count(self):
        return self.sync.status()["statsfm"]["count"]

    def test_missing_private_offline_and_invalid_users(self):
        for text, state in (("nadie", "missing"), ("a/b", "invalid"), ("https://evil.test/stats.fm", "invalid")):
            with self.assertRaises(ListeningNetworkError) as raised:
                self.sync.connect_statsfm(text)
            self.assertEqual(raised.exception.state, state, text)
        self.server.public = False
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.connect_statsfm("ana")
        self.assertEqual(raised.exception.state, "private")
        self.server.fail = "users"
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.connect_statsfm("ana")
        self.assertEqual(raised.exception.state, "offline")
        self.assertFalse(authentication.INTEGRATIONS_JSON.exists())
        self.assertEqual(statsfm.username_from("stats.fm/user/ana?x=1"), "ana")

    def test_pages_batches_unresolved_and_incremental_without_duplicates(self):
        for number in range(1, 251):
            # Dos escuchas por minuto para cruzar un límite de página con la misma marca.
            self.server.stream(number, track=number, minutes=number // 2)
        self.server.unresolved = {3}
        with patch.object(statsfm, "_PAGE_SIZE", 100):
            self.assertEqual(self.connect(), (249, 1))
            batches = [r for r in self.server.requests if r.url.path.endswith("/tracks/list")]
            self.assertEqual([len(r.url.params["ids"].split(",")) for r in batches], [100, 100, 50])
            self.server.stream(251, track=1, minutes=200)
            self.assertEqual(self.sync.refresh_statsfm(), (1, 1))
        self.assertEqual(self.count(), 250)
        events = {e.source_event_id: e for e in self.insights.imports.iter_events(source_id="statsfm")}
        self.assertEqual((events["1"].anchor, events["1"].precision, events["1"].played_ms), ("ended", "minute", 60_000))
        track = Track(SPOTIFY_ID, "Tema 1", "Banda", "Disco", "", "", "Spotify")
        self.assertEqual(events["1"].recording_ref, recording_ref(track))

    def test_first_import_is_capped(self):
        for number in range(1, 31):
            self.server.stream(number)
        with patch.object(statsfm, "_FIRST_IMPORT", 20), patch.object(statsfm, "_PAGE_SIZE", 10):
            self.assertEqual(self.connect(), (20, 0))

    def test_partial_read_does_not_advance_cursor(self):
        self.server.stream(1)
        self.connect()
        ref = account_reference("statsfm", "u1")
        cursor = self.insights.imports.get_source("statsfm", ref).cursor
        self.server.stream(2)
        self.server.fail = "tracks/list"
        with self.assertRaises(ListeningNetworkError):
            self.sync.refresh_statsfm()
        self.assertEqual(self.insights.imports.get_source("statsfm", ref).cursor, cursor)
        self.assertEqual(self.count(), 1)

    def test_auto_refresh_only_when_stale(self):
        self.connect()
        with patch.object(self.sync, "refresh_statsfm") as refresh:
            self.sync._refresh_if_stale()
            refresh.assert_not_called()
            self.now += 7 * 3600
            self.sync._refresh_if_stale()
            refresh.assert_called_once()

    def test_stop_cancels_a_pending_read(self):
        self.sync.connect_statsfm("ana")
        self.sync.stop()
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.refresh_statsfm()
        self.assertEqual(raised.exception.state, "cancelled")

    def test_insights_and_flow_respect_permissions_after_first_local_record(self):
        self.server.stream(1)
        self.connect()
        ref = account_reference("statsfm", "u1")
        self.assertEqual(self.insights.listening_import_sources(statistics=True), ["statsfm"])
        self.assertEqual(self.insights.listening(source=("statsfm", ref)).attempts, 1)
        self.assertEqual(len(self.insights.listening_page(source=("statsfm", ref))), 1)
        # Registro local anterior a la escucha de stats.fm: no debe recortarla.
        self.insights.history.append(_play("local", datetime(2026, 1, 1, tzinfo=timezone.utc)))

        def external():
            with patch.object(self.insights.flow, "catalog") as catalog, \
                    patch("core.insights.library_collections", return_value=([], set())), \
                    patch("core.insights.favorites_store.favorite_tracks_for_flow", return_value=[]), \
                    patch("core.insights.favorites_store.favorite_tracks_for_exclusion", return_value=[]):
                self.insights.catalog()
                return sum(row.get("source_id") == "statsfm" for row in catalog.call_args.kwargs["listens"])

        self.assertEqual(external(), 1)
        settings_store.set_flow_source("statsfm", False)
        self.assertEqual(external(), 0)
        settings_store.set_flow_source("statsfm", True)
        self.sync.set_statsfm_permissions(stats=True, flow=False)
        self.assertEqual(external(), 0)

    def test_disconnect_keeps_or_deletes_data(self):
        self.server.stream(1)
        self.connect()
        ref = account_reference("statsfm", "u1")
        self.sync.disconnect_statsfm(delete_data=False)
        self.assertIsNone(self.sync.status()["statsfm"])
        self.assertEqual(self.insights.listening_import_sources(statistics=True), ["statsfm"])
        self.assertFalse(self.insights.imports.get_source("statsfm", ref).allow_flow)
        self.insights.delete_listening_import("statsfm")
        self.assertEqual(self.insights.imports.count("statsfm", ref), 0)


class CardTests(_Base, unittest.IsolatedAsyncioTestCase):
    def view(self):
        return SimpleNamespace(app_state=SimpleNamespace(insights=self.insights), _page_ref=MagicMock(platform=None))

    @staticmethod
    def texts(root):
        found, stack = [], [root]
        while stack:
            control = stack.pop()
            if isinstance(control, ft.Text):
                found.append(control.value)
            stack += [c for c in [getattr(control, "content", None), *(getattr(control, "controls", None) or [])]
                      if isinstance(c, ft.Control)]
        return found

    async def test_card_loads_status_and_blocks_double_clicks(self):
        view = self.view()
        card = config_integrations.build_accounts(view)
        view._page_ref.run_task.assert_called_once_with(config_integrations.load, view)
        await config_integrations.load(view)
        self.assertIn("ListenBrainz", self.texts(card))
        self.assertIn("stats.fm", self.texts(card))
        view._integrations_busy = True
        operation = MagicMock()
        self.assertEqual(await config_integrations._operate(view, operation), (False, None))
        operation.assert_not_called()

    async def test_real_config_view_loads_integration_accounts(self):
        import ast
        from pathlib import Path
        from ui.views.config_view import ConfigView

        layout = (Path(__file__).resolve().parent.parent / "ui" / "shell" / "main_layout.py").read_text(encoding="utf-8")
        calls = [n for n in ast.walk(ast.parse(layout))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "ConfigView"]
        self.assertTrue(calls)
        self.assertTrue(any("app_state" in {kw.arg for kw in c.keywords} for c in calls),
                        "main_layout no pasa app_state a ConfigView")

        page = MagicMock(platform=None)
        page.run_task.side_effect = lambda fn, *args: None
        view = ConfigView(page, app_state=SimpleNamespace(insights=self.insights))
        card = config_integrations.build_accounts(view)
        await config_integrations.load(view)
        texts = self.texts(card)
        self.assertIn("ListenBrainz", texts)
        self.assertIn("stats.fm", texts)
        self.assertNotIn("Cargando…", texts)

    def test_section_builds_on_desktop_and_android(self):
        for android in (False, True):
            view = MagicMock(app_state=SimpleNamespace(insights=self.insights))
            view._session_meta = {}
            with patch("ui.mobile.is_android", return_value=android), \
                    patch.object(config_sections.player_discord, "is_available", return_value=not android), \
                    patch.object(config_integrations, "build_accounts", return_value=ft.Column()) as accounts:
                view._browser_dropdown_options.return_value = [("__auto__", "Auto")]
                view._browser_note_value.return_value = ""
                config_sections.build_conexiones_section(view)
            accounts.assert_called_once_with(view)


class PersistenceAndFlowTests(_Base):
    def test_accounts_survive_shutdown_and_restart(self):
        self.server.stream(1)
        self.insights.set_recording(True)
        self.sync.connect_listenbrainz(TOKEN)
        self.sync.connect_statsfm("ana")
        self.assertEqual(self.sync.refresh_statsfm(), (1, 0))
        self.sync.stop()
        self.insights.recorder.close()

        restarted = MusicInsights(JobJournal(self.folder / "jobs.sqlite3"))
        sync = ListeningSync(restarted, http_factory=self.server.client, clock=lambda: self.now)
        restarted.sync = sync
        self.addCleanup(sync.stop)
        self.addCleanup(restarted.recorder.close)
        status = sync.status()
        self.assertEqual(status["listenbrainz"], {"username": "oyente", "sending": True})
        self.assertEqual(status["statsfm"]["username"], "ana")
        self.assertEqual(status["statsfm"]["count"], 1)
        self.assertIn(TOKEN, authentication.INTEGRATIONS_JSON.read_text(encoding="utf-8"))
        self.assertEqual(sync.refresh_statsfm(), (0, 0))

    def test_frozen_windows_config_dir_is_in_user_profile(self):
        import os
        import sys

        appdata = self.folder / "AppData" / "Roaming"
        install = self.folder / "Program Files" / "Melomaniac"
        env = {"APPDATA": str(appdata), "MELOMANIAC_CONFIG_DIR": ""}
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "platform", "win32"),
            patch.object(authentication, "resolve_install_root", return_value=install),
            patch.object(authentication, "get_storage_data_dir", return_value=None),
            patch.object(Path, "home", return_value=self.folder / "home"),
        ):
            self.assertEqual(authentication._resolve_config_dir(), appdata / "Melomaniac")

    def test_connecting_statsfm_does_not_override_flow_settings_or_local_history(self):
        from core.flow import _read_listens

        settings_store.set_flow_source("favorites", False)
        expected_sources = settings_store.get_flow_sources()
        self.insights.history.append(_play("local-1", datetime(2026, 1, 1, tzinfo=timezone.utc)))
        history_bytes = authentication.PLAY_HISTORY_JSONL.read_bytes()
        self.server.stream(1)
        self.sync.connect_statsfm("ana")
        self.sync.refresh_statsfm()
        self.assertEqual(settings_store.get_flow_sources(), expected_sources)
        self.assertEqual(authentication.PLAY_HISTORY_JSONL.read_bytes(), history_bytes)

        ref = account_reference("statsfm", "u1")
        rows = [{**e.to_dict(), "counted": e.counted, "source": "local"} for e in self.insights._events("flow")]
        rows += [{**e.to_dict(), "event_id": eid}
                 for eid, e in self.insights.imports.iter_identified(
                     purpose="flow", source_id="statsfm", account_ref=ref)]
        records = _read_listens(rows, {}, datetime.now(timezone.utc), {})
        self.assertEqual({record.source for record in records}, {"local", "statsfm"})

    def test_failed_reconnect_preserves_saved_account(self):
        self.server.stream(1)
        self.sync.connect_statsfm("ana")
        self.sync.refresh_statsfm()
        self.server.fail = "users"
        with self.assertRaises(ListeningNetworkError) as raised:
            self.sync.connect_statsfm("ana")
        self.assertEqual(raised.exception.state, "offline")
        status = self.sync.status()["statsfm"]
        self.assertEqual(status["username"], "ana")
        self.assertEqual(status["count"], 1)
        self.server.fail = None
        self.assertEqual(self.sync.refresh_statsfm(), (0, 0))

    def test_endpoint_status_contract_without_following_redirects(self):
        cases = [
            (httpx.Response(404, json={}), "missing"),
            (httpx.Response(403, json={}), "private"),
            (httpx.Response(503, json={}), "waiting"),
            (httpx.Response(301, headers={"Location": "https://evil.test"}), "waiting"),
            (httpx.Response(200, text="not json"), "waiting"),
        ]
        for response, state in cases:
            client = httpx.Client(transport=httpx.MockTransport(lambda _r, res=response: res))
            try:
                with self.assertRaises(ListeningNetworkError) as raised:
                    statsfm.StatsFMClient(client).user("ana")
                self.assertEqual(raised.exception.state, state)
            finally:
                client.close()
        client = httpx.Client(transport=httpx.MockTransport(
            lambda _r: httpx.Response(429, headers={"Retry-After": "0"})))
        try:
            with self.assertRaises(ListeningNetworkError) as raised:
                statsfm.StatsFMClient(client).user("ana")
            self.assertEqual(raised.exception.state, "limited")
        finally:
            client.close()


if __name__ == "__main__":
    unittest.main()
