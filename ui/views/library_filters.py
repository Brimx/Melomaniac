"""ui/views/library_filters.py — Fuentes, filtros y orden de la Biblioteca."""

from __future__ import annotations

from datetime import date

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL, PLATFORM_ORDER
from core.i18n import t
from services import settings_store
from ui.components.context_menu import ContextMenuAction, show_context_menu
from ui.components.widgets import app_text, spawn_task
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_SURFACE,
    BORDER_CONTROL,
    FS_META,
    RADIUS_SHARP,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)
from ui.views.library_catalog_view import CATALOG_TAB_KIND

HOME_TAB_KEY = "__home__"
ALL_PLAYLISTS_TAB_KEY = "__all_playlists__"
PLATFORM_ICONS = {
    HOME_TAB_KEY: PIcons.HOUSE,
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
    LOCAL_LIBRARY_LABEL: PIcons.FOLDER,
}
# Etiquetas cortas para el control segmentado (una sola fila).
_SHORT_LABELS = {
    HOME_TAB_KEY: "library.home.tab",
    "YouTube Music": "YouTube",
    "Apple Music": "Apple",
    "Spotify": "Spotify",
    LOCAL_LIBRARY_LABEL: "library.source.local",
}


def _short_label(plat: str) -> str:
    if plat == HOME_TAB_KEY:
        return t("library.home.tab")
    if plat == LOCAL_LIBRARY_LABEL:
        return t("library.source.local")
    return _SHORT_LABELS.get(plat, plat)

_FILTER_DEFS = (
    ("fav", "library.filter.fav"),
    ("any", "library.filter.with_tracks"),
    ("big", "library.filter.over_100"),
    ("today", "library.filter.synced_today"),
)
_SORT_KEYS = ("recent", "az", "za")


def _sort_label(mode: int) -> str:
    key = _SORT_KEYS[mode] if 0 <= mode < len(_SORT_KEYS) else "recent"
    return t(f"library.sort.{key}")


def _sort_mode_from_settings() -> int:
    getter = getattr(settings_store, "get_library_sort_order", None)
    key = getter() if callable(getter) else "recent"
    return _SORT_KEYS.index(key) if key in _SORT_KEYS else 0


def _platform_count(view, plat: str) -> int:
    if plat == HOME_TAB_KEY:
        return 0
    if plat == LOCAL_LIBRARY_LABEL:
        return sum(len(items) for items in view._local_sections)
    snap = view.library_state.get_snapshot(plat)
    return len(snap.items) if snap and snap.items else 0


def _filter_menu_label(view) -> str:
    """Etiqueta compacta del botón de filtros y orden (B1)."""
    base = _sort_label(view._sort_mode)
    n_flt = len(view._active_filters)
    return f"{base} · {n_flt}" if n_flt else base


def _sync_filter_btn_label(view) -> None:
    from ui.components.widgets import set_button_text

    set_button_text(view._sort_btn, view._filter_menu_label())


def _set_sort_mode(view, mode: int) -> None:
    view._sort_mode = int(mode) % 3
    try:
        settings_store.set_library_sort_order(_SORT_KEYS[view._sort_mode])
    except Exception:
        pass
    view._sync_filter_btn_label()
    view._refresh()


