"""ui/views/playlist_detail_downloads.py — Descarga y recuperación de pistas del detalle de playlist."""

from __future__ import annotations

import asyncio
import os

import flet as ft

from core.config import AUDIO_FORMATS, DEFAULT_AUDIO_FORMAT, LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from core.models import Track, TransferState
from engine.download_paths import open_in_file_manager
from services import settings_store
from ui.components.widgets import (
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    show_dialog,
    spawn_task,
)
from ui.dialogs.recovery_panel import AlternativeSearchPanel, RecoveryCandidate
from ui.theme.icons import PIcons, app_icon
from ui.theme.fonts import FONT_TEXT
from ui.theme.tokens import ACCENT, FS_BODY, TEXT_MUTED
from ui.views.library_dialogs import _notify_manifest_import_result
from ui.views.download_recovery import (
    candidate_to_recovery,
    open_youtube_recovery_dialog,
    search_youtube_alternatives,
)


def _on_create_playlist(view) -> None:
    """Manda la carpeta local a Gestión como playlist con origen preparado.

    Gestión es la única vista que tiene destino, Organizar/Dividir y el
    diálogo de nombre; duplicar ese flujo aquí dejaría dos caminos para la
    misma operación. Por eso cede los datos al callback en vez de tocar
    ``AppState`` directamente: allí también hay que alinear el selector de
    origen.
    """
    if not view._tracks or view._on_open_gestion is None:
        notify(view._page_ref, t("playlist_detail.notify.no_tracks_for_playlist"), kind="error")
        return
    plat = "" if (view._is_local or view._is_manifest) else str(view.summary.platform or "")
    try:
        view._on_open_gestion(view.summary.name, list(view._tracks), platform=plat)
    except TypeError:
        view._on_open_gestion(view.summary.name, list(view._tracks))


def _playlist_download_identity(view) -> tuple[str, str]:
    """Nombre base y plataforma de origen para subcarpeta de descargas."""
    if not view._is_manifest and not view._is_local:
        return str(view.summary.name or "").strip(), str(view.summary.platform or "").strip()
    pl_plat = next(
        (
            str(getattr(tr, "platform", "") or "").strip()
            for tr in view._tracks
            if getattr(tr, "platform", "") and tr.platform != LOCAL_LIBRARY_LABEL
        ),
        "",
    )
    raw_name = str(view._manifest_base_name or view.summary.name or "").strip()
    if pl_plat and raw_name.endswith(f" · {pl_plat}"):
        raw_name = raw_name[: -len(f" · {pl_plat}")].strip()
    elif not pl_plat and " · " in raw_name:
        base, maybe_plat = raw_name.rsplit(" · ", 1)
        if maybe_plat.strip() in {"Spotify", "YouTube Music", "Apple Music"}:
            raw_name, pl_plat = base.strip(), maybe_plat.strip()
    return raw_name, pl_plat


def _persist_manifest_downloads(view, tracks: list[Track]) -> None:
    """Guarda rutas descargadas dentro del manifiesto importado para preservarlas al reabrir."""
    if not view._is_manifest or not tracks:
        return
    try:
        from engine.local_manifests import update_manifest_track_paths

        update_manifest_track_paths(view.summary.id, tracks)
    except Exception:
        pass


def _mark_tracks_downloading(view, tracks: list[Track]) -> None:
    for tr in tracks:
        tid = id(tr)
        view._downloading_track_ids.add(tid)
        ic = view._action_containers.get(tid)
        if ic is not None:
            ic.content = ft.ProgressRing(width=16, height=16, stroke_width=2, color=ACCENT)
            safe_update(ic)
    if getattr(view, "_native_list", None) is not None:
        from ui.views import playlist_detail_native

        playlist_detail_native.sync_native_state(view, update_ui=True)


