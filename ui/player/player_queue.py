"""
ui/player_queue.py — Panel lateral derecho de cola reordenable y letra
══════════════════════════════════════════════════════════════════════
Vive como 3er hijo del ``Row`` raíz (modo empuje, ``0 ↔ PLAYER_QUEUE_W``)
con animación de ancho ``MOTION_PANEL_MS`` y borde izquierdo sutil.
La pestaña ``Cola`` usa ``ft.ReorderableListView`` con ``item_extent=ITEM_H``
y ``build_controls_on_demand=True``; la pestaña ``Letra`` muestra un
placeholder limpio hasta el Bloque 4.6.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import os
from typing import Any

import flet as ft

from core.i18n import t, tn
from core.playback import PlayableTrack
from services import settings_store
from services.ui_hibernation import remember_scroll
from ui.theme.fonts import (
    FONT_TEXT, font_family_for, mono_family,
)
from ui.theme.icons import PIcons, app_icon, app_icon_button, set_icon_button_state
from ui.components.context_menu import ContextMenuAction, wrap_with_context_menu
from ui.components.song_row import _thumb_content_for
from ui.theme.tokens import (
    ACCENT, ACCENT_HALO, BG_PANEL, BG_SURFACE, BORDER_MUTED,
    DECOR_LINE, FS_META,
    MOTION_PANEL_MS,
    PLAYER_QUEUE_W, RADIUS_SHARP,
    SPACE_0, SPACE_1, SPACE_2, SPACE_3, SPACE_4,
    TEXT_MUTED, TEXT_PRIMARY,
)
from ui.components.widgets import (
    _ghost_btn,
    app_segmented_toggle,
    app_text,
    empty_state,
    notify,
    safe_update,
    mini_view,
    section_label,
    selection_border,
    spawn_task,
    tab_underline,
    title_line_with_explicit,
    confirm_delete_downloads,
)
from ui.player.lyrics_pane import (
    _is_reduce_motion,
    LyricsPane,
    _read_setting,  # noqa: F401 — lo usa now_playing_scene
)

_KEY_QUEUE_OPEN = "queue_panel_open"
_KEY_QUEUE_TAB = "queue_panel_tab"
_TAB_COLA = "cola"
_TAB_LETRA = "letra"
_VALID_TABS = (_TAB_COLA, _TAB_LETRA)
QUEUE_RENDER_WINDOW = 80
QUEUE_ROW_H = 52
_TAB_SPECS = (
    (_TAB_COLA, "player.tabs.queue", PIcons.QUEUE),
    (_TAB_LETRA, "player.tabs.lyrics", PIcons.QUOTES),
)


def build_queue_row(
    queue_pos: int,
    item: PlayableTrack,
    is_current: bool,
    player_bar: Any,
    *,
    reorderable: bool = True,
    key_prefix: str = "",
) -> ft.Container:
    """Fila reutilizable de la cola de reproducción (panel D26 y escena)."""
    tr = item.track
    title = tr.name or os.path.basename(item.path)
    artist = tr.artist or t("player.common.local_file")
    ext_badge = (item.container or "AUDIO").upper()
    # Flet 1.1.2 congela (_frozen=True) controles reconstruidos que repiten key
    # en un diff; incluir la generación de render evita congelamiento y choques
    # de key en ReorderableListView al barajar o mover pistas.
    stable_key = (
        f"qrow_{key_prefix}_{queue_pos}_{id(item)}"
        if key_prefix
        else f"qrow_{queue_pos}_{id(item)}_{item.path}"
    )

    leading_controls: list[ft.Control] = []
    if reorderable:
        leading_controls.append(
            ft.ReorderableDragHandle(
                mouse_cursor=ft.MouseCursor.GRAB,
                content=ft.Container(
                    width=18,
                    height=QUEUE_ROW_H - 12,
                    alignment=ft.Alignment.CENTER,
                    content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=DECOR_LINE),
                ),
            )
        )

    sub_text = (
        f"{artist} · {ext_badge}"
        if not bool(getattr(item, "is_stream", False)) and ext_badge
        else artist
    )
    title_ctrl = app_text(
        title,
        size=12,
        color=ACCENT if is_current else TEXT_PRIMARY,
        font_family=font_family_for(title, "bold" if is_current else "regular"),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    sub_ctrl = app_text(
        sub_text,
        size=FS_META,
        color=TEXT_PRIMARY if is_current else TEXT_MUTED,
        font_family=font_family_for(artist),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    meta = ft.Container(
        expand=True,
        ink=True,
        padding=ft.Padding.only(left=SPACE_1),
        on_click=lambda _e, pos=queue_pos: player_bar.select_queue_index(pos),
        content=ft.Column(
            controls=[
                title_line_with_explicit(title_ctrl, bool(getattr(tr, "is_explicit", False))),
                sub_ctrl,
            ],
            spacing=SPACE_0,
            alignment=ft.MainAxisAlignment.CENTER,
        ),
    )

    from ui.theme import tokens as _tok

    thumb = ft.Container(
        width=36,
        height=36,
        border_radius=_tok.RADIUS_ART,
        bgcolor=BG_SURFACE,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        on_click=lambda _e, pos=queue_pos: player_bar.select_queue_index(pos),
        content=_thumb_content_for(tr.img_url, box=36, icon_size=15),
    )

    row_controls: list[ft.Control] = [*leading_controls, thumb, meta]

    remove_btn = app_icon_button(
        PIcons.X,
        size=13,
        icon_color=DECOR_LINE,
        hover_color_icon=ACCENT,
        tooltip=t("player.queue.remove_track"),
        on_click=lambda _e, pos=queue_pos: player_bar.remove_queue_index(pos),
        width=22,
        height=22,
    )
    row_controls.append(remove_btn)

    def _build_menu_actions() -> list[ContextMenuAction]:
        actions: list[ContextMenuAction] = []
        total = len(getattr(getattr(player_bar, "queue", None), "order", []) or [])
        if not is_current and hasattr(player_bar, "play_queue_item_next"):
            actions.append(
                ContextMenuAction(
                    label=t("player.queue.menu_play_next"),
                    icon=PIcons.QUEUE,
                    on_click=lambda pos=queue_pos: player_bar.play_queue_item_next(pos),
                )
            )
        if reorderable and queue_pos > 0:
            actions.append(
                ContextMenuAction(
                    label=t("player.queue.menu_move_up"),
                    icon=PIcons.ARROW_UP,
                    on_click=lambda pos=queue_pos: player_bar.move_queue_item(pos, pos - 1),
                )
            )
        if reorderable and queue_pos < total - 1:
            actions.append(
                ContextMenuAction(
                    label=t("player.queue.menu_move_down"),
                    icon=PIcons.ARROW_DOWN,
                    on_click=lambda pos=queue_pos: player_bar.move_queue_item(pos, pos + 1),
                )
            )
        if callable(getattr(player_bar, "_on_add_to_playlist", None)):
            actions.append(
                ContextMenuAction(
                    label=t("manage.catalog.add_to_playlist"),
                    icon=PIcons.PLUS,
                    on_click=lambda track=tr: player_bar.open_add_to_playlist(track),
                    divider_before=bool(actions),
                )
            )
        if hasattr(player_bar, "toggle_favorite_for_item"):
            is_fav = bool(
                getattr(player_bar, "is_item_favorite", lambda _it: False)(item)
            )
            actions.append(
                ContextMenuAction(
                    label=(
                        t("player.bar.favorite_remove")
                        if is_fav
                        else t("player.bar.favorite_add")
                    ),
                    icon=PIcons.HEART,
                    on_click=lambda it=item: player_bar.toggle_favorite_for_item(it),
                )
            )
        if (
            not bool(getattr(item, "is_stream", False))
            and item.path
            and hasattr(player_bar, "open_metadata_editor_for_item")
        ):
            actions.append(
                ContextMenuAction(
                    label=t("playlist_detail.menu.edit_metadata"),
                    icon=PIcons.PENCIL_SIMPLE,
                    on_click=lambda it=item: player_bar.open_metadata_editor_for_item(it),
                )
            )
        page_ref = getattr(player_bar, "_page_ref", None)

        def _run_bg(coro_fn) -> None:
            if page_ref is not None and callable(getattr(page_ref, "run_task", None)):
                try:
                    page_ref.run_task(coro_fn)
                    return
                except Exception:
                    pass
            spawn_task(coro_fn())

        def _flow_svc():
            from services.flow import FlowService

            st = getattr(player_bar, "_app_state", None)
            return getattr(getattr(st, "insights", None), "flow", None) or FlowService()

        def _hide_in_flow(track=tr) -> None:
            async def _run() -> None:
                changed = await asyncio.to_thread(_flow_svc().set_feedback, "hidden", track, active=True)
                if changed and page_ref is not None:
                    notify(page_ref, t("flow.feedback.hidden", song=track.name))

            _run_bg(_run)

        def _exclude_artist(art=str(getattr(tr, "artist", "") or "").strip()) -> None:
            if not art:
                return

            async def _run() -> None:
                changed = await asyncio.to_thread(_flow_svc().set_artist_excluded, art, active=True)
                if changed and page_ref is not None:
                    notify(page_ref, t("flow.profile.artist_excluded_notice", artist=art))

            _run_bg(_run)

        actions.append(
            ContextMenuAction(
                label=t("flow.menu.hide_track"),
                icon=PIcons.EYE_SLASH,
                on_click=_hide_in_flow,
                divider_before=bool(actions),
            )
        )
        tr_artist = str(getattr(tr, "artist", "") or "").strip()
        if tr_artist:
            actions.append(
                ContextMenuAction(
                    label=t("flow.menu.exclude_artist"),
                    icon=PIcons.EYE_SLASH,
                    on_click=lambda a=tr_artist: _exclude_artist(a),
                )
            )
        from services.library_state import delete_downloaded_track, is_managed_download

        if (
            not bool(getattr(item, "is_stream", False))
            and item.path
            and is_managed_download(item.path)
        ):
            def _delete_download(target_item=item, target_path=item.path) -> None:
                async def _run() -> None:
                    target_real = os.path.normcase(os.path.realpath(target_path))
                    cur = getattr(getattr(player_bar, "queue", None), "current", None)
                    cur_path = str(getattr(cur, "path", "") or "") if cur is not None else ""
                    if (
                        cur is not None
                        and not getattr(cur, "is_stream", False)
                        and cur_path
                        and os.path.normcase(os.path.realpath(cur_path)) == target_real
                    ):
                        stop_fn = getattr(player_bar, "stop", None) or getattr(player_bar, "_stop_playback", None)
                        if callable(stop_fn):
                            stop_fn()
                            await asyncio.sleep(0.05)
                    deleted = await asyncio.to_thread(delete_downloaded_track, target_path)
                    if not deleted:
                        if page_ref is not None:
                            notify(page_ref, t("downloads.delete.none_deleted"), kind="warn")
                        return
                    if hasattr(player_bar, "remove_queue_index"):
                        try:
                            ordered = list(player_bar.queue.ordered_tracks())
                            live_pos = next(
                                (
                                    idx
                                    for idx, qit in enumerate(ordered)
                                    if qit is target_item
                                    or (
                                        not getattr(qit, "is_stream", False)
                                        and getattr(qit, "path", "")
                                        and os.path.normcase(os.path.realpath(qit.path)) == target_real
                                    )
                                ),
                                None,
                            )
                            if live_pos is not None:
                                player_bar.remove_queue_index(live_pos)
                        except Exception:
                            pass
                    if page_ref is not None:
                        notify(page_ref, t("downloads.delete.deleted_one"))

                confirm_delete_downloads(page_ref, 1, lambda: _run_bg(_run))

            actions.append(
                ContextMenuAction(
                    label=t("downloads.delete.action_single"),
                    icon=PIcons.TRASH,
                    danger=True,
                    on_click=_delete_download,
                    divider_before=True,
                )
            )
        return actions

    inner_row = ft.Row(
        controls=row_controls,
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    row = ft.Container(
        key=stable_key,
        height=QUEUE_ROW_H,
        bgcolor=ACCENT_HALO if is_current else ft.Colors.TRANSPARENT,
        border=selection_border(is_current),
        padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
        content=wrap_with_context_menu(
            inner_row,
            _build_menu_actions,
            title=title,
            get_page=lambda: getattr(player_bar, "_page_ref", None),
        ),
    )
    row._isolated = True
    return row


def _load_queue_prefs() -> tuple[bool, str]:
    """Lee estado abierto y pestaña activa del panel desde ``settings_store``."""
    getter_open = getattr(settings_store, "get_queue_open", None)
    getter_tab = getattr(settings_store, "get_queue_tab", None)
    if callable(getter_open) and callable(getter_tab):
        try:
            tab = str(getter_tab() or _TAB_COLA).lower()
            return bool(getter_open()), tab if tab in _VALID_TABS else _TAB_COLA
        except Exception:
            return False, _TAB_COLA
    try:
        data = settings_store.load_settings()
    except Exception:
        return False, _TAB_COLA
    is_open = bool(data.get(_KEY_QUEUE_OPEN, False))
    tab = str(data.get(_KEY_QUEUE_TAB, _TAB_COLA) or _TAB_COLA).lower()
    return is_open, tab if tab in _VALID_TABS else _TAB_COLA


def _save_queue_prefs(*, is_open: bool | None = None, tab: str | None = None) -> None:
    """Persiste estado abierto y pestaña activa del panel en ``settings_store``."""
    remaining_open = is_open
    remaining_tab = tab if tab in _VALID_TABS else None

    if remaining_open is not None:
        setter_open = getattr(settings_store, "set_queue_open", None)
        if callable(setter_open):
            try:
                setter_open(bool(remaining_open))
                remaining_open = None
            except Exception:
                pass
    if remaining_tab is not None:
        setter_tab = getattr(settings_store, "set_queue_tab", None)
        if callable(setter_tab):
            try:
                setter_tab(remaining_tab)
                remaining_tab = None
            except Exception:
                pass

    if remaining_open is None and remaining_tab is None:
        return
    try:
        data = settings_store.load_settings()
        changed = False
        if remaining_open is not None and data.get(_KEY_QUEUE_OPEN) != bool(remaining_open):
            data[_KEY_QUEUE_OPEN] = bool(remaining_open)
            changed = True
        if remaining_tab is not None and data.get(_KEY_QUEUE_TAB) != remaining_tab:
            data[_KEY_QUEUE_TAB] = remaining_tab
            changed = True
        if changed:
            settings_store.save_settings(data)
    except Exception:
        pass


class PlayerQueuePanel(ft.Container):
    """Panel lateral derecho de cola y letra (modo empuje ``0 ↔ PLAYER_QUEUE_W``)."""

    def __init__(
        self,
        page: ft.Page,
        player_bar,
        *,
        on_open_change: Callable[[bool], None] | None = None,
    ) -> None:
        init_open, init_tab = _load_queue_prefs()
        super().__init__(
            width=PLAYER_QUEUE_W if init_open else 0,
            bgcolor=BG_PANEL,
            border=ft.Border.only(left=ft.BorderSide(0.8, BORDER_MUTED)),
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            animate=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            visible=init_open,
        )
        self._page_ref = page
        self.player_bar = player_bar
        self._on_open_change = on_open_change
        self._is_open: bool = init_open
        self._compact_full: bool = False
        self._active_tab: str = init_tab
        self._open_gen: int = 0
        self.refresh_surface_style(update=False)

        self._count_txt = app_text(
            tn("player.queue.track_count_one", "player.queue.track_count_other", 0),
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._autoplay_btn = app_icon_button(
            glyph="∞",
            size=16,
            icon_color=ACCENT if player_bar._effective_autoplay() else TEXT_MUTED,
            tooltip=t("player.radio.on" if player_bar._effective_autoplay() else "player.radio.off"),
            on_click=lambda _e: getattr(self.player_bar, "toggle_autoplay", lambda: None)(),
            width=30,
            height=30,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, ACCENT if player_bar._effective_autoplay() else BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )
        self._autoplay_btn.icon_text.font_family = FONT_TEXT
        self._clear_btn = _ghost_btn(
            t("player.queue.clear"),
            PIcons.TRASH,
            lambda _e: self.player_bar.clear_queue(),
            height=30,
        )
        self._close_btn = app_icon_button(
            PIcons.X,
            size=16,
            icon_color=TEXT_MUTED,
            tooltip=t("player.queue.close_panel"),
            on_click=lambda _e: self.set_open(False),
            width=30,
            height=30,
        )

        self._tab_items = [
            (_TAB_COLA, t("player.tabs.queue")),
            (_TAB_LETRA, t("player.tabs.lyrics")),
        ]
        self._tab_control = tab_underline(self._tab_items, self._active_tab, self.set_tab)
        self._tab_bar = ft.Container(expand=True, content=self._tab_control)

        self._queue_section: str = "up_next"  # up_next | history
        self._up_next_offset: int = 0
        self._render_limit: int = QUEUE_RENDER_WINDOW
        self._row_gen: int = 0
        self._queue_dirty: bool = True
        self._last_queue_sig: Any = None
        self._last_queue_base_sig: Any = None

        self._show_more_txt = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._show_more_btn = ft.Container(
            visible=False,
            height=30,
            padding=ft.Padding.symmetric(horizontal=SPACE_2),
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            alignment=ft.Alignment.CENTER,
            ink=True,
            on_click=self._on_show_more_click,
            content=ft.Row(
                controls=[
                    app_icon(PIcons.CARET_DOWN, size=13, color=TEXT_MUTED),
                    self._show_more_txt,
                ],
                spacing=SPACE_1,
                alignment=ft.MainAxisAlignment.CENTER,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
        )

        self._section_toggle = app_segmented_toggle(
            [
                ("up_next", t("player.queue.tab_up_next")),
                ("history", t("player.queue.tab_history")),
            ],
            self._queue_section,
            on_change=self._on_queue_section_change,
            height=30,
            expand=True,
        )
        self._section_toggle_wrap = ft.Container(
            content=self._section_toggle,
            visible=False,
        )

        self._list_view = ft.ReorderableListView(
            item_extent=QUEUE_ROW_H,
            build_controls_on_demand=True,
            show_default_drag_handles=False,
            on_reorder=self._on_reorder,
            expand=True,
            scroll=ft.ScrollMode.ALWAYS,
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
        )

        self._history_list = ft.ListView(
            item_extent=QUEUE_ROW_H,
            expand=True,
            scroll=ft.ScrollMode.ALWAYS,
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
            visible=False,
        )
        remember_scroll(self._list_view)
        remember_scroll(self._history_list)

        self._section_empty_txt = app_text(
            "",
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._section_empty_box = ft.Container(
            expand=True,
            alignment=ft.Alignment.TOP_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_3),
            content=self._section_empty_txt,
            visible=False,
        )

        self._empty_box = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_4),
            content=empty_state(
                PIcons.QUEUE,
                t("player.queue.empty_title"),
                t("player.queue.empty_subtitle"),
            ),
        )

        self._radio_badge_txt = app_text(
            "",
            size=FS_META,
            color=ACCENT,
            font_family=mono_family("regular"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._radio_badge = ft.Container(
            visible=False,
            bgcolor=ACCENT_HALO,
            border=ft.Border.all(1, ACCENT),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=2),
            content=ft.Row(
                controls=[
                    app_icon(PIcons.BROADCAST, size=12, color=ACCENT),
                    self._radio_badge_txt,
                ],
                spacing=SPACE_1,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        self._cola_view = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        ft.Column(
                            controls=[
                                section_label(t("player.queue.section_queue")),
                                self._count_txt,
                                self._radio_badge,
                            ],
                            spacing=SPACE_1,
                            expand=True,
                        ),
                        self._autoplay_btn,
                        self._clear_btn,
                    ],
                    spacing=SPACE_1,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self._section_toggle_wrap,
                ft.Stack(
                    controls=[
                        self._list_view,
                        self._history_list,
                        self._section_empty_box,
                        self._empty_box,
                    ],
                    expand=True,
                    fit=ft.StackFit.EXPAND,
                ),
                self._show_more_btn,
            ],
            spacing=SPACE_2,
            expand=True,
            visible=(self._active_tab == _TAB_COLA),
        )

        self._letra_view = LyricsPane(
            page,
            player_bar,
            large=False,
            initially_visible=(init_open and self._active_tab == _TAB_LETRA),
        )
        self._letra_view.visible = (self._active_tab == _TAB_LETRA)

        self._body_box = ft.Container(
            width=PLAYER_QUEUE_W,
            opacity=1.0 if init_open else 0.0,
            animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            padding=ft.Padding.all(12),
            expand=True,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[self._tab_bar, self._close_btn],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Divider(height=1, color=BORDER_MUTED),
                    ft.Stack(
                        controls=[self._cola_view, self._letra_view],
                        expand=True,
                        fit=ft.StackFit.EXPAND,
                    ),
                ],
                spacing=SPACE_2,
                expand=True,
            ),
        )
        self.content = self._body_box
        self._apply_tab_styles()
        self.player_bar.subscribe(self.refresh)
        self.refresh()

    @property
    def is_open(self) -> bool:
        return self._is_open

    @property
    def active_tab(self) -> str:
        return self._active_tab

    def refresh_surface_style(self, *, update: bool = True) -> None:
        from ui.components.surfaces import apply_surface_style

        apply_surface_style(self, kind="queue_panel", is_mobile=False)
        if update:
            safe_update(self)

    def _apply_tab_styles(self) -> None:
        self._tab_control.set_active(self._active_tab, update=False)
        self._cola_view.visible = self._active_tab == _TAB_COLA
        self._letra_view.visible = self._active_tab == _TAB_LETRA

    def set_tab(self, tab: str) -> None:
        normalized = str(tab or _TAB_COLA).lower()
        if normalized not in _VALID_TABS:
            normalized = _TAB_COLA
        self._active_tab = normalized
        _save_queue_prefs(tab=normalized)
        self._apply_tab_styles()
        self._letra_view.set_active_visibility(self._is_open and self._active_tab == _TAB_LETRA)
        if self._is_open and self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)
        try:
            self.update()
        except Exception:
            pass

    def toggle(self) -> None:
        self.set_open(not self._is_open)

    def set_open(self, open_state: bool) -> None:
        from ui.mobile import is_compact

        target = bool(open_state)
        self._is_open = target
        _save_queue_prefs(is_open=target)
        self._letra_view.set_active_visibility(target and self._active_tab == _TAB_LETRA)
        if target and self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)
        if callable(self._on_open_change):
            try:
                self._on_open_change(target)
            except Exception:
                pass

        # En modo compacto / móvil la cola se abre en un BottomSheet en lugar
        # del panel lateral de empuje de 340 px.
        if is_compact(self._page_ref):
            self._set_open_mobile_sheet(target)
            return

        self._open_gen += 1
        gen = self._open_gen
        if target:
            if self.visible and self.width == PLAYER_QUEUE_W and self._body_box.opacity == 1.0:
                return
            # Primero se monta en el árbol con ancho 0; la animación de entrada
            # parte del frame siguiente para interpolar ancho 0 -> PLAYER_QUEUE_W.
            self.width = 0
            self._body_box.opacity = 0.0
            self.visible = True
            try:
                self.update()
            except Exception:
                pass
            try:
                self._page_ref.run_task(self._reveal_open, gen)
            except Exception:
                self._apply_open_state()
        else:
            self.width = 0
            self._body_box.opacity = 0.0
            try:
                self.update()
            except Exception:
                pass
            try:
                self._page_ref.run_task(self._hide_after_close, gen)
            except Exception:
                self.visible = False
                self._release_hidden_controls()
                try:
                    self.update()
                except Exception:
                    pass

    def _set_open_mobile_sheet(self, target: bool) -> None:
        """Abre o cierra la cola/letra dentro de un ``ft.BottomSheet`` en modo compacto."""
        sheet = getattr(self, "_mobile_sheet", None)
        if not target:
            if sheet is not None:
                try:
                    sheet.open = False
                    safe_update(sheet)
                except Exception:
                    pass
                self._mobile_sheet = None
            return

        self._body_box.width = None
        self._body_box.expand = True
        self._body_box.opacity = 1.0
        sheet_h = 520
        try:
            raw_h = float(getattr(self._page_ref, "height", 0) or 0)
            if raw_h > 0:
                sheet_h = max(360, int(raw_h * 0.72))
        except (TypeError, ValueError):
            pass

        def _on_dismiss(_e=None) -> None:
            self._mobile_sheet = None
            if self._is_open:
                self._is_open = False
                self._letra_view.set_active_visibility(False)
                if callable(self._on_open_change):
                    try:
                        self._on_open_change(False)
                    except Exception:
                        pass

        from ui.components.surfaces import apply_surface_style, outer_margin
        from ui.theme import tokens as _tok

        sheet_body = ft.Container(
            content=self._body_box,
            height=sheet_h,
            bgcolor=BG_PANEL,
            padding=ft.Padding.only(bottom=SPACE_2),
        )
        apply_surface_style(sheet_body, kind="sheet", is_mobile=True)
        sheet = ft.BottomSheet(
            content=ft.SafeArea(
                avoid_intrusions_top=False,
                content=ft.Container(content=sheet_body, padding=outer_margin(sheet_body)),
            ),
            bgcolor=(
                ft.Colors.TRANSPARENT
                if (_tok.ACTIVE_SURFACE_STYLE == "floating" or _tok.ACTIVE_GLASS_EFFECT)
                else BG_PANEL
            ),
            dismissible=True,
            draggable=True,
            show_drag_handle=True,
            use_safe_area=True,
            scrollable=False,
            on_dismiss=_on_dismiss,
        )
        self._mobile_sheet = sheet
        try:
            self._page_ref.show_dialog(sheet)
        except Exception:
            sheet.open = True
            overlay = getattr(self._page_ref, "overlay", None)
            if isinstance(overlay, list) and sheet not in overlay:
                overlay.append(sheet)
            safe_update(self._page_ref)

    def set_compact_full(self, compact: bool, *, update: bool = True) -> None:
        """En ventanas estrechas el panel abierto ocupa todo el ancho disponible."""
        target = bool(compact)
        if target == self._compact_full and (
            (target and self._is_open and self.expand is True)
            or (not target and self.expand is None)
        ):
            return
        self._compact_full = target
        if self._is_open:
            if target:
                self.animate = None
                self.width = None
                self.expand = True
                self._body_box.width = None
                self._body_box.expand = True
                self._body_box.opacity = 1.0
            else:
                self.expand = None
                self.width = PLAYER_QUEUE_W
                self._body_box.expand = None
                self._body_box.width = PLAYER_QUEUE_W
                self.animate = (
                    None
                    if _is_reduce_motion()
                    else ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT)
                )
        else:
            self.expand = None
            self.width = 0
            self._body_box.expand = None
            self._body_box.width = PLAYER_QUEUE_W
        if update:
            safe_update(self)

    def _apply_open_state(self) -> None:
        if self._compact_full:
            self.width = None
            self.expand = True
            self._body_box.width = None
            self._body_box.expand = True
        else:
            self.expand = None
            self.width = PLAYER_QUEUE_W
            self._body_box.expand = None
            self._body_box.width = PLAYER_QUEUE_W
        self._body_box.opacity = 1.0
        try:
            self.update()
        except Exception:
            pass

    async def _reveal_open(self, gen: int) -> None:
        await asyncio.sleep(0.05)
        if gen != self._open_gen or not self._is_open:
            return
        self._apply_open_state()

    def _release_hidden_controls(self) -> None:
        """Vacía filas de cola y letra cuando el sidebar queda cerrado para liberar RAM en Flutter."""
        self._letra_view.release_controls()
        if self._list_view.controls:
            self._list_view.controls = []
        if self._history_list.controls:
            self._history_list.controls = []
        self._queue_dirty = True

    async def _hide_after_close(self, gen: int) -> None:
        await asyncio.sleep(MOTION_PANEL_MS / 1000)
        if gen != self._open_gen or self._is_open:
            return
        self.visible = False
        self._release_hidden_controls()
        try:
            self.update()
        except Exception:
            pass

    def _on_queue_section_change(self, e) -> None:
        self._queue_section = str(getattr(e.control, "value", "up_next") or "up_next")
        self._render_limit = QUEUE_RENDER_WINDOW
        self._queue_dirty = True
        self.refresh()

    def _on_show_more_click(self, _e=None) -> None:
        self._render_limit += QUEUE_RENDER_WINDOW
        self._queue_dirty = True
        self.refresh()

    def _on_reorder(self, e: ft.OnReorderEvent) -> None:
        old_idx = getattr(e, "old_index", None)
        new_idx = getattr(e, "new_index", None)
        if old_idx is None or new_idx is None:
            return
        base = self._up_next_offset
        self.player_bar.move_queue_item(base + int(old_idx), base + int(new_idx))

    def _build_row(
        self,
        queue_pos: int,
        item: PlayableTrack,
        is_current: bool,
        *,
        reorderable: bool = True,
        key_prefix: str = "",
    ) -> ft.Container:
        return build_queue_row(
            queue_pos,
            item,
            is_current,
            self.player_bar,
            reorderable=reorderable,
            key_prefix=key_prefix,
        )

    def _refresh_queue_view(self, *, update: bool = True) -> None:
        q = self.player_bar.queue
        items = q.ordered_tracks()
        cur = q.current
        cur_pos = int(getattr(q, "pos", -1))
        if cur is not None and not (0 <= cur_pos < len(items) and items[cur_pos] is cur):
            cur_pos = next((i for i, pt in enumerate(items) if pt is cur), -1)

        base_sig = (tuple(id(pt) for pt in items), cur_pos)
        if base_sig != self._last_queue_base_sig:
            self._last_queue_base_sig = base_sig

        ap_on = self.player_bar._effective_autoplay()
        set_icon_button_state(self._autoplay_btn, color=ACCENT if ap_on else TEXT_MUTED)
        self._autoplay_btn.icon_text.font_family = FONT_TEXT
        self._autoplay_btn.border = ft.Border.all(1, ACCENT if ap_on else BORDER_MUTED)
        self._autoplay_btn.tooltip = t("player.radio.on" if ap_on else "player.radio.off")
        radio_label = str(getattr(self.player_bar, "_active_radio_label", "") or "").strip()
        queue_sig = (base_sig, self._queue_section, ap_on, self._render_limit, radio_label)
        if not self._queue_dirty and queue_sig == self._last_queue_sig:
            return
        self._queue_dirty = False
        self._last_queue_sig = queue_sig

        self._count_txt.value = tn(
            "player.queue.track_count_one",
            "player.queue.track_count_other",
            len(items),
        )
        show_radio_badge = bool(radio_label and items)
        self._radio_badge.visible = show_radio_badge
        if show_radio_badge:
            self._radio_badge_txt.value = t("player.radio.badge", seed=radio_label)
        self._clear_btn.disabled = not items

        if not items:
            self._up_next_offset = 0
            self._render_limit = QUEUE_RENDER_WINDOW
            self._section_toggle_wrap.visible = False
            self._list_view.controls = []
            self._history_list.controls = []
            self._list_view.visible = False
            self._history_list.visible = False
            self._section_empty_box.visible = False
            self._empty_box.visible = True
            self._show_more_btn.visible = False
        else:
            self._row_gen += 1
            gen_prefix = f"p{self._row_gen}"
            self._empty_box.visible = False
            if cur is not None and cur_pos >= 0:
                self._section_toggle_wrap.visible = True
                self._up_next_offset = cur_pos + 1
                up_next = [
                    (idx, items[idx])
                    for idx in range(cur_pos + 1, len(items))
                ]
                history = [
                    (idx, items[idx])
                    for idx in range(cur_pos - 1, -1, -1)
                ]
            else:
                self._section_toggle_wrap.visible = False
                self._up_next_offset = 0
                up_next = list(enumerate(items))
                history = []

            show_history = self._queue_section == "history" and self._section_toggle_wrap.visible
            if show_history:
                self._list_view.controls = []
                self._list_view.visible = False
                visible_hist = history[:self._render_limit]
                remaining = max(0, len(history) - len(visible_hist))
                history_rows: list[ft.Control] = []
                for idx, pt in visible_hist:
                    row = self._build_row(
                        idx, pt, False, reorderable=False, key_prefix=f"{gen_prefix}_h"
                    )
                    row.opacity = 0.78
                    history_rows.append(row)
                self._history_list.controls = history_rows
                self._history_list.visible = bool(history_rows)
                self._section_empty_txt.value = t("player.queue.empty_history")
                self._section_empty_box.visible = not history_rows
            else:
                self._history_list.controls = []
                self._history_list.visible = False
                visible_next = up_next[:self._render_limit]
                remaining = max(0, len(up_next) - len(visible_next))
                self._list_view.controls = [
                    self._build_row(
                        idx, pt, False, reorderable=True, key_prefix=f"{gen_prefix}_n"
                    )
                    for idx, pt in visible_next
                ]
                self._list_view.visible = bool(visible_next)
                self._section_empty_txt.value = t("player.queue.empty_up_next")
                self._section_empty_box.visible = not visible_next
            self._show_more_btn.visible = remaining > 0
            if remaining > 0:
                self._show_more_txt.value = t("player.queue.show_more", n=remaining)

        if update:
            try:
                self.update()
            except Exception:
                pass

    def refresh(self) -> None:
        if not self._is_open or mini_view(self._page_ref) is not None:
            self._queue_dirty = True
            return
        if self._active_tab != _TAB_COLA:
            self._queue_dirty = True
            self._letra_view.refresh_track()
            return
        self._refresh_queue_view(update=True)
