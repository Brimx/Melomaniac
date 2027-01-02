"""
╔══════════════════════════════════════════════════════════════════════╗
║                         Melomaniac v5.13.0                           ║
║                 Transferencia Universal de Playlists                 ║
╚══════════════════════════════════════════════════════════════════════╝

Punto de entrada: compone el estado, los servicios de plataforma,
la autenticación y la UI Flet.
También coordina la comprobación de actualizaciones y el cierre de recursos.
La versión se define en `core.config.APP_VERSION`.
"""

import asyncio
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

# Punto de referencia para medir el arranque completo (imports + UI) cuando
# MELOMANIAC_STARTUP_LOG=1. No altera el comportamiento normal.
_PROCESS_T0 = time.perf_counter()

# Escritorio usa libmpv (MpvAudioBackend) en lugar de flet_audio, así que el
# cliente ligero ("light") es suficiente y evita cargar plugins innecesarios.
# Debe fijarse antes de que flet_desktop resuelva el flavor al arrancar.
os.environ.setdefault("FLET_DESKTOP_FLAVOR", "light")
if sys.platform == "win32":
    # Impeller retiene ~1 GB en flet.exe con gráficas Intel (Skia: ~0,3 GB) y
    # pinta lo mismo. Medido el 2026-12-25 con Flet 1.1.4.
    os.environ.setdefault("FLET_NO_IMPELLER", "true")
if sys.platform.startswith("linux"):
    # Impeller (renderer por defecto desde Flet 1.1.4) deja la ventana en
    # negro en VMs y renderizado por software (Xvfb/llvmpipe), como el test
    # del catálogo de AppImage. Skia funciona en todos los escritorios.
    os.environ.setdefault("FLET_NO_IMPELLER", "true")
    # Evita que el embedder GTK de Flet active ATK/AT-SPI sobre un socket sin
    # plug_id (`atk_socket_embed: assertion 'plug_id != NULL' failed`), que en
    # Hyprland/Wayland puede bloquear el hilo GTK y disparar el diálogo ANR.
    os.environ.setdefault("NO_AT_BRIDGE", "1")
    # El Python empaquetado busca el bundle CA en rutas de Ubuntu; en otras
    # distros la descarga del cliente Flet de primer uso falla por SSL.
    if "SSL_CERT_FILE" not in os.environ:
        for _ca_file in (
            "/etc/ssl/certs/ca-certificates.crt",
            "/etc/pki/tls/certs/ca-bundle.crt",
            "/etc/pki/ca-trust/extracted/pem/tls-ca-bundle.pem",
            "/etc/ssl/cert.pem",
        ):
            if os.path.isfile(_ca_file):
                os.environ["SSL_CERT_FILE"] = _ca_file
                break

from core.platform import ensure_android_ca_bundle as _ensure_android_ca_bundle, set_android_runtime
from core.platform import is_android as _is_android_startup
from core.platform import return_freed_memory_to_os as _return_freed_memory_to_os

_return_freed_memory_to_os()

if _is_android_startup():
    _ensure_android_ca_bundle()

if __name__ == "__main__" and sys.argv[1:2] == ["--tray"]:
    from services.desktop_tray import main as run_tray

    raise SystemExit(run_tray(sys.argv[2] if len(sys.argv) > 2 else "auto"))

if __name__ == "__main__" and sys.argv[1:2] == ["--background"]:
    from services.desktop_tray import main as run_tray

    raise SystemExit(run_tray(sys.argv[2] if len(sys.argv) > 2 else "auto", background=True))

if __name__ == "__main__" and "--sync-once" in sys.argv[1:]:
    from core.sync_runtime import main as run_sync_cli

    raise SystemExit(run_sync_cli())

if __name__ == "__main__" and "--audio-selftest" in sys.argv[1:]:
    from services.mpv_audio_backend import audio_selftest

    raise SystemExit(audio_selftest())

import flet as ft

from core import i18n
from core.i18n import t
from services import settings_store, ui_hibernation
from services.authentication import ensure_config_dir, load_runtime_env
from ui.mobile import (
    is_android,
    is_compact,
    parse_mobile_args,
    set_mobile_preview,
)
from ui.theme.fonts import build_font_registry
from ui.theme.tokens import BG_LIST, WINDOW_MIN_H, WINDOW_MIN_W

# Dimensión solicitada por `--mobile` / `--mobile=WxH` en escritorio.
_MOBILE_PREVIEW_SIZE: tuple[int, int] | None = None
_SINGLE_INSTANCE = None


def _default_arm_force_exit(delay_s: float = 4.0) -> None:
    """Arma el temporizador de salida forzada al inicio del cierre en escritorio."""
    import threading as _threading

    def _force_exit() -> None:
        time.sleep(delay_s)
        os._exit(0)

    _threading.Thread(target=_force_exit, daemon=True, name="force-exit").start()


