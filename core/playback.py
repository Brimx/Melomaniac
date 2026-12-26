"""
core/playback.py — Cola y estado lógico de reproducción (sin Flet)
══════════════════════════════════════════════════════════════════
Separa los algoritmos de cola (aleatorio, repetir, historial, mover,
eliminar y avance) de la interfaz gráfica para poder probarlos de forma
aislada con ``unittest``.
"""

from __future__ import annotations

import heapq
import os
import random
import re
import time
from dataclasses import dataclass, field
from enum import Enum, auto
from typing import Any, Iterable, Protocol, runtime_checkable
from urllib.parse import parse_qs, urlparse

from core.config import LOCAL_LIBRARY_LABEL
from core.models import Track


class PlaybackState(str, Enum):
    """Estado de reproducción agnóstico al motor (flet-audio, libmpv, Media3)."""

    STOPPED = "stopped"
    PLAYING = "playing"
    PAUSED = "paused"
    COMPLETED = "completed"
    DISPOSED = "disposed"


def normalize_playback_state(value: Any) -> PlaybackState:
    """Convierte ``PlaybackState``, ``flet_audio.AudioState`` o string a ``PlaybackState``."""
    if isinstance(value, PlaybackState):
        return value
    raw = str(getattr(value, "value", value) or "").strip().lower()
    if "." in raw:
        raw = raw.rsplit(".", 1)[-1]
    try:
        return PlaybackState(raw)
    except ValueError:
        return PlaybackState.STOPPED


@runtime_checkable
class AudioBackend(Protocol):
    """Interfaz mínima de motor de audio desacoplada de la UI."""

    src: str | None
    volume: float

    def play(self, position_ms: int = 0) -> Any: ...
    def pause(self) -> Any: ...
    def resume(self) -> Any: ...
    def seek(self, position_ms: int) -> Any: ...
    def release(self) -> Any: ...
    def get_current_position(self) -> Any: ...
    def get_duration(self) -> Any: ...
    def update(self) -> Any: ...


@dataclass(frozen=True, eq=False)
class PlayableTrack:
    """Pista con archivo local verificado y metadatos reales del stream."""

    track: Track
    path: str
    container: str
    codec: str
    duration_ms: int = 0
    bitrate_kbps: int | None = None
    sample_rate: int | None = None
    is_stream: bool = False
    resolved_at: float = 0.0
    expires_at: float = 0.0
    is_pending: bool = False
    webpage_url: str = ""
    lossless: bool = False
    provider: str = ""
    requested_quality: str = ""
    extension_id: str = ""
    # Cabeceras del proveedor: solo en memoria, fuera de ``repr`` y de la sesión guardada.
    http_headers: dict[str, str] = field(default_factory=dict, repr=False)
    # Marcada por PlayQueue al entrar por «poner en cola»/«reproducir siguiente»:
    # forma el bloque inmediato tras la pista actual, antes del resto de la lista.
    queued_by_user: bool = False

    def is_stream_expired(self, *, now: float | None = None, margin_s: float = 120.0) -> bool:
        """Indica si una URL de streaming caducó, está por caducar o aún no se resolvió."""
        if not self.is_stream:
            return False
        if self.is_pending:
            return True
        if self.path and not self.path.startswith(("http://", "https://")):
            return not os.path.isfile(self.path)
        cur_ts = time.time() if now is None else float(now)
        if self.expires_at > 0:
            return cur_ts >= (self.expires_at - margin_s)
        if self.resolved_at > 0:
            return (cur_ts - self.resolved_at) >= (4 * 3600)
        return False

    @staticmethod
    def normalize_codec_label(codec: str) -> str:
        raw = str(codec or "").strip().lower()
        if not raw:
            return ""
        if raw.startswith("mp4a.40.5") or raw.startswith("mp4a.40.29"):
            return "HE-AAC"
        if raw.startswith("mp4a"):
            return "AAC"
        if raw == "vorbis":
            return "VORBIS"
        return raw.upper()

    @property
    def badge_text(self) -> str:
        if self.is_pending:
            return "STREAM"
        container = (self.container or "").strip().upper()
        codec = self.normalize_codec_label(self.codec)
        if container == "STREAM":
            container = ""
        is_lossless = (
            bool(self.lossless)
            if self.is_stream
            else (bool(self.lossless) or container in ("FLAC", "ALAC", "WAV", "AIFF"))
        )
        base = (
            f"{container} · {codec}"
            if container and codec and codec != container
            else (container or codec or "AUDIO")
        )
        if self.is_stream:
            if is_lossless:
                return f"{container or codec or 'FLAC'} · LOSSLESS"
            if self.bitrate_kbps:
                return f"{base} · {int(self.bitrate_kbps)}k"
        return base

    @property
    def stream_tooltip(self) -> str:
        parts = [self.badge_text]
        if self.bitrate_kbps and f"{int(self.bitrate_kbps)}k" not in self.badge_text:
            parts.append(f"{self.bitrate_kbps} kbps")
        if self.sample_rate:
            parts.append(f"{self.sample_rate} Hz")
        if self.provider:
            parts.append(self.provider)
        return " · ".join(parts)


