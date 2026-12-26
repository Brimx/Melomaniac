import 'dart:io';

import 'package:flet/flet.dart';
import 'package:flutter/material.dart'
    show
        AlwaysStoppedAnimation,
        CircularProgressIndicator,
        Colors,
        InkResponse,
        InkWell,
        Material,
        MaterialType;
import 'package:flutter/services.dart' show HapticFeedback;
import 'package:flutter/widgets.dart';

Color _parseHexColor(dynamic raw, Color fallback) {
  if (raw is! String || raw.isEmpty) return fallback;
  var hex = raw.trim();
  if (hex.startsWith('#')) {
    hex = hex.substring(1);
  } else if (hex.startsWith('0x') || hex.startsWith('0X')) {
    hex = hex.substring(2);
  }
  if (hex.length == 6) {
    hex = 'FF$hex';
  }
  if (hex.length != 8) return fallback;
  final parsed = int.tryParse(hex, radix: 16);
  return parsed != null ? Color(parsed) : fallback;
}

double _parseDouble(dynamic raw, double fallback) {
  if (raw is num) return raw.toDouble();
  if (raw is String) return double.tryParse(raw) ?? fallback;
  return fallback;
}

String _parseString(dynamic raw, String fallback) {
  if (raw is String && raw.isNotEmpty) return raw;
  return fallback;
}

class _TrackListTheme {
  final Color textPrimary;
  final Color textMuted;
  final Color accent;
  final Color bgHover;
  final Color bgSurface;
  final Color skeletonDark;
  final Color decorLine;
  final Color borderRow;
  final Color borderLight;
  final Color overlay14;
  final Color sealColor;
  final Color paperBg;
  final double radiusSm;
  final double radiusSharp;
  final String? fontTitle;
  final String? fontBody;
  final List<String> fontFallback;
  final String? fontMono;
  final String? fontMonoBold;
  final String? iconFont;
  final String? iconFontFill;
  final String iconDownload;
  final String iconCheck;
  final String iconDots;
  final String iconNote;
  final String explicitStyle;
  final String explicitGlyph;
  final String explicitLetter;

  const _TrackListTheme({
    required this.textPrimary,
    required this.textMuted,
    required this.accent,
    required this.bgHover,
    required this.bgSurface,
    required this.skeletonDark,
    required this.decorLine,
    required this.borderRow,
    required this.borderLight,
    required this.overlay14,
    required this.sealColor,
    required this.paperBg,
    required this.radiusSm,
    required this.radiusSharp,
    required this.fontTitle,
    required this.fontBody,
    required this.fontFallback,
    required this.fontMono,
    required this.fontMonoBold,
    required this.iconFont,
    required this.iconFontFill,
    required this.iconDownload,
    required this.iconCheck,
    required this.iconDots,
    required this.iconNote,
    required this.explicitStyle,
    required this.explicitGlyph,
    required this.explicitLetter,
  });

