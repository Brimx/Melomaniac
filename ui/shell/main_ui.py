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
import os
import time
from typing import Any, Optional

import flet as ft

from core.models import Track, LoadState, TransferState
from core.playback import is_streamable_track
from core.state import AppState
from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from services import settings_store
from ui.components.song_row import (
    SongRow,
    build_preview_row,
    ITEM_H,
)
from ui.components.skeletons import (
    SkeletonRow,
    PreviewSkeletonRow,
)
from ui.theme.icons import PIcons
from ui.dialogs.transfer_report import TransferReportDialog
from ui.components.widgets import (
    app_text_field,
    apply_region_focus,
    close_dialog,
    notify,
    input_border,
    safe_update,
)

from ui.theme.tokens import (
    BORDER_LIGHT,
    BORDER_ROW,
    ACCENT,
    SUCCESS,
    WARNING,
    ERROR_COL,
    TEXT_MUTED,
    DECOR_LINE,
)
from ui.dialogs.division_dialogs import DivisionController
from ui.shell.catalog_panel import CatalogController
from ui.shell.keymap import (
    FocusRegion,
    RegionFocusController,
    dispatch_key_event,
    is_editable_control,
    normalize_key,
)
from ui.shell.main_actions import ActionsController
from ui.shell.main_layout import LayoutController, compute_contextual_actions_state
from ui.shell.nav_rail import (
    ACTIVITY_MODULE_IDX, FLOW_MODULE_IDX, HOME_MODULE_IDX, LISTENING_MODULE_IDX,
    MODULES, MODULE_SHORTCUTS, SEARCH_MODULE_IDX, STATISTICS_MODULE_IDX, SYNC_MODULE_IDX,
)
from ui.views.home_view import HomeView

