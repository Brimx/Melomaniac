"""Control Flet NativeTrackList respaldado por CustomScrollView + SliverFixedExtentList nativo."""

from dataclasses import field
from typing import Any, Optional

import flet as ft


@ft.control("NativeTrackList")
class NativeTrackList(ft.LayoutControl):
    """Lista virtualizada nativa de pistas con soporte Image.file + Image.network y cabecera scrollable."""

    header: Optional[ft.Control] = None
    sub_header: Optional[ft.Control] = None
    items: list[dict[str, Any]] = field(default_factory=list)
    theme: dict[str, Any] = field(default_factory=dict)
    item_extent: float = 64.0
    cache_extent: float = 512.0
    bottom_padding: float = 0.0
    selection_mode: bool = False
    selected_ids: list[str] = field(default_factory=list)
    downloading_ids: list[str] = field(default_factory=list)
    downloaded_ids: list[str] = field(default_factory=list)
    playing_id: str = ""
    haptics_enabled: bool = True
    swipe_enabled: bool = False
    swipe_queue_label: str = ""
    swipe_favorite_label: str = ""

    # Al pasar este desplazamiento se avisa con ``on_scroll_past`` (0 = nunca).
    sticky_threshold: float = 0.0

    on_row_tap: Optional[ft.ControlEventHandler["NativeTrackList"]] = None
    on_row_long_press: Optional[ft.ControlEventHandler["NativeTrackList"]] = None
    on_row_action: Optional[ft.ControlEventHandler["NativeTrackList"]] = None
    on_row_menu: Optional[ft.ControlEventHandler["NativeTrackList"]] = None
    # data = {"index", "id", "action": "queue" (derecha) | "favorite" (izquierda)}
    on_row_swipe: Optional[ft.ControlEventHandler["NativeTrackList"]] = None

    # data = {"past": bool}
    on_scroll_past: Optional[ft.ControlEventHandler["NativeTrackList"]] = None

    async def scroll_to_top(self, animate: bool = False) -> None:
        """Desplaza la lista al inicio sin destruir el controlador nativo."""
        await self._invoke_method("scroll_to_top", {"animate": bool(animate)})
