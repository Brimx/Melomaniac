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
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable

import flet as ft
import flet_audio as fta

from core.i18n import t
from core.models import Track
from core.playback import (
    PlayableTrack,
    PlayQueue,
    RepeatMode,
    deserialize_playback_item,
    serialize_playback_item,
)
from services import settings_store

if TYPE_CHECKING:
    from services.mpris_service import MPRISService
from ui.theme.tokens import (
    BG_PANEL,
    BG_SURFACE,
    PLAYER_BAR_H,
    RADIUS_NONE,
)
from ui.components.widgets import (
    safe_update,
)
from ui.player.bar_layout import build_player_bar_layout
from ui.player.player_discord import DiscordPresenceController
from ui.player.player_media_session import MediaSessionController
from ui.player.player_mpris import MprisController
from ui.player import (
    bar_actions,
    bar_radio,
    bar_playback,
    bar_session,
    bar_transport,
    bar_visuals,
)
from ui.player.bar_radio import (
    _RadioRequest,
)
from ui.player.bar_playback import (
    _to_ms,
)

_POSITION_BACKSTEP_MS = 1500
_DEFAULT_TRACK_WIDTH = 240.0
_POS_LOG_ENV = "MELOMANIAC_AUDIO_POS_LOG"
_DEFAULT_POS_LOG_PATH = "/tmp/melomaniac_audio_pos.log"


