"""Actividad de la app, historial de reproducción y estadísticas de música."""

from __future__ import annotations

import asyncio
from datetime import datetime, time, timedelta, timezone

import flet as ft

from core.activity import change_parts
from core.i18n import t, tn
from core.listening import ExternalListen
from services import settings_store
from services.listening_import import PERSONAL_EXPORTS, personal_export_ref
from services.ui_hibernation import remember_scroll
from ui.components.surfaces import reserve_overlay
from ui.components.widgets import (
    _ghost_btn, _primary_btn, app_dialog, app_segmented_control, app_text, apply_paper_relief, close_dialog,
    dialog_action, empty_state, fmt_ms, notify, organize_dropdown, safe_update, show_dialog,
)
from ui.dialogs.listening_import import open_listening_import, source_label
from ui.theme import tokens as tk
from ui.theme.fonts import font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button

_PAGE_SIZE = 20
_RANK_SIZE = 5
_MODE_ICONS = {"activity": PIcons.LIST_BULLETS, "listening": PIcons.CLOCK_COUNTER_CLOCKWISE,
               "statistics": PIcons.CHART_BAR}
_OPERATION_ICONS = {"transfer": PIcons.ARROWS_LEFT_RIGHT, "download": PIcons.DOWNLOAD_SIMPLE,
                    "sync": PIcons.ARROWS_CLOCKWISE}
_STATES = frozenset({"pending", "running", "paused", "prepared", "submitted", "cancelled",
                     "review", "confirmed", "failed", "deferred", "permission", "error",
                     "complete", "done", "skipped", "retry", "sending", "uncertain", "present"})


def _text(value, *, size=tk.FS_BODY, muted=False, bold=False, **kwargs):
    return app_text(value, size=size, color=tk.TEXT_MUTED if muted else tk.TEXT_PRIMARY,
                    font_family=font_family_for(value, bold=bold), **kwargs)


