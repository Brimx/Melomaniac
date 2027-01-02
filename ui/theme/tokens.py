"""
Tokens semánticos del sistema visual Neo-Ukiyo.

Los controles importan estos roles; las variantes de tema cambian sus valores.
"""

import logging
import sys
from ui.theme import custom

_LOG = logging.getLogger(__name__)

FLOW_ART_SIZE = 224
SWIPE_MIN_VELOCITY = 240.0
SWIPE_MIN_DISTANCE = 36.0

# Elevación de menús flotantes sobre el contenido.
POPOVER_BLUR = 20
POPOVER_SPREAD = 1
POPOVER_OFFSET_Y = 6
POPOVER_OPACITY = 0.65

# Fondos
BG_DEEP      = "#FF000000"  # Negro absoluto
BG_PANEL     = "#FF080808"  # Paneles
BG_SURFACE   = "#FF111118"  # Superficies elevadas
BG_INPUT     = "#FF16161F"  # Inputs
BG_LIST      = "#FF161622"  # Listas
BG_HOVER     = "#FF1E1E28"  # Hover filas
SIDEBAR_BG   = "#FF0E0E15"  # Sidebar
CHIP_BG      = "#FF1A1A22"  # Chips
SKELETON_DARK = "#FF0E1016" # Skeletons

# Bordes
BORDER_LIGHT   = "#FF3D4455"
BORDER_MUTED   = "#FF2A3040"
BORDER_CONTROL = "#FF5A6478"  # >= 3:1 sobre BG_SURFACE (controles interactivos)

# Superficies y pigmentos de papel (demo «Sala de escucha»)
BG_INSET     = "#FF050608"
ON_ACCENT    = "#FF06101F"
SHADOW_INK   = "#FF224799"  # 75% ACCENT_DIM + BG_DEEP (sombra de hoja 1)
SHADOW_INK_2 = "#FF11244D"  # 50% SHADOW_INK + BG_DEEP (segunda hoja apilada)
PAPER_BG     = "#FFE9E2D0"  # Banda obi / papel hueso
HANKO        = "#FFD9443B"  # Sello hanko / bermellón
SEAL_COLOR   = HANKO  # alias heredado
DISABLED_OPACITY = 0.38

# Acento y estados
ACCENT       = "#FF4F8BFF"
ACCENT_HOVER = "#FF6BA3FF"
ACCENT_DIM   = "#FF2D5FCC"
ACCENT_HALO  = "#FF2A3F5C"
SUCCESS      = "#FF00D084"
WARNING      = "#FFFFA500"
ERROR_COL    = "#FFFF4444"

# Bordes / divisores
BORDER_ROW   = "#FF252530"

# Overlays blancos translúcidos (tabs, inputs, notas, banners)
OVERLAY_06   = "#06FFFFFF"
OVERLAY_08   = "#08FFFFFF"
OVERLAY_10   = "#0AFFFFFF"
OVERLAY_14   = "#14FFFFFF"
OVERLAY_18   = "#18FFFFFF"
WARN_BG      = "#120C0000"
WARN_BORDER  = "#30FFA500"

# Texto
TEXT_PRIMARY = "#FFF2EDE4"  # blanco cálido (§2.7)
TEXT_MUTED   = "#FF848DA1"
TEXT_DIM     = "#FF3D4455"
DECOR_LINE   = TEXT_DIM  # Alias semántico: solo adornos, nunca texto legible

# Escala de espaciado (§4.3)
SPACE_0 = 0
SPACE_1 = 4
SPACE_2 = 8
SPACE_3 = 12
SPACE_4 = 16
SPACE_5 = 24
SPACE_6 = 32
SPACE_7 = 48

# Escala tipográfica (§4.4; suelo funcional 11 px)
FS_META    = 11
FS_SM      = 12
FS_BODY    = 14
FS_ROW     = 16
FS_SEC     = 20
FS_PAGE    = 28
FS_DISPLAY = 40

# Radios canónicos y geometría de relieve / foco
RADIUS_NONE   = 0
RADIUS_SHARP  = 3
RADIUS_SM     = 6
RADIUS_ART    = 4    # Miniaturas/portadas pequeñas (acotado para no volverse círculo en 'round')
RADIUS_FLOAT  = 5    # Barras, rail y cápsulas flotantes (respeta la forma elegida)
RADIUS_PILL   = 999  # Solo círculos/discos/indicadores redondos

# Presets de forma: (RADIUS_SHARP, RADIUS_SM, RADIUS_FLOAT, RADIUS_ART) — valores biyectivos por preset
RADIUS_PRESETS: dict[str, tuple[int, int, int, int]] = {
    "neo_ukiyo": (3, 6, 5, 4),
    "soft":      (8, 12, 14, 6),
    "round":     (12, 18, 22, 8),
}

# Superficies de cristal translúcido tipo Mica/Acrylic (derivados del tema activo)
GLASS_BG                = "#700D111C"
GLASS_SURFACE           = "#9E141724"
GLASS_SIDEBAR           = "#80111420"
GLASS_BORDER            = "#1CFFFFFF"
GLASS_BORDER_DARK       = "#1CFFFFFF"
GLASS_BORDER_DARK_HC    = "#4DFFFFFF"
GLASS_BORDER_LIGHT      = "#1A1B1814"
GLASS_BORDER_LIGHT_HC   = "#471B1814"
GLASS_BLUR_SIGMA        = 22
GLASS_BLUR_SIGMA_MOBILE = 18

PAPER_LIFT        = 3  # Desplazamiento (+x, +y) de hoja flotante estándar
PAPER_LIFT_SM     = 2  # Desplazamiento (+x, +y) de botón compacto o chip activo
PAPER_CANTO_PX    = 2  # Filete interior inferior (grosor de la hoja)
FOCUS_RING_WIDTH  = 2  # Grosor del anillo de foco (2 px)
FOCUS_RING_OFFSET = 2  # Aire exterior alrededor del elemento enfocado (2 px)
SELECTION_BAR_W   = 2  # Marca lateral izquierda de selección en filas
ROW_DIVIDER_W     = 1.5  # Divisor inferior de fila (evita aliasing subpíxel en scroll Skia)

# Movimiento — duración por propósito (una sola fuente)
# Curva por propósito: hover/press usa EASE_OUT; el resto EASE_IN_OUT.
# Ninguna animación nueva inventa duración: reutiliza el propósito existente
# o añade uno aquí con su justificación.
MOTION_PRESS_MS    = 90     # compresión táctil al pulsar
MOTION_HOVER_MS    = 120    # hover, press, cambios de color/borde
MOTION_EXIT_MS     = 167    # salida / fundido de cierre
MOTION_ENTER_MS    = 200    # aparición de elemento, progreso, cambio de estado corto
MOTION_PANEL_MS    = 300    # paneles, rail, transiciones de vista
MOTION_REVEAL_MS   = 400    # barrido ASCII acotado al activar skeletons
MOTION_SKELETON_MS = 600    # pulso de carga
MOTION_SHIMMER_MS  = 1500   # barrido shimmer de skeleton
MOTION_DISC_SPIN_MS = 4800  # una vuelta de vinilo pausada y fluida (rotación GPU lineal)
MOTION_DISC_SPIN_TURNS = 60  # vueltas por animación: el giro no depende del round-trip Flutter->Python entre vueltas
MOTION_DISC_SPAN_MS = MOTION_DISC_SPIN_MS * MOTION_DISC_SPIN_TURNS  # duración de una animación de giro
MOTION_DISC_STOP_MS = 1     # pausa inmediata de vinilo sin desmontar AnimatedRotation en Flutter
MOTION_KICK_MS     = 240    # empujón que confirma que el cliente anima (MotionDriver)
MOTION_KICK_MARGIN_MS = 400  # espera extra del acuse antes de reintentar
MOTION_KICK_RETRY_MAX_MS = 1500  # tope entre reintentos sin acuse
MOTION_AMBIENT_DRIFT_MS = (14000, 19000, 23000)  # tramo de cada mancha ambiental
MOTION_AMBIENT_FADE_MS = 1200  # fundido de color de las manchas al cambiar de canción
LYRIC_WORD_RISE    = 0.10   # subida de la palabra al cantarse (fracción de su alto)
LYRIC_WORD_FILL_MIN_MS = 120  # relleno letra a letra: tope inferior, se ve aun en sílabas rápidas
LYRIC_WORD_FILL_MAX_MS = 900  # relleno letra a letra: tope superior en notas largas
AMBIENT_BLOB_PX    = 112    # lado del PNG de cada mancha antes de ampliarlo
AMBIENT_ASCII_ALPHA = 0.35  # arte ASCII: textura apenas perceptible bajo las manchas

