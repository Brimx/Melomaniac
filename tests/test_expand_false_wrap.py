"""Regresión Flet 1.1.2: invariantes de layout que evitan ErrorWidget gris/blanco.

En Flutter/Flet 1.1.2 los siguientes patrones disparan aserciones de layout y
sustituyen toda la vista/sección por un ErrorWidget gris (`#B5B5B5`):
1. Cualquier hijo con `expand != None` (incluido `expand=False`) dentro de un
   `Row(wrap=True)` o `Column(wrap=True)` (`Wrap` no admite `Expanded`).
2. Cualquier hijo con `expand != None` dentro de un `Column(scroll=...)` o
   `Row(scroll=...)` o de un `Column` sin altura acotada bajo
   `AlertDialog(scrollable=True)` (eje de scroll con restricción infinita).
3. Pasar `expand=False` literal en vez de `None`.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import flet as ft


def _max_border_radius(br: object) -> float:
    if br is None:
        return 0.0
    if isinstance(br, (int, float)):
        return float(br)
    vals = [
        float(getattr(br, attr, 0.0) or 0.0)
        for attr in ("top_left", "top_right", "bottom_left", "bottom_right")
        if isinstance(getattr(br, attr, None), (int, float))
    ]
    return max(vals) if vals else 0.0


def _border_breaks_rounded_box(border: object, br: object) -> bool:
    """Detecta bordes incompatibles con border_radius en Flutter BoxDecoration.

    - Borde parcial (ej. ``ft.Border.only(top=...)``: algún lado con width == 0 y otro > 0)
      con cualquier ``border_radius > 0``.
    - Borde no uniforme en presets redondeados (``border_radius > 3``).
    """
    max_r = _max_border_radius(br)
    if max_r <= 0.0 or not isinstance(border, ft.Border):
        return False
    sides = (
        getattr(border, "top", None),
        getattr(border, "right", None),
        getattr(border, "bottom", None),
        getattr(border, "left", None),
    )
    normalized = []
    widths = []
    for s in sides:
        if s is None:
            normalized.append((0.0, None))
            widths.append(0.0)
        else:
            w = float(getattr(s, "width", 0.0) or 0.0)
            c = getattr(s, "color", None) if w > 0.0 else None
            normalized.append((w, c))
            widths.append(w)
    if len(set(normalized)) <= 1:
        return False
    has_zero_side = any(w <= 0.0 for w in widths)
    has_pos_side = any(w > 0.0 for w in widths)
    if has_zero_side and has_pos_side:
        return True
    return max_r > 3.0


def find_flutter_layout_traps(
    root: ft.Control | None,
    *,
    label: str = "root",
    in_scrollable_dialog: bool = False,
) -> list[str]:
    """Recorre un árbol Flet real y devuelve trampas de layout que rompen Flutter."""
    issues: list[str] = []
    seen: set[int] = set()

    def _walk(
        node: object,
        path: str,
        *,
        parent_wrap: bool = False,
        parent_scroll_axis: str | None = None,
        unbounded_v: bool = False,
    ) -> None:
        if node is None:
            return
        nid = id(node)
        if nid in seen:
            return
        seen.add(nid)

        cls_name = type(node).__name__
        exp = getattr(node, "expand", None)

        if exp is False:
            issues.append(f"{path} ({cls_name}): expand=False literal (usar None)")
        if parent_wrap and exp is not None:
            issues.append(f"{path} ({cls_name}): expand={exp!r} dentro de Wrap")
        if parent_scroll_axis is not None and exp is not None:
            issues.append(f"{path} ({cls_name}): expand={exp!r} dentro de {parent_scroll_axis} con scroll")
        if unbounded_v and exp is not None and parent_scroll_axis is None and not parent_wrap:
            issues.append(f"{path} ({cls_name}): expand={exp!r} en Column con altura no acotada")
        if _border_breaks_rounded_box(getattr(node, "border", None), getattr(node, "border_radius", None)):
            issues.append(
                f"{path} ({cls_name}): Border no uniforme con border_radius > 0 (rompe BoxDecoration en Flutter)"
            )

        has_fixed_h = isinstance(getattr(node, "height", None), (int, float))
        is_row = isinstance(node, ft.Row)
        is_col = isinstance(node, ft.Column)
        is_wrap = (is_row or is_col) and bool(getattr(node, "wrap", False))
        scroll_val = getattr(node, "scroll", None)
        has_scroll = scroll_val not in (None, False)

        child_scroll_axis: str | None = None
        if is_row and has_scroll:
            child_scroll_axis = "Row"
        elif is_col and has_scroll:
            child_scroll_axis = "Column"

        # Dentro de un Column scrollable o AlertDialog(scrollable=True), los Column
        # descendientes sin altura fija heredan altura infinita en el eje vertical.
        next_unbounded_v = False if has_fixed_h else (unbounded_v or (is_col and has_scroll))

        inner = getattr(node, "content", None)
        if inner is not None and isinstance(inner, ft.Control):
            _walk(
                inner,
                f"{path}.content",
                parent_wrap=False,
                parent_scroll_axis=None,
                unbounded_v=next_unbounded_v,
            )

        controls = getattr(node, "controls", None)
        if isinstance(controls, (list, tuple)):
            for idx, child in enumerate(controls):
                if isinstance(child, ft.Control):
                    _walk(
                        child,
                        f"{path}[{idx}]",
                        parent_wrap=is_wrap,
                        parent_scroll_axis=child_scroll_axis,
                        unbounded_v=next_unbounded_v if is_col else False,
                    )

    if isinstance(root, ft.AlertDialog):
        _walk(
            root.content,
            f"{label}.content",
            unbounded_v=bool(getattr(root, "scrollable", False)),
        )
    else:
        _walk(root, label, unbounded_v=in_scrollable_dialog)
    return issues


_CHECK = r"""
import flet as ft

