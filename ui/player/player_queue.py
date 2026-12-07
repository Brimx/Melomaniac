"""
ui/player_queue.py — Panel lateral derecho de cola reordenable y letra
══════════════════════════════════════════════════════════════════════
Vive como 3er hijo del ``Row`` raíz (modo empuje, ``0 ↔ PLAYER_QUEUE_W``)
con animación de ancho ``MOTION_PANEL_MS`` y borde izquierdo sutil.
La pestaña ``Cola`` usa ``ft.ReorderableListView`` con ``item_extent=ITEM_H``
y ``build_controls_on_demand=True``; la pestaña ``Letra`` muestra un
placeholder limpio hasta el Bloque 4.6.
"""

from __future__ import annotations

import asyncio
from bisect import bisect_right
from collections.abc import Callable
import inspect
import os
import threading
from typing import Any

import flet as ft

from core.i18n import t, tn
from core.playback import PlayableTrack
from services import settings_store
from ui.theme.fonts import (
    FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_PHOSPHOR, FONT_PHOSPHOR_FILL,
    FONT_TEXT, font_family_for, mono_family,
)
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.components.song_row import ITEM_H, _thumb_content_for
from ui.theme.tokens import (
    ACCENT, ACCENT_HALO, BG_PANEL, BG_SURFACE, BORDER_MUTED,
    CHIP_BG, DECOR_LINE, FS_META, MOTION_ENTER_MS, MOTION_HOVER_MS,
    MOTION_PANEL_MS, PLAYER_QUEUE_W, RADIUS_SHARP, RADIUS_SM,
    SPACE_0, SPACE_1, SPACE_2, SPACE_3, SPACE_4,
    TEXT_MUTED, TEXT_PRIMARY,
)
from ui.components.widgets import (
    _ghost_btn,
    app_segmented_toggle,
    app_text,
    empty_state,
    is_mounted,
    safe_update,
    section_label,
    spawn_task,
    tab_underline,
)

_KEY_QUEUE_OPEN = "queue_panel_open"
_KEY_QUEUE_TAB = "queue_panel_tab"
_TAB_COLA = "cola"
_TAB_LETRA = "letra"
_VALID_TABS = (_TAB_COLA, _TAB_LETRA)
QUEUE_RENDER_WINDOW = 80
_TAB_SPECS = (
    (_TAB_COLA, "player.tabs.queue", PIcons.QUEUE),
    (_TAB_LETRA, "player.tabs.lyrics", PIcons.MUSIC_NOTES),
)
_SOURCE_LABELS = {
    "local_lrc": "player.lyrics.source_local_lrc",
    "embedded": "player.lyrics.source_embedded",
    "cache": "player.lyrics.source_cache",
    "lrclib": "player.lyrics.source_lrclib",
}


def _read_setting(getter_name: str, key: str, default: Any) -> Any:
    getter = getattr(settings_store, getter_name, None)
    if callable(getter):
        try:
            return getter()
        except Exception:
            pass
    try:
        return settings_store.load_settings().get(key, default)
    except Exception:
        return default


def _is_reduce_motion() -> bool:
    return bool(_read_setting("get_reduce_motion", "reduce_motion", False))


def _lyrics_enabled() -> bool:
    if not bool(_read_setting("get_lyrics_enabled", "lyrics_enabled", True)):
        return False
    prov = str(_read_setting("get_lyrics_provider", "lyrics_provider", "lrclib") or "lrclib").lower()
    return prov not in ("off", "none", "disabled")


def _lyrics_allow_network() -> bool:
    prov = str(_read_setting("get_lyrics_provider", "lyrics_provider", "lrclib") or "lrclib").lower()
    return prov not in ("off", "none", "local", "disabled")


def _import_lyrics_service() -> Any:
    try:
        from services import lyrics as lyrics_svc
        return lyrics_svc
    except ImportError:
        return None


def _active_line_index(lines: list[Any], position_ms: int, lyrics_svc: Any = None) -> int:
    if not lines:
        return -1
    if lyrics_svc is not None:
        fn = getattr(lyrics_svc, "active_line_index", None)
        if callable(fn):
            try:
                return int(fn(lines, position_ms))
            except Exception:
                pass
    times = [int(getattr(line, "time_ms", 0)) for line in lines]
    pos = bisect_right(times, int(position_ms)) - 1
    return pos if pos >= 0 else -1


def _schedule_coro(page: ft.Page | None, coro: Any) -> None:
    if not asyncio.iscoroutine(coro):
        return
    if spawn_task(coro) is not None:
        return
    run_task = getattr(page, "run_task", None)
    if callable(run_task):
        try:
            async def _runner() -> None:
                await coro

            run_task(_runner)
            return
        except Exception:
            pass
    coro.close()


