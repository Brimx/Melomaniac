"""ui/components/surfaces.py — Superficies, bordes, foco, rótulos e insignias."""

from __future__ import annotations

import weakref

from typing import Sequence

import flet as ft

from core.i18n import t
from ui.components.base import safe_update
from ui.components.buttons import _ghost_btn
from ui.components.scaling import FONT, effective_focus_ring_width
from ui.theme.fonts import FONT_HEADLINE_BOLD, font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    BORDER_ROW,
    ERROR_COL,
    FOCUS_RING_OFFSET,
    FS_META,
    HANKO,
    PAPER_BG,
    PAPER_CANTO_PX,
    PAPER_LIFT,
    POPOVER_BLUR,
    POPOVER_OFFSET_Y,
    POPOVER_OPACITY,
    POPOVER_SPREAD,
    RADIUS_SHARP,
    ROW_DIVIDER_W,
    SEAL_COLOR,
    SELECTION_BAR_W,
    SHADOW_INK,
    SHADOW_INK_2,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

_TEXTURE_BYTES: dict[str, bytes] = {}
_ACRYLIC_NOISE_BYTES: bytes | None = None


def acrylic_noise_decoration(opacity: float = 0.045) -> ft.DecorationImage | None:
    """Micro-grano fino tipo Acrylic (0 CPU/frame; tile 64×64 cacheado en RAM)."""
    global _ACRYLIC_NOISE_BYTES
    if _ACRYLIC_NOISE_BYTES is None:
        from pathlib import Path

        tile = Path(__file__).resolve().parents[2] / "resources" / "acrylic_noise.png"
        if not tile.is_file():
            return None
        try:
            _ACRYLIC_NOISE_BYTES = tile.read_bytes()
        except OSError:
            return None
    return ft.DecorationImage(
        src=_ACRYLIC_NOISE_BYTES,
        fit=ft.BoxFit.NONE,
        repeat=ft.ImageRepeat.REPEAT,
        opacity=max(0.0, min(1.0, float(opacity))),
    )


def texture_decoration(pattern: str, opacity: float) -> ft.DecorationImage | None:
    """``DecorationImage`` con el patrón repetido (0 CPU/frame)."""
    data = _TEXTURE_BYTES.get(pattern)
    if data is None:
        from pathlib import Path

        name = "seigaiha" if pattern == "sei" else pattern
        tile = Path(__file__).resolve().parents[2] / "resources" / f"{name}.png"
        try:
            data = _TEXTURE_BYTES[pattern] = tile.read_bytes()
        except OSError:
            return None
    return ft.DecorationImage(
        src=data,
        fit=ft.BoxFit.NONE,
        repeat=ft.ImageRepeat.REPEAT,
        opacity=max(0.0, min(1.0, float(opacity))),
    )


def seigaiha_decoration(opacity: float = 0.08) -> ft.DecorationImage | None:
    """Patrón de las cabeceras: el elegido en Apariencia, o Seigaiha sin textura."""
    from services import settings_store

    pattern = settings_store.get_bg_texture()
    return texture_decoration("sei" if pattern == "none" else pattern, opacity)


def _section_label(text: str) -> ft.Text:
    """
    Crea un label de sección con tipografía uppercase y letter-spacing.
    
    Utilizado para encabezados de secciones y categorías en la UI.
    Implementa tipografía condensada con tracking amplio (1.4px) para
    máxima legibilidad en tamaños pequeños.
    
    Args:
        text: Texto del label (se renderiza en uppercase automáticamente).
    
    Returns:
        Componente ft.Text configurado con estilos de sección.
    
    Example:
        >>> label = _section_label("PLAYLISTS")
        >>> # Renderiza: "PLAYLISTS" en gris dim con tracking amplio
    
    Note:
        El letter-spacing de 1.4px es crítico para legibilidad en
        tamaños de fuente pequeños (9pt). Sin tracking, las letras
        uppercase se perciben aglomeradas.
    """
    return ft.Text(
        text, size=FS_META, color=TEXT_MUTED,
        font_family=FONT_HEADLINE_BOLD,
        style=ft.TextStyle(letter_spacing=1.4),
        opacity=1.0,
    )


def section_label(text: str) -> ft.Text:
    """Alias público de _section_label para reutilizar sin guion bajo."""
    return _section_label(text)


