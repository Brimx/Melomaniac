"""ui/views/config_preferences.py — Preferencias de reproducción, descargas y apariencia."""

from __future__ import annotations

import os
from typing import Any, Callable

import flet as ft

from core.i18n import t
from services import settings_store
from ui.components.widgets import notify, safe_update
from ui.theme.tokens import ACCENT, ACCENT_HALO, BG_INSET, BORDER_CONTROL, TEXT_MUTED, TEXT_PRIMARY


def _sync_rows(view) -> None:
    from ui.views.config_sections import sync_dependent_rows

    sync_dependent_rows(view)


def _persist_bool(view, setter: Callable[[bool], None], value: Any) -> None:
    setter(bool(value))
    view._changed()


def _on_discord_presence_change(view, e=None) -> None:
    enabled = bool(e.control.value)
    settings_store.set_discord_presence(enabled)
    if view.player_bar is not None:
        view.player_bar.set_discord_presence(enabled)
    view._changed()


def _on_lyrics_provider_change(view, e=None) -> None:
    sel = list(getattr(e.control, "selected", None) or [])
    if sel:
        settings_store.set_lyrics_provider(str(sel[0]))
        view._changed()


def _on_volume_sliding(view, e=None) -> None:
    frac = max(0.0, min(1.0, float(getattr(e.control, "value", 0) or 0)))
    pct = int(round(frac * 100))
    if view._vol_label is not None:
        view._vol_label.value = f"{pct} %"
        safe_update(view._vol_label)
    pb = view._find_player_bar()
    if pb is not None:
        try:
            pb.set_volume_level(frac, persist=False)
        except Exception:
            pass


def _on_volume_commit(view, e=None) -> None:
    frac = max(0.0, min(1.0, float(getattr(e.control, "value", 0) or 0)))
    pct = int(round(frac * 100))
    if view._vol_label is not None:
        view._vol_label.value = f"{pct} %"
        safe_update(view._vol_label)
    pb = view._find_player_bar()
    if pb is not None:
        try:
            pb.set_volume_level(frac, persist=True)
        except Exception:
            pass
    settings_store.set_volume(frac)
    view._changed()


def _on_format_change(view, e=None) -> None:
    settings_store.set_download_format(str(getattr(e.control, "value", "") or ""))
    view._changed()


def _on_embed_lyrics_change(view, e=None) -> None:
    enabled = bool(getattr(e.control, "value", False))
    settings_store.set_lyrics_embed_tags(enabled)
    view._changed()


def _on_lyrics_mp4_mode_change(view, e=None) -> None:
    settings_store.set_lyrics_mp4_mode(str(getattr(e.control, "value", "") or ""))
    view._changed()


def _on_fade_change(view, e=None) -> None:
    try:
        sec = int(getattr(e.control, "value", 0) or 0)
    except (TypeError, ValueError):
        sec = 0
    settings_store.set_fade_seconds(sec)
    view._changed()


def _open_audio_effects(view) -> None:
    pb = view._find_player_bar()
    if pb is not None and callable(getattr(pb, "open_audio_effects_dialog", None)):
        pb.open_audio_effects_dialog()


async def _on_pick_dir(view, e=None) -> None:
    try:
        current = view._download_dir
        path = await view._picker.get_directory_path(
            dialog_title=t("config.downloads.dest.picker_title"),
            initial_directory=current if os.path.isdir(current) else None,
        )
    except Exception as exc:  # noqa: BLE001
        notify(view._page_ref, t("config.common.picker_error", error=exc), kind="error")
        return
    if path:
        settings_store.set_download_dir(path)
        view._sync_visible_controls()
        safe_update(view)
        view._changed()


def _on_reset_dir(view, e=None) -> None:
    settings_store.set_download_dir("")
    view._sync_visible_controls()
    safe_update(view)
    view._changed()


def _on_library_sort_change(view, e=None) -> None:
    settings_store.set_library_sort_order(str(getattr(e.control, "value", "") or ""))
    view._changed()


