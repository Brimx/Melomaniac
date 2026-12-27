"""Genera las teselas de fondo (patrones japoneses tradicionales) en ``resources/``.

Seigaiha ya existe como imagen; aquí se dibujan las demás con el mismo color.
Uso: ``python scripts/make_textures.py``
"""

from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw

RESOURCES = Path(__file__).resolve().parents[1] / "resources"
INK = (100, 120, 145)
LINE_ALPHA = 130
SCALE = 6  # supermuestreo para suavizar los bordes


def _render(width: int, height: int, period: tuple[float, float], draw_cell) -> Image.Image:
    """Dibuja celdas periódicas alrededor de la tesela para que case sin costura."""
    image = Image.new("RGBA", (width * SCALE, height * SCALE), (*INK, 0))
    draw = ImageDraw.Draw(image)
    sx, sy = width / period[0] * SCALE, height / period[1] * SCALE

    for i in range(-2, 3):
        for j in range(-2, 3):
            def point(x, y, i=i, j=j):
                return ((x + i * period[0]) * sx, (y + j * period[1]) * sy)

            draw_cell(draw, point)
    return image.resize((width, height), Image.LANCZOS)


def _line(draw, points, alpha=LINE_ALPHA, width=1.0):
    draw.line(points, fill=(*INK, alpha), width=round(width * SCALE), joint="curve")


def _triangles(side: float):
    """Los cuatro triángulos equiláteros que cubren una celda periódica."""
    h = side * math.sqrt(3) / 2
    half = side / 2
    return [
        ((0, 0), (side, 0), (half, h)),
        ((-half, h), (0, 0), (half, h)),
        ((0, 2 * h), (side, 2 * h), (half, h)),
        ((half, h), (side + half, h), (side, 2 * h)),
    ], (side, 2 * h)


def asanoha() -> Image.Image:
    """Hoja de cáñamo: cada triángulo, con sus vértices unidos al centro."""
    tris, period = _triangles(36)

    def cell(draw, point):
        for tri in tris:
            cx = sum(p[0] for p in tri) / 3
            cy = sum(p[1] for p in tri) / 3
            _line(draw, [point(*p) for p in (*tri, tri[0])])
            for vertex in tri:
                _line(draw, [point(*vertex), point(cx, cy)])

    return _render(36, 62, period, cell)


def uroko() -> Image.Image:
    """Escamas: triángulos alternos rellenos."""
    tris, period = _triangles(24)

    def cell(draw, point):
        for tri in (tris[0], tris[3]):
            draw.polygon([point(*p) for p in tri], fill=(*INK, 75))

    return _render(24, 42, period, cell)


def kikko() -> Image.Image:
    """Caparazón: panal de hexágonos."""
    r = 16.0
    w = math.sqrt(3) * r

    def hexagon(cx, cy):
        return [
            (cx + r * math.cos(math.radians(60 * k - 90)), cy + r * math.sin(math.radians(60 * k - 90)))
            for k in range(7)
        ]

    def cell(draw, point):
        for cx, cy in ((0, 0), (w / 2, 1.5 * r)):
            _line(draw, [point(*p) for p in hexagon(cx, cy)])

    return _render(28, 48, (w, 3 * r), cell)


def tatewaku() -> Image.Image:
    """Vapor ascendente: líneas onduladas verticales, enfrentadas de dos en dos."""
    width, height = 40.0, 64.0

    def cell(draw, point):
        for base, sign in ((10, 1), (30, -1)):
            _line(draw, [
                point(base + sign * 6 * math.sin(2 * math.pi * y / height), y)
                for y in range(0, int(height) + 1, 2)
            ], width=1.2)

    return _render(40, 64, (width, height), cell)


PATTERNS = {"asanoha": asanoha, "kikko": kikko, "uroko": uroko, "tatewaku": tatewaku}


if __name__ == "__main__":
    for name, make in PATTERNS.items():
        make().save(RESOURCES / f"{name}.png", optimize=True)
        print(name)
