"""Control Flet IndexedStack respaldado por el IndexedStack nativo de Flutter."""

from dataclasses import field
from typing import Optional

import flet as ft


@ft.control("IndexedStack")
class IndexedStack(ft.LayoutControl):
    """Mantiene hijos montados en Flutter (Offstage + TickerMode) y muestra solo ``index``."""

    controls: list[ft.Control] = field(default_factory=list)
    index: int = 0
    clip_behavior: ft.ClipBehavior = ft.ClipBehavior.HARD_EDGE
    alignment: Optional[ft.Alignment] = None
    fit: ft.StackFit = ft.StackFit.EXPAND

    def init(self):
        super().init()
        self._internals["host_positioned"] = True