class RepeatMode(Enum):
    OFF = auto()
    ALL = auto()
    ONE = auto()


class PlayQueue:
    """Cola de reproducción con orden desacoplado, aleatorio e historial."""

    RESTART_THRESHOLD_MS = 3000

    def __init__(
        self,
        tracks: Iterable[PlayableTrack] = (),
        *,
        shuffle: bool = False,
        smart_shuffle: bool = True,
        repeat: RepeatMode = RepeatMode.OFF,
        rng: random.Random | None = None,
    ) -> None:
        self._rng = rng or random.Random()
        self.tracks: list[PlayableTrack] = list(tracks)
        self.order: list[int] = list(range(len(self.tracks)))
        self.pos: int = 0 if self.tracks else -1
        self.shuffle: bool = False
        self.smart_shuffle: bool = bool(smart_shuffle)
        self.repeat: RepeatMode = repeat
        self.history: list[PlayableTrack] = []
        self._played_indices: set[int] = set()
        if shuffle:
            self.set_shuffle(True)

    @property
    def current(self) -> PlayableTrack | None:
        if 0 <= self.pos < len(self.order):
            idx = self.order[self.pos]
            if 0 <= idx < len(self.tracks):
                return self.tracks[idx]
        return None

    def ordered_tracks(self) -> list[PlayableTrack]:
        return [self.tracks[idx] for idx in self.order]

    def _find_track_index(self, target: PlayableTrack) -> int:
        for idx, item in enumerate(self.tracks):
            if item is target:
                return idx
        return -1

    def _find_order_pos(self, target: PlayableTrack) -> int:
        for pos_idx, track_idx in enumerate(self.order):
            if self.tracks[track_idx] is target:
                return pos_idx
        return -1

    def set_tracks(
        self,
        tracks: Iterable[PlayableTrack],
        start_index: int | None = 0,
    ) -> PlayableTrack | None:
        """Carga el contexto; con aleatorio activo, ``None`` baraja también la pista inicial."""
        self.tracks = list(tracks)
        for item in self.tracks:
            object.__setattr__(item, "queued_by_user", False)
        self.history.clear()
        self._played_indices.clear()
        if not self.tracks:
            self.order = []
            self.pos = -1
            return None
        self.order = list(range(len(self.tracks)))
        self.pos = max(0, min(start_index or 0, len(self.tracks) - 1))
        if self.shuffle and start_index is None:
            self.order = self._shuffled_order(self.order)
        elif self.shuffle:
            self.set_shuffle(True)
        return self.current

    def shuffle_from_context(
        self,
        tracks: Iterable[PlayableTrack | Track],
        *,
        include_remote: bool = False,
        smart: bool | None = None,
    ) -> PlayableTrack | None:
        """Encola pistas de un contexto (playlist/carpeta), activa shuffle y elige inicio aleatorio.

        Con ``include_remote`` las pistas sin archivo entran como pendientes de
        resolver por streaming, de modo que la cola refleja la playlist completa.
        """
        playables: list[PlayableTrack] = []
        for item in tracks:
            if isinstance(item, PlayableTrack):
                playables.append(item)
            elif isinstance(item, Track):
                built = build_playable_for_track(item, include_remote=include_remote)
                if built is not None:
                    playables.append(built)

        self.shuffle = True
        if smart is not None:
            self.smart_shuffle = bool(smart)
        if not playables:
            self.clear()
            return None

        return self.set_tracks(playables, start_index=None)

    @staticmethod
    def _same_playable(existing: PlayableTrack, item: PlayableTrack) -> bool:
        if existing is item:
            return True
        if item.path and existing.path == item.path:
            return True
        if existing.is_stream and item.is_stream:
            et, it = existing.track, item.track
            if et.id and it.id and et.id == it.id and et.platform == it.platform:
                return True
        return False

    def _queued_block_after_current(self) -> list[int]:
        """Índices de pista del bloque encolado por el usuario tras la actual, en su orden."""
        return [
            track_idx
            for track_idx in self.order[self.pos + 1:]
            if self.tracks[track_idx].queued_by_user
        ] if 0 <= self.pos < len(self.order) else []

    def enqueue(
        self,
        item: PlayableTrack,
        *,
        play_now: bool = False,
    ) -> PlayableTrack | None:
        """Añade al bloque encolado tras la actual; ``play_now`` la reproduce al momento."""
        for pos_idx, track_idx in enumerate(self.order):
            if self._same_playable(self.tracks[track_idx], item):
                if play_now:
                    return self.select(pos_idx)
                if pos_idx == self.pos:
                    return self.current
                # Ya está en la cola: moverla al bloque encolado tras la
                # actual (mismo criterio que una pista nueva), sin duplicar.
                # Antes esto era un no-op silencioso y la cola «no reflejaba
                # nada» al encolar una pista ya presente.
                object.__setattr__(self.tracks[track_idx], "queued_by_user", True)
                self.order.pop(pos_idx)
                if pos_idx < self.pos:
                    self.pos -= 1
                insert_at = self.pos + 1
                while insert_at < len(self.order) and self.tracks[self.order[insert_at]].queued_by_user:
                    insert_at += 1
                self.order.insert(insert_at, track_idx)
                return self.current

        new_track_idx = len(self.tracks)
        self.tracks.append(item)
        if play_now or self.pos < 0:
            self.order.append(new_track_idx)
            return self.select(len(self.order) - 1)

        object.__setattr__(item, "queued_by_user", True)
        insert_at = self.pos + 1
        while insert_at < len(self.order) and self.tracks[self.order[insert_at]].queued_by_user:
            insert_at += 1
        self.order.insert(insert_at, new_track_idx)
        return self.current

    def insert_next(self, item: PlayableTrack) -> PlayableTrack | None:
        """Inserta ``item`` justo después de la pista actual (o lo reproduce si la cola está vacía)."""
        if not self.order or self.pos < 0:
            return self.enqueue(item, play_now=True)

        def _same_item(existing: PlayableTrack) -> bool:
            return self._same_playable(existing, item)

        for pos_idx, track_idx in enumerate(self.order):
            if _same_item(self.tracks[track_idx]):
                if pos_idx == self.pos:
                    return self.current
                object.__setattr__(self.tracks[track_idx], "queued_by_user", True)
                dest = self.pos + 1 if pos_idx > self.pos else self.pos
                self.move(pos_idx, dest)
                return self.tracks[track_idx]

        object.__setattr__(item, "queued_by_user", True)
        new_track_idx = len(self.tracks)
        self.tracks.append(item)
        self.order.insert(self.pos + 1, new_track_idx)
        return item

    def select(self, queue_pos: int) -> PlayableTrack | None:
        if not (0 <= queue_pos < len(self.order)):
            return None
        cur = self.current
        if cur is not None and queue_pos != self.pos:
            self.history.append(cur)
            self._played_indices.add(self.order[self.pos])
        self.pos = queue_pos
        return self._consume_current()

    def _consume_current(self) -> PlayableTrack | None:
        item = self.current
        if item is not None and item.queued_by_user:
            object.__setattr__(item, "queued_by_user", False)
        return item

    def clear(self) -> None:
        self.tracks.clear()
        self.order.clear()
        self.history.clear()
        self._played_indices.clear()
        self.pos = -1

    def _artist_key_for_index(self, idx: int) -> str:
        raw = " ".join(str(getattr(self.tracks[idx].track, "artist", "") or "").casefold().split())
        if not raw:
            return f"__anon_{idx}"
        # Artista principal: «Kendrick Lamar», «Kendrick Lamar, SZA» y
        # «Kendrick Lamar feat. AZ Chike» son el mismo artista para no repetirlo
        # en canciones consecutivas; el campo exacto los separaba en cubos distintos.
        primary = re.split(r",|&|\bfeat\.?\b|\bft\.?\b", raw, maxsplit=1)[0].strip()
        if primary.endswith(" - topic"):
            primary = primary[: -len(" - topic")].strip()
        return primary or raw

    def _smart_shuffle_indices(self, indices: list[int], *, prev_artist: str = "") -> list[int]:
        """Baraja evitando artistas consecutivos siempre que la distribución lo permita."""
        if len(indices) <= 1:
            return list(indices)

        buckets: dict[str, list[int]] = {}
        for idx in indices:
            key = self._artist_key_for_index(idx)
            buckets.setdefault(key, []).append(idx)
        for bucket in buckets.values():
            self._rng.shuffle(bucket)

        active = list(buckets)
        positions = {key: position for position, key in enumerate(active)}
        counts = [(-len(bucket), key) for key, bucket in buckets.items()]
        heapq.heapify(counts)
        result: list[int] = []
        last_artist = prev_artist
        for remaining in range(len(indices), 0, -1):
            while -counts[0][0] != len(buckets[counts[0][1]]):
                heapq.heappop(counts)
            count, largest = counts[0]
            # Un grupo mayoritario necesita este turno para poder intercalar el resto.
            if -count > remaining // 2 and largest != last_artist:
                key = largest
            else:
                excluded = positions.get(last_artist) if len(active) > 1 else None
                if excluded is None:
                    key = self._rng.choice(active)
                else:
                    pick = self._rng.randrange(len(active) - 1)
                    key = active[pick if pick < excluded else pick + 1]
            bucket = buckets[key]
            result.append(bucket.pop())
            last_artist = key
            if bucket:
                heapq.heappush(counts, (-len(bucket), key))
            else:
                position = positions.pop(key)
                last = active.pop()
                if position < len(active):
                    active[position] = last
                    positions[last] = position
        return result

    def _shuffled_order(self, indices: list[int], *, previous: int | None = None) -> list[int]:
        if self.smart_shuffle:
            artist = self._artist_key_for_index(previous) if previous is not None else ""
            return self._smart_shuffle_indices(indices, prev_artist=artist)
        self._rng.shuffle(indices)
        return indices

    def set_shuffle(self, enabled: bool, *, smart: bool | None = None) -> None:
        self.shuffle = bool(enabled)
        if smart is not None:
            self.smart_shuffle = bool(smart)
        if not self.tracks:
            self.order = []
            self.pos = -1
            return

        cur_idx = self.order[self.pos] if 0 <= self.pos < len(self.order) else None
        queued = self._queued_block_after_current()
        queued_set = set(queued)
        if self.shuffle:
            current = [cur_idx] if cur_idx is not None else []
            played = [
                i for i in self.order
                if i in self._played_indices and i != cur_idx and i not in queued_set
            ]
            prefix = played + current + queued
            excluded = set(prefix)
            pending = [i for i in range(len(self.tracks)) if i not in excluded]
            previous = queued[-1] if queued else cur_idx
            self.order = prefix + self._shuffled_order(pending, previous=previous)
            self.pos = len(played) if current else -1
        else:
            self.order = [i for i in range(len(self.tracks)) if i not in queued_set]
            if cur_idx is not None:
                self.pos = self.order.index(cur_idx)
                self.order[self.pos + 1 : self.pos + 1] = queued
            elif self.pos >= len(self.order):
                self.pos = -1

    def cycle_repeat(self) -> RepeatMode:
        if self.repeat == RepeatMode.OFF:
            self.repeat = RepeatMode.ALL
        elif self.repeat == RepeatMode.ALL:
            self.repeat = RepeatMode.ONE
        else:
            self.repeat = RepeatMode.OFF
        return self.repeat

    def has_next(self) -> bool:
        """Indica sin mutar la cola si existe una pista siguiente al terminar la actual."""
        if not self.order or self.pos < 0:
            return False
        if self.repeat in (RepeatMode.ONE, RepeatMode.ALL):
            return True
        return self.pos + 1 < len(self.order)

    def peek_next(self) -> PlayableTrack | None:
        """Devuelve la siguiente pista sin mutar la posición ni el historial."""
        if not self.order or self.pos < 0:
            return None
        if self.repeat == RepeatMode.ONE:
            return self.current
        if self.pos + 1 < len(self.order):
            return self.tracks[self.order[self.pos + 1]]
        if self.repeat == RepeatMode.ALL:
            if self.shuffle and len(self.order) > 1:
                rng_state = self._rng.getstate()
                try:
                    return self.tracks[self._next_shuffle_round()[0]]
                finally:
                    self._rng.setstate(rng_state)
            return self.tracks[self.order[0]]
        return None

    def _next_shuffle_round(self) -> list[int]:
        previous = self.order[self.pos]
        order = self._shuffled_order(list(range(len(self.tracks))), previous=previous)
        if order[0] == previous:
            swap_at = self._rng.randrange(1, len(order))
            order[0], order[swap_at] = order[swap_at], order[0]
        return order

    def next(self) -> PlayableTrack | None:
        if not self.order or self.pos < 0:
            return None
        if self.repeat == RepeatMode.ONE:
            return self.current

        cur = self.current
        if cur is not None:
            self.history.append(cur)
            self._played_indices.add(self.order[self.pos])

        if self.pos + 1 < len(self.order):
            self.pos += 1
            return self._consume_current()

        if self.repeat == RepeatMode.ALL:
            self._played_indices.clear()
            if self.shuffle and len(self.order) > 1:
                self.order = self._next_shuffle_round()
            self.pos = 0
            return self._consume_current()

        self.pos = -1
        return None

    def prev(self, elapsed_ms: int = 0) -> PlayableTrack | None:
        if not self.order:
            return None
        if self.pos >= 0 and elapsed_ms > self.RESTART_THRESHOLD_MS:
            return self.current
        if self.repeat == RepeatMode.ONE and self.pos >= 0:
            return self.current

        if self.pos >= 0:
            self._played_indices.add(self.order[self.pos])
        while self.history:
            prev_track = self.history.pop()
            prev_pos = self._find_order_pos(prev_track)
            if prev_pos >= 0:
                self.pos = prev_pos
                return self.current

        if self.pos < 0:
            self.pos = len(self.order) - 1
            return self.current
        if self.pos > 0:
            self.pos -= 1
            return self.current
        if self.repeat == RepeatMode.ALL:
            self.pos = len(self.order) - 1
            return self.current
        self.pos = 0
        return self.current

    def remove(self, queue_pos: int) -> PlayableTrack | None:
        if not (0 <= queue_pos < len(self.order)):
            return self.current

        was_current = queue_pos == self.pos
        was_before = 0 <= queue_pos < self.pos
        cur_before = self.current

        removed_track_idx = self.order.pop(queue_pos)
        removed_track = self.tracks.pop(removed_track_idx)
        self.order = [
            (idx - 1 if idx > removed_track_idx else idx)
            for idx in self.order
        ]
        self.history = [h for h in self.history if h is not removed_track]
        self._played_indices = {
            idx - 1 if idx > removed_track_idx else idx
            for idx in self._played_indices
            if idx != removed_track_idx
        }

        if not self.order:
            self.pos = -1
            return None

        if was_current:
            if queue_pos < len(self.order):
                self.pos = queue_pos
                return self._consume_current()
            if self.repeat == RepeatMode.ALL:
                self._played_indices.clear()
                self.pos = 0
                return self.current
            self.pos = -1
            return None

        if cur_before is not None:
            self.pos = self._find_order_pos(cur_before)
        elif was_before and self.pos > 0:
            self.pos -= 1
        return self.current

    def move(self, old_pos: int, new_pos: int) -> PlayableTrack | None:
        if not (0 <= old_pos < len(self.order)):
            return self.current
        cur = self.current
        item = self.order.pop(old_pos)
        target = max(0, min(new_pos, len(self.order)))
        self.order.insert(target, item)
        if cur is not None:
            self.pos = self._find_order_pos(cur)
        return self.current


