"""
ui/dialogs/metadata_editor.py — Diálogo del Editor de Metadatos (Mutagen)
═══════════════════════════════════════════════════════════════════════════
Permite inspeccionar y editar etiquetas de audio, portada incrustada y letra
(embebida y/o sidecar ``.lrc``) de una pista con archivo local en disco.
Todas las operaciones de disco y red se ejecutan en ``asyncio.to_thread``.
"""

from __future__ import annotations

import asyncio
import base64
import os
from pathlib import Path
from typing import Any, Callable

import flet as ft

from core.i18n import t, tn
from core.models import Track
from engine.covers import normalize_cover
from engine.normalizer import normalize_isrc
from services import settings_store
from services.lyrics import (
    LyricsResult,
    fetch_lyrics,
    load_local_lyrics,
    lrc_path_for_audio,
    parse_lrc,
    save_lrc_file,
)
from ui.components.widgets import (
    _ghost_btn,
    app_dialog,
    app_switch,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    set_button_text,
    show_dialog,
    spawn_task,
)
from ui.theme.fonts import FONT_HEADLINE, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    ERROR_COL,
    FS_BODY,
    FS_META,
    FS_SM,
    ON_ACCENT,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

_DIALOG_WIDTH = 620
_COVER_SIZE = 88

_META_KEYS: tuple[str, ...] = (
    "title",
    "artist",
    "album",
    "album_artist",
    "date",
    "track_number",
    "genre",
    "isrc",
)

_TAB_DEFS: tuple[tuple[str, str], ...] = (
    ("metadata", "dialogs.metadata.tab_metadata"),
    ("lyrics", "dialogs.metadata.tab_lyrics"),
)


def _set_page_attr(page: ft.Page, name: str, value: Any) -> None:
    try:
        setattr(page, name, value)
    except Exception:
        pass


def _bytes_to_data_uri(data: bytes) -> str:
    if not data:
        return ""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        mime = "image/webp"
    else:
        mime = "image/jpeg"
    encoded = base64.b64encode(data).decode("ascii")
    return f"data:{mime};base64,{encoded}"


def _build_cover_preview(data: bytes | None) -> ft.Control:
    if data:
        uri = _bytes_to_data_uri(data)
        if uri:
            return ft.Image(
                src=uri,
                width=_COVER_SIZE,
                height=_COVER_SIZE,
                fit=ft.BoxFit.COVER,
                gapless_playback=True,
                cache_width=_COVER_SIZE * 2,
                cache_height=_COVER_SIZE * 2,
                filter_quality=ft.FilterQuality.MEDIUM,
                error_content=app_icon(PIcons.MUSIC_NOTE, size=28, color=TEXT_MUTED),
            )
    return app_icon(PIcons.MUSIC_NOTE, size=28, color=TEXT_MUTED)


def _format_stream_info(info: dict[str, Any] | None, path: str) -> str:
    if not isinstance(info, dict):
        ext = Path(path).suffix.lstrip(".").upper()
        return ext or t("dialogs.metadata.local_audio")
    parts: list[str] = []
    container = str(info.get("container") or info.get("codec") or "").strip().upper()
    if not container:
        container = Path(path).suffix.lstrip(".").upper()
    if container:
        parts.append(container)
    bitrate = info.get("bitrate_kbps")
    if isinstance(bitrate, (int, float)) and bitrate > 0:
        parts.append(f"{int(round(bitrate))} kbps")
    sample_rate = info.get("sample_rate")
    if isinstance(sample_rate, (int, float)) and sample_rate > 0:
        khz = float(sample_rate) / 1000.0
        khz_str = f"{int(khz)}" if khz.is_integer() else f"{khz:.1f}"
        parts.append(f"{khz_str} kHz")
    return " · ".join(parts) if parts else t("dialogs.metadata.local_audio")


def _parse_track_number_int(raw: str) -> int:
    text = str(raw or "").strip()
    if not text:
        return 0
    head = text.split("/", 1)[0].strip()
    try:
        val = int(head)
        return val if val >= 0 else 0
    except ValueError:
        return 0


def _source_badge_label(source: str) -> str:
    key = {
        "embedded": "dialogs.metadata.source_embedded",
        "local_lrc": "dialogs.metadata.source_local_lrc",
        "lrclib": "dialogs.metadata.source_lrclib",
        "cache": "dialogs.metadata.source_cache",
    }.get(source, "dialogs.metadata.source_none")
    return t(key)


