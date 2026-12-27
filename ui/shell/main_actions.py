"""ui/shell/main_actions.py — Controlador de acciones de carga, descarga, transferencia y búsqueda."""

from __future__ import annotations

import asyncio
import datetime as _dt
import os

import flet as ft

from core.i18n import t, tn
from core.models import Track, TransferState
from core.state import AppState
from engine.parsers import build_local_tracks, parse_local_playlist_with_paths, read_playlist_text
from ui.components.widgets import (
    show_dialog,
    app_dialog,
    app_text_field,
    dialog_action,
    safe_update,
)
from ui.dialogs.export_dialog import open_export_dialog
from ui.dialogs.merge_dialog import open_merge_dialog
from ui.dialogs.transfer_dialog import open_transfer_dialog
from ui.dialogs.transfer_helpers import (
    add_tracks_to_existing_destination,
    get_synced_playlists_for,
    resolve_tracks_for_destination,
    run_dialog_preflight,
)
from ui.theme.fonts import FONT_HEADLINE
from ui.theme.icons import PIcons
from ui.theme.tokens import FS_META, SPACE_2, SPACE_3, TEXT_MUTED


class ActionsController:
    """Acciones del usuario para ``PlaylistManagerUI``."""

    def __init__(self, ui) -> None:
        self._ui = ui

    def _playlist_download_context(self, tracks: list) -> dict[str, str]:
        from services import settings_store

        ui = self._ui
        platforms = {getattr(t, "platform", "") for t in tracks if getattr(t, "platform", "")}
        if len(platforms) == 1:
            platform = next(iter(platforms))
        elif getattr(ui.state, "source", "") not in ("", "Archivo Local", "Pegar Texto"):
            platform = str(ui.state.source)
        else:
            platform = ""
        return {
            "destination_dir": settings_store.get_download_dir(),
            "playlist_name": ui.state.playlist_name or "",
            "platform": platform,
        }

    def _on_row_download(self, track_id: str) -> None:
        ui = self._ui
        was_running = getattr(ui.state, "download_state", None) == TransferState.RUNNING
        target = next((t for t in ui.state.tracks if t.id == track_id), None)
        if target is None:
            target = next((t for t in ui.state.source_tracks if t.id == track_id), None)
        if target is None:
            return
        ui._auto_play_download_ids.add(target.id)
        try:
            ui.state.download_tracks(
                [target],
                **self._playlist_download_context([target]),
            )
            ui._snack(
                t("manage.actions.download_queued", artist=target.artist, name=target.name)
                if was_running
                else t("manage.actions.downloading_single", artist=target.artist, name=target.name)
            )
        except Exception as exc:  # noqa: BLE001
            ui._auto_play_download_ids.discard(target.id)
            ui._snack(t("manage.actions.download_start_error", error=exc), error=True)

    def _on_batch_download(self) -> None:
        """Descarga o encola en lote las pistas seleccionadas que no sean archivos locales."""
        ui = self._ui
        was_running = getattr(ui.state, "download_state", None) == TransferState.RUNNING
        selected = [t for t in ui.state.tracks if t.selected]
        if not selected:
            ui._snack(t("manage.actions.select_at_least_one_song"), error=True)
            return
        to_download = [t for t in selected if not getattr(t, "source_path", "")]
        if not to_download:
            ui._snack(t("manage.actions.selected_already_local"), error=True)
            return
        try:
            ui.state.download_tracks(
                to_download,
                **self._playlist_download_context(to_download),
            )
            ui._snack(
                tn("manage.actions.batch_queued_one", "manage.actions.batch_queued_other", len(to_download))
                if was_running
                else tn("manage.actions.batch_downloading_one", "manage.actions.batch_downloading_other", len(to_download))
            )
        except Exception as exc:  # noqa: BLE001
            ui._snack(t("manage.actions.download_start_error", error=exc), error=True)

    def _on_load(self, _) -> None:
        ui = self._ui
        src = ui.state.source
        if src == "Archivo Local":
            asyncio.create_task(ui._do_local_pick())
        elif src == "Pegar Texto":
            ui._open_paste_dialog()
        else:
            asyncio.create_task(ui._do_cloud_load())

    async def _do_cloud_load(self, _=None) -> None:
        ui = self._ui
        pid = ""
        if not ui._url_mode:
            pid = str(ui._playlist_pick.value or "")
        if not pid:
            pid = (ui._id_field.value or "").strip()
        if not pid:
            ui._snack(t("manage.actions.choose_playlist_or_id"))
            return
        ui._completion_snack_shown = False
        await ui.state.load_playlist(pid)

    def _on_clear_id(self, _) -> None:
        """Limpia solo el campo de ID pegado."""
        ui = self._ui
        ui._id_field.value = ""
        ui._id_clear_btn.visible = False
        ui._id_field.update()

    def _on_clear_session(self, _) -> None:
        """Limpia el ID, la lista cargada y el estado de transferencia."""
        ui = self._ui
        ui._id_field.value = ""
        ui._id_clear_btn.visible = False
        ui._search_field.value = ""
        ui.state.reset_session()
        ui._snack(t("manage.actions.session_cleared"))

    def _export_library_list(self, name: str, tracks: list) -> None:
        """Exporta a TXT, CSV, M3U… una lista de Biblioteca con el diálogo de Gestión."""
        self._ui.page.run_task(self._run_library_export, name, list(tracks))

    async def _run_library_export(self, name: str, tracks: list) -> None:
        await open_export_dialog(self._ui, custom_tracks=tracks, playlist_name=name)

    def _open_folder_in_gestion(self, name: str, tracks: list, *, platform: str = "") -> None:
        """Carga una carpeta o playlist de Biblioteca en Gestión."""
        ui = self._ui
        if not tracks:
            ui._snack(t("manage.actions.folder_empty"), error=True)
            return
        ui._completion_snack_shown = False
        ui._pm_cleared_for_load = True
        ui._telemetry.clear_postmortem()
        ui.state.load_local_tracks(list(tracks), playlist_name=name or t("manage.actions.local_playlist_default"))
        src = platform if platform in AppState.PLATFORMS else "Archivo Local"
        ui.state.set_source(src)
        if hasattr(ui, "_set_source_display"):
            ui._set_source_display(src)
        else:
            ui._src_dd.value = src
        ui._select_module(0)
        ui._snack(tn("manage.actions.folder_loaded_one", "manage.actions.folder_loaded_other", len(tracks), name=name))

    def _open_paste_dialog(self) -> None:
        ui = self._ui
        ui._paste_field.value = ""

        def _on_order_change(e):
            try:
                val = (
                    list(e.control.selected)[0]
                    if hasattr(e.control, "selected") and e.control.selected
                    else e.control.value
                )
            except Exception:
                val = getattr(e.control, "value", "artist-title")
            if val in ("artist-title", "title-artist"):
                ui.state.local_parse_order = val

        order_seg = ui._make_order_segmented(ui.state.local_parse_order, on_change=_on_order_change)

        def _close_paste():
            ui._close_dlg(paste_dlg)

        def _process(_):
            text = ui._paste_field.value or ""
            _close_paste()
            if not text.strip():
                ui._snack(t("manage.actions.paste_empty"), error=True)
                return
            default_ts = _dt.datetime.now().strftime("%H:%M")
            ui._ask_playlist_name_then_ingest(
                text=text,
                filename="",
                suggested_name=f"Local_Import_{default_ts}",
            )

        paste_dlg = app_dialog(
            t("manage.paste.title"),
            ft.Column(
                [
                    ft.Container(content=ui._paste_field, width=480, height=220),
                    ft.Row(
                        [
                            ft.Text(t("manage.paste.order_label"), size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE),
                            order_seg,
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Text(
                        t("manage.paste.order_hint"),
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=FONT_HEADLINE,
                    ),
                ],
                spacing=SPACE_3,
                tight=True,
            ),
            [
                dialog_action(t("manage.paste.process_btn"), _process, kind="primary", icon=PIcons.PLAY),
                dialog_action(t("manage.common.cancel"), lambda _: _close_paste(), kind="muted"),
            ],
            width=520,
        )
        show_dialog(ui.page, paste_dlg)

    def _ask_playlist_name_then_ingest(self, text: str, filename: str, suggested_name: str) -> None:
        ui = self._ui
        name_field = app_text_field(
            value=suggested_name,
            hint_text=t("manage.paste.name_hint", name=suggested_name),
            label=t("manage.paste.name_label"),
            autofocus=True,
            on_submit=lambda _: _confirm(None),
        )

        def _on_order_change2(e):
            try:
                val = (
                    list(e.control.selected)[0]
                    if hasattr(e.control, "selected") and e.control.selected
                    else e.control.value
                )
            except Exception:
                val = getattr(e.control, "value", "artist-title")
            if val in ("artist-title", "title-artist"):
                ui.state.local_parse_order = val

        order_seg2 = ui._make_order_segmented(ui.state.local_parse_order, on_change=_on_order_change2)

        def _close():
            ui._close_dlg(name_dlg)

        def _confirm(_):
            raw = (name_field.value or "").strip()
            final_name = (
                raw
                if raw
                else (suggested_name or f"Local_Import_{_dt.datetime.now().strftime('%H:%M')}")
            )
            _close()
            ui._ingest_text(text, label=final_name, filename=filename)

        name_dlg = app_dialog(
            t("manage.paste.name_dialog_title"),
            ft.Column(
                [
                    ft.Text(
                        t("manage.paste.name_dialog_desc"),
                        size=11,
                        color=TEXT_MUTED,
                        font_family=FONT_HEADLINE,
                    ),
                    name_field,
                    ft.Row(
                        [
                            ft.Text(t("manage.paste.order_label"), size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE),
                            order_seg2,
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Text(
                        t("manage.paste.confirm_order_hint"),
                        size=FS_META,
                        color=TEXT_MUTED,
                        font_family=FONT_HEADLINE,
                    ),
                ],
                spacing=SPACE_3,
                tight=True,
            ),
            [
                dialog_action(t("manage.paste.import_btn"), _confirm, kind="primary", icon=PIcons.CHECK),
                dialog_action(t("manage.common.cancel"), lambda _: _close(), kind="muted"),
            ],
            width=460,
            icon=PIcons.PENCIL_SIMPLE,
        )

        show_dialog(ui.page, name_dlg)

    async def _do_local_pick(self) -> None:
        ui = self._ui
        files = await ui._file_picker.pick_files(
            dialog_title=t("manage.actions.pick_playlist_title"),
            allowed_extensions=[
                "txt", "csv", "m3u", "m3u8", "pls", "wpl", "xspf", "xml",
                "mp3", "flac", "aac", "ogg", "wav", "m4a", "wma", "opus", "aiff", "aif",
            ],
        )
        if not files:
            return
        f = files[0]
        if not f.path:
            ui._snack(t("manage.actions.read_file_error", error=t("manage.actions.read_file_missing_path")), error=True)
            return
        if os.path.splitext(f.name)[1].lower() in {
            ".mp3", ".flac", ".aac", ".ogg", ".wav", ".m4a", ".wma", ".opus", ".aiff", ".aif",
        }:
            await self._ingest_audio_file_async(
                f.path, os.path.splitext(os.path.basename(f.name))[0]
            )
            return

        try:
            text = await asyncio.to_thread(read_playlist_text, f.path)
        except OSError as exc:
            ui.state.log(t("manage.actions.log_read_error", name=f.name, error=exc))
            ui._snack(t("manage.actions.read_file_error", error=exc), error=True)
            return
        base_name = os.path.splitext(os.path.basename(f.name))[0] or t("manage.actions.local_playlist_default")
        ui._ask_playlist_name_then_ingest(text=text, filename=f.path, suggested_name=base_name)

    def _apply_ingested_tracks(self, tracks: list[Track], label: str) -> None:
        ui = self._ui
        name = label.strip() if label and label.strip() else t("manage.actions.local_playlist_default")
        ui._completion_snack_shown = False
        ui._pm_cleared_for_load = True
        ui._telemetry.clear_postmortem()
        ui.state.load_local_tracks(tracks, playlist_name=name)
        covers = getattr(ui, "import_covers", None)
        if covers is not None and tracks and ui.state.tracks[:1] == tracks[:1]:
            covers.start_for_loaded(ui.state, tracks)
        ui._snack(tn("manage.actions.imported_one", "manage.actions.imported_other", len(tracks), name=name))
        ui.state.log(t("manage.actions.log_ingest_complete", count=len(tracks), label=label))

    async def _ingest_text_async(self, text: str, label: str = "", filename: str = "") -> None:
        ui = self._ui
        order = ui.state.local_parse_order

        def _parse_and_build():
            pairs = parse_local_playlist_with_paths(
                text,
                filename=filename or label,
                order=order,
            )
            if not pairs:
                return None
            return build_local_tracks(pairs)

        try:
            tracks = await asyncio.to_thread(_parse_and_build)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            ui.state.log(t("manage.actions.log_parser_error", error=exc))
            ui._snack(t("manage.actions.parser_error", error=exc), error=True)
            return
        if not tracks:
            ui.state.log(t("manage.actions.log_no_tracks_found", label=label or t("manage.actions.text_fallback")))
            ui._snack(t("manage.actions.no_tracks_in_file"), error=True)
            return
        self._apply_ingested_tracks(tracks, label)

    def _ingest_text(self, text: str, label: str = "", filename: str = "") -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            loop.create_task(self._ingest_text_async(text, label=label, filename=filename))
            return
        ui = self._ui
        try:
            pairs = parse_local_playlist_with_paths(
                text,
                filename=filename or label,
                order=ui.state.local_parse_order,
            )
        except Exception as exc:  # pylint: disable=broad-exception-caught
            ui.state.log(t("manage.actions.log_parser_error", error=exc))
            ui._snack(t("manage.actions.parser_error", error=exc), error=True)
            return
        if not pairs:
            ui.state.log(t("manage.actions.log_no_tracks_found", label=label or t("manage.actions.text_fallback")))
            ui._snack(t("manage.actions.no_tracks_in_file"), error=True)
            return
        tracks = build_local_tracks(pairs)
        self._apply_ingested_tracks(tracks, label)

    def _apply_ingested_audio(self, tracks: list[Track], path: str, label: str) -> None:
        ui = self._ui
        if not tracks:
            ui._snack(t("manage.actions.audio_meta_empty"), error=True)
            return
        name = label.strip() or t("manage.actions.audio_file_default")
        ui._completion_snack_shown = False
        ui._pm_cleared_for_load = True
        ui._telemetry.clear_postmortem()
        ui.state.load_local_tracks(tracks, playlist_name=name)
        ui._snack(t("manage.actions.audio_imported", name=name))
        ui.state.log(t("manage.actions.log_audio_imported", path=path))

    async def _ingest_audio_file_async(self, path: str, label: str) -> None:
        """Importa un archivo de audio leyendo sus tags fuera del hilo de UI."""
        ui = self._ui
        try:
            tracks = await asyncio.to_thread(
                build_local_tracks, [("", os.path.basename(path), path)]
            )
        except Exception as exc:
            ui.state.log(t("manage.actions.log_audio_meta_error", error=exc))
            ui._snack(t("manage.actions.audio_meta_error", error=exc), error=True)
            return
        self._apply_ingested_audio(tracks, path, label)

    def _ingest_audio_file(self, path: str, label: str) -> None:
        """Importa un archivo de audio leyendo sus tags con Mutagen."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            loop.create_task(self._ingest_audio_file_async(path, label))
            return
        ui = self._ui
        try:
            tracks = build_local_tracks([("", os.path.basename(path), path)])
        except Exception as exc:
            ui.state.log(t("manage.actions.log_audio_meta_error", error=exc))
            ui._snack(t("manage.actions.audio_meta_error", error=exc), error=True)
            return
        self._apply_ingested_audio(tracks, path, label)

    def _get_synced_playlists_for(self, dest: str) -> list:
        """Devuelve playlists sincronizadas en Biblioteca para ``dest``."""
        return get_synced_playlists_for(self._ui, dest)

    async def _run_dialog_preflight(self, dest: str) -> tuple[bool, str, bool]:
        """Ejecuta comprobación en vivo de sesión para ``dest``."""
        return await run_dialog_preflight(self._ui, dest)

    async def _resolve_tracks_for_destination(
        self, dest: str, tracks: list[Track]
    ) -> list[Track]:
        """Resuelve pistas que no tengan ID en ``dest`` usando el servicio."""
        return await resolve_tracks_for_destination(self._ui, dest, tracks)

    async def _add_tracks_to_existing_destination(
        self, dest: str, playlist_id: str, playlist_name: str, tracks: list[Track]
    ) -> int:
        """Inserta ``tracks`` en una playlist existente usando el servicio disponible."""
        return await add_tracks_to_existing_destination(
            self._ui, dest, playlist_id, playlist_name, tracks
        )

    async def _open_transfer_dialog(self, *, has_divisions: bool = False) -> None:
        """Abre el diálogo de transferencia delegando a ``ui.dialogs.transfer_dialog``."""
        await open_transfer_dialog(self._ui, has_divisions=has_divisions)

    async def _ensure_destination_session(self) -> bool:
        """Preflight del destino antes de transferir."""
        ui = self._ui
        dest = ui.state.destination
        if dest not in AppState.PLATFORMS:
            return True
        am = getattr(ui, "auth_manager", None)
        if am is None:
            return True
        ui._snack(t("manage.actions.checking_session", dest=dest))
        ok, err, expired = await ui._run_dialog_preflight(dest)
        if ok:
            return True
        ui.state.log(t("manage.actions.log_transfer_blocked", dest=dest))
        ui._snack(
            t("manage.actions.invalid_session", dest=dest, error=err or t("manage.actions.check_config_hint")),
            error=True,
        )
        if expired and hasattr(am, "open_wizard"):
            am.open_wizard(dest)
        return False

    @staticmethod
    def _safe_ctrl_update(ctrl) -> None:
        safe_update(ctrl)

    async def _on_transfer(self, _=None) -> None:
        """Abre el diálogo unificado de destino + preflight en vivo (2.1 & 2.9)."""
        ui = self._ui
        if not ui.state.tracks:
            ui._snack(t("manage.actions.load_playlist_first"), error=True)
            return
        has_divisions = bool(getattr(ui.state, "segments", {}))
        if has_divisions:
            ui._report_dialog_shown = True
            sel_divs = (
                ui.state.active_segment_keys
                if ui.state.active_segment_keys is not None
                else set(ui.state.segments.keys())
            )
            if not sel_divs:
                ui._snack(t("manage.actions.select_division"), error=True)
                return
        elif ui.state.selected_count == 0:
            ui._snack(t("manage.actions.select_at_least_one_song"), error=True)
            return
        await ui._open_transfer_dialog(has_divisions=has_divisions)

    async def _open_add_to_playlist_dialog(self, tracks: list[Track] | None = None) -> None:
        """Abre el diálogo unificado «Añadir a playlist…» (o Exportar si no hay pistas puntuales)."""
        if tracks:
            from ui.dialogs.add_to_playlist_dialog import show_add_to_playlist_dialog

            show_add_to_playlist_dialog(
                self._ui.page,
                list(tracks),
                app_state=self._ui.state,
                library_state=getattr(self._ui, "library_state", None),
            )
            return
        await self._ui._open_export_dialog(initial_mode="playlist", custom_tracks=tracks)

    async def _open_export_dialog(
        self,
        *,
        initial_mode: str = "file",
        custom_tracks: list[Track] | None = None,
    ) -> None:
        """Diálogo de exportación local o inserción en una playlist destino (2.4/2.5)."""
        await open_export_dialog(
            self._ui,
            initial_mode=initial_mode,
            custom_tracks=custom_tracks,
        )

    def _open_merge_dialog(self) -> None:
        """Diálogo de fusión de playlists locales/remotas con deduplicación (2.2)."""
        open_merge_dialog(self._ui)

    async def _on_search_change(self, e: ft.ControlEvent) -> None:
        ui = self._ui
        if ui._search_task and not ui._search_task.done():
            ui._search_task.cancel()
        query = e.control.value
        ui._search_task = asyncio.create_task(self._do_search(query))

    async def _do_search(self, query: str) -> None:
        await asyncio.sleep(0.30)
        self._ui.state.apply_search(query)
