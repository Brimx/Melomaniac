package com.brimx.media3

import android.app.ActivityManager
import android.app.ApplicationExitInfo
import android.app.Notification
import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.res.Configuration
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.audiofx.Equalizer
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.util.Base64
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.TrackSelectionParameters
import androidx.media3.common.util.UnstableApi
import androidx.media3.datasource.DefaultDataSource
import androidx.media3.datasource.DefaultHttpDataSource
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import androidx.media3.exoplayer.source.DefaultMediaSourceFactory
import androidx.media3.session.CommandButton
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.MediaController
import androidx.media3.session.MediaNotification
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionToken
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.ListenableFuture
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.PrintWriter
import java.io.StringWriter
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.atomic.AtomicBoolean
import kotlin.math.abs
import kotlin.math.roundToInt

/**
 * Motor compartido de AndroidX Media3/ExoPlayer + Equalizer + PCM Sink.
 * Expuesto tanto a `MelomaniacMediaService` (notificación/Bluetooth) como
 * a `Media3AudioPlugin` (puente Flutter).
 */
@UnstableApi
object Media3AudioEngine {
    private val mainHandler = Handler(Looper.getMainLooper())
    private var appContext: Context? = null
    private var player: ExoPlayer? = null
    private var equalizer: Equalizer? = null
    private var pcmSink: PcmSpectrumSink? = null
    private var eventEmitter: ((Map<String, Any?>) -> Unit)? = null

    private var eqEnabled: Boolean = false
    private var eqBandsDb: List<Double> = List(10) { 0.0 }
    private var equalizerSessionId: Int = C.AUDIO_SESSION_ID_UNSET
    private var lastReportedDurationMs: Long = 0L
    private var lastEmittedState: String? = null
    private var preparingNewItem: Boolean = false
    private var controllerFuture: ListenableFuture<MediaController>? = null
    private val crashHandlerInstalled = AtomicBoolean(false)
    private val recentErrors = ArrayDeque<String>(8)
    private const val CRASH_FILE_NAME = "last_android_crash.txt"
    private const val MAX_ERRORS = 8
    private const val MAX_TRACE_BYTES = 2 * 1024 * 1024
    private const val POSITION_PUSH_INTERVAL_MS = 1000L
    private var positionTickerActive: Boolean = false
    private val positionTicker = object : Runnable {
        override fun run() {
            val exo = player
            if (!positionTickerActive || exo == null || !exo.isPlaying) {
                positionTickerActive = false
                return
            }
            try {
                val pos = exo.currentPosition.coerceAtLeast(0L)
                val dur = exo.duration.coerceAtLeast(0L)
                emit(mapOf("type" to "position", "position_ms" to pos, "duration_ms" to dur))
            } catch (_: Throwable) {
            }
            mainHandler.postDelayed(this, POSITION_PUSH_INTERVAL_MS)
        }
    }

    private fun startPositionTicker() {
        if (positionTickerActive) return
        positionTickerActive = true
        mainHandler.removeCallbacks(positionTicker)
        mainHandler.postDelayed(positionTicker, POSITION_PUSH_INTERVAL_MS)
    }

    private fun stopPositionTicker() {
        positionTickerActive = false
        mainHandler.removeCallbacks(positionTicker)
    }

    fun getSystemVolume(context: Context?): Float {
        val ctx = context ?: appContext ?: return 1.0f
        return try {
            val am = ctx.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return 1.0f
            val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            if (max <= 0) return 1.0f
            val cur = am.getStreamVolume(AudioManager.STREAM_MUSIC)
            (cur.toFloat() / max.toFloat()).coerceIn(0f, 1f)
        } catch (_: Throwable) {
            1.0f
        }
    }

    fun emitSystemVolume(context: Context? = null) {
        val vol = getSystemVolume(context)
        emit(mapOf("type" to "volume", "volume" to vol.toDouble()))
    }

