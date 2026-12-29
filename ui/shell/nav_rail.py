"""ui/shell/nav_rail.py — Navigation rail colapsable (68↔220 px) y cambio de módulos."""

from __future__ import annotations

import asyncio
import logging
from functools import lru_cache
from pathlib import Path

import flet as ft

log = logging.getLogger(__name__)

from core.config import APP_VERSION
from core.i18n import t
from core.models import TransferState
from services import settings_store
from ui.components.widgets import apply_region_focus, safe_update
from ui.theme.fonts import (
    FONT_HEADLINE,
    FONT_HEADLINE_MEDIUM,
    brand_family,
    mono_family,
)
from ui.theme.icons import FONT_PHOSPHOR, FONT_PHOSPHOR_FILL, PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_HOVER,
    BORDER_MUTED,
    DECOR_LINE,
    FOCUS_RING_WIDTH,
    FS_META,
    is_light_theme,
    MOTION_HOVER_MS,
    ON_ACCENT,
    RADIUS_NONE,
    RADIUS_PILL,
    RADIUS_SHARP,
    RAIL_ANIM_MS,
    RAIL_BRAND_SLOT_SZ,
    RAIL_BRAND_W,
    RAIL_HEADER_H,
    RAIL_ITEM_H,
    RAIL_ITEM_PAD_V,
    RAIL_ITEM_SPACING,
    RAIL_LABEL_W,
    RAIL_PAD_H,
    RAIL_PAD_V,
    RAIL_VERSION_H,
    RAIL_W_COLLAPSED,
    RAIL_W_EXPANDED,
    SELECTION_BAR_W,
    SIDEBAR_BG,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
    PLAYER_BAR_H,
    TITLE_BAR_H,
    WINDOW_MIN_H,
)

HOME_MODULE_IDX = 4
SEARCH_MODULE_IDX = 5
FLOW_MODULE_IDX = 6
LISTENING_MODULE_IDX = 7
STATISTICS_MODULE_IDX = 8
SYNC_MODULE_IDX = 9
ACTIVITY_MODULE_IDX = 10
# Los atajos históricos conservan el destino aunque cambie el orden visual.
MODULE_SHORTCUTS = (HOME_MODULE_IDX, SEARCH_MODULE_IDX, 0, 1, 2, 3)
_RAIL_COLLAPSED_KEY = "rail_collapsed"
_RAIL_AUTO_COLLAPSE_BP = 1100.0
_HOUSE_GLYPH = getattr(PIcons, "HOUSE", "\ue2c2")


MODULES = {
    HOME_MODULE_IDX: ("nav.home", _HOUSE_GLYPH),
    SEARCH_MODULE_IDX: ("nav.search", PIcons.MAGNIFYING_GLASS),
    0: ("nav.manage", PIcons.ARROWS_LEFT_RIGHT),
    1: ("nav.library", PIcons.BOOKS),
    FLOW_MODULE_IDX: ("nav.flow", PIcons.WAVEFORM),
    LISTENING_MODULE_IDX: ("nav.listening", PIcons.CLOCK_COUNTER_CLOCKWISE),
    STATISTICS_MODULE_IDX: ("nav.statistics", PIcons.CHART_BAR),
    2: ("nav.downloads", PIcons.DOWNLOAD_SIMPLE),
    SYNC_MODULE_IDX: ("nav.following", PIcons.ARROWS_CLOCKWISE),
    ACTIVITY_MODULE_IDX: ("nav.activity", PIcons.LIST_BULLETS),
    3: ("nav.config", PIcons.GEAR),
}


def _seigaiha_image() -> ft.DecorationImage | None:
    from ui.components.widgets import seigaiha_decoration

    return seigaiha_decoration(opacity=settings_store.get_bg_texture_opacity())


@lru_cache(maxsize=2)
def _load_brand_logo(filename: str) -> bytes:
    return (Path(__file__).resolve().parents[2] / "resources" / filename).read_bytes()


def brand_logo_bytes(*, dark: bool | None = None) -> bytes:
    """Devuelve el PNG del logo adecuado al tema actual (oscuro en Washi, claro en oscuros)."""
    use_dark = is_light_theme() if dark is None else dark
    return _load_brand_logo("logo-dark.png" if use_dark else "logo-light.png")


def _brand_logo_bytes() -> bytes:
    """Logo del rail adaptado al tema activo."""
    return brand_logo_bytes()


def build_module_stack(page, initial_panel: ft.Control) -> ft.Control:
    """Construye el contenedor de módulos: IndexedStack nativo en Android, Stack en escritorio."""
    from core.platform import is_android

    if is_android(page):
        try:
            from flet_indexed_stack import IndexedStack

            return IndexedStack(
                controls=[initial_panel],
                index=0,
                expand=True,
                fit=ft.StackFit.EXPAND,
            )
        except Exception:
            log.debug("flet_indexed_stack no disponible; usando ft.Stack", exc_info=True)
    return ft.Stack(
        controls=[initial_panel],
        expand=True,
        fit=ft.StackFit.EXPAND,
    )


def activate_stack_panel(stack: ft.Control | None, target: ft.Control | None) -> bool:
    """Activa ``target`` en ``_module_stack`` sin desmontar los paneles ya visitados."""
    if stack is None or target is None:
        return False
    changed = False
    controls = stack.controls
    for ctrl in list(controls):
        if ctrl is not target and getattr(ctrl, "visible", False):
            ctrl.visible = False
            changed = True
    if target not in controls:
        controls.append(target)
        changed = True
    if not getattr(target, "visible", False):
        target.visible = True
        changed = True
    if hasattr(stack, "index"):
        new_idx = controls.index(target)
        if getattr(stack, "index", None) != new_idx:
            stack.index = new_idx
            changed = True
    on_active = getattr(stack, "_on_active_panel", None)
    if callable(on_active):
        on_active(target)
    return changed


