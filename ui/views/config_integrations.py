"""ui/views/config_integrations.py — Conexiones: cuentas de ListenBrainz y stats.fm."""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

import flet as ft

from core.i18n import t, tn
from services.listening_network import ListeningNetworkError
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_switch,
    app_text,
    app_text_field,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import ACTION_BTN_H, SPACE_2, TEXT_MUTED

_ERRORS = frozenset({"session", "offline", "limited", "waiting", "private", "missing", "invalid", "partial",
                     "busy", "cancelled"})


def _sync(view: Any):
    insights = getattr(getattr(view, "app_state", None), "insights", None)
    return getattr(insights, "sync", None)


def build_accounts(view: Any) -> ft.Control:
    """Filas de ListenBrainz y stats.fm. Su estado se lee fuera del hilo de la UI."""
    view._integrations_host = ft.Column(spacing=SPACE_2, horizontal_alignment=ft.CrossAxisAlignment.STRETCH)
    view._listenbrainz_field = app_text_field(
        label=t("config.integrations.listenbrainz.token"), password=True, can_reveal_password=True, expand=True)
    view._statsfm_field = app_text_field(label=t("config.integrations.statsfm.user"), expand=True)
    view._statsfm_allow = {"stats": True, "flow": True}
    _render(view)
    schedule_load(view)
    return view._integrations_host


def schedule_load(view: Any) -> None:
    if getattr(view, "_integrations_host", None) is not None and _sync(view) is not None:
        view._page_ref.run_task(load, view)


async def load(view: Any) -> None:
    sync = _sync(view)
    if sync is None:
        return
    try:
        view._integrations_status = await asyncio.to_thread(sync.status)
    except Exception:  # pylint: disable=broad-exception-caught
        view._integrations_status = None
        notify(view._page_ref, t("config.integrations.error.generic"), kind="error")
        return
    _render(view)


def _error_text(state: str) -> str:
    return t(f"config.integrations.error.{state if state in _ERRORS else 'generic'}")


async def _operate(view: Any, operation, *args, **kwargs):
    """Ejecuta en un worker, una operación a la vez. Devuelve ``(ok, resultado)``."""
    if getattr(view, "_integrations_busy", False):
        return False, None
    view._integrations_busy = True
    _render(view)
    try:
        return True, await asyncio.to_thread(operation, *args, **kwargs)
    except ListeningNetworkError as exc:
        notify(view._page_ref, _error_text(exc.state), kind="error")
    except Exception:  # pylint: disable=broad-exception-caught
        notify(view._page_ref, t("config.integrations.error.generic"), kind="error")
    finally:
        view._integrations_busy = False
        await load(view)
        _render(view)
    return False, None


def _button(view: Any, label: str, icon: str, action, *, primary: bool = False) -> ft.Control:
    builder = _primary_btn if primary else _ghost_btn
    return builder(t(label), icon, action, height=ACTION_BTN_H, disabled=bool(getattr(view, "_integrations_busy", False)))


def _actions(*buttons: ft.Control) -> ft.Row:
    return ft.Row(list(buttons), wrap=True, spacing=SPACE_2, run_spacing=SPACE_2)


def _render(view: Any) -> None:
    from ui.views.config_sections import cfg_row

    host = view._integrations_host
    status = getattr(view, "_integrations_status", None)
    if status is None:
        host.controls = [app_text(t("config.integrations.loading"), size=11, color=TEXT_MUTED, font_family=FONT_TEXT)]
    else:
        busy = bool(getattr(view, "_integrations_busy", False))
        view._listenbrainz_field.disabled = view._statsfm_field.disabled = busy
        rows = [*_listenbrainz_rows(view, status, cfg_row), *_statsfm_rows(view, status, cfg_row)]
        if busy:
            rows.append(ft.ProgressBar(semantics_label=t("config.integrations.loading")))
        host.controls = rows
    safe_update(host)


# ── ListenBrainz ───────────────────────────────────────────────


def _listenbrainz_rows(view: Any, status: dict, cfg_row) -> list[ft.Control]:
    account = status["listenbrainz"]
    title = t("config.integrations.listenbrainz.title")
    public = t("config.integrations.listenbrainz.public")

    async def connect(_e=None) -> None:
        token = view._listenbrainz_field.value or ""
        if not token.strip():
            return
        ok, username = await _operate(view, _sync(view).connect_listenbrainz, token)
        if not ok:
            return
        view._listenbrainz_field.value = ""
        notify(view._page_ref, t("config.integrations.connected", user=username))
        if not (view._integrations_status or {}).get("recording"):
            _ask_recording(view)

    async def enable(_e=None) -> None:
        if (view._integrations_status or {}).get("recording"):
            await _operate(view, _sync(view).enable_sending)
        else:
            _ask_recording(view)

    async def disconnect(_e=None) -> None:
        await _operate(view, _sync(view).disconnect_listenbrainz)

    if account is None:
        view._listenbrainz_field.on_submit = connect
        form = ft.Row([view._listenbrainz_field,
                       _button(view, "config.integrations.connect", PIcons.LINK, connect, primary=True)],
                      spacing=SPACE_2)
        desc = f"{t('config.integrations.listenbrainz.desc')} {public}"
        return [cfg_row(title, desc, form, stacked=True)]
    state = "sending_on" if account["sending"] else "sending_off" if status["recording"] else "recording_off"
    desc = f"{t('config.integrations.connected', user=account['username'])} · " \
           f"{t(f'config.integrations.listenbrainz.{state}')} {public}"
    buttons = [] if account["sending"] else [
        _button(view, "config.integrations.listenbrainz.enable", PIcons.PLAY, enable, primary=True)]
    buttons.append(_button(view, "config.integrations.disconnect", PIcons.X, disconnect))
    return [cfg_row(title, desc, _actions(*buttons), stacked=True)]


