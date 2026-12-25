"""ui/dialogs/transfer_helpers.py — Helpers compartidos para preflight y destino."""

from __future__ import annotations

import asyncio

import flet as ft

from core.config import EXPORT_DEST_LABEL, get_transfer_concurrency
from engine.match import duration_to_seconds
from core.i18n import t, tn
from core.models import Track, TransferState
from core.state import AppState
from core.transfer import TransferIssue, TransferReport, existing_summary, kind_reason
from ui.components.widgets import _ghost_btn, notify, paper_shadow, safe_update
from ui.dialogs.transfer_report import TransferReportDialog
from ui.theme.fonts import FONT_TEXT
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    BORDER_LIGHT,
    CHIP_BG,
    ERROR_COL,
    RADIUS_SHARP,
    SPACE_2,
    SUCCESS,
    TEXT_MUTED,
)


async def ensure_lib_synced(lib, dest: str) -> None:
    """Sincroniza ``dest`` bajo demanda si ``lib`` no tiene caché de ella.

    Tolerante con stubs de prueba: si ``ensure_synced`` no devuelve un
    awaitable, no hace nada.
    """
    if lib is None or dest not in AppState.PLATFORMS:
        return
    try:
        if lib.get_playlists(dest):
            return
    except Exception:
        return
    fn = getattr(lib, "ensure_synced", None)
    if not callable(fn):
        return
    try:
        result = fn(dest)
    except Exception:
        return
    if asyncio.iscoroutine(result) or isinstance(result, asyncio.Future):
        await result


async def ensure_synced_for_host(host, dest: str) -> None:
    """Igual que :func:`ensure_lib_synced` tomando ``library_state`` del host."""
    await ensure_lib_synced(getattr(host, "library_state", None), dest)


def get_synced_playlists_for(host, dest: str) -> list:
    """Devuelve playlists sincronizadas en Biblioteca para ``dest``."""
    lib = getattr(host, "library_state", None)
    if lib is None or dest not in AppState.PLATFORMS:
        return []
    try:
        return list(lib.get_playlists(dest) or [])
    except Exception:
        return []


async def run_dialog_preflight(host, dest: str) -> tuple[bool, str, bool]:
    """Ejecuta comprobación en vivo de sesión para ``dest``.

    Retorna ``(ok, error_msg, expired)``.
    """
    if dest == EXPORT_DEST_LABEL:
        return True, t("dialogs.transfer_helpers.local_export_no_session"), False
    if dest not in AppState.PLATFORMS:
        return True, "", False
    am = getattr(host, "auth_manager", None)
    if am is None:
        cached = host.state.auth_session_ok.get(dest)
        if cached is False:
            hint = host.state.auth_session_hint.get(dest) or t("dialogs.transfer_helpers.check_settings")
            return False, hint, True
        return True, "", False
    try:
        results = await am.check_sessions([dest])
    except Exception as exc:  # pylint: disable=broad-exception-caught
        host.state.log(f"[ERROR] Preflight de {dest}: {exc}")
        return False, str(exc), False
    if hasattr(am, "ingest_preflight_results"):
        am.ingest_preflight_results(results)
    result = next((r for r in results if getattr(r, "platform", "") == dest), None)
    if result is None:
        return True, "", False
    return (
        bool(result.ok),
        str(getattr(result, "error", "") or ""),
        bool(getattr(result, "expired", False)),
    )


