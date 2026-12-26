"""ui/shell/ui_session.py — Sesiones de plataforma desde Gestión: sondeo, asistente y cierre."""

from __future__ import annotations

import asyncio
from typing import Optional

import flet as ft

from core.i18n import t
from core.state import AppState
from ui.theme.icons import PIcons
from ui.theme.tokens import DECOR_LINE, ERROR_COL, SUCCESS, TEXT_MUTED, WARNING


def _open_wizard_for_platform(ui, platform: Optional[str] = None) -> None:
    am = getattr(ui, "_auth_manager", None)
    if am is None:
        ui.state.log(t("manage.auth.log_wizard_unavailable"))
        ui._snack(t("manage.auth.wizard_unavailable"), error=True)
        return
    if platform:
        am.open_wizard(platform)
    else:
        am.open_wizard()


async def _refresh_auth_live(ui, platform: str) -> None:
    am = getattr(ui, "auth_manager", None)
    if not am:
        return
    results = await am.check_sessions([platform])
    am.ingest_preflight_results(results)


async def _on_auth_probe(ui, platform: str) -> None:
    am = getattr(ui, "auth_manager", None)
    if not am:
        return
    ui.state.log(t("manage.auth.log_revalidating", platform=platform))
    ui.page.update()
    results = await am.check_sessions([platform])
    am.ingest_preflight_results(results)
    for r in results:
        if r.platform != platform:
            continue
        if not r.ok:
            ui.state.log(t("manage.auth.log_validation_failed", platform=platform, error=r.error[:400]))
            if r.expired:
                am.open_wizard(platform)
            else:
                ui._snack(t("manage.auth.session_not_confirmed", error=r.error[:180]))
        else:
            ui.state.log(t("manage.auth.log_validated", platform=platform))
            ui._snack(t("manage.auth.session_valid", platform=platform))
        break


def _on_open_wizard(ui, _e: ft.ControlEvent) -> None:
    am = getattr(ui, "auth_manager", None)
    if not am:
        ui.state.log(t("manage.auth.log_wizard_unavailable"))
        return
    am.open_wizard()


def _on_sign_out_click(ui, e: ft.ControlEvent) -> None:
    """Menú rápido para cerrar sesión en una plataforma o en todas desde Gestión."""
    from ui.components.context_menu import ContextMenuAction, show_context_menu

    active = [
        p for p in AppState.PLATFORMS
        if getattr(ui.state, "auth_session_ok", {}).get(p)
    ]
    targets = active or list(AppState.PLATFORMS)
    actions = [
        ContextMenuAction(
            t("manage.sidebar.sign_out_platform", platform=plat),
            icon=PIcons.LOCK,
            danger=True,
            on_click=lambda p=plat: ui._sign_out_platforms([p]),
        )
        for plat in targets
    ]
    if len(targets) > 1:
        actions.append(
            ContextMenuAction(
                t("manage.sidebar.sign_out_all"),
                icon=PIcons.TRASH,
                danger=True,
                on_click=lambda: ui._sign_out_platforms(list(AppState.PLATFORMS)),
            )
        )
    gx, gy = None, None
    pos = getattr(e, "global_position", None)
    if pos is not None:
        gx, gy = getattr(pos, "x", None), getattr(pos, "y", None)
    show_context_menu(ui.page, actions, x=gx, y=gy)


def _sign_out_platforms(ui, platforms: list[str]) -> None:
    """Desconecta y borra credenciales locales de las plataformas indicadas."""
    async def _run() -> None:
        from collections.abc import Mapping
        from services import browser_session, settings_store
        from services.authentication import clear_platform_credentials

        def _clear_sync() -> None:
            for p in platforms:
                clear_platform_credentials(p)
                settings_store.set_platform_signed_out(p, True)
            browser_session.clear_cache()

        await asyncio.to_thread(_clear_sync)
        svc = getattr(ui.state, "service", None)
        clients = getattr(svc, "_clients", None) if svc is not None else None
        lib_state = getattr(ui, "library_state", None)
        for p in platforms:
            if hasattr(ui.state, "auth_session_ok"):
                ui.state.auth_session_ok[p] = False
            if hasattr(ui.state, "auth_session_hint"):
                ui.state.auth_session_hint[p] = ""
            if svc is not None and callable(getattr(svc, "sign_out", None)):
                svc.sign_out(p)
            elif isinstance(clients, Mapping) and p in clients and clients[p] is not None:
                cl = clients[p]
                if callable(getattr(cl, "cleanup", None)):
                    cl.cleanup()
            if lib_state is not None and callable(getattr(lib_state, "clear_platform_snapshot", None)):
                try:
                    lib_state.clear_platform_snapshot(p)
                except Exception:
                    pass
        if len(platforms) == 1:
            ui._snack(t("manage.sidebar.signed_out_one", platform=platforms[0]))
        else:
            ui._snack(t("manage.sidebar.signed_out_all"))
        try:
            ui._refresh_playlist_picker(ui.state.source)
        except Exception:
            pass
        try:
            ui.state.notify()
        except Exception:
            pass

    ui.page.run_task(_run)


def _sync_auth_icons(ui, s) -> bool:
    for plat, ic in (("YouTube Music", ui._auth_yt), ("Apple Music", ui._auth_am), ("Spotify", ui._auth_sp)):
        ok = s.auth_session_ok.get(plat)
        # None = preflight sin ejecutar todavía: gris, no verde.
        col = SUCCESS if ok else (DECOR_LINE if ok is None else ERROR_COL)
        if hasattr(ic, "content") and hasattr(ic.content, "color"):
            ic.content.color = col
        else:
            ic.icon_color = col
        hint = s.auth_session_hint.get(plat) or ""
        base = t("manage.auth.icon_base", platform=plat)
        state_txt = (
            t("manage.auth.state_ok")
            if ok
            else (t("manage.auth.state_unverified") if ok is None else t("manage.auth.state_failed"))
        )
        ic.tooltip = f"{base} \u00b7 {hint}" if hint else f"{base} \u00b7 {state_txt}"
    # El destino se selecciona y valida con preflight en vivo dentro del diálogo
    # de transferencia (Bloques 2.1 y 2.9), sin bloqueo permanente en el sidebar.
    ui._dest_session_warn.visible = False
    ui._dest_session_warn.value = ""
    if s.source in AppState.PLATFORMS:
        src_ok = s.auth_session_ok.get(s.source)
        ui._status_badge.value = (
            t("manage.auth.badge_ok", source=s.source)
            if src_ok is True
            else (
                t("manage.auth.badge_pending", source=s.source)
                if src_ok is None
                else t("manage.auth.badge_no_session", source=s.source)
            )
        )
        ui._status_badge.color = SUCCESS if src_ok is True else (TEXT_MUTED if src_ok is None else WARNING)
    else:
        from ui.shell.sidebar import _source_label

        ui._status_badge.value = t("manage.auth.badge_pending", source=_source_label(s.source))
        ui._status_badge.color = TEXT_MUTED
    ui._select_all_chk.value = s.select_all
    return True
