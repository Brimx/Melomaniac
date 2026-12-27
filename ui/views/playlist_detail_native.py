"""ui/views/playlist_detail_native.py — Adaptador Android de NativeTrackList para PlaylistDetailView."""

from __future__ import annotations

import json
import logging
import os
from typing import Any

import flet as ft

from core.models import Track
from core.platform import is_android
from services import cover_cache, settings_store
from ui.components.surfaces import reserve_overlay
from ui.components.context_menu import show_context_menu
from ui.components.song_row import ITEM_H
from ui.components.surfaces import EXPLICIT_GLYPH, EXPLICIT_LETTER
from ui.components.widgets import safe_update
from ui.theme import tokens
from ui.theme.fonts import FONT_CJK, FONT_IBM, FONT_TEXT, FONT_TEXT_SEMI, mono_family
from ui.theme.icons import FONT_PHOSPHOR, FONT_PHOSPHOR_FILL, PIcons

log = logging.getLogger(__name__)


def can_use_native_track_list(page: Any) -> bool:
    """Devuelve True solo en Android cuando la extensión ``flet_track_list`` está disponible."""
    if not is_android(page):
        return False
    try:
        from flet_track_list import NativeTrackList  # noqa: F401

        return True
    except Exception:
        log.debug("flet_track_list no disponible; usando ft.ListView", exc_info=True)
        return False


def build_native_theme_tokens() -> dict[str, Any]:
    """Lee los tokens de color, fuente e iconos activos para sincronizar el tema con Dart."""
    return {
        "text_primary": tokens.TEXT_PRIMARY,
        "text_muted": tokens.TEXT_MUTED,
        "accent": tokens.ACCENT,
        "bg_hover": tokens.BG_HOVER,
        "bg_surface": tokens.BG_SURFACE,
        "skeleton_dark": tokens.SKELETON_DARK,
        "decor_line": tokens.DECOR_LINE,
        "border_row": tokens.BORDER_ROW,
        "border_light": tokens.BORDER_LIGHT,
        "overlay_14": tokens.OVERLAY_14,
        "seal_color": tokens.SEAL_COLOR,
        "paper_bg": tokens.PAPER_BG,
        "radius_sm": float(tokens.RADIUS_SM),
        "radius_sharp": float(tokens.RADIUS_SHARP),
        "font_title": FONT_TEXT_SEMI,
        "font_body": FONT_TEXT,
        "font_cyrillic": FONT_IBM,
        "font_cjk": FONT_CJK,
        "font_mono": mono_family("light"),
        "font_mono_bold": mono_family("bold"),
        "icon_font": FONT_PHOSPHOR,
        "icon_font_fill": FONT_PHOSPHOR_FILL,
        "icon_download": PIcons.DOWNLOAD_SIMPLE,
        "icon_check": PIcons.CHECK_CIRCLE,
        "icon_dots": PIcons.DOTS_THREE_VERTICAL,
        "icon_note": PIcons.MUSIC_NOTES,
        "explicit_style": settings_store.get_explicit_badge_style(),
        "explicit_glyph": EXPLICIT_GLYPH,
        "explicit_letter": EXPLICIT_LETTER,
    }


def materialize_native_thumbs(tracks: list[Track]) -> dict[int, tuple[str, str]]:
    """Resuelve rutas locales en disco / URLs remotas fuera del hilo de UI.

    Pensado para ejecutarse con ``asyncio.to_thread`` antes de renderizar:
    convierte ``data:image/...`` a archivos deduplicados en ``cover_cache/thumbs/``
    (almacenamiento privado de la app) para que Flutter use ``Image.file`` con
    0 KB de base64 sobre el puente.
    """
    resolved: dict[int, tuple[str, str]] = {}
    for tr in tracks:
        img = str(getattr(tr, "img_url", "") or "").strip()
        if not img:
            resolved[id(tr)] = ("", "")
            continue
        resolved[id(tr)] = cover_cache.resolve_native_thumb(img)
    return resolved