def _on_texture_change(view, e) -> None:
    val = str(e.control.value or "sei")
    settings_store.set_bg_texture(val)
    if view._texture_intensity_seg is not None:
        view._texture_intensity_seg.disabled = val == "none"
        safe_update(view._texture_intensity_seg)
    _sync_rows(view)
    view._changed()


def _on_texture_intensity_change(view, e) -> None:
    if getattr(e.control, "disabled", False) or settings_store.get_bg_texture() == "none":
        return
    if e.control.selected:
        settings_store.set_bg_texture_intensity(next(iter(e.control.selected)))
        view._changed()


def _on_scene_blur_change(view, e=None) -> None:
    val = bool(getattr(e.control, "value", True)) if e is not None else True
    settings_store.set_scene_blur_bg(val)
    view._changed()


def _on_flow_mix_change(view, e) -> None:
    if e.control.selected:
        settings_store.set_flow_mix(next(iter(e.control.selected)))
        view._changed()


def _on_home_releases_change(view, e=None) -> None:
    val = bool(getattr(e.control, "value", True)) if e is not None else True
    settings_store.set_home_show_releases(val)
    view._changed()


def _on_explicit_badge_change(view, e) -> None:
    raw = getattr(e.control, "value", None)
    if not raw and getattr(e.control, "selected", None):
        raw = next(iter(e.control.selected), "hanko")
    settings_store.set_explicit_badge_style(str(raw or "hanko"))
    view._changed()


def _on_language_change(view, e) -> None:
    raw = getattr(e.control, "value", None)
    if not raw and getattr(e.control, "selected", None):
        raw = next(iter(e.control.selected), "auto")
    settings_store.set_language(str(raw or "auto"))
    lang = settings_store.get_language()
    notify(
        view._page_ref,
        t("config.appearance.language.restart_notice", language=t(f"config.appearance.language.{lang}")),
    )
    view._changed()


def _on_theme_change(view, e=None, *, theme_id: str | None = None) -> None:
    val = str(
        theme_id
        if theme_id is not None
        else (getattr(e.control, "value", "sala") if e is not None else "sala")
    ).strip().lower() or "sala"
    view._selected_theme_id = val
    for tid, tile in view._theme_tiles.items():
        sel = tid == val
        tile.bgcolor = ACCENT_HALO if sel else BG_INSET
        if tile.data is not None:
            tile.data.color = TEXT_PRIMARY if sel else TEXT_MUTED
        tile.border = ft.Border.all(
            1.5 if sel else 0.8,
            ACCENT if sel else BORDER_CONTROL,
        )
        ind = view._theme_indicators.get(tid)
        if ind is not None:
            ind_box, ind_dot = ind
            ind_box.border = ft.Border.all(1.2, ACCENT if sel else BORDER_CONTROL)
            ind_dot.bgcolor = ACCENT if sel else ft.Colors.TRANSPARENT
    safe_update(view._theme_grid)


def _on_apply_theme(view, e=None) -> None:
    from ui.theme.tokens import reload_theme_live
    from ui.views.config_sections import theme_label

    val = (view._selected_theme_id or settings_store.get_theme() or "sala").strip().lower()
    settings_store.set_theme(val)
    resolved = reload_theme_live(view._page_ref, val)
    view._selected_theme_id = val
    view._rebuild_shell_layout()
    view._rebuild_active_section()
    safe_update(view)
    safe_update(view._page_ref)
    name = theme_label(resolved)
    notify(view._page_ref, t("config.appearance.theme.notify_applied", name=name))
    view._changed()


def _on_radius_preset_change(view, e) -> None:
    from ui.theme.tokens import reload_appearance_live

    raw = getattr(e.control, "value", None)
    if not raw and getattr(e.control, "selected", None):
        raw = next(iter(e.control.selected), "neo_ukiyo")
    val = str(raw or "neo_ukiyo").strip().lower()
    settings_store.set_ui_radius_preset(val)
    reload_appearance_live(view._page_ref, radius_preset=val, update=False)
    view._changed(visual_only=True)


