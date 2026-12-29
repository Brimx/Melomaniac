"""ui/views/home_recents.py — Continuar, favoritos y recientes de Inicio."""

from __future__ import annotations

import asyncio
import os
from typing import Any

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t
from core.library_models import PlaylistSummary
from core.models import Track
from services import settings_store
from ui.components.context_menu import ContextMenuAction, wrap_with_context_menu
from ui.components.playlist_card import PlaylistCard
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.widgets import apply_paper_relief, notify, safe_update, spawn_task
from ui.theme.fonts import font_family_for, mono_family
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    BG_SURFACE,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_META,
    FS_SM,
    HOME_CONTINUAR_ART,
    PAPER_LIFT_SM,
    RADIUS_SHARP,
    SPACE_1,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_RECENT_LIMIT = 6
_RECENT_CARD_W = 136


def _load_last_playback(view) -> dict[str, Any] | None:
    getter = getattr(settings_store, "get_last_playback", None)
    if callable(getter):
        try:
            val = getter()
            return dict(val) if isinstance(val, dict) and (val.get("title") or val.get("name")) else None
        except Exception:
            return None
    try:
        data = settings_store.load_settings().get("last_playback")
        if isinstance(data, dict) and (data.get("title") or data.get("name")):
            return dict(data)
    except Exception:
        pass
    return None


def _capture_last_playback(view, *, persist: bool = False) -> None:
    pb = view.player_bar
    current = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
    if current is None:
        return
    tr = getattr(current, "track", current)
    title = getattr(tr, "title", "") or getattr(tr, "name", "") or getattr(current, "title", "") or getattr(current, "name", "")
    if not title:
        return
    prev_id = (view._last_playback or {}).get("id")
    prev_title = (view._last_playback or {}).get("title")
    cur_id = getattr(tr, "id", "") or getattr(current, "id", "") or ""
    snap = {
        "id": cur_id,
        "title": title,
        "artist": getattr(tr, "artist", "") or "",
        "album": getattr(tr, "album", "") or "",
        "duration": getattr(tr, "duration", "") or "",
        "img_url": getattr(tr, "img_url", "") or "",
        "platform": getattr(tr, "platform", "") or "LOCAL",
        "source_path": getattr(tr, "source_path", "") or getattr(current, "path", "") or "",
        "position_ms": int(getattr(pb, "position_ms", 0) or 0),
        "duration_ms": int(getattr(pb, "duration_ms", 0) or 0),
    }
    view._last_playback = snap
    if persist and (cur_id != prev_id or title != prev_title):
        view._persist_last_playback()


def _persist_last_playback(view) -> None:
    if not view._last_playback:
        return
    setter = getattr(settings_store, "set_last_playback", None)
    if callable(setter):
        try:
            setter(dict(view._last_playback))
        except Exception:
            pass
        return
    try:
        data = settings_store.load_settings()
        data["last_playback"] = dict(view._last_playback)
        settings_store.save_settings(data)
    except Exception:
        pass


def _set_cont_cover(view, img_url: str, art_sz: int, ico_sz: int) -> None:
    key = (str(img_url or ""), art_sz, ico_sz)
    if key == view._last_cont_cover_key:
        return
    view._last_cont_cover_key = key
    update_thumb_content(view._cont_cover_wrap, key[0], box=art_sz, icon_size=ico_sz)
    _refresh_cont_backdrop(view)


def _refresh_cont_backdrop(view, *, update: bool = True) -> None:
    """Con cristal, la portada difuminada llena la tarjeta «Continuar».

    Se difumina una sola vez en un hilo: en pantalla es una imagen normal.
    """
    from ui.theme import tokens as tk

    key = view._last_cont_cover_key
    url = key[0] if key and tk.ACTIVE_GLASS_EFFECT else ""
    wanted = (url, tk.is_light_theme())
    if wanted == getattr(view, "_cont_backdrop_key", ("", False)):
        return
    view._cont_backdrop_key = wanted
    if not url:
        view._platter_card.image = None
        if update:
            safe_update(view._platter_card)
        return
    coro = _load_cont_backdrop(view, wanted)
    if spawn_task(coro) is None:
        coro.close()
        view._cont_backdrop_key = ("", False)


