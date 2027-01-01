"""Administración de sincronizaciones persistentes desde la app."""
from __future__ import annotations

import asyncio
import time
from collections import Counter
from datetime import datetime

import flet as ft

from core.activity import change_parts, notice_text, sync_notices
from core.config import PLATFORM_ORDER
from core.i18n import t, tn
from core.jobs import opaque_id
from core.playlist_sync import DownloadTarget, PlaylistRef, SyncBlocked, SyncLink, SyncResult
from services.ui_hibernation import remember_scroll
from ui.components.surfaces import reserve_overlay
from ui.components.widgets import (
    _ghost_btn, _primary_btn, app_dialog, app_text, apply_paper_relief, close_dialog, dialog_action,
    empty_state, notify, safe_update, show_dialog, status_chip,
)
from ui.dialogs.recovery_panel import AlternativeSearchPanel
from ui.dialogs.sync_link import checkbox_row, open_link_dialog, schedule_picker
from ui.mobile import is_compact
from ui.shell.sidebar import platform_icon
from ui.theme.fonts import FONT_HEADLINE_BOLD, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT, ACCENT_DIM, BG_INSET, BG_PANEL, BG_SURFACE, BORDER_MUTED, FS_META, FS_PAGE, FS_ROW,
    FS_SM, MOBILE_TOUCH_TARGET, RADIUS_SHARP, SPACE_1, SPACE_2, SPACE_3, SPACE_4, TEXT_MUTED,
    TEXT_PRIMARY,
)


# Orden de los detalles: lo que pide una decisión va primero.
_SECTIONS = (("review", ("review",)), ("uncertain", ("uncertain",)), ("progress", ("sending", "retry", "pending")))
_ISSUES_PER_PAGE = 12
_EDITORIAL_MAX_W = 1040
# Simulación: lo que cambiaría o pide decisión primero; lo que ya estaba, al final.
_PREVIEW_ORDER = {"pending": 0, "retry": 0, "review": 1, "present": 3, "confirmed": 3}
_RAN = ("complete", "review")  # La comprobación llegó al final.


def _reason(code: str) -> str:
    key = f"sync.reason.{code}"
    label = t(key)
    return label if label != key else t("sync.reason.generic")


def _when(timestamp: float | None) -> str:
    return datetime.fromtimestamp(timestamp).strftime("%x %H:%M") if timestamp else t("sync.never")


def _when_short(timestamp: float) -> str:
    moment = datetime.fromtimestamp(timestamp)
    if moment.date() == datetime.now().date():
        return t("sync.today", time=moment.strftime("%H:%M"))
    return _when(timestamp)


def _status(status: str, reviews: int, counts: dict[str, int]) -> tuple[str, str]:
    """Rótulo y color del vínculo: un fallo pesa más que las decisiones pendientes."""
    if status in ("permission", "error"):
        return t(f"sync.status.{status}"), "err"
    if status == "deferred":
        return t("sync.status.deferred"), "warn"
    if reviews:
        return t("sync.status.review_count", count=reviews), "warn"
    if status == "review" and (counts.get("uncertain") or counts.get("sending")):
        return t("sync.status.unconfirmed"), "warn"
    return t("sync.status.complete"), "ok"


def _saved_names(links, saved) -> dict[tuple[str, str], str]:
    """Respaldo para listas que no están en Biblioteca: el nombre leído al sincronizar."""
    by_id = {link.link_id: link for link in links}
    names = {}
    for link_id, pair in saved.items():
        link = by_id.get(link_id)
        for ref, name in zip((link.source, link.target) if link else (), pair):
            if name:
                key = ("local", ref.manifest_id) if isinstance(ref, DownloadTarget) else (ref.platform, ref.playlist_id)
                names[key] = name
    return names


def _last_run_label(run: SyncResult) -> str:
    """Qué hizo la última ejecución: «Hoy 14:30 · 3 añadidas»."""
    if run.changes is None:  # Registro anterior a los cambios por ejecución.
        return t("sync.checked", date=_when_short(run.finished_at))
    parts = change_parts(run.changes)
    if run.status.value not in _RAN and run.reason:
        parts.append(_reason(run.reason))
    return " · ".join([_when_short(run.finished_at), *(parts or [t("sync.change.none")])])


