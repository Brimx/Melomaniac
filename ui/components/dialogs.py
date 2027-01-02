"""ui/components/dialogs.py — Diálogos, avisos, hojas inferiores y apertura de enlaces."""

from __future__ import annotations

import asyncio
from typing import Any

import flet as ft

from core.i18n import t, tn
from ui.components.base import control_page, mini_view, safe_update
from ui.components.scaling import app_text
from ui.theme.fonts import FONT_HEADLINE, FONT_HEADLINE_BOLD, FONT_TEXT, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    ACCENT,
    BG_PANEL,
    BG_SURFACE,
    BORDER_CONTROL,
    BORDER_MUTED,
    ERROR_COL,
    FS_META,
    MOTION_PRESS_MS,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    SWIPE_MIN_DISTANCE,
    SWIPE_MIN_VELOCITY,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
    WARN_BG,
    WARN_BORDER,
)


def dialog_action(
    text: str,
    on_click,
    kind: str = "primary",
    icon: str | None = None,
) -> ft.TextButton:
    """Acción de diálogo canónica. kind: primary/muted/danger."""
    from ui.theme.tokens import ACTION_BTN_H

    color = {"primary": ACCENT, "muted": TEXT_MUTED, "danger": WARNING}.get(kind, ACCENT)
    is_glyph = bool(icon and len(icon) == 1 and ord(icon) >= 0xE000)
    btn_style = ft.ButtonStyle(
        color={ft.ControlState.DEFAULT: color},
        shape=ft.RoundedRectangleBorder(radius=RADIUS_SHARP),
        animation_duration=MOTION_PRESS_MS,
    )
    if is_glyph:
        content = ft.Row(
            [app_icon(icon, size=16, color=color), ft.Text(text, color=color, font_family=FONT_HEADLINE)],
            alignment=ft.MainAxisAlignment.CENTER,
            tight=True,
            spacing=SPACE_2,
        )
        return ft.TextButton(
            content=content,
            on_click=on_click,
            height=ACTION_BTN_H,
            style=btn_style,
        )
    return ft.TextButton(
        text,
        icon=icon,
        on_click=on_click,
        height=ACTION_BTN_H,
        style=btn_style,
    )


def _sanitize_scrollable_tree(
    node: Any,
    *,
    bounded_h: bool = False,
    parent_axis: str = "vertical",
    inside_wrap: bool = False,
) -> None:
    """Evita ErrorWidget de Flutter limpiando ``expand`` en hijos no acotados o ``Row(wrap=True)``."""
    if node is None:
        return
    if inside_wrap and getattr(node, "expand", None) is not None:
        try:
            node.expand = None
        except Exception:
            pass
    elif parent_axis == "vertical" and not bounded_h and getattr(node, "expand", None) is not None:
        try:
            node.expand = None
        except Exception:
            pass

    has_height = isinstance(getattr(node, "height", None), (int, float))
    next_bounded = bounded_h or has_height
    is_row = isinstance(node, ft.Row)
    is_wrap = is_row and bool(getattr(node, "wrap", False))
    is_scroll = getattr(node, "scroll", None) not in (None, False)
    child_bounded = False if (is_scroll and not is_row) else next_bounded
    child_axis = "horizontal" if is_row else "vertical"

    inner = getattr(node, "content", None)
    if inner is not None:
        _sanitize_scrollable_tree(
            inner,
            bounded_h=child_bounded,
            parent_axis="vertical",
            inside_wrap=False,
        )
    controls = getattr(node, "controls", None)
    if isinstance(controls, (list, tuple)):
        for child in controls:
            _sanitize_scrollable_tree(
                child,
                bounded_h=child_bounded,
                parent_axis=child_axis,
                inside_wrap=is_wrap,
            )


