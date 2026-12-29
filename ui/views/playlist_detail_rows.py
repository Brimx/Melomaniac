"""ui/views/playlist_detail_rows.py — Filas y menú contextual para PlaylistDetailView."""

from __future__ import annotations

import asyncio
import os
from typing import Optional

import flet as ft

from core.i18n import t
from core.models import Track
from core.playback import is_streamable_track
from engine.download_paths import open_in_file_manager
from services import favorites_store, settings_store
from services.library_state import is_managed_download
from ui.components.context_menu import ContextMenuAction, build_context_menu_button, wrap_with_context_menu
from ui.components.song_row import ITEM_H, _thumb_content_for
from ui.components.widgets import safe_update, selection_border, title_line_with_explicit
from ui.theme.fonts import font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_HOVER,
    BG_SURFACE,
    DECOR_LINE,
    MOTION_HOVER_MS,
    OVERLAY_14,
    RADIUS_NONE,
    RADIUS_PILL,
    RADIUS_SM,
    SKELETON_DARK,
    SPACE_0,
    SPACE_2,
    SPACE_4,
    TEXT_MUTED,
    TRACK_POSITION_W,
    TEXT_PRIMARY,
)


def _can_stream_track(view, track: Track) -> bool:
    if track.source_path and os.path.isfile(track.source_path):
        return False
    is_pure_local_folder = (
        bool(getattr(view, "_is_local", False))
        and not bool(getattr(view, "_is_manifest", False))
    )
    # En una carpeta local pura, una pista cuyo source_path ya no existe en disco
    # es un archivo borrado (debe avisar, no buscar en YouTube). En cambio, las
    # pistas sin source_path de una playlist descargada parcialmente sí son streamables.
    if is_pure_local_folder and bool(getattr(track, "source_path", "")):
        return False
    return (
        is_streamable_track(track)
        and getattr(view, "player_bar", None) is not None
        and hasattr(view, "_stream_single_track")
        and bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
    )


def activate_track(view, track: Track, index: int, action_icon: ft.Control | None = None) -> None:
    """Toque en una fila: archivo local, streaming o descarga, según lo que haya disponible."""
    has_file = view._has_file_by_id.get(id(track))
    if has_file is None:
        has_file = bool(track.source_path and os.path.isfile(track.source_path))
    if has_file:
        view._play_single_track(track, index)
    elif _can_stream_track(view, track):
        view._stream_single_track(track)
    elif bool(getattr(view, "_is_local", False)) and not bool(getattr(view, "_is_manifest", False)):
        view._play_single_track(track, index)
    else:
        view._download_single_track(track, action_icon)


def apply_row_visual_state(
    row: ft.Container, *, selected: bool, hovering: bool = False
) -> None:
    """Actualiza el fondo y borde izquierdo de una fila de detalle según selección."""
    del hovering
    row.bgcolor = BG_HOVER if selected else ft.Colors.TRANSPARENT
    row.border = selection_border(selected)