# Medidas del rail de navegación e Inicio
RAIL_W_COLLAPSED = 68
RAIL_W_EXPANDED  = 220
RAIL_BRAND_SLOT_SZ = 32
HOME_HERO_H        = 176
HOME_CONTINUAR_ART = 132
HOME_CONN_ROW_H    = 36
RAIL_MARGIN      = 12
RAIL_PAD_H       = 12
RAIL_PAD_V       = 12
RAIL_ITEM_SPACING = 6
RAIL_ITEM_PAD_H   = 10
RAIL_ITEM_PAD_V   = 10
RAIL_ITEM_H       = 40
RAIL_HEADER_H     = 48
RAIL_LABEL_W      = 140
RAIL_BRAND_W      = 150
RAIL_VERSION_H    = 16
RAIL_VERSION_H_COLLAPSED = 0.1
RAIL_ANIM_MS      = MOTION_PANEL_MS
RAIL_ITEM_ANIM_MS = MOTION_ENTER_MS

# Columna de posición de Gestión, Preview y Biblioteca; debe mostrar cuatro
# dígitos a escala de interfaz alta (mono 11 → ~27 px; 56 deja aire sin saltar).
TRACK_POSITION_W = 56

# Medidas del reproductor integrado y panel de cola
WINDOW_MIN_W            = 960
WINDOW_MIN_H            = 640
PLAYER_BAR_H            = 72
TITLE_BAR_H             = 36
TITLE_BAR_BTN_W         = 42
PLAYER_THUMB_SIZE       = 44
PLAYER_PROGRESS_H       = 4
PLAYER_PROGRESS_ANIM_MS = RAIL_ITEM_ANIM_MS

# Mini reproductor: tamaños fijos (px lógicos, sin marco y antes de la escala de interfaz).
MINI_SIZES: dict[str, tuple[int, int]] = {
    "panel": (360, 560),
    "cover": (320, 320),
    "card": (360, 136),
    "pill": (380, 72),
}
MINI_BTN            = 28
MINI_PLAY_BTN       = 36
MINI_COVER_PILL     = 56
MINI_COVER_CARD     = 48
MINI_VOLUME_W       = 50
MINI_TIME_W         = 34
MINI_PROGRESS_H     = 4
MINI_PROGRESS_HIT   = 24
MINI_EDGE_H         = 3    # progreso en el borde de la píldora
MINI_EDGE_HIT       = 12
MINI_STEP_MS        = 100  # el cliente aplica tamaño y límites en parches separados
MINI_CHECK_MS       = 300  # comprobación del tamaño aplicado, con un solo reintento
MINI_NOTICE_MS      = 3000
MINI_COVER_PANEL    = 44
MINI_TAB_H          = 30
MINI_ACTION_H       = 36
MINI_QUEUE_ROW_H    = 48
MINI_QUEUE_THUMB    = 36
MINI_QUEUE_AHEAD    = 10   # filas construidas a cada lado de las visibles
# Controles sobre la carátula: velo fijo y texto claro en cualquier tema.
MINI_SCRIM          = "#E6000000"
MINI_SCRIM_SOFT     = "#CC000000"
MINI_ON_SCRIM       = "#FFF5F1EA"
MINI_ON_SCRIM_MUTED = "#FFD5DAE4"
FADER_KNOB_W            = 4
FADER_KNOB_H            = 12
FADER_TRACK_H           = 4
FADER_HIT_H             = 24
PLAYER_CENTER_MAX_W     = 560
PLAYER_BAR_TOOLS_MAX_W  = 300
# Marquee del título: recorre el nombre largo y vuelve a su inicio.
PLAYER_TITLE_MARQUEE_SLIDE_MS = 5200
PLAYER_TITLE_MARQUEE_HOLD_MS  = 1200
PLAYER_TITLE_MARQUEE_PARK_MS  = 2400
# Reproduciendo: por debajo de este ancho el panel Letra/Cola ocupa todo.
SCENE_COMPACT_MAX_W     = 1380
QUEUE_COMPACT_MAX_W     = 1100
PLAYER_QUEUE_W          = 340
PLAYER_QUEUE_ANIM_MS    = RAIL_ANIM_MS

# Medidas del shell móvil / compacto (< 600 px o Android)
MOBILE_COMPACT_BP       = 600
MOBILE_HEADER_H         = 52
MOBILE_NAV_BAR_H        = 54
MOBILE_MINI_PLAYER_H    = 60
MOBILE_MINI_THUMB_SZ    = 42
MOBILE_MINI_PROGRESS_H  = 2
MOBILE_TOUCH_TARGET     = 48
CARD_MENU_HIT_W         = 40  # zona del ⋮ superpuesta a una tarjeta
CARD_MENU_HIT_H         = 44
ACTION_BTN_H            = 36  # Alto único para filas de acciones y botones de diálogo en PC
MOBILE_ACTION_BAR_H     = 56
MOBILE_DIALOG_MARGIN    = 32
MOBILE_BASE_UI_SCALE    = 0.80  # 100 % en móvil/Android equivale al 80 % del layout desktop
MOBILE_BASE_FONT_SCALE  = 0.88  # reducción adicional de títulos grandes (>= FS_ROW) en móvil

# Listas de selección en diálogos: se muestran por tramos para no construir
# cientos de checkboxes de golpe. El buscador sigue filtrando el total.
DIALOG_OPTION_LIMIT = 80

# Onboarding (primera ejecución): recuadro fijo + fondo de red de puntos.
# Los colores salen de ACCENT/BORDER_MUTED/TEXT_DIM; aquí solo medidas y alfas.
ONBOARDING_CARD_W      = 740
ONBOARDING_CARD_H      = 580
ONBOARDING_CARD_ALPHA  = 0.92   # opacidad de BG_SURFACE: deja ver la red detrás
ONBOARDING_SLIDE       = 0.04   # desplazamiento horizontal relativo entre pasos
ONBOARDING_STAGGER_MS  = 70     # retraso entre elementos al entrar un paso
ONBOARDING_BG_POINTS   = 48
ONBOARDING_BG_LINK     = 150    # distancia máxima (px) para unir dos puntos
ONBOARDING_BG_FPS      = 24     # acotado a 20-24 fps para reducir CPU en Flet
ONBOARDING_BG_SPEED    = 12     # px/s de la capa más cercana
# Profundidad falsa por capas: (factor de velocidad, radio, alfa del punto).
ONBOARDING_BG_LAYERS   = ((0.4, 1.4, 0.35), (0.7, 2.0, 0.55), (1.0, 2.8, 0.85))
# Trazos por arista: continua, discontinua, punteada.
ONBOARDING_BG_DASHES   = (None, (7, 5), (1.5, 5))

