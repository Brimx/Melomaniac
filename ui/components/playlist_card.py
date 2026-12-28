"""
ui/playlist_card.py — Card Biblioteca con cover single/grilla, nombre, count, estado caché
Reusa tokens OLED, Shimmer opcional, sin controles raros.
"""

from __future__ import annotations

from typing import Any, Callable, Optional, Sequence

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from core.library_models import LibraryLoadState, PlaylistSummary
from ui.theme.fonts import FONT_HEADLINE_BOLD, font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.components.song_row import _thumb_content_for
from ui.theme.tokens import (
    ACCENT, CARD_MENU_HIT_H, CARD_MENU_HIT_W, BG_HOVER, BG_SURFACE, BORDER_CONTROL, BORDER_LIGHT, BORDER_MUTED,
    ERROR_COL, FS_META, MOTION_HOVER_MS, RADIUS_SHARP, RADIUS_SM,
    SKELETON_DARK, SPACE_0, SPACE_1, SPACE_2, SPACE_4, SPACE_5, TEXT_MUTED, TEXT_PRIMARY, WARNING,
)
from ui.components.widgets import (
    apply_paper_relief,
    control_page,
    open_external,
    safe_update,
)
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    wrap_with_context_menu,
)


PLATFORM_ICONS = {
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
    LOCAL_LIBRARY_LABEL: PIcons.FOLDER,
}


def short_platform_name(platform: str) -> str:
    """Nombre que cabe en una pestaña o en el pie de una tarjeta."""
    if platform == LOCAL_LIBRARY_LABEL:
        return t("library.source.local")
    return {"YouTube Music": "YouTube", "Apple Music": "Apple"}.get(platform, platform)


def _fmt_duration_short(total_ms: int) -> str:
    """Formatea una duración total en ms de forma compacta para tarjetas."""
    total_sec = max(0, int(total_ms or 0)) // 1000
    if total_sec <= 0:
        return ""
    mins = total_sec // 60
    if mins < 60:
        return t("components.playlist_card.dur_min", mins=max(1, mins))
    hours, rem_mins = divmod(mins, 60)
    if rem_mins:
        return t("components.playlist_card.dur_hm", hours=hours, mins=f"{rem_mins:02d}")
    return t("components.playlist_card.dur_h", hours=hours)


def _cover_single(url: str, size: int = 140) -> ft.Container:
    content = _thumb_content_for(url, box=size, icon_size=28)
    return ft.Container(
        width=size,
        height=size,
        border_radius=RADIUS_SM,
        bgcolor=SKELETON_DARK,
        border=ft.Border.all(1, BORDER_MUTED),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        alignment=ft.Alignment.CENTER,
        content=content,
    )


