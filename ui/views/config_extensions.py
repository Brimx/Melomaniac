"""ui/views/config_extensions.py — Tarjeta y diálogo de extensiones declarativas de audio."""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft

from core.config import REPO_URL
from core.i18n import t
from services.audio_extensions import (
    add_extension_repository,
    extensions_dir,
    fetch_repository_index,
    get_extension_resolver,
    install_extension_from_file,
    install_extension_from_url,
    install_opensubsonic_server,
    list_extension_repositories,
    list_installed_extensions,
    load_extension_credentials,
    remove_extension_repository,
    save_extension_credentials,
    set_extension_enabled,
    uninstall_extension,
    verify_opensubsonic_credentials,
)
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
    open_external,
    safe_update,
    show_dialog,
)
from ui.theme.fonts import FONT_HEADLINE, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    ERROR_COL,
    FS_BODY,
    FS_META,
    FS_ROW,
    FS_SM,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

_SERVER_FIELD_LABELS: dict[str, str] = {
    "endpoint": "config.playback.extensions.server_url_label",
    "username": "config.playback.extensions.server_user_label",
    "password": "config.playback.extensions.server_pass_label",
}
EXTENSIONS_DOCS_URL: str = f"{REPO_URL}/blob/main/docs/extensions.md"


def has_loaded_lossless_extension(view: Any) -> bool:
    """True si en la caché de vista hay al menos una extensión lossless activa."""
    exts = getattr(view, "_installed_extensions", None) or []
    return any(
        getattr(ext, "enabled", False) and ext.supports_quality("lossless")
        for ext in exts
    )


def _format_probe_summary(probe: list[dict[str, Any]]) -> tuple[str, str]:
    if not probe:
        return "", TEXT_MUTED
    ok_items = [p for p in probe if p.get("ok")]
    html_items = [p for p in probe if p.get("html_challenge")]
    if ok_items:
        best_ms = min(int(p.get("latency_ms") or 0) for p in ok_items)
        return (
            t(
                "config.playback.extensions.probe_ok",
                ok=len(ok_items),
                total=len(probe),
                ms=best_ms,
            ),
            SUCCESS,
        )
    if html_items:
        return t("config.playback.extensions.probe_html", total=len(probe)), WARNING
    return t("config.playback.extensions.probe_fail", total=len(probe)), ERROR_COL


def _is_narrow(view: Any) -> bool:
    """Sin ancho para texto y botones en una fila: se apilan."""
    from ui.mobile import is_android, is_mobile_preview

    width = getattr(getattr(view, "_page_ref", None), "width", None)
    return is_android() or is_mobile_preview() or (isinstance(width, (int, float)) and 0 < width < 900)


