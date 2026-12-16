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
from ui.theme.icons import PIcons, app_icon, app_icon_button, set_icon_button_state
from ui.components.context_menu import ContextMenuAction, wrap_with_context_menu
from ui.components.song_row import _thumb_content_for
from ui.theme.tokens import (
    ACCENT, ACCENT_HALO, BG_PANEL, BG_SURFACE, BORDER_MUTED,
    DECOR_LINE, FS_META, MOTION_ENTER_MS, MOTION_HOVER_MS,
    MOTION_PANEL_MS,
    PLAYER_QUEUE_W, RADIUS_SHARP, RADIUS_SM,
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
    selection_border,
    spawn_task,
    tab_underline,
    title_line_with_explicit,
)

_KEY_QUEUE_OPEN = "queue_panel_open"
_KEY_QUEUE_TAB = "queue_panel_tab"
_TAB_COLA = "cola"
_TAB_LETRA = "letra"
_VALID_TABS = (_TAB_COLA, _TAB_LETRA)
QUEUE_RENDER_WINDOW = 80
QUEUE_ROW_H = 52
_TAB_SPECS = (
    (_TAB_COLA, "player.tabs.queue", PIcons.QUEUE),
    (_TAB_LETRA, "player.tabs.lyrics", PIcons.QUOTES),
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


def _lyrics_allow_netease() -> bool:
    prov = str(_read_setting("get_lyrics_provider", "lyrics_provider", "lrclib") or "lrclib").lower()
    return prov == "lrclib"


def _import_lyrics_service() -> Any:
    try:
        from services import lyrics as lyrics_svc
        return lyrics_svc
    except ImportError:
        return None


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
                    width=18,
                    height=QUEUE_ROW_H - 12,
                    alignment=ft.Alignment.CENTER,
                    content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=DECOR_LINE),
                ),
            )
        )

    sub_text = (
        f"{artist} · {ext_badge}"
        if not bool(getattr(item, "is_stream", False)) and ext_badge
        else artist
    )
    title_ctrl = app_text(
        title,
        size=12,
        color=ACCENT if is_current else TEXT_PRIMARY,
        font_family=font_family_for(title, "bold" if is_current else "regular"),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    sub_ctrl = app_text(
        sub_text,
        size=FS_META,
        color=TEXT_MUTED,
        font_family=font_family_for(artist),
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
    )
    meta = ft.Container(
        expand=True,
        ink=True,
        padding=ft.Padding.only(left=SPACE_1),
        on_click=lambda _e, pos=queue_pos: player_bar.select_queue_index(pos),
        content=ft.Column(
            controls=[
                title_line_with_explicit(title_ctrl, bool(getattr(tr, "is_explicit", False))),
                sub_ctrl,
            ],
            spacing=SPACE_0,
            alignment=ft.MainAxisAlignment.CENTER,
        ),
    )

    thumb = ft.Container(
        width=36,
        height=36,
        border_radius=RADIUS_SHARP,
        bgcolor=BG_SURFACE,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        on_click=lambda _e, pos=queue_pos: player_bar.select_queue_index(pos),
        content=_thumb_content_for(tr.img_url, box=36, icon_size=15),
    )

    row_controls: list[ft.Control] = [*leading_controls, thumb, meta]

    remove_btn = app_icon_button(
        PIcons.X,
        size=13,
        icon_color=DECOR_LINE,
        hover_color_icon=ACCENT,
        tooltip=t("player.queue.remove_track"),
        on_click=lambda _e, pos=queue_pos: player_bar.remove_queue_index(pos),
        width=22,
        height=22,
    )
    row_controls.append(remove_btn)

    def _build_menu_actions() -> list[ContextMenuAction]:
        actions: list[ContextMenuAction] = []
        total = len(getattr(getattr(player_bar, "queue", None), "order", []) or [])
        if not is_current and hasattr(player_bar, "play_queue_item_next"):
            actions.append(
                ContextMenuAction(
                    label=t("player.queue.menu_play_next"),
                    icon=PIcons.QUEUE,
                    on_click=lambda pos=queue_pos: player_bar.play_queue_item_next(pos),
                )
            )
        if reorderable and queue_pos > 0:
            actions.append(
                ContextMenuAction(
                    label=t("player.queue.menu_move_up"),
                    icon=PIcons.ARROW_UP,
                    on_click=lambda pos=queue_pos: player_bar.move_queue_item(pos, pos - 1),
                )
            )
        if reorderable and queue_pos < total - 1:
            actions.append(
                ContextMenuAction(
                    label=t("player.queue.menu_move_down"),
                    icon=PIcons.ARROW_DOWN,
                    on_click=lambda pos=queue_pos: player_bar.move_queue_item(pos, pos + 1),
                )
            )
        if callable(getattr(player_bar, "_on_add_to_playlist", None)):
            actions.append(
                ContextMenuAction(
                    label=t("manage.catalog.add_to_playlist"),
                    icon=PIcons.PLUS,
                    on_click=lambda track=tr: player_bar.open_add_to_playlist(track),
                    divider_before=bool(actions),
                )
            )
        if hasattr(player_bar, "toggle_favorite_for_item"):
            is_fav = bool(
                getattr(player_bar, "is_item_favorite", lambda _it: False)(item)
            )
            actions.append(
                ContextMenuAction(
                    label=(
                        t("player.bar.favorite_remove")
                        if is_fav
                        else t("player.bar.favorite_add")
                    ),
                    icon=PIcons.HEART,
                    on_click=lambda it=item: player_bar.toggle_favorite_for_item(it),
                )
            )
        if (
            not bool(getattr(item, "is_stream", False))
            and item.path
            and hasattr(player_bar, "open_metadata_editor_for_item")
        ):
            actions.append(
                ContextMenuAction(
                    label=t("playlist_detail.menu.edit_metadata"),
                    icon=PIcons.PENCIL_SIMPLE,
                    on_click=lambda it=item: player_bar.open_metadata_editor_for_item(it),
                )
            )
        return actions

    inner_row = ft.Row(
        controls=row_controls,
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    row = ft.Container(
        key=stable_key,
        height=QUEUE_ROW_H,
        bgcolor=ACCENT_HALO if is_current else ft.Colors.TRANSPARENT,
        border=selection_border(is_current),
        padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
        content=wrap_with_context_menu(
            inner_row,
            _build_menu_actions,
            title=title,
            get_page=lambda: getattr(player_bar, "_page_ref", None),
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
        self._line_times: list[int] = []
        self._scroll_request: tuple[str, int] | None = None
        self._scroll_pending = False
        self._defer_publish = False
        self._line_controls: list[tuple[ft.Container, ft.Text, str, int]] = []
        # Las filas se reconstruyen enteras en cada render. Si la key se repite,
        # Flet 1.1.2 reconcilia el par y marca la instancia nueva como congelada
        # (§object_patch: `_frozen`), y luego `row.opacity` lanza
        # «Frozen controls cannot be updated.». La generación mantiene la key
        # única por render y conserva `scroll_to(scroll_key=...)`.
        self._row_gen = 0
        self._row_key_prefix = "lyr"
        self._translation: Any = None
        self._show_translation = False
        self._translating = False
        self._translate_gen = 0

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
        self._translate_txt = app_text(
            t("player.lyrics.translate_btn"),
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("medium"),
        )
        self._translate_icon = app_icon(PIcons.GLOBE, size=13, color=TEXT_MUTED)
        self._translate_btn = ft.Container(
            content=ft.Row(
                controls=[self._translate_icon, self._translate_txt],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                tight=True,
            ),
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=3),
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            ink=True,
            tooltip=t("player.lyrics.translate_tooltip"),
            on_click=self._on_translate_click,
        )
        self._footer = ft.Container(
            padding=ft.Padding.only(top=6),
            border=ft.Border.only(top=ft.BorderSide(0.6, BORDER_MUTED)),
            content=ft.Row(
                controls=[self._source_txt, self._translate_btn],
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
        self._isolated = True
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
        if self._actively_visible:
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
        self._actively_visible = False
        self._scroll_request = None
        self._fetch_gen += 1
        self._translate_gen += 1
        if hasattr(settings_store, "unsubscribe"):
            settings_store.unsubscribe(self._on_lyrics_settings_changed)

    def set_active_visibility(self, visible_flag: bool, *, publish: bool = True) -> None:
        visible_flag = bool(visible_flag)
        if visible_flag == self._actively_visible:
            return
        self._actively_visible = visible_flag
        if visible_flag:
            self._defer_publish = not publish
            try:
                before = self._row_gen
                self.refresh_track()
                if before == self._row_gen:
                    pos_ms = int(getattr(self.player_bar, "position_ms", 0) or 0)
                    self.sync_position(pos_ms, force=True)
            finally:
                self._defer_publish = False
        else:
            self._scroll_request = None

    def release_controls(self) -> None:
        """Libera los controles de versos de Flutter al cerrar el panel (conserva ``_lyrics_cache``)."""
        self._scroll_request = None
        if not self._scroll_col.controls and not self._line_controls:
            return
        self._scroll_col.controls = []
        self._scroll_col.visible = False
        self._line_controls = []
        self._line_times = []
        self._active_idx = -1
        self._loaded_key = None
        self._status = "empty"
        safe_update(self._scroll_col)

    @staticmethod
    def _track_key(cur: PlayableTrack | None) -> tuple | None:
        if cur is None:
            return None
        tr = cur.track
        return (cur.path, tr.id, tr.name, tr.artist)

    def refresh_track(self, *, force_reload: bool = False) -> None:
        if not self._actively_visible and not force_reload:
            return
        if not _lyrics_enabled():
            if self._status == "disabled" and not force_reload:
                return
            self._fetch_gen += 1
            self._loaded_key = None
            self._result = None
            self._render_state("disabled")
            return

        cur = self.player_bar.queue.current
        key = self._track_key(cur)
        if key is None:
            if self._status == "empty" and not force_reload:
                return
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

        import time as _time

        self._loaded_key = key
        now = _time.monotonic()
        last_ts = float(getattr(self, "_last_fetch_ts", 0.0) or 0.0)
        self._last_fetch_ts = now
        if force_reload or (now - last_ts) >= 0.35:
            self._start_fetch(cur, key, force_reload=force_reload)
            return
        from ui.components.widgets import debounce

        gen = self._fetch_gen
        def _start_deferred() -> None:
            if gen == self._fetch_gen:
                if self._actively_visible:
                    self._start_fetch(cur, key, force_reload=False)
                else:
                    self._loaded_key = None

        debounce(("lyrics_fetch", id(self)), _start_deferred, delay=0.18)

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
        allow_ne = _lyrics_allow_netease()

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
            if "allow_netease" in params:
                kwargs["allow_netease"] = allow_ne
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
                if not self._actively_visible:
                    self._loaded_key = None
                    return
                self._error_msg = str(exc) or t("player.lyrics.fetch_error")
                self._render_state("error")
                return

            if gen != self._fetch_gen:
                return
            if res is not None and not getattr(res, "error", ""):
                if len(self._cache) >= 64:
                    self._cache.pop(next(iter(self._cache)), None)
                self._cache[key] = res
            if not self._actively_visible:
                self._loaded_key = None
                return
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
        self._translation = None
        self._show_translation = False
        self._translating = False
        self._translate_gen += 1
        self._sync_translate_btn()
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
        self._scroll_request = None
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

    def _current_raw_lines(self) -> list[str]:
        res = self._result
        if res is None:
            return []
        lines = list(getattr(res, "lines", []) or [])
        if getattr(res, "synced", False) and lines:
            return [str(getattr(l, "text", "") or "").strip() or "♪" for l in lines]
        plain_text = str(getattr(res, "plain_text", "") or "").strip()
        if plain_text:
            return [ln for ln in plain_text.splitlines() if ln.strip()]
        return [str(getattr(l, "text", "") or "") for l in lines if str(getattr(l, "text", "") or "").strip()]

    def _sync_translate_btn(self) -> None:
        if not hasattr(self, "_translate_btn"):
            return
        if self._translating:
            self._translate_txt.value = t("player.lyrics.translate_loading")
            self._translate_txt.color = ACCENT
            self._translate_icon.color = ACCENT
            self._translate_btn.border = ft.Border.all(0.8, ACCENT)
        elif self._translation is not None and getattr(self._translation, "same_language", False):
            self._translate_txt.value = t("player.lyrics.translate_same_lang")
            self._translate_txt.color = TEXT_MUTED
            self._translate_icon.color = TEXT_MUTED
            self._translate_btn.border = ft.Border.all(0.8, BORDER_MUTED)
        elif self._show_translation:
            self._translate_txt.value = t("player.lyrics.translate_original")
            self._translate_txt.color = ACCENT
            self._translate_icon.color = ACCENT
            self._translate_btn.border = ft.Border.all(0.8, ACCENT)
        else:
            self._translate_txt.value = t("player.lyrics.translate_btn")
            self._translate_txt.color = TEXT_MUTED
            self._translate_icon.color = TEXT_MUTED
            self._translate_btn.border = ft.Border.all(0.8, BORDER_MUTED)

    def _rerender_with_translation(self) -> None:
        res = self._result
        if res is None:
            return
        tr_lines = (
            list(getattr(self._translation, "lines", []) or [])
            if self._show_translation and self._translation is not None
            else None
        )
        lines = list(getattr(res, "lines", []) or [])
        source = str(getattr(res, "source", "") or "")
        if getattr(res, "synced", False) and lines:
            self._render_synced(lines, source, translations=tr_lines)
        else:
            plain_lines = self._current_raw_lines()
            if plain_lines:
                self._render_plain(plain_lines, source, translations=tr_lines)

    def _on_translate_click(self, _e=None) -> None:
        if self._translating or self._result is None:
            return
        from core.i18n import get_language

        target_lang = get_language()
        if (
            self._translation is not None
            and getattr(self._translation, "target_lang", "") == target_lang
            and not getattr(self._translation, "error", "")
        ):
            if getattr(self._translation, "same_language", False):
                return
            self._show_translation = not self._show_translation
            self._sync_translate_btn()
            self._rerender_with_translation()
            return

        raw_lines = self._current_raw_lines()
        if not raw_lines:
            return
        self._translating = True
        self._translate_gen += 1
        tgen = self._translate_gen
        fgen = self._fetch_gen
        self._sync_translate_btn()
        self._safe_update()

        async def _run() -> None:
            lyrics_svc = _import_lyrics_service()
            res = await asyncio.to_thread(
                lyrics_svc.translate_lyrics_lines,
                raw_lines,
                target_lang,
            )
            if tgen != self._translate_gen or fgen != self._fetch_gen:
                return
            self._translating = False
            if res.error:
                self._translation = None
                self._show_translation = False
                self._sync_translate_btn()
                self._safe_update()
                return
            self._translation = res
            self._show_translation = not res.same_language and bool(res.lines)
            self._sync_translate_btn()
            if self._show_translation:
                self._rerender_with_translation()
            else:
                self._safe_update()

        if spawn_task(_run()) is None:
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(_run)
                except Exception:
                    self._translating = False
                    self._sync_translate_btn()
                    self._safe_update()

    def _render_plain(self, lines: list[str], source: str, *, translations: list[str] | None = None) -> None:
        self._scroll_request = None
        self._status = "plain"
        self._active_idx = -1
        self._line_controls.clear()
        size = 19 if self._large else 13
        tr_size = 14 if self._large else 11
        controls: list[ft.Control] = []
        for idx, line in enumerate(lines):
            orig = app_text(
                line,
                size=size,
                color=TEXT_PRIMARY,
                font_family=font_family_for(line),
                opacity=0.88,
            )
            tr_str = translations[idx] if translations and idx < len(translations) else ""
            if tr_str:
                body: ft.Control = ft.Column(
                    controls=[
                        orig,
                        app_text(
                            tr_str,
                            size=tr_size,
                            color=TEXT_MUTED,
                            font_family=font_family_for(tr_str),
                            opacity=0.82,
                        ),
                    ],
                    spacing=2,
                    tight=True,
                )
            else:
                body = orig
            controls.append(
                ft.Container(
                    padding=ft.Padding.symmetric(horizontal=4, vertical=4),
                    content=body,
                )
            )
        self._scroll_col.controls = controls
        self._scroll_col.visible = True
        self._state_box.visible = False
        source_label = (
            t(_SOURCE_LABELS[source])
            if source in _SOURCE_LABELS
            else (source or t("player.lyrics.source_local"))
        )
        self._source_txt.value = t("player.lyrics.source_prefix", source=source_label)
        self._sync_translate_btn()
        self._footer.visible = True
        self._safe_update()

    def _render_synced(self, lines: list[Any], source: str, *, translations: list[str] | None = None) -> None:
        self._status = "synced"
        self._active_idx = -2  # fuerza el estilo inicial de todas las filas
        self._line_times = []
        self._scroll_request = None
        self._line_controls.clear()
        self._row_gen += 1
        self._row_key_prefix = f"lyr{self._row_gen}"
        size = 24 if self._large else 15
        tr_size = 15 if self._large else 11
        pad_top = 140 if self._large else 110
        pad_bottom = 260 if self._large else 180
        reduce = _is_reduce_motion()
        seek_fn = getattr(self.player_bar, "seek_to", None)

        controls: list[ft.Control] = [
            ft.Container(
                key=ft.ScrollKey(f"{self._row_key_prefix}_top"),
                height=pad_top,
            )
        ]
        for idx, line in enumerate(lines):
            text = str(getattr(line, "text", "") or "").strip() or "♪"
            time_ms = int(getattr(line, "time_ms", 0) or 0)
            txt = app_text(
                text,
                size=size,
                color=TEXT_MUTED,
                font_family=font_family_for(text),
            )
            tr_str = translations[idx] if translations and idx < len(translations) else ""
            tr_txt: ft.Text | None = None
            if tr_str:
                tr_txt = app_text(
                    tr_str,
                    size=tr_size,
                    color=ft.Colors.with_opacity(0.35 * 0.82, TEXT_MUTED),
                    font_family=font_family_for(tr_str),
                )
                row_body: ft.Control = ft.Column(
                    controls=[txt, tr_txt],
                    spacing=2,
                    tight=True,
                )
            else:
                row_body = txt
            # Atenuación directa en color (0 saveLayer en Flutter; evita 40-80 AnimatedOpacity)
            row = ft.Container(
                key=ft.ScrollKey(f"{self._row_key_prefix}_{idx}"),
                padding=ft.Padding.symmetric(horizontal=6, vertical=4 if self._large else 2),
                border_radius=RADIUS_SHARP,
                ink=callable(seek_fn),
                on_click=(lambda _e, ms=time_ms: seek_fn(ms)) if callable(seek_fn) else None,
                content=row_body,
                data=tr_txt,
            )
            self._line_times.append(time_ms)
            self._line_controls.append((row, txt, text, time_ms))
            controls.append(row)
        controls.append(ft.Container(height=pad_bottom))

        self._scroll_col.controls = controls
        self._scroll_col.visible = True
        self._state_box.visible = False
        source_label = (
            t(_SOURCE_LABELS[source])
            if source in _SOURCE_LABELS
            else (source or t("player.lyrics.source_synced"))
        )
        self._source_txt.value = t("player.lyrics.source_prefix", source=source_label)
        self._sync_translate_btn()
        self._footer.visible = True
        pos_ms = int(getattr(self.player_bar, "position_ms", 0) or 0)
        self.sync_position(pos_ms, force=True, new_rows=True)

    def _on_position(self, pos_ms: int, _dur_ms: int) -> None:
        if not self._actively_visible:
            return
        self.sync_position(pos_ms, force=False)

    def sync_position(self, pos_ms: int, *, force: bool = False, new_rows: bool = False) -> None:
        if self._status != "synced" or not self._line_controls:
            return
        idx = bisect_right(self._line_times, pos_ms) - 1
        previous = self._active_idx
        if idx == previous and not force:
            return
        self._active_idx = idx
        changed: list[ft.Control] = []
        # Los estilos son constantes fuera de la franja del verso activo.
        # Un avance normal toca seis filas; un seek largo toca el intervalo
        # atravesado, y entrar/salir del estado pre-letra toca todas.
        if idx != previous:
            if min(idx, previous) < 0:
                lo, hi = 0, len(self._line_controls)
            else:
                lo = max(0, min(idx, previous) - 2)
                hi = min(len(self._line_controls), max(idx, previous) + 3)
            for i in range(lo, hi):
                row, txt, raw_text, _ms = self._line_controls[i]
                delta = i - idx
                if idx < 0:
                    opacity, color = 0.45, TEXT_MUTED
                elif delta == 0:
                    opacity, color = 1.0, TEXT_PRIMARY
                elif delta < 0:
                    past = -delta
                    opacity, color = (0.28 if past == 1 else 0.14 if past == 2 else 0.06), TEXT_MUTED
                elif delta == 1:
                    opacity, color = 0.58, TEXT_PRIMARY
                elif delta == 2:
                    opacity, color = 0.38, TEXT_MUTED
                else:
                    opacity, color = 0.24, TEXT_MUTED
                styled_color = color if opacity >= 1.0 else ft.Colors.with_opacity(opacity, color)
                if txt.color == styled_color and not new_rows:
                    continue
                txt.color = styled_color
                tr_txt = row.data if isinstance(row.data, ft.Text) else None
                if tr_txt is not None:
                    tr_txt.color = ft.Colors.with_opacity(round(opacity * 0.82, 3), TEXT_MUTED)
                # Solo cambia el peso tipográfico al entrar/salir de la activa.
                if new_rows or i in (idx, previous):
                    txt.font_family = font_family_for(raw_text, "bold") if i == idx else font_family_for(raw_text)
                changed.append(row)

        if new_rows:
            self._safe_update()
        elif changed and self._actively_visible and not self._defer_publish and is_mounted(self):
            if len(changed) > 6:
                # Flet envía un patch por control: en un seek largo es más
                # barato un único diff de la columna que cientos de envíos.
                self._safe_update()
            else:
                try:
                    self.page.update(*changed)
                except Exception:
                    self._safe_update()

        if idx >= 0 and self._actively_visible:
            target = f"{self._row_key_prefix}_{idx - 2}" if idx >= 2 else f"{self._row_key_prefix}_top"
            if force or idx != previous:
                self._request_scroll(target, 0 if force or _is_reduce_motion() else MOTION_PANEL_MS)
        elif idx < 0 and previous >= 0 and self._actively_visible:
            self._request_scroll(f"{self._row_key_prefix}_top", 0)

    def _request_scroll(self, target: str, duration: int) -> None:
        # Coalesce mientras se monta el panel o llegan varios seeks; no
        # programar un RPC sobre una columna que ya se ocultó.
        self._scroll_request = (target, duration)
        if self._scroll_pending:
            return

        async def _scroll_latest() -> None:
            try:
                await asyncio.sleep(1 / 60)
                request = self._scroll_request
                self._scroll_request = None
                if request is None or not self._actively_visible or not is_mounted(self._scroll_col):
                    return
                key, dur = request
                await self._scroll_col.scroll_to(
                    scroll_key=key, duration=dur, curve=ft.AnimationCurve.EASE_IN_OUT,
                )
            except Exception:
                pass
            finally:
                self._scroll_pending = False
                if self._scroll_request is not None and self._actively_visible:
                    self._request_scroll(*self._scroll_request)

        self._scroll_pending = True
        if spawn_task(_scroll_latest()) is None:
            run_task = getattr(self._page_ref, "run_task", None)
            if isinstance(self._page_ref, ft.Page) and callable(run_task):
                try:
                    run_task(_scroll_latest)
                    return
                except Exception:
                    pass
            self._scroll_pending = False
            self._scroll_request = None

    def _safe_update(self) -> None:
        if not self._defer_publish:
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
        self._compact_full: bool = False
        self._active_tab: str = init_tab
        self._open_gen: int = 0

        self._count_txt = app_text(
            tn("player.queue.track_count_one", "player.queue.track_count_other", 0),
            size=11,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        )
        self._autoplay_btn = app_icon_button(
            glyph="∞",
            size=16,
            icon_color=ACCENT if getattr(player_bar, "autoplay", False) else TEXT_MUTED,
            tooltip=t("player.radio.on" if getattr(player_bar, "autoplay", False) else "player.radio.off"),
            on_click=lambda _e: getattr(self.player_bar, "toggle_autoplay", lambda: None)(),
            width=30,
            height=30,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, ACCENT if getattr(player_bar, "autoplay", False) else BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )
        self._autoplay_btn.icon_text.font_family = FONT_TEXT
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
            item_extent=QUEUE_ROW_H,
            build_controls_on_demand=True,
            show_default_drag_handles=False,
            on_reorder=self._on_reorder,
            expand=True,
            padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=SPACE_1),
        )

        self._history_list = ft.ListView(
            item_extent=QUEUE_ROW_H,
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
                        self._autoplay_btn,
                        self._clear_btn,
                    ],
                    spacing=SPACE_1,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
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
        from ui.mobile import is_compact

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

        # En modo compacto / móvil la cola se abre en un BottomSheet en lugar
        # del panel lateral de empuje de 340 px.
        if is_compact(self._page_ref):
            self._set_open_mobile_sheet(target)
            return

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
                self._release_hidden_controls()
                try:
                    self.update()
                except Exception:
                    pass

    def _set_open_mobile_sheet(self, target: bool) -> None:
        """Abre o cierra la cola/letra dentro de un ``ft.BottomSheet`` en modo compacto."""
        sheet = getattr(self, "_mobile_sheet", None)
        if not target:
            if sheet is not None:
                try:
                    sheet.open = False
                    safe_update(sheet)
                except Exception:
                    pass
                self._mobile_sheet = None
            return

        self._body_box.width = None
        self._body_box.expand = True
        self._body_box.opacity = 1.0
        sheet_h = 520
        try:
            raw_h = float(getattr(self._page_ref, "height", 0) or 0)
            if raw_h > 0:
                sheet_h = max(360, int(raw_h * 0.72))
        except (TypeError, ValueError):
            pass

        def _on_dismiss(_e=None) -> None:
            self._mobile_sheet = None
            if self._is_open:
                self._is_open = False
                self._letra_view.set_active_visibility(False)
                if callable(self._on_open_change):
                    try:
                        self._on_open_change(False)
                    except Exception:
                        pass

        sheet = ft.BottomSheet(
            content=ft.SafeArea(
                avoid_intrusions_top=False,
                content=ft.Container(
                    content=self._body_box,
                    height=sheet_h,
                    bgcolor=BG_PANEL,
                    padding=ft.Padding.only(bottom=SPACE_2),
                ),
            ),
            bgcolor=BG_PANEL,
            dismissible=True,
            draggable=True,
            show_drag_handle=True,
            use_safe_area=True,
            scrollable=False,
            on_dismiss=_on_dismiss,
        )
        self._mobile_sheet = sheet
        try:
            self._page_ref.show_dialog(sheet)
        except Exception:
            sheet.open = True
            overlay = getattr(self._page_ref, "overlay", None)
            if isinstance(overlay, list) and sheet not in overlay:
                overlay.append(sheet)
            safe_update(self._page_ref)

    def set_compact_full(self, compact: bool, *, update: bool = True) -> None:
        """En ventanas estrechas el panel abierto ocupa todo el ancho disponible."""
        target = bool(compact)
        if target == self._compact_full and (
            (target and self._is_open and self.expand is True)
            or (not target and self.expand is None)
        ):
            return
        self._compact_full = target
        if self._is_open:
            if target:
                self.animate = None
                self.width = None
                self.expand = True
                self._body_box.width = None
                self._body_box.expand = True
                self._body_box.opacity = 1.0
            else:
                self.expand = None
                self.width = PLAYER_QUEUE_W
                self._body_box.expand = None
                self._body_box.width = PLAYER_QUEUE_W
                self.animate = (
                    None
                    if _is_reduce_motion()
                    else ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT)
                )
        else:
            self.expand = None
            self.width = 0
            self._body_box.expand = None
            self._body_box.width = PLAYER_QUEUE_W
        if update:
            safe_update(self)

    def _apply_open_state(self) -> None:
        if self._compact_full:
            self.width = None
            self.expand = True
            self._body_box.width = None
            self._body_box.expand = True
        else:
            self.expand = None
            self.width = PLAYER_QUEUE_W
            self._body_box.expand = None
            self._body_box.width = PLAYER_QUEUE_W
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

    def _release_hidden_controls(self) -> None:
        """Vacía filas de cola y letra cuando el sidebar queda cerrado para liberar RAM en Flutter."""
        self._letra_view.release_controls()
        if self._list_view.controls:
            self._list_view.controls = []
        if self._history_list.controls:
            self._history_list.controls = []
        self._queue_dirty = True

    async def _hide_after_close(self, gen: int) -> None:
        await asyncio.sleep(MOTION_PANEL_MS / 1000)
        if gen != self._open_gen or self._is_open:
            return
        self.visible = False
        self._release_hidden_controls()
        try:
            self.update()
        except Exception:
            pass

    def _on_queue_section_change(self, e) -> None:
        self._queue_section = str(getattr(e.control, "value", "up_next") or "up_next")
        self._queue_dirty = True
        self.refresh()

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

        ap_on = bool(getattr(self.player_bar, "autoplay", False))
        set_icon_button_state(self._autoplay_btn, color=ACCENT if ap_on else TEXT_MUTED)
        self._autoplay_btn.icon_text.font_family = FONT_TEXT
        self._autoplay_btn.border = ft.Border.all(1, ACCENT if ap_on else BORDER_MUTED)
        self._autoplay_btn.tooltip = t("player.radio.on" if ap_on else "player.radio.off")
        queue_sig = (base_sig, self._queue_section, ap_on)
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
            self._section_toggle_wrap.visible = False
            self._list_view.controls = []
            self._history_list.controls = []
            self._list_view.visible = False
            self._history_list.visible = False
            self._section_empty_box.visible = False
            self._empty_box.visible = True
        else:
            self._row_gen += 1
            gen_prefix = f"p{self._row_gen}"
            self._empty_box.visible = False
            if cur is not None and cur_pos >= 0:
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
                self._section_toggle_wrap.visible = False
                self._up_next_offset = 0
                up_next = list(enumerate(items))
                history = []

            show_history = self._queue_section == "history" and self._section_toggle_wrap.visible
            if show_history:
                self._list_view.controls = []
                self._list_view.visible = False
                visible_hist = history[:QUEUE_RENDER_WINDOW]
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
            else:
                self._history_list.controls = []
                self._history_list.visible = False
                visible_next = up_next[:QUEUE_RENDER_WINDOW]
                self._list_view.controls = [
                    self._build_row(
                        idx, pt, False, reorderable=True, key_prefix=f"{gen_prefix}_n"
                    )
                    for idx, pt in visible_next
                ]
                self._list_view.visible = bool(visible_next)
                self._section_empty_txt.value = t("player.queue.empty_up_next")
                self._section_empty_box.visible = not visible_next

        if update:
            try:
                self.update()
            except Exception:
                pass

    def refresh(self) -> None:
        if not self._is_open:
            self._queue_dirty = True
            return
        if self._active_tab != _TAB_COLA:
            self._queue_dirty = True
            self._letra_view.refresh_track()
            return
        self._refresh_queue_view(update=True)
