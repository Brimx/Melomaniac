"""Flet credential configuration wizard.

This module owns the credential-editing dialog. File persistence and
authentication checks are provided by services.authentication.
"""

from __future__ import annotations

import asyncio
from typing import Callable, Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from ui.setup.auth_manager import AuthManager

import flet as ft

from core.config import PLATFORM_ORDER
from core.i18n import t
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_HEADLINE_SEMI, FONT_TEXT
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    BG_HOVER, BG_INSET, BG_PANEL, BG_SURFACE,
    BORDER_CONTROL, BORDER_MUTED,
    ACCENT, ACCENT_HALO, SUCCESS, WARNING, ERROR_COL,
    TEXT_PRIMARY, TEXT_MUTED,
    FS_META, RADIUS_SHARP, SPACE_1, SPACE_2, SPACE_3,
)
from ui.shell.nav_rail import brand_logo_bytes
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_text,
    close_dialog,
    open_in_preferred_browser,
    organize_dropdown,
    paper_shadow,
    show_dialog,
)
from ui.setup.wizard_forms import (
    APPLE_FIELD_SPECS,
    APPLE_INSTRUCTIONS,
    PLATFORM_LOGIN_URLS,
    PLATFORM_MANUAL_LABELS,
    PLATFORM_TAB_META,
    SPOTIFY_FIELD_SPECS,
    SPOTIFY_INSTRUCTIONS,
    YOUTUBE_FIELD_SPECS,
    YOUTUBE_INSTRUCTIONS,
    build_field_controls,
    fixed_note,
    instructions_box,
    section_header,
)
from services import browser_session, settings_store
from services.authentication import (
    PreFlightResult,
    read_browser_json,
    read_env_values,
    read_spotify_cookies,
    write_browser_json,
    write_env_values,
    write_spotify_cookies,
)


