"""Administración de sincronizaciones persistentes desde la app."""
from __future__ import annotations

import asyncio
from datetime import datetime

import flet as ft

from core.config import PLATFORM_ORDER
from core.i18n import t
from core.jobs import opaque_id
from core.playlist_sync import DownloadTarget, PlaylistRef, SyncBlocked, SyncLink, SyncResult
from ui.components.widgets import (
    _ghost_btn, _primary_btn, app_dialog, app_text, close_dialog, dialog_action,
    empty_state, notify, safe_update, show_dialog, status_chip,
)
from ui.dialogs.recovery_panel import AlternativeSearchPanel
from ui.dialogs.sync_link import open_link_dialog, schedule_picker
from ui.theme.fonts import FONT_HEADLINE_BOLD
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    BG_PANEL, BORDER_MUTED, FS_META, FS_PAGE, FS_ROW, MOBILE_TOUCH_TARGET,
    RADIUS_SHARP, SPACE_2, SPACE_3, SPACE_4, TEXT_MUTED,
)


_ISSUES = frozenset({"review", "uncertain", "sending", "retry", "pending"})
_ISSUES_PER_PAGE = 12
_STATUS_KINDS = {"complete": "ok", "review": "warn", "deferred": "warn", "permission": "err", "error": "err"}


def _reason(code: str) -> str:
    key = f"sync.reason.{code}"
    label = t(key)
    return label if label != key else t("sync.reason.generic")


def _when(timestamp: float | None) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%x %H:%M") if timestamp else t("sync.never")


