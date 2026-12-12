import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'media_session.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    switch (control.type) {
      case "MediaSession":
        return MediaSessionControl(key: key, control: control);
      default:
        return null;
    }
  }
}
