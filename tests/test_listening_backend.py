"""Regresiones de captura, recuperación, importación y scrobbling."""

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs
from zipfile import ZipFile

import httpx

from core.listening import EndReason, ExternalListen, ListeningAttempt
from services.listening_import import import_listening_file, preview_personal_export, save_personal_export
from services.listening_network import LastFMClient, ListenBrainzClient, ListeningNetworkError, refresh_listens
from services.listening_store import ImportRevokedError, ListeningStore
from services.play_history import PlayHistory, PlayHistoryWriter
from services.scrobbling import ScrobbleOutbox


def _when(ts):
    return datetime.fromtimestamp(ts, timezone.utc)


def _local(attempt_id="event"):
    attempt = ListeningAttempt(
        recording_ref="recording", source_ref="source", duration_ms=60_000,
        started_at=_when(1200), attempt_id=attempt_id, title="Tema", artist="Artista", album="Álbum",
    )
    for i in range(0, 31):
        attempt.sample(i * 1_000, i)
    return attempt


def _lb(ts, title="Tema"):
    return {"listened_at": ts, "track_metadata": {"track_name": title, "artist_name": "Artista"}}


def _lf(ts, title="Tema"):
    return {"date": {"uts": str(ts)}, "name": title, "artist": {"#text": "Artista"}}