def build_playable_track(
    path: str,
    track: Track | None = None,
    *,
    probe_file: bool = True,
) -> PlayableTrack | None:
    """Construye un ``PlayableTrack``; con ``probe_file=False`` evita E/S Mutagen en lotes."""
    if not path or not os.path.isfile(path):
        return None
    abs_path = os.path.abspath(path)
    ext = os.path.splitext(abs_path)[1].lstrip(".").lower()

    info: dict = {}
    if probe_file or track is None:
        try:
            from engine import audio_metadata
            reader = getattr(audio_metadata, "read_stream_info", None)
            if callable(reader):
                info = reader(abs_path) or {}
        except Exception:
            info = {}

    if track is None:
        from engine.parsers import build_local_tracks
        built = build_local_tracks([abs_path])
        if built:
            track = built[0]
        else:
            stem = os.path.splitext(os.path.basename(abs_path))[0]
            track = Track(
                id=abs_path,
                name=stem,
                artist="Artista Desconocido",
                album="Archivo Local",
                duration="0:00",
                img_url="",
                platform="local",
                source_path=abs_path,
            )

    container = str(info.get("container") or ext or "audio").lower()
    codec = str(info.get("codec") or container).lower()
    duration_ms = int(info.get("duration_ms") or track.duration_ms or 0)
    bitrate_kbps = info.get("bitrate_kbps")
    sample_rate = info.get("sample_rate")
    return PlayableTrack(
        track=track,
        path=abs_path,
        container=container,
        codec=codec,
        duration_ms=duration_ms,
        bitrate_kbps=int(bitrate_kbps) if bitrate_kbps else None,
        sample_rate=int(sample_rate) if sample_rate else None,
    )


