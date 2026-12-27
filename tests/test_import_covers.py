"""Portadas para playlists importadas desde texto (red siempre simulada)."""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.models import Track
from engine import local_manifests
from services import import_covers, settings_store
from services.covers import cover_breaker
from services.import_covers import ImportCoverFinder, ImportCoverJobs, needs_cover
from services.library_state import LibraryState


def _track(name, artist="Artist", tid=None, **kwargs) -> Track:
    return Track(id=tid or name, name=name, artist=artist, album="", duration="",
                 img_url=kwargs.pop("img_url", ""), platform="local", **kwargs)


def _url(artist, title) -> str:
    return f"https://img.example/{artist}-{title}.jpg".replace(" ", "_")


def _deezer(artist, title) -> dict:
    return {"data": [{"title": title, "artist": {"name": artist},
                      "album": {"cover_big": _url(artist, title)}}]}


class _Net:
    """Proveedor simulado: conoce cada canción que se le pide salvo ``unknown``."""

    def __init__(self, unknown=(), status=None, before=None):
        self.calls: list[tuple[str, str]] = []
        self.unknown = set(unknown)
        self.status = status or {}
        self.before = before

    def __call__(self, url, params):
        provider = "deezer" if "deezer" in url else "itunes"
        query = params.get("q") or params.get("term")
        self.calls.append((provider, query))
        if self.before:
            self.before()
        if provider in self.status:
            return self.status[provider], {}
        artist, _, title = query.partition(" ")
        if title in self.unknown:
            return 200, {"data": [], "results": []}
        return 200, _deezer(artist, title) if provider == "deezer" else {"results": []}


def _finder(net) -> ImportCoverFinder:
    return ImportCoverFinder(get=net, intervals={})


