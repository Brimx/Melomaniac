"""ui/shell/ui_navigation.py — Montaje de vistas y navegación entre secciones."""

from __future__ import annotations

import asyncio
from typing import Any

from core.config import LOCAL_LIBRARY_LABEL
from core.models import LoadState, Track
from ui.components.widgets import safe_update
from ui.shell.nav_rail import (
    ACTIVITY_MODULE_IDX,
    FLOW_MODULE_IDX,
    HOME_MODULE_IDX,
    LISTENING_MODULE_IDX,
    SEARCH_MODULE_IDX,
    STATISTICS_MODULE_IDX,
    SYNC_MODULE_IDX,
)
from ui.views.home_view import HomeView


def _mount_home_view(ui) -> None:
    """Construye HomeView (Inicio 3.1) y lo registra en ``HOME_MODULE_IDX``."""
    panels = getattr(ui, "_module_panels", None)
    stack = getattr(ui, "_module_stack", None)
    if panels is None or stack is None:
        return
    home = HomeView(
        ui.page,
        ui.state,
        library_state=getattr(ui, "library_state", None),
        player_bar=getattr(ui, "player_bar", None),
        on_navigate=lambda idx: ui._select_module(idx) if hasattr(ui, "_select_module") else None,
        on_open_playlist=ui._open_playlist_from_home,
        on_open_album=ui._navigate_to_album,
        on_open_artist=ui._navigate_to_artist,
        on_open_wizard=ui._open_wizard_for_platform,
        on_new_sync=ui._open_new_sync_from_home,
        on_import_favorites=ui._open_import_favorites_from_home,
        on_create_playlist=ui._open_create_playlist_from_home,
    )
    home.visible = False
    ui._panel_inicio = home
    if len(panels) > HOME_MODULE_IDX:
        panels[HOME_MODULE_IDX] = home
    else:
        panels.append(home)
    if getattr(ui, "_current_module", 0) == HOME_MODULE_IDX:
        for ctrl in stack.controls:
            if ctrl is not home:
                ctrl.visible = False
        home.visible = True
        if home not in stack.controls:
            stack.controls.append(home)
    ui._mount_search_view()
    ui._mount_music_views()
    if (
        ui.on_show_welcome is not None
        and getattr(ui, "_current_module", 0) == 0
        and ui.state.load_state == LoadState.IDLE
        and not ui.state.tracks
        and hasattr(ui, "_select_module")
    ):
        ui._select_module(HOME_MODULE_IDX)


def _mount_music_views(ui) -> None:
    from ui.views.flow_view import FlowView
    from ui.views.insights_view import InsightsView
    from ui.views.sync_view import SyncView

    def listening():
        ui._select_module(LISTENING_MODULE_IDX)

    def statistics():
        ui._module_panels[STATISTICS_MODULE_IDX].select_statistics("listening")
        ui._select_module(STATISTICS_MODULE_IDX)

    def insights(mode):
        return InsightsView(
            ui.page, ui.state, mode=mode, player_bar=ui.player_bar, file_picker=ui._file_picker,
            on_listening=listening, on_statistics=statistics,
        )

    ui._panel_flow = FlowView(
        ui.page, ui.state, player_bar=ui.player_bar,
        on_add=ui._on_row_add_to_playlist,
        on_artist=ui._navigate_to_artist, on_album=ui._navigate_to_album,
        on_listening=listening, on_statistics=statistics,
        file_picker=ui._file_picker,
        on_identity_changed=ui._on_profile_identity_changed,
    )
    ui._panel_sync = SyncView(
        ui.page, ui.state, library_state=getattr(ui, "library_state", None),
        on_activity=lambda: ui._select_module(ACTIVITY_MODULE_IDX),
        on_downloads=lambda: ui._select_module(2),
    )
    for idx, panel in (
        (FLOW_MODULE_IDX, ui._panel_flow),
        (LISTENING_MODULE_IDX, insights("listening")),
        (STATISTICS_MODULE_IDX, insights("statistics")),
        (SYNC_MODULE_IDX, ui._panel_sync),
        (ACTIVITY_MODULE_IDX, insights("activity")),
    ):
        panel.visible = ui._current_module == idx
        ui._module_panels[idx:idx + 1] = [panel]


def _follow_playlist(ui, summary) -> None:
    ui._select_module(SYNC_MODULE_IDX)
    ui._panel_sync.open_new(summary)


