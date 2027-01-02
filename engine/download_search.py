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

from core.platform import share_requests_tls, shared_httpx_verify
from engine.download_cookies import YDL_QUIET_LOGGER, _load_cookie_jar
from engine.download_matching import (
    MAX_VIDEO_DURATION_S as MAX_VIDEO_DURATION_S,
    _accept_result,
    _entry_matches_track,
    _entry_playback_matches,
    _explicit_edition,
    _has_unwanted_version_marker as _has_unwanted_version_marker,
    _loose_best_entry,
    _recording_qualifiers,
    _reject_live,
    _score_entry as _score_entry,
    _track_edition,
    rank_candidates,
)
from engine.download_paths import resolve_ffmpeg_path
from engine.match import duration_to_seconds
from engine.normalizer import clean_metadata
from core.config import (
    YOUTUBE_PLAYER_CLIENT,
    YTDLP_STREAM_FORMAT_SELECTOR,
    YTDLP_STREAM_PLAYER_CLIENTS,
)


logger = logging.getLogger(__name__)

__all__ = [
    "MAX_VIDEO_DURATION_S",
    "cleanup_stream_temp_cache",
    "mark_active_stream_file",
    "search_candidates",
    "clear_stream_cache",
    "invalidate_stream_cache",
    "resolve_stream_info",
    "_has_unwanted_version_marker",
    "_score_entry",
]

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
    """True en Windows cuando se usa Media Foundation (``libmpv`` reproduce DASH M4A nativamente)."""
    if sys.platform != "win32":
        return False
    backend = (os.environ.get("MELOMANIAC_AUDIO_BACKEND") or "").strip().lower()
    if backend in ("mpv", "libmpv"):
        return False
    if backend in ("flet", "flet-audio", "flet_audio"):
        return True
    # Si libmpv-2.dll está disponible en el sistema o en config/bin, mpv es el motor activo.
    if shutil.which("libmpv-2.dll") or (Path("config") / "bin" / "libmpv-2.dll").is_file():
        return False
    return True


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


def _is_youtube_media_url(url: str) -> bool:
    """True si ``url`` apunta a un host de medios de YouTube (``googlevideo.com``/``youtube.com``)."""
    host = (urlparse(url).netloc or "").lower()
    return "googlevideo.com" in host or "youtube.com" in host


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
    quality: str = "high",
) -> str:
    """Descarga un stream de audio puro de YouTube a caché efímero usando Range/yt-dlp.

    Evita el throttling de ~30 KB/s (y TimeoutException de 30 s en GStreamer/audioplayers)
    que ocurre cuando el reproductor abre la URL de ``googlevideo.com`` con GET plano sin Range.
    """
    if not _is_youtube_media_url(stream_url):
        return ""
    safe_ext = re.sub(r"[^a-z0-9]", "", (ext or "m4a").lower()) or "m4a"
    safe_q = re.sub(r"[^a-z0-9]", "", (quality or "high").lower()) or "high"
    tmp_dir = _stream_temp_dir()
    try:
        tmp_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        return ""
    cache_id = watch_url if safe_q == "high" else f"{watch_url}|{safe_q}"
    digest = hashlib.sha1(cache_id.encode("utf-8", errors="ignore")).hexdigest()[:16]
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
        tls_verify = shared_httpx_verify()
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
            "logger": YDL_QUIET_LOGGER,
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


# Resultados que se piden por búsqueda. Con uno solo se aceptaba el primer
# hit de YouTube, que suele ser el vídeo oficial o un live.
SEARCH_RESULT_COUNT: int = 5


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


_LEAD_ARTIST_RE = re.compile(
    r"\s*(?:,|;|&|/|\bfeat\.?\b|\bft\.?\b|\bfeaturing\b|\band\b|\bx\b)\s*",
    re.IGNORECASE,
)


def _lead_artist(artist: str) -> str:
    """Primer crédito de una lista de artistas para la consulta de YouTube Music."""
    parts = [p.strip() for p in _LEAD_ARTIST_RE.split(str(artist or "")) if p.strip()]
    return parts[0] if parts else str(artist or "").strip()


