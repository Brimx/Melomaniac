"""
services/media3_audio_backend.py — Adaptador AndroidX Media3 / ExoPlayer
════════════════════════════════════════════════════════════════════════
Envuelve el control Flet ``Media3Audio`` (``extensions/flet_media3_audio``)
bajo el mismo contrato ``AudioBackend`` que ``MpvAudioBackend``:
- Reproducción local y streaming HTTP con ``ExoPlayer`` + ``MediaSessionService``.
- Ecualizador nativo, velocidad/pitch y selector de dispositivo de salida.
- Bandas PCM en tiempo real vía ``TeeAudioProcessor`` (``supports_live_pcm = True``)
  entregadas a ``LiveSpectrumAnalyzer`` sin depender de FFmpeg ni ``flet-audio``.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import os
import time
from types import SimpleNamespace
from typing import Any, Callable

from core.audio_effects import AudioEffectsConfig
from core.platform import is_android
from core.playback import PlaybackState, normalize_playback_state


def media3_available() -> bool:
    """Devuelve ``True`` si la extensión Python ``flet_media3_audio`` está instalada."""
    try:
        importlib.import_module("flet_media3_audio")
        return True
    except Exception:
        return False


def media3_backend_requested(page: Any = None) -> bool:
    """Activo por defecto en Android si ``flet_media3_audio`` está disponible."""
    if not is_android(page):
        return False
    env = (os.environ.get("MELOMANIAC_AUDIO_BACKEND") or "").strip().lower()
    if env in ("flet", "flet-audio", "off", "0", "false"):
        return False
    return media3_available()


class Media3AudioBackend:
    """Adaptador Python de ``flet_media3_audio.Media3Audio`` para ``PlayerBar``."""

    supports_live_pcm: bool = True
    # Los controles Android comparten un único ExoPlayer y un solo canal de eventos.
    supports_crossfade: bool = False
    manages_own_startup: bool = True
    uses_system_volume: bool = True

    def __init__(
        self,
        page: Any,
        *,
        volume: float = 1.0,
        release_mode: Any = None,
        on_loaded: Callable[[Any], None] | None = None,
        on_duration_change: Callable[[Any], None] | None = None,
        on_state_change: Callable[[Any], None] | None = None,
        on_position_change: Callable[[Any], None] | None = None,
        on_seek_complete: Callable[[Any], None] | None = None,
        on_pcm_bands: Callable[[list[float]], None] | None = None,
        on_media_action: Callable[[dict[str, Any]], None] | None = None,
        on_player_error: Callable[[dict[str, Any]], None] | None = None,
        on_volume_change: Callable[[float], None] | None = None,
        control: Any = None,
    ) -> None:
        self._page = page
        self.src: str | None = None
        self._volume: float = max(0.0, min(1.0, float(volume)))
        self.release_mode = release_mode
        self._on_loaded = on_loaded
        self._on_duration_change = on_duration_change
        self._on_state_change = on_state_change
        self._on_position_change = on_position_change
        self._on_seek_complete = on_seek_complete
        self._on_pcm_bands = on_pcm_bands
        self._on_media_action = on_media_action
        self._on_player_error = on_player_error
        self._on_volume_change = on_volume_change
        self._disposed = False
        self._state = PlaybackState.STOPPED
        self._last_pos_ms: int = 0
        self._last_pos_at: float = 0.0
        self._last_dur_ms: int = 0
        self._cached_devices: list[tuple[str, str]] = [("auto", "Automático (sistema)")]
        self._meta: dict[str, str] = {"title": "", "artist": "", "album": "", "artwork_url": ""}
        self._last_effects: AudioEffectsConfig | None = None
        self._effects_synced: bool = False

        if control is not None:
            self._ctrl = control
        else:
            from flet_media3_audio import Media3Audio

            self._ctrl = Media3Audio(
                on_state_change=self._handle_state_event,
                on_duration_change=self._handle_duration_event,
                on_position_change=self._handle_position_event,
                on_volume_change=self._handle_volume_event,
                on_network_change=self._handle_network_event,
                on_brightness_change=self._handle_brightness_event,
                on_seek_complete=self._handle_seek_event,
                on_pcm_bands=self._handle_pcm_event,
                on_media_action=self._handle_media_action_event,
                on_player_error=self._handle_player_error_event,
            )
            overlay = getattr(page, "overlay", None)
            if isinstance(overlay, list) and self._ctrl not in overlay:
                overlay.append(self._ctrl)
                try:
                    page.update()
                except Exception:
                    pass

    def _spawn(self, coro, *, allow_disposed: bool = False) -> None:
        if self._disposed and not allow_disposed:
            coro.close()
            return
        run_task = getattr(self._page, "run_task", None)
        if callable(run_task):
            try:
                async def _runner():
                    await coro
                run_task(_runner)
                return
            except Exception:
                pass
        try:
            asyncio.get_running_loop().create_task(coro)
        except RuntimeError:
            coro.close()

    @staticmethod
    def _parse_event_data(e: Any) -> Any:
        data = getattr(e, "data", None)
        if isinstance(data, str):
            txt = data.strip()
            if txt.startswith("{") or txt.startswith("["):
                try:
                    return json.loads(txt)
                except Exception:
                    return data
        return data

    def _handle_state_event(self, e: Any) -> None:
        if self._disposed:
            return
        raw = getattr(e, "state", None)
        if raw is None:
            data = self._parse_event_data(e)
            raw = data.get("state") if isinstance(data, dict) else data
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            return
        st = normalize_playback_state(raw)
        self._state = st
        if callable(self._on_state_change):
            self._on_state_change(SimpleNamespace(control=self, state=st.value))

    def _handle_duration_event(self, e: Any) -> None:
        if self._disposed:
            return
        dur = getattr(e, "duration_ms", None)
        if dur is None:
            data = self._parse_event_data(e)
            dur = data.get("duration_ms", 0) if isinstance(data, dict) else 0
        dur_int = max(0, int(dur or 0))
        if dur_int > 0:
            self._last_dur_ms = dur_int
        if callable(self._on_duration_change):
            self._on_duration_change(SimpleNamespace(control=self, duration=dur_int))

    def _handle_position_event(self, e: Any) -> None:
        if self._disposed:
            return
        pos = getattr(e, "position_ms", None)
        dur = getattr(e, "duration_ms", None)
        if pos is None:
            data = self._parse_event_data(e)
            if isinstance(data, dict):
                pos = data.get("position_ms", 0)
                if dur is None:
                    dur = data.get("duration_ms", 0)
            else:
                pos = 0
        pos_int = max(0, int(pos or 0))
        self._last_pos_ms = pos_int
        self._last_pos_at = time.monotonic()
        dur_int = max(0, int(dur or 0))
        if dur_int > 0 and dur_int != self._last_dur_ms:
            self._last_dur_ms = dur_int
            if callable(self._on_duration_change):
                self._on_duration_change(SimpleNamespace(control=self, duration=dur_int))
        if callable(self._on_position_change):
            self._on_position_change(SimpleNamespace(control=self, position=pos_int))

    def _handle_volume_event(self, e: Any) -> None:
        if self._disposed:
            return
        vol = getattr(e, "volume", None)
        if vol is None:
            data = self._parse_event_data(e)
            vol = data.get("volume") if isinstance(data, dict) else None
        if vol is None:
            return
        try:
            clamped = max(0.0, min(1.0, float(vol)))
        except (TypeError, ValueError):
            return
        self._volume = clamped
        if callable(self._on_volume_change):
            self._on_volume_change(clamped)

    def _handle_network_event(self, e: Any) -> None:
        if self._disposed:
            return
        transport = getattr(e, "transport", None)
        if transport is not None:
            payload = {
                "transport": transport,
                "metered": bool(getattr(e, "metered", False)),
                "connected": bool(getattr(e, "connected", True)),
            }
        else:
            data = self._parse_event_data(e)
            payload = data if isinstance(data, dict) else {}
        if payload:
            try:
                from services.network_state import get_network_monitor

                get_network_monitor().update_from_android(payload)
            except Exception:
                pass

    def _handle_brightness_event(self, e: Any) -> None:
        if self._disposed:
            return
        brightness = getattr(e, "brightness", None)
        if brightness is None:
            data = self._parse_event_data(e)
            brightness = data.get("brightness") if isinstance(data, dict) else data
        b_str = str(brightness or "").strip().lower()
        if b_str not in ("light", "dark"):
            return
        try:
            from services import settings_store
            from ui.theme.tokens import reload_theme_live, set_platform_brightness_override

            set_platform_brightness_override(b_str)
            if settings_store.get_theme() == "system":
                reload_theme_live(self._page, "system", brightness=b_str)
        except Exception:
            pass

    def _handle_seek_event(self, _e: Any) -> None:
        if not self._disposed and callable(self._on_seek_complete):
            self._on_seek_complete(SimpleNamespace(control=self))

    def _handle_pcm_event(self, e: Any) -> None:
        if self._disposed or not callable(self._on_pcm_bands):
            return
        bands = getattr(e, "bands", None)
        if bands is None:
            data = self._parse_event_data(e)
            bands = data.get("bands") if isinstance(data, dict) else None
        if isinstance(bands, (list, tuple)) and bands:
            self._on_pcm_bands([float(v) for v in bands])

    def _handle_media_action_event(self, e: Any) -> None:
        if self._disposed or not callable(self._on_media_action):
            return
        action = getattr(e, "action", None)
        if action is not None:
            self._on_media_action(
                {"action": action, "position_ms": getattr(e, "position_ms", None)}
            )
            return
        data = self._parse_event_data(e)
        if isinstance(data, dict):
            self._on_media_action(data)

    def _handle_player_error_event(self, e: Any) -> None:
        if self._disposed or not callable(self._on_player_error):
            return
        code = getattr(e, "code", None)
        message = getattr(e, "message", None)
        if code is not None or message is not None:
            self._on_player_error({"code": str(code or ""), "message": str(message or "")})
            return
        data = self._parse_event_data(e)
        if isinstance(data, dict):
            self._on_player_error(
                {"code": str(data.get("code") or ""), "message": str(data.get("message") or "")}
            )

    @property
    def volume(self) -> float:
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = max(0.0, min(1.0, float(value)))

    def set_user_volume(self, value: float) -> None:
        """Ajusta el volumen multimedia del sistema Android solo tras acción del usuario."""
        self._volume = max(0.0, min(1.0, float(value)))
        if not self._disposed:
            self._spawn(self._ctrl.set_volume(self._volume))

    def set_metadata(self, *, title: str = "", artist: str = "", album: str = "", artwork_url: str = "") -> None:
        self._meta = {
            "title": str(title or ""),
            "artist": str(artist or ""),
            "album": str(album or ""),
            "artwork_url": str(artwork_url or ""),
        }

    def update(self) -> None:
        # Media3 controla el volumen vía STREAM_MUSIC y no necesita RPC duplicado en update().
        return

    async def play(self, position_ms: int = 0) -> None:
        if self._disposed or not self.src:
            return
        pos = max(0, int(position_ms or 0))
        self._last_pos_ms = pos
        self._last_pos_at = 0.0
        self._last_dur_ms = 0
        await self._ctrl.play(
            self.src,
            position_ms=pos,
            title=self._meta["title"],
            artist=self._meta["artist"],
            album=self._meta["album"],
            artwork_url=self._meta["artwork_url"],
        )
        if not self._effects_synced and self._last_effects is not None:
            self.apply_effects(self._last_effects)

    async def pause(self) -> None:
        if not self._disposed:
            await self._ctrl.pause()

    async def stop(self) -> None:
        if not self._disposed:
            self._last_pos_ms = 0
            self._last_pos_at = 0.0
            self._last_dur_ms = 0
            self._state = PlaybackState.STOPPED
            fn = getattr(self._ctrl, "stop", None)
            if callable(fn):
                await fn()
            else:
                await self._ctrl.pause()

    async def resume(self) -> None:
        if not self._disposed:
            await self._ctrl.resume()

    async def seek(self, position_ms: int) -> None:
        if not self._disposed:
            pos = max(0, int(position_ms or 0))
            self._last_pos_ms = pos
            self._last_pos_at = time.monotonic()
            await self._ctrl.seek(pos)

    async def get_current_position(self) -> int:
        if self._disposed:
            return 0
        # Si ExoPlayer está empujando posición por EventChannel, evita RPC bloqueante.
        if self._last_pos_at > 0.0 and (time.monotonic() - self._last_pos_at) < 2.5:
            return self._last_pos_ms
        try:
            pos = int(await asyncio.wait_for(self._ctrl.get_position(), timeout=1.0))
            self._last_pos_ms = max(0, pos)
            return self._last_pos_ms
        except Exception:
            return self._last_pos_ms

    async def get_duration(self) -> int:
        if self._disposed:
            return 0
        if self._last_dur_ms > 0:
            return self._last_dur_ms
        try:
            dur = int(await asyncio.wait_for(self._ctrl.get_duration(), timeout=1.0))
            if dur > 0:
                self._last_dur_ms = dur
            return self._last_dur_ms
        except Exception:
            return self._last_dur_ms

    def apply_effects(self, cfg: AudioEffectsConfig) -> None:
        if self._disposed:
            return
        self._last_effects = cfg

        async def _apply() -> None:
            try:
                await self._ctrl.set_eq(enabled=cfg.eq_enabled, bands_db=list(cfg.eq_bands))
                await self._ctrl.set_speed(cfg.speed, pitch_correction=cfg.pitch_correction)
                await self._ctrl.set_audio_device(cfg.audio_device or "auto")
                self._effects_synced = True
            except Exception:
                self._effects_synced = False

        self._spawn(_apply())

    def set_pcm_enabled(self, enabled: bool) -> None:
        if not self._disposed:
            self._spawn(self._ctrl.set_pcm_enabled(bool(enabled)))

    async def get_diagnostics(self) -> dict[str, Any]:
        if self._disposed:
            return {}
        fn = getattr(self._ctrl, "get_diagnostics", None)
        if not callable(fn):
            return {}
        try:
            res = await fn()
            return dict(res) if isinstance(res, dict) else {}
        except Exception:
            return {}

    async def refresh_audio_devices(self) -> list[tuple[str, str]]:
        if self._disposed:
            return list(self._cached_devices)
        try:
            raw = await self._ctrl.list_audio_devices()
            out: list[tuple[str, str]] = []
            seen: set[str] = set()
            for item in raw:
                if isinstance(item, dict):
                    did = str(item.get("id") or "").strip()
                    label = str(item.get("label") or did).strip()
                    if did and did not in seen:
                        seen.add(did)
                        out.append((did, label))
            if out:
                self._cached_devices = out
        except Exception:
            pass
        return list(self._cached_devices)

    def list_audio_devices(self) -> list[tuple[str, str]]:
        self._spawn(self.refresh_audio_devices())
        return list(self._cached_devices)

    def release(self) -> None:
        if self._disposed:
            return
        self._disposed = True
        self._state = PlaybackState.DISPOSED
        try:
            self._spawn(self._ctrl.release(), allow_disposed=True)
        except Exception:
            pass
        overlay = getattr(self._page, "overlay", None)
        if isinstance(overlay, list) and self._ctrl in overlay:
            try:
                overlay.remove(self._ctrl)
            except ValueError:
                pass