def _mount_scaled(page: ft.Page, content: ft.Control) -> None:
    """Deja ``content`` como única raíz de la página, con la escala de interfaz aplicada."""
    from ui.components.widgets import sync_ui_scale_viewport

    scale_host = ft.Container(content=content, left=0, right=0, top=0, bottom=0)
    page._ui_scale_host = scale_host  # type: ignore[attr-defined]
    # Capa hermana del mini reproductor: se alterna `visible`, sin mover controles.
    mini_host = ft.Container(visible=False, left=0, right=0, top=0, bottom=0)
    page._mini_host = mini_host  # type: ignore[attr-defined]
    sync_ui_scale_viewport(page)
    page.controls.clear()
    page.add(ft.Stack(
        [scale_host, mini_host], expand=True, clip_behavior=ft.ClipBehavior.HARD_EDGE
    ))


async def _choose_language(page: ft.Page) -> None:
    """Primera ejecución: el idioma se elige antes de construir la app, sin reiniciar."""
    from ui.components.widgets import sync_ui_scale_viewport
    from ui.setup.onboarding import OnboardingView

    def _on_resize(_e=None) -> None:
        # El tamaño real llega después del primer dibujo; la app aún no lo atiende.
        sync_ui_scale_viewport(page)
        page.update()

    chosen = asyncio.Event()
    page.on_resize = _on_resize
    _mount_scaled(page, OnboardingView(page, on_close=chosen.set, phase="language"))
    try:
        await chosen.wait()
    finally:
        page.on_resize = None
    page.controls.clear()


async def run_hard_cleanup(
    app_inst,
    state_inst,
    auth_inst,
    service_inst,
    *,
    page,
    shutdown_event: asyncio.Event,
    shutdown_once: list[bool],
    on_android: bool,
    pending_tasks: list | None = None,
    background_jobs=None,
    single_instance=None,
    arm_force_exit=None,
) -> None:
    """Protocolo de limpieza profunda tolerante a fallos parciales.

    Arma el temporizador de respaldo en escritorio antes de cualquier paso que
    pueda fallar y garantiza ``shutdown_event.set()`` en ``finally`` para que la
    ventana nunca quede sin responder al botón X.
    """
    if shutdown_once[0]:
        shutdown_event.set()
        return
    shutdown_once[0] = True
    if not on_android:
        try:
            (arm_force_exit or _default_arm_force_exit)()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
    try:
        pending = [task for task in (pending_tasks or ()) if task is not None]
        for task in pending:
            try:
                task.cancel()
            except Exception:
                pass
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)

        if hasattr(getattr(app_inst, "library_state", None), "cancel_pending"):
            try:
                await app_inst.library_state.cancel_pending()
            except Exception:  # pylint: disable=broad-exception-caught
                pass

        import_covers = getattr(app_inst, "import_covers", None)
        if import_covers is not None:
            try:
                await import_covers.close()
            except Exception:  # pylint: disable=broad-exception-caught
                pass

        try:
            recorder = getattr(getattr(state_inst, "insights", None), "recorder", None)
            if recorder is not None and callable(getattr(recorder, "close", None)):
                await asyncio.to_thread(recorder.close)
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            sync = getattr(getattr(state_inst, "insights", None), "sync", None)
            if sync is not None:
                await asyncio.to_thread(sync.stop)
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        if background_jobs is not None:
            try:
                await background_jobs.close()
            except Exception:  # pylint: disable=broad-exception-caught
                pass

        if single_instance is not None:
            try:
                await asyncio.to_thread(single_instance.close)
            except Exception:  # pylint: disable=broad-exception-caught
                pass

        try:
            for cb in state_inst.cb.values():
                cb.cancel()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            from services.covers import cover_breaker
            cover_breaker.cancel()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        try:
            from services import cover_warmer
            cover_warmer.stop()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            player_bar = getattr(app_inst, "player_bar", None)
            if player_bar is not None and hasattr(player_bar, "release"):
                try:
                    await player_bar.close_media_session()
                finally:
                    player_bar.release()
            for svc in list(getattr(page, "services", []) or []):
                rel = getattr(svc, "release", None)
                if callable(rel):
                    res = rel()
                    if asyncio.iscoroutine(res):
                        try:
                            await asyncio.wait_for(res, timeout=0.3)
                        except Exception:
                            pass
            win = getattr(page, "window", None)
            destroy = getattr(win, "destroy", None) or getattr(win, "close", None)
            if callable(destroy):
                res = destroy()
                if asyncio.iscoroutine(res):
                    try:
                        await asyncio.wait_for(res, timeout=0.5)
                    except Exception:
                        pass
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            from engine.download_search import cleanup_stream_temp_cache

            cleanup_stream_temp_cache()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            app_inst.stop()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            state_inst.cancel_lazy_scan()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            auth_reload = getattr(auth_inst, "_reload_task", None)
            if auth_reload and not auth_reload.done():
                auth_reload.cancel()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            current = asyncio.current_task()
            for task in asyncio.all_tasks():
                if task is current or task.done():
                    continue
                try:
                    name = task.get_name()
                    if "hard_cleanup" in name or "main" in name:
                        continue
                except AttributeError:
                    pass
                task.cancel()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        await asyncio.sleep(0.05)

        import gc
        gc.collect()

        try:
            library_state = getattr(app_inst, "library_state", None)
            if library_state is not None:
                await asyncio.to_thread(library_state.forget_local_index)
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            if hasattr(service_inst, "cleanup_sessions"):
                await asyncio.to_thread(service_inst.cleanup_sessions)
        except Exception:  # pylint: disable=broad-exception-caught
            pass

        try:
            from services.diag_log import shutdown_diag_logging
            shutdown_diag_logging()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
    finally:
        shutdown_event.set()