# Fondo DISCO del onboarding (modo H: capa estática + arcos/sello vectoriales giratorios).
ONBOARDING_DISC_BODY        = "#FF060609"
# Cuerpo de vinilo oscuro auténtico sobre temas claros (p. ej. Washi).
VINYL_LIGHT_BODY_COLORS: tuple[str, ...] = (
    "#FF15171C",
    "#FF1D2028",
    "#FF262A34",
    "#FF2E3340",
    "#FF3B4150",
    "#FF2A2E39",
)
VINYL_LIGHT_TEXT: str = "#FFF4F1EA"
ONBOARDING_DISC_SEAL        = HANKO
ONBOARDING_DISC_MASK_MARGIN = 26
# (cx_frac, cy_frac, r_frac, groove_alpha, rpm, use_accent) — misma dirección (+).
ONBOARDING_DISC_SPECS = (
    (1.00, -0.04, 0.46, 0.17, 1.1, True),
    (-0.02, 1.03, 0.40, 0.13, 0.7, False),
)

# Paletas oscuras alternativas (fuente: melomaniac-ui-demo/tools/make_themes.py).
# Se aplican al importar tokens al arrancar; el cambio en Config aplica al reiniciar.
DARK_THEME_OVERRIDES: dict[str, dict[str, str]] = {
    "bermellon": {
        "ACCENT": "#FFF0614E", "ACCENT_HOVER": "#FFFF7B69", "ACCENT_DIM": "#FFB83F2F", "ACCENT_HALO": "#FF5C2B24",
        "BG_DEEP": "#FF0A0605", "BG_PANEL": "#FF110A08", "BG_SURFACE": "#FF1A1210", "SIDEBAR_BG": "#FF150E0C",
        "BG_LIST": "#FF201714", "BG_INPUT": "#FF201714", "BG_HOVER": "#FF2A1E1A", "CHIP_BG": "#FF2A1E1A",
        "SKELETON_DARK": "#FF150E0C", "BG_INSET": "#FF0A0605",
        "BORDER_LIGHT": "#FF4D3C36", "BORDER_CONTROL": "#FF6A534B", "BORDER_MUTED": "#FF382B27", "BORDER_ROW": "#FF2B211E",
        "TEXT_PRIMARY": "#FFFBF1EC", "TEXT_MUTED": "#FFA4918A", "SHADOW_INK": "#FF8C2A22", "SHADOW_INK_2": "#FF3C1410",
    },
    "matcha": {
        "ACCENT": "#FF7CCB8C", "ACCENT_HOVER": "#FF9ADBA7", "ACCENT_DIM": "#FF4E9A60", "ACCENT_HALO": "#FF254A33",
        "BG_DEEP": "#FF040806", "BG_PANEL": "#FF09100B", "BG_SURFACE": "#FF0F1812", "SIDEBAR_BG": "#FF0B130D",
        "BG_LIST": "#FF15211A", "BG_INPUT": "#FF15211A", "BG_HOVER": "#FF1C2B22", "CHIP_BG": "#FF1C2B22",
        "SKELETON_DARK": "#FF0B130D", "BG_INSET": "#FF040806",
        "BORDER_LIGHT": "#FF3F5446", "BORDER_CONTROL": "#FF567360", "BORDER_MUTED": "#FF2B3D32", "BORDER_ROW": "#FF22312A",
        "TEXT_PRIMARY": "#FFF0F8F2", "TEXT_MUTED": "#FF8A9E90", "SHADOW_INK": "#FF2D6B45", "SHADOW_INK_2": "#FF0E2A1A",
    },
    "valvula": {
        "ACCENT": "#FFF2A93B", "ACCENT_HOVER": "#FFFFBE5C", "ACCENT_DIM": "#FFB77A18", "ACCENT_HALO": "#FF5A3E14",
        "BG_DEEP": "#FF090603", "BG_PANEL": "#FF110B06", "BG_SURFACE": "#FF1A1109", "SIDEBAR_BG": "#FF140D07",
        "BG_LIST": "#FF21160C", "BG_INPUT": "#FF21160C", "BG_HOVER": "#FF2C1E11", "CHIP_BG": "#FF2C1E11",
        "SKELETON_DARK": "#FF140D07", "BG_INSET": "#FF090603",
        "BORDER_LIGHT": "#FF5A4630", "BORDER_CONTROL": "#FF765D41", "BORDER_MUTED": "#FF3A2C1D", "BORDER_ROW": "#FF2F2418",
        "TEXT_PRIMARY": "#FFFFF6E8", "TEXT_MUTED": "#FFA8977F", "SHADOW_INK": "#FF8A5410", "SHADOW_INK_2": "#FF2E1A06",
    },
    "glicina": {
        "ACCENT": "#FFA78BFA", "ACCENT_HOVER": "#FFBFA8FF", "ACCENT_DIM": "#FF6E52C4", "ACCENT_HALO": "#FF3A2D63",
        "BG_DEEP": "#FF06040A", "BG_PANEL": "#FF0E0A14", "BG_SURFACE": "#FF151020", "SIDEBAR_BG": "#FF110C19",
        "BG_LIST": "#FF1C1529", "BG_INPUT": "#FF1C1529", "BG_HOVER": "#FF271D38", "CHIP_BG": "#FF271D38",
        "SKELETON_DARK": "#FF110C19", "BG_INSET": "#FF06040A",
        "BORDER_LIGHT": "#FF51466C", "BORDER_CONTROL": "#FF6D5F8F", "BORDER_MUTED": "#FF352C48", "BORDER_ROW": "#FF2B2340",
        "TEXT_PRIMARY": "#FFF5F1FF", "TEXT_MUTED": "#FF9A93AD", "SHADOW_INK": "#FF4B33A0", "SHADOW_INK_2": "#FF1D1245",
    },
    "hielo": {
        "ACCENT": "#FF5CC8D7", "ACCENT_HOVER": "#FF82DAE6", "ACCENT_DIM": "#FF2F8E9C", "ACCENT_HALO": "#FF1F4650",
        "BG_DEEP": "#FF03080A", "BG_PANEL": "#FF081116", "BG_SURFACE": "#FF0E1A21", "SIDEBAR_BG": "#FF0A141A",
        "BG_LIST": "#FF12222B", "BG_INPUT": "#FF12222B", "BG_HOVER": "#FF192E3A", "CHIP_BG": "#FF192E3A",
        "SKELETON_DARK": "#FF0A141A", "BG_INSET": "#FF03080A",
        "BORDER_LIGHT": "#FF3F5866", "BORDER_CONTROL": "#FF57788A", "BORDER_MUTED": "#FF2A3F4B", "BORDER_ROW": "#FF213440",
        "TEXT_PRIMARY": "#FFEEF9FC", "TEXT_MUTED": "#FF86A0AB", "SHADOW_INK": "#FF1E6F7D", "SHADOW_INK_2": "#FF0A2B33",
    },
    "washi": {
        "ACCENT": "#FF2F5D8A", "ACCENT_HOVER": "#FF23496E", "ACCENT_DIM": "#FF4E78A3", "ACCENT_HALO": "#FFDCE6F0",
        "ON_ACCENT": "#FFFAF7F0",
        "PAPER_BG": "#FFFCF9F3",
        "BG_DEEP": "#FFF6F1E6", "BG_PANEL": "#FFEDE6D6", "BG_SURFACE": "#FFFAF7F0", "SIDEBAR_BG": "#FFEFE8D9",
        "BG_LIST": "#FFF1EBDC", "BG_INPUT": "#FFFCF9F3", "BG_HOVER": "#FFE5DEC9", "CHIP_BG": "#FFE8E1D0",
        "SKELETON_DARK": "#FFE6DFCE", "BG_INSET": "#FFE9E2D0",
        "BORDER_LIGHT": "#FFC8BFA9", "BORDER_CONTROL": "#FF9E947E", "BORDER_MUTED": "#FFD6CEBC", "BORDER_ROW": "#FFE2DAC9",
        "TEXT_PRIMARY": "#FF1B1814", "TEXT_MUTED": "#FF5E574B", "TEXT_DIM": "#FF8F8676", "DECOR_LINE": "#FF8F8676",
        "SHADOW_INK": "#FFC7BEB0", "SHADOW_INK_2": "#FFDCD4C5",
        "OVERLAY_06": "#0A1B1814", "OVERLAY_08": "#0F1B1814", "OVERLAY_10": "#141B1814",
        "OVERLAY_14": "#1F1B1814", "OVERLAY_18": "#291B1814",
        "WARN_BG": "#1AA66300", "WARN_BORDER": "#55A66300",
        "SUCCESS": "#FF0F7A52", "WARNING": "#FFA66300", "ERROR_COL": "#FFC42B2B",
    },
}