def build_pending_stream_track(track: Track) -> PlayableTrack:
    """Marcador de una pista remota cuyo stream se resolverá al llegar su turno en la cola."""
    return PlayableTrack(
        track=track,
        path="",
        container="stream",
        codec="",
        duration_ms=int(track.duration_ms or 0),
        is_stream=True,
        is_pending=True,
    )


def serialize_playback_item(item: PlayableTrack) -> dict | None:
    """Convierte una pista al formato guardado de la sesión de reproducción."""
    if bool(getattr(item, "is_stream", False)):
        t = item.track
        if not str(getattr(t, "name", "") or "").strip():
            return None
        return {
            "kind": "stream",
            "id": str(getattr(t, "id", "") or ""),
            "name": str(getattr(t, "name", "") or ""),
            "artist": str(getattr(t, "artist", "") or ""),
            "album": str(getattr(t, "album", "") or ""),
            "duration": str(getattr(t, "duration", "") or ""),
            "img_url": str(getattr(t, "img_url", "") or ""),
            "platform": str(getattr(t, "platform", "") or ""),
            "duration_ms": max(0, int(item.duration_ms or getattr(t, "duration_ms", 0) or 0)),
            "is_explicit": bool(getattr(t, "is_explicit", False)),
            "isrc": getattr(t, "isrc", None),
            "source_url": str(getattr(t, "source_url", "") or ""),
        }
    if not item.path:
        return None
    t = item.track
    return {
        "kind": "local",
        "path": os.path.abspath(item.path),
        "id": str(getattr(t, "id", "") or ""),
        "name": str(getattr(t, "name", "") or ""),
        "artist": str(getattr(t, "artist", "") or ""),
        "album": str(getattr(t, "album", "") or ""),
        "duration": str(getattr(t, "duration", "") or ""),
        "img_url": str(getattr(t, "img_url", "") or ""),
        "duration_ms": max(0, int(item.duration_ms or getattr(t, "duration_ms", 0) or 0)),
        "container": str(getattr(item, "container", "") or ""),
        "codec": str(getattr(item, "codec", "") or ""),
        "is_explicit": bool(getattr(t, "is_explicit", False)),
    }


