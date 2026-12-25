from __future__ import annotations

import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import flet as ft

from core.library_models import PlaylistSummary
from core.models import Track
from core.playlist_sync import DownloadTarget, PlaylistRef, SyncBlocked, SyncLink, SyncResult, SyncStatus
from ui.dialogs.sync_link import _register, open_download_link_dialog, open_link_dialog
from ui.views.sync_view import SyncView


class SyncViewTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.source = PlaylistSummary("Spotify", "source", "Origen")
        self.destination = PlaylistSummary("YouTube Music", "destination", "Destino")
        self.link = SyncLink(PlaylistRef("Spotify", "source", "a"), PlaylistRef("YouTube Music", "destination", "b"))
        self.runner = SimpleNamespace(
            source=SimpleNamespace(account_for=AsyncMock(side_effect=lambda platform: "a" if platform == "Spotify" else "b"),
                                   snapshot=AsyncMock()),
            remote=SimpleNamespace(validate=AsyncMock(), append=AsyncMock()),
            downloads=SimpleNamespace(validate=AsyncMock(), download=AsyncMock()),
            store=MagicMock(),
            run_once=AsyncMock(return_value=SyncResult(SyncStatus.COMPLETE, self.link.link_id, {"pending": 1})),
        )
        self.runner.store.review_counts.return_value = {}
        self.page = SimpleNamespace(services=[], run_task=MagicMock(), width=900)
        self.library = MagicMock()
        self.library.get_playlists.side_effect = lambda p: {
            "Spotify": [self.source], "YouTube Music": [self.destination],
        }.get(p, [])
        self.state = SimpleNamespace(playlist_sync=self.runner, search_candidates=AsyncMock())
        self.view = SyncView(self.page, self.state, library_state=self.library,
                             on_activity=MagicMock(), on_downloads=MagicMock())

    async def test_refresh_schedules_one_worker_and_resolves_names(self):
        self.runner.store.links.return_value = [self.link]
        self.runner.store.runs.return_value = []
        self.view.refresh()
        self.view.refresh()
        self.page.run_task.assert_called_once()
        self.runner.store.links.assert_not_called()
        await self.page.run_task.call_args.args[0]()
        self.assertEqual(self.view._links, [self.link])
        self.assertEqual(self.view._names[("Spotify", "source")], "Origen")
        self.assertEqual(len(self.view._list.controls), 1)

    async def test_simulation_uses_dry_run(self):
        with patch.object(self.view, "_show_result") as show:
            await self.view._run(self.link, True)
        self.runner.run_once.assert_awaited_once_with(self.link.link_id, dry_run=True)
        self.runner.store.add.assert_not_called()
        self.runner.remote.append.assert_not_awaited()
        show.assert_called_once()

    async def test_include_default_follows_mode_and_start_runs_only_included_links(self):
        self.runner.schedule_changed = MagicMock()
        self.runner.capture_baseline = AsyncMock(return_value=[])
        self.runner.store.add.side_effect = lambda link, baseline=None: link
        start = MagicMock()
        with (patch("ui.dialogs.sync_link.show_dialog") as show,
              patch("ui.dialogs.sync_link.close_dialog"),
              patch("ui.dialogs.sync_link._download_settings", return_value=([], str(Path.cwd()), "m4a"))):
            for touched in (False, True):
                await open_link_dialog(self.page, self.runner, self.library, MagicMock(), self.source, start=start)
                dialog = show.call_args.args[1]
                controls = dialog.content.content.controls
                mode_holder, remote = controls[3], controls[4]
                include = next(c for c in controls if isinstance(c, ft.Checkbox))
                self.assertTrue(include.value)
                if touched:
                    include.value = False
                    include.on_change(None)
                mode_holder.content.items[1].on_click(None)
                self.assertFalse(include.value)
                mode_holder.content.items[0].on_click(None)
                self.assertIs(include.value, not touched)

                next(i for i in remote.controls[0].content.items
                     if i.content.controls[1].value == "YouTube Music").on_click(None)
                remote.controls[1].on_click(None)
                show.call_args.args[1].content.content.controls[-1].controls[0].on_click(None)
                dialog.actions[-1].on_click(None)
                await self.page.run_task.call_args.args[0]()
        start.assert_called_once()
        self.assertTrue(start.call_args.args[0].include_existing)

    async def test_details_offers_to_add_missing_songs_of_an_old_link(self):
        self.runner.schedule_changed = MagicMock()
        self.runner.store.get.return_value = self.link
        self.runner.store.items.return_value = [SimpleNamespace(state="baseline")]
        self.runner.store.runs.return_value = []
        with (patch("ui.views.sync_view.show_dialog") as show,
              patch("ui.views.sync_view.close_dialog"),
              patch.object(self.view, "_button", wraps=self.view._button) as button):
            await self.view._details(self.link)
            next(c for c in button.call_args_list if c.args[0] == "sync.add_missing").args[2](None)
            self.runner.store.include_baseline.assert_not_called()
            show.call_args.args[1].actions[-1].on_click(None)
        task, link = self.page.run_task.call_args.args
        with patch.object(self.view, "_show_result"):
            await task(link)
        self.runner.store.include_baseline.assert_called_once_with(self.link.link_id)
        self.runner.run_once.assert_awaited_once_with(self.link.link_id, dry_run=False)

    async def test_previous_accounts_playlist_cannot_start_a_sync(self):
        self.source.account_ref = "previous-account"
        with self.assertRaises(SyncBlocked):
            await _register(self.runner, self.source, self.destination, False)
        self.runner.source.snapshot.assert_not_awaited()

    async def test_download_dialog_only_registers_follow_when_selected(self):
        self.runner.schedule_changed = MagicMock()
        observed = [SimpleNamespace(track=Track("new", "Nueva", "", "", "", "", "Spotify"))]
        self.runner.capture_baseline = AsyncMock(return_value=observed)
        context = {"destination_dir": str(Path.cwd())}
        with (patch("ui.dialogs.sync_link.show_dialog") as show,
              patch("ui.dialogs.sync_link.close_dialog"),
              patch("ui.dialogs.sync_link.notify"),
              patch("ui.dialogs.sync_link._register", new_callable=AsyncMock) as register,
              patch("ui.dialogs.sync_link.is_android", return_value=True)):
            download = MagicMock()
            open_download_link_dialog(self.page, self.runner, self.source, context, download)
            dialog = show.call_args.args[1]
            dialog.actions[-1].on_click(None)
            await self.page.run_task.call_args.args[0]()
            download.assert_called_once_with()
            register.assert_not_awaited()

            download.reset_mock()
            open_download_link_dialog(self.page, self.runner, self.source, context, download)
            dialog = show.call_args.args[1]
            body = dialog.content
            while isinstance(body, ft.Container):
                body = body.content
            follow, _, schedule_box, _ = body.controls
            self.assertFalse(follow.value)
            self.assertFalse(schedule_box.visible)
            follow.value = True
            follow.on_change(None)
            schedule_box.controls[0].value = "day"
            dialog.actions[-1].on_click(None)
            await self.page.run_task.call_args.args[0]()
            _, source, target, include_existing = register.await_args.args
            self.assertEqual(source, self.source)
            self.assertEqual(target.directory, str(Path.cwd().resolve()))
            self.assertFalse(include_existing)
            self.assertEqual(register.await_args.kwargs["baseline"], (self.link.source, observed))
            self.assertEqual(register.await_args.kwargs["schedule"], "day")
            download.assert_called_once_with(audio_format=target.audio_format, context=context,
                                             tracks=[observed[0].track])

    async def test_manual_execution_requires_confirming_dialog(self):
        with patch("ui.views.sync_view.show_dialog") as show, patch("ui.views.sync_view.close_dialog"):
            self.view._confirm_run(self.link)
            self.page.run_task.assert_not_called()
            dialog = show.call_args.args[1]
            dialog.actions[-1].on_click(None)
        task, link, dry_run = self.page.run_task.call_args.args
        self.assertEqual(link, self.link)
        self.assertIs(dry_run, False)
        with patch.object(self.view, "_show_result"):
            await task(link, dry_run)
        self.runner.run_once.assert_awaited_once_with(self.link.link_id, dry_run=False)

    async def test_remote_registration_requires_both_verified_accounts_and_editable_target(self):
        self.runner.store.add.side_effect = lambda link, baseline=None: link
        self.runner.capture_baseline = AsyncMock(return_value=[])
        registered = await _register(self.runner, self.source, self.destination, False, schedule="six_hours")
        self.assertTrue(registered.while_open)
        self.assertEqual(registered.interval_seconds, 21600)
        self.assertEqual((registered.source, registered.target), (self.link.source, self.link.target))
        self.runner.remote.validate.assert_awaited_once_with(self.link.target)
        self.runner.run_once.assert_not_awaited()
        self.runner.remote.append.assert_not_awaited()
        self.runner.store.add.reset_mock()
        self.runner.remote.validate.side_effect = SyncBlocked(SyncStatus.PERMISSION, "target_not_editable")
        with self.assertRaises(SyncBlocked):
            await _register(self.runner, self.source, self.destination, False)
        self.runner.store.add.assert_not_called()
        self.runner.source.account_for.side_effect = None
        self.runner.source.account_for.return_value = None
        with self.assertRaises(SyncBlocked):
            await _register(self.runner, self.source, self.destination, False)
        self.runner.store.add.assert_not_called()

    async def test_download_registration_rolls_back_new_manifest_if_validation_fails(self):
        target = DownloadTarget("local-id", str(Path.cwd()), "m4a")
        self.runner.downloads.validate.side_effect = SyncBlocked(SyncStatus.PERMISSION, "manifest_unavailable")
        with patch("ui.dialogs.sync_link.save_local_manifest") as save, patch("ui.dialogs.sync_link.remove_local_manifest") as remove:
            with self.assertRaises(SyncBlocked):
                await _register(self.runner, self.source, target, True, new_name="Destino")
        save.assert_called_once_with(name="Destino", manifest_id="local-id")
        remove.assert_called_once_with("local-id")
        self.runner.store.add.assert_not_called()
        self.runner.downloads.download.assert_not_awaited()

    async def test_playlist_picker_filters_by_provider_and_excludes_invalid_destinations(self):
        long_name = "Playlist de destino con un nombre largo para comprobar el ajuste en pantallas pequeñas"
        alternate = PlaylistSummary("Spotify", "alternate", long_name)
        collection = PlaylistSummary("Spotify", "collection:tracks", "Favoritas")
        self.library.get_playlists.side_effect = lambda p: {
            "Spotify": [self.source, alternate, collection], "YouTube Music": [self.destination],
        }.get(p, [])

        for width in (320, 900):
            with self.subTest(width=width):
                self.page.width = width
                with (patch("ui.dialogs.sync_link.show_dialog") as show,
                      patch("ui.dialogs.sync_link.close_dialog"),
                      patch("ui.dialogs.sync_link._download_settings", return_value=([], str(Path.cwd()), "m4a"))):
                    await open_link_dialog(self.page, self.runner, self.library, self.view.refresh, self.source)
                    dialog = show.call_args.args[1]
                    source_provider_holder, choose_source, source_name, mode_holder, remote, local = dialog.content.content.controls[:6]
                    save = dialog.actions[-1]
                    self.assertEqual(source_provider_holder.content.content.content.controls[2].value, "Spotify")
                    self.assertEqual(source_name.value, self.source.name)
                    self.assertTrue(save.disabled)

                    choose_source.on_click(None)
                    source_picker = show.call_args.args[1]
                    self.assertEqual(
                        [row.content.controls[1].controls[0].value
                         for row in source_picker.content.content.controls[-1].controls],
                        [self.source.name, long_name, collection.name],
                    )
                    target_provider_holder, choose_target, target_name = remote.controls
                    from core.i18n import t
                    self.assertEqual(target_provider_holder.content.content.content.controls[2].value, t("sync.target_provider"))
                    target_items = {item.content.controls[1].value: item for item in target_provider_holder.content.items}
                    target_items["Spotify"].on_click(None)
                    choose_target.on_click(None)
                    self.assertIs(show.call_args.args[0], self.page)
                    picker = show.call_args.args[1]
                    if width == 320:
                        self.assertLess(picker.content.width, width)
                    search, results = picker.content.content.controls
                    self.assertGreater(results.height, 0)
                    self.assertEqual(
                        [row.content.controls[1].controls[0].value for row in results.controls], [long_name])
                    search.value = "xyz"
                    search.on_change(None)
                    self.assertIsNone(getattr(results.controls[0], "on_click", None))
                    search.value = "NOMBRE LARGO"
                    search.on_change(None)
                    self.assertEqual(results.controls[0].content.controls[1].controls[0].value, long_name)
                    results.controls[0].on_click(None)
                    self.assertEqual(target_name.value, long_name)
                    self.assertFalse(save.disabled)

                    target_items = {item.content.controls[1].value: item for item in target_provider_holder.content.items}
                    target_items["YouTube Music"].on_click(None)
                    self.assertFalse(target_name.visible)
                    self.assertTrue(save.disabled)
                    mode_holder.content.items[1].on_click(None)
                    self.assertTrue(local.visible)
                    self.assertFalse(remote.visible)
                    self.assertFalse(save.disabled)
        self.runner.store.add.assert_not_called()

    async def test_review_search_filters_out_other_platforms_and_invalid_ids(self):
        original = Track("track", "Canción", "Artista", "", "", "", "Spotify")
        correct = Track("candidate", "Canción", "Artista", "", "", "", "YouTube Music")
        invalid = Track("https://example.org", "Otra", "Artista", "", "", "", "YouTube Music")
        self.state.search_candidates.return_value = [original, correct, invalid]
        with patch("ui.views.sync_view.show_dialog") as show:
            self.view._review_item(self.link, SimpleNamespace(track=original, reason="match_required"))
        dialog = show.call_args.args[1]
        panel = dialog.content.content
        self.assertEqual(await panel._search_fn("Canción editada"), [correct])
        self.state.search_candidates.assert_awaited_once_with("YouTube Music", "Canción editada")
        self.runner.store.review.assert_not_called()

    async def test_download_registration_persists_source_covers_and_mirror_flag(self):
        source_with_cover = PlaylistSummary(
            "Spotify",
            "source",
            "Origen",
            cover_urls=["https://example.org/cover.jpg"],
            external_url="https://open.spotify.com/playlist/source",
        )
        target = DownloadTarget("local-cover-id", str(Path.cwd()), "m4a")
        self.library._download_manifest_covers = lambda urls, _dir, _key, _base: ["covers/local-cover-id_0.jpg"]
        with patch("ui.dialogs.sync_link.save_local_manifest") as save:
            await _register(
                self.runner,
                source_with_cover,
                target,
                True,
                new_name="Destino",
                mirror_deletions=True,
                library=self.library,
            )
        save.assert_called_once_with(
            name="Destino",
            manifest_id="local-cover-id",
            platform="Spotify",
            playlist_id="source",
            img_url="https://example.org/cover.jpg",
            cover_urls=["https://example.org/cover.jpg"],
            cover_files=["covers/local-cover-id_0.jpg"],
            external_url="https://open.spotify.com/playlist/source",
        )
        added_link = self.runner.store.add.call_args.args[0]
        self.assertTrue(added_link.mirror_deletions)

    async def test_live_progress_updates_active_card_and_next_sync_label(self):
        self.runner.store.links.return_value = [self.link]
        self.runner.store.runs.return_value = []
        self.runner.progress_callback = None
        seen_progress = []

        async def fake_run(link_id, dry_run=False):
            self.assertIsNotNone(self.view._progress_box)
            cb = self.runner.progress_callback
            self.assertTrue(callable(cb))
            cb({"link_id": link_id, "phase": "resolving", "done": 3, "total": 10, "track": "Crying Lightning"})
            seen_progress.append((self.view._progress_bar.value, self.view._progress_counter.value))
            return SyncResult(SyncStatus.COMPLETE, link_id, {"confirmed": 3})

        self.runner.run_once.side_effect = fake_run
        self.view._links = [self.link]
        self.view._names = {("Spotify", "source"): "M.M.", ("YouTube Music", "destination"): "M.M."}
        with patch.object(self.view, "_show_result"):
            await self.view._run(self.link, False)
        self.assertEqual(seen_progress, [(0.3, "3/10")])
        self.assertIsNone(self.runner.progress_callback)

    def test_mobile_card_never_places_expand_inside_wrapped_row(self):
        mobile_page = SimpleNamespace(services=[], run_task=MagicMock(), width=390, platform=ft.PagePlatform.ANDROID)
        view = SyncView(mobile_page, self.state, library_state=self.library,
                        on_activity=MagicMock(), on_downloads=MagicMock())
        view._links = [self.link]
        view._names = {("Spotify", "source"): "M.M.", ("YouTube Music", "destination"): "M.M."}
        card = view._card(self.link)

        def walk(ctrl):
            if isinstance(ctrl, ft.Row) and getattr(ctrl, "wrap", False):
                for child in (ctrl.controls or ()):
                    self.assertFalse(bool(getattr(child, "expand", False)), f"Expanded child in wrapped Row: {child}")
            for child in (getattr(ctrl, "controls", None) or ()):
                walk(child)
            inner = getattr(ctrl, "content", None)
            if inner is not None:
                walk(inner)

        walk(card)


if __name__ == "__main__":
    unittest.main()