    fun getNetworkState(context: Context?): Map<String, Any> {
        val ctx = context ?: appContext ?: return mapOf("transport" to "unknown", "metered" to false, "connected" to true)
        return try {
            val cm = ctx.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
                ?: return mapOf("transport" to "unknown", "metered" to false, "connected" to true)
            val net = cm.activeNetwork
            val caps = if (net != null) cm.getNetworkCapabilities(net) else null
            if (caps == null || !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) {
                return mapOf("transport" to "none", "metered" to false, "connected" to false)
            }
            val transport = when {
                caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
                caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
                else -> "unknown"
            }
            val metered = !caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)
            mapOf("transport" to transport, "metered" to metered, "connected" to true)
        } catch (_: Throwable) {
            mapOf("transport" to "unknown", "metered" to false, "connected" to true)
        }
    }

    fun emitNetworkState(context: Context? = null) {
        val info = getNetworkState(context)
        emit(
            mapOf(
                "type" to "network",
                "transport" to info["transport"],
                "metered" to info["metered"],
                "connected" to info["connected"],
            )
        )
    }

    fun getSystemBrightness(context: Context? = null): String {
        val ctx = context ?: appContext ?: return "dark"
        return try {
            val mode = ctx.resources.configuration.uiMode and Configuration.UI_MODE_NIGHT_MASK
            if (mode == Configuration.UI_MODE_NIGHT_YES) "dark" else "light"
        } catch (_: Throwable) {
            "dark"
        }
    }

    fun emitSystemBrightness(context: Context? = null) {
        emit(mapOf("type" to "brightness", "brightness" to getSystemBrightness(context)))
    }

    private fun utcTimestamp(ms: Long = System.currentTimeMillis()): String {
        return try {
            val fmt = SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss'Z'", Locale.US)
            fmt.timeZone = TimeZone.getTimeZone("UTC")
            fmt.format(Date(ms))
        } catch (_: Throwable) {
            ms.toString()
        }
    }

    @Synchronized
    fun recordError(contextLabel: String, err: Throwable? = null, detail: String? = null) {
        val parts = mutableListOf("[${utcTimestamp()}] $contextLabel")
        if (!detail.isNullOrBlank()) {
            parts.add(detail.take(240))
        }
        if (err != null) {
            val msg = err.message?.take(200).orEmpty()
            val cause = err.cause?.let { "${it.javaClass.simpleName}: ${it.message?.take(120).orEmpty()}" }
            parts.add(
                buildString {
                    append(err.javaClass.simpleName)
                    if (msg.isNotEmpty()) append(": ").append(msg)
                    if (!cause.isNullOrBlank()) append(" | cause=").append(cause)
                }
            )
        }
        val entry = parts.joinToString(" — ")
        if (recentErrors.size >= MAX_ERRORS) {
            recentErrors.removeFirst()
        }
        recentErrors.addLast(entry)
    }

    fun installCrashHandler(context: Context) {
        if (!crashHandlerInstalled.compareAndSet(false, true)) return
        val appCtx = context.applicationContext
        val previous = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { thread, throwable ->
            try {
                val sw = StringWriter()
                throwable.printStackTrace(PrintWriter(sw))
                val trace = sw.toString().take(6000)
                val report = buildString {
                    appendLine("Timestamp: ${utcTimestamp()}")
                    appendLine("Device: ${Build.MANUFACTURER} ${Build.MODEL} (Android ${Build.VERSION.RELEASE}, API ${Build.VERSION.SDK_INT})")
                    appendLine("Thread: ${thread.name} (id=${thread.id})")
                    appendLine("Exception: ${throwable.javaClass.name}: ${throwable.message.orEmpty()}")
                    appendLine("Traceback:")
                    append(trace)
                }
                File(appCtx.filesDir, CRASH_FILE_NAME).writeText(report, Charsets.UTF_8)
            } catch (_: Throwable) {
            }
            previous?.uncaughtException(thread, throwable)
        }
    }

    private fun exitReasonName(reason: Int): String {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) return reason.toString()
        return when (reason) {
            ApplicationExitInfo.REASON_EXIT_SELF -> "EXIT_SELF"
            ApplicationExitInfo.REASON_SIGNALED -> "SIGNALED"
            ApplicationExitInfo.REASON_LOW_MEMORY -> "LOW_MEMORY"
            ApplicationExitInfo.REASON_CRASH -> "CRASH"
            ApplicationExitInfo.REASON_CRASH_NATIVE -> "CRASH_NATIVE"
            ApplicationExitInfo.REASON_ANR -> "ANR"
            ApplicationExitInfo.REASON_INITIALIZATION_FAILURE -> "INIT_FAILURE"
            ApplicationExitInfo.REASON_PERMISSION_CHANGE -> "PERMISSION_CHANGE"
            ApplicationExitInfo.REASON_EXCESSIVE_RESOURCE_USAGE -> "EXCESSIVE_RESOURCE"
            ApplicationExitInfo.REASON_USER_REQUESTED -> "USER_REQUESTED"
            ApplicationExitInfo.REASON_USER_STOPPED -> "USER_STOPPED"
            ApplicationExitInfo.REASON_DEPENDENCY_DIED -> "DEPENDENCY_DIED"
            ApplicationExitInfo.REASON_OTHER -> "OTHER"
            else -> "REASON_$reason"
        }
    }

    /** Tombstone (protobuf) de un cierre nativo; el sistema solo lo entrega desde Android 12. */
    private fun readNativeTrace(info: ApplicationExitInfo): String? {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return null
        return try {
            info.traceInputStream?.use { input ->
                val out = ByteArrayOutputStream()
                val chunk = ByteArray(16 * 1024)
                while (out.size() < MAX_TRACE_BYTES) {
                    val read = input.read(chunk)
                    if (read < 0) break
                    out.write(chunk, 0, read)
                }
                Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
            }
        } catch (_: Throwable) {
            null
        }
    }

    fun getDiagnostics(context: Context): Map<String, Any?> {
        val ctx = context.applicationContext
        val out = mutableMapOf<String, Any?>(
            "device" to "${Build.MANUFACTURER} ${Build.MODEL}".trim(),
            "android" to "${Build.VERSION.RELEASE} (API ${Build.VERSION.SDK_INT})",
            "abi" to (Build.SUPPORTED_ABIS.firstOrNull() ?: "unknown"),
            "haptics" to NativeHaptics.diagnostics(ctx),
        )
        try {
            val am = ctx.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
            if (am != null) {
                val mi = ActivityManager.MemoryInfo()
                am.getMemoryInfo(mi)
                out["mem_avail_mb"] = (mi.availMem / (1024L * 1024L)).toInt()
                out["mem_total_mb"] = (mi.totalMem / (1024L * 1024L)).toInt()
                out["low_memory"] = mi.lowMemory
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
                    val reasons = mutableListOf<String>()
                    val history = am.getHistoricalProcessExitReasons(ctx.packageName, 0, 6)
                    for (info in history) {
                        if (info.reason == ApplicationExitInfo.REASON_USER_REQUESTED ||
                            info.reason == ApplicationExitInfo.REASON_EXIT_SELF
                        ) {
                            continue
                        }
                        if (info.reason == ApplicationExitInfo.REASON_CRASH_NATIVE &&
                            out["native_trace_b64"] == null
                        ) {
                            out["native_trace_b64"] = readNativeTrace(info)
                        }
                        val pssMb = info.pss / 1024L
                        val rssMb = info.rss / 1024L
                        val desc = info.description?.trim()?.take(200).orEmpty()
                        val line = buildString {
                            append("[${utcTimestamp(info.timestamp)}] ")
                            append(exitReasonName(info.reason))
                            append(" (pss=${pssMb}MB, rss=${rssMb}MB)")
                            if (desc.isNotEmpty()) append(" — ").append(desc)
                        }
                        reasons.add(line)
                        if (reasons.size >= 3) break
                    }
                    out["exit_reasons"] = reasons
                }
            }
        } catch (_: Throwable) {
        }
        synchronized(this) {
            out["media3_errors"] = recentErrors.toList()
        }
        try {
            val crashFile = File(ctx.filesDir, CRASH_FILE_NAME)
            if (crashFile.isFile) {
                val text = crashFile.readText(Charsets.UTF_8).trim()
                if (text.isNotEmpty()) {
                    out["native_crash"] = if (text.length > 3500) text.takeLast(3500) else text
                }
            }
        } catch (_: Throwable) {
        }
        return out
    }

    fun emitMediaAction(action: String, positionMs: Long? = null) {
        val payload = mutableMapOf<String, Any?>("type" to "media_action", "action" to action)
        if (positionMs != null) {
            payload["position_ms"] = positionMs
        }
        emit(payload)
    }

    private fun ensureMediaServiceBound(context: Context) {
        val existing = controllerFuture
        if (existing != null) {
            if (!existing.isDone) return
            val alive = try {
                !existing.isCancelled && existing.get().isConnected
            } catch (_: Throwable) {
                false
            }
            if (alive) return
            try {
                MediaController.releaseFuture(existing)
            } catch (_: Throwable) {
            }
            controllerFuture = null
        }
        try {
            val ctx = context.applicationContext
            val token = SessionToken(ctx, ComponentName(ctx, MelomaniacMediaService::class.java))
            controllerFuture = MediaController.Builder(ctx, token).buildAsync()
        } catch (err: Throwable) {
            recordError("bind_service", err)
        }
    }

    fun setEventEmitter(emitter: ((Map<String, Any?>) -> Unit)?) {
        eventEmitter = emitter
    }

    private fun emit(event: Map<String, Any?>) {
        val cb = eventEmitter ?: return
        if (Looper.myLooper() == Looper.getMainLooper()) {
            cb(event)
        } else {
            mainHandler.post { eventEmitter?.invoke(event) }
        }
    }

    @Synchronized
    fun ensurePlayer(context: Context): ExoPlayer {
        player?.let { return it }
        val ctx = context.applicationContext
        appContext = ctx
        pcmSink = null

        val attrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
            .build()

        val httpFactory = DefaultHttpDataSource.Factory()
            .setAllowCrossProtocolRedirects(true)
            .setConnectTimeoutMs(15_000)
            .setReadTimeoutMs(20_000)
        val mediaSourceFactory = DefaultMediaSourceFactory(ctx)
            .setDataSourceFactory(DefaultDataSource.Factory(ctx, httpFactory))

        val renderersFactory = object : DefaultRenderersFactory(ctx) {
            override fun buildAudioSink(
                context: Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink {
                // Fuerza PCM entero estándar (evita float 32-bit en HALs MediaTek/Motorola).
                return DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(false)
                    .setEnableAudioTrackPlaybackParams(enableAudioTrackPlaybackParams)
                    .build()
            }
        }.setEnableDecoderFallback(true)

        val exo = ExoPlayer.Builder(ctx, renderersFactory)
            .setMediaSourceFactory(mediaSourceFactory)
            .setAudioAttributes(attrs, true)
            .setHandleAudioBecomingNoisy(true)
            .setWakeMode(C.WAKE_MODE_LOCAL)
            .build()
        exo.trackSelectionParameters = exo.trackSelectionParameters
            .buildUpon()
            .setAudioOffloadPreferences(TrackSelectionParameters.AudioOffloadPreferences.DEFAULT)
            .build()

        exo.addListener(object : Player.Listener {
            override fun onPlaybackStateChanged(playbackState: Int) {
                when (playbackState) {
                    Player.STATE_READY -> {
                        val dur = exo.duration
                        if (dur > 0 && dur != lastReportedDurationMs) {
                            lastReportedDurationMs = dur
                            emit(mapOf("type" to "duration", "duration_ms" to dur))
                        }
                        attachEqualizer(exo.audioSessionId)
                        val active = exo.playWhenReady &&
                            exo.playbackSuppressionReason == Player.PLAYBACK_SUPPRESSION_REASON_NONE
                        emitState(if (active) "playing" else "paused")
                    }
                    Player.STATE_ENDED -> emitState("completed")
                    Player.STATE_IDLE -> {
                        if (!preparingNewItem) {
                            emitState("stopped")
                        }
                    }
                    Player.STATE_BUFFERING -> {
                        if (!preparingNewItem && !exo.playWhenReady) {
                            emitState("paused")
                        }
                    }
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (isPlaying) {
                    startPositionTicker()
                    emitState("playing")
                } else {
                    stopPositionTicker()
                    if (
                        exo.playbackState == Player.STATE_READY &&
                        (!exo.playWhenReady ||
                            exo.playbackSuppressionReason != Player.PLAYBACK_SUPPRESSION_REASON_NONE)
                    ) {
                        emitState("paused")
                    }
                }
            }

            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
                if (preparingNewItem) return
                if (!playWhenReady &&
                    (exo.playbackState == Player.STATE_READY || exo.playbackState == Player.STATE_BUFFERING)
                ) {
                    emitState("paused")
                } else if (
                    playWhenReady &&
                    exo.playbackState == Player.STATE_READY &&
                    exo.playbackSuppressionReason == Player.PLAYBACK_SUPPRESSION_REASON_NONE
                ) {
                    emitState("playing")
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                val detail = "${error.errorCodeName}: ${error.message.orEmpty()}"
                recordError("exo_player", error, detail)
                emit(mapOf("type" to "player_error", "code" to error.errorCodeName, "message" to detail))
                emitState("stopped")
            }

            override fun onPositionDiscontinuity(
                oldPosition: Player.PositionInfo,
                newPosition: Player.PositionInfo,
                reason: Int,
            ) {
                if (reason == Player.DISCONTINUITY_REASON_SEEK) {
                    emit(mapOf("type" to "seek_complete"))
                }
            }

            override fun onAudioSessionIdChanged(audioSessionId: Int) {
                // Solo enlazar Equalizer cuando el AudioTrack ya está listo (STATE_READY),
                // evitando conflictos tempranos con Dolby Atmos / AudioFlinger en Motorola.
                if (exo.playbackState == Player.STATE_READY) {
                    attachEqualizer(audioSessionId)
                }
            }
        })

        player = exo
        return exo
    }

    private fun emitState(state: String) {
        if (state == lastEmittedState) return
        lastEmittedState = state
        emit(mapOf("type" to "state", "state" to state))
    }

    fun emitCurrentSnapshot(context: Context? = null) {
        emitSystemVolume(context)
        emitNetworkState(context)
        emitSystemBrightness(context)
        val exo = player ?: return
        val dur = exo.duration
        if (dur > 0) {
            emit(mapOf("type" to "duration", "duration_ms" to dur))
        }
        val pos = exo.currentPosition.coerceAtLeast(0L)
        emit(mapOf("type" to "position", "position_ms" to pos, "duration_ms" to dur.coerceAtLeast(0L)))
        val state = when (exo.playbackState) {
            Player.STATE_READY -> if (
                exo.playWhenReady &&
                exo.playbackSuppressionReason == Player.PLAYBACK_SUPPRESSION_REASON_NONE
            ) "playing" else "paused"
            Player.STATE_BUFFERING -> if (exo.playWhenReady) "playing" else "paused"
            Player.STATE_ENDED -> "completed"
            else -> "stopped"
        }
        lastEmittedState = state
        emit(mapOf("type" to "state", "state" to state))
        if (exo.isPlaying) {
            startPositionTicker()
        }
    }

    private fun attachEqualizer(sessionId: Int) {
        val hasActiveGain = eqEnabled && eqBandsDb.any { abs(it) > 0.05 }
        if (!hasActiveGain) {
            if (equalizer != null) {
                try {
                    equalizer?.release()
                } catch (_: Throwable) {
                }
                equalizer = null
                equalizerSessionId = C.AUDIO_SESSION_ID_UNSET
            }
            return
        }
        if (player?.playbackState != Player.STATE_READY) return
        if (sessionId == C.AUDIO_SESSION_ID_UNSET || sessionId <= 0) return
        if (equalizer != null && equalizerSessionId == sessionId) {
            applyEqualizerBands()
            return
        }
        try {
            equalizer?.release()
            equalizer = Equalizer(0, sessionId).apply {
                enabled = true
            }
            equalizerSessionId = sessionId
            applyEqualizerBands()
        } catch (err: Throwable) {
            recordError("equalizer_attach", err)
            equalizer = null
            equalizerSessionId = C.AUDIO_SESSION_ID_UNSET
        }
    }

    private fun applyEqualizerBands() {
        val eq = equalizer ?: return
        try {
            eq.enabled = eqEnabled
            if (!eqEnabled) return
            val nBands = eq.numberOfBands.toInt()
            if (nBands <= 0) return
            val range = eq.bandLevelRange
            val minMb = range[0].toInt()
            val maxMb = range[1].toInt()
            // Mapea las 10 bandas (32..16k Hz) a las N bandas del hardware Android
            val srcSize = eqBandsDb.size
            for (i in 0 until nBands) {
                val pos = if (nBands == 1) 0.0 else i.toDouble() * (srcSize - 1) / (nBands - 1)
                val lo = pos.toInt().coerceIn(0, srcSize - 1)
                val hi = (lo + 1).coerceIn(0, srcSize - 1)
                val frac = pos - lo
                val db = eqBandsDb[lo] * (1.0 - frac) + eqBandsDb[hi] * frac
                val mb = (db * 100.0).roundToInt().coerceIn(minMb, maxMb)
                eq.setBandLevel(i.toShort(), mb.toShort())
            }
        } catch (_: Throwable) {
        }
    }

    fun play(
        context: Context,
        src: String,
        positionMs: Long,
        title: String,
        artist: String,
        album: String,
        artworkUrl: String,
    ) {
        val exo = ensurePlayer(context)
        ensureMediaServiceBound(context)
        lastReportedDurationMs = 0L
        lastEmittedState = null
        val metaBuilder = MediaMetadata.Builder()
            .setTitle(title)
            .setArtist(artist)
            .setAlbumTitle(album)
            .setDisplayTitle(title)
            .setSubtitle(artist)
        val trimmedArt = artworkUrl.trim()
        if (trimmedArt.startsWith("data:image/")) {
            val sep = trimmedArt.indexOf(";base64,")
            if (sep > 0) {
                try {
                    val b64 = trimmedArt.substring(sep + 8)
                    val bytes = Base64.decode(b64, Base64.DEFAULT)
                    if (bytes.isNotEmpty() && bytes.size <= 512 * 1024) {
                        metaBuilder.setArtworkData(bytes, MediaMetadata.PICTURE_TYPE_FRONT_COVER)
                    }
                } catch (_: Throwable) {
                }
            }
        } else if (trimmedArt.startsWith("http://") || trimmedArt.startsWith("https://") || trimmedArt.startsWith("file://")) {
            metaBuilder.setArtworkUri(Uri.parse(trimmedArt))
        } else if (trimmedArt.isNotEmpty() && trimmedArt.length <= 1024) {
            val f = File(trimmedArt)
            if (f.isFile) {
                metaBuilder.setArtworkUri(Uri.fromFile(f))
            }
        }
        val mediaUri = if (src.startsWith("http://") || src.startsWith("https://") || src.startsWith("file://") || src.startsWith("content://")) {
            Uri.parse(src)
        } else {
            Uri.fromFile(File(src))
        }
        val item = MediaItem.Builder()
            .setUri(mediaUri)
            .setMediaMetadata(metaBuilder.build())
            .build()
        preparingNewItem = true
        try {
            exo.setMediaItem(item, positionMs.coerceAtLeast(0L))
            exo.playWhenReady = true
            exo.prepare()
        } finally {
            preparingNewItem = false
        }
    }

    fun pause() {
        player?.pause()
    }

    fun isPlaying(): Boolean {
        val exo = player ?: return false
        return exo.isPlaying || (exo.playWhenReady && exo.playbackState == Player.STATE_BUFFERING)
    }

    fun stop() {
        stopPositionTicker()
        try {
            player?.stop()
            player?.clearMediaItems()
        } catch (err: Throwable) {
            recordError("stop", err)
        }
        try {
            controllerFuture?.let { MediaController.releaseFuture(it) }
        } catch (_: Throwable) {}
        controllerFuture = null
        try {
            appContext?.stopService(Intent(appContext, MelomaniacMediaService::class.java))
        } catch (_: Throwable) {}
        lastReportedDurationMs = 0L
        emitState("stopped")
    }

    fun resume() {
        player?.play()
    }

    fun seek(positionMs: Long) {
        player?.seekTo(positionMs.coerceAtLeast(0L))
    }

    fun setVolume(context: Context?, volume: Float) {
        val clamped = volume.coerceIn(0f, 1f)
        player?.volume = 1.0f
        val ctx = context ?: appContext ?: return
        try {
            val am = ctx.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return
            val max = am.getStreamMaxVolume(AudioManager.STREAM_MUSIC)
            if (max > 0) {
                val target = (clamped * max).roundToInt().coerceIn(0, max)
                am.setStreamVolume(AudioManager.STREAM_MUSIC, target, 0)
            }
        } catch (err: Throwable) {
            recordError("set_volume", err)
        }
    }

    fun setSpeed(speed: Float, pitchCorrection: Boolean) {
        val spd = speed.coerceIn(0.5f, 2.0f)
        val pitch = if (pitchCorrection) 1.0f else spd
        player?.playbackParameters = PlaybackParameters(spd, pitch)
    }

    fun setEq(enabled: Boolean, bandsDb: List<Double>) {
        eqEnabled = enabled
        if (bandsDb.isNotEmpty()) {
            eqBandsDb = bandsDb
        }
        val sessionId = player?.audioSessionId ?: C.AUDIO_SESSION_ID_UNSET
        attachEqualizer(sessionId)
    }

    fun setPcmEnabled(enabled: Boolean) {
        pcmSink?.enabled = enabled
    }

    fun listAudioDevices(context: Context): List<Map<String, String>> {
        val result = mutableListOf(mapOf("id" to "auto", "label" to "Automático (sistema)"))
        val am = context.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return result
        val outputs = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS)
        for (dev in outputs) {
            val label = buildDeviceLabel(dev)
            result.add(mapOf("id" to dev.id.toString(), "label" to label))
        }
        return result
    }

    fun setAudioDevice(context: Context, deviceId: String): Boolean {
        val exo = player ?: return false
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.M) return false
        if (deviceId.isBlank() || deviceId == "auto") {
            exo.setPreferredAudioDevice(null)
            return true
        }
        val targetId = deviceId.toIntOrNull() ?: return false
        val am = context.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return false
        val match = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS).firstOrNull { it.id == targetId }
        exo.setPreferredAudioDevice(match)
        return match != null
    }

    private fun buildDeviceLabel(dev: AudioDeviceInfo): String {
        val name = dev.productName?.toString()?.trim().orEmpty()
        val kind = when (dev.type) {
            AudioDeviceInfo.TYPE_BUILTIN_SPEAKER -> "Altavoz"
            AudioDeviceInfo.TYPE_WIRED_HEADPHONES, AudioDeviceInfo.TYPE_WIRED_HEADSET -> "Audífonos"
            AudioDeviceInfo.TYPE_BLUETOOTH_A2DP, AudioDeviceInfo.TYPE_BLUETOOTH_SCO -> "Bluetooth"
            AudioDeviceInfo.TYPE_USB_DEVICE, AudioDeviceInfo.TYPE_USB_HEADSET -> "USB Audio"
            else -> "Salida"
        }
        return if (name.isNotEmpty()) "$kind · $name" else kind
    }

    fun getPositionMs(): Long = player?.currentPosition?.coerceAtLeast(0L) ?: 0L
    fun getDurationMs(): Long = player?.duration?.coerceAtLeast(0L) ?: 0L

    @Synchronized
    fun release() {
        stopPositionTicker()
        try {
            controllerFuture?.let { MediaController.releaseFuture(it) }
        } catch (_: Throwable) {}
        controllerFuture = null
        try { equalizer?.release() } catch (_: Throwable) {}
        equalizer = null
        equalizerSessionId = C.AUDIO_SESSION_ID_UNSET
        try { player?.release() } catch (_: Throwable) {}
        player = null
        pcmSink = null
    }
}

