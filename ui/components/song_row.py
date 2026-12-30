"""
Componentes de Fila de Canción.
Descripción: Componentes visuales para representar canciones en listas.
            SongRow reúne miniatura, metadatos, selección y estado.
            Las filas de carga viven en ui/components/skeletons.py.

Estrategia de Diseño:
    Las filas de canción implementan un sistema de feedback visual multi-nivel:

    1. Estados de hover: Cambio sutil de fondo para indicar interactividad
    2. Iconos de estado: Feedback visual del progreso de transferencia
    3. Checkboxes: Selección individual de canciones
    4. Thumbnails: Identificación visual rápida con fallback a icono
    5. Skeleton loading: Placeholder animado que reduce percepción de latencia

    La altura fija (64px) garantiza scroll suave y cálculos de virtualización
    precisos en listas largas (1000+ canciones).

Autor: Melomaniac Team
Fecha: 2026
"""

from __future__ import annotations

import itertools
from typing import Any, Callable, Sequence

import flet as ft

from core.i18n import t
from core.models import Track
from engine.covers import upscale_cover_url
from services import cover_cache, cover_warmer
from ui.theme.fonts import font_family_for, mono_family
from ui.theme.icons import PIcons, app_icon
from ui.theme.tokens import (
    BG_HOVER, SKELETON_DARK,
    TEXT_PRIMARY, TEXT_MUTED, DECOR_LINE,
    ACCENT, SUCCESS, BG_SURFACE, BORDER_ROW, ROW_DIVIDER_W,
    BG_INPUT,
    RADIUS_NONE, RADIUS_PILL, RADIUS_SM, SPACE_0, SPACE_4,
    MOTION_HOVER_MS,
    TRACK_POSITION_W,
)
from ui.components.context_menu import (
    ContextMenuAction,
    build_context_menu_button,
    wrap_with_context_menu,
)
from ui.components.skeletons import ITEM_H
from ui.components.widgets import (
    _status_icon,
    control_page,
    input_border,
    open_external,
    safe_update,
    selection_border,
    title_line_with_explicit,
    track_input_focus,
)



_DISK_CACHE_MIN_BOX = 96


def _resolve_thumb_src(img_url: str, *, box: int | None = None) -> str | bytes:
    """Resuelve la fuente de portada (URL escalada o bytes de caché local)."""
    # Subir resolución solo donde se nota: en filas de 40–55 px el bitmap
    # original alcanza y pedir 1000 px multiplicaría el tráfico de la lista.
    if not box or box >= _DISK_CACHE_MIN_BOX:
        target_px = 360 if (box and box <= 200) else 1000
        src: str | bytes = upscale_cover_url(img_url, px=target_px)
    else:
        src = img_url
    if box and box >= _DISK_CACHE_MIN_BOX and isinstance(src, str) and src.startswith(("http://", "https://")):
        cached = cover_cache.cached_bytes(src)
        if cached:
            src = cached
        else:
            cover_warmer.request(src)
    return src


def update_thumb_content(
    container: ft.Container,
    img_url: str,
    *,
    box: int | None = None,
    icon_size: int = 18,
) -> bool:
    """Actualiza la portada de ``container`` reutilizando ``ft.Image`` cuando existe.

    En Flutter, ``gapless_playback=True`` solo conserva el frame anterior si la
    instancia de ``ft.Image`` sigue montada y únicamente cambia ``src``; reemplazar
    ``container.content`` desmonta la imagen y pinta un frame vacío mientras
    decodifica de nuevo.
    """
    current = getattr(container, "content", None)
    if img_url:
        if isinstance(current, ft.Image):
            src = _resolve_thumb_src(img_url, box=box)
            changed = False
            if current.src != src:
                current.src = src
                changed = True
            if box is not None:
                if current.width != box:
                    current.width = box
                    changed = True
                if current.height != box:
                    current.height = box
                    changed = True
                target_cache = box * 2
                if current.cache_width != target_cache:
                    current.cache_width = target_cache
                    changed = True
                if current.cache_height != target_cache:
                    current.cache_height = target_cache
                    changed = True
            return changed
        container.content = _thumb_content_for(img_url, box=box, icon_size=icon_size)
        return True
    if isinstance(current, ft.Container):
        return False
    container.content = _thumb_content_for("", box=box, icon_size=icon_size)
    return True


