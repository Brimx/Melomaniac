"""ui/views/search_detail.py — Detalle de álbum y artista dentro de «Buscar»."""

from __future__ import annotations

import asyncio
import random

import flet as ft

from core.i18n import t, tn
from core.models import Track
from services import settings_store
from ui.components.context_menu import ContextMenuAction, build_context_menu_button
from ui.components.widgets import _primary_btn, app_text, kicker, notify, scaled_height, spawn_task
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    FS_META,
    RADIUS_SHARP,
    RADIUS_SM,
    SKELETON_DARK,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.views.search_results import _PLATFORM_ICONS, _search_thumb


# Lanzamientos que se consultan al barajar un artista; acota peticiones y espera.
_SHUFFLE_RELEASES = 8
_SHUFFLE_TIMEOUT_S = 12


def _restore_failed_detail(view) -> None:
    """Restaura la pantalla anterior si falla la solicitud de detalle vigente."""
    view._detail_loading = False
    if view._detail_current is not None:
        view._restore_detail_snapshot(dict(view._detail_current))
    else:
        view._close_detail()


def _track_is_owned(track: Track, owned_keys) -> bool:
    if not owned_keys:
        return False
    from core.flow import _library_recording_keys

    return bool(set(_library_recording_keys(track)) & owned_keys)


async def _owned_keys_for(view) -> frozenset:
    insights = getattr(getattr(view, "app_state", None), "insights", None)
    fn = getattr(insights, "owned_recording_keys", None)
    if not callable(fn):
        return frozenset()
    try:
        return await asyncio.to_thread(fn)
    except Exception:
        return frozenset()


