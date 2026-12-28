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
        # La clave une la misma colaboración escrita distinto en cada plataforma.
        self.assertEqual(_norm_artist_stat("Bad Bunny, Drake"), _norm_artist_stat("Drake & Bad Bunny"))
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

    def test_collaborations_split_only_with_evidence_in_the_collection(self) -> None:
        cat = build_library_catalog([
            _mk_track("Uno", "Bad Bunny"),
            _mk_track("Dos", "Drake"),
            _mk_track("Tres", "Bad Bunny, Drake"),
            _mk_track("Cuatro", "Bad Bunny & Drake"),
            _mk_track("Cinco", "Karol G, Bad Bunny & Drake"),
            _mk_track("Seis", "Earth, Wind & Fire"),
            _mk_track("Siete", "Simon & Garfunkel"),
        ])
        counts = {g.label: g.track_count for g in cat.artists}
        self.assertEqual(counts, {
            "Bad Bunny": 4, "Drake": 4, "Karol G": 1,
            "Earth, Wind & Fire": 1, "Simon & Garfunkel": 1,
        })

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


class TestLibraryViewsAndCatalogAudit(unittest.TestCase):
    def test_add_songs_reloads_open_playlist_detail(self) -> None:
        from types import SimpleNamespace
        from core.config import LOCAL_LIBRARY_LABEL
        from core.library_models import PlaylistSummary
        from ui.views import library_dialogs

        summary = PlaylistSummary(platform=LOCAL_LIBRARY_LABEL, id="manifest-1", name="Mi Lista")
        reloaded: list[str] = []

        async def _fake_reload() -> None:
            reloaded.append("reloaded")

        captured_on_select: list = []

        class _FakePanel:
            def __init__(self, _page, _seed, *, on_select, **_kw):
                captured_on_select.append(on_select)

            def close(self) -> None:
                pass

        view = SimpleNamespace(
            _page_ref=SimpleNamespace(),
            app_state=SimpleNamespace(),
            library_state=SimpleNamespace(notify=lambda: None),
            _local_item_kind=lambda _s: "manifest",
            _can_edit_remote=lambda _s: True,
            _detail=SimpleNamespace(summary=summary, _unmounted=False, reload=_fake_reload),
        )

        async def _run() -> None:
            with patch("ui.dialogs.recovery_panel.AlternativeSearchPanel", _FakePanel), \
                 patch("ui.components.widgets.show_dialog"), \
                 patch("ui.components.widgets.app_dialog", return_value=SimpleNamespace(on_dismiss=None)), \
                 patch("ui.components.widgets.dialog_action", return_value=SimpleNamespace()), \
                 patch("ui.views.library_dialogs.notify"), \
                 patch("engine.local_manifests.append_tracks_to_manifest", return_value=(object(), 1)):
                library_dialogs._open_add_songs_dialog(view, summary)
                self.assertEqual(len(captured_on_select), 1)
                cand = SimpleNamespace(track=_mk_track("Nueva", "Artista", track_id="t9"))
                await captured_on_select[0](cand)
                await asyncio.sleep(0.05)

        asyncio.run(_run())
        self.assertEqual(reloaded, ["reloaded"])

    def test_filter_menu_in_catalog_does_not_mutate_global_sort_or_playlist_filters(self) -> None:
        from types import SimpleNamespace
        from ui.views import library_filters
        from ui.views.library_catalog_view import ARTISTS_TAB_KEY

        captured_actions: list = []
        catalog_sorts: list[tuple[str, str]] = []
        global_sorts: list[int] = []

        view = SimpleNamespace(
            _platform=ARTISTS_TAB_KEY,
            _active_filters=set(),
            _sort_mode=0,
            _catalog_sort={},
            _page_ref=SimpleNamespace(),
            _toggle_filter=lambda k: None,
            _clear_filters=lambda: None,
            _sync_filter_btn_label=lambda: None,
            _set_sort_mode=lambda m: global_sorts.append(m),
            _set_catalog_sort=lambda tab, mode: catalog_sorts.append((tab, mode)),
            _on_refresh=lambda: None,
        )

        with patch(
            "ui.views.library_filters.show_context_menu",
            side_effect=lambda _page, actions, **_kw: captured_actions.extend(actions),
        ):
            library_filters._open_filter_menu(view)

        # No debe ofrecer filtros de playlist ni llamar _set_sort_mode global
        for act in captured_actions:
            act.on_click()
        self.assertEqual(global_sorts, [])
        self.assertGreater(len(catalog_sorts), 0)

    def test_catalog_load_error_stops_retrying_and_shows_error_state(self) -> None:
        from types import SimpleNamespace
        import flet as ft
        from ui.views import library_sections
        from ui.views.library_catalog_view import ARTISTS_TAB_KEY

        load_calls = 0

        def _failing_loader():
            nonlocal load_calls
            load_calls += 1
            raise RuntimeError("boom catalog")

        async def _run() -> None:
            view = SimpleNamespace(
                visible=True,
                _detail=None,
                _platform=ARTISTS_TAB_KEY,
                _catalog=None,
                _catalog_loading=False,
                _catalog_dirty=True,
                _catalog_sort={},
                _catalog_gen=0,
                _catalog_card_cache={},
                _search_query="",
                _page_ref=SimpleNamespace(width=1100),
                _rebuild_platform_selector=lambda: None,
                _lib_bar=SimpleNamespace(visible=False),
                _sort_btn=SimpleNamespace(visible=True),
                _add_folder_btn=SimpleNamespace(visible=True),
                _import_manifest_btn=SimpleNamespace(visible=True),
                _local_seg=SimpleNamespace(visible=True),
                _local_legend=SimpleNamespace(visible=True),
                _filter_chip_btns={},
                _loading_bar=SimpleNamespace(value=0, visible=False),
                _status_text=SimpleNamespace(value=""),
                _status_row=None,
                _result_count_text=SimpleNamespace(value=""),
                _catalog_list=SimpleNamespace(controls=[], padding=None),
                _catalog_stack=SimpleNamespace(controls=[]),
                _catalog_pane=SimpleNamespace(controls=[], visible=False),
                _grid=SimpleNamespace(visible=True),
                _empty=SimpleNamespace(visible=False),
                _filter_empty=SimpleNamespace(visible=False),
                _on_platform_select=lambda _p: None,
                _set_catalog_sort=lambda _k, _m: None,
            )
            view._request_catalog = lambda force=False: library_sections._request_catalog(view, force=force)
            view._refresh = lambda: library_sections._refresh_catalog(view, ARTISTS_TAB_KEY)

            with patch("core.library_catalog.load_library_catalog", side_effect=_failing_loader):
                library_sections._refresh_catalog(view, ARTISTS_TAB_KEY)
                await asyncio.sleep(0.08)

            self.assertEqual(load_calls, 1)
            self.assertFalse(view._loading_bar.visible)
            self.assertTrue(len(view._catalog_list.controls) > 0)

        asyncio.run(_run())

    def test_catalog_changes_during_load_trigger_followup_reload(self) -> None:
        from types import SimpleNamespace
        from core.library_catalog import build_library_catalog
        from ui.views import library_sections
        from ui.views.library_catalog_view import ARTISTS_TAB_KEY

        calls = 0
        cat_v1 = build_library_catalog([_mk_track("Old", "Artist 1")])
        cat_v2 = build_library_catalog([_mk_track("Old", "Artist 1"), _mk_track("New", "Artist 2")])

        async def _run() -> None:
            started = asyncio.Event()
            release = asyncio.Event()
            loop = asyncio.get_running_loop()

            def _loader():
                nonlocal calls
                calls += 1
                if calls == 1:
                    loop.call_soon_threadsafe(started.set)
                    import time
                    deadline = time.monotonic() + 2.0
                    while not release.is_set() and time.monotonic() < deadline:
                        time.sleep(0.01)
                    return cat_v1
                return cat_v2

            view = SimpleNamespace(
                visible=True,
                _detail=None,
                _platform=ARTISTS_TAB_KEY,
                _catalog=None,
                _catalog_loading=False,
                _catalog_dirty=True,
                _local_dirty=False,
                _catalog_card_cache={},
                _refresh=lambda: None,
            )
            view._request_catalog = lambda force=False: library_sections._request_catalog(view, force=force)

            with patch("core.library_catalog.load_library_catalog", side_effect=_loader):
                library_sections._request_catalog(view)
                await asyncio.wait_for(started.wait(), timeout=2.0)
                # Simular cambio de biblioteca mientras la carga 1 está en curso
                library_sections._invalidate_local(view)
                release.set()
                for _ in range(50):
                    if calls >= 2 and not view._catalog_loading:
                        break
                    await asyncio.sleep(0.02)

            self.assertEqual(calls, 2)
            self.assertIs(view._catalog, cat_v2)

        asyncio.run(_run())

    def test_playlist_card_remove_label_specifies_platform_for_remote(self) -> None:
        from core.config import LOCAL_LIBRARY_LABEL
        from core.library_models import PlaylistSummary
        from ui.components.playlist_card import PlaylistCard

        remote_summary = PlaylistSummary(platform="Spotify", id="sp-1", name="Remote PL")
        local_summary = PlaylistSummary(platform=LOCAL_LIBRARY_LABEL, id="loc-1", name="Local PL")

        remote_card = PlaylistCard(remote_summary, on_remove=lambda _s: None)
        local_card = PlaylistCard(local_summary, on_remove=lambda _s: None)

        remote_labels = [a.label for a in remote_card.context_actions()]
        local_labels = [a.label for a in local_card.context_actions()]

        self.assertTrue(
            any("Spotify" in lbl for lbl in remote_labels),
            f"Expected platform name in remote remove label, got {remote_labels}",
        )
        self.assertFalse(any("Spotify" in lbl for lbl in local_labels))

    def test_catalog_cards_expose_context_menu_button_and_right_click(self) -> None:
        import flet as ft
        from core.library_catalog import build_library_catalog
        from ui.components.context_menu import ContextMenuAction
        from ui.views.library_catalog_view import build_catalog_card

        cat = build_library_catalog([_mk_track("Song", "Artist X", album="Album Y")])
        artist_group = cat.artists[0]
        album_group = cat.albums[0]
        actions = [ContextMenuAction("Abrir", on_click=lambda: None)]

        def _has_gesture_detector(ctrl: ft.Control) -> bool:
            if isinstance(ctrl, ft.GestureDetector) and (
                ctrl.on_secondary_tap_down is not None or ctrl.on_secondary_tap_up is not None
            ):
                return True
            content = getattr(ctrl, "content", None)
            if isinstance(content, ft.Control) and _has_gesture_detector(content):
                return True
            for child in getattr(ctrl, "controls", None) or ():
                if isinstance(child, ft.Control) and _has_gesture_detector(child):
                    return True
            return False

        from core.i18n import t as _t
        expected_tooltip = _t("library.catalog.options_tooltip")

        def _has_dots_button(ctrl: ft.Control) -> bool:
            if getattr(ctrl, "tooltip", None) == expected_tooltip:
                return True
            content = getattr(ctrl, "content", None)
            if isinstance(content, ft.Control) and _has_dots_button(content):
                return True
            for child in getattr(ctrl, "controls", None) or ():
                if isinstance(child, ft.Control) and _has_dots_button(child):
                    return True
            return False

        for grp in (artist_group, album_group):
            card = build_catalog_card(
                grp,
                on_open=lambda _g: None,
                on_context_actions=lambda _g: actions,
            )
            self.assertTrue(_has_gesture_detector(card), f"Missing right-click GestureDetector for {grp.kind}")
            self.assertTrue(_has_dots_button(card), f"Missing context menu button for {grp.kind}")

    def test_hydrate_artist_photos_respects_covers_online_setting(self) -> None:
        import flet as ft
        from ui.views.library_catalog_view import hydrate_artist_photos

        holder = ft.Container()
        holder._artist_key = "daft_punk"
        called = False

        def _fake_resolve(_name: str):
            nonlocal called
            called = True
            return None

        async def _run() -> None:
            with patch("services.settings_store.get_covers_online", return_value=False), \
                 patch("services.covers.resolve_artist_photo_path", side_effect=_fake_resolve):
                await hydrate_artist_photos([("Daft Punk", holder)], is_stale=lambda: False)

        asyncio.run(_run())
        self.assertFalse(called)