def _duration(ms):
    if ms is None:
        return t("insights.unknown")
    if 0 < ms < 60_000:
        return t("insights.less_than_minute")
    hours, minutes = divmod(ms // 60_000, 60)
    return t("insights.duration", hours=hours, minutes=minutes)


def _date(stamp):
    return stamp.astimezone().strftime("%Y-%m-%d · %H:%M")


def _operation_state(value):
    return t(f"insights.state.{value}") if value in _STATES else t("insights.unknown")


class InsightsView(ft.Container):
    def __init__(self, page, state, *, mode, player_bar, on_listening, on_statistics, file_picker=None):
        super().__init__(expand=True, padding=tk.SPACE_4)
        if mode not in _MODE_ICONS:
            raise ValueError(f"Invalid insights mode: {mode}")
        self._page_ref = page
        self._state = state
        self._mode = mode
        self._offset = 0
        self._section = "library"
        self._activity_kind = "all"
        self._period = "all"
        self._source = "local"
        self._file_picker = file_picker
        self._revision = 0
        self._working = False
        refresh_btn = self._icon(PIcons.ARROWS_CLOCKWISE, t("library.btn.refresh"), self._reload)
        links = []
        if mode != "activity":
            target = "statistics" if mode == "listening" else "listening"
            go = on_statistics if mode == "listening" else on_listening

            async def navigate(_event):
                go()

            links.append(_ghost_btn(t(f"insights.title.{target}"), _MODE_ICONS[target], navigate,
                                    height=tk.MOBILE_TOUCH_TARGET))
        if mode == "statistics":
            self._statistics_selector = app_segmented_control(
                [(section, t(f"insights.section.{section}")) for section in ("library", "listening")],
                self._section, lambda e: self.select_statistics(e.control.value), height=tk.MOBILE_TOUCH_TARGET,
                text_size=tk.FS_SM, item_padding_h=tk.SPACE_2,
            )
            links.append(self._statistics_selector)
            self._period_control = organize_dropdown(
                [(period, t(f"insights.period.{period}")) for period in ("all", "7", "30")],
                self._period, t("insights.period.label"), visible=False, on_select=self._change_period,
            )
            links.append(self._period_control)
        elif mode == "activity":
            links.append(organize_dropdown(
                [("all", t("insights.operation.all"))] + [
                    (kind, t(f"insights.operation.{kind}")) for kind in _OPERATION_ICONS
                ], self._activity_kind, t("insights.operation.filter"), on_select=self._change_activity_kind,
            ))
        if mode == "listening" and file_picker is not None:
            links.append(_ghost_btn(t("insights.import.title"), PIcons.DOWNLOAD_SIMPLE, self._open_import,
                                    height=tk.MOBILE_TOUCH_TARGET))
        if mode != "activity":
            self._source_control = organize_dropdown([], "local", t("insights.source.label"), visible=False,
                                                     on_select=self._change_source)
            links.append(self._source_control)
        self._body = ft.ListView(expand=True, spacing=tk.SPACE_4)
        reserve_overlay(self._body, self._page_ref)
        remember_scroll(self._body)
        self.content = ft.Column([
            ft.Row([_text(t(f"insights.title.{mode}"), size=tk.FS_PAGE, bold=True, expand=True),
                    refresh_btn], spacing=tk.SPACE_2),
            ft.Row(links, wrap=True, spacing=tk.SPACE_2, run_spacing=tk.SPACE_2, visible=bool(links)),
            self._body,
        ], spacing=tk.SPACE_3, expand=True, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
        self._render_loading()

    @staticmethod
    def _icon(icon, label, callback, *, disabled=False):
        return app_icon_button(icon, tooltip=label, on_click=callback, disabled=disabled,
                               width=tk.MOBILE_TOUCH_TARGET, height=tk.MOBILE_TOUCH_TARGET)

    def _render(self, *controls):
        self._body.controls = list(controls)
        safe_update(self._body)

    def _render_loading(self):
        label = t("insights.loading")
        self._render(ft.ProgressBar(color=tk.ACCENT, semantics_label=label), _text(label, muted=True))

    async def _reload(self, _event):
        self._offset = 0
        self.refresh()

    def refresh(self):
        """Carga la vista visible a partir de datos locales en un worker."""
        if self._working or getattr(self._state, "insights", None) is None:
            return
        self._revision += 1
        self._page_ref.run_task(self._load, self._revision, self._offset, self._section,
                                self._activity_kind, self._period, self._source)

    def select_statistics(self, section):
        """Abre la proyección pedida desde otro módulo o desde el selector."""
        self._section = section
        self._statistics_selector.value = section
        self._period_control.visible = section == "listening"
        if section == "library":
            self._source_control.visible = False
        if self.visible:
            safe_update(self)
            self.refresh()

    async def _change_activity_kind(self, event):
        self._activity_kind = event.control.value
        self._offset = 0
        self.refresh()

    async def _change_period(self, event):
        self._period = event.control.value
        self.refresh()

    async def _change_source(self, event):
        self._source = event.control.value
        self._offset = 0
        self.refresh()

    def _update_sources(self, sources, source):
        self._source = source
        self._source_control.options = [ft.dropdown.Option(key=key, text=source_label(key))
                                        for key in ("local", *sources)]
        self._source_control.value = source
        self._source_control.visible = bool(sources)
        safe_update(self._source_control)

    def _read(self, offset, section, kind, period, source):
        insights = self._state.insights
        if self._mode == "activity":
            return insights.activity(kind=None if kind == "all" else kind, limit=_PAGE_SIZE + 1, offset=offset)
        if self._mode == "statistics" and section == "library":
            return insights.library()
        sources = insights.listening_import_sources(statistics=self._mode == "statistics")
        if source != "local" and source not in sources:
            source, offset = "local", 0
        query = {}
        if source != "local":
            account = personal_export_ref(source) if source in PERSONAL_EXPORTS else insights.account_ref(source)
            query["source"] = (source, account)
        if self._mode == "listening":
            return (sources, source, offset, settings_store.get_record_listening(),
                    insights.listening_page(limit=_PAGE_SIZE + 1, offset=offset, **query))
        start = None
        if period != "all":
            first_day = datetime.now().date() - timedelta(days=int(period) - 1)
            start = datetime.combine(first_day, time.min).astimezone()
        return sources, source, insights.listening(start=start, **query)

    async def _load(self, revision, offset, section, kind, period, source):
        if revision != self._revision:
            return
        self._render_loading()
        try:
            result = await asyncio.to_thread(self._read, offset, section, kind, period, source)
        except Exception:
            if revision == self._revision:
                self._render(empty_state(PIcons.WARNING, t("insights.load_error"),
                                         action_label=t("library.btn.refresh"), on_action=self._reload))
            return
        if revision != self._revision:
            return
        try:
            if self._mode == "activity":
                controls = self._history_controls(result, self._activity_row, offset)
            elif self._mode == "listening":
                sources, source, self._offset, recording, rows = result
                self._update_sources(sources, source)
                policy = (self._privacy(recording, bool(rows or self._offset)) if source == "local"
                          else self._import_privacy(source))
                controls = [policy, *self._history_controls(rows, self._listening_row, self._offset)]
            elif section == "library":
                controls = self._library_statistics(result)
            else:
                sources, source, data = result
                self._update_sources(sources, source)
                controls = self._listening_statistics(data, period, source)
        except Exception:
            # Un fallo de composición no debe dejar la vista en «cargando» indefinidamente.
            if revision == self._revision:
                self._render(empty_state(PIcons.WARNING, t("insights.load_error"),
                                         action_label=t("library.btn.refresh"), on_action=self._reload))
            return
        if revision == self._revision:
            self._render(*controls)

    def _history_controls(self, rows, make_row, offset):
        visible = rows[:_PAGE_SIZE]
        controls = [ft.Column([make_row(row) for row in visible], spacing=tk.SPACE_0)] if visible else [
            empty_state(_MODE_ICONS[self._mode], t(f"insights.empty.{self._mode}")),
        ]
        if offset or len(rows) > _PAGE_SIZE:

            async def previous(_event):
                self._offset = max(0, offset - _PAGE_SIZE)
                self.refresh()

            async def next_page(_event):
                self._offset = offset + _PAGE_SIZE
                self.refresh()

            controls.append(ft.Row([
                self._icon(PIcons.CARET_LEFT, t("insights.previous"), previous, disabled=offset == 0),
                _text(t("insights.page", page=offset // _PAGE_SIZE + 1), muted=True),
                self._icon(PIcons.CARET_RIGHT, t("insights.next"), next_page, disabled=len(rows) <= _PAGE_SIZE),
            ], alignment=ft.MainAxisAlignment.CENTER, spacing=tk.SPACE_2))
        return controls

    @staticmethod
    def _history_row(icon, title, subtitle, detail):
        return ft.Container(
            ft.Row([
                app_icon(icon, size=tk.FS_SEC, color=tk.TEXT_MUTED),
                ft.Column([_text(title, size=tk.FS_ROW, bold=True), _text(subtitle, size=tk.FS_SM, muted=True),
                           _text(detail, size=tk.FS_SM, muted=True, visible=bool(detail))],
                          expand=True, spacing=tk.SPACE_1),
            ], spacing=tk.SPACE_3, vertical_alignment=ft.CrossAxisAlignment.START),
            padding=ft.Padding.symmetric(horizontal=tk.SPACE_2, vertical=tk.SPACE_2),
            border=ft.Border.only(bottom=ft.BorderSide(1, tk.BORDER_ROW)),
        )

    @staticmethod
    def _sync_summary(row):
        """Mismos rótulos que la tarjeta del vínculo."""
        state = row.state
        if state == "review" and not row.counts.get("review") and row.counts.get("uncertain"):
            label = t("sync.status.unconfirmed")
        else:
            label = t(f"sync.status.{state}")
        parts = change_parts(row.counts)
        if not parts and state in ("complete", "review"):
            parts = [t("sync.change.none")]
        return label, " · ".join(parts)

    @classmethod
    def _activity_row(cls, row):
        kind = row.kind if row.kind in _OPERATION_ICONS else "other"
        title = t(f"insights.operation.{kind}")
        stamp = row.updated if row.updated is not None else row.started
        state_label, counts = cls._sync_summary(row) if kind == "sync" else (_operation_state(row.state), "")
        subtitle = " · ".join(part for part in (state_label, row.destination,
                                                  _date(datetime.fromtimestamp(stamp, timezone.utc))
                                                  if stamp is not None else "")
                              if part)
        if kind != "sync":
            counts = " · ".join(t("insights.operation.count", count=count, state=_operation_state(state))
                                for state, count in row.counts.items() if count)
        return cls._history_row(_OPERATION_ICONS.get(kind, PIcons.LIST), title, subtitle, counts)

    @classmethod
    def _listening_row(cls, event):
        title = event.title or t("dialogs.recovery.untitled_track")
        artist_album = " · ".join(filter(None, (event.artist, event.album)))
        if isinstance(event, ExternalListen):
            detail = " · ".join(filter(None, (_date(event.happened_at_utc),
                                              fmt_ms(event.played_ms) if event.played_ms is not None else "")))
        else:
            detail = " · ".join((_date(event.started_at_utc), fmt_ms(event.played_ms),
                                 t("insights.listen.counted" if event.counted else "insights.listen.short")))
        return cls._history_row(PIcons.MUSIC_NOTE, title, artist_album, detail)

    async def _open_import(self, _event):
        if self._working:
            return
        open_listening_import(self._page_ref, self._file_picker, self._state.insights.save_listening_import,
                              self._on_imported)

    def _on_imported(self, source, result):
        self._source, self._offset = source, 0
        notify(self._page_ref, t("insights.import.saved", added=result.added, unchanged=result.seen - result.added))
        self.refresh()

    def _import_privacy(self, source):
        async def confirm(_event):
            await self._confirm_delete(None, source=source)

        return ft.Row([_ghost_btn(t("insights.import.delete"), PIcons.TRASH, confirm,
                                  height=tk.MOBILE_TOUCH_TARGET)], wrap=True)

    def _privacy(self, recording, can_delete):
        toggle = _ghost_btn if recording else _primary_btn

        async def change_recording(_event):
            await self._mutate(self._state.insights.set_recording, not recording)

        action = toggle(t("insights.privacy.pause" if recording else "insights.privacy.enable"),
                        PIcons.PAUSE if recording else PIcons.PLAY, change_recording,
                        height=tk.MOBILE_TOUCH_TARGET)
        delete = _ghost_btn(t("insights.privacy.delete"), PIcons.TRASH, self._confirm_delete,
                            disabled=not can_delete, height=tk.MOBILE_TOUCH_TARGET)
        return ft.Container(ft.Column([
            _text(t("insights.privacy.on" if recording else "insights.privacy.off"), size=tk.FS_ROW, bold=True),
            _text(t("insights.privacy.description"), muted=True),
            ft.Row([action, delete], wrap=True, spacing=tk.SPACE_2, run_spacing=tk.SPACE_2),
        ], spacing=tk.SPACE_2), bgcolor=tk.BG_SURFACE, border_radius=tk.RADIUS_SHARP, padding=tk.SPACE_3)

    async def _confirm_delete(self, _event, *, source=None):
        async def cancel(_event):
            close_dialog(self._page_ref, dialog)

        async def delete(_event):
            close_dialog(self._page_ref, dialog)
            if source:
                await self._mutate(self._state.insights.delete_listening_import, source)
            else:
                await self._mutate(self._state.insights.delete_local_listens, all_history=True)

        label = t("insights.import.delete" if source else "insights.privacy.delete")
        if source == "statsfm":
            warning = t("insights.import.delete_statsfm_warning")
        elif source:
            warning = t("insights.import.delete_warning", source=source_label(source))
        else:
            warning = t("insights.privacy.delete_warning")
        dialog = app_dialog(label, _text(warning),
                            [dialog_action(t("dialogs.common.cancel"), cancel, "muted"),
                             dialog_action(t("insights.privacy.delete_confirm"), delete, "danger")],
                            icon=PIcons.TRASH, page=self._page_ref)
        show_dialog(self._page_ref, dialog)

    async def _mutate(self, operation, *args, **kwargs):
        if self._working:
            return
        self._working = True
        self._revision += 1
        self._render_loading()
        try:
            await asyncio.to_thread(operation, *args, **kwargs)
            self._offset = 0
        except Exception:
            notify(self._page_ref, t("insights.change_error"), kind="error")
        finally:
            self._working = False
            self.refresh()

    @staticmethod
    def _metrics(*values):
        cards = []
        for label, value in values:
            card = ft.Container(
                ft.Column([
                    app_text(str(value), size=tk.FS_SEC, font_family=mono_family()),
                    _text(t(f"insights.metric.{label}"), size=tk.FS_SM, muted=True),
                ], spacing=tk.SPACE_1),
                col={"xs": 12, "sm": 6, "md": 4},
                bgcolor=tk.BG_SURFACE,
                border_radius=tk.RADIUS_SHARP,
                padding=tk.SPACE_3,
            )
            apply_paper_relief(card, border_color=tk.BORDER_MUTED)
            cards.append(card)
        return ft.ResponsiveRow(cards, spacing=tk.SPACE_2, run_spacing=tk.SPACE_2)

    @staticmethod
    def _rankings(**groups):
        panels = []
        for name, counts in groups.items():
            ranked = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:_RANK_SIZE]
            if not ranked:
                continue
            rows = [_text(t(f"insights.rank.{name}"), size=tk.FS_ROW, bold=True)]
            for label, count in ranked:
                title = " · ".join(part for part in label if part) if isinstance(label, tuple) else label
                amount = tn("insights.rank.count_one", "insights.rank.count_other", count)
                rows.extend((ft.Row([_text(title, expand=True), _text(amount, muted=True)]),
                             ft.ProgressBar(value=count / ranked[0][1], bar_height=tk.SPACE_1,
                                            color=tk.ACCENT, bgcolor=tk.BG_LIST,
                                            semantics_label=title, semantics_value=amount)))
            panel = ft.Container(
                ft.Column(rows, spacing=tk.SPACE_2),
                col={"xs": 12, "md": 6},
                padding=tk.SPACE_3,
                bgcolor=tk.BG_PANEL,
                border_radius=tk.RADIUS_SHARP,
            )
            apply_paper_relief(panel, border_color=tk.BORDER_MUTED)
            panels.append(panel)
        return ft.ResponsiveRow(panels, spacing=tk.SPACE_2, run_spacing=tk.SPACE_2, visible=bool(panels))

    def _library_statistics(self, data):
        if not data.playlists and not data.files:
            return [empty_state(PIcons.BOOKS, t("insights.empty.library"), t("insights.empty.library_help"))]
        collections = sum(data.playlists.values())
        unknown = t("insights.unknown")
        return [self._metrics(("collections", collections),
                              ("recordings", data.recordings if data.materialized else unknown),
                              ("occurrences", data.occurrences if data.materialized else unknown),
                              ("files", data.files),
                              ("unresolved", data.unresolved if data.materialized else unknown),
                              ("duration", _duration(data.duration_ms if data.known_durations else None))),
                _text(t("insights.coverage", known=data.materialized, total=collections), muted=True),
                self._rankings(artists=data.artists, albums=data.albums, genres=data.genres)]

    def _listening_statistics(self, data, period, source_id):
        period_label = t(f"insights.period.{period}")
        source = _text(t("insights.local_source", period=period_label) if source_id == "local" else
                       t("insights.import.stats_source", source=source_label(source_id), period=period_label), muted=True)
        if not data.attempts:
            return [source, empty_state(PIcons.CLOCK_COUNTER_CLOCKWISE, t("insights.empty.listening_period"))]
        metrics = [("plays", data.plays), ("attempts" if source_id == "local" else "imported", data.attempts),
                   ("played", _duration(data.played_ms)), ("streak", data.longest_streak)]
        if source_id == "local":
            metrics.append(("partial", data.partial))
        return [source, self._metrics(*metrics),
                _text(t("insights.time_coverage", known=data.known_times, total=data.attempts), muted=True),
                self._rankings(artists=data.artists, albums=data.albums, genres=data.genres, days=data.days)]
