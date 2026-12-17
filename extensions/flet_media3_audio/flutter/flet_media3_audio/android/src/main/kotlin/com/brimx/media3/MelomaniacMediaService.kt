package com.brimx.media3

import android.app.Notification
import android.content.ComponentName
import android.content.Context
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.audiofx.Equalizer
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import androidx.media3.common.AudioAttributes
import androidx.media3.common.C
import androidx.media3.common.ForwardingPlayer
import androidx.media3.common.MediaItem
import androidx.media3.common.MediaMetadata
import androidx.media3.common.PlaybackException
import androidx.media3.common.PlaybackParameters
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.audio.AudioSink
import androidx.media3.exoplayer.audio.DefaultAudioSink
import androidx.media3.exoplayer.audio.TeeAudioProcessor
import androidx.media3.session.CommandButton
import androidx.media3.session.DefaultMediaNotificationProvider
import androidx.media3.session.MediaController
import androidx.media3.session.MediaNotification
import androidx.media3.session.MediaSession
import androidx.media3.session.MediaSessionService
import androidx.media3.session.SessionToken
import com.google.common.collect.ImmutableList
import com.google.common.util.concurrent.ListenableFuture
import java.io.File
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
    private var lastReportedDurationMs: Long = 0L
    private var lastEmittedState: String? = null
    private var preparingNewItem: Boolean = false
    private var controllerFuture: ListenableFuture<MediaController>? = null

    fun emitMediaAction(action: String, positionMs: Long? = null) {
        val payload = mutableMapOf<String, Any?>("type" to "media_action", "action" to action)
        if (positionMs != null) {
            payload["position_ms"] = positionMs
        }
        emit(payload)
    }

    private fun ensureMediaServiceBound(context: Context) {
        if (controllerFuture != null) return
        try {
            val ctx = context.applicationContext
            val token = SessionToken(ctx, ComponentName(ctx, MelomaniacMediaService::class.java))
            controllerFuture = MediaController.Builder(ctx, token).buildAsync()
        } catch (_: Throwable) {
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
        val sink = PcmSpectrumSink { bands ->
            emit(mapOf("type" to "pcm_bands", "bands" to bands))
        }
        pcmSink = sink

        val renderersFactory = object : DefaultRenderersFactory(ctx) {
            override fun buildAudioSink(
                context: Context,
                enableFloatOutput: Boolean,
                enableAudioTrackPlaybackParams: Boolean,
            ): AudioSink {
                return DefaultAudioSink.Builder(context)
                    .setEnableFloatOutput(enableFloatOutput)
                    .setEnableAudioTrackPlaybackParams(enableAudioTrackPlaybackParams)
                    .setAudioProcessors(arrayOf(TeeAudioProcessor(sink)))
                    .build()
            }
        }

        val attrs = AudioAttributes.Builder()
            .setUsage(C.USAGE_MEDIA)
            .setContentType(C.AUDIO_CONTENT_TYPE_MUSIC)
            .build()

        val exo = ExoPlayer.Builder(ctx, renderersFactory)
            .setAudioAttributes(attrs, true)
            .setHandleAudioBecomingNoisy(true)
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
                        if (!exo.playWhenReady) {
                            emitState("paused")
                        }
                    }
                }
            }

            override fun onIsPlayingChanged(isPlaying: Boolean) {
                if (isPlaying) {
                    emitState("playing")
                } else if (
                    exo.playbackState == Player.STATE_READY &&
                    (!exo.playWhenReady ||
                        exo.playbackSuppressionReason != Player.PLAYBACK_SUPPRESSION_REASON_NONE)
                ) {
                    emitState("paused")
                }
            }

            override fun onPlayWhenReadyChanged(playWhenReady: Boolean, reason: Int) {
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
                attachEqualizer(audioSessionId)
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

    fun emitCurrentSnapshot() {
        val exo = player ?: return
        val dur = exo.duration
        if (dur > 0) {
            emit(mapOf("type" to "duration", "duration_ms" to dur))
        }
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
    }

    private fun attachEqualizer(sessionId: Int) {
        if (sessionId == C.AUDIO_SESSION_ID_UNSET || sessionId <= 0) return
        try {
            equalizer?.release()
            equalizer = Equalizer(0, sessionId).apply {
                enabled = eqEnabled
            }
            applyEqualizerBands()
        } catch (_: Throwable) {
            equalizer = null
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
        if (trimmedArt.startsWith("http://") || trimmedArt.startsWith("https://") || trimmedArt.startsWith("file://")) {
            metaBuilder.setArtworkUri(Uri.parse(trimmedArt))
        } else if (trimmedArt.isNotEmpty()) {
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
            exo.prepare()
            exo.play()
        } finally {
            preparingNewItem = false
        }
    }

    fun pause() {
        player?.pause()
    }

    fun resume() {
        player?.play()
    }

    fun seek(positionMs: Long) {
        player?.seekTo(positionMs.coerceAtLeast(0L))
    }

    fun setVolume(volume: Float) {
        player?.volume = volume.coerceIn(0f, 1f)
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
        applyEqualizerBands()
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
        try {
            controllerFuture?.let { MediaController.releaseFuture(it) }
        } catch (_: Throwable) {}
        controllerFuture = null
        try { equalizer?.release() } catch (_: Throwable) {}
        equalizer = null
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
            val player = mediaSession.player
            val active = player.playWhenReady &&
                (player.playbackState == Player.STATE_READY || player.playbackState == Player.STATE_BUFFERING)
            val flags = media.notification.flags
            media.notification.flags = if (active) {
                flags or Notification.FLAG_ONGOING_EVENT
            } else {
                flags and Notification.FLAG_ONGOING_EVENT.inv()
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
        setMediaNotificationProvider(PlaybackNotificationProvider(DefaultMediaNotificationProvider(this)))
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
        mediaSession = MediaSession.Builder(this, sessionPlayer).build()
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
