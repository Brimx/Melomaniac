"""ui/player/bar_layout.py — Construcción visual de secciones de PlayerBar."""

from __future__ import annotations

import asyncio
import io
import math
import time
from functools import lru_cache
from types import SimpleNamespace
from typing import Callable

import flet as ft
import flet.canvas as cv

from core.i18n import t
from ui.components.song_row import _thumb_content_for
from ui.components.widgets import app_text, explicit_badge, is_mounted, safe_update
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_DIM,
    ACCENT_HALO,
    ACCENT_HOVER,
    BG_DEEP,
    BG_HOVER,
    BG_INPUT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_LIGHT,
    BORDER_MUTED,
    FS_META,
    MOTION_DISC_SPAN_MS,
    MOTION_DISC_SPIN_TURNS,
    MOTION_DISC_STOP_MS,
    MOTION_HOVER_MS,
    MOTION_PANEL_MS,
    OVERLAY_08,
    PLAYER_BAR_TOOLS_MAX_W,
    PLAYER_CENTER_MAX_W,
    PLAYER_PROGRESS_ANIM_MS,
    PLAYER_PROGRESS_H,
    PLAYER_THUMB_SIZE,
    FADER_HIT_H,
    FADER_KNOB_H,
    FADER_KNOB_W,
    FADER_TRACK_H,
    RADIUS_NONE,
    RADIUS_PILL,
    RADIUS_SHARP,
    SIDEBAR_BG,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


def _arc_shape(
    center: float,
    radius: float,
    start_deg: float,
    sweep_deg: float,
    color: str,
    stroke_width: float,
) -> cv.Arc:
    """Construye un arco concéntrico alrededor de ``center``."""
    return cv.Arc(
        x=center - radius,
        y=center - radius,
        width=radius * 2.0,
        height=radius * 2.0,
        start_angle=math.radians(start_deg),
        sweep_angle=math.radians(sweep_deg),
        use_center=False,
        paint=ft.Paint(
            color=color,
            stroke_width=stroke_width,
            style=ft.PaintingStyle.STROKE,
            stroke_cap=ft.StrokeCap.ROUND,
        ),
    )


def _hex_to_rgba(color: str, alpha: float = 1.0) -> tuple[int, int, int, int]:
    """Convierte ``#RRGGBB`` / ``#AARRGGBB`` a tupla ``(r, g, b, a)`` para Pillow."""
    raw = str(color or "").strip().lstrip("#")
    a_base = 255
    if len(raw) == 8:
        a_base = int(raw[0:2], 16)
        raw = raw[2:]
    if len(raw) != 6:
        return (255, 255, 255, int(255 * alpha))
    r, g, b = int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)
    return (r, g, b, max(0, min(255, int(a_base * alpha))))


@lru_cache(maxsize=16)
def _render_vinyl_pngs(
    size: int,
    compact: bool,
    palette: tuple[str, ...],
) -> tuple[bytes, bytes] | None:
    """Pre-renderiza las 2 capas de ``VinylDisc`` a PNG HiDPI (2×) en memoria.

    Rotar un ``ft.Image`` en Flutter usa un único quad texturizado en GPU
    (120 fps fluidos sin re-teselar arcos vectoriales en cada frame).
    """
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    (
        bg_deep, bg_panel, bg_input, sidebar_bg,
        border_light, border_muted,
        accent, accent_dim, accent_halo, accent_hover, text_primary,
    ) = palette
    scale = 2
    px = max(2, int(size) * scale)
    c = px / 2.0

    # 1. Capa estática (cuerpo + surcos + etiqueta central)
    im_s = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    ds = ImageDraw.Draw(im_s)
    body_col = bg_deep if compact else bg_panel
    rim_col = border_light if compact else border_muted
    r_outer = c - 0.8 * scale
    ds.ellipse((c - r_outer, c - r_outer, c + r_outer, c + r_outer), fill=_hex_to_rgba(body_col))
    ds.ellipse(
        (c - r_outer, c - r_outer, c + r_outer, c + r_outer),
        outline=_hex_to_rgba(rim_col),
        width=max(1, round((1.0 if compact else 1.2) * scale)),
    )
    if compact:
        for frac, alpha in ((0.84, 0.45), (0.68, 0.35), (0.52, 0.28)):
            rr = c * frac
            ds.ellipse(
                (c - rr, c - rr, c + rr, c + rr),
                outline=_hex_to_rgba(border_muted, alpha),
                width=max(1, round(0.8 * scale)),
            )
        label_r = max(4.5, size * 0.16) * scale
        hole_r = max(1.8, size * 0.055) * scale
        ds.ellipse((c - label_r, c - label_r, c + label_r, c + label_r), fill=_hex_to_rgba(accent_dim))
        ds.ellipse((c - hole_r, c - hole_r, c + hole_r, c + hole_r), fill=_hex_to_rgba(bg_deep))
    else:
        r = c - 7.0 * scale
        ring_idx = 0
        min_r = px * 0.21
        while r > min_r:
            col = sidebar_bg if ring_idx % 2 == 0 else bg_input
            ds.ellipse(
                (c - r, c - r, c + r, c + r),
                outline=_hex_to_rgba(col),
                width=max(1, round(1.0 * scale)),
            )
            r -= 3.2 * scale
            ring_idx += 1
        label_r = px * 0.165
        halo_r = label_r + 2.0 * scale
        hole_r = max(4.0, size * 0.025) * scale
        ds.ellipse((c - halo_r, c - halo_r, c + halo_r, c + halo_r), fill=_hex_to_rgba(accent_halo))
        ds.ellipse((c - label_r, c - label_r, c + label_r, c + label_r), fill=_hex_to_rgba(accent_dim))
        ds.ellipse((c - hole_r, c - hole_r, c + hole_r, c + hole_r), fill=_hex_to_rgba(bg_deep))

    # 2. Capa giratoria transparente (arcos + marcas radiales + puntos)
    im_r = Image.new("RGBA", (px, px), (0, 0, 0, 0))
    dr = ImageDraw.Draw(im_r)
    if compact:
        arc_specs = (
            (0.86, 12.0, 54.0, _hex_to_rgba(accent, 0.75), 1.4),
            (0.72, 118.0, 48.0, _hex_to_rgba(text_primary, 0.50), 1.3),
            (0.84, 210.0, 52.0, _hex_to_rgba(accent_hover, 0.62), 1.4),
            (0.60, 300.0, 44.0, _hex_to_rgba(text_primary, 0.42), 1.2),
        )
        for frac, start_deg, sweep_deg, col, sw in arc_specs:
            rr = c * frac
            dr.arc(
                (c - rr, c - rr, c + rr, c + rr),
                start=start_deg,
                end=start_deg + sweep_deg,
                fill=col,
                width=max(1, round(sw * scale)),
            )
        for frac, deg, dot_r, col in (
            (0.78, 78.0, 1.5, _hex_to_rgba(accent, 0.88)),
            (0.66, 265.0, 1.2, _hex_to_rgba(text_primary, 0.62)),
        ):
            rad = math.radians(deg)
            dx, dy, dr_px = c + math.cos(rad) * (c * frac), c + math.sin(rad) * (c * frac), dot_r * scale
            dr.ellipse((dx - dr_px, dy - dr_px, dx + dr_px, dy + dr_px), fill=col)
    else:
        outer_arcs = (
            (0.93, 8.0, 34.0, _hex_to_rgba(text_primary, 0.42), 1.6),
            (0.85, 68.0, 44.0, _hex_to_rgba(accent_hover, 0.48), 1.6),
            (0.76, 134.0, 36.0, _hex_to_rgba(text_primary, 0.36), 1.5),
            (0.90, 196.0, 40.0, _hex_to_rgba(accent, 0.44), 1.6),
            (0.66, 258.0, 38.0, _hex_to_rgba(border_light, 0.34), 1.4),
            (0.81, 314.0, 32.0, _hex_to_rgba(text_primary, 0.38), 1.5),
        )
        for frac, start_deg, sweep_deg, col, sw in outer_arcs:
            rr = c * frac
            dr.arc(
                (c - rr, c - rr, c + rr, c + rr),
                start=start_deg,
                end=start_deg + sweep_deg,
                fill=col,
                width=max(1, round(sw * scale)),
            )
        for deg, r0_frac, r1_frac, col in (
            (46.0, 0.80, 0.88, _hex_to_rgba(accent, 0.55)),
            (172.0, 0.68, 0.76, _hex_to_rgba(text_primary, 0.36)),
            (292.0, 0.84, 0.91, _hex_to_rgba(accent_hover, 0.46)),
        ):
            rad = math.radians(deg)
            dr.line(
                (
                    c + math.cos(rad) * (c * r0_frac),
                    c + math.sin(rad) * (c * r0_frac),
                    c + math.cos(rad) * (c * r1_frac),
                    c + math.sin(rad) * (c * r1_frac),
                ),
                fill=col,
                width=max(1, round(1.6 * scale)),
            )
        for frac, deg, dot_r, col in (
            (0.88, 112.0, 2.4, _hex_to_rgba(accent, 0.72)),
            (0.72, 236.0, 2.0, _hex_to_rgba(text_primary, 0.48)),
        ):
            rad = math.radians(deg)
            dx, dy, dr_px = c + math.cos(rad) * (c * frac), c + math.sin(rad) * (c * frac), dot_r * scale
            dr.ellipse((dx - dr_px, dy - dr_px, dx + dr_px, dy + dr_px), fill=col)
        label_r = px * 0.165
        mark_r = max(3.5, size * 0.018) * scale
        mx, my = c - label_r * 0.52, c - label_r * 0.52
        dr.ellipse((mx - mark_r, my - mark_r, mx + mark_r, my + mark_r), fill=_hex_to_rgba(text_primary, 0.45))

    buf_s, buf_r = io.BytesIO(), io.BytesIO()
    im_s.save(buf_s, format="PNG", optimize=True)
    im_r.save(buf_r, format="PNG", optimize=True)
    return buf_s.getvalue(), buf_r.getvalue()


