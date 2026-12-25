import 'dart:async';

import 'package:flet/flet.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';

class Media3AudioControl extends StatefulWidget {
  final Control control;

  const Media3AudioControl({super.key, required this.control});

  @override
  State<Media3AudioControl> createState() => _Media3AudioControlState();
}

class _Media3AudioControlState extends State<Media3AudioControl> {
  static const _methodChannel = MethodChannel('com.brimx.media3/audio');
  static const _eventChannel = EventChannel('com.brimx.media3/events');
  StreamSubscription? _eventSub;
  bool _disposed = false;

  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invokeMethod);
    _eventSub = _eventChannel.receiveBroadcastStream().listen(
      _onNativeEvent,
      onError: (_) {},
    );
  }

  @override
  void dispose() {
    _disposed = true;
    _eventSub?.cancel();
    _eventSub = null;
    widget.control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }

  void _onNativeEvent(dynamic raw) {
    if (_disposed || raw is! Map) return;
    final type = raw['type']?.toString() ?? '';
    switch (type) {
      case 'state':
        widget.control.triggerEvent('state_change', {'state': raw['state']});
        break;
      case 'duration':
        widget.control.triggerEvent('duration_change', {'duration_ms': raw['duration_ms']});
        break;
      case 'seek_complete':
        widget.control.triggerEvent('seek_complete', {});
        break;
      case 'pcm_bands':
        widget.control.triggerEvent('pcm_bands', {'bands': raw['bands']});
        break;
      case 'media_action':
        widget.control.triggerEvent('media_action', {
          'action': raw['action'],
          'position_ms': raw['position_ms'],
        });
        break;
      case 'player_error':
        widget.control.triggerEvent('player_error', {
          'code': raw['code'],
          'message': raw['message'],
        });
        break;
      case 'position':
        widget.control.triggerEvent('position_change', {
          'position_ms': raw['position_ms'],
          'duration_ms': raw['duration_ms'],
        });
        break;
      case 'volume':
        widget.control.triggerEvent('volume_change', {
          'volume': raw['volume'],
        });
        break;
      case 'network':
        widget.control.triggerEvent('network_change', {
          'transport': raw['transport'],
          'metered': raw['metered'],
          'connected': raw['connected'],
        });
        break;
      case 'brightness':
        widget.control.triggerEvent('brightness_change', {
          'brightness': raw['brightness'],
        });
        break;
    }
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    if (_disposed) return false;
    final Map<String, dynamic> params =
        args is Map ? Map<String, dynamic>.from(args) : <String, dynamic>{};
    return await _methodChannel.invokeMethod(name, params);
  }

  @override
  Widget build(BuildContext context) {
    return LayoutControl(control: widget.control, child: const SizedBox.shrink());
  }
}
