"""ui/views/library_sections.py — Contenido de cada pestaña: Inicio, todas, catálogo y local."""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from core.library_models import LibraryLoadState
from core.models import PlaylistMeta
from services import settings_store
from ui.components.widgets import app_text, apply_paper_relief, safe_update, section_label, spawn_task
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_META,
    PAPER_LIFT_SM,
    RADIUS_SHARP,
    RADIUS_SM,
    ROW_DIVIDER_W,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.views.library_catalog_view import (
    ALBUMS_TAB_KEY,
    ARTISTS_TAB_KEY,
    CATALOG_TAB_KIND,
    GENRES_TAB_KEY,
    HOME_MENU_ITEMS_META,
    HOME_MENU_SECTION_ORDER,
    YEARS_TAB_KEY,
    build_alphabet_scrubber,
    build_catalog_header,
    compute_catalog_layout,
    default_sort_for_kind,
    hydrate_artist_photos,
    make_catalog_summary_and_loader,
    materialize_catalog_rows,
    plan_catalog_sectioned_rows,
)
from ui.views.library_cards import _fill_grid
from ui.views.library_filters import ALL_PLAYLISTS_TAB_KEY, HOME_TAB_KEY, _short_label
from ui.views.playlist_detail_view import PlaylistDetailView


def _open_favorite_tracks(view) -> None:
    """Abre vista de detalle dedicada exclusivamente a las canciones favoritas."""
    from core.library_models import PlaylistSummary
    from services import favorites_store

    raw_favs = favorites_store.list_favorite_tracks()
    summary = PlaylistSummary(
        platform=LOCAL_LIBRARY_LABEL,
        id="__favorites__",
        name=t("library.home.favorite_songs"),
        description=t("library.home.favorite_songs_desc"),
        track_count=len(raw_favs),
        cover_urls=[
            str(e.get("img_url") or "")
            for e in raw_favs[:4]
            if str(e.get("img_url") or "").strip()
        ],
    )

    def _favorite_tracks():
        from services.favorite_import import entry_to_track

        tracks = []
        for entry in raw_favs:
            track = entry_to_track(entry)
            track.id = track.id or entry.get("key") or ""
            if not track.duration and track.duration_ms:
                mins, secs = divmod(track.duration_ms // 1000, 60)
                track.duration = f"{mins}:{secs:02d}"
            tracks.append(track)
        return tracks

    async def _load_favorites():
        fresh_favs = await asyncio.to_thread(favorites_store.list_favorite_tracks)
        raw_favs[:] = fresh_favs
        tracks = await asyncio.to_thread(_favorite_tracks)
        return PlaylistMeta(name=summary.name, description=summary.description), tracks

    def _import_favorites() -> None:
        from ui.dialogs.favorite_import import show_favorite_import

        def _after_import() -> None:
            detail = getattr(view, "_detail", None)
            if detail is not None and not getattr(detail, "_unmounted", False):
                spawn_task(detail.reload())

        show_favorite_import(
            view._page_ref,
            getattr(view, "_picker", None),
            view.service,
            on_imported=_after_import,
        )

    view._detail = PlaylistDetailView(
        view._page_ref,
        summary,
        view.service,
        on_back=view._on_back_from_detail,
        app_state=view.app_state,
        library_state=view.library_state,
        loader=_load_favorites,
        on_open_downloads=view._on_open_downloads,
        on_open_gestion=view._on_open_gestion,
        on_export_list=getattr(view, "_on_export_list", None),
        player_bar=getattr(view, "player_bar", None),
        is_imported_manifest=True,
        empty_title=t("library.favorites_empty.title"),
        empty_subtitle=t("library.favorites_empty.subtitle"),
        empty_action_label=t("library.favorites_empty.action"),
        on_empty_action=_import_favorites,
    )
    view._show_playlist_detail()


def _open_all_downloaded_tracks(view) -> None:
    """Abre vista unificada con todas las canciones descargadas en disco (sin importar carpeta/playlist)."""
    import os
    from core.library_models import PlaylistSummary
    from engine.download_paths import resolve_download_dir
    from services.local_index import save_shared_index, scan_folder_async

    summary = PlaylistSummary(
        platform=LOCAL_LIBRARY_LABEL,
        id="__downloads__",
        name=t("library.home.downloads"),
        description=t("library.home.downloads_desc"),
        track_count=None,
        cover_urls=[],
    )

    async def _load_all_downloads():
        raw_candidates: list[str] = []
        try:
            dl_root = resolve_download_dir(create=False)
            if dl_root and os.path.isdir(str(dl_root)):
                raw_candidates.append(os.path.abspath(str(dl_root)))
        except Exception:
            pass
        for lf in getattr(view.library_state, "local_folders", None) or ():
            if lf and os.path.isdir(str(lf)):
                raw_candidates.append(os.path.abspath(str(lf)))
        if hasattr(view.library_state, "downloaded_playlist_summaries"):
            for s in view._local_sections[1]:
                folder = str(getattr(s, "id", "") or "").strip()
                if folder and os.path.isdir(folder):
                    raw_candidates.append(os.path.abspath(folder))
        for done_entry in getattr(view.app_state, "download_done", None) or ():
            if isinstance(done_entry, dict):
                p = str(done_entry.get("path") or "").strip()
                if p and os.path.isfile(p):
                    parent = os.path.dirname(os.path.abspath(p))
                    if os.path.isdir(parent):
                        raw_candidates.append(parent)
        # Ordenar de rutas más cortas a más largas para omitir subcarpetas ya cubiertas
        roots: list[str] = []
        for cand in sorted(set(raw_candidates), key=len):
            if not any(cand == r or cand.startswith(r + os.sep) for r in roots):
                roots.append(cand)
        all_tracks = []
        seen_paths: set[str] = set()
        for root in roots:
            try:
                found = await scan_folder_async(root, limit=5000)
            except Exception:
                found = []
            for tr in found:
                sp = str(getattr(tr, "source_path", "") or "").strip()
                key = os.path.normcase(os.path.abspath(sp)) if sp else f"{tr.artist}|{tr.name}"
                if key in seen_paths:
                    continue
                seen_paths.add(key)
                all_tracks.append(tr)
        try:
            await asyncio.to_thread(save_shared_index)
        except Exception:
            pass
        return PlaylistMeta(name=summary.name, description=summary.description), all_tracks

    view._detail = PlaylistDetailView(
        view._page_ref,
        summary,
        view.service,
        on_back=view._on_back_from_detail,
        app_state=view.app_state,
        library_state=view.library_state,
        loader=_load_all_downloads,
        on_open_downloads=view._on_open_downloads,
        on_open_gestion=view._on_open_gestion,
        on_export_list=getattr(view, "_on_export_list", None),
        player_bar=getattr(view, "player_bar", None),
        is_imported_manifest=False,
    )
    view._show_playlist_detail()


def _invalidate_local(view) -> None:
    view._local_dirty = True
    view._catalog_dirty = True
    view._catalog_error = ""
    if getattr(view, "_catalog_loading", False):
        view._catalog_reload_pending = True
    if view.visible and view._platform in CATALOG_TAB_KIND and view._detail is None:
        view._request_catalog(force=True)
        return
    if view.visible and view._platform == LOCAL_LIBRARY_LABEL and view._detail is None:
        # Conservar las tarjetas hasta que la lectura confirme cambios locales.
        view._request_local_sections()
        return
    view._refresh()


def _request_local_sections(view) -> None:
    if not view._local_dirty or view._local_loading:
        return
    view._local_loading = True
    view._local_dirty = False
    previous = view._local_sections, view._local_registered_folders

    def collect():
        lib = view.library_state
        if hasattr(lib, "local_folder_summaries"):
            sections = (lib.local_folder_summaries(), lib.downloaded_playlist_summaries(),
                        lib.imported_manifest_summaries())
        else:
            sections = (lib.local_summaries(), [], [])
        registered = set(getattr(lib, "local_folders", ()) or ())
        if (sections, registered) == previous:
            return None
        folders, downloads, manifests = sections
        kinds = {item.id: "downloaded" for item in downloads}
        kinds.update((item.id, "folder") for item in folders)
        kinds.update((item.id, "manifest") for item in manifests)
        return sections, registered, kinds

    async def load():
        try:
            result = await asyncio.to_thread(collect)
        except Exception:
            view._local_dirty = True
            return
        finally:
            view._local_loading = False
        if view._local_dirty:
            view._request_local_sections()
        elif result is not None:
            view._local_sections, view._local_registered_folders, view._local_kinds = result
            view._refresh()

    try:
        view._page_ref.run_task(load)
    except RuntimeError:
        view._local_loading = False
        view._local_dirty = True


def _all_known_summaries_by_key(view) -> dict[tuple[str, str], object]:
    by_key: dict[tuple[str, str], object] = {}
    for p in view._visible_sources():
        if p == LOCAL_LIBRARY_LABEL:
            items = [s for section in view._local_sections for s in section]
        else:
            get_pl = getattr(view.library_state, "get_playlists", None)
            if callable(get_pl):
                items = list(get_pl(p) or [])
            elif hasattr(view.library_state, "get_snapshot"):
                snap = view.library_state.get_snapshot(p)
                items = list(getattr(snap, "items", None) or [])
            else:
                items = []
        for s in items:
            by_key[(s.platform, s.id)] = s
    return by_key


def _refresh_home(view) -> None:
    """Vista Inicio de Biblioteca: Fijados + Accesos rápidos + Recientes globales (Bloque E)."""
    from core.library_models import PlaylistSummary
    from services import favorites_store

    view._rebuild_platform_selector()
    view._lib_bar.visible = False
    view._local_legend.visible = False
    view._loading_bar.value = 0
    view._loading_bar.visible = False
    view._empty.visible = False
    view._filter_empty.visible = False
    view._grid.visible = True

    all_by_key = view._all_known_summaries_by_key()
    fav_keys = favorites_store.favorite_playlist_keys()
    fav_tracks_count = favorites_store.favorite_track_count()
    sources = view._visible_sources()
    total_playlists = sum(view._platform_count(p) for p in sources if p != LOCAL_LIBRARY_LABEL)
    local_count = view._platform_count(LOCAL_LIBRARY_LABEL)

    sections: list[ft.Control] = []

    # 1. Fijados (grilla 3 columnas, máx. 6)
    pinned_raw = settings_store.get_pinned_library_items()
    pinned_summaries: list[PlaylistSummary] = []
    for entry in pinned_raw:
        key = (entry["platform"], entry["id"])
        found = all_by_key.get(key)
        if found is not None:
            pinned_summaries.append(found)
        else:
            pinned_summaries.append(
                PlaylistSummary(
                    platform=entry["platform"],
                    id=entry["id"],
                    name=entry["name"] or entry["id"],
                    cover_urls=[entry["cover_url"]] if entry.get("cover_url") else [],
                    track_count=None,
                )
            )
    if pinned_summaries:
        pinned_items = pinned_summaries[:6]
    else:
        pinned_items = []

    # 2. Accesos rápidos (estilo filas limpias con separadores, sin mezclar canciones y playlists)
    def _access_row(glyph: str, label: str, count: int | None, on_click, *, divider: bool = True) -> ft.Container:
        row_ctrls: list[ft.Control] = [
            app_icon(glyph, size=18, color=ACCENT),
            app_text(label, size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE, expand=True),
        ]
        if count is not None and count > 0:
            row_ctrls.append(
                app_text(str(count), size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
            )
        row_ctrls.append(app_icon(PIcons.CARET_RIGHT, size=15, color=TEXT_MUTED))
        return ft.Container(
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2 + 3),
            border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_MUTED)) if divider else None,
            ink=True,
            on_click=lambda _e: on_click(),
            content=ft.Row(
                controls=row_ctrls,
                spacing=SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

    cat = view._catalog
    menu_cfg = settings_store.get_library_home_menu()
    item_handlers: dict[str, tuple[int | None, Any]] = {
        "playlists": (
            total_playlists if total_playlists > 0 else local_count,
            lambda: view._on_platform_select(ALL_PLAYLISTS_TAB_KEY),
        ),
        "artists": (
            len(cat.artists) if cat is not None else None,
            lambda: view._on_platform_select(ARTISTS_TAB_KEY),
        ),
        "albums": (
            len(cat.albums) if cat is not None else None,
            lambda: view._on_platform_select(ALBUMS_TAB_KEY),
        ),
        "genres": (
            len(cat.genres) if cat is not None else None,
            lambda: view._on_platform_select(GENRES_TAB_KEY),
        ),
        "years": (
            len(cat.years) if cat is not None else None,
            lambda: view._on_platform_select(YEARS_TAB_KEY),
        ),
        "favorite_songs": (fav_tracks_count, view._open_favorite_tracks),
        "downloads": (None, view._open_all_downloaded_tracks),
        "local": (local_count, lambda: view._on_platform_select(LOCAL_LIBRARY_LABEL)),
    }

    for sec_key, sec_i18n in HOME_MENU_SECTION_ORDER:
        sec_visible = [
            it["id"] for it in menu_cfg
            if it.get("visible", True)
            and HOME_MENU_ITEMS_META.get(it["id"], ("", "", "catalog"))[2] == sec_key
            and it["id"] in item_handlers
        ]
        if not sec_visible:
            continue
        rows_ctrl: list[ft.Control] = []
        for idx_r, item_id in enumerate(sec_visible):
            glyph, lbl_i18n, _ = HOME_MENU_ITEMS_META[item_id]
            count_val, handler = item_handlers[item_id]
            rows_ctrl.append(
                _access_row(
                    glyph,
                    t(lbl_i18n),
                    count_val,
                    handler,
                    divider=idx_r < len(sec_visible) - 1,
                )
            )
        sections.append(section_label(t(sec_i18n)))
        sections.append(
            apply_paper_relief(
                ft.Container(
                    bgcolor=BG_SURFACE,
                    border_radius=RADIUS_SM,
                    clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                    content=ft.Column(controls=rows_ctrl, spacing=SPACE_0, tight=True),
                ),
                layers=1,
                lift=PAPER_LIFT_SM,
                border_color=BORDER_MUTED,
                canto_color=BORDER_LIGHT,
            )
        )

    # 3. Recientes globales (últimas playlists abiertas o sincronizadas en todas las plataformas)
    recent_items: list[PlaylistSummary] = []
    seen_rec: set[tuple[str, str]] = set()
    for entry in settings_store.get_recent_playlists():
        k = (str(entry.get("platform") or ""), str(entry.get("id") or ""))
        s = all_by_key.get(k)
        if s is not None and k not in seen_rec:
            seen_rec.add(k)
            recent_items.append(s)
        if len(recent_items) >= 6:
            break
    if len(recent_items) < 6:
        fallback_all = sorted(
            all_by_key.values(),
            key=lambda s: str(getattr(s, "synced_at", "") or ""),
            reverse=True,
        )
        for s in fallback_all:
            k = (s.platform, s.id)
            if k not in seen_rec:
                seen_rec.add(k)
                recent_items.append(s)
            if len(recent_items) >= 6:
                break
    recent_radios = settings_store.get_recent_radios()
    home_sig = (
        tuple(
            (
                s.platform,
                s.id,
                s.name,
                tuple(s.cover_urls or ()),
                s.track_count,
                settings_store.get_playlist_custom_cover(s.platform, s.id),
                favorites_store.playlist_favorite_key(s.platform, s.id) in fav_keys,
                settings_store.is_library_item_pinned(s.platform, s.id),
            )
            for s in pinned_items
        ),
        total_playlists if total_playlists > 0 else local_count,
        fav_tracks_count,
        local_count,
        tuple((it["id"], bool(it.get("visible", True))) for it in menu_cfg),
        (
            (len(cat.artists), len(cat.albums), len(cat.genres), len(cat.years))
            if cat is not None
            else None
        ),
        tuple(
            (
                s.platform,
                s.id,
                s.name,
                tuple(s.cover_urls or ()),
                s.track_count,
                settings_store.get_playlist_custom_cover(s.platform, s.id),
                favorites_store.playlist_favorite_key(s.platform, s.id) in fav_keys,
                settings_store.is_library_item_pinned(s.platform, s.id),
            )
            for s in recent_items
        ),
        tuple((r["name"], r["artist"]) for r in recent_radios),
        view._card_width(),
    )
    if home_sig == view._last_home_sig and view._grid.controls:
        return
    view._last_home_sig = home_sig

    if pinned_items:
        sections.insert(0, ft.Row(
            controls=[
                view._wrap_card(
                    summ,
                    LibraryLoadState.READY,
                    subtitle_line2="",
                    fav_keys=fav_keys,
                    cache_scope="home_pinned",
                )
                for summ in pinned_items
            ],
            wrap=True,
            spacing=SPACE_3,
            run_spacing=SPACE_3,
        ))
        sections.insert(0, section_label(t("library.home.pinned")))

    if recent_items:
        sections.append(section_label(t("library.section.recents")))
        sections.append(
            ft.Row(
                controls=[
                    view._wrap_card(
                        summ,
                        LibraryLoadState.READY,
                        subtitle_line2="",
                        fav_keys=fav_keys,
                        cache_scope="home_recent",
                    )
                    for summ in recent_items
                ],
                wrap=True,
                spacing=SPACE_3,
                run_spacing=SPACE_3,
            )
        )

    if recent_radios:
        from core.models import Track

        def _launch_radio(entry: dict) -> None:
            pb = getattr(view, "player_bar", None)
            if pb is None or not hasattr(pb, "start_radio"):
                return
            tr = Track(
                name=entry["name"],
                artist=entry["artist"],
                album="",
                duration="",
                img_url=entry.get("img_url") or "",
                platform=entry.get("platform") or "local",
                id=entry.get("id") or "",
                source_path=entry.get("source_path") or "",
                source_url=entry.get("source_url") or "",
            )
            pb.start_radio(tr)

        def _remove_radio(entry: dict) -> None:
            if settings_store.remove_recent_radio(entry["name"], entry["artist"]):
                view._last_home_sig = None
                _refresh_home(view)
                safe_update(view._grid)

        radio_chips: list[ft.Control] = []
        for entry in recent_radios:
            label = entry["name"] if not entry["artist"] else f"{entry['name']} · {entry['artist']}"
            radio_chips.append(
                ft.Container(
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(1, BORDER_CONTROL),
                    border_radius=RADIUS_SHARP,
                    padding=ft.Padding.only(left=SPACE_3, right=SPACE_1, top=SPACE_1, bottom=SPACE_1),
                    content=ft.Row(
                        controls=[
                            ft.Container(
                                ink=True,
                                on_click=lambda _e, en=entry: _launch_radio(en),
                                content=ft.Row(
                                    controls=[
                                        app_icon(PIcons.BROADCAST, size=14, color=ACCENT),
                                        ft.Container(
                                            max_width=240,
                                            content=app_text(
                                                label,
                                                size=12,
                                                color=TEXT_PRIMARY,
                                                font_family=FONT_TEXT,
                                                max_lines=1,
                                                overflow=ft.TextOverflow.ELLIPSIS,
                                            ),
                                        ),
                                    ],
                                    spacing=SPACE_2,
                                    tight=True,
                                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                                ),
                            ),
                            app_icon_button(
                                PIcons.X,
                                icon_color=TEXT_MUTED,
                                size=13,
                                width=26,
                                height=26,
                                tooltip=t("player.radio.recent_remove"),
                                on_click=lambda _e, en=entry: _remove_radio(en),
                            ),
                        ],
                        spacing=SPACE_1,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        sections.append(section_label(t("player.radio.recent_section")))
        sections.append(ft.Row(controls=radio_chips, wrap=True, spacing=SPACE_2, run_spacing=SPACE_2))

    view._grid.controls = sections


def _refresh_all_playlists(view) -> None:
    """Subvista unificada de Playlists: combina las 3 plataformas (y manifiestos locales)."""
    from services import favorites_store

    view._rebuild_platform_selector()
    view._lib_bar.visible = True
    if getattr(view, "_sort_btn", None) is not None:
        view._sort_btn.visible = True
    view._add_folder_btn.visible = False
    view._import_manifest_btn.visible = False
    view._local_seg.visible = False
    view._local_legend.visible = False
    view._loading_bar.value = 0
    view._loading_bar.visible = False
    if "today" in view._filter_chip_btns:
        view._filter_chip_btns["today"].visible = True

    all_items = []
    seen_keys: set[tuple[str, str]] = set()
    for plat in view._visible_sources():
        if plat == LOCAL_LIBRARY_LABEL:
            extra = view._local_sections[1] + view._local_sections[2]
        else:
            get_pl = getattr(view.library_state, "get_playlists", None)
            if callable(get_pl):
                extra = list(get_pl(plat) or [])
            elif hasattr(view.library_state, "get_snapshot"):
                snap = view.library_state.get_snapshot(plat)
                extra = list(getattr(snap, "items", None) or [])
            else:
                extra = []
        for s in extra:
            k = (s.platform, s.id)
            if k not in seen_keys:
                seen_keys.add(k)
                all_items.append(s)

    filtered = view._filter_and_sort_items(all_items, is_local=False)
    view._result_count_text.value = tn("library.results.one", "library.results.other", len(filtered))
    fav_keys = favorites_store.favorite_playlist_keys()
    can_save = hasattr(view.library_state, "import_summary_as_manifest")

    back_header = ft.Row(
        controls=[
            app_icon_button(
                PIcons.ARROW_LEFT,
                size=18,
                icon_color=TEXT_PRIMARY,
                tooltip=t("library.home.tab"),
                on_click=lambda _e: view._on_platform_select(HOME_TAB_KEY),
                width=34,
                height=34,
            ),
            app_text(
                t("library.home.playlists"),
                size=16,
                color=TEXT_PRIMARY,
                font_family=FONT_HEADLINE_BOLD,
                expand=True,
            ),
            app_text(
                str(len(filtered)),
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("regular"),
            ),
        ],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    _fill_grid(
        view,
        view._grid_row,
        filtered,
        lambda summ: view._wrap_card(
            summ,
            LibraryLoadState.READY,
            subtitle_line2=_short_label(summ.platform),
            on_save_manifest=(
                (lambda _e, s=summ: view._save_remote_as_manifest(s))
                if (can_save and summ.platform != LOCAL_LIBRARY_LABEL)
                else None
            ),
            fav_keys=fav_keys,
            cache_scope="all_playlists",
        ),
        (ALL_PLAYLISTS_TAB_KEY, view._search_query, tuple(sorted(view._active_filters)), view._sort_mode),
    )
    view._grid.controls = [back_header, view._grid_row]
    has_any = bool(all_items)
    show_empty = not has_any
    show_filter_empty = has_any and not filtered
    view._empty_title.value = t("library.empty.title")
    view._empty_sub.value = t("library.empty.subtitle")
    view._grid.visible = not show_empty and not show_filter_empty
    view._empty.visible = show_empty
    view._filter_empty.visible = show_filter_empty


def _request_catalog(view, *, force: bool = False) -> None:
    if view._catalog_loading:
        if force or view._catalog_dirty:
            view._catalog_reload_pending = True
        return
    if not force and getattr(view, "_catalog_error", "") and view._catalog is None:
        return
    if not force and not view._catalog_dirty and view._catalog is not None:
        return
    view._catalog_loading = True
    view._catalog_dirty = False
    view._catalog_reload_pending = False
    view._catalog_error = ""

    async def _load() -> None:
        from core.library_catalog import load_library_catalog

        err = ""
        try:
            catalog = await asyncio.to_thread(load_library_catalog)
        except Exception as exc:  # noqa: BLE001
            catalog = None
            err = str(exc) or exc.__class__.__name__
        finally:
            view._catalog_loading = False
        if catalog is not None:
            view._catalog = catalog
            view._catalog_error = ""
            card_cache = getattr(view, "_catalog_card_cache", None)
            if isinstance(card_cache, dict):
                card_cache.clear()
        else:
            view._catalog_error = err
        if getattr(view, "_catalog_reload_pending", False) or view._catalog_dirty:
            view._catalog_reload_pending = False
            view._catalog_dirty = True
            view._request_catalog(force=True)
            return
        if view.visible and view._detail is None and (
            view._platform in CATALOG_TAB_KIND or view._platform == HOME_TAB_KEY
        ):
            view._refresh()

    spawn_task(_load())


def _set_catalog_sort(view, tab_key: str, mode: str) -> None:
    view._catalog_sort[tab_key] = mode
    if view._platform == tab_key:
        view._refresh()


def _open_catalog_group(view, group) -> None:
    summary, loader = make_catalog_summary_and_loader(group)
    view._detail = PlaylistDetailView(
        view._page_ref,
        summary,
        view.service,
        on_back=view._on_back_from_detail,
        app_state=view.app_state,
        library_state=view.library_state,
        loader=loader,
        on_open_downloads=view._on_open_downloads,
        on_open_gestion=view._on_open_gestion,
        on_export_list=getattr(view, "_on_export_list", None),
        player_bar=getattr(view, "player_bar", None),
        is_imported_manifest=True,
    )
    view._show_playlist_detail()


def _catalog_group_actions(view, group):
    """Acciones de menú contextual (⋮ y clic derecho) para tarjetas de catálogo."""
    from ui.components.context_menu import ContextMenuAction
    from ui.components.widgets import notify

    tracks = list(group.tracks)
    actions: list[ContextMenuAction] = [
        ContextMenuAction(
            t("library.catalog.action_open"),
            icon=PIcons.FOLDER_OPEN,
            on_click=lambda g=group: view._open_catalog_group(g),
        ),
    ]
    pb = getattr(view, "player_bar", None)
    if pb is not None and tracks:
        if hasattr(pb, "play_tracks"):
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_play"),
                    icon=PIcons.PLAY,
                    on_click=lambda trs=tracks: pb.play_tracks(trs, start_index=0, include_remote=True),
                )
            )
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_shuffle"),
                    icon=PIcons.SHUFFLE,
                    on_click=lambda trs=tracks: pb.play_tracks(trs, include_remote=True, shuffle=True),
                )
            )
        if hasattr(pb, "enqueue_track"):
            def _enqueue(trs=tracks) -> None:
                added = sum(1 for tr in trs if pb.enqueue_track(tr))
                if added:
                    notify(view._page_ref, tn("playlist_detail.notify.enqueued_one", "playlist_detail.notify.enqueued_other", added))
            actions.append(
                ContextMenuAction(
                    t("components.playlist_card.action_add_queue"),
                    icon=PIcons.QUEUE,
                    on_click=_enqueue,
                )
            )
    on_gestion = getattr(view, "_on_open_gestion", None)
    if callable(on_gestion) and tracks:
        def _send_gestion(lbl=group.label, trs=tracks) -> None:
            try:
                on_gestion(lbl, list(trs), platform="")
            except TypeError:
                on_gestion(lbl, list(trs))
        actions.append(
            ContextMenuAction(
                t("search.detail.load_in_gestion"),
                icon=PIcons.ARROWS_LEFT_RIGHT,
                on_click=_send_gestion,
                divider_before=True,
            )
        )
    on_export = getattr(view, "_on_export_list", None)
    if callable(on_export) and tracks:
        actions.append(
            ContextMenuAction(
                t("playlist_detail.btn.export_list"),
                icon=PIcons.EXPORT,
                on_click=lambda lbl=group.label, trs=tracks: on_export(lbl, list(trs)),
            )
        )
    return actions


def _refresh_catalog(view, tab_key: str) -> None:
    """Vista agrupada de Biblioteca (Artistas, Álbumes, Géneros o Años) con orden alfabético."""
    from core.library_catalog import filter_catalog_groups
    from ui.components.widgets import empty_state

    view._rebuild_platform_selector()
    view._lib_bar.visible = True
    if getattr(view, "_sort_btn", None) is not None:
        view._sort_btn.visible = False
    view._add_folder_btn.visible = False
    view._import_manifest_btn.visible = False
    view._local_seg.visible = False
    view._local_legend.visible = False
    for btn in view._filter_chip_btns.values():
        btn.visible = False

    kind = CATALOG_TAB_KIND[tab_key]
    sort_mode = view._catalog_sort.get(tab_key) or default_sort_for_kind(kind)

    catalog_err = str(getattr(view, "_catalog_error", "") or "")
    if catalog_err and view._catalog is None:
        view._loading_bar.value = 0
        view._loading_bar.visible = False
        view._status_text.value = catalog_err[:120]
        if getattr(view, "_status_row", None) is not None:
            view._status_row.visible = True

        def _retry_catalog(_e=None) -> None:
            view._catalog_error = ""
            view._catalog_dirty = True
            view._request_catalog(force=True)
            view._refresh()

        view._catalog_list.controls = [
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=16, vertical=24),
                content=empty_state(
                    PIcons.WARNING_CIRCLE,
                    t("library.catalog.error_title"),
                    catalog_err[:200],
                    action_label=t("playlist_detail.btn.retry"),
                    on_action=_retry_catalog,
                ),
            )
        ]
        view._catalog_stack.controls = [view._catalog_list]
        view._catalog_pane.controls = [
            build_catalog_header(
                tab_key,
                0,
                sort_mode=sort_mode,
                on_back=lambda: view._on_platform_select(HOME_TAB_KEY),
                on_sort_change=lambda m, k=tab_key: view._set_catalog_sort(k, m),
            ),
            view._catalog_stack,
        ]
        view._grid.visible = False
        view._catalog_pane.visible = True
        view._empty.visible = False
        view._filter_empty.visible = False
        return

    if view._catalog is None or view._catalog_dirty:
        view._loading_bar.value = None
        view._loading_bar.visible = True
        view._status_text.value = t("library.catalog.loading")
        if getattr(view, "_status_row", None) is not None:
            view._status_row.visible = True
        view._request_catalog()
        if view._catalog is None:
            view._catalog_list.controls = []
            view._catalog_stack.controls = [view._catalog_list]
            view._catalog_pane.controls = [
                build_catalog_header(
                    tab_key,
                    0,
                    sort_mode=sort_mode,
                    on_back=lambda: view._on_platform_select(HOME_TAB_KEY),
                    on_sort_change=lambda m, k=tab_key: view._set_catalog_sort(k, m),
                ),
                view._catalog_stack,
            ]
            view._grid.visible = False
            view._catalog_pane.visible = True
            view._empty.visible = False
            view._filter_empty.visible = False
            return
    else:
        view._loading_bar.value = 0
        view._loading_bar.visible = False
        view._status_text.value = ""
        if getattr(view, "_status_row", None) is not None:
            view._status_row.visible = False

    from ui.mobile import is_compact

    all_groups = view._catalog.for_kind(kind)
    filtered = filter_catalog_groups(all_groups, view._search_query, sort_mode=sort_mode)
    view._result_count_text.value = tn("library.results.one", "library.results.other", len(filtered))

    header = build_catalog_header(
        tab_key,
        len(filtered),
        sort_mode=sort_mode,
        on_back=lambda: view._on_platform_select(HOME_TAB_KEY),
        on_sort_change=lambda m, k=tab_key: view._set_catalog_sort(k, m),
    )

    view._catalog_gen += 1
    gen = view._catalog_gen
    prev_batch = getattr(view, "_catalog_batch_task", None)
    if prev_batch is not None and not prev_batch.done():
        try:
            prev_batch.cancel()
        except Exception:
            pass
    view._catalog_batch_task = None
    card_cache = getattr(view, "_catalog_card_cache", None)
    if card_cache is None:
        card_cache = {}
        view._catalog_card_cache = card_cache
    pending_artists: list[tuple[str, ft.Container]] = []
    cols, art_box = compute_catalog_layout(view._page_ref)
    use_letter_headers = kind in ("artists", "albums", "genres") and sort_mode in ("alpha_asc", "alpha_desc")
    row_specs, letters, section_offsets = plan_catalog_sectioned_rows(
        filtered,
        cols=cols,
        art_box=art_box,
        use_letter_headers=use_letter_headers,
    )
    from ui.components.surfaces import reserve_overlay

    show_scrubber = use_letter_headers and len(letters) >= 2
    compact = is_compact(view._page_ref)
    reserve_overlay(
        view._catalog_list,
        view._page_ref,
        base=ft.Padding.only(right=(34 if compact else 30) if show_scrubber else 0),
    )
    _CATALOG_INITIAL_ROWS = 8
    _CATALOG_CHUNK_ROWS = 8
    _is_stale = lambda g=gen, k=tab_key: (
        view._catalog_gen != g or view._platform != k or view._detail is not None
    )
    _group_actions = lambda g: _catalog_group_actions(view, g)
    if len(row_specs) > _CATALOG_INITIAL_ROWS:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            view._catalog_list.controls = materialize_catalog_rows(
                row_specs,
                cols=cols,
                art_box=art_box,
                on_open=view._open_catalog_group,
                on_context_actions=_group_actions,
                pending_artist_slots=pending_artists if kind == "artists" else None,
                card_cache=card_cache,
            )
        else:
            view._catalog_list.controls = materialize_catalog_rows(
                row_specs[:_CATALOG_INITIAL_ROWS],
                cols=cols,
                art_box=art_box,
                on_open=view._open_catalog_group,
                on_context_actions=_group_actions,
                pending_artist_slots=pending_artists if kind == "artists" else None,
                card_cache=card_cache,
            )
            remaining_specs = row_specs[_CATALOG_INITIAL_ROWS:]

            async def _append_catalog_rows(
                rem=remaining_specs,
                cur_gen=gen,
                cur_tab=tab_key,
                cur_kind=kind,
                cur_cols=cols,
                cur_art=art_box,
            ) -> None:
                try:
                    for offset in range(0, len(rem), _CATALOG_CHUNK_ROWS):
                        await asyncio.sleep(0.016)
                        if (
                            view._catalog_gen != cur_gen
                            or view._platform != cur_tab
                            or view._detail is not None
                        ):
                            return
                        chunk_pending: list[tuple[str, ft.Container]] = []
                        chunk_ctrls = materialize_catalog_rows(
                            rem[offset : offset + _CATALOG_CHUNK_ROWS],
                            cols=cur_cols,
                            art_box=cur_art,
                            on_open=view._open_catalog_group,
                            on_context_actions=_group_actions,
                            pending_artist_slots=chunk_pending if cur_kind == "artists" else None,
                            card_cache=card_cache,
                        )
                        view._catalog_list.controls.extend(chunk_ctrls)
                        safe_update(view._catalog_list)
                        if chunk_pending:
                            spawn_task(
                                hydrate_artist_photos(chunk_pending, is_stale=_is_stale)
                            )
                except asyncio.CancelledError:
                    return
                finally:
                    if getattr(view, "_catalog_batch_task", None) is asyncio.current_task():
                        view._catalog_batch_task = None

            view._catalog_batch_task = loop.create_task(_append_catalog_rows())
    else:
        view._catalog_list.controls = materialize_catalog_rows(
            row_specs,
            cols=cols,
            art_box=art_box,
            on_open=view._open_catalog_group,
            on_context_actions=_group_actions,
            pending_artist_slots=pending_artists if kind == "artists" else None,
            card_cache=card_cache,
        )

    stack_controls: list[ft.Control] = [view._catalog_list]
    if show_scrubber:
        strip, bubble = build_alphabet_scrubber(
            view._page_ref,
            view._catalog_list,
            letters,
            section_offsets,
            haptic_enabled=compact,
        )
        stack_controls.extend([strip, bubble])
    view._catalog_stack.controls = stack_controls
    view._catalog_pane.controls = [header, view._catalog_stack]

    has_any = bool(all_groups)
    show_empty = not has_any
    show_filter_empty = has_any and not filtered
    view._empty_title.value = t("library.catalog.empty_title")
    view._empty_sub.value = t("library.catalog.empty_subtitle")
    view._grid.visible = False
    view._catalog_pane.visible = not show_empty and not show_filter_empty
    view._empty.visible = show_empty
    view._filter_empty.visible = show_filter_empty

    if pending_artists:
        spawn_task(
            hydrate_artist_photos(
                pending_artists,
                is_stale=lambda g=gen, k=tab_key: (
                    view._catalog_gen != g or view._platform != k or view._detail is not None
                ),
            )
        )


