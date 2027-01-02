"""ui/views/search_results.py — Resultados de búsqueda y tarjetas de álbum y canción."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t, tn
from core.models import Track
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    wrap_with_context_menu,
)
from ui.components.song_row import ITEM_H, _thumb_content_for
from ui.components.widgets import (
    app_text,
    notify,
    safe_update,
    spawn_task,
    title_line_with_explicit,
    confirm_delete_downloads,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    BORDER_ROW,
    FS_META,
    RADIUS_SM,
    ROW_DIVIDER_W,
    SKELETON_DARK,
    SPACE_0,
    SPACE_2,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_PLATFORM_ICONS = {
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
}


def _search_thumb(img_url: str, *, box: int = 44, icon_size: int = 18) -> ft.Container:
    from ui.theme import tokens as _tok

    return ft.Container(
        width=box,
        height=box,
        border_radius=_tok.RADIUS_ART,
        bgcolor=SKELETON_DARK,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(img_url, box=box, icon_size=icon_size),
    )


def _flow_service_for(view):
    from services.flow import FlowService

    st = getattr(view, "app_state", None)
    flow = getattr(getattr(st, "insights", None), "flow", None)
    return flow if flow is not None else FlowService()


def _exclude_album_in_flow(view, album: str, artist: str = "") -> None:
    if not album:
        return

    async def _run() -> None:
        changed = await asyncio.to_thread(
            _flow_service_for(view).set_album_excluded, album, artist, active=True
        )
        if changed:
            notify(view._page_ref, t("flow.profile.album_excluded_notice", album=album))

    try:
        view._page_ref.run_task(_run)
    except Exception:
        spawn_task(_run())


def _hide_track_in_flow(view, track: Track) -> None:
    async def _run() -> None:
        changed = await asyncio.to_thread(
            _flow_service_for(view).set_feedback, "hidden", track, active=True
        )
        if changed:
            notify(view._page_ref, t("flow.feedback.hidden", song=track.name))

    try:
        view._page_ref.run_task(_run)
    except Exception:
        spawn_task(_run())


def _exclude_artist_in_flow(view, artist: str) -> None:
    if not artist:
        return

    async def _run() -> None:
        changed = await asyncio.to_thread(
            _flow_service_for(view).set_artist_excluded, artist, active=True
        )
        if changed:
            notify(view._page_ref, t("flow.profile.artist_excluded_notice", artist=artist))

    try:
        view._page_ref.run_task(_run)
    except Exception:
        spawn_task(_run())


def _toggle_favorite_result_track(view, track: Track) -> None:
    from services import favorites_store

    try:
        marked = favorites_store.toggle_favorite_track(track)
    except Exception as exc:
        notify(view._page_ref, t("player.bar.favorite_error", error=exc), kind="error")
        return
    pb = getattr(view, "player_bar", None)
    if pb is not None:
        for name in ("_sync_ui", "_notify_listeners"):
            if callable(getattr(pb, name, None)):
                getattr(pb, name)()
    key = "player.bar.favorite_added" if marked else "player.bar.favorite_removed"
    notify(view._page_ref, t(key, title=track.name))


def _delete_downloaded_result_track(view, track: Track) -> None:
    import os
    from services.library_state import delete_downloaded_track

    sp = str(getattr(track, "source_path", "") or "").strip()
    if not sp:
        return

    async def _run() -> None:
        pb = getattr(view, "player_bar", None)
        cur = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
        stopped = False
        if cur is not None and not getattr(cur, "is_stream", False):
            cur_path = str(getattr(cur, "path", "") or getattr(getattr(cur, "track", None), "source_path", "") or "")
            if cur_path:
                try:
                    if os.path.normcase(os.path.realpath(cur_path)) == os.path.normcase(os.path.realpath(sp)):
                        stop_fn = getattr(pb, "stop", None) or getattr(pb, "_stop_playback", None)
                        if callable(stop_fn):
                            stop_fn()
                            stopped = True
                except OSError:
                    pass
        if stopped:
            await asyncio.sleep(0.05)
        deleted = await asyncio.to_thread(delete_downloaded_track, sp)
        if not deleted:
            notify(view._page_ref, t("downloads.delete.none_deleted"), kind="warn")
            return
        track.source_path = ""
        notify(view._page_ref, t("downloads.delete.deleted_one"))

    def _start() -> None:
        try:
            view._page_ref.run_task(_run)
        except Exception:
            spawn_task(_run())

    confirm_delete_downloads(view._page_ref, 1, _start)


def _build_album_card(
    view,
    alb: dict,
    *,
    platform: str,
    card_width: int,
    compact_footer: bool,
) -> ft.Control:
    from core.library_models import PlaylistSummary
    from ui.components.playlist_card import PlaylistCard

    aid = str(alb.get("id") or "")
    aname = str(alb.get("name") or "")
    yr = view._extract_release_year(alb)
    sub_raw = str(alb.get("year") or alb.get("subtitle") or "").strip()
    year_label = yr or sub_raw
    acov = str(alb.get("img_url") or "")
    alb_summary = PlaylistSummary(
        platform=platform,
        id=aid,
        name=aname,
        cover_urls=[acov] if acov else [],
        track_count=None,
        external_url=str(alb.get("external_url") or ""),
    )
    extra: list[ContextMenuAction] = []
    if aid:
        extra.append(
            ContextMenuAction(
                t("search.detail.save_to_library"),
                icon=PIcons.BOOKS,
                on_click=lambda xid=aid, xname=aname, xcov=acov, xp=platform: spawn_task(
                    view._import_album_to_library(xp, xid, xname, xcov)
                ),
            )
        )
    if aid and callable(view._on_load_in_gestion):
        extra.append(
            ContextMenuAction(
                t("search.detail.load_in_gestion"),
                icon=PIcons.ARROWS_LEFT_RIGHT,
                on_click=lambda xid=aid, xname=aname, xp=platform: spawn_task(
                    view._send_album_to_gestion(xp, xid, xname)
                ),
            )
        )
    alb_artist = str(alb.get("artist") or "").strip()
    if aname:
        extra.append(
            ContextMenuAction(
                t("flow.menu.exclude_album"),
                icon=PIcons.EYE_SLASH,
                on_click=lambda xname=aname, xa=alb_artist: _exclude_album_in_flow(view, xname, xa),
                divider_before=bool(extra),
            )
        )
    return PlaylistCard(
        alb_summary,
        on_tap=lambda _s, xid=aid, xname=aname, xcov=acov, xp=platform: spawn_task(
            view._open_album(xp, xid, xname, xcov, push_history=True)
        ),
        subtitle_line2=year_label,
        compact_subtitle=year_label,
        show_count=False,
        extra_actions=extra,
        card_width=card_width,
        compact_footer=compact_footer,
        touch_menu=compact_footer,
    )


async def _run_search(view) -> None:
    view._reset_compact_header()
    query = str(view._search_field.value or "").strip()
    if not query:
        notify(view._page_ref, t("search.notify.empty_query"), kind="warn")
        return
    service = getattr(view.app_state, "service", None)
    if service is None:
        notify(view._page_ref, t("search.notify.service_unavailable"), kind="error")
        return

    plat = view._platform
    kind = view._kind
    view._close_detail()
    view._set_status(t("search.status.searching", query=query, platform=plat))
    view._empty_box.visible = False
    safe_update(view)

    try:
        search_catalog = getattr(service, "search_catalog", None)
        if callable(search_catalog):
            results = await search_catalog(plat, query, kind=kind, limit=25)
        elif kind == "songs" and callable(getattr(service, "search_candidates", None)):
            cands = await service.search_candidates(plat, query, limit=15)
            results = [
                {
                    "id": tr.id,
                    "name": tr.name,
                    "subtitle": tr.artist,
                    "artist": tr.artist,
                    "img_url": tr.img_url,
                    "kind": "songs",
                    "external_url": tr.source_url,
                    "track": tr,
                }
                for tr in (cands or [])
            ]
        else:
            results = []
    except asyncio.CancelledError:
        return
    except Exception as exc:  # noqa: BLE001
        view._set_status(t("search.status.error", platform=plat, error=exc))
        safe_update(view._status_txt)
        return

    view._render_results(results or [], kind=kind, platform=plat)


def _render_results(view, results: list[dict], *, kind: str, platform: str) -> None:
    lv = view._results_lv
    lv.controls.clear()
    if view._compact_filter_wrap is not None:
        lv.controls.append(view._compact_filter_wrap)
    if not results:
        view._set_status(t("search.status.no_results", platform=platform))
        view._empty_box.visible = True
        if view._compact_filter_wrap is not None:
            lv.controls.append(view._empty_box)
        safe_update(view)
        return

    view._empty_box.visible = False
    view._set_status(tn(
        "search.status.results_one",
        "search.status.results_other",
        len(results),
        platform=platform,
    ))
    for item in results:
        item_id = str(item.get("id") or "")
        name = str(item.get("name") or t("search.item.untitled"))
        subtitle = str(item.get("subtitle") or item.get("artist") or "")
        img_url = str(item.get("img_url") or "")
        thumb = _search_thumb(img_url, box=44, icon_size=18)
        info = ft.Column(
            controls=[
                ft.Text(
                    name,
                    size=13,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                ft.Text(
                    subtitle,
                    size=11,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ],
            spacing=SPACE_0,
            expand=True,
            tight=True,
        )

        if kind == "songs":
            tr = item.get("track")
            if not isinstance(tr, Track):
                tr = Track(
                    id=item_id,
                    name=name,
                    artist=str(item.get("artist") or subtitle),
                    album=str(item.get("album") or ""),
                    duration=str(item.get("duration") or ""),
                    platform=platform,
                    img_url=img_url,
                    source_url=str(item.get("external_url") or ""),
                )
            lv.controls.append(view._build_song_result_row(tr, platform=platform))
            continue

        if kind == "albums":
            on_open_row = lambda _e, aid=item_id, aname=name, p=platform, cov=img_url: spawn_task(
                view._open_album(p, aid, aname, cov)
            )
            row_tip = t("search.btn.view_album")
        else:
            on_open_row = lambda _e, arid=item_id, arname=name, p=platform, cov=img_url: spawn_task(
                view._open_artist(p, arid, arname, cov)
            )
            row_tip = t("search.btn.view_artist")

        chevron = ft.Container(
            width=32,
            height=32,
            alignment=ft.Alignment.CENTER,
            tooltip=row_tip,
            content=app_icon(PIcons.CARET_RIGHT, size=16, color=TEXT_MUTED),
        )

        lv.controls.append(
            ft.Container(
                height=ITEM_H,
                bgcolor=ft.Colors.TRANSPARENT,
                border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
                padding=ft.Padding.symmetric(horizontal=12, vertical=8),
                ink=True,
                on_click=on_open_row,
                content=ft.Row(
                    controls=[thumb, info, chevron],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        )
    safe_update(view)


def _build_song_result_row(
    view,
    tr: Track,
    *,
    platform: str,
    collection_index: int | None = None,
    rank_number: int | None = None,
) -> ft.Container:
    def _play(_e=None) -> None:
        if collection_index is None:
            view._play_single_track(tr)
        else:
            view._play_detail_all(start_index=collection_index)

    thumb = _search_thumb(tr.img_url, box=44, icon_size=18)
    title_text = ft.Text(
        tr.name,
        size=13,
        color=TEXT_PRIMARY,
        font_family=FONT_HEADLINE,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    owned_keys = getattr(view, "_detail_owned_keys", frozenset())
    owned = False
    if owned_keys:
        from core.flow import _library_recording_keys

        owned = bool(set(_library_recording_keys(tr)) & owned_keys)
    artist_label = tr.artist or platform
    if owned:
        artist_label = f"{artist_label} · {t('search.detail.owned')}"
    artist_text = ft.Text(
        artist_label,
        size=11,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    info = ft.Column(
        controls=[
            title_line_with_explicit(title_text, bool(tr.is_explicit)),
            artist_text,
        ],
        spacing=SPACE_0,
        expand=True,
        tight=True,
    )

    def _ctx_actions() -> list[ContextMenuAction]:
        from services import favorites_store
        from services.library_state import is_managed_download

        items: list[ContextMenuAction] = []
        if view.player_bar is not None:
            items.extend([
                ContextMenuAction(
                    t("search.menu.play"),
                    icon=PIcons.PLAY,
                    on_click=_play,
                ),
                ContextMenuAction(
                    t("player.radio.start"),
                    icon=PIcons.BROADCAST,
                    on_click=lambda: view.player_bar.start_radio(tr),
                ),
                ContextMenuAction(
                    t("search.menu.play_next"),
                    icon=PIcons.SKIP_FORWARD,
                    on_click=lambda: view._play_next_track(tr),
                ),
                ContextMenuAction(
                    t("search.menu.enqueue"),
                    icon=PIcons.QUEUE,
                    on_click=lambda: view._enqueue_track(tr),
                ),
            ])
        is_fav = False
        try:
            is_fav = bool(favorites_store.is_favorite_track(tr))
        except Exception:
            is_fav = False
        items.extend([
            ContextMenuAction(
                t("player.bar.favorite_remove") if is_fav else t("player.bar.favorite_add"),
                icon=PIcons.HEART,
                on_click=lambda track=tr: _toggle_favorite_result_track(view, track),
            ),
            ContextMenuAction(
                t("search.menu.add_to_playlist"),
                icon=PIcons.PLAYLIST,
                on_click=lambda: view._open_add_dialog([tr]),
            ),
            *([] if owned else [ContextMenuAction(
                t("search.menu.download_track"),
                icon=PIcons.DOWNLOAD_SIMPLE,
                on_click=lambda: view._download_tracks([tr], tr.name, platform),
            )]),
            ContextMenuAction(
                t("search.menu.load_in_gestion"),
                icon=PIcons.ARROWS_LEFT_RIGHT,
                on_click=lambda: view._send_to_gestion([tr], tr.name, platform),
            ),
        ])
        if tr.artist:
            items.append(
                ContextMenuAction(
                    t("search.btn.view_artist"),
                    icon=PIcons.MUSIC_NOTES,
                    on_click=lambda a=tr.artist, p=platform: spawn_task(view._open_artist_by_name(p, a)),
                    divider_before=True,
                )
            )
        if tr.album:
            items.append(
                ContextMenuAction(
                    t("search.btn.view_album"),
                    icon=PIcons.DISC,
                    on_click=lambda alb=tr.album, a=tr.artist, p=platform: spawn_task(
                        view._open_album_by_name(p, alb, a)
                    ),
                )
            )
        items.append(
            ContextMenuAction(
                t("flow.menu.hide_track"),
                icon=PIcons.EYE_SLASH,
                on_click=lambda track=tr: _hide_track_in_flow(view, track),
                divider_before=True,
            )
        )
        if tr.artist:
            items.append(
                ContextMenuAction(
                    t("flow.menu.exclude_artist"),
                    icon=PIcons.EYE_SLASH,
                    on_click=lambda a=tr.artist: _exclude_artist_in_flow(view, a),
                )
            )
        if tr.album:
            items.append(
                ContextMenuAction(
                    t("flow.menu.exclude_album"),
                    icon=PIcons.EYE_SLASH,
                    on_click=lambda alb=tr.album, a=tr.artist: _exclude_album_in_flow(view, alb, a),
                )
            )
        if tr.source_path and is_managed_download(tr.source_path):
            items.append(
                ContextMenuAction(
                    t("downloads.delete.action_single"),
                    icon=PIcons.TRASH,
                    danger=True,
                    on_click=lambda track=tr: _delete_downloaded_result_track(view, track),
                    divider_before=True,
                )
            )
        return items

    add_btn = app_icon_button(
        PIcons.PLUS,
        size=16,
        icon_color=TEXT_MUTED,
        hover_color_icon=TEXT_PRIMARY,
        tooltip=t("search.btn.add"),
        on_click=lambda _e: view._open_add_dialog([tr]),
        width=30,
        height=30,
    )
    menu_btn = build_context_menu_button(
        _ctx_actions,
        width=30,
        height=30,
        compact_target=False,
        icon_size=16,
        title=tr.name,
        get_page=lambda: view._page_ref,
    )
    row_controls: list[ft.Control] = []
    if rank_number is not None:
        row_controls.append(
            ft.Container(
                width=22,
                alignment=ft.Alignment.CENTER,
                content=app_text(
                    str(rank_number),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=mono_family("medium"),
                ),
            )
        )
    row_controls.extend([thumb, info, add_btn, menu_btn])
    row_inner = ft.Row(
        controls=row_controls,
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    from ui.mobile import is_compact as _is_compact_row

    return ft.Container(
        height=ITEM_H,
        bgcolor=ft.Colors.TRANSPARENT,
        border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
        padding=ft.Padding.symmetric(horizontal=8 if _is_compact_row(view._page_ref) else 12, vertical=8),
        ink=True,
        on_click=_play,
        content=wrap_with_context_menu(
            row_inner,
            _ctx_actions,
            title=tr.name,
            get_page=lambda: view._page_ref,
        ),
    )