def build_queue_row(
    queue_pos: int,
    item: PlayableTrack,
    is_current: bool,
    player_bar: Any,
    *,
    reorderable: bool = True,
    key_prefix: str = "",
) -> ft.Container:
    """Fila reutilizable de la cola de reproducción (panel D26 y escena)."""
    tr = item.track
    title = tr.name or os.path.basename(item.path)
    artist = tr.artist or t("player.common.local_file")
    ext_badge = (item.container or "AUDIO").upper()
    # Flet 1.1.2 congela (_frozen=True) controles reconstruidos que repiten key
    # en un diff; incluir la generación de render evita congelamiento y choques
    # de key en ReorderableListView al barajar o mover pistas.
    stable_key = (
        f"qrow_{key_prefix}_{queue_pos}_{id(item)}"
        if key_prefix
        else f"qrow_{queue_pos}_{id(item)}_{item.path}"
    )

    leading_controls: list[ft.Control] = []
    if reorderable:
        leading_controls.append(
            ft.ReorderableDragHandle(
                mouse_cursor=ft.MouseCursor.GRAB,
                content=ft.Container(
                    width=24,
                    height=ITEM_H - 12,
                    alignment=ft.Alignment.CENTER,
                    content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=16, color=DECOR_LINE),
                ),
            )
        )

    lead_icon = app_icon(
        PIcons.WAVEFORM if is_current else PIcons.PLAY,
        size=14,
        color=ACCENT if is_current else TEXT_MUTED,
        fill=is_current,
    )
    lead_btn = ft.Container(
        width=26,
        height=26,
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment.CENTER,
        tooltip=t("player.queue.play_track"),
        on_click=lambda _e, pos=queue_pos: player_bar.select_queue_index(pos),
        content=lead_icon,
    )

    meta = ft.Container(
        expand=True,
        ink=True,
        on_click=lambda _e, pos=queue_pos: player_bar.select_queue_index(pos),
        content=ft.Column(
            controls=[
                app_text(
                    title,
                    size=12,
                    color=ACCENT if is_current else TEXT_PRIMARY,
                    font_family=font_family_for(title, "bold" if is_current else "regular"),
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
                app_text(
                    artist,
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=font_family_for(artist),
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                ),
            ],
            spacing=SPACE_0,
            alignment=ft.MainAxisAlignment.CENTER,
        ),
    )

    thumb = ft.Container(
        width=40,
        height=40,
        border_radius=RADIUS_SM,
        bgcolor=BG_SURFACE,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=_thumb_content_for(tr.img_url, box=40, icon_size=16),
    )

    row_controls: list[ft.Control] = [*leading_controls, lead_btn, thumb, meta]
    if not bool(getattr(item, "is_stream", False)):
        fmt_chip = ft.Container(
            bgcolor=CHIP_BG,
            border=ft.Border.all(0.6, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=6, vertical=2),
            tooltip=item.stream_tooltip,
            content=app_text(
                ext_badge,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("medium"),
            ),
        )
        row_controls.append(fmt_chip)

    remove_btn = app_icon_button(
        PIcons.X,
        size=14,
        icon_color=DECOR_LINE,
        hover_color_icon=ACCENT,
        tooltip=t("player.queue.remove_track"),
        on_click=lambda _e, pos=queue_pos: player_bar.remove_queue_index(pos),
        width=24,
        height=24,
    )
    row_controls.append(remove_btn)

    row = ft.Container(
        key=stable_key,
        height=ITEM_H,
        bgcolor=ACCENT_HALO if is_current else BG_SURFACE,
        border=ft.Border.all(0.6, ACCENT if is_current else BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=6, vertical=4),
        margin=ft.Margin.only(bottom=4),
        content=ft.Row(
            controls=row_controls,
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )
    row._isolated = True
    return row


class LyricsPane(ft.Container):
    """Vista de letras (sincronizadas/planas/vacío) compartida por panel y escena."""

    def __init__(
        self,
        page: ft.Page,
        player_bar: Any,
        *,
        large: bool = False,
        initially_visible: bool = False,
    ) -> None:
        super().__init__(expand=True, visible=initially_visible)
        self._page_ref = page
        self.player_bar = player_bar
        self._large = large
        self._actively_visible = initially_visible
        self._fetch_gen = 0
        self._loaded_key: tuple | None = None
        self._status = "empty"  # empty | loading | synced | plain | instrumental | none | error
        self._result: Any = None
        self._error_msg = ""
        self._active_idx = -1
        self._line_controls: list[tuple[ft.Container, ft.Text, str, int]] = []
        # Las filas se reconstruyen enteras en cada render. Si la key se repite,
        # Flet 1.1.2 reconcilia el par y marca la instancia nueva como congelada
        # (§object_patch: `_frozen`), y luego `row.opacity` lanza
        # «Frozen controls cannot be updated.». La generación mantiene la key
        # única por render y conserva `scroll_to(scroll_key=...)`.
        self._row_gen = 0
        self._row_key_prefix = "lyr"

        cache = getattr(player_bar, "_lyrics_cache", None)
        self._cache: dict[tuple, Any] = cache if isinstance(cache, dict) else {}

        self._scroll_col = ft.Column(
            scroll=ft.ScrollMode.AUTO,
            spacing=SPACE_3 if large else SPACE_2,
            expand=True,
        )
        self._state_box = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER,
            padding=ft.Padding.symmetric(horizontal=16),
        )
        self._source_txt = app_text(
            t("player.lyrics.source_prefix", source="—"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("light"),
        )
        self._footer = ft.Container(
            padding=ft.Padding.only(top=6),
            border=ft.Border.only(top=ft.BorderSide(0.6, BORDER_MUTED)),
            content=ft.Row(
                controls=[self._source_txt],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            visible=False,
        )
        self.content = ft.Column(
            controls=[
                ft.Stack(
                    controls=[self._scroll_col, self._state_box],
                    expand=True,
                    fit=ft.StackFit.EXPAND,
                ),
                self._footer,
            ],
            spacing=SPACE_1,
            expand=True,
        )

        sub_pos = getattr(player_bar, "subscribe_position", None)
        if callable(sub_pos):
            sub_pos(self._on_position)
        self._lyrics_prefs = (_lyrics_enabled(), settings_store.get_lyrics_provider())
        self._ui_tid = threading.get_ident()
        try:
            self._ui_loop = asyncio.get_running_loop()
        except RuntimeError:
            self._ui_loop = None
        if hasattr(settings_store, "subscribe"):
            settings_store.subscribe(self._on_lyrics_settings_changed)
        self._render_state("empty")

    @property
    def actively_visible(self) -> bool:
        return self._actively_visible

    def _apply_lyrics_settings_change(self) -> None:
        cur_prefs = (_lyrics_enabled(), settings_store.get_lyrics_provider())
        if cur_prefs == self._lyrics_prefs:
            return
        self._lyrics_prefs = cur_prefs
        self._cache.clear()
        self._loaded_key = None
        self.refresh_track(force_reload=True)

    def _on_lyrics_settings_changed(self) -> None:
        if threading.get_ident() == self._ui_tid:
            self._apply_lyrics_settings_change()
            return
        loop = self._ui_loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._apply_lyrics_settings_change)
            except RuntimeError:
                pass

    def dispose(self) -> None:
        unsub_pos = getattr(self.player_bar, "unsubscribe_position", None)
        if callable(unsub_pos):
            unsub_pos(self._on_position)
        if hasattr(settings_store, "unsubscribe"):
            settings_store.unsubscribe(self._on_lyrics_settings_changed)

    def set_active_visibility(self, visible_flag: bool) -> None:
        self._actively_visible = bool(visible_flag)
        if self._actively_visible:
            self.refresh_track()
            pos_ms = int(getattr(self.player_bar, "position_ms", 0) or 0)
            self.sync_position(pos_ms, force=True)

    @staticmethod
    def _track_key(cur: PlayableTrack | None) -> tuple | None:
        if cur is None:
            return None
        tr = cur.track
        return (cur.path, tr.id, tr.name, tr.artist)

    def refresh_track(self, *, force_reload: bool = False) -> None:
        if not _lyrics_enabled():
            self._fetch_gen += 1
            self._loaded_key = None
            self._result = None
            self._render_state("disabled")
            return

        cur = self.player_bar.queue.current
        key = self._track_key(cur)
        if key is None:
            self._fetch_gen += 1
            self._loaded_key = None
            self._result = None
            self._render_state("empty")
            return

        if not force_reload and key == self._loaded_key and self._status != "empty":
            return

        # Invalida cualquier consulta en vuelo de la pista anterior, aunque la
        # nueva se resuelva desde caché o la carga se difiera.
        self._fetch_gen += 1

        if force_reload:
            self._cache.pop(key, None)

        if not force_reload and key in self._cache:
            self._loaded_key = key
            self._apply_result(self._cache[key])
            return

        if not self._actively_visible and not force_reload:
            return

        self._loaded_key = key
        self._start_fetch(cur, key, force_reload=force_reload)

    def _start_fetch(self, cur: PlayableTrack, key: tuple, *, force_reload: bool = False) -> None:
        lyrics_svc = _import_lyrics_service()
        if lyrics_svc is None:
            self._result = None
            self._render_state("none")
            return

        gen = self._fetch_gen = self._fetch_gen + 1
        self._render_state("loading")

        tr = cur.track
        dur_ms = int(cur.duration_ms or getattr(self.player_bar, "duration_ms", 0) or 0)
        allow_net = _lyrics_allow_network()

        def _call_lyrics() -> Any:
            kwargs: dict[str, Any] = {
                "audio_path": cur.path,
                "title": tr.name,
                "artist": tr.artist,
                "album": tr.album,
                "duration_ms": dur_ms,
                "allow_network": allow_net,
            }
            try:
                sig = inspect.signature(lyrics_svc.get_lyrics)
                params = sig.parameters
            except (TypeError, ValueError):
                params = {}
            if "raise_on_error" in params:
                kwargs["raise_on_error"] = True
            if force_reload:
                accepts_use_cache = "use_cache" in params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
                if accepts_use_cache:
                    return lyrics_svc.get_lyrics(tr, use_cache=False, **kwargs)
                load_local = getattr(lyrics_svc, "load_local_lyrics", None)
                fetch_fn = getattr(lyrics_svc, "fetch_lyrics", None)
                if callable(fetch_fn):
                    if cur.path and callable(load_local):
                        local = load_local(cur.path)
                        if local is not None:
                            return local
                    return fetch_fn(
                        tr,
                        title=tr.name,
                        artist=tr.artist,
                        album=tr.album,
                        duration_ms=dur_ms,
                        use_cache=False,
                        allow_network=allow_net,
                    )
            return lyrics_svc.get_lyrics(tr, **kwargs)

        async def _load() -> None:
            try:
                res = await asyncio.to_thread(_call_lyrics)
            except Exception as exc:
                if gen != self._fetch_gen:
                    return
                self._error_msg = str(exc) or t("player.lyrics.fetch_error")
                self._render_state("error")
                return

            if gen != self._fetch_gen:
                return
            if res is not None and not getattr(res, "error", ""):
                self._cache[key] = res
            self._apply_result(res)

        if spawn_task(_load()) is None:
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(_load)
                except Exception:
                    self._render_state("none")
            else:
                self._render_state("none")

    def _apply_result(self, res: Any) -> None:
        self._result = res
        if res is None:
            self._render_state("none")
            return
        err = getattr(res, "error", "")
        if err:
            self._error_msg = str(err)
            self._render_state("error")
            return
        if getattr(res, "instrumental", False):
            self._render_state("instrumental")
            return
        lines = list(getattr(res, "lines", []) or [])
        plain_text = str(getattr(res, "plain_text", "") or "").strip()
        if getattr(res, "synced", False) and lines:
            self._render_synced(lines, str(getattr(res, "source", "") or ""))
            pos_ms = int(getattr(self.player_bar, "position_ms", 0) or 0)
            self.sync_position(pos_ms, force=True)
            return
        if plain_text or lines:
            plain_lines = (
                [ln for ln in plain_text.splitlines() if ln.strip()]
                if plain_text
                else [str(getattr(l, "text", "") or "") for l in lines if str(getattr(l, "text", "") or "").strip()]
            )
            if plain_lines:
                self._render_plain(plain_lines, str(getattr(res, "source", "") or ""))
                return
        self._render_state("none")

    def _render_state(self, kind: str) -> None:
        self._status = kind
        self._active_idx = -1
        self._line_controls.clear()
        self._scroll_col.controls = []
        self._scroll_col.visible = False
        self._state_box.visible = True
        self._footer.visible = False

        action_label: str | None = None
        on_action = None
        if kind == "empty":
            icon, title, sub = (
                PIcons.MUSIC_NOTES,
                t("player.bar.no_playback"),
                t("player.lyrics.empty_subtitle"),
            )
        elif kind == "disabled":
            icon, title, sub = (
                PIcons.MUSIC_NOTES,
                t("player.lyrics.disabled_title"),
                t("player.lyrics.disabled_subtitle"),
            )
        elif kind == "loading":
            icon, title, sub = (
                PIcons.ARROWS_CLOCKWISE,
                t("player.lyrics.loading_title"),
                t("player.lyrics.loading_subtitle"),
            )
        elif kind == "instrumental":
            icon, title, sub = (
                PIcons.DISC,
                t("player.lyrics.instrumental_title"),
                t("player.lyrics.instrumental_subtitle"),
            )
        elif kind == "error":
            icon = PIcons.WARNING_CIRCLE
            title = t("player.lyrics.error_title")
            sub = self._error_msg or t("player.lyrics.error_subtitle")
            action_label = t("player.lyrics.retry")
            on_action = lambda _e: self.refresh_track(force_reload=True)
        else:
            icon = PIcons.MUSIC_NOTES
            title = t("player.lyrics.none_title")
            sub = t("player.lyrics.none_subtitle")
            action_label = t("player.lyrics.retry")
            on_action = lambda _e: self.refresh_track(force_reload=True)

        self._state_box.content = ft.Container(
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_3),
            content=empty_state(
                icon,
                title,
                sub,
                action_label=action_label,
                on_action=on_action,
            ),
        )
        self._safe_update()

    def _render_plain(self, lines: list[str], source: str) -> None:
        self._status = "plain"
        self._active_idx = -1
        self._line_controls.clear()
        size = 19 if self._large else 13
        self._scroll_col.controls = [
            ft.Container(
                padding=ft.Padding.symmetric(horizontal=4, vertical=4),
                content=app_text(
                    line,
                    size=size,
                    color=TEXT_PRIMARY,
                    font_family=font_family_for(line),
                    opacity=0.88,
                ),
            )
            for line in lines
        ]
        self._scroll_col.visible = True
        self._state_box.visible = False
        source_label = (
            t(_SOURCE_LABELS[source])
            if source in _SOURCE_LABELS
            else (source or t("player.lyrics.source_local"))
        )
        self._source_txt.value = t("player.lyrics.source_prefix", source=source_label)
        self._footer.visible = True
        self._safe_update()

    def _render_synced(self, lines: list[Any], source: str) -> None:
        self._status = "synced"
        self._active_idx = -1
        self._line_controls.clear()
        self._row_gen += 1
        self._row_key_prefix = f"lyr{self._row_gen}"
        size = 24 if self._large else 15
        pad_v = 96 if self._large else 44
        reduce = _is_reduce_motion()
        seek_fn = getattr(self.player_bar, "seek_to", None)

        controls: list[ft.Control] = [ft.Container(height=pad_v)]
        for idx, line in enumerate(lines):
            text = str(getattr(line, "text", "") or "").strip() or "♪"
            time_ms = int(getattr(line, "time_ms", 0) or 0)
            txt = app_text(
                text,
                size=size,
                color=TEXT_MUTED,
                font_family=font_family_for(text),
            )
            row = ft.Container(
                key=ft.ScrollKey(f"{self._row_key_prefix}_{idx}"),
                opacity=0.35,
                animate_opacity=None if reduce else ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT),
                padding=ft.Padding.symmetric(horizontal=6, vertical=4 if self._large else 2),
                border_radius=RADIUS_SHARP,
                ink=callable(seek_fn),
                on_click=(lambda _e, ms=time_ms: seek_fn(ms)) if callable(seek_fn) else None,
                content=txt,
            )
            self._line_controls.append((row, txt, text, time_ms))
            controls.append(row)
        controls.append(ft.Container(height=pad_v))

        self._scroll_col.controls = controls
        self._scroll_col.visible = True
        self._state_box.visible = False
        source_label = (
            t(_SOURCE_LABELS[source])
            if source in _SOURCE_LABELS
            else (source or t("player.lyrics.source_synced"))
        )
        self._source_txt.value = t("player.lyrics.source_prefix", source=source_label)
        self._footer.visible = True
        self._safe_update()

    def _on_position(self, pos_ms: int, _dur_ms: int) -> None:
        if not self._actively_visible:
            return
        self.sync_position(pos_ms, force=False)

    def sync_position(self, pos_ms: int, *, force: bool = False) -> None:
        if self._status != "synced" or not self._line_controls:
            return
        lines = getattr(self._result, "lines", None) or []
        idx = _active_line_index(lines, pos_ms, _import_lyrics_service())
        if idx == self._active_idx and not force:
            return
        self._active_idx = idx
        for i, (row, txt, raw_text, _ms) in enumerate(self._line_controls):
            if idx < 0:
                row.opacity = 0.45
                txt.color = TEXT_MUTED
                txt.font_family = font_family_for(raw_text)
                continue
            dist = abs(i - idx)
            if dist == 0:
                row.opacity = 1.0
                txt.color = TEXT_PRIMARY
                txt.font_family = font_family_for(raw_text, "bold")
            elif dist == 1:
                row.opacity = 0.55
                txt.color = TEXT_PRIMARY
                txt.font_family = font_family_for(raw_text)
            elif dist == 2:
                row.opacity = 0.34
                txt.color = TEXT_MUTED
                txt.font_family = font_family_for(raw_text)
            else:
                row.opacity = 0.22
                txt.color = TEXT_MUTED
                txt.font_family = font_family_for(raw_text)

        self._safe_update()

        if 0 <= idx < len(self._line_controls) and self._actively_visible and is_mounted(self._scroll_col):
            dur = 0 if (force or _is_reduce_motion()) else MOTION_PANEL_MS
            try:
                coro = self._scroll_col.scroll_to(
                    scroll_key=f"{self._row_key_prefix}_{idx}",
                    duration=dur,
                    curve=ft.AnimationCurve.EASE_IN_OUT,
                )
                _schedule_coro(self._page_ref, coro)
            except Exception:
                pass

    def _safe_update(self) -> None:
        safe_update(self)