def _ask_recording(view: Any) -> None:
    """El envío necesita el registro local: solo se activa si el usuario lo confirma."""

    async def later(_e) -> None:
        close_dialog(view._page_ref, dialog)

    async def accept(_e) -> None:
        close_dialog(view._page_ref, dialog)

        def activate() -> None:
            insights = getattr(getattr(view, "app_state", None), "insights", None)
            if insights is not None:
                insights.set_recording(True)
            _sync(view).enable_sending()

        await _operate(view, activate)

    dialog = app_dialog(
        t("config.integrations.listenbrainz.consent_title"),
        app_text(t("config.integrations.listenbrainz.consent_message"), color=TEXT_MUTED, font_family=FONT_TEXT),
        [dialog_action(t("config.integrations.listenbrainz.later"), later, "muted"),
         dialog_action(t("config.integrations.listenbrainz.consent_accept"), accept)],
        icon=PIcons.INFO, page=view._page_ref,
    )
    show_dialog(view._page_ref, dialog)


# ── stats.fm ───────────────────────────────────────────────────


async def _refresh_statsfm(view: Any) -> None:
    ok, result = await _operate(view, _sync(view).refresh_statsfm)
    if ok:
        added, skipped = result
        notify(view._page_ref, t("config.integrations.statsfm.done", added=added, skipped=skipped))


def _statsfm_rows(view: Any, status: dict, cfg_row) -> list[ft.Control]:
    account = status["statsfm"]
    title = t("config.integrations.statsfm.title")
    busy = bool(getattr(view, "_integrations_busy", False))

    async def connect(_e=None) -> None:
        text = view._statsfm_field.value or ""
        if not text.strip():
            return
        ok, _username = await _operate(view, _sync(view).connect_statsfm, text, **view._statsfm_allow)
        if ok:
            view._statsfm_field.value = ""
            await _refresh_statsfm(view)

    async def refresh(_e=None) -> None:
        await _refresh_statsfm(view)

    async def disconnect(_e=None) -> None:
        if not busy:
            _ask_disconnect_statsfm(view)

    def permission(key: str) -> ft.Control:
        async def change(event) -> None:
            value = bool(event.control.value)
            if account is None:
                view._statsfm_allow[key] = value
                return
            flags = {"stats": account["stats"], "flow": account["flow"], key: value}
            await _operate(view, _sync(view).set_statsfm_permissions, **flags)

        current = view._statsfm_allow[key] if account is None else account[key]
        return cfg_row(t(f"config.integrations.statsfm.allow_{key}"), "",
                       app_switch(value=current, on_change=change, disabled=busy))

    if account is None:
        view._statsfm_field.on_submit = connect
        form = ft.Row([view._statsfm_field,
                       _button(view, "config.integrations.connect", PIcons.LINK, connect, primary=True)],
                      spacing=SPACE_2)
        head = cfg_row(title, t("config.integrations.statsfm.desc"), form, stacked=True)
        return [head, permission("stats"), permission("flow")]
    updated = account["updated"]
    when = (t("config.integrations.statsfm.updated",
              date=datetime.fromtimestamp(updated).strftime("%Y-%m-%d %H:%M"))
            if updated else t("config.integrations.statsfm.never"))
    listens = tn("config.integrations.statsfm.count_one", "config.integrations.statsfm.count_other", account["count"])
    desc = f"{t('config.integrations.connected', user=account['username'])} · {listens} · {when}"
    actions = _actions(
        _button(view, "config.integrations.statsfm.refresh", PIcons.ARROWS_CLOCKWISE, refresh, primary=True),
        _button(view, "config.integrations.disconnect", PIcons.X, disconnect),
    )
    return [cfg_row(title, desc, actions, stacked=True), permission("stats"), permission("flow")]


def _ask_disconnect_statsfm(view: Any) -> None:
    async def cancel(_e) -> None:
        close_dialog(view._page_ref, dialog)

    def choose(delete_data: bool):
        async def run(_e) -> None:
            close_dialog(view._page_ref, dialog)
            await _operate(view, _sync(view).disconnect_statsfm, delete_data=delete_data)

        return run

    dialog = app_dialog(
        t("config.integrations.statsfm.disconnect_title"),
        app_text(t("config.integrations.statsfm.disconnect_message"), color=TEXT_MUTED, font_family=FONT_TEXT),
        [dialog_action(t("dialogs.common.cancel"), cancel, "muted"),
         dialog_action(t("config.integrations.statsfm.keep"), choose(False)),
         dialog_action(t("config.integrations.statsfm.delete"), choose(True), "danger")],
        icon=PIcons.TRASH, page=view._page_ref,
    )
    show_dialog(view._page_ref, dialog)
