"""Pruebas de regresión de auditoría fase 2 para Biblioteca y catálogo."""

from __future__ import annotations

import asyncio
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from core.library_catalog import (
    build_library_catalog,
    catalog_letter_bucket,
    _extract_year,
)
from core.listening import ExternalListen
from core.models import Track
from core.statistics import (
    _norm_artist_stat,
    _norm_genre_stat,
    listening_statistics,
)


def _mk_track(
    name: str,
    artist: str = "",
    *,
    album: str = "",
    genre: str = "",
    release_date: str = "",
    source_path: str = "",
    platform: str = "Local",
    track_id: str = "",
) -> Track:
    return Track(
        id=track_id or f"{artist}-{name}",
        name=name,
        artist=artist,
        album=album,
        duration="3:00",
        img_url="",
        genre=genre,
        release_date=release_date,
        source_path=source_path,
        platform=platform,
    )


class TestCoreStatisticsAndCatalog(unittest.TestCase):
    def test_artist_and_genre_preserve_band_and_compound_names(self) -> None:
        self.assertEqual(_norm_artist_stat("Earth, Wind & Fire"), "earth wind & fire")
        self.assertEqual(_norm_artist_stat("Simon & Garfunkel"), "simon & garfunkel")
        self.assertEqual(_norm_artist_stat("Tyler, The Creator"), "tyler the creator")
        self.assertEqual(_norm_artist_stat("Artist A feat. Artist B"), "artist a | artist b")
        self.assertEqual(_norm_artist_stat("Artist A ft. Artist B"), "artist a | artist b")

        self.assertEqual(_norm_genre_stat("Drum and Bass"), "drum and bass")
        self.assertEqual(_norm_genre_stat("Rock & Roll"), "rock & roll")
        self.assertEqual(_norm_genre_stat("Rock / Pop"), "pop | rock")

        cat = build_library_catalog([
            _mk_track("September", "Earth, Wind & Fire", genre="Drum and Bass"),
            _mk_track("Sound of Silence", "Simon & Garfunkel"),
            _mk_track("Earfquake", "Tyler, The Creator"),
        ])
        labels = [g.label for g in cat.artists]
        self.assertIn("Earth, Wind & Fire", labels)
        self.assertIn("Simon & Garfunkel", labels)
        self.assertIn("Tyler, The Creator", labels)
        self.assertNotIn("Fire", labels)
        self.assertNotIn("Garfunkel", labels)
        self.assertNotIn("The Creator", labels)
        self.assertEqual([g.label for g in cat.genres], ["Drum and Bass"])

    def test_external_listen_uses_local_timezone_by_default(self) -> None:
        # 2026-02-03 02:00 UTC es 2026-02-02 21:00 en UTC-5.
        utc_instant = datetime(2026, 2, 3, 2, 0, tzinfo=timezone.utc)
        ext = ExternalListen("lastfm", "acc", "ref-1", utc_instant, anchor="started")
        fake_local_tz = timezone(timedelta(hours=-5))
        with patch("core.statistics._default_local_tz", return_value=fake_local_tz):
            stats = listening_statistics([ext])
        self.assertEqual(stats.days, {"2026-02-02": 1})
        self.assertEqual(stats.hours, {21: 1})

    def test_catalog_unknown_artist_historical_and_yyyymmdd_years_and_eszett(self) -> None:
        self.assertEqual(_extract_year("1895"), "1895")
        self.assertEqual(_extract_year("1750-03-21"), "1750")
        self.assertEqual(_extract_year("20240512"), "2024")
        self.assertEqual(catalog_letter_bucket("ßeta"), "S")
        self.assertEqual(len(catalog_letter_bucket("ßeta")), 1)

        tracks = [
            _mk_track("Sin Artista", "", release_date="1895"),
            _mk_track("Fecha Compacta", "ßeta", release_date="20240512"),
        ]
        cat = build_library_catalog(tracks)
        artist_tracks_total = sum(g.track_count for g in cat.artists)
        self.assertEqual(artist_tracks_total, 2)
        unknown_groups = [g for g in cat.artists if g.key == "__unknown_artist__"]
        self.assertEqual(len(unknown_groups), 1)
        self.assertEqual(unknown_groups[0].track_count, 1)

        year_labels = [g.label for g in cat.years]
        self.assertIn("1895", year_labels)
        self.assertIn("2024", year_labels)