def _load_queue_prefs() -> tuple[bool, str]:
    """Lee estado abierto y pestaña activa del panel desde ``settings_store``."""
    getter_open = getattr(settings_store, "get_queue_open", None)
    getter_tab = getattr(settings_store, "get_queue_tab", None)
    if callable(getter_open) and callable(getter_tab):
        try:
            tab = str(getter_tab() or _TAB_COLA).lower()
            return bool(getter_open()), tab if tab in _VALID_TABS else _TAB_COLA
        except Exception:
            return False, _TAB_COLA
    try:
        data = settings_store.load_settings()
    except Exception:
        return False, _TAB_COLA
    is_open = bool(data.get(_KEY_QUEUE_OPEN, False))
    tab = str(data.get(_KEY_QUEUE_TAB, _TAB_COLA) or _TAB_COLA).lower()
    return is_open, tab if tab in _VALID_TABS else _TAB_COLA


def _save_queue_prefs(*, is_open: bool | None = None, tab: str | None = None) -> None:
    """Persiste estado abierto y pestaña activa del panel en ``settings_store``."""
    remaining_open = is_open
    remaining_tab = tab if tab in _VALID_TABS else None

    if remaining_open is not None:
        setter_open = getattr(settings_store, "set_queue_open", None)
        if callable(setter_open):
            try:
                setter_open(bool(remaining_open))
                remaining_open = None
            except Exception:
                pass
    if remaining_tab is not None:
        setter_tab = getattr(settings_store, "set_queue_tab", None)
        if callable(setter_tab):
            try:
                setter_tab(remaining_tab)
                remaining_tab = None
            except Exception:
                pass

    if remaining_open is None and remaining_tab is None:
        return
    try:
        data = settings_store.load_settings()
        changed = False
        if remaining_open is not None and data.get(_KEY_QUEUE_OPEN) != bool(remaining_open):
            data[_KEY_QUEUE_OPEN] = bool(remaining_open)
            changed = True
        if remaining_tab is not None and data.get(_KEY_QUEUE_TAB) != remaining_tab:
            data[_KEY_QUEUE_TAB] = remaining_tab
            changed = True
        if changed:
            settings_store.save_settings(data)
    except Exception:
        pass


