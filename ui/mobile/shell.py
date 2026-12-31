"""ui/mobile/shell.py — Shell móvil con SafeArea, NavigationBar y botón Atrás.

Proporciona el contenedor raíz para Android y modo compacto (< 600 px):
- Envoltura ``ft.SafeArea`` para evitar muescas y barra de gestos.
- Cabecera superior compacta con logotipo, nombre de la vista activa e icono de
  Configuración (engranaje, 48×48 dp).
- ``MobileMiniPlayer`` acoplado encima de la barra de navegación.
- ``ft.NavigationBar`` inferior con los 5 destinos principales:
  Inicio / Buscar / Gestión / Biblioteca / Flow.
- Manejador de botón Atrás (``handle_mobile_back``) con prioridad estricta:
  Now Playing → diálogos/sheets → detalle de playlist → Inicio → salir.
"""

from __future__ import annotations

from typing import Any, Callable

import flet as ft

from core.i18n import t
from ui.components.widgets import app_text, close_dialog, fade_hairline, safe_update, spawn_task
from ui.mobile.mini_player import MobileMiniPlayer
from ui.shell.nav_rail import (
    ACTIVITY_MODULE_IDX, FLOW_MODULE_IDX, HOME_MODULE_IDX, LISTENING_MODULE_IDX,
    MODULES, SEARCH_MODULE_IDX, STATISTICS_MODULE_IDX, SYNC_MODULE_IDX,
    _active_downloads_count, brand_logo_bytes,
)
from ui.components.context_menu import ContextMenuAction, build_context_menu_button
from ui.theme.fonts import FONT_HEADLINE_BOLD
from ui.theme.icons import FONT_PHOSPHOR, FONT_PHOSPHOR_FILL, PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    ACCENT_HALO,
    BG_PANEL,
    BORDER_CONTROL,
    FS_BODY,
    FS_META,
    MOBILE_HEADER_H,
    MOBILE_MINI_PLAYER_H,
    MOBILE_NAV_BAR_H,
    MOBILE_TOUCH_TARGET,
    MOTION_ENTER_MS,
    MOTION_HOVER_MS,
    MOTION_PANEL_MS,
    RADIUS_PILL,
    RADIUS_SHARP,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

MOBILE_NAV_DESTS = tuple(
    (idx, *MODULES[idx]) for idx in (HOME_MODULE_IDX, SEARCH_MODULE_IDX, 0, 1, FLOW_MODULE_IDX)
)
CONFIG_MODULE_IDX = 3
_SECONDARY_GROUPS = (
    ("nav.group.music", (LISTENING_MODULE_IDX, STATISTICS_MODULE_IDX)),
    ("nav.group.operations", (2, SYNC_MODULE_IDX, ACTIVITY_MODULE_IDX)),
    ("nav.group.application", (CONFIG_MODULE_IDX,)),
)
_SECONDARY = tuple(idx for _, destinations in _SECONDARY_GROUPS for idx in destinations)


def _module_title_for(idx: int) -> str:
    return t(MODULES[idx][0]) if idx in MODULES else "Melomaniac"


def _is_landscape_viewport(page: Any) -> bool:
    """Detecta viewport horizontal compacto (p. ej. teléfono girado)."""
    w = float(
        getattr(page, "width", 0)
        or getattr(getattr(page, "window", None), "width", 0)
        or 0
    )
    h = float(
        getattr(page, "height", 0)
        or getattr(getattr(page, "window", None), "height", 0)
        or 0
    )
    return 0 < h < 520 and w > h


def bind_android_back(view: ft.View, on_back: Callable[[], str]) -> None:
    """Ask the mobile shell to handle Back before Android exits the root view."""
    async def confirm(_event) -> None:
        allow_exit = False
        try:
            allow_exit = on_back() == "exit"
        finally:
            await view.confirm_pop(allow_exit)

    view.can_pop = False
    view.on_confirm_pop = confirm


