"""ui/player/player_media_session.py — Puente MediaSession compuesto por PlayerBar.

Publica metadatos y estado en los controles del sistema (notificación,
pantalla de bloqueo, auriculares) vía la extensión ``flet_media_session`` y
traduce las acciones del sistema a los mismos handlers que usan los botones
de la barra. Activo en Android y en Windows (SMTC); en Linux es no-op porque
MPRIS ya cubre los controles del sistema.
"""

from __future__ import annotations

import os
import sys
from typing import Any

import flet_audio as fta

from core.models import Track
from core.playback import PlayableTrack


class MediaSessionController:
    """Puente compuesto entre ``PlayerBar`` y la sesión multimedia del sistema."""

    def __init__(self, player) -> None:
        self._player = player
        self._control = None
        self._checked = False
        self._activated = False

    # ── ciclo de vida ─────────────────────────────────────────────────

    def attach(self) -> None:
        """Crea el control puente la primera vez en Android/Windows; no-op en Linux."""
        if self._checked:
            return
        self._checked = True
        p = self._player
        try:
            from ui.mobile import is_android

            if not is_android(p._page_ref) and sys.platform != "win32":
                return
        except Exception:  # noqa: BLE001
            return
        try:
            from flet_media_session import MediaSession
        except Exception as exc:  # noqa: BLE001
            p._log(f"[MediaSession] Extensión no disponible: {exc}")
            return
        ctrl = MediaSession(on_action=self._on_action)
        self._control = ctrl
        overlay = getattr(p._page_ref, "overlay", None)
        if isinstance(overlay, list):
            overlay.append(ctrl)
        try:
            p._page_ref.update()
        except Exception:  # noqa: BLE001
            pass

    async def _sync(self, metadata: dict[str, Any] | None) -> None:
        ctrl = self._control
        if ctrl is None:
            return
        p = self._player
        try:
            if not self._activated:
                await ctrl.activate()
                self._activated = True
            if metadata is not None:
                await ctrl.set_metadata(**metadata)
            await ctrl.set_playback_state(
                playing=p._audio_state is fta.AudioState.PLAYING,
                position_ms=int(p._position_ms or 0),
            )
        except Exception as exc:  # noqa: BLE001
            p._log(f"[MediaSession] No se pudo sincronizar: {exc}")
            self._control = None

    def _schedule(self, metadata: dict[str, Any] | None = None) -> None:
        if self._control is None:
            return
        try:
            self._player._page_ref.run_task(self._sync, metadata)
        except Exception:  # noqa: BLE001
            pass

    # ── notificaciones desde PlayerBar (mismo seam que MPRIS) ─────────

    def notify(self) -> None:
        """Sincroniza estado/posición con la sesión del sistema."""
        self.attach()
        self._schedule(None)

    def notify_playing(self, playable_or_track: PlayableTrack | Track) -> None:
        """Publica los metadatos de la pista entrante y luego el estado."""
        self.attach()
        if self._control is None:
            return
        p = self._player
        if isinstance(playable_or_track, PlayableTrack):
            track = playable_or_track.track
            duration_ms = p._duration_ms or playable_or_track.duration_ms or track.duration_ms
            source_url = playable_or_track.path
        else:
            track = playable_or_track
            duration_ms = p._duration_ms or track.duration_ms
            source_url = getattr(track, "source_path", "") or getattr(track, "source_url", "")
        img_url = track.img_url or ""
        if not img_url and source_url and os.path.isfile(source_url):
            try:
                from engine.parsers import _extract_embedded_cover, _folder_cover

                folder = os.path.dirname(os.path.abspath(source_url))
                img_url = _folder_cover(folder) or _extract_embedded_cover(source_url)
            except Exception:  # noqa: BLE001
                pass
        # El plugin acepta URL http(s) o ruta absoluta local; el resto (p. ej.
        # data URIs de portadas embebidas) se omite para no publicar basura.
        artwork = img_url if img_url.startswith(("http://", "https://", "file://")) or os.path.isabs(img_url) else ""
        self._schedule(
            {
                "title": track.name or "",
                "artist": track.artist or "",
                "album": track.album or "",
                "artwork_url": artwork,
                "duration_ms": int(duration_ms or 0),
            }
        )

    # ── acciones desde el sistema ─────────────────────────────────────

    def _on_action(self, e) -> None:
        data = getattr(e, "data", None)
        if not isinstance(data, dict):
            return
        p = self._player
        action = str(data.get("action") or "")
        if action == "play":
            if p._audio_state is not fta.AudioState.PLAYING:
                p._on_play_pause_click()
        elif action in ("pause", "stop"):
            if p._audio_state is fta.AudioState.PLAYING:
                p._on_play_pause_click()
            if action == "stop":
                p.seek_to(0)
        elif action == "seek_to":
            try:
                pos = int(data.get("position_ms") or 0)
            except (TypeError, ValueError):
                return
            p.seek_to(pos)
        elif action == "skip_to_next":
            p._on_next_click()
        elif action == "skip_to_previous":
            p._on_prev_click()
