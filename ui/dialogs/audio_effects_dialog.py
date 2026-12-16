"""
ui/dialogs/audio_effects_dialog.py — Popover rápido de Audio, EQ vertical y Salida
═══════════════════════════════════════════════════════════════════════════════════
Se monta en ``page.overlay`` solo al abrirse y se retira por completo al cerrarse
(0 controles en RAM cuando está cerrado). Reutiliza los tokens Neo-Ukiyo del
fader de volumen (``FADER_*``) y los toggles cuadrados ``app_switch``.
"""

from __future__ import annotations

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
from ui.components.widgets import (
    _ghost_btn,
    app_switch,
    app_text,
    organize_dropdown,
    safe_update,
    section_label,
)
from ui.theme.fonts import FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BG_SURFACE,
    BORDER_MUTED,
    FADER_HIT_H,
    FADER_KNOB_H,
    FADER_KNOB_W,
    FADER_TRACK_H,
    FS_META,
    FS_SM,
    PLAYER_BAR_H,
    RADIUS_NONE,
    RADIUS_SHARP,
    SHADOW_INK,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    TEXT_DIM,
    TEXT_MUTED,
    TEXT_PRIMARY,
)

_PRESET_LABELS: dict[str, str] = {
    "flat": "Plano",
    "bass_boost": "Bass Boost",
    "vocal": "Vocal",
    "acoustic": "Acústico",
    "rock": "Rock",
    "electronic": "Electrónica",
    "custom": "Personalizado",
}

_NORMALIZE_LABELS: dict[str, str] = {
    "off": "Desactivada",
    "track": "ReplayGain (pista)",
    "album": "ReplayGain (álbum)",
    "dynamic": "Dinámica (streams)",
}

_POPOVER_W = 456
_EQ_FADER_H = 104
_EQ_COL_W = 36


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
            # r=1 arriba (top=0), r=0 abajo (top=usable)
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


