"""
services/mpv_audio_backend.py — Backend de audio de escritorio sobre libmpv
═══════════════════════════════════════════════════════════════════════════
Implementa el contrato ``AudioBackend`` (``core/playback.py``) compatible con
``PlayerBar`` sin depender de ``flet-audio`` ni de Media Foundation/GStreamer.

Activación opt-in mediante ``MELOMANIAC_AUDIO_BACKEND=mpv``.
"""

from __future__ import annotations

import asyncio
import ctypes.util
import importlib
import locale
import logging
import os
import sys
import tempfile
import threading
import time
import wave
import weakref
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

from core.audio_effects import AudioEffectsConfig, build_mpv_af_chain
from core.playback import PlaybackState
from services.authentication import CONFIG_DIR

_LOG = logging.getLogger(__name__)
_MPV_LOG = logging.getLogger("melomaniac.audio.mpv")
_DLL_DIR_REGISTERED = False
_DLL_LOCK = threading.Lock()
_ACTIVE_BACKEND_REF: weakref.ref["MpvAudioBackend"] | None = None

_MPV_AUDIO_BUFFER_SECS = 0.6
_MPV_ERROR_AO_INIT_FAILED = -14
_MPV_DEMUXER_MAX_BYTES = "64MiB"
_MPV_DEMUXER_READAHEAD_SECS = 20


def _mpv_log_handler(loglevel: str, component: str, message: str) -> None:
    """Reenvía avisos y errores de libmpv al logger sin bloquear ni exponer secretos."""
    lvl = str(loglevel or "").strip().lower()
    if lvl not in ("warn", "error", "fatal"):
        return
    try:
        text = str(message or "").strip()
        if not text:
            return
        try:
            from services.crash_report import _safe_redact

            text = _safe_redact(text)
        except Exception:
            text = text.replace("\x00", "")
        comp = str(component or "mpv").strip()
        if lvl == "warn":
            _MPV_LOG.warning("[%s] %s", comp, text)
        elif lvl == "fatal":
            _MPV_LOG.critical("[%s] %s", comp, text)
        else:
            _MPV_LOG.error("[%s] %s", comp, text)
    except Exception:
        pass


def get_active_audio_diagnostics() -> dict[str, Any] | None:
    """Devuelve el diagnóstico de la instancia activa de ``MpvAudioBackend``, si existe."""
    ref = _ACTIVE_BACKEND_REF
    backend = ref() if ref is not None else None
    if backend is None or backend._disposed:
        return None
    return backend.get_diagnostics()


def _register_mpv_dll_dirs() -> None:
    """Registra ``CONFIG_DIR/bin`` en Windows para encontrar ``libmpv-2.dll``."""
    global _DLL_DIR_REGISTERED
    if _DLL_DIR_REGISTERED or sys.platform != "win32":
        return
    with _DLL_LOCK:
        if _DLL_DIR_REGISTERED:
            return
        candidates = [
            CONFIG_DIR / "bin",
            Path(sys.executable).resolve().parent,
        ]
        if getattr(sys, "frozen", False):
            meipass = getattr(sys, "_MEIPASS", None)
            if meipass:
                candidates.insert(0, Path(meipass))
        for directory in candidates:
            if directory.is_dir():
                dir_str = str(directory)
                cur_path = os.environ.get("PATH", "")
                if dir_str not in cur_path.split(os.pathsep):
                    os.environ["PATH"] = dir_str + os.pathsep + cur_path
                if hasattr(os, "add_dll_directory"):
                    try:
                        os.add_dll_directory(dir_str)
                    except OSError:
                        pass
        _DLL_DIR_REGISTERED = True


