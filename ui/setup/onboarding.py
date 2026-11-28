"""
ui/onboarding.py — Bienvenida de primera ejecución
════════════════════════════════════════════════════
Recuadro fijo sobre un fondo de red de puntos (``ui/onboarding_bg.py``) con un
slider de progreso que se rellena según el paso. Solo cambia el contenido
interior, con deslizamiento + fundido y entrada escalonada.

MANTENIMIENTO (regla del proyecto): toda función visible nueva para el usuario
debe añadir o actualizar un paso en ``ONBOARDING_STEPS``. Es la única lista:
la navegación, el slider y el conteo salen de ella.
"""

from __future__ import annotations

import asyncio
import os
import threading
from dataclasses import dataclass
from typing import Callable

import flet as ft

from core.config import AUDIO_FORMATS, PLATFORM_ORDER
from services import settings_store
from ui.components.skeletons import is_reduced_motion
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.setup.onboarding_bg import OnboardingBackground, OnboardingDiscoBackground
from ui.theme.tokens import (
    ACCENT, BG_DEEP, BG_PANEL, BG_SURFACE, BORDER_CONTROL, BORDER_MUTED, FS_META, FS_ROW,
    FS_SEC, FS_SM, MOTION_ENTER_MS, MOTION_PANEL_MS,
    ONBOARDING_CARD_ALPHA, ONBOARDING_CARD_H, ONBOARDING_CARD_W,
    ONBOARDING_SLIDE, ONBOARDING_STAGGER_MS, PLAYER_PROGRESS_ANIM_MS, PLAYER_PROGRESS_H,
    RADIUS_SHARP, RADIUS_SM, SPACE_1, SPACE_2, SPACE_3, SPACE_5, SUCCESS, TEXT_MUTED, TEXT_PRIMARY, WARNING,
)
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_switch,
    app_text,
    notify,
    organize_dropdown,
    paper_shadow,
    spawn_task,
)

_PAD = SPACE_5
_INNER_W = ONBOARDING_CARD_W - 2 * _PAD
ONBOARDING_BG_MODES: tuple[str, ...] = ("constellation", "disco", "vinyl", "none")


class _EmptyBackground(ft.Container):
    """Fondo vacío cuando el modo seleccionado es ``"none"``."""

    def __init__(self) -> None:
        super().__init__(expand=True)

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def set_window_focused(self, focused: bool) -> None:
        pass


def _feature(icon: str, title: str, text: str) -> ft.Control:
    """Fila icono + título + descripción, común a todos los pasos."""
    return ft.Row(controls=[
        ft.Container(
            width=36, height=36, border_radius=RADIUS_SHARP,
            border=ft.Border.all(1, BORDER_CONTROL), alignment=ft.Alignment.CENTER,
            content=app_icon(icon, size=18, color=ACCENT),
        ),
        ft.Column(controls=[
            app_text(title, size=FS_ROW, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
            app_text(text, size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT),
        ], spacing=SPACE_1, expand=True),
    ], spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.CENTER)


# ── pasos ──────────────────────────────────────────────────────────────

def _step_welcome(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.SIDEBAR_SIMPLE, "Inicio y navegación",
                 "Vista Inicio con accesos rápidos y rail lateral colapsable para aprovechar la pantalla."),
        _feature(PIcons.ARROWS_LEFT_RIGHT, "Muévete entre plataformas",
                 "Spotify, YouTube Music y Apple Music en un mismo lugar."),
        _feature(PIcons.FOLDER_OPEN, "Tu música local también cuenta",
                 "Carpetas locales con audio, descargas e importación desde TXT, CSV, M3U, PLS o XSPF."),
    ]


def _step_gestion(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.LINK, "Carga una playlist",
                 "Por URL o ID, desde tu biblioteca conectada o importando TXT, CSV, M3U, M3U8, PLS y XSPF."),
        _feature(PIcons.SORT_ASCENDING, "Organiza, divide y edita",
                 "Ordena por artista, álbum, título, duración o fecha; agrupa, reordena niveles o divide en sublistas."),
        _feature(PIcons.ARROWS_LEFT_RIGHT, "Transfiere con revisión",
                 "Las coincidencias dudosas se confirman antes y las faltantes permiten buscar alternativas en el reporte."),
        _feature(PIcons.DOWNLOAD_SIMPLE, "Exporta",
                 "Guarda playlists o divisiones en TXT, CSV, M3U, M3U8 o XSPF."),
    ]


