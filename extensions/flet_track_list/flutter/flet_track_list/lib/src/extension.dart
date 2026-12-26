import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'track_list.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    switch (control.type) {
      case "NativeTrackList":
        return NativeTrackListControl(key: key, control: control);
      default:
        return null;
    }
  }
}
