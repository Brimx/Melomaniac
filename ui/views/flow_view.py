"""Vista editorial de Flow y entradas a las fuentes de escucha."""
from __future__ import annotations

import asyncio
import logging

import flet as ft

from core.flow import FLOW_MIXES, FLOW_SHELF_SIZE, FlowRecommendation, discovery_new_percent
from core.i18n import t, tn
from core.music_identity import recording_ref
from core.models import TransferState
from engine.flow import artist_key
from services import settings_store
from services.ui_hibernation import remember_scroll
from ui.mobile import is_compact
from ui.components.surfaces import reserve_overlay
from ui.components.context_menu import ContextMenuAction, build_context_menu_button
from ui.components.skeletons import (
    FlowSkeletonCard,
    start_skeleton_pulse_tasks,
    stop_skeleton_pulse_tasks,
)
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import (
    _ghost_btn, _primary_btn, app_text, apply_paper_relief, empty_state, notify, safe_update,
)
from ui.theme import tokens as T
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_HEADLINE_MEDIUM, font_family_for, headline_family_for, mono_family
from ui.theme.icons import PIcons, app_icon_button

_LOGGER = logging.getLogger(__name__)
_EDITORIAL_MAX_W = 1040
_MIX_DESKTOP_MAX_W = 620
_SOURCE_LABELS = {
    "local": "flow.source.local",
    "favorite": "home.section.favorites",
    "seed": "flow.source.seed",
    "playlist": "flow.source.playlist",
}
_REASON_LABELS = {
    "album": "flow.reason.album",
    "artist": "flow.reason.artist",
    "style": "flow.reason.style",
    "acoustic": "flow.reason.acoustic",
    "related": "flow.reason.related",
}


def _text(value: str, size: int = T.FS_BODY, *, muted: bool = False, lines: int | None = None) -> ft.Text:
    family = headline_family_for(value, "bold") if size == T.FS_DISPLAY else font_family_for(value)
    return app_text(
        value, size, T.TEXT_MUTED if muted else T.TEXT_PRIMARY,
        font_family=family, max_lines=lines,
        overflow=ft.TextOverflow.ELLIPSIS if lines else None,
    )


def _actions(*controls: ft.Control) -> ft.Row:
    return ft.Row(list(controls), wrap=True, spacing=T.SPACE_2, run_spacing=T.SPACE_2)