def _thumb_content_for(
    img_url: str, *, box: int | None = None, icon_size: int = 18,
) -> ft.Control:
    """Contenido de miniatura que rellena y centra su recuadro. Nunca vacío.

    ``ft.Image`` no acepta ``alignment`` en Flet 1.0.5 y, sin tamaño propio,
    toma el intrínseco de la imagen: una portada con dimensiones inesperadas
    queda pegada a una esquina del recuadro recortado. Pasando ``box`` (el lado
    del contenedor que la recorta) la imagen ocupa exactamente ese cuadrado y
    COVER la centra siempre. ``box=None`` deja el tamaño intrínseco para los
    usos que no recortan.

    ``upscale_cover_url`` sube las portadas de CDN de Google (YouTube Music,
    ``=w120-h120-l90-rj``) a ``=s1000``: sin eso un recuadro grande amplía un
    bitmap de 120 px y se ve borroso. Es no-op para el resto de URLs.

    Las miniaturas grandes (``box >= _DISK_CACHE_MIN_BOX``) usan el caché de
    disco como data URI cuando ya está y encolan la descarga si no: ``ft.Image``
    no acepta rutas absolutas, así que la portada local solo puede viajar como
    data URI. Las filas pequeñas (48/55 px, cientos por lista) quedan en la URL
    de red para no inflar el árbol con base64.
    """
    if img_url:
        src = _resolve_thumb_src(img_url, box=box)
        size = (
            {
                "width": box,
                "height": box,
                "cache_width": box * 2,
                "cache_height": box * 2,
            }
            if box
            else {}
        )
        return ft.Image(
            src=src,
            fit=ft.BoxFit.COVER,
            gapless_playback=True,
            filter_quality=ft.FilterQuality.MEDIUM,
            error_content=app_icon(PIcons.MUSIC_NOTE, color=DECOR_LINE, size=icon_size),
            **size,
        )
    return ft.Container(
        content=app_icon(PIcons.MUSIC_NOTE, color=DECOR_LINE, size=icon_size),
        alignment=ft.Alignment.CENTER,
    )


def build_preview_row(track: Track, index: int) -> ft.Container:
    """
    Fila Preview readonly — espejo 1:1 de SongRow sin columna Estado/Sel.
    Mantiene ITEM_H, padding 16/0, spacing 16 y los mismos anchos de columna,
    tipografías y colores idénticos para alineación visual con SongRow.
    Solo quita Estado (26) y Checkbox (32) — resto idéntico.
    """
    # thumbnail idéntico a SongRow (55) con fallback
    from ui.theme import tokens as _tok

    thumb_content = _thumb_content_for(track.img_url, box=55)
    thumb = ft.Container(
        width=55, height=55,
        border_radius=_tok.RADIUS_ART,
        bgcolor=SKELETON_DARK,
        clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
        content=thumb_content,
    )
    num_label = ft.Text(
        str(index), size=11, color=TEXT_MUTED,
        font_family=mono_family("regular"),
        text_align=ft.TextAlign.CENTER,
        opacity=1.0,
        no_wrap=True,
    )
    title_text = ft.Text(
        track.name, size=13, color=TEXT_PRIMARY,
        font_family=font_family_for(track.name, "semibold"),
        overflow=ft.TextOverflow.ELLIPSIS,
        max_lines=1,
        opacity=1.0,
    )
    artist_text = ft.Text(
        track.artist, size=11, color=TEXT_MUTED,
        font_family=font_family_for(track.artist),
        overflow=ft.TextOverflow.ELLIPSIS,
        max_lines=1,
        opacity=1.0,
    )
    dur_text = ft.Text(
        track.duration, size=11, color=TEXT_MUTED,
        font_family=mono_family("regular"),
        opacity=1.0,
    )
    album_text = ft.Text(
        track.album or "—", size=11, color=TEXT_MUTED,
        font_family=font_family_for(track.album),
        overflow=ft.TextOverflow.ELLIPSIS,
        max_lines=1,
        opacity=1.0,
    )
    row_content = ft.Row(
        controls=[
            ft.Container(content=num_label, width=TRACK_POSITION_W, alignment=ft.Alignment.CENTER),
            thumb,
            ft.Column(
                controls=[title_line_with_explicit(title_text, bool(track.is_explicit)), artist_text],
                spacing=SPACE_0,
                tight=True,
                expand=3,
                alignment=ft.MainAxisAlignment.CENTER,
            ),
            ft.Container(content=album_text, expand=2, alignment=ft.Alignment.CENTER_LEFT),
            ft.Container(content=dur_text, width=48, alignment=ft.Alignment.CENTER),
        ],
        spacing=SPACE_4,
        vertical_alignment=ft.CrossAxisAlignment.CENTER,
    )
    row = ft.Container(
        height=ITEM_H,
        padding=ft.Padding.symmetric(horizontal=16, vertical=0),
        border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
        border_radius=RADIUS_NONE,
        bgcolor=ft.Colors.TRANSPARENT,
        content=row_content,
    )
    row._isolated = True
    return row




