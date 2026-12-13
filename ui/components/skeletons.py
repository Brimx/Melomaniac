"""Filas skeleton ASCII por columnas con onda diagonal compartida y soporte de reduced-motion."""

from __future__ import annotations

import asyncio
import os
from typing import Optional

import flet as ft

from ui.theme.fonts import mono_family
from ui.theme.tokens import (
    ACCENT,
    BG_SURFACE,
    BORDER_MUTED,
    BORDER_ROW,
    DECOR_LINE,
    FS_META,
    FS_SM,
    RADIUS_SM,
    SPACE_2,
    SPACE_4,
    TEXT_MUTED,
    TRACK_POSITION_W,
)

# Altura fija de fila para cálculos de virtualización
ITEM_H = 64

# Patrón determinista estilo ascii-reveal (dither/scan) por columnas en 3 TextSpan por celda
_ASCII_BASE_PATTERN = "░░░░▒░░░▒░░░░▒░░░▒░░░░▒░░░▒░░░"
_ASCII_BAND_GLYPHS = ("▒▓▓█▓▒", "▓█▓▒░", "▒▓█▓▒")
_ASCII_ROW_LENGTHS = (22, 18, 25, 20, 24, 17, 23, 19)
_ASCII_SUB_LENGTHS = (14, 12, 16, 13, 15, 11, 15, 12)
_ASCII_ALBUM_LENGTHS = (16, 13, 18, 14, 17, 12, 15, 14)
_ASCII_WAVE_STEP_S = 0.055
_REDUCED_MOTION_TRUTHY = frozenset({"1", "true", "yes", "on", "reduce"})
_REDUCED_MOTION_FALSY = frozenset({"0", "false", "no", "off"})


class _AsciiCell:
    """Celda monoespaciada de 3 TextSpan que participa en el barrido diagonal de la fila."""

    __slots__ = ("base", "offset", "span_left", "span_band", "span_right", "text")

    def __init__(
        self,
        base: str,
        *,
        offset: int,
        size: int = FS_META,
        base_color: str = BORDER_MUTED,
        accent_color: str = ACCENT,
        text_align: ft.TextAlign = ft.TextAlign.LEFT,
    ) -> None:
        self.base = base
        self.offset = offset
        font = mono_family("light")
        self.span_left = ft.TextSpan(
            base,
            style=ft.TextStyle(color=base_color, font_family=font, size=size),
        )
        self.span_band = ft.TextSpan(
            "",
            style=ft.TextStyle(color=accent_color, font_family=font, size=size),
        )
        self.span_right = ft.TextSpan(
            "",
            style=ft.TextStyle(color=base_color, font_family=font, size=size),
        )
        self.text = ft.Text(
            spans=[self.span_left, self.span_band, self.span_right],
            size=size,
            color=TEXT_MUTED,
            font_family=font,
            text_align=text_align,
            no_wrap=True,
        )

    def render(self, wave_pos: int, band: str, *, static: bool = False) -> None:
        base = self.base
        n = len(base)
        if static or n <= 0:
            self.span_left.text = base
            self.span_band.text = ""
            self.span_right.text = ""
            return
        local_pos = wave_pos - self.offset
        bw = len(band)
        b_start = max(0, local_pos)
        b_end = min(n, local_pos + bw)
        if b_end <= b_start:
            self.span_left.text = base
            self.span_band.text = ""
            self.span_right.text = ""
        else:
            slice_start = b_start - local_pos
            slice_end = slice_start + (b_end - b_start)
            self.span_left.text = base[:b_start]
            self.span_band.text = band[slice_start:slice_end]
            self.span_right.text = base[b_end:]


def _build_cover_ascii_box(thumb_sz: int) -> tuple[ft.Container, list[_AsciiCell]]:
    """Bloque ASCII alineado a la miniatura de portada (3 líneas centradas)."""
    cols = 5 if thumb_sz >= 52 else 4
    lines = (
        _ASCII_BASE_PATTERN[:cols],
        "░▒▓▒░"[:cols],
        _ASCII_BASE_PATTERN[2 : 2 + cols],
    )
    cells = [
        _AsciiCell(
            line,
            offset=2 + idx,
            size=FS_META,
            base_color=DECOR_LINE,
            text_align=ft.TextAlign.CENTER,
        )
        for idx, line in enumerate(lines)
    ]
    box = ft.Container(
        width=thumb_sz,
        height=thumb_sz,
        border_radius=RADIUS_SM,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(0.5, BORDER_ROW),
        alignment=ft.Alignment.CENTER,
        content=ft.Column(
            controls=[c.text for c in cells],
            spacing=0,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
        ),
    )
    return box, cells