def _on_profile_identity_changed(ui) -> None:
    refresh_rail_prof = getattr(ui, "_refresh_rail_profile", None)
    if callable(refresh_rail_prof):
        try:
            refresh_rail_prof(update=True)
        except Exception:
            pass
    ms = getattr(ui, "_mobile_shell", None)
    if ms is not None and hasattr(ms, "refresh_profile_avatar"):
        try:
            ms.refresh_profile_avatar()
            safe_update(ms.header)
        except Exception:
            pass
    home = getattr(ui, "_panel_inicio", None) or getattr(ui, "_panel_home", None)
    if home is not None and hasattr(home, "refresh"):
        try:
            home.refresh()
        except Exception:
            pass


def _open_profile_dialog(ui) -> None:
    picker = getattr(ui, "_file_picker", None)
    on_identity_changed = ui._on_profile_identity_changed

    flow_panel = getattr(ui, "_panel_flow", None)
    if flow_panel is not None and hasattr(flow_panel, "open_profile_dialog"):
        flow_panel.open_profile_dialog(
            picker=picker,
            on_identity_changed=on_identity_changed,
        )
        return

    async def _open() -> None:
        from ui.dialogs.flow_profile_dialog import show_flow_profile_dialog

        insights = ui.state.insights
        playlists = (
            await asyncio.to_thread(insights.flow_profile_playlists)
            if hasattr(insights, "flow_profile_playlists")
            else []
        )
        show_flow_profile_dialog(
            ui.page,
            insights,
            on_changed=None,
            playlists=playlists,
            picker=picker,
            on_identity_changed=on_identity_changed,
        )

    ui.page.run_task(_open)


def _mount_search_view(ui) -> None:
    """Construye SearchView (Buscar 3.11) y lo registra en ``SEARCH_MODULE_IDX``."""
    panels = getattr(ui, "_module_panels", None)
    stack = getattr(ui, "_module_stack", None)
    if panels is None or stack is None:
        return
    from ui.views.search_view import SearchView

    def _load_in_gestion(tracks: list[Track], title: str, platform: str) -> None:
        cat = getattr(ui, "_catalog", None)
        if cat is not None and hasattr(cat, "_load_catalog_tracks_into_gestion"):
            cat._load_catalog_tracks_into_gestion(tracks, title, platform=platform)
        if hasattr(ui, "_select_module"):
            ui._select_module(0)

    search = SearchView(
        ui.page,
        ui.state,
        library_state=getattr(ui, "library_state", None),
        player_bar=getattr(ui, "player_bar", None),
        on_load_in_gestion=_load_in_gestion,
        on_open_downloads=lambda: ui._select_module(2) if hasattr(ui, "_select_module") else None,
    )
    search.visible = False
    ui._panel_buscar = search
    # Vista flotante contextual de Artista/Álbum: se muestra sobre el módulo
    # activo sin mover la selección del rail/barra inferior.
    entity_view = SearchView(
        ui.page,
        ui.state,
        library_state=getattr(ui, "library_state", None),
        player_bar=getattr(ui, "player_bar", None),
        on_load_in_gestion=_load_in_gestion,
        on_open_downloads=lambda: ui._select_module(2) if hasattr(ui, "_select_module") else None,
        on_close_overlay=ui._close_entity_overlay,
    )
    entity_view.visible = False
    ui._entity_view = entity_view
    pb = getattr(ui, "player_bar", None)
    if pb is not None:
        pb._on_view_artist = ui._navigate_to_artist
        pb._on_view_album = ui._navigate_to_album
    if len(panels) > SEARCH_MODULE_IDX:
        panels[SEARCH_MODULE_IDX] = search
    else:
        panels.append(search)
    if getattr(ui, "_current_module", 0) == SEARCH_MODULE_IDX:
        for ctrl in stack.controls:
            if ctrl is not search:
                ctrl.visible = False
        search.visible = True
        if search not in stack.controls:
            stack.controls.append(search)


def _active_module_panel(ui) -> Any:
    """Devuelve el panel del módulo activo según ``_current_module``."""
    panels = getattr(ui, "_module_panels", None)
    idx = getattr(ui, "_current_module", 0)
    if isinstance(panels, (list, tuple)) and 0 <= idx < len(panels):
        return panels[idx]
    return None


def _close_entity_overlay(ui) -> None:
    ev = getattr(ui, "_entity_view", None)
    stack = getattr(ui, "_module_stack", None)
    changed = False
    was_open = False
    if ev is not None and ev.visible:
        ev.visible = False
        changed = True
        was_open = True
    if was_open:
        curr = _active_module_panel(ui)
        if curr is not None:
            curr.visible = True
            if stack is not None and curr not in stack.controls:
                stack.controls.append(curr)
    if changed:
        if not safe_update(stack):
            safe_update(ev)