def deserialize_playback_item(raw: dict, *, probe_file: bool = True) -> PlayableTrack | None:
    """Restaura una pista guardada; con ``probe_file=False`` evita E/S Mutagen síncrona."""
    if not isinstance(raw, dict):
        return None
    kind = str(raw.get("kind") or "").lower()
    if kind == "stream":
        name = str(raw.get("name") or "").strip()
        if not name:
            return None
        try:
            dur_ms = max(0, int(raw.get("duration_ms") or 0))
        except (TypeError, ValueError):
            dur_ms = 0
        tr = Track(
            id=str(raw.get("id") or ""),
            name=name,
            artist=str(raw.get("artist") or ""),
            album=str(raw.get("album") or ""),
            duration=str(raw.get("duration") or ""),
            img_url=str(raw.get("img_url") or ""),
            platform=str(raw.get("platform") or ""),
            duration_ms=dur_ms,
            is_explicit=bool(raw.get("is_explicit", False)),
            isrc=raw.get("isrc"),
            source_url=str(raw.get("source_url") or ""),
        )
        return build_pending_stream_track(tr)
    path_val = str(raw.get("path") or "")
    if not path_val or not os.path.isfile(path_val):
        return None
    if not probe_file:
        abs_path = os.path.abspath(path_val)
        ext = os.path.splitext(abs_path)[1].lstrip(".").lower()
        name = str(raw.get("name") or "").strip() or os.path.splitext(os.path.basename(abs_path))[0]
        try:
            dur_ms = max(0, int(raw.get("duration_ms") or 0))
        except (TypeError, ValueError):
            dur_ms = 0
        tr = Track(
            id=str(raw.get("id") or abs_path),
            name=name,
            artist=str(raw.get("artist") or ""),
            album=str(raw.get("album") or ""),
            duration=str(raw.get("duration") or ""),
            img_url=str(raw.get("img_url") or ""),
            platform="local",
            duration_ms=dur_ms,
            is_explicit=bool(raw.get("is_explicit", False)),
            source_path=abs_path,
        )
        container = str(raw.get("container") or ext or "audio").lower()
        codec = str(raw.get("codec") or container).lower()
        return PlayableTrack(
            track=tr,
            path=abs_path,
            container=container,
            codec=codec,
            duration_ms=dur_ms,
        )
    playable = build_playable_track(path_val)
    if playable is not None and bool(raw.get("is_explicit", False)):
        playable.track.is_explicit = True
    return playable


