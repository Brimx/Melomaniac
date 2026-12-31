"""ui/views/home_recommendations.py — Recomendaciones y novedades de Inicio."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Sequence

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t
from core.models import Track
from services import settings_store
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import apply_paper_relief, safe_update
from ui.theme.fonts import font_family_for, mono_family
from ui.theme.tokens import (
    BG_SURFACE,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_META,
    FS_SM,
    PAPER_LIFT_SM,
    RADIUS_SM,
    SPACE_1,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.views.home_recents import _RECENT_CARD_W, _RECENT_LIMIT

_logger = logging.getLogger(__name__)


def _compute_recs_inputs_sig(view) -> tuple:
    lib_parts: list[tuple[str, int, str]] = []
    lib = view.library_state
    if lib is not None:
        for plat in PLATFORM_ORDER:
            snap = None
            if hasattr(lib, "get_snapshot"):
                try:
                    snap = lib.get_snapshot(plat)
                except Exception:
                    snap = None
            if snap is not None:
                items = getattr(snap, "items", None) or ()
                synced_at = str(getattr(snap, "synced_at", "") or "")
                lib_parts.append((plat, len(items), synced_at))
            elif hasattr(lib, "get_playlists"):
                try:
                    items = lib.get_playlists(plat) or ()
                except Exception:
                    items = ()
                lib_parts.append((plat, len(items), ""))
        local_pl = len(getattr(lib, "local_playlists", None) or ())
        local_fld = len(getattr(lib, "local_folders", None) or ())
        lib_parts.append((LOCAL_LIBRARY_LABEL, local_pl, str(local_fld)))

    fav_keys: tuple = ()
    fav_count = 0
    try:
        from services import favorites_store
        fav_pls = tuple(sorted(favorites_store.favorite_playlist_keys()))
        fav_tracks = favorites_store.list_favorite_tracks()
        fav_count = len(fav_tracks)
        fav_keys = (
            fav_pls,
            tuple(
                (
                    str(e.get("platform") or ""),
                    str(e.get("id") or ""),
                    str(e.get("source_path") or ""),
                )
                for e in fav_tracks
            ),
        )
    except Exception:
        pass

    try:
        show_releases = bool(settings_store.get_home_show_releases())
    except Exception:
        show_releases = True
    try:
        flow_mix = str(settings_store.get_flow_mix())
    except Exception:
        flow_mix = "balanced"
    try:
        flow_sources = tuple(sorted((settings_store.get_flow_sources() or {}).items()))
    except Exception:
        flow_sources = ()
    excluded: tuple = ()
    getter_excl = getattr(settings_store, "get_excluded_artists", None)
    if callable(getter_excl):
        try:
            excluded = tuple(sorted(str(a) for a in (getter_excl() or ())))
        except Exception:
            excluded = ()
    else:
        insights = getattr(view.app_state, "insights", None)
        flow = getattr(insights, "flow", None)
        fb_fn = getattr(flow, "feedback", None)
        if callable(fb_fn):
            try:
                fb = fb_fn()
                excluded = (
                    tuple(sorted(str(a) for a in (getattr(fb, "excluded_artists", ()) or ()))),
                    tuple(sorted(str(a) for a in (getattr(fb, "artist_seeds", ()) or ()))),
                )
            except Exception:
                excluded = ()

    # El perfil de Flow cambia al escuchar: su firma liviana invalida las recomendaciones.
    history_sig: tuple = ()
    try:
        from services import authentication as _auth
        parts = []
        for path in (
            getattr(_auth, "PLAY_HISTORY_JSONL", None),
            getattr(_auth, "LISTENING_DB", None),
            getattr(_auth, "FLOW_FEEDBACK_JSON", None),
            getattr(_auth, "INTEGRATIONS_JSON", None),
        ):
            if path is None:
                continue
            try:
                st = path.stat()
                parts.append((path.name, st.st_mtime_ns, st.st_size))
            except OSError:
                parts.append((path.name, 0, 0))
        history_sig = tuple(parts)
    except Exception:
        history_sig = ()

    return (
        tuple(lib_parts),
        fav_count,
        fav_keys,
        show_releases,
        flow_mix,
        flow_sources,
        excluded,
        history_sig,
    )


def _schedule_home_recommendations(view) -> None:
    if view._disposed or view._recs_loading:
        return
    insights = getattr(view.app_state, "insights", None)
    if insights is None or not callable(getattr(insights, "catalog", None)):
        return
    inputs_sig = view._compute_recs_inputs_sig()
    now = time.monotonic()
    if not (
        view._recs_dirty
        or inputs_sig != view._last_recs_inputs_sig
        or view._last_recs_at == 0.0
        or (now - view._last_recs_at) >= 300.0
    ):
        return
    run_task = getattr(view._page_ref, "run_task", None)
    if not callable(run_task):
        return
    try:
        run_task(view._load_home_recommendations)
    except Exception:
        pass


async def _load_home_recommendations(view) -> None:
    if view._disposed or view._recs_loading:
        return
    insights = getattr(view.app_state, "insights", None)
    if insights is None or not callable(getattr(insights, "catalog", None)):
        return
    inputs_sig = view._compute_recs_inputs_sig()
    view._recs_loading = True
    view._recs_gen = int(getattr(view, "_recs_gen", 0) or 0) + 1
    generation = view._recs_gen
    try:
        def _fetch():
            from services import favorites_store
            from services.releases import fetch_recent_releases

            catalog = insights.catalog()
            result = catalog.build(limit=8)
            foryou: list[Any] = []
            if callable(getattr(catalog, "station", None)):
                foryou = list(catalog.station("personal", limit=10, mix="familiar") or ())
            if not foryou:
                foryou = list(getattr(result, "songs", ()) or ())
            if not foryou:
                profile = getattr(result, "profile", None)
                foryou = list(getattr(profile, "affinities", ()) or ())[:10]

            # Resolver portadas faltantes (locales embebidas o caché/API) para Para ti y Favoritos
            missing: list[tuple[str, Track]] = []
            seen_keys: set[str] = set()
            for item in foryou[:10]:
                tr = getattr(item, "track", None)
                if tr is None or str(getattr(tr, "img_url", "") or "").strip():
                    continue
                ckey = view._track_cover_cache_key(
                    str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""),
                    str(tr.artist or ""), str(getattr(tr, "source_path", "") or ""),
                )
                if ckey not in seen_keys and ckey not in view._resolved_track_covers:
                    seen_keys.add(ckey)
                    missing.append((ckey, tr))
            for fav in favorites_store.list_favorite_tracks()[:_RECENT_LIMIT]:
                if str(fav.get("img_url") or "").strip():
                    continue
                plat = str(fav.get("platform") or LOCAL_LIBRARY_LABEL)
                ckey = view._track_cover_cache_key(
                    plat, str(fav.get("id") or ""), str(fav.get("name") or ""),
                    str(fav.get("artist") or ""), str(fav.get("source_path") or ""),
                )
                if ckey not in seen_keys and ckey not in view._resolved_track_covers:
                    seen_keys.add(ckey)
                    missing.append((
                        ckey,
                        Track(
                            id=str(fav.get("id") or ""),
                            name=str(fav.get("name") or ""),
                            artist=str(fav.get("artist") or ""),
                            album=str(fav.get("album") or ""),
                            duration="",
                            img_url="",
                            platform=plat,
                            source_path=str(fav.get("source_path") or ""),
                        ),
                    ))
            resolved_covers = view._resolve_tracks_missing_covers(missing) if missing else {}

            if settings_store.get_home_show_releases():
                seed_artists, owned_albums = view._collect_release_seed_artists(result)
                live_releases = fetch_recent_releases(
                    seed_artists,
                    owned_albums=owned_albums,
                    window_days=120,
                    limit=10,
                )
            else:
                live_releases = ()
            return result, tuple(foryou[:10]), live_releases, resolved_covers

        result, foryou_items, live_releases, resolved_covers = await asyncio.to_thread(_fetch)
    except Exception:
        _logger.warning("No se pudieron cargar las recomendaciones de Inicio", exc_info=True)
        view._recs_dirty = True
        return
    finally:
        view._recs_loading = False
    if view._disposed or generation != int(getattr(view, "_recs_gen", 0) or 0):
        return
    if inputs_sig != view._compute_recs_inputs_sig():
        # Llegaron cambios mientras se calculaba: descartar y recalcular.
        view._recs_dirty = True
        try:
            view._schedule_home_recommendations()
        except Exception:
            pass
        return
    if resolved_covers:
        view._resolved_track_covers.update(resolved_covers)
        view._sync_favorites(update=True)
    view._apply_home_recommendations(
        result,
        foryou_items=foryou_items,
        live_releases=live_releases,
        update=True,
    )
    view._last_recs_inputs_sig = inputs_sig
    view._last_recs_at = time.monotonic()
    view._recs_dirty = False


def _apply_home_recommendations(
    view,
    result: Any,
    *,
    foryou_items: Sequence[Any] = (),
    live_releases: Sequence[Any] = (),
    update: bool = True,
) -> None:
    rotation = tuple(getattr(result, "rotation", ()) or ()) if result is not None else ()
    releases = tuple(getattr(result, "new_releases", ()) or ()) if result is not None else ()
    changed_visibility = False

    foryou_tracks = [
        item.track for item in foryou_items if getattr(item, "track", None) is not None
    ]
    if not foryou_tracks and result is not None:
        foryou_tracks = [
            item.track
            for item in tuple(getattr(result, "songs", ()) or ())[:10]
            if getattr(item, "track", None) is not None
        ]
    foryou_sig = tuple(
        (
            str(tr.platform or ""),
            str(tr.id or ""),
            str(tr.name or ""),
            str(tr.artist or ""),
            str(tr.img_url or "")
            or view._resolved_track_covers.get(
                view._track_cover_cache_key(
                    str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""),
                    str(tr.artist or ""), str(getattr(tr, "source_path", "") or ""),
                ),
                "",
            ),
        )
        for tr in foryou_tracks
    )
    if foryou_sig != view._last_foryou_sig:
        view._last_foryou_sig = foryou_sig
        view._foryou_row.controls = [
            view._build_rotation_card(
                foryou_tracks,
                i,
                tr,
                cover_override=str(tr.img_url or "")
                or view._resolved_track_covers.get(
                    view._track_cover_cache_key(
                        str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""),
                        str(tr.artist or ""), str(getattr(tr, "source_path", "") or ""),
                    ),
                    "",
                ),
            )
            for i, tr in enumerate(foryou_tracks)
        ]
        want_vis = bool(foryou_tracks)
        if view._foryou_sec.visible != want_vis:
            changed_visibility = True
        view._foryou_sec.visible = want_vis
        if update:
            safe_update(view._foryou_sec)

    rot_tracks = [item.track for item in rotation if getattr(item, "track", None) is not None]
    rot_sig = tuple(
        (str(tr.platform or ""), str(tr.id or ""), str(tr.name or ""), str(tr.artist or ""), str(tr.img_url or ""))
        for tr in rot_tracks
    )
    if rot_sig != view._last_rotation_sig:
        view._last_rotation_sig = rot_sig
        view._rotation_row.controls = [
            view._build_rotation_card(rot_tracks, i, tr)
            for i, tr in enumerate(rot_tracks)
        ]
        want_vis = bool(rot_tracks)
        if view._rotation_sec.visible != want_vis:
            changed_visibility = True
        view._rotation_sec.visible = want_vis
        if update:
            safe_update(view._rotation_sec)

    # Combinar lanzamientos en vivo (álbumes/EPs/sencillos con fecha) y los del catálogo
    merged_releases: list[tuple[str, str, str, str, str, str]] = []
    if settings_store.get_home_show_releases():
        seen_rel: set[tuple[str, str]] = set()
        for rel in live_releases:
            title = str(getattr(rel, "title", "") or "").strip()
            artist = str(getattr(rel, "artist", "") or "").strip()
            if not title or not artist:
                continue
            rk = (artist.casefold(), title.casefold())
            if rk in seen_rel:
                continue
            seen_rel.add(rk)
            merged_releases.append((
                title,
                artist,
                str(getattr(rel, "platform", "") or ""),
                str(getattr(rel, "img_url", "") or ""),
                str(getattr(rel, "record_type", "album") or "album"),
                str(getattr(rel, "release_date", "") or ""),
            ))
        for group in releases:
            rep = getattr(group, "representative", None)
            tr = getattr(rep, "track", None)
            if tr is None:
                continue
            title = str(getattr(group, "label", "") or getattr(tr, "album", "") or getattr(tr, "name", "")).strip()
            artist = str(getattr(tr, "album_artist", "") or getattr(tr, "artist", "")).strip()
            if not title or not artist:
                continue
            rk = (artist.casefold(), title.casefold())
            if rk in seen_rel:
                continue
            seen_rel.add(rk)
            merged_releases.append((
                title,
                artist,
                str(getattr(tr, "platform", "") or ""),
                str(getattr(tr, "img_url", "") or ""),
                "album",
                str(getattr(tr, "release_date", "") or ""),
            ))

    merged_releases.sort(key=lambda row: row[5] or "", reverse=True)
    rel_sig = tuple(merged_releases)
    if rel_sig != view._last_releases_sig:
        view._last_releases_sig = rel_sig
        view._releases_row.controls = [
            view._build_release_item_card(title, artist, plat, img, rtype, rdate)
            for title, artist, plat, img, rtype, rdate in merged_releases
        ]
        want_vis = bool(view._releases_row.controls)
        if view._releases_sec.visible != want_vis:
            changed_visibility = True
        view._releases_sec.visible = want_vis
        if update:
            safe_update(view._releases_sec)

    if update and changed_visibility:
        safe_update(view._body)


def _build_release_item_card(
    view,
    title: str,
    artist: str,
    platform: str,
    cover_url: str,
    record_type: str,
    release_date: str,
) -> ft.Container:
    type_key = f"home.release.type.{record_type if record_type in ('album', 'ep', 'single') else 'album'}"
    type_label = t(type_key)
    date_short = release_date[:7] if len(release_date) >= 7 else release_date
    meta = " · ".join(part for part in (artist, type_label) if part)
    thumb = _thumb_content_for(cover_url, box=_RECENT_CARD_W, icon_size=28)
    if date_short:
        cover_content = ft.Stack(
            controls=[
                ft.Container(content=thumb, width=_RECENT_CARD_W, height=_RECENT_CARD_W),
                ft.Container(
                    content=ft.Text(
                        date_short,
                        size=FS_META,
                        color=TEXT_PRIMARY,
                        font_family=mono_family("regular"),
                        no_wrap=True,
                    ),
                    right=4,
                    bottom=4,
                    padding=ft.Padding.symmetric(horizontal=4, vertical=1),
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(0.8, BORDER_MUTED),
                    border_radius=RADIUS_SM,
                ),
            ],
            width=_RECENT_CARD_W,
            height=_RECENT_CARD_W,
        )
    else:
        cover_content = thumb
    cover_box = ft.Container(
        width=_RECENT_CARD_W,
        height=_RECENT_CARD_W,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(0.8, BORDER_MUTED),
        border_radius=RADIUS_SM,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=cover_content,
    )
    apply_paper_relief(
        cover_box,
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_MUTED,
        canto_color=BORDER_LIGHT,
    )
    return ft.Container(
        width=_RECENT_CARD_W,
        ink=True,
        on_click=lambda _, a=title, ar=artist, p=platform: view._open_recent_album(a, ar, p),
        content=ft.Column(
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
                    meta,
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=mono_family("regular"),
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ],
            spacing=SPACE_1,
            tight=True,
        ),
    )


def _build_rotation_card(
    view,
    tracks: list[Track],
    index: int,
    track: Track,
    *,
    cover_override: str = "",
) -> ft.Container:
    cover_box = ft.Container(
        width=_RECENT_CARD_W,
        height=_RECENT_CARD_W,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(0.8, BORDER_MUTED),
        border_radius=RADIUS_SM,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(cover_override or str(track.img_url or ""), box=_RECENT_CARD_W, icon_size=28),
    )
    apply_paper_relief(
        cover_box,
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_MUTED,
        canto_color=BORDER_LIGHT,
    )

    def _play(_e=None) -> None:
        pb = view.player_bar
        if pb is not None and hasattr(pb, "play_tracks"):
            pb.play_tracks(tracks, start_index=index)

    title = str(track.name or t("home.favorites.untitled"))
    artist = str(track.artist or t("home.favorites.unknown_artist"))
    return ft.Container(
        width=_RECENT_CARD_W,
        ink=True,
        on_click=_play,
        content=ft.Column(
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
        ),
    )