def _ytmusic_search_queries(track: Any) -> list[str]:
    """Consultas para YouTube Music al estilo ytm-rs.

    La consulta con todos los créditos («Eladio Carrion, Bad Bunny Kemba
    Walker») desordena los resultados del catálogo; el artista principal
    suele encontrar la canción al primero. Se conservan variantes con el
    crédito completo y con el título delante por si la principal falla.
    """
    original_title = str(getattr(track, "name", "") or "")
    title, artist = clean_metadata(
        original_title,
        str(getattr(track, "artist", "") or ""),
    )
    if _recording_qualifiers(original_title):
        title = original_title
    lead = _lead_artist(artist)
    queries: list[str] = []
    for candidate in (
        f"{lead} {title}".strip(),
        f"{artist} {title}".strip(),
        f"{title} {lead}".strip(),
    ):
        if candidate and candidate.casefold() not in {q.casefold() for q in queries}:
            queries.append(candidate)
    return queries or [str(original_title or "").strip()]


def _search_query(track: Any) -> str:
    """Consulta de búsqueda principal (artista principal + título, sin ruido)."""
    return _ytmusic_search_queries(track)[0]


def _entry_cover(entry: dict[str, Any]) -> str:
    """URL de la mejor miniatura: carátula cuadrada del catálogo o fotograma del vídeo."""
    thumbs = [th for th in (entry.get("thumbnails") or []) if isinstance(th, dict) and th.get("url")]
    if not thumbs:
        return ""
    url = str(max(thumbs, key=lambda th: int(th.get("width") or 0))["url"])
    # Las carátulas de YouTube Music llegan a 120 px; el tamaño va en la propia URL.
    return re.sub(r"=w\d+-h\d+", "=w544-h544", url)


def _search_ytmusic_songs(query: str, timeout_s: int) -> list[dict[str, Any]]:
    """Busca pistas de audio de estudio en YouTube Music (``filter='songs'``).

    Reintenta una vez si la búsqueda devuelve vacío o lanza un error
    transitorio: YouTube Music a veces responde sin elementos aunque la
    canción exista (visto en pruebas en vivo con pistas populares).
    """
    raw_items: list[Any] = []
    for attempt in range(2):
        try:
            import requests
            from ytmusicapi import YTMusic

            with requests.Session() as session:
                session.verify = _ensure_android_tls()
                share_requests_tls(session)
                session.request = partial(session.request, timeout=timeout_s)
                client = YTMusic(requests_session=session)
                raw_items = client.search(query, filter="songs", limit=SEARCH_RESULT_COUNT) or []
        except Exception:
            raw_items = []
        if raw_items:
            break
        if attempt == 0:
            time.sleep(0.15)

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
                "thumbnails": item.get("thumbnails"),
                "rank": len(entries),
            }
        )
    return entries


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
        queries = _ytmusic_search_queries(track)
        had_items = False
        for ytm_query in queries:
            found = _search_ytmusic_songs(ytm_query, timeout_s)
            if found:
                had_items = True
            ytm_entries = [e for e in found if _entry_matches_track(track, e)]
            if ytm_entries:
                return ytm_entries, ""
        if had_items:
            # Respuesta no vacía pero inestable (resultados de otra canción):
            # un último intento con la consulta principal, como ytm-rs.
            found = _search_ytmusic_songs(queries[0], timeout_s)
            ytm_entries = [e for e in found if _entry_matches_track(track, e)]
            if ytm_entries:
                return ytm_entries, ""

    entries, err = _search_ytdlp_query(query, timeout_s, result_count)
    if entries:
        return entries, ""
    return [], err


def _search_ytdlp_query(
    query: str, timeout_s: int, result_count: int = 15,
) -> tuple[list[dict[str, Any]], str]:
    """Búsqueda ancha ``ytsearchN:`` sin validar; devuelve entradas crudas o error."""
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "extract_flat": "in_playlist",
        "socket_timeout": timeout_s,
        "extractor_args": {"youtube": {"player_client": [YOUTUBE_PLAYER_CLIENT]}},
        "default_search": f"ytsearch{result_count}",
        "logger": YDL_QUIET_LOGGER,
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
            "logger": YDL_QUIET_LOGGER,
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

    entries, error = _search_entries(track, timeout_s, prefer_ytmusic=prefer_ytmusic)
    candidates, rejected_live = rank_candidates(track, entries) if not error else ([], 0)

    if not candidates:
        # Segundo pase ancho solo en fallo: ytsearch15 suele traer la versión
        # Topic/oficial más abajo cuando las 5 primeras son letra/reacción.
        wide_entries, wide_error = _search_entries(
            track, timeout_s, prefer_ytmusic=False, result_count=15,
        )
        wide, wide_rejected = rank_candidates(track, wide_entries)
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
    return {"query": query, "candidates": candidates, "error": ""}