def adapt_dialog_for_compact(
    page: ft.Page | None,
    dlg: ft.AlertDialog,
) -> ft.AlertDialog:
    """Acota ancho, paddings y botones de diálogo para compacto sin escala colosal (A1/F2)."""
    from ui.mobile import is_compact
    from ui.theme.tokens import ACTION_BTN_H, MOBILE_DIALOG_MARGIN

    if not is_compact(page):
        return dlg
    own_scroll = getattr(dlg, "_own_scroll", False)

    raw_w = 0.0
    if page is not None:
        try:
            raw_w = float(
                getattr(page, "width", 0)
                or getattr(getattr(page, "window", None), "width", 0)
                or 0
            )
        except (TypeError, ValueError):
            raw_w = 0.0

    # Margen e inset compactos para aprovechar todo el ancho útil de 360-390 px.
    try:
        dlg.inset_padding = ft.Padding.symmetric(horizontal=14, vertical=18)
        dlg.content_padding = ft.Padding.only(left=16, top=12, right=16, bottom=10)
        dlg.actions_padding = ft.Padding.only(left=14, right=14, bottom=12)
    except Exception:
        pass

    eff_screen = raw_w if raw_w > 0 else 390.0
    max_w = max(240.0, eff_screen - max(float(MOBILE_DIALOG_MARGIN), 28.0) - 32.0)

    # Acota tanto el contenedor exterior de app_dialog como un posible contenedor interior.
    content = getattr(dlg, "content", None)
    for node in (content, getattr(content, "content", None)):
        if node is None:
            continue
        cur_w = getattr(node, "width", None)
        if isinstance(cur_w, (int, float)) and cur_w > max_w:
            try:
                node.width = max_w
            except Exception:
                pass
    # Con scroll propio, otro por fuera se quedaría con el gesto.
    dlg.scrollable = not own_scroll
    # ``_bounded_content``: el contenido ya reparte el alto y conserva sus ``expand``.
    _sanitize_scrollable_tree(content, bounded_h=getattr(dlg, "_bounded_content", False))

    field_max_w = max(200.0, max_w - 8.0)
    stack = [content]
    while stack:
        cur = stack.pop()
        if cur is None:
            continue
        if isinstance(cur, (ft.Dropdown, ft.TextField)):
            w = getattr(cur, "width", None)
            if isinstance(w, (int, float)) and w > field_max_w:
                try:
                    cur.width = field_max_w
                except Exception:
                    pass
        inner = getattr(cur, "content", None)
        if inner is not None:
            stack.append(inner)
        ctrls = getattr(cur, "controls", None)
        if isinstance(ctrls, (list, tuple)):
            stack.extend(ctrls)

    # Botones de diálogo proporcionados (ACTION_BTN_H = 36) fuera de _ui_scale_host:
    # evita botones gigantes de 48 px que desproporcionan el diálogo en móvil.
    for act in list(getattr(dlg, "actions", None) or []):
        if isinstance(act, (ft.Button, ft.OutlinedButton, ft.TextButton)):
            try:
                act.height = ACTION_BTN_H
            except Exception:
                pass
    return dlg


def app_dialog(
    title: str | ft.Control,
    content: ft.Control,
    actions: list[ft.Control],
    *,
    width: float = 400,
    icon: str | None = None,
    actions_alignment: ft.MainAxisAlignment = ft.MainAxisAlignment.END,
    bgcolor: str | None = None,
    radius: float | None = None,
    scrollable: bool = False,
    page: ft.Page | None = None,
) -> ft.AlertDialog:
    """AlertDialog canónico OLED: modal + BG_PANEL + radio semántico."""
    from ui.theme import tokens as _tok

    eff_radius = _tok.RADIUS_SM if radius is None else radius
    eff_bg = bgcolor
    if eff_bg is None:
        eff_bg = _tok.BG_PANEL
    if isinstance(title, str):
        ic = icon or PIcons.INFO
        is_glyph = bool(ic and len(ic) == 1 and ord(ic) >= 0xE000)
        ico_ctrl = app_icon(ic, color=ACCENT, size=18) if is_glyph else ft.Icon(ic, color=ACCENT, size=18)
        title_ctrl: ft.Control = ft.Row(
            controls=[
                ico_ctrl,
                ft.Text(title, size=14, color=TEXT_PRIMARY, font_family=FONT_HEADLINE_BOLD),
            ],
            spacing=SPACE_2,
        )
    else:
        title_ctrl = title
    dlg = ft.AlertDialog(
        modal=True,
        title=title_ctrl,
        content=ft.Container(content=content, width=width, padding=ft.Padding.only(top=6)),
        actions=actions,
        actions_alignment=actions_alignment,
        bgcolor=eff_bg,
        shape=ft.RoundedRectangleBorder(radius=eff_radius),
        scrollable=scrollable,
    )
    return adapt_dialog_for_compact(page, dlg)


