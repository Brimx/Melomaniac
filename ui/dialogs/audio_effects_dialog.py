"""
ui/dialogs/audio_effects_dialog.py — Popover rápido de Audio, EQ vertical y Salida
═══════════════════════════════════════════════════════════════════════════════════
Se monta en ``page.overlay`` solo al abrirse y se retira por completo al cerrarse
(0 controles en RAM cuando está cerrado). Organizado en 3 pestañas sin scroll
(Ecualizador / Efectos / Salida), con animación ligera ``MOTION_ENTER_MS``, sombra
neutra unificada con menús contextuales, tokens ``FADER_*`` y toggles ``app_switch``.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, Callable

import flet as ft

from core.audio_effects import (
    EQ_FREQS,
    EQ_LABELS,
    EQ_MAX_DB,
    EQ_MIN_DB,
    EQ_PRESETS,
    AudioEffectsConfig,
)
from core.i18n import t
from services import settings_store
from ui.components.surfaces import apply_surface_style
from ui.components.widgets import (
    popover_shadow,
    app_switch,
    app_text,
    organize_dropdown,
    safe_update,
)
from ui.theme import tokens
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    FADER_HIT_H,
    FADER_KNOB_H,
    FADER_KNOB_W,
    FADER_TRACK_H,
    FS_META,
    FS_SM,
    MOTION_ENTER_MS,
    MOTION_HOVER_MS,
    PLAYER_BAR_H,
    RADIUS_NONE,
    RADIUS_SHARP,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    TEXT_DIM,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_PRESET_KEYS: tuple[str, ...] = (
    "flat",
    "bass_boost",
    "vocal",
    "acoustic",
    "rock",
    "electronic",
    "custom",
)

_NORMALIZE_KEYS: tuple[str, ...] = ("off", "track", "album", "dynamic")


def _preset_label(key: str) -> str:
    return t(f"player.audio.preset.{key}") if key in _PRESET_KEYS else t("player.audio.preset.custom")


def _normalize_options() -> list[tuple[str, str]]:
    return [(k, t(f"player.audio.normalize.{k}")) for k in _NORMALIZE_KEYS]

_POPOVER_MAX_W = 456
_EQ_FADER_H = 112


def audio_device_icon(device_id: str = "auto", label: str = "") -> str:
    """Devuelve el icono Phosphor adecuado según el tipo de salida de audio."""
    probe = f"{device_id} {label}".lower()
    if any(k in probe for k in ("bluetooth", "bt", "buds", "airpods", "earbuds", "bth")):
        return PIcons.BLUETOOTH
    if any(k in probe for k in ("headphone", "headset", "audífono", "audifono", "earphone", "usb", "dac")):
        return PIcons.HEADPHONES
    return PIcons.SPEAKER_HIGH


def open_audio_output_menu(page: ft.Page, player_bar: Any, event: Any = None) -> ft.Control | None:
    """Abre un menú contextual rápido estilo Apple Music para elegir dispositivo de salida."""
    from ui.components.context_menu import ContextMenuAction, show_context_menu

    cfg = player_bar.get_audio_effects()
    devices: list[tuple[str, str]] = (
        player_bar.audio.list_audio_devices()
        if callable(getattr(player_bar.audio, "list_audio_devices", None))
        else [("auto", t("player.audio.output_auto"))]
    )
    if cfg.audio_device and all(d[0] != cfg.audio_device for d in devices):
        devices.append((cfg.audio_device, cfg.audio_device))

    def _select(dev_id: str) -> None:
        cur_cfg = player_bar.get_audio_effects()
        player_bar.apply_audio_effects(replace(cur_cfg, audio_device=dev_id), persist=True)
        sync_fn = getattr(player_bar, "_sync_output_device_icon", None)
        if callable(sync_fn):
            sync_fn()

    actions: list[ContextMenuAction] = []
    for dev_id, label in devices:
        is_active = dev_id == (cfg.audio_device or "auto")
        actions.append(
            ContextMenuAction(
                f"✓  {label}" if is_active else label,
                icon=audio_device_icon(dev_id, label),
                on_click=lambda d=dev_id: _select(d),
            )
        )

    pos = getattr(event, "global_position", None) if event is not None else None
    gx = getattr(pos, "x", None) if pos is not None else getattr(event, "global_x", None)
    gy = getattr(pos, "y", None) if pos is not None else getattr(event, "global_y", None)
    menu_w = 260.0
    try:
        from ui.mobile import is_compact
        compact = bool(is_compact(page))
    except Exception:
        compact = False
    page_w = float(getattr(page, "width", None) or 1024)
    if compact or page_w < 520:
        gx = max(8.0, (page_w - menu_w) / 2.0)
    elif gx is not None:
        gx = max(8.0, float(gx) - menu_w / 2.0)
    return show_context_menu(
        page,
        actions,
        x=gx,
        y=gy,
        title=t("player.audio.output_device"),
        width=menu_w,
    )


class NeoFader(ft.Container):
    """Fader rectangular Neo-Ukiyo (horizontal o vertical) con tokens ``FADER_*``."""

    def __init__(
        self,
        *,
        value: float = 0.0,
        min_val: float = 0.0,
        max_val: float = 1.0,
        step: float | None = None,
        vertical: bool = False,
        center_zero: bool = False,
        length: float = 160.0,
        disabled: bool = False,
        tooltip: str | None = None,
        on_change: Callable | None = None,
        on_change_end: Callable | None = None,
    ) -> None:
        self._min = float(min_val)
        self._max = float(max_val)
        self._step = float(step) if step is not None and step > 0 else None
        self._vertical = bool(vertical)
        self._center_zero = bool(center_zero)
        self._length = max(48.0, float(length))
        self._disabled = bool(disabled)
        self._on_change_cb = on_change
        self._on_change_end_cb = on_change_end
        self._value = self._clamp(value)

        if self._vertical:
            hit_w, hit_h = FADER_HIT_H, self._length
            self._rail = ft.Container(
                width=FADER_TRACK_H,
                height=self._length,
                bgcolor=BG_SURFACE,
                border=ft.Border.all(0.5, BORDER_MUTED),
                border_radius=RADIUS_NONE,
                left=(hit_w - FADER_TRACK_H) / 2,
                top=0,
            )
            self._fill = ft.Container(
                width=FADER_TRACK_H,
                height=0,
                bgcolor=ACCENT,
                border_radius=RADIUS_NONE,
                left=(hit_w - FADER_TRACK_H) / 2,
                top=0,
            )
            self._knob = ft.Container(
                width=FADER_KNOB_H,
                height=FADER_KNOB_W,
                bgcolor=TEXT_PRIMARY,
                border=ft.Border.all(0.8, ACCENT),
                border_radius=RADIUS_NONE,
                left=(hit_w - FADER_KNOB_H) / 2,
                top=0,
            )
            stack_controls: list[ft.Control] = [self._rail]
            if self._center_zero:
                stack_controls.append(
                    ft.Container(
                        width=FADER_KNOB_H + 4,
                        height=1,
                        bgcolor=BORDER_MUTED,
                        left=(hit_w - (FADER_KNOB_H + 4)) / 2,
                        top=self._length / 2,
                    )
                )
            stack_controls.extend([self._fill, self._knob])
            self._stack = ft.Stack(controls=stack_controls, width=hit_w, height=hit_h)
            self._gesture = ft.GestureDetector(
                mouse_cursor=ft.MouseCursor.CLICK,
                on_tap_down=self._on_tap,
                on_vertical_drag_update=self._on_drag_update,
                on_vertical_drag_end=self._on_drag_end,
                content=self._stack,
            )
            super().__init__(
                content=self._gesture,
                width=hit_w,
                height=hit_h,
                tooltip=tooltip,
            )
        else:
            hit_w, hit_h = self._length, FADER_HIT_H
            self._rail = ft.Container(
                width=self._length,
                height=FADER_TRACK_H,
                bgcolor=BG_SURFACE,
                border=ft.Border.all(0.5, BORDER_MUTED),
                border_radius=RADIUS_NONE,
                left=0,
                top=(hit_h - FADER_TRACK_H) / 2,
            )
            self._fill = ft.Container(
                width=0,
                height=FADER_TRACK_H,
                bgcolor=ACCENT,
                border_radius=RADIUS_NONE,
                left=0,
                top=(hit_h - FADER_TRACK_H) / 2,
            )
            self._knob = ft.Container(
                width=FADER_KNOB_W,
                height=FADER_KNOB_H,
                bgcolor=TEXT_PRIMARY,
                border=ft.Border.all(0.8, ACCENT),
                border_radius=RADIUS_NONE,
                left=0,
                top=(hit_h - FADER_KNOB_H) / 2,
            )
            stack_controls = [self._rail]
            if self._center_zero:
                stack_controls.append(
                    ft.Container(
                        width=1,
                        height=FADER_KNOB_H + 4,
                        bgcolor=BORDER_MUTED,
                        left=self._length / 2,
                        top=(hit_h - (FADER_KNOB_H + 4)) / 2,
                    )
                )
            stack_controls.extend([self._fill, self._knob])
            self._stack = ft.Stack(controls=stack_controls, width=hit_w, height=hit_h)
            self._gesture = ft.GestureDetector(
                mouse_cursor=ft.MouseCursor.CLICK,
                on_tap_down=self._on_tap,
                on_horizontal_drag_update=self._on_drag_update,
                on_horizontal_drag_end=self._on_drag_end,
                content=self._stack,
            )
            super().__init__(
                content=self._gesture,
                width=hit_w,
                height=hit_h,
                tooltip=tooltip,
            )

        self._sync_visuals()

    def _clamp(self, val: float) -> float:
        try:
            v = float(val)
        except (TypeError, ValueError):
            v = self._min
        v = max(self._min, min(self._max, v))
        if self._step is not None:
            v = round((v - self._min) / self._step) * self._step + self._min
            v = max(self._min, min(self._max, round(v, 4)))
        return v

    @property
    def value(self) -> float:
        return self._value

    @value.setter
    def value(self, val: float) -> None:
        self._value = self._clamp(val)
        self._sync_visuals()

    @property
    def disabled(self) -> bool:
        return self._disabled

    @disabled.setter
    def disabled(self, val: bool) -> None:
        self._disabled = bool(val)
        self._sync_visuals()

    def _ratio(self) -> float:
        span = self._max - self._min
        if span <= 0:
            return 0.0
        return max(0.0, min(1.0, (self._value - self._min) / span))

    def _sync_visuals(self) -> None:
        r = self._ratio()
        active_col = TEXT_DIM if self._disabled else ACCENT
        knob_bg = TEXT_MUTED if self._disabled else TEXT_PRIMARY
        self._fill.bgcolor = active_col
        self._knob.bgcolor = knob_bg
        self._knob.border = ft.Border.all(0.8, active_col)
        self.opacity = 0.45 if self._disabled else 1.0

        if self._vertical:
            usable = max(0.0, self._length - FADER_KNOB_W)
            knob_top = max(0.0, min(usable, usable * (1.0 - r)))
            self._knob.top = knob_top
            if self._center_zero:
                mid = self._length / 2.0
                pos = self._length * (1.0 - r)
                self._fill.top = min(mid, pos)
                self._fill.height = max(0.0, abs(mid - pos))
            else:
                pos = self._length * (1.0 - r)
                self._fill.top = pos
                self._fill.height = max(0.0, self._length - pos)
        else:
            usable = max(0.0, self._length - FADER_KNOB_W)
            knob_left = max(0.0, min(usable, usable * r))
            self._knob.left = knob_left
            if self._center_zero:
                mid = self._length / 2.0
                pos = self._length * r
                self._fill.left = min(mid, pos)
                self._fill.width = max(0.0, abs(pos - mid))
            else:
                self._fill.left = 0.0
                self._fill.width = max(0.0, self._length * r)

    def _value_from_event(self, e) -> float | None:
        loc = getattr(e, "local_position", None)
        if self._vertical:
            y = getattr(loc, "y", None) if loc is not None else getattr(e, "local_y", None)
            if y is None:
                return None
            r = 1.0 - max(0.0, min(1.0, float(y) / self._length))
        else:
            x = getattr(loc, "x", None) if loc is not None else getattr(e, "local_x", None)
            if x is None:
                return None
            r = max(0.0, min(1.0, float(x) / self._length))
        return self._clamp(self._min + r * (self._max - self._min))

    def _emit(self, val: float, *, end: bool = False) -> None:
        if self._disabled:
            return
        self.value = val
        safe_update(self)
        ev = SimpleNamespace(control=self)
        if callable(self._on_change_cb):
            self._on_change_cb(ev)
        if end and callable(self._on_change_end_cb):
            self._on_change_end_cb(ev)

    def _on_tap(self, e) -> None:
        val = self._value_from_event(e)
        if val is not None:
            self._emit(val, end=True)

    def _on_drag_update(self, e) -> None:
        val = self._value_from_event(e)
        if val is not None:
            self._emit(val, end=False)

    def _on_drag_end(self, _e) -> None:
        if not self._disabled and callable(self._on_change_end_cb):
            self._on_change_end_cb(SimpleNamespace(control=self))


def _detach_popover(page: ft.Page, player_bar: Any, target: ft.Control | None = None) -> None:
    existing = target or getattr(player_bar, "_audio_popover", None)
    if existing is None:
        return
    if getattr(player_bar, "_audio_popover", None) is existing:
        player_bar._audio_popover = None
    overlay = getattr(page, "overlay", None)
    if isinstance(overlay, list) and existing in overlay:
        try:
            overlay.remove(existing)
        except ValueError:
            pass
        safe_update(page)


def _close_existing_popover(page: ft.Page, player_bar: Any, *, animate: bool = False) -> bool:
    """Cierra el popover si ya estaba montado. Devuelve ``True`` si se cerró."""
    existing = getattr(player_bar, "_audio_popover", None)
    if existing is None:
        return False
    player_bar._audio_popover = None
    card = getattr(existing, "_card_ref", None)
    run_task = getattr(page, "run_task", None)
    if animate and card is not None and callable(run_task):
        card.opacity = 0.0
        card.offset = ft.Offset(0, 0.04)
        safe_update(card)

        async def _finish_close() -> None:
            await asyncio.sleep(MOTION_ENTER_MS / 1000.0)
            _detach_popover(page, player_bar, existing)

        try:
            run_task(_finish_close)
            return True
        except Exception:
            pass
    _detach_popover(page, player_bar, existing)
    return True


def open_audio_effects_dialog(page: ft.Page, player_bar: Any) -> ft.Control | None:
    """Alterna el popover flotante con 3 pestañas (Ecualizador / Efectos / Salida)."""
    if _close_existing_popover(page, player_bar, animate=True):
        return None

    try:
        from ui.mobile import is_compact
        compact = bool(is_compact(page))
    except Exception:
        compact = False
    page_w = float(getattr(page, "width", None) or 1024)
    popover_w = min(_POPOVER_MAX_W, max(300.0, page_w - SPACE_4 * 2)) if (compact or page_w < 520) else float(_POPOVER_MAX_W)
    inner_w = popover_w - (SPACE_3 * 2)
    eq_col_w = max(24.0, (inner_w - SPACE_2 * 2 - SPACE_1 * 9) / 10.0)

    state_ref: list[AudioEffectsConfig] = [player_bar.get_audio_effects()]
    active_tab: list[str] = ["eq"]
    has_mpv = callable(getattr(player_bar.audio, "apply_effects", None))
    devices: list[tuple[str, str]] = (
        player_bar.audio.list_audio_devices()
        if callable(getattr(player_bar.audio, "list_audio_devices", None))
        else [("auto", t("player.audio.output_auto"))]
    )
    if state_ref[0].audio_device and all(d[0] != state_ref[0].audio_device for d in devices):
        devices.append((state_ref[0].audio_device, state_ref[0].audio_device))

    def _commit(cfg: AudioEffectsConfig) -> None:
        state_ref[0] = cfg
        player_bar.apply_audio_effects(cfg, persist=True)

    def _ab_short_label() -> str:
        a_ms = getattr(player_bar, "_ab_a_ms", None)
        b_ms = getattr(player_bar, "_ab_b_ms", None)
        if a_ms is not None and b_ms is not None:
            return "A–B"
        if a_ms is not None:
            return "A–"
        return "A-B"

    ab_pill_txt = app_text(
        _ab_short_label(),
        size=FS_META,
        color=ACCENT if getattr(player_bar, "_ab_a_ms", None) is not None else TEXT_MUTED,
        font_family=mono_family("medium"),
    )

    def _sync_ab_pill() -> None:
        active = getattr(player_bar, "_ab_a_ms", None) is not None
        ab_pill_txt.value = _ab_short_label()
        ab_pill_txt.color = ACCENT if active else TEXT_MUTED
        ab_pill.border = ft.Border.all(0.8, ACCENT if active else BORDER_MUTED)
        safe_update(ab_pill)

    def _on_ab_click(_e=None) -> None:
        fn = getattr(player_bar, "_on_ab_repeat_click", None)
        if callable(fn):
            fn()
            _sync_ab_pill()

    ab_pill = ft.Container(
        content=ab_pill_txt,
        height=26,
        padding=ft.Padding.symmetric(horizontal=SPACE_2),
        border=ft.Border.all(0.8, ACCENT if getattr(player_bar, "_ab_a_ms", None) is not None else BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        alignment=ft.Alignment.CENTER,
        ink=True,
        tooltip=t("player.audio.ab_tooltip"),
        on_click=_on_ab_click,
    )

    _compact_dd_pad = ft.Padding.symmetric(horizontal=10, vertical=4)

    # ── Constructores por pestaña (solo 1 montada a la vez) ────────────
    def _build_eq_tab() -> ft.Control:
        cfg = state_ref[0]
        band_faders: list[NeoFader] = []
        band_val_txts: list[ft.Text] = []

        def _on_eq_toggle(e) -> None:
            enabled = bool(e.control.value)
            for f in band_faders:
                f.disabled = (not enabled) or (not has_mpv)
            preset_btn_box.opacity = 1.0 if (enabled and has_mpv) else 0.45
            _commit(replace(state_ref[0], eq_enabled=enabled))
            safe_update(tab_host)

        eq_switch = app_switch(
            value=cfg.eq_enabled,
            label="",
            disabled=not has_mpv,
            on_change=_on_eq_toggle,
        )

        preset_val_txt = app_text(
            _preset_label(cfg.eq_preset),
            size=FS_SM,
            color=TEXT_PRIMARY,
            font_family=FONT_TEXT,
            expand=True,
        )

        def _apply_preset(key: str) -> None:
            if key not in EQ_PRESETS:
                return
            nxt = state_ref[0].with_preset(key)
            for idx, val in enumerate(nxt.eq_bands):
                band_faders[idx].value = val
                band_val_txts[idx].value = f"{val:+.0f}"
            preset_val_txt.value = _preset_label(key)
            _commit(nxt)
            safe_update(tab_host)

        def _open_preset_menu(e) -> None:
            if not has_mpv or not state_ref[0].eq_enabled:
                return
            from ui.components.context_menu import ContextMenuAction, show_context_menu

            cur_key = state_ref[0].eq_preset
            acts = [
                ContextMenuAction(
                    f"✓  {_preset_label(k)}" if k == cur_key else _preset_label(k),
                    on_click=lambda pk=k: _apply_preset(pk),
                )
                for k in EQ_PRESETS.keys()
            ]
            pos = getattr(e, "global_position", None)
            gx = getattr(pos, "x", None) if pos is not None else getattr(e, "global_x", None)
            gy = getattr(pos, "y", None) if pos is not None else getattr(e, "global_y", None)
            show_context_menu(page, acts, x=gx, y=gy, title=t("player.audio.preset_hint"), width=196)

        preset_btn_box = ft.Container(
            height=30,
            padding=ft.Padding.symmetric(horizontal=SPACE_2),
            bgcolor=BG_SURFACE,
            border=ft.Border.all(0.8, BORDER_CONTROL),
            border_radius=RADIUS_SHARP,
            opacity=1.0 if (has_mpv and cfg.eq_enabled) else 0.45,
            alignment=ft.Alignment.CENTER_LEFT,
            content=ft.Row(
                controls=[
                    preset_val_txt,
                    app_icon(PIcons.CARET_DOWN, size=14, color=TEXT_MUTED),
                ],
                spacing=SPACE_1,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
        preset_wrap = ft.GestureDetector(
            mouse_cursor=ft.MouseCursor.CLICK,
            on_tap_down=_open_preset_menu,
            expand=True,
            content=preset_btn_box,
        )

        def _make_band_handler(band_idx: int):
            def _on_band_change(e) -> None:
                val = round(float(e.control.value), 1)
                band_val_txts[band_idx].value = f"{val:+.0f}"
                safe_update(band_val_txts[band_idx])

            def _on_band_end(e) -> None:
                val = round(float(e.control.value), 1)
                bands = list(state_ref[0].eq_bands)
                bands[band_idx] = val
                nxt = replace(state_ref[0], eq_bands=tuple(bands), eq_preset="custom")
                preset_val_txt.value = _preset_label("custom")
                _commit(nxt)
                safe_update(preset_val_txt)

            return _on_band_change, _on_band_end

        band_cols: list[ft.Control] = []
        for idx, (_freq, label) in enumerate(zip(EQ_FREQS, EQ_LABELS)):
            cur_val = cfg.eq_bands[idx]
            on_chg, on_end = _make_band_handler(idx)
            val_txt = app_text(
                f"{cur_val:+.0f}",
                size=FS_META,
                color=TEXT_PRIMARY,
                font_family=mono_family("regular"),
                text_align=ft.TextAlign.CENTER,
            )
            fader = NeoFader(
                value=cur_val,
                min_val=EQ_MIN_DB,
                max_val=EQ_MAX_DB,
                step=1.0,
                vertical=True,
                center_zero=True,
                length=_EQ_FADER_H,
                disabled=(not has_mpv) or (not cfg.eq_enabled),
                tooltip=f"{label} Hz",
                on_change=on_chg,
                on_change_end=on_end,
            )
            freq_txt = app_text(
                label,
                size=FS_META,
                color=TEXT_MUTED,
                font_family=mono_family("regular"),
                text_align=ft.TextAlign.CENTER,
            )
            band_faders.append(fader)
            band_val_txts.append(val_txt)
            band_cols.append(
                ft.Column(
                    controls=[val_txt, fader, freq_txt],
                    spacing=SPACE_1,
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    width=eq_col_w,
                    tight=True,
                )
            )

        return ft.Container(
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[eq_switch, preset_wrap],
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=SPACE_2,
                    ),
                    ft.Row(
                        controls=band_cols,
                        spacing=SPACE_1,
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_3,
                tight=True,
            ),
            padding=ft.Padding.all(SPACE_2),
            bgcolor=BG_INSET,
            border=ft.Border.all(0.5, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )

    def _build_fx_tab() -> ft.Control:
        cfg = state_ref[0]
        slider_len = max(120.0, inner_w - 150.0)

        speed_txt = app_text(
            f"{cfg.speed:.2f}×",
            size=FS_META,
            color=TEXT_PRIMARY,
            font_family=mono_family("medium"),
            width=48,
            text_align=ft.TextAlign.RIGHT,
        )
        speed_fader = NeoFader(
            value=cfg.speed,
            min_val=0.5,
            max_val=2.0,
            step=0.05,
            length=slider_len,
            disabled=not has_mpv,
            tooltip=t("player.audio.speed_tooltip"),
            on_change=lambda e: (setattr(speed_txt, "value", f"{float(e.control.value):.2f}×"), safe_update(speed_txt)),
            on_change_end=lambda e: _commit(replace(state_ref[0], speed=round(float(e.control.value), 2))),
        )

        def _fmt_bal(v: float) -> str:
            if abs(v) < 0.03:
                return t("player.audio.balance_center")
            pct = int(round(abs(v) * 100))
            return f"L {pct}%" if v < 0 else f"R {pct}%"

        bal_txt = app_text(
            _fmt_bal(cfg.balance),
            size=FS_META,
            color=TEXT_PRIMARY,
            font_family=mono_family("medium"),
            width=48,
            text_align=ft.TextAlign.RIGHT,
        )

        def _on_bal_end(e) -> None:
            v = round(float(e.control.value), 2)
            if abs(v) < 0.03:
                v = 0.0
                bal_fader.value = 0.0
                bal_txt.value = t("player.audio.balance_center")
                safe_update(bal_fader)
                safe_update(bal_txt)
            _commit(replace(state_ref[0], balance=v))

        bal_fader = NeoFader(
            value=cfg.balance,
            min_val=-1.0,
            max_val=1.0,
            step=0.05,
            center_zero=True,
            length=slider_len,
            disabled=not has_mpv,
            tooltip=t("player.audio.balance_tooltip"),
            on_change=lambda e: (setattr(bal_txt, "value", _fmt_bal(float(e.control.value))), safe_update(bal_txt)),
            on_change_end=_on_bal_end,
        )

        sliders_box = ft.Container(
            content=ft.Column(
                controls=[
                    ft.Row(
                        controls=[
                            app_text(t("player.audio.speed"), size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT, width=68),
                            speed_fader,
                            speed_txt,
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                    ft.Row(
                        controls=[
                            app_text(t("player.audio.balance"), size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT, width=68),
                            bal_fader,
                            bal_txt,
                        ],
                        spacing=SPACE_2,
                        vertical_alignment=ft.CrossAxisAlignment.CENTER,
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            ),
            padding=ft.Padding.all(SPACE_2),
            bgcolor=BG_INSET,
            border=ft.Border.all(0.5, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )

        toggles_box = ft.Container(
            content=ft.Column(
                controls=[
                    app_switch(
                        value=cfg.pitch_correction,
                        label=t("player.audio.pitch_correction"),
                        disabled=not has_mpv,
                        on_change=lambda e: _commit(replace(state_ref[0], pitch_correction=bool(e.control.value))),
                    ),
                    app_switch(
                        value=cfg.mono,
                        label=t("player.audio.mono"),
                        disabled=not has_mpv,
                        on_change=lambda e: _commit(replace(state_ref[0], mono=bool(e.control.value))),
                    ),
                ],
                spacing=SPACE_2,
                tight=True,
            ),
            padding=ft.Padding.all(SPACE_2),
            bgcolor=BG_INSET,
            border=ft.Border.all(0.5, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )

        return ft.Column(controls=[sliders_box, toggles_box], spacing=SPACE_2, tight=True)

    def _build_output_tab() -> ft.Control:
        cfg = state_ref[0]
        dd_w = inner_w - SPACE_2 * 2

        def _on_fade_select(e) -> None:
            try:
                sec = int(getattr(e.control, "value", 0) or 0)
            except (TypeError, ValueError):
                sec = 0
            settings_store.set_fade_seconds(sec)

        device_dd = organize_dropdown(
            options=devices,
            value=cfg.audio_device,
            label=t("player.audio.output_device"),
            width=dd_w,
            content_padding=_compact_dd_pad,
            on_select=lambda e: (
                _commit(replace(state_ref[0], audio_device=str(e.control.value or "auto"))),
                getattr(player_bar, "_sync_output_device_icon", lambda: None)(),
            ),
            disabled=not has_mpv,
        )
        norm_dd = organize_dropdown(
            options=_normalize_options(),
            value=cfg.normalize_mode,
            label=t("player.audio.normalize_label"),
            width=dd_w,
            content_padding=_compact_dd_pad,
            on_select=lambda e: _commit(replace(state_ref[0], normalize_mode=str(e.control.value or "off"))),
            disabled=not has_mpv,
        )
        fade_dd = organize_dropdown(
            options=[("0", t("config.playback.fade.off")), ("1", "1 s"), ("2", "2 s"), ("3", "3 s")],
            value=str(settings_store.get_fade_seconds()),
            label=t("config.playback.audio.fade_label"),
            width=dd_w,
            content_padding=_compact_dd_pad,
            on_select=_on_fade_select,
        )
        return ft.Container(
            content=ft.Column(controls=[device_dd, norm_dd, fade_dd], spacing=SPACE_3, tight=True),
            padding=ft.Padding.all(SPACE_2),
            bgcolor=BG_INSET,
            border=ft.Border.all(0.5, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
        )

    # ── Barra de pestañas (1 sola vista montada con transición sutil) ──
    tab_host = ft.Container(
        opacity=1.0,
        offset=ft.Offset(0, 0),
        animate_opacity=ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT),
        animate_offset=ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT),
    )
    tab_buttons: dict[str, tuple[ft.Container, ft.Text]] = {}
    tab_anim_gen: list[int] = [0]

    def _render_tab(*, animate: bool = False) -> None:
        key = active_tab[0]
        if key == "eq":
            tab_host.content = _build_eq_tab()
        elif key == "fx":
            tab_host.content = _build_fx_tab()
        else:
            tab_host.content = _build_output_tab()
        for k, (btn, txt) in tab_buttons.items():
            sel = k == key
            btn.bgcolor = BG_SURFACE if sel else ft.Colors.TRANSPARENT
            btn.border = ft.Border.all(0.8, ACCENT if sel else BORDER_MUTED)
            txt.color = TEXT_PRIMARY if sel else TEXT_MUTED
        safe_update(tab_bar)
        run_fn = getattr(page, "run_task", None)
        if animate and callable(run_fn):
            tab_anim_gen[0] += 1
            gen = tab_anim_gen[0]
            tab_host.opacity = 0.0
            tab_host.offset = ft.Offset(0, 0.08)
            safe_update(tab_host)

            async def _reveal_tab() -> None:
                await asyncio.sleep(0.028)
                if tab_anim_gen[0] == gen and getattr(player_bar, "_audio_popover", None) is not None:
                    tab_host.opacity = 1.0
                    tab_host.offset = ft.Offset(0, 0)
                    safe_update(tab_host)

            try:
                run_fn(_reveal_tab)
                return
            except Exception:
                tab_host.opacity = 1.0
                tab_host.offset = ft.Offset(0, 0)
        safe_update(tab_host)

    def _make_tab_btn(key: str, label: str) -> ft.Container:
        txt = app_text(label, size=FS_META, color=TEXT_MUTED, font_family=FONT_HEADLINE)
        btn = ft.Container(
            content=txt,
            height=28,
            padding=ft.Padding.symmetric(horizontal=SPACE_3),
            border_radius=RADIUS_SHARP,
            alignment=ft.Alignment.CENTER,
            ink=True,
            expand=True,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_click=lambda _e, k=key: (
                (active_tab.__setitem__(0, k), _render_tab(animate=True))
                if active_tab[0] != k
                else None
            ),
        )
        tab_buttons[key] = (btn, txt)
        return btn

    tab_bar = ft.Row(
        controls=[
            _make_tab_btn("eq", t("player.audio.tab_eq")),
            _make_tab_btn("fx", t("player.audio.tab_fx")),
            _make_tab_btn("out", t("player.audio.tab_output")),
        ],
        spacing=SPACE_1,
    )

    def _reset_all(_e) -> None:
        _commit(replace(AudioEffectsConfig(), audio_device=state_ref[0].audio_device))
        _render_tab()

    def _close(_e=None) -> None:
        _close_existing_popover(page, player_bar, animate=True)

    header = ft.Row(
        controls=[
            app_icon(PIcons.EQUALIZER, size=16, color=ACCENT),
            app_text(t("player.audio.title"), size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
            ft.Container(expand=True),
            ab_pill,
            app_icon_button(
                glyph=PIcons.ARROWS_CLOCKWISE,
                size=15,
                icon_color=TEXT_MUTED,
                tooltip=t("player.audio.reset_tooltip"),
                on_click=_reset_all,
                disabled=not has_mpv,
                width=28,
                height=28,
            ),
            app_icon_button(
                glyph=PIcons.X,
                size=15,
                icon_color=TEXT_MUTED,
                tooltip=t("player.audio.close_tooltip"),
                on_click=_close,
                width=28,
                height=28,
            ),
        ],
        spacing=SPACE_1,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    banner: list[ft.Control] = []
    if not has_mpv:
        banner.append(
            ft.Container(
                content=app_text(
                    t("player.audio.requires_engine"),
                    size=FS_META,
                    color=TEXT_MUTED,
                    font_family=FONT_TEXT,
                ),
                padding=ft.Padding.symmetric(horizontal=SPACE_2, vertical=SPACE_1),
                bgcolor=BG_SURFACE,
                border=ft.Border.all(0.5, BORDER_MUTED),
                border_radius=RADIUS_SHARP,
            )
        )

    _render_tab()

    card_pos: dict[str, Any] = (
        {"left": max(SPACE_2, (page_w - popover_w) / 2), "bottom": PLAYER_BAR_H + SPACE_2}
        if (compact or page_w < 520)
        else {"right": SPACE_4, "bottom": PLAYER_BAR_H + SPACE_2}
    )

    run_task = getattr(page, "run_task", None)
    animate_in = callable(run_task)
    card = ft.Container(
        content=ft.Column(controls=[header, tab_bar, *banner, tab_host], spacing=SPACE_2, tight=True),
        width=popover_w,
        padding=ft.Padding.all(SPACE_3),
        bgcolor=BG_PANEL,
        border=ft.Border.all(0.8, BORDER_LIGHT),
        border_radius=RADIUS_SHARP,
        shadow=popover_shadow(),
        opacity=0.0 if animate_in else 1.0,
        offset=ft.Offset(0, 0.04) if animate_in else ft.Offset(0, 0),
        animate_opacity=ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT),
        animate_offset=ft.Animation(MOTION_ENTER_MS, ft.AnimationCurve.EASE_OUT),
        **card_pos,
    )
    if tokens.ACTIVE_GLASS_EFFECT:
        apply_surface_style(card, kind="popover")

    backdrop = ft.GestureDetector(
        on_tap=_close,
        left=0,
        top=0,
        right=0,
        bottom=0,
        content=ft.Container(bgcolor=ft.Colors.TRANSPARENT),
    )

    popover = ft.Stack(
        controls=[backdrop, card],
        left=0,
        top=0,
        right=0,
        bottom=0,
    )
    popover._card_ref = card  # type: ignore[attr-defined]
    player_bar._audio_popover = popover
    overlay = getattr(page, "overlay", None)
    if isinstance(overlay, list):
        overlay.append(popover)
        safe_update(page)
        if animate_in:
            async def _animate_open() -> None:
                await asyncio.sleep(0.015)
                if getattr(player_bar, "_audio_popover", None) is popover:
                    card.opacity = 1.0
                    card.offset = ft.Offset(0, 0)
                    safe_update(card)

            try:
                run_task(_animate_open)
            except Exception:
                card.opacity = 1.0
                card.offset = ft.Offset(0, 0)
                safe_update(card)
    return popover


toggle_audio_effects_popover = open_audio_effects_dialog
