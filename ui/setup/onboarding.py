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
from core import i18n
from core.i18n import t
from services import settings_store
from ui.components.skeletons import is_reduced_motion
from ui.player import player_discord
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.setup.onboarding_bg import OnboardingBackground, OnboardingDiscoBackground
from ui.theme.tokens import (
    ACCENT, BG_DEEP, BG_PANEL, BG_SURFACE, BORDER_CONTROL, BORDER_MUTED, FS_META, FS_ROW, MOBILE_TOUCH_TARGET,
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
    safe_update,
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

def _choice_tile(label: str, desc: str, *, active: bool, on_click, leading=None) -> tuple[ft.Container, ft.Control]:
    """Opción elegible de un paso (idioma, tema). Devuelve ``(tarjeta, marca)``."""
    from ui.theme import tokens as tok_mod

    check = app_icon(PIcons.CHECK_CIRCLE, size=18, color=tok_mod.ACCENT)
    check.visible = active
    texts = [app_text(label, size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_HEADLINE)]
    note = None
    if desc:
        note = app_text(desc, size=FS_META, color=TEXT_PRIMARY if active else TEXT_MUTED, font_family=FONT_TEXT)
        texts.append(note)
    tile = ft.Container(
        bgcolor=tok_mod.ACCENT_HALO if active else tok_mod.BG_SURFACE,
        border=ft.Border.all(1.5 if active else 0.8, tok_mod.ACCENT if active else tok_mod.BORDER_MUTED),
        border_radius=RADIUS_SM,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        ink=True,
        on_click=on_click,
        content=ft.Row(
            controls=[
                *([leading] if leading is not None else []),
                ft.Column(controls=texts, spacing=0, expand=True, tight=True),
                check,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )
    tile.data = note
    return tile, check


def _step_language(view: "OnboardingView") -> list[ft.Control]:
    """Cada idioma se nombra a sí mismo: se entiende aunque el actual no."""
    items: list[ft.Control] = []
    for code in ("es", "en"):
        tile, _check = _choice_tile(
            t(f"config.appearance.language.{code}"), "",
            active=code == i18n.get_language(),
            on_click=lambda _e, c=code: view.set_language(c),
        )
        tile.height = MOBILE_TOUCH_TARGET
        items.append(tile)
    if not view.choosing_language:
        items.append(app_text(t("setup.onboarding.language.restart_hint"), size=FS_META, color=TEXT_MUTED,
                              font_family=FONT_TEXT))
    return items


def _step_welcome(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.SIDEBAR_SIMPLE, t("setup.onboarding.welcome.nav_title"),
                 t("setup.onboarding.welcome.nav_desc")),
        _feature(PIcons.ARROWS_LEFT_RIGHT, t("setup.onboarding.welcome.platforms_title"),
                 t("setup.onboarding.welcome.platforms_desc")),
        _feature(PIcons.FOLDER_OPEN, t("setup.onboarding.welcome.local_title"),
                 t("setup.onboarding.welcome.local_desc")),
    ]


def _step_gestion(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.LINK, t("setup.onboarding.gestion.load_title"),
                 t("setup.onboarding.gestion.load_desc")),
        _feature(PIcons.SORT_ASCENDING, t("setup.onboarding.gestion.organize_title"),
                 t("setup.onboarding.gestion.organize_desc")),
        _feature(PIcons.ARROWS_LEFT_RIGHT, t("setup.onboarding.gestion.transfer_title"),
                 t("setup.onboarding.gestion.transfer_desc")),
        _feature(PIcons.DOWNLOAD_SIMPLE, t("setup.onboarding.gestion.export_title"),
                 t("setup.onboarding.gestion.export_desc")),
    ]


def _step_library(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.BOOKS, t("setup.onboarding.library.library_title"),
                 t("setup.onboarding.library.library_desc")),
        _feature(PIcons.DOWNLOAD_SIMPLE, t("setup.onboarding.library.downloads_title"),
                 t("setup.onboarding.library.downloads_desc")),
        _feature(PIcons.IMAGE, t("setup.onboarding.library.covers_title"),
                 t("setup.onboarding.library.covers_desc")),
    ]


