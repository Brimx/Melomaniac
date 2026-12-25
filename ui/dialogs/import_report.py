"""Líneas de un archivo que no se leyeron bien: buscarlas y añadirlas a la copia local."""

from __future__ import annotations

import asyncio

import flet as ft

from core.i18n import t, tn
from core.models import Track
from engine.local_manifests import append_tracks_to_manifest
from ui.components.widgets import (
    _status_icon,
    app_dialog,
    app_text,
    close_dialog,
    dialog_action,
    notify,
    show_dialog,
)
from ui.dialogs.recovery_panel import AlternativeSearchPanel, RecoveryCandidate
from ui.theme.fonts import FONT_TEXT
from ui.theme.icons import PIcons
from ui.theme.tokens import FS_SM, SPACE_2, SPACE_3, TEXT_MUTED, TEXT_PRIMARY

# Una lista de archivo no tiene plataforma de origen; YouTube Music busca sin cuenta.
_SEARCH_PLATFORM = "YouTube Music"
_MAX_ROWS = 200


class ImportReportDialog:
    """Lista de líneas pendientes con «Buscar»; cada una añadida queda resuelta."""

    def __init__(self, page: ft.Page, manifest, skipped: list[tuple[int, str]], view=None) -> None:
        self.page = page
        self.manifest = manifest
        self.skipped = list(skipped)
        self.view = view
        self._resolved: dict[int, str] = {}  # índice -> resultado en pantalla
        self._active = 0
        self._panel: AlternativeSearchPanel | None = None
        self._body = ft.Column(spacing=SPACE_3, tight=True)
        self._dlg: ft.AlertDialog | None = None

    def show(self) -> None:
        self._render()
        self._dlg = app_dialog(
            t("library.import_report.title"),
            ft.Container(content=self._body, max_width=560),
            [dialog_action(t("dialogs.common.close"), self._on_close, kind="primary")],
            width=None,
            icon=PIcons.WARNING_CIRCLE,
            scrollable=True,
            page=self.page,
        )
        show_dialog(self.page, self._dlg)

    def _searchable(self) -> bool:
        return hasattr(getattr(self.view, "app_state", None), "search_candidates")

    def _render(self) -> None:
        if self._panel is not None:
            self._panel.close()
            self._panel = None
        added = len(self._resolved)
        controls: list[ft.Control] = [
            app_text(
                t("library.import_report.hint", name=self.manifest.name),
                size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT,
            ),
            app_text(
                t(
                    "library.import_report.counts",
                    pending=len(self.skipped) - added,
                    added=tn("library.import_report.added_one", "library.import_report.added_other", added),
                ),
                size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_TEXT,
            ),
        ]
        controls.extend(self._row(index) for index in range(min(len(self.skipped), _MAX_ROWS)))
        if len(self.skipped) > _MAX_ROWS:
            controls.append(app_text(
                t("library.import_report.more", count=len(self.skipped) - _MAX_ROWS),
                size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT,
            ))
        self._body.controls = controls
        self._refresh()

    def _row(self, index: int) -> ft.Control:
        number, text = self.skipped[index]
        done = self._resolved.get(index)
        # Sin separadores sueltos del archivo («,Artista Título»).
        shown = " ".join(text.split()).strip(" ,;")
        lines: list[ft.Control] = [app_text(
            t("library.import_report.line", number=number, text=shown[:160]),
            size=FS_SM, color=TEXT_PRIMARY, font_family=FONT_TEXT,
        )]
        note = done or (t("library.import_report.damaged") if "\ufffd" in text else "")
        if note:
            lines.append(app_text(note, size=FS_SM, color=TEXT_MUTED, font_family=FONT_TEXT))
        controls: list[ft.Control] = [ft.Column(lines, spacing=0, tight=True, expand=True)]
        if done:
            controls.insert(0, _status_icon("found"))
        elif self._searchable():
            controls.append(dialog_action(
                t("dialogs.recovery.search_btn"),
                lambda _e, i=index: self._open_search(i),
                kind="primary",
                icon=PIcons.MAGNIFYING_GLASS,
            ))
        return ft.Row(controls, spacing=SPACE_2, vertical_alignment=ft.CrossAxisAlignment.CENTER)

    def _open_search(self, index: int) -> None:
        self._active = index
        text = self.skipped[index][1]
        query = " ".join(text.replace("\ufffd", " ").replace(",", " ").split())

        async def _search(value: str) -> list[Track]:
            return list(await self.view.app_state.search_candidates(_SEARCH_PLATFORM, value, 5) or [])

        self._panel = AlternativeSearchPanel(
            self.page,
            Track(id="", name=query, artist="", album="", duration="", img_url="", platform=""),
            search_fn=_search,
            on_select=self._add,
            initial_query=query,
            header_controls=[dialog_action(
                t("dialogs.transfer_report.back_to_report"),
                lambda _e: self._render(),
                kind="muted",
                icon=PIcons.ARROW_LEFT,
            )],
            on_refresh=self._refresh,
        )
        self._body.controls = [self._panel]
        self._refresh()
        self.page.run_task(self._panel.run_search)

    async def _add(self, cand: RecoveryCandidate) -> None:
        index = self._active
        try:
            updated, added = await asyncio.to_thread(
                append_tracks_to_manifest, self.manifest.manifest_id, [cand.track]
            )
        except (OSError, ValueError) as exc:
            updated, added = None, 0
            notify(self.page, t("library.import_report.add_failed", error=exc), kind="error")
        if updated is None:
            self._render()
            return
        key = "dialogs.transfer_report.resolved_reason" if added else "library.import_report.already"
        self._resolved[index] = f"{t(key)}: {cand.track.name}"
        self.view.library_state.notify()
        self._render()

    def _on_close(self, _e=None) -> None:
        if self._panel is not None:
            self._panel.close()
        close_dialog(self.page, self._dlg)

    def _refresh(self) -> None:
        try:
            self._body.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