def _open_entity_target(ui) -> Any:
    """Devuelve la vista destino sin mover el rail: Buscar si ya estás ahí, o el overlay contextual."""
    if getattr(ui, "_current_module", 0) == SEARCH_MODULE_IDX:
        ui._close_entity_overlay()
        return getattr(ui, "_panel_buscar", None)
    ev = getattr(ui, "_entity_view", None)
    if ev is not None:
        stack = getattr(ui, "_module_stack", None)
        changed = False
        curr = _active_module_panel(ui)
        if curr is not None and curr is not ev and getattr(curr, "visible", True):
            curr.visible = False
            changed = True
        if stack is not None:
            for ctrl in list(stack.controls):
                if ctrl is not ev and getattr(ctrl, "visible", True):
                    ctrl.visible = False
                    changed = True
            if ev not in stack.controls:
                stack.controls.append(ev)
                changed = True
        if not ev.visible:
            ev.visible = True
            changed = True
        if changed:
            if not safe_update(stack):
                safe_update(ev)
        return ev
    return getattr(ui, "_panel_buscar", None)


def _navigate_to_artist(ui, artist_name: str, platform: str = "") -> None:
    """Cierra la escena si está abierta y muestra el perfil del artista sin mover el rail."""
    pb = getattr(ui, "player_bar", None)
    scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
    if scene is not None and getattr(scene, "is_open", False):
        try:
            scene.close()
        except Exception:
            pass
    target = ui._open_entity_target()
    if target is not None and hasattr(target, "open_artist_by_name"):
        target.open_artist_by_name(artist_name, platform)


def _navigate_to_album(ui, album_name: str, artist_name: str = "", platform: str = "") -> None:
    """Cierra la escena si está abierta y muestra el álbum sin mover el rail."""
    pb = getattr(ui, "player_bar", None)
    scene = getattr(pb, "_now_playing_scene", None) if pb is not None else None
    if scene is not None and getattr(scene, "is_open", False):
        try:
            scene.close()
        except Exception:
            pass
    target = ui._open_entity_target()
    if target is not None and hasattr(target, "open_album_by_name"):
        target.open_album_by_name(album_name, artist_name, platform)


def _open_playlist_from_home(ui, summary) -> None:
    """Abre una playlist reciente desde Inicio saltando a Biblioteca."""
    if hasattr(ui, "_select_module"):
        ui._select_module(1)
    lib_panel = getattr(ui, "_panel_biblioteca", None)
    opener = getattr(lib_panel, "_on_open_playlist", None) if lib_panel is not None else None
    if callable(opener) and summary is not None:
        opener(summary)


def _open_new_sync_from_home(ui) -> None:
    """Abre directamente el diálogo de nueva sincronización desde Inicio."""
    from ui.dialogs.sync_link import open_link_dialog

    runner = getattr(ui.state, "playlist_sync", None)
    if runner is None:
        return
    panel_sync = getattr(ui, "_panel_sync", None)
    refresh = panel_sync.refresh if panel_sync is not None and hasattr(panel_sync, "refresh") else (lambda: None)
    ui.page.run_task(
        open_link_dialog,
        ui.page,
        runner,
        getattr(ui, "library_state", None),
        refresh,
        None,
        getattr(ui, "_file_picker", None),
        getattr(panel_sync, "start", None),
    )


def _open_import_favorites_from_home(ui) -> None:
    """Abre directamente la importación de favoritos desde Inicio."""
    from ui.dialogs.favorite_import import show_favorite_import

    show_favorite_import(
        ui.page,
        getattr(ui, "_file_picker", None),
        getattr(ui.state, "service", None),
    )


def _open_create_playlist_from_home(ui) -> None:
    """Abre directamente el diálogo de crear playlist desde Inicio."""
    from ui.dialogs.create_playlist_dialog import show_create_playlist_dialog

    def _on_created(platform: str, _pid: str) -> None:
        lib_panel = getattr(ui, "_panel_biblioteca", None)
        cb = getattr(lib_panel, "_on_created_playlist", None) if lib_panel is not None else None
        if callable(cb):
            cb(platform, _pid)

    show_create_playlist_dialog(
        ui.page,
        service=getattr(ui.state, "service", None),
        library_state=getattr(ui, "library_state", None),
        default_platform=LOCAL_LIBRARY_LABEL,
        picker=getattr(ui, "_file_picker", None),
        on_created=_on_created,
    )
