"""ui/player/motion_driver.py — Animaciones implícitas encadenadas con acuse del cliente.

La animación implícita de Flet solo interpola si Flutter ya construyó el widget
con un valor anterior. En vez de esperar un tiempo fijo, ``MotionDriver`` envía un
empujón corto y solo encadena el tramo largo cuando ``on_animation_end`` confirma
que el cliente está animando; sin acuse, reintenta con un destino distinto.
"""

from __future__ import annotations

import asyncio
import math
import time
from typing import Any

import flet as ft

from ui.components.base import control_page, is_mounted, safe_update
from ui.theme.tokens import (
    MOTION_DISC_STOP_MS,
    MOTION_KICK_MARGIN_MS,
    MOTION_KICK_MS,
    MOTION_KICK_RETRY_MAX_MS,
)

# Nombres que Flet puede entregar en ``e.data``; los de otras animaciones se ignoran.
_ANIMATION_NAMES = frozenset(
    ("align", "container", "margin", "offset", "opacity", "position", "rotation", "scale", "size")
)
_STALE_GRACE_MS = 1500


class RotationMotion:
    """Giro lineal sin fin: ``turns`` vueltas por tramo a ``turn_ms`` por vuelta."""

    event = "rotation"

    def __init__(self, control: Any, *, turn_ms: int, turns: int) -> None:
        self.control = control
        self.turn_ms = turn_ms
        self.turns = turns
        self.pos = self.start = self.target = 0.0

    def _apply(self, angle: float, duration_ms: int) -> None:
        self.control.animate_rotation = ft.Animation(duration_ms, ft.AnimationCurve.LINEAR)
        self.control.rotate = ft.Rotate(angle, alignment=ft.Alignment.CENTER)

    def _advance(self, delta: float, duration_ms: int) -> int:
        self.start = self.pos
        self.target = self.pos + delta
        self._apply(self.target, duration_ms)
        return duration_ms

    def kick(self) -> int:
        return self._advance(math.tau * MOTION_KICK_MS / self.turn_ms, MOTION_KICK_MS)

    def span(self) -> int:
        return self._advance(math.tau * self.turns, self.turn_ms * self.turns)

    def settle(self, fraction: float) -> None:
        self.pos = self.start + (self.target - self.start) * fraction
        self.start = self.target = self.pos

    def hold(self) -> None:
        self._apply(self.pos, MOTION_DISC_STOP_MS)


class DriftMotion:
    """Deriva lenta por una lista fija de destinos ``(dx, dy, escala)``.

    ``dx``/``dy`` son fracciones de la vista; ``unit`` las convierte en la
    fracción del propio control que espera ``offset``.
    """

    event = "offset"

    def __init__(
        self,
        control: Any,
        *,
        waypoints: tuple[tuple[float, float, float], ...],
        period_ms: int,
    ) -> None:
        self.control = control
        self.waypoints = waypoints
        self.period_ms = period_ms
        self.unit = (1.0, 1.0)
        self.pos = self.start = self.target = waypoints[0]
        self.index = 1
        self._eased = False
        self._apply(self.pos, MOTION_DISC_STOP_MS, ft.AnimationCurve.LINEAR)

    def _apply(self, point: tuple[float, float, float], duration_ms: int, curve: ft.AnimationCurve) -> None:
        anim = ft.Animation(duration_ms, curve)
        self.control.animate_offset = anim
        self.control.animate_scale = anim
        self.control.offset = ft.Offset(point[0] * self.unit[0], point[1] * self.unit[1])
        self.control.scale = ft.Scale(point[2])

    @staticmethod
    def _lerp(a: tuple, b: tuple, f: float) -> tuple:
        return tuple(x + (y - x) * f for x, y in zip(a, b))

    def _advance(self, target: tuple, duration_ms: int, curve: ft.AnimationCurve) -> int:
        self.start = self.pos
        self.target = target
        self._eased = curve != ft.AnimationCurve.LINEAR
        self._apply(target, duration_ms, curve)
        return duration_ms

    def kick(self) -> int:
        nudge = self._lerp(self.pos, self.waypoints[self.index], MOTION_KICK_MS / self.period_ms)
        return self._advance(nudge, MOTION_KICK_MS, ft.AnimationCurve.LINEAR)

    def span(self) -> int:
        return self._advance(self.waypoints[self.index], self.period_ms, ft.AnimationCurve.EASE_IN_OUT)

    def settle(self, fraction: float) -> None:
        if self._eased:
            fraction = fraction * fraction * (3.0 - 2.0 * fraction)
        self.pos = self._lerp(self.start, self.target, fraction)
        if fraction >= 1.0 and self.target == self.waypoints[self.index]:
            self.index = (self.index + 1) % len(self.waypoints)
        self.start = self.target = self.pos
        self._eased = False

    def hold(self) -> None:
        self._apply(self.pos, MOTION_DISC_STOP_MS, ft.AnimationCurve.LINEAR)