def _on_surface_style_change(view, e) -> None:
    from ui.theme.tokens import reload_appearance_live

    raw = getattr(e.control, "value", None)
    if not raw and getattr(e.control, "selected", None):
        raw = next(iter(e.control.selected), "docked")
    val = str(raw or "docked").strip().lower()
    settings_store.set_ui_surface_style(val)
    reload_appearance_live(view._page_ref, surface_style=val, update=False)
    _sync_rows(view)
    view._changed(visual_only=True)


def _on_glass_effect_change(view, e=None) -> None:
    from ui.theme.tokens import reload_appearance_live

    val = bool(getattr(e.control, "value", False)) if e is not None else False
    settings_store.set_ui_glass_effect(val)
    reload_appearance_live(view._page_ref, glass_effect=val, update=False)
    if getattr(view, "_glass_grain_seg", None) is not None:
        view._glass_grain_seg.disabled = not val
    _sync_rows(view)
    view._changed(visual_only=True)


def _on_glass_grain_change(view, e) -> None:
    from ui.theme.tokens import reload_appearance_live

    if getattr(e.control, "disabled", False) or not settings_store.get_ui_glass_effect():
        return
    raw = getattr(e.control, "value", None)
    if not raw and getattr(e.control, "selected", None):
        raw = next(iter(e.control.selected), "none")
    val = str(raw or "none").strip().lower()
    settings_store.set_ui_glass_grain(val)
    reload_appearance_live(view._page_ref, glass_grain=val, update=False)
    view._changed(visual_only=True)


def _on_queue_overlay_change(view, e=None) -> None:
    val = bool(getattr(e.control, "value", False)) if e is not None else False
    settings_store.set_ui_queue_overlay(val)
    view._changed(visual_only=True)


def _on_mobile_dock_change(view, e=None) -> None:
    settings_store.set_mobile_dock_joined(bool(getattr(e.control, "value", False)))
    view._changed(visual_only=True)


def _on_mobile_compact_scroll_change(view, e=None) -> None:
    enabled = bool(getattr(e.control, "value", True)) if e is not None else True
    settings_store.set_mobile_compact_nav_on_scroll(enabled)
    view._changed(visual_only=True)


def _on_enhanced_focus_change(view, e=None) -> None:
    from ui.components.widgets import apply_accessibility_theme

    val = bool(getattr(e.control, "value", False))
    settings_store.set_enhanced_focus(val)
    apply_accessibility_theme(view._page_ref)
    notify(
        view._page_ref,
        t("config.accessibility.focus.notify_on") if val else t("config.accessibility.focus.notify_off"),
    )
    view._changed()


def _on_high_contrast_change(view, e=None) -> None:
    from ui.theme.tokens import reload_appearance_live

    val = bool(getattr(e.control, "value", False))
    settings_store.set_high_contrast(val)
    reload_appearance_live(view._page_ref, high_contrast=val, update=False)
    notify(
        view._page_ref,
        t("config.accessibility.contrast.notify_on") if val else t("config.accessibility.contrast.notify_off"),
    )
    view._changed(visual_only=True)


def _on_ui_scale_change(view, e=None) -> None:
    from ui.components.widgets import apply_accessibility_theme

    raw = getattr(e.control, "value", "100") if e is not None else "100"
    try:
        scale = int(raw or 100)
    except (TypeError, ValueError):
        scale = 100
    settings_store.set_ui_scale(scale)
    apply_accessibility_theme(view._page_ref)
    notify(view._page_ref, t("config.accessibility.scale.notify_ui", scale=settings_store.get_ui_scale()))
    view._changed()


def _on_font_scale_change(view, e=None) -> None:
    from ui.components.widgets import apply_accessibility_theme

    raw = getattr(e.control, "value", "100") if e is not None else "100"
    try:
        scale = int(raw or 100)
    except (TypeError, ValueError):
        scale = 100
    settings_store.set_font_scale(scale)
    apply_accessibility_theme(view._page_ref)
    notify(view._page_ref, t("config.accessibility.scale.notify_font", scale=settings_store.get_font_scale()))
    view._changed()
