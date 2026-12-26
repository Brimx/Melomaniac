"""ui/player/scene_actions.py — Acciones de la pista: favorito, metadatos, similares, artista y menú."""

from __future__ import annotations

import os

import flet as ft

from core.i18n import t
from core.playback import PlayableTrack
from ui.components.widgets import app_text, safe_update
from ui.theme.fonts import FONT_TEXT
from ui.theme.icons import PIcons, app_icon, app_icon_button, set_icon_button_state
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    RADIUS_SHARP,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def _sync_track_actions(scene, cur) -> None:
    """Sincroniza Favorito y Editar metadatos (solo pista local) en Reproduciendo."""
    if not hasattr(scene, "_fav_btn"):
        return
    tr = getattr(cur, "track", None) if cur is not None else None
    has_tr = tr is not None
    scene._fav_btn.disabled = not has_tr
    scene._more_btn.disabled = not has_tr
    is_fav = False
    if has_tr:
        try:
            from services import favorites_store

            is_fav = bool(favorites_store.is_favorite_track(cur))
        except Exception:
            is_fav = False
    set_icon_button_state(
        scene._fav_btn,
        color=ACCENT if is_fav else TEXT_MUTED,
        fill=is_fav,
    )
    src_path = (getattr(cur, "path", "") or getattr(tr, "source_path", "") or "") if cur is not None else ""
    is_local = bool(src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path))
    scene._edit_meta_btn.visible = is_local
    safe_update(scene._fav_btn)
    safe_update(scene._edit_meta_btn)
    safe_update(scene._more_btn)


def _on_fav_click(scene, _e=None) -> None:
    from ui.components.widgets import haptic

    haptic(scene._page_ref, "light")
    cur = getattr(getattr(scene.player_bar, "queue", None), "current", None)
    tr = getattr(cur, "track", None) if cur is not None else None
    if tr is None:
        return
    try:
        from services import favorites_store

        favorites_store.toggle_favorite_track(
            cur,
            source_path="" if getattr(cur, "is_stream", False) else (getattr(cur, "path", "") or ""),
        )
    except Exception:
        return
    scene._sync_track_actions(cur)
    pb = getattr(scene, "player_bar", None)
    if pb is not None:
        if callable(getattr(pb, "_sync_ui", None)):
            pb._sync_ui()
        if callable(getattr(pb, "_notify_listeners", None)):
            pb._notify_listeners()


def _on_edit_meta_click(scene, _e=None) -> None:
    cur = getattr(getattr(scene.player_bar, "queue", None), "current", None)
    tr = getattr(cur, "track", None) if cur is not None else None
    if tr is None:
        return
    src_path = getattr(cur, "path", "") or getattr(tr, "source_path", "") or ""
    if not src_path or not os.path.isfile(src_path):
        return
    try:
        from ui.dialogs.metadata_editor import open_metadata_editor_dialog

        open_metadata_editor_dialog(scene._page_ref, tr, audio_path=src_path)
    except Exception:
        pass


def _show_similar_tracks(scene, seed: PlayableTrack) -> None:
    from services.network_state import current_network_state
    from ui.components.widgets import app_dialog, close_dialog, dialog_action, notify

    async def _show() -> None:
        if not current_network_state().connected:
            notify(scene._page_ref, t("player.radio.offline"), kind="warn")
            return
        failed = False
        try:
            tracks = await scene.player_bar.similar_tracks(seed)
        except Exception:
            tracks = []
            failed = True
        if scene.player_bar.queue.current is not seed:
            return
        if not tracks:
            key = (
                "player.radio.offline"
                if (failed or not current_network_state().connected)
                else "player.radio.empty"
            )
            notify(scene._page_ref, t(key), kind="warn")
            return

        def _play(track) -> None:
            close_dialog(scene._page_ref, dlg)
            scene.player_bar.play_single_track(track)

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
                        on_click=lambda _e, item=track: scene.player_bar.enqueue_track(item),
                    ),
                ],
                spacing=SPACE_1,
            )
            for track in tracks
        ]
        from ui.components.widgets import show_dialog

        dlg = app_dialog(
            t("player.radio.similar"), ft.Column(rows, tight=True, spacing=SPACE_1),
            [dialog_action(t("player.radio.close"), lambda _e: close_dialog(scene._page_ref, dlg))],
            icon=PIcons.SPARKLE, scrollable=True, page=scene._page_ref,
        )
        show_dialog(scene._page_ref, dlg)

    scene.player_bar._spawn_ui_task(_show())