def handle_mobile_back(ui: Any) -> str:
    """Ejecuta la prioridad del botón Atrás de Android y devuelve la acción tomada.

    Orden estricto:
    1. ``"now_playing"``: cierra la escena «Reproduciendo» si está abierta.
    2. ``"dialog"``: cierra el diálogo o ``BottomSheet`` activo más reciente.
    3. ``"detail"``: cierra el detalle de playlist/catálogo si está abierto.
    4. ``"home"``: vuelve a Inicio (``HOME_MODULE_IDX``) si estamos en otro módulo.
    5. ``"exit"``: ya estamos en Inicio sin overlays → permite salir de la app.
    """
    # 0. Overlay full-screen de AuthWebView (login móvil)
    page = getattr(ui, "page", None)
    overlay_list = list(getattr(page, "overlay", []) or []) if page is not None else []
    for ctrl in reversed(overlay_list):
        if getattr(ctrl, "data", None) == "__auth_webview_overlay__":
            closer = getattr(ctrl, "_webview_close", None)
            if callable(closer):
                try:
                    closer(None)
                except Exception:
                    pass
            return "dialog"

    from ui.components.context_menu import dismiss_context_menu

    if dismiss_context_menu(page):
        return "dialog"

    dismiss_onboarding = getattr(ui, "_dismiss_onboarding", None)
    if callable(dismiss_onboarding):
        dismiss_onboarding()
        return "dialog"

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
    active_meta = getattr(page, "_metadata_editor_active", None) if page is not None else None
    if active_meta is not None and active_meta not in overlay:
        overlay.append(active_meta)
    for ctrl in reversed(overlay):
        if isinstance(ctrl, (ft.AlertDialog, ft.BottomSheet)) and bool(getattr(ctrl, "open", False)):
            if isinstance(ctrl, ft.AlertDialog):
                req_close = getattr(ctrl, "_on_request_close", None)
                if callable(req_close):
                    req_close()
                else:
                    close_dialog(page, ctrl)
            else:
                ctrl.open = False
                safe_update(ctrl)
            return "dialog"

    entity = getattr(ui, "_entity_view", None)
    if entity is not None and bool(getattr(entity, "visible", False)):
        entity._on_detail_back()
        return "detail"

    shell = getattr(ui, "_mobile_shell", None)
    if shell is not None and shell.back_to_origin():
        return "module"

    search = getattr(ui, "_panel_buscar", None)
    if getattr(ui, "_current_module", None) == SEARCH_MODULE_IDX and search is not None:
        if bool(getattr(getattr(search, "_detail_box", None), "visible", False)):
            (getattr(search, "_on_detail_back", None) or search._close_detail)()
            return "detail"

    # 3. Detalle de playlist en Biblioteca o detalle en Buscar
    lib_panel = getattr(ui, "_panel_biblioteca", None)
    if lib_panel is not None:
        detail_open = bool(
            getattr(lib_panel, "_detail", None) is not None
            or getattr(lib_panel, "_detail_open", False)
            or getattr(lib_panel, "_current_detail", None) is not None
            or (
                getattr(lib_panel, "_detail_container", None) is not None
                and bool(getattr(lib_panel._detail_container, "visible", False))
            )
        )
        if detail_open:
            closer = (
                getattr(lib_panel, "_on_back_from_detail", None)
                or getattr(lib_panel, "close_detail", None)
                or getattr(lib_panel, "_close_detail", None)
                or getattr(lib_panel, "_on_back_to_grid", None)
            )
            if callable(closer):
                closer()
                return "detail"

    search_panel = getattr(ui, "_panel_buscar", None)
    if search_panel is not None:
        detail_box = getattr(search_panel, "_detail_box", None)
        search_detail_open = bool(
            (detail_box is not None and bool(getattr(detail_box, "visible", False)))
            or getattr(search_panel, "_detail_open", False)
        )
        if search_detail_open:
            closer = getattr(search_panel, "_on_detail_back", None) or getattr(search_panel, "_close_detail", None) or getattr(search_panel, "close_detail", None)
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


SCROLL_COMPACT_DOWN_PX = 48.0
SCROLL_EXPAND_UP_PX = 24.0
SCROLL_TOP_PX = 16.0


def notify_mobile_scroll(page: Any, event: Any) -> None:
    """Reenvía un evento de scroll al MobileShell si está montado en ``page``."""
    cb = getattr(page, "_on_mobile_scroll", None) if page is not None else None
    if callable(cb):
        cb(event)


class MobileNavBar(ft.Container):
    """Barra inferior plana Neo-Ukiyo solo-iconos (sin labels ni píldora Material)."""

    def __init__(
        self,
        destinations: tuple[tuple[int, str, str], ...],
        *,
        on_select: Callable[[int], None],
        on_reselect: Callable[[int], None] | None = None,
    ) -> None:
        self._dests = destinations
        self._on_select = on_select
        self._on_reselect = on_reselect
        self._selected_index: int = 0
        self._compact_height: bool = False
        self.destinations: list[ft.Control] = []
        self._bars: list[ft.Container] = []
        self._icons: list[ft.Control] = []

        for idx, (_mod_idx, label_key, glyph) in enumerate(destinations):
            active = idx == 0

            bar = ft.Container(
                width=24,
                height=3,
                bgcolor=ACCENT if active else None,
                border_radius=RADIUS_PILL,
                animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            )
            ico = app_icon(glyph, size=22, color=ACCENT if active else TEXT_MUTED, fill=active)
            item = ft.Container(
                expand=True,
                ink=True,
                tooltip=t(label_key),
                on_click=lambda _e, i=idx: self._tap(i),
                content=ft.Stack(
                    controls=[
                        ft.Container(
                            left=0,
                            right=0,
                            top=2,
                            alignment=ft.Alignment.TOP_CENTER,
                            content=bar,
                        ),
                        ft.Container(
                            left=0,
                            right=0,
                            top=0,
                            bottom=0,
                            alignment=ft.Alignment.CENTER,
                            content=ico,
                        ),
                    ],
                ),
            )
            self._bars.append(bar)
            self._icons.append(ico)
            self.destinations.append(item)

        self._nav_hairline = fade_hairline(center_color=BORDER_CONTROL, halo_color=ACCENT_HALO)
        super().__init__(
            height=MOBILE_NAV_BAR_H,
            bgcolor=BG_PANEL,
            content=ft.Column(
                controls=[
                    self._nav_hairline,
                    ft.Row(
                        controls=self.destinations,
                        spacing=SPACE_0,
                        vertical_alignment=ft.CrossAxisAlignment.STRETCH,
                        expand=True,
                    ),
                ],
                spacing=SPACE_0,
                expand=True,
            ),
        )

        self.refresh_surface_style(update=False)

    def set_compact_height(self, compact: bool, *, update: bool = True) -> bool:
        """Compacta la barra inferior a 44 px en horizontal manteniendo iconos centrados."""
        want = bool(compact)
        target_h = 44 if want else MOBILE_NAV_BAR_H
        changed = self._compact_height != want or self.height != target_h
        self._compact_height = want
        self.height = target_h
        if update and changed:
            safe_update(self)
        return changed

    def refresh_surface_style(self, *, update: bool = True) -> None:
        from ui.components.surfaces import apply_surface_style
        from ui.theme import tokens as _tok

        self._nav_hairline.visible = (
            _tok.ACTIVE_SURFACE_STYLE == "docked" and not _tok.ACTIVE_GLASS_EFFECT
        )
        apply_surface_style(self, kind="mobile_nav", is_mobile=True)
        if update:
            safe_update(self)

    @property
    def selected_index(self) -> int:
        return self._selected_index

    @selected_index.setter
    def selected_index(self, idx: int) -> None:
        new_idx = int(idx)
        if new_idx == self._selected_index:
            return
        self._selected_index = new_idx
        for i, (_mod_idx, _key, _glyph) in enumerate(self._dests):
            active = i == self._selected_index
            self._bars[i].bgcolor = ACCENT if active else None
            ico = self._icons[i]
            ico.color = ACCENT if active else TEXT_MUTED
            ico.font_family = FONT_PHOSPHOR_FILL if active else FONT_PHOSPHOR

    def _tap(self, idx: int) -> None:
        changed = int(idx) != self._selected_index
        self.selected_index = idx
        if not changed:
            if self._on_reselect is not None:
                self._on_reselect(idx)
            else:
                self._on_select(idx)
            return
        self._on_select(idx)


