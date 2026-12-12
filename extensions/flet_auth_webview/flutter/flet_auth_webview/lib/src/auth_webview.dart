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
  final List<int> _popupWindowIds = [];
  final Map<int, InAppWebViewController> _popupControllers = {};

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
        if (_popupWindowIds.isNotEmpty) {
          final wid = _popupWindowIds.last;
          final popup = _popupControllers[wid];
          if (popup != null && await popup.canGoBack()) {
            await popup.goBack();
          } else if (mounted) {
            setState(() {
              _popupWindowIds.remove(wid);
              _popupControllers.remove(wid);
            });
          }
          return true;
        }
        if (_controller != null && await _controller!.canGoBack()) {
          await _controller!.goBack();
          return true;
        }
        return false;

      default:
        return null;
    }
  }

  InAppWebViewSettings _settings(String? userAgent) {
    return InAppWebViewSettings(
      javaScriptEnabled: true,
      javaScriptCanOpenWindowsAutomatically: true,
      supportMultipleWindows: true,
      domStorageEnabled: true,
      cacheEnabled: true,
      thirdPartyCookiesEnabled: true,
      sharedCookiesEnabled: true,
      allowsInlineMediaPlayback: true,
      // Páginas de login/desktop: viewport ancho con overview y zoom manual
      // para que controles secundarios (p. ej. «Unlock Account») no queden
      // fuera de la zona visible ni imposibles de alcanzar con los dedos.
      useWideViewPort: true,
      loadWithOverviewMode: true,
      supportZoom: true,
      builtInZoomControls: true,
      displayZoomControls: false,
      useHybridComposition: true,
      useShouldOverrideUrlLoading: true,
      userAgent: (userAgent != null && userAgent.isNotEmpty) ? userAgent : null,
    );
  }

  Future<NavigationActionPolicy> _shouldOverrideUrlLoading(
    InAppWebViewController controller,
    NavigationAction navigationAction,
  ) async {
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
  }

  Widget _buildWebView({
    int? windowId,
    String? initialUrl,
    String? userAgent,
  }) {
    return InAppWebView(
      windowId: windowId,
      initialUrlRequest: windowId == null &&
              initialUrl != null &&
              initialUrl.isNotEmpty
          ? URLRequest(url: WebUri(initialUrl))
          : null,
      initialSettings: _settings(userAgent),
      onWebViewCreated: (controller) {
        if (windowId == null) {
          _controller = controller;
        } else {
          _popupControllers[windowId] = controller;
        }
      },
      shouldOverrideUrlLoading: _shouldOverrideUrlLoading,
      onCreateWindow: (controller, createWindowAction) async {
        final req = createWindowAction.request;
        final target = req.url;
        widget.control.triggerEvent("nav_diagnostic", {
          "kind": "create_window",
          "scheme": target?.scheme.toLowerCase() ?? "",
          "host": target?.host ?? "",
          "has_url": target != null && target.toString().isNotEmpty,
        });
        // Múltiples ventanas: el popup (p. ej. «Unlock Account» de Apple, que
        // puede abrir en blanco y navegar después) se crea de verdad y se
        // apila sobre esta vista en vez de perderse o salir de la app. Las
        // cookies viven en el mismo CookieManager compartido.
        final wid = createWindowAction.windowId;
        if (mounted && wid != null && !_popupWindowIds.contains(wid)) {
          setState(() => _popupWindowIds.add(wid));
        }
        return true;
      },
      onCloseWindow: (controller) async {
        final wid = _popupControllers.entries
            .where((e) => identical(e.value, controller))
            .map((e) => e.key)
            .firstOrNull;
        if (mounted && wid != null) {
          setState(() {
            _popupWindowIds.remove(wid);
            _popupControllers.remove(wid);
          });
        }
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
  }

  @override
  Widget build(BuildContext context) {
    final initialUrl = widget.control.getString("url", "")!;
    final userAgent = widget.control.getString("user_agent");

    final webView = Stack(
      children: [
        _buildWebView(initialUrl: initialUrl, userAgent: userAgent),
        for (final wid in _popupWindowIds)
          _buildWebView(windowId: wid, userAgent: userAgent),
      ],
    );

    return LayoutControl(control: widget.control, child: webView);
  }
}
