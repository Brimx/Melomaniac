"""ui/dialogs/recovery_panel.py — Panel reutilizable de búsqueda de alternativas."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable, Sequence

import flet as ft

from core.i18n import t, tn
from core.models import Track
from engine.match import _fuzzy_scores_triple
from engine.normalizer import build_search_query, clean_metadata
from ui.components.song_row import (
    _thumb_content_for,
    build_preview_row,
    title_line_with_explicit,
)
from ui.components.widgets import (
    _primary_btn,
    app_text,
    app_text_field,
    kicker,
    paper_shadow,
)
from ui.theme.fonts import FONT_HEADLINE_SEMI, FONT_TEXT, font_family_for, mono_family
from ui.theme.icons import PIcons
from ui.theme.tokens import (
    ACCENT,
    BG_INSET,
    BG_PANEL,
    BORDER_CONTROL,
    BORDER_ROW,
    BORDER_MUTED,
    ERROR_COL,
    FS_META,
    RADIUS_SHARP,
    RADIUS_SM,
    SPACE_0,
    SPACE_1,
    SPACE_2,
    SPACE_3,
    TEXT_MUTED,
    TEXT_PRIMARY,
    WARNING,
)


@dataclass
class RecoveryCandidate:
    """Candidato listo para renderizarse en ``AlternativeSearchPanel``."""

    track: Track
    score: float | None = None
    score_suffix: str = "%"
    note: str = ""
    used: bool = False
    payload: Any = None


def default_search_query(name: str, artist: str) -> str:
    """Construye la consulta inicial limpia para buscar alternativas."""
    clean_title, clean_artist = clean_metadata(str(name or ""), str(artist or ""))
    query = build_search_query(clean_title, clean_artist).strip()
    if query:
        return query
    return " ".join(part for part in (str(artist or "").strip(), str(name or "").strip()) if part)


def compute_match_score(original: Track, candidate: Track) -> float:
    """Calcula el puntaje fuzzy (0-100) entre la pista original y un candidato."""
    try:
        score, _, _ = _fuzzy_scores_triple(
            original.name, original.artist, candidate.name, candidate.artist,
        )
        return float(score)
    except Exception:  # pylint: disable=broad-exception-caught
        return 0.0


def track_from_entry(entry: dict | None) -> Track:
    """Reconstruye una copia fresca de ``Track`` desde una entrada de resultados."""
    data = entry if isinstance(entry, dict) else {}
    base = data.get("_track")
    if isinstance(base, Track):
        return replace(base)
    return Track(
        id=str(data.get("id") or ""),
        name=str(data.get("name") or ""),
        artist=str(data.get("artist") or ""),
        album=str(data.get("album") or ""),
        duration="",
        img_url="",
        platform=str(data.get("platform") or ""),
        duration_ms=int(data.get("duration_ms") or 0),
        isrc=data.get("isrc") or None,
        is_explicit=bool(data.get("is_explicit")),
        source_url=str(data.get("src_url") or data.get("source_url") or ""),
        source_path=str(data.get("path") or ""),
    )


def build_original_track_card(name: str, artist: str, reason: str = "") -> ft.Container:
    """Tarjeta resumen de la pista faltante/fallida antes de la búsqueda manual."""
    title_line = f"{name} — {artist}" if artist else (name or t("dialogs.recovery.untitled_track"))
    items: list[ft.Control] = [
        kicker(t("dialogs.recovery.original_kicker")),
        app_text(
            title_line,
            size=11, color=TEXT_PRIMARY,
            font_family=FONT_HEADLINE_SEMI,
            max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
        ),
    ]
    if reason:
        items.append(app_text(
            t("dialogs.recovery.reason", reason=reason),
            size=FS_META, color=WARNING, font_family=FONT_TEXT,
            max_lines=2, overflow=ft.TextOverflow.ELLIPSIS,
        ))
    return ft.Container(
        content=ft.Column(items, spacing=SPACE_1, tight=True),
        padding=SPACE_2,
        bgcolor=BG_INSET,
        border=ft.Border.all(1, BORDER_CONTROL),
        border_radius=RADIUS_SHARP,
        shadow=paper_shadow(),
    )


class AlternativeSearchPanel(ft.Column):
    """Panel reutilizable para buscar alternativas y recuperar pistas faltantes.

    Usado por ``TransferReportDialog``, ``DownloadsView`` y ``PlaylistDetailView``.
    """

    def __init__(
        self,
        page: ft.Page,
        original: Track,
        *,
        reason: str = "",
        search_fn: Callable[
            [str],
            Awaitable[Sequence[Track | RecoveryCandidate] | tuple[Sequence[Track | RecoveryCandidate], str]],
        ],
        on_select: Callable[[RecoveryCandidate], Awaitable[None] | None],
        search_label: str | None = None,
        hint_text: str | None = None,
        action_label: str | None = None,
        action_icon: str = PIcons.PLUS,
        empty_message: str | None = None,
        initial_query: str | None = None,
        header_controls: Sequence[ft.Control] = (),
        query_trailing: Sequence[ft.Control] = (),
        action_trailing: Sequence[ft.Control] = (),
        on_refresh: Callable[[], None] | None = None,
    ) -> None:
        super().__init__(spacing=SPACE_3, tight=True)
        self._page_ref = page
        self.original = original
        self.reason = reason
        self._search_fn = search_fn
        self._on_select = on_select
        self._action_label = action_label or t("dialogs.recovery.action_insert")
        self._action_icon = action_icon
        self._empty_message = empty_message or t("dialogs.recovery.empty_results")
        self._on_refresh = on_refresh
        self.searching = False
        self.selecting = False
        self.closed = False
        self._search_gen = 0
        self._action_buttons: list[ft.Control] = []
        self.last_query = (
            initial_query if initial_query is not None
            else default_search_query(original.name, original.artist)
        )

        self.query_field = app_text_field(
            value=self.last_query,
            label=search_label or t("dialogs.recovery.search_label"),
            hint_text=hint_text or t("dialogs.recovery.search_hint"),
            on_submit=lambda _e: self._page_ref.run_task(self.run_search),
            autofocus=True,
            expand=bool(query_trailing),
        )
        self.search_btn = _primary_btn(
            t("dialogs.recovery.search_btn"), PIcons.MAGNIFYING_GLASS,
            lambda _e: self._page_ref.run_task(self.run_search),
            height=38,
        )
        self.spinner = ft.ProgressRing(
            width=16, height=16, stroke_width=2, color=ACCENT, visible=False,
        )
        self.status_text = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
        self.results_column = ft.Column(spacing=SPACE_1, scroll=ft.ScrollMode.AUTO)

        query_ctrl: ft.Control = (
            ft.Row(
                [self.query_field, *query_trailing],
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            )
            if query_trailing
            else self.query_field
        )
        action_row = ft.Row(
            [
                self.search_btn,
                self.spinner,
                *action_trailing,
                ft.Container(expand=True),
                self.status_text,
            ],
            spacing=SPACE_2,
            vertical_alignment=ft.CrossAxisAlignment.CENTER,
        )

        self.controls = [
            *header_controls,
            build_original_track_card(original.name, original.artist, reason),
            query_ctrl,
            action_row,
            ft.Divider(height=1, color=BORDER_MUTED),
            self.results_column,
        ]

    def close(self) -> None:
        """Marca el panel como cerrado para ignorar respuestas tardías."""
        self.closed = True
        self._search_gen += 1

    def will_unmount(self) -> None:
        self.close()
        super().will_unmount()

    def set_status(self, message: str, *, kind: str = "muted") -> None:
        if self.closed:
            return
        color = ERROR_COL if kind == "error" else WARNING if kind == "warning" else TEXT_MUTED
        self.status_text.value = str(message or "")[:160]
        self.status_text.color = color
        self.refresh()

    async def run_search(self) -> None:
        if self.closed or self.searching or self.selecting:
            return
        query = (self.query_field.value or "").strip()
        if not query:
            self.set_status(t("dialogs.recovery.enter_query"), kind="warning")
            return
        self._search_gen += 1
        gen = self._search_gen
        self.searching = True
        self.search_btn.disabled = True
        self.spinner.visible = True
        self.status_text.value = t("dialogs.recovery.searching")
        self.status_text.color = TEXT_MUTED
        self.refresh()
        try:
            raw = await self._search_fn(query)
            if self.closed or gen != self._search_gen:
                return
            if isinstance(raw, tuple) and len(raw) == 2:
                items, empty_msg = raw
            else:
                items, empty_msg = raw, ""
            self.render_results(items, query, empty_message=empty_msg)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            if self.closed or gen != self._search_gen:
                return
            self.results_column.controls.clear()
            self._action_buttons.clear()
            self.status_text.value = t("dialogs.recovery.search_error", error=exc)[:160]
            self.status_text.color = ERROR_COL
        finally:
            if gen == self._search_gen:
                self.searching = False
            if not self.closed and gen == self._search_gen:
                self.search_btn.disabled = self.selecting
                self.spinner.visible = False
                self.refresh()

    def render_results(
        self,
        raw_candidates: Sequence[Track | RecoveryCandidate],
        query: str,
        *,
        empty_message: str = "",
    ) -> None:
        if self.closed:
            return
        self.results_column.controls.clear()
        self._action_buttons.clear()
        self.last_query = query
        candidates = [
            item if isinstance(item, RecoveryCandidate) else RecoveryCandidate(track=item)
            for item in (raw_candidates or ())
        ]
        if not candidates:
            self.status_text.value = (empty_message or self._empty_message)[:160]
            self.status_text.color = TEXT_MUTED
            return
        self.status_text.value = tn(
            "dialogs.recovery.results_count.one",
            "dialogs.recovery.results_count.other",
            len(candidates),
        )
        self.status_text.color = TEXT_MUTED
        try:
            from ui.mobile import is_compact as _is_compact

            compact = _is_compact(self._page_ref)
        except Exception:  # noqa: BLE001
            compact = False
        # El más parecido primero; ``sorted`` es estable y los empates (o los
        # que puntúan 0 por no poder calcularse) conservan el orden recibido.
        ranked = sorted(
            (
                (cand.score if cand.score is not None
                 else compute_match_score(self.original, cand.track), cand)
                for cand in candidates
            ),
            key=lambda item: -item[0],
        )
        for index, (score, cand) in enumerate(ranked, 1):
            preview = build_preview_row(cand.track, index)
            preview.bgcolor = BG_PANEL
            cand_status = app_text("", size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT, visible=False)
            action_btn = _primary_btn(
                self._action_label,
                self._action_icon,
                lambda _e, c=cand, st=cand_status: self._trigger_select(c, st),
                width=124,
                height=36,
            )
            action_btn.disabled = self.selecting
            self._action_buttons.append(action_btn)
            if compact:
                self.results_column.controls.append(
                    self._build_compact_candidate_row(cand, score, action_btn, cand_status)
                )
                continue
            row_items: list[ft.Control] = [
                ft.Container(content=preview, expand=True),
            ]
            if cand.used:
                row_items.append(
                    app_text(t("dialogs.recovery.already_tried"), size=FS_META, color=ERROR_COL, font_family=FONT_TEXT)
                )
            elif cand.note:
                row_items.append(
                    app_text(cand.note, size=FS_META, color=TEXT_MUTED, font_family=FONT_TEXT)
                )
            row_items.extend([
                cand_status,
                app_text(
                    f"{int(score)}{cand.score_suffix}",
                    size=FS_META,
                    color=ACCENT if score >= 70 else TEXT_MUTED,
                    font_family=mono_family(),
                ),
                action_btn,
            ])
            self.results_column.controls.append(ft.Row(
                row_items,
                spacing=SPACE_2,
                vertical_alignment=ft.CrossAxisAlignment.CENTER,
            ))

    def _build_compact_candidate_row(
        self,
        cand: RecoveryCandidate,
        score: float,
        action_btn: ft.Control,
        cand_status: ft.Text,
    ) -> ft.Control:
        """Fila móvil: miniatura + título/artista arriba; acción debajo.

        La fila de escritorio (``build_preview_row`` + botón fijo de 124 px)
        deja la columna de textos sin ancho en pantallas estrechas: el
        título y el artista desaparecen y solo quedan número, portada y %.
        """
        track = cand.track
        from ui.theme import tokens as _tok

        thumb = ft.Container(
            width=48,
            height=48,
            border_radius=_tok.RADIUS_ART,
            bgcolor=BG_INSET,
            clip_behavior=ft.ClipBehavior.ANTI_ALIAS,
            content=_thumb_content_for(track.img_url, box=48),
        )
        title_text = ft.Text(
            track.name, size=13, color=TEXT_PRIMARY,
            font_family=font_family_for(track.name, "semibold"),
            overflow=ft.TextOverflow.ELLIPSIS, max_lines=1,
        )
        artist_text = ft.Text(
            track.artist or "—", size=11, color=TEXT_MUTED,
            font_family=font_family_for(track.artist),
            overflow=ft.TextOverflow.ELLIPSIS, max_lines=1,
        )
        texts = ft.Column(
            [title_line_with_explicit(title_text, bool(track.is_explicit)), artist_text],
            spacing=SPACE_0, tight=True, expand=True,
            horizontal_alignment=ft.CrossAxisAlignment.START,
        )
        score_text = app_text(
            f"{int(score)}{cand.score_suffix}", size=FS_META,
            color=ACCENT if score >= 70 else TEXT_MUTED,
            font_family=mono_family(),
        )
        bottom_controls: list[ft.Control] = []
        if cand.used:
            bottom_controls.append(app_text(
                t("dialogs.recovery.already_tried"), size=FS_META,
                color=ERROR_COL, font_family=FONT_TEXT,
            ))
        elif cand.note:
            bottom_controls.append(app_text(
                cand.note, size=FS_META, color=TEXT_MUTED,
                font_family=FONT_TEXT, expand=True,
            ))
        bottom_controls.append(cand_status)
        bottom_controls.append(ft.Container(expand=True))
        bottom_controls.append(action_btn)
        return ft.Container(
            content=ft.Column([
                ft.Row(
                    [thumb, texts, score_text], spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
                ft.Row(
                    bottom_controls, spacing=SPACE_2,
                    vertical_alignment=ft.CrossAxisAlignment.CENTER,
                ),
            ], spacing=SPACE_1, tight=True),
            padding=ft.Padding.symmetric(horizontal=8, vertical=6),
            bgcolor=BG_PANEL,
            border=ft.Border.only(bottom=ft.BorderSide(1, BORDER_ROW)),
        )

    def _set_actions_disabled(self, disabled: bool) -> None:
        self.search_btn.disabled = disabled or self.searching
        for btn in self._action_buttons:
            btn.disabled = disabled

    def _trigger_select(self, cand: RecoveryCandidate, status_lbl: ft.Text | None = None) -> None:
        if self.closed or self.selecting:
            return
        self.selecting = True
        self._set_actions_disabled(True)
        if status_lbl is not None:
            status_lbl.value = t("dialogs.recovery.applying")
            status_lbl.color = TEXT_MUTED
            status_lbl.visible = True
        self.refresh()
        if inspect.iscoroutinefunction(self._on_select):
            self._page_ref.run_task(self._invoke_select_async, cand, status_lbl)
            return
        try:
            res = self._on_select(cand)
        except Exception as exc:  # pylint: disable=broad-exception-caught
            self._finish_select(status_lbl, failed=True, error=str(exc))
            return
        if inspect.isawaitable(res):
            async def _await_res() -> None:
                failed = False
                err = ""
                try:
                    out = await res
                    failed = out is False
                except Exception as exc:  # pylint: disable=broad-exception-caught
                    failed = True
                    err = str(exc)
                finally:
                    self._finish_select(status_lbl, failed=failed, error=err)
            self._page_ref.run_task(_await_res)
            return
        self._finish_select(status_lbl, failed=(res is False))

    async def _invoke_select_async(
        self, cand: RecoveryCandidate, status_lbl: ft.Text | None = None
    ) -> None:
        failed = False
        err = ""
        try:
            out = await self._on_select(cand)  # type: ignore[misc]
            failed = out is False
        except Exception as exc:  # pylint: disable=broad-exception-caught
            failed = True
            err = str(exc)
        finally:
            self._finish_select(status_lbl, failed=failed, error=err)

    def _finish_select(
        self, status_lbl: ft.Text | None, *, failed: bool = False, error: str = ""
    ) -> None:
        self.selecting = False
        if self.closed:
            return
        had_error = failed or (self.status_text.color == ERROR_COL and bool(self.status_text.value))
        if status_lbl is not None:
            if had_error:
                status_lbl.value = t("dialogs.recovery.apply_error")
                status_lbl.color = ERROR_COL
                status_lbl.visible = True
            else:
                status_lbl.value = ""
                status_lbl.visible = False
        if failed and error:
            self.status_text.value = t("dialogs.recovery.search_error", error=error)[:160]
            self.status_text.color = ERROR_COL
        self._set_actions_disabled(False)
        self.refresh()

    def refresh(self) -> None:
        if self.closed:
            return
        try:
            self.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass
        if self._on_refresh is not None:
            try:
                self._on_refresh()
            except Exception:  # pylint: disable=broad-exception-caught
                pass
        try:
            self._page_ref.update()
        except Exception:  # pylint: disable=broad-exception-caught
            pass


__all__ = [
    "AlternativeSearchPanel",
    "RecoveryCandidate",
    "build_original_track_card",
    "compute_match_score",
    "default_search_query",
    "track_from_entry",
]
