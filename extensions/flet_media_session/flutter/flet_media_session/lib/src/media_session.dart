import 'dart:async';

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter/services.dart' show MethodChannel;
import 'package:flutter_media_session/flutter_media_session.dart';

class MediaSessionControl extends StatefulWidget {
  const MediaSessionControl({super.key, required this.control});

  final Control control;

  @override
  State<MediaSessionControl> createState() => _MediaSessionControlState();
}

class _MediaSessionControlState extends State<MediaSessionControl> {
  final FlutterMediaSession _session = FlutterMediaSession();
  Future<void> _pending = Future<void>.value();
  bool _activated = false;
  bool _needsCleanup = false;
  bool _disposed = false;

  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invokeMethod);
  }

  @override
  void dispose() {
    _disposed = true;
    widget.control.removeInvokeMethodListener(_invokeMethod);
    _session.clearActionHandler();
    unawaited(_enqueue(_deactivate).then<void>((_) {}, onError: (Object _) {}));
    super.dispose();
  }

  Future<T> _enqueue<T>(Future<T> Function() operation) {
    final result = _pending.then((_) => operation());
    _pending = result.then<void>((_) {}, onError: (Object _) {});
    return result;
  }

  void _trigger(String action, [Map<String, dynamic>? extra]) {
    if (_activated && !_disposed) {
      widget.control.triggerEvent("action", {
        "action": action,
        if (extra != null) ...extra,
      });
    }
  }

  Future<bool> _activate() async {
    if (_activated) return true;
    _needsCleanup = true;
    final platform = FlutterMediaSessionPlatform.instance;
    // Android exime las notificaciones de una MediaSession del permiso
    // POST_NOTIFICATIONS. Aquí se activa sin esperar un diálogo del sistema.
    await platform.activate().timeout(const Duration(seconds: 3));
    await platform.updateAvailableActions({
      MediaAction.play,
      MediaAction.pause,
      MediaAction.stop,
      MediaAction.seekTo,
      MediaAction.skipToNext,
      MediaAction.skipToPrevious,
    });
    if (_disposed) return false;
    _session.setActionHandler(
      onPlay: () => _trigger("play"),
      onPause: () => _trigger("pause"),
      onStop: () => _trigger("stop"),
      onSeekTo: (position) =>
          _trigger("seek_to", {"position_ms": position.inMilliseconds}),
      onSkipToNext: () => _trigger("skip_to_next"),
      onSkipToPrevious: () => _trigger("skip_to_previous"),
    );
    _activated = true;
    return true;
  }

  Future<bool> _deactivate() async {
    if (!_needsCleanup) return true;
    _activated = false;
    _session.clearActionHandler();
    await _session.deactivate().timeout(const Duration(seconds: 2));
    _needsCleanup = false;
    return true;
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) => _enqueue(() async {
        if (_disposed) return false;
        final data =
            args is Map ? args.cast<String, dynamic>() : <String, dynamic>{};
        final platform = FlutterMediaSessionPlatform.instance;
        switch (name) {
          case "jobs":
            return const MethodChannel("melomaniac/jobs")
                .invokeMethod<bool>(data["command"] as String);
          case "activate":
            return _activate();
          case "deactivate":
            return _deactivate();
          case "set_metadata":
            if (!_activated) return false;
            await platform.updateMetadata(
              MediaMetadata(
                title: (data["title"] ?? "") as String,
                artist: (data["artist"] ?? "") as String,
                album: (data["album"] ?? "") as String,
                artworkUri: (data["artwork_url"] ?? "") as String,
                duration: Duration(
                  milliseconds: (data["duration_ms"] as num?)?.toInt() ?? 0,
                ),
              ),
            );
            return true;
          case "set_playback_state":
            if (!_activated) return false;
            final status = switch (data["status"]) {
              "playing" => PlaybackStatus.playing,
              "paused" => PlaybackStatus.paused,
              "buffering" => PlaybackStatus.buffering,
              _ => PlaybackStatus.idle,
            };
            await platform.updatePlaybackState(
              PlaybackState(
                status: status,
                position: Duration(
                  milliseconds: (data["position_ms"] as num?)?.toInt() ?? 0,
                ),
                // Media3 recibe la velocidad configurada incluso al pausar.
                speed: 1.0,
              ),
            );
            return true;
          default:
            return false;
        }
      });

  @override
  Widget build(BuildContext context) {
    return LayoutControl(control: widget.control, child: const SizedBox.shrink());
  }
}