LIGHT_THEMES: frozenset[str] = frozenset({"washi"})
IMPLEMENTED_THEMES: tuple[str, ...] = ("sala", "bermellon", "matcha", "valvula", "glicina", "hielo", "washi")
_BUILTIN_LIGHT_THEMES = LIGHT_THEMES
_PLATFORM_BRIGHTNESS_OVERRIDE: str | None = None


def register_custom_themes(themes: list[dict[str, str]]) -> None:
    """Publica los temas del usuario como cualquier otra paleta."""
    global LIGHT_THEMES
    for key in [k for k in DARK_THEME_OVERRIDES if k.startswith(custom.CUSTOM_PREFIX)]:
        del DARK_THEME_OVERRIDES[key]
    light = set()
    for theme in themes:
        colors = [theme[k] for k in custom.CORE_KEYS]
        DARK_THEME_OVERRIDES[theme["id"]] = custom.derive_palette(*colors)
        if custom.is_light(colors[0]):
            light.add(theme["id"])
    LIGHT_THEMES = _BUILTIN_LIGHT_THEMES | light


def set_platform_brightness_override(brightness: str | None) -> None:
    """Guarda el brillo del SO reportado por Android/eventos nativos ('light' | 'dark')."""
    global _PLATFORM_BRIGHTNESS_OVERRIDE
    raw = str(brightness or "").strip().lower()
    if raw in ("light", "dark"):
        _PLATFORM_BRIGHTNESS_OVERRIDE = raw
    elif raw.endswith(".light"):
        _PLATFORM_BRIGHTNESS_OVERRIDE = "light"
    elif raw.endswith(".dark"):
        _PLATFORM_BRIGHTNESS_OVERRIDE = "dark"
    else:
        _PLATFORM_BRIGHTNESS_OVERRIDE = None


def _detect_linux_desktop_brightness() -> str | None:
    """Fallback ligero en Linux cuando Flet aún no informa ``page.platform_brightness``."""
    if not sys.platform.startswith("linux"):
        return None
    import shutil
    import subprocess

    if shutil.which("gsettings"):
        try:
            out = subprocess.check_output(
                ["gsettings", "get", "org.gnome.desktop.interface", "color-scheme"],
                text=True,
                timeout=1.0,
                stderr=subprocess.DEVNULL,
            ).strip().lower()
            if "dark" in out:
                return "dark"
            if "light" in out or "default" in out:
                return "light"
        except Exception:
            pass
    return None


def is_light_theme(theme_id: str | None = None) -> bool:
    """Devuelve ``True`` si ``theme_id`` (o el tema activo) es un tema claro."""
    tid = str(ACTIVE_THEME if theme_id is None else theme_id).strip().lower()
    return tid in LIGHT_THEMES


def resolve_effective_theme(theme_id: str | None, page=None, *, brightness: str | None = None) -> str:
    """Resuelve ``'system'`` según el brillo real del SO (claro → ``washi``, oscuro → ``sala``)."""
    tid = str(theme_id or "").strip().lower()
    if tid == "system":
        candidates = (
            brightness,
            # El último evento del SO manda; ``page`` puede conservar el del arranque.
            _PLATFORM_BRIGHTNESS_OVERRIDE,
            getattr(page, "platform_brightness", None) if page is not None else None,
            getattr(getattr(page, "media", None), "platform_brightness", None) if page is not None else None,
        )
        for cand in candidates:
            if cand is None:
                continue
            b_str = str(getattr(cand, "value", cand)).strip().lower()
            if b_str == "light" or b_str.endswith(".light"):
                return "washi"
            if b_str == "dark" or b_str.endswith(".dark"):
                return "sala"
        linux_b = _detect_linux_desktop_brightness()
        if linux_b == "light":
            return "washi"
        return "sala"
    if tid in IMPLEMENTED_THEMES or tid in DARK_THEME_OVERRIDES:
        return tid
    return "sala"


def get_theme_swatches(theme_id: str) -> tuple[str, str, str]:
    """Devuelve ``(bg_deep, bg_surface, accent)`` del tema desde la fuente única de tokens."""
    tid = str(theme_id or "sala").strip().lower()
    overrides = DARK_THEME_OVERRIDES.get(tid) or {}
    return (
        overrides.get("BG_DEEP", _BASE_THEME_TOKENS["BG_DEEP"]),
        overrides.get("BG_SURFACE", _BASE_THEME_TOKENS["BG_SURFACE"]),
        overrides.get("ACCENT", _BASE_THEME_TOKENS["ACCENT"]),
    )


_THEME_TOKEN_KEYS: tuple[str, ...] = (
    "ACCENT", "ACCENT_HOVER", "ACCENT_DIM", "ACCENT_HALO", "ON_ACCENT", "PAPER_BG",
    "BG_DEEP", "BG_PANEL", "BG_SURFACE", "SIDEBAR_BG",
    "BG_LIST", "BG_INPUT", "BG_HOVER", "CHIP_BG",
    "SKELETON_DARK", "BG_INSET",
    "BORDER_LIGHT", "BORDER_CONTROL", "BORDER_MUTED", "BORDER_ROW",
    "TEXT_PRIMARY", "TEXT_MUTED", "TEXT_DIM", "DECOR_LINE",
    "SHADOW_INK", "SHADOW_INK_2",
    "OVERLAY_06", "OVERLAY_08", "OVERLAY_10", "OVERLAY_14", "OVERLAY_18",
    "WARN_BG", "WARN_BORDER", "SUCCESS", "WARNING", "ERROR_COL",
    "GLASS_BG", "GLASS_SURFACE", "GLASS_SIDEBAR", "GLASS_BORDER",
)
_RADIUS_TOKEN_KEYS: tuple[str, ...] = ("RADIUS_SHARP", "RADIUS_SM", "RADIUS_FLOAT", "RADIUS_ART")
_BASE_THEME_TOKENS: dict[str, str] = {k: globals()[k] for k in _THEME_TOKEN_KEYS}


def _with_alpha_hex(color_hex: str, alpha: float) -> str:
    """Devuelve ``#AARRGGBB`` aplicando ``alpha`` (0..1) a un color hex ``#FFRRGGBB`` o ``#RRGGBB``."""
    raw = str(color_hex or "").strip().lstrip("#")
    rgb = raw[-6:] if len(raw) >= 6 else "080808"
    a = max(0, min(255, int(round(alpha * 255))))
    return f"#{a:02X}{rgb.upper()}"


