"""Pruebas de MotionDriver: saludo, reintentos y giro de VinylDisc."""

from __future__ import annotations

import asyncio
import math
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import flet as ft

from ui.player.bar_layout import VinylDisc
from ui.player.motion_driver import DriftMotion, MotionDriver
from ui.theme.tokens import (
    MOTION_DISC_SPAN_MS,
    MOTION_DISC_SPIN_MS,
    MOTION_DISC_SPIN_TURNS,
    MOTION_DISC_STOP_MS,
    MOTION_KICK_MS,
)

_DRIVER = "ui.player.motion_driver"
_SPAN = math.tau * MOTION_DISC_SPIN_TURNS
_KICK = math.tau * MOTION_KICK_MS / MOTION_DISC_SPIN_MS


def _end(name: str = "rotation") -> SimpleNamespace:
    return SimpleNamespace(data=name)


@contextmanager
def _client(*, mounted: bool = True, page: object = None, now: list[float] | None = None):
    """Simula un cliente montado; ``now`` sustituye al reloj."""
    with (
        patch(f"{_DRIVER}.is_mounted", return_value=mounted),
        patch(f"{_DRIVER}.safe_update", return_value=mounted) as update,
        patch(f"{_DRIVER}.control_page", return_value=page),
    ):
        if now is None:
            yield update
        else:
            with patch(f"{_DRIVER}.time.monotonic", side_effect=lambda: now[0]):
                yield update


def _ack(disc: VinylDisc, now: list[float]) -> None:
    now[0] += MOTION_KICK_MS / 1000.0
    disc._rotator.on_animation_end(_end())


class TestVinylDiscSpin(unittest.TestCase):
    def test_start_sends_short_kick_and_ack_sends_long_span(self) -> None:
        disc, now = VinylDisc(size=64, compact=True), [100.0]
        with _client(now=now):
            disc.set_spinning(True)
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_KICK_MS)
            self.assertAlmostEqual(disc._angle, _KICK)
            _ack(disc, now)
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_DISC_SPAN_MS)
            self.assertAlmostEqual(disc._angle, _KICK + _SPAN)

    def test_early_and_foreign_end_events_are_ignored(self) -> None:
        disc, now = VinylDisc(size=64, compact=True), [100.0]
        with _client(now=now):
            disc.set_spinning(True)
            disc._rotator.on_animation_end(_end())  # demasiado pronto
            self.assertEqual(disc._driver.phase, "kick")
            now[0] += 1.0
            disc._rotator.on_animation_end(_end("opacity"))  # otra animación
            self.assertEqual(disc._driver.phase, "kick")
            disc._rotator.on_animation_end(_end())
            angle = disc._angle
            now[0] += 1.0
            disc._rotator.on_animation_end(_end())  # tardío del saludo
            self.assertAlmostEqual(disc._angle, angle)
            now[0] += MOTION_DISC_SPAN_MS / 1000.0
            disc._rotator.on_animation_end(_end())
            self.assertAlmostEqual(disc._angle, angle + _SPAN)

    def test_pause_freezes_at_visual_angle_and_resumes_from_there(self) -> None:
        disc, now = VinylDisc(size=64, compact=True), [2000.0]
        with _client(now=now):
            disc.set_spinning(True)
            _ack(disc, now)
            now[0] += 4.0
            disc.set_spinning(False)
            paused = _KICK + 4000.0 / MOTION_DISC_SPAN_MS * _SPAN
            self.assertAlmostEqual(disc._angle, paused)
            self.assertFalse(disc._spinning)
            self.assertIsNotNone(disc._rotator.animate_rotation)
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_DISC_STOP_MS)
            now[0] += 15.0
            disc.set_spinning(True)
            self.assertAlmostEqual(disc._angle, paused + _KICK)

    def test_unmounted_disc_waits_and_did_mount_restarts(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with _client(mounted=False):
            disc.set_spinning(True)
            self.assertTrue(disc._should_spin)
            self.assertFalse(disc._spinning)
        with _client():
            disc.did_mount()
            self.assertTrue(disc._spinning)
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_KICK_MS)

    def test_remount_during_span_restarts_handshake(self) -> None:
        disc, now = VinylDisc(size=64, compact=True), [100.0]
        with _client(now=now):
            disc.set_spinning(True)
            _ack(disc, now)
            now[0] += 3.0
            disc.did_mount()
            self.assertEqual(disc._driver.phase, "kick")

    def test_ensure_is_idempotent_and_recovers_lost_span(self) -> None:
        disc, now = VinylDisc(size=120), [100.0]
        with _client(now=now) as update:
            disc.ensure_spinning(True)
            _ack(disc, now)
            calls = update.call_count
            now[0] += 5.0
            disc.ensure_spinning(True)
            self.assertEqual(update.call_count, calls)
            now[0] += MOTION_DISC_SPAN_MS / 1000.0 + 5.0  # se perdió el fin del tramo
            disc.ensure_spinning(True)
            self.assertEqual(disc._driver.phase, "kick")
            disc.ensure_spinning(False)
            calls = update.call_count
            disc.ensure_spinning(False)
            self.assertEqual(update.call_count, calls)


