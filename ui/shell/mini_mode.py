"""ui/shell/mini_mode.py — La ventana principal convertida en mini reproductor y de vuelta.

No hay segunda ventana: se alterna la visibilidad de las capas que monta
``app._mount_scaled`` y se cambian tamaño, posición y límites de la ventana.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, NamedTuple

import flet as ft

from core.i18n import t
from services import desktop_window, settings_store
from ui.components.widgets import notify, spawn_task, ui_scale_factor
from ui.mobile import is_android, is_mobile_preview
from ui.shell.keymap import dispatch_key_event, match_shortcut, normalize_key
from ui.theme import tokens as _tok

if TYPE_CHECKING:
    from ui.player.mini_window import MiniView

MINI_TITLE = "Melomaniac Mini"  # sin traducir: identifica la ventana en las reglas del escritorio
_SEEK_STEP_MS = 5000
_VOLUME_STEP = 0.05
_MAX_CHROME_PX = 32  # borde invisible de la ventana sin barra de título
_MAXIMIZE_SETTLE_S = 0.25
_COMPACT = ("pill", "card")
_COMPOSITOR_NAMES = {"hyprland": "Hyprland", "sway": "Sway", "labwc": "labwc", "wayfire": "Wayfire"}


class PinHelp(NamedTuple):
    """Cómo dejar el mini encima donde la app no puede: explicación y, si la hay, regla."""

    text: str
    where: str = ""
    rule: str = ""


class MiniMode:
    """Entrada, salida y geometría del mini. El estado de reproducción es de ``PlayerBar``."""

    def __init__(self, page: ft.Page, ui) -> None:
        self.page = page
        self.ui = ui
        self.active = False
        self.transitioning = False
        self.view: MiniView | None = None
        self.mode = "card"
        self.pinned = True
        self._previous = "card"  # a dónde vuelve Portada
        self._before_panel = "card"  # a dónde vuelve «Cerrar panel»
        self.tab = "letra"
        self.pin_help = False
        self._lifted: tuple[float, float] | None = None  # (top original, top al crecer)
        self._restore: dict = {}
        self._chrome = (0.0, 0.0)
        self._align_seq = 0

    # ── disponibilidad ─────────────────────────────────────────────────

    @property
    def pin_supported(self) -> bool:
        return not desktop_window.is_wayland()

    @property
    def pin_state(self) -> str:
        """``on``/``off`` si la app fija la ventana; en Wayland ``help`` o ``manual``."""
        if self.pin_supported:
            return "on" if self.pinned else "off"
        done = settings_store.get_mini_prefs()["pin_done"]
        return "manual" if done == desktop_window.compositor() else "help"

    def pin_instructions(self) -> PinHelp:
        name = desktop_window.compositor()
        rule = desktop_window.PIN_RULES.get(name, "")
        if name == "niri":
            text = t("player.mini.pin_help_niri")
        elif rule:
            text = t("player.mini.pin_help_rule", name=_COMPOSITOR_NAMES[name])
        elif name in ("gnome", "kde", "xfce"):
            text = t("player.mini.pin_help_menu")
            if name == "kde":
                text = f"{text} {t('player.mini.pin_help_kde')}"
        else:
            text = t("player.mini.pin_help_unknown")
        return PinHelp(text, t(f"player.mini.pin_file_{name}") if rule else "", rule)

    def available(self) -> bool:
        """Solo en la ventana de escritorio (no Android, web ni vista previa móvil)."""
        return (
            getattr(self.ui, "player_bar", None) is not None
            and getattr(self.ui, "_mobile_shell", None) is None
            and not is_android(self.page)
            and not is_mobile_preview()
            and not getattr(self.page, "web", False)
        )

    def can_enter(self) -> bool:
        """Falso con la bienvenida o un diálogo abiertos: no caben en el mini."""
        if getattr(self.ui, "_dismiss_onboarding", None) is not None:
            return False
        stack = getattr(getattr(self.page, "_dialogs", None), "controls", None) or []
        overlay = getattr(self.page, "overlay", None) or []
        return not any(
            isinstance(control, (ft.AlertDialog, ft.BottomSheet)) and control.open
            for control in (*stack, *overlay)
        )

    # ── órdenes ────────────────────────────────────────────────────────

    def _run(self, coroutine_function, *args) -> None:
        self.page.run_task(coroutine_function, *args)

    def request_toggle(self) -> None:
        self._run(self.toggle)

    def request_exit(self) -> None:
        self._run(self.exit)

    def request_mode(self, mode: str) -> None:
        self._run(self.set_mode, mode)

    def open_panel(self, tab: str, *, pin_help: bool = False) -> None:
        if not self.active or self.transitioning:
            return
        self.tab, self.pin_help = tab, pin_help
        if self.view.panel is not None:
            self.view.show_tab()
        else:
            self.request_mode("panel")

    def close_pin_help(self) -> None:
        self.open_panel("acciones")

    def confirm_pin(self) -> None:
        """«Ya lo configuré»: la app no puede comprobarlo, solo deja de avisar."""
        settings_store.set_mini_prefs(pin_done=desktop_window.compositor(), pin_notice=True)
        self.open_panel("acciones")
        self.view.refresh()

    def copy_rule(self, rule: str) -> None:
        from ui.dialogs.feedback_dialog import _ensure_clipboard

        async def _copy() -> None:
            try:
                await _ensure_clipboard(self.page).set(rule)
            except Exception as exc:
                self._log(f"[WARN] mini: regla sin copiar ({type(exc).__name__})")
                notify(self.page, t("player.mini.copy_failed"), kind="error")
                return
            notify(self.page, t("player.mini.copied"))

        spawn_task(_copy())

    async def toggle(self) -> None:
        await (self.exit() if self.active else self.enter())

    async def enter(self) -> None:
        # El candado descarta la segunda pulsación mientras dura el cambio.
        if self.active or self.transitioning or not self.available() or not self.can_enter():
            return
        if getattr(self.page, "_mini_host", None) is None:
            return
        self.transitioning = True
        before = (self.page.width, self.page.height)
        try:
            await self._enter()
        except Exception as exc:  # nunca dejar una ventana diminuta y vacía
            self._log(f"[WARN] mini: no se pudo abrir ({type(exc).__name__}: {exc})")
            await self._leave()
        finally:
            self.transitioning = False
        self._layout_after_change(before)
        if self.active:
            self._notice_pin()

    def _notice_pin(self) -> None:
        """Una sola vez, y donde el botón de fijar está a la vista."""
        if self.view.mode not in ("card", "cover") or self.pin_state != "help":
            return
        if settings_store.get_mini_prefs()["pin_notice"]:
            return
        settings_store.set_mini_prefs(pin_notice=True)
        self.view.show_notice(t("player.mini.pin_notice"))

    async def exit(self) -> None:
        if not self.active or self.transitioning:
            return
        self.transitioning = True
        try:
            self.save_geometry()
            await self._leave()
        finally:
            self.transitioning = False

    async def set_mode(self, mode: str) -> None:
        """Cambia de tamaño dentro del mini; ``back`` vuelve al anterior."""
        if not self.active or self.transitioning:
            return
        if mode == "back":
            if self.view.mode != "panel":
                mode = self._previous
            else:
                # Un panel impuesto por el escritorio se cierra hacia el tamaño elegido.
                mode = self._before_panel if self.mode == "panel" else self.mode
        if mode == self.mode and mode == self.view.mode:
            return
        self.transitioning = True
        try:
            if mode == "panel":
                if self.mode != "panel":
                    self._before_panel = self.mode
            elif self.mode in _COMPACT:
                self._previous = self.mode
            if mode != "panel":
                # El panel es de paso: al volver a entrar se usa el último tamaño fijo.
                self.pin_help = False
                settings_store.set_mini_prefs(mode=mode)
            self.mode = mode
            width, height = self._target(mode)
            position = self._grown_position(width, height)
            before = (self.page.width, self.page.height)
            self._set_limits()
            self._layout_to(mode)
            self.page.update()
            await self._apply((width, height), position, (width, height, width, height))
            await self._verify((width, height), (width, height, width, height))
            win = self.page.window
            if position is not None and abs(win.top - position[1]) > 2:
                self._move_to(position)
        finally:
            self.transitioning = False
        self._layout_after_change(before)
        if self.view is not None:
            self.view.focus_play()

    def _grown_position(self, width: int, height: int):
        """Crece hacia arriba si no cabe y, al encoger, baja a donde estaba."""
        win = self.page.window
        if not self.pin_supported or win.left is None or win.top is None:
            return None
        top = self._unlifted(win.top)
        new_top = desktop_window.fit_below(win.left, top, width, height, self._pixel_ratio())
        self._lifted = (top, new_top) if abs(new_top - top) > 0.5 else None
        return (win.left, new_top)

    def _unlifted(self, top: float) -> float:
        """``top`` sin la subida automática, salvo que el usuario haya movido la ventana."""
        if self._lifted is not None and abs(top - self._lifted[1]) <= 2:
            return self._lifted[0]
        return top

    def toggle_pin(self) -> None:
        if not self.active:
            return
        if not self.pin_supported:
            self.open_panel("acciones", pin_help=True)
            return
        self.pinned = not self.pinned
        self.page.window.always_on_top = self.pinned
        settings_store.set_mini_prefs(pinned=self.pinned)
        self.page.update()
        self.view.refresh()

    # ── eventos ────────────────────────────────────────────────────────

    def on_page_resize(self) -> None:
        if not self.transitioning:
            self._layout_to_window()

    def on_window_event(self, name: str) -> None:
        if self.active and name in ("minimize", "hide") and self.view is not None:
            self.view.set_drift(False)
        # En Linux Flet no avisa al terminar de mover: se lee también con el foco.
        if self.active and not self.transitioning and name in ("moved", "focus", "blur"):
            self.save_geometry()

    def save_geometry(self) -> None:
        if not self.active or desktop_window.is_wayland():
            return
        win = self.page.window
        left, top = win.left, win.top
        # Windows aparca las ventanas minimizadas en -32000.
        if win.minimized or left is None or top is None or left <= -30000:
            return
        try:
            settings_store.set_mini_prefs(left=float(left), top=float(self._unlifted(top)))
        except OSError as exc:
            self._log(f"[WARN] mini: posición sin guardar ({type(exc).__name__})")

    def handle_key(self, event) -> None:
        """Con el mini activo solo actúa la reproducción: la app oculta no recibe nada."""
        shortcut = match_shortcut(event)
        if shortcut is not None and shortcut.action == "toggle_mini":
            self.request_toggle()
            return
        if not self.active or self.transitioning:
            return
        view, bar = self.view, self.ui.player_bar
        key = normalize_key(getattr(event, "key", ""))
        modifiers = [m for m in ("ctrl", "shift", "alt", "meta") if getattr(event, m, False)]
        panel = view.panel
        queue = panel.queue if panel is not None else None
        if modifiers == ["alt"] and queue is not None and key in ("arrow up", "arrow down"):
            queue.move_selected(1 if key == "arrow down" else -1)
            return
        if not modifiers:
            # El botón enfocado ya responde a Espacio e Intro.
            if key in ("space", "enter") and view.has_focus:
                return
            if queue is not None:
                if key in ("arrow up", "arrow down"):
                    queue.move_selection(1 if key == "arrow down" else -1)
                    return
                if key == "enter":
                    queue.play_selected()
                    return
                if key == "delete":
                    queue.remove_selected()
                    return
            if key in ("arrow left", "arrow right"):
                if panel is not None and panel.focused_tab():
                    panel.step_tab(1 if key == "arrow right" else -1)
                    return
                step = _SEEK_STEP_MS if key == "arrow right" else -_SEEK_STEP_MS
                bar.seek_to(bar.position_ms + step)
                return
            if key in ("arrow up", "arrow down"):
                step = _VOLUME_STEP if key == "arrow up" else -_VOLUME_STEP
                current = 0.0 if bar._muted else bar._volume
                bar.set_volume_level(current + step, persist=True)
                return
            if key == "escape":
                if view.mode in ("cover", "panel"):
                    self.request_mode("back")
                return
        dispatch_key_event(
            event,
            {
                "play_pause": bar._on_play_pause_click,
                "mute": bar._on_mute_click,
                "prev_track": bar._on_prev_click,
                "next_track": bar._on_next_click,
                "toggle_queue": lambda: self.open_panel("cola"),
            },
        )

    # ── ventana ────────────────────────────────────────────────────────

    def _target(self, mode: str) -> tuple[int, int]:
        """Tamaño de ventana para que el contenido escalado se vea completo."""
        width, height = _tok.MINI_SIZES[mode]
        scale = ui_scale_factor()
        return (
            round(width * scale + self._chrome[0]),
            round(height * scale + self._chrome[1]),
        )

    def _layout_to(self, mode: str) -> None:
        width, height = _tok.MINI_SIZES[mode]
        scale = ui_scale_factor()
        self.view.layout(width * scale, height * scale)

    def _layout_to_window(self) -> None:
        """Dibuja la mayor disposición que quepa en el tamaño que el escritorio haya dado."""
        if not self.active or self.view is None:
            return
        width, height = self.page.width, self.page.height
        if width and height:
            self.view.layout(width, height)
        else:
            self._layout_to(self.mode)

    def _layout_after_change(self, before: tuple) -> None:
        # En Wayland la página tarda en conocer su tamaño: uno sin cambiar es el anterior.
        if desktop_window.is_wayland() and (self.page.width, self.page.height) == before:
            return
        self._layout_to_window()

    def _pixel_ratio(self) -> float:
        media = getattr(self.page, "media", None)
        return float(getattr(media, "device_pixel_ratio", None) or 1.0)

    def _snap(self, value: float) -> float:
        """El cliente trunca al pasar a píxeles físicos: 9,6 × 1,25 = 11,999… pierde uno."""
        ratio = self._pixel_ratio()
        physical = round(value * ratio)
        return (physical + (0.1 if physical >= 0 else -0.1)) / ratio

    def _set_limits(self, min_w=None, min_h=None, max_w=None, max_h=None) -> None:
        win = self.page.window
        win.min_width, win.min_height = min_w, min_h
        win.max_width, win.max_height = max_w, max_h

    async def _step(self) -> None:
        await asyncio.sleep(_tok.MINI_STEP_MS / 1000)

    async def _apply(self, size, position, limits) -> None:
        """Tamaño, posición y límites en parches separados.

        Juntos, Windows deja el mínimo anterior; y el aviso de redimensión puede llegar
        con la posición vieja y pisar la que se pedía.
        """
        win = self.page.window
        await self._step()
        win.width, win.height = size
        if isinstance(position, ft.Alignment):
            win.alignment = position
        self.page.update()
        await self._step()
        if position is not None and not isinstance(position, ft.Alignment):
            self._move_to(position)
            await self._step()
        self._set_limits(*limits)
        self.page.update()

    def _move_to(self, position) -> None:
        win = self.page.window
        win.left, win.top = (self._snap(v) for v in position)
        self.page.update()

    def _size_applied(self, size) -> bool:
        width, height = self.page.width, self.page.height
        if not width or not height:
            return True
        return (
            abs(width - (size[0] - self._chrome[0])) <= 3
            and abs(height - (size[1] - self._chrome[1])) <= 3
        )

    async def _verify(self, size, limits) -> None:
        """Comprueba el tamaño y lo pide una vez más; después se acepta el que haya."""
        if desktop_window.is_wayland():
            return
        await asyncio.sleep(_tok.MINI_CHECK_MS / 1000)
        if self._size_applied(size):
            return
        win = self.page.window
        self._set_limits()
        # Flet da el tamaño pedido por aplicado: hay que cambiarlo para que lo repita.
        win.width, win.height = size[0] + 1, size[1] + 1
        self.page.update()
        await self._apply(size, None, limits)

    # ── entrada y salida ───────────────────────────────────────────────

    async def _enter(self) -> None:
        page, ui = self.page, self.ui
        bar, win = ui.player_bar, page.window
        self._close_overlays()

        maximized = bool(win.maximized)
        if maximized:
            win.maximized = False
            page.update()
            await asyncio.sleep(_MAXIMIZE_SETTLE_S)
        self._restore = {
            "width": win.width,
            "height": win.height,
            "left": win.left,
            "top": win.top,
            "maximized": maximized,
            "title": page.title,
            "buttons_hidden": win.title_bar_buttons_hidden,
            "always_on_top": bool(win.always_on_top),
        }
        self._chrome = tuple(
            max(0.0, min(float(_MAX_CHROME_PX), float(outer - inner))) if outer and inner else 0.0
            for outer, inner in ((win.width, page.width), (win.height, page.height))
        )

        prefs = settings_store.get_mini_prefs()
        self.mode, self.pinned = prefs["mode"], prefs["pinned"]
        self._previous = "card" if self.mode == "cover" else self.mode
        self._before_panel, self.pin_help, self._lifted = self.mode, False, None
        size = self._target(self.mode)
        position = None
        if not desktop_window.is_wayland():
            left, top = prefs["left"], prefs["top"]
            if left is not None and top is not None and desktop_window.is_position_visible(
                left, top, *size, self._pixel_ratio()
            ):
                position = (left, top)
            else:
                # El cliente ignora una alineación repetida: se varía lo imperceptible.
                self._align_seq += 1
                position = ft.Alignment(1.0, 1.0 - (self._align_seq % 2) * 1e-6)
        wayland = desktop_window.is_wayland()
        if wayland:
            # GTK crea otra ventana al mostrarla: así las reglas ven ya el título del mini.
            win.visible = False
            page.update()
            await self._step()

        if self.view is None:
            from ui.player.mini_window import MiniView

            self.view = MiniView(page, bar, self)
        self.active = True
        self.view.attach()
        page._mini_view = self.view
        self._suspend_app()
        bar._sync_bar_motion()

        page._ui_scale_host.visible = False
        page._mini_host.content = self.view.root
        page._mini_host.visible = True
        page.title = MINI_TITLE
        win.title_bar_buttons_hidden = True
        self._set_limits()
        self._layout_to(self.mode)
        page.update()

        win.always_on_top = self.pinned and self.pin_supported
        limits = (*size, *size)
        await self._apply(size, position, limits)
        if wayland:
            win.visible = True
            page.update()
        await self._verify(size, limits)

        bar._last_notified_pos = (-1, -1)
        bar._update_progress_visual(bar.position_ms)
        self.view.focus_play()

    async def _leave(self) -> None:
        """Devuelve la ventana a la app. También deshace una entrada a medias."""
        page, win, saved = self.page, self.page.window, self._restore
        if not saved:
            return
        wayland = desktop_window.is_wayland()
        try:
            if wayland:
                win.visible = False
                page.update()
                await self._step()
            page.title = saved["title"]
            win.always_on_top = saved["always_on_top"]
            self._set_limits()
            page.update()

            size = (saved["width"] or 0, saved["height"] or 0)
            # Primero la posición: con la de `mini`, el cliente mide 1279,999… y pierde un píxel.
            left, top = saved["left"], saved["top"]
            if left is not None and top is not None and not desktop_window.is_wayland():
                await self._step()
                # Tras una alineación Flet cree seguir en la posición anterior: se fuerza.
                win.left, win.top = self._snap(left + 1), self._snap(top)
                page.update()
                await self._step()
                win.left = self._snap(left)
                page.update()
            await self._step()
            if all(size):
                win.width, win.height = (self._snap(v) for v in size)
            page.update()
            await self._step()
            limits = (_tok.WINDOW_MIN_W, _tok.WINDOW_MIN_H, None, None)
            self._set_limits(*limits)
            win.title_bar_buttons_hidden = saved["buttons_hidden"]
            page.update()
            if wayland:
                win.visible = True
                page.update()
            if all(size):
                await self._verify(size, limits)
            if saved["maximized"]:
                win.maximized = True
        finally:
            self._restore = {}
            try:
                self._show_app()
            finally:
                # Pase lo que pase, la ventana no se queda oculta.
                if wayland and not win.visible:
                    win.visible = True
                    page.update()

    def _show_app(self) -> None:
        page, bar = self.page, self.ui.player_bar
        self.active = False
        page._mini_host.visible = False
        page._mini_host.content = None
        page._ui_scale_host.visible = True
        page._mini_view = None
        if self.view is not None:
            self.view.detach()
        self._resume_app()
        bar._last_notified_pos = (-1, -1)
        bar._sync_ui()
        bar._sync_bar_motion(refresh_progress=True)
        page.update()

    def _close_overlays(self) -> None:
        from ui.components.context_menu import dismiss_context_menu

        dismiss_context_menu(self.page)
        self.ui.player_bar.close_now_playing_scene()
        for control in getattr(getattr(self.page, "_dialogs", None), "controls", None) or []:
            if isinstance(control, ft.SnackBar):
                control.open = False

    def _suspend_app(self) -> None:
        """La app oculta no recibe actualizaciones; el reproductor sigue despierto."""
        downloads = getattr(self.ui, "_panel_descargas", None)
        if downloads is not None and hasattr(downloads, "set_ui_suspended"):
            downloads.set_ui_suspended(True)
        queue = getattr(self.ui, "player_queue", None)
        if queue is not None:
            queue._letra_view.set_active_visibility(False)

    def _resume_app(self) -> None:
        """Pone al día lo que cambió mientras el mini estaba delante."""
        ui = self.ui
        downloads = getattr(ui, "_panel_descargas", None)
        if downloads is not None and hasattr(downloads, "set_ui_suspended"):
            downloads.set_ui_suspended(bool(getattr(ui, "_ui_suspended", False)))
        queue = getattr(ui, "player_queue", None)
        if queue is not None and queue.is_open:
            queue._letra_view.set_active_visibility(queue.active_tab == "letra")
            queue.refresh()
        home = getattr(ui, "_panel_inicio", None)
        if home is not None and getattr(home, "_home_dirty", False) and home.visible:
            home.refresh(update=True)
        resize = getattr(ui, "_on_page_resize", None)
        if callable(resize):
            resize(None)
        ui._on_state_changed()

    def _log(self, message: str) -> None:
        state = getattr(self.ui, "state", None)
        if state is not None:
            state.log(message)