def _status_icon(status: str) -> ft.Control:
    """
    Retorna un icono de estado para tracking visual de transferencias.
    
    Mapea estados de transferencia a iconos y colores semánticos:
    - found: Check verde (canción encontrada en plataforma destino)
    - not_found: X roja (canción no encontrada)
    - searching: Loop azul (búsqueda en progreso)
    - transferred: Cloud verde (transferencia completada)
    - error: Error rojo (fallo en transferencia)
    - pending: Radio button gris (pendiente de procesar)
    - local_pending: Folder naranja (cargado desde archivo local)
    - revision_necesaria: Flag naranja (requiere revisión manual)
    
    Args:
        status: String identificando el estado de la canción.
    
    Returns:
        Componente ft.Icon con icono y color apropiados.
    
    Example:
        >>> icon = _status_icon("found")
        >>> # Retorna: Icono de check verde
        >>> icon = _status_icon("revision_necesaria")
        >>> # Retorna: Icono de flag naranja
    
    Note:
        Los colores semánticos son críticos para escaneo visual rápido
        en listas largas de canciones. Verde = éxito, Rojo = error,
        Naranja = atención requerida, Azul = en progreso, Gris = pendiente.
        
        El tamaño de 15px está optimizado para alineación vertical con
        texto de 13-14px en filas de canciones.
    """
    icons = {
        "found":                (PIcons.CHECK_CIRCLE,     SUCCESS,   True),
        "not_found":            (PIcons.X,                ERROR_COL, False),
        "searching":            (PIcons.ARROWS_CLOCKWISE, ACCENT,    False),
        "transferred":          (PIcons.CHECK_CIRCLE,     SUCCESS,   True),
        "error":                (PIcons.WARNING_CIRCLE,   ERROR_COL, True),
        "pending":              (PIcons.CLOCK,            TEXT_MUTED, False),
        "local_pending":        (PIcons.FOLDER,           WARNING,   False),
        "revision_necesaria":   (PIcons.WARNING,          WARNING,   True),
    }
    ico, col, fill = icons.get(status, (PIcons.CLOCK, TEXT_MUTED, False))
    return app_icon(ico, color=col, size=15, fill=fill)


# ── Relieve de papel, selección, chips y foco ─────────────────────


def _shadow_base() -> str:
    """Base oscura real para sombras: en tema claro BG_DEEP es crema y no contrasta."""
    from ui.theme import tokens as _tok

    return _tok.TEXT_PRIMARY if _tok.is_light_theme() else _tok.BG_DEEP


def popover_shadow() -> ft.BoxShadow:
    """Sombra ambiental de menús superpuestos al lienzo."""
    return ft.BoxShadow(
        blur_radius=POPOVER_BLUR,
        spread_radius=POPOVER_SPREAD,
        color=ft.Colors.with_opacity(POPOVER_OPACITY, _shadow_base()),
        offset=ft.Offset(0, POPOVER_OFFSET_Y),
    )


def paper_shadow(
    layers: int = 1,
    lift: float = PAPER_LIFT,
    *,
    pressed: bool = False,
) -> list[ft.BoxShadow]:
    """Sombra dura con luz única arriba-izquierda (+x, +y) según gramática del demo."""
    if pressed:
        return [
            ft.BoxShadow(
                blur_radius=0,
                spread_radius=0,
                offset=ft.Offset(1, 1),
                color=SHADOW_INK,
            )
        ]
    shadows = [
        ft.BoxShadow(
            blur_radius=0,
            spread_radius=0,
            offset=ft.Offset(lift, lift),
            color=SHADOW_INK,
        )
    ]
    if layers >= 2:
        shadows.append(
            ft.BoxShadow(
                blur_radius=0,
                spread_radius=0,
                offset=ft.Offset(lift * 2, lift * 2),
                color=SHADOW_INK_2,
            )
        )
    return shadows


def paper_border(
    color: str = BORDER_CONTROL,
    *,
    canto_color: str = BORDER_LIGHT,
    side_width: float = 0.8,
    canto_width: float = PAPER_CANTO_PX,
) -> ft.Border:
    """Borde de hoja con filete inferior (canto de 2 px) para tarjetas y platters.

    En presets redondeados (``RADIUS_SHARP > 3``) usa borde uniforme porque
    Flutter no aplica ``border_radius`` a ``Border`` con lados de distinto grosor.
    """
    from ui.theme import tokens as _tok

    if _tok.RADIUS_SHARP > 3:
        return ft.Border.all(1.0, color)
    return ft.Border(
        left=ft.BorderSide(side_width, color),
        top=ft.BorderSide(side_width, color),
        right=ft.BorderSide(side_width, color),
        bottom=ft.BorderSide(canto_width, canto_color),
    )


def apply_paper_relief(
    control: ft.Container,
    *,
    layers: int = 1,
    lift: float = PAPER_LIFT,
    border_color: str = BORDER_CONTROL,
    canto_color: str = BORDER_LIGHT,
    side_width: float = 0.8,
    canto: bool = True,
    pressed: bool = False,
) -> ft.Container:
    """Aplica sombra dura (+x, +y) y canto inferior de 2 px a un ``ft.Container``."""
    from ui.theme import tokens as _tok

    control._paper_relief_args = {  # type: ignore[attr-defined]
        "layers": layers,
        "lift": lift,
        "border_color": border_color,
        "canto_color": canto_color,
        "side_width": side_width,
        "canto": canto,
        "pressed": pressed,
    }
    if _tok.RADIUS_SHARP > 3:
        control.shadow = [
            ft.BoxShadow(
                blur_radius=12 if layers >= 2 else 8,
                spread_radius=0,
                offset=ft.Offset(0, 3 if not pressed else 1),
                color=ft.Colors.with_opacity(0.28, _tok.BG_DEEP),
            )
        ]
        control.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
    else:
        control.shadow = paper_shadow(layers=layers, lift=lift, pressed=pressed)
    if canto:
        control.border = paper_border(
            border_color,
            canto_color=canto_color,
            side_width=side_width,
        )
    return control


