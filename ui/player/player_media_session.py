"""Sincroniza el reproductor con la sesión multimedia de Android, Windows y macOS."""

from __future__ import annotations

import asyncio
import base64
import os
import sys
from pathlib import Path
from urllib.request import url2pathname

from core.config import COVER_HTTP_TIMEOUT, COVER_MAX_BYTES
from core.models import Track
from core.platform import is_android
from core.playback import PlayableTrack, PlaybackState, normalize_playback_state

_TRANSITION_TIMEOUT_S = 20.0


def _prepare_artwork(artwork: str, source: str, macos: bool) -> str:
    if not artwork and source and os.path.isabs(source):
        from engine.parsers import local_cover_data_uri

        artwork = local_cover_data_uri(source)
    if os.path.isabs(artwork):
        artwork = Path(artwork).as_uri()
    if artwork.startswith("data:image/"):
        return artwork if len(artwork) <= COVER_MAX_BYTES * 4 // 3 else ""
    if not artwork.startswith(("http://", "https://", "file://")):
        return ""
    if not macos:
        return artwork

    # NSImage recibe bytes locales para que la red no se ejecute en un callback del SO.
    try:
        if artwork.startswith("file://"):
            with open(url2pathname(artwork.removeprefix("file://")), "rb") as file:
                data = file.read(COVER_MAX_BYTES + 1)
        else:
            import requests

            with requests.get(artwork, stream=True, timeout=COVER_HTTP_TIMEOUT) as response:
                response.raise_for_status()
                image = bytearray()
                for chunk in response.iter_content(8192):
                    image.extend(chunk)
                    if len(image) > COVER_MAX_BYTES:
                        return ""
                data = image
    except (OSError, ValueError):
        return ""
    if not data or len(data) > COVER_MAX_BYTES:
        return ""
    return "data:image/;base64," + base64.b64encode(data).decode("ascii")