/** Conserva MediaStyle, el token de sesión y las acciones de Media3, incluso al llegar la portada. */
@UnstableApi
internal class PlaybackNotificationProvider(
    private val delegate: MediaNotification.Provider,
) : MediaNotification.Provider by delegate {
    override fun createNotification(
        mediaSession: MediaSession,
        mediaButtonPreferences: ImmutableList<CommandButton>,
        actionFactory: MediaNotification.ActionFactory,
        onNotificationChangedCallback: MediaNotification.Provider.Callback,
    ): MediaNotification {
        fun updateFlags(media: MediaNotification): MediaNotification {
            try {
                val player = mediaSession.player
                val active = player.playWhenReady &&
                    (player.playbackState == Player.STATE_READY || player.playbackState == Player.STATE_BUFFERING)
                val flags = media.notification.flags
                media.notification.flags = if (active) {
                    flags or Notification.FLAG_ONGOING_EVENT
                } else {
                    flags and Notification.FLAG_ONGOING_EVENT.inv()
                }
            } catch (_: Throwable) {
            }
            return media
        }
        val initial = delegate.createNotification(mediaSession, mediaButtonPreferences, actionFactory) {
            onNotificationChangedCallback.onNotificationChanged(updateFlags(it))
        }
        return updateFlags(initial)
    }
}

