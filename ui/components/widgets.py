"""
Widgets UI Reutilizables.
Descripción: Biblioteca de componentes UI reutilizables para la interfaz
            de Melomaniac. Proporciona botones, labels e iconos con
            estilos consistentes siguiendo el sistema de diseño OLED.

Componentes:
    - _section_label: Labels de sección con tipografía uppercase y tracking
    - _primary_btn: Botón primario con fondo de acento y elevación
    - _ghost_btn: Botón secundario con borde y fondo transparente
    - _status_icon: Iconos de estado para tracking de transferencias
    - debounce: Agrupador de eventos para buscadores que reconstruyen listas
    - limit_label: Texto de ayuda para listas de diálogo truncadas

Sistema de Diseño:
    Implementa un sistema de tokens de diseño consistente con:
    - Paleta de colores optimizada para OLED (negros profundos)
    - Tipografía IBM Plex Sans con pesos y tamaños específicos
    - Animaciones sutiles (120ms) para feedback táctil
    - Estados interactivos (default, hover, pressed, disabled)
    - Elevación y sombras para jerarquía visual

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

# Fachada: el código vive en los módulos de abajo; se importa desde aquí por compatibilidad.
from ui.components.base import (  # noqa: F401
    _DEBOUNCE_TASKS,
    _BG_TASKS,
    haptic,
    spawn_task,
    control_page,
    is_mounted,
    safe_update,
    mini_view,
    debounce,
    fmt_ms,
    limit_label,
)
from ui.components.buttons import (  # noqa: F401
    _primary_btn,
    _ghost_btn,
    set_button_text,
    TabUnderline,
    tab_underline,
    SegmentedToggle,
    app_segmented_control,
    app_segmented_toggle,
    segmented_row,
    AppSwitch,
    app_switch,
)
from ui.components.dialogs import (  # noqa: F401
    dialog_action,
    _sanitize_scrollable_tree,
    adapt_dialog_for_compact,
    app_dialog,
    show_dialog,
    close_dialog,
    confirm_delete_downloads,
    notify,
    status_banner,
    make_scroll_collapse_handler,
    wrap_swipe_down_dismiss,
    sheet_drag_handle,
    _ensure_url_launcher,
    open_external,
    open_in_preferred_browser,
)
from ui.components.fields import (  # noqa: F401
    _as_icon,
    _FOCUSED_INPUT,
    track_input_focus,
    focused_input,
    app_text_field,
    organize_dropdown,
    platform_select,
)
from ui.components.scaling import (  # noqa: F401
    FONT,
    FONT_BOLD,
    FONT_MEDIUM,
    FONT_SEMI,
    _is_mobile_scale_active,
    ui_scale_factor,
    scaled_height,
    scaled_font_size,
    effective_focus_ring_width,
    app_text,
    input_border,
    build_input_decoration_theme,
    build_accessibility_theme,
    _rescale_control_tree,
    sync_ui_scale_viewport,
    apply_accessibility_theme,
)
from ui.components.surfaces import (  # noqa: F401
    _TEXTURE_BYTES,
    seigaiha_decoration,
    _section_label,
    section_label,
    _status_icon,
    popover_shadow,
    paper_shadow,
    paper_border,
    apply_paper_relief,
    apply_surface_style,
    selection_border,
    EXPLICIT_GLYPH,
    EXPLICIT_LETTER,
    _resolve_explicit_badge_style,
    sync_explicit_badge,
    explicit_badge,
    title_line_with_explicit,
    status_chip,
    focus_ring_container,
    set_focus_ring_container,
    apply_region_focus,
    kicker,
    table_header,
    empty_state,
    hanko_seal,
    collapsible_drawer,
    fade_hairline,
)