def build_native_items(
    tracks: list[Track],
    has_file_map: dict[int, bool],
    thumb_map: dict[int, tuple[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """Serializa las pistas a dicts compactos (~120 B/fila) para ``NativeTrackList``."""
    thumbs = thumb_map or {}
    items: list[dict[str, Any]] = []
    for tr in tracks:
        tid = id(tr)
        f_path, r_url = thumbs.get(tid, ("", ""))
        if not f_path and not r_url:
            raw_img = str(getattr(tr, "img_url", "") or "").strip()
            if raw_img.startswith(("http://", "https://")):
                r_url = raw_img
            elif raw_img.startswith("data:image/"):
                f_path = cover_cache.ensure_local_thumb_file(raw_img)
        items.append(
            {
                "id": str(tid),
                "t": str(tr.name or ""),
                "a": str(tr.artist or ""),
                "d": str(tr.duration or ""),
                "e": bool(tr.is_explicit),
                "f": f_path,
                "u": r_url,
                "h": bool(has_file_map.get(tid, False)),
            }
        )
    return items


def _parse_event_data(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            return {}
    return {}


def _resolve_event_track(view, e: Any) -> tuple[Track | None, int, dict[str, Any]]:
    data = _parse_event_data(getattr(e, "data", None))
    tracks = getattr(view, "_native_tracks", None) or []
    idx_raw = data.get("index")
    try:
        idx = int(idx_raw)
    except (TypeError, ValueError):
        idx = -1
    if 0 <= idx < len(tracks):
        return tracks[idx], idx + 1, data
    target_id = str(data.get("id", "") or "")
    if target_id:
        for i, tr in enumerate(tracks):
            if str(id(tr)) == target_id:
                return tr, i + 1, data
    return None, 0, data


def create_native_track_list(view) -> ft.Control | None:
    """Instancia ``NativeTrackList`` conectado a los handlers de ``PlaylistDetailView``."""
    if not can_use_native_track_list(getattr(view, "_page_ref", None)):
        return None
    from flet_track_list import NativeTrackList

    def _on_tap(e) -> None:
        tr, pos, _data = _resolve_event_track(view, e)
        if tr is None:
            return
        if view._selection_mode:
            view.toggle_track_selection(tr)
            return
        view._play_single_track(tr, pos)

    def _on_long_press(e) -> None:
        tr, pos, data = _resolve_event_track(view, e)
        if tr is None:
            return
        show_context_menu(
            view._page_ref,
            lambda t_ref=tr, i_ref=pos: view._track_context_actions(t_ref, i_ref, None),
            title=tr.name,
            x=data.get("x"),
            y=data.get("y"),
        )

    def _on_action(e) -> None:
        tr, pos, _data = _resolve_event_track(view, e)
        if tr is None:
            return
        cached = view._has_file_by_id.get(id(tr))
        has_local = bool(cached) if cached is not None else bool(tr.source_path and os.path.isfile(tr.source_path))
        if has_local:
            view._play_single_track(tr, pos)
        else:
            view._download_single_track(tr, None)

    def _on_menu(e) -> None:
        tr, pos, data = _resolve_event_track(view, e)
        if tr is None:
            return
        show_context_menu(
            view._page_ref,
            lambda t_ref=tr, i_ref=pos: view._track_context_actions(t_ref, i_ref, None),
            title=tr.name,
            x=data.get("x"),
            y=data.get("y"),
        )

    native = NativeTrackList(
        header=None,
        sub_header=None,
        items=[],
        theme=build_native_theme_tokens(),
        item_extent=float(ITEM_H),
        cache_extent=float(ITEM_H * 8),
        bottom_padding=16.0,
        expand=True,
        on_row_tap=_on_tap,
        on_row_long_press=_on_long_press,
        on_row_action=_on_action,
        on_row_menu=_on_menu,
    )
    reserve_overlay(native, view._page_ref)
    return native


def sync_native_state(view, *, update_ui: bool = True) -> bool:
    """Sincroniza estado de selección y descargas con ``NativeTrackList`` sin reenviar ``items``."""
    nl = getattr(view, "_native_list", None)
    if nl is None:
        return False
    nl.selection_mode = bool(view._selection_mode)
    nl.selected_ids = [str(tid) for tid in view._selected_ids]
    nl.downloading_ids = [str(tid) for tid in getattr(view, "_downloading_track_ids", set())]
    nl.downloaded_ids = [
        str(tid) for tid, ok in getattr(view, "_has_file_by_id", {}).items() if ok
    ]
    nl.theme = build_native_theme_tokens()
    if update_ui:
        safe_update(nl)
    return True