# Recursos empaquetados: fuentes, logotipo y clave pública de actualizaciones.
ASSETS_DIR = Path(__file__).resolve().parent / "resources"
FONTS_DIR  = ASSETS_DIR / "fonts"
if sys.platform.startswith("linux"):
    from ui.theme.fonts import enable_linux_cjk_fallback

    enable_linux_cjk_fallback(
        ASSETS_DIR / "fonts-linux",
        Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "melomaniac" / "fonts.conf",
    )


def build_oled_theme() -> ft.Theme:
    """Construye el tema OLED compartido por ``page.theme`` y ``page.dark_theme``."""
    from ui.components.widgets import build_accessibility_theme

    return build_accessibility_theme()


async def run_startup_update_check(page: ft.Page) -> bool:
    """Comprueba actualizaciones al arrancar si la preferencia está activa."""
    if not bool(getattr(settings_store, "get_check_updates_on_start", lambda: False)()):
        return False
    try:
        from services.update_flow import check_update
        from services.updater import SYSTEM_CHANNELS, Channel
        from ui.components.widgets import notify
        from ui.dialogs.update_dialog import open_update_dialog

        plan = await check_update(timeout_sec=4.0)
        if plan.checked and plan.has_update:
            channel = getattr(plan, "channel", None)
            is_manual_channel = channel in SYSTEM_CHANNELS or channel is Channel.SOURCE
            if getattr(plan, "signed", None) is False and not is_manual_channel:
                return False
            action_lbl = (
                t("app.update_banner.action_update")
                if plan.can_auto_update
                else t("app.update_banner.action_view")
            )
            notify(
                page,
                t("app.update_banner.available", version=plan.latest_version),
                action=action_lbl,
                on_action=lambda _e, p=plan: open_update_dialog(page, p),
            )
            return True
    except Exception:
        pass
    return False


