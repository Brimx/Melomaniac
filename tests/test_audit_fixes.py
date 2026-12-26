"""tests/test_audit_fixes.py — Regresiones para hallazgos de UI, post-mortem, filtros y ajustes."""

from __future__ import annotations

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core.models import LoadState, Track, TransferState
from core.state import AppState
from core.transfer import TransferIssue
from services import authentication, settings_store


def _mock_page() -> MagicMock:
    page = MagicMock()
    page.services = []
    page.overlay = []
    page.width = 1280
    page.height = 720
    return page


class TestPostmortemAndTelemetry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._reports_dir = Path(self._tmp.name) / "transfer_reports"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_postmortem_preserves_issue_reason_exports_json_and_shows_container(self) -> None:
        from ui.shell.main_layout import _RegistroDrawer

        page = _mock_page()
        drawer = _RegistroDrawer(page)
        drawer.container.visible = False

        tr = Track(
            id="t1",
            name="Song One",
            artist="Artist One",
            album="Album",
            duration="3:10",
            img_url="",
            platform="Spotify",
        )
        issue = TransferIssue(track=tr, kind="not_found", reason="Sin coincidencias exactas")
        drawer.update_postmortem([issue], destination="Apple Music", confirmed=0, detected=1)

        self.assertIn("Sin coincidencias exactas", drawer._pm_text.value)
        self.assertNotIn("sin detalle", drawer._pm_text.value)

        with patch.object(authentication, "TRANSFER_REPORTS_DIR", self._reports_dir):
            drawer._export_postmortem()

        files = list(self._reports_dir.glob("postmortem_*.json"))
        self.assertEqual(len(files), 1)
        payload = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(payload["failed"][0]["reason"], "Sin coincidencias exactas")
        self.assertEqual(payload["failed"][0]["name"], "Song One")

        drawer.show_postmortem()
        self.assertTrue(drawer.container.visible)
        self.assertTrue(drawer._body_wrap.visible)

    def test_telemetry_manual_open_resets_on_new_transfer_and_respects_catalog(self) -> None:
        from ui.shell.main_layout import LayoutController, _RegistroDrawer

        page = _mock_page()
        tel = _RegistroDrawer(page)
        tel.container.visible = False
        ui = SimpleNamespace(
            page=page,
            state=SimpleNamespace(
                tracks=[Track("1", "A", "B", "", "1:00", "", "Spotify")],
                load_state=LoadState.READY,
                transfer_state=TransferState.IDLE,
                last_report=None,
                destination="Apple Music",
                destination_confirmed=True,
                source_tracks=[],
                segments={},
                show_dual=False,
                dual_mode="lista",
            ),
            _catalog_open=False,
            _telemetry=tel,
        )
        ctrl = LayoutController(ui)
        ctrl._toggle_telemetry_manual()
        self.assertTrue(ctrl._telemetry_manual_open)
        ctrl._toggle_telemetry_manual()
        self.assertFalse(ctrl._telemetry_manual_open)

        # Mientras catálogo está abierto, el toggle no abre ni parpadea
        ui._catalog_open = True
        ctrl._toggle_telemetry_manual()
        self.assertFalse(ctrl._telemetry_manual_open)
        ui._catalog_open = False

        # Al iniciar nueva transferencia, se limpia la preferencia manual previa
        ui.state.transfer_state = TransferState.RUNNING
        ctrl._sync_workflow_ui()
        self.assertIsNone(ctrl._telemetry_manual_open)
        self.assertTrue(tel.container.visible)


class TestCatalogSidebarAndStateGuards(unittest.TestCase):
    def test_set_destination_blocked_while_transfer_running(self) -> None:
        st = AppState(service=None)
        st.destination = "Spotify"
        st.transfer_state = TransferState.RUNNING
        st.set_destination("Apple Music")
        self.assertEqual(st.destination, "Spotify")

        st.transfer_state = TransferState.IDLE
        st.set_destination("Apple Music")
        self.assertEqual(st.destination, "Apple Music")

    def test_catalog_panel_hides_sidebar_actions(self) -> None:
        from ui.shell.catalog_panel import CatalogController
        from ui.shell.main_layout import LayoutController

        page = _mock_page()
        st = AppState(service=None)
        st.load_state = LoadState.READY
        st.tracks = [Track("1", "Song", "Artist", "", "3:00", "", "Spotify")]

        sb_sec = ft.Column(visible=True)
        sb_div = ft.Divider(visible=True)
        ctx_bar = ft.Container(visible=True)
        col_hdrs = ft.Container(visible=True)
        list_area = ft.Container(visible=True)

        ui = SimpleNamespace(
            page=page,
            state=st,
            _catalog_open=False,
            _ctx_action_buttons={"transfer": ft.Button("Transferir", visible=True)},
            _contextual_bar=ctx_bar,
            _sidebar_actions_section=sb_sec,
            _sidebar_actions_divider=sb_div,
            _catalog_detail_stack=[],
            _col_headers=col_hdrs,
            _list_area=list_area,
            _content=ft.Container(),
            _panel_gestion=ft.Row(),
        )
        ui._layout = LayoutController(ui)
        cat = CatalogController(ui)
        ui._catalog_panel = cat.build_catalog_panel()
        cat._toggle_catalog_panel(True)
        self.assertTrue(ui._catalog_open)
        self.assertFalse(sb_sec.visible)
        self.assertFalse(sb_div.visible)
        self.assertFalse(ctx_bar.visible)

        cat._toggle_catalog_panel(False)
        self.assertFalse(ui._catalog_open)
        self.assertTrue(sb_sec.visible)
        self.assertTrue(sb_div.visible)


