"""
engine/local_manifests.py — Manifiestos locales de playlists sin descargar audio
══════════════════════════════════════════════════════════════════════════════
Persiste playlists importadas desde plataformas (o listas de pistas) como
archivos JSON bajo ``CONFIG_DIR / "local_playlists"`` (portable / XDG según
``services.authentication.CONFIG_DIR``), conservando metadatos de colección y
pistas sin descargar archivos de audio.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from core.models import Track
from engine.normalizer import (
    clean_metadata,
    normalize_isrc,
    normalize_playlist_id,
    playlist_url,
)

LOCAL_PLAYLISTS_DIR: Path | None = None
MANIFEST_VERSION = 1

_SAFE_KEY_RE = re.compile(r"[^a-zA-Z0-9_-]+")


class ManifestConflictError(OSError):
    """El contenido cambió después de abrir su revisión original."""


def _default_manifests_dir() -> Path:
    from services import authentication

    return Path(authentication.CONFIG_DIR) / "local_playlists"


def get_local_manifests_dir(manifests_dir: Path | str | None = None) -> Path:
    """Resuelve la carpeta de manifiestos respetando overrides y ``CONFIG_DIR``."""
    if manifests_dir is not None:
        return Path(manifests_dir)
    if LOCAL_PLAYLISTS_DIR is not None:
        return Path(LOCAL_PLAYLISTS_DIR)
    return _default_manifests_dir()


def _format_duration_ms(duration_ms: int) -> str:
    """Convierte milisegundos a ``m:ss`` (o ``h:mm:ss``) para ``Track.duration``."""
    try:
        total_s = max(0, int(round(int(duration_ms) / 1000)))
    except (TypeError, ValueError):
        return "0:00"
    if total_s <= 0:
        return "0:00"
    hours, rem = divmod(total_s, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _slug_part(value: str, fallback: str = "item") -> str:
    cleaned = _SAFE_KEY_RE.sub("_", (value or "").strip()).strip("_-")
    return cleaned[:48] if cleaned else fallback


def manifest_key(platform: str, playlist_id: str, name: str = "") -> str:
    """Genera un identificador de archivo seguro, determinista y libre de colisiones."""
    norm_id = normalize_playlist_id(platform, playlist_id) if platform else (playlist_id or "").strip()
    raw_seed = f"{platform.strip().lower()}::{norm_id or name.strip().lower()}"
    plat_slug = _slug_part(platform.lower(), "local")
    id_slug = _slug_part(norm_id or name, "playlist")
    digest = hashlib.sha1(raw_seed.encode("utf-8")).hexdigest()[:8]
    if norm_id and id_slug == norm_id and plat_slug:
        return f"{plat_slug}__{id_slug}"
    return f"{plat_slug}__{id_slug}_{digest}"


def detect_platform_from_url(url_or_id: str) -> str:
    """Infiere la plataforma de streaming a partir de una URL o URI de playlist."""
    raw = (url_or_id or "").strip().lower()
    if not raw:
        return ""
    if "open.spotify.com" in raw or raw.startswith("spotify:playlist:"):
        return "Spotify"
    if "music.youtube.com" in raw or "youtube.com" in raw or "youtu.be" in raw:
        return "YouTube Music"
    if "music.apple.com" in raw:
        return "Apple Music"
    return ""


def track_to_manifest_dict(track: Track | dict[str, Any], default_platform: str = "") -> dict[str, Any]:
    """Serializa una pista a diccionario JSON de manifiesto (sin ``source_path``)."""
    if isinstance(track, dict):
        title = str(track.get("title") or track.get("name") or "")
        artist = str(track.get("artist") or "")
        album = str(track.get("album") or "")
        duration_ms = int(track.get("duration_ms") or 0)
        duration = str(track.get("duration") or "") or _format_duration_ms(duration_ms)
        return {
            "id": str(track.get("id") or ""),
            "title": title,
            "artist": artist,
            "album": album,
            "duration": duration,
            "duration_ms": duration_ms,
            "img_url": str(track.get("img_url") or ""),
            "platform": str(track.get("platform") or default_platform or ""),
            "isrc": str(track.get("isrc") or ""),
            "source_url": str(track.get("source_url") or ""),
            "is_explicit": bool(track.get("is_explicit", False)),
            "genre": str(track.get("genre") or ""),
            "album_artist": str(track.get("album_artist") or ""),
            "track_number": int(track.get("track_number") or 0),
            "release_date": str(track.get("release_date") or ""),
        }

    duration_ms = int(getattr(track, "duration_ms", 0) or 0)
    duration = str(getattr(track, "duration", "") or "") or _format_duration_ms(duration_ms)
    return {
        "id": str(getattr(track, "id", "") or ""),
        "title": str(getattr(track, "name", "") or ""),
        "artist": str(getattr(track, "artist", "") or ""),
        "album": str(getattr(track, "album", "") or ""),
        "duration": duration,
        "duration_ms": duration_ms,
        "img_url": str(getattr(track, "img_url", "") or ""),
        "platform": str(getattr(track, "platform", "") or default_platform or ""),
        "isrc": str(getattr(track, "isrc", "") or ""),
        "source_url": str(getattr(track, "source_url", "") or ""),
        "is_explicit": bool(getattr(track, "is_explicit", False)),
        "genre": str(getattr(track, "genre", "") or ""),
        "album_artist": str(getattr(track, "album_artist", "") or ""),
        "track_number": int(getattr(track, "track_number", 0) or 0),
        "release_date": str(getattr(track, "release_date", "") or ""),
    }


def track_from_manifest_dict(data: dict[str, Any], default_platform: str = "") -> Track:
    """Reconstruye un ``Track`` desde una entrada del manifiesto (sin archivo en disco)."""
    duration_ms = 0
    try:
        duration_ms = max(0, int(data.get("duration_ms") or 0))
    except (TypeError, ValueError):
        duration_ms = 0
    duration = str(data.get("duration") or "").strip() or _format_duration_ms(duration_ms)
    isrc_raw = str(data.get("isrc") or "").strip()
    track_number = 0
    try:
        track_number = max(0, int(data.get("track_number") or 0))
    except (TypeError, ValueError):
        track_number = 0
    raw_sp = str(data.get("source_path") or "").strip()
    resolved_sp = raw_sp if (raw_sp and os.path.isfile(raw_sp)) else ""

    return Track(
        id=str(data.get("id") or ""),
        name=str(data.get("title") or data.get("name") or ""),
        artist=str(data.get("artist") or ""),
        album=str(data.get("album") or ""),
        duration=duration,
        img_url=str(data.get("img_url") or ""),
        platform=str(data.get("platform") or default_platform or ""),
        duration_ms=duration_ms,
        is_explicit=bool(data.get("is_explicit", False)),
        isrc=isrc_raw or None,
        source_path=resolved_sp,
        source_url=str(data.get("source_url") or ""),
        genre=str(data.get("genre") or ""),
        album_artist=str(data.get("album_artist") or ""),
        track_number=track_number,
        release_date=str(data.get("release_date") or ""),
    )


@dataclass
class LocalPlaylistManifest:
    """Manifiesto local de una playlist importada sin descargar audio."""

    id: str
    name: str
    platform: str = ""
    owner: str = ""
    description: str = ""
    img_url: str = ""
    cover_urls: list[str] = field(default_factory=list)
    cover_files: list[str] = field(default_factory=list)
    external_url: str = ""
    tracks: list[Track] = field(default_factory=list)
    created_at: str = ""
    manifest_id: str = ""
    path: str = ""
    linked_account: str = ""
    linked_digest: str = ""
    _revision: str | None = field(default=None, init=False, repr=False, compare=False)

    def resolved_cover_sources(self, manifests_dir: Path | str | None = None) -> list[str]:
        """Resuelve portadas locales en disco y cae a URLs remotas si faltan."""
        base = (
            Path(self.path).parent.resolve()
            if self.path
            else get_local_manifests_dir(manifests_dir).resolve()
        )
        local_sources: list[str] = []
        seen: set[str] = set()
        for rel in self.cover_files:
            rel_str = str(rel or "").strip()
            if not rel_str or Path(rel_str).is_absolute():
                continue
            try:
                candidate = (base / rel_str).resolve()
                candidate.relative_to(base)
            except (OSError, ValueError):
                continue
            if candidate.is_file():
                resolved = str(candidate)
                if resolved not in seen:
                    seen.add(resolved)
                    local_sources.append(resolved)
        if local_sources:
            return local_sources
        remote = [str(u) for u in self.cover_urls if str(u or "").strip()]
        if not remote and self.img_url:
            remote = [str(self.img_url)]
        return remote

    def to_dict(self) -> dict[str, Any]:
        covers = [str(u) for u in self.cover_urls if u]
        cover_files = [str(f) for f in self.cover_files if f]
        primary_img = self.img_url or (covers[0] if covers else "")
        if primary_img and not covers:
            covers = [primary_img]
        return {
            "version": MANIFEST_VERSION,
            "manifest_id": self.manifest_id or manifest_key(self.platform, self.id, self.name),
            "platform": self.platform,
            "id": self.id,
            "name": self.name,
            "owner": self.owner,
            "description": self.description,
            "img_url": primary_img,
            "cover_urls": covers,
            "cover_files": cover_files,
            "external_url": self.external_url,
            "created_at": self.created_at,
            "linked_account": self.linked_account,
            "linked_digest": self.linked_digest,
            "count": len(self.tracks),
            "tracks": [track_to_manifest_dict(t, self.platform) for t in self.tracks],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], *, path: str = "") -> "LocalPlaylistManifest":
        platform = str(data.get("platform") or "")
        playlist_id = str(data.get("id") or "")
        name = str(data.get("name") or "Playlist")
        raw_covers = data.get("cover_urls")
        covers = [str(u) for u in raw_covers if u] if isinstance(raw_covers, list) else []
        raw_cover_files = data.get("cover_files")
        cover_files = (
            [str(f).strip() for f in raw_cover_files if isinstance(f, str) and f.strip()]
            if isinstance(raw_cover_files, list)
            else []
        )
        img_url = str(data.get("img_url") or "") or (covers[0] if covers else "")
        if img_url and not covers:
            covers = [img_url]

        raw_tracks = data.get("tracks")
        tracks: list[Track] = []
        if isinstance(raw_tracks, list):
            for entry in raw_tracks:
                if isinstance(entry, dict):
                    tracks.append(track_from_manifest_dict(entry, default_platform=platform))

        manifest_id = str(data.get("manifest_id") or "") or (
            Path(path).stem if path else manifest_key(platform, playlist_id, name)
        )
        return cls(
            id=playlist_id,
            name=name,
            platform=platform,
            owner=str(data.get("owner") or ""),
            description=str(data.get("description") or ""),
            img_url=img_url,
            cover_urls=covers,
            cover_files=cover_files,
            external_url=str(data.get("external_url") or ""),
            tracks=tracks,
            created_at=str(data.get("created_at") or ""),
            manifest_id=manifest_id,
            linked_account=str(data.get("linked_account") or ""),
            linked_digest=str(data.get("linked_digest") or ""),
            path=path,
        )


def _resolve_target_path(
    identifier: str | Path,
    *,
    manifests_dir: Path | str | None = None,
) -> Optional[Path]:
    """Resuelve un ``manifest_id`` o ruta JSON dentro de ``manifests_dir`` de forma segura."""
    base = get_local_manifests_dir(manifests_dir).resolve()
    raw = str(identifier or "").strip()
    if not raw:
        return None

    candidate_path = Path(raw)
    if candidate_path.suffix.lower() == ".json" and (
        candidate_path.is_absolute() or os.sep in raw or (os.altsep and os.altsep in raw)
    ):
        try:
            resolved = candidate_path.resolve()
        except OSError:
            return None
        try:
            resolved.relative_to(base)
        except ValueError:
            return None
        return resolved

    stem = raw[:-5] if raw.lower().endswith(".json") else raw
    if not stem or "/" in stem or "\\" in stem or ".." in stem:
        return None
    safe_stem = _SAFE_KEY_RE.sub("_", stem).strip("._")
    if not safe_stem or safe_stem != stem:
        return None
    return base / f"{safe_stem}.json"


@contextmanager
def _manifest_write_lock(target: Path):
    """Serializa los cambios cooperativos, incluso entre la app y el proceso CLI."""
    with target.with_suffix(".json.lock").open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield
        # El cierre suelta el bloqueo. El archivo permanece para fijar su identidad.


def _write_manifest_json(target: Path, payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    fd, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.stem}.", suffix=".tmp")
    tmp = Path(name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, target)
    finally:
        tmp.unlink(missing_ok=True)
    return hashlib.sha256(raw).hexdigest()


def _read_manifest(target: Path) -> tuple[LocalPlaylistManifest | None, dict]:
    try:
        raw = target.read_bytes()
        data = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None, {}
    if not isinstance(data, dict) or not isinstance(data.get("tracks"), list):
        return None, {}
    manifest = LocalPlaylistManifest.from_dict(data, path=str(target))
    manifest._revision = hashlib.sha256(raw).hexdigest()
    return manifest, data


def save_local_manifest(
    manifest: LocalPlaylistManifest | None = None,
    *,
    platform: str = "",
    playlist_id: str = "",
    name: str = "",
    owner: str = "",
    description: str = "",
    img_url: str = "",
    cover_urls: Iterable[str] | None = None,
    cover_files: Iterable[str] | None = None,
    external_url: str = "",
    tracks: Iterable[Track | dict[str, Any]] = (),
    create_only: bool = False,
    linked_account: str = "",
    created_at: str = "",
    manifest_id: str = "",
    manifests_dir: Path | str | None = None,
) -> LocalPlaylistManifest:
    """Guarda un manifiesto local de forma atómica sin descargar audio."""
    if manifest is None:
        norm_id = normalize_playlist_id(platform, playlist_id) if platform else str(playlist_id or "").strip()
        resolved_tracks = [
            t if isinstance(t, Track) else track_from_manifest_dict(t, default_platform=platform)
            for t in tracks
        ]
        covers = [str(u) for u in (cover_urls or ()) if u]
        if not covers and not img_url:
            seen_covers: set[str] = set()
            for tr in resolved_tracks:
                if tr.img_url and tr.img_url not in seen_covers:
                    seen_covers.add(tr.img_url)
                    covers.append(tr.img_url)
                    if len(covers) >= 4:
                        break
        primary_img = img_url or (covers[0] if covers else "")
        if primary_img and not covers:
            covers = [primary_img]
        resolved_cover_files = [str(f).strip() for f in (cover_files or ()) if str(f or "").strip()]
        ext_url = external_url or (playlist_url(platform, norm_id) if platform and norm_id else "")
        ts = created_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        key = manifest_id or manifest_key(platform, norm_id, name)
        manifest = LocalPlaylistManifest(
            id=norm_id,
            name=name or "Playlist importada",
            platform=platform,
            owner=owner,
            description=description,
            img_url=primary_img,
            cover_urls=covers,
            cover_files=resolved_cover_files,
            external_url=ext_url,
            tracks=resolved_tracks,
            created_at=ts,
            manifest_id=key,
            linked_account=linked_account,
            linked_digest=_track_digest(resolved_tracks, platform) if linked_account else "",
        )
    else:
        if cover_files is not None:
            manifest.cover_files = [str(f).strip() for f in cover_files if str(f or "").strip()]
        if not manifest.created_at:
            manifest.created_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if not manifest.manifest_id:
            manifest.manifest_id = manifest_key(manifest.platform, manifest.id, manifest.name)
        if not manifest.external_url and manifest.platform and manifest.id:
            manifest.external_url = playlist_url(manifest.platform, manifest.id)
        if not manifest.img_url and manifest.cover_urls:
            manifest.img_url = manifest.cover_urls[0]
        elif manifest.img_url and not manifest.cover_urls:
            manifest.cover_urls = [manifest.img_url]

    base = get_local_manifests_dir(manifests_dir)
    base.mkdir(parents=True, exist_ok=True)
    target = _resolve_target_path(manifest.manifest_id, manifests_dir=base)
    if target is None:
        safe_id = manifest_key(manifest.platform, manifest.id, manifest.name)
        manifest.manifest_id = safe_id
        target = base / f"{safe_id}.json"

    with _manifest_write_lock(target):
        if create_only and target.exists():
            raise ManifestConflictError("Playlist already exists")
        current, raw = _read_manifest(target)
        if manifest._revision is not None and (current is None or current._revision != manifest._revision):
            raise ManifestConflictError("El manifiesto cambió. Vuelve a abrirlo para editar.")
        manifest.path = str(target)
        manifest._revision = _write_manifest_json(target, {**raw, **manifest.to_dict()})
    return manifest


def load_local_manifest(
    identifier: str | Path,
    *,
    manifests_dir: Path | str | None = None,
) -> Optional[LocalPlaylistManifest]:
    """Carga un manifiesto local por ``manifest_id`` o ruta JSON; ``None`` si falta o está corrupto."""
    target = _resolve_target_path(identifier, manifests_dir=manifests_dir)
    if target is None or not target.is_file():
        return None
    return _read_manifest(target)[0]


def mutate_local_manifest(
    identifier: str | Path,
    mutation: Callable[[LocalPlaylistManifest], bool],
    *,
    manifests_dir: Path | str | None = None,
    preserve_paths: bool = False,
) -> tuple[LocalPlaylistManifest | None, bool]:
    """Aplica un cambio breve sobre la revisión actual sin recrear un manifiesto eliminado."""
    target = _resolve_target_path(identifier, manifests_dir=manifests_dir)
    if target is None or not target.parent.is_dir():
        return None, False
    with _manifest_write_lock(target):
        manifest, raw = _read_manifest(target)
        if manifest is None:
            return None, False
        if preserve_paths and any(isinstance(row, dict) and row.get("source_path") for row in raw["tracks"]):
            return manifest, False
        # Cambios que solo añaden pistas preservan exactamente las entradas previas.
        previous_tracks = manifest.to_dict()["tracks"]
        if not mutation(manifest):
            return manifest, False
        payload = manifest.to_dict()
        prefix = len(previous_tracks)
        if prefix == len(raw["tracks"]) and payload["tracks"][:prefix] == previous_tracks:
            payload["tracks"][:prefix] = raw["tracks"]
        else:
            # Preservar source_path de pistas sobrevivientes cuando se reordena o elimina.
            for row, tr in zip(payload["tracks"], manifest.tracks):
                sp = str(getattr(tr, "source_path", "") or "").strip()
                if sp and "source_path" not in row:
                    row["source_path"] = sp
        manifest._revision = _write_manifest_json(target, {**raw, **payload})
        return manifest, True


def _track_digest(tracks, platform):
    rows = [track_to_manifest_dict(track, platform) for track in tracks]
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def refresh_linked_manifest(platform, playlist_id, account, tracks, *, manifests_dir=None) -> bool:
    """Actualiza solo una copia intacta de la misma cuenta, bajo el bloqueo del manifiesto."""
    if not account or not playlist_id:
        return False
    key = manifest_key(platform, playlist_id)
    target = _resolve_target_path(key, manifests_dir=manifests_dir)
    if not target or not target.is_file():
        return False

    def refresh(manifest):
        if (manifest.platform != platform or manifest.linked_account != account
                or manifest.id != normalize_playlist_id(platform, playlist_id)
                or manifest.linked_digest != _track_digest(manifest.tracks, platform)):
            return False
        digest = _track_digest(tracks, platform)
        if digest == manifest.linked_digest:
            return False
        manifest.tracks = list(tracks)
        manifest.linked_digest = digest
        return True

    return mutate_local_manifest(key, refresh, manifests_dir=manifests_dir, preserve_paths=True)[1]


def list_local_manifests(
    *,
    manifests_dir: Path | str | None = None,
) -> list[LocalPlaylistManifest]:
    """Lista los manifiestos locales válidos ordenados del más reciente al más antiguo."""
    base = get_local_manifests_dir(manifests_dir)
    if not base.is_dir():
        return []
    items: list[LocalPlaylistManifest] = []
    try:
        files = sorted(base.iterdir())
    except OSError:
        return []
    for entry in files:
        if entry.suffix.lower() != ".json" or not entry.is_file():
            continue
        manifest = load_local_manifest(entry, manifests_dir=base)
        if manifest is not None:
            items.append(manifest)
    items.sort(key=lambda m: m.name.lower())
    items.sort(key=lambda m: m.created_at or "", reverse=True)
    return items


def _cleanup_manifest_covers(target: Path, data: Any) -> None:
    """Elimina las portadas cacheadas asociadas a ``target`` dentro de ``covers/``."""
    base = target.parent.resolve()
    covers_dir = (base / "covers").resolve()
    if not covers_dir.is_dir():
        return

    candidates: list[Path] = []
    if isinstance(data, dict) and isinstance(data.get("cover_files"), list):
        for rel in data["cover_files"]:
            rel_str = str(rel or "").strip()
            if not rel_str or Path(rel_str).is_absolute():
                continue
            candidates.append(base / rel_str)
    candidates.extend(covers_dir.glob(f"{target.stem}_*"))

    for raw_cand in candidates:
        try:
            cand = raw_cand.resolve()
            cand.relative_to(covers_dir)
        except (OSError, ValueError):
            continue
        if cand != covers_dir and cand.is_file():
            try:
                cand.unlink(missing_ok=True)
            except OSError:
                pass

    try:
        if not any(covers_dir.iterdir()):
            covers_dir.rmdir()
    except OSError:
        pass


def remove_local_manifest(
    identifier: str | Path,
    *,
    manifests_dir: Path | str | None = None,
) -> bool:
    """Elimina el archivo JSON de un manifiesto local y sus portadas cacheadas."""
    target = _resolve_target_path(identifier, manifests_dir=manifests_dir)
    if target is None or not target.is_file():
        return False
    try:
        with _manifest_write_lock(target):
            _, data = _read_manifest(target)
            target.unlink()
            _cleanup_manifest_covers(target, data)
    except OSError:
        return False
    return True


def update_manifest_track_paths(
    identifier: str | Path,
    tracks: Iterable[Track],
    *,
    manifests_dir: Path | str | None = None,
) -> bool:
    """Asocia rutas locales descargadas a las pistas correspondientes del manifiesto."""
    target = _resolve_target_path(identifier, manifests_dir=manifests_dir)
    if target is None or not target.is_file():
        return False

    by_id: dict[str, str] = {}
    by_pair: dict[tuple[str, str], str] = {}
    for tr in tracks:
        sp = str(getattr(tr, "source_path", "") or "").strip()
        if not sp or not os.path.isfile(sp):
            continue
        tid = str(getattr(tr, "id", "") or "").strip()
        if tid:
            by_id[tid] = sp
        pair = (
            str(getattr(tr, "name", "") or "").strip().lower(),
            str(getattr(tr, "artist", "") or "").strip().lower(),
        )
        if pair[0]:
            by_pair[pair] = sp

    if not by_id and not by_pair:
        return False

    with _manifest_write_lock(target):
        manifest, data = _read_manifest(target)
        if manifest is None:
            return False
        changed = False
        for entry in data["tracks"]:
            if not isinstance(entry, dict):
                continue
            eid = str(entry.get("id") or "").strip()
            epair = (
                str(entry.get("title") or entry.get("name") or "").strip().lower(),
                str(entry.get("artist") or "").strip().lower(),
            )
            new_sp = by_id.get(eid) or by_pair.get(epair)
            if new_sp and entry.get("source_path") != new_sp:
                entry["source_path"] = new_sp
                changed = True

        if changed:
            _write_manifest_json(target, data)
    return changed


def fill_manifest_covers(
    identifier: str | Path,
    found: dict[str, tuple[str, str, str]],
    *,
    manifests_dir: Path | str | None = None,
) -> Optional[bool]:
    """Rellena las portadas que faltan con ``{track_id: (título, artista, url)}``.

    Relee bajo bloqueo y toca solo ``img_url`` de entradas que siguen sin
    portada y sin cambios de título/artista. Devuelve ``None`` si el manifiesto
    ya no existe (nunca se recrea) y ``True`` si cambió la portada de la tarjeta.
    """
    target = _resolve_target_path(identifier, manifests_dir=manifests_dir)
    if target is None or not target.is_file():
        return None
    with _manifest_write_lock(target):
        manifest, data = _read_manifest(target)
        if manifest is None:
            return None
        entries = [entry for entry in data["tracks"] if isinstance(entry, dict)]
        changed = False
        for entry in entries:
            match = found.get(str(entry.get("id") or ""))
            if not match or entry.get("img_url"):
                continue
            title, artist, url = match
            if (str(entry.get("title") or entry.get("name") or "") != title
                    or str(entry.get("artist") or "") != artist):
                continue
            entry["img_url"] = url
            changed = True
        if not changed:
            return False
        card_changed = False
        if not data.get("cover_files"):
            available = list(dict.fromkeys(
                str(entry["img_url"]) for entry in entries if entry.get("img_url")
            ))
            current = [str(u) for u in data.get("cover_urls") or [] if u]
            primary = str(data.get("img_url") or "")
            # Solo se amplía un mosaico derivado de las pistas; una portada propia se respeta.
            if all(url in available for url in (*current, primary) if url):
                covers = list(dict.fromkeys([*current, *available]))[:4]
                card_changed = covers != current
                data["cover_urls"] = covers
                data["img_url"] = primary or covers[0]
        _write_manifest_json(target, data)
    return card_changed


_SYNC_REMASTER_SEG_RE = re.compile(
    r"^(?:(?:\d{4}\s+)?remaster(?:ed|izad[oa])?(?:\s+\d{4})?|"
    r"(?:feat\.?|ft\.?|featuring|with)\b.*)$",
    re.IGNORECASE,
)
_SYNC_FEAT_TAIL_RE = re.compile(r"\s+(?:feat\.?|ft\.?|featuring)\s+.+$", re.IGNORECASE)


def _normalize_sync_title(raw_title: str) -> str:
    """Normaliza el título para sincronización incremental sin perder versiones.

    Elimina únicamente etiquetas de remasterización/año y créditos ``feat./ft./with``.
    Conserva ``Demo``, ``Radio Edit``, ``Clean``, ``Explicit``, ``Live``, ``Remix``,
    ``Acoustic`` e ``Instrumental`` para no fusionar grabaciones distintas.
    """
    raw = str(raw_title or "").strip()
    if not raw:
        return ""
    parts = re.split(r"[\[\]()]|\s+[-–—]\s+", raw)
    kept = [parts[0].strip()] if parts else []
    for seg in parts[1:]:
        cleaned = seg.strip()
        if cleaned and not _SYNC_REMASTER_SEG_RE.match(cleaned):
            kept.append(cleaned)
    joined = " ".join(p for p in kept if p).strip()
    joined = _SYNC_FEAT_TAIL_RE.sub("", joined).strip()
    return " ".join((joined or raw).casefold().split())


def _normalize_sync_artist(raw_title: str, raw_artist: str) -> str:
    artist = str(raw_artist or "").strip()
    if not artist:
        return ""
    _, clean_a = clean_metadata(str(raw_title or ""), artist)
    primary = (clean_a or artist).split(",")[0].strip()
    return " ".join(primary.casefold().split())


def _normalize_sync_album(raw_album: str) -> str:
    return " ".join(str(raw_album or "").casefold().split())


def tracks_match(
    existing: Track,
    incoming: Track,
    *,
    default_platform: str = "",
    match_fuzzy: bool = False,
) -> bool:
    """Indica si ``incoming`` representa la misma grabación que ``existing``.

    Reglas:
    - ID exacto de la misma plataforma -> coinciden.
    - Si ambas tienen ISRC válido: solo coinciden si el ISRC es igual (si
      difieren, siempre son distintas aunque coincidan artista y título).
    - Con ``match_fuzzy=False`` (añadir a mano): solo compara ID o ISRC (y
      título/artista/álbum exactos únicamente cuando ninguna tiene ID ni ISRC).
    - Con ``match_fuzzy=True`` (sincronización incremental): cuando falta ISRC
      en alguna pista, compara ``(artista_principal, título_sin_remaster)``,
      exigiendo álbum igual si ambas traen álbum y duración dentro de ±5 s.
    """
    plat_a = str(getattr(existing, "platform", "") or default_platform or "").strip().lower()
    plat_b = str(getattr(incoming, "platform", "") or default_platform or "").strip().lower()
    id_a = str(getattr(existing, "id", "") or "").strip()
    id_b = str(getattr(incoming, "id", "") or "").strip()
    if id_a and id_b and plat_a == plat_b and id_a == id_b:
        return True

    isrc_a = normalize_isrc(getattr(existing, "isrc", ""))
    isrc_b = normalize_isrc(getattr(incoming, "isrc", ""))
    if isrc_a and isrc_b:
        return isrc_a == isrc_b

    if not match_fuzzy:
        if id_a or id_b or isrc_a or isrc_b:
            return False
        name_a = " ".join(str(getattr(existing, "name", "") or "").casefold().split())
        name_b = " ".join(str(getattr(incoming, "name", "") or "").casefold().split())
        art_a = " ".join(str(getattr(existing, "artist", "") or "").casefold().split())
        art_b = " ".join(str(getattr(incoming, "artist", "") or "").casefold().split())
        alb_a = _normalize_sync_album(getattr(existing, "album", ""))
        alb_b = _normalize_sync_album(getattr(incoming, "album", ""))
        return bool(name_a) and name_a == name_b and art_a == art_b and alb_a == alb_b

    title_a = _normalize_sync_title(getattr(existing, "name", ""))
    title_b = _normalize_sync_title(getattr(incoming, "name", ""))
    if not title_a or title_a != title_b:
        return False
    artist_a = _normalize_sync_artist(getattr(existing, "name", ""), getattr(existing, "artist", ""))
    artist_b = _normalize_sync_artist(getattr(incoming, "name", ""), getattr(incoming, "artist", ""))
    if artist_a != artist_b:
        return False
    alb_a = _normalize_sync_album(getattr(existing, "album", ""))
    alb_b = _normalize_sync_album(getattr(incoming, "album", ""))
    if alb_a and alb_b and alb_a != alb_b:
        return False
    dur_a = int(getattr(existing, "duration_ms", 0) or 0)
    dur_b = int(getattr(incoming, "duration_ms", 0) or 0)
    if dur_a > 0 and dur_b > 0 and abs(dur_a - dur_b) > 5000:
        return False
    return True


def count_new_tracks(
    before_tracks: Iterable[Track],
    after_tracks: Iterable[Track],
    *,
    default_platform: str = "",
    match_fuzzy: bool = True,
) -> int:
    """Cuenta cuántas pistas en ``after_tracks`` no existían en ``before_tracks``."""
    base = list(before_tracks)
    seen_ids: set[tuple[str, str]] = set()
    seen_isrcs: set[str] = set()
    buckets: dict[tuple[str, str], list[Track]] = {}

    for tr in base:
        plat = str(getattr(tr, "platform", "") or default_platform or "").strip().lower()
        tid = str(getattr(tr, "id", "") or "").strip()
        if tid:
            seen_ids.add((plat, tid))
        isrc = normalize_isrc(getattr(tr, "isrc", ""))
        if isrc:
            seen_isrcs.add(isrc)
        bkey = (
            _normalize_sync_artist(getattr(tr, "name", ""), getattr(tr, "artist", "")),
            _normalize_sync_title(getattr(tr, "name", "")),
        )
        if bkey[1]:
            buckets.setdefault(bkey, []).append(tr)

    added = 0
    for tr in after_tracks:
        plat = str(getattr(tr, "platform", "") or default_platform or "").strip().lower()
        tid = str(getattr(tr, "id", "") or "").strip()
        isrc = normalize_isrc(getattr(tr, "isrc", ""))
        if tid and (plat, tid) in seen_ids:
            continue
        if isrc and isrc in seen_isrcs:
            continue
        bkey = (
            _normalize_sync_artist(getattr(tr, "name", ""), getattr(tr, "artist", "")),
            _normalize_sync_title(getattr(tr, "name", "")),
        )
        candidates = buckets.get(bkey, ())
        if any(
            tracks_match(ex, tr, default_platform=default_platform, match_fuzzy=match_fuzzy)
            for ex in candidates
        ):
            continue
        added += 1
        if tid:
            seen_ids.add((plat, tid))
        if isrc:
            seen_isrcs.add(isrc)
        if bkey[1]:
            buckets.setdefault(bkey, []).append(tr)
    return added


def append_tracks_to_manifest(
    identifier: str | Path,
    tracks: Iterable[Track],
    *,
    manifests_dir: Path | str | None = None,
    match_fuzzy: bool = False,
) -> tuple[Optional[LocalPlaylistManifest], int]:
    """Añade ``tracks`` a un manifiesto local existente evitando duplicados.

    Con ``match_fuzzy=False`` (añadir a mano) solo deduplica por ID o ISRC.
    Con ``match_fuzzy=True`` (sincronización incremental) añade respaldo por
    artista + título sin remaster, respetando ISRC distintos y álbum distinto.
    Devuelve ``(manifest_actualizado, cantidad_añadida)``.
    """
    added = 0
    entries = tuple(tracks)

    def append(manifest: LocalPlaylistManifest) -> bool:
        nonlocal added
        seen_ids: set[tuple[str, str]] = set()
        seen_isrcs: set[str] = set()
        buckets: dict[tuple[str, str], list[Track]] = {}

        def _index_track(tr: Track) -> None:
            plat = str(getattr(tr, "platform", "") or manifest.platform or "").strip().lower()
            tid = str(getattr(tr, "id", "") or "").strip()
            if tid:
                seen_ids.add((plat, tid))
            isrc = normalize_isrc(getattr(tr, "isrc", ""))
            if isrc:
                seen_isrcs.add(isrc)
            bkey = (
                _normalize_sync_artist(getattr(tr, "name", ""), getattr(tr, "artist", ""))
                if match_fuzzy
                else " ".join(str(getattr(tr, "artist", "") or "").casefold().split()),
                _normalize_sync_title(getattr(tr, "name", ""))
                if match_fuzzy
                else " ".join(str(getattr(tr, "name", "") or "").casefold().split()),
            )
            if bkey[1]:
                buckets.setdefault(bkey, []).append(tr)

        for existing in manifest.tracks:
            _index_track(existing)

        for tr in entries:
            plat = str(getattr(tr, "platform", "") or manifest.platform or "").strip().lower()
            tid = str(getattr(tr, "id", "") or "").strip()
            isrc = normalize_isrc(getattr(tr, "isrc", ""))
            if tid and (plat, tid) in seen_ids:
                continue
            if isrc and isrc in seen_isrcs:
                continue
            bkey = (
                _normalize_sync_artist(getattr(tr, "name", ""), getattr(tr, "artist", ""))
                if match_fuzzy
                else " ".join(str(getattr(tr, "artist", "") or "").casefold().split()),
                _normalize_sync_title(getattr(tr, "name", ""))
                if match_fuzzy
                else " ".join(str(getattr(tr, "name", "") or "").casefold().split()),
            )
            candidates = buckets.get(bkey, ())
            if any(
                tracks_match(ex, tr, default_platform=manifest.platform, match_fuzzy=match_fuzzy)
                for ex in candidates
            ):
                continue
            _index_track(tr)
            manifest.tracks.append(tr)
            if tr.img_url and tr.img_url not in manifest.cover_urls and len(manifest.cover_urls) < 4:
                manifest.cover_urls.append(tr.img_url)
            added += 1
        if not manifest.img_url and manifest.cover_urls:
            manifest.img_url = manifest.cover_urls[0]
        return added > 0

    manifest, _ = mutate_local_manifest(identifier, append, manifests_dir=manifests_dir)
    return manifest, added


def remove_track_from_manifest(
    identifier: str | Path,
    *,
    index: int | None = None,
    track_id: str | None = None,
    manifests_dir: Path | str | None = None,
) -> tuple[Optional[LocalPlaylistManifest], bool]:
    """Quita una pista de un manifiesto local editable por índice o ``track_id``.

    Si se indican ambos y ``index`` apunta a otra pista distinta de ``track_id``,
    busca primero por ``track_id`` para evitar borrar la entrada equivocada tras
    una edición concurrente.
    """
    tid = str(track_id or "").strip()

    def _remove(manifest: LocalPlaylistManifest) -> bool:
        tracks = manifest.tracks
        if index is not None and 0 <= index < len(tracks):
            if not tid or str(tracks[index].id or "").strip() == tid:
                tracks.pop(index)
                return True
        if tid:
            for pos, tr in enumerate(tracks):
                if str(tr.id or "").strip() == tid:
                    tracks.pop(pos)
                    return True
        return False

    return mutate_local_manifest(identifier, _remove, manifests_dir=manifests_dir)


def clear_source_paths_in_manifests(
    paths: Iterable[str | Path],
    *,
    manifests_dir: Path | str | None = None,
) -> int:
    """Limpia ``source_path`` en manifiestos locales que apunten a archivos borrados."""
    targets: set[str] = set()
    for raw in paths:
        if not raw:
            continue
        raw_str = os.fspath(raw)
        targets.add(os.path.normcase(os.path.abspath(raw_str)))
        try:
            targets.add(os.path.normcase(os.path.realpath(raw_str)))
        except OSError:
            pass
    if not targets:
        return 0

    base = get_local_manifests_dir(manifests_dir)
    if not base.is_dir():
        return 0
    try:
        files = sorted(base.iterdir())
    except OSError:
        return 0

    cleared = 0
    for entry_path in files:
        if entry_path.suffix.lower() != ".json" or not entry_path.is_file():
            continue
        try:
            with _manifest_write_lock(entry_path):
                manifest, data = _read_manifest(entry_path)
                if manifest is None:
                    continue
                changed = False
                for row in data.get("tracks", ()):
                    if not isinstance(row, dict):
                        continue
                    sp = str(row.get("source_path") or "").strip()
                    if not sp:
                        continue
                    norm_abs = os.path.normcase(os.path.abspath(sp))
                    try:
                        norm_real = os.path.normcase(os.path.realpath(sp))
                    except OSError:
                        norm_real = norm_abs
                    if norm_abs in targets or norm_real in targets:
                        row.pop("source_path", None)
                        changed = True
                        cleared += 1
                if changed:
                    _write_manifest_json(entry_path, data)
        except OSError:
            continue
    return cleared
