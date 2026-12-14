"""Pruebas unitarias para el giro continuo de VinylDisc (ui/player/bar_layout.py)."""

from __future__ import annotations

import math
import time
import unittest
from unittest.mock import patch

from ui.player.bar_layout import VinylDisc
from ui.theme.tokens import MOTION_DISC_SPAN_MS, MOTION_DISC_SPIN_TURNS, MOTION_DISC_STOP_MS

# Ángulo total de una animación de giro (varias vueltas por animación).
_TURN_SPAN = math.tau * MOTION_DISC_SPIN_TURNS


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
            self.assertEqual(disc._rotator.animate_rotation.duration, MOTION_DISC_SPAN_MS)
            self.assertAlmostEqual(disc._angle, paused_angle + _TURN_SPAN)

    def test_ignores_early_stale_on_animation_end(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
        ):
            disc.set_spinning(True)
            angle_after_start = disc._angle
            self.assertTrue(disc._spinning)
            self.assertAlmostEqual(angle_after_start, _TURN_SPAN)

            # Un callback inmediato (de una animación anterior) no debe volver a avanzar el ángulo.
            disc._on_spin_end()
            self.assertAlmostEqual(disc._angle, angle_after_start)

            # Cuando sí transcurrió el span de giro, _on_spin_end encadena el siguiente.
            disc._spin_started_at = time.monotonic() - (MOTION_DISC_SPAN_MS / 1000.0)
            disc._on_spin_end()
            self.assertAlmostEqual(disc._angle, angle_after_start + _TURN_SPAN)

    def test_recovers_from_stale_spin_and_refresh_spin(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
            patch("ui.player.bar_layout.time.monotonic", return_value=10_000.0),
        ):
            disc.set_spinning(True)
            first_angle = disc._angle
            # Simula que Flutter perdió on_animation_end y el giro venció.
            disc._spin_started_at = 10_000.0 - ((MOTION_DISC_SPAN_MS + 3000) / 1000.0)
            disc.set_spinning(True)
            self.assertAlmostEqual(disc._angle, first_angle + _TURN_SPAN)

            # refresh_spin en curso mantiene cadencia 1x desde el ángulo visual real
            # (no suma otra tanda completa sobre un target futuro, que aceleraba 2x/3x).
            start_before = disc._spin_start_angle
            with patch("ui.player.bar_layout.time.monotonic", return_value=10_005.0):
                disc.refresh_spin()
            expected_base = start_before + (5000.0 / MOTION_DISC_SPAN_MS) * _TURN_SPAN
            self.assertAlmostEqual(disc._spin_start_angle, expected_base)
            self.assertAlmostEqual(disc._angle, expected_base + _TURN_SPAN)

    def test_repeated_refresh_spin_never_accelerates_beyond_one_turn_span(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        now = [1000.0]
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
            patch("ui.player.bar_layout.time.monotonic", side_effect=lambda: now[0]),
        ):
            disc.set_spinning(True)
            for _ in range(5):
                now[0] += 2.0
                disc.refresh_spin()
                # Cada tanda cubre exactamente _TURN_SPAN en MOTION_DISC_SPAN_MS (velocidad 1x).
                self.assertAlmostEqual(disc._angle - disc._spin_start_angle, _TURN_SPAN)

    def test_compact_lyrics_hide_and_return_resumes_disc_at_constant_rate(self) -> None:
        disc = VinylDisc(size=64, compact=True)
        now = [2000.0]
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True),
            patch("ui.player.bar_layout.time.monotonic", side_effect=lambda: now[0]),
        ):
            disc.set_spinning(True)
            now[0] += 4.0
            # Abrir Letra en móvil pausa el disco en su ángulo visual real.
            disc.set_spinning(False)
            paused_angle = disc._angle
            self.assertFalse(disc._spinning)
            self.assertAlmostEqual(paused_angle, (4000.0 / MOTION_DISC_SPAN_MS) * _TURN_SPAN)

            # Volver al disco tras leer Letra relanza exactamente a 1x desde paused_angle.
            now[0] += 15.0
            disc.set_spinning(True)
            self.assertTrue(disc._spinning)
            self.assertAlmostEqual(disc._spin_start_angle, paused_angle)
            self.assertAlmostEqual(disc._angle - disc._spin_start_angle, _TURN_SPAN)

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
            self.assertAlmostEqual(disc._angle, _TURN_SPAN)

    def test_ensure_spinning_is_idempotent_and_recovers_after_drop(self) -> None:
        disc = VinylDisc(size=120)
        now = [100.0]
        with (
            patch("ui.player.bar_layout.is_mounted", return_value=True),
            patch("ui.player.bar_layout.safe_update", return_value=True) as mock_update,
            patch("ui.player.bar_layout.time.monotonic", side_effect=lambda: now[0]),
        ):
            disc.ensure_spinning(True)
            self.assertTrue(disc._spinning)
            first_calls = mock_update.call_count
            # Llamada repetida mientras gira normalmente es no-op (no acelera ni redibuja)
            now[0] += 5.0
            disc.ensure_spinning(True)
            self.assertEqual(mock_update.call_count, first_calls)
            # Si algo detuvo el giro silenciosamente, el vigilante lo reanuda
            disc._spinning = False
            disc.ensure_spinning(True)
            self.assertTrue(disc._spinning)
            self.assertGreater(mock_update.call_count, first_calls)
            # Pausar detiene y repetir False es no-op
            disc.ensure_spinning(False)
            self.assertFalse(disc._spinning)
            paused_calls = mock_update.call_count
            disc.ensure_spinning(False)
            self.assertEqual(mock_update.call_count, paused_calls)


if __name__ == "__main__":
    unittest.main()
