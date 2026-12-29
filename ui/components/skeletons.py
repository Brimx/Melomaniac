"""Filas skeleton ASCII por columnas con onda diagonal compartida y soporte de reduced-motion."""

from __future__ import annotations

import asyncio
import os
from typing import Optional

import flet as ft

from ui.theme.fonts import mono_family
from ui.theme.tokens import (
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    BORDER_ROW,
    ROW_DIVIDER_W,
    DECOR_LINE,
    FLOW_ART_SIZE,
    FS_META,
    FS_SM,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SPACE_5,
    TEXT_MUTED,
    TRACK_POSITION_W,
)

# Altura fija de fila para cálculos de virtualización
ITEM_H = 64

# Patrón determinista estilo ascii-reveal (dither/scan) por columnas en 3 TextSpan por celda
_ASCII_BASE_PATTERN = "░░░░▒░░░▒░░░░▒░░░▒░░░░▒░░░▒░░░░▒░░░▒░░░░▒░░░"
_ASCII_BAND_GLYPHS = ("▒▓▓█▓▒", "▓█▓▒░", "▒▓█▓▒")
_ASCII_ROW_LENGTHS = (32, 26, 34, 28, 31, 24, 30, 27)
_ASCII_SUB_LENGTHS = (22, 17, 24, 19, 21, 16, 23, 18)
_ASCII_ALBUM_LENGTHS = (24, 19, 26, 21, 25, 18, 22, 20)
_ASCII_WAVE_STEP_S = 0.115
_REDUCED_MOTION_TRUTHY = frozenset({"1", "true", "yes", "on", "reduce"})
_REDUCED_MOTION_FALSY = frozenset({"0", "false", "no", "off"})


def _control_page(ctrl: ft.Control | None) -> ft.Page | None:
    """Devuelve la página si el control está montado; None en caso contrario."""
    if ctrl is None:
        return None
    try:
        return getattr(ctrl, "page", None)
    except Exception:
        return None


def _skeleton_base_color() -> str:
    """Color base uniforme para todos los glifos ASCII del skeleton (legible en oscuro y Washi)."""
    from ui.theme import tokens as _tok

    return ft.Colors.with_opacity(0.42, _tok.TEXT_MUTED)


def _skeleton_accent_color() -> str:
    """Color de acento vivo del tema activo para la banda del barrido ASCII."""
    from ui.theme import tokens as _tok

    return _tok.ACCENT