def show_dialog(page: ft.Page, dlg: ft.AlertDialog) -> None:
    """Abre ``dlg`` usando el canal estándar de ``page.show_dialog`` (adaptado a compacto)."""
    adapt_dialog_for_compact(page, dlg)
    apply_glass_dialog(page, dlg)
    page.show_dialog(dlg)


def fit_scroll(content: ft.Control, **column) -> ft.Container:
    """Scroll que mide lo que mide ``content`` y solo actúa si no cabe.

    En Flet una columna con scroll ocupa siempre todo el alto disponible: aquí
    se limita al alto real del contenido, que avisa cuando cambia. No usa
    ``page.height``, que puede quedarse con el valor del arranque.
    """
    # El margen evita recortar la etiqueta flotante de un campo en el borde.
    inner = ft.Container(content=content, padding=ft.Padding.only(top=6))
    box = ft.Container(content=ft.Column([inner], scroll=ft.ScrollMode.AUTO, tight=True, **column))

    def _fit(e) -> None:
        height = float(e.height or 0)
        if height > 0 and abs(height - float(box.max_height or 0)) >= 1:
            box.max_height = height
            safe_update(box)

    inner.on_size_change = _fit
    return box


def dialog_actions(dlg: ft.AlertDialog) -> list[ft.Control]:
    """Botones de ``dlg``, estén en el propio diálogo o en su cápsula de cristal."""
    row = getattr(dlg, "_glass_actions", None)
    return row.controls if row is not None else dlg.actions


def set_dialog_actions(dlg: ft.AlertDialog, actions: list[ft.Control]) -> None:
    """Cambia los botones de un diálogo ya abierto."""
    row = getattr(dlg, "_glass_actions", None)
    if row is not None:
        row.controls = list(actions)
        row.visible = bool(actions)
    else:
        dlg.actions = actions