def _cover_grid(urls: list[str], size: int = 140) -> ft.Container:
    # hasta 4 covers en 2x2
    cells = []
    for i in range(4):
        url = urls[i] if i < len(urls) else ""
        c = _thumb_content_for(url, box=(size - 2) // 2, icon_size=16)
        cells.append(ft.Container(expand=True, bgcolor=SKELETON_DARK, clip_behavior=ft.ClipBehavior.ANTI_ALIAS, border_radius=RADIUS_SHARP, alignment=ft.Alignment.CENTER, content=c))
    return ft.Container(
        width=size,
        height=size,
        border_radius=RADIUS_SM,
        border=ft.Border.all(1, BORDER_MUTED),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=ft.Column(controls=[
            ft.Row(controls=cells[0:2], spacing=SPACE_1, expand=True),
            ft.Row(controls=cells[2:4], spacing=SPACE_1, expand=True),
        ], spacing=SPACE_1, expand=True),
    )


class PlaylistCard(ft.Container):
    def __init__(
        self,
        summary: PlaylistSummary,
        state: LibraryLoadState = LibraryLoadState.READY,
        on_tap=None,
        *,
        on_play: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_shuffle_play: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_add_to_queue: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_download: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_open_external: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_add_songs: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_load_in_gestion: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_toggle_pin: Optional[Callable[[PlaylistSummary], Any]] = None,
        is_pinned: bool = False,
        on_remove: Optional[Callable[[PlaylistSummary], Any]] = None,
        on_toggle_favorite: Optional[Callable[[PlaylistSummary], Any]] = None,
        is_favorite: bool = False,
        extra_actions: Sequence[ContextMenuAction] | Callable[[], Sequence[ContextMenuAction]] | None = None,
        subtitle_line2: Optional[str] = None,
        compact_subtitle: Optional[str] = None,
        show_count: bool = True,
        card_width: int = 160,
        compact_footer: bool = False,
        touch_menu: bool = False,
    ):
        self.summary = summary
        self._on_tap = on_tap
        self._on_play = on_play
        self._on_shuffle_play = on_shuffle_play
        self._on_add_to_queue = on_add_to_queue
        self._on_download = on_download
        self._on_open_external = on_open_external
        self._on_add_songs = on_add_songs
        self._on_load_in_gestion = on_load_in_gestion
        self._on_toggle_pin = on_toggle_pin
        self._is_pinned = bool(is_pinned)
        self._on_remove = on_remove
        self._on_toggle_favorite = on_toggle_favorite
        self._is_favorite = bool(is_favorite)
        self._extra_actions = extra_actions if callable(extra_actions) else tuple(extra_actions or ())

        resolved_w = max(120, int(card_width or 160))
        cover_size = max(100, resolved_w - 20)
        custom_cover = ""
        try:
            from services import settings_store as _ss

            custom_cover = _ss.get_playlist_custom_cover(summary.platform, summary.id)
        except Exception:
            custom_cover = ""
        if custom_cover:
            self._cover_box = _cover_single(custom_cover, size=cover_size)
        elif len(summary.cover_urls) >= 2:
            self._cover_box = _cover_grid(summary.cover_urls[:4], size=cover_size)
        else:
            self._cover_box = _cover_single(summary.cover_urls[0] if summary.cover_urls else "", size=cover_size)

        badge = None
        if state == LibraryLoadState.STALE:
            badge = ft.Container(content=ft.Text(t("components.playlist_card.badge_cache"), size=FS_META, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD), bgcolor=ft.Colors.with_opacity(0.85, WARNING), padding=ft.Padding.symmetric(horizontal=6, vertical=2), border_radius=RADIUS_SM)
        elif state == LibraryLoadState.ERROR:
            badge = ft.Container(content=ft.Text(t("components.playlist_card.badge_error"), size=FS_META, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD), bgcolor=ft.Colors.with_opacity(0.85, ERROR_COL), padding=ft.Padding.symmetric(horizontal=6, vertical=2), border_radius=RADIUS_SM)

        stack_controls: list[ft.Control] = [self._cover_box]
        if badge is not None:
            stack_controls.append(ft.Container(content=badge, alignment=ft.Alignment.TOP_RIGHT, padding=ft.Padding.all(6)))

        cover_stack = ft.Stack(
            width=cover_size,
            height=cover_size,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            controls=stack_controls,
        )

        name = ft.Text(
            summary.name,
            size=13,
            color=TEXT_PRIMARY,
            font_family=font_family_for(summary.name, "semibold"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        dur_label = _fmt_duration_short(getattr(summary, "total_duration_ms", 0))
        if summary.track_count is not None:
            tracks_lbl = tn(
                "components.playlist_card.tracks_one",
                "components.playlist_card.tracks_other",
                summary.track_count,
            )
            line1_text = (
                f"{tracks_lbl} · {dur_label}"
                if dur_label
                else tracks_lbl
            )
        else:
            line1_text = dur_label or t("components.playlist_card.count_on_open")
        line2_default = (
            t("components.playlist_card.synced_at", date=str(summary.synced_at)[:10])
            if getattr(summary, "synced_at", "")
            else summary.platform
        )
        line2_val = subtitle_line2 if subtitle_line2 is not None else line2_default

        meta_line1 = ft.Text(
            line1_text,
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        meta_line2 = ft.Text(
            line2_val,
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )

        meta_controls: list[ft.Control] = []
        if show_count:
            meta_controls.append(meta_line1)
        if line2_val:
            meta_controls.append(meta_line2)

        actions = self.context_actions()
        self._menu_btn = build_context_menu_button(
            self.context_actions,
            tooltip=t("components.playlist_card.options_tooltip"),
            width=24,
            height=24,
            icon_size=15,
            visible=bool(actions),
            compact_target=False,
        )
        overlay_menu = compact_footer and touch_menu and bool(actions)
        if overlay_menu:
            self._menu_btn = build_context_menu_button(
                self.context_actions,
                tooltip=t("components.playlist_card.options_tooltip"),
                width=CARD_MENU_HIT_W,
                height=CARD_MENU_HIT_H,
                icon_size=15,
                compact_target=False,
            )
        pad = 10
        if compact_footer:
            name.expand = True
            count_text = str(compact_subtitle or "").strip()
            if not count_text and show_count and summary.track_count is not None:
                count_text = tracks_lbl
            # El nombre del servicio se corta a 3 columnas: va el ícono y el tooltip.
            service_line = ft.Container(
                height=SPACE_4,
                tooltip=summary.platform,
                content=ft.Row(
                    controls=[
                        app_icon(PLATFORM_ICONS.get(summary.platform, PIcons.FOLDER), size=14, color=TEXT_MUTED),
                        ft.Text(
                            count_text or short_platform_name(summary.platform),
                            size=FS_META,
                            color=TEXT_MUTED,
                            font_family=mono_family("regular"),
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                    ],
                    spacing=SPACE_1,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            col = ft.Column(
                controls=[
                    cover_stack,
                    ft.Row(
                        controls=[name, ft.Container(width=SPACE_5) if overlay_menu else self._menu_btn],
                        height=SPACE_5,
                        spacing=SPACE_1,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    service_line,
                ],
                spacing=SPACE_1,
                tight=True,
            )
        else:
            footer = ft.Row(
                controls=[
                    ft.Column(controls=meta_controls, spacing=SPACE_0, tight=True, expand=True),
                    self._menu_btn,
                ],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.END,
            )
            col = ft.Column(controls=[cover_stack, name, footer], spacing=SPACE_2, tight=True)
        if overlay_menu:
            # El ⋮ flota sobre la tarjeta, centrado donde se veía: no le suma alto.
            col = ft.Stack(
                controls=[
                    ft.Container(content=col, padding=pad),
                    ft.Container(
                        content=self._menu_btn,
                        right=pad + SPACE_5 / 2 - CARD_MENU_HIT_W / 2,
                        bottom=pad + SPACE_4 + SPACE_1 + SPACE_5 / 2 - CARD_MENU_HIT_H / 2,
                    ),
                ],
            )
        content = wrap_with_context_menu(
            col,
            self.context_actions,
            title=summary.name,
            get_page=lambda: control_page(self),
        )
        super().__init__(
            content=content,
            width=resolved_w,
            bgcolor=BG_SURFACE,
            border_radius=RADIUS_SM,
            padding=ft.Padding.all(0 if overlay_menu else pad),
            ink=True,
            on_click=lambda e: on_tap(summary) if on_tap else None,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            animate_scale=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_hover=self._on_hover,
        )
        apply_paper_relief(self)
        self._isolated = True

    def context_actions(self) -> list[ContextMenuAction]:
        """Construye las acciones contextuales disponibles para esta tarjeta."""
        summary = self.summary
        actions: list[ContextMenuAction] = []
        if self._on_tap is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_open"),
                    icon=PIcons.FOLDER_OPEN,
                    on_click=lambda: self._on_tap(summary),
                )
            )
        if self._on_play is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_play"),
                    icon=PIcons.PLAY,
                    on_click=lambda: self._on_play(summary),
                )
            )
        if self._on_shuffle_play is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_shuffle"),
                    icon=PIcons.SHUFFLE,
                    on_click=lambda: self._on_shuffle_play(summary),
                )
            )
        if self._on_add_to_queue is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_add_queue"),
                    icon=PIcons.QUEUE,
                    on_click=lambda: self._on_add_to_queue(summary),
                )
            )
        if self._on_download is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_download"),
                    icon=PIcons.DOWNLOAD_SIMPLE,
                    on_click=lambda: self._on_download(summary),
                )
            )
        if self._on_toggle_pin is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_unpin")
                    if self._is_pinned
                    else t("components.playlist_card.action_pin"),
                    icon=PIcons.PUSH_PIN_SLASH if self._is_pinned else PIcons.PUSH_PIN,
                    on_click=lambda: self._on_toggle_pin(summary),
                )
            )
        if self._on_toggle_favorite is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_unfavorite")
                    if self._is_favorite
                    else t("components.playlist_card.action_favorite"),
                    icon=PIcons.HEART,
                    on_click=lambda: self._on_toggle_favorite(summary),
                )
            )
        if self._on_open_external is not None or summary.external_url:
            def _open_ext() -> None:
                if self._on_open_external is not None:
                    self._on_open_external(summary)
                else:
                    open_external(control_page(self), summary.external_url or "")

            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_open_external"),
                    icon=PIcons.ARROW_SQUARE_OUT,
                    on_click=_open_ext,
                )
            )
        if self._on_add_songs is not None:
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_add_songs"),
                    icon=PIcons.PLUS,
                    on_click=lambda: self._on_add_songs(summary),
                )
            )
        if self._on_load_in_gestion is not None:
            actions.append(
                ContextMenuAction(
                    t("search.detail.load_in_gestion"),
                    icon=PIcons.ARROWS_LEFT_RIGHT,
                    on_click=lambda: self._on_load_in_gestion(summary),
                )
            )
        if self._on_remove is not None:
            if summary.platform == LOCAL_LIBRARY_LABEL:
                remove_label = t("components.playlist_card.action_remove_library")
            else:
                remove_label = t("components.playlist_card.action_delete_platform", platform=summary.platform)
                if remove_label == "components.playlist_card.action_delete_platform":
                    remove_label = f"Eliminar de {summary.platform}"
            actions.append(
                ContextMenuAction(
                    remove_label,
                    icon=PIcons.TRASH,
                    on_click=lambda: self._on_remove(summary),
                    danger=True,
                    divider_before=bool(actions),
                )
            )
        extra = self._extra_actions
        actions.extend(extra() if callable(extra) else extra)
        return actions

    def _on_hover(self, e: ft.HoverEvent) -> None:
        hovering = e.data == "true" or e.data is True
        self.bgcolor = BG_HOVER if hovering else BG_SURFACE
        self.scale = 1.02 if hovering else 1.0
        apply_paper_relief(self, border_color=ACCENT if hovering else BORDER_CONTROL)
        if hasattr(self, "_cover_box"):
            self._cover_box.border = ft.Border.all(1, BORDER_LIGHT if hovering else BORDER_MUTED)
        safe_update(self)
