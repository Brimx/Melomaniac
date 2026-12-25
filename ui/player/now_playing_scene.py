"""
ui/player/now_playing_scene.py — Escena ampliada «Reproduciendo»
═══════════════════════════════════════════════════════════════════════
Vista a pantalla completa sobre ``page.overlay`` abierta al pulsar la
miniatura de ``PlayerBar``:
- Ambiente OLED Tier B: Pillow extrae hasta 4 dominantes fuera del bucle,
  elige los 2 de mayor separación tonal, aplica el tope OLED (Y ≤ 0.0136)
  una sola vez y realiza cross-fade por opacidad GPU entre dos ``Stack``
  estáticos con ``RadialGradient``. Se pausa al cerrar la escena, perder el
  foco de ventana o con ``reduce_motion`` activo.
- Disco de vinilo dividido en capa estática de surcos + capa giratoria
  vectorial (``VinylDisc`` compartido con ``PlayerBar``) encadenada en ``on_animation_end``.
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
from services import settings_store
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.widgets import (
    apply_paper_relief,
    app_text,
    empty_state,
    explicit_badge,
    fmt_ms as _fmt_ms,
    safe_update,
    section_label,
    sync_explicit_badge,
)
from ui.player.bar_layout import VinylDisc as _VinylDisc
from ui.player.cover_art import (
    cap_oled_luminance,
    extract_ambient_pair,
    extract_ascii_art,
    extract_blurred_backdrop,
    resolve_local_cover as _resolve_local_cover,
)
from ui.player.player_queue import (
    LyricsPane,
    QUEUE_RENDER_WINDOW,
    QUEUE_ROW_H,
    _TAB_COLA,
    _TAB_LETRA,
    _VALID_TABS,
    _load_queue_prefs,
    _read_setting,
    _save_queue_prefs,
    build_queue_row,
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
    CHIP_BG,
    FS_META,
    FS_SM,
    MOTION_AMBIENT_MS,
    MOTION_ENTER_MS,
    MOTION_EXIT_MS,
    MOTION_HOVER_MS,
    MOTION_PANEL_MS,
    PAPER_BG,
    PLAYER_PROGRESS_ANIM_MS,
    PLAYER_PROGRESS_H,
    PLAYER_TITLE_MARQUEE_HOLD_MS,
    PLAYER_TITLE_MARQUEE_PARK_MS,
    PLAYER_TITLE_MARQUEE_SLIDE_MS,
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
    is_light_theme,
)

_COVER_SIZE = 340
_COVER_FRAME_PAD = SPACE_3
_COVER_ART_SIZE = _COVER_SIZE - 2 * _COVER_FRAME_PAD
_DISC_SIZE = 300
_DISC_PEEK = 72
_LEFT_COL_W = 540
_RIGHT_COL_W = 680
_BODY_PAD_X = 56
_MINI_COVER_SIZE = 40
_ASCII_OLED_COLOR = cap_oled_luminance((200, 200, 200))
_SCENE_CACHE_MAX = 64
_SCENE_PROGRESS_MIN_DELTA_PX = 0.75
_SCENE_CAVA_INTERVAL_S = 1.0 / 10.0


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
        self._amb_phase = False
        self._amb_cycling = False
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
        self._track_width = 360.0
        self._scene_w = float(
            getattr(page, "width", 0)
            or getattr(getattr(page, "window", None), "width", 0)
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

        # ── Ambiente OLED estático (0 saveLayer, 0 CPU/frame en Flutter) ──
        self._amb_a1 = ft.Container(expand=True)
        self._amb_a2 = ft.Container(expand=True)
        self._amb_b1 = ft.Container(expand=True)
        self._amb_b2 = ft.Container(expand=True)
        self._amb_a = ft.Stack(
            expand=True,
            opacity=1.0,
            animate_opacity=None,
            controls=[self._amb_a1, self._amb_a2],
        )
        self._amb_b = ft.Stack(
            expand=True,
            visible=False,
            opacity=0.0,
            animate_opacity=None,
            controls=[self._amb_b1, self._amb_b2],
        )
        self._amb_blur_angle = 0.0
        self._amb_blur_spinning = False
        self._amb_blur_img = ft.Image(
            src=b"",
            fit=ft.BoxFit.COVER,
            opacity=0.38,
            gapless_playback=True,
            visible=False,
            expand=True,
        )
        self._amb_blur_rotator = ft.Container(
            content=self._amb_blur_img,
            expand=True,
            scale=ft.Scale(1.45),
            rotate=ft.Rotate(0.0, alignment=ft.Alignment.CENTER),
            animate_rotation=ft.Animation(MOTION_AMBIENT_MS * 2, ft.AnimationCurve.LINEAR),
            on_animation_end=self._on_ambient_blur_end,
        )
        self._amb_blur_clip = ft.Container(
            content=self._amb_blur_rotator,
            expand=True,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            visible=False,
        )
        self._amb_host = ft.Stack(
            expand=True,
            visible=False,
            fit=ft.StackFit.EXPAND,
            controls=[self._amb_blur_clip, self._amb_a, self._amb_b],
        )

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
        self._format_badge_txt = app_text(
            "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("medium")
        )
        self._format_badge = ft.Container(
            bgcolor=CHIP_BG,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
            right=SPACE_3,
            bottom=SPACE_3,
            visible=False,
            content=self._format_badge_txt,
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
            content=ft.Stack(
                controls=[
                    self._cover_thumb,
                    self._format_badge,
                ],
                expand=True,
            ),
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
            font_family=mono_family("light"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            visible=False,
        )

        self._pos_txt = app_text("0:00", size=11, color=TEXT_MUTED, font_family=mono_family("light"))
        self._rem_txt = app_text("-0:00", size=11, color=TEXT_MUTED, font_family=mono_family("light"))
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
            tooltip="Favorito",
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
            tooltip="Audio y efectos (EQ)",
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
        left_controls: list[ft.Control] = [
            cover_slot,
            ft.Container(height=SPACE_3 if _scene_compact else SPACE_4),
            meta_and_actions,
            ft.Container(height=SPACE_3),
            self._progress_row,
            ft.Container(height=SPACE_3),
            ft.Row(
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
            ),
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

        # ── Mini-cabecera compacta (ventana estrecha / móvil con panel abierto) ──
        self._mini_cover = ft.Container(
            width=_MINI_COVER_SIZE,
            height=_MINI_COVER_SIZE,
            border_radius=RADIUS_SHARP,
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
            expand=True,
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
        ap_init = bool(getattr(player_bar, "autoplay", False))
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
            self._mode_dock = ft.Container(
                alignment=ft.Alignment.CENTER,
                padding=ft.Padding.only(top=SPACE_3, left=SPACE_1, right=SPACE_1, bottom=SPACE_2),
                content=ft.Row(
                    controls=[
                        self._lyrics_mode_btn,
                        ft.Container(
                            expand=True,
                            alignment=ft.Alignment.CENTER,
                            content=self._output_device_btn,
                        ),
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
        self._close_btn_wrap = ft.Container(left=24, top=20, content=close_btn)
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
            color=_ASCII_OLED_COLOR,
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

    def _install_page_hooks(self) -> None:
        if self._handlers_installed:
            return
        self._handlers_installed = True
        win = getattr(self._page_ref, "window", None)
        if win is not None:
            self._prev_win_handler = getattr(win, "on_event", None)
            win.on_event = self._on_window_event
        self._prev_key_handler = getattr(self._page_ref, "on_keyboard_event", None)
        self._page_ref.on_keyboard_event = self._on_keyboard_event

    def _uninstall_page_hooks(self) -> None:
        if not self._handlers_installed:
            return
        self._handlers_installed = False
        win = getattr(self._page_ref, "window", None)
        if win is not None and getattr(win, "on_event", None) == self._on_window_event:
            win.on_event = self._prev_win_handler
        if getattr(self._page_ref, "on_keyboard_event", None) == self._on_keyboard_event:
            self._page_ref.on_keyboard_event = self._prev_key_handler

    def _on_window_event(self, e: Any) -> None:
        if callable(self._prev_win_handler):
            try:
                self._prev_win_handler(e)
            except Exception:
                pass
        ev_type = getattr(e, "type", None) or getattr(e, "data", None)
        ev_name = str(getattr(ev_type, "value", ev_type) or "").lower()
        if ev_name in ("blur", "hide", "minimize"):
            self._window_focused = False
            self._sync_motion_state()
        elif ev_name in ("focus", "show", "restore"):
            self._window_focused = True
            self._sync_motion_state(force_disc=True)

    def _on_keyboard_event(self, e: ft.KeyboardEvent) -> None:
        if self._is_open and getattr(e, "key", None) == "Escape":
            from ui.components.context_menu import dismiss_context_menu

            if not dismiss_context_menu(self._page_ref):
                self.close()
            return
        if callable(self._prev_key_handler):
            self._prev_key_handler(e)

    def _reload_motion_settings(self) -> None:
        from ui.mobile import is_compact

        self._show_disc_setting = bool(_read_setting("get_scene_show_disc", "scene_show_disc", True))
        self._show_amb_setting = bool(_read_setting("get_scene_ambient_bg", "scene_ambient_bg", True))
        self._reduce_motion_setting = bool(_read_setting("get_reduce_motion", "reduce_motion", False))
        if is_compact(self._page_ref):
            # En pantallas móviles empezamos mostrando portada + controles verticales;
            # el usuario alterna a Letra o Cola desde el dock inferior.
            self._show_right_setting = False
        else:
            self._show_right_setting = bool(
                _read_setting("get_scene_right_open", "scene_right_panel_open", True)
            )

    def _set_background_host_visible(self, visible: bool) -> None:
        """Oculta la app de fondo en Android mientras la escena cubre 100 % de pantalla."""
        from ui.mobile import is_android

        if not is_android(self._page_ref):
            return
        host = getattr(self._page_ref, "_ui_scale_host", None)
        if host is not None and getattr(host, "visible", True) != visible:
            host.visible = visible
            safe_update(host)

    def open(self) -> None:
        if self._disposed:
            return
        self._open_gen += 1
        gen = self._open_gen
        self._is_open = True
        self._window_focused = True
        sync_bar = getattr(self.player_bar, "_sync_bar_motion", None)
        if callable(sync_bar):
            sync_bar()
        self._install_page_hooks()
        self._reload_motion_settings()

        overlay = getattr(self._page_ref, "overlay", None)
        if isinstance(overlay, list) and self not in overlay:
            overlay.append(self)

        reduce = self._reduce_motion_setting
        self.animate_opacity = ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT) if self._fade_scene and not reduce else None
        self._set_body_motion(None if reduce else MOTION_PANEL_MS, opening=True)
        self.visible = True
        self.opacity = 0.0 if self.animate_opacity else 1.0
        if reduce:
            self._reset_body_motion()
        else:
            self._body.offset = ft.Offset(0, 0.05)
            self._body.scale = ft.Scale(scale_x=0.96, scale_y=0.96)
        self.refresh()
        self._apply_right_panel(animate=False)
        self._apply_tab_styles()
        self._letra_view.set_active_visibility(
            self._show_right_setting and self._active_tab == _TAB_LETRA, publish=False
        )
        try:
            from ui.components.widgets import _rescale_control_tree

            _rescale_control_tree(
                [self],
                settings_store.get_font_scale(),
                settings_store.get_ui_scale(),
            )
        except Exception:
            pass
        # A3: fijar el disco en su ángulo base al montar (visible=True) para que
        # AnimatedRotation en Flutter tenga frame inicial antes de iniciar el giro.
        self._disc.set_spinning(False)
        self._safe_page_update()

        if reduce:
            self._sync_motion_state(force_disc=True)
            self._set_background_host_visible(False)
        else:
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(self._reveal_open, gen)
                    return
                except Exception:
                    pass
            self.opacity = 1.0
            self._sync_motion_state(force_disc=True)
            self._safe_update()
            self._set_background_host_visible(False)

    async def _reveal_open(self, gen: int) -> None:
        await asyncio.sleep(0.05)
        if gen != self._open_gen or not self._is_open:
            return
        self.opacity = 1.0
        self._reset_body_motion()
        self._sync_motion_state(force_disc=False, defer_disc=True)
        self._safe_update()
        # Segundo frame real tras hacerse visible: arranca el giro limpiamente
        # desde 0.0 -> target para que AnimatedRotation en Flutter siempre interpole.
        await asyncio.sleep(0.12)
        if gen != self._open_gen or not self._is_open:
            return
        if self._should_spin_disc():
            self._disc.set_spinning(True)
        await asyncio.sleep(max(0.0, (MOTION_PANEL_MS / 1000.0) - 0.12))
        if gen == self._open_gen and self._is_open:
            self._set_background_host_visible(False)

    def _set_body_motion(self, duration_ms: int | None, *, opening: bool = True) -> None:
        """Anima posición y escala sin añadir otra capa de opacidad."""
        self._body.animate_opacity = None
        if duration_ms is None:
            self._body.animate_offset = None
            self._body.animate_scale = None
            return
        curve = ft.AnimationCurve.EASE_OUT if opening else ft.AnimationCurve.EASE_IN_OUT
        anim = ft.Animation(duration_ms, curve)
        self._body.animate_offset = anim
        self._body.animate_scale = anim

    def _reset_body_motion(self) -> None:
        self._body.offset = ft.Offset(0, 0)
        self._body.scale = ft.Scale(scale_x=1.0, scale_y=1.0)

    def close(self) -> None:
        if not self._is_open:
            return
        self._open_gen += 1
        gen = self._open_gen
        self._is_open = False
        self._set_background_host_visible(True)
        self._last_cover_url = None
        self._stop_title_marquee()
        self._letra_view.set_active_visibility(False)
        self._sync_motion_state()
        sync_bar = getattr(self.player_bar, "_sync_bar_motion", None)
        if callable(sync_bar):
            sync_bar(refresh_progress=True)

        reduce = bool(_read_setting("get_reduce_motion", "reduce_motion", False))
        self.animate_opacity = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT) if self._fade_scene and not reduce else None
        self._set_body_motion(None if reduce else MOTION_EXIT_MS, opening=False)
        self.opacity = 0.0 if self.animate_opacity else 1.0
        if not reduce:
            self._body.offset = ft.Offset(0, 0.03)
            self._body.scale = ft.Scale(scale_x=0.97, scale_y=0.97)
        self._safe_update()
        if reduce:
            self._detach_from_overlay()
            return
        run_task = getattr(self._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(self._hide_after_close, gen, MOTION_EXIT_MS)
                return
            except Exception:
                pass
        self._detach_from_overlay()

    def _detach_from_overlay(self) -> None:
        self.visible = False
        overlay = getattr(self._page_ref, "overlay", None)
        if isinstance(overlay, list) and self in overlay:
            try:
                overlay.remove(self)
            except ValueError:
                pass
            self._safe_page_update()
            return
        self._safe_update()

    async def _hide_after_close(self, gen: int, delay_ms: int = MOTION_PANEL_MS) -> None:
        await asyncio.sleep(delay_ms / 1000)
        if gen != self._open_gen or self._is_open:
            return
        self._detach_from_overlay()

    def dispose(self) -> None:
        self._disposed = True
        self._is_open = False
        self._set_background_host_visible(True)
        cava_task = getattr(self, "_scene_cava_task", None)
        if cava_task is not None and not cava_task.done():
            cava_task.cancel()
        self._scene_cava_task = None
        self._stop_title_marquee()
        self._disc.set_spinning(False)
        self._uninstall_page_hooks()
        self.player_bar.unsubscribe(self.refresh)
        unsub_pos = getattr(self.player_bar, "unsubscribe_position", None)
        if callable(unsub_pos):
            unsub_pos(self._on_position)
        self._letra_view.dispose()

    # ── Ambiente OLED Tier B y estado de movimiento ────────────────────

    def _should_animate_ambient(self) -> bool:
        # El cross-fade continuo de AnimatedOpacity full-screen dispara saveLayer()
        # a 120 Hz y dispara la VRAM en Windows (flutter#198550); el gradiente
        # radial OLED se mantiene estático a opacity=1.0 (0 saveLayer).
        return False

    def _should_spin_disc(self) -> bool:
        return (
            self._is_open
            and self._window_focused
            and bool(getattr(self.player_bar, "is_playing", False))
            and self._show_disc_setting
            and not self._reduce_motion_setting
            and bool(getattr(self._left_col, "visible", True))
        )

    def _ensure_disc_state(self) -> None:
        """Vigilante único del disco (A3): garantiza giro siempre que suene con foco y disco visible."""
        want = self._should_spin_disc()
        ensure_fn = getattr(self._disc, "ensure_spinning", None)
        if callable(ensure_fn):
            ensure_fn(want)
        else:
            self._disc.set_spinning(want)

    def _sync_motion_state(self, *, force_disc: bool = False, defer_disc: bool = False) -> None:
        self._reload_motion_settings()
        show_disc = self._show_disc_setting
        self._disc_holder.visible = show_disc
        want_spin = self._should_spin_disc()
        if not defer_disc:
            self._ensure_disc_state()
            if force_disc and want_spin and hasattr(self._disc, "refresh_spin"):
                self._disc.refresh_spin()
        if hasattr(self, "_sleeve_scale_wrap"):
            playing_now = bool(getattr(self.player_bar, "is_playing", False))
            target_scale = 1.0 if (playing_now or self._reduce_motion_setting) else 0.92
            self._sleeve_scale_wrap.scale = ft.Scale(target_scale)
            safe_update(self._sleeve_scale_wrap)
        self._sync_scene_cava()

        show_amb = self._show_amb_setting and not is_light_theme()
        reduce = self._reduce_motion_setting
        self._cover_switcher.duration = 0 if reduce else MOTION_ENTER_MS
        self._cover_switcher.reverse_duration = 0 if reduce else MOTION_EXIT_MS
        self._ascii_layer.visible = show_amb and bool(self._ascii_txt.value)
        if not show_amb or (self._amb_active_pair is None and not self._amb_blur_img.visible):
            self._amb_host.visible = False
            self._amb_cycling = False
            self._sync_ambient_blur_motion(False)
        else:
            self._amb_host.visible = True
            self._amb_cycling = False
            self._amb_a.animate_opacity = None
            self._amb_b.animate_opacity = None
            self._amb_a.opacity = 1.0
            self._amb_b.opacity = 0.0
            self._amb_b.visible = False
            want_blur_spin = (
                self._is_open
                and self._window_focused
                and bool(getattr(self.player_bar, "is_playing", False))
                and not reduce
                and bool(self._amb_blur_img.visible)
            )
            self._sync_ambient_blur_motion(want_blur_spin)
        self._safe_update()

    # ── Dock estilo Apple Music (dos botones toggle: Letra / Cola) ─────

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

    def _persist_right_open(self, is_open: bool) -> None:
        setter = getattr(settings_store, "set_scene_right_open", None)
        if callable(setter):
            try:
                setter(is_open)
            except Exception:
                pass

    def toggle_panel(self, tab: str) -> None:
        """Alterna Letra o Cola: pulsar el activo cierra; pulsar el otro cambia."""
        normalized = str(tab or _TAB_LETRA).lower()
        if normalized not in _VALID_TABS:
            normalized = _TAB_LETRA
        if self._show_right_setting and self._active_tab == normalized:
            self._close_right_panel()
            return

        was_open = self._show_right_setting
        tab_changed = normalized != self._active_tab
        self._active_tab = normalized
        if tab_changed:
            _save_queue_prefs(tab=normalized)
        self._show_right_setting = True
        if not was_open:
            self._persist_right_open(True)

        if self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)
        self._letra_view.set_active_visibility(self._is_open and self._active_tab == _TAB_LETRA, publish=False)

        if was_open and tab_changed:
            self._sync_mode_dock_styles(update=False)
            self._crossfade_tabs()
            self._safe_update()
        else:
            self._apply_tab_styles()
            self._apply_right_panel()

    def _close_right_panel(self) -> None:
        if not self._show_right_setting:
            return
        self._show_right_setting = False
        self._persist_right_open(False)
        self._letra_view.set_active_visibility(False)
        self._apply_right_panel()

    def _toggle_right_panel(self) -> None:
        """Compatibilidad: alterna la visibilidad del panel actual."""
        self.toggle_panel(self._active_tab)

    def _on_scene_resize(self, e: ft.LayoutSizeChangeEvent) -> None:
        """Reacomoda las columnas cuando cambia el ancho de la escena."""
        width = float(getattr(e, "width", 0) or 0)
        if width <= 0 or abs(width - self._scene_w) < 4:
            return
        self._scene_w = width
        self._apply_right_panel()

    def _apply_right_panel(self, *, animate: bool = True) -> None:
        """Reparte el ancho entre reproductor y panel Letra/Cola.

        En escritorio conviven en dos columnas; por debajo de
        ``SCENE_COMPACT_MAX_W`` el panel ocupa todo el ancho con una
        mini-cabecera de pista y el mismo dock inferior de dos botones.
        """
        from ui.mobile import is_android, is_compact

        show = self._show_right_setting
        reduce = self._reduce_motion_setting or not animate
        col = self._right_col
        mobile_compact = is_compact(self._page_ref)
        compact = (0 < self._scene_w < SCENE_COMPACT_MAX_W) or mobile_compact
        self._right_gen += 1
        gen = self._right_gen

        self._sync_mode_dock_styles()

        # En pantallas estrechas escalamos funda + vinilo en eje vertical (disco asomando abajo)
        # para aprovechar el ancho y mantener simetría horizontal perfecta.
        if mobile_compact or (0 < self._scene_w < 520):
            avail_w = self._scene_w if self._scene_w > 0 else float(getattr(self._page_ref, "width", 390) or 390)
            show_disc = bool(self._show_disc_setting)
            cov_sz = max(196, min(300, int(avail_w - 72)))
            art_sz = max(156, cov_sz - 2 * _COVER_FRAME_PAD)
            peek = int(round(cov_sz * 0.24)) if show_disc else 0
            disc_sz = int(round(cov_sz * 0.90))
            disc_scale = disc_sz / float(_DISC_SIZE)
            self._cover_box.width = cov_sz
            self._cover_box.height = cov_sz
            self._cover_box.top = 0
            self._cover_box.left = 0
            self._cover_thumb.width = art_sz
            self._cover_thumb.height = art_sz
            self._disc_holder.visible = show_disc
            self._disc_holder.scale = disc_scale
            self._disc_holder.left = (cov_sz - _DISC_SIZE) / 2.0
            self._disc_holder.top = cov_sz + peek - (_DISC_SIZE * (1.0 + disc_scale) / 2.0)
            self._sleeve_stack.width = cov_sz
            self._sleeve_stack.height = cov_sz + peek
        else:
            self._cover_box.width = _COVER_SIZE
            self._cover_box.height = _COVER_SIZE
            self._cover_box.top = _DISC_PEEK
            self._cover_box.left = 0
            self._cover_thumb.width = _COVER_ART_SIZE
            self._cover_thumb.height = _COVER_ART_SIZE
            self._disc_holder.visible = self._show_disc_setting
            self._disc_holder.scale = 1.0
            self._disc_holder.left = (_COVER_SIZE - _DISC_SIZE) / 2
            self._disc_holder.top = 0
            self._sleeve_stack.width = _COVER_SIZE
            self._sleeve_stack.height = _COVER_SIZE + _DISC_PEEK

        # El handle superior centrado (swipe-down) es solo de móvil/Android;
        # en escritorio se mantiene siempre la × en la esquina superior
        # izquierda, también con la ventana estrecha (compact por ancho).
        from ui.mobile import is_mobile_preview

        android = is_android(self._page_ref)
        mobile_mode = android or is_mobile_preview()
        # A4: sin «×» en móvil/Android (cierre por tirador discreto/swipe-down/Atrás)
        # y sin padding inferior manual extra — SafeArea ubica Letra/Cola automáticamente.
        self._close_btn_wrap.visible = not mobile_mode
        self._drag_handle_wrap.visible = mobile_mode
        self._body.padding = (
            ft.Padding.only(left=SPACE_4, right=SPACE_4, top=36 if mobile_mode else 44, bottom=SPACE_4)
            if compact
            else ft.Padding.symmetric(horizontal=_BODY_PAD_X, vertical=SPACE_5)
        )
        was_left_visible = bool(self._left_col.visible)
        new_left_visible = not (compact and show)
        self._columns_row.spacing = 0 if compact else SPACE_7
        self._left_col.visible = new_left_visible
        self._left_col.width = None if compact else _LEFT_COL_W
        self._left_col.expand = True if compact else None
        self._right_inner.width = None if compact else _RIGHT_COL_W
        self._compact_header.visible = bool(compact and show)
        safe_update(self._compact_header)

        if was_left_visible and not new_left_visible:
            # En compacto al abrir Letra/Cola Flutter desmonta _left_col:
            # pausar en el ángulo real evita que al volver nazca detenido o acelerado.
            self._disc.set_spinning(False)

        def _schedule_disc_resume() -> None:
            if was_left_visible or not new_left_visible:
                return
            if not self._should_spin_disc():
                self._disc.set_spinning(False)
                return
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(self._resume_disc_after_remount, gen)
                    return
                except Exception:
                    pass
            self._disc.set_spinning(True)

        if show and self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)

        if not show:
            if not compact and col.visible and not reduce:
                run_task = getattr(self._page_ref, "run_task", None)
                if callable(run_task):
                    try:
                        anim_out = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT)
                        col.animate = anim_out
                        col.animate_opacity = anim_out
                        col.animate_offset = anim_out
                        col.width = 0
                        col.opacity = 0.0
                        col.offset = ft.Offset(0.03, 0)
                        safe_update(col)
                        safe_update(self._left_col)
                        run_task(self._hide_right_panel, gen)
                        return
                    except Exception:
                        pass
            col.animate = None
            col.animate_opacity = None
            col.animate_offset = None
            col.expand = True if compact else None
            col.width = None if compact else 0
            col.opacity = 0.0
            col.offset = ft.Offset(0, 0)
            col.visible = False
            safe_update(col)
            safe_update(self._left_col)
            _schedule_disc_resume()
            return

        if compact:
            col.expand = True
            col.width = None
            col.animate = None
            if reduce:
                col.animate_opacity = None
                col.animate_offset = None
                col.opacity = 1.0
                col.offset = ft.Offset(0, 0)
                col.visible = True
                safe_update(col)
                safe_update(self._left_col)
                return
            anim_in = ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT)
            col.animate_opacity = anim_in
            col.animate_offset = anim_in
            if not col.visible:
                col.opacity = 0.0
                col.offset = ft.Offset(0, 0.04)
                col.visible = True
                safe_update(col)
                safe_update(self._left_col)
                run_task = getattr(self._page_ref, "run_task", None)
                if callable(run_task):
                    try:
                        run_task(self._reveal_compact_panel, gen)
                        return
                    except Exception:
                        pass
            col.opacity = 1.0
            col.offset = ft.Offset(0, 0)
            col.visible = True
            safe_update(col)
            safe_update(self._left_col)
            return

        col.expand = None
        if col.visible and col.width == _RIGHT_COL_W:
            col.offset = ft.Offset(0, 0)
            col.opacity = 1.0
            safe_update(col)
            safe_update(self._left_col)
            return

        anim_panel = None if reduce else ft.Animation(
            MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT
        )
        col.animate = anim_panel
        col.animate_opacity = anim_panel
        col.animate_offset = anim_panel
        col.width = _RIGHT_COL_W if reduce else 0
        col.opacity = 1.0 if reduce else 0.0
        col.offset = ft.Offset(0, 0) if reduce else ft.Offset(0.03, 0)
        col.visible = True
        safe_update(col)
        safe_update(self._left_col)
        if reduce:
            return
        run_task = getattr(self._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(self._reveal_right_panel, gen)
                return
            except Exception:
                pass
        self._reveal_right_panel_now()

    def _reveal_right_panel_now(self) -> None:
        self._right_col.width = _RIGHT_COL_W
        self._right_col.opacity = 1.0
        self._right_col.offset = ft.Offset(0, 0)
        safe_update(self._right_col)

    async def _reveal_right_panel(self, gen: int) -> None:
        await asyncio.sleep(0.05)
        if gen != self._right_gen or not self._show_right_setting:
            return
        self._reveal_right_panel_now()

    async def _reveal_compact_panel(self, gen: int) -> None:
        await asyncio.sleep(0.05)
        if gen != self._right_gen or not self._show_right_setting:
            return
        self._right_col.opacity = 1.0
        self._right_col.offset = ft.Offset(0, 0)
        safe_update(self._right_col)

    async def _resume_disc_after_remount(self, gen: int) -> None:
        """Espera un frame tras remontar `_left_col` para iniciar el giro a 1x."""
        await asyncio.sleep(0.05)
        if gen != self._right_gen or self._disposed:
            return
        self._disc.set_spinning(self._should_spin_disc())

    async def _hide_right_panel(self, gen: int) -> None:
        await asyncio.sleep(MOTION_EXIT_MS / 1000)
        if gen != self._right_gen or self._show_right_setting:
            return
        self._right_col.visible = False
        self._right_col.offset = ft.Offset(0, 0)
        safe_update(self._right_col)

    def _apply_ambient_pair(
        self,
        pair: tuple[str, str] | None,
        *,
        blur_bytes: bytes | None = None,
    ) -> None:
        self._amb_active_pair = pair
        has_blur = bool(blur_bytes) and settings_store.get_scene_blur_bg()
        if has_blur:
            self._amb_blur_img.src = blur_bytes
            self._amb_blur_img.visible = True
            self._amb_blur_clip.visible = True
        else:
            self._amb_blur_img.visible = False
            self._amb_blur_clip.visible = False
        if pair is None and not has_blur:
            self._amb_host.visible = False
            self._amb_cycling = False
            self._safe_update()
            return
        if pair is not None:
            c1, c2 = pair
            self._amb_a1.gradient = ft.RadialGradient(
                center=ft.Alignment(-0.6, 0.7),
                radius=0.95,
                colors=[c1, ft.Colors.TRANSPARENT],
                stops=[0.0, 1.0],
            )
            self._amb_a2.gradient = ft.RadialGradient(
                center=ft.Alignment(0.7, -0.75),
                radius=0.85,
                colors=[c2, ft.Colors.TRANSPARENT],
                stops=[0.0, 1.0],
            )
            self._amb_b1.gradient = ft.RadialGradient(
                center=ft.Alignment(0.65, 0.65),
                radius=0.95,
                colors=[c2, ft.Colors.TRANSPARENT],
                stops=[0.0, 1.0],
            )
            self._amb_b2.gradient = ft.RadialGradient(
                center=ft.Alignment(-0.65, -0.7),
                radius=0.85,
                colors=[c1, ft.Colors.TRANSPARENT],
                stops=[0.0, 1.0],
            )
            self._amb_a.visible = True
        else:
            self._amb_a.visible = False
        self._amb_host.visible = True
        self._amb_a.animate_opacity = None
        self._amb_b.animate_opacity = None
        self._amb_a.opacity = 1.0
        self._amb_b.opacity = 0.0
        self._amb_b.visible = False
        self._amb_phase = False
        self._amb_cycling = False
        if pair is not None and getattr(self, "_scene_cava", None) is not None:
            try:
                self._scene_cava.set_palette(pair)
            except Exception:
                pass
        safe_update(self._amb_host)
        self._sync_motion_state()

    def _sync_ambient_blur_motion(self, active: bool) -> None:
        """Rotación GPU lenta del fondo pre-difuminado (0 saveLayer, ~3 KB RAM)."""
        import math

        want = bool(active)
        if want and not self._amb_blur_spinning:
            self._amb_blur_spinning = True
            self._amb_blur_angle += math.tau
            self._amb_blur_rotator.animate_rotation = ft.Animation(
                MOTION_AMBIENT_MS * 2, ft.AnimationCurve.LINEAR
            )
            self._amb_blur_rotator.rotate = ft.Rotate(
                self._amb_blur_angle, alignment=ft.Alignment.CENTER
            )
            safe_update(self._amb_blur_rotator)
        elif not want and self._amb_blur_spinning:
            self._amb_blur_spinning = False
            self._amb_blur_rotator.animate_rotation = ft.Animation(
                MOTION_PANEL_MS, ft.AnimationCurve.EASE_OUT
            )
            safe_update(self._amb_blur_rotator)

    def _on_ambient_blur_end(self, _e=None) -> None:
        import math

        if not self._amb_blur_spinning or not self._is_open or self._reduce_motion_setting:
            self._amb_blur_spinning = False
            return
        if not bool(getattr(self.player_bar, "is_playing", False)):
            self._amb_blur_spinning = False
            return
        self._amb_blur_angle += math.tau
        self._amb_blur_rotator.rotate = ft.Rotate(
            self._amb_blur_angle, alignment=ft.Alignment.CENTER
        )
        safe_update(self._amb_blur_rotator)

    def _trigger_ambient_step(self) -> None:
        if not self._should_animate_ambient():
            self._amb_cycling = False
            return
        self._amb_cycling = True
        self._amb_phase = not self._amb_phase
        self._amb_a.opacity = 0.0 if self._amb_phase else 1.0
        self._amb_b.opacity = 1.0 if self._amb_phase else 0.0
        safe_update(self._amb_a)
        safe_update(self._amb_b)

    def _on_ambient_cycle_end(self, _e=None) -> None:
        if self._should_animate_ambient():
            self._trigger_ambient_step()
        else:
            self._amb_cycling = False

    def _apply_ascii_art(self, ascii_art: str | None) -> None:
        self._ascii_txt.value = ascii_art or ""
        self._ascii_layer.visible = bool(ascii_art) and self._show_amb_setting
        safe_update(self._ascii_layer)

    def _refresh_ambient_for_cover(self, img_url: str) -> None:
        if not self._is_open:
            return
        if img_url == self._last_cover_url:
            return
        self._last_cover_url = img_url
        self._amb_gen += 1
        gen = self._amb_gen
        if not img_url or not self._show_amb_setting:
            self._apply_ascii_art(None)
            self._apply_ambient_pair(None)
            return
        if img_url in self._amb_cache:
            self._apply_ascii_art(self._ascii_cache.get(img_url))
            self._apply_ambient_pair(
                self._amb_cache[img_url],
                blur_bytes=self._blur_cache.get(img_url),
            )
            return

        async def _load() -> None:
            def _worker() -> tuple[tuple[str, str] | None, str | None, bytes | None]:
                path = _resolve_local_cover(img_url)
                if path is None:
                    return None, None, None
                return (
                    extract_ambient_pair(path),
                    extract_ascii_art(path),
                    extract_blurred_backdrop(path) if settings_store.get_scene_blur_bg() else None,
                )

            pair, ascii_art, blur_bytes = await asyncio.to_thread(_worker)
            if gen != self._amb_gen or self._disposed:
                return
            if len(self._amb_cache) >= _SCENE_CACHE_MAX:
                self._amb_cache.pop(next(iter(self._amb_cache)), None)
            self._amb_cache[img_url] = pair
            if blur_bytes is not None:
                if len(self._blur_cache) >= _SCENE_CACHE_MAX:
                    self._blur_cache.pop(next(iter(self._blur_cache)), None)
                self._blur_cache[img_url] = blur_bytes
            if ascii_art is not None:
                if len(self._ascii_cache) >= _SCENE_CACHE_MAX:
                    self._ascii_cache.pop(next(iter(self._ascii_cache)), None)
                self._ascii_cache[img_url] = ascii_art
            self._apply_ascii_art(ascii_art)
            self._apply_ambient_pair(pair, blur_bytes=blur_bytes)

        try:
            asyncio.get_running_loop().create_task(_load())
        except RuntimeError:
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(_load)
                except Exception:
                    pass

    # ── Pestañas Cola/Letra y sincronización de barra ──────────────────

    def _apply_tab_styles(self) -> None:
        self._sync_mode_dock_styles(update=False)
        show_cola = self._active_tab == _TAB_COLA
        self._cola_view.visible = show_cola
        self._cola_view.opacity = 1.0 if show_cola else 0.0
        self._cola_view.offset = ft.Offset(0, 0)
        self._letra_view.visible = not show_cola
        self._letra_view.opacity = 0.0 if show_cola else 1.0
        self._letra_view.offset = ft.Offset(0, 0)

    def set_tab(self, tab: str) -> None:
        normalized = str(tab or _TAB_LETRA).lower()
        if normalized not in _VALID_TABS:
            normalized = _TAB_LETRA
        if normalized == self._active_tab:
            self._sync_mode_dock_styles()
            return
        self._active_tab = normalized
        _save_queue_prefs(tab=normalized)
        self._sync_mode_dock_styles(update=False)
        if self._show_right_setting and self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)
        self._letra_view.set_active_visibility(
            self._is_open and self._show_right_setting and self._active_tab == _TAB_LETRA, publish=False
        )
        self._crossfade_tabs()
        self._safe_update()

    def _crossfade_tabs(self) -> None:
        """Cruza Cola/Letra con desplazamiento corto y opacidad sin reparentar."""
        show_cola = self._active_tab == _TAB_COLA
        incoming = self._cola_view if show_cola else self._letra_view
        outgoing = self._letra_view if show_cola else self._cola_view
        if incoming is outgoing:
            return

        self._tab_gen += 1
        gen = self._tab_gen
        if self._reduce_motion_setting:
            incoming.animate_opacity = None
            incoming.animate_offset = None
            outgoing.animate_opacity = None
            outgoing.animate_offset = None
            incoming.visible = True
            incoming.opacity = 1.0
            incoming.offset = ft.Offset(0, 0)
            outgoing.visible = False
            outgoing.opacity = 0.0
            outgoing.offset = ft.Offset(0, 0)
            return

        dx = 0.03 if show_cola else -0.03
        incoming.animate_opacity = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
        incoming.animate_offset = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
        outgoing.animate_opacity = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT)
        outgoing.animate_offset = ft.Animation(MOTION_EXIT_MS, ft.AnimationCurve.EASE_IN_OUT)
        incoming.visible = True
        incoming.opacity = 0.0
        incoming.offset = ft.Offset(dx, 0)
        outgoing.visible = True
        outgoing.opacity = 0.0
        outgoing.offset = ft.Offset(-dx, 0)

        run_task = getattr(self._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(self._reveal_tab, gen, incoming, outgoing)
                return
            except Exception:
                pass
        self._reveal_tab_now(incoming, outgoing)

    def _reveal_tab_now(self, incoming: ft.Control, outgoing: ft.Control) -> None:
        incoming.opacity = 1.0
        incoming.offset = ft.Offset(0, 0)
        outgoing.visible = False
        outgoing.offset = ft.Offset(0, 0)
        safe_update(incoming)
        safe_update(outgoing)

    async def _reveal_tab(self, gen: int, incoming: ft.Control, outgoing: ft.Control) -> None:
        await asyncio.sleep(0.05)
        if gen != self._tab_gen:
            return
        incoming.opacity = 1.0
        incoming.offset = ft.Offset(0, 0)
        safe_update(incoming)
        await asyncio.sleep(MOTION_EXIT_MS / 1000)
        if gen != self._tab_gen:
            return
        outgoing.visible = False
        outgoing.offset = ft.Offset(0, 0)
        safe_update(outgoing)

    def _refresh_queue_view(self, *, update: bool = True) -> None:
        q = self.player_bar.queue
        items = q.ordered_tracks()
        cur: PlayableTrack | None = q.current
        cur_pos = int(getattr(q, "pos", -1))

        ap_on = bool(getattr(self.player_bar, "autoplay", False))
        if hasattr(self, "_queue_autoplay_btn"):
            self._queue_autoplay_btn.icon_text.color = ACCENT if ap_on else TEXT_MUTED
            self._queue_autoplay_btn.icon_text.font_family = FONT_TEXT
            self._queue_autoplay_btn.border = ft.Border.all(1, ACCENT if ap_on else BORDER_MUTED)
            self._queue_autoplay_btn.tooltip = t("player.radio.on" if ap_on else "player.radio.off")
        queue_sig = (
            tuple((id(pt), pt.path, pt.track.id) for pt in items),
            id(cur) if cur is not None else None,
            ap_on,
        )
        if not self._queue_dirty and queue_sig == self._last_queue_sig:
            return
        self._queue_dirty = False
        self._last_queue_sig = queue_sig

        self._queue_row_gen += 1
        gen_prefix = f"np{self._queue_row_gen}"
        self._queue_count_txt.value = tn(
            "player.queue.track_count_one",
            "player.queue.track_count_other",
            len(items),
        )
        if len(items) > QUEUE_RENDER_WINDOW:
            start = max(0, cur_pos - 10) if cur_pos >= 0 else 0
            end = min(len(items), start + QUEUE_RENDER_WINDOW)
            start = max(0, end - QUEUE_RENDER_WINDOW)
        else:
            start, end = 0, len(items)
        self._queue_window_offset = start
        rows: list[ft.Control] = []
        for idx in range(start, end):
            row_ctrl = build_queue_row(
                idx,
                items[idx],
                items[idx] is cur,
                self.player_bar,
                reorderable=True,
                key_prefix=gen_prefix,
            )
            if cur_pos >= 0 and idx < cur_pos:
                row_ctrl.opacity = 0.55
            rows.append(row_ctrl)
        self._queue_list.controls = rows
        self._queue_empty.visible = not items
        self._queue_list.visible = bool(items)
        if update:
            safe_update(self._queue_count_txt)
            safe_update(self._queue_list)
            safe_update(self._queue_empty)
        # Posiciona la pista actual arriba para ver las siguientes de inmediato;
        # al deslizar hacia arriba queda accesible el historial de pistas anteriores.
        if cur_pos >= start and self._is_open:
            target_px = float((cur_pos - start) * QUEUE_ROW_H)
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                async def _scroll_to_current(px: float = target_px) -> None:
                    try:
                        await asyncio.sleep(0.03)
                        if not self._disposed and self._is_open:
                            await self._queue_list.scroll_to(offset=px, duration=0)
                    except Exception:
                        pass

                try:
                    run_task(_scroll_to_current)
                except Exception:
                    pass

    def _on_reorder(self, e: ft.OnReorderEvent) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "medium")
        old_idx = getattr(e, "old_index", None)
        new_idx = getattr(e, "new_index", None)
        if old_idx is None or new_idx is None:
            return
        base = self._queue_window_offset
        self.player_bar.move_queue_item(base + int(old_idx), base + int(new_idx))

    def _stop_title_marquee(self) -> None:
        self._title_marquee_seq += 1
        task = self._title_marquee_task
        if task is not None and not task.done():
            task.cancel()
        self._title_marquee_task = None

    def _restart_title_marquee(self) -> None:
        self._stop_title_marquee()
        if self._disposed or not self._is_open or self._reduce_motion_setting:
            return
        run_task = getattr(self._page_ref, "run_task", None)
        if callable(run_task):
            try:
                self._title_marquee_task = run_task(
                    self._run_title_marquee, self._title_marquee_seq
                )
            except Exception:
                self._title_marquee_task = None

    async def _run_title_marquee(self, seq: int) -> None:
        row = getattr(self, "_title_row", None)
        if row is None:
            return
        try:
            await asyncio.sleep(PLAYER_TITLE_MARQUEE_PARK_MS / 1000.0)
            while not self._disposed and self._is_open and seq == self._title_marquee_seq:
                await row.scroll_to(
                    offset=-1,
                    duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                    curve=ft.AnimationCurve.EASE_IN_OUT,
                )
                await asyncio.sleep(
                    (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_HOLD_MS) / 1000.0
                )
                if self._disposed or not self._is_open or seq != self._title_marquee_seq:
                    return
                await row.scroll_to(
                    offset=0,
                    duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                    curve=ft.AnimationCurve.EASE_IN_OUT,
                )
                await asyncio.sleep(
                    (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_PARK_MS) / 1000.0
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        finally:
            if self._title_marquee_task is asyncio.current_task():
                self._title_marquee_task = None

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
        codec_raw = str(getattr(cur, "codec", "") or "").strip().lower()
        if codec_raw.startswith("mp4a"):
            codec = "AAC"
        else:
            codec = codec_raw.upper()
        parts: list[str] = []
        if container and codec and codec != container and container != "STREAM":
            parts.append(f"{container} · {codec}")
        elif container and container != "STREAM":
            parts.append(container)
        elif codec:
            parts.append(codec)
        bitrate = getattr(cur, "bitrate_kbps", None)
        if bitrate:
            parts.append(f"{int(bitrate)} kbps")
        sr = getattr(cur, "sample_rate", None)
        if sr:
            parts.append(f"{sr / 1000:.1f} kHz" if sr % 1000 else f"{sr // 1000} kHz")
        is_stream = bool(getattr(cur, "is_stream", False))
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

    def refresh(self) -> None:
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
                if is_stream:
                    self._format_badge.visible = False
                else:
                    self._format_badge_txt.value = cur.badge_text
                    self._format_badge.visible = True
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
                self._format_badge.visible = False
                self._tech_info_txt.value = ""
                self._tech_info_txt.visible = False
                self._refresh_ambient_for_cover("")
            safe_update(self._title_txt)
            safe_update(self._artist_txt)
            safe_update(self._tech_info_txt)
            safe_update(self._mini_title)
            safe_update(self._mini_artist)
            safe_update(self._format_badge)
            self._sync_track_actions(cur)
            self._disc.set_spinning(self._should_spin_disc())
            self._letra_view.refresh_track()

        transport_sig = (playing, has_queue, q.shuffle, q.repeat)
        if transport_sig != self._last_transport_sig:
            self._last_transport_sig = transport_sig
            play_glyph = PIcons.PAUSE if playing else PIcons.PLAY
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
            safe_update(self._vol_slider)
            safe_update(self._mute_btn)

        if self._show_right_setting and self._active_tab == _TAB_COLA:
            self._refresh_queue_view(update=True)
        else:
            self._queue_dirty = True

        self._disc_holder.visible = self._show_disc_setting
        if self.visible and (self.opacity or 0.0) > 0.0:
            self._ensure_disc_state()
        if hasattr(self, "_sleeve_scale_wrap"):
            target_scale = 1.0 if (playing or self._reduce_motion_setting) else 0.92
            cur_s = getattr(self._sleeve_scale_wrap.scale, "scale", 1.0)
            if cur_s != target_scale:
                self._sleeve_scale_wrap.scale = ft.Scale(target_scale)
                safe_update(self._sleeve_scale_wrap)
        self._sync_scene_cava()
        if not self._scrubbing:
            pos = int(getattr(self.player_bar, "position_ms", 0) or 0)
            dur = int(getattr(self.player_bar, "duration_ms", 0) or 0)
            self._update_progress(pos, dur)

    # ── Barra de progreso y volumen locales ────────────────────────────

    def _on_position(self, pos_ms: int, dur_ms: int) -> None:
        if not self._is_open or self._scrubbing:
            return
        self._update_progress(pos_ms, dur_ms)
        if self.visible and (self.opacity or 0.0) > 0.0:
            self._ensure_disc_state()

    def _update_progress(self, pos_ms: int, dur_ms: int) -> None:
        frac = max(0.0, min(1.0, pos_ms / dur_ms)) if dur_ms > 0 else 0.0
        new_w = frac * self._track_width
        pos_s = _fmt_ms(pos_ms)
        rem = max(0, dur_ms - pos_ms)
        rem_s = f"-{_fmt_ms(rem)}" if dur_ms > 0 else "-0:00"
        fill_changed = (
            self._scrubbing
            or pos_ms == 0
            or self._last_rendered_fill_w < 0.0
            or abs(new_w - self._last_rendered_fill_w) >= _SCENE_PROGRESS_MIN_DELTA_PX
        )
        pos_changed = pos_s != self._last_rendered_pos_txt
        rem_changed = rem_s != self._last_rendered_rem_txt
        if fill_changed:
            self._progress_fill.width = new_w
            self._last_rendered_fill_w = new_w
        if pos_changed:
            self._pos_txt.value = pos_s
            self._last_rendered_pos_txt = pos_s
        if rem_changed:
            self._rem_txt.value = rem_s
            self._last_rendered_rem_txt = rem_s
        if fill_changed or pos_changed or rem_changed:
            if fill_changed and not pos_changed and not rem_changed:
                safe_update(self._progress_fill)
            else:
                parent = getattr(self, "_progress_row", None)
                if parent is not None and safe_update(parent):
                    return
                if fill_changed:
                    safe_update(self._progress_fill)
                if pos_changed:
                    safe_update(self._pos_txt)
                if rem_changed:
                    safe_update(self._rem_txt)

    def _on_track_size_change(self, e: ft.LayoutSizeChangeEvent) -> None:
        try:
            w = float(e.width or 0.0)
        except (TypeError, ValueError):
            w = 0.0
        if w > 0:
            self._track_width = w
            self._last_rendered_fill_w = -1.0
            pos = self._scrub_ms if self._scrubbing else int(getattr(self.player_bar, "position_ms", 0) or 0)
            dur = int(getattr(self.player_bar, "duration_ms", 0) or 0)
            self._update_progress(pos, dur)

    def _x_to_ms(self, local_x: float) -> int:
        dur = int(getattr(self.player_bar, "duration_ms", 0) or 0)
        if dur <= 0 or self._track_width <= 0:
            return 0
        frac = max(0.0, min(1.0, local_x / self._track_width))
        return int(frac * dur)

    def _on_progress_tap(self, e: ft.TapEvent) -> None:
        pos = getattr(e, "local_position", None)
        x = float(getattr(pos, "x", 0.0) or 0.0)
        self.player_bar.seek_to(self._x_to_ms(x))

    def _on_scrub_start(self, _e) -> None:
        if int(getattr(self.player_bar, "duration_ms", 0) or 0) <= 0:
            return
        self._scrubbing = True
        self._scrub_ms = int(getattr(self.player_bar, "position_ms", 0) or 0)
        self._progress_fill.animate = None

    def _on_scrub_update(self, e: ft.DragUpdateEvent) -> None:
        if not self._scrubbing:
            return
        pos = getattr(e, "local_position", None)
        x = float(getattr(pos, "x", 0.0) or 0.0)
        self._scrub_ms = self._x_to_ms(x)
        dur = int(getattr(self.player_bar, "duration_ms", 0) or 0)
        self._update_progress(self._scrub_ms, dur)

    def _on_scrub_end(self, _e) -> None:
        if not self._scrubbing:
            return
        target = self._scrub_ms
        self._scrubbing = False
        self._progress_fill.animate = ft.Animation(
            PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT
        )
        self.player_bar.seek_to(target)

    def _sync_track_actions(self, cur) -> None:
        """Sincroniza Favorito y Editar metadatos (solo pista local) en Reproduciendo."""
        if not hasattr(self, "_fav_btn"):
            return
        tr = getattr(cur, "track", None) if cur is not None else None
        has_tr = tr is not None
        self._fav_btn.disabled = not has_tr
        self._more_btn.disabled = not has_tr
        is_fav = False
        if has_tr:
            try:
                from services import settings_store as _ss

                is_fav = bool(_ss.is_favorite_track(tr))
            except Exception:
                is_fav = False
        set_icon_button_state(
            self._fav_btn,
            color=ACCENT if is_fav else TEXT_MUTED,
            fill=is_fav,
        )
        src_path = (getattr(cur, "path", "") or getattr(tr, "source_path", "") or "") if cur is not None else ""
        is_local = bool(src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path))
        self._edit_meta_btn.visible = is_local
        safe_update(self._fav_btn)
        safe_update(self._edit_meta_btn)
        safe_update(self._more_btn)

    def _on_fav_click(self, _e=None) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        cur = getattr(getattr(self.player_bar, "queue", None), "current", None)
        tr = getattr(cur, "track", None) if cur is not None else None
        if tr is None:
            return
        try:
            from services import settings_store as _ss

            _ss.toggle_favorite_track(tr)
        except Exception:
            return
        self._sync_track_actions(cur)

    def _on_edit_meta_click(self, _e=None) -> None:
        cur = getattr(getattr(self.player_bar, "queue", None), "current", None)
        tr = getattr(cur, "track", None) if cur is not None else None
        if tr is None:
            return
        src_path = getattr(cur, "path", "") or getattr(tr, "source_path", "") or ""
        if not src_path or not os.path.isfile(src_path):
            return
        try:
            from ui.dialogs.metadata_editor import open_metadata_editor_dialog

            open_metadata_editor_dialog(self._page_ref, tr, audio_path=src_path)
        except Exception:
            pass

    def _show_similar_tracks(self, seed: PlayableTrack) -> None:
        from ui.components.widgets import app_dialog, close_dialog, dialog_action, notify

        async def _show() -> None:
            try:
                tracks = await self.player_bar.similar_tracks(seed)
            except Exception:
                tracks = []
            if self.player_bar.queue.current is not seed:
                return
            if not tracks:
                notify(self._page_ref, t("player.radio.empty"), kind="warn")
                return

            def _play(track) -> None:
                close_dialog(self._page_ref, dlg)
                self.player_bar.play_single_track(track)

            rows = [
                ft.Row(
                    controls=[
                        ft.Column([
                            app_text(track.name, max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
                            app_text(track.artist, color=TEXT_MUTED, max_lines=1,
                                     overflow=ft.TextOverflow.ELLIPSIS),
                        ], spacing=0, tight=True, expand=True),
                        app_icon_button(
                            PIcons.PLAY, tooltip=t("player.radio.play_result", name=track.name),
                            on_click=lambda _e, item=track: _play(item),
                        ),
                        app_icon_button(
                            PIcons.QUEUE, tooltip=t("player.radio.queue_result", name=track.name),
                            on_click=lambda _e, item=track: self.player_bar.enqueue_track(item),
                        ),
                    ],
                    spacing=SPACE_1,
                )
                for track in tracks
            ]
            from ui.components.widgets import show_dialog

            dlg = app_dialog(
                t("player.radio.similar"), ft.Column(rows, tight=True, spacing=SPACE_1),
                [dialog_action(t("player.radio.close"), lambda _e: close_dialog(self._page_ref, dlg))],
                icon=PIcons.SPARKLE, scrollable=True, page=self._page_ref,
            )
            show_dialog(self._page_ref, dlg)

        self.player_bar._spawn_ui_task(_show())

    def _on_artist_line_click(self, e=None) -> None:
        """Al tocar artista/álbum en Reproduciendo, ofrece ir a artista o álbum (D1)."""
        from ui.components.context_menu import ContextMenuAction, show_context_menu

        cur = getattr(getattr(self.player_bar, "queue", None), "current", None)
        tr = getattr(cur, "track", None) if cur is not None else None
        if tr is None or self._page_ref is None:
            return
        artist_name = str(getattr(tr, "artist", "") or "").strip()
        album_name = str(getattr(tr, "album", "") or "").strip()
        plat = str(getattr(tr, "platform", "") or "")
        on_art = getattr(self.player_bar, "_on_view_artist", None)
        on_alb = getattr(self.player_bar, "_on_view_album", None)
        actions: list[ContextMenuAction] = []
        if artist_name and callable(on_art):
            actions.append(
                ContextMenuAction(
                    t("search.btn.view_artist"),
                    icon=PIcons.MUSIC_NOTES,
                    on_click=lambda a=artist_name, p=plat, fn=on_art: fn(a, p),
                )
            )
        if album_name and callable(on_alb):
            actions.append(
                ContextMenuAction(
                    t("search.btn.view_album"),
                    icon=PIcons.DISC,
                    on_click=lambda alb=album_name, a=artist_name, p=plat, fn=on_alb: fn(alb, a, p),
                )
            )
        src_pl = getattr(self.player_bar, "_source_playlist", None)
        on_open_pl = getattr(self.player_bar, "_on_open_playlist", None)
        if src_pl is not None and callable(on_open_pl):
            pl_name = str(getattr(src_pl, "name", "") or "").strip()
            pl_label = t("player.scene.go_to_playlist_named", name=pl_name) if pl_name else t("player.scene.go_to_playlist")
            actions.append(
                ContextMenuAction(
                    pl_label,
                    icon=PIcons.PLAYLIST,
                    on_click=lambda s=src_pl, fn=on_open_pl: (self.close(), fn(s)),
                    divider_before=bool(actions),
                )
            )
        if not actions:
            return
        if len(actions) == 1 and actions[0].on_click is not None:
            actions[0].on_click()
            return
        pos = getattr(e, "global_position", None) if e is not None else None
        gx = getattr(pos, "x", None) if pos is not None else getattr(e, "global_x", None)
        gy = getattr(pos, "y", None) if pos is not None else getattr(e, "global_y", None)
        show_context_menu(
            self._page_ref,
            actions,
            x=gx,
            y=gy,
            title=artist_name or album_name,
        )

    def _on_more_options_click(self, _e=None) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        cur = getattr(getattr(self.player_bar, "queue", None), "current", None)
        tr = getattr(cur, "track", None) if cur is not None else None
        if tr is None or self._page_ref is None:
            return
        src_path = getattr(cur, "path", "") or getattr(tr, "source_path", "") or ""
        is_local = bool(src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path))
        sheet_ref: dict[str, ft.BottomSheet | None] = {"sheet": None}

        def _close_sheet() -> None:
            sh = sheet_ref["sheet"]
            if sh is not None:
                sh.open = False
                safe_update(sh)

        def _opt(icon_glyph: str, label: str, handler) -> ft.Container:
            return ft.Container(
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2 + 2),
                ink=True,
                on_click=lambda _ev: (_close_sheet(), handler()),
                content=ft.Row(
                    controls=[
                        app_icon(icon_glyph, size=18, color=TEXT_PRIMARY),
                        app_text(label, size=14, color=TEXT_PRIMARY, font_family=FONT_TEXT, expand=True),
                    ],
                    spacing=SPACE_3,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )

        opts: list[ft.Control] = [
            _opt(PIcons.HEART, "Añadir o quitar de Favoritos", self._on_fav_click),
            _opt(PIcons.EQUALIZER, t("player.audio.panel_label"), self.player_bar.open_audio_effects_dialog),
            _opt(PIcons.BROADCAST, t("player.radio.start"), lambda: self.player_bar.start_radio(tr)),
            _opt(PIcons.SPARKLE, t("player.radio.similar"), lambda: self._show_similar_tracks(cur)),
        ]
        src_pl = getattr(self.player_bar, "_source_playlist", None)
        on_open_pl = getattr(self.player_bar, "_on_open_playlist", None)
        if src_pl is not None and callable(on_open_pl):
            pl_name = str(getattr(src_pl, "name", "") or "").strip()
            opts.append(_opt(
                PIcons.PLAYLIST,
                t("player.scene.go_to_playlist_named", name=pl_name) if pl_name else t("player.scene.go_to_playlist"),
                lambda s=src_pl, fn=on_open_pl: (self.close(), fn(s)),
            ))
        tr_artist = str(getattr(tr, "artist", "") or "").strip()
        tr_album = str(getattr(tr, "album", "") or "").strip()
        tr_plat = str(getattr(tr, "platform", "") or "")
        on_art = getattr(self.player_bar, "_on_view_artist", None)
        on_alb = getattr(self.player_bar, "_on_view_album", None)
        if tr_artist and callable(on_art):
            opts.append(_opt(
                PIcons.MUSIC_NOTES,
                t("search.btn.view_artist"),
                lambda a=tr_artist, p=tr_plat, fn=on_art: fn(a, p),
            ))
        if tr_album and callable(on_alb):
            opts.append(_opt(
                PIcons.DISC,
                t("search.btn.view_album"),
                lambda alb=tr_album, a=tr_artist, p=tr_plat, fn=on_alb: fn(alb, a, p),
            ))
        from ui.mobile import is_compact

        if is_compact(self._page_ref):
            opts.append(_opt(
                PIcons.ARROWS_CLOCKWISE,
                t("player.radio.on" if self.player_bar.autoplay else "player.radio.off"),
                self.player_bar.toggle_autoplay,
            ))
        if callable(getattr(self.player_bar, "_on_add_to_playlist", None)):
            opts.append(_opt(
                PIcons.PLAYLIST,
                t("search.detail.add_to_playlist"),
                lambda: self.player_bar._on_add_to_playlist(tr),
            ))
        if not is_local and getattr(self.player_bar, "_app_state", None) is not None:
            opts.append(_opt(
                PIcons.DOWNLOAD_SIMPLE,
                t("playlist_detail.menu.download_track"),
                self.player_bar.download_active_track,
            ))
        if getattr(tr, "source_url", ""):
            from ui.components.widgets import open_external

            opts.append(_opt(
                PIcons.ARROW_SQUARE_OUT,
                t("playlist_detail.menu.open_origin"),
                lambda url=tr.source_url: open_external(self._page_ref, url),
            ))
        if is_local:
            opts.append(_opt(PIcons.PENCIL_SIMPLE, "Editar metadatos", self._on_edit_meta_click))
        def _cleanup_sheet() -> None:
            sh = sheet_ref["sheet"]
            if sh is None:
                return
            if hasattr(self._page_ref, "overlay") and isinstance(self._page_ref.overlay, list) and sh in self._page_ref.overlay:
                try:
                    self._page_ref.overlay.remove(sh)
                except ValueError:
                    pass
            sheet_ref["sheet"] = None

        from ui.components.widgets import sheet_drag_handle

        sheet = ft.BottomSheet(
            bgcolor=BG_PANEL,
            dismissible=True,
            draggable=True,
            scrollable=True,
            show_drag_handle=False,
            use_safe_area=True,
            on_dismiss=lambda _e: _cleanup_sheet(),
            content=ft.SafeArea(
                avoid_intrusions_top=False,
                content=ft.Container(
                    bgcolor=BG_PANEL,
                    padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_1, bottom=SPACE_3),
                    content=ft.Column(
                        controls=[sheet_drag_handle(on_dismiss=_close_sheet), *opts],
                        spacing=SPACE_1,
                        tight=True,
                    ),
                ),
            ),
        )
        sheet_ref["sheet"] = sheet
        if hasattr(self._page_ref, "overlay") and isinstance(self._page_ref.overlay, list):
            self._page_ref.overlay.append(sheet)
        sheet.open = True
        safe_update(self._page_ref)

    def _sync_scene_cava(self) -> None:
        """Activa o detiene el CAVA simulado compacto (0 CPU en pausa o cerrada)."""
        cava = getattr(self, "_scene_cava", None)
        if cava is None:
            return
        want = (
            self._is_open
            and self._window_focused
            and bool(getattr(self.player_bar, "is_playing", False))
            and not self._reduce_motion_setting
            and not self._disposed
        )
        if not want:
            self._scene_cava_seq += 1
            task = getattr(self, "_scene_cava_task", None)
            if task is not None and not task.done():
                task.cancel()
            self._scene_cava_task = None
            active = self._is_open and not self._reduce_motion_setting
            if self._scene_cava_resting != active:
                self._scene_cava_resting = active
                try:
                    cava.set_resting(active=active)
                    safe_update(cava)
                except Exception:
                    pass
            return
        self._scene_cava_resting = None
        task = getattr(self, "_scene_cava_task", None)
        if task is not None and not task.done():
            return
        self._scene_cava_seq += 1
        seq = self._scene_cava_seq
        from ui.mobile import is_android

        cava_interval = _SCENE_CAVA_INTERVAL_S * (1.6 if is_android(self._page_ref) else 1.0)

        async def _loop() -> None:
            phase = 0.0
            try:
                while (
                    seq == self._scene_cava_seq
                    and not self._disposed
                    and self._is_open
                    and self._window_focused
                    and bool(getattr(self.player_bar, "is_playing", False))
                ):
                    spec = getattr(self.player_bar, "_current_spectrum", None)
                    pos_ms = int(getattr(self.player_bar, "position_ms", 0) or 0)
                    bar_count = getattr(cava, "_bar_count", 0)
                    targets = (
                        spec.sample_at(pos_ms, bar_count)
                        if spec is not None and bar_count > 0
                        else None
                    )
                    cava.step(phase, playing=True, targets=targets)
                    if hasattr(cava, "update_canvas"):
                        cava.update_canvas()
                    else:
                        safe_update(cava)
                    phase += 0.28
                    await asyncio.sleep(cava_interval)
            except asyncio.CancelledError:
                return
            except Exception:
                return

        run_task = getattr(self._page_ref, "run_task", None)
        if callable(run_task):
            try:
                self._scene_cava_task = run_task(_loop)
            except Exception:
                self._scene_cava_task = None

    def _on_volume_change(self, e: ft.ControlEvent) -> None:
        try:
            val = float(e.control.value or 0.0)
        except (TypeError, ValueError):
            val = 1.0
        self.player_bar.set_volume_level(val, persist=False)

    def _on_volume_change_end(self, e: ft.ControlEvent) -> None:
        try:
            val = float(e.control.value or 0.0)
        except (TypeError, ValueError):
            val = 1.0
        self.player_bar.set_volume_level(val, persist=True)

    def _safe_update(self) -> None:
        safe_update(self)

    def _safe_page_update(self) -> None:
        upd = getattr(self._page_ref, "update", None)
        if callable(upd):
            try:
                upd()
            except Exception:
                pass
