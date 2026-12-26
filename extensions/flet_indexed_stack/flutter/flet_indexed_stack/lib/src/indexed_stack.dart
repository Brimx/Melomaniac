import 'package:flet/flet.dart';
import 'package:flutter/widgets.dart';

class IndexedStackControl extends StatelessWidget {
  final Control control;

  const IndexedStackControl({
    super.key,
    required this.control,
  });

  @override
  Widget build(BuildContext context) {
    final children = control.buildWidgets("controls", visibleOnly: false);
    final rawIndex = control.getInt("index", 0) ?? 0;
    final int? index = children.isEmpty
        ? null
        : rawIndex.clamp(0, children.length - 1).toInt();
    final stack = IndexedStack(
      index: index,
      alignment:
          control.getAlignment("alignment") ?? AlignmentDirectional.topStart,
      clipBehavior: control.getClipBehavior("clip_behavior", Clip.hardEdge)!,
      sizing: control.getStackFit("fit", StackFit.expand)!,
      children: children,
    );
    return LayoutControl(control: control, child: stack);
  }
}
