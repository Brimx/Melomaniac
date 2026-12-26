"""Colaborador visual para las vistas de catálogo de Biblioteca (Artistas, Álbumes, Géneros y Años).

Mantiene ``ui/views/library_view.py`` acotado: construye el encabezado con orden
alfabético/cantidad, las tarjetas con carátulas o fotos de artista cacheadas y
el adaptador ``PlaylistSummary`` + ``loader`` para abrir cualquier grupo en
``PlaylistDetailView``.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from core.library_catalog import CatalogGroup, group_catalog_by_letter
from core.library_models import PlaylistSummary
from core.models import PlaylistMeta
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    wrap_with_context_menu,
)
from ui.components.widgets import (
    _ghost_btn,
    app_dialog,
    app_text,
    close_dialog,
    control_page,
    dialog_action,
    safe_update,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    FS_META,
    FS_SM,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

ARTISTS_TAB_KEY = "__catalog_artists__"
ALBUMS_TAB_KEY = "__catalog_albums__"
GENRES_TAB_KEY = "__catalog_genres__"
YEARS_TAB_KEY = "__catalog_years__"

CATALOG_TAB_KIND: dict[str, str] = {
    ARTISTS_TAB_KEY: "artists",
    ALBUMS_TAB_KEY: "albums",
    GENRES_TAB_KEY: "genres",
    YEARS_TAB_KEY: "years",
}

CATALOG_TAB_META: dict[str, tuple[str, str]] = {
    ARTISTS_TAB_KEY: (PIcons.USERS, "library.catalog.artists"),
    ALBUMS_TAB_KEY: (PIcons.DISC, "library.catalog.albums"),
    GENRES_TAB_KEY: (PIcons.MUSIC_NOTES, "library.catalog.genres"),
    YEARS_TAB_KEY: (PIcons.CALENDAR, "library.catalog.years"),
}

_CARD_W = 168
_ART_BOX = 148


def default_sort_for_kind(kind: str) -> str:
    return "year_desc" if kind == "years" else "alpha_asc"


def sort_options_for_kind(kind: str) -> tuple[tuple[str, str], ...]:
    if kind == "years":
        return (
            ("year_desc", "library.catalog.sort_newest"),
            ("year_asc", "library.catalog.sort_oldest"),
            ("count_desc", "library.catalog.sort_most_tracks"),
        )
    return (
        ("alpha_asc", "library.catalog.sort_az"),
        ("alpha_desc", "library.catalog.sort_za"),
        ("count_desc", "library.catalog.sort_most_tracks"),
    )


def _img_widget(src: Any, size: int, *, key: str | None = None) -> ft.Control:
    img_key = key or f"cat_img_{size}_{src}"
    return ft.Image(
        key=img_key,
        src=src,
        width=size,
        height=size,
        fit=ft.BoxFit.COVER,
        border_radius=RADIUS_SM,
        cache_width=size * 2,
        cache_height=size * 2,
        gapless_playback=False,
    )


def _placeholder_art(kind: str, label: str, size: int) -> ft.Control:
    if kind == "years":
        inner: ft.Control = app_text(
            label[:4],
            size=26,
            color=ACCENT,
            font_family=mono_family("medium"),
            weight=ft.FontWeight.W_600,
        )
    else:
        glyph = {
            "artists": PIcons.USERS,
            "albums": PIcons.DISC,
            "genres": PIcons.MUSIC_NOTES,
        }.get(kind, PIcons.MUSIC_NOTES)
        inner = app_icon(glyph, size=34, color=TEXT_MUTED)
    return ft.Container(
        width=size,
        height=size,
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SM,
        alignment=ft.Alignment.CENTER,
        content=inner,
    )


def _collage_or_single(urls: tuple[str, ...], kind: str, label: str, size: int) -> ft.Control:
    valid = [u for u in urls if u]
    if not valid:
        return _placeholder_art(kind, label, size)
    if len(valid) >= 4:
        half = size // 2
        return ft.Container(
            width=size,
            height=size,
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[_img_widget(valid[0], half), _img_widget(valid[1], half)],
                        spacing=SPACE_0,
                    ),
                    ft.Row(
                        controls=[_img_widget(valid[2], half), _img_widget(valid[3], half)],
                        spacing=SPACE_0,
                    ),
                ],
                spacing=SPACE_0,
            ),
        )
    return _img_widget(valid[0], size)


def build_catalog_header(
    tab_key: str,
    count: int,
    *,
    sort_mode: str,
    on_back: Callable[[], None],
    on_sort_change: Callable[[str], None],
) -> ft.Row:
    """Encabezado con botón volver, título, conteo y chips de orden alfabético/cantidad."""
    kind = CATALOG_TAB_KIND.get(tab_key, "artists")
    _, title_i18n = CATALOG_TAB_META.get(tab_key, (PIcons.MUSIC_NOTES, "library.catalog.artists"))

    sort_chips: list[ft.Control] = []
    for mode_key, lbl_key in sort_options_for_kind(kind):
        active = mode_key == sort_mode
        sort_chips.append(
            ft.Container(
                content=app_text(
                    t(lbl_key),
                    size=11,
                    color=TEXT_PRIMARY if active else TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                ),
                bgcolor=ACCENT_HALO if active else BG_SURFACE,
                border=ft.Border.all(0.8, ACCENT if active else BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                ink=True,
                on_click=lambda _e, m=mode_key: on_sort_change(m),
            )
        )

    return ft.Row(
        controls=[
            ft.Row(
                controls=[
                    app_icon_button(
                        PIcons.ARROW_LEFT,
                        size=18,
                        icon_color=TEXT_PRIMARY,
                        tooltip=t("library.home.tab"),
                        on_click=lambda _e: on_back(),
                        width=34,
                        height=34,
                    ),
                    app_text(
                        t(title_i18n),
                        size=16,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE_BOLD,
                    ),
                    app_text(
                        str(count),
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=mono_family("regular"),
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Row(controls=sort_chips, spacing=SPACE_1, wrap=True, tight=True),
        ],
        spacing=SPACE_2,
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        wrap=True,
    )


def build_catalog_card(
    group: CatalogGroup,
    *,
    on_open: Callable[[CatalogGroup], None],
    on_context_actions: Callable[[CatalogGroup], list[ContextMenuAction]] | None = None,
    pending_artist_slots: list[tuple[str, ft.Container]] | None = None,
    art_box: int = _ART_BOX,
    expand: bool = False,
) -> ft.Container:
    """Construye una tarjeta aislada para un Artista, Álbum, Género o Año."""
    is_artist = group.kind == "artists"
    art_holder = ft.Container(
        key=f"cat_art_{group.kind}_{group.key}",
        width=art_box,
        height=art_box,
        alignment=ft.Alignment.CENTER,
    )
    art_holder._art_box = art_box  # type: ignore[attr-defined]

    if is_artist:
        from services.covers import artist_key, cached_artist_photo_path

        akey = artist_key(group.label)
        art_holder._artist_key = akey  # type: ignore[attr-defined]
        cached = cached_artist_photo_path(group.label)
        if cached is not None:
            art_holder.content = _img_widget(
                str(cached), art_box, key=f"artist_{akey}_{cached}"
            )
        else:
            if group.cover_urls:
                art_holder.content = _img_widget(
                    group.cover_urls[0], art_box, key=f"artist_fb_{akey}_{group.cover_urls[0]}"
                )
            else:
                art_holder.content = _placeholder_art("artists", group.label, art_box)
            if pending_artist_slots is not None and akey:
                pending_artist_slots.append((group.label, art_holder))
    else:
        art_holder.content = _collage_or_single(group.cover_urls, group.kind, group.label, art_box)

    tracks_label = tn("library.catalog.tracks_one", "library.catalog.tracks_other", group.track_count)
    if group.kind == "albums":
        sub_parts = [p for p in (group.subtitle, group.year, tracks_label) if p]
        sub_text = " · ".join(sub_parts)
    else:
        sub_text = tracks_label

    title_txt = app_text(
        group.label,
        size=FS_SM,
        color=TEXT_PRIMARY,
        font_family=FONT_HEADLINE,
        weight=ft.FontWeight.W_600,
        max_lines=1,
    )
    sub_ctrl = app_text(
        sub_text,
        size=FS_META,
        color=TEXT_MUTED,
        max_lines=1,
    )

    card_ref: list[ft.Container | None] = [None]

    if on_context_actions is not None:
        actions_fn = lambda g=group: on_context_actions(g)
        menu_btn = build_context_menu_button(
            actions_fn,
            title=group.label,
            tooltip=t("library.catalog.options_tooltip"),
            icon_size=15,
            width=24,
            height=24,
            compact_target=False,
        )
        footer_row: ft.Control = ft.Row(
            controls=[
                ft.Column(
                    controls=[title_txt, sub_ctrl],
                    spacing=SPACE_0,
                    horizontal_alignment=ft.CrossAxisAlignment.START,
                    tight=True,
                    expand=True,
                ),
                menu_btn,
            ],
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        inner_col: ft.Control = ft.Column(
            controls=[
                ft.Container(content=art_holder, alignment=ft.Alignment.CENTER),
                footer_row,
            ],
            spacing=SPACE_1,
            horizontal_alignment=ft.CrossAxisAlignment.START,
            tight=True,
        )
        body: ft.Control = wrap_with_context_menu(
            inner_col,
            actions_fn,
            title=group.label,
            get_page=lambda: control_page(card_ref[0]) if card_ref[0] is not None else None,
        )
    else:
        body = ft.Column(
            controls=[
                ft.Container(content=art_holder, alignment=ft.Alignment.CENTER),
                title_txt,
                sub_ctrl,
            ],
            spacing=SPACE_1,
            horizontal_alignment=ft.CrossAxisAlignment.START,
            tight=True,
        )

    card = ft.Container(
        key=f"cat_card_{group.kind}_{group.key}",
        width=None if expand else _CARD_W,
        expand=expand,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SM,
        padding=SPACE_2,
        ink=True,
        on_click=lambda _e, g=group: on_open(g),
        content=body,
    )
    card_ref[0] = card
    card._isolated = True
    return card


def compute_catalog_layout(page: ft.Page | None) -> tuple[int, int]:
    """Devuelve ``(columnas, art_box_px)`` según el ancho disponible de la ventana."""
    raw_w = float(getattr(page, "width", 0) or 1100)
    if raw_w < 540:
        return 2, 126
    if raw_w < 780:
        return 3, 136
    if raw_w < 1020:
        return 4, 144
    if raw_w < 1260:
        return 5, 148
    if raw_w < 1520:
        return 6, 148
    return 7, 148


_LETTER_HEADER_H = 38


def _letter_header_row(letter: str, count: int) -> ft.Container:
    hdr = ft.Container(
        height=_LETTER_HEADER_H,
        padding=ft.Padding.only(top=SPACE_2, bottom=SPACE_1),
        content=ft.Row(
            controls=[
                app_text(
                    letter,
                    size=15,
                    color=ACCENT,
                    font_family=FONT_HEADLINE_BOLD,
                    weight=ft.FontWeight.W_700,
                ),
                app_text(
                    str(count),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=mono_family("regular"),
                ),
                ft.Container(
                    expand=True,
                    height=1,
                    bgcolor=BORDER_MUTED,
                    margin=ft.Margin.only(left=SPACE_2),
                ),
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )
    hdr._isolated = True
    return hdr


def plan_catalog_sectioned_rows(
    groups: list[CatalogGroup],
    *,
    cols: int,
    art_box: int,
    use_letter_headers: bool,
) -> tuple[list[tuple], list[str], dict[str, float]]:
    """Planifica filas ligeras (sin construir controles Flet) y offsets exactos por letra.

    Permite montar las primeras filas al instante y materializar el resto por
    tandas sin bloquear el hilo UI en bibliotecas grandes.
    """
    cols = max(1, int(cols))
    row_h = art_box + 66
    specs: list[tuple] = []
    letters: list[str] = []
    section_offsets: dict[str, float] = {}
    y_cursor = 0.0

    def _plan_grid_rows(items: list[CatalogGroup]) -> None:
        nonlocal y_cursor
        for i in range(0, len(items), cols):
            specs.append(("row", items[i : i + cols]))
            y_cursor += row_h + SPACE_3

    if use_letter_headers:
        for letter, items in group_catalog_by_letter(groups):
            letters.append(letter)
            section_offsets[letter] = y_cursor
            specs.append(("header", letter, len(items)))
            y_cursor += _LETTER_HEADER_H + SPACE_3
            _plan_grid_rows(items)
    else:
        _plan_grid_rows(groups)

    return specs, letters, section_offsets


def materialize_catalog_rows(
    specs: list[tuple],
    *,
    cols: int,
    art_box: int,
    on_open: Callable[[CatalogGroup], None],
    on_context_actions: Callable[[CatalogGroup], list[ContextMenuAction]] | None = None,
    pending_artist_slots: list[tuple[str, ft.Container]] | None = None,
    card_cache: dict[tuple, ft.Control] | None = None,
) -> list[ft.Control]:
    """Materializa una tanda de especificaciones en controles Flet listos para montar."""
    cols = max(1, int(cols))
    row_h = art_box + 66
    controls: list[ft.Control] = []

    def _get_or_build_card(g: CatalogGroup) -> ft.Control:
        cache_key = None
        if card_cache is not None and g.kind != "artists":
            cache_key = (
                g.kind,
                g.key,
                g.label,
                g.subtitle,
                g.year,
                g.track_count,
                tuple(g.cover_urls or ()),
                art_box,
                on_context_actions is not None,
            )
            cached = card_cache.get(cache_key)
            if cached is not None:
                cached.on_click = lambda _e, grp=g: on_open(grp)
                return cached
        card = build_catalog_card(
            g,
            on_open=on_open,
            on_context_actions=on_context_actions,
            pending_artist_slots=pending_artist_slots,
            art_box=art_box,
            expand=True,
        )
        if cache_key is not None and card_cache is not None:
            if len(card_cache) > 2500:
                card_cache.clear()
            card_cache[cache_key] = card
        return card

    for spec in specs:
        if spec[0] == "header":
            controls.append(_letter_header_row(spec[1], spec[2]))
            continue
        chunk: list[CatalogGroup] = spec[1]
        row_ctrls: list[ft.Control] = [_get_or_build_card(g) for g in chunk]
        for _ in range(cols - len(chunk)):
            row_ctrls.append(ft.Container(expand=True))
        row_key = "_".join(g.key for g in chunk)
        row_box = ft.Container(
            key=f"cat_row_{row_key}",
            height=row_h,
            content=ft.Row(controls=row_ctrls, spacing=SPACE_3),
        )
        row_box._isolated = True
        controls.append(row_box)

    return controls


def build_catalog_sectioned_rows(
    groups: list[CatalogGroup],
    *,
    cols: int,
    art_box: int,
    use_letter_headers: bool,
    on_open: Callable[[CatalogGroup], None],
    on_context_actions: Callable[[CatalogGroup], list[ContextMenuAction]] | None = None,
    pending_artist_slots: list[tuple[str, ft.Container]] | None = None,
    card_cache: dict[tuple, ft.Control] | None = None,
) -> tuple[list[ft.Control], list[str], dict[str, float]]:
    """Construye filas virtualizables con alturas fijas y offsets exactos por letra.

    Usar ``scroll_to(offset=...)`` en vez de ``scroll_key`` permite saltar
    instantáneamente a cualquier letra aunque esa sección aún no esté montada
    en el viewport del ``ft.ListView`` virtualizado.
    """
    specs, letters, section_offsets = plan_catalog_sectioned_rows(
        groups,
        cols=cols,
        art_box=art_box,
        use_letter_headers=use_letter_headers,
    )
    controls = materialize_catalog_rows(
        specs,
        cols=cols,
        art_box=art_box,
        on_open=on_open,
        on_context_actions=on_context_actions,
        pending_artist_slots=pending_artist_slots,
        card_cache=card_cache,
    )
    return controls, letters, section_offsets


def _ensure_haptic_feedback(page: ft.Page | None) -> Any:
    """Devuelve la instancia única de ``ft.HapticFeedback`` registrada en ``page.services``."""
    if page is None or not hasattr(ft, "HapticFeedback"):
        return None
    services = getattr(page, "services", None)
    if isinstance(services, list):
        for svc in services:
            if isinstance(svc, ft.HapticFeedback):
                return svc
        hf = ft.HapticFeedback()
        services.append(hf)
        try:
            page.update()
        except Exception:
            pass
        return hf
    return None


def build_alphabet_scrubber(
    page: ft.Page | None,
    list_view: ft.ListView,
    letters: list[str],
    section_offsets: dict[str, float],
    *,
    haptic_enabled: bool = False,
) -> tuple[ft.Control, ft.Control]:
    """Tira lateral ``A-Z #`` con salto directo por offset exacto y háptica en móvil."""
    letter_h = 18 if not haptic_enabled else 20
    strip_w = 24 if not haptic_enabled else 28
    total_h = max(letter_h, len(letters) * letter_h + 4)
    active_state: dict[str, str] = {"letter": ""}
    hf = _ensure_haptic_feedback(page) if haptic_enabled else None

    bubble_txt = app_text(
        "",
        size=24,
        color=ACCENT,
        font_family=FONT_HEADLINE_BOLD,
        weight=ft.FontWeight.W_700,
    )
    bubble = ft.Container(
        visible=False,
        width=52,
        height=52,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1.2, ACCENT),
        border_radius=RADIUS_SM,
        alignment=ft.Alignment.CENTER,
        content=bubble_txt,
        right=strip_w + 14,
        top=16,
    )

    def _select_letter(letter: str, *, show_bubble: bool) -> None:
        if not letter or letter not in section_offsets:
            return
        changed = letter != active_state["letter"]
        active_state["letter"] = letter
        if show_bubble and (changed or not bubble.visible):
            bubble_txt.value = letter
            bubble.visible = True
            safe_update(bubble)
        if not changed:
            return
        target_y = float(section_offsets[letter])
        spawn_task(list_view.scroll_to(offset=target_y, duration=0))
        if hf is not None:
            async def _tick() -> None:
                try:
                    await hf.selection_click()
                except Exception:
                    pass

            spawn_task(_tick())

    def _extract_local_y(e: Any) -> float | None:
        pos = getattr(e, "local_position", None)
        if pos is not None and getattr(pos, "y", None) is not None:
            return float(pos.y)
        ly = getattr(e, "local_y", None)
        if ly is not None:
            return float(ly)
        return None

    def _jump_to_y(e: Any, *, show_bubble: bool) -> None:
        local_y = _extract_local_y(e)
        if local_y is None or not letters:
            return
        idx = int(max(0, min(len(letters) - 1, (local_y - 2) // letter_h)))
        _select_letter(letters[idx], show_bubble=show_bubble)

    def _on_end(_e: Any = None) -> None:
        if bubble.visible:
            bubble.visible = False
            safe_update(bubble)

    letter_cells: list[ft.Control] = []
    for ch in letters:
        letter_cells.append(
            ft.Container(
                width=strip_w,
                height=letter_h,
                alignment=ft.Alignment.CENTER,
                on_click=lambda _e, c=ch: _select_letter(c, show_bubble=False),
                content=app_text(
                    ch,
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=mono_family("medium"),
                ),
            )
        )

    strip = ft.Container(
        right=0,
        top=0,
        bottom=0,
        width=strip_w,
        alignment=ft.Alignment.CENTER,
        content=ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_vertical_drag_start=lambda e: _jump_to_y(e, show_bubble=True),
            on_vertical_drag_update=lambda e: _jump_to_y(e, show_bubble=True),
            on_vertical_drag_end=_on_end,
            content=ft.Container(
                width=strip_w,
                height=total_h,
                bgcolor=BG_INSET,
                border=ft.Border.all(0.8, BORDER_MUTED),
                border_radius=RADIUS_SM,
                padding=ft.Padding.symmetric(vertical=2),
                content=ft.Column(
                    controls=letter_cells,
                    spacing=SPACE_0,
                    tight=True,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ),
        ),
    )
    return strip, bubble


async def hydrate_artist_photos(
    slots: list[tuple[str, ft.Container]],
    *,
    is_stale: Callable[[], bool],
    max_fetch: int = 24,
) -> None:
    """Descarga y cachea fotos de perfil de artista en segundo plano sin bloquear la UI."""
    from services import settings_store
    from services.covers import artist_key, resolve_artist_photo_path

    if not settings_store.get_covers_online():
        return

    for artist_name, holder in slots[:max_fetch]:
        if is_stale():
            return
        expected_key = artist_key(artist_name)
        if not expected_key:
            continue
        try:
            path: Path | None = await asyncio.to_thread(resolve_artist_photo_path, artist_name)
        except Exception:
            path = None
        if is_stale():
            return
        holder_key = getattr(holder, "_artist_key", None)
        if holder_key is not None and holder_key != expected_key:
            continue
        if path is not None and path.is_file() and not is_stale():
            box = int(getattr(holder, "_art_box", _ART_BOX) or _ART_BOX)
            holder.content = _img_widget(
                str(path), box, key=f"artist_{expected_key}_{path}"
            )
            safe_update(holder)


def make_catalog_summary_and_loader(group: CatalogGroup):
    """Devuelve ``(PlaylistSummary, async_loader)`` para abrir un grupo en ``PlaylistDetailView``."""
    tracks = list(group.tracks)
    cover_urls = list(group.cover_urls)
    if group.kind == "artists":
        from services.covers import cached_artist_photo_path

        cached = cached_artist_photo_path(group.label)
        if cached is not None:
            cover_urls = [str(cached)]

    desc_parts = [p for p in (group.subtitle, group.year) if p]
    summary = PlaylistSummary(
        platform=LOCAL_LIBRARY_LABEL,
        id=f"__catalog_{group.kind}_{group.key}__",
        name=group.label,
        description=" · ".join(desc_parts),
        cover_urls=cover_urls,
        track_count=len(tracks),
    )

    async def _load():
        meta = PlaylistMeta(
            name=group.label,
            description=summary.description,
        )
        return meta, list(tracks)

    return summary, _load


HOME_MENU_SECTION_ORDER: tuple[tuple[str, str], ...] = (
    ("catalog", "library.home.section_catalog"),
    ("collection", "library.home.section_collection"),
)

HOME_MENU_ITEMS_META: dict[str, tuple[str, str, str]] = {
    "playlists": (PIcons.PLAYLIST, "library.home.playlists", "catalog"),
    "artists": (PIcons.USERS, "library.catalog.artists", "catalog"),
    "albums": (PIcons.DISC, "library.catalog.albums", "catalog"),
    "genres": (PIcons.MUSIC_NOTES, "library.catalog.genres", "catalog"),
    "years": (PIcons.CALENDAR, "library.catalog.years", "catalog"),
    "favorite_songs": (PIcons.HEART, "library.home.favorite_songs", "collection"),
    "downloads": (PIcons.DOWNLOAD_SIMPLE, "library.home.downloads", "collection"),
    "local": (PIcons.FOLDER, "library.source.local", "collection"),
}


def open_library_menu_editor_dialog(
    page: ft.Page,
    *,
    on_saved: Callable[[], None] | None = None,
) -> None:
    """Diálogo estilo Apple Music para elegir qué secciones mostrar y reordenar arrastrando."""
    from services import settings_store

    raw_entries: list[dict[str, Any]] = [dict(it) for it in settings_store.get_library_home_menu()]
    sec_lists: dict[str, list[dict[str, Any]]] = {
        sec_key: [
            it for it in raw_entries
            if HOME_MENU_ITEMS_META.get(it["id"], ("", "", "catalog"))[2] == sec_key
        ]
        for sec_key, _ in HOME_MENU_SECTION_ORDER
    }
    gen_state = {"g": 0}
    dlg_ref: list[ft.AlertDialog | None] = [None]
    row_h = 44
    sec_lvs: dict[str, ft.ReorderableListView] = {}

    def _toggle(sec_key: str, item_id: str, visible: bool) -> None:
        for it in sec_lists.get(sec_key, []):
            if it["id"] == item_id:
                it["visible"] = bool(visible)
                break

    def _build_drag_row(sec_key: str, gen: int, it: dict[str, Any]) -> ft.Container:
        item_id = it["id"]
        glyph, lbl_i18n, _ = HOME_MENU_ITEMS_META[item_id]
        box = ft.Container(
            key=f"{sec_key}_{gen}_{item_id}",
            height=row_h,
            margin=ft.Margin.only(bottom=4),
            bgcolor=BG_INSET,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=0),
            content=ft.Row(
                controls=[
                    ft.ReorderableDragHandle(
                        mouse_cursor=ft.MouseCursor.GRAB,
                        content=ft.Container(
                            width=22,
                            height=row_h - 6,
                            alignment=ft.Alignment.CENTER,
                            content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=TEXT_MUTED),
                        ),
                    ),
                    ft.Checkbox(
                        value=bool(it["visible"]),
                        active_color=ACCENT,
                        on_change=lambda e, sk=sec_key, iid=item_id: _toggle(sk, iid, bool(e.control.value)),
                    ),
                    app_icon(glyph, size=16, color=ACCENT),
                    app_text(
                        t(lbl_i18n),
                        size=FS_SM,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE,
                        expand=True,
                    ),
                ],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        box._isolated = True
        return box

    def _make_on_reorder(sec_key: str):
        def _on_reorder(e: Any) -> None:
            items = sec_lists.get(sec_key, [])
            oi, ni = getattr(e, "old_index", -1), getattr(e, "new_index", -1)
            if 0 <= oi < len(items) and 0 <= ni < len(items):
                val = items.pop(oi)
                items.insert(ni, val)
                gen_state["g"] += 1
                lv = sec_lvs.get(sec_key)
                if lv is not None:
                    lv.controls = [_build_drag_row(sec_key, gen_state["g"], it) for it in items]
                    safe_update(lv)
        return _on_reorder

    section_blocks: list[ft.Control] = []
    for sec_key, sec_i18n in HOME_MENU_SECTION_ORDER:
        items = sec_lists[sec_key]
        if not items:
            continue
        lv = ft.ReorderableListView(
            controls=[_build_drag_row(sec_key, 0, it) for it in items],
            on_reorder=_make_on_reorder(sec_key),
            item_extent=row_h,
            height=len(items) * row_h + 4,
            show_default_drag_handles=False,
        )
        sec_lvs[sec_key] = lv
        section_blocks.append(
            ft.Container(
                padding=ft.Padding.only(top=SPACE_2 if section_blocks else 0, bottom=SPACE_1),
                content=app_text(
                    t(sec_i18n),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                    weight=ft.FontWeight.W_600,
                ),
            )
        )
        section_blocks.append(lv)

    def _on_reset(_e: Any = None) -> None:
        gen_state["g"] += 1
        defaults = [{"id": i, "visible": True} for i in settings_store.DEFAULT_LIBRARY_HOME_MENU]
        for sec_key, _ in HOME_MENU_SECTION_ORDER:
            sec_lists[sec_key] = [
                it for it in defaults
                if HOME_MENU_ITEMS_META.get(it["id"], ("", "", "catalog"))[2] == sec_key
            ]
            lv = sec_lvs.get(sec_key)
            if lv is not None:
                lv.controls = [_build_drag_row(sec_key, gen_state["g"], it) for it in sec_lists[sec_key]]
                safe_update(lv)

    def _on_save(_e: Any = None) -> None:
        merged: list[dict[str, Any]] = []
        for sec_key, _ in HOME_MENU_SECTION_ORDER:
            merged.extend(sec_lists.get(sec_key, []))
        settings_store.set_library_home_menu(merged)
        close_dialog(page, dlg_ref[0])
        if callable(on_saved):
            on_saved()

    reset_btn = _ghost_btn(t("library.home.edit_menu_reset"), None, _on_reset, height=32)
    cancel_btn = dialog_action(t("dialogs.common.cancel"), lambda _e: close_dialog(page, dlg_ref[0]), kind="muted")
    save_btn = dialog_action(t("library.home.edit_menu_save"), _on_save, kind="primary", icon=PIcons.FLOPPY_DISK)

    dlg = app_dialog(
        title=t("library.home.edit_menu_title"),
        content=ft.Column(
            controls=[
                app_text(t("library.home.edit_menu_subtitle"), size=FS_SM, color=TEXT_MUTED),
                *section_blocks,
                ft.Row(controls=[reset_btn], alignment=ft.MainAxisAlignment.START),
            ],
            spacing=SPACE_1,
            tight=True,
        ),
        actions=[cancel_btn, save_btn],
        actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        width=440,
        icon=PIcons.SLIDERS_HORIZONTAL,
        radius=RADIUS_SM,
        scrollable=True,
    )
    dlg_ref[0] = dlg
    show_dialog(page, dlg)