def make_preflight_status_row(host, on_status_change=None):
    """Widget reutilizable de preflight en vivo dentro de diálogos."""
    icon_ctrl = app_icon(PIcons.INFO, size=15, color=TEXT_MUTED)
    status_txt = ft.Text(
        t("dialogs.transfer_helpers.checking_session"),
        size=11,
        color=TEXT_MUTED,
        font_family=FONT_TEXT,
        expand=True,
    )
    state = {"dest": "", "ok": None, "seq": 0}
    config_btn = _ghost_btn(t("dialogs.transfer_helpers.configure"), PIcons.GEAR, lambda _: None, height=30)
    config_btn.visible = False

    async def _run(dest: str) -> bool:
        state["dest"] = dest
        state["seq"] += 1
        seq = state["seq"]
        if dest == EXPORT_DEST_LABEL:
            state["ok"] = True
            icon_ctrl.value = PIcons.CHECK_CIRCLE
            icon_ctrl.color = SUCCESS
            status_txt.value = t("dialogs.transfer_helpers.local_export_banner")
            status_txt.color = SUCCESS
            config_btn.visible = False
            if on_status_change:
                on_status_change(True)
            safe_update(banner)
            return True
        state["ok"] = None
        icon_ctrl.value = PIcons.CLOCK
        icon_ctrl.color = TEXT_MUTED
        status_txt.value = t("dialogs.transfer_helpers.checking_session_dest", dest=dest)
        status_txt.color = TEXT_MUTED
        config_btn.visible = False
        if on_status_change:
            on_status_change(None)
        safe_update(banner)
        ok, err, _expired = await run_dialog_preflight(host, dest)
        if seq != state["seq"]:
            return ok
        state["ok"] = ok
        if ok:
            icon_ctrl.value = PIcons.CHECK_CIRCLE
            icon_ctrl.color = SUCCESS
            status_txt.value = t("dialogs.transfer_helpers.session_active", dest=dest)
            status_txt.color = SUCCESS
            config_btn.visible = False
        else:
            icon_ctrl.value = PIcons.WARNING_CIRCLE
            icon_ctrl.color = ERROR_COL
            detail = f": {err[:90]}" if err else f" ({t('dialogs.transfer_helpers.check_credentials')})"
            status_txt.value = t("dialogs.transfer_helpers.session_invalid", dest=dest, detail=detail)
            status_txt.color = ERROR_COL
            am = getattr(host, "auth_manager", None)
            config_btn.visible = am is not None
            if am is not None:
                config_btn.on_click = lambda _, p=dest: am.open_wizard(p)
        if on_status_change:
            on_status_change(ok)
        safe_update(banner)
        return ok

    recheck_btn = _ghost_btn(
        t("dialogs.transfer_helpers.check"),
        PIcons.ARROWS_CLOCKWISE,
        lambda _: asyncio.create_task(_run(state["dest"])),
        height=30,
    )
    banner = ft.Container(
        bgcolor=CHIP_BG,
        border=ft.Border.all(1, BORDER_LIGHT),
        border_radius=RADIUS_SHARP,
        shadow=paper_shadow(),
        padding=ft.Padding.symmetric(horizontal=10, vertical=8),
        content=ft.Row(
            [icon_ctrl, status_txt, config_btn, recheck_btn],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )
    return banner, state, _run


async def resolve_tracks_for_destination(
    host, dest: str, tracks: list[Track], *, on_progress=None, dropped: list | None = None
) -> list[Track]:
    """Resuelve pistas que no tengan ID en ``dest`` usando el servicio.

    ``on_progress(done, total)``, si se pasa, se invoca tras cada pista:
    resolver cientos de canciones sin ningún avance parecía una transferencia
    colgada que nunca iniciaba. ``dropped``, si se pasa, recibe
    ``(pista, motivo)`` por cada una que no sale: ``not_found``, ``revision``,
    ``error`` o ``repeated``.
    """
    service = getattr(host.state, "service", None)
    sem = asyncio.Semaphore(1 if dest == "Apple Music" else get_transfer_concurrency(dest))
    done_count = 0

    def _drop(tr: Track, kind: str) -> None:
        if dropped is not None:
            dropped.append((tr, kind))

    async def _resolve_one(tr: Track) -> Track | None:
        if tr.platform == dest and tr.id:
            return tr
        if service is None or not hasattr(service, "search_with_fallback"):
            _drop(tr, "error")
            return None
        async with sem:
            try:
                res = await service.search_with_fallback(
                    dest, tr.name, tr.artist,
                    local_duration_s=tr.duration_ms // 1000 if tr.duration_ms else duration_to_seconds(tr.duration),
                    local_duration_ms=tr.duration_ms, local_is_explicit=tr.is_explicit,
                    local_isrc=tr.isrc,
                )
            except Exception as exc:
                host.state.log(f"[WARN] {dest}: {type(exc).__name__}")
                _drop(tr, "error")
                return None
        if res and res.track_id and not res.needs_review and not res.low_confidence:
            return Track(
                id=str(res.track_id),
                name=tr.name,
                artist=tr.artist,
                album=tr.album,
                duration=tr.duration,
                platform=dest,
                duration_ms=tr.duration_ms,
                is_explicit=tr.is_explicit,
                isrc=getattr(res, "isrc", "") or tr.isrc,
                img_url=tr.img_url,
            )
        _drop(tr, "revision" if res and res.track_id else "not_found")
        return None

    async def _tracked(tr: Track) -> Track | None:
        nonlocal done_count
        try:
            return await _resolve_one(tr)
        finally:
            done_count += 1
            if on_progress is not None:
                on_progress(done_count, len(tracks))

    # gather conserva el orden original al mezclar IDs directos y búsquedas.
    results = await asyncio.gather(*(_tracked(tr) for tr in tracks))
    resolved = []
    origins = {}
    for source, item in zip(tracks, results):
        if item is None:
            continue
        origin = (source.platform, source.id)
        if item.id in origins and (not source.id or origins[item.id] != origin):
            _drop(source, "repeated")
            continue
        origins[item.id] = origin
        resolved.append(item)
    return resolved


async def add_tracks_to_existing_destination(
    host, dest: str, playlist_id: str, playlist_name: str, tracks: list[Track]
) -> int:
    """Inserta ``tracks`` en una playlist existente usando el servicio disponible."""
    service = getattr(host.state, "service", None)
    if service is None:
        host._snack(t("dialogs.transfer_helpers.service_unavailable"), error=True)
        return 0
    if not playlist_id:
        host._snack(t("dialogs.transfer_helpers.select_valid_playlist"), error=True)
        return 0
    init_map = {
        "YouTube Music": ("init_youtube", "youtube_auth_error"),
        "Apple Music": ("init_apple", "apple_auth_error"),
        "Spotify": ("init_spotify", "spotify_auth_error"),
    }
    init_pair = init_map.get(dest)
    if init_pair:
        init_name, err_attr = init_pair
        has_sess_fn = getattr(type(service), "has_library_session", None)
        already_ready = bool(
            callable(has_sess_fn)
            and has_sess_fn(service, dest) is True
            and not getattr(service, err_attr, "")
        )
        if not already_ready and callable(getattr(service, init_name, None)):
            try:
                ok_auth = await getattr(service, init_name)()
            except Exception as exc:  # pylint: disable=broad-exception-caught
                host._snack(t("dialogs.transfer_helpers.add_error", error=exc), error=True)
                return 0
            if not ok_auth:
                host._snack(t("dialogs.transfer_helpers.auth_failed", dest=dest), error=True)
                return 0

    state = host.state
    if getattr(state, "transfer_state", TransferState.IDLE) == TransferState.RUNNING:
        host._snack(t("dialogs.transfer_helpers.transfer_busy"), error=True)
        return 0

    def _notify_state() -> None:
        notify_fn = getattr(state, "notify", None)
        if callable(notify_fn):
            try:
                notify_fn()
            except Exception:
                pass

    # Progreso visible desde la resolución: sin esto, resolver cientos de
    # canciones parecía que la transferencia «nunca iniciaba».
    state.transfer_state = TransferState.RUNNING
    state.transfer_total = len(tracks)
    state.transfer_progress = 0
    _notify_state()
    # Cuentas sobre lo que pidió el usuario, no sobre lo que se pudo resolver.
    dropped: list[tuple[Track, str]] = []
    failures: list[tuple[Track, str]] = []

    def _report(added: int, already: int) -> TransferReport:
        issues = [
            TransferIssue(track, kind, kind_reason(kind))
            for track, kind in (*dropped, *failures) if kind != "repeated"
        ]
        return TransferReport(
            started_at="", finished_at="", elapsed_s=0.0, destination=dest,
            status="DONE", title=playlist_name, description="", playlist_id=playlist_id,
            detected=len(tracks), processed=len(tracks), confirmed=added, issues=issues,
            added_to_existing=True, already=already,
            repeated=sum(kind == "repeated" for _, kind in dropped),
        )

    def _announce(report: TransferReport, message: str = "", *, error: bool = False) -> None:
        """Aviso con «Ver detalles» cuando algo quedó sin hacer."""
        message = message or f"«{playlist_name}»: {existing_summary(report)}"
        page = getattr(host, "page", None)
        if page is None:
            host._snack(message, error=True)
            return
        notify(
            page, message, kind="error" if error else "warning",
            action=t("manage.progress.view_details"),
            on_action=lambda _: TransferReportDialog(page, state, report).show(),
        )

    def _finish(added: int, already: int, sent: list[Track] = ()) -> None:
        report = _report(added, already)
        if added == len(sent):
            report.added_tracks = list(sent)
        # Escritura a medias sin saber cuáles: se pide revisar el destino.
        if added < len(sent) and not failures and all(k == "repeated" for _, k in dropped):
            state.log(f"[WARN] {added}/{len(sent)} pistas añadidas a «{playlist_name}» ({dest})")
            host._snack(
                t("dialogs.transfer_helpers.add_incomplete", added=added, total=len(sent),
                  playlist=playlist_name, dest=dest),
                error=True,
            )
            return
        if not report.all_ok:
            state.log(f"[WARN] «{playlist_name}» ({dest}): {existing_summary(report)}")
            _announce(report)
            return
        state.log(f"[SUCCESS] «{playlist_name}» ({dest}): {existing_summary(report)}")
        if not added and already and not report.repeated:
            host._snack(t("dialogs.add_to_playlist.already_in_playlist", playlist=playlist_name))
        elif not already and not report.repeated:
            host._snack(
                tn(
                    "dialogs.transfer_helpers.added_tracks.one",
                    "dialogs.transfer_helpers.added_tracks.other",
                    added,
                    playlist=playlist_name,
                    dest=dest,
                )
            )
        else:
            host._snack(f"«{playlist_name}»: {existing_summary(report)}")

    try:
        def _on_resolve_progress(done: int, _total: int) -> None:
            state.transfer_progress = done
            _notify_state()

        host._snack(
            tn(
                "dialogs.transfer_helpers.preparing_tracks.one",
                "dialogs.transfer_helpers.preparing_tracks.other",
                len(tracks),
                playlist=playlist_name,
            )
        )
        resolved = await resolve_tracks_for_destination(
            host, dest, tracks, on_progress=_on_resolve_progress, dropped=dropped
        )
        if not resolved:
            _announce(_report(0, 0), t("dialogs.transfer_helpers.no_matches", dest=dest), error=True)
            return 0

        # Solo se anexan las que faltan: reinsertar las ya presentes hacía
        # fallar la verificación del diario y bloqueaba reintentos.
        # Cuando hay diario activo, ``append_remote_tracks`` ya hace esta
        # lectura dentro del bloqueo y filtra las presentes sin duplicar GETs.
        to_add = resolved
        already = 0
        journaled = getattr(state, "job_journal", None) is not None
        reader = getattr(service, "read_playlist_ids", None)
        if not journaled and callable(reader):
            try:
                present = {str(i) for i in await reader(dest, playlist_id)}
            except Exception as exc:  # pylint: disable=broad-exception-caught
                state.log(f"[WARN] No se pudo leer «{playlist_name}» ({dest}): {exc}")
                host._snack(t("dialogs.transfer_helpers.read_failed"), error=True)
                return 0
            if present:
                to_add = [tr for tr in resolved if str(tr.id) not in present]
                already = len(resolved) - len(to_add)
                if not to_add:
                    _finish(0, already)
                    return 0

        expected = len(to_add)
        state.transfer_total = expected
        state.transfer_progress = 0
        _notify_state()

        added = 0
        batch_fn = getattr(service, "add_tracks_to_playlist", None)
        if callable(batch_fn):
            try:
                if journaled:
                    batch_fn = state.append_remote_tracks
                added = int(await batch_fn(dest, playlist_id, to_add))
                if journaled:
                    # El diario descarta las ya presentes (comprobadas bajo el
                    # bloqueo) y lanza si la escritura es parcial.
                    already = len(to_add) - added
                    state.transfer_total = added
            except Exception as exc:  # pylint: disable=broad-exception-caught
                state.log(f"[ERROR] add_tracks_to_playlist({dest}): {exc}")
                # Pudo entrar una parte: quedan «sin confirmar», no como fallidas.
                failures.extend((tr, "unverified") for tr in to_add)
                _announce(
                    _report(0, already),
                    t("dialogs.transfer_helpers.add_error", error=exc), error=True,
                )
                return 0
            state.transfer_progress = expected
        elif callable(getattr(service, "add_track", None)):
            for tr in to_add:
                try:
                    ok, _msg = await service.add_track(dest, playlist_id, tr.id)
                    if ok:
                        added += 1
                    else:
                        failures.append((tr, "api_rejected"))
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    state.log(f"[WARN] add_track({tr.name}): {exc}")
                    failures.append((tr, "unverified"))
                state.transfer_progress += 1
                _notify_state()
        else:
            host._snack(t("dialogs.transfer_helpers.add_not_supported"), error=True)
            return 0

        _finish(added, already, [] if journaled and added < len(to_add) else to_add)
        return added
    except Exception as exc:  # pylint: disable=broad-exception-caught
        state.log(f"[ERROR] add_tracks_to_existing_destination({dest}): {exc}")
        host._snack(t("dialogs.transfer_helpers.add_error", error=exc), error=True)
        return 0
    finally:
        state.transfer_state = TransferState.IDLE
        _notify_state()


__all__ = [
    "add_tracks_to_existing_destination",
    "ensure_lib_synced",
    "ensure_synced_for_host",
    "get_synced_playlists_for",
    "make_preflight_status_row",
    "resolve_tracks_for_destination",
    "run_dialog_preflight",
]
