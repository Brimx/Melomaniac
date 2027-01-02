"""
ui/player/now_playing_scene.py — Escena ampliada «Reproduciendo»
═══════════════════════════════════════════════════════════════════════
Vista a pantalla completa sobre ``page.overlay`` abierta al pulsar la
miniatura de ``PlayerBar``:
- Ambiente OLED: Pillow extrae hasta 4 dominantes fuera del bucle, elige los 2
  de mayor separación tonal y aplica el tope OLED una sola vez. Tres manchas
  pre-renderizadas (2 colores y su mezcla) derivan muy despacio con animación
  implícita; quietas al cerrar, pausar, perder el foco o con ``reduce_motion``.
- Disco de vinilo dividido en capa estática de surcos + capa giratoria
  vectorial (``VinylDisc`` compartido con ``PlayerBar``) movida por ``MotionDriver``.
- Columna derecha compartiendo ``Cola`` (``build_queue_row``) y ``Letra``
  (``LyricsPane``).
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import flet as ft

from core.i18n import t, tn
from core.playback import PlayableTrack, RepeatMode
from engine.covers import upscale_cover_url
from engine.parsers import local_cover_data_uri
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.widgets import (
    apply_paper_relief,
    app_text,
    empty_state,
    explicit_badge,
    safe_update,
    section_label,
    sync_explicit_badge,
)
from ui.player.bar_layout import VinylDisc as _VinylDisc
from ui.player.cover_art import (
    cap_oled_luminance,
)
from ui.player.player_queue import (
    LyricsPane,
    QUEUE_RENDER_WINDOW,
    QUEUE_ROW_H,
    _TAB_COLA,
    _TAB_LETRA,
    _VALID_TABS,
    _load_queue_prefs,
)
from ui.theme.fonts import (
    FONT_HEADLINE_BOLD,
    FONT_PHOSPHOR,
    FONT_PHOSPHOR_FILL,
    FONT_TEXT,
    font_family_for,
    mono_family,
)
from ui.theme.icons import PIcons, app_icon, app_icon_button, set_icon_button_state
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_DEEP,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    FS_META,
    FS_SM,
    AMBIENT_ASCII_ALPHA,
    MOTION_ENTER_MS,
    MOTION_EXIT_MS,
    MOTION_HOVER_MS,
    MOTION_PANEL_MS,
    PAPER_BG,
    PLAYER_PROGRESS_ANIM_MS,
    PLAYER_PROGRESS_H,
    RADIUS_PILL,
    RADIUS_SHARP,
    RADIUS_SM,
    SCENE_COMPACT_MAX_W,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_5,
    SPACE_7,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.player import scene_ambient, scene_panel, scene_actions, scene_transport
from ui.player.scene_metrics import (
    _COVER_SIZE,
    _COVER_FRAME_PAD,
    _COVER_ART_SIZE,
    _DISC_SIZE,
    _DISC_PEEK,
    _LEFT_COL_W,
    _RIGHT_COL_W,
    _BODY_PAD_X,
    _MINI_COVER_SIZE,
)
from ui.player import scene_lifecycle

_ASCII_OLED_COLOR = cap_oled_luminance((200, 200, 200))


def _display_cover_src(img_url: str, audio_path: str = "") -> str:
    """Fuente inmediata de la portada a resolución de la escena sin bloquear UI.

    - URL de CDN de Google: se sube a ``=s1000`` con ``upscale_cover_url``.
    - data URI local: se muestra el existente de inmediato y ``refresh()``
      despacha ``local_cover_data_uri`` en segundo plano.
    - Ruta local o asset: se devuelve tal cual.
    """
    return upscale_cover_url((img_url or "").strip())


class NowPlayingScene(ft.Container):
    """Escena a pantalla completa con ambiente OLED, vinilo y Cola/Letra."""

    def __init__(self, page: ft.Page, player_bar: Any) -> None:
        self._page_ref = page
        self.player_bar = player_bar
        self._is_open = False
        self._window_focused = True
        self._disposed = False
        self._open_gen = 0
        self._amb_gen = 0
        self._right_gen = 0
        self._tab_gen = 0
        self._last_cover_url: str | None = None
        self._amb_active_pair: tuple[str, str] | None = None
        self._amb_cache: dict[str, tuple[str, str] | None] = {}
        self._blur_cache: dict[str, bytes | None] = {}
        self._ascii_cache: dict[str, str | None] = {}
        self._rendered_cover_url: str | None = None
        self._needs_refresh = False
        self._last_track_sig: Any = None
        self._last_transport_sig: Any = None
        self._last_vol_sig: Any = None
        self._last_queue_sig: Any = None
        self._last_queue_base_sig: Any = None
        self._queue_dirty: bool = True
        self._queue_row_gen: int = 0
        self._queue_window_offset: int = 0
        self._cover_gen: int = 0
        self._title_marquee_task: asyncio.Task | None = None
        self._title_marquee_seq: int = 0
        self._marquee_title: str | None = None
        self._show_disc_setting = True
        self._show_amb_setting = True
        self._reduce_motion_setting = False
        self._show_right_setting = True
        self._reload_motion_settings()
        try:
            from services import settings_store as _ss

            self._applied_scales: tuple[int, int] = (_ss.get_font_scale(), _ss.get_ui_scale())
        except Exception:
            self._applied_scales = (100, 100)
        self._track_width = 360.0
        self._scene_w = float(
            getattr(page, "width", 0)
            or getattr(getattr(page, "window", None), "width", 0)
            or 0
        )
        scene_h = float(
            getattr(page, "height", 0)
            or getattr(getattr(page, "window", None), "height", 0)
            or 0
        )
        self._scrubbing = False
        self._scrub_ms = 0
        self._last_rendered_pos_txt = ""
        self._last_rendered_rem_txt = ""
        self._last_rendered_fill_w = -1.0
        self._prev_win_handler: Any = None
        self._prev_key_handler: Any = None
        self._handlers_installed = False

        _, init_tab = _load_queue_prefs()
        self._active_tab = init_tab if init_tab in _VALID_TABS else _TAB_LETRA

        # ── Ambiente OLED (0 saveLayer, 0 CPU/frame en Python) ─────────
        self._amb_blur_img = ft.Image(
            src=b"",
            fit=ft.BoxFit.COVER,
            opacity=0.38,
            gapless_playback=True,
            visible=False,
            expand=True,
        )
        self._amb_blur_clip = ft.Container(
            content=self._amb_blur_img,
            expand=True,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            visible=False,
        )
        self._amb_host = ft.Stack(
            expand=True,
            visible=False,
            fit=ft.StackFit.EXPAND,
            controls=[self._amb_blur_clip],
        )
        self._amb = scene_ambient.AmbientLayer()
        self._amb_blobs, self._amb_drivers = self._amb.stack, self._amb.drivers
        scene_ambient._layout_ambient(self, self._scene_w or 1280.0, scene_h or 800.0)

        # ── Columna izquierda: funda + disco + controles ───────────────
        self._disc = _VinylDisc(_DISC_SIZE)
        self._disc_holder = ft.Container(
            left=(_COVER_SIZE - _DISC_SIZE) / 2,
            top=0,
            content=self._disc,
        )
        self._cover_switcher = ft.AnimatedSwitcher(
            content=ft.Container(
                key="cov_0",
                width=_COVER_ART_SIZE,
                height=_COVER_ART_SIZE,
                alignment=ft.Alignment.CENTER,
                content=_thumb_content_for("", box=_COVER_ART_SIZE, icon_size=56),
            ),
            duration=0 if self._reduce_motion_setting else MOTION_ENTER_MS,
            reverse_duration=0 if self._reduce_motion_setting else MOTION_EXIT_MS,
            switch_in_curve=ft.AnimationCurve.EASE_OUT,
            switch_out_curve=ft.AnimationCurve.EASE_IN_OUT,
            transition=ft.AnimatedSwitcherTransition.FADE,
        )
        self._cover_thumb = ft.Container(
            width=_COVER_ART_SIZE,
            height=_COVER_ART_SIZE,
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=self._cover_switcher,
        )
        self._cover_box = ft.Container(
            width=_COVER_SIZE,
            height=_COVER_SIZE,
            top=_DISC_PEEK,
            left=0,
            bgcolor=PAPER_BG,
            padding=_COVER_FRAME_PAD,
            border_radius=RADIUS_SM,
            alignment=ft.Alignment.CENTER,
            content=self._cover_thumb,
        )
        apply_paper_relief(self._cover_box)
        self._sleeve_stack = ft.Stack(
            width=_COVER_SIZE,
            height=_COVER_SIZE + _DISC_PEEK,
            clip_behavior=ft.ClipBehavior.NONE,
            controls=[self._disc_holder, self._cover_box],
        )

        self._title_txt = app_text(
            t("player.bar.no_playback"),
            size=20,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            no_wrap=True,
        )
        self._title_row = ft.Row(controls=[self._title_txt], scroll=ft.ScrollMode.HIDDEN)
        self._explicit_badge = explicit_badge(visible=False)
        self._mini_explicit_badge = explicit_badge(visible=False)
        self._title_line = ft.Row(
            controls=[
                self._explicit_badge,
                ft.Container(content=self._title_row, expand=True),
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._artist_txt = app_text(
            t("player.scene.select_track"),
            size=13,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._artist_tap = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._on_artist_line_click,
            content=ft.Container(
                content=self._artist_txt,
                border_radius=RADIUS_SHARP,
            ),
        )
        self._tech_info_txt = app_text(
            "",
            size=10,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            visible=False,
        )

        self._pos_txt = app_text("0:00", size=11, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._rem_txt = app_text("-0:00", size=11, color=TEXT_MUTED, font_family=mono_family("regular"))
        from ui.theme.tokens import ACCENT_DIM, ACCENT_HOVER

        self._progress_fill = ft.Container(
            width=0,
            height=PLAYER_PROGRESS_H,
            bgcolor=ACCENT,
            gradient=ft.LinearGradient(
                begin=ft.Alignment.CENTER_LEFT,
                end=ft.Alignment.CENTER_RIGHT,
                colors=[ACCENT_DIM, ACCENT, ACCENT_HOVER],
                stops=[0.0, 0.65, 1.0],
            ),
            border_radius=PLAYER_PROGRESS_H / 2,
            animate=ft.Animation(PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        self._progress_track = ft.Container(
            height=PLAYER_PROGRESS_H,
            bgcolor=BORDER_MUTED,
            border_radius=PLAYER_PROGRESS_H / 2,
            alignment=ft.Alignment.CENTER_LEFT,
            on_size_change=self._on_track_size_change,
            content=self._progress_fill,
            expand=True,
        )
        self._progress_gesture = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._on_progress_tap,
            on_horizontal_drag_start=self._on_scrub_start,
            on_horizontal_drag_update=self._on_scrub_update,
            on_horizontal_drag_end=self._on_scrub_end,
            content=ft.Container(
                padding=ft.Padding.symmetric(vertical=8),
                content=self._progress_track,
                expand=True,
            ),
            expand=True,
        )

        self._shuffle_btn = app_icon_button(
            PIcons.SHUFFLE,
            size=22,
            icon_color=TEXT_MUTED,
            tooltip=t("player.bar.shuffle"),
            on_click=self.player_bar._on_shuffle_click,
            width=42,
            height=42,
        )
        self._prev_btn = app_icon_button(
            PIcons.SKIP_BACK,
            size=26,
            icon_color=TEXT_PRIMARY,
            tooltip=t("player.scene.previous"),
            on_click=self.player_bar._on_prev_click,
            width=46,
            height=46,
        )
        self._play_btn = app_icon_button(
            PIcons.PLAY,
            fill=True,
            size=40,
            icon_color=ACCENT,
            hover_color_icon=ACCENT,
            hover_scale=1.1,
            tooltip=t("player.bar.play_pause"),
            on_click=self.player_bar._on_play_pause_click,
            width=60,
            height=60,
        )
        self._next_btn = app_icon_button(
            PIcons.SKIP_FORWARD,
            size=26,
            icon_color=TEXT_PRIMARY,
            tooltip=t("player.bar.next"),
            on_click=self.player_bar._on_next_click,
            width=46,
            height=46,
        )
        self._repeat_btn = app_icon_button(
            PIcons.REPEAT,
            size=22,
            icon_color=TEXT_MUTED,
            tooltip=t("player.scene.repeat"),
            on_click=self.player_bar._on_repeat_click,
            width=42,
            height=42,
        )
        self._repeat_dot = ft.Container(
            width=4,
            height=4,
            border_radius=RADIUS_PILL,
            bgcolor=ACCENT,
            bottom=2,
            left=19,
            visible=False,
            ignore_interactions=True,
        )
        repeat_slot = ft.Stack(
            width=42,
            height=44,
            controls=[self._repeat_btn, self._repeat_dot],
        )

        self._mute_btn = app_icon_button(
            PIcons.SPEAKER_HIGH,
            size=18,
            icon_color=TEXT_MUTED,
            tooltip=t("player.bar.mute_toggle"),
            on_click=self.player_bar._on_mute_click,
            width=34,
            height=34,
        )
        from ui.player.bar_layout import NeoVolumeFader

        self._vol_slider = NeoVolumeFader(
            value=0.0 if self.player_bar._muted else self.player_bar._volume,
            width=None,
            expand=True,
            on_change=self._on_volume_change,
            on_change_end=self._on_volume_change_end,
        )

        self._fav_btn = app_icon_button(
            PIcons.HEART,
            size=20,
            icon_color=TEXT_MUTED,
            tooltip=t("player.scene.tooltip.favorite"),
            on_click=self._on_fav_click,
            width=36,
            height=36,
        )
        self._edit_meta_btn = app_icon_button(
            PIcons.PENCIL_SIMPLE,
            size=18,
            icon_color=TEXT_MUTED,
            tooltip=t("player.scene.tooltip.edit_metadata"),
            on_click=self._on_edit_meta_click,
            width=34,
            height=34,
        )
        self._edit_meta_btn.visible = False
        self._more_btn = app_icon_button(
            PIcons.DOTS_THREE_VERTICAL,
            size=20,
            icon_color=TEXT_MUTED,
            tooltip=t("player.scene.tooltip.more_options"),
            on_click=self._on_more_options_click,
            width=36,
            height=36,
        )
        self._sleeve_scale_wrap = ft.Container(
            alignment=ft.Alignment.CENTER,
            scale=ft.Scale(1.0),
            animate_scale=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT),
            content=self._sleeve_stack,
        )
        meta_and_actions = ft.Row(
            controls=[
                ft.Column(
                    controls=[self._title_line, self._artist_tap, self._tech_info_txt],
                    spacing=SPACE_1,
                    tight=True,
                    expand=True,
                ),
                self._fav_btn,
                self._edit_meta_btn,
                self._more_btn,
            ],
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._eq_btn = app_icon_button(
            PIcons.EQUALIZER,
            size=18,
            icon_color=TEXT_MUTED,
            tooltip=t("player.audio.panel_label"),
            on_click=lambda _e: self.player_bar.open_audio_effects_dialog(),
            width=34,
            height=34,
        )
        volume_row = ft.Container(
            padding=ft.Padding.symmetric(horizontal=SPACE_2),
            content=ft.Row(
                controls=[
                    self._mute_btn,
                    self._vol_slider,
                    self._eq_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        from ui.mobile import is_compact as _is_compact_scene

        _scene_compact = _is_compact_scene(page)
        # La opacidad animada de toda la ventana requiere un búfer del tamaño
        # de la superficie. En escritorio conservamos el movimiento del cuerpo.
        self._fade_scene = _scene_compact
        cover_slot: ft.Control = (
            ft.Container(
                expand=True,
                alignment=ft.Alignment.TOP_CENTER,
                padding=ft.Padding.only(top=14),
                content=self._sleeve_scale_wrap,
            )
            if _scene_compact
            else self._sleeve_scale_wrap
        )
        self._progress_row = ft.Row(
            controls=[self._pos_txt, self._progress_gesture, self._rem_txt],
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        transport_row = ft.Row(
            controls=[
                self._shuffle_btn,
                self._prev_btn,
                self._play_btn,
                self._next_btn,
                repeat_slot,
            ],
            spacing=SPACE_4 if _scene_compact else SPACE_5,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        left_controls: list[ft.Control] = [
            cover_slot,
            ft.Container(height=SPACE_3 if _scene_compact else SPACE_4),
            meta_and_actions,
            ft.Container(height=SPACE_3),
            self._progress_row,
            ft.Container(height=SPACE_3),
            transport_row,
            ft.Container(height=SPACE_3),
            volume_row,
        ]
        left_col = ft.Container(
            width=_LEFT_COL_W,
            max_width=_LEFT_COL_W,
            expand=True if _scene_compact else None,
            alignment=ft.Alignment.BOTTOM_CENTER if _scene_compact else ft.Alignment.CENTER,
            content=ft.Column(
                controls=left_controls,
                spacing=SPACE_1,
                tight=not _scene_compact,
                expand=True if _scene_compact else None,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )
        self._left_col = left_col
        # Piezas que ``scene_panel`` recoloca al girar el móvil.
        self._landscape = False
        self._scene_h: float = 0.0
        self._cover_slot = cover_slot
        self._portrait_controls = left_controls
        self._info_controls: list[ft.Control] = [
            meta_and_actions,
            self._progress_row,
            transport_row,
            volume_row,
        ]
        self._volume_row = volume_row
        self._landscape_info_col: ft.Column | None = None

        from ui.theme import tokens as _tok

        # ── Mini-cabecera compacta (ventana estrecha / móvil con panel abierto) ──
        self._mini_cover = ft.Container(
            width=_MINI_COVER_SIZE,
            height=_MINI_COVER_SIZE,
            border_radius=_tok.RADIUS_ART,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            content=_thumb_content_for("", box=_MINI_COVER_SIZE, icon_size=18),
        )
        self._mini_title = app_text(
            t("player.bar.no_playback"),
            size=FS_SM,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )
        self._mini_artist = app_text(
            t("player.scene.select_track"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._mini_play_btn = app_icon_button(
            PIcons.PLAY,
            fill=True,
            size=20,
            icon_color=ACCENT,
            hover_color_icon=ACCENT,
            tooltip=t("player.bar.play_pause"),
            on_click=self.player_bar._on_play_pause_click,
            width=36,
            height=36,
        )
        self._mini_next_btn = app_icon_button(
            PIcons.SKIP_FORWARD,
            size=19,
            icon_color=TEXT_PRIMARY,
            tooltip=t("player.bar.next"),
            on_click=self.player_bar._on_next_click,
            width=34,
            height=36,
        )
        self._compact_header = ft.Container(
            visible=False,
            padding=ft.Padding.only(bottom=SPACE_2),
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
            content=ft.Row(
                controls=[
                    ft.Container(
                        expand=True,
                        ink=True,
                        border_radius=RADIUS_SHARP,
                        tooltip=t("player.scene.back_to_player"),
                        on_click=lambda _e: self._close_right_panel(),
                        content=ft.Row(
                            controls=[
                                self._mini_cover,
                                ft.Column(
                                    controls=[
                                        ft.Row(
                                            controls=[self._mini_explicit_badge, self._mini_title],
                                            spacing=SPACE_1,
                                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                        ),
                                        self._mini_artist,
                                    ],
                                    spacing=2,
                                    expand=True,
                                    tight=True,
                                ),
                            ],
                            spacing=SPACE_3,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ),
                    self._mini_play_btn,
                    self._mini_next_btn,
                ],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        # ── Columna derecha compartiendo Cola y Letra (sin pestañas duplicadas) ──
        self._queue_count_txt = app_text(
            tn("player.queue.track_count_one", "player.queue.track_count_other", 0),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        ap_init = player_bar._effective_autoplay()
        self._queue_autoplay_btn = app_icon_button(
            glyph="∞",
            size=16,
            icon_color=ACCENT if ap_init else TEXT_MUTED,
            tooltip=t("player.radio.on" if ap_init else "player.radio.off"),
            on_click=lambda _e: getattr(self.player_bar, "toggle_autoplay", lambda: None)(),
            width=30,
            height=30,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, ACCENT if ap_init else BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )
        self._queue_autoplay_btn.icon_text.font_family = FONT_TEXT
        self._queue_list = ft.ReorderableListView(
            item_extent=QUEUE_ROW_H,
            build_controls_on_demand=True,
            show_default_drag_handles=False,
            on_reorder=self._on_reorder,
            expand=True,
            scroll=ft.ScrollMode.ALWAYS,
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
        )
        self._queue_empty = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_4),
            content=empty_state(
                PIcons.QUEUE,
                t("player.queue.empty_title"),
                t("player.queue.empty_subtitle"),
            ),
        )
        self._queue_render_limit: int = QUEUE_RENDER_WINDOW
        self._queue_show_more_txt = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._queue_show_more_btn = ft.Container(
            visible=False,
            height=30,
            padding=ft.Padding.symmetric(horizontal=SPACE_2),
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            alignment=ft.Alignment.CENTER,
            ink=True,
            on_click=self._on_queue_show_more_click,
            content=ft.Row(
                controls=[
                    app_icon(PIcons.CARET_DOWN, size=13, color=TEXT_MUTED),
                    self._queue_show_more_txt,
                ],
                spacing=SPACE_1,
                alignment=ft.MainAxisAlignment.CENTER,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
        )
        self._cola_view = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        section_label(t("player.queue.section_queue")),
                        ft.Container(expand=True),
                        self._queue_count_txt,
                        self._queue_autoplay_btn,
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Stack(
                    controls=[self._queue_list, self._queue_empty],
                    expand=True,
                    fit=ft.StackFit.EXPAND,
                ),
                self._queue_show_more_btn,
            ],
            spacing=SPACE_2,
            expand=True,
            visible=(self._active_tab == _TAB_COLA),
            offset=ft.Offset(0, 0),
        )

        self._letra_view = LyricsPane(
            page,
            player_bar,
            large=True,
            initially_visible=False,
        )
        self._letra_view.visible = (self._active_tab == _TAB_LETRA)
        self._letra_view.offset = ft.Offset(0, 0)

        self._right_inner = ft.Container(
            width=_RIGHT_COL_W,
            expand=True,
            padding=ft.Padding.symmetric(vertical=SPACE_4),
            content=ft.Column(
                controls=[
                    self._compact_header,
                    ft.Stack(
                        controls=[self._cola_view, self._letra_view],
                        expand=True,
                        fit=ft.StackFit.EXPAND,
                    ),
                ],
                spacing=SPACE_3,
                expand=True,
            ),
        )
        self._right_col = ft.Container(
            width=0,
            visible=False,
            opacity=0.0,
            offset=ft.Offset(0, 0),
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            animate=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            animate_offset=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            content=self._right_inner,
        )

        # ── Dock inferior: en móvil separa Letra (izq) + CAVA (centro) + Cola (der) ──
        self._lyrics_mode_btn = self._build_mode_toggle_btn(
            _TAB_LETRA, PIcons.QUOTES, t("player.tabs.lyrics")
        )
        self._queue_mode_btn = self._build_mode_toggle_btn(
            _TAB_COLA, PIcons.QUEUE, t("player.tabs.queue")
        )
        self._scene_cava = None
        self._scene_cava_task: asyncio.Task | None = None
        self._scene_cava_seq: int = 0
        self._scene_cava_resting: bool | None = None
        if _scene_compact:
            try:
                from ui.player.bar_layout import BarCavaVisualizer

                cava = BarCavaVisualizer(mirror=True)
                cava.set_width(120)
                cava.set_resting(active=True)
                self._scene_cava = cava
            except Exception:
                self._scene_cava = None
        from ui.dialogs.audio_effects_dialog import audio_device_icon

        _dev_id = (
            self.player_bar.get_audio_effects().audio_device
            if callable(getattr(self.player_bar, "get_audio_effects", None))
            else "auto"
        )
        self._output_device_icon = app_icon(
            audio_device_icon(_dev_id),
            size=16,
            color=TEXT_MUTED,
        )
        self._output_device_btn = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=lambda e: self.player_bar.open_audio_output_menu(e),
            content=ft.Container(
                content=self._output_device_icon,
                width=36,
                height=34,
                alignment=ft.Alignment.CENTER,
                border=ft.Border.all(0.8, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
                bgcolor=BG_SURFACE,
                tooltip=t("player.audio.output_device"),
            ),
        )
        if _scene_compact:
            self._dock_center = ft.Container(
                expand=True,
                alignment=ft.Alignment.CENTER,
                content=self._output_device_btn,
            )
            self._mode_dock = ft.Container(
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.only(top=SPACE_3, left=SPACE_1, right=SPACE_1, bottom=SPACE_2),
                content=ft.Row(
                    controls=[
                        self._lyrics_mode_btn,
                        self._dock_center,
                        self._queue_mode_btn,
                    ],
                    spacing=SPACE_2,
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        else:
            self._mode_dock = ft.Container(
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.only(top=SPACE_3),
                content=ft.Row(
                    controls=[self._lyrics_mode_btn, self._output_device_btn, self._queue_mode_btn],
                    spacing=SPACE_3,
                    alignment=ft.MainAxisAlignment.CENTER,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    tight=True,
                ),
            )

        close_btn = app_icon_button(
            PIcons.X,
            size=20,
            icon_color=TEXT_MUTED,
            hover_color_icon=TEXT_PRIMARY,
            tooltip=t("player.scene.close_esc"),
            on_click=lambda _e: self.close(),
            width=40,
            height=40,
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )
        self._close_btn = close_btn
        self._close_btn_wrap = ft.Container(left=24, top=20, content=close_btn)
        self.refresh_surface_style(update=False)
        self._swipe_dy: float = 0.0

        def _is_compact_gesture() -> bool:
            from ui.mobile import is_compact as _ic

            return bool(_ic(self._page_ref) or (0 < self._scene_w < SCENE_COMPACT_MAX_W))

        def _on_swipe_update(e: ft.DragUpdateEvent) -> None:
            dy = float(getattr(e, "local_delta", None).y if getattr(e, "local_delta", None) is not None else getattr(e, "delta_y", 0.0) or 0.0)
            self._swipe_dy = max(0.0, self._swipe_dy + dy)
            if self._swipe_dy > 0:
                frac = min(0.18, self._swipe_dy / 500.0)
                self._body.offset = ft.Offset(0, frac)
                safe_update(self._body)

        def _on_swipe_end(e: ft.DragEndEvent) -> None:
            vel = float(getattr(e, "primary_velocity", 0.0) or 0.0)
            dragged = self._swipe_dy
            self._swipe_dy = 0.0
            if dragged >= 48.0 or vel >= 280.0:
                self._body.offset = ft.Offset(0, 0)
                self.close()
            else:
                self._body.offset = ft.Offset(0, 0)
                safe_update(self._body)

        def _on_swipe_cancel(_e=None) -> None:
            if self._swipe_dy > 0:
                self._swipe_dy = 0.0
                self._body.offset = ft.Offset(0, 0)
                safe_update(self._body)

        def _on_scene_swipe_update(e: ft.DragUpdateEvent) -> None:
            if _is_compact_gesture():
                _on_swipe_update(e)

        def _on_scene_swipe_end(e: ft.DragEndEvent) -> None:
            if _is_compact_gesture() or self._swipe_dy > 0:
                _on_swipe_end(e)

        # C2: swipe-down desde cualquier punto de la escena en móvil sin robar
        # el seek horizontal ni el scroll vertical de Letra/Cola.
        self._scene_swipe_detector = ft.GestureDetector(
            content=left_col.content,
            on_vertical_drag_update=_on_scene_swipe_update,
            on_vertical_drag_end=_on_scene_swipe_end,
            on_vertical_drag_cancel=_on_swipe_cancel,
            drag_interval=16,
            expand=True if _scene_compact else None,
        )
        left_col.content = self._scene_swipe_detector
        self._compact_header.content = ft.GestureDetector(
            content=self._compact_header.content,
            on_vertical_drag_update=_on_scene_swipe_update,
            on_vertical_drag_end=_on_scene_swipe_end,
            on_vertical_drag_cancel=_on_swipe_cancel,
            drag_interval=16,
        )

        from ui.components.widgets import sheet_drag_handle

        self._drag_handle_wrap = ft.Container(
            left=0,
            right=0,
            top=8,
            alignment=ft.Alignment.TOP_CENTER,
            visible=False,
            content=sheet_drag_handle(
                on_tap=lambda _e: self.close(),
                on_vertical_drag_update=_on_swipe_update,
                on_vertical_drag_end=_on_swipe_end,
                tooltip=t("player.scene.close_esc"),
                subtle=True,
            ),
        )

        self._columns_row = ft.Row(
            controls=[left_col, self._right_col],
            spacing=SPACE_7,
            expand=True,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        body = ft.Container(
            expand=True,
            padding=ft.Padding.symmetric(horizontal=_BODY_PAD_X, vertical=SPACE_5),
            content=ft.Column(
                controls=[self._columns_row, self._mode_dock],
                spacing=SPACE_2,
                expand=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            # Movimiento perceptible al abrir/cerrar: el fondo hace fundido y
            # el contenido entra con escala + desplazamiento corto (Tier A).
            offset=ft.Offset(0, 0),
            scale=ft.Scale(scale_x=1.0, scale_y=1.0),
            animate_offset=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT),
            animate_scale=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT),
        )
        self._body = body
        self._body.on_size_change = self._on_scene_resize

        self._ascii_txt = app_text(
            "",
            size=FS_META,
            color=ft.Colors.with_opacity(AMBIENT_ASCII_ALPHA, _ASCII_OLED_COLOR),
            font_family=mono_family("regular"),
            no_wrap=True,
            selectable=False,
        )
        self._ascii_layer = ft.Container(
            left=0,
            top=0,
            bottom=0,
            width=520,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            alignment=ft.Alignment.CENTER_LEFT,
            visible=False,
            content=self._ascii_txt,
        )

        # C3: SafeArea respeta el view_padding inferior (barra de 3 botones o
        # gestos en Android) dejando el fondo ambiente a pantalla completa.
        self._safe_area = ft.SafeArea(
            avoid_intrusions_left=True,
            avoid_intrusions_top=True,
            avoid_intrusions_right=True,
            avoid_intrusions_bottom=True,
            maintain_bottom_view_padding=True,
            expand=True,
            content=ft.Stack(
                expand=True,
                fit=ft.StackFit.EXPAND,
                controls=[
                    body,
                    self._close_btn_wrap,
                    self._drag_handle_wrap,
                ],
            ),
        )

        super().__init__(
            left=0,
            top=0,
            right=0,
            bottom=0,
            bgcolor=BG_DEEP,
            opacity=0.0,
            visible=False,
            animate_opacity=None,
            content=ft.Stack(
                expand=True,
                fit=ft.StackFit.EXPAND,
                controls=[
                    self._amb_host,
                    self._ascii_layer,
                    self._amb_blobs,
                    self._safe_area,
                ],
            ),
        )

        self._apply_tab_styles()
        self.player_bar.subscribe(self.refresh)
        sub_pos = getattr(self.player_bar, "subscribe_position", None)
        if callable(sub_pos):
            sub_pos(self._on_position)

    @property
    def is_open(self) -> bool:
        return self._is_open

    @property
    def active_tab(self) -> str:
        return self._active_tab

    # ── Ciclo de vida: abrir, cerrar, foco ventana, Escape ─────────────

    _install_page_hooks = scene_lifecycle._install_page_hooks
    _uninstall_page_hooks = scene_lifecycle._uninstall_page_hooks
    _on_window_event = scene_lifecycle._on_window_event
    _on_keyboard_event = scene_lifecycle._on_keyboard_event
    _reload_motion_settings = scene_lifecycle._reload_motion_settings
    _set_background_host_visible = scene_lifecycle._set_background_host_visible
    open = scene_lifecycle.open
    _reveal_open = scene_lifecycle._reveal_open
    _set_body_motion = scene_lifecycle._set_body_motion
    _reset_body_motion = scene_lifecycle._reset_body_motion
    close = scene_lifecycle.close
    _detach_from_overlay = scene_lifecycle._detach_from_overlay
    _hide_after_close = scene_lifecycle._hide_after_close
    dispose = scene_lifecycle.dispose

    # ── Ambiente OLED Tier B y estado de movimiento ────────────────────

    _should_spin_disc = scene_lifecycle._should_spin_disc
    _ensure_disc_state = scene_lifecycle._ensure_disc_state
    _sync_motion_state = scene_lifecycle._sync_motion_state

    # ── Dock estilo Apple Music (dos botones toggle: Letra / Cola) ─────

    def refresh_surface_style(self, *, update: bool = True) -> None:
        from ui.components.surfaces import apply_surface_style

        targets = [
            getattr(self, "_lyrics_mode_btn", None),
            getattr(self, "_queue_mode_btn", None),
            getattr(getattr(self, "_output_device_btn", None), "content", None),
            getattr(self, "_close_btn", None),
        ]
        for ctrl in targets:
            if isinstance(ctrl, ft.Container):
                apply_surface_style(ctrl, kind="glass_chip", is_mobile=False)
                if update:
                    safe_update(ctrl)

    def _build_mode_toggle_btn(self, mode: str, glyph: str, label: str) -> ft.Container:
        icon_ctrl = app_icon(glyph, size=18, color=TEXT_MUTED)
        label_ctrl = app_text(
            label,
            size=FS_SM,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        btn = ft.Container(
            height=36,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_1),
            bgcolor=BG_PANEL,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            alignment=ft.Alignment.CENTER,
            ink=True,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            tooltip=label,
            on_click=lambda _e, m=mode: self.toggle_panel(m),
            data=(mode, icon_ctrl, label_ctrl),
            content=ft.Row(
                controls=[icon_ctrl, label_ctrl],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
        )
        return btn

    def _sync_mode_dock_styles(self, *, update: bool = True) -> None:
        for btn in (self._lyrics_mode_btn, self._queue_mode_btn):
            mode, icon_ctrl, label_ctrl = btn.data
            active = bool(self._show_right_setting and self._active_tab == mode)
            btn.bgcolor = ACCENT_HALO if active else BG_PANEL
            btn.border = ft.Border.all(1, ACCENT if active else BORDER_MUTED)
            icon_ctrl.color = ACCENT if active else TEXT_MUTED
            icon_ctrl.font_family = FONT_PHOSPHOR_FILL if active else FONT_PHOSPHOR
            label_ctrl.color = TEXT_PRIMARY if active else TEXT_MUTED
            label_ctrl.font_family = FONT_HEADLINE_BOLD if active else FONT_TEXT
            if update:
                safe_update(btn)

    _persist_right_open = scene_panel._persist_right_open
    toggle_panel = scene_panel.toggle_panel
    _close_right_panel = scene_panel._close_right_panel
    _toggle_right_panel = scene_panel._toggle_right_panel
    _on_scene_resize = scene_panel._on_scene_resize
    _apply_right_panel = scene_panel._apply_right_panel
    _reveal_right_panel_now = scene_panel._reveal_right_panel_now
    _reveal_right_panel = scene_panel._reveal_right_panel
    _reveal_compact_panel = scene_panel._reveal_compact_panel
    _resume_disc_after_remount = scene_panel._resume_disc_after_remount
    _hide_right_panel = scene_panel._hide_right_panel
    _apply_ambient_pair = scene_ambient._apply_ambient_pair
    _sync_ambient_motion = scene_ambient._sync_ambient_motion
    _ensure_ambient_layout = scene_ambient._ensure_ambient_layout
    _layout_ambient = scene_ambient._layout_ambient
    _apply_ascii_art = scene_ambient._apply_ascii_art
    _refresh_ambient_for_cover = scene_ambient._refresh_ambient_for_cover

    # ── Pestañas Cola/Letra y sincronización de barra ──────────────────

    _apply_tab_styles = scene_panel._apply_tab_styles
    set_tab = scene_panel.set_tab
    _crossfade_tabs = scene_panel._crossfade_tabs
    _reveal_tab_now = scene_panel._reveal_tab_now
    _reveal_tab = scene_panel._reveal_tab
    _refresh_queue_view = scene_panel._refresh_queue_view
    _on_reorder = scene_panel._on_reorder
    _stop_title_marquee = scene_transport._stop_title_marquee
    _restart_title_marquee = scene_transport._restart_title_marquee
    _run_title_marquee = scene_transport._run_title_marquee

    def _set_cover_art(self, src: str) -> None:
        self._cover_gen += 1
        self._cover_switcher.content = ft.Container(
            key=f"cov_{self._cover_gen}",
            width=_COVER_ART_SIZE,
            height=_COVER_ART_SIZE,
            alignment=ft.Alignment.CENTER,
            content=_thumb_content_for(src, box=_COVER_ART_SIZE, icon_size=56),
        )
        update_thumb_content(
            self._mini_cover, src, box=_MINI_COVER_SIZE, icon_size=18
        )
        safe_update(self._cover_thumb)
        safe_update(self._mini_cover)

    def _schedule_hi_local_cover(
        self,
        audio_path: str,
        raw_img_url: str,
        immediate_src: str,
        expected_gen: int,
    ) -> None:
        async def _load() -> None:
            hi = await asyncio.to_thread(
                local_cover_data_uri, audio_path, target_px=_COVER_SIZE * 2
            )
            if (
                self._disposed
                or self._cover_gen != expected_gen
                or self._rendered_cover_url != raw_img_url
            ):
                return
            if hi and hi != immediate_src:
                self._set_cover_art(hi)

        try:
            asyncio.get_running_loop().create_task(_load())
        except RuntimeError:
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(_load)
                except Exception:
                    pass

    @staticmethod
    def _format_tech_line(cur: PlayableTrack) -> str:
        """Línea técnica compacta (I4): formato/códec · bitrate · sample rate · origen."""
        if getattr(cur, "is_pending", False):
            return t("player.scene.tech.streaming")
        container = str(getattr(cur, "container", "") or "").strip().upper()
        codec = PlayableTrack.normalize_codec_label(str(getattr(cur, "codec", "") or ""))
        parts: list[str] = []
        if container and codec and codec != container and container != "STREAM":
            parts.append(f"{container} · {codec}")
        elif container and container != "STREAM":
            parts.append(container)
        elif codec:
            parts.append(codec)
        if getattr(cur, "lossless", False) and "LOSSLESS" not in " ".join(parts).upper():
            parts.append("Lossless")
        bitrate = getattr(cur, "bitrate_kbps", None)
        if bitrate:
            parts.append(f"{int(bitrate)} kbps")
        sr = getattr(cur, "sample_rate", None)
        if sr:
            parts.append(f"{sr / 1000:.1f} kHz" if sr % 1000 else f"{sr // 1000} kHz")
        is_stream = bool(getattr(cur, "is_stream", False))
        provider = str(getattr(cur, "provider", "") or "").strip()
        if is_stream and provider:
            origin = f"{t('player.scene.tech.streaming')} · {provider.capitalize()}"
        else:
            origin = (
                t("player.scene.tech.streaming")
                if is_stream
                else t("player.scene.tech.local")
            )
        parts.append(origin)
        if is_stream and bitrate:
            from core.audio_quality import format_mb_per_hour

            mb_h = format_mb_per_hour(bitrate)
            if mb_h:
                parts.append(mb_h)
        return " · ".join(parts)

    def refresh(self, *, publish: bool = True) -> None:
        if not self._is_open:
            self._needs_refresh = True
            return
        self._needs_refresh = False

        q = self.player_bar.queue
        cur: PlayableTrack | None = q.current
        playing = bool(getattr(self.player_bar, "is_playing", False))
        has_queue = bool(q.order)

        track_sig = (
            (
                cur.path,
                cur.track.id,
                cur.track.name,
                cur.track.artist,
                cur.track.album,
                cur.track.img_url,
                cur.badge_text,
                getattr(cur, "bitrate_kbps", None),
                getattr(cur, "sample_rate", None),
                bool(getattr(cur, "lossless", False)),
                str(getattr(cur, "provider", "") or ""),
                str(getattr(cur, "requested_quality", "") or ""),
                bool(getattr(cur, "is_stream", False)),
                bool(getattr(cur, "is_pending", False)),
            )
            if cur is not None
            else None
        )
        if track_sig != self._last_track_sig:
            self._last_track_sig = track_sig
            if cur is not None:
                is_stream = bool(getattr(cur, "is_stream", False))
                tr = cur.track
                title = tr.name or os.path.basename(cur.path)
                artist = tr.artist or (
                    t("player.common.unknown_artist")
                    if is_stream
                    else t("player.common.local_file")
                )
                sub = f"{artist} — {tr.album}" if tr.album else artist
                self._title_txt.value = title
                self._title_txt.font_family = font_family_for(title, "bold")
                if title != self._marquee_title:
                    self._marquee_title = title
                    self._restart_title_marquee()
                self._artist_txt.value = sub
                self._artist_txt.font_family = font_family_for(sub)
                is_exp = bool(getattr(tr, "is_explicit", False))
                sync_explicit_badge(self._explicit_badge)
                self._explicit_badge.visible = is_exp
                sync_explicit_badge(self._mini_explicit_badge)
                self._mini_explicit_badge.visible = is_exp
                self._mini_title.value = title
                self._mini_title.font_family = font_family_for(title, "bold")
                self._mini_artist.value = artist
                self._mini_artist.font_family = font_family_for(artist)
                src = (tr.img_url or "").strip()
                display_cover = _display_cover_src(tr.img_url, cur.path)
                if tr.img_url != self._rendered_cover_url:
                    self._rendered_cover_url = tr.img_url
                    self._set_cover_art(display_cover)
                    if src.startswith("data:") and cur.path:
                        self._schedule_hi_local_cover(
                            cur.path, tr.img_url, display_cover, self._cover_gen
                        )
                tech_str = self._format_tech_line(cur)
                self._tech_info_txt.value = tech_str
                self._tech_info_txt.visible = bool(tech_str)
                self._refresh_ambient_for_cover(display_cover or tr.img_url)
            else:
                self._title_txt.value = t("player.bar.no_playback")
                self._title_txt.font_family = FONT_HEADLINE_BOLD
                if self._marquee_title is not None:
                    self._marquee_title = None
                    self._stop_title_marquee()
                self._artist_txt.value = t("player.bar.select_downloaded_track")
                self._artist_txt.font_family = FONT_TEXT
                self._explicit_badge.visible = False
                self._mini_explicit_badge.visible = False
                self._mini_title.value = t("player.bar.no_playback")
                self._mini_title.font_family = FONT_HEADLINE_BOLD
                self._mini_artist.value = t("player.scene.select_track")
                self._mini_artist.font_family = FONT_TEXT
                if self._rendered_cover_url is not None:
                    self._rendered_cover_url = None
                    self._set_cover_art("")
                self._tech_info_txt.value = ""
                self._tech_info_txt.visible = False
                self._refresh_ambient_for_cover("")
            if publish:
                safe_update(self._title_txt)
                safe_update(self._artist_txt)
                safe_update(self._tech_info_txt)
                safe_update(self._mini_title)
                safe_update(self._mini_artist)
            self._sync_track_actions(cur)
            if publish:
                self._disc.set_spinning(self._should_spin_disc())
            self._letra_view.refresh_track()

        # El botón refleja la intención: con el stream resolviéndose ya ofrece pausa.
        wants = bool(getattr(self.player_bar, "wants_playback", playing))
        transport_sig = (playing, wants, has_queue, q.shuffle, q.repeat)
        if transport_sig != self._last_transport_sig:
            self._last_transport_sig = transport_sig
            play_glyph = PIcons.PAUSE if wants else PIcons.PLAY
            self._play_btn.icon_text.value = play_glyph
            self._play_btn.icon_text.font_family = FONT_PHOSPHOR_FILL
            self._play_btn.disabled = not has_queue
            self._play_btn.opacity = 0.4 if not has_queue else 1.0
            self._mini_play_btn.icon_text.value = play_glyph
            self._mini_play_btn.icon_text.font_family = FONT_PHOSPHOR_FILL
            self._mini_play_btn.disabled = not has_queue
            self._mini_play_btn.opacity = 0.4 if not has_queue else 1.0
            self._prev_btn.disabled = not has_queue
            self._prev_btn.opacity = 0.4 if not has_queue else 1.0
            self._next_btn.disabled = not has_queue
            self._next_btn.opacity = 0.4 if not has_queue else 1.0

            set_icon_button_state(
                self._shuffle_btn,
                color=ACCENT if q.shuffle else TEXT_MUTED,
                fill=bool(q.shuffle),
            )

            if q.repeat == RepeatMode.ONE:
                set_icon_button_state(
                    self._repeat_btn,
                    glyph=PIcons.REPEAT_ONCE,
                    color=ACCENT,
                    fill=True,
                )
            elif q.repeat == RepeatMode.ALL:
                set_icon_button_state(
                    self._repeat_btn,
                    glyph=PIcons.REPEAT,
                    color=ACCENT,
                    fill=True,
                )
            else:
                set_icon_button_state(
                    self._repeat_btn,
                    glyph=PIcons.REPEAT,
                    color=TEXT_MUTED,
                    fill=False,
                )
            self._repeat_dot.visible = q.repeat != RepeatMode.OFF

            if publish:
                safe_update(self._play_btn)
                safe_update(self._mini_play_btn)
                safe_update(self._prev_btn)
                safe_update(self._next_btn)
                safe_update(self._shuffle_btn)
                safe_update(self._repeat_btn)
                safe_update(self._repeat_dot)
                self._ensure_disc_state()
                if playing and self._should_spin_disc() and hasattr(self._disc, "refresh_spin"):
                    self._disc.refresh_spin()

        muted = bool(getattr(self.player_bar, "_muted", False))
        vol = float(getattr(self.player_bar, "_volume", 1.0))
        vol_sig = (muted, round(vol, 4))
        if vol_sig != self._last_vol_sig:
            self._last_vol_sig = vol_sig
            self._vol_slider.value = 0.0 if muted else vol
            if muted or vol <= 0.0:
                self._mute_btn.icon_text.value = PIcons.SPEAKER_SLASH
                self._mute_btn.icon_text.color = ACCENT if muted else TEXT_MUTED
            elif vol < 0.5:
                self._mute_btn.icon_text.value = PIcons.SPEAKER_LOW
                self._mute_btn.icon_text.color = TEXT_MUTED
            else:
                self._mute_btn.icon_text.value = PIcons.SPEAKER_HIGH
                self._mute_btn.icon_text.color = TEXT_MUTED
            if publish:
                safe_update(self._vol_slider)
                safe_update(self._mute_btn)

        if self._show_right_setting and self._active_tab == _TAB_COLA:
            self._refresh_queue_view(update=publish)
        else:
            self._queue_dirty = True

        self._disc_holder.visible = self._show_disc_setting
        if publish and self.visible and (self.opacity or 0.0) > 0.0:
            self._ensure_disc_state()
        if hasattr(self, "_sleeve_scale_wrap"):
            target_scale = 1.0 if (playing or self._reduce_motion_setting) else 0.92
            cur_s = getattr(self._sleeve_scale_wrap.scale, "scale", 1.0)
            if cur_s != target_scale:
                self._sleeve_scale_wrap.scale = ft.Scale(target_scale)
                if publish:
                    safe_update(self._sleeve_scale_wrap)
        if publish:
            self._sync_scene_cava()
        if not self._scrubbing:
            pos = int(getattr(self.player_bar, "position_ms", 0) or 0)
            dur = int(getattr(self.player_bar, "duration_ms", 0) or 0)
            self._update_progress(pos, dur)

    # ── Barra de progreso y volumen locales ────────────────────────────

    _on_position = scene_transport._on_position
    _update_progress = scene_transport._update_progress
    _on_track_size_change = scene_transport._on_track_size_change
    _x_to_ms = scene_transport._x_to_ms
    _on_progress_tap = scene_transport._on_progress_tap
    _on_scrub_start = scene_transport._on_scrub_start
    _on_scrub_update = scene_transport._on_scrub_update
    _on_scrub_end = scene_transport._on_scrub_end
    _sync_track_actions = scene_actions._sync_track_actions
    _on_fav_click = scene_actions._on_fav_click
    _on_edit_meta_click = scene_actions._on_edit_meta_click
    _show_similar_tracks = scene_actions._show_similar_tracks
    _on_artist_line_click = scene_actions._on_artist_line_click
    _on_more_options_click = scene_actions._on_more_options_click
    _on_queue_show_more_click = scene_panel._on_queue_show_more_click
    _sync_scene_cava = scene_transport._sync_scene_cava
    _on_volume_change = scene_transport._on_volume_change
    _on_volume_change_end = scene_transport._on_volume_change_end

    def _safe_update(self) -> None:
        safe_update(self)

    def _safe_page_update(self) -> None:
        upd = getattr(self._page_ref, "update", None)
        if callable(upd):
            try:
                upd()
            except Exception:
                pass
