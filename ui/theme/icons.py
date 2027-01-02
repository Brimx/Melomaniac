"""Catálogo y helper unificado de iconos Phosphor para Melomaniac.

Provee glifos consistentes en pesos Regular, Fill y Duotone para toda la aplicación,
manteniendo los estilos alineados con los tokens de diseño (`ui/tokens.py`) y un
modelo de interacción moderno (luminancia + micro-escala, sin halos Material).
"""

from __future__ import annotations

from typing import Callable, Optional
import flet as ft

from ui.theme.fonts import FONT_PHOSPHOR, FONT_PHOSPHOR_FILL
from ui.theme.tokens import (
    TEXT_PRIMARY,
    TEXT_MUTED,
    MOTION_HOVER_MS,
)


class PIcons:
    """Glifos oficiales de Phosphor Icons (v2.1.2) mapeados a Unicode."""

    # Reproducción y Audio
    PLAY = "\ue3d0"  # play
    PAUSE = "\ue39e"  # pause
    SKIP_BACK = "\ue5a4"  # skip-back
    SKIP_FORWARD = "\ue5a6"  # skip-forward
    SHUFFLE = "\ue422"  # shuffle
    REPEAT = "\ue3f6"  # repeat
    REPEAT_ONCE = "\ue3f8"  # repeat-once
    SPEAKER_HIGH = "\ue44a"  # speaker-high
    SPEAKER_LOW = "\ue44c"  # speaker-low
    SPEAKER_SLASH = "\ue45a"  # speaker-slash
    SPEAKER_NONE = "\ue44e"  # speaker-none
    HEADPHONES = "\ue2aa"  # headphones
    BLUETOOTH = "\ue0de"  # bluetooth
    EQUALIZER = "\uebbc"  # equalizer
    WAVEFORM = "\ue802"  # waveform
    QUEUE = "\ue6ac"  # queue
    QUOTES = "\ue660"  # quotes (letra / lyrics)
    DISC = "\ue564"  # disc
    MUSIC_NOTE = "\ue33c"  # music-note
    MUSIC_NOTES = "\ue340"  # music-notes

    # Navegación y Rail
    HOUSE = "\ue2c2"  # house (inicio)
    ARROWS_LEFT_RIGHT = "\ue0a0"  # arrows-left-right (transferencia)
    BOOKS = "\ue758"  # books (biblioteca)
    PLAYLIST = "\ue6aa"  # playlist
    LIST_PLUS = "\ue2f6"  # list-plus (crear playlist)
    DOWNLOAD_SIMPLE = "\ue20c"  # download-simple (descargas)
    GEAR = "\ue270"  # gear (configuración)
    SIDEBAR_SIMPLE = "\uec24"  # sidebar-simple (toggle rail)
    PUSH_PIN = "\ue3e2"  # push-pin (fijar)
    PUSH_PIN_SLASH = "\ue3e4"  # push-pin-slash (desfijar)

    # Direcciones y Flechas
    ARROW_DOWN = "\ue03e"  # arrow-down
    ARROW_UP = "\ue08e"  # arrow-up
    ARROW_LEFT = "\ue058"  # arrow-left
    ARROW_RIGHT = "\ue06c"  # arrow-right
    CORNERS_OUT = "\ue1d0"  # corners-out (volver a la ventana principal)
    PICTURE_IN_PICTURE = "\ue64c"  # picture-in-picture (mini reproductor)
    CARET_DOWN = "\ue136"  # caret-down
    CARET_UP = "\ue13c"  # caret-up
    CARET_LEFT = "\ue138"  # caret-left
    CARET_RIGHT = "\ue13a"  # caret-right
    ARROW_SQUARE_OUT = "\ue5de"  # arrow-square-out (enlace externo)

    # Acciones y Edición
    MAGNIFYING_GLASS = "\ue30c"  # magnifying-glass (búsqueda)
    PLUS = "\ue3d4"  # plus
    MINUS = "\ue32a"  # minus
    SQUARE = "\ue466"  # square (maximizar ventana)
    COPY = "\ue1ca"  # copy (restaurar ventana)
    X = "\ue4f6"  # x (cerrar / cancelar)
    TRASH = "\ue4a6"  # trash (eliminar)
    PENCIL_SIMPLE = "\ue3b4"  # pencil-simple (editar)
    ARROWS_CLOCKWISE = "\ue094"  # arrows-clockwise (refrescar / sync)
    ARROWS_COUNTER_CLOCKWISE = "\ue096"  # arrows-counter-clockwise
    FLOPPY_DISK = "\ue248"  # floppy-disk (guardar)
    EXPORT = "\ueaf0"  # export (exportar)
    SLIDERS_HORIZONTAL = "\ue434"  # sliders-horizontal (organizar / filtros)
    FUNNEL = "\ue266"  # funnel (filtrar)
    SORT_ASCENDING = "\ue444"  # sort-ascending
    SORT_DESCENDING = "\ue446"  # sort-descending
    SPLIT_HORIZONTAL = "\ue872"  # split-horizontal
    SPLIT_VERTICAL = "\ue876"  # split-vertical
    SWAP = "\ue83c"  # swap
    GIT_BRANCH = "\ue278"  # git-branch (divisiones)
    COLUMNS = "\ue546"  # columns (doble vista)
    LIST = "\ue2f0"  # list
    LIST_BULLETS = "\ue2f2"  # list-bullets
    LIST_DASHES = "\ue2f4"  # list-dashes
    DOTS_SIX_VERTICAL = "\ueae2"  # dots-six-vertical (drag handle)
    DOTS_THREE_VERTICAL = "\ue208"  # dots-three-vertical (menú contextual)
    WRENCH = "\ue5d4"  # wrench (herramientas / construcción)
    LINK = "\ue2e2"  # link
    IMAGE = "\ue2ca"  # image

    # Archivos y Carpetas
    FOLDER = "\ue24a"  # folder
    FOLDER_OPEN = "\ue256"  # folder-open
    FOLDER_PLUS = "\ue258"  # folder-plus

    # Estados y Feedback
    CHECK = "\ue182"  # check
    CHECK_CIRCLE = "\ue184"  # check-circle
    WARNING = "\ue4e0"  # warning
    WARNING_CIRCLE = "\ue4e2"  # warning-circle
    INFO = "\ue2ce"  # info
    QUESTION = "\ue3e8"  # question
    CIRCLE = "\ue18a"  # circle

    # Seguridad y Accesos
    EYE = "\ue220"  # eye
    EYE_SLASH = "\ue224"  # eye-slash
    LOCK = "\ue2fa"  # lock
    KEY = "\ue2d6"  # key

    # Logos de Plataformas
    APPLE_LOGO = "\ue516"  # apple-logo
    SPOTIFY_LOGO = "\ue66e"  # spotify-logo
    YOUTUBE_LOGO = "\ue4fc"  # youtube-logo

    # Sistema y Entorno
    DESKTOP = "\ue560"  # desktop
    GLOBE = "\ue288"  # globe
    ROCKET_LAUNCH = "\ue3fe"  # rocket-launch
    HAND_WAVING = "\ue580"  # hand-waving

    # Otros
    HEART = "\ue2a8"  # heart
    USER = "\ue4c2"  # user
    USERS = "\ue4d6"  # users
    CLOCK_COUNTER_CLOCKWISE = "\ue1a0"  # clock-counter-clockwise
    CHART_BAR = "\ue150"  # chart-bar
    CLOCK = "\ue19a"  # clock
    CALENDAR = "\ue108"  # calendar
    SHARE_NETWORK = "\ue408"  # share-network
    SPARKLE = "\ue6a2"  # sparkle
    BROADCAST = "\ue0f2"  # broadcast