@UnstableApi
class MelomaniacMediaService : MediaSessionService() {
    private var mediaSession: MediaSession? = null

    override fun onCreate() {
        super.onCreate()
        Media3AudioEngine.installCrashHandler(this)
        setListener(object : Listener {
            override fun onForegroundServiceStartNotAllowedException() {
                Media3AudioEngine.recordError(
                    "media_service",
                    detail = "ForegroundServiceStartNotAllowedException"
                )
            }
        })
        val notifications = DefaultMediaNotificationProvider(this)
        notifications.setSmallIcon(R.drawable.melomaniac_notification)
        setMediaNotificationProvider(PlaybackNotificationProvider(notifications))
        val exo = Media3AudioEngine.ensurePlayer(this)
        // Envuelve ExoPlayer en ForwardingPlayer para exponer Siguiente/Anterior en la
        // notificación y botones Bluetooth aunque ExoPlayer tenga 1 solo MediaItem activo.
        val sessionPlayer = object : ForwardingPlayer(exo) {
            override fun getAvailableCommands(): Player.Commands {
                return super.getAvailableCommands().buildUpon()
                    .add(Player.COMMAND_SEEK_TO_NEXT)
                    .add(Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM)
                    .add(Player.COMMAND_SEEK_TO_PREVIOUS)
                    .add(Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM)
                    .build()
            }

            override fun isCommandAvailable(command: Int): Boolean {
                return when (command) {
                    Player.COMMAND_SEEK_TO_NEXT,
                    Player.COMMAND_SEEK_TO_NEXT_MEDIA_ITEM,
                    Player.COMMAND_SEEK_TO_PREVIOUS,
                    Player.COMMAND_SEEK_TO_PREVIOUS_MEDIA_ITEM -> true
                    else -> super.isCommandAvailable(command)
                }
            }

            override fun seekToNext() {
                Media3AudioEngine.emitMediaAction("next")
            }

            override fun seekToNextMediaItem() {
                Media3AudioEngine.emitMediaAction("next")
            }

            override fun seekToPrevious() {
                Media3AudioEngine.emitMediaAction("previous")
            }

            override fun seekToPreviousMediaItem() {
                Media3AudioEngine.emitMediaAction("previous")
            }
        }
        try {
            mediaSession?.release()
            val builder = MediaSession.Builder(this, sessionPlayer)
            // Tocar los controles del sistema abre la app.
            packageManager.getLaunchIntentForPackage(packageName)?.let { launch ->
                builder.setSessionActivity(
                    PendingIntent.getActivity(
                        this, 0, launch,
                        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT,
                    )
                )
            }
            mediaSession = builder.build()
        } catch (err: Throwable) {
            Media3AudioEngine.recordError("media_service_create", err)
            mediaSession = null
        }
    }

