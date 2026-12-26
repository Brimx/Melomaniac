"""
Diálogos de Gestión para organizar y dividir playlists.

Organizar ordena y agrupa pistas; Dividir permite distribuirlas en bloques
manuales. Ambos aplican sus cambios al espacio de trabajo de Gestión.
"""

from __future__ import annotations

from uuid import uuid4

import flet as ft

from core.i18n import t, tn
from ui.theme.tokens import (
    BG_INSET,
    BG_SURFACE,
    BG_INPUT,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    ACCENT,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    DECOR_LINE,
    FS_META,
    TEXT_PRIMARY,
    TEXT_MUTED,
    DIALOG_OPTION_LIMIT,
)
from ui.theme.fonts import FONT_TEXT
from ui.theme.icons import PIcons, app_icon
from ui.components.widgets import (
    show_dialog,
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_segmented_toggle,
    close_dialog,
    debounce,
    dialog_action,
    input_border,
    kicker,
    limit_label,
    organize_dropdown,
    safe_update,
    segmented_row,
    track_input_focus,
)


def _close_dlg(page: ft.Page, dlg: ft.AlertDialog | None) -> None:
    close_dialog(page, dlg)


def _seg_row(control: ft.Control) -> ft.Row:
    """Envuelve un segmentado ``expand=True``: dentro de una Column, ``expand``
    estira en vertical y deja un bloque vacío del alto del diálogo."""
    return ft.Row([control])


_SORT_OPTION_DEFS = (
    ("artist", "dialogs.organize.sort_artist"),
    ("album", "dialogs.organize.sort_album"),
    ("name", "dialogs.organize.sort_title"),
    ("duration_ms", "dialogs.organize.sort_duration"),
    ("release_date", "dialogs.organize.sort_release_date"),
)
_SECOND_OPTION_DEFS = (
    ("none", "dialogs.organize.second_none"),
    ("artist", "dialogs.organize.sort_artist"),
    ("album", "dialogs.organize.sort_album"),
    ("name", "dialogs.organize.sort_title"),
    ("release_date", "dialogs.organize.sort_date_short"),
)
_GROUP_OPTION_DEFS = (
    ("artist", "dialogs.organize.sort_artist"),
    ("album", "dialogs.organize.sort_album"),
    ("release_date", "dialogs.organize.sort_date_short"),
)
_SORT_KEYS = {k for k, _ in _SORT_OPTION_DEFS}
_SECOND_KEYS = {k for k, _ in _SECOND_OPTION_DEFS}
_GROUP_KEYS = {k for k, _ in _GROUP_OPTION_DEFS}


def _resolve_options(defs: tuple[tuple[str, str], ...]) -> list[tuple[str, str]]:
    return [(k, t(i18n_key)) for k, i18n_key in defs]