class _AsciiCell:
    """Celda monoespaciada de 3 TextSpan que participa en el barrido diagonal de la fila."""

    __slots__ = ("base", "offset", "span_left", "span_band", "span_right", "text")

    def __init__(
        self,
        base: str,
        *,
        offset: int,
        size: int = FS_META,
        base_color: str | None = None,
        accent_color: str | None = None,
        text_align: ft.TextAlign = ft.TextAlign.LEFT,
    ) -> None:
        self.base = base
        self.offset = offset
        resolved_base = base_color or _skeleton_base_color()
        resolved_accent = accent_color or _skeleton_accent_color()
        font = mono_family("regular")
        self.span_left = ft.TextSpan(
            base,
            style=ft.TextStyle(color=resolved_base, font_family=font, size=size),
        )
        self.span_band = ft.TextSpan(
            "",
            style=ft.TextStyle(color=resolved_accent, font_family=font, size=size),
        )
        self.span_right = ft.TextSpan(
            "",
            style=ft.TextStyle(color=resolved_base, font_family=font, size=size),
        )
        self.text = ft.Text(
            spans=[self.span_left, self.span_band, self.span_right],
            size=size,
            color=TEXT_MUTED,
            font_family=font,
            text_align=text_align,
            no_wrap=True,
            overflow=ft.TextOverflow.CLIP,
            max_lines=1,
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


def _build_cover_ascii_box(thumb_sz: int, *, lead_offset: int = 0) -> tuple[ft.Container, list[_AsciiCell]]:
    """Bloque ASCII alineado a la miniatura de portada (3 líneas centradas)."""
    from ui.theme import tokens as _tok

    cols = 5 if thumb_sz >= 52 else 4
    lines = (
        _ASCII_BASE_PATTERN[:cols],
        "░▒▓▒░"[:cols],
        _ASCII_BASE_PATTERN[2 : 2 + cols],
    )
    cells = [
        _AsciiCell(
            line,
            offset=lead_offset + 2 + idx,
            size=FS_META,
            text_align=ft.TextAlign.CENTER,
        )
        for idx, line in enumerate(lines)
    ]
    box = ft.Container(
        width=thumb_sz,
        height=thumb_sz,
        border_radius=_tok.RADIUS_ART,
        bgcolor=_tok.BG_SURFACE,
        border=ft.Border.all(0.5, _tok.BORDER_ROW),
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
    """Base compartida para skeletons ASCII con onda diagonal y soporte de reduced-motion."""

    def __init__(
        self,
        _index: int,
        *,
        content: ft.Control | None = None,
        row: ft.Row | None = None,
        padding: ft.Padding,
        primary_cell: _AsciiCell,
        ascii_cells: list[_AsciiCell],
        height: int | None = ITEM_H,
        bgcolor: str | None = None,
        border: ft.Border | None = None,
        border_radius: int | None = None,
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

        body = content if content is not None else row
        row_border = border if border is not None else ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW))
        super().__init__(
            height=height,
            padding=padding,
            bgcolor=bgcolor,
            border=row_border,
            border_radius=border_radius,
            content=body,
            opacity=1.0,
            scale=1.0,
        )

    def _safe_update(self, ctrl: ft.Control | None = None) -> None:
        target = ctrl if ctrl is not None else self
        if _control_page(target) is None:
            return
        try:
            target.update()
        except Exception:
            pass

    def _reset_reveal(self) -> None:
        for cell in self._ascii_cells:
            cell.render(0, "", static=True)

    def render_ascii_frame(self, phase: int, *, static: bool = False, notify: bool = True) -> None:
        """Actualiza todas las celdas ASCII de la fila con una onda diagonal continua."""
        if static or self._wave_span <= 0:
            self._reset_reveal()
            if notify:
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
        if notify:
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
    """Loop único compartido que anima la banda diagonal ascii-reveal sobre filas montadas."""
    if not skeletons:
        return
    reduced_checked = False
    first_page: ft.Page | None = None
    for sk in skeletons:
        first_page = _control_page(sk)
        if first_page is not None:
            break
    if first_page is not None:
        reduced_checked = True
        if is_reduced_motion(first_page, reduced_motion=skeletons[0]._reduced_motion):
            for sk in skeletons:
                sk.render_ascii_frame(0, static=True)
            return
    elif is_reduced_motion(None, reduced_motion=skeletons[0]._reduced_motion):
        for sk in skeletons:
            sk.render_ascii_frame(0, static=True)
        return
    phase = 0
    had_mounted = False
    unmounted_streak = 0
    try:
        while True:
            mounted = [sk for sk in skeletons if _control_page(sk) is not None]
            if mounted:
                had_mounted = True
                unmounted_streak = 0
            elif had_mounted:
                unmounted_streak += 1
                if unmounted_streak >= 6:
                    break
                await asyncio.sleep(_ASCII_WAVE_STEP_S)
                continue
            if mounted and not reduced_checked:
                reduced_checked = True
                if is_reduced_motion(_control_page(mounted[0]), reduced_motion=skeletons[0]._reduced_motion):
                    for sk in mounted:
                        sk.render_ascii_frame(0, static=True)
                    return
            if mounted:
                parent = getattr(mounted[0], "parent", None)
                shared_parent = (
                    parent
                    if parent is not None
                    and _control_page(parent) is not None
                    and all(getattr(sk, "parent", None) is parent for sk in mounted)
                    and hasattr(parent, "update")
                    else None
                )
                if shared_parent is not None:
                    for sk in mounted:
                        sk.render_ascii_frame(phase, notify=False)
                    try:
                        shared_parent.update()
                    except Exception:
                        for sk in mounted:
                            sk._safe_update(sk)
                else:
                    for sk in mounted:
                        sk.render_ascii_frame(phase, notify=True)
            phase += 1
            await asyncio.sleep(_ASCII_WAVE_STEP_S)
    except asyncio.CancelledError:
        pass


def start_skeleton_pulse_tasks(
    skeletons: list[_BaseSkeletonRow],
    tasks: list[asyncio.Task],
) -> None:
    """Lanza un único loop compartido de ascii-reveal solo si hay event loop activo."""
    tasks[:] = [task for task in tasks if not task.done()]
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
    lead_offset: int = 0,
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

    num_cell = _AsciiCell("░░", offset=lead_offset, size=FS_META)
    thumb_box, cover_cells = _build_cover_ascii_box(thumb_sz, lead_offset=lead_offset)
    title_offset = lead_offset + 6
    title_cell = _AsciiCell(
        _ASCII_BASE_PATTERN[:title_len],
        offset=title_offset,
        size=FS_SM,
    )
    sub_cell = _AsciiCell(
        _ASCII_BASE_PATTERN[1 : 1 + sub_len],
        offset=title_offset + 2,
        size=FS_META,
    )
    album_offset = title_offset + title_len + 2
    album_cell = _AsciiCell(
        _ASCII_BASE_PATTERN[2 : 2 + album_len],
        offset=album_offset,
        size=FS_META,
    )
    dur_offset = album_offset + album_len + 2
    dur_cell = _AsciiCell(
        "░░:░░",
        offset=dur_offset,
        size=FS_META,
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
    """Fila skeleton ASCII alineada a Gestión (adaptativa en móvil compacto)."""

    def __init__(
        self,
        _index: int,
        *,
        show_album: bool = True,
        compact: bool | None = None,
        reduced_motion: bool | None = None,
    ):
        from ui.components.base import compact_ui

        is_compact = compact_ui() if compact is None else bool(compact)
        chk_cell = _AsciiCell("[░]", offset=0, size=FS_META)
        self._chk = ft.Container(width=32, alignment=ft.Alignment.CENTER, content=chk_cell.text)
        (
            self._num,
            self._thumb,
            self._title,
            self._album,
            self._dur,
            primary_cell,
            cells,
        ) = _build_column_cells(
            _index,
            thumb_sz=48 if is_compact else 55,
            num_width=TRACK_POSITION_W,
            lead_offset=4,
        )
        self._album.visible = bool(show_album) and not is_compact

        tail_offset = cells[-1].offset + len(cells[-1].base) + 1
        status_cell = _AsciiCell("░", offset=tail_offset, size=FS_META)
        self._status = ft.Container(width=64, alignment=ft.Alignment.CENTER, content=status_cell.text)
        self._chk_cell = chk_cell
        self._status_cell = status_cell
        cells = [chk_cell, *cells, status_cell]

        if is_compact:
            row_controls = [self._chk, self._thumb, self._title, self._dur]
            row_spacing = SPACE_2
            row_pad = ft.Padding.symmetric(horizontal=12, vertical=4)
        else:
            row_controls = [self._chk, self._num, self._thumb, self._title, self._album, self._dur, self._status]
            row_spacing = SPACE_4
            row_pad = ft.Padding.symmetric(horizontal=16, vertical=4)
        _row = ft.Row(
            controls=row_controls,
            spacing=row_spacing,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        super().__init__(
            _index,
            row=_row,
            padding=row_pad,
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
    """Fila skeleton ASCII espejo de Preview (adaptativa en móvil compacto)."""

    def __init__(self, _index: int, *, compact: bool | None = None, reduced_motion: bool | None = None):
        from ui.components.base import compact_ui

        is_compact = compact_ui() if compact is None else bool(compact)
        (
            self._num,
            self._thumb,
            self._title,
            self._album,
            self._dur,
            primary_cell,
            cells,
        ) = _build_column_cells(
            _index,
            thumb_sz=48 if is_compact else 55,
            num_width=TRACK_POSITION_W,
        )
        if is_compact:
            row_controls = [self._thumb, self._title, self._dur]
            row_spacing = SPACE_2
            row_pad = ft.Padding.symmetric(horizontal=12, vertical=4)
        else:
            row_controls = [self._num, self._thumb, self._title, self._album, self._dur]
            row_spacing = SPACE_4
            row_pad = ft.Padding.symmetric(horizontal=16, vertical=4)

        _row = ft.Row(
            controls=row_controls,
            spacing=row_spacing,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        super().__init__(
            _index,
            row=_row,
            padding=row_pad,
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


def _build_flow_cover_ascii(box: int) -> tuple[ft.Container, list[_AsciiCell]]:
    """Bloque de portada ASCII limpio alineado al estilo de LibrarySkeletonRow."""
    cols = 10 if box >= 180 else 7
    lines = (
        _ASCII_BASE_PATTERN[:cols],
        "░▒▓█▓▒░▒▓▒"[:cols],
        _ASCII_BASE_PATTERN[2 : 2 + cols],
    )
    cells = [
        _AsciiCell(
            line,
            offset=idx * 2,
            size=FS_META,
            base_color=DECOR_LINE,
            text_align=ft.TextAlign.CENTER,
        )
        for idx, line in enumerate(lines)
    ]
    cover = ft.Container(
        width=box,
        height=box,
        border_radius=RADIUS_SM,
        bgcolor=BG_SURFACE,
        border=ft.Border.all(0.5, BORDER_ROW),
        alignment=ft.Alignment.CENTER,
        content=ft.Column(
            controls=[c.text for c in cells],
            spacing=2,
            alignment=ft.MainAxisAlignment.CENTER,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            tight=True,
        ),
    )
    return cover, cells


class FlowSkeletonCard(_BaseSkeletonRow):
    """Tarjeta skeleton ASCII reutilizable para carga y cambio de mezcla en Flow."""

    def __init__(self, *, compact: bool = False, reduced_motion: bool | None = None):
        cover_box, cover_cells = _build_flow_cover_ascii(FLOW_ART_SIZE)
        cover_wrap = ft.Container(cover_box, alignment=ft.Alignment.CENTER)
        title_cell = _AsciiCell(_ASCII_BASE_PATTERN[:24], offset=6, size=FS_SM, base_color=BORDER_MUTED)
        sub_cell = _AsciiCell(_ASCII_BASE_PATTERN[2:20], offset=8, size=FS_META, base_color=DECOR_LINE)
        reason_cell = _AsciiCell(_ASCII_BASE_PATTERN[1:28], offset=10, size=FS_META, base_color=BORDER_MUTED)
        sources_cell = _AsciiCell(_ASCII_BASE_PATTERN[3:19], offset=12, size=FS_META, base_color=DECOR_LINE)
        btn_primary = _AsciiCell(_ASCII_BASE_PATTERN[:10], offset=14, size=FS_META, base_color=BORDER_MUTED)
        btn_secondary = _AsciiCell(_ASCII_BASE_PATTERN[1:9], offset=18, size=FS_META, base_color=DECOR_LINE)
        actions_row = ft.Row(
            controls=[
                ft.Container(
                    content=btn_primary.text,
                    height=32,
                    padding=ft.Padding.symmetric(horizontal=SPACE_3),
                    alignment=ft.Alignment.CENTER,
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(1, BORDER_MUTED),
                    border_radius=RADIUS_SHARP,
                ),
                ft.Container(
                    content=btn_secondary.text,
                    height=32,
                    padding=ft.Padding.symmetric(horizontal=SPACE_3),
                    alignment=ft.Alignment.CENTER,
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(1, BORDER_ROW),
                    border_radius=RADIUS_SHARP,
                ),
            ],
            spacing=SPACE_2,
            wrap=True,
        )
        info = ft.Column(
            controls=[title_cell.text, sub_cell.text, reason_cell.text, sources_cell.text, actions_row],
            spacing=SPACE_2 if compact else SPACE_3,
            tight=True,
        )
        if compact:
            body: ft.Control = ft.Column([cover_wrap, info], spacing=SPACE_3, tight=True)
        else:
            info.expand = True
            cover_wrap.width = FLOW_ART_SIZE
            body = ft.Row(
                [cover_wrap, info],
                spacing=SPACE_5,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )

        thumb_cells = [
            _AsciiCell("░░░░", offset=20 + idx * 2, size=FS_META, base_color=DECOR_LINE, text_align=ft.TextAlign.CENTER)
            for idx in range(4)
        ]
        thumbs_row = ft.Row(
            controls=[
                ft.Container(
                    width=52,
                    height=52,
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(0.5, BORDER_ROW),
                    border_radius=RADIUS_SHARP,
                    alignment=ft.Alignment.CENTER,
                    content=cell.text,
                )
                for cell in thumb_cells
            ],
            spacing=SPACE_2,
            scroll=ft.ScrollMode.AUTO,
        )
        card = ft.Container(
            content=body,
            padding=SPACE_4,
            bgcolor=BG_PANEL,
            border_radius=RADIUS_SHARP,
            border=ft.Border.all(1, BORDER_MUTED),
        )
        cells = [*cover_cells, title_cell, sub_cell, reason_cell, sources_cell, btn_primary, btn_secondary, *thumb_cells]
        super().__init__(
            0,
            content=ft.Column([card, thumbs_row], spacing=SPACE_3, tight=True),
            padding=ft.Padding.all(0),
            primary_cell=title_cell,
            ascii_cells=cells,
            height=None,
            border=ft.Border.all(0, BG_PANEL),
            reduced_motion=reduced_motion,
        )
        self._compact = compact
        self._cover_box = cover_box
        self._thumbs_row = thumbs_row
