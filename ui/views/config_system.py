"""ui/views/config_system.py — Sistema: inicio automático, dependencias, actualizaciones y diagnóstico."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any

import flet as ft

from core.config import APP_VERSION, REPO_URL
from core.i18n import t
from services import desktop_integration, settings_store

if TYPE_CHECKING:
    from services import update_flow
from services.authentication import CONFIG_DIR
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    open_external,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    FS_BODY,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

_logger = logging.getLogger(__name__)


async def _on_reset_settings(view, e=None) -> None:
    confirmed = await view._ask_confirm(
        t("config.data.reset.confirm_title"),
        t("config.data.reset.confirm_message"),
        confirm_label=t("config.data.reset.confirm_btn"),
    )
    if not confirmed:
        return
    # El registro vuelve a estar apagado: detiene la captura y revoca los envíos. Las cuentas se conservan.
    insights = getattr(getattr(view, "app_state", None), "insights", None)
    if insights is not None:
        try:
            await asyncio.to_thread(insights.set_recording, False)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            _logger.warning("No se pudo detener el registro (%s)", type(exc).__name__)
    await asyncio.to_thread(settings_store.reset_settings)
    if view.player_bar is not None:
        view.player_bar.set_discord_presence(settings_store.get_discord_presence())
    view._rebuild_active_section()
    safe_update(view)
    view._schedule_probe()
    notify(view._page_ref, t("config.data.reset.notify_done"))
    view._changed()


def _on_show_welcome(view, e=None) -> None:
    if view._on_welcome is not None:
        view._on_welcome()


def _on_show_whats_new(view, e=None) -> None:
    from ui.dialogs.whats_new_dialog import open_whats_new_dialog

    open_whats_new_dialog(
        view._page_ref,
        version=APP_VERSION,
        last_seen_version=settings_store.get_last_seen_whats_new_version(),
    )


def _on_show_legal_notice(view, e=None) -> None:
    sections = [
        (
            t("config.about.legal.section_use_title"),
            t("config.about.legal.section_use_body"),
        ),
        (
            t("config.about.legal.section_local_data_title"),
            t("config.about.legal.section_local_data_body"),
        ),
        (
            t("config.about.legal.section_external_title"),
            t("config.about.legal.section_external_body"),
        ),
        (
            t("config.about.legal.section_feedback_title"),
            t("config.about.legal.section_feedback_body"),
        ),
    ]
    try:
        license_text = (Path(__file__).resolve().parents[2] / "LICENSE").read_text(encoding="utf-8")
    except OSError:
        license_text = ""
    if license_text:
        sections.append((t("config.about.legal.section_license_title"), license_text.strip()))

    body = ft.Column(
        controls=[
            ft.Column(
                controls=[
                    app_text(title, size=FS_BODY, font_family=FONT_HEADLINE),
                    app_text(description, size=FS_BODY, color=TEXT_MUTED, selectable=True),
                ],
                spacing=SPACE_1,
            )
            for title, description in sections
        ],
        spacing=SPACE_3,
        tight=True,
    )
    actions = [dialog_action(t("config.dialog.close"), lambda _: close_dialog(view._page_ref, dlg))]
    if not license_text:
        actions.insert(0, dialog_action(
            t("config.about.legal.btn_view_license"),
            lambda _: open_external(view._page_ref, f"{REPO_URL}/blob/main/LICENSE"),
            kind="muted",
        ))
    dlg = app_dialog(t("config.about.legal.dialog_title"), body, actions, width=520)
    dlg.scrollable = True
    show_dialog(view._page_ref, dlg)


def _on_open_feedback(view, e=None) -> None:
    if view._on_feedback is not None:
        view._on_feedback()
        return
    from ui.dialogs.feedback_dialog import open_feedback_dialog

    open_feedback_dialog(view._page_ref)


async def _on_copy_diagnostics(view, e=None) -> None:
    from ui.dialogs.feedback_dialog import _ensure_clipboard

    try:
        pb = view._player_bar
        audio_obj = getattr(pb, "audio", None) if pb is not None else None
        audio_backend = type(audio_obj).__name__ if audio_obj is not None else ""
        app_state = getattr(pb, "app_state", None) if pb is not None else None
        log_lines = list(getattr(app_state, "log_lines", ()) or ())
        android_diag: dict[str, Any] | None = None
        diag_fn = getattr(pb, "get_android_diagnostics", None) if pb is not None else None
        if callable(diag_fn):
            try:
                android_diag = await diag_fn()
            except Exception:
                android_diag = None
        text = await asyncio.to_thread(
            view._build_diagnostics_text,
            log_lines=log_lines,
            audio_backend=audio_backend,
            android_diag=android_diag,
        )
        clip = _ensure_clipboard(view._page_ref)
        await clip.set(text)
        notify(view._page_ref, t("config.about.diagnostics.copied"))
    except Exception:
        notify(view._page_ref, t("config.about.diagnostics.copy_failed"), kind="error")


def _on_open_data_dir(view, e=None) -> None:
    from engine.download_paths import open_in_file_manager
    from services.authentication import ensure_config_dir

    ensure_config_dir()
    open_in_file_manager(str(CONFIG_DIR))


async def _on_autostart_change(view, e) -> None:
    enabled = bool(getattr(e.control, "value", False))
    ok, err = await asyncio.to_thread(desktop_integration.set_autostart_enabled, enabled)
    if not ok:
        e.control.value = not enabled
        safe_update(e.control)
        notify(
            view._page_ref,
            t("config.playback.system.autostart_error", error=err or "error"),
            kind="error",
        )
        return
    notify(
        view._page_ref,
        t("config.playback.system.autostart_on" if enabled else "config.playback.system.autostart_off"),
    )


async def _on_background_sync_change(view, e) -> None:
    enabled = bool(getattr(e.control, "value", False))
    ok, err = await asyncio.to_thread(
        desktop_integration.set_autostart_enabled, enabled, background=True,
    )
    if not ok:
        e.control.value = not enabled
        safe_update(e.control)
        notify(
            view._page_ref,
            t("config.playback.system.autostart_error", error=err or "error"),
            kind="error",
        )
        return
    settings_store.set_background_sync(enabled)
    notify(
        view._page_ref,
        t("config.playback.system.background_sync_on" if enabled
          else "config.playback.system.background_sync_off"),
    )


async def _on_install_shortcut(view, e=None) -> None:
    ok, msg = await asyncio.to_thread(desktop_integration.install_shortcut)
    notify(view._page_ref, msg, kind="info" if ok else "error")
    env, st = await asyncio.to_thread(
        lambda: (desktop_integration.get_runtime_environment(), desktop_integration.get_shortcut_status())
    )
    view._apply_shortcut_ui(env, st)
    safe_update(view)


async def _on_remove_shortcut(view, e=None) -> None:
    ok, msg = await asyncio.to_thread(desktop_integration.remove_shortcut)
    notify(view._page_ref, msg, kind="info" if ok else "error")
    env, st = await asyncio.to_thread(
        lambda: (desktop_integration.get_runtime_environment(), desktop_integration.get_shortcut_status())
    )
    view._apply_shortcut_ui(env, st)
    safe_update(view)


def _apply_deps_ui(view, deps: list[Any]) -> None:
    from ui.mobile import is_android

    if is_android(view._page_ref) or view._deps_status_text is None:
        return
    from services.ffmpeg_installer import can_auto_install_ffmpeg

    parts = [
        f"{d.name}: {t('config.about.deps_available') if d.available else t('config.about.deps_missing')}"
        for d in deps
    ]
    ffmpeg_missing = any(d.name == "FFmpeg" and not d.available for d in deps)
    missing_req = any(d.required and not d.available for d in deps)
    view._deps_status_text.value = " · ".join(parts)
    view._deps_status_text.color = WARNING if missing_req else TEXT_MUTED
    if view._deps_install_btn is not None:
        view._deps_install_btn.visible = ffmpeg_missing and can_auto_install_ffmpeg()


def _on_install_ffmpeg(view, _e=None) -> None:
    if view._installing_ffmpeg:
        return
    view._installing_ffmpeg = True
    if view._deps_install_btn is not None:
        view._deps_install_btn.disabled = True
    if view._deps_status_text is not None:
        view._deps_status_text.value = t("config.about.deps_installing_ffmpeg")
        view._deps_status_text.color = TEXT_MUTED
    safe_update(view)

    async def _run() -> None:
        from engine.download_paths import check_external_dependencies
        from services.ffmpeg_installer import install_ffmpeg

        last_pct = [-1]

        def _prog(done: int, total: int) -> None:
            if total <= 0 or view._deps_status_text is None:
                return
            pct = min(100, int(done * 100 / total))
            if pct - last_pct[0] >= 5 or pct == 100:
                last_pct[0] = pct
                view._deps_status_text.value = t("config.about.deps_install_ffmpeg_progress", pct=pct)
                safe_update(view._deps_status_text)

        res = await install_ffmpeg(on_progress=_prog)
        view._installing_ffmpeg = False
        if view._deps_install_btn is not None:
            view._deps_install_btn.disabled = False
        deps = await asyncio.to_thread(check_external_dependencies)
        view._apply_deps_ui(deps)
        safe_update(view)
        if res.ok:
            notify(view._page_ref, t("config.about.deps_install_ffmpeg_done"), kind="success")
        else:
            notify(view._page_ref, res.error or t("config.about.deps_missing"), kind="error")

    view._page_ref.run_task(_run)


def _apply_shortcut_ui(
    view,
    env: desktop_integration.RuntimeEnvironment,
    st: desktop_integration.ShortcutStatus,
) -> None:
    if view._shortcut_status_text is None:
        return
    view._shortcut_status_text.value = st.summary
    if st.installed and st.is_current:
        view._shortcut_status_text.color = SUCCESS
    elif st.is_broken or (st.installed and not st.is_current):
        view._shortcut_status_text.color = WARNING
    else:
        view._shortcut_status_text.color = TEXT_PRIMARY

    loc = st.location_path or ""
    if st.target_path:
        loc = f"{loc} → {st.target_path}"
    if view._shortcut_location_text is not None:
        view._shortcut_location_text.value = loc
        view._shortcut_location_text.visible = bool(loc)

    warn = st.warning or ""
    if view._shortcut_warning_text is not None:
        view._shortcut_warning_text.value = warn
        view._shortcut_warning_text.visible = bool(warn)

    actions: list[ft.Control] = []
    if env.is_windows_installer:
        actions.append(
            app_text(
                t("config.about.shortcut.windows_installer"),
                size=11, color=TEXT_MUTED, font_family=FONT_TEXT,
            )
        )
    elif st.installed and st.is_current:
        actions.extend([
            _ghost_btn(t("config.about.shortcut.btn_reinstall"), PIcons.ARROWS_CLOCKWISE, view._on_install_shortcut, width=130, height=34),
            _ghost_btn(t("config.about.shortcut.btn_remove"), PIcons.TRASH, view._on_remove_shortcut, width=110, height=34),
        ])
    elif st.installed and not st.is_current:
        actions.extend([
            _primary_btn(t("config.about.shortcut.btn_update"), PIcons.ARROWS_CLOCKWISE, view._on_install_shortcut, width=220, height=34),
            _ghost_btn(t("config.about.shortcut.btn_remove"), PIcons.TRASH, view._on_remove_shortcut, width=110, height=34),
        ])
    else:
        actions.append(
            _primary_btn(t("config.about.shortcut.btn_create"), PIcons.PLUS, view._on_install_shortcut, width=200, height=34)
        )
    if view._shortcut_actions_row is not None:
        view._shortcut_actions_row.controls = actions


async def _on_check_updates(view, e=None) -> None:
    if view._update_check_btn is None:
        return
    from ui.components.widgets import set_button_text

    set_button_text(view._update_check_btn, t("config.about.updates.checking"))
    view._update_check_btn.disabled = True
    safe_update(view._update_check_btn)
    try:
        from services import update_flow

        plan = await update_flow.check_update()
        view._render_update_result(plan)
    finally:
        set_button_text(view._update_check_btn, t("config.about.updates.btn_check"))
        view._update_check_btn.disabled = False
        safe_update(view._update_check_btn)


def _render_update_result(view, plan: update_flow.UpdatePlan) -> None:
    if view._update_result_col is None:
        return
    from ui.dialogs.update_dialog import open_update_dialog

    ctrls: list[ft.Control] = []
    if not plan.checked:
        detail = " · ".join(part for part in (plan.instructions, plan.error_message) if part)
        ctrls.append(
            app_text(
                t("config.about.updates.check_error", error=detail),
                size=11, color=WARNING, font_family=FONT_TEXT,
            )
        )
    elif plan.has_update:
        from services import update_flow

        size_txt = update_flow.format_bytes(plan.effective_download_size)
        mode_txt = ""
        if plan.can_auto_update:
            mode_kind = t("config.about.updates.mode_delta") if plan.uses_delta else t("config.about.updates.mode_full")
            mode_txt = f" · {mode_kind} ({size_txt})" if size_txt else f" · {mode_kind}"
        sig_txt = t("config.about.updates.sig_verified") if plan.signed else t("config.about.updates.sig_unsigned")

        if plan.can_auto_update:
            primary_action = _primary_btn(
                t("config.about.updates.btn_update_now"),
                PIcons.DOWNLOAD_SIMPLE,
                lambda _, p=plan: open_update_dialog(view._page_ref, p),
                width=190,
                height=34,
            )
        else:
            primary_action = _primary_btn(
                t("config.about.updates.btn_open_download"),
                PIcons.DOWNLOAD_SIMPLE,
                lambda _, p=plan: open_external(view._page_ref, p.asset_url or p.notes_url),
                width=190,
                height=34,
            )

        ctrls.extend([
            app_text(
                t(
                    "config.about.updates.available",
                    version=plan.latest_version,
                    channel=plan.channel_label,
                    mode=mode_txt,
                ),
                size=12, color=SUCCESS, font_family=FONT_HEADLINE,
            ),
            app_text(
                f"{sig_txt} · {plan.instructions}",
                size=11, color=TEXT_PRIMARY, font_family=FONT_TEXT,
            ),
            ft.Row(
                controls=[
                    primary_action,
                    _ghost_btn(
                        t("config.about.updates.btn_release_notes"), PIcons.ARROW_SQUARE_OUT,
                        lambda _, p=plan: open_external(view._page_ref, p.notes_url or p.asset_url),
                        width=180, height=34,
                    ),
                ],
                spacing=SPACE_2,
                wrap=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ])
    else:
        ctrls.extend([
            app_text(
                t(
                    "config.about.updates.up_to_date",
                    version=plan.current_version,
                    channel=plan.channel_label,
                ),
                size=11, color=SUCCESS, font_family=FONT_TEXT,
            ),
            app_text(plan.instructions, size=11, color=TEXT_MUTED, font_family=FONT_TEXT),
        ])
    view._update_result_col.controls = ctrls
    safe_update(view._update_result_col)