class VinylDisc(ft.Stack):
    """Vinilo en 2 capas (Tier A, 0 CPU/frame): surcos estáticos + marcas giratorias GPU.

    Comparte implementación entre la miniatura de ``PlayerBar`` (``compact=True``,
    36 px asomando a la derecha de la funda) y la escena ``Reproduciendo``
    (``compact=False``, 300 px asomando sobre la portada). Los arcos y marcas
    asimétricas se colocan en la banda exterior visible para que el giro a
    33⅓ rpm sea legible incluso cuando la funda cubre la etiqueta central.
    """

    def __init__(
        self,
        size: int = 300,
        *,
        compact: bool = False,
        left: float | None = None,
        right: float | None = None,
        top: float | None = None,
        bottom: float | None = None,
    ) -> None:
        self._size = size
        self._compact = compact
        self._angle = 0.0
        self._spin_start_angle = 0.0
        self._spin_started_at = 0.0
        self._spinning = False
        self._should_spin = False
        self._spin_gen = 0
        self._retry_scheduled = False

        from ui.theme.tokens import (
            VINYL_LIGHT_BODY_COLORS,
            VINYL_LIGHT_TEXT,
            is_light_theme as _is_light_theme,
        )

        if _is_light_theme():
            # El vinilo conserva tono grafito/negro auténtico sobre el papel claro Washi.
            palette = (
                *VINYL_LIGHT_BODY_COLORS,
                ACCENT, ACCENT_DIM, ACCENT_HALO, ACCENT_HOVER, VINYL_LIGHT_TEXT,
            )
        else:
            palette = (
                BG_DEEP, BG_PANEL, BG_INPUT, SIDEBAR_BG,
                BORDER_LIGHT, BORDER_MUTED,
                ACCENT, ACCENT_DIM, ACCENT_HALO, ACCENT_HOVER, TEXT_PRIMARY,
            )
        pngs = _render_vinyl_pngs(size, compact, palette)
        if pngs is not None:
            static_bytes, rot_bytes = pngs
            static_layer: ft.Control = ft.Image(
                src=static_bytes,
                width=size,
                height=size,
                cache_width=size * 2,
                cache_height=size * 2,
                fit=ft.BoxFit.CONTAIN,
                gapless_playback=True,
                filter_quality=ft.FilterQuality.MEDIUM,
            )
            rot_layer: ft.Control = ft.Image(
                src=rot_bytes,
                width=size,
                height=size,
                cache_width=size * 2,
                cache_height=size * 2,
                fit=ft.BoxFit.CONTAIN,
                gapless_playback=True,
                filter_quality=ft.FilterQuality.MEDIUM,
            )
        else:
            center = size / 2.0
            static_layer = cv.Canvas(
                shapes=self._build_static_shapes(center, size, compact), width=size, height=size
            )
            rot_layer = cv.Canvas(
                shapes=self._build_rotating_shapes(center, size, compact), width=size, height=size
            )
        self._static_layer = static_layer
        self._rot_layer = rot_layer
        self._rotator = ft.Container(
            width=size,
            height=size,
            content=rot_layer,
            rotate=ft.Rotate(0.0, alignment=ft.Alignment.CENTER),
            animate_rotation=ft.Animation(MOTION_DISC_SPAN_MS, ft.AnimationCurve.LINEAR),
            on_animation_end=self._on_spin_end,
        )

        super().__init__(
            width=size,
            height=size,
            left=left,
            right=right,
            top=top,
            bottom=bottom,
            controls=[static_layer, self._rotator],
        )
        self._isolated = True

    def retheme(self) -> None:
        """Re-renderiza las capas PNG del vinilo al cambiar de tema en vivo."""
        from ui.theme.tokens import (
            ACCENT as _ACC,
            ACCENT_DIM as _ACC_DIM,
            ACCENT_HALO as _ACC_HALO,
            ACCENT_HOVER as _ACC_HOV,
            BG_DEEP as _BGD,
            BG_INPUT as _BGI,
            BG_PANEL as _BGP,
            BORDER_LIGHT as _BL,
            BORDER_MUTED as _BM,
            SIDEBAR_BG as _SBG,
            TEXT_PRIMARY as _TP,
            VINYL_LIGHT_BODY_COLORS as _VL_BODY,
            VINYL_LIGHT_TEXT as _VL_TXT,
            is_light_theme as _is_light,
        )

        if _is_light():
            palette = (*_VL_BODY, _ACC, _ACC_DIM, _ACC_HALO, _ACC_HOV, _VL_TXT)
        else:
            palette = (_BGD, _BGP, _BGI, _SBG, _BL, _BM, _ACC, _ACC_DIM, _ACC_HALO, _ACC_HOV, _TP)
        pngs = _render_vinyl_pngs(self._size, self._compact, palette)
        if pngs is not None and isinstance(self._static_layer, ft.Image) and isinstance(self._rot_layer, ft.Image):
            self._static_layer.src, self._rot_layer.src = pngs

    @staticmethod
    def _build_static_shapes(center: float, size: int, compact: bool) -> list[cv.Shape]:
        body_col = BG_DEEP if compact else BG_PANEL
        rim_col = BORDER_LIGHT if compact else BORDER_MUTED
        shapes: list[cv.Shape] = [
            cv.Circle(center, center, center - 0.8, ft.Paint(color=body_col)),
            cv.Circle(
                center,
                center,
                center - 0.8,
                ft.Paint(color=rim_col, stroke_width=1.0 if compact else 1.2, style=ft.PaintingStyle.STROKE),
            ),
        ]
        if compact:
            # 3 surcos sutiles en la corona exterior de 36 px
            for frac, alpha in ((0.84, 0.45), (0.68, 0.35), (0.52, 0.28)):
                shapes.append(
                    cv.Circle(
                        center,
                        center,
                        center * frac,
                        ft.Paint(
                            color=ft.Colors.with_opacity(alpha, BORDER_MUTED),
                            stroke_width=0.8,
                            style=ft.PaintingStyle.STROKE,
                        ),
                    )
                )
            label_r = max(4.5, size * 0.16)
            shapes.extend([
                cv.Circle(center, center, label_r, ft.Paint(color=ACCENT_DIM)),
                cv.Circle(center, center, max(1.8, size * 0.055), ft.Paint(color=BG_DEEP)),
            ])
            return shapes

        # Surcos estáticos: dibujar una sola vez evita moiré al rotar
        r = center - 7.0
        ring_idx = 0
        min_r = size * 0.21
        while r > min_r:
            col = SIDEBAR_BG if ring_idx % 2 == 0 else BG_INPUT
            shapes.append(
                cv.Circle(
                    center,
                    center,
                    r,
                    ft.Paint(color=col, stroke_width=1.0, style=ft.PaintingStyle.STROKE),
                )
            )
            r -= 3.2
            ring_idx += 1

        label_r = size * 0.165
        shapes.extend([
            cv.Circle(center, center, label_r + 2.0, ft.Paint(color=ACCENT_HALO)),
            cv.Circle(center, center, label_r, ft.Paint(color=ACCENT_DIM)),
            cv.Circle(center, center, max(4.0, size * 0.025), ft.Paint(color=BG_DEEP)),
        ])
        return shapes

    @staticmethod
    def _build_rotating_shapes(center: float, size: int, compact: bool) -> list[cv.Shape]:
        shapes: list[cv.Shape] = []
        if compact:
            # Banda visible a la derecha de la funda (r = 4..18 px en disco de 36 px)
            arc_specs = (
                (0.86, 12.0, 54.0, ft.Colors.with_opacity(0.75, ACCENT), 1.4),
                (0.72, 118.0, 48.0, ft.Colors.with_opacity(0.50, TEXT_PRIMARY), 1.3),
                (0.84, 210.0, 52.0, ft.Colors.with_opacity(0.62, ACCENT_HOVER), 1.4),
                (0.60, 300.0, 44.0, ft.Colors.with_opacity(0.42, TEXT_PRIMARY), 1.2),
            )
            for frac, start_deg, sweep_deg, col, sw in arc_specs:
                shapes.append(_arc_shape(center, center * frac, start_deg, sweep_deg, col, sw))
            for frac, deg, dot_r, col in (
                (0.78, 78.0, 1.5, ft.Colors.with_opacity(0.88, ACCENT)),
                (0.66, 265.0, 1.2, ft.Colors.with_opacity(0.62, TEXT_PRIMARY)),
            ):
                rad = math.radians(deg)
                shapes.append(
                    cv.Circle(
                        center + math.cos(rad) * (center * frac),
                        center + math.sin(rad) * (center * frac),
                        dot_r,
                        ft.Paint(color=col),
                    )
                )
            return shapes

        # Banda exterior visible sobre la funda (r = 0.56..0.95 del radio)
        outer_arcs = (
            (0.93, 8.0, 34.0, ft.Colors.with_opacity(0.42, TEXT_PRIMARY), 1.6),
            (0.85, 68.0, 44.0, ft.Colors.with_opacity(0.48, ACCENT_HOVER), 1.6),
            (0.76, 134.0, 36.0, ft.Colors.with_opacity(0.36, TEXT_PRIMARY), 1.5),
            (0.90, 196.0, 40.0, ft.Colors.with_opacity(0.44, ACCENT), 1.6),
            (0.66, 258.0, 38.0, ft.Colors.with_opacity(0.34, BORDER_LIGHT), 1.4),
            (0.81, 314.0, 32.0, ft.Colors.with_opacity(0.38, TEXT_PRIMARY), 1.5),
        )
        for frac, start_deg, sweep_deg, col, sw in outer_arcs:
            shapes.append(_arc_shape(center, center * frac, start_deg, sweep_deg, col, sw))

        # Marcas radiales sutiles (separadores de corte / índice de giro)
        for deg, r0_frac, r1_frac, col in (
            (46.0, 0.80, 0.88, ft.Colors.with_opacity(0.55, ACCENT)),
            (172.0, 0.68, 0.76, ft.Colors.with_opacity(0.36, TEXT_PRIMARY)),
            (292.0, 0.84, 0.91, ft.Colors.with_opacity(0.46, ACCENT_HOVER)),
        ):
            rad = math.radians(deg)
            shapes.append(
                cv.Line(
                    center + math.cos(rad) * (center * r0_frac),
                    center + math.sin(rad) * (center * r0_frac),
                    center + math.cos(rad) * (center * r1_frac),
                    center + math.sin(rad) * (center * r1_frac),
                    ft.Paint(
                        color=col,
                        stroke_width=1.6,
                        style=ft.PaintingStyle.STROKE,
                        stroke_cap=ft.StrokeCap.ROUND,
                    ),
                )
            )

        # Puntos de referencia en la zona exterior + sello en la etiqueta central
        for frac, deg, dot_r, col in (
            (0.88, 112.0, 2.4, ft.Colors.with_opacity(0.72, ACCENT)),
            (0.72, 236.0, 2.0, ft.Colors.with_opacity(0.48, TEXT_PRIMARY)),
        ):
            rad = math.radians(deg)
            shapes.append(
                cv.Circle(
                    center + math.cos(rad) * (center * frac),
                    center + math.sin(rad) * (center * frac),
                    dot_r,
                    ft.Paint(color=col),
                )
            )

        label_r = size * 0.165
        shapes.append(
            cv.Circle(
                center - label_r * 0.52,
                center - label_r * 0.52,
                max(3.5, size * 0.018),
                ft.Paint(color=ft.Colors.with_opacity(0.45, TEXT_PRIMARY)),
            )
        )
        return shapes

    def did_mount(self) -> None:
        if self._should_spin and not self._spinning:
            self._spin_gen += 1
            self._spinning = True
            self._advance_rotation(self._spin_gen)

    def _is_spin_stale(self) -> bool:
        if not self._spinning or self._spin_started_at <= 0.0:
            return False
        elapsed_ms = (time.monotonic() - self._spin_started_at) * 1000.0
        return elapsed_ms > (MOTION_DISC_SPAN_MS + 1500)

    def _schedule_retry(self, gen: int) -> None:
        retry_count = getattr(self, "_retry_count", 0)
        if self._retry_scheduled or not self._should_spin or gen != self._spin_gen or retry_count >= 3:
            return
        try:
            page = self.page
        except Exception:
            page = None
        run_task = getattr(page, "run_task", None) if page is not None else None
        if not callable(run_task):
            return
        self._retry_scheduled = True
        self._retry_count = retry_count + 1
        delay = 0.06 * self._retry_count

        async def _retry() -> None:
            try:
                await asyncio.sleep(delay)
                if self._should_spin and gen == self._spin_gen and not self._spinning:
                    self._spinning = True
                    self._advance_rotation(gen)
            finally:
                self._retry_scheduled = False

        try:
            run_task(_retry)
        except Exception:
            self._retry_scheduled = False

    def _current_visual_angle(self) -> float:
        """Estima el ángulo visual actual sin saltar al target de fin de tanda."""
        if self._spinning and self._spin_started_at > 0.0:
            elapsed_ms = max(0.0, (time.monotonic() - self._spin_started_at) * 1000.0)
            frac = min(1.0, elapsed_ms / max(1, MOTION_DISC_SPAN_MS))
            return self._spin_start_angle + frac * (math.tau * MOTION_DISC_SPIN_TURNS)
        return self._angle

    def refresh_spin(self) -> None:
        """Relanza el giro a cadencia 1x desde el ángulo visual actual."""
        if not self._should_spin:
            return
        self._retry_count = 0
        current = self._current_visual_angle()
        self._spin_gen += 1
        self._spinning = True
        self._advance_rotation(self._spin_gen, start_angle=current)

    def ensure_spinning(self, active: bool) -> None:
        """Vigilante idempotente (A3): garantiza giro si ``active`` y pausa si no."""
        want = bool(active)
        if want:
            if not self._spinning or self._is_spin_stale() or not self._should_spin:
                self.set_spinning(True)
        elif self._spinning or self._should_spin:
            self.set_spinning(False)

    def set_spinning(self, active: bool) -> None:
        self._should_spin = bool(active)
        if self._should_spin:
            if not self._spinning or self._is_spin_stale():
                current = self._current_visual_angle()
                self._spin_gen += 1
                self._spinning = True
                self._advance_rotation(self._spin_gen, start_angle=current)
        else:
            self._spin_gen += 1
            if self._spinning:
                self._angle = self._current_visual_angle()
                self._spinning = False
                self._rotator.animate_rotation = ft.Animation(
                    MOTION_DISC_STOP_MS, ft.AnimationCurve.LINEAR
                )
                self._rotator.rotate = ft.Rotate(self._angle, alignment=ft.Alignment.CENTER)
                safe_update(self._rotator)

    def _advance_rotation(self, gen: int | None = None, *, start_angle: float | None = None) -> None:
        active_gen = self._spin_gen if gen is None else gen
        if not self._should_spin or active_gen != self._spin_gen:
            self._spinning = False
            return
        if not is_mounted(self):
            self._spinning = False
            self._schedule_retry(active_gen)
            return
        base = self._angle if start_angle is None else start_angle
        self._spin_start_angle = base
        self._spin_started_at = time.monotonic()
        self._angle = base + math.tau * MOTION_DISC_SPIN_TURNS
        self._rotator.animate_rotation = ft.Animation(
            MOTION_DISC_SPAN_MS, ft.AnimationCurve.LINEAR
        )
        self._rotator.rotate = ft.Rotate(self._angle, alignment=ft.Alignment.CENTER)
        if not safe_update(self._rotator):
            self._angle = base
            self._spinning = False
            self._schedule_retry(active_gen)

    def _on_spin_end(self, _e=None) -> None:
        if not self._should_spin or not self._spinning:
            self._spinning = False
            return
        # Ignora callbacks tardíos o de una animación recién cancelada.
        elapsed_ms = (time.monotonic() - self._spin_started_at) * 1000.0
        if self._spin_started_at > 0.0 and elapsed_ms < (MOTION_DISC_SPAN_MS * 0.5):
            return
        self._advance_rotation(self._spin_gen)