def _step_library(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.BOOKS, "Biblioteca",
                 "Explora tus playlists y carpetas locales; marca pistas y playlists como favoritas."),
        _feature(PIcons.DOWNLOAD_SIMPLE, "Descargas",
                 "Cola agrupada por playlist, con MP3, M4A, Opus, FLAC o WAV desde coincidencias en YouTube."),
        _feature(PIcons.IMAGE, "Portadas y metadatos",
                 "Resuelve portadas por álbum o ISRC (iTunes, Deezer, MusicBrainz), edita metadatos, portadas y letras en tus archivos locales o recalcula portadas en Config."),
    ]


def _step_player(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.DISC, "Escena Reproduciendo",
                 "Vista inmersiva a pantalla completa con disco giratorio, cola lateral y fondo ambiente."),
        _feature(PIcons.WAVEFORM, "Streaming, fundido y reanudar",
                 "Escucha pistas remotas sin descargar, suaviza cambios con crossfade y retoma tu última pista al abrir."),
        _feature(PIcons.MUSIC_NOTES, "Letras sincronizadas",
                 "Letras en vivo durante la reproducción, con guardado .lrc o incrustado en tus descargas."),
        _feature(PIcons.KEY, "Atajos de teclado",
                 "Espacio pausa, Ctrl+K o / busca, Q abre la cola, M silencia y Esc cierra paneles."),
    ]


def _step_prefs(view: "OnboardingView") -> list[ft.Control]:
    fmt = organize_dropdown(
        [(f, f.upper()) for f in AUDIO_FORMATS],
        settings_store.get_download_format(), "Formato de descarga", width=180,
    )
    fmt.on_select = lambda e: settings_store.set_download_format(str(e.control.value or ""))
    covers = app_switch(
        label="Resolver portadas online",
        value=settings_store.get_covers_online(),
        on_change=lambda e: settings_store.set_covers_online(bool(e.control.value)),
    )
    view.dir_text = app_text(
        view.download_dir(), size=FS_META, color=TEXT_PRIMARY, font_family=mono_family("light"),
        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True,
    )
    folder = ft.Row(controls=[
        app_icon(PIcons.FOLDER, size=18, color=TEXT_MUTED),
        view.dir_text,
        _ghost_btn("Cambiar", PIcons.PENCIL_SIMPLE, view.pick_dir, width=120, height=36),
    ], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER)
    return [
        app_text("Carpeta donde se guardan las descargas", size=FS_SM, color=TEXT_MUTED,
                 font_family=FONT_TEXT),
        folder,
        ft.Container(height=SPACE_1),
        fmt,
        covers,
        app_text("En Config también puedes cambiar el tema y ajustar por separado la escala de texto e interfaz.", size=FS_SM, color=TEXT_MUTED,
                 font_family=FONT_TEXT),
    ]


