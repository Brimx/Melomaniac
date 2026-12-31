"""
ui/views/config_sections.py — Constructores de secciones y widgets de ConfigView
═════════════════════════════════════════════════════════════════════════════
Mantiene ``ConfigView`` cohesivo separando el layout declarativo de las 8
secciones (Conexiones, Reproducción, Descargas, Biblioteca, Accesibilidad,
Apariencia, Datos, Acerca de) y sus piezas estáticas. Cada sección se construye
bajo demanda; ninguna se instancia hasta que el usuario entra en ella.
"""

from __future__ import annotations

import platform
import sys
from typing import Any

import flet as ft

from core.config import APP_VERSION, AUDIO_FORMATS, PLATFORM_ORDER
from core.i18n import t
from services import settings_store
from services.network_state import supports_metered_network_detection
from ui.player import player_discord
from ui.views import config_integrations


def _supports_metered_network(view: Any) -> bool:
    return supports_metered_network_detection(getattr(view, "_page_ref", None))
from ui.components.widgets import (
    _ghost_btn,
    _primary_btn,
    app_segmented_control,
    app_segmented_toggle,
    app_switch,
    app_text,
    apply_paper_relief,
    kicker,
    organize_dropdown,
    safe_update,
    status_chip,
)
from ui.shell.keymap import SHORTCUTS
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon, app_icon_button
from ui.components.option_previews import OptionPreviews
from ui.views.theme_editor import open_theme_editor
from ui.theme.tokens import (
    _BASE_THEME_TOKENS,
    ACCENT,
    ACCENT_HALO,
    BG_INSET,
    BG_LIST,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_LIGHT,
    BORDER_MUTED,
    BORDER_ROW,
    ERROR_COL,
    FS_META,
    MOTION_HOVER_MS,
    PAPER_LIFT_SM,
    RADIUS_NONE,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SPACE_4,
    SUCCESS,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)

# Orden canónico de las 9 secciones de Config.
CONFIG_SECTIONS: tuple[tuple[str, str, str, str], ...] = (
    ("general", "01", "config.section.general", PIcons.GEAR),
    ("conexiones", "02", "config.section.connections", PIcons.LINK),
    ("reproduccion", "03", "config.section.playback", PIcons.PLAY),
    ("descargas", "04", "config.section.downloads", PIcons.DOWNLOAD_SIMPLE),
    ("biblioteca", "05", "config.section.library", PIcons.BOOKS),
    ("accesibilidad", "06", "config.section.accessibility", PIcons.EYE),
    ("apariencia", "07", "config.section.appearance", PIcons.SPARKLE),
    ("datos", "08", "config.section.data", PIcons.FLOPPY_DISK),
    ("acerca", "09", "config.section.about", PIcons.INFO),
)

def _swatch(*codes: str) -> tuple[str, ...]:
    return tuple(f"#{c}" for c in codes)


# Paletas del demo («Sala de escucha» + 6 temas) con sus 4 muestras estáticas.
THEMES: tuple[dict[str, Any], ...] = (
    {
        "id": "system",
        "name": "config.theme.system.name",
        "note": "config.theme.system.note",
        "sw": (
            _BASE_THEME_TOKENS["BG_DEEP"],
            *_swatch("FFF6F1E6"),
            _BASE_THEME_TOKENS["ACCENT"],
            *_swatch("FF2F5D8A"),
        ),
    },
    {
        "id": "sala",
        "name": "config.theme.sala.name",
        "note": "config.theme.sala.note",
        "sw": (
            _BASE_THEME_TOKENS["BG_DEEP"],
            _BASE_THEME_TOKENS["BG_LIST"],
            _BASE_THEME_TOKENS["ACCENT"],
            _BASE_THEME_TOKENS["TEXT_PRIMARY"],
        ),
    },
    {
        "id": "bermellon",
        "name": "config.theme.bermellon.name",
        "note": "config.theme.bermellon.note",
        "sw": _swatch("FF0A0605", "FF201714", "FFF0614E", "FFFBF1EC"),
    },
    {
        "id": "matcha",
        "name": "config.theme.matcha.name",
        "note": "config.theme.matcha.note",
        "sw": _swatch("FF040806", "FF15211A", "FF7CCB8C", "FFF0F8F2"),
    },
    {
        "id": "valvula",
        "name": "config.theme.valvula.name",
        "note": "config.theme.valvula.note",
        "sw": _swatch("FF090603", "FF21160C", "FFF2A93B", "FFFFF6E8"),
    },
    {
        "id": "glicina",
        "name": "config.theme.glicina.name",
        "note": "config.theme.glicina.note",
        "sw": _swatch("FF06040A", "FF1C1529", "FFA78BFA", "FFF5F1FF"),
    },
    {
        "id": "hielo",
        "name": "config.theme.hielo.name",
        "note": "config.theme.hielo.note",
        "sw": _swatch("FF03080A", "FF12222B", "FF5CC8D7", "FFEEF9FC"),
    },
    {
        "id": "washi",
        "name": "config.theme.washi.name",
        "note": "config.theme.washi.note",
        "sw": _swatch("FFF6F1E6", "FFF1EBDC", "FF2F5D8A", "FF1B1814"),
    },
)

_PLATFORM_ICONS: dict[str, str] = {
    "YouTube Music": PIcons.YOUTUBE_LOGO,
    "Apple Music": PIcons.APPLE_LOGO,
    "Spotify": PIcons.SPOTIFY_LOGO,
}


# ── Bloques base de tarjeta y fila ─────────────────────────────────────


def cfg_card(
    title: str,
    subtitle: str,
    controls: list[ft.Control],
    *,
    muted_card: bool = False,
) -> ft.Container:
    """Tarjeta uniforme Sala de escucha para todas las secciones de Config."""
    body: list[ft.Control] = [kicker(title)]
    if subtitle:
        body.append(app_text(subtitle, size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT))
    body.append(ft.Container(height=6))
    for idx, ctrl in enumerate(controls):
        if idx > 0:
            sep = ft.Divider(
                height=1,
                thickness=1,
                color=BORDER_ROW,
                visible=getattr(ctrl, "visible", True) is not False,
            )
            body.append(sep)
            ctrl._separator = sep
        body.append(ctrl)
    card = ft.Container(
        bgcolor=BG_SURFACE,
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=16, vertical=14),
        opacity=0.72 if muted_card else 1.0,
        content=ft.Column(controls=body, spacing=SPACE_2),
    )
    return apply_paper_relief(
        card,
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_MUTED if muted_card else BORDER_CONTROL,
        canto_color=BORDER_LIGHT,
    )


def set_row_shown(row: ft.Control | None, shown: bool) -> None:
    """Muestra u oculta una fila de ``cfg_card`` junto con su separador."""
    if row is None:
        return
    for control in (row, getattr(row, "_separator", None)):
        if control is not None:
            control.visible = bool(shown)
            safe_update(control)


def sync_dependent_rows(view: Any) -> None:
    """En compacto no se enseña lo que depende de una opción apagada."""
    if not (getattr(view, "_is_compact", False) or getattr(view, "_is_landscape_compact", False)):
        return
    glass = settings_store.get_ui_glass_effect()
    floating = settings_store.get_ui_surface_style() == "floating"
    set_row_shown(getattr(view, "_glass_grain_row", None), glass)
    set_row_shown(getattr(view, "_texture_intensity_row", None), settings_store.get_bg_texture() != "none")
    set_row_shown(getattr(view, "_mobile_dock_row", None), glass or floating)


def _is_segmented(control) -> bool:
    return type(control).__name__ == "SegmentedToggle"


