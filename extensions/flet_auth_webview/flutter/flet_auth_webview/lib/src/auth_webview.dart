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

      case "go_back":
        if (_controller != null && await _controller!.canGoBack()) {
          await _controller!.goBack();
          return true;
        }
        return false;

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
      javaScriptCanOpenWindowsAutomatically: true,
      supportMultipleWindows: true,
      domStorageEnabled: true,
      cacheEnabled: true,
      thirdPartyCookiesEnabled: true,
      sharedCookiesEnabled: true,
      allowsInlineMediaPlayback: true,
      useHybridComposition: true,
      useShouldOverrideUrlLoading: true,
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
      shouldOverrideUrlLoading: (controller, navigationAction) async {
        final uri = navigationAction.request.url;
        if (uri == null) {
          return NavigationActionPolicy.ALLOW;
        }
        final scheme = uri.scheme.toLowerCase();
        if (scheme == "http" || scheme == "https" || scheme == "about" || scheme == "blob") {
          return NavigationActionPolicy.ALLOW;
        }
        // Evitar deep links (spotify://, intent://, vnd.youtube://) que sacan al usuario del WebView.
        widget.control.triggerEvent("nav_diagnostic", {
          "kind": "blocked_scheme",
          "scheme": scheme,
          "host": uri.host,
        });
        return NavigationActionPolicy.CANCEL;
      },
      onCreateWindow: (controller, createWindowAction) async {
        final req = createWindowAction.request;
        final target = req.url;
        widget.control.triggerEvent("nav_diagnostic", {
          "kind": "create_window",
          "scheme": target?.scheme.toLowerCase() ?? "",
          "host": target?.host ?? "",
          "has_url": target != null && target.toString().isNotEmpty,
        });
        if (target != null && target.toString().isNotEmpty) {
          await controller.loadUrl(urlRequest: req);
        }
        return false;
      },
      onLoadStart: (controller, url) {
        widget.control.triggerEvent("page_started", {"url": url?.toString() ?? ""});
      },
      onLoadStop: (controller, url) {
        widget.control.triggerEvent("page_ended", {"url": url?.toString() ?? ""});
      },
      onReceivedError: (controller, request, error) {
        if (request.isForMainFrame == true) {
          widget.control.triggerEvent("nav_diagnostic", {
            "kind": "main_error",
            "scheme": request.url.scheme.toLowerCase(),
            "host": request.url.host,
            "code": error.type.toNativeValue() ?? 0,
          });
          widget.control.triggerEvent(
            "web_resource_error",
            {"description": error.description},
          );
        }
      },
      onReceivedHttpError: (controller, request, errorResponse) {
        final status = errorResponse.statusCode ?? 0;
        if (request.isForMainFrame == true && status >= 400) {
          widget.control.triggerEvent("nav_diagnostic", {
            "kind": "http_error",
            "scheme": request.url.scheme.toLowerCase(),
            "host": request.url.host,
            "code": status,
          });
        }
      },
    );

    return LayoutControl(control: widget.control, child: webView);
  }
}
