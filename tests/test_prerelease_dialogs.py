"""Pruebas unitarias de regresión M3 (escena, componentes, diálogos e i18n)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core.i18n import t
from core.library_models import LibraryLoadState, LibrarySnapshot, PlaylistSummary
from core.models import LoadState, Track
from services.favorite_sources import FavoriteSourceBatch, SPOTIFY, YOUTUBE_MUSIC
from ui.components import __all__ as components_all
from ui.components.context_menu import ContextMenuAction, show_context_menu
from ui.components.skeletons import SkeletonRow, _run_shared_skeleton_wave
from ui.components.widgets import SegmentedToggle, selection_border
from ui.dialogs import add_to_playlist_dialog as add_dlg
from ui.dialogs import export_dialog as exp_dlg
from ui.dialogs import favorite_import as fav_dlg
from ui.player.now_playing_scene import NowPlayingScene, _display_cover_src
from ui.theme.tokens import ROW_DIVIDER_W, SELECTION_BAR_W


def _walk_controls(root):
    if root is None:
        return
    yield root
    content = getattr(root, "content", None)
    if content is not None:
        yield from _walk_controls(content)
    for child in getattr(root, "controls", None) or ():
        yield from _walk_controls(child)


def _fake_page(*, width: float = 1200, height: float = 800) -> MagicMock:
    page = MagicMock()
    page.width = width
    page.height = height
    page.platform = "linux"
    page.window = SimpleNamespace(width=width, height=height, on_event=None)
    page.overlay = []
    page.services = []
    page.dialogs = []
    page.on_keyboard_event = None
    page.update = MagicMock()
    page.run_task = MagicMock(side_effect=lambda fn, *a, **kw: asyncio.get_running_loop().create_task(fn(*a, **kw)))
    return page


class TestComponentsM3(unittest.TestCase):
    def test_segmented_toggle_disabled_blocks_emit_and_dims(self) -> None:
        seen: list[str] = []
        seg = SegmentedToggle(
            [("low", "Bajo"), ("high", "Alto")],
            "low",
            on_change=lambda e: seen.append(e.control.value),
        )
        self.assertFalse(seg.disabled)
        self.assertEqual(seg.opacity, 1.0)

        seg.disabled = True
        self.assertEqual(seg.opacity, 0.45)
        for item, _txt in seg._item_controls.values():
            self.assertTrue(item.disabled)
            self.assertFalse(item.ink)

        # Clic / _select con emit=True no debe cambiar valor ni disparar on_change
        high_btn = seg._item_controls["high"][0]
        high_btn.on_click(None)
        self.assertEqual(seg.value, "low")
        self.assertEqual(seen, [])

        # Sincronización programática (emit=False) sigue permitida
        seg.value = "high"
        self.assertEqual(seg.value, "high")
        self.assertEqual(seen, [])

        # Al rehabilitar vuelve a emitir y restaurar opacidad/ink
        seg.disabled = False
        self.assertEqual(seg.opacity, 1.0)
        for item, _txt in seg._item_controls.values():
            self.assertFalse(item.disabled)
            self.assertTrue(item.ink)
        seg._item_controls["low"][0].on_click(None)
        self.assertEqual(seg.value, "low")
        self.assertEqual(seen, ["low"])

    def test_selection_border_keeps_consistent_left_width(self) -> None:
        b_off = selection_border(False)
        b_on = selection_border(True)
        self.assertIsNotNone(b_off.left)
        self.assertEqual(b_off.left.width, SELECTION_BAR_W)
        self.assertEqual(b_off.left.width, b_on.left.width)
        self.assertEqual(b_off.left.color, ft.Colors.TRANSPARENT)
        self.assertEqual(b_off.bottom.width, ROW_DIVIDER_W)

    def test_context_menu_compact_no_leading_divider(self) -> None:
        page = _fake_page(width=390, height=844)
        actions = [
            ContextMenuAction("Primero", divider_before=True),
            ContextMenuAction("Segundo", divider_before=True),
        ]
        ov = show_context_menu(page, actions)
        self.assertIsNotNone(ov)
        controls = ov.menu_card.content.controls
        # [0]=drag_handle, [1]=Primero, [2]=Divider, [3]=Segundo
        self.assertNotIsInstance(controls[0], ft.Divider)
        self.assertNotIsInstance(controls[1], ft.Divider)
        self.assertIsInstance(controls[2], ft.Divider)
        self.assertNotIsInstance(controls[3], ft.Divider)

        ov_titled = show_context_menu(page, actions, title="Opciones")
        titled_controls = ov_titled.menu_card.content.controls
        # [0]=drag_handle, [1]=title, [2]=title_divider, [3]=Primero, [4]=Divider, [5]=Segundo
        self.assertIsInstance(titled_controls[2], ft.Divider)
        self.assertNotIsInstance(titled_controls[3], ft.Divider)
        self.assertIsInstance(titled_controls[4], ft.Divider)

    def test_components_init_does_not_export_flow_skeleton_card(self) -> None:
        self.assertNotIn("FlowSkeletonCard", components_all)


class TestSkeletonWaveM3(unittest.IsolatedAsyncioTestCase):
    async def test_shared_skeleton_wave_exits_when_rows_unmount(self) -> None:
        sk = SkeletonRow(0, reduced_motion=False)
        mounted_state = {"page": _fake_page()}
        with (
            patch("ui.components.skeletons._control_page", side_effect=lambda _ctrl: mounted_state["page"]),
            patch("ui.components.skeletons.is_reduced_motion", return_value=False),
        ):
            async def _unmount_later() -> None:
                await asyncio.sleep(0.02)
                mounted_state["page"] = None

            unmounter = asyncio.create_task(_unmount_later())
            await asyncio.wait_for(_run_shared_skeleton_wave([sk]), timeout=1.0)
            await unmounter


class TestNowPlayingSceneM3(unittest.IsolatedAsyncioTestCase):
    def test_mobile_scene_rotates_without_stacking_cover_and_controls(self) -> None:
        from core.platform import is_mobile_preview, set_mobile_preview
        from ui.player.now_playing_scene import NowPlayingScene
        from ui.player.player_bar import PlayerBar

        def contains(root, target) -> bool:
            if root is target:
                return True
            children = [getattr(root, "content", None), *(getattr(root, "controls", None) or [])]
            return any(contains(c, target) for c in children if c is not None)

        previous = is_mobile_preview()
        set_mobile_preview(True)
        try:
            page = SimpleNamespace(services=[], overlay=[], width=384, height=800, update=lambda *_a, **_k: None)
            scene = NowPlayingScene(page, PlayerBar(page))
            scene._show_right_setting = False
            size = lambda w, h: scene._on_scene_resize(SimpleNamespace(width=w, height=h))
            for w, h, landscape in ((384, 760, False), (752, 336, True), (752, 300, True), (384, 760, False)):
                size(w, h)
                layout = scene._scene_swipe_detector.content
                self.assertIsInstance(layout, ft.Row if landscape else ft.Column)
                # Cada pieza está una sola vez: en horizontal toda la info, controles,
                # volumen y dock viven en la columna derecha; la portada queda sola a la izquierda.
                self.assertTrue(contains(layout, scene._play_btn))
                self.assertTrue(contains(layout, scene._cover_box))
                self.assertTrue(contains(layout, scene._vol_slider))
                self.assertFalse(contains(scene._mode_dock, scene._vol_slider))
                self.assertTrue(contains(scene._mode_dock, scene._output_device_btn))
                self.assertEqual(contains(layout, scene._mode_dock), landscape)
                self.assertEqual(scene._mode_dock in scene._body.content.controls, not landscape)
                if landscape:
                    self.assertLess(scene._sleeve_stack.height, h - 60)
                    self.assertGreater(scene._sleeve_stack.width, scene._sleeve_stack.height)
                    self.assertEqual(layout.controls[0].expand, 1)
                    self.assertEqual(layout.controls[1].expand, 1)
        finally:
            set_mobile_preview(previous)

    def test_focus_not_forced_on_refresh_and_ambient_stops(self) -> None:
        from ui.player.player_bar import PlayerBar

        page = _fake_page()
        bar = PlayerBar(page)
        scene = NowPlayingScene(page, bar)
        scene._is_open = True
        scene._window_focused = False
        bar._audio_state = MagicMock()
        from flet_audio import AudioState

        bar._audio_state = AudioState.PLAYING
        scene.refresh()
        self.assertFalse(scene._window_focused)
        self.assertFalse(scene._should_spin_disc())

        # Sin foco las manchas no derivan
        scene._apply_ambient_pair(("#FF100404", "#FF040814"))
        self.assertFalse(any(d.wanted for d in scene._amb_drivers))
        scene._window_focused = True
        scene._sync_motion_state()
        self.assertTrue(all(d.wanted for d in scene._amb_drivers))
        bar.release()

    async def test_local_cover_offloaded_from_refresh_and_achromatic_cached(self) -> None:
        from core.playback import PlayableTrack
        from ui.player.player_bar import PlayerBar

        page = _fake_page()
        bar = PlayerBar(page)
        scene = NowPlayingScene(page, bar)
        scene._is_open = True

        # _display_cover_src nunca llama síncronamente a local_cover_data_uri
        with patch("ui.player.now_playing_scene.local_cover_data_uri") as sync_local:
            res = _display_cover_src("data:image/png;base64,AAAA", "/tmp/song.flac")
            self.assertEqual(res, "data:image/png;base64,AAAA")
            sync_local.assert_not_called()

        tr = Track(
            id="t1", name="Song", artist="Artist", album="Alb",
            duration="3:00", img_url="data:image/png;base64,LOW",
            platform="Local", source_path="/tmp/song.flac",
        )
        pt = PlayableTrack(track=tr, path="/tmp/song.flac", container="flac", codec="flac", duration_ms=180_000)
        bar.queue.set_tracks([pt], start_index=0)

        with (
            patch("ui.player.now_playing_scene.local_cover_data_uri", return_value="data:image/png;base64,HIGH") as hi_mock,
            patch("ui.player.scene_ambient._resolve_local_cover", return_value=b"bw"),
            patch("ui.player.scene_ambient.extract_ambient_pair", return_value=None),
            patch("ui.player.scene_ambient.extract_ascii_art", return_value=None),
            patch("ui.player.scene_ambient.extract_blurred_backdrop", return_value=None),
            patch.object(scene, "_set_cover_art", wraps=scene._set_cover_art) as set_cov,
        ):
            scene.refresh()
            # Inmediatamente solo pintó la portada baja sin esperar
            self.assertEqual(set_cov.call_args_list[0].args[0], "data:image/png;base64,LOW")
            await asyncio.sleep(0.05)
            hi_mock.assert_called_once()
            self.assertEqual(set_cov.call_args_list[-1].args[0], "data:image/png;base64,HIGH")
            self.assertIn("data:image/png;base64,LOW", scene._amb_cache)
            self.assertIsNone(scene._amb_cache["data:image/png;base64,LOW"])

        scene.dispose()
        bar.release()


class TestDialogsM3(unittest.IsolatedAsyncioTestCase):
    async def test_add_to_playlist_filters_by_is_owned(self) -> None:
        page = _fake_page()
        opened = MagicMock()
        playlists = [
            PlaylistSummary(platform="Spotify", id="collection:tracks", name="Likes", is_owned=True),
            PlaylistSummary(platform="Spotify", id="ro_1", name="Ajena", is_owned=False),
            PlaylistSummary(platform="Spotify", id="own_1", name="Propia", is_owned=True),
            PlaylistSummary(platform="Spotify", id="unk_1", name="SinFlag", is_owned=None),
        ]
        tr = Track(id="t1", name="Song", artist="Artist", album="", duration="", img_url="", platform="Spotify")
        with (
            patch.object(add_dlg, "list_local_manifests", return_value=[]),
            patch.object(add_dlg, "show_dialog", opened),
            patch.object(add_dlg, "ensure_lib_synced", AsyncMock()),
        ):
            add_dlg.show_add_to_playlist_dialog(
                page,
                [tr],
                app_state=SimpleNamespace(auth_session_ok={"Spotify": True}),
                library_state=SimpleNamespace(get_playlists=lambda _p: playlists),
            )
        dlg = opened.call_args.args[1]
        dds = [c for c in _walk_controls(dlg) if isinstance(c, ft.Dropdown)]
        dest_dd = dds[-1]
        self.assertEqual([opt.key for opt in dest_dd.options], ["own_1", "unk_1"])

    async def test_export_dialog_hides_dd_and_skips_sync_when_no_editable_or_ready(self) -> None:
        page = _fake_page()
        tr = Track(id="t1", name="Song", artist="Artist", album="", duration="", img_url="", platform="Spotify")
        only_non_editable = [
            PlaylistSummary(platform="Spotify", id="collection:tracks", name="Favoritos", is_owned=True),
            PlaylistSummary(platform="Spotify", id="other_1", name="Ajena", is_owned=False),
        ]
        ensure_mock = AsyncMock()
        opened = MagicMock()

        def _make_host(playlists, snap_state):
            state = SimpleNamespace(
                tracks=[tr],
                display_tracks=[tr],
                playlist_name="Demo",
                playlist_description="",
                destination="Spotify",
                local_export_format="txt",
                local_export_order="artist-title",
                load_state=LoadState.READY,
                auth_session_ok={"Spotify": True},
                log=lambda _m: None,
            )
            lib = SimpleNamespace(
                get_playlists=lambda _p: playlists,
                get_snapshot=lambda p: LibrarySnapshot(platform=p, items=list(playlists), state=snap_state),
            )
            return SimpleNamespace(
                state=state,
                page=page,
                library_state=lib,
                auth_manager=None,
                _snack=MagicMock(),
                _close_dlg=MagicMock(),
                _make_order_segmented=lambda val, on_change=None: SegmentedToggle(
                    [("artist-title", "A-T"), ("title-artist", "T-A")], val, on_change=on_change
                ),
                _save_picker=SimpleNamespace(save_file=AsyncMock(return_value=None)),
            )

        with (
            patch.object(exp_dlg, "show_dialog", opened),
            patch.object(exp_dlg, "ensure_synced_for_host", ensure_mock),
        ):
            # Caso 1: hay playlists sincronizadas pero ninguna editable (solo colección/ajena)
            host1 = _make_host(only_non_editable, LibraryLoadState.STALE)
            await exp_dlg.open_export_dialog(host1, initial_mode="playlist")
            dlg1 = opened.call_args.args[1]
            dds1 = [c for c in _walk_controls(dlg1) if isinstance(c, ft.Dropdown)]
            target_dd1 = dds1[-1]
            self.assertFalse(target_dd1.visible)
            # Cambiar a modo playlist explícito tampoco dispara sincronización
            exp_seg1 = next(c for c in _walk_controls(dlg1) if isinstance(c, SegmentedToggle))
            exp_seg1._select("playlist", emit=True)
            await asyncio.sleep(0.02)
            ensure_mock.assert_not_awaited()

            # Caso 2: 0 playlists pero snapshot READY -> no resincroniza
            host2 = _make_host([], LibraryLoadState.READY)
            await exp_dlg.open_export_dialog(host2, initial_mode="playlist")
            dlg2 = opened.call_args.args[1]
            dds2 = [c for c in _walk_controls(dlg2) if isinstance(c, ft.Dropdown)]
            self.assertFalse(dds2[-1].visible)
            exp_seg2 = next(c for c in _walk_controls(dlg2) if isinstance(c, SegmentedToggle))
            exp_seg2._select("playlist", emit=True)
            await asyncio.sleep(0.02)
            ensure_mock.assert_not_awaited()

    async def test_favorite_import_partial_and_all_network_failures(self) -> None:
        page = _fake_page()
        picker = SimpleNamespace(pick_files=AsyncMock(return_value=None))
        tr_sp = Track(id="sp1", name="One", artist="Artist", album="", duration="", img_url="", platform="Spotify")
        tr_yt = Track(id="yt1", name="Two", artist="Artist", album="", duration="", img_url="", platform="YouTube Music")
        batches = (
            FavoriteSourceBatch(source=SPOTIFY, account_ref="sp_acc", tracks=(tr_sp,), skipped=0),
            FavoriteSourceBatch(source=YOUTUBE_MUSIC, account_ref="yt_acc", tracks=(tr_yt,), skipped=0),
        )
        opened = MagicMock()
        closed = MagicMock()
        notices: list[tuple[str, str]] = []

        with (
            patch.object(fav_dlg, "connected_direct_sources", return_value=[SPOTIFY, YOUTUBE_MUSIC]),
            patch.object(fav_dlg, "show_dialog", opened),
            patch.object(fav_dlg, "close_dialog", closed),
            patch.object(fav_dlg, "notify", side_effect=lambda _p, msg, kind="info": notices.append((msg, kind))),
            patch.object(
                fav_dlg,
                "load_all_connected_favorites",
                AsyncMock(return_value=SimpleNamespace(batches=batches, errors=())),
            ),
            patch.object(
                fav_dlg.favorites_store,
                "preview_favorite_import",
                return_value=SimpleNamespace(added=1, already_present=0, removed=0, skipped=0, conflicts=0),
            ),
            patch.object(fav_dlg.favorites_store, "apply_favorite_import"),
        ):
            fav_dlg.show_favorite_import(page, picker, service=object())
            dlg = opened.call_args.args[1]
            preview_action, apply_action = dlg.actions[1], dlg.actions[2]

            # 1) Fallo parcial de red: Spotify falla por red, YouTube Music se guarda
            await preview_action.on_click(None)
            async def _verify_partial(_svc, item):
                if item.source == SPOTIFY:
                    raise ConnectionError("timeout")

            with patch.object(fav_dlg, "verify_direct_favorite_account", side_effect=_verify_partial):
                await apply_action.on_click(None)

            closed.assert_called_once()
            self.assertEqual(len(notices), 1)
            msg, kind = notices[0]
            self.assertEqual(kind, "warning")
            self.assertIn(t("library.favorite_import.network_error"), msg)
            self.assertIn(t("library.favorite_import.spotify_direct_label"), msg)

            # 2) Fallo total (applied == 0): muestra all_connected_partial con detalle específico
            closed.reset_mock()
            notices.clear()
            await preview_action.on_click(None)
            async def _verify_all_fail(_svc, item):
                if item.source == SPOTIFY:
                    raise ConnectionError("dns fail")
                raise PermissionError("expired")

            with patch.object(fav_dlg, "verify_direct_favorite_account", side_effect=_verify_all_fail):
                await apply_action.on_click(None)

            closed.assert_not_called()
            status_txt = dlg.content.content.controls[-1]
            self.assertTrue(status_txt.visible)
            self.assertIn(t("library.favorite_import.network_error"), status_txt.value)
            self.assertIn(t("library.favorite_import.session_error"), status_txt.value)
            self.assertIn(t("library.favorite_import.spotify_direct_label"), status_txt.value)

    async def test_favorite_import_lists_only_connected_direct_sources_and_defaults_correctly(self) -> None:
        from services.favorite_sources import APPLE_MUSIC, APPLE_CSV, SPOTIFY, SPOTIFY_EXPORT, YOUTUBE_MUSIC

        page = _fake_page()
        picker = SimpleNamespace(pick_files=AsyncMock(return_value=None))
        opened = MagicMock()
        captured_opts: list[tuple[list[tuple[str, str, str]], str]] = []
        orig_select = fav_dlg.platform_select

        def _spy_select(options, value, on_select, **kw):
            captured_opts.append((list(options), value))
            return orig_select(options, value, on_select, **kw)

        with (
            patch.object(fav_dlg, "connected_direct_sources", return_value=[APPLE_MUSIC]),
            patch.object(fav_dlg, "show_dialog", opened),
            patch.object(fav_dlg, "platform_select", side_effect=_spy_select),
        ):
            fav_dlg.show_favorite_import(page, picker, service=object())

        self.assertTrue(captured_opts)
        opts, selected = captured_opts[0]
        keys = [k for k, _lbl, _ico in opts]
        self.assertEqual(selected, APPLE_MUSIC)
        self.assertEqual(keys, [APPLE_MUSIC, SPOTIFY_EXPORT, APPLE_CSV])
        self.assertNotIn(SPOTIFY, keys)
        self.assertNotIn(YOUTUBE_MUSIC, keys)

    async def test_playlist_detail_exposes_covers_and_repair_tags_and_favorites_empty_cta(self) -> None:
        from ui.views.playlist_detail_view import PlaylistDetailView
        from ui.views.playlist_detail_selection import _render_visible_tracks

        page = _fake_page()
        summary = PlaylistSummary(platform="Apple Music", id="p.123", name="Mi Playlist", track_count=1)
        tr = Track(id="t1", name="Song", artist="Art", album="Alb", duration="3:00", img_url="", platform="Apple Music", source_path="/tmp/a.flac")

        async def _loader():
            return None, [tr]

        detail = PlaylistDetailView(page, summary, service=None, on_back=lambda: None, loader=_loader)
        detail._tracks = [tr]
        detail._has_file_by_id = {id(tr): True}
        detail._update_header_play_count()
        self.assertTrue(detail._repair_tags_btn.visible)
        self.assertTrue(detail._covers_btn.visible)
        # Las acciones secundarias se agrupan en el botón ⋮ (no saturan la cabecera en desktop ni móvil)
        all_ctrls = list(_walk_controls(detail._detail_header))
        self.assertIn(detail._more_actions_btn, all_ctrls)
        self.assertNotIn(detail._repair_tags_btn, all_ctrls)
        self.assertNotIn(detail._covers_btn, all_ctrls)
        more_labels = [a.label for a in detail._detail_more_actions()]
        self.assertIn(t("playlist_detail.btn.repair_tags"), more_labels)
        self.assertIn(t("playlist_detail.btn.find_covers"), more_labels)

        # Carpeta local en modo compacto también agrupa ambos en ⋮ sin saturar la fila superior
        compact_page = _fake_page()
        compact_page.width = 412
        local_summary = PlaylistSummary(platform="Local", id="/tmp/music", name="Mi Carpeta", track_count=1)
        local_detail = PlaylistDetailView(
            compact_page, local_summary, service=None, on_back=lambda: None, loader=_loader
        )
        local_detail._tracks = [tr]
        local_detail._has_file_by_id = {id(tr): True}
        local_detail._update_header_play_count()
        local_hdr_ctrls = list(_walk_controls(local_detail._detail_header))
        self.assertIn(local_detail._more_actions_btn, local_hdr_ctrls)
        self.assertNotIn(local_detail._repair_tags_btn, local_hdr_ctrls)
        self.assertNotIn(local_detail._covers_btn, local_hdr_ctrls)
        local_more = [a.label for a in local_detail._detail_more_actions()]
        self.assertIn(t("playlist_detail.btn.repair_tags"), local_more)
        self.assertIn(t("playlist_detail.btn.find_covers"), local_more)

        # Favoritos vacíos muestran CTA de importar favoritos
        hits: list[str] = []
        fav_summary = PlaylistSummary(platform="Local", id="__favorites__", name="Favoritos", track_count=0)
        fav_detail = PlaylistDetailView(
            page,
            fav_summary,
            service=None,
            on_back=lambda: None,
            loader=AsyncMock(return_value=(None, [])),
            is_imported_manifest=True,
            empty_title=t("library.favorites_empty.title"),
            empty_subtitle=t("library.favorites_empty.subtitle"),
            empty_action_label=t("library.favorites_empty.action"),
            on_empty_action=lambda: hits.append("import"),
        )
        fav_detail._tracks = []
        _render_visible_tracks(fav_detail, update_ui=False)
        texts = [getattr(c, "value", "") for c in _walk_controls(fav_detail._list_view)]
        self.assertIn(t("library.favorites_empty.title"), texts)
        self.assertIn(t("library.favorites_empty.action"), [a.label for a in fav_detail._detail_more_actions()])

    async def test_gestion_load_perf_reuses_library_cache_and_lazy_song_row_editor(self) -> None:
        from core.models import LoadState, PlaylistMeta
        from core.state import AppState
        from services import playlist_cache
        from services.api_service import MusicApiService
        from services.circuit_breaker import CircuitBreaker
        from ui.components.song_row import SongRow
        from ui.shell.ui_track_list import _INITIAL_LIST_ROW_BATCH, _sync_list_view

        # 1) SongRow usa Text ligero por defecto y crea TextField solo al hacer clic
        moves: list[tuple[str, int]] = []
        tr = Track(id="t1", name="Song", artist="Art", album="Alb", duration="3:00", img_url="", platform="Spotify")
        row = SongRow(tr, 1, on_toggle=lambda _tid: None, on_move=lambda tid, pos: moves.append((tid, pos)))
        self.assertIsInstance(row._num_cell.content, ft.Text)
        row._begin_index_edit()
        self.assertIsInstance(row._num_cell.content, ft.TextField)
        row._num_cell.content.value = "4"
        row._num_cell.content.on_submit(SimpleNamespace(control=row._num_cell.content))
        self.assertEqual(moves, [("t1", 4)])
        self.assertIsInstance(row._num_cell.content, ft.Text)

        # 2) fetch_playlist reutiliza la caché de Biblioteca de la cuenta activa sin volver a la red
        cbs = {p: CircuitBreaker(p) for p in ("Spotify", "Apple Music", "YouTube Music")}
        svc = MusicApiService(cbs)
        fake_client = SimpleNamespace(
            library_session=object(),
            fetch_playlist=MagicMock(side_effect=AssertionError("no debe ir a red con caché de Biblioteca")),
        )
        svc._clients.data["Spotify"] = fake_client
        svc._library_accounts["Spotify"] = (fake_client.library_session, "acct-sp-1")
        cached_entry = playlist_cache.CachedPlaylist(
            meta=PlaylistMeta(name="Cached Mix", source_total=1, read_complete=True),
            tracks=[tr],
            fetched_at=1e12,  # siempre fresca dentro del límite? usar time.time()
        )
        import time as _time
        cached_entry.fetched_at = _time.time()

        def _fake_load(platform, pid, *, account_ref=""):
            if account_ref == "acct-sp-1" and pid == "pl123":
                return cached_entry
            return None

        with patch.object(playlist_cache, "load", side_effect=_fake_load):
            meta, tracks = await svc.fetch_playlist("Spotify", "pl123")
        self.assertEqual(meta.name, "Cached Mix")
        self.assertEqual([x.id for x in tracks], ["t1"])
        fake_client.fetch_playlist.assert_not_called()

        # 3) load_playlist no dispara notify() repetidos cuando el progreso mantiene nombre y estado
        async def _fake_fetch(_plat, _pid, progress_cb=None):
            if progress_cb:
                progress_cb(100, 300, "Big List")
                progress_cb(200, 300, "Big List")
                progress_cb(300, 300, "Big List")
            return PlaylistMeta(name="Big List"), [tr]

        st = AppState(service=SimpleNamespace(fetch_playlist=_fake_fetch))
        st.source = "Spotify"
        events: list[LoadState] = []
        st.subscribe(lambda: events.append(st.load_state))
        await st.load_playlist("pl123")
        # LOADING_META -> 1x LOADING_TRACKS (no 3x) -> READY
        self.assertEqual(events, [LoadState.LOADING_META, LoadState.LOADING_TRACKS, LoadState.READY])

        # 4) _sync_list_view pagina bajo demanda sin saturar el puente ni hacer shimmer ante notifies repetidos
        from ui.shell.ui_track_list import _DESKTOP_LIST_PAGE_SIZE, _append_next_gestion_page

        many = [
            Track(id=f"id_{i}", name=f"S{i}", artist="A", album="B", duration="3:00", img_url="", platform="Spotify")
            for i in range(_DESKTOP_LIST_PAGE_SIZE + 25)
        ]
        lv = ft.ListView()
        fake_ui = SimpleNamespace(
            _list_view=lv,
            state=SimpleNamespace(
                download_state=None,
                download_done=[],
                tracks=many,
                toggle_track=lambda _tid: None,
                move_track_to_position=lambda _tid, _p: None,
            ),
            _auto_play_download_ids=set(),
            player_queue=SimpleNamespace(is_open=False),
            player_bar=None,
            page=_fake_page(),
            _on_row_download=lambda _tid: None,
            _on_row_play=lambda _tr: None,
            _on_row_play_next=lambda _tr: None,
            _on_row_enqueue=lambda _tr: None,
            _on_row_add_to_playlist=lambda _tr: None,
            _open_compact_track_menu=lambda _tr, _e=None: None,
            _trigger_shimmer_reload=MagicMock(),
        )
        _sync_list_view(fake_ui, many, update_lv=False)
        self.assertIsNone(fake_ui._list_batch_task)
        rendered = [c for c in lv.controls if hasattr(c, "track")]
        self.assertEqual(len(rendered), _DESKTOP_LIST_PAGE_SIZE)
        self.assertIsNotNone(fake_ui._list_load_more_ctrl)
        # Segundo notify con el mismo orden NO debe reconstruir ni hacer shimmer
        _sync_list_view(fake_ui, many, update_lv=False)
        fake_ui._trigger_shimmer_reload.assert_not_called()
        # Cargar siguiente página completa la lista y retira el pie
        added = _append_next_gestion_page(fake_ui)
        self.assertEqual(added, 25)
        self.assertIsNone(fake_ui._list_load_more_ctrl)
        self.assertEqual(len([c for c in lv.controls if hasattr(c, "track")]), len(many))


if __name__ == "__main__":
    unittest.main()
