import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'media3_audio.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    switch (control.type) {
      case "Media3Audio":
        return Media3AudioControl(key: key, control: control);
      default:
        return null;
    }
  }
}