class TestContextMenuLibraryAndSettingsCoercion(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._cfg_dir = Path(self._tmp.name)
        self._settings_path = self._cfg_dir / "settings.json"
        settings_store._CACHE = None
        self._patches = [
            patch.object(authentication, "CONFIG_DIR", self._cfg_dir),
            patch.object(settings_store, "CONFIG_DIR", self._cfg_dir),
            patch.object(settings_store, "SETTINGS_JSON", self._settings_path),
            patch.object(
                settings_store,
                "ensure_config_dir",
                lambda: self._cfg_dir.mkdir(parents=True, exist_ok=True),
            ),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in reversed(self._patches):
            p.stop()
        settings_store._CACHE = None
        self._tmp.cleanup()

    def test_stream_option_hidden_on_local_and_imported_tracks(self) -> None:
        from ui.views.playlist_detail_rows import build_track_context_actions

        tr_platform = Track("1", "Remote", "Artist", "", "3:00", "", "Spotify")
        tr_local = Track("2", "Local", "Artist", "", "3:00", "", "local")

        view_platform = SimpleNamespace(
            _has_file_by_id={id(tr_platform): False},
            _is_local=False,
            _is_manifest=False,
            player_bar=object(),
            _stream_single_track=lambda _t: None,
            app_state=object(),
            _selection_mode=False,
            _page_ref=_mock_page(),
        )
        acts_platform = build_track_context_actions(view_platform, tr_platform, 1)
        self.assertTrue(any(a.label == "Reproducir sin descargar" for a in acts_platform))

        # Manifiesto importado en Local sí permite streaming cuando no hay archivo en disco
        for is_local, is_manifest, track in (
            (True, True, tr_local),
            (False, True, tr_platform),
        ):
            view_manifest = SimpleNamespace(
                _has_file_by_id={id(track): False},
                _is_local=is_local,
                _is_manifest=is_manifest,
                player_bar=object(),
                _stream_single_track=lambda _t: None,
                app_state=object(),
                _selection_mode=False,
                _page_ref=_mock_page(),
            )
            acts = build_track_context_actions(view_manifest, track, 1)
            self.assertTrue(any(a.label == "Reproducir sin descargar" for a in acts))

        # Carpeta local pura con archivo borrado (source_path ausente) oculta streaming;
        # playlist descargada parcialmente (sin source_path) sí permite streaming.
        tr_deleted = Track(
            id="l_del", name="Local Borrada", artist="Artista", album="",
            duration="3:00", img_url="", platform=tr_local.platform,
            source_path="/tmp/archivo_que_ya_no_existe_12345.mp3",
        )
        view_pure_local = SimpleNamespace(
            _has_file_by_id={id(tr_deleted): False, id(tr_local): False},
            _is_local=True,
            _is_manifest=False,
            player_bar=object(),
            _stream_single_track=lambda _t: None,
            app_state=object(),
            _selection_mode=False,
            _page_ref=_mock_page(),
        )
        acts_deleted = build_track_context_actions(view_pure_local, tr_deleted, 1)
        self.assertFalse(any(a.label == "Reproducir sin descargar" for a in acts_deleted))
        acts_partial = build_track_context_actions(view_pure_local, tr_local, 1)
        self.assertTrue(any(a.label == "Reproducir sin descargar" for a in acts_partial))

    def test_settings_store_type_coercion_and_library_filter_reset(self) -> None:
        self._settings_path.write_text(
            json.dumps({
                "resume_on_open": "false",
                "stream_without_download": "false",
                "fade_seconds": True,
            }),
            encoding="utf-8",
        )
        self.assertFalse(settings_store.get_resume_on_open())
        self.assertFalse(settings_store.get_stream_without_download())
        self.assertEqual(settings_store.get_fade_seconds(), 0)

        from core.config import LOCAL_LIBRARY_LABEL
        from services.library_state import LibraryState
        from ui.views.library_view import LibraryView

        lib_state = LibraryState(service=None)
        lv = LibraryView(_mock_page(), lib_state, service=None)
        lv._toggle_filter("today")
        lv._search_query = "rock"
        self.assertIn("today", lv._active_filters)
        lv._on_platform_select(LOCAL_LIBRARY_LABEL)
        self.assertEqual(lv._active_filters, set())
        self.assertEqual(lv._search_query, "")

    def test_library_sort_order_persists_between_config_and_library_view(self) -> None:
        from services.library_state import LibraryState
        from ui.views.library_view import LibraryView

        settings_store.set_library_sort_order("az")
        self.assertEqual(settings_store.get_library_sort_order(), "az")

        lv = LibraryView(_mock_page(), LibraryState(service=None), service=None)
        self.assertEqual(lv._sort_mode, 1)  # "az"

        lv._cycle_sort_mode()
        self.assertEqual(lv._sort_mode, 2)  # "za"
        self.assertEqual(settings_store.get_library_sort_order(), "za")

        settings_store.set_library_sort_order("recent")
        lv._refresh()
        self.assertEqual(lv._sort_mode, 0)

    def test_startup_update_check_and_gestion_idle_merge_and_row_play(self) -> None:
        import app
        from ui.shell.main_layout import LayoutController

        page = _mock_page()
        # Con preferencia apagada (default) no consulta red
        with patch("services.update_flow.check_update", new_callable=AsyncMock) as chk:
            res_off = asyncio.run(app.run_startup_update_check(page))
        self.assertFalse(res_off)
        chk.assert_not_called()

        # Con preferencia activa y actualización disponible, notifica
        settings_store.set_check_updates_on_start(True)
        fake_plan = SimpleNamespace(
            checked=True,
            has_update=True,
            latest_version="4.11.0",
            can_auto_update=True,
        )
        with patch(
            "services.update_flow.check_update",
            new_callable=AsyncMock,
            return_value=fake_plan,
        ):
            res_on = asyncio.run(app.run_startup_update_check(page))
        self.assertTrue(res_on)
        page.show_dialog.assert_called_once()

        # Empty state de Gestión incluye acceso a Fusionar playlists
        merge_calls: list[int] = []
        ui_dummy = SimpleNamespace(
            page=page,
            state=AppState(service=None),
            SKELETON_COUNT=6,
            _open_merge_dialog=lambda: merge_calls.append(1),
            _on_toggle_catalog_search=lambda: None,
            _on_mode_change=lambda _e: None,
            _on_order_change=lambda _e: None,
        )
        ctrl = LayoutController(ui_dummy)
        ctrl._build_mode_bar()
        ctrl._build_list_and_preview_panels()
        buttons_row = ui_dummy._empty_state.content.controls[3]
        self.assertIsInstance(buttons_row, ft.Row)
        self.assertEqual(len(buttons_row.controls), 3)
        buttons_row.controls[1].on_click(None)
        self.assertEqual(merge_calls, [1])

        # _on_row_play reproduce local o streaming remoto según disponibilidad
        from ui.shell.main_ui import PlaylistManagerUI

        played_local: list[str] = []
        played_remote: list[str] = []

        async def _fake_remote(tr):
            played_remote.append(tr.id)
            return True

        fake_pb = SimpleNamespace(
            play_file=lambda p, _t=None: played_local.append(p),
            play_remote_track=_fake_remote,
        )
        fake_ui = SimpleNamespace(page=page, player_bar=fake_pb)

        audio_path = Path(self._tmp.name) / "local_song.mp3"
        audio_path.write_bytes(b"ID3")
        tr_local = Track("1", "Local", "Artist", "", "3:00", "", "local", source_path=str(audio_path))
        tr_remote = Track("2", "Remote", "Artist", "", "3:00", "", "Spotify")

        PlaylistManagerUI._on_row_play(fake_ui, tr_local)
        self.assertEqual(played_local, [str(audio_path)])

        page.run_task = lambda fn: asyncio.run(fn())
        PlaylistManagerUI._on_row_play(fake_ui, tr_remote)
        self.assertEqual(played_remote, ["2"])

    def test_playlist_detail_search_filters_by_title_artist_album_and_focuses(self) -> None:
        from core.config import LOCAL_LIBRARY_LABEL
        from core.library_models import PlaylistSummary
        from core.models import filter_tracks
        from ui.views.playlist_detail_view import PlaylistDetailView

        tracks = [
            Track("1", "Bohemian Rhapsody", "Queen", "A Night at the Opera", "5:55", "", "Spotify"),
            Track("2", "Time", "Pink Floyd", "The Dark Side of the Moon", "6:53", "", "Spotify"),
            Track("3", "Stairway to Heaven", "Led Zeppelin", "Led Zeppelin IV", "8:02", "", "Spotify"),
        ]
        self.assertEqual([t.id for t in filter_tracks(tracks, "queen")], ["1"])
        self.assertEqual([t.id for t in filter_tracks(tracks, "dark side")], ["2"])
        self.assertEqual(len(filter_tracks(tracks, "   ")), 3)

        page = _mock_page()
        summary = PlaylistSummary(
            platform=LOCAL_LIBRARY_LABEL,
            id="/tmp/fake",
            name="Mi carpeta",
            track_count=3,
        )

        async def _loader():
            return tracks

        async def _run() -> None:
            view = PlaylistDetailView(page, summary, service=None, on_back=lambda: None, loader=_loader)
            await view.reload()
            self.assertEqual(len(view._row_containers), 3)
            self.assertIs(view._list_view.controls[0], view._detail_header)

            view._on_search_change(SimpleNamespace(control=SimpleNamespace(value="pink floyd")))
            self.assertEqual(len(view._row_containers), 1)
            self.assertEqual(view._search_count.value, "1 de 3")
            self.assertFalse(view._filter_empty_box.visible)

            view._on_search_change(SimpleNamespace(control=SimpleNamespace(value="inexistente")))
            self.assertEqual(len(view._row_containers), 0)
            self.assertTrue(view._filter_empty_box.visible)
            self.assertIn(view._filter_empty_box, view._list_view.controls)

            view._clear_search()
            self.assertEqual(len(view._row_containers), 3)
            self.assertTrue(view._list_view.visible)
            self.assertFalse(view._filter_empty_box.visible)
            self.assertEqual(view._search_count.value, "")

        asyncio.run(_run())

    def test_play_all_queues_whole_playlist_with_remote_tracks(self) -> None:
        from core.library_models import PlaylistSummary
        from ui.views.playlist_detail_view import PlaylistDetailView

        audio_path = Path(self._tmp.name) / "downloaded.mp3"
        audio_path.write_bytes(b"ID3")
        t_dl = Track("1", "Descargada", "A", "", "3:00", "", "Spotify", source_path=str(audio_path))
        t_remote = Track("2", "Remota", "B", "", "3:00", "", "Spotify")
        summary = PlaylistSummary(platform="Spotify", id="pl1", name="Mix", track_count=2)
        player_bar = MagicMock()
        player_bar.play_tracks.return_value = 2

        async def _loader():
            return None, [t_dl, t_remote]

        async def _run() -> None:
            with patch.object(settings_store, "get_download_dir", return_value=self._tmp.name), \
                 patch.object(settings_store, "get_local_folders", return_value=[]), \
                 patch.object(settings_store, "get_stream_without_download", return_value=True):
                view = PlaylistDetailView(
                    _mock_page(), summary, MagicMock(), on_back=lambda: None,
                    loader=_loader, player_bar=player_bar,
                )
                try:
                    await view.reload()
                    self.assertTrue(view._play_all_btn.visible)
                    view._on_play_all()
                    player_bar.play_tracks.assert_called_once()
                    args, kwargs = player_bar.play_tracks.call_args
                    self.assertEqual([t.id for t in args[0]], ["1", "2"])
                    self.assertTrue(kwargs["include_remote"])
                    player_bar.play_files.assert_not_called()

                    # Con streaming apagado solo se encolan los archivos en disco
                    player_bar.reset_mock()
                    with patch.object(settings_store, "get_stream_without_download", return_value=False):
                        view._on_play_all()
                    player_bar.play_tracks.assert_not_called()
                    items = player_bar.play_files.call_args[0][0]
                    self.assertEqual([t.id for _p, t in items], ["1"])
                finally:
                    view.will_unmount()

        asyncio.run(_run())

    def test_row_click_streams_when_enabled_and_respects_local_and_manifest(self) -> None:
        from ui.views.playlist_detail_rows import build_detail_track_row

        async def _run() -> None:
            tr_remote = Track(
                id="r1", name="Remote", artist="Artist", album="Alb",
                duration="3:00", img_url="", platform="Spotify",
            )
            tr_missing_local = Track(
                id="l1", name="Missing", artist="Artist", album="Alb",
                duration="3:00", img_url="", platform="Local", source_path="/nonexistent/missing.mp3",
            )

            def _make_view(*, is_local: bool, is_manifest: bool) -> MagicMock:
                view = MagicMock()
                view._is_local = is_local
                view._is_manifest = is_manifest
                view._selection_mode = False
                view._selected_ids = set()
                view._has_file_by_id = {}
                view._row_containers = {}
                view._press_tasks = set()
                view._page_ref = _mock_page()
                view.player_bar = MagicMock()
                view.app_state = MagicMock()
                view.app_state.download_done = []
                view.app_state.download_state = TransferState.IDLE
                view.app_state.download_active_ids = set()
                view.app_state.download_paused = False
                view.app_state.download_items = []
                return view

            # Plataforma con stream activo -> reproduce sin descargar
            v_stream = _make_view(is_local=False, is_manifest=False)
            with patch.object(settings_store, "get_stream_without_download", return_value=True):
                row = build_detail_track_row(v_stream, tr_remote, 1)
                row.on_click(None)
                await asyncio.sleep(0.12)
            v_stream._stream_single_track.assert_called_once_with(tr_remote)
            v_stream._download_single_track.assert_not_called()

            # Streaming desactivado -> descarga
            v_dl = _make_view(is_local=False, is_manifest=False)
            with patch.object(settings_store, "get_stream_without_download", return_value=False):
                row = build_detail_track_row(v_dl, tr_remote, 1)
                row.on_click(None)
                await asyncio.sleep(0.12)
            v_dl._download_single_track.assert_called_once()
            v_dl._stream_single_track.assert_not_called()

            # Manifiesto local con streaming activo -> reproduce sin descargar
            v_man = _make_view(is_local=True, is_manifest=True)
            with patch.object(settings_store, "get_stream_without_download", return_value=True):
                row = build_detail_track_row(v_man, tr_remote, 1)
                row.on_click(None)
                await asyncio.sleep(0.12)
            v_man._stream_single_track.assert_called_once_with(tr_remote)
            v_man._download_single_track.assert_not_called()

            # Carpeta local con archivo ausente -> notifica en vez de descargar de YouTube
            v_loc = _make_view(is_local=True, is_manifest=False)
            row = build_detail_track_row(v_loc, tr_missing_local, 1)
            row.on_click(None)
            await asyncio.sleep(0.12)
            v_loc._play_single_track.assert_called_once_with(tr_missing_local, 1)
            v_loc._download_single_track.assert_not_called()

        asyncio.run(_run())

    def test_library_state_notified_on_download_completion(self) -> None:
        from ui.shell.main_ui import PlaylistManagerUI
        from ui.views.library_view import LibraryView

        self.assertTrue(callable(getattr(LibraryView, "refresh", None)))
        lib_state = MagicMock()
        state = SimpleNamespace(download_state=TransferState.DONE, transfer_state=TransferState.IDLE)
        fake_ui = SimpleNamespace(
            state=state,
            library_state=lib_state,
            _last_download_state=TransferState.RUNNING,
            _current_module=1,
            _sync_report_dialog=MagicMock(),
            page=MagicMock(),
        )
        PlaylistManagerUI._on_state_changed(fake_ui)
        lib_state.notify.assert_called_once()
        self.assertEqual(fake_ui._last_download_state, TransferState.DONE)

    def test_recent_playlists_persistence_and_home_ordering(self) -> None:
        from core.config import LOCAL_LIBRARY_LABEL
        from core.library_models import PlaylistSummary
        from ui.views.home_view import HomeView

        settings_store.record_recent_playlist("Spotify", "sp_2")
        settings_store.record_recent_playlist(LOCAL_LIBRARY_LABEL, "loc_1")
        settings_store.record_recent_playlist("Spotify", "sp_2")  # sube al tope sin duplicar
        persisted = settings_store.get_recent_playlists()
        self.assertEqual([(p["platform"], p["id"]) for p in persisted], [("Spotify", "sp_2"), (LOCAL_LIBRARY_LABEL, "loc_1")])

        by_plat = {
            "YouTube Music": [
                PlaylistSummary(id=f"yt_{i}", name=f"YT {i}", platform="YouTube Music", track_count=5)
                for i in range(1, 8)
            ],
            "Spotify": [
                PlaylistSummary(id="sp_1", name="SP 1", platform="Spotify", track_count=5),
                PlaylistSummary(id="sp_2", name="SP 2", platform="Spotify", track_count=5),
            ],
            LOCAL_LIBRARY_LABEL: [
                PlaylistSummary(id="loc_1", name="Local 1", platform=LOCAL_LIBRARY_LABEL, track_count=5),
            ],
        }
        fake_home = SimpleNamespace(
            library_state=SimpleNamespace(get_playlists=lambda p: by_plat.get(p, [])),
        )
        recents = HomeView._collect_recent_summaries(fake_home)
        self.assertEqual(recents[0].id, "sp_2")
        self.assertEqual(recents[1].id, "loc_1")
        # El resto se completa balanceado entre fuentes (no solo YouTube Music)
        self.assertIn("sp_1", [r.id for r in recents])
        self.assertIn("yt_1", [r.id for r in recents])

    def test_library_visible_sources_filters_by_session_and_defaults_to_local(self) -> None:
        from core.config import LOCAL_LIBRARY_LABEL
        from core.library_models import LibrarySnapshot, PlaylistSummary
        from services.library_state import LibraryState, visible_library_sources
        from ui.views.library_view import LibraryView

        # Sin sesiones ni caché -> solo Local y abre directo en Local con "+ Conectar cuenta"
        empty_lib = LibraryState(service=None)
        empty_lib._snapshots = {}
        app_no_auth = SimpleNamespace(
            auth_session_ok={"YouTube Music": False, "Apple Music": False, "Spotify": False},
            subscribe=lambda _cb: None,
        )
        self.assertEqual(visible_library_sources(app_no_auth, empty_lib), [LOCAL_LIBRARY_LABEL])
        opened_wizard: list[str] = []
        from ui.views.library_view import HOME_TAB_KEY

        lv = LibraryView(
            _mock_page(),
            empty_lib,
            service=None,
            app_state=app_no_auth,
            on_open_wizard=lambda p: opened_wizard.append(p),
        )
        self.assertEqual(lv._platform, HOME_TAB_KEY)
        self.assertEqual(list(lv._platform_btns.keys()), [HOME_TAB_KEY, LOCAL_LIBRARY_LABEL])
        # Último control de _platform_row es "+ Conectar cuenta"
        self.assertEqual(len(lv._platform_row.controls), 3)
        lv._platform_row.controls[-1].on_click(None)
        self.assertEqual(opened_wizard, ["YouTube Music"])

        # Con sesión Spotify + caché YouTube Music -> oculta Apple Music
        cached_lib = LibraryState(service=None)
        cached_lib._snapshots = {
            "YouTube Music": LibrarySnapshot(
                platform="YouTube Music",
                items=[PlaylistSummary(id="yt1", name="YT", platform="YouTube Music", track_count=3)],
            )
        }
        app_sp = SimpleNamespace(
            auth_session_ok={"YouTube Music": False, "Apple Music": False, "Spotify": True},
            subscribe=lambda _cb: None,
        )
        self.assertEqual(
            visible_library_sources(app_sp, cached_lib),
            ["Spotify", "YouTube Music", LOCAL_LIBRARY_LABEL],
        )

    def test_search_view_artist_sections_stay_in_detail_and_view_by_name_passes_kind_kwarg(self) -> None:
        from ui.views.search_view import SearchView

        calls: list[tuple] = []

        async def _fake_search(platform: str, query: str, *, kind: str = "songs", limit: int = 20):
            calls.append((platform, query, kind, limit))
            if kind == "artists":
                return [{"id": "art_1", "name": "Daft Punk", "img_url": ""}]
            if kind == "albums":
                return [
                    {"id": "alb_1", "name": "Discovery", "artist": "Daft Punk", "year": "2001", "img_url": ""},
                    {"id": "alb_2", "name": "Homework", "artist": "Daft Punk", "year": "1997", "img_url": ""},
                ]
            return [
                {
                    "id": "s2",
                    "name": "Harder Better",
                    "artist": "Daft Punk",
                    "album": "Discovery",
                    "duration": "3:44",
                    "img_url": "",
                }
            ]

        async def _fake_artist_overview(platform: str, artist_id: str):
            return {
                "artist": {"id": artist_id, "name": "Daft Punk", "subtitle": "Electronic", "img_url": ""},
                "top_tracks": [
                    Track(
                        id="s1", name="One More Time", artist="Daft Punk", album="Discovery",
                        duration="5:20", img_url="", platform=platform,
                    )
                ],
                "albums": [
                    {"id": "alb_1", "name": "Discovery", "year": "2001", "img_url": ""},
                ],
            }

        async def _fake_album_tracks(platform: str, album_id: str):
            meta = SimpleNamespace(name="Discovery")
            tracks = [
                Track(
                    id="s1", name="One More Time", artist="Daft Punk", album="Discovery",
                    duration="5:20", img_url="", platform=platform,
                )
            ]
            return meta, tracks

        service = SimpleNamespace(
            search_catalog=_fake_search,
            fetch_artist_overview=_fake_artist_overview,
            fetch_album_tracks=_fake_album_tracks,
        )
        app_state = SimpleNamespace(service=service)
        sv = SearchView(_mock_page(), app_state)

        async def _run() -> None:
            await sv._open_artist_by_name("YouTube Music", "Daft Punk")
            self.assertTrue(sv._detail_box.visible)
            self.assertTrue(sv._detail_is_artist)
            self.assertEqual(calls[0], ("YouTube Music", "Daft Punk", "artists", 5))

            # Subvista Canciones permanece dentro del detalle (sin volver al buscador)
            await sv._open_artist_section("songs")
            self.assertTrue(sv._detail_box.visible)
            self.assertFalse(sv._results_stack.visible)
            self.assertEqual(len(sv._detail_tracks), 2)
            self.assertEqual(len(sv._detail_stack), 1)

            # Atrás restaura el perfil del artista
            sv._on_detail_back()
            self.assertTrue(sv._detail_box.visible)
            self.assertTrue(sv._detail_is_artist)
            self.assertEqual(len(sv._detail_stack), 0)

            # Subvista Álbumes también se queda en detalle con 2 álbumes
            await sv._open_artist_section("albums")
            self.assertTrue(sv._detail_box.visible)
            self.assertEqual(len(sv._detail_albums), 2)
            sv._on_detail_back()
            self.assertTrue(sv._detail_is_artist)

            # Ver álbum por nombre pasa kind="albums" como keyword y elige mejor coincidencia
            await sv._open_album_by_name("Local", "Homework", "Daft Punk")
            self.assertTrue(sv._detail_box.visible)
            self.assertEqual(sv._detail_title_str, "Discovery")
            self.assertEqual(calls[-1][2], "albums")
            # Mejor coincidencia escoge Homework (alb_2) sobre Discovery (alb_1)
            self.assertEqual(sv._detail_id, "alb_2")

        asyncio.run(_run())

    def test_artist_songs_keep_top_numbers_and_shuffle_uses_the_catalog(self) -> None:
        from ui.views.search_view import SearchView

        def _track(tid: str, name: str, artist: str = "Daft Punk") -> Track:
            return Track(id=tid, name=name, artist=artist, album="", duration="3:00",
                         img_url="", platform="YouTube Music")

        top = [_track("t0", "Top 0"), _track("t1", "Top 1")]

        async def _search(platform, query, *, kind="songs", limit=20):
            return [{"id": "x0", "name": "Extra", "artist": "Daft Punk"}] if kind == "songs" else []

        async def _album(platform, album_id):
            if album_id == "roto":
                raise RuntimeError("sin red")
            return None, [_track("a0", "Profunda"), _track("a1", "TOP 0"), _track("a2", "Ajena", "Otro")]

        sv = SearchView(_mock_page(), SimpleNamespace(
            service=SimpleNamespace(search_catalog=_search, fetch_album_tracks=_album)))
        sv.player_bar = MagicMock()
        sv.player_bar.play_tracks.return_value = 4
        sv._show_detail("Daft Punk", top, platform="YouTube Music", is_artist=True,
                        albums=[{"id": "alb", "name": "A"}, {"id": "roto", "name": "B"}])

        async def _run() -> None:
            await sv._play_artist_shuffle()
            queued = sv.player_bar.play_tracks.call_args
            self.assertEqual({tr.name for tr in queued.args[0]}, {"Top 0", "Top 1", "Extra", "Profunda"})
            self.assertTrue(queued.kwargs["shuffle"])

            ranks = []
            build = sv._build_song_result_row
            sv._build_song_result_row = lambda tr, **kw: ranks.append(kw["rank_number"]) or build(tr, **kw)
            await sv._open_artist_section("songs")
            self.assertEqual(ranks, [1, 2, None])
            ranks.clear()
            sv._restore_detail_snapshot(dict(sv._detail_current))
            self.assertEqual(ranks, [1, 2, None])

        asyncio.run(_run())

    def test_artist_related_cards_and_essentials_expand_beyond_top_tracks(self) -> None:
        from ui.views.search_view import SearchView

        top = [Track(id=f"t{i}", name=f"Tema {i}", artist="Daft Punk", album=f"Album {i}",
                     duration="3:00", img_url="", platform="YouTube Music") for i in range(5)]
        extra = [Track(id=f"x{i}", name=f"Otra {i}", artist="Daft Punk", album=f"Otro {i}",
                       duration="3:00", img_url="", platform="YouTube Music") for i in range(6)]
        related = [{"id": "r1", "name": "Artista Uno", "img_url": "https://img/uno.jpg"},
                   {"id": "r2", "name": "Artista Dos", "img_url": ""}]

        async def _search(platform, query, *, kind="songs", limit=20):
            if kind == "artists":
                return [{"id": "dp", "name": "Daft Punk"}]
            return [{"id": tr.id, "name": tr.name, "artist": tr.artist, "album": tr.album}
                    for tr in extra] if kind == "songs" else []

        async def _overview(platform, artist_id):
            return {"artist": {"id": artist_id, "name": "Daft Punk"},
                    "top_tracks": top, "albums": [], "related_artists": related}

        sv = SearchView(_mock_page(), SimpleNamespace(
            service=SimpleNamespace(search_catalog=_search, fetch_artist_overview=_overview)))

        async def _run() -> None:
            await sv._open_artist_by_name("YouTube Music", "Daft Punk")
            # Esenciales parte de la ficha y amplía con el catálogo, no solo del top 5.
            merged = await sv._collect_artist_songs()
            self.assertEqual(len(merged), len(top) + len(extra))
            self.assertEqual(merged[:len(top)], top)
            # Relacionados se dibujan como tarjetas con portada y nombre, no como textos.
            related_row = next(
                c for c in sv._detail_lv.controls
                if isinstance(c, ft.Container) and isinstance(c.content, ft.Row)
                and c.content.scroll == ft.ScrollMode.AUTO
            )
            cards = related_row.content.controls
            self.assertEqual([card.content.controls[1].value for card in cards],
                             ["Artista Uno", "Artista Dos"])
            self.assertTrue(all(callable(card.on_click) for card in cards))
            self.assertFalse(any(isinstance(card, (ft.TextButton, ft.OutlinedButton)) for card in cards))
            # La opción de Esenciales del artista fue retirada de la ficha.
            self.assertFalse(any(
                isinstance(c, ft.Row) and any(isinstance(b, ft.OutlinedButton) for b in c.controls)
                for c in sv._detail_lv.controls
            ))

        asyncio.run(_run())

    def test_entity_overlay_preserves_current_module_and_closes_cleanly(self) -> None:
        from ui.shell.main_ui import PlaylistManagerUI

        opened: list[tuple] = []
        ev = SimpleNamespace(
            visible=False,
            open_artist_by_name=lambda a, p: opened.append(("overlay_artist", a, p)),
            open_album_by_name=lambda alb, a, p: opened.append(("overlay_album", alb, a, p)),
        )
        buscar = SimpleNamespace(
            open_artist_by_name=lambda a, p: opened.append(("buscar_artist", a, p)),
        )
        fake_ui = SimpleNamespace(
            page=None,
            _current_module=1,  # Biblioteca
            _entity_view=ev,
            _panel_buscar=buscar,
            _module_stack=ft.Stack(controls=[]),
            player_bar=None,
        )
        fake_ui._close_entity_overlay = lambda: PlaylistManagerUI._close_entity_overlay(fake_ui)
        fake_ui._open_entity_target = lambda: PlaylistManagerUI._open_entity_target(fake_ui)

        PlaylistManagerUI._navigate_to_artist(fake_ui, "Daft Punk", "Spotify")
        self.assertEqual(fake_ui._current_module, 1)  # no saltó el rail a Buscar
        self.assertTrue(ev.visible)
        self.assertEqual(opened, [("overlay_artist", "Daft Punk", "Spotify")])

        PlaylistManagerUI._close_entity_overlay(fake_ui)
        self.assertFalse(ev.visible)

    def test_netease_credit_only_lyrics_rejected_and_artist_releases_sorted_newest_first(self) -> None:
        from services.lyrics import _has_usable_lyrics_text, _is_credit_only_line
        from ui.views.search_view import SearchView

        self.assertTrue(_is_credit_only_line("[00:00.00-1] 作词 : Tommy Richman/Ryder Johnson"))
        self.assertTrue(_is_credit_only_line("[00:00.00-1] 作曲 : Tommy Richman/Ryder Johnson"))
        self.assertFalse(
            _has_usable_lyrics_text(
                [],
                "[00:00.00-1] 作词 : Tommy Richman/Ryder Johnson\n[00:00.00-1] 作曲 : Tommy Richman/Ryder Johnson",
            )
        )
        self.assertTrue(_has_usable_lyrics_text([], "Line one of real lyrics\nLine two of real lyrics"))

        releases = [
            {"id": "a1", "name": "ALLIGATOR", "year": "2022"},
            {"id": "a2", "name": "COYOTE", "year": "2024"},
            {"id": "s1", "name": "Narcissist", "release_date": "2026-02-14"},
            {"id": "a3", "name": "WORLDS APART*", "year": "2025"},
        ]
        ordered = SearchView._sort_releases_newest_first(releases)
        self.assertEqual([r["name"] for r in ordered], ["Narcissist", "WORLDS APART*", "COYOTE", "ALLIGATOR"])

    def test_block_e_library_home_pins_custom_covers_and_favorite_songs(self) -> None:
        from core.library_models import LibrarySnapshot, PlaylistSummary
        from services import favorites_store
        from services.library_state import LibraryState
        from ui.views.library_view import HOME_TAB_KEY, LibraryView

        # Pines en settings_store (toggles + cap en 6)
        self.assertTrue(
            settings_store.toggle_pinned_library_item("Spotify", "sp_pin", name="Pinned SP", cover_url="")
        )
        self.assertTrue(settings_store.is_library_item_pinned("Spotify", "sp_pin"))
        self.assertEqual(len(settings_store.get_pinned_library_items()), 1)

        # Portada personalizada guardada en disco
        img_src = Path(self._tmp.name) / "cover.png"
        img_src.write_bytes(b"\x89PNG\r\n\x1a\n")
        saved = settings_store.save_playlist_cover_from_file("YouTube Music", "PL123", str(img_src))
        self.assertTrue(saved and Path(saved).is_file())
        self.assertEqual(settings_store.get_playlist_custom_cover("YouTube Music", "PL123"), saved)

        # Vista Inicio de Biblioteca con Fijados + Accesos + Recientes globales + botón Crear playlist
        lib_state = LibraryState(service=None)
        lib_state._snapshots = {
            "Spotify": LibrarySnapshot(
                platform="Spotify",
                items=[PlaylistSummary(id="sp_pin", name="Pinned SP", platform="Spotify", track_count=12)],
            )
        }
        page = _mock_page()
        page.services = []
        lv = LibraryView(page, lib_state, service=None)
        self.assertEqual(lv._platform, HOME_TAB_KEY)
        self.assertFalse(lv._lib_bar.visible)
        self.assertIsNotNone(lv._create_playlist_btn)
        # Fijados (kicker + row) + Accesos (card) + Recientes (kicker + row)
        self.assertGreaterEqual(len(lv._grid.controls), 3)

        # Canciones favoritas abre PlaylistDetailView separado sin mezclar playlists y su loader no falla
        with patch.object(
            favorites_store,
            "list_favorite_tracks",
            return_value=[
                {
                    "key": "id:spotify:tr1",
                    "id": "tr1",
                    "name": "Fav Song",
                    "artist": "Fav Artist",
                    "album": "Fav Album",
                    "platform": "Spotify",
                    "duration_ms": 180_000,
                }
            ],
        ):
            lv._open_favorite_tracks()
            self.assertIsNotNone(lv._detail)
            self.assertEqual(lv._detail.summary.id, "__favorites__")
            self.assertEqual(lv._detail.summary.track_count, 1)
            meta, loaded_tracks = asyncio.run(lv._detail._loader())
            self.assertEqual(len(loaded_tracks), 1)
            self.assertEqual(meta.name, lv._detail.summary.name)

        # Subvista unificada Playlists muestra playlists de todas las plataformas
        from ui.views.library_view import ALL_PLAYLISTS_TAB_KEY

        lib_state._snapshots["YouTube Music"] = LibrarySnapshot(
            platform="YouTube Music",
            items=[PlaylistSummary(id="yt_1", name="YT Mix", platform="YouTube Music", track_count=5)],
        )
        lv._detail = None
        with patch.object(lib_state, "downloaded_playlist_summaries", return_value=[]), patch.object(
            lib_state, "imported_manifest_summaries", return_value=[]
        ):
            lv._on_platform_select(ALL_PLAYLISTS_TAB_KEY)
        self.assertEqual(len(lv._grid_row.controls), 2)

        # Diálogo Crear playlist abre sin TypeError en dialog_action
        from ui.dialogs.create_playlist_dialog import show_create_playlist_dialog

        dlg = show_create_playlist_dialog(page, service=None, library_state=lib_state)
        self.assertIsInstance(dlg, ft.AlertDialog)

        # Desfijar limpia el pin
        self.assertFalse(settings_store.toggle_pinned_library_item("Spotify", "sp_pin"))
        self.assertFalse(settings_store.is_library_item_pinned("Spotify", "sp_pin"))

        # Local detecta automáticamente el directorio de descargas cuando contiene audio
        dl_dir = Path(self._tmp.name) / "auto_downloads"
        dl_dir.mkdir(parents=True, exist_ok=True)
        (dl_dir / "track1.mp3").write_bytes(b"ID3")
        with patch("engine.download_paths.resolve_download_dir", return_value=dl_dir):
            eff = lib_state._effective_local_folders()
        self.assertIn(str(dl_dir), eff)

    def test_block_d_active_menu_and_autoplay_in_queue_header(self) -> None:
        from core.i18n import t
        from core.playback import PlayableTrack
        from ui.player.player_bar import PlayerBar
        from ui.player.player_queue import PlayerQueuePanel
        from ui.views.playlist_detail_rows import build_track_context_actions

        page = _mock_page()
        page.services = []
        bar = PlayerBar(page)
        tr = Track(
            id="t1", name="Aerodynamic", artist="Daft Punk", album="Discovery",
            duration="3:27", img_url="", platform="YouTube Music",
            source_url="https://music.youtube.com/watch?v=1",
        )
        bar.queue.set_tracks(
            [PlayableTrack(path="", track=tr, duration_ms=207_000, container="m4a", codec="aac", is_stream=True)],
            start_index=0,
        )
        viewed: list[tuple] = []
        bar._on_view_artist = lambda a, p: viewed.append(("artist", a, p))
        bar._on_view_album = lambda alb, a, p: viewed.append(("album", alb, a, p))

        # D2: Autoplay no flota en la barra sino en la cabecera de Cola
        self.assertIsNone(bar._autoplay_btn)
        qp = PlayerQueuePanel(page, bar)
        self.assertIsNotNone(qp._autoplay_btn)
        self.assertFalse(bar.autoplay)
        qp._autoplay_btn.on_click(None)
        self.assertTrue(bar.autoplay)

        # D1: menú activo sin play_next/enqueue y con Ver artista / Ver álbum
        actions = bar.build_active_track_actions()
        labels = [a.label for a in actions]
        self.assertNotIn(t("playlist_detail.menu.play_next"), labels)
        self.assertNotIn(t("playlist_detail.menu.enqueue"), labels)
        self.assertIn(t("search.btn.view_artist"), labels)
        self.assertIn(t("search.btn.view_album"), labels)
        next(a for a in actions if a.label == t("search.btn.view_artist")).on_click()
        next(a for a in actions if a.label == t("search.btn.view_album")).on_click()
        self.assertEqual(viewed, [("artist", "Daft Punk", "YouTube Music"), ("album", "Discovery", "Daft Punk", "YouTube Music")])

        # D1: menú de filas de PlaylistDetailView también ofrece Ver artista / Ver álbum
        fake_view = SimpleNamespace(
            _has_file_by_id={},
            _selection_mode=False,
            _selected_ids=set(),
            app_state=None,
            player_bar=bar,
            _page_ref=page,
            _launch=lambda _u: None,
            _start_selection_with=lambda _t: None,
        )
        row_labels = [a.label for a in build_track_context_actions(fake_view, tr, 1)]
        self.assertIn(t("search.btn.view_artist"), row_labels)
        self.assertIn(t("search.btn.view_album"), row_labels)

        # D1: tocar artista/álbum en NowPlayingScene abre show_context_menu sin TypeError (x/y)
        from ui.player.now_playing_scene import NowPlayingScene

        scene_stub = SimpleNamespace(player_bar=bar, _page_ref=page)
        with patch("ui.components.context_menu.show_context_menu") as mock_menu:
            NowPlayingScene._on_artist_line_click(
                scene_stub,
                SimpleNamespace(global_position=SimpleNamespace(x=120.0, y=340.0)),
            )
            mock_menu.assert_called_once()
            _, kw = mock_menu.call_args
            self.assertEqual(kw.get("x"), 120.0)
            self.assertEqual(kw.get("y"), 340.0)
            self.assertNotIn("position", kw)
        bar.release()


if __name__ == "__main__":
    unittest.main()