class MotionDriver:
    """Mantiene en marcha un ``RotationMotion``/``DriftMotion`` mientras se pida."""

    def __init__(self, control: Any, motion: Any) -> None:
        self.control = control
        self.motion = motion
        self.wanted = False
        self.phase: str | None = None  # None (quieto) | "kick" | "span"
        self._gen = 0
        self._started = 0.0
        self._duration = 0
        self._task: Any = None
        control.on_animation_end = self.on_end

    @property
    def running(self) -> bool:
        return self.phase is not None

    def set(self, active: bool) -> None:
        """Idempotente: arranca (o recupera un giro perdido) o frena."""
        if not active:
            self.stop()
            return
        self.wanted = True
        if self.phase is None or self._is_stale():
            self.restart()

    def refresh(self) -> None:
        """Repite el saludo desde la posición actual, salvo que ya haya uno en curso."""
        if self.wanted and not (self.phase == "kick" and self._watching()):
            self.restart()

    def restart(self) -> None:
        if not self.wanted:
            return
        self._settle_now()
        self._invalidate()
        if not is_mounted(self.control):
            return
        sent = self._send_kick()
        run_task = getattr(control_page(self.control), "run_task", None)
        if callable(run_task):
            try:
                self._task = run_task(self._watch, self._gen)
                return
            except Exception:
                pass
        if not sent:
            self.phase = None

    def stop(self) -> None:
        self.wanted = False
        running = self.running
        self._settle_now()
        self._invalidate()
        if running:
            self.motion.hold()
            safe_update(self.control)

    def on_end(self, e: Any = None) -> None:
        name = getattr(e, "data", None)
        if isinstance(name, str) and name in _ANIMATION_NAMES and name != self.motion.event:
            return
        if not self.wanted or self.phase is None:
            return
        # Un fin muy anterior a lo previsto pertenece a una animación ya sustituida.
        if self._elapsed_ms() < self._duration * 0.5:
            return
        self.motion.settle(1.0)
        if self.phase == "kick":
            self._cancel_task()
        self._send("span", self.motion.span)

    def _send(self, phase: str, step: Any) -> bool:
        self._duration = step()
        self.phase = phase
        self._started = time.monotonic()
        sent = safe_update(self.control)
        if not sent and phase == "span":
            self.phase = None
        return sent

    def _send_kick(self) -> bool:
        return self._send("kick", self.motion.kick)

    async def _watch(self, gen: int) -> None:
        delay = MOTION_KICK_MS + MOTION_KICK_MARGIN_MS
        while True:
            await asyncio.sleep(delay / 1000)
            if gen != self._gen or not self.wanted or self.phase != "kick":
                return
            if not is_mounted(self.control):
                self.phase = None
                return
            # Bajo un ancestro oculto Flutter no construye el widget: esperar sin enviar.
            if not self._hidden():
                self.motion.settle(1.0)
                self._send_kick()
            delay = min(delay * 1.5, MOTION_KICK_RETRY_MAX_MS)

    def _hidden(self) -> bool:
        node = self.control
        while node is not None:
            if getattr(node, "visible", True) is False:
                return True
            node = getattr(node, "parent", None)
        return False

    def _elapsed_ms(self) -> float:
        return max(0.0, (time.monotonic() - self._started) * 1000.0)

    def _watching(self) -> bool:
        return self._task is not None and not self._task.done()

    def _is_stale(self) -> bool:
        if self.phase is None or (self.phase == "kick" and self._watching()):
            return False
        return self._elapsed_ms() > self._duration + _STALE_GRACE_MS

    def _settle_now(self) -> None:
        if self.phase is not None:
            self.motion.settle(min(1.0, self._elapsed_ms() / max(1, self._duration)))

    def _cancel_task(self) -> None:
        if self._watching():
            self._task.cancel()
        self._task = None

    def _invalidate(self) -> None:
        self._gen += 1
        self.phase = None
        self._cancel_task()