def open_metadata_editor_dialog(
    page: ft.Page,
    track: Track,
    *,
    audio_path: str | None = None,
    on_saved: Callable[[Track], None] | None = None,
    service: Any = None,
) -> ft.AlertDialog | None:
    """Abre el diálogo modal de edición de metadatos para ``track``."""
    del service  # reservado para futuras integraciones de búsqueda

    active_dlg = getattr(page, "_metadata_editor_active", None)
    if active_dlg is not None and bool(getattr(active_dlg, "open", False)):
        return active_dlg

    audio_path = str(audio_path or track.source_path or "").strip()
    if not audio_path:
        notify(page, t("dialogs.metadata.no_local_file"), kind="error")
        return None

    file_name = Path(audio_path).name or audio_path

    # ── Estado interno mutable del diálogo ──────────────────────────────
    state: dict[str, Any] = {
        "loading": True,
        "saving": False,
        "busy_cover": False,
        "busy_lyrics": False,
        "writable": False,
        "file_exists": False,
        "closed": False,
        "confirm_discard": False,
        "active_tab": "metadata",
        "initial_meta": {k: "" for k in _META_KEYS},
        "initial_lyrics": "",
        "initial_save_lrc": False,
        "had_initial_lyrics": False,
        "had_lrc_file": False,
        "lyrics_revision": 0,
        "container": Path(audio_path).suffix.lower().lstrip("."),
        "cover_bytes": None,
        "pending_cover": None,
        "cover_dirty": False,
        "duration_ms": int(getattr(track, "duration_ms", 0) or 0),
        "lyrics_source": "",
    }

    # ── Cabecera fija: portada + archivo + línea técnica + botones ─────
    cover_box = ft.Container(
        width=_COVER_SIZE,
        height=_COVER_SIZE,
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        alignment=ft.Alignment.CENTER,
        content=_build_cover_preview(None),
    )

    filename_text = app_text(
        file_name,
        size=FS_BODY,
        color=TEXT_PRIMARY,
        font_family=FONT_HEADLINE,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
        tooltip=audio_path,
    )
    stream_info_text = app_text(
        t("dialogs.metadata.reading_file_info"),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )

    # ── Banner de estado (solo lectura / errores / progreso) ───────────
    # Row normal (sin wrap=True): los mensajes usan expand=True y un Wrap
    # de Flutter rechaza hijos Expanded pintando ErrorWidget en release.
    status_row = ft.Row(
        controls=[],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    status_box = ft.Container(
        visible=False,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=status_row,
    )

    def _set_status(kind: str, message: str) -> None:
        if kind == "loading":
            border_col = BORDER_CONTROL
            status_row.controls = [
                ft.ProgressRing(width=14, height=14, stroke_width=2, color=ACCENT),
                app_text(message, size=FS_SM, color=TEXT_PRIMARY, expand=True),
            ]
        elif kind == "warning":
            border_col = WARNING
            status_row.controls = [
                app_icon(PIcons.WARNING, size=16, color=WARNING),
                app_text(message, size=FS_SM, color=WARNING, expand=True),
            ]
        elif kind == "error":
            border_col = ERROR_COL
            status_row.controls = [
                app_icon(PIcons.WARNING_CIRCLE, size=16, color=ERROR_COL),
                app_text(message, size=FS_SM, color=ERROR_COL, expand=True),
            ]
        elif kind == "success":
            border_col = SUCCESS
            status_row.controls = [
                app_icon(PIcons.CHECK_CIRCLE, size=16, color=SUCCESS),
                app_text(message, size=FS_SM, color=SUCCESS, expand=True),
            ]
        else:
            status_box.visible = False
            safe_update(status_box)
            return
        status_box.border = ft.Border.all(1, border_col)
        status_box.visible = True
        safe_update(status_box)

    # ── Pestaña 1: Metadatos ───────────────────────────────────────────
    title_field = app_text_field(
        label=t("dialogs.metadata.field_title"),
        value=str(getattr(track, "name", "") or ""),
        expand=True,
        autofocus=True,
    )
    artist_field = app_text_field(
        label=t("dialogs.metadata.field_artist"),
        value=str(getattr(track, "artist", "") or ""),
        expand=True,
    )
    album_field = app_text_field(
        label=t("dialogs.metadata.field_album"),
        value=str(getattr(track, "album", "") or ""),
        expand=True,
    )
    album_artist_field = app_text_field(
        label=t("dialogs.metadata.field_album_artist"),
        value=str(getattr(track, "album_artist", "") or ""),
        expand=True,
    )
    genre_field = app_text_field(
        label=t("dialogs.metadata.field_genre"),
        value=str(getattr(track, "genre", "") or ""),
        expand=True,
    )
    year_field = app_text_field(
        label=t("dialogs.metadata.field_year"),
        value=str(getattr(track, "release_date", "") or ""),
        expand=1,
    )
    track_num_field = app_text_field(
        label=t("dialogs.metadata.field_track_number"),
        value=str(getattr(track, "track_number", "") or "") if getattr(track, "track_number", 0) else "",
        expand=1,
    )
    isrc_field = app_text_field(
        label=t("dialogs.metadata.field_isrc"),
        value=str(getattr(track, "isrc", "") or ""),
        expand=2,
        text_style=ft.TextStyle(
            font_family=mono_family("regular"),
            color=TEXT_PRIMARY,
            size=FS_SM,
        ),
    )

    meta_fields: dict[str, ft.TextField] = {
        "title": title_field,
        "artist": artist_field,
        "album": album_field,
        "album_artist": album_artist_field,
        "genre": genre_field,
        "date": year_field,
        "track_number": track_num_field,
        "isrc": isrc_field,
    }

    def _on_quick_clean(_e: Any = None) -> None:
        if state["saving"] or state["loading"]:
            return
        from engine.tag_repair import propose_metadata_repair

        current_meta = {k: str(f.value or "").strip() for k, f in meta_fields.items()}
        prop = propose_metadata_repair(
            current_meta,
            filename=file_name,
            path=audio_path,
        )
        if not prop.has_changes:
            _set_status("info", t("dialogs.tag_repair.none_found"))
            return
        for field_name in prop.changed_fields:
            ctrl = meta_fields.get(field_name)
            if ctrl is not None:
                ctrl.value = prop.after[field_name]
                safe_update(ctrl)
        _on_form_change()
        _set_status("info", t("dialogs.metadata.cleaned_preview_notice"))

    clean_btn = _ghost_btn(
        t("dialogs.metadata.clean_btn"),
        PIcons.SPARKLE,
        _on_quick_clean,
        height=30,
    )

    metadata_pane = ft.Column(
        controls=[
            ft.Row(controls=[title_field], spacing=SPACE_2),
            ft.Row(controls=[artist_field, album_field], spacing=SPACE_2),
            ft.Row(controls=[album_artist_field, genre_field], spacing=SPACE_2),
            ft.Row(controls=[year_field, track_num_field, isrc_field], spacing=SPACE_2),
            ft.Row(controls=[clean_btn], alignment=ft.MainAxisAlignment.END),
        ],
        spacing=SPACE_3,
        tight=True,
        visible=True,
    )

    # ── Pestaña 2: Letra ───────────────────────────────────────────────
    lyrics_source_text = app_text(
        t("dialogs.metadata.source_none"),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
    )
    lyrics_source_badge = ft.Container(
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
        content=lyrics_source_text,
    )

    default_save_lrc = bool(
        getattr(settings_store, "get_lyrics_save_lrc", lambda: False)()
    )
    save_lrc_switch = app_switch(
        value=default_save_lrc,
        label=t("dialogs.metadata.save_lrc_label"),
    )

    lyrics_field = app_text_field(
        label=t("dialogs.metadata.lyrics_label"),
        hint_text=t("dialogs.metadata.lyrics_hint"),
        multiline=True,
        min_lines=10,
        max_lines=14,
    )

    lyrics_helper_text = app_text(
        t("dialogs.metadata.loading_lyrics"),
        size=FS_META,
        color=TEXT_MUTED,
    )

    # ── Helpers de estado, validación y dirty tracking ─────────────────
    def _current_meta_values() -> dict[str, str]:
        return {k: str(field.value or "").strip() for k, field in meta_fields.items()}

    def _validate_field(field: ft.TextField, message: str | None) -> bool:
        if field.error != message:
            field.error = message
            safe_update(field)
        return message is None

    def _is_isrc_valid() -> bool:
        raw = str(isrc_field.value or "").strip()
        message = t("dialogs.metadata.invalid_isrc") if raw and normalize_isrc(raw) is None else None
        return _validate_field(isrc_field, message)

    def _is_track_number_valid() -> bool:
        from engine.audio_metadata import parse_track_number_pair

        raw = str(track_num_field.value or "").strip()
        message = (
            t("dialogs.metadata.invalid_track_number")
            if raw and parse_track_number_pair(raw) is None
            else None
        )
        return _validate_field(track_num_field, message)

    def _is_dirty() -> bool:
        if state["loading"]:
            return False
        cur_meta = _current_meta_values()
        if any(cur_meta[k] != state["initial_meta"].get(k, "") for k in _META_KEYS):
            return True
        if state["cover_dirty"]:
            return True
        cur_lyrics = str(lyrics_field.value or "")
        if cur_lyrics != state["initial_lyrics"]:
            return True
        if bool(save_lrc_switch.value) != bool(state["initial_save_lrc"]) and (
            cur_lyrics.strip() or state["had_lrc_file"]
        ):
            return True
        return False

    def _update_lyrics_helper(*, update_ui: bool = True) -> None:
        raw = str(lyrics_field.value or "")
        stripped = raw.strip()
        is_m4a = state["container"] in ("m4a", "mp4", "m4b", "m4p")
        mp4_mode = str(
            getattr(settings_store, "get_lyrics_mp4_mode", lambda: "lrc")() or "lrc"
        ).strip().lower()
        want_lrc = bool(save_lrc_switch.value)
        had_lrc = bool(state["had_lrc_file"])
        if want_lrc:
            suffix = t("dialogs.metadata.lrc_suffix_save")
        elif had_lrc:
            suffix = t("dialogs.metadata.lrc_suffix_remove")
        else:
            suffix = ""

        if not stripped:
            if state["had_initial_lyrics"] or had_lrc:
                msg = (
                    t("dialogs.metadata.empty_lyrics_delete_with_lrc")
                    if had_lrc
                    else t("dialogs.metadata.empty_lyrics_delete")
                )
            else:
                msg = t("dialogs.metadata.empty_lyrics_hint")
        else:
            lines = parse_lrc(raw)
            if lines:
                if is_m4a and mp4_mode == "plain":
                    lrc_suffix = (
                        t("dialogs.metadata.lrc_suffix_keep_times")
                        if want_lrc
                        else suffix
                    )
                    msg = tn(
                        "dialogs.metadata.lrc_m4a_plain.one",
                        "dialogs.metadata.lrc_m4a_plain.other",
                        len(lines),
                        suffix=lrc_suffix,
                    )
                elif is_m4a:
                    msg = tn(
                        "dialogs.metadata.lrc_m4a_synced.one",
                        "dialogs.metadata.lrc_m4a_synced.other",
                        len(lines),
                        suffix=suffix,
                    )
                else:
                    msg = tn(
                        "dialogs.metadata.lrc_synced.one",
                        "dialogs.metadata.lrc_synced.other",
                        len(lines),
                        suffix=suffix,
                    )
            else:
                msg = t("dialogs.metadata.lrc_plain_text", suffix=suffix)
        lyrics_helper_text.value = msg
        if update_ui:
            safe_update(lyrics_helper_text)

    def _sync_save_button(*, update_ui: bool = True) -> None:
        isrc_ok = _is_isrc_valid()
        tn_ok = _is_track_number_valid()
        dirty = _is_dirty()
        can_save = (
            not state["loading"]
            and not state["saving"]
            and state["file_exists"]
            and state["writable"]
            and isrc_ok
            and tn_ok
            and dirty
        )
        save_btn.disabled = not can_save
        if not dirty and state["confirm_discard"]:
            _set_confirm_discard(False, update_ui=update_ui)
        if update_ui:
            safe_update(save_btn)

    def _on_form_change(_e: Any = None) -> None:
        _sync_save_button(update_ui=True)

    def _on_lyrics_change(_e: Any = None) -> None:
        state["lyrics_revision"] += 1
        _update_lyrics_helper(update_ui=True)
        _sync_save_button(update_ui=True)

    def _on_lrc_switch_change(_e: Any = None) -> None:
        _update_lyrics_helper(update_ui=True)
        _sync_save_button(update_ui=True)

    for fld in meta_fields.values():
        fld.on_change = _on_form_change
    lyrics_field.on_change = _on_lyrics_change
    save_lrc_switch._on_change = _on_lrc_switch_change

    # ── Acciones de portada (Cambiar / Recargar) ───────────────────────
    def _on_pick_cover(_e: Any) -> None:
        if state["loading"] or state["saving"] or state["busy_cover"]:
            return
        state["busy_cover"] = True
        change_cover_btn.disabled = True
        reload_cover_btn.disabled = True
        safe_update(change_cover_btn)
        safe_update(reload_cover_btn)

        async def _pick() -> None:
            try:
                picker = ft.FilePicker()
                files = await picker.pick_files(
                    dialog_title=t("dialogs.metadata.pick_cover_title"),
                    file_type=ft.FilePickerFileType.CUSTOM,
                    allowed_extensions=["jpg", "jpeg", "png", "webp"],
                    allow_multiple=False,
                )
                if state["closed"] or not files:
                    return
                picked_path = str(getattr(files[0], "path", "") or "").strip()
                if not picked_path:
                    return

                def _read_and_norm(p: str) -> bytes:
                    raw_bytes = Path(p).read_bytes()
                    return normalize_cover(raw_bytes)

                normalized = await asyncio.to_thread(_read_and_norm, picked_path)
                if state["closed"]:
                    return
                if not normalized:
                    notify(page, t("dialogs.metadata.invalid_cover"), kind="error")
                    return
                state["pending_cover"] = normalized
                state["cover_dirty"] = True
                cover_box.content = _build_cover_preview(normalized)
                safe_update(cover_box)
                _sync_save_button(update_ui=True)
            except Exception as exc:  # noqa: BLE001
                if not state["closed"]:
                    notify(page, t("dialogs.metadata.cover_load_error", error=exc), kind="error")
            finally:
                state["busy_cover"] = False
                if not state["closed"]:
                    change_cover_btn.disabled = state["saving"] or not state["writable"]
                    reload_cover_btn.disabled = state["saving"] or not state["writable"]
                    safe_update(change_cover_btn)
                    safe_update(reload_cover_btn)

        spawn_task(_pick())

    def _on_reload_cover(_e: Any) -> None:
        if state["loading"] or state["saving"] or state["busy_cover"]:
            return
        state["busy_cover"] = True
        change_cover_btn.disabled = True
        reload_cover_btn.disabled = True
        set_button_text(reload_cover_btn, t("dialogs.metadata.searching_btn"))
        safe_update(change_cover_btn)
        safe_update(reload_cover_btn)

        cur_meta = _current_meta_values()
        probe_track = Track(
            id=track.id,
            name=cur_meta["title"] or track.name,
            artist=cur_meta["artist"] or track.artist,
            album=cur_meta["album"] or track.album,
            duration=track.duration,
            img_url=track.img_url,
            platform=track.platform,
            duration_ms=state["duration_ms"] or track.duration_ms,
            isrc=normalize_isrc(cur_meta["isrc"]) or track.isrc,
            source_path=audio_path,
            album_artist=cur_meta["album_artist"] or track.album_artist,
            release_date=cur_meta["date"] or track.release_date,
        )

        async def _fetch_cover() -> None:
            try:
                from services.covers import CoverResolver

                def _resolve() -> tuple[bytes, str]:
                    resolver = CoverResolver()
                    try:
                        res = resolver.resolve(probe_track)
                        return res.data, res.source
                    finally:
                        resolver.close()

                data, src = await asyncio.to_thread(_resolve)
                if state["closed"]:
                    return
                if not data:
                    notify(page, t("dialogs.metadata.cover_not_found"), kind="info")
                    return
                state["pending_cover"] = data
                state["cover_dirty"] = True
                cover_box.content = _build_cover_preview(data)
                safe_update(cover_box)
                _sync_save_button(update_ui=True)
                src_label = f" ({src})" if src else ""
                notify(page, t("dialogs.metadata.cover_fetched", source=src_label), kind="info")
            except Exception as exc:  # noqa: BLE001
                if not state["closed"]:
                    notify(page, t("dialogs.metadata.cover_search_error", error=exc), kind="error")
            finally:
                state["busy_cover"] = False
                if not state["closed"]:
                    set_button_text(reload_cover_btn, t("dialogs.metadata.reload_cover_btn"), icon=PIcons.ARROWS_CLOCKWISE)
                    change_cover_btn.disabled = state["saving"] or not state["writable"]
                    reload_cover_btn.disabled = state["saving"] or not state["writable"]
                    safe_update(change_cover_btn)
                    safe_update(reload_cover_btn)

        spawn_task(_fetch_cover())

    change_cover_btn = _ghost_btn(
        t("dialogs.metadata.change_cover_btn"),
        PIcons.IMAGE,
        _on_pick_cover,
        height=30,
        disabled=True,
    )
    reload_cover_btn = _ghost_btn(
        t("dialogs.metadata.reload_cover_btn"),
        PIcons.ARROWS_CLOCKWISE,
        _on_reload_cover,
        height=30,
        disabled=True,
    )

    header_box = ft.Row(
        controls=[
            cover_box,
            ft.Column(
                controls=[
                    filename_text,
                    stream_info_text,
                    ft.Row(
                        controls=[change_cover_btn, reload_cover_btn],
                        spacing=SPACE_2,
                        wrap=True,
                    ),
                ],
                spacing=SPACE_1,
                expand=True,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
        ],
        spacing=SPACE_3,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    # ── Acción Buscar en LRCLIB ────────────────────────────────────────
    def _on_fetch_lrclib(_e: Any) -> None:
        if state["loading"] or state["saving"] or state["busy_lyrics"]:
            return
        cur_meta = _current_meta_values()
        q_title = cur_meta["title"] or track.name
        q_artist = cur_meta["artist"] or track.artist
        q_album = cur_meta["album"] or track.album
        if not q_title or not q_artist:
            notify(page, t("dialogs.metadata.lrclib_need_title_artist"), kind="info")
            return

        state["busy_lyrics"] = True
        start_rev = state["lyrics_revision"]
        start_text = str(lyrics_field.value or "")
        lrclib_btn.disabled = True
        set_button_text(lrclib_btn, t("dialogs.metadata.searching_btn"))
        safe_update(lrclib_btn)

        async def _search_lrclib() -> None:
            try:
                result = await asyncio.to_thread(
                    fetch_lyrics,
                    title=q_title,
                    artist=q_artist,
                    album=q_album,
                    duration_ms=state["duration_ms"] or track.duration_ms,
                    use_cache=False,
                    allow_network=True,
                    raise_on_error=True,
                )
                if state["closed"]:
                    return
                if result is None or (not result.lines and not result.plain_text):
                    notify(page, t("dialogs.metadata.lrclib_not_found"), kind="info")
                    return
                if (
                    state["lyrics_revision"] != start_rev
                    or str(lyrics_field.value or "") != start_text
                ):
                    notify(
                        page,
                        t("dialogs.metadata.lrclib_edited_conflict"),
                        kind="info",
                    )
                    return
                loaded = result.to_lrc() if (result.synced and result.lines) else result.plain_text
                lyrics_field.value = loaded
                state["lyrics_revision"] += 1
                state["lyrics_source"] = "lrclib"
                lyrics_source_text.value = _source_badge_label("lrclib")
                safe_update(lyrics_field)
                safe_update(lyrics_source_badge)
                _update_lyrics_helper(update_ui=True)
                _sync_save_button(update_ui=True)
                notify(
                    page,
                    t(
                        "dialogs.metadata.lrclib_loaded_synced"
                        if result.synced
                        else "dialogs.metadata.lrclib_loaded_plain"
                    ),
                    kind="info",
                )
            except Exception as exc:  # noqa: BLE001
                if not state["closed"]:
                    notify(page, t("dialogs.metadata.lrclib_error", error=exc), kind="error")
            finally:
                state["busy_lyrics"] = False
                if not state["closed"]:
                    set_button_text(lrclib_btn, t("dialogs.metadata.search_lrclib_btn"), icon=PIcons.MAGNIFYING_GLASS)
                    lrclib_btn.disabled = state["saving"]
                    safe_update(lrclib_btn)

        spawn_task(_search_lrclib())

    lrclib_btn = _ghost_btn(
        t("dialogs.metadata.search_lrclib_btn"),
        PIcons.MAGNIFYING_GLASS,
        _on_fetch_lrclib,
        height=30,
        disabled=True,
    )

    lyrics_toolbar = ft.Row(
        controls=[
            lyrics_source_badge,
            lrclib_btn,
            save_lrc_switch,
        ],
        spacing=SPACE_2,
        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        wrap=True,
    )

    lyrics_pane = ft.Column(
        controls=[
            lyrics_toolbar,
            lyrics_field,
            lyrics_helper_text,
        ],
        spacing=SPACE_2,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        tight=True,
        visible=False,
    )

    # ── Selector de 2 pestañas (chips con tokens OLED) ─────────────────
    tab_containers: dict[str, ft.Container] = {}
    tab_labels: dict[str, ft.Text] = {}

    def _style_tabs() -> None:
        current = state["active_tab"]
        for key, box in tab_containers.items():
            is_active = key == current
            box.bgcolor = ACCENT if is_active else BG_INSET
            box.border = ft.Border.all(1, ACCENT if is_active else BORDER_CONTROL)
            tab_labels[key].color = ON_ACCENT if is_active else TEXT_MUTED

    def _on_select_tab(key: str) -> None:
        if key == state["active_tab"]:
            return
        state["active_tab"] = key
        metadata_pane.visible = key == "metadata"
        lyrics_pane.visible = key == "lyrics"
        _style_tabs()
        safe_update(body_col)

    tabs_resolved = [(key, t(label_key)) for key, label_key in _TAB_DEFS]
    for key, label in tabs_resolved:
        lbl = app_text(
            label,
            size=FS_SM,
            color=TEXT_MUTED,
            font_family=FONT_HEADLINE,
        )
        tab_labels[key] = lbl
        tab_containers[key] = ft.Container(
            content=lbl,
            alignment=ft.Alignment.CENTER,
            bgcolor=BG_INSET,
            border=ft.Border.all(1, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            ink=True,
            expand=True,
            on_click=lambda _e, k=key: _on_select_tab(k),
        )

    _style_tabs()
    tabs_row = ft.Row(
        controls=[tab_containers[k] for k, _ in tabs_resolved],
        spacing=SPACE_2,
    )

    # ── Ciclo de vida: cierre y guardado ───────────────────────────────
    dlg_ref: list[ft.AlertDialog | None] = [None]

    def _detach_dialog(_e: Any = None) -> None:
        state["closed"] = True
        if getattr(page, "_metadata_editor_active", None) is dlg_ref[0]:
            _set_page_attr(page, "_metadata_editor_active", None)

    def _force_close(_e: Any = None) -> None:
        _detach_dialog()
        close_dialog(page, dlg_ref[0])

    def _set_confirm_discard(show: bool, *, update_ui: bool = True) -> None:
        state["confirm_discard"] = show
        discard_bar.visible = show
        if update_ui:
            safe_update(discard_bar)

    def _request_close(_e: Any = None) -> bool:
        if state["closed"]:
            return True
        if state["saving"]:
            return False
        if not _is_dirty():
            _force_close()
            return True
        _set_confirm_discard(True, update_ui=True)
        return False

    def _on_cancel(_e: Any = None) -> None:
        _request_close()

    keep_editing_btn = dialog_action(
        t("dialogs.metadata.keep_editing_btn"),
        lambda _e: _set_confirm_discard(False, update_ui=True),
        kind="muted",
    )
    discard_btn = dialog_action(
        t("dialogs.metadata.discard_btn"),
        _force_close,
        kind="danger",
    )
    discard_bar = ft.Container(
        visible=False,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, WARNING),
        border_radius=RADIUS_SM,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_icon(PIcons.WARNING, size=16, color=WARNING),
                        app_text(
                            t("dialogs.metadata.unsaved_prompt"),
                            size=FS_SM,
                            color=TEXT_PRIMARY,
                            expand=True,
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    controls=[keep_editing_btn, discard_btn],
                    spacing=SPACE_2,
                    alignment=ft.MainAxisAlignment.END,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )

    def _on_save(_e: Any = None) -> None:
        if state["loading"] or state["saving"] or not state["file_exists"] or not state["writable"]:
            return
        if not _is_isrc_valid() or not _is_track_number_valid():
            _sync_save_button(update_ui=True)
            return
        if not _is_dirty():
            return
        if state["confirm_discard"]:
            _set_confirm_discard(False, update_ui=True)

        cur_meta = _current_meta_values()
        norm_isrc = normalize_isrc(cur_meta["isrc"]) if cur_meta["isrc"] else ""
        if cur_meta["isrc"]:
            cur_meta["isrc"] = norm_isrc or ""

        meta_diff = {
            k: cur_meta[k]
            for k in _META_KEYS
            if cur_meta[k] != state["initial_meta"].get(k, "")
        }
        has_cleared = any(
            v == "" and state["initial_meta"].get(k, "") != ""
            for k, v in meta_diff.items()
        )
        cover_changed = bool(state["cover_dirty"] and state["pending_cover"])
        pending_cover: bytes | None = state["pending_cover"] if cover_changed else None
        cur_lyrics = str(lyrics_field.value or "")
        lyrics_changed = cur_lyrics != state["initial_lyrics"]
        save_lrc = bool(save_lrc_switch.value)
        lrc_flag_changed = save_lrc != bool(state["initial_save_lrc"])

        state["saving"] = True
        if dlg_ref[0] is not None:
            dlg_ref[0].modal = True
            safe_update(dlg_ref[0])
        save_btn.disabled = True
        cancel_btn.disabled = True
        change_cover_btn.disabled = True
        reload_cover_btn.disabled = True
        lrclib_btn.disabled = True
        set_button_text(save_btn, t("dialogs.metadata.saving_btn"))
        for ctrl in (save_btn, cancel_btn, change_cover_btn, reload_cover_btn, lrclib_btn):
            safe_update(ctrl)
        _set_status("loading", t("dialogs.metadata.saving_status"))

        async def _persist() -> None:
            def _write_all() -> tuple[bool, str, dict[str, bool]]:
                from engine.audio_metadata import (
                    write_audio_metadata,
                    write_cover,
                    write_lyrics,
                )

                written = {
                    "meta": False,
                    "cover": False,
                    "lyrics": False,
                    "lrc_saved": False,
                    "lrc_removed": False,
                }

                if meta_diff:
                    ok = write_audio_metadata(
                        audio_path,
                        meta_diff,
                        artwork=pending_cover,
                        clear_empty=has_cleared,
                    )
                    if not ok:
                        return False, t("dialogs.metadata.write_meta_failed"), written
                    written["meta"] = True
                    if cover_changed and pending_cover:
                        written["cover"] = True
                elif cover_changed and pending_cover:
                    ok = write_cover(audio_path, pending_cover)
                    if not ok:
                        return False, t("dialogs.metadata.write_cover_failed"), written
                    written["cover"] = True

                stripped = cur_lyrics.strip()
                need_lrc_cleanup = (not stripped or not save_lrc) and lrc_path_for_audio(audio_path).is_file()
                if lyrics_changed or (lrc_flag_changed and (save_lrc and stripped)) or (
                    (lyrics_changed or lrc_flag_changed) and need_lrc_cleanup
                ):
                    mp4_mode = str(
                        getattr(settings_store, "get_lyrics_mp4_mode", lambda: "lrc")() or "lrc"
                    )
                    parsed_lines = parse_lrc(cur_lyrics) if stripped else []
                    plain_text = (
                        "\n".join(line.text for line in parsed_lines if line.text)
                        if parsed_lines
                        else stripped
                    )
                    if lyrics_changed:
                        if not stripped:
                            ok_lyr = write_lyrics(
                                audio_path,
                                clear=True,
                                mp4_lyrics_mode=mp4_mode,
                            )
                        elif parsed_lines:
                            ok_lyr = write_lyrics(
                                audio_path,
                                plain_text=plain_text,
                                synced_lines=[(line.time_ms, line.text) for line in parsed_lines],
                                lrc_text=cur_lyrics,
                                mp4_lyrics_mode=mp4_mode,
                            )
                        else:
                            ok_lyr = write_lyrics(
                                audio_path,
                                plain_text=stripped,
                                mp4_lyrics_mode=mp4_mode,
                            )
                        if not ok_lyr:
                            return False, t("dialogs.metadata.write_lyrics_failed"), written
                        written["lyrics"] = True

                    if save_lrc and stripped:
                        lyr_obj = LyricsResult(
                            lines=parsed_lines,
                            plain_text=plain_text,
                            synced=bool(parsed_lines),
                            source="embedded",
                        )
                        if save_lrc_file(audio_path, lyr_obj) is None:
                            return (
                                False,
                                t("dialogs.metadata.write_lrc_failed"),
                                written,
                            )
                        written["lrc_saved"] = True
                    elif need_lrc_cleanup:
                        lrc_file = lrc_path_for_audio(audio_path)
                        try:
                            lrc_file.unlink()
                            written["lrc_removed"] = True
                        except OSError:
                            return (
                                False,
                                t("dialogs.metadata.remove_lrc_failed"),
                                written,
                            )

                return True, "", written

            try:
                ok, err, written = await asyncio.to_thread(_write_all)
            except Exception as exc:  # noqa: BLE001
                ok, err, written = False, t("dialogs.metadata.save_error", error=exc), {
                    "meta": False,
                    "cover": False,
                    "lyrics": False,
                    "lrc_saved": False,
                    "lrc_removed": False,
                }

            any_written = any(written.values())
            if written["meta"]:
                if cur_meta["title"]:
                    track.name = cur_meta["title"]
                track.artist = cur_meta["artist"]
                track.album = cur_meta["album"]
                track.album_artist = cur_meta["album_artist"]
                track.release_date = cur_meta["date"]
                track.track_number = _parse_track_number_int(cur_meta["track_number"])
                track.genre = cur_meta["genre"]
                track.isrc = norm_isrc or None
                state["initial_meta"] = dict(cur_meta)
            if written["cover"] and pending_cover:
                uri = _bytes_to_data_uri(pending_cover)
                if uri:
                    track.img_url = uri
                state["cover_bytes"] = pending_cover
                state["pending_cover"] = None
                state["cover_dirty"] = False
            if written["lyrics"]:
                state["initial_lyrics"] = cur_lyrics
                state["had_initial_lyrics"] = bool(cur_lyrics.strip())
            if written["lrc_saved"]:
                state["had_lrc_file"] = True
                state["initial_save_lrc"] = True
            elif written["lrc_removed"]:
                state["had_lrc_file"] = False
                state["initial_save_lrc"] = False

            if any_written:
                def invalidate_local_index() -> None:
                    from services.local_index import save_shared_index, shared_index

                    shared_index().drop(audio_path)
                    save_shared_index(include_thumbnails=False)

                try:
                    await asyncio.to_thread(invalidate_local_index)
                except Exception:
                    pass
                if on_saved is not None:
                    try:
                        on_saved(track)
                    except Exception:
                        pass

            if state["closed"]:
                return

            state["saving"] = False
            if not ok:
                set_button_text(save_btn, t("dialogs.metadata.save_changes_btn"), icon=PIcons.FLOPPY_DISK)
                cancel_btn.disabled = False
                change_cover_btn.disabled = not state["writable"]
                reload_cover_btn.disabled = not state["writable"]
                lrclib_btn.disabled = False
                for ctrl in (cancel_btn, change_cover_btn, reload_cover_btn, lrclib_btn):
                    safe_update(ctrl)
                _update_lyrics_helper(update_ui=True)
                _set_status("error", err or t("dialogs.metadata.save_changes_failed"))
                _sync_save_button(update_ui=True)
                return

            _detach_dialog()
            close_dialog(page, dlg_ref[0])
            notify(page, t("dialogs.metadata.saved_notice"), kind="success")

        spawn_task(_persist())

    cancel_btn = dialog_action(t("dialogs.common.cancel"), _on_cancel, kind="muted")
    save_btn = dialog_action(
        t("dialogs.metadata.save_changes_btn"),
        _on_save,
        kind="primary",
        icon=PIcons.FLOPPY_DISK,
    )
    save_btn.disabled = True

    body_col = ft.Column(
        controls=[
            header_box,
            tabs_row,
            status_box,
            discard_bar,
            metadata_pane,
            lyrics_pane,
        ],
        spacing=SPACE_3,
        tight=True,
    )

    dlg = app_dialog(
        title=t("dialogs.metadata.title"),
        content=body_col,
        actions=[cancel_btn, save_btn],
        actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
        width=_DIALOG_WIDTH,
        icon=PIcons.PENCIL_SIMPLE,
        radius=RADIUS_SM,
        scrollable=True,
    )
    # modal=True desde la apertura: Flutter fija barrierDismissible al crear
    # la ruta; así Escape/toque exterior no cierran sin pasar por _request_close.
    dlg.modal = True
    dlg.on_dismiss = _detach_dialog
    dlg._on_request_close = _request_close
    dlg_ref[0] = dlg

    _set_page_attr(page, "_metadata_editor_active", dlg)
    show_dialog(page, dlg)

    # ── Carga inicial en segundo plano (sin bloquear hilo UI) ──────────
    async def _load_initial() -> None:
        def _read_all() -> dict[str, Any]:
            from engine.audio_metadata import (
                read_audio_metadata,
                read_cover,
                read_stream_info,
            )

            exists = os.path.isfile(audio_path)
            writable = exists and os.access(audio_path, os.W_OK)
            if not exists:
                return {
                    "exists": False,
                    "writable": False,
                    "meta": {},
                    "stream": {},
                    "cover": None,
                    "lyrics": None,
                    "has_lrc": False,
                }
            meta = read_audio_metadata(audio_path) or {}
            stream = read_stream_info(audio_path) or {}
            cover = read_cover(audio_path)
            lyrics = load_local_lyrics(audio_path)
            has_lrc = lrc_path_for_audio(audio_path).is_file()
            return {
                "exists": True,
                "writable": writable,
                "meta": meta,
                "stream": stream,
                "cover": cover,
                "lyrics": lyrics,
                "has_lrc": has_lrc,
            }

        try:
            loaded = await asyncio.to_thread(_read_all)
        except Exception as exc:  # noqa: BLE001
            if state["closed"]:
                return
            state["loading"] = False
            _set_status("error", t("dialogs.metadata.read_file_error", error=exc))
            _sync_save_button(update_ui=True)
            return

        if state["closed"]:
            return

        exists = bool(loaded["exists"])
        writable = bool(loaded["writable"])
        meta = loaded["meta"] if isinstance(loaded["meta"], dict) else {}
        stream = loaded["stream"] if isinstance(loaded["stream"], dict) else {}
        cover = loaded["cover"] if isinstance(loaded["cover"], (bytes, bytearray)) else None
        lyrics_res = loaded["lyrics"] if isinstance(loaded["lyrics"], LyricsResult) else None
        has_lrc = bool(loaded["has_lrc"])

        state["file_exists"] = exists
        state["writable"] = writable
        state["had_lrc_file"] = has_lrc
        container_val = str(stream.get("container") or "").strip().lower()
        if container_val:
            state["container"] = container_val
        state["cover_bytes"] = bytes(cover) if cover else None
        if isinstance(meta.get("duration_ms"), (int, float)) and meta["duration_ms"] > 0:
            state["duration_ms"] = int(meta["duration_ms"])
        elif isinstance(stream.get("duration_ms"), (int, float)) and stream["duration_ms"] > 0:
            state["duration_ms"] = int(stream["duration_ms"])

        # Poblar campos de metadatos (fallback al Track solo si el archivo no existe)
        initial_meta: dict[str, str] = {}
        for k in _META_KEYS:
            val = meta.get(k)
            if val is None:
                text_val = ""
            else:
                text_val = str(val).strip()
            if not exists and not text_val:
                fallback_map = {
                    "title": track.name,
                    "artist": track.artist,
                    "album": track.album,
                    "album_artist": track.album_artist,
                    "date": track.release_date,
                    "track_number": str(track.track_number) if track.track_number else "",
                    "genre": track.genre,
                    "isrc": track.isrc or "",
                }
                text_val = str(fallback_map.get(k) or "").strip()
            initial_meta[k] = text_val
            meta_fields[k].value = text_val

        state["initial_meta"] = initial_meta

        # Poblar letra
        if lyrics_res is not None:
            lyr_text = (
                lyrics_res.to_lrc()
                if (lyrics_res.synced and lyrics_res.lines)
                else str(lyrics_res.plain_text or "")
            )
            state["lyrics_source"] = lyrics_res.source or "embedded"
            state["had_initial_lyrics"] = bool(lyr_text.strip())
        else:
            lyr_text = ""
            state["lyrics_source"] = ""
            state["had_initial_lyrics"] = False

        state["initial_lyrics"] = lyr_text
        lyrics_field.value = lyr_text
        lyrics_source_text.value = _source_badge_label(state["lyrics_source"])

        initial_lrc_flag = has_lrc or bool(
            getattr(settings_store, "get_lyrics_save_lrc", lambda: False)()
        )
        state["initial_save_lrc"] = initial_lrc_flag
        save_lrc_switch.value = initial_lrc_flag

        # Actualizar cabecera y controles
        cover_box.content = _build_cover_preview(state["cover_bytes"])
        stream_info_text.value = _format_stream_info(stream, audio_path)
        change_cover_btn.disabled = not writable
        reload_cover_btn.disabled = not writable
        lrclib_btn.disabled = not exists

        if not exists:
            _set_status("error", t("dialogs.metadata.file_not_found"))
        elif not writable:
            _set_status("warning", t("dialogs.metadata.file_read_only"))
        else:
            _set_status("", "")

        state["loading"] = False
        _update_lyrics_helper(update_ui=False)
        _sync_save_button(update_ui=False)

        safe_update(body_col)
        safe_update(save_btn)

    spawn_task(_load_initial())
    return dlg


__all__ = ["open_metadata_editor_dialog"]