def _apply_downloaded_tracks(view, downloaded_tracks: list[Track]) -> None:
    """Sincroniza filas y cabecera tras terminar una descarga de lote o playlist."""
    updated: list[Track] = []
    for tr in downloaded_tracks:
        tid = id(tr)
        view._downloading_track_ids.discard(tid)
        ic = view._action_containers.get(tid)
        if tr.source_path and os.path.isfile(tr.source_path):
            view._has_file_by_id[tid] = True
            updated.append(tr)
            if ic is not None:
                ic.content = app_icon(PIcons.PLAY, size=16, color=ACCENT, fill=True)
                safe_update(ic)
        elif ic is not None:
            ic.content = app_icon(PIcons.DOWNLOAD_SIMPLE, size=16, color=TEXT_MUTED)
            safe_update(ic)
    if getattr(view, "_native_list", None) is not None:
        from ui.views import playlist_detail_native

        playlist_detail_native.sync_native_state(view, update_ui=True)
    if updated:
        view._persist_manifest_downloads(updated)
        view._update_header_play_count()
        safe_update(view._detail_header)


def _watch_download_task(view, task: asyncio.Task, target_tracks: list[Track]) -> None:
    """Espera el cierre de una tarea de descarga sin bloquear para refrescar el detalle."""
    async def _wait() -> None:
        try:
            await task
        except Exception:
            for tr in target_tracks:
                view._downloading_track_ids.discard(id(tr))
            return
        if not view._unmounted:
            view._apply_downloaded_tracks(target_tracks)

    try:
        view._page_ref.run_task(_wait)
    except Exception:
        spawn_task(_wait())


def _download_context(view) -> dict[str, str]:
    """Destino de descarga común para lote, pista individual y recuperación."""
    pl_name, pl_plat = view._playlist_download_identity()
    return {
        "destination_dir": settings_store.get_download_dir(),
        "playlist_name": pl_name,
        "platform": pl_plat,
    }


def _on_download(view, _e=None) -> None:
    from core.config import PLATFORM_ORDER
    from core.jobs import opaque_id
    from ui.dialogs.sync_link import open_download_link_dialog

    runner = getattr(view.app_state, "playlist_sync", None)
    if (runner is not None and not view._is_manifest and not view._is_local
            and view.summary.platform in PLATFORM_ORDER and opaque_id(view.summary.id)
            and not view.summary.id.startswith("__")):
        open_download_link_dialog(view._page_ref, runner, view.summary,
                                  view._download_context(), view._download_once)
        return
    view._download_once()


def _download_once(view, *, audio_format="", context=None, tracks=None) -> None:
    """Encola las pistas faltantes de la playlist en la cola de Descargas."""
    st = view.app_state
    if st is None or not (tracks if tracks is not None else view._tracks):
        return
    if getattr(view, "_preparing_download", False):
        return
    view._preparing_download = True
    was_running = getattr(st, "download_state", None) == TransferState.RUNNING
    dl_context = context if context is not None else view._download_context()

    def _find_missing() -> list[Track]:
        view._match_local_files()
        if tracks is None:
            resolved = list(view._tracks)
        else:
            displayed = {(track.platform, track.id): track for track in view._tracks if track.id}
            resolved = [displayed.get((track.platform, track.id), track) for track in tracks]
        return [
            t for t in resolved
            if not (t.source_path and os.path.isfile(t.source_path))
        ]

    async def _prepare_and_enqueue() -> None:
        try:
            missing = await asyncio.to_thread(_find_missing)
        except Exception as exc:  # noqa: BLE001
            if not getattr(view, "_unmounted", False):
                notify(view._page_ref, t("playlist_detail.notify.download_start_error", error=exc), kind="error")
            return
        finally:
            view._preparing_download = False
        if getattr(view, "_unmounted", False):
            return
        if not missing:
            view._update_header_play_count()
            safe_update(view._play_all_btn)
            safe_update(view._shuffle_btn)
            notify(view._page_ref, t("playlist_detail.notify.all_downloaded"))
            return
        view._mark_tracks_downloading(missing)
        try:
            task = st.download_tracks(
                missing,
                audio_format=audio_format,
                **dl_context,
            )
        except Exception as exc:  # noqa: BLE001
            for tr in missing:
                view._downloading_track_ids.discard(id(tr))
            notify(view._page_ref, t("playlist_detail.notify.download_start_error", error=exc), kind="error")
            return
        if task is not None:
            view._watch_download_task(task, list(missing))
        cb = view._on_open_downloads
        msg = (
            tn("playlist_detail.notify.queued_tracks_one", "playlist_detail.notify.queued_tracks_other", len(missing))
            if was_running
            else tn("playlist_detail.notify.downloading_tracks_one", "playlist_detail.notify.downloading_tracks_other", len(missing))
        )
        notify(
            view._page_ref, msg,
            action=t("playlist_detail.notify.action_view") if cb else None,
            on_action=(lambda e: cb()) if cb else None,
        )

    try:
        view._page_ref.run_task(_prepare_and_enqueue)
    except Exception:
        try:
            spawn_task(_prepare_and_enqueue())
        except Exception:
            view._preparing_download = False