def apply_bg_texture(layer: ft.Container | None) -> None:
    """Aplica atmósfera difusa amplia (Tier A) y textura Seigaiha global."""
    if layer is None:
        return
    enabled = settings_store.get_bg_texture() != "none"
    light = is_light_theme()
    # Base atmosférica amplia y suave (sin foco puntual, 0 saveLayer, 0 CPU/frame).
    base_wash = ft.Container(
        expand=True,
        gradient=ft.LinearGradient(
            begin=ft.Alignment.TOP_LEFT,
            end=ft.Alignment.BOTTOM_RIGHT,
            colors=[
                ft.Colors.with_opacity(0.0 if light else 0.32, BG_HOVER),
                ft.Colors.with_opacity(0.0 if light else 0.16, SIDEBAR_BG),
                ft.Colors.TRANSPARENT,
            ],
            stops=[0.0, 0.52, 1.0],
        ),
    )
    top_glow = ft.Container(
        expand=True,
        gradient=ft.RadialGradient(
            center=ft.Alignment(0.75, -0.65),
            radius=2.15,
            colors=[
                ft.Colors.with_opacity(0.04 if light else 0.085, ACCENT),
                ft.Colors.with_opacity(0.02 if light else 0.045, ACCENT_HALO),
                ft.Colors.with_opacity(0.008 if light else 0.015, ACCENT_HALO),
                ft.Colors.TRANSPARENT,
            ],
            stops=[0.0, 0.35, 0.7, 1.0],
        ),
    )
    bottom_glow = ft.Container(
        expand=True,
        gradient=ft.RadialGradient(
            center=ft.Alignment(-0.75, 0.85),
            radius=1.95,
            colors=[
                ft.Colors.with_opacity(0.03 if light else 0.06, ACCENT_HALO),
                ft.Colors.with_opacity(0.01 if light else 0.02, ACCENT_HALO),
                ft.Colors.TRANSPARENT,
            ],
            stops=[0.0, 0.5, 1.0],
        ),
    )
    layer.content = ft.Stack(
        controls=[base_wash, top_glow, bottom_glow],
        expand=True,
        fit=ft.StackFit.EXPAND,
    )
    layer.image = _seigaiha_image() if enabled else None
    layer.visible = True


def apply_rail_texture(header: ft.Container) -> None:
    """Compatibilidad: la textura ya no se pinta en la cabecera del rail."""
    header.image = None


def _read_rail_collapsed(page: ft.Page | None) -> bool:
    """Lee el estado persistido del rail y aplica auto-colapso bajo 1100 px."""
    page_w = 0.0
    if page is not None:
        try:
            page_w = float(getattr(page, "width", 0) or 0)
            if page_w <= 0:
                win = getattr(page, "window", None)
                page_w = float(getattr(win, "width", 0) or 0)
        except (TypeError, ValueError):
            page_w = 0.0
    if 0 < page_w < _RAIL_AUTO_COLLAPSE_BP:
        return True
    try:
        saved = settings_store.load_settings().get(_RAIL_COLLAPSED_KEY)
        if saved is not None:
            return bool(saved)
    except Exception as exc:
        log.debug("No se pudo leer estado del rail: %s", exc)
    return False


def _save_rail_collapsed_sync(collapsed: bool) -> None:
    try:
        data = settings_store.load_settings()
        data[_RAIL_COLLAPSED_KEY] = bool(collapsed)
        settings_store.save_settings(data)
    except Exception as exc:
        log.debug("No se pudo guardar estado del rail: %s", exc)


