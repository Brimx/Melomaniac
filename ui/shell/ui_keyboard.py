"""ui/shell/ui_keyboard.py — Atajos globales de teclado y regiones de foco."""

from __future__ import annotations

import asyncio

import flet as ft

from ui.components.widgets import apply_region_focus
from ui.shell.keymap import (
    FocusRegion,
    RegionFocusController,
    dispatch_key_event,
    is_editable_control,
    normalize_key,
)
from ui.shell.nav_rail import MODULES, MODULE_SHORTCUTS, SEARCH_MODULE_IDX
from ui.theme.tokens import ACCENT, BORDER_ROW


def _setup_keyboard_and_regions(ui) -> None:
    """Configura foco por regiones (2+2 px a 0 ms) y atajos globales."""
    ui._focus_regions = RegionFocusController()
    rail_order = tuple(MODULES)

    def _rail_default_idx() -> int:
        cur = getattr(ui, "_current_module", 0)
        return rail_order.index(cur) if cur in rail_order else 0

    def _activate_rail(v_idx: int) -> None:
        if 0 <= v_idx < len(rail_order) and hasattr(ui, "_select_module"):
            ui._select_module(rail_order[v_idx])

    def _active_track_list_view():
        lista_vis = getattr(getattr(ui, "_lista_panel", None), "visible", True)
        preview_vis = getattr(getattr(ui, "_preview_panel", None), "visible", False)
        if not lista_vis and preview_vis:
            return getattr(ui, "_preview_list_view", None)
        return getattr(ui, "_list_view", None)

    def _focus_track_row(idx: int | None) -> None:
        lv = _active_track_list_view()
        controls = list(getattr(lv, "controls", ())) if lv is not None else []
        prev = getattr(ui, "_focused_track_idx", None)
        prev_lv = getattr(ui, "_focused_track_lv", None)
        if prev_lv is not None and prev_lv is not lv and prev is not None:
            prev_controls = list(getattr(prev_lv, "controls", ()))
            if 0 <= prev < len(prev_controls):
                apply_region_focus(
                    prev_controls[prev],
                    False,
                    base_color=ft.Colors.TRANSPARENT,
                    base_width=1.0,
                    ring_color=ACCENT,
                    inset=True,
                    update=True,
                )
        ui._focused_track_idx = idx
        ui._focused_track_lv = lv
        for target_idx in {prev, idx}:
            if target_idx is None or not (0 <= target_idx < len(controls)):
                continue
            row = controls[target_idx]
            focused = target_idx == idx
            apply_region_focus(
                row,
                focused,
                base_color=ft.Colors.TRANSPARENT,
                base_width=1.0,
                ring_color=ACCENT,
                inset=True,
                update=True,
            )

    def _toggle_track_at(idx: int) -> None:
        tracks = ui.state.display_tracks
        if 0 <= idx < len(tracks):
            ui.state.toggle_track(tracks[idx].id)

    def _focus_queue_row(idx: int | None) -> None:
        pq = getattr(ui, "player_queue", None)
        lv = getattr(pq, "_list_view", None) if pq is not None else None
        controls = list(getattr(lv, "controls", ())) if lv is not None else []
        prev = getattr(ui, "_focused_queue_idx", None)
        ui._focused_queue_idx = idx
        for target_idx in {prev, idx}:
            if target_idx is None or not (0 <= target_idx < len(controls)):
                continue
            row = controls[target_idx]
            if not isinstance(row, ft.Container):
                continue
            apply_region_focus(
                row,
                target_idx == idx,
                base_color=BORDER_ROW,
                base_width=0.6,
                ring_color=ACCENT,
                inset=True,
                update=True,
            )

    ui._focus_regions.register(
        FocusRegion(
            name="rail",
            item_count=lambda: len(getattr(ui, "_rail_item_refs", ())),
            on_focus=lambda idx: (
                ui._set_rail_focus(idx, update=True)
                if hasattr(ui, "_set_rail_focus")
                else None
            ),
            on_activate=_activate_rail,
            is_active=lambda: bool(getattr(ui, "_rail_item_refs", None)),
            default_index=_rail_default_idx,
            wrap=True,
        )
    )
    ui._focus_regions.register(
        FocusRegion(
            name="tracks",
            item_count=lambda: len(getattr(_active_track_list_view(), "controls", ())),
            on_focus=_focus_track_row,
            on_select=_toggle_track_at,
            on_activate=_toggle_track_at,
            on_select_all=lambda: ui.state.toggle_select_all_scope("visible"),
            is_active=lambda: (
                getattr(ui, "_current_module", 0) == 0
                and bool(getattr(_active_track_list_view(), "controls", ()))
            ),
        )
    )
    ui._focus_regions.register(
        FocusRegion(
            name="queue",
            item_count=lambda: len(
                getattr(getattr(getattr(ui, "player_bar", None), "queue", None), "tracks", ())
            ),
            on_focus=_focus_queue_row,
            on_activate=lambda idx: (
                ui.player_bar.select_queue_index(idx)
                if getattr(ui, "player_bar", None) is not None
                else None
            ),
            on_delete=lambda idx: (
                ui.player_bar.remove_queue_index(idx)
                if getattr(ui, "player_bar", None) is not None
                else None
            ),
            is_active=lambda: bool(
                getattr(getattr(ui, "player_queue", None), "is_open", False)
            ),
        )
    )

    def _focus_search() -> None:
        mod = getattr(ui, "_current_module", 0)
        target = None
        if mod == 1:
            lib = getattr(ui, "_panel_biblioteca", None)
            detail = getattr(lib, "_detail", None) if lib is not None else None
            src = detail if detail is not None else lib
            target = getattr(src, "_search_field", None) or getattr(src, "_search_input", None)
        elif mod == 0 and getattr(ui.state, "tracks", None):
            target = getattr(ui, "_search_field", None)
        else:
            if mod != SEARCH_MODULE_IDX and hasattr(ui, "_select_module"):
                ui._select_module(SEARCH_MODULE_IDX)
            sv = getattr(ui, "_panel_buscar", None)
            target = getattr(sv, "_search_field", None) if sv is not None else None
        if target is not None and hasattr(target, "focus"):
            try:
                import inspect as _inspect

                if _inspect.iscoroutinefunction(target.focus):
                    ui.page.run_task(target.focus)
                else:
                    target.focus()
            except Exception:
                pass

    def _close_overlay() -> None:
        from ui.components.context_menu import dismiss_context_menu

        if dismiss_context_menu(ui.page):
            return
        overlay = list(getattr(ui.page, "overlay", []) or [])
        active_meta = getattr(ui.page, "_metadata_editor_active", None)
        if active_meta is not None and active_meta not in overlay:
            overlay.append(active_meta)
        for ctrl in reversed(overlay):
            if isinstance(ctrl, ft.AlertDialog) and bool(getattr(ctrl, "open", False)):
                req_close = getattr(ctrl, "_on_request_close", None)
                if callable(req_close):
                    req_close()
                    return
        pb = getattr(ui, "player_bar", None)
        scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
        if scene is not None and (
            getattr(scene, "is_open", False) or getattr(scene, "visible", False)
        ):
            close_scene = getattr(pb, "close_now_playing_scene", None)
            if callable(close_scene):
                close_scene()
                return
        pq = getattr(ui, "player_queue", None)
        if pq is not None and getattr(pq, "is_open", False):
            pq.set_open(False)
            return
        mod = getattr(ui, "_current_module", 0)
        if mod == 1:
            lib = getattr(ui, "_panel_biblioteca", None)
            detail = getattr(lib, "_detail", None) if lib is not None else None
            src = detail if detail is not None else lib
            if src is not None and str(getattr(src, "_search_query", "") or "").strip():
                clear_fn = getattr(src, "_clear_search", None) or getattr(src, "clear_search", None)
                if callable(clear_fn):
                    clear_fn()
                    return
        elif mod == 0:
            sf = getattr(ui, "_search_field", None)
            if sf is not None and str(getattr(sf, "value", "") or "").strip():
                sf.value = ""
                try:
                    sf.update()
                except Exception:
                    pass
                from types import SimpleNamespace as _SimpleNamespace

                evt = _SimpleNamespace(control=sf)
                if hasattr(ui.page, "run_task"):
                    ui.page.run_task(ui._on_search_change, evt)
                else:
                    try:
                        asyncio.get_running_loop().create_task(ui._on_search_change(evt))
                    except RuntimeError:
                        ui.state.apply_search("")
                return
        ui._focus_regions.clear_focus()

    def _toggle_play() -> None:
        pb = getattr(ui, "player_bar", None)
        if pb is None:
            return
        fn = getattr(pb, "toggle_play_pause", None) or getattr(pb, "_on_play_pause_click", None)
        if callable(fn):
            fn()

    def _on_keyboard_event(e: ft.KeyboardEvent) -> None:
        mini = getattr(ui, "mini", None)
        if mini is not None and (mini.active or mini.transitioning):
            mini.handle_key(e)
            return
        in_input = is_editable_control(getattr(e, "control", None))
        key_norm = normalize_key(getattr(e, "key", ""))
        if (
            bool(getattr(e, "ctrl", False))
            and not bool(getattr(e, "alt", False))
            and not bool(getattr(e, "meta", False))
            and key_norm in {"1", "2", "3", "4", "5", "6"}
            and hasattr(ui, "_select_module")
        ):
            target_idx = MODULE_SHORTCUTS[int(key_norm) - 1]
            ui._select_module(target_idx)
            return
        if ui._focus_regions.handle_event(e, in_text_input=in_input):
            return
        pb = getattr(ui, "player_bar", None)
        pq = getattr(ui, "player_queue", None)
        handlers = {
            "close_overlay": _close_overlay,
            "play_pause": _toggle_play,
            "focus_search": _focus_search,
            "toggle_queue": pq.toggle if pq is not None else lambda: None,
            "mute": (getattr(pb, "_on_mute_click", None) or (lambda: None)),
            "prev_track": (getattr(pb, "_on_prev_click", None) or (lambda: None)),
            "next_track": (getattr(pb, "_on_next_click", None) or (lambda: None)),
            "toggle_rail": getattr(ui, "_toggle_rail", lambda: None),
            "toggle_mini": mini.request_toggle if mini is not None else lambda: None,
            "open_feedback": ui.open_feedback,
        }
        dispatch_key_event(e, handlers, in_text_input=in_input)

    ui._on_keyboard_event = _on_keyboard_event
    ui.page.on_keyboard_event = _on_keyboard_event