def _resolve_font_family(fill: bool = False, duotone: bool = False) -> str:
    """Resuelve la familia de fuente según el peso solicitado."""
    # Nota: la fuente Phosphor-Duotone TTF oficial de Phosphor Icons únicamente
    # contiene la máscara de opacidad secundaria (destinada a composición web con
    # pseudo-elementos). En renderizado monolítico de escritorio, usarla sola deja
    # el glifo mutilado; por ende se resuelve al peso Fill o Regular correspondiente.
    if fill or duotone:
        return FONT_PHOSPHOR_FILL
    return FONT_PHOSPHOR


def app_icon(
    glyph: str,
    size: float = 18,
    color: Optional[str] = None,
    fill: bool = False,
    duotone: bool = False,
    tooltip: Optional[str] = None,
    animate_opacity: Optional[int] = None,
) -> ft.Text:
    """Crea un glifo tipográfico de Phosphor alineado y estilizado.

    Args:
        glyph: Constante Unicode de `PIcons` (ej. `PIcons.PLAY`).
        size: Tamaño del glifo en píxeles (default 18).
        color: Color del icono (por defecto `TEXT_PRIMARY`).
        fill: True para usar la variante sólida/rellena.
        duotone: True para la variante Duotone.
        tooltip: Texto accesible de ayuda flotante.
        animate_opacity: Duración en ms para fundido suave (o None).
    """
    family = _resolve_font_family(fill=fill, duotone=duotone)
    return ft.Text(
        glyph,
        font_family=family,
        size=size,
        width=size,
        height=size,
        color=color or TEXT_PRIMARY,
        text_align=ft.TextAlign.CENTER,
        tooltip=tooltip,
        animate_opacity=animate_opacity,
        style=ft.TextStyle(height=1.0),
    )