def _on_repair_tags(view, _e=None) -> None:
    """Abre el diálogo de reparación de metadatos con vista previa Antes -> Después."""
    from ui.dialogs.tag_repair_dialog import open_tag_repair_dialog

    target_tracks = [t for t in view._tracks if view._has_disk_file(t)]
    if not target_tracks:
        notify(view._page_ref, t("dialogs.tag_repair.no_local_files"), kind="info")
        return

    def _after_repair(_count: int) -> None:
        try:
            view._on_track_metadata_saved(None)
            if getattr(view, "library_state", None) is not None:
                view.library_state.notify()
        except Exception:
            pass

    open_tag_repair_dialog(view._page_ref, target_tracks, on_applied=_after_repair)


def _on_export_list_click(view, _e=None) -> None:
    """Exporta los nombres de la lista (no los audios) a TXT, CSV, M3U…"""
    if not view._tracks or view._on_export_list is None:
        notify(view._page_ref, t("playlist_detail.notify.no_tracks_for_playlist"), kind="warn")
        return
    view._on_export_list(view.summary.name, list(view._tracks))


def _on_find_covers(view, _e=None) -> None:
    """Busca portada para los archivos que no tienen; pide permiso antes de escribir."""
    targets = [tr for tr in view._tracks if view._has_disk_file(tr)]
    if not targets:
        notify(view._page_ref, t("dialogs.tag_repair.no_local_files"), kind="info")
        return
    if getattr(view, "_finding_covers", False):
        return
    view._finding_covers = True

    async def _search() -> None:
        from services.covers import find_missing_covers

        notify(view._page_ref, t("playlist_detail.covers.searching"))
        try:
            report = await asyncio.to_thread(find_missing_covers, targets)
        except Exception as exc:  # noqa: BLE001
            notify(view._page_ref, t("playlist_detail.covers.failed", error=exc), kind="error")
            return
        finally:
            view._finding_covers = False
        found = len(report.previews)
        if not found:
            msg = "playlist_detail.covers.none_found" if report.missing else "playlist_detail.covers.all_ok"
            notify(view._page_ref, t(msg, count=report.missing))
            return

        async def _apply(_ev=None) -> None:
            from services.covers import save_covers

            close_dialog(view._page_ref, dlg)
            ok = await asyncio.to_thread(save_covers, report.previews)
            await view.reload()  # relee las miniaturas de los archivos
            if view.library_state is not None:
                view.library_state.notify()
            notify(
                view._page_ref,
                tn("playlist_detail.covers.saved.one", "playlist_detail.covers.saved.other", ok),
                kind="success" if ok == found else "warn",
            )

        body = t("playlist_detail.covers.confirm_body", found=found, total=report.total)
        if report.missing:
            body += " " + t("playlist_detail.covers.confirm_missing", count=report.missing)
        dlg = app_dialog(
            t("playlist_detail.covers.confirm_title"),
            app_text(body, size=FS_BODY, color=TEXT_MUTED, font_family=FONT_TEXT),
            [
                dialog_action(t("dialogs.common.cancel"), lambda _ev: close_dialog(view._page_ref, dlg), kind="muted"),
                dialog_action(t("playlist_detail.covers.confirm_btn"), _apply, kind="primary"),
            ],
            width=440,
            icon=PIcons.IMAGE,
            page=view._page_ref,
        )
        show_dialog(view._page_ref, dlg)

    spawn_task(_search())


