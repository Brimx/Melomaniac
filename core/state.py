"""
Estado Global de la Aplicación.
Descripción: Implementa AppState, el ViewModel central de la aplicación
            siguiendo el patrón BLoC (Business Logic Component). Coordina
            toda la lógica de negocio y actúa como única fuente de verdad
            para el estado de la aplicación.

Estrategia de Diseño - Patrón BLoC:
    AppState implementa un ViewModel reactivo que separa completamente
    la lógica de negocio de la UI:
    
    1. Única Fuente de Verdad:
       - Todo el estado de la aplicación reside en AppState
       - La UI solo lee estado, nunca lo modifica directamente
       - Todas las mutaciones ocurren en el event loop de asyncio
    
    2. Patrón Observer:
       - UI se suscribe a cambios con subscribe()
       - AppState notifica cambios con notify()
       - Flujo unidireccional: State → UI (nunca UI → State)
    
    3. Coordinación de Servicios:
       - AppState orquesta llamadas a MusicApiService
       - Maneja reintentos con backoff exponencial
       - Gestiona circuit breakers para rate limiting
    
    4. Gestión de Errores:
       - Post-mortem detallado de fallos
       - Tracking de canciones fallidas
       - Logs estructurados para debugging
    
    5. Estados de Carga y Transferencia:
       - LoadState: IDLE → LOADING_META → LOADING_TRACKS → READY/ERROR
       - TransferState: IDLE → RUNNING → DONE/ERROR
       - Progress tracking granular para feedback visual

Funciones Auxiliares:
    - core.transfer: búsqueda resistente a rate limits y razones de error
    - core.availability: resolución de disponibilidad por pista

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import asyncio
import threading
import traceback
import uuid
from typing import Callable, Iterable, Optional

from core.availability import (
    apply_availability_status,
    preload_apple_isrc_matches,
    scan_track_availability,
)
from core.config import (
    PLATFORMS as CFG_PLATFORMS,
    LOCAL_SOURCES as CFG_LOCAL_SOURCES,
    SOURCE_OPTIONS as CFG_SOURCE_OPTIONS,
)
from core.i18n import t
from core.models import (
    Track,
    LoadState,
    TransferState,
    PlaylistMeta,
    filter_tracks,
)
from core.transfer import TransferReport, normalize_playlist_id
from engine.organizer import merge_playlists, sort_tracks, split_tracks
from services.circuit_breaker import CircuitBreaker, RateLimitError
from core.transfer_flow import TransferRunner
from core.download_flow import DownloadRunner


class AppState:
    """
    ViewModel central siguiendo el patrón BLoC (Business Logic Component).
    
    Actúa como única fuente de verdad para el estado de la aplicación,
    coordinando toda la lógica de negocio y notificando cambios a la UI
    mediante el patrón Observer.
    
    Responsabilidades:
        1. Gestión de estado de carga de playlists
        2. Coordinación de transferencias entre plataformas
        3. Tracking de progreso y errores
        4. Gestión de circuit breakers
        5. Validación de sesiones de autenticación
        6. Logging estructurado de operaciones
    
    Attributes:
        service: Instancia de MusicApiService para comunicación con APIs.
        source: Plataforma de origen ("YouTube Music", "Apple Music", etc).
        destination: Plataforma destino.
        playlist_id: ID de la playlist cargada.
        playlist_name: Nombre de la playlist.
        tracks: Lista completa de canciones cargadas.
        filtered: Lista filtrada de canciones (por búsqueda).
        load_state: Estado actual de carga (LoadState enum).
        transfer_state: Estado actual de transferencia (TransferState enum).
        transfer_progress: Número de canciones procesadas.
        transfer_total: Total de canciones a transferir.
        log_lines: Líneas de log para telemetría.
        failed_tracks: Canciones que fallaron en transferencia.
        cb: Diccionario de circuit breakers por plataforma.
    
    Constantes:
        PLATFORMS: Lista de plataformas soportadas.
        LOCAL_SOURCES: Set de fuentes locales (archivo, texto).
        SOURCE_OPTIONS: Todas las opciones de fuente disponibles.
    
    Methods:
        subscribe: Registra un listener para notificaciones de cambio.
        notify: Notifica a todos los listeners de un cambio de estado.
        load_playlist: Carga una playlist desde una plataforma.
        transfer_playlist: Inicia transferencia a plataforma destino.
        cancel_lazy_scan: Cancela escaneo lazy en progreso.
    
    Example:
        >>> state = AppState(service)
        >>> state.subscribe(lambda: print("Estado cambió"))
        >>> await state.load_playlist("youtube", "playlist_id")
        Estado cambió
    
    Note:
        Todas las mutaciones de estado deben ocurrir en el event loop de
        asyncio para garantizar thread-safety. La UI nunca debe modificar
        el estado directamente, solo leerlo y llamar métodos de AppState.
    """

        # Plataformas de streaming soportadas — single source: core/config
    PLATFORMS = CFG_PLATFORMS

    # Fuentes locales (no requieren autenticación)
    LOCAL_SOURCES: frozenset = CFG_LOCAL_SOURCES

    # Todas las opciones de fuente disponibles en la UI
    SOURCE_OPTIONS = CFG_SOURCE_OPTIONS

    def __init__(self, service, *, job_journal=None) -> None:
        """
        Inicializa el estado global de la aplicación.
        
        Args:
            service: Instancia de MusicApiService para comunicación con APIs.
        
        Note:
            El constructor inicializa todos los campos de estado con valores
            por defecto. La UI debe suscribirse inmediatamente después de
            la construcción para recibir notificaciones de cambios.
        """
        self.service = service
        self.on_auth_failure: Optional[Callable[[str, BaseException], bool]] = None

        # ──────────────────────────────────────────────────────────────
        # CONFIGURACIÓN DE FUENTE Y DESTINO
        # ──────────────────────────────────────────────────────────────
        
        self.source:      str = "Apple Music"
        self.destination: str = "YouTube Music"
        self.destination_confirmed: bool = True

        # ──────────────────────────────────────────────────────────────
        # ESTADO DE PLAYLIST CARGADA
        # ──────────────────────────────────────────────────────────────
        
        self.playlist_id:   str         = ""
        self.playlist_name: str         = t("manage.header.load_playlist")
        self.playlist_description: str  = ""
        self.tracks:        list[Track] = []
        # SOURCE|RESULT §6,11 — fuente inmutable, result observable
        self.source_tracks: list[Track] = []  # original cargada, nunca mutada por organizar/dividir
        self.filtered:      list[Track] = []
        self.segments:      dict[str, list[Track]] = {}
        self._segment_names: dict[str, str] = {}
        # Selección partición: None = Todos (default), set = filtrado multi (§16) — sin Row de chips
        self.active_segment_keys: Optional[set[str]] = None
        self.active_segment_key: Optional[str]     = None  # compat single (sincronizado con set de 1)
        self.load_state:    LoadState   = LoadState.IDLE
        self.load_error:    str         = ""

        # ──────────────────────────────────────────────────────────────
        # ESTADO DE TRANSFERENCIA
        # ──────────────────────────────────────────────────────────────
        
        self.transfer_state:    TransferState = TransferState.IDLE
        self.transfer_progress: int           = 0
        self.transfer_total:    int           = 0
        self.log_lines:         list[str]     = []
        self.failed_tracks:     list[Track]   = []
        # Reporte de cierre: tiempos, playlist creada e incidencias deduplicadas.
        self.transfer_started_at:   float = 0.0
        self.transfer_finished_at:  float = 0.0
        self.transfer_started_iso:  str   = ""
        self.last_created_playlist_id: str = ""
        self.last_created_title:       str = ""
        self.last_created_description: str = ""
        self.last_report: Optional[TransferReport] = None

        # ──────────────────────────────────────────────────────────────
        # CONTADORES DE TRACKING
        # ──────────────────────────────────────────────────────────────
        
        self.count_detected:   int            = 0
        self.count_candidates: int            = 0
        self.count_processed:  int            = 0
        self.count_confirmed:  int            = 0
        self.api_rejected_tracks: list[Track] = []

        # ──────────────────────────────────────────────────────────────
        # BÚSQUEDA Y FILTRADO
        # ──────────────────────────────────────────────────────────────
        
        self.search_query: str = ""

        # ──────────────────────────────────────────────────────────────
        # ORDEN DE IMPORTACIÓN / EXPORTACIÓN LOCAL
        # ──────────────────────────────────────────────────────────────
        # "artist-title" (Artista - Título, default TuneMyMusic) o "title-artist"
        from core.config import DEFAULT_EXPORT_FORMAT, DEFAULT_EXPORT_ORDER
        self.local_parse_order: str = DEFAULT_EXPORT_ORDER
        self.local_export_order: str = DEFAULT_EXPORT_ORDER
        self.local_export_format: str = DEFAULT_EXPORT_FORMAT
        self.local_export_dir: str = ""  # vacío = default ~/Documentos/.../Exports

        # ──────────────────────────────────────────────────────────────
        # VISTA DOBLE ORGANIZAR/DIVIDIR (solo al activar, colapsable)
        # ──────────────────────────────────────────────────────────────
        self.show_dual: bool = False       # False= solo Lista, True= doble activa
        self.dual_mode: str = "lista"      # lista|doble|preview (SegmentedButton)

        # ──────────────────────────────────────────────────────────────
        # CONFIG PERSISTENTE ORGANIZAR (re-apertura recuerda selección)
        # ──────────────────────────────────────────────────────────────
        self.organize_sort_key: str = "artist"       # artist|album|name|duration_ms|release_date
        self.organize_order: str = "az"              # original(=Mantener orden para agrupar)|az|za
        self.organize_group_by: str = "none"         # none|artist|album|release_date
        self.organize_second_key: str = "none"
        self.organize_third_key: str = "none"
        self.organize_advanced: bool = False
        self.split_key: str = "artist"               # persistencia Agrupar (Dividir) artist|album
        self.split_key_count: str = "2"              # cantidad divisiones max 5
        self.division_destinations: dict[str, str] = {}  # per-división destino override, Mantener = global

        # ──────────────────────────────────────────────────────────────
        # CIRCUIT BREAKERS POR PLATAFORMA
        # ──────────────────────────────────────────────────────────────
        # Protección contra rate limiting de APIs
        
        self.cb: dict[str, CircuitBreaker] = {
            p: CircuitBreaker(p) for p in self.PLATFORMS
        }
        if self.service is not None:
            self.service._cb = self.cb
        # Si service es None (init en app.py), el caller debe inyectar
        # state.service = service y service._cb = state.cb manualmente.

        # ──────────────────────────────────────────────────────────────
        # ESTADO DE AUTENTICACIÓN
        # ──────────────────────────────────────────────────────────────
        
        # True = válida, False = falló, None = sin validar (preflight pendiente).
        # Arrancar en None evita que la UI confíe en una sesión no comprobada.
        self.auth_session_ok:   dict[str, Optional[bool]] = {p: None for p in self.PLATFORMS}
        self.auth_session_hint: dict[str, str]  = {p: "" for p in self.PLATFORMS}

        # ──────────────────────────────────────────────────────────────
        # TRACKING DE CANCIONES PROBLEMÁTICAS
        # ──────────────────────────────────────────────────────────────
        
        self.pending_review_tracks: list[Track] = []
        self.transfer_error_tracks: list[Track] = []

        # ──────────────────────────────────────────────────────────────
        # LAZY SCAN (ESCANEO DIFERIDO)
        # ──────────────────────────────────────────────────────────────
        
        self.lazy_scan_running: bool = False
        self.lazy_scan_done:    bool = False

        # ──────────────────────────────────────────────────────────────
        # DESCARGAS DE AUDIO (yt-dlp)
        # ──────────────────────────────────────────────────────────────
        # Progreso propio: no comparte contadores con transfer_playlist para
        # que la UI pueda mostrar ambas operaciones sin mezclarlas.
        self.download_state:     TransferState = TransferState.IDLE
        self.download_progress:  int           = 0
        self.download_total:     int           = 0
        self.download_current:   str           = ""
        self.download_done:      list[dict]    = []
        self.download_skipped:   list[dict]    = []
        self.download_failed:    list[dict]    = []
        # Pistas de la última cola que quedaron sin archivo y sin intento
        # (canceladas o nunca alcanzadas). Fallidas y pausadas van aparte.
        self.download_missing:   list[dict]    = []
        self.download_dir:       str           = ""
        # Estado por pista: {id,title,status(queued|running|done|skipped|failed),percent,error}
        self.download_items:     list[dict]    = []
        self.audio_format:       str           = ""
        self._download_task: Optional[asyncio.Task] = None
        self._download_cancel: Optional[asyncio.Event] = None
        self._download_pause:  Optional[asyncio.Event] = None
        # Pistas de la cola activa, para reanudar exactamente lo que faltaba.
        self._download_pending_tracks: list[Track] = []
        self._download_resume_ctx: dict[str, str] = {}
        self.download_paused: bool = False

        # ──────────────────────────────────────────────────────────────
        # PATRÓN OBSERVER
        # ──────────────────────────────────────────────────────────────

        self._listeners: list[Callable[[], None]] = []
        self._lazy_task: Optional[asyncio.Task]   = None
        self._load_gen: int                       = 0
        self.job_journal = job_journal
        self._transfer_runner = TransferRunner(self)
        self._download_runner = DownloadRunner(self)

    async def load_recoverable_jobs(self) -> None:
        """Publica trabajos interrumpidos sin iniciarlos automáticamente."""
        from sqlite3 import Error as JournalError

        if self.job_journal is None:
            return
        try:
            downloads, transfers = await asyncio.gather(
                asyncio.to_thread(self.job_journal.recoverable, "download"),
                asyncio.to_thread(self.job_journal.recoverable, "transfer"),
            )
            self._download_runner.restore(downloads)
            self._transfer_runner.restore(transfers)
        except (OSError, JournalError, ValueError, TypeError, KeyError):
            self._log("[WARN] No se pudo recuperar el diario de trabajos.")
        self.notify()

    async def resume_transfer(self, job_id: str) -> None:
        await self._transfer_runner.transfer_playlist(recovery_id=job_id)

    # ══════════════════════════════════════════════════════════════════
    # PATRÓN OBSERVER
    # ══════════════════════════════════════════════════════════════════

    def subscribe(self, cb: Callable[[], None]) -> None:
        """
        Registra un callback para recibir notificaciones de cambio de estado.
        
        El callback será invocado cada vez que notify() sea llamado,
        típicamente después de cualquier mutación de estado.
        
        Args:
            cb: Función sin argumentos que será llamada en cada cambio.
        
        Example:
            >>> def on_change():
            ...     print("Estado actualizado")
            >>> state.subscribe(on_change)
        
        Note:
            Los callbacks deben ser síncronos y rápidos. Operaciones
            pesadas deben delegarse a tareas asyncio separadas.
        """
        self._listeners.append(cb)

    def unsubscribe(self, cb: Callable[[], None]) -> None:
        """Elimina un callback registrado previamente con ``subscribe``."""
        try:
            self._listeners.remove(cb)
        except ValueError:
            pass

    def notify(self) -> None:
        for cb in self._listeners:
            try:
                cb()
            except Exception as e:  # pylint: disable=broad-exception-caught
                print(f"🔴 UI ERROR: {e}")
                traceback.print_exc()

    # ── Computed properties ────────────────────────────────────────────

    @property
    def selected_count(self) -> int:
        return sum(1 for t in self.tracks if t.selected)

    @property
    def select_all(self) -> bool:
        return all(t.selected for t in self.tracks) if self.tracks else False

    def _base_list(self) -> list[Track]:
        """Fuente única para lista base considerando segmentos (regla 1)."""
        # multi-selección: None = Todos, set = unión preservando orden §16-17
        if self.active_segment_keys is not None and self.segments:
            # unión de particiones seleccionadas en orden de aparición §12
            chosen = {k for k in self.active_segment_keys if k in self.segments}
            if chosen:
                # preserva orden global de tracks filtrando por particiones elegidas
                # construye set de ids pertenecientes a chosen para O(1)
                allowed_ids: set[str] = set()
                for k in chosen:
                    for track in self.segments[k]:
                        allowed_ids.add(track.id)
                # filtra tracks manteniendo orden actual de self.tracks
                return [t for t in self.tracks if t.id in allowed_ids]
            # set vacío → Todos (fallback)
            return self.tracks
        if self.active_segment_key and self.active_segment_key in self.segments:
            return self.segments[self.active_segment_key]
        return self.tracks

    @property
    def display_tracks(self) -> list[Track]:
        base_list = self._base_list()
        return self.filtered if self.search_query else base_list

    # ── Visible / selected por alcance (F6) ────────────────────────────

    def visible_tracks(self) -> list[Track]:
        """Alias de display_tracks: lo visible tras segmento+búsqueda."""
        return self.display_tracks

    def selected_in_scope(self, scope: str = "visible") -> list[Track]:
        """
        Retorna tracks según alcance para preview/export/transfer.
        scope: "all"=todo tracks selected, "visible"=selected dentro de visible,
               "selected"=alias de visible selected, "scope_visible" compat.
        """
        if scope in ("visible", "selected", "scope_visible"):
            vis_ids = {t.id for t in self.visible_tracks()}
            return [t for t in self.tracks if t.selected and t.id in vis_ids]
        # "all" o cualquier otro: todas las seleccionadas
        return [t for t in self.tracks if t.selected]

    @property
    def selected_visible_count(self) -> int:
        return len(self.selected_in_scope("visible"))

    # ── Dual view helpers ──────────────────────────────────────────────

    def set_dual_mode(self, mode: str) -> None:
        """mode: lista|doble|preview — controla SegmentedButton Lista|Doble|Preview."""
        if mode not in ("lista", "doble", "preview"):
            return
        self.dual_mode = mode
        # doble/preview activan vista dual; volver a lista conserva show_dual
        # mientras exista una transformación activa para mostrar source_tracks
        # y mantener visible el selector Lista|Doble|Preview (§25-26).
        if mode in ("doble", "preview"):
            self.show_dual = True
        self.notify()

    def set_show_dual(self, show: bool) -> None:
        self.show_dual = bool(show)
        self.dual_mode = "doble" if show else "lista"
        self.notify()

    # ── Actions ────────────────────────────────────────────────────────

    async def load_playlist(self, playlist_id: str) -> None:
        if self.transfer_state == TransferState.RUNNING:
            self._log("[WARN] Transferencia en curso; no se puede cargar otra playlist.")
            return
        normalized_id = normalize_playlist_id(self.source, playlist_id)
        if not normalized_id:
            return
        self._load_gen += 1
        gen = self._load_gen
        self.playlist_id   = normalized_id
        self.tracks        = []
        self.source_tracks = []
        self.filtered      = []
        self.replace_segments({})
        self.active_segment_keys = None
        self.active_segment_key = None
        self.show_dual     = False
        self.dual_mode     = "lista"
        self.search_query  = ""
        self.load_state    = LoadState.LOADING_META
        self.load_error    = ""
        self.playlist_name = "Cargando metadatos…"
        self.playlist_description = ""
        self.lazy_scan_running = False
        self.lazy_scan_done    = False
        # Nueva carga: descarta el estado de transferencia anterior para
        # que la barra de progreso desaparezca al ingresar otra playlist
        self.transfer_state    = TransferState.IDLE
        self.transfer_progress = 0
        self.transfer_total    = 0
        self.last_report       = None
        self.last_created_playlist_id = ""
        self.transfer_started_at  = 0.0
        self.transfer_finished_at = 0.0
        self.transfer_started_iso = ""
        self.notify()

        loop = asyncio.get_running_loop()
        loop_tid = threading.get_ident()
        loading_active = True

        def _apply_progress(total: int, name: str) -> None:
            if not loading_active or gen != self._load_gen:
                return
            next_state = LoadState.LOADING_TRACKS if total else self.load_state
            if name == self.playlist_name and next_state == self.load_state:
                return
            self.playlist_name = name
            self.load_state = next_state
            self.notify()

        def _progress(_fetched: int, total: int, name: str) -> None:
            if threading.get_ident() == loop_tid:
                _apply_progress(total, name)
                return
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(_apply_progress, total, name)
            except RuntimeError:
                pass

        if self._lazy_task and not self._lazy_task.done():
            self._lazy_task.cancel()
            self._lazy_task = None

        try:
            meta, tracks = await self.service.fetch_playlist(
                self.source, playlist_id if self.source == "Apple Music" else normalized_id, _progress
            )
            loading_active = False
            if gen != self._load_gen:
                return
            if isinstance(meta, PlaylistMeta):
                self.playlist_name = meta.name
                self.playlist_description = meta.description or ""
            else:  # compat: servicios/tests que aún retornan (name, tracks)
                self.playlist_name = meta  # type: ignore[assignment]
                self.playlist_description = ""
            self.tracks        = tracks
            # guarda SOURCE inmutable (§6, §25) — izquierda siempre original
            self.source_tracks = list(tracks)
            self.load_state    = LoadState.READY
        except RateLimitError as e:
            loading_active = False
            if gen != self._load_gen:
                return
            self.cb[self.source].trip(e.retry_after)
            self.load_state = LoadState.ERROR
            self.load_error = f"Rate limit en {e.platform}. Espera {e.retry_after}s."
        except Exception as e:  # pylint: disable=broad-exception-caught
            loading_active = False
            if gen != self._load_gen:
                return
            self._transfer_runner._record_auth_operation_failure(self.source, e)
            self.load_state = LoadState.ERROR
            self.load_error = str(e)
        finally:
            loading_active = False
            if gen == self._load_gen:
                self.notify()

    def load_local_tracks(self, tracks: list, playlist_name: str | None = None,
                             playlist_description: str = "", *,
                             preserve_destination: bool = False) -> None:
        if self.transfer_state == TransferState.RUNNING:
            self._log("[WARN] Transferencia en curso; no se pueden cargar pistas locales.")
            return
        self.cancel_lazy_scan()
        self._load_gen += 1
        self.playlist_id   = f"local_{uuid.uuid4().hex[:8]}"
        self.playlist_name = t("manage.playlist.default_local") if playlist_name is None else playlist_name
        self.playlist_description = playlist_description or ""
        self.tracks        = list(tracks)
        self.source_tracks = list(tracks)
        self.filtered      = []
        self.replace_segments({})
        self.active_segment_keys = None
        self.active_segment_key = None
        self.show_dual     = False
        self.dual_mode     = "lista"
        self.search_query  = ""
        self.load_state    = LoadState.READY
        self.load_error    = ""
        self.lazy_scan_running = False
        self.lazy_scan_done    = False
        if not preserve_destination:
            self.destination_confirmed = False
        self._log(f"[INFO] Ingesta local · {len(tracks)} pistas cargadas")
        self.notify()

    def merge_sources(
        self,
        sources: Iterable[Iterable[Track]],
        name: str = "",
        description: str = "",
        deduplicate: bool = True,
    ) -> list[Track]:
        """Funde listas de pistas (locales o remotas), opcionalmente deduplica y carga el resultado."""
        if self.transfer_state == TransferState.RUNNING:
            self._log("[WARN] Transferencia en curso; no se pueden fusionar playlists.")
            return []
        self.cancel_lazy_scan()
        self._load_gen += 1
        materialized = [list(src) for src in sources if src]
        raw_total = sum(len(src) for src in materialized)
        merged = merge_playlists(materialized, deduplicate=deduplicate)

        self.playlist_id = f"merged_{uuid.uuid4().hex[:8]}"
        self.playlist_name = (name or "").strip() or t("manage.playlist.default_merged")
        self.playlist_description = description or ""
        self.tracks = list(merged)
        self.source_tracks = list(merged)
        self.filtered = []
        self.replace_segments({})
        self.active_segment_keys = None
        self.active_segment_key = None
        self.show_dual = False
        self.dual_mode = "lista"
        self.search_query = ""
        self.load_state = LoadState.READY
        self.load_error = ""
        self.lazy_scan_running = False
        self.lazy_scan_done = False
        self.transfer_state = TransferState.IDLE
        self.transfer_progress = 0
        self.transfer_total = 0
        self.last_report = None
        self.last_created_playlist_id = ""
        self.transfer_started_at = 0.0
        self.transfer_finished_at = 0.0
        self.transfer_started_iso = ""
        self._log(
            f"[INFO] Fusión de playlists · {len(merged)} pistas únicas (de {raw_total})"
        )
        self.notify()
        return list(merged)

    def reset_session(self) -> None:
        if self.transfer_state == TransferState.RUNNING:
            self._log("[WARN] Transferencia en curso; no se puede reiniciar la sesión.")
            return
        self.cancel_lazy_scan()
        self._load_gen += 1
        self.playlist_id   = ""
        self.playlist_name = t("manage.header.load_playlist")
        self.playlist_description = ""
        self.tracks        = []
        self.source_tracks = []
        self.filtered      = []
        self.replace_segments({})
        self.active_segment_keys = None
        self.active_segment_key = None
        self.show_dual     = False
        self.dual_mode     = "lista"
        self.search_query  = ""
        self.load_state    = LoadState.IDLE
        self.load_error    = ""
        self.lazy_scan_running     = False
        self.lazy_scan_done        = False
        self.transfer_state        = TransferState.IDLE
        self.transfer_progress     = 0
        self.transfer_total        = 0
        self.failed_tracks         = []
        self.api_rejected_tracks   = []
        self.pending_review_tracks = []
        self.transfer_error_tracks = []
        self.log_lines             = []
        self.last_report           = None
        self.last_created_playlist_id = ""
        self.last_created_title       = ""
        self.last_created_description = ""
        self.transfer_started_at   = 0.0
        self.transfer_finished_at  = 0.0
        self.transfer_started_iso  = ""
        self.destination_confirmed = True
        self.notify()

    # ══════════════════════════════════════════════════════════════════
    # DESCARGAS DE AUDIO (yt-dlp)
    # ══════════════════════════════════════════════════════════════════

    def toggle_select_all(self) -> None:
        new_val = not self.select_all
        for track in self.tracks:
            track.selected = new_val
        self.notify()

    def toggle_select_all_scope(self, scope: str = "visible") -> None:
        """Todo|Visibles|Seleccionadas — para SegmentedButton de Organizar/Dividir."""
        if scope in ("visible", "selected"):
            vis = self.visible_tracks()
            # determina si todos los visibles están seleccionados
            all_vis_selected = all(track.selected for track in vis) if vis else False
            new_val = not all_vis_selected
            vis_ids = {track.id for track in vis}
            for track in self.tracks:
                if track.id in vis_ids:
                    track.selected = new_val
        else:  # all
            self.toggle_select_all()
            return
        self.notify()

    def toggle_track(self, track_id: str) -> None:
        for track in self.tracks:
            if track.id == track_id:
                track.selected = not track.selected
                break
        self.notify()

    def apply_search(self, query: str) -> None:
        self.search_query = query
        base_list = self._base_list()
        if not (query or "").strip():
            self.filtered = []
        else:
            self.filtered = filter_tracks(base_list, query)
        self.notify()

    def organize_sort(self, keys: list[str], reverse: bool = False, scope: str = "all") -> None:
        """
        Ordena siempre sobre toda la playlist (sin alcance) — alcance = filtros.
        keys puede incluir original_position para volver a fuente.
        """
        # scope ignorado (siempre toda la playlist, filtros definen scope)
        if keys == ["original_position"] and not reverse:
            # restaura desde SOURCE si existe (§13 ORIGINAL)
            src = getattr(self, "source_tracks", None)
            if src is not None and len(src) == len(self.tracks):
                id_to_idx = {t.id: i for i, t in enumerate(src)}
                self.tracks = sorted(self.tracks, key=lambda t: id_to_idx.get(t.id, 9999))
                if self.segments:
                    for k in self.segments:
                        self.segments[k] = sorted(self.segments[k], key=lambda t: id_to_idx.get(t.id, 9999))
                self.show_dual = True
                self.dual_mode = "doble"
                self.apply_search(self.search_query)
                return
        self.tracks = sort_tracks(self.tracks, keys, reverse)
        if self.segments:
            for k in self.segments:
                self.segments[k] = sort_tracks(self.segments[k], keys, reverse)
        self.show_dual = True
        self.dual_mode = "doble"
        self.apply_search(self.search_query)

    # Alias División (§1) — partición visible = División
    @property
    def divisions(self) -> dict[str, list["Track"]]:
        return self.segments

    @divisions.setter
    def divisions(self, val: dict[str, list["Track"]]) -> None:
        self.replace_segments(val)

    def replace_segments(
        self, segments: dict[str, list[Track]], names: dict[str, str] | None = None,
    ) -> None:
        self.segments = segments
        self._segment_names = names if names is not None else {}

    def segment_name(self, key: str) -> str:
        return self._segment_names.get(key, key)

    def rename_segment(self, key: str, name: str) -> str:
        if not name or key not in self.segments or any(
            other != key and self.segment_name(other) == name for other in self.segments
        ):
            return key
        if key in self._segment_names:
            self._segment_names[key] = name
            return key
        if name == key or name in self.segments:
            return key
        self.segments[name] = self.segments.pop(key)
        if self.active_segment_key == key:
            self.active_segment_key = name
        if self.active_segment_keys is not None and key in self.active_segment_keys:
            self.active_segment_keys.remove(key)
            self.active_segment_keys.add(name)
        return name

    def organize_split(self, key: str, scope: str = "all") -> None:
        """
        Dividir (§2-12): genera Divisiones por criterio Artista|Álbum|Género|Título(name).
        Opera sobre lista actual de trabajo (RESULT si hubo Organizar, si no ORIGINAL §11).
        Preserva active si sigue válido; 1ª aparición O(n) §12. Persiste split_key.
        """
        # scope ignorado (siempre toda la playlist)
        if key not in ("artist", "album", "genre", "name"):
            key = "artist"
        self.split_key = key
        src = self.tracks
        new_segments = split_tracks(src, key)
        if not new_segments:
            self.replace_segments({})
            self.active_segment_keys = None
            self.active_segment_key = None
            self.show_dual = False
            self.dual_mode = "lista"
            self.apply_search(self.search_query)
            return
        # preserva active multi si sigue válido (§16) — si reagrupa tras Organizar
        prev_multi = set(self.active_segment_keys) if self.active_segment_keys is not None else None
        prev_single = self.active_segment_key
        self.replace_segments(new_segments)
        if prev_multi is not None:
            kept = {k for k in prev_multi if k in new_segments}
            if kept:
                self.active_segment_keys = kept
                self.active_segment_key = next(iter(kept)) if len(kept) == 1 else None
            else:
                self.active_segment_keys = None
                self.active_segment_key = None
        elif prev_single is not None and prev_single in new_segments:
            self.active_segment_keys = {prev_single}
            self.active_segment_key = prev_single
        else:
            self.active_segment_keys = None  # Todos por defecto §16
            self.active_segment_key = None
        self.show_dual = True
        self.dual_mode = "doble"
        self.apply_search(self.search_query)

    def clear_split(self) -> None:
        self.replace_segments({})
        self.active_segment_keys = None
        self.active_segment_key = None
        self.apply_search(self.search_query)

    def clear_organize(self) -> None:
        """Limpiar todo Organizar: restaura SOURCE intacta, quita dual y segmentos."""
        # tracks vuelve a SOURCE (izquierda intacta) — como "Original" pero vía limpiar
        if getattr(self, "source_tracks", None) and len(self.source_tracks) == len(self.tracks):
            self.tracks = list(self.source_tracks)
        else:
            # fallback: si source_tracks no concuerda, ordena por original_position estable
            try:
                self.tracks = sort_tracks(self.tracks, ["original_position"], False)
            except Exception:
                pass
        # limpia también división si la hubiera (limpiar todo)
        self.replace_segments({})
        self.active_segment_keys = None
        self.active_segment_key = None
        self.show_dual = False
        self.dual_mode = "lista"
        self.apply_search(self.search_query)

    def clear_all_transforms(self) -> None:
        """Alias de clear_organize para cubrir ambos flujos (§25)."""
        self.clear_organize()

    def set_active_segment(self, key: str) -> None:
        if key in self.segments:
            self.active_segment_key = key
            self.active_segment_keys = {key}
            self.apply_search(self.search_query)

    def set_active_segments(self, keys: set[str] | None) -> None:
        """Multi-selección buscable: None = Todos, set = filtrado. Si elige cuales → solo esos."""
        if keys is None or len(keys) == 0 or len(keys) == len(self.segments):
            # Todos por defecto
            self.active_segment_keys = None
            self.active_segment_key = None
        else:
            # filtra a existentes
            valid = {k for k in keys if k in self.segments}
            self.active_segment_keys = valid if valid else None
            self.active_segment_key = next(iter(valid)) if valid and len(valid)==1 else None
        self.apply_search(self.search_query)

    def toggle_segment(self, key: str) -> None:
        if key not in self.segments:
            return
        cur = set(self.active_segment_keys) if self.active_segment_keys is not None else set(self.segments.keys())
        if key in cur:
            cur.remove(key)
            # si queda 0 → Todos
            self.set_active_segments(cur if cur else None)
        else:
            cur.add(key)
            self.set_active_segments(cur)

    # ── División activa vs seleccionadas §7 ───────────────────────────────
    @property
    def active_division(self) -> str | None:
        return self.active_segment_key

    @active_division.setter
    def active_division(self, val: str | None) -> None:
        if val is None or val in self.segments:
            self.active_segment_key = val
            self.active_segment_keys = {val} if val else None
            self.apply_search(self.search_query)

    @property
    def selected_divisions(self) -> set[str] | None:
        return self.active_segment_keys

    # ── Divisiones — excepciones manuales §4 (agregar/quitar/mover) ─────────
    def add_tracks_to_division(
        self, track_ids: Iterable[str], division: str, notify: bool = True,
    ) -> int:
        """Agrega varias canciones a División y notifica una sola vez.

        ``notify=False`` deja la mutación en memoria para que un diálogo
        agrupe varias operaciones y refresque la UI al aplicar.
        """
        if division not in self.segments:
            return 0
        by_id: dict[str, Track] = {}
        for track in self.tracks:
            by_id.setdefault(track.id, track)
        for track in getattr(self, "source_tracks", []):
            by_id.setdefault(track.id, track)

        existing = {t.id for t in self.segments[division]}
        added = 0
        for track_id in track_ids:
            if track_id in existing:
                continue
            tr = by_id.get(track_id)
            if tr is None:
                continue
            self.segments[division].append(tr)
            existing.add(track_id)
            added += 1
        if added and notify:
            self.apply_search(self.search_query)
        return added

    def add_track_to_division(self, track_id: str, division: str) -> bool:
        """Agrega canción a División aunque no cumpla criterio inicial §3."""
        return self.add_tracks_to_division([track_id], division) > 0

    def remove_tracks_from_division(
        self, track_ids: Iterable[str], division: str, notify: bool = True,
    ) -> int:
        """Quita varias canciones de División y notifica una sola vez."""
        if division not in self.segments:
            return 0
        ids = set(track_ids)
        if not ids:
            return 0
        current = self.segments[division]
        kept = [t for t in current if t.id not in ids]
        removed = len(current) - len(kept)
        if removed:
            self.segments[division] = kept
            if notify:
                self.apply_search(self.search_query)
        return removed

    def remove_track_from_division(self, track_id: str, division: str) -> bool:
        """Quita canción de División §4."""
        return self.remove_tracks_from_division([track_id], division) > 0

    def move_track_between_divisions(self, track_id: str, from_div: str, to_div: str) -> bool:
        """Mueve canción entre Divisiones (reasignación §9)."""
        if from_div not in self.segments or to_div not in self.segments or from_div == to_div:
            return False
        if not self.remove_track_from_division(track_id, from_div):
            return False
        return self.add_track_to_division(track_id, to_div)

    def reorder_divisions(self, order: list[str]) -> None:
        """Reordena Divisiones (§8 control REORGANIZAR — artistas/álbumes)."""
        if not order or set(order) != set(self.segments.keys()):
            return
        self.segments = {k: self.segments[k] for k in order}
        self.apply_search(self.search_query)

    def reorder_tracks_in_division(self, division: str, order_ids: list[str]) -> None:
        """Reordena canciones dentro de División (reordenamiento §9)."""
        if division not in self.segments:
            return
        id_map = {t.id: t for t in self.segments[division]}
        if set(order_ids) != set(id_map.keys()):
            return
        self.segments[division] = [id_map[i] for i in order_ids]
        self.apply_search(self.search_query)

    def set_source(self, val: str) -> None:
        self.source = val
        self.destination_confirmed = val not in self.LOCAL_SOURCES
        self.notify()

    def set_destination(self, val: str) -> None:
        if self.transfer_state == TransferState.RUNNING:
            return
        self.destination = val
        self.destination_confirmed = True
        self.notify()

    def move_track_to_position(self, track_id: str, new_index: int) -> bool:
        """Reorganización por Nº posición editable — mueve canción a nueva posición 1-based en mismo ListView."""
        try:
            n = int(new_index)
        except Exception:
            return False
        if n < 1 or n > len(self.tracks):
            return False
        idx = next((i for i, t in enumerate(self.tracks) if t.id == track_id), None)
        if idx is None or idx == n - 1:
            return idx == n - 1
        tr = self.tracks.pop(idx)
        self.tracks.insert(n - 1, tr)
        self.apply_search(self.search_query)
        return True

    def _log(self, msg: str) -> None:
        self.log_lines.append(msg)
        if len(self.log_lines) > 200:
            self.log_lines = self.log_lines[-200:]

    def log(self, msg: str) -> None:
        self._log(msg)

    def cancel_lazy_scan(self) -> None:
        if self._lazy_task and not self._lazy_task.done():
            self._lazy_task.cancel()
            self._lazy_task = None

    async def _lazy_availability_scan(self, tracks: list) -> None:
        dest_ok = await self._transfer_runner._ensure_auth(self.destination)
        if not dest_ok:
            return

        self.lazy_scan_running = True
        self.lazy_scan_done    = False
        self.transfer_total    = len(tracks)
        self.transfer_progress = 0
        self.notify()

        BATCH_SIZE = 5
        done_count = 0

        await preload_apple_isrc_matches(self.service, tracks, self.destination)

        async def _check_one(track: Track) -> None:
            nonlocal done_count
            result = await scan_track_availability(
                self.service,
                self.destination,
                track,
                log=self._log,
            )
            apply_availability_status(track, result)

            done_count += 1
            self.transfer_progress = done_count
            if done_count % BATCH_SIZE == 0:
                self.notify()

        try:
            if self.destination == "Apple Music":
                for track in tracks:
                    await _check_one(track)
            else:
                await asyncio.gather(*[_check_one(t) for t in tracks], return_exceptions=True)
        except asyncio.CancelledError:
            self.lazy_scan_running = False
            self.notify()
            return
        self.lazy_scan_running = False
        self.lazy_scan_done    = True
        self.notify()

    # ══════════════════════════════════════════════════════════════════
    # TRANSFERENCIA Y DESCARGAS (delegación por composición)
    # ══════════════════════════════════════════════════════════════════

    async def transfer_playlist(
        self,
        title_override: Optional[str] = None,
        description_override: Optional[str] = None,
    ) -> None:
        """Ejecuta la transferencia de pistas seleccionadas hacia el destino."""
        await self._transfer_runner.transfer_playlist(
            title_override=title_override,
            description_override=description_override,
        )

    async def search_candidates(self, platform: str, query: str, limit: int = 5) -> list[Track]:
        """Busca pistas candidatas en la plataforma de destino."""
        return await self._transfer_runner.search_candidates(platform, query, limit)

    async def add_track_to_remote(
        self, platform: str, playlist_id: str, track_id: str
    ) -> tuple[bool, str]:
        """Inserta una pista en una playlist remota ya existente."""
        return await self._transfer_runner.add_track_to_remote(platform, playlist_id, track_id)

    def remember_resolution(
        self, name: str, artist: str, platform: str, track_id: str, *, isrc: str = "",
        source: Track | None = None,
    ) -> None:
        """Persiste en caché una resolución manual de alternativa."""
        self._transfer_runner.remember_resolution(
            name, artist, platform, track_id, isrc=isrc, source=source
        )

    async def append_remote_tracks(self, platform: str, playlist_id: str, tracks: list[Track]) -> int:
        return await self._transfer_runner.append_remote_tracks(platform, playlist_id, tracks)

    async def create_remote_playlist(
        self, platform: str, title: str, track_ids: list[str], description: str = ""
    ) -> tuple[bool, str, int, list[str]]:
        """Crea una playlist remota en la plataforma indicada."""
        return await self._transfer_runner.create_remote_playlist(
            platform, title, track_ids, description
        )

    async def delete_remote_playlist(self, platform: str, playlist_id: str) -> tuple[bool, str]:
        """Elimina una playlist remota en la plataforma indicada."""
        return await self._transfer_runner.delete_remote_playlist(platform, playlist_id)

    def download_tracks(
        self,
        tracks: list[Track],
        *,
        audio_format: str = "",
        destination_dir: str = "",
        playlist_name: str = "",
        platform: str = "",
    ) -> asyncio.Task:
        """Lanza la descarga de una lista arbitraria de pistas."""
        return self._download_runner.download_tracks(
            tracks,
            audio_format=audio_format,
            destination_dir=destination_dir,
            playlist_name=playlist_name,
            platform=platform,
        )

    def cancel_downloads(self) -> None:
        """Marca la descarga en curso para detenerse tras la pista actual."""
        self._download_runner.cancel_downloads()

    def pause_downloads(self) -> None:
        """Pausa la cola de descargas preservando el archivo parcial."""
        self._download_runner.pause_downloads()

    def resume_downloads(self) -> Optional[asyncio.Task]:
        """Reanuda la cola de descargas pausada."""
        return self._download_runner.resume_downloads()

    def retry_downloads(self, entries: list[dict], *, audio_format: str = "") -> Optional[asyncio.Task]:
        """Reintenta las entradas fallidas o faltantes indicadas."""
        return self._download_runner.retry_downloads(entries, audio_format=audio_format)

    async def research_download(self, entry: dict, *, audio_format: str = "") -> dict:
        """Busca candidatos alternativos en YouTube para una entrada fallida."""
        return await self._download_runner.research_download(entry, audio_format=audio_format)

    def download_candidate(
        self, track: Track, video_id: str, *, audio_format: str = ""
    ) -> Optional[asyncio.Task]:
        """Descarga un candidato concreto elegido manualmente."""
        return self._download_runner.download_candidate(
            track, video_id, audio_format=audio_format
        )

    def _collect_download_missing(self, selected: list[Track]) -> None:
        self._download_runner._collect_download_missing(selected)

    def _write_download_manifest(
        self, target_dir, playlist_name: str, platform: str,
        selected: list[Track], writer, reader=None,
    ) -> None:
        self._download_runner._write_download_manifest(
            target_dir, playlist_name, platform, selected, writer, reader=reader
        )
