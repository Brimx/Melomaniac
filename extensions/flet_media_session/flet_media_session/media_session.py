"""Control Flet MediaSession — puente no-visual hacia la sesión multimedia del sistema.

Envuelve el plugin Dart ``flutter_media_session``: publica metadatos y estado
de reproducción (notificación Android, pantalla de bloqueo, botones físicos)
y devuelve las acciones del sistema (play/pause/seek/next/previous) como
evento ``on_action`` con ``e.data`` = ``{"action": ..., "position_ms": ...}``.
El motor de audio sigue siendo el de la app; aquí solo se sincroniza estado.
"""

from dataclasses import dataclass
from typing import Any, Optional

import flet as ft

_METHOD_TIMEOUT = 4.0


@dataclass
class MediaSessionActionEvent(ft.Event["MediaSession"]):
    action: Optional[str] = None
    position_ms: Optional[int] = None
    value: Optional[Any] = None


@ft.control("MediaSession")
class MediaSession(ft.LayoutControl):
    """Control invisible que habla con la sesión multimedia del sistema."""

    on_action: Optional[ft.EventHandler[MediaSessionActionEvent]] = None

    async def jobs(self, command: str) -> bool:
        return bool(await self._invoke_method("jobs", {"command": command}, timeout=_METHOD_TIMEOUT))

    async def activate(self) -> bool:
        """Activa la sesión (en Android: foreground service + notificación)."""
        res = await self._invoke_method("activate", {}, timeout=_METHOD_TIMEOUT)
        return bool(res)

    async def deactivate(self) -> bool:
        """Desactiva la sesión y retira la notificación del sistema."""
        res = await self._invoke_method("deactivate", {}, timeout=_METHOD_TIMEOUT)
        return bool(res)

    async def set_metadata(
        self,
        *,
        title: str = "",
        artist: str = "",
        album: str = "",
        artwork_url: str = "",
        duration_ms: int = 0,
    ) -> bool:
        """Publica título/artista/álbum/portada/duración en los controles del sistema."""
        res = await self._invoke_method(
            "set_metadata",
            {
                "title": str(title or ""),
                "artist": str(artist or ""),
                "album": str(album or ""),
                "artwork_url": str(artwork_url or ""),
                "duration_ms": int(duration_ms or 0),
            },
            timeout=_METHOD_TIMEOUT,
        )
        return bool(res)

    async def set_modes(
        self,
        *,
        shuffle: bool = False,
        repeat=None,
    ) -> bool:
        """Publica modos aleatorio y repetir (off/all/one) en la notificación."""
        rep = getattr(repeat, "name", repeat)
        rep_str = str(rep or "off").strip().lower()
        if rep_str not in ("off", "all", "one"):
            rep_str = "off"
        res = await self._invoke_method(
            "set_modes",
            {
                "shuffle": bool(shuffle),
                "repeat": rep_str,
            },
            timeout=_METHOD_TIMEOUT,
        )
        return bool(res)

    async def set_playback_state(
        self,
        *,
        status: str = "stopped",
        position_ms: int = 0,
    ) -> bool:
        """Publica estado y posición de reproducción."""
        res = await self._invoke_method(
            "set_playback_state",
            {
                "status": status,
                "position_ms": int(position_ms or 0),
            },
            timeout=_METHOD_TIMEOUT,
        )
        return bool(res)