def apply_glass_dialog(page: ft.Page, dlg: ft.AlertDialog) -> None:
    """Con cristal, mueve título, contenido y botones a una cápsula difuminada.

    ``AlertDialog`` no sabe difuminar: translúcido a secas se veía lavado. Un
    único desenfoque, más opaco que el de las barras para que el texto mande.
    """
    from services import settings_store
    from ui.theme import tokens as _tok

    if (
        not _tok.ACTIVE_GLASS_EFFECT
        or settings_store.get_reduce_motion()
        or not isinstance(dlg, ft.AlertDialog)
        or getattr(dlg, "_glass_actions", None) is not None
    ):
        return
    title, content, actions = dlg.title, dlg.content, list(dlg.actions or [])
    inset = dlg.content_padding if isinstance(dlg.content_padding, ft.Padding) else ft.Padding.all(_tok.SPACE_5)
    aligned = dlg.actions_alignment or ft.MainAxisAlignment.END
    spot = {
        ft.MainAxisAlignment.END: ft.Alignment.CENTER_RIGHT,
        ft.MainAxisAlignment.CENTER: ft.Alignment.CENTER,
        ft.MainAxisAlignment.START: ft.Alignment.CENTER_LEFT,
    }.get(aligned)
    row = ft.Row(
        controls=actions,
        alignment=aligned,
        spacing=_tok.SPACE_2,
        run_spacing=_tok.SPACE_2,
        # Los repartidos (SPACE_BETWEEN) necesitan el ancho completo de la fila.
        wrap=spot is not None,
        visible=bool(actions),
    )
    parts = [title] if isinstance(title, ft.Control) else []
    if content is not None:
        body = fit_scroll(content) if dlg.scrollable else content
        # Cede alto cuando no cabe: los botones quedan siempre a la vista.
        slot = ft.Container(content=body, expand=True, expand_loose=True)
        parts.append(slot)
    parts.append(ft.Container(content=row, alignment=spot) if spot is not None else row)
    radius = getattr(dlg.shape, "radius", None)
    dlg._glass_actions = row
    dlg.title, dlg.actions = None, []
    dlg.scrollable = False
    dlg.bgcolor = ft.Colors.TRANSPARENT
    dlg.elevation = 0
    dlg.content_padding = ft.Padding.all(0)
    dlg.content = ft.Container(
        width=(getattr(content, "width", None) or 400) + inset.left + inset.right,
        bgcolor=_tok._with_alpha_hex(_tok.GLASS_SURFACE, 0.88 if _tok.is_light_theme() else 0.80),
        blur=ft.Blur(_tok.GLASS_BLUR_SIGMA, _tok.GLASS_BLUR_SIGMA, ft.BlurTileMode.CLAMP),
        border=ft.Border.all(1, _tok.GLASS_BORDER),
        border_radius=radius if radius is not None else _tok.RADIUS_SM,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        padding=inset,
        content=ft.Column(parts, spacing=_tok.SPACE_3, tight=True),
    )


def close_dialog(page: ft.Page, dlg: ft.AlertDialog | None) -> None:
    """Cierra ``dlg`` actualizando solo el diálogo (evita ``page.update()`` completo)."""
    if dlg is None:
        return
    try:
        dlg.open = False
        if control_page(dlg) is not None:
            dlg.update()
        else:
            page.update()
    except Exception:
        try:
            page.update()
        except Exception:
            pass


def confirm_delete_downloads(page: ft.Page, count: int, on_confirm) -> None:
    """Pide confirmación antes de borrar ``count`` descargas: el borrado no se deshace."""

    def _close(_e=None) -> None:
        close_dialog(page, dlg)

    def _confirm(_e=None) -> None:
        close_dialog(page, dlg)
        on_confirm()

    body = tn("downloads.delete.confirm_body_one", "downloads.delete.confirm_body_other", count)
    dlg = app_dialog(
        title=t("downloads.delete.confirm_title"),
        content=app_text(body, size=12, color=TEXT_MUTED),
        actions=[
            dialog_action(t("config.connections.sign_out.cancel"), _close, kind="muted"),
            dialog_action(t("downloads.delete.confirm_btn"), _confirm, kind="danger"),
        ],
        page=page,
    )
    show_dialog(page, dlg)