def announce_runs(ui, results) -> None:
    """Tras una ejecución automática: actualiza lo visible y avisa solo si hay algo que contar."""
    panel = getattr(ui, "_panel_sync", None)
    if panel is not None and panel.visible:
        panel.refresh()
    badge = getattr(ui, "_refresh_rail_sync_badge", None)
    if callable(badge):
        badge()
    notices = sync_notices(results)
    if not notices:
        return

    def view(_=None):
        from ui.shell.nav_rail import SYNC_MODULE_IDX

        ui._select_module(SYNC_MODULE_IDX)
        if len(notices) == 1 and panel is not None:
            panel.open_details(notices[0]["link_id"])

    notify(ui.page, notice_text(notices), action=t("sync.notice.view"), on_action=view)


def _next_sync_label(link: SyncLink) -> str:
    if not link.enabled:
        return t("sync.next_paused")
    now = time.time()
    if link.schedule == "startup":
        if link.next_due and link.next_due > now:
            return t("sync.next_on_open_after", date=_when(link.next_due))
        return t("sync.next_on_open")
    if link.next_due and link.next_due > now:
        return t("sync.next_scheduled", date=_when(link.next_due))
    return t("sync.next_soon")


class SyncView(ft.Container):
    def __init__(self, page, state, *, library_state, on_activity, on_downloads):
        super().__init__(expand=True, padding=SPACE_4)
        self._page_ref = page
        self._state = state
        self._library = library_state
        self._runner = getattr(state, "playlist_sync", None)
        self._picker = ft.FilePicker()
        page.services.append(self._picker)
        self._compact_shell = is_compact(page)
        self._busy = False
        self._active_link_id: str | None = None
        self._active_dry_run = False
        self._progress_box: ft.Container | None = None
        self._progress_text: ft.Text | None = None
        self._progress_counter: ft.Text | None = None
        self._progress_bar: ft.ProgressBar | None = None
        self._loading = False
        self._reload = False
        self._names: dict[tuple[str, str], str] = {}
        self._links: list[SyncLink] = []
        self._latest: dict[str, SyncResult] = {}
        self._reviews: dict[str, int] = {}
        self._list = ft.ListView(expand=True, spacing=SPACE_3, scroll=ft.ScrollMode.ALWAYS)
        reserve_overlay(self._list, self._page_ref)
        remember_scroll(self._list)
        self._operation = ft.Container(
            visible=False,
            bgcolor=BG_INSET,
            border=ft.Border.all(1, ACCENT_DIM),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            content=ft.Column([
                app_text(t("sync.working"), size=FS_SM, color=TEXT_PRIMARY),
                ft.ProgressBar(value=None, color=ACCENT, bgcolor=BG_SURFACE, height=3),
            ], spacing=SPACE_1, tight=True),
        )
        self._add = _primary_btn(t("sync.new"), PIcons.LINK, lambda _: self.open_new(), height=MOBILE_TOUCH_TARGET)
        inner_col = ft.Column([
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
        self._body_wrap = ft.Container(
            inner_col,
            expand=True,
            width=self._editorial_width(),
        )
        self.content = ft.Column(
            [self._body_wrap],
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH if self._compact_shell else ft.CrossAxisAlignment.CENTER,
        )
        self.on_size_change = self._on_sync_resize
        self._render()

    def _editorial_width(self) -> float | None:
        if self._compact_shell:
            return None
        try:
            page_w = float(getattr(self._page_ref, "width", 0) or 0)
        except (TypeError, ValueError):
            page_w = 0.0
        if page_w <= 0:
            return float(_EDITORIAL_MAX_W)
        return min(float(_EDITORIAL_MAX_W), max(560.0, page_w - 280.0))

    def _on_sync_resize(self, e=None) -> None:
        if self._compact_shell:
            return
        w = getattr(e, "width", None) if e is not None else None
        if w is not None and float(w) > 0:
            target = min(float(_EDITORIAL_MAX_W), max(520.0, float(w) - SPACE_4 * 2))
        else:
            target = self._editorial_width()
        if target != self._body_wrap.width:
            self._body_wrap.width = target
            safe_update(self._body_wrap)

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
        names = _saved_names(links, store.names())
        names.update({("local", m.manifest_id): m.name for m in manifests})
        return links, latest, names, store.review_counts()

    async def _load(self) -> None:
        try:
            while self._reload:
                self._reload = False
                self._links, self._latest, self._names, self._reviews = await asyncio.to_thread(self._read)
                for platform in PLATFORM_ORDER:
                    self._names.update({(platform, item.id): item.name for item in self._library.get_playlists(platform)})
        except Exception:
            self._list.controls = [empty_state(PIcons.WARNING, t("sync.load_error"),
                                               action_label=t("sync.refresh"), on_action=lambda _: self.refresh())]
            safe_update(self)
        else:
            self._loading = False
            self._render()
            badge = getattr(self._state, "on_sync_reviews", None)
            if callable(badge):
                badge(sum(self._reviews.get(link.link_id, 0) for link in self._links if link.enabled))
        finally:
            self._loading = False

    def _render(self) -> None:
        self._add.disabled = self._runner is None or self._busy
        # Mostrar banner global solo si hay operación sin tarjeta activa visible.
        self._operation.visible = self._busy and not any(
            link.link_id == self._active_link_id for link in self._links
        )
        self._progress_box = None
        self._progress_text = None
        self._progress_counter = None
        self._progress_bar = None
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

    def _source_name(self, ref: PlaylistRef) -> str:
        return self._names.get((ref.platform, ref.playlist_id), ref.playlist_id)

    def _target_name(self, target: PlaylistRef | DownloadTarget) -> str:
        if isinstance(target, PlaylistRef):
            return self._names.get((target.platform, target.playlist_id), target.playlist_id)
        return self._names.get(("local", target.manifest_id), t("sync.local"))

    def _playlist_label(self, ref: PlaylistRef) -> str:
        return t("sync.playlist_label", name=self._source_name(ref), platform=ref.platform)

    def _target_label(self, target: PlaylistRef | DownloadTarget) -> str:
        if isinstance(target, PlaylistRef):
            return self._playlist_label(target)
        return t("sync.local_label", name=self._target_name(target), format=target.audio_format.upper())

    def _route_row(self, link: SyncLink) -> ft.Row:
        """Muestra la ruta visual [icono origen] Playlist -> [icono destino] Destino."""
        src_icon = ft.Container(
            content=app_icon(platform_icon(link.source.platform), size=18, color=TEXT_PRIMARY),
            tooltip=link.source.platform,
            alignment=ft.Alignment.CENTER,
        )
        src_name = app_text(
            self._source_name(link.source),
            size=FS_ROW,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        arrow = app_icon(PIcons.ARROW_RIGHT, size=16, color=ACCENT)
        if isinstance(link.target, PlaylistRef):
            dst_icon = ft.Container(
                content=app_icon(platform_icon(link.target.platform), size=18, color=TEXT_PRIMARY),
                tooltip=link.target.platform,
                alignment=ft.Alignment.CENTER,
            )
            dst_extra: list[ft.Control] = []
        else:
            dst_icon = ft.Container(
                content=app_icon(PIcons.FOLDER_OPEN, size=18, color=ACCENT),
                tooltip=t("sync.local"),
                alignment=ft.Alignment.CENTER,
            )
            dst_extra = [status_chip(link.target.audio_format.upper(), kind="neutral")]
        dst_name = app_text(
            self._target_name(link.target),
            size=FS_ROW,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        return ft.Row(
            controls=[
                ft.Row([src_icon, src_name], spacing=SPACE_1, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                arrow,
                ft.Row([dst_icon, dst_name, *dst_extra], spacing=SPACE_1, tight=True, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ],
            spacing=SPACE_2,
            run_spacing=SPACE_1,
            wrap=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _card(self, link: SyncLink) -> ft.Container:
        run = self._latest.get(link.link_id)
        reviews = self._reviews.get(link.link_id, 0)
        is_running = self._busy and self._active_link_id == link.link_id
        badges = [status_chip(t("sync.enabled" if link.enabled else "sync.paused"),
                              kind="accent" if link.enabled else "neutral")]
        if is_running:
            badges.append(status_chip(
                t("sync.simulating_badge" if self._active_dry_run else "sync.running_badge"),
                kind="accent",
            ))
        elif run:
            label, kind = _status(run.status.value, reviews, run.counts)
            badges.append(status_chip(label, kind=kind))
        if isinstance(link.target, DownloadTarget) and getattr(link, "mirror_deletions", False):
            badges.append(status_chip(t("sync.mirror_badge"), kind="neutral"))

        schedule_pill = ft.Row(
            [
                app_icon(PIcons.CLOCK, size=13, color=TEXT_MUTED),
                app_text(t(f"sync.schedule.{link.schedule}"), size=FS_META, color=TEXT_MUTED),
            ],
            spacing=SPACE_1,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        if self._compact_shell:
            top_row: ft.Control = ft.Column(
                [
                    ft.Row(badges, wrap=True, spacing=SPACE_2, run_spacing=SPACE_1),
                    schedule_pill,
                ],
                spacing=SPACE_1,
                tight=True,
            )
        else:
            top_row = ft.Row(
                [
                    ft.Row(badges, wrap=True, spacing=SPACE_2, run_spacing=SPACE_1, expand=True),
                    schedule_pill,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )

        meta_line = app_text(
            f"{_last_run_label(run) if run else t('sync.checked', date=_when(link.last_checked))}"
            f" · {_next_sync_label(link)}",
            size=FS_META,
            color=TEXT_MUTED,
        )

        card_controls: list[ft.Control] = [
            top_row,
            self._route_row(link),
            meta_line,
        ]

        if is_running:
            self._progress_text = app_text(t("sync.phase.validating"), size=FS_SM, color=TEXT_PRIMARY, expand=True)
            self._progress_counter = app_text("…", size=FS_META, color=ACCENT, font_family=mono_family("regular"))
            self._progress_bar = ft.ProgressBar(value=None, color=ACCENT, bgcolor=BG_SURFACE, height=4)
            self._progress_box = ft.Container(
                bgcolor=BG_INSET,
                border=ft.Border.all(1, ACCENT_DIM),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
                content=ft.Column(
                    [
                        ft.Row(
                            [self._progress_text, self._progress_counter],
                            spacing=SPACE_2,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                        self._progress_bar,
                    ],
                    spacing=SPACE_2,
                    tight=True,
                ),
            )
            card_controls.append(self._progress_box)

        disabled = self._busy or not link.enabled
        sim_btn = self._button(
            "sync.simulating_badge" if (is_running and self._active_dry_run) else "sync.simulate",
            PIcons.MAGNIFYING_GLASS,
            lambda _: self._page_ref.run_task(self._run, link, True),
            disabled=disabled,
        )
        # Un solo botón primario: con decisiones pendientes, el de revisar.
        run_btn = (_ghost_btn if reviews and not is_running else _primary_btn)(
            t("sync.running_badge" if (is_running and not self._active_dry_run) else "sync.run"),
            PIcons.PLAY,
            lambda _: self._confirm_run(link),
            height=MOBILE_TOUCH_TARGET,
            disabled=disabled,
        )
        manage_btn = self._button(
            "sync.manage",
            PIcons.SLIDERS_HORIZONTAL,
            lambda _: self._page_ref.run_task(self._details, link),
            disabled=self._busy,
        )
        review_btns = []
        if reviews and not is_running:
            review_btns.append(_primary_btn(
                tn("sync.review_button_one", "sync.review_button_other", reviews), PIcons.MAGNIFYING_GLASS,
                lambda _: self._page_ref.run_task(self._details, link, 0, None, True),
                height=MOBILE_TOUCH_TARGET, disabled=self._busy,
            ))
        if self._compact_shell:
            actions_row = self._actions([*review_btns, sim_btn, run_btn, manage_btn])
        else:
            actions_row = ft.Row(
                [*review_btns, sim_btn, run_btn, ft.Container(expand=True), manage_btn],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        card_controls.append(actions_row)

        card = ft.Container(
            bgcolor=BG_PANEL,
            border_radius=RADIUS_SHARP,
            padding=SPACE_4,
            content=ft.Column(card_controls, spacing=SPACE_2, tight=True),
        )
        apply_paper_relief(card, border_color=ACCENT_DIM if is_running else BORDER_MUTED)
        return card

    def _on_sync_progress(self, payload: dict) -> None:
        if not self._busy or payload.get("link_id") != self._active_link_id:
            return
        if self._progress_box is None or self._progress_text is None or self._progress_bar is None:
            return
        phase = str(payload.get("phase") or "")
        done = int(payload.get("done") or 0)
        total = int(payload.get("total") or 0)
        track = str(payload.get("track") or "")
        if phase == "validating":
            msg = t("sync.phase.validating")
            ratio = None
            counter = "…"
        elif phase == "reading_source":
            msg = t("sync.phase.reading_source")
            ratio = None
            counter = "…"
        elif phase == "diffing":
            msg = t("sync.phase.diffing", total=total)
            ratio = None
            counter = str(total) if total else "…"
        elif phase == "resolving":
            msg = t("sync.phase.resolving", done=done, total=total, track=track)
            ratio = (done / total) if total > 0 else None
            counter = f"{done}/{total}" if total > 0 else "…"
        elif phase == "writing":
            msg = t("sync.phase.writing", done=done, total=total)
            ratio = (done / total) if total > 0 else None
            counter = f"{done}/{total}" if total > 0 else "…"
        elif phase == "downloading":
            msg = t("sync.phase.downloading", done=done, total=total, track=track)
            ratio = (done / total) if total > 0 else None
            counter = f"{done}/{total}" if total > 0 else "…"
        elif phase == "pruning":
            msg = t("sync.phase.pruning")
            ratio = None
            counter = "…"
        else:
            msg = t("sync.working")
            ratio = None
            counter = "…"
        self._progress_text.value = msg
        if self._progress_counter is not None:
            self._progress_counter.value = counter
        self._progress_bar.value = ratio
        safe_update(self._progress_box)

    def open_new(self, summary=None) -> None:
        if self._runner is not None and not self._busy:
            self._page_ref.run_task(open_link_dialog, self._page_ref, self._runner, self._library,
                                    self.refresh, summary, self._picker, self.start)

    def start(self, link: SyncLink) -> None:
        self._page_ref.run_task(self._run, link, False)

    def _confirm(self, title_key, message, action_key, callback, *,
                 cancel_key="dialogs.common.cancel", on_cancel=None) -> None:
        def accept(_):
            close_dialog(self._page_ref, dlg)
            callback()

        def cancel(_):
            close_dialog(self._page_ref, dlg)
            if on_cancel:
                on_cancel()

        dlg = app_dialog(t(title_key), app_text(message), [
            dialog_action(t(cancel_key), cancel, "muted"),
            dialog_action(t(action_key), accept),
        ], page=self._page_ref)
        show_dialog(self._page_ref, dlg)

    def _confirm_run(self, link: SyncLink) -> None:
        if self._busy:
            return
        key = "sync.confirm_local" if isinstance(link.target, DownloadTarget) else "sync.confirm_remote"

        def _start() -> None:
            if self._busy:
                return
            self._page_ref.run_task(self._run, link, False)

        self._confirm("sync.run", t(key, target=self._target_label(link.target)), "sync.run", _start)

    async def _run(self, link: SyncLink, dry_run: bool) -> None:
        if self._busy:
            return
        self._busy = True
        self._active_link_id = link.link_id
        self._active_dry_run = bool(dry_run)
        self._render()
        has_hook = hasattr(self._runner, "progress_callback")
        prev_cb = getattr(self._runner, "progress_callback", None) if has_hook else None

        def _run_progress(payload: dict) -> None:
            self._on_sync_progress(payload)

        if has_hook:
            self._runner.progress_callback = _run_progress
        try:
            result = await self._runner.run_once(link.link_id, dry_run=dry_run)
        except Exception:
            notify(self._page_ref, t("sync.run_error"), kind="error")
        else:
            self._show_result(result, dry_run, link)
        finally:
            if has_hook and getattr(self._runner, "progress_callback", None) is _run_progress:
                self._runner.progress_callback = prev_cb
            self._busy = False
            self._active_link_id = None
            self._active_dry_run = False
            if dry_run:
                self._render()
            else:
                self.refresh()

    def _show_result(self, result: SyncResult, dry_run: bool, link: SyncLink | None = None) -> None:
        if dry_run:
            self._show_preview(result)
            return
        changes, counts = result.changes or {}, result.counts
        lines = (
            ("added", changes.get("added", 0)),
            ("present", changes.get("present", 0)),
            ("review", result.reviews),
            ("unconfirmed", counts.get("uncertain", 0) + counts.get("sending", 0)),
            ("pending", counts.get("pending", 0) + counts.get("retry", 0)),
        )
        ran = result.status.value in _RAN
        if ran and not result.reason and not any(value for _, value in lines):
            notify(self._page_ref, t("sync.result.up_to_date"), kind="success")
            return
        controls = []
        if not ran:  # Al terminar bien, las líneas ya dicen todo.
            controls.append(app_text(_status(result.status.value, 0, counts)[0], font_family=FONT_HEADLINE_BOLD))
        if result.reason:
            controls.append(app_text(_reason(result.reason)))
        controls.extend(app_text(f"{t(f'sync.result.{key}')} · {value}") for key, value in lines if value)
        review = None
        if result.reviews and link is not None:
            review = lambda: self._page_ref.run_task(self._details, link, 0, None, True)
        self._show_dialog(t("sync.result.title"), controls, primary=("sync.review_now", review) if review else None)

    def _show_preview(self, result: SyncResult) -> None:
        counts = result.counts
        controls = [app_text(t("sync.preview_hint"), color=TEXT_MUTED)]
        if result.status.value not in _RAN:
            controls.append(app_text(_status(result.status.value, 0, counts)[0], font_family=FONT_HEADLINE_BOLD))
        if result.reason:
            controls.append(app_text(_reason(result.reason)))
        else:
            added = counts.get("pending", 0) + counts.get("retry", 0)
            controls.append(app_text(tn("sync.preview_add_one", "sync.preview_add_other", added)
                                     if added else t("sync.preview_add_none")))
            for key, value in (("review", counts.get("review", 0)),
                               ("unconfirmed", counts.get("uncertain", 0) + counts.get("sending", 0)),
                               ("present", counts.get("present", 0))):
                if value:
                    controls.append(app_text(f"{t(f'sync.result.{key}')} · {value}"))
            if counts.get("baseline"):
                controls.append(app_text(t("sync.baseline_count", count=counts["baseline"]), color=TEXT_MUTED))
        preview = sorted(result.preview, key=lambda item: _PREVIEW_ORDER.get(item.state, 2))
        controls.extend(app_text(t(
            "sync.preview_item", title=item.track.name,
            state=t("sync.preview_would_add" if item.state in ("pending", "retry") else f"sync.item.{item.state}"),
        ), color=TEXT_MUTED) for item in preview[:_ISSUES_PER_PAGE])
        if len(result.preview) > _ISSUES_PER_PAGE:
            controls.append(app_text(t("sync.more_items", count=len(result.preview) - _ISSUES_PER_PAGE), color=TEXT_MUTED))
        self._show_dialog(t("sync.preview_title"), controls)

    def _show_dialog(self, title: str, controls: list[ft.Control], *, primary=None) -> ft.AlertDialog:
        actions = [dialog_action(t("dialogs.common.close"), lambda _: close_dialog(self._page_ref, dlg), "muted")]
        if primary:
            key, callback = primary

            def accept(_):
                close_dialog(self._page_ref, dlg)
                callback()

            actions.append(dialog_action(t(key), accept))
        dlg = app_dialog(title, ft.Column(controls, tight=True, spacing=SPACE_3), actions,
                         scrollable=True, page=self._page_ref)
        show_dialog(self._page_ref, dlg)
        return dlg

    def open_details(self, link_id: str) -> None:
        if self._runner is not None:
            self._page_ref.run_task(self._open_details, link_id)

    async def _open_details(self, link_id: str) -> None:
        try:
            link = await asyncio.to_thread(self._runner.store.get, link_id)
        except Exception:
            notify(self._page_ref, t("sync.load_error"), kind="error")
            return
        await self._details(link)

    async def _details(self, link: SyncLink, offset: int = 0, snapshot=None, only_review: bool = False) -> None:
        store = self._runner.store

        def read():
            current = store.get(link.link_id)
            items = store.items(link.link_id)
            issues = [(name, item) for name, states in _SECTIONS for item in items if item.state in states]
            self._names = {**_saved_names([current], store.names()), **self._names}
            return current, issues, store.runs(link.link_id, limit=1), Counter(item.state for item in items)

        try:
            snapshot = snapshot or await asyncio.to_thread(read)
            link, issues, runs, totals = snapshot
        except Exception:
            notify(self._page_ref, t("sync.load_error"), kind="error")
            return
        if only_review:
            issues = [entry for entry in issues if entry[0] == "review"]
        sizes = Counter(name for name, _ in issues)
        offset = min(offset, (max(0, len(issues) - 1) // _ISSUES_PER_PAGE) * _ISSUES_PER_PAGE)
        controls = [app_text(self._playlist_label(link.source), size=FS_ROW, font_family=FONT_HEADLINE_BOLD),
                    app_text(t("sync.to", target=self._target_label(link.target)))]

        def toggle(_):
            close_dialog(self._page_ref, dlg)
            self._page_ref.run_task(self._mutate, store.set_enabled, link.link_id, not link.enabled)

        def unlink(_):
            close_dialog(self._page_ref, dlg)
            self._confirm("sync.unlink", t("sync.unlink_confirm"), "sync.unlink",
                          lambda: self._page_ref.run_task(self._mutate, store.remove, link.link_id))

        def move(delta):
            close_dialog(self._page_ref, dlg)
            self._page_ref.run_task(self._details, link, offset + delta, snapshot, only_review)

        def add_missing(_):
            close_dialog(self._page_ref, dlg)
            self._confirm("sync.add_missing", t("sync.add_missing_confirm"), "sync.add_missing",
                          lambda: self._page_ref.run_task(self._add_missing, link))

        def recheck(_):
            close_dialog(self._page_ref, dlg)
            self._page_ref.run_task(self._run, link, False)

        section = None
        for name, item in issues[offset:offset + _ISSUES_PER_PAGE]:
            if name != section:
                section = name
                controls.append(app_text(t(f"sync.section.{name}", count=sizes[name]), size=FS_ROW,
                                         font_family=FONT_HEADLINE_BOLD))
                controls.append(app_text(t(f"sync.section.{name}_hint"), size=FS_META, color=TEXT_MUTED))
                if name == "uncertain":
                    controls.append(self._actions([
                        self._button("sync.recheck", PIcons.ARROWS_CLOCKWISE, recheck,
                                     disabled=self._busy or not link.enabled),
                    ]))
            row = [app_text(t("sync.track_label", title=item.track.name, artist=item.track.artist))]
            if name == "progress":
                row.append(app_text(t(f"sync.item.{item.state}"), color=TEXT_MUTED))
            if name == "review":
                row.append(app_text(_reason(item.reason) if item.reason else t("sync.review_no_reason"),
                                    color=TEXT_MUTED))

                def review(_, selected=item):
                    close_dialog(self._page_ref, dlg)
                    self._review_item(link, selected)

                row.append(self._button("sync.review", None, review))
            elif name == "progress" and item.reason:
                row.append(app_text(_reason(item.reason), color=TEXT_MUTED))
            controls.append(ft.Column(row, spacing=SPACE_2, tight=True))
        if only_review and not issues:
            controls.append(app_text(t("sync.review_none"), color=TEXT_MUTED))
        if len(issues) > _ISSUES_PER_PAGE:
            controls.append(self._actions([
                self._button("sync.previous", None, lambda _: move(-_ISSUES_PER_PAGE), disabled=offset == 0),
                self._button("sync.next_page", None, lambda _: move(_ISSUES_PER_PAGE),
                             disabled=offset + _ISSUES_PER_PAGE >= len(issues)),
            ]))
        # Desde la tarjeta se abre solo la lista que espera decisión.
        if not only_review:
            controls.append(app_text(t("sync.totals"), size=FS_ROW, font_family=FONT_HEADLINE_BOLD))
            controls.extend(app_text(f"{t(key)} · {totals[state]}") for state, key in (
                ("confirmed", "sync.result.added"), ("present", "sync.result.present"),
                ("skipped", "sync.item.skipped"), ("absent", "sync.item.absent"),
            ) if totals[state])
            if totals["baseline"]:
                controls.append(app_text(t("sync.baseline_count", count=totals["baseline"]), color=TEXT_MUTED))
                if isinstance(link.target, PlaylistRef):
                    controls.append(self._actions([
                        self._button("sync.add_missing", PIcons.PLAY, add_missing, disabled=not link.enabled),
                    ]))
            controls.append(app_text(t("sync.checked", date=_when(link.last_checked)), color=TEXT_MUTED))
            if link.last_success:
                controls.append(app_text(t("sync.succeeded", date=_when(link.last_success)), color=TEXT_MUTED))
            if link.enabled:
                controls.append(app_text(t("sync.next", date=_when(link.next_due)) if link.next_due else t("sync.due"),
                                         color=TEXT_MUTED))
            if isinstance(link.target, DownloadTarget):
                controls.append(app_text(t("sync.target_dir", directory=link.target.directory), color=TEXT_MUTED))

                def toggle_mirror(e):
                    self._page_ref.run_task(
                        self._mutate, store.set_mirror_deletions, link.link_id, bool(getattr(e.control, "value", False))
                    )

                controls.append(checkbox_row(
                    self._page_ref,
                    ft.Checkbox(value=bool(getattr(link, "mirror_deletions", False)), on_change=toggle_mirror),
                    t("sync.mirror_local"),
                ))
                controls.append(app_text(t("sync.mirror_local_hint"), size=FS_META, color=TEXT_MUTED))
            if runs and runs[0].reason:
                controls.append(app_text(_reason(runs[0].reason)))

            schedule = schedule_picker(link.schedule)

            def save_schedule(_):
                close_dialog(self._page_ref, dlg)
                self._page_ref.run_task(self._mutate, store.set_schedule, link.link_id, schedule.value)

            controls.extend([schedule, self._button("sync.schedule.save", PIcons.CHECK, save_schedule)])

            controls.append(self._actions([
                self._button("sync.pause" if link.enabled else "sync.resume", PIcons.PAUSE if link.enabled else PIcons.PLAY, toggle),
                self._button("sync.unlink", PIcons.TRASH, unlink),
            ]))
        dlg = self._show_dialog(t("sync.status.review" if only_review else "sync.manage"), controls)

    async def _add_missing(self, link: SyncLink) -> None:
        # El planificador se despierta al terminar para que no compita con esta ejecución.
        if await self._mutate(self._runner.store.include_baseline, link.link_id, wake=False):
            await self._run(link, False)
            self._runner.schedule_changed.set()

    async def _mutate(self, fn, *args, wake: bool = True) -> bool:
        try:
            await asyncio.to_thread(fn, *args)
        except SyncBlocked as exc:
            notify(self._page_ref, _reason(exc.reason), kind="error")
            return False
        except Exception:
            notify(self._page_ref, t("sync.save_error"), kind="error")
            return False
        if wake:
            self._runner.schedule_changed.set()
        self.refresh()
        return True

    def _review_item(self, link, item):
        platform = link.target.platform if isinstance(link.target, PlaylistRef) else "YouTube Music"

        async def save(match_id):
            if not await self._mutate(self._runner.store.review, link.link_id, item.key, match_id):
                return
            close()
            if not match_id or not link.enabled:
                await self._details(link)
                return
            self._confirm("sync.review", t("sync.apply_prompt"), "sync.apply_now",
                          lambda: self._page_ref.run_task(self._run, link, False),
                          cancel_key="sync.apply_later",
                          on_cancel=lambda: self._page_ref.run_task(self._details, link))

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
