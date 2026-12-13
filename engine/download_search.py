"""engine/download_search.py — Búsqueda de la coincidencia en YouTube para una pista.

Elige entre los mejores resultados de `ytsearch` por título, artista y duración,
descartando directos y videos demasiado largos. Síncrono: el caller lo despacha
a un hilo.
"""

from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import yt_dlp

from engine.download_cookies import _load_cookie_jar
from engine.download_paths import resolve_ffmpeg_path
from engine.match import _fuzzy_scores_triple, duration_to_seconds
from engine.normalizer import clean_metadata, core_title as _core_title
from core.config import (
    YOUTUBE_PLAYER_CLIENT,
    ARTIST_EXACT_MIN,
    YTDLP_STREAM_FORMAT_SELECTOR,
    YTDLP_STREAM_PLAYER_CLIENTS,
)


logger = logging.getLogger(__name__)

# Selector estricto de solo audio cuando falta FFmpeg para remuxear contenedores con vídeo (p. ej. itag 18).
_AUDIO_ONLY_STREAM_FORMAT_SELECTOR: str = (
    "ba[ext=m4a][protocol^=http][protocol!=http_dash_segments]/"
    "ba[ext=webm][protocol^=http][protocol!=http_dash_segments]/"
    "ba[protocol^=http][protocol!=http_dash_segments]/"
    "bestaudio"
)

_STREAM_CACHE_TTL_S: float = 30 * 60.0
_STREAM_CACHE_MAX: int = 200
_STREAM_TMP_MAX: int = 16
_STREAM_CACHE_LOCK = threading.Lock()
_STREAM_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_STREAM_INFLIGHT: dict[str, threading.Event] = {}
# Índice de la estrategia de yt-dlp que resolvió la última vez, por contexto
# (anónimo/con cookies): empezar por ella evita pagar 10s+ de fallos en serie
# («not a bot»/formato no disponible) en cada pista nueva del mismo contexto.
_STREAM_STRATEGY_WINNER: dict[str, int] = {}


def _stream_temp_dir() -> Path:
    return Path(tempfile.gettempdir()) / "melomaniac_stream_cache"


def cleanup_stream_temp_cache() -> None:
    """Elimina los archivos temporales efímeros de streaming al cerrar la app."""
    tmp_dir = _stream_temp_dir()
    try:
        if tmp_dir.is_dir():
            shutil.rmtree(tmp_dir, ignore_errors=True)
    except Exception:
        pass


_ACTIVE_STREAM_FILES: set[str] = set()
_ACTIVE_STREAM_LOCK = threading.Lock()


def mark_active_stream_file(path: str | Path | None) -> None:
    """Protege la ruta de stream temporal en reproducción para que la poda no la borre."""
    with _ACTIVE_STREAM_LOCK:
        _ACTIVE_STREAM_FILES.clear()
        if path:
            try:
                _ACTIVE_STREAM_FILES.add(str(Path(path).resolve()))
            except OSError:
                _ACTIVE_STREAM_FILES.add(str(path))


def _prune_stream_temp_dir(tmp_dir: Path, *, protect: set[str] | None = None) -> None:
    try:
        with _ACTIVE_STREAM_LOCK:
            protected = set(_ACTIVE_STREAM_FILES)
        if protect:
            protected.update(protect)
        files = sorted(
            (
                p for p in tmp_dir.iterdir()
                if p.is_file() and not p.name.endswith(".tmp") and ".tmp." not in p.name
            ),
            key=lambda p: p.stat().st_mtime,
        )
        excess = len(files) - _STREAM_TMP_MAX
        removed = 0
        for old in files:
            if removed >= max(0, excess):
                break
            try:
                resolved = str(old.resolve())
            except OSError:
                resolved = str(old)
            if resolved in protected or str(old) in protected:
                continue
            try:
                old.unlink(missing_ok=True)
                removed += 1
            except OSError:
                pass
    except OSError:
        pass


def _remux_audio_only(stream_url: str, cache_key: str, *, timeout_s: int = 20) -> str:
    """Extrae solo la pista de audio sin recodificar (``-vn -c:a copy``) en caché efímero.

    Evita que GStreamer/audioplayers abra una ventana de video cuando YouTube
    solo ofrece contenedores con video (como ``itag=18``).
    """
    ffmpeg = resolve_ffmpeg_path() or shutil.which("ffmpeg")
    if not ffmpeg:
        return ""
    tmp_dir = _stream_temp_dir()
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    digest = hashlib.sha1(cache_key.encode("utf-8", errors="ignore")).hexdigest()[:16]
    dst = tmp_dir / f"{digest}.m4a"
    if dst.is_file() and dst.stat().st_size > 0:
        try:
            os.utime(dst, None)
        except OSError:
            pass
        return str(dst)
    part = tmp_dir / f"{digest}.{os.getpid()}.tmp.m4a"
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "timeout": max(10, int(timeout_s)),
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                stream_url,
                "-vn",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(part),
            ],
            **kwargs,
        )
        if proc.returncode == 0 and part.is_file() and part.stat().st_size > 0:
            os.replace(part, dst)
            _prune_stream_temp_dir(tmp_dir)
            return str(dst)
    except Exception:
        pass
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass
    return ""


def _needs_dash_remux() -> bool:
    """True en Windows, donde Media Foundation no reproduce .m4a locales con marca ``dash``."""
    return sys.platform == "win32"


