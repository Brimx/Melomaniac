"""Miniaturas dibujadas para elegir opciones de apariencia sin depender del texto."""

from __future__ import annotations

from collections.abc import Callable
from types import SimpleNamespace

import flet as ft

from ui.components.surfaces import texture_decoration
from ui.components.widgets import app_text, explicit_badge, safe_update
from ui.theme import tokens as tk
from ui.theme.fonts import FONT_TEXT

_W, _H = 104, 64


def _box(color: str, radius: float = 2, **kw) -> ft.Container:
    return ft.Container(bgcolor=color, border_radius=radius, **kw)


def _app_sketch(*, floating=False, glass=False, overlay=None) -> list[ft.Control]:
    """Mini ventana: rail, filas, barra del reproductor y, si se pide, panel derecho."""
    gap = 4 if floating else 0
    radius = 4 if floating else 0
    bar_fill = ft.Colors.with_opacity(0.45, tk.ACCENT) if glass else tk.ACCENT_DIM
    panel_w = 30 if overlay is not None else 0
    rows_w = _W - 26 - (panel_w if overlay is False else 0)
    layers: list[ft.Control] = [
        _box(tk.BG_DEEP, 0, left=0, top=0, width=_W, height=_H),
        _box(tk.BORDER_MUTED, radius, left=gap, top=gap, width=12, height=_H - 2 * gap - (14 if floating else 0)),
    ]
    # Las filas llegan hasta abajo cuando algo va superpuesto: se ven por detrás.
    for i in range(6 if (floating or glass) else 4):
        layers.append(_box(tk.BORDER_LIGHT, 1, left=20, top=8 + i * 10, width=rows_w - 4, height=4))
    if overlay is not None:
        layers.append(_box(
            ft.Colors.with_opacity(0.85, tk.BG_HOVER), radius,
            left=_W - panel_w - gap, top=gap, width=panel_w, height=_H - 14 - 2 * gap,
            border=ft.Border.all(1, tk.ACCENT),
        ))
    layers.append(_box(bar_fill, radius, left=gap, bottom=gap, width=_W - 2 * gap, height=12))
    return layers


def _track_sketch(style: str) -> list[ft.Control]:
    """Dos filas de canción con la etiqueta real junto al título."""
    layers: list[ft.Control] = [_box(tk.BG_DEEP, 0, left=0, top=0, width=_W, height=_H)]
    for top in (10, 38):
        badge = explicit_badge(style=style)
        badge.left, badge.top = 30, top - 1
        layers += [
            _box(tk.BG_HOVER, tk.RADIUS_ART, left=8, top=top, width=16, height=16),
            badge,
            _box(tk.TEXT_PRIMARY, 1, left=49, top=top + 2, width=44, height=4),
            _box(tk.TEXT_DIM, 1, left=30, top=top + 17, width=36, height=3),
        ]
    return layers


def _sketch(kind: str, value) -> list[ft.Control]:
    if kind == "radius":
        sharp = tk.resolve_radius_values(value)[0]
        # Radios reales, sin escalar: exagerarlos hacía redondo al preset recto.
        return [
            _box(tk.BG_DEEP, 0, left=0, top=0, width=_W, height=_H),
            _box(tk.BG_SURFACE, sharp, left=12, top=8, width=80, height=28,
                 border=ft.Border.all(1.5, tk.BORDER_CONTROL)),
            _box(tk.ACCENT, sharp, left=12, top=40, width=46, height=18),
        ]
    if kind == "surface":
        return _app_sketch(floating=value == "floating")
    if kind == "glass":
        return _app_sketch(floating=True, glass=bool(value))
    if kind == "texture":
        return [ft.Container(
            left=0, top=0, width=_W, height=_H, bgcolor=tk.BG_DEEP,
            image=None if value == "none" else texture_decoration(str(value), 0.9),
        )]
    if kind == "dock":
        joined = bool(value)
        base = [_box(tk.BG_DEEP, 0, left=0, top=0, width=_W, height=_H)]
        base += [_box(tk.BORDER_LIGHT, 1, left=10, top=8 + i * 9, width=84, height=4) for i in range(6)]
        if joined:
            base.append(_box(tk.ACCENT_DIM, 4, left=6, bottom=5, width=_W - 12, height=30))
            base.append(_box(tk.ACCENT, 0, left=6, bottom=19, width=_W - 12, height=1))
        else:
            base += [_box(tk.ACCENT_DIM, 4, left=6, bottom=b, width=_W - 12, height=13) for b in (5, 22)]
        return base
    if kind == "badge":
        return _track_sketch(str(value))
    return _app_sketch(overlay=bool(value))


class OptionPreviews(ft.Row):
    """Fila de miniaturas seleccionables; ``value`` es la opción activa."""

    def __init__(self, kind: str, options: list[tuple[object, str]], value, on_change: Callable | None):
        super().__init__(spacing=tk.SPACE_3, run_spacing=tk.SPACE_2, wrap=True)
        self.value = value
        self._frames: dict[object, tuple[ft.Container, ft.Text]] = {}
        self._on_pick = on_change
        for key, label in options:
            frame = ft.Container(
                content=ft.Stack(_sketch(kind, key), width=_W, height=_H),
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
                border_radius=tk.RADIUS_SHARP,
            )
            text = app_text(label, size=tk.FS_META, color=tk.TEXT_MUTED, font_family=FONT_TEXT)
            self._frames[key] = (frame, text)
            self.controls.append(ft.Container(
                ink=True,
                tooltip=label,
                border_radius=tk.RADIUS_SHARP,
                on_click=lambda _e, k=key: self.pick(k),
                content=ft.Column([frame, text], spacing=tk.SPACE_1, tight=True,
                                  horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            ))
        self._paint()

    def _paint(self) -> None:
        for key, (frame, text) in self._frames.items():
            selected = key == self.value
            frame.border = ft.Border.all(2 if selected else 1, tk.ACCENT if selected else tk.BORDER_MUTED)
            text.color = tk.TEXT_PRIMARY if selected else tk.TEXT_MUTED

    def pick(self, key) -> None:
        if key == self.value or self.disabled:
            return
        self.value = key
        self._paint()
        safe_update(self)
        if self._on_pick is not None:
            self._on_pick(SimpleNamespace(control=self))