def _blend_hex(hex_a: str, hex_b: str, weight_b: float) -> str:
    """Mezcla dos colores hex (``weight_b`` en 0..1) para tinte cromático tipo Mica."""
    ra = str(hex_a or "").strip().lstrip("#")[-6:] or "080808"
    rb = str(hex_b or "").strip().lstrip("#")[-6:] or "080808"
    w = max(0.0, min(1.0, float(weight_b)))
    ar, ag, ab = int(ra[0:2], 16), int(ra[2:4], 16), int(ra[4:6], 16)
    br, bg, bb = int(rb[0:2], 16), int(rb[2:4], 16), int(rb[4:6], 16)
    r = int(round(ar * (1.0 - w) + br * w))
    g = int(round(ag * (1.0 - w) + bg * w))
    b = int(round(ab * (1.0 - w) + bb * w))
    return f"#FF{r:02X}{g:02X}{b:02X}"


def _sync_glass_tokens_for_active_theme(theme_id: str) -> None:
    """Deriva los tokens Mica/Acrylic desde la paleta activa (tinte + transparencia viva)."""
    light = is_light_theme(theme_id)
    halo = globals()["ACCENT_HALO"]
    bg_tint = _blend_hex(globals()["BG_PANEL"], halo, 0.14 if light else 0.18)
    surf_tint = _blend_hex(globals()["BG_SURFACE"], halo, 0.10 if light else 0.14)
    side_tint = _blend_hex(globals()["SIDEBAR_BG"], halo, 0.12 if light else 0.16)
    globals()["GLASS_BG"] = _with_alpha_hex(bg_tint, 0.58 if light else 0.44)
    globals()["GLASS_SURFACE"] = _with_alpha_hex(surf_tint, 0.74 if light else 0.62)
    globals()["GLASS_SIDEBAR"] = _with_alpha_hex(side_tint, 0.64 if light else 0.50)
    hc = bool(globals().get("ACTIVE_HIGH_CONTRAST", False))
    if light:
        globals()["GLASS_BORDER"] = GLASS_BORDER_LIGHT_HC if hc else GLASS_BORDER_LIGHT
    else:
        globals()["GLASS_BORDER"] = GLASS_BORDER_DARK_HC if hc else GLASS_BORDER_DARK


def resolve_radius_values(preset_or_sharp: str | int | float | None = None) -> tuple[int, int, int, int]:
    """Resuelve ``(RADIUS_SHARP, RADIUS_SM, RADIUS_FLOAT, RADIUS_ART)`` desde preset o número."""
    if isinstance(preset_or_sharp, (int, float)) and not isinstance(preset_or_sharp, bool):
        sharp = max(0, min(12, int(round(preset_or_sharp))))
        sm = min(20, int(round(sharp * 1.5))) if sharp > 0 else 0
        flt = min(24, int(round(sharp * 1.8))) if sharp > 0 else 0
        art = min(8, max(0, int(round(sharp * 0.7)))) if sharp > 0 else 0
        return (sharp, sm, flt, art)
    key = str(preset_or_sharp or "neo_ukiyo").strip().lower()
    return RADIUS_PRESETS.get(key, RADIUS_PRESETS["neo_ukiyo"])


def apply_radius_tokens(preset: str = "neo_ukiyo") -> str:
    """Actualiza ``RADIUS_SHARP``, ``RADIUS_SM``, ``RADIUS_FLOAT`` y ``RADIUS_ART`` según el preset."""
    global ACTIVE_RADIUS_PRESET
    key = str(preset or "neo_ukiyo").strip().lower()
    if key not in RADIUS_PRESETS:
        key = "neo_ukiyo"
    sharp, sm, flt, art = resolve_radius_values(key)
    globals()["RADIUS_SHARP"] = sharp
    globals()["RADIUS_SM"] = sm
    globals()["RADIUS_FLOAT"] = flt
    globals()["RADIUS_ART"] = art
    ACTIVE_RADIUS_PRESET = key
    return key


def apply_surface_tokens(style: str = "docked") -> str:
    """Actualiza ``ACTIVE_SURFACE_STYLE`` ('docked' | 'floating')."""
    global ACTIVE_SURFACE_STYLE, ACTIVE_GLASS_EFFECT
    key = str(style or "docked").strip().lower()
    if key == "glass":
        ACTIVE_SURFACE_STYLE = "floating"
        ACTIVE_GLASS_EFFECT = True
        return "floating"
    if key not in ("docked", "floating"):
        key = "docked"
    ACTIVE_SURFACE_STYLE = key
    return key


def apply_glass_tokens(enabled: bool = False) -> bool:
    """Actualiza ``ACTIVE_GLASS_EFFECT`` independientemente de acoplado/flotante."""
    global ACTIVE_GLASS_EFFECT
    ACTIVE_GLASS_EFFECT = bool(enabled)
    return ACTIVE_GLASS_EFFECT


def apply_glass_grain_tokens(grain: str = "none") -> str:
    """Actualiza ``ACTIVE_GLASS_GRAIN`` ('none' | 'subtle' | 'acrylic')."""
    global ACTIVE_GLASS_GRAIN
    key = str(grain or "none").strip().lower()
    if key not in ("none", "subtle", "acrylic"):
        key = "none"
    ACTIVE_GLASS_GRAIN = key
    return key


def apply_theme_tokens(theme_id: str) -> str:
    """Aplica el override de paleta oscura sobre los tokens del módulo.

    Restaura primero los valores base (``sala``) y valida que cada clave de
    override pertenezca a ``_BASE_THEME_TOKENS`` para evitar typos silenciosos.
    """
    global ACTIVE_THEME
    tid = str(theme_id or "").strip().lower()
    globals().update(_BASE_THEME_TOKENS)
    overrides = DARK_THEME_OVERRIDES.get(tid)
    if overrides:
        unknown = [k for k in overrides if k not in _BASE_THEME_TOKENS]
        if unknown:
            raise KeyError(f"Claves de tema desconocidas en {tid!r}: {', '.join(unknown)}")
        globals().update(overrides)
        ACTIVE_THEME = tid
        _sync_glass_tokens_for_active_theme(tid)
        return tid
    ACTIVE_THEME = "sala"
    _sync_glass_tokens_for_active_theme("sala")
    return "sala"


def _remap_color_str(val: str, color_map: dict[str, str], ci_map: dict[str, str]) -> str | None:
    """Remapea color exacto, ``<color>,<alpha>`` (ft.Colors.with_opacity) o ``#AARRGGBB``."""
    hit = color_map.get(val)
    if hit is not None:
        return hit
    low = val.lower()
    hit_ci = ci_map.get(low)
    if hit_ci is not None:
        return hit_ci
    # Formato de ft.Colors.with_opacity en Flet 1.1.x: "#FFRRGGBB,0.15" o "#RRGGBB,0.15"
    if "," in val:
        base_part, alpha_part = val.split(",", 1)
        mapped_base = _remap_color_str(base_part.strip(), color_map, ci_map)
        if mapped_base is not None:
            return f"{mapped_base},{alpha_part}"
        return None
    # Formato #AARRGGBB (9 chars) comparando por sufijo RRGGBB contra tokens #FFRRGGBB o #RRGGBB
    if len(val) == 9 and val.startswith("#"):
        rgb = low[3:]
        mapped = ci_map.get(f"#ff{rgb}") or ci_map.get(f"#{rgb}")
        if mapped is not None and mapped.startswith("#"):
            mapped_rgb = mapped[-6:]
            if len(mapped_rgb) == 6:
                return f"#{val[1:3]}{mapped_rgb}"
    return None


