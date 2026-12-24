package com.brimx.media3

import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import androidx.media3.common.C
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import java.nio.ByteBuffer
import java.nio.ByteOrder
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.ln1p
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow
import kotlin.math.sqrt

/**
 * Captura PCM 16-bit en vivo desde ExoPlayer (`TeeAudioProcessor`) y emite
 * 16 bandas logarítmicas Goertzel (65..3700 Hz) a <=10 fps hacia Flutter.
 */
@UnstableApi
class PcmSpectrumSink(
    private val onBands: (List<Double>) -> Unit,
) : TeeAudioProcessor.AudioBufferSink {

    companion object {
        private const val BANDS = 16
        private const val WIN_SIZE = 192
        private const val MIN_HZ = 65.0
        private const val MAX_HZ = 3700.0
        private const val MIN_EMIT_INTERVAL_MS = 100L // <=10 fps
    }

    @Volatile
    var enabled: Boolean = false

    private val mainHandler = Handler(Looper.getMainLooper())
    private var sampleRate = 44100
    private var channelCount = 2
    private var encoding = C.ENCODING_PCM_16BIT
    private var lastEmitMs = 0L
    private var peakEnv = 0.25

    private val windowBuf = DoubleArray(WIN_SIZE)
    private val hann = DoubleArray(WIN_SIZE) { i ->
        0.5 * (1.0 - cos(2.0 * PI * i / (WIN_SIZE - 1)))
    }
    private var coeffs = buildCoeffs(44100)

    private fun buildCoeffs(sr: Int): DoubleArray {
        val ratio = MAX_HZ / MIN_HZ
        val safeSr = max(8000, sr).toDouble()
        return DoubleArray(BANDS) { i ->
            val frac = i.toDouble() / max(1, BANDS - 1)
            val freq = MIN_HZ * ratio.pow(frac)
            val omega = 2.0 * PI * freq / safeSr
            2.0 * cos(omega)
        }
    }

    override fun flush(sampleRateHz: Int, channelCount: Int, encoding: Int) {
        try {
            this.sampleRate = max(8000, sampleRateHz)
            this.channelCount = max(1, channelCount)
            this.encoding = encoding
            this.coeffs = buildCoeffs(this.sampleRate)
            this.peakEnv = 0.25
        } catch (_: Throwable) {
        }
    }

    override fun handleBuffer(buffer: ByteBuffer) {
        if (!enabled || encoding != C.ENCODING_PCM_16BIT) return
        try {
            val now = SystemClock.elapsedRealtime()
            if (now - lastEmitMs < MIN_EMIT_INTERVAL_MS) return

            val dup = buffer.slice().order(ByteOrder.LITTLE_ENDIAN)
            val ch = channelCount
            val bytesPerFrame = 2 * ch
            if (bytesPerFrame <= 0) return
            val totalFrames = dup.remaining() / bytesPerFrame
            if (totalFrames < WIN_SIZE) return

            // Submuestrea uniformemente si el bloque es grande para mantener O(WIN_SIZE)
            val stride = max(1, totalFrames / WIN_SIZE)
            val invScale = 1.0 / (32768.0 * ch)
            for (k in 0 until WIN_SIZE) {
                val frameIdx = min(totalFrames - 1, k * stride)
                val byteOff = frameIdx * bytesPerFrame
                var sum = 0.0
                for (c in 0 until ch) {
                    sum += dup.getShort(byteOff + c * 2).toDouble()
                }
                windowBuf[k] = sum * invScale * hann[k]
            }

            val raw = DoubleArray(BANDS)
            var framePeak = 0.0
            for (b in 0 until BANDS) {
                val coeff = coeffs[b]
                var s1 = 0.0
                var s2 = 0.0
                for (k in 0 until WIN_SIZE) {
                    val s0 = windowBuf[k] + coeff * s1 - s2
                    s2 = s1
                    s1 = s0
                }
                val power = s1 * s1 + s2 * s2 - coeff * s1 * s2
                val mag = if (power > 0.0) sqrt(power) else 0.0
                val v = ln1p(mag * 4.5)
                raw[b] = v
                if (v > framePeak) framePeak = v
            }

            peakEnv = max(max(framePeak, peakEnv * 0.96), 0.12)
            val norm = peakEnv
            val out = ArrayList<Double>(BANDS)
            for (b in 0 until BANDS) {
                val level = max(0.05, min(1.0, raw[b] / norm))
                out.add(level)
            }
            lastEmitMs = now
            mainHandler.post { onBands(out) }
        } catch (_: Throwable) {
        }
    }
}