def _on_export_audios(view, _e=None) -> None:
    """Copia los archivos descargados de esta playlist a una carpeta elegida."""
    if not any(view._has_disk_file(t) for t in view._tracks):
        notify(view._page_ref, t("playlist_detail.notify.no_downloaded_tracks"), kind="warn")
        return
    if view._page_ref is None:
        return

    async def _pick_and_export() -> None:
        from engine.downloader import export_playlist_audio_files

        picker = ft.FilePicker()
        try:
            dest = await picker.get_directory_path(
                dialog_title=t("playlist_detail.dialog.export_title"),
            )
        except Exception as exc:  # noqa: BLE001
            notify(view._page_ref, t("playlist_detail.notify.picker_error", error=exc), kind="error")
            return
        if not dest:
            return
        pl_name, _ = view._playlist_download_identity()
        notify(view._page_ref, t("playlist_detail.notify.exporting", name=pl_name or view.summary.name))
        result = await asyncio.to_thread(
            export_playlist_audio_files,
            list(view._tracks),
            dest,
            playlist_name=pl_name or view.summary.name,
            numbered=True,
        )
        copied = int(result.get("copied", 0))
        skipped = int(result.get("skipped", 0))
        out_dir = str(result.get("dest_dir") or dest)
        if copied <= 0:
            notify(view._page_ref, t("playlist_detail.notify.export_empty"), kind="error")
            return
        extra = (
            tn("playlist_detail.notify.export_skipped_one", "playlist_detail.notify.export_skipped_other", skipped)
            if skipped
            else ""
        )
        notify(
            view._page_ref,
            tn("playlist_detail.notify.exported_one", "playlist_detail.notify.exported_other", copied, extra=extra),
            action=t("playlist_detail.btn.open_folder"),
            on_action=lambda _ev, p=out_dir: open_in_file_manager(p),
        )

    try:
        view._page_ref.run_task(_pick_and_export)
    except Exception:
        spawn_task(_pick_and_export())


def _download_recovered_track(
    view,
    track: Track,
    action_container: ft.Control | None = None,
    *,
    video_id: str = "",
    candidate_url: str = "",
    audio_format: str = "",
    dlg: ft.AlertDialog | None = None,
) -> None:
    """Reencola la descarga de una pista de Biblioteca con alternativa o formato nuevo."""
    st = view.app_state
    if st is None:
        notify(view._page_ref, t("playlist_detail.notify.app_state_unavailable"), kind="error")
        return
    if dlg is not None:
        close_dialog(view._page_ref, dlg)

    fmt = str(audio_format or settings_store.get_download_format() or DEFAULT_AUDIO_FORMAT).lower().lstrip(".")
    if fmt not in AUDIO_FORMATS:
        fmt = DEFAULT_AUDIO_FORMAT
    vid = str(video_id or "").strip()
    url = str(candidate_url or "").strip()
    if not url and vid:
        url = f"https://www.youtube.com/watch?v={vid}"
    target = Track(
        id=vid or track.id,
        name=track.name,
        artist=track.artist,
        album=track.album,
        duration=track.duration,
        duration_ms=track.duration_ms,
        img_url=track.img_url,
        source_url=url or track.source_url,
        platform=track.platform or getattr(view.summary, "platform", "") or "",
    )

    async def _run_recovery_download() -> None:
        tid = id(track)
        view._downloading_track_ids.add(tid)
        if action_container is not None:
            action_container.content = ft.ProgressRing(width=16, height=16, stroke_width=2, color=ACCENT)
            try:
                action_container.update()
            except Exception:
                pass
        if getattr(view, "_native_list", None) is not None:
            from ui.views import playlist_detail_native

            playlist_detail_native.sync_native_state(view, update_ui=True)
        notify(view._page_ref, t("playlist_detail.notify.downloading_format", name=track.name, fmt=fmt.upper()))
        try:
            try:
                await st.download_tracks(
                    [target],
                    audio_format=fmt,
                    **view._download_context(),
                )
            except Exception as exc:  # noqa: BLE001
                notify(view._page_ref, t("playlist_detail.notify.download_error", error=exc), kind="error")
                if action_container is not None:
                    action_container.content = app_icon(PIcons.DOWNLOAD_SIMPLE, size=16, color=TEXT_MUTED)
                    try:
                        action_container.update()
                    except Exception:
                        pass
                return

            if target.source_path and os.path.isfile(target.source_path):
                track.source_path = target.source_path
                view._has_file_by_id[tid] = True
                view._persist_manifest_downloads([track])
                if action_container is not None:
                    action_container.content = app_icon(PIcons.PLAY, size=16, color=ACCENT, fill=True)
                    safe_update(action_container)
                view._update_header_play_count()
                safe_update(view._play_all_btn)
                safe_update(view._shuffle_btn)
                notify(
                    view._page_ref,
                    t("playlist_detail.notify.download_ready", artist=track.artist, name=track.name),
                    action=t("playlist_detail.btn.play"),
                    on_action=lambda _e: view._play_single_track(track, 1),
                )
            elif action_container is not None:
                action_container.content = app_icon(PIcons.DOWNLOAD_SIMPLE, size=16, color=TEXT_MUTED)
                try:
                    action_container.update()
                except Exception:
                    pass
        finally:
            view._downloading_track_ids.discard(tid)
            if getattr(view, "_native_list", None) is not None:
                from ui.views import playlist_detail_native

                playlist_detail_native.sync_native_state(view, update_ui=True)

    view._page_ref.run_task(_run_recovery_download)


