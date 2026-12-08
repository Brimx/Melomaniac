"""ui/mobile/shell.py — Shell móvil con SafeArea, NavigationBar y botón Atrás.

Proporciona el contenedor raíz para Android y modo compacto (< 600 px):
- Envoltura ``ft.SafeArea`` para evitar muescas y barra de gestos.
- Cabecera superior compacta con logotipo, nombre de la vista activa e icono de
  Configuración (engranaje, 48×48 dp).
- ``MobileMiniPlayer`` acoplado encima de la barra de navegación.
- ``ft.NavigationBar`` inferior con los 5 destinos principales:
  Inicio / Buscar / Gestión / Biblioteca / Descargas.
- Manejador de botón Atrás (``handle_mobile_back``) con prioridad estricta:
  Now Playing → diálogos/sheets → detalle de playlist → Inicio → salir.
"""

from __future__ import annotations

from typing import Any, Callable

import flet as ft

from core.i18n import t
from ui.components.widgets import app_text, close_dialog, safe_update
from ui.mobile.mini_player import MobileMiniPlayer
from ui.shell.nav_rail import HOME_MODULE_IDX, SEARCH_MODULE_IDX, brand_logo_bytes
from ui.theme.fonts import FONT_HEADLINE_BOLD
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_LIST,
    BG_PANEL,
    BORDER_MUTED,
    FS_BODY,
    MOBILE_HEADER_H,
    MOBILE_TOUCH_TARGET,
    MOTION_ENTER_MS,
    SPACE_0,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_HOUSE_GLYPH = getattr(PIcons, "HOUSE", "\ue2c2")

# Orden de la barra inferior: (module_idx, i18n_key, glyph)
MOBILE_NAV_DESTS: tuple[tuple[int, str, str], ...] = (
    (HOME_MODULE_IDX, "nav.home", _HOUSE_GLYPH),
    (SEARCH_MODULE_IDX, "nav.search", PIcons.MAGNIFYING_GLASS),
    (0, "nav.manage", PIcons.ARROWS_LEFT_RIGHT),
    (1, "nav.library", PIcons.BOOKS),
    (2, "nav.downloads", PIcons.DOWNLOAD_SIMPLE),
)

CONFIG_MODULE_IDX = 3


def _module_title_for(idx: int) -> str:
    mapping = {
        HOME_MODULE_IDX: t("nav.home"),
        SEARCH_MODULE_IDX: t("nav.search"),
        0: t("nav.manage"),
        1: t("nav.library"),
        2: t("nav.downloads"),
        CONFIG_MODULE_IDX: t("nav.config"),
    }
    return mapping.get(idx, "Melomaniac")


def handle_mobile_back(ui: Any) -> str:
    """Ejecuta la prioridad del botón Atrás de Android y devuelve la acción tomada.

    Orden estricto:
    1. ``"now_playing"``: cierra la escena «Reproduciendo» si está abierta.
    2. ``"dialog"``: cierra el diálogo o ``BottomSheet`` activo más reciente.
    3. ``"detail"``: cierra el detalle de playlist/catálogo si está abierto.
    4. ``"home"``: vuelve a Inicio (``HOME_MODULE_IDX``) si estamos en otro módulo.
    5. ``"exit"``: ya estamos en Inicio sin overlays → permite salir de la app.
    """
    # 1. Escena «Reproduciendo»
    pb = getattr(ui, "player_bar", None)
    scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
    if scene is not None and bool(getattr(scene, "is_open", getattr(scene, "visible", True))):
        if hasattr(pb, "close_now_playing_scene"):
            pb.close_now_playing_scene()
            return "now_playing"

    # 2. Diálogos o BottomSheets abiertos
    active_sheet = getattr(ui, "_active_mobile_sheet", None)
    if active_sheet is not None and getattr(active_sheet, "open", False):
        try:
            active_sheet.open = False
            safe_update(active_sheet)
        except Exception:
            pass
        setattr(ui, "_active_mobile_sheet", None)
        return "dialog"

    pq = getattr(ui, "player_queue", None)
    if pq is not None and bool(getattr(pq, "is_open", False)):
        if hasattr(pq, "set_open"):
            pq.set_open(False)
            return "dialog"

    page = getattr(ui, "page", None)
    overlay = list(getattr(page, "overlay", []) or []) if page is not None else []
    for ctrl in reversed(overlay):
        if isinstance(ctrl, (ft.AlertDialog, ft.BottomSheet)) and bool(getattr(ctrl, "open", False)):
            if isinstance(ctrl, ft.AlertDialog):
                close_dialog(page, ctrl)
            else:
                ctrl.open = False
                safe_update(ctrl)
            return "dialog"

    # 3. Detalle de playlist en Biblioteca o detalle en Buscar
    lib_panel = getattr(ui, "_panel_biblioteca", None)
    if lib_panel is not None:
        detail_open = bool(
            getattr(lib_panel, "_detail_open", False)
            or getattr(lib_panel, "_current_detail", None) is not None
            or (
                getattr(lib_panel, "_detail_container", None) is not None
                and bool(getattr(lib_panel._detail_container, "visible", False))
            )
        )
        if detail_open:
            closer = (
                getattr(lib_panel, "close_detail", None)
                or getattr(lib_panel, "_close_detail", None)
                or getattr(lib_panel, "_on_back_to_grid", None)
            )
            if callable(closer):
                closer()
                return "detail"

    search_panel = getattr(ui, "_panel_buscar", None)
    if search_panel is not None:
        search_detail_open = bool(getattr(search_panel, "_detail_open", False))
        if search_detail_open:
            closer = getattr(search_panel, "close_detail", None) or getattr(search_panel, "_close_detail", None)
            if callable(closer):
                closer()
                return "detail"

    # 4. Volver a Inicio si estamos en otro módulo
    cur = getattr(ui, "_current_module", HOME_MODULE_IDX)
    if cur != HOME_MODULE_IDX:
        selector = getattr(ui, "_select_module", None)
        if callable(selector):
            selector(HOME_MODULE_IDX)
            return "home"

    # 5. Ya en Inicio sin overlays → permitir salida
    return "exit"


