"""Controles SMTC para el proceso Python que inicia el cliente Flet."""

from __future__ import annotations

import asyncio
import base64
import ctypes
from datetime import timedelta

from winrt.windows.foundation import Uri
from winrt.windows.media import (
    MediaPlaybackStatus,
    MediaPlaybackType,
    SystemMediaTransportControlsButton,
    SystemMediaTransportControlsTimelineProperties,
)
from winrt.windows.media.playback import MediaPlayer
from winrt.windows.storage.streams import (
    DataWriter,
    InMemoryRandomAccessStream,
    RandomAccessStreamReference,
)

_BUTTON_ACTIONS = {
    SystemMediaTransportControlsButton.PLAY: "play",
    SystemMediaTransportControlsButton.PAUSE: "pause",
    SystemMediaTransportControlsButton.STOP: "stop",
    SystemMediaTransportControlsButton.NEXT: "skip_to_next",
    SystemMediaTransportControlsButton.PREVIOUS: "skip_to_previous",
}
_STATUSES = {
    "playing": MediaPlaybackStatus.PLAYING,
    "paused": MediaPlaybackStatus.PAUSED,
    "stopped": MediaPlaybackStatus.STOPPED,
}


class WindowsMediaSession:
    def __init__(self, on_action) -> None:
        self._on_action = on_action
        self._host = None
        self._controls = None
        self._loop = None
        self._button_token = None
        self._seek_token = None
        self._property_token = None
        self._owns_apartment = False
        self._duration_ms = 0

    async def activate(self) -> bool:
        if self._controls is not None:
            return True
        self._loop = asyncio.get_running_loop()
        result = ctypes.windll.combase.RoInitialize(1)
        self._owns_apartment = result in (0, 1)
        if result < 0 and result != -2147417850:  # RPC_E_CHANGED_MODE
            raise OSError(f"RoInitialize: HRESULT 0x{result & 0xFFFFFFFF:08x}")
        try:
            # GetForWindow requiere un HWND propio. El cliente Flet está en otro
            # proceso. MediaPlayer actúa como propietario de SMTC, sin fuente.
            self._host = MediaPlayer()
            self._host.command_manager.is_enabled = False
            controls = self._host.system_media_transport_controls
            self._controls = controls
            self._button_token = controls.add_button_pressed(self._button_pressed)
            self._seek_token = controls.add_playback_position_change_requested(self._seek_requested)
            try:
                self._property_token = controls.add_property_changed(self._property_changed)
            except Exception:
                self._property_token = None
            controls.is_play_enabled = controls.is_pause_enabled = True
            controls.is_next_enabled = controls.is_previous_enabled = True
            controls.is_stop_enabled = True
            controls.is_enabled = True
        except Exception:
            await self.deactivate()
            raise
        return True

    async def deactivate(self) -> bool:
        self._loop = None
        controls, self._controls = self._controls, None
        host, self._host = self._host, None
        try:
            if controls is not None:
                if self._button_token is not None:
                    controls.remove_button_pressed(self._button_token)
                if self._seek_token is not None:
                    controls.remove_playback_position_change_requested(self._seek_token)
                if self._property_token is not None:
                    controls.remove_property_changed(self._property_token)
                controls.is_enabled = False
        finally:
            self._button_token = self._seek_token = self._property_token = None
            try:
                if host is not None:
                    host.close()
            finally:
                if self._owns_apartment:
                    self._owns_apartment = False
                    ctypes.windll.combase.RoUninitialize()
        return True

    def _dispatch(self, action: str, position_ms: int | None = None, value=None) -> None:
        loop = self._loop
        if loop is not None:
            try:
                loop.call_soon_threadsafe(self._on_action, action, position_ms, value)
            except RuntimeError:
                pass

    def _button_pressed(self, _sender, args) -> None:
        action = _BUTTON_ACTIONS.get(args.button)
        if action:
            self._dispatch(action)

    def _seek_requested(self, _sender, args) -> None:
        self._dispatch("seek_to", int(args.requested_playback_position.total_seconds() * 1000))

    def _property_changed(self, sender, args) -> None:
        prop = str(getattr(args, "property", "")).lower()
        if "shuffle" in prop:
            self._dispatch("set_shuffle", value=bool(getattr(sender, "shuffle_enabled", False)))
        elif "repeat" in prop:
            raw = str(getattr(sender, "auto_repeat_mode", "")).lower()
            value = "Track" if "track" in raw else "Playlist" if "list" in raw else "None"
            self._dispatch("set_repeat", value=value)

    def set_modes(self, *, shuffle: bool, repeat) -> bool:
        """Publica aleatorio/repetir en el flyout; el volumen no tiene API SMTC."""
        controls = self._controls
        if controls is None:
            return False
        controls.shuffle_enabled = bool(shuffle)
        name = str(getattr(repeat, "name", "") or repeat or "").upper()
        mode_name = (
            "Track" if name in ("ONE", "TRACK") else "Playlist" if name in ("ALL", "PLAYLIST", "LIST") else "None"
        )
        auto_repeat = None
        for module_name in ("winrt.windows.media.playback", "winsdk.windows.media.playback"):
            try:
                module = __import__(module_name, fromlist=["MediaPlaybackAutoRepeatMode"])
                auto_repeat = getattr(module, "MediaPlaybackAutoRepeatMode", None)
                if auto_repeat is not None:
                    break
            except Exception:
                continue
        if auto_repeat is not None:
            controls.auto_repeat_mode = getattr(auto_repeat, mode_name)
        return True

    async def set_metadata(
        self, *, title: str, artist: str, album: str, artwork_url: str, duration_ms: int,
    ) -> bool:
        display = self._controls.display_updater
        thumbnail = None
        if artwork_url:
            try:
                if artwork_url.startswith("data:image/"):
                    data = base64.b64decode(artwork_url.split(",", 1)[1], validate=True)
                    stream = InMemoryRandomAccessStream()
                    with DataWriter(stream) as writer:
                        writer.write_bytes(data)
                        await writer.store_async()
                        writer.detach_stream()
                    stream.seek(0)
                    thumbnail = RandomAccessStreamReference.create_from_stream(stream)
                else:
                    thumbnail = RandomAccessStreamReference.create_from_uri(Uri(artwork_url))
            except (OSError, ValueError):
                pass
        display.clear_all()
        display.type = MediaPlaybackType.MUSIC
        display.music_properties.title = title
        display.music_properties.artist = artist
        display.music_properties.album_title = album
        if thumbnail is not None:
            display.thumbnail = thumbnail
        self._duration_ms = max(0, duration_ms)
        display.update()
        return True

    async def set_playback_state(self, *, status: str, position_ms: int) -> bool:
        controls = self._controls
        timeline = SystemMediaTransportControlsTimelineProperties()
        timeline.end_time = timeline.max_seek_time = timedelta(milliseconds=self._duration_ms)
        timeline.position = timedelta(milliseconds=max(0, min(position_ms, self._duration_ms)))
        controls.update_timeline_properties(timeline)
        controls.playback_status = _STATUSES[status]
        return True