def _step_flow(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.WAVEFORM, t("setup.onboarding.flow.discover"), t("setup.onboarding.flow.discover_desc")),
        _feature(PIcons.CLOCK_COUNTER_CLOCKWISE, t("setup.onboarding.flow.listening"), t("setup.onboarding.flow.listening_desc")),
        _feature(PIcons.ARROWS_CLOCKWISE, t("setup.onboarding.flow.follow"), t("setup.onboarding.flow.follow_desc")),
    ]


def _step_player(view: "OnboardingView") -> list[ft.Control]:
    from ui.mobile import is_android, is_mobile_preview

    items = [
        _feature(PIcons.DISC, t("setup.onboarding.player.scene_title"),
                 t("setup.onboarding.player.scene_desc")),
        _feature(PIcons.WAVEFORM, t("setup.onboarding.player.streaming_title"),
                 t("setup.onboarding.player.streaming_desc")),
        _feature(PIcons.BROADCAST, t("setup.onboarding.player.radio_title"),
                 t("setup.onboarding.player.radio_desc")),
        _feature(PIcons.MUSIC_NOTES, t("setup.onboarding.player.lyrics_title"),
                 t("setup.onboarding.player.lyrics_desc")),
    ]
    if not (is_android(view._page_ref) or is_mobile_preview()):
        items.append(
            _feature(PIcons.PICTURE_IN_PICTURE, t("setup.onboarding.player.mini_title"),
                     t("setup.onboarding.player.mini_desc")),
        )
        items.append(
            _feature(PIcons.KEY, t("setup.onboarding.player.shortcuts_title"),
                     t("setup.onboarding.player.shortcuts_desc")),
        )
    return items