def _persist_rail_collapsed(collapsed: bool) -> None:
    """Persiste ``rail_collapsed`` fuera del hilo UI cuando hay loop activo."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        _save_rail_collapsed_sync(collapsed)
        return
    loop.create_task(asyncio.to_thread(_save_rail_collapsed_sync, collapsed))


def _persist_last_module(idx: int) -> None:
    """Persiste el último módulo activo fuera del hilo UI cuando hay loop activo."""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        try:
            settings_store.set_last_module(idx)
        except Exception:
            pass
        return

    async def _write() -> None:
        try:
            await asyncio.to_thread(settings_store.set_last_module, idx)
        except Exception:
            pass

    loop.create_task(_write())


def _active_downloads_count(state) -> int:
    """Cuenta descargas activas/en espera para el badge del rail."""
    if state is None:
        return 0
    items = getattr(state, "download_items", None) or []
    active = sum(
        1
        for it in items
        if isinstance(it, dict) and it.get("status") in ("downloading", "pending", "paused")
    )
    if active > 0:
        return active
    if getattr(state, "download_state", None) == TransferState.RUNNING:
        total = int(getattr(state, "download_total", 0) or 0)
        prog = int(getattr(state, "download_progress", 0) or 0)
        return max(1, total - prog)
    return 0


def build_nav_rail(ui) -> None:
    """Construye el rail lateral colapsable y sus handlers en ``ui``."""
    ui._current_module = 0  # 0=Gestión, 1=Biblioteca, 2=Descargas, 3=Config, 4=Inicio
    ui._rail_collapsed = _read_rail_collapsed(getattr(ui, "page", None))
    ui._rail_user_pref_collapsed = ui._rail_collapsed
    ui._rail_w_collapsed = RAIL_W_COLLAPSED
    ui._rail_w_expanded = RAIL_W_EXPANDED
    ui._rail_dests = [(idx, t(key), icon, icon) for idx, (key, icon) in MODULES.items()]
    ui._rail_label_boxes = []
    ui._rail_item_refs = []
    ui._rail_focus_idx: int | None = None
    ui._rail_scroll_pos = 0.0
    ui._rail_viewport = 0.0  # Desconocido hasta el primer desplazamiento.

    def _select_module(idx: int, *, reveal: bool = True) -> None:
        try:
            ft.context.disable_auto_update()
        except Exception:
            pass
        if idx == ui._current_module:
            close_overlay = getattr(ui, "_close_entity_overlay", None)
            if callable(close_overlay):
                close_overlay()
            return
        if not 0 <= idx < len(ui._module_panels):
            return
        ev = getattr(ui, "_entity_view", None)
        if ev is not None and getattr(ev, "visible", False):
            ev.visible = False
        prev_idx = ui._current_module
        ui._current_module = idx
        try:
            curr_panel = (
                ui._module_panels[idx]
                if 0 <= idx < len(ui._module_panels)
                else None
            )
            for i, panel in enumerate(ui._module_panels):
                panel.visible = (i == idx)
            stack = getattr(ui, "_module_stack", None)
            activate_stack_panel(stack, curr_panel)
            if curr_panel is not None and hasattr(curr_panel, "refresh"):
                try:
                    curr_panel.refresh(update=False)
                except TypeError:
                    curr_panel.refresh()
            if idx == 0:
                ui._sync_skeleton_count()
                if getattr(ui, "_gestion_dirty", False):
                    try:
                        ui._on_state_changed(update=False)
                    except TypeError:
                        ui._on_state_changed()
            mobile_shell = getattr(ui, "_mobile_shell", None)
            if mobile_shell is None:
                ui._refresh_rail_selection()
                if reveal:
                    _reveal_rail_item(idx)
            elif hasattr(mobile_shell, "sync_module"):
                mobile_shell.sync_module(idx)
            # Una sola publicación del stack ya refrescado evita serializar el panel dos veces.
            safe_update(stack if stack is not None else curr_panel)
            if mobile_shell is None:
                safe_update(ui._nav_rail)
            _persist_last_module(idx)
        except Exception:
            log.exception("No se pudo abrir el módulo %s", idx)
            ui._current_module = prev_idx

    ui._select_module = _select_module

    def _on_rail_scroll(e) -> None:
        # Solo se guardan los números: nada que repintar.
        ft.context.disable_auto_update()
        ui._rail_scroll_pos = e.pixels
        ui._rail_viewport = e.viewport_dimension

    def _estimated_viewport() -> float:
        """Alto visible de la lista antes del primer evento de desplazamiento."""
        bottom = RAIL_ITEM_H  # Config, y el perfil si está.
        if ui._rail_profile_item.visible:
            bottom += ui._rail_profile_item.height + SPACE_1
        from ui.theme import tokens as _tok

        float_pad = (2 * SPACE_2 + SPACE_3) if _tok.ACTIVE_SURFACE_STYLE == "floating" else 0
        fixed = (TITLE_BAR_H + PLAYER_BAR_H + 2 * RAIL_PAD_V + RAIL_HEADER_H + RAIL_BRAND_SLOT_SZ
                 + 2 + 4 * SPACE_3 + bottom + float_pad)  # Dos separadores y los huecos de la columna.
        height = getattr(ui.page, "height", None)
        if not isinstance(height, (int, float)) or height <= 0:
            height = WINDOW_MIN_H
        return max(RAIL_ITEM_H, height - fixed)

    def _reveal_rail_item(mod_idx: int) -> None:
        """Desplaza el rail, sin animar y lo mínimo, solo si el módulo elegido no se ve entero."""
        column = getattr(ui, "_rail_scroll", None)
        run_task = getattr(getattr(ui, "page", None), "run_task", None)
        if column is None or run_task is None:
            return
        top = 0
        for control in column.controls:
            if getattr(control, "_rail_mod_idx", None) == mod_idx:
                break
            top += (control.height or 0) + RAIL_ITEM_SPACING
        else:
            return
        position = ui._rail_scroll_pos
        viewport = ui._rail_viewport or _estimated_viewport()
        if top < position:
            offset = top
        elif top + RAIL_ITEM_H > position + viewport:
            offset = top + RAIL_ITEM_H - viewport
        else:
            return
        ui._rail_scroll_pos = offset

        async def scroll():
            try:
                await column.scroll_to(offset=offset, duration=0)
            except Exception as exc:  # El rail aún puede no estar montado.
                log.debug("No se pudo desplazar el rail: %s", type(exc).__name__)

        run_task(scroll)

    def _on_rail_item_click(e):
        try:
            idx = int(e.control.data)
        except Exception:
            idx = 0
        _select_module(idx, reveal=False)  # Si se pudo pulsar, está a la vista.

    ui._rail_header_brand = None
    ui._rail_header_brand_box = None
    ui._rail_header_box = None
    ui._rail_header_row = None
    ui._rail_brand_slot = None
    ui._rail_version_text = None
    ui._rail_version_box = None
    ui._rail_dl_badge_expanded = None
    ui._rail_dl_badge_text = None
    ui._rail_dl_badge_dot = None
    ui._rail_sync_badge = None  # (texto, píldora, punto)
    ui._sync_review_count = 0
    ui._rail_lib_open = False
    ui._rail_lib_caret = None
    ui._rail_lib_submenu = None

    def _jump_library(target: str, pinned_item: dict | None = None) -> None:
        _select_module(1, reveal=False)
        lib = getattr(ui, "_panel_biblioteca", None)
        if lib is None:
            return
        if getattr(lib, "_detail", None) is not None and callable(getattr(lib, "_on_back_from_detail", None)):
            lib._on_back_from_detail()
        if pinned_item is not None:
            opener = getattr(ui, "_open_playlist_from_home", None)
            if callable(opener):
                from core.library_models import PlaylistSummary

                plat = str(pinned_item.get("platform", ""))
                pid = str(pinned_item.get("id", ""))
                known_fn = getattr(lib, "_all_known_summaries_by_key", None)
                summary = known_fn().get((plat, pid)) if callable(known_fn) else None
                if summary is None:
                    summary = PlaylistSummary(
                        id=pid,
                        name=str(pinned_item.get("name", "")),
                        platform=plat,
                        track_count=None,
                        cover_urls=[str(pinned_item["cover_url"])] if pinned_item.get("cover_url") else [],
                    )
                opener(summary)
                return
        if target == "favorites":
            fav_fn = getattr(lib, "_open_favorite_tracks", None)
            if callable(fav_fn):
                fav_fn()
            return
        sel_fn = getattr(lib, "_on_platform_select", None)
        if callable(sel_fn):
            sel_fn(target)

    def _library_quick_specs() -> list[tuple[str, str, str, dict | None]]:
        from ui.views.library_catalog_view import ALBUMS_TAB_KEY, ARTISTS_TAB_KEY
        from ui.views.library_filters import ALL_PLAYLISTS_TAB_KEY

        specs: list[tuple[str, str, str, dict | None]] = [
            (PIcons.QUEUE, t("library.home.playlists"), ALL_PLAYLISTS_TAB_KEY, None),
            (PIcons.USERS, t("library.catalog.artists"), ARTISTS_TAB_KEY, None),
            (PIcons.DISC, t("library.catalog.albums"), ALBUMS_TAB_KEY, None),
            (PIcons.HEART, t("library.home.favorite_songs"), "favorites", None),
        ]
        try:
            pinned = settings_store.get_pinned_library_items() or []
        except Exception:
            pinned = []
        for item in pinned[:3]:
            if isinstance(item, dict) and item.get("id") and item.get("name"):
                specs.append((PIcons.PUSH_PIN, str(item["name"]), "pinned", item))
        return specs

    def _populate_lib_submenu() -> None:
        box = ui._rail_lib_submenu
        if box is None:
            return
        sub_rows: list[ft.Control] = []
        for glyph, lbl, target, pinned_item in _library_quick_specs():
            sub_rows.append(
                ft.Container(
                    height=28,
                    padding=ft.Padding.symmetric(horizontal=SPACE_2),
                    border_radius=RADIUS_SHARP,
                    ink=True,
                    on_click=lambda _e, tgt=target, pin=pinned_item: _jump_library(tgt, pin),
                    content=ft.Row(
                        controls=[
                            app_icon(glyph, size=14, color=TEXT_MUTED),
                            ft.Text(
                                lbl,
                                size=12,
                                color=TEXT_MUTED,
                                font_family=FONT_HEADLINE,
                                expand=True,
                                no_wrap=True,
                                max_lines=1,
                                overflow=ft.TextOverflow.ELLIPSIS,
                            ),
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        col = box.content
        if isinstance(col, ft.Column):
            col.controls = sub_rows
        box.height = len(sub_rows) * 30 + 4 if (ui._rail_lib_open and not ui._rail_collapsed) else 0
        box.visible = bool(ui._rail_lib_open and not ui._rail_collapsed and sub_rows)

    def _toggle_lib_submenu(_e=None) -> None:
        if ui._rail_collapsed:
            return
        ui._rail_lib_open = not ui._rail_lib_open
        if ui._rail_lib_caret is not None:
            ui._rail_lib_caret.value = PIcons.CARET_UP if ui._rail_lib_open else PIcons.CARET_DOWN
        _populate_lib_submenu()
        safe_update(ui._nav_rail)

    ui._toggle_lib_submenu = _toggle_lib_submenu

    _ACTIVE_TINT = ft.Colors.with_opacity(0.45, ACCENT_HALO)

    def _item_base_border(mod_idx: int) -> ft.Border:
        is_sel = (mod_idx == ui._current_module)
        return ft.Border.only(
            left=ft.BorderSide(SELECTION_BAR_W, ACCENT if is_sel else ft.Colors.TRANSPARENT)
        )

    def _rail_item(visual_idx: int, mod_idx: int, label: str, icon_out: str, icon_sel: str) -> ft.Container:
        is_sel = (mod_idx == ui._current_module)
        txt = ft.Text(
            label,
            size=13,
            color=TEXT_PRIMARY if is_sel else TEXT_MUTED,
            font_family=FONT_HEADLINE_MEDIUM if is_sel else FONT_HEADLINE,
            expand=True,
            no_wrap=True,
            max_lines=1,
            overflow=ft.TextOverflow.CLIP,
        )

        label_controls: list[ft.Control] = [txt]
        if mod_idx in (2, SYNC_MODULE_IDX):
            badge_txt = ft.Text(
                "0",
                size=FS_META,
                color=ON_ACCENT,
                font_family=mono_family("regular"),
                weight=ft.FontWeight.BOLD,
                no_wrap=True,
            )
            badge_pill = ft.Container(
                content=badge_txt,
                bgcolor=ACCENT,
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=6, vertical=1),
                visible=False,
            )
            if mod_idx == 2:
                ui._rail_dl_badge_text = badge_txt
                ui._rail_dl_badge_expanded = badge_pill
            label_controls.append(badge_pill)
        elif mod_idx == 1:
            caret = app_icon(PIcons.CARET_DOWN, size=13, color=TEXT_MUTED)
            ui._rail_lib_caret = caret
            label_controls.append(
                ft.Container(
                    width=22,
                    height=22,
                    border_radius=RADIUS_SHARP,
                    alignment=ft.Alignment.CENTER,
                    ink=True,
                    tooltip=t("nav.library"),
                    on_click=_toggle_lib_submenu,
                    content=caret,
                )
            )

        label_row = ft.Row(
            label_controls,
            spacing=SPACE_1,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
        )

        # Solo animan ancho/margen/opacidad de la caja para que el colapso sea
        # un recorte progresivo y el icono permanezca fijo.
        label_box = ft.Container(
            content=label_row,
            width=RAIL_LABEL_W if not ui._rail_collapsed else 0,
            height=22,
            margin=ft.Margin.only(left=SPACE_3) if not ui._rail_collapsed else ft.Margin.only(left=0),
            opacity=1.0 if not ui._rail_collapsed else 0.0,
            alignment=ft.Alignment.CENTER_LEFT,
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            animate=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
            animate_opacity=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        ui._rail_label_boxes.append(label_box)
        icon = app_icon(
            icon_sel if is_sel else icon_out,
            size=20,
            color=ACCENT if is_sel else DECOR_LINE,
            fill=is_sel,
        )

        if mod_idx in (2, SYNC_MODULE_IDX):
            dot = ft.Container(
                width=8,
                height=8,
                border_radius=RADIUS_PILL,
                bgcolor=ACCENT,
                border=ft.Border.all(1, SIDEBAR_BG),
                right=0,
                top=0,
                visible=False,
            )
            if mod_idx == 2:
                ui._rail_dl_badge_dot = dot
            else:
                ui._rail_sync_badge = (badge_txt, badge_pill, dot)
            icon_slot: ft.Control = ft.Stack(
                controls=[
                    ft.Container(content=icon, alignment=ft.Alignment.CENTER, width=22, height=22),
                    dot,
                ],
                width=22,
                height=22,
            )
        else:
            icon_slot = ft.Container(
                content=icon,
                alignment=ft.Alignment.CENTER,
                width=22,
                height=22,
            )

        row = ft.Row(
            [icon_slot, label_box],
            spacing=SPACE_0,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
            alignment=ft.MainAxisAlignment.START,
        )

        from ui.components.surfaces import active_nav_decoration

        def _apply_item_chrome(c: ft.Container, m_idx: int) -> None:
            sel_now = m_idx == ui._current_module
            bdr, rad, bg = active_nav_decoration(
                sel_now,
                bar_width=SELECTION_BAR_W,
                active_bg=_ACTIVE_TINT,
                inactive_bg=ft.Colors.TRANSPARENT,
            )
            c.border = bdr
            c.border_radius = rad
            c.bgcolor = bg

        init_bdr, init_rad, init_bg = active_nav_decoration(
            is_sel,
            bar_width=SELECTION_BAR_W,
            active_bg=_ACTIVE_TINT,
            inactive_bg=ft.Colors.TRANSPARENT,
        )
        cont = ft.Container(
            content=row,
            bgcolor=init_bg,
            border=init_bdr,
            border_radius=init_rad,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=RAIL_ITEM_PAD_V),
            height=RAIL_ITEM_H,
            data=str(mod_idx),
            tooltip=label if ui._rail_collapsed else None,
            on_click=_on_rail_item_click,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            alignment=ft.Alignment.CENTER_LEFT,
        )
        cont._skip_radius_remap = True  # type: ignore[attr-defined]
        cont.sync_radius_preset = lambda c=cont, m=mod_idx: _apply_item_chrome(c, m)  # type: ignore[attr-defined]
        cont._rail_icon_ctrl = icon  # type: ignore[attr-defined]
        cont._rail_label_ctrl = txt  # type: ignore[attr-defined]
        cont._rail_mod_idx = mod_idx  # type: ignore[attr-defined]
        cont._rail_visual_idx = visual_idx  # type: ignore[attr-defined]

        def _on_hover(e: ft.HoverEvent) -> None:
            if mod_idx == ui._current_module:
                return
            is_h = e.data == "true" or e.data is True
            cont.bgcolor = BG_HOVER if is_h else ft.Colors.TRANSPARENT
            if ui._rail_focus_idx != visual_idx:
                cont.border = _item_base_border(mod_idx)
            icon.color = TEXT_PRIMARY if is_h else DECOR_LINE
            txt.color = TEXT_PRIMARY if is_h else TEXT_MUTED
            safe_update(cont)

        cont.on_hover = _on_hover
        ui._rail_item_refs.append(cont)
        return cont

    def _apply_rail_layout(*, expanded: bool, update: bool = True) -> None:
        ui._nav_rail.width = ui._rail_w_expanded if expanded else ui._rail_w_collapsed
        ui._rail_toggle_btn.tooltip = t("nav.collapse") if expanded else t("nav.expand")
        if ui._rail_brand_slot is not None:
            ui._rail_brand_slot.visible = not expanded
        if ui._rail_header_brand_box is not None:
            ui._rail_header_brand_box.width = RAIL_BRAND_W if expanded else 0
            ui._rail_header_brand_box.margin = (
                ft.Margin.only(left=SPACE_2) if expanded else ft.Margin.only(left=0)
            )
            ui._rail_header_brand_box.opacity = 1.0 if expanded else 0.0
        if ui._rail_header_box is not None:
            ui._rail_header_box.alignment = (
                ft.Alignment.CENTER_LEFT if expanded else ft.Alignment.CENTER
            )
        if ui._rail_version_text is not None:
            ui._rail_version_text.opacity = 0.7 if expanded else 0.0
        for i, label_box in enumerate(ui._rail_label_boxes):
            label_box.width = RAIL_LABEL_W if expanded else 0
            label_box.margin = (
                ft.Margin.only(left=SPACE_3) if expanded else ft.Margin.only(left=0)
            )
            label_box.opacity = 1.0 if expanded else 0.0
            if i < len(ui._rail_item_refs) and i < len(ui._rail_dests):
                ui._rail_item_refs[i].tooltip = None if expanded else ui._rail_dests[i][1]
        _refresh_rail_downloads_badge(update=False)
        _show_sync_badge(ui._sync_review_count, update=False)
        if ui._rail_lib_submenu is not None:
            if not expanded:
                ui._rail_lib_submenu.visible = False
                ui._rail_lib_submenu.height = 0
            elif ui._rail_lib_open:
                _populate_lib_submenu()
        if update:
            safe_update(ui._nav_rail)

    def _set_rail_collapsed(collapsed: bool, *, persist: bool = True, update: bool = True) -> None:
        collapsed_flag = bool(collapsed)
        if collapsed_flag == ui._rail_collapsed:
            return
        ui._rail_collapsed = collapsed_flag
        if persist:
            ui._rail_user_pref_collapsed = collapsed_flag
            _persist_rail_collapsed(collapsed_flag)
        _apply_rail_layout(expanded=not collapsed_flag, update=update)

    def _toggle_rail(_e=None) -> None:
        _set_rail_collapsed(not ui._rail_collapsed, persist=True, update=True)

    ui._set_rail_collapsed = _set_rail_collapsed
    ui._toggle_rail = _toggle_rail

    def _sync_rail_breakpoint(width: float) -> None:
        if width <= 0:
            return
        if width < _RAIL_AUTO_COLLAPSE_BP:
            _set_rail_collapsed(True, persist=False, update=True)
        elif not getattr(ui, "_rail_user_pref_collapsed", False):
            _set_rail_collapsed(False, persist=False, update=True)

    ui._sync_rail_breakpoint = _sync_rail_breakpoint

    # Logo de marca cuando el rail está colapsado.
    ui._rail_brand_slot = ft.Container(
        width=RAIL_BRAND_SLOT_SZ,
        height=RAIL_BRAND_SLOT_SZ,
        border=None,
        bgcolor=ft.Colors.TRANSPARENT,
        alignment=ft.Alignment.CENTER,
        content=ft.Image(
            src=_brand_logo_bytes(),
            width=24,
            height=24,
            fit=ft.BoxFit.CONTAIN,
        ),
        tooltip="Melomaniac",
        visible=ui._rail_collapsed,
    )

    ui._rail_toggle_btn = app_icon_button(
        PIcons.SIDEBAR_SIMPLE,
        size=18,
        icon_color=TEXT_MUTED,
        hover_color_icon=TEXT_PRIMARY,
        tooltip=t("nav.expand") if ui._rail_collapsed else t("nav.collapse"),
        on_click=_toggle_rail,
        width=32,
        height=32,
    )
    ui._rail_header_brand = ft.Text(
        "Melomaniac",
        size=20,
        color=TEXT_PRIMARY,
        font_family=brand_family("bold"),
        visible=True,
        no_wrap=True,
        max_lines=1,
        overflow=ft.TextOverflow.CLIP,
    )
    ui._rail_version_text = ft.Text(
        f"v{APP_VERSION}",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
        visible=True,
        height=RAIL_VERSION_H,
        no_wrap=True,
        max_lines=1,
        opacity=0.7 if not ui._rail_collapsed else 0.0,
        animate_opacity=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
    )
    ui._rail_header_brand_box = ft.Container(
        content=ft.Row(
            controls=[
                ft.Image(
                    src=_brand_logo_bytes(),
                    width=26,
                    height=26,
                    fit=ft.BoxFit.CONTAIN,
                ),
                ft.Column(
                    controls=[ui._rail_header_brand, ui._rail_version_text],
                    spacing=SPACE_0,
                    tight=True,
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
            ],
            spacing=SPACE_1,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        width=RAIL_BRAND_W if not ui._rail_collapsed else 0,
        height=RAIL_HEADER_H,
        margin=ft.Margin.only(left=SPACE_2) if not ui._rail_collapsed else ft.Margin.only(left=0),
        opacity=1.0 if not ui._rail_collapsed else 0.0,
        alignment=ft.Alignment.CENTER_LEFT,
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        animate=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        animate_opacity=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
    )
    ui._rail_header_row = ft.Row(
        [ui._rail_toggle_btn, ui._rail_header_brand_box],
        spacing=SPACE_0,
        height=RAIL_HEADER_H,
        tight=True,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        alignment=ft.MainAxisAlignment.START,
    )
    # Altura fija de cabecera para que los destinos no salten al colapsar/expandir.
    ui._rail_header_box = ft.Container(
        height=RAIL_HEADER_H + RAIL_BRAND_SLOT_SZ,
        content=ft.Column(
            controls=[ui._rail_brand_slot, ui._rail_header_row],
            spacing=SPACE_1,
            tight=True,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        alignment=ft.Alignment.CENTER if ui._rail_collapsed else ft.Alignment.CENTER_LEFT,
    )

    def _divider() -> ft.Divider:
        return ft.Divider(height=SPACE_3, color=BORDER_MUTED)

    ui._rail_lib_submenu = ft.Container(
        visible=False,
        height=0,
        padding=ft.Padding.only(left=SPACE_3 + SPACE_2, top=2, bottom=2),
        border=ft.Border.only(left=ft.BorderSide(1, BORDER_MUTED)),
        margin=ft.Margin.only(left=SPACE_3 + 7),
        content=ft.Column(controls=[], spacing=2, tight=True),
    )

    # Agrupación visual: navegación principal · tu música · operaciones · aplicación.
    order = [mod_idx for mod_idx, *_ in ui._rail_dests[:-1]]
    boundaries = {order.index(module) for module in (LISTENING_MODULE_IDX, 2) if module in order}
    rail_items: list[ft.Control] = []
    for v_idx, (mod_idx, lbl, ico, sel) in enumerate(ui._rail_dests[:-1]):
        if v_idx in boundaries:
            rail_items.append(_divider())
        item_ctrl = _rail_item(v_idx, mod_idx, lbl, ico, sel)
        if mod_idx == 1:
            from ui.components.context_menu import ContextMenuAction, wrap_with_context_menu

            def _lib_ctx_actions():
                return [
                    ContextMenuAction(
                        label=lbl_s,
                        icon=glyph_s,
                        on_click=lambda tgt=tgt_s, pin=pin_s: _jump_library(tgt, pin),
                    )
                    for glyph_s, lbl_s, tgt_s, pin_s in _library_quick_specs()
                ]

            wrapped = wrap_with_context_menu(
                item_ctrl,
                _lib_ctx_actions,
                title=lbl,
                get_page=lambda: getattr(ui, "page", None),
            )
            wrapped._rail_mod_idx = mod_idx  # type: ignore[attr-defined]
            wrapped.height = RAIL_ITEM_H
            rail_items.append(wrapped)
            rail_items.append(ui._rail_lib_submenu)
        else:
            rail_items.append(item_ctrl)
    config_item = _rail_item(len(ui._rail_dests) - 1, *ui._rail_dests[-1])
    rail_items.append(_divider())

    def _refresh_rail_selection() -> None:
        from ui.components.surfaces import active_nav_decoration

        for v_idx, ((mod_idx, _lbl, ico, sel), cont) in enumerate(
            zip(ui._rail_dests, ui._rail_item_refs)
        ):
            is_sel = (mod_idx == ui._current_module)
            is_foc = (ui._rail_focus_idx == v_idx)
            try:
                bdr, rad, bg = active_nav_decoration(
                    is_sel,
                    bar_width=SELECTION_BAR_W,
                    active_bg=_ACTIVE_TINT,
                    inactive_bg=ft.Colors.TRANSPARENT,
                )
                cont.bgcolor = bg
                cont.border_radius = rad
                if is_foc:
                    apply_region_focus(cont, True, ring_width=FOCUS_RING_WIDTH, inset=True)
                else:
                    cont.border = bdr
                    cont.animate = ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT)
                icon_ctrl = getattr(cont, "_rail_icon_ctrl", None)
                lbl_ctrl = getattr(cont, "_rail_label_ctrl", None)
                glyph = sel if is_sel else ico
                if icon_ctrl is not None:
                    icon_ctrl.value = glyph
                    icon_ctrl.font_family = FONT_PHOSPHOR_FILL if is_sel else FONT_PHOSPHOR
                    icon_ctrl.color = ACCENT if is_sel else DECOR_LINE
                if lbl_ctrl is not None:
                    lbl_ctrl.color = TEXT_PRIMARY if is_sel else TEXT_MUTED
                    lbl_ctrl.font_family = FONT_HEADLINE_MEDIUM if is_sel else FONT_HEADLINE
            except Exception as exc:
                log.debug("No se pudo refrescar selección de rail: %s", exc)

    ui._refresh_rail_selection = _refresh_rail_selection  # type: ignore

    def _set_rail_focus(visual_idx: int | None, *, update: bool = True) -> None:
        from ui.components.surfaces import active_nav_decoration

        ui._rail_focus_idx = visual_idx
        for v_idx, cont in enumerate(ui._rail_item_refs):
            mod_idx = getattr(cont, "_rail_mod_idx", v_idx)
            is_foc = (visual_idx == v_idx)
            if is_foc:
                apply_region_focus(cont, True, ring_width=FOCUS_RING_WIDTH, inset=True)
            else:
                bdr, rad, _bg = active_nav_decoration(
                    mod_idx == ui._current_module,
                    bar_width=SELECTION_BAR_W,
                    active_bg=_ACTIVE_TINT,
                    inactive_bg=ft.Colors.TRANSPARENT,
                )
                cont.border = bdr
                cont.border_radius = rad
                cont.animate = ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT)
        if update:
            safe_update(ui._nav_rail)

    ui._set_rail_focus = _set_rail_focus

    def _refresh_rail_downloads_badge(*, update: bool = True) -> None:
        count = _active_downloads_count(getattr(ui, "state", None))
        shell = getattr(ui, "_mobile_shell", None)
        if shell is not None and hasattr(shell, "sync_downloads"):
            shell.sync_downloads(count, update=update)
        changed = _apply_badge(
            getattr(ui, "_rail_dl_badge_text", None), getattr(ui, "_rail_dl_badge_expanded", None),
            getattr(ui, "_rail_dl_badge_dot", None), count,
        )
        if update and changed:
            safe_update(ui._nav_rail)

    def _apply_badge(txt, pill, dot, count: int) -> bool:
        has_active = count > 0
        changed = False
        if txt is not None:
            new_val = str(count if count <= 99 else "99+")
            if txt.value != new_val:
                txt.value = new_val
                changed = True
        if pill is not None:
            show_pill = has_active and not ui._rail_collapsed
            if pill.visible != show_pill:
                pill.visible = show_pill
                changed = True
        if dot is not None:
            show_dot = has_active and ui._rail_collapsed
            if dot.visible != show_dot:
                dot.visible = show_dot
                changed = True
        return changed

    def _show_sync_badge(count: int, *, update: bool = True) -> None:
        ui._sync_review_count = count
        state = getattr(ui, "state", None)
        if state is not None and getattr(state, "sync_reviews", 0) != count:
            # Inicio muestra lo mismo sin depender de que la entrada del rail esté a la vista.
            state.sync_reviews = count
            home = getattr(ui, "_panel_inicio", None)
            if home is not None:
                home.sync_new_sync_card(update=update and home.visible)
        if ui._rail_sync_badge is None:
            return
        changed = _apply_badge(*ui._rail_sync_badge, count)
        for i, item in enumerate(ui._rail_item_refs):
            if getattr(item, "_rail_mod_idx", None) == SYNC_MODULE_IDX and ui._rail_collapsed:
                # Colapsado, el número viaja en la ayuda: el punto no basta.
                label = ui._rail_dests[i][1]
                if count:
                    label = f"{label} · {t('sync.status.review_count', count=count)}"
                changed = changed or item.tooltip != label
                item.tooltip = label
        if update and changed:
            safe_update(ui._nav_rail)

    def _refresh_rail_sync_badge() -> None:
        """Cuenta las decisiones pendientes fuera del hilo de interfaz."""
        runner = getattr(getattr(ui, "state", None), "playlist_sync", None)
        run_task = getattr(getattr(ui, "page", None), "run_task", None)
        if runner is None or run_task is None:
            return

        async def load():
            try:
                counts = await asyncio.to_thread(runner.store.review_counts, enabled_only=True)
                _show_sync_badge(sum(counts.values()))
            except Exception as exc:
                log.debug("No se pudo contar las revisiones: %s", type(exc).__name__)

        run_task(load)

    ui._refresh_rail_sync_badge = _refresh_rail_sync_badge
    if getattr(ui, "state", None) is not None:
        ui.state.on_sync_reviews = _show_sync_badge

    ui._refresh_rail_downloads_badge = _refresh_rail_downloads_badge

    profile_avatar_box = ft.Container(
        width=26,
        height=26,
        bgcolor=ACCENT_HALO,
        border=ft.Border.all(1.0, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        alignment=ft.Alignment.CENTER,
    )
    profile_nick_txt = ft.Text(
        "",
        size=12,
        color=TEXT_PRIMARY,
        font_family=FONT_HEADLINE,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    profile_label_box = ft.Container(
        content=profile_nick_txt,
        width=RAIL_LABEL_W if not ui._rail_collapsed else 0,
        height=20,
        margin=ft.Margin.only(left=SPACE_3) if not ui._rail_collapsed else ft.Margin.only(left=0),
        opacity=1.0 if not ui._rail_collapsed else 0.0,
        alignment=ft.Alignment.CENTER_LEFT,
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        animate=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        animate_opacity=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
    )
    ui._rail_label_boxes.append(profile_label_box)
    def _open_profile(_e) -> None:
        ui._open_profile_dialog()

    profile_item = ft.Container(
        height=38,
        padding=ft.Padding.symmetric(horizontal=SPACE_2),
        border_radius=RADIUS_SHARP,
        ink=True,
        tooltip=t("flow.profile.identity_title"),
        on_click=_open_profile,
        animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
        content=ft.Row(
            controls=[profile_avatar_box, profile_label_box],
            spacing=SPACE_0,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )

    def _on_profile_hover(e: ft.HoverEvent) -> None:
        is_h = e.data == "true" or e.data is True
        profile_item.bgcolor = BG_HOVER if is_h else ft.Colors.TRANSPARENT
        safe_update(profile_item)

    profile_item.on_hover = _on_profile_hover

    def _refresh_rail_profile(*, update: bool = False) -> None:
        avatar = settings_store.get_profile_avatar()
        nick = settings_store.get_profile_nick()
        profile_nick_txt.value = nick or t("nav.profile_fallback")
        if avatar:
            profile_avatar_box.content = ft.Image(
                src=avatar, width=26, height=26, cache_width=84, fit=ft.BoxFit.COVER,
            )
            profile_item.visible = True
        elif nick:
            profile_avatar_box.content = ft.Text(nick[:1].upper(), size=12, color=ACCENT, font_family=FONT_HEADLINE)
            profile_item.visible = True
        else:
            profile_item.visible = False
        if update:
            safe_update(profile_item)

    ui._refresh_rail_profile = _refresh_rail_profile
    ui._rail_profile_item = profile_item
    _refresh_rail_profile(update=False)

    rail_bottom = ft.Column(
        controls=[profile_item, config_item],
        spacing=SPACE_1,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )
    ui._rail_scroll = rail_scroll = ft.Column(
        controls=rail_items,
        expand=True,
        scroll=ft.ScrollMode.AUTO,
        on_scroll=_on_rail_scroll,
        spacing=RAIL_ITEM_SPACING,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )
    ui._nav_rail = ft.Container(
        width=ui._rail_w_expanded if not ui._rail_collapsed else ui._rail_w_collapsed,
        margin=ft.Margin.all(SPACE_0),
        bgcolor=SIDEBAR_BG,
        border=ft.Border.only(right=ft.BorderSide(1, BORDER_MUTED)),
        border_radius=RADIUS_NONE,
        padding=ft.Padding.symmetric(horizontal=RAIL_PAD_H, vertical=RAIL_PAD_V),
        animate=ft.Animation(RAIL_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        clip_behavior=ft.ClipBehavior.HARD_EDGE,
        content=ft.Column(
            controls=[
                ui._rail_header_box,
                ft.Divider(height=1, color=BORDER_MUTED, thickness=1),
                rail_scroll,
                ft.Divider(height=1, color=BORDER_MUTED, thickness=1),
                rail_bottom,
            ],
            spacing=SPACE_3,
            expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
    )
    from ui.components.surfaces import apply_surface_style

    apply_surface_style(ui._nav_rail, kind="rail", is_mobile=False)
    _refresh_rail_downloads_badge(update=False)
    _refresh_rail_sync_badge()