async def _open_track_recovery(
    view,
    track: Track,
    action_container: ft.Control | None = None,
) -> AlternativeSearchPanel:
    """Abre el diálogo 2.6 de recuperación para una pista faltante en Biblioteca."""
    initial_fmt = str(settings_store.get_download_format() or DEFAULT_AUDIO_FORMAT)

    async def _search(query: str) -> tuple[list[RecoveryCandidate], str]:
        found = await search_youtube_alternatives(track, query, app_state=view.app_state)
        candidates = [
            candidate_to_recovery(c)
            for c in (found.get("candidates") or [])[:5]
        ]
        return candidates, str(found.get("error") or "")

    def _pick(cand: RecoveryCandidate, fmt: str, dlg: ft.AlertDialog) -> None:
        payload = cand.payload if isinstance(cand.payload, dict) else {}
        vid = str(payload.get("video_id") or cand.track.id or "")
        url = str(payload.get("url") or cand.track.source_url or "")
        view._download_recovered_track(
            track,
            action_container,
            video_id=vid,
            candidate_url=url,
            audio_format=fmt,
            dlg=dlg,
        )

    dlg, panel = await open_youtube_recovery_dialog(
        view._page_ref,
        track,
        initial_format=initial_fmt,
        reason=t("playlist_detail.recovery.reason_missing"),
        search_fn=_search,
        on_select=_pick,
        on_retry_format=lambda fmt, dlg: view._download_recovered_track(
            track, action_container, audio_format=fmt, dlg=dlg,
        ),
        fixed_width=620,
    )
    view._recovery_dialog = dlg
    view._recovery_panel = panel
    return panel