def _open_filter_menu(view, e=None) -> None:
    """Abre menú unificado de filtros, orden y sincronización manual discreta (B1)."""
    from ui.components.context_menu import ContextMenuAction
    from ui.views.library_catalog_view import default_sort_for_kind, sort_options_for_kind

    gx = gy = None
    if e is not None:
        pos = getattr(e, "global_position", None)
        if pos is not None:
            gx, gy = getattr(pos, "x", None), getattr(pos, "y", None)

    if view._platform in CATALOG_TAB_KIND:
        tab_key = view._platform
        kind = CATALOG_TAB_KIND[tab_key]
        current_sort = getattr(view, "_catalog_sort", {}).get(tab_key) or default_sort_for_kind(kind)
        cat_actions = [
            ContextMenuAction(
                t(lbl_key),
                icon=PIcons.CHECK_CIRCLE if mode_key == current_sort else PIcons.SLIDERS_HORIZONTAL,
                on_click=lambda m=mode_key, k=tab_key: view._set_catalog_sort(k, m),
            )
            for mode_key, lbl_key in sort_options_for_kind(kind)
        ]
        show_context_menu(view._page_ref, cat_actions, x=gx, y=gy)
        return

    is_local = view._platform == LOCAL_LIBRARY_LABEL
    actions: list[ContextMenuAction] = []
    for fkey, flbl_key in _FILTER_DEFS:
        if is_local and fkey == "today":
            continue
        active = fkey in view._active_filters
        actions.append(
            ContextMenuAction(
                t(flbl_key),
                icon=PIcons.CHECK_CIRCLE if active else PIcons.CIRCLE,
                on_click=lambda k=fkey: (view._toggle_filter(k), view._sync_filter_btn_label()),
            )
        )
    if view._active_filters:
        actions.append(
            ContextMenuAction(
                t("library.filter_empty.action"),
                icon=PIcons.X,
                on_click=lambda: (view._clear_filters(), view._sync_filter_btn_label()),
            )
        )
    for idx in range(3):
        active = view._sort_mode == idx
        actions.append(
            ContextMenuAction(
                _sort_label(idx),
                icon=PIcons.CHECK_CIRCLE if active else PIcons.SLIDERS_HORIZONTAL,
                divider_before=(idx == 0),
                on_click=lambda m=idx: view._set_sort_mode(m),
            )
        )
    if not is_local:
        actions.append(
            ContextMenuAction(
                t("library.btn.refresh"),
                icon=PIcons.ARROWS_CLOCKWISE,
                divider_before=True,
                on_click=lambda: view._on_refresh(),
            )
        )
    show_context_menu(view._page_ref, actions, x=gx, y=gy)