def cfg_row(
    title: str,
    desc: str,
    control: ft.Control | None = None,
    *,
    reason: str = "",
    stacked: bool | None = None,
) -> ft.Container:
    """Fila de ajuste: etiqueta + descripción/motivo a la izquierda, control a la derecha.

    En móvil/compacto apila automáticamente controles anchos (filas de botones,
    dropdowns, campos) debajo de la descripción para evitar textos aplastados.
    """
    left: list[ft.Control] = [
        app_text(title, size=13, color=TEXT_PRIMARY, font_family=FONT_TEXT),
    ]
    if desc:
        left.append(app_text(desc, size=11, color=TEXT_MUTED, font_family=FONT_TEXT))
    if reason:
        left.append(
            app_text(t("config.row.unavailable", reason=reason), size=FS_META, color=WARNING, font_family=FONT_TEXT)
        )
    if stacked is None and control is not None:
        from ui.mobile import is_android, is_mobile_preview

        is_compact_env = is_android() or is_mobile_preview()
        is_toggle = isinstance(control, ft.Switch) or type(control).__name__ == "AppSwitch"
        stacked = is_compact_env and not is_toggle
    if stacked and control is not None:
        # Segmentado con ancho por contenido: en Column con STRETCH se
        # estiraba a todo el ancho (B9). El Row tight lo contiene.
        ctrl = ft.Row([control], tight=True) if _is_segmented(control) else control
        return ft.Container(
            padding=ft.Padding.symmetric(vertical=4),
            content=ft.Column(
                controls=[*left, ctrl],
                spacing=SPACE_2,
                tight=True,
                horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
            ),
        )
    row_controls: list[ft.Control] = [
        ft.Column(controls=left, spacing=SPACE_1, expand=True),
    ]
    if control is not None:
        row_controls.append(control)
    return ft.Container(
        padding=ft.Padding.symmetric(vertical=4),
        content=ft.Row(
            controls=row_controls,
            spacing=SPACE_3,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        ),
    )


def cfg_badge(label: str, kind: str = "muted") -> ft.Container:
    """Insignia compacta para estado de sesión o entorno."""
    color = {
        "ok": SUCCESS,
        "warn": WARNING,
        "err": ERROR_COL,
    }.get(kind, TEXT_MUTED)
    return ft.Container(
        border=ft.Border.all(0.8, color),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=7, vertical=2),
        content=app_text(label.upper(), size=FS_META, color=color, font_family=mono_family("regular")),
    )


# ── Sección 01: General ────────────────────────────────────────────────


def build_general_section(view: Any) -> list[ft.Control]:
    """Idioma de la interfaz y preferencias generales de aplicación y ventana."""
    from ui.mobile import is_android, is_mobile_preview

    view._language_seg = app_segmented_toggle(
        [
            ("auto", t("config.appearance.language.auto")),
            ("es", t("config.appearance.language.es")),
            ("en", t("config.appearance.language.en")),
        ],
        settings_store.get_language(),
        on_change=view._on_language_change,
    )
    cards: list[ft.Control] = [
        cfg_card(
            t("config.appearance.language.card_title"),
            t("config.appearance.language.card_subtitle"),
            [
                cfg_row(
                    t("config.appearance.language.label"),
                    t("config.appearance.language.desc"),
                    view._language_seg,
                ),
            ],
        ),
        cfg_card(
            t("nav.home"),
            "",
            [
                cfg_row(
                    t("config.playback.system.resume_label"),
                    t("config.playback.system.resume_desc"),
                    app_switch(
                        value=settings_store.get_resume_on_open(),
                        on_change=lambda e: view._persist_bool(
                            settings_store.set_resume_on_open, e.control.value
                        ),
                    ),
                ),
                cfg_row(
                    t("config.library.discovery.releases_label"),
                    t("config.library.discovery.releases_desc"),
                    app_switch(
                        value=settings_store.get_home_show_releases(),
                        on_change=getattr(view, "_on_home_releases_change", None),
                    ),
                ),
                cfg_row(
                    t("config.about.updates.on_start_label"),
                    t("config.about.updates.on_start_desc"),
                    app_switch(
                        value=settings_store.get_check_updates_on_start(),
                        on_change=lambda e: view._persist_bool(
                            settings_store.set_check_updates_on_start, e.control.value
                        ),
                    ),
                ),
            ],
        ),
    ]

    if not is_android(getattr(view, "_page_ref", None)) and not is_mobile_preview():
        from services import desktop_integration as _di

        app_rows: list[ft.Control] = []
        if _di.is_autostart_supported():
            app_rows.append(
                cfg_row(
                    t("config.playback.system.autostart_label"),
                    t("config.playback.system.autostart_desc"),
                    app_switch(
                        value=_di.is_autostart_enabled(),
                        on_change=getattr(view, "_on_autostart_change", lambda _e: None),
                    ),
                )
            )
            app_rows.append(
                cfg_row(
                    t("config.playback.system.background_sync_label"),
                    t("config.playback.system.background_sync_desc"),
                    app_switch(
                        value=settings_store.get_background_sync(),
                        on_change=getattr(view, "_on_background_sync_change", lambda _e: None),
                    ),
                )
            )
        app_rows.append(
            cfg_row(
                t("config.downloads.queue.tray_label"),
                t("config.downloads.queue.tray_desc"),
                app_switch(
                    value=settings_store.get_close_to_tray(),
                    on_change=lambda e: view._persist_bool(settings_store.set_close_to_tray, e.control.value),
                ),
            )
        )
        cards.append(cfg_card(t("config.playback.system.card_title"), "", app_rows))

    return cards


# ── Sección 02: Conexiones ─────────────────────────────────────────────


def build_conexiones_section(view: Any) -> list[ft.Control]:
    """Tarjetas por plataforma + selector de navegador de origen."""
    provider_cards: list[ft.Control] = []
    view._provider_ui = {}

    for plat in PLATFORM_ORDER:
        badge_host = ft.Container()
        meta_text = app_text(t("config.connections.checking"), size=11, color=TEXT_MUTED, font_family=mono_family("regular"))
        spinner = ft.ProgressRing(width=14, height=14, stroke_width=2, color=ACCENT, visible=False)
        verify_btn = _ghost_btn(
            t("config.connections.btn.verify"), PIcons.ARROWS_CLOCKWISE,
            lambda _e, p=plat: view._on_verify_platform(p),
            width=120, height=34,
        )
        wizard_btn = _ghost_btn(
            t("config.connections.btn.wizard"), PIcons.KEY,
            lambda _e, p=plat: view._on_open_platform_wizard(p),
            width=120, height=34,
        )
        sign_out_btn = _ghost_btn(
            t("manage.sidebar.sign_out_tooltip"), PIcons.LOCK,
            lambda _e, p=plat: view._on_sign_out_platform(p),
            height=34,
        )
        view._provider_ui[plat] = {
            "badge": badge_host,
            "meta": meta_text,
            "spinner": spinner,
            "verify_btn": verify_btn,
            "sign_out_btn": sign_out_btn,
        }
        view._apply_provider_status_ui(plat)

        actions = ft.Row(
            controls=[spinner, verify_btn, wizard_btn, sign_out_btn],
            spacing=SPACE_2,
            wrap=True,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )
        info_col = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_icon(_PLATFORM_ICONS.get(plat, PIcons.GLOBE), size=20, color=TEXT_PRIMARY),
                        app_text(plat, size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
                        badge_host,
                    ],
                    spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                meta_text,
                actions,
            ],
            spacing=SPACE_2,
        )
        provider_cards.append(
            apply_paper_relief(
                ft.Container(
                    bgcolor=BG_SURFACE,
                    border_radius=RADIUS_SHARP,
                    padding=ft.Padding.symmetric(horizontal=16, vertical=14),
                    content=info_col,
                ),
                layers=1,
                lift=PAPER_LIFT_SM,
                border_color=BORDER_CONTROL,
                canto_color=BORDER_LIGHT,
            )
        )

    view._browser_dd = organize_dropdown(
        view._browser_dropdown_options(),
        settings_store.get_preferred_browser() or "__auto__",
        t("config.connections.browser.preferred_label"),
        width=230,
    )
    view._browser_dd.on_select = view._on_preferred_browser_change
    view._browser_note = app_text(
        view._browser_note_value(), size=11, color=TEXT_MUTED, font_family=FONT_TEXT,
        visible=bool(view._browser_note_value()),
    )

    browser_card = cfg_card(
        t("config.connections.browser.card_title"),
        t("config.connections.browser.card_subtitle"),
        [
            cfg_row(
                t("config.connections.browser.preferred_label"),
                t("config.connections.browser.preferred_desc"),
                view._browser_dd,
            ),
            view._browser_note,
            cfg_row(
                t("config.connections.credentials.label"),
                t("config.connections.credentials.desc"),
                _ghost_btn(
                    t("config.connections.credentials.btn"), PIcons.SLIDERS_HORIZONTAL,
                    lambda _e: view._on_open_platform_wizard(None),
                    width=160, height=34,
                ),
            ),
        ],
    )
    from ui.mobile import is_android, is_mobile_preview

    mobile = is_android(getattr(view, "_page_ref", None)) or is_mobile_preview()
    integrations: list[ft.Control] = []
    if not mobile and player_discord.is_available(getattr(view, "_page_ref", None)):
        integrations.append(cfg_row(
            t("config.connections.integrations.discord_label"),
            t("config.connections.integrations.discord_desc"),
            app_switch(
                value=settings_store.get_discord_presence(),
                on_change=getattr(view, "_on_discord_presence_change", None),
            ),
        ))
    integrations.append(config_integrations.build_accounts(view))
    cards = list(provider_cards) if mobile else [*provider_cards, browser_card]
    cards.append(cfg_card(t("config.connections.integrations.card_title"), "", integrations))
    return cards


