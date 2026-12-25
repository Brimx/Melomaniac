"""Control Flet Media3Audio — puente no-visual hacia AndroidX Media3 / ExoPlayer.

Unifica en un único servicio nativo Android (`MediaSessionService`):
- Reproducción local y streaming HTTP con `ExoPlayer`.
- Notificación multimedia, pantalla de bloqueo y botones Bluetooth (evita
  duplicar `MediaSession` con `flet_media_session`).
- Ecualizador nativo (`android.media.audiofx.Equalizer`), velocidad/pitch y
  selector de dispositivo de salida (`AudioDeviceInfo`).
- Captura PCM real vía `TeeAudioProcessor` con análisis de 16 bandas Goertzel
  en Kotlin enviado a ≤10 fps por el evento `on_pcm_bands`.
"""

from dataclasses import dataclass
from typing import Optional

import flet as ft

_METHOD_TIMEOUT = 5.0


@dataclass
class Media3StateEvent(ft.Event["Media3Audio"]):
    state: Optional[str] = None


@dataclass
class Media3DurationEvent(ft.Event["Media3Audio"]):
    duration_ms: int = 0


@dataclass
class Media3PcmEvent(ft.Event["Media3Audio"]):
    bands: Optional[list[float]] = None


@dataclass
class Media3ActionEvent(ft.Event["Media3Audio"]):
    action: Optional[str] = None
    position_ms: Optional[int] = None


@dataclass
class Media3ErrorEvent(ft.Event["Media3Audio"]):
    code: Optional[str] = None
    message: Optional[str] = None


@dataclass
class Media3PositionEvent(ft.Event["Media3Audio"]):
    position_ms: int = 0
    duration_ms: int = 0


@dataclass
class Media3VolumeEvent(ft.Event["Media3Audio"]):
    volume: float = 1.0


@dataclass
class Media3NetworkEvent(ft.Event["Media3Audio"]):
    transport: Optional[str] = None
    metered: bool = False
    connected: bool = True


@dataclass
class Media3BrightnessEvent(ft.Event["Media3Audio"]):
    brightness: Optional[str] = None


@ft.control("Media3Audio")
class Media3Audio(ft.LayoutControl):
    """Control invisible que opera ExoPlayer / Media3 en Android."""

    on_state_change: Optional[ft.EventHandler[Media3StateEvent]] = None
    on_duration_change: Optional[ft.EventHandler[Media3DurationEvent]] = None
    on_position_change: Optional[ft.EventHandler[Media3PositionEvent]] = None
    on_volume_change: Optional[ft.EventHandler[Media3VolumeEvent]] = None
    on_network_change: Optional[ft.EventHandler[Media3NetworkEvent]] = None
    on_brightness_change: Optional[ft.EventHandler[Media3BrightnessEvent]] = None
    on_seek_complete: Optional[ft.ControlEventHandler["Media3Audio"]] = None
    on_pcm_bands: Optional[ft.EventHandler[Media3PcmEvent]] = None
    on_media_action: Optional[ft.EventHandler[Media3ActionEvent]] = None
    on_player_error: Optional[ft.EventHandler[Media3ErrorEvent]] = None

    async def play(
        self,
        src: str,
        *,
        position_ms: int = 0,
        title: str = "",
        artist: str = "",
        album: str = "",
        artwork_url: str = "",
    ) -> bool:
        res = await self._invoke_method(
            "play",
            {
                "src": str(src or ""),
                "position_ms": max(0, int(position_ms or 0)),
                "title": str(title or ""),
                "artist": str(artist or ""),
                "album": str(album or ""),
                "artwork_url": str(artwork_url or ""),
            },
            timeout=_METHOD_TIMEOUT,
        )
        return bool(res)

    async def pause(self) -> bool:
        return bool(await self._invoke_method("pause", {}, timeout=_METHOD_TIMEOUT))

    async def stop(self) -> bool:
        return bool(await self._invoke_method("stop", {}, timeout=_METHOD_TIMEOUT))

    async def resume(self) -> bool:
        return bool(await self._invoke_method("resume", {}, timeout=_METHOD_TIMEOUT))

    async def seek(self, position_ms: int) -> bool:
        return bool(
            await self._invoke_method(
                "seek",
                {"position_ms": max(0, int(position_ms or 0))},
                timeout=_METHOD_TIMEOUT,
            )
        )

    async def set_volume(self, volume: float) -> bool:
        return bool(
            await self._invoke_method(
                "set_volume",
                {"volume": max(0.0, min(1.0, float(volume)))},
                timeout=_METHOD_TIMEOUT,
            )
        )

    async def get_volume(self) -> float:
        res = await self._invoke_method("get_volume", {}, timeout=_METHOD_TIMEOUT)
        try:
            return max(0.0, min(1.0, float(res)))
        except (TypeError, ValueError):
            return 1.0

    async def set_speed(self, speed: float, *, pitch_correction: bool = True) -> bool:
        return bool(
            await self._invoke_method(
                "set_speed",
                {
                    "speed": max(0.5, min(2.0, float(speed))),
                    "pitch_correction": bool(pitch_correction),
                },
                timeout=_METHOD_TIMEOUT,
            )
        )

    async def set_eq(self, *, enabled: bool, bands_db: list[float]) -> bool:
        return bool(
            await self._invoke_method(
                "set_eq",
                {
                    "enabled": bool(enabled),
                    "bands_db": [float(v) for v in bands_db],
                },
                timeout=_METHOD_TIMEOUT,
            )
        )

    async def set_audio_device(self, device_id: str) -> bool:
        return bool(
            await self._invoke_method(
                "set_audio_device",
                {"device_id": str(device_id or "auto")},
                timeout=_METHOD_TIMEOUT,
            )
        )

    async def list_audio_devices(self) -> list[dict]:
        res = await self._invoke_method("list_audio_devices", {}, timeout=_METHOD_TIMEOUT)
        return list(res) if isinstance(res, list) else []

    async def get_position(self) -> int:
        res = await self._invoke_method("get_position", {}, timeout=_METHOD_TIMEOUT)
        try:
            return max(0, int(res or 0))
        except (TypeError, ValueError):
            return 0

    async def get_duration(self) -> int:
        res = await self._invoke_method("get_duration", {}, timeout=_METHOD_TIMEOUT)
        try:
            return max(0, int(res or 0))
        except (TypeError, ValueError):
            return 0

    async def set_pcm_enabled(self, enabled: bool) -> bool:
        return bool(
            await self._invoke_method(
                "set_pcm_enabled",
                {"enabled": bool(enabled)},
                timeout=_METHOD_TIMEOUT,
            )
        )

    async def get_diagnostics(self) -> dict:
        res = await self._invoke_method("get_diagnostics", {}, timeout=_METHOD_TIMEOUT)
        return dict(res) if isinstance(res, dict) else {}

    async def release(self) -> bool:
        return bool(await self._invoke_method("release", {}, timeout=_METHOD_TIMEOUT))
