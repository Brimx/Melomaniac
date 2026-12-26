"""ui/player/bar_actions.py — Favoritos, metadatos, efectos y menús de la pista activa."""

from __future__ import annotations

import os

from core.i18n import t
from core.models import Track
from core.playback import PlayableTrack
from services import settings_store
from ui.components.widgets import notify, safe_update
from ui.theme.icons import PIcons, set_icon_button_state
from ui.theme.tokens import ACCENT, TEXT_MUTED


def _on_favorite_click(bar, _e=None) -> None:
    cur = bar.queue.current
    if cur is None:
        notify(bar._page_ref, t("player.bar.favorite_no_track"), kind="warn")
        return
    try:
        from services import favorites_store
        marked = favorites_store.toggle_favorite_track(
            cur,
            source_path="" if getattr(cur, "is_stream", False) else (cur.path or ""),
        )
    except Exception as exc:
        try:
            notify(bar._page_ref, t("player.bar.favorite_error", error=exc), kind="err")
        except Exception:
            pass
        bar._sync_ui()
        return
    bar._sync_ui()
    if hasattr(bar, "_notify_listeners"):
        bar._notify_listeners()
    title = (
        getattr(getattr(cur, "track", None), "name", "")
        or getattr(cur, "title", "")
        or ""
    )
    try:
        notify(
            bar._page_ref,
            t("player.bar.favorite_added", title=title)
            if marked
            else t("player.bar.favorite_removed", title=title),
        )
    except Exception:
        pass


def open_metadata_editor_for_item(bar, item: PlayableTrack | None) -> None:
    """Abre el editor de metadatos para una pista local arbitraria de la cola."""
    if item is None or item.is_stream or not item.path:
        return

    from ui.dialogs.metadata_editor import open_metadata_editor_dialog

    def refresh_metadata(_track: Track) -> None:
        if item is bar.queue.current:
            bar._sync_ui()
            bar._notify_mpris()
        bar._notify_listeners()

    open_metadata_editor_dialog(
        bar._page_ref, item.track, audio_path=item.path, on_saved=refresh_metadata
    )


def toggle_favorite_for_item(bar, item: PlayableTrack | None) -> None:
    if item is None:
        return
    from services import favorites_store

    try:
        favorites_store.toggle_favorite_track(
            item,
            source_path="" if getattr(item, "is_stream", False) else (item.path or ""),
        )
    except Exception:
        return
    if item is bar.queue.current:
        bar._sync_ui()
    bar._notify_listeners()


def download_active_track(bar) -> bool:
    """Encola la descarga de la pista activa si no existe ya en disco."""
    cur = bar.queue.current
    st = getattr(bar, "_app_state", None)
    if cur is None or st is None or not hasattr(st, "download_tracks"):
        return False
    src_path = getattr(cur, "path", "") or getattr(cur.track, "source_path", "") or ""
    if src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path):
        return False
    from services import settings_store
    from ui.components.widgets import notify

    try:
        st.download_tracks([cur.track], destination_dir=settings_store.get_download_dir())
        notify(bar._page_ref, t("playlist_detail.notify.queued_selected_one", n=1))
        return True
    except Exception as exc:  # noqa: BLE001
        notify(bar._page_ref, t("playlist_detail.notify.download_start_error", error=exc), kind="error")
        return False


def build_active_track_actions(bar) -> list:
    """Acciones unificadas de la pista activa para barra PC (E5) y Reproduciendo (E2)."""
    from ui.components.context_menu import ContextMenuAction
    from ui.components.widgets import open_external

    cur = bar.queue.current
    if cur is None:
        return []
    tr = cur.track
    src_path = getattr(cur, "path", "") or getattr(tr, "source_path", "") or ""
    is_local = bool(src_path and not getattr(cur, "is_stream", False) and os.path.isfile(src_path))
    plat = str(getattr(tr, "platform", "") or "")
    actions: list[ContextMenuAction] = [
        ContextMenuAction(
            t("player.radio.start"),
            icon=PIcons.BROADCAST,
            on_click=lambda track=tr: bar.start_radio(track),
        ),
    ]
    artist_name = str(getattr(tr, "artist", "") or "").strip()
    album_name = str(getattr(tr, "album", "") or "").strip()
    if artist_name and callable(getattr(bar, "_on_view_artist", None)):
        actions.append(
            ContextMenuAction(
                t("search.btn.view_artist"),
                icon=PIcons.MUSIC_NOTES,
                on_click=lambda a=artist_name, p=plat: bar._on_view_artist(a, p),
            )
        )
    if album_name and callable(getattr(bar, "_on_view_album", None)):
        actions.append(
            ContextMenuAction(
                t("search.btn.view_album"),
                icon=PIcons.DISC,
                on_click=lambda alb=album_name, a=artist_name, p=plat: bar._on_view_album(alb, a, p),
            )
        )
    if callable(getattr(bar, "_on_add_to_playlist", None)):
        actions.append(
            ContextMenuAction(
                t("search.detail.add_to_playlist"),
                icon=PIcons.PLAYLIST,
                on_click=lambda: bar._on_add_to_playlist(tr),
                divider_before=bool(actions),
            )
        )
    if not is_local and getattr(bar, "_app_state", None) is not None:
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.download_track"),
                icon=PIcons.DOWNLOAD_SIMPLE,
                on_click=bar.download_active_track,
            )
        )
    if getattr(tr, "source_url", ""):
        actions.append(
            ContextMenuAction(
                t("playlist_detail.menu.open_origin"),
                icon=PIcons.ARROW_SQUARE_OUT,
                on_click=lambda url=tr.source_url: open_external(bar._page_ref, url),
            )
        )
    idx = getattr(bar.queue, "pos", -1)
    if 0 <= idx < len(bar.queue.order):
        actions.append(
            ContextMenuAction(
                t("player.queue.remove"),
                icon=PIcons.TRASH,
                on_click=lambda i=idx: bar._remove_active_from_queue(i),
                danger=True,
                divider_before=True,
            )
        )
    return actions


def apply_audio_effects(bar, cfg, *, persist: bool = True) -> None:
    from core.audio_effects import coerce_audio_effects, serialize_audio_effects

    clean = coerce_audio_effects(cfg)
    if bar.listening:
        bar.listening.rate = clean.speed
    if persist and hasattr(settings_store, "set_audio_effects"):
        try:
            settings_store.set_audio_effects(serialize_audio_effects(clean))
        except Exception:
            pass
    for deck in (bar.audio, bar._xfade_audio):
        apply_fn = getattr(deck, "apply_effects", None)
        if callable(apply_fn):
            try:
                apply_fn(clean)
            except Exception:
                pass
    eq_btn = getattr(bar, "_eq_btn", None)
    if eq_btn is not None:
        set_icon_button_state(eq_btn, color=ACCENT if clean.is_active else TEXT_MUTED)
        safe_update(eq_btn)


def open_audio_effects_dialog(bar) -> None:
    from ui.dialogs.audio_effects_dialog import open_audio_effects_dialog

    open_audio_effects_dialog(bar._page_ref, bar)


def open_audio_output_menu(bar, event=None) -> None:
    from ui.dialogs.audio_effects_dialog import open_audio_output_menu

    open_audio_output_menu(bar._page_ref, bar, event=event)
