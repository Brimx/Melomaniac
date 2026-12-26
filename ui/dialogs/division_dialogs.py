"""ui/dialogs/division_dialogs.py — Diálogos y acciones de Organizar, Dividir y edición de divisiones.

Controlador compuesto por ``PlaylistManagerUI`` (``ui/shell/main_ui.py``).
"""

from __future__ import annotations

import flet as ft

from core.i18n import t, tn
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_segmented_toggle,
    app_text_field,
    debounce,
    dialog_action,
    input_border,
    limit_label,
    organize_dropdown,
    paper_shadow,
    safe_update,
)
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_INPUT,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    DECOR_LINE,
    DIALOG_OPTION_LIMIT,
    FS_META,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)
from ui.theme.icons import PIcons, app_icon
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT


class DivisionController:
    """Controlador de diálogos y acciones de Organizar, Dividir y divisiones."""

    def __init__(self, ui) -> None:
        self._ui = ui

    @property
    def page(self):
        return self._ui.page

    @property
    def state(self):
        return self._ui.state

    def _close_dlg(self, dlg) -> None:
        self._ui._close_dlg(dlg)

    def _snack(self, msg: str, error: bool = False) -> None:
        self._ui._snack(msg, error=error)

    def _on_organize(self, _e: ft.ControlEvent) -> None:
        """Organizar separado — Mantener orden (agrupar) o A→Z/Z→A + agrupar; sin alcance."""
        try:
            from ui.dialogs.organize_panel import show_organize_dialog
            show_organize_dialog(self.page, self.state)
        except Exception as exc:
            # fallback legacy mínimo — incluye Mantener orden para agrupar
            try:
                _dd = organize_dropdown(
                    [
                        ("artist", t("dialogs.organize.sort_artist")),
                        ("album", t("dialogs.organize.sort_album")),
                        ("name", t("dialogs.organize.sort_title")),
                        ("duration_ms", t("dialogs.organize.sort_duration")),
                        ("release_date", t("dialogs.organize.sort_date_short")),
                    ],
                    getattr(self.state, "organize_sort_key", "artist"),
                    t("dialogs.organize.sort_by_label"),
                )
                _ord_raw = getattr(self.state, "organize_order", "az")
                if _ord_raw == "mantener":
                    _ord_raw = "original"
                _orden = {"value": _ord_raw if _ord_raw in ("az","za","original") else "az"}
                try:
                    _seg = app_segmented_toggle(
                        [
                            ("original", t("dialogs.division.keep_order")),
                            ("az", t("dialogs.organize.dir_az")),
                            ("za", t("dialogs.organize.dir_za")),
                        ],
                        _orden["value"],
                        on_change=lambda e: _orden.__setitem__(
                            "value",
                            list(e.control.selected)[0]
                            if hasattr(e.control, "selected") and e.control.selected
                            else e.control.value,
                        ),
                        height=34,
                        expand=True,
                    )
                except Exception:
                    _seg = ft.Dropdown(
                        value=_orden["value"],
                        width=240,
                        bgcolor=BG_INPUT,
                        border=input_border(),
                        options=[
                            ft.dropdown.Option("original", t("dialogs.division.keep_order")),
                            ft.dropdown.Option("az", t("dialogs.organize.dir_az")),
                            ft.dropdown.Option("za", t("dialogs.organize.dir_za")),
                        ],
                        on_select=lambda e: _orden.__setitem__("value", e.control.value),
                    )
                def _ap(_e):
                    # persist fallback también
                    try:
                        self.state.organize_sort_key = _dd.value
                        self.state.organize_order = _orden["value"]
                    except Exception:
                        pass
                    if _orden["value"] == "original":
                        # Mantener orden sirve para agrupar: si hay agrupación previa usa group, si no restaura
                        # fallback sin selector de agrupar → solo restaura
                        self.state.organize_sort(["original_position"], False, scope="all")
                    else:
                        rev = _orden["value"]=="za"
                        self.state.organize_sort([_dd.value], rev, scope="all")
                    self._close_dlg(dlg)
                def _cl(_e):
                    try:
                        self.state.clear_organize()
                    except Exception:
                        self.state.organize_sort(["original_position"], False, scope="all")
                    self._close_dlg(dlg)
                _has = bool(getattr(self.state, "show_dual", False) or getattr(self.state, "segments", {}) or (getattr(self.state, "source_tracks", None) and self.state.tracks != self.state.source_tracks))
                _acts: list[ft.Control] = []
                if _has:
                    _acts.append(dialog_action(t("dialogs.organize.clear_btn"), _cl, kind="danger"))
                _acts += [
                    _ghost_btn(t("dialogs.common.cancel"), None, lambda _: self._close_dlg(dlg), height=36),
                    _primary_btn(t("dialogs.common.apply"), None, _ap, height=36),
                ]
                dlg = app_dialog(
                    t("dialogs.organize.title"),
                    ft.Container(
                        content=ft.Column([_dd, _seg], tight=True, spacing=SPACE_3),
                        min_width=280,
                        max_width=420,
                    ),
                    _acts,
                    width=None,
                    bgcolor=BG_SURFACE,
                    radius=10,
                    actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN if len(_acts) == 3 else ft.MainAxisAlignment.END,
                )
                show_dialog(self.page, dlg)
            except Exception:
                self.state.log(t("dialogs.division.log_organize_fallback_failed", error=exc))

    def _on_reorganize(self, _e: ft.ControlEvent) -> None:
        """Reorganizar por niveles §8 — control específico Artistas/Álbumes drag & drop."""
        try:
            from ui.dialogs.organize_panel import show_reorganize_dialog
            show_reorganize_dialog(self.page, self.state)
        except Exception as exc:
            self.state.log(t("dialogs.division.log_reorganize_failed", error=exc))

    def _on_split(self, _e: ft.ControlEvent) -> None:
        """Dividir — genera Divisiones por Artista/Álbum/Género/Título §2,5."""
        try:
            from ui.dialogs.organize_panel import show_group_dialog
            show_group_dialog(self.page, self.state)
        except Exception as exc:
            try:
                _dd = organize_dropdown(
                    [
                        ("artist", t("dialogs.organize.sort_artist")),
                        ("album", t("dialogs.organize.sort_album")),
                        ("genre", t("dialogs.division.crit_genre")),
                        ("name", t("dialogs.organize.sort_title")),
                    ],
                    "artist",
                    t("dialogs.division.split_by_label"),
                )
                def _ap(_e): self.state.organize_split(_dd.value, scope="all"); self._close_dlg(dlg)
                def _cl(_e): self.state.clear_split(); self._close_dlg(dlg)
                acts=[]
                if bool(self.state.segments): acts.append(dialog_action(t("dialogs.organize.clear_split_btn"), _cl, kind="danger"))
                acts += [
                    _ghost_btn(t("dialogs.common.cancel"), None, lambda _: self._close_dlg(dlg), height=36),
                    _primary_btn(t("dialogs.organize.split_btn"), None, _ap, height=36),
                ]
                dlg = app_dialog(
                    t("dialogs.organize.split_title"),
                    ft.Container(
                        content=ft.Column([_dd], tight=True, spacing=SPACE_3),
                        min_width=280,
                        max_width=400,
                    ),
                    acts,
                    width=None,
                    bgcolor=BG_SURFACE,
                    radius=10,
                )
                show_dialog(self.page, dlg)
            except Exception:
                self.state.log(t("dialogs.division.log_split_fallback_failed", error=exc))

    def _partition_btn_label(self) -> str:
        s = self.state
        if not s.segments:
            return t("dialogs.division.all")
        total = len(s.segments)
        active = s.active_segment_keys
        if active is None or len(active) == total or len(active) == 0:
            return t("dialogs.division.all_count", total=total)
        if len(active) == 1:
            return s.segment_name(next(iter(active)))
        return tn(
            "dialogs.division.selected_count.one",
            "dialogs.division.selected_count.other",
            len(active),
        )

    def _refresh_division_popup(self) -> None:
        """Popup dinámico 2..5 divisiones — texto del botón = activa."""
        ui = self._ui
        try:
            s = self.state
            if not s.segments:
                ui._division_popup.visible = False
                ui._division_col.visible = False
                return
            active = s.active_segment_key or next(iter(s.segments.keys()))
            ui._division_btn_text.value = s.segment_name(active)
            items = []
            for k in s.segments.keys():
                cnt = len(s.segments.get(k, []))
                def _on_pick(e, _k=k):
                    try:
                        s.set_active_segment(_k)
                        ui._division_btn_text.value = s.segment_name(_k)
                        ui._division_popup.update()
                    except Exception:
                        pass
                items.append(ft.PopupMenuItem(content=ft.Text(f"{s.segment_name(k)} ({cnt})"), data=k, on_click=_on_pick, checked=(k == active)))
            ui._division_popup.items = items
            ui._division_popup.visible = True
            ui._division_col.visible = True
            try:
                ui._division_popup.update()
                ui._division_col.update()
            except Exception:
                pass
        except Exception:
            pass

    def _open_partition_picker(self) -> None:
        s = self.state
        if not s.segments:
            self._snack(t("dialogs.division.no_divisions_split_first"), error=True)
            return
        all_keys = list(s.segments.keys())  # orden 1ª aparición O(n) §12
        # estado local mutable — §7 División activa vs seleccionadas para transferir
        selected: set[str] = set(s.active_segment_keys) if s.active_segment_keys is not None else set(s.segments.keys())

        search_field = app_text_field(hint_text=t("dialogs.division.search_division_hint"), prefix_icon=PIcons.MAGNIFYING_GLASS, height=36, content_padding=ft.Padding.symmetric(horizontal=10, vertical=6))
        list_view = ft.ListView(spacing=SPACE_1, padding=ft.Padding.all(4), expand=True)

        def _rebuild(filter_q: str = ""):
            q = (filter_q or "").strip().lower()
            list_view.controls.clear()
            for k in all_keys:
                name = s.segment_name(k)
                if q and q not in name.lower():
                    continue
                cnt = len(s.segments.get(k, []))
                is_checked = k in selected
                # checkbox por partición — buscable
                chk = ft.Checkbox(
                    label=f"{name} ({cnt})",
                    value=is_checked,
                    fill_color={ft.ControlState.SELECTED: ACCENT},
                    check_color=TEXT_PRIMARY,
                    label_style=ft.TextStyle(color=TEXT_PRIMARY if is_checked else TEXT_MUTED, size=11, font_family=FONT_HEADLINE),
                    border_side=ft.BorderSide(1.2, ACCENT if is_checked else DECOR_LINE),
                    data=k,
                    on_change=lambda e, _k=k: _on_toggle(_k, bool(e.control.value)),
                )
                list_view.controls.append(chk)
            try:
                list_view.update()
            except Exception:
                pass

        def _on_toggle(key: str, checked: bool):
            if checked:
                selected.add(key)
            else:
                selected.discard(key)
            # no cierra, solo actualiza estado visual; si queda 0 → interpreta como Todos luego

        def _on_search(e):
            _rebuild(e.control.value or "")

        search_field.on_change = _on_search
        _rebuild("")

        dlg_ref: dict = {}

        def _apply(_e):
            # si todos seleccionados → None (Todos)
            if len(selected) == len(all_keys) or len(selected) == 0:
                s.set_active_segments(None)
            else:
                s.set_active_segments(set(selected))
            self._close_dlg(dlg_ref.get("dlg"))

        def _select_all(_e):
            selected.clear()
            selected.update(all_keys)
            _rebuild(search_field.value or "")

        def _clear(_e):
            selected.clear()
            _rebuild(search_field.value or "")

        dlg = app_dialog(
            t("dialogs.division.filter_title"),
            ft.Container(
                content=ft.Column([
                    search_field,
                    ft.Divider(height=1, color=BORDER_MUTED, thickness=1),
                    ft.Container(content=list_view, min_height=180, max_height=260),
                ], tight=True, spacing=SPACE_2),
                min_width=300,
                max_width=420,
            ),
            [
                _ghost_btn(t("dialogs.division.select_all_btn"), None, _select_all, height=36),
                _ghost_btn(t("dialogs.organize.clear_btn"), None, _clear, height=36),
                _ghost_btn(t("dialogs.common.cancel"), None, lambda _: self._close_dlg(dlg_ref.get("dlg")), height=36),
                _primary_btn(t("dialogs.common.apply"), None, _apply, height=36),
            ],
            width=None, bgcolor=BG_SURFACE, radius=RADIUS_SM,
        )
        dlg_ref["dlg"] = dlg
        show_dialog(self.page, dlg)

    def _open_edit_division_dialog(self) -> None:
        """Editar división §4 — nombre editable, criterio artista/álbum/canción (canción default), quitar/agregar expand full."""
        s = self.state
        if not s.segments:
            self._snack(t("dialogs.division.no_divisions_edit"), error=True)
            return
        active = s.active_segment_key or next(iter(s.segments.keys()))
        src_tracks = getattr(s, "source_tracks", s.tracks) or s.tracks
        div_tracks = s.segments.get(active, [])
        # nombre editable de la división (playlist derivada)
        name = s.segment_name(active)
        name_field = app_text_field(value=name, label=t("dialogs.division.division_name_label"), hint_text=name, height=36, content_padding=ft.Padding.symmetric(horizontal=8, vertical=4))

        def _on_name(e):
            nonlocal active
            active = s.rename_segment(active, (e.control.value or "").strip())
        name_field.on_change = _on_name
        name_field.on_submit = _on_name
        # Solo se restauran los miembros de la división; no hace falta copiar
        # los Track completos (deepcopy de 1.000 pistas era costoso).
        _snapshot = list(s.segments.get(active, []))
        # criterio añadir / eliminar: artista/álbum/canción (canción default)
        add_criterion = {"value": "song"}
        remove_criterion = {"value": "song"}
        def _icon_for(v: str):
            return PIcons.USER if v == "artist" else PIcons.DISC if v == "album" else PIcons.MUSIC_NOTE
        # listas buscables
        left_sel: set[str] = set()
        right_sel: set[str] = set()
        left_search = app_text_field(hint_text=t("dialogs.division.search_original_hint"), prefix_icon=PIcons.MAGNIFYING_GLASS, expand=True, height=32, content_padding=ft.Padding.symmetric(horizontal=8, vertical=4))
        right_search = app_text_field(hint_text=t("dialogs.division.search_in_division_hint"), prefix_icon=PIcons.MAGNIFYING_GLASS, expand=True, height=32, content_padding=ft.Padding.symmetric(horizontal=8, vertical=4))
        left_lv = ft.ListView(spacing=SPACE_1, padding=ft.Padding.all(6), expand=True)
        right_lv = ft.ListView(spacing=SPACE_1, padding=ft.Padding.all(6), expand=True)
        left_limit = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
        right_limit = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)

        def _rebuild_left(q: str = ""):
            ql = (q or "").strip().lower()
            left_lv.controls.clear()
            crit = add_criterion["value"]
            if crit == "artist":
                artists = sorted(
                    (a for a in set(t.artist for t in src_tracks if t.artist)
                     if not ql or ql in a.lower()),
                    key=lambda x: x.lower(),
                )
                shown = artists[:DIALOG_OPTION_LIMIT]
                left_limit.value = limit_label(len(shown), len(artists))
                for a in shown:
                    # cuenta canciones de ese artista en ORIGINAL
                    cnt = sum(1 for t in src_tracks if t.artist == a)
                    label = f"{a} ({cnt})"
                    chk = ft.Checkbox(label=label, value=a in left_sel, fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=FS_META, color=TEXT_PRIMARY if a in left_sel else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if a in left_sel else DECOR_LINE), data=a, on_change=lambda e, _a=a: (left_sel.add(_a) if e.control.value else left_sel.discard(_a)))
                    left_lv.controls.append(chk)
            elif crit == "album":
                albums = sorted(
                    (a for a in set(t.album for t in src_tracks if t.album)
                     if not ql or ql in a.lower()),
                    key=lambda x: x.lower(),
                )
                shown = albums[:DIALOG_OPTION_LIMIT]
                left_limit.value = limit_label(len(shown), len(albums))
                for a in shown:
                    cnt = sum(1 for t in src_tracks if t.album == a)
                    label = f"{a} ({cnt})"
                    chk = ft.Checkbox(label=label, value=a in left_sel, fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=FS_META, color=TEXT_PRIMARY if a in left_sel else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if a in left_sel else DECOR_LINE), data=a, on_change=lambda e, _a=a: (left_sel.add(_a) if e.control.value else left_sel.discard(_a)))
                    left_lv.controls.append(chk)
            else:
                matches = []
                for track in src_tracks:
                    label = f"{track.name[:24]} — {track.artist[:16]}"
                    if not ql or ql in label.lower():
                        matches.append((track, label))
                shown = matches[:DIALOG_OPTION_LIMIT]
                left_limit.value = limit_label(len(shown), len(matches))
                for track, label in shown:
                    chk = ft.Checkbox(label=label, value=track.id in left_sel, fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=FS_META, color=TEXT_PRIMARY if track.id in left_sel else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if track.id in left_sel else DECOR_LINE), data=track.id, on_change=lambda e, _tid=track.id: (left_sel.add(_tid) if e.control.value else left_sel.discard(_tid)))
                    left_lv.controls.append(chk)
            try: left_lv.update(); left_limit.update()
            except: pass

        def _rebuild_right(q: str = ""):
            ql = (q or "").strip().lower()
            right_lv.controls.clear()
            crit = remove_criterion["value"]
            if crit == "artist":
                artists = sorted(
                    (a for a in set(t.artist for t in div_tracks if t.artist)
                     if not ql or ql in a.lower()),
                    key=lambda x: x.lower(),
                )
                shown = artists[:DIALOG_OPTION_LIMIT]
                right_limit.value = limit_label(len(shown), len(artists))
                for a in shown:
                    cnt = sum(1 for t in div_tracks if t.artist == a)
                    chk = ft.Checkbox(label=f"{a} ({cnt})", value=a in right_sel, fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=FS_META, color=TEXT_PRIMARY if a in right_sel else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if a in right_sel else DECOR_LINE), data=a, on_change=lambda e, _a=a: (right_sel.add(_a) if e.control.value else right_sel.discard(_a)))
                    right_lv.controls.append(chk)
            elif crit == "album":
                albums = sorted(
                    (a for a in set(t.album for t in div_tracks if t.album)
                     if not ql or ql in a.lower()),
                    key=lambda x: x.lower(),
                )
                shown = albums[:DIALOG_OPTION_LIMIT]
                right_limit.value = limit_label(len(shown), len(albums))
                for a in shown:
                    cnt = sum(1 for t in div_tracks if t.album == a)
                    chk = ft.Checkbox(label=f"{a} ({cnt})", value=a in right_sel, fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=FS_META, color=TEXT_PRIMARY if a in right_sel else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if a in right_sel else DECOR_LINE), data=a, on_change=lambda e, _a=a: (right_sel.add(_a) if e.control.value else right_sel.discard(_a)))
                    right_lv.controls.append(chk)
            else:
                matches = []
                for track in div_tracks:
                    label = f"{track.name[:24]} — {track.artist[:16]}"
                    if not ql or ql in label.lower():
                        matches.append((track, label))
                shown = matches[:DIALOG_OPTION_LIMIT]
                right_limit.value = limit_label(len(shown), len(matches))
                for track, label in shown:
                    chk = ft.Checkbox(label=label, value=track.id in right_sel, fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=FS_META, color=TEXT_PRIMARY if track.id in right_sel else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if track.id in right_sel else DECOR_LINE), data=track.id, on_change=lambda e, _tid=track.id: (right_sel.add(_tid) if e.control.value else right_sel.discard(_tid)))
                    right_lv.controls.append(chk)
            try: right_lv.update(); right_limit.update()
            except: pass

        # IconButton + ContextMenu a la IZQUIERDA de cada buscador, icono cambia según criterio.
        add_icon_ctrl = app_icon(PIcons.MUSIC_NOTE, size=16, color=ACCENT)
        add_popup = ft.PopupMenuButton(
            content=add_icon_ctrl, tooltip=t("dialogs.division.add_by_tooltip"),
            items=[
                ft.PopupMenuItem(content=ft.Row([app_icon(PIcons.USER, size=15, color=TEXT_PRIMARY), ft.Text(t("dialogs.organize.sort_artist"), font_family=FONT_TEXT, size=12)], spacing=SPACE_2), on_click=lambda _: _set_add_crit("artist")),
                ft.PopupMenuItem(content=ft.Row([app_icon(PIcons.DISC, size=15, color=TEXT_PRIMARY), ft.Text(t("dialogs.organize.sort_album"), font_family=FONT_TEXT, size=12)], spacing=SPACE_2), on_click=lambda _: _set_add_crit("album")),
                ft.PopupMenuItem(content=ft.Row([app_icon(PIcons.MUSIC_NOTE, size=15, color=TEXT_PRIMARY), ft.Text(t("dialogs.division.crit_song"), font_family=FONT_TEXT, size=12)], spacing=SPACE_2), on_click=lambda _: _set_add_crit("song")),
            ],
        )
        remove_icon_ctrl = app_icon(PIcons.MUSIC_NOTE, size=16, color=WARNING)
        remove_popup = ft.PopupMenuButton(
            content=remove_icon_ctrl, tooltip=t("dialogs.division.remove_by_tooltip"),
            items=[
                ft.PopupMenuItem(content=ft.Row([app_icon(PIcons.USER, size=15, color=TEXT_PRIMARY), ft.Text(t("dialogs.organize.sort_artist"), font_family=FONT_TEXT, size=12)], spacing=SPACE_2), on_click=lambda _: _set_remove_crit("artist")),
                ft.PopupMenuItem(content=ft.Row([app_icon(PIcons.DISC, size=15, color=TEXT_PRIMARY), ft.Text(t("dialogs.organize.sort_album"), font_family=FONT_TEXT, size=12)], spacing=SPACE_2), on_click=lambda _: _set_remove_crit("album")),
                ft.PopupMenuItem(content=ft.Row([app_icon(PIcons.MUSIC_NOTE, size=15, color=TEXT_PRIMARY), ft.Text(t("dialogs.division.crit_song"), font_family=FONT_TEXT, size=12)], spacing=SPACE_2), on_click=lambda _: _set_remove_crit("song")),
            ],
        )
        def _set_add_crit(v: str):
            if v != add_criterion["value"]:
                left_sel.clear()
            add_criterion["value"] = v
            add_icon_ctrl.value = _icon_for(v)
            try: add_popup.update()
            except: pass
            _rebuild_left(left_search.value or "")
        def _set_remove_crit(v: str):
            if v != remove_criterion["value"]:
                right_sel.clear()
            remove_criterion["value"] = v
            remove_icon_ctrl.value = _icon_for(v)
            try: remove_popup.update()
            except: pass
            _rebuild_right(right_search.value or "")

        left_search.on_change = lambda e: debounce(
            "edit_division_left",
            lambda: _rebuild_left(left_search.value or ""),
        )
        right_search.on_change = lambda e: debounce(
            "edit_division_right",
            lambda: _rebuild_right(right_search.value or ""),
        )
        _rebuild_left("")
        _rebuild_right("")

        def _add_to_division(_e):
            crit = add_criterion["value"]
            if crit == "artist":
                target_ids = [t.id for t in src_tracks if t.artist in left_sel]
            elif crit == "album":
                target_ids = [t.id for t in src_tracks if t.album in left_sel]
            else:
                target_ids = list(left_sel)
            s.add_tracks_to_division(target_ids, active, notify=False)
            left_sel.clear()
            nonlocal div_tracks
            div_tracks = s.segments.get(active, [])
            _rebuild_left(left_search.value or "")
            _rebuild_right(right_search.value or "")
            safe_update(dlg_ref.get("dlg"))

        def _remove_from_division(_e):
            nonlocal div_tracks
            crit = remove_criterion["value"]
            if crit == "artist":
                target_ids = [t.id for t in list(div_tracks) if t.artist in right_sel]
            elif crit == "album":
                target_ids = [t.id for t in list(div_tracks) if t.album in right_sel]
            else:
                target_ids = list(right_sel)
            s.remove_tracks_from_division(target_ids, active, notify=False)
            right_sel.clear()
            div_tracks = s.segments.get(active, [])
            _rebuild_right(right_search.value or "")
            safe_update(dlg_ref.get("dlg"))

        def _apply_edit(_e):
            s.apply_search(s.search_query)
            self._close_dlg(dlg_ref.get("dlg"))

        def _close_edit(_e):
            # Cerrar conserva los cambios, igual que el flujo anterior.
            s.apply_search(s.search_query)
            self._close_dlg(dlg_ref.get("dlg"))

        def _revert_edit(_e):
            s.segments[active] = list(_snapshot)
            s.apply_search(s.search_query)
            try:
                nonlocal div_tracks
                div_tracks = s.segments.get(active, [])
                _rebuild_left(left_search.value or "")
                _rebuild_right(right_search.value or "")
                safe_update(dlg_ref.get("dlg"))
            except: pass

        dlg_ref: dict = {}
        dlg = app_dialog(
            t("dialogs.division.edit_title", name=name),
            ft.Container(
                content=ft.Column([
                    name_field,
                    ft.Row([
                        ft.Column([ft.Row([add_popup, left_search], spacing=SPACE_1, vertical_alignment=ft.CrossAxisAlignment.CENTER), left_limit, ft.Container(content=left_lv, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SHARP, shadow=paper_shadow(), min_height=200, max_height=320, min_width=240), _primary_btn(t("dialogs.division.add_btn"), PIcons.ARROW_RIGHT, _add_to_division, height=36)], spacing=SPACE_2, expand=True),
                        ft.Column([ft.Row([remove_popup, right_search], spacing=SPACE_1, vertical_alignment=ft.CrossAxisAlignment.CENTER), right_limit, ft.Container(content=right_lv, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SHARP, shadow=paper_shadow(), min_height=200, max_height=320, min_width=240), dialog_action(t("dialogs.division.remove_btn"), _remove_from_division, kind="danger", icon=PIcons.ARROW_LEFT)], spacing=SPACE_2, expand=True),
                    ], spacing=SPACE_3, vertical_alignment=ft.CrossAxisAlignment.START),
                ], tight=True, spacing=SPACE_2),
                min_width=520,
                max_width=820,
            ),
            [
                _ghost_btn(t("dialogs.common.close"), None, _close_edit, height=36),
                _ghost_btn(t("dialogs.division.revert_btn"), None, _revert_edit, height=36),
                _primary_btn(t("dialogs.common.apply"), None, _apply_edit, height=36),
            ],
            width=None, bgcolor=BG_SURFACE, radius=RADIUS_SM,
        )
        dlg_ref["dlg"] = dlg
        show_dialog(self.page, dlg)
