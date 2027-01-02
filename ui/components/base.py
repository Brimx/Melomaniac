"""ui/components/base.py — Utilidades sin aspecto visual: tareas, montaje, actualización segura y formato."""

from __future__ import annotations

import asyncio
from typing import Any, Callable

import flet as ft

from core.i18n import t

_DEBOUNCE_TASKS: dict[Any, asyncio.Task] = {}

_BG_TASKS: set[asyncio.Task] = set()


def haptic(page: ft.Page | None, kind: str = "light") -> None:
    """Dispara respuesta háptica nativa en Android (no-op seguro en escritorio).

    Intensidades soportadas: ``"selection"``, ``"light"``, ``"medium"``, ``"heavy"``.
    Vibra con ``NativeHaptics`` (vibrador del sistema) y recurre a
    ``ft.HapticFeedback`` solo si no está disponible o devuelve ``False``.
    Respeta la preferencia ``settings_store.get_haptic_feedback()``.
    """
    if page is None:
        return
    try:
        from services import settings_store as _ss
        from ui.mobile import is_android

        if not is_android(page) or not _ss.get_haptic_feedback():
            return
    except Exception:
        return
    hf = getattr(page, "_haptic_service", None)
    if hf is None:
        hf_cls = getattr(ft, "HapticFeedback", None)
        if hf_cls is None:
            return
        try:
            hf = hf_cls()
            services = getattr(page, "services", None)
            if isinstance(services, list):
                services.append(hf)
            setattr(page, "_haptic_service", hf)
            safe_update(page)
        except Exception:
            return
    native = _native_haptics(page)
    method_name = {
        "selection": "selection_click",
        "light": "light_impact",
        "medium": "medium_impact",
        "heavy": "heavy_impact",
    }.get(kind, "light_impact")
    fn = getattr(hf, method_name, None)

    async def _fire() -> None:
        if native is not None:
            try:
                if await native.vibrate(kind):
                    return
            except Exception:
                pass
        if not callable(fn):
            return
        try:
            res = fn()
            if asyncio.iscoroutine(res):
                await res
        except Exception:
            pass

    try:
        run_task = getattr(page, "run_task", None)
        if callable(run_task):
            run_task(_fire)
        else:
            coro = _fire()
            if spawn_task(coro) is None:
                coro.close()
    except Exception:
        pass


def _native_haptics(page: ft.Page) -> Any:
    """Instancia única de ``NativeHaptics`` por página; ``None`` si la extensión no está."""
    svc = getattr(page, "_native_haptics", None)
    if svc is None:
        try:
            from flet_media3_audio import NativeHaptics

            svc = NativeHaptics()
            services = getattr(page, "services", None)
            if isinstance(services, list):
                services.append(svc)
            setattr(page, "_native_haptics", svc)
            safe_update(page)
        except Exception:
            return None
    return svc


def spawn_task(coro: Any) -> asyncio.Task | None:
    """Crea una tarea asyncio reteniendo su referencia hasta que finalice."""
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except RuntimeError:
        if hasattr(coro, "close"):
            try:
                coro.close()
            except Exception:
                pass
        return None
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task


def control_page(ctrl: ft.Control | None) -> ft.Page | None:
    """Devuelve ``ctrl.page`` o ``None`` si el control aún no está montado en Flet."""
    if ctrl is None:
        return None
    try:
        return ctrl.page
    except Exception:
        return None


def is_mounted(control: object) -> bool:
    """Devuelve True solo si el control sigue adjunto a una Page de Flet."""
    return control_page(control) is not None  # type: ignore[arg-type]


def safe_update(control: object) -> bool:
    """Actualiza el control solo si está montado en una Page; ignora desconexiones."""
    if not is_mounted(control):
        return False
    try:
        control.update()
        return True
    except Exception:
        return False


def debounce(key: Any, fn: Callable[[], None], delay: float = 0.25) -> None:
    """Ejecuta ``fn`` una vez tras ``delay``; cancela la llamada previa de ``key``.

    Se usa en buscadores de diálogos que reconstruyen listas de controles.
    Si no hay loop activo, ejecuta de inmediato para no perder el evento.
    """
    previous = _DEBOUNCE_TASKS.get(key)
    if previous is not None and not previous.done():
        previous.cancel()

    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        fn()
        return

    async def _run() -> None:
        try:
            await asyncio.sleep(delay)
        except asyncio.CancelledError:
            return
        finally:
            if _DEBOUNCE_TASKS.get(key) is asyncio.current_task():
                _DEBOUNCE_TASKS.pop(key, None)
        try:
            fn()
        except Exception:
            pass

    _DEBOUNCE_TASKS[key] = loop.create_task(_run())


def fmt_ms(ms: int | None) -> str:
    """Duración ``m:ss`` a partir de milisegundos (``0:00`` si es 0)."""
    sec = max(0, int(ms or 0) // 1000)
    minutes, seconds = divmod(sec, 60)
    return f"{minutes}:{seconds:02d}"


def mini_view(page: object) -> object | None:
    """Vista del mini reproductor activo en ``page``; ``None`` en la ventana principal."""
    view = getattr(page, "_mini_view", None)
    return view if getattr(view, "is_mini_view", False) is True else None


def limit_label(shown: int, total: int) -> str:
    """Texto de ayuda canónico para listas de diálogo truncadas."""
    return (
        t("components.widgets.limit_label", shown=shown, total=total)
        if shown < total else ""
    )


def compact_ui() -> bool:
    """¿La sesión actual es compacta? Para controles que se crean sin ``page``."""
    from ui.mobile import is_compact

    try:
        page = ft.context.page
    except Exception:
        page = None
    return is_compact(page)