def _resolve_pos_log_path() -> str | None:
    raw = (os.environ.get(_POS_LOG_ENV) or "").strip()
    if not raw or raw in ("0", "false", "no", "off"):
        return None
    if raw.lower() in ("1", "true", "yes", "on"):
        return _DEFAULT_POS_LOG_PATH
    return raw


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
        self._disc_listeners: list[Callable[[bool], None]] = []
        self._ui_suspended: bool = False
        self._last_rendered_pos_txt: str = ""
        self._last_rendered_dur_txt: str = ""
        self._last_rendered_fill_w: float = -1.0
        self._dbus_mpris = dbus_mpris
        self._mpris = MprisController(self)
        self._media_session = MediaSessionController(self)
        self._discord = DiscordPresenceController(self)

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
        self._resolving_seq: int | None = None
        self._resolve_paused: bool = False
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
        self.refresh_surface_style(update=False)
        self._sync_ui()

    def refresh_surface_style(self, *, update: bool = True) -> None:
        from ui.components.surfaces import apply_surface_style
        from ui.theme import tokens as _tok

        hairline = getattr(self, "_top_hairline_wrap", None)
        if hairline is not None:
            hairline.visible = (
                _tok.ACTIVE_SURFACE_STYLE == "docked" and not _tok.ACTIVE_GLASS_EFFECT
            )
        apply_surface_style(self, kind="player_bar", is_mobile=False)
        if update:
            safe_update(self)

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
                        lazy_init=True,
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
        http_headers: dict[str, str] | None = None,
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
            if getattr(audio, "supports_http_headers", False) is True:
                audio.http_headers = dict(http_headers or {})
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

    @property
    def resolution_pending(self) -> bool:
        """Hay una resolución de stream vigente (un stop u otra carga la invalidan)."""
        return self._resolving_seq == self._stream_req_seq

    @property
    def wants_playback(self) -> bool:
        """Intención de sonar: lo que alternan play/pausa, aun sin audio todavía."""
        if self.resolution_pending:
            return not self._resolve_paused
        return self.is_playing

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

    def subscribe_disc(self, cb: Callable[[bool], None]) -> None:
        """Avisa a otros discos compactos cada vez que se reevalúa el giro."""
        if cb not in self._disc_listeners:
            self._disc_listeners.append(cb)

    def unsubscribe_disc(self, cb: Callable[[bool], None]) -> None:
        if cb in self._disc_listeners:
            self._disc_listeners.remove(cb)

    def disc_should_spin(self) -> bool:
        return bar_visuals._disc_should_spin(self)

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

            return bool(favorites_store.is_favorite_track(cur))
        except Exception:
            return False

    _on_favorite_click = bar_actions._on_favorite_click
    open_metadata_editor_for_item = bar_actions.open_metadata_editor_for_item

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
            return bool(favorites_store.is_favorite_track(item))
        except Exception:
            return False

    toggle_favorite_for_item = bar_actions.toggle_favorite_for_item

    def _on_edit_metadata_click(self, _e=None) -> None:
        self.open_metadata_editor_for_item(self.queue.current)

    download_active_track = bar_actions.download_active_track
    build_active_track_actions = bar_actions.build_active_track_actions

    def _remove_active_from_queue(self, index: int) -> None:
        if hasattr(self, "remove_from_queue"):
            self.remove_from_queue(index)
            return
        if 0 <= index < len(self.queue.order):
            self.queue.remove(index)
            self._sync_ui()
            self._notify_listeners()

    _title_marquee_can_run = bar_visuals._title_marquee_can_run
    _stop_title_marquee = bar_visuals._stop_title_marquee
    _sync_title_marquee = bar_visuals._sync_title_marquee
    _restart_title_marquee = bar_visuals._restart_title_marquee
    _run_title_marquee = bar_visuals._run_title_marquee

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

    apply_audio_effects = bar_actions.apply_audio_effects

    def _on_media3_action(self, data: dict) -> None:
        """Usa los mismos controles de transporte que la barra del reproductor."""
        if self._disposed:
            return
        act = str((data or {}).get("action") or "").strip().lower()
        if act == "next":
            self._on_next_click()
        elif act == "previous":
            self._on_prev_click()
        elif (act == "play" and not self.wants_playback) or (
            act == "pause" and self.wants_playback
        ):
            self._on_play_pause_click()

    open_audio_effects_dialog = bar_actions.open_audio_effects_dialog
    open_audio_output_menu = bar_actions.open_audio_output_menu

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
        if method == "seek":
            self._discord.notify()

    # ── API pública de reproducción y cola ─────────────────────────────

    def play_single_track(self, track: Track) -> None:
        if self.autoplay:
            self.play_tracks([track])
        elif track.source_path and os.path.isfile(track.source_path):
            self.play_file(track.source_path, track)
        else:
            self._spawn_ui_task(self.play_remote_track(track))

    start_radio = bar_radio.start_radio
    _reset_radio_context = bar_radio._reset_radio_context
    _radio_track_started = bar_radio._radio_track_started
    _radio_listen_pause = bar_radio._radio_listen_pause
    _radio_pending_at_end = bar_radio._radio_pending_at_end
    _effective_autoplay = bar_radio._effective_autoplay
    _can_autoplay = bar_radio._can_autoplay
    _prepare_autoplay = bar_radio._prepare_autoplay
    _request_radio = bar_radio._request_radio
    similar_tracks = bar_radio.similar_tracks
    _fetch_radio = bar_radio._fetch_radio
    _radio_batch = bar_radio._radio_batch
    _apply_radio = bar_radio._apply_radio
    _advance_after_finish = bar_radio._advance_after_finish
    _finish_with_autoplay = bar_radio._finish_with_autoplay
    toggle_autoplay = bar_radio.toggle_autoplay

    def play_playable(self, playable: PlayableTrack, *, enqueue_first: bool = True) -> None:
        if enqueue_first:
            self.queue.enqueue(playable, play_now=True)
        self._load_and_play_current()

    play_stream = bar_playback.play_stream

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
            img_url=str(entry.get("img_url") or ""),
            platform="YouTube",
            duration_ms=duration_s * 1000,
            source_url=str(entry.get("url") or ""),
        )

    _open_playback_review = bar_playback._open_playback_review
    play_remote_track = bar_playback.play_remote_track
    play_file = bar_playback.play_file
    enqueue_file = bar_playback.enqueue_file
    play_files = bar_playback.play_files
    play_tracks = bar_playback.play_tracks
    enqueue_track = bar_playback.enqueue_track
    play_next = bar_playback.play_next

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

    _cancel_fade = bar_playback._cancel_fade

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

    _start_fade_in = bar_playback._start_fade_in
    _start_fade_out_pause = bar_playback._start_fade_out_pause

    @staticmethod
    def _playable_src(item: PlayableTrack | None) -> str | None:
        if item is None:
            return None
        if bool(getattr(item, "is_stream", False)) or str(item.path).startswith(("http://", "https://")):
            return str(item.path)
        abs_path = os.path.abspath(item.path)
        return abs_path if os.path.isfile(abs_path) else None

    _begin_crossfade_to_next = bar_playback._begin_crossfade_to_next

    _serialize_playback_item = staticmethod(serialize_playback_item)
    _deserialize_playback_item = staticmethod(deserialize_playback_item)

    _persist_playback_state = bar_session._persist_playback_state
    restore_last_playback = bar_session.restore_last_playback
    _skip_unresolvable = bar_playback._skip_unresolvable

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

    _refresh_stream_and_play = bar_playback._refresh_stream_and_play
    _spawn_stream_refresh = bar_playback._spawn_stream_refresh
    _cancel_stream_prefetch = bar_playback._cancel_stream_prefetch
    _upcoming_pending_streams = bar_playback._upcoming_pending_streams
    _schedule_stream_prefetch = bar_playback._schedule_stream_prefetch
    _load_and_play_current = bar_playback._load_and_play_current

    def _stop_playback(self) -> None:
        if self.listening:
            self.listening.finish("stop")
        self._on_new_playback()
        self._media_session.end_transition()
        self._discord.end_transition()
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
        self._discord.close()
        if self._spectrum_cancel is not None:
            self._spectrum_cancel.set()
            self._spectrum_cancel = None
        self._live_spectrum.clear()
        bar_visuals._sync_disc_motion(self)  # ya desechado: todos quietos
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

    _on_new_playback = bar_transport._on_new_playback
    _on_play_pause_click = bar_transport._on_play_pause_click
    _on_prev_click = bar_transport._on_prev_click
    _on_next_click = bar_transport._on_next_click
    _on_shuffle_click = bar_transport._on_shuffle_click
    _on_repeat_click = bar_transport._on_repeat_click
    clear_ab_repeat = bar_transport.clear_ab_repeat
    _on_ab_repeat_click = bar_transport._on_ab_repeat_click
    _on_mute_click = bar_transport._on_mute_click
    _on_volume_change = bar_transport._on_volume_change
    _apply_volume = bar_transport._apply_volume
    _on_media3_volume_change = bar_transport._on_media3_volume_change
    _on_volume_change_end = bar_transport._on_volume_change_end

    # ── barra de progreso animada y seek/scrub ─────────────────────────

    _on_track_size_change = bar_transport._on_track_size_change
    _x_to_ms = bar_transport._x_to_ms
    _on_progress_tap = bar_transport._on_progress_tap
    _on_scrub_start = bar_transport._on_scrub_start
    _on_scrub_update = bar_transport._on_scrub_update
    _on_scrub_end = bar_transport._on_scrub_end

    # ── callbacks del servicio Audio e instrumentación ─────────────────

    def _is_active_audio_event(self, e) -> bool:
        ctrl = getattr(e, "control", None)
        return ctrl is None or ctrl is self.audio

    _ensure_playback_started = bar_playback._ensure_playback_started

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
            self._discord.notify()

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
            self._discord.notify()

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
            and self.queue.current is not None
        ):
            cur_item = self.queue.current
            dur_ms = max(0, int(self._duration_ms or cur_item.duration_ms or 0))
            pos_ms = max(0, int(self._position_ms or 0))
            is_startup_drop = pos_ms == 0
            is_mid_track_drop = dur_ms > 0 and 0 < pos_ms < max(0, dur_ms - 3000)
            is_unexpected_stop = is_startup_drop or is_mid_track_drop or dur_ms <= 0
            if (
                self._expected_playing_stream is cur_item
                and (is_startup_drop or is_mid_track_drop)
                and self._stream_retry_count < 1
            ):
                self._stream_retry_count += 1
                self._expected_playing_stream = None
                self._stream_req_seq += 1
                resume_ms = pos_ms if is_mid_track_drop else 0
                self._spawn_stream_refresh(
                    cur_item,
                    seek_ms=resume_ms,
                    is_retry=True,
                    extension_failed=is_startup_drop,
                )
                return
            if is_unexpected_stop:
                self._audio_state = state
                if self.listening:
                    self.listening.finish("error")
                self._expected_playing_stream = None
                self._stop_ticker()
                err_key = (
                    "player.bar.stream_resolve_failed"
                    if cur_item.is_stream
                    else "player.bar.track_unavailable"
                )
                self._skip_unresolvable(f"{cur_item.track.name}: {t(err_key)}")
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
            self._discord.begin_transition()
        if state is fta.AudioState.PLAYING:
            if self._radio_started_at is None:
                self._radio_started_at = time.monotonic()
        else:
            self._radio_listen_pause()
        self._notify_mpris()
        if state == fta.AudioState.COMPLETED:
            self._expected_playing_stream = None
            if self.queue.repeat == RepeatMode.ONE and self.queue.current is not None:
                self._on_new_playback()
                self._crossfade_triggered = False
                self._position_ms = 0
                self._audio_state = fta.AudioState.PLAYING
                self._media_session.end_transition()
                self._media_session.notify()
                self._discord.notify()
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

    _ensure_ticker = bar_visuals._ensure_ticker
    _stop_ticker = bar_visuals._stop_ticker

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

    _sync_bar_motion = bar_visuals._sync_bar_motion
    _cava_can_animate = bar_visuals._cava_can_animate
    _sync_cava_state = bar_visuals._sync_cava_state
    _stop_cava = bar_visuals._stop_cava
    _refresh_track_spectrum = bar_visuals._refresh_track_spectrum
    _cava_loop = bar_visuals._cava_loop
    _needs_fast_ticker = bar_visuals._needs_fast_ticker
    _ticker_loop = bar_visuals._ticker_loop

    # ── sincronización visual ──────────────────────────────────────────

    _update_progress_visual = bar_visuals._update_progress_visual
    _sync_volume_icon = bar_visuals._sync_volume_icon
    _apply_bar_ambient = bar_visuals._apply_bar_ambient
    _refresh_bar_ambient = bar_visuals._refresh_bar_ambient
    _sync_ui = bar_visuals._sync_ui

    def attach_mpris(self, service: MPRISService) -> None:
        """Enlaza el servicio MPRIS a través de ``MprisController`` (no-op en Android)."""
        from ui.mobile import is_android

        if is_android(self._page_ref):
            return
        self._mpris.attach(service)

    def _notify_mpris(self) -> None:
        self._mpris.notify()
        self._media_session.notify()
        self._discord.notify()

    def _notify_mpris_playing(self, playable_or_track: PlayableTrack | Track) -> None:
        self._mpris.notify_playing(playable_or_track)
        self._media_session.end_transition()
        self._media_session.notify_playing(playable_or_track)
        self._discord.notify()

    def set_discord_presence(self, enabled: bool) -> None:
        self._discord.set_enabled(enabled)
