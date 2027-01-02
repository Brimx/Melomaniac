"""ui/player/mini_window.py — Vista del mini reproductor: píldora, tarjeta, portada y panel.

No guarda estado de reproducción: lee de ``PlayerBar`` y le envía las órdenes.
Solo existe construido el tamaño visible. El contenido de las pestañas del panel
está en ``mini_panel``.
"""

from __future__ import annotations

import asyncio
import os

import flet as ft

from core.i18n import t
from core.playback import RepeatMode
from services import settings_store
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.widgets import (
    app_text,
    fmt_ms,
    safe_update,
    scaled_font_size,
    ui_scale_factor,
)
from ui.player.bar_layout import NeoVolumeFader
from ui.player.bar_visuals import ambient_gradient, load_ambient_pair
from ui.player.cover_art import extract_ambient_pair, resolve_local_cover
from ui.player.mini_panel import MiniPanel
from ui.player.scene_ambient import AmbientLayer, _blob_pngs
from ui.theme import tokens as _tok
from ui.theme.fonts import (
    FONT_PHOSPHOR,
    FONT_PHOSPHOR_FILL,
    font_family_for,
    mono_family,
)
from ui.theme.icons import PIcons, app_icon

_HOLE = None  # marcador de hueco en las filas de botones
_AMBIENT_CACHE_MAX = 64


def pick_layout(width: float, height: float) -> str:
    """La mayor disposición que cabe; ``line`` si ni siquiera cabe la píldora."""
    for name in ("panel", "cover", "card", "pill"):
        need_w, need_h = _tok.MINI_SIZES[name]
        if width >= need_w - 2 and height >= need_h - 2:
            return name
    return "line"


