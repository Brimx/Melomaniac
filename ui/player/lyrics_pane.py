"""ui/player/lyrics_pane.py — Vista de letras sincronizadas o planas, compartida por la cola y la escena."""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from bisect import bisect_right
from typing import Any

import flet as ft

from core.i18n import t
from core.playback import PlayableTrack
from services import settings_store
from ui.components.widgets import app_text, empty_state, is_mounted, safe_update, spawn_task
from ui.theme.fonts import classify_script, font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BORDER_MUTED,
    FS_META,
    LYRIC_WORD_FILL_MAX_MS,
    LYRIC_WORD_FILL_MIN_MS,
    LYRIC_WORD_RISE,
    MOTION_ENTER_MS,
    MOTION_HOVER_MS,
    MOTION_PANEL_MS,
    RADIUS_SHARP,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_SOURCE_LABELS = {
    "local_lrc": "player.lyrics.source_local_lrc",
    "embedded": "player.lyrics.source_embedded",
    "cache": "player.lyrics.source_cache",
    "lrclib": "player.lyrics.source_lrclib",
}
_WORD_BACKSTEP_MS = 400  # retroceso menor = vaivén del reloj, no un salto
_WORD_MAX_AHEAD_MS = 600  # cuánto se estima sin una posición real nueva
_WORD_MOUNT_S = 0.03  # la animación implícita solo corre sobre un widget ya construido