class MediaSessionController:
    def __init__(self, player) -> None:
        self._player = player
        self._control = None
        self._checked = False
        self._active = False
        self._closed = False
        self._android = False
        self._lock = asyncio.Lock()
        self._track = None
        self._generation = 0
        self._metadata = None
        self._modes = None
        self._artwork = ""
        self._artwork_task = None
        self._transition_task = None
        self._failures = 0
        self._just_attached = False

    def attach(self) -> None:
        if self._checked or self._closed:
            return
        self._checked = True
        page = self._player._page_ref
        if getattr(page, "web", False):
            return
        self._android = is_android(page)
        if self._android:
            # Evita publicar dos MediaSession compitiendo por foco/Bluetooth cuando
            # AndroidX Media3 (MelomaniacMediaService) ya gestiona la sesión nativa.
            try:
                from services.media3_audio_backend import media3_backend_requested

                if media3_backend_requested(page):
                    return
            except Exception:
                pass
        try:
            if self._android:
                from flet_media_session import MediaSession

                control = MediaSession(on_action=self._on_action)
                page.overlay.append(control)
                try:
                    page.update()
                except Exception:
                    page.overlay.remove(control)
                    raise
                self._just_attached = True
            elif sys.platform == "win32":
                from services.windows_media_session import WindowsMediaSession

                control = WindowsMediaSession(self._dispatch_action)
            elif sys.platform == "darwin":
                from services.macos_media_session import MacOSMediaSession

                control = MacOSMediaSession(self._dispatch_action)
            else:
                return
            self._control = control
        except Exception as exc:
            self._player._log(f"[MediaSession] Control no disponible: {type(exc).__name__}")

    async def jobs(self, command: str) -> bool:
        self.attach()
        return bool(self._android and self._control and await self._control.jobs(command))

    def notify(self) -> None:
        if self._closed:
            return
        current = self._player.queue.current
        if current is not None and current is not self._track:
            self.notify_playing(current)
        elif self._control is not None:
            self._player._page_ref.run_task(self._sync)

    def reconcile(self) -> None:
        """Vuelve a intentar la conexión tras regresar a primer plano."""
        self._failures = 0
        self.notify()

    def begin_transition(self) -> None:
        """Conserva la sesión existente mientras se prepara la siguiente pista."""
        if self._active and not self._closed and self._transition_task is None:
            self._transition_task = self._player._page_ref.run_task(self._expire_transition)

    def end_transition(self) -> None:
        task, self._transition_task = self._transition_task, None
        if task is not None:
            task.cancel()

    async def _expire_transition(self) -> None:
        await asyncio.sleep(_TRANSITION_TIMEOUT_S)
        self._transition_task = None
        async with self._lock:
            if (
                self._active
                and self._transition_task is None
                and normalize_playback_state(self._player._audio_state) != PlaybackState.PLAYING
            ):
                await self._deactivate()

    def notify_playing(self, playable_or_track: PlayableTrack | Track) -> None:
        self.attach()
        if self._control is None or self._closed:
            return
        if playable_or_track is not self._track:
            self._track = playable_or_track
            self._generation += 1
            self._failures = 0
            self._artwork = ""
            if self._artwork_task is not None:
                self._artwork_task.cancel()
            track = self._track_info()
            source = (
                playable_or_track.path
                if isinstance(playable_or_track, PlayableTrack)
                else track.source_path
            )
            artwork = track.img_url or ""
            if artwork or source:
                self._artwork_task = self._player._page_ref.run_task(
                    self._load_artwork, self._generation, artwork, source or "",
                )
        self._player._page_ref.run_task(self._sync)

    def _track_info(self) -> Track:
        return self._track.track if isinstance(self._track, PlayableTrack) else self._track

    async def _load_artwork(self, generation: int, artwork: str, source: str) -> None:
        try:
            prepared = await asyncio.to_thread(_prepare_artwork, artwork, source, sys.platform == "darwin")
        except (OSError, ValueError):
            return
        if self._closed or generation != self._generation or not prepared:
            return
        self._artwork = prepared
        self._player._page_ref.run_task(self._sync)

    async def _deactivate(self) -> None:
        self._active = False
        self._metadata = None
        self._modes = None
        try:
            await self._control.deactivate()
        except Exception as exc:
            self._player._log(f"[MediaSession] Falló desactivar: {type(exc).__name__}")

    async def _sync(self) -> None:
        async with self._lock:
            if self._just_attached and self._android:
                self._just_attached = False
                await asyncio.sleep(0.12)
            for attempt in range(2):
                if self._closed or self._failures >= 2:
                    return
                p = self._player
                audio_state = normalize_playback_state(p._audio_state)
                status = {
                    PlaybackState.PLAYING: "playing",
                    PlaybackState.PAUSED: "paused",
                }.get(audio_state, "stopped")
                if status != "playing" and self._transition_task is not None:
                    if self._active:
                        try:
                            await self._control.set_playback_state(
                                status="paused" if getattr(p, "_resolve_paused", False) else "buffering",
                                position_ms=int(p._position_ms or 0),
                            )
                        except Exception as exc:
                            p._log(f"[MediaSession] Falló publicar la transición: {type(exc).__name__}")
                    return
                if status == "stopped":
                    if self._active:
                        await self._deactivate()
                    return
                if self._track is None:
                    return
                if not self._active and self._android and not getattr(p._page_ref, "app_visible", True):
                    return
                try:
                    if not self._active:
                        if not await self._control.activate():
                            raise RuntimeError("No se activó la sesión")
                        self._active = True
                    if self._closed:
                        return
                    generation = self._generation
                    track = self._track_info()
                    duration = p._duration_ms or track.duration_ms or 0
                    metadata = (generation, duration, self._artwork)
                    if metadata != self._metadata:
                        if not await self._control.set_metadata(
                            title=track.name or "",
                            artist=track.artist or "",
                            album=track.album or "",
                            artwork_url=self._artwork,
                            duration_ms=int(duration),
                        ):
                            raise RuntimeError("No se publicaron los metadatos")
                        self._metadata = metadata
                    set_modes = getattr(self._control, "set_modes", None)
                    if callable(set_modes):
                        cur_modes = (
                            bool(getattr(p.queue, "shuffle", False)),
                            getattr(p.queue, "repeat", None),
                        )
                        if cur_modes != self._modes:
                            try:
                                result = set_modes(
                                    shuffle=cur_modes[0],
                                    repeat=cur_modes[1],
                                )
                                if asyncio.iscoroutine(result):
                                    await result
                                self._modes = cur_modes
                            except Exception as exc:
                                p._log(f"[MediaSession] Falló publicar modos: {type(exc).__name__}")
                    if (
                        not self._closed
                        and generation == self._generation
                        and normalize_playback_state(p._audio_state) is audio_state
                    ):
                        if not await self._control.set_playback_state(
                            status=status, position_ms=int(p._position_ms or 0),
                        ):
                            raise RuntimeError("No se publicó el estado")
                    self._failures = 0
                    return
                except Exception as exc:
                    self._failures += 1
                    msg = str(exc).strip()[:100]
                    detail = f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__
                    self._player._log(f"[MediaSession] Falló sincronizar: {detail}")
                    await self._deactivate()
                    if attempt == 0 and self._android and not self._closed:
                        await asyncio.sleep(0.15)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.end_transition()
        if self._artwork_task is not None:
            self._artwork_task.cancel()
        try:
            await asyncio.wait_for(self._close_control(), timeout=5.0)
        except TimeoutError:
            self._player._log("[MediaSession] Tiempo de cierre agotado")

    async def _close_control(self) -> None:
        async with self._lock:
            if self._control is None:
                return
            try:
                if self._active:
                    await self._deactivate()
            finally:
                control, self._control = self._control, None
                if self._android:
                    page = self._player._page_ref
                    if control in page.overlay:
                        page.overlay.remove(control)
                        try:
                            page.update()
                        except Exception as exc:
                            self._player._log(
                                f"[MediaSession] No se pudo desmontar: {type(exc).__name__}"
                            )

    def _on_action(self, event) -> None:
        action = getattr(event, "action", None)
        if action is not None:
            self._dispatch_action(
                action,
                getattr(event, "position_ms", None),
                getattr(event, "value", None),
            )
            return
        data = getattr(event, "data", None)
        if isinstance(data, dict):
            self._dispatch_action(data.get("action"), data.get("position_ms"), data.get("value"))

    def _dispatch_action(self, action: str, position_ms: int | None = None, value=None) -> None:
        if self._closed or not self._active:
            return
        p = self._player
        playing = p.wants_playback
        if action == "play_pause" or (action == "play" and not playing) or (action == "pause" and playing):
            p._on_play_pause_click()
        elif action == "stop":
            p._stop_playback()
        elif action == "seek_to":
            try:
                position = int(position_ms)
            except (ValueError, TypeError, OverflowError):
                return
            p.seek_to(position)
        elif action == "skip_to_next":
            p._on_next_click()
        elif action == "skip_to_previous":
            p._on_prev_click()
        elif action == "set_shuffle" and value is not None:
            p._mpris._set_shuffle(bool(value))
        elif action == "set_repeat" and value is not None:
            p._mpris._set_loop(str(value))
        elif action == "toggle_shuffle":
            p._on_shuffle_click()
        elif action == "cycle_repeat":
            p._on_repeat_click()