def _step_system(view: "OnboardingView") -> list[ft.Control]:
    from services import desktop_integration

    env = desktop_integration.get_runtime_environment()

    if env.os_name == "linux":
        launcher_title = "Lanzador en el menú de aplicaciones"
        launcher_desc = (
            "Crea la entrada .desktop en ~/.local/share/applications y su icono para que "
            "Melomaniac aparezca en el menú de tu escritorio."
        )
        if env.is_appimage:
            update_title = "AppImage y actualizaciones"
            update_desc = (
                "Conserva el AppImage en una carpeta estable (ej. ~/.local/bin). Si descargas "
                "una versión nueva con otro nombre, Melomaniac actualizará el lanzador automáticamente al abrirla."
            )
        else:
            update_title = "Actualizaciones y lanzador"
            update_desc = (
                "Al actualizar la aplicación, el lanzador se mantendrá sincronizado con tu ejecutable."
            )
    elif env.os_name == "windows":
        if env.is_windows_installer:
            launcher_title = "Integración con Windows"
            launcher_desc = (
                "Instalado vía Setup: tus accesos directos en el Menú Inicio y Escritorio "
                "son administrados por el instalador."
            )
            update_title = "Actualizaciones automáticas"
            update_desc = (
                "Al instalar una nueva versión, el instalador actualiza Melomaniac en su sitio "
                "conservando tus datos y accesos."
            )
        else:
            launcher_title = "Acceso en el Escritorio"
            launcher_desc = (
                "Crea un acceso directo .lnk en tu Escritorio para abrir Melomaniac sin buscar la carpeta."
            )
            update_title = "Actualización de la versión portable"
            update_desc = (
                "Si descomprimes una versión nueva en otra ruta, puedes refrescar el acceso directo desde Configuración."
            )
    else:
        launcher_title = "Integración con el sistema"
        launcher_desc = "Acceso directo y ciclo de ejecución de la aplicación."
        update_title = "Actualizaciones"
        update_desc = "Consulta nuevas versiones y novedades desde la sección Configuración."

    features = [
        _feature(PIcons.DESKTOP, launcher_title, launcher_desc),
        _feature(PIcons.ARROWS_CLOCKWISE, update_title, update_desc),
        _feature(PIcons.INFO, "Acerca de",
                 "Busca actualizaciones verificadas según tu instalación, revisa la privacidad o envía feedback con F2."),
    ]

    action_slot = ft.Container()

    def _render_action() -> None:
        st = desktop_integration.get_shortcut_status()
        if env.is_windows_installer:
            action_slot.content = ft.Row(
                controls=[
                    app_icon(PIcons.CHECK_CIRCLE, color=SUCCESS, size=18, fill=True),
                    app_text("Gestionado por el instalador de Windows (Menú Inicio y Escritorio)",
                             size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        elif st.installed and st.is_current:
            action_slot.content = ft.Row(
                controls=[
                    app_icon(PIcons.CHECK_CIRCLE, color=SUCCESS, size=18, fill=True),
                    app_text("Acceso directo instalado y sincronizado", size=FS_SM, color=SUCCESS, font_family=FONT_TEXT),
                    ft.Container(width=SPACE_2),
                    _ghost_btn("Reinstalar", PIcons.ARROWS_CLOCKWISE, _on_click_install, width=120, height=36),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        elif st.installed and not st.is_current:
            action_slot.content = ft.Row(
                controls=[
                    _primary_btn("Actualizar acceso directo", PIcons.ARROWS_CLOCKWISE, _on_click_install, width=220, height=38),
                    app_text("Apunta a una ruta anterior", size=FS_SM, color=WARNING, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        else:
            action_slot.content = ft.Row(
                controls=[
                    _primary_btn("Crear acceso directo", PIcons.PLUS, _on_click_install, width=200, height=38),
                    app_text("Opcional: puedes crearlo o cambiarlo en Config", size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        try:
            action_slot.update()
        except Exception:
            pass

    def _on_click_install(e=None) -> None:
        ok, msg = desktop_integration.install_shortcut()
        kind = "info" if ok else "error"
        notify(view._page_ref, msg, kind=kind)
        _render_action()

    _render_action()

    return [
        *features,
        ft.Container(height=SPACE_1),
        action_slot,
    ]


def _step_connect(view: "OnboardingView") -> list[ft.Control]:
    controls: list[ft.Control] = [
        _feature(
            PIcons.LOCK,
            "Funciona sin cuenta (opcional)",
            "Reproducir por streaming, buscar, descargar, música local y playlists públicas por URL no requieren sesión.",
        ),
        _feature(
            PIcons.ARROWS_LEFT_RIGHT,
            "Cuándo necesitas sesión",
            "Solo para sincronizar tu biblioteca personal, transferir playlists o añadir canciones a tus cuentas.",
        ),
        _feature(
            PIcons.GLOBE,
            "Vía 1 · Sesión del navegador (en RAM)",
            "Inicia sesión en tu navegador habitual y Melomaniac la lee en memoria automáticamente, sin guardarla en disco.",
        ),
        _feature(
            PIcons.KEY,
            "Vía 2 · Credenciales manuales (respaldo)",
            "Si prefieres o tu navegador no es compatible, pégalas en el asistente; se guardan solo en tu equipo (config/).",
        ),
    ]
    if view._state is not None:
        view._connect_status_row = ft.Row(
            spacing=SPACE_2,
            run_spacing=SPACE_1,
            wrap=True,
        )
        view._refresh_connect_status(update=False)
        controls.append(ft.Container(height=SPACE_1))
        controls.append(view._connect_status_row)
    else:
        view._connect_status_row = None
    controls.extend([
        ft.Container(height=SPACE_1),
        ft.Row(controls=[
            _primary_btn("Configurar plataformas", PIcons.GEAR,
                         view.connect, width=240, height=40),
        ]),
    ])
    return controls


def _step_done(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.CHECK_CIRCLE, "Todo listo",
                 "Empieza cargando una playlist en Gestión o añadiendo una carpeta en Biblioteca."),
        _feature(PIcons.GEAR, "Configuración y mantenimiento",
                 "En Apariencia puedes aplicar ondas Seigaiha a la barra lateral. Desde Config también puedes recalcular portadas, limpiar caché, comprobar versiones y reabrir esta guía."),
    ]


@dataclass(frozen=True)
class Step:
    key: str
    icon: str
    title: str
    subtitle: str
    build: Callable[["OnboardingView"], list[ft.Control]]


# Única lista de pasos. Añadir aquí al integrar funciones nuevas.
ONBOARDING_STEPS: tuple[Step, ...] = (
    Step("welcome", PIcons.HAND_WAVING, "Bienvenido a Melomaniac",
         "Gestiona, transfiere y reproduce tu música sin depender de una sola plataforma.",
         _step_welcome),
    Step("gestion", PIcons.ARROWS_LEFT_RIGHT, "Gestión",
         "El espacio de trabajo para una playlist.", _step_gestion),
    Step("library", PIcons.BOOKS, "Biblioteca y Descargas",
         "Lo tuyo, sincronizado y en disco.", _step_library),
    Step("player", PIcons.MUSIC_NOTE, "Reproducción, Letras y Atajos",
         "Escena Reproduciendo, streaming sin descarga, fundido, letras y atajos.", _step_player),
    Step("prefs", PIcons.SLIDERS_HORIZONTAL, "Preferencias",
         "Carpeta de descargas, formato de audio y portadas online.", _step_prefs),
    Step("system", PIcons.DESKTOP, "Sistema y actualizaciones",
         "Acceso directo y ciclo de vida de la aplicación.", _step_system),
    Step("connect", PIcons.LINK, "Conectar plataformas (opcional)",
         "Solo hace falta sesión para sincronizar o escribir en tus cuentas.", _step_connect),
    Step("done", PIcons.ROCKET_LAUNCH, "Listo",
         "Ya puedes empezar.", _step_done),
)


class OnboardingView(ft.Container):
    """Overlay a pantalla completa.

    Args:
        page: Página Flet.
        on_connect: Abre el asistente de credenciales.
        on_close: Se invoca tras el fundido de salida (quitar el overlay).
        bg_mode: Fondo animado (``"disco"`` por defecto o lectura de ``settings_store.get_bg_mode()``,
            ``"constellation"``, ``"vinyl"`` o ``"none"``).
    """

    @staticmethod
    def _resolve_bg_mode(bg_mode: str | None) -> str:
        raw = bg_mode
        if raw is None and hasattr(settings_store, "get_bg_mode"):
            try:
                raw = settings_store.get_bg_mode()
            except Exception:
                raw = None
        if raw is None:
            raw = "disco"
        return raw if raw in ONBOARDING_BG_MODES else "disco"

    def __init__(self, page: ft.Page, on_connect: Callable[[], None] | None = None,
                 on_close: Callable[[], None] | None = None,
                 bg_mode: str | None = None,
                 state=None) -> None:
        super().__init__(
            expand=True, bgcolor=BG_DEEP, opacity=1,
            animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        self._page_ref = page
        self._on_connect = on_connect
        self._on_close = on_close
        self._state = state
        self._index = 0
        self._busy = False
        self._mounted = False
        self._reduced_motion = is_reduced_motion(page) or settings_store.get_reduce_motion()
        self._prev_key_handler = None
        self._prev_win_handler = None
        self._installed_key_handler = None
        self._installed_win_handler = None
        self._ui_loop = None
        self._ui_tid = threading.get_ident()
        self._connect_status_row: ft.Row | None = None
        self.dir_text: ft.Text | None = None
        self._picker = ft.FilePicker()
        page.services.append(self._picker)
        self._bg_mode = self._resolve_bg_mode(bg_mode)
        self._bg = self._create_background(self._bg_mode, self._reduced_motion)

        self._fill = ft.Container(
            height=PLAYER_PROGRESS_H, bgcolor=ACCENT, border_radius=PLAYER_PROGRESS_H,
            width=self._fill_width(0),
            animate=ft.Animation(PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        self._counter = app_text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("light"))
        self._title = app_text("", size=FS_SEC, color=TEXT_PRIMARY, font_family=FONT_HEADLINE)
        self._subtitle = app_text("", size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT)
        self._icon = app_icon(PIcons.CIRCLE, size=26, color=ACCENT)
        self._items = ft.Column(spacing=SPACE_3)
        self._body = ft.Container(
            expand=True, opacity=1, offset=ft.Offset(0, 0),
            animate_opacity=ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_IN_OUT),
            animate_offset=ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_IN_OUT),
            content=ft.Column(controls=[
                ft.Row(controls=[self._icon, self._title], spacing=SPACE_3,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
                self._subtitle,
                ft.Container(height=SPACE_2),
                self._items,
            ], spacing=SPACE_1),
        )
        self._skip_btn = _ghost_btn("Omitir", PIcons.SKIP_FORWARD, self._on_skip, width=120, height=40)
        self._back_btn = _ghost_btn("Anterior", PIcons.ARROW_LEFT, self._on_back, width=130, height=40)
        self._next_slot = ft.Container()

        card = ft.Container(
            width=ONBOARDING_CARD_W, height=ONBOARDING_CARD_H,
            bgcolor=ft.Colors.with_opacity(ONBOARDING_CARD_ALPHA, BG_SURFACE),
            border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SM,
            shadow=paper_shadow(),
            padding=ft.Padding.all(_PAD),
            content=ft.Column(controls=[
                ft.Row(controls=[
                    ft.Container(
                        width=_INNER_W - 70, height=PLAYER_PROGRESS_H, bgcolor=BORDER_MUTED,
                        border_radius=PLAYER_PROGRESS_H, alignment=ft.Alignment.CENTER_LEFT,
                        content=self._fill,
                    ),
                    self._counter,
                ], spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Container(height=SPACE_3),
                self._body,
                ft.Row(controls=[
                    self._skip_btn, ft.Container(expand=True), self._back_btn, self._next_slot,
                ], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ], spacing=SPACE_2),
        )
        self._stack = ft.Stack(
            expand=True, fit=ft.StackFit.EXPAND,
            controls=[self._bg, ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=card)],
        )
        self.content = self._stack
        self._render(initial=True)

    # ── fondo variable ─────────────────────────────────────────────────

    @staticmethod
    def _create_background(mode: str, reduced_motion: bool = False):
        if mode in ("disco", "vinyl"):
            return OnboardingDiscoBackground(reduced_motion=reduced_motion)
        if mode == "none":
            return _EmptyBackground()
        return OnboardingBackground(reduced_motion=reduced_motion)

    @property
    def bg_mode(self) -> str:
        """Modo de fondo activo (``"constellation"``, ``"disco"``, ``"vinyl"`` o ``"none"``)."""
        return self._bg_mode

    def set_bg_mode(self, mode: str, *, update: bool = True) -> None:
        """Alterna entre la constelación por defecto y el fondo DISCO."""
        target = mode if mode in ONBOARDING_BG_MODES else "constellation"
        if target == self._bg_mode:
            return
        self._bg.stop()
        self._bg_mode = target
        self._bg = self._create_background(target, self._reduced_motion)
        self._stack.controls[0] = self._bg
        if self._mounted:
            self._bg.start()
        if update:
            try:
                self._stack.update()
            except Exception:
                pass

    # ── ciclo de vida ──────────────────────────────────────────────────

    def _refresh_connect_status(self, *, update: bool = True) -> None:
        row = self._connect_status_row
        st = self._state
        if row is None or st is None:
            return
        auth_ok = getattr(st, "auth_session_ok", {}) or {}
        auth_hint = getattr(st, "auth_session_hint", {}) or {}
        chips: list[ft.Control] = []
        for platform in PLATFORM_ORDER:
            status = auth_ok.get(platform)
            hint = str(auth_hint.get(platform) or "").strip()
            if status is True:
                icon_name, color = PIcons.CHECK_CIRCLE, SUCCESS
                detail = hint.split("·", 1)[1].strip() if "·" in hint else "Sesión activa"
                label = f"{platform}: {detail}"
            elif status is False:
                icon_name, color = PIcons.WARNING, WARNING
                label = f"{platform}: Sin sesión"
            else:
                icon_name, color = PIcons.ARROWS_CLOCKWISE, TEXT_MUTED
                label = f"{platform}: Verificando…"
            chips.append(
                ft.Container(
                    bgcolor=BG_PANEL,
                    border=ft.Border.all(1, BORDER_CONTROL),
                    border_radius=RADIUS_SM,
                    padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                    content=ft.Row(
                        controls=[
                            app_icon(icon_name, size=FS_SM, color=color, fill=(status is True)),
                            app_text(label, size=FS_META, color=color if status is not None else TEXT_MUTED,
                                     font_family=FONT_TEXT),
                        ],
                        spacing=SPACE_1,
                        tight=True,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        row.controls = chips
        if update and self._mounted:
            try:
                row.update()
            except Exception:
                pass

    def _on_state_changed(self) -> None:
        if not self._mounted or self._connect_status_row is None:
            return
        if threading.get_ident() == self._ui_tid:
            self._refresh_connect_status(update=True)
            return
        loop = self._ui_loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._refresh_connect_status, True)
            except RuntimeError:
                pass

    def _on_key_event(self, e: ft.KeyboardEvent) -> None:
        if not self._mounted:
            return
        key = getattr(e, "key", "") or ""
        if key == "Escape":
            spawn_task(self._close())
        elif key == "Enter":
            if self._index == len(ONBOARDING_STEPS) - 1:
                spawn_task(self._close())
            else:
                spawn_task(self._go(1))
        elif key == "Arrow Right":
            spawn_task(self._go(1))
        elif key == "Arrow Left":
            spawn_task(self._go(-1))

    def _restore_key_handler(self) -> None:
        cur_key = getattr(self._page_ref, "on_keyboard_event", None)
        if self._installed_key_handler is not None and cur_key == self._installed_key_handler:
            self._page_ref.on_keyboard_event = self._prev_key_handler
            self._prev_key_handler = None
        self._installed_key_handler = None
        win = getattr(self._page_ref, "window", None)
        if win is not None:
            cur_win = getattr(win, "on_event", None)
            if self._installed_win_handler is not None and cur_win == self._installed_win_handler:
                win.on_event = self._prev_win_handler
                self._prev_win_handler = None
        self._installed_win_handler = None

    def _on_window_event(self, e) -> None:
        if callable(self._prev_win_handler):
            try:
                self._prev_win_handler(e)
            except Exception:
                pass
        ev_type = getattr(e, "type", None) or getattr(e, "data", None)
        ev_name = str(getattr(ev_type, "value", ev_type) or "").lower()
        if ev_name in ("blur", "hide", "minimize"):
            self._bg.set_window_focused(False)
        elif ev_name in ("focus", "show", "restore"):
            self._bg.set_window_focused(True)

    def did_mount(self) -> None:
        self._mounted = True
        self._ui_tid = threading.get_ident()
        try:
            self._ui_loop = asyncio.get_running_loop()
        except RuntimeError:
            self._ui_loop = None
        self._prev_key_handler = getattr(self._page_ref, "on_keyboard_event", None)
        self._installed_key_handler = self._on_key_event
        self._page_ref.on_keyboard_event = self._installed_key_handler
        win = getattr(self._page_ref, "window", None)
        if win is not None:
            self._prev_win_handler = getattr(win, "on_event", None)
            self._installed_win_handler = self._on_window_event
            win.on_event = self._installed_win_handler
        if self._state is not None and hasattr(self._state, "subscribe"):
            self._state.subscribe(self._on_state_changed)
        self._bg.start()
        spawn_task(self._enter(0))

    def will_unmount(self) -> None:
        self._mounted = False
        if self._state is not None and hasattr(self._state, "unsubscribe"):
            self._state.unsubscribe(self._on_state_changed)
        self._restore_key_handler()
        self._bg.stop()

    # ── utilidades de pasos ────────────────────────────────────────────

    @staticmethod
    def _fill_width(index: int) -> float:
        return (_INNER_W - 70) * (index + 1) / len(ONBOARDING_STEPS)

    @staticmethod
    def download_dir() -> str:
        from engine.downloader import resolve_download_dir
        try:
            return str(resolve_download_dir(settings_store.get_download_dir() or None, create=False))
        except Exception:
            return settings_store.get_download_dir() or ""

    async def pick_dir(self, e=None) -> None:
        try:
            current = self.download_dir()
            path = await self._picker.get_directory_path(
                dialog_title="Carpeta de descargas",
                initial_directory=current if os.path.isdir(current) else None,
            )
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, f"No se pudo abrir el selector: {exc}", kind="error")
            return
        if path:
            settings_store.set_download_dir(path)
            if self.dir_text is not None:
                self.dir_text.value = self.download_dir()
                self.dir_text.update()

    def connect(self, e=None) -> None:
        if self._on_connect is not None:
            self._on_connect()

    # ── render ─────────────────────────────────────────────────────────

    def _render(self, initial: bool = False) -> None:
        step = ONBOARDING_STEPS[self._index]
        last = self._index == len(ONBOARDING_STEPS) - 1
        self._icon.value = step.icon
        self._title.value = step.title
        self._subtitle.value = step.subtitle
        self._counter.value = f"{self._index + 1}/{len(ONBOARDING_STEPS)}"
        self._fill.width = self._fill_width(self._index)
        self._items.controls = step.build(self)
        for c in self._items.controls:
            c.opacity = 0
            c.animate_opacity = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_IN_OUT)
        self._back_btn.visible = self._index > 0
        self._skip_btn.visible = not last
        self._next_slot.content = (
            _primary_btn("Empezar", PIcons.CHECK, self._on_finish, width=150, height=40) if last
            else _primary_btn("Siguiente", PIcons.ARROW_RIGHT, self._on_next, width=150, height=40)
        )
        if not initial:
            self.update()

    async def _enter(self, direction: int) -> None:
        """Entrada escalonada de los elementos del paso actual."""
        for c in list(self._items.controls):
            c.opacity = 1
            try:
                c.update()
            except Exception:
                return
            if not self._reduced_motion:
                await asyncio.sleep(ONBOARDING_STAGGER_MS / 1000)

    async def _go(self, delta: int) -> None:
        target = self._index + delta
        if self._busy or not 0 <= target < len(ONBOARDING_STEPS):
            return
        self._busy = True
        try:
            if self._reduced_motion:
                self._index = target
                self._render()
                await self._enter(delta)
                return
            self._body.opacity = 0
            self._body.offset = ft.Offset(-delta * ONBOARDING_SLIDE, 0)
            self._body.update()
            await asyncio.sleep(MOTION_ENTER_MS / 1000)
            self._index = target
            # Posiciona el lado de entrada sin animar y luego anima a 0.
            anim = self._body.animate_offset
            self._body.animate_offset = None
            self._body.offset = ft.Offset(delta * ONBOARDING_SLIDE, 0)
            self._render()
            await asyncio.sleep(0.02)
            self._body.animate_offset = anim
            self._body.offset = ft.Offset(0, 0)
            self._body.opacity = 1
            self._body.update()
            await self._enter(delta)
        finally:
            self._busy = False

    # ── handlers ───────────────────────────────────────────────────────

    async def _on_next(self, e=None) -> None:
        await self._go(1)

    async def _on_back(self, e=None) -> None:
        await self._go(-1)

    async def _on_skip(self, e=None) -> None:
        await self._close()

    async def _on_finish(self, e=None) -> None:
        await self._close()

    async def _close(self) -> None:
        if self._busy:
            return
        self._busy = True
        settings_store.set_onboarding_done(True)
        self._restore_key_handler()
        self.opacity = 0
        try:
            self.update()
        except Exception:
            pass
        if not self._reduced_motion:
            await asyncio.sleep(MOTION_PANEL_MS / 1000)
        self._bg.stop()
        if self._on_close is not None:
            self._on_close()
