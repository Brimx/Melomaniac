"""Selector de color propio: área saturación/brillo, tono y muestras sugeridas."""

from __future__ import annotations

import colorsys
from collections.abc import Callable, Sequence

import flet as ft

from ui.components.base import safe_update
from ui.theme import tokens as tk
from ui.theme.custom import normalize_hex

_THUMB = 18
_HUE_H = 14
_HUES = ("#FF0000", "#FFFF00", "#00FF00", "#00FFFF", "#0000FF", "#FF00FF", "#FF0000")


def _to_hex(h: float, s: float, v: float) -> str:
    return "#" + "".join(f"{round(c * 255):02X}" for c in colorsys.hsv_to_rgb(h, s, v))


class ColorField(ft.Column):
    """``on_change(hex)`` se llama al arrastrar, tocar o elegir una muestra."""

    def __init__(self, color: str, on_change: Callable[[str], None], *, width: int = 288, height: int = 150):
        super().__init__(spacing=tk.SPACE_3, tight=True, width=width)
        self._w, self._h = width, height
        self._on_change = on_change
        self._hsv = (0.0, 0.0, 0.0)

        self._area_thumb = self._make_thumb()
        self._hue_thumb = self._make_thumb()
        self._base = ft.Container(width=width, height=height)
        area = ft.GestureDetector(
            drag_interval=30,
            mouse_cursor=ft.MouseCursor.PRECISE,
            on_tap_down=self._pick_area,
            on_pan_start=self._pick_area,
            on_pan_update=self._pick_area,
            content=ft.Container(
                width=width,
                height=height,
                border_radius=tk.RADIUS_SM,
                border=ft.Border.all(1, tk.BORDER_CONTROL),
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                content=ft.Stack([
                    self._base,
                    self._shade(ft.Alignment.CENTER_LEFT, ft.Alignment.CENTER_RIGHT, "#FFFFFFFF", "#00FFFFFF"),
                    self._shade(ft.Alignment.TOP_CENTER, ft.Alignment.BOTTOM_CENTER, "#00000000", "#FF000000"),
                    self._area_thumb,
                ]),
            ),
        )
        hue = ft.GestureDetector(
            drag_interval=30,
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._pick_hue,
            on_pan_start=self._pick_hue,
            on_pan_update=self._pick_hue,
            content=ft.Container(
                width=width,
                height=tk.SPACE_6,
                content=ft.Stack([
                    ft.Container(
                        left=0, right=0, top=(tk.SPACE_6 - _HUE_H) / 2, height=_HUE_H,
                        border_radius=tk.RADIUS_SHARP,
                        border=ft.Border.all(1, tk.BORDER_CONTROL),
                        gradient=ft.LinearGradient(
                            begin=ft.Alignment.CENTER_LEFT, end=ft.Alignment.CENTER_RIGHT, colors=list(_HUES),
                        ),
                    ),
                    self._hue_thumb,
                ]),
            ),
        )
        self._samples = ft.Row(spacing=tk.SPACE_2, run_spacing=tk.SPACE_2, wrap=True)
        self.controls = [area, hue, self._samples]
        self.set_color(color, update=False)

    def _make_thumb(self) -> ft.Container:
        return ft.Container(
            width=_THUMB, height=_THUMB, border_radius=tk.RADIUS_PILL,
            border=ft.Border.all(2.5, "#FFFFFFFF"),
            shadow=ft.BoxShadow(blur_radius=4, color="#99000000"),
        )

    def _shade(self, begin, end, first: str, last: str) -> ft.Container:
        return ft.Container(
            width=self._w, height=self._h,
            gradient=ft.LinearGradient(begin=begin, end=end, colors=[first, last]),
        )

    @property
    def color(self) -> str:
        return _to_hex(*self._hsv)

    def set_samples(self, colors: Sequence[str]) -> None:
        self._samples.controls = [
            ft.Container(
                width=26, height=26, bgcolor=c, tooltip=c, ink=True,
                border_radius=tk.RADIUS_SHARP, border=ft.Border.all(1, tk.BORDER_CONTROL),
                on_click=lambda _e, value=c: self._emit(value),
            )
            for c in dict.fromkeys(colors)
        ]

    def set_color(self, color: str, *, update: bool = True) -> None:
        value = normalize_hex(color)
        if value is None:
            return
        h, s, v = colorsys.rgb_to_hsv(*(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5)))
        # Grises y negro no tienen tono: se conserva el que había en la barra.
        self._hsv = (h if s and v else self._hsv[0], s, v)
        self._paint(update)

    def _paint(self, update: bool = True) -> None:
        h, s, v = self._hsv
        self._base.bgcolor = _to_hex(h, 1, 1)
        self._area_thumb.left = s * (self._w - _THUMB)
        self._area_thumb.top = (1 - v) * (self._h - _THUMB)
        self._area_thumb.bgcolor = self.color
        self._hue_thumb.left = h * (self._w - _THUMB)
        self._hue_thumb.top = (tk.SPACE_6 - _THUMB) / 2
        self._hue_thumb.bgcolor = _to_hex(h, 1, 1)
        if update:
            safe_update(self)

    def _emit(self, color: str) -> None:
        self.set_color(color)
        self._on_change(self.color)

    @staticmethod
    def _ratio(position: float, size: float) -> float:
        return max(0.0, min(1.0, (position - _THUMB / 2) / (size - _THUMB)))

    def _pick_area(self, e) -> None:
        pos = e.local_position
        self._hsv = (self._hsv[0], self._ratio(pos.x, self._w), 1 - self._ratio(pos.y, self._h))
        self._paint()
        self._on_change(self.color)

    def _pick_hue(self, e) -> None:
        # 1.0 y 0.0 son el mismo rojo: se evita para que el tirador no salte al inicio.
        self._hsv = (min(0.999, self._ratio(e.local_position.x, self._w)), *self._hsv[1:])
        self._paint()
        self._on_change(self.color)