def _loose_playback_entries(track: Any, timeout_s: int) -> list[dict[str, Any]]:
    """Candidatos sin filtro estricto para reproducir (no descargar ni transferir).

    Excepción del endpoint de YouTube: si la búsqueda estricta no encuentra
    coincidencia, se incluyen las «Canciones» del catálogo de YouTube Music
    aunque el título esté traducido o cambie el crédito de artista (habitual
    en clásica y recopilaciones), junto con la búsqueda ancha de yt-dlp.
    ``_loose_best_entry`` valida título, artista, calificadores y duración
    como una búsqueda estricta, y descarta directos o vídeos demasiado largos.
    Descarga y transferencia mantienen el filtro de ``search_candidates``.
    """
    queries = _ytmusic_search_queries(track)
    if not queries:
        return []
    catalogs: list[dict[str, Any]] = []
    for query in queries:
        found = _search_ytmusic_songs(query, timeout_s)
        catalogs.extend(found)
        if any(_entry_playback_matches(track, e) for e in found):
            break
    wide_entries, _wide_error = _search_entries(
        track, timeout_s, prefer_ytmusic=False, result_count=15,
    )
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in (*catalogs, *wide_entries):
        video_id = str(entry.get("id") or "")
        if not video_id or video_id in seen:
            continue
        seen.add(video_id)
        entries.append(entry)
    return entries


def search_playback_candidates(
    query: str, timeout_s: int = 15, limit: int = 10,
) -> list[dict[str, Any]]:
    """Candidatos crudos para revisión manual de reproducción (sin filtro estricto).

    Devuelve pistas de YouTube Music y de la búsqueda ancha de yt-dlp para que
    el usuario elija cuando el matching automático no tiene una coincidencia
    segura. No descarta por título/artista/versión; solo directos y vídeos
    demasiado largos.
    """
    q = str(query or "").strip()
    if not q:
        return []
    entries: list[dict[str, Any]] = []
    entries.extend(_search_ytmusic_songs(q, timeout_s))
    wide, _err = _search_ytdlp_query(q, timeout_s, result_count=15)
    entries.extend(wide)

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        video_id = str(entry.get("id") or "").strip()
        title = str(entry.get("title") or "").strip()
        if not video_id or not title or video_id in seen:
            continue
        if _reject_live(entry):
            continue
        duration_s = int(
            entry.get("duration")
            or duration_to_seconds(entry.get("duration_string") or "")
            or 0
        )
        if duration_s > MAX_VIDEO_DURATION_S:
            continue
        seen.add(video_id)
        artist = str(
            entry.get("channel") or entry.get("uploader") or entry.get("artist") or ""
        ).strip()
        out.append({
            "video_id": video_id,
            "title": title,
            "channel": artist,
            "duration_s": duration_s,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "is_ytmusic_song": bool(entry.get("is_ytmusic_song")),
            "img_url": _entry_cover(entry),
        })
        if len(out) >= limit:
            break
    return out


def clear_stream_cache() -> None:
    """Limpia la caché en memoria de URLs de streaming resueltas."""
    with _STREAM_CACHE_LOCK:
        _STREAM_CACHE.clear()


def invalidate_stream_cache(track: Any, quality: str | None = None) -> None:
    """Invalida la caché de streaming para ``track`` (todas las calidades si ``quality`` es ``None``)."""
    vid = _youtube_video_id(track)
    with _STREAM_CACHE_LOCK:
        if quality is not None:
            _STREAM_CACHE.pop(_stream_cache_key(track, vid, quality), None)
            return
        base_key = _stream_cache_key(track, vid, "high")
        prefix = f"{base_key}|q="
        for k in [k for k in _STREAM_CACHE if k == base_key or k.startswith(prefix)]:
            _STREAM_CACHE.pop(k, None)