# ── Sección 03: Reproducción ───────────────────────────────────────────


def _on_quality_change(view: Any, setter, default: str):
    def _handler(e) -> None:
        setter(str(e.control.value or default))
        if callable(getattr(view, "_changed", None)):
            view._changed()

    return _handler


def build_reproduccion_section(view: Any) -> list[ft.Control]:
    """Escena Reproduciendo, Letras, Audio y Sistema (MPRIS)."""
    lyrics_sw = app_switch(
        value=settings_store.get_lyrics_enabled(),
        on_change=lambda e: view._persist_bool(settings_store.set_lyrics_enabled, e.control.value),
    )
    prov_seg = app_segmented_control(
        [
            ("lrclib", "LRCLIB + NetEase"),
            ("lrclib_only", "LRCLIB"),
            ("local", t("config.playback.lyrics_provider.local")),
            ("off", t("config.playback.lyrics_provider.off")),
        ],
        settings_store.get_lyrics_provider(),
        on_change=view._on_lyrics_provider_change,
    )
    disc_sw = app_switch(
        value=settings_store.get_scene_show_disc(),
        on_change=lambda e: view._persist_bool(settings_store.set_scene_show_disc, e.control.value),
    )
    amb_sw = app_switch(
        value=settings_store.get_scene_ambient_bg(),
        on_change=lambda e: view._persist_bool(settings_store.set_scene_ambient_bg, e.control.value),
    )

    vol_pct = int(round(settings_store.get_volume() * 100))
    view._vol_label = app_text(
        f"{vol_pct} %", size=12, color=TEXT_PRIMARY, font_family=mono_family("regular"), width=48,
        text_align=ft.TextAlign.RIGHT,
    )
    # Fader Neo-Ukiyo compartido con la barra y la escena; Slider Material quedaba fuera de tokens.
    from ui.player.bar_layout import NeoVolumeFader

    vol_slider = NeoVolumeFader(
        value=settings_store.get_volume(),
        width=180,
        on_change=view._on_volume_sliding,
        on_change_end=view._on_volume_commit,
    )

    escena_card = cfg_card(
        t("config.playback.scene.card_title"),
        t("config.playback.scene.card_subtitle"),
        [
            cfg_row(
                t("config.playback.scene.lyrics_label"),
                t("config.playback.scene.lyrics_desc"),
                lyrics_sw,
            ),
            cfg_row(
                t("config.playback.scene.lyrics_provider_label"),
                t("config.playback.scene.lyrics_provider_desc"),
                prov_seg,
            ),
            cfg_row(
                t("config.playback.scene.show_disc_label"),
                t("config.playback.scene.show_disc_desc"),
                disc_sw,
            ),
            cfg_row(
                t("config.playback.scene.ambient_bg_label"),
                t("config.playback.scene.ambient_bg_desc"),
                amb_sw,
            ),
        ],
    )

    audio_card = cfg_card(
        t("config.playback.audio.card_title"),
        "",
        [
            cfg_row(
                t("config.playback.audio.volume_label"),
                t("config.playback.audio.volume_desc"),
                ft.Row(controls=[vol_slider, view._vol_label], spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER),
            ),
            cfg_row(
                t("config.playback.audio.stream_label"),
                t("config.playback.audio.stream_desc"),
                app_switch(
                    value=settings_store.get_stream_without_download(),
                    on_change=lambda e: view._persist_bool(
                        settings_store.set_stream_without_download, e.control.value
                    ),
                ),
            ),
            cfg_row(
                t("config.playback.audio.quality_wifi_label"),
                t("config.playback.audio.quality_wifi_desc"),
                organize_dropdown(
                    _stream_quality_options(view, settings_store.get_stream_quality_wifi()),
                    settings_store.get_stream_quality_wifi(),
                    t("config.playback.audio.quality_wifi_label"),
                    width=300,
                    on_select=_on_quality_change(view, settings_store.set_stream_quality_wifi, "high"),
                ),
            ),
            *(
                [
                    cfg_row(
                        t("config.playback.audio.quality_cellular_label"),
                        t("config.playback.audio.quality_cellular_desc"),
                        organize_dropdown(
                            _stream_quality_options(view, settings_store.get_stream_quality_cellular()),
                            settings_store.get_stream_quality_cellular(),
                            t("config.playback.audio.quality_cellular_label"),
                            width=300,
                            on_select=_on_quality_change(
                                view, settings_store.set_stream_quality_cellular, "medium"
                            ),
                        ),
                    ),
                    cfg_row(
                        t("config.playback.audio.data_saver_label"),
                        t("config.playback.audio.data_saver_desc"),
                        app_switch(
                            value=settings_store.get_data_saver(),
                            on_change=lambda e: view._persist_bool(
                                settings_store.set_data_saver, e.control.value
                            ),
                        ),
                    ),
                ]
                if _supports_metered_network(view)
                else []
            ),
            cfg_row(
                t("config.playback.audio.smart_shuffle_label"),
                t("config.playback.audio.smart_shuffle_desc"),
                app_switch(
                    value=settings_store.get_smart_shuffle(),
                    on_change=lambda e: view._persist_bool(
                        settings_store.set_smart_shuffle, e.control.value
                    ),
                ),
            ),
            cfg_row(
                t("player.audio.panel_label"),
                t("player.audio.panel_desc"),
                _ghost_btn(
                    t("player.audio.open_panel"),
                    PIcons.EQUALIZER,
                    lambda _e: view._open_audio_effects(),
                    height=32,
                ),
            ),
        ],
    )

    sistema_rows = []
    if sys.platform.startswith("linux") or sys.platform == "win32":
        sistema_rows.append(cfg_row(
            t("config.playback.system.mpris_label"),
            t("config.playback.system.mpris_desc"),
            app_switch(
                value=settings_store.get_mpris_enabled(),
                on_change=lambda e: view._persist_bool(
                    settings_store.set_mpris_enabled, e.control.value
                ),
            ),
        ))
    from ui.views.config_extensions import build_extensions_card

    extensions_card = build_extensions_card(view)
    cards = [escena_card, audio_card, extensions_card]
    if sistema_rows:
        cards.append(cfg_card(t("config.playback.system.card_title"), "", sistema_rows))
    return cards


