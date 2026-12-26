"""Tests de regresión para vistas pre-release M2 (Home, Library, Flow, Sync, Config)."""

from __future__ import annotations

import asyncio
import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
from core.models import Track
from core.playlist_sync import DownloadTarget, PlaylistRef, SyncLink, SyncResult, SyncStatus
from engine.flow import artist_key
from services import settings_store
from services.covers import CoverResolution
from services.flow import FlowService
import ui.views.config_view as config_view_mod
import ui.views.home_view as home_view_mod
import ui.views.sync_view as sync_view_mod
from ui.views.config_view import ConfigView
from ui.views.flow_view import FlowView
from ui.views.home_view import HomeView
from ui.views.library_view import ALL_PLAYLISTS_TAB_KEY, HOME_TAB_KEY, LibraryView
from ui.views.sync_view import SyncView


def _mock_page(width: float = 1280.0, height: float = 800.0) -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.overlay = []
    page.services = []
    page.window = MagicMock()
    page.window.width = width

    def _run_task(coro_fn, *args, **kwargs):
        coro = coro_fn(*args, **kwargs)
        if hasattr(coro, "close"):
            coro.close()
        return MagicMock()

    page.run_task = MagicMock(side_effect=_run_task)
    return page


class HomeViewPreReleaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._settings_path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._settings_path)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._settings_path.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def test_resolve_tracks_missing_covers_uses_track_album_key_and_cover_data(self) -> None:
        cover_file = Path(self._tmp.name) / "cached.jpg"
        cover_file.write_bytes(b"cached-jpeg")

        tr_cached = Track("t1", "Song 1", "Artist 1", "Album 1", "", "", "Spotify")
        tr_online = Track("t2", "Song 2", "Artist 2", "Album 2", "", "", "Spotify")
        tr_error = Track("t3", "Song 3", "", "", "", "", "Spotify")

        seen_tracks: list[Track] = []

        def _fake_album_key(tr: Track) -> str:
            self.assertIsInstance(tr, Track)
            seen_tracks.append(tr)
            if tr.id == "t1":
                return "key-cached"
            if tr.id == "t2":
                return "key-online"
            return ""

        def _fake_get_album_cover(key: str):
            if key == "key-cached":
                return cover_file
            return None

        fake_resolver = MagicMock()
        fake_resolver.resolve.side_effect = [
            CoverResolution(data=b"online-jpeg", source="deezer"),
            RuntimeError("single-track error"),
        ]

        with (
            patch("services.covers.album_key", side_effect=_fake_album_key),
            patch("services.cover_cache.get_album_cover", side_effect=_fake_get_album_cover),
            patch("services.covers.CoverResolver", return_value=fake_resolver),
            patch.object(settings_store, "get_covers_online", return_value=True),
        ):
            resolved = HomeView._resolve_tracks_missing_covers([
                ("k1", tr_cached),
                ("k2", tr_online),
                ("k3", tr_error),
            ])

        self.assertEqual(seen_tracks, [tr_cached, tr_online, tr_error])
        self.assertEqual(
            resolved["k1"],
            "data:image/jpeg;base64," + base64.b64encode(b"cached-jpeg").decode("ascii"),
        )
        self.assertEqual(
            resolved["k2"],
            "data:image/jpeg;base64," + base64.b64encode(b"online-jpeg").decode("ascii"),
        )
        self.assertNotIn("k3", resolved)
        fake_resolver.close.assert_called_once_with()

    def test_resolve_tracks_missing_covers_respects_covers_online_off(self) -> None:
        tr_online = Track("t2", "Song 2", "Artist 2", "Album 2", "", "", "Spotify")
        with (
            patch("services.covers.album_key", return_value=""),
            patch("services.covers.CoverResolver") as resolver_cls,
            patch.object(settings_store, "get_covers_online", return_value=False),
        ):
            resolved = HomeView._resolve_tracks_missing_covers([("k2", tr_online)])
        self.assertEqual(resolved, {})
        resolver_cls.assert_not_called()

    async def test_home_recommendations_cache_and_dirty_gating(self) -> None:
        tasks: list[asyncio.Task] = []
        page = _mock_page()
        page.run_task = MagicMock(side_effect=lambda fn, *a: tasks.append(asyncio.create_task(fn(*a))))

        tr = Track("t1", "Song 1", "Artist 1", "Album 1", "3:00", "https://img/1.jpg", "Spotify")
        fake_result = SimpleNamespace(
            songs=(SimpleNamespace(track=tr),),
            rotation=(),
            new_releases=(),
            profile=SimpleNamespace(affinities=()),
        )
        catalog_obj = SimpleNamespace(
            build=MagicMock(return_value=fake_result),
            station=MagicMock(return_value=[SimpleNamespace(track=tr)]),
        )
        app_state = SimpleNamespace(
            insights=SimpleNamespace(catalog=MagicMock(return_value=catalog_obj)),
            auth_session_ok={},
            auth_session_hint={},
            download_total=0,
            download_progress=0,
            subscribe=MagicMock(),
            unsubscribe=MagicMock(),
        )

        with (
            patch("services.releases.fetch_recent_releases", return_value=[]),
            patch("services.favorites_store.subscribe"),
            patch("services.favorites_store.unsubscribe"),
            patch("services.favorites_store.list_favorite_playlists", return_value=[]),
            patch("services.favorites_store.list_favorite_tracks", return_value=[]),
            patch("services.favorites_store.favorite_playlist_keys", return_value=set()),
        ):
            home = HomeView(page, app_state)
            self.assertEqual(len(tasks), 1)
            await tasks.pop()
            self.assertFalse(home._recs_dirty)
            self.assertGreater(home._last_recs_at, 0.0)
            self.assertEqual(catalog_obj.build.call_count, 1)

            # Redundant refresh() and download progress tick skip recommendation recomputation.
            app_state.download_total = 3
            app_state.download_progress = 1
            home._on_external_change()
            home.refresh(update=False)
            self.assertEqual(tasks, [])

            # Input change triggers recomputation.
            settings_store.set_flow_mix("exploratory")
            home.refresh(update=False)
            self.assertEqual(len(tasks), 1)
            await tasks.pop()
            self.assertEqual(catalog_obj.build.call_count, 2)

            # TTL >= 300s triggers recomputation.
            home._last_recs_at -= 301.0
            home.refresh(update=False)
            self.assertEqual(len(tasks), 1)
            await tasks.pop()
            self.assertEqual(catalog_obj.build.call_count, 3)

            # Error leaves _recs_dirty=True for retry.
            catalog_obj.build.side_effect = RuntimeError("boom")
            home._last_recs_at -= 301.0
            home.refresh(update=False)
            self.assertEqual(len(tasks), 1)
            await tasks.pop()
            self.assertTrue(home._recs_dirty)
            home.dispose()

    def test_sync_connections_uses_i18n_short_youtube(self) -> None:
        page = _mock_page(width=1280.0)
        app_state = SimpleNamespace(
            auth_session_ok={"YouTube Music": True},
            auth_session_hint={},
            download_total=0,
            download_progress=0,
        )
        with patch.object(home_view_mod, "t", side_effect=lambda k, **_kw: "YT Custom" if k == "home.connections.short.youtube" else k):
            home = HomeView(page, app_state)
        yt_pill = home._conn_strip.controls[0]
        self.assertEqual(yt_pill.content.controls[-1].value, "YT Custom")


class LibraryViewPreReleaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._settings_path = Path(self._tmp.name) / "settings.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._settings_path)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._settings_path.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p1.start()
        self._p2.start()

    def tearDown(self) -> None:
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def _make_library_view(self) -> tuple[LibraryView, MagicMock]:
        page = _mock_page()
        snap = LibrarySnapshot(
            platform="Spotify",
            state=LibraryLoadState.READY,
            items=[PlaylistSummary(platform="Spotify", id="sp-1", name="Mix 1", track_count=10)],
        )
        lib_state = SimpleNamespace(
            set_service=MagicMock(),
            subscribe=MagicMock(),
            unsubscribe=MagicMock(),
            get_snapshot=MagicMock(return_value=snap),
            get_playlists=MagicMock(return_value=snap.items),
            local_playlists=[],
            local_folders=[],
        )
        with (
            patch("ui.views.library_view.visible_library_sources", return_value=["Spotify", LOCAL_LIBRARY_LABEL]),
            patch("services.favorites_store.subscribe"),
            patch("services.favorites_store.unsubscribe"),
            patch("services.favorites_store.favorite_playlist_keys", return_value=set()),
            patch("services.favorites_store.favorite_track_count", return_value=0),
            patch("services.favorites_store.list_favorite_playlists", return_value=[]),
            patch("services.favorites_store.list_favorite_tracks", return_value=[]),
        ):
            view = LibraryView(page, lib_state, service=MagicMock(), app_state=SimpleNamespace())
        return view, page

    def test_home_tab_roundtrip_resets_last_home_sig_and_repaints(self) -> None:
        view, _page = self._make_library_view()
        with (
            patch("ui.views.library_view.visible_library_sources", return_value=["Spotify", LOCAL_LIBRARY_LABEL]),
            patch("services.favorites_store.favorite_playlist_keys", return_value=set()),
            patch("services.favorites_store.favorite_track_count", return_value=0),
        ):
            self.assertEqual(view._platform, HOME_TAB_KEY)
            self.assertIsNotNone(view._last_home_sig)
            home_controls_initial = list(view._grid.controls)
            self.assertTrue(home_controls_initial)

            for tab in (ALL_PLAYLISTS_TAB_KEY, LOCAL_LIBRARY_LABEL, "Spotify"):
                view._platform = tab
                view._render_grid()
                self.assertIsNone(view._last_home_sig)

            view._platform = HOME_TAB_KEY
            view._render_grid()
            self.assertIsNotNone(view._last_home_sig)
            self.assertIsNot(view._grid.controls[0], view._grid_row)
            self.assertEqual(len(view._grid.controls), len(home_controls_initial))

    def test_card_cache_is_bounded_at_256_fifo(self) -> None:
        view, _page = self._make_library_view()
        with patch("services.favorites_store.is_favorite_playlist", return_value=False):
            for i in range(270):
                summ = PlaylistSummary(platform="Spotify", id=f"id-{i}", name=f"PL {i}", track_count=i)
                view._wrap_card(summ, LibraryLoadState.READY, subtitle_line2="")
        self.assertEqual(len(view._card_cache), 256)
        self.assertNotIn(("grid", "Spotify", "id-0"), view._card_cache)
        self.assertIn(("grid", "Spotify", "id-269"), view._card_cache)

    def test_sort_mode_persists_and_delete_dialog_opens_with_fs_sm(self) -> None:
        view, page = self._make_library_view()
        with (
            patch("ui.views.library_view.visible_library_sources", return_value=["Spotify", LOCAL_LIBRARY_LABEL]),
            patch("services.favorites_store.favorite_playlist_keys", return_value=set()),
            patch("services.favorites_store.favorite_track_count", return_value=0),
        ):
            view._set_sort_mode(1)
            self.assertEqual(settings_store.get_library_sort_order(), "az")

            summ = PlaylistSummary(platform="Spotify", id="sp-1", name="Mix 1", track_count=10, is_owned=True)
            view._confirm_delete_playlist(summ)
            page.show_dialog.assert_called_once()


class FlowViewPreReleaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_refresh_keeps_existing_card_and_fetches_only_missing_artist_images(self) -> None:
        directory = self.enterContext(tempfile.TemporaryDirectory())
        flow = FlowService(Path(directory) / "feedback.json")
        fav = Track("fav", "Ref", "Known Artist", "Alb", "", "", "Spotify", genre="synthwave")
        tr1 = Track("t1", "Song 1", "Known Artist", "Alb", "", "", "Spotify", genre="synthwave")
        tr2 = Track("t2", "Song 2", "Missing Artist", "Alb 2", "", "", "Spotify", genre="synthwave")
        load_mock = MagicMock(side_effect=lambda: flow.catalog([tr1, tr2], favorites=[fav]))

        tasks: list[asyncio.Task] = []
        page = _mock_page()
        page.run_task = MagicMock(side_effect=lambda fn, *a: tasks.append(asyncio.create_task(fn(*a))))
        state = SimpleNamespace(
            insights=SimpleNamespace(catalog=load_mock, flow=flow),
            service=MagicMock(),
        )
        with (
            patch("ui.views.flow_view.settings_store.get_flow_mix", return_value="balanced"),
            patch("ui.views.flow_view.settings_store.get_reduce_motion", return_value=False),
        ):
            view = FlowView(
                page,
                state,
                player_bar=MagicMock(),
                on_artist=MagicMock(),
                on_album=MagicMock(),
                on_listening=MagicMock(),
                on_statistics=MagicMock(),
            )
            with patch("services.releases.fetch_artist_images", return_value={
                artist_key("Known Artist"): "https://img/known.jpg",
                artist_key("Missing Artist"): "https://img/missing.jpg",
            }) as fetch_imgs:
                view.refresh()
                self.assertTrue(view._status.visible)
                self.assertFalse(view._feature.visible)
                await tasks.pop()
                self.assertEqual(fetch_imgs.call_count, 1)

            # Second refresh() with existing _result keeps card visible (no skeleton)
            # and skips fetch_artist_images since both artists are already cached.
            with patch("services.releases.fetch_artist_images") as fetch_imgs_2:
                view.refresh()
                self.assertFalse(view._status.visible)
                self.assertTrue(view._feature.visible)
                await tasks.pop()
                fetch_imgs_2.assert_not_called()

            # _select_mix() still shows skeleton while switching mix.
            with (
                patch("ui.views.flow_view.settings_store.set_flow_mix"),
                patch("services.releases.fetch_artist_images"),
            ):
                view._select_mix(2)
                self.assertTrue(view._status.visible)
                self.assertFalse(view._feature.visible)
                await tasks.pop()


class SyncViewPreReleaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_toggle_mirror_keeps_details_dialog_open_and_run_guards_overlap(self) -> None:
        link = SyncLink(
            link_id="lnk-1",
            source=PlaylistRef(platform="Spotify", playlist_id="sp-1", account_id="acc-1"),
            target=DownloadTarget(manifest_id="man-1", directory=str(Path("/tmp/dl").absolute())),
            mirror_deletions=False,
        )
        store = SimpleNamespace(
            links=MagicMock(return_value=[link]),
            get=MagicMock(return_value=link),
            items=MagicMock(return_value=[]),
            names=MagicMock(return_value={}),
            runs=MagicMock(return_value=[]),
            set_mirror_deletions=MagicMock(),
        )
        runner = SimpleNamespace(
            store=store,
            progress_callback=None,
            schedule_changed=SimpleNamespace(set=MagicMock()),
            run_once=AsyncMock(return_value=SyncResult(status=SyncStatus.COMPLETE, link_id="lnk-1", counts={})),
        )
        page = _mock_page()
        state = SimpleNamespace(playlist_sync=runner)
        lib_state = SimpleNamespace(get_playlists=MagicMock(return_value=[]), local_playlists=[])
        view = SyncView(
            page,
            state,
            library_state=lib_state,
            on_activity=MagicMock(),
            on_downloads=MagicMock(),
        )

        def _walk(ctrl):
            yield ctrl
            inner = getattr(ctrl, "content", None)
            if inner is not None:
                yield from _walk(inner)
            for child in getattr(ctrl, "controls", None) or ():
                yield from _walk(child)

        with patch.object(sync_view_mod, "close_dialog") as close_mock:
            await view._details(link)
            dlg = page.show_dialog.call_args.args[0]
            mirror_cb = next(c for c in _walk(dlg.content) if isinstance(c, ft.Checkbox))
            mirror_cb.value = True
            mirror_cb.on_change(SimpleNamespace(control=mirror_cb))
            close_mock.assert_not_called()
            page.run_task.assert_called_with(view._mutate, store.set_mirror_deletions, "lnk-1", True)

        # _confirm_run ignores requests while busy.
        page.show_dialog.reset_mock()
        view._busy = True
        view._confirm_run(link)
        page.show_dialog.assert_not_called()

        # _run restores previous progress_callback only if still owned by this run.
        view._busy = False
        sentinel_prev = MagicMock()
        runner.progress_callback = sentinel_prev
        await view._run(link, dry_run=True)
        self.assertIs(runner.progress_callback, sentinel_prev)

        foreign_cb = MagicMock()

        async def _overwrite_cb(_lid, dry_run=False):
            runner.progress_callback = foreign_cb
            return SyncResult(status=SyncStatus.COMPLETE, link_id="lnk-1", counts={})

        runner.run_once = AsyncMock(side_effect=_overwrite_cb)
        await view._run(link, dry_run=True)
        self.assertIs(runner.progress_callback, foreign_cb)


class ConfigViewPreReleaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_dir = Path(self._tmp.name)
        self._settings_path = self._cfg_dir / "settings.json"
        self._releases_path = self._cfg_dir / "cache" / "releases_cache.json"
        self._p1 = patch.object(settings_store, "SETTINGS_JSON", self._settings_path)
        self._p2 = patch.object(
            settings_store,
            "ensure_config_dir",
            lambda: self._settings_path.parent.mkdir(parents=True, exist_ok=True),
        )
        self._p3 = patch.object(config_view_mod, "CONFIG_DIR", self._cfg_dir)
        self._p4 = patch.object(config_view_mod, "RELEASES_CACHE_JSON", self._releases_path)
        self._p1.start()
        self._p2.start()
        self._p3.start()
        self._p4.start()

    def tearDown(self) -> None:
        self._p4.stop()
        self._p3.stop()
        self._p2.stop()
        self._p1.stop()
        self._tmp.cleanup()

    def test_texture_intensity_guard_respects_disabled_and_non_sei(self) -> None:
        view = ConfigView(_mock_page())
        settings_store.set_bg_texture("none")
        settings_store.set_bg_texture_intensity("normal")
        view._on_texture_intensity_change(SimpleNamespace(control=SimpleNamespace(disabled=True, selected={"vivid"})))
        self.assertEqual(settings_store.get_bg_texture_intensity(), "normal")

        view._on_texture_intensity_change(SimpleNamespace(control=SimpleNamespace(disabled=False, selected={"vivid"})))
        self.assertEqual(settings_store.get_bg_texture_intensity(), "normal")

        settings_store.set_bg_texture("sei")
        view._on_texture_intensity_change(SimpleNamespace(control=SimpleNamespace(disabled=False, selected={"vivid"})))
        self.assertEqual(settings_store.get_bg_texture_intensity(), "vivid")

    async def test_clear_releases_cache_confirms_and_handles_legacy_path(self) -> None:
        self._releases_path.parent.mkdir(parents=True, exist_ok=True)
        self._releases_path.write_text("{}", encoding="utf-8")
        legacy_path = self._cfg_dir / "releases_cache.json"
        legacy_path.write_text("{}", encoding="utf-8")

        view = ConfigView(_mock_page())
        with patch.object(view, "_ask_confirm", new=AsyncMock(return_value=False)) as ask_mock:
            await view._on_clear_releases_cache()
            ask_mock.assert_awaited_once()
            self.assertTrue(self._releases_path.is_file())
            self.assertTrue(legacy_path.is_file())

        with patch.object(view, "_ask_confirm", new=AsyncMock(return_value=True)) as ask_mock:
            await view._on_clear_releases_cache()
            ask_mock.assert_awaited_once()
            self.assertFalse(self._releases_path.is_file())
            self.assertFalse(legacy_path.is_file())


if __name__ == "__main__":
    unittest.main()
