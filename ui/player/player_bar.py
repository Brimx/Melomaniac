"""
ui/player_bar.py — Barra de reproducción global integrada con flet-audio
════════════════════════════════════════════════════════════════════════
Control visual propio sobre una única instancia de ``flet_audio.Audio``
registrada en ``page.services``. Toda la lógica de cola vive en
``core/playback.py``.

Desde ``flet-audio`` 1.1.2 (#6133) el servicio ``Audio`` se crea una sola
vez sin ``src`` al inicializar la barra y cada reproducción actualiza
``src`` + ``update()`` + ``play(0)``.
"""

from __future__ import annotations

import asyncio
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Callable

import flet as ft
import flet_audio as fta

from core.i18n import t
from core.models import Track
from core.playback import (
    PlayableTrack,
    PlayQueue,
    RepeatMode,
    build_playable_track,
    build_pending_stream_track,
    build_stream_playable_track,
    build_playable_for_track,
    deserialize_playback_item,
    serialize_playback_item,
)
from core.radio import select_radio_tracks
from engine.download_search import (
    invalidate_stream_cache,
    resolve_stream_info,
    search_playback_candidates,
)
from services.radio import get_radio_candidates
from services.mpris_service import MPRISService
from services import settings_store
from ui.theme.fonts import (
    FONT_HEADLINE_BOLD, FONT_TEXT, FONT_PHOSPHOR_FILL,
    font_family_for,
)
from ui.theme.icons import PIcons, set_icon_button_state
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BG_SURFACE,
    PLAYER_BAR_H,
    PLAYER_PROGRESS_ANIM_MS,
    PLAYER_THUMB_SIZE,
    PLAYER_TITLE_MARQUEE_HOLD_MS,
    PLAYER_TITLE_MARQUEE_PARK_MS,
    PLAYER_TITLE_MARQUEE_SLIDE_MS,
    RADIUS_NONE,
    TEXT_MUTED,
)
from ui.components.song_row import update_thumb_content
from ui.components.widgets import (
    fmt_ms as _fmt_ms,
    notify,
    safe_update,
    sync_explicit_badge,
)
from ui.player import cover_art
from ui.player.bar_layout import build_player_bar_layout
from ui.player.player_media_session import MediaSessionController
from ui.player.player_mpris import MprisController

_TICKER_INTERVAL_S = 0.25
_TICKER_IDLE_INTERVAL_S = 1.0
_PROGRESS_MIN_DELTA_PX = 0.75
_CAVA_INTERVAL_S = 1.0 / 12.0
_POSITION_BACKSTEP_MS = 1500
_DEFAULT_TRACK_WIDTH = 240.0
_MAX_PERSISTED_QUEUE = 2000
_SPECTRUM_CACHE_MAX = 12
_AMBIENT_CACHE_MAX = 64
_STREAM_PREFETCH_AHEAD = 4
_STREAM_PREFETCH_CONCURRENCY = 2
_STREAM_PREFETCH_DELAY_S = 0.35
_POS_LOG_ENV = "MELOMANIAC_AUDIO_POS_LOG"
_DEFAULT_POS_LOG_PATH = "/tmp/melomaniac_audio_pos.log"


def _to_ms(value) -> int:
    """Normaliza ``int | float | ft.Duration`` a milisegundos enteros."""
    if value is None:
        return 0
    in_ms = getattr(value, "in_milliseconds", None)
    if in_ms is not None:
        try:
            return max(0, int(in_ms))
        except (TypeError, ValueError):
            return 0
    total_sec = getattr(value, "total_seconds", None)
    if callable(total_sec):
        try:
            return max(0, int(total_sec() * 1000))
        except Exception:
            return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _resolve_pos_log_path() -> str | None:
    raw = (os.environ.get(_POS_LOG_ENV) or "").strip()
    if not raw or raw in ("0", "false", "no", "off"):
        return None
    if raw.lower() in ("1", "true", "yes", "on"):
        return _DEFAULT_POS_LOG_PATH
    return raw


@dataclass
class _RadioRequest:
    anchor: Track
    seed: PlayableTrack
    explicit: bool = False
    advance: bool = False
    candidates: list[Track] | None = None