async def _load_cont_backdrop(view, wanted: tuple[str, bool]) -> None:
    from ui.player.cover_art import extract_blurred_backdrop, resolve_local_cover

    url, light = wanted

    def _blur() -> bytes | None:
        cover = resolve_local_cover(url)
        # Tonos topados para que el texto se lea incluso sobre una portada blanca.
        return extract_blurred_backdrop(cover, darken=1.0 if light else 0.32) if cover else None

    data = await asyncio.to_thread(_blur)
    if view._disposed or view._cont_backdrop_key != wanted:
        return
    view._platter_card.image = (
        ft.DecorationImage(src=data, fit=ft.BoxFit.COVER, opacity=0.28 if light else 0.75) if data else None
    )
    safe_update(view._platter_card)


def _sync_continuar(view, *, update: bool = True) -> None:
    pb = view.player_bar
    current = getattr(getattr(pb, "queue", None), "current", None) if pb is not None else None
    art_sz = getattr(view, "_cont_art_sz", HOME_CONTINUAR_ART)
    ico_sz = 26 if art_sz < 100 else 32
    if current is None and view._last_playback is not None:
        saved = view._last_playback
        view._cont_kicker.value = t("home.continue.kicker.last_track")
        view._cont_title.value = saved.get("title") or t("home.continue.saved_track")
        artist = saved.get("artist") or ""
        album = saved.get("album") or ""
        view._cont_sub.value = f"{artist} · {album}".strip(" ·") or t("home.continue.local_audio")
        view._set_cont_cover(saved.get("img_url") or "", art_sz, ico_sz)
        view._sync_progress_bar(int(saved.get("position_ms") or 0), int(saved.get("duration_ms") or 0), update=False)
        view._cont_scene_btn.visible = False
        can_resume = bool(saved.get("source_path") and os.path.isfile(str(saved["source_path"])))
        view._set_primary_btn_label(
            t("home.continue.btn.resume") if can_resume else t("home.continue.btn.explore_library"),
            PIcons.PLAY if can_resume else PIcons.BOOKS,
        )
    elif current is None:
        view._cont_kicker.value = t("home.continue.kicker.idle")
        view._cont_title.value = t("home.continue.title.idle")
        view._cont_sub.value = t("home.continue.sub.idle")
        view._set_cont_cover("", art_sz, ico_sz)
        view._cont_progress.value = 0.0
        view._cont_pos_txt.value = "0:00"
        view._cont_dur_txt.value = "0:00"
        view._cont_scene_btn.visible = False
        view._set_primary_btn_label(t("home.continue.btn.explore_library"), PIcons.BOOKS)
    else:
        tr = getattr(current, "track", current)
        playing = bool(getattr(pb, "is_playing", False))
        view._cont_kicker.value = t("home.continue.kicker.playing") if playing else t("home.continue.kicker.paused")
        view._cont_title.value = (
            getattr(tr, "title", "")
            or getattr(tr, "name", "")
            or getattr(current, "title", "")
            or getattr(current, "name", "")
            or t("home.continue.current_track")
        )
        artist = getattr(tr, "artist", "") or ""
        album = getattr(tr, "album", "") or ""
        view._cont_sub.value = f"{artist} · {album}".strip(" ·") or t("home.continue.local_audio")
        img_url = getattr(tr, "img_url", "") or ""
        view._set_cont_cover(img_url, art_sz, ico_sz)
        pos_ms = int(getattr(pb, "position_ms", 0) or 0)
        dur_ms = int(getattr(pb, "duration_ms", 0) or 0)
        view._sync_progress_bar(pos_ms, dur_ms, update=False)
        view._cont_scene_btn.visible = True
        view._set_primary_btn_label(
            t("home.continue.btn.pause") if playing else t("home.continue.btn.resume"),
            PIcons.PAUSE if playing else PIcons.PLAY,
        )
    if update:
        safe_update(view._platter_card)