def _refresh_local(view) -> None:
    """Fuente Local: separa Carpetas (3.3) y Playlists locales (descargadas + importadas)."""
    view._rebuild_platform_selector()
    if getattr(view, "_sort_btn", None) is not None:
        view._sort_btn.visible = True
    folders, downloaded, imported = view._local_sections

    view._add_folder_btn.visible = True
    view._import_manifest_btn.visible = True
    view._local_seg.visible = True
    view._local_legend.visible = view._local_tab == "playlists"
    for k_chip, btn in view._filter_chip_btns.items():
        btn.visible = k_chip != "today"
    view._loading_bar.value = 0
    view._loading_bar.visible = False

    for k, btn in view._local_tab_btns.items():
        active = k == view._local_tab
        btn.bgcolor = ACCENT_HALO if active else BG_SURFACE
        btn.border = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)

    status_parts: list[str] = []
    if imported:
        status_parts.append(
            tn("library.local_status.imported_one", "library.local_status.imported_other", len(imported))
        )
    if downloaded:
        status_parts.append(
            tn("library.local_status.downloaded_one", "library.local_status.downloaded_other", len(downloaded))
        )
    if folders:
        status_parts.append(
            tn("library.local_status.folders_one", "library.local_status.folders_other", len(folders))
        )
    view._status_text.value = " · ".join(status_parts) if status_parts else t("library.local_status.empty")
    if getattr(view, "_status_row", None) is not None:
        view._status_row.visible = bool(str(view._status_text.value or "").strip())

    view._empty_title.value = t("library.local_empty.title")
    view._empty_sub.value = t("library.local_empty.subtitle")

    f_imp = view._filter_and_sort_items(imported, is_local=True)
    f_dl = view._filter_and_sort_items(downloaded, is_local=True)
    f_folders = view._filter_and_sort_items(folders, is_local=True)

    from services import favorites_store

    fav_keys = favorites_store.favorite_playlist_keys()

    def _imported_card(summ):
        return view._wrap_card(
            summ,
            LibraryLoadState.READY,
            subtitle_line2=t("library.local_card.imported"),
            on_remove_manifest=lambda _e, s=summ: view._remove_manifest(s),
            fav_keys=fav_keys,
        )

    def _downloaded_card(summ):
        return view._wrap_card(
            summ,
            LibraryLoadState.READY,
            subtitle_line2=t("library.local_card.downloaded"),
            on_remove_manifest=(
                (lambda _e, s=summ: view._confirm_delete_playlist(s))
                if hasattr(view.library_state, "remove_downloaded_playlist")
                else None
            ),
            fav_keys=fav_keys,
        )

    local_cards = [(_imported_card, s) for s in f_imp] + [(_downloaded_card, s) for s in f_dl]
    _fill_grid(
        view,
        view._playlists_row,
        local_cards,
        lambda entry: entry[0](entry[1]),
        (LOCAL_LIBRARY_LABEL, view._search_query, tuple(sorted(view._active_filters)), view._sort_mode),
    )
    view._grid_row.controls = [
        view._wrap_card(
            summ,
            LibraryLoadState.READY,
            subtitle_line2=t("library.local_card.folder"),
            fav_keys=fav_keys,
        )
        for summ in f_folders
    ]

    if view._local_tab == "playlists":
        total_src = len(imported) + len(downloaded)
        total_shown = len(f_imp) + len(f_dl)
        view._grid.controls = (
            [section_label(t("library.section.local_playlists")), view._playlists_row]
            if local_cards
            else [view._playlists_row]
        )
    else:
        total_src = len(folders)
        total_shown = len(f_folders)
        view._grid.controls = (
            [section_label(t("library.section.local_folders")), view._grid_row]
            if f_folders
            else [view._grid_row]
        )
    view._result_count_text.value = tn(
        "library.results.one", "library.results.other", total_shown
    )

    has_any_overall = bool(folders or downloaded or imported)
    show_empty = not has_any_overall or (total_src == 0)
    show_filter_empty = total_src > 0 and total_shown == 0
    view._grid.visible = not show_empty and not show_filter_empty
    view._empty.visible = show_empty
    view._filter_empty.visible = show_filter_empty