def is_remote_track(track: Track) -> bool:
    """True si la pista pertenece a una plataforma de streaming (no a disco local)."""
    return str(getattr(track, "platform", "") or "").strip() not in (
        "", "local", LOCAL_LIBRARY_LABEL, "Archivo Local", "Pegar Texto",
    )


def is_streamable_track(track: Track) -> bool:
    """True si la pista tiene metadatos o URL suficientes para resolverse por streaming."""
    if track is None:
        return False
    return bool(
        str(getattr(track, "name", "") or "").strip()
        or str(getattr(track, "source_url", "") or "").strip()
    )


def build_playable_for_track(
    track: Track,
    *,
    include_remote: bool = False,
    probe_file: bool = True,
) -> PlayableTrack | None:
    """Archivo local si existe; si no, pista pendiente de streaming (solo con ``include_remote``)."""
    if track.source_path and os.path.isfile(track.source_path):
        built = build_playable_track(track.source_path, track, probe_file=probe_file)
        if built is not None:
            return built
    if include_remote and is_streamable_track(track):
        return build_pending_stream_track(track)
    return None


def build_stream_playable_track(
    stream_url: str,
    track: Track,
    info: dict | None = None,
) -> PlayableTrack | None:
    """Construye un ``PlayableTrack`` remoto (URL directa o buffer efímero de audio)."""
    url = str(stream_url or "").strip()
    is_http = url.startswith(("http://", "https://"))
    if not is_http and not (url and os.path.isfile(url)):
        return None
    meta = info if isinstance(info, dict) else {}
    container = str(meta.get("ext") or "stream").lower()
    codec = str(meta.get("acodec") or container or "opus").lower()
    duration_ms = int(meta.get("duration_ms") or track.duration_ms or 0)
    abr = meta.get("abr")
    asr = meta.get("asr") or meta.get("sample_rate")
    lossless = (
        bool(meta["lossless"])
        if "lossless" in meta
        else container in ("flac", "alac", "wav", "aiff")
    )
    provider = str(meta.get("provider") or "").strip()
    requested_quality = str(meta.get("requested_quality") or "").strip().lower()
    resolved_at = float(meta.get("resolved_at") or time.time())
    expires_at = float(meta.get("expires_at") or 0.0)
    if expires_at <= 0.0:
        try:
            raw_exp = (parse_qs(urlparse(url).query).get("expire") or [None])[0]
            if raw_exp:
                expires_at = float(raw_exp)
        except (TypeError, ValueError):
            expires_at = 0.0
    return PlayableTrack(
        track=track,
        path=url,
        container=container,
        codec=codec,
        duration_ms=duration_ms,
        bitrate_kbps=int(abr) if abr else None,
        sample_rate=int(asr) if asr else None,
        is_stream=True,
        resolved_at=resolved_at,
        expires_at=expires_at,
        webpage_url=str(meta.get("webpage_url") or ""),
        lossless=lossless,
        provider=provider,
        requested_quality=requested_quality,
        extension_id=str(meta.get("extension_id") or ""),
        http_headers=dict(meta.get("http_headers") or {}),
    )
