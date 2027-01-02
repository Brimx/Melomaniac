"""ui/player/mini_panel.py — Pestañas del panel del mini reproductor: letra, cola y acciones.

Solo existe el contenido de la pestaña visible: al salir de ella se suelta.
"""

from __future__ import annotations

import math
import os

import flet as ft

from core.i18n import t
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import app_text, safe_update, spawn_task
from ui.player.lyrics_pane import LyricsPane
from ui.theme import tokens as _tok
from ui.theme.fonts import font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon

TABS = (
    ("letra", "player.tabs.lyrics"),
    ("cola", "player.tabs.queue"),
    ("acciones", "player.mini.actions"),
)


class MiniQueue:
    """Cola con filas de altura fija; solo existen las cercanas a lo visible.

    Así una cola larga abre igual de rápido que una corta.
    """

    def __init__(self, view) -> None:
        self.view = view
        self.selected = -1
        self._items: list = []
        self._ids: tuple | None = None
        self._current = -1
        self._first = 0
        self._visible = 9
        self._start = 0  # posición de la primera fila construida
        self._dragging = False
        self._buttons: dict[int, ft.Control] = {}
        self._titles: dict[int, ft.Text] = {}
        self._above = ft.Container(height=0)
        self._below = ft.Container(height=0)
        self.list = ft.ReorderableListView(
            header=self._above,
            footer=self._below,
            expand=True,
            item_extent=_tok.MINI_QUEUE_ROW_H,
            cache_extent=_tok.MINI_QUEUE_ROW_H * 4,
            show_default_drag_handles=False,
            padding=ft.Padding.symmetric(horizontal=_tok.SPACE_3),
            on_reorder=self._on_reorder,
            on_reorder_start=lambda _e: setattr(self, "_dragging", True),
            on_reorder_end=lambda _e: setattr(self, "_dragging", False),
            on_scroll=self._on_scroll,
            scroll_interval=80,
        )
        self._empty = ft.Container(
            alignment=ft.Alignment.CENTER,
            visible=False,
            content=app_text(t("player.mini.queue_empty"), size=_tok.FS_SM, color=_tok.TEXT_MUTED),
        )
        self.control = ft.Stack([self.list, self._empty], expand=True, fit=ft.StackFit.EXPAND)

    # ── pintado ────────────────────────────────────────────────────────

    def row(self, index: int) -> ft.Container | None:
        """Fila construida de la posición ``index``; ``None`` si está fuera de la ventana."""
        offset = index - self._start
        rows = self.list.controls
        return rows[offset] if 0 <= offset < len(rows) else None

    def sync(self, *, update: bool = True) -> None:
        queue = self.view.bar.queue
        items = queue.ordered_tracks()
        current = int(queue.pos) if queue.current is not None else -1
        ids = tuple(map(id, items))
        if ids != self._ids:
            first_time = self._ids is None and not self.list.controls
            self._items, self._ids, self._current = items, ids, current
            if first_time or self.selected < 0:
                self.selected = current
                self._first = max(0, current - 2)
            self.selected = min(max(self.selected, 0), len(items) - 1)
            self._first = min(self._first, max(0, len(items) - 1))
            self.list.visible = bool(items)
            self._empty.visible = not items
            self._fill(force=True)
        elif current != self._current:
            previous, self._current = self._current, current
            self.selected = current
            for index in (previous, current):
                self._repaint(index)
            self._reveal(current)
        else:
            return
        if update:
            safe_update(self.control)

    def _fill(self, *, force: bool = False) -> bool:
        """Lleva las filas construidas a lo visible; ``True`` si cambiaron.

        Los huecos de arriba y abajo miden lo que las filas que faltan, así que el
        desplazamiento es el de la cola entera.
        """
        count, ahead = len(self._items), _tok.MINI_QUEUE_AHEAD
        end = self._start + len(self.list.controls)
        near_top = self._start > 0 and self._first < self._start + ahead // 2
        near_bottom = end < count and self._first + self._visible > end - ahead // 2
        if not (force or near_top or near_bottom):
            return False
        low = max(0, self._first - ahead)
        high = min(count, self._first + self._visible + ahead)
        # Al desplazar se conservan las filas que siguen dentro; tras un cambio, ninguna.
        kept = {} if force else {i: self.row(i) for i in range(max(low, self._start), min(high, end))}
        for index in list(self._buttons):
            if index not in kept:
                self._forget(index)
        self.list.controls = [kept[i] if i in kept else self._row(i) for i in range(low, high)]
        self._start = low
        self._above.height = low * _tok.MINI_QUEUE_ROW_H
        self._below.height = (count - high) * _tok.MINI_QUEUE_ROW_H
        return True

    def _forget(self, index: int) -> None:
        self.view.forget_focus(self._buttons.pop(index, None))
        self._titles.pop(index, None)

    def _repaint(self, index: int) -> None:
        """Marca la pista actual sin sustituir la fila: perdería el foco del teclado."""
        row = self.row(index)
        if row is None:
            return
        self._titles[index].color = _tok.ACCENT if index == self._current else _tok.TEXT_PRIMARY
        self._buttons[index].tooltip = self._row_name(index)
        row.bgcolor = _tok.OVERLAY_14 if index == self.selected else None
        safe_update(row)

    def _row_text(self, index: int) -> tuple[str, str]:
        item = self._items[index]
        title = item.track.name or os.path.basename(item.path)
        artist = item.track.artist or t(
            "player.common.unknown_artist" if item.is_stream else "player.common.local_file"
        )
        return title, artist

    def _row_name(self, index: int) -> str:
        title, artist = self._row_text(index)
        key = "player.mini.queue_current" if index == self._current else "player.mini.queue_play"
        return t(key, title=title, artist=artist)

    def _row(self, index: int) -> ft.Control:
        track = self._items[index].track
        title, artist = self._row_text(index)
        side = _tok.MINI_QUEUE_THUMB
        heading = app_text(
            title, size=_tok.FS_SM, max_lines=1, no_wrap=True,
            color=_tok.ACCENT if index == self._current else _tok.TEXT_PRIMARY,
            font_family=font_family_for(title, "bold"), overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._titles[index] = heading
        label = ft.Row(
            [
                ft.Container(
                    width=side, height=side, bgcolor=_tok.SKELETON_DARK,
                    border_radius=_tok.RADIUS_ART, clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=_thumb_content_for(track.img_url, box=side, icon_size=15),
                ),
                ft.Column(
                    [
                        heading,
                        app_text(
                            artist, size=_tok.FS_META, color=_tok.TEXT_MUTED, max_lines=1,
                            no_wrap=True, font_family=font_family_for(artist),
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                    ],
                    spacing=0, expand=True, alignment=ft.MainAxisAlignment.CENTER,
                    horizontal_alignment=ft.CrossAxisAlignment.START,
                ),
            ],
            spacing=10,
        )
        button = self.view.text_button(
            label,
            lambda: self.view.bar.select_queue_index(index),
            height=_tok.MINI_QUEUE_ROW_H - _tok.SPACE_1,
            tooltip=self._row_name(index),
            on_focus=lambda: self._select(index),
        )
        button.expand = True
        self._buttons[index] = button
        handle = ft.ReorderableDragHandle(
            mouse_cursor=ft.MouseCursor.GRAB,
            content=ft.Container(
                width=_tok.MINI_BTN, height=_tok.MINI_BTN, alignment=ft.Alignment.CENTER,
                tooltip=t("player.mini.queue_move", title=title),
                content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=_tok.TEXT_MUTED),
            ),
        )
        remove = self.view.button(
            PIcons.X,
            t("player.mini.queue_remove", title=title),
            lambda: self.view.bar.remove_queue_index(index),
            size=13,
        )
        return ft.Container(
            height=_tok.MINI_QUEUE_ROW_H,
            bgcolor=_tok.OVERLAY_14 if index == self.selected else None,
            border_radius=_tok.RADIUS_SHARP,
            padding=ft.Padding.symmetric(vertical=2),
            content=ft.Row([button, handle, remove], spacing=0),
        )

    # ── desplazamiento y selección ─────────────────────────────────────

    def _on_scroll(self, e) -> None:
        row_h = _tok.MINI_QUEUE_ROW_H
        self._first = max(0, int((e.pixels or 0) // row_h))
        if e.viewport_dimension:
            self._visible = math.ceil(e.viewport_dimension / row_h)
        if not self._dragging and self._fill():
            safe_update(self.list)

    def _reveal(self, index: int) -> None:
        """Desplaza solo si la fila queda fuera de lo visible."""
        if index < 0 or self._first <= index < self._first + self._visible - 1:
            return
        self._first = max(0, index - 2)
        if self._fill():
            safe_update(self.list)
        self.scroll_to_first()

    def scroll_to_first(self) -> None:
        async def _scroll() -> None:
            try:
                await self.list.scroll_to(offset=self._first * _tok.MINI_QUEUE_ROW_H, duration=0)
            except (RuntimeError, TimeoutError):
                pass  # lista sustituida o sin montar

        run = getattr(self.view.page, "run_task", None)
        if callable(run):
            run(_scroll)

    def _select(self, index: int) -> None:
        if index == self.selected or not 0 <= index < len(self._items):
            return
        previous, self.selected = self.selected, index
        for i in (previous, index):
            row = self.row(i)
            if row is not None:
                row.bgcolor = _tok.OVERLAY_14 if i == index else None
                safe_update(row)

    def move_selection(self, step: int) -> None:
        if not self._items:
            return
        index = min(max(self.selected + step, 0), len(self._items) - 1)
        self._select(index)
        self._reveal(index)
        self.focus_selected()

    def focus_selected(self) -> None:
        button = self._buttons.get(self.selected)
        if button is not None:
            self.view.focus(button)

    def play_selected(self) -> None:
        if 0 <= self.selected < len(self._items):
            self.view.bar.select_queue_index(self.selected)

    def remove_selected(self) -> None:
        if 0 <= self.selected < len(self._items):
            self.view.bar.remove_queue_index(self.selected)
            self.focus_selected()

    def move_selected(self, step: int) -> None:
        old, new = self.selected, self.selected + step
        if 0 <= old < len(self._items) and 0 <= new < len(self._items):
            self.selected = new
            self.view.bar.move_queue_item(old, new)
            self._reveal(new)
            self.focus_selected()

    def _on_reorder(self, e) -> None:
        self._dragging = False
        if e.old_index is None or e.new_index is None or e.old_index == e.new_index:
            return
        # El cliente ya movió su fila: se replica aquí antes de repintar.
        rows = self.list.controls
        rows.insert(e.new_index, rows.pop(e.old_index))
        old, new = self._start + e.old_index, self._start + e.new_index
        self._ids = None
        if self.selected == old:
            self.selected = new
        self.view.bar.move_queue_item(old, new)
        self.sync()

    def dispose(self) -> None:
        for index in list(self._buttons):
            self._forget(index)


class MiniPanel:
    """Pestañas y contenido del panel. El estado (pestaña, ayuda) vive en ``ctl``."""

    def __init__(self, view) -> None:
        self.view = view
        self.tab = ""
        self.lyrics: LyricsPane | None = None
        self.queue: MiniQueue | None = None
        self._actions: ft.ListView | None = None
        self._actions_sig: tuple | None = None
        self._action_buttons: list = []
        self._focused_action = -1
        self.tab_buttons: dict[str, ft.Control] = {}
        self._tabs = ft.Container(
            height=_tok.MINI_TAB_H,
            margin=ft.Margin.symmetric(horizontal=_tok.SPACE_3),
            border=ft.Border.all(1, _tok.BORDER_MUTED),
            border_radius=_tok.RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        )
        self._body = ft.Container(expand=True)
        self.control = ft.Column([self._tabs, self._body], spacing=_tok.SPACE_1, expand=True)
        self.show(view.ctl.tab, update=False)

    # ── pestañas ───────────────────────────────────────────────────────

    def _build_tabs(self) -> None:
        for button in self.tab_buttons.values():
            self.view.forget_focus(button)
        self.tab_buttons = {}
        cells = []
        for key, label in TABS:
            selected = key == self.tab
            button = self.view.text_button(
                app_text(
                    t(label), size=_tok.FS_SM, max_lines=1,
                    color=_tok.TEXT_PRIMARY if selected else _tok.TEXT_MUTED,
                    font_family=font_family_for(t(label), "bold"),
                ),
                lambda key=key: self.view.ctl.open_panel(key),
                height=_tok.MINI_TAB_H - 2,
                bgcolor=_tok.OVERLAY_14 if selected else None,
                center=True,
            )
            self.tab_buttons[key] = button
            cells.append(ft.Semantics(selected=selected, content=button, expand=True))
        self._tabs.content = ft.Row(cells, spacing=0)

    def focused_tab(self) -> str:
        return next(
            (key for key, button in self.tab_buttons.items() if self.view.is_focused(button)), ""
        )

    def step_tab(self, step: int) -> None:
        keys = [key for key, _label in TABS]
        target = keys[(keys.index(self.focused_tab() or self.tab) + step) % len(keys)]
        self.view.ctl.open_panel(target)
        self.view.focus(self.tab_buttons[target])

    def show(self, tab: str, *, update: bool = True) -> None:
        """Suelta la pestaña anterior y construye ``tab``; llamar a ``activate`` al montar."""
        self._release()
        self.tab = tab
        self._build_tabs()
        if tab == "letra":
            self.lyrics = LyricsPane(self.view.page, self.view.bar)
            self.lyrics.visible = True
            self._body.content = ft.Container(
                self.lyrics, padding=ft.Padding.symmetric(horizontal=_tok.SPACE_3)
            )
        elif tab == "cola":
            self.queue = MiniQueue(self.view)
            self.queue.sync(update=False)
            self._body.content = self.queue.control
        else:
            self._actions = ft.ListView(
                expand=True, spacing=0, padding=ft.Padding.symmetric(horizontal=_tok.SPACE_3)
            )
            self._body.content = self._actions
            self._sync_actions(update=False)
        if update:
            safe_update(self.control)
            self.activate()

    def activate(self) -> None:
        """Lo que necesita los controles ya montados."""
        if self.lyrics is not None:
            self.lyrics.set_active_visibility(True)
        if self.queue is not None:
            self.queue.scroll_to_first()

    def refresh(self) -> None:
        if self.lyrics is not None:
            self.lyrics.refresh_track()
        elif self.queue is not None:
            self.queue.sync()
        elif self._actions is not None:
            self._sync_actions()

    # ── acciones ───────────────────────────────────────────────────────

    def _sync_actions(self, *, update: bool = True) -> None:
        bar, ctl = self.view.bar, self.view.ctl
        current = bar.queue.current
        signature = (
            id(current), bar.queue.pos, bar._is_current_favorite(), ctl.pin_help, ctl.pin_state,
        )
        if signature == self._actions_sig:
            return
        self._actions_sig = signature
        refocus = self._focused_action
        had_focus = any(self.view.is_focused(b) for b in self._action_buttons)
        for button in self._action_buttons:
            self.view.forget_focus(button)
        self._action_buttons = []
        if ctl.pin_help:
            self._actions.controls = self._pin_help()
        else:
            actions = [a for a in bar.build_active_track_actions() if a.visible]
            self._actions.controls = [self._action_row(i, a) for i, a in enumerate(actions)] or [
                app_text(t("player.mini.pick_in_app"), size=_tok.FS_SM, color=_tok.TEXT_MUTED)
            ]
        if update:
            safe_update(self._actions)
        if had_focus and 0 <= refocus < len(self._action_buttons):
            self.view.focus(self._action_buttons[refocus])

    def _action_row(self, index: int, action) -> ft.Control:
        color = _tok.ERROR_COL if action.danger else _tok.TEXT_PRIMARY
        cells = [
            app_icon(action.icon, size=16, color=color if action.danger else _tok.TEXT_MUTED),
            app_text(
                action.label, size=_tok.FS_SM, color=color, expand=True, max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS, font_family=font_family_for(action.label, "bold"),
            ),
        ]
        if action.opens_app:
            cells.append(
                app_text(
                    t("player.mini.opens_app"), size=_tok.FS_META, color=_tok.TEXT_MUTED,
                    font_family=mono_family("regular"),
                )
            )
        name = action.label
        if action.opens_app:
            name = f"{name} ({t('player.mini.opens_app')})"
        button = self.view.text_button(
            ft.Row(cells, spacing=_tok.SPACE_3),
            lambda: spawn_task(self.run_action(action)),
            height=_tok.MINI_ACTION_H,
            tooltip=name,
            on_focus=lambda: setattr(self, "_focused_action", index),
        )
        button.disabled = action.disabled
        self._action_buttons.append(button)
        return button

    async def run_action(self, action) -> None:
        """Las que abren una vista o un diálogo vuelven antes a la ventana principal."""
        if action.opens_app:
            await self.view.ctl.exit()
            if self.view.ctl.active:
                return
        if action.on_click is not None:
            action.on_click()
        # «Me gusta» y «Quitar de la cola» ya avisan; el resto puede no cambiar nada visible.
        if self.view.ctl.active:
            self.view.refresh()

    # ── primer plano en Wayland ────────────────────────────────────────

    def _pin_help(self) -> list[ft.Control]:
        ctl = self.view.ctl
        help_ = ctl.pin_instructions()

        def _text(value, **kwargs):
            kwargs.setdefault("size", _tok.FS_SM)
            kwargs.setdefault("color", _tok.TEXT_PRIMARY)
            return app_text(value, **kwargs)

        def _wide(glyph, label, on_click, *, color):
            button = self.view.text_button(
                ft.Row(
                    [app_icon(glyph, size=16, color=color), _text(label, color=color)],
                    spacing=_tok.SPACE_2, alignment=ft.MainAxisAlignment.CENTER,
                ),
                on_click,
                height=_tok.MINI_ACTION_H,
                tooltip=label,
            )
            self._action_buttons.append(button)
            return button

        rows: list[ft.Control] = [
            _wide(
                PIcons.ARROW_LEFT, t("player.mini.actions"), ctl.close_pin_help,
                color=_tok.TEXT_MUTED,
            ),
            _text(help_.text),
        ]
        if help_.rule:
            rows.append(_text(help_.where, color=_tok.TEXT_MUTED, size=_tok.FS_META))
            rows.append(
                ft.Container(
                    padding=_tok.SPACE_2,
                    bgcolor=_tok.BG_DEEP,
                    border=ft.Border.all(1, _tok.BORDER_MUTED),
                    border_radius=_tok.RADIUS_SHARP,
                    content=ft.Text(
                        help_.rule, size=_tok.FS_META, color=_tok.TEXT_PRIMARY,
                        font_family=mono_family("regular"), selectable=True,
                    ),
                )
            )
            rows.append(
                _wide(
                    PIcons.COPY, t("player.mini.copy"),
                    lambda: ctl.copy_rule(help_.rule), color=_tok.ACCENT,
                )
            )
        rows.append(_wide(PIcons.CHECK, t("player.mini.pin_done"), ctl.confirm_pin, color=_tok.ACCENT))
        return [ft.Container(height=_tok.SPACE_1), *rows]

    # ── ciclo de vida ──────────────────────────────────────────────────

    def _release(self) -> None:
        if self.lyrics is not None:
            self.lyrics.dispose()
            self.lyrics = None
        if self.queue is not None:
            self.queue.dispose()
            self.queue = None
        for button in self._action_buttons:
            self.view.forget_focus(button)
        self._action_buttons = []
        self._actions = None
        self._actions_sig = None
        self._body.content = None

    def dispose(self) -> None:
        for button in self.tab_buttons.values():
            self.view.forget_focus(button)
        self._release()