  factory _TrackListTheme.fromMap(Map<dynamic, dynamic>? m) {
    final map = m ?? const <dynamic, dynamic>{};
    String? optStr(String key) {
      final v = map[key];
      return (v is String && v.isNotEmpty) ? v : null;
    }

    return _TrackListTheme(
      textPrimary: _parseHexColor(map["text_primary"], const Color(0xFFF2EDE4)),
      textMuted: _parseHexColor(map["text_muted"], const Color(0xFF848DA1)),
      accent: _parseHexColor(map["accent"], const Color(0xFF4F8BFF)),
      bgHover: _parseHexColor(map["bg_hover"], const Color(0xFF1E1E28)),
      bgSurface: _parseHexColor(map["bg_surface"], const Color(0xFF111118)),
      skeletonDark: _parseHexColor(map["skeleton_dark"], const Color(0xFF0E1016)),
      decorLine: _parseHexColor(map["decor_line"], const Color(0xFF3D4455)),
      borderRow: _parseHexColor(map["border_row"], const Color(0xFF252530)),
      borderLight: _parseHexColor(map["border_light"], const Color(0xFF3D4455)),
      overlay14: _parseHexColor(map["overlay_14"], const Color(0x14FFFFFF)),
      sealColor: _parseHexColor(map["seal_color"], const Color(0xFFD9443B)),
      paperBg: _parseHexColor(map["paper_bg"], const Color(0xFFE9E2D0)),
      radiusSm: _parseDouble(map["radius_sm"], 6.0),
      radiusSharp: _parseDouble(map["radius_sharp"], 3.0),
      fontTitle: optStr("font_title"),
      fontBody: optStr("font_body"),
      fontFallback: [
        if (optStr("font_cyrillic") != null) optStr("font_cyrillic")!,
        if (optStr("font_cjk") != null) optStr("font_cjk")!,
      ],
      fontMono: optStr("font_mono"),
      fontMonoBold: optStr("font_mono_bold"),
      iconFont: optStr("icon_font"),
      iconFontFill: optStr("icon_font_fill"),
      iconDownload: _parseString(map["icon_download"], "\uE20C"),
      iconCheck: _parseString(map["icon_check"], "\uE184"),
      iconDots: _parseString(map["icon_dots"], "\uE20A"),
      iconNote: _parseString(map["icon_note"], "\uE348"),
      explicitStyle: _parseString(map["explicit_style"], "hanko"),
      explicitGlyph: _parseString(map["explicit_glyph"], "禁"),
      explicitLetter: _parseString(map["explicit_letter"], "E"),
    );
  }
}

class NativeTrackListControl extends StatefulWidget {
  final Control control;

  const NativeTrackListControl({
    super.key,
    required this.control,
  });

  @override
  State<NativeTrackListControl> createState() => _NativeTrackListControlState();
}

class _NativeTrackListControlState extends State<NativeTrackListControl> {
  final ScrollController _scrollController = ScrollController();

  @override
  void initState() {
    super.initState();
    widget.control.addInvokeMethodListener(_invokeMethod);
  }

  @override
  void dispose() {
    widget.control.removeInvokeMethodListener(_invokeMethod);
    _scrollController.dispose();
    super.dispose();
  }

  Future<dynamic> _invokeMethod(String name, dynamic args) async {
    if (name == "scroll_to_top" && _scrollController.hasClients) {
      final animate = args is Map && args["animate"] == true;
      if (animate) {
        await _scrollController.animateTo(
          0.0,
          duration: const Duration(milliseconds: 180),
          curve: Curves.easeOut,
        );
      } else {
        _scrollController.jumpTo(0.0);
      }
      return true;
    }
    return null;
  }

  Set<String> _stringSet(String prop) {
    final raw = widget.control.get(prop);
    if (raw is! List || raw.isEmpty) return const <String>{};
    final out = <String>{};
    for (final item in raw) {
      if (item != null) out.add(item.toString());
    }
    return out;
  }