_SONG_ROW_KEY_SEQ = itertools.count(1)


class SongRow(ft.Container):
    """
    Fila interactiva de canción con hover, thumbnail, metadatos y controles.

    Representa una canción individual en la lista con todos sus metadatos
    visuales y controles de interacción. Implementa estados de hover para
    feedback táctil y actualización dinámica de estado de transferencia.

    Attributes:
        track: Instancia de Track con metadatos de la canción.
        _on_toggle: Callback ejecutado al cambiar el checkbox.
        _thumb: Container con thumbnail de álbum o icono fallback.
        _chk: Checkbox para selección de la canción.
        _status_icon: Icono indicando estado de transferencia.

    Methods:
        refresh: Actualiza la fila con nuevos datos del track.

    Example:
        >>> def on_toggle(track_id):
        ...     print(f"Toggled {track_id}")
        >>> row = SongRow(track, index=1, on_toggle=on_toggle)

    Note:
        La fila usa altura fija (ITEM_H=64px) para garantizar scroll
        suave y permitir virtualización eficiente en listas largas.
        El hover con animación de 100ms proporciona feedback táctil
        sin ser intrusivo.
    """

    def __init__(
        self,
        track: Track,
        index: int,
        on_toggle: Callable[[str], None],
        on_move: Callable[[str, int], None] | None = None,
        on_download: Callable[[str], None] | None = None,
        *,
        download_busy: bool = False,
        download_done: bool = False,
        on_play: Callable[[Track], Any] | None = None,
        on_play_next: Callable[[Track], Any] | None = None,
        on_start_radio: Callable[[Track], Any] | None = None,
        on_add_to_queue: Callable[[Track], Any] | None = None,
        on_add_to_playlist: Callable[[Track], Any] | None = None,
        on_open_external: Callable[[Track], Any] | None = None,
        extra_actions: Sequence[ContextMenuAction] | None = None,
        show_album: bool = True,
    ):
        """
        Inicializa una fila de canción con todos sus componentes visuales.

        Args:
            track: Instancia de Track con metadatos de la canción.
            index: Número de fila (1-indexed) mostrado al usuario.
            on_toggle: Callback (track_id: str) -> None ejecutado al
                      cambiar el estado del checkbox.
            on_move: Callback opcional (track_id, new_index) para Nº editable §8 — subir/bajar vía teclado.
            on_download: Callback opcional (track_id: str) -> None para descargar la pista.
            download_busy: True si ya hay una cola de descarga activa.
            download_done: True si la pista ya terminó de descargarse.
            on_play: Callback opcional para reproducir la pista desde menú contextual.
            on_play_next: Callback opcional para reproducir siguiente en cola.
            on_add_to_queue: Callback opcional para añadir a la cola.
            on_open_external: Callback opcional para abrir la pista en su plataforma.
            extra_actions: Acciones adicionales para el menú contextual.
        """
        self.track      = track
        self._on_toggle = on_toggle
        self._on_move = on_move
        self._on_download = on_download
        self._on_play = on_play
        self._on_play_next = on_play_next
        self._on_start_radio = on_start_radio
        self._on_add_to_queue = on_add_to_queue
        self._on_add_to_playlist = on_add_to_playlist
        self._on_open_external = on_open_external
        self._extra_actions = list(extra_actions or ())
        self._index = index
        self._hovered: bool = False
        self._download_busy: bool = bool(download_busy)
        self._download_done: bool = bool(download_done)
        # Último estado pintado: permite refrescar solo lo que cambió.
        self._last_selected = track.selected
        self._last_album = track.album or "—"
        self._last_status = track.transfer_status
        self._last_img_url = track.img_url

        # ──────────────────────────────────────────────────────────────
        # THUMBNAIL DE ÁLBUM CON FALLBACK
        # ──────────────────────────────────────────────────────────────
        # Intenta cargar imagen de álbum, fallback a icono si falla

        from ui.theme import tokens as _tok

        _thumb_content = _thumb_content_for(track.img_url, box=55)

        self._thumb = ft.Container(
            width=55, height=55,
            border_radius=_tok.RADIUS_ART,
            bgcolor=SKELETON_DARK,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content,
        )

        # ──────────────────────────────────────────────────────────────
        # CHECKBOX DE SELECCIÓN
        # ──────────────────────────────────────────────────────────────

        def _on_chk_change(e) -> None:
            self._last_selected = bool(getattr(e.control, "value", False))
            self.border = selection_border(self._last_selected)
            safe_update(self)
            on_toggle(track.id)

        self._chk = ft.Checkbox(
            value=track.selected,
            fill_color={
                ft.ControlState.SELECTED: ACCENT,
                ft.ControlState.DEFAULT:  BG_SURFACE,
            },
            check_color=TEXT_PRIMARY,
            border_side=ft.BorderSide(1.5, DECOR_LINE),
            on_change=_on_chk_change,
        )

        # ──────────────────────────────────────────────────────────────
        # ICONO DE ESTADO DE TRANSFERENCIA
        # ──────────────────────────────────────────────────────────────

        self._status_icon = _status_icon(track.transfer_status)
        self._hover_dl_icon = app_icon(PIcons.DOWNLOAD_SIMPLE, color=ACCENT, size=16)
        self._hover_dl_busy_icon = app_icon(PIcons.DOWNLOAD_SIMPLE, color=TEXT_MUTED, size=16)
        self._done_icon = app_icon(PIcons.CHECK_CIRCLE, color=SUCCESS, size=15, fill=True)
        self._status_cell_state: tuple | None = None

        # ──────────────────────────────────────────────────────────────
        # ELEMENTOS DE TEXTO
        # ──────────────────────────────────────────────────────────────

        # Nº de posición ligero: usa Text en reposo y crea TextField bajo demanda al
        # hacer clic (evita instanciar cientos de TextField al cargar una playlist).
        num_label = ft.Text(
            str(index), size=11, color=TEXT_MUTED,
            font_family=mono_family("regular"),
            text_align=ft.TextAlign.CENTER,
            opacity=1.0,
            no_wrap=True,
        )
        self._num_label = num_label
        self._num_cell = ft.Container(
            content=num_label,
            width=TRACK_POSITION_W,
            height=28,
            alignment=ft.Alignment.CENTER,
            border_radius=RADIUS_SM,
            on_click=self._begin_index_edit if self._on_move is not None else None,
        )

        title_text = ft.Text(
            track.name, size=13, color=TEXT_PRIMARY,
            font_family=font_family_for(track.name, "semibold"),
            overflow=ft.TextOverflow.ELLIPSIS,
            max_lines=1,
            opacity=1.0,
        )
        artist_text = ft.Text(
            track.artist, size=11, color=TEXT_MUTED,
            font_family=font_family_for(track.artist),
            overflow=ft.TextOverflow.ELLIPSIS,
            max_lines=1,
            opacity=1.0,
        )
        dur_text = ft.Text(
            track.duration, size=11, color=TEXT_MUTED,
            font_family=mono_family("regular"),
            opacity=1.0,
        )
        album_text = ft.Text(
            track.album or "—", size=11, color=TEXT_MUTED,
            font_family=font_family_for(track.album),
            overflow=ft.TextOverflow.ELLIPSIS,
            max_lines=1,
            opacity=1.0,
        )
        self._album_text = album_text

        # ──────────────────────────────────────────────────────────────
        # LAYOUT DE FILA
        # ──────────────────────────────────────────────────────────────
        # Estructura: [#] [Thumb] [Título/Artista] [Álbum] [Duración] [Estado] [✓]

        def _on_status_hover(e: ft.HoverEvent) -> None:
            if not (self._hovered and self._on_download is not None and not self._download_done and not self._download_busy):
                if self._status_cell.scale != 1.0:
                    self._status_cell.scale = 1.0
                    try:
                        self._status_cell.update()
                    except Exception:
                        pass
                return
            hovering = e.data == "true" or e.data is True
            self._status_cell.scale = 1.12 if hovering else 1.0
            try:
                self._status_cell.update()
            except Exception:
                pass

        self._status_cell = ft.Container(
            content=self._status_icon,
            width=26,
            height=26,
            border_radius=RADIUS_PILL,
            alignment=ft.Alignment.CENTER,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            animate_scale=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_hover=_on_status_hover,
        )
        self._sync_status_cell()
        self._menu_btn = build_context_menu_button(
            self.context_actions,
            tooltip=t("components.song_row.options_tooltip"),
            width=28,
            height=28,
            icon_size=16,
        )
        self._album_cell = ft.Container(
            content=album_text,
            expand=2,
            alignment=ft.Alignment.CENTER_LEFT,
            visible=bool(show_album),
        )
        drag_controls: list[ft.Control] = []
        if self._on_move is not None:
            drag_controls.append(
                ft.ReorderableDragHandle(
                    content=ft.Container(
                        width=18,
                        height=ITEM_H - 12,
                        alignment=ft.Alignment.CENTER,
                        content=app_icon(PIcons.DOTS_SIX_VERTICAL, size=14, color=DECOR_LINE),
                    ),
                    mouse_cursor=ft.MouseCursor.GRAB,
                )
            )
        row_content = ft.Row(
            controls=[
                *drag_controls,
                self._num_cell,
                self._thumb,
                ft.Column(
                    controls=[title_line_with_explicit(title_text, bool(track.is_explicit)), artist_text],
                    spacing=SPACE_0,
                    tight=True,
                    expand=3,
                    alignment=ft.MainAxisAlignment.CENTER,
                ),
                self._album_cell,
                ft.Container(content=dur_text,          width=48, alignment=ft.Alignment.CENTER),
                self._status_cell,
                ft.Container(content=self._chk,         width=32, alignment=ft.Alignment.CENTER),
                self._menu_btn,
            ],
            spacing=SPACE_4,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        super().__init__(
            key=f"sr_{next(_SONG_ROW_KEY_SEQ)}_{index}_{track.id}",
            height=ITEM_H,
            padding=ft.Padding.symmetric(horizontal=16, vertical=0),
            border=ft.Border.only(bottom=ft.BorderSide(ROW_DIVIDER_W, BORDER_ROW)),
            border_radius=RADIUS_NONE,
            bgcolor=ft.Colors.TRANSPARENT,
            animate=ft.Animation(MOTION_HOVER_MS, ft.AnimationCurve.EASE_OUT),
            on_hover=self._on_hover,
            content=wrap_with_context_menu(
                row_content,
                self.context_actions,
                title=track.name,
                get_page=lambda: control_page(self),
            ),
        )
        self._isolated = True

    def _begin_index_edit(self, _e=None) -> None:
        """Activa el campo numérico bajo demanda para mover la pista sin crear TextFields en masa."""
        if self._on_move is None or isinstance(self._num_cell.content, ft.TextField):
            return
        done = False

        def _finish(ev) -> None:
            nonlocal done
            if done:
                return
            done = True
            try:
                new_pos = int((ev.control.value or "").strip())
                if 1 <= new_pos <= 9999 and new_pos != self._index:
                    self._on_move(self.track.id, new_pos)
            except Exception:
                pass
            self._num_label.value = str(self._index)
            self._num_cell.content = self._num_label
            try:
                self._num_cell.update()
            except Exception:
                pass

        editor = track_input_focus(ft.TextField(
            value=str(self._index),
            width=TRACK_POSITION_W,
            height=28,
            autofocus=True,
            text_align=ft.TextAlign.CENTER,
            text_style=ft.TextStyle(size=11, color=TEXT_PRIMARY, font_family=mono_family("regular")),
            bgcolor=BG_INPUT,
            border=input_border(ft.Colors.TRANSPARENT, ACCENT, 6),
            content_padding=ft.Padding.symmetric(horizontal=2, vertical=4),
            dense=True,
            on_submit=_finish,
            on_blur=_finish,
        ))
        self._num_cell.content = editor
        try:
            self._num_cell.update()
        except Exception:
            pass

    def set_index(self, index: int) -> None:
        """Actualiza la posición visible sin reconstruir la fila."""
        if self._index == index:
            return
        self._index = index
        self._num_label.value = str(index)
        if isinstance(self._num_cell.content, ft.TextField):
            self._num_cell.content.value = str(index)

    def set_album_visible(self, visible: bool, *, update: bool = True) -> None:
        """Muestra u oculta la columna de álbum (D26 cuando el panel de cola empuja Gestión)."""
        target = bool(visible)
        if self._album_cell.visible == target:
            return
        self._album_cell.visible = target
        if update:
            try:
                self._album_cell.update()
            except Exception:
                pass

    def context_actions(self) -> list[ContextMenuAction]:
        """Construye las acciones contextuales disponibles para la canción."""
        tr = self.track
        actions: list[ContextMenuAction] = []
        if self._on_play is not None:
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_play"),
                    icon=PIcons.PLAY,
                    on_click=lambda: self._on_play(tr),
                )
            )
        if self._on_start_radio is not None:
            actions.append(ContextMenuAction(
                t("player.radio.start"),
                icon=PIcons.BROADCAST,
                on_click=lambda: self._on_start_radio(tr),
            ))
        if self._on_play_next is not None:
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_play_next"),
                    icon=PIcons.SKIP_FORWARD,
                    on_click=lambda: self._on_play_next(tr),
                )
            )
        if self._on_add_to_queue is not None:
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_add_queue"),
                    icon=PIcons.QUEUE,
                    on_click=lambda: self._on_add_to_queue(tr),
                )
            )
        if self._on_add_to_playlist is not None:
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_add_playlist"),
                    icon=PIcons.PLAYLIST,
                    on_click=lambda: self._on_add_to_playlist(tr),
                )
            )
        if self._on_download is not None:
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_downloaded")
                    if self._download_done
                    else t("components.song_row.action_download"),
                    icon=PIcons.DOWNLOAD_SIMPLE,
                    on_click=lambda: self._on_download(tr.id),
                    disabled=self._download_busy or self._download_done,
                )
            )
        if self._on_open_external is not None or tr.source_url:
            def _open_ext() -> None:
                if self._on_open_external is not None:
                    self._on_open_external(tr)
                else:
                    open_external(control_page(self), tr.source_url or "")

            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_open_external"),
                    icon=PIcons.ARROW_SQUARE_OUT,
                    on_click=_open_ext,
                )
            )
        if self._on_move is not None:
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_move_up"),
                    icon=PIcons.ARROW_UP,
                    on_click=lambda: self._on_move(tr.id, max(1, self._index - 1)),
                    disabled=self._index <= 1,
                    divider_before=bool(actions),
                )
            )
            actions.append(
                ContextMenuAction(
                    t("components.song_row.action_move_down"),
                    icon=PIcons.ARROW_DOWN,
                    on_click=lambda: self._on_move(tr.id, self._index + 1),
                )
            )
        actions.append(
            ContextMenuAction(
                t("components.song_row.action_deselect")
                if tr.selected
                else t("components.song_row.action_select"),
                icon=PIcons.CIRCLE if tr.selected else PIcons.CHECK_CIRCLE,
                on_click=lambda: self._on_toggle(tr.id),
                divider_before=bool(actions),
            )
        )
        actions.extend(self._extra_actions)
        return actions

    def _handle_download_click(self, _e=None) -> None:
        if self._download_busy or self._on_download is None:
            return
        self._on_download(self.track.id)

    def _sync_status_cell(self) -> None:
        status = self.track.transfer_status
        transfer_active = status in ("searching", "transferred", "not_found", "error", "revision_necesaria")
        if self._download_done:
            key: tuple = ("done",)
            if self._status_cell_state == key:
                return
            self._status_cell_state = key
            self._status_cell.content = self._done_icon
            self._status_cell.tooltip = t("components.song_row.status_downloaded")
            self._status_cell.on_click = None
            self._status_cell.scale = 1.0
            return
        if self._hovered and self._on_download is not None and not transfer_active:
            key = ("hover_dl", self._download_busy)
            if self._status_cell_state == key:
                return
            self._status_cell_state = key
            self._status_cell.content = (
                self._hover_dl_busy_icon if self._download_busy else self._hover_dl_icon
            )
            self._status_cell.tooltip = (
                t("components.song_row.status_downloading")
                if self._download_busy
                else t("components.song_row.action_download")
            )
            self._status_cell.on_click = (
                None if self._download_busy else self._handle_download_click
            )
            return
        key = ("status", status)
        if self._status_cell_state == key:
            return
        self._status_cell_state = key
        self._status_cell.content = _status_icon(status)
        self._status_cell.tooltip = None
        self._status_cell.on_click = None
        self._status_cell.scale = 1.0

    def _on_hover(self, e: ft.HoverEvent) -> None:
        """Maneja hover cambiando fondo y celda de descarga sin reconstruir controles."""
        hovered = e.data == "true" or e.data is True
        if self._hovered == hovered:
            return
        self._hovered = hovered
        self.bgcolor = BG_HOVER if hovered else ft.Colors.TRANSPARENT
        self._sync_status_cell()
        self.update()

    def refresh(
        self,
        track: Track,
        notify: bool = True,
        *,
        download_busy: bool | None = None,
        download_done: bool | None = None,
    ) -> bool:
        """
        Actualiza la fila con nuevos datos del track.

        Solo pinta los campos que cambiaron respecto al último render. En
        listas largas esto evita reemplazar el icono de estado y publicar una
        actualización por cada fila cuando solo cambió una selección.

        Args:
            track: Instancia actualizada de Track.
            notify: Si es True publica el cambio de esta fila. Los llamadores
                que actualizan muchas filas pueden pasar False y agrupar.
            download_busy: Si no es None, actualiza el bloqueo de descarga en curso.
            download_done: Si no es None, actualiza si la pista ya fue descargada.

        Returns:
            True si algún campo visual cambió.
        """
        dirty = False
        self.track = track

        if self._last_selected != track.selected:
            self._last_selected = track.selected
            self._chk.value = track.selected
            dirty = True

        album = track.album or "—"
        if self._last_album != album:
            self._last_album = album
            self._album_text.value = album
            dirty = True

        # La portada puede resolverse después del primer render (descarga o
        # lectura local). Sin esto la fila se queda con el icono de respaldo.
        if self._last_img_url != track.img_url:
            self._last_img_url = track.img_url
            update_thumb_content(self._thumb, track.img_url, box=55)
            dirty = True

        status_changed = self._last_status != track.transfer_status
        if status_changed:
            self._last_status = track.transfer_status

        busy_changed = download_busy is not None and self._download_busy != bool(download_busy)
        if busy_changed:
            self._download_busy = bool(download_busy)

        done_changed = download_done is not None and self._download_done != bool(download_done)
        if done_changed:
            self._download_done = bool(download_done)

        if status_changed or busy_changed or done_changed:
            self._sync_status_cell()
            dirty = True

        if dirty and notify:
            self.update()
        return dirty
