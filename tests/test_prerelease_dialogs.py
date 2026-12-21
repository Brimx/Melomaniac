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
from ui.theme.tokens import MOTION_PANEL_MS, ROW_DIVIDER_W, SELECTION_BAR_W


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
    def test_focus_not_forced_on_refresh_and_blur_ease_out(self) -> None:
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

        # Parada suave del blur en lugar de animate_rotation = None
        scene._sync_ambient_blur_motion(True)
        self.assertTrue(scene._amb_blur_spinning)
        scene._sync_ambient_blur_motion(False)
        self.assertFalse(scene._amb_blur_spinning)
        self.assertIsNotNone(scene._amb_blur_rotator.animate_rotation)
        self.assertEqual(scene._amb_blur_rotator.animate_rotation.duration, MOTION_PANEL_MS)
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
            patch("ui.player.now_playing_scene._resolve_local_cover", return_value=b"bw"),
            patch("ui.player.now_playing_scene.extract_ambient_pair", return_value=None),
            patch("ui.player.now_playing_scene.extract_ascii_art", return_value=None),
            patch("ui.player.now_playing_scene.extract_blurred_backdrop", return_value=None),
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


if __name__ == "__main__":
    unittest.main()