def _stream_cache_key(track: Any, vid: str, quality: str = "high") -> str:
    q = str(quality or "high").strip().lower()
    suffix = f"|q={q}" if q and q != "high" else ""
    if vid:
        return f"yt:{vid}{suffix}"
    dur_s = int(getattr(track, "duration_ms", 0) or 0) // 1000
    return f"q:{_search_query(track).lower()}|{dur_s}|{_track_edition(track)}{suffix}"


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
        with httpx.Client(
            follow_redirects=True, timeout=timeout_s, verify=shared_httpx_verify(),
        ) as client:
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
_IOS_PRODUCER_UA = (
    "com.google.ios.youtubeproducer/0.147.945 "
    "(iPhone16,2; U; CPU iOS 18_3_2 like Mac OS X;)"
)
_INNERTUBE_CLIENTS: tuple[tuple[str, dict[str, Any], str, bool, str], ...] = (
    ("VISIONOS", {
        "clientName": "VISIONOS", "clientVersion": "1.02",
        "deviceMake": "Apple", "deviceModel": "RealityDevice17,1",
        "osName": "visionOS", "osVersion": "26.5.23O471",
    }, "101", False, _INNERTUBE_UA),
    ("ANDROID_VR", {
        "clientName": "ANDROID_VR", "clientVersion": "1.61.48",
        "deviceMake": "Oculus", "deviceModel": "Quest 3",
        "androidSdkVersion": 32, "osName": "Android", "osVersion": "12L",
    }, "28", False, _INNERTUBE_UA),
    ("TVHTML5_SIMPLY_EMBEDDED_PLAYER", {
        "clientName": "TVHTML5_SIMPLY_EMBEDDED_PLAYER", "clientVersion": "2.0",
    }, "85", True, _INNERTUBE_UA),
    # Mismo último recurso que ytm-rs para canciones «Made for Kids»: visionOS
    # responde UNPLAYABLE y este cliente devuelve AAC directo sin PO token.
    ("IOS_PRODUCER", {
        "clientName": "IOS_PRODUCER", "clientVersion": "0.147.945",
        "deviceMake": "Apple", "deviceModel": "iPhone16,2",
        "osName": "iPhone", "osVersion": "18.3.2.22D82",
    }, "92", False, _IOS_PRODUCER_UA),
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


def _innertube_avg_bps(fmt: dict[str, Any]) -> int:
    """Bitrate promedio real en bps (evita que un pico inflado degrade ``medium`` a 48k)."""
    try:
        avg = int(fmt.get("averageBitrate") or 0)
    except (TypeError, ValueError):
        avg = 0
    if avg > 0:
        return avg
    try:
        return max(0, int(fmt.get("bitrate") or 0))
    except (TypeError, ValueError):
        return 0


def _innertube_quality_rank(fmt: dict[str, Any]) -> int:
    """Puntúa calidad perceptual real: da +12 kbps de ventaja a Opus (48 kHz) en empates."""
    mime = str(fmt.get("mimeType") or "").lower()
    bonus = 12_000 if ("opus" in mime or "webm" in mime) else 0
    return _innertube_avg_bps(fmt) + bonus


def _pick_innertube_audio(data: dict[str, Any], *, quality: str = "high") -> dict[str, Any] | None:
    """Elige el mejor audio con URL directa (sin ``signatureCipher``) de la respuesta del player."""
    from core.audio_quality import QUALITY_MAX_KBPS, normalize_quality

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
    tier = normalize_quality(quality, allow_auto=False, default="high")
    max_kbps = QUALITY_MAX_KBPS.get(tier)
    if max_kbps is not None:
        capped = [f for f in audios if 0 < _innertube_avg_bps(f) <= max_kbps * 1000]
        if capped:
            chosen = max(capped, key=_innertube_quality_rank)
        elif tier == "low":
            chosen = min(audios, key=lambda f: _innertube_avg_bps(f) or 10**9)
        else:
            chosen = max(audios, key=_innertube_quality_rank)
    else:
        chosen = max(audios, key=_innertube_quality_rank)
    mime = str(chosen.get("mimeType") or "")
    codec = mime.split("codecs=")[-1].strip().strip('"') if "codecs=" in mime else ""
    try:
        asr = int(chosen.get("audioSampleRate") or 0) or None
    except (TypeError, ValueError):
        asr = None
    avg_bps = _innertube_avg_bps(chosen)
    return {
        "url": str(chosen["url"]),
        "ext": "m4a" if "mp4" in mime else "webm" if "webm" in mime else "opus",
        "acodec": codec or ("mp4a.40.2" if "mp4" in mime else "opus"),
        "abr": int(round(avg_bps / 1000)) or None,
        "asr": asr,
        "itag": chosen.get("itag"),
        "lossless": False,
        "provider": "youtube",
    }


def _direct_innertube_audio_url(
    video_id: str,
    timeout_s: float,
    *,
    quality: str = "high",
) -> dict[str, Any] | None:
    """URL de audio directa vía Innertube para ``video_id``; ``None`` si ningún cliente la da."""
    request_timeout = max(2.0, min(6.0, float(timeout_s or 6)))
    try:
        with httpx.Client(
            timeout=request_timeout, follow_redirects=True, verify=shared_httpx_verify(),
        ) as client:
            visitor = _innertube_visitor_data(client)
            for _name, base_payload, client_id, embedded, client_ua in _INNERTUBE_CLIENTS:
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
                    "User-Agent": client_ua,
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
                picked = _pick_innertube_audio(data, quality=quality)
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


def _resolve_watch_url(
    watch_url: str,
    track: Any,
    *,
    is_direct: bool,
    timeout_s: int,
    jar: Any,
    is_ytmusic_song: bool = False,
    loose: bool = False,
    quality: str = "high",
) -> tuple[dict[str, Any] | None, str, bool]:
    """Intenta resolver un ``watch_url`` probando clientes y sin cookies primero."""
    from core.audio_quality import stream_format_selector

    last_error = ""
    ffmpeg_error = ""
    has_ffmpeg = bool(shutil.which("ffmpeg") or resolve_ffmpeg_path())
    needs_remux = _requires_ffmpeg_remux()
    allow_video = has_ffmpeg or not needs_remux
    fmt_selector = stream_format_selector(quality, allow_video=allow_video)

    # Ruta directa primero (reproducción): un POST Innertube suele dar la URL
    # en ~0,3 s frente a los ``extract_info`` en cascada de yt-dlp. Solo se
    # salta la validación estricta para directos, «Canciones» del catálogo y
    # el respaldo laxo; el resto valida con los datos del player y, si no
    # pasa, cae a las estrategias de yt-dlp de abajo.
    vid_match = re.search(r"[?&]v=([\w-]{11})", watch_url)
    if vid_match:
        direct = _direct_innertube_audio_url(vid_match.group(1), timeout_s, quality=quality)
        if direct:
            direct_ok = is_direct or is_ytmusic_song
            if not direct_ok:
                direct_ok = _accept_result(
                    track,
                    direct["title"],
                    direct["duration_s"],
                    [direct["author"]] if direct["author"] else None,
                    is_ytmusic_song=False,
                ) and not _reject_live(
                    {"duration": direct["duration_s"]},
                    int(getattr(track, "duration_ms", 0) or 0) // 1000,
                )
            if direct_ok:
                direct_url = str(direct["url"])
                direct_ext = str(direct["ext"] or "m4a").lower()
                if _needs_dash_remux() and _is_youtube_media_url(direct_url) and direct_ext in ("m4a", "mp4"):
                    if not has_ffmpeg:
                        logger.warning(
                            "Stream DASH (%s) descartado para %s: FFmpeg no está disponible en Windows",
                            direct_ext,
                            watch_url,
                        )
                        ffmpeg_error = "player.bar.stream_ffmpeg_windows"
                        last_error = ffmpeg_error
                        direct_ok = False
                    else:
                        cached_local = _cache_audio_stream(
                            watch_url,
                            direct_url,
                            direct_ext,
                            timeout_s=timeout_s,
                            quality=quality,
                        )
                        if cached_local:
                            direct_url = cached_local
                            direct_ext = Path(cached_local).suffix.lstrip(".").lower() or direct_ext
                        else:
                            direct_ok = False
                if direct_ok:
                    return {
                        "url": direct_url,
                        "ext": direct_ext,
                        "acodec": direct["acodec"],
                        "abr": direct["abr"],
                        "asr": direct.get("asr"),
                        "duration_ms": direct["duration_s"] * 1000
                        or int(getattr(track, "duration_ms", 0) or 0),
                        "webpage_url": watch_url,
                        "lossless": False,
                        "provider": "youtube",
                        "requested_quality": str(quality or "high").strip().lower(),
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
            "logger": YDL_QUIET_LOGGER,
        }
        try:
            _ensure_android_tls()
            with yt_dlp.YoutubeDL(opts) as ydl:
                if cookie_jar is not None:
                    ydl.cookiejar = cookie_jar
                info = ydl.extract_info(watch_url, download=False)
        except Exception as exc:  # yt-dlp lanza DownloadError y variantes
            msg_low = str(exc).lower()
            if any(
                token in msg_low
                for token in (
                    "failed to resolve",
                    "no address associated with hostname",
                    "name or service not known",
                    "temporary failure in name resolution",
                    "network is unreachable",
                    "getaddrinfo failed",
                    "failed to establish a new connection",
                )
            ):
                return None, "player.bar.stream_offline", False
            last_error = f"No se pudo resolver el stream: {exc}"
            continue

        if not isinstance(info, dict):
            last_error = "Respuesta inválida de yt-dlp"
            continue
        if _reject_live(info, int(getattr(track, "duration_ms", 0) or 0) // 1000):
            return None, "Directo o vídeo demasiado largo descartado", True
        if not is_direct:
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
        is_yt_media = _is_youtube_media_url(stream_url)

        if not is_yt_media:
            if not _verify_stream_url(stream_url):
                last_error = "URL de streaming rechazada o inaccesible"
                continue
        elif vcodec in ("none", ""):
            win_dash_m4a = _needs_dash_remux() and final_ext in ("m4a", "mp4")
            if win_dash_m4a and not has_ffmpeg:
                logger.warning(
                    "Stream DASH (%s) descartado para %s: FFmpeg no está disponible en Windows",
                    final_ext,
                    watch_url,
                )
                ffmpeg_error = "player.bar.stream_ffmpeg_windows"
                last_error = ffmpeg_error
                continue
            cached_local = _cache_audio_stream(
                watch_url,
                stream_url,
                final_ext,
                http_headers=chosen.get("http_headers") or info.get("http_headers"),
                clients=clients,
                cookie_jar=cookie_jar,
                fmt_selector=fmt_selector,
                timeout_s=timeout_s,
                quality=quality,
            )
            if cached_local:
                final_url = cached_local
                final_ext = Path(cached_local).suffix.lstrip(".").lower() or final_ext
            elif win_dash_m4a:
                last_error = "No se pudo preparar el audio de YouTube en Windows"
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
            "lossless": False,
            "provider": "youtube",
            "requested_quality": str(quality or "high").strip().lower(),
            "error": "",
        }, "", False

    return None, ffmpeg_error or last_error, False


def resolve_stream_info(
    track: Any,
    timeout_s: int = 20,
    *,
    force_refresh: bool = False,
    quality: str = "high",
) -> dict[str, Any]:
    """Resuelve una URL directa de audio en YouTube sin descargar el archivo.

    Síncrono: el caller debe invocarlo dentro de ``asyncio.to_thread``.
    """
    vid = _youtube_video_id(track)
    cache_key = _stream_cache_key(track, vid, quality=quality)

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
                # mejor disponible para escuchar ahora (vídeo oficial, lyric o
                # «Canción» de YouTube Music con otro crédito/título traducido).
                loose_entries = _loose_playback_entries(track, timeout_s)
                best = _loose_best_entry(track, loose_entries)
                if best is None:
                    return {
                        "url": "",
                        "error": search.get("error") or "Sin resultados en YouTube",
                        "needs_review": True,
                    }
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
                    quality=quality,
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