def _on_artist_line_click(scene, e=None) -> None:
    """Al tocar artista/álbum en Reproduciendo, ofrece ir a artista o álbum (D1)."""
    from ui.components.context_menu import ContextMenuAction, show_context_menu

    cur = getattr(getattr(scene.player_bar, "queue", None), "current", None)
    tr = getattr(cur, "track", None) if cur is not None else None
    if tr is None or scene._page_ref is None:
        return
    artist_name = str(getattr(tr, "artist", "") or "").strip()
    album_name = str(getattr(tr, "album", "") or "").strip()
    plat = str(getattr(tr, "platform", "") or "")
    on_art = getattr(scene.player_bar, "_on_view_artist", None)
    on_alb = getattr(scene.player_bar, "_on_view_album", None)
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
    src_pl = getattr(scene.player_bar, "_source_playlist", None)
    on_open_pl = getattr(scene.player_bar, "_on_open_playlist", None)
    if src_pl is not None and callable(on_open_pl):
        pl_name = str(getattr(src_pl, "name", "") or "").strip()
        pl_label = t("player.scene.go_to_playlist_named", name=pl_name) if pl_name else t("player.scene.go_to_playlist")
        actions.append(
            ContextMenuAction(
                pl_label,
                icon=PIcons.PLAYLIST,
                on_click=lambda s=src_pl, fn=on_open_pl: (scene.close(), fn(s)),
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
        scene._page_ref,
        actions,
        x=gx,
        y=gy,
        title=artist_name or album_name,
    )


def _on_more_options_click(scene, _e=None) -> None:
    from ui.components.widgets import haptic

    haptic(scene._page_ref, "light")
    cur = getattr(getattr(scene.player_bar, "queue", None), "current", None)
    tr = getattr(cur, "track", None) if cur is not None else None
    if tr is None or scene._page_ref is None:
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
        _opt(PIcons.HEART, t("player.scene.menu.toggle_favorite"), scene._on_fav_click),
        _opt(PIcons.EQUALIZER, t("player.audio.panel_label"), scene.player_bar.open_audio_effects_dialog),
        _opt(PIcons.BROADCAST, t("player.radio.start"), lambda: scene.player_bar.start_radio(tr)),
        _opt(PIcons.SPARKLE, t("player.radio.similar"), lambda: scene._show_similar_tracks(cur)),
    ]
    src_pl = getattr(scene.player_bar, "_source_playlist", None)
    on_open_pl = getattr(scene.player_bar, "_on_open_playlist", None)
    if src_pl is not None and callable(on_open_pl):
        pl_name = str(getattr(src_pl, "name", "") or "").strip()
        opts.append(_opt(
            PIcons.PLAYLIST,
            t("player.scene.go_to_playlist_named", name=pl_name) if pl_name else t("player.scene.go_to_playlist"),
            lambda s=src_pl, fn=on_open_pl: (scene.close(), fn(s)),
        ))
    tr_artist = str(getattr(tr, "artist", "") or "").strip()
    tr_album = str(getattr(tr, "album", "") or "").strip()
    tr_plat = str(getattr(tr, "platform", "") or "")
    on_art = getattr(scene.player_bar, "_on_view_artist", None)
    on_alb = getattr(scene.player_bar, "_on_view_album", None)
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

    if is_compact(scene._page_ref):
        opts.append(_opt(
            PIcons.ARROWS_CLOCKWISE,
            t("player.radio.on" if scene.player_bar._effective_autoplay() else "player.radio.off"),
            scene.player_bar.toggle_autoplay,
        ))
    if callable(getattr(scene.player_bar, "_on_add_to_playlist", None)):
        opts.append(_opt(
            PIcons.PLAYLIST,
            t("search.detail.add_to_playlist"),
            lambda: scene.player_bar._on_add_to_playlist(tr),
        ))
    if not is_local and getattr(scene.player_bar, "_app_state", None) is not None:
        opts.append(_opt(
            PIcons.DOWNLOAD_SIMPLE,
            t("playlist_detail.menu.download_track"),
            scene.player_bar.download_active_track,
        ))
    if getattr(tr, "source_url", ""):
        from ui.components.widgets import open_external

        opts.append(_opt(
            PIcons.ARROW_SQUARE_OUT,
            t("playlist_detail.menu.open_origin"),
            lambda url=tr.source_url: open_external(scene._page_ref, url),
        ))
    if is_local:
        opts.append(_opt(PIcons.PENCIL_SIMPLE, t("player.scene.tooltip.edit_metadata"), scene._on_edit_meta_click))
    def _cleanup_sheet() -> None:
        sh = sheet_ref["sheet"]
        if sh is None:
            return
        if hasattr(scene._page_ref, "overlay") and isinstance(scene._page_ref.overlay, list) and sh in scene._page_ref.overlay:
            try:
                scene._page_ref.overlay.remove(sh)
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
    if hasattr(scene._page_ref, "overlay") and isinstance(scene._page_ref.overlay, list):
        scene._page_ref.overlay.append(sheet)
    sheet.open = True
    safe_update(scene._page_ref)