def _is_dash_mp4_file(path: Path) -> bool:
    """Detecta un MP4/M4A fragmentado DASH (box ``ftyp`` con ``major_brand == b'dash'``)."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(16)
        return len(head) >= 12 and head[4:8] == b"ftyp" and head[8:12] == b"dash"
    except OSError:
        return False


def _remux_local_dash_audio(src_path: Path, dst_path: Path, *, timeout_s: int = 20) -> bool:
    """Remuxea un ``.m4a`` DASH local a M4A estándar (``-vn -c:a copy -movflags +faststart``)."""
    ffmpeg = resolve_ffmpeg_path() or shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    remux_tmp = dst_path.with_name(f"{dst_path.stem}.{os.getpid()}.remux.m4a")
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "timeout": max(10, int(timeout_s)),
    }
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        proc = subprocess.run(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(src_path),
                "-vn",
                "-c:a",
                "copy",
                "-movflags",
                "+faststart",
                str(remux_tmp),
            ],
            **kwargs,
        )
        if proc.returncode == 0 and remux_tmp.is_file() and remux_tmp.stat().st_size > 0:
            os.replace(remux_tmp, dst_path)
            return True
    except Exception:
        pass
    try:
        remux_tmp.unlink(missing_ok=True)
    except OSError:
        pass
    return False


def _finalize_cached_audio(src_path: Path, dst_path: Path, *, timeout_s: int = 20) -> bool:
    """Promueve un archivo de audio cacheado, remuxeando DASH en Windows si hace falta."""
    needs_fix = (
        _needs_dash_remux()
        and dst_path.suffix.lower() in (".m4a", ".mp4")
        and _is_dash_mp4_file(src_path)
    )
    if needs_fix:
        ok = _remux_local_dash_audio(src_path, dst_path, timeout_s=timeout_s)
        if src_path != dst_path:
            try:
                src_path.unlink(missing_ok=True)
            except OSError:
                pass
        return ok
    if src_path != dst_path:
        os.replace(src_path, dst_path)
    return True


def _ensure_android_tls() -> str | bool:
    """Garantiza un bundle CA persistente antes de abrir transporte en Android."""
    from core.platform import android_tls_verify

    return android_tls_verify()


def _cache_audio_stream(
    watch_url: str,
    stream_url: str,
    ext: str,
    *,
    http_headers: dict[str, Any] | None = None,
    clients: list[str] | None = None,
    cookie_jar: Any = None,
    fmt_selector: str = YTDLP_STREAM_FORMAT_SELECTOR,
    timeout_s: int = 20,
) -> str:
    """Descarga un stream de audio puro de YouTube a caché efímero usando Range/yt-dlp.

    Evita el throttling de ~30 KB/s (y TimeoutException de 30 s en GStreamer/audioplayers)
    que ocurre cuando el reproductor abre la URL de ``googlevideo.com`` con GET plano sin Range.
    """
    host = (urlparse(stream_url).netloc or "").lower()
    if "googlevideo.com" not in host and "youtube.com" not in host:
        return ""
    safe_ext = re.sub(r"[^a-z0-9]", "", (ext or "m4a").lower()) or "m4a"
    tmp_dir = _stream_temp_dir()
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    digest = hashlib.sha1(watch_url.encode("utf-8", errors="ignore")).hexdigest()[:16]
    dst = tmp_dir / f"{digest}.{safe_ext}"
    if dst.is_file() and dst.stat().st_size > 0:
        if _finalize_cached_audio(dst, dst, timeout_s=timeout_s):
            try:
                os.utime(dst, None)
            except OSError:
                pass
            return str(dst)
        return ""

    part = tmp_dir / f"{digest}.{os.getpid()}.tmp.{safe_ext}"
    # 1. Descarga rápida por chunks con Range (~500 KB/s - 2 MB/s, cero subprocess)
    try:
        tls_verify = _ensure_android_tls()
        hdrs = {str(k): str(v) for k, v in (http_headers or {}).items() if v is not None}
        chunk_size = 512 * 1024
        start = 0
        ok = False
        with httpx.Client(
            follow_redirects=True,
            timeout=max(8.0, float(timeout_s)),
            verify=tls_verify,
        ) as client:
            with open(part, "wb") as fh:
                while True:
                    req_hdrs = {**hdrs, "Range": f"bytes={start}-{start + chunk_size - 1}"}
                    resp = client.get(stream_url, headers=req_hdrs)
                    if resp.status_code == 416 and start > 0:
                        ok = True
                        break
                    if resp.status_code not in (200, 206):
                        break
                    data = resp.content
                    if not data:
                        ok = start > 0
                        break
                    fh.write(data)
                    start += len(data)
                    if resp.status_code == 200 or len(data) < chunk_size:
                        ok = True
                        break
        if ok and part.is_file() and part.stat().st_size > 0:
            if _finalize_cached_audio(part, dst, timeout_s=timeout_s):
                _prune_stream_temp_dir(tmp_dir)
                return str(dst)
    except Exception:
        pass
    try:
        part.unlink(missing_ok=True)
    except OSError:
        pass

    # 2. Respaldo nativo de yt-dlp (~9 MiB/s) cuando googlevideo rechaza GET directo (403)
    try:
        out_prefix = tmp_dir / f"{digest}.{os.getpid()}.ydl"
        dl_opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noprogress": True,
            "noplaylist": True,
            "overwrites": True,
            "format": fmt_selector,
            "socket_timeout": timeout_s,
            "outtmpl": f"{out_prefix}.%(ext)s",
        }
        if clients:
            dl_opts["extractor_args"] = {"youtube": {"player_client": clients}}
        _ensure_android_tls()
        with yt_dlp.YoutubeDL(dl_opts) as ydl:
            if cookie_jar is not None:
                ydl.cookiejar = cookie_jar
            dl_info = ydl.extract_info(watch_url, download=True)
            dl_path = Path(ydl.prepare_filename(dl_info))
        if dl_path.is_file() and dl_path.stat().st_size > 0:
            real_ext = dl_path.suffix.lstrip(".").lower() or safe_ext
            final_dst = tmp_dir / f"{digest}.{real_ext}"
            if _finalize_cached_audio(dl_path, final_dst, timeout_s=timeout_s):
                _prune_stream_temp_dir(tmp_dir)
                return str(final_dst)
    except Exception:
        pass
    return ""


# Margen de duración aceptable frente a la pista original. Un video con
# diferencia mayor suele ser otra versión (live, remix, extended).
DURATION_MARGIN_S: int = 20
# Resultados que se piden por búsqueda. Con uno solo se aceptaba el primer
# hit de YouTube, que suele ser el vídeo oficial o un live.
SEARCH_RESULT_COUNT: int = 5
# Tope de duración: por encima de esto ya no es una canción.
MAX_VIDEO_DURATION_S: int = 20 * 60


# ──────────────────────────────────────────────────────────────────────
# Búsqueda de coincidencia
# ──────────────────────────────────────────────────────────────────────

def _youtube_video_id(track: Any) -> str:
    """Extrae el ID de video de ``source_url`` si la pista es de YouTube."""
    url = str(getattr(track, "source_url", "") or "")
    if "youtube.com/watch" in url or "youtu.be/" in url:
        match = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", url)
        if match:
            return match.group(1)
    return ""


def _search_query(track: Any) -> str:
    """Consulta de búsqueda ``artista título`` sin ruido de metadatos."""
    original_title = str(getattr(track, "name", "") or "")
    title, artist = clean_metadata(
        original_title,
        str(getattr(track, "artist", "") or ""),
    )
    if _recording_qualifiers(original_title):
        title = original_title
    query = f"{artist} {title}".strip()
    return query or str(getattr(track, "name", "") or "")


_TITLE_MATCH_MIN = 92


def _accept_result(
    track: Any,
    title: str,
    duration_s: int,
    artists: list[str] | None,
    *,
    is_ytmusic_song: bool = False,
) -> bool:
    """Exige la misma canción y grabación antes de reproducir o descargar."""
    original_title = str(getattr(track, "name", "") or "")
    original_artist = str(getattr(track, "artist", "") or "").strip()
    if not original_title or not title:
        return False
    raw_title = title
    prefix, sep, song = title.partition(" - ")
    if sep:
        if original_artist and _same_artist(original_artist, prefix):
            title = song
        else:
            _, p_score, _ = _fuzzy_scores_triple(original_title, "", prefix, "")
            _, s_score, _ = _fuzzy_scores_triple(original_title, "", song, "")
            if max(p_score, s_score) >= _TITLE_MATCH_MIN:
                title = prefix if p_score >= s_score else song
    _, title_score, _ = _fuzzy_scores_triple(
        _core_title(original_title), "", _core_title(title), ""
    )
    if title_score < _TITLE_MATCH_MIN or _recording_qualifiers(raw_title) != _recording_qualifiers(original_title):
        return False
    # None: el candidato ya fue validado y el extractor no declara artista.
    if artists is not None and original_artist and not any(
        _same_artist(original_artist, artist) for artist in [*artists, ", ".join(artists)]
    ):
        return False

    original_s = 0
    duration_ms = int(getattr(track, "duration_ms", 0) or 0)
    if duration_ms:
        original_s = duration_ms // 1000
    if original_s and duration_s:
        margin_s = DURATION_MARGIN_S
        if is_ytmusic_song and title_score >= 98 and duration_s >= 180:
            margin_s = max(DURATION_MARGIN_S, int(original_s * 0.20))
        if abs(original_s - duration_s) > margin_s:
            return False
    return True


_ARTIST_SPLIT_RE = re.compile(
    r"\s*(?:,|;|&|\bfeat\.?\b|\bft\.?\b|\band\b|\bx\b|/)\s*",
    re.IGNORECASE,
)
_ARTIST_SUFFIX_RE = re.compile(
    r"(?:\s+-\s+topic|\s*vevo|\s+official|\s+oficial)$",
    re.IGNORECASE,
)
_NEUTRAL_RECORDING_QUALIFIERS = frozenset({
    "album version",
    "original version",
    "original mix",
    "explicit",
    "explicit version",
    "clean",
    "clean version",
    "censored",
    "uncensored",
    "official audio",
    "audio",
    "audio oficial",
    # Packaging, no grabación distinta: Spotify añade «(Single Version)» y
    # YouTube publica la misma toma como vídeo oficial sin el sufijo. Tratarlos
    # como calificadores distintivos rechazaba canciones correctas enteras
    # (corpus 2026-12-12: «Billie Jean (Single Version)», «Hotline Bling»).
    "single version",
    "official video",
    "official music video",
})


def _artist_parts(raw: str) -> list[str]:
    cleaned = _ARTIST_SUFFIX_RE.sub("", str(raw or "").strip()).strip()
    if not cleaned:
        return []
    parts = [p.strip() for p in _ARTIST_SPLIT_RE.split(cleaned) if p.strip()]
    return parts or [cleaned]


def _artist_words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _same_artist(original: str, candidate: str) -> bool:
    artist = _ARTIST_SUFFIX_RE.sub("", candidate.strip()).strip()
    if not artist:
        return False
    if _fuzzy_scores_triple("", original, "", artist)[2] >= ARTIST_EXACT_MIN:
        return True

    orig_words = _artist_words(original)
    cand_words = _artist_words(artist)
    if not orig_words or not cand_words:
        return False
    # Canales sin espacios (p. ej. "ImagineDragons" vs "Imagine Dragons") o
    # separadores equivalentes ("Juan Luis Guerra & 4.40" vs "Juan Luis Guerra 4.40").
    if "".join(orig_words) == "".join(cand_words):
        return True
    # Colaboraciones: "A & B" vs "A, B", lista que contiene todos los originales,
    # o canal oficial del artista principal ("Hanumankind" para "Hanumankind & Kalmi").
    orig_parts_list = ["".join(_artist_words(p)) for p in _artist_parts(original) if _artist_words(p)]
    orig_parts = set(orig_parts_list)
    cand_parts = {"".join(_artist_words(p)) for p in _artist_parts(artist) if _artist_words(p)}
    if orig_parts and cand_parts:
        if orig_parts == cand_parts or orig_parts.issubset(cand_parts):
            return True
        if len(orig_parts_list) >= 2 and cand_parts.issubset(orig_parts) and orig_parts_list[0] in cand_parts:
            return True
    # Variante con sufijo de banda (p. ej. "Juan Luis Guerra" vs "Juan Luis Guerra 4.40").
    if len(orig_words) >= 2 and cand_words[: len(orig_words)] == orig_words:
        return True
    if len(cand_words) >= 2 and orig_words[: len(cand_words)] == cand_words:
        return True
    return False


# Marcadores de video en directo o de duración anómala. Un live no tiene
# duración fija y descargar sus horas de metraje es peor que no descargar.
_LIVE_MARKERS = ("is_live", "isLive", "live_status")

# Marcadores de video musical o versión alterna que se penalizan en el ranking
# salvo que ya formen parte del título original de la pista.
_UNWANTED_VERSION_RE: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        ("official music video", r"\bofficial\s+music\s+video\b"),
        ("official video", r"\bofficial\s+video\b"),
        ("music video", r"\bmusic\s+video\b"),
        ("video oficial", r"\bvideo\s+oficial\b"),
        ("clip oficial", r"\bclip\s+oficial\b"),
        ("m/v", r"\bm/v\b"),
        ("mv", r"(?:^|[\s(\[-])mv(?:$|[\s)\]-])"),
        ("live", r"\blive\b"),
        ("en vivo", r"\ben\s+vivo\b"),
        ("karaoke", r"\bkaraoke\b"),
        ("cover", r"\bcover\b"),
        ("remix", r"\bremix\b"),
        ("slowed", r"\bslowed\b"),
        ("nightcore", r"\bnightcore\b"),
        ("reaction", r"\breaction\b"),
        ("teaser", r"\bteaser\b"),
    )
)
_OFFICIAL_AUDIO_RE = re.compile(
    r"\bofficial\s+audio\b|[\(\[]\s*audio\s*[\)\]]", re.IGNORECASE
)
_RECORDING_MARKER_RE = re.compile(
    r"\b(?:live|en vivo|cover|karaoke|tribute|parody|remix|mix|slowed|sped up|nightcore|"
    r"version|versión|edit|edition|part|parte|instrumental|acoustic|acústic[oa]|demo|"
    r"reaction|teaser)\b",
    re.IGNORECASE,
)


def _recording_qualifiers(title: str) -> set[str]:
    """Conserva descriptores que el normalizador general borra para transferencias."""
    parts = re.split(r"[\[\]()]|\s+[-–—]\s+", title.casefold().replace("’", "'"))
    qualifiers: set[str] = set()
    for part in parts:
        norm = " ".join(part.split())
        if norm and norm not in _NEUTRAL_RECORDING_QUALIFIERS and _RECORDING_MARKER_RE.search(norm):
            qualifiers.add(norm)
    return qualifiers


def _explicit_edition(title: str, flag: Any) -> bool | None:
    parts = re.split(r"[\[\]()]|\s+[-–—]\s+", title.casefold())
    for part in parts[1:]:
        marker = part.strip()
        if marker in ("clean", "clean version", "censored"):
            return False
        if marker in ("explicit", "explicit version", "uncensored"):
            return True
    return flag if isinstance(flag, bool) else None


def _track_edition(track: Any) -> bool | None:
    flag = getattr(track, "is_explicit", None)
    if flag is not True and getattr(track, "platform", "") not in ("Spotify", "Apple Music", "YouTube Music"):
        flag = None
    return _explicit_edition(str(getattr(track, "name", "") or ""), flag)


def _search_ytmusic_songs(query: str, timeout_s: int) -> list[dict[str, Any]]:
    """Busca pistas de audio de estudio en YouTube Music (``filter='songs'``)."""
    try:
        import requests
        from ytmusicapi import YTMusic

        with requests.Session() as session:
            session.verify = _ensure_android_tls()
            session.request = partial(session.request, timeout=timeout_s)
            client = YTMusic(requests_session=session)
            raw_items = client.search(query, filter="songs", limit=SEARCH_RESULT_COUNT) or []
    except Exception:
        return []

    entries: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        vid = str(item.get("videoId") or "").strip()
        if not vid:
            continue
        artists = [
            str(a.get("name") or "").strip()
            for a in (item.get("artists") or [])
            if isinstance(a, dict) and a.get("name")
        ]
        duration_s = item.get("duration_seconds") or duration_to_seconds(item.get("duration", "")) or 0
        entries.append(
            {
                "id": vid,
                "title": str(item.get("title") or ""),
                "channel": ", ".join(artists),
                "artists": artists,
                "duration": duration_s,
                "is_live": False,
                "isExplicit": item.get("isExplicit"),
                "is_ytmusic_song": True,
            }
        )
    return entries


def _entry_matches_track(track: Any, entry: dict[str, Any]) -> bool:
    title = str(entry.get("title") or "")
    requested = _track_edition(track)
    edition = _explicit_edition(title, entry.get("isExplicit"))
    if (requested is True and edition is not True) or (requested is False and edition is True):
        # Una «Canción» del catálogo de YouTube Music con flag explícito
        # contrario no se veta: el flag varía entre plataformas para la misma
        # grabación (Spotify marca «Uno por Ellas» no-explícita y YT Music
        # explícita) y el ranking ya prefiere la edición coincidente. Sin flag
        # (None) o en resultados de búsqueda sueltos se mantiene el veto.
        if not (entry.get("is_ytmusic_song") and edition is not None):
            return False
    artist = str(entry.get("artist") or entry.get("channel") or entry.get("uploader") or "")
    artists = entry.get("artists") or [artist]
    return not _reject_live(entry) and _accept_result(
        track,
        title,
        int(entry.get("duration") or 0),
        artists,
        is_ytmusic_song=bool(entry.get("is_ytmusic_song")),
    )


def _has_unwanted_version_marker(candidate_title: str, original_title: str) -> bool:
    """``True`` si el candidato contiene un marcador de video/versión ausente en el original."""
    for _label, pattern in _UNWANTED_VERSION_RE:
        if pattern.search(candidate_title) and not pattern.search(original_title):
            return True
    return False


def _reject_live(entry: dict[str, Any]) -> bool:
    """``True`` si el resultado es un directo o un video demasiado largo."""
    if entry.get("is_live") or entry.get("was_live"):
        return True
    if str(entry.get("live_status") or "").lower() in ("is_live", "is_upcoming"):
        return True
    duration = int(entry.get("duration") or 0)
    return bool(duration and duration > MAX_VIDEO_DURATION_S)


def _score_entry(track: Any, entry: dict[str, Any]) -> float:
    """Puntúa un resultado de búsqueda contra la pista original.

    Combina similitud de título/artista con cercanía de duración, priorizando
    pistas de audio de estudio (YouTube Music ``songs``, canales ``- Topic``,
    ``Official Audio``) y penalizando videos musicales o versiones alternas.
    """
    original_title = str(getattr(track, "name", "") or "")
    title = str(entry.get("title") or "")
    channel = str(entry.get("channel") or entry.get("uploader") or "")
    combined, title_score, _ = _fuzzy_scores_triple(
        original_title,
        str(getattr(track, "artist", "") or ""),
        title,
        channel,
    )
    score = max(float(combined), float(title_score))

    duration_ms = int(getattr(track, "duration_ms", 0) or 0)
    original_s = duration_ms // 1000
    duration_s = int(entry.get("duration") or 0)
    if original_s and duration_s:
        delta = abs(original_s - duration_s)
        # Hasta 5 s es lo mismo; más allá, penalización proporcional.
        score += 15.0 if delta <= 5 else max(-30.0, 15.0 - delta)

    if entry.get("is_ytmusic_song"):
        score += 25.0
    elif channel.strip().lower().endswith("- topic"):
        score += 18.0
    elif _OFFICIAL_AUDIO_RE.search(title):
        score += 10.0

    if _has_unwanted_version_marker(title, original_title):
        score -= 35.0

    return score


def _search_entries(
    track: Any, timeout_s: int, *, prefer_ytmusic: bool = True,
    result_count: int = 5,
) -> tuple[list[dict[str, Any]], str]:
    """Resuelve candidatos priorizando YouTube Music ``songs`` con respaldo ``ytsearchN:``.

    Compartida por la resolución automática y por la búsqueda manual del
    panel de resultados: ambas deben ver exactamente los mismos candidatos.
    """
    query = _search_query(track)
    if not query:
        return [], "Metadatos vacíos"

    if prefer_ytmusic:
        ytm_entries = [e for e in _search_ytmusic_songs(query, timeout_s) if _entry_matches_track(track, e)]
        if ytm_entries:
            return ytm_entries, ""

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "extract_flat": "in_playlist",
        "socket_timeout": timeout_s,
        "extractor_args": {"youtube": {"player_client": [YOUTUBE_PLAYER_CLIENT]}},
        "default_search": f"ytsearch{result_count}",
    }
    jar = _load_cookie_jar()
    attempts: list[Any] = [None]
    if jar is not None:
        attempts.append(jar)

    last_err = ""
    for cookie_jar in attempts:
        try:
            _ensure_android_tls()
            with yt_dlp.YoutubeDL(opts) as ydl:
                if cookie_jar is not None:
                    ydl.cookiejar = cookie_jar
                info = ydl.extract_info(
                    f"ytsearch{result_count}:{query}", download=False
                )
        except Exception as exc:  # yt-dlp lanza DownloadError y variantes
            last_err = f"Búsqueda fallida: {exc}"
            continue
        entries = [e for e in (info.get("entries") or []) if isinstance(e, dict)]
        if entries:
            return entries, ""
        last_err = "Sin resultados en YouTube"
    return [], last_err or "Sin resultados en YouTube"


def _probe_video_info(video_id: str, timeout_s: int = 30) -> dict[str, Any] | None:
    """Extrae metadatos mínimos de un vídeo directo para validar directos y duración."""
    watch_url = f"https://www.youtube.com/watch?v={video_id}"
    jar = _load_cookie_jar()
    attempts: list[Any] = [None]
    if jar is not None:
        attempts.append(jar)

    for cookie_jar in attempts:
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "skip_download": True,
            "socket_timeout": timeout_s,
            "extractor_args": {"youtube": {"player_client": list(YTDLP_STREAM_PLAYER_CLIENTS)}},
        }
        try:
            _ensure_android_tls()
            with yt_dlp.YoutubeDL(opts) as ydl:
                if cookie_jar is not None:
                    ydl.cookiejar = cookie_jar
                info = ydl.extract_info(watch_url, download=False)
            if isinstance(info, dict):
                return info
        except Exception:
            continue
    return None


def search_candidates(
    track: Any, timeout_s: int = 30, *, prefer_ytmusic: bool = True,
) -> dict[str, Any]:
    """Lista los mejores resultados de YouTube para una pista, sin descargar.

    Devuelve todos los candidatos que pasan el filtro con su puntuación, en
    orden de mejor a peor. Es la vista que el panel de resultados usa para
    corregir una elección equivocada: muestra qué encontró el extractor y
    permite descargar otro resultado.

    Returns:
        ``{"query", "candidates": [{video_id,title,channel,duration_s,score,
        url}], "error"}``.
    """
    query = _search_query(track)

    def _collect(raw_entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        found: list[dict[str, Any]] = []
        rejected = 0
        for entry in raw_entries:
            video_id = str(entry.get("id") or "")
            if not video_id:
                continue
            if _reject_live(entry):
                rejected += 1
                continue
            title = str(entry.get("title") or "")
            duration_s = int(entry.get("duration") or 0)
            if not _entry_matches_track(track, entry):
                continue
            found.append({
                "video_id": video_id,
                "title": title,
                "channel": str(entry.get("channel") or entry.get("uploader") or ""),
                "duration_s": duration_s,
                "score": round(_score_entry(track, entry), 1),
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "is_ytmusic_song": bool(entry.get("is_ytmusic_song")),
                "is_explicit": _explicit_edition(title, entry.get("isExplicit")),
            })
        return found, rejected

    entries, error = _search_entries(track, timeout_s, prefer_ytmusic=prefer_ytmusic)
    candidates, rejected_live = _collect(entries) if not error else ([], 0)

    if not candidates:
        # Segundo pase ancho solo en fallo: ytsearch15 suele traer la versión
        # Topic/oficial más abajo cuando las 5 primeras son letra/reacción.
        wide_entries, wide_error = _search_entries(
            track, timeout_s, prefer_ytmusic=False, result_count=15,
        )
        wide, wide_rejected = _collect(wide_entries)
        candidates, rejected_live = wide, rejected_live + wide_rejected
        error = error or wide_error

    if not candidates:
        if error:
            return {"query": query, "candidates": [], "error": error}
        hint = " (se descartaron directos o vídeos demasiado largos)" if rejected_live else ""
        return {
            "query": query, "candidates": [],
            "error": f"Ningún resultado coincide con la pista{hint}",
        }
    requested = _track_edition(track)
    candidates.sort(
        key=lambda c: (requested is not None and c["is_explicit"] is requested, c["score"]),
        reverse=True,
    )
    return {"query": query, "candidates": candidates, "error": ""}


def clear_stream_cache() -> None:
    """Limpia la caché en memoria de URLs de streaming resueltas."""
    with _STREAM_CACHE_LOCK:
        _STREAM_CACHE.clear()


def invalidate_stream_cache(track: Any) -> None:
    """Invalida la entrada de caché de streaming para ``track``."""
    key = _stream_cache_key(track, _youtube_video_id(track))
    with _STREAM_CACHE_LOCK:
        _STREAM_CACHE.pop(key, None)


def _stream_cache_key(track: Any, vid: str) -> str:
    if vid:
        return f"yt:{vid}"
    dur_s = int(getattr(track, "duration_ms", 0) or 0) // 1000
    return f"q:{_search_query(track).lower()}|{dur_s}|{_track_edition(track)}"


def _stream_expiry_deadline(url: str, now: float) -> float:
    deadline = now + _STREAM_CACHE_TTL_S
    try:
        raw_exp = (parse_qs(urlparse(url).query).get("expire") or [None])[0]
        if raw_exp:
            deadline = min(deadline, float(raw_exp) - 120.0)
    except (TypeError, ValueError):
        pass
    return deadline


def _get_cached_stream(key: str) -> dict[str, Any] | None:
    now = time.time()
    with _STREAM_CACHE_LOCK:
        entry = _STREAM_CACHE.get(key)
        if entry is None:
            return None
        expires_at, payload = entry
        if now >= expires_at:
            _STREAM_CACHE.pop(key, None)
            return None
        cached_url = str(payload.get("url") or "")
        if cached_url and not cached_url.startswith(("http://", "https://")) and not os.path.isfile(cached_url):
            _STREAM_CACHE.pop(key, None)
            return None
        return dict(payload)


def _put_cached_stream(key: str, payload: dict[str, Any]) -> None:
    url = str(payload.get("url") or "")
    if not url:
        return
    now = time.time()
    deadline = _stream_expiry_deadline(url, now)
    if deadline <= now:
        return
    with _STREAM_CACHE_LOCK:
        if len(_STREAM_CACHE) >= _STREAM_CACHE_MAX and key not in _STREAM_CACHE:
            _STREAM_CACHE.pop(next(iter(_STREAM_CACHE)), None)
        _STREAM_CACHE[key] = (deadline, dict(payload))


def _verify_stream_url(
    url: str,
    timeout_s: float = 4.0,
) -> bool:
    """Comprueba con GET directo (sin Range, igual que GStreamer/audioplayers) que responde 200/206."""
    if not url.startswith(("http://", "https://")):
        return False
    try:
        with httpx.Client(follow_redirects=True, timeout=timeout_s) as client:
            with client.stream("GET", url) as resp:
                return resp.status_code in (200, 206)
    except Exception:
        return False


def _extract_stream_url(
    info: dict[str, Any], *, allow_video: bool = True
) -> tuple[str, dict[str, Any]]:
    """Extrae URL y metadatos del mejor flujo de audio disponible en ``info``."""
    direct_url = str(info.get("url") or "").strip()
    if direct_url:
        direct_vcodec = str(info.get("vcodec") or "none").strip().lower()
        if allow_video or direct_vcodec in ("none", ""):
            return direct_url, info

    req_fmts = [
        f for f in (info.get("requested_formats") or [])
        if isinstance(f, dict) and f.get("url") and (f.get("acodec") or "none") != "none"
    ]
    if req_fmts:
        audio_req = [f for f in req_fmts if (f.get("vcodec") or "none") == "none"]
        pool_req = audio_req if (audio_req or not allow_video) else req_fmts
        if pool_req:
            chosen = pool_req[0]
            return str(chosen.get("url") or "").strip(), chosen

    fmts = [
        f for f in (info.get("formats") or [])
        if isinstance(f, dict) and f.get("url") and (f.get("acodec") or "none") != "none"
    ]
    if not fmts:
        return (direct_url, info) if (direct_url and allow_video) else ("", info)

    audio_only = [f for f in fmts if (f.get("vcodec") or "none") == "none"]
    http_audio = [f for f in audio_only if str(f.get("protocol") or "").lower() in ("http", "https")]
    if not allow_video:
        pool = http_audio or audio_only
        if not pool:
            return "", info
    else:
        http_any = [f for f in fmts if str(f.get("protocol") or "").lower() in ("http", "https")]
        pool = http_audio or audio_only or http_any or fmts
    chosen = max(pool, key=lambda f: float(f.get("abr") or f.get("tbr") or 0.0))
    return str(chosen.get("url") or "").strip(), chosen


def _stream_strategies(jar: Any) -> list[tuple[list[str], Any]]:
    """Estrategias ordenadas: ``default,android_vr`` anónimo primero y ``default`` con cookies."""
    strategies: list[tuple[list[str], Any]] = [
        (list(YTDLP_STREAM_PLAYER_CLIENTS), None),
        ([YOUTUBE_PLAYER_CLIENT], None),
    ]
    if jar is not None:
        strategies.append((["default"], jar))
        strategies.append((list(YTDLP_STREAM_PLAYER_CLIENTS), jar))
    return strategies


def _ordered_stream_strategies(jar: Any) -> list[tuple[int, list[str], Any]]:
    """Estrategias con la última ganadora del contexto primero (índice original incluido)."""
    strategies = [
        (idx, clients, jar_value)
        for idx, (clients, jar_value) in enumerate(_stream_strategies(jar))
    ]
    context = "cookies" if jar is not None else "anon"
    with _STREAM_CACHE_LOCK:
        winner = _STREAM_STRATEGY_WINNER.get(context)
    if winner is not None and 0 <= winner < len(strategies) and winner != 0:
        strategies.insert(0, strategies.pop(winner))
    return strategies


def _remember_stream_strategy(jar: Any, index: int) -> None:
    context = "cookies" if jar is not None else "anon"
    with _STREAM_CACHE_LOCK:
        _STREAM_STRATEGY_WINNER[context] = index


# --- Ruta directa Innertube (solo reproducción) -------------------------------
# Un POST a ``youtubei/v1/player`` con cliente de TV/VR devuelve formatos de
# audio con URL directa, sin el ``extract_info`` completo de yt-dlp (varias
# peticiones + desafíos JS). yt-dlp queda de respaldo. El visitorData se
# cachea 25 min.
_INNERTUBE_VISITOR_TTL_S: float = 25 * 60.0
_INNERTUBE_VISITOR_CACHE: dict[str, Any] = {"ts": 0.0, "value": ""}
_INNERTUBE_LOCK = threading.Lock()
_INNERTUBE_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_INNERTUBE_CLIENTS: tuple[tuple[str, dict[str, Any], str, bool], ...] = (
    ("VISIONOS", {
        "clientName": "VISIONOS", "clientVersion": "1.02",
        "deviceMake": "Apple", "deviceModel": "RealityDevice17,1",
        "osName": "visionOS", "osVersion": "26.5.23O471",
    }, "101", False),
    ("ANDROID_VR", {
        "clientName": "ANDROID_VR", "clientVersion": "1.61.48",
        "deviceMake": "Oculus", "deviceModel": "Quest 3",
        "androidSdkVersion": 32, "osName": "Android", "osVersion": "12L",
    }, "28", False),
    ("TVHTML5_SIMPLY_EMBEDDED_PLAYER", {
        "clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER", "clientVersion": "2.0",
    }, "85", True),
)


def _innertube_visitor_data(client: httpx.Client) -> str:
    with _INNERTUBE_LOCK:
        cached = str(_INNERTUBE_VISITOR_CACHE["value"] or "")
        if cached and time.time() - float(_INNERTUBE_VISITOR_CACHE["ts"]) < _INNERTUBE_VISITOR_TTL_S:
            return cached
    value = ""
    try:
        resp = client.get(
            "https://www.youtube.com/watch?bpctr=9999999999&has_verified=1&v=dQw4w9WgXcQ",
            headers={"User-Agent": _INNERTUBE_UA, "Accept-Language": "en-US,en;q=0.9"},
            timeout=5.0,
        )
        match = re.search(r'"visitorData"\s*:\s*"([^"]{80,})"', resp.text or "")
        if match:
            value = match.group(1)
    except Exception:
        value = ""
    if value:
        with _INNERTUBE_LOCK:
            _INNERTUBE_VISITOR_CACHE["ts"] = time.time()
            _INNERTUBE_VISITOR_CACHE["value"] = value
    return value


def _pick_innertube_audio(data: dict[str, Any]) -> dict[str, Any] | None:
    """Elige el mejor audio con URL directa (sin ``signatureCipher``) de la respuesta del player."""
    status = str((data.get("playabilityStatus") or {}).get("status") or "")
    if status and status != "OK":
        return None
    streaming = data.get("streamingData") or {}
    formats = list(streaming.get("adaptiveFormats") or []) + list(streaming.get("formats") or [])
    audios = [
        f for f in formats
        if f.get("url") and not f.get("signatureCipher") and not f.get("cipher")
        and str(f.get("mimeType") or "").startswith("audio/")
    ]
    if not audios:
        return None
    mp4 = [f for f in audios if "mp4" in str(f.get("mimeType") or "")]
    pool = mp4 or audios
    chosen = max(pool, key=lambda f: int(f.get("bitrate") or 0))
    mime = str(chosen.get("mimeType") or "")
    codec = mime.split("codecs=")[-1].strip().strip('"') if "codecs=" in mime else ""
    return {
        "url": str(chosen["url"]),
        "ext": "m4a" if "mp4" in mime else "webm" if "webm" in mime else "opus",
        "acodec": codec or ("mp4a.40.2" if "mp4" in mime else "opus"),
        "abr": int(round(int(chosen.get("bitrate") or 0) / 1000)) or None,
    }


def _direct_innertube_audio_url(video_id: str, timeout_s: float) -> dict[str, Any] | None:
    """URL de audio directa vía Innertube para ``video_id``; ``None`` si ningún cliente la da."""
    request_timeout = max(2.0, min(6.0, float(timeout_s or 6)))
    try:
        with httpx.Client(timeout=request_timeout, follow_redirects=True) as client:
            visitor = _innertube_visitor_data(client)
            for _name, base_payload, client_id, embedded in _INNERTUBE_CLIENTS:
                payload = dict(base_payload)
                payload["hl"] = "en"
                payload["gl"] = "US"
                if visitor:
                    payload["visitorData"] = visitor
                context: dict[str, Any] = {"client": payload}
                if embedded:
                    context["thirdParty"] = {"embedUrl": "https://www.youtube.com/"}
                headers = {
                    "Content-Type": "application/json",
                    "User-Agent": _INNERTUBE_UA,
                    "X-Goog-Api-Format-Version": "2",
                    "X-YouTube-Client-Name": client_id,
                    "X-YouTube-Client-Version": payload["clientVersion"],
                }
                if visitor:
                    headers["X-Goog-Visitor-Id"] = visitor
                try:
                    resp = client.post(
                        "https://www.youtube.com/youtubei/v1/player?prettyPrint=false",
                        json={
                            "videoId": video_id, "context": context,
                            "contentCheckOk": True, "racyCheckOk": True,
                        },
                        headers=headers,
                    )
                    if resp.status_code != 200:
                        continue
                    data = resp.json()
                except Exception:
                    continue
                picked = _pick_innertube_audio(data)
                if not picked:
                    continue
                if not _verify_stream_url(picked["url"]):
                    continue
                details = data.get("videoDetails") or {}
                picked.update({
                    "title": str(details.get("title") or ""),
                    "author": str(details.get("author") or ""),
                    "duration_s": int(details.get("lengthSeconds") or 0),
                })
                return picked
    except Exception:
        return None
    return None


def _requires_ffmpeg_remux() -> bool:
    """True en Linux, donde GStreamer abre una ventana de vídeo con contenedores mixtos (itag 18)."""
    return sys.platform.startswith("linux")


def _loose_best_entry(track: Any, entries: list[dict[str, Any]], *, min_score: float = 70.0) -> dict[str, Any] | None:
    """Mejor entrada para *reproducir* sin candidatas estrictas (solo streaming).

    Reproducir no es transferir: para escuchar ahora basta la mejor versión
    disponible (vídeo oficial, lyric del canal correcto), sin exigir
    título/artista/duración de descarga. Se filtra en directo/duración anómala
    y se exige un score mínimo para no sonar cualquier cosa. Descarga y
    transferencia siguen usando el filtro estricto de ``search_candidates``.
    """
    usable = [
        e for e in entries
        if str(e.get("id") or "") and not _reject_live(e)
    ]
    if not usable:
        return None
    best = max(usable, key=lambda e: _score_entry(track, e))
    return best if _score_entry(track, best) >= min_score else None


def _resolve_watch_url(
    watch_url: str,
    track: Any,
    *,
    is_direct: bool,
    timeout_s: int,
    jar: Any,
    is_ytmusic_song: bool = False,
    loose: bool = False,
) -> tuple[dict[str, Any] | None, str, bool]:
    """Intenta resolver un ``watch_url`` probando clientes y sin cookies primero."""
    last_error = ""
    ffmpeg_error = ""
    has_ffmpeg = bool(shutil.which("ffmpeg") or resolve_ffmpeg_path())
    needs_remux = _requires_ffmpeg_remux()
    allow_video = has_ffmpeg or not needs_remux
    fmt_selector = YTDLP_STREAM_FORMAT_SELECTOR if allow_video else _AUDIO_ONLY_STREAM_FORMAT_SELECTOR

    # Ruta directa primero (reproducción): un POST Innertube suele dar la URL
    # en ~0,3 s frente a los ``extract_info`` en cascada de yt-dlp. Solo se
    # salta la validación estricta para directos, «Canciones» del catálogo y
    # el respaldo laxo; el resto valida con los datos del player y, si no
    # pasa, cae a las estrategias de yt-dlp de abajo.
    vid_match = re.search(r"[?&]v=([\w-]{11})", watch_url)
    if vid_match:
        direct = _direct_innertube_audio_url(vid_match.group(1), timeout_s)
        if direct:
            direct_ok = is_direct or loose or is_ytmusic_song
            if not direct_ok:
                direct_ok = _accept_result(
                    track,
                    direct["title"],
                    direct["duration_s"],
                    [direct["author"]] if direct["author"] else None,
                    is_ytmusic_song=False,
                ) and not _reject_live({"duration": direct["duration_s"]})
            if direct_ok:
                return {
                    "url": direct["url"],
                    "ext": direct["ext"],
                    "acodec": direct["acodec"],
                    "abr": direct["abr"],
                    "asr": None,
                    "duration_ms": direct["duration_s"] * 1000
                    or int(getattr(track, "duration_ms", 0) or 0),
                    "webpage_url": watch_url,
                    "error": "",
                }, "", False

    for strategy_idx, clients, cookie_jar in _ordered_stream_strategies(jar):
        opts: dict[str, Any] = {
            "quiet": True,
            "no_warnings": True,
            "noplaylist": True,
            "format": fmt_selector,
            "socket_timeout": timeout_s,
            "extractor_args": {"youtube": {"player_client": clients}},
        }
        try:
            _ensure_android_tls()
            with yt_dlp.YoutubeDL(opts) as ydl:
                if cookie_jar is not None:
                    ydl.cookiejar = cookie_jar
                info = ydl.extract_info(watch_url, download=False)
        except Exception as exc:  # yt-dlp lanza DownloadError y variantes
            last_error = f"No se pudo resolver el stream: {exc}"
            continue

        if not isinstance(info, dict):
            last_error = "Respuesta inválida de yt-dlp"
            continue
        if _reject_live(info):
            return None, "Directo o vídeo demasiado largo descartado", True
        if not is_direct and not loose:
            cand_title = str(info.get("title") or getattr(track, "name", "") or "")
            edition = _explicit_edition(cand_title, info.get("isExplicit"))
            requested = _track_edition(track)
            if (
                edition is not None and requested is not None and edition != requested
                and not is_ytmusic_song
            ):
                return None, "player.bar.stream_edition_mismatch", True
            cand_dur = int(info.get("duration") or 0)
            cand_artists: list[str] = []
            for a in (info.get("artists") or []):
                s = str(a or "").strip()
                if s and s not in cand_artists:
                    cand_artists.append(s)
            for field in ("artist", "uploader", "channel"):
                s = str(info.get(field) or "").strip()
                if s and s not in cand_artists:
                    cand_artists.append(s)
            if not _accept_result(track, cand_title, cand_dur, cand_artists or None):
                return None, "Ningún candidato verificado coincide con la pista", True

        stream_url, chosen = _extract_stream_url(info, allow_video=allow_video)
        if not stream_url:
            if not allow_video and str(info.get("vcodec") or "none").strip().lower() not in ("none", ""):
                logger.warning(
                    "Flujo con pista de vídeo descartado para %s: FFmpeg no está disponible para extraer solo audio",
                    watch_url,
                )
                ffmpeg_error = "FFmpeg no está disponible para extraer audio de un flujo con vídeo"
                last_error = ffmpeg_error
            else:
                last_error = "No se encontró flujo de audio reproducible"
            continue
        vcodec = str(chosen.get("vcodec") or info.get("vcodec") or "none").strip().lower()
        final_url = stream_url
        final_ext = str(chosen.get("ext") or info.get("ext") or "mp4").lower()
        stream_host = (urlparse(stream_url).netloc or "").lower()
        is_yt_media = "googlevideo.com" in stream_host or "youtube.com" in stream_host

        if not is_yt_media:
            if not _verify_stream_url(stream_url):
                last_error = "URL de streaming rechazada o inaccesible"
                continue
        elif vcodec in ("none", ""):
            cached_local = _cache_audio_stream(
                watch_url,
                stream_url,
                final_ext,
                http_headers=chosen.get("http_headers") or info.get("http_headers"),
                clients=clients,
                cookie_jar=cookie_jar,
                fmt_selector=fmt_selector,
                timeout_s=timeout_s,
            )
            if cached_local:
                final_url = cached_local
                final_ext = Path(cached_local).suffix.lstrip(".").lower() or final_ext
            elif _needs_dash_remux() and not has_ffmpeg and final_ext in ("m4a", "mp4"):
                logger.warning(
                    "Stream DASH (%s) descartado para %s: FFmpeg no está disponible en Windows",
                    final_ext,
                    watch_url,
                )
                ffmpeg_error = "player.bar.stream_ffmpeg_windows"
                last_error = ffmpeg_error
                continue
            elif not _verify_stream_url(stream_url):
                last_error = "URL de streaming rechazada o inaccesible"
                continue
        else:
            if not _verify_stream_url(stream_url):
                last_error = "URL de streaming rechazada o inaccesible"
                continue

        # En Linux, si el formato elegido contiene pista de video (p. ej. itag=18),
        # GStreamer abre una ventana adicional al reproducirlo. Remuxeamos solo el
        # audio (-vn -c:a copy, ~0.3s) en caché efímero cuando FFmpeg está disponible.
        # En Windows/macOS el backend nativo reproduce el audio directo sin ventana.
        if vcodec not in ("none", ""):
            if not allow_video:
                logger.warning(
                    "Stream con pista de vídeo (%s) descartado para %s: FFmpeg no está disponible",
                    vcodec,
                    watch_url,
                )
                ffmpeg_error = "FFmpeg no está disponible para extraer audio de un flujo con vídeo"
                last_error = ffmpeg_error
                continue
            if has_ffmpeg:
                remuxed = _remux_audio_only(stream_url, watch_url, timeout_s=timeout_s)
                if remuxed:
                    final_url = remuxed
                    final_ext = "m4a"
                else:
                    logger.warning(
                        "No se pudo remuxear solo audio con FFmpeg para %s (vcodec=%s)",
                        watch_url,
                        vcodec,
                    )
                    if needs_remux:
                        ffmpeg_error = "FFmpeg no pudo extraer solo el audio del flujo con vídeo"
                        last_error = ffmpeg_error
                        continue

        duration_s = float(info.get("duration") or 0.0)
        duration_ms = (
            int(duration_s * 1000)
            if duration_s > 0
            else int(getattr(track, "duration_ms", 0) or 0)
        )
        abr_raw = chosen.get("abr") or info.get("abr")
        asr_raw = chosen.get("asr") or info.get("asr")
        _remember_stream_strategy(jar, strategy_idx)
        return {
            "url": final_url,
            "ext": final_ext,
            "acodec": str(chosen.get("acodec") or info.get("acodec") or "mp4a.40.2").lower(),
            "abr": int(round(float(abr_raw))) if abr_raw else None,
            "asr": int(asr_raw) if asr_raw else None,
            "duration_ms": duration_ms,
            "webpage_url": watch_url,
            "error": "",
        }, "", False

    return None, ffmpeg_error or last_error, False


def resolve_stream_info(
    track: Any,
    timeout_s: int = 20,
    *,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Resuelve una URL directa de audio en YouTube sin descargar el archivo.

    Síncrono: el caller debe invocarlo dentro de ``asyncio.to_thread``.
    """
    vid = _youtube_video_id(track)
    cache_key = _stream_cache_key(track, vid)

    if force_refresh:
        with _STREAM_CACHE_LOCK:
            _STREAM_CACHE.pop(cache_key, None)
    else:
        cached = _get_cached_stream(cache_key)
        if cached is not None:
            return cached

    # Singleflight: si otro hilo ya resuelve la misma pista, espera su resultado.
    wait_event: threading.Event | None = None
    own_event: threading.Event | None = None
    with _STREAM_CACHE_LOCK:
        wait_event = _STREAM_INFLIGHT.get(cache_key)
        if wait_event is None:
            own_event = threading.Event()
            _STREAM_INFLIGHT[cache_key] = own_event

    if wait_event is not None:
        wait_event.wait(timeout=max(5.0, float(timeout_s)))
        if not force_refresh:
            cached = _get_cached_stream(cache_key)
            if cached is not None:
                return cached
        with _STREAM_CACHE_LOCK:
            own_event = threading.Event()
            _STREAM_INFLIGHT[cache_key] = own_event

    try:
        targets: list[tuple[str, bool, bool]] = []
        retry_with_ytdlp = False
        loose_url = ""
        if vid:
            targets.append((f"https://www.youtube.com/watch?v={vid}", True, False))
        else:
            search = search_candidates(track, timeout_s=timeout_s)
            candidates = search.get("candidates") or []
            if not candidates:
                # Reproducir ≠ transferir: sin versión estricta, se acepta la
                # mejor disponible para escuchar ahora (vídeo oficial/lyric).
                wide_entries, _wide_err = _search_entries(
                    track, timeout_s, prefer_ytmusic=False, result_count=15,
                )
                best = _loose_best_entry(track, wide_entries)
                if best is None:
                    return {"url": "", "error": search.get("error") or "Sin resultados en YouTube"}
                loose_url = f"https://www.youtube.com/watch?v={best['id']}"
                targets = [(loose_url, False, False)]
            else:
                targets = [
                    (str(c.get("url") or ""), False, bool(c.get("is_ytmusic_song")))
                    for c in candidates
                    if c.get("url")
                ]
                retry_with_ytdlp = any(c.get("is_ytmusic_song") for c in candidates)
        if not targets:
            return {"url": "", "error": "URL de reproducción no disponible"}

        jar = _load_cookie_jar()
        last_error = ""
        tried_urls: set[str] = set()
        while targets:
            for watch_url, is_direct, cand_is_song in targets:
                tried_urls.add(watch_url)
                payload, err, hard_reject = _resolve_watch_url(
                    watch_url,
                    track,
                    is_direct=is_direct,
                    timeout_s=timeout_s,
                    jar=jar,
                    is_ytmusic_song=cand_is_song,
                    loose=watch_url == loose_url,
                )
                if payload is not None:
                    _put_cached_stream(cache_key, payload)
                    return payload
                if err:
                    last_error = err
                if is_direct and hard_reject:
                    break
            if not retry_with_ytdlp:
                break
            retry_with_ytdlp = False
            fallback = search_candidates(track, timeout_s=timeout_s, prefer_ytmusic=False)
            targets = [
                (c["url"], False, bool(c.get("is_ytmusic_song"))) for c in fallback["candidates"]
                if c.get("url") and c["url"] not in tried_urls
            ]

        return {"url": "", "error": last_error or "No se encontró flujo de audio reproducible"}
    finally:
        if own_event is not None:
            with _STREAM_CACHE_LOCK:
                if _STREAM_INFLIGHT.get(cache_key) is own_event:
                    _STREAM_INFLIGHT.pop(cache_key, None)
            own_event.set()