class ConfigWizard:
    """
    Flet overlay dialog for platform credential management.

    All platform panels are editable.
    "Guardar y Aplicar" writes config/browser.json, config/.env, and
    config/spotify_cookies.json using the corresponding platform fields.
    """

    # Platform name → panel index
    _PLATFORM_INDEX = {
        platform: index
        for index, platform in enumerate(PLATFORM_ORDER)
    }

    def __init__(
        self,
        page: ft.Page,
        auth_manager: "AuthManager",
        on_saved: Optional[Callable[[], None]] = None,
    ) -> None:
        self.page          = page
        self._auth_manager = auth_manager
        self.on_saved      = on_saved

        self._dlg: Optional[ft.AlertDialog]    = None
        self._tab_panels:  list[ft.Container]  = []
        self._tab_buttons: list[ft.Container]  = []
        self._panel_holder: Optional[ft.Container] = None
        self._panel_box: Optional[ft.Container] = None
        self._failed_platforms: set[str]       = set()
        self._active_tab_idx: int              = 0
        self._is_saving: bool                  = False

        # Editable fields grouped by platform. Each value is a distinct
        # TextField; the dictionaries only provide stable references.
        self._yt_fields: dict[str, ft.TextField] = {}
        self._am_fields: dict[str, ft.TextField] = {}
        self._sp_fields: dict[str, ft.TextField] = {}
        self._results_by_platform: dict[str, PreFlightResult] = {}
        self._status_rows: dict[str, ft.Row] = {}
        self._source_dropdowns: dict[str, ft.Dropdown] = {}

        # Save controls
        self._save_button: Optional[ft.Control] = None
        self._save_error: Optional[ft.Text] = None

    # ── Dialog lifecycle ───────────────────────────────────────────────

    def _show_dialog(self, dlg: ft.AlertDialog) -> None:
        show_dialog(self.page, dlg)

    def _dismiss_dialog(self, dlg: ft.AlertDialog) -> None:
        close_dialog(self.page, dlg)

    def _safe_dialog_update(self) -> None:
        try:
            if self._dlg is not None and getattr(self._dlg, "open", False):
                self._dlg.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    def _safe_page_update(self) -> None:
        try:
            self.page.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass

    def _reset_state(self) -> None:
        """Clear dialog, panel, and field references before rebuilding it."""
        self._tab_panels = []
        self._tab_buttons = []
        self._panel_holder = None
        self._failed_platforms = set()
        self._active_tab_idx = 0
        self._yt_fields = {}
        self._am_fields = {}
        self._sp_fields = {}
        self._results_by_platform = {}
        self._status_rows = {}
        self._source_dropdowns = {}
        self._save_button = None
        self._save_error = None

    # ── Tab management ─────────────────────────────────────────────────

    def _resolve_initial_tab(
        self, failed_platforms: set[str], initial_platform: Optional[str]
    ) -> int:
        if initial_platform and initial_platform in self._PLATFORM_INDEX:
            return self._PLATFORM_INDEX[initial_platform]
        if failed_platforms:
            return next(
                (self._PLATFORM_INDEX[p] for p in PLATFORM_ORDER if p in failed_platforms),
                0,
            )
        return 0

    def _apply_tab_selection(self, idx: int) -> None:
        if not self._tab_panels or not self._tab_buttons:
            return
        idx = max(0, min(idx, len(self._tab_panels) - 1))
        self._active_tab_idx = idx
        if self._panel_holder is not None:
            self._panel_holder.content = self._tab_panels[idx]
        if getattr(self, "_panel_box", None) is not None:
            self._panel_box.height = None
        for i, btn in enumerate(self._tab_buttons):
            platform     = PLATFORM_ORDER[i]
            is_warn      = platform in self._failed_platforms
            icon_ok, icon_warn = PLATFORM_TAB_META[platform]
            col_active   = WARNING if is_warn else TEXT_PRIMARY
            col_inactive = WARNING if is_warn else TEXT_MUTED
            is_active    = i == idx
            btn.bgcolor  = ACCENT_HALO if is_active else ft.Colors.TRANSPARENT
            btn.border   = ft.Border.all(
                1,
                (WARNING if is_warn else ACCENT) if is_active else ft.Colors.TRANSPARENT,
            )
            row = btn.content
            row.controls[0].value  = icon_warn if is_warn else icon_ok
            row.controls[0].color  = col_active   if is_active else col_inactive
            row.controls[1].color  = col_active   if is_active else col_inactive
            row.controls[1].font_family = (
                FONT_HEADLINE_SEMI if is_active else FONT_HEADLINE
            )
        self._safe_dialog_update()
        self._safe_page_update()

    def _on_tab_click(self, e: ft.ControlEvent) -> None:
        try:
            idx = int(getattr(e.control, "data", "0"))
        except (TypeError, ValueError):
            idx = 0
        self._apply_tab_selection(idx)

    def _make_tab_btn(
        self,
        idx: int,
        label: str,
        icon_ok: str,
        icon_warn: str,
        platform: str,
    ) -> ft.Container:
        warn  = platform in self._failed_platforms
        icon  = icon_warn if warn else icon_ok
        color = WARNING if warn else (
            TEXT_PRIMARY if idx == self._active_tab_idx else TEXT_MUTED
        )
        is_active = idx == self._active_tab_idx
        try:
            from ui.mobile import is_compact as _is_compact_tab

            _compact_tab = _is_compact_tab(getattr(self, "page", None))
        except Exception:  # noqa: BLE001 - sin página (tests) no es compacto
            _compact_tab = False
        return ft.Container(
            content=ft.Row(
                controls=[
                    app_icon(icon, color=color, size=11 if _compact_tab else 13),
                    ft.Text(
                        label, size=10 if _compact_tab else 11, color=color,
                        font_family=(
                            FONT_HEADLINE_SEMI
                            if is_active else FONT_HEADLINE
                        ),
                    ),
                ],
                spacing=SPACE_2, tight=True,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            alignment=ft.Alignment.CENTER,
            bgcolor=ACCENT_HALO if is_active else ft.Colors.TRANSPARENT,
            border=ft.Border.all(
                1,
                (WARNING if warn else ACCENT) if is_active else ft.Colors.TRANSPARENT,
            ),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=6 if _compact_tab else 10, vertical=6),
            data=str(idx),
            ink=True,
            expand=True if _compact_tab else None,
            on_click=self._on_tab_click,
        )

    # ── Action handlers ────────────────────────────────────────────────

    def _on_close_click(self, _e: ft.ControlEvent) -> None:
        for platform in PLATFORM_ORDER:
            self._set_preferred_source(platform, None)
        self._close_wizard()

    def _on_save_click(self, _e: ft.ControlEvent) -> None:
        if self._is_saving:
            return

        try:
            # Flet controls belong to the UI thread. Capture primitive values
            # before moving the disk writes to a worker thread.
            values = self._collect_form_values()
        except Exception as ex:  # pylint: disable=broad-exception-caught
            self._show_save_error(ex)
            return

        self._set_saving(True)

        async def _save_and_close() -> None:
            try:
                await asyncio.to_thread(self._apply_save, values)
                for platform in PLATFORM_ORDER:
                    self._set_preferred_source(platform, None)
                self._close_wizard()
                if self.on_saved:
                    self.on_saved()
            except Exception as ex:  # pylint: disable=broad-exception-caught
                self._show_save_error(ex)
                self._auth_manager.state_log_fn(
                    t("setup.wizard.log_save_error", error=ex)
                )
            finally:
                self._set_saving(False)

        asyncio.create_task(_save_and_close())

    def _set_saving(self, saving: bool) -> None:
        self._is_saving = saving
        if self._save_button is not None:
            self._save_button.disabled = saving
        if saving and self._save_error is not None:
            self._save_error.value = ""
            self._save_error.visible = False
        self._safe_dialog_update()

    def _show_save_error(self, error: Exception) -> None:
        if self._save_error is not None:
            self._save_error.value = t("setup.wizard.save_error", error=str(error)[:240])
            self._save_error.visible = True
        self._safe_dialog_update()

    def _collect_form_values(self) -> dict[str, dict[str, str]]:
        """Read all editable controls while still on the UI thread."""
        return {
            "youtube": {
                key: field.value or ""
                for key, field in self._yt_fields.items()
            },
            "apple": {
                key: field.value or ""
                for key, field in self._am_fields.items()
            },
            "spotify": {
                key: field.value or ""
                for key, field in self._sp_fields.items()
            },
            "sources": {
                platform: str(dd.value or "__global__")
                for platform, dd in self._source_dropdowns.items()
            },
        }

    # ── Public API ─────────────────────────────────────────────────────

    def open(
        self,
        results: Optional[list[PreFlightResult]] = None,
        initial_platform: Optional[str] = None,
    ) -> None:
        """
        Show the wizard.
        • Highlights failed platforms if *results* is supplied.
        • If *initial_platform* is given, that tab is shown first.
        """
        if self._dlg is not None and getattr(self._dlg, "open", False):
            if initial_platform and initial_platform in self._PLATFORM_INDEX:
                self._apply_tab_selection(self._PLATFORM_INDEX[initial_platform])
            return

        if self._dlg is not None:
            try:
                self._dismiss_dialog(self._dlg)
            except Exception:  # pylint: disable=broad-exception-caught
                pass
            self._dlg = None

        self._reset_state()
        for result in (results or []):
            self._results_by_platform[result.platform] = result
        self._failed_platforms = {
            result.platform
            for result in (results or [])
            if not result.ok
        }

        _initial_idx = self._resolve_initial_tab(self._failed_platforms, initial_platform)
        self._active_tab_idx = _initial_idx

        panels = self._build_panels()
        self._tab_panels   = panels
        self._panel_holder = ft.Container(content=panels[_initial_idx])

        self._tab_buttons = self._build_tab_buttons()
        body = self._build_dialog_body()
        self._dlg = self._build_dialog(body)
        self._apply_tab_selection(_initial_idx)
        self._show_dialog(self._dlg)

    def _build_panels(self) -> list[ft.Container]:
        builders = {
            "YouTube Music": self._panel_youtube,
            "Apple Music":   self._panel_apple,
            "Spotify":       self._panel_spotify,
        }
        return [
            builders[platform](warn=platform in self._failed_platforms)
            for platform in PLATFORM_ORDER
        ]

    def _build_tab_buttons(self) -> list[ft.Container]:
        return [
            self._make_tab_btn(
                index,
                platform,
                *PLATFORM_TAB_META[platform],
                platform,
            )
            for index, platform in enumerate(PLATFORM_ORDER)
        ]

    def _build_session_code_bar(self) -> ft.Container:
        """Barra compacta para exportar o importar código de sesión (PC ↔ Android)."""
        from ui.components.widgets import app_text_field, notify

        self._session_code_field = app_text_field(
            hint_text=t("setup.wizard.session_code.hint"),
            dense=True,
        )

        def _on_export(_e=None) -> None:
            try:
                from services.mobile.session_transfer import export_session_code

                code = export_session_code()
            except Exception as exc:
                notify(self.page, t("setup.wizard.session_code.export_failed", error=exc), kind="error")
                return
            self._session_code_field.value = code
            copied = False
            try:
                from ui.dialogs.feedback_dialog import _ensure_clipboard

                clip = _ensure_clipboard(self.page)
                if hasattr(self.page, "run_task"):
                    self.page.run_task(clip.set, code)
                    copied = True
            except Exception:
                copied = False
            if copied:
                notify(self.page, t("setup.wizard.session_code.copied"))
            else:
                notify(self.page, t("setup.wizard.session_code.generated_manual"))
            self._safe_dialog_update()

        def _on_import(_e=None) -> None:
            raw_code = (self._session_code_field.value or "").strip()
            if not raw_code:
                notify(self.page, t("setup.wizard.session_code.paste_first"), kind="error")
                return
            try:
                from services.mobile.session_transfer import import_session_code

                imported = import_session_code(raw_code)
            except Exception as exc:
                notify(self.page, t("setup.wizard.session_code.invalid_code", error=exc), kind="error")
                return
            ok_names = [k for k, v in (imported or {}).items() if v]
            if ok_names:
                self._session_code_field.value = ""
                notify(self.page, t("setup.wizard.session_code.imported", platforms=", ".join(ok_names)))
                self._close_wizard()
                if self.on_saved is not None:
                    try:
                        self.on_saved()
                    except Exception:
                        pass
                return
            else:
                notify(self.page, t("setup.wizard.session_code.none_found"), kind="error")
            self._safe_dialog_update()

        from ui.mobile import is_android, is_compact

        _compact_bar = is_compact(self.page)
        if _compact_bar:
            _export_btn: ft.Control = app_icon_button(
                PIcons.EXPORT, size=16, icon_color=TEXT_MUTED, hover_color_icon=TEXT_PRIMARY,
                tooltip=t("setup.wizard.session_code.export"), on_click=_on_export, width=36, height=36,
                bgcolor=BG_INSET, hover_bgcolor=BG_HOVER,
                border=ft.Border.all(0.8, BORDER_MUTED),
                hover_border=ft.Border.all(0.8, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
            )
            _import_btn: ft.Control = app_icon_button(
                PIcons.DOWNLOAD_SIMPLE, size=16, icon_color=TEXT_MUTED, hover_color_icon=TEXT_PRIMARY,
                tooltip=t("setup.wizard.session_code.import"), on_click=_on_import, width=36, height=36,
                bgcolor=BG_INSET, hover_bgcolor=BG_HOVER,
                border=ft.Border.all(0.8, BORDER_MUTED),
                hover_border=ft.Border.all(0.8, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
            )
        else:
            _export_btn = _ghost_btn(t("setup.wizard.session_code.export"), PIcons.EXPORT, _on_export, height=36)
            _import_btn = _ghost_btn(t("setup.wizard.session_code.import"), PIcons.DOWNLOAD_SIMPLE, _on_import, height=36)
        self._session_code_field.expand = True

        controls_list: list[ft.Control] = []
        if is_android(self.page):
            controls_list.extend([
                app_text(
                    t("setup.wizard.android_webview.title"),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                ),
                ft.Row(
                    controls=[
                        _ghost_btn(
                            plat,
                            PIcons.GLOBE,
                            lambda _e, p=plat: self._open_mobile_webview(p),
                            height=34,
                        )
                        for plat in PLATFORM_ORDER
                    ],
                    spacing=SPACE_1,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Divider(height=1, color=BORDER_MUTED),
            ])

        controls_list.extend([
            app_text(
                t("setup.wizard.session_code.title"),
                size=FS_META,
                color=TEXT_MUTED,
                font_family=FONT_HEADLINE,
            ),
            app_text(
                t("setup.wizard.session_code.warning"),
                size=FS_META - 1,
                color=TEXT_MUTED,
            ),
            ft.Row(
                controls=[self._session_code_field, _export_btn, _import_btn],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ])

        return ft.Container(
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
            content=ft.Column(
                controls=controls_list,
                spacing=SPACE_1,
                tight=True,
            ),
        )

    def _open_mobile_webview(self, platform: str) -> None:
        from ui.mobile.auth_webview_dialog import open_auth_webview_dialog

        def _after_auth(_p: str) -> None:
            if self.on_saved is not None:
                self.on_saved()

        async def _verify(p: str) -> PreFlightResult:
            from services import settings_store

            settings_store.set_platform_signed_out(p, False)
            am = self._auth_manager
            if am is None or not hasattr(am, "check_sessions"):
                return PreFlightResult(p)
            browser_session.clear_cache()
            results = await am.check_sessions([p])
            return results[0] if results else PreFlightResult(p)

        self._close_wizard()
        open_auth_webview_dialog(
            self.page,
            platform,
            on_authenticated=_after_auth,
            verify_session=_verify,
        )

    def _build_android_body(self) -> ft.Column:
        """Layout limpio y legible para Android: 3 tarjetas WebView + transferencia MELO1 sin duplicación."""
        # Si el wizard se abrió sin results explícitos, reutilizar _last_results de AuthManager.
        if not self._results_by_platform and self._auth_manager is not None:
            for prev_res in (getattr(self._auth_manager, "_last_results", None) or []):
                self._results_by_platform[prev_res.platform] = prev_res

        def _has_stored_file(plat: str) -> bool:
            if plat == "YouTube Music":
                return bool(str(read_browser_json().get("Cookie", "") or "").strip())
            if plat == "Apple Music":
                return bool(str(read_env_values().get("APPLE_MUSIC_USER_TOKEN", "") or "").strip())
            if plat == "Spotify":
                sc = read_spotify_cookies()
                ck = sc.get("cookies") if isinstance(sc, dict) else None
                return bool(isinstance(ck, dict) and str(ck.get("sp_dc", "") or "").strip())
            return False

        plat_rows: list[ft.Control] = []
        for platform in PLATFORM_ORDER:
            res = self._results_by_platform.get(platform)
            is_ok = bool(res is not None and res.ok)
            icon_ok, icon_warn = PLATFORM_TAB_META[platform]
            status_col = SUCCESS if is_ok else WARNING
            err_hint = str(getattr(res, "error", "") or "").strip() if res is not None else ""
            if is_ok:
                status_lbl = t("setup.wizard.mobile.connected")
            elif res is None and _has_stored_file(platform):
                status_lbl = t("setup.wizard.mobile.saved_unverified")
            elif err_hint and "[NO_CREDENTIALS]" not in err_hint:
                status_lbl = err_hint[:70]
            else:
                status_lbl = t("setup.wizard.mobile.no_session")
            plat_rows.append(
                ft.Container(
                    bgcolor=BG_SURFACE,
                    border=ft.Border.all(1, BORDER_MUTED),
                    border_radius=RADIUS_SHARP,
                    padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
                    content=ft.Row(
                        controls=[
                            app_icon(icon_ok if is_ok else icon_warn, size=20, color=status_col),
                            ft.Column(
                                controls=[
                                    app_text(
                                        platform,
                                        size=14,
                                        color=TEXT_PRIMARY,
                                        font_family=FONT_HEADLINE_SEMI,
                                    ),
                                    app_text(status_lbl, size=11, color=status_col),
                                ],
                                spacing=1,
                                tight=True,
                                expand=True,
                            ),
                            _primary_btn(
                                t("setup.wizard.mobile.connect"),
                                PIcons.GLOBE,
                                lambda _e, p=platform: self._open_mobile_webview(p),
                                height=36,
                            ),
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                )
            )

        from ui.components.widgets import app_text_field, notify

        self._session_code_field = app_text_field(
            hint_text=t("setup.wizard.session_code.hint"),
            dense=True,
        )

        def _on_export_m(_e=None) -> None:
            try:
                from services.mobile.session_transfer import export_session_code

                code = export_session_code()
            except Exception as exc:
                notify(self.page, t("setup.wizard.session_code.export_failed", error=exc), kind="error")
                return
            self._session_code_field.value = code
            copied = False
            try:
                from ui.dialogs.feedback_dialog import _ensure_clipboard

                clip = _ensure_clipboard(self.page)
                if hasattr(self.page, "run_task"):
                    self.page.run_task(clip.set, code)
                    copied = True
            except Exception:
                copied = False
            notify(
                self.page,
                t("setup.wizard.session_code.copied") if copied else t("setup.wizard.session_code.generated_manual"),
            )
            self._safe_dialog_update()

        def _on_import_m(_e=None) -> None:
            raw_code = (self._session_code_field.value or "").strip()
            if not raw_code:
                notify(self.page, t("setup.wizard.session_code.paste_first"), kind="error")
                return
            try:
                from services.mobile.session_transfer import import_session_code

                imported = import_session_code(raw_code)
            except Exception as exc:
                notify(self.page, t("setup.wizard.session_code.invalid_code", error=exc), kind="error")
                return
            ok_names = [k for k, v in (imported or {}).items() if v]
            if ok_names:
                self._session_code_field.value = ""
                notify(self.page, t("setup.wizard.session_code.imported", platforms=", ".join(ok_names)))
                self._close_wizard()
                if self.on_saved is not None:
                    try:
                        self.on_saved()
                    except Exception:
                        pass
                return
            notify(self.page, t("setup.wizard.session_code.none_found"), kind="error")
            self._safe_dialog_update()

        self._session_code_field.expand = None
        transfer_box = ft.Container(
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.all(SPACE_3),
            content=ft.Column(
                controls=[
                    app_text(
                        t("setup.wizard.session_code.title"),
                        size=12,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE_SEMI,
                    ),
                    app_text(
                        t("setup.wizard.session_code.warning_short"),
                        size=11,
                        color=TEXT_MUTED,
                    ),
                    self._session_code_field,
                    ft.Row(
                        controls=[
                            ft.Container(
                                expand=True,
                                content=_ghost_btn(t("setup.wizard.session_code.export"), PIcons.EXPORT, _on_export_m, height=36),
                            ),
                            ft.Container(
                                expand=True,
                                content=_ghost_btn(t("setup.wizard.session_code.import"), PIcons.DOWNLOAD_SIMPLE, _on_import_m, height=36),
                            ),
                        ],
                        spacing=SPACE_2,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            ),
        )

        return ft.Column(
            controls=[
                app_text(
                    t("setup.wizard.mobile.sign_in_prompt"),
                    size=12,
                    color=TEXT_MUTED,
                    font_family=FONT_HEADLINE,
                ),
                *plat_rows,
                transfer_box,
            ],
            spacing=SPACE_2,
            scroll=ft.ScrollMode.AUTO,
            expand=True,
        )

    def _build_dialog_body(self) -> ft.Column:
        from ui.mobile import is_android, is_compact

        if is_android(self.page):
            return self._build_android_body()
        self._panel_box = ft.Container(
            content=self._panel_holder,
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.all(0),
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        )
        return ft.Column(
            controls=[
                ft.Container(
                    content=ft.Row(controls=self._tab_buttons, spacing=SPACE_1),
                    bgcolor=BG_INSET,
                    border_radius=RADIUS_SHARP,
                    padding=ft.Padding.all(4),
                    border=ft.Border.all(0.8, BORDER_MUTED),
                    shadow=paper_shadow(),
                ),
                self._panel_box,
                ft.Container(height=SPACE_2),
                self._build_session_code_bar(),
            ],
            spacing=SPACE_1 if is_compact(self.page) else SPACE_2,
        )

    def _build_dialog(self, body: ft.Column) -> ft.AlertDialog:
        self._save_error = ft.Text(
            "",
            size=FS_META,
            color=ERROR_COL,
            font_family=FONT_TEXT,
            visible=False,
        )
        body.controls.append(self._save_error)

        self._save_button = _primary_btn(
            t("setup.wizard.save_apply"),
            PIcons.FLOPPY_DISK,
            self._on_save_click,
            height=36,
        )
        from ui.mobile import is_android, is_compact

        _on_android = is_android(self.page)
        _compact = is_compact(self.page)
        actions = (
            [_ghost_btn(t("setup.wizard.close"), None, self._on_close_click, height=36)]
            if _on_android
            else [
                self._save_button,
                _ghost_btn(t("setup.wizard.close"), None, self._on_close_click, height=36),
            ]
        )
        dlg = app_dialog(
            t("setup.wizard.title"),
            ft.Container(
                content=body,
                width=620,
                height=None,
                bgcolor=BG_PANEL,
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.all(SPACE_2 if _compact else 4),
                clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            ),
            actions,
            width=620,
            bgcolor=BG_PANEL,
            radius=RADIUS_SHARP,
            scrollable=True,
            page=self.page,
        )
        if _compact:
            dlg.inset_padding = ft.Padding.symmetric(horizontal=12, vertical=20)
            dlg.content_padding = ft.Padding.symmetric(horizontal=12, vertical=10)
        dlg.title = ft.Row(
            controls=[
                ft.Image(
                    src=brand_logo_bytes(),
                    width=22,
                    height=22,
                    fit=ft.BoxFit.CONTAIN,
                ),
                app_text(
                    t("setup.wizard.title"),
                    size=16,
                    color=TEXT_PRIMARY,
                    font_family=FONT_HEADLINE_BOLD,
                ),
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        # Sin override: el scrollable de app_dialog (True) manda también en
        # escritorio; con False el AlertDialog estira el contenido a toda
        # la ventana y deja el hueco bajo el bloque MELO1.
        dlg.clip_behavior = ft.ClipBehavior.ANTI_ALIAS
        return dlg

    def _close_wizard(self) -> None:
        try:
            if self._dlg is not None:
                self._dismiss_dialog(self._dlg)
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        finally:
            self._dlg = None

    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
    # Panel builders
    # ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    # ── Status & browser session header ────────────────────────────────

    def _current_source_info(self, platform: str) -> tuple[bool, str, str]:
        """Devuelve ``(ok, source, error)`` actual de la plataforma."""
        res = self._results_by_platform.get(platform)
        svc = getattr(self._auth_manager, "service", None)
        attr_map = {
            "YouTube Music": ("youtube_session_source", "youtube_auth_error"),
            "Apple Music":   ("apple_session_source", "apple_auth_error"),
            "Spotify":       ("spotify_session_source", "spotify_auth_error"),
        }
        src_attr, err_attr = attr_map.get(platform, ("", ""))
        svc_src = str(getattr(svc, src_attr, "") or "") if svc else ""
        svc_err = str(getattr(svc, err_attr, "") or "") if svc else ""
        if res is not None:
            return (res.ok, res.source or svc_src, res.error or svc_err)
        st = getattr(self._auth_manager, "state", None)
        ok = bool(st.auth_session_ok.get(platform, False)) if st else bool(svc_src)
        return (ok, svc_src, svc_err)

    def _set_preferred_source(self, platform: str, value: Optional[str]) -> None:
        svc = getattr(self._auth_manager, "service", None)
        if svc is None:
            return
        pref = value if value else None
        if platform == "YouTube Music":
            svc.youtube_preferred_source = pref
        elif platform == "Apple Music":
            svc.apple_preferred_source = pref
        elif platform == "Spotify":
            svc.spotify_preferred_source = pref

    def _is_platform_checking(self, platform: str) -> bool:
        if platform in self._results_by_platform:
            return False
        st = getattr(self._auth_manager, "state", None)
        if st is not None and st.auth_session_ok.get(platform) is not None:
            return False
        return bool(getattr(self._auth_manager, "startup_checking", False))

    def refresh_results(self, results: list[PreFlightResult]) -> None:
        """Refresca estados e indicadores si el diálogo está abierto."""
        if self._dlg is None or not getattr(self._dlg, "open", False):
            return
        for r in results:
            self._results_by_platform[r.platform] = r
            if r.ok:
                self._failed_platforms.discard(r.platform)
            else:
                self._failed_platforms.add(r.platform)
            self._update_status_row(r.platform)
        self._apply_tab_selection(self._active_tab_idx)

    def _update_status_row(self, platform: str) -> None:
        row = self._status_rows.get(platform)
        if row is None:
            return
        ok, source, error = self._current_source_info(platform)
        icon_ctrl = row.controls[0]
        text_ctrl = row.controls[1]
        if ok:
            icon_ctrl.value = PIcons.CHECK_CIRCLE
            icon_ctrl.color = SUCCESS
            src_label = source or t("setup.wizard.active_session")
            text_ctrl.value = t("setup.wizard.status_verified", source=src_label)
            text_ctrl.color = TEXT_MUTED
        elif self._is_platform_checking(platform):
            icon_ctrl.value = PIcons.ARROWS_CLOCKWISE
            icon_ctrl.color = TEXT_MUTED
            text_ctrl.value = t("setup.wizard.status_checking")
            text_ctrl.color = TEXT_MUTED
        else:
            icon_ctrl.value = PIcons.WARNING
            icon_ctrl.color = WARNING
            text_ctrl.value = error or t("setup.wizard.status_unverified")
            text_ctrl.color = TEXT_MUTED

    def _on_retry_platform(self, platform: str) -> None:
        dd = self._source_dropdowns.get(platform)
        if dd is not None:
            self._set_preferred_source(platform, dd.value)

        async def _run() -> None:
            from services import settings_store

            settings_store.set_platform_signed_out(platform, False)
            browser_session.clear_cache()
            results = await self._auth_manager.check_sessions([platform])
            self._auth_manager.ingest_preflight_results(results)
            for r in results:
                self._results_by_platform[r.platform] = r
                if r.ok:
                    self._failed_platforms.discard(r.platform)
                else:
                    self._failed_platforms.add(r.platform)
            self._update_status_row(platform)
            self._apply_tab_selection(self._active_tab_idx)

        try:
            asyncio.create_task(_run())
        except RuntimeError:
            pass

    def _build_browser_session_header(
        self,
        platform: str,
        advanced_body: ft.Control,
    ) -> list[ft.Control]:
        """Construye selector de origen, línea de estado, botones y sección Avanzado plegable."""
        profiles = browser_session.detect()
        manual_key = PLATFORM_MANUAL_LABELS[platform]
        global_pref = settings_store.get_preferred_browser()
        saved_override = settings_store.get_preferred_browser(platform)
        options: list[tuple[str, str]] = [
            ("__global__", t("setup.wizard.source_global", value=global_pref or t("setup.wizard.source_auto_short"))),
            ("__auto__", t("setup.wizard.source_auto_all")),
        ]
        for prof in profiles:
            options.append((prof.label, prof.label))
        options.append((manual_key, t("setup.wizard.source_manual", file=manual_key)))

        option_keys = {k for k, _ in options}
        if saved_override and saved_override not in option_keys:
            options.append((saved_override, t("setup.wizard.source_not_detected", source=saved_override)))
            option_keys.add(saved_override)
        default_val = saved_override if saved_override in option_keys else "__global__"

        dd = organize_dropdown(
            options=options,
            value=default_val,
            label=t("setup.wizard.session_source_label"),
            width=None,
        )
        dd.on_select = lambda e, p=platform: self._set_preferred_source(p, e.control.value)
        dd.autofocus = True
        self._source_dropdowns[platform] = dd

        status_icon = app_icon(PIcons.INFO, size=15, color=TEXT_MUTED)
        status_text = app_text("", size=11, color=TEXT_MUTED, expand=True)
        status_row = ft.Row(
            controls=[status_icon, status_text],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        self._status_rows[platform] = status_row
        self._update_status_row(platform)

        from ui.mobile import is_android as _is_android_wizard, is_compact

        on_android = _is_android_wizard(self.page)
        dd.visible = not on_android

        login_url = PLATFORM_LOGIN_URLS[platform]

        def _open_login(_e: ft.ControlEvent, u: str = login_url, p: str = platform) -> None:
            if on_android:
                self._open_mobile_webview(p)
                return
            dd_cur = self._source_dropdowns.get(p)
            chosen = str(dd_cur.value or "__global__") if dd_cur is not None else None
            open_in_preferred_browser(self.page, u, chosen, platform=p)

        _compact_hb = is_compact(self.page)
        _open_btn = _primary_btn(
            t("setup.wizard.open_login_short"),
            PIcons.ARROW_SQUARE_OUT,
            _open_login,
            height=38,
        )
        if _compact_hb:
            # Móvil: primaria corta + «Reintentar» con etiqueta en la misma
            # línea (sin hover, el icono solo no se entiende siempre).
            _retry_btn: ft.Control = _ghost_btn(
                t("setup.wizard.retry"),
                PIcons.ARROWS_CLOCKWISE,
                lambda _e, p=platform: self._on_retry_platform(p),
                height=38,
            )
            actions_row: ft.Control | None = ft.Row(
                controls=[_open_btn, _retry_btn],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            source_row: ft.Control = dd
        else:
            # PC: «Iniciar sesión» y reintentar (solo icono, mismo alto) en
            # la misma fila que el desplegable de origen.
            _retry_btn = app_icon_button(
                PIcons.ARROWS_CLOCKWISE,
                size=16,
                icon_color=TEXT_MUTED,
                hover_color_icon=TEXT_PRIMARY,
                tooltip=t("setup.wizard.retry"),
                on_click=lambda _e, p=platform: self._on_retry_platform(p),
                width=38,
                height=38,
                bgcolor=BG_INSET,
                hover_bgcolor=BG_HOVER,
                border=ft.Border.all(0.8, BORDER_MUTED),
                hover_border=ft.Border.all(0.8, BORDER_CONTROL),
                border_radius=RADIUS_SHARP,
            )
            dd.width = 320
            source_row = ft.Row(
                controls=[dd, _open_btn, _retry_btn],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            actions_row = None

        unsupported = browser_session.unsupported_browsers()
        controls: list[ft.Control] = [
            source_row,
            ft.Container(
                content=status_row,
                bgcolor=BG_INSET,
                border=ft.Border.all(0.8, BORDER_MUTED),
                shadow=paper_shadow(),
                border_radius=RADIUS_SHARP,
                padding=ft.Padding.symmetric(horizontal=10, vertical=6 if _compact_hb else 8),
            ),
        ]
        if actions_row is not None:
            controls.append(actions_row)
        if unsupported:
            controls.append(
                fixed_note(
                    t("setup.wizard.unsupported_browsers", browsers=", ".join(unsupported))
                )
            )

        adv_container = ft.Container(content=advanced_body, visible=False, padding=ft.Padding.only(top=6))
        adv_icon = app_icon(PIcons.CARET_DOWN, size=16, color=TEXT_MUTED)
        adv_label = app_text(t("setup.wizard.advanced_toggle"), size=11, color=TEXT_MUTED, font_family=FONT_HEADLINE)

        def _toggle_adv(_e: ft.ControlEvent) -> None:
            adv_container.visible = not adv_container.visible
            adv_icon.value = PIcons.CARET_UP if adv_container.visible else PIcons.CARET_DOWN
            self._safe_dialog_update()

        adv_header = ft.Container(
            content=ft.Row(
                controls=[adv_icon, adv_label],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            bgcolor=BG_INSET,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
            ink=True,
            on_click=_toggle_adv,
        )
        controls.extend([adv_header, adv_container])
        return controls

    # ── Tab 0: YouTube Music (editable) ───────────────────────────────

    def _panel_youtube(self, warn: bool = False) -> ft.Container:
        bj = read_browser_json()
        self._yt_fields = {}
        fields = build_field_controls(
            YOUTUBE_FIELD_SPECS,
            bj,
            self._yt_fields,
            on_toggle_update=self._safe_dialog_update,
        )
        adv_controls: list[ft.Control] = [
            instructions_box(YOUTUBE_INSTRUCTIONS),
            section_header(t("setup.wizard.yt_section_header")),
            *fields,
            fixed_note(t("setup.wizard.yt_fixed_note")),
        ]
        controls = self._build_browser_session_header(
            "YouTube Music",
            ft.Column(controls=adv_controls, spacing=SPACE_3),
        )
        return ft.Container(
            content=ft.Column(
                controls=controls,
                spacing=SPACE_3,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            padding=ft.Padding.all(12),
        )

    # ── Tab 1: Apple Music (editable) ─────────────────────────────────

    def _panel_apple(self, warn: bool = False) -> ft.Container:
        env = read_env_values()
        self._am_fields = {}
        adv_controls: list[ft.Control] = [
            instructions_box(APPLE_INSTRUCTIONS),
            section_header(t("setup.wizard.apple_section_header")),
            *build_field_controls(
                APPLE_FIELD_SPECS,
                env,
                self._am_fields,
                on_toggle_update=self._safe_dialog_update,
            ),
            fixed_note(t("setup.wizard.apple_fixed_note")),
        ]
        controls = self._build_browser_session_header(
            "Apple Music",
            ft.Column(controls=adv_controls, spacing=SPACE_3),
        )
        return ft.Container(
            content=ft.Column(controls, spacing=SPACE_3),
            padding=ft.Padding.all(12),
        )

    # ── Tab 2: Spotify (editable) ─────────────────────────────────────

    def _panel_spotify(self, warn: bool = False) -> ft.Container:
        sc = read_spotify_cookies()
        cookies = sc.get("cookies", {})
        if isinstance(cookies, str):
            cookies = {}
        values = {
            "identifier": sc.get("identifier", ""),
            "sp_dc": cookies.get("sp_dc", ""),
            "sp_key": cookies.get("sp_key", ""),
        }
        self._sp_fields = {}
        fields = build_field_controls(
            SPOTIFY_FIELD_SPECS,
            values,
            self._sp_fields,
            on_toggle_update=self._safe_dialog_update,
        )
        adv_controls: list[ft.Control] = [
            instructions_box(SPOTIFY_INSTRUCTIONS),
            section_header(t("setup.wizard.spotify_section_header")),
            *fields,
            fixed_note(t("setup.wizard.spotify_fixed_note")),
        ]
        controls = self._build_browser_session_header(
            "Spotify",
            ft.Column(controls=adv_controls, spacing=SPACE_3),
        )
        return ft.Container(
            content=ft.Column(
                controls=controls,
                spacing=SPACE_3,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
            padding=ft.Padding.all(12),
        )

    # ── Save logic (YouTube Music + Apple Music + Spotify) ─────────────

    def _apply_save(self, values: dict[str, dict[str, str]]) -> None:
        """Persist primitive form values; this method is safe for a worker thread.

        Nunca sobrescribe con vacío credenciales ya guardadas (p. ej. vía WebView o MELO1).
        """
        yt_vals = values.get("youtube", {})
        yt_cookie = str(yt_vals.get("Cookie", "") or "").strip()
        yt_auth = str(yt_vals.get("Authorization", "") or "").strip()
        if yt_cookie:
            write_browser_json(yt_auth, yt_cookie)

        am_vals = {
            k: str(v or "").strip()
            for k, v in (values.get("apple", {}) or {}).items()
            if str(v or "").strip()
        }
        if am_vals:
            write_env_values(am_vals)

        sp_vals = values.get("spotify", {})
        sp_dc = str(sp_vals.get("sp_dc", "") or "").strip()
        if sp_dc:
            write_spotify_cookies(
                str(sp_vals.get("identifier", "") or "").strip() or "manual",
                sp_dc,
                str(sp_vals.get("sp_key", "") or "").strip(),
            )

        for platform, source_val in (values.get("sources") or {}).items():
            settings_store.set_preferred_browser(source_val, platform=platform)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

__all__ = ["ConfigWizard"]