def _remap_border_colors(border, color_map: dict[str, str], ci_map: dict[str, str] | None = None):
    """Reemplaza colores de un ``ft.Border`` que coincidan con ``color_map``."""
    import flet as ft

    ci = ci_map if ci_map is not None else {k.lower(): v for k, v in color_map.items()}
    changed = False
    sides = {}
    for side_name in ("left", "top", "right", "bottom"):
        side = getattr(border, side_name, None)
        side_col = getattr(side, "color", None)
        mapped = _remap_color_str(side_col, color_map, ci) if isinstance(side_col, str) else None
        if side is not None and mapped is not None:
            sides[side_name] = ft.BorderSide(side.width, mapped)
            changed = True
        else:
            sides[side_name] = side
    if not changed:
        return border
    return ft.Border(**sides)


def _remap_state_or_value(val, color_map: dict[str, str], ci_map: dict[str, str]):
    """Remapea colores en ``str``, ``BorderSide``, ``BoxShadow`` o ``dict[ControlState, ...]``."""
    import flet as ft

    if isinstance(val, str):
        mapped = _remap_color_str(val, color_map, ci_map)
        return mapped if mapped is not None else val
    if isinstance(val, ft.BorderSide):
        sc = getattr(val, "color", None)
        mapped = _remap_color_str(sc, color_map, ci_map) if isinstance(sc, str) else None
        return ft.BorderSide(val.width, mapped) if mapped is not None else val
    if isinstance(val, ft.OutlineInputBorder):
        bs = getattr(val, "side", None)
        if isinstance(bs, ft.BorderSide):
            new_bs = _remap_state_or_value(bs, color_map, ci_map)
            if new_bs is not bs:
                val.side = new_bs
        return val
    if isinstance(val, ft.BoxShadow):
        sc = getattr(val, "color", None)
        mapped = _remap_color_str(sc, color_map, ci_map) if isinstance(sc, str) else None
        if mapped is not None:
            val.color = mapped
        return val
    if isinstance(val, dict):
        changed = False
        new_d = {}
        for k, v in val.items():
            nv = _remap_state_or_value(v, color_map, ci_map)
            if nv is not v:
                changed = True
            new_d[k] = nv
        return new_d if changed else val
    return val


def _recolor_control_tree(roots: list, color_map: dict[str, str]) -> int:
    """Actualiza colores literales de tokens en controles ya montados (incl. ButtonStyle y Canvas)."""
    if not color_map:
        return 0
    import flet as ft

    ci_map = {k.lower(): v for k, v in color_map.items()}
    updated = 0
    seen: set[int] = set()
    stack = list(roots)
    while stack:
        node = stack.pop()
        if node is None:
            continue
        nid = id(node)
        if nid in seen:
            continue
        seen.add(nid)
        if getattr(node, "_skip_theme_recolor", False):
            continue
        retheme_fn = getattr(node, "retheme", None)
        if callable(retheme_fn):
            try:
                retheme_fn()
                updated += 1
            except Exception:
                pass
        for attr in (
            "bgcolor",
            "color",
            "icon_color",
            "hover_color",
            "active_color",
            "inactive_color",
            "shadow_color",
            "fill_color",
            "check_color",
            "indicator_color",
            "overlay_color",
            "active_track_color",
            "inactive_track_color",
            "thumb_color",
            "track_color",
            "border_color",
            "focused_border_color",
            "cursor_color",
            "selection_color",
            "border_side",
        ):
            try:
                cur = getattr(node, attr, None)
                if cur is None:
                    continue
                new_val = _remap_state_or_value(cur, color_map, ci_map)
                if new_val is not cur:
                    setattr(node, attr, new_val)
                    updated += 1
            except Exception:
                pass
        for style_attr in ("text_style", "label_style", "hint_style", "helper_style"):
            try:
                ts = getattr(node, style_attr, None)
                tsc = getattr(ts, "color", None) if ts is not None else None
                if isinstance(tsc, str):
                    mapped = _remap_color_str(tsc, color_map, ci_map)
                    if mapped is not None:
                        ts.color = mapped
                        updated += 1
            except Exception:
                pass
        try:
            border = getattr(node, "border", None)
            if isinstance(border, ft.Border):
                new_border = _remap_border_colors(border, color_map, ci_map)
                if new_border is not border:
                    node.border = new_border
                    updated += 1
            elif isinstance(border, (dict, ft.OutlineInputBorder)):
                new_border = _remap_state_or_value(border, color_map, ci_map)
                if new_border is not border:
                    node.border = new_border
                    updated += 1
        except Exception:
            pass
        try:
            style = getattr(node, "style", None)
            if isinstance(style, ft.ButtonStyle):
                for sattr in ("bgcolor", "color", "icon_color", "overlay_color", "shadow_color", "side"):
                    cur_s = getattr(style, sattr, None)
                    if cur_s is None:
                        continue
                    new_s = _remap_state_or_value(cur_s, color_map, ci_map)
                    if new_s is not cur_s:
                        setattr(style, sattr, new_s)
                        updated += 1
        except Exception:
            pass
        try:
            grad = getattr(node, "gradient", None)
            gcolors = getattr(grad, "colors", None) if grad is not None else None
            if isinstance(gcolors, list) and gcolors:
                new_g = []
                g_changed = False
                for c in gcolors:
                    if isinstance(c, str):
                        mc = _remap_color_str(c, color_map, ci_map)
                        if mc is not None and mc != c:
                            new_g.append(mc)
                            g_changed = True
                            continue
                    new_g.append(c)
                if g_changed:
                    grad.colors = new_g
                    updated += 1
        except Exception:
            pass
        try:
            shadow = getattr(node, "shadow", None)
            if isinstance(shadow, ft.BoxShadow):
                old_c = getattr(shadow, "color", None)
                _remap_state_or_value(shadow, color_map, ci_map)
                if getattr(shadow, "color", None) != old_c:
                    node.shadow = ft.BoxShadow(
                        spread_radius=shadow.spread_radius,
                        blur_radius=shadow.blur_radius,
                        color=shadow.color,
                        offset=shadow.offset,
                        blur_style=shadow.blur_style,
                    )
                    updated += 1
            elif isinstance(shadow, list):
                sh_changed = False
                new_shadows = []
                for sh in shadow:
                    if isinstance(sh, ft.BoxShadow):
                        old_c = getattr(sh, "color", None)
                        _remap_state_or_value(sh, color_map, ci_map)
                        if getattr(sh, "color", None) != old_c:
                            sh_changed = True
                            new_shadows.append(
                                ft.BoxShadow(
                                    spread_radius=sh.spread_radius,
                                    blur_radius=sh.blur_radius,
                                    color=sh.color,
                                    offset=sh.offset,
                                    blur_style=sh.blur_style,
                                )
                            )
                            continue
                    new_shadows.append(sh)
                if sh_changed:
                    node.shadow = new_shadows
                    updated += 1
        except Exception:
            pass
        try:
            shapes = getattr(node, "shapes", None)
            if isinstance(shapes, (list, tuple)):
                for shp in shapes:
                    paint = getattr(shp, "paint", None)
                    pcol = getattr(paint, "color", None) if paint is not None else None
                    if isinstance(pcol, str):
                        mapped = _remap_color_str(pcol, color_map, ci_map)
                        if mapped is not None:
                            paint.color = mapped
                            updated += 1
        except Exception:
            pass
        for child_attr in ("content", "leading", "trailing", "title", "subtitle", "icon", "selected_icon"):
            child = getattr(node, child_attr, None)
            if child is not None:
                stack.append(child)
        for list_attr in ("controls", "destinations", "actions", "items"):
            children = getattr(node, list_attr, None)
            if isinstance(children, (list, tuple)):
                stack.extend(children)
    return updated


