"""Regresión Flet 1.1.2: `expand=False` rompe el layout dentro de un Wrap.

Ese fallo dejaba la vista de Gestión en gris (ErrorWidget de Flutter) al mostrar
el selector Lista|Doble|Preview, que vive en un `Row(wrap=True)`. Los helpers
deben enviar `None` cuando no hay expansión real.
"""

from __future__ import annotations

import subprocess
import sys
import unittest


_CHECK = r"""
import flet as ft

from ui.components.widgets import (
    app_segmented_toggle,
    app_text_field,
    focus_ring_container,
)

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

    def test_no_expanded_child_inside_row_wrap_in_ui(self) -> None:
        """Ningún Row(wrap=True) en ui/ puede contener hijos con expand=... (rompe Flutter Wrap)."""
        import ast
        from pathlib import Path

        offenders: list[str] = []
        for py_file in sorted(Path("ui").rglob("*.py")):
            tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=str(py_file))
            # 1) Hijos directos en Row(..., wrap=True, controls=[...])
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
            # 2) Asignaciones posteriores a <wrap_var>.controls = [...]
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


if __name__ == "__main__":
    unittest.main()