class TestPlaylistDetailAudit(unittest.TestCase):
    def test_download_once_runs_disk_matching_off_ui_thread(self) -> None:
        import threading
        from types import SimpleNamespace
        from ui.views import playlist_detail_downloads

        main_tid = threading.get_ident()
        match_tids: list[int] = []
        downloaded_batches: list[list[Track]] = []
        tr = _mk_track("Song 1", "Artist 1", platform="Spotify", track_id="sp1")

        async def _run() -> None:
            done_evt = asyncio.Event()
            tasks: list[asyncio.Task] = []

            def _run_task(coro_fn):
                t = asyncio.create_task(coro_fn())
                tasks.append(t)
                return t

            def _match_local_files():
                match_tids.append(threading.get_ident())
                return 0

            def _download_tracks(missing, **_kw):
                downloaded_batches.append(list(missing))
                done_evt.set()
                return None

            view = SimpleNamespace(
                app_state=SimpleNamespace(download_state=None, download_tracks=_download_tracks),
                _tracks=[tr],
                _unmounted=False,
                _page_ref=SimpleNamespace(run_task=_run_task),
                _match_local_files=_match_local_files,
                _update_header_play_count=lambda: None,
                _play_all_btn=None,
                _shuffle_btn=None,
                _mark_tracks_downloading=lambda _m: None,
                _downloading_track_ids=set(),
                _download_context=lambda: {"destination_dir": "", "playlist_name": "P", "platform": "Spotify"},
                _watch_download_task=lambda _task, _tracks: None,
                _on_open_downloads=None,
            )
            with patch("ui.views.playlist_detail_downloads.notify"):
                playlist_detail_downloads._download_once(view)
                # Debe haber encolado la preparación en segundo plano sin correr _match_local_files en el hilo principal.
                await asyncio.wait_for(done_evt.wait(), timeout=2.0)
                if tasks:
                    await asyncio.gather(*tasks)

        asyncio.run(_run())
        self.assertEqual(len(match_tids), 1)
        self.assertNotEqual(match_tids[0], main_tid)
        self.assertEqual(len(downloaded_batches), 1)
        self.assertEqual(downloaded_batches[0], [tr])

    def test_empty_playlist_and_disconnected_folder_show_explanation(self) -> None:
        from types import SimpleNamespace
        import flet as ft
        from core.config import LOCAL_LIBRARY_LABEL
        from core.library_models import PlaylistSummary
        from ui.views import playlist_detail_selection

        def _make_view(*, is_local: bool, folder_id: str) -> SimpleNamespace:
            return SimpleNamespace(
                _cancel_batch_task=lambda: None,
                _row_checkboxes={},
                _row_containers={},
                _action_containers={},
                _load_gen=1,
                _visible_tracks=lambda: [],
                _search_query="",
                _search_count=SimpleNamespace(value=""),
                _tracks=[],
                _filter_empty_box=SimpleNamespace(visible=False),
                _list_view=SimpleNamespace(visible=False, controls=[]),
                _detail_header=ft.Container(key="hdr"),
                _tracks_header=ft.Container(key="tracks_hdr"),
                _has_file_by_id={},
                _unmounted=False,
                _sync_selection_ui=lambda notify_ui=False: None,
                _is_local=is_local,
                _is_manifest=False,
                summary=PlaylistSummary(
                    platform=LOCAL_LIBRARY_LABEL if is_local else "Spotify",
                    id=folder_id,
                    name="Lista",
                ),
            )

        # 1. Playlist vacía normal
        v_empty = _make_view(is_local=False, folder_id="pl-empty")
        playlist_detail_selection._render_visible_tracks(v_empty, update_ui=False)
        self.assertEqual(len(v_empty._list_view.controls), 2)
        self.assertIsNot(v_empty._list_view.controls[1], v_empty._tracks_header)

        # 2. Carpeta local desconectada / inexistente
        v_missing = _make_view(is_local=True, folder_id="Z:\\carpeta_inexistente_melo_audit_99999")
        playlist_detail_selection._render_visible_tracks(v_missing, update_ui=False)
        self.assertEqual(len(v_missing._list_view.controls), 2)
        self.assertIsNot(v_missing._list_view.controls[1], v_missing._tracks_header)

    def test_playable_context_and_play_all_use_has_file_map_without_disk_stat(self) -> None:
        from types import SimpleNamespace
        from ui.views.playlist_detail_view import PlaylistDetailView

        tr1 = _mk_track("T1", "A1", source_path="C:\\fake\\t1.mp3", platform="Spotify", track_id="1")
        tr2 = _mk_track("T2", "A2", source_path="", platform="Spotify", track_id="2")
        played_items: list = []

        view = SimpleNamespace(
            _tracks=[tr1, tr2],
            _has_file_by_id={id(tr1): True, id(tr2): False},
            _is_local=False,
            _is_manifest=False,
            _stream_enabled=lambda: False,
            _has_disk_file=PlaylistDetailView._has_disk_file.__get__(object()),
            _record_recent=lambda: None,
            _page_ref=SimpleNamespace(),
            player_bar=SimpleNamespace(play_files=lambda items, start_index=0: played_items.extend(items)),
        )
        # Bind helper methods from PlaylistDetailView
        view._playable_context = PlaylistDetailView._playable_context.__get__(view)
        if hasattr(PlaylistDetailView, "_track_has_file"):
            view._track_has_file = PlaylistDetailView._track_has_file.__get__(view)
        view._on_play_all = PlaylistDetailView._on_play_all.__get__(view)

        with patch("ui.views.playlist_detail_view.os.path.isfile", side_effect=AssertionError("disk stat called!")), \
             patch("ui.views.playlist_detail_view.notify"):
            tracks, with_remote = view._playable_context()
            self.assertEqual(tracks, [tr1])
            self.assertFalse(with_remote)
            view._on_play_all()
            self.assertEqual(len(played_items), 1)
            self.assertEqual(played_items[0][0], "C:\\fake\\t1.mp3")


if __name__ == "__main__":
    unittest.main()