def _group_units(words: tuple) -> tuple[tuple[int, str], ...]:
    """Une sílabas en palabras (wrap no las parte); cada token CJK/kana va solo."""
    units: list[tuple[int, str]] = []
    start, text = 0, ""
    for w in words:
        cjk = classify_script(w.text) == "cjk"
        if cjk and text:
            units.append((start, text))
            text = ""
        start = start if text else w.time_ms
        text += w.text
        if cjk or text[-1:].isspace():
            units.append((start, text))
            text = ""
    if text:
        units.append((start, text))
    return tuple(units)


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
        self._line_words: list[tuple] = []
        self._has_words = False
        self._word_row = -1  # fila pintada por palabras
        self._word_idx = -1
        self._word_hold = 0.0  # no animar antes de que Flutter monte la fila
        self._word_size = 0
        self._units: list[tuple[ft.Container, ft.Container, ft.Container]] = []
        self._line_slots: list[ft.Container | None] = []  # hueco del verso con palabras
        self._painted_ms = 0
        self._anchor = (0, 0.0)  # (posición real, time.monotonic)
        self._word_gen = 0
        self._word_clock_gen = -1  # generación de la tarea viva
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
            font_family=mono_family("regular"),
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
        self._reset_words()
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
            self._word_gen += 1
            self._units = []  # al volver, sync forzado reconstruye la fila

    def release_controls(self) -> None:
        """Libera los controles de versos de Flutter al cerrar el panel (conserva ``_lyrics_cache``)."""
        self._scroll_request = None
        self._reset_words()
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
            if "want_words" in params:
                kwargs["want_words"] = True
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
        self._reset_words()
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
            from services.network_state import current_network_state
            from ui.components.widgets import notify

            if not current_network_state().connected:
                if tgen != self._translate_gen or fgen != self._fetch_gen:
                    return
                self._translating = False
                self._translation = None
                self._show_translation = False
                self._sync_translate_btn()
                self._safe_update()
                notify(self._page_ref, t("player.lyrics.translate_offline"), kind="warn")
                return
            lyrics_svc = _import_lyrics_service()
            if lyrics_svc is None:
                if tgen != self._translate_gen or fgen != self._fetch_gen:
                    return
                self._translating = False
                self._sync_translate_btn()
                self._safe_update()
                notify(self._page_ref, t("player.lyrics.translate_error"), kind="error")
                return
            try:
                res = await asyncio.to_thread(
                    lyrics_svc.translate_lyrics_lines,
                    raw_lines,
                    target_lang,
                )
            except Exception:
                res = None
            if tgen != self._translate_gen or fgen != self._fetch_gen:
                return
            self._translating = False
            if res is None or getattr(res, "error", ""):
                self._translation = None
                self._show_translation = False
                self._sync_translate_btn()
                self._safe_update()
                err_key = (
                    "player.lyrics.translate_offline"
                    if not current_network_state().connected
                    else "player.lyrics.translate_error"
                )
                notify(self._page_ref, t(err_key), kind="error")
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
        self._reset_words()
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
        self._reset_words()
        self._line_words = [_group_units(getattr(line, "words", ()) or ()) for line in lines]
        self._has_words = any(self._line_words)
        self._row_gen += 1
        self._row_key_prefix = f"lyr{self._row_gen}"
        size = 24 if self._large else 15
        tr_size = 15 if self._large else 11
        self._word_size = size
        pad_top = 140 if self._large else 110
        pad_bottom = 260 if self._large else 180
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
            slot = ft.Container(content=txt) if self._line_words[idx] else None
            self._line_slots.append(slot)
            if tr_str:
                tr_txt = app_text(
                    tr_str,
                    size=tr_size,
                    color=ft.Colors.with_opacity(0.35 * 0.82, TEXT_MUTED),
                    font_family=font_family_for(tr_str),
                )
                row_body: ft.Control = ft.Column(
                    controls=[slot or txt, tr_txt],
                    spacing=2,
                    tight=True,
                )
            else:
                row_body = slot or txt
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
        self._anchor = (pos_ms, time.monotonic())
        self.sync_position(pos_ms, force=False)
        self._ensure_word_clock()

    def sync_position(self, pos_ms: int, *, force: bool = False, new_rows: bool = False) -> None:
        if self._status != "synced" or not self._line_controls:
            return
        words_on = self._has_words and not _is_reduce_motion()
        if words_on:
            if force:
                self._anchor = (pos_ms, time.monotonic())
            elif 0 < self._painted_ms - pos_ms < _WORD_BACKSTEP_MS:
                return
            self._painted_ms = pos_ms
        idx = bisect_right(self._line_times, pos_ms) - 1
        previous = self._active_idx
        painted = self._paint_words(idx if words_on else -1, pos_ms, force)
        if idx == previous and not force:
            # Avance de palabra: solo viaja la unidad afectada.
            if painted and self._can_publish():
                try:
                    self.page.update(*painted)
                except Exception:
                    self._safe_update()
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

        for ctrl in painted:
            if ctrl not in changed:
                changed.append(ctrl)
        if new_rows:
            self._safe_update()
        elif changed and self._can_publish():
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

    def _can_publish(self) -> bool:
        return self._actively_visible and not self._defer_publish and is_mounted(self)

    def _reset_words(self) -> None:
        """Olvida las palabras pintadas e invalida el reloj en curso."""
        self._word_gen += 1
        self._line_words = []
        self._line_slots = []
        self._units = []
        self._has_words = False
        self._word_row = self._word_idx = -1
        self._painted_ms = 0

    def _paint_words(self, idx: int, pos_ms: int, force: bool) -> list[ft.Control]:
        """Pinta por palabras la fila ``idx`` (-1: ninguna). Devuelve lo que hay que publicar."""
        units = self._line_words[idx] if 0 <= idx < len(self._line_words) else ()
        target = idx if units else -1
        word_idx = bisect_right([u[0] for u in units], pos_ms) - 1
        same = target == self._word_row
        if same and target < 0:
            return []
        # Solo se anima reproduciendo; seek forzado, panel recién abierto o pausa: completo.
        live = not force and self._word_clock_ok(self._word_gen)
        if same and not force and word_idx >= self._word_idx and (live or word_idx == self._word_idx):
            if word_idx == self._word_idx or time.monotonic() < self._word_hold:
                return []
            boxes = [
                self._sing(i, MOTION_HOVER_MS if i < word_idx else self._fill_ms(i, pos_ms=pos_ms))
                for i in range(self._word_idx + 1, word_idx + 1)
            ]
            self._word_idx = word_idx
            return boxes

        touched: list[ft.Control] = []
        if self._word_row >= 0 and not same:
            row, txt, _raw, _ms = self._line_controls[self._word_row]
            self._line_slots[self._word_row].content = txt
            touched.append(row)
        self._word_row, self._word_idx = target, word_idx
        self._units = []
        self._word_hold = 0.0
        if target >= 0:
            # Línea que acaba de empezar: se monta pendiente y el reloj arranca las palabras.
            if not same and live and pos_ms - self._line_times[target] <= _WORD_MAX_AHEAD_MS:
                self._word_idx = -1
                self._word_hold = time.monotonic() + _WORD_MOUNT_S
            self._line_slots[target].content = self._build_units(target, self._word_idx)
            touched.append(self._line_controls[target][0])
        return touched

    def _build_units(self, row: int, sung: int) -> ft.Row:
        """Fila de palabras; hasta ``sung`` ya rellenas.

        Cada una lleva dos recortes complementarios, brillante y tenue. Nunca se superponen:
        dos capas del mismo texto suman sus bordes y pegan la tilde a la letra.
        """
        family = font_family_for(self._line_controls[row][2], "bold")
        # Se lee al construir: el cambio de tema reescribe los tokens del módulo.
        bright = TEXT_PRIMARY
        dim = ft.Colors.with_opacity(0.62, TEXT_PRIMARY)
        rise = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
        for i, (_ms, word) in enumerate(self._line_words[row]):
            done = i <= sung
            fill = ft.Animation(self._fill_ms(i, row), ft.AnimationCurve.LINEAR)
            text, lit = (
                app_text(word, size=self._word_size, color=c, font_family=family, no_wrap=True)
                for c in (dim, bright)
            )
            # Cada recorte se desliza y su texto va al revés: la letra se queda quieta.
            layers = []
            for content, shift in ((text, 1 if done else 0), (lit, 0 if done else -1)):
                inner = ft.Container(content, offset=ft.Offset(-shift, 0), animate_offset=fill)
                clip = ft.Container(
                    inner,
                    clip_behavior=ft.ClipBehavior.HARD_EDGE,
                    offset=ft.Offset(shift, 0),
                    animate_offset=fill,
                )
                layers.append((clip, inner))
            box = ft.Container(
                ft.Stack([clip for clip, _inner in layers]),
                offset=ft.Offset(0, 0 if done else LYRIC_WORD_RISE),
                animate_offset=rise,
            )
            self._units.append((box, *layers))
        return ft.Row([u[0] for u in self._units], wrap=True, spacing=0, run_spacing=0)

    def _sing(self, i: int, ms: int) -> ft.Container:
        box, *layers = self._units[i]
        fill = ft.Animation(ms, ft.AnimationCurve.LINEAR)
        for (clip, inner), shift in zip(layers, (1, 0)):
            clip.animate_offset = inner.animate_offset = fill
            clip.offset = ft.Offset(shift, 0)
            inner.offset = ft.Offset(-shift, 0)
        box.offset = ft.Offset(0, 0)
        return box

    def _fill_ms(self, i: int, row: int | None = None, pos_ms: int = 0) -> int:
        """Duración del relleno: hasta la palabra (o línea) siguiente, con topes.

        Si la palabra empieza tarde (``pos_ms``), se acorta para no solaparse con la siguiente.
        """
        row = self._word_row if row is None else row
        units = self._line_words[row]
        if i + 1 < len(units):
            span = units[i + 1][0] - units[i][0]
        elif row + 1 < len(self._line_times):
            span = self._line_times[row + 1] - units[i][0]
        else:
            span = LYRIC_WORD_FILL_MAX_MS
        span = min(LYRIC_WORD_FILL_MAX_MS, span) - max(0, pos_ms - units[i][0])
        span = max(LYRIC_WORD_FILL_MIN_MS, span)
        return int(span / self._speed())

    def _speed(self) -> float:
        get_fx = getattr(self.player_bar, "get_audio_effects", None)
        return float(get_fx().speed) if callable(get_fx) else 1.0

    def _word_clock_ok(self, gen: int) -> bool:
        bar = self.player_bar
        return bool(
            gen == self._word_gen
            and self._status == "synced"
            and self._has_words
            and self._actively_visible
            and getattr(bar, "is_playing", False)
            and not getattr(bar, "_ui_suspended", False)
            and not getattr(bar, "_scrubbing", False)
            and not _is_reduce_motion()
        )

    def _ensure_word_clock(self) -> None:
        gen = self._word_gen
        if self._word_clock_gen == gen or not self._word_clock_ok(gen):
            return
        if spawn_task(self._run_word_clock(gen)) is not None:
            self._word_clock_gen = gen

    async def _run_word_clock(self, gen: int) -> None:
        """Estima la posición entre los avisos del reproductor (cada 250 ms)."""
        try:
            while self._word_clock_ok(gen):
                speed = self._speed()
                anchor_ms, anchor_at = self._anchor
                ahead = (time.monotonic() - anchor_at) * 1000.0 * speed
                pos = anchor_ms + int(min(ahead, _WORD_MAX_AHEAD_MS))
                self.sync_position(pos)
                await asyncio.sleep(self._word_wait_s(max(pos, self._painted_ms), speed, ahead))
        finally:
            if self._word_clock_gen == gen:
                self._word_clock_gen = -1

    def _word_wait_s(self, pos_ms: int, speed: float, ahead_ms: float) -> float:
        """Segundos hasta la próxima palabra o línea, entre 20 y 500 ms."""
        if ahead_ms >= _WORD_MAX_AHEAD_MS:
            return 0.1  # tope alcanzado: esperar la posición real sin girar en vacío
        limits = self._line_times[self._active_idx + 1 : self._active_idx + 2]
        if 0 <= self._word_row == self._active_idx:
            limits += [u[0] for u in self._line_words[self._word_row][self._word_idx + 1 :][:1]]
        wait = (min(limits) - pos_ms) / speed / 1000.0 if limits else 0.5
        return min(0.5, max(0.02, wait))

    def _request_scroll(self, target: str, duration: int) -> None:
        # Coalesce mientras se monta el panel o llegan varios seeks; no
        # programar un RPC sobre una columna que ya se ocultó.
        self._scroll_request = (target, duration)
        if self._scroll_pending:
            return

        async def _scroll_latest() -> None:
            cancelled = False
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
            except asyncio.CancelledError:
                cancelled = True
                raise
            except Exception:
                pass
            finally:
                self._scroll_pending = False
                if not cancelled and self._scroll_request is not None and self._actively_visible:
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