  @override
  Widget build(BuildContext context) {
    final ctrl = widget.control;
    final rawItems = ctrl.get("items");
    final List<dynamic> items = rawItems is List ? rawItems : const <dynamic>[];
    final rawTheme = ctrl.get("theme");
    final theme = _TrackListTheme.fromMap(rawTheme is Map ? rawTheme : null);
    final itemExtent =
        (ctrl.getDouble("item_extent", 64.0) ?? 64.0).clamp(40.0, 128.0);
    final cacheExtent =
        (ctrl.getDouble("cache_extent", 512.0) ?? 512.0).clamp(128.0, 2048.0);
    final bottomPadding =
        (ctrl.getDouble("bottom_padding", 0.0) ?? 0.0).clamp(0.0, 256.0);
    final selectionMode = ctrl.getBool("selection_mode", false) ?? false;
    final selectedIds = _stringSet("selected_ids");
    final downloadingIds = _stringSet("downloading_ids");
    final downloadedIds = _stringSet("downloaded_ids");
    final playingId = ctrl.getString("playing_id", "") ?? "";

    final headerWidget = ctrl.buildWidget("header");
    final subHeaderWidget = ctrl.buildWidget("sub_header");

    final slivers = <Widget>[];
    if (headerWidget != null) {
      slivers.add(SliverToBoxAdapter(child: headerWidget));
    }
    if (subHeaderWidget != null) {
      slivers.add(SliverToBoxAdapter(child: subHeaderWidget));
    }
    if (items.isNotEmpty) {
      slivers.add(
        SliverFixedExtentList(
          itemExtent: itemExtent,
          delegate: SliverChildBuilderDelegate(
            (BuildContext ctx, int index) {
              final raw = items[index];
              final map = raw is Map ? raw : const <dynamic, dynamic>{};
              final id = map["id"]?.toString() ?? index.toString();
              final title = map["t"]?.toString() ?? "";
              final artist = map["a"]?.toString() ?? "";
              final duration = map["d"]?.toString() ?? "";
              final isExplicit = map["e"] == true;
              final thumbFile = map["f"]?.toString() ?? "";
              final thumbUrl = map["u"]?.toString() ?? "";
              final hasFile = map["h"] == true || downloadedIds.contains(id);
              final isSelected = selectedIds.contains(id);
              final isDownloading = downloadingIds.contains(id);
              final isPlaying = playingId.isNotEmpty && playingId == id;

              return _NativeTrackRow(
                key: ValueKey<String>(id),
                index: index,
                id: id,
                title: title,
                artist: artist,
                duration: duration,
                isExplicit: isExplicit,
                thumbFile: thumbFile,
                thumbUrl: thumbUrl,
                hasFile: hasFile,
                isSelected: isSelected,
                isDownloading: isDownloading,
                isPlaying: isPlaying,
                selectionMode: selectionMode,
                theme: theme,
                onTap: () {
                  ctrl.triggerEvent("row_tap", {"index": index, "id": id});
                },
                onLongPress: (Offset globalPos) {
                  HapticFeedback.mediumImpact();
                  ctrl.triggerEvent("row_long_press", {
                    "index": index,
                    "id": id,
                    "x": globalPos.dx,
                    "y": globalPos.dy,
                  });
                },
                onAction: () {
                  ctrl.triggerEvent("row_action", {"index": index, "id": id});
                },
                onMenu: (Offset globalPos) {
                  ctrl.triggerEvent("row_menu", {
                    "index": index,
                    "id": id,
                    "x": globalPos.dx,
                    "y": globalPos.dy,
                  });
                },
              );
            },
            childCount: items.length,
            addAutomaticKeepAlives: false,
            addRepaintBoundaries: true,
            addSemanticIndexes: false,
          ),
        ),
      );
    }
    if (bottomPadding > 0) {
      slivers.add(SliverToBoxAdapter(child: SizedBox(height: bottomPadding)));
    }

    final scrollView = CustomScrollView(
      controller: _scrollController,
      cacheExtent: cacheExtent,
      physics: const AlwaysScrollableScrollPhysics(),
      slivers: slivers,
    );

    return LayoutControl(control: ctrl, child: scrollView);
  }
}

class _NativeTrackRow extends StatelessWidget {
  final int index;
  final String id;
  final String title;
  final String artist;
  final String duration;
  final bool isExplicit;
  final String thumbFile;
  final String thumbUrl;
  final bool hasFile;
  final bool isSelected;
  final bool isDownloading;
  final bool isPlaying;
  final bool selectionMode;
  final _TrackListTheme theme;
  final VoidCallback onTap;
  final void Function(Offset globalPos) onLongPress;
  final VoidCallback onAction;
  final void Function(Offset globalPos) onMenu;

  const _NativeTrackRow({
    super.key,
    required this.index,
    required this.id,
    required this.title,
    required this.artist,
    required this.duration,
    required this.isExplicit,
    required this.thumbFile,
    required this.thumbUrl,
    required this.hasFile,
    required this.isSelected,
    required this.isDownloading,
    required this.isPlaying,
    required this.selectionMode,
    required this.theme,
    required this.onTap,
    required this.onLongPress,
    required this.onAction,
    required this.onMenu,
  });

  Offset _centerOf(BuildContext ctx) {
    final box = ctx.findRenderObject();
    if (box is RenderBox && box.hasSize) {
      return box.localToGlobal(Offset(box.size.width / 2, box.size.height / 2));
    }
    return Offset.zero;
  }