def build_track_context_actions(
    view,
    track: Track,
    index: int,
    action_icon: ft.Control | None = None,
) -> list[ContextMenuAction]:
    """Construye las acciones del menú contextual para una fila de Biblioteca."""
    has_disk = view._has_file_by_id.get(id(track))
    if has_disk is None:
        has_disk = bool(track.source_path and os.path.isfile(track.source_path))
    actions: list[ContextMenuAction] = []
    if has_disk:
        actions.extend([
            ContextMenuAction(
                t("playlist_detail.menu.play"),
                icon=PIcons.PLAY,
                on_click=lambda: view._play_single_track(track, index),
            ),
            ContextMenuAction(
                t("playlist_detail.menu.play_next"),
                icon=PIcons.SKIP_FORWARD,
                on_click=lambda: view._play_next_track(track),
            ),
            ContextMenuAction(
                t("playlist_detail.menu.enqueue"),
                icon=PIcons.QUEUE,
                on_click=lambda: view._enqueue_single_track(track),
            ),
            ContextMenuAction(
                t("playlist_detail.menu.show_in_folder"),
                icon=PIcons.FOLDER_OPEN,
                on_click=lambda: open_in_file_manager(track.source_path),
            ),
        ])
    else:
        if _can_stream_track(view, track):
            actions.extend([
                ContextMenuAction(
                    t("playlist_detail.menu.stream"),
                    icon=PIcons.PLAY,
                    on_click=lambda: view._stream_single_track(track),
                ),
                ContextMenuAction(
                    t("playlist_detail.menu.play_next"),
                    icon=PIcons.SKIP_FORWARD,
                    on_click=lambda: view._play_next_track(track),
                ),
                ContextMenuAction(
                    t("playlist_detail.menu.enqueue"),
                    icon=PIcons.QUEUE,
                    on_click=lambda: view._enqueue_single_track(track),
                ),
            ])
        can_dl_single = action_icon is not None or getattr(view, "_native_list", None) is not None
        actions.extend([
            ContextMenuAction(
                t("playlist_detail.menu.download_track"),
                icon=PIcons.DOWNLOAD_SIMPLE,
                on_click=(
                    (lambda: view._download_single_track(track, action_icon))
                    if can_dl_single
                    else None
                ),
                disabled=view.app_state is None or not can_dl_single,
            ),
            ContextMenuAction(
                t("playlist_detail.menu.find_alternative"),
                icon=PIcons.MAGNIFYING_GLASS,
                on_click=lambda: view._page_ref.run_task(
                    view._open_track_recovery, track, action_icon
                ),
                disabled=view.app_state is None,
            ),
        ])
    player = getattr(view, "player_bar", None)
    if player is not None:
        actions.append(ContextMenuAction(
            t("player.radio.start"),
            icon=PIcons.BROADCAST,
            on_click=lambda: player.start_radio(track),
        ))
    if hasattr(view, "_toggle_favorite_track"):
        is_fav = False
        try:
            is_fav = bool(favorites_store.is_favorite_track(track))
        except Exception:
            is_fav = False
        actions.append(
            ContextMenuAction(
                t("player.bar.favorite_remove") if is_fav else t("player.bar.favorite_add"),
                icon=PIcons.HEART,
                on_click=lambda tr=track: view._toggle_favorite_track(tr),
            )
        )
    if hasattr(view, "_add_track_to_playlist"):
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.add_to_playlist"),
                icon=PIcons.PLAYLIST,
                on_click=lambda: view._add_track_to_playlist(track),
            )
        )
    on_view_artist = getattr(view, "_on_view_artist", None) or (
        getattr(player, "_on_view_artist", None) if player is not None else None
    )
    on_view_album = getattr(view, "_on_view_album", None) or (
        getattr(player, "_on_view_album", None) if player is not None else None
    )
    tr_artist = str(getattr(track, "artist", "") or "").strip()
    tr_album = str(getattr(track, "album", "") or "").strip()
    tr_plat = str(getattr(track, "platform", "") or "")
    if tr_artist and callable(on_view_artist):
        actions.append(
            ContextMenuAction(
                t("search.btn.view_artist"),
                icon=PIcons.MUSIC_NOTES,
                on_click=lambda a=tr_artist, p=tr_plat, fn=on_view_artist: fn(a, p),
                divider_before=bool(actions),
            )
        )
    if tr_album and callable(on_view_album):
        actions.append(
            ContextMenuAction(
                t("search.btn.view_album"),
                icon=PIcons.DISC,
                on_click=lambda alb=tr_album, a=tr_artist, p=tr_plat, fn=on_view_album: fn(alb, a, p),
            )
        )
    if track.source_url:
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.open_in_platform"),
                icon=PIcons.ARROW_SQUARE_OUT,
                on_click=lambda: view._launch(track.source_url or ""),
            )
        )
    if hasattr(view, "_hide_track_in_flow"):
        actions.append(
            ContextMenuAction(
                t("flow.menu.hide_track"),
                icon=PIcons.EYE_SLASH,
                on_click=lambda tr=track: view._hide_track_in_flow(tr),
                divider_before=bool(actions),
            )
        )
    if tr_artist and hasattr(view, "_exclude_artist_in_flow"):
        actions.append(
            ContextMenuAction(
                t("flow.menu.exclude_artist"),
                icon=PIcons.EYE_SLASH,
                on_click=lambda a=tr_artist: view._exclude_artist_in_flow(a),
            )
        )
    if tr_album and hasattr(view, "_exclude_album_in_flow"):
        actions.append(
            ContextMenuAction(
                t("flow.menu.exclude_album"),
                icon=PIcons.EYE_SLASH,
                on_click=lambda alb=tr_album, a=tr_artist: view._exclude_album_in_flow(alb, a),
            )
        )
    if bool(getattr(view, "_is_manifest", False)) and hasattr(view, "_remove_track_from_manifest"):
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.remove_from_playlist"),
                icon=PIcons.TRASH,
                danger=True,
                on_click=lambda tr=track, idx=index: view._remove_track_from_manifest(tr, idx),
                divider_before=bool(actions),
            )
        )
    if has_disk and is_managed_download(track.source_path) and hasattr(view, "_delete_downloaded_track"):
        actions.append(
            ContextMenuAction(
                t("downloads.delete.action_single"),
                icon=PIcons.TRASH,
                danger=True,
                on_click=lambda tr=track: view._delete_downloaded_track(tr),
                divider_before=not bool(getattr(view, "_is_manifest", False)),
            )
        )
    if view._selection_mode:
        is_sel = id(track) in view._selected_ids
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.deselect") if is_sel else t("playlist_detail.menu.select"),
                icon=PIcons.CIRCLE if is_sel else PIcons.CHECK_CIRCLE,
                on_click=lambda: view.toggle_track_selection(track),
                divider_before=bool(actions),
            )
        )
    else:
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.select_multiple"),
                icon=PIcons.CHECK_CIRCLE,
                on_click=lambda: view._start_selection_with(track),
                divider_before=bool(actions),
            )
        )
    return actions