def _collect_recent_summaries(view) -> list[PlaylistSummary]:
    lib = view.library_state
    if lib is None:
        return []
    per_platform: list[list[PlaylistSummary]] = []
    by_key: dict[tuple[str, str], PlaylistSummary] = {}
    for plat in (*PLATFORM_ORDER, LOCAL_LIBRARY_LABEL):
        try:
            items = list(lib.get_playlists(plat) or [])
        except Exception:
            items = []
        if items:
            per_platform.append(items)
            for item in items:
                by_key.setdefault((item.platform, item.id), item)

    collected: list[PlaylistSummary] = []
    seen_keys: set[tuple[str, str]] = set()
    # 1) Primero las playlists/carpetas realmente abiertas o reproducidas recientemente
    try:
        persisted = settings_store.get_recent_playlists()
    except Exception:
        persisted = []
    for entry in persisted:
        key = (entry["platform"], entry["id"])
        if key in seen_keys or key not in by_key:
            continue
        seen_keys.add(key)
        collected.append(by_key[key])
        if len(collected) >= _RECENT_LIMIT:
            return collected

    # 2) Si faltan espacios, completar en round-robin entre todas las fuentes
    #    para no llenar la fila solo con la primera plataforma.
    idx = 0
    while len(collected) < _RECENT_LIMIT and per_platform:
        progressed = False
        for bucket in per_platform:
            if idx < len(bucket):
                progressed = True
                item = bucket[idx]
                key = (item.platform, item.id)
                if key not in seen_keys:
                    seen_keys.add(key)
                    collected.append(item)
                    if len(collected) >= _RECENT_LIMIT:
                        return collected
        if not progressed:
            break
        idx += 1
    return collected


def _sync_favorites(view, *, update: bool = True) -> None:
    from services import favorites_store

    fav_playlists = favorites_store.list_favorite_playlists()[:_RECENT_LIMIT]
    fav_tracks = favorites_store.list_favorite_tracks()[: max(0, _RECENT_LIMIT - len(fav_playlists))]
    sig = (
        tuple(
            (
                "pl", s.platform, s.id, s.name, tuple(s.cover_urls or ()), s.track_count,
                settings_store.get_playlist_custom_cover(s.platform, s.id),
            )
            for s in fav_playlists
        ),
        tuple(
            (
                "tr",
                str(e.get("platform") or ""),
                str(e.get("id") or ""),
                str(e.get("name") or ""),
                str(e.get("artist") or ""),
                str(e.get("album") or ""),
                str(e.get("img_url") or "")
                or view._resolved_track_covers.get(
                    view._track_cover_cache_key(
                        str(e.get("platform") or LOCAL_LIBRARY_LABEL),
                        str(e.get("id") or ""),
                        str(e.get("name") or ""),
                        str(e.get("artist") or ""),
                        str(e.get("source_path") or ""),
                    ),
                    "",
                ),
                str(e.get("source_path") or ""),
                str(e.get("source_url") or ""),
                int(e.get("duration_ms") or 0),
            )
            for e in fav_tracks
        ),
    )
    if sig == view._last_favorites_sig:
        return
    view._last_favorites_sig = sig
    cards: list[ft.Control] = [view._build_recent_card(s) for s in fav_playlists]
    for entry in fav_tracks:
        cards.append(view._build_favorite_track_card(entry))
    view._favorites_row.controls = cards
    has_favs = bool(cards)
    view._favorites_sec.visible = has_favs
    if update:
        safe_update(view._favorites_sec)