def _build_extension_row(view: Any, ext: Any) -> ft.Container:
    caps_txt = " · ".join(
        t(f"config.playback.extensions.cap_{c}") for c in getattr(ext, "capabilities", ())
    )
    quals_txt = " / ".join(str(q).upper() for q in getattr(ext, "qualities", ()))
    ep_count = len(getattr(ext, "endpoints", ()))
    has_pool = bool(getattr(ext, "endpoints_url", ""))
    ep_label = (
        t("config.playback.extensions.endpoints_with_pool", count=ep_count)
        if has_pool
        else t("config.playback.extensions.endpoints_count", count=ep_count)
    )
    meta_parts = [p for p in (f"v{ext.version}", quals_txt, caps_txt, ep_label) if p]
    probe_map = getattr(view, "_extension_probes", {}) or {}
    probe_text, probe_color = _format_probe_summary(probe_map.get(ext.id) or [])

    info_controls: list[ft.Control] = [
        app_text(ext.name, size=FS_ROW, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
        app_text(" · ".join(meta_parts), size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")),
    ]
    if ext.description:
        info_controls.append(app_text(ext.description, size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT))
    if probe_text:
        info_controls.append(app_text(probe_text, size=FS_META, color=probe_color, font_family=FONT_TEXT))

    async def _on_toggle(e) -> None:
        new_val = bool(e.control.value)
        await asyncio.to_thread(set_extension_enabled, ext.id, new_val)
        await reload_extensions_ui(view)
        notify(
            view._page_ref,
            t(
                "config.playback.extensions.toggled_on"
                if new_val
                else "config.playback.extensions.toggled_off",
                name=ext.name,
            ),
        )

    async def _on_probe(_e=None) -> None:
        notify(view._page_ref, t("config.playback.extensions.probing", name=ext.name))
        res = await asyncio.to_thread(get_extension_resolver().probe_extension, ext)
        view._extension_probes[ext.id] = res
        render_extensions_list(view)
        summary, _ = _format_probe_summary(res)
        if summary:
            notify(view._page_ref, f"{ext.name}: {summary}")

    async def _on_delete(_e=None) -> None:
        confirmed = await view._ask_confirm(
            t("config.playback.extensions.delete_title"),
            t("config.playback.extensions.delete_message", name=ext.name),
            confirm_label=t("config.playback.extensions.delete_confirm"),
        )
        if not confirmed:
            return
        await asyncio.to_thread(uninstall_extension, ext.id)
        view._extension_probes.pop(ext.id, None)
        await reload_extensions_ui(view)
        notify(view._page_ref, t("config.playback.extensions.deleted", name=ext.name))

    switch = app_switch(value=bool(ext.enabled), on_change=_on_toggle)
    action_controls: list[ft.Control] = []
    if getattr(ext, "user_fields", ()) or getattr(ext, "protocol", "") == "opensubsonic":
        action_controls.append(
            _ghost_btn(
                t("config.playback.extensions.btn_configure"),
                PIcons.GEAR,
                lambda _e, target=ext: open_extension_credentials_dialog(view, target),
                height=30,
            )
        )
    action_controls.extend(
        [
            _ghost_btn(
                t("config.playback.extensions.btn_probe"),
                PIcons.ARROWS_CLOCKWISE,
                _on_probe,
                height=30,
            ),
            _ghost_btn(
                t("config.playback.extensions.btn_remove"),
                PIcons.TRASH,
                _on_delete,
                height=30,
            ),
        ]
    )
    if _is_narrow(view):
        info_controls[0].expand = True
        content: ft.Control = ft.Column(
            controls=[
                ft.Row([info_controls[0], switch], spacing=SPACE_3),
                *info_controls[1:],
                ft.Row(action_controls, spacing=SPACE_2, run_spacing=SPACE_2, wrap=True),
            ],
            spacing=SPACE_2,
            tight=True,
        )
    else:
        content = ft.Row(
            controls=[
                ft.Column(controls=info_controls, spacing=SPACE_1, expand=True),
                switch,
                *action_controls,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
    return ft.Container(
        bgcolor=BG_PANEL,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SM,
        padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
        content=content,
    )


def _build_where_to_get_callout(view: Any) -> ft.Container:
    """Bloque visible que explica dónde conseguir o crear una extensión compatible."""
    return ft.Container(
        bgcolor=BG_SURFACE,
        border=ft.Border.all(1, BORDER_CONTROL),
        border_radius=RADIUS_SM,
        padding=ft.Padding.all(SPACE_3),
        content=ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_icon(PIcons.INFO, size=16, color=ACCENT),
                        app_text(
                            t("config.playback.extensions.where_title"),
                            size=FS_ROW,
                            color=TEXT_PRIMARY,
                            font_family=FONT_HEADLINE,
                        ),
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                app_text(
                    t("config.playback.extensions.where_body"),
                    size=FS_SM,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                ),
                ft.Row(
                    controls=[
                        _ghost_btn(
                            t("config.playback.extensions.btn_docs"),
                            PIcons.GLOBE,
                            lambda _e: open_external(view._page_ref, EXTENSIONS_DOCS_URL),
                            height=30,
                        ),
                        app_text(
                            str(extensions_dir()),
                            size=FS_META,
                            color=TEXT_MUTED,
                            font_family=mono_family("regular"),
                            max_lines=1,
                            overflow=ft.TextOverflow.ELLIPSIS,
                        ),
                    ],
                    spacing=SPACE_2,
                    run_spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        ),
    )


def render_extensions_list(view: Any) -> None:
    col = getattr(view, "_extensions_list_col", None)
    if col is None:
        return
    exts = getattr(view, "_installed_extensions", None) or []
    docs_btn = getattr(view, "_extensions_docs_btn", None)
    if docs_btn is not None:
        docs_btn.visible = bool(exts)
        safe_update(docs_btn)
    if not exts:
        col.controls = [_build_where_to_get_callout(view)]
    else:
        col.controls = [_build_extension_row(view, ext) for ext in exts]
    safe_update(col)


async def reload_extensions_ui(view: Any) -> None:
    prev_lossless = has_loaded_lossless_extension(view)
    exts = await asyncio.to_thread(list_installed_extensions)
    view._installed_extensions = exts
    now_lossless = has_loaded_lossless_extension(view)
    if prev_lossless != now_lossless:
        view._rebuild_active_section()
        safe_update(view)
    else:
        render_extensions_list(view)
    if callable(getattr(view, "_changed", None)):
        view._changed()


def open_extension_credentials_dialog(view: Any, ext: Any) -> None:
    """Configura campos locales (servidor/usuario/token) guardados solo en credentials.json."""
    existing = load_extension_credentials(ext.id)
    fields = list(getattr(ext, "user_fields", ()) or ())
    if not fields:
        return
    inputs: dict[str, ft.TextField] = {}
    controls: list[ft.Control] = [
        app_text(
            t("config.playback.extensions.creds_intro"),
            size=FS_BODY,
            color=TEXT_MUTED,
            font_family=FONT_TEXT,
        ),
    ]
    for f in fields:
        key = str(f.get("key") or "")
        # El servidor OpenSubsonic trae etiquetas en inglés en el manifiesto.
        label_key = _SERVER_FIELD_LABELS.get(key) if ext.protocol == "opensubsonic" else None
        label = t(label_key) if label_key else str(f.get("label") or key)
        is_secret = bool(f.get("secret", False))
        controls.append(app_text(label, size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_HEADLINE))
        tf = app_text_field(
            value=existing.get(key, ""),
            hint_text=label,
            password=is_secret,
            can_reveal_password=is_secret,
        )
        inputs[key] = tf
        controls.append(tf)

    status_txt = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
    controls.append(status_txt)
    dlg_ref: list[ft.AlertDialog | None] = [None]

    async def _on_save(_e=None) -> None:
        payload = {k: str(tf.value or "").strip() for k, tf in inputs.items()}
        if getattr(ext, "protocol", "") == "opensubsonic":
            ep = payload.get("endpoint") or (ext.endpoints[0] if getattr(ext, "endpoints", ()) else "")
            ok, err_msg = await asyncio.to_thread(
                verify_opensubsonic_credentials,
                ep,
                payload.get("username", ""),
                payload.get("password", ""),
            )
            if not ok:
                status_txt.value = err_msg or t("config.playback.extensions.install_failed")
                status_txt.color = ERROR_COL
                safe_update(status_txt)
                return
        try:
            await asyncio.to_thread(save_extension_credentials, ext.id, payload)
        except Exception as exc:
            status_txt.value = str(exc)
            status_txt.color = ERROR_COL
            safe_update(status_txt)
            return
        if dlg_ref[0] is not None:
            close_dialog(view._page_ref, dlg_ref[0])
        notify(view._page_ref, t("config.playback.extensions.creds_saved", name=ext.name))

    dlg = app_dialog(
        t("config.playback.extensions.creds_title", name=ext.name),
        ft.Column(
            controls=controls,
            spacing=SPACE_2,
            tight=True,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        ),
        [
            dialog_action(t("config.dialog.close"), lambda _e: close_dialog(view._page_ref, dlg), kind="muted"),
            dialog_action(t("config.playback.extensions.btn_save"), _on_save, kind="primary"),
        ],
        width=480,
        icon=PIcons.GEAR,
        scrollable=True,
        page=view._page_ref,
    )
    dlg_ref[0] = dlg
    show_dialog(view._page_ref, dlg)


def open_repositories_dialog(view: Any, _e=None) -> None:
    """Gestiona repositorios externos (index.json) con instalación en 1 clic."""
    repo_field = app_text_field(
        hint_text=t("config.playback.extensions.repo_url_hint"),
        expand=True,
    )
    status_txt = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
    repos_col = ft.Column(spacing=SPACE_2, tight=True)
    entries_col = ft.Column(spacing=SPACE_2, tight=True)
    busy_flag = [False]

    def _set_status(msg: str, color: str = TEXT_MUTED) -> None:
        status_txt.value = msg
        status_txt.color = color
        safe_update(status_txt)

    def _render_entries(index) -> None:
        installed_ids = {e.id for e in (getattr(view, "_installed_extensions", None) or [])}
        rows: list[ft.Control] = []
        for entry in index.extensions:
            is_inst = entry.id in installed_ids

            async def _install_one(_ev=None, item=entry) -> None:
                if busy_flag[0]:
                    return
                busy_flag[0] = True
                _set_status(t("config.playback.extensions.installing"), TEXT_MUTED)
                try:
                    res = await install_extension_from_url(item.manifest_url, expected_sha256=item.sha256)
                    if not res.ok:
                        _set_status(res.error or t("config.playback.extensions.install_failed"), ERROR_COL)
                        return
                    await reload_extensions_ui(view)
                    _render_entries(index)
                    _set_status(t("config.playback.extensions.installed", name=item.name), SUCCESS)
                finally:
                    busy_flag[0] = False

            meta = f"v{entry.version} · {' / '.join(q.upper() for q in entry.qualities)}"
            rows.append(
                ft.Container(
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(1, BORDER_MUTED),
                    border_radius=RADIUS_SM,
                    padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
                    content=ft.Row(
                        controls=[
                            ft.Column(
                                controls=[
                                    app_text(entry.name, size=FS_ROW, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                                    app_text(meta, size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular")),
                                ],
                                spacing=SPACE_1,
                                expand=True,
                            ),
                            _ghost_btn(
                                t("config.playback.extensions.btn_reinstall") if is_inst else t("config.playback.extensions.btn_install_one"),
                                PIcons.CHECK if is_inst else PIcons.PLUS,
                                _install_one,
                                height=30,
                            ),
                        ],
                        spacing=SPACE_2,
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )
        entries_col.controls = rows
        safe_update(entries_col)

    def _render_repos() -> None:
        saved = list_extension_repositories()
        if not saved:
            repos_col.controls = [
                app_text(
                    t("config.playback.extensions.repos_empty"),
                    size=FS_SM,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                )
            ]
        else:
            controls: list[ft.Control] = []
            for repo in saved:
                async def _open_repo(_ev=None, rurl=repo["url"]) -> None:
                    _set_status(t("config.playback.extensions.repo_loading"), TEXT_MUTED)
                    idx, err = await fetch_repository_index(rurl)
                    if idx is None:
                        _set_status(err, ERROR_COL)
                        return
                    _render_entries(idx)
                    _set_status(t("config.playback.extensions.repo_loaded", name=idx.name, count=len(idx.extensions)), SUCCESS)

                def _del_repo(_ev=None, rurl=repo["url"]) -> None:
                    remove_extension_repository(rurl)
                    _render_repos()

                name_txt = app_text(
                    repo.get("name") or repo["url"],
                    size=FS_SM,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE,
                    max_lines=1,
                    overflow=ft.TextOverflow.ELLIPSIS,
                )
                buttons = [
                    _ghost_btn(t("config.playback.extensions.btn_browse"), PIcons.GLOBE, _open_repo, height=28),
                    _ghost_btn(t("config.playback.extensions.btn_remove"), PIcons.TRASH, _del_repo, height=28),
                ]
                if _is_narrow(view):
                    controls.append(ft.Column([name_txt, ft.Row(buttons, spacing=SPACE_2)], spacing=SPACE_1, tight=True))
                else:
                    name_txt.expand = True
                    controls.append(ft.Row(
                        [name_txt, *buttons],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ))
            repos_col.controls = controls
        safe_update(repos_col)

    async def _on_add_repo(_ev=None) -> None:
        raw_url = str(repo_field.value or "").strip()
        if not raw_url:
            _set_status(t("config.playback.extensions.url_required"), WARNING)
            return
        _set_status(t("config.playback.extensions.repo_loading"), TEXT_MUTED)
        idx, err = await add_extension_repository(raw_url)
        if idx is None:
            _set_status(err, ERROR_COL)
            return
        repo_field.value = ""
        safe_update(repo_field)
        _render_repos()
        _render_entries(idx)
        _set_status(t("config.playback.extensions.repo_loaded", name=idx.name, count=len(idx.extensions)), SUCCESS)

    _render_repos()
    body = ft.Column(
        controls=[
            app_text(
                t("config.playback.extensions.repos_intro"),
                size=FS_BODY,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            ft.Row(
                controls=[
                    repo_field,
                    _primary_btn(t("config.playback.extensions.btn_add_repo"), PIcons.PLUS, _on_add_repo, height=36),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            status_txt,
            repos_col,
            entries_col,
        ],
        spacing=SPACE_2,
        tight=True,
    )
    dlg = app_dialog(
        t("config.playback.extensions.repos_title"),
        body,
        [dialog_action(t("config.dialog.close"), lambda _e: close_dialog(view._page_ref, dlg), kind="muted")],
        width=560,
        icon=PIcons.BOOKS,
        scrollable=True,
        page=view._page_ref,
    )
    show_dialog(view._page_ref, dlg)


def open_personal_server_dialog(view: Any, _e=None) -> None:
    """Opción secundaria para conectar un servidor personal Navidrome / OpenSubsonic."""
    name_field = app_text_field(
        value="Navidrome / OpenSubsonic",
        hint_text=t("config.playback.extensions.server_name_hint"),
    )
    url_field = app_text_field(
        hint_text=t("config.playback.extensions.server_url_hint"),
    )
    user_field = app_text_field(
        hint_text=t("config.playback.extensions.server_user_hint"),
    )
    pass_field = app_text_field(
        hint_text=t("config.playback.extensions.server_pass_hint"),
        password=True,
        can_reveal_password=True,
    )
    status_txt = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
    dlg_ref: list[ft.AlertDialog | None] = [None]

    async def _on_connect(_ev=None) -> None:
        res = await asyncio.to_thread(
            install_opensubsonic_server,
            name=str(name_field.value or "").strip(),
            endpoint=str(url_field.value or "").strip(),
            username=str(user_field.value or "").strip(),
            password=str(pass_field.value or "").strip(),
            verify=True,
        )
        if not res.ok or res.manifest is None:
            status_txt.value = res.error or t("config.playback.extensions.install_failed")
            status_txt.color = ERROR_COL
            safe_update(status_txt)
            return
        if dlg_ref[0] is not None:
            close_dialog(view._page_ref, dlg_ref[0])
        await reload_extensions_ui(view)
        notify(view._page_ref, t("config.playback.extensions.installed", name=res.manifest.name))

    body = ft.Column(
        controls=[
            app_text(t("config.playback.extensions.server_intro"), size=FS_BODY, color=TEXT_MUTED, font_family=FONT_TEXT),
            app_text(t("config.playback.extensions.server_name_label"), size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
            name_field,
            app_text(t("config.playback.extensions.server_url_label"), size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
            url_field,
            app_text(t("config.playback.extensions.server_user_label"), size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
            user_field,
            app_text(t("config.playback.extensions.server_pass_label"), size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
            pass_field,
            status_txt,
        ],
        spacing=SPACE_2,
        tight=True,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )
    dlg = app_dialog(
        t("config.playback.extensions.server_title"),
        body,
        [
            dialog_action(t("config.dialog.close"), lambda _e: close_dialog(view._page_ref, dlg), kind="muted"),
            dialog_action(t("config.playback.extensions.btn_save"), _on_connect, kind="primary"),
        ],
        width=500,
        icon=PIcons.FOLDER_OPEN,
        scrollable=True,
        page=view._page_ref,
    )
    dlg_ref[0] = dlg
    show_dialog(view._page_ref, dlg)


def open_add_extension_dialog(view: Any, _e=None) -> None:
    """Diálogo para instalar una extensión declarativa desde URL o archivo local."""
    url_field = app_text_field(
        hint_text=t("config.playback.extensions.url_hint"),
    )
    sha_field = app_text_field(
        hint_text=t("config.playback.extensions.sha_hint"),
    )
    status_txt = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
    busy_flag = [False]
    dlg_ref: list[ft.AlertDialog | None] = [None]

    def _set_status(msg: str, color: str = TEXT_MUTED) -> None:
        status_txt.value = msg
        status_txt.color = color
        safe_update(status_txt)

    async def _finish_install(res) -> None:
        if not res.ok or res.manifest is None:
            _set_status(res.error or t("config.playback.extensions.install_failed"), ERROR_COL)
            return
        if dlg_ref[0] is not None:
            close_dialog(view._page_ref, dlg_ref[0])
        await reload_extensions_ui(view)
        notify(
            view._page_ref,
            t("config.playback.extensions.installed", name=res.manifest.name),
            kind="info",
        )

    async def _on_install_url(_ev=None) -> None:
        if busy_flag[0]:
            return
        raw_url = str(url_field.value or "").strip()
        if not raw_url:
            _set_status(t("config.playback.extensions.url_required"), WARNING)
            return
        busy_flag[0] = True
        _set_status(t("config.playback.extensions.installing"), TEXT_MUTED)
        try:
            res = await install_extension_from_url(
                raw_url,
                expected_sha256=str(sha_field.value or "").strip(),
            )
            await _finish_install(res)
        finally:
            busy_flag[0] = False

    async def _on_pick_file(_ev=None) -> None:
        if busy_flag[0]:
            return
        try:
            files = await view._picker.pick_files(
                dialog_title=t("config.playback.extensions.pick_title"),
                allowed_extensions=["json", "zip"],
            )
        except Exception as exc:
            notify(view._page_ref, t("config.common.picker_error", error=exc), kind="error")
            files = None
        if not files:
            return
        picked_path = getattr(files[0], "path", None)
        if not picked_path:
            return
        busy_flag[0] = True
        _set_status(t("config.playback.extensions.installing"), TEXT_MUTED)
        try:
            res = await asyncio.to_thread(
                install_extension_from_file,
                picked_path,
                expected_sha256=str(sha_field.value or "").strip(),
            )
            await _finish_install(res)
        finally:
            busy_flag[0] = False

    body = ft.Column(
        controls=[
            app_text(
                t("config.playback.extensions.dialog_intro"),
                size=FS_BODY,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            app_text(
                t("config.playback.extensions.url_label"),
                size=FS_SM,
                color=TEXT_PRIMARY,
                font_family=FONT_HEADLINE,
            ),
            url_field,
            app_text(
                t("config.playback.extensions.sha_label"),
                size=FS_SM,
                color=TEXT_MUTED,
                font_family=FONT_TEXT,
            ),
            sha_field,
            ft.Row(
                controls=[
                    _ghost_btn(
                        t("config.playback.extensions.btn_pick_file"),
                        PIcons.FOLDER_OPEN,
                        _on_pick_file,
                        height=34,
                    ),
                    _ghost_btn(
                        t("config.playback.extensions.btn_personal_server"),
                        PIcons.GEAR,
                        lambda _e: (
                            close_dialog(view._page_ref, dlg_ref[0]) if dlg_ref[0] is not None else None,
                            open_personal_server_dialog(view),
                        ),
                        height=34,
                    ),
                    _ghost_btn(
                        t("config.playback.extensions.btn_docs"),
                        PIcons.GLOBE,
                        lambda _e: open_external(view._page_ref, EXTENSIONS_DOCS_URL),
                        height=34,
                    ),
                ],
                spacing=SPACE_2,
                wrap=True,
            ),
            status_txt,
        ],
        spacing=SPACE_2,
        tight=True,
        horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
    )
    dlg = app_dialog(
        t("config.playback.extensions.dialog_title"),
        body,
        [
            dialog_action(
                t("config.dialog.close"),
                lambda _e: close_dialog(view._page_ref, dlg),
                kind="muted",
            ),
            dialog_action(
                t("config.playback.extensions.btn_install_url"),
                _on_install_url,
                kind="primary",
            ),
        ],
        width=520,
        icon=PIcons.LINK,
        scrollable=True,
        page=view._page_ref,
    )
    dlg_ref[0] = dlg
    show_dialog(view._page_ref, dlg)


def build_extensions_card(view: Any) -> ft.Container:
    """Construye la tarjeta de Extensiones de audio para Config → Reproducción."""
    from ui.views.config_sections import cfg_card

    view._extensions_list_col = ft.Column(spacing=SPACE_2, tight=True)
    view._extensions_docs_btn = _ghost_btn(
        t("config.playback.extensions.btn_where"),
        PIcons.GLOBE,
        lambda _e: open_external(view._page_ref, EXTENSIONS_DOCS_URL),
        height=32,
    )
    render_extensions_list(view)

    buttons = ft.Row(
        controls=[
            _primary_btn(
                t("config.playback.extensions.btn_add"),
                PIcons.PLUS,
                lambda _e: open_add_extension_dialog(view),
                height=32,
            ),
            _ghost_btn(
                t("config.playback.extensions.btn_repos"),
                PIcons.BOOKS,
                lambda _e: open_repositories_dialog(view),
                height=32,
            ),
            view._extensions_docs_btn,
        ],
        spacing=SPACE_2,
        run_spacing=SPACE_2,
        wrap=True,
    )
    return cfg_card(
        t("config.playback.extensions.card_title"),
        t("config.playback.extensions.card_desc"),
        [ft.Column([buttons, view._extensions_list_col], spacing=SPACE_3, tight=True)],
    )


__all__ = [
    "EXTENSIONS_DOCS_URL",
    "build_extensions_card",
    "has_loaded_lossless_extension",
    "open_add_extension_dialog",
    "open_extension_credentials_dialog",
    "open_personal_server_dialog",
    "open_repositories_dialog",
    "reload_extensions_ui",
    "render_extensions_list",
]