    override fun onTaskRemoved(rootIntent: Intent?) {
        try {
            Media3AudioEngine.pause()
            Media3AudioEngine.release()
        } catch (_: Throwable) {
        }
        try {
            mediaSession?.release()
            mediaSession = null
        } catch (_: Throwable) {
        }
        try {
            val jobIntent = Intent().setClassName(packageName, "com.brimx.jobs.JobService")
            stopService(jobIntent)
        } catch (_: Throwable) {
        }
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                stopForeground(STOP_FOREGROUND_REMOVE)
            } else {
                @Suppress("DEPRECATION")
                stopForeground(true)
            }
        } catch (_: Throwable) {
        }
        stopSelf()
        super.onTaskRemoved(rootIntent)
        // Al retirar la app de Recientes, cierra el proceso Python/Flutter para que
        // no quede "1 aplicación activa" en segundo plano ni pantalla negra al reabrir.
        Handler(Looper.getMainLooper()).postDelayed({
            try {
                android.os.Process.killProcess(android.os.Process.myPid())
            } catch (_: Throwable) {
            }
        }, 150L)
    }

    override fun onGetSession(controllerInfo: MediaSession.ControllerInfo): MediaSession? {
        return mediaSession
    }

    override fun onDestroy() {
        mediaSession?.release()
        mediaSession = null
        super.onDestroy()
    }
}