def _show_detail_loading(view, status_msg: str) -> None:
    """Limpia contenido previo del detalle y muestra carga inmediata mientras se consulta."""
    view._detail_loading = True
    view._detail_sticky.visible = False
    view._detail_lv.controls = [
        ft.Container(
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_4),
            content=ft.Row(
                controls=[
                    ft.ProgressRing(width=18, height=18, stroke_width=2, color=ACCENT),
                    app_text(status_msg, size=13, color=TEXT_MUTED, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
    ]
    view._results_stack.visible = False
    if getattr(view, "_search_header_panel", None) is not None:
        view._search_header_panel.visible = False
    if getattr(view, "_search_header_div", None) is not None:
        view._search_header_div.visible = False
    view._publish_detail()


async def _open_album(
    view,
    platform: str,
    album_id: str,
    fallback_name: str,
    cover: str,
    *,
    push_history: bool = False,
    _req_seq: int | None = None,
    missing_only: bool = False,
) -> None:
    service = getattr(view.app_state, "service", None)
    fn = getattr(service, "fetch_album_tracks", None) if service is not None else None
    if not callable(fn):
        notify(view._page_ref, t("search.notify.album_unavailable"), kind="error")
        return
    if _req_seq is None:
        view._detail_req_seq += 1
        req_seq = view._detail_req_seq
    else:
        req_seq = _req_seq
    prev_snap = dict(view._detail_current) if (push_history and view._detail_current is not None) else None
    status_msg = t("search.status.loading_album", name=fallback_name)
    view._set_status(status_msg)
    view._show_detail_loading(status_msg)
    try:
        meta, tracks = await fn(platform, album_id)
    except Exception as exc:  # noqa: BLE001
        if req_seq == view._detail_req_seq:
            view._restore_failed_detail()
            notify(view._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
        return
    if req_seq != view._detail_req_seq:
        return
    if push_history and prev_snap is not None:
        view._detail_stack.append(prev_snap)
    elif not push_history:
        view._detail_stack.clear()
    title = getattr(meta, "name", "") or fallback_name or t("search.detail.album_fallback")
    owned_keys = await _owned_keys_for(view)
    track_list = list(tracks or ())
    if missing_only:
        track_list = [tr for tr in track_list if not _track_is_owned(tr, owned_keys)]
    album_artist = ""
    if track_list:
        album_artist = str(
            getattr(track_list[0], "album_artist", "") or getattr(track_list[0], "artist", "") or ""
        )
    if not album_artist:
        album_artist = str(getattr(meta, "owner", "") or getattr(meta, "artist", "") or "")
    album_cover = str(cover or (getattr(track_list[0], "img_url", "") if track_list else "") or "")
    try:
        settings_store.record_recent_album(
            platform,
            album_id,
            title,
            artist=album_artist,
            img_url=album_cover,
        )
    except Exception:
        pass
    view._show_detail(
        title, track_list, platform=platform, cover=album_cover, item_id=album_id,
        owned_keys=owned_keys, missing_only=missing_only,
    )


async def _open_artist(
    view,
    platform: str,
    artist_id: str,
    fallback_name: str,
    cover: str,
    *,
    push_history: bool = False,
    _req_seq: int | None = None,
) -> None:
    service = getattr(view.app_state, "service", None)
    overview_fn = getattr(service, "fetch_artist_overview", None) if service is not None else None
    legacy_fn = getattr(service, "fetch_artist_top_tracks", None) if service is not None else None
    if not callable(overview_fn) and not callable(legacy_fn):
        notify(view._page_ref, t("search.notify.artist_unavailable"), kind="error")
        return
    if _req_seq is None:
        view._detail_req_seq += 1
        req_seq = view._detail_req_seq
    else:
        req_seq = _req_seq
    prev_snap = dict(view._detail_current) if (push_history and view._detail_current is not None) else None
    status_msg = t("search.status.loading_artist", name=fallback_name)
    view._set_status(status_msg)
    view._show_detail_loading(status_msg)
    try:
        if callable(overview_fn):
            data = await overview_fn(platform, artist_id)
            if req_seq != view._detail_req_seq:
                return
            if push_history and prev_snap is not None:
                view._detail_stack.append(prev_snap)
            elif not push_history:
                view._detail_stack.clear()
            art_meta = (data or {}).get("artist") or {}
            title = str(art_meta.get("name") or fallback_name or t("search.detail.artist_fallback"))
            art_cover = str(art_meta.get("img_url") or cover or "")
            tracks = list((data or {}).get("top_tracks") or ())
            albums = list((data or {}).get("albums") or ())
            view._detail_artist_external_url = str(art_meta.get("external_url") or "").strip()
            view._show_detail(
                title,
                tracks,
                platform=platform,
                cover=art_cover,
                item_id=artist_id,
                albums=albums,
                related=list((data or {}).get("related_artists") or ()),
                is_artist=True,
                artist_subtitle=str(art_meta.get("subtitle") or art_meta.get("description") or "").strip(),
            )
        else:
            meta, tracks = await legacy_fn(platform, artist_id)
            if req_seq != view._detail_req_seq:
                return
            if push_history and prev_snap is not None:
                view._detail_stack.append(prev_snap)
            elif not push_history:
                view._detail_stack.clear()
            title = getattr(meta, "name", "") or fallback_name or t("search.detail.artist_fallback")
            view._show_detail(
                title, list(tracks or ()), platform=platform, cover=cover, item_id=artist_id, is_artist=True
            )
    except Exception as exc:  # noqa: BLE001
        if req_seq == view._detail_req_seq:
            view._restore_failed_detail()
            notify(view._page_ref, t("search.notify.artist_load_error", error=exc), kind="error")
        return


def _detail_more_actions(view) -> list[ContextMenuAction]:
    return [
        ContextMenuAction(
            t("search.detail.save_to_library"),
            icon=PIcons.BOOKS,
            on_click=view._save_detail_to_library,
        ),
        ContextMenuAction(
            t("search.detail.add_to_playlist"),
            icon=PIcons.PLAYLIST,
            on_click=lambda: view._open_add_dialog(list(view._detail_tracks)),
        ),
        ContextMenuAction(
            t("search.detail.load_in_gestion"),
            icon=PIcons.ARROWS_LEFT_RIGHT,
            on_click=lambda: view._send_to_gestion(
                list(view._detail_tracks),
                view._detail_title_str,
                view._detail_platform,
            ),
        ),
    ]


async def _open_artist_by_name(
    view,
    platform: str,
    artist_name: str,
    *,
    push_history: bool = True,
) -> None:
    service = getattr(view.app_state, "service", None)
    search_fn = getattr(service, "search_catalog", None) if service is not None else None
    if not callable(search_fn):
        notify(view._page_ref, t("search.notify.artist_unavailable"), kind="error")
        return
    view._detail_req_seq += 1
    req_seq = view._detail_req_seq
    was_detail_open = bool(view._detail_box.visible and view._detail_current is not None)
    plat = view._resolve_catalog_platform(platform)
    primary_artist = artist_name.split(",")[0].split("&")[0].strip() or artist_name.strip()
    status_msg = t("search.status.loading_artist", name=primary_artist)
    view._set_status(status_msg)
    view._show_detail_loading(status_msg)
    try:
        items = await search_fn(plat, primary_artist, kind="artists", limit=5)
    except Exception as exc:  # noqa: BLE001
        if req_seq == view._detail_req_seq:
            view._restore_failed_detail()
            notify(view._page_ref, t("search.notify.artist_load_error", error=exc), kind="error")
        return
    if req_seq != view._detail_req_seq:
        return
    if not items:
        view._restore_failed_detail()
        notify(view._page_ref, t("search.notify.artist_unavailable"), kind="warn")
        return
    best = view._pick_best_catalog_match(items, primary_artist)
    aid = str(best.get("id") or "")
    aname = str(best.get("name") or primary_artist)
    acov = str(best.get("img_url") or "")
    if aid:
        await view._open_artist(
            plat,
            aid,
            aname,
            acov,
            push_history=bool(push_history and was_detail_open),
            _req_seq=req_seq,
        )
    else:
        view._restore_failed_detail()
        notify(view._page_ref, t("search.notify.artist_unavailable"), kind="warn")


def _artist_more_actions(view) -> list[ContextMenuAction]:
    """Acciones propias del perfil de artista (radio, abrir en plataforma, ver todas)."""
    from ui.components.widgets import open_external

    actions: list[ContextMenuAction] = []
    if view.player_bar is not None and view._detail_tracks and hasattr(view.player_bar, "start_radio"):
        actions.append(
            ContextMenuAction(
                t("player.radio.start"),
                icon=PIcons.BROADCAST,
                on_click=lambda: view.player_bar.start_radio(view._detail_tracks[0]),
            )
        )
    if view._detail_title_str:
        actions.append(
            ContextMenuAction(
                t("search.tab.songs"),
                icon=PIcons.MUSIC_NOTES,
                on_click=lambda: spawn_task(view._open_artist_section("songs")),
            )
        )
        actions.append(
            ContextMenuAction(
                t("search.tab.albums"),
                icon=PIcons.DISC,
                on_click=lambda: spawn_task(view._open_artist_section("albums")),
            )
        )
    if view._detail_artist_external_url:
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.open_origin"),
                icon=PIcons.ARROW_SQUARE_OUT,
                on_click=lambda url=view._detail_artist_external_url: open_external(view._page_ref, url),
                divider_before=bool(actions),
            )
        )
    return actions


async def _collect_artist_songs(view) -> list[Track]:
    """Top del perfil más la búsqueda ampliada del catálogo, sin duplicados.

    Es la base de Canciones y de Esenciales: el botón de Esenciales no puede
    quedarse en el top de cinco que trae la ficha.
    """
    artist_name = (view._detail_title_str or "").strip()
    platform = view._resolve_catalog_platform(view._detail_platform or view._platform)
    merged: list[Track] = list(view._detail_tracks)
    seen_keys = {
        (str(getattr(tr, "id", "") or ""), str(getattr(tr, "name", "") or "").lower())
        for tr in merged
    }
    service = getattr(view.app_state, "service", None)
    search_fn = getattr(service, "search_catalog", None) if service is not None else None
    norm_artist = artist_name.lower()
    if not callable(search_fn) or not artist_name:
        return merged
    try:
        raw = await search_fn(platform, artist_name, kind="songs", limit=40)
    except Exception:
        return merged
    for item in raw or ():
        tr = item.get("track") if isinstance(item, dict) else None
        if tr is None and isinstance(item, dict):
            tr = Track(
                id=str(item.get("id") or ""),
                name=str(item.get("name") or ""),
                artist=str(item.get("artist") or item.get("subtitle") or artist_name),
                album=str(item.get("album") or ""),
                duration=str(item.get("duration") or ""),
                img_url=str(item.get("img_url") or ""),
                platform=platform,
                source_url=str(item.get("external_url") or ""),
            )
        if tr is None:
            continue
        tr_art = str(getattr(tr, "artist", "") or "").lower()
        if norm_artist and tr_art and norm_artist not in tr_art:
            continue
        key = (str(getattr(tr, "id", "") or ""), str(getattr(tr, "name", "") or "").lower())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        merged.append(tr)
    return merged


async def _play_artist_shuffle(view) -> None:
    """Baraja el catálogo del artista: su top, la búsqueda ampliada y lanzamientos al azar."""
    try:
        artist = (view._detail_title_str or "").strip().lower()
        platform = view._resolve_catalog_platform(view._detail_platform or view._platform)
        releases = [str(a["id"]) for a in view._detail_albums if isinstance(a, dict) and a.get("id")]
        fetch = getattr(getattr(view.app_state, "service", None), "fetch_album_tracks", None)
        picked = random.sample(releases, min(len(releases), _SHUFFLE_RELEASES)) if callable(fetch) else []
        notify(view._page_ref, t("search.notify.artist_shuffle_loading", name=view._detail_title_str))

        async def _release(album_id: str) -> list[Track]:
            _meta, tracks = await asyncio.wait_for(fetch(platform, album_id), _SHUFFLE_TIMEOUT_S)
            return [
                tr for tr in tracks or ()
                if artist in f"{tr.artist or ''} {tr.album_artist or ''}".lower()
            ]

        songs, *albums = await asyncio.gather(
            view._collect_artist_songs(), *(_release(aid) for aid in picked), return_exceptions=True,
        )
        # El mismo tema suele venir en sencillo y álbum con identificadores distintos.
        pool: dict[str, Track] = {}
        for group in (songs, *albums):
            if isinstance(group, list):
                for tr in group:
                    pool.setdefault((tr.name or "").strip().casefold(), tr)
        if view.player_bar is None or not pool:
            return
        n = view.player_bar.play_tracks(list(pool.values()), include_remote=True, shuffle=True)
        if n:
            notify(view._page_ref, tn("search.notify.playing_one", "search.notify.playing_other", n))
    finally:
        view._artist_shuffle_loading = False


async def _open_artist_section(view, kind: str) -> None:
    """Abre una subvista dedicada de Canciones o Álbumes dentro del perfil del artista."""
    artist_name = (view._detail_title_str or "").strip()
    platform = view._resolve_catalog_platform(view._detail_platform or view._platform)
    if not artist_name:
        return
    base_albums = list(view._detail_albums)
    top_count = len(view._detail_tracks)
    prev_snap = dict(view._detail_current) if view._detail_current is not None else None
    view._detail_req_seq += 1
    req_seq = view._detail_req_seq
    status_msg = t("search.status.loading_artist", name=artist_name)
    view._set_status(status_msg)
    view._show_detail_loading(status_msg)

    service = getattr(view.app_state, "service", None)
    search_fn = getattr(service, "search_catalog", None) if service is not None else None
    norm_artist = artist_name.lower()

    try:
        if kind == "songs":
            merged = await view._collect_artist_songs()
            if req_seq != view._detail_req_seq:
                return
            if prev_snap is not None:
                view._detail_stack.append(prev_snap)
            view._show_artist_section_view(
                artist_name, platform, kind="songs", tracks=merged, albums=[], top_count=top_count,
            )
            return

        merged_albums: list[dict] = list(base_albums)
        seen_alb = {
            (str(a.get("id") or ""), str(a.get("name") or "").lower())
            for a in merged_albums
            if isinstance(a, dict)
        }
        if callable(search_fn):
            try:
                raw = await search_fn(platform, artist_name, kind="albums", limit=40)
                for alb in raw or ():
                    if not isinstance(alb, dict):
                        continue
                    sub = str(alb.get("artist") or alb.get("subtitle") or "").lower()
                    if norm_artist and sub and norm_artist not in sub and "single" not in sub and "ep" not in sub:
                        continue
                    key = (str(alb.get("id") or ""), str(alb.get("name") or "").lower())
                    if key in seen_alb:
                        continue
                    seen_alb.add(key)
                    merged_albums.append(alb)
            except Exception:
                pass
        if req_seq != view._detail_req_seq:
            return
        if prev_snap is not None:
            view._detail_stack.append(prev_snap)
        merged_albums = view._sort_releases_newest_first(merged_albums)
        view._show_artist_section_view(artist_name, platform, kind="albums", tracks=[], albums=merged_albums)
    except Exception:
        if req_seq == view._detail_req_seq:
            view._restore_failed_detail()


def _show_artist_section_view(
    view,
    artist_name: str,
    platform: str,
    *,
    kind: str,
    tracks: list[Track],
    albums: list[dict],
    top_count: int = 0,
) -> None:
    """Renderiza la subvista completa de Canciones o Álbumes dentro del detalle del artista."""
    from ui.mobile import is_compact as _is_compact_sec

    view._detail_current = {
        "mode": "artist_section",
        "title": artist_name,
        "platform": platform,
        "kind": kind,
        "tracks": list(tracks),
        "albums": list(albums),
        "top_count": top_count,
    }
    view._detail_loading = False
    view._detail_tracks = list(tracks)
    view._detail_albums = list(albums)
    view._detail_title_str = artist_name
    view._detail_platform = platform
    view._detail_is_artist = False

    sec_title = t("search.tab.songs") if kind != "albums" else t("search.tab.albums")
    count_n = len(tracks) if kind != "albums" else len(albums)
    header_controls: list[ft.Control] = [
        kicker(artist_name.upper()),
        ft.Text(
            f"{sec_title} ({count_n})",
            size=20,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        ),
    ]
    if kind != "albums" and tracks:
        btn_h = int(scaled_height(40) or 40)
        header_controls.append(
            ft.Row(
                controls=[
                    _primary_btn(
                        t("playlist_detail.btn.play"),
                        PIcons.PLAY,
                        lambda _e: view._play_detail_all(),
                        height=40,
                    ),
                    app_icon_button(
                        PIcons.SHUFFLE,
                        size=18,
                        icon_color=TEXT_MUTED,
                        hover_color_icon=TEXT_PRIMARY,
                        tooltip=t("playlist_detail.btn.shuffle"),
                        on_click=lambda _e: view._play_detail_shuffle(),
                        width=btn_h,
                        height=btn_h,
                        bgcolor=BG_PANEL,
                        hover_bgcolor=BG_INSET,
                        border=ft.Border.all(1, BORDER_MUTED),
                        border_radius=RADIUS_SHARP,
                    ),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        )
    rows: list[ft.Control] = [
        ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SM,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
            margin=ft.Margin.only(bottom=SPACE_2),
            content=ft.Column(controls=header_controls, spacing=SPACE_2, tight=True),
        )
    ]
    if kind != "albums":
        # Solo el top trae orden de popularidad; el resto sale de la búsqueda.
        for index, tr in enumerate(tracks):
            if index == 0 and top_count:
                rows.append(kicker(f"TOP {top_count}"))
            elif index == top_count and top_count:
                rows.append(kicker(t("search.detail.more_songs").upper()))
            rows.append(view._build_song_result_row(
                tr,
                platform=platform,
                collection_index=index,
                rank_number=(index + 1) if index < top_count else None,
            ))
    else:
        compact = _is_compact_sec(view._page_ref)
        card_w = 132 if compact else 156
        sorted_albs = view._sort_releases_newest_first(albums)
        cards = [
            view._build_album_card(
                alb,
                platform=platform,
                card_width=card_w,
                compact_footer=compact,
            )
            for alb in sorted_albs
        ]
        rows.append(
            ft.Container(
                padding=ft.Padding.only(bottom=SPACE_3),
                content=ft.Row(
                    controls=cards,
                    wrap=True,
                    spacing=SPACE_3,
                    run_spacing=SPACE_3,
                ),
            )
        )
    view._detail_lv.controls = rows
    view._results_stack.visible = False
    if getattr(view, "_search_header_panel", None) is not None:
        view._search_header_panel.visible = False
    if getattr(view, "_search_header_div", None) is not None:
        view._search_header_div.visible = False
    view._publish_detail()


def _restore_detail_snapshot(view, snap: dict) -> None:
    if snap.get("mode") == "artist_section":
        view._show_artist_section_view(
            str(snap.get("title") or ""),
            str(snap.get("platform") or view._platform),
            kind=str(snap.get("kind") or "songs"),
            tracks=list(snap.get("tracks") or ()),
            albums=list(snap.get("albums") or ()),
            top_count=int(snap.get("top_count") or 0),
        )
        return
    view._detail_artist_external_url = str(snap.get("external_url") or "")
    view._show_detail(
        str(snap.get("title") or ""),
        list(snap.get("tracks") or ()),
        platform=str(snap.get("platform") or view._platform),
        cover=str(snap.get("cover") or ""),
        item_id=str(snap.get("item_id") or ""),
        albums=list(snap.get("albums") or ()) or None,
        related=snap.get("related"),
        is_artist=bool(snap.get("is_artist", False)),
        artist_subtitle=str(snap.get("artist_subtitle") or ""),
    )


async def _open_album_by_name(
    view,
    platform: str,
    album_name: str,
    artist_name: str = "",
    *,
    push_history: bool = True,
    missing_only: bool = False,
) -> None:
    service = getattr(view.app_state, "service", None)
    search_fn = getattr(service, "search_catalog", None) if service is not None else None
    if not callable(search_fn):
        notify(view._page_ref, t("search.notify.album_unavailable"), kind="error")
        return
    view._detail_req_seq += 1
    req_seq = view._detail_req_seq
    was_detail_open = bool(view._detail_box.visible and view._detail_current is not None)
    plat = view._resolve_catalog_platform(platform)
    q = f"{album_name} {artist_name}".strip()
    status_msg = t("search.status.loading_album", name=album_name)
    view._set_status(status_msg)
    view._show_detail_loading(status_msg)
    try:
        items = await search_fn(plat, q, kind="albums", limit=5)
        if not items and artist_name:
            items = await search_fn(plat, album_name, kind="albums", limit=5)
    except Exception as exc:  # noqa: BLE001
        if req_seq == view._detail_req_seq:
            view._restore_failed_detail()
            notify(view._page_ref, t("search.notify.album_load_error", error=exc), kind="error")
        return
    if req_seq != view._detail_req_seq:
        return
    if not items:
        view._restore_failed_detail()
        notify(view._page_ref, t("search.notify.album_unavailable"), kind="warn")
        return
    best = view._pick_best_catalog_match(items, album_name, artist_name)
    aid = str(best.get("id") or "")
    aname = str(best.get("name") or album_name)
    acov = str(best.get("img_url") or "")
    if aid:
        await view._open_album(
            plat,
            aid,
            aname,
            acov,
            push_history=bool(push_history and was_detail_open),
            _req_seq=req_seq,
            missing_only=missing_only,
        )
    else:
        view._restore_failed_detail()
        notify(view._page_ref, t("search.notify.album_unavailable"), kind="warn")


def _build_related_artist_card(view, platform: str, artist: dict) -> ft.Control:
    """Tarjeta con portada y nombre; abre el perfil igual que el icono del artista."""
    artist_id = str(artist.get("id") or "")
    name = str(artist.get("name") or artist_id)
    image = str(artist.get("img_url") or "")
    return ft.Container(
        width=128,
        padding=ft.Padding.all(SPACE_2),
        bgcolor=BG_PANEL,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        ink=True,
        on_click=lambda _e, a=artist: spawn_task(view._open_artist(
            platform, str(a.get("id") or ""), str(a.get("name") or ""),
            str(a.get("img_url") or ""), push_history=True)),
        content=ft.Column(
            controls=[
                _search_thumb(image, box=96, icon_size=32),
                app_text(name, size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE,
                         max_lines=1, overflow=ft.TextOverflow.ELLIPSIS),
            ],
            spacing=SPACE_2,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


def _build_artist_hero(view, name: str, cover: str, platform: str, subtitle: str) -> ft.Container:
    """Cabecera de artista coherente con el estilo afilado Neo-Ukiyo de Melomaniac (B3)."""
    plat_glyph = _PLATFORM_ICONS.get(platform, PIcons.MUSIC_NOTE)
    btn_h = int(scaled_height(40) or 40)
    cover_sz = 136
    avatar = ft.Container(
        width=cover_sz,
        height=cover_sz,
        border_radius=RADIUS_SM,
        bgcolor=SKELETON_DARK,
        border=ft.Border.all(1, BORDER_MUTED),
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        alignment=ft.Alignment.CENTER,
        content=_search_thumb(cover, box=cover_sz, icon_size=40),
    )
    controls_col: list[ft.Control] = [
        avatar,
        ft.Text(
            name,
            size=22,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            text_align=ft.TextAlign.CENTER,
            max_lines=2,
            overflow=ft.TextOverflow.ELLIPSIS,
        ),
    ]
    if subtitle:
        controls_col.append(
            app_text(
                subtitle,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
                max_lines=2,
                overflow=ft.TextOverflow.ELLIPSIS,
                text_align=ft.TextAlign.CENTER,
            )
        )
    artist_actions = view._artist_more_actions()
    action_btns: list[ft.Control] = [
        _primary_btn(
            t("playlist_detail.btn.play"),
            PIcons.PLAY,
            lambda _e: view._play_detail_all(),
            height=40,
        ),
        app_icon_button(
            PIcons.SHUFFLE,
            size=18,
            icon_color=TEXT_MUTED,
            hover_color_icon=TEXT_PRIMARY,
            tooltip=t("playlist_detail.btn.shuffle"),
            on_click=lambda _e: view._play_detail_shuffle(),
            width=btn_h,
            height=btn_h,
            bgcolor=BG_PANEL,
            hover_bgcolor=BG_INSET,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        ),
    ]
    if artist_actions:
        action_btns.append(
            ft.Container(
                width=btn_h,
                height=btn_h,
                bgcolor=BG_PANEL,
                border=ft.Border.all(1, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
                alignment=ft.Alignment.CENTER,
                content=build_context_menu_button(
                    view._artist_more_actions,
                    tooltip=t("playlist_detail.btn.more_options"),
                    width=max(24, btn_h - 2),
                    height=max(24, btn_h - 2),
                    icon_size=18,
                    compact_target=False,
                ),
            )
        )
    controls_col.append(
        ft.Row(
            controls=action_btns,
            spacing=SPACE_2,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    )
    return ft.Container(
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SM,
        padding=ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_4),
        margin=ft.Margin.only(bottom=SPACE_2),
        content=ft.Stack(
            controls=[
                ft.Column(
                    controls=controls_col,
                    spacing=SPACE_2,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    tight=True,
                ),
                ft.Container(
                    right=0,
                    top=0,
                    tooltip=platform,
                    content=app_icon(plat_glyph, size=15, color=TEXT_MUTED),
                ),
            ],
        ),
    )


def _show_detail(
    view,
    title: str,
    tracks: list[Track],
    *,
    platform: str,
    cover: str = "",
    item_id: str = "",
    albums: list[dict] | None = None,
    related: list[dict] | None = None,
    is_artist: bool = False,
    artist_subtitle: str = "",
    owned_keys=frozenset(),
    missing_only: bool = False,
) -> None:
    view._detail_loading = False
    view._detail_owned_keys = frozenset(owned_keys)
    view._detail_tracks = list(tracks)
    view._detail_albums = list(albums or ())
    view._detail_title_str = title
    view._detail_platform = platform
    view._detail_cover = cover
    view._detail_id = item_id
    view._detail_current = {
        "mode": "detail",
        "title": title,
        "tracks": list(tracks),
        "platform": platform,
        "cover": cover,
        "item_id": item_id,
        "albums": list(albums or ()),
        "related": list(related or ()),
        "is_artist": bool(is_artist),
        "artist_subtitle": artist_subtitle,
        "external_url": view._detail_artist_external_url if is_artist else "",
    }
    view._detail_kicker.value = str(platform or "").upper()
    view._detail_platform_icon.value = _PLATFORM_ICONS.get(platform, PIcons.MUSIC_NOTE)
    view._detail_platform_badge.tooltip = str(platform or "")
    view._detail_title.value = title
    if missing_only:
        view._detail_count.value = tn(
            "search.detail.missing_one",
            "search.detail.missing_other",
            len(tracks),
        )
    else:
        view._detail_count.value = tn(
            "playlist_detail.header.tracks_one",
            "playlist_detail.header.tracks_other",
            len(tracks),
        )
    inferred_artist = (
        ""
        if is_artist
        else next((str(getattr(tr, "artist", "") or "").strip() for tr in tracks if getattr(tr, "artist", "")), "")
    )
    view._detail_artist_name = inferred_artist
    view._detail_artist_txt.value = inferred_artist
    view._detail_artist_btn.visible = bool(inferred_artist)
    cov_src = cover or next((getattr(tr, "img_url", "") for tr in tracks if getattr(tr, "img_url", "")), "")
    view._detail_cover_box.content = _search_thumb(cov_src, box=view._detail_cover_size, icon_size=38)

    view._detail_is_artist = bool(is_artist)
    header_ctrl: ft.Control = (
        view._build_artist_hero(title, cov_src, platform, artist_subtitle)
        if is_artist
        else view._detail_header_block
    )
    rows: list[ft.Control] = [header_ctrl]
    if is_artist and tracks:
        rows.append(
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_2),
                ink=True,
                on_click=lambda _e: spawn_task(view._open_artist_section("songs")),
                content=ft.Row(
                    controls=[
                        kicker(f"TOP {len(tracks)} · {t('search.tab.songs').upper()}"),
                        ft.Container(expand=True),
                        app_icon(PIcons.CARET_RIGHT, size=14, color=TEXT_MUTED),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        )
    rows.extend(
        view._build_song_result_row(
            tr,
            platform=platform,
            collection_index=index,
            rank_number=(index + 1) if is_artist else None,
        )
        for index, tr in enumerate(tracks)
    )
    if albums:
        sorted_albs = view._sort_releases_newest_first(albums)
        rows.append(
            ft.Container(
                padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_3, bottom=SPACE_2),
                ink=True,
                on_click=lambda _e: spawn_task(view._open_artist_section("albums")),
                content=ft.Row(
                    controls=[
                        kicker(f"{t('search.tab.albums')} ({len(sorted_albs)})"),
                        ft.Container(expand=True),
                        app_icon(PIcons.CARET_RIGHT, size=14, color=TEXT_MUTED),
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
        )
        album_cards = [
            view._build_album_card(
                alb,
                platform=platform,
                card_width=142,
                compact_footer=False,
            )
            for alb in sorted_albs
        ]
        rows.append(
            ft.Container(
                padding=ft.Padding.only(bottom=SPACE_3),
                content=ft.Row(
                    controls=album_cards,
                    spacing=SPACE_3,
                    scroll=ft.ScrollMode.AUTO,
                ),
            )
        )
    if is_artist and related:
        cards = []
        seen = {item_id}
        for artist in related:
            aid = str(artist.get("id") or "")
            if not aid or aid in seen:
                continue
            seen.add(aid)
            cards.append(view._build_related_artist_card(platform, artist))
        if cards:
            rows.extend([
                kicker(t("manage.catalog.related_artists_section")),
                ft.Container(
                    padding=ft.Padding.only(bottom=SPACE_3),
                    content=ft.Row(cards, spacing=SPACE_3, scroll=ft.ScrollMode.AUTO),
                ),
            ])
    view._detail_lv.controls = rows
    view._results_stack.visible = False
    if getattr(view, "_search_header_panel", None) is not None:
        view._search_header_panel.visible = False
    if getattr(view, "_search_header_div", None) is not None:
        view._search_header_div.visible = False
    view._publish_detail()