def _build_favorite_track_card(view, entry: dict[str, Any]) -> ft.Container:
    plat = str(entry.get("platform") or LOCAL_LIBRARY_LABEL)
    ckey = view._track_cover_cache_key(
        plat,
        str(entry.get("id") or ""),
        str(entry.get("name") or ""),
        str(entry.get("artist") or ""),
        str(entry.get("source_path") or ""),
    )
    cover_url = str(entry.get("img_url") or "") or view._resolved_track_covers.get(ckey, "")
    cover_box = ft.Container(
        width=_RECENT_CARD_W,
        height=_RECENT_CARD_W,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(0.8, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28),
    )
    apply_paper_relief(
        cover_box,
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_MUTED,
        canto_color=BORDER_LIGHT,
    )
    title = str(entry.get("name") or t("home.favorites.untitled"))
    artist = str(entry.get("artist") or t("home.favorites.unknown_artist"))

    def _build_track_obj() -> Track:
        src = str(entry.get("source_path") or "")
        return Track(
            id=str(entry.get("id") or ""),
            name=title,
            artist=artist,
            album=str(entry.get("album") or ""),
            duration="",
            img_url=cover_url,
            platform=plat,
            duration_ms=max(0, int(entry.get("duration_ms") or 0)),
            isrc=entry.get("isrc"),
            source_path=src,
            source_url=str(entry.get("source_url") or ""),
        )

    def _play_fav(_e=None) -> None:
        pb = view.player_bar
        if pb is None:
            return
        tr = _build_track_obj()
        if tr.source_path and os.path.isfile(tr.source_path):
            pb.play_single_track(tr)
        else:
            pb.play_tracks([tr])

    def _toggle_fav_card() -> None:
        from services import favorites_store

        tr = _build_track_obj()
        try:
            marked = favorites_store.toggle_favorite_track(tr)
        except Exception as exc:
            notify(view._page_ref, t("player.bar.favorite_error", error=exc), kind="error")
            return
        pb = getattr(view, "player_bar", None)
        if pb is not None:
            for name in ("_sync_ui", "_notify_listeners"):
                if callable(getattr(pb, name, None)):
                    getattr(pb, name)()
        key = "player.bar.favorite_added" if marked else "player.bar.favorite_removed"
        notify(view._page_ref, t(key, title=title))
        view._sync_favorites()

    def _fav_card_actions() -> list[ContextMenuAction]:
        from services import favorites_store

        tr = _build_track_obj()
        is_fav = False
        try:
            is_fav = bool(favorites_store.is_favorite_track(tr))
        except Exception:
            is_fav = True
        return [
            ContextMenuAction(
                t("player.bar.favorite_remove") if is_fav else t("player.bar.favorite_add"),
                icon=PIcons.HEART,
                on_click=_toggle_fav_card,
            ),
        ]

    card_body = ft.Column(
        controls=[
            cover_box,
            ft.Text(
                title,
                size=FS_SM,
                color=TEXT_PRIMARY,
                font_family=font_family_for(title, "semibold"),
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            ft.Text(
                artist,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("regular"),
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
        ],
        spacing=SPACE_1,
        tight=True,
    )

    return ft.Container(
        width=_RECENT_CARD_W,
        ink=True,
        on_click=_play_fav,
        content=wrap_with_context_menu(
            card_body,
            _fav_card_actions,
            title=title,
            get_page=lambda: view._page_ref,
        ),
    )


def _collect_recent_items(view) -> list[tuple[str, Any]]:
    lib = view.library_state
    per_platform: list[list[PlaylistSummary]] = []
    by_key: dict[tuple[str, str], PlaylistSummary] = {}
    if lib is not None:
        for plat in (*PLATFORM_ORDER, LOCAL_LIBRARY_LABEL):
            try:
                items = list(lib.get_playlists(plat) or [])
            except Exception:
                items = []
            if items:
                per_platform.append(items)
                for item in items:
                    by_key.setdefault((item.platform, item.id), item)

    merged: list[tuple[float, str, Any]] = []
    seen_pl: set[tuple[str, str]] = set()
    try:
        persisted_pl = settings_store.get_recent_playlists()
    except Exception:
        persisted_pl = []
    for entry in persisted_pl:
        key = (entry["platform"], entry["id"])
        if key in seen_pl or key not in by_key:
            continue
        seen_pl.add(key)
        merged.append((float(entry.get("ts") or 0.0), "playlist", by_key[key]))

    try:
        persisted_albums = settings_store.get_recent_albums()
    except Exception:
        persisted_albums = []
    for entry in persisted_albums:
        merged.append((float(entry.get("ts") or 0.0), "album", entry))

    merged.sort(key=lambda item: item[0], reverse=True)
    collected: list[tuple[str, Any]] = [(kind, obj) for _, kind, obj in merged[:_RECENT_LIMIT]]

    idx = 0
    while len(collected) < _RECENT_LIMIT and per_platform:
        progressed = False
        for bucket in per_platform:
            if idx < len(bucket):
                progressed = True
                item = bucket[idx]
                key = (item.platform, item.id)
                if key not in seen_pl:
                    seen_pl.add(key)
                    collected.append(("playlist", item))
                    if len(collected) >= _RECENT_LIMIT:
                        return collected
        if not progressed:
            break
        idx += 1
    return collected


def _sync_recents(view, *, update: bool = True) -> None:
    items = view._collect_recent_items()
    sig_parts: list[tuple] = []
    for kind, obj in items:
        if kind == "album":
            sig_parts.append(
                (
                    "album",
                    str(obj.get("platform") or ""),
                    str(obj.get("id") or ""),
                    str(obj.get("name") or ""),
                    str(obj.get("artist") or ""),
                    str(obj.get("img_url") or ""),
                )
            )
        else:
            sig_parts.append(
                (
                    "pl", obj.platform, obj.id, obj.name, tuple(obj.cover_urls or ()), obj.track_count,
                    settings_store.get_playlist_custom_cover(obj.platform, obj.id),
                )
            )
    sig = tuple(sig_parts)
    if sig == view._last_recents_sig:
        return
    view._last_recents_sig = sig
    if not items:
        view._recents_row.controls = []
        view._recents_row.visible = False
        view._recents_empty_box.visible = True
    else:
        view._recents_empty_box.visible = False
        view._recents_row.visible = True
        view._recents_row.controls = [
            view._build_recent_album_card(obj) if kind == "album" else view._build_recent_card(obj)
            for kind, obj in items
        ]
    if update:
        safe_update(view._recents_empty_box)
        safe_update(view._recents_row)


def _build_recent_album_card(view, entry: dict[str, Any]) -> ft.Container:
    name = str(entry.get("name") or t("search.detail.album_fallback"))
    artist = str(entry.get("artist") or "")
    platform = str(entry.get("platform") or "")
    cover_url = str(entry.get("img_url") or "")
    album_label = t("search.detail.album_fallback")
    meta_txt = f"{artist} · {album_label}" if artist else album_label
    cover_box = ft.Container(
        width=_RECENT_CARD_W,
        height=_RECENT_CARD_W,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(0.8, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28),
    )
    apply_paper_relief(
        cover_box,
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_MUTED,
        canto_color=BORDER_LIGHT,
    )
    def _exclude_album() -> None:
        from services.flow import FlowService

        async def _run() -> None:
            st = getattr(view, "app_state", None)
            flow = getattr(getattr(st, "insights", None), "flow", None) or FlowService()
            changed = await asyncio.to_thread(flow.set_album_excluded, name, artist, active=True)
            if changed:
                notify(view._page_ref, t("flow.profile.album_excluded_notice", album=name))

        try:
            view._page_ref.run_task(_run)
        except Exception:
            spawn_task(_run())

    album_body = ft.Column(
        controls=[
            cover_box,
            ft.Text(
                name,
                size=FS_SM,
                color=TEXT_PRIMARY,
                font_family=font_family_for(name, "semibold"),
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
            ft.Text(
                meta_txt,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("regular"),
                max_lines=1,
                overflow=ft.TextOverflow.ELLIPSIS,
            ),
        ],
        spacing=SPACE_1,
        tight=True,
    )
    return ft.Container(
        width=_RECENT_CARD_W,
        ink=True,
        on_click=lambda _, n=name, a=artist, p=platform: view._open_recent_album(n, a, p),
        content=wrap_with_context_menu(
            album_body,
            lambda: [
                ContextMenuAction(
                    t("flow.menu.exclude_album"),
                    icon=PIcons.EYE_SLASH,
                    on_click=_exclude_album,
                )
            ],
            title=name,
            get_page=lambda: view._page_ref,
        ),
    )


def _build_recent_card(view, summary: PlaylistSummary) -> PlaylistCard:
    from ui.mobile import is_compact

    return PlaylistCard(
        summary,
        on_tap=view._open_recent,
        card_width=_RECENT_CARD_W,
        compact_footer=True,
        touch_menu=is_compact(view._page_ref),
    )