# Por encima de este número conviene un único update del ListView en vez de
# publicar una actualización por fila (transferencias masivas, reordenamientos).
_ROW_UPDATE_BATCH_THRESHOLD = 16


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

    def _calc_skeleton_count(self) -> int:
        """Calcula cuántos SkeletonRow caben en alto visible — overfill garantizado."""
        try:
            h = self.page.height or self.page.window.height or 900  # type: ignore
            # si ambos son pequeños (init), usa fallback generoso
            if not h or h < 700:
                h = 900
        except Exception:
            h = 900
        # header + col_headers + progress + padding + tabs aproximado
        header_h = 70
        col_h = 36
        pad = 48
        prog = 40 if getattr(self, '_content_progress', None) and self._content_progress.visible else 0
        mode_bar = 40 if getattr(self, '_mode_bar', None) and getattr(self._mode_bar, 'visible', False) else 0
        avail = max(180, h - header_h - col_h - pad - prog - mode_bar - 60)  # -60 menor que -120 para overfill
        cnt = max(12, min(24, int(avail // ITEM_H)))
        # overfill: garantiza cubrir viewport incluso en ventana pequeña
        return cnt

    def _sync_skeleton_count(self) -> None:
        """Recrea skeletons si cambió el count según resolución (on_resize/dual) — ambos paneles."""
        try:
            new_cnt = self._calc_skeleton_count()
            cur_cnt = len(getattr(self, '_skeletons', []))
            if new_cnt != cur_cnt:
                # detener pulso previo antes de recrear (evita tasks huérfanas)
                try:
                    self._stop_skeleton_pulse()
                except Exception:
                    pass
                album_hdr = getattr(self, "_album_col_header", None)
                show_album = True if album_hdr is None else bool(album_hdr.visible)
                self._skeletons = [SkeletonRow(i, show_album=show_album) for i in range(new_cnt)]
                self._skeleton_view.controls = self._skeletons
                # preview skeletons espejo (mismo cnt, sin Estado/Sel)
                if hasattr(self, '_preview_skeleton_view'):
                    self._preview_skeletons = [PreviewSkeletonRow(i) for i in range(new_cnt)]
                    self._preview_skeleton_view.controls = self._preview_skeletons
                    try:
                        self._preview_skeleton_view.update()
                    except Exception:
                        pass
                # si skeleton está visible, actualiza primero y luego reinicia pulso
                self._skeleton_view.update()
                if getattr(self, '_skeleton_view_wrap', None) and self._skeleton_view_wrap.visible:
                    try:
                        self._ensure_skeletons_pulsing()
                    except Exception:
                        pass
                if getattr(self, '_preview_skeleton_wrap', None) and self._preview_skeleton_wrap.visible:
                    try:
                        self._ensure_preview_skeletons_pulsing()
                    except Exception:
                        pass
        except Exception:
            pass

    def _trigger_shimmer_reload(self, duration_ms: int = 280) -> None:
        """Muestra Shimmer en ambas ListViews que quedarán visibles — Opción A."""
        try:
            if self._view_shimmer_task and not self._view_shimmer_task.done():
                self._view_shimmer_task.cancel()
        except Exception:
            pass
        s = self.state
        if s.load_state in (LoadState.LOADING_META, LoadState.LOADING_TRACKS):
            return
        # determina qué paneles quedarán visibles tras sync
        try:
            mode = getattr(s, 'dual_mode', 'lista')
            is_dual = bool(getattr(s, 'show_dual', False) or mode in ("doble", "preview"))
            # lista (izq) visible en lista y doble; preview (der) visible en doble y preview
            show_left = not is_dual or mode in ("lista", "doble")
            show_preview = is_dual and mode in ("doble", "preview")
            # si no hay dual pero hay transformación, igualmente preview oculto → solo left
            if not is_dual:
                show_preview = False
        except Exception:
            show_left, show_preview = True, False
        try:
            if show_left:
                self._skeleton_view_wrap.visible = True
                self._list_view_wrap.visible = False
                self._skeleton_view_wrap.update()
                self._ensure_skeletons_pulsing()
                try:
                    self._list_view_wrap.update()
                except Exception:
                    pass
            if show_preview and hasattr(self, '_preview_skeleton_wrap'):
                self._preview_skeleton_wrap.visible = True
                self._preview_view_wrap.visible = False
                self._preview_empty_wrap.visible = False
                self._preview_skeleton_wrap.update()
                self._ensure_preview_skeletons_pulsing()
                try:
                    self._preview_view_wrap.update()
                    self._preview_empty_wrap.update()
                except Exception:
                    pass
            elif not show_preview and hasattr(self, '_preview_skeleton_wrap'):
                # si preview no debe mostrar shimmer, asegúrate oculto
                try:
                    self._preview_skeleton_wrap.visible = False
                    self._preview_skeleton_wrap.update()
                except Exception:
                    pass
        except Exception:
            pass

        async def _hide():
            try:
                await asyncio.sleep(duration_ms / 1000)
            except asyncio.CancelledError:
                return
            try:
                self._stop_skeleton_pulse()
                if show_left:
                    self._skeleton_view_wrap.visible = False
                    self._list_view_wrap.visible = True
                    self._skeleton_view_wrap.update()
                    self._list_view_wrap.update()
                if show_preview and hasattr(self, '_preview_skeleton_wrap'):
                    self._preview_skeleton_wrap.visible = False
                    # preview contenido lo restaura _sync_preview en siguiente notify
                    self._preview_skeleton_wrap.update()
                self.page.update()
            except Exception:
                pass
        try:
            self._view_shimmer_task = asyncio.create_task(_hide())
        except Exception:
            pass

    def _sync_dual_view(self, s) -> None:
        """Sincroniza modo Lista|Doble|Preview — SOURCE|RESULT (§25). + Shimmer entre vistas."""
        mode = getattr(s, 'dual_mode', 'lista')
        # shimmer entre cambios de vista (se tardan un poco)
        try:
            if mode != getattr(self, '_prev_dual_mode', 'lista'):
                self._trigger_shimmer_reload(duration_ms=320)
                self._prev_dual_mode = mode
        except Exception:
            pass
        is_dual = bool(getattr(s, 'show_dual', False) or mode in ("doble", "preview"))
        # mode bar visible mientras exista transformación (§25) — no solo 'doble'
        try:
            has_transform = bool(s.segments) or s.show_dual or mode in ("doble", "preview")
            if getattr(self, "_mode_bar", None) is not None:
                self._mode_bar.visible = bool((is_dual or has_transform) and not getattr(self, "_catalog_open", False))
        except Exception:
            pass
        # headers SOURCE|RESULT + Divisiones §1,6
        try:
            if is_dual:
                # izq = Playlist original base (§1), der = División activa §6
                self._lista_header_text.value = t("manage.dual.original_playlist")
                self._lista_header_icon.value = PIcons.CLOCK
                if s.segments:
                    seg = s.active_segment_key or ""
                    # §6 una División a la vez; §7 División activa vs seleccionadas
                    self._preview_header_text.value = (
                        t("manage.dual.division_active", name=s.segment_name(seg))
                        if seg
                        else tn(
                            "manage.dual.divisions_one",
                            "manage.dual.divisions_other",
                            len(s.segments),
                        )
                    )
                    self._preview_header_icon.value = PIcons.GIT_BRANCH
                else:
                    self._preview_header_text.value = t("manage.dual.result_organized")
                    self._preview_header_icon.value = PIcons.SORT_ASCENDING
            else:
                self._lista_header_text.value = t("manage.dual.original_playlist")
                self._lista_header_icon.value = PIcons.LIST_BULLETS
                self._preview_header_text.value = t("manage.dual.active_division_preview")
                self._preview_header_icon.value = PIcons.EYE
        except Exception:
            pass
        try:
            if hasattr(self._mode_seg, 'selected'):
                self._mode_seg.selected = [mode]
            else:
                self._mode_seg.value = mode
        except Exception:
            pass
        # Row persistente con ambos paneles — solo cambia visible (preserva ListView virtualizado)
        try:
            if not is_dual:
                # modo lista única
                self._dual_row.visible = True  # Row siempre visible, hijos controlan
                self._lista_panel.visible = True
                self._preview_panel.visible = False
                # _list_area siempre contiene _dual_row, no hay reparent
            else:
                if mode == "lista":
                    self._lista_panel.visible = True
                    self._preview_panel.visible = False
                elif mode == "preview":
                    self._lista_panel.visible = False
                    self._preview_panel.visible = True
                else:  # doble
                    self._lista_panel.visible = True
                    self._preview_panel.visible = True
                self._dual_row.visible = True
            # asegura _list_area contenido estable (evita duplicar controles)
            if getattr(self._list_area, "content", None) is not self._dual_row:
                self._list_area.content = self._dual_row
        except Exception:
            pass
        try:
            self._sync_preview(s, do_update=False)
        except Exception:
            pass
        try:
            self._sync_skeleton_count()
        except Exception:
            pass

    def _sync_preview(self, s, *, do_update: bool = True) -> None:
        """Preview readonly: SOURCE|RESULT (§25) cuando hay transformación, si no selected_in_scope."""
        try:
            # En modo Lista el panel está oculto: no construir ni actualizar
            # controles que el usuario no puede ver.
            preview_panel = getattr(self, "_preview_panel", None)
            if preview_panel is None or not preview_panel.visible:
                self._preview_sig = None
                if self._preview_list_view.controls:
                    self._preview_list_view.controls.clear()
                return

            is_dual = bool(getattr(s, 'show_dual', False) or getattr(s, 'dual_mode', 'lista') in ("doble", "preview"))
            has_transform = bool(getattr(s, 'segments', {})) or bool(getattr(s, 'show_dual', False))
            # Si hay transformación (organizar/dividir), preview es RESULT (display_tracks con segmento activo)
            if is_dual or has_transform:
                preview_tracks = s.display_tracks
                label_suffix = tn(
                    "manage.preview.in_result_one",
                    "manage.preview.in_result_other",
                    len(preview_tracks),
                )
            else:
                preview_tracks = s.selected_in_scope("visible") if hasattr(s, 'selected_in_scope') else [t for t in s.tracks if t.selected]
                label_suffix = tn(
                    "manage.preview.selected_one",
                    "manage.preview.selected_other",
                    len(preview_tracks),
                )
            if self._preview_count.value != label_suffix:
                self._preview_count.value = label_suffix

            if not preview_tracks:
                self._preview_view_wrap.visible = False
                self._preview_empty_wrap.visible = True
                self._preview_sig = None
                if self._preview_list_view.controls:
                    self._preview_list_view.controls.clear()
                return

            self._preview_empty_wrap.visible = False
            self._preview_view_wrap.visible = True

            # Firma de lo que pinta la fila: evita reconstruir el preview en
            # cambios de selección, auth, progreso o telemetría.
            signature = tuple(
                (t.id, t.name, t.artist, t.album, t.duration, t.img_url, t.source_url)
                for t in preview_tracks
            )
            if signature == self._preview_sig:
                return

            self._preview_list_view.controls = [
                build_preview_row(tr, i) for i, tr in enumerate(preview_tracks, 1)
            ]
            self._preview_sig = signature
            if do_update:
                self._preview_list_view.update()

            # mantener skeleton oculto cuando hay contenido (shimmer lo muestra temporalmente)
            if hasattr(self, '_preview_skeleton_wrap') and self._preview_skeleton_wrap.visible:
                self._preview_skeleton_wrap.visible = False
        except Exception:
            pass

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
        self._layout = LayoutController(self)

        self._build_sidebar()
        self._build_content()

        self._build_nav_rail()
        self._build_modules_and_root()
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
                self._sync_skeleton_count()
                self._sync_dual_view(self.state)
            except Exception:
                pass
            self.page.update()
        page.on_resize = _on_resize

        def _on_platform_brightness_change(_e=None):
            if settings_store.get_theme() != "system":
                return
            from ui.theme.tokens import reload_theme_live
            reload_theme_live(self.page, "system")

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

        page.run_task(_initial_sync)

    @property
    def auth_manager(self):
        return self._auth_manager

    @auth_manager.setter
    def auth_manager(self, value) -> None:
        self._auth_manager = value
        self._inject_config_dependencies()

    def _open_wizard_for_platform(self, platform: Optional[str] = None) -> None:
        am = getattr(self, "_auth_manager", None)
        if am is None:
            self.state.log(t("manage.auth.log_wizard_unavailable"))
            self._snack(t("manage.auth.wizard_unavailable"), error=True)
            return
        if platform:
            am.open_wizard(platform)
        else:
            am.open_wizard()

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

    def _mount_home_view(self) -> None:
        """Construye HomeView (Inicio 3.1) y lo registra en ``HOME_MODULE_IDX``."""
        panels = getattr(self, "_module_panels", None)
        stack = getattr(self, "_module_stack", None)
        if panels is None or stack is None:
            return
        home = HomeView(
            self.page,
            self.state,
            library_state=getattr(self, "library_state", None),
            player_bar=getattr(self, "player_bar", None),
            on_navigate=lambda idx: self._select_module(idx) if hasattr(self, "_select_module") else None,
            on_open_playlist=self._open_playlist_from_home,
            on_open_album=self._navigate_to_album,
            on_open_artist=self._navigate_to_artist,
            on_open_wizard=self._open_wizard_for_platform,
            on_new_sync=self._open_new_sync_from_home,
            on_import_favorites=self._open_import_favorites_from_home,
            on_create_playlist=self._open_create_playlist_from_home,
        )
        home.visible = False
        self._panel_inicio = home
        if len(panels) > HOME_MODULE_IDX:
            panels[HOME_MODULE_IDX] = home
        else:
            panels.append(home)
        if getattr(self, "_current_module", 0) == HOME_MODULE_IDX:
            home.visible = True
            stack.controls = [home]
        self._mount_search_view()
        self._mount_music_views()
        if (
            self.on_show_welcome is not None
            and getattr(self, "_current_module", 0) == 0
            and self.state.load_state == LoadState.IDLE
            and not self.state.tracks
            and hasattr(self, "_select_module")
        ):
            self._select_module(HOME_MODULE_IDX)

    def _mount_music_views(self) -> None:
        from ui.views.flow_view import FlowView
        from ui.views.insights_view import InsightsView
        from ui.views.sync_view import SyncView

        def listening():
            self._select_module(LISTENING_MODULE_IDX)

        def statistics():
            self._module_panels[STATISTICS_MODULE_IDX].select_statistics("listening")
            self._select_module(STATISTICS_MODULE_IDX)

        def insights(mode):
            return InsightsView(
                self.page, self.state, mode=mode, player_bar=self.player_bar, file_picker=self._file_picker,
                on_listening=listening, on_statistics=statistics,
            )

        self._panel_flow = FlowView(
            self.page, self.state, player_bar=self.player_bar,
            on_add=self._on_row_add_to_playlist,
            on_artist=self._navigate_to_artist, on_album=self._navigate_to_album,
            on_listening=listening, on_statistics=statistics,
            file_picker=self._file_picker,
            on_identity_changed=self._on_profile_identity_changed,
        )
        self._panel_sync = SyncView(
            self.page, self.state, library_state=getattr(self, "library_state", None),
            on_activity=lambda: self._select_module(ACTIVITY_MODULE_IDX),
            on_downloads=lambda: self._select_module(2),
        )
        for idx, panel in (
            (FLOW_MODULE_IDX, self._panel_flow),
            (LISTENING_MODULE_IDX, insights("listening")),
            (STATISTICS_MODULE_IDX, insights("statistics")),
            (SYNC_MODULE_IDX, self._panel_sync),
            (ACTIVITY_MODULE_IDX, insights("activity")),
        ):
            panel.visible = self._current_module == idx
            self._module_panels[idx:idx + 1] = [panel]

    def _follow_playlist(self, summary) -> None:
        self._select_module(SYNC_MODULE_IDX)
        self._panel_sync.open_new(summary)

    def _on_profile_identity_changed(self) -> None:
        refresh_rail_prof = getattr(self, "_refresh_rail_profile", None)
        if callable(refresh_rail_prof):
            try:
                refresh_rail_prof(update=True)
            except Exception:
                pass
        ms = getattr(self, "_mobile_shell", None)
        if ms is not None and hasattr(ms, "refresh_profile_avatar"):
            try:
                ms.refresh_profile_avatar()
                safe_update(ms.header)
            except Exception:
                pass
        home = getattr(self, "_panel_inicio", None) or getattr(self, "_panel_home", None)
        if home is not None and hasattr(home, "refresh"):
            try:
                home.refresh()
            except Exception:
                pass

    def _open_profile_dialog(self) -> None:
        picker = getattr(self, "_file_picker", None)
        on_identity_changed = self._on_profile_identity_changed

        flow_panel = getattr(self, "_panel_flow", None)
        if flow_panel is not None and hasattr(flow_panel, "open_profile_dialog"):
            flow_panel.open_profile_dialog(
                picker=picker,
                on_identity_changed=on_identity_changed,
            )
            return

        async def _open() -> None:
            from ui.dialogs.flow_profile_dialog import show_flow_profile_dialog

            insights = self.state.insights
            playlists = (
                await asyncio.to_thread(insights.flow_profile_playlists)
                if hasattr(insights, "flow_profile_playlists")
                else []
            )
            show_flow_profile_dialog(
                self.page,
                insights,
                on_changed=None,
                playlists=playlists,
                picker=picker,
                on_identity_changed=on_identity_changed,
            )

        self.page.run_task(_open)

    def _mount_search_view(self) -> None:
        """Construye SearchView (Buscar 3.11) y lo registra en ``SEARCH_MODULE_IDX``."""
        panels = getattr(self, "_module_panels", None)
        stack = getattr(self, "_module_stack", None)
        if panels is None or stack is None:
            return
        from ui.views.search_view import SearchView

        def _load_in_gestion(tracks: list[Track], title: str, platform: str) -> None:
            cat = getattr(self, "_catalog", None)
            if cat is not None and hasattr(cat, "_load_catalog_tracks_into_gestion"):
                cat._load_catalog_tracks_into_gestion(tracks, title, platform=platform)
            if hasattr(self, "_select_module"):
                self._select_module(0)

        search = SearchView(
            self.page,
            self.state,
            library_state=getattr(self, "library_state", None),
            player_bar=getattr(self, "player_bar", None),
            on_load_in_gestion=_load_in_gestion,
            on_open_downloads=lambda: self._select_module(2) if hasattr(self, "_select_module") else None,
        )
        search.visible = False
        self._panel_buscar = search
        # Vista flotante contextual de Artista/Álbum: se muestra sobre el módulo
        # activo sin mover la selección del rail/barra inferior.
        entity_view = SearchView(
            self.page,
            self.state,
            library_state=getattr(self, "library_state", None),
            player_bar=getattr(self, "player_bar", None),
            on_load_in_gestion=_load_in_gestion,
            on_open_downloads=lambda: self._select_module(2) if hasattr(self, "_select_module") else None,
            on_close_overlay=self._close_entity_overlay,
        )
        entity_view.visible = False
        self._entity_view = entity_view
        pb = getattr(self, "player_bar", None)
        if pb is not None:
            pb._on_view_artist = self._navigate_to_artist
            pb._on_view_album = self._navigate_to_album
        if len(panels) > SEARCH_MODULE_IDX:
            panels[SEARCH_MODULE_IDX] = search
        else:
            panels.append(search)
        if getattr(self, "_current_module", 0) == SEARCH_MODULE_IDX:
            search.visible = True
            stack.controls = [search]

    def _close_entity_overlay(self) -> None:
        ev = getattr(self, "_entity_view", None)
        stack = getattr(self, "_module_stack", None)
        changed = False
        if ev is not None and ev.visible:
            ev.visible = False
            changed = True
        if stack is not None and ev is not None and ev in stack.controls:
            stack.controls.remove(ev)
            changed = True
        if changed:
            if not safe_update(stack):
                safe_update(ev)

    def _open_entity_target(self) -> Any:
        """Devuelve la vista destino sin mover el rail: Buscar si ya estás ahí, o el overlay contextual."""
        if getattr(self, "_current_module", 0) == SEARCH_MODULE_IDX:
            self._close_entity_overlay()
            return getattr(self, "_panel_buscar", None)
        ev = getattr(self, "_entity_view", None)
        if ev is not None:
            stack = getattr(self, "_module_stack", None)
            mounted_now = False
            if stack is not None and ev not in stack.controls:
                stack.controls.append(ev)
                mounted_now = True
            if not ev.visible or mounted_now:
                ev.visible = True
                if not safe_update(stack):
                    safe_update(ev)
            return ev
        return getattr(self, "_panel_buscar", None)

    def _navigate_to_artist(self, artist_name: str, platform: str = "") -> None:
        """Cierra la escena si está abierta y muestra el perfil del artista sin mover el rail."""
        pb = getattr(self, "player_bar", None)
        scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
        if scene is not None and getattr(scene, "is_open", False):
            try:
                scene.close()
            except Exception:
                pass
        target = self._open_entity_target()
        if target is not None and hasattr(target, "open_artist_by_name"):
            target.open_artist_by_name(artist_name, platform)

    def _navigate_to_album(self, album_name: str, artist_name: str = "", platform: str = "") -> None:
        """Cierra la escena si está abierta y muestra el álbum sin mover el rail."""
        pb = getattr(self, "player_bar", None)
        scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
        if scene is not None and getattr(scene, "is_open", False):
            try:
                scene.close()
            except Exception:
                pass
        target = self._open_entity_target()
        if target is not None and hasattr(target, "open_album_by_name"):
            target.open_album_by_name(album_name, artist_name, platform)

    def _open_playlist_from_home(self, summary) -> None:
        """Abre una playlist reciente desde Inicio saltando a Biblioteca."""
        if hasattr(self, "_select_module"):
            self._select_module(1)
        lib_panel = getattr(self, "_panel_biblioteca", None)
        opener = getattr(lib_panel, "_on_open_playlist", None) if lib_panel is not None else None
        if callable(opener) and summary is not None:
            opener(summary)

    def _open_new_sync_from_home(self) -> None:
        """Abre directamente el diálogo de nueva sincronización desde Inicio."""
        from ui.dialogs.sync_link import open_link_dialog

        runner = getattr(self.state, "playlist_sync", None)
        if runner is None:
            return
        panel_sync = getattr(self, "_panel_sync", None)
        refresh = panel_sync.refresh if panel_sync is not None and hasattr(panel_sync, "refresh") else (lambda: None)
        self.page.run_task(
            open_link_dialog,
            self.page,
            runner,
            getattr(self, "library_state", None),
            refresh,
            None,
            getattr(self, "_file_picker", None),
        )

    def _open_import_favorites_from_home(self) -> None:
        """Abre directamente la importación de favoritos desde Inicio."""
        from ui.dialogs.favorite_import import show_favorite_import

        show_favorite_import(
            self.page,
            getattr(self, "_file_picker", None),
            getattr(self.state, "service", None),
        )

    def _open_create_playlist_from_home(self) -> None:
        """Abre directamente el diálogo de crear playlist desde Inicio."""
        from ui.dialogs.create_playlist_dialog import show_create_playlist_dialog

        def _on_created(platform: str, _pid: str) -> None:
            lib_panel = getattr(self, "_panel_biblioteca", None)
            cb = getattr(lib_panel, "_on_created_playlist", None) if lib_panel is not None else None
            if callable(cb):
                cb(platform, _pid)

        show_create_playlist_dialog(
            self.page,
            service=getattr(self.state, "service", None),
            library_state=getattr(self, "library_state", None),
            default_platform=LOCAL_LIBRARY_LABEL,
            picker=getattr(self, "_file_picker", None),
            on_created=_on_created,
        )

    def _setup_keyboard_and_regions(self) -> None:
        """Configura foco por regiones (2+2 px a 0 ms) y atajos globales."""
        self._focus_regions = RegionFocusController()
        rail_order = tuple(MODULES)

        def _rail_default_idx() -> int:
            cur = getattr(self, "_current_module", 0)
            return rail_order.index(cur) if cur in rail_order else 0

        def _activate_rail(v_idx: int) -> None:
            if 0 <= v_idx < len(rail_order) and hasattr(self, "_select_module"):
                self._select_module(rail_order[v_idx])

        def _active_track_list_view():
            lista_vis = getattr(getattr(self, "_lista_panel", None), "visible", True)
            preview_vis = getattr(getattr(self, "_preview_panel", None), "visible", False)
            if not lista_vis and preview_vis:
                return getattr(self, "_preview_list_view", None)
            return getattr(self, "_list_view", None)

        def _focus_track_row(idx: int | None) -> None:
            lv = _active_track_list_view()
            controls = list(getattr(lv, "controls", ())) if lv is not None else []
            prev = getattr(self, "_focused_track_idx", None)
            prev_lv = getattr(self, "_focused_track_lv", None)
            if prev_lv is not None and prev_lv is not lv and prev is not None:
                prev_controls = list(getattr(prev_lv, "controls", ()))
                if 0 <= prev < len(prev_controls):
                    apply_region_focus(
                        prev_controls[prev],
                        False,
                        base_color=ft.Colors.TRANSPARENT,
                        base_width=1.0,
                        ring_color=ACCENT,
                        inset=True,
                        update=True,
                    )
            self._focused_track_idx = idx
            self._focused_track_lv = lv
            for target_idx in {prev, idx}:
                if target_idx is None or not (0 <= target_idx < len(controls)):
                    continue
                row = controls[target_idx]
                focused = target_idx == idx
                apply_region_focus(
                    row,
                    focused,
                    base_color=ft.Colors.TRANSPARENT,
                    base_width=1.0,
                    ring_color=ACCENT,
                    inset=True,
                    update=True,
                )

        def _toggle_track_at(idx: int) -> None:
            tracks = self.state.display_tracks
            if 0 <= idx < len(tracks):
                self.state.toggle_track(tracks[idx].id)

        def _focus_queue_row(idx: int | None) -> None:
            pq = getattr(self, "player_queue", None)
            lv = getattr(pq, "_list_view", None) if pq is not None else None
            controls = list(getattr(lv, "controls", ())) if lv is not None else []
            prev = getattr(self, "_focused_queue_idx", None)
            self._focused_queue_idx = idx
            for target_idx in {prev, idx}:
                if target_idx is None or not (0 <= target_idx < len(controls)):
                    continue
                row = controls[target_idx]
                if not isinstance(row, ft.Container):
                    continue
                apply_region_focus(
                    row,
                    target_idx == idx,
                    base_color=BORDER_ROW,
                    base_width=0.6,
                    ring_color=ACCENT,
                    inset=True,
                    update=True,
                )

        self._focus_regions.register(
            FocusRegion(
                name="rail",
                item_count=lambda: len(getattr(self, "_rail_item_refs", ())),
                on_focus=lambda idx: (
                    self._set_rail_focus(idx, update=True)
                    if hasattr(self, "_set_rail_focus")
                    else None
                ),
                on_activate=_activate_rail,
                is_active=lambda: bool(getattr(self, "_rail_item_refs", None)),
                default_index=_rail_default_idx,
                wrap=True,
            )
        )
        self._focus_regions.register(
            FocusRegion(
                name="tracks",
                item_count=lambda: len(getattr(_active_track_list_view(), "controls", ())),
                on_focus=_focus_track_row,
                on_select=_toggle_track_at,
                on_activate=_toggle_track_at,
                on_select_all=lambda: self.state.toggle_select_all_scope("visible"),
                is_active=lambda: (
                    getattr(self, "_current_module", 0) == 0
                    and bool(getattr(_active_track_list_view(), "controls", ()))
                ),
            )
        )
        self._focus_regions.register(
            FocusRegion(
                name="queue",
                item_count=lambda: len(
                    getattr(getattr(getattr(self, "player_bar", None), "queue", None), "tracks", ())
                ),
                on_focus=_focus_queue_row,
                on_activate=lambda idx: (
                    self.player_bar.select_queue_index(idx)
                    if getattr(self, "player_bar", None) is not None
                    else None
                ),
                on_delete=lambda idx: (
                    self.player_bar.remove_queue_index(idx)
                    if getattr(self, "player_bar", None) is not None
                    else None
                ),
                is_active=lambda: bool(
                    getattr(getattr(self, "player_queue", None), "is_open", False)
                ),
            )
        )

        def _focus_search() -> None:
            mod = getattr(self, "_current_module", 0)
            target = None
            if mod == 1:
                lib = getattr(self, "_panel_biblioteca", None)
                detail = getattr(lib, "_detail", None) if lib is not None else None
                src = detail if detail is not None else lib
                target = getattr(src, "_search_field", None) or getattr(src, "_search_input", None)
            elif mod == 0 and getattr(self.state, "tracks", None):
                target = getattr(self, "_search_field", None)
            else:
                if mod != SEARCH_MODULE_IDX and hasattr(self, "_select_module"):
                    self._select_module(SEARCH_MODULE_IDX)
                sv = getattr(self, "_panel_buscar", None)
                target = getattr(sv, "_search_field", None) if sv is not None else None
            if target is not None and hasattr(target, "focus"):
                try:
                    import inspect as _inspect

                    if _inspect.iscoroutinefunction(target.focus):
                        self.page.run_task(target.focus)
                    else:
                        target.focus()
                except Exception:
                    pass

        def _close_overlay() -> None:
            from ui.components.context_menu import dismiss_context_menu

            if dismiss_context_menu(self.page):
                return
            overlay = list(getattr(self.page, "overlay", []) or [])
            active_meta = getattr(self.page, "_metadata_editor_active", None)
            if active_meta is not None and active_meta not in overlay:
                overlay.append(active_meta)
            for ctrl in reversed(overlay):
                if isinstance(ctrl, ft.AlertDialog) and bool(getattr(ctrl, "open", False)):
                    req_close = getattr(ctrl, "_on_request_close", None)
                    if callable(req_close):
                        req_close()
                        return
            pb = getattr(self, "player_bar", None)
            scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
            if scene is not None and (
                getattr(scene, "is_open", False) or getattr(scene, "visible", False)
            ):
                close_scene = getattr(pb, "close_now_playing_scene", None)
                if callable(close_scene):
                    close_scene()
                    return
            pq = getattr(self, "player_queue", None)
            if pq is not None and getattr(pq, "is_open", False):
                pq.set_open(False)
                return
            mod = getattr(self, "_current_module", 0)
            if mod == 1:
                lib = getattr(self, "_panel_biblioteca", None)
                detail = getattr(lib, "_detail", None) if lib is not None else None
                src = detail if detail is not None else lib
                if src is not None and str(getattr(src, "_search_query", "") or "").strip():
                    clear_fn = getattr(src, "_clear_search", None) or getattr(src, "clear_search", None)
                    if callable(clear_fn):
                        clear_fn()
                        return
            elif mod == 0:
                sf = getattr(self, "_search_field", None)
                if sf is not None and str(getattr(sf, "value", "") or "").strip():
                    sf.value = ""
                    try:
                        sf.update()
                    except Exception:
                        pass
                    from types import SimpleNamespace as _SimpleNamespace

                    evt = _SimpleNamespace(control=sf)
                    if hasattr(self.page, "run_task"):
                        self.page.run_task(self._on_search_change, evt)
                    else:
                        try:
                            asyncio.get_running_loop().create_task(self._on_search_change(evt))
                        except RuntimeError:
                            self.state.apply_search("")
                    return
            self._focus_regions.clear_focus()

        def _toggle_play() -> None:
            pb = getattr(self, "player_bar", None)
            if pb is None:
                return
            fn = getattr(pb, "toggle_play_pause", None) or getattr(pb, "_on_play_pause_click", None)
            if callable(fn):
                fn()

        def _on_keyboard_event(e: ft.KeyboardEvent) -> None:
            in_input = is_editable_control(getattr(e, "control", None))
            key_norm = normalize_key(getattr(e, "key", ""))
            if (
                bool(getattr(e, "ctrl", False))
                and not bool(getattr(e, "alt", False))
                and not bool(getattr(e, "meta", False))
                and key_norm in {"1", "2", "3", "4", "5", "6"}
                and hasattr(self, "_select_module")
            ):
                target_idx = MODULE_SHORTCUTS[int(key_norm) - 1]
                self._select_module(target_idx)
                return
            if self._focus_regions.handle_event(e, in_text_input=in_input):
                return
            pb = getattr(self, "player_bar", None)
            pq = getattr(self, "player_queue", None)
            handlers = {
                "close_overlay": _close_overlay,
                "play_pause": _toggle_play,
                "focus_search": _focus_search,
                "toggle_queue": pq.toggle if pq is not None else lambda: None,
                "mute": (getattr(pb, "_on_mute_click", None) or (lambda: None)),
                "prev_track": (getattr(pb, "_on_prev_click", None) or (lambda: None)),
                "next_track": (getattr(pb, "_on_next_click", None) or (lambda: None)),
                "toggle_rail": getattr(self, "_toggle_rail", lambda: None),
                "open_feedback": self.open_feedback,
            }
            dispatch_key_event(e, handlers, in_text_input=in_input)

        self._on_keyboard_event = _on_keyboard_event
        self.page.on_keyboard_event = _on_keyboard_event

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

    async def _refresh_auth_live(self, platform: str) -> None:
        am = getattr(self, "auth_manager", None)
        if not am:
            return
        results = await am.check_sessions([platform])
        am.ingest_preflight_results(results)

    async def _on_auth_probe(self, platform: str) -> None:
        am = getattr(self, "auth_manager", None)
        if not am:
            return
        self.state.log(t("manage.auth.log_revalidating", platform=platform))
        self.page.update()
        results = await am.check_sessions([platform])
        am.ingest_preflight_results(results)
        for r in results:
            if r.platform != platform:
                continue
            if not r.ok:
                self.state.log(t("manage.auth.log_validation_failed", platform=platform, error=r.error[:400]))
                if r.expired:
                    am.open_wizard(platform)
                else:
                    self._snack(t("manage.auth.session_not_confirmed", error=r.error[:180]))
            else:
                self.state.log(t("manage.auth.log_validated", platform=platform))
                self._snack(t("manage.auth.session_valid", platform=platform))
            break

    def _on_open_wizard(self, _e: ft.ControlEvent) -> None:
        am = getattr(self, "auth_manager", None)
        if not am:
            self.state.log(t("manage.auth.log_wizard_unavailable"))
            return
        am.open_wizard()

    def _on_sign_out_click(self, e: ft.ControlEvent) -> None:
        """Menú rápido para cerrar sesión en una plataforma o en todas desde Gestión."""
        from ui.components.context_menu import ContextMenuAction, show_context_menu

        active = [
            p for p in AppState.PLATFORMS
            if getattr(self.state, "auth_session_ok", {}).get(p)
        ]
        targets = active or list(AppState.PLATFORMS)
        actions = [
            ContextMenuAction(
                t("manage.sidebar.sign_out_platform", platform=plat),
                icon=PIcons.LOCK,
                danger=True,
                on_click=lambda p=plat: self._sign_out_platforms([p]),
            )
            for plat in targets
        ]
        if len(targets) > 1:
            actions.append(
                ContextMenuAction(
                    t("manage.sidebar.sign_out_all"),
                    icon=PIcons.TRASH,
                    danger=True,
                    on_click=lambda: self._sign_out_platforms(list(AppState.PLATFORMS)),
                )
            )
        gx, gy = None, None
        pos = getattr(e, "global_position", None)
        if pos is not None:
            gx, gy = getattr(pos, "x", None), getattr(pos, "y", None)
        show_context_menu(self.page, actions, x=gx, y=gy)

    def _sign_out_platforms(self, platforms: list[str]) -> None:
        """Desconecta y borra credenciales locales de las plataformas indicadas."""
        async def _run() -> None:
            from services import browser_session
            from services.authentication import clear_platform_credentials

            def _clear_sync() -> None:
                for p in platforms:
                    clear_platform_credentials(p)
                browser_session.clear_cache()

            await asyncio.to_thread(_clear_sync)
            svc = getattr(self.state, "service", None)
            clients = getattr(svc, "_clients", None) if svc is not None else None
            for p in platforms:
                if hasattr(self.state, "auth_session_ok"):
                    self.state.auth_session_ok[p] = False
                if isinstance(clients, dict) and p in clients:
                    cl = clients[p]
                    for attr in ("_ytm", "_sp_login", "_apple_headers", "_apple_token"):
                        if hasattr(cl, attr):
                            setattr(cl, attr, None)
            if len(platforms) == 1:
                self._snack(t("manage.sidebar.signed_out_one", platform=platforms[0]))
            else:
                self._snack(t("manage.sidebar.signed_out_all"))
            try:
                self._refresh_playlist_picker(self.state.source)
            except Exception:
                pass
            try:
                self.state.notify()
            except Exception:
                pass

        self.page.run_task(_run)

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
            dl.set_ui_suspended(want)
        if not want and getattr(self, "_gestion_dirty", False) and getattr(self, "_current_module", 0) == 0:
            self._on_state_changed()

    def _on_state_changed(self) -> None:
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
        if getattr(self, "_ui_suspended", False):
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
            self._playlist_section.update()
            self._playlist_divider.update()
        _hint_map = {
            "Archivo Local": t("manage.empty.hint_local_file"),
            "Pegar Texto": t("manage.empty.hint_paste_text"),
        }
        default_hint = (
            t("manage.empty.hint_url_mode")
            if getattr(self, "_url_mode", False)
            else t("manage.empty.subtitle")
        )
        new_hint = _hint_map.get(s.source, default_hint)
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

    def _sync_auth_icons(self, s) -> bool:
        for plat, ic in (("YouTube Music", self._auth_yt), ("Apple Music", self._auth_am), ("Spotify", self._auth_sp)):
            ok = s.auth_session_ok.get(plat)
            # None = preflight sin ejecutar todavía: gris, no verde.
            col = SUCCESS if ok else (DECOR_LINE if ok is None else ERROR_COL)
            if hasattr(ic, "content") and hasattr(ic.content, "color"):
                ic.content.color = col
            else:
                ic.icon_color = col
            hint = s.auth_session_hint.get(plat) or ""
            base = t("manage.auth.icon_base", platform=plat)
            state_txt = (
                t("manage.auth.state_ok")
                if ok
                else (t("manage.auth.state_unverified") if ok is None else t("manage.auth.state_failed"))
            )
            ic.tooltip = f"{base} \u00b7 {hint}" if hint else f"{base} \u00b7 {state_txt}"
        # El destino se selecciona y valida con preflight en vivo dentro del diálogo
        # de transferencia (Bloques 2.1 y 2.9), sin bloqueo permanente en el sidebar.
        self._dest_session_warn.visible = False
        self._dest_session_warn.value = ""
        if s.source in AppState.PLATFORMS:
            src_ok = s.auth_session_ok.get(s.source)
            self._status_badge.value = (
                t("manage.auth.badge_ok", source=s.source)
                if src_ok is True
                else (
                    t("manage.auth.badge_pending", source=s.source)
                    if src_ok is None
                    else t("manage.auth.badge_no_session", source=s.source)
                )
            )
            self._status_badge.color = SUCCESS if src_ok is True else (TEXT_MUTED if src_ok is None else WARNING)
        else:
            from ui.shell.sidebar import _source_label

            self._status_badge.value = t("manage.auth.badge_pending", source=_source_label(s.source))
            self._status_badge.color = TEXT_MUTED
        self._select_all_chk.value = s.select_all
        return True

    def _sync_list_state(self, s, is_loading: bool, is_ready: bool, is_error: bool, is_idle: bool) -> None:
        if is_loading and getattr(self, "_catalog_open", False):
            self._catalog_open = False
        self._empty_state.visible = is_idle
        self._skeleton_view_wrap.visible = is_loading
        self._list_view_wrap.visible = is_ready and not is_error
        self._error_state.visible = is_error
        catalog_open = bool(getattr(self, "_catalog_open", False))
        show_table_chrome = is_ready and len(s.tracks) > 0 and not catalog_open
        if hasattr(self, "_col_headers"):
            self._col_headers.visible = show_table_chrome
        if hasattr(self, "_contextual_bar"):
            self._contextual_bar.visible = show_table_chrome
        if hasattr(self, "_list_area"):
            self._list_area.visible = not catalog_open
        if hasattr(self, "_catalog_panel"):
            self._catalog_panel.visible = catalog_open
        if is_error:
            self._error_text.value = s.load_error
        if is_ready:
            self._stop_skeleton_pulse()
            # SOURCE|RESULT: izq = base original cuando hay transformación, si no display (lista única)
            is_dual = bool(getattr(s, 'show_dual', False) or getattr(s, 'dual_mode', 'lista') in ("doble", "preview"))
            if is_dual and getattr(s, 'source_tracks', None) and len(s.source_tracks) > 0:
                # izquierda = SOURCE intacta (§25) — muestra base sin filtro de segmento
                self._sync_list_view(s.source_tracks)
            else:
                self._sync_list_view(s.display_tracks)
        has_tracks = len(s.tracks) > 0
        self._organize_btn.disabled = not has_tracks
        self._split_btn.disabled = not has_tracks
        # compat: _segment_dd siempre oculto (movido junto a Vista)
        self._segment_dd.visible = False
        # selector División activa — Outlined + Popup dinámico junto a Vista
        try:
            if s.segments:
                self._refresh_division_popup()
                self._edit_division_btn.visible = True
            else:
                self._division_popup.visible = False
                self._division_col.visible = False
                self._edit_division_btn.visible = False
            self._partition_btn.visible = False
        except Exception:
            pass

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
        ejec = len(s.transfer_error_tracks)
        porcentaje = int(frac * 100)
        if s.transfer_state == TransferState.DONE:
            self._content_prog_label.value = t("manage.progress.completed", pct=porcentaje)
            self._content_prog_label.color = _accent_ok
            self._content_eta_label.value = ""
            self._content_progress.border = ft.Border.all(0.9, _accent_ok)
            if not self._completion_snack_shown:
                self._completion_snack_shown = True
                fail_n = fallidas + rechazadas + ejec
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
        try:
            TransferReportDialog(self.page, s, report).show()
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
            self._telemetry.update_postmortem(
                list(getattr(s, "failed_tracks", []))
                + list(getattr(s, "api_rejected_tracks", []))
                + list(getattr(s, "transfer_error_tracks", [])),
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


    def _on_reorder_track(self, e) -> None:
        """Reordena pistas en Gestión mediante arrastrar y soltar."""
        if str(getattr(self.state, "search_query", "") or "").strip():
            return
        old_idx = getattr(e, "old_index", None)
        new_idx = getattr(e, "new_index", None)
        if old_idx is None or new_idx is None:
            return
        tracks = self.state.visible_tracks()
        if not (0 <= int(old_idx) < len(tracks) and 0 <= int(new_idx) < len(tracks)):
            return
        if int(old_idx) == int(new_idx):
            return
        self.state.move_track_to_position(tracks[int(old_idx)].id, int(new_idx) + 1)

    def _sync_list_view(self, tracks: list[Track]) -> None:
        lv = self._list_view
        download_busy = self.state.download_state == TransferState.RUNNING
        done_by_id = {
            d.get("id"): d
            for d in getattr(self.state, "download_done", [])
            if isinstance(d, dict) and d.get("id")
        }
        if self._auto_play_download_ids and not download_busy:
            for tid in list(self._auto_play_download_ids):
                entry = done_by_id.get(tid)
                if entry and entry.get("path"):
                    self._auto_play_download_ids.discard(tid)
                    tr = next((t for t in self.state.tracks if t.id == tid), None)
                    if hasattr(self, "player_bar") and self.player_bar is not None:
                        self.player_bar.play_file(str(entry["path"]), tr)
            if self.state.download_state in (TransferState.DONE, TransferState.ERROR):
                self._auto_play_download_ids.clear()

        # compara orden además de conjunto para detectar reorden (SOURCE vs RESULT §25)
        existing_order = [c.track.id for c in lv.controls if hasattr(c, "track")]
        incoming_order = [t.id for t in tracks]
        if existing_order != incoming_order:
            # Si es solo un reordenamiento de las mismas pistas, reutilizar las filas en sitio
            # (sin shimmer ni reconstrucción completa al arrastrar o cambiar el número).
            if (
                existing_order
                and len(existing_order) == len(incoming_order)
                and sorted(existing_order) == sorted(incoming_order)
            ):
                buckets: dict[str, list[SongRow]] = {}
                for row in lv.controls:
                    if hasattr(row, "track"):
                        buckets.setdefault(row.track.id, []).append(row)
                reordered: list[SongRow] = []
                for i, track in enumerate(tracks, 1):
                    pool = buckets.get(track.id)
                    if not pool:
                        reordered = []
                        break
                    row = pool.pop(0)
                    if hasattr(row, "set_index"):
                        row.set_index(i)
                    row.refresh(
                        track,
                        notify=False,
                        download_busy=download_busy,
                        download_done=(track.id in done_by_id),
                    )
                    reordered.append(row)
                if len(reordered) == len(tracks):
                    lv.controls[:] = reordered
                    try:
                        lv.update()
                    except Exception:
                        pass
                    return
            # shimmer entre recargas organizar/dividir (reemplaza opacity, mantiene zoom)
            try:
                if existing_order:  # no en primera carga vacía
                    self._trigger_shimmer_reload(duration_ms=280)
            except Exception:
                pass
            lv.controls.clear()
            show_album = not getattr(getattr(self, "player_queue", None), "is_open", False)
            stream_enabled = bool(
                getattr(settings_store, "get_stream_without_download", lambda: True)()
            )
            has_pb = getattr(self, "player_bar", None) is not None
            from ui.mobile import is_compact as _is_compact_rows

            use_compact_rows = _is_compact_rows(self.page)
            if use_compact_rows:
                from ui.mobile.manage_mobile import CompactTrackRow
            for i, track in enumerate(tracks, 1):
                has_local = bool(track.source_path and os.path.isfile(track.source_path))
                can_play = has_pb and (has_local or (stream_enabled and is_streamable_track(track)))
                if use_compact_rows:
                    lv.controls.append(
                        CompactTrackRow(
                            track,
                            on_tap=lambda tr: self.state.toggle_track(tr.id),
                            on_toggle=lambda tr: self.state.toggle_track(tr.id),
                            on_menu=self._open_compact_track_menu,
                            draggable=True,
                        )
                    )
                else:
                    lv.controls.append(
                        SongRow(
                            track, i, self.state.toggle_track,
                            on_move=self.state.move_track_to_position,
                            on_download=self._on_row_download,
                            on_play=self._on_row_play if can_play else None,
                            on_play_next=self._on_row_play_next if can_play else None,
                            on_start_radio=self.player_bar.start_radio if has_pb else None,
                            on_add_to_queue=self._on_row_enqueue if can_play else None,
                            on_add_to_playlist=self._on_row_add_to_playlist,
                            download_busy=download_busy,
                            download_done=(track.id in done_by_id),
                            show_album=show_album,
                        )
                    )
            try:
                lv.update()
            except Exception:
                pass
            return

        # Mismo orden: refresca solo las filas cuyo contenido cambió. El zip
        # conserva la correspondencia incluso si la fuente trae IDs repetidos.
        changed: list[SongRow] = []
        for row, current in zip(lv.controls, tracks):
            if not hasattr(row, "refresh"):
                continue
            try:
                if row.refresh(
                    current,
                    notify=False,
                    download_busy=download_busy,
                    download_done=(current.id in done_by_id),
                ):
                    changed.append(row)
            except Exception:
                pass
        if not changed:
            return
        try:
            if len(changed) <= _ROW_UPDATE_BATCH_THRESHOLD:
                for row in changed:
                    row.update()
            else:
                # Un solo mensaje para transferencias/reordenamientos masivos.
                lv.update()
        except Exception:
            pass

    # ── EVENT HANDLERS ─────────────────────────────────────────────────

    def _open_compact_track_menu(self, track: Track, e=None) -> None:
        """Menú contextual (clic ⋮ o mantener pulsado) para filas compactas de Gestión."""
        from ui.components.context_menu import ContextMenuAction, show_context_menu

        has_pb = getattr(self, "player_bar", None) is not None
        can_play = has_pb and (
            bool(track.source_path and os.path.isfile(track.source_path))
            or is_streamable_track(track)
        )
        actions: list[ContextMenuAction] = []
        if can_play:
            actions.extend([
                ContextMenuAction(
                    t("playlist_detail.menu.play"),
                    icon=PIcons.PLAY,
                    on_click=lambda tr=track: self._on_row_play(tr),
                ),
                ContextMenuAction(
                    t("player.radio.start"),
                    icon=PIcons.BROADCAST,
                    on_click=lambda: self.player_bar.start_radio(track),
                ),
                ContextMenuAction(
                    t("playlist_detail.menu.play_next"),
                    icon=PIcons.QUEUE,
                    on_click=lambda tr=track: self._on_row_play_next(tr),
                ),
                ContextMenuAction(
                    t("playlist_detail.menu.enqueue"),
                    icon=PIcons.PLUS,
                    on_click=lambda tr=track: self._on_row_enqueue(tr),
                ),
            ])
        actions.extend([
            ContextMenuAction(
                t("search.menu.add_to_playlist"),
                icon=PIcons.BOOKS,
                on_click=lambda tr=track: self._on_row_add_to_playlist(tr),
                divider_before=bool(actions),
            ),
            ContextMenuAction(
                t("components.song_row.action_download"),
                icon=PIcons.DOWNLOAD_SIMPLE,
                on_click=lambda tr=track: self._on_row_download(tr.id),
            ),
        ])
        if str(getattr(track, "artist", "") or "").strip():
            actions.append(
                ContextMenuAction(
                    t("search.btn.view_artist"),
                    icon=PIcons.MUSIC_NOTES,
                    on_click=lambda a=track.artist, p=getattr(track, "platform", ""): self._navigate_to_artist(a, p),
                    divider_before=True,
                )
            )
        if str(getattr(track, "album", "") or "").strip():
            actions.append(
                ContextMenuAction(
                    t("search.btn.view_album"),
                    icon=PIcons.DISC,
                    on_click=lambda alb=track.album, a=track.artist, p=getattr(track, "platform", ""): self._navigate_to_album(alb, a, p),
                )
            )
        if not str(getattr(self.state, "search_query", "") or "").strip():
            vis = self.state.visible_tracks()
            pos = next((i for i, tr in enumerate(vis, 1) if tr.id == track.id), 0)
            if pos > 0 and len(vis) > 1:
                actions.extend([
                    ContextMenuAction(
                        t("components.song_row.action_move_up"),
                        icon=PIcons.ARROW_UP,
                        on_click=lambda tid=track.id, p=pos: self.state.move_track_to_position(tid, p - 1),
                        disabled=pos <= 1,
                        divider_before=True,
                    ),
                    ContextMenuAction(
                        t("components.song_row.action_move_down"),
                        icon=PIcons.ARROW_DOWN,
                        on_click=lambda tid=track.id, p=pos: self.state.move_track_to_position(tid, p + 1),
                        disabled=pos >= len(vis),
                    ),
                ])
        actions.append(
            ContextMenuAction(
                "Deseleccionar" if getattr(track, "selected", True) else "Seleccionar",
                icon=PIcons.CHECK,
                on_click=lambda tr=track: self.state.toggle_track(tr.id),
                divider_before=True,
            ),
        )
        pos = getattr(e, "global_position", None) if e is not None else None
        show_context_menu(
            self.page,
            actions,
            title=getattr(track, "name", "") or None,
            x=getattr(pos, "x", None),
            y=getattr(pos, "y", None),
        )

    def _on_row_play(self, track: Track) -> None:
        """Reproduce una fila de Gestión desde disco o por streaming sin descargar."""
        pb = getattr(self, "player_bar", None)
        if pb is None:
            return
        if getattr(pb, "autoplay", False):
            pb.play_single_track(track)
            return
        if track.source_path and os.path.isfile(track.source_path):
            pb.play_file(track.source_path, track)
            return
        if not is_streamable_track(track):
            notify(self.page, t("manage.player.local_unavailable"), kind="error")
            return
        if not hasattr(pb, "play_remote_track"):
            return

        async def _run() -> None:
            if bool(getattr(settings_store, "get_stream_without_download", lambda: True)()):
                notify(self.page, t("manage.player.resolving_audio", name=track.name))
            await pb.play_remote_track(track)

        try:
            self.page.run_task(_run)
        except Exception:
            try:
                asyncio.create_task(_run())
            except Exception as exc:  # noqa: BLE001
                notify(self.page, t("manage.player.play_error", error=exc), kind="error")

    def _on_row_play_next(self, track: Track) -> None:
        """Inserta una fila de Gestión como siguiente en la cola (local o streaming)."""
        pb = getattr(self, "player_bar", None)
        if pb is not None and hasattr(pb, "play_next"):
            if pb.play_next(track):
                notify(self.page, t("manage.player.next_in_queue", name=track.name))

    def _on_row_enqueue(self, track: Track) -> None:
        """Añade una fila de Gestión al final de la cola (local o streaming)."""
        pb = getattr(self, "player_bar", None)
        if pb is not None and hasattr(pb, "enqueue_track"):
            if pb.enqueue_track(track):
                notify(self.page, t("manage.player.added_to_queue", name=track.name))

    def _on_row_add_to_playlist(self, track: Track) -> None:
        """Abre el diálogo unificado «Añadir a playlist…» para la pista."""
        from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog

        show_add_to_playlist_dialog(
            self.page,
            [track],
            app_state=self.state,
            library_state=getattr(self, "library_state", None),
        )

    # ── selector de playlists de la biblioteca ─────────────────────────

    def _on_toggle_url_field(self, _e=None) -> None:
        """Alterna entre elegir de la biblioteca y pegar una URL o ID."""
        self._apply_url_mode(not self._url_mode)

    def _apply_url_mode(self, enabled: bool) -> None:
        """Muestra el campo de ID y «Cargar» solo en modo avanzado; el selector, si no."""
        self._url_mode = bool(enabled)
        self._id_field.visible = self._url_mode
        if hasattr(self, "_load_btn"):
            self._load_btn.visible = self._url_mode
        self._url_toggle_label.value = (
            t("manage.sidebar.choose_from_library")
            if self._url_mode
            else t("manage.sidebar.advanced_btn")
        )
        if self._url_mode:
            self._playlist_pick.visible = False
            self._playlist_help.visible = False
        else:
            self._id_field.value = ""
            # Se releen las opciones: mientras estaba en modo URL pudo
            # cambiar el origen o terminar una sincronización en Biblioteca.
            self._refresh_playlist_picker(self.state.source)
            self._spawn_playlist_picker_sync(self.state.source)
        for ctrl in (self._id_field, self._url_toggle_label, self._use_url_btn, getattr(self, "_load_btn", None)):
            if ctrl is None:
                continue
            try:
                ctrl.update()
            except Exception:
                pass
        if getattr(self, "state", None) is not None and hasattr(self, "_empty_hint_text"):
            is_local_src = self.state.source in AppState.LOCAL_SOURCES
            self._sync_platform_ui(self.state, is_local_src)

    def _on_playlist_pick(self, e=None) -> None:
        """Carga la playlist elegida en el selector."""
        pid = str(getattr(e.control, "value", "") or "")
        if not pid:
            return
        asyncio.create_task(self._load_picked_playlist(pid))

    async def _load_picked_playlist(self, pid: str) -> None:
        self._completion_snack_shown = False
        await self.state.load_playlist(pid)

    def _spawn_playlist_picker_sync(self, platform: str) -> None:
        """Lanza la sincronización bajo demanda del selector si no hay caché.

        Sin bucle en ejecución (pruebas síncronas) no hace nada.
        """
        from ui.components.widgets import spawn_task

        spawn_task(self._ensure_playlist_picker_synced(platform))

    async def _ensure_playlist_picker_synced(self, platform: str) -> None:
        """Sincroniza ``platform`` si el selector está vacío y lo repuebla.

        Solo se invoca ante una acción explícita del usuario (cambiar el
        origen o salir del modo URL), nunca al abrir/renderizar Gestión;
        en Android comparte el mismo sidebar y no añade tráfico extra.
        """
        if self._url_mode or platform not in AppState.PLATFORMS:
            return
        lib = getattr(self, "library_state", None)
        if lib is None:
            return
        try:
            if lib.get_playlists(platform):
                return
        except Exception:
            return
        help_ctrl = getattr(self, "_playlist_help", None)
        if help_ctrl is not None:
            help_ctrl.value = t("manage.sidebar.syncing_playlists", platform=platform)
            help_ctrl.visible = True
            try:
                help_ctrl.update()
            except Exception:
                pass
        from ui.dialogs.transfer_helpers import ensure_lib_synced

        await ensure_lib_synced(lib, platform)
        if self._url_mode or self.state.source != platform:
            return
        self._refresh_playlist_picker(platform)

    def _refresh_playlist_picker(self, platform: str) -> None:
        """Rellena el selector con lo ya sincronizado para ``platform``.

        Solo lee la caché de ``LibraryState``: abrir Gestión no debe disparar
        tres sincronizaciones contra las APIs.
        """
        if self._url_mode:
            return
        picker = getattr(self, "_playlist_pick", None)
        if picker is None:
            return
        lib = getattr(self, "library_state", None)
        items = []
        if lib is not None:
            try:
                items = lib.get_playlists(platform) or []
            except Exception:
                items = []
        picker.options = [
            ft.dropdown.Option(key=str(p.id), text=str(p.name or p.id))
            for p in items
        ]
        # Una recarga del origen no debe conservar ni cargar por accidente la
        # playlist anterior.
        picker.value = ""
        has_items = bool(picker.options)
        picker.visible = has_items
        self._playlist_help.visible = True
        if has_items:
            self._playlist_help.value = tn(
                "manage.sidebar.synced_one",
                "manage.sidebar.synced_other",
                len(items),
            )
        else:
            self._playlist_help.value = t("manage.sidebar.no_synced_playlists_platform")
        for ctrl in (picker, self._playlist_help):
            try:
                ctrl.update()
            except Exception:
                pass

    # ── Skeleton pulse ─────────────────────────────────────────────────

    def _ensure_skeletons_pulsing(self) -> None:
        from ui.components.skeletons import start_skeleton_pulse_tasks
        start_skeleton_pulse_tasks(self._skeletons, self._skeleton_tasks)

    def _ensure_preview_skeletons_pulsing(self) -> None:
        from ui.components.skeletons import start_skeleton_pulse_tasks
        if getattr(self, '_preview_skeleton_tasks', None) is None:
            self._preview_skeleton_tasks = []
        start_skeleton_pulse_tasks(
            getattr(self, '_preview_skeletons', []),
            self._preview_skeleton_tasks,
        )

    def _stop_skeleton_pulse(self) -> None:
        from ui.components.skeletons import stop_skeleton_pulse_tasks
        stop_skeleton_pulse_tasks(self._skeletons, self._skeleton_tasks)
        if hasattr(self, '_preview_skeleton_tasks'):
            stop_skeleton_pulse_tasks(
                getattr(self, '_preview_skeletons', []),
                self._preview_skeleton_tasks,
            )
        for sk in getattr(self, '_preview_skeletons', []):
            try:
                sk.stop_pulse()
            except Exception:
                pass

    def _on_config_changed(self) -> None:
        """Propaga un cambio de preferencias a las vistas que las leen.

        Descargas lee el formato por defecto en su constructor, así que hay
        que refrescarla para que un cambio en Config se vea al volver.
        """
        from ui.shell.nav_rail import apply_bg_texture

        bg_layer = getattr(self, "_bg_texture_layer", None)
        apply_bg_texture(bg_layer)
        if bg_layer is not None:
            safe_update(bg_layer)
        refresh_rail_prof = getattr(self, "_refresh_rail_profile", None)
        if callable(refresh_rail_prof):
            try:
                refresh_rail_prof(update=True)
            except Exception:
                pass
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
            if self._view_shimmer_task and not self._view_shimmer_task.done():
                self._view_shimmer_task.cancel()
        except Exception:
            pass
        if self._search_task and not self._search_task.done():
            self._search_task.cancel()
        if getattr(self, "_catalog_search_task", None) and not self._catalog_search_task.done():
            self._catalog_search_task.cancel()

    # ── Circuit breaker reactions ──────────────────────────────────────

    def _on_circuit_change(self, platform: str, is_open: bool, remaining: int) -> None:
        if self._dispatch_to_ui_loop(lambda: self._on_circuit_change(platform, is_open, remaining)):
            return
        banner_text = self._rl_banner.content.controls[1]
        self._rl_banner.visible = is_open
        if is_open:
            banner_text.value = t("manage.circuit.rate_limit", platform=platform, sec=remaining)
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None:
                loop.create_task(self._countdown(platform, remaining))
        else:
            banner_text.value = ""
        self._rl_banner.update()

    async def _countdown(self, platform: str, seconds: int) -> None:
        banner_text = self._rl_banner.content.controls[1]
        for rem in range(seconds, 0, -1):
            banner_text.value = t("manage.circuit.rate_limit", platform=platform, sec=rem)
            try:
                banner_text.update()
            except Exception:  # pylint: disable=broad-exception-caught
                break
            await asyncio.sleep(1)

    # ── Helpers ────────────────────────────────────────────────────────

    def _snack(self, msg: str, error: bool = False) -> None:
        notify(self.page, msg, kind="error" if error else "info")