def _download_single_track(view, track: Track, action_container: ft.Control | None) -> None:
    """Descarga o encola una pista individual y al completarse habilita su reproducción inmediata."""
    st = view.app_state
    if st is None:
        notify(view._page_ref, t("playlist_detail.notify.app_state_unavailable"), kind="error")
        return
    tid = id(track)
    if tid in view._downloading_track_ids:
        notify(view._page_ref, t("playlist_detail.notify.already_in_queue", name=track.name))
        return
    was_running = getattr(st, "download_state", None) == TransferState.RUNNING
    view._downloading_track_ids.add(tid)

    async def _do_download() -> None:
        try:
            if action_container is not None:
                action_container.content = ft.ProgressRing(width=16, height=16, stroke_width=2, color=ACCENT)
                try:
                    action_container.update()
                except Exception:
                    pass
            if getattr(view, "_native_list", None) is not None:
                from ui.views import playlist_detail_native

                playlist_detail_native.sync_native_state(view, update_ui=True)

            notify(
                view._page_ref,
                t("playlist_detail.notify.queued_single", name=track.name)
                if was_running
                else t("playlist_detail.notify.downloading_single", name=track.name),
            )
            try:
                task = st.download_tracks(
                    [track],
                    audio_format=settings_store.get_download_format(),
                    **view._download_context(),
                )
                if task is not None:
                    await task
            except Exception as exc:  # noqa: BLE001
                notify(view._page_ref, t("playlist_detail.notify.download_error", error=exc), kind="error")
                if action_container is not None:
                    action_container.content = app_icon(PIcons.DOWNLOAD_SIMPLE, size=16, color=TEXT_MUTED)
                    try:
                        action_container.update()
                    except Exception:
                        pass
                return

            if track.source_path and os.path.isfile(track.source_path):
                view._has_file_by_id[tid] = True
                view._persist_manifest_downloads([track])
                notify(
                    view._page_ref,
                    t("playlist_detail.notify.download_ready", artist=track.artist, name=track.name),
                    action=t("playlist_detail.btn.play"),
                    on_action=lambda e: view._play_single_track(track, 1),
                )
                if action_container is not None:
                    action_container.content = app_icon(PIcons.PLAY, size=16, color=ACCENT, fill=True)
                    safe_update(action_container)
                view._update_header_play_count()
                safe_update(view._play_all_btn)
                safe_update(view._shuffle_btn)
            else:
                notify(view._page_ref, t("playlist_detail.notify.download_failed_single", name=track.name), kind="error")
                if action_container is not None:
                    action_container.content = app_icon(PIcons.DOWNLOAD_SIMPLE, size=16, color=TEXT_MUTED)
                    try:
                        action_container.update()
                    except Exception:
                        pass
        finally:
            view._downloading_track_ids.discard(tid)
            if getattr(view, "_native_list", None) is not None:
                from ui.views import playlist_detail_native

                playlist_detail_native.sync_native_state(view, update_ui=True)

    try:
        view._page_ref.run_task(_do_download)
    except Exception:
        if spawn_task(_do_download()) is None:
            view._downloading_track_ids.discard(tid)


def _on_sync_manifest(view, _e=None) -> None:
    """Busca canciones nuevas en la plataforma origen del manifiesto sin duplicar."""
    if not view._is_manifest or view.library_state is None:
        return
    if not hasattr(view.library_state, "sync_imported_manifest"):
        return
    if getattr(view, "_syncing_manifest", False):
        return
    view._syncing_manifest = True
    sync_btn = getattr(view, "_sync_manifest_btn", None)
    if sync_btn is not None:
        sync_btn.disabled = True
        safe_update(sync_btn)
    notify(view._page_ref, t("playlist_detail.notify.syncing_manifest", name=view.summary.name))

    async def _do_sync() -> None:
        try:
            manifest, added, existing_count = await view.library_state.sync_imported_manifest(
                view.summary.id
            )
        except Exception as exc:  # noqa: BLE001
            notify(
                view._page_ref, t("playlist_detail.notify.sync_manifest_error", error=exc),
                kind="error", action=t("library.notify.retry"),
                on_action=lambda _: _on_sync_manifest(view),
            )
            return
        finally:
            view._syncing_manifest = False
            if sync_btn is not None:
                sync_btn.disabled = False
                safe_update(sync_btn)

        changed = added > 0 or len(manifest.tracks) != len(view._tracks)
        _notify_manifest_import_result(
            view._page_ref,
            manifest,
            added=added,
            existing_count=existing_count,
            was_updated=True,
            view=view,
            retry=lambda: _on_sync_manifest(view),
        )
        if changed:
            await view.reload()

    try:
        view._page_ref.run_task(_do_sync)
    except Exception:
        if spawn_task(_do_sync()) is None:
            view._syncing_manifest = False
            if sync_btn is not None:
                sync_btn.disabled = False
                safe_update(sync_btn)