def _step_prefs(view: "OnboardingView") -> list[ft.Control]:
    from ui.components.widgets import app_text_field

    nick_field = app_text_field(
        value=settings_store.get_profile_nick(),
        hint_text=t("setup.onboarding.prefs.nick_hint"),
        expand=True,
        on_submit=lambda e: settings_store.set_profile_nick(str(e.control.value or "")),
        on_blur=lambda e: settings_store.set_profile_nick(str(e.control.value or "")),
    )
    profile_row = ft.Row(
        controls=[
            app_icon(PIcons.USER, size=18, color=TEXT_MUTED),
            nick_field,
            _ghost_btn(t("flow.profile.photo_btn"), PIcons.IMAGE, view.pick_avatar, width=96, height=36),
        ],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    fmt = organize_dropdown(
        [(f, f.upper()) for f in AUDIO_FORMATS],
        settings_store.get_download_format(), t("setup.onboarding.prefs.format_label"), width=180,
    )
    fmt.on_select = lambda e: settings_store.set_download_format(str(e.control.value or ""))
    covers = app_switch(
        label=t("setup.onboarding.prefs.covers_online"),
        value=settings_store.get_covers_online(),
        on_change=lambda e: settings_store.set_covers_online(bool(e.control.value)),
    )
    updates = app_switch(
        label=t("setup.onboarding.prefs.updates_on_start"),
        value=settings_store.get_check_updates_on_start(),
        on_change=lambda e: settings_store.set_check_updates_on_start(bool(e.control.value)),
    )
    view.dir_text = app_text(
        view.download_dir(), size=FS_META, color=TEXT_PRIMARY, font_family=mono_family("regular"),
        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True,
    )
    folder = ft.Row(controls=[
        app_icon(PIcons.FOLDER, size=18, color=TEXT_MUTED),
        view.dir_text,
        _ghost_btn(t("setup.onboarding.prefs.change_btn"), PIcons.PENCIL_SIMPLE, view.pick_dir, width=120, height=36),
    ], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER)
    return [
        app_text(t("setup.onboarding.prefs.profile_label"), size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT),
        profile_row,
        ft.Container(height=SPACE_1),
        app_text(t("setup.onboarding.prefs.folder_label"), size=FS_SM, color=TEXT_MUTED,
                 font_family=FONT_TEXT),
        folder,
        ft.Container(height=SPACE_1),
        fmt,
        covers,
        updates,
        _feature(
            PIcons.DOWNLOAD_SIMPLE,
            t("setup.onboarding.prefs.ffmpeg_title"),
            t("setup.onboarding.prefs.ffmpeg_desc"),
        ),
        app_text(t("setup.onboarding.prefs.config_hint"), size=FS_SM, color=TEXT_MUTED,
                 font_family=FONT_TEXT),
    ]


def _step_system(view: "OnboardingView") -> list[ft.Control]:
    from services import desktop_integration

    env = desktop_integration.get_runtime_environment()

    if env.os_name == "linux":
        launcher_title = t("setup.onboarding.system.linux.launcher_title")
        launcher_desc = t("setup.onboarding.system.linux.launcher_desc")
        if env.is_appimage:
            update_title = t("setup.onboarding.system.linux.appimage_title")
            update_desc = t("setup.onboarding.system.linux.appimage_desc")
        else:
            update_title = t("setup.onboarding.system.linux.update_title")
            update_desc = t("setup.onboarding.system.linux.update_desc")
    elif env.os_name == "windows":
        if env.is_windows_installer:
            launcher_title = t("setup.onboarding.system.win_installer.launcher_title")
            launcher_desc = t("setup.onboarding.system.win_installer.launcher_desc")
            update_title = t("setup.onboarding.system.win_installer.update_title")
            update_desc = t("setup.onboarding.system.win_installer.update_desc")
        else:
            launcher_title = t("setup.onboarding.system.win_portable.launcher_title")
            launcher_desc = t("setup.onboarding.system.win_portable.launcher_desc")
            update_title = t("setup.onboarding.system.win_portable.update_title")
            update_desc = t("setup.onboarding.system.win_portable.update_desc")
    else:
        launcher_title = t("setup.onboarding.system.other.launcher_title")
        launcher_desc = t("setup.onboarding.system.other.launcher_desc")
        update_title = t("setup.onboarding.system.other.update_title")
        update_desc = t("setup.onboarding.system.other.update_desc")

    features = [
        _feature(PIcons.DESKTOP, launcher_title, launcher_desc),
        _feature(PIcons.ARROWS_CLOCKWISE, update_title, update_desc),
        _feature(PIcons.INFO, t("setup.onboarding.system.about_title"),
                 t("setup.onboarding.system.about_desc")),
    ]
    if player_discord.is_available(view._page_ref):
        features.append(_feature(PIcons.BROADCAST, t("setup.onboarding.system.discord_title"),
                                 t("setup.onboarding.system.discord_desc")))

    action_slot = ft.Container()

    def _render_action(st=None) -> None:
        if st is None:
            st = desktop_integration.get_shortcut_status()
        if env.is_windows_installer:
            action_slot.content = ft.Row(
                controls=[
                    app_icon(PIcons.CHECK_CIRCLE, color=SUCCESS, size=18, fill=True),
                    app_text(t("setup.onboarding.system.managed_by_installer"),
                             size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        elif st.installed and st.is_current:
            action_slot.content = ft.Row(
                controls=[
                    app_icon(PIcons.CHECK_CIRCLE, color=SUCCESS, size=18, fill=True),
                    app_text(t("setup.onboarding.system.shortcut_synced"), size=FS_SM, color=SUCCESS, font_family=FONT_TEXT),
                    ft.Container(width=SPACE_2),
                    _ghost_btn(t("setup.onboarding.system.reinstall_btn"), PIcons.ARROWS_CLOCKWISE, _on_click_install, width=120, height=36),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        elif st.installed and not st.is_current:
            action_slot.content = ft.Row(
                controls=[
                    _primary_btn(t("setup.onboarding.system.update_shortcut_btn"), PIcons.ARROWS_CLOCKWISE, _on_click_install, width=220, height=38),
                    app_text(t("setup.onboarding.system.shortcut_outdated"), size=FS_SM, color=WARNING, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        else:
            action_slot.content = ft.Row(
                controls=[
                    _primary_btn(t("setup.onboarding.system.create_shortcut_btn"), PIcons.PLUS, _on_click_install, width=200, height=38),
                    app_text(t("setup.onboarding.system.shortcut_optional"), size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT),
                ],
                spacing=SPACE_2,
                run_spacing=SPACE_1,
                wrap=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        try:
            action_slot.update()
        except Exception:
            pass

    def _on_click_install(e=None) -> None:
        async def _install_async() -> None:
            ok, msg = await asyncio.to_thread(desktop_integration.install_shortcut)
            kind = "info" if ok else "error"
            notify(view._page_ref, msg, kind=kind)
            st = await asyncio.to_thread(desktop_integration.get_shortcut_status)
            _render_action(st)

        try:
            asyncio.get_running_loop().create_task(_install_async())
        except RuntimeError:
            ok, msg = desktop_integration.install_shortcut()
            kind = "info" if ok else "error"
            notify(view._page_ref, msg, kind=kind)
            _render_action()

    async def _load_status_async() -> None:
        st = await asyncio.to_thread(desktop_integration.get_shortcut_status)
        _render_action(st)

    try:
        asyncio.get_running_loop().create_task(_load_status_async())
    except RuntimeError:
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
            t("setup.onboarding.connect.no_account_title"),
            t("setup.onboarding.connect.no_account_desc"),
        ),
        _feature(
            PIcons.ARROWS_LEFT_RIGHT,
            t("setup.onboarding.connect.when_needed_title"),
            t("setup.onboarding.connect.when_needed_desc"),
        ),
        _feature(
            PIcons.GLOBE,
            t("setup.onboarding.connect.browser_title"),
            t("setup.onboarding.connect.browser_desc"),
        ),
        _feature(
            PIcons.KEY,
            t("setup.onboarding.connect.manual_title"),
            t("setup.onboarding.connect.manual_desc"),
        ),
        _feature(
            PIcons.WAVEFORM,
            t("setup.onboarding.connect.integrations_title"),
            t("setup.onboarding.connect.integrations_desc"),
        ),
        ft.Row(controls=[
            _primary_btn(t("setup.onboarding.connect.configure_btn"), PIcons.GEAR,
                         view.connect, width=240, height=40),
        ]),
    ]
    if view._state is not None:
        view._connect_status_row = ft.Row(
            spacing=SPACE_1,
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
    ])
    return controls


def _step_appearance(view: "OnboardingView") -> list[ft.Control]:
    """Paso de Apariencia (I2): «Seguir el sistema» + 7 temas con preview en vivo."""
    from ui.theme import tokens as tok_mod
    from ui.theme.tokens import (
        IMPLEMENTED_THEMES,
        get_theme_swatches,
        reload_theme_live,
        resolve_effective_theme,
    )

    page = view._page_ref
    detected_sys = resolve_effective_theme("system", page=page)
    detected_name = t(f"config.theme.{detected_sys}.name")
    selected_ref = [settings_store.get_theme()]
    rows_by_id: dict[str, tuple[ft.Container, ft.Control]] = {}

    def _sync_selection_ui() -> None:
        cur = selected_ref[0]
        for tid, (tile, check_icon) in rows_by_id.items():
            active = tid == cur
            tile.bgcolor = tok_mod.ACCENT_HALO if active else tok_mod.BG_SURFACE
            if tile.data is not None:
                tile.data.color = tok_mod.TEXT_PRIMARY if active else tok_mod.TEXT_MUTED
            tile.border = ft.Border.all(
                1.5 if active else 0.8,
                tok_mod.ACCENT if active else tok_mod.BORDER_MUTED,
            )
            check_icon.color = tok_mod.ACCENT
            check_icon.visible = active

    def _pick(tid: str) -> None:
        selected_ref[0] = tid
        settings_store.set_theme(tid)
        reload_theme_live(page, tid)
        _sync_selection_ui()
        try:
            view._items.update()
        except Exception:
            pass

    def _swatch_dots(tid: str) -> ft.Row:
        eff = resolve_effective_theme(tid, page=page)
        bg_d, bg_s, acc = get_theme_swatches(eff)
        dots = [
            ft.Container(width=12, height=12, bgcolor=bg_d, border=ft.Border.all(0.8, tok_mod.BORDER_CONTROL), border_radius=RADIUS_SM),
            ft.Container(width=12, height=12, bgcolor=bg_s, border=ft.Border.all(0.8, tok_mod.BORDER_CONTROL), border_radius=RADIUS_SM),
            ft.Container(width=12, height=12, bgcolor=acc, border_radius=RADIUS_SM),
        ]
        for dot in dots:
            dot._skip_theme_recolor = True  # type: ignore[attr-defined]
        return ft.Row(
            controls=dots,
            spacing=SPACE_1,
            tight=True,
        )

    def _build_option(tid: str, label: str, desc: str) -> ft.Container:
        active = tid == selected_ref[0]
        tile, check = _choice_tile(
            label, desc, active=active, leading=_swatch_dots(tid),
            on_click=lambda _e, target=tid: _pick(target),
        )
        rows_by_id[tid] = (tile, check)
        return tile

    options: list[ft.Control] = [
        _build_option(
            "system",
            t("setup.onboarding.appearance.system_label", theme=detected_name),
            t("setup.onboarding.appearance.system_desc"),
        )
    ]
    for tid in IMPLEMENTED_THEMES:
        options.append(
            _build_option(
                tid,
                t(f"config.theme.{tid}.name"),
                t(f"config.theme.{tid}.note"),
            )
        )
    return options


def _step_done(view: "OnboardingView") -> list[ft.Control]:
    return [
        _feature(PIcons.CHECK_CIRCLE, t("setup.onboarding.done.ready_title"),
                 t("setup.onboarding.done.ready_desc")),
        _feature(PIcons.GEAR, t("setup.onboarding.done.settings_title"),
                 t("setup.onboarding.done.settings_desc")),
    ]


@dataclass(frozen=True)
class Step:
    key: str
    icon: str
    title_key: str
    subtitle_key: str
    build: Callable[["OnboardingView"], list[ft.Control]]

    @property
    def title(self) -> str:
        return t(self.title_key)

    @property
    def subtitle(self) -> str:
        return t(self.subtitle_key)


# Única lista de pasos. Añadir aquí al integrar funciones nuevas.
# «language» va primero: en la primera ejecución se muestra antes de construir la app.
ONBOARDING_STEPS: tuple[Step, ...] = (
    Step("language", PIcons.GLOBE, "setup.onboarding.step.language.title",
         "setup.onboarding.step.language.subtitle", _step_language),
    Step("welcome", PIcons.HAND_WAVING, "setup.onboarding.step.welcome.title",
         "setup.onboarding.step.welcome.subtitle",
         _step_welcome),
    Step("appearance", PIcons.SPARKLE, "setup.onboarding.step.appearance.title",
         "setup.onboarding.step.appearance.subtitle", _step_appearance),
    Step("gestion", PIcons.ARROWS_LEFT_RIGHT, "setup.onboarding.step.gestion.title",
         "setup.onboarding.step.gestion.subtitle", _step_gestion),
    Step("library", PIcons.BOOKS, "setup.onboarding.step.library.title",
         "setup.onboarding.step.library.subtitle", _step_library),
    Step("flow", PIcons.WAVEFORM, "setup.onboarding.step.flow.title",
         "setup.onboarding.step.flow.subtitle", _step_flow),
    Step("player", PIcons.MUSIC_NOTE, "setup.onboarding.step.player.title",
         "setup.onboarding.step.player.subtitle", _step_player),
    Step("prefs", PIcons.SLIDERS_HORIZONTAL, "setup.onboarding.step.prefs.title",
         "setup.onboarding.step.prefs.subtitle", _step_prefs),
    Step("system", PIcons.DESKTOP, "setup.onboarding.step.system.title",
         "setup.onboarding.step.system.subtitle", _step_system),
    Step("connect", PIcons.LINK, "setup.onboarding.step.connect.title",
         "setup.onboarding.step.connect.subtitle", _step_connect),
    Step("done", PIcons.ROCKET_LAUNCH, "setup.onboarding.step.done.title",
         "setup.onboarding.step.done.subtitle", _step_done),
)


class OnboardingView(ft.Container):
    """Overlay a pantalla completa.

    Args:
        page: Página Flet.
        on_connect: Abre el asistente de credenciales.
        on_close: Se invoca tras el fundido de salida (quitar el overlay).
        bg_mode: Fondo animado (``"disco"`` por defecto o lectura de ``settings_store.get_bg_mode()``,
            ``"constellation"``, ``"vinyl"`` o ``"none"``).
        phase: ``"language"`` solo elige el idioma (antes de construir la app),
            ``"tour"`` sigue desde el paso siguiente y ``"full"`` recorre todo.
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
                 state=None, phase: str = "full") -> None:
        super().__init__(
            expand=True, bgcolor=BG_DEEP, opacity=1,
            animate_opacity=ft.Animation(MOTION_PANEL_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        self._page_ref = page
        self._on_connect = on_connect
        self._on_close = on_close
        self._state = state
        self.choosing_language = phase == "language"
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
        existing_picker = getattr(page, "_onboarding_picker", None)
        if isinstance(existing_picker, ft.FilePicker):
            self._picker = existing_picker
        else:
            self._picker = ft.FilePicker()
            if hasattr(page, "services") and isinstance(page.services, list):
                page.services.append(self._picker)
            try:
                setattr(page, "_onboarding_picker", self._picker)
            except Exception:
                pass
        self._bg_mode = self._resolve_bg_mode(bg_mode)
        self._bg = self._create_background(self._bg_mode, self._reduced_motion)

        from ui.components.widgets import ui_scale_factor
        from ui.mobile import is_android, is_compact, is_mobile_preview
        from ui.theme.tokens import MOBILE_DIALOG_MARGIN

        self._on_android = is_android(page)
        self._mobile_only = self._on_android or is_mobile_preview()
        self._steps: tuple[Step, ...] = (
            tuple(s for s in ONBOARDING_STEPS if s.key != "system")
            if self._mobile_only
            else ONBOARDING_STEPS
        )
        self._total = len(self._steps)
        self._offset = 0
        if self.choosing_language:
            self._steps = self._steps[:1]
        elif phase == "tour":
            self._steps = self._steps[1:]
            self._offset = 1
        _compact = is_compact(page)
        self._compact = _compact
        if _compact:
            scale_f = ui_scale_factor(page=page) or 1.0
            raw_w = float(getattr(page, "width", 0) or (0 if self._on_android else getattr(getattr(page, "window", None), "width", 0)) or 384)
            raw_h = float(getattr(page, "height", 0) or (0 if self._on_android else getattr(getattr(page, "window", None), "height", 0)) or 832)
            eff_w = raw_w / scale_f
            eff_h = raw_h / scale_f
            card_w = min(ONBOARDING_CARD_W, max(300, int(eff_w - MOBILE_DIALOG_MARGIN)))
            card_h = min(640, max(440, int(eff_h * 0.72)))
            card_pad = SPACE_3
            track_w = max(140, card_w - 2 * card_pad - 70)
        else:
            card_w = ONBOARDING_CARD_W
            card_h = ONBOARDING_CARD_H
            card_pad = _PAD
            track_w = _INNER_W - 70
        self._track_w = track_w

        self._fill = ft.Container(
            height=PLAYER_PROGRESS_H, bgcolor=ACCENT, border_radius=PLAYER_PROGRESS_H,
            width=self._fill_width(0),
            animate=ft.Animation(PLAYER_PROGRESS_ANIM_MS, ft.AnimationCurve.EASE_IN_OUT),
        )
        self._counter = app_text("", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"))
        self._title = app_text("", size=FS_SEC, color=TEXT_PRIMARY, font_family=FONT_HEADLINE)
        self._subtitle = app_text("", size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT)
        self._icon = app_icon(PIcons.CIRCLE, size=24 if _compact else 26, color=ACCENT)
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
            ], spacing=SPACE_1, scroll=ft.ScrollMode.AUTO),
        )
        btn_h = 38 if _compact else 40
        self._btn_h = btn_h
        self._next_slot = ft.Container()

        self._nav_row = ft.Row(
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        card = ft.Container(
            width=card_w, height=card_h,
            bgcolor=ft.Colors.with_opacity(ONBOARDING_CARD_ALPHA, BG_SURFACE),
            border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SM,
            shadow=paper_shadow(),
            padding=ft.Padding.all(card_pad),
            content=ft.Column(controls=[
                ft.Row(controls=[
                    ft.Container(
                        width=track_w, height=PLAYER_PROGRESS_H, bgcolor=BORDER_MUTED,
                        border_radius=PLAYER_PROGRESS_H, alignment=ft.Alignment.CENTER_LEFT,
                        content=self._fill,
                    ),
                    self._counter,
                ], spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.CENTER),
                ft.Container(height=SPACE_2 if _compact else SPACE_3),
                self._body,
                self._nav_row,
            ], spacing=SPACE_2),
        )
        self._stack = ft.Stack(
            expand=True, fit=ft.StackFit.EXPAND,
            controls=[self._bg, ft.Container(expand=True, alignment=ft.Alignment.CENTER, content=card)],
        )
        self.content = self._stack
        self._build_nav()
        self._render(initial=True)

    def _build_nav(self) -> None:
        self._skip_btn = _ghost_btn(t("setup.onboarding.nav.skip"), PIcons.SKIP_FORWARD, self._on_skip,
                                    width=None if self._compact else 120, height=self._btn_h)
        self._back_btn = _ghost_btn(t("setup.onboarding.nav.back"), PIcons.ARROW_LEFT, self._on_back,
                                    width=None if self._compact else 130, height=self._btn_h)
        self._nav_row.controls = [self._skip_btn, ft.Container(expand=True), self._back_btn, self._next_slot]

    def set_language(self, code: str) -> None:
        """Guarda el idioma y repinta la guía al momento."""
        settings_store.set_language(code)
        i18n.set_language(code)
        self._build_nav()
        self._render(entering=False)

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
                detail = hint.split("·", 1)[1].strip() if "·" in hint else t("setup.onboarding.status.active")
            elif status is False:
                icon_name, color = PIcons.WARNING, WARNING
                detail = t("setup.onboarding.status.none")
            else:
                icon_name, color = PIcons.ARROWS_CLOCKWISE, TEXT_MUTED
                detail = t("setup.onboarding.status.checking")
            chips.append(
                ft.Container(
                    bgcolor=BG_PANEL,
                    border=ft.Border.all(1, BORDER_CONTROL),
                    border_radius=RADIUS_SM,
                    padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                    tooltip=f"{platform}: {detail}",
                    content=ft.Row(
                        controls=[
                            app_icon(icon_name, size=FS_SM, color=color, fill=(status is True)),
                            app_text(platform, size=FS_META, color=color if status is not None else TEXT_MUTED,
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
            if self._index == len(self._steps) - 1:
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
        if win is not None and not self._on_android:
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

    def _fill_width(self, index: int) -> float:
        return self._track_w * (index + self._offset + 1) / self._total

    @staticmethod
    def download_dir() -> str:
        from engine.download_paths import resolve_download_dir
        try:
            return str(resolve_download_dir(settings_store.get_download_dir() or None, create=False))
        except Exception:
            return settings_store.get_download_dir() or ""

    async def pick_dir(self, e=None) -> None:
        try:
            current = self.download_dir()
            path = await self._picker.get_directory_path(
                dialog_title=t("setup.onboarding.prefs.picker_title"),
                initial_directory=current if os.path.isdir(current) else None,
            )
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, t("setup.onboarding.prefs.picker_error", error=exc), kind="error")
            return
        if path:
            settings_store.set_download_dir(path)
            if self.dir_text is not None:
                self.dir_text.value = self.download_dir()
                safe_update(self.dir_text)

    async def pick_avatar(self, e=None) -> None:
        try:
            files = await self._picker.pick_files(
                allow_multiple=False,
                allowed_extensions=["png", "jpg", "jpeg", "webp"],
            )
        except Exception as exc:  # noqa: BLE001
            notify(self._page_ref, f"No se pudo seleccionar imagen: {exc}", kind="error")
            return
        if files:
            src = getattr(files[0], "path", None) or ""
            if src and settings_store.save_profile_avatar_from_file(src):
                notify(self._page_ref, t("setup.onboarding.prefs.avatar_saved"), kind="success")

    def connect(self, e=None) -> None:
        if self._on_connect is not None:
            self._on_connect()

    # ── render ─────────────────────────────────────────────────────────

    def _render(self, initial: bool = False, *, entering: bool = True) -> None:
        step = self._steps[self._index]
        last = self._index == len(self._steps) - 1
        self._icon.value = step.icon
        self._title.value = step.title
        self._subtitle.value = step.subtitle
        self._counter.value = f"{self._index + self._offset + 1}/{self._total}"
        self._fill.width = self._fill_width(self._index)
        self._items.controls = step.build(self)
        for c in self._items.controls:
            c.opacity = 0 if entering else 1
            c.animate_opacity = ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_IN_OUT)
        self._back_btn.visible = self._index > 0
        self._skip_btn.visible = not last
        next_w = None if self._compact else 150
        next_h = 38 if self._compact else 40
        self._next_slot.content = (
            _primary_btn(t("setup.onboarding.nav.start"), PIcons.CHECK, self._on_finish, width=next_w, height=next_h)
            if last and not self.choosing_language
            else _primary_btn(t("setup.onboarding.nav.next"), PIcons.ARROW_RIGHT,
                              self._on_finish if last else self._on_next, width=next_w, height=next_h)
        )
        if not initial:
            safe_update(self)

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
        if self._busy or not 0 <= target < len(self._steps):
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
            safe_update(self._body)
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
            safe_update(self._body)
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
        if not self.choosing_language:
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