async def main(page: ft.Page) -> None:
    """
    Función principal asíncrona de la aplicación j.
    
    Inicializa y orquesta todos los componentes del sistema:
    - Configuración de la ventana y tema visual
    - Instanciación de servicios (APIs, estado, UI, autenticación)
    - Establecimiento de referencias bidireccionales entre componentes
    - Configuración de ciclo de vida y limpieza de recursos
    
    Args:
        page: Instancia de página Flet que representa la ventana de la aplicación.
    
    Raises:
        asyncio.CancelledError: Capturado silenciosamente durante el cierre normal.
        Exception: Cualquier excepción no manejada fuerza salida del sistema.
    
    Note:
        Esta función implementa un patrón de limpieza profunda (hard_cleanup)
        para garantizar la liberación completa de recursos del sistema operativo,
        previniendo procesos huérfanos y fugas de memoria.
    """
    try:
        config_dir = ensure_config_dir()
        from services.crash_report import (
            install_crash_hooks,
            record_asyncio_exception,
        )
        from services.diag_log import install_diag_logging

        install_crash_hooks(config_dir)
        install_diag_logging(config_dir)
        load_runtime_env()
        i18n.set_language(settings_store.get_language())
        # ──────────────────────────────────────────────────────────────
        # CONFIGURACIÓN DE VENTANA Y TEMA
        # ──────────────────────────────────────────────────────────────
        # Establece dimensiones, colores y comportamiento visual de la
        # ventana principal de la aplicación.
        
        mobile_size = _MOBILE_PREVIEW_SIZE or parse_mobile_args()
        if mobile_size is not None:
            set_mobile_preview(True)

        on_android = is_android(page)
        set_android_runtime(on_android)
        if on_android:
            from services.mobile.ytmusic_locales import enable_packaged_ytmusic_locales

            enable_packaged_ytmusic_locales()
        else:
            from engine.download_paths import register_bin_dir

            register_bin_dir(Path(config_dir) / "bin")
        compact_mode = is_compact(page) or mobile_size is not None

        page.title             = "Melomaniac"
        page.bgcolor           = BG_LIST
        page.padding           = 0
        page.spacing           = 0
        if not on_android:
            if mobile_size is not None:
                mw, mh = mobile_size
                page.width = mw
                page.height = mh
                page.window.width = mw
                page.window.height = mh
                page.window.min_width = min(320, mw)
                page.window.min_height = min(560, mh)
                page.window.title_bar_hidden = False
                page.window.title_bar_buttons_hidden = False
            else:
                page.width             = 1200
                page.height            = 650
                page.window.min_width  = WINDOW_MIN_W
                page.window.min_height = WINDOW_MIN_H
                page.window.title_bar_hidden = not compact_mode
                page.window.title_bar_buttons_hidden = (not compact_mode) and (sys.platform != "darwin")
        from ui.theme.tokens import is_light_theme, reload_theme_live
        if settings_store.get_theme() == "system":
            reload_theme_live(page, "system")
        from ui.theme.tokens import BG_LIST as _BG_LIST_ACTIVE
        page.bgcolor           = _BG_LIST_ACTIVE
        page.theme_mode        = ft.ThemeMode.LIGHT if is_light_theme() else ft.ThemeMode.DARK

        def _exception_handler(loop, context: dict) -> None:
            """
            Manejador personalizado de excepciones del event loop asyncio.
            
            Filtra excepciones benignas relacionadas con el cierre de conexiones
            y shutdown del sistema, evitando logs innecesarios y permitiendo
            un cierre limpio de la aplicación.
            
            Args:
                loop: Event loop de asyncio.
                context: Diccionario con información de la excepción.
            
            Note:
                Ignora ConnectionResetError, BrokenPipeError y mensajes de
                shutdown para evitar ruido en logs durante el cierre normal.
            """
            exc = context.get("exception")
            if isinstance(exc, (ConnectionResetError, BrokenPipeError)):
                return
            msg = context.get("message", "")
            if "_call_connection_lost" in msg or "shutdown" in msg:
                return
            try:
                record_asyncio_exception(context, config_dir=config_dir)
            except Exception:
                pass
            loop.default_exception_handler(context)

        asyncio.get_event_loop().set_exception_handler(_exception_handler)

        # ──────────────────────────────────────────────────────────────
        # CONFIGURACIÓN DE FUENTES Y TEMA
        # ──────────────────────────────────────────────────────────────
        # Carga IBM Plex Sans desde recursos locales y registra el alias CJK
        # si existe una fuente Noto compatible empaquetada o instalada.
        
        page.fonts = build_font_registry(FONTS_DIR)
        oled_theme = build_oled_theme()
        page.theme = oled_theme
        page.dark_theme = oled_theme

        first_run = not settings_store.get_onboarding_done()
        if first_run:
            await _choose_language(page)

        # Pantalla de carga inmediata mientras se inicializan estado, SQLite y vistas.
        from ui.theme.tokens import ACCENT, TEXT_MUTED

        logo_file = ASSETS_DIR / ("logo-dark.png" if is_light_theme() else "logo-light.png")
        splash_items: list[ft.Control] = []
        if logo_file.is_file():
            splash_items.append(
                ft.Image(src=str(logo_file), width=56, height=56, fit=ft.BoxFit.CONTAIN)
            )
        splash_items.append(
            ft.ProgressRing(width=20, height=20, stroke_width=2.5, color=ACCENT)
        )
        splash_items.append(
            ft.Text(t("app.loading"), size=13, color=TEXT_MUTED)
        )
        boot_splash = ft.Container(
            expand=True,
            bgcolor=BG_LIST,
            alignment=ft.Alignment.CENTER,
            content=ft.Column(
                controls=splash_items,
                alignment=ft.MainAxisAlignment.CENTER,
                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                spacing=14,
                tight=True,
            ),
        )
        page.add(boot_splash)
        await asyncio.sleep(0)

        # ──────────────────────────────────────────────────────────────
        # INICIALIZACIÓN DE COMPONENTES DEL SISTEMA
        # ──────────────────────────────────────────────────────────────
        # Fuente única: PLATFORM_ORDER viene de core/config.
        # AppState es quien crea los CircuitBreakers (single source) y
        # MusicApiService reutiliza la misma instancia para evitar Task leaks
        # de breakers huérfanos (regla 1). Se crea State primero con service
        # temporal None y luego se inyecta el Service.

        from core.insights import MusicInsights
        from core.jobs import JobJournal
        from core.state import AppState
        from core.sync_runtime import make_runner, watch_schedule
        from services.api_service import MusicApiService
        from ui.shell.main_ui import PlaylistManagerUI

        state = AppState(
            service=None,  # type: ignore[arg-type]
            job_journal=JobJournal(config_dir / "jobs.sqlite3"),
        )
        service = MusicApiService(state.cb)
        state.service = service
        state.insights = MusicInsights(state.job_journal, session_details=service.session_details)
        state.playlist_sync = make_runner(service, state.job_journal)
        ui           = PlaylistManagerUI(page, state)
        if getattr(ui, "player_bar", None) is not None:
            ui.player_bar.listening = state.insights.recorder
            ui.player_bar.listening.rate = ui.player_bar.get_audio_effects().speed
        sync_task = None
        library_task = None

        async def _load_library(library_state) -> None:
            # Primero los catálogos pequeños de todas las sesiones verificadas.
            ready = []
            from core.library_models import LibraryLoadState
            from services import settings_store as _ss

            no_creds = getattr(state, "auth_no_credentials", None) or {}
            for platform in state.PLATFORMS:
                if state.auth_session_ok.get(platform) is not True:
                    # Conservar la caché local cuando el usuario cerró sesión sin borrar datos;
                    # la purga explícita se hace desde Config -> Conexiones si elige borrar caché.
                    continue
                snapshot = await library_state.sync_source(platform)
                if snapshot.state == LibraryLoadState.READY:
                    ready.append(platform)
            if on_android and ready:
                # El contenido de cada playlist puede esperar a que la app esté asentada.
                await asyncio.sleep(20)
            for platform in ready:
                if state.auth_session_ok.get(platform) is True:
                    try:
                        await library_state.hydrate_source(platform)
                    except Exception as exc:
                        state.log(f"[WARN] Biblioteca {platform} ({type(exc).__name__})")


        async def _check_follows() -> None:
            from ui.views.sync_view import announce_runs

            await watch_schedule(
                state.playlist_sync, service, on_run=lambda results: announce_runs(ui, results),
                on_error=lambda name: state.log(f"[WARN] sync scheduler ({name})"),
            )

        async def _bg_prune_cover_cache() -> None:
            try:
                from services.cover_cache import prune_cover_cache
                await asyncio.to_thread(prune_cover_cache)
            except Exception as exc:
                state.log(f"[WARN] Poda de caché de portadas falló: {exc}")

        page.run_task(_bg_prune_cover_cache)
        # inyección tardía library_state -> service (respeta capas)
        try:
            lib_state = getattr(ui, "library_state", None)
            if lib_state is not None and hasattr(lib_state, "set_service"):
                lib_state.set_service(service)
                # re-crea LibraryView con service real si el placeholder usó None
                if hasattr(ui, "_panel_biblioteca") and ui._panel_biblioteca.__class__.__name__ != "LibraryView":
                    from services.library_state import LibraryState as _LS
                    from ui.views.library_view import LibraryView as _LV
                    ui.library_state = _LS(service, cover_jobs=getattr(ui, "import_covers", None))
                    ui._panel_biblioteca = _LV(page, ui.library_state, service)
                    # reemplaza en stack
                    ui._module_panels[1] = ui._panel_biblioteca
                    ui._module_stack.controls[1] = ui._panel_biblioteca
        except Exception:
            pass
        from ui.setup.auth_manager import AuthManager

        auth_manager = AuthManager(page, service, state)

        # ──────────────────────────────────────────────────────────────
        # ESTABLECIMIENTO DE REFERENCIAS BIDIRECCIONALES
        # ──────────────────────────────────────────────────────────────
        # Conecta auth_manager con service y ui para permitir comunicación
        # bidireccional durante flujos de autenticación y actualización de UI.
        
        ui.auth_manager       = auth_manager
        service.auth_manager  = auth_manager
        state.on_auth_failure = auth_manager.record_operation_failure

        # Pila raíz: la app y, encima, la bienvenida (primera ejecución o
        # reabierta desde Config). Al cerrar se retira el overlay.
        root_stack = ft.Stack([ui.root], expand=True, fit=ft.StackFit.EXPAND)
        _mount_scaled(page, root_stack)
        background_jobs = None
        if on_android and getattr(ui, "player_bar", None) is not None:
            from ui.mobile.background_jobs import BackgroundJobs

            background_jobs = BackgroundJobs(state, page, ui.player_bar.background_jobs)

        def show_onboarding(phase: str = "full") -> None:
            from ui.setup.onboarding import OnboardingView

            def _close() -> None:
                if overlay in root_stack.controls:
                    root_stack.controls.remove(overlay)
                    ui._dismiss_onboarding = None
                    page.update()

            bg_mode = "disco"
            if hasattr(settings_store, "get_bg_mode"):
                try:
                    bg_mode = settings_store.get_bg_mode()
                except Exception:
                    bg_mode = "disco"
            overlay = OnboardingView(
                page, on_connect=auth_manager.open_wizard, on_close=_close,
                bg_mode=bg_mode, state=state, phase=phase,
            )
            root_stack.controls.append(overlay)
            ui._dismiss_onboarding = _close
            page.update()

        ui.on_show_welcome = show_onboarding
        from core.config import APP_VERSION

        if first_run:
            settings_store.set_last_seen_whats_new_version(APP_VERSION)
            show_onboarding("tour")
        else:
            from core.whats_new import should_show_whats_new

            last_seen = settings_store.get_last_seen_whats_new_version()
            if should_show_whats_new(
                APP_VERSION,
                last_seen,
                onboarding_done=True,
            ):
                from ui.dialogs.whats_new_dialog import open_whats_new_dialog

                settings_store.set_last_seen_whats_new_version(APP_VERSION)
                open_whats_new_dialog(
                    page, version=APP_VERSION, last_seen_version=last_seen
                )

        if os.environ.get("MELOMANIAC_STARTUP_LOG") == "1":
            print(
                f"[STARTUP] UI lista en {time.perf_counter() - _PROCESS_T0:.2f}s",
                flush=True,
            )

        async def _startup() -> None:
            """Verifica todas las sesiones e inicializa tareas de fondo después de montar la UI."""
            nonlocal sync_task, library_task
            if getattr(ui, "player_bar", None) is not None and not _shutdown_once[0]:
                audio_backend = getattr(ui.player_bar, "audio", None)
                if callable(getattr(audio_backend, "ensure_initialized", None)):
                    asyncio.create_task(asyncio.to_thread(audio_backend.ensure_initialized))
                try:
                    await asyncio.to_thread(state.insights.start)
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    state.log(f"[WARN] insights ({type(exc).__name__})")
            if not _shutdown_once[0]:
                try:
                    await state.load_recoverable_jobs()
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    state.log(f"[WARN] recoverable_jobs ({type(exc).__name__})")
            await auth_manager.run_startup_check()
            if not _shutdown_once[0]:
                sync_task = asyncio.create_task(_check_follows())
            library_state = getattr(ui, "library_state", None)
            if not on_android:
                from services import desktop_integration
                await asyncio.to_thread(desktop_integration.auto_sync_if_installed)
            if library_state is not None and not _shutdown_once[0]:
                library_task = asyncio.create_task(_load_library(library_state))
            state.notify()
            asyncio.create_task(run_startup_update_check(page))
            if not on_android:
                try:
                    from engine.download_paths import check_external_dependencies
                    from services.ffmpeg_installer import (
                        can_auto_install_ffmpeg,
                        ffmpeg_auto_install_due,
                        install_ffmpeg,
                        record_ffmpeg_auto_install_failed,
                        register_managed_bin_dir,
                    )
                    from ui.components.widgets import notify

                    register_managed_bin_dir()
                    deps = await asyncio.to_thread(check_external_dependencies)
                    missing = [d.name for d in deps if d.required and not d.available]
                    ffmpeg_missing = any(
                        d.name == "FFmpeg" and d.required and not d.available
                        for d in deps
                    )

                    async def _auto_install_ffmpeg() -> None:
                        """Instala FFmpeg al arrancar sin bloquear la UI."""
                        state.log(f"[INFO] {t('config.about.deps_installing_ffmpeg')}")
                        notify(page, t("config.about.deps_installing_ffmpeg"))
                        last_bucket = -1

                        def _prog(done: int, total: int) -> None:
                            nonlocal last_bucket
                            if total <= 0:
                                return
                            bucket = int(done * 100 / total) // 25
                            if bucket > last_bucket:
                                last_bucket = bucket
                                state.log(
                                    t(
                                        "config.about.deps_install_ffmpeg_progress",
                                        pct=bucket * 25,
                                    )
                                )

                        try:
                            res = await install_ffmpeg(on_progress=_prog)
                        except Exception as exc:  # pylint: disable=broad-exception-caught
                            record_ffmpeg_auto_install_failed()
                            state.log(f"[WARN] FFmpeg: {exc}")
                            notify(
                                page,
                                t("config.about.deps_missing_warn", deps="FFmpeg"),
                                kind="warn",
                            )
                            return
                        if res.ok:
                            state.log("[INFO] FFmpeg instalado automáticamente al arrancar")
                            notify(
                                page,
                                t("config.about.deps_install_ffmpeg_done"),
                                kind="success",
                            )
                        else:
                            record_ffmpeg_auto_install_failed()
                            state.log(f"[WARN] FFmpeg: {res.error}")
                            notify(
                                page,
                                (res.error or t("config.about.deps_missing_warn", deps="FFmpeg"))[:160],
                                kind="error",
                            )

                    if ffmpeg_missing and ffmpeg_auto_install_due():
                        asyncio.create_task(_auto_install_ffmpeg())
                    elif ffmpeg_missing and can_auto_install_ffmpeg():
                        state.log(
                            "[INFO] FFmpeg: la instalación automática ya falló hoy; "
                            "se reintenta mañana o desde Configuración"
                        )
                    elif missing:
                        msg = t("config.about.deps_missing_warn", deps=", ".join(missing))
                        state.log(f"[WARN] {msg}")
                        notify(page, msg, kind="warn")
                except Exception:  # pylint: disable=broad-exception-caught
                    pass
            auto_close = float(os.environ.get("MELOMANIAC_AUTO_CLOSE_S") or 0)
            if auto_close > 0:
                await asyncio.sleep(auto_close)
                await _on_close(None)

        asyncio.create_task(_startup())

        shutdown_event = asyncio.Event()
        _shutdown_once = [False]

        async def hard_cleanup(app_inst, state_inst, auth_inst, service_inst) -> None:
            await run_hard_cleanup(
                app_inst,
                state_inst,
                auth_inst,
                service_inst,
                page=page,
                shutdown_event=shutdown_event,
                shutdown_once=_shutdown_once,
                on_android=on_android,
                pending_tasks=[sync_task, library_task],
                background_jobs=background_jobs,
                single_instance=_SINGLE_INSTANCE,
            )

        closing_to_tray = False

        async def _close_desktop() -> None:
            nonlocal closing_to_tray
            if _shutdown_once[0] or closing_to_tray:
                return
            ui.mini.save_geometry()
            if mobile_size is not None or not settings_store.get_close_to_tray():
                if mobile_size is None and settings_store.get_background_sync():
                    from services.desktop_tray import start_background

                    try:
                        start_background(config_dir)
                    except OSError as exc:
                        state.log(f"[WARN] background ({type(exc).__name__})")
                await _on_close(None)
                return
            from services import desktop_tray
            from ui.components.widgets import notify

            closing_to_tray = True
            process = None
            asleep = None
            try:
                process = await desktop_tray.launch(config_dir)
                page.window.visible = False
                page.update()
                bar = getattr(ui, "player_bar", None)
                if ui_hibernation.can_sleep(bar):
                    # Sin ventana, la música y los controles siguen en Python.
                    ui.set_ui_suspended(True)
                    bar.set_window_focused(False)
                    state.insights.recorder.checkpoint()
                    asleep = await ui_hibernation.sleep()
                action = await desktop_tray.wait_for_handoff(process, state, asleep, bar)
                if asleep is not None and action != "quit" and not await ui_hibernation.wake(_resume_ui):
                    await _restart(action)
                    return
                if action in ("open", "downloads"):
                    # Desde la bandeja se vuelve siempre a la ventana principal.
                    await ui.mini.exit()
                    page.window.visible = True
                    page.window.minimized = False
                    if action == "downloads":
                        ui._select_module(2)
                    page.update()
                    return
                if action == "detach":
                    # Evitar que la bandeja y la ventana disparen el mismo vencimiento.
                    if sync_task is not None:
                        sync_task.cancel()
                        await asyncio.gather(sync_task, return_exceptions=True)
                    process.stdin.write(b"detach\n")
                    await process.stdin.drain()
                await _on_close(None)
            except Exception as exc:
                state.log(f"[WARN] tray ({type(exc).__name__})")
                if not await ui_hibernation.wake(_resume_ui):
                    await _restart("open")
                    return
                page.window.visible = True
                page.update()
                notify(page, t("config.tray.unavailable"), kind="warn")
            finally:
                closing_to_tray = False
                if process is not None:
                    process.stdin.close()

        def _resume_ui() -> None:
            """Pone al día la ventana nueva tras hibernar."""
            ui.set_ui_suspended(False)
            ui.player_bar.set_window_focused(True)
            ui.player_bar._sync_ui()
            # El tema del sistema pudo cambiar sin nadie que avisara.
            on_brightness = page.on_platform_brightness_change
            if on_brightness is not None:
                brightness = page.platform_brightness
                on_brightness(SimpleNamespace(data=getattr(brightness, "value", brightness)))

        async def _restart(action: str) -> None:
            """La ventana no volvió: arrancar de nuevo sin perder cola ni posición."""
            state.log("[WARN] ui: la ventana no volvió; se reinicia la app")
            from services import desktop_tray

            try:
                ui.player_bar._persist_playback_state(sync=True, force=True)
                desktop_tray.relaunch(["--show-downloads"] if action == "downloads" else [])
            except Exception as exc:
                state.log(f"[WARN] relaunch ({type(exc).__name__})")
            await _on_close(None)

        async def _on_close(_) -> None:
            """
            Callback ejecutado al cerrar la ventana.
            
            Inicia el proceso de limpieza profunda de forma asíncrona
            para garantizar liberación ordenada de recursos.
            """
            await hard_cleanup(ui, state, auth_manager, service)

        def _on_window_state(e) -> None:
            ev_type = getattr(e, "type", None) or getattr(e, "data", None)
            ev_name = str(getattr(ev_type, "value", ev_type) or "").lower()
            if ev_name == "close":
                page.run_task(_close_desktop)
                return
            if ev_name == "hide" and ui.mini.transitioning:
                return  # ocultación del propio cambio de ventana: no se suspende nada
            ui.mini.on_window_event(ev_name)
            tb = getattr(ui, "_title_bar", None)
            if tb is not None and ev_name in ("maximize", "unmaximize", "restore"):
                tb.sync_maximized(ev_name == "maximize")
            if ev_name in ("hide", "minimize") and hasattr(ui, "set_ui_suspended"):
                ui.set_ui_suspended(True)
            elif ev_name in ("focus", "show", "restore") and hasattr(ui, "set_ui_suspended"):
                ui.set_ui_suspended(False)
            player = getattr(ui, "player_bar", None)
            if player is not None and hasattr(player, "set_window_focused"):
                if ev_name in ("blur", "hide", "minimize"):
                    player.set_window_focused(False)
                elif ev_name in ("focus", "show", "restore"):
                    player.set_window_focused(True)

        async def _on_lifecycle(event: ft.AppLifecycleStateChangeEvent) -> None:
            if background_jobs is not None:
                background_jobs.changed()
            if event.state == ft.AppLifecycleState.DETACH:
                await hard_cleanup(ui, state, auth_manager, service)
                return
            if event.state in (
                ft.AppLifecycleState.PAUSE,
                ft.AppLifecycleState.HIDE,
            ):
                state.insights.recorder.checkpoint()
                if hasattr(ui, "set_ui_suspended"):
                    ui.set_ui_suspended(True)
            elif event.state in (ft.AppLifecycleState.RESUME, ft.AppLifecycleState.SHOW):
                if hasattr(ui, "set_ui_suspended"):
                    ui.set_ui_suspended(False)
                player = getattr(ui, "player_bar", None)
                if player is not None:
                    player.reconcile_media_session()

        if on_android:
            page.on_app_lifecycle_state_change = _on_lifecycle
        else:
            page.window.prevent_close = True
            page.window.on_event = _on_window_state
            tb = getattr(ui, "_title_bar", None)
            if tb is not None:
                tb._on_close_cb = lambda: page.run_task(_close_desktop)
            if "--show-downloads" in sys.argv[1:]:
                ui._select_module(2)
            if _SINGLE_INSTANCE is not None:
                ui_loop = asyncio.get_running_loop()

                async def _bring_to_front(show_downloads: bool = False) -> None:
                    if ui_hibernation.request("downloads" if show_downloads else "open"):
                        return
                    try:
                        page.window.visible = True
                        page.window.minimized = False
                        to_front = getattr(page.window, "to_front", None)
                        if callable(to_front):
                            res = to_front()
                            if asyncio.iscoroutine(res):
                                await res
                        if show_downloads:
                            await ui.mini.exit()
                            ui._select_module(2)
                        page.update()
                    except Exception:
                        pass

                _SINGLE_INSTANCE.set_on_activate(
                    lambda dl: ui_loop.call_soon_threadsafe(
                        lambda show_dl=dl: ui_loop.create_task(_bring_to_front(show_dl))
                    )
                )
            page.update()
        page.on_close = _on_close
        await shutdown_event.wait()

    except asyncio.CancelledError:
        # Cierre normal de la aplicación, no requiere acción
        pass
    except Exception as exc:
        import traceback
        try:
            from services.crash_report import record_exception as _record_exc

            _record_exc("app.main", exc)
        except Exception:
            pass
        traceback.print_exc()
    finally:
        # Último recurso: forzar salida del proceso en escritorio (en Android lo gestiona el sistema)
        if not is_android(page):
            os._exit(0)