def is_reduced_motion(page: ft.Page | None = None, *, reduced_motion: bool | None = None) -> bool:
    """Devuelve True si debe omitirse el movimiento decorativo (entorno o página)."""
    if reduced_motion is not None:
        return bool(reduced_motion)
    for var in ("MELOMANIAC_REDUCED_MOTION", "REDUCED_MOTION", "PREFERS_REDUCED_MOTION"):
        raw = os.environ.get(var, "").strip().lower()
        if raw in _REDUCED_MOTION_TRUTHY:
            return True
    if os.environ.get("GTK_ENABLE_ANIMATIONS", "").strip().lower() in _REDUCED_MOTION_FALSY:
        return True
    if page is not None:
        if getattr(page, "reduced_motion", False):
            return True
        media = getattr(page, "media", None)
        if media is not None and getattr(media, "disable_animations", False):
            return True
    try:
        from services.settings_store import get_reduce_motion

        if get_reduce_motion():
            return True
    except Exception:
        pass
    return False


class _BaseSkeletonRow(ft.Container):
    """Base compartida para filas skeleton ASCII alineadas por columnas."""

    def __init__(
        self,
        _index: int,
        *,
        row: ft.Row,
        padding: ft.Padding,
        primary_cell: _AsciiCell,
        ascii_cells: list[_AsciiCell],
        reduced_motion: bool | None = None,
    ):
        self._isolated = True
        self._pulse_task: Optional[asyncio.Task] = None
        self._index = _index
        self._reduced_motion = reduced_motion
        self._ascii_cells = ascii_cells

        # Compatibilidad con pruebas/consumidores que inspeccionan la celda principal
        self._primary_cell = primary_cell
        self._ascii_base = primary_cell.base
        self._span_left = primary_cell.span_left
        self._span_band = primary_cell.span_band
        self._span_right = primary_cell.span_right
        self._reveal_text = primary_cell.text

        # Longitud total de onda para que barra todas las columnas de la fila
        self._wave_span = max(
            (c.offset + len(c.base) for c in ascii_cells),
            default=len(self._ascii_base),
        )

        super().__init__(
            height=ITEM_H,
            padding=padding,
            border=ft.Border.only(bottom=ft.BorderSide(0.5, BORDER_ROW)),
            content=row,
            opacity=1.0,
            scale=1.0,
        )

    def _safe_update(self, ctrl: ft.Control | None = None) -> None:
        target = ctrl if ctrl is not None else self
        try:
            target.update()
        except Exception:
            pass

    def _reset_reveal(self) -> None:
        for cell in self._ascii_cells:
            cell.render(0, "", static=True)

    def render_ascii_frame(self, phase: int, *, static: bool = False) -> None:
        """Actualiza todas las celdas ASCII de la fila con una onda diagonal continua."""
        if static or self._wave_span <= 0:
            self._reset_reveal()
            self._safe_update(self)
            return
        band = _ASCII_BAND_GLYPHS[(phase // 2 + self._index) % len(_ASCII_BAND_GLYPHS)]
        bw = len(band)
        # Empieza cerca de la columna principal para que las primeras fases ya muestren barrido
        cycle = self._wave_span + bw + 6
        wave_pos = (phase - self._index * 2) % cycle - bw + self._primary_cell.offset
        # Envolver sobre el ancho total cuando supera el final para barrer también # y portada
        if wave_pos > self._wave_span + 2:
            wave_pos -= cycle
        for cell in self._ascii_cells:
            cell.render(wave_pos, band, static=False)
        self._safe_update(self)

    async def start_pulse(self) -> None:
        """Compatibilidad unitaria: corre el barrido ASCII sobre esta sola fila."""
        self._pulse_task = asyncio.current_task()
        try:
            page = self.page
        except Exception:
            page = None
        if is_reduced_motion(page, reduced_motion=self._reduced_motion):
            self.render_ascii_frame(0, static=True)
            return
        phase = 0
        try:
            while True:
                self.render_ascii_frame(phase)
                phase += 1
                await asyncio.sleep(_ASCII_WAVE_STEP_S)
        except asyncio.CancelledError:
            pass

    def stop_pulse(self) -> None:
        if self._pulse_task:
            self._pulse_task.cancel()
            self._pulse_task = None
        try:
            self._reset_reveal()
            self.scale = 1.0
        except Exception:
            pass


async def _run_shared_skeleton_wave(skeletons: list[_BaseSkeletonRow]) -> None:
    """Loop único compartido que anima la banda diagonal ascii-reveal sobre todas las filas."""
    if not skeletons:
        return
    try:
        page = skeletons[0].page
    except Exception:
        page = None
    reduced = is_reduced_motion(page, reduced_motion=skeletons[0]._reduced_motion)
    if reduced:
        for sk in skeletons:
            sk.render_ascii_frame(0, static=True)
        return
    phase = 0
    try:
        while True:
            for sk in skeletons:
                sk.render_ascii_frame(phase)
            phase += 1
            await asyncio.sleep(_ASCII_WAVE_STEP_S)
    except asyncio.CancelledError:
        pass


def start_skeleton_pulse_tasks(
    skeletons: list[_BaseSkeletonRow],
    tasks: list[asyncio.Task],
) -> None:
    """Lanza un único loop compartido de ascii-reveal solo si hay event loop activo."""
    if tasks or not skeletons:
        return
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    tasks.append(loop.create_task(_run_shared_skeleton_wave(list(skeletons))))


def stop_skeleton_pulse_tasks(
    skeletons: list[_BaseSkeletonRow],
    tasks: list[asyncio.Task],
) -> None:
    """Detiene y cancela todas las tareas de pulso skeleton de forma segura."""
    for sk in skeletons:
        try:
            sk.stop_pulse()
        except Exception:
            pass
    for task in tasks:
        try:
            if not task.done():
                task.cancel()
        except Exception:
            pass
    tasks.clear()


def _build_column_cells(
    index: int,
    *,
    thumb_sz: int,
    num_width: int = 28,
) -> tuple[
    ft.Container,
    ft.Container,
    ft.Container,
    ft.Container,
    ft.Container,
    _AsciiCell,
    list[_AsciiCell],
]:
    """Construye las 5 columnas base (#, portada, título+artista, álbum, duración)."""
    title_len = _ASCII_ROW_LENGTHS[index % len(_ASCII_ROW_LENGTHS)]
    sub_len = _ASCII_SUB_LENGTHS[index % len(_ASCII_SUB_LENGTHS)]
    album_len = _ASCII_ALBUM_LENGTHS[index % len(_ASCII_ALBUM_LENGTHS)]

    num_cell = _AsciiCell("░░", offset=0, size=FS_META, base_color=DECOR_LINE)
    thumb_box, cover_cells = _build_cover_ascii_box(thumb_sz)
    title_cell = _AsciiCell(
        _ASCII_BASE_PATTERN[:title_len],
        offset=6,
        size=FS_SM,
        base_color=BORDER_MUTED,
    )
    sub_cell = _AsciiCell(
        _ASCII_BASE_PATTERN[1 : 1 + sub_len],
        offset=8,
        size=FS_META,
        base_color=DECOR_LINE,
    )
    album_offset = 6 + title_len + 2
    album_cell = _AsciiCell(
        _ASCII_BASE_PATTERN[2 : 2 + album_len],
        offset=album_offset,
        size=FS_META,
        base_color=BORDER_MUTED,
    )
    dur_offset = album_offset + album_len + 2
    dur_cell = _AsciiCell(
        "░░:░░",
        offset=dur_offset,
        size=FS_META,
        base_color=DECOR_LINE,
        text_align=ft.TextAlign.RIGHT,
    )

    num_col = ft.Container(width=num_width, alignment=ft.Alignment.CENTER_LEFT, content=num_cell.text)
    title_col = ft.Container(
        expand=3,
        alignment=ft.Alignment.CENTER_LEFT,
        content=ft.Column(
            controls=[title_cell.text, sub_cell.text],
            spacing=3,
            alignment=ft.MainAxisAlignment.CENTER,
            tight=True,
        ),
    )
    album_col = ft.Container(expand=2, alignment=ft.Alignment.CENTER_LEFT, content=album_cell.text)
    dur_col = ft.Container(width=48, alignment=ft.Alignment.CENTER_RIGHT, content=dur_cell.text)

    cells = [num_cell, *cover_cells, title_cell, sub_cell, album_cell, dur_cell]
    return num_col, thumb_box, title_col, album_col, dur_col, title_cell, cells


class SkeletonRow(_BaseSkeletonRow):
    """Fila skeleton ASCII alineada a las 7 columnas de Gestión."""

    def __init__(self, _index: int, *, show_album: bool = True, reduced_motion: bool | None = None):
        (
            self._num,
            self._thumb,
            self._title,
            self._album,
            self._dur,
            primary_cell,
            cells,
        ) = _build_column_cells(_index, thumb_sz=55, num_width=TRACK_POSITION_W)
        self._album.visible = bool(show_album)

        tail_offset = cells[-1].offset + len(cells[-1].base) + 1
        status_cell = _AsciiCell("░", offset=tail_offset, size=FS_META, base_color=DECOR_LINE)
        chk_cell = _AsciiCell("[░]", offset=tail_offset + 2, size=FS_META, base_color=DECOR_LINE)
        self._status = ft.Container(width=64, alignment=ft.Alignment.CENTER, content=status_cell.text)
        self._chk = ft.Container(width=32, alignment=ft.Alignment.CENTER, content=chk_cell.text)
        cells.extend([status_cell, chk_cell])

        _row = ft.Row(
            controls=[self._chk, self._num, self._thumb, self._title, self._album, self._dur, self._status],
            spacing=SPACE_4,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        super().__init__(
            _index,
            row=_row,
            padding=ft.Padding.symmetric(horizontal=16, vertical=4),
            primary_cell=primary_cell,
            ascii_cells=cells,
            reduced_motion=reduced_motion,
        )

    def set_album_visible(self, visible: bool, *, update: bool = True) -> None:
        """Sincroniza la columna Álbum con el estado del panel de cola (D26)."""
        want = bool(visible)
        if self._album.visible == want:
            return
        self._album.visible = want
        if update:
            try:
                self._album.update()
            except Exception:
                pass


class PreviewSkeletonRow(_BaseSkeletonRow):
    """Fila skeleton ASCII espejo de Preview (5 columnas, sin Estado/Sel)."""

    def __init__(self, _index: int, *, reduced_motion: bool | None = None):
        (
            self._num,
            self._thumb,
            self._title,
            self._album,
            self._dur,
            primary_cell,
            cells,
        ) = _build_column_cells(_index, thumb_sz=55, num_width=TRACK_POSITION_W)

        _row = ft.Row(
            controls=[self._num, self._thumb, self._title, self._album, self._dur],
            spacing=SPACE_4,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        super().__init__(
            _index,
            row=_row,
            padding=ft.Padding.symmetric(horizontal=16, vertical=4),
            primary_cell=primary_cell,
            ascii_cells=cells,
            reduced_motion=reduced_motion,
        )


class LibrarySkeletonRow(_BaseSkeletonRow):
    """Fila skeleton ASCII alineada a las 6 columnas del detalle de Biblioteca."""

    def __init__(self, _index: int, *, compact: bool = False, reduced_motion: bool | None = None):
        (
            self._num,
            self._thumb,
            self._title,
            self._album,
            self._dur,
            primary_cell,
            cells,
        ) = _build_column_cells(_index, thumb_sz=48)
        self._num.visible = self._album.visible = not compact

        tail_offset = cells[-1].offset + len(cells[-1].base) + 1
        action_cell = _AsciiCell("···", offset=tail_offset, size=FS_META, base_color=DECOR_LINE)
        self._action = ft.Container(width=32, alignment=ft.Alignment.CENTER, content=action_cell.text)
        cells.append(action_cell)

        _row = ft.Row(
            controls=[self._num, self._thumb, self._title, self._album, self._dur, self._action],
            spacing=SPACE_2 if compact else SPACE_4,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        super().__init__(
            _index,
            row=_row,
            padding=ft.Padding.symmetric(horizontal=12, vertical=6),
            primary_cell=primary_cell,
            ascii_cells=cells,
            reduced_motion=reduced_motion,
        )
