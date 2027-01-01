"""Entrada de Flow para composición, con preferencias locales reversibles."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import tempfile
from threading import RLock
import time

from core.flow import DEFAULT_FLOW_MIX, FlowCatalog, FlowFeedback, FlowRecommendation, FlowResult
from core.models import Track
from core.music_identity import recording_ref
from engine.flow import AcousticFeatures, artist_key
from services.authentication import FLOW_FEEDBACK_JSON

_FEEDBACK_LOCK = RLock()
_LOGGER = logging.getLogger(__name__)


class FlowService:
    def __init__(self, feedback_path: str | Path = FLOW_FEEDBACK_JSON) -> None:
        self.feedback_path = Path(feedback_path)
        self._pilot = None
        self._roots = ()
        self._last_catalog_id: int | None = None
        self._last_catalog_inputs: dict | None = None
        # Guardadas en esta sesión: la caché de una playlist remota tarda en saberlo.
        self._saved: list[Track] = []

    def mark_saved(self, track: Track) -> None:
        self._saved.append(track)

    def _backup_corrupt_feedback(self, reason: str) -> None:
        path = self.feedback_path
        try:
            backup = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
            if backup.exists():
                backup = path.with_name(f"{path.name}.corrupt.{time.time_ns()}")
            os.replace(path, backup)
            _LOGGER.warning("flow_feedback.json corrupto (%s); respaldo en %s", reason, backup)
        except OSError as exc:
            _LOGGER.warning("flow_feedback.json corrupto (%s) y no se pudo respaldar: %s", reason, exc)

    def feedback(self, *, strict: bool = False) -> FlowFeedback:
        """Con ``strict`` propaga un fallo de lectura para no guardar encima de las preferencias."""
        with _FEEDBACK_LOCK:
            try:
                data = json.loads(self.feedback_path.read_text(encoding="utf-8"))
            except FileNotFoundError:
                return FlowFeedback()
            except ValueError as exc:
                self._backup_corrupt_feedback(str(exc))
                return FlowFeedback()
            except OSError as exc:
                _LOGGER.warning("No se pudo leer flow_feedback.json: %s", exc)
                if strict:
                    raise
                return FlowFeedback()
            if not isinstance(data, dict) or data.get("version") != 1:
                self._backup_corrupt_feedback("versión desconocida")
                return FlowFeedback()
            if any(
                not isinstance(data.get(field, []), list)
                or not all(isinstance(item, str) for item in data.get(field, []))
                for field in ("hidden", "rejected", "artist_seeds", "excluded_artists", "excluded_albums")
            ):
                self._backup_corrupt_feedback("campos inválidos")
                return FlowFeedback()
            return FlowFeedback(
                frozenset(data.get("hidden", ())), frozenset(data.get("rejected", ())),
                frozenset(data.get("artist_seeds", ())),
                frozenset(data.get("excluded_artists", ())),
                frozenset(data.get("excluded_albums", ())),
            )

    def set_feedback(self, kind: str, track: Track, *, active: bool = True) -> bool:
        """Marca u oculta una grabación. active=False deshace solo esta elección."""
        if kind not in {"hidden", "rejected"}:
            raise ValueError("Tipo de preferencia de Flow desconocido")
        ref = recording_ref(track)
        if not ref:
            return False
        with _FEEDBACK_LOCK:
            feedback = self.feedback(strict=True)
            previous = getattr(feedback, kind)
            updated = previous | {ref} if active else previous - {ref}
            if updated == previous:
                return False
            next_feedback = replace(feedback, **{kind: updated})
            self._write_feedback(next_feedback)
            return True

    def set_artist_seed(self, artist: str, *, active: bool = True) -> bool:
        """Conserva una elección explícita de artista sin registrar reproducciones."""
        artist = " ".join(artist.strip().split())
        key = artist_key(artist)
        if not key:
            return False
        with _FEEDBACK_LOCK:
            feedback = self.feedback(strict=True)
            previous = feedback.artist_seeds
            updated = frozenset(name for name in previous if artist_key(name) != key)
            if active:
                updated |= {artist}
            if updated == previous:
                return False
            self._write_feedback(replace(feedback, artist_seeds=updated))
            return True

    def set_artist_excluded(self, artist: str, *, active: bool = True) -> bool:
        """Excluye o vuelve a permitir un artista en el perfil y las sugerencias de Flow."""
        artist = " ".join(artist.strip().split())
        key = artist_key(artist)
        if not key:
            return False
        with _FEEDBACK_LOCK:
            feedback = self.feedback(strict=True)
            previous = feedback.excluded_artists
            exists = any(artist_key(name) == key for name in previous)
            if active:
                if exists:
                    return False
                updated = previous | {artist}
            else:
                if not exists:
                    return False
                updated = frozenset(name for name in previous if artist_key(name) != key)
            self._write_feedback(replace(feedback, excluded_artists=updated))
            return True

    @staticmethod
    def _album_entry_key(entry: str) -> tuple[str, str]:
        text = str(entry or "").strip()
        if "::" in text:
            art_part, alb_part = text.split("::", 1)
            return artist_key(art_part), artist_key(alb_part)
        return "", artist_key(text)

    def set_album_excluded(self, album: str, artist: str = "", *, active: bool = True) -> bool:
        """Excluye o vuelve a permitir un álbum en el perfil y las sugerencias de Flow."""
        clean_album = " ".join(str(album or "").strip().split())
        clean_artist = " ".join(str(artist or "").strip().split())
        alb_key = artist_key(clean_album)
        art_key = artist_key(clean_artist)
        if not alb_key:
            return False
        target_key = (art_key, alb_key)
        stored = f"{clean_artist}::{clean_album}" if art_key else clean_album
        with _FEEDBACK_LOCK:
            feedback = self.feedback(strict=True)
            previous = feedback.excluded_albums
            exists = any(self._album_entry_key(item) == target_key for item in previous)
            if active:
                if exists:
                    return False
                updated = previous | {stored}
            else:
                if not exists:
                    return False
                updated = frozenset(
                    item for item in previous if self._album_entry_key(item) != target_key
                )
            self._write_feedback(replace(feedback, excluded_albums=updated))
            return True

    def clear_track_feedback(self) -> int:
        """Restaura todas las pistas ocultas o rechazadas. Devuelve cuántas se limpiaron."""
        with _FEEDBACK_LOCK:
            feedback = self.feedback(strict=True)
            count = len(feedback.hidden | feedback.rejected)
            if not count:
                return 0
            self._write_feedback(replace(feedback, hidden=frozenset(), rejected=frozenset()))
            return count

    def _write_feedback(self, feedback: FlowFeedback) -> None:
        path = self.feedback_path
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", prefix=f".{path.name}.", suffix=".tmp",
            dir=path.parent, delete=False,
        )
        temporary = Path(handle.name)
        try:
            with handle:
                json.dump({
                    "version": 1, "hidden": sorted(feedback.hidden), "rejected": sorted(feedback.rejected),
                    "artist_seeds": sorted(feedback.artist_seeds),
                    "excluded_artists": sorted(feedback.excluded_artists),
                    "excluded_albums": sorted(feedback.excluded_albums),
                }, handle, ensure_ascii=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def catalog(
        self, candidates: Iterable[Track], *, favorites: Iterable[Track] = (),
        listens: Iterable[Mapping[str, object]] = (), seeds: Iterable[Track] = (),
        now: datetime | None = None, acoustics: Mapping[str, AcousticFeatures] | None = None,
        artist_refs: Mapping[str, str] | None = None,
        recording_aliases: Mapping[str, str] | None = None,
        related: Mapping[str, str] | None = None,
        exclude: Iterable[str] = (),
        library_tracks: Iterable[Track] = (),
        playlist_weights: Mapping[str, float] | None = None,
    ) -> FlowCatalog:
        """Proyecta un snapshot. El llamante entrega únicamente fuentes autorizadas."""
        cand_tuple = tuple(candidates)
        fav_tuple = tuple(favorites)
        listens_tuple = tuple(listens)
        seeds_tuple = tuple(seeds)
        exclude_tuple = tuple(exclude)
        lib_tuple = (*library_tracks, *self._saved)
        pw_copy = dict(playlist_weights) if playlist_weights is not None else None
        result = FlowCatalog(
            cand_tuple, favorites=fav_tuple, listens=listens_tuple, seeds=seeds_tuple, now=now,
            feedback=self.feedback(), acoustics=acoustics, artist_refs=artist_refs,
            recording_aliases=recording_aliases, related=related, exclude=exclude_tuple,
            library_tracks=lib_tuple, playlist_weights=pw_copy,
        )
        if not artist_refs and not related:
            self._last_catalog_id = id(result)
            self._last_catalog_inputs = {
                "candidates": cand_tuple,
                "favorites": fav_tuple,
                "listens": listens_tuple,
                "seeds": seeds_tuple,
                "now": now,
                "acoustics": acoustics,
                "recording_aliases": recording_aliases,
                "exclude": exclude_tuple,
                "library_tracks": lib_tuple,
                "playlist_weights": pw_copy,
            }
        return result

    def expand_catalog(
        self,
        base_catalog: FlowCatalog,
        *,
        extra_candidates: Iterable[Track] = (),
        artist_refs: Mapping[str, str] | None = None,
        related: Mapping[str, str] | None = None,
    ) -> FlowCatalog | None:
        """Amplía ``base_catalog`` con candidatos extra sin releer Biblioteca ni historial."""
        if self._last_catalog_id != id(base_catalog) or self._last_catalog_inputs is None:
            return None
        snap = self._last_catalog_inputs
        merged = (*snap["candidates"], *tuple(extra_candidates))
        return FlowCatalog(
            merged,
            favorites=snap["favorites"],
            listens=snap["listens"],
            seeds=snap["seeds"],
            now=snap["now"],
            feedback=self.feedback(),
            acoustics=snap["acoustics"],
            artist_refs=artist_refs,
            recording_aliases=snap["recording_aliases"],
            related=related,
            exclude=snap["exclude"],
            library_tracks=(*snap["library_tracks"], *self._saved),
            playlist_weights=snap["playlist_weights"],
        )

    def build(
        self, candidates: Iterable[Track], *, limit: int = 25, mix: str = DEFAULT_FLOW_MIX, **inputs,
    ) -> FlowResult:
        return self.catalog(candidates, **inputs).build(limit, mix=mix)

    def station(
        self, mode: str, candidates: Iterable[Track], *, limit: int = 25, mix: str = DEFAULT_FLOW_MIX, **inputs,
    ) -> tuple[FlowRecommendation, ...]:
        return self.catalog(candidates, **inputs).station(mode, limit, mix=mix)

    def artist_station(
        self, artist: str, candidates: Iterable[Track], *, limit: int = 25, artist_ref: str = "", **inputs,
    ) -> tuple[FlowRecommendation, ...]:
        return self.catalog(candidates, **inputs).artist_station(artist, limit, artist_ref=artist_ref)

    def smart_shuffle(
        self, tracks: Iterable[Track], *, current: Track | None = None, manual_count: int = 0, **inputs,
    ) -> tuple[Track, ...]:
        upcoming = tuple(tracks)
        return self.catalog(upcoming, **inputs).smart_shuffle(upcoming, current=current, manual_count=manual_count)

    def radio_seeds(self, profile, turn=0, *, mix=DEFAULT_FLOW_MIX):
        from core.flow import discovery_seeds
        from engine.flow_acoustics import AcousticPilot
        from services.settings_store import get_local_folders

        roots = tuple(get_local_folders())
        if roots != self._roots:
            self._pilot = AcousticPilot(roots) if roots else None
            self._roots = roots
        pilot = self._pilot
        return discovery_seeds(profile, turn, mix=mix, describe=(
            (lambda track: pilot.analyze(track.source_path)) if pilot else None
        ))

    def radio_batches(self, seeds):
        from concurrent.futures import ThreadPoolExecutor
        from core.config import NETWORK_CONCURRENCY

        def fetch(seed):
            try:
                return self.online_candidates(seed)
            except Exception:
                return ()

        if len(seeds) == 1:
            return [fetch(seeds[0])]
        with ThreadPoolExecutor(max_workers=NETWORK_CONCURRENCY, thread_name_prefix="flow-radio") as pool:
            return list(pool.map(fetch, seeds))

    def online_candidates(
        self, seed: Track, *, webpage_url: str = "",
        still_current: Callable[[], bool] | None = None,
    ) -> tuple[Track, ...]:
        """Expansión explícita fuera de UI. El resultado solo alimenta el catálogo."""
        from services.radio import get_radio_candidates

        before = self.feedback()
        if still_current is not None and not still_current():
            return ()
        candidates = get_radio_candidates(seed, webpage_url=webpage_url)
        if self.feedback() != before or (still_current is not None and not still_current()):
            return ()
        return tuple(candidates)
