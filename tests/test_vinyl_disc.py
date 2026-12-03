"""Pruebas unitarias para el giro continuo de VinylDisc (ui/player/bar_layout.py)."""

from __future__ import annotations

import math
import time
import unittest
from unittest.mock import patch

from ui.player.bar_layout import VinylDisc
from ui.theme.tokens import MOTION_DISC_SPIN_MS, MOTION_DISC_STOP_MS


class TestVinylDiscSpin(unittest.TestCase):
    def test_pause_keeps_animated_rotation_mounted_and_resume_advances(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
        ):
            disc.set_spinning(True)
            disc.set_spinning(False)
            # Nunca debe ser None: en Flet/Flutter eso desmonta AnimatedRotation
            # y al reanudar el widget nuevo nace en el ángulo destino sin animar.
            self.assertIsNotNone(disc._rotator.animate_rotation)
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_DISC_STOP_MS)
            paused_angle = disc._angle

            disc.set_spinning(True)
            self.assertTrue(disc._spinning)
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_DISC_SPIN_MS)
            self.assertAlmostEqual(disc._angle, paused_angle + math.tau)

    def test_ignores_early_stale_on_animation_end(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
        ):
            disc.set_spinning(True)
            angle_after_start = disc._angle
            self.assertTrue(disc._spinning)
            self.assertAlmostEqual(angle_after_start, math.tau)

            # Un callback inmediato (de una animación anterior) no debe volver a avanzar el ángulo.
            disc._on_spin_end()
            self.assertAlmostEqual(disc._angle, angle_after_start)

            # Cuando sí transcurrió la vuelta, _on_spin_end encadena la siguiente.
            disc._spin_started_at = time.monotonic() - (MOTION_DISC_SPIN_MS / 1000.0)
            disc._on_spin_end()
            self.assertAlmostEqual(disc._angle, angle_after_start + math.tau)

    def test_recovers_from_stale_spin_and_refresh_spin(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
        ):
            disc.set_spinning(True)
            first_angle = disc._angle
            # Simula que Flutter perdió on_animation_end y el giro venció.
            disc._spin_started_at = time.monotonic() - ((MOTION_DISC_SPIN_MS + 3000) / 1000.0)
            disc.set_spinning(True)
            self.assertAlmostEqual(disc._angle, first_angle + math.tau)

            # refresh_spin fuerza una nueva vuelta aunque _spinning sea True.
            prev_angle = disc._angle
            disc.refresh_spin()
            self.assertAlmostEqual(disc._angle, prev_angle + math.tau)

    def test_failed_update_leaves_should_spin_and_recovers_on_did_mount(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=False),
            patch("ui.player.bar_layout.safe_update", return_value=False),
        ):
            disc.set_spinning(True)
            self.assertTrue(disc._should_spin)
            self.assertFalse(disc._spinning)

        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
        ):
            disc.did_mount()
            self.assertTrue(disc._spinning)
            self.assertAlmostEqual(disc._angle, math.tau)


if __name__ == "__main__":
    unittest.main()
