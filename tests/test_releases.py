"""Pruebas para services/releases.py (lanzamientos recientes con caché en disco)."""
from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from unittest.mock import patch

import services.releases as releases_mod
from services.releases import fetch_artist_images, fetch_recent_releases


class _FakeResp:
    def __init__(self, payload: dict, ok: bool = True) -> None:
        self._payload = payload
        self.ok = ok

    def json(self) -> dict:
        return self._payload


class _FakeSession:
    def __init__(self, responses: dict[str, dict]) -> None:
        self.responses = responses
        self.calls: list[str] = []

    def get(self, url: str, params=None, timeout=6.0):
        self.calls.append(url)
        if "search/artist" in url:
            q = (params or {}).get("q", "")
            return _FakeResp(self.responses.get(f"search:{q}", {"data": []}))
        return _FakeResp(self.responses.get(url, {"data": []}))

    def close(self) -> None:
        pass


class TestReleasesService(unittest.TestCase):
    def setUp(self) -> None:
        releases_mod._ARTIST_IMAGE_MEM.clear()
        self.addCleanup(releases_mod._ARTIST_IMAGE_MEM.clear)

    def test_filters_window_reissues_owned_and_uses_disk_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            sess = _FakeSession({
                "search:Daft Punk": {"data": [{"id": 27, "name": "Daft Punk"}]},
                "https://api.deezer.com/artist/27/albums": {
                    "data": [
                        {
                            "id": 1, "title": "Fresh Single", "release_date": "2026-12-10",
                            "record_type": "single", "cover_big": "https://img/fresh.jpg",
                        },
                        {
                            "id": 2, "title": "Discovery (Deluxe Remaster)", "release_date": "2026-12-01",
                            "record_type": "album", "cover_big": "https://img/remaster.jpg",
                        },
                        {
                            "id": 3, "title": "Already Owned EP", "release_date": "2026-11-20",
                            "record_type": "ep", "cover_big": "https://img/owned.jpg",
                        },
                        {
                            "id": 4, "title": "Too Old Album", "release_date": "2025-01-01",
                            "record_type": "album", "cover_big": "https://img/old.jpg",
                        },
                    ]
                },
            })
            first = fetch_recent_releases(
                ["Daft Punk"],
                owned_albums=[("Daft Punk", "Already Owned EP")],
                window_days=120,
                cache_path=cache_path,
                today=date(2026, 12, 20),
                session=sess,
            )
            self.assertEqual(len(first), 1)
            self.assertEqual(first[0].title, "Fresh Single")
            self.assertEqual(first[0].record_type, "single")
            self.assertEqual(len(sess.calls), 2)

            # Segunda llamada usa caché en disco: 0 llamadas HTTP nuevas
            second = fetch_recent_releases(
                ["Daft Punk"],
                owned_albums=[("Daft Punk", "Already Owned EP")],
                window_days=120,
                cache_path=cache_path,
                today=date(2026, 12, 20),
                session=sess,
            )
            self.assertEqual(second, first)
            self.assertEqual(len(sess.calls), 2)

    def test_fetch_artist_images_memory_disk_ttl_exact_match_and_resilience(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            sess = _FakeSession({
                "search:Daft Punk": {"data": [
                    {"id": 999, "name": "Daft Punk Tribute", "picture_big": "https://img/wrong.jpg"},
                    {"id": 27, "name": "Daft Punk", "picture_big": "https://img/daft.jpg"},
                ]},
                "search:Ghost Artist": {"data": [
                    {"id": 500, "name": "Completely Different", "picture_big": "https://img/other.jpg"},
                ]},
            })
            first = fetch_artist_images(
                ["Daft Punk", "Ghost Artist"],
                cache_path=cache_path,
                now_ts=1000.0,
                session=sess,
            )
            # No cae en rows[0] sin coincidencia exacta de artist_key
            self.assertEqual(first, {"daft punk": "https://img/daft.jpg"})
            self.assertEqual(len(sess.calls), 2)

            # Hit en memoria: 0 llamadas HTTP incluso si cambia el contenido en disco
            mem_hit = fetch_artist_images(
                ["Daft Punk"],
                cache_path=cache_path,
                now_ts=1005.0,
                session=sess,
            )
            self.assertEqual(mem_hit, {"daft punk": "https://img/daft.jpg"})
            self.assertEqual(len(sess.calls), 2)

            # Tras limpiar memoria, hit en disco dentro de TTL: 0 llamadas HTTP
            releases_mod._ARTIST_IMAGE_MEM.clear()
            disk_hit = fetch_artist_images(
                ["Daft Punk"],
                cache_path=cache_path,
                ttl_seconds=100.0,
                now_ts=1050.0,
                session=sess,
            )
            self.assertEqual(disk_hit, {"daft punk": "https://img/daft.jpg"})
            self.assertEqual(len(sess.calls), 2)

            # TTL expirado: vuelve a consultar
            releases_mod._ARTIST_IMAGE_MEM.clear()
            sess.responses["search:Daft Punk"] = {
                "data": [{"id": 27, "name": "Daft Punk", "picture_big": "https://img/daft-v2.jpg"}]
            }
            expired = fetch_artist_images(
                ["Daft Punk"],
                cache_path=cache_path,
                ttl_seconds=100.0,
                now_ts=1200.0,
                session=sess,
            )
            self.assertEqual(expired, {"daft punk": "https://img/daft-v2.jpg"})
            self.assertEqual(len(sess.calls), 3)

            # Resiliencia si falla HTTP de un artista
            class _FailingSession(_FakeSession):
                def get(self, url: str, params=None, timeout=6.0):
                    if (params or {}).get("q") == "Broken":
                        raise ConnectionError("network down")
                    return super().get(url, params=params, timeout=timeout)

            releases_mod._ARTIST_IMAGE_MEM.clear()
            resilient = fetch_artist_images(
                ["Broken", "Daft Punk"],
                cache_path=cache_path,
                ttl_seconds=100.0,
                now_ts=1210.0,
                session=_FailingSession({}),
            )
            self.assertEqual(resilient, {"daft punk": "https://img/daft-v2.jpg"})

    def test_releases_and_artist_images_merge_without_clobbering_and_thread_safe(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            sess = _FakeSession({
                "search:Daft Punk": {"data": [
                    {"id": 27, "name": "Daft Punk", "picture_big": "https://img/daft.jpg"}
                ]},
                "https://api.deezer.com/artist/27/albums": {
                    "data": [{
                        "id": 1, "title": "Fresh Single", "release_date": "2026-12-10",
                        "record_type": "single", "cover_big": "https://img/fresh.jpg",
                    }]
                },
                "search:Justice": {"data": [
                    {"id": 42, "name": "Justice", "picture_big": "https://img/justice.jpg"}
                ]},
                "https://api.deezer.com/artist/42/albums": {
                    "data": [{
                        "id": 2, "title": "Hyperdrama", "release_date": "2026-12-05",
                        "record_type": "album", "cover_big": "https://img/hyper.jpg",
                    }]
                },
            })

            def run_images(name: str):
                return fetch_artist_images([name], cache_path=cache_path, session=sess)

            def run_releases(name: str):
                return fetch_recent_releases(
                    [name], cache_path=cache_path, today=date(2026, 12, 20), session=sess
                )

            with ThreadPoolExecutor(max_workers=4) as pool:
                futs = [
                    pool.submit(run_images, "Daft Punk"),
                    pool.submit(run_releases, "Daft Punk"),
                    pool.submit(run_images, "Justice"),
                    pool.submit(run_releases, "Justice"),
                ]
                for fut in futs:
                    fut.result()

            saved = json.loads(cache_path.read_text(encoding="utf-8"))
            artists = saved["artists"]
            for key in ("daft punk", "justice"):
                self.assertIn("picture_url", artists[key])
                self.assertIn("picture_fetched_at", artists[key])
                self.assertIn("ts", artists[key])
                self.assertIn("items", artists[key])

    def test_recent_releases_stale_fallback_save_warning_and_legacy_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache_path = root / "releases_cache.json"
            cache_path.write_text(json.dumps({
                "version": 1,
                "artists": {
                    "daft punk": {
                        "ts": 1.0,
                        "items": [{
                            "artist": "Daft Punk",
                            "title": "Cached Single",
                            "release_date": "2026-12-10",
                            "record_type": "single",
                            "img_url": "https://img/cached.jpg",
                            "release_id": "10",
                        }],
                    }
                },
            }), encoding="utf-8")

            class _DownSession(_FakeSession):
                def get(self, url: str, params=None, timeout=6.0):
                    raise ConnectionError("offline")

            stale = fetch_recent_releases(
                ["Daft Punk"],
                cache_path=cache_path,
                ttl_s=10.0,
                today=date(2026, 12, 20),
                session=_DownSession({}),
            )
            self.assertEqual([r.title for r in stale], ["Cached Single"])

            # _save_cache registra warning cuando falla la escritura
            with patch("services.releases.tempfile.NamedTemporaryFile", side_effect=OSError("disk full")):
                with self.assertLogs("services.releases", level="WARNING") as logs:
                    releases_mod._save_cache(cache_path, {"daft punk": {"ts": 2.0}})
            self.assertTrue(any("No se pudo guardar" in line for line in logs.output))

            # cache_path explícito no consulta legacy CONFIG_DIR / "releases_cache.json"
            legacy_dir = root / "legacy_cfg"
            legacy_dir.mkdir()
            (legacy_dir / "releases_cache.json").write_text(json.dumps({
                "version": 1,
                "artists": {"justice": {"picture_url": "https://img/legacy.jpg", "picture_fetched_at": 9e9}},
            }), encoding="utf-8")
            isolated_path = root / "isolated" / "releases_cache.json"
            with patch.object(releases_mod, "CONFIG_DIR", legacy_dir), patch.object(
                releases_mod, "RELEASES_CACHE_JSON", root / "new_cache" / "releases_cache.json"
            ):
                isolated = fetch_artist_images(["Justice"], cache_path=isolated_path, session=_FakeSession({}))
                self.assertEqual(isolated, {})
                releases_mod._ARTIST_IMAGE_MEM.clear()
                fallback = fetch_artist_images(["Justice"], cache_path=None, session=_FakeSession({}))
                self.assertEqual(fallback, {"justice": "https://img/legacy.jpg"})

    def test_deezer_http_200_error_payload_is_not_cached_and_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            state = {"calls": 0}

            class _Session:
                def get(self, url, params=None, timeout=6.0):
                    state["calls"] += 1
                    if "search/artist" in url:
                        if state["calls"] == 1:
                            return _FakeResp({"error": {"type": "Exception", "message": "Quota", "code": 4}})
                        return _FakeResp({"data": [{"id": 27, "name": "Daft Punk"}]})
                    return _FakeResp({"data": [{
                        "id": 1, "title": "Fresh Single", "release_date": "2026-12-10",
                        "record_type": "single", "cover_big": "https://img/fresh.jpg",
                    }]})

            first = fetch_recent_releases(
                ["Daft Punk"], cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            self.assertEqual(first, [])
            self.assertFalse(cache_path.exists())

            second = fetch_recent_releases(
                ["Daft Punk"], cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            self.assertEqual([r.title for r in second], ["Fresh Single"])
            self.assertTrue(cache_path.exists())

    def test_artist_match_handles_accents_and_collaborations(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"

            class _Session:
                def get(self, url, params=None, timeout=6.0):
                    if "search/artist" in url:
                        q = (params or {}).get("q", "")
                        if q == "beéle":
                            return _FakeResp({"data": [{"id": 7, "name": "Beele"}]})
                        if q == "Canserbero & Apache":
                            return _FakeResp({"data": [
                                {"id": 8, "name": "Apache" * 1},
                                {"id": 9, "name": "Canserbero"},
                            ]})
                        return _FakeResp({"data": []})
                    if "/artist/7/albums" in url:
                        return _FakeResp({"data": [{
                            "id": 70, "title": "Beéle Single", "release_date": "2026-12-12",
                            "record_type": "single", "cover_big": "https://img/b.jpg",
                        }]})
                    if "/artist/9/albums" in url:
                        return _FakeResp({"data": [{
                            "id": 90, "title": "Canserbero Album", "release_date": "2026-12-11",
                            "record_type": "album", "cover_big": "https://img/c.jpg",
                        }]})
                    return _FakeResp({"data": []})

            got = fetch_recent_releases(
                ["beéle", "Canserbero & Apache"],
                cache_path=cache_path,
                today=date(2026, 12, 20),
                session=_Session(),
            )
            self.assertEqual({(r.artist, r.title) for r in got}, {
                ("Beele", "Beéle Single"),
                ("Canserbero", "Canserbero Album"),
            })
            saved = json.loads(cache_path.read_text(encoding="utf-8"))["artists"]
            self.assertTrue(saved["beéle"]["items"])
            self.assertTrue(saved["canserbero & apache"]["items"])

    def test_album_pagination_collects_singles_beyond_first_page(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            calls: list[str] = []
            next_url = "https://api.deezer.com/artist/5/albums?limit=100&index=100"

            class _Session:
                def get(self, url, params=None, timeout=6.0):
                    calls.append(url)
                    if "search/artist" in url:
                        return _FakeResp({"data": [{"id": 5, "name": "Prolific"}]})
                    if url == next_url:
                        return _FakeResp({"data": [{
                            "id": 52, "title": "New Single", "release_date": "2026-12-15",
                            "record_type": "single", "cover_big": "https://img/s.jpg",
                        }]})
                    return _FakeResp({
                        "data": [{
                            "id": 1, "title": "Old Album", "release_date": "2020-01-01",
                            "record_type": "album", "cover_big": "https://img/a.jpg",
                        }],
                        "next": next_url,
                    })

            got = fetch_recent_releases(
                ["Prolific"], cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            self.assertEqual([r.title for r in got], ["New Single"])
            self.assertIn(next_url, calls)

    def test_more_than_eight_artists_rotate_and_keep_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            artists = [f"Artist {i}" for i in range(20)]
            calls = {"n": 0}

            class _Session:
                def get(self, url, params=None, timeout=6.0):
                    calls["n"] += 1
                    if "search/artist" in url:
                        q = (params or {}).get("q", "")
                        idx = int(q.split()[-1])
                        return _FakeResp({"data": [{"id": idx + 1, "name": q}]})
                    idx = int(url.split("/artist/")[1].split("/")[0]) - 1
                    return _FakeResp({"data": [{
                        "id": idx + 1000,
                        "title": f"Release {idx}",
                        "release_date": "2026-12-10",
                        "record_type": "single",
                        "cover_big": f"https://img/{idx}.jpg",
                    }]})

            fetch_recent_releases(
                artists, limit=20, cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            saved = json.loads(cache_path.read_text(encoding="utf-8"))["artists"]
            self.assertEqual(len(saved), 16)
            calls_after_first = calls["n"]

            second = fetch_recent_releases(
                artists, limit=20, cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            saved = json.loads(cache_path.read_text(encoding="utf-8"))["artists"]
            self.assertEqual(len(saved), 20)
            self.assertEqual(len(second), 20)
            self.assertEqual(calls["n"] - calls_after_first, 8)

            calls_before_third = calls["n"]
            fetch_recent_releases(
                artists, limit=20, cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            self.assertEqual(calls["n"], calls_before_third)

    def test_empty_lookup_uses_short_ttl_and_retries(self) -> None:
        import time as _time
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "releases_cache.json"
            state = {"found": False}

            class _Session:
                def get(self, url, params=None, timeout=6.0):
                    if "search/artist" in url:
                        if not state["found"]:
                            return _FakeResp({"data": []})
                        return _FakeResp({"data": [{"id": 3, "name": "Ghost"}]})
                    return _FakeResp({"data": [{
                        "id": 33, "title": "Found Single", "release_date": "2026-12-10",
                        "record_type": "single", "cover_big": "https://img/g.jpg",
                    }]})

            first = fetch_recent_releases(
                ["Ghost"], cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            self.assertEqual(first, [])
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            data["artists"]["ghost"]["ts"] = _time.time() - 7 * 3600
            cache_path.write_text(json.dumps(data), encoding="utf-8")
            state["found"] = True
            second = fetch_recent_releases(
                ["Ghost"], cache_path=cache_path, today=date(2026, 12, 20), session=_Session()
            )
            self.assertEqual([r.title for r in second], ["Found Single"])


if __name__ == "__main__":
    unittest.main()