from ui.components.widgets import (
    app_segmented_toggle,
    app_text_field,
    focus_ring_container,
)
from ui.components.fields import platform_select

seg = app_segmented_toggle([("a", "A"), ("b", "B")], "a", expand=False)
assert seg.expand is None, f"toggle raíz expand={seg.expand!r}"
for item, _ in seg._item_controls.values():
    assert item.expand is None, f"segmento expand={item.expand!r}"

seg_exp = app_segmented_toggle([("a", "A")], "a", expand=True)
assert seg_exp.expand is True, seg_exp.expand
for item, _ in seg_exp._item_controls.values():
    assert item.expand is True, item.expand

tf = app_text_field(label="x")
assert tf.expand is None, f"textfield expand={tf.expand!r}"
assert app_text_field(label="x", expand=True).expand is True

ring = focus_ring_container(ft.Text("x"))
assert ring.expand is None, f"focus ring expand={ring.expand!r}"
assert focus_ring_container(ft.Text("x"), expand=True).expand is True

ps = platform_select([("yt", "YouTube Music", "A")], "yt", lambda _v: None)
ps_txt = ps.content.content.controls[2]
assert ps_txt.expand is None, f"platform_select expand={ps_txt.expand!r}"
"""


class TestExpandNoneInsteadOfFalse(unittest.TestCase):
    def test_helpers_do_not_send_expand_false(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-c", _CHECK],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            msg=f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )

    def test_no_literal_expand_false_in_ui(self) -> None:
        """Ningún control en ui/ debe pasar `expand=False` literal (usar None u omitir)."""
        offenders: list[str] = []
        for py_file in sorted(Path("ui").rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    fn = node.func
                    name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
                    # Helpers propios que aceptan expand: bool y lo normalizan a None
                    if name in {
                        "app_segmented_toggle",
                        "app_text_field",
                        "focus_ring_container",
                        "platform_select",
                        "build_catalog_card",
                        "NeoVolumeFader",
                    }:
                        continue
                    for kw in node.keywords:
                        if kw.arg == "expand" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                            offenders.append(f"{py_file}:{kw.lineno} ({name}(..., expand=False))")
        self.assertEqual(offenders, [], msg="Controles con expand=False literal:\n" + "\n".join(offenders))

    def test_no_expanded_child_inside_row_wrap_in_ui(self) -> None:
        """Ningún Row(wrap=True) en ui/ puede contener hijos con expand=... (rompe Flutter Wrap)."""
        offenders: list[str] = []
        for py_file in sorted(Path("ui").rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            wrap_vars: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
                    fn = node.value.func
                    name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
                    if name == "Row" and any(
                        kw.arg == "wrap" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                        for kw in node.value.keywords
                    ):
                        for tgt in node.targets:
                            if isinstance(tgt, ast.Name):
                                wrap_vars.add(tgt.id)
                if isinstance(node, ast.Call):
                    fn = node.func
                    name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
                    if name == "Row" and any(
                        kw.arg == "wrap" and isinstance(kw.value, ast.Constant) and kw.value.value is True
                        for kw in node.keywords
                    ):
                        ctrl_kw = next((kw.value for kw in node.keywords if kw.arg == "controls"), None)
                        if isinstance(ctrl_kw, ast.List):
                            for elt in ctrl_kw.elts:
                                if isinstance(elt, ast.Call) and any(kw.arg == "expand" for kw in elt.keywords):
                                    offenders.append(f"{py_file}:{elt.lineno} (hijo expand en Row(wrap=True))")
            if wrap_vars:
                for node in ast.walk(tree):
                    if isinstance(node, ast.Assign):
                        for tgt in node.targets:
                            if (
                                isinstance(tgt, ast.Attribute)
                                and tgt.attr == "controls"
                                and isinstance(tgt.value, ast.Name)
                                and tgt.value.id in wrap_vars
                                and isinstance(node.value, ast.List)
                            ):
                                for elt in node.value.elts:
                                    if isinstance(elt, ast.Call) and any(kw.arg == "expand" for kw in elt.keywords):
                                        offenders.append(f"{py_file}:{elt.lineno} (expand en {tgt.value.id}.controls)")
        self.assertEqual(offenders, [], msg="Controles con expand dentro de Row(wrap=True):\n" + "\n".join(offenders))

    def _fake_page(self, *, width: int, height: int, platform: str) -> MagicMock:
        page = MagicMock()
        page.width = width
        page.height = height
        page.window = SimpleNamespace(width=width, height=height)
        page.platform = platform
        page.overlay = []
        page.services = []
        page.controls = []
        page.update = MagicMock()
        page.show_dialog = MagicMock()
        page.run_task = MagicMock()
        return page

    def test_runtime_config_sections_have_no_layout_traps(self) -> None:
        """Todas las secciones de ConfigView (escritorio y compacto) pasan invariantes Flutter."""
        from ui.views.config_sections import CONFIG_SECTIONS
        from ui.views.config_view import ConfigView

        all_issues: list[str] = []
        for mode, w, h, plat in (("desktop", 1280, 800, "windows"), ("compact", 390, 844, "android")):
            page = self._fake_page(width=w, height=h, platform=plat)
            with patch("ui.views.config_connections._schedule_probe", lambda _self: None):
                view = ConfigView(page)
                for sec_id, *_ in CONFIG_SECTIONS:
                    view.select_section(sec_id, update=False)
                    all_issues.extend(
                        find_flutter_layout_traps(view, label=f"ConfigView[{mode}:{sec_id}]")
                    )
        self.assertEqual(all_issues, [], msg="Trampas de layout Flutter en ConfigView:\n" + "\n".join(all_issues))

    def test_runtime_extension_dialogs_have_no_layout_traps(self) -> None:
        """Los diálogos scrollable de extensiones no meten controles expand=True en Column vertical."""
        from ui.views.config_extensions import (
            open_add_extension_dialog,
            open_extension_credentials_dialog,
            open_personal_server_dialog,
        )

        page = self._fake_page(width=1280, height=800, platform="windows")
        shown: list[ft.AlertDialog] = []
        page.show_dialog.side_effect = shown.append
        view_stub = SimpleNamespace(_page_ref=page, _picker=ft.FilePicker())
        ext_stub = SimpleNamespace(
            id="ext_test",
            name="Test Ext",
            protocol="opensubsonic",
            endpoints=("https://example.invalid",),
            user_fields=(
                {"key": "username", "label": "User", "secret": False},
                {"key": "password", "label": "Pass", "secret": True},
            ),
        )

        open_personal_server_dialog(view_stub)
        open_add_extension_dialog(view_stub)
        open_extension_credentials_dialog(view_stub, ext_stub)

        self.assertEqual(len(shown), 3)
        all_issues: list[str] = []
        for idx, dlg in enumerate(shown):
            all_issues.extend(find_flutter_layout_traps(dlg, label=f"ExtensionDialog[{idx}]"))
        self.assertEqual(all_issues, [], msg="Trampas de layout Flutter en diálogos:\n" + "\n".join(all_issues))

    def test_runtime_gestion_sidebar_and_header_have_no_layout_traps(self) -> None:
        """Sidebar y cabecera de Gestión (escritorio y compacto) pasan invariantes Flutter."""
        from core.state import AppState
        from ui.shell.main_layout import LayoutController
        from ui.shell.sidebar import build_sidebar

        all_issues: list[str] = []
        for mode, w, h, plat in (("desktop", 1280, 800, "windows"), ("compact", 390, 844, "android")):
            page = self._fake_page(width=w, height=h, platform=plat)
            ui_stub = MagicMock()
            ui_stub.page = page
            ui_stub.state = AppState(service=None)
            ui_stub._catalog_open = False
            ui_stub._telemetry = None
            ui_stub._make_order_segmented = lambda current, on_change=None: ft.Container()
            build_sidebar(ui_stub)
            all_issues.extend(find_flutter_layout_traps(ui_stub._sidebar, label=f"Sidebar[{mode}]"))
            lc = LayoutController(ui_stub)
            hdr = lc._build_content_header()
            all_issues.extend(find_flutter_layout_traps(hdr, label=f"GestionHeader[{mode}]"))

        self.assertEqual(all_issues, [], msg="Trampas de layout Flutter en Gestión:\n" + "\n".join(all_issues))


if __name__ == "__main__":
    unittest.main()