class LibraryGridBatchTests(unittest.TestCase):
    """En móvil la rejilla se monta por tandas y sincronizar no la rehace."""

    def _view(self, compact: bool, total: int = 60):
        from types import SimpleNamespace

        import flet as ft

        from ui.views import library_cards

        made: list[int] = []
        view = SimpleNamespace(
            _page_ref=SimpleNamespace(width=384, height=800), _card_width=lambda: 113, _grid=ft.ListView(),
        )
        row = ft.Row(wrap=True)
        view._grid.controls = [row]

        def make(i):
            made.append(i)
            return ft.Container(data=i)

        def fill(key=("Apple Music",)):
            with patch("ui.mobile.is_compact", return_value=compact):
                library_cards._fill_grid(view, row, list(range(total)), make, key)

        def scroll(pixels, extent=1000):
            with patch("ui.mobile.is_compact", return_value=compact):
                library_cards._on_grid_scroll(
                    view, SimpleNamespace(pixels=pixels, max_scroll_extent=extent, viewport_dimension=600))

        return view, row, made, fill, scroll

    def test_phone_builds_what_is_visible_and_the_rest_on_scroll(self) -> None:
        view, row, made, fill, scroll = self._view(compact=True)
        fill()
        first = len(row.controls)
        self.assertLess(first, 30)
        scroll(0)
        self.assertEqual(len(row.controls), first)
        for _ in range(10):
            scroll(900)
        self.assertEqual([c.data for c in row.controls], list(range(60)))
        self.assertEqual(made, list(range(60)))
        self.assertIsNone(view._grid_pending)

    def test_same_list_keeps_what_was_loaded_and_another_starts_over(self) -> None:
        _view, row, _made, fill, scroll = self._view(compact=True)
        fill()
        first = len(row.controls)
        scroll(900)
        loaded = len(row.controls)
        self.assertGreater(loaded, first)
        fill()
        self.assertEqual(len(row.controls), loaded)
        fill(("Spotify",))
        self.assertEqual(len(row.controls), first)

    def test_first_rows_show_at_once_and_the_screen_completes_by_itself(self) -> None:
        import asyncio

        view, row, made, fill, _scroll = self._view(compact=True)

        async def main():
            view._page_ref.run_task = lambda fn, *args: asyncio.ensure_future(fn(*args))
            fill()
            first = len(row.controls)
            await asyncio.sleep(0.4)
            screen = len(row.controls)
            fill(("Spotify",))
            fill(("Apple Music",))  # la primera carga queda cancelada, sin mezclarse
            await asyncio.sleep(0.4)
            return first, screen, len(row.controls)

        first, screen, again = asyncio.run(main())
        self.assertLessEqual(first, 6)
        self.assertGreater(screen, first)
        self.assertEqual(again, screen)
        self.assertEqual([c.data for c in row.controls], list(range(screen)))
        self.assertLess(len(made), 60)

    def test_turning_the_phone_resizes_every_card_or_none(self) -> None:
        view, row, _made, fill, scroll = self._view(compact=True)
        fill()
        first = len(row.controls)
        refreshed: list[bool] = []
        view._refresh = lambda: refreshed.append(True)
        view._card_width = lambda: 180
        scroll(900)
        self.assertEqual((len(row.controls), refreshed), (first, [True]))

    def test_desktop_builds_everything(self) -> None:
        _view, row, _made, fill, _scroll = self._view(compact=False)
        fill()
        self.assertEqual(len(row.controls), 60)


if __name__ == "__main__":
    unittest.main()