def show_organize_dialog(page: ft.Page, state) -> None:
    """Organizar — Dos modos claros: Ordenar lista vs Solo agrupar dispersos, con resumen en vivo."""
    sort_options = _resolve_options(_SORT_OPTION_DEFS)
    second_options = _resolve_options(_SECOND_OPTION_DEFS)
    group_options = _resolve_options(_GROUP_OPTION_DEFS)
    sort_labels = dict(sort_options)
    second_labels = dict(second_options)
    group_labels = dict(group_options)

    _init_sort = getattr(state, "organize_sort_key", "artist")
    if _init_sort not in _SORT_KEYS:
        _init_sort = "artist"
    _init_orden = getattr(state, "organize_order", "az")
    if _init_orden == "mantener":
        _init_orden = "original"
    _init_group = getattr(state, "organize_group_by", "artist")
    if _init_group not in _GROUP_KEYS:
        _init_group = "artist"
    _init_mode = "group" if _init_orden == "original" else "sort"
    _init_dir = "za" if _init_orden == "za" else "az"
    _init_second = getattr(state, "organize_second_key", "none")
    if _init_second not in _SECOND_KEYS:
        _init_second = "none"

    mode = {"value": _init_mode}          # sort | group
    sort_key = {"value": _init_sort}
    direction = {"value": _init_dir}      # az | za
    second_key = {"value": _init_second}
    group_by = {"value": _init_group}

    summary_txt = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)

    def _build_summary() -> str:
        if mode["value"] == "group":
            lbl = group_labels.get(group_by["value"], group_by["value"])
            return t("dialogs.organize.summary_group", field=lbl)
        lbl = sort_labels.get(sort_key["value"], sort_key["value"])
        dir_lbl = t("dialogs.organize.dir_za") if direction["value"] == "za" else t("dialogs.organize.dir_az")
        sec = second_key["value"]
        if sec != "none" and sec != sort_key["value"]:
            sec_lbl = second_labels.get(sec, sec)
            return t("dialogs.organize.summary_sort_then", field=lbl, dir=dir_lbl, second=sec_lbl)
        return t("dialogs.organize.summary_sort", field=lbl, dir=dir_lbl)

    def _refresh_summary() -> None:
        summary_txt.value = _build_summary()
        safe_update(summary_txt)

    dd_sort = organize_dropdown(sort_options, sort_key["value"], t("dialogs.organize.sort_by_label"))
    dd_second = organize_dropdown(second_options, second_key["value"], t("dialogs.organize.then_by_label"))

    def _on_sort_change(e):
        sort_key["value"] = e.control.value
        _refresh_summary()

    def _on_second_change(e):
        second_key["value"] = e.control.value
        _refresh_summary()

    dd_sort.on_select = _on_sort_change  # type: ignore
    dd_second.on_select = _on_second_change  # type: ignore

    seg_dir = app_segmented_toggle(
        [("az", t("dialogs.organize.dir_az")), ("za", t("dialogs.organize.dir_za"))],
        direction["value"],
        on_change=lambda e: (direction.__setitem__("value", e.control.value), _refresh_summary()),
        height=34,
        expand=True,
    )

    seg_group = app_segmented_toggle(
        group_options,
        group_by["value"],
        on_change=lambda e: (group_by.__setitem__("value", e.control.value), _refresh_summary()),
        height=34,
        expand=True,
    )

    sort_panel = ft.Column(
        [dd_sort, segmented_row(seg_dir), dd_second],
        tight=True,
        spacing=SPACE_2,
        visible=(mode["value"] == "sort"),
    )
    group_panel = ft.Column(
        [
            ft.Text(
                t("dialogs.organize.group_prompt"),
                size=FS_META,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            segmented_row(seg_group),
        ],
        tight=True,
        spacing=SPACE_2,
        visible=(mode["value"] == "group"),
    )

    def _on_mode_change(e) -> None:
        mode["value"] = e.control.value
        sort_panel.visible = mode["value"] == "sort"
        group_panel.visible = mode["value"] == "group"
        _refresh_summary()
        safe_update(sort_panel)
        safe_update(group_panel)

    seg_mode = app_segmented_toggle(
        [
            ("sort", t("dialogs.organize.mode_sort")),
            ("group", t("dialogs.organize.mode_group")),
        ],
        mode["value"],
        on_change=_on_mode_change,
        height=36,
        expand=True,
    )

    summary_txt.value = _build_summary()
    summary_box = ft.Container(
        content=summary_txt,
        padding=ft.Padding.only(top=SPACE_1),
    )

    content = ft.Column(
        [segmented_row(seg_mode), sort_panel, group_panel, summary_box],
        tight=True,
        spacing=SPACE_3,
    )

    dlg_ref: dict = {}

    def _persist():
        """Guarda selección para próxima apertura."""
        try:
            state.organize_sort_key = sort_key["value"]
            state.organize_order = "original" if mode["value"] == "group" else direction["value"]
            state.organize_group_by = group_by["value"] if mode["value"] == "group" else "none"
            state.organize_second_key = second_key["value"]
            state.organize_third_key = "none"
            state.organize_advanced = second_key["value"] != "none"
        except Exception:
            pass

    def _apply(_e):
        _persist()
        if mode["value"] == "group":
            g = group_by["value"]
            try:
                for idx, tr in enumerate(getattr(state, "source_tracks", state.tracks)):
                    setattr(tr, "_orig_pos", idx)
            except Exception:
                pass
            from engine.organizer import group_tracks_stable

            state.tracks = group_tracks_stable(state.tracks, g)
            if state.segments:
                for k in list(state.segments.keys()):
                    state.segments[k] = group_tracks_stable(state.segments[k], g)
            state.show_dual = True
            state.dual_mode = "doble"
            state.apply_search(state.search_query)
            _close_dlg(page, dlg_ref.get("dlg"))
            return

        rev = direction["value"] == "za"
        if second_key["value"] != "none" and second_key["value"] != sort_key["value"]:
            keys = [sort_key["value"], second_key["value"]]
        else:
            auto_map = {
                "artist": ["artist", "album", "name"],
                "album": ["album", "artist", "name"],
                "name": ["name", "artist"],
                "release_date": ["release_date", "artist"],
                "duration_ms": ["duration_ms", "artist"],
            }
            keys = auto_map.get(sort_key["value"], [sort_key["value"]])
        state.organize_sort(keys, rev, scope="all")
        _close_dlg(page, dlg_ref.get("dlg"))

    def _clear(_e):
        # Limpiar todo Organizar (como Dividir): vuelve a SOURCE y quita dual/segmentos
        try:
            state.clear_organize()
        except Exception:
            # fallback minimal
            try:
                state.tracks = list(getattr(state, "source_tracks", state.tracks))
                state.replace_segments({})
                state.active_segment_keys = None
                state.active_segment_key = None
                state.show_dual = False
                state.dual_mode = "lista"
                state.apply_search(state.search_query)
            except Exception:
                pass
        _close_dlg(page, dlg_ref.get("dlg"))

    # determinar si hay transformación para mostrar Limpiar
    _has_transform = False
    try:
        src = getattr(state, "source_tracks", None)
        if src and len(src) == len(state.tracks) and state.tracks != src:
            _has_transform = True
        if getattr(state, "show_dual", False) or getattr(state, "segments", {}):
            _has_transform = True
    except Exception:
        pass

    actions: list[ft.Control] = []
    if _has_transform:
        actions.append(_ghost_btn(t("dialogs.organize.clear_btn"), PIcons.ARROW_COUNTER_CLOCKWISE, _clear, height=36))
    actions += [
        _ghost_btn(t("dialogs.common.cancel"), None, lambda _: _close_dlg(page, dlg_ref.get("dlg")), height=36),
        _primary_btn(t("dialogs.common.apply"), None, _apply, height=36),
    ]

    dlg = app_dialog(
        t("dialogs.organize.title"),
        ft.Container(content=content, width=400, padding=ft.Padding.all(SPACE_2)),
        actions,
        width=440,
        actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN if len(actions) == 3 else ft.MainAxisAlignment.END,
        bgcolor=BG_SURFACE, radius=RADIUS_SM,
    )
    dlg_ref["dlg"] = dlg
    show_dialog(page, dlg)


def show_group_dialog(page: ft.Page, state) -> None:
    """Dividir — exclusivamente cantidad 2-5, luego contenido por división vía ExpansionPanelList."""
    max_divs = {"value": getattr(state, "split_key_count", "2") if getattr(state, "split_key_count", None) in ("2","3","4","5") else "2"}

    dd_count = organize_dropdown(
        [(str(n), tn("dialogs.organize.divisions_option.one", "dialogs.organize.divisions_option.other", n)) for n in (2, 3, 4, 5)],
        max_divs["value"],
        t("dialogs.organize.divisions_count_label"),
    )
    count_hint = ft.Text(
        t("dialogs.organize.divisions_count_hint", count=max_divs["value"]),
        size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT,
    )
    def _on_count_change(e):
        max_divs["value"] = e.control.value
        try:
            count_hint.value = t("dialogs.organize.divisions_count_hint", count=max_divs["value"])
            count_hint.update()
        except: pass
        _rebuild_divisions()
    dd_count.on_select = _on_count_change  # type: ignore

    # fuente para opciones
    src = getattr(state, "source_tracks", state.tracks) if getattr(state, "tracks", None) else state.tracks or []
    artists_all = sorted(set(t.artist for t in src if t.artist), key=lambda x: x.lower())
    albums_all = sorted(set(t.album for t in src if t.album), key=lambda x: x.lower())
    songs_all = src[:]  # para buscador canciones

    # Los índices identifican las divisiones mientras se edita el formulario.
    # Conservamos selecciones y nombres por índice al cambiar la cantidad.
    saved_divisions: dict[int, dict] = {}
    saved_names: dict[int, str] = {}
    divisions_state: dict[int, dict] = {}

    def _init_divisions():
        n = int(max_divs["value"])
        for idx, st in divisions_state.items():
            saved_divisions[idx] = st
        divisions_state.clear()
        for index in range(1, n + 1):
            divisions_state[index] = saved_divisions.setdefault(
                index,
                {"artists": set(), "albums": set(), "songs": set()},
            )
    _init_divisions()

    # nombre fields por división
    name_fields: dict[int, ft.TextField] = {}

    # contenedor dinámico para divisiones (ocupa todo el alto restante sin espacio muerto)
    divisions_col = ft.Column(spacing=SPACE_3, scroll=ft.ScrollMode.AUTO, expand=True)

    def _build_division_panel(index: int):
        st = divisions_state[index]
        default_name = t("dialogs.organize.division_default_name", index=index)
        initial_name = saved_names.get(index) or default_name
        # nombre editable
        name_tf = track_input_focus(ft.TextField(value=initial_name, label=t("dialogs.organize.division_name_label", division=default_name), height=36, bgcolor=BG_INPUT, border=input_border(), text_style=ft.TextStyle(size=11, color=TEXT_PRIMARY), label_style=ft.TextStyle(size=FS_META, color=TEXT_MUTED)))
        name_fields[index] = name_tf

        # buscadores + listas por tipo
        art_search = track_input_focus(ft.TextField(hint_text=t("dialogs.organize.search_artist_hint"), prefix=app_icon(PIcons.MAGNIFYING_GLASS, size=14, color=DECOR_LINE), height=32, bgcolor=BG_INPUT, border=input_border(), dense=True, content_padding=ft.Padding.symmetric(horizontal=8, vertical=4), text_style=ft.TextStyle(size=11)))
        alb_search = track_input_focus(ft.TextField(hint_text=t("dialogs.organize.search_album_hint"), prefix=app_icon(PIcons.MAGNIFYING_GLASS, size=14, color=DECOR_LINE), height=32, bgcolor=BG_INPUT, border=input_border(), dense=True, content_padding=ft.Padding.symmetric(horizontal=8, vertical=4), text_style=ft.TextStyle(size=11)))
        song_search = track_input_focus(ft.TextField(hint_text=t("dialogs.organize.search_song_hint"), prefix=app_icon(PIcons.MAGNIFYING_GLASS, size=14, color=DECOR_LINE), height=32, bgcolor=BG_INPUT, border=input_border(), dense=True, content_padding=ft.Padding.symmetric(horizontal=8, vertical=4), text_style=ft.TextStyle(size=11)))
        art_limit = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
        alb_limit = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
        song_limit = ft.Text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)

        art_lv = ft.ListView(height=140, spacing=SPACE_1, padding=ft.Padding.all(4), expand=False)
        alb_lv = ft.ListView(height=140, spacing=SPACE_1, padding=ft.Padding.all(4), expand=False)
        song_lv = ft.ListView(height=170, spacing=SPACE_1, padding=ft.Padding.all(4), expand=False)  # más grande para canciones

        # headers dinámicos para contador
        art_header = ft.Text(t("dialogs.organize.artists_header", count=len(st["artists"])), size=11, color=TEXT_PRIMARY)
        alb_header = ft.Text(t("dialogs.organize.albums_header", count=len(st["albums"])), size=11, color=TEXT_PRIMARY)
        song_header = ft.Text(t("dialogs.organize.songs_header", count=len(st["songs"])), size=11, color=TEXT_PRIMARY)

        def _update_headers():
            try:
                art_header.value = t("dialogs.organize.artists_header", count=len(st["artists"]))
                alb_header.value = t("dialogs.organize.albums_header", count=len(st["albums"]))
                song_header.value = t("dialogs.organize.songs_header", count=len(st["songs"]))
                art_header.update(); alb_header.update(); song_header.update()
            except: pass

        def _rebuild_art(q=""):
            ql = (q or "").lower()
            matches = [a for a in artists_all if not ql or ql in a.lower()]
            shown = matches[:DIALOG_OPTION_LIMIT]
            art_limit.value = limit_label(len(shown), len(matches))
            art_lv.controls.clear()
            for a in shown:
                def _on_art(e, _a=a):
                    if e.control.value: st["artists"].add(_a)
                    else: st["artists"].discard(_a)
                    _update_headers()
                chk = ft.Checkbox(label=a, value=a in st["artists"], fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=11, color=TEXT_PRIMARY if a in st["artists"] else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if a in st["artists"] else DECOR_LINE), on_change=_on_art)
                art_lv.controls.append(chk)
            try: art_lv.update(); art_limit.update()
            except: pass
        def _rebuild_alb(q=""):
            ql = (q or "").lower()
            matches = [a for a in albums_all if not ql or ql in a.lower()]
            shown = matches[:DIALOG_OPTION_LIMIT]
            alb_limit.value = limit_label(len(shown), len(matches))
            alb_lv.controls.clear()
            for a in shown:
                def _on_alb(e, _a=a):
                    if e.control.value: st["albums"].add(_a)
                    else: st["albums"].discard(_a)
                    _update_headers()
                chk = ft.Checkbox(label=a, value=a in st["albums"], fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=11, color=TEXT_PRIMARY if a in st["albums"] else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if a in st["albums"] else DECOR_LINE), on_change=_on_alb)
                alb_lv.controls.append(chk)
            try: alb_lv.update(); alb_limit.update()
            except: pass
        def _rebuild_song(q=""):
            ql = (q or "").lower()
            matches = []
            for track in songs_all:
                label = f"{track.name} — {track.artist}"
                if not ql or ql in label.lower():
                    matches.append((track, label))
            shown = matches[:DIALOG_OPTION_LIMIT]
            song_limit.value = limit_label(len(shown), len(matches))
            song_lv.controls.clear()
            for track, label in shown:
                def _on_song(e, _tid=track.id):
                    if e.control.value: st["songs"].add(_tid)
                    else: st["songs"].discard(_tid)
                    _update_headers()
                chk = ft.Checkbox(label=label, value=track.id in st["songs"], fill_color={ft.ControlState.SELECTED: ACCENT}, check_color=TEXT_PRIMARY, label_style=ft.TextStyle(size=11, color=TEXT_PRIMARY if track.id in st["songs"] else TEXT_MUTED), border_side=ft.BorderSide(1.0, ACCENT if track.id in st["songs"] else DECOR_LINE), on_change=_on_song)
                song_lv.controls.append(chk)
            try: song_lv.update(); song_limit.update()
            except: pass

        art_search.on_change = lambda e: debounce((index, "art"), lambda: _rebuild_art(art_search.value or ""))
        alb_search.on_change = lambda e: debounce((index, "alb"), lambda: _rebuild_alb(alb_search.value or ""))
        song_search.on_change = lambda e: debounce((index, "song"), lambda: _rebuild_song(song_search.value or ""))
        _rebuild_art(""); _rebuild_alb(""); _rebuild_song("")

        # ExpansionPanelList compacto (sin padding/spacing exagerado al expandir)
        exp = ft.ExpansionPanelList(
            expand_icon_color=TEXT_MUTED,
            elevation=0,
            spacing=0,
            expanded_header_padding=ft.Padding.all(0),
            divider_color=BORDER_LIGHT,
            controls=[
                ft.ExpansionPanel(
                    header=ft.ListTile(title=art_header),
                    content=ft.Column([art_search, art_limit, ft.Container(content=art_lv, height=170, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SHARP)], tight=True, spacing=SPACE_2),
                    bgcolor=BG_SURFACE, can_tap_header=True,
                ),
                ft.ExpansionPanel(
                    header=ft.ListTile(title=alb_header),
                    content=ft.Column([alb_search, alb_limit, ft.Container(content=alb_lv, height=170, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SHARP)], tight=True, spacing=SPACE_2),
                    bgcolor=BG_SURFACE, can_tap_header=True,
                ),
                ft.ExpansionPanel(
                    header=ft.ListTile(title=song_header),
                    content=ft.Column([song_search, song_limit, ft.Container(content=song_lv, height=200, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_CONTROL), border_radius=RADIUS_SHARP)], tight=True, spacing=SPACE_2),
                    bgcolor=BG_SURFACE, can_tap_header=True,
                ),
            ],
        )
        return ft.Container(
            content=ft.Column([name_tf, exp], spacing=SPACE_2),
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SM,
            padding=ft.Padding.all(SPACE_2),
        )

    def _rebuild_divisions():
        for idx, tf in name_fields.items():
            if tf.value is not None:
                saved_names[idx] = tf.value
        _init_divisions()
        divisions_col.controls.clear()
        name_fields.clear()
        for index in divisions_state:
            divisions_col.controls.append(_build_division_panel(index))
            divisions_col.controls.append(ft.Divider(height=1, color=BORDER_LIGHT))
        try: divisions_col.update()
        except: pass

    _rebuild_divisions()

    content = ft.Column([
        dd_count,
        count_hint,
        ft.Divider(height=1, color=BORDER_LIGHT),
        divisions_col,
    ], spacing=SPACE_3, expand=True)

    dlg_ref: dict = {}

    def _apply(_e):
        # construye divisiones desde estado por división (nombre + artistas/álbumes/canciones)
        try:
            n = int(max_divs["value"])
            try: state.split_key_count = str(n)
            except: pass
            new_segs: dict[str, list] = {}
            names: dict[str, str] = {}
            used_names: set[str] = set()
            src_all = src  # original tracks para filtrar
            for index, st in divisions_state.items():
                name = (name_fields[index].value or "").strip() or t(
                    "dialogs.organize.division_default_name", index=index
                )
                label = name
                suffix = 2
                while label in used_names:
                    label = f"{name} ({suffix})"
                    suffix += 1
                used_names.add(label)
                key = uuid4().hex
                names[key] = label
                # reúne tracks según selección
                sel_art = st.get("artists", set())
                sel_alb = st.get("albums", set())
                sel_songs = st.get("songs", set())
                lst = []
                for track in src_all:
                    if track.artist in sel_art or (track.album and track.album in sel_alb) or track.id in sel_songs:
                        lst.append(track)
                new_segs[key] = lst
            # si todo vacío y sin selección, deja vacías (usuario puede luego editar)
            state.replace_segments(new_segs, names)
            # activa primera división para preview
            if new_segs:
                first = next(iter(new_segs.keys()))
                state.active_segment_key = first
                state.active_segment_keys = {first}
            else:
                state.active_segment_keys = None
                state.active_segment_key = None
            state.show_dual = True
            state.dual_mode = "doble"
            state.apply_search(state.search_query)
            state.log(t("dialogs.organize.log_divisions_created", count=len(new_segs)))
        except Exception as exc:
            try: state.log(t("dialogs.organize.log_create_failed", error=exc))
            except: pass
        _close_dlg(page, dlg_ref.get("dlg"))

    def _clear(_e):
        state.clear_split()
        _close_dlg(page, dlg_ref.get("dlg"))

    actions: list[ft.Control] = []
    if bool(getattr(state, "segments", {})):
        actions.append(dialog_action(t("dialogs.organize.clear_split_btn"), _clear, kind="danger"))
    actions += [
        _ghost_btn(t("dialogs.common.cancel"), None, lambda _: _close_dlg(page, dlg_ref.get("dlg")), height=36),
        _primary_btn(t("dialogs.organize.split_btn"), None, _apply, height=36),
    ]

    dlg = app_dialog(
        t("dialogs.organize.split_title"),
        ft.Container(content=content, width=560, height=560, padding=ft.Padding.all(SPACE_2)),
        actions,
        width=600, actions_alignment=ft.MainAxisAlignment.SPACE_BETWEEN if len(actions)==3 else ft.MainAxisAlignment.END,
        bgcolor=BG_SURFACE, radius=RADIUS_SM,
    )
    dlg_ref["dlg"] = dlg
    show_dialog(page, dlg)