class MobileShell(ft.SafeArea):
    """Contenedor raíz móvil con cabecera compacta, mini-player y NavigationBar."""

    def __init__(
        self,
        ui: Any,
        module_stack: ft.Stack,
        player_bar: Any,
        *,
        on_select_module: Callable[[int], None],
        on_open_profile: Callable[[], None] | None = None,
    ) -> None:
        self._ui = ui
        self._page_ref = ui.page
        self._on_select_module = on_select_module
        self._on_open_profile = on_open_profile
        self._prev_non_config_module: int = HOME_MODULE_IDX
        self._is_landscape: bool = False

        self._route = [getattr(ui, "_current_module", HOME_MODULE_IDX)]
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
        self._avatar_slot = ft.Container(
            width=28,
            height=28,
            bgcolor=ACCENT_HALO,
            border=ft.Border.all(1.0, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            alignment=ft.Alignment.CENTER,
            ink=True,
            tooltip=t("nav.local_profile"),
            on_click=self._on_profile_tap,
        )
        self.refresh_profile_avatar()

        self._logo_img: ft.Image | None = None
        try:
            self._logo_img = ft.Image(
                src=brand_logo_bytes(),
                width=24,
                height=24,
                fit=ft.BoxFit.CONTAIN,
            )
            logo_ctrl: ft.Control = self._logo_img
        except Exception:
            logo_ctrl = app_icon(PIcons.DISC, size=22, color=ACCENT)
        logo_ctrl = ft.Container(
            content=logo_ctrl, on_click=self._on_brand_tap,
            width=MOBILE_TOUCH_TARGET, height=MOBILE_TOUCH_TARGET,
            alignment=ft.Alignment.CENTER,
        )

        self._logo = logo_ctrl
        self._back_btn = app_icon_button(
            PIcons.ARROW_LEFT, icon_color=TEXT_PRIMARY, size=22,
            width=MOBILE_TOUCH_TARGET, height=MOBILE_TOUCH_TARGET,
            tooltip=t("nav.back"), on_click=lambda _: self.back_to_origin(),
        )
        self._back_btn.visible = False
        self._download_btn = app_icon_button(
            PIcons.DOWNLOAD_SIMPLE, icon_color=ACCENT, size=22,
            width=MOBILE_TOUCH_TARGET, height=MOBILE_TOUCH_TARGET,
            tooltip=t("nav.downloads"), on_click=lambda _: self._on_select_module(2),
        )
        self._download_btn.visible = False
        self._more_btn = build_context_menu_button(
            self._secondary_actions, get_page=lambda: self._page_ref,
            width=MOBILE_TOUCH_TARGET, height=MOBILE_TOUCH_TARGET, icon_size=22,
            tooltip=t("nav.sections"),
        )
        self._header_hairline = fade_hairline(center_color=BORDER_CONTROL, halo_color=ACCENT_HALO)
        self.header = ft.Container(
            height=MOBILE_HEADER_H,
            bgcolor=BG_PANEL,
            content=ft.Column(
                controls=[
                    ft.Container(
                        expand=True,
                        padding=ft.Padding.only(left=SPACE_3, right=SPACE_2),
                        content=ft.Row(
                            controls=[
                                logo_ctrl,
                                self._back_btn,
                                self._header_title,
                                self._download_btn,
                                self._avatar_slot,
                                self._more_btn,
                                self._config_btn,
                            ],
                            spacing=SPACE_0,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        ),
                    ),
                    self._header_hairline,
                ],
                spacing=SPACE_0,
                expand=True,
            ),
        )

        self.mini_player = MobileMiniPlayer(ui.page, player_bar)

        self.nav_bar = MobileNavBar(
            MOBILE_NAV_DESTS,
            on_select=self._on_nav_idx,
            on_reselect=self._on_nav_reselect,
        )
        self._dock_compacted: bool = False
        self._scroll_last_px: float = 0.0
        self._scroll_accum: float = 0.0
        self._dock_slot: ft.Container | None = None
        self._dock_anim_mode: bool = False
        self._dock_pad: tuple[float, float, float] = (0.0, 0.0, 0.0)
        self._nav_layer: ft.Container | None = None
        self._compact_pill_layer: ft.Container | None = None
        self._mini_layer: ft.Container | None = None
        self._compact_nav_icon = app_icon(PIcons.HOUSE, size=22, color=ACCENT, fill=True)
        self._compact_nav_btn = ft.Container(
            width=MOBILE_TOUCH_TARGET,
            height=MOBILE_TOUCH_TARGET,
            alignment=ft.Alignment.CENTER,
            ink=True,
            tooltip=t("nav.home"),
            on_click=self._on_expand_dock_tap,
            content=self._compact_nav_icon,
        )
        if self._page_ref is not None:
            try:
                setattr(self._page_ref, "_on_mobile_scroll", self.on_content_scroll)
            except Exception:
                pass
        self._module_stack = module_stack
        # ``module_stack`` trae la textura de fondo y, encima, las vistas: solo
        # estas bajan bajo la cabecera; la textura sigue detrás del cristal.
        host = next((c for c in module_stack.controls if c.data == "module_host"), None)
        self._views = host.content if host is not None else module_stack
        self._views._on_active_panel = self._sync_header_space
        # Lo que acompaña al mini reproductor (línea o margen) y se oculta con él.
        self._mini_companion: ft.Container | None = None
        self.mini_player.on_visibility = self._sync_mini_companion
        self._publish_dock_height()
        self._body = ft.Container(
            bgcolor=None,
            expand=True,
            content=self._compose_body_layout(),
        )

        super().__init__(
            content=self._body,
            expand=True,
        )

        self.sync_module(self._route[0])
        self.on_page_resize(update=False)

    def on_page_resize(self, *, update: bool = True) -> None:
        """Compacta cabecera y nav_bar en horizontal sin desmontar _module_stack."""
        want_landscape = _is_landscape_viewport(self._page_ref)
        if update and want_landscape == self._is_landscape:
            return
        self._is_landscape = want_landscape
        target_header_h = 42 if want_landscape else MOBILE_HEADER_H
        changed = self.header.height != target_header_h
        self.header.height = target_header_h
        if self.nav_bar.set_compact_height(want_landscape, update=False):
            changed = True
        if want_landscape and self._dock_compacted:
            self.set_dock_compacted(False, update=update)
        self._publish_dock_height()
        if update and changed:
            safe_update(self.header)
            safe_update(self.nav_bar)

    def _can_compact_dock(self) -> bool:
        """El compactado al hacer scroll solo aplica en floating/glass, vertical y sin movimiento reducido."""
        from services import settings_store
        from ui.theme import tokens as _tok

        if self._is_landscape:
            return False
        if not (_tok.ACTIVE_SURFACE_STYLE == "floating" or _tok.ACTIVE_GLASS_EFFECT):
            return False
        try:
            if settings_store.get_reduce_motion():
                return False
            if not settings_store.get_mobile_compact_nav_on_scroll():
                return False
        except Exception:
            pass
        return True

    def on_content_scroll(self, event_or_pixels: Any) -> bool:
        """Compacta el dock al bajar (>48 px) y lo expande al subir (>24 px) o llegar arriba."""
        if not self._can_compact_dock():
            if self._dock_compacted:
                return self.set_dock_compacted(False)
            return False
        raw = event_or_pixels if isinstance(event_or_pixels, (int, float)) else getattr(event_or_pixels, "pixels", 0.0)
        try:
            pixels = max(0.0, float(raw or 0.0))
        except (TypeError, ValueError):
            return False
        if pixels <= SCROLL_TOP_PX:
            self._scroll_last_px = pixels
            self._scroll_accum = 0.0
            return self.set_dock_compacted(False)
        delta = pixels - self._scroll_last_px
        self._scroll_last_px = pixels
        if delta > 0.0:
            self._scroll_accum = delta if self._scroll_accum < 0.0 else self._scroll_accum + delta
            if self._scroll_accum >= SCROLL_COMPACT_DOWN_PX:
                self._scroll_accum = 0.0
                return self.set_dock_compacted(True)
        elif delta < 0.0:
            self._scroll_accum = delta if self._scroll_accum > 0.0 else self._scroll_accum + delta
            if self._scroll_accum <= -SCROLL_EXPAND_UP_PX:
                self._scroll_accum = 0.0
                return self.set_dock_compacted(False)
        return False

    def set_dock_compacted(self, compacted: bool, *, update: bool = True) -> bool:
        """Alterna el dock inferior entre barra completa y cápsula compacta + mini-player."""
        want = bool(compacted) and self._can_compact_dock()
        if want == self._dock_compacted:
            return False
        self._dock_compacted = want
        self._publish_dock_height()
        slot = self._dock_slot
        if slot is not None:
            if self._dock_anim_mode:
                self._apply_dock_layer_geometry()
            else:
                slot.content = self._build_dock_inner()
            if update:
                safe_update(slot)
        return True

    def _on_expand_dock_tap(self, _e=None) -> None:
        from ui.components.widgets import haptic

        haptic(self._page_ref, "selection")
        self._scroll_accum = 0.0
        self.set_dock_compacted(False)

    def _compose_body_layout(self) -> ft.Control:
        """Con ``floating`` o cristal activo superpone mini reproductor y nav sobre el scroll."""
        from ui.components.surfaces import apply_surface_style
        from ui.theme import tokens as _tok

        apply_surface_style(self.header, kind="mobile_header", is_mobile=True)
        if getattr(self, "_header_hairline", None) is not None:
            self._header_hairline.visible = not _tok.ACTIVE_GLASS_EFFECT
        self._sync_header_space()

        if _tok.ACTIVE_SURFACE_STYLE == "floating" or _tok.ACTIVE_GLASS_EFFECT:
            bottom_overlay = ft.Container(left=0, right=0, bottom=0, content=self._compose_dock())
            if _tok.ACTIVE_GLASS_EFFECT:
                # La cabecera también se superpone: el contenido pasa por debajo.
                layers = [
                    self._module_stack,
                    ft.Container(left=0, right=0, top=0, content=self.header),
                ]
            else:
                layers = [
                    ft.Column([self.header, self._module_stack], spacing=SPACE_0, expand=True)
                ]
            return ft.Stack([*layers, bottom_overlay], expand=True, fit=ft.StackFit.EXPAND)
        return ft.Column(
            controls=[
                self.header,
                self._module_stack,
                self.mini_player,
                self.nav_bar,
            ],
            spacing=SPACE_0,
            expand=True,
        )

    def _sync_header_space(self, panel: ft.Control | None = None) -> None:
        """Baja las vistas con cabecera fija propia; las demás pasan bajo el cristal.

        El margen va en cada vista y lo publica quien cambia de sección: ponerlo en
        el contenedor común obligaba a comparar toda la app una segunda vez.
        """
        from ui.components.surfaces import header_clearance

        top = header_clearance(self._page_ref)
        panels = self._views.controls if panel is None else [panel]
        for view in panels:
            margin = ft.Margin.only(top=0 if getattr(view, "scrolls_under_header", False) else top)
            if view.margin != margin:
                view.margin = margin

    def _style_compact_pill(self, pill_h: int) -> tuple[float, float, float]:
        from ui.components.surfaces import apply_surface_style, outer_margin
        from ui.theme import tokens as _tok

        self._compact_nav_btn.width = pill_h
        self._compact_nav_btn.height = pill_h
        apply_surface_style(self._compact_nav_btn, kind="mobile_nav", is_mobile=True)
        pad = outer_margin(self._compact_nav_btn)
        if _tok.ACTIVE_RADIUS_PRESET == "round" and (
            _tok.ACTIVE_SURFACE_STYLE == "floating" or _tok.ACTIVE_GLASS_EFFECT
        ):
            self._compact_nav_btn.border_radius = RADIUS_PILL
        if pad is None:
            return (0.0, 0.0, 0.0)
        return (float(pad.left or 0.0), float(pad.right or 0.0), float(pad.bottom or 0.0))

    def _apply_dock_layer_geometry(self) -> None:
        """Posiciona las 3 capas del dock para animación Tier A en GPU (1 patch)."""
        if self._dock_slot is None or self._nav_layer is None or self._compact_pill_layer is None or self._mini_layer is None:
            return
        visible = bool(self.mini_player.visible)
        compact = bool(self._dock_compacted and self._can_compact_dock())
        pill_h = MOBILE_MINI_PLAYER_H if visible else MOBILE_NAV_BAR_H
        pad_l, pad_r, pad_b = self._style_compact_pill(pill_h)
        self._dock_pad = (pad_l, pad_r, pad_b)

        if compact:
            self._nav_layer.left = pad_l
            self._nav_layer.right = pad_r
            self._nav_layer.bottom = max(0.0, pad_b - 16.0)
            self._nav_layer.opacity = 0.0
            self._nav_layer.ignore_interactions = True

            self._compact_pill_layer.left = pad_l
            self._compact_pill_layer.bottom = pad_b
            self._compact_pill_layer.opacity = 1.0
            self._compact_pill_layer.scale = 1.0
            self._compact_pill_layer.ignore_interactions = False

            self._mini_layer.left = pad_l + pill_h + SPACE_2
            self._mini_layer.right = pad_r
            self._mini_layer.bottom = pad_b
            self._mini_layer.visible = visible
            self._dock_slot.height = pad_b + pill_h + 2
        else:
            self._nav_layer.left = pad_l
            self._nav_layer.right = pad_r
            self._nav_layer.bottom = pad_b
            self._nav_layer.opacity = 1.0
            self._nav_layer.ignore_interactions = False

            self._compact_pill_layer.left = pad_l
            self._compact_pill_layer.bottom = pad_b
            self._compact_pill_layer.opacity = 0.0
            self._compact_pill_layer.scale = 0.82
            self._compact_pill_layer.ignore_interactions = True

            self._mini_layer.left = pad_l
            self._mini_layer.right = pad_r
            self._mini_layer.bottom = pad_b + MOBILE_NAV_BAR_H + SPACE_2
            self._mini_layer.visible = visible
            self._dock_slot.height = (
                pad_b + MOBILE_NAV_BAR_H + (SPACE_2 + MOBILE_MINI_PLAYER_H if visible else 0) + 2
            )

    def _compose_dock(self) -> ft.Control:
        """Contenedor animado Tier A para el dock inferior superpuesto."""
        from services import settings_store
        from ui.components.surfaces import apply_surface_style, outer_margin
        from ui.theme import tokens as _tok

        if not hasattr(self, "_compact_nav_btn"):
            visible = bool(self.mini_player.visible)
            if not settings_store.get_mobile_dock_joined():
                self._mini_companion = ft.Container(
                    content=self.mini_player, padding=outer_margin(self.mini_player), visible=visible,
                )
                nav = ft.Container(content=self.nav_bar, padding=outer_margin(self.nav_bar))
                return ft.Column([self._mini_companion, nav], spacing=SPACE_0, tight=True)
            self._mini_companion = ft.Container(
                height=1,
                visible=visible,
                bgcolor=_tok.GLASS_BORDER if _tok.ACTIVE_GLASS_EFFECT else _tok.BORDER_MUTED,
            )
            dock = apply_surface_style(
                ft.Container(content=ft.Column(
                    [self.mini_player, self._mini_companion, self.nav_bar], spacing=SPACE_0, tight=True,
                )),
                kind="mobile_dock",
                is_mobile=True,
            )
            return ft.Container(content=dock, padding=outer_margin(dock))

        self._dock_slot = ft.Container(
            animate=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        if not settings_store.get_mobile_dock_joined():
            self._dock_anim_mode = True
            if hasattr(self.mini_player, "refresh_surface_style"):
                self.mini_player.refresh_surface_style(update=False)
            self.mini_player.margin = None
            if hasattr(self.nav_bar, "refresh_surface_style"):
                self.nav_bar.refresh_surface_style(update=False)
            self.nav_bar.margin = None
            pos_anim = ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT)
            fade_anim = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT)
            self._nav_layer = ft.Container(
                content=self.nav_bar,
                animate_position=pos_anim,
                animate_opacity=fade_anim,
            )
            self._compact_pill_layer = ft.Container(
                content=self._compact_nav_btn,
                animate_position=pos_anim,
                animate_opacity=fade_anim,
                animate_scale=fade_anim,
            )
            self._mini_layer = ft.Container(
                content=self.mini_player,
                animate_position=pos_anim,
                animate_opacity=fade_anim,
            )
            self._mini_companion = self._mini_layer
            self._dock_slot.content = ft.Stack(
                controls=[self._nav_layer, self._compact_pill_layer, self._mini_layer],
                clip_behavior=ft.ClipBehavior.NONE,
                expand=True,
            )
            self._apply_dock_layer_geometry()
            return self._dock_slot

        self._dock_anim_mode = False
        self._nav_layer = None
        self._compact_pill_layer = None
        self._mini_layer = None
        self._dock_slot.content = self._build_dock_inner()
        return self._dock_slot

    def _build_dock_inner(self) -> ft.Control:
        """Dock unido (cuando ``mobile_dock_joined`` está activo)."""
        from ui.components.surfaces import apply_surface_style, outer_margin
        from ui.theme import tokens as _tok

        visible = bool(self.mini_player.visible)
        if self._dock_compacted and self._can_compact_dock():
            pill_h = MOBILE_MINI_PLAYER_H if visible else MOBILE_NAV_BAR_H
            pad_l, pad_r, pad_b = self._style_compact_pill(pill_h)
            self.mini_player.refresh_surface_style(update=False)
            self.mini_player.margin = None
            self._mini_companion = ft.Container(
                content=self.mini_player,
                expand=True,
                visible=visible,
            )
            row = ft.Row(
                controls=[self._compact_nav_btn, self._mini_companion],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            return ft.Container(content=row, padding=ft.Padding(pad_l, 0, pad_r, pad_b))

        self.mini_player.refresh_surface_style(update=False)
        self.nav_bar.refresh_surface_style(update=False)
        self.mini_player.margin = None
        self.nav_bar.margin = None
        self._mini_companion = ft.Container(
            height=1,
            visible=visible,
            bgcolor=_tok.GLASS_BORDER if _tok.ACTIVE_GLASS_EFFECT else _tok.BORDER_MUTED,
        )
        dock = apply_surface_style(
            ft.Container(content=ft.Column(
                [self.mini_player, self._mini_companion, self.nav_bar], spacing=SPACE_0, tight=True,
            )),
            kind="mobile_dock",
            is_mobile=True,
        )
        return ft.Container(content=dock, padding=outer_margin(dock))

    def _publish_dock_height(self) -> None:
        """Alto que el dock superpuesto ocupa ahora mismo, para los pies fijos."""
        from services import settings_store
        from ui.components.surfaces import set_mobile_dock_height
        from ui.theme import tokens as _tok

        visible = bool(self.mini_player.visible)
        nav_h = self.nav_bar.height or MOBILE_NAV_BAR_H
        gap = SPACE_2 if _tok.ACTIVE_SURFACE_STYLE == "floating" else 0
        if self._dock_compacted and self._can_compact_dock():
            height = (MOBILE_MINI_PLAYER_H if visible else MOBILE_NAV_BAR_H) + gap
        elif settings_store.get_mobile_dock_joined():
            height = nav_h + (MOBILE_MINI_PLAYER_H + 1 if visible else 0) + gap
        else:
            height = nav_h + gap + (MOBILE_MINI_PLAYER_H + gap if visible else 0)
        set_mobile_dock_height(height)

    def _sync_mini_companion(self, visible: bool) -> None:
        self._publish_dock_height()
        if self._dock_anim_mode and self._dock_slot is not None:
            self._apply_dock_layer_geometry()
            safe_update(self._dock_slot)
            return
        if self._dock_compacted and self._dock_slot is not None:
            self._dock_slot.content = self._build_dock_inner()
            safe_update(self._dock_slot)
            return
        companion = self._mini_companion
        if companion is not None and companion.visible != visible:
            companion.visible = visible
            safe_update(companion)

    def refresh_surface_chrome(self, *, update: bool = True) -> None:
        self._dock_compacted = False
        self._scroll_last_px = 0.0
        self._scroll_accum = 0.0
        self.mini_player.refresh_surface_style(update=False)
        self.nav_bar.refresh_surface_style(update=False)
        self._mini_companion = None
        self._body.content = self._compose_body_layout()
        self._publish_dock_height()
        if update:
            safe_update(self._body)

    def _secondary_actions(self):
        return [
            ContextMenuAction(
                _module_title_for(idx), icon=MODULES[idx][1],
                on_click=lambda target=idx: self._on_select_module(target),
                heading_before=t(heading) if position == 0 else None,
            )
            for heading, destinations in _SECONDARY_GROUPS
            for position, idx in enumerate(destinations)
        ]

    def sync_downloads(self, count: int, *, update=True):
        show = count > 0 and self._route[-1] != 2
        if self._download_btn.visible != show:
            self._download_btn.visible = show
            if show:
                self._avatar_slot.visible = False
            else:
                self.refresh_profile_avatar()
            if update:
                safe_update(self.header)

    def back_to_origin(self):
        if len(self._route) < 2:
            return False
        self._on_select_module(self._route[-2])
        return True

    def refresh_profile_avatar(self) -> None:
        """Actualiza el avatar local junto al engranaje de Config."""
        try:
            from services import settings_store as _ss

            avatar = _ss.get_profile_avatar()
            nick = _ss.get_profile_nick()
        except Exception:
            avatar, nick = "", ""
        key = (avatar, nick)
        if getattr(self, "_last_avatar_key", None) == key:
            self._avatar_slot.visible = bool(avatar or nick)
            return
        self._last_avatar_key = key
        if avatar:
            self._avatar_slot.content = ft.Image(
                src=avatar, width=28, height=28, cache_width=84, fit=ft.BoxFit.COVER,
            )
            self._avatar_slot.visible = True
        elif nick:
            self._avatar_slot.content = app_text(nick[:1].upper(), size=FS_META, color=ACCENT, font_family=FONT_HEADLINE_BOLD)
            self._avatar_slot.visible = True
        else:
            self._avatar_slot.visible = False

    def retheme(self) -> None:
        """Actualiza el logo de cabecera (tinta oscura en Washi, clara en temas oscuros)."""
        if self._logo_img is not None:
            try:
                self._logo_img.src = brand_logo_bytes()
            except Exception:
                pass

    def _on_nav_idx(self, idx: int) -> None:
        if 0 <= idx < len(MOBILE_NAV_DESTS):
            from ui.components.widgets import haptic

            haptic(self._page_ref, "selection")
            mod_idx = MOBILE_NAV_DESTS[idx][0]
            self._prev_non_config_module = mod_idx
            self._on_select_module(mod_idx)

    def _on_nav_reselect(self, idx: int) -> None:
        """Re-tocar la pestaña activa cierra detalle abierto o sube la vista al inicio."""
        from ui.components.widgets import haptic

        haptic(self._page_ref, "selection")
        self._scroll_last_px = 0.0
        self._scroll_accum = 0.0
        self.set_dock_compacted(False)
        if not (0 <= idx < len(MOBILE_NAV_DESTS)):
            return
        mod_idx = MOBILE_NAV_DESTS[idx][0]
        entity = getattr(self._ui, "_entity_view", None)
        if entity is not None and bool(getattr(entity, "visible", False)):
            closer = getattr(entity, "_on_detail_back", None)
            if callable(closer):
                closer()
                return
        if mod_idx == 1:
            lib = getattr(self._ui, "_panel_biblioteca", None)
            if lib is not None and getattr(lib, "_detail", None) is not None:
                closer = (
                    getattr(lib, "_on_back_from_detail", None)
                    or getattr(lib, "close_detail", None)
                    or getattr(lib, "_close_detail", None)
                )
                if callable(closer):
                    closer()
                    return
        elif mod_idx == SEARCH_MODULE_IDX:
            search = getattr(self._ui, "_panel_buscar", None)
            detail_box = getattr(search, "_detail_box", None) if search is not None else None
            if detail_box is not None and bool(getattr(detail_box, "visible", False)):
                closer = getattr(search, "_on_detail_back", None) or getattr(search, "_close_detail", None)
                if callable(closer):
                    closer()
                    return
        self._scroll_active_module_top(mod_idx)

    def _scroll_active_module_top(self, mod_idx: int) -> None:
        target = None
        if mod_idx == HOME_MODULE_IDX:
            target = getattr(getattr(self._ui, "_panel_inicio", None), "_body", None)
        elif mod_idx == 1:
            lib = getattr(self._ui, "_panel_biblioteca", None)
            if lib is not None:
                cat = getattr(lib, "_catalog_pane", None)
                target = (
                    getattr(lib, "_catalog_list", None)
                    if cat is not None and bool(getattr(cat, "visible", False))
                    else getattr(lib, "_grid", None)
                )
        elif mod_idx == SEARCH_MODULE_IDX:
            target = getattr(getattr(self._ui, "_panel_buscar", None), "_results_lv", None)
        elif mod_idx == FLOW_MODULE_IDX:
            target = getattr(getattr(self._ui, "_panel_flow", None), "content", None)
        if target is None or not hasattr(target, "scroll_to"):
            return

        async def _to_top() -> None:
            try:
                await target.scroll_to(offset=0, duration=MOTION_PANEL_MS)
            except Exception:
                pass

        coro = _to_top()
        if spawn_task(coro) is None:
            coro.close()

    def _on_nav_change(self, e) -> None:
        try:
            idx = int(getattr(e.control, "selected_index", 0))
        except (TypeError, ValueError):
            idx = 0
        self._on_nav_idx(idx)

    def _on_brand_tap(self, _e=None) -> None:
        """Triple toque en el logo de cabecera → Configuración → Acerca de."""
        import time

        now = time.monotonic()
        taps = getattr(self, "_brand_taps", None)
        if taps is None:
            taps = self._brand_taps = []
        taps[:] = [t for t in taps if now - t < 1.2]
        taps.append(now)
        if len(taps) < 3:
            return
        taps.clear()
        cur = getattr(self._ui, "_current_module", HOME_MODULE_IDX)
        if cur != CONFIG_MODULE_IDX:
            self._on_config_tap()
        panel = getattr(self._ui, "_panel_config", None)
        if panel is not None and hasattr(panel, "select_section"):
            panel.select_section("acerca")

    def _on_profile_tap(self, _e=None) -> None:
        if self._on_open_profile is not None:
            self._on_open_profile()
            return
        open_fn = getattr(self._ui, "_open_profile_dialog", None)
        if callable(open_fn):
            open_fn()
            return
        self._on_config_tap()

    def _on_config_tap(self, _e=None) -> None:
        cur = getattr(self._ui, "_current_module", HOME_MODULE_IDX)
        if cur == CONFIG_MODULE_IDX:
            self._on_select_module(self._prev_non_config_module)
        else:
            self._prev_non_config_module = cur
            self._on_select_module(CONFIG_MODULE_IDX)

    def sync_module(self, module_idx: int) -> None:
        """Sincroniza el título de cabecera, icono de Config y destino activo."""
        if module_idx in _SECONDARY:
            if module_idx in self._route:
                self._route = self._route[:self._route.index(module_idx) + 1]
            else:
                self._route.append(module_idx)
        else:
            self._route = [module_idx]
        self._back_btn.visible = len(self._route) > 1
        self._logo.visible = not self._back_btn.visible
        self.refresh_profile_avatar()
        self.sync_downloads(_active_downloads_count(getattr(self._ui, "state", None)), update=False)
        if self._download_btn.visible:
            self._avatar_slot.visible = False
        self._header_title.value = _module_title_for(module_idx)
        is_cfg = module_idx == CONFIG_MODULE_IDX
        if getattr(self, "_last_cfg_active", None) != is_cfg:
            self._last_cfg_active = is_cfg
            self._config_btn.content = app_icon(
                PIcons.GEAR,
                size=22,
                color=ACCENT if is_cfg else TEXT_MUTED,
            )
        if module_idx in _SECONDARY:
            self.nav_bar.selected_index = -1
            self._compact_nav_icon.value = PIcons.HOUSE
            self._compact_nav_btn.tooltip = t("nav.home")
        else:
            for nav_pos, (mod_idx, _key, _glyph) in enumerate(MOBILE_NAV_DESTS):
                if mod_idx == module_idx:
                    self._prev_non_config_module = mod_idx
                    self.nav_bar.selected_index = nav_pos
                    self._compact_nav_icon.value = _glyph
                    self._compact_nav_btn.tooltip = t(_key)
                    break
        self._scroll_last_px = 0.0
        self._scroll_accum = 0.0
        self.set_dock_compacted(False, update=True)
        safe_update(self._compact_nav_btn)
        safe_update(self.header)
        safe_update(self.nav_bar)

    def on_back(self) -> str:
        """Delegado de botón Atrás Android."""
        return handle_mobile_back(self._ui)
