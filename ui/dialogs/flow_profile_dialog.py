"""Diálogo para configurar fuentes, playlists, semillas y exclusiones de Flow."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import flet as ft

from core.config import LOCAL_LIBRARY_LABEL
from core.i18n import t, tn
from services import settings_store
from services.authentication import read_integrations
from services.playlist_profile import toggle_profile_inclusion
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_dialog,
    app_switch,
    app_text,
    app_text_field,
    apply_paper_relief,
    close_dialog,
    dialog_action,
    notify,
    safe_update,
    show_dialog,
)
from ui.theme import tokens as T
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_HEADLINE_MEDIUM
from ui.theme.icons import PIcons, app_icon_button

_SOURCE_ITEMS = (
    ("local_listening", "flow.source.local"),
    ("favorites", "home.section.favorites"),
    ("playlists", "flow.source.playlist"),
    ("statsfm", "insights.source.statsfm"),
)


def _section_card(title: str, controls: list[ft.Control]) -> ft.Container:
    card = ft.Container(
        content=ft.Column(
            [
                app_text(title, T.FS_BODY, T.TEXT_PRIMARY, font_family=FONT_HEADLINE_MEDIUM),
                *controls,
            ],
            spacing=T.SPACE_2,
            tight=True,
        ),
        bgcolor=T.BG_SURFACE,
        border_radius=T.RADIUS_SHARP,
        padding=T.SPACE_3,
    )
    return apply_paper_relief(card, border_color=T.BORDER_MUTED)


def _chip(label: str, on_remove: Callable[[], None], *, excluded: bool = False) -> ft.Container:
    border_color = T.BORDER_MUTED if excluded else T.ACCENT
    remove_btn = app_icon_button(
        PIcons.X,
        lambda _e: on_remove(),
        tooltip=t("flow.profile.remove_artist", artist=label),
        size=14,
        icon_color=T.TEXT_MUTED,
        width=T.SPACE_6,
        height=T.SPACE_6,
    )
    return ft.Container(
        content=ft.Row(
            [
                app_text(label, T.FS_SM, T.TEXT_MUTED if excluded else T.TEXT_PRIMARY),
                remove_btn,
            ],
            spacing=T.SPACE_1,
            tight=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
        bgcolor=T.BG_PANEL,
        border=ft.Border.all(1, border_color),
        border_radius=T.RADIUS_SHARP,
        padding=ft.Padding.only(left=T.SPACE_2, right=T.SPACE_1, top=T.SPACE_1, bottom=T.SPACE_1),
    )


def show_flow_profile_dialog(
    page: ft.Page,
    insights: Any,
    on_changed: Callable[[], None] | None = None,
    *,
    playlists: list[tuple[Any, bool]] | None = None,
    picker: Any = None,
    on_identity_changed: Callable[[], None] | None = None,
) -> ft.AlertDialog:
    """Abre el diálogo «Personalizar perfil» de Flow."""
    dirty = {"value": False}
    dlg_ref: dict[str, ft.AlertDialog | None] = {"dlg": None}
    flow = insights.flow

    def _mark_dirty() -> None:
        dirty["value"] = True

    # ── 0) Perfil local (foto y nombre) ─────────────────────────────────
    identity_state = {
        "nick": settings_store.get_profile_nick(),
        "avatar": settings_store.get_profile_avatar(),
    }

    def _avatar_preview_content() -> ft.Control:
        avatar_path = identity_state["avatar"]
        if avatar_path:
            return ft.Image(
                src=avatar_path,
                width=48,
                height=48,
                cache_width=96,
                cache_height=96,
                gapless_playback=True,
                fit=ft.BoxFit.COVER,
            )
        initial = (identity_state["nick"][:1] or "M").upper()
        return app_text(initial, size=18, color=T.ACCENT, font_family=FONT_HEADLINE_BOLD)

    avatar_box = ft.Container(
        width=48,
        height=48,
        bgcolor=T.ACCENT_HALO,
        border=ft.Border.all(1.0, T.BORDER_CONTROL),
        border_radius=T.RADIUS_SHARP,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        alignment=ft.Alignment.CENTER,
        content=_avatar_preview_content(),
    )

    def _refresh_identity_preview() -> None:
        avatar_box.content = _avatar_preview_content()
        clear_avatar_btn.disabled = not bool(identity_state["avatar"])
        safe_update(avatar_box)
        safe_update(clear_avatar_btn)

    def _save_nick(_e=None) -> None:
        raw = str(nick_field.value or "").strip()[:32]
        if raw == identity_state["nick"]:
            return
        settings_store.set_profile_nick(raw)
        identity_state["nick"] = raw
        _refresh_identity_preview()
        if on_identity_changed is not None:
            on_identity_changed()

    async def _pick_avatar(_e=None) -> None:
        if picker is None:
            return
        try:
            files = await picker.pick_files(
                allow_multiple=False,
                allowed_extensions=["png", "jpg", "jpeg", "webp"],
            )
        except Exception as exc:  # noqa: BLE001
            notify(page, t("config.common.picker_error", error=exc), kind="error")
            return
        if not files:
            return
        src = getattr(files[0], "path", None) or ""
        if not src:
            return
        saved = settings_store.save_profile_avatar_from_file(src)
        if saved:
            identity_state["avatar"] = saved
            _refresh_identity_preview()
            notify(page, t("config.profile.avatar_updated"), kind="success")
            if on_identity_changed is not None:
                on_identity_changed()

    def _clear_avatar(_e=None) -> None:
        settings_store.clear_profile_avatar()
        identity_state["avatar"] = ""
        _refresh_identity_preview()
        if on_identity_changed is not None:
            on_identity_changed()

    nick_field = app_text_field(
        value=identity_state["nick"],
        hint_text=t("flow.profile.nick_hint"),
        expand=True,
        on_submit=_save_nick,
        on_blur=_save_nick,
    )
    pick_avatar_btn = _ghost_btn(
        t("flow.profile.photo_btn"),
        PIcons.IMAGE,
        _pick_avatar,
        height=34,
        disabled=picker is None,
    )
    clear_avatar_btn = _ghost_btn(
        t("flow.profile.remove_photo_btn"),
        PIcons.TRASH,
        _clear_avatar,
        height=34,
        disabled=not bool(identity_state["avatar"]),
    )
    identity_section = _section_card(
        t("flow.profile.identity_title"),
        [
            ft.Row(
                [avatar_box, nick_field],
                spacing=T.SPACE_3,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Row(
                [pick_avatar_btn, clear_avatar_btn],
                spacing=T.SPACE_2,
                tight=True,
            ),
        ],
    )

    # ── a) Fuentes de Flow ──────────────────────────────────────────────
    sources = settings_store.get_flow_sources()
    source_rows: list[ft.Control] = []

    def _make_source_switch(key: str, label_key: str) -> ft.Control:
        switch = app_switch(
            value=bool(sources.get(key, True)),
            on_change=lambda e, k=key: _on_source_toggle(k, bool(e.control.value)),
        )
        return ft.Row(
            [
                app_text(t(label_key), T.FS_BODY, T.TEXT_PRIMARY, expand=True),
                switch,
            ],
            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
            spacing=T.SPACE_2,
        )

    def _on_source_toggle(key: str, enabled: bool) -> None:
        settings_store.set_flow_source(key, enabled)
        _mark_dirty()

    connected_statsfm = "statsfm" in read_integrations()
    for key, label_key in _SOURCE_ITEMS:
        if key == "statsfm" and not connected_statsfm:
            continue
        source_rows.append(_make_source_switch(key, label_key))

    sources_section = _section_card(t("flow.profile.sources_title"), source_rows)

    # ── b) Playlists incluidas en tu perfil ─────────────────────────────
    if playlists is None and hasattr(insights, "flow_profile_playlists"):
        playlist_items = list(insights.flow_profile_playlists())
    else:
        playlist_items = list(playlists or ())

    playlist_rows: list[ft.Control] = []
    if playlist_items:
        def _on_playlist_toggle(summary: Any) -> None:
            toggle_profile_inclusion(summary)
            _mark_dirty()

        for summary, included in playlist_items:
            platform_label = (
                t("library.source.local")
                if summary.platform == LOCAL_LIBRARY_LABEL
                else summary.platform
            )
            sw = app_switch(
                value=bool(included),
                on_change=lambda _e, s=summary: _on_playlist_toggle(s),
            )
            playlist_rows.append(
                ft.Row(
                    [
                        ft.Column(
                            [
                                app_text(
                                    summary.name or summary.id,
                                    T.FS_SM,
                                    T.TEXT_PRIMARY,
                                    max_lines=1,
                                    overflow=ft.TextOverflow.ELLIPSIS,
                                ),
                                app_text(platform_label, T.FS_META, T.TEXT_MUTED),
                            ],
                            spacing=0,
                            tight=True,
                            expand=True,
                        ),
                        sw,
                    ],
                    spacing=T.SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                )
            )
        playlists_body: ft.Control = ft.Container(
            content=ft.Column(
                playlist_rows,
                spacing=T.SPACE_2,
                scroll=ft.ScrollMode.AUTO,
                tight=True,
            ),
            height=min(220, max(56, len(playlist_rows) * T.MOBILE_TOUCH_TARGET)),
        )
    else:
        playlists_body = app_text(
            t("flow.profile.playlists_empty"),
            T.FS_SM,
            T.TEXT_MUTED,
        )

    playlists_section = _section_card(t("flow.profile.playlists_title"), [playlists_body])

    # ── c) Artistas semilla, exclusiones y feedback ─────────────────────
    seed_field = app_text_field(
        label=t("flow.profile.seed_label"),
        hint_text=t("flow.profile.artist_hint"),
        expand=True,
        on_submit=lambda _e: _add_seed(),
    )
    exclude_field = app_text_field(
        label=t("flow.profile.exclude_label"),
        hint_text=t("flow.profile.artist_hint"),
        expand=True,
        on_submit=lambda _e: _add_excluded(),
    )
    seed_chips = ft.Row(wrap=True, spacing=T.SPACE_2, run_spacing=T.SPACE_2)
    excluded_chips = ft.Row(wrap=True, spacing=T.SPACE_2, run_spacing=T.SPACE_2)
    feedback_row = ft.Container(visible=False)

    def _refresh_feedback_controls() -> None:
        fb = flow.feedback()
        seeds = sorted(fb.artist_seeds, key=str.casefold)
        excluded = sorted(fb.excluded_artists, key=str.casefold)
        seed_chips.controls = (
            [_chip(name, lambda n=name: _remove_seed(n)) for name in seeds]
            if seeds
            else [app_text(t("flow.profile.seeds_empty"), T.FS_SM, T.TEXT_MUTED)]
        )
        excluded_chips.controls = (
            [_chip(name, lambda n=name: _remove_excluded(n), excluded=True) for name in excluded]
            if excluded
            else [app_text(t("flow.profile.excluded_empty"), T.FS_SM, T.TEXT_MUTED)]
        )
        hidden_count = len(fb.hidden | fb.rejected)
        feedback_row.visible = hidden_count > 0
        if hidden_count > 0:
            label = tn(
                "flow.profile.hidden_count.one",
                "flow.profile.hidden_count.other",
                hidden_count,
            )
            feedback_row.content = ft.Row(
                [
                    app_text(label, T.FS_SM, T.TEXT_MUTED),
                    _ghost_btn(
                        t("flow.profile.restore_hidden"),
                        PIcons.ARROWS_COUNTER_CLOCKWISE,
                        lambda _e: _restore_hidden(),
                        height=T.ACTION_BTN_H,
                    ),
                ],
                wrap=True,
                spacing=T.SPACE_2,
                run_spacing=T.SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
        safe_update(seed_chips)
        safe_update(excluded_chips)
        safe_update(feedback_row)

    def _add_seed() -> None:
        name = (seed_field.value or "").strip()
        if not name:
            return
        if flow.set_artist_seed(name, active=True):
            _mark_dirty()
        seed_field.value = ""
        safe_update(seed_field)
        _refresh_feedback_controls()

    def _remove_seed(name: str) -> None:
        if flow.set_artist_seed(name, active=False):
            _mark_dirty()
        _refresh_feedback_controls()

    def _add_excluded() -> None:
        name = (exclude_field.value or "").strip()
        if not name:
            return
        if flow.set_artist_excluded(name, active=True):
            _mark_dirty()
        exclude_field.value = ""
        safe_update(exclude_field)
        _refresh_feedback_controls()

    def _remove_excluded(name: str) -> None:
        if flow.set_artist_excluded(name, active=False):
            _mark_dirty()
        _refresh_feedback_controls()

    def _restore_hidden() -> None:
        count = flow.clear_track_feedback()
        if count:
            _mark_dirty()
            notify(page, t("flow.profile.restored_notice"))
        _refresh_feedback_controls()

    _refresh_feedback_controls()

    artists_section = _section_card(
        t("flow.profile.artists_title"),
        [
            ft.Row(
                [
                    seed_field,
                    _primary_btn(
                        t("flow.profile.add_btn"),
                        PIcons.PLUS,
                        lambda _e: _add_seed(),
                        height=T.ACTION_BTN_H,
                    ),
                ],
                spacing=T.SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            seed_chips,
            ft.Divider(height=1, color=T.BORDER_MUTED),
            ft.Row(
                [
                    exclude_field,
                    _ghost_btn(
                        t("flow.profile.exclude_btn"),
                        PIcons.EYE_SLASH,
                        lambda _e: _add_excluded(),
                        height=T.ACTION_BTN_H,
                    ),
                ],
                spacing=T.SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            excluded_chips,
            feedback_row,
        ],
    )

    def _close(_e=None) -> None:
        _save_nick()
        dlg = dlg_ref["dlg"]
        if dlg is not None:
            close_dialog(page, dlg)
        if dirty["value"] and on_changed is not None:
            on_changed()

    body = ft.Column(
        [
            identity_section,
            sources_section,
            playlists_section,
            artists_section,
        ],
        spacing=T.SPACE_3,
        tight=True,
    )
    actions: list[ft.Control] = [
        dialog_action(t("dialogs.common.close"), _close, kind="primary")
    ]

    dlg = app_dialog(
        t("flow.profile.dialog_title"),
        body,
        actions,
        width=460,
        icon=PIcons.SLIDERS_HORIZONTAL,
        scrollable=True,
        page=page,
    )
    dlg._on_request_close = _close
    dlg_ref["dlg"] = dlg
    show_dialog(page, dlg)
    return dlg