class PlayerBar(ft.Container):
    """Barra inferior global del reproductor y dueño del servicio ``Audio``."""

    def __init__(
        self,
        page: ft.Page,
        app_state=None,
        *,
        on_toggle_queue: Callable[[], None] | None = None,
        on_open_lyrics: Callable[[], None] | None = None,
        dbus_mpris: MPRISService | None = None,
    ) -> None:
        super().__init__(
            height=PLAYER_BAR_H,
            bgcolor=BG_PANEL,
            gradient=ft.LinearGradient(
                begin=ft.Alignment.TOP_CENTER,
                end=ft.Alignment.BOTTOM_CENTER,
                colors=[BG_SURFACE, BG_PANEL],
            ),
            border_radius=RADIUS_NONE,
            padding=0,
        )
        self._page_ref = page
        self.app_state = app_state
        self._on_toggle_queue = on_toggle_queue
        self._on_open_lyrics = on_open_lyrics
        self._on_add_to_playlist: Callable[[Any], Any] | None = None
        self._on_view_artist: Callable[[str, str], Any] | None = None
        self._on_view_album: Callable[[str, str, str], Any] | None = None
        self._on_open_playlist: Callable[[Any], Any] | None = None
        self._source_playlist: Any = None
        self._app_state: Any = None
        self._last_thumb_url: str | None = None
        self._title_marquee_task: asyncio.Task | None = None
        self._title_marquee_seq: int = 0
        self._marquee_title: str | None = None
        self._spectrum_cache: dict[str, Any] = {}
        self._spectrum_gen: int = 0
        self._spectrum_path: str = ""
        self._current_spectrum: Any = None
        self._spectrum_cancel: threading.Event | None = None
        from engine.audio_spectrum import LiveSpectrumAnalyzer
        self._live_spectrum = LiveSpectrumAnalyzer()
        self._ambient_cache: dict[str, tuple[str, str] | None] = {}
        self._ambient_gen: int = 0
        self._ambient_loaded_url: str | None = None
        self._ambient_playing: bool | None = None
        self._listeners: list[Callable[[], None]] = []
        self._pos_listeners: list[Callable[[int, int], None]] = []
        self._last_notified_pos: tuple[int, int] = (-1, -1)
        self._lyrics_cache: dict[tuple, object] = {}
        self._now_playing_scene = None
        self._window_focused: bool = True
        self._ui_suspended: bool = False
        self._last_rendered_pos_txt: str = ""
        self._last_rendered_dur_txt: str = ""
        self._last_rendered_fill_w: float = -1.0
        self._dbus_mpris = dbus_mpris
        self._mpris = MprisController(self)
        self._media_session = MediaSessionController(self)

        # Preferencias persistidas (con fallback si aún no existen)
        init_vol = float(getattr(settings_store, "get_volume", lambda: 1.0)())
        init_mute = bool(getattr(settings_store, "get_mute", lambda: False)())
        init_shuf = bool(getattr(settings_store, "get_shuffle", lambda: False)())
        init_rep_raw = str(getattr(settings_store, "get_repeat", lambda: "off")()).lower()
        init_rep = {
            "all": RepeatMode.ALL,
            "one": RepeatMode.ONE,
        }.get(init_rep_raw, RepeatMode.OFF)

        init_smart_shuf = bool(getattr(settings_store, "get_smart_shuffle", lambda: True)())
        self._volume: float = max(0.0, min(1.0, init_vol))
        self._muted: bool = init_mute
        self.queue = PlayQueue(shuffle=init_shuf, smart_shuffle=init_smart_shuf, repeat=init_rep)
        self.autoplay = settings_store.get_autoplay()
        self._context_autoplay = None
        self._radio_request: _RadioRequest | None = None
        self._radio_seed: Track | None = None
        self._last_radio_seed: PlayableTrack | None = None
        self._recent_radio_tracks: deque[Track] = deque(maxlen=50)
        self._radio_started_at: float | None = None
        self._radio_listened_s = 0.0
        self._ab_a_ms: int | None = None
        self._ab_b_ms: int | None = None

        self._audio_state: fta.AudioState = fta.AudioState.STOPPED
        self._position_ms: int = 0
        self._duration_ms: int = 0
        self._track_width: float = _DEFAULT_TRACK_WIDTH
        self._scrubbing: bool = False
        self._scrub_ms: int = 0
        self._ticker_task: asyncio.Task | None = None
        self._cava_task: asyncio.Task | None = None
        self._cava_phase: float = 0.0
        self._fade_task: asyncio.Task | None = None
        self._xfade_audio: fta.Audio | None = None
        self._crossfade_triggered: bool = False
        self._pending_seek_ms: int | None = None
        self._bg_tasks: set[asyncio.Task] = set()
        self._persist_task: asyncio.Task | None = None
        self._persist_seq: int = 0
        self._persist_lock = threading.Lock()
        self._stream_req_seq: int = 0
        self._prefetch_task: asyncio.Task | None = None
        self._prefetch_seq: int = 0
        self._expected_playing_stream: PlayableTrack | None = None
        self._stream_retry_count: int = 0
        self._stream_fail_streak: int = 0
        self._playback_load_id: int = 0
        self._playback_confirmed_playing: bool = False
        self._pending_play_start_pos: int = 0
        self._post_play_seek_ms: int | None = None
        self._disposed: bool = False

        # Instrumentación de cadencia de on_position_change
        self._pos_event_count: int = 0
        self._last_pos_event_mono: float | None = None

        # Instancia única de ``Audio`` registrada en ``page.services``.
        self.audio: fta.Audio | None = None
        self._ensure_audio()
        self._build_ui()
        self._sync_ui()

    def _register_audio_service(self, audio: fta.Audio) -> None:
        services = getattr(self._page_ref, "services", None)
        if isinstance(services, list) and audio not in services:
            services.append(audio)
        registry = getattr(self._page_ref, "_services", None)
        reg_list = getattr(registry, "_services", None)
        if (
            registry is not None
            and isinstance(reg_list, list)
            and audio not in reg_list
            and hasattr(registry, "register_service")
        ):
            try:
                registry.register_service(audio)
            except Exception:
                pass

    def _create_audio_instance(self) -> Any:
        from ui.mobile import is_android

        if is_android(self._page_ref):
            try:
                from services.media3_audio_backend import (
                    Media3AudioBackend,
                    media3_backend_requested,
                )

                if media3_backend_requested(self._page_ref):
                    backend = Media3AudioBackend(
                        self._page_ref,
                        volume=0.0 if self._muted else self._volume,
                        release_mode=fta.ReleaseMode.STOP,
                        on_loaded=self._on_audio_loaded,
                        on_duration_change=self._on_duration_change,
                        on_state_change=self._on_state_change,
                        on_position_change=self._on_position_change,
                        on_seek_complete=self._on_seek_complete,
                        on_pcm_bands=self._live_spectrum.feed_bands,
                        on_media_action=self._on_media3_action,
                        on_player_error=self._on_media3_error,
                        on_volume_change=self._on_media3_volume_change,
                    )
                    try:
                        backend.apply_effects(self.get_audio_effects())
                    except Exception:
                        pass
                    return backend
            except Exception as exc:  # noqa: BLE001
                self._log(f"[AUDIO] Fallback a flet-audio (Media3 no disponible): {exc}")
        else:
            try:
                from services.mpv_audio_backend import (
                    MpvAudioBackend,
                    mpv_available,
                    mpv_backend_requested,
                )

                if mpv_backend_requested() and mpv_available():
                    backend = MpvAudioBackend(
                        volume=0.0 if self._muted else self._volume,
                        release_mode=fta.ReleaseMode.STOP,
                        on_loaded=self._on_audio_loaded,
                        on_duration_change=self._on_duration_change,
                        on_state_change=self._on_state_change,
                        on_position_change=self._on_position_change,
                        on_seek_complete=self._on_seek_complete,
                    )
                    try:
                        backend.apply_effects(self.get_audio_effects())
                    except Exception:
                        pass
                    return backend
            except Exception as exc:  # noqa: BLE001
                self._log(f"[AUDIO] Fallback a flet-audio (libmpv no disponible): {exc}")
        audio = fta.Audio(
            volume=0.0 if self._muted else self._volume,
            release_mode=fta.ReleaseMode.STOP,
            on_loaded=self._on_audio_loaded,
            on_duration_change=self._on_duration_change,
            on_state_change=self._on_state_change,
            on_position_change=self._on_position_change,
            on_seek_complete=self._on_seek_complete,
        )
        self._register_audio_service(audio)
        return audio

    def _ensure_audio(
        self,
        src: str | None = None,
        *,
        initial_volume: float | None = None,
    ) -> fta.Audio:
        """Devuelve la instancia única de ``fta.Audio`` y actualiza ``src`` si se indica.

        Desde ``flet-audio`` 1.1.2 (#6133) ``Audio`` puede crearse sin ``src``
        y recibir la fuente más tarde mediante ``update()`` + ``play(0)``.
        """
        audio = self.audio
        if audio is None or getattr(audio, "_disposed", False):
            audio = self._create_audio_instance()
            self.audio = audio

        if src is not None:
            audio.src = src
            if not getattr(audio, "uses_system_volume", False):
                audio.volume = (
                    float(initial_volume)
                    if initial_volume is not None
                    else (0.0 if self._muted else self._volume)
                )
            audio.release_mode = fta.ReleaseMode.STOP
            try:
                audio.update()
            except Exception as exc:  # noqa: BLE001
                self._log(f"[AUDIO] No se pudo actualizar el servicio: {exc}")
        return audio

    def _ensure_xfade_audio(self) -> fta.Audio:
        """Crea bajo demanda el segundo deck para crossfade."""
        if self._xfade_audio is None:
            self._xfade_audio = self._create_audio_instance()
        return self._xfade_audio

    def _log(self, msg: str) -> None:
        """Traza del reproductor hacia el log de la app (diagnóstico)."""
        print(msg, flush=True)
        if self.app_state is not None and hasattr(self.app_state, "log"):
            try:
                self.app_state.log(msg)
            except Exception:
                pass

    def log_audio_services_count(self, context: str = "") -> int:
        count = sum(1 for s in self._page_ref.services if isinstance(s, fta.Audio))
        prefix = f"[AUDIO] Instancias Audio en page.services={count}"
        msg = f"{prefix} ({context})" if context else prefix
        print(msg, flush=True)
        if self.app_state is not None and hasattr(self.app_state, "log"):
            self.app_state.log(msg)
        return count

    # ── suscripción para el panel de cola, letras y escena ────────────

    @property
    def position_ms(self) -> int:
        return self._position_ms

    @property
    def duration_ms(self) -> int:
        return self._duration_ms

    @property
    def is_playing(self) -> bool:
        return self._audio_state == fta.AudioState.PLAYING

    def subscribe(self, cb: Callable[[], None]) -> None:
        if cb not in self._listeners:
            self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[], None]) -> None:
        if cb in self._listeners:
            self._listeners.remove(cb)

    def _notify_listeners(self) -> None:
        for cb in list(self._listeners):
            try:
                cb()
            except Exception:
                pass

    def subscribe_position(self, cb: Callable[[int, int], None]) -> None:
        if cb not in self._pos_listeners:
            self._pos_listeners.append(cb)

    def unsubscribe_position(self, cb: Callable[[int, int], None]) -> None:
        if cb in self._pos_listeners:
            self._pos_listeners.remove(cb)

    def _notify_position_listeners(self, pos_ms: int, dur_ms: int) -> None:
        sig = (pos_ms, dur_ms)
        if sig == self._last_notified_pos:
            return
        self._last_notified_pos = sig
        for cb in list(self._pos_listeners):
            try:
                cb(pos_ms, dur_ms)
            except Exception:
                pass

    def _is_current_favorite(self) -> bool:
        cur = self.queue.current
        if cur is None:
            return False
        try:
            from services import favorites_store
            inner = getattr(cur, "track", None)
            probe = {
                "isrc": getattr(inner, "isrc", None) if inner else None,
                "source_path": "" if getattr(cur, "is_stream", False) else (cur.path or ""),
                "platform": getattr(inner, "platform", "") if inner else "",
                "id": getattr(inner, "id", "") if inner else "",
                "artist": cur.artist,
                "name": cur.title,
            }
            return favorites_store.is_favorite_track(probe)
        except Exception:
            return False

    def _on_favorite_click(self, _e=None) -> None:
        cur = self.queue.current
        if cur is None:
            notify(self._page_ref, t("player.bar.favorite_no_track"), kind="warn")
            return
        try:
            from services import favorites_store
            marked = favorites_store.toggle_favorite_track(
                cur,
                source_path="" if getattr(cur, "is_stream", False) else (cur.path or ""),
            )
        except Exception as exc:
            try:
                notify(self._page_ref, t("player.bar.favorite_error", error=exc), kind="err")
            except Exception:
                pass
            self._sync_ui()
            return
        self._sync_ui()
        try:
            notify(
                self._page_ref,
                t("player.bar.favorite_added", title=cur.title)
                if marked
                else t("player.bar.favorite_removed", title=cur.title),
            )
        except Exception:
            pass

    def open_metadata_editor_for_item(self, item: PlayableTrack | None) -> None:
        """Abre el editor de metadatos para una pista local arbitraria de la cola."""
        if item is None or item.is_stream or not item.path:
            return

        from ui.dialogs.metadata_editor import open_metadata_editor_dialog

        def refresh_metadata(_track: Track) -> None:
            if item is self.queue.current:
                self._sync_ui()
                self._notify_mpris()
            self._notify_listeners()

        open_metadata_editor_dialog(
            self._page_ref, item.track, audio_path=item.path, on_saved=refresh_metadata
        )

    def open_add_to_playlist(self, track: Any) -> None:
        cb = getattr(self, "_on_add_to_playlist", None)
        if callable(cb) and track is not None:
            cb(track)

    def play_queue_item_next(self, pos: int) -> None:
        """Mueve el ítem ``pos`` justo después de la pista actual en la cola."""
        cur_pos = int(getattr(self.queue, "pos", -1))
        if cur_pos < 0:
            self.move_queue_item(pos, 0)
            return
        target = cur_pos + 1 if pos > cur_pos else cur_pos
        if target != pos:
            self.move_queue_item(pos, target)

    def is_item_favorite(self, item: PlayableTrack | None) -> bool:
        if item is None:
            return False
        from services import favorites_store

        try:
            return bool(favorites_store.is_favorite(item.track))
        except Exception:
            return False

    def toggle_favorite_for_item(self, item: PlayableTrack | None) -> None:
        if item is None:
            return
        from services import favorites_store

        try:
            favorites_store.toggle_favorite(item.track)
        except Exception:
            return
        if item is self.queue.current:
            self._sync_ui()
        self._notify_listeners()

    def _on_edit_metadata_click(self, _e=None) -> None:
        self.open_metadata_editor_for_item(self.queue.current)

    def download_active_track(self) -> bool:
        """Encola la descarga de la pista activa si no existe ya en disco."""
        cur = self.queue.current
        st = getattr(self, "_app_state", None)
        if cur is None or st is None or not hasattr(st, "download_tracks"):
            return False
        src_path = getattr(cur, "path", "") or getattr(cur.track, "source_path", "") or ""
        if src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path):
            return False
        from services import settings_store
        from ui.components.widgets import notify

        try:
            st.download_tracks([cur.track], destination_dir=settings_store.get_download_dir())
            notify(self._page_ref, t("playlist_detail.notify.queued_selected_one", n=1))
            return True
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("playlist_detail.notify.download_start_error", error=exc), kind="error")
            return False

    def build_active_track_actions(self) -> list:
        """Acciones unificadas de la pista activa para barra PC (E5) y Reproduciendo (E2)."""
        from ui.components.context_menu import ContextMenuAction
        from ui.components.widgets import open_external

        cur = self.queue.current
        if cur is None:
            return []
        tr = cur.track
        src_path = getattr(cur, "path", "") or getattr(tr, "source_path", "") or ""
        is_local = bool(src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path))
        plat = str(getattr(tr, "platform", "") or "")
        actions: list[ContextMenuAction] = [
            ContextMenuAction(
                t("player.radio.start"),
                icon=PIcons.BROADCAST,
                on_click=lambda track=tr: self.start_radio(track),
            ),
        ]
        artist_name = str(getattr(tr, "artist", "") or "").strip()
        album_name = str(getattr(tr, "album", "") or "").strip()
        if artist_name and callable(getattr(self, "_on_view_artist", None)):
            actions.append(
                ContextMenuAction(
                    t("search.btn.view_artist"),
                    icon=PIcons.MUSIC_NOTES,
                    on_click=lambda a=artist_name, p=plat: self._on_view_artist(a, p),
                )
            )
        if album_name and callable(getattr(self, "_on_view_album", None)):
            actions.append(
                ContextMenuAction(
                    t("search.btn.view_album"),
                    icon=PIcons.DISC,
                    on_click=lambda alb=album_name, a=artist_name, p=plat: self._on_view_album(alb, a, p),
                )
            )
        if callable(getattr(self, "_on_add_to_playlist", None)):
            actions.append(
                ContextMenuAction(
                    t("search.detail.add_to_playlist"),
                    icon=PIcons.PLAYLIST,
                    on_click=lambda: self._on_add_to_playlist(tr),
                    divider_before=bool(actions),
                )
            )
        if not is_local and getattr(self, "_app_state", None) is not None:
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.menu.download_track"),
                    icon=PIcons.DOWNLOAD_SIMPLE,
                    on_click=self.download_active_track,
                )
            )
        if getattr(tr, "source_url", ""):
            actions.append(
                ContextMenuAction(
                    t("playlist_detail.menu.open_origin"),
                    icon=PIcons.ARROW_SQUARE_OUT,
                    on_click=lambda url=tr.source_url: open_external(self._page_ref, url),
                )
            )
        idx = getattr(self.queue, "pos", -1)
        if 0 <= idx < len(self.queue.order):
            actions.append(
                ContextMenuAction(
                    t("player.queue.remove"),
                    icon=PIcons.TRASH,
                    on_click=lambda i=idx: self._remove_active_from_queue(i),
                    danger=True,
                    divider_before=True,
                )
            )
        return actions

    def _remove_active_from_queue(self, index: int) -> None:
        if hasattr(self, "remove_from_queue"):
            self.remove_from_queue(index)
            return
        if 0 <= index < len(self.queue.order):
            self.queue.remove(index)
            self._sync_ui()
            self._notify_listeners()

    def _title_marquee_can_run(self) -> bool:
        if (
            self._disposed
            or not getattr(self, "_window_focused", True)
            or self._is_scene_covering_bar()
            or getattr(getattr(self, "queue", None), "current", None) is None
        ):
            return False
        if bool(getattr(settings_store, "get_reduce_motion", lambda: False)()):
            return False
        return True

    def _stop_title_marquee(self) -> None:
        self._title_marquee_seq = getattr(self, "_title_marquee_seq", 0) + 1
        task = getattr(self, "_title_marquee_task", None)
        if task is not None and not task.done():
            task.cancel()
        self._title_marquee_task = None

    def _sync_title_marquee(self) -> None:
        if self._title_marquee_can_run():
            if self._title_marquee_task is None or self._title_marquee_task.done():
                self._restart_title_marquee()
        else:
            self._stop_title_marquee()

    def _restart_title_marquee(self) -> None:
        """Recorre el título cuando no cabe, sin exigir scroll manual.

        ``scroll_to(offset=-1)`` no hace nada si el texto cabe, así que el
        recorrido solo se ve en nombres largos.
        """
        self._stop_title_marquee()
        if not self._title_marquee_can_run():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            schedule = getattr(self._page_ref, "run_task", None)
            if callable(schedule):
                try:
                    self._title_marquee_task = schedule(self._run_title_marquee, self._title_marquee_seq)
                except Exception:
                    self._title_marquee_task = None
        else:
            self._title_marquee_task = self._track_task(
                loop.create_task(self._run_title_marquee(self._title_marquee_seq))
            )

    async def _run_title_marquee(self, seq: int) -> None:
        row = getattr(self, "_title_row", None)
        if row is None:
            return
        try:
            await asyncio.sleep(PLAYER_TITLE_MARQUEE_PARK_MS / 1000.0)
            while (
                not self._disposed
                and seq == self._title_marquee_seq
                and self._title_marquee_can_run()
            ):
                await row.scroll_to(
                    offset=-1,
                    duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                    curve=ft.AnimationCurve.EASE_IN_OUT,
                )
                await asyncio.sleep(
                    (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_HOLD_MS) / 1000.0
                )
                if (
                    self._disposed
                    or seq != self._title_marquee_seq
                    or not self._title_marquee_can_run()
                ):
                    return
                await row.scroll_to(
                    offset=0,
                    duration=PLAYER_TITLE_MARQUEE_SLIDE_MS,
                    curve=ft.AnimationCurve.EASE_IN_OUT,
                )
                await asyncio.sleep(
                    (PLAYER_TITLE_MARQUEE_SLIDE_MS + PLAYER_TITLE_MARQUEE_PARK_MS) / 1000.0
                )
        except asyncio.CancelledError:
            raise
        except Exception:
            return
        finally:
            if self._title_marquee_task is asyncio.current_task():
                self._title_marquee_task = None

    # El ensamblado de la app inyecta el observador. La barra no abre archivos.
    listening = None

    def seek_to(self, target_ms: int) -> None:
        """Salta a ``target_ms`` si hay pista cargada con duración conocida."""
        if self.queue.current is None or self._duration_ms <= 0:
            return
        clamped = max(0, min(int(target_ms), self._duration_ms))
        if self.listening:
            self.listening.boundary()
        has_src = bool(self.audio is not None and getattr(self.audio, "src", None))
        if not has_src or (self._audio_state == fta.AudioState.PAUSED and self._pending_seek_ms is not None):
            self._pending_seek_ms = clamped
        else:
            self._pending_seek_ms = None
        self._position_ms = clamped
        self._crossfade_triggered = False
        if has_src:
            self._call_audio("seek", clamped)
        self._update_progress_visual(clamped)
        self._persist_playback_state()
        self._media_session.notify()

    def set_volume_level(self, value: float, *, persist: bool = False) -> None:
        """Ajusta volumen (0.0..1.0) desde la barra o la escena ampliada."""
        self._volume = max(0.0, min(1.0, float(value)))
        if self._volume > 0 and self._muted:
            self._muted = False
        self._vol_slider.value = 0.0 if self._muted else self._volume
        self._apply_volume(user_initiated=True)
        self._sync_volume_icon()
        if persist:
            set_vol = getattr(settings_store, "set_volume", None)
            if callable(set_vol):
                set_vol(self._volume)
            set_mute = getattr(settings_store, "set_mute", None)
            if callable(set_mute):
                set_mute(self._muted)
        self._notify_listeners()

    def get_audio_effects(self):
        from core.audio_effects import coerce_audio_effects

        raw = getattr(settings_store, "get_audio_effects", lambda: {})()
        return coerce_audio_effects(raw)

    def apply_audio_effects(self, cfg, *, persist: bool = True) -> None:
        from core.audio_effects import coerce_audio_effects, serialize_audio_effects

        clean = coerce_audio_effects(cfg)
        if self.listening:
            self.listening.rate = clean.speed
        if persist and hasattr(settings_store, "set_audio_effects"):
            try:
                settings_store.set_audio_effects(serialize_audio_effects(clean))
            except Exception:
                pass
        for deck in (self.audio, self._xfade_audio):
            apply_fn = getattr(deck, "apply_effects", None)
            if callable(apply_fn):
                try:
                    apply_fn(clean)
                except Exception:
                    pass
        eq_btn = getattr(self, "_eq_btn", None)
        if eq_btn is not None:
            set_icon_button_state(eq_btn, color=ACCENT if clean.is_active else TEXT_MUTED)
            safe_update(eq_btn)

    def _on_media3_action(self, data: dict) -> None:
        """Usa los mismos controles de transporte que la barra del reproductor."""
        if self._disposed:
            return
        act = str((data or {}).get("action") or "").strip().lower()
        if act == "next":
            self._on_next_click()
        elif act == "previous":
            self._on_prev_click()
        elif (act == "play" and self._audio_state != fta.AudioState.PLAYING) or (
            act == "pause" and self._audio_state == fta.AudioState.PLAYING
        ):
            self._on_play_pause_click()

    def open_audio_effects_dialog(self) -> None:
        from ui.dialogs.audio_effects_dialog import open_audio_effects_dialog

        open_audio_effects_dialog(self._page_ref, self)

    def open_audio_output_menu(self, event=None) -> None:
        from ui.dialogs.audio_effects_dialog import open_audio_output_menu

        open_audio_output_menu(self._page_ref, self, event=event)

    def _sync_output_device_icon(self) -> None:
        from ui.dialogs.audio_effects_dialog import audio_device_icon

        cfg = self.get_audio_effects()
        glyph = audio_device_icon(cfg.audio_device)
        ico = getattr(self, "_output_device_icon", None)
        if ico is not None:
            ico.value = glyph
            safe_update(ico)
        self._notify_listeners()

    def open_now_playing_scene(self) -> None:
        """Abre la escena Reproduciendo sobre ``page.overlay``."""
        if self._disposed:
            return
        if self._now_playing_scene is None:
            from ui.player.now_playing_scene import NowPlayingScene
            self._now_playing_scene = NowPlayingScene(self._page_ref, self)
        self._now_playing_scene.open()

    def close_now_playing_scene(self) -> None:
        if self._now_playing_scene is not None:
            self._now_playing_scene.close()

    def _open_lyrics_panel(self) -> None:
        if callable(self._on_open_lyrics):
            self._on_open_lyrics()
        elif callable(self._on_toggle_queue):
            self._on_toggle_queue()

    # ── construcción visual ────────────────────────────────────────────

    def _build_ui(self) -> None:
        build_player_bar_layout(self, default_track_width=_DEFAULT_TRACK_WIDTH)

    # ── despacho seguro de métodos de Audio (sync o coroutine) ─────────

    def _track_task(self, task: asyncio.Task) -> asyncio.Task:
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)
        return task

    def _schedule_audio(
        self,
        fn: Callable,
        *args,
        on_error: Callable[[Exception], Any] | None = None,
        **kwargs,
    ) -> None:
        """Ejecuta métodos de ``flet_audio.Audio`` tanto si son sync como coroutine."""
        if self._disposed:
            return
        try:
            result = fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001
            self._log(f"[AUDIO] Fallo al invocar {getattr(fn, '__name__', fn)}: {exc}")
            if callable(on_error):
                try:
                    on_error(exc)
                except Exception:
                    pass
            return
        if asyncio.iscoroutine(result):
            async def _run_audio_coro() -> None:
                try:
                    await result
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001
                    self._log(f"[AUDIO] Error en {getattr(fn, '__name__', fn)}: {exc}")
                    if callable(on_error):
                        try:
                            res_err = on_error(exc)
                            if asyncio.iscoroutine(res_err):
                                await res_err
                        except Exception:
                            pass

            try:
                self._track_task(asyncio.get_running_loop().create_task(_run_audio_coro()))
            except RuntimeError:
                try:
                    self._page_ref.run_task(_run_audio_coro)
                except Exception:
                    try:
                        result.close()
                    except Exception:
                        pass

    def _call_audio(self, method: str, *args) -> None:
        """Invoca ``method`` del servicio si ya existe (no-op antes del primer play)."""
        audio = self.audio
        if audio is None:
            return
        if method == "seek" and self.listening:
            self.listening.boundary()
        self._schedule_audio(getattr(audio, method), *args)

    # ── API pública de reproducción y cola ─────────────────────────────

    def play_single_track(self, track: Track) -> None:
        if self.autoplay:
            self.play_tracks([track])
        elif track.source_path and os.path.isfile(track.source_path):
            self.play_file(track.source_path, track)
        else:
            self._spawn_ui_task(self.play_remote_track(track))

    def start_radio(self, track: Track) -> None:
        current = self.queue.current
        seed = current if current is not None and current.track is track else None
        if seed is None:
            seed = build_playable_for_track(
                track, include_remote=settings_store.get_stream_without_download(),
            )
        if seed is None:
            notify(self._page_ref, t("player.bar.track_unavailable"), kind="warn")
            return
        self._reset_radio_context()
        self._radio_seed = seed.track
        self.queue.set_tracks([seed])
        self._load_and_play_current()

    def _reset_radio_context(self) -> None:
        self._context_autoplay = None
        self._radio_request = None
        self._radio_seed = None
        self._last_radio_seed = None

    def _radio_track_started(self, item: PlayableTrack) -> None:
        if not self._recent_radio_tracks or self._recent_radio_tracks[-1] is not item.track:
            self._recent_radio_tracks.append(item.track)
        self._radio_started_at = time.monotonic()
        self._radio_listened_s = 0.0
        if self._radio_request is not None and (
            self._radio_request.anchor is not item.track or self._radio_request.advance
        ):
            self._radio_request = None
        explicit = self._radio_seed is item.track
        self._radio_seed = None
        if explicit:
            self._request_radio(item, explicit=True)
        else:
            self._prepare_autoplay()

    def _radio_listen_pause(self) -> None:
        if self._radio_started_at is not None:
            self._radio_listened_s += time.monotonic() - self._radio_started_at
            self._radio_started_at = None

    def _radio_pending_at_end(self) -> bool:
        request = self._radio_request
        current = self.queue.current
        return bool(
            request is not None and request.explicit and current is not None
            and request.anchor is current.track and not self.queue.has_next()
        )

    def _effective_autoplay(self) -> bool:
        """Lo que de verdad se aplicará: el contexto puede desactivarlo temporalmente."""
        return self.autoplay if self._context_autoplay is None else self._context_autoplay

    def _can_autoplay(self) -> bool:
        return (
            self._effective_autoplay()
            and self.queue.repeat is RepeatMode.OFF
            and self.queue.current is not None
            and not self.queue.has_next()
        )

    def _prepare_autoplay(self) -> None:
        if self._can_autoplay() and self._audio_state is fta.AudioState.PLAYING:
            self._request_radio(self.queue.current)

    def _request_radio(
        self, seed: PlayableTrack, *, explicit: bool = False, advance: bool = False,
    ) -> None:
        current = self.queue.current
        if current is None:
            return
        request = self._radio_request
        if (
            request is not None
            and request.anchor is current.track
            and (request.seed.track is seed.track or request.explicit)
        ):
            request.advance |= advance
            if request.candidates is not None and request.advance:
                self._apply_radio(request)
            return
        request = _RadioRequest(current.track, seed, explicit, advance)
        self._radio_request = request
        request._task = self._spawn_ui_task(self._fetch_radio(request))

    async def similar_tracks(self, item: PlayableTrack) -> list[Track]:
        request = self._radio_request
        if request is not None and request.seed.track is item.track:
            in_flight = getattr(request, "_task", None)
            if request.candidates is None and in_flight is not None and not in_flight.done():
                try:
                    await in_flight
                except Exception:
                    pass
            if request.candidates is not None:
                candidates = request.candidates
            else:
                candidates = await asyncio.to_thread(
                    get_radio_candidates, item.track, webpage_url=item.webpage_url,
                )
        else:
            candidates = await asyncio.to_thread(
                get_radio_candidates, item.track, webpage_url=item.webpage_url,
            )
        if not settings_store.get_stream_without_download():
            candidates = [track for track in candidates if track.source_path]
        return select_radio_tracks(candidates, seed=item.track, limit=5)

    async def _fetch_radio(self, request: _RadioRequest) -> None:
        try:
            request.candidates = await asyncio.to_thread(
                get_radio_candidates, request.seed.track,
                webpage_url=request.seed.webpage_url, radio=request.explicit,
            )
        except Exception as exc:
            self._log(f"[RADIO] {type(exc).__name__}")
            request.candidates = []
        if request.explicit or request.advance:
            self._apply_radio(request)
        elif self._radio_request is request and self._can_autoplay():
            next_tracks = self._radio_batch(request, 1)
            if next_tracks and not next_tracks[0].source_path:
                try:
                    await asyncio.to_thread(resolve_stream_info, next_tracks[0])
                except Exception as exc:
                    self._log(f"[RADIO] {type(exc).__name__}")

    def _radio_batch(self, request: _RadioRequest, limit: int) -> list[Track]:
        candidates = request.candidates or []
        if not settings_store.get_stream_without_download():
            candidates = [track for track in candidates if track.source_path]
        ordered = self.queue.ordered_tracks()
        return select_radio_tracks(
            candidates,
            seed=request.seed.track,
            excluded=[*(item.track for item in ordered), *self._recent_radio_tracks],
            previous=ordered[-1].track if ordered else None,
            limit=limit,
        )

    def _apply_radio(self, request: _RadioRequest) -> None:
        current = self.queue.current
        if (
            self._disposed or self._radio_request is not request
            or current is None or current.track is not request.anchor
        ):
            return
        if not request.explicit and not self._can_autoplay():
            if request.advance:
                self._advance_after_finish()
            return
        self._radio_request = None
        include_remote = settings_store.get_stream_without_download()
        tracks = self._radio_batch(request, 15 if request.explicit else 12)
        added = False
        for track in tracks:
            item = build_playable_for_track(track, include_remote=include_remote, probe_file=False)
            if item is not None:
                self.queue.enqueue(item)
                added = True
        if not added and (request.explicit or (request.advance and self._effective_autoplay())):
            notify(self._page_ref, t("player.radio.empty"), kind="warn")
        if request.advance:
            self._advance_after_finish()
        elif added:
            self._sync_ui()
            self._notify_listeners()
            self._schedule_stream_prefetch()

    def _advance_after_finish(self) -> None:
        if self.queue.next() is not None:
            self._load_and_play_current()
        else:
            self._stop_playback()

    def _finish_with_autoplay(self, seed: PlayableTrack) -> None:
        self._audio_state = fta.AudioState.COMPLETED
        self._stop_ticker()
        self._request_radio(seed, advance=True)
        self._sync_ui()

    def toggle_autoplay(self, _e=None) -> None:
        # Alterna sobre lo que el botón muestra: si el contexto lo desactivó,
        # el primer clic lo vuelve a activar en vez de apagar el ajuste global.
        enabled = not self._effective_autoplay()
        self._context_autoplay = None
        self.autoplay = enabled
        settings_store.set_autoplay(enabled)
        request = self._radio_request
        if not enabled and request is not None and not request.explicit:
            self._radio_request = None
            if request.advance:
                self._advance_after_finish()
        self._prepare_autoplay()
        self._sync_ui()

    def play_playable(self, playable: PlayableTrack, *, enqueue_first: bool = True) -> None:
        if enqueue_first:
            self.queue.enqueue(playable, play_now=True)
        self._load_and_play_current()

    def play_stream(
        self,
        stream_url: str,
        track: Track,
        info: dict | None = None,
        *,
        enqueue_only: bool = False,
    ) -> bool:
        """Reproduce o encola una pista remota por streaming sin descargar."""
        playable = build_stream_playable_track(stream_url, track, info)
        if playable is None:
            notify(self._page_ref, t("player.bar.stream_invalid_url"), kind="error")
            return False
        was_empty = self.queue.current is None
        self.queue.enqueue(playable, play_now=(not enqueue_only) or was_empty)
        if not enqueue_only or was_empty:
            self._load_and_play_current()
        else:
            self._sync_ui()
            self._notify_listeners()
        return True

    @staticmethod
    def _track_from_review_candidate(entry: dict) -> Track:
        """Convierte una entrada cruda de búsqueda en ``Track`` reproducible."""
        duration_s = int(entry.get("duration_s") or 0)
        return Track(
            id=str(entry.get("video_id") or ""),
            name=str(entry.get("title") or ""),
            artist=str(entry.get("channel") or ""),
            album="",
            duration=f"{duration_s // 60}:{duration_s % 60:02d}" if duration_s else "",
            img_url="",
            platform="YouTube",
            duration_ms=duration_s * 1000,
            source_url=str(entry.get("url") or ""),
        )

    async def _open_playback_review(self, track: Track, reason: str = "") -> Track | None:
        """Abre búsqueda manual de candidatos cuando el matching no es seguro."""
        from ui.components.widgets import (
            app_dialog, close_dialog, dialog_action, show_dialog,
        )
        from ui.dialogs.recovery_panel import (
            AlternativeSearchPanel, RecoveryCandidate, default_search_query,
        )
        from ui.theme.icons import PIcons

        loop = asyncio.get_running_loop()
        fut: asyncio.Future[Track | None] = loop.create_future()
        panel_ref: dict[str, AlternativeSearchPanel] = {}
        dlg_ref: dict[str, ft.AlertDialog] = {}

        def _finish(value: Track | None) -> None:
            if not fut.done():
                fut.set_result(value)

        async def _search(query: str):
            raw = await asyncio.to_thread(search_playback_candidates, query, 15)
            return [self._track_from_review_candidate(entry) for entry in raw]

        def _pick(candidate: RecoveryCandidate) -> None:
            _finish(candidate.track)
            panel = panel_ref.get("panel")
            if panel is not None:
                panel.close()
            close_dialog(self._page_ref, dlg_ref.get("dlg"))

        def _close(_event=None) -> None:
            _finish(None)
            panel = panel_ref.get("panel")
            if panel is not None:
                panel.close()
            close_dialog(self._page_ref, dlg_ref.get("dlg"))

        panel = AlternativeSearchPanel(
            self._page_ref,
            track,
            reason=reason,
            search_fn=_search,
            on_select=_pick,
            action_label=t("player.bar.review_play"),
            action_icon=PIcons.PLAY,
            initial_query=default_search_query(track.name, track.artist),
        )
        panel_ref["panel"] = panel
        dlg = app_dialog(
            t("player.bar.review_title"),
            panel,
            [dialog_action(t("dialogs.common.close"), _close, kind="muted")],
            width=560,
            icon=PIcons.MAGNIFYING_GLASS,
            scrollable=True,
            page=self._page_ref,
        )
        dlg_ref["dlg"] = dlg
        dlg.on_dismiss = lambda _event: _finish(None)
        show_dialog(self._page_ref, dlg)
        run_task = getattr(self._page_ref, "run_task", None)
        if callable(run_task):
            try:
                run_task(panel.run_search)
            except Exception:
                pass
        else:
            self._spawn_ui_task(panel.run_search())
        try:
            return await fut
        finally:
            panel.close()
            close_dialog(self._page_ref, dlg)

    async def play_remote_track(self, track: Track) -> bool:
        """Resuelve con yt-dlp el stream de ``track`` sin descargar y lo reproduce."""
        if not bool(getattr(settings_store, "get_stream_without_download", lambda: True)()):
            notify(self._page_ref, t("player.bar.stream_disabled_warn"), kind="warn")
            return False
        self._reset_radio_context()
        self._stream_req_seq += 1
        req_seq = self._stream_req_seq
        info = await asyncio.to_thread(resolve_stream_info, track)
        if self._disposed or req_seq != self._stream_req_seq:
            return False
        url = str(info.get("url") or "")
        if not url:
            if info.get("needs_review"):
                selected = await self._open_playback_review(
                    track, t("player.bar.stream_review_reason"),
                )
                if self._disposed or req_seq != self._stream_req_seq:
                    return False
                if selected is not None:
                    return await self.play_remote_track(selected)
            err = t(str(info.get("error") or "player.bar.stream_resolve_failed"))
            notify(self._page_ref, err, kind="error")
            return False
        return self.play_stream(url, track, info)

    def play_file(self, path: str, track: Track | None = None) -> bool:
        playable = build_playable_track(path, track)
        if playable is None:
            notify(self._page_ref, t("player.bar.file_unavailable"), kind="error")
            return False
        self.queue.enqueue(playable, play_now=True)
        self._load_and_play_current()
        return True

    def enqueue_file(self, path: str, track: Track | None = None, *, play_now: bool = False) -> bool:
        playable = build_playable_track(path, track)
        if playable is None:
            notify(self._page_ref, t("player.bar.file_unavailable"), kind="error")
            return False
        was_empty = self.queue.current is None
        self.queue.enqueue(playable, play_now=play_now or was_empty)
        if play_now or was_empty:
            self._load_and_play_current()
        else:
            self._sync_ui()
            self._notify_listeners()
        return True

    def play_files(
        self,
        items: list[tuple[str, Track | None]] | list[str],
        *,
        start_index: int = 0,
    ) -> int:
        playables: list[PlayableTrack] = []
        for idx, entry in enumerate(items):
            if isinstance(entry, tuple):
                p, tr = entry
            else:
                p, tr = str(entry), None
            pt = build_playable_track(p, tr, probe_file=(idx == start_index))
            if pt is not None:
                playables.append(pt)
        if not playables:
            notify(self._page_ref, t("player.bar.no_playable_local_files"), kind="error")
            return 0
        self._reset_radio_context()
        self.queue.set_tracks(playables, start_index=start_index)
        self._load_and_play_current()
        return len(playables)

    def play_tracks(
        self,
        tracks: list[Track],
        *,
        start_index: int = 0,
        include_remote: bool | None = None,
        shuffle: bool = False,
        autoplay: bool | None = None,
    ) -> int:
        """Encola la playlist completa: archivos locales y pistas remotas por streaming.

        Las pistas sin archivo entran como pendientes y se resuelven con yt-dlp
        cuando les toca sonar. ``start_index`` se interpreta sobre ``tracks``
        cuando no se solicita barajar el contexto completo.
        """
        if include_remote is None:
            include_remote = bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
        playables: list[PlayableTrack] = []
        start_pos = 0
        for idx, tr in enumerate(tracks):
            pt = build_playable_for_track(
                tr,
                include_remote=include_remote,
                probe_file=(not shuffle and idx == start_index),
            )
            if pt is None:
                continue
            if idx <= start_index:
                start_pos = len(playables)
            playables.append(pt)
        if not playables:
            notify(self._page_ref, t("player.bar.no_playable_tracks"), kind="error")
            return 0
        self._reset_radio_context()
        self._context_autoplay = autoplay
        if shuffle:
            current = self.queue.shuffle_from_context(playables, smart=settings_store.get_smart_shuffle())
            if current is not None and not current.is_stream:
                probed = build_playable_track(current.path, current.track)
                if probed is not None:
                    self.queue.tracks[self.queue.order[self.queue.pos]] = probed
            try:
                settings_store.set_shuffle(True)
            except OSError as exc:
                self._log(f"[AUDIO] No se pudo guardar el ajuste de Aleatorio: {exc}")
        else:
            self.queue.set_tracks(playables, start_index=start_pos)
        self._load_and_play_current()
        return len(playables)

    def enqueue_track(self, track: Track, *, include_remote: bool | None = None) -> bool:
        """Añade ``track`` (local o streaming pendiente) al bloque encolado tras la actual."""
        if include_remote is None:
            include_remote = bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
        playable = build_playable_for_track(track, include_remote=include_remote)
        if playable is None:
            notify(self._page_ref, t("player.bar.track_unavailable"), kind="error")
            return False
        was_empty = self.queue.current is None
        self.queue.enqueue(playable, play_now=was_empty)
        if was_empty:
            self._load_and_play_current()
        else:
            self._sync_ui()
            self._notify_listeners()
            self._schedule_stream_prefetch()
        return True

    def play_next(self, track: Track, *, include_remote: bool | None = None) -> bool:
        """Inserta ``track`` (local o streaming) como siguiente pista en la cola."""
        if include_remote is None:
            include_remote = bool(getattr(settings_store, "get_stream_without_download", lambda: True)())
        playable = build_playable_for_track(track, include_remote=include_remote)
        if playable is None:
            notify(self._page_ref, t("player.bar.track_unavailable"), kind="error")
            return False
        was_empty = self.queue.current is None
        if was_empty:
            self.queue.enqueue(playable, play_now=True)
            self._load_and_play_current()
        else:
            self.queue.insert_next(playable)
            self._sync_ui()
            self._notify_listeners()
            self._schedule_stream_prefetch()
        return True

    def select_queue_index(self, queue_pos: int) -> None:
        target = self.queue.select(queue_pos)
        if target is not None:
            self._radio_request = None
            self._radio_seed = None
            self._load_and_play_current()

    def remove_queue_index(self, queue_pos: int) -> None:
        prev_cur = self.queue.current
        new_cur = self.queue.remove(queue_pos)
        if new_cur is None:
            self._stop_playback()
        elif new_cur is not prev_cur:
            self._load_and_play_current()
        else:
            self._sync_ui()
            self._notify_listeners()
            self._schedule_stream_prefetch()

    def move_queue_item(self, old_pos: int, new_pos: int) -> None:
        self.queue.move(old_pos, new_pos)
        self._sync_ui()
        self._notify_listeners()
        self._schedule_stream_prefetch()

    def clear_queue(self) -> None:
        self.queue.clear()
        self._stop_playback()

    def _cancel_fade(self) -> None:
        task = getattr(self, "_fade_task", None)
        if task is not None and not task.done():
            task.cancel()
        self._fade_task = None
        if self._crossfade_triggered and self._xfade_audio is not None and not self._disposed:
            self._schedule_audio(self._xfade_audio.pause)
        self._crossfade_triggered = False

    def _spawn_ui_task(self, coro) -> asyncio.Task | None:
        try:
            return self._track_task(asyncio.get_running_loop().create_task(coro))
        except RuntimeError:
            async def _runner() -> Any:
                return await coro

            try:
                self._page_ref.run_task(_runner)
            except Exception:
                try:
                    coro.close()
                except Exception:
                    pass
            return None

    def _start_fade_in(self, audio: fta.Audio, duration_s: float) -> None:
        self._cancel_fade()
        steps = 20
        step_s = max(0.02, float(duration_s) / steps)

        async def _fade() -> None:
            try:
                for i in range(1, steps + 1):
                    await asyncio.sleep(step_s)
                    if self._disposed or self.audio is not audio or self._audio_state != fta.AudioState.PLAYING:
                        return
                    target = 0.0 if self._muted else self._volume
                    audio.volume = round(target * (i / steps), 4)
                    try:
                        audio.update()
                    except Exception:
                        return
            except asyncio.CancelledError:
                return

        self._fade_task = self._spawn_ui_task(_fade())

    def _start_fade_out_pause(self, audio: fta.Audio, duration_s: float) -> None:
        self._cancel_fade()
        steps = 12
        fade_len = min(0.45, max(0.12, float(duration_s) * 0.35))
        step_s = fade_len / steps
        start_vol = float(getattr(audio, "volume", self._volume) or 0.0)

        async def _fade_out() -> None:
            try:
                for i in range(1, steps + 1):
                    await asyncio.sleep(step_s)
                    if self._disposed or self._audio_state != fta.AudioState.PAUSED:
                        return
                    audio.volume = round(max(0.0, start_vol * (1.0 - (i / steps))), 4)
                    try:
                        audio.update()
                    except Exception:
                        break
                self._schedule_audio(audio.pause)
                audio.volume = 0.0 if self._muted else self._volume
                try:
                    audio.update()
                except Exception:
                    pass
            except asyncio.CancelledError:
                return

        self._fade_task = self._spawn_ui_task(_fade_out())

    @staticmethod
    def _playable_src(item: PlayableTrack | None) -> str | None:
        if item is None:
            return None
        if bool(getattr(item, "is_stream", False)) or str(item.path).startswith(("http://", "https://")):
            return str(item.path)
        abs_path = os.path.abspath(item.path)
        return abs_path if os.path.isfile(abs_path) else None

    def _begin_crossfade_to_next(self, fade_s: int) -> bool:
        """Crossfade real entre el deck activo y el siguiente tema en la cola."""
        if self._disposed or fade_s <= 0 or self.audio is None or not self.queue.has_next():
            return False
        if not getattr(self.audio, "supports_crossfade", True):
            return False
        nxt_peek = self.queue.peek_next()
        if nxt_peek is None or (nxt_peek.is_stream and nxt_peek.is_stream_expired()):
            return False
        if not self._playable_src(nxt_peek):
            return False
        nxt = self.queue.next()
        if nxt is None:
            self._stop_playback()
            return True
        next_src = self._playable_src(nxt)
        if not next_src:
            self._load_and_play_current()
            return True

        self._cancel_fade()
        self._stream_req_seq += 1
        self._crossfade_triggered = True
        self._expected_playing_stream = nxt if nxt.is_stream else None
        outgoing = self.audio
        incoming = self._ensure_xfade_audio()
        self.audio = incoming
        self._xfade_audio = outgoing
        if self.listening:
            self.listening.finish("replaced")
            self.listening.begin(nxt.track)

        self._pending_seek_ms = None
        self._position_ms = 0
        self._duration_ms = max(0, int(nxt.duration_ms or 0))
        incoming.src = next_src
        incoming.volume = 0.0
        incoming.release_mode = fta.ReleaseMode.STOP
        try:
            incoming.update()
        except Exception as exc:  # noqa: BLE001
            self._log(f"[AUDIO] No se pudo preparar crossfade: {exc}")

        self._audio_state = fta.AudioState.PLAYING
        self._schedule_audio(incoming.play, 0)

        steps = 20
        step_s = max(0.03, float(fade_s) / steps)
        out_start = float(getattr(outgoing, "volume", 0.0) or 0.0)

        async def _xfade() -> None:
            try:
                for i in range(1, steps + 1):
                    await asyncio.sleep(step_s)
                    if self._disposed or self.audio is not incoming:
                        return
                    frac = i / steps
                    target = 0.0 if self._muted else self._volume
                    outgoing.volume = round(max(0.0, out_start * (1.0 - frac)), 4)
                    incoming.volume = round(target * frac, 4)
                    try:
                        outgoing.update()
                        incoming.update()
                    except Exception:
                        break
            except asyncio.CancelledError:
                return
            finally:
                if not self._disposed and self.audio is not outgoing:
                    self._schedule_audio(outgoing.pause)
                if self._fade_task is asyncio.current_task():
                    self._crossfade_triggered = False

        self._fade_task = self._spawn_ui_task(_xfade())
        self._ensure_ticker()
        self._sync_ui()
        self._notify_listeners()
        self._notify_mpris_playing(nxt)
        self._persist_playback_state()
        self._schedule_stream_prefetch()
        self._radio_track_started(nxt)
        return True

    _serialize_playback_item = staticmethod(serialize_playback_item)
    _deserialize_playback_item = staticmethod(deserialize_playback_item)

    def _persist_playback_state(self, *, sync: bool = False) -> None:
        if not bool(getattr(settings_store, "get_resume_on_open", lambda: True)()):
            return
        cur = self.queue.current
        if cur is None:
            return
        cur_item = self._serialize_playback_item(cur)
        if cur_item is None:
            return
        cur_is_stream = bool(getattr(cur, "is_stream", False))
        abs_path = "" if cur_is_stream else os.path.abspath(cur.path)

        ordered = self.queue.ordered_tracks()[:_MAX_PERSISTED_QUEUE]
        raw_items: list[tuple[bool, dict]] = []
        for it in ordered:
            serialized = self._serialize_playback_item(it)
            if serialized is not None:
                raw_items.append((it is cur, serialized))
        if not any(is_cur for is_cur, _ in raw_items):
            raw_items.insert(0, (True, cur_item))

        pos_ms = max(0, int(self._position_ms))
        setter = getattr(settings_store, "set_last_playback", None)
        if not callable(setter):
            return

        self._persist_seq += 1
        seq = self._persist_seq

        def _write() -> None:
            with self._persist_lock:
                if seq < self._persist_seq:
                    return
                if not cur_is_stream and not os.path.isfile(abs_path):
                    return
                valid_items: list[dict] = []
                q_paths: list[str] = []
                cur_index = 0
                for is_cur, entry in raw_items:
                    if entry.get("kind") == "local":
                        p = str(entry.get("path") or "")
                        if not p or not os.path.isfile(p):
                            continue
                        q_paths.append(p)
                    if is_cur:
                        cur_index = len(valid_items)
                    valid_items.append(entry)
                if not valid_items:
                    return
                if seq < self._persist_seq:
                    return
                src_pl = getattr(self, "_source_playlist", None)
                pl_payload = None
                if src_pl is not None:
                    pl_id = str(getattr(src_pl, "id", "") or "").strip()
                    pl_plat = str(getattr(src_pl, "platform", "") or "").strip()
                    pl_name = str(getattr(src_pl, "name", "") or "").strip()
                    if pl_id and pl_plat:
                        pl_payload = {"platform": pl_plat, "id": pl_id, "name": pl_name}
                try:
                    setter({
                        "path": abs_path,
                        "position_ms": pos_ms,
                        "queue_paths": q_paths,
                        "current": cur_item,
                        "queue_items": valid_items,
                        "current_index": cur_index,
                        "source_playlist": pl_payload,
                    })
                except Exception:
                    pass

        if sync:
            _write()
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            _write()
            return

        if self._persist_task is not None and not self._persist_task.done():
            self._persist_task.cancel()

        async def _run_bg() -> None:
            try:
                await asyncio.to_thread(_write)
            except asyncio.CancelledError:
                return

        self._persist_task = self._track_task(loop.create_task(_run_bg()))

    def restore_last_playback(self) -> bool:
        """Restaura la última pista, cola y posición en pausa si ``resume_on_open`` está activo."""
        if not bool(getattr(settings_store, "get_resume_on_open", lambda: True)()):
            return False
        getter = getattr(settings_store, "get_last_playback", None)
        saved = getter() if callable(getter) else {}
        if not isinstance(saved, dict):
            return False
        try:
            raw_pos = saved.get("position_ms") or 0
            pos_ms = 0 if isinstance(raw_pos, bool) else max(0, int(raw_pos))
        except (TypeError, ValueError):
            pos_ms = 0

        playables: list[PlayableTrack] = []
        start_idx = 0
        raw_items = saved.get("queue_items")
        raw_current = saved.get("current")
        if isinstance(raw_items, list) or isinstance(raw_current, dict):
            try:
                raw_idx = saved.get("current_index")
                want_idx = None if raw_idx is None or isinstance(raw_idx, bool) else int(raw_idx)
            except (TypeError, ValueError):
                want_idx = None
            idx_map: dict[int, int] = {}
            for orig_i, entry in enumerate(raw_items or []):
                pt = self._deserialize_playback_item(entry)
                if pt is not None:
                    idx_map[orig_i] = len(playables)
                    playables.append(pt)
            if want_idx is not None and want_idx in idx_map:
                start_idx = idx_map[want_idx]
            elif not playables and isinstance(raw_current, dict):
                pt = self._deserialize_playback_item(raw_current)
                if pt is not None:
                    playables = [pt]
                    start_idx = 0
            elif playables and isinstance(raw_current, dict):
                cur_id = str(raw_current.get("id") or "")
                cur_path = os.path.abspath(str(raw_current.get("path") or "")) if raw_current.get("path") else ""
                for i, pt in enumerate(playables):
                    if cur_path and not pt.is_stream and os.path.abspath(pt.path) == cur_path:
                        start_idx = i
                        break
                    if cur_id and pt.is_stream and pt.track.id == cur_id:
                        start_idx = i
                        break
        else:
            last_path = str(saved.get("path") or "")
            if not last_path or not os.path.isfile(last_path):
                return False
            abs_last = os.path.abspath(last_path)
            raw_q = saved.get("queue_paths")
            raw_paths = raw_q if isinstance(raw_q, list) and raw_q else [abs_last]
            for p in raw_paths:
                if not isinstance(p, (str, os.PathLike)):
                    continue
                p_str = str(p)
                if not p_str or not os.path.isfile(p_str):
                    continue
                pt = build_playable_track(p_str)
                if pt is not None:
                    if os.path.abspath(pt.path) == abs_last:
                        start_idx = len(playables)
                    playables.append(pt)
            if not playables:
                pt = build_playable_track(abs_last)
                if pt is None:
                    return False
                playables = [pt]
                start_idx = 0

        if not playables:
            return False
        raw_pl = saved.get("source_playlist")
        if isinstance(raw_pl, dict) and raw_pl.get("id") and raw_pl.get("platform"):
            try:
                from core.library_models import PlaylistSummary

                self._source_playlist = PlaylistSummary(
                    platform=str(raw_pl["platform"]),
                    id=str(raw_pl["id"]),
                    name=str(raw_pl.get("name") or ""),
                )
            except Exception:
                from types import SimpleNamespace

                self._source_playlist = SimpleNamespace(
                    platform=str(raw_pl["platform"]),
                    id=str(raw_pl["id"]),
                    name=str(raw_pl.get("name") or ""),
                )
        self.queue.set_tracks(playables, start_index=start_idx)
        cur = self.queue.current
        if cur is None:
            return False
        dur_ms = max(0, int(cur.duration_ms or 0))
        if dur_ms > 0:
            pos_ms = min(pos_ms, max(0, dur_ms - 1000))
        self._position_ms = pos_ms
        self._pending_seek_ms = pos_ms
        self._duration_ms = dur_ms
        self._crossfade_triggered = False
        self._backend_loaded_src: str | None = None
        self._audio_state = fta.AudioState.PAUSED
        self._ensure_audio(None if cur.is_stream else os.path.abspath(cur.path))
        self._sync_ui()
        self._notify_listeners()
        # Precargar en segundo plano la pista restaurada (si es remota/stream) y las
        # próximas en cola para que al pulsar Reproducir arranque de inmediato.
        if cur.is_stream and cur.is_stream_expired():
            self._schedule_stream_prefetch(delay_s=0.35, include_current=True)
        else:
            self._schedule_stream_prefetch()
        return True

    def _skip_unresolvable(self, message: str) -> None:
        """Una pista remota no se pudo resolver: avisa y salta a la siguiente de la cola.

        Acota los saltos consecutivos a 4 pistas para evitar congelar la UI
        iterando toda una playlist larga cuando falla la red o yt-dlp.
        """
        notify(self._page_ref, message, kind="error")
        self._stream_fail_streak += 1
        max_streak = min(4, max(1, len(self.queue.order)))
        if (
            self._stream_fail_streak >= max_streak
            or self.queue.repeat == RepeatMode.ONE
            or self.queue.next() is None
        ):
            if self._stream_fail_streak >= max_streak and len(self.queue.order) > max_streak:
                notify(
                    self._page_ref,
                    t("player.notify.stopped_consecutive_errors"),
                    kind="warn",
                )
            self._stream_fail_streak = 0
            self._stop_playback()
            return
        self._load_and_play_current()

    @staticmethod
    def _active_stream_quality() -> str:
        from core.audio_quality import resolve_effective_quality
        from services.network_state import current_network_state

        net = current_network_state()
        return resolve_effective_quality(
            wifi_quality=settings_store.get_stream_quality_wifi(),
            cellular_quality=settings_store.get_stream_quality_cellular(),
            metered=net.metered,
            data_saver=settings_store.get_data_saver(),
        )

    async def _refresh_stream_and_play(
        self,
        item: PlayableTrack,
        req_seq: int,
        *,
        seek_ms: int = 0,
        is_retry: bool = False,
    ) -> None:
        if is_retry:
            invalidate_stream_cache(item.track)
        quality = self._active_stream_quality()
        if quality != "high":
            info = await asyncio.to_thread(resolve_stream_info, item.track, quality=quality)
        else:
            info = await asyncio.to_thread(resolve_stream_info, item.track)
        if self._disposed or req_seq != self._stream_req_seq or self.queue.current is not item:
            return
        url = str(info.get("url") or "")
        if not url:
            if info.get("needs_review"):
                selected = await self._open_playback_review(
                    item.track, t("player.bar.stream_review_reason"),
                )
                if (
                    self._disposed
                    or req_seq != self._stream_req_seq
                    or self.queue.current is not item
                ):
                    return
                if selected is not None:
                    replacement = build_pending_stream_track(selected)
                    if item.queued_by_user:
                        replacement = replace(replacement, queued_by_user=True)
                    idx = self.queue._find_track_index(item)
                    if idx >= 0:
                        self.queue.tracks[idx] = replacement
                    self._load_and_play_current(seek_ms=seek_ms)
                    return
            err = t(str(info.get("error") or "player.bar.stream_resolve_failed"))
            self._skip_unresolvable(f"{item.track.name}: {err}")
            return
        fresh = build_stream_playable_track(url, item.track, info)
        if fresh is None:
            self._skip_unresolvable(f"{item.track.name}: {t('player.bar.stream_invalid_url')}")
            return
        self._stream_fail_streak = 0
        idx = self.queue._find_track_index(item)
        if idx >= 0:
            self.queue.tracks[idx] = fresh
        self._load_and_play_current(seek_ms=seek_ms, _is_retry=is_retry)

    def _cancel_stream_prefetch(self) -> None:
        self._prefetch_seq += 1
        if self._prefetch_task is not None and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        self._prefetch_task = None

    def _upcoming_pending_streams(self, limit: int = _STREAM_PREFETCH_AHEAD) -> list[PlayableTrack]:
        """Devuelve hasta ``limit`` próximas pistas remotas pendientes/expiradas en la cola."""
        q = self.queue
        if not q.order or q.pos < 0 or q.repeat == RepeatMode.ONE:
            return []
        total = len(q.order)
        cur = q.current
        pending: list[PlayableTrack] = []
        seen: set[int] = {id(cur)} if cur is not None else set()
        for step in range(1, min(limit, total) + 1):
            nxt_pos = q.pos + step
            if nxt_pos >= total and q.shuffle:
                if step != 1:
                    break
                item = q.peek_next()
            else:
                if nxt_pos >= total:
                    if q.repeat != RepeatMode.ALL:
                        break
                    nxt_pos %= total
                track_idx = q.order[nxt_pos]
                if not (0 <= track_idx < len(q.tracks)):
                    continue
                item = q.tracks[track_idx]
            if item is None or id(item) in seen:
                continue
            seen.add(id(item))
            if item.is_stream and item.is_stream_expired():
                pending.append(item)
        return pending

    def _schedule_stream_prefetch(
        self,
        *,
        delay_s: float = _STREAM_PREFETCH_DELAY_S,
        include_current: bool = False,
    ) -> None:
        """Precarga en segundo plano las próximas pistas remotas (búsqueda + URL de audio).

        Con ``include_current=True`` (p. ej. tras restaurar la última pista en pausa
        al abrir la app) resuelve también ``queue.current`` primero para que al
        pulsar Play arranque sin esperar búsqueda ni extracción.
        """
        self._cancel_stream_prefetch()
        if self._disposed:
            return
        if not bool(getattr(settings_store, "get_stream_without_download", lambda: True)()):
            return
        if not include_current and bool(getattr(settings_store, "get_data_saver", lambda: False)()):
            from services.network_state import current_network_state

            if current_network_state().metered:
                return
        candidates = self._upcoming_pending_streams(_STREAM_PREFETCH_AHEAD)
        if include_current:
            cur = self.queue.current
            if cur is not None and cur.is_stream and cur.is_stream_expired():
                candidates = [cur, *[c for c in candidates if c is not cur]]
        if not candidates:
            return
        seq = self._prefetch_seq

        async def _resolve_one(item: PlayableTrack) -> None:
            if self._disposed or seq != self._prefetch_seq:
                return
            idx = self.queue._find_track_index(item)
            if idx < 0 or self.queue.tracks[idx] is not item:
                return
            if not (item.is_stream and item.is_stream_expired()):
                return
            try:
                q = self._active_stream_quality()
                if q != "high":
                    info = await asyncio.to_thread(resolve_stream_info, item.track, quality=q)
                else:
                    info = await asyncio.to_thread(resolve_stream_info, item.track)
            except asyncio.CancelledError:
                return
            except Exception:
                return
            if self._disposed or seq != self._prefetch_seq:
                return
            url = str((info or {}).get("url") or "")
            if not url:
                return
            fresh = build_stream_playable_track(url, item.track, info)
            if fresh is None:
                return
            idx = self.queue._find_track_index(item)
            if idx >= 0 and self.queue.tracks[idx] is item:
                if item.queued_by_user:
                    fresh = replace(fresh, queued_by_user=True)
                self.queue.tracks[idx] = fresh

        async def _prefetch() -> None:
            semaphore = asyncio.Semaphore(_STREAM_PREFETCH_CONCURRENCY)
            try:
                if delay_s > 0:
                    await asyncio.sleep(delay_s)

                async def _run(item: PlayableTrack) -> None:
                    async with semaphore:
                        await _resolve_one(item)

                await asyncio.gather(*(_run(item) for item in candidates))
            except asyncio.CancelledError:
                return
            finally:
                if self._prefetch_task is asyncio.current_task():
                    self._prefetch_task = None

        self._prefetch_task = self._spawn_ui_task(_prefetch())

    def _load_and_play_current(self, *, seek_ms: int = 0, _is_retry: bool = False) -> None:
        if self.listening:
            if _is_retry:
                self.listening.boundary()
            else:
                self.listening.finish("replaced")
        self._crossfade_triggered = False
        self.clear_ab_repeat()
        self._cancel_stream_prefetch()
        self._stream_req_seq += 1
        req_seq = self._stream_req_seq
        if not _is_retry:
            self._stream_retry_count = 0
        visited_positions: set[int] = set()
        max_attempts = max(1, len(self.queue.order))
        cur: PlayableTrack | None = None
        src: str | None = None

        for _ in range(max_attempts):
            cur = self.queue.current
            if cur is None:
                self._stop_playback()
                return
            if cur.is_stream and cur.is_pending and cur.track.source_path and os.path.isfile(cur.track.source_path):
                promoted = build_playable_track(cur.track.source_path, cur.track)
                if promoted is not None:
                    idx = self.queue._find_track_index(cur)
                    if idx >= 0:
                        self.queue.tracks[idx] = promoted
                    cur = promoted
            if cur.is_stream and cur.is_stream_expired():
                self._media_session.begin_transition()
                self._cancel_fade()
                self._pending_seek_ms = None
                self._expected_playing_stream = None
                self._position_ms = max(0, int(seek_ms or 0))
                self._duration_ms = max(0, int(cur.duration_ms or 0))
                if self._audio_state == fta.AudioState.PLAYING:
                    # El audio anterior no debe seguir sonando mientras se resuelve el siguiente.
                    self._call_audio("pause")
                self._audio_state = fta.AudioState.STOPPED
                self._media_session.notify()
                self._sync_ui()
                try:
                    self._artist_txt.value = t("player.bar.resolving_audio")
                    safe_update(self._artist_txt)
                except Exception:
                    pass
                self._notify_listeners()
                self._spawn_ui_task(
                    self._refresh_stream_and_play(cur, req_seq, seek_ms=seek_ms, is_retry=_is_retry)
                )
                return
            src = self._playable_src(cur)
            if src:
                break
            notify(
                self._page_ref,
                t("player.bar.file_not_found", filename=os.path.basename(cur.path)),
                kind="error",
            )
            if self.queue.repeat == RepeatMode.ONE or self.queue.pos in visited_positions:
                self._stop_playback()
                return
            visited_positions.add(self.queue.pos)
            if self.queue.next() is None:
                self._stop_playback()
                return

        if cur is None or not src:
            self._stop_playback()
            return

        try:
            from engine.download_search import mark_active_stream_file

            mark_active_stream_file(cur.path if cur.is_stream else None)
        except Exception:
            pass

        self._cancel_fade()
        self._pending_seek_ms = None
        self._expected_playing_stream = cur if cur.is_stream else None
        if not cur.is_stream:
            self._stream_fail_streak = 0
        dur_ms = max(0, int(cur.duration_ms or 0))
        start_pos = max(0, int(seek_ms or 0))
        if dur_ms > 0:
            start_pos = min(start_pos, max(0, dur_ms - 1000))
        self._position_ms = start_pos
        self._duration_ms = dur_ms
        self._playback_load_id += 1
        load_id = self._playback_load_id
        self._playback_confirmed_playing = False
        self._pending_play_start_pos = start_pos
        self._post_play_seek_ms = start_pos if start_pos > 0 else None
        fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
        use_fade = fade_s > 0 and not self._muted and self._volume > 0.0
        audio = self._ensure_audio(src, initial_volume=0.0 if use_fade else None)
        if self.listening:
            self.listening.begin(cur.track, retry=_is_retry)
        set_meta = getattr(audio, "set_metadata", None)
        if callable(set_meta) and cur is not None:
            tr = cur.track
            art_url = str(getattr(tr, "img_url", "") or "").strip()
            try:
                set_meta(
                    title=str(getattr(tr, "name", "") or ""),
                    artist=str(getattr(tr, "artist", "") or ""),
                    album=str(getattr(tr, "album", "") or ""),
                    artwork_url=art_url,
                )
            except Exception:
                pass
        self._audio_state = fta.AudioState.PLAYING

        async def _retry_or_revert_play(_exc: Exception) -> None:
            if (
                self._disposed
                or load_id != self._playback_load_id
                or self._audio_state != fta.AudioState.PLAYING
                or self.audio is not audio
            ):
                return
            try:
                audio.update()
            except Exception:
                pass
            await asyncio.sleep(0.14)
            if (
                self._disposed
                or load_id != self._playback_load_id
                or self._audio_state != fta.AudioState.PLAYING
                or self.audio is not audio
                or self._playback_confirmed_playing
            ):
                return
            try:
                if start_pos <= 0:
                    res = audio.resume()
                else:
                    res = audio.play(start_pos)
                if asyncio.iscoroutine(res):
                    await res
                return
            except Exception as retry_exc:  # noqa: BLE001
                self._log(f"[AUDIO] Reintento de reproducción fallido: {retry_exc}")
            if (
                not self._disposed
                and load_id == self._playback_load_id
                and not self._playback_confirmed_playing
                and self._audio_state == fta.AudioState.PLAYING
            ):
                self._audio_state = fta.AudioState.PAUSED
                self._stop_ticker()
                self._sync_ui()
                self._notify_listeners()
                self._notify_mpris()

        self._schedule_audio(audio.play, start_pos, on_error=_retry_or_revert_play)
        self._backend_loaded_src = src
        self._spawn_ui_task(
            self._ensure_playback_started(load_id, audio, start_pos, is_stream=bool(cur.is_stream))
        )
        if use_fade:
            self._start_fade_in(audio, fade_s)
        self._ensure_ticker()
        self._sync_ui()
        self._notify_listeners()
        self._notify_mpris_playing(cur)
        self._persist_playback_state()
        self._schedule_stream_prefetch()
        self._radio_track_started(cur)

    def _stop_playback(self) -> None:
        if self.listening:
            self.listening.finish("stop")
        self._media_session.end_transition()
        self._reset_radio_context()
        self._radio_listen_pause()
        self._cancel_fade()
        self._cancel_stream_prefetch()
        self._pending_seek_ms = None
        self._post_play_seek_ms = None
        self._expected_playing_stream = None
        self._backend_loaded_src = None
        self._stream_req_seq += 1
        self._audio_state = fta.AudioState.STOPPED
        self._position_ms = 0
        self._duration_ms = 0
        self._stop_ticker()
        if self.audio is not None and callable(getattr(self.audio, "stop", None)):
            self._call_audio("stop")
        else:
            self._call_audio("release")
        if self._xfade_audio is not None:
            if callable(getattr(self._xfade_audio, "stop", None)):
                self._schedule_audio(self._xfade_audio.stop)
            else:
                self._schedule_audio(self._xfade_audio.release)
        self._sync_ui()
        self._notify_listeners()
        self._notify_mpris()

    # ── MPRIS (exposición al escritorio) ───────────────────────────────

    async def background_jobs(self, command: str) -> bool:
        return await self._media_session.jobs(command)

    def reconcile_media_session(self) -> None:
        self._media_session.reconcile()

    async def close_media_session(self) -> None:
        await self._media_session.close()

    def release(self) -> None:
        """Libera el decodificador nativo y detiene el ticker (hard_cleanup)."""
        if self.listening:
            self.listening.finish("closed")
        self._persist_playback_state(sync=True)
        self._cancel_fade()
        self._cancel_stream_prefetch()
        self._stop_ticker()
        for task in list(self._bg_tasks):
            if not task.done():
                task.cancel()
        self._bg_tasks.clear()
        if self._now_playing_scene is not None:
            try:
                self._now_playing_scene.dispose()
            except Exception:
                pass
        if self._dbus_mpris is not None:
            self._dbus_mpris.stop()
        self._disposed = True
        if self._spectrum_cancel is not None:
            self._spectrum_cancel.set()
            self._spectrum_cancel = None
        self._live_spectrum.clear()
        disc = getattr(self, "_disc_peek", None)
        if disc is not None:
            disc.set_spinning(False)
        for audio in (self.audio, self._xfade_audio):
            if audio is None:
                continue
            try:
                res = audio.release()
                if asyncio.iscoroutine(res):
                    async def _safe_release(coro) -> None:
                        try:
                            await coro
                        except Exception:
                            pass

                    try:
                        asyncio.get_running_loop().create_task(_safe_release(res))
                    except RuntimeError:
                        res.close()
            except Exception as exc:  # noqa: BLE001
                self._log(f"[AUDIO] No se pudo liberar el servicio: {exc}")

    # ── eventos de controles ───────────────────────────────────────────

    def _on_play_pause_click(self, _e=None) -> None:
        cur = self.queue.current
        if cur is None:
            if self.queue.order:
                self.queue.select(0)
                self._load_and_play_current()
            return
        fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
        if self._audio_state == fta.AudioState.PLAYING:
            if self.listening:
                self.listening.boundary(save=True)
            self._radio_listen_pause()
            self._cancel_fade()
            self._audio_state = fta.AudioState.PAUSED
            self._expected_playing_stream = None
            self._stop_ticker()
            self._persist_playback_state()
            if fade_s > 0 and self.audio is not None and not self._muted and self._volume > 0.0:
                self._start_fade_out_pause(self.audio, fade_s)
            else:
                self._call_audio("pause")
        elif self._audio_state == fta.AudioState.PAUSED:
            audio_src = getattr(self.audio, "src", None) if self.audio is not None else None
            expected_src = cur.path if cur.is_stream else os.path.abspath(cur.path)
            backend_unloaded = getattr(self, "_backend_loaded_src", None) != expected_src
            if (
                (cur.is_stream and (cur.is_stream_expired() or not audio_src or audio_src != cur.path))
                or backend_unloaded
            ):
                resume_pos = (
                    int(self._pending_seek_ms)
                    if self._pending_seek_ms is not None
                    else max(0, int(self._position_ms))
                )
                self._pending_seek_ms = None
                self._load_and_play_current(seek_ms=resume_pos, _is_retry=bool(cur.is_stream))
                return
            self._cancel_fade()
            self._audio_state = fta.AudioState.PLAYING
            self._radio_started_at = time.monotonic()
            self._expected_playing_stream = cur if cur.is_stream else None
            audio = self.audio
            self._playback_load_id += 1
            resume_load_id = self._playback_load_id
            self._playback_confirmed_playing = False
            use_fade = fade_s > 0 and audio is not None and not self._muted and self._volume > 0.0
            if use_fade and audio is not None:
                audio.volume = 0.0
                try:
                    audio.update()
                except Exception:
                    pass
            elif audio is not None:
                self._apply_volume()
            target_pos = max(0, int(self._position_ms or 0))
            if self._pending_seek_ms is not None and audio is not None:
                seek_pos = max(0, int(self._pending_seek_ms))
                self._pending_seek_ms = None
                target_pos = seek_pos
                self._pending_play_start_pos = seek_pos
                self._post_play_seek_ms = seek_pos if seek_pos > 0 else None
                self._schedule_audio(audio.play, seek_pos)
            else:
                self._pending_play_start_pos = target_pos
                self._post_play_seek_ms = None
                self._call_audio("resume")
            if audio is not None:
                self._spawn_ui_task(
                    self._ensure_playback_started(
                        resume_load_id,
                        audio,
                        target_pos,
                        is_stream=bool(cur.is_stream),
                    )
                )
            if use_fade and audio is not None:
                self._start_fade_in(audio, min(1.0, float(fade_s)))
            self._ensure_ticker()
        else:
            self._load_and_play_current()
            return
        self._sync_ui()
        self._notify_listeners()
        self._notify_mpris()

    def _on_prev_click(self, _e=None) -> None:
        if not self.queue.order:
            return
        self._stream_req_seq += 1
        if self._position_ms > PlayQueue.RESTART_THRESHOLD_MS and self.queue.current is not None:
            if self.listening:
                self.listening.boundary()
            self._crossfade_triggered = False
            self._position_ms = 0
            was_paused = self._audio_state == fta.AudioState.PAUSED
            if was_paused and self._pending_seek_ms is not None:
                self._pending_seek_ms = 0
            else:
                self._pending_seek_ms = None
                self._call_audio("seek", 0)
            if not was_paused and self._audio_state != fta.AudioState.PLAYING:
                cur_prev = self.queue.current
                if cur_prev is not None and cur_prev.is_stream and cur_prev.is_stream_expired():
                    self._pending_seek_ms = None
                    self._load_and_play_current(seek_ms=0)
                    return
                self._audio_state = fta.AudioState.PLAYING
                if self._pending_seek_ms is not None:
                    self._pending_seek_ms = None
                    self._call_audio("play", 0)
                else:
                    self._call_audio("resume")
                self._ensure_ticker()
            self._sync_ui()
            return
        prev_cur = self.queue.current
        target = self.queue.prev(elapsed_ms=self._position_ms)
        if target is not None:
            if self.listening:
                if target is prev_cur:
                    self.listening.boundary()
                else:
                    self.listening.finish("previous")
            if target is prev_cur:
                self._crossfade_triggered = False
                self._position_ms = 0
                if self._audio_state == fta.AudioState.PAUSED and self._pending_seek_ms is not None:
                    self._pending_seek_ms = 0
                else:
                    self._pending_seek_ms = None
                    self._call_audio("seek", 0)
                self._sync_ui()
            else:
                self._load_and_play_current()

    def _on_next_click(self, _e=None) -> None:
        if not self.queue.order:
            return
        if self.listening:
            self.listening.finish("next")
        cur = self.queue.current
        self._radio_listen_pause()
        if cur is not None and self._radio_listened_s >= 30:
            self._last_radio_seed = cur
        seed = None
        if self._radio_pending_at_end():
            seed = cur
        elif self._can_autoplay():
            seed = self._last_radio_seed
        if seed is not None:
            if self._audio_state is fta.AudioState.PLAYING:
                self._call_audio("pause")
            self._finish_with_autoplay(seed)
            return
        fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
        if (
            fade_s > 0
            and self._audio_state == fta.AudioState.PLAYING
            and not self._muted
            and self._volume > 0.0
            and self._begin_crossfade_to_next(fade_s)
        ):
            return
        target = self.queue.next()
        if target is not None:
            self._load_and_play_current()
        else:
            self._stop_playback()

    def _on_shuffle_click(self, _e=None) -> None:
        new_val = not self.queue.shuffle
        smart_getter = getattr(settings_store, "get_smart_shuffle", None)
        smart_val = bool(smart_getter()) if callable(smart_getter) else True
        self.queue.set_shuffle(new_val, smart=smart_val)
        setter = getattr(settings_store, "set_shuffle", None)
        if callable(setter):
            setter(new_val)
        self._sync_ui()
        self._notify_listeners()
        self._schedule_stream_prefetch()

    def _on_repeat_click(self, _e=None) -> None:
        mode = self.queue.cycle_repeat()
        setter = getattr(settings_store, "set_repeat", None)
        if callable(setter):
            setter(mode.name.lower())
        self._sync_ui()
        self._notify_listeners()
        request = self._radio_request
        if mode is not RepeatMode.OFF and request is not None and not request.explicit:
            self._radio_request = None
            if request.advance:
                self._advance_after_finish()
        self._schedule_stream_prefetch()
        self._prepare_autoplay()

    def clear_ab_repeat(self) -> None:
        """Limpia los marcadores A-B activos."""
        self._ab_a_ms = None
        self._ab_b_ms = None

    def _on_ab_repeat_click(self, _e=None) -> None:
        if self.queue.current is None:
            return
        pos = max(0, int(self._position_ms))
        if self._ab_a_ms is None:
            self._ab_a_ms = pos
            self._ab_b_ms = None
        elif self._ab_b_ms is None:
            a = self._ab_a_ms
            b = pos
            if b < a:
                a, b = b, a
            if b - a < 500:
                b = a + 500
            self._ab_a_ms = a
            self._ab_b_ms = b
        else:
            self.clear_ab_repeat()
        self._sync_ui()

    def _on_mute_click(self, _e=None) -> None:
        self._muted = not self._muted
        self._apply_volume(user_initiated=True)
        self._vol_slider.value = 0.0 if self._muted else self._volume
        setter = getattr(settings_store, "set_mute", None)
        if callable(setter):
            setter(self._muted)
        self._sync_ui()
        self._notify_listeners()

    def _on_volume_change(self, e: ft.ControlEvent) -> None:
        try:
            val = float(e.control.value or 0.0)
        except (TypeError, ValueError):
            val = 1.0
        self._volume = max(0.0, min(1.0, val))
        if self._volume > 0 and self._muted:
            self._muted = False
        self._apply_volume(user_initiated=True)
        self._sync_volume_icon()

    def _apply_volume(self, *, user_initiated: bool = False) -> None:
        """Propaga volumen/silencio al servicio; sin servicio solo guarda el valor."""
        audio = self.audio
        if audio is None:
            return
        if getattr(audio, "uses_system_volume", False):
            if not user_initiated:
                return
            self._volume_user_ts = time.monotonic()
            fn = getattr(audio, "set_user_volume", None)
            if callable(fn):
                fn(0.0 if self._muted else self._volume)
            return
        audio.volume = 0.0 if self._muted else self._volume
        try:
            audio.update()
        except Exception as exc:  # noqa: BLE001
            self._log(f"[AUDIO] No se pudo aplicar volumen: {exc}")

    def _on_media3_volume_change(self, volume: float) -> None:
        """Sincroniza la UI con el volumen multimedia real del dispositivo Android."""
        if self._disposed:
            return
        # Evita eco/parpadeo mientras el usuario arrastra el slider (cuantización 0..15 de Android).
        if (time.monotonic() - getattr(self, "_volume_user_ts", 0.0)) < 0.45:
            return
        clamped = max(0.0, min(1.0, float(volume)))
        if abs(clamped - self._volume) < 0.005 and self._muted == (clamped <= 0.0):
            return
        self._volume = clamped
        self._muted = clamped <= 0.0
        if getattr(self, "_vol_slider", None) is not None:
            self._vol_slider.value = 0.0 if self._muted else self._volume
            safe_update(self._vol_slider)
        self._sync_volume_icon()
        self._notify_listeners()

    def _on_volume_change_end(self, _e: ft.ControlEvent) -> None:
        set_vol = getattr(settings_store, "set_volume", None)
        if callable(set_vol):
            set_vol(self._volume)
        set_mute = getattr(settings_store, "set_mute", None)
        if callable(set_mute):
            set_mute(self._muted)
        self._notify_listeners()

    # ── barra de progreso animada y seek/scrub ─────────────────────────

    def _on_track_size_change(self, e: ft.LayoutSizeChangeEvent) -> None:
        try:
            w = float(e.width or 0.0)
        except (TypeError, ValueError):
            w = 0.0
        if w > 0:
            self._track_width = w
            self._update_progress_visual(self._scrub_ms if self._scrubbing else self._position_ms)

    def _x_to_ms(self, local_x: float) -> int:
        if self._duration_ms <= 0 or self._track_width <= 0:
            return 0
        frac = max(0.0, min(1.0, local_x / self._track_width))
        return int(frac * self._duration_ms)

    def _on_progress_tap(self, e: ft.TapEvent) -> None:
        if self.queue.current is None or self._duration_ms <= 0:
            return
        pos = getattr(e, "local_position", None)
        x = float(getattr(pos, "x", 0.0) or 0.0)
        target_ms = self._x_to_ms(x)
        if self._audio_state == fta.AudioState.PAUSED and self._pending_seek_ms is not None:
            self._pending_seek_ms = target_ms
        else:
            self._pending_seek_ms = None
        self._position_ms = target_ms
        self._crossfade_triggered = False
        self._call_audio("seek", target_ms)
        self._update_progress_visual(target_ms)
        self._persist_playback_state()

    def _on_scrub_start(self, _e) -> None:
        if self.listening:
            self.listening.boundary()
        if self.queue.current is None or self._duration_ms <= 0:
            return
        self._scrubbing = True
        self._scrub_ms = self._position_ms
        # Suspende interpolación durante el arrastre
        self._progress_fill.animate = None

    def _on_scrub_update(self, e: ft.DragUpdateEvent) -> None:
        if not self._scrubbing or self._duration_ms <= 0:
            return
        pos = getattr(e, "local_position", None)
        x = float(getattr(pos, "x", 0.0) or 0.0)
        self._scrub_ms = self._x_to_ms(x)
        self._update_progress_visual(self._scrub_ms)

    def _on_scrub_end(self, _e) -> None:
        if not self._scrubbing:
            return
        target_ms = self._scrub_ms
        self._scrubbing = False
        if self._audio_state == fta.AudioState.PAUSED and self._pending_seek_ms is not None:
            self._pending_seek_ms = target_ms
        else:
            self._pending_seek_ms = None
        self._position_ms = target_ms
        self._crossfade_triggered = False
        self._progress_fill.animate = ft.Animation(
            PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT
        )
        self._call_audio("seek", target_ms)
        self._update_progress_visual(target_ms)
        self._persist_playback_state()

    # ── callbacks del servicio Audio e instrumentación ─────────────────

    def _is_active_audio_event(self, e) -> bool:
        ctrl = getattr(e, "control", None)
        return ctrl is None or ctrl is self.audio

    async def _ensure_playback_started(
        self,
        load_id: int,
        audio: fta.Audio,
        start_pos: int,
        *,
        is_stream: bool = False,
    ) -> None:
        """Verifica que el backend nativo arrancó realmente; destraba GStreamer/Android si quedó pausado."""
        if getattr(audio, "manages_own_startup", False):
            # Watchdog ligero para Media3 / libmpv: evita que la UI quede en
            # PLAYING indefinidamente si el backend nunca arrancó realmente.
            try:
                await asyncio.sleep(6.0 if is_stream else 2.5)
            except asyncio.CancelledError:
                return
            if (
                self._disposed
                or load_id != self._playback_load_id
                or self._audio_state != fta.AudioState.PLAYING
                or self._playback_confirmed_playing
                or self.audio is not audio
            ):
                return
            try:
                pos = await asyncio.wait_for(audio.get_current_position(), timeout=1.0)
                if _to_ms(pos) > start_pos:
                    self._playback_confirmed_playing = True
                    return
            except Exception:
                pass
            cur_item = self.queue.current
            if is_stream and cur_item is not None and self._stream_retry_count < 1:
                self._stream_retry_count += 1
                self._expected_playing_stream = None
                self._stream_req_seq += 1
                self._log("[AUDIO] Stream sin avance inicial; reintentando resolución.")
                self._spawn_ui_task(
                    self._refresh_stream_and_play(
                        cur_item,
                        self._stream_req_seq,
                        seek_ms=start_pos,
                        is_retry=True,
                    )
                )
                return
            self._log("[AUDIO] La reproducción no arrancó a tiempo; revirtiendo a pausa.")
            self._audio_state = fta.AudioState.PAUSED
            self._expected_playing_stream = None
            self._backend_loaded_src = None
            self._stop_ticker()
            self._sync_ui()
            self._notify_listeners()
            self._notify_mpris()
            return
        def _still_waiting() -> bool:
            return (
                not self._disposed
                and load_id == self._playback_load_id
                and self._audio_state == fta.AudioState.PLAYING
                and not self._playback_confirmed_playing
                and self.audio is audio
            )

        async def _position_advanced() -> bool:
            try:
                pos = await asyncio.wait_for(audio.get_current_position(), timeout=1.0)
                if _to_ms(pos) > start_pos:
                    self._playback_confirmed_playing = True
                    return True
            except Exception:
                pass
            return False

        try:
            await asyncio.sleep(1.1 if is_stream else 0.45)
        except asyncio.CancelledError:
            return
        if not _still_waiting() or await _position_advanced():
            return
        # Primer impulso: resume directo (evita seek(0) bloqueante en GStreamer).
        if start_pos > 0:
            self._post_play_seek_ms = start_pos
        self._schedule_audio(audio.resume)
        try:
            await asyncio.sleep(0.5)
        except asyncio.CancelledError:
            return
        if not _still_waiting() or await _position_advanced():
            return
        # Segundo impulso: ciclo limpio pause -> resume para destrabar pipeline atascado.
        self._schedule_audio(audio.pause)
        try:
            await asyncio.sleep(0.08)
        except asyncio.CancelledError:
            return
        if not _still_waiting():
            return
        if start_pos > 0:
            self._post_play_seek_ms = start_pos
        self._schedule_audio(audio.resume)

    def _on_audio_loaded(self, e) -> None:
        if not self._is_active_audio_event(e):
            return
        load_id = self._playback_load_id
        start_pos = self._pending_play_start_pos

        async def _probe_duration_and_confirm() -> None:
            audio = self.audio
            if audio is None:
                return
            try:
                dur = await audio.get_duration()
                ms = _to_ms(dur)
                if ms > 0 and self.audio is audio:
                    self._duration_ms = ms
                    if not self._scrubbing:
                        self._update_progress_visual(self._position_ms)
            except Exception as exc:  # noqa: BLE001
                self._log(t("player.log_duration_failed", error=exc))
            if (
                self._disposed
                or load_id != self._playback_load_id
                or self._audio_state != fta.AudioState.PLAYING
                or self._playback_confirmed_playing
                or self.audio is not audio
            ):
                return
            await asyncio.sleep(0.15)
            if (
                self._disposed
                or load_id != self._playback_load_id
                or self._audio_state != fta.AudioState.PLAYING
                or self._playback_confirmed_playing
                or self.audio is not audio
            ):
                return
            try:
                res = audio.resume() if start_pos <= 0 else audio.play(start_pos)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as exc:  # noqa: BLE001
                self._log(f"[AUDIO] Reanudación tras carga falló: {exc}")

        try:
            self._track_task(asyncio.get_running_loop().create_task(_probe_duration_and_confirm()))
        except RuntimeError:
            pass

    def _on_duration_change(self, e: fta.AudioDurationChangeEvent) -> None:
        if not self._is_active_audio_event(e):
            return
        ms = _to_ms(getattr(e, "duration", None))
        if ms > 0:
            self._duration_ms = ms
            if not self._scrubbing:
                self._update_progress_visual(self._position_ms)

    def _on_position_change(self, e: fta.AudioPositionChangeEvent) -> None:
        if not self._is_active_audio_event(e):
            return
        pos_ms = _to_ms(getattr(e, "position", None))
        self._record_position_cadence(pos_ms)
        if self._ticker_alive() and self._audio_state == fta.AudioState.PLAYING:
            # Con el ticker activo, él es la única fuente de posición: mezclar los
            # eventos del plugin (que llegan con otro desfase, sobre todo en
            # streaming) hacía saltar el contador 2 s → 1 s → 2 s.
            if self._dbus_mpris is not None:
                self._dbus_mpris.set_position(self._position_ms)
            return
        self._position_ms = pos_ms
        if not self._scrubbing:
            self._update_progress_visual(pos_ms)
        if self._dbus_mpris is not None:
            self._dbus_mpris.set_position(pos_ms)

    def _ticker_alive(self) -> bool:
        return self._ticker_task is not None and not self._ticker_task.done()

    def _accept_polled_position(self, ms: int) -> bool:
        """Descarta lecturas que retroceden unos instantes (jitter) sin ser un seek."""
        back = self._position_ms - ms
        return not (0 < back < _POSITION_BACKSTEP_MS)

    def _record_position_cadence(self, pos_ms: int) -> None:
        log_path = _resolve_pos_log_path()
        now_mono = time.monotonic()
        delta_ms = (
            (now_mono - self._last_pos_event_mono) * 1000.0
            if self._last_pos_event_mono is not None
            else 0.0
        )
        self._last_pos_event_mono = now_mono
        self._pos_event_count += 1
        if not log_path:
            return
        ts_iso = datetime.now().isoformat(timespec="milliseconds")
        line = (
            f"seq={self._pos_event_count} ts={ts_iso} "
            f"mono={now_mono:.6f} delta_ms={delta_ms:.1f} pos_ms={pos_ms}\n"
        )
        try:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass

    def _on_seek_complete(self, _e) -> None:
        if self._is_active_audio_event(_e) and not self._scrubbing:
            if self.listening:
                self.listening.boundary()
            self._update_progress_visual(self._position_ms)
            self._media_session.notify()

    def _on_state_change(self, e: fta.AudioStateChangeEvent) -> None:
        if not self._is_active_audio_event(e):
            return
        state = getattr(e, "state", None)
        if isinstance(state, str):
            try:
                state = fta.AudioState(state)
            except ValueError:
                state = fta.AudioState.STOPPED
        if state is None:
            return
        prev_state = self._audio_state
        if self.listening and state != fta.AudioState.PLAYING:
            self.listening.boundary(save=state == fta.AudioState.PAUSED)
        if (
            state == fta.AudioState.STOPPED
            and prev_state == fta.AudioState.PLAYING
            and self._expected_playing_stream is not None
            and self.queue.current is self._expected_playing_stream
        ):
            stream_item = self._expected_playing_stream
            dur_ms = max(0, int(self._duration_ms or stream_item.duration_ms or 0))
            pos_ms = max(0, int(self._position_ms or 0))
            is_startup_drop = pos_ms == 0
            is_mid_track_drop = dur_ms > 0 and 0 < pos_ms < max(0, dur_ms - 3000)
            if (is_startup_drop or is_mid_track_drop) and self._stream_retry_count < 1:
                self._stream_retry_count += 1
                self._expected_playing_stream = None
                self._stream_req_seq += 1
                resume_ms = pos_ms if is_mid_track_drop else 0
                self._spawn_ui_task(
                    self._refresh_stream_and_play(
                        stream_item,
                        self._stream_req_seq,
                        seek_ms=resume_ms,
                        is_retry=True,
                    )
                )
                return
        self._audio_state = state
        if self.listening and state == fta.AudioState.COMPLETED:
            self.listening.finish("natural")
        elif self.listening and state == fta.AudioState.STOPPED:
            self.listening.finish("error")
        if state == fta.AudioState.PLAYING:
            self._playback_confirmed_playing = True
            pending_post_seek = self._post_play_seek_ms
            if pending_post_seek is not None and pending_post_seek > 0:
                self._post_play_seek_ms = None
                cur_load_id = self._playback_load_id

                async def _apply_post_play_seek(target_ms: int = pending_post_seek, lid: int = cur_load_id) -> None:
                    try:
                        await asyncio.sleep(0.15)
                    except asyncio.CancelledError:
                        return
                    if (
                        self._disposed
                        or lid != self._playback_load_id
                        or self._audio_state != fta.AudioState.PLAYING
                    ):
                        return
                    audio_ref = self.audio
                    if audio_ref is None:
                        return
                    try:
                        pos_now = _to_ms(await asyncio.wait_for(audio_ref.get_current_position(), timeout=1.0))
                    except Exception:
                        pos_now = self._position_ms
                    if abs(pos_now - target_ms) > 2500:
                        self._position_ms = target_ms
                        self._call_audio("seek", target_ms)
                        self._update_progress_visual(target_ms)

                self._spawn_ui_task(_apply_post_play_seek())
        if state == fta.AudioState.COMPLETED:
            self._media_session.begin_transition()
        if state is fta.AudioState.PLAYING:
            if self._radio_started_at is None:
                self._radio_started_at = time.monotonic()
        else:
            self._radio_listen_pause()
        self._notify_mpris()
        if state == fta.AudioState.COMPLETED:
            self._expected_playing_stream = None
            if self.queue.repeat == RepeatMode.ONE and self.queue.current is not None:
                self._crossfade_triggered = False
                self._position_ms = 0
                self._audio_state = fta.AudioState.PLAYING
                self._media_session.end_transition()
                self._media_session.notify()
                self._call_audio("play", 0)
                self._ensure_ticker()
                self._sync_ui()
                return
            current = self.queue.current
            if current is not None:
                self._last_radio_seed = current
            if current is not None and (self._can_autoplay() or self._radio_pending_at_end()):
                self._finish_with_autoplay(current)
            else:
                self._advance_after_finish()
            return

        if state == fta.AudioState.PLAYING:
            self._ensure_ticker()
        elif state in (fta.AudioState.PAUSED, fta.AudioState.STOPPED, fta.AudioState.DISPOSED):
            if state in (fta.AudioState.STOPPED, fta.AudioState.DISPOSED):
                self._expected_playing_stream = None
            self._stop_ticker()
        self._sync_ui()
        if state != prev_state:
            self._notify_listeners()

    # ── ticker de 250 ms independiente del plugin ──────────────────────

    def _ensure_ticker(self) -> None:
        self._sync_cava_state()
        if self._disposed:
            return
        if self._ticker_task is not None and not self._ticker_task.done():
            return
        try:
            self._ticker_task = self._track_task(asyncio.get_running_loop().create_task(self._ticker_loop()))
        except RuntimeError:
            pass

    def _stop_ticker(self) -> None:
        if self._ticker_task is not None and not self._ticker_task.done():
            self._ticker_task.cancel()
        self._ticker_task = None
        self._stop_cava()

    def _is_scene_covering_bar(self) -> bool:
        scene = self._now_playing_scene
        return bool(scene is not None and getattr(scene, "is_open", False))

    def set_window_focused(self, focused: bool) -> None:
        want = bool(focused)
        if want == self._window_focused:
            return
        self._window_focused = want
        self._sync_bar_motion(refresh_progress=want)

    def _on_media3_error(self, data: dict) -> None:
        if self._disposed or not isinstance(data, dict):
            return
        code = str(data.get("code") or "").strip()
        msg = str(data.get("message") or "").strip()
        detail = msg or code or "unknown"
        self._log(f"[AUDIO][Media3] {detail}")

    async def get_android_diagnostics(self) -> dict:
        fn = getattr(getattr(self, "audio", None), "get_diagnostics", None)
        if not callable(fn):
            return {}
        try:
            res = await fn()
            return dict(res) if isinstance(res, dict) else {}
        except Exception:
            return {}

    def set_ui_suspended(self, suspended: bool) -> None:
        want = bool(suspended)
        if want == getattr(self, "_ui_suspended", False):
            return
        self._ui_suspended = want
        pcm_fn = getattr(getattr(self, "audio", None), "set_pcm_enabled", None)
        if callable(pcm_fn):
            pcm_fn((not want) and self._cava_can_animate())
        self._sync_bar_motion(refresh_progress=not want)
        if not want and not self._scrubbing and self._is_scene_covering_bar():
            self._last_notified_pos = (-1, -1)
            self._notify_position_listeners(self._position_ms, self._duration_ms)

    def _sync_bar_motion(self, *, refresh_progress: bool = False) -> None:
        disc = getattr(self, "_disc_peek", None)
        if disc is not None:
            reduce_motion = bool(getattr(settings_store, "get_reduce_motion", lambda: False)())
            want_disc = (
                self.is_playing
                and not self._disposed
                and self._window_focused
                and not self._is_scene_covering_bar()
                and not reduce_motion
            )
            ensure_fn = getattr(disc, "ensure_spinning", None)
            if callable(ensure_fn):
                ensure_fn(want_disc)
            else:
                disc.set_spinning(want_disc)
        self._sync_cava_state()
        self._sync_title_marquee()
        if refresh_progress and not self._scrubbing and not self._is_scene_covering_bar():
            self._last_rendered_fill_w = -1.0
            self._update_progress_visual(self._position_ms)

    def _cava_can_animate(self) -> bool:
        from ui.mobile import is_android, is_compact

        if is_android(self._page_ref) or is_compact(self._page_ref):
            return False
        if self._disposed or self._audio_state != fta.AudioState.PLAYING:
            return False
        if not self._window_focused or self._is_scene_covering_bar():
            return False
        if bool(getattr(settings_store, "get_reduce_motion", lambda: False)()):
            return False
        vl = getattr(self, "_viz_left", None)
        vr = getattr(self, "_viz_right", None)
        return bool((vl is not None and vl.visible) or (vr is not None and vr.visible))

    def _sync_cava_state(self) -> None:
        if self._cava_can_animate():
            if self._cava_task is None or self._cava_task.done():
                try:
                    self._cava_task = self._track_task(
                        asyncio.get_running_loop().create_task(self._cava_loop())
                    )
                except RuntimeError:
                    run_task = getattr(self._page_ref, "run_task", None)
                    if callable(run_task):
                        try:
                            run_task(self._cava_loop)
                        except Exception:
                            pass
        else:
            self._stop_cava()

    def _stop_cava(self) -> None:
        if self._cava_task is not None and not self._cava_task.done():
            self._cava_task.cancel()
        self._cava_task = None
        has_track = self.queue.current is not None
        for viz in (getattr(self, "_viz_left", None), getattr(self, "_viz_right", None)):
            if viz is not None and viz.visible:
                viz.set_resting(active=has_track)
                try:
                    viz.update()
                except Exception:
                    pass

    def _refresh_track_spectrum(self, path: str) -> None:
        """Extrae en segundo plano el espectro real (local o stream HTTP)."""
        norm = (path or "").strip()
        if norm == self._spectrum_path:
            return
        if self._spectrum_cancel is not None:
            self._spectrum_cancel.set()
            self._spectrum_cancel = None
        self._spectrum_path = norm
        self._spectrum_gen += 1
        gen = self._spectrum_gen
        if not norm:
            self._current_spectrum = None
            return
        # Si el backend entrega bandas PCM en vivo (p. ej. Android Media3 TeeAudioProcessor),
        # no hace falta lanzar FFmpeg secundario.
        if getattr(self.audio, "supports_live_pcm", False):
            self._current_spectrum = None
            return
        if norm in self._spectrum_cache:
            self._current_spectrum = self._spectrum_cache[norm]
            return
        self._current_spectrum = None
        cancel_ev = threading.Event()
        self._spectrum_cancel = cancel_ev

        async def _load() -> None:
            from engine.audio_spectrum import extract_track_spectrum

            spec = await asyncio.to_thread(extract_track_spectrum, norm, cancel_event=cancel_ev)
            if gen != self._spectrum_gen or self._disposed or cancel_ev.is_set():
                return
            if len(self._spectrum_cache) >= _SPECTRUM_CACHE_MAX:
                oldest = next(iter(self._spectrum_cache))
                self._spectrum_cache.pop(oldest, None)
            self._spectrum_cache[norm] = spec
            self._current_spectrum = spec

        self._spawn_ui_task(_load())

    async def _cava_loop(self) -> None:
        loop = asyncio.get_running_loop()
        frame_at = anchor_at = previous_at = loop.time()
        anchor_ms = self._position_ms
        try:
            while self._cava_can_animate():
                now = loop.time()
                self._cava_phase += (now - previous_at) * 1.8
                previous_at = now
                spec = self._current_spectrum
                if self._position_ms != anchor_ms:
                    anchor_ms = self._position_ms
                    anchor_at = now
                # El ticker sondea a 4 Hz; avanza entre lecturas sin extrapolar un hueco largo.
                pos_ms = anchor_ms + round(min(now - anchor_at, _TICKER_INTERVAL_S) * 1000)
                for viz in (getattr(self, "_viz_left", None), getattr(self, "_viz_right", None)):
                    if viz is not None and viz.visible:
                        targets = self._live_spectrum.sample(viz._bar_count)
                        if targets is None and spec is not None and viz._bar_count > 0:
                            targets = spec.sample_at(pos_ms, viz._bar_count)
                        viz.step(self._cava_phase, playing=True, targets=targets)
                        try:
                            if hasattr(viz, "update_canvas"):
                                viz.update_canvas()
                            else:
                                viz.update()
                        except Exception:
                            pass
                frame_at = max(frame_at + _CAVA_INTERVAL_S, loop.time())
                await asyncio.sleep(frame_at - loop.time())
        except asyncio.CancelledError:
            pass
        finally:
            self._cava_task = None

    def _needs_fast_ticker(self) -> bool:
        """Usa 250 ms solo cuando hace falta precisión sub-segundo; si no, 1 s."""
        if self._ab_a_ms is not None and self._ab_b_ms is not None:
            return True
        if not getattr(self, "_ui_suspended", False):
            if self._cava_can_animate():
                return True
            for cb in list(self._pos_listeners):
                owner = getattr(cb, "__self__", None)
                if getattr(owner, "actively_visible", False) and getattr(owner, "_synced", False):
                    return True
        fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
        if (
            fade_s > 0
            and not self._crossfade_triggered
            and (
                self._position_ms == 0
                or self._duration_ms <= 0
                or self._position_ms >= self._duration_ms - (fade_s * 1000 + 2500)
            )
        ):
            return True
        return False

    async def _ticker_loop(self) -> None:
        try:
            while not self._disposed and self._audio_state == fta.AudioState.PLAYING:
                interval = _TICKER_INTERVAL_S if self._needs_fast_ticker() else _TICKER_IDLE_INTERVAL_S
                await asyncio.sleep(interval)
                if self._disposed or self._audio_state != fta.AudioState.PLAYING:
                    break
                audio = self.audio
                if audio is None:
                    break
                cur_before = self.queue.current
                load_before = self._playback_load_id
                generation = self.listening.generation if self.listening else None
                try:
                    pos = await audio.get_current_position()
                    if (
                        self._disposed
                        or load_before != self._playback_load_id
                        or self.audio is not audio
                        or self.queue.current is not cur_before
                        or self._audio_state != fta.AudioState.PLAYING
                    ):
                        continue
                    ms = _to_ms(pos)
                    if ms > self._pending_play_start_pos:
                        self._playback_confirmed_playing = True
                    if ms >= 0 and self._accept_polled_position(ms):
                        self._position_ms = ms
                        if (self.listening and generation == self.listening.generation
                                and cur_before is not None and not self._scrubbing):
                            self.listening.observe(cur_before.track, ms, self._duration_ms, load_before)
                    if self._duration_ms <= 0:
                        dur = await audio.get_duration()
                        if (
                            self._disposed
                            or self.audio is not audio
                            or self.queue.current is not cur_before
                            or self._audio_state != fta.AudioState.PLAYING
                        ):
                            continue
                        dms = _to_ms(dur)
                        if dms > 0:
                            self._duration_ms = dms
                except Exception:
                    pass
                if (
                    self._disposed
                    or self.audio is not audio
                    or self.queue.current is not cur_before
                    or self._audio_state != fta.AudioState.PLAYING
                ):
                    continue
                if not self._scrubbing:
                    if (
                        self._ab_a_ms is not None
                        and self._ab_b_ms is not None
                        and self._position_ms >= self._ab_b_ms
                    ):
                        self.seek_to(self._ab_a_ms)
                        continue
                    self._update_progress_visual(self._position_ms)
                fade_s = int(getattr(settings_store, "get_fade_seconds", lambda: 0)() or 0)
                if (
                    fade_s > 0
                    and not self._crossfade_triggered
                    and not self._muted
                    and self._volume > 0.0
                    and self.queue.repeat != RepeatMode.ONE
                    and self._duration_ms > (fade_s * 1000 + 500)
                    and self._position_ms >= self._duration_ms - (fade_s * 1000)
                ):
                    outgoing = self.queue.current
                    if self._begin_crossfade_to_next(fade_s):
                        self._last_radio_seed = outgoing
                        continue
        except asyncio.CancelledError:
            return

    # ── sincronización visual ──────────────────────────────────────────

    def _update_progress_visual(self, pos_ms: int) -> None:
        if getattr(self, "_ui_suspended", False):
            return
        dur = self._duration_ms
        if self._is_scene_covering_bar():
            self._notify_position_listeners(pos_ms, dur)
            return
        frac = max(0.0, min(1.0, pos_ms / dur)) if dur > 0 else 0.0
        new_w = frac * self._track_width
        pos_s = _fmt_ms(pos_ms)
        dur_s = f"−{_fmt_ms(max(0, dur - pos_ms))}" if dur > 0 else "0:00"
        fill_changed = (
            self._scrubbing
            or pos_ms == 0
            or self._last_rendered_fill_w < 0.0
            or abs(new_w - self._last_rendered_fill_w) >= _PROGRESS_MIN_DELTA_PX
        )
        pos_changed = pos_s != self._last_rendered_pos_txt
        dur_changed = dur_s != self._last_rendered_dur_txt
        if fill_changed:
            self._progress_fill.width = new_w
            self._last_rendered_fill_w = new_w
        if pos_changed:
            self._time_pos_txt.value = pos_s
            self._last_rendered_pos_txt = pos_s
        if dur_changed:
            self._time_dur_txt.value = dur_s
            self._last_rendered_dur_txt = dur_s
        disc = getattr(self, "_disc_peek", None)
        if disc is not None and hasattr(disc, "ensure_spinning"):
            reduce_motion = bool(getattr(settings_store, "get_reduce_motion", lambda: False)())
            disc.ensure_spinning(
                self.is_playing
                and not self._disposed
                and self._window_focused
                and not reduce_motion
            )
        try:
            if fill_changed:
                self._progress_fill.update()
            if pos_changed:
                self._time_pos_txt.update()
            if dur_changed:
                self._time_dur_txt.update()
        except Exception:
            pass
        self._notify_position_listeners(pos_ms, dur)

    def _sync_volume_icon(self) -> None:
        if self._muted or self._volume <= 0.0:
            self._mute_btn.icon_text.value = PIcons.SPEAKER_SLASH
            self._mute_btn.icon_text.color = ACCENT if self._muted else TEXT_MUTED
        elif self._volume < 0.5:
            self._mute_btn.icon_text.value = PIcons.SPEAKER_LOW
            self._mute_btn.icon_text.color = TEXT_MUTED
        else:
            self._mute_btn.icon_text.value = PIcons.SPEAKER_HIGH
            self._mute_btn.icon_text.color = TEXT_MUTED
        try:
            self._mute_btn.update()
        except Exception:
            pass

    def _apply_bar_ambient(
        self,
        pair: tuple[str, str] | None,
        *,
        has_track: bool,
        playing: bool = False,
        update_now: bool = True,
    ) -> None:
        wash = getattr(self, "_ambient_wash", None)
        if wash is None:
            return
        enabled = bool(getattr(settings_store, "get_scene_ambient_bg", lambda: True)())
        if not has_track or not enabled:
            wash.opacity = 0.0
            wash.gradient = None
            if update_now:
                try:
                    wash.update()
                except Exception:
                    pass
            return
        from ui.theme.tokens import is_light_theme

        light = is_light_theme()
        if pair is not None:
            c1, c2 = pair
            a1, a2 = (0.28, 0.12) if light else (0.45, 0.20)
            colors = [
                ft.Colors.with_opacity(a1, c1),
                ft.Colors.with_opacity(a2, c2),
                ft.Colors.TRANSPARENT,
            ]
        else:
            a1 = 0.16 if light else 0.26
            colors = [
                ft.Colors.with_opacity(a1, ACCENT),
                ft.Colors.with_opacity(a1 * 0.45, ACCENT),
                ft.Colors.TRANSPARENT,
            ]
        wash.gradient = ft.LinearGradient(
            begin=ft.Alignment.CENTER_LEFT,
            end=ft.Alignment.CENTER_RIGHT,
            colors=colors,
            stops=[0.0, 0.55, 1.0],
        )
        wash.opacity = 1.0 if playing else 0.45
        for viz in (getattr(self, "_viz_left", None), getattr(self, "_viz_right", None)):
            if viz is not None:
                viz.set_palette(pair)
                if update_now and viz.visible:
                    try:
                        viz.update()
                    except Exception:
                        pass
        if update_now:
            try:
                wash.update()
            except Exception:
                pass

    def _refresh_bar_ambient(self, img_url: str, *, has_track: bool, playing: bool) -> None:
        self._ambient_playing = playing
        enabled = bool(getattr(settings_store, "get_scene_ambient_bg", lambda: True)())
        if not has_track or not enabled:
            self._ambient_gen += 1
            self._ambient_loaded_url = None
            self._apply_bar_ambient(None, has_track=False, playing=False, update_now=False)
            return
        if not img_url:
            self._ambient_gen += 1
            self._ambient_loaded_url = ""
            self._apply_bar_ambient(None, has_track=True, playing=playing, update_now=False)
            return
        if img_url in self._ambient_cache:
            self._ambient_loaded_url = img_url
            self._apply_bar_ambient(
                self._ambient_cache[img_url],
                has_track=True,
                playing=playing,
                update_now=False,
            )
            return

        # Aplica un tinte inmediato con el acento mientras se extraen los dominantes
        self._apply_bar_ambient(None, has_track=True, playing=playing, update_now=False)
        self._ambient_gen += 1
        gen = self._ambient_gen

        async def _load() -> None:
            def _worker() -> tuple[str, str] | None:
                cover_src = cover_art.resolve_local_cover(img_url)
                if cover_src is None:
                    return None
                return cover_art.extract_ambient_pair(cover_src, max_y=0.28)

            pair = await asyncio.to_thread(_worker)
            if gen != self._ambient_gen or self._disposed:
                return
            if len(self._ambient_cache) >= _AMBIENT_CACHE_MAX:
                self._ambient_cache.pop(next(iter(self._ambient_cache)), None)
            self._ambient_cache[img_url] = pair
            self._ambient_loaded_url = img_url
            self._apply_bar_ambient(
                pair,
                has_track=self.queue.current is not None,
                playing=self._audio_state == fta.AudioState.PLAYING,
                update_now=True,
            )

        try:
            asyncio.get_running_loop().create_task(_load())
        except RuntimeError:
            run_task = getattr(self._page_ref, "run_task", None)
            if callable(run_task):
                try:
                    run_task(_load)
                except Exception:
                    pass

    def _sync_ui(self) -> None:
        cur = self.queue.current
        has_queue = bool(self.queue.order)
        playing = self._audio_state == fta.AudioState.PLAYING

        if cur is not None:
            tr = cur.track
            is_stream = bool(getattr(cur, "is_stream", False))
            title = tr.name or os.path.basename(cur.path)
            fallback_artist = t("player.common.unknown_artist") if is_stream else t("player.common.local_file")
            artist = tr.artist or fallback_artist
            self._title_txt.value = title
            self._title_txt.tooltip = title
            self._title_txt.font_family = font_family_for(title, "bold")
            if title != self._marquee_title:
                self._marquee_title = title
                self._restart_title_marquee()
            else:
                self._sync_title_marquee()
            self._artist_txt.value = artist
            self._artist_txt.font_family = font_family_for(artist)
            sync_explicit_badge(self._explicit_badge)
            self._explicit_badge.visible = bool(getattr(tr, "is_explicit", False))
            img_url = tr.img_url or ""
            if img_url != self._last_thumb_url:
                self._last_thumb_url = img_url
                update_thumb_content(
                    self._thumb_box, img_url, box=PLAYER_THUMB_SIZE, icon_size=18
                )
            if img_url != self._ambient_loaded_url or playing != self._ambient_playing:
                self._refresh_bar_ambient(img_url, has_track=True, playing=playing)
            if is_stream:
                self._badge_box.visible = False
                stream_src = str(getattr(cur, "path", "") or "")
                self._refresh_track_spectrum(stream_src if stream_src.startswith(("http://", "https://")) else "")
            else:
                self._badge_txt.value = f"· {(cur.container or cur.codec or 'audio').upper()}"
                self._badge_box.tooltip = cur.stream_tooltip
                self._badge_box.visible = True
                self._refresh_track_spectrum(cur.path)
            if self._duration_ms <= 0 and cur.duration_ms > 0:
                self._duration_ms = cur.duration_ms
        else:
            self._title_txt.value = t("player.bar.no_playback")
            self._title_txt.tooltip = None
            self._title_txt.font_family = FONT_HEADLINE_BOLD
            self._artist_txt.value = t("player.bar.select_downloaded_track")
            self._artist_txt.font_family = FONT_TEXT
            self._explicit_badge.visible = False
            if self._marquee_title is not None:
                self._marquee_title = None
                self._title_marquee_seq += 1
                task = self._title_marquee_task
                if task is not None and not task.done():
                    task.cancel()
                self._title_marquee_task = None
            if self._last_thumb_url != "":
                self._last_thumb_url = ""
                update_thumb_content(
                    self._thumb_box, "", box=PLAYER_THUMB_SIZE, icon_size=18
                )
            if self._ambient_loaded_url is not None or self._ambient_playing is not False:
                self._refresh_bar_ambient("", has_track=False, playing=False)
            self._badge_txt.value = ""
            self._badge_box.tooltip = t("player.bar.format_tooltip")
            self._badge_box.visible = False
            self._refresh_track_spectrum("")

        self._play_btn.icon_text.value = PIcons.PAUSE if playing else PIcons.PLAY
        self._play_btn.icon_text.font_family = FONT_PHOSPHOR_FILL
        self._play_btn.disabled = not has_queue
        self._play_btn.opacity = 0.4 if not has_queue else 1.0
        self._prev_btn.disabled = not has_queue
        self._prev_btn.opacity = 0.4 if not has_queue else 1.0
        self._next_btn.disabled = not has_queue
        self._next_btn.opacity = 0.4 if not has_queue else 1.0

        set_icon_button_state(
            self._shuffle_btn,
            color=ACCENT if self.queue.shuffle else TEXT_MUTED,
            fill=bool(self.queue.shuffle),
        )
        self._shuffle_btn.tooltip = (
            t("player.bar.shuffle_on") if self.queue.shuffle else t("player.bar.shuffle_off")
        )
        if hasattr(self, "_ab_btn") and hasattr(self, "_ab_txt"):
            ab_active = self._ab_a_ms is not None and self._ab_b_ms is not None
            ab_pending = self._ab_a_ms is not None and self._ab_b_ms is None
            self._ab_btn.visible = ab_active or ab_pending
            self._ab_btn.opacity = 0.4 if not has_queue else 1.0
            if ab_active:
                self._ab_txt.value = "A–B"
                self._ab_txt.color = ACCENT
                self._ab_btn.border = ft.Border.all(0.8, ACCENT)
                self._ab_btn.tooltip = t(
                    "player.bar.ab_active",
                    a=_fmt_ms(self._ab_a_ms or 0),
                    b=_fmt_ms(self._ab_b_ms or 0),
                )
            elif ab_pending:
                self._ab_txt.value = "A–"
                self._ab_txt.color = ACCENT
                self._ab_btn.border = ft.Border.all(0.8, ACCENT)
                self._ab_btn.tooltip = t(
                    "player.bar.ab_a_set",
                    a=_fmt_ms(self._ab_a_ms or 0),
                )
            else:
                self._ab_txt.value = "A-B"
                self._ab_txt.color = TEXT_MUTED
                self._ab_btn.border = ft.Border.all(0.8, ft.Colors.TRANSPARENT)
                self._ab_btn.tooltip = None

        if self.queue.repeat == RepeatMode.ONE:
            set_icon_button_state(
                self._repeat_btn,
                glyph=PIcons.REPEAT_ONCE,
                color=ACCENT,
                fill=True,
            )
            self._repeat_btn.tooltip = t("player.bar.repeat_one")
        elif self.queue.repeat == RepeatMode.ALL:
            set_icon_button_state(
                self._repeat_btn,
                glyph=PIcons.REPEAT,
                color=ACCENT,
                fill=True,
            )
            self._repeat_btn.tooltip = t("player.bar.repeat_all")
        else:
            set_icon_button_state(
                self._repeat_btn,
                glyph=PIcons.REPEAT,
                color=TEXT_MUTED,
                fill=False,
            )
            self._repeat_btn.tooltip = t("player.bar.repeat_off")
        if getattr(self, "_autoplay_btn", None) is not None:
            effective = self._effective_autoplay()
            set_icon_button_state(self._autoplay_btn, color=ACCENT if effective else TEXT_MUTED)
            self._autoplay_btn.icon_text.font_family = FONT_TEXT
            self._autoplay_btn.tooltip = t("player.radio.on" if effective else "player.radio.off")
        if hasattr(self, "_repeat_dot"):
            self._repeat_dot.visible = self.queue.repeat != RepeatMode.OFF

        self._queue_count_txt.value = str(len(self.queue.order))
        self._metadata_btn.visible = bool(cur and not cur.is_stream and cur.path)
        if hasattr(self, "_track_menu_btn"):
            self._track_menu_btn.visible = cur is not None
        meta_col = getattr(self, "_meta_col", None)
        if meta_col is not None:
            title_s = str(getattr(self._title_txt, "value", "") or "")
            artist_s = str(getattr(self._artist_txt, "value", "") or "")
            exp_w = 22 if getattr(self._explicit_badge, "visible", False) else 0
            badge_w = 48 if getattr(self._badge_box, "visible", False) else 0
            est_w = max(len(title_s) * 7.8 + exp_w, len(artist_s) * 6.6 + badge_w) + 8
            meta_col.width = min(224, max(76, int(est_w)))
        is_fav = self._is_current_favorite()
        if hasattr(self, "_fav_btn"):
            set_icon_button_state(
                self._fav_btn,
                color=ACCENT if is_fav else TEXT_MUTED,
                fill=bool(is_fav),
            )
            self._fav_btn.tooltip = (
                t("player.bar.favorite_remove") if is_fav else t("player.bar.favorite_add")
            )
        self._sync_volume_icon()
        disc = getattr(self, "_disc_peek", None)
        if disc is not None:
            reduce_motion = bool(getattr(settings_store, "get_reduce_motion", lambda: False)())
            disc.set_spinning(
                playing
                and not self._disposed
                and self._window_focused
                and not self._is_scene_covering_bar()
                and not reduce_motion
            )
        if not self._scrubbing:
            self._update_progress_visual(self._position_ms)

        try:
            self.update()
        except Exception:
            pass

    def attach_mpris(self, service: MPRISService) -> None:
        """Enlaza el servicio MPRIS a través de ``MprisController`` (no-op en Android)."""
        from ui.mobile import is_android

        if is_android(self._page_ref):
            return
        self._mpris.attach(service)

    def _notify_mpris(self) -> None:
        self._mpris.notify()
        self._media_session.notify()

    def _notify_mpris_playing(self, playable_or_track: PlayableTrack | Track) -> None:
        self._mpris.notify_playing(playable_or_track)
        self._media_session.end_transition()
        self._media_session.notify_playing(playable_or_track)