class MiniView:
    """Controles del mini sobre ``PlayerBar``. ``ctl`` es el controlador de la ventana."""

    is_mini_view = True

    def __init__(self, page, bar, ctl) -> None:
        self.page = page
        self.bar = bar
        self.ctl = ctl
        self.mode = ""
        self.scale = 1.0
        self._size = (0.0, 0.0)
        self._focused: set[int] = set()
        self._hovered = False
        self._scrubbing = False
        self._scrub_ms = 0
        self._track_width = 0.0
        self._notice = ""
        self._notice_error = False
        self._notice_task: asyncio.Task | None = None
        self._review: asyncio.Future | None = None
        self._review_seq = 0
        self._sig: tuple | None = None
        self._pos_sig: tuple | None = None
        self._ambient_url: str | None = None
        # Colores de las manchas: la luminancia de la escena, no la de la barra.
        self._scene_pairs: dict[str, tuple[str, str] | None] = {}
        self.panel: MiniPanel | None = None
        self._layer: AmbientLayer | None = None
        self._clear_refs()
        self._switcher = ft.AnimatedSwitcher(content=ft.Container(), reverse_duration=0)
        self._center = ft.Container(alignment=ft.Alignment.CENTER, content=self._switcher, left=0, top=0)
        self.root = ft.Container(
            content=ft.Stack(
                [self._center], expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE
            ),
        )

    def _clear_refs(self) -> None:
        self._title = self._artist = self._review_btn = None
        self._cover_box = None
        self._cover_size = 0
        self._play = self._prev = self._next = None
        self._shuffle = self._repeat = self._mute = self._fav = self._pin = None
        self._volume = self._wash = self._overlay = None
        self._more = None
        self._progress_fill = self._time_pos = self._time_dur = self._progress_sem = None

    # ── ciclo de vida ──────────────────────────────────────────────────

    def attach(self) -> None:
        self.bar._mini_view = self
        self.bar.subscribe(self.refresh)
        self.bar.subscribe_position(self.on_position)

    def detach(self) -> None:
        self.bar.unsubscribe(self.refresh)
        self.bar.unsubscribe_position(self.on_position)
        self.bar._mini_view = None
        self._scrubbing = False
        self._cancel_notice()
        # Con la app delante ya cabe el diálogo que esperaba.
        self._resolve_review(True)
        self._release_panel()
        self._clear_refs()
        self._switcher.content = ft.Container()
        self.mode = ""

    # ── disposición ────────────────────────────────────────────────────

    def layout(self, width: float, height: float, *, force: bool = False) -> None:
        """``width``×``height`` son los px de la ventana; se aplica la escala de interfaz."""
        self.scale = ui_scale_factor()
        avail = (width / self.scale, height / self.scale)
        mode = pick_layout(*avail)
        self.root.bgcolor = _tok.BG_DEEP if settings_store.get_high_contrast() else _tok.BG_PANEL
        center = self._center
        center.width, center.height = avail
        center.scale = (
            ft.Scale(scale=self.scale, alignment=ft.Alignment.TOP_LEFT)
            if abs(self.scale - 1.0) >= 0.005 else None
        )
        if force or mode != self.mode or (mode == "line" and avail != self._size):
            had_focus = self.has_focus
            self.mode, self._size = mode, avail
            self._build()
            self.refresh(update=False, force=True)
            safe_update(self.root)
            if self.panel is not None:
                self.panel.activate()
            if had_focus:
                self.focus_play()
        else:
            safe_update(self.root)
        self._size = avail

    @property
    def has_focus(self) -> bool:
        return bool(self._focused)

    def focus_play(self) -> None:
        # En la cola el foco va a la fila elegida: Intro la reproduce.
        if self.panel is not None and self.panel.queue is not None:
            self.panel.queue.focus_selected()
        # En Portada el foco dejaría los controles fijos sobre la carátula.
        elif self._play is not None and self.mode != "cover":
            self.focus(self._play)

    def focus(self, button) -> None:
        run = getattr(self.page, "run_task", None)
        if callable(run):
            run(self._focus, button)

    def is_focused(self, button) -> bool:
        return id(button) in self._focused

    def forget_focus(self, button) -> None:
        """Un control que se descarta no avisa de que pierde el foco."""
        self._focused.discard(id(button))

    @staticmethod
    async def _focus(button) -> None:
        try:
            await button.focus()
        except (RuntimeError, TimeoutError):
            pass  # sustituido o sin montar: el foco es solo una comodidad

    def _release_panel(self) -> None:
        if self.panel is not None:
            self.panel.dispose()
            self.panel = None
        if self._layer is not None:
            self._layer.set_motion(False)
            self._layer = None

    def _build(self) -> None:
        self._release_panel()
        self._clear_refs()
        self._focused.clear()
        self._sig = self._pos_sig = self._ambient_url = None
        self._hovered = False
        width, height = _tok.MINI_SIZES.get(self.mode, self._size)
        builder = {
            "panel": self._build_panel,
            "cover": self._build_cover,
            "card": self._build_card,
            "pill": self._build_pill,
        }.get(self.mode, self._build_line)
        body = builder(width, height)
        reduce = settings_store.get_reduce_motion()
        self._switcher.duration = 0 if reduce else _tok.MOTION_ENTER_MS
        high_contrast = settings_store.get_high_contrast()
        self._switcher.content = ft.Container(
            width=width,
            height=height,
            content=body,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            foreground_decoration=ft.BoxDecoration(
                border=ft.Border.all(
                    1, _tok.BORDER_CONTROL if high_contrast else _tok.BORDER_MUTED
                )
            ),
        )

    # ── piezas ─────────────────────────────────────────────────────────

    def _button(self, glyph, tooltip, on_click, *, size=16, box=None, color=None, content=None):
        box = box or _tok.MINI_BTN
        icon = content or app_icon(glyph, size=size, color=color or _tok.TEXT_MUTED)

        button = ft.IconButton(
            icon=icon,
            width=box,
            height=box,
            padding=0,
            tooltip=tooltip,
            on_click=lambda _e: on_click(),
            visual_density=ft.VisualDensity.STANDARD,
            size_constraints=ft.BoxConstraints(
                min_width=box, max_width=box, min_height=box, max_height=box
            ),
            style=ft.ButtonStyle(
                padding=0,
                shape=ft.RoundedRectangleBorder(radius=_tok.RADIUS_SHARP),
                side={
                    ft.ControlState.FOCUSED: ft.BorderSide(2, _tok.ACCENT),
                    ft.ControlState.DEFAULT: ft.BorderSide(0, ft.Colors.TRANSPARENT),
                },
                overlay_color={ft.ControlState.HOVERED: _tok.OVERLAY_14},
            ),
        )
        button.icon_text = icon
        return self._track(button)

    # Nombre público para los colaboradores del panel.
    button = _button

    def _track(self, button, on_focus=None):
        """Anota el foco: con él, Espacio e Intro son del botón y no del teclado global."""
        key = id(button)

        def _focus(_e):
            self._focused.add(key)
            self._sync_overlay()
            if on_focus is not None:
                on_focus()

        def _blur(_e):
            self._focused.discard(key)
            self._sync_overlay()

        button.on_focus = _focus
        button.on_blur = _blur
        return button

    def text_button(
        self, content, on_click, *, height, tooltip=None, bgcolor=None, center=False, on_focus=None
    ):
        button = ft.TextButton(
            content=content,
            height=height,
            tooltip=tooltip,
            on_click=lambda _e: on_click(),
            style=ft.ButtonStyle(
                padding=ft.Padding.symmetric(horizontal=_tok.SPACE_1),
                alignment=ft.Alignment.CENTER if center else ft.Alignment.CENTER_LEFT,
                visual_density=ft.VisualDensity.STANDARD,
                shape=ft.RoundedRectangleBorder(radius=_tok.RADIUS_SHARP),
                bgcolor=bgcolor,
                side={
                    ft.ControlState.FOCUSED: ft.BorderSide(2, _tok.ACCENT),
                    ft.ControlState.DEFAULT: ft.BorderSide(0, ft.Colors.TRANSPARENT),
                },
                overlay_color={ft.ControlState.HOVERED: _tok.OVERLAY_14},
            ),
        )
        return self._track(button, on_focus)

    def _drag(self, content: ft.Control, **kwargs) -> ft.WindowDragArea:
        return ft.WindowDragArea(content=content, maximizable=False, **kwargs)

    def _titles(self, color: str, muted: str) -> ft.Control:
        self._title = app_text(
            "", size=_tok.FS_BODY, color=color, max_lines=1, no_wrap=True,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._artist = app_text(
            "", size=_tok.FS_SM, color=muted, max_lines=1, no_wrap=True,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._artist._muted_color = muted
        self._review_btn = ft.TextButton(
            content=app_text(
                t("player.mini.review_btn"), size=_tok.FS_SM, color=_tok.ACCENT,
                max_lines=1, overflow=ft.TextOverflow.ELLIPSIS,
            ),
            height=18,
            visible=False,
            tooltip=t("player.mini.review_btn"),
            style=ft.ButtonStyle(
                padding=0,
                visual_density=ft.VisualDensity.COMPACT,
                shape=ft.RoundedRectangleBorder(radius=_tok.RADIUS_SHARP),
            ),
            on_click=lambda _e: self.ctl.request_exit(),
        )
        return self._drag(
            ft.Column(
                [self._title, self._artist, self._review_btn],
                spacing=0, tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.START,
            ),
            expand=True,
        )

    def _cover_image(self, size: int) -> ft.Container:
        self._cover_size = size
        self._cover_box = ft.Container(
            width=size,
            height=size,
            bgcolor=_tok.SKELETON_DARK,
            border_radius=_tok.RADIUS_ART,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for("", box=size),
        )
        return self._cover_box

    def _cover(self, size: int) -> ft.Control:
        """Carátula pequeña: lleva al tamaño Portada."""
        return self._button(
            "", t("player.mini.cover"), lambda: self.ctl.request_mode("cover"),
            box=size, content=self._cover_image(size),
        )

    def _transport(self, *, extras: bool, color: str, muted: str) -> list[ft.Control]:
        bar = self.bar
        self._prev = self._button(
            PIcons.SKIP_BACK, t("player.bar.previous_or_restart"), bar._on_prev_click,
            size=18, color=color,
        )
        self._play = self._button(
            PIcons.PLAY, t("player.mini.play"), bar._on_play_pause_click,
            box=_tok.MINI_PLAY_BTN, size=22, color=color,
        )
        self._next = self._button(
            PIcons.SKIP_FORWARD, t("player.bar.next"), bar._on_next_click,
            size=18, color=color,
        )
        row = [self._prev, self._play, self._next]
        if extras:
            self._shuffle = self._button(
                PIcons.SHUFFLE, t("player.bar.shuffle"), bar._on_shuffle_click, color=muted
            )
            self._repeat = self._button(
                PIcons.REPEAT, t("player.bar.repeat_off"), bar._on_repeat_click, color=muted
            )
            row = [self._shuffle, *row, self._repeat]
        return row

    def _favorite(self, color: str) -> ft.Control:
        self._fav = self._button(
            PIcons.HEART, t("player.bar.favorite_add"), self.bar._on_favorite_click, color=color
        )
        return self._fav

    def _mute_button(self, color: str) -> ft.Control:
        self._mute = self._button(
            PIcons.SPEAKER_HIGH, t("player.mini.mute"), self.bar._on_mute_click, color=color
        )
        return self._mute

    def _volume_row(self, color: str) -> list[ft.Control]:
        bar = self.bar
        self._volume = NeoVolumeFader(
            value=0.0 if bar._muted else bar._volume,
            width=_tok.MINI_VOLUME_W,
            on_change=lambda e: bar.set_volume_level(e.control.value),
            on_change_end=lambda e: bar.set_volume_level(e.control.value, persist=True),
        )
        return [
            self._mute_button(color),
            ft.Semantics(label=t("player.mini.volume"), content=self._volume),
        ]

    def _panel_button(self, glyph: str, key: str, tab: str, color: str) -> ft.Control:
        return self._button(glyph, t(key), lambda: self.ctl.open_panel(tab), color=color)

    def _more_button(self, color: str) -> ft.Control:
        self._more = self._panel_button(
            PIcons.DOTS_THREE_VERTICAL, "player.mini.more", "acciones", color
        )
        return self._more

    def _lyrics_queue_buttons(self, color: str) -> list[ft.Control]:
        return [
            self._panel_button(PIcons.QUOTES, "player.mini.open_lyrics", "letra", color),
            self._panel_button(PIcons.QUEUE, "player.mini.open_queue", "cola", color),
        ]

    def _pin_button(self, color: str) -> ft.Control:
        self._pin = self._button(
            PIcons.PUSH_PIN, t("player.mini.pin_on"), self.ctl.toggle_pin, color=color
        )
        return self._pin

    def _exit_button(self, color: str) -> ft.Control:
        return self._button(
            PIcons.CORNERS_OUT, t("player.mini.exit"), self.ctl.request_exit, color=color
        )

    def _size_button(self, mode: str, color: str) -> ft.Control:
        glyph, key = (
            (PIcons.CARET_DOWN, "player.mini.expand")
            if mode == "card" else (PIcons.CARET_UP, "player.mini.shrink")
        )
        return self._button(glyph, t(key), lambda: self.ctl.request_mode(mode), color=color)

    def _progress(self, *, edge: bool, width: float, track_color: str) -> ft.Control:
        height = _tok.MINI_EDGE_H if edge else _tok.MINI_PROGRESS_H
        self._track_width = width
        # Sobre el velo, el acento oscuro del tema claro apenas se distingue.
        on_scrim_light = self.mode == "cover" and _tok.is_light_theme()
        colors = (
            [_tok.MINI_ON_SCRIM_MUTED, _tok.MINI_ON_SCRIM, _tok.MINI_ON_SCRIM] if on_scrim_light
            else [_tok.ACCENT_DIM, _tok.ACCENT, _tok.ACCENT_HOVER]
        )
        self._progress_fill = ft.Container(
            width=0,
            height=height,
            bgcolor=colors[1],
            gradient=ft.LinearGradient(
                begin=ft.Alignment.CENTER_LEFT,
                end=ft.Alignment.CENTER_RIGHT,
                colors=colors,
                stops=[0.0, 0.65, 1.0],
            ),
            border_radius=_tok.RADIUS_NONE if edge else _tok.RADIUS_SHARP,
        )
        track = ft.Container(
            height=height,
            bgcolor=track_color,
            border_radius=_tok.RADIUS_NONE if edge else _tok.RADIUS_SHARP,
            alignment=ft.Alignment.CENTER_LEFT,
            content=self._progress_fill,
            on_size_change=self._on_track_size,
        )
        area = ft.Container(
            height=_tok.MINI_EDGE_HIT if edge else _tok.MINI_PROGRESS_HIT,
            bgcolor=ft.Colors.TRANSPARENT,
            content=ft.Column(
                [track],
                spacing=0,
                alignment=ft.MainAxisAlignment.END if edge else ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )
        self._progress_sem = ft.Semantics(
            label="",
            content=ft.GestureDetector(
                mouse_cursor=ft.MouseCursor.CLICK,
                on_tap_down=self._on_tap,
                on_horizontal_drag_start=self._on_scrub_start,
                on_horizontal_drag_update=self._on_scrub_update,
                on_horizontal_drag_end=self._on_scrub_end,
                content=area,
            ),
        )
        return self._progress_sem

    def _times(self, width: float, muted: str, track_color: str) -> ft.Control:
        def _time(align):
            return app_text(
                "0:00", size=_tok.FS_META, color=muted, font_family=mono_family("regular"),
                text_align=align, no_wrap=True,
            )

        self._time_pos = _time(ft.TextAlign.LEFT)
        self._time_dur = _time(ft.TextAlign.RIGHT)
        side = _tok.MINI_TIME_W + 6
        progress = self._progress(edge=False, width=width - side * 2 - _tok.SPACE_2 * 2,
                                  track_color=track_color)
        progress.expand = True
        return ft.Row(
            [
                ft.Container(content=self._time_pos, width=side),
                progress,
                ft.Container(content=self._time_dur, width=side,
                             alignment=ft.Alignment.CENTER_RIGHT),
            ],
            spacing=_tok.SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    def _background(self, *controls: ft.Control, ambient: bool) -> ft.Stack:
        """Fondo arrastrable, degradado de la portada y contenido."""
        layers: list[ft.Control] = [
            self._drag(
                ft.Container(bgcolor=ft.Colors.TRANSPARENT), left=0, top=0, right=0, bottom=0
            )
        ]
        if ambient and settings_store.get_scene_ambient_bg() and not settings_store.get_high_contrast():
            self._wash = ft.Container(
                left=0, top=0, right=0, bottom=0, ignore_interactions=True,
                animate_opacity=(
                    None if settings_store.get_reduce_motion()
                    else ft.Animation(_tok.MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT)
                ),
            )
            if not settings_store.get_reduce_motion():
                # Flutter interpola el degradado: cambia de color con un solo envío.
                self._wash.animate = ft.Animation(
                    _tok.MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT
                )
            layers.append(self._wash)
        return ft.Stack([*layers, *controls], expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE)

    @staticmethod
    def _row(controls, **kwargs) -> ft.Row:
        kwargs.setdefault("spacing", 0)
        kwargs.setdefault("vertical_alignment", ft.CrossAxisAlignment.CENTER)
        return ft.Row(
            [ft.Container(width=_tok.MINI_BTN) if c is _HOLE else c for c in controls], **kwargs
        )

    # ── disposiciones ──────────────────────────────────────────────────

    def _build_pill(self, width: float, _height: float) -> ft.Control:
        muted = _tok.TEXT_MUTED
        row = self._row(
            [
                self._cover(_tok.MINI_COVER_PILL),
                ft.Container(width=10),
                self._titles(_tok.TEXT_PRIMARY, muted),
                ft.Container(width=_tok.SPACE_1),
                *self._transport(extras=False, color=_tok.TEXT_PRIMARY, muted=muted),
                self._more_button(muted),
                self._size_button("card", muted),
                self._exit_button(muted),
            ]
        )
        progress = self._progress(edge=True, width=width, track_color=_tok.BORDER_MUTED)
        return self._background(
            ft.Container(
                content=row, left=8, right=8, top=0, bottom=0, alignment=ft.Alignment.CENTER
            ),
            ft.Container(content=progress, left=0, right=0, bottom=0),
            ambient=True,
        )

    def _build_card(self, width: float, _height: float) -> ft.Control:
        muted = _tok.TEXT_MUTED
        head = ft.Container(
            height=_tok.MINI_COVER_CARD,
            content=self._row(
                [
                    self._cover(_tok.MINI_COVER_CARD),
                    ft.Container(width=10),
                    self._titles(_tok.TEXT_PRIMARY, muted),
                    self._favorite(muted),
                    self._more_button(muted),
                    self._pin_button(muted),
                    self._size_button("pill", muted),
                    self._exit_button(muted),
                ]
            ),
        )
        times = self._times(width - 24, muted, _tok.BORDER_MUTED)
        transport = self._transport(extras=True, color=_tok.TEXT_PRIMARY, muted=muted)
        controls = self._row(
            [
                self._row(self._lyrics_queue_buttons(muted), expand=True),
                self._row(transport, tight=True),
                self._row(
                    self._volume_row(muted), expand=True, alignment=ft.MainAxisAlignment.END
                ),
            ]
        )
        column = ft.Column(
            [head, times, controls], spacing=0, alignment=ft.MainAxisAlignment.SPACE_BETWEEN
        )
        return self._background(
            ft.Container(
                content=column, left=12, right=12, top=10, bottom=6,
            ),
            ambient=True,
        )

    def _build_cover(self, width: float, height: float) -> ft.Control:
        on, muted = _tok.MINI_ON_SCRIM, _tok.MINI_ON_SCRIM_MUTED
        high_contrast = settings_store.get_high_contrast()
        track_color = ft.Colors.with_opacity(0.3, on)
        # La carátula grande es zona de arrastre, no un botón.
        cover_area = self._drag(self._cover_image(int(width)), left=0, top=0)
        head = self._row(
            [self._titles(on, muted), self._favorite(muted), self._more_button(muted)]
        )
        times = self._times(width - 24, muted, track_color)
        transport = self._row(
            self._transport(extras=True, color=on, muted=muted),
            alignment=ft.MainAxisAlignment.CENTER,
        )
        scrim = ft.Container(
            left=0, right=0, bottom=0,
            padding=ft.Padding.only(left=12, right=12, top=8 if high_contrast else 44, bottom=8),
            gradient=ft.LinearGradient(
                begin=ft.Alignment.TOP_CENTER,
                end=ft.Alignment.BOTTOM_CENTER,
                colors=(
                    [_tok.MINI_SCRIM, _tok.MINI_SCRIM, _tok.MINI_SCRIM] if high_contrast
                    else [ft.Colors.TRANSPARENT, _tok.MINI_SCRIM_SOFT, _tok.MINI_SCRIM]
                ),
                stops=[0.0, 0.38, 1.0],
            ),
            content=ft.Column([head, times, transport], spacing=0, tight=True),
        )

        def _chip(controls, **pos):
            return ft.Container(
                content=self._row(controls, tight=True),
                bgcolor=_tok.MINI_SCRIM if high_contrast else _tok.MINI_SCRIM_SOFT,
                border_radius=_tok.RADIUS_SHARP,
                padding=2,
                top=8,
                **pos,
            )

        self._overlay = ft.Stack(
            [
                scrim,
                _chip(
                    [self._exit_button(muted), self._pin_button(muted),
                     self._size_button("back", muted)],
                    left=8,
                ),
                _chip(
                    [*self._lyrics_queue_buttons(muted), self._mute_button(muted)], right=8
                ),
            ],
            left=0, top=0, width=width, height=height,
            animate_opacity=(
                None if settings_store.get_reduce_motion()
                else ft.Animation(_tok.MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
            ),
        )
        return ft.Container(
            on_hover=self._on_cover_hover,
            content=self._background(cover_area, self._overlay, ambient=False),
        )

    def _build_panel(self, width: float, height: float) -> ft.Control:
        muted = _tok.TEXT_MUTED
        head = ft.Container(
            padding=ft.Padding.only(left=12, right=12, top=10, bottom=4),
            content=self._row(
                [
                    self._cover(_tok.MINI_COVER_PANEL),
                    ft.Container(width=10),
                    self._titles(_tok.TEXT_PRIMARY, muted),
                    self._favorite(muted),
                    self._pin_button(muted),
                    self._button(
                        PIcons.CARET_DOWN, t("player.mini.close_panel"),
                        lambda: self.ctl.request_mode("back"), color=muted,
                    ),
                    self._exit_button(muted),
                ]
            ),
        )
        transport = self._transport(extras=True, color=_tok.TEXT_PRIMARY, muted=muted)
        footer = ft.Container(
            padding=ft.Padding.only(left=12, right=12, bottom=6),
            content=ft.Column(
                [
                    self._times(width - 24, muted, _tok.BORDER_MUTED),
                    self._row(
                        [
                            ft.Container(expand=True),
                            self._row(transport, tight=True),
                            self._row(
                                self._volume_row(muted), expand=True,
                                alignment=ft.MainAxisAlignment.END,
                            ),
                        ]
                    ),
                ],
                spacing=0, tight=True,
            ),
        )
        self.panel = MiniPanel(self)
        column = ft.Column([head, self.panel.control, footer], spacing=_tok.SPACE_1)
        # En tema claro no hay manchas, como en «Reproduciendo»: queda el degradado.
        light = _tok.is_light_theme()
        layers: list[ft.Control] = []
        if (
            not light
            and settings_store.get_scene_ambient_bg()
            and not settings_store.get_high_contrast()
        ):
            self._layer = AmbientLayer()
            self._layer.layout(width, height, update=False)
            layers.append(
                ft.Container(
                    self._layer.stack, left=0, top=0, right=0, bottom=0, ignore_interactions=True
                )
            )
        layers.append(ft.Container(content=column, left=0, top=0, right=0, bottom=0))
        return ft.Container(
            on_hover=self._on_panel_hover,
            content=self._background(*layers, ambient=light),
        )

    def _on_panel_hover(self, e) -> None:
        self.set_drift(e.data is True or e.data == "true")

    def set_drift(self, active: bool) -> None:
        """La luz del panel solo se mueve con el puntero encima."""
        if self._layer is not None:
            self._layer.set_motion(
                active and self._layer.stack.visible and not settings_store.get_reduce_motion()
            )

    def show_tab(self) -> None:
        panel = self.panel
        if panel is None:
            return
        from_tabs = bool(panel.focused_tab())
        panel.show(self.ctl.tab)
        if panel.queue is not None:
            panel.queue.focus_selected()
        elif from_tabs:  # el botón se redibujó: el foco sigue en la pestaña
            self.focus(panel.tab_buttons[self.ctl.tab])

    def _build_line(self, width: float, height: float) -> ft.Control:
        """Ventana impuesta donde no cabe la píldora: entran los controles por prioridad."""
        muted = _tok.TEXT_MUTED
        side = max(24, min(_tok.MINI_COVER_PILL, int(height) - 16))
        room = width - 16 - _tok.MINI_PLAY_BTN
        keep: set[str] = set()
        for name, need in (
            ("next", _tok.MINI_BTN), ("exit", _tok.MINI_BTN), ("title", 110),
            ("cover", side + 10), ("prev", _tok.MINI_BTN), ("more", _tok.MINI_BTN),
        ):
            if room >= need:
                keep.add(name)
                room -= need
        bar = self.bar
        self._play = self._button(
            PIcons.PLAY, t("player.mini.play"), bar._on_play_pause_click,
            box=_tok.MINI_PLAY_BTN, size=22, color=_tok.TEXT_PRIMARY,
        )
        row: list[ft.Control] = []
        if "cover" in keep:
            row += [self._cover(side), ft.Container(width=10)]
        if "title" in keep:
            row.append(self._titles(_tok.TEXT_PRIMARY, muted))
            self._artist.visible = height >= 48
        if "prev" in keep:
            self._prev = self._button(
                PIcons.SKIP_BACK, t("player.bar.previous_or_restart"), bar._on_prev_click,
                size=18, color=_tok.TEXT_PRIMARY,
            )
            row.append(self._prev)
        row.append(self._play)
        if "next" in keep:
            self._next = self._button(
                PIcons.SKIP_FORWARD, t("player.bar.next"), bar._on_next_click,
                size=18, color=_tok.TEXT_PRIMARY,
            )
            row.append(self._next)
        if "more" in keep:
            row.append(self._more_button(muted))
        if "exit" in keep:
            row.append(self._exit_button(muted))
        return self._background(
            ft.Container(
                content=self._row(row, alignment=ft.MainAxisAlignment.CENTER),
                left=8 if width >= 52 else 0, right=8 if width >= 52 else 0, top=0, bottom=0,
                alignment=ft.Alignment.CENTER,
            ),
            ambient=True,
        )

    # ── estado ─────────────────────────────────────────────────────────

    def _set_icon(self, button, *, glyph=None, color=None, fill=False, tooltip=None) -> None:
        icon = button.icon_text
        if glyph is not None:
            icon.value = glyph
        if color is not None:
            icon.color = color
        icon.font_family = FONT_PHOSPHOR_FILL if fill else FONT_PHOSPHOR
        if tooltip is not None:
            button.tooltip = tooltip

    def refresh(self, *, update: bool = True, force: bool = False) -> None:
        """Pinta el estado de la barra; no hace nada si no ha cambiado."""
        if not self.mode:
            return
        bar = self.bar
        if self.panel is not None:
            self.panel.refresh()
        if self._review is not None and bar._stream_req_seq != self._review_seq:
            self._resolve_review(False)
        cur = bar.queue.current
        track = cur.track if cur is not None else None
        review = self._review is not None
        resolving = cur is not None and bar.resolution_pending and bar.wants_playback
        if track is None:
            title, artist = t("player.mini.no_playback"), t("player.mini.pick_in_app")
            img_url = ""
        else:
            title = track.name or os.path.basename(cur.path)
            artist = track.artist or t(
                "player.common.unknown_artist" if cur.is_stream else "player.common.local_file"
            )
            img_url = track.img_url or ""
        if resolving:
            artist = t("player.bar.resolving_audio")
        if self._notice:
            artist = self._notice
        if review:
            title = t("player.mini.review")
        sig = (
            title, artist, img_url, review, bool(self._notice), self._notice_error,
            bar.wants_playback, bool(bar.queue.order), bar.queue.shuffle, bar.queue.repeat,
            bar._muted, bar._volume, bar._is_current_favorite(), self.ctl.pinned,
            self.ctl.pin_state,
        )
        if sig == self._sig and not force:
            return
        self._sig = sig
        (*_, playing, has_queue, shuffle, repeat, muted, volume, favorite, _pinned, pin) = sig
        on_scrim = self.mode == "cover"
        idle = _tok.MINI_ON_SCRIM_MUTED if on_scrim else _tok.TEXT_MUTED
        # En tema claro el acento es oscuro: sobre el velo no se leería.
        active = _tok.MINI_ON_SCRIM if on_scrim and _tok.is_light_theme() else _tok.ACCENT

        if self._title is not None:
            self._title.value = title
            self._title.tooltip = title
            self._title.font_family = font_family_for(title, "bold")
            # El aviso de versión es más largo que un título corriente: va algo menor.
            self._title.size = scaled_font_size(_tok.FS_SM if review else _tok.FS_BODY)
            self._artist.value = artist
            self._artist.tooltip = artist
            self._artist.font_family = font_family_for(artist)
            self._artist.color = (
                _tok.ERROR_COL if self._notice and self._notice_error
                else self._artist._muted_color
            )
            if self.mode != "line" or self._size[1] >= 48:
                self._artist.visible = not review
            self._review_btn.visible = review
            # En la píldora el aviso de versión necesita el sitio de anterior y siguiente.
            if self.mode == "pill":
                self._prev.visible = self._next.visible = not review
        # Sin pista o eligiendo versión, el texto necesita el sitio de «Me gusta».
        if self._fav is not None:
            self._fav.visible = track is not None and not review
        if self._cover_box is not None:
            update_thumb_content(self._cover_box, img_url, box=self._cover_size)
        self._set_icon(
            self._play,
            glyph=PIcons.PAUSE if playing else PIcons.PLAY,
            color=active, fill=True,
            tooltip=t("player.mini.pause" if playing else "player.mini.play"),
        )
        for button in (self._play, self._prev, self._next, self._shuffle, self._repeat, self._fav):
            if button is None:
                continue
            enabled = has_queue if button is not self._fav else cur is not None
            button.disabled = not enabled
            button.opacity = 1.0 if enabled else _tok.DISABLED_OPACITY
        if self._shuffle is not None:
            self._set_icon(
                self._shuffle, color=active if shuffle else idle, fill=shuffle,
                tooltip=t("player.bar.shuffle_on" if shuffle else "player.bar.shuffle_off"),
            )
        if self._repeat is not None:
            on = repeat is not RepeatMode.OFF
            one = repeat is RepeatMode.ONE
            self._set_icon(
                self._repeat,
                glyph=PIcons.REPEAT_ONCE if one else PIcons.REPEAT,
                color=active if on else idle, fill=on,
                tooltip=t(f"player.bar.repeat_{repeat.name.lower()}"),
            )
        if self._fav is not None:
            self._set_icon(
                self._fav, color=active if favorite else idle, fill=favorite,
                tooltip=t("player.bar.favorite_remove" if favorite else "player.bar.favorite_add"),
            )
        if self._mute is not None:
            silent = muted or volume <= 0.0
            self._set_icon(
                self._mute,
                glyph=(
                    PIcons.SPEAKER_SLASH if silent
                    else PIcons.SPEAKER_LOW if volume < 0.5 else PIcons.SPEAKER_HIGH
                ),
                color=active if muted else idle,
                tooltip=t("player.mini.unmute" if muted else "player.mini.mute"),
            )
        if self._volume is not None:
            self._volume.value = 0.0 if muted else volume
        if self._pin is not None:
            # «help» y «manual» (Wayland): la app no puede fijarse y nunca se muestra activado.
            self._set_icon(
                self._pin,
                glyph=PIcons.PUSH_PIN_SLASH if pin == "help" else PIcons.PUSH_PIN,
                color=active if pin == "on" else idle, fill=pin == "on",
                tooltip=t(f"player.mini.pin_{'unavailable' if pin == 'help' else pin}"),
            )
        self._apply_ambient(img_url, has_track=track is not None)
        self._draw_progress(
            self._scrub_ms if self._scrubbing else bar.position_ms, bar.duration_ms, update=False
        )
        self._sync_overlay(update=False)
        if update:
            safe_update(self.root)

    def _apply_ambient(self, img_url: str, *, has_track: bool) -> None:
        if self._layer is not None:
            self._apply_layer(img_url if has_track else "")
        wash = self._wash
        if wash is None:
            return
        if not has_track:
            wash.opacity = 0.0
            self._ambient_url = None
            return
        wash.opacity = 1.0 if self.bar.is_playing else 0.45
        if img_url == self._ambient_url:
            return
        self._ambient_url = img_url
        cache = self.bar._ambient_cache
        run = getattr(self.page, "run_task", None)
        # Mientras se leen los colores se conservan los anteriores: sin destello intermedio.
        if wash.gradient is None or not img_url or img_url in cache or not callable(run):
            wash.gradient = ambient_gradient(cache.get(img_url))
        if img_url and img_url not in cache and callable(run):
            run(self._load_ambient, img_url)

    async def _load_ambient(self, img_url: str) -> None:
        resolved, pair = await asyncio.to_thread(load_ambient_pair, img_url)
        if resolved:
            self.bar._ambient_cache[img_url] = pair
        if self._wash is not None and self._ambient_url == img_url:
            self._wash.gradient = ambient_gradient(pair)
            safe_update(self._wash)

    def _apply_layer(self, img_url: str) -> None:
        if img_url == self._ambient_url:
            return
        self._ambient_url = img_url
        run = getattr(self.page, "run_task", None)
        if img_url and img_url not in self._scene_pairs and callable(run):
            run(self._load_layer, img_url)
        else:
            self._paint_layer(self._scene_pairs.get(img_url), publish=False)

    def _paint_layer(self, pair: tuple[str, str] | None, *, publish: bool = True) -> None:
        layer = self._layer
        layer.stack.visible = pair is not None
        if pair is None:
            layer.set_motion(False)
            layer.clear()
        else:
            reduce = settings_store.get_reduce_motion()
            layer.set_colors(pair, fade_ms=0 if reduce else _tok.MOTION_AMBIENT_FADE_MS)
        if publish:
            safe_update(layer.stack)

    async def _load_layer(self, img_url: str) -> None:
        def _colors() -> tuple[bool, tuple[str, str] | None]:
            path = resolve_local_cover(img_url)
            if path is None:
                return False, None
            pair = extract_ambient_pair(path)
            if pair is not None:
                _blob_pngs(pair)  # las manchas se generan fuera del bucle de UI
            return True, pair

        resolved, pair = await asyncio.to_thread(_colors)
        if resolved:
            if len(self._scene_pairs) >= _AMBIENT_CACHE_MAX:
                self._scene_pairs.pop(next(iter(self._scene_pairs)))
            self._scene_pairs[img_url] = pair
        if self._layer is not None and self._ambient_url == img_url:
            self._paint_layer(pair)

    # ── portada: controles bajo demanda ────────────────────────────────

    def _on_cover_hover(self, e) -> None:
        self._hovered = e.data is True or e.data == "true"
        self._sync_overlay()

    def _sync_overlay(self, *, update: bool = True) -> None:
        overlay = self._overlay
        if overlay is None:
            return
        show = (
            self._hovered
            or self.has_focus
            or not self.bar.wants_playback
            or self._review is not None
            or bool(self._notice)
            or settings_store.get_high_contrast()
        )
        opacity = 1.0 if show else 0.0
        if overlay.opacity != opacity:
            overlay.opacity = opacity
            if update:
                safe_update(overlay)

    # ── progreso ───────────────────────────────────────────────────────

    def on_position(self, pos_ms: int, dur_ms: int) -> None:
        if not self._scrubbing:
            self._draw_progress(pos_ms, dur_ms)

    def _draw_progress(self, pos_ms: int, dur_ms: int, *, update: bool = True) -> None:
        fill = self._progress_fill
        if fill is None:
            return
        if self.bar.queue.current is None:
            pos_ms = dur_ms = 0
        frac = max(0.0, min(1.0, pos_ms / dur_ms)) if dur_ms > 0 else 0.0
        width = round(frac * self._track_width, 1)
        elapsed = fmt_ms(pos_ms)
        left = f"−{fmt_ms(max(0, dur_ms - pos_ms))}" if dur_ms > 0 else "0:00"
        sig = (width, elapsed, left)
        if sig == self._pos_sig:
            return
        self._pos_sig = sig
        fill.width = width
        changed = [fill]
        if self._time_pos is not None:
            self._time_pos.value = elapsed
            self._time_dur.value = left
            changed += [self._time_pos, self._time_dur]
        self._progress_sem.label = t("player.mini.progress", pos=elapsed, dur=fmt_ms(dur_ms))
        if update:
            for control in changed:
                safe_update(control)

    def _on_track_size(self, e) -> None:
        width = float(e.width or 0.0)
        if width > 0 and width != self._track_width:
            self._track_width = width
            self._pos_sig = None
            self._draw_progress(
                self._scrub_ms if self._scrubbing else self.bar.position_ms, self.bar.duration_ms
            )

    def _event_ms(self, e) -> int:
        x = float(getattr(getattr(e, "local_position", None), "x", 0.0) or 0.0)
        if self.bar.duration_ms <= 0 or self._track_width <= 0:
            return 0
        return int(max(0.0, min(1.0, x / self._track_width)) * self.bar.duration_ms)

    def _on_tap(self, e) -> None:
        if self.bar.queue.current is not None and self.bar.duration_ms > 0:
            self.bar.seek_to(self._event_ms(e))

    def _on_scrub_start(self, _e) -> None:
        if self.bar.queue.current is not None and self.bar.duration_ms > 0:
            self._scrubbing = True
            self._scrub_ms = self.bar.position_ms

    def _on_scrub_update(self, e) -> None:
        if self._scrubbing:
            self._scrub_ms = self._event_ms(e)
            self._draw_progress(self._scrub_ms, self.bar.duration_ms)

    def _on_scrub_end(self, _e) -> None:
        if self._scrubbing:
            self._scrubbing = False
            self.bar.seek_to(self._scrub_ms)

    def cancel_scrub(self) -> None:
        """Empieza otra reproducción: el arrastre a la anterior no aplica."""
        if self._scrubbing:
            self._scrubbing = False
            self._pos_sig = None
            self.bar._last_notified_pos = (-1, -1)

    # ── avisos y elección de versión ───────────────────────────────────

    def show_notice(self, message: str, kind: str = "info") -> None:
        """Aviso breve en la línea del artista."""
        self._cancel_notice()
        self._notice = str(message)
        self._notice_error = kind in ("error", "err")
        try:
            self._notice_task = asyncio.get_running_loop().create_task(self._expire_notice())
        except RuntimeError:
            self._notice_task = None
        self.refresh()

    async def _expire_notice(self) -> None:
        await asyncio.sleep(_tok.MINI_NOTICE_MS / 1000)
        self._notice = ""
        self.refresh()

    def _cancel_notice(self) -> None:
        if self._notice_task is not None and not self._notice_task.done():
            self._notice_task.cancel()
        self._notice_task = None
        self._notice = ""

    async def ask_review(self) -> bool:
        """Espera a que el usuario vuelva a la app para elegir versión.

        ``False`` si otra reproducción dejó la pregunta sin efecto.
        """
        self._resolve_review(False)
        future: asyncio.Future = asyncio.get_running_loop().create_future()
        self._review = future
        self._review_seq = self.bar._stream_req_seq
        self.refresh()
        return await future

    def _resolve_review(self, value: bool) -> None:
        future, self._review = self._review, None
        if future is not None and not future.done():
            future.set_result(value)