def notify(
    page: ft.Page,
    msg: str,
    kind: str = "info",
    *,
    action: str | None = None,
    on_action=None,
    duration: int | None = None,
) -> ft.SnackBar:
    """Toast flotante en esquina inferior derecha con duración máxima garantizada."""
    mini = mini_view(page)
    if mini is not None:
        # Un SnackBar taparía el mini entero: el aviso ocupa su línea de artista.
        mini.show_notice(msg, kind)
        return ft.SnackBar(content=ft.Text(msg))
    from ui.components.surfaces import apply_surface_style
    from ui.mobile import is_compact
    from ui.theme import tokens as _tok

    use_glass = bool(_tok.ACTIVE_GLASS_EFFECT) and kind != "error"
    bgcolor = _tok.ERROR_COL if kind == "error" else _tok.BG_PANEL
    max_ms = int(duration) if duration else (4500 if action else 3000)
    raw_w = getattr(page, "width", None)
    page_w = int(raw_w) if isinstance(raw_w, (int, float)) and raw_w > 0 else 0
    toast_w = 400 if action else 340
    left_margin = max(24, page_w - toast_w - 20) if page_w > toast_w + 44 else 24
    msg_txt = ft.Text(msg, color=_tok.TEXT_PRIMARY, font_family=FONT_TEXT, size=12, opacity=1.0)
    if use_glass:
        toast_box = apply_surface_style(
            ft.Container(
                content=msg_txt,
                padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            ),
            kind="toast",
            is_mobile=is_compact(page),
        )
        snack = ft.SnackBar(
            content=toast_box,
            bgcolor=ft.Colors.TRANSPARENT,
            elevation=0,
            padding=ft.Padding.all(0),
            duration=max_ms,
            persist=False,
            behavior=ft.SnackBarBehavior.FLOATING,
            margin=ft.Margin.only(left=left_margin, right=20, bottom=92),
            shape=ft.RoundedRectangleBorder(radius=_tok.RADIUS_FLOAT if _tok.ACTIVE_SURFACE_STYLE == "floating" else _tok.RADIUS_SHARP),
            dismiss_direction=ft.DismissDirection.HORIZONTAL,
            action=action,
            on_action=on_action,
            show_close_icon=False,
        )
    else:
        snack = ft.SnackBar(
            content=msg_txt,
            bgcolor=bgcolor,
            duration=max_ms,
            persist=False,
            behavior=ft.SnackBarBehavior.FLOATING,
            margin=ft.Margin.only(left=left_margin, right=20, bottom=92),
            shape=ft.RoundedRectangleBorder(radius=_tok.RADIUS_SHARP),
            dismiss_direction=ft.DismissDirection.HORIZONTAL,
            action=action,
            on_action=on_action,
            show_close_icon=True,
            close_icon_color=_tok.ACCENT,
        )
    show_fn = getattr(page, "show_dialog", None)
    if callable(show_fn):
        try:
            show_fn(snack)
            return snack
        except Exception:
            pass
    page.overlay[:] = [
        c for c in page.overlay
        if not (isinstance(c, ft.SnackBar) and not getattr(c, "open", False))
    ]
    page.overlay.append(snack)
    snack.open = True
    page.update()
    return snack


def status_banner(
    message: str,
    *,
    icon: str = PIcons.INFO,
    kind: str = "warning",
    action: ft.Control | None = None,
) -> ft.Container:
    """Banner persistente de estado, con acción opcional.

    A diferencia de ``notify`` no desaparece solo: sirve para condiciones que
    el usuario debe resolver (FFmpeg ausente, rate limit en curso). El texto
    queda en ``container.content.controls[1]`` para poder actualizarlo sin
    reconstruir el banner.
    """
    accent = WARNING if kind == "warning" else ERROR_COL
    is_glyph = bool(icon and len(icon) == 1 and ord(icon) >= 0xE000)
    icon_ctrl = (
        app_icon(icon, color=accent, size=14)
        if is_glyph
        else ft.Icon(icon, color=accent, size=14)
    )
    row_controls: list[ft.Control] = [
        icon_ctrl,
        ft.Text(
            message,
            size=FS_META,
            color=accent,
            font_family=mono_family("regular"),
            opacity=1.0,
            expand=True,
        ),
    ]
    if action is not None:
        row_controls.append(action)
    return ft.Container(
        content=ft.Row(row_controls, spacing=SPACE_2,
                       vertical_alignment=ft.CrossAxisAlignment.CENTER),
        bgcolor=WARN_BG if kind == "warning" else BG_PANEL,
        border=ft.Border.all(0.8, WARN_BORDER if kind == "warning" else accent),
        border_radius=RADIUS_SHARP,
        padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        visible=False,
    )


