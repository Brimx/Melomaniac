import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

import 'auth_webview.dart';

class Extension extends FletExtension {
  @override
  Widget? createWidget(Key? key, Control control) {
    switch (control.type) {
      case "AuthWebView":
        return AuthWebViewControl(key: key, control: control);
      default:
        return null;
    }
  }
}