def _packaged_libmpv() -> str | None:
    """Ruta absoluta de la ``libmpv`` que debe usarse, o ``None`` para buscar en el sistema.

    La incluida en el paquete va primero. En Linux ``find_library`` elige la del
    sistema, que no carga junto a las bibliotecas del paquete (``GLIBCXX_… not
    found``), o ninguna si no hay ``mpv`` instalado: la app se quedaba muda. En
    macOS tampoco mira dentro del .app ni en Homebrew.
    """
    directories = []
    bundled = getattr(sys, "_MEIPASS", None)
    if bundled:
        directories.append(Path(bundled))
    if sys.platform == "darwin":
        directories += [Path("/opt/homebrew/lib"), Path("/usr/local/lib")]
        names = ("libmpv.2.dylib", "libmpv.dylib")
    else:
        names = ("libmpv.so.2", "libmpv.so.1")
    for directory in directories:
        for name in names:
            if (directory / name).is_file():
                return str(directory / name)
    return None


def _import_mpv() -> Any:
    """Importa ``python-mpv`` resolviendo antes dónde está ``libmpv``."""
    _register_mpv_dll_dirs()
    if sys.platform == "win32" or "mpv" in sys.modules:
        return importlib.import_module("mpv")
    library = _packaged_libmpv()
    if library is None:
        return importlib.import_module("mpv")
    with _DLL_LOCK:
        original = ctypes.util.find_library
        ctypes.util.find_library = lambda name: library if name == "mpv" else original(name)
        try:
            return importlib.import_module("mpv")
        finally:
            ctypes.util.find_library = original


_OUTPUT_DRIVERS = ("pipewire", "pulse", "wasapi", "coreaudio")