def make_scroll_collapse_handler(
    targets,
    *,
    collapse_at: float = 28.0,
    expand_at: float = 8.0,
    up_delta: float = 16.0,
    min_extent: float = 120.0,
    cooldown_s: float = 0.25,
):
    """Devuelve ``(on_scroll, reset)`` para colapsar cabeceras al scrollear en móvil.

    Conserva ``item_extent`` en listas virtualizadas sin meter la cabecera dentro
    del ``ListView`` y evita rebotes de layout tras ocultar/mostrar controles.
    """
    import time as _time

    target_list = list(targets)
    state = {"collapsed": False, "last_px": 0.0, "toggled_at": 0.0}

    def _apply(collapsed: bool) -> None:
        state["collapsed"] = collapsed
        state["toggled_at"] = _time.monotonic()
        for ctrl in target_list:
            ctrl.visible = not collapsed
            safe_update(ctrl)

    def _on_scroll(e) -> None:
        pixels = float(getattr(e, "pixels", 0.0) or 0.0)
        raw_delta = getattr(e, "scroll_delta", None)
        delta = float(raw_delta) if raw_delta is not None else (pixels - state["last_px"])
        state["last_px"] = pixels
        max_ext = getattr(e, "max_scroll_extent", None)

        if pixels <= expand_at:
            if state["collapsed"]:
                _apply(False)
            return

        now = _time.monotonic()
        if (now - state["toggled_at"]) < cooldown_s:
            return

        if not state["collapsed"]:
            if max_ext is not None and float(max_ext) < min_extent:
                return
            if pixels >= collapse_at and delta > 4.0:
                _apply(True)
        elif delta <= -up_delta:
            _apply(False)

    def _reset() -> None:
        state["last_px"] = 0.0
        if state["collapsed"]:
            _apply(False)

    return _on_scroll, _reset


def wrap_swipe_down_dismiss(
    content: ft.Control,
    on_dismiss,
    *,
    on_tap=None,
    threshold: float = SWIPE_MIN_DISTANCE,
    velocity: float = SWIPE_MIN_VELOCITY,
) -> ft.GestureDetector:
    """Envuelve un tirador o cabecera de hoja para cerrar por swipe-down."""
    drag = {"dy": 0.0}

    def _on_update(e: ft.DragUpdateEvent) -> None:
        local = getattr(e, "local_delta", None)
        dy = float(local.y if local is not None else getattr(e, "delta_y", 0.0) or 0.0)
        drag["dy"] = max(0.0, drag["dy"] + dy)

    def _on_end(e: ft.DragEndEvent) -> None:
        vel = float(getattr(e, "primary_velocity", 0.0) or 0.0)
        moved = drag["dy"]
        drag["dy"] = 0.0
        if moved >= threshold or vel >= velocity:
            on_dismiss()

    def _on_cancel(_e=None) -> None:
        drag["dy"] = 0.0

    return ft.GestureDetector(
        content=content,
        on_tap=on_tap,
        on_vertical_drag_update=_on_update,
        on_vertical_drag_end=_on_end,
        on_vertical_drag_cancel=_on_cancel,
        drag_interval=16,
    )


