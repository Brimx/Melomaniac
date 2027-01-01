"""ui/shell/ui_track_list.py — Lista de pistas de Gestión: filas, vista previa, esqueletos y menú."""

from __future__ import annotations

import asyncio
import os

import flet as ft

from core.i18n import t, tn
from core.models import LoadState, Track, TransferState
from core.playback import is_streamable_track
from services import settings_store
from ui.components.skeletons import PreviewSkeletonRow, SkeletonRow
from ui.components.song_row import ITEM_H, SongRow, build_preview_row
from ui.components.widgets import _ghost_btn, notify, safe_update
from ui.theme.icons import PIcons

# Por encima de este número conviene un único update del ListView en vez de
# publicar una actualización por fila (transferencias masivas, reordenamientos).
_ROW_UPDATE_BATCH_THRESHOLD = 16
_INITIAL_LIST_ROW_BATCH = 40
_DESKTOP_LIST_PAGE_SIZE = 80
_LIST_SCROLL_LOAD_THRESHOLD_PX = ITEM_H * 6


def _calc_skeleton_count(ui) -> int:
    """Calcula cuántos SkeletonRow caben en alto visible — overfill garantizado."""
    try:
        h = ui.page.height or ui.page.window.height or 900  # type: ignore
        # si ambos son pequeños (init), usa fallback generoso
        if not h or h < 700:
            h = 900
    except Exception:
        h = 900
    # header + col_headers + progress + padding + tabs aproximado
    header_h = 70
    col_h = 36
    pad = 48
    prog = 40 if getattr(ui, '_content_progress', None) and ui._content_progress.visible else 0
    mode_bar = 40 if getattr(ui, '_mode_bar', None) and getattr(ui._mode_bar, 'visible', False) else 0
    avail = max(180, h - header_h - col_h - pad - prog - mode_bar - 60)  # -60 menor que -120 para overfill
    cnt = max(12, min(24, int(avail // ITEM_H)))
    # overfill: garantiza cubrir viewport incluso en ventana pequeña
    return cnt


def _sync_skeleton_count(ui, *, force: bool = False) -> None:
    """Construye o ajusta skeletons según resolución; difiere creación si no están visibles."""
    try:
        skel_vis = bool(getattr(ui, '_skeleton_view_wrap', None) and ui._skeleton_view_wrap.visible)
        prev_vis = bool(getattr(ui, '_preview_skeleton_wrap', None) and ui._preview_skeleton_wrap.visible)
        cur_cnt = len(getattr(ui, '_skeletons', []))
        if not force and not skel_vis and not prev_vis and cur_cnt == 0:
            return
        new_cnt = ui._calc_skeleton_count()
        if new_cnt != cur_cnt:
            # detener pulso previo antes de recrear (evita tasks huérfanas)
            try:
                ui._stop_skeleton_pulse()
            except Exception:
                pass
            album_hdr = getattr(ui, "_album_col_header", None)
            show_album = True if album_hdr is None else bool(album_hdr.visible)
            ui._skeletons = [SkeletonRow(i, show_album=show_album) for i in range(new_cnt)]
            ui._skeleton_view.controls = ui._skeletons
            # preview skeletons espejo (mismo cnt, sin Estado/Sel)
            if hasattr(ui, '_preview_skeleton_view'):
                ui._preview_skeletons = [PreviewSkeletonRow(i) for i in range(new_cnt)]
                ui._preview_skeleton_view.controls = ui._preview_skeletons
                try:
                    ui._preview_skeleton_view.update()
                except Exception:
                    pass
            # si skeleton está visible, actualiza primero y luego reinicia pulso
            try:
                ui._skeleton_view.update()
            except Exception:
                pass
            if skel_vis:
                try:
                    ui._ensure_skeletons_pulsing()
                except Exception:
                    pass
            if prev_vis:
                try:
                    ui._ensure_preview_skeletons_pulsing()
                except Exception:
                    pass
    except Exception:
        pass


def _trigger_shimmer_reload(ui, duration_ms: int = 280) -> None:
    """Muestra Shimmer en ambas ListViews que quedarán visibles — Opción A."""
    try:
        if ui._view_shimmer_task and not ui._view_shimmer_task.done():
            ui._view_shimmer_task.cancel()
    except Exception:
        pass
    s = ui.state
    if s.load_state in (LoadState.LOADING_META, LoadState.LOADING_TRACKS):
        return
    # determina qué paneles quedarán visibles tras sync
    try:
        mode = getattr(s, 'dual_mode', 'lista')
        is_dual = bool(getattr(s, 'show_dual', False) or mode in ("doble", "preview"))
        # lista (izq) visible en lista y doble; preview (der) visible en doble y preview
        show_left = not is_dual or mode in ("lista", "doble")
        show_preview = is_dual and mode in ("doble", "preview")
        # si no hay dual pero hay transformación, igualmente preview oculto → solo left
        if not is_dual:
            show_preview = False
    except Exception:
        show_left, show_preview = True, False
    try:
        if show_left:
            ui._skeleton_view_wrap.visible = True
            ui._list_view_wrap.visible = False
            ui._skeleton_view_wrap.update()
            ui._ensure_skeletons_pulsing()
            try:
                ui._list_view_wrap.update()
            except Exception:
                pass
        if show_preview and hasattr(ui, '_preview_skeleton_wrap'):
            ui._preview_skeleton_wrap.visible = True
            ui._preview_view_wrap.visible = False
            ui._preview_empty_wrap.visible = False
            ui._preview_skeleton_wrap.update()
            ui._ensure_preview_skeletons_pulsing()
            try:
                ui._preview_view_wrap.update()
                ui._preview_empty_wrap.update()
            except Exception:
                pass
        elif not show_preview and hasattr(ui, '_preview_skeleton_wrap'):
            # si preview no debe mostrar shimmer, asegúrate oculto
            try:
                ui._preview_skeleton_wrap.visible = False
                ui._preview_skeleton_wrap.update()
            except Exception:
                pass
    except Exception:
        pass

    async def _hide():
        try:
            await asyncio.sleep(duration_ms / 1000)
        except asyncio.CancelledError:
            return
        try:
            ui._stop_skeleton_pulse()
            if show_left:
                ui._skeleton_view_wrap.visible = False
                ui._list_view_wrap.visible = True
                ui._skeleton_view_wrap.update()
                ui._list_view_wrap.update()
            if show_preview and hasattr(ui, '_preview_skeleton_wrap'):
                ui._preview_skeleton_wrap.visible = False
                # preview contenido lo restaura _sync_preview en siguiente notify
                ui._preview_skeleton_wrap.update()
            ui.page.update()
        except Exception:
            pass
    try:
        ui._view_shimmer_task = asyncio.create_task(_hide())
    except Exception:
        pass


def _sync_dual_view(ui, s) -> None:
    """Sincroniza modo Lista|Doble|Preview — SOURCE|RESULT (§25). + Shimmer entre vistas."""
    mode = getattr(s, 'dual_mode', 'lista')
    # shimmer entre cambios de vista (se tardan un poco)
    try:
        if mode != getattr(ui, '_prev_dual_mode', 'lista'):
            ui._trigger_shimmer_reload(duration_ms=320)
            ui._prev_dual_mode = mode
    except Exception:
        pass
    is_dual = bool(getattr(s, 'show_dual', False) or mode in ("doble", "preview"))
    # mode bar visible mientras exista transformación (§25) — no solo 'doble'
    try:
        has_transform = bool(s.segments) or s.show_dual or mode in ("doble", "preview")
        if getattr(ui, "_mode_bar", None) is not None:
            ui._mode_bar.visible = bool((is_dual or has_transform) and not getattr(ui, "_catalog_open", False))
    except Exception:
        pass
    # headers SOURCE|RESULT + Divisiones §1,6
    try:
        if is_dual:
            # izq = Playlist original base (§1), der = División activa §6
            ui._lista_header_text.value = t("manage.dual.original_playlist")
            ui._lista_header_icon.value = PIcons.CLOCK
            if s.segments:
                seg = s.active_segment_key or ""
                # §6 una División a la vez; §7 División activa vs seleccionadas
                ui._preview_header_text.value = (
                    t("manage.dual.division_active", name=s.segment_name(seg))
                    if seg
                    else tn(
                        "manage.dual.divisions_one",
                        "manage.dual.divisions_other",
                        len(s.segments),
                    )
                )
                ui._preview_header_icon.value = PIcons.GIT_BRANCH
            else:
                ui._preview_header_text.value = t("manage.dual.result_organized")
                ui._preview_header_icon.value = PIcons.SORT_ASCENDING
        else:
            ui._lista_header_text.value = t("manage.dual.original_playlist")
            ui._lista_header_icon.value = PIcons.LIST_BULLETS
            ui._preview_header_text.value = t("manage.dual.active_division_preview")
            ui._preview_header_icon.value = PIcons.EYE
    except Exception:
        pass
    try:
        if hasattr(ui._mode_seg, 'selected'):
            ui._mode_seg.selected = [mode]
        else:
            ui._mode_seg.value = mode
    except Exception:
        pass
    # Row persistente con ambos paneles — solo cambia visible (preserva ListView virtualizado)
    try:
        if not is_dual:
            # modo lista única
            ui._dual_row.visible = True  # Row siempre visible, hijos controlan
            ui._lista_panel.visible = True
            ui._preview_panel.visible = False
            # _list_area siempre contiene _dual_row, no hay reparent
        else:
            if mode == "lista":
                ui._lista_panel.visible = True
                ui._preview_panel.visible = False
            elif mode == "preview":
                ui._lista_panel.visible = False
                ui._preview_panel.visible = True
            else:  # doble
                ui._lista_panel.visible = True
                ui._preview_panel.visible = True
            ui._dual_row.visible = True
        # asegura _list_area contenido estable (evita duplicar controles)
        if getattr(ui._list_area, "content", None) is not ui._dual_row:
            ui._list_area.content = ui._dual_row
    except Exception:
        pass
    try:
        ui._sync_preview(s, do_update=False)
    except Exception:
        pass
    try:
        ui._sync_skeleton_count()
    except Exception:
        pass


def _sync_preview(ui, s, *, do_update: bool = True) -> None:
    """Preview readonly: SOURCE|RESULT (§25) cuando hay transformación, si no selected_in_scope."""
    try:
        # En modo Lista el panel está oculto: no construir ni actualizar
        # controles que el usuario no puede ver.
        preview_panel = getattr(ui, "_preview_panel", None)
        if preview_panel is None or not preview_panel.visible:
            ui._preview_sig = None
            if ui._preview_list_view.controls:
                ui._preview_list_view.controls.clear()
            return

        is_dual = bool(getattr(s, 'show_dual', False) or getattr(s, 'dual_mode', 'lista') in ("doble", "preview"))
        has_transform = bool(getattr(s, 'segments', {})) or bool(getattr(s, 'show_dual', False))
        # Si hay transformación (organizar/dividir), preview es RESULT (display_tracks con segmento activo)
        if is_dual or has_transform:
            preview_tracks = s.display_tracks
            label_suffix = tn(
                "manage.preview.in_result_one",
                "manage.preview.in_result_other",
                len(preview_tracks),
            )
        else:
            preview_tracks = s.selected_in_scope("visible") if hasattr(s, 'selected_in_scope') else [t for t in s.tracks if t.selected]
            label_suffix = tn(
                "manage.preview.selected_one",
                "manage.preview.selected_other",
                len(preview_tracks),
            )
        if ui._preview_count.value != label_suffix:
            ui._preview_count.value = label_suffix

        if not preview_tracks:
            ui._preview_view_wrap.visible = False
            ui._preview_empty_wrap.visible = True
            ui._preview_sig = None
            if ui._preview_list_view.controls:
                ui._preview_list_view.controls.clear()
            return

        ui._preview_empty_wrap.visible = False
        ui._preview_view_wrap.visible = True

        # Firma de lo que pinta la fila: evita reconstruir el preview en
        # cambios de selección, auth, progreso o telemetría.
        signature = tuple(
            (t.id, t.name, t.artist, t.album, t.duration, t.img_url, t.source_url)
            for t in preview_tracks
        )
        if signature == ui._preview_sig:
            return

        ui._preview_list_view.controls = [
            build_preview_row(tr, i) for i, tr in enumerate(preview_tracks, 1)
        ]
        ui._preview_sig = signature
        if do_update:
            ui._preview_list_view.update()

        # mantener skeleton oculto cuando hay contenido (shimmer lo muestra temporalmente)
        if hasattr(ui, '_preview_skeleton_wrap') and ui._preview_skeleton_wrap.visible:
            ui._preview_skeleton_wrap.visible = False
    except Exception:
        pass


def _sync_list_state(ui, s, is_loading: bool, is_ready: bool, is_error: bool, is_idle: bool) -> None:
    if is_loading and getattr(ui, "_catalog_open", False):
        ui._catalog_open = False
    ui._empty_state.visible = is_idle
    ui._skeleton_view_wrap.visible = is_loading
    ui._list_view_wrap.visible = is_ready and not is_error
    ui._error_state.visible = is_error
    catalog_open = bool(getattr(ui, "_catalog_open", False))
    show_table_chrome = is_ready and len(s.tracks) > 0 and not catalog_open
    if hasattr(ui, "_col_headers"):
        ui._col_headers.visible = show_table_chrome
    if hasattr(ui, "_contextual_bar"):
        ui._contextual_bar.visible = show_table_chrome
    if hasattr(ui, "_list_area"):
        ui._list_area.visible = not catalog_open
    if hasattr(ui, "_catalog_panel"):
        ui._catalog_panel.visible = catalog_open
    if is_loading:
        prev_batch = getattr(ui, "_list_batch_task", None)
        if prev_batch is not None and not prev_batch.done():
            try:
                prev_batch.cancel()
            except Exception:
                pass
        ui._list_batch_task = None
        ui._list_batch_gen = int(getattr(ui, "_list_batch_gen", 0)) + 1
        ui._list_target_order = []
        if getattr(ui, "_list_view", None) is not None and ui._list_view.controls:
            ui._list_view.controls.clear()
    if is_error:
        ui._error_text.value = s.load_error
    if is_ready:
        # SOURCE|RESULT: izq = base original cuando hay transformación, si no display (lista única)
        is_dual = bool(getattr(s, 'show_dual', False) or getattr(s, 'dual_mode', 'lista') in ("doble", "preview"))
        if is_dual and getattr(s, 'source_tracks', None) and len(s.source_tracks) > 0:
            # izquierda = SOURCE intacta (§25) — muestra base sin filtro de segmento
            ui._sync_list_view(s.source_tracks, update_lv=False)
        else:
            ui._sync_list_view(s.display_tracks, update_lv=False)
        ui._stop_skeleton_pulse()
    has_tracks = len(s.tracks) > 0
    ui._organize_btn.disabled = not has_tracks
    ui._split_btn.disabled = not has_tracks
    # compat: _segment_dd siempre oculto (movido junto a Vista)
    ui._segment_dd.visible = False
    # selector División activa — Outlined + Popup dinámico junto a Vista
    try:
        if s.segments:
            ui._refresh_division_popup()
            ui._edit_division_btn.visible = True
        else:
            ui._division_popup.visible = False
            ui._division_col.visible = False
            ui._edit_division_btn.visible = False
        ui._partition_btn.visible = False
    except Exception:
        pass


def _on_reorder_track(ui, e) -> None:
    """Reordena pistas en Gestión mediante arrastrar y soltar."""
    if str(getattr(ui.state, "search_query", "") or "").strip():
        return
    old_idx = getattr(e, "old_index", None)
    new_idx = getattr(e, "new_index", None)
    if old_idx is None or new_idx is None:
        return
    tracks = ui.state.visible_tracks()
    lv = getattr(ui, "_list_view", None)
    rendered_count = (
        sum(1 for c in getattr(lv, "controls", ()) if hasattr(c, "track"))
        if lv is not None
        else len(tracks)
    )
    limit = min(len(tracks), rendered_count) if rendered_count > 0 else len(tracks)
    old_i = int(old_idx)
    new_i = min(int(new_idx), max(0, limit - 1))
    if not (0 <= old_i < limit and 0 <= new_i < limit):
        return
    if old_i == new_i:
        return
    ui.state.move_track_to_position(tracks[old_i].id, new_i + 1)


def _build_gestion_load_more(ui, remaining: int) -> ft.Container:
    btn = _ghost_btn(
        t("player.queue.show_more", n=remaining),
        PIcons.CARET_DOWN,
        lambda _e: _append_next_gestion_page(ui),
    )
    box = ft.Container(
        height=ITEM_H,
        alignment=ft.Alignment.CENTER,
        content=btn,
    )
    box._isolated = True
    return box


def _append_next_gestion_page(ui) -> int:
    """Anexa el siguiente bloque de filas en Gestión bajo demanda."""
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    if getattr(ui, "_list_loading_more", False):
        return 0
    all_tracks = getattr(ui, "_list_all_tracks", None) or []
    start = int(getattr(ui, "_list_rendered_count", 0) or 0)
    make_row = getattr(ui, "_list_row_factory", None)
    if not callable(make_row) or start >= len(all_tracks):
        return 0
    ui._list_loading_more = True
    try:
        page_size = int(getattr(ui, "_list_page_size", _INITIAL_LIST_ROW_BATCH) or _INITIAL_LIST_ROW_BATCH)
        end = min(len(all_tracks), start + page_size)
        lv = ui._list_view
        footer = getattr(ui, "_list_load_more_ctrl", None)
        if footer is not None and lv.controls and lv.controls[-1] is footer:
            lv.controls.pop()
        chunk = all_tracks[start:end]
        new_rows = [make_row(i, tr) for i, tr in enumerate(chunk, start + 1)]
        lv.controls.extend(new_rows)
        ui._list_rendered_count = end
        remaining = len(all_tracks) - end
        if remaining > 0:
            ui._list_load_more_ctrl = _build_gestion_load_more(ui, remaining)
            lv.controls.append(ui._list_load_more_ctrl)
        else:
            ui._list_load_more_ctrl = None
        safe_update(lv)
        return len(new_rows)
    finally:
        ui._list_loading_more = False


def _on_gestion_list_scroll(ui, e) -> None:
    try:
        ft.context.disable_auto_update()
    except Exception:
        pass
    if getattr(ui, "_list_loading_more", False):
        return
    all_tracks = getattr(ui, "_list_all_tracks", None) or []
    rendered = int(getattr(ui, "_list_rendered_count", 0) or 0)
    if rendered >= len(all_tracks):
        return
    try:
        pixels = float(getattr(e, "pixels", 0) or 0)
        max_ext = float(getattr(e, "max_scroll_extent", 0) or 0)
    except (TypeError, ValueError):
        return
    if max_ext > 0 and pixels >= max_ext - _LIST_SCROLL_LOAD_THRESHOLD_PX:
        _append_next_gestion_page(ui)


def _sync_list_view(ui, tracks: list[Track], *, update_lv: bool = True) -> None:
    lv = ui._list_view
    download_busy = ui.state.download_state == TransferState.RUNNING
    done_by_id = {
        d.get("id"): d
        for d in getattr(ui.state, "download_done", [])
        if isinstance(d, dict) and d.get("id")
    }
    if ui._auto_play_download_ids and not download_busy:
        for tid in list(ui._auto_play_download_ids):
            entry = done_by_id.get(tid)
            if entry and entry.get("path"):
                ui._auto_play_download_ids.discard(tid)
                tr = next((t for t in ui.state.tracks if t.id == tid), None)
                if hasattr(ui, "player_bar") and ui.player_bar is not None:
                    ui.player_bar.play_file(str(entry["path"]), tr)
        if ui.state.download_state in (TransferState.DONE, TransferState.ERROR):
            ui._auto_play_download_ids.clear()

    # compara orden además de conjunto para detectar reorden (SOURCE vs RESULT §25)
    existing_order = [c.track.id for c in lv.controls if hasattr(c, "track")]
    incoming_order = [t.id for t in tracks]
    batch_task = getattr(ui, "_list_batch_task", None)
    if batch_task is not None and not batch_task.done():
        try:
            batch_task.cancel()
        except Exception:
            pass
    ui._list_batch_task = None
    same_paginated_target = (
        bool(existing_order)
        and getattr(ui, "_list_target_order", None) == incoming_order
        and len(existing_order) <= len(incoming_order)
        and incoming_order[:len(existing_order)] == existing_order
    )
    if existing_order != incoming_order and not same_paginated_target:
        # Si es solo un reordenamiento de las mismas pistas, reutilizar las filas en sitio
        # (sin shimmer ni reconstrucción completa al arrastrar o cambiar el número).
        if (
            existing_order
            and len(existing_order) == len(incoming_order)
            and sorted(existing_order) == sorted(incoming_order)
        ):
            buckets: dict[str, list[SongRow]] = {}
            for row in lv.controls:
                if hasattr(row, "track"):
                    buckets.setdefault(row.track.id, []).append(row)
            reordered: list[SongRow] = []
            for i, track in enumerate(tracks, 1):
                pool = buckets.get(track.id)
                if not pool:
                    reordered = []
                    break
                row = pool.pop(0)
                if hasattr(row, "set_index"):
                    row.set_index(i)
                row.refresh(
                    track,
                    notify=False,
                    download_busy=download_busy,
                    download_done=(track.id in done_by_id),
                )
                reordered.append(row)
            if len(reordered) == len(tracks):
                lv.controls[:] = reordered
                ui._list_target_order = incoming_order
                ui._list_all_tracks = list(tracks)
                ui._list_rendered_count = len(tracks)
                ui._list_load_more_ctrl = None
                if update_lv:
                    try:
                        lv.update()
                    except Exception:
                        pass
                return
        # shimmer entre recargas organizar/dividir (reemplaza opacity, mantiene zoom)
        try:
            if existing_order:  # no en primera carga vacía
                ui._trigger_shimmer_reload(duration_ms=280)
        except Exception:
            pass
        ui._list_batch_gen = int(getattr(ui, "_list_batch_gen", 0)) + 1
        ui._list_target_order = incoming_order

        lv.controls.clear()
        show_album = not getattr(getattr(ui, "player_queue", None), "is_open", False)
        stream_enabled = bool(
            getattr(settings_store, "get_stream_without_download", lambda: True)()
        )
        has_pb = getattr(ui, "player_bar", None) is not None
        from ui.mobile import is_compact as _is_compact_rows

        use_compact_rows = _is_compact_rows(ui.page)
        if use_compact_rows:
            from ui.mobile.manage_mobile import CompactTrackRow

        def _make_row(i: int, track: Track):
            has_local = bool(track.source_path and os.path.isfile(track.source_path))
            can_play = has_pb and (has_local or (stream_enabled and is_streamable_track(track)))
            if use_compact_rows:
                return CompactTrackRow(
                    track,
                    on_tap=lambda tr: ui.state.toggle_track(tr.id),
                    on_toggle=lambda tr: ui.state.toggle_track(tr.id),
                    on_menu=ui._open_compact_track_menu,
                    draggable=True,
                )
            return SongRow(
                track, i, ui.state.toggle_track,
                on_move=ui.state.move_track_to_position,
                on_download=ui._on_row_download,
                on_play=ui._on_row_play if can_play else None,
                on_play_next=ui._on_row_play_next if can_play else None,
                on_start_radio=ui.player_bar.start_radio if has_pb else None,
                on_add_to_queue=ui._on_row_enqueue if can_play else None,
                on_add_to_playlist=ui._on_row_add_to_playlist,
                download_busy=download_busy,
                download_done=(track.id in done_by_id),
                show_album=show_album,
            )

        page_size = _INITIAL_LIST_ROW_BATCH if use_compact_rows else _DESKTOP_LIST_PAGE_SIZE
        initial_batch = tracks[:page_size]
        remaining = len(tracks) - len(initial_batch)
        ui._list_all_tracks = list(tracks)
        ui._list_rendered_count = len(initial_batch)
        ui._list_page_size = page_size
        ui._list_row_factory = _make_row
        ui._list_loading_more = False
        ui._list_load_more_ctrl = None
        for i, track in enumerate(initial_batch, 1):
            lv.controls.append(_make_row(i, track))
        if remaining > 0:
            ui._list_load_more_ctrl = _build_gestion_load_more(ui, remaining)
            lv.controls.append(ui._list_load_more_ctrl)
        if update_lv:
            try:
                lv.update()
            except Exception:
                pass
        return

    # Mismo orden: refresca solo las filas montadas cuyo contenido cambió.
    ui._list_all_tracks = list(tracks)
    changed: list[SongRow] = []
    for row, current in zip((c for c in lv.controls if hasattr(c, "track")), tracks):
        if not hasattr(row, "refresh"):
            continue
        try:
            if row.refresh(
                current,
                notify=False,
                download_busy=download_busy,
                download_done=(current.id in done_by_id),
            ):
                changed.append(row)
        except Exception:
            pass
    if not changed:
        return
    try:
        if len(changed) <= _ROW_UPDATE_BATCH_THRESHOLD:
            for row in changed:
                row.update()
        else:
            # Un solo mensaje para transferencias/reordenamientos masivos.
            lv.update()
    except Exception:
        pass


def _open_compact_track_menu(ui, track: Track, e=None) -> None:
    """Menú contextual (clic ⋮ o mantener pulsado) para filas compactas de Gestión."""
    from ui.components.context_menu import ContextMenuAction, show_context_menu

    has_pb = getattr(ui, "player_bar", None) is not None
    can_play = has_pb and (
        bool(track.source_path and os.path.isfile(track.source_path))
        or is_streamable_track(track)
    )
    actions: list[ContextMenuAction] = []
    if can_play:
        actions.extend([
            ContextMenuAction(
                t("playlist_detail.menu.play"),
                icon=PIcons.PLAY,
                on_click=lambda tr=track: ui._on_row_play(tr),
            ),
            ContextMenuAction(
                t("player.radio.start"),
                icon=PIcons.BROADCAST,
                on_click=lambda: ui.player_bar.start_radio(track),
            ),
            ContextMenuAction(
                t("playlist_detail.menu.play_next"),
                icon=PIcons.QUEUE,
                on_click=lambda tr=track: ui._on_row_play_next(tr),
            ),
            ContextMenuAction(
                t("playlist_detail.menu.enqueue"),
                icon=PIcons.PLUS,
                on_click=lambda tr=track: ui._on_row_enqueue(tr),
            ),
        ])
    actions.extend([
        ContextMenuAction(
            t("search.menu.add_to_playlist"),
            icon=PIcons.BOOKS,
            on_click=lambda tr=track: ui._on_row_add_to_playlist(tr),
            divider_before=bool(actions),
        ),
        ContextMenuAction(
            t("components.song_row.action_download"),
            icon=PIcons.DOWNLOAD_SIMPLE,
            on_click=lambda tr=track: ui._on_row_download(tr.id),
        ),
    ])
    if str(getattr(track, "artist", "") or "").strip():
        actions.append(
            ContextMenuAction(
                t("search.btn.view_artist"),
                icon=PIcons.MUSIC_NOTES,
                on_click=lambda a=track.artist, p=getattr(track, "platform", ""): ui._navigate_to_artist(a, p),
                divider_before=True,
            )
        )
    if str(getattr(track, "album", "") or "").strip():
        actions.append(
            ContextMenuAction(
                t("search.btn.view_album"),
                icon=PIcons.DISC,
                on_click=lambda alb=track.album, a=track.artist, p=getattr(track, "platform", ""): ui._navigate_to_album(alb, a, p),
            )
        )
    if not str(getattr(ui.state, "search_query", "") or "").strip():
        vis = ui.state.visible_tracks()
        pos = next((i for i, tr in enumerate(vis, 1) if tr.id == track.id), 0)
        if pos > 0 and len(vis) > 1:
            actions.extend([
                ContextMenuAction(
                    t("components.song_row.action_move_up"),
                    icon=PIcons.ARROW_UP,
                    on_click=lambda tid=track.id, p=pos: ui.state.move_track_to_position(tid, p - 1),
                    disabled=pos <= 1,
                    divider_before=True,
                ),
                ContextMenuAction(
                    t("components.song_row.action_move_down"),
                    icon=PIcons.ARROW_DOWN,
                    on_click=lambda tid=track.id, p=pos: ui.state.move_track_to_position(tid, p + 1),
                    disabled=pos >= len(vis),
                ),
            ])
    actions.append(
        ContextMenuAction(
            "Deseleccionar" if getattr(track, "selected", True) else "Seleccionar",
            icon=PIcons.CHECK,
            on_click=lambda tr=track: ui.state.toggle_track(tr.id),
            divider_before=True,
        ),
    )
    pos = getattr(e, "global_position", None) if e is not None else None
    show_context_menu(
        ui.page,
        actions,
        title=getattr(track, "name", "") or None,
        x=getattr(pos, "x", None),
        y=getattr(pos, "y", None),
    )


def _on_row_play(ui, track: Track) -> None:
    """Reproduce una fila de Gestión desde disco o por streaming sin descargar."""
    pb = getattr(ui, "player_bar", None)
    if pb is None:
        return
    if getattr(pb, "autoplay", False):
        pb.play_single_track(track)
        return
    if track.source_path and os.path.isfile(track.source_path):
        pb.play_file(track.source_path, track)
        return
    if not is_streamable_track(track):
        notify(ui.page, t("manage.player.local_unavailable"), kind="error")
        return
    if not hasattr(pb, "play_remote_track"):
        return

    async def _run() -> None:
        if bool(getattr(settings_store, "get_stream_without_download", lambda: True)()):
            notify(ui.page, t("manage.player.resolving_audio", name=track.name))
        await pb.play_remote_track(track)

    try:
        ui.page.run_task(_run)
    except Exception:
        try:
            asyncio.create_task(_run())
        except Exception as exc:  # noqa: BLE001
            notify(ui.page, t("manage.player.play_error", error=exc), kind="error")


def _on_row_play_next(ui, track: Track) -> None:
    """Inserta una fila de Gestión como siguiente en la cola (local o streaming)."""
    pb = getattr(ui, "player_bar", None)
    if pb is not None and hasattr(pb, "play_next"):
        if pb.play_next(track):
            notify(ui.page, t("manage.player.next_in_queue", name=track.name))


def _on_row_enqueue(ui, track: Track) -> None:
    """Añade una fila de Gestión al final de la cola (local o streaming)."""
    pb = getattr(ui, "player_bar", None)
    if pb is not None and hasattr(pb, "enqueue_track"):
        if pb.enqueue_track(track):
            notify(ui.page, t("manage.player.added_to_queue", name=track.name))


def _on_row_add_to_playlist(ui, track: Track, on_saved=None) -> None:
    """Abre el diálogo unificado «Añadir a playlist…» para la pista."""
    from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog

    show_add_to_playlist_dialog(
        ui.page,
        [track],
        app_state=ui.state,
        library_state=getattr(ui, "library_state", None),
        on_saved=on_saved,
    )


def _ensure_skeletons_pulsing(ui) -> None:
    if not getattr(ui, "_skeletons", None):
        _sync_skeleton_count(ui, force=True)
    from ui.components.skeletons import start_skeleton_pulse_tasks
    start_skeleton_pulse_tasks(ui._skeletons, ui._skeleton_tasks)


def _ensure_preview_skeletons_pulsing(ui) -> None:
    if not getattr(ui, "_preview_skeletons", None):
        _sync_skeleton_count(ui, force=True)
    from ui.components.skeletons import start_skeleton_pulse_tasks
    if getattr(ui, '_preview_skeleton_tasks', None) is None:
        ui._preview_skeleton_tasks = []
    start_skeleton_pulse_tasks(
        getattr(ui, '_preview_skeletons', []),
        ui._preview_skeleton_tasks,
    )


def _stop_skeleton_pulse(ui) -> None:
    from ui.components.skeletons import stop_skeleton_pulse_tasks
    stop_skeleton_pulse_tasks(ui._skeletons, ui._skeleton_tasks)
    if hasattr(ui, '_preview_skeleton_tasks'):
        stop_skeleton_pulse_tasks(
            getattr(ui, '_preview_skeletons', []),
            ui._preview_skeleton_tasks,
        )
    for sk in getattr(ui, '_preview_skeletons', []):
        try:
            sk.stop_pulse()
        except Exception:
            pass
