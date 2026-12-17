package com.brimx.media3

import android.app.Activity
import android.content.Context
import android.content.res.Configuration
import androidx.media3.common.util.UnstableApi
import io.flutter.embedding.engine.plugins.FlutterPlugin
import io.flutter.embedding.engine.plugins.activity.ActivityAware
import io.flutter.embedding.engine.plugins.activity.ActivityPluginBinding
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodCall
import io.flutter.plugin.common.MethodChannel

@UnstableApi
class Media3AudioPlugin : FlutterPlugin, ActivityAware, MethodChannel.MethodCallHandler, EventChannel.StreamHandler {
    companion object {
        // Fija la escala máxima en 1.0x para que la fuente "Enorme" de Android no
        // recorte ni desplace contenedores de altura fija (ITEM_H, PLAYER_BAR_H).
        private const val MAX_FONT_SCALE = 1.0f
    }

    private lateinit var appContext: Context
    private lateinit var methodChannel: MethodChannel
    private lateinit var eventChannel: EventChannel
    private var eventSink: EventChannel.EventSink? = null

    private fun clampFontScale(activity: Activity) {
        try {
            val res = activity.resources
            val cfg = Configuration(res.configuration)
            if (cfg.fontScale > MAX_FONT_SCALE) {
                cfg.fontScale = MAX_FONT_SCALE
                @Suppress("DEPRECATION")
                res.updateConfiguration(cfg, res.displayMetrics)
            }
        } catch (_: Throwable) {
        }
    }

    override fun onAttachedToActivity(binding: ActivityPluginBinding) {
        clampFontScale(binding.activity)
    }

    override fun onDetachedFromActivityForConfigChanges() {}

    override fun onReattachedToActivityForConfigChanges(binding: ActivityPluginBinding) {
        clampFontScale(binding.activity)
    }

    override fun onDetachedFromActivity() {}

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        appContext = binding.applicationContext
        methodChannel = MethodChannel(binding.binaryMessenger, "com.brimx.media3/audio")
        methodChannel.setMethodCallHandler(this)
        eventChannel = EventChannel(binding.binaryMessenger, "com.brimx.media3/events")
        eventChannel.setStreamHandler(this)
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        methodChannel.setMethodCallHandler(null)
        eventChannel.setStreamHandler(null)
        Media3AudioEngine.setEventEmitter(null)
    }

    override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
        eventSink = events
        Media3AudioEngine.setEventEmitter { payload ->
            eventSink?.success(payload)
        }
        Media3AudioEngine.emitCurrentSnapshot()
    }

    override fun onCancel(arguments: Any?) {
        eventSink = null
        Media3AudioEngine.setEventEmitter(null)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        when (call.method) {
            "play" -> {
                val src = call.argument<String>("src").orEmpty()
                val pos = (call.argument<Number>("position_ms") ?: 0).toLong()
                val title = call.argument<String>("title").orEmpty()
                val artist = call.argument<String>("artist").orEmpty()
                val album = call.argument<String>("album").orEmpty()
                val artwork = call.argument<String>("artwork_url").orEmpty()
                Media3AudioEngine.play(appContext, src, pos, title, artist, album, artwork)
                result.success(true)
            }
            "pause" -> {
                Media3AudioEngine.pause()
                result.success(true)
            }
            "resume" -> {
                Media3AudioEngine.resume()
                result.success(true)
            }
            "seek" -> {
                val pos = (call.argument<Number>("position_ms") ?: 0).toLong()
                Media3AudioEngine.seek(pos)
                result.success(true)
            }
            "set_volume" -> {
                val vol = (call.argument<Number>("volume") ?: 1.0).toFloat()
                Media3AudioEngine.setVolume(vol)
                result.success(true)
            }
            "set_speed" -> {
                val speed = (call.argument<Number>("speed") ?: 1.0).toFloat()
                val pitch = call.argument<Boolean>("pitch_correction") ?: true
                Media3AudioEngine.setSpeed(speed, pitch)
                result.success(true)
            }
            "set_eq" -> {
                val enabled = call.argument<Boolean>("enabled") ?: false
                val rawBands = call.argument<List<Number>>("bands_db") ?: emptyList()
                Media3AudioEngine.setEq(enabled, rawBands.map { it.toDouble() })
                result.success(true)
            }
            "set_audio_device" -> {
                val devId = call.argument<String>("device_id") ?: "auto"
                result.success(Media3AudioEngine.setAudioDevice(appContext, devId))
            }
            "list_audio_devices" -> {
                result.success(Media3AudioEngine.listAudioDevices(appContext))
            }
            "get_position" -> {
                result.success(Media3AudioEngine.getPositionMs())
            }
            "get_duration" -> {
                result.success(Media3AudioEngine.getDurationMs())
            }
            "set_pcm_enabled" -> {
                val enabled = call.argument<Boolean>("enabled") ?: true
                Media3AudioEngine.setPcmEnabled(enabled)
                result.success(true)
            }
            "release" -> {
                Media3AudioEngine.release()
                result.success(true)
            }
            else -> result.notImplemented()
        }
    }
}