def _stream_quality_options(view: Any, current_value: str) -> list[tuple[str, str]]:
    from ui.views.config_extensions import has_loaded_lossless_extension

    opts = [("auto", t("config.quality.auto"))]
    if has_loaded_lossless_extension(view) or str(current_value or "").lower() == "lossless":
        opts.append(("lossless", t("config.quality.lossless")))
    opts.extend(
        [
            ("high", t("config.quality.high")),
            ("medium", t("config.quality.medium")),
            ("low", t("config.quality.low")),
        ]
    )
    return opts


def _download_quality_options(view: Any, current_value: str) -> list[tuple[str, str]]:
    from ui.views.config_extensions import has_loaded_lossless_extension

    opts: list[tuple[str, str]] = []
    if has_loaded_lossless_extension(view) or str(current_value or "").lower() == "lossless":
        opts.append(("lossless", t("config.quality.lossless")))
    opts.extend(
        [
            ("high", t("config.quality.high")),
            ("medium", t("config.quality.medium")),
            ("low", t("config.quality.low")),
        ]
    )
    return opts


# ── Sección 04: Descargas ──────────────────────────────────────────────


def build_descargas_section(view: Any) -> list[ft.Control]:
    """Archivo, letras en descarga, destino y cola."""
    view._format_dd = organize_dropdown(
        [(fmt, fmt.upper()) for fmt in AUDIO_FORMATS],
        settings_store.get_download_format(),
        t("config.downloads.file.format_label"),
        width=160,
    )
    view._format_dd.on_select = view._on_format_change

    save_lrc_sw = app_switch(
        value=settings_store.get_lyrics_save_lrc(),
        on_change=lambda e: view._persist_bool(settings_store.set_lyrics_save_lrc, e.control.value),
    )
    embed_enabled = settings_store.get_lyrics_embed_tags()
    embed_lyrics_sw = app_switch(
        value=embed_enabled,
        on_change=view._on_embed_lyrics_change,
    )
    view._mp4_lyrics_dd = organize_dropdown(
        [
            ("lrc", t("config.downloads.file.mp4_mode_lrc")),
            ("plain", t("config.downloads.file.mp4_mode_plain")),
        ],
        settings_store.get_lyrics_mp4_mode(),
        t("config.downloads.file.mp4_mode_dropdown_label"),
        width=210,
        on_select=view._on_lyrics_mp4_mode_change,
    )

    archivo_card = cfg_card(
        t("config.downloads.file.card_title"),
        "",
        [
            cfg_row(
                t("config.downloads.file.format_label"),
                t("config.downloads.file.format_desc"),
                view._format_dd,
            ),
            cfg_row(
                t("config.downloads.file.quality_label"),
                t("config.downloads.file.quality_desc"),
                organize_dropdown(
                    _download_quality_options(view, settings_store.get_download_quality()),
                    settings_store.get_download_quality(),
                    t("config.downloads.file.quality_label"),
                    width=230,
                    on_select=_on_quality_change(view, settings_store.set_download_quality, "high"),
                ),
            ),
            *(
                [
                    cfg_row(
                        t("config.downloads.file.unmetered_only_label"),
                        t("config.downloads.file.unmetered_only_desc"),
                        app_switch(
                            value=settings_store.get_download_only_unmetered(),
                            on_change=lambda e: view._persist_bool(
                                settings_store.set_download_only_unmetered, e.control.value
                            ),
                        ),
                    ),
                ]
                if _supports_metered_network(view)
                else []
            ),
            cfg_row(
                t("config.downloads.file.save_lrc_label"),
                t("config.downloads.file.save_lrc_desc"),
                save_lrc_sw,
            ),
            cfg_row(
                t("config.downloads.file.embed_lyrics_label"),
                t("config.downloads.file.embed_lyrics_desc"),
                embed_lyrics_sw,
            ),
            cfg_row(
                t("config.downloads.file.mp4_mode_label"),
                t("config.downloads.file.mp4_mode_desc"),
                view._mp4_lyrics_dd,
            ),
        ],
    )

    view._dir_text = app_text(
        view._download_dir, size=11, color=TEXT_PRIMARY, font_family=mono_family("regular"),
        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, expand=True,
    )
    view._dir_reset_btn = _ghost_btn(
        t("config.downloads.dest.btn_reset"), PIcons.ARROWS_CLOCKWISE, view._on_reset_dir, width=125, height=34,
    )
    view._dir_reset_btn.visible = bool(settings_store.get_download_dir())
    change_dir_btn = _ghost_btn(
        t("config.downloads.dest.btn_change"), PIcons.PENCIL_SIMPLE, view._on_pick_dir, width=115, height=34,
    )
    compact_dir = bool(getattr(view, "_is_compact", False) or getattr(view, "_is_landscape_compact", False))
    if compact_dir:
        dest_ctrl: ft.Control = ft.Column(
            controls=[
                ft.Row(
                    controls=[
                        app_icon(PIcons.FOLDER, size=18, color=TEXT_MUTED),
                        view._dir_text,
                    ],
                    spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    controls=[change_dir_btn, view._dir_reset_btn],
                    spacing=SPACE_2,
                    run_spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ],
            spacing=SPACE_2,
            tight=True,
        )
    else:
        dest_ctrl = ft.Row(
            controls=[
                app_icon(PIcons.FOLDER, size=18, color=TEXT_MUTED),
                view._dir_text,
                change_dir_btn,
                view._dir_reset_btn,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

    destino_card = cfg_card(
        t("config.downloads.dest.card_title"),
        t("config.downloads.dest.card_subtitle"),
        [dest_ctrl],
    )

    cola_card = cfg_card(
        t("config.downloads.queue.card_title"),
        "",
        [
            cfg_row(
                t("config.downloads.queue.skip_existing_label"),
                t("config.downloads.queue.skip_existing_desc"),
                app_switch(
                    value=settings_store.get_download_skip_existing(),
                    on_change=lambda e: view._persist_bool(
                        settings_store.set_download_skip_existing, e.control.value
                    ),
                ),
            ),
        ],
    )
    return [archivo_card, destino_card, cola_card]


# ── Sección 05: Biblioteca ─────────────────────────────────────────────


def build_biblioteca_section(view: Any) -> list[ft.Control]:
    """Carpetas locales (quitar con confirmación), portadas y vista."""
    view._local_folders_col = ft.Column(spacing=SPACE_1)
    view._render_local_folders_list()
    view._reindex_btn = _ghost_btn(
        t("config.library.folders.btn_reindex"), PIcons.ARROWS_CLOCKWISE, view._on_reindex_folders, width=130, height=34,
    )
    view._reindex_status = app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT, visible=False)

    carpetas_card = cfg_card(
        t("config.library.folders.card_title"),
        t("config.library.folders.card_subtitle"),
        [
            view._local_folders_col,
            ft.Row(
                controls=[
                    _ghost_btn(t("config.library.folders.btn_add"), PIcons.FOLDER_PLUS, view._on_add_local_folder, width=155, height=34),
                    view._reindex_btn,
                ],
                spacing=SPACE_2,
                wrap=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            view._reindex_status,
        ],
    )

    view._covers_sw = app_switch(
        value=settings_store.get_covers_online(),
        on_change=view._on_covers_change,
    )
    view._cover_refresh_text = app_text("", size=11, color=TEXT_MUTED, font_family=FONT_TEXT, visible=False)
    view._cover_refresh_btn = _ghost_btn(
        t("config.library.covers.btn_recalculate"), PIcons.IMAGE, view._on_cover_preview, width=185, height=34,
    )
    view._cache_text = app_text(
        view._last_cache_text or t("config.common.calculating"), size=11, color=TEXT_MUTED, font_family=mono_family("regular"),
    )
    view._cache_btn = _ghost_btn(t("config.library.cache.btn_clear"), PIcons.TRASH, view._on_clear_cache, width=115, height=34)

    portadas_card = cfg_card(
        t("config.library.covers.card_title"),
        t("config.library.covers.card_subtitle"),
        [
            cfg_row(t("config.library.covers.online_label"), "", view._covers_sw),
            cfg_row(
                t("config.library.covers.recalculate_label"),
                t("config.library.covers.recalculate_desc"),
                view._cover_refresh_btn,
            ),
            view._cover_refresh_text,
            cfg_row(
                t("config.library.cache.label"),
                "",
                ft.Row(
                    controls=[view._cache_text, view._cache_btn],
                    spacing=SPACE_3,
                    run_spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ),
        ],
    )

    vista_card = cfg_card(
        t("config.library.view.card_title"),
        "",
        [
            cfg_row(
                t("config.library.view.sort_label"),
                t("config.library.view.sort_desc"),
                organize_dropdown(
                    [
                        ("recent", t("config.library.sort.recent")),
                        ("az", t("config.library.sort.az")),
                        ("za", t("config.library.sort.za")),
                    ],
                    settings_store.get_library_sort_order(),
                    t("config.library.view.sort_dropdown_label"),
                    width=160,
                    on_select=view._on_library_sort_change,
                ),
            ),
        ],
    )
    flow_mix_seg = app_segmented_control(
        [
            ("familiar", t("flow.mix.familiar")),
            ("balanced", t("flow.mix.balanced")),
            ("exploratory", t("flow.mix.exploratory")),
        ],
        settings_store.get_flow_mix(),
        on_change=getattr(view, "_on_flow_mix_change", None),
    )
    inicio_flow_card = cfg_card(
        t("config.library.discovery.card_title"),
        t("config.library.discovery.card_subtitle"),
        [
            cfg_row(
                t("config.library.discovery.flow_mix_label"),
                t("config.library.discovery.flow_mix_desc"),
                flow_mix_seg,
            ),
        ],
    )
    return [carpetas_card, portadas_card, inicio_flow_card, vista_card]


# ── Sección 06: Accesibilidad ──────────────────────────────────────────


def build_accesibilidad_section(view: Any) -> list[ft.Control]:
    """Movimiento (único lugar) y foco/teclado."""
    from ui.mobile import is_android, is_mobile_preview

    on_android = is_android(getattr(view, "_page_ref", None)) or is_mobile_preview()
    reduce_val = settings_store.get_reduce_motion()
    reduce_sw = app_switch(
        value=reduce_val,
        on_change=lambda e: view._persist_bool(settings_store.set_reduce_motion, e.control.value),
    )
    movimiento_rows: list[ft.Control] = [
        cfg_row(
            t("config.accessibility.motion.reduce_label"),
            t("config.accessibility.motion.reduce_desc"),
            reduce_sw,
        ),
    ]
    if on_android:
        movimiento_rows.append(
            cfg_row(
                t("config.accessibility.motion.haptic_label"),
                t("config.accessibility.motion.haptic_desc"),
                app_switch(
                    value=settings_store.get_haptic_feedback(),
                    on_change=lambda e: view._persist_bool(settings_store.set_haptic_feedback, e.control.value),
                ),
            )
        )
        movimiento_rows.append(
            cfg_row(
                t("config.accessibility.motion.swipe_label"),
                t("config.accessibility.motion.swipe_desc"),
                app_switch(
                    value=settings_store.get_swipe_actions(),
                    on_change=lambda e: view._persist_bool(settings_store.set_swipe_actions, e.control.value),
                ),
            )
        )
    movimiento_card = cfg_card(
        t("config.accessibility.motion.card_title"),
        t("config.accessibility.motion.card_subtitle"),
        movimiento_rows,
    )

    foco_rows: list[ft.Control] = [
        cfg_row(
            t("config.accessibility.focus.enhanced_label"),
            t("config.accessibility.focus.enhanced_desc"),
            app_switch(
                value=settings_store.get_enhanced_focus(),
                on_change=view._on_enhanced_focus_change,
            ),
        ),
        cfg_row(
            t("config.accessibility.contrast.label"),
            t("config.accessibility.contrast.desc"),
            app_switch(
                value=settings_store.get_high_contrast(),
                on_change=getattr(view, "_on_high_contrast_change", None),
            ),
        ),
    ]
    if not on_android:
        foco_rows.append(
            cfg_row(
                t("config.accessibility.shortcuts.label"),
                t("config.accessibility.shortcuts.hint"),
                _ghost_btn(
                    t("config.accessibility.shortcuts.btn"), PIcons.ARROW_RIGHT,
                    lambda _e: view.select_section("acerca"),
                    width=165, height=34,
                ),
            )
        )
    foco_card = cfg_card(
        t("config.accessibility.focus.card_title"),
        "",
        foco_rows,
    )

    escala_rows: list[ft.Control] = []
    if not on_android:
        escala_rows.append(
            cfg_row(
                t("config.accessibility.scale.ui_label"),
                t("config.accessibility.scale.ui_desc"),
                organize_dropdown(
                    [(str(v), f"{v} %") for v in settings_store.VALID_UI_SCALES],
                    str(settings_store.get_ui_scale()),
                    t("config.accessibility.scale.ui_dropdown_label"),
                    width=150,
                    on_select=view._on_ui_scale_change,
                ),
            )
        )
    escala_rows.append(
        cfg_row(
            t("config.accessibility.scale.font_label"),
            t("config.accessibility.scale.font_desc"),
            organize_dropdown(
                [(str(v), f"{v} %") for v in settings_store.VALID_FONT_SCALES],
                str(settings_store.get_font_scale()),
                t("config.accessibility.scale.font_dropdown_label"),
                width=150,
                on_select=view._on_font_scale_change,
            ),
        )
    )
    escala_card = cfg_card(
        t("config.accessibility.scale.card_title"),
        t("config.accessibility.scale.card_subtitle"),
        escala_rows,
    )

    return [movimiento_card, foco_card, escala_card]


def theme_label(theme_id: str) -> str:
    for th in settings_store.get_custom_themes():
        if th["id"] == theme_id:
            return th["name"]
    return next((t(th["name"]) for th in THEMES if th["id"] == theme_id), theme_id)


# ── Sección 07: Apariencia ─────────────────────────────────────────────


def build_apariencia_section(view: Any) -> list[ft.Control]:
    """Selector de temas con muestras, aplicación en vivo, perfil local, textura y movimiento."""
    compact_cfg = bool(getattr(view, "_is_compact", False))
    swatch_sz = 22 if compact_cfg else 20
    active_theme = settings_store.get_theme()
    selected_theme = getattr(view, "_selected_theme_id", None) or active_theme
    theme_tiles: list[ft.Control] = []
    view._theme_tiles = {}
    view._theme_indicators = {}
    custom_themes = settings_store.get_custom_themes()
    all_themes = [*THEMES] + [
        {
            "id": th["id"],
            "label": th["name"],
            "note": "config.theme.custom.note",
            "sw": tuple(th[k] for k in ("bg", "surface", "accent", "text")),
        }
        for th in custom_themes
    ]
    for th in all_themes:
        tid = th["id"]
        is_selected = tid == selected_theme
        is_active = tid == active_theme
        ind_dot = ft.Container(
            width=6,
            height=6,
            bgcolor=ACCENT if is_selected else ft.Colors.TRANSPARENT,
            border_radius=RADIUS_NONE,
        )
        ind_box = ft.Container(
            width=12,
            height=12,
            border=ft.Border.all(1.2, ACCENT if is_selected else BORDER_CONTROL),
            border_radius=RADIUS_NONE,
            alignment=ft.Alignment.CENTER,
            content=ind_dot,
        )
        view._theme_indicators[tid] = (ind_box, ind_dot)

        swatches_row = ft.Row(
            controls=[
                ft.Container(
                    width=swatch_sz, height=swatch_sz, bgcolor=col,
                    border=ft.Border.all(0.8, BORDER_LIGHT), border_radius=RADIUS_SHARP,
                )
                for col in th["sw"]
            ],
            spacing=SPACE_2 if compact_cfg else SPACE_1,
            tight=True,
        )
        meta_row_controls: list[ft.Control] = [swatches_row]
        if is_active:
            meta_row_controls.append(status_chip(t("config.appearance.theme.active_chip"), kind="accent"))

        if "label" in th:
            meta_row_controls.append(
                app_icon_button(
                    PIcons.SLIDERS_HORIZONTAL,
                    lambda _e, t=tid: open_theme_editor(view, t),
                    tooltip=t("config.theme.custom.edit"),
                )
            )

        note = app_text(
            t(th["note"]), size=FS_META, color=TEXT_PRIMARY if is_selected else TEXT_MUTED,
            font_family=FONT_TEXT, max_lines=2,
        )
        tile_controls: list[ft.Control] = [
            ft.Row(
                controls=[
                    ind_box,
                    app_text(
                        th.get("label") or t(th["name"]),
                        size=13,
                        color=TEXT_PRIMARY,
                        font_family=FONT_HEADLINE_BOLD,
                        expand=True,
                        no_wrap=True,
                        overflow=ft.TextOverflow.ELLIPSIS,
                    ),
                ],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            ft.Row(
                controls=meta_row_controls,
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
            note,
        ]
        tile = ft.Container(
            width=None if compact_cfg else 226,
            bgcolor=ACCENT_HALO if is_selected else BG_INSET,
            border=ft.Border.all(
                1.5 if is_selected else 0.8,
                ACCENT if is_selected else BORDER_CONTROL,
            ),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3, vertical=SPACE_2),
            ink=True,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_click=lambda _e, t=tid: view._on_theme_change(theme_id=t),
            content=ft.Column(controls=tile_controls, spacing=SPACE_2),
        )
        tile.data = note
        theme_tiles.append(tile)
        view._theme_tiles[tid] = tile

    if compact_cfg:
        view._theme_grid = ft.Column(
            controls=theme_tiles,
            spacing=SPACE_2,
            horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
        )
    else:
        view._theme_grid = ft.Row(
            controls=theme_tiles,
            wrap=True,
            spacing=SPACE_3,
            run_spacing=SPACE_3,
        )

    active_name = theme_label(active_theme)
    view._theme_apply_note = app_text(
        t("config.appearance.theme.active_note", name=active_name),
        size=FS_META,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
    )
    apply_row = ft.Row(
        controls=[
            _primary_btn(t("config.appearance.theme.btn_apply"), PIcons.CHECK, view._on_apply_theme, width=165, height=36),
            _ghost_btn(
                t("config.theme.custom.new"),
                PIcons.PLUS,
                lambda _e: open_theme_editor(view, getattr(view, "_selected_theme_id", None), create=True),
                height=36,
            ),
            view._theme_apply_note,
        ],
        spacing=SPACE_3,
        wrap=True,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )

    tema_card = cfg_card(
        t("config.appearance.theme.card_title"),
        t("config.appearance.theme.card_subtitle"),
        [view._theme_grid, apply_row],
    )

    view._radius_preset_seg = OptionPreviews(
        "radius",
        [
            ("neo_ukiyo", t("config.appearance.style.radius_neo_ukiyo")),
            ("soft", t("config.appearance.style.radius_soft")),
            ("round", t("config.appearance.style.radius_round")),
        ],
        settings_store.get_ui_radius_preset(),
        getattr(view, "_on_radius_preset_change", None),
    )
    view._surface_style_seg = OptionPreviews(
        "surface",
        [
            ("docked", t("config.appearance.style.surface_docked")),
            ("floating", t("config.appearance.style.surface_floating")),
        ],
        settings_store.get_ui_surface_style(),
        getattr(view, "_on_surface_style_change", None),
    )
    glass_on = settings_store.get_ui_glass_effect()
    view._glass_effect_sw = OptionPreviews(
        "glass",
        [(False, t("config.appearance.style.option_off")), (True, t("config.appearance.style.option_on"))],
        glass_on,
        getattr(view, "_on_glass_effect_change", None),
    )
    view._glass_grain_seg = app_segmented_toggle(
        [
            ("none", t("config.appearance.style.grain_none")),
            ("subtle", t("config.appearance.style.grain_subtle")),
            ("acrylic", t("config.appearance.style.grain_acrylic")),
        ],
        settings_store.get_ui_glass_grain(),
        on_change=getattr(view, "_on_glass_grain_change", None),
    )
    view._glass_grain_seg.disabled = not glass_on
    view._queue_overlay_sw = OptionPreviews(
        "overlay",
        [(False, t("config.appearance.style.option_push")), (True, t("config.appearance.style.option_over"))],
        settings_store.get_ui_queue_overlay(),
        getattr(view, "_on_queue_overlay_change", None),
    )
    view._mobile_dock_sel = OptionPreviews(
        "dock",
        [(False, t("config.appearance.style.dock_split")), (True, t("config.appearance.style.dock_joined"))],
        settings_store.get_mobile_dock_joined(),
        getattr(view, "_on_mobile_dock_change", None),
    )
    view._glass_grain_row = cfg_row(
        t("config.appearance.style.grain_label"),
        t("config.appearance.style.grain_desc"),
        view._glass_grain_seg,
    )
    is_mobile_cfg = bool(getattr(view, "_is_compact", False) or getattr(view, "_is_landscape_compact", False))
    view._mobile_dock_row = (
        cfg_row(
            t("config.appearance.style.dock_label"),
            t("config.appearance.style.dock_desc"),
            view._mobile_dock_sel,
            stacked=True,
        )
        if is_mobile_cfg
        else None
    )
    view._mobile_compact_scroll_sw = app_switch(
        value=settings_store.get_mobile_compact_nav_on_scroll(),
        on_change=getattr(view, "_on_mobile_compact_scroll_change", None),
    )
    view._mobile_compact_scroll_row = (
        cfg_row(
            t("config.appearance.style.compact_scroll_label"),
            t("config.appearance.style.compact_scroll_desc"),
            view._mobile_compact_scroll_sw,
        )
        if is_mobile_cfg
        else None
    )
    estilo_card = cfg_card(
        t("config.appearance.style.card_title"),
        t("config.appearance.style.card_subtitle"),
        [
            cfg_row(
                t("config.appearance.style.radius_label"),
                t("config.appearance.style.radius_desc"),
                view._radius_preset_seg,
                stacked=True,
            ),
            cfg_row(
                t("config.appearance.style.surface_label"),
                t("config.appearance.style.surface_desc"),
                view._surface_style_seg,
                stacked=True,
            ),
            cfg_row(
                t("config.appearance.style.glass_label"),
                t("config.appearance.style.glass_desc"),
                view._glass_effect_sw,
                stacked=True,
            ),
            view._glass_grain_row,
            *(
                [view._mobile_dock_row, view._mobile_compact_scroll_row]
                if is_mobile_cfg
                else [
                    cfg_row(
                        t("config.appearance.style.queue_overlay_label"),
                        t("config.appearance.style.queue_overlay_desc"),
                        view._queue_overlay_sw,
                        stacked=True,
                    )
                ]
            ),
        ],
    )

    tex_val = settings_store.get_bg_texture()
    tex_seg = OptionPreviews(
        "texture",
        [
            ("sei", "Seigaiha"),
            ("asanoha", "Asanoha"),
            ("kikko", "Kikkō"),
            ("uroko", "Uroko"),
            ("tatewaku", "Tatewaku"),
            ("none", t("config.appearance.texture.none")),
        ],
        tex_val,
        view._on_texture_change,
    )
    view._texture_intensity_seg = app_segmented_control(
        [
            ("subtle", t("config.appearance.background.intensity_subtle")),
            ("normal", t("config.appearance.background.intensity_normal")),
            ("vivid", t("config.appearance.background.intensity_vivid")),
        ],
        settings_store.get_bg_texture_intensity(),
        on_change=getattr(view, "_on_texture_intensity_change", None),
    )
    view._texture_intensity_seg.disabled = tex_val == "none"
    scene_blur_sw = app_switch(
        value=settings_store.get_scene_blur_bg(),
        on_change=getattr(view, "_on_scene_blur_change", None),
    )
    view._texture_intensity_row = cfg_row(
        t("config.appearance.background.intensity_label"),
        t("config.appearance.background.intensity_desc"),
        view._texture_intensity_seg,
    )
    fondo_card = cfg_card(
        t("config.appearance.background.card_title"),
        t("config.appearance.background.card_subtitle"),
        [
            cfg_row(
                t("config.appearance.background.texture_label"),
                "",
                tex_seg,
                stacked=True,
            ),
            view._texture_intensity_row,
            cfg_row(
                t("config.appearance.background.scene_blur_label"),
                t("config.appearance.background.scene_blur_desc"),
                scene_blur_sw,
            ),
        ],
    )

    view._explicit_badge_seg = OptionPreviews(
        "badge",
        [
            ("hanko", t("config.appearance.explicit.hanko")),
            ("letter", t("config.appearance.explicit.letter")),
        ],
        settings_store.get_explicit_badge_style(),
        view._on_explicit_badge_change,
    )
    explicit_card = cfg_card(
        t("config.appearance.explicit.card_title"),
        t("config.appearance.explicit.card_subtitle"),
        [
            cfg_row(
                t("config.appearance.explicit.label"),
                t("config.appearance.explicit.desc"),
                view._explicit_badge_seg,
                stacked=True,
            ),
        ],
    )

    sync_dependent_rows(view)
    return [tema_card, estilo_card, fondo_card, explicit_card]


# ── Sección 08: Datos ──────────────────────────────────────────────────


def build_datos_section(view: Any) -> list[ft.Control]:
    """Cachés en disco, historial y restablecimiento de ajustes."""
    view._search_cache_text = app_text(
        view._data_stats.get("search_cache", t("config.common.calculating")),
        size=11, color=TEXT_MUTED, font_family=mono_family("regular"),
    )
    view._releases_cache_text = app_text(
        view._data_stats.get("releases_cache", t("config.common.calculating")),
        size=11, color=TEXT_MUTED, font_family=mono_family("regular"),
    )
    view._local_index_text = app_text(
        view._data_stats.get("local_index", t("config.common.calculating")),
        size=11, color=TEXT_MUTED, font_family=mono_family("regular"),
    )
    view._history_text = app_text(
        view._data_stats.get("history", t("config.common.calculating")),
        size=11, color=TEXT_MUTED, font_family=mono_family("regular"),
    )
    view._rebuild_index_btn = _ghost_btn(
        t("config.data.index.btn_rebuild"), PIcons.ARROWS_CLOCKWISE, view._on_rebuild_local_index, width=130, height=34,
    )

    cache_card = cfg_card(
        t("config.data.cache.card_title"),
        "",
        [
            cfg_row(
                t("config.data.cache.search_label"),
                t("config.data.cache.search_desc"),
                ft.Row(
                    controls=[
                        view._search_cache_text,
                        _ghost_btn(t("config.data.cache.btn_clear"), PIcons.TRASH, view._on_clear_search_cache, width=110, height=34),
                    ],
                    spacing=SPACE_3,
                    run_spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ),
            cfg_row(
                t("config.data.cache.releases_label"),
                t("config.data.cache.releases_desc"),
                ft.Row(
                    controls=[
                        view._releases_cache_text,
                        _ghost_btn(t("config.data.cache.btn_clear"), PIcons.TRASH, view._on_clear_releases_cache, width=110, height=34),
                    ],
                    spacing=SPACE_3,
                    run_spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ),
            cfg_row(
                t("config.data.index.label"),
                t("config.data.index.desc"),
                ft.Row(
                    controls=[view._local_index_text, view._rebuild_index_btn],
                    spacing=SPACE_3,
                    run_spacing=SPACE_2,
                    wrap=True,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ),
        ],
    )

    historial_card = cfg_card(
        t("config.data.history.card_title"),
        "",
        [
            cfg_row(
                t("config.data.history.transfers_label"),
                t("config.data.history.transfers_desc"),
                view._history_text,
            ),
        ],
    )

    reset_btn = ft.OutlinedButton(
        content=ft.Row(
            controls=[
                app_icon(PIcons.ARROWS_COUNTER_CLOCKWISE, size=16, color=ERROR_COL),
                ft.Text(t("config.data.reset.btn"), color=ERROR_COL, font_family=FONT_HEADLINE, opacity=1.0),
            ],
            tight=True,
            spacing=SPACE_2,
            alignment=ft.MainAxisAlignment.CENTER,
        ),
        height=34,
        on_click=view._on_reset_settings,
        style=ft.ButtonStyle(
            side={
                ft.ControlState.DEFAULT: ft.BorderSide(0.8, ERROR_COL),
                ft.ControlState.HOVERED: ft.BorderSide(1.2, ERROR_COL),
            },
            shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
            padding=ft.Padding.symmetric(horizontal=14, vertical=6),
        ),
    )
    delicate_card = cfg_card(
        t("config.data.danger.card_title"),
        "",
        [
            cfg_row(
                t("config.data.reset.label"),
                t("config.data.reset.desc"),
                reset_btn,
            ),
        ],
    )
    return [cache_card, historial_card, delicate_card]


# ── Sección 09: Acerca de ──────────────────────────────────────────────


def _shortcut_rows() -> list[ft.Control]:
    rows: list[ft.Control] = []
    for sc in SHORTCUTS:
        kbd = ft.Container(
            bgcolor=BG_LIST,
            border=ft.Border.all(0.8, BORDER_LIGHT),
            border_radius=RADIUS_SM,
            padding=ft.Padding.symmetric(horizontal=8, vertical=3),
            content=app_text(sc.hint(), size=11, color=TEXT_PRIMARY, font_family=mono_family("regular")),
        )
        rows.append(cfg_row(sc.description, "", kbd))
    return rows


from ui.shell.nav_rail import brand_logo_bytes


def build_acerca_section(view: Any, *, wide: bool = False) -> list[ft.Control]:
    """Melomaniac, actualizaciones, acceso directo y atajos partidos (disclosure o 2 columnas)."""
    from ui.mobile import is_android, is_mobile_preview

    on_android = is_android(getattr(view, "_page_ref", None)) or is_mobile_preview()
    view._version_text = app_text(
        f"v{APP_VERSION}", size=12, color=TEXT_PRIMARY, font_family=mono_family("regular"),
    )
    view._update_check_btn = _ghost_btn(
        t("config.about.updates.btn_check"), PIcons.ARROWS_CLOCKWISE, view._on_check_updates, width=130, height=34,
    )
    view._update_result_col = ft.Column(spacing=SPACE_2)

    env_str = (
        f"Python {sys.version_info.major}.{sys.version_info.minor} · "
        f"Flet {getattr(ft, '__version__', '1.1.2')} · {platform.system()}"
    )
    view._deps_status_text = app_text(
        t("config.about.deps_checking"),
        size=11,
        color=TEXT_MUTED,
        font_family=mono_family("regular"),
    )
    view._deps_install_btn = _ghost_btn(
        t("config.about.deps_install_ffmpeg_btn"),
        PIcons.DOWNLOAD_SIMPLE,
        view._on_install_ffmpeg,
        height=30,
    )
    view._deps_install_btn.visible = False
    view._deps_control_row = ft.Row(
        controls=[view._deps_status_text, view._deps_install_btn],
        spacing=SPACE_2,
        run_spacing=SPACE_2,
        wrap=True,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
        tight=True,
    )
    brand_header = ft.Row(
        controls=[
            ft.Image(
                src=brand_logo_bytes(),
                width=32,
                height=32,
                fit=ft.BoxFit.CONTAIN,
            ),
            ft.Column(
                controls=[
                    app_text("Melomaniac", size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                    app_text(t("config.about.tagline"), size=11, color=TEXT_MUTED),
                ],
                spacing=2,
                tight=True,
            ),
        ],
        spacing=SPACE_3,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    about_card = cfg_card(
        "Melomaniac",
        "",
        [
            brand_header,
            cfg_row(
                t("config.about.author_label"),
                "",
                app_text("Brimx · © 2026", size=12, color=TEXT_PRIMARY, font_family=mono_family("regular")),
            ),
            cfg_row(t("config.about.version_label"), "", view._version_text),
            cfg_row(
                t("config.about.updates.label"),
                t("config.about.updates.desc"),
                view._update_check_btn,
            ),
            view._update_result_col,
            cfg_row(
                t("config.about.welcome.label"),
                t("config.about.welcome.desc"),
                _ghost_btn(t("config.about.welcome.btn"), PIcons.SPARKLE, view._on_show_welcome, width=165, height=34),
            ),
            cfg_row(
                t("config.about.whats_new.label"),
                t("config.about.whats_new.desc"),
                _ghost_btn(
                    t("config.about.whats_new.btn"),
                    PIcons.INFO,
                    getattr(view, "_on_show_whats_new", lambda _e=None: None),
                    width=165,
                    height=34,
                ),
            ),
            cfg_row(
                t("config.about.feedback.label"),
                t("config.about.feedback.desc"),
                _ghost_btn(t("config.about.feedback.btn"), PIcons.QUESTION, view._on_open_feedback, width=165, height=34),
            ),
            cfg_row(
                t("config.about.environment_label"),
                "",
                ft.Row(
                    controls=[app_text(env_str, size=11, color=TEXT_MUTED, font_family=mono_family("regular"))],
                    wrap=True,
                    tight=True,
                ),
            ),
            *(
                []
                if on_android
                else [cfg_row(t("config.about.deps_label"), "", view._deps_control_row)]
            ),
            cfg_row(
                t("config.about.diagnostics.label"),
                t("config.about.diagnostics.desc"),
                ft.Row(
                    controls=[
                        _ghost_btn(
                            t("config.about.diagnostics.btn_copy"),
                            PIcons.COPY,
                            getattr(view, "_on_copy_diagnostics", lambda _e=None: None),
                            height=34,
                        ),
                        *(
                            []
                            if (on_android or __import__("ui.mobile", fromlist=["is_mobile_preview"]).is_mobile_preview())
                            else [
                                _ghost_btn(
                                    t("config.about.diagnostics.btn_open_folder"),
                                    PIcons.FOLDER_OPEN,
                                    getattr(view, "_on_open_data_dir", lambda _e=None: None),
                                    height=34,
                                )
                            ]
                        ),
                    ],
                    spacing=SPACE_2,
                    tight=True,
                    wrap=True,
                ),
            ),
            ft.ExpansionTile(
                title=app_text(t("config.about.credits_label"), size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                subtitle=app_text(t("config.about.credits_subtitle"), size=11, color=TEXT_MUTED, font_family=FONT_TEXT),
                icon_color=ACCENT,
                collapsed_icon_color=TEXT_MUTED,
                expanded=False,
                controls=[
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                        content=ft.Column(
                            controls=[
                                cfg_row(_name, _lic)
                                for _name, _lic in [
                                    ("Flet", "Apache-2.0"),
                                    ("ytmusicapi", "MIT"),
                                    ("spotapi", "GPL-3.0"),
                                    ("RapidFuzz", "MIT"),
                                    ("Mutagen", "GPL-2.0-or-later"),
                                    ("yt-dlp", "Unlicense"),
                                    ("Pillow", "MIT-CMU"),
                                    ("httpx", "BSD-3-Clause"),
                                    ("Phosphor", "MIT"),
                                    ("Stack Sans", "OFL-1.1"),
                                    ("IBM Plex", "OFL-1.1"),
                                    ("Noto Sans CJK", "OFL-1.1"),
                                ]
                            ],
                            spacing=SPACE_1,
                        ),
                    )
                ],
            ),
            cfg_row(
                t("config.about.legal.label"),
                t("config.about.legal.desc"),
                _ghost_btn(t("config.about.legal.btn"), PIcons.INFO, view._on_show_legal_notice, width=130, height=34),
            ),
        ],
    )

    view._shortcut_status_text = app_text(
        t("config.about.shortcut.checking"), size=11, color=TEXT_PRIMARY, font_family=FONT_TEXT,
    )
    view._shortcut_location_text = app_text(
        "", size=FS_META, color=TEXT_MUTED, font_family=mono_family("regular"),
        max_lines=1, overflow=ft.TextOverflow.ELLIPSIS, visible=False,
    )
    view._shortcut_warning_text = app_text(
        "", size=11, color=WARNING, font_family=FONT_TEXT, visible=False,
    )
    view._shortcut_actions_row = ft.Row(spacing=SPACE_2, wrap=True, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    shortcut_card = cfg_card(
        t("config.about.shortcut.card_title"),
        t("config.about.shortcut.card_subtitle"),
        [
            view._shortcut_status_text,
            view._shortcut_location_text,
            view._shortcut_warning_text,
            view._shortcut_actions_row,
        ],
    )

    if on_android:
        return [about_card]

    if wide:
        shortcuts_panel = cfg_card(
            t("config.about.shortcuts.title", count=len(SHORTCUTS)),
            t("config.about.shortcuts.wide_subtitle"),
            _shortcut_rows(),
        )
        return [
            ft.Row(
                controls=[
                    ft.Column(controls=[about_card, shortcut_card], spacing=SPACE_3, expand=3),
                    ft.Column(controls=[shortcuts_panel], spacing=SPACE_3, expand=2),
                ],
                spacing=SPACE_4,
                vertical_alignment=ft.CrossAxisAlignment.START,
            )
        ]

    shortcuts_disclosure = apply_paper_relief(
        ft.Container(
            bgcolor=BG_SURFACE,
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
            content=ft.ExpansionTile(
                title=app_text(t("config.about.shortcuts.title", count=len(SHORTCUTS)), size=13, color=TEXT_PRIMARY, font_family=FONT_HEADLINE),
                subtitle=app_text(t("config.about.shortcuts.disclosure_subtitle"), size=11, color=TEXT_MUTED, font_family=FONT_TEXT),
                icon_color=ACCENT,
                collapsed_icon_color=TEXT_MUTED,
                expanded=False,
                controls=[
                    ft.Container(
                        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
                        content=ft.Column(controls=_shortcut_rows(), spacing=SPACE_1),
                    )
                ],
            ),
        ),
        layers=1,
        lift=PAPER_LIFT_SM,
        border_color=BORDER_MUTED,
        canto_color=BORDER_LIGHT,
    )
    return [about_card, shortcut_card, shortcuts_disclosure]


__all__ = [
    "CONFIG_SECTIONS",
    "THEMES",
    "build_acerca_section",
    "build_accesibilidad_section",
    "build_apariencia_section",
    "build_biblioteca_section",
    "build_conexiones_section",
    "build_datos_section",
    "build_descargas_section",
    "build_general_section",
    "build_reproduccion_section",
    "cfg_badge",
    "cfg_card",
    "cfg_row",
]
