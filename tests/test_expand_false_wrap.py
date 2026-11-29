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


if __name__ == "__main__":
    unittest.main()