def _remap_callable_defaults(fn, color_map: dict[str, str]) -> None:
    """Actualiza defaults de función que capturaron tokens de color al importar."""
    defs = getattr(fn, "__defaults__", None)
    if defs:
        changed = False
        new_defs = []
        for val in defs:
            mapped = color_map.get(val) if isinstance(val, str) else None
            if mapped is not None:
                new_defs.append(mapped)
                changed = True
            else:
                new_defs.append(val)
        if changed:
            fn.__defaults__ = tuple(new_defs)
    kwdefs = getattr(fn, "__kwdefaults__", None)
    if kwdefs:
        for k, val in list(kwdefs.items()):
            mapped = color_map.get(val) if isinstance(val, str) else None
            if mapped is not None:
                kwdefs[k] = mapped


def _remap_module_function_defaults(mod_name: str, mod_dict: dict, color_map: dict[str, str]) -> None:
    """Propaga el nuevo tema a los argumentos por defecto de funciones/métodos en ``ui.*``."""
    import inspect

    if not color_map:
        return
    for obj in list(mod_dict.values()):
        if getattr(obj, "__module__", None) != mod_name:
            continue
        if inspect.isfunction(obj):
            _remap_callable_defaults(obj, color_map)
        elif inspect.isclass(obj):
            for member in list(vars(obj).values()):
                # Un método definido en otro módulo se actualiza allí; dos pasadas encadenarían colores.
                if inspect.isfunction(member) and member.__module__ == mod_name:
                    _remap_callable_defaults(member, color_map)


def reload_theme_live(page, theme_id: str, *, brightness: str | None = None) -> str:
    """Aplica ``theme_id`` en vivo sobre tokens, módulos ``ui.*`` y la página activa.

    1) Actualiza los tokens del módulo vía ``apply_theme_tokens(theme_id)``.
    2) Propaga los nuevos valores de ``_THEME_TOKEN_KEYS`` a los módulos ya
       importados bajo ``ui.*`` (variables y defaults de función).
    3) Actualiza ``page.bgcolor``, ``page.theme``, ``page.dark_theme``,
       repinta controles ya montados y refresca la página.
    """
    if brightness is not None:
        set_platform_brightness_override(brightness)
    old_tokens = {k: globals()[k] for k in _THEME_TOKEN_KEYS}
    effective_id = resolve_effective_theme(theme_id, page=page, brightness=brightness)
    resolved = apply_theme_tokens(effective_id)
    new_tokens = {k: globals()[k] for k in _THEME_TOKEN_KEYS}
    color_map = {
        old_tokens[k]: new_tokens[k]
        for k in _THEME_TOKEN_KEYS
        if old_tokens[k] != new_tokens[k]
    }

    for mod_name, mod in list(sys.modules.items()):
        if mod is None or mod_name == __name__:
            continue
        if mod_name != "ui" and not mod_name.startswith("ui."):
            continue
        mod_dict = getattr(mod, "__dict__", None)
        if not isinstance(mod_dict, dict):
            continue
        for key in _THEME_TOKEN_KEYS:
            if key in mod_dict and (
                mod_dict[key] == old_tokens[key]
                or (isinstance(mod_dict[key], str) and mod_dict[key].startswith("#"))
            ):
                mod_dict[key] = new_tokens[key]
        _remap_module_function_defaults(mod_name, mod_dict, color_map)

    if page is not None:
        from ui.components.widgets import build_accessibility_theme, safe_update

        try:
            page.bgcolor = BG_DEEP
        except Exception:
            pass
        theme = build_accessibility_theme()
        try:
            import flet as ft
            page.theme_mode = ft.ThemeMode.LIGHT if is_light_theme(resolved) else ft.ThemeMode.DARK
            page.theme = theme
            page.dark_theme = theme
        except Exception:
            pass
        roots: list = []
        if isinstance(getattr(page, "controls", None), list):
            roots.extend(page.controls)
        if isinstance(getattr(page, "overlay", None), list):
            roots.extend(page.overlay)
        views = getattr(page, "views", None)
        if isinstance(views, list):
            for view in views:
                roots.append(view)
                for attr in ("appbar", "navigation_bar", "bottom_appbar", "drawer", "end_drawer"):
                    child = getattr(view, attr, None)
                    if child is not None:
                        roots.append(child)
        get_extra = getattr(page, "_get_theme_roots", None)
        if callable(get_extra):
            try:
                extra_roots = get_extra()
                if isinstance(extra_roots, (list, tuple)):
                    roots.extend(extra_roots)
            except Exception:
                pass
        if roots and color_map:
            _recolor_control_tree(roots, color_map)
        safe_update(page)

    return resolved


def _remap_radius_value(val, radius_map: dict[int, int]):
    """Remapea un entero/float o ``ft.BorderRadius`` sin tocar ``0`` ni ``RADIUS_PILL`` (999)."""
    import flet as ft

    if isinstance(val, bool) or val is None:
        return val
    if isinstance(val, (int, float)):
        iv = int(val)
        if iv in (0, RADIUS_PILL):
            return val
        if float(val) == float(iv) and iv in radius_map:
            return radius_map[iv]
        return val
    if isinstance(val, ft.BorderRadius):
        changed = False
        corners = {}
        for attr in ("top_left", "top_right", "bottom_left", "bottom_right"):
            cur = getattr(val, attr, 0)
            nxt = _remap_radius_value(cur, radius_map)
            corners[attr] = nxt
            if nxt != cur:
                changed = True
        if changed:
            return ft.BorderRadius.only(**corners)
    return val


def _remap_control_radii(roots: list, radius_map: dict[int, int]) -> int:
    """Actualiza solo propiedades explícitas de radio en controles montados."""
    import flet as ft

    if not radius_map:
        return 0
    updated = 0
    seen: set[int] = set()
    stack = list(roots)
    while stack:
        node = stack.pop()
        if node is None:
            continue
        nid = id(node)
        if nid in seen:
            continue
        seen.add(nid)
        if getattr(node, "_skip_radius_remap", False) or getattr(node, "_frozen", False):
            continue
        sync_preset = getattr(node, "sync_radius_preset", None)
        if callable(sync_preset):
            try:
                sync_preset()
                updated += 1
            except Exception:
                pass
        try:
            br = getattr(node, "border_radius", None)
            if br is not None:
                nbr = _remap_radius_value(br, radius_map)
                if nbr is not br and nbr != br:
                    node.border_radius = nbr
                    updated += 1
        except Exception:
            pass
        # Si el control tiene relieve de papel (paper_border/paper_shadow), sincronizar borde uniforme
        # en modos redondeados para que Flutter respete border_radius sin esquinas cuadradas.
        relief_meta = getattr(node, "_paper_relief_args", None)
        if isinstance(relief_meta, dict):
            try:
                from ui.components.surfaces import apply_paper_relief

                apply_paper_relief(node, **relief_meta)
                updated += 1
            except Exception:
                pass
        try:
            border = getattr(node, "border", None)
            if isinstance(border, ft.OutlineInputBorder):
                bbr = getattr(border, "border_radius", None)
                nbbr = _remap_radius_value(bbr, radius_map)
                if nbbr is not bbr and nbbr != bbr:
                    border.border_radius = nbbr
                    updated += 1
            elif isinstance(border, dict):
                for b_item in border.values():
                    if isinstance(b_item, ft.OutlineInputBorder):
                        bbr = getattr(b_item, "border_radius", None)
                        nbbr = _remap_radius_value(bbr, radius_map)
                        if nbbr is not bbr and nbbr != bbr:
                            b_item.border_radius = nbbr
                            updated += 1
        except Exception:
            pass
        try:
            shape = getattr(node, "shape", None)
            if isinstance(shape, ft.RoundedRectangleBorder):
                sr = getattr(shape, "radius", None)
                nsr = _remap_radius_value(sr, radius_map)
                if nsr is not sr and nsr != sr:
                    shape.radius = nsr
                    updated += 1
        except Exception:
            pass
        try:
            style = getattr(node, "style", None)
            if isinstance(style, ft.ButtonStyle):
                sh = getattr(style, "shape", None)
                if isinstance(sh, ft.RoundedRectangleBorder):
                    sr = getattr(sh, "radius", None)
                    nsr = _remap_radius_value(sr, radius_map)
                    if nsr is not sr and nsr != sr:
                        sh.radius = nsr
                        updated += 1
                elif isinstance(sh, dict):
                    for shp in sh.values():
                        if isinstance(shp, ft.RoundedRectangleBorder):
                            sr = getattr(shp, "radius", None)
                            nsr = _remap_radius_value(sr, radius_map)
                            if nsr is not sr and nsr != sr:
                                shp.radius = nsr
                                updated += 1
        except Exception:
            pass
        for child_attr in ("content", "leading", "trailing", "title", "subtitle", "icon", "selected_icon"):
            child = getattr(node, child_attr, None)
            if child is not None:
                stack.append(child)
        for list_attr in ("controls", "destinations", "actions", "items"):
            children = getattr(node, list_attr, None)
            if isinstance(children, (list, tuple)):
                stack.extend(children)
    return updated


