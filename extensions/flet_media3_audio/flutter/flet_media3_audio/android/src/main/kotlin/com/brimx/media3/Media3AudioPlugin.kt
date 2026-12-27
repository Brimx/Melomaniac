package com.brimx.media3

import android.Manifest
import android.app.Activity
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.content.res.Configuration
import android.media.AudioManager
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.os.Build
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
        private const val REQ_CODE_PERMISSIONS = 4109
        private var permissionsRequested = false
    }

    private lateinit var appContext: Context
    private lateinit var methodChannel: MethodChannel
    private lateinit var eventChannel: EventChannel
    private var eventSink: EventChannel.EventSink? = null
    private var volumeReceiver: BroadcastReceiver? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null
    private var attachedActivity: Activity? = null

    private fun stopAllBackgroundServices() {
        try {
            appContext.stopService(Intent(appContext, MelomaniacMediaService::class.java))
        } catch (_: Throwable) {
        }
        try {
            val jobIntent = Intent().setClassName(appContext.packageName, "com.brimx.jobs.JobService")
            appContext.stopService(jobIntent)
        } catch (_: Throwable) {
        }
    }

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

    private fun requestRuntimePermissionsIfNeeded(activity: Activity) {
        if (permissionsRequested || Build.VERSION.SDK_INT < Build.VERSION_CODES.M) return
        permissionsRequested = true
        try {
            val wanted = mutableListOf<String>()
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                wanted.add(Manifest.permission.POST_NOTIFICATIONS)
                wanted.add(Manifest.permission.READ_MEDIA_AUDIO)
            } else {
                wanted.add(Manifest.permission.READ_EXTERNAL_STORAGE)
            }
            val missing = wanted.filter { perm ->
                activity.checkSelfPermission(perm) != PackageManager.PERMISSION_GRANTED
            }
            if (missing.isNotEmpty()) {
                activity.requestPermissions(missing.toTypedArray(), REQ_CODE_PERMISSIONS)
            }
        } catch (_: Throwable) {
        }
    }

    override fun onAttachedToActivity(binding: ActivityPluginBinding) {
        attachedActivity = binding.activity
        clampFontScale(binding.activity)
        requestRuntimePermissionsIfNeeded(binding.activity)
        Media3AudioEngine.emitSystemBrightness(binding.activity)
    }

    override fun onDetachedFromActivityForConfigChanges() {
        attachedActivity = null
    }

    override fun onReattachedToActivityForConfigChanges(binding: ActivityPluginBinding) {
        attachedActivity = binding.activity
        clampFontScale(binding.activity)
        Media3AudioEngine.emitSystemBrightness(binding.activity)
    }

    override fun onDetachedFromActivity() {
        val finishing = attachedActivity?.isFinishing == true
        attachedActivity = null
        if (finishing && !Media3AudioEngine.isPlaying()) {
            try {
                Media3AudioEngine.pause()
                Media3AudioEngine.release()
            } catch (_: Throwable) {
            }
            stopAllBackgroundServices()
        }
    }

    override fun onAttachedToEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        appContext = binding.applicationContext
        Media3AudioEngine.installCrashHandler(appContext)
        methodChannel = MethodChannel(binding.binaryMessenger, "com.brimx.media3/audio")
        methodChannel.setMethodCallHandler(this)
        eventChannel = EventChannel(binding.binaryMessenger, "com.brimx.media3/events")
        eventChannel.setStreamHandler(this)
        registerVolumeReceiver()
        registerNetworkCallback()
    }

    override fun onDetachedFromEngine(binding: FlutterPlugin.FlutterPluginBinding) {
        unregisterNetworkCallback()
        unregisterVolumeReceiver()
        methodChannel.setMethodCallHandler(null)
        eventChannel.setStreamHandler(null)
        eventSink = null
        Media3AudioEngine.setEventEmitter(null)
        // En Flet Android, cuando el FlutterEngine se destruye el runtime Python ya
        // ejecutó hard_cleanup y no puede reconstruir la UI en el mismo PID (pantalla negra
        // al reabrir). Detener Media3 y cerrar el proceso de forma limpia siempre aquí.
        try {
            Media3AudioEngine.pause()
            Media3AudioEngine.release()
        } catch (_: Throwable) {
        }
        stopAllBackgroundServices()
        android.os.Handler(android.os.Looper.getMainLooper()).postDelayed({
            try {
                android.os.Process.killProcess(android.os.Process.myPid())
            } catch (_: Throwable) {
            }
        }, 200L)
    }

    private fun registerVolumeReceiver() {
        if (volumeReceiver != null) return
        val receiver = object : BroadcastReceiver() {
            override fun onReceive(context: Context?, intent: Intent?) {
                val streamType = intent?.getIntExtra("android.media.EXTRA_VOLUME_STREAM_TYPE", -1) ?: -1
                if (streamType == -1 || streamType == AudioManager.STREAM_MUSIC) {
                    Media3AudioEngine.emitSystemVolume(appContext)
                }
            }
        }
        try {
            val filter = IntentFilter("android.media.VOLUME_CHANGED_ACTION")
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                appContext.registerReceiver(receiver, filter, Context.RECEIVER_NOT_EXPORTED)
            } else {
                appContext.registerReceiver(receiver, filter)
            }
            volumeReceiver = receiver
        } catch (_: Throwable) {
        }
    }

    private fun unregisterVolumeReceiver() {
        val receiver = volumeReceiver ?: return
        volumeReceiver = null
        try {
            appContext.unregisterReceiver(receiver)
        } catch (_: Throwable) {
        }
    }

    private fun registerNetworkCallback() {
        if (networkCallback != null) return
        val cm = appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
        val cb = object : ConnectivityManager.NetworkCallback() {
            override fun onAvailable(network: Network) {
                Media3AudioEngine.emitNetworkState(appContext)
            }

            override fun onLost(network: Network) {
                Media3AudioEngine.emitNetworkState(appContext)
            }

            override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                Media3AudioEngine.emitNetworkState(appContext)
            }
        }
        try {
            cm.registerDefaultNetworkCallback(cb)
            networkCallback = cb
        } catch (_: Throwable) {
        }
    }

    private fun unregisterNetworkCallback() {
        val cb = networkCallback ?: return
        networkCallback = null
        try {
            val cm = appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
            cm?.unregisterNetworkCallback(cb)
        } catch (_: Throwable) {
        }
    }

    override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
        eventSink = events
        Media3AudioEngine.setEventEmitter { payload ->
            try {
                eventSink?.success(payload)
            } catch (_: Throwable) {
            }
        }
        Media3AudioEngine.emitCurrentSnapshot(appContext)
    }

    override fun onCancel(arguments: Any?) {
        eventSink = null
        Media3AudioEngine.setEventEmitter(null)
    }

    override fun onMethodCall(call: MethodCall, result: MethodChannel.Result) {
        try {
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
                "stop" -> {
                    Media3AudioEngine.stop()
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
                    Media3AudioEngine.setVolume(appContext, vol)
                    result.success(true)
                }
                "get_volume" -> {
                    result.success(Media3AudioEngine.getSystemVolume(appContext).toDouble())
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
                    val enabled = call.argument<Boolean>("enabled") ?: false
                    Media3AudioEngine.setPcmEnabled(enabled)
                    result.success(true)
                }
                "get_diagnostics" -> {
                    result.success(Media3AudioEngine.getDiagnostics(appContext))
                }
                "vibrate" -> {
                    result.success(
                        NativeHaptics.vibrate(appContext, call.argument<String>("kind") ?: "light")
                    )
                }
                "release" -> {
                    Media3AudioEngine.release()
                    result.success(true)
                }
                else -> result.notImplemented()
            }
        } catch (err: Throwable) {
            Media3AudioEngine.recordError("method:${call.method}", err)
            result.error("MEDIA3_ERROR", err.message ?: err.javaClass.simpleName, null)
        }
    }
}