def _section_card(title: str, controls: list[ft.Control]) -> ft.Container:
    return ft.Container(
        content=ft.Column(
            controls=[section_label(title), *controls],
            spacing=SPACE_2,
            tight=True,
        ),
        padding=ft.Padding.all(SPACE_3),
        bgcolor=BG_INSET,
        border=ft.Border.all(0.5, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
    )


def _close_existing_popover(page: ft.Page, player_bar: Any) -> bool:
    """Cierra el popover si ya estaba montado. Devuelve ``True`` si se cerró."""
    existing = getattr(player_bar, "_audio_popover", None)
    if existing is None:
        return False
    player_bar._audio_popover = None
    overlay = getattr(page, "overlay", None)
    if isinstance(overlay, list) and existing in overlay:
        try:
            overlay.remove(existing)
        except ValueError:
            pass
        safe_update(page)
    return True


def open_audio_effects_dialog(page: ft.Page, player_bar: Any) -> ft.Control | None:
    """Alterna el popover flotante anclado de Audio, EQ vertical y Salida."""
    if _close_existing_popover(page, player_bar):
        return None

    state_ref: list[AudioEffectsConfig] = [player_bar.get_audio_effects()]
    has_mpv = callable(getattr(player_bar.audio, "apply_effects", None))
    devices: list[tuple[str, str]] = (
        player_bar.audio.list_audio_devices()
        if callable(getattr(player_bar.audio, "list_audio_devices", None))
        else [("auto", "Automático (sistema)")]
    )
    if state_ref[0].audio_device and all(d[0] != state_ref[0].audio_device for d in devices):
        devices.append((state_ref[0].audio_device, state_ref[0].audio_device))

    band_faders: list[NeoFader] = []
    band_val_txts: list[ft.Text] = []
    inner_w = _POPOVER_W - (SPACE_3 * 4)

    def _commit(cfg: AudioEffectsConfig) -> None:
        state_ref[0] = cfg
        player_bar.apply_audio_effects(cfg, persist=True)

    # ── 1. Salida y dinámica (desplegables agrupados) ──────────────────
    device_dd = organize_dropdown(
        options=devices,
        value=state_ref[0].audio_device,
        label="Dispositivo de salida",
        width=inner_w,
        on_select=lambda e: _commit(replace(state_ref[0], audio_device=str(e.control.value or "auto"))),
        disabled=not has_mpv,
    )
    norm_dd = organize_dropdown(
        options=list(_NORMALIZE_LABELS.items()),
        value=state_ref[0].normalize_mode,
        label="Normalización de volumen",
        width=inner_w,
        on_select=lambda e: _commit(replace(state_ref[0], normalize_mode=str(e.control.value or "off"))),
        disabled=not has_mpv,
    )

    # ── 2. Ecualizador vertical de 10 bandas ───────────────────────────
    def _on_eq_toggle(e) -> None:
        enabled = bool(e.control.value)
        for f in band_faders:
            f.disabled = (not enabled) or (not has_mpv)
        preset_dd.disabled = (not enabled) or (not has_mpv)
        _commit(replace(state_ref[0], eq_enabled=enabled))
        safe_update(eq_card)

    eq_switch = app_switch(
        value=state_ref[0].eq_enabled,
        label="Activar EQ",
        disabled=not has_mpv,
        on_change=_on_eq_toggle,
    )

    def _on_preset_select(e) -> None:
        key = str(e.control.value or "flat")
        if key not in EQ_PRESETS:
            return
        cfg = state_ref[0].with_preset(key)
        for idx, val in enumerate(cfg.eq_bands):
            band_faders[idx].value = val
            band_val_txts[idx].value = f"{val:+.0f}"
        _commit(cfg)
        safe_update(eq_card)

    preset_dd = organize_dropdown(
        options=list(_PRESET_LABELS.items()),
        value=state_ref[0].eq_preset,
        label="Preset",
        width=188,
        on_select=_on_preset_select,
        disabled=(not has_mpv) or (not state_ref[0].eq_enabled),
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
            cfg = replace(state_ref[0], eq_bands=tuple(bands), eq_preset="custom")
            preset_dd.value = "custom"
            _commit(cfg)
            safe_update(preset_dd)

        return _on_band_change, _on_band_end

    band_cols: list[ft.Control] = []
    for idx, (_freq, label) in enumerate(zip(EQ_FREQS, EQ_LABELS)):
        cur_val = state_ref[0].eq_bands[idx]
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
            disabled=(not has_mpv) or (not state_ref[0].eq_enabled),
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
                width=_EQ_COL_W,
                tight=True,
            )
        )

    eq_card = _section_card(
        "ECUALIZADOR",
        [
            ft.Row(
                controls=[eq_switch, ft.Container(expand=True), preset_dd],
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
    )

    # ── 3. Reproducción y mezcla (solo faders horizontales) ────────────
    speed_txt = app_text(
        f"{state_ref[0].speed:.2f}×",
        size=FS_META,
        color=TEXT_PRIMARY,
        font_family=mono_family("medium"),
        width=48,
        text_align=ft.TextAlign.RIGHT,
    )

    def _on_speed_change(e) -> None:
        speed_txt.value = f"{float(e.control.value):.2f}×"
        safe_update(speed_txt)

    def _on_speed_end(e) -> None:
        _commit(replace(state_ref[0], speed=round(float(e.control.value), 2)))

    speed_fader = NeoFader(
        value=state_ref[0].speed,
        min_val=0.5,
        max_val=2.0,
        step=0.05,
        length=inner_w - 132,
        disabled=not has_mpv,
        tooltip="Velocidad de reproducción",
        on_change=_on_speed_change,
        on_change_end=_on_speed_end,
    )

    def _fmt_balance(val: float) -> str:
        if abs(val) < 0.03:
            return "Centro"
        pct = int(round(abs(val) * 100))
        return f"L {pct}%" if val < 0 else f"R {pct}%"

    balance_txt = app_text(
        _fmt_balance(state_ref[0].balance),
        size=FS_META,
        color=TEXT_PRIMARY,
        font_family=mono_family("medium"),
        width=48,
        text_align=ft.TextAlign.RIGHT,
    )

    def _on_balance_change(e) -> None:
        balance_txt.value = _fmt_balance(float(e.control.value))
        safe_update(balance_txt)

    def _on_balance_end(e) -> None:
        val = round(float(e.control.value), 2)
        if abs(val) < 0.03:
            val = 0.0
            balance_fader.value = 0.0
            balance_txt.value = "Centro"
            safe_update(balance_fader)
            safe_update(balance_txt)
        _commit(replace(state_ref[0], balance=val))

    balance_fader = NeoFader(
        value=state_ref[0].balance,
        min_val=-1.0,
        max_val=1.0,
        step=0.05,
        center_zero=True,
        length=inner_w - 132,
        disabled=not has_mpv,
        tooltip="Balance izquierdo / derecho",
        on_change=_on_balance_change,
        on_change_end=_on_balance_end,
    )

    sliders_card = _section_card(
        "REPRODUCCIÓN Y MEZCLA",
        [
            ft.Row(
                controls=[
                    app_text("Velocidad", size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT, width=72),
                    speed_fader,
                    speed_txt,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Row(
                controls=[
                    app_text("Balance", size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT, width=72),
                    balance_fader,
                    balance_txt,
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        ],
    )

    # ── 4. Opciones (solo toggles y bucle A-B) ─────────────────────────
    pitch_switch = app_switch(
        value=state_ref[0].pitch_correction,
        label="Mantener tono al cambiar velocidad",
        disabled=not has_mpv,
        on_change=lambda e: _commit(replace(state_ref[0], pitch_correction=bool(e.control.value))),
    )
    mono_switch = app_switch(
        value=state_ref[0].mono,
        label="Audio mono",
        disabled=not has_mpv,
        on_change=lambda e: _commit(replace(state_ref[0], mono=bool(e.control.value))),
    )

    def _ab_label() -> str:
        a_ms = getattr(player_bar, "_ab_a_ms", None)
        b_ms = getattr(player_bar, "_ab_b_ms", None)
        if a_ms is not None and b_ms is not None:
            return "Bucle A–B activo (clic para quitar)"
        if a_ms is not None:
            return "Punto A fijado (clic para punto B)"
        return "Bucle A–B (inactivo)"

    ab_status_txt = app_text(_ab_label(), size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT)

    def _on_ab_click(_e) -> None:
        fn = getattr(player_bar, "_on_ab_repeat_click", None)
        if callable(fn):
            fn()
            ab_status_txt.value = _ab_label()
            safe_update(ab_status_txt)

    ab_row = ft.Row(
        controls=[
            ab_status_txt,
            ft.Container(expand=True),
            _ghost_btn("A-B", PIcons.REPEAT, _on_ab_click, height=28),
        ],
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        spacing=SPACE_2,
    )

    toggles_card = _section_card(
        "OPCIONES",
        [pitch_switch, mono_switch, ab_row],
    )

    # ── Reset y cierre ─────────────────────────────────────────────────
    def _reset_all(_e) -> None:
        fresh = AudioEffectsConfig()
        device_dd.value = fresh.audio_device
        norm_dd.value = fresh.normalize_mode
        eq_switch.value = fresh.eq_enabled
        preset_dd.value = fresh.eq_preset
        preset_dd.disabled = True
        for idx, fader in enumerate(band_faders):
            fader.value = 0.0
            fader.disabled = True
            band_val_txts[idx].value = "+0"
        speed_fader.value = fresh.speed
        speed_txt.value = "1.00×"
        balance_fader.value = fresh.balance
        balance_txt.value = "Centro"
        pitch_switch.value = fresh.pitch_correction
        mono_switch.value = fresh.mono
        _commit(fresh)
        safe_update(card)

    def _close(_e=None) -> None:
        _close_existing_popover(page, player_bar)

    banner: list[ft.Control] = []
    if not has_mpv:
        banner.append(
            ft.Container(
                content=app_text(
                    "Los efectos en vivo requieren el motor libmpv activo.",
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

    header = ft.Row(
        controls=[
            app_icon(PIcons.EQUALIZER, size=16, color=ACCENT),
            app_text("Audio y efectos", size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
            ft.Container(expand=True),
            _ghost_btn("Restablecer", PIcons.ARROWS_CLOCKWISE, _reset_all, height=28, disabled=not has_mpv),
            app_icon_button(
                glyph=PIcons.X,
                size=16,
                icon_color=TEXT_MUTED,
                tooltip="Cerrar",
                on_click=_close,
                width=28,
                height=28,
            ),
        ],
        spacing=SPACE_2,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    body = ft.Column(
        controls=[
            *banner,
            _section_card("SALIDA Y DINÁMICA", [device_dd, norm_dd]),
            eq_card,
            sliders_card,
            toggles_card,
        ],
        spacing=SPACE_2,
        scroll=ft.ScrollMode.AUTO,
        tight=True,
    )

    card = ft.Container(
        content=ft.Column(controls=[header, body], spacing=SPACE_2, tight=True),
        width=_POPOVER_W,
        max_height=560,
        padding=ft.Padding.all(SPACE_3),
        bgcolor=BG_PANEL,
        border=ft.Border.all(1, BORDER_MUTED),
        border_radius=RADIUS_SHARP,
        shadow=ft.BoxShadow(blur_radius=18, spread_radius=1, color=SHADOW_INK, offset=ft.Offset(0, 6)),
        right=SPACE_4,
        bottom=PLAYER_BAR_H + SPACE_2,
    )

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
    player_bar._audio_popover = popover
    overlay = getattr(page, "overlay", None)
    if isinstance(overlay, list):
        overlay.append(popover)
        safe_update(page)
    return popover


toggle_audio_effects_popover = open_audio_effects_dialog
