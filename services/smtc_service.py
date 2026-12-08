"""services/smtc_service.py — Integración nativa Windows SMTC (System Media Transport Controls).

Implementa la misma interfaz que ``MPRISService`` para reutilizar
``ui.player.player_mpris.MprisController`` sin duplicar lógica de reproducción.
En plataformas distintas de Windows o sin el paquete opcional ``winrt``/``winsdk``,
degrada de forma silenciosa y segura.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
from datetime import timedelta
from typing import Any, Callable

from services.mpris_service import LoopStatus, PlaybackStatus

logger = logging.getLogger(__name__)


def _import_winrt_media() -> tuple[Any, Any, Any, Any] | None:
    """Importa los namespaces WinRT de Media (``winrt`` o ``winsdk``) si están disponibles."""
    for root in ("winrt", "winsdk"):
        try:
            media_mod = __import__(f"{root}.windows.media", fromlist=["MediaPlaybackStatus"])
            playback_mod = __import__(f"{root}.windows.media.playback", fromlist=["MediaPlayer"])
            streams_mod = __import__(f"{root}.windows.storage.streams", fromlist=["RandomAccessStreamReference"])
            found_mod = __import__(f"{root}.windows.foundation", fromlist=["Uri"])
            return media_mod, playback_mod, streams_mod, found_mod
        except Exception:
            continue
    return None


class SMTCService:
    """Puente Windows SMTC compatible con la interfaz de ``MPRISService``."""

    def __init__(self) -> None:
        self._handlers: dict[str, Callable[..., Any]] = {}
        self._on_ready: Callable[[], None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._player: Any = None
        self._smtc: Any = None
        self._media_mod: Any = None
        self._streams_mod: Any = None
        self._found_mod: Any = None
        self._btn_token: Any = None
        self._duration_ms: int = 0
        self._started: bool = False

    def set_handlers(self, on_ready: Callable[[], None] | None = None, **handlers: Callable[..., Any]) -> None:
        self._on_ready = on_ready
        self._handlers = {k: v for k, v in handlers.items() if callable(v)}

    async def start(self) -> bool:
        if sys.platform != "win32":
            return False
        mods = _import_winrt_media()
        if mods is None:
            logger.debug("SMTC desactivado: paquete winrt/winsdk no instalado.")
            return False

        media_mod, playback_mod, streams_mod, found_mod = mods
        try:
            self._loop = asyncio.get_running_loop()
            player = playback_mod.MediaPlayer()
            player.command_manager.is_enabled = False
            smtc = player.system_media_transport_controls
            smtc.is_enabled = True
            smtc.is_play_enabled = True
            smtc.is_pause_enabled = True
            smtc.is_stop_enabled = True
            smtc.is_next_enabled = True
            smtc.is_previous_enabled = True
            self._btn_token = smtc.add_button_pressed(self._on_button_pressed)
            self._player = player
            self._smtc = smtc
            self._media_mod = media_mod
            self._streams_mod = streams_mod
            self._found_mod = found_mod
            self._started = True
            if callable(self._on_ready):
                self._on_ready()
            return True
        except Exception as exc:
            logger.warning("No se pudo inicializar Windows SMTC: %s", exc)
            self.stop()
            return False

    def _dispatch_handler(self, name: str) -> None:
        fn = self._handlers.get(name)
        if not callable(fn):
            return
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(fn)
                return
            except RuntimeError:
                pass
        try:
            fn()
        except Exception:
            pass

    def _on_button_pressed(self, _sender: Any, args: Any) -> None:
        if self._media_mod is None:
            return
        btn_enum = getattr(self._media_mod, "SystemMediaTransportControlsButton", None)
        if btn_enum is None:
            return
        button = getattr(args, "button", None)
        mapping = {
            getattr(btn_enum, "PLAY", object()): "play",
            getattr(btn_enum, "PAUSE", object()): "pause",
            getattr(btn_enum, "STOP", object()): "stop",
            getattr(btn_enum, "NEXT", object()): "next",
            getattr(btn_enum, "PREVIOUS", object()): "previous",
        }
        action = mapping.get(button)
        if action:
            self._dispatch_handler(action)

    def set_current_track(
        self,
        title: str,
        artist: str,
        *,
        album: str = "",
        img_url: str = "",
        source_url: str = "",
        duration_ms: int = 0,
    ) -> None:
        del source_url
        self._duration_ms = max(0, int(duration_ms or 0))
        if not self._started or self._smtc is None or self._media_mod is None:
            return
        try:
            updater = self._smtc.display_updater
            updater.type = self._media_mod.MediaPlaybackType.MUSIC
            props = updater.music_properties
            props.title = str(title or "")
            props.artist = str(artist or "")
            props.album_title = str(album or "")
            thumb = self._build_thumbnail(img_url)
            if thumb is not None:
                updater.thumbnail = thumb
            updater.update()
        except Exception as exc:
            logger.debug("SMTC set_current_track falló: %s", exc)

    def _build_thumbnail(self, img_url: str) -> Any:
        if not img_url or self._streams_mod is None or self._found_mod is None:
            return None
        try:
            if img_url.startswith(("http://", "https://")):
                uri = self._found_mod.Uri(img_url)
                return self._streams_mod.RandomAccessStreamReference.create_from_uri(uri)
            if os.path.isfile(img_url):
                abs_path = os.path.abspath(img_url).replace("\\", "/")
                uri = self._found_mod.Uri(f"file:///{abs_path.lstrip('/')}")
                return self._streams_mod.RandomAccessStreamReference.create_from_uri(uri)
        except Exception:
            return None
        return None

    def clear_track(self) -> None:
        self._duration_ms = 0
        if not self._started or self._smtc is None:
            return
        try:
            updater = self._smtc.display_updater
            updater.clear_all()
            updater.update()
        except Exception:
            pass

    def set_playback_status(self, status: PlaybackStatus) -> None:
        if not self._started or self._smtc is None or self._media_mod is None:
            return
        try:
            enum = self._media_mod.MediaPlaybackStatus
            if status == PlaybackStatus.PLAYING:
                self._smtc.playback_status = enum.PLAYING
            elif status == PlaybackStatus.PAUSED:
                self._smtc.playback_status = enum.PAUSED
            else:
                self._smtc.playback_status = enum.STOPPED
        except Exception:
            pass

    def set_position(self, position_ms: int) -> None:
        if not self._started or self._smtc is None or self._media_mod is None:
            return
        if self._duration_ms <= 0:
            return
        try:
            tl_cls = getattr(self._media_mod, "SystemMediaTransportControlsTimelineProperties", None)
            if tl_cls is None:
                return
            tl = tl_cls()
            tl.start_time = timedelta(0)
            tl.min_seek_time = timedelta(0)
            tl.position = timedelta(milliseconds=max(0, int(position_ms)))
            tl.end_time = timedelta(milliseconds=self._duration_ms)
            tl.max_seek_time = timedelta(milliseconds=self._duration_ms)
            self._smtc.update_timeline_properties(tl)
        except Exception:
            pass

    def set_modes(
        self,
        *,
        shuffle: bool = False,
        loop: LoopStatus = LoopStatus.NONE,
        volume: float = 1.0,
    ) -> None:
        del shuffle, loop, volume

    def notify_seeked(self, position_ms: int) -> None:
        self.set_position(position_ms)

    def stop(self) -> None:
        self._started = False
        smtc = self._smtc
        if smtc is not None:
            try:
                if self._btn_token is not None:
                    smtc.remove_button_pressed(self._btn_token)
            except Exception:
                pass
            try:
                smtc.is_enabled = False
            except Exception:
                pass
        self._btn_token = None
        self._smtc = None
        self._player = None
