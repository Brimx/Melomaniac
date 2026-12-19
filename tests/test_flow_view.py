"""Contrato entre la vista editorial, Flow y la cola del reproductor."""
from __future__ import annotations

import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import Mock, patch

import flet as ft

from core.models import Track
from core.music_identity import recording_ref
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
        self.assertIsInstance(self.view._feature.controls[0], ft.AnimatedSwitcher)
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
        self.assertIsInstance(self.view._feature.controls[0], ft.Container)
        _, artists, albums, _ = self.view._supplement.controls
        artists.controls[1].controls[0].controls[0].content.on_click(None)
        albums.controls[1].controls[0].controls[0].content.on_click(None)
        self.artist.assert_called_once_with("Artista", "Spotify")
        self.album.assert_called_once_with("Álbum", "Artista", "Spotify")
        self.player.play_tracks.assert_not_called()