class TestMotionDriverWatchdog(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tasks: list[asyncio.Task] = []
        for name, value in (
            ("MOTION_KICK_MS", 20),
            ("MOTION_KICK_MARGIN_MS", 10),
            ("MOTION_KICK_RETRY_MAX_MS", 40),
        ):
            patcher = patch(f"{_DRIVER}.{name}", value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = SimpleNamespace(run_task=self._run_task)

    def _run_task(self, fn, *args):
        task = asyncio.get_running_loop().create_task(fn(*args))
        self.tasks.append(task)
        return task

    async def test_without_ack_rekicks_with_new_target_until_acked(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with _client(page=self.page):
            disc.set_spinning(True)
            angles = [disc._angle]
            for _ in range(5):  # más de 3 reintentos: no hay límite
                await asyncio.sleep(0.05)
                angles.append(disc._angle)
            self.assertEqual(angles, sorted(set(angles)))
            self.assertEqual(len(self.tasks), 1)
            disc._driver._started -= 1.0  # acuse sin depender del reloj real
            disc._rotator.on_animation_end(_end())
            self.assertEqual(disc._driver.phase, "span")
            angle = disc._angle
            await asyncio.sleep(0.1)
            self.assertAlmostEqual(disc._angle, angle)
            self.assertTrue(all(task.done() for task in self.tasks))

    async def test_stop_cancels_watchdog_and_only_one_task_lives(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with _client(page=self.page):
            disc.set_spinning(True)
            disc.did_mount()
            disc.did_mount()
            disc.refresh_spin()
            await asyncio.sleep(0)
            self.assertEqual(sum(not task.done() for task in self.tasks), 1)
            disc.set_spinning(False)
            angle = disc._angle
            await asyncio.sleep(0.1)
            self.assertTrue(all(task.done() for task in self.tasks))
            self.assertAlmostEqual(disc._angle, angle)

    async def test_hidden_ancestor_waits_without_sending(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with _client(page=self.page):
            disc._rotator.visible = False
            disc.set_spinning(True)
            angle = disc._angle
            await asyncio.sleep(0.1)
            self.assertAlmostEqual(disc._angle, angle)
            disc._rotator.visible = True
            await asyncio.sleep(0.1)
            self.assertGreater(disc._angle, angle)
            disc.set_spinning(False)


class TestDriftMotion(unittest.TestCase):
    def test_drift_handshake_cycles_waypoints_and_freezes(self) -> None:
        box, now = ft.Container(), [50.0]
        points = ((0.0, 0.0, 1.0), (0.1, -0.05, 1.1), (-0.05, 0.02, 0.95))
        driver = MotionDriver(box, DriftMotion(box, waypoints=points, period_ms=10_000))
        with _client(now=now):
            driver.set(True)
            self.assertEqual(box.animate_offset.duration, MOTION_KICK_MS)
            now[0] += 0.3
            box.on_animation_end(_end("scale"))  # solo cuenta «offset»
            self.assertEqual(driver.phase, "kick")
            box.on_animation_end(_end("offset"))
            self.assertEqual(box.animate_offset.duration, 10_000)
            self.assertEqual(box.animate_offset.curve, ft.AnimationCurve.EASE_IN_OUT)
            self.assertAlmostEqual(box.offset.x, 0.1)
            now[0] += 10.0
            box.on_animation_end(_end("offset"))
            self.assertAlmostEqual(box.offset.x, -0.05)
            now[0] += 5.0
            driver.set(False)
            frozen = box.offset.x
            self.assertAlmostEqual(frozen, 0.025, places=3)  # mitad del tramo
            self.assertEqual(box.animate_offset.duration, MOTION_DISC_STOP_MS)
            driver.set(True)
            self.assertLess(abs(box.offset.x - frozen), 0.01)  # reanuda sin saltos


if __name__ == "__main__":
    unittest.main()