def build_player_bar_layout(bar, *, default_track_width: float = 240.0) -> None:
    """Construye y asigna los subcontroles visuales en ``bar``."""
    thumb_wrap, meta_col = _build_now_playing_section(bar)
    _build_transport_and_progress_section(bar, default_track_width=default_track_width)
    right_row = _build_volume_and_queue_section(bar)
    _assemble_bar_row(bar, thumb_wrap, meta_col, right_row)


def _build_now_playing_section(bar) -> tuple[ft.Stack, ft.Container]:
    # [funda + disco asomando]
    bar._disc_peek = VinylDisc(size=36, compact=True, right=0, top=4)

    def _on_thumb_hover(e: ft.HoverEvent) -> None:
        is_h = e.data == "true" or e.data is True
        bar._thumb_box.border = ft.Border.all(1, ACCENT if is_h else BORDER_MUTED)
        safe_update(bar._thumb_box)

    bar._thumb_box = ft.Container(
        width=PLAYER_THUMB_SIZE,
        height=PLAYER_THUMB_SIZE,
        left=0,
        top=0,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_NONE,
        alignment=ft.Alignment.CENTER,
        ink=True,
        tooltip=t("player.bar.open_scene"),
        animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
        on_click=lambda _e: bar.open_now_playing_scene(),
        on_hover=_on_thumb_hover,
        content=_thumb_content_for("", box=PLAYER_THUMB_SIZE, icon_size=18),
    )
    bar._thumb_wrap = ft.Stack(
        width=PLAYER_THUMB_SIZE + 14,
        height=PLAYER_THUMB_SIZE,
        controls=[bar._disc_peek, bar._thumb_box],
    )

    # [título/artista]
    bar._title_txt = app_text(
        t("player.bar.no_playback"),
        size=12,
        color=TEXT_PRIMARY,
        font_family=FONT_HEADLINE_BOLD,
        no_wrap=True,
    )
    bar._artist_txt = app_text(
        t("player.bar.select_downloaded_track"),
        size=11,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
        max_lines=1,
        overflow=ft.TextOverflow.ELLIPSIS,
        expand=True,
    )

    # Acciones de la pista junto a la carátula y el título.
    track_action_size = 28
    bar._fav_btn = app_icon_button(
        glyph=PIcons.HEART,
        size=16,
        icon_color=TEXT_MUTED,
        tooltip=t("player.bar.favorite_add"),
        on_click=bar._on_favorite_click,
        width=track_action_size,
        height=track_action_size,
    )
    bar._metadata_btn = app_icon_button(
        glyph=PIcons.PENCIL_SIMPLE,
        size=16,
        icon_color=TEXT_MUTED,
        tooltip=t("playlist_detail.menu.edit_metadata"),
        on_click=bar._on_edit_metadata_click,
        width=track_action_size,
        height=track_action_size,
        visible=False,
    )
    from ui.components.context_menu import build_context_menu_button

    bar._track_menu_btn = build_context_menu_button(
        bar.build_active_track_actions,
        icon=PIcons.DOTS_THREE_VERTICAL,
        icon_size=16,
        icon_color=TEXT_MUTED,
        width=track_action_size,
        height=track_action_size,
        compact_target=False,
        tooltip=t("components.context_menu.more_options"),
        get_page=lambda: bar._page_ref,
    )
    bar._track_menu_btn.visible = False

    # [badge formato inline junto al artista]
    bar._badge_txt = app_text(
        "",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
    )
    bar._badge_box = ft.Container(
        padding=ft.Padding.only(left=SPACE_0),
        content=bar._badge_txt,
        tooltip=t("player.bar.format_tooltip"),
        visible=False,
    )
    bar._explicit_badge = explicit_badge(visible=False)
    bar._artist_txt.expand = None
    bar._title_row = ft.Row(
        controls=[bar._explicit_badge, bar._title_txt],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        scroll=ft.ScrollMode.HIDDEN,
        tight=True,
    )
    meta_col = ft.Container(
        max_width=224,
        content=ft.Column(
            controls=[
                bar._title_row,
                ft.Row(
                    controls=[
                        ft.Container(content=bar._artist_txt, expand=False),
                        bar._badge_box,
                    ],
                    spacing=SPACE_1,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    tight=True,
                ),
            ],
            spacing=SPACE_0,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.START,
            tight=True,
        ),
    )
    bar._meta_col = meta_col

    return bar._thumb_wrap, meta_col