class PlayerQueuePanel(ft.Container):
    """Panel lateral derecho de cola y letra (modo empuje ``0 ↔ PLAYER_QUEUE_W``)."""

    def __init__(
        self,
        page: ft.Page,
        player_bar,
        *,
        on_open_change: Callable[[bool], None] | None = None,
    ) -> None:
        init_open, init_tab = _load_queue_prefs()
        super().__init__(
            width=PLAYER_QUEUE_W if init_open else 0,
            bgcolor=BG_PANEL,
            border=ft.Border.only(left=ft.BorderSide(0.8, BORDER_MUTED)),
            clip_behavior=ft.ClipBehavior.HARD_EDGE,
            animate=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            visible=init_open,
        )
        self._page_ref = page
        self.player_bar = player_bar
        self._on_open_change = on_open_change
        self._is_open: bool = init_open
        self._active_tab: str = init_tab
        self._open_gen: int = 0

        self._count_txt = app_text(
            tn("player.queue.track_count_one", "player.queue.track_count_other", 0),
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._clear_btn = _ghost_btn(
            t("player.queue.clear"),
            PIcons.TRASH,
            lambda _e: self.player_bar.clear_queue(),
            height=30,
        )
        self._close_btn = app_icon_button(
            PIcons.X,
            size=16,
            icon_color=TEXT_MUTED,
            tooltip=t("player.queue.close_panel"),
            on_click=lambda _e: self.set_open(False),
            width=30,
            height=30,
        )

        self._tab_items = [
            (_TAB_COLA, t("player.tabs.queue")),
            (_TAB_LETRA, t("player.tabs.lyrics")),
        ]
        self._tab_control = tab_underline(self._tab_items, self._active_tab, self.set_tab)
        self._tab_bar = ft.Container(expand=True, content=self._tab_control)

        self._queue_section: str = "up_next"  # up_next | history
        self._up_next_offset: int = 0
        self._row_gen: int = 0
        self._queue_dirty: bool = True
        self._last_queue_sig: Any = None
        self._last_queue_base_sig: Any = None
        self._render_limit: int = QUEUE_RENDER_WINDOW

        self._now_playing_slot = ft.Container()
        self._now_playing_wrap = ft.Column(
            controls=[
                section_label(t("player.queue.section_now_playing")),
                self._now_playing_slot,
            ],
            spacing=SPACE_1,
            tight=True,
            visible=False,
        )

        self._section_toggle = app_segmented_toggle(
            [
                ("up_next", t("player.queue.tab_up_next")),
                ("history", t("player.queue.tab_history")),
            ],
            self._queue_section,
            on_change=self._on_queue_section_change,
            height=30,
            expand=True,
        )
        self._section_toggle_wrap = ft.Container(
            content=self._section_toggle,
            visible=False,
        )

        self._list_view = ft.ReorderableListView(
            item_extent=ITEM_H,
            build_controls_on_demand=True,
            show_default_drag_handles=False,
            on_reorder=self._on_reorder,
            expand=True,
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
        )

        self._history_list = ft.ListView(
            item_extent=ITEM_H,
            expand=True,
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
            visible=False,
        )

        self._section_empty_txt = app_text(
            "",
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._section_empty_box = ft.Container(
            expand=True,
            alignment=ft.Alignment.TOP_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_3),
            content=self._section_empty_txt,
            visible=False,
        )

        self._empty_box = ft.Container(
            expand=True,
            alignment=ft.Alignment.CENTER_LEFT,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_4),
            content=empty_state(
                PIcons.QUEUE,
                t("player.queue.empty_title"),
                t("player.queue.empty_subtitle"),
            ),
        )

        self._show_more_btn = _ghost_btn(
            "",
            PIcons.CARET_DOWN,
            self._on_show_more,
            height=30,
        )
        self._show_more_wrap = ft.Container(
            content=self._show_more_btn,
            alignment=ft.Alignment.CENTER,
            padding=ft.Padding.only(top=SPACE_1),
            visible=False,
        )

        self._cola_view = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        ft.Column(
                            controls=[
                                section_label(t("player.queue.section_queue")),
                                self._count_txt,
                            ],
                            spacing=SPACE_1,
                            expand=True,
                        ),
                        self._clear_btn,
                    ],
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                self._now_playing_wrap,
                self._section_toggle_wrap,
                ft.Stack(
                    controls=[
                        self._list_view,
                        self._history_list,
                        self._section_empty_box,
                        self._empty_box,
                    ],
                    expand=True,
                    fit=ft.StackFit.EXPAND,
                ),
                self._show_more_wrap,
            ],
            spacing=SPACE_2,
            expand=True,
            visible=(self._active_tab == _TAB_COLA),
        )

        self._letra_view = LyricsPane(
            page,
            player_bar,
            large=False,
            initially_visible=(init_open and self._active_tab == _TAB_LETRA),
        )
        self._letra_view.visible = (self._active_tab == _TAB_LETRA)

        self._body_box = ft.Container(
            width=PLAYER_QUEUE_W,
            opacity=1.0 if init_open else 0.0,
            animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
            padding=ft.Padding.all(12),
            expand=True,
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[self._tab_bar, self._close_btn],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Divider(height=1, color=BORDER_MUTED),
                    ft.Stack(
                        controls=[self._cola_view, self._letra_view],
                        expand=True,
                        fit=ft.StackFit.EXPAND,
                    ),
                ],
                spacing=SPACE_2,
                expand=True,
            ),
        )
        self.content = self._body_box
        self._apply_tab_styles()
        self.player_bar.subscribe(self.refresh)
        self.refresh()

    @property
    def is_open(self) -> bool:
        return self._is_open

    @property
    def active_tab(self) -> str:
        return self._active_tab

    def _apply_tab_styles(self) -> None:
        self._tab_control.set_active(self._active_tab, update=False)
        self._cola_view.visible = self._active_tab == _TAB_COLA
        self._letra_view.visible = self._active_tab == _TAB_LETRA

    def set_tab(self, tab: str) -> None:
        normalized = str(tab or _TAB_COLA).lower()
        if normalized not in _VALID_TABS:
            normalized = _TAB_COLA
        self._active_tab = normalized
        _save_queue_prefs(tab=normalized)
        self._apply_tab_styles()
        self._letra_view.set_active_visibility(self._is_open and self._active_tab == _TAB_LETRA)
        if self._is_open and self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)
        try:
            self.update()
        except Exception:
            pass

    def toggle(self) -> None:
        self.set_open(not self._is_open)

    def set_open(self, open_state: bool) -> None:
        target = bool(open_state)
        self._is_open = target
        _save_queue_prefs(is_open=target)
        self._letra_view.set_active_visibility(target and self._active_tab == _TAB_LETRA)
        if target and self._active_tab == _TAB_COLA and self._queue_dirty:
            self._refresh_queue_view(update=False)
        if callable(self._on_open_change):
            try:
                self._on_open_change(target)
            except Exception:
                pass
        self._open_gen += 1
        gen = self._open_gen
        if target:
            if self.visible and self.width == PLAYER_QUEUE_W and self._body_box.opacity == 1.0:
                return
            # Primero se monta en el árbol con ancho 0; la animación de entrada
            # parte del frame siguiente para interpolar ancho 0 -> PLAYER_QUEUE_W.
            self.width = 0
            self._body_box.opacity = 0.0
            self.visible = True
            try:
                self.update()
            except Exception:
                pass
            try:
                self._page_ref.run_task(self._reveal_open, gen)
            except Exception:
                self._apply_open_state()
        else:
            self.width = 0
            self._body_box.opacity = 0.0
            try:
                self.update()
            except Exception:
                pass
            try:
                self._page_ref.run_task(self._hide_after_close, gen)
            except Exception:
                self.visible = False
                try:
                    self.update()
                except Exception:
                    pass

    def _apply_open_state(self) -> None:
        self.width = PLAYER_QUEUE_W
        self._body_box.opacity = 1.0
        try:
            self.update()
        except Exception:
            pass

    async def _reveal_open(self, gen: int) -> None:
        await asyncio.sleep(0.05)
        if gen != self._open_gen or not self._is_open:
            return
        self._apply_open_state()

    async def _hide_after_close(self, gen: int) -> None:
        await asyncio.sleep(MOTION_PANEL_MS / 1000)
        if gen != self._open_gen or self._is_open:
            return
        self.visible = False
        try:
            self.update()
        except Exception:
            pass

    def _on_queue_section_change(self, e) -> None:
        self._queue_section = str(getattr(e.control, "value", "up_next") or "up_next")
        self._render_limit = QUEUE_RENDER_WINDOW
        self._queue_dirty = True
        self.refresh()

    def _on_show_more(self, _e=None) -> None:
        self._render_limit += QUEUE_RENDER_WINDOW
        self._queue_dirty = True
        self.refresh()

    def _set_show_more_label(self, remaining: int) -> None:
        if remaining <= 0:
            self._show_more_wrap.visible = False
            return
        label = t("player.queue.show_more", n=remaining)
        content = getattr(self._show_more_btn, "content", None)
        controls = getattr(content, "controls", None)
        if isinstance(controls, list) and len(controls) >= 2 and hasattr(controls[1], "value"):
            controls[1].value = label
        elif hasattr(content, "value"):
            content.value = label
        self._show_more_wrap.visible = True

    def _on_reorder(self, e: ft.OnReorderEvent) -> None:
        old_idx = getattr(e, "old_index", None)
        new_idx = getattr(e, "new_index", None)
        if old_idx is None or new_idx is None:
            return
        base = self._up_next_offset
        self.player_bar.move_queue_item(base + int(old_idx), base + int(new_idx))

    def _build_row(
        self,
        queue_pos: int,
        item: PlayableTrack,
        is_current: bool,
        *,
        reorderable: bool = True,
        key_prefix: str = "",
    ) -> ft.Container:
        return build_queue_row(
            queue_pos,
            item,
            is_current,
            self.player_bar,
            reorderable=reorderable,
            key_prefix=key_prefix,
        )

    def _refresh_queue_view(self, *, update: bool = True) -> None:
        q = self.player_bar.queue
        items = q.ordered_tracks()
        cur = q.current
        cur_pos = int(getattr(q, "pos", -1))
        if cur is not None and not (0 <= cur_pos < len(items) and items[cur_pos] is cur):
            cur_pos = next((i for i, pt in enumerate(items) if pt is cur), -1)

        base_sig = (tuple(id(pt) for pt in items), cur_pos)
        if base_sig != self._last_queue_base_sig:
            self._last_queue_base_sig = base_sig
            self._render_limit = QUEUE_RENDER_WINDOW

        queue_sig = (base_sig, self._queue_section, self._render_limit)
        if not self._queue_dirty and queue_sig == self._last_queue_sig:
            return
        self._queue_dirty = False
        self._last_queue_sig = queue_sig

        self._count_txt.value = tn(
            "player.queue.track_count_one",
            "player.queue.track_count_other",
            len(items),
        )
        self._clear_btn.disabled = not items

        if not items:
            self._up_next_offset = 0
            self._now_playing_slot.content = None
            self._now_playing_wrap.visible = False
            self._section_toggle_wrap.visible = False
            self._list_view.controls = []
            self._history_list.controls = []
            self._list_view.visible = False
            self._history_list.visible = False
            self._section_empty_box.visible = False
            self._show_more_wrap.visible = False
            self._empty_box.visible = True
        else:
            self._row_gen += 1
            gen_prefix = f"p{self._row_gen}"
            self._empty_box.visible = False
            if cur is not None and cur_pos >= 0:
                self._now_playing_slot.content = self._build_row(
                    cur_pos, cur, True, reorderable=False, key_prefix=f"{gen_prefix}_cur"
                )
                self._now_playing_wrap.visible = True
                self._section_toggle_wrap.visible = True
                self._up_next_offset = cur_pos + 1
                up_next = [
                    (idx, items[idx])
                    for idx in range(cur_pos + 1, len(items))
                ]
                history = [
                    (idx, items[idx])
                    for idx in range(cur_pos - 1, -1, -1)
                ]
            else:
                self._now_playing_slot.content = None
                self._now_playing_wrap.visible = False
                self._section_toggle_wrap.visible = False
                self._up_next_offset = 0
                up_next = list(enumerate(items))
                history = []

            show_history = self._queue_section == "history" and self._section_toggle_wrap.visible
            limit = max(QUEUE_RENDER_WINDOW, int(self._render_limit))
            if show_history:
                self._list_view.controls = []
                self._list_view.visible = False
                visible_hist = history[:limit]
                history_rows: list[ft.Control] = []
                for idx, pt in visible_hist:
                    row = self._build_row(
                        idx, pt, False, reorderable=False, key_prefix=f"{gen_prefix}_h"
                    )
                    row.opacity = 0.78
                    history_rows.append(row)
                self._history_list.controls = history_rows
                self._history_list.visible = bool(history_rows)
                self._section_empty_txt.value = t("player.queue.empty_history")
                self._section_empty_box.visible = not history_rows
                self._set_show_more_label(len(history) - len(visible_hist))
            else:
                self._history_list.controls = []
                self._history_list.visible = False
                visible_next = up_next[:limit]
                self._list_view.controls = [
                    self._build_row(
                        idx, pt, False, reorderable=True, key_prefix=f"{gen_prefix}_n"
                    )
                    for idx, pt in visible_next
                ]
                self._list_view.visible = bool(visible_next)
                self._section_empty_txt.value = t("player.queue.empty_up_next")
                self._section_empty_box.visible = not visible_next
                self._set_show_more_label(len(up_next) - len(visible_next))

        if update:
            try:
                self.update()
            except Exception:
                pass

    def refresh(self) -> None:
        if not self._is_open:
            self._queue_dirty = True
            self._letra_view.refresh_track()
            return
        if self._active_tab != _TAB_COLA:
            self._queue_dirty = True
            self._letra_view.refresh_track()
            return
        self._refresh_queue_view(update=True)
        self._letra_view.refresh_track()
