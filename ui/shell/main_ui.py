"""
Interfaz Principal de Usuario.
Descripción: Componente principal de la interfaz de usuario. Implementa
            PlaylistManagerUI, la vista principal que orquesta controladores de
            layout, catálogo, acciones y divisiones sin mixins.

Estrategia de Diseño - Arquitectura Reactiva:
    PlaylistManagerUI es una clase UI pura que no conoce detalles de APIs.
    Implementa el patrón Observer suscribiéndose a cambios en AppState:
    
    1. Separación de Responsabilidades:
       - UI: Solo renderizado y eventos de usuario
       - State: Lógica de negocio y coordinación
       - Services: Comunicación con APIs
    
    2. Flujo Unidireccional de Datos:
       Usuario → UI → State → Services → State → UI
       
    3. Actualización Reactiva:
       - State.notify() → _schedule_state_render() → actualiza UI
       - Circuit breakers → _on_circuit_change() → deshabilita controles
    
    4. Gestión de Recursos:
       - Actualización por diferencias de las filas visibles
       - Preview construido solo cuando está visible
       - Skeleton screens durante carga
       - Tareas asyncio cancelables para búsquedas
    
    5. Feedback Visual Multi-Nivel:
       - Skeleton loading (reduce percepción de latencia)
       - Progress bars (transferencias)
       - Snackbars (notificaciones)
       - Diálogos (errores críticos)
       - Circuit breaker countdown (rate limiting)

Componentes Principales:
    - Sidebar: Navegación y controles de plataforma
    - Content: Lista de canciones y controles de transferencia
    - Telemetry: Panel de monitoreo y logs
    - File picker: Selector de archivos locales
    - Dialogs: Modales para errores y confirmaciones

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import asyncio
import time
from typing import Optional

import flet as ft

from core.models import Track, LoadState, TransferState
from core.state import AppState
from core.transfer import report_headline
from core.i18n import t, tn
from services import settings_store
from ui.dialogs.transfer_report import TransferReportDialog
from ui.components.widgets import (
    mini_view,
    app_text_field,
    close_dialog,
    notify,
    input_border,
    safe_update,
)

from ui.theme.tokens import (
    BORDER_LIGHT,
    ACCENT,
    SUCCESS,
    WARNING,
    TEXT_MUTED,
)
from ui.dialogs.division_dialogs import DivisionController
from ui.shell.catalog_panel import CatalogController
from ui.shell.keymap import (
    normalize_key,
)
from ui.shell.main_actions import ActionsController
from ui.shell.main_layout import LayoutController, compute_contextual_actions_state
from ui.shell.mini_mode import MiniMode
from ui.shell.nav_rail import (
    FLOW_MODULE_IDX, HOME_MODULE_IDX,
)
from ui.shell import (
    ui_navigation,
    ui_keyboard,
    ui_session,
    ui_track_list,
    ui_playlist_picker,
)


class PlaylistManagerUI:
    """
    Interfaz principal de usuario para gestión de playlists.
    
    Clase UI pura que implementa el patrón Observer para reaccionar a
    cambios en AppState. No contiene lógica de negocio ni conocimiento
    de APIs, delegando toda la coordinación al estado.
    
    Attributes:
        page: Instancia de página Flet.
        state: Instancia de AppState (estado global).
        auth_manager: Referencia a AuthManager (inyectada externamente).
        root: Container raíz de la UI.
    
    Componentes Internos:
        _sidebar: Panel lateral con navegación y controles
        _content: Área principal con lista de canciones
        _telemetry: Panel de telemetría y logs
        _file_picker: Selector de archivos del sistema
        _skeleton_tasks: Tareas de animación de skeleton screens
    
    Flujo de Datos:
        1. Usuario interactúa con UI (click, input, etc)
        2. UI llama métodos de AppState
        3. AppState ejecuta lógica y actualiza su estado interno
        4. AppState.notify() dispara _schedule_state_render()
        5. UI se actualiza reflejando el nuevo estado
    
    Example:
        >>> state = AppState(service)
        >>> ui = PlaylistManagerUI(page, state)
        >>> ui.auth_manager = auth_manager  # Inyección de dependencia
        >>> page.add(ui.root)
    
    Note:
        La separación estricta entre UI y lógica de negocio permite:
        - Testing independiente de componentes
        - Reutilización de lógica en diferentes UIs
        - Cambios en UI sin afectar lógica de negocio
        - Múltiples vistas del mismo estado (ej: modo compacto)
    """

    # Número de filas skeleton mostradas durante carga
    SKELETON_COUNT = 14
    mini: MiniMode | None = None
    _CONTROLLER_ATTRS = ("_layout", "_actions", "_catalog", "_divisions")

    def __getattr__(self, name: str):
        """Delega métodos de los controladores compuestos manteniendo estado único en ``self``."""
        for attr in self._CONTROLLER_ATTRS:
            ctrl = self.__dict__.get(attr)
            if ctrl is not None and hasattr(ctrl, name):
                return getattr(ctrl, name)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {name!r}")

    def _close_dlg(self, dlg) -> None:
        close_dialog(self.page, dlg)

    _calc_skeleton_count = ui_track_list._calc_skeleton_count
    _sync_skeleton_count = ui_track_list._sync_skeleton_count
    _trigger_shimmer_reload = ui_track_list._trigger_shimmer_reload
    _sync_dual_view = ui_track_list._sync_dual_view
    _sync_preview = ui_track_list._sync_preview

    def __init__(self, page: ft.Page, state: AppState):
        """
        Inicializa la interfaz principal con todos sus componentes.
        
        Args:
            page: Instancia de página Flet.
            state: Instancia de AppState para suscripción reactiva.
        
        Note:
            El constructor solo inicializa estructuras de datos y construye
            la jerarquía de componentes. La suscripción a eventos y la
            configuración de callbacks se realiza al final para garantizar
            que todos los componentes estén listos.
        """
        self.page  = page
        self.state = state

        # ──────────────────────────────────────────────────────────────
        # ESTADO INTERNO DE UI
        # ──────────────────────────────────────────────────────────────
        
        self._search_task:            Optional[asyncio.Task] = None
        self._skeleton_tasks:         list[asyncio.Task]     = []
        self._preview_skeleton_tasks: list[asyncio.Task]     = []
        self._preview_sig:            tuple | None = None
        self._render_scheduled:       bool = False
        try:
            self._ui_loop: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
        except RuntimeError:
            self._ui_loop = None
        self._failed_dialog_shown:    bool  = False
        self._report_dialog_shown:    bool  = False
        self._report_seen_running:    bool  = False
        self._transfer_start:         float = 0.0
        self._completion_snack_shown: bool  = False
        self._last_download_state:    TransferState = getattr(state, "download_state", TransferState.IDLE)
        self._pm_cleared_for_load:    bool  = False
        self._auth_manager                  = None
        self.on_show_welcome                = None  # inyectado por app.py
        self._focused_track_idx: Optional[int] = None
        self._focused_queue_idx: Optional[int] = None
        self._prev_dual_mode: str = "lista"
        self._view_shimmer_task: Optional[asyncio.Task] = None
        self._catalog_open: bool = False
        self._catalog_tab: str = "songs"
        self._catalog_results: list[dict] = []
        self._catalog_detail_stack: list[dict] = []
        self._catalog_detail_tracks: list[Track] = []
        self._catalog_detail_title_str: str = ""
        self._catalog_detail_platform: str = ""
        self._catalog_search_task: Optional[asyncio.Task] = None

        # ──────────────────────────────────────────────────────────────
        # FILE PICKER
        # ──────────────────────────────────────────────────────────────
        # Selector de archivos del sistema operativo
        
        self._file_picker = ft.FilePicker()
        page.services.append(self._file_picker)
        self._save_picker = ft.FilePicker()
        page.services.append(self._save_picker)

        # ──────────────────────────────────────────────────────────────
        # CAMPO DE TEXTO PARA PEGAR LISTAS
        # ──────────────────────────────────────────────────────────────
        
        self._paste_field = app_text_field(
            hint_text=t("manage.paste.field_hint"),
            multiline=True, min_lines=10, max_lines=10, expand=True,
        )

        # ──────────────────────────────────────────────────────────────
        # CONTROLADORES COMPUESTOS Y CONSTRUCCIÓN DE COMPONENTES
        # ──────────────────────────────────────────────────────────────

        self._divisions = DivisionController(self)
        self._actions = ActionsController(self)
        self._catalog = CatalogController(self)
        self.mini = MiniMode(page, self)
        self._layout = LayoutController(self)

        self._build_sidebar()
        self._build_content()

        self._build_nav_rail()
        self._build_modules_and_root()
        try:
            setattr(self.page, "_get_theme_roots", self._all_theme_roots)
        except Exception:
            pass
        if getattr(self, "player_bar", None) is not None:
            def _toggle_bar_panel(tab: str) -> None:
                pq = getattr(self, "player_queue", None)
                if pq is None:
                    return
                is_open = bool(getattr(pq, "is_open", False))
                cur_tab = str(getattr(pq, "active_tab", "cola") or "cola")
                if is_open and cur_tab == tab:
                    if hasattr(pq, "set_open"):
                        pq.set_open(False)
                    return
                if hasattr(pq, "set_tab"):
                    pq.set_tab(tab)
                if hasattr(pq, "set_open") and not is_open:
                    pq.set_open(True)

            self.player_bar._on_open_lyrics = lambda: _toggle_bar_panel("letra")
            self.player_bar._on_toggle_queue = lambda: _toggle_bar_panel("cola")
            def _add_to_playlist(tr) -> None:
                if hasattr(self.page, "run_task"):
                    self.page.run_task(self._open_add_to_playlist_dialog, [tr])
                else:
                    try:
                        asyncio.get_running_loop().create_task(self._open_add_to_playlist_dialog([tr]))
                    except RuntimeError:
                        pass

            self.player_bar._on_add_to_playlist = _add_to_playlist
            self.player_bar._on_open_playlist = self._open_playlist_from_home
            self.player_bar._app_state = self.state
            if self.mini.available():
                self.player_bar._on_open_mini = self.mini.request_toggle
                self.player_bar._mini_btn.visible = True
            if hasattr(self.player_bar, "restore_last_playback"):
                try:
                    self.player_bar.restore_last_playback()
                except Exception as exc:  # noqa: BLE001
                    self.state.log(f"[WARN] No se pudo restaurar la reproducción: {exc}")
        self._mount_home_view()
        self._inject_config_dependencies()
        from ui.mobile import is_android, is_compact
        if not (is_android(self.page) or is_compact(self.page)):
            self._setup_keyboard_and_regions()
        else:
            def _on_compact_key(e) -> None:
                if normalize_key(getattr(e, "key", "")) == "escape":
                    ms = getattr(self, "_mobile_shell", None)
                    if ms is not None:
                        ms.on_back()
            self.page.on_keyboard_event = _on_compact_key

        # ──────────────────────────────────────────────────────────────
        # SUSCRIPCIÓN A EVENTOS
        # ──────────────────────────────────────────────────────────────
        # Conecta la UI al sistema reactivo de estado y circuit breakers
        
        state.subscribe(self._schedule_state_render)
        for platform, cb in state.cb.items():
            cb.subscribe(lambda is_open, rem, p=platform: self._on_circuit_change(p, is_open, rem))
        def _sync_queue_compact_layout(effective_w: float | None = None) -> None:
            from ui.theme.tokens import QUEUE_COMPACT_MAX_W

            pq = getattr(self, "player_queue", None)
            stack = getattr(self, "_module_stack", None)
            if pq is None or stack is None:
                return
            if getattr(self, "_mobile_shell", None) is not None:
                if not stack.visible:
                    stack.visible = True
                    try:
                        stack.update()
                    except Exception:
                        pass
                return
            if effective_w is None:
                from ui.components.widgets import sync_ui_scale_viewport

                sf = sync_ui_scale_viewport(self.page)
                raw_w = float(
                    getattr(self.page, "width", 0)
                    or getattr(getattr(self.page, "window", None), "width", 0)
                    or 0
                )
                effective_w = (raw_w / max(0.5, sf)) if raw_w > 0 else 0.0
            compact = bool(0 < effective_w < QUEUE_COMPACT_MAX_W)
            is_open = bool(getattr(pq, "is_open", False))
            want_full = compact and is_open
            if hasattr(pq, "set_compact_full"):
                pq.set_compact_full(want_full, update=True)
            if stack.visible != (not want_full):
                stack.visible = not want_full
                try:
                    stack.update()
                except Exception:
                    pass

        self._sync_queue_compact_layout = _sync_queue_compact_layout

        def _on_resize(_):
            from ui.components.widgets import sync_ui_scale_viewport

            if self.mini.active:
                # La app está oculta: ni recalcula ni se actualiza.
                self.mini.on_page_resize()
                return

            scale_factor = sync_ui_scale_viewport(self.page)
            self._telemetry.sync_mode()
            try:
                page_w = float(
                    getattr(self.page, "width", 0)
                    or getattr(getattr(self.page, "window", None), "width", 0)
                    or 0
                )
                eff_w = (page_w / max(0.5, scale_factor)) if page_w > 0 else 0.0
                if eff_w > 0 and hasattr(self, "_sync_rail_breakpoint"):
                    self._sync_rail_breakpoint(eff_w)
                _sync_queue_compact_layout(eff_w)
                if self._current_module == FLOW_MODULE_IDX:
                    self._panel_flow.sync_layout()
                library = getattr(self, "_panel_biblioteca", None)
                if callable(getattr(library, "on_page_resize", None)):
                    library.on_page_resize()
                for _panel_attr in ("_mobile_shell", "_panel_buscar", "_panel_config"):
                    _panel = getattr(self, _panel_attr, None)
                    if callable(getattr(_panel, "on_page_resize", None)):
                        _panel.on_page_resize()
                self._sync_skeleton_count()
                self._sync_dual_view(self.state)
            except Exception:
                pass
            self.page.update()
        page.on_resize = self._on_page_resize = _on_resize

        def _on_platform_brightness_change(e=None):
            from ui.shell.nav_rail import apply_bg_texture
            from ui.theme.tokens import reload_theme_live, set_platform_brightness_override

            # Se guarda aunque haya un tema fijo: al volver a «Sistema» debe valer.
            raw_b = getattr(e, "data", None) if e is not None else None
            if raw_b:
                set_platform_brightness_override(str(raw_b))
            if settings_store.get_theme() != "system":
                return
            reload_theme_live(self.page, "system")
            apply_bg_texture(getattr(self, "_bg_texture_layer", None))
            if self.mini.active:
                self.mini.view.layout(self.page.width, self.page.height, force=True)
            safe_update(self.page)

        page.on_platform_brightness_change = _on_platform_brightness_change
        if settings_store.get_theme() == "system":
            try:
                from ui.theme.tokens import reload_theme_live
                reload_theme_live(self.page, "system")
            except Exception:
                pass

        # ──────────────────────────────────────────────────────────────
        # SINCRONIZACIÓN INICIAL
        # ──────────────────────────────────────────────────────────────
        # Tarea asíncrona para sincronizar modo de telemetría tras render
        
        async def _initial_sync():
            await asyncio.sleep(0.15)
            from ui.components.widgets import sync_ui_scale_viewport
            sync_ui_scale_viewport(self.page)
            if getattr(self, "player_bar", None) is not None:
                self.player_bar._sync_ui()
            self._inject_config_dependencies()
            if (
                getattr(self, "_current_module", 0) == 0
                and self.state.load_state == LoadState.IDLE
                and not self.state.tracks
                and hasattr(self, "_select_module")
            ):
                saved_mod = settings_store.get_last_module(default=HOME_MODULE_IDX)
                panels = getattr(self, "_module_panels", ())
                target_mod = saved_mod if 0 <= saved_mod < len(panels) else HOME_MODULE_IDX
                if target_mod != 0 and target_mod < len(panels):
                    self._select_module(target_mod)
            self._telemetry.sync_mode()
            self.page.update()
            try:
                from ui.player.bar_layout import prewarm_scene_vinyl_png
                from ui.player.scene_metrics import _DISC_SIZE

                await asyncio.to_thread(prewarm_scene_vinyl_png, _DISC_SIZE)
            except Exception:
                pass

        page.run_task(_initial_sync)

    @property
    def auth_manager(self):
        return self._auth_manager

    @auth_manager.setter
    def auth_manager(self, value) -> None:
        self._auth_manager = value
        self._inject_config_dependencies()

    _open_wizard_for_platform = ui_session._open_wizard_for_platform

    def _inject_config_dependencies(self) -> None:
        """Inyecta service, auth_manager, library_state y wizard en Config e Inicio."""
        lib_state = getattr(self, "library_state", None)
        svc = getattr(self.state, "service", None)
        cfg = getattr(self, "_panel_config", None)
        if cfg is not None:
            changed = False
            if svc is not None and getattr(cfg, "service", None) is not svc:
                cfg.service = svc
                changed = True
            if self._auth_manager is not None and getattr(cfg, "auth_manager", None) is not self._auth_manager:
                cfg.auth_manager = self._auth_manager
                changed = True
            if lib_state is not None and getattr(cfg, "_library_state", None) is not lib_state:
                cfg._library_state = lib_state
                changed = True
            if getattr(cfg, "_on_open_wizard", None) is None:
                cfg._on_open_wizard = self._open_wizard_for_platform
                changed = True
            if changed and hasattr(cfg, "refresh"):
                try:
                    cfg.refresh(update=False)
                except Exception:
                    pass
        home = getattr(self, "_panel_inicio", None)
        if home is not None:
            if lib_state is not None and hasattr(home, "set_library_state"):
                home.set_library_state(lib_state)
            pb = getattr(self, "player_bar", None)
            if pb is not None and hasattr(home, "set_player_bar"):
                home.set_player_bar(pb)

    _mount_home_view = ui_navigation._mount_home_view
    _mount_music_views = ui_navigation._mount_music_views
    _follow_playlist = ui_navigation._follow_playlist
    _on_profile_identity_changed = ui_navigation._on_profile_identity_changed
    _open_profile_dialog = ui_navigation._open_profile_dialog
    _mount_search_view = ui_navigation._mount_search_view
    _close_entity_overlay = ui_navigation._close_entity_overlay
    _open_entity_target = ui_navigation._open_entity_target
    _navigate_to_artist = ui_navigation._navigate_to_artist
    _navigate_to_album = ui_navigation._navigate_to_album
    _open_playlist_from_home = ui_navigation._open_playlist_from_home
    _open_new_sync_from_home = ui_navigation._open_new_sync_from_home
    _open_import_favorites_from_home = ui_navigation._open_import_favorites_from_home
    _open_create_playlist_from_home = ui_navigation._open_create_playlist_from_home
    _setup_keyboard_and_regions = ui_keyboard._setup_keyboard_and_regions

    def open_feedback(self) -> None:
        """Abre el diálogo in-app de feedback (F2) con el contexto reciente."""
        from ui.dialogs.feedback_dialog import open_feedback_dialog

        logs = list(getattr(self.state, "log_lines", ()) or ())
        last_action = logs[-1] if logs else ""
        pb = getattr(self, "player_bar", None)
        diag_loader = getattr(pb, "get_android_diagnostics", None) if pb is not None else None
        open_feedback_dialog(
            self.page,
            log_lines=logs,
            last_action=last_action,
            on_log=self.state.log,
            android_diag_loader=diag_loader,
        )

    # ── Auth helpers ───────────────────────────────────────────────────

    _refresh_auth_live = ui_session._refresh_auth_live
    _on_auth_probe = ui_session._on_auth_probe
    _on_open_wizard = ui_session._on_open_wizard
    _on_sign_out_click = ui_session._on_sign_out_click
    _sign_out_platforms = ui_session._sign_out_platforms

    def _close_postmortem_dialog(self) -> None:
        """Limpia el estado de post-mortem sin cerrar diálogos (manejado por telemetry)."""
        s = self.state
        s.pending_review_tracks.clear()
        s.failed_tracks.clear()
        s.api_rejected_tracks.clear()
        s.transfer_error_tracks.clear()
        self._failed_dialog_shown = False


    # ── BUILD SIDEBAR ──────────────────────────────────────────────────

    # ── MÉTODOS DE ORGANIZACIÓN Y DIVISIÓN ────────────────────────────

    # ── BUILD CONTENT ──────────────────────────────────────────────────

    # ── STATE REACTIONS ────────────────────────────────────────────────

    def _dispatch_to_ui_loop(self, callback) -> bool:
        """Reenvía callbacks desde hilos worker al event loop UI cuando existe."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            ui_loop = getattr(self, "_ui_loop", None)
            if ui_loop is not None and not ui_loop.is_closed():
                try:
                    ui_loop.call_soon_threadsafe(callback)
                except RuntimeError:
                    return False
                return True
            return False
        if getattr(self, "_ui_loop", None) is None:
            self._ui_loop = loop
        return False

    def _schedule_state_render(self) -> None:
        """Coalesce ráfagas de notify() en un solo render por tick sobre el loop UI."""
        if self._render_scheduled:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            ui_loop = getattr(self, "_ui_loop", None)
            if ui_loop is not None and not ui_loop.is_closed():
                self._render_scheduled = True
                try:
                    ui_loop.call_soon_threadsafe(self._flush_state_render)
                except RuntimeError:
                    self._render_scheduled = False
                return
            # Entorno síncrono sin loop activo (tests unitarios): render directo.
            self._on_state_changed()
            return
        if getattr(self, "_ui_loop", None) is None:
            self._ui_loop = loop
        self._render_scheduled = True
        loop.call_soon(self._flush_state_render)

    def _flush_state_render(self) -> None:
        self._render_scheduled = False
        self._on_state_changed()

    def set_ui_suspended(self, suspended: bool) -> None:
        """Pausa el dibujado UI al minimizar/ocultar sin detener audio, transferencias ni descargas."""
        want = bool(suspended)
        if want == getattr(self, "_ui_suspended", False):
            return
        self._ui_suspended = want
        pb = getattr(self, "player_bar", None)
        if pb is not None and hasattr(pb, "set_ui_suspended"):
            pb.set_ui_suspended(want)
        dl = getattr(self, "_panel_descargas", None)
        if dl is not None and hasattr(dl, "set_ui_suspended"):
            dl.set_ui_suspended(want or mini_view(self.page) is not None)
        if not want and getattr(self, "_gestion_dirty", False) and getattr(self, "_current_module", 0) == 0:
            self._on_state_changed()

    def _on_state_changed(self, *, update: bool = True) -> None:
        s = self.state
        cur_dl_state = getattr(s, "download_state", TransferState.IDLE)
        prev_dl_state = getattr(self, "_last_download_state", TransferState.IDLE)
        if cur_dl_state != prev_dl_state:
            self._last_download_state = cur_dl_state
            if prev_dl_state == TransferState.RUNNING and cur_dl_state in (
                TransferState.DONE,
                TransferState.ERROR,
            ):
                lib_state = getattr(self, "library_state", None)
                if lib_state is not None and hasattr(lib_state, "notify"):
                    lib_state.notify()
        if getattr(self, "_ui_suspended", False) or mini_view(self.page) is not None:
            self._gestion_dirty = True
            return
        refresh_badge = getattr(self, "_refresh_rail_downloads_badge", None)
        if callable(refresh_badge):
            refresh_badge(update=True)
        if getattr(self, "_mobile_manage", None) is not None:
            try:
                self._mobile_manage.sync_from_state()
            except Exception:
                pass
        if getattr(self, "_current_module", 0) != 0:
            self._gestion_dirty = True
            self._sync_report_dialog(s)
            if s.transfer_state == TransferState.DONE and not getattr(self, "_completion_snack_shown", False):
                self._sync_progress(s, False, True, False, False, False, True)
            cur_auth = (
                tuple(sorted((getattr(s, "auth_session_ok", None) or {}).items())),
                tuple(sorted((getattr(s, "auth_session_hint", None) or {}).items())),
            )
            if cur_auth != getattr(self, "_last_auth_ui_snapshot", None):
                self._last_auth_ui_snapshot = cur_auth
                cfg = getattr(self, "_panel_config", None)
                if cfg is not None and getattr(cfg, "visible", False) and hasattr(cfg, "refresh"):
                    try:
                        cfg.refresh()
                    except Exception:
                        pass
            return
        self._gestion_dirty = False
        is_local_src = s.source in AppState.LOCAL_SOURCES
        # Delegacion SRP - pasa datos simples (regla 10), metodos <50L (regla 6)
        self._sync_platform_ui(s, is_local_src)
        self._sync_titles(s)
        dest_ok = self._sync_auth_icons(s)
        is_loading = s.load_state in (LoadState.LOADING_META, LoadState.LOADING_TRACKS)
        is_ready = s.load_state == LoadState.READY
        is_error = s.load_state == LoadState.ERROR
        is_idle = s.load_state == LoadState.IDLE
        self._sync_list_state(s, is_loading, is_ready, is_error, is_idle)
        is_transferring = s.transfer_state == TransferState.RUNNING
        is_transfer_done = s.transfer_state == TransferState.DONE
        is_transfer_err = s.transfer_state == TransferState.ERROR
        xfer_active = is_transferring or is_transfer_done or is_transfer_err
        is_scan_run = getattr(s, "lazy_scan_running", False)
        is_scan_done = getattr(s, "lazy_scan_done", False)
        idle_xfer = s.transfer_state == TransferState.IDLE
        show_progress = xfer_active or is_scan_run or (is_scan_done and idle_xfer)
        self._sync_progress(s, is_transferring, xfer_active, is_scan_run, is_scan_done, idle_xfer, show_progress)
        self._sync_report_dialog(s)
        self._sync_telemetry(s, xfer_active, is_loading)
        net_blocked = any(cb.is_open for cb in s.cb.values())
        rule4_blocked = is_local_src and not s.destination_confirmed
        self._sync_action_buttons(s, is_local_src, dest_ok, is_loading, is_transferring, is_ready, net_blocked, rule4_blocked)
        try:
            self._sync_dual_view(s)
        except Exception:
            pass
        if update:
            panel = getattr(self, "_panel_gestion", None)
            if not safe_update(panel):
                self.page.update()
        if is_loading:
            self._ensure_skeletons_pulsing()

    def _sync_platform_ui(self, s, is_local_src: bool) -> None:
        """Actualiza selectores y hint segun fuente (regla 6 SRP)."""
        if hasattr(self, "_set_source_display") and getattr(self._src_dd, "value", None) != s.source:
            self._set_source_display(s.source)
        if self._catalog_open:
            self._catalog._sync_catalog_source()
        if self._playlist_section.visible != (not is_local_src):
            self._playlist_section.visible = not is_local_src
            self._playlist_divider.visible = not is_local_src
            safe_update(self._playlist_section)
            safe_update(self._playlist_divider)
        from ui.mobile import is_compact

        hint_key = {
            "Archivo Local": "manage.empty.hint_local_file",
            "Pegar Texto": "manage.empty.hint_paste_text",
        }.get(s.source, "manage.empty.hint_url_mode" if getattr(self, "_url_mode", False)
              else "manage.empty.subtitle")
        # En compacto no hay panel izquierdo: cada pista tiene su texto.
        new_hint = t(f"{hint_key}_compact" if is_compact(self.page) else hint_key)
        if self._empty_hint_text.value != new_hint:
            self._empty_hint_text.value = new_hint
            safe_update(self._empty_hint_text)
        if getattr(self._dst_dd, "_last_border_key", None) != (BORDER_LIGHT, ACCENT):
            self._dst_dd.border = input_border(BORDER_LIGHT, ACCENT)
            self._dst_dd._last_border_key = (BORDER_LIGHT, ACCENT)

    def _sync_titles(self, s) -> None:
        self._playlist_title.value = s.playlist_name
        n = len(s.display_tracks)
        total = len(s.tracks)
        self._track_count.value = (
            tn("manage.header.tracks_one", "manage.header.tracks_other", n)
            if not s.search_query
            else tn("manage.header.matches_one", "manage.header.matches_other", n, total=total)
        )

    _sync_auth_icons = ui_session._sync_auth_icons
    _sync_list_state = ui_track_list._sync_list_state

    def _sync_progress(self, s, is_transferring: bool, xfer_active: bool, is_scan_run: bool, is_scan_done: bool, idle_xfer: bool, show_progress: bool) -> None:
        if is_transferring:
            if self._transfer_start == 0.0:
                self._transfer_start = time.monotonic()
                self._completion_snack_shown = False
        elif not xfer_active:
            self._transfer_start = 0.0
        self._content_progress.visible = show_progress
        _accent_ok = SUCCESS
        if not (show_progress and s.transfer_total):
            return
        if (is_scan_run or is_scan_done) and idle_xfer and not xfer_active:
            frac = min(1.0, s.transfer_progress / max(s.transfer_total, 1))
            self._content_progress_bar.value = frac
            if is_scan_done:
                ok_n = sum(1 for t in s.tracks if getattr(t, "transfer_status", "") == "found")
                fail_n = sum(1 for t in s.tracks if getattr(t, "transfer_status", "") in ("not_found", "error"))
                self._content_prog_label.value = t("manage.progress.scan_done", ok=ok_n, fail=fail_n)
                self._content_prog_label.color = _accent_ok
                self._content_eta_label.value = ""
                self._content_progress.border = ft.Border.all(0.9, _accent_ok)
            else:
                self._content_prog_label.value = t("manage.progress.scanning_dest", pct=int(frac * 100))
                self._content_prog_label.color = TEXT_MUTED
                self._content_eta_label.value = ""
                self._content_progress.border = ft.Border.all(0.8, BORDER_LIGHT)
            return
        if not xfer_active:
            return
        frac = (
            s.count_confirmed / s.count_detected
            if s.transfer_state == TransferState.DONE and s.count_detected
            else s.transfer_progress / s.transfer_total
        )
        self._content_progress_bar.value = min(1.0, frac)
        fallidas = len(s.failed_tracks)
        rechazadas = len(s.api_rejected_tracks)
        porcentaje = int(frac * 100)
        if s.transfer_state == TransferState.DONE:
            self._content_prog_label.value = t("manage.progress.completed", pct=porcentaje)
            self._content_prog_label.color = _accent_ok
            self._content_eta_label.value = ""
            self._content_progress.border = ft.Border.all(0.9, _accent_ok)
            # Con reporte, el aviso lo decide ``_sync_report_dialog``.
            if not self._completion_snack_shown and getattr(s, "last_report", None) is None:
                self._completion_snack_shown = True
                # ``transfer_error_tracks`` repite las de ``failed_tracks``.
                fail_n = len({id(track) for track in (
                    *s.failed_tracks, *s.api_rejected_tracks, *s.transfer_error_tracks)})
                notify(
                    self.page,
                    t("manage.progress.transfer_done_snack", confirmed=s.count_confirmed, fail=fail_n),
                    action=t("manage.progress.view_details") if fail_n > 0 else None,
                    on_action=(lambda _: self._layout.open_postmortem()) if fail_n > 0 else None,
                )
        elif s.transfer_state == TransferState.ERROR:
            self._content_prog_label.value = tn(
                "manage.progress.error_summary_one",
                "manage.progress.error_summary_other",
                fallidas + rechazadas,
                pct=porcentaje,
            )
            # Sin coincidencias no es un «error»: la misma frase del reporte.
            report = getattr(s, "last_report", None)
            if getattr(report, "no_matches", None) is True:
                self._content_prog_label.value = report_headline(report)
            self._content_prog_label.color = WARNING
            self._content_eta_label.value = ""
            self._content_progress.border = ft.Border.all(0.8, WARNING)
        else:
            eta_text = ""
            if self._transfer_start > 0 and s.transfer_progress > 0:
                elapsed = time.monotonic() - self._transfer_start
                remaining = s.transfer_total - s.transfer_progress
                eta_s = (elapsed / s.transfer_progress) * remaining
                if 0 < eta_s < 3600:
                    eta_text = (
                        t("manage.progress.eta_s", sec=int(eta_s))
                        if eta_s < 60
                        else t("manage.progress.eta_ms", min=int(eta_s // 60), sec=int(eta_s % 60))
                    )
            self._content_prog_label.value = t(
                "manage.progress.running",
                pct=porcentaje,
                ok=s.count_processed,
                err=fallidas + rechazadas,
            )
            self._content_prog_label.color = TEXT_MUTED
            self._content_eta_label.value = eta_text
            self._content_progress.border = ft.Border.all(0.8, BORDER_LIGHT)

    def _sync_report_dialog(self, s) -> None:
        """Abre el reporte una sola vez al cerrar la transferencia.

        Solo si la transferencia corrió en esta sesión: un estado terminal
        restaurado al arrancar (reporte de una corrida anterior) no debe
        reabrir el diálogo en cada lanzamiento; ya queda en el post-mortem
        de Gestión.
        """
        if s.transfer_state == TransferState.RUNNING:
            self._report_dialog_shown = False
            self._report_seen_running = True
            return
        if s.transfer_state not in (TransferState.DONE, TransferState.ERROR):
            return
        if not getattr(self, "_report_seen_running", False):
            return
        if self._report_dialog_shown:
            return
        report = getattr(s, "last_report", None)
        if report is None:
            return
        self._report_dialog_shown = True
        # Se abre siempre, también cuando todo entró.
        self.open_last_report(s)

    def open_last_report(self, state=None) -> None:
        """Reabre el reporte de la última transferencia (única fuente)."""
        state = state if state is not None else self.state
        report = getattr(state, "last_report", None)
        if report is None:
            return
        try:
            TransferReportDialog(self.page, state, report).show()
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self.state.log(t("manage.progress.log_report_error", error=exc))

    def _sync_telemetry(self, s, xfer_active: bool, is_loading: bool) -> None:
        if xfer_active:
            self._telemetry.update_counters(
                s.count_detected, s.count_candidates, s.count_processed,
                s.count_confirmed, len(s.api_rejected_tracks),
            )
        self._telemetry.update_log(s.log_lines)
        report = getattr(s, "last_report", None)
        self._telemetry.report = report
        self._telemetry.on_view_report = self.open_last_report
        if report is not None:
            self._telemetry.update_postmortem(
                report.missing,
                destination=report.destination,
                confirmed=report.confirmed,
                detected=report.detected,
                elapsed_s=report.elapsed_s,
                title=report.title,
            )
        elif s.transfer_state == TransferState.DONE:
            # Sin reporte: cada pista una sola vez, aunque figure en dos listas.
            self._telemetry.update_postmortem(
                list({id(track): track for track in (
                    *getattr(s, "failed_tracks", []),
                    *getattr(s, "api_rejected_tracks", []),
                    *getattr(s, "transfer_error_tracks", []),
                )}.values()),
                destination=s.destination, confirmed=s.count_confirmed, detected=s.count_detected,
            )
        if is_loading and not self._pm_cleared_for_load:
            self._pm_cleared_for_load = True
            self._telemetry.clear_postmortem()
        elif not is_loading:
            self._pm_cleared_for_load = False
        self._telemetry.sync_mode()

    def _sync_action_buttons(self, s, is_local_src: bool, dest_ok: bool, is_loading: bool, is_transferring: bool, is_ready: bool, net_blocked: bool, rule4_blocked: bool) -> None:
        self._load_btn.disabled = net_blocked or is_loading
        self._transfer_btn.disabled = net_blocked or is_transferring or not is_ready
        self._clear_session_btn.disabled = is_loading or is_transferring
        self._dst_dd.disabled = is_transferring
        if self._dst_dd.value != s.destination:
            self._dst_dd.value = s.destination
        self._id_clear_btn.visible = bool(self._id_field.value)
        if is_transferring:
            self._transfer_btn.tooltip = t("manage.ctx_bar.transfer_running_tooltip")
        elif net_blocked:
            self._transfer_btn.tooltip = t("manage.ctx_bar.net_blocked_tooltip")
        else:
            self._transfer_btn.tooltip = t("manage.sidebar.transfer_export_btn_tooltip")
        layout = getattr(self, "_layout", None)
        if layout is not None and hasattr(layout, "_apply_contextual_actions_state"):
            layout._apply_contextual_actions_state(
                compute_contextual_actions_state(s, net_blocked=net_blocked)
            )


    _on_reorder_track = ui_track_list._on_reorder_track
    _on_gestion_list_scroll = ui_track_list._on_gestion_list_scroll
    _append_next_gestion_page = ui_track_list._append_next_gestion_page
    _sync_list_view = ui_track_list._sync_list_view

    # ── EVENT HANDLERS ─────────────────────────────────────────────────

    _open_compact_track_menu = ui_track_list._open_compact_track_menu
    _on_row_play = ui_track_list._on_row_play
    _on_row_play_next = ui_track_list._on_row_play_next
    _on_row_enqueue = ui_track_list._on_row_enqueue
    _on_row_add_to_playlist = ui_track_list._on_row_add_to_playlist

    # ── selector de playlists de la biblioteca ─────────────────────────

    _on_toggle_url_field = ui_playlist_picker._on_toggle_url_field
    _apply_url_mode = ui_playlist_picker._apply_url_mode
    _on_playlist_pick = ui_playlist_picker._on_playlist_pick
    _load_picked_playlist = ui_playlist_picker._load_picked_playlist
    _spawn_playlist_picker_sync = ui_playlist_picker._spawn_playlist_picker_sync
    _ensure_playlist_picker_synced = ui_playlist_picker._ensure_playlist_picker_synced
    _refresh_playlist_picker = ui_playlist_picker._refresh_playlist_picker

    # ── Skeleton pulse ─────────────────────────────────────────────────

    _ensure_skeletons_pulsing = ui_track_list._ensure_skeletons_pulsing
    _ensure_preview_skeletons_pulsing = ui_track_list._ensure_preview_skeletons_pulsing
    _stop_skeleton_pulse = ui_track_list._stop_skeleton_pulse

    def _all_theme_roots(self) -> list:
        """Devuelve todas las vistas/paneles instanciados (visitados o no) para recolor en vivo."""
        roots: list = list(getattr(self, "_module_panels", None) or [])
        for attr in (
            "_entity_view",
            "player_queue",
            "player_bar",
            "_mobile_shell",
            "_nav_rail",
            "_title_bar",
            "_bg_texture_layer",
        ):
            obj = getattr(self, attr, None)
            if obj is not None:
                roots.append(obj)
        pb = getattr(self, "player_bar", None)
        if pb is not None:
            scene = getattr(pb, "_now_playing_scene", None)
            if scene is not None:
                roots.append(scene)
        mini_root = getattr(getattr(self.mini, "view", None), "root", None)
        if mini_root is not None:
            roots.append(mini_root)
        return roots

    def refresh_surface_chrome(self, *, update: bool = True) -> None:
        """Reaplica el estilo de superficie (acoplado/flotante/cristal) al cromo montado."""
        from ui.components.surfaces import apply_surface_style, refresh_overlay_clearance

        refresh_overlay_clearance(update=False)
        rail = getattr(self, "_nav_rail", None)
        if rail is not None:
            apply_surface_style(rail, kind="rail", is_mobile=False)
            refresh_sel = getattr(self, "_refresh_rail_selection", None)
            if callable(refresh_sel):
                refresh_sel()
        cfg = getattr(self, "_panel_config", None)
        if cfg is not None and hasattr(cfg, "_sync_nav_selection"):
            try:
                cfg._sync_nav_selection()
            except Exception:
                pass
        pq = getattr(self, "player_queue", None)
        if pq is not None and hasattr(pq, "refresh_surface_style"):
            pq.refresh_surface_style(update=False)
        pb = getattr(self, "player_bar", None)
        if pb is not None and hasattr(pb, "refresh_surface_style"):
            pb.refresh_surface_style(update=False)
        scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
        if scene is not None and hasattr(scene, "refresh_surface_style"):
            scene.refresh_surface_style(update=False)
        for panel in getattr(self, "_module_panels", []) or []:
            if hasattr(panel, "refresh_surface_style"):
                try:
                    panel.refresh_surface_style(update=False)
                except Exception:
                    pass
            detail = getattr(panel, "_detail", None)
            if getattr(detail, "_sticky_bar", None) is not None:
                detail.refresh_surface_style(update=False)
        sync_desktop = getattr(self, "_sync_desktop_body_layout", None)
        if callable(sync_desktop):
            sync_desktop()
        else:
            desktop_host = getattr(self, "_desktop_body_host", None)
            compose_desktop = getattr(self, "_compose_desktop_body", None)
            if desktop_host is not None and callable(compose_desktop):
                desktop_host.content = compose_desktop()
        ms = getattr(self, "_mobile_shell", None)
        if ms is not None and hasattr(ms, "refresh_surface_chrome"):
            ms.refresh_surface_chrome(update=False)
        if update:
            safe_update(self.page)

    def _on_config_changed(self, *, visual_only: bool = False) -> None:
        """Propaga un cambio de preferencias a las vistas que las leen.

        Descargas lee el formato por defecto en su constructor, así que hay
        que refrescarla para que un cambio en Config se vea al volver.
        Cuando ``visual_only=True`` (forma, acoplado/flotante, cristal, alto
        contraste), actualiza únicamente el cromo visual en un solo parche sin
        reconstruir los módulos de datos ocultos.
        """
        from ui.shell.nav_rail import apply_bg_texture

        bg_layer = getattr(self, "_bg_texture_layer", None)
        apply_bg_texture(bg_layer)
        if visual_only:
            self.refresh_surface_chrome(update=True)
            return
        if bg_layer is not None:
            safe_update(bg_layer)
        self.refresh_surface_chrome(update=True)
        refresh_rail_prof = getattr(self, "_refresh_rail_profile", None)
        if callable(refresh_rail_prof):
            try:
                refresh_rail_prof(update=True)
            except Exception:
                pass
        # «Reducir movimiento» frena o reanuda los discos sin esperar al ticker.
        pb = getattr(self, "player_bar", None)
        if pb is not None and hasattr(pb, "_sync_bar_motion"):
            pb._sync_bar_motion()
        ms = getattr(self, "_mobile_shell", None)
        if ms is not None and hasattr(ms, "refresh_profile_avatar"):
            try:
                ms.refresh_profile_avatar()
                safe_update(ms.header)
            except Exception:
                pass
        for panel in getattr(self, "_module_panels", []):
            if panel is getattr(self, "_panel_config", None):
                continue
            refresh = getattr(panel, "refresh", None) or getattr(panel, "_refresh", None)
            if callable(refresh):
                try:
                    refresh()
                except Exception:
                    pass

    def stop(self) -> None:
        self._stop_skeleton_pulse()
        try:
            ms = getattr(self, "_mobile_shell", None)
            if ms is not None and hasattr(ms, "mini_player"):
                ms.mini_player.dispose()
        except Exception:
            pass
        try:
            if hasattr(self, "player_bar") and self.player_bar is not None:
                self.player_bar.release()
        except Exception:
            pass
        try:
            if getattr(self, "_list_batch_task", None) and not self._list_batch_task.done():
                self._list_batch_task.cancel()
        except Exception:
            pass
        try:
            if self._view_shimmer_task and not self._view_shimmer_task.done():
                self._view_shimmer_task.cancel()
        except Exception:
            pass
        if self._search_task and not self._search_task.done():
            self._search_task.cancel()
        if getattr(self, "_catalog_search_task", None) and not self._catalog_search_task.done():
            self._catalog_search_task.cancel()
        if getattr(self, "_countdown_task", None) and not self._countdown_task.done():
            self._countdown_task.cancel()
            self._countdown_task = None

    # ── Circuit breaker reactions ──────────────────────────────────────

    def _on_circuit_change(self, platform: str, is_open: bool, remaining: int) -> None:
        if self._dispatch_to_ui_loop(lambda: self._on_circuit_change(platform, is_open, remaining)):
            return
        prev = getattr(self, "_countdown_task", None)
        if prev is not None and not prev.done():
            prev.cancel()
        self._countdown_task = None
        banner_text = self._rl_banner.content.controls[1]
        self._rl_banner.visible = is_open
        if is_open:
            banner_text.value = t("manage.circuit.rate_limit", platform=platform, sec=remaining)
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                self._countdown_task = loop.create_task(self._countdown(platform, remaining))
        else:
            banner_text.value = ""
        safe_update(self._rl_banner)

    async def _countdown(self, platform: str, seconds: int) -> None:
        banner_text = self._rl_banner.content.controls[1]
        try:
            for rem in range(seconds, 0, -1):
                banner_text.value = t("manage.circuit.rate_limit", platform=platform, sec=rem)
                if mini_view(getattr(self, "page", None)) is None:
                    safe_update(banner_text)
                await asyncio.sleep(1)
        finally:
            if getattr(self, "_countdown_task", None) is asyncio.current_task():
                self._countdown_task = None

    # ── Helpers ────────────────────────────────────────────────────────

    def _snack(self, msg: str, error: bool = False) -> None:
        notify(self.page, msg, kind="error" if error else "info")
