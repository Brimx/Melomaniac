"""ui/mobile/manage_mobile.py — Vista compacta de Gestión para móvil.

Reemplaza el ``sidebar.py`` fijo izquierdo en modo compacto por:
- Cabecera colapsable «Fuente y destino» que abre un ``ft.BottomSheet`` con los
  controles existentes del sidebar (sin duplicar estado ni callbacks).
- Lista compacta reutilizando el área de pistas de ``PlaylistManagerUI``
  (ocultando la columna Álbum en modo compacto y manteniendo ``⋮`` siempre
  visible con objetivo táctil >= 48 dp).
- Barra de acción inferior fija (Transferir / Organizar / Dividir) sincronizada
  con ``compute_contextual_actions_state(state)``.
"""

from __future__ import annotations

from typing import Any, Callable

import flet as ft

from core.i18n import t
from core.models import LoadState, Track
from ui.components.song_row import _thumb_content_for, update_thumb_content
from ui.components.surfaces import apply_surface_style, outer_margin, reserve_overlay
from ui.components.widgets import (
    _primary_btn,
    app_text,
    kicker,
    safe_update,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    BORDER_ROW,
    ROW_DIVIDER_W,
    DECOR_LINE,
    FS_META,
    FS_SM,
    MOBILE_ACTION_BAR_H,
    MOBILE_TOUCH_TARGET,
    RADIUS_NONE,
    RADIUS_SHARP,
    SKELETON_DARK,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
)


