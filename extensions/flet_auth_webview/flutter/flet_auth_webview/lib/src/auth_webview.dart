import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_inappwebview/flutter_inappwebview.dart';

class AuthWebViewControl extends StatefulWidget {
  final Control control;

  const AuthWebViewControl({
    super.key,
    required this.control,
  });

  @override
  State<AuthWebViewControl> createState() => _AuthWebViewControlState();
}

class _AuthWebViewControlState extends State<AuthWebViewControl> {
  InAppWebViewController? _controller;
  final CookieManager _cookieManager = CookieManager.instance();

  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invokeMethod);
  }

  @override
  void dispose() {
    widget.control.removeInvokeMethodListener(_invokeMethod);
    super.dispose();
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    switch (name) {
      case "get_cookies":
        final rawUrl = (args is Map ? args["url"]?.toString() : null) ??
            widget.control.getString("url", "")!;
        if (rawUrl.isEmpty) {
          return <String, String>{};
        }
        final cookies = await _cookieManager.getCookies(url: WebUri(rawUrl));
        final out = <String, String>{};
        for (final c in cookies) {
          if (c.name.isNotEmpty && c.value != null) {
            out[c.name] = c.value.toString();
          }
        }
        return out;

      case "clear_cookies":
        await _cookieManager.deleteAllCookies();
        return true;

      case "load_url":
        final target = args is Map ? args["url"]?.toString() ?? "" : "";
        if (target.isNotEmpty && _controller != null) {
          await _controller!.loadUrl(urlRequest: URLRequest(url: WebUri(target)));
        }
        return null;

      case "reload":
        await _controller?.reload();
        return null;

      default:
        return null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final initialUrl = widget.control.getString("url", "")!;
    final userAgent = widget.control.getString("user_agent");

    final settings = InAppWebViewSettings(
      javaScriptEnabled: true,
      domStorageEnabled: true,
      thirdPartyCookiesEnabled: true,
      sharedCookiesEnabled: true,
      useHybridComposition: true,
      userAgent: (userAgent != null && userAgent.isNotEmpty) ? userAgent : null,
    );

    final webView = InAppWebView(
      initialUrlRequest: initialUrl.isNotEmpty
          ? URLRequest(url: WebUri(initialUrl))
          : null,
      initialSettings: settings,
      onWebViewCreated: (controller) {
        _controller = controller;
      },
      onLoadStart: (controller, url) {
        widget.control.triggerEvent("page_started", {"url": url?.toString() ?? ""});
      },
      onLoadStop: (controller, url) {
        widget.control.triggerEvent("page_ended", {"url": url?.toString() ?? ""});
      },
      onReceivedError: (controller, request, error) {
        if (request.isForMainFrame == true) {
          widget.control.triggerEvent(
            "web_resource_error",
            {"description": error.description},
          );
        }
      },
    );

    return LayoutControl(control: widget.control, child: webView);
  }
}