class MobileShell(ft.SafeArea):
    """Contenedor raíz móvil con cabecera compacta, mini-player y NavigationBar."""

    def __init__(
        self,
        ui: Any,
        module_stack: ft.Stack,
        player_bar: Any,
        *,
        on_select_module: Callable[[int], None],
    ) -> None:
        self._ui = ui
        self._page_ref = ui.page
        self._on_select_module = on_select_module
        self._prev_non_config_module: int = HOME_MODULE_IDX

        self._header_title = app_text(
            _module_title_for(getattr(ui, "_current_module", HOME_MODULE_IDX)),
            size=FS_BODY,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
            expand=True,
        )
        self._config_btn = app_icon_button(
            PIcons.GEAR,
            icon_color=TEXT_MUTED,
            size=22,
            tooltip=t("nav.config"),
            on_click=self._on_config_tap,
            width=MOBILE_TOUCH_TARGET,
            height=MOBILE_TOUCH_TARGET,
        )

        try:
            logo_ctrl: ft.Control = ft.Image(
                src=brand_logo_bytes(),
                width=24,
                height=24,
                fit=ft.BoxFit.CONTAIN,
            )
        except Exception:
            logo_ctrl = app_icon(PIcons.DISC, size=22, color=ACCENT)

        self.header = ft.Container(
            height=MOBILE_HEADER_H,
            bgcolor=BG_PANEL,
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
            padding=ft.Padding.only(left=SPACE_3, right=SPACE_2),
            content=ft.Row(
                controls=[
                    logo_ctrl,
                    self._header_title,
                    self._config_btn,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        self.mini_player = MobileMiniPlayer(ui.page, player_bar)

        self.nav_bar = ft.NavigationBar(
            selected_index=0,
            bgcolor=BG_PANEL,
            indicator_color=ACCENT_HALO,
            border=ft.Border.only(top=ft.BorderSide(1, BORDER_MUTED)),
            animation_duration=MOTION_ENTER_MS,
            label_behavior=ft.NavigationBarLabelBehavior.ALWAYS_SHOW,
            on_change=self._on_nav_change,
            destinations=[
                ft.NavigationBarDestination(
                    icon=app_icon(glyph, size=20, color=TEXT_MUTED),
                    selected_icon=app_icon(glyph, size=20, color=ACCENT),
                    label=t(label_key),
                )
                for _mod_idx, label_key, glyph in MOBILE_NAV_DESTS
            ],
        )

        body = ft.Container(
            bgcolor=BG_LIST,
            expand=True,
            content=ft.Column(
                controls=[
                    self.header,
                    module_stack,
                    self.mini_player,
                    self.nav_bar,
                ],
                spacing=SPACE_0,
                expand=True,
            ),
        )

        super().__init__(
            content=body,
            expand=True,
        )

    def _on_nav_change(self, e) -> None:
        try:
            idx = int(getattr(e.control, "selected_index", 0))
        except (TypeError, ValueError):
            idx = 0
        if 0 <= idx < len(MOBILE_NAV_DESTS):
            mod_idx = MOBILE_NAV_DESTS[idx][0]
            self._prev_non_config_module = mod_idx
            self._on_select_module(mod_idx)

    def _on_config_tap(self, _e=None) -> None:
        cur = getattr(self._ui, "_current_module", HOME_MODULE_IDX)
        if cur == CONFIG_MODULE_IDX:
            self._on_select_module(self._prev_non_config_module)
        else:
            self._prev_non_config_module = cur
            self._on_select_module(CONFIG_MODULE_IDX)

    def sync_module(self, module_idx: int) -> None:
        """Sincroniza el título de cabecera, icono de Config y destino activo."""
        self._header_title.value = _module_title_for(module_idx)
        is_cfg = module_idx == CONFIG_MODULE_IDX
        self._config_btn.content = app_icon(
            PIcons.GEAR,
            size=22,
            color=ACCENT if is_cfg else TEXT_MUTED,
        )
        for nav_pos, (mod_idx, _key, _glyph) in enumerate(MOBILE_NAV_DESTS):
            if mod_idx == module_idx:
                self._prev_non_config_module = mod_idx
                self.nav_bar.selected_index = nav_pos
                break
        safe_update(self.header)
        safe_update(self.nav_bar)

    def on_back(self) -> str:
        """Delegado de botón Atrás Android."""
        return handle_mobile_back(self._ui)
