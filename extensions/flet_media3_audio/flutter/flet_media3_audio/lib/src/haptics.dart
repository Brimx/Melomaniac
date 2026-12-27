import 'package:flet/flet.dart';
import 'package:flutter/services.dart';

/// Servicio sin UI: reenvía `vibrate` al vibrador nativo (ver NativeHaptics.kt).
class NativeHapticsService extends FletService {
  NativeHapticsService({required super.control});

  static const _channel = MethodChannel('com.brimx.media3/audio');

  @override
  void init() {
    super.init();
    control.addInvokeMethodListener(_invokeMethod);
  }

  @override
  void dispose() {
    control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    if (name != "vibrate") return null;
    try {
      final ok = await _channel.invokeMethod<bool>(
        "vibrate",
        {"kind": args is Map ? args["kind"]?.toString() : null},
      );
      return ok == true;
    } catch (_) {
      return false;
    }
  }
}
