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

    async def test_flow_mix_slider_and_labels_update_recommendations_without_playing(self):
        self.page.width = 390
        self.view.refresh()
        await self.finish_task()
        slider = self.view._mix_slider
        self.assertEqual((slider.min, slider.max, slider.divisions, slider.value), (0, 2, 2, 1))
        slider.value = 2
        await slider.on_change(SimpleNamespace(control=slider))
        await self.finish_task()
        self.save_mix.assert_called_once_with("exploratory")
        self.assertIs(self.view._current().track, self.second)
        familiar = self.view._mix_labels[0]
        await familiar.content.on_click(SimpleNamespace(control=familiar.content))
        await self.finish_task()
        self.save_mix.assert_called_with("familiar")
        self.assertEqual(slider.value, 0)
        self.assertTrue(familiar.selected)
        self.assertIs(self.view._current().track, self.first)
        self.load.assert_called_once()
        self.player.play_tracks.assert_not_called()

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