def _collect_page_roots(page) -> list:
    roots: list = []
    if page is None:
        return roots
    if isinstance(getattr(page, "controls", None), list):
        roots.extend(page.controls)
    if isinstance(getattr(page, "overlay", None), list):
        roots.extend(page.overlay)
    views = getattr(page, "views", None)
    if isinstance(views, list):
        for view in views:
            roots.append(view)
            for attr in ("appbar", "navigation_bar", "bottom_appbar", "drawer", "end_drawer"):
                child = getattr(view, attr, None)
                if child is not None:
                    roots.append(child)
    get_extra = getattr(page, "_get_theme_roots", None)
    if callable(get_extra):
        try:
            extra_roots = get_extra()
            if isinstance(extra_roots, (list, tuple)):
                roots.extend(extra_roots)
        except Exception:
            pass
    return roots


def apply_high_contrast_tokens(enabled: bool | None) -> bool:
    """Actualiza ``ACTIVE_HIGH_CONTRAST`` y sincroniza el borde de cristal."""
    global ACTIVE_HIGH_CONTRAST
    ACTIVE_HIGH_CONTRAST = bool(enabled)
    _sync_glass_tokens_for_active_theme(ACTIVE_THEME)
    return ACTIVE_HIGH_CONTRAST


def reload_appearance_live(
    page,
    *,
    radius_preset: str | None = None,
    surface_style: str | None = None,
    glass_effect: bool | None = None,
    glass_grain: str | None = None,
    high_contrast: bool | None = None,
    update: bool = True,
) -> tuple[str, str]:
    """Aplica forma de bordes, disposición y efecto cristal en vivo sobre ``ui.*`` y la página."""
    old_radii = {k: globals()[k] for k in _RADIUS_TOKEN_KEYS}
    resolved_radius = (
        apply_radius_tokens(radius_preset)
        if radius_preset is not None
        else ACTIVE_RADIUS_PRESET
    )
    resolved_surface = (
        apply_surface_tokens(surface_style)
        if surface_style is not None
        else ACTIVE_SURFACE_STYLE
    )
    if glass_effect is not None:
        apply_glass_tokens(glass_effect)
    if glass_grain is not None:
        apply_glass_grain_tokens(glass_grain)
    if high_contrast is not None:
        apply_high_contrast_tokens(high_contrast)
        new_glass_border = globals()["GLASS_BORDER"]
        for mod_name, mod in list(sys.modules.items()):
            if mod is None or mod_name == __name__:
                continue
            if mod_name != "ui" and not mod_name.startswith("ui."):
                continue
            mod_dict = getattr(mod, "__dict__", None)
            if isinstance(mod_dict, dict) and "GLASS_BORDER" in mod_dict:
                mod_dict["GLASS_BORDER"] = new_glass_border
    new_radii = {k: globals()[k] for k in _RADIUS_TOKEN_KEYS}
    radius_map = {
        int(old_radii[k]): int(new_radii[k])
        for k in _RADIUS_TOKEN_KEYS
        if old_radii[k] != new_radii[k]
    }

    if radius_map:
        known_by_key = {
            "RADIUS_SHARP": {v[0] for v in RADIUS_PRESETS.values()},
            "RADIUS_SM": {v[1] for v in RADIUS_PRESETS.values()},
            "RADIUS_FLOAT": {v[2] for v in RADIUS_PRESETS.values()},
            "RADIUS_ART": {v[3] for v in RADIUS_PRESETS.values()},
        }
        for mod_name, mod in list(sys.modules.items()):
            if mod is None or mod_name == __name__:
                continue
            if mod_name != "ui" and not mod_name.startswith("ui."):
                continue
            mod_dict = getattr(mod, "__dict__", None)
            if not isinstance(mod_dict, dict):
                continue
            for key in _RADIUS_TOKEN_KEYS:
                if key in mod_dict and (
                    mod_dict[key] == old_radii[key]
                    or mod_dict[key] in known_by_key.get(key, ())
                ):
                    mod_dict[key] = new_radii[key]

    if page is not None:
        from ui.components.widgets import build_accessibility_theme, safe_update

        if radius_map:
            roots = _collect_page_roots(page)
            if roots:
                _remap_control_radii(roots, radius_map)
        try:
            theme = build_accessibility_theme()
            page.theme = theme
            page.dark_theme = theme
        except Exception:
            pass
        if update:
            safe_update(page)

    return resolved_radius, resolved_surface


ACTIVE_THEME = "sala"
ACTIVE_RADIUS_PRESET = "neo_ukiyo"
ACTIVE_SURFACE_STYLE = "docked"
ACTIVE_GLASS_EFFECT = False
ACTIVE_GLASS_GRAIN = "none"
ACTIVE_HIGH_CONTRAST = False
try:
    from services.settings_store import (
        get_custom_themes as _get_saved_custom_themes,
        get_high_contrast as _get_saved_high_contrast,
        get_theme as _get_saved_theme,
        get_ui_glass_effect as _get_saved_glass_effect,
        get_ui_glass_grain as _get_saved_glass_grain,
        get_ui_radius_preset as _get_saved_radius_preset,
        get_ui_surface_style as _get_saved_surface_style,
    )
    register_custom_themes(_get_saved_custom_themes())
    ACTIVE_HIGH_CONTRAST = bool(_get_saved_high_contrast())
    ACTIVE_THEME = apply_theme_tokens(resolve_effective_theme(_get_saved_theme()))
    ACTIVE_RADIUS_PRESET = apply_radius_tokens(_get_saved_radius_preset())
    ACTIVE_SURFACE_STYLE = apply_surface_tokens(_get_saved_surface_style())
    ACTIVE_GLASS_EFFECT = apply_glass_tokens(_get_saved_glass_effect())
    ACTIVE_GLASS_GRAIN = apply_glass_grain_tokens(_get_saved_glass_grain())
except Exception as _theme_exc:
    _LOG.warning("No se pudo aplicar la apariencia guardada; usando valores base: %s", _theme_exc)
    ACTIVE_THEME = "sala"
    ACTIVE_RADIUS_PRESET = "neo_ukiyo"
    ACTIVE_SURFACE_STYLE = "docked"
    ACTIVE_GLASS_EFFECT = False
    ACTIVE_GLASS_GRAIN = "none"
    ACTIVE_HIGH_CONTRAST = False