def _rebuild_platform_selector(view) -> None:
    """Pestañas subrayadas: Inicio + plataformas alfabéticas + Local + botón crear (E)."""
    from ui.mobile import is_compact

    compact = is_compact(view._page_ref)
    sources = view._visible_sources()
    all_tabs = [HOME_TAB_KEY, *sources]
    view._visible_sources_cache = tuple(sources)
    is_home_sub = view._platform == ALL_PLAYLISTS_TAB_KEY or view._platform in CATALOG_TAB_KIND
    if not view._platform or (view._platform not in all_tabs and not is_home_sub):
        view._platform = HOME_TAB_KEY
    active_key = HOME_TAB_KEY if is_home_sub else view._platform
    controls: list[ft.Control] = []
    for plat in all_tabs:
        active = plat == active_key
        glyph = PLATFORM_ICONS.get(plat, PIcons.FOLDER)
        count = view._platform_count(plat)
        row_items: list[ft.Control] = [
            app_icon(glyph, size=16, color=ACCENT if active else TEXT_MUTED),
        ]
        if not compact:
            row_items.append(
                ft.Text(
                    _short_label(plat),
                    size=12,
                    color=TEXT_PRIMARY if active else TEXT_MUTED,
                    font_family=FONT_HEADLINE if active else FONT_TEXT,
                )
            )
        if count > 0:
            row_items.append(
                ft.Text(
                    str(count),
                    size=FS_META,
                    color=TEXT_PRIMARY if active else TEXT_MUTED,
                    font_family=mono_family("medium" if active else "regular"),
                )
            )
        tab_btn = ft.Container(
            tooltip=_short_label(plat) if plat == HOME_TAB_KEY else plat,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            border=ft.Border.only(
                bottom=ft.BorderSide(2.0 if active else 0.0, ACCENT if active else ft.Colors.TRANSPARENT)
            ),
            ink=True,
            on_click=lambda _e, p=plat: view._on_platform_select(p),
            content=ft.Row(
                controls=row_items,
                spacing=SPACE_2 if not compact else SPACE_1,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        controls.append(tab_btn)
    missing = [p for p in PLATFORM_ORDER if p not in sources]
    if missing and callable(view._on_open_wizard):
        controls.append(
            ft.Container(
                content=ft.Row(
                    controls=[
                        app_icon(PIcons.PLUS, size=12, color=TEXT_MUTED),
                        app_text(t("library.btn.connect_account"), size=11, color=TEXT_MUTED, font_family=FONT_HEADLINE),
                    ],
                    spacing=SPACE_1,
                    tight=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                border_radius=RADIUS_SHARP,
                ink=True,
                on_click=lambda _e, p=missing[0]: view._on_open_wizard(p),
            )
        )
    view._platform_row.controls[:] = controls
    view._platform_row.spacing = SPACE_3
    view._platform_row.tight = True
    view._platform_btns = {plat: ctrl for plat, ctrl in zip(all_tabs, controls[: len(all_tabs)])}


def _on_platform_select(view, plat: str) -> None:
    if plat != view._platform:
        view._reset_filters_state()
    view._platform = plat
    if plat not in (HOME_TAB_KEY, ALL_PLAYLISTS_TAB_KEY, LOCAL_LIBRARY_LABEL) and plat not in CATALOG_TAB_KIND:
        view.library_state.select_platform(plat)
        if getattr(view.app_state, "auth_session_ok", {}).get(plat) is not False:
            spawn_task(view.library_state.ensure_synced(plat))
    view._refresh()


def _on_platform_click(view, e) -> None:
    view._on_platform_select(str(e.control.data))


def _toggle_filter(view, key: str) -> None:
    if key in view._active_filters:
        view._active_filters.remove(key)
    else:
        view._active_filters.add(key)
    for k, chip in view._filter_chip_btns.items():
        active = k in view._active_filters
        chip.bgcolor = ACCENT_HALO if active else BG_SURFACE
        chip.border = ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL)
        if isinstance(chip.content, ft.Text):
            chip.content.color = TEXT_PRIMARY if active else TEXT_MUTED
    view._refresh()


def _cycle_sort_mode(view) -> None:
    view._sort_mode = (view._sort_mode + 1) % len(_SORT_KEYS)
    setter = getattr(settings_store, "set_library_sort_order", None)
    if callable(setter):
        setter(_SORT_KEYS[view._sort_mode])
    from ui.components.widgets import set_button_text
    set_button_text(view._sort_btn, _sort_label(view._sort_mode))
    view._refresh()


def _reset_filters_state(view) -> None:
    view._search_query = ""
    view._active_filters.clear()
    if hasattr(view, "_search_field"):
        view._search_field.value = ""
    for chip in view._filter_chip_btns.values():
        chip.bgcolor = BG_SURFACE
        chip.border = ft.Border.all(0.8, BORDER_CONTROL)
        if isinstance(chip.content, ft.Text):
            chip.content.color = TEXT_MUTED


def _clear_filters(view) -> None:
    view._reset_filters_state()
    view._refresh()


def _filter_and_sort_items(view, items: list, *, is_local: bool) -> list:
    out = list(items)
    q = view._search_query.strip().casefold()
    if q:
        out = [s for s in out if q in str(getattr(s, "name", "") or "").casefold()]
    if "fav" in view._active_filters:
        from services import favorites_store
        fav_keys = favorites_store.favorite_playlist_keys()
        out = [
            s for s in out
            if favorites_store.playlist_favorite_key(
                getattr(s, "platform", ""), getattr(s, "id", "")
            ) in fav_keys
        ]
    if "any" in view._active_filters:
        out = [s for s in out if (getattr(s, "track_count", None) or 0) > 0]
    if "big" in view._active_filters:
        out = [s for s in out if (getattr(s, "track_count", None) or 0) > 100]
    if "today" in view._active_filters and not is_local:
        today = date.today().isoformat()
        out = [
            s for s in out
            if str(getattr(s, "synced_at", "") or "")[:10] == today
        ]
    if view._sort_mode == 0:
        recent_rank = {k: i for i, k in enumerate(view._recent_opened_ids)}
        out.sort(key=lambda s: str(getattr(s, "name", "") or "").casefold())
        out.sort(key=lambda s: str(getattr(s, "synced_at", "") or ""), reverse=True)
        out.sort(
            key=lambda s: (
                0 if (getattr(s, "platform", ""), getattr(s, "id", "")) in recent_rank else 1,
                recent_rank.get((getattr(s, "platform", ""), getattr(s, "id", "")), 0),
            )
        )
    elif view._sort_mode == 1:
        out.sort(key=lambda s: str(getattr(s, "name", "") or "").casefold())
    elif view._sort_mode == 2:
        out.sort(key=lambda s: str(getattr(s, "name", "") or "").casefold(), reverse=True)
    return out