if __name__ == "__main__":
    _MOBILE_PREVIEW_SIZE = parse_mobile_args(sys.argv[1:])
    if _MOBILE_PREVIEW_SIZE is not None:
        set_mobile_preview(True)
    # El cargador de /bin/sh resuelve sus bibliotecas antes de leer el
    # lanzador de Flet. AppRun guardó la ruta del host antes de PyInstaller.
    if sys.platform == "linux" and "MELOMANIAC_HOST_LIBRARY_PATH" in os.environ:
        host_library_path = os.environ["MELOMANIAC_HOST_LIBRARY_PATH"]
        if host_library_path:
            os.environ["LD_LIBRARY_PATH"] = host_library_path
        else:
            os.environ.pop("LD_LIBRARY_PATH", None)
    elif sys.platform == "linux" and getattr(sys, "frozen", False):
        # Sin AppRun (paquetes nativos/tar), PyInstaller deja _internal al
        # frente de LD_LIBRARY_PATH y el cliente Flet heredaría su libstdc++
        # viejo, incapaz de cargar las librerías actuales de la distro.
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            entries = [
                entry
                for entry in os.environ.get("LD_LIBRARY_PATH", "").split(os.pathsep)
                if entry and os.path.abspath(entry) != os.path.abspath(meipass)
            ]
            if entries:
                os.environ["LD_LIBRARY_PATH"] = os.pathsep.join(entries)
            else:
                os.environ.pop("LD_LIBRARY_PATH", None)
    if not _is_android_startup() and _MOBILE_PREVIEW_SIZE is None:
        from services.authentication import CONFIG_DIR
        from services.tray_runtime import SingleInstanceGuard, stop_running_tray
        from services.updater import RELAUNCH_ENV

        show_dl = "--show-downloads" in sys.argv[1:]
        if not stop_running_tray(CONFIG_DIR, downloads=show_dl):
            raise SystemExit(0)
        _SINGLE_INSTANCE = SingleInstanceGuard(CONFIG_DIR)
        relaunched = os.environ.pop(RELAUNCH_ENV, None) is not None
        if not _SINGLE_INSTANCE.start(downloads=show_dl, wait_s=10.0 if relaunched else 0.0):
            raise SystemExit(0)
    if not _is_android_startup() and _MOBILE_PREVIEW_SIZE is None:
        ui_hibernation.install()
    try:
        ft.run(main)
    except (KeyboardInterrupt, asyncio.CancelledError):
        # Cierre por interrupción del usuario, salida limpia
        pass