def _cover(url: str, box: int, *, selected: bool = False) -> ft.Container:
    return ft.Container(
        _thumb_content_for(url, box=box, icon_size=box // 4),
        width=box, height=box, bgcolor=T.BG_SURFACE,
        border=ft.Border.all(T.FOCUS_RING_WIDTH if selected else 1, T.ACCENT if selected else T.BORDER_MUTED),
        border_radius=T.RADIUS_SHARP, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
    )


def _source_name(source: str) -> str:
    return t(_SOURCE_LABELS[source]) if source in _SOURCE_LABELS else source


def _reason(item: FlowRecommendation) -> str:
    reason = item.reason
    key = _REASON_LABELS.get(reason.code, "flow.reason.affinity")
    return t(key, song=reason.reference.name)


class FlowView(ft.Container):
    def __init__(self, page, state, *, player_bar, on_artist, on_album, on_listening, on_statistics, on_add=None, file_picker=None, on_identity_changed=None):
        super().__init__(expand=True)
        self._page_ref = page
        self._state = state
        self._player = player_bar
        self._on_add = on_add
        self._on_artist = on_artist
        self._on_album = on_album
        self._on_listening = on_listening
        self._on_statistics = on_statistics
        self._file_picker = file_picker
        self._on_identity_changed = on_identity_changed
        self._result = None
        self._stations = {}
        self._catalog = None
        self._base_catalog = None
        self._expanded: dict[tuple, tuple] = {}
        self._artist_images: dict[str, str] = {}
        self._radio_turn = 0
        self._mix = settings_store.get_flow_mix()
        self._rendered_mix = self._mix
        self._drag_x = 0.0
        self._drag_start_x: float | None = None
        self._selected = 0
        self._busy = False
        self._pending_refresh = False
        # Lista en pantalla que la recarga debe conservar; _fresh pide una nueva.
        self._held: tuple = ()
        self._fresh = False
        self._undo = []
        self._before_undo: list[tuple] = []
        self._status = ft.Container()
        self._feedback = ft.Container(visible=False)
        self._skeleton_card: FlowSkeletonCard | None = None
        self._skeleton_tasks: list[asyncio.Task] = []
        self._previous = app_icon_button(
            PIcons.CARET_LEFT, lambda _: self._select(self._selected - 1),
            tooltip=t("flow.previous"), width=T.MOBILE_TOUCH_TARGET, height=T.MOBILE_TOUCH_TARGET,
            bgcolor=T.BG_SURFACE, hover_bgcolor=T.BG_HOVER,
        )
        self._next = app_icon_button(
            PIcons.CARET_RIGHT, lambda _: self._select(self._selected + 1),
            tooltip=t("flow.next"), width=T.MOBILE_TOUCH_TARGET, height=T.MOBILE_TOUCH_TARGET,
            bgcolor=T.BG_SURFACE, hover_bgcolor=T.BG_HOVER,
        )
        self._count = app_text("", T.FS_SM, T.TEXT_MUTED, font_family=mono_family("regular"))
        self._alternatives = ft.Row(
            spacing=T.SPACE_2,
            scroll=ft.ScrollMode.AUTO,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._alternatives_host = ft.Container(
            self._alternatives,
            alignment=ft.Alignment.CENTER,
        )
        self._switcher = ft.AnimatedSwitcher(
            ft.Container(), duration=T.MOTION_ENTER_MS, reverse_duration=T.MOTION_EXIT_MS,
            switch_in_curve=ft.AnimationCurve.EASE_IN_OUT,
            switch_out_curve=ft.AnimationCurve.EASE_IN_OUT,
        )
        compact_shell = is_compact(page)
        self._card_gesture = ft.GestureDetector(
            content=self._switcher,
            on_horizontal_drag_start=self._swipe_start,
            on_horizontal_drag_update=self._swipe_update,
            on_horizontal_drag_end=self._swipe_end,
            on_horizontal_drag_cancel=self._swipe_cancel,
            drag_interval=16,
        )
        pager_controls = [self._count] if compact_shell else [self._previous, self._count, self._next]
        self._pager = ft.Row(pager_controls, spacing=T.SPACE_1,
                             alignment=ft.MainAxisAlignment.CENTER, visible=False)
        self._feature = ft.Column([
            self._card_gesture,
            *([] if compact_shell else [self._pager]),
            self._alternatives_host,
        ], spacing=T.SPACE_3, visible=False)
        self._compact_shell = compact_shell
        self._customize_btn = _ghost_btn(
            t("flow.profile.customize"),
            PIcons.SLIDERS_HORIZONTAL,
            lambda _: self.open_profile_dialog(),
            height=T.ACTION_BTN_H,
        )
        self._supplement = ft.Column([], spacing=T.SPACE_5)
        body_controls = [
            ft.Row([
                app_text(t("flow.for_you" if compact_shell else "flow.title"),
                         T.FS_SEC if compact_shell else T.FS_PAGE,
                         font_family=FONT_HEADLINE_BOLD, expand=True, max_lines=1,
                         overflow=ft.TextOverflow.ELLIPSIS),
                *([self._pager] if compact_shell else []),
                self._customize_btn,
                app_icon_button(PIcons.ARROWS_CLOCKWISE, self._rotate_radio,
                                tooltip=t("library.btn.refresh"), width=T.MOBILE_TOUCH_TARGET,
                                height=T.MOBILE_TOUCH_TARGET),
            ], spacing=T.SPACE_1, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            self._mix_control(),
            app_text(t("flow.for_you"), T.FS_SEC, font_family=FONT_HEADLINE_MEDIUM, visible=not compact_shell),
            self._status, self._feature, self._feedback, self._supplement,
        ]
        self._body_col = ft.Column(body_controls, spacing=T.SPACE_4, tight=True)
        self._body_wrap = ft.Container(
            self._body_col,
            width=self._editorial_width(),
        )
        from ui.mobile.shell import notify_mobile_scroll

        self.content = ft.Column(
            [self._body_wrap],
            expand=True,
            scroll=ft.ScrollMode.AUTO,
            on_scroll=lambda e: notify_mobile_scroll(self._page_ref, e),
            scroll_interval=120,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH if compact_shell else ft.CrossAxisAlignment.CENTER,
        )
        reserve_overlay(self.content, page)
        remember_scroll(self.content)
        self.padding = T.SPACE_4
        self.on_size_change = self._on_flow_resize

    def _editorial_width(self) -> float | None:
        if self._compact_shell:
            return None
        try:
            page_w = float(getattr(self._page_ref, "width", 0) or 0)
        except (TypeError, ValueError):
            page_w = 0.0
        if page_w <= 0:
            return float(_EDITORIAL_MAX_W)
        # Dejar margen al rail lateral (~220 px) y padding interior
        avail = max(560.0, page_w - 280.0)
        return min(float(_EDITORIAL_MAX_W), avail)

    def _on_flow_resize(self, e=None) -> None:
        if self._compact_shell:
            return
        w = getattr(e, "width", None) if e is not None else None
        if w is not None and float(w) > 0:
            target = min(float(_EDITORIAL_MAX_W), max(520.0, float(w) - T.SPACE_4 * 2))
        else:
            target = self._editorial_width()
        if target != self._body_wrap.width:
            self._body_wrap.width = target
            safe_update(self._body_wrap)

    def _show_loading_skeleton(self, *, update: bool = True) -> None:
        self._stop_skeleton_pulse()
        self._skeleton_card = FlowSkeletonCard(compact=is_compact(self._page_ref))
        self._status.content = self._skeleton_card
        self._status.visible = True
        self._feature.visible = False
        if update:
            safe_update(self)
        start_skeleton_pulse_tasks([self._skeleton_card], self._skeleton_tasks)

    def _stop_skeleton_pulse(self) -> None:
        skeletons = [self._skeleton_card] if self._skeleton_card is not None else []
        stop_skeleton_pulse_tasks(skeletons, self._skeleton_tasks)

    def will_unmount(self) -> None:
        self._stop_skeleton_pulse()

    def _sync_mix_from_settings(self) -> None:
        stored = settings_store.get_flow_mix()
        if stored in FLOW_MIXES and stored != self._mix:
            self._mix = stored
            index = FLOW_MIXES.index(stored)
            self._mix_preview = index
            if len(FLOW_MIXES) > 1:
                self._mix_slider.value = index / (len(FLOW_MIXES) - 1)
            self._paint_mix(index)
            safe_update(self._mix_panel)

    def refresh(self, *, update: bool = True) -> None:
        """Carga las fuentes autorizadas al entrar sin bloquear la vista."""
        self._sync_mix_from_settings()
        if not self._busy:
            self._busy = True
            self._base_catalog = None
            if self._result is None:
                self._show_loading_skeleton(update=update)
            # Releer Biblioteca y preferencias. Solo se reutiliza la radio de la semilla.
            self._page_ref.run_task(self._reload)

    @staticmethod
    def _mix_index(value: float) -> int:
        return max(0, min(len(FLOW_MIXES) - 1, int(round(float(value) * (len(FLOW_MIXES) - 1)))))

    def _mix_description(self, value: float) -> str:
        return t(f"flow.mix.{FLOW_MIXES[self._mix_index(value)]}")

    @staticmethod
    def _ratio_label(mix):
        new = discovery_new_percent(mix)
        return t("flow.ratio", familiar=100 - new, new=new)

    def _paint_mix(self, index: int) -> None:
        for i, (semantics, text) in enumerate(self._mix_labels):
            semantics.selected = i == index
            text.color = T.TEXT_PRIMARY if i == index else T.TEXT_MUTED
        self._mix_hint.value = self._ratio_label(FLOW_MIXES[index])

    def _mix_control(self) -> ft.Container:
        from ui.player.bar_layout import NeoVolumeFader

        title = t("flow.mix.label")
        labels = [t(f"flow.mix.{mix}") for mix in FLOW_MIXES]
        index = self._mix_preview = FLOW_MIXES.index(self._mix)
        self._mix_slider = NeoVolumeFader(
            value=index / (len(labels) - 1) if len(labels) > 1 else 0.0,
            width=None, expand=True, describe=self._mix_description,
            stops=[i / (len(labels) - 1) for i in range(len(labels))] if len(labels) > 1 else None,
            on_change=self._on_mix_drag, on_change_end=self._on_mix_drag_end,
            track_height=7, knob_width=10, knob_height=22, hit_height=34,
        )
        self._mix_labels = []
        for i, label in enumerate(labels):
            text = _text(label, T.FS_SM, muted=i != index)
            button = ft.TextButton(
                content=text, height=T.MOBILE_TOUCH_TARGET,
                on_click=lambda _event, i=i: self._select_mix(i),
                style=ft.ButtonStyle(padding=ft.Padding.symmetric(horizontal=T.SPACE_1)),
            )
            self._mix_labels.append(
                (ft.Semantics(label=label, selected=i == index, content=button), text)
            )
        self._mix_hint = _text(self._ratio_label(self._mix), T.FS_SM, muted=True)
        self._mix_row = ft.Row(
            [semantics for semantics, _ in self._mix_labels], spacing=T.SPACE_1,
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        )
        inner = ft.Container(
            ft.Column([
                _text(title, T.FS_SM),
                ft.Container(
                    ft.Row([self._mix_slider]),
                    padding=ft.Padding.symmetric(horizontal=T.SPACE_2),
                ),
                self._mix_row,
                self._mix_hint,
            ], spacing=T.SPACE_1),
            width=None if self._compact_shell else _MIX_DESKTOP_MAX_W,
            padding=ft.Padding.symmetric(
                horizontal=T.SPACE_4 if self._compact_shell else T.SPACE_3,
                vertical=T.SPACE_1,
            ),
        )
        self._mix_panel = ft.Container(
            inner,
            alignment=ft.Alignment.CENTER,
        )

        return self._mix_panel

    def _on_mix_drag(self, event) -> None:
        index = self._mix_index(event.control.value)
        if index != self._mix_preview:
            self._mix_preview = index
            self._paint_mix(index)
            safe_update(self._mix_panel)

    def _on_mix_drag_end(self, event) -> None:
        index = self._mix_index(event.control.value)
        # Posición magnética: el control se asienta en la etiqueta más cercana.
        event.control.value = index / (len(FLOW_MIXES) - 1)
        self._select_mix(index)

    def _select_mix(self, index: int) -> None:
        self._mix_preview = index
        self._mix_slider.value = index / (len(FLOW_MIXES) - 1)
        self._paint_mix(index)
        safe_update(self._mix_panel)
        mix = FLOW_MIXES[index]
        if mix == self._mix:
            return
        settings_store.set_flow_mix(mix)
        self._mix = mix
        # Mostrar feedback inmediato incluso si hay una carga previa en curso.
        self._show_loading_skeleton()
        if not self._busy:
            self._busy = True
            offline = getattr(self._state, "service", None) is None
            self._page_ref.run_task(self._reload, None, self._catalog if offline else None)

    def _build_snapshot(self, catalog, mix):
        previous = frozenset()
        if self._result and mix != self._rendered_mix:
            previous = frozenset(recording_ref(item.track) for item in self._result.songs)
        keep = self._held if mix == self._rendered_mix else ()
        result = catalog.build(mix=mix, previous=previous, keep=keep)
        stations = {"personal": catalog.station("personal", mix=mix), "discovery": result.songs}
        return catalog, result, stations, settings_store.get_reduce_motion()

    def _load_local(self, catalog, mix):
        if catalog is None:
            if getattr(self, "_base_catalog", None) is None:
                self._base_catalog = self._state.insights.catalog()
            catalog = self._base_catalog
        return self._build_snapshot(catalog, mix)

    def _expand_catalog_with_radio(self, base_catalog, mix):
        expansion = self._expanded_candidates(base_catalog, mix)
        if expansion is None:
            return None
        tracks, artist_refs, related = expansion
        flow = getattr(self._state.insights, "flow", None)
        expand_fn = getattr(flow, "expand_catalog", None) if flow is not None else None
        catalog = None
        if callable(expand_fn):
            catalog = expand_fn(
                base_catalog, extra_candidates=tracks, artist_refs=artist_refs, related=related,
            )
        if catalog is None:
            catalog = self._state.insights.catalog(
                extra_candidates=tracks, artist_refs=artist_refs, related=related,
            )
        return self._build_snapshot(catalog, mix)

    def _fetch_missing_artist_images(self, result) -> dict[str, str]:
        if (
            getattr(self._state, "service", None) is None
            or not result.artists
            or not settings_store.get_covers_online()
        ):
            return {}
        known = frozenset(self._artist_images)
        missing = [
            g.label
            for g in result.artists[:FLOW_SHELF_SIZE]
            if artist_key(g.label) and artist_key(g.label) not in known
        ]
        if not missing:
            return {}
        try:
            from services.releases import fetch_artist_images

            return fetch_artist_images(missing)
        except Exception:
            return {}

    def _load(self, catalog, mix):
        if catalog is None:
            if getattr(self, "_base_catalog", None) is None:
                self._base_catalog = self._state.insights.catalog()
            catalog = self._base_catalog
            expanded = self._expand_catalog_with_radio(catalog, mix)
            if expanded is not None:
                catalog, result, stations, reduced_motion = expanded
                return catalog, result, stations, reduced_motion, {}
        catalog, result, stations, reduced_motion = self._build_snapshot(catalog, mix)
        return catalog, result, stations, reduced_motion, {}

    def _rotate_radio(self, _event=None):
        if not self._busy:
            self._radio_turn += 1
            self._fresh = True
            self._expanded.clear()
            self.refresh()

    def _expanded_candidates(self, catalog, mix):
        if getattr(self._state, "service", None) is None:
            return None
        seeds = self._state.insights.flow.radio_seeds(catalog.profile, self._radio_turn, mix=mix)
        key = tuple(recording_ref(seed) for seed in seeds)
        if key not in self._expanded:
            expansion = self._online_expansion(catalog, seeds)
            if expansion is None:
                return None
            if len(self._expanded) >= len(FLOW_MIXES):
                self._expanded.clear()
            self._expanded[key] = expansion
        return self._expanded[key]

    def _online_expansion(self, catalog, seeds=None):
        """Combina radios sin confundir la procedencia con la identidad del artista."""
        if getattr(self._state, "service", None) is None:
            return None
        flow = self._state.insights.flow
        if seeds is None:
            seeds = flow.radio_seeds(catalog.profile, self._radio_turn)
        if not seeds:
            return None
        unique, related = {}, {}
        for seed, batch in zip(seeds, flow.radio_batches(seeds)):
            origin = artist_key(seed.artist)
            for track in batch:
                artist = artist_key(track.artist)
                if artist:
                    unique.setdefault(recording_ref(track), track)
                    if artist != origin:
                        related.setdefault(artist, origin)
        return (list(unique.values()), {}, related) if unique else None

    def _apply_loaded_state(self, catalog, result, stations, reduced_motion, mix) -> None:
        previous = self._current() if mix == self._rendered_mix else None
        if previous is None:
            self._selected = 0
        self._rendered_mix = mix
        self._catalog = catalog
        self._result, self._stations = result, stations
        self._selected = min(self._selected, max(0, len(result.songs) - 1))
        if previous:
            previous_ref = recording_ref(previous.track)
            self._selected = next((
                index for index, item in enumerate(result.songs)
                if recording_ref(item.track) == previous_ref
            ), self._selected)
        if result.songs:
            if reduced_motion and self._card_gesture.content is self._switcher:
                self._card_gesture.content = ft.Container()
            elif not reduced_motion:
                self._card_gesture.content = self._switcher
            self._show_song()
        self._feature.visible = bool(result.songs)
        self._pager.visible = len(result.songs) > 1
        self._supplement.visible = True
        self._status.visible = not result.songs
        if not result.songs:
            key = "flow.empty.catalog" if result.profile.affinities else "flow.empty.profile"
            self._status.content = empty_state(PIcons.MUSIC_NOTES, t("flow.empty.title"), t(key))
        self._render_supplement(result)
        self._feedback.visible = bool(self._undo)
        if self._undo:
            kind, track, _ = self._undo[-1]
            message = "flow.feedback.hidden" if kind == "hidden" else "flow.feedback.rejected"
            self._feedback.content = _actions(
                _text(t(message, song=track.name), muted=True),
                _ghost_btn(t("flow.undo"), PIcons.ARROWS_COUNTER_CLOCKWISE, lambda _: self._undo_last()),
            )
        safe_update(self)

    def _render_supplement(self, result) -> None:
        self._supplement.controls = [self._station_actions()]
        if result.rotation:
            self._supplement.controls.append(self._rotation(result.rotation))
        if result.new_releases:
            self._supplement.controls.append(self._group_section(result.new_releases, album=True, releases=True))
        if result.completions:
            self._supplement.controls.append(
                self._group_section(result.completions, album=True, title="flow.complete_album", completion=True),
            )
        for groups, album in ((result.artists, False), (result.albums, True)):
            if groups:
                self._supplement.controls.append(self._group_section(groups, album=album))
        self._supplement.controls.append(self._profile(result.profile))

    async def _reload(self, change=None, catalog=None) -> None:
        try:
            if change:
                # El feedback se captura al construir el catálogo: forzar relectura.
                self._base_catalog = None
                kind, track, active = change
                changed = await asyncio.to_thread(
                    self._state.insights.flow.set_feedback, kind, track, active=active,
                )
                if active:
                    if changed:
                        self._undo.append((kind, track, False))
                        self._before_undo.append(self._result.songs if self._result else ())
                elif self._undo:
                    self._undo.pop()
            # Deshacer devuelve la lista que había antes de ocultar, con la canción en su sitio.
            restored = self._before_undo.pop() if change and not active and self._before_undo else None
            self._held = () if self._fresh or not self._result else (restored or self._result.songs)
            self._fresh = False
            while True:
                mix = self._mix
                # 1. Pintar primero el catálogo local si ya tiene canciones; si está vacío
                #    y todavía falta consultar la radio online, mantener el skeleton de carga
                #    en lugar de mostrar un falso «sin datos» antes de que lleguen resultados.
                local_cat, result, stations, reduced_motion = await asyncio.to_thread(
                    self._load_local, catalog, mix,
                )
                if mix != self._mix:
                    catalog = None
                    continue
                will_expand_online = (
                    catalog is None and getattr(self._state, "service", None) is not None
                )
                switching_mix = self._rendered_mix is not None and mix != self._rendered_mix
                # Al conservar la lista, no rellenar el hueco dos veces (local y radio).
                replacing = switching_mix or (bool(self._held) and not change)
                painted_local = (bool(result.songs) and not (replacing and will_expand_online)) or not will_expand_online
                if painted_local:
                    self._stop_skeleton_pulse()
                    self._apply_loaded_state(local_cat, result, stations, reduced_motion, mix)

                # 2. Sumar radio online al llegar sin releer Biblioteca ni historial.
                if will_expand_online:
                    expanded = await asyncio.to_thread(self._expand_catalog_with_radio, local_cat, mix)
                    if mix != self._mix:
                        catalog = None
                        continue
                    if expanded is not None:
                        exp_cat, result, stations, reduced_motion = expanded
                        self._stop_skeleton_pulse()
                        self._apply_loaded_state(exp_cat, result, stations, reduced_motion, mix)
                    elif not painted_local:
                        self._stop_skeleton_pulse()
                        self._apply_loaded_state(local_cat, result, stations, reduced_motion, mix)

                # 3. Resolver fotos de artistas fuera del camino crítico.
                artist_images = await asyncio.to_thread(self._fetch_missing_artist_images, result)
                if artist_images and mix == self._mix and self._result is result:
                    self._artist_images.update(artist_images)
                    self._render_supplement(result)
                    safe_update(self._supplement)
                if mix == self._mix:
                    break
                catalog = None
        except Exception:
            _LOGGER.exception("Flow")
            self._status.content = empty_state(
                PIcons.WARNING_CIRCLE, t("flow.error"),
                action_label=t("dialogs.feedback.retry_btn"), on_action=lambda _: self.refresh(),
            )
            self._status.visible = True
            self._feature.visible = self._supplement.visible = self._feedback.visible = False
            safe_update(self)
        finally:
            self._stop_skeleton_pulse()
            self._busy = False
            self._held = ()
            if self._pending_refresh:
                self._pending_refresh = False
                self.refresh()

    def _current(self) -> FlowRecommendation | None:
        return self._result.songs[self._selected] if self._result and self._result.songs else None

    def _select(self, index: int) -> None:
        if not self._result or not self._result.songs:
            return
        self._selected = index % len(self._result.songs)
        self._show_song()
        safe_update(self if self._compact_shell else self._feature)

    def _swipe_start(self, event=None):
        self._drag_x = 0.0
        self._drag_start_x = None
        if event is not None:
            pos = getattr(event, "global_position", None) or getattr(event, "local_position", None)
            x = getattr(pos, "x", None)
            if x is not None:
                self._drag_start_x = float(x)

    def _swipe_cancel(self, _event=None):
        self._drag_x = 0.0
        self._drag_start_x = None

    def _swipe_end(self, event):
        raw_speed = getattr(event, "primary_velocity", None)
        if raw_speed is None or float(raw_speed) == 0.0:
            vel = getattr(event, "velocity", None)
            raw_speed = getattr(vel, "x", raw_speed)
        speed = float(raw_speed or 0.0)
        distance = self._drag_x
        if self._drag_start_x is not None:
            pos = getattr(event, "global_position", None) or getattr(event, "local_position", None)
            end_x = getattr(pos, "x", None)
            if end_x is not None:
                distance = float(end_x) - self._drag_start_x
        self._drag_x = 0.0
        self._drag_start_x = None
        if abs(distance) >= T.SWIPE_MIN_DISTANCE or abs(speed) >= T.SWIPE_MIN_VELOCITY:
            direction = speed if abs(speed) >= T.SWIPE_MIN_VELOCITY else distance
            self._select(self._selected + (1 if direction < 0 else -1))

    def _swipe_update(self, event):
        delta = getattr(event, "primary_delta", None)
        if delta is None:
            local = getattr(event, "local_delta", None)
            delta = getattr(local, "x", None) if local is not None else None
        if delta is None:
            global_delta = getattr(event, "global_delta", None)
            delta = getattr(global_delta, "x", None) if global_delta is not None else None
        if delta is not None:
            self._drag_x += float(delta)

    def _artist_station(self, artist):
        async def play(catalog):
            items = await asyncio.to_thread(catalog.artist_station, artist)
            if items:
                self._player.play_tracks([item.track for item in items], autoplay=False)
            else:
                notify(self._page_ref, t("flow.no_station"))
        self._page_ref.run_task(play, self._catalog)

    def sync_layout(self):
        if self._current() and self._compact != is_compact(self._page_ref):
            self._show_song()

    def _show_song(self) -> None:
        item = self._current()
        track = item.track
        self._compact = compact = is_compact(self._page_ref)
        details = [
            _text(track.name, T.FS_DISPLAY, lines=2),
            _text(" · ".join(part for part in (track.artist, track.album) if part), T.FS_ROW, muted=True, lines=2),
            _text(_reason(item)),
        ]
        sources = " · ".join(_source_name(source) for source in item.reason.sources)
        if sources:
            details.append(_text(t("flow.reason.sources", sources=sources), T.FS_SM, muted=True))
        play = lambda _: self._player.play_tracks([track])
        details.append(ft.Row(
            [
                _primary_btn(t("components.song_row.action_add_playlist"), PIcons.PLUS,
                             lambda _: self._add_to_playlist(track), height=T.ACTION_BTN_H),
                # En compacto solo el botón principal lleva texto.
                app_icon_button(PIcons.PLAY, play, tooltip=t("components.song_row.action_play"),
                                width=T.MOBILE_TOUCH_TARGET, height=T.MOBILE_TOUCH_TARGET)
                if compact else
                _ghost_btn(t("components.song_row.action_play"), PIcons.PLAY, play, height=T.ACTION_BTN_H),
                app_icon_button(PIcons.DOWNLOAD_SIMPLE, lambda _: self._download(track),
                                tooltip=t("components.song_row.action_download"),
                                width=T.MOBILE_TOUCH_TARGET, height=T.MOBILE_TOUCH_TARGET),
                ft.Container(expand=True),
                build_context_menu_button([
                    ContextMenuAction(t("flow.artist_station", artist=track.artist), PIcons.BROADCAST,
                                      lambda: self._artist_station(track.artist), visible=bool(track.artist)),
                    ContextMenuAction(t("flow.hide"), PIcons.EYE_SLASH, lambda: self._correct("hidden", track)),
                    ContextMenuAction(t("flow.reject"), PIcons.MINUS, lambda: self._correct("rejected", track)),
                    ContextMenuAction(
                        t("flow.profile.exclude_artist_action"), PIcons.X,
                        lambda: self._exclude_artist(track.artist), visible=bool(track.artist),
                    ),
                ], get_page=lambda: self._page_ref, width=T.MOBILE_TOUCH_TARGET, height=T.MOBILE_TOUCH_TARGET),
            ],
            spacing=T.SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ))
        cover_art = _cover(track.img_url, T.FLOW_ART_SIZE)
        cover_art.ink = True
        cover_art.on_click = lambda _: self._player.play_tracks([track])
        cover_art.tooltip = t("components.song_row.action_play")
        cover = ft.Container(cover_art, alignment=ft.Alignment.CENTER)
        info = ft.Column(details, spacing=T.SPACE_2 if compact else T.SPACE_3, tight=True)
        if compact:
            layout = ft.Column([cover, info], spacing=T.SPACE_3, tight=True)
        else:
            info.expand = True
            cover.width = T.FLOW_ART_SIZE
            layout = ft.Row([cover, info], spacing=T.SPACE_5, vertical_alignment=ft.CrossAxisAlignment.CENTER)
        self._panel_gen = getattr(self, "_panel_gen", 0) + 1
        panel = ft.Container(
            layout,
            key=f"flow_{self._panel_gen}_{recording_ref(track)}", padding=T.SPACE_4, bgcolor=T.BG_PANEL, border_radius=T.RADIUS_SHARP,
        )
        apply_paper_relief(panel, border_color=T.BORDER_MUTED)
        self._card_gesture.content.content = panel
        songs = self._result.songs
        self._count.value = t("flow.position", current=self._selected + 1, total=len(songs))
        self._pager.visible = len(songs) > 1
        self._alternatives_host.visible = len(songs) > 1
        self._alternatives.visible = len(songs) > 1
        if len(songs) > 1:
            # Ventana centrada alrededor de la activa: 3 nítidas en el centro y fade progresivo en los bordes.
            window_size = 5 if compact else min(7, len(songs))
            half = window_size // 2
            first = max(0, min(self._selected - half, max(0, len(songs) - window_size)))
            visible_slice = songs[first:first + window_size]

            def _preview_style(idx: int) -> tuple[int, float]:
                dist = abs(idx - self._selected)
                if dist == 0:
                    return T.PLAYER_BAR_H + 4, 1.0
                if dist == 1:
                    return T.PLAYER_BAR_H - 2, 0.86
                if dist == 2:
                    return T.PLAYER_BAR_H - 10, 0.30
                return T.PLAYER_BAR_H - 14, 0.16

            alt_controls = []
            for index, song in enumerate(visible_slice, first):
                box_sz, fade_op = _preview_style(index)
                alt_controls.append(
                    ft.Column(
                        [
                            self._cover_button(
                                song.track.img_url, song.track.name, box_sz,
                                lambda _, index=index: self._select(index), selected=index == self._selected,
                            ),
                            _text(song.track.name, T.FS_SM, lines=1, muted=index != self._selected),
                        ],
                        width=box_sz + T.SPACE_2,
                        spacing=T.SPACE_1,
                        tight=True,
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        opacity=fade_op,
                        animate_opacity=ft.Animation(T.MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT),
                    )
                )
            self._alternatives.controls = alt_controls

    def _download(self, track) -> None:
        async def _run() -> None:
            running = getattr(self._state, "download_state", None) == TransferState.RUNNING
            try:
                task = self._state.download_tracks(
                    [track], destination_dir=settings_store.get_download_dir(),
                )
            except Exception as exc:  # noqa: BLE001
                notify(self._page_ref, t("search.notify.download_start_error", error=exc), kind="error")
                return
            key = "search.notify.queued_tracks" if running else "search.notify.downloading_tracks"
            notify(self._page_ref, tn(f"{key}_one", f"{key}_other", 1))
            await task
            # Con el archivo en disco ya es suya.
            if track.source_path:
                self._saved(track)

        self._page_ref.run_task(_run)

    def _add_to_playlist(self, track) -> None:
        if self._on_add:
            self._on_add(track, on_saved=lambda: self._saved(track))
        else:
            self._player.open_add_to_playlist(track)

    def _saved(self, track) -> None:
        """Cambia solo el hueco de la canción guardada, sin releer nada ni volver a la red."""
        self._state.insights.flow.mark_saved(track)
        if self._busy:
            self._pending_refresh = True
        elif self._result and self._catalog:
            # Oculta, la vista se repinta al volver: refresh() ya la verá como propia.
            if not self.visible:
                return
            self._catalog.own(track)
            self._held = self._result.songs
            snapshot = self._build_snapshot(self._catalog, self._rendered_mix)
            self._held = ()
            self._apply_loaded_state(*snapshot, self._rendered_mix)

    @staticmethod
    def _cover_button(url, name, box, callback, *, selected=False):
        button = _ghost_btn(name, None, callback)
        button.content = _cover(url, box, selected=selected)
        button.tooltip = name
        button.style.padding = ft.Padding.all(T.SPACE_1)
        return ft.Semantics(content=button, label=name, selected=selected)

    def _station_actions(self) -> ft.Column:
        return ft.Column([
            app_text(t("flow.stations"), T.FS_SEC, font_family=FONT_HEADLINE_MEDIUM),
            _actions(
                _ghost_btn(t("flow.station.personal"), PIcons.BROADCAST,
                           lambda _: self._play_station("personal"), disabled=not self._stations["personal"]),
                _ghost_btn(t("flow.station.discovery"), PIcons.SPARKLE,
                           lambda _: self._play_station("discovery"), disabled=not self._stations["discovery"]),
            ),
            _text(t("flow.station.desc"), T.FS_SM, muted=True),
        ], spacing=T.SPACE_2)

    def _play_station(self, mode: str) -> None:
        items = self._stations.get(mode)
        if items and self._rendered_mix == self._mix:
            self._player.play_tracks([item.track for item in items], autoplay=False)

    def _rotation(self, items):
        tracks = [item.track for item in items]

        def shuffle(_):
            self._player.play_tracks(list(self._catalog.smart_shuffle(tracks)), autoplay=False)

        cards = [
            ft.Column([
                self._cover_button(track.img_url, track.name, T.HOME_CONTINUAR_ART,
                                   lambda _, i=i: self._player.play_tracks(tracks, start_index=i, autoplay=False)),
                _text(track.name, T.FS_SM, lines=2),
                _text(track.artist, T.FS_SM, muted=True, lines=1),
            ], width=T.HOME_CONTINUAR_ART + T.SPACE_3, spacing=T.SPACE_1, tight=True)
            for i, track in enumerate(tracks)
        ]
        return ft.Column([
            _actions(app_text(t("flow.rotation"), T.FS_SEC, font_family=FONT_HEADLINE_MEDIUM),
                     _ghost_btn(t("flow.shuffle"), PIcons.SHUFFLE, shuffle, disabled=len(tracks) < 2)),
            ft.Row(cards, scroll=ft.ScrollMode.AUTO, spacing=T.SPACE_3, vertical_alignment=ft.CrossAxisAlignment.START),
        ], spacing=T.SPACE_2)

    def _group_section(self, groups, *, album: bool, releases=False, title="", completion=False) -> ft.Column:
        cards = []
        top_song_urls = {
            str(item.track.img_url or "").strip()
            for item in (self._result.songs[:5] if self._result else ())
            if str(item.track.img_url or "").strip()
        }
        for group in groups[:FLOW_SHELF_SIZE]:
            track = group.representative.track
            if album and completion:
                callback = lambda _, track=track: self._on_album(
                    track.album, track.album_artist or track.artist, track.platform, missing_only=True,
                )
            elif album:
                callback = lambda _, track=track: self._on_album(
                    track.album, track.album_artist or track.artist, track.platform,
                )
            else:
                callback = lambda _, track=track: self._on_artist(track.artist, track.platform)
            if album:
                img_url = track.img_url
            else:
                artist_pic = self._artist_images.get(artist_key(group.label), "")
                if artist_pic:
                    img_url = artist_pic
                else:
                    # Nunca sobreescribir con el cover exacto de una canción destacada arriba.
                    img_url = "" if str(track.img_url or "").strip() in top_song_urls else track.img_url
            card_controls = [
                self._cover_button(img_url, group.label, T.HOME_CONTINUAR_ART, callback),
                _text(group.label, T.FS_SM, lines=2),
            ]
            if releases:
                release_date = str(getattr(track, "release_date", "") or "").strip()
                if release_date:
                    card_controls.append(_text(release_date[:7], T.FS_META, lines=1, muted=True))
            cards.append(ft.Column(
                card_controls,
                width=T.HOME_CONTINUAR_ART + T.SPACE_3,
                spacing=T.SPACE_2,
                tight=True,
            ))
        return ft.Column([
            app_text(t(title or ("flow.releases" if releases else "flow.albums" if album else "flow.artists")),
                     T.FS_SEC, font_family=FONT_HEADLINE_MEDIUM),
            ft.Row(cards, scroll=ft.ScrollMode.AUTO, spacing=T.SPACE_3, vertical_alignment=ft.CrossAxisAlignment.START),
        ], spacing=T.SPACE_2)

    def _profile(self, profile) -> ft.Column:
        rows = [app_text(t("flow.profile"), T.FS_SEC, font_family=FONT_HEADLINE_MEDIUM)]
        if profile.affinities:
            artists = list(dict.fromkeys(entry.track.artist for entry in profile.affinities))[:5]
            rows.append(_text(t("flow.profile.artists", artists=" · ".join(artists))))
            days = tn("flow.profile.days.one", "flow.profile.days.other", profile.listening_days)
            rows.append(_text(days, T.FS_SM, muted=True))
            labels = {source: f"{_source_name(source)} ({count})" for source, count in profile.source_counts}
            contributions = {}
            for affinity in profile.affinities:
                for source in affinity.sources:
                    contributions[source] = contributions.get(source, 0) + 1
            for source, count in contributions.items():
                labels.setdefault(source, f"{_source_name(source)} ({count})")
            sources = " · ".join(labels.values())
            rows.append(_text(t("flow.profile.sources", sources=sources), T.FS_SM, muted=True))
            rows.append(_text(t("flow.profile.scope"), T.FS_SM, muted=True))
            updated = profile.updated_at.astimezone().strftime("%x %H:%M")
            rows.append(_text(t("flow.profile.updated", date=updated), T.FS_SM, muted=True))
        else:
            rows.append(_text(t("flow.profile.no_signal"), muted=True))
        actions = [
            _ghost_btn(t("flow.history"), PIcons.CLOCK_COUNTER_CLOCKWISE, lambda _: self._on_listening()),
            _ghost_btn(t("flow.statistics"), PIcons.CHART_BAR, lambda _: self._on_statistics()),
        ]
        rows.append(_actions(*actions))
        return ft.Column(rows, spacing=T.SPACE_2)

    def open_profile_dialog(self, *, picker=None, on_identity_changed=None) -> None:
        async def _open() -> None:
            from ui.dialogs.flow_profile_dialog import show_flow_profile_dialog

            insights = self._state.insights
            playlists = (
                await asyncio.to_thread(insights.flow_profile_playlists)
                if hasattr(insights, "flow_profile_playlists")
                else []
            )
            show_flow_profile_dialog(
                self._page_ref,
                insights,
                self._on_profile_changed,
                playlists=playlists,
                picker=picker if picker is not None else self._file_picker,
                on_identity_changed=(
                    on_identity_changed
                    if on_identity_changed is not None
                    else self._on_identity_changed
                ),
            )

        self._page_ref.run_task(_open)

    def _on_profile_changed(self, *, keep: bool = False) -> None:
        self._fresh = not keep
        self._before_undo.clear()
        self._base_catalog = None
        self._expanded.clear()
        self._undo.clear()
        self._feedback.visible = False
        if self._busy:
            self._pending_refresh = True
        else:
            self.refresh()

    def _exclude_artist(self, artist: str) -> None:
        if not artist or self._busy:
            return

        async def _apply() -> None:
            changed = await asyncio.to_thread(
                self._state.insights.flow.set_artist_excluded, artist, active=True,
            )
            if changed:
                notify(self._page_ref, t("flow.profile.artist_excluded_notice", artist=artist))
                self._on_profile_changed(keep=True)

        self._page_ref.run_task(_apply)

    def _correct(self, kind, track) -> None:
        self._change_feedback((kind, track, True))

    def _undo_last(self) -> None:
        if self._undo:
            self._change_feedback(self._undo[-1])

    def _change_feedback(self, change) -> None:
        if not self._busy:
            self._busy = True
            self._page_ref.run_task(self._reload, change)