class _Base(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(settings_store, "get_covers_online", return_value=True)
        self.online = patcher.start()
        self.addCleanup(patcher.stop)
        cover_breaker.cancel()

    def run_job(self, jobs, tracks, **kwargs):
        batches = []

        async def main():
            task = jobs.start("k", tracks, lambda found: batches.append(list(found)), **kwargs)
            if task:
                await task

        asyncio.run(main())
        return batches


class FinderTest(_Base):
    def test_wrong_candidate_is_rejected(self):
        finder = _finder(lambda url, params: (200, _deezer("Someone Else", "Another Song")
                                              if "deezer" in url else {"results": []}))
        self.assertEqual(finder.lookup("Artist", "Song"), "")

    def test_itunes_is_the_fallback(self):
        item = {"trackName": "Song", "artistName": "Artist",
                "artworkUrl100": "https://is.example/100x100bb.jpg"}
        finder = _finder(lambda url, params: (200, {"data": []} if "deezer" in url
                                              else {"results": [item]}))
        self.assertEqual(finder.lookup("Artist", "Song"), "https://is.example/600x600bb.jpg")

    def test_rate_limit_backs_off_without_asking_again(self):
        net = _Net(status={"deezer": 429, "itunes": 403})
        finder = _finder(net)
        self.assertIsNone(finder.lookup("Artist", "Song"))
        self.assertIsNone(finder.lookup("Artist", "Other"))
        self.assertEqual([p for p, _ in net.calls], ["deezer", "itunes"])
        self.assertGreater(finder.wait_needed(), 0)

    def test_deezer_quota_error_blocks_deezer(self):
        finder = _finder(lambda url, params: (200, {"error": {"code": 4}} if "deezer" in url
                                              else {"results": []}))
        self.assertIsNone(finder.lookup("Artist", "Song"))
        self.assertGreater(finder.blocked_for("deezer"), 0)
        self.assertEqual(finder.wait_needed(), 0)

    def test_retry_waits_for_the_provider_that_was_limited(self):
        finder = _finder(lambda url, params: (200, {"data": []}) if "deezer" in url else (403, {}))
        self.assertIsNone(finder.lookup("Artist", "Song"))
        self.assertEqual(finder.wait_needed(), 0)
        self.assertGreater(finder.wait_all(), 0)

    def test_network_failure_raises(self):
        def boom(url, params):
            raise ConnectionError

        with self.assertRaises(OSError):
            _finder(boom).lookup("Artist", "Song")


class JobTest(_Base):
    def test_local_audio_and_existing_covers_are_untouched(self):
        with tempfile.NamedTemporaryFile(suffix=".mp3") as audio:
            local = _track("Local", source_path=audio.name)
            covered = _track("Covered", img_url="data:x")
            self.assertFalse(needs_cover(local))
            net = _Net()
            batches = self.run_job(ImportCoverJobs(_finder(net)), [local, covered])
        self.assertEqual((net.calls, batches), ([], []))
        self.assertTrue(needs_cover(_track("Gone", source_path="/nope/a.mp3")))

    def test_same_artist_without_album_never_shares_a_cover(self):
        tracks = [_track("One"), _track("Two"), _track("Ghost")]
        net = _Net(unknown={"Ghost"})
        found = dict((t.name, u) for b in self.run_job(ImportCoverJobs(_finder(net)), tracks) for t, u in b)
        self.assertEqual(found, {"One": _url("Artist", "One"), "Two": _url("Artist", "Two")})

    def test_duplicates_and_negative_cache(self):
        net = _Net(unknown={"Ghost"})
        jobs = ImportCoverJobs(_finder(net))
        tracks = [_track("One", tid="a"), _track("one", tid="b"), _track("Ghost")]
        batches = self.run_job(jobs, tracks)
        self.assertEqual(sorted(t.id for b in batches for t, _ in b), ["a", "b"])
        calls = len(net.calls)
        self.assertEqual(calls, 3)  # One en Deezer; Ghost en Deezer e iTunes
        self.run_job(jobs, tracks)
        self.assertEqual(len(net.calls), calls)

    def test_covers_online_off_does_nothing(self):
        self.online.return_value = False
        net = _Net()
        self.assertEqual(self.run_job(ImportCoverJobs(_finder(net)), [_track("One")]), [])
        self.assertEqual(net.calls, [])

    def test_results_arrive_in_batches(self):
        tracks = [_track(f"S{i}") for i in range(45)]
        batches = self.run_job(ImportCoverJobs(_finder(_Net())), tracks)
        self.assertEqual(sum(map(len, batches)), 45)
        self.assertGreaterEqual(len(batches), 3)
        self.assertLessEqual(max(map(len, batches)), 21)

    def test_resume_only_once_per_session(self):
        net = _Net(unknown={"Ghost"})
        jobs = ImportCoverJobs(_finder(net))
        self.run_job(jobs, [_track("One")], once=True)
        self.run_job(jobs, [_track("Two")], once=True)
        self.assertEqual(len(net.calls), 1)

    def test_stale_load_generation_is_discarded(self):
        state = SimpleNamespace(_load_gen=1, tracks=[_track("One")], notify=mock.Mock())

        def next_load():
            state._load_gen += 1

        jobs = ImportCoverJobs(_finder(_Net(before=next_load)))

        async def main():
            await jobs.start_for_loaded(state, state.tracks)

        asyncio.run(main())
        self.assertEqual(state.tracks[0].img_url, "")
        state.notify.assert_not_called()

    def test_loaded_playlist_gets_covers_on_the_same_objects(self):
        track = _track("One")
        state = SimpleNamespace(_load_gen=1, tracks=[track], notify=mock.Mock())
        jobs = ImportCoverJobs(_finder(_Net()))

        async def main():
            await jobs.start_for_loaded(state, [track])

        asyncio.run(main())
        self.assertEqual(track.img_url, _url("Artist", "One"))
        state.notify.assert_called_once()

    def test_close_cancels_running_jobs(self):
        jobs = ImportCoverJobs(_finder(_Net(status={"deezer": 429, "itunes": 429})))

        async def main():
            task = jobs.start("k", [_track("One"), _track("Two"), _track("Three")], mock.Mock())
            await asyncio.sleep(0.05)
            await asyncio.wait_for(jobs.close(), 5)
            self.assertTrue(task.cancelled())
            self.assertIsNone(jobs.start("k", [_track("Four")], mock.Mock()))

        asyncio.run(main())


class LibraryImportTest(_Base):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.dir = self.root / "manifests"
        patcher = mock.patch.object(local_manifests, "LOCAL_PLAYLISTS_DIR", self.dir)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.source = self.root / "mix.txt"
        self.source.write_text("Artist - One\nArtist - Two\n", encoding="utf-8")

    def run_import(self, net, during=None):
        jobs = ImportCoverJobs(_finder(net))
        state = LibraryState(cover_jobs=jobs)
        seen = []
        state.subscribe_covers(lambda path, _id, covers: seen.append(covers))

        async def main():
            manifest = await state.import_playlist_from_file(str(self.source))
            if during:
                during(Path(manifest.path))
            await asyncio.gather(*jobs._tasks.values())
            return manifest

        return asyncio.run(main()), seen, state

    def test_covers_are_persisted_and_announced(self):
        manifest, seen, _ = self.run_import(_Net())
        saved = local_manifests.load_local_manifest(manifest.path)
        self.assertEqual([t.img_url for t in saved.tracks],
                         [_url("Artist", "One"), _url("Artist", "Two")])
        self.assertEqual(sorted(saved.cover_urls), sorted(t.img_url for t in saved.tracks))
        self.assertEqual(len(seen[-1]), 2)

    def test_deleted_manifest_is_not_resurrected(self):
        manifest, seen, _ = self.run_import(_Net(), during=lambda path: path.unlink())
        self.assertFalse(Path(manifest.path).exists())
        self.assertEqual(seen, [])

    def test_user_edits_during_the_job_are_kept(self):
        def edit(path):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["name"] = "Renamed"
            data["tracks"].reverse()
            data["tracks"][0]["img_url"] = "https://mine.example/c.jpg"  # Two
            data["tracks"][1]["extra"] = 7
            path.write_text(json.dumps(data), encoding="utf-8")

        manifest, _, _ = self.run_import(_Net(), during=edit)
        data = json.loads(Path(manifest.path).read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "Renamed")
        self.assertEqual([(t["title"], t["img_url"]) for t in data["tracks"]],
                         [("Two", "https://mine.example/c.jpg"), ("One", _url("Artist", "One"))])
        self.assertEqual(data["tracks"][1]["extra"], 7)

    def test_custom_playlist_cover_is_respected(self):
        def edit(path):
            data = json.loads(path.read_text(encoding="utf-8"))
            data["img_url"] = "https://mine.example/front.jpg"
            path.write_text(json.dumps(data), encoding="utf-8")

        manifest, _, _ = self.run_import(_Net(), during=edit)
        data = json.loads(Path(manifest.path).read_text(encoding="utf-8"))
        self.assertEqual(data["img_url"], "https://mine.example/front.jpg")

    def test_reopening_resumes_once_per_session(self):
        manifest, _, _ = self.run_import(_Net(status={"deezer": 500, "itunes": 500}))
        net = _Net()
        jobs = ImportCoverJobs(_finder(net))
        state = LibraryState(cover_jobs=jobs)

        async def main():
            for _ in range(2):
                state.resume_import_covers(local_manifests.load_local_manifest(manifest.path))
                await asyncio.gather(*jobs._tasks.values())

        asyncio.run(main())
        self.assertEqual(len(net.calls), 2)
        self.assertTrue(all(t.img_url for t in local_manifests.load_local_manifest(manifest.path).tracks))


class RepaintTest(unittest.TestCase):
    def test_detail_view_repaints_only_the_thumbnail(self):
        import flet as ft

        from ui.views.playlist_detail_view import PlaylistDetailView

        track = _track("One", tid="a")
        thumb = ft.Container()
        view = SimpleNamespace(
            _unmounted=False, _loading=False, _tracks=[track], _import_covers_shown=set(),
            _native_list=None, _row_thumbs={id(track): thumb},
        )
        PlaylistDetailView.apply_import_covers(view, {"a": _url("Artist", "One")})
        self.assertEqual(track.img_url, _url("Artist", "One"))
        self.assertIsInstance(thumb.content, ft.Image)

    def test_compact_row_refresh_shows_the_new_cover(self):
        from ui.mobile.manage_mobile import CompactTrackRow

        track = _track("One")
        row = CompactTrackRow(track, on_tap=mock.Mock(), on_toggle=mock.Mock(), on_menu=mock.Mock())
        before = row._thumb.content
        track.img_url = _url("Artist", "One")
        self.assertTrue(row.refresh(track, notify=False))
        self.assertIsNot(row._thumb.content, before)


if __name__ == "__main__":
    unittest.main()
