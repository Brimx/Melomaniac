"""Contrato entre la vista editorial, Flow y la cola del reproductor."""
from __future__ import annotations

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

import flet as ft

from core.i18n import t
from core.models import Track
from engine.flow import artist_key
from services.flow import FlowService
from ui.views.flow_view import FlowView


class FlowViewTest(IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        flow = FlowService(Path(directory) / "feedback.json")
        self.favorite = Track("favorite", "Referencia", "Artista", "Álbum", "", "", "Spotify", genre="synthwave")
        self.first = Track("first", "Canción A", "Artista", "Álbum", "", "", "Spotify", genre="synthwave")
        self.second = Track("second", "Canción B", "Otra", "Otro álbum", "", "", "Spotify", genre="synthwave")
        self.load = Mock(side_effect=lambda: flow.catalog([self.first, self.second], favorites=[self.favorite]))
        self.page = Mock()
        self.tasks = []
        self.page.run_task.side_effect = lambda fn, *args: self.tasks.append(asyncio.create_task(fn(*args)))
        self.player = Mock()
        self.artist = Mock()
        self.album = Mock()
        self.listening = Mock()
        self.statistics = Mock()
        self.enterContext(patch("ui.views.flow_view.settings_store.get_flow_mix", return_value="balanced"))
        self.save_mix = self.enterContext(patch("ui.views.flow_view.settings_store.set_flow_mix"))
        self.view = FlowView(
            self.page, SimpleNamespace(insights=SimpleNamespace(catalog=self.load, flow=flow)),
            player_bar=self.player, on_artist=self.artist, on_album=self.album,
            on_listening=self.listening, on_statistics=self.statistics,
        )
        self.enterContext(patch("ui.views.flow_view.settings_store.get_reduce_motion", return_value=False))

    async def finish_task(self):
        await self.tasks.pop()

    async def test_carousel_and_station_start_only_from_their_actions(self):
        self.view.refresh()
        self.view.refresh()
        self.page.run_task.assert_called_once()
        self.load.assert_not_called()
        await self.finish_task()
        self.player.play_tracks.assert_not_called()
        self.assertIs(self.view._current().track, self.first)
        self.assertIsInstance(self.view._card_gesture.content, ft.AnimatedSwitcher)
        self.view._alternatives.controls[1].controls[0].content.on_click(None)
        self.assertIs(self.view._current().track, self.second)
        self.player.play_tracks.assert_not_called()
        player_actions = self.view._switcher.content.content.controls[1].controls[-1].controls
        player_actions[0].on_click(None)
        self.player.open_add_to_playlist.assert_called_once_with(self.second)
        self.player.play_tracks.assert_not_called()
        player_actions[1].on_click(None)
        self.player.play_tracks.assert_called_once_with([self.second])
        self.view._play_station("discovery")
        self.player.play_tracks.assert_called_with([self.first, self.second], autoplay=False)
        self.view._play_station("personal")
        tracks = self.player.play_tracks.call_args.args[0]
        self.assertIn(self.favorite, tracks)
        self.assertEqual(self.player.play_tracks.call_args.kwargs, {"autoplay": False})

    async def test_compact_swipe_and_resize_preserve_song_and_do_not_play(self):
        self.page.width = 390
        self.view.refresh()
        await self.finish_task()
        self.assertIsInstance(self.view._switcher.content.content, ft.Column)
        self.view._swipe_update(SimpleNamespace(local_delta=SimpleNamespace(x=-80)))
        self.view._swipe_end(SimpleNamespace(primary_velocity=0))
        self.assertIs(self.view._current().track, self.second)
        self.page.width = 1024
        self.view.sync_layout()
        self.assertIsInstance(self.view._switcher.content.content, ft.Row)
        self.assertIs(self.view._current().track, self.second)
        self.player.play_tracks.assert_not_called()
        self.view._artist_station(self.first.artist)
        await self.finish_task()
        self.assertFalse(self.player.play_tracks.call_args.kwargs["autoplay"])

    async def test_flow_mix_fader_and_labels_update_recommendations_without_playing(self):
        self.page.width = 390
        self.view.refresh()
        await self.finish_task()
        fader = self.view._mix_slider
        self.assertAlmostEqual(fader.value, 0.5)
        self.assertEqual(fader._stops, [0.0, 0.5, 1.0])
        self.assertEqual(len(fader._ticks), 3)
        # El arrastre se asienta en la parada más cercana (posición magnética).
        fader._on_drag_update(SimpleNamespace(local_position=SimpleNamespace(x=fader._track_width * 0.98)))
        self.assertEqual(fader.value, 1.0)
        self.view._on_mix_drag_end(SimpleNamespace(control=fader))
        await self.finish_task()
        self.save_mix.assert_called_once_with("exploratory")
        self.assertEqual(fader.value, 1.0)  # posición magnética
        self.assertIs(self.view._current().track, self.second)
        familiar, familiar_text = self.view._mix_labels[0]
        familiar.content.on_click(SimpleNamespace(control=familiar.content))
        await self.finish_task()
        self.save_mix.assert_called_with("familiar")
        self.assertEqual(fader.value, 0.0)
        self.assertTrue(familiar.selected)
        self.assertNotEqual(familiar_text.color, self.view._mix_labels[1][1].color)
        self.assertIs(self.view._current().track, self.first)
        self.load.assert_called_once()
        self.player.play_tracks.assert_not_called()

    async def test_mix_requests_different_radio_seeds_and_rebuilds_the_pool(self):
        self.view._state.service = Mock()
        flow = self.view._state.insights.flow
        favorites = [Track(str(i), f"Song {i}", f"Band {i}", "", "", "", "YouTube Music")
                     for i in range(12)]
        self.load.side_effect = lambda **kw: flow.catalog(kw.pop('extra_candidates', []), favorites=favorites, **kw)
        def radio(seed):
            return [Track("new" + seed.id, "New " + seed.name, "Other " + seed.artist,
                          "", "", "", "YouTube Music")]
        with patch.object(FlowService, "online_candidates", side_effect=radio):
            self.view.refresh()
            await self.finish_task()
            initial = {item.track.id for item in self.view._result.songs}
            self.view._select_mix(2)
            await self.finish_task()
            changed = {item.track.id for item in self.view._result.songs}
        self.assertTrue(initial and changed)
        self.assertNotEqual(initial, changed)
        self.player.play_tracks.assert_not_called()

    async def test_select_mix_shows_ascii_skeleton_while_loading_and_stops_it(self):
        from ui.components.skeletons import FlowSkeletonCard

        self.view.refresh()
        self.assertIsInstance(self.view._status.content, FlowSkeletonCard)
        self.assertTrue(self.view._status.visible)
        self.assertFalse(self.view._feature.visible)
        await self.finish_task()
        self.assertFalse(self.view._status.visible)
        self.assertTrue(self.view._feature.visible)
        self.assertEqual(self.view._skeleton_tasks, [])

        self.view._select_mix(2)
        self.assertIsInstance(self.view._status.content, FlowSkeletonCard)
        self.assertTrue(self.view._status.visible)
        self.assertFalse(self.view._feature.visible)
        await self.finish_task()
        self.assertFalse(self.view._status.visible)
        self.assertTrue(self.view._feature.visible)
        self.assertEqual(self.view._skeleton_tasks, [])

    async def test_reenter_flow_refreshes_the_library_after_an_import(self):
        self.view.refresh()
        await self.finish_task()
        self.assertIsNotNone(self.view._current())
        self.load.side_effect = None
        self.load.return_value = self.view._state.insights.flow.catalog(
            [self.first, self.second], favorites=[self.favorite], library_tracks=[self.first, self.second, self.favorite],
        )
        self.view.refresh()
        await self.finish_task()
        self.assertIsNone(self.view._current())
        self.assertFalse(self.view._stations["personal"])
        self.assertFalse(self.view._stations["discovery"])

    async def test_online_expansion_marks_radio_tracks_as_related(self):
        self.view._state.service = Mock()
        catalog = self.view._state.insights.flow.catalog([self.first], favorites=[self.favorite])
        new = Track("new", "Nueva", "Artista nuevo", "Álbum", "", "", "YouTube Music")
        with patch.object(FlowService, "online_candidates", return_value=[new, new]) as fetch:
            tracks, refs, related = self.view._online_expansion(catalog)
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(tracks, [new])
        key = artist_key(self.favorite.artist)
        self.assertEqual(refs, {})
        self.assertEqual(related, {artist_key(new.artist): key})
        expanded = self.view._state.insights.flow.catalog(
            tracks, favorites=[self.favorite], related=related, artist_refs=refs,
        )
        self.assertEqual(expanded.build().songs[0].reason.code, "related")

    async def test_hidden_recommendation_is_removed_and_undo_restores_it(self):
        self.view.refresh()
        await self.finish_task()
        self.view._correct("hidden", self.first)
        await self.finish_task()
        self.assertEqual([item.track for item in self.view._result.songs], [self.second])
        self.assertTrue(self.view._feedback.visible)
        self.view._feedback.content.controls[1].on_click(None)
        await self.finish_task()
        self.assertEqual([item.track for item in self.view._result.songs], [self.first, self.second])
        self.assertIs(self.view._current().track, self.second)

    async def test_download_uses_the_shared_queue_and_replaces_the_song_in_place(self):
        queued = []

        def download(tracks, **kw):
            async def finish():
                tracks[0].source_path = "cancion.mp3"
            queued.append((list(tracks), kw))
            return asyncio.create_task(finish())

        self.view._state.download_tracks = download
        self.view.refresh()
        await self.finish_task()
        button = self.view._switcher.content.content.controls[1].controls[-1].controls[2]
        self.assertEqual(button.tooltip, t("components.song_row.action_download"))
        with (patch("ui.views.flow_view.settings_store.get_download_dir", return_value="destino"),
              patch("ui.views.flow_view.notify") as notice):
            button.on_click(None)
            await self.tasks.pop()
        self.assertEqual(queued, [([self.first], {"destination_dir": "destino"})])
        notice.assert_called_once()
        self.assertEqual(self.tasks, [])
        self.assertEqual([item.track for item in self.view._result.songs], [self.second])

    async def test_failed_download_start_keeps_the_song(self):
        self.view.refresh()
        await self.finish_task()
        self.view._state.download_tracks = Mock(side_effect=OSError("sin espacio"))
        with (patch("ui.views.flow_view.settings_store.get_download_dir", return_value=""),
              patch("ui.views.flow_view.notify") as notice):
            self.view._download(self.first)
            await self.finish_task()
        self.assertEqual(notice.call_args.kwargs, {"kind": "error"})
        self.assertEqual(self.tasks, [])
        self.assertIs(self.view._current().track, self.first)

    async def test_compact_card_keeps_text_only_on_the_main_action(self):
        self.page.width = 390
        self.view.refresh()
        await self.finish_task()
        actions = self.view._switcher.content.content.controls[1].controls[-1].controls
        self.assertEqual(
            [control.tooltip for control in actions[1:3]],
            [t("components.song_row.action_play"), t("components.song_row.action_download")],
        )
        actions[1].on_click(None)
        self.player.play_tracks.assert_called_once_with([self.first])

    async def test_refresh_button_asks_for_a_new_list_and_reentry_keeps_it(self):
        flow = self.view._state.insights.flow
        pool = [self.first, self.second]
        self.load.side_effect = lambda: flow.catalog(pool, favorites=[self.favorite])
        self.view.refresh()
        await self.finish_task()
        pool[:] = [Track("new", "Otra cosa", "Nueva", "Disco nuevo", "", "", "Spotify", genre="synthwave")]
        self.view.refresh()
        await self.finish_task()
        self.assertEqual([item.track for item in self.view._result.songs[:2]], [self.first, self.second])
        self.view._rotate_radio()
        await self.finish_task()
        self.assertEqual([item.track for item in self.view._result.songs], pool)

    async def test_completion_shelf_opens_the_album_and_hides_when_empty(self):
        flow = self.view._state.insights.flow
        missing = Track("missing", "Falta", "Artista", "Álbum", "", "", "Spotify", genre="synthwave")
        self.load.side_effect = lambda: flow.catalog(
            [missing], favorites=[self.favorite], library_tracks=[self.favorite],
        )
        self.view.refresh()
        await self.finish_task()
        title = t("flow.complete_album")
        sections = [
            section for section in self.view._supplement.controls
            if getattr(section.controls[0], "value", None) == title
        ]
        self.assertEqual(len(sections), 1)
        sections[0].controls[1].controls[0].controls[0].content.on_click(None)
        self.album.assert_called_once_with("Álbum", "Artista", "Spotify", missing_only=True)
        self.load.side_effect = lambda: flow.catalog([self.second], favorites=[self.favorite])
        self.view.refresh()
        await self.finish_task()
        self.assertNotIn(title, [getattr(s.controls[0], "value", None) for s in self.view._supplement.controls])

    async def test_empty_profile_exposes_history_and_statistics_without_playback(self):
        self.load.side_effect = None
        self.load.return_value = self.view._state.insights.flow.catalog([self.first])
        self.view.refresh()
        await self.finish_task()
        self.assertFalse(self.view._feature.visible)
        self.assertTrue(self.view._status.visible)
        station_controls = self.view._supplement.controls[0].controls[1].controls
        self.assertTrue(all(button.disabled for button in station_controls))
        profile_actions = self.view._supplement.controls[-1].controls[-1].controls
        profile_actions[0].on_click(None)
        profile_actions[1].on_click(None)
        self.listening.assert_called_once_with()
        self.statistics.assert_called_once_with()
        self.player.play_tracks.assert_not_called()

    async def test_group_cards_open_artist_and_album_without_playback(self):
        with patch("ui.views.flow_view.settings_store.get_reduce_motion", return_value=True):
            self.view.refresh()
            await self.finish_task()
        self.assertIsInstance(self.view._card_gesture.content, ft.Container)
        _, artists, albums, _ = self.view._supplement.controls
        artists.controls[1].controls[0].controls[0].content.on_click(None)
        albums.controls[1].controls[0].controls[0].content.on_click(None)
        self.artist.assert_called_once_with("Artista", "Spotify")
        self.album.assert_called_once_with("Álbum", "Artista", "Spotify")
        self.player.play_tracks.assert_not_called()

    async def test_card_gesture_wraps_recommendation_card_and_handles_flet_drag_events(self):
        self.page.width = 390
        self.view.refresh()
        await self.finish_task()
        gesture = self.view._card_gesture
        self.assertIsInstance(gesture, ft.GestureDetector)
        self.assertIs(gesture.content, self.view._switcher)
        self.assertIsNone(gesture.on_vertical_drag_update)
        self.assertIsNone(gesture.on_vertical_drag_end)
        self.assertEqual(gesture.drag_interval, 16)
        self.assertIs(self.view._current().track, self.first)

        # Swipe izquierda por distancia start→end (sin updates intermedios).
        gesture.on_horizontal_drag_start(SimpleNamespace(global_position=ft.Offset(220, 180)))
        gesture.on_horizontal_drag_end(SimpleNamespace(
            global_position=ft.Offset(160, 180), primary_velocity=0.0, velocity=ft.Offset(0, 0),
        ))
        self.assertIs(self.view._current().track, self.second)

        # Swipe derecha por velocidad usando velocity.x cuando primary_velocity es None.
        gesture.on_horizontal_drag_start(SimpleNamespace(global_position=ft.Offset(120, 180)))
        gesture.on_horizontal_drag_end(SimpleNamespace(
            global_position=ft.Offset(130, 180), primary_velocity=None, velocity=ft.Offset(420, 0),
        ))
        self.assertIs(self.view._current().track, self.first)

        # Swipe izquierda por primary_delta acumulado.
        gesture.on_horizontal_drag_start(SimpleNamespace(global_position=None, local_position=None))
        gesture.on_horizontal_drag_update(SimpleNamespace(primary_delta=-20.0))
        gesture.on_horizontal_drag_update(SimpleNamespace(primary_delta=-20.0))
        gesture.on_horizontal_drag_end(SimpleNamespace(primary_velocity=0.0, velocity=ft.Offset(0, 0)))
        self.assertIs(self.view._current().track, self.second)

        # Gesto corto no dispara cambio.
        gesture.on_horizontal_drag_start(SimpleNamespace(global_position=ft.Offset(100, 180)))
        gesture.on_horizontal_drag_update(SimpleNamespace(primary_delta=-12.0))
        gesture.on_horizontal_drag_end(SimpleNamespace(
            global_position=ft.Offset(88, 180), primary_velocity=-60.0, velocity=ft.Offset(-60, 0),
        ))
        self.assertIs(self.view._current().track, self.second)

        # Gesto cancelado limpia el estado acumulado.
        gesture.on_horizontal_drag_start(SimpleNamespace(global_position=ft.Offset(200, 180)))
        gesture.on_horizontal_drag_update(SimpleNamespace(primary_delta=-80.0))
        gesture.on_horizontal_drag_cancel(None)
        gesture.on_horizontal_drag_end(SimpleNamespace(
            global_position=ft.Offset(200, 180), primary_velocity=0.0, velocity=ft.Offset(0, 0),
        ))
        self.assertIs(self.view._current().track, self.second)
        self.player.play_tracks.assert_not_called()

    async def test_customize_profile_button_opens_dialog_and_refreshes_on_change(self):
        from ui.components.widgets import AppSwitch

        self.view.refresh()
        await self.finish_task()
        header_controls = self.view._body_col.controls[0].controls
        self.assertIn(self.view._customize_btn, header_controls)
        profile_actions = self.view._supplement.controls[-1].controls[-1].controls
        self.assertEqual(len(profile_actions), 2)

        with (
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_profile_nick", return_value=""),
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_profile_avatar", return_value=""),
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_flow_sources",
                  return_value={"local_listening": True, "favorites": True, "playlists": True}),
            patch("ui.dialogs.flow_profile_dialog.settings_store.set_flow_source") as set_src,
            patch("ui.dialogs.flow_profile_dialog.show_dialog") as show_dlg,
            patch("ui.dialogs.flow_profile_dialog.close_dialog"),
        ):
            self.view._customize_btn.on_click(None)
            await self.finish_task()
            show_dlg.assert_called_once()
            dlg = show_dlg.call_args.args[1]
            # Toggle first source switch (local_listening)
            sources_card = dlg.content.content.controls[1]
            first_switch = sources_card.content.controls[1].controls[1]
            self.assertIsInstance(first_switch, AppSwitch)
            first_switch._toggle()
            set_src.assert_called_once_with("local_listening", False)
            # Close triggers refresh via _on_profile_changed
            self.view._expanded[("k",)] = ([], {}, {})
            self.view._base_catalog = object()
            dlg._on_request_close()
            self.assertEqual(self.view._expanded, {})
            self.assertIsNone(self.view._base_catalog)
            await self.finish_task()
            self.assertEqual(self.load.call_count, 2)

    async def test_flow_profile_dialog_uses_app_switch_and_identity_controls(self):
        from unittest.mock import AsyncMock
        from ui.components.widgets import AppSwitch
        from ui.dialogs.flow_profile_dialog import show_flow_profile_dialog

        def _walk(ctrl):
            yield ctrl
            content = getattr(ctrl, "content", None)
            if content is not None:
                yield from _walk(content)
            for child in getattr(ctrl, "controls", None) or ():
                yield from _walk(child)

        summary = SimpleNamespace(id="pl1", name="Mix", platform="Local")
        on_identity_changed = Mock()
        picker = SimpleNamespace(
            pick_files=AsyncMock(return_value=[SimpleNamespace(path="/tmp/avatar.png")])
        )
        with (
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_profile_nick", return_value="Santi"),
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_profile_avatar", return_value=""),
            patch("ui.dialogs.flow_profile_dialog.settings_store.set_profile_nick") as set_nick,
            patch("ui.dialogs.flow_profile_dialog.settings_store.save_profile_avatar_from_file", return_value="/tmp/saved.png") as save_avatar,
            patch("ui.dialogs.flow_profile_dialog.settings_store.clear_profile_avatar") as clear_avatar,
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_flow_sources",
                  return_value={"local_listening": True, "favorites": True, "playlists": True}),
            patch("ui.dialogs.flow_profile_dialog.toggle_profile_inclusion") as toggle_pl,
            patch("ui.dialogs.flow_profile_dialog.show_dialog"),
            patch("ui.dialogs.flow_profile_dialog.close_dialog") as close_dlg,
            patch("ui.dialogs.flow_profile_dialog.notify"),
        ):
            dlg = show_flow_profile_dialog(
                self.page,
                self.view._state.insights,
                Mock(),
                playlists=[(summary, True)],
                picker=picker,
                on_identity_changed=on_identity_changed,
            )
            nodes = list(_walk(dlg.content))
            self.assertEqual([n for n in nodes if isinstance(n, ft.Switch)], [])
            switches = [n for n in nodes if isinstance(n, AppSwitch)]
            self.assertEqual(len(switches), 4)
            switches[-1]._toggle()
            toggle_pl.assert_called_once_with(summary)

            identity_card = dlg.content.content.controls[0]
            nick_field = identity_card.content.controls[1].controls[1]
            btns_row = identity_card.content.controls[2]
            pick_btn, clear_btn = btns_row.controls[0], btns_row.controls[1]
            self.assertEqual(nick_field.value, "Santi")
            self.assertFalse(pick_btn.disabled)
            self.assertTrue(clear_btn.disabled)

            # Pick avatar
            await pick_btn.on_click(None)
            picker.pick_files.assert_awaited_once_with(
                allow_multiple=False,
                allowed_extensions=["png", "jpg", "jpeg", "webp"],
            )
            save_avatar.assert_called_once_with("/tmp/avatar.png")
            self.assertFalse(clear_btn.disabled)
            self.assertEqual(on_identity_changed.call_count, 1)

            # Clear avatar
            clear_btn.on_click(None)
            clear_avatar.assert_called_once_with()
            self.assertTrue(clear_btn.disabled)
            self.assertEqual(on_identity_changed.call_count, 2)

            # Change nick and close
            nick_field.value = "NuevoNick"
            self.assertEqual(len(dlg.actions), 1)
            dlg.actions[0].on_click(None)
            set_nick.assert_called_once_with("NuevoNick")
            self.assertEqual(on_identity_changed.call_count, 3)
            close_dlg.assert_called_once_with(self.page, dlg)

    async def test_flow_profile_dialog_manages_seeds_exclusions_and_restore(self):
        from ui.dialogs.flow_profile_dialog import show_flow_profile_dialog

        flow = self.view._state.insights.flow
        flow.set_feedback("hidden", self.first, active=True)
        on_changed = Mock()
        with (
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_profile_nick", return_value=""),
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_profile_avatar", return_value=""),
            patch("ui.dialogs.flow_profile_dialog.settings_store.get_flow_sources",
                  return_value={"local_listening": True, "favorites": True, "playlists": True}),
            patch("ui.dialogs.flow_profile_dialog.show_dialog"),
            patch("ui.dialogs.flow_profile_dialog.close_dialog"),
        ):
            dlg = show_flow_profile_dialog(self.page, self.view._state.insights, on_changed, playlists=[])
            artists_card = dlg.content.content.controls[3]
            seed_row = artists_card.content.controls[1]
            exclude_row = artists_card.content.controls[4]
            feedback_row = artists_card.content.controls[6]

            # Add seed artist
            seed_row.controls[0].value = "Daft Punk"
            seed_row.controls[1].on_click(None)
            self.assertIn("Daft Punk", flow.feedback().artist_seeds)

            # Exclude artist
            exclude_row.controls[0].value = "Bad Artist"
            exclude_row.controls[1].on_click(None)
            self.assertIn("Bad Artist", flow.feedback().excluded_artists)

            # Restore hidden tracks
            self.assertTrue(feedback_row.visible)
            feedback_row.content.controls[1].on_click(None)
            self.assertEqual(flow.feedback().hidden, frozenset())
            self.assertFalse(feedback_row.visible)

            dlg._on_request_close()
            on_changed.assert_called_once_with()

    async def test_mobile_hides_pager_arrows_and_cover_tap_plays_song(self):
        mobile_page = SimpleNamespace(
            width=390,
            platform=ft.PagePlatform.ANDROID,
            overlay=[],
            run_task=self.page.run_task,
            update=Mock(),
        )
        mobile_view = FlowView(
            mobile_page, self.view._state,
            player_bar=self.player, on_artist=self.artist, on_album=self.album,
            on_listening=self.listening, on_statistics=self.statistics,
        )
        mobile_view.refresh()
        await self.finish_task()
        # En móvil no hay flechas < / >, solo el indicador numérico.
        self.assertEqual(mobile_view._pager.controls, [mobile_view._count])
        # En PC sí están las flechas < / >.
        self.assertEqual(self.view._pager.controls, [self.view._previous, self.view._count, self.view._next])
        # Tocar la portada principal reproduce la canción activa.
        cover_host = mobile_view._switcher.content.content.controls[0]
        cover_art = cover_host.content
        self.assertIsNotNone(cover_art.on_click)
        cover_art.on_click(None)
        self.player.play_tracks.assert_called_once_with([self.first])
        # El menú de 3 puntos está alineado a la derecha tras un spacer expandible.
        action_row = mobile_view._switcher.content.content.controls[1].controls[-1]
        self.assertTrue(getattr(action_row.controls[-2], "expand", False))