  @override
  Widget build(BuildContext context) {
    final bgColor = isSelected ? theme.bgHover : Colors.transparent;
    final border = Border(
      left: BorderSide(
        width: 2.0,
        color: isSelected ? theme.accent : Colors.transparent,
      ),
      bottom: BorderSide(
        width: 1.0,
        color: theme.borderRow,
      ),
    );

    final titleStyle = TextStyle(
      fontSize: 13.0,
      fontWeight: FontWeight.w600,
      color: isPlaying ? theme.accent : theme.textPrimary,
      fontFamily: theme.fontTitle,
      fontFamilyFallback: theme.fontFallback,
      height: 1.2,
    );
    final artistStyle = TextStyle(
      fontSize: 11.0,
      color: theme.textMuted,
      fontFamily: theme.fontBody,
      fontFamilyFallback: theme.fontFallback,
      height: 1.2,
    );
    final durationStyle = TextStyle(
      fontSize: 11.0,
      color: theme.textMuted,
      fontFamily: theme.fontMono,
    );

    return DecoratedBox(
      decoration: BoxDecoration(
        color: bgColor,
        border: border,
      ),
      child: Material(
        type: MaterialType.transparency,
        child: Builder(
          builder: (rowCtx) => InkWell(
            splashColor: theme.overlay14,
            highlightColor: theme.overlay14,
            onTap: onTap,
            onLongPress: () => onLongPress(_centerOf(rowCtx)),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 8.0, vertical: 8.0),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  if (selectionMode) ...[
                    _SelectionCheck(
                      selected: isSelected,
                      theme: theme,
                    ),
                    const SizedBox(width: 8.0),
                  ],
                  _TrackThumbnail(
                    filePath: thumbFile,
                    remoteUrl: thumbUrl,
                    theme: theme,
                  ),
                  const SizedBox(width: 8.0),
                  Expanded(
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (isExplicit)
                          Row(
                            crossAxisAlignment: CrossAxisAlignment.center,
                            children: [
                              _ExplicitBadge(theme: theme),
                              const SizedBox(width: 4.0),
                              Expanded(
                                child: Text(
                                  title,
                                  style: titleStyle,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                ),
                              ),
                            ],
                          )
                        else
                          Text(
                            title,
                            style: titleStyle,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        const SizedBox(height: 1.0),
                        Text(
                          artist,
                          style: artistStyle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(width: 8.0),
                  SizedBox(
                    width: 40.0,
                    child: Align(
                      alignment: Alignment.centerRight,
                      child: Text(
                        duration,
                        style: durationStyle,
                        maxLines: 1,
                        softWrap: false,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8.0),
                  SizedBox(
                    width: 28.0,
                    height: 36.0,
                    child: InkResponse(
                      onTap: onAction,
                      radius: 18.0,
                      splashColor: theme.overlay14,
                      highlightColor: theme.overlay14,
                      child: Center(
                        child: isDownloading
                            ? SizedBox(
                                width: 16.0,
                                height: 16.0,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2.0,
                                  valueColor:
                                      AlwaysStoppedAnimation<Color>(theme.accent),
                                ),
                              )
                            : Text(
                                hasFile ? theme.iconCheck : theme.iconDownload,
                                style: TextStyle(
                                  fontFamily: hasFile
                                      ? (theme.iconFontFill ?? theme.iconFont)
                                      : theme.iconFont,
                                  fontSize: 16.0,
                                  color: hasFile ? theme.accent : theme.textMuted,
                                  height: 1.0,
                                ),
                              ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 8.0),
                  SizedBox(
                    width: 28.0,
                    height: 36.0,
                    child: Builder(
                      builder: (btnCtx) => InkResponse(
                        onTap: () {
                          final box = btnCtx.findRenderObject();
                          if (box is RenderBox && box.hasSize) {
                            final pos = box.localToGlobal(
                              Offset(box.size.width / 2, box.size.height),
                            );
                            onMenu(pos);
                          } else {
                            onMenu(Offset.zero);
                          }
                        },
                        radius: 18.0,
                        splashColor: theme.overlay14,
                        highlightColor: theme.overlay14,
                        child: Center(
                          child: Text(
                            theme.iconDots,
                            style: TextStyle(
                              fontFamily: theme.iconFont,
                              fontSize: 16.0,
                              color: theme.textMuted,
                              height: 1.0,
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class _SelectionCheck extends StatelessWidget {
  final bool selected;
  final _TrackListTheme theme;

  const _SelectionCheck({
    required this.selected,
    required this.theme,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 20.0,
      height: 20.0,
      decoration: BoxDecoration(
        color: selected ? theme.accent : theme.bgSurface,
        borderRadius: BorderRadius.circular(theme.radiusSharp),
        border: Border.all(
          width: 1.5,
          color: selected ? theme.accent : theme.decorLine,
        ),
      ),
      alignment: Alignment.center,
      child: selected
          ? Text(
              "✓",
              style: TextStyle(
                fontSize: 12.0,
                fontWeight: FontWeight.w700,
                color: theme.textPrimary,
                height: 1.0,
              ),
            )
          : null,
    );
  }
}

class _ExplicitBadge extends StatelessWidget {
  final _TrackListTheme theme;

  const _ExplicitBadge({required this.theme});

  @override
  Widget build(BuildContext context) {
    final isLetter = theme.explicitStyle == "letter";
    final box = Container(
      width: 15.0,
      height: 15.0,
      decoration: BoxDecoration(
        color: isLetter ? theme.bgSurface : theme.sealColor,
        borderRadius: BorderRadius.circular(theme.radiusSharp),
        border: isLetter
            ? Border.all(width: 0.8, color: theme.borderLight)
            : null,
      ),
      alignment: Alignment.center,
      child: Text(
        isLetter ? theme.explicitLetter : theme.explicitGlyph,
        style: TextStyle(
          fontSize: 9.0,
          fontWeight: FontWeight.w700,
          color: isLetter ? theme.textMuted : theme.paperBg,
          fontFamily: isLetter ? theme.fontMonoBold : theme.fontTitle,
          height: 1.0,
        ),
      ),
    );
    if (isLetter) return box;
    return Transform.rotate(angle: -0.05, child: box);
  }
}

class _TrackThumbnail extends StatelessWidget {
  final String filePath;
  final String remoteUrl;
  final _TrackListTheme theme;

  const _TrackThumbnail({
    required this.filePath,
    required this.remoteUrl,
    required this.theme,
  });

  Widget _placeholder() {
    return Container(
      width: 48.0,
      height: 48.0,
      color: theme.skeletonDark,
      alignment: Alignment.center,
      child: Text(
        theme.iconNote,
        style: TextStyle(
          fontFamily: theme.iconFont,
          fontSize: 16.0,
          color: theme.textMuted,
          height: 1.0,
        ),
      ),
    );
  }

  Widget _networkOrPlaceholder() {
    if (remoteUrl.startsWith("http://") || remoteUrl.startsWith("https://")) {
      return Image.network(
        remoteUrl,
        width: 48.0,
        height: 48.0,
        fit: BoxFit.cover,
        cacheWidth: 96,
        cacheHeight: 96,
        gaplessPlayback: true,
        filterQuality: FilterQuality.low,
        errorBuilder: (_, __, ___) => _placeholder(),
      );
    }
    return _placeholder();
  }

  @override
  Widget build(BuildContext context) {
    Widget img;
    if (filePath.isNotEmpty && !filePath.startsWith("content://")) {
      img = Image.file(
        File(filePath),
        width: 48.0,
        height: 48.0,
        fit: BoxFit.cover,
        cacheWidth: 96,
        cacheHeight: 96,
        gaplessPlayback: true,
        filterQuality: FilterQuality.low,
        errorBuilder: (_, __, ___) => _networkOrPlaceholder(),
      );
    } else {
      img = _networkOrPlaceholder();
    }

    return ClipRRect(
      borderRadius: BorderRadius.circular(theme.radiusSm),
      child: ColoredBox(
        color: theme.skeletonDark,
        child: SizedBox(
          width: 48.0,
          height: 48.0,
          child: img,
        ),
      ),
    );
  }
}