def app_icon_button(
    glyph: str,
    on_click: Optional[Callable] = None,
    fill: bool = False,
    duotone: bool = False,
    size: float = 18,
    icon_color: Optional[str] = None,
    hover_color_icon: Optional[str] = None,
    hover_scale: float = 1.08,
    tooltip: Optional[str] = None,
    width: Optional[float] = None,
    height: Optional[float] = None,
    padding: Optional[ft.Padding] = None,
    bgcolor: Optional[str] = None,
    hover_bgcolor: Optional[str] = None,
    border: Optional[ft.Border] = None,
    hover_border: Optional[ft.Border] = None,
    border_radius: Optional[float | ft.BorderRadius] = None,
    visible: bool = True,
    disabled: bool = False,
    on_hover: Optional[Callable] = None,
) -> ft.Container:
    """Crea un botón interactivo sin halos Material, con luminancia y micro-escala.

    Args:
        glyph: Constante Unicode de `PIcons`.
        on_click: Callback al hacer clic.
        fill: True para silueta sólida.
        duotone: True para duotone.
        size: Tamaño óptico del glifo.
        icon_color: Color en reposo (por defecto `TEXT_MUTED`).
        hover_color_icon: Color en hover (por defecto `TEXT_PRIMARY`).
        hover_scale: Escala en hover (default 1.08; usar 1.0 para desactivar).
        tooltip: Etiqueta accesible.
        width: Ancho del contenedor clickeable (None = tamaño intrínseco).
        height: Alto del contenedor clickeable (None = tamaño intrínseco).
        padding: Padding interno opcional.
        bgcolor: Fondo opcional en reposo.
        hover_bgcolor: Fondo opcional en hover.
        border: Borde opcional en reposo.
        hover_border: Borde opcional en hover.
        border_radius: Radio de borde opcional.
        visible: Visibilidad del botón.
        disabled: Desactiva clics y atenúa opacidad.
        on_hover: Callback adicional de hover si se requiere.
    """
    base_color = icon_color or TEXT_MUTED
    target_hover_color = hover_color_icon or TEXT_PRIMARY
    base_bg = bgcolor or ft.Colors.TRANSPARENT
    target_hover_bg = hover_bgcolor or base_bg
    base_border = border or ft.Border.all(0.8, ft.Colors.TRANSPARENT)
    target_hover_border = hover_border or base_border

    text_ctrl = app_icon(
        glyph=glyph,
        size=size,
        color=base_color,
        fill=fill,
        duotone=duotone,
    )

    def _handle_hover(e: ft.HoverEvent) -> None:
        try:
            if btn.disabled or not btn.page:
                return
            is_h = e.data == "true" or e.data is True
            if hover_scale != 1.0:
                btn.scale = hover_scale if is_h else 1.0
            cur_base = getattr(btn, "_base_icon_color", base_color)
            cur_hover = getattr(btn, "_hover_icon_color", target_hover_color)
            text_ctrl.color = cur_hover if is_h else cur_base
            if hover_bgcolor is not None:
                btn.bgcolor = target_hover_bg if is_h else base_bg
            if hover_border is not None:
                btn.border = target_hover_border if is_h else base_border
            if on_hover:
                on_hover(e)
            if btn.page:
                btn.update()
        except RuntimeError:
            # En Flet 1.1.2 un control recién reemplazado/desmontado puede quedar frozen o sin page.
            return

    inner_content: ft.Control = (
        ft.Semantics(
            label=tooltip,
            button=True,
            exclude_semantics=True,
            content=text_ctrl,
        )
        if tooltip
        else text_ctrl
    )
    from ui.theme.tokens import DISABLED_OPACITY

    def _safe_click(e):
        if btn.disabled:
            return
        if callable(on_click):
            return on_click(e)
        return None

    class _AppIconButton(ft.Container):
        @property
        def disabled(self) -> bool:
            return bool(getattr(self, "_disabled_val", False))

        @disabled.setter
        def disabled(self, value: bool) -> None:
            self._disabled_val = bool(value)
            self.opacity = DISABLED_OPACITY if self._disabled_val else 1.0

    btn = _AppIconButton(
        content=inner_content,
        alignment=ft.Alignment(0, 0),
        width=width,
        height=height,
        padding=padding,
        bgcolor=base_bg,
        border=base_border if (border or hover_border) else None,
        border_radius=border_radius,
        tooltip=tooltip,
        visible=visible,
        disabled=disabled,
        opacity=DISABLED_OPACITY if disabled else 1.0,
        clip_behavior=ft.ClipBehavior.NONE,
        scale=1.0,
        animate_scale=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT) if hover_scale != 1.0 else None,
        animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT) if (hover_bgcolor or hover_border) else None,
        on_click=_safe_click if on_click is not None else None,
        on_hover=_handle_hover,
    )
    # Guarda referencia al texto interno para mutaciones dinámicas de icono/color
    btn.icon_text = text_ctrl  # type: ignore[attr-defined]
    btn._base_icon_color = base_color  # type: ignore[attr-defined]
    btn._hover_icon_color = target_hover_color  # type: ignore[attr-defined]
    return btn


def set_icon_button_state(
    btn: ft.Container,
    *,
    color: str,
    fill: bool = False,
    glyph: Optional[str] = None,
    hover_color: Optional[str] = None,
) -> None:
    """Actualiza icono/color de un ``app_icon_button`` preservándolo al salir del hover."""
    text_ctrl = getattr(btn, "icon_text", None)
    if text_ctrl is not None:
        if glyph is not None:
            text_ctrl.value = glyph
        text_ctrl.font_family = _resolve_font_family(fill=fill)
        text_ctrl.color = color
    btn._base_icon_color = color  # type: ignore[attr-defined]
    btn._hover_icon_color = hover_color or (color if color != TEXT_MUTED else TEXT_PRIMARY)  # type: ignore[attr-defined]