class TestListeningCapture(unittest.TestCase):
    def test_pause_seek_retry_and_speed_do_not_inflate_measured_time(self):
        attempt = ListeningAttempt(recording_ref="r", source_ref="s", duration_ms=60_000)
        attempt.sample(0, 0)
        attempt.sample(2_000, 2)
        attempt.sample(2_000, 10, active=False)
        attempt.sample(2_000, 11)
        attempt.sample(48_000, 12)
        attempt.sample(50_000, 14)
        attempt.sample(50_000, 40)
        attempt.sample(50_000, 41, generation=1)
        attempt.sample(49_000, 42, generation=0)
        attempt.sample(52_000, 43, generation=1, rate=2)
        attempt.sample(56_000, 45, generation=1, rate=2)
        event = attempt.finish(EndReason.NEXT)
        self.assertEqual((event.played_ms, event.covered_ms), (6_000, 8_000))
        self.assertEqual(event.quality, "partial")
        self.assertFalse(event.counted)
        self.assertIsNone(attempt.finish("natural"))

    def test_short_song_replay_does_not_expand_content_coverage(self):
        attempt = ListeningAttempt(recording_ref="r", source_ref="s", duration_ms=22_000)
        for i in range(4):
            attempt.discontinuity()
            for step in range(5):
                attempt.sample(step * 1_000, 6 * i + step)
        event = attempt.finish("natural")
        self.assertEqual((event.played_ms, event.covered_ms), (16_000, 4_000))
        self.assertFalse(event.counted)

    def test_jsonl_recovers_partial_tail_and_checkpoint_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "play_history.jsonl"
            history = PlayHistory(path)
            first = _local("first").finish("next")
            history.append(first)
            with path.open("ab") as stream:
                stream.write(b"{corrupt}\n{\"truncated\"")
            second = _local("second").checkpoint()
            history.checkpoint(second)
            reconstructed = PlayHistory(path)
            self.assertEqual(reconstructed.recover(), 1)
            self.assertEqual(reconstructed.recover(), 0)
            self.assertFalse(reconstructed.append(second))
            self.assertEqual(reconstructed.read(), [first, second])
            self.assertEqual(reconstructed.corrupt_lines, 1)
            reconstructed.purge()
            self.assertEqual(reconstructed.read(), [])

    def test_writer_honors_fifo_discard_and_flush(self):
        with tempfile.TemporaryDirectory() as directory:
            history = PlayHistory(Path(directory) / "play_history.jsonl")
            writer = PlayHistoryWriter(history, retention_days=None)
            self.addCleanup(writer.close, 3)
            checkpoint = _local("abandoned").checkpoint()
            self.assertTrue(writer.submit(checkpoint, checkpoint=True))
            self.assertTrue(writer.discard(checkpoint.attempt_id))
            event = _local().finish("natural")
            self.assertTrue(writer.submit(event))
            self.assertTrue(writer.close(3))
            self.assertEqual(history.recover(), 0)
            self.assertEqual(history.read(), [event])

    def test_retention_days_and_callback_after_durable_append(self):
        with tempfile.TemporaryDirectory() as directory:
            history = PlayHistory(Path(directory) / "play_history.jsonl")
            now = datetime.now(timezone.utc)
            old = replace(_local("old").finish("natural"), started_at_utc=now - timedelta(days=366))
            middle = replace(_local("middle").finish("natural"), started_at_utc=now - timedelta(days=91))
            new = replace(_local("new").finish("natural"), started_at_utc=now - timedelta(days=3))
            history.checkpoint(replace(old, end_reason=EndReason.INTERRUPTED))
            history.append(middle)
            called = []
            def after(event):
                called.append((event, PlayHistory(history.path).read()))

            writer = PlayHistoryWriter(history, on_append=after)
            writer.submit(new)
            writer.submit(new)
            writer.submit(old)
            self.assertTrue(writer.close(3))
            self.assertEqual(called, [(new, [middle, new])])
            self.assertEqual(history.recover(), 0)
            self.assertTrue(PlayHistoryWriter(history, retention_days=90).close(3))
            self.assertEqual(history.read(), [new])

    def test_half_open_export_and_range_deletion_with_crash_marker(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "play_history.jsonl"
            history = PlayHistory(path)
            first = _local("first").finish("natural")
            second = replace(_local("second").finish("natural"), started_at_utc=_when(1300))
            pending = replace(_local("pending").checkpoint(), started_at_utc=_when(1250))
            history.append(first)
            history.append(second)
            history.checkpoint(pending)
            out = path.with_name("export.jsonl")
            self.assertEqual(history.export(out, start=_when(1200), end=_when(1300)), 1)
            self.assertEqual(PlayHistory(out).read(), [first])
            with self.assertRaises(ValueError):
                history.export(path)
            history._purging.write_text(json.dumps([_when(1200).isoformat(), _when(1300).isoformat()]),
                                        encoding="utf-8")
            self.assertEqual(history.recover(), 0)
            self.assertEqual(history.read(), [second])
            self.assertEqual(history.delete_range(_when(1300), _when(1301)), 1)
            self.assertEqual(history.read(), [])


class TestListeningStore(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.store = ListeningStore(self.path / "listening.sqlite3")

    def test_overlapping_import_and_permissions(self):
        src = self.store.upsert_source("csv", "account", allow_stats=True)
        row = ExternalListen("csv", "account", "ref", _when(1200))
        first = self.store.import_events("csv", "account", [row, row])
        second = self.store.import_events("csv", "account", [row, row], expected_generation=src.generation)
        self.assertEqual((first.added, second.added), (2, 0))
        self.assertEqual(len(list(self.store.iter_events(purpose="stats"))), 2)
        self.assertEqual(list(self.store.iter_events(purpose="flow")), [])
        self.store.delete_batch(first.batch_id)
        self.assertEqual(len(list(self.store.iter_events())), 2)
        self.store.delete_batch(second.batch_id)
        self.assertEqual(list(self.store.iter_events()), [])

    def test_cursor_generation_and_atomic_rollback(self):
        src = self.store.upsert_source("csv", "account", allow_stats=True)
        row = ExternalListen("csv", "account", "ref", _when(1200))
        with self.assertRaises(ValueError):
            self.store.import_events("csv", "account", [row, replace(row, account_ref="other")],
                                     expected_generation=src.generation, cursor="1300")
        self.assertEqual(list(self.store.iter_events()), [])
        self.assertIsNone(self.store.get_source("csv", "account").cursor)
        self.store.import_events("csv", "account", [row], expected_generation=src.generation, cursor="1301",
                                 expected_cursor=None)
        with self.assertRaises(ImportRevokedError):
            self.store.import_events("csv", "account", [row], expected_generation=src.generation, cursor="1300",
                                     expected_cursor=None)
        self.store.disconnect("csv", "account", keep_data=False)
        with self.assertRaises(ImportRevokedError):
            self.store.import_events("csv", "account", [row], expected_generation=src.generation, cursor="1302")
        self.assertEqual(list(self.store.iter_events()), [])

    def test_disconnect_preserves_stats_when_requested_and_invalidates_flow_and_sync(self):
        src = self.store.upsert_source("csv", "account", allow_stats=True, allow_flow=True)
        row = ExternalListen("csv", "account", "ref", _when(1200))
        self.store.import_events("csv", "account", [row])
        self.assertEqual(list(self.store.iter_events(purpose="flow")), [row])
        self.store.disconnect("csv", "account", keep_data=True)
        self.assertEqual(list(self.store.iter_events(purpose="stats")), [row])
        self.assertEqual(list(self.store.iter_events(purpose="flow")), [])
        with self.assertRaises(ImportRevokedError):
            self.store.import_events("csv", "account", [row], expected_generation=src.generation)

    def test_external_delete_range_blocks_only_its_source_and_interval(self):
        self.store.upsert_source("csv", "account", allow_stats=True, allow_flow=True)
        row = ExternalListen("csv", "account", "ref", _when(1200))
        edge = replace(row, happened_at_utc=_when(1300))
        self.store.import_events("csv", "account", [row, edge])
        self.assertEqual(self.store.delete_range("csv", "account", _when(1200), _when(1300)), 1)
        added = self.store.import_events("csv", "account", [row, edge])
        self.assertEqual(added.added, 0)
        self.assertEqual(list(self.store.iter_events(purpose="flow")), [edge])
        manual = self.store.import_events("csv", "account", [row], allow_deleted_range=True)
        self.assertEqual(manual.added, 1)

    def test_import_spotify_zip_ignores_private_and_non_music_data(self):
        self.store.upsert_source("spotify_export", "account", allow_stats=True)
        valid = {
            "ts": "2026-12-14T12:13:14Z", "spotify_track_uri": "spotify:track:" + "a" * 22,
            "master_metadata_track_name": "Tema", "master_metadata_album_artist_name": "Artista",
            "ms_played": 34567,
        }
        archive = self.path / "export.zip"
        with ZipFile(archive, "w") as handle:
            handle.writestr("data/Streaming_History_Audio_2026_0.json", json.dumps([
                valid, dict(valid, incognito_mode=True), dict(valid, episode_name="Podcast"),
            ]))
            handle.writestr("data/Profile.json", "[{}]")
        result = import_listening_file(self.store, archive, "spotify_export", "account")
        self.assertEqual((result.stored.added, result.rejected), (1, 2))
        event, = self.store.iter_events()
        self.assertEqual((event.anchor, event.played_ms, event.duration_ms), ("ended", 34_567, None))

    def test_invalid_zip_path_and_truncated_json_leave_no_events(self):
        self.store.upsert_source("listenbrainz", "account", allow_stats=True)
        archive = self.path / "export.zip"
        with ZipFile(archive, "w") as handle:
            handle.writestr("../listens/2026/12.jsonl", json.dumps(_lb(1200)))
        with self.assertRaises(ValueError):
            import_listening_file(self.store, archive, "listenbrainz", "account")
        broken = self.path / "listen.json"
        broken.write_text("[" + json.dumps(_lb(1200)) + ",", encoding="utf-8")
        with self.assertRaises(ValueError):
            import_listening_file(self.store, broken, "listenbrainz", "account")
        self.assertEqual(list(self.store.iter_events()), [])

    def test_personal_files_preview_before_save_and_keep_sources_separate(self):
        spotify = self.path / "export.zip"
        apple = self.path / "Apple.csv"
        with ZipFile(spotify, "w") as archive:
            archive.writestr("MyData/StreamingHistory_music_0.json", json.dumps([
                {"endTime": "2026-12-14 12:13", "trackName": "Tema", "artistName": "Artista", "msPlayed": 35000},
            ]))
        apple.write_text("timestamp,title,artist\n2026-12-14T12:13:00Z,Tema,Artista\n2026-12-14,Tema,Artista\n",
                         encoding="utf-8")
        spotify_preview = preview_personal_export(spotify, "spotify_export")
        apple_preview = preview_personal_export(apple, "apple_export")
        self.assertFalse(self.store.path.exists())
        self.assertEqual((len(apple_preview.events), apple_preview.rejected), (1, 1))
        # Confirmar persiste la vista previa ya leída, incluso si el archivo cambia o desaparece.
        apple.unlink()
        self.assertEqual(save_personal_export(self.store, spotify_preview).added, 1)
        self.assertEqual(save_personal_export(self.store, spotify_preview).added, 0)
        self.assertEqual(save_personal_export(self.store, apple_preview).added, 1)
        self.assertEqual([source.source_id for source in self.store.history_sources()],
                         ["apple_export", "spotify_export"])
        self.assertEqual({row.source_id for row in self.store.iter_events(purpose="history")},
                         {"spotify_export", "apple_export"})
        self.assertEqual({row.source_id for row in self.store.iter_events(purpose="stats")}, {"apple_export"})
        self.assertEqual(list(self.store.iter_events(purpose="flow")), [])
        self.store.disconnect("spotify_export", spotify_preview.events[0].account_ref, keep_data=False)
        self.assertEqual([row.source_id for row in self.store.iter_events(purpose="history")], ["apple_export"])

    def test_youtube_takeout_only_accepts_explicit_music_with_track_metadata(self):
        archive = self.path / "takeout.zip"
        row = {"title": "Watched Tema", "titleUrl": "https://music.youtube.com/watch?v=abcdefghijk",
               "subtitles": [{"name": "Artista - Topic"}], "time": "2026-12-14T12:13:00.000Z",
               "products": ["YouTube"]}
        with ZipFile(archive, "w") as handle:
            handle.writestr("Takeout/YouTube and YouTube Music/history/watch-history.json", json.dumps([
                row, dict(row, titleUrl="https://www.youtube.com/watch?v=abcdefghijk"),
                dict(row, title="Watched https://music.youtube.com/watch?v=abcdefghijk"),
                dict(row, subtitles=[]),
            ]))
        preview = preview_personal_export(archive, "youtube_export")
        self.assertEqual(preview.rejected, 3)
        item, = preview.events
        self.assertEqual((item.title, item.artist, item.played_ms), ("Tema", "Artista", None))

        with ZipFile(archive, "w") as handle:
            handle.writestr("historial/historial-de-reproducciones.json", json.dumps([
                dict(row, title="Has visto Tema"),
                dict(row, title="Has visto https://music.youtube.com/watch?v=abcdefghijk"),
            ]))
        translated = preview_personal_export(archive, "youtube_export")
        self.assertEqual(translated.rejected, 1)
        self.assertEqual(translated.events, preview.events)

    def test_lastfm_refresh_is_snapshot_bounded_and_skips_now_playing(self):
        def handler(request):
            self.assertEqual(request.url.params["to"], "1301")
            rows = [_lf(1200), _lf(1100)] if request.url.params["page"] == "1" else [_lf(1050)]
            rows.append({"@attr": {"nowplaying": "true"}, "name": "En reproducción"})
            return httpx.Response(200, json={"recenttracks": {
                "@attr": {"page": request.url.params["page"], "totalPages": "2", "user": "demo"},
                "track": rows,
            }})

        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            client = LastFMClient(http, "demo", "key")
            self.store.upsert_source(client.source_id, client.account_ref, allow_stats=True)
            first = refresh_listens(self.store, client, initial_since=1000, through=1300)
            same = refresh_listens(self.store, client, initial_since=1000, through=1300)
        self.assertEqual((first.added, same.added), (3, 0))

    def test_listenbrainz_incomplete_timestamp_boundary_keeps_cursor(self):
        def handler(_request):
            rows = [_lb(1200)] * 100
            return httpx.Response(200, json={"payload": {"listens": rows, "user_id": "demo", "count": 100}})

        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            client = ListenBrainzClient(http, "demo")
            self.store.upsert_source(client.source_id, client.account_ref, allow_stats=True)
            with self.assertRaisesRegex(ListeningNetworkError, "partial"):
                refresh_listens(self.store, client, initial_since=1000, through=1300)
            self.assertIsNone(self.store.get_source(client.source_id, client.account_ref).cursor)
        self.assertEqual(list(self.store.iter_events()), [])

    def test_outbox_ambiguous_post_is_reconciled_without_resend(self):
        clock = [1100]
        posts = []

        def handler(request):
            self.assertEqual(request.headers["Authorization"], "Token demo-token")
            if request.url.path.endswith("/validate-token"):
                return httpx.Response(200, json={"valid": True, "user_name": "demo"})
            if request.method == "POST":
                posts.append(json.loads(request.content))
                raise httpx.ReadTimeout("se perdió la respuesta", request=request)
            rows = [_lb(1200)]
            return httpx.Response(200, json={"payload": {"listens": rows, "user_id": "demo", "count": 1}})

        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            client = ListenBrainzClient(http, "demo", token="demo-token")
            box = ScrobbleOutbox(self.store, clock=lambda: clock[0])
            key = client.source_id, client.account_ref
            event = _local().finish("natural")
            self.assertFalse(box.enqueue(*key, event))
            box.set_enabled(*key, True)
            self.assertTrue(box.enqueue(*key, event))
            self.assertFalse(box.enqueue(*key, event))
            clock[0] = 1300
            self.assertEqual(box.drain(client, recording_allowed=lambda: False), [])
            self.assertEqual(box.drain(client, recording_allowed=lambda: True)[0].state, "uncertain")
            clock[0] += 61
            self.assertEqual(box.drain(client, recording_allowed=lambda: True)[0].state, "observed")
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0]["payload"][0]["listened_at"], 1200)
        self.assertEqual(box.state(*key, event.attempt_id), "observed")

    def test_lastfm_outbox_verifies_account_and_posts_form_signature(self):
        requested = []
        owner = ["other"]

        def handler(request):
            fields = request.url.params if request.method == "GET" else {
                key: values[0] for key, values in parse_qs(request.content.decode()).items()
            }
            requested.append(fields)
            if fields["method"] == "user.getInfo":
                return httpx.Response(200, json={"user": {"name": owner[0]}})
            return httpx.Response(200, json={"scrobbles": {"scrobble": {"ignoredMessage": {"code": "0"}}}})

        clock = [1100]
        with httpx.Client(transport=httpx.MockTransport(handler)) as http:
            client = LastFMClient(http, "demo", "key", api_secret="secret", session_key="session")
            key = client.source_id, client.account_ref
            box = ScrobbleOutbox(self.store, clock=lambda: clock[0])
            box.set_enabled(*key, True)
            event = _local().finish("natural")
            box.enqueue(*key, event)
            clock[0] = 1300
            self.assertEqual(box.drain(client, recording_allowed=lambda: True), [])
            self.assertEqual(box.state(*key, event.attempt_id), "session")
            owner[0] = "demo"
            clock[0] += 61
            self.assertEqual(box.drain(client, recording_allowed=lambda: True)[0].state, "accepted")
            self.assertEqual(requested[-1]["track"], "Tema")
            self.assertRegex(requested[-1]["api_sig"], r"^[0-9a-f]{32}$")

    def test_revocation_cancels_pending_and_prevents_retroactive_enqueue(self):
        with httpx.Client() as http:
            client = ListenBrainzClient(http, "demo")
            clock = [1100]
            box = ScrobbleOutbox(self.store, clock=lambda: clock[0])
            key = client.source_id, client.account_ref
            box.set_enabled(*key, True)
            event = _local().finish("next")
            self.assertTrue(box.enqueue(*key, event))
            box.set_enabled(*key, False)
            self.assertEqual(box.state(*key, event.attempt_id), "cancelled")
            clock[0] = 1300
            box.set_enabled(*key, True)
            self.assertFalse(box.enqueue(*key, _local("older").finish("natural")))
            self.assertEqual(box.drain(client, recording_allowed=lambda: True), [])

    def test_append_hook_only_enqueues_for_explicit_destinations_and_revokes_all(self):
        box = ScrobbleOutbox(self.store, clock=lambda: 1100)
        event = _local().finish("natural")
        self.assertEqual(box.enqueue_enabled(event), 0)
        box.set_enabled("lastfm", "one", True)
        box.set_enabled("listenbrainz", "two", True)
        self.assertEqual(box.enqueue_enabled(event), 2)
        self.assertEqual(box.enqueue_enabled(event), 0)
        box.revoke_all()
        self.assertEqual(box.enqueue_enabled(_local("new").finish("natural")), 0)
        self.assertEqual(box.state("lastfm", "one", event.attempt_id), "cancelled")
        self.assertEqual(box.state("listenbrainz", "two", event.attempt_id), "cancelled")

    def test_remove_queued_scrobbles_by_date(self):
        box = ScrobbleOutbox(self.store, clock=lambda: 1100)
        first = _local().finish("natural")
        second = replace(_local("second").finish("natural"), started_at_utc=_when(1300))
        key = "lastfm", "one"
        box.set_enabled(*key, True)
        self.assertEqual(box.enqueue_enabled(first), 1)
        self.assertEqual(box.enqueue_enabled(second), 1)
        self.assertEqual(box.delete_range(_when(1200), _when(1300)), 1)
        self.assertEqual(box.state(*key, first.attempt_id), "cancelled")
        self.assertEqual(box.state(*key, second.attempt_id), "pending")


if __name__ == "__main__":
    unittest.main()