_VIZ_HEIGHT = 34.0
_VIZ_BAR_W = 3.0
_VIZ_GAP = 4.0
_VIZ_MIN_WIDTH = 48.0
_VIZ_MAX_BARS = 40


class BarCavaVisualizer(ft.Container):
    """Visualizador ligero tipo CAVA sobre un único ``ft.canvas.Canvas`` con 2 ``Path`` en GPU."""

    def __init__(self, *, mirror: bool = False) -> None:
        self._mirror = mirror
        self._avail_w: float = 0.0
        self._bar_count: int = 0
        self._levels: list[float] = []
        self._colors: tuple[str, str] = (ACCENT, ACCENT_DIM)
        self._active: bool = False
        self._last_paint_sig: tuple[bool, str, str] | None = None
        self._bar_tops: list[cv.Path.LineTo] = []
        self._primary_path = cv.Path(
            elements=[],
            paint=ft.Paint(
                stroke_width=_VIZ_BAR_W,
                style=ft.PaintingStyle.STROKE,
                stroke_cap=ft.StrokeCap.BUTT,
            ),
        )
        self._secondary_path = cv.Path(
            elements=[],
            paint=ft.Paint(
                stroke_width=_VIZ_BAR_W,
                style=ft.PaintingStyle.STROKE,
                stroke_cap=ft.StrokeCap.BUTT,
            ),
        )
        self._canvas = cv.Canvas(
            shapes=[],
            height=_VIZ_HEIGHT,
            expand=True,
        )
        super().__init__(
            content=self._canvas,
            height=_VIZ_HEIGHT,
            expand=True,
            visible=False,
            alignment=ft.Alignment.CENTER,
            ignore_interactions=True,
        )

    def update_canvas(self) -> None:
        """Actualiza solo el ``Canvas`` interno sin recorrer el contenedor padre."""
        safe_update(self._canvas)

    def set_width(self, width: float) -> bool:
        """Actualiza visibilidad y número de barras según ancho disponible."""
        w = max(0.0, float(width))
        show = w >= _VIZ_MIN_WIDTH
        changed = (show != self.visible) or abs(w - self._avail_w) >= 6.0
        self._avail_w = w
        self.visible = show
        if not show:
            self._bar_count = 0
            self._levels = []
            self._bar_tops = []
            self._primary_path.elements = []
            self._secondary_path.elements = []
            self._canvas.shapes = []
            return changed
        step = _VIZ_BAR_W + _VIZ_GAP
        count = max(6, min(_VIZ_MAX_BARS, int((w - 8.0) // step)))
        if count != self._bar_count:
            self._bar_count = count
            self._levels = [0.08] * count
        if changed:
            self._rebuild_geometry()
            self._sync_paints()
            self._update_heights()
        return changed

    def set_palette(self, pair: tuple[str, str] | None) -> None:
        if pair is not None:
            self._colors = pair
        else:
            self._colors = (ACCENT, ACCENT_DIM)
        if self.visible and self._bar_count > 0:
            self._sync_paints()

    def set_resting(self, *, active: bool = False) -> None:
        """Coloca las barras en reposo (0 fps) al pausar o detener."""
        self._active = active
        if not self.visible or self._bar_count <= 0:
            return
        self._levels = [0.10 if active else 0.06] * self._bar_count
        self._sync_paints()
        self._update_heights()

    def step(
        self,
        phase: float,
        *,
        playing: bool,
        targets: list[float] | None = None,
    ) -> None:
        """Avanza un frame suave estilo CAVA (real si hay ``targets``, respaldo sintético si no)."""
        self._active = playing
        if not self.visible or self._bar_count <= 0:
            return
        n = self._bar_count
        if len(self._levels) != n:
            self._levels = [0.08] * n
        use_real = playing and targets is not None and len(targets) == n
        for i in range(n):
            idx = (n - 1 - i) if self._mirror else i
            if use_real:
                target = max(0.06, min(0.98, float(targets[idx])))
            elif playing:
                pos = idx / max(1, n - 1)
                envelope = 0.35 + 0.65 * math.sin(pos * math.pi * 0.85 + 0.15)
                wave = (
                    0.45 * math.sin(phase * 3.1 + idx * 0.62)
                    + 0.32 * math.sin(phase * 5.3 - idx * 0.91)
                    + 0.23 * math.cos(phase * 7.7 + idx * 1.28)
                )
                target = max(0.08, min(0.96, (0.48 + 0.44 * wave) * envelope))
            else:
                target = 0.08
            prev = self._levels[i]
            # Ataque rápido, gravedad más lenta al caer (sensación CAVA)
            alpha = 0.58 if target > prev else 0.26
            self._levels[i] = prev + (target - prev) * alpha
        self._sync_paints()
        self._update_heights()

    def _sync_paints(self) -> None:
        c1, c2 = self._colors
        sig = (self._active, c1, c2)
        if sig == self._last_paint_sig:
            return
        self._last_paint_sig = sig
        base_alpha = 0.62 if self._active else 0.24
        self._primary_path.paint.color = ft.Colors.with_opacity(base_alpha, c1)
        self._secondary_path.paint.color = ft.Colors.with_opacity(base_alpha, c2)

    def _rebuild_geometry(self) -> None:
        n = self._bar_count
        if n <= 0 or self._avail_w <= 0:
            self._bar_tops = []
            self._primary_path.elements = []
            self._secondary_path.elements = []
            self._canvas.shapes = []
            return
        step = _VIZ_BAR_W + _VIZ_GAP
        total_w = n * _VIZ_BAR_W + (n - 1) * _VIZ_GAP
        x0 = max(0.0, (self._avail_w - total_w) / 2.0) + (_VIZ_BAR_W / 2.0)
        prim_elems: list[cv.Path.PathElement] = []
        sec_elems: list[cv.Path.PathElement] = []
        tops: list[cv.Path.LineTo] = []
        for i in range(n):
            cx = round(x0 + i * step, 1)
            move = cv.Path.MoveTo(cx, _VIZ_HEIGHT)
            line = cv.Path.LineTo(cx, _VIZ_HEIGHT - 3.0)
            tops.append(line)
            use_primary = (i % 2 == 0) if not self._mirror else (i % 2 == 1)
            if use_primary:
                prim_elems.append(move)
                prim_elems.append(line)
            else:
                sec_elems.append(move)
                sec_elems.append(line)
        self._bar_tops = tops
        self._primary_path.elements = prim_elems
        self._secondary_path.elements = sec_elems
        self._canvas.shapes = [self._primary_path, self._secondary_path]

    def _update_heights(self) -> None:
        if len(self._bar_tops) != self._bar_count:
            self._rebuild_geometry()
        max_h = _VIZ_HEIGHT - 4.0
        for top_el, lvl in zip(self._bar_tops, self._levels):
            h = max(3.0, lvl * max_h)
            top_el.y = round(_VIZ_HEIGHT - h, 1)

    def _rebuild_shapes(self) -> None:
        self._rebuild_geometry()
        self._sync_paints()
        self._update_heights()


def _build_transport_and_progress_section(bar, *, default_track_width: float = 240.0) -> None:
    # [🔀 ⏮ ▶/⏸ ⏭ 🔁]
    bar._shuffle_btn = app_icon_button(
        glyph=PIcons.SHUFFLE,
        size=16,
        icon_color=TEXT_MUTED,
        tooltip=t("player.bar.shuffle"),
        on_click=bar._on_shuffle_click,
        width=28,
        height=28,
    )
    bar._prev_btn = app_icon_button(
        glyph=PIcons.SKIP_BACK,
        size=16,
        icon_color=TEXT_PRIMARY,
        tooltip=t("player.bar.previous_or_restart"),
        on_click=bar._on_prev_click,
        width=28,
        height=28,
    )
    bar._play_btn = app_icon_button(
        glyph=PIcons.PLAY,
        fill=True,
        size=22,
        icon_color=ACCENT,
        hover_color_icon=ACCENT,
        hover_scale=1.12,
        tooltip=t("player.bar.play_pause"),
        on_click=bar._on_play_pause_click,
        width=32,
        height=32,
    )
    bar._next_btn = app_icon_button(
        glyph=PIcons.SKIP_FORWARD,
        size=16,
        icon_color=TEXT_PRIMARY,
        tooltip=t("player.bar.next"),
        on_click=bar._on_next_click,
        width=28,
        height=28,
    )
    bar._repeat_btn = app_icon_button(
        glyph=PIcons.REPEAT,
        size=16,
        icon_color=TEXT_MUTED,
        tooltip=t("player.bar.repeat_off"),
        on_click=bar._on_repeat_click,
        width=28,
        height=28,
    )
    bar._repeat_dot = ft.Container(
        width=4,
        height=4,
        border_radius=RADIUS_PILL,
        bgcolor=ACCENT,
        bottom=1,
        left=12,
        visible=False,
        ignore_interactions=True,
    )
    repeat_slot = ft.Stack(
        width=28,
        height=30,
        controls=[bar._repeat_btn, bar._repeat_dot],
    )
    bar._transport_row = ft.Row(
        controls=[
            bar._shuffle_btn,
            bar._prev_btn,
            bar._play_btn,
            bar._next_btn,
            repeat_slot,
        ],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        alignment=ft.MainAxisAlignment.CENTER,
        tight=True,
    )

    # [tiempos en mono a cada lado de la barra]
    bar._time_pos_txt = app_text(
        "0:00",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("light"),
    )
    bar._time_dur_txt = app_text(
        "0:00",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("light"),
    )

    # [barra]
    bar._progress_fill = ft.Container(
        width=0,
        height=PLAYER_PROGRESS_H,
        bgcolor=ACCENT,
        gradient=ft.LinearGradient(
            begin=ft.Alignment.CENTER_LEFT,
            end=ft.Alignment.CENTER_RIGHT,
            colors=[ACCENT_DIM, ACCENT, ACCENT_HOVER],
            stops=[0.0, 0.65, 1.0],
        ),
        border_radius=RADIUS_SHARP,
        animate=ft.Animation(PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
    )
    bar._progress_track = ft.Container(
        height=PLAYER_PROGRESS_H,
        bgcolor=BORDER_MUTED,
        border_radius=RADIUS_NONE,
        alignment=ft.Alignment.CENTER_LEFT,
        on_size_change=bar._on_track_size_change,
        content=bar._progress_fill,
        expand=True,
    )
    bar._progress_gesture = ft.GestureDetector(
        mouse_cursor=ft.MouseCursor.CLICK,
        on_tap_down=bar._on_progress_tap,
        on_horizontal_drag_start=bar._on_scrub_start,
        on_horizontal_drag_update=bar._on_scrub_update,
        on_horizontal_drag_end=bar._on_scrub_end,
        content=ft.Container(
            padding=ft.Padding.symmetric(vertical=SPACE_1),
            content=bar._progress_track,
            expand=True,
        ),
        expand=True,
    )
    bar._progress_row = ft.Row(
        controls=[bar._time_pos_txt, bar._progress_gesture, bar._time_dur_txt],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    bar._center_col = ft.Column(
        controls=[bar._transport_row, bar._progress_row],
        spacing=SPACE_0,
        alignment=ft.MainAxisAlignment.CENTER,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
    )
    bar._center_slot = ft.Container(
        content=bar._center_col,
        width=PLAYER_CENTER_MAX_W,
        alignment=ft.Alignment.CENTER,
    )

    bar._viz_left = BarCavaVisualizer(mirror=False)
    bar._viz_right = BarCavaVisualizer(mirror=True)

    def _on_center_host_resize(e: ft.LayoutSizeChangeEvent) -> None:
        try:
            avail = float(getattr(e, "width", 0.0) or 0.0)
        except (TypeError, ValueError):
            return
        if avail <= 0:
            return
        target_w = min(avail, float(PLAYER_CENTER_MAX_W))
        changed = False
        if bar._center_slot.width != target_w:
            bar._center_slot.width = target_w
            changed = True
        side_w = max(0.0, (avail - target_w - (2.0 * SPACE_3)) / 2.0)
        c_left = bar._viz_left.set_width(side_w)
        c_right = bar._viz_right.set_width(side_w)
        if changed or c_left or c_right:
            safe_update(bar._center_host)
            sync_cava = getattr(bar, "_sync_cava_state", None)
            if callable(sync_cava):
                sync_cava()

    bar._center_host = ft.Container(
        content=ft.Row(
            controls=[bar._viz_left, bar._center_slot, bar._viz_right],
            spacing=SPACE_3,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            expand=True,
        ),
        expand=True,
        alignment=ft.Alignment.CENTER,
        on_size_change=_on_center_host_resize,
    )


_FADER_KNOB_W = FADER_KNOB_W
_FADER_KNOB_H = FADER_KNOB_H
_FADER_TRACK_H = FADER_TRACK_H
_FADER_HIT_H = FADER_HIT_H


class NeoVolumeFader(ft.Container):
    """Fader de volumen rectangular afilado (Neo-Ukiyo) compatible con la API de Slider."""

    def __init__(
        self,
        *,
        value: float = 1.0,
        width: float | None = 96,
        expand: bool = False,
        on_change: Callable | None = None,
        on_change_end: Callable | None = None,
        describe: Callable[[float], str] | None = None,
        stops: list[float] | None = None,
        track_height: float = _FADER_TRACK_H,
        knob_width: float = _FADER_KNOB_W,
        knob_height: float = _FADER_KNOB_H,
        hit_height: float = _FADER_HIT_H,
    ) -> None:
        self._value = self._clamp(value)
        self._track_width = float(width) if width else 120.0
        self._track_height = float(track_height)
        self._knob_width = float(knob_width)
        self._knob_height = float(knob_height)
        self._hit_height = float(hit_height)
        self._on_change_cb = on_change
        self._on_change_end_cb = on_change_end
        self._describe = describe
        self._stops = sorted({self._clamp(stop) for stop in stops}) if stops else []
        tick_h = max(SPACE_2 * 2, self._knob_height - 4)
        self._ticks = [
            ft.Container(width=1, height=tick_h, bgcolor=TEXT_MUTED, left=0,
                         top=(self._hit_height - tick_h) / 2)
            for _ in self._stops
        ]

        self._fill = ft.Container(
            width=0,
            height=self._track_height,
            bgcolor=ACCENT,
            border_radius=RADIUS_NONE,
        )
        self._knob = ft.Container(
            width=self._knob_width,
            height=self._knob_height,
            bgcolor=TEXT_PRIMARY,
            border=ft.Border.all(0.8, ACCENT),
            border_radius=RADIUS_NONE,
            left=0,
            top=(self._hit_height - self._knob_height) / 2,
        )
        self._rail = ft.Container(
            height=self._track_height,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_NONE,
            alignment=ft.Alignment.CENTER_LEFT,
            content=self._fill,
            left=0,
            right=0,
            top=(self._hit_height - self._track_height) / 2,
        )
        self._stack = ft.Stack(
            controls=[self._rail, *self._ticks, self._knob],
            height=self._hit_height,
            width=width,
            expand=True if expand else None,
        )
        self._gesture = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=self._on_tap,
            on_horizontal_drag_update=self._on_drag_update,
            on_horizontal_drag_end=self._on_drag_end,
            content=self._stack,
        )
        self._semantics = ft.Semantics(
            label=self._fmt_tooltip(self._value),
            slider=True,
            value=self._fmt_value(self._value),
            content=self._gesture,
        )
        super().__init__(
            content=self._semantics,
            width=width,
            height=self._hit_height,
            expand=True if expand else None,
            tooltip=self._fmt_tooltip(self._value),
            on_size_change=self._on_size_change,
        )
        self._sync_geometry()

    @staticmethod
    def _clamp(val: float) -> float:
        try:
            return max(0.0, min(1.0, float(val)))
        except (TypeError, ValueError):
            return 0.0

    def _fmt_tooltip(self, val: float) -> str:
        if callable(self._describe):
            return self._describe(val)
        return t("player.bar.volume_tooltip", percent=int(round(val * 100)))

    def _fmt_value(self, val: float) -> str:
        return self._describe(val) if callable(self._describe) else f"{int(round(val * 100))}%"

    @property
    def value(self) -> float:
        return self._value

    @value.setter
    def value(self, val: float) -> None:
        self._value = self._clamp(val)
        tip = self._fmt_tooltip(self._value)
        self.tooltip = tip
        self._semantics.label = tip
        self._semantics.value = self._fmt_value(self._value)
        self._sync_geometry()

    def _sync_geometry(self) -> None:
        kw = self._knob_width
        w = max(float(kw), self._track_width)
        usable = max(0.0, w - kw)
        fill_w = min(w, w * self._value)
        self._fill.width = fill_w
        self._knob.left = max(0.0, min(usable, usable * self._value))
        for tick, stop in zip(self._ticks, self._stops):
            tick.left = max(0.0, min(w - 1, usable * stop + kw / 2 - 0.5))

    def _on_size_change(self, e) -> None:
        w = getattr(e, "width", None)
        if w is not None and float(w) > 0:
            self._track_width = float(w)
            self._sync_geometry()
            safe_update(self)

    def _value_from_event(self, e) -> float | None:
        loc = getattr(e, "local_position", None)
        x = getattr(loc, "x", None) if loc is not None else getattr(e, "local_x", None)
        if x is None:
            return None
        w = max(1.0, self._track_width)
        return self._clamp(float(x) / w)

    def _snap(self, val: float) -> float:
        """Con paradas definidas el control se asienta siempre en la más cercana."""
        return min(self._stops, key=lambda stop: abs(stop - val)) if self._stops else val

    def _emit_change(self, val: float, *, end: bool = False) -> None:
        self.value = self._snap(val)
        safe_update(self)
        ev = SimpleNamespace(control=self)
        if callable(self._on_change_cb):
            self._on_change_cb(ev)
        if end and callable(self._on_change_end_cb):
            self._on_change_end_cb(ev)

    def _on_tap(self, e) -> None:
        val = self._value_from_event(e)
        if val is not None:
            self._emit_change(val, end=True)

    def _on_drag_update(self, e) -> None:
        val = self._value_from_event(e)
        if val is not None:
            self._emit_change(val, end=False)

    def _on_drag_end(self, _e) -> None:
        if callable(self._on_change_end_cb):
            self._on_change_end_cb(SimpleNamespace(control=self))


def _build_volume_and_queue_section(bar) -> ft.Row:
    # [volumen]
    bar._mute_btn = app_icon_button(
        glyph=PIcons.SPEAKER_HIGH,
        size=18,
        icon_color=TEXT_MUTED,
        tooltip=t("player.bar.mute_toggle"),
        on_click=bar._on_mute_click,
        width=32,
        height=32,
    )
    bar._vol_slider = NeoVolumeFader(
        value=0.0 if bar._muted else bar._volume,
        width=None,
        expand=True,
        on_change=bar._on_volume_change,
        on_change_end=bar._on_volume_change_end,
    )
    vol_row = ft.Row(
        controls=[bar._mute_btn, bar._vol_slider],
        spacing=SPACE_0,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        expand=True,
    )

    # [letra] [cola]
    bar._lyrics_btn = app_icon_button(
        glyph=PIcons.QUOTES,
        size=18,
        icon_color=TEXT_MUTED,
        tooltip=t("player.bar.lyrics"),
        on_click=lambda _e: bar._open_lyrics_panel(),
        width=32,
        height=32,
    )
    bar._queue_icon = app_icon(PIcons.QUEUE, size=16, color=TEXT_PRIMARY)
    bar._queue_count_txt = app_text(
        "0",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("medium"),
    )

    def _on_queue_hover(e: ft.HoverEvent) -> None:
        is_h = e.data == "true" or e.data is True
        bar._queue_btn.bgcolor = BG_HOVER if is_h else OVERLAY_08
        bar._queue_btn.border = ft.Border.all(1, ACCENT if is_h else BORDER_MUTED)
        safe_update(bar._queue_btn)

    bar._queue_btn = ft.Container(
        bgcolor=OVERLAY_08,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_NONE,
        padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_0),
        height=32,
        alignment=ft.Alignment.CENTER,
        tooltip=t("player.bar.queue_toggle"),
        animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
        on_click=lambda _e: bar._on_toggle_queue() if bar._on_toggle_queue else None,
        on_hover=_on_queue_hover,
        content=ft.Row(
            controls=[
                bar._queue_icon,
                bar._queue_count_txt,
            ],
            spacing=SPACE_2,
            alignment=ft.MainAxisAlignment.CENTER,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
        ),
    )

    bar._ab_txt = app_text(
        "A-B",
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("medium"),
    )
    bar._ab_btn = ft.Container(
        content=bar._ab_txt,
        height=22,
        padding=ft.Padding.symmetric(horizontal=SPACE_1, vertical=0),
        border=ft.Border.all(0.8, ft.Colors.TRANSPARENT),
        border_radius=RADIUS_NONE,
        alignment=ft.Alignment.CENTER,
        ink=True,
        visible=False,
        on_click=bar._on_ab_repeat_click,
    )
    bar._eq_btn = app_icon_button(
        glyph=PIcons.EQUALIZER,
        size=16,
        icon_color=TEXT_MUTED,
        tooltip=t("player.audio.panel_label"),
        on_click=lambda _e: bar.open_audio_effects_dialog(),
        width=28,
        height=28,
    )
    bar._output_device_icon = app_icon(PIcons.SPEAKER_HIGH, size=16, color=TEXT_MUTED)
    bar._output_device_btn = ft.GestureDetector(
        mouse_cursor=ft.MouseCursor.CLICK,
        on_tap_down=lambda e: bar.open_audio_output_menu(e),
        content=ft.Container(
            content=bar._output_device_icon,
            width=28,
            height=28,
            alignment=ft.Alignment.CENTER,
            border_radius=RADIUS_NONE,
            tooltip=t("player.audio.output_device"),
        ),
    )
    # Autoplay (∞) vive ahora en la cabecera del panel de Cola (D2), no flotando en la barra.
    bar._autoplay_btn = None

    return ft.Row(
        controls=[bar._ab_btn, bar._eq_btn, bar._output_device_btn, vol_row, bar._lyrics_btn, bar._queue_btn],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        tight=True,
    )


def _assemble_bar_row(
    bar,
    thumb_wrap: ft.Stack,
    meta_col: ft.Container,
    right_row: ft.Row,
) -> None:
    # Laterales con el mismo peso: el transporte queda centrado respecto al
    # ancho de la ventana y el centro (CAVA + progreso) crece con expand.
    bar._center_host.expand = 4
    left_row = ft.Row(
        controls=[thumb_wrap, meta_col, bar._fav_btn, bar._metadata_btn, bar._track_menu_btn],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        tight=True,
    )
    bar._ambient_wash = ft.Container(
        left=0,
        top=0,
        bottom=0,
        width=440,
        opacity=0.0,
        ignore_interactions=True,
        animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
    )
    bar_row = ft.Row(
        controls=[
            ft.Container(
                content=left_row,
                alignment=ft.Alignment.CENTER_LEFT,
                expand=2,
            ),
            bar._center_host,
            ft.Container(
                content=ft.Container(content=right_row, max_width=PLAYER_BAR_TOOLS_MAX_W),
                alignment=ft.Alignment.CENTER_RIGHT,
                expand=2,
            ),
        ],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        expand=True,
    )

    from ui.components.widgets import fade_hairline

    bar.content = ft.Stack(
        controls=[
            bar._ambient_wash,
            ft.Container(
                content=bar_row,
                left=0,
                right=0,
                top=0,
                bottom=0,
                padding=ft.Padding.symmetric(horizontal=SPACE_4, vertical=SPACE_2),
            ),
            ft.Container(
                content=fade_hairline(center_color=BORDER_LIGHT, halo_color=ACCENT_HALO),
                left=0,
                right=0,
                top=0,
                ignore_interactions=True,
            ),
        ],
        expand=True,
    )

