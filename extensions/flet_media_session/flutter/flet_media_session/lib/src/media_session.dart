import 'dart:io';

import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_media_session/flutter_media_session.dart';

/// Control no-visual: mantiene viva la sesión multimedia del sistema y
/// reenvía las acciones del usuario (notificación, lock screen, auriculares)
/// a Python como evento "action". El audio lo sigue reproduciendo la app;
/// aquí solo se publican metadatos/estado y se escuchan comandos.
class MediaSessionControl extends StatefulWidget {
  final Control control;

  const MediaSessionControl({
    super.key,
    required this.control,
  });

  @override
  State<MediaSessionControl> createState() => _MediaSessionControlState();
}

class _MediaSessionControlState extends State<MediaSessionControl> {
  final FlutterMediaSession _session = FlutterMediaSession();
  bool _activated = false;

  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invokeMethod);
    _session.setActionHandler(
      onPlay: () => _trigger("play"),
      onPause: () => _trigger("pause"),
      onStop: () => _trigger("stop"),
      onSeekTo: (position) =>
          _trigger("seek_to", {"position_ms": position.inMilliseconds}),
      onSkipToNext: () => _trigger("skip_to_next"),
      onSkipToPrevious: () => _trigger("skip_to_previous"),
    );
  }

  @override
  void dispose() {
    widget.control.removeInvokeMethodListener(_invokeMethod);
    _session.clearActionHandler();
    super.dispose();
  }

  void _trigger(String action, [Map<String, dynamic>? extra]) {
    widget.control.triggerEvent("action", {
      "action": action,
      if (extra != null) ...extra,
    });
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    final data = args is Map
        ? args.cast<String, dynamic>()
        : <String, dynamic>{};
    switch (name) {
      case "activate":
        if (!_activated) {
          if (Platform.isWindows) {
            // SMTC con identidad propia en vez de «Unknown Application».
            try {
              await _session.setAppId(
                "Brimx.Melomaniac",
                displayName: "Melomaniac",
              );
            } catch (_) {
              // Sin AUMID los controles igualmente funcionan.
            }
          }
          await _session.activate();
          _activated = true;
          await FlutterMediaSessionPlatform.instance
              .updateAvailableActions({
            MediaAction.play,
            MediaAction.pause,
            MediaAction.seekTo,
            MediaAction.skipToNext,
            MediaAction.skipToPrevious,
          });
        }
        return true;
      case "deactivate":
        if (_activated) {
          await _session.deactivate();
          _activated = false;
        }
        return true;
      case "set_metadata":
        await FlutterMediaSessionPlatform.instance.updateMetadata(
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
        await FlutterMediaSessionPlatform.instance.updatePlaybackState(
          PlaybackState(
            status: data["playing"] == true
                ? PlaybackStatus.playing
                : PlaybackStatus.paused,
            position: Duration(
              milliseconds: (data["position_ms"] as num?)?.toInt() ?? 0,
            ),
            speed: (data["speed"] as num?)?.toDouble() ?? 1.0,
          ),
        );
        return true;
      default:
        return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    return LayoutControl(control: widget.control, child: const SizedBox.shrink());
  }
}