class SyncView(ft.Container):
    def __init__(self, page, state, *, library_state, on_activity, on_downloads):
        super().__init__(expand=True, padding=SPACE_4)
        self._page_ref = page
        self._state = state
        self._library = library_state
        self._runner = getattr(state, "playlist_sync", None)
        self._picker = ft.FilePicker()
        page.services.append(self._picker)
        self._busy = False
        self._loading = False
        self._reload = False
        self._names: dict[tuple[str, str], str] = {}
        self._links: list[SyncLink] = []
        self._latest: dict[str, SyncResult] = {}
        self._list = ft.ListView(expand=True, spacing=SPACE_3)
        self._operation = app_text(t("sync.working"), color=TEXT_MUTED, visible=False)
        self._add = _primary_btn(t("sync.new"), PIcons.LINK, lambda _: self.open_new(), height=MOBILE_TOUCH_TARGET)
        self.content = ft.Column([
            app_text(t("sync.title"), size=FS_PAGE, font_family=FONT_HEADLINE_BOLD),
            app_text(t("sync.subtitle"), color=TEXT_MUTED),
            self._actions([
                self._add,
                self._button("sync.activity", PIcons.LIST_BULLETS, lambda _: on_activity()),
                self._button("sync.downloads", PIcons.FOLDER, lambda _: on_downloads()),
            ]),
            self._operation,
            self._list,
        ], spacing=SPACE_3, expand=True)
        self._render()

    @staticmethod
    def _actions(controls):
        return ft.Row(controls, wrap=True, spacing=SPACE_2, run_spacing=SPACE_2)

    def _button(self, key, icon, on_click, *, disabled=False):
        return _ghost_btn(t(key), icon, on_click, height=MOBILE_TOUCH_TARGET, disabled=disabled)

    def refresh(self) -> None:
        self._reload = True
        if not self._loading and self._runner is not None:
            self._loading = True
            self._render()
            self._page_ref.run_task(self._load)

    def _read(self):
        store = self._runner.store
        links = store.links()
        latest = {link.link_id: next(iter(store.runs(link.link_id, limit=1)), None) for link in links}
        manifests = self._library.list_local_manifests() if any(isinstance(link.target, DownloadTarget) for link in links) else []
        return links, latest, {("local", m.manifest_id): m.name for m in manifests}

    async def _load(self) -> None:
        try:
            while self._reload:
                self._reload = False
                self._links, self._latest, self._names = await asyncio.to_thread(self._read)
                for platform in PLATFORM_ORDER:
                    self._names.update({(platform, item.id): item.name for item in self._library.get_playlists(platform)})
        except Exception:
            self._list.controls = [empty_state(PIcons.WARNING, t("sync.load_error"),
                                               action_label=t("sync.refresh"), on_action=lambda _: self.refresh())]
            safe_update(self)
        else:
            self._loading = False
            self._render()
        finally:
            self._loading = False

    def _render(self) -> None:
        self._add.disabled = self._runner is None or self._busy
        self._operation.visible = self._busy
        if self._runner is None:
            controls = [empty_state(PIcons.LINK, t("sync.unavailable"))]
        elif self._links:
            controls = [self._card(link) for link in self._links]
        elif self._loading:
            controls = [app_text(t("sync.loading"), color=TEXT_MUTED)]
        else:
            controls = [empty_state(PIcons.LINK, t("sync.empty"), t("sync.empty_hint"))]
        self._list.controls = controls
        safe_update(self)

    def _playlist_label(self, ref: PlaylistRef) -> str:
        return t("sync.playlist_label", name=self._names.get((ref.platform, ref.playlist_id), ref.playlist_id),
                 platform=ref.platform)

    def _target_label(self, target: PlaylistRef | DownloadTarget) -> str:
        if isinstance(target, PlaylistRef):
            return self._playlist_label(target)
        return t("sync.local_label", name=self._names.get(("local", target.manifest_id), t("sync.local")),
                 format=target.audio_format.upper())

    def _card(self, link: SyncLink) -> ft.Container:
        run = self._latest.get(link.link_id)
        badges = [status_chip(t("sync.enabled" if link.enabled else "sync.paused"),
                              kind="accent" if link.enabled else "neutral")]
        if run:
            badges.append(status_chip(t(f"sync.status.{run.status.value}"), kind=_STATUS_KINDS[run.status.value]))
        disabled = self._busy or not link.enabled
        return ft.Container(
            bgcolor=BG_PANEL, border=ft.Border.all(1, BORDER_MUTED), border_radius=RADIUS_SHARP, padding=SPACE_4,
            content=ft.Column([
                self._actions(badges),
                app_text(self._playlist_label(link.source), size=FS_ROW, font_family=FONT_HEADLINE_BOLD),
                app_text(t("sync.to", target=self._target_label(link.target)), color=TEXT_MUTED),
                app_text(t(f"sync.schedule.{link.schedule}"), size=FS_META, color=TEXT_MUTED),
                app_text(t("sync.checked", date=_when(link.last_checked)), size=FS_META, color=TEXT_MUTED),
                self._actions([
                    self._button("sync.simulate", PIcons.MAGNIFYING_GLASS,
                                 lambda _: self._page_ref.run_task(self._run, link, True), disabled=disabled),
                    self._button("sync.run", PIcons.PLAY, lambda _: self._confirm_run(link), disabled=disabled),
                    self._button("sync.manage", None, lambda _: self._page_ref.run_task(self._details, link),
                                 disabled=self._busy),
                ]),
            ], spacing=SPACE_2, tight=True),
        )

    def open_new(self, summary=None) -> None:
        if self._runner is not None and not self._busy:
            self._page_ref.run_task(open_link_dialog, self._page_ref, self._runner, self._library,
                                    self.refresh, summary, self._picker)

    def _confirm(self, title_key, message, action_key, callback) -> None:
        def accept(_):
            close_dialog(self._page_ref, dlg)
            callback()

        dlg = app_dialog(t(title_key), app_text(message), [
            dialog_action(t("dialogs.common.cancel"), lambda _: close_dialog(self._page_ref, dlg), "muted"),
            dialog_action(t(action_key), accept),
        ], page=self._page_ref)
        show_dialog(self._page_ref, dlg)

    def _confirm_run(self, link: SyncLink) -> None:
        key = "sync.confirm_local" if isinstance(link.target, DownloadTarget) else "sync.confirm_remote"
        self._confirm("sync.run", t(key, target=self._target_label(link.target)), "sync.run",
                      lambda: self._page_ref.run_task(self._run, link, False))

    async def _run(self, link: SyncLink, dry_run: bool) -> None:
        if self._busy:
            return
        self._busy = True
        self._render()
        try:
            result = await self._runner.run_once(link.link_id, dry_run=dry_run)
        except Exception:
            notify(self._page_ref, t("sync.load_error"), error=True)
        else:
            self._show_result(result, dry_run)
        finally:
            self._busy = False
            if dry_run:
                self._render()
            else:
                self.refresh()

    def _counts(self, result: SyncResult) -> list[ft.Control]:
        return [app_text(f"{t(f'sync.item.{key}')} · {value}") for key, value in sorted(result.counts.items())]

    def _show_result(self, result: SyncResult, dry_run: bool) -> None:
        title = t("sync.simulate" if dry_run else "sync.run")
        controls = [app_text(t(f"sync.status.{result.status.value}"), font_family=FONT_HEADLINE_BOLD)]
        if dry_run:
            controls.append(app_text(t("sync.preview_hint"), color=TEXT_MUTED))
        if result.reason:
            controls.append(app_text(_reason(result.reason)))
        controls.extend(self._counts(result))
        if result.preview:
            controls.extend(app_text(t("sync.preview_item", title=item.track.name, state=t(f"sync.item.{item.state}")),
                                     color=TEXT_MUTED) for item in result.preview[:_ISSUES_PER_PAGE])
            if len(result.preview) > _ISSUES_PER_PAGE:
                controls.append(app_text(t("sync.more_items", count=len(result.preview) - _ISSUES_PER_PAGE), color=TEXT_MUTED))
        self._show_dialog(title, controls)

    def _show_dialog(self, title: str, controls: list[ft.Control]) -> ft.AlertDialog:
        dlg = app_dialog(title, ft.Column(controls, tight=True, spacing=SPACE_3), [
            dialog_action(t("dialogs.common.close"), lambda _: close_dialog(self._page_ref, dlg), "muted"),
        ], scrollable=True, page=self._page_ref)
        show_dialog(self._page_ref, dlg)
        return dlg

    async def _details(self, link: SyncLink, offset: int = 0, snapshot=None) -> None:
        store = self._runner.store

        def read():
            current = store.get(link.link_id)
            issues = [item for item in store.items(link.link_id) if item.state in _ISSUES]
            return current, issues, store.runs(link.link_id, limit=1)

        try:
            snapshot = snapshot or await asyncio.to_thread(read)
            link, issues, runs = snapshot
        except Exception:
            notify(self._page_ref, t("sync.load_error"), error=True)
            return
        offset = min(offset, (max(0, len(issues) - 1) // _ISSUES_PER_PAGE) * _ISSUES_PER_PAGE)
        controls = [app_text(self._playlist_label(link.source), size=FS_ROW, font_family=FONT_HEADLINE_BOLD),
                    app_text(t("sync.to", target=self._target_label(link.target))),
                    app_text(t("sync.checked", date=_when(link.last_checked)), color=TEXT_MUTED),
                    app_text(t("sync.succeeded", date=_when(link.last_success)), color=TEXT_MUTED)]
        if link.enabled:
            controls.append(app_text(t("sync.next", date=_when(link.next_due)) if link.next_due else t("sync.due"),
                                     color=TEXT_MUTED))
        if isinstance(link.target, DownloadTarget):
            controls.append(app_text(t("sync.target_dir", directory=link.target.directory), color=TEXT_MUTED))
        if runs:
            last_run = runs[0]
            if last_run.reason:
                controls.append(app_text(_reason(last_run.reason)))
            controls.extend(self._counts(last_run))

        schedule = schedule_picker(link.schedule)

        def save_schedule(_):
            close_dialog(self._page_ref, dlg)
            self._page_ref.run_task(self._mutate, store.set_schedule, link.link_id, schedule.value)

        controls.extend([schedule, self._button("sync.schedule.save", PIcons.CHECK, save_schedule)])

        def toggle(_):
            close_dialog(self._page_ref, dlg)
            self._page_ref.run_task(self._mutate, store.set_enabled, link.link_id, not link.enabled)

        def unlink(_):
            close_dialog(self._page_ref, dlg)
            self._confirm("sync.unlink", t("sync.unlink_confirm"), "sync.unlink",
                          lambda: self._page_ref.run_task(self._mutate, store.remove, link.link_id))

        def move(delta):
            close_dialog(self._page_ref, dlg)
            self._page_ref.run_task(self._details, link, offset + delta, snapshot)

        controls.append(self._actions([
            self._button("sync.pause" if link.enabled else "sync.resume", PIcons.PAUSE if link.enabled else PIcons.PLAY, toggle),
            self._button("sync.unlink", PIcons.TRASH, unlink),
        ]))
        controls.append(app_text(t("sync.issue_count", count=len(issues)), size=FS_ROW, font_family=FONT_HEADLINE_BOLD))
        for item in issues[offset:offset + _ISSUES_PER_PAGE]:
            row = [app_text(t("sync.track_label", title=item.track.name, artist=item.track.artist)),
                   app_text(t(f"sync.item.{item.state}"), color=TEXT_MUTED)]
            if item.reason:
                row.append(app_text(_reason(item.reason), color=TEXT_MUTED))
            if item.state == "review":
                def review(_, selected=item):
                    close_dialog(self._page_ref, dlg)
                    self._review_item(link, selected)

                row.append(self._button("sync.review", None, review))
            controls.append(ft.Column(row, spacing=SPACE_2, tight=True))
        if len(issues) > _ISSUES_PER_PAGE:
            controls.append(self._actions([
                self._button("sync.previous", None, lambda _: move(-_ISSUES_PER_PAGE), disabled=offset == 0),
                self._button("sync.next_page", None, lambda _: move(_ISSUES_PER_PAGE),
                             disabled=offset + _ISSUES_PER_PAGE >= len(issues)),
            ]))
        dlg = self._show_dialog(t("sync.manage"), controls)

    async def _mutate(self, fn, *args) -> bool:
        try:
            await asyncio.to_thread(fn, *args)
        except SyncBlocked as exc:
            notify(self._page_ref, _reason(exc.reason), error=True)
            return False
        except Exception:
            notify(self._page_ref, t("sync.save_error"), error=True)
            return False
        self._runner.schedule_changed.set()
        self.refresh()
        return True

    def _review_item(self, link, item):
        platform = link.target.platform if isinstance(link.target, PlaylistRef) else "YouTube Music"

        async def save(match_id):
            if await self._mutate(self._runner.store.review, link.link_id, item.key, match_id):
                close()
                await self._details(link)

        async def search(query):
            try:
                candidates = await self._state.search_candidates(platform, query)
            except Exception:
                return [], t("sync.load_error")
            return [candidate for candidate in candidates if candidate.platform == platform and opaque_id(candidate.id)]

        def select(candidate):
            track = candidate.track
            self._confirm("sync.review", t("sync.use_candidate", title=track.name, artist=track.artist),
                          "sync.select_candidate", lambda: self._page_ref.run_task(save, track.id))

        def close(_=None):
            panel.close()
            close_dialog(self._page_ref, dlg)

        panel = AlternativeSearchPanel(
            self._page_ref, item.track, reason=_reason(item.reason) if item.reason else "",
            search_fn=search, on_select=select, action_icon=PIcons.CHECK_CIRCLE,
            action_label=t("sync.select_candidate"),
            header_controls=[app_text(t("sync.review_hint"), color=TEXT_MUTED),
                             self._button("sync.skip", None, lambda _: self._page_ref.run_task(save, None))],
        )
        dlg = app_dialog(t("sync.review"), panel, [dialog_action(t("dialogs.common.close"), close, "muted")],
                         scrollable=True, page=self._page_ref)
        dlg.on_dismiss = lambda _: panel.close()
        show_dialog(self._page_ref, dlg)
