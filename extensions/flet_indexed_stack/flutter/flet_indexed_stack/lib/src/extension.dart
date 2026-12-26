import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'indexed_stack.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    switch (control.type) {
      case "IndexedStack":
        return IndexedStackControl(key: key, control: control);
      default:
        return null;
    }
  }
}