def show_reorganize_dialog(page: ft.Page, state) -> None:
    """Control REORGANIZAR por niveles §8 — drag Artistas/Álbumes, lista refleja resultado."""
    src = state.display_tracks if getattr(state, "display_tracks", None) else state.tracks
    if not src:
        try:
            from ui.components.widgets import notify
            notify(page, t("dialogs.organize.no_playlist_reorganize"), kind="error")
        except Exception:
            pass
        return
    artists: list[str] = list(dict.fromkeys(t.artist for t in src))
    albums: list[str] = list(dict.fromkeys(t.album for t in src if t.album))
    dlg_ref: dict = {}

    def _apply_artists_reorder(new_order: list[str]):
        rank = {a: i for i, a in enumerate(new_order)}
        base = list(state.tracks)
        base.sort(key=lambda t: rank.get(t.artist, 9999))
        state.tracks = base
        state.show_dual = True
        state.dual_mode = "doble"
        state.apply_search(state.search_query)

    def _apply_albums_reorder(new_order: list[str]):
        rank = {a: i for i, a in enumerate(new_order)}
        base = list(state.tracks)
        base.sort(key=lambda t: rank.get(t.album or "—", 9999))
        state.tracks = base
        state.show_dual = True
        state.dual_mode = "doble"
        state.apply_search(state.search_query)

    try:
        art_items = artists[:]
        alb_items = albums[:]
        row_h = 38
        gen_state = {"art": 0, "alb": 0}

        def _build_reorg_row(prefix: str, idx: int, label: str) -> ft.Container:
            return ft.Container(
                key=f"reorg_{prefix}_{idx}_{label}",
                height=row_h,
                padding=ft.Padding.symmetric(horizontal=SPACE_2),
                border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_MUTED)),
                alignment=ft.Alignment.CENTER_LEFT,
                content=ft.Row(
                    controls=[
                        ft.ReorderableDragHandle(
                            mouse_cursor=ft.MouseCursor.GRAB,
                            content=ft.Container(
                                width=20,
                                height=row_h - 4,
                                alignment=ft.Alignment.CENTER,
                                content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=DECOR_LINE),
                            ),
                        ),
                        ft.Text(
                            label,
                            size=12,
                            color=TEXT_PRIMARY,
                            font_family=FONT_TEXT,
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                            expand=True,
                        ),
                    ],
                    spacing=SPACE_1,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            )

        def _art_on_reorder(e):
            try:
                oi = e.old_index; ni = e.new_index
                if 0 <= oi < len(art_items) and 0 <= ni < len(art_items):
                    val = art_items.pop(oi); art_items.insert(ni, val)
                    gen_state["art"] += 1
                    try:
                        art_lv.controls = [
                            _build_reorg_row(f"a{gen_state['art']}", i, a)
                            for i, a in enumerate(art_items)
                        ]
                        art_lv.update()
                    except Exception:
                        pass
            except Exception:
                pass

        art_lv = ft.ReorderableListView(
            controls=[_build_reorg_row("a0", i, a) for i, a in enumerate(art_items)],
            on_reorder=_art_on_reorder,
            item_extent=row_h,
            build_controls_on_demand=True,
            show_default_drag_handles=False,
            height=196,
        )

        def _alb_on_reorder(e):
            try:
                oi = e.old_index; ni = e.new_index
                if 0 <= oi < len(alb_items) and 0 <= ni < len(alb_items):
                    val = alb_items.pop(oi); alb_items.insert(ni, val)
                    gen_state["alb"] += 1
                    try:
                        alb_lv.controls = [
                            _build_reorg_row(f"b{gen_state['alb']}", i, a)
                            for i, a in enumerate(alb_items)
                        ]
                        alb_lv.update()
                    except Exception:
                        pass
            except Exception:
                pass

        alb_lv = ft.ReorderableListView(
            controls=[_build_reorg_row("b0", i, a) for i, a in enumerate(alb_items)],
            on_reorder=_alb_on_reorder,
            item_extent=row_h,
            build_controls_on_demand=True,
            show_default_drag_handles=False,
            height=196,
        )

        def _apply(_e):
            if art_items != artists:
                _apply_artists_reorder(art_items)
            if alb_items != albums:
                _apply_albums_reorder(alb_items)
            _close_dlg(page, dlg_ref.get("dlg"))

        content = ft.Column([
            ft.Text(t("dialogs.organize.reorganize_footer_note"), size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT),
            kicker(t("dialogs.organize.kicker_artists")),
            ft.Container(content=art_lv, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_MUTED), border_radius=RADIUS_SHARP, padding=ft.Padding.symmetric(vertical=SPACE_1)),
            kicker(t("dialogs.organize.kicker_albums")),
            ft.Container(content=alb_lv, bgcolor=BG_INSET, border=ft.Border.all(1, BORDER_MUTED), border_radius=RADIUS_SHARP, padding=ft.Padding.symmetric(vertical=SPACE_1)),
        ], tight=True, spacing=SPACE_2, scroll=ft.ScrollMode.AUTO)

        dlg = app_dialog(
            t("dialogs.organize.reorganize_title"),
            ft.Container(content=content, width=500, height=500, padding=ft.Padding.all(SPACE_2)),
            [
                _ghost_btn(t("dialogs.common.cancel"), None, lambda _: _close_dlg(page, dlg_ref.get("dlg")), height=36),
                _primary_btn(t("dialogs.common.apply"), None, _apply, height=36),
            ],
            width=540,
            bgcolor=BG_SURFACE,
            radius=RADIUS_SM,
        )
        dlg_ref["dlg"] = dlg
        show_dialog(page, dlg)
        return
    except Exception as exc:
        try:
            from ui.components.widgets import notify
            notify(page, t("dialogs.organize.reorganize_fallback_error", error=exc), kind="error")
        except Exception:
            pass


# Compat: antiguo unificado → delega a organizar por defecto (mantener llamadas legacy)
def show_organize_divide_dialog(page: ft.Page, state) -> None:
    show_organize_dialog(page, state)
