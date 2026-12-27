package com.brimx.media3

import android.content.Context
import android.os.Build
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.Settings

/**
 * Háptica directa por el vibrador: no depende de que el fabricante implemente las
 * constantes de `View.performHapticFeedback` (HapticFeedback de Flutter). Android
 * puede seguir aplicando el ajuste de vibración táctil del sistema.
 */
object NativeHaptics {
    fun vibrate(context: Context, kind: String): Boolean {
        return try {
            val vibrator = vibratorOf(context)
            if (vibrator == null || !vibrator.hasVibrator()) {
                false
            } else {
                play(vibrator, kind)
                true
            }
        } catch (_: Throwable) {
            false
        }
    }

    private fun vibratorOf(context: Context): Vibrator? {
        return if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            (context.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager)
                ?.defaultVibrator
        } else {
            @Suppress("DEPRECATION")
            (context.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator)
        }
    }

    /** Datos para «Copiar diagnóstico»: por qué un teléfono no vibra. */
    fun diagnostics(context: Context): Map<String, Any?> {
        return try {
            val vibrator = vibratorOf(context)
            mapOf(
                "present" to (vibrator?.hasVibrator() == true),
                "amplitude_control" to (vibrator != null && fineMotor(vibrator)),
                // 0: el usuario apagó la vibración táctil del sistema.
                "system_touch" to Settings.System.getInt(
                    context.contentResolver, Settings.System.HAPTIC_FEEDBACK_ENABLED, -1
                ),
            )
        } catch (_: Throwable) {
            emptyMap()
        }
    }

    private fun fineMotor(vibrator: Vibrator): Boolean =
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && vibrator.hasAmplitudeControl()

    private fun play(vibrator: Vibrator, kind: String) {
        val fine = fineMotor(vibrator)
        // Un motor sencillo (gama baja) tarda ~30 ms en arrancar: un pulso corto,
        // o el efecto predefinido, no se llega a notar.
        val millis: Long = when (kind) {
            "selection" -> if (fine) 15L else 35L
            "medium" -> if (fine) 25L else 55L
            "heavy" -> if (fine) 35L else 80L
            else -> if (fine) 20L else 45L
        }
        if (fine && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val effect = when (kind) {
                "medium" -> VibrationEffect.EFFECT_CLICK
                "heavy" -> VibrationEffect.EFFECT_HEAVY_CLICK
                else -> VibrationEffect.EFFECT_TICK
            }
            // Desde API 30 se puede preguntar; sin soporte confirmado, pulso corto.
            val supported = Build.VERSION.SDK_INT < Build.VERSION_CODES.R ||
                vibrator.areEffectsSupported(effect).firstOrNull() ==
                Vibrator.VIBRATION_EFFECT_SUPPORT_YES
            if (supported) {
                vibrator.vibrate(VibrationEffect.createPredefined(effect))
                return
            }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            vibrator.vibrate(
                VibrationEffect.createOneShot(millis, VibrationEffect.DEFAULT_AMPLITUDE)
            )
        } else {
            @Suppress("DEPRECATION")
            vibrator.vibrate(millis)
        }
    }
}
