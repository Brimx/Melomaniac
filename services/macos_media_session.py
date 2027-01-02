"""Publicación Ahora suena y comandos multimedia de macOS."""

from __future__ import annotations

import asyncio
import base64
from threading import current_thread, main_thread

from AppKit import NSImage
from CoreFoundation import CFRunLoopRunInMode, kCFRunLoopDefaultMode
from Foundation import NSData
from MediaPlayer import (
    MPMediaItemArtwork,
    MPMediaItemPropertyAlbumTitle,
    MPMediaItemPropertyArtist,
    MPMediaItemPropertyArtwork,
    MPMediaItemPropertyPlaybackDuration,
    MPMediaItemPropertyTitle,
    MPNowPlayingInfoCenter,
    MPNowPlayingInfoPropertyElapsedPlaybackTime,
    MPNowPlayingInfoPropertyPlaybackRate,
    MPNowPlayingPlaybackStatePaused,
    MPNowPlayingPlaybackStatePlaying,
    MPNowPlayingPlaybackStateStopped,
    MPRemoteCommandCenter,
    MPRemoteCommandHandlerStatusCommandFailed,
    MPRemoteCommandHandlerStatusSuccess,
)

_COMMANDS = {
    "playCommand": "play",
    "pauseCommand": "pause",
    "togglePlayPauseCommand": "play_pause",
    "stopCommand": "stop",
    "nextTrackCommand": "skip_to_next",
    "previousTrackCommand": "skip_to_previous",
    "changePlaybackPositionCommand": "seek_to",
}
_STATUSES = {
    "playing": MPNowPlayingPlaybackStatePlaying,
    "paused": MPNowPlayingPlaybackStatePaused,
    "stopped": MPNowPlayingPlaybackStateStopped,
    # Sin estado nativo de carga: «sonando» con velocidad 0 conserva los controles.
    "buffering": MPNowPlayingPlaybackStatePlaying,
}


class MacOSMediaSession:
    def __init__(self, on_action) -> None:
        self._on_action = on_action
        self._loop = None
        self._run_loop_tick = None
        self._commands = []
        self._center = None
        self._metadata = {}

    async def activate(self) -> bool:
        if self._center is not None:
            return True
        if current_thread() is not main_thread():
            raise RuntimeError("Ahora suena requiere el run loop principal")
        self._loop = asyncio.get_running_loop()
        self._center = MPNowPlayingInfoCenter.defaultCenter()
        try:
            commands = MPRemoteCommandCenter.sharedCommandCenter()
            for selector, action in _COMMANDS.items():
                command = getattr(commands, selector)()
                target = command.addTargetWithHandler_(self._handler(action))
                self._commands.append((command, target))
                command.setEnabled_(True)
            self._pump_run_loop()
        except Exception:
            await self.deactivate()
            raise
        return True

    def _pump_run_loop(self) -> None:
        # El proceso Python de flet pack usa asyncio en el hilo principal.
        CFRunLoopRunInMode(kCFRunLoopDefaultMode, 0, True)
        self._run_loop_tick = self._loop.call_later(0.1, self._pump_run_loop)

    async def deactivate(self) -> bool:
        self._loop = None
        if self._run_loop_tick is not None:
            self._run_loop_tick.cancel()
            self._run_loop_tick = None
        for command, target in self._commands:
            command.setEnabled_(False)
            command.removeTarget_(target)
        self._commands.clear()
        if self._center is not None:
            self._center.setPlaybackState_(MPNowPlayingPlaybackStateStopped)
            self._center.setNowPlayingInfo_(None)
            self._center = None
        self._metadata.clear()
        return True

    def _handler(self, action: str):
        def dispatch(event):
            loop = self._loop
            if loop is None:
                return MPRemoteCommandHandlerStatusCommandFailed
            position_ms = int(event.positionTime() * 1000) if action == "seek_to" else None
            try:
                loop.call_soon_threadsafe(self._on_action, action, position_ms)
            except RuntimeError:
                return MPRemoteCommandHandlerStatusCommandFailed
            return MPRemoteCommandHandlerStatusSuccess

        return dispatch

    async def set_metadata(
        self, *, title: str, artist: str, album: str, artwork_url: str, duration_ms: int,
    ) -> bool:
        self._metadata = {
            MPMediaItemPropertyTitle: title,
            MPMediaItemPropertyArtist: artist,
            MPMediaItemPropertyAlbumTitle: album,
            MPMediaItemPropertyPlaybackDuration: max(0, duration_ms) / 1000,
        }
        if artwork_url.startswith("data:image/"):
            try:
                data = base64.b64decode(artwork_url.split(",", 1)[1], validate=True)
                image = NSImage.alloc().initWithData_(NSData.dataWithBytes_length_(data, len(data)))
                if image is not None:
                    self._metadata[MPMediaItemPropertyArtwork] = (
                        MPMediaItemArtwork.alloc().initWithBoundsSize_requestHandler_(
                            image.size(), lambda _size: image,
                        )
                    )
            except ValueError:
                pass
        return True

    async def set_playback_state(self, *, status: str, position_ms: int) -> bool:
        self._center.setNowPlayingInfo_({
            **self._metadata,
            MPNowPlayingInfoPropertyElapsedPlaybackTime: max(0, position_ms) / 1000,
            MPNowPlayingInfoPropertyPlaybackRate: 1.0 if status == "playing" else 0.0,
        })
        self._center.setPlaybackState_(_STATUSES[status])
        return True