class CompactTrackRow(ft.Container):
    """Fila compacta de pista para móvil: portada + título/artista + duración + ⋮."""

    _isolated = True

    def __init__(
        self,
        track: Track,
        *,
        on_tap: Callable[[Track], Any] | None = None,
        on_menu: Callable[[Track, Any], Any] | None = None,
        on_toggle: Callable[[Track], Any] | None = None,
        draggable: bool = False,
    ) -> None:
        self._track = track
        self.track = track
        def _on_cb_change(_e) -> None:
            from ui.components.widgets import control_page, haptic

            haptic(control_page(self), "selection")
            if on_toggle:
                on_toggle(track)

        self._cb = (
            ft.Checkbox(
                value=bool(getattr(track, "selected", True)),
                active_color=ACCENT,
                on_change=_on_cb_change,
            )
            if on_toggle is not None
            else None
        )
        from ui.theme import tokens as _tok

        self._img_url = getattr(track, "img_url", "") or ""
        self._thumb = thumb = ft.Container(
            width=44,
            height=44,
            border_radius=_tok.RADIUS_ART,
            bgcolor=SKELETON_DARK,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(getattr(track, "img_url", "") or "", box=44, icon_size=16),
        )
        title_txt = app_text(
            track.name or "—",
            size=FS_SM,
            color=TEXT_PRIMARY,
            font_family=font_family_for(track.name or "", "semibold"),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        artist_txt = app_text(
            track.artist or "—",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=font_family_for(track.artist or ""),
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        dur_txt = app_text(
            getattr(track, "duration", "") or "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=mono_family("regular"),
        )
        menu_btn = app_icon_button(
            PIcons.DOTS_THREE_VERTICAL,
            icon_color=TEXT_MUTED,
            size=20,
            tooltip=t("components.context_menu.more_options"),
            on_click=(lambda e: on_menu(track, e)) if on_menu else None,
            width=40,
            height=MOBILE_TOUCH_TARGET,
        )

        row_controls: list[ft.Control] = []
        if draggable:
            row_controls.append(
                ft.ReorderableDragHandle(
                    content=ft.Container(
                        width=18,
                        height=44,
                        alignment=ft.Alignment.CENTER,
                        content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=DECOR_LINE),
                    ),
                    mouse_cursor=ft.MouseCursor.GRAB,
                )
            )
        if self._cb is not None:
            row_controls.append(self._cb)
        row_controls.extend([
            thumb,
            ft.Column(
                controls=[title_txt, artist_txt],
                spacing=SPACE_0,
                tight=True,
                expand=True,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            dur_txt,
            menu_btn,
        ])
        row_body = ft.Row(
            controls=row_controls,
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        def _on_long(e) -> None:
            from ui.components.widgets import control_page, haptic

            haptic(control_page(self), "medium")
            if on_menu:
                on_menu(track, e)

        super().__init__(
            height=60,
            bgcolor=None,
            border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
            border_radius=RADIUS_NONE,
            padding=ft.Padding.only(left=SPACE_2 if self._cb else SPACE_3, right=SPACE_1),
            ink=True,
            on_click=(lambda _e: on_tap(track)) if on_tap else None,
            on_long_press=_on_long if on_menu else None,
            content=row_body,
        )

    def refresh(self, track: Track, *, notify: bool = True, **_kwargs) -> bool:
        """Actualiza selección de la fila compacta cuando cambia el estado."""
        self._track = track
        self.track = track
        dirty = False
        if self._cb is not None:
            sel = bool(getattr(track, "selected", True))
            if self._cb.value != sel:
                self._cb.value = sel
                dirty = True
                if notify:
                    safe_update(self._cb)
        img_url = getattr(track, "img_url", "") or ""
        if img_url != self._img_url:
            self._img_url = img_url
            update_thumb_content(self._thumb, img_url, box=44, icon_size=16)
            dirty = True
            if notify:
                safe_update(self._thumb)
        return dirty


class MobileManageView(ft.Column):
    """Envoltorio compacto de Gestión: resumen Fuente/Destino + lista + barra inferior fija."""

    def __init__(self, ui: Any) -> None:
        self._ui = ui
        self._page_ref = ui.page
        self._sheet: ft.BottomSheet | None = None

        self._summary_title = app_text(
            t("manage.mobile.source_dest_title"),
            size=FS_SM,
            color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_BOLD,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._summary_sub = app_text(
            "",
            size=FS_META,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
            max_lines=1,
            overflow=ft.TextOverflow.ELLIPSIS,
        )
        self._summary_count = app_text(
            "",
            size=FS_META,
            color=ACCENT,
            font_family=mono_family("regular"),
            no_wrap=True,
        )
        self._summary_bar = ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_1 + 2),
            ink=True,
            on_click=lambda _e: self.open_source_dest_sheet(),
            content=ft.Row(
                controls=[
                    app_icon(PIcons.ARROWS_LEFT_RIGHT, size=18, color=ACCENT),
                    ft.Column(
                        controls=[
                            ft.Row(
                                controls=[self._summary_title, self._summary_count],
                                spacing=SPACE_2,
                                vertical_alignment=ft.CrossAxisAlignment.CENTER,
                            ),
                            self._summary_sub,
                        ],
                        spacing=SPACE_0,
                        tight=True,
                        expand=True,
                    ),
                    ft.Container(
                        width=40,
                        height=40,
                        alignment=ft.Alignment.CENTER,
                        content=app_icon(PIcons.SLIDERS_HORIZONTAL, size=19, color=TEXT_PRIMARY),
                    ),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        # Barra de acción inferior fija compacta: [Transferir] + botón «⋯» (Organizar/Dividir/Fusionar/Exportar)
        transfer_lbl = t("dialogs.transfer.transfer_btn")
        if transfer_lbl == "dialogs.transfer.transfer_btn":
            transfer_lbl = "Transferir"
        def _on_transfer_tap(_e) -> None:
            from ui.components.widgets import haptic

            haptic(self._page_ref, "medium")
            if hasattr(ui, "_on_transfer"):
                if self._page_ref is not None and hasattr(self._page_ref, "run_task"):
                    self._page_ref.run_task(ui._on_transfer, None)
                else:
                    import asyncio
                    try:
                        asyncio.get_running_loop().create_task(ui._on_transfer(None))
                    except RuntimeError:
                        pass

        self._btn_transfer = _primary_btn(
            transfer_lbl,
            PIcons.ARROWS_LEFT_RIGHT,
            _on_transfer_tap,
            height=MOBILE_TOUCH_TARGET,
        )
        self._btn_transfer.expand = True
        bar_btn_h = int(getattr(self._btn_transfer, "height", None) or MOBILE_TOUCH_TARGET)
        self._btn_more = app_icon_button(
            PIcons.DOTS_THREE_VERTICAL,
            icon_color=TEXT_PRIMARY,
            size=20,
            tooltip=t("manage.mobile.more_actions"),
            on_click=lambda _e: self.open_actions_sheet(),
            width=max(24, bar_btn_h - 2),
            height=max(24, bar_btn_h - 2),
        )
        self._btn_more_wrap = ft.Container(
            width=bar_btn_h,
            height=bar_btn_h,
            alignment=ft.Alignment.CENTER,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            content=self._btn_more,
        )
        self._action_bar = ft.Container(
            height=MOBILE_ACTION_BAR_H + SPACE_2,
            bgcolor=BG_PANEL,
            border=ft.Border.only(top=ft.BorderSide(1, BORDER_MUTED)),
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_1),
            content=ft.Row(
                controls=[
                    self._btn_transfer,
                    self._btn_more_wrap,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )

        self._action_dock = ft.Container(content=self._action_bar)
        self._style_action_bar()
        super().__init__(
            controls=[
                self._summary_bar,
                ft.Container(content=ui._content, expand=True),
                self._action_dock,
            ],
            spacing=SPACE_0,
            expand=True,
        )
        # La barra de Transferir es un pie fijo: el hueco del dock va debajo de
        # ella, y las listas de Gestión no lo repiten en compacto.
        self._exact_dock = True
        reserve_overlay(self, self._page_ref)
        self.sync_from_state()

    def _style_action_bar(self) -> None:
        """La barra sigue la disposición y el cristal del dock sobre el que va."""
        bar = self._action_bar
        apply_surface_style(bar, kind="mobile_dock", is_mobile=True)
        if bar.border is None:
            bar.border = ft.Border.only(top=ft.BorderSide(1, BORDER_MUTED))
        self._action_dock.padding = outer_margin(bar)

    def refresh_surface_style(self, *, update: bool = True) -> None:
        self._style_action_bar()
        if update:
            safe_update(self._action_dock)

    def open_source_dest_sheet(self) -> None:
        """Abre el BottomSheet compacto «Fuente y destino» (sin redundancias con Gestión)."""
        import asyncio
        from core.config import EXPORT_DEST_LABEL
        from core.state import AppState
        from ui.components.widgets import (
            app_text_field,
            haptic,
            organize_dropdown,
            sheet_drag_handle,
            wrap_swipe_down_dismiss,
        )

        haptic(self._page_ref, "light")
        ui = self._ui
        s = ui.state
        page = self._page_ref

        def _spawn(coro) -> None:
            if page is not None and hasattr(page, "run_task") and asyncio.iscoroutinefunction(coro):
                page.run_task(coro)
                return
            try:
                asyncio.get_running_loop().create_task(coro() if callable(coro) else coro)
            except RuntimeError:
                pass

        def _src_label(key: str) -> str:
            if key == "Archivo Local":
                return t("manage.source.local_file")
            if key == "Pegar Texto":
                return t("manage.source.paste_text")
            return key

        def _dst_label(key: str) -> str:
            return t("manage.dest.local_export") if key == EXPORT_DEST_LABEL else key

        def _field_label(text: str) -> ft.Text:
            return app_text(text, size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE_BOLD)

        from ui.shell.sidebar import platform_icon

        cur_src = [getattr(s, "source", "") or AppState.SOURCE_OPTIONS[0]]
        cur_dst = [getattr(s, "destination", "") or AppState.PLATFORMS[0]]

        src_opts = [(p, _src_label(p), platform_icon(p)) for p in AppState.SOURCE_OPTIONS]
        dst_opts = [(p, _dst_label(p), platform_icon(p)) for p in (*AppState.PLATFORMS, EXPORT_DEST_LABEL)]

        quick_load_box = ft.Column(controls=[], spacing=SPACE_2, tight=True)
        url_field = app_text_field(
            value=str(getattr(getattr(ui, "_id_field", None), "value", "") or ""),
            hint_text="pl.xxxx  /  PLxxxx  /  URL",
            prefix_icon=PIcons.LINK,
            height=40,
            dense=True,
            clearable=True,
            expand=True,
        )

        def _trigger_url_load(_e=None) -> None:
            raw = str(url_field.value or "").strip()
            if not raw:
                return
            id_field = getattr(ui, "_id_field", None)
            if id_field is not None:
                id_field.value = raw
            self.close_source_dest_sheet()
            if hasattr(ui, "_on_load"):
                res = ui._on_load(None)
                if asyncio.iscoroutine(res):
                    _spawn(res)

        url_field.on_submit = _trigger_url_load

        sync_seq = [0]

        def _rebuild_quick_load(src_val: str, *, syncing: bool = False) -> None:
            quick_load_box.controls.clear()
            if src_val == "Archivo Local":
                btn = _primary_btn(
                    t("manage.source.local_file"),
                    PIcons.FOLDER_OPEN,
                    lambda _e: (
                        self.close_source_dest_sheet(),
                        _spawn(ui._do_local_pick) if hasattr(ui, "_do_local_pick") else None,
                    ),
                    height=MOBILE_TOUCH_TARGET,
                    expand=True,
                )
                quick_load_box.controls.append(ft.Row([btn]))
            elif src_val == "Pegar Texto":
                btn = _primary_btn(
                    t("manage.source.paste_text"),
                    PIcons.LIST_BULLETS,
                    lambda _e: (
                        self.close_source_dest_sheet(),
                        ui._open_paste_dialog() if hasattr(ui, "_open_paste_dialog") else None,
                    ),
                    height=MOBILE_TOUCH_TARGET,
                    expand=True,
                )
                quick_load_box.controls.append(ft.Row([btn]))
            else:
                quick_load_box.controls.append(kicker(t("manage.sidebar.playlist_kicker")))
                lib = getattr(ui, "library_state", None)
                synced = []
                if lib is not None and hasattr(lib, "get_playlists"):
                    try:
                        synced = list(lib.get_playlists(src_val) or [])
                    except Exception:
                        synced = []
                if synced:
                    def _on_pick_pl(e) -> None:
                        pid = str(getattr(e.control, "value", "") or "").strip()
                        if not pid:
                            return
                        id_field = getattr(ui, "_id_field", None)
                        if id_field is not None:
                            id_field.value = pid
                        self.close_source_dest_sheet()
                        if hasattr(ui, "_on_load"):
                            res = ui._on_load(None)
                            if asyncio.iscoroutine(res):
                                _spawn(res)

                    pl_dd = organize_dropdown(
                        [(str(p.id), f"{p.name or p.id} ({p.track_count})") for p in synced],
                        "",
                        "",
                        width=None,
                        expand=True,
                        on_select=_on_pick_pl,
                    )
                    quick_load_box.controls.append(_field_label(t("manage.sidebar.library_playlist_label")))
                    quick_load_box.controls.append(ft.Row([pl_dd]))
                elif syncing:
                    quick_load_box.controls.append(
                        ft.Row(
                            controls=[
                                ft.ProgressRing(width=14, height=14, stroke_width=2, color=ACCENT),
                                app_text(
                                    t("manage.sidebar.syncing_playlists", platform=src_val),
                                    size=FS_META,
                                    color=TEXT_MUTED,
                                    font_family=FONT_TEXT,
                                    expand=True,
                                ),
                            ],
                            spacing=SPACE_2,
                            vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        )
                    )
                else:
                    quick_load_box.controls.append(
                        app_text(
                            t("manage.sidebar.no_synced_playlists_platform"),
                            size=FS_META,
                            color=TEXT_MUTED,
                            font_family=FONT_TEXT,
                        )
                    )
                load_btn = _primary_btn(
                    t("manage.sidebar.load_btn"),
                    PIcons.DOWNLOAD_SIMPLE,
                    _trigger_url_load,
                    height=MOBILE_TOUCH_TARGET,
                    expand=True,
                )
                quick_load_box.controls.append(_field_label(t("manage.sidebar.playlist_id_label")))
                quick_load_box.controls.append(ft.Row([url_field]))
                quick_load_box.controls.append(ft.Row([load_btn]))
            safe_update(quick_load_box)

        def _trigger_platform_sync(val: str) -> None:
            if val not in AppState.PLATFORMS:
                return
            lib = getattr(ui, "library_state", None)
            if lib is None:
                return
            try:
                if lib.get_playlists(val):
                    return
            except Exception:
                return
            sync_seq[0] += 1
            req_seq = sync_seq[0]
            _rebuild_quick_load(val, syncing=True)

            async def _do_sync() -> None:
                from ui.dialogs.transfer_helpers import ensure_lib_synced

                try:
                    await ensure_lib_synced(lib, val)
                except Exception:
                    pass
                if hasattr(ui, "_refresh_playlist_picker"):
                    try:
                        ui._refresh_playlist_picker(val)
                    except Exception:
                        pass
                if sync_seq[0] == req_seq and cur_src[0] == val:
                    _rebuild_quick_load(val, syncing=False)

            _spawn(_do_sync)

        def _build_route_picker(
            options: list[tuple[str, str, str]],
            current_key: str,
            inner_kicker: str,
            on_pick,
            *,
            surface_bg: str = BG_INSET,
        ) -> ft.PopupMenuButton:
            by_key = {k: (lbl, ico) for k, lbl, ico in options}
            cur_lbl, cur_ico = by_key.get(current_key, (current_key, platform_icon(current_key)))
            face = ft.Container(
                bgcolor=surface_bg,
                border=ft.Border.all(1, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
                content=ft.Row(
                    controls=[
                        app_icon(cur_ico, size=18, color=ACCENT),
                        ft.Column(
                            controls=[
                                kicker(inner_kicker),
                                app_text(
                                    cur_lbl,
                                    size=FS_SM,
                                    color=TEXT_PRIMARY,
                                    font_family=FONT_HEADLINE,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                            ],
                            spacing=SPACE_0,
                            tight=True,
                            expand=True,
                        ),
                        app_icon(PIcons.CARET_DOWN, size=14, color=TEXT_MUTED),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )
            return ft.PopupMenuButton(
                content=face,
                bgcolor=BG_PANEL,
                expand=True,
                items=[
                    ft.PopupMenuItem(
                        content=ft.Row(
                            controls=[
                                app_icon(ico, size=16, color=ACCENT if k == current_key else TEXT_MUTED),
                                app_text(lbl, size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_TEXT),
                            ],
                            spacing=SPACE_2,
                        ),
                        on_click=lambda _e, key=k: on_pick(key),
                    )
                    for k, lbl, ico in options
                ],
            )

        src_holder = ft.Row(controls=[], spacing=0)
        dst_holder = ft.Row(controls=[], spacing=0)

        def _on_src_change(val: str) -> None:
            cur_src[0] = val
            if hasattr(s, "set_source"):
                s.set_source(val)
            else:
                s.source = val
            set_disp = getattr(ui, "_set_source_display", None)
            if callable(set_disp):
                try:
                    set_disp(val)
                except Exception:
                    pass
            src_holder.controls = [
                _build_route_picker(
                    src_opts,
                    cur_src[0],
                    t("manage.sidebar.source_selector_kicker"),
                    _on_src_change,
                    surface_bg=BG_INSET,
                )
            ]
            safe_update(src_holder)
            _rebuild_quick_load(val)
            if val in AppState.PLATFORMS:
                refresh_auth = getattr(ui, "_refresh_auth_live", None)
                if callable(refresh_auth) and asyncio.iscoroutinefunction(refresh_auth):
                    _spawn(lambda p=val: refresh_auth(p))
                _trigger_platform_sync(val)
            self.sync_from_state()

        def _on_dst_change(val: str) -> None:
            cur_dst[0] = val
            if hasattr(s, "set_destination"):
                s.set_destination(val)
            else:
                s.destination = val
            dst_dd_main = getattr(ui, "_dst_dd", None)
            if dst_dd_main is not None:
                dst_dd_main.value = val
            dst_holder.controls = [
                _build_route_picker(
                    dst_opts,
                    cur_dst[0],
                    t("manage.sidebar.dest_kicker"),
                    _on_dst_change,
                    surface_bg=BG_SURFACE,
                )
            ]
            safe_update(dst_holder)
            self.sync_from_state()

        src_holder.controls = [
            _build_route_picker(
                src_opts,
                cur_src[0],
                t("manage.sidebar.source_selector_kicker"),
                _on_src_change,
                surface_bg=BG_INSET,
            )
        ]
        dst_holder.controls = [
            _build_route_picker(
                dst_opts,
                cur_dst[0],
                t("manage.sidebar.dest_kicker"),
                _on_dst_change,
                surface_bg=BG_SURFACE,
            )
        ]
        _rebuild_quick_load(cur_src[0])

        sheet_header = wrap_swipe_down_dismiss(
            ft.Column(
                controls=[
                    sheet_drag_handle(on_dismiss=self.close_source_dest_sheet, subtle=True),
                    ft.Row(
                        controls=[
                            app_text(
                                t("manage.mobile.source_dest_title"),
                                size=FS_SM,
                                color=TEXT_PRIMARY,
                                font_family=FONT_HEADLINE_BOLD,
                                expand=True,
                            ),
                            app_icon_button(
                                PIcons.X,
                                icon_color=TEXT_MUTED,
                                size=18,
                                tooltip=t("dialogs.common.close"),
                                on_click=lambda _e: self.close_source_dest_sheet(),
                                width=MOBILE_TOUCH_TARGET,
                                height=MOBILE_TOUCH_TARGET,
                            ),
                        ],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_1,
                tight=True,
            ),
            on_dismiss=self.close_source_dest_sheet,
        )
        sheet_body = ft.Container(
            bgcolor=BG_PANEL,
            padding=ft.Padding.only(left=SPACE_3, right=SPACE_3, top=SPACE_1, bottom=SPACE_3),
            content=ft.Column(
                controls=[
                    sheet_header,
                    ft.Column(
                        controls=[
                            kicker(t("manage.sidebar.source_kicker")),
                            src_holder,
                        ],
                        spacing=SPACE_1,
                        tight=True,
                    ),
                    ft.Divider(height=1, color=BORDER_ROW),
                    quick_load_box,
                    ft.Divider(height=1, color=BORDER_ROW),
                    ft.Column(
                        controls=[
                            kicker(t("manage.sidebar.actions_kicker")),
                            dst_holder,
                        ],
                        spacing=SPACE_1,
                        tight=True,
                    ),
                ],
                spacing=SPACE_3,
                scroll=ft.ScrollMode.AUTO,
                tight=True,
            ),
        )

        sheet = ft.BottomSheet(
            content=ft.SafeArea(avoid_intrusions_top=False, content=sheet_body),
            bgcolor=BG_PANEL,
            dismissible=True,
            draggable=True,
            show_drag_handle=False,
            use_safe_area=True,
            scrollable=True,
            on_dismiss=lambda _e: self._on_sheet_dismissed(),
        )
        self._sheet = sheet
        setattr(self._ui, "_active_mobile_sheet", sheet)
        try:
            self._page_ref.show_dialog(sheet)
        except Exception:
            sheet.open = True
            if sheet not in self._page_ref.overlay:
                self._page_ref.overlay.append(sheet)
            safe_update(self._page_ref)

    def _on_sheet_dismissed(self) -> None:
        if getattr(self._ui, "_active_mobile_sheet", None) is self._sheet:
            setattr(self._ui, "_active_mobile_sheet", None)
        self._sheet = None
        self.sync_from_state()

    def close_source_dest_sheet(self) -> bool:
        """Cierra el BottomSheet si está abierto."""
        sheet = self._sheet
        if sheet is None:
            return False
        try:
            sheet.open = False
            safe_update(sheet)
        except Exception:
            pass
        self._on_sheet_dismissed()
        return True

    def open_actions_sheet(self) -> None:
        """Abre BottomSheet con acciones secundarias de Gestión (sin saturar la vista)."""
        from ui.components.widgets import haptic

        haptic(self._page_ref, "light")
        ui = self._ui
        page = self._page_ref
        if page is None:
            return
        sheet_ref: dict[str, ft.BottomSheet | None] = {"sheet": None}

        def _cleanup_sheet() -> None:
            sh = sheet_ref["sheet"]
            if sh is None:
                return
            if getattr(ui, "_active_mobile_sheet", None) is sh:
                setattr(ui, "_active_mobile_sheet", None)
            if hasattr(page, "overlay") and isinstance(page.overlay, list) and sh in page.overlay:
                try:
                    page.overlay.remove(sh)
                except ValueError:
                    pass
            sheet_ref["sheet"] = None

        def _close() -> None:
            sh = sheet_ref["sheet"]
            if sh is not None:
                sh.open = False
                safe_update(sh)
            _cleanup_sheet()

        def _run_export() -> None:
            if not hasattr(ui, "_open_export_dialog"):
                return
            if hasattr(page, "run_task"):
                page.run_task(ui._open_export_dialog)
            else:
                import asyncio
                try:
                    asyncio.get_running_loop().create_task(ui._open_export_dialog())
                except RuntimeError:
                    pass

        def _item(icon_glyph: str, label: str, fn) -> ft.Container:
            return ft.Container(
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2 + 2),
                ink=True,
                on_click=lambda _e: (_close(), fn()),
                content=ft.Row(
                    controls=[
                        app_icon(icon_glyph, size=18, color=TEXT_PRIMARY),
                        app_text(label, size=14, color=TEXT_PRIMARY, font_family=FONT_TEXT, expand=True),
                    ],
                    spacing=SPACE_3,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )

        rows: list[ft.Control] = [
            _item(PIcons.SORT_ASCENDING, t("manage.ctx_bar.organize"), lambda: ui._on_organize(None) if hasattr(ui, "_on_organize") else None),
            _item(PIcons.GIT_BRANCH, t("manage.ctx_bar.split"), lambda: ui._on_split(None) if hasattr(ui, "_on_split") else None),
            _item(PIcons.ARROWS_MERGE if hasattr(PIcons, "ARROWS_MERGE") else PIcons.PLUS, t("manage.header.merge"), lambda: ui._open_merge_dialog() if hasattr(ui, "_open_merge_dialog") else None),
            _item(PIcons.EXPORT if hasattr(PIcons, "EXPORT") else PIcons.DOWNLOAD_SIMPLE, t("manage.actions.export"), _run_export),
            _item(PIcons.DOWNLOAD_SIMPLE, t("manage.actions.download"), lambda: ui._on_batch_download() if hasattr(ui, "_on_batch_download") else None),
            _item(PIcons.TRASH, t("manage.header.clear_session_tooltip"), lambda: ui._on_clear_session(None) if hasattr(ui, "_on_clear_session") else None),
        ]
        if hasattr(ui, "_select_module"):
            from ui.shell.nav_rail import SYNC_MODULE_IDX
            rows.insert(0, _item(PIcons.ARROWS_CLOCKWISE, t("manage.empty.sync_playlists"), lambda: ui._select_module(SYNC_MODULE_IDX)))
        if hasattr(ui, "_on_toggle_catalog_search"):
            rows.insert(0, _item(PIcons.GLOBE, t("manage.header.catalog"), ui._on_toggle_catalog_search))
        from ui.components.widgets import sheet_drag_handle

        sheet = ft.BottomSheet(
            bgcolor=BG_PANEL,
            dismissible=True,
            draggable=True,
            show_drag_handle=False,
            use_safe_area=True,
            on_dismiss=lambda _e: _cleanup_sheet(),
            content=ft.SafeArea(
                avoid_intrusions_top=False,
                content=ft.Container(
                    bgcolor=BG_PANEL,
                    padding=ft.Padding.only(left=SPACE_2, right=SPACE_2, top=SPACE_1, bottom=SPACE_3),
                    content=ft.Column(controls=[sheet_drag_handle(on_dismiss=_close), *rows], spacing=SPACE_1, tight=True),
                ),
            ),
        )
        sheet_ref["sheet"] = sheet
        setattr(ui, "_active_mobile_sheet", sheet)
        if hasattr(page, "overlay") and isinstance(page.overlay, list):
            page.overlay.append(sheet)
        sheet.open = True
        safe_update(page)

    def sync_from_state(self) -> None:
        """Actualiza resumen superior y estado habilitado de la barra inferior."""
        from ui.shell.main_layout import compute_contextual_actions_state

        s = self._ui.state
        src = getattr(s, "source", "") or "—"
        dst = getattr(s, "destination", "") or "—"
        count = len(getattr(s, "tracks", []) or [])
        meta = getattr(s, "playlist_meta", None)
        pl_name = str(getattr(meta, "name", "") or "").strip() if meta is not None else ""
        self._summary_title.value = pl_name or f"{src} → {dst}"
        self._summary_count.value = str(count) if count > 0 else ""
        self._summary_sub.value = f"{src} → {dst}" if pl_name else (
            t("manage.mobile.tap_to_load_hint")
        )

        actions = compute_contextual_actions_state(s)
        self._btn_transfer.disabled = bool(actions["transfer"]["disabled"])
        is_ready = getattr(s, "load_state", LoadState.IDLE) == LoadState.READY and count > 0
        self._action_bar.visible = is_ready

        safe_update(self._summary_bar)
        safe_update(self._action_bar)
