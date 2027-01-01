"""Hibernación en la bandeja: sin proceso gráfico, con Python (y la música) vivos.

Cierra ``flet.exe`` conservando la página en Python y, al volver, abre otro cliente
y le entrega la misma sesión. Todo lo que depende de piezas internas de Flet está
aquí; ``supported()`` apaga la función si no son las que se probaron.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import os
import signal
import weakref

import flet as ft
from flet.controls.context import _context_page
from flet.messaging.flet_socket_server import FletSocketServer
from flet.messaging.protocol import (
    Message,
    MessageAction,
    RegisterClientRequestBody,
    RegisterClientResponseBody,
)
from flet.messaging.session import Session
from flet.version import flet_version

from services import desktop_window

try:
    import flet_desktop
except ImportError:  # Android no lo incluye, y las vistas importan este módulo
    flet_desktop = None

TESTED_FLET = "1.1."
CONNECT_TIMEOUT_S = 20.0
_SERVER = "_FletSocketServer__"
_SESSION = "_Session__"
_WINDOW_STEP_S = 0.15
_SCROLL_INTERVAL_MS = 100
# Más que cualquier ``scroll_interval`` de las vistas, para que no se descarte el aviso.
_PROBE_STEP_S = 0.15
_GEOMETRY = ("width", "height", "left", "top")
# El cliente nuevo manda los suyos al registrarse y pisaría estos.
_WINDOW_FIELDS = _GEOMETRY + (
    "maximized", "min_width", "min_height", "max_width", "max_height", "resizable",
    "title_bar_hidden", "title_bar_buttons_hidden", "prevent_close", "always_on_top",
)

_current: "Hibernator | None" = None


def supported() -> bool:
    return (
        flet_desktop is not None
        and str(flet_version).startswith(TESTED_FLET)
        and callable(getattr(FletSocketServer, _SERVER + "on_message", None))
        and callable(getattr(FletSocketServer, "send_message", None))
        and _SERVER + "running_tasks" in FletSocketServer.__init__.__code__.co_names
        and all(
            callable(getattr(Session, name, None))
            for name in (
                "apply_page_patch", "invoke_method", _SESSION + "cancel_method_calls",
                _SESSION + "get_update_control_patch",
            )
        )
        and callable(getattr(flet_desktop, "open_flet_view_async", None))
    )


def _remove(path: str | None) -> None:
    if path:
        with contextlib.suppress(OSError):
            os.remove(path)


async def _kill(process, pid_file: str | None) -> None:
    # En macOS ``process`` es ``open -W``: el cliente es el del archivo de PID.
    if os.name != "nt" and pid_file:
        with contextlib.suppress(OSError, ValueError):
            with open(pid_file, encoding="utf-8") as handle:
                os.kill(int(handle.read()), signal.SIGKILL)
    with contextlib.suppress(ProcessLookupError):
        process.kill()
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(process.wait(), 5)
    _remove(pid_file)


class _View:
    """El proceso que ``run_async`` espera: sigue vivo mientras la app hiberna."""

    def __init__(self, owner: "Hibernator") -> None:
        self._owner = owner
        self.returncode: int | None = None

    async def wait(self) -> int:
        owner = self._owner
        while True:
            process = owner.process
            code = await process.wait()
            if process is owner.process and not owner.asleep:
                break
            await owner.awake.wait()
        _remove(owner.pid_file)
        self.returncode = code
        return code


class Hibernator:
    def __init__(self) -> None:
        self.asleep = False
        self.process = None
        self.pid_file: str | None = None
        self.server = None
        self.session = None
        self.requested: asyncio.Future | None = None
        self.awake = asyncio.Event()
        self._registered = asyncio.Event()
        self._on_connected = None
        self._lock = asyncio.Lock()
        self._tasks: set = set()
        self._window: dict = {}
        self._title = ""
        self._normal: dict = {}
        self._scrollers: list[weakref.ref] = []
        self._offsets: dict[int, float] = {}
        self._probing = False
        self._originals: list[tuple] = []
        self._view_args: tuple = ()

    # ── enganches con Flet ─────────────────────────────────────────────

    def _patch(self, target, name: str, replacement) -> None:
        self._originals.append((target, name, getattr(target, name)))
        setattr(target, name, replacement)

    def install(self) -> None:
        owner = self
        open_view = flet_desktop.open_flet_view_async
        on_message = getattr(FletSocketServer, _SERVER + "on_message")
        send_message = FletSocketServer.send_message
        invoke_method = Session.invoke_method
        self._open_view = open_view

        async def _open(page_url, assets_dir, hidden, **kwargs):
            owner.process, owner.pid_file = await open_view(page_url, assets_dir, hidden, **kwargs)
            owner._view_args = (page_url, assets_dir)
            return _View(owner), owner.pid_file

        async def _on_message(server, data):
            if MessageAction(data[0]) == MessageAction.REGISTER_CLIENT:
                owner.server = server
                if owner.asleep:
                    try:
                        await owner._register(server, data[1])
                    except Exception:
                        # Sin sesión, descartar este cliente no cierra la página.
                        server.session = None
                        raise
                    return
            await on_message(server, data)

        def _send_message(server, message):
            # Sin cliente no se codifica: al volver viaja la página entera.
            if owner.asleep and message.action != MessageAction.REGISTER_CLIENT:
                return
            send_message(server, message)

        async def _invoke_method(session, control_id, method_name, args, timeout=None):
            # Nadie contestaría: la llamada se quedaría esperando para siempre.
            if owner.asleep and session is owner.session:
                raise RuntimeError(f"window hibernated: {method_name}")
            return await invoke_method(session, control_id, method_name, args, timeout)

        self._patch(flet_desktop, "open_flet_view_async", _open)
        self._patch(FletSocketServer, _SERVER + "on_message", _on_message)
        self._patch(FletSocketServer, "send_message", _send_message)
        self._patch(Session, "invoke_method", _invoke_method)

    def uninstall(self) -> None:
        while self._originals:
            target, name, original = self._originals.pop()
            setattr(target, name, original)

    # ── desplazamiento ─────────────────────────────────────────────────
    # El cliente no deja preguntar la posición y la pierde al ocultar una vista:
    # justo antes de cerrarlo se mueve un píxel cada lista para que la diga.

    def watch_scroll(self, control) -> None:
        original = control.on_scroll

        def record(event) -> None:
            if self._probing:
                with contextlib.suppress(Exception):
                    self._offsets[event.control._i] = float(event.pixels)

        takes_event = bool(original) and bool(inspect.signature(original).parameters)
        if original is None:
            def handler(event):
                record(event)
                ft.context.disable_auto_update()

            control.scroll_interval = _SCROLL_INTERVAL_MS
        elif inspect.iscoroutinefunction(original):
            async def handler(event):
                record(event)
                await (original(event) if takes_event else original())
        else:
            def handler(event):
                record(event)
                return original(event) if takes_event else original()
        control.on_scroll = handler
        self._scrollers.append(weakref.ref(control))

    @staticmethod
    def _shown(session, control) -> bool:
        if session.index.get(control._i) is not control:
            return False
        node = control
        while node is not None:
            if node.visible is False:
                return False
            node = node.parent
        return True

    async def _read_scroll(self, session) -> None:
        self._scrollers = [ref for ref in self._scrollers if ref() is not None]
        shown = [c for ref in self._scrollers if (c := ref()) is not None and self._shown(session, c)]
        self._offsets = {}

        async def _nudge(control) -> None:
            with contextlib.suppress(Exception):
                for delta in (-1, 1):
                    await asyncio.wait_for(control.scroll_to(delta=delta, duration=0), 1)
                    await asyncio.sleep(_PROBE_STEP_S)

        self._probing = True
        try:
            await asyncio.gather(*(_nudge(control) for control in shown))
        finally:
            self._probing = False

    async def _restore_scroll(self, session) -> None:
        async def _one(control, offset: float) -> None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(control.scroll_to(offset=offset, duration=0), 3)

        await asyncio.gather(*(
            _one(control, offset)
            for key, offset in self._offsets.items()
            if offset > 1.5 and (control := session.index.get(key)) is not None
        ))

    # ── dormir y despertar ─────────────────────────────────────────────

    @property
    def ready(self) -> bool:
        return (
            not self.asleep
            and self.process is not None
            and getattr(self.server, "session", None) is not None
        )

    def _normal_geometry(self, page) -> dict:
        """Tamaño y posición sin maximizar ni minimizar."""
        window = page.window
        if not (window.maximized or window.minimized):
            return {name: getattr(window, name) for name in _GEOMETRY}
        rect = desktop_window.normal_rect(self.process.pid)
        if rect is None:
            return {}
        ratio = float(getattr(getattr(page, "media", None), "device_pixel_ratio", None) or 1.0)
        left, top, width, height = (value / ratio for value in rect)
        return {"width": width, "height": height, "left": left, "top": top}

    def request(self, action: str) -> bool:
        """Pide volver (``open``/``downloads``) o salir; False si no está hibernando."""
        future = self.requested
        if not self.asleep or future is None:
            return False

        def _set() -> None:
            if not future.done():
                future.set_result(action)

        future.get_loop().call_soon_threadsafe(_set)
        return True

    async def sleep(self) -> bool:
        if not self.ready:
            return False
        server, session = self.server, self.server.session
        page = session.page
        self._normal = self._normal_geometry(page)
        try:
            await self._read_scroll(session)
        except Exception as exc:  # noqa: BLE001
            print(f"[WARN] hibernación: desplazamiento ({type(exc).__name__})", flush=True)
        self._window = {name: getattr(page.window, name) for name in _WINDOW_FIELDS}
        self._title = page.title
        self.asleep = True
        self.awake.clear()
        self.requested = asyncio.get_running_loop().create_future()
        self.session = session
        # Sin sesión ni tareas, el servidor no cierra nada al irse el cliente
        # (la de ``main`` está entre ellas: cancelarla terminaría la app).
        server.session = None
        running = getattr(server, _SERVER + "running_tasks")
        self._tasks = set(running)
        running.clear()
        getattr(session, _SESSION + "cancel_method_calls")()
        server._data_channels.clear()
        await _kill(self.process, self.pid_file)
        return True

    async def wake(self, on_connected=None) -> bool:
        """Abre otro cliente con la misma página. False si no llegó a conectarse."""
        async with self._lock:
            if not self.asleep:
                return True
            self._on_connected = on_connected
            for _attempt in range(2):
                self._registered.clear()
                try:
                    process, pid_file = await self._open_view(*self._view_args, True)
                except Exception as exc:  # noqa: BLE001
                    print(f"[WARN] hibernación: no abre el cliente ({type(exc).__name__})", flush=True)
                    continue
                waiters = [
                    asyncio.create_task(self._registered.wait()),
                    asyncio.create_task(process.wait()),
                ]
                await asyncio.wait(waiters, timeout=CONNECT_TIMEOUT_S, return_when=asyncio.FIRST_COMPLETED)
                for waiter in waiters:
                    waiter.cancel()
                if self._registered.is_set():
                    self.process, self.pid_file = process, pid_file
                    break
                await _kill(process, pid_file)
            if self.asleep:
                return False
            self.awake.set()
            session = self.session
            _context_page.set(session.page)
            try:
                await self._place(session.page)
                await self._restore_scroll(session)
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] hibernación: ventana sin colocar ({type(exc).__name__})", flush=True)
                session.page.window.visible = True
                session.page.update()
            return True

    async def _register(self, server, body) -> None:
        session, page = self.session, self.session.page
        request = RegisterClientRequestBody(**body)
        _context_page.set(page)
        server.session = session
        session.apply_page_patch(request.page)
        window = page.window
        for name, value in self._window.items():
            setattr(window, name, value)
        window.maximized = False  # maximizar mostraría ya la ventana
        window.visible = False
        window.alignment = None
        page.title = self._title
        # Lo desmontado sin cliente se da de baja antes de volver a serializar todo.
        page.update()
        patch, added, _ = getattr(session, _SESSION + "get_update_control_patch")(page, prev_control=None)
        new = [control for control in added if session.index.get(control._i) is not control]
        for control in added:
            session.index[control._i] = control
        server.send_message(Message(
            MessageAction.REGISTER_CLIENT,
            RegisterClientResponseBody(session_id=session.id, page_patch=patch[1][3], error=""),
        ))
        self.asleep = False
        getattr(server, _SERVER + "running_tasks").update(t for t in self._tasks if not t.done())
        self._tasks = set()
        self._registered.set()
        for control in new:
            try:
                control.did_mount()
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] hibernación: montaje ({type(exc).__name__})", flush=True)
        if self._on_connected is not None:
            try:
                self._on_connected()
            except Exception as exc:  # noqa: BLE001
                print(f"[WARN] hibernación: refresco ({type(exc).__name__})", flush=True)

    async def _place(self, page) -> None:
        """Coloca la ventana todavía oculta y la muestra."""
        window = page.window
        with contextlib.suppress(Exception):
            await asyncio.wait_for(window.wait_until_ready_to_show(), 10)
        saved = self._window
        geometry = self._normal
        ratio = float(getattr(getattr(page, "media", None), "device_pixel_ratio", None) or 1.0)
        # El cliente trunca al pasar a píxeles físicos y pierde uno.
        exact = lambda v: (round(v * ratio) + (0.1 if v >= 0 else -0.1)) / ratio  # noqa: E731
        if geometry and all(value is not None for value in geometry.values()):
            width, height, left, top = (geometry[name] for name in _GEOMETRY)
            visible = desktop_window.is_position_visible(left, top, width, height, ratio)
            # Flet solo manda lo que cambia: se pide un valor distinto y luego el bueno.
            window.width, window.height = exact(width + 1), exact(height + 1)
            if visible:
                window.left, window.top = exact(left + 1), exact(top + 1)
            page.update()
            await asyncio.sleep(_WINDOW_STEP_S)
            window.width, window.height = exact(width), exact(height)
            if visible:
                window.left, window.top = exact(left), exact(top)
            elif not desktop_window.is_wayland():
                window.alignment = ft.Alignment.CENTER
            page.update()
            await asyncio.sleep(_WINDOW_STEP_S)
        window.visible = True
        window.minimized = False
        page.update()
        if saved["maximized"]:
            await asyncio.sleep(_WINDOW_STEP_S)
            window.maximized = True
            page.update()
        await asyncio.sleep(_WINDOW_STEP_S)


def install() -> None:
    """Antes de ``ft.run``. Si Flet no es el probado, no cambia nada."""
    global _current
    if _current is None and supported():
        _current = Hibernator()
        _current.install()


def can_sleep(player_bar) -> bool:
    """Hay cliente que cerrar y música que conservar (libmpv; flet-audio vive en él)."""
    if _current is None or not _current.ready or player_bar is None:
        return False
    import flet_audio as fta

    from services.mpv_audio_backend import MpvAudioBackend

    return (
        isinstance(player_bar.audio, MpvAudioBackend)
        and player_bar.queue.current is not None
        and (player_bar.wants_playback or player_bar._audio_state == fta.AudioState.PAUSED)
    )


async def sleep() -> asyncio.Future | None:
    """Hiberna y devuelve el futuro que resuelve quien pida volver o salir."""
    if _current is None or not await _current.sleep():
        return None
    return _current.requested


async def wake(on_connected=None) -> bool:
    return _current is None or await _current.wake(on_connected)


def request(action: str) -> bool:
    return _current is not None and _current.request(action)


def remember_scroll(control) -> None:
    """Las vistas principales la llaman al crear su lista, ya con su ``on_scroll``."""
    if _current is None:
        return
    try:
        _current.watch_scroll(control)
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] hibernación: desplazamiento ({type(exc).__name__})", flush=True)