def selection_border(
    selected: bool,
    *,
    base_color: str | None = None,
    bar_color: str | None = None,
    bar_width: float = SELECTION_BAR_W,
    bottom_width: float = ROW_DIVIDER_W,
) -> ft.Border:
    """Marca de selección de 2 px a la izquierda sin fondo tintado en filas."""
    resolved_base = BORDER_ROW if base_color is None else base_color
    resolved_bar = ACCENT if bar_color is None else bar_color
    if not selected:
        return ft.Border(
            left=ft.BorderSide(bar_width, ft.Colors.TRANSPARENT),
            bottom=ft.BorderSide(bottom_width, resolved_base),
        )
    return ft.Border(
        left=ft.BorderSide(bar_width, resolved_bar),
        bottom=ft.BorderSide(bottom_width, resolved_base),
    )

EXPLICIT_GLYPH = "禁"

EXPLICIT_LETTER = "E"


def _resolve_explicit_badge_style(style: str | None = None) -> str:
    if style in ("hanko", "letter"):
        return style
    from services import settings_store
    return settings_store.get_explicit_badge_style()


def sync_explicit_badge(badge: ft.Container, *, style: str | None = None) -> ft.Container:
    """Aplica el estilo activo (``hanko`` 禁 o ``letter`` E) y tooltip a un badge explícito."""
    resolved = _resolve_explicit_badge_style(style)
    badge.tooltip = t("components.explicit_badge.tooltip")
    if resolved == "letter":
        badge.bgcolor = BG_SURFACE
        badge.border = ft.Border.all(0.8, BORDER_LIGHT)
        badge.rotate = ft.Rotate(0.0)
        glyph_ctrl = ft.Text(
            EXPLICIT_LETTER,
            size=9,
            color=TEXT_MUTED,
            font_family=mono_family("bold"),
        )
    else:
        badge.bgcolor = SEAL_COLOR
        badge.border = None
        badge.rotate = ft.Rotate(-0.05)
        glyph_ctrl = ft.Text(
            EXPLICIT_GLYPH,
            size=9,
            color=PAPER_BG,
            font_family=font_family_for(EXPLICIT_GLYPH, "bold"),
        )
    badge.content = glyph_ctrl
    return badge


def explicit_badge(*, style: str | None = None, visible: bool = True) -> ft.Container:
    """Etiqueta compacta de contenido explícito (sello hanko 禁 o letra E)."""
    badge = ft.Container(
        width=15,
        height=15,
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment.CENTER,
        visible=visible,
    )
    return sync_explicit_badge(badge, style=style)


def title_line_with_explicit(title_text: ft.Text, is_explicit: bool) -> ft.Control:
    """Devuelve ``title_text`` o una fila con la etiqueta explícita junto al título."""
    if not is_explicit:
        return title_text
    title_text.expand = True
    return ft.Row(
        controls=[explicit_badge(), title_text],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )


def status_chip(
    label: str,
    *,
    kind: str = "neutral",
    icon: str | None = None,
) -> ft.Container:
    """Chip de estado compacto (``ok``/``warn``/``err``/``accent``/``neutral``)."""
    palette = {
        "ok": SUCCESS,
        "warn": WARNING,
        "err": ERROR_COL,
        "accent": ACCENT,
        "neutral": TEXT_MUTED,
    }
    fg = palette.get(kind, TEXT_MUTED)
    border_col = fg if kind != "neutral" else BORDER_LIGHT
    controls: list[ft.Control] = []
    if icon:
        is_glyph = len(icon) == 1 and ord(icon) >= 0xE000
        controls.append(
            app_icon(icon, size=12, color=fg)
            if is_glyph
            else ft.Icon(icon, size=12, color=fg)
        )
    controls.append(
        ft.Text(
            label.upper(),
            size=FS_META,
            color=fg,
            font_family=mono_family("regular"),
            no_wrap=True,
            style=ft.TextStyle(letter_spacing=1.1),
        )
    )
    return ft.Container(
        content=ft.Row(
            controls,
            spacing=SPACE_1,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        padding=ft.Padding.symmetric(horizontal=6, vertical=3),
        border=ft.Border.all(0.8, border_col),
        border_radius=RADIUS_SHARP,
        bgcolor=ft.Colors.TRANSPARENT,
    )


def focus_ring_container(
    content: ft.Control,
    *,
    focused: bool = False,
    radius: float | None = None,
    expand: bool = False,
    padding: float = FOCUS_RING_OFFSET,
    ring_width: float | None = None,
    ring_color: str | None = None,
) -> ft.Container:
    """Envuelve un control con anillo de foco externo 2+2 px a 0 ms."""
    from ui.theme import tokens as _tok

    eff_w = effective_focus_ring_width() if ring_width is None else ring_width
    eff_r = _tok.RADIUS_SHARP if radius is None else radius
    eff_c = _tok.ACCENT if ring_color is None else ring_color
    return ft.Container(
        content=content,
        padding=ft.Padding.all(padding),
        border=ft.Border.all(
            eff_w,
            eff_c if focused else ft.Colors.TRANSPARENT,
        ),
        border_radius=eff_r,
        expand=expand or None,
        animate=None,
    )


def set_focus_ring_container(
    wrapper: ft.Container,
    focused: bool,
    *,
    ring_color: str = ACCENT,
    ring_width: float | None = None,
    update: bool = False,
) -> ft.Container:
    """Actualiza el anillo de foco 2+2 px de ``focus_ring_container`` sin animar."""
    eff_w = effective_focus_ring_width() if ring_width is None else ring_width
    wrapper.border = ft.Border.all(
        eff_w,
        ring_color if focused else ft.Colors.TRANSPARENT,
    )
    wrapper.animate = None
    if update:
        safe_update(wrapper)
    return wrapper


def apply_region_focus(
    control: ft.Container,
    focused: bool,
    *,
    base_border: ft.Border | None = None,
    base_color: str = BORDER_MUTED,
    base_width: float = 0.8,
    ring_color: str = ACCENT,
    ring_width: float | None = None,
    inset: bool = False,
    update: bool = False,
) -> ft.Container:
    """Pinta el anillo de foco visible de región (0 ms, sin halo difuso en filas)."""
    eff_w = effective_focus_ring_width() if ring_width is None else ring_width
    if focused:
        control.border = ft.Border.all(eff_w, ring_color)
    else:
        control.border = (
            base_border
            if base_border is not None
            else ft.Border.all(base_width, base_color)
        )
    if inset:
        control.shadow = []
    control.animate = None
    if update:
        safe_update(control)
    return control


# ── Helpers Sala de escucha (Ola 1) ──────────────────────────────────────────

def kicker(text: str, color: str = TEXT_MUTED) -> ft.Text:
    """Etiqueta mono 11 px en mayúsculas con letter-spacing amplio."""
    return ft.Text(
        (text or "").upper(),
        size=11,
        color=color,
        font_family=mono_family("regular"),
        no_wrap=True,
        style=ft.TextStyle(letter_spacing=1.3),
    )


def table_header(columns: Sequence[str | tuple[str, int | None]]) -> ft.Container:
    """Cabecera fija de tabla. Columna = ``"TÍTULO"`` o ``("TÍTULO", expand)``; sin expand se ajusta al contenido."""
    cells: list[ft.Control] = []
    for col in columns:
        label, expand = (col, 1) if isinstance(col, str) else col
        cells.append(ft.Container(content=kicker(label), expand=expand))
    return ft.Container(
        content=ft.Row(cells, spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.CENTER),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border=ft.Border(bottom=ft.BorderSide(1, BORDER_ROW)),
    )


def empty_state(
    icon: str,
    title: str,
    subtitle: str = "",
    action_label: str | None = None,
    on_action=None,
) -> ft.Column:
    """Estado vacío alineado a la izquierda: icono Phosphor 24 px, título, frase y botón opcional."""
    controls: list[ft.Control] = [
        app_icon(icon, size=24, color=TEXT_MUTED),
        ft.Text(title, size=15, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
    ]
    if subtitle:
        controls.append(ft.Text(subtitle, size=12, color=TEXT_MUTED, font_family=FONT))
    if action_label and on_action:
        controls.append(_ghost_btn(action_label, None, on_action, height=32))
    return ft.Column(
        controls,
        spacing=SPACE_2,
        horizontal_alignment=ft.CrossAxisAlignment.START,
        tight=True,
    )


def hanko_seal(glyph: str, size: float = 18) -> ft.Container:
    """Sello cuadrado bermellón (radio 2 px) con un glifo."""
    return ft.Container(
        content=ft.Text(
            glyph,
            size=max(8, int(size * 0.6)),
            color=PAPER_BG,
            font_family=FONT_HEADLINE_BOLD,
            text_align=ft.TextAlign.CENTER,
        ),
        width=size,
        height=size,
        bgcolor=HANKO,
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment.CENTER,
    )


def collapsible_drawer(
    title: str,
    subtitle: str,
    content: ft.Control,
    expanded: bool = False,
) -> ft.Container:
    """Cajón colapsable de una línea («REGISTRO · N eventos»); clic en la cabecera alterna el contenido."""
    body = ft.Container(content=content, visible=expanded, padding=ft.Padding.only(top=8))
    caret = app_icon(PIcons.CARET_UP if expanded else PIcons.CARET_DOWN, size=14, color=TEXT_MUTED)

    def _toggle(e=None):
        body.visible = not body.visible
        caret.value = PIcons.CARET_UP if body.visible else PIcons.CARET_DOWN
        safe_update(body)
        safe_update(caret)

    header = ft.Container(
        content=ft.Row(
            [kicker(title), ft.Text(subtitle, size=11, color=TEXT_MUTED, font_family=FONT), ft.Container(expand=True), caret],
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        ink=True,
        on_click=_toggle,
    )
    return ft.Container(
        content=ft.Column([header, body], spacing=SPACE_0, tight=True),
        padding=ft.Padding.symmetric(horizontal=12, vertical=8),
        border=ft.Border.all(1, BORDER_ROW),
        border_radius=RADIUS_SHARP,
    )


def fade_hairline(
    *,
    center_color: str = BORDER_CONTROL,
    halo_color: str = ACCENT_HALO,
    height: int = 1,
) -> ft.Container:
    """Filete horizontal con degradado lineal suave (sin línea dura en bordes)."""
    return ft.Container(
        height=height,
        gradient=ft.LinearGradient(
            begin=ft.Alignment.CENTER_LEFT,
            end=ft.Alignment.CENTER_RIGHT,
            colors=[
                ft.Colors.TRANSPARENT,
                halo_color,
                center_color,
                halo_color,
                ft.Colors.TRANSPARENT,
            ],
            stops=[0.0, 0.2, 0.5, 0.8, 1.0],
        ),
    )


def outer_margin(container: ft.Container) -> ft.Padding | None:
    """Pasa el margen de ``container`` al contenedor que lo envuelve.

    Flet difumina también el margen del propio control: el cristal se saldría
    de la cápsula. Llamar después de ``apply_surface_style``.
    """
    margin = container.margin
    container.margin = None
    if margin is None:
        return None
    return ft.Padding(margin.left, margin.top, margin.right, margin.bottom)


def _player_bar_zone(floating: bool, glass: bool) -> float:
    """Alto que ocupa abajo la barra del reproductor cuando va superpuesta."""
    from ui.theme import tokens as _tok

    if floating:
        # Barra, su margen inferior y el aire que separa las dos cápsulas.
        return _tok.PLAYER_BAR_H + _tok.SPACE_3 + _tok.SPACE_2
    return _tok.PLAYER_BAR_H if glass else 0


def structural_border_color() -> str:
    """Borde estructural sutil por defecto; reforzado (BORDER_CONTROL) en Alto contraste."""
    from ui.theme import tokens as _tok

    return _tok.BORDER_CONTROL if getattr(_tok, "ACTIVE_HIGH_CONTRAST", False) else _tok.BORDER_MUTED


def active_nav_decoration(
    active: bool,
    *,
    bar_width: float = 2.0,
    inactive_bg: str | None = None,
    active_bg: str | None = None,
    neo_radius: float = 0,
) -> tuple[ft.Border, float, str | None]:
    """Devuelve ``(border, border_radius, bgcolor)`` para ítems de navegación/config activos.

    - En ``Neo-Ukiyo``: barra vertical izquierda de acento (identidad arquitectónica).
    - En ``Suave`` / ``Redondo``: píldora redondeada con halo y contorno sutil de acento,
      evitando el choque de bordes asimétricos con esquinas curvas en Flutter.
    """
    from ui.theme import tokens as _tok

    preset = str(getattr(_tok, "ACTIVE_RADIUS_PRESET", "neo_ukiyo") or "neo_ukiyo").lower()
    if preset in ("soft", "round"):
        rad = float(_tok.RADIUS_SHARP)
        if active:
            ring_alpha = 0.72 if getattr(_tok, "ACTIVE_HIGH_CONTRAST", False) else 0.42
            bdr = ft.Border.all(1.0, ft.Colors.with_opacity(ring_alpha, _tok.ACCENT))
            bg = active_bg if active_bg is not None else ft.Colors.with_opacity(0.45, _tok.ACCENT_HALO)
            return bdr, rad, bg
        return ft.Border.all(1.0, ft.Colors.TRANSPARENT), rad, inactive_bg
    bdr = ft.Border.only(left=ft.BorderSide(bar_width, _tok.ACCENT if active else ft.Colors.TRANSPARENT))
    bg = (active_bg if active_bg is not None else ft.Colors.with_opacity(0.45, _tok.ACCENT_HALO)) if active else inactive_bg
    return bdr, float(neo_radius), bg


def apply_surface_style(
    container: ft.Container,
    *,
    kind: str = "player_bar",
    is_mobile: bool = False,
    surface_style: str | None = None,
    glass_effect: bool | None = None,
    reduce_motion: bool | None = None,
) -> ft.Container:
    """Aplica disposición (``docked`` / ``floating``) y efecto cristal independiente al cromo.

    Nunca debe usarse sobre ``ListView``, filas ni tarjetas de catálogo.
    - ``floating`` controla margen exterior y esquinas (respetando ``RADIUS_FLOAT`` del preset activo).
    - ``glass`` controla translucidez + ``ft.Blur`` + contorno fino (sin franja fija artificial arriba),
      compatible tanto con ``docked`` como con ``floating``.
    - Si ``reduce_motion`` está activo, ``glass`` omite ``ft.Blur`` (0 coste GPU).
    """
    from services import settings_store
    from ui.theme import tokens as _tok

    raw_style = str(
        surface_style if surface_style is not None else _tok.ACTIVE_SURFACE_STYLE
    ).strip().lower()
    if raw_style == "glass":
        floating = True
        glass = True if glass_effect is None else bool(glass_effect)
    else:
        floating = raw_style == "floating"
        glass = bool(_tok.ACTIVE_GLASS_EFFECT if glass_effect is None else glass_effect)

    rm = bool(
        settings_store.get_reduce_motion() if reduce_motion is None else reduce_motion
    )
    sigma = _tok.GLASS_BLUR_SIGMA_MOBILE if is_mobile else _tok.GLASS_BLUR_SIGMA
    glass_blur = (
        None
        if (not glass or rm)
        else ft.Blur(sigma, sigma, ft.BlurTileMode.CLAMP)
    )
    grain_mode = str(getattr(_tok, "ACTIVE_GLASS_GRAIN", "none") or "none").lower()
    if glass and grain_mode == "subtle":
        glass_grain = acrylic_noise_decoration(opacity=0.011 if _tok.is_light_theme() else 0.014)
    elif glass and grain_mode == "acrylic":
        glass_grain = acrylic_noise_decoration(opacity=0.022 if _tok.is_light_theme() else 0.032)
    else:
        glass_grain = None
    glass_shadow = [
        ft.BoxShadow(
            blur_radius=24,
            spread_radius=0,
            offset=ft.Offset(0, 8),
            color=ft.Colors.with_opacity(0.18 if _tok.is_light_theme() else 0.42, _shadow_base()),
        )
    ]

    if kind == "player_bar":
        container.margin = (
            ft.Margin.only(left=_tok.SPACE_3, right=_tok.SPACE_3, bottom=_tok.SPACE_3)
            if floating
            else ft.Margin.all(_tok.SPACE_0)
        )
        container.border_radius = _tok.RADIUS_FLOAT if floating else _tok.RADIUS_NONE
        if glass:
            container.bgcolor = _tok.GLASS_BG
            container.gradient = None
            container.image = glass_grain
            container.border = (
                ft.Border.all(1, _tok.GLASS_BORDER)
                if floating
                else ft.Border.only(top=ft.BorderSide(1, _tok.GLASS_BORDER))
            )
            container.shadow = glass_shadow if floating else None
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_PANEL
            container.gradient = ft.LinearGradient(
                begin=ft.Alignment.TOP_CENTER,
                end=ft.Alignment.BOTTOM_CENTER,
                colors=[_tok.BG_SURFACE, _tok.BG_PANEL],
            )
            container.image = None
            container.border = ft.Border.all(1, structural_border_color()) if floating else None
            container.shadow = [popover_shadow()] if floating else None
            container.blur = None
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS if floating else None
    elif kind == "rail":
        # La barra del reproductor va superpuesta: el rail termina encima de ella.
        bar_zone = _player_bar_zone(floating, glass)
        container.margin = (
            ft.Margin.only(left=_tok.SPACE_3, top=_tok.SPACE_2, bottom=bar_zone or _tok.SPACE_2)
            if floating
            else ft.Margin.only(bottom=bar_zone)
        )
        container.padding = ft.Padding.only(
            left=_tok.RAIL_PAD_H,
            right=_tok.RAIL_PAD_H,
            top=_tok.RAIL_PAD_V,
            bottom=_tok.RAIL_PAD_V,
        )
        container.border_radius = _tok.RADIUS_FLOAT if floating else _tok.RADIUS_NONE
        container.gradient = None
        container.bgcolor = _tok.SIDEBAR_BG
        container.image = None
        container.border = (
            ft.Border.all(1, structural_border_color())
            if floating
            else ft.Border.only(right=ft.BorderSide(1, structural_border_color()))
        )
        container.shadow = [popover_shadow()] if floating else None
        container.blur = None
        container.clip_behavior = (
            ft.ClipBehavior.ANTI_ALIAS if floating else ft.ClipBehavior.HARD_EDGE
        )
    elif (
        kind in ("mini_player", "mobile_nav")
        and (floating or glass)
        and settings_store.get_mobile_dock_joined()
    ):
        # Van dentro de «mobile_dock», que pinta fondo, borde y un único desenfoque.
        container.margin = ft.Margin.all(_tok.SPACE_0)
        container.border_radius = _tok.RADIUS_NONE
        container.bgcolor = None
        container.gradient = None
        container.image = None
        container.border = None
        container.shadow = None
        container.blur = None
        container.clip_behavior = None
    elif kind == "mini_player" and not (floating or glass):
        container.margin = ft.Margin.all(_tok.SPACE_0)
        container.border_radius = _tok.RADIUS_NONE
        container.bgcolor = _tok.BG_PANEL
        container.gradient = ft.LinearGradient(
            begin=ft.Alignment.TOP_CENTER,
            end=ft.Alignment.BOTTOM_CENTER,
            colors=[_tok.BG_SURFACE, _tok.BG_PANEL],
        )
        container.image = None
        container.border = None
        container.shadow = None
        container.blur = None
        container.clip_behavior = None
    elif kind == "mobile_nav" and not (floating or glass):
        container.margin = ft.Margin.all(_tok.SPACE_0)
        container.border_radius = _tok.RADIUS_NONE
        container.gradient = None
        container.bgcolor = _tok.BG_PANEL
        container.image = None
        container.border = None
        container.shadow = None
        container.blur = None
        container.clip_behavior = None
    elif kind in ("mobile_dock", "mini_player", "mobile_nav"):
        container.margin = (
            ft.Margin.only(left=_tok.SPACE_3, right=_tok.SPACE_3, bottom=_tok.SPACE_2)
            if floating
            else ft.Margin.all(_tok.SPACE_0)
        )
        container.border_radius = _tok.RADIUS_FLOAT if floating else _tok.RADIUS_NONE
        container.gradient = None
        if glass:
            container.bgcolor = _tok.GLASS_BG
            container.image = glass_grain
            container.border = (
                ft.Border.all(1, _tok.GLASS_BORDER)
                if floating
                else ft.Border.only(top=ft.BorderSide(1, _tok.GLASS_BORDER))
            )
            container.shadow = glass_shadow if floating else None
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_PANEL
            container.image = None
            container.border = ft.Border.all(1, structural_border_color()) if floating else None
            container.shadow = [popover_shadow()] if floating else None
            container.blur = None
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS if floating else None
    elif kind == "mobile_header":
        container.gradient = None
        container.bgcolor = _tok.GLASS_BG if glass else _tok.BG_PANEL
        container.border = (
            ft.Border.only(bottom=ft.BorderSide(1, _tok.GLASS_BORDER)) if glass else None
        )
        container.image = glass_grain
        container.blur = glass_blur
        container.clip_behavior = ft.ClipBehavior.HARD_EDGE if glass else None
    elif kind == "sheet":
        container.gradient = None
        if floating:
            container.margin = ft.Margin.only(left=_tok.SPACE_3, right=_tok.SPACE_3, bottom=_tok.SPACE_3)
            container.border_radius = _tok.RADIUS_FLOAT
        else:
            container.margin = ft.Margin.all(_tok.SPACE_0)
            container.border_radius = ft.BorderRadius.only(
                top_left=_tok.RADIUS_SM,
                top_right=_tok.RADIUS_SM,
                bottom_left=0,
                bottom_right=0,
            )
        if glass:
            container.bgcolor = _tok.GLASS_SURFACE
            container.image = glass_grain
            # Flutter BoxDecoration exige borde uniforme cuando border_radius != 0.
            container.border = ft.Border.all(1, _tok.GLASS_BORDER)
            container.shadow = glass_shadow
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_SURFACE
            container.image = None
            container.border = ft.Border.all(1, _tok.BORDER_CONTROL)
            container.shadow = [popover_shadow()]
            container.blur = None
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
    elif kind == "popover":
        container.gradient = None
        if glass:
            container.bgcolor = _tok.GLASS_SURFACE
            container.image = glass_grain
            container.border = ft.Border.all(1, _tok.GLASS_BORDER)
            container.shadow = glass_shadow
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_SURFACE
            container.image = None
            container.border = paper_border(_tok.BORDER_CONTROL, canto_color=_tok.BORDER_LIGHT)
            container.shadow = [popover_shadow(), *paper_shadow(layers=1, lift=_tok.PAPER_LIFT_SM)]
            container.blur = None
            container.clip_behavior = (
                ft.ClipBehavior.ANTI_ALIAS if _tok.RADIUS_SHARP > 3 else None
            )
    elif kind == "toast":
        container.gradient = None
        container.border_radius = _tok.RADIUS_FLOAT if floating else _tok.RADIUS_SHARP
        if glass:
            container.bgcolor = _tok.GLASS_SURFACE
            container.image = glass_grain
            container.border = ft.Border.all(1, _tok.GLASS_BORDER)
            container.shadow = glass_shadow
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_PANEL
            container.image = None
            container.border = ft.Border.all(1, _tok.BORDER_CONTROL)
            container.shadow = [popover_shadow()]
            container.blur = None
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
    elif kind == "queue_panel":
        bar_zone = _player_bar_zone(floating, glass)
        # Cristal solo si tapa contenido; en la fila no hay nada detrás.
        glass = glass and settings_store.get_ui_queue_overlay()
        glass_blur = glass_blur if glass else None
        container.margin = (
            ft.Margin.only(right=_tok.SPACE_3, top=_tok.SPACE_2, bottom=bar_zone or _tok.SPACE_2)
            if floating
            else ft.Margin.only(bottom=bar_zone)
        )
        container.padding = ft.Padding.all(0)
        container.border_radius = _tok.RADIUS_FLOAT if floating else _tok.RADIUS_NONE
        container.gradient = None
        if glass:
            container.bgcolor = _tok.GLASS_SIDEBAR
            container.image = glass_grain
            container.border = (
                ft.Border.all(1, _tok.GLASS_BORDER)
                if floating
                else ft.Border.only(left=ft.BorderSide(1, _tok.GLASS_BORDER))
            )
            container.shadow = glass_shadow if floating else None
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_PANEL
            container.image = None
            container.border = (
                ft.Border.all(1, structural_border_color())
                if floating
                else ft.Border.only(left=ft.BorderSide(0.8, structural_border_color()))
            )
            container.shadow = [popover_shadow()] if floating else None
            container.blur = None
            container.clip_behavior = (
                ft.ClipBehavior.ANTI_ALIAS if floating else ft.ClipBehavior.HARD_EDGE
            )
    elif kind == "glass_chip":
        container.gradient = None
        if glass:
            container.bgcolor = _tok.GLASS_SURFACE
            container.image = glass_grain
            container.border = ft.Border.all(1, _tok.GLASS_BORDER)
            container.blur = glass_blur
            container.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        else:
            container.bgcolor = _tok.BG_SURFACE
            container.image = None
            container.border = ft.Border.all(0.8, _tok.BORDER_MUTED)
            container.blur = None
            container.clip_behavior = None
    return container


# ── Margen bajo las barras superpuestas ─────────────────────────────────
# En flotante o cristal el reproductor y la navegación van encima del
# contenido: cada zona con scroll (o pie fijo) reserva su alto al final.
_OVERLAY_TARGETS: list[tuple] = []
# Alto real del dock móvil (lo publica el shell); solo lo usan los pies fijos,
# que no pueden permitirse el margen holgado de las listas.
_MOBILE_DOCK_H: float | None = None


def set_mobile_dock_height(height: float) -> None:
    global _MOBILE_DOCK_H
    if height == _MOBILE_DOCK_H:
        return
    _MOBILE_DOCK_H = height
    for ref, base, page, header, use_margin in list(_OVERLAY_TARGETS):
        control = ref()
        if control is not None and getattr(control, "_exact_dock", False):
            _apply_clearance(control, base, page, header, use_margin=use_margin)
            safe_update(control)


def overlay_clearance(page) -> float:
    from ui.mobile import is_compact
    from ui.theme import tokens as _tok

    if _tok.ACTIVE_SURFACE_STYLE != "floating" and not _tok.ACTIVE_GLASS_EFFECT:
        return 0
    if is_compact(page):
        return _tok.MOBILE_MINI_PLAYER_H + _tok.MOBILE_NAV_BAR_H + 2 * _tok.SPACE_2 + 1
    if _tok.ACTIVE_SURFACE_STYLE == "floating":
        return _tok.PLAYER_BAR_H + _tok.SPACE_3
    return _tok.PLAYER_BAR_H


def header_clearance(page) -> float:
    """Alto que ocupa arriba la cabecera móvil cuando el cristal la superpone."""
    from ui.mobile import is_compact
    from ui.theme import tokens as _tok

    return _tok.MOBILE_HEADER_H if _tok.ACTIVE_GLASS_EFFECT and is_compact(page) else 0


def _normalize_padding(val) -> ft.Padding:
    if isinstance(val, ft.Padding):
        return val
    if isinstance(val, (int, float)):
        return ft.Padding.all(float(val))
    return ft.Padding.all(0)


def _normalize_margin(val) -> ft.Margin:
    if isinstance(val, ft.Margin):
        return val
    if isinstance(val, (int, float)):
        return ft.Margin.all(float(val))
    return ft.Margin.all(0)


def _apply_clearance(control, base, page, header: bool = False, use_margin: bool = False) -> None:
    from ui.mobile import is_compact

    if getattr(control, "_frozen", False):
        return
    extra = 0 if header else overlay_clearance(page)
    if getattr(control, "_compact_parent_reserves", False) and is_compact(page):
        extra = 0
    if extra and _MOBILE_DOCK_H is not None and getattr(control, "_exact_dock", False) and is_compact(page):
        extra = _MOBILE_DOCK_H
    top = header_clearance(page) if header else 0
    if use_margin:
        mar = _normalize_margin(base)
        control.margin = (
            ft.Margin(mar.left, mar.top + top, mar.right, mar.bottom + extra)
            if extra or top
            else base
        )
    elif isinstance(control, ft.Column):
        control.controls = [c for c in control.controls if c.data != "overlay_spacer"]
        if extra:
            control.controls.append(ft.Container(height=extra, data="overlay_spacer"))
    elif hasattr(control, "bottom_padding"):
        control.bottom_padding = (base or 0) + extra
    else:
        pad = _normalize_padding(base)
        control.padding = (
            ft.Padding(pad.left, pad.top + top, pad.right, pad.bottom + extra)
            if extra or top
            else base
        )


def _upsert_overlay_target(control, base, page, header: bool, use_margin: bool) -> None:
    alive = []
    replaced = False
    for entry in _OVERLAY_TARGETS:
        ref = entry[0]
        existing = ref()
        if existing is None:
            continue
        if existing is control and entry[3] == header:
            alive.append((ref, base, page, header, use_margin))
            replaced = True
        else:
            alive.append(entry)
    if not replaced:
        alive.append((weakref.ref(control), base, page, header, use_margin))
    _OVERLAY_TARGETS[:] = alive


_UNSET = object()


def reserve_overlay(control, page, *, base=_UNSET, use_margin: bool = False) -> None:
    """Deja al final de ``control`` el hueco que tapan las barras superpuestas."""
    if base is _UNSET:
        if use_margin:
            resolved_base = getattr(control, "margin", None)
        elif isinstance(control, ft.Column):
            resolved_base = None
        else:
            attr = "bottom_padding" if hasattr(control, "bottom_padding") else "padding"
            resolved_base = getattr(control, attr, None)
    else:
        resolved_base = base
    _upsert_overlay_target(control, resolved_base, page, False, use_margin)
    _apply_clearance(control, resolved_base, page, header=False, use_margin=use_margin)


def reserve_header(container: ft.Container, page) -> None:
    """Baja el contenido de ``container`` bajo la cabecera móvil, sin mover su fondo."""
    _upsert_overlay_target(container, container.padding, page, True, False)
    _apply_clearance(container, container.padding, page, header=True, use_margin=False)


def refresh_overlay_clearance(*, update: bool = True) -> None:
    """Reaplica los márgenes tras cambiar la disposición."""
    alive = []
    for entry in _OVERLAY_TARGETS:
        ref, base, page, header = entry[0], entry[1], entry[2], entry[3]
        use_margin = entry[4] if len(entry) > 4 else False
        control = ref()
        if control is None:
            continue
        alive.append((ref, base, page, header, use_margin))
        try:
            _apply_clearance(control, base, page, header, use_margin=use_margin)
            if update:
                safe_update(control)
        except RuntimeError:
            continue
    _OVERLAY_TARGETS[:] = alive
