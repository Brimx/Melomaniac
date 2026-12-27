import 'dart:convert';
import 'dart:io';
import 'package:flet/flet.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flet_track_list/src/track_list.dart';

class FakeBackend extends ChangeNotifier implements FletBackend {
  final events = <List<dynamic>>[];
  @override
  void triggerControlEvent(Control control, String eventName, [dynamic eventData]) => events.add([eventName, eventData]);
  @override
  dynamic noSuchMethod(Invocation i) => null;
}

void main() {
  // El JSON es el contrato con tests/test_e2e_track_lists.py, que lo reproduce en Python.
  testWidgets('los gestos emiten los eventos que espera Python', (t) async {
    t.view.physicalSize = const Size(400, 800); t.view.devicePixelRatio = 1;
    final vib = <dynamic>[];
    t.binding.defaultBinaryMessenger.setMockMethodCallHandler(const MethodChannel('com.brimx.media3/audio'), (c) async { vib.add(c.arguments['kind']); return true; });
    final b = FakeBackend();
    final c = Control(id: 7, type: 'NativeTrackList', backend: b, properties: {
      'items': [for (var i = 0; i < 300; i++) {'id': '${1000 + i}', 't': 'Cancion $i', 'a': 'Artista', 'd': '3:20', 'e': false, 'f': '', 'u': '', 'h': false}],
      'theme': <String, dynamic>{}, 'item_extent': 64.0, 'swipe_enabled': true, 'haptics_enabled': true, 'sticky_threshold': 190.0, 'bottom_padding': 100.0,
      for (final e in ['row_tap', 'row_long_press', 'row_action', 'row_menu', 'row_swipe', 'scroll_past']) 'on_$e': true,
    });
    await t.pumpWidget(MaterialApp(home: Scaffold(body: SizedBox(width: 400, height: 800, child: NativeTrackListControl(key: const ValueKey('x'), control: c)))));
    await t.pumpAndSettle();
    await t.tapAt(const Offset(180, 96)); await t.pumpAndSettle();
    await t.longPressAt(const Offset(180, 160)); await t.pumpAndSettle();
    for (final x in [385.0, 372.0, 340.0]) { await t.tapAt(Offset(x, 32)); await t.pumpAndSettle(); }
    await t.timedDragFrom(const Offset(120, 224), const Offset(130, 0), const Duration(milliseconds: 300)); await t.pumpAndSettle();
    await t.timedDragFrom(const Offset(300, 224), const Offset(-130, 0), const Duration(milliseconds: 300)); await t.pumpAndSettle();
    await t.dragFrom(const Offset(180, 600), const Offset(0, -400)); await t.pumpAndSettle();
    final sc = t.state<ScrollableState>(find.byType(Scrollable).first);
    final before = sc.position.pixels;
    final y = before / sc.position.maxScrollExtent * 752 + 24;
    final g = await t.startGesture(Offset(397, y)); await t.pump(const Duration(milliseconds: 700)); await g.moveBy(const Offset(0, 300)); await t.pump(); await g.up(); await t.pumpAndSettle();
    final after = sc.position.pixels;
    sc.position.jumpTo(0); await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(after, greaterThan(before + 1000), reason: 'la barra debe poder arrastrarse');
    expect(vib, ['medium', 'selection', 'selection']);
    final events = <String>[];
    for (final e in b.events) {
      expect(e[1], isA<String>(), reason: 'Flet descarta las claves de un mapa');
      final line = jsonEncode(e);
      if (!events.contains(line)) events.add(line);
    }
    final contract = File('../../../../tests/fixtures/native_track_list_events.json');
    expect(events, [for (final e in jsonDecode(contract.readAsStringSync())) jsonEncode(e)]);
  });
}