def sheet_drag_handle(
    *,
    on_tap=None,
    on_dismiss=None,
    on_vertical_drag_update=None,
    on_vertical_drag_end=None,
    tooltip: str | None = None,
    subtle: bool = False,
) -> ft.Control:
    """Tirador superior para BottomSheets y escenas móviles."""
    if subtle:
        pill = ft.Container(
            width=36,
            height=4,
            bgcolor=BORDER_CONTROL,
            border_radius=RADIUS_SHARP,
            tooltip=tooltip,
        )
    else:
        pill = ft.Container(
            bgcolor=BG_SURFACE,
            border=ft.Border.all(1, BORDER_MUTED),
            border_radius=RADIUS_SHARP,
            padding=ft.Padding.symmetric(horizontal=SPACE_3 + SPACE_1, vertical=7),
            tooltip=tooltip,
            content=ft.Row(
                controls=[
                    ft.Container(width=12, height=2, bgcolor=BORDER_CONTROL),
                    ft.Container(width=38, height=3.5, bgcolor=ACCENT, border_radius=RADIUS_SHARP),
                    ft.Container(width=12, height=2, bgcolor=BORDER_CONTROL),
                ],
                spacing=SPACE_2,
                tight=True,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ),
        )
    bar = ft.Container(
        alignment=ft.Alignment.CENTER,
        padding=ft.Padding.symmetric(vertical=SPACE_2),
        content=pill,
    )
    if on_dismiss is not None and on_vertical_drag_update is None and on_vertical_drag_end is None:
        return wrap_swipe_down_dismiss(
            bar,
            on_dismiss,
            on_tap=on_tap if on_tap is not None else (lambda _e: on_dismiss()),
        )
    if on_tap is not None or on_vertical_drag_update is not None or on_vertical_drag_end is not None:
        return ft.GestureDetector(
            content=bar,
            on_tap=on_tap,
            on_vertical_drag_update=on_vertical_drag_update,
            on_vertical_drag_end=on_vertical_drag_end,
            drag_interval=16,
        )
    return bar


def _ensure_url_launcher(page: ft.Page) -> Any | None:
    """Obtiene o registra una instancia única de ``ft.UrlLauncher`` en ``page.services``."""
    launcher_cls = getattr(ft, "UrlLauncher", None)
    if launcher_cls is None:
        return None
    existing = getattr(page, "_url_launcher_service", None)
    if isinstance(existing, launcher_cls):
        return existing
    try:
        launcher = launcher_cls()
    except Exception:
        return None
    services = getattr(page, "services", None)
    if isinstance(services, list):
        services.append(launcher)
    try:
        setattr(page, "_url_launcher_service", launcher)
    except Exception:
        pass
    return launcher


def open_external(page: ft.Page | None, url: str) -> None:
    """Abre una URL externa usando ``ft.UrlLauncher`` (Flet 1.1.4+) o ``page.launch_url``.

    Cae a ``webbrowser.open`` en escritorio cuando no hay servicio Flet disponible.
    """
    if not url:
        return
    if page is not None:
        launcher = _ensure_url_launcher(page)
        if launcher is not None and hasattr(launcher, "launch_url"):
            async def _launch() -> None:
                try:
                    await launcher.launch_url(url)
                except Exception:
                    pass

            if hasattr(page, "run_task"):
                try:
                    page.run_task(_launch)
                    return
                except Exception:
                    pass
            try:
                asyncio.get_running_loop().create_task(_launch())
                return
            except RuntimeError:
                pass
    result = None
    try:
        if page is not None and hasattr(page, "launch_url"):
            result = page.launch_url(url)
    except Exception:
        result = None
    if asyncio.iscoroutine(result):
        try:
            asyncio.get_running_loop().create_task(result)
            return
        except RuntimeError:
            try:
                result.close()
            except Exception:
                pass
    elif result is not None:
        return
    try:
        import webbrowser

        webbrowser.open(url)
    except Exception:
        pass


def open_in_preferred_browser(
    page: ft.Page | None,
    url: str,
    preferred_source: str | None = None,
    *,
    platform: str | None = None,
) -> None:
    """Abre ``url`` en el navegador elegido si está instalado; si falla, cae al del sistema."""
    if not url:
        return
    try:
        from services.browser_session import resolve_browser_launch_command

        cmd, target_label = resolve_browser_launch_command(
            url, preferred_source, platform=platform
        )
    except Exception:
        cmd, target_label = None, None

    if cmd:
        try:
            import subprocess

            subprocess.Popen(
                cmd,
                start_new_session=True,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass

    open_external(page, url)
    if target_label and page is not None:
        notify(
            page,
            t("components.widgets.browser_fallback", browser=target_label),
            kind="info",
        )