def build_detail_track_row(
    view,
    track: Track,
    index: int,
    *,
    has_file: Optional[bool] = None,
) -> ft.Container:
    """Fila Biblioteca: [chk?][#][thumb48][título/artista expand3][álbum expand2][dur48][open/play 32][⋮ 28]."""
    if has_file is None:
        has_file = view._has_file_by_id.get(id(track), False)

    from ui.mobile import is_compact

    _compact_row = is_compact(getattr(view, "_page_ref", None))

    from ui.theme import tokens as _tok

    thumb = ft.Container(
        width=48,
        height=48,
        border_radius=_tok.RADIUS_ART,
        bgcolor=SKELETON_DARK,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(track.img_url, box=48, icon_size=16),
    )
    row_thumbs = getattr(view, "_row_thumbs", None)
    if row_thumbs is not None:
        row_thumbs[id(track)] = thumb
    title = ft.Text(
        track.name,
        size=13,
        color=TEXT_PRIMARY,
        font_family=font_family_for(track.name, "semibold"),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    artist = ft.Text(
        track.artist,
        size=11,
        color=TEXT_MUTED,
        font_family=font_family_for(track.artist),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    dur = ft.Text(track.duration, size=11, color=TEXT_MUTED, font_family=mono_family("regular"))

    chk: ft.Checkbox | None = None
    if not _compact_row or view._selection_mode:
        chk = ft.Checkbox(
            value=id(track) in view._selected_ids,
            visible=view._selection_mode,
            fill_color={
                ft.ControlState.SELECTED: ACCENT,
                ft.ControlState.DEFAULT: BG_SURFACE,
            },
            check_color=TEXT_PRIMARY,
            border_side=ft.BorderSide(1.5, DECOR_LINE),
            on_change=lambda _e, tr=track: view.toggle_track_selection(tr),
        )
        view._row_checkboxes[id(track)] = chk

    is_downloading = id(track) in getattr(view, "_downloading_track_ids", set())
    action_content = (
        ft.ProgressRing(width=16, height=16, stroke_width=2, color=ACCENT)
        if is_downloading
        else app_icon(
            PIcons.CHECK_CIRCLE if has_file else PIcons.DOWNLOAD_SIMPLE,
            size=16,
            color=ACCENT if has_file else TEXT_MUTED,
            fill=has_file,
        )
    )

    def _has_local_file() -> bool:
        cached = view._has_file_by_id.get(id(track))
        if cached is not None:
            return bool(cached)
        return bool(track.source_path and os.path.isfile(track.source_path))

    if _compact_row:
        action_icon = ft.Container(
            content=action_content,
            width=28,
            height=28,
            border_radius=RADIUS_PILL,
            bgcolor=ft.Colors.TRANSPARENT,
            alignment=ft.Alignment.CENTER,
        )
    else:
        action_icon = ft.Container(
            content=action_content,
            tooltip="Descargada" if has_file else "Descargar",
            width=28,
            height=28,
            border_radius=RADIUS_PILL,
            bgcolor=ft.Colors.TRANSPARENT,
            alignment=ft.Alignment.CENTER,
            scale=1.0,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            animate_scale=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
        )

        def _on_action_hover(e: ft.HoverEvent) -> None:
            hovering = e.data == "true" or e.data is True
            action_icon.bgcolor = OVERLAY_14 if hovering else ft.Colors.TRANSPARENT
            action_icon.scale = 1.12 if hovering else 1.0
            safe_update(action_icon)

        action_icon.on_hover = _on_action_hover

    def _on_action_click(_e) -> None:
        if _has_local_file():
            view._play_single_track(track, index)
        else:
            view._download_single_track(track, action_icon)

    action_icon.on_click = _on_action_click
    view._action_containers[id(track)] = action_icon

    menu_btn = build_context_menu_button(
        lambda tr=track, idx=index, ic=action_icon: view._track_context_actions(tr, idx, ic),
        tooltip=None,
        width=28,
        height=36 if _compact_row else 28,
        compact_target=False,
        icon_size=16,
        title=track.name,
        get_page=lambda: view._page_ref,
    )

    if _compact_row:
        row_controls: list[ft.Control] = []
        if chk is not None:
            row_controls.append(chk)
        row_controls.extend([
            thumb,
            ft.Column(
                controls=[title_line_with_explicit(title, bool(track.is_explicit)), artist],
                spacing=SPACE_0,
                expand=3,
                tight=True,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            ft.Container(content=dur, width=40, alignment=ft.Alignment.CENTER_RIGHT),
            action_icon,
            menu_btn,
        ])
    else:
        album = ft.Text(
            track.album or "—",
            size=11,
            color=TEXT_MUTED,
            font_family=font_family_for(track.album or ""),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        row_controls = [
            chk,
            ft.Container(
                content=ft.Text(
                    str(index), size=11, color=TEXT_MUTED, font_family=mono_family("regular"), no_wrap=True
                ),
                width=TRACK_POSITION_W,
                alignment=ft.Alignment.CENTER_LEFT,
            ),
            thumb,
            ft.Column(
                controls=[title_line_with_explicit(title, bool(track.is_explicit)), artist],
                spacing=SPACE_0,
                expand=3,
                tight=True,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            ft.Container(
                content=album,
                expand=2,
                alignment=ft.Alignment.CENTER_LEFT,
            ),
            ft.Container(content=dur, width=48, alignment=ft.Alignment.CENTER_RIGHT),
            action_icon,
            menu_btn,
        ]

    row_inner = ft.Row(
        controls=row_controls,
        spacing=SPACE_2 if _compact_row else SPACE_4,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    is_selected = id(track) in view._selected_ids

    def _on_compact_long_press(e) -> None:
        from ui.components.context_menu import show_context_menu
        from ui.components.widgets import haptic

        haptic(view._page_ref, "medium")
        pos = getattr(e, "global_position", None)
        show_context_menu(
            view._page_ref,
            lambda tr=track, idx=index, ic=action_icon: view._track_context_actions(tr, idx, ic),
            title=track.name,
            x=getattr(pos, "x", None),
            y=getattr(pos, "y", None),
        )

    row = ft.Container(
        height=ITEM_H,
        bgcolor=BG_HOVER if is_selected else ft.Colors.TRANSPARENT,
        border=selection_border(is_selected),
        border_radius=RADIUS_NONE,
        padding=ft.Padding.symmetric(horizontal=8 if _compact_row else 12, vertical=8),
        ink=True,
        on_long_press=_on_compact_long_press if _compact_row else None,
        content=(
            row_inner
            if _compact_row
            else wrap_with_context_menu(
                row_inner,
                lambda tr=track, idx=index, ic=action_icon: view._track_context_actions(tr, idx, ic),
                title=track.name,
                get_page=lambda: view._page_ref,
            )
        ),
    )
    view._row_containers[id(track)] = row
    row._isolated = True

    def _trigger_row_click() -> None:
        activate_track(view, track, index, action_icon)

    def _on_click(_e) -> None:
        if view._selection_mode:
            view.toggle_track_selection(track)
            return
        _trigger_row_click()

    row.on_click = _on_click
    return row


__all__ = [
    "apply_row_visual_state",
    "build_detail_track_row",
    "build_track_context_actions",
]