def _native_outputs(devices: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Deja las salidas del servidor de audio del sistema.

    ``libmpv`` enumera cada salida una vez por controlador (PipeWire, Pulse, ALSA…) y
    añade conversores y complementos de ALSA que no son dispositivos.
    """
    for driver in _OUTPUT_DRIVERS:
        native = [device for device in devices if device[0].startswith(f"{driver}/")]
        if native:
            return _short_output_names(native)
    return devices


def _short_output_names(devices: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Quita el nombre de tarjeta repetido, que al cortarse hacía iguales las salidas."""
    result = []
    for name, desc in devices:
        words = desc.split()
        group = [d.split() for _n, d in devices if d.split()[:3] == words[:3]]
        shared = len(os.path.commonprefix(group)) if len(group) > 1 else 0
        short = words[shared:] if 3 <= shared < min(map(len, group)) else words
        result.append((name, " ".join(short)))
    return result


def audio_selftest(timeout: float = 15.0) -> int:
    """Reproduce un tono sin dispositivo de audio; 0 si ``libmpv`` avanza.

    Lo usa el CI sobre el paquete final: que la app siga viva no prueba que
    ``libmpv`` cargue, porque en ese caso cae en silencio a ``flet-audio``.
    """
    try:
        mpv = _import_mpv()
        with tempfile.TemporaryDirectory(prefix="melomaniac-audio-") as folder:
            tone = Path(folder) / "tone.wav"
            with wave.open(str(tone), "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(8000)
                out.writeframes(b"\x00\x10" * 8000 * 3)
            player = mpv.MPV(video=False, ytdl=False, ao="null")
            try:
                player.play(str(tone))
                deadline = time.monotonic() + timeout
                while (player.time_pos or 0) < 0.5:
                    if time.monotonic() > deadline:
                        raise TimeoutError("la reproducción no avanza")
                    time.sleep(0.05)
                print(f"audio-selftest OK: {player.mpv_version} ({mpv.backend._name})", flush=True)
            finally:
                player.terminate()
        return 0
    except Exception as exc:
        print(f"audio-selftest ERROR: {type(exc).__name__}: {exc}", flush=True)
        return 1


def mpv_available() -> bool:
    """Devuelve ``True`` si ``python-mpv`` y ``libmpv`` se pueden cargar."""
    try:
        _import_mpv()
        return True
    except Exception as exc:
        _LOG.warning("libmpv no disponible: %s", exc)
        return False


def mpv_backend_requested() -> bool:
    """``True`` por defecto en escritorio; solo se desactiva con ``MELOMANIAC_AUDIO_BACKEND=flet``."""
    raw = (os.environ.get("MELOMANIAC_AUDIO_BACKEND") or "").strip().lower()
    if raw in ("flet", "flet-audio", "flet_audio", "off", "0", "false"):
        return False
    return True


class MpvAudioBackend:
    """Motor de audio sobre ``libmpv`` con API compatible con ``flet_audio.Audio``.

    Los eventos de ``libmpv`` llegan desde su hilo nativo; este adaptador los
    despacha de forma segura al loop asyncio de UI mediante
    ``call_soon_threadsafe``.
    """

    supports_http_headers: bool = True

    def __init__(
        self,
        *,
        volume: float = 1.0,
        release_mode: Any = None,
        on_loaded: Callable[[Any], None] | None = None,
        on_duration_change: Callable[[Any], None] | None = None,
        on_state_change: Callable[[Any], None] | None = None,
        on_position_change: Callable[[Any], None] | None = None,
        on_seek_complete: Callable[[Any], None] | None = None,
        loop: asyncio.AbstractEventLoop | None = None,
        lazy_init: bool = False,
    ) -> None:
        self.src = None
        self._volume: float = max(0.0, min(1.0, float(volume)))
        self.release_mode = release_mode
        self._on_loaded = on_loaded
        self._on_duration_change = on_duration_change
        self._on_state_change = on_state_change
        self._on_position_change = on_position_change
        self._on_seek_complete = on_seek_complete
        self._loop = loop
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                self._loop = None

        self._lock = threading.RLock()
        self._disposed = False
        self._state: PlaybackState = PlaybackState.STOPPED
        self._paused: bool = False
        self._last_duration_ms: int = 0
        self._pending_start_ms: int = 0
        self._resume_ms: int = 0
        self._wanted_device = "auto"
        self._pending_effects: AudioEffectsConfig | None = None
        self._applied_af: str | None = None
        self._applied_rg: str | None = None
        self._applied_speed: float | None = None
        self._applied_pitch: bool | None = None
        self._applied_channels: str | None = None
        self._applied_device: str | None = None
        self._mpv: Any = None
        global _ACTIVE_BACKEND_REF
        _ACTIVE_BACKEND_REF = weakref.ref(self)
        if not lazy_init:
            self.ensure_initialized()

    def ensure_initialized(self) -> bool:
        """Crea la instancia ``mpv.MPV`` bajo demanda (thread-safe) para no bloquear el arranque."""
        with self._lock:
            if self._disposed:
                return False
            if self._mpv is not None:
                return True
            mpv = _import_mpv()
            try:
                if locale.setlocale(locale.LC_NUMERIC, None) != "C":
                    locale.setlocale(locale.LC_NUMERIC, "C")
            except locale.Error:
                pass
            base_kwargs: dict[str, Any] = {
                "video": False,
                "ytdl": False,
                "terminal": False,
                "input_default_bindings": False,
                "input_vo_keyboard": False,
                "audio_client_name": "Melomaniac",
                "keep_open": "no",
                "idle": "yes",
            }
            tuning_kwargs: dict[str, Any] = {
                "audio_buffer": _MPV_AUDIO_BUFFER_SECS,
                "cache": "yes",
                "demuxer_max_bytes": _MPV_DEMUXER_MAX_BYTES,
                "demuxer_readahead_secs": _MPV_DEMUXER_READAHEAD_SECS,
                "audio_stream_silence": "yes",
                "log_handler": _mpv_log_handler,
            }
            try:
                self._mpv = mpv.MPV(**base_kwargs, **tuning_kwargs)
            except Exception as exc:
                _LOG.warning(
                    "libmpv rechazó opciones extendidas (%s); reintentando con fallback seguro",
                    type(exc).__name__,
                )
                try:
                    self._mpv = mpv.MPV(**base_kwargs, log_handler=_mpv_log_handler)
                except Exception:
                    self._mpv = mpv.MPV(**base_kwargs)
                for opt_name, opt_val in tuning_kwargs.items():
                    if opt_name == "log_handler":
                        continue
                    try:
                        setattr(self._mpv, opt_name, opt_val)
                    except Exception:
                        pass
            self._mpv.volume = round(self._volume * 100.0, 2)
            self._bind_events()
            global _ACTIVE_BACKEND_REF
            _ACTIVE_BACKEND_REF = weakref.ref(self)
            pending = self._pending_effects
            self._pending_effects = None
        if pending is not None:
            self.apply_effects(pending)
        return True

    def get_diagnostics(self) -> dict[str, Any]:
        """Devuelve métricas seguras de estado/buffer de ``libmpv`` sin lanzar excepciones."""
        def _read_prop(player: Any, *names: str) -> Any:
            for prop in names:
                try:
                    val = getattr(player, prop)
                except Exception:
                    continue
                if val is not None and val != "":
                    return val
            return None

        with self._lock:
            player = None if self._disposed else self._mpv
            if player is None:
                return {
                    "backend": "libmpv",
                    "ao": None,
                    "audio_buffer": None,
                    "cache": None,
                    "demuxer_cache_duration": None,
                    "paused_for_cache": None,
                }
            return {
                "backend": "libmpv",
                "ao": _read_prop(player, "current_ao", "ao"),
                "audio_buffer": _read_prop(player, "audio_buffer"),
                "cache": _read_prop(player, "cache"),
                "demuxer_cache_duration": _read_prop(player, "demuxer_cache_duration"),
                "paused_for_cache": _read_prop(player, "paused_for_cache"),
            }

    @property
    def src(self) -> str | None:
        return self._src

    @src.setter
    def src(self, value: str | None) -> None:
        # Las cabeceras pertenecen a una URL: cambiar de fuente las descarta.
        self._src = value
        self.http_headers: dict[str, str] = {}

    @property
    def volume(self) -> float:
        return self._volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._volume = max(0.0, min(1.0, float(value)))
        with self._lock:
            if not self._disposed and self._mpv is not None:
                try:
                    self._mpv.volume = round(self._volume * 100.0, 2)
                except Exception:
                    pass

    def _dispatch(self, cb: Callable[[Any], None] | None, event: Any) -> None:
        if cb is None or self._disposed:
            return
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(cb, event)
                return
            except RuntimeError:
                pass
        try:
            cb(event)
        except Exception:
            pass

    def _emit_state(self, state: PlaybackState, *, force: bool = False) -> None:
        if not force and state == self._state:
            return
        self._state = state
        self._dispatch(self._on_state_change, SimpleNamespace(control=self, state=state.value))

    def _bind_events(self) -> None:
        @self._mpv.property_observer("duration")
        def _on_dur(_name: str, value: float | None) -> None:
            if self._disposed or value is None or value <= 0:
                return
            ms = int(value * 1000)
            if ms != self._last_duration_ms:
                self._last_duration_ms = ms
                self._dispatch(self._on_duration_change, SimpleNamespace(control=self, duration=ms))

        @self._mpv.property_observer("pause")
        def _on_pause(_name: str, paused: bool | None) -> None:
            if self._disposed or paused is None:
                return
            self._paused = bool(paused)
            if self._state in (PlaybackState.PLAYING, PlaybackState.PAUSED):
                self._emit_state(PlaybackState.PAUSED if self._paused else PlaybackState.PLAYING)

        @self._mpv.event_callback("file-loaded")
        def _on_file_loaded(_event: Any) -> None:
            if self._disposed:
                return
            start_ms = self._pending_start_ms
            self._pending_start_ms = 0
            if start_ms > 0:
                try:
                    self._mpv.seek(start_ms / 1000.0, reference="absolute", precision="exact")
                except Exception:
                    pass
            self._dispatch(self._on_loaded, SimpleNamespace(control=self))
            self._emit_state(PlaybackState.PAUSED if self._paused else PlaybackState.PLAYING)

        @self._mpv.event_callback("playback-restart")
        def _on_seek_done(_event: Any) -> None:
            if self._disposed:
                return
            self._dispatch(self._on_seek_complete, SimpleNamespace(control=self))

        @self._mpv.event_callback("end-file")
        def _on_end_file(event: Any) -> None:
            if self._disposed:
                return
            data = getattr(event, "data", None)
            reason = getattr(data, "reason", None)
            if reason == 0:
                self._emit_state(PlaybackState.COMPLETED)
            elif reason == 4:
                # El fallo puede preceder a file-loaded. No exponer la URL en logs.
                error = getattr(data, "error", None)
                _LOG.warning("libmpv end-file error=%s", error)
                if error == _MPV_ERROR_AO_INIT_FAILED and self._retry_on_default_output():
                    return
                self._emit_state(PlaybackState.STOPPED, force=True)
            elif reason == 3:
                self._emit_state(PlaybackState.STOPPED)
            # ABORTED (2) se recibe al reemplazar la pista y no debe detener
            # la nueva ni disparar su reintento. REDIRECT (5) sigue cargando.

    def update(self) -> None:
        """Sincroniza volumen con ``libmpv`` sin generar tráfico hacia Flutter."""
        with self._lock:
            if not self._disposed and self._mpv is not None:
                try:
                    self._mpv.volume = round(self._volume * 100.0, 2)
                except Exception:
                    pass

    def play(self, position_ms: int = 0) -> None:
        with self._lock:
            if self._disposed or not self.src:
                return
            if self._mpv is None and not self.ensure_initialized():
                return
            self._last_duration_ms = 0
            self._pending_start_ms = max(0, int(position_ms or 0))
            self._resume_ms = self._pending_start_ms
            self._paused = False
            self._mpv.pause = False
            self._mpv.volume = round(self._volume * 100.0, 2)
            # Se fija (o vacía) en cada carga para no mandar un token a otro host.
            # Como lista, mpv no parte los valores que llevan comas.
            # La salida elegida puede haberse ido o vuelto desde la pista anterior.
            self._sync_output_device()
            self._mpv.http_header_fields = [f"{k}: {v}" for k, v in self.http_headers.items()]
            self._mpv.play(self.src)

    def pause(self) -> None:
        with self._lock:
            if self._disposed or self._mpv is None:
                return
            self._paused = True
            self._mpv.pause = True
            self._emit_state(PlaybackState.PAUSED)

    def stop(self) -> None:
        with self._lock:
            if self._disposed or self._mpv is None:
                return
            self._paused = False
            try:
                self._mpv.command("stop")
            except Exception:
                self._mpv.pause = True
            self._emit_state(PlaybackState.STOPPED)

    def resume(self) -> None:
        with self._lock:
            if self._disposed or self._mpv is None:
                return
            self._paused = False
            self._mpv.pause = False
            self._emit_state(PlaybackState.PLAYING)

    def seek(self, position_ms: int) -> None:
        with self._lock:
            if self._disposed or self._mpv is None:
                return
            sec = max(0.0, int(position_ms or 0) / 1000.0)
            try:
                self._mpv.seek(sec, reference="absolute", precision="exact")
            except Exception:
                pass

    async def get_current_position(self) -> int:
        with self._lock:
            if self._disposed or self._mpv is None:
                return 0
            try:
                pos = self._mpv.time_pos
                if pos is None:
                    return 0
                self._resume_ms = max(0, int(float(pos) * 1000))
                return self._resume_ms
            except Exception:
                return 0

    async def get_duration(self) -> int:
        with self._lock:
            if self._disposed or self._mpv is None:
                return 0
            try:
                dur = self._mpv.duration
                if dur is not None and dur > 0:
                    return int(float(dur) * 1000)
                return self._last_duration_ms
            except Exception:
                return self._last_duration_ms

    def set_equalizer(self, af_spec: str) -> None:
        """Aplica filtro de ecualización nativo (p. ej. ``equalizer=...`` o vacío para apagar)."""
        with self._lock:
            if not self._disposed and self._mpv is not None:
                try:
                    self._mpv.af = af_spec or ""
                except Exception:
                    pass

    def _usable_device(self, device: str) -> str:
        """``device`` si libmpv lo sigue viendo; si no, ``auto``.

        La preferencia guardada no se toca: al reconectar el aparato vuelve a usarse.
        """
        if not device or device == "auto":
            return "auto"
        try:
            names = {item.get("name") for item in self._mpv.audio_device_list or []}
        except Exception:
            return device
        return device if not names or device in names else "auto"

    def _sync_output_device(self) -> None:
        """Aplica la salida preferida, o la del sistema mientras no esté conectada."""
        device = self._usable_device(self._wanted_device)
        if device != self._applied_device:
            try:
                self._mpv.audio_device = device
                self._applied_device = device
            except Exception:
                pass

    def _retry_on_default_output(self) -> bool:
        """La salida elegida desapareció: repite la pista en la del sistema en vez de saltarla."""
        with self._lock:
            if self._disposed or self._mpv is None or not self.src:
                return False
            try:
                if str(self._mpv.audio_device or "auto") == "auto":
                    return False
                self._mpv.audio_device = "auto"
                self._applied_device = "auto"
                self._pending_start_ms = self._resume_ms
                self._mpv.play(self.src)
            except Exception:
                return False
        _LOG.warning("salida de audio no disponible; se usa la del sistema")
        return True

    def set_audio_device(self, device: str) -> None:
        """Cambia el dispositivo de salida de audio (``auto`` o identificador nativo)."""
        with self._lock:
            if not self._disposed and self._mpv is not None:
                self._wanted_device = device or "auto"
                self._sync_output_device()

    def apply_effects(self, cfg: AudioEffectsConfig) -> None:
        """Aplica solo las propiedades cambiadas para evitar reinicios/chirridos del AO."""
        with self._lock:
            if self._disposed:
                return
            if self._mpv is None:
                self._pending_effects = cfg
                return
            af_chain = build_mpv_af_chain(cfg)
            if af_chain != self._applied_af:
                try:
                    self._mpv.af = af_chain
                    self._applied_af = af_chain
                except Exception:
                    pass
            rg = cfg.normalize_mode if cfg.normalize_mode in ("track", "album") else "no"
            if rg != self._applied_rg:
                try:
                    self._mpv.replaygain = rg
                    self._applied_rg = rg
                except Exception:
                    pass
            spd = float(cfg.speed)
            if spd != self._applied_speed:
                try:
                    self._mpv.speed = spd
                    self._applied_speed = spd
                except Exception:
                    pass
            pitch = bool(cfg.pitch_correction)
            if pitch != self._applied_pitch:
                try:
                    self._mpv.audio_pitch_correction = pitch
                    self._applied_pitch = pitch
                except Exception:
                    pass
            channels = "mono" if cfg.mono else "auto-safe"
            if channels != self._applied_channels:
                try:
                    self._mpv.audio_channels = channels
                    self._applied_channels = channels
                except Exception:
                    pass
            self._wanted_device = cfg.audio_device or "auto"
            self._sync_output_device()

    def list_audio_devices(self) -> list[tuple[str, str]]:
        """Lista los dispositivos de salida detectados por ``libmpv`` como ``(id, etiqueta)``."""
        devices: list[tuple[str, str]] = [("auto", "Automático (sistema)")]
        seen = {"auto"}
        with self._lock:
            if self._disposed:
                return devices
            if self._mpv is None:
                try:
                    self.ensure_initialized()
                except Exception:
                    return devices
            if self._mpv is None:
                return devices
            try:
                raw_list = self._mpv.audio_device_list or []
            except Exception:
                raw_list = []
        found: list[tuple[str, str]] = []
        for entry in raw_list:
            if not isinstance(entry, dict):
                continue
            name = str(entry.get("name") or "").strip()
            desc = str(entry.get("description") or name).strip()
            if name and name not in seen:
                seen.add(name)
                found.append((name, desc))
        return devices + _native_outputs(found)

    def release(self) -> None:
        global _ACTIVE_BACKEND_REF
        with self._lock:
            if self._disposed:
                return
            self._disposed = True
            self._state = PlaybackState.DISPOSED
            player = self._mpv
            self._mpv = None
            if _ACTIVE_BACKEND_REF is not None and _ACTIVE_BACKEND_REF() is self:
                _ACTIVE_BACKEND_REF = None
        if player is not None:
            try:
                player.terminate()
            except Exception:
                pass
