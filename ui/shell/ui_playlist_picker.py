"""ui/shell/ui_playlist_picker.py — Selector de playlists y campo de enlace de Gestión."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t, tn
from core.state import AppState


def _on_toggle_url_field(ui, _e=None) -> None:
    """Alterna entre elegir de la biblioteca y pegar una URL o ID."""
    ui._apply_url_mode(not ui._url_mode)


def _apply_url_mode(ui, enabled: bool) -> None:
    """Muestra el campo de ID y «Cargar» solo en modo avanzado; el selector, si no."""
    ui._url_mode = bool(enabled)
    ui._id_field.visible = ui._url_mode
    if hasattr(ui, "_load_btn"):
        ui._load_btn.visible = ui._url_mode
    ui._url_toggle_label.value = (
        t("manage.sidebar.choose_from_library")
        if ui._url_mode
        else t("manage.sidebar.advanced_btn")
    )
    if ui._url_mode:
        ui._playlist_pick.visible = False
        ui._playlist_help.visible = False
    else:
        ui._id_field.value = ""
        # Se releen las opciones: mientras estaba en modo URL pudo
        # cambiar el origen o terminar una sincronización en Biblioteca.
        ui._refresh_playlist_picker(ui.state.source)
        ui._spawn_playlist_picker_sync(ui.state.source)
    for ctrl in (ui._id_field, ui._url_toggle_label, ui._use_url_btn, getattr(ui, "_load_btn", None)):
        if ctrl is None:
            continue
        try:
            ctrl.update()
        except Exception:
            pass
    if getattr(ui, "state", None) is not None and hasattr(ui, "_empty_hint_text"):
        is_local_src = ui.state.source in AppState.LOCAL_SOURCES
        ui._sync_platform_ui(ui.state, is_local_src)


def _on_playlist_pick(ui, e=None) -> None:
    """Carga la playlist elegida en el selector."""
    pid = str(getattr(e.control, "value", "") or "")
    if not pid:
        return
    asyncio.create_task(ui._load_picked_playlist(pid))


async def _load_picked_playlist(ui, pid: str) -> None:
    ui._completion_snack_shown = False
    await ui.state.load_playlist(pid)


def _spawn_playlist_picker_sync(ui, platform: str) -> None:
    """Lanza la sincronización bajo demanda del selector si no hay caché.

    Sin bucle en ejecución (pruebas síncronas) no hace nada.
    """
    from ui.components.widgets import spawn_task

    spawn_task(ui._ensure_playlist_picker_synced(platform))


async def _ensure_playlist_picker_synced(ui, platform: str) -> None:
    """Sincroniza ``platform`` si el selector está vacío y lo repuebla.

    Solo se invoca ante una acción explícita del usuario (cambiar el
    origen o salir del modo URL), nunca al abrir/renderizar Gestión;
    en Android comparte el mismo sidebar y no añade tráfico extra.
    """
    if ui._url_mode or platform not in AppState.PLATFORMS:
        return
    lib = getattr(ui, "library_state", None)
    if lib is None:
        return
    try:
        if lib.get_playlists(platform):
            return
    except Exception:
        return
    help_ctrl = getattr(ui, "_playlist_help", None)
    if help_ctrl is not None:
        help_ctrl.value = t("manage.sidebar.syncing_playlists", platform=platform)
        help_ctrl.visible = True
        try:
            help_ctrl.update()
        except Exception:
            pass
    from ui.dialogs.transfer_helpers import ensure_lib_synced

    await ensure_lib_synced(lib, platform)
    if ui._url_mode or ui.state.source != platform:
        return
    ui._refresh_playlist_picker(platform)


def _refresh_playlist_picker(ui, platform: str) -> None:
    """Rellena el selector con lo ya sincronizado para ``platform``.

    Solo lee la caché de ``LibraryState``: abrir Gestión no debe disparar
    tres sincronizaciones contra las APIs.
    """
    if ui._url_mode:
        return
    picker = getattr(ui, "_playlist_pick", None)
    if picker is None:
        return
    lib = getattr(ui, "library_state", None)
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
    ui._playlist_help.visible = True
    if has_items:
        ui._playlist_help.value = tn(
            "manage.sidebar.synced_one",
            "manage.sidebar.synced_other",
            len(items),
        )
    else:
        ui._playlist_help.value = t("manage.sidebar.no_synced_playlists_platform")
    for ctrl in (picker, ui._playlist_help):
        try:
            ctrl.update()
        except Exception:
            pass
