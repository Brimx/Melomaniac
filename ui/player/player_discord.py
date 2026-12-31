"""ui/player/player_discord.py — Rich Presence de Discord compuesto por PlayerBar."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from core import config
from core.platform import is_android, is_mobile_preview
from core.playback import PlaybackState, normalize_playback_state
from services import settings_store
from services.discord_presence import DiscordPresence, build_activity

_TRANSITION_TIMEOUT_S = 20.0
_RESYNC_MS = 2000


def is_available(page: Any) -> bool:
    """Solo escritorio nativo y con ID de aplicación configurado."""
    return bool(
        config.DISCORD_APP_ID
        and getattr(page, "web", False) is not True
        and not is_android(page)
        and not is_mobile_preview()
    )


def _same_activity(old: dict | None, new: dict | None) -> bool:
    """Igual salvo el desfase normal (<2 s) de los timestamps; un seek lo supera."""
    if old is None or new is None:
        return old is new
    a, b = old.get("timestamps"), new.get("timestamps")
    if (a is None) != (b is None):
        return False
    if a and any(abs(a[key] - b[key]) >= _RESYNC_MS for key in ("start", "end")):
        return False
    return {**old, "timestamps": None} == {**new, "timestamps": None}


class DiscordPresenceController:
    def __init__(
        self,
        player,
        *,
        factory: Callable[[str], DiscordPresence] = DiscordPresence,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._player = player
        self._factory = factory
        self._now = now
        self._service: DiscordPresence | None = None
        self._last: dict | None = None
        self._enabled = settings_store.get_discord_presence()
        self._transition = False
        self._transition_task = None
        self._closed = False

    def _active(self) -> bool:
        return self._enabled and not self._closed and is_available(self._player._page_ref)

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        if self._enabled:
            self.notify()
        else:
            self.end_transition()
            self._publish(None)

    def begin_transition(self) -> None:
        """Mientras carga la siguiente pista se conserva lo publicado (sin parpadeo)."""
        if not self._active() or self._transition:
            return
        self._transition = True
        self._transition_task = self._player._page_ref.run_task(self._expire_transition)

    def end_transition(self) -> None:
        self._transition = False
        task, self._transition_task = self._transition_task, None
        if task is not None:
            task.cancel()

    async def _expire_transition(self) -> None:
        await asyncio.sleep(_TRANSITION_TIMEOUT_S)
        self._transition_task = None
        self._transition = False
        self.notify()

    def notify(self) -> None:
        if not self._active():
            return
        p = self._player
        current = p.queue.current
        playing = normalize_playback_state(p._audio_state) == PlaybackState.PLAYING
        if current is None:
            self.end_transition()
            self._publish(None)
        elif playing:
            self.end_transition()
            track = getattr(current, "track", current)
            self._publish(build_activity(
                track,
                position_ms=p._position_ms,
                duration_ms=p._duration_ms or track.duration_ms,
                now=self._now(),
            ))
        elif not self._transition:
            self._publish(None)

    def _publish(self, activity: dict | None) -> None:
        if _same_activity(self._last, activity):
            return
        self._last = activity
        if self._service is None:
            self._service = self._factory(config.DISCORD_APP_ID)
        self._service.set_activity(activity)

    def close(self) -> None:
        self.end_transition()
        self._closed = True
        if self._service is not None:
            self._service.close()
