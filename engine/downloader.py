"""
Motor de Descargas de Audio (yt-dlp).
Descripción: Implementa la descarga de audio de pistas de playlist usando
            `yt-dlp` como librería Python. Para cada pista se busca la
            coincidencia en YouTube y se descarga solo audio, nunca video.

Estrategia de Resolución:
    Las playlists de origen (Apple Music, Spotify, YouTube Music) no se
    descargan desde sus propias fuentes. Cada pista se resuelve buscando
    una coincidencia equivalente en YouTube con `ytsearch`, igual que hacen
    los clientes de referencia: se transfiere el *contenido*, no el archivo
    original de la plataforma.

    1. Si la pista ya es de YouTube Music y tiene `source_url`, se usa ese
       video directamente: es la misma grabación, sin búsqueda.
    2. Si no, se construye una consulta "artista título" y se piden los
       mejores resultados (`ytsearch5:`) con `extract_flat` para no pagar la
       extracción completa dos veces (búsqueda en `engine/download_search.py`).
    3. Se elige el que coincide en título, artista y duración; se descartan
       directos y videos de más de 20 minutos.

Estrategia de Descarga:
    - Solo audio: `FFmpegExtractAudio` convierte el contenedor descargado al
      formato pedido. El cliente `android` entrega un contenedor con audio
      porque la sesión SABR oculta los formatos de audio puro.
    - Metadatos: los tags se escriben con `write_audio_metadata` (mutagen)
      usando los datos reales de la playlist. No se usa `FFmpegMetadata`
      porque vuelca la descripción completa del video en los tags.
    - Portada: se descarga el thumbnail y se incrusta con mutagen cuando el
      contenedor lo admite (mp3/m4a/flac); la imagen temporal se borra.
    - Renombrado atómico: se descarga a `<destino>.temp` y solo se renombra
      al nombre final si supera DOWNLOAD_MIN_BYTES. Nunca queda un archivo
      corrupto visible con nombre definitivo.

Concurrencia:
    `yt_dlp` es bloqueante. Todas las llamadas se ejecutan con
    `asyncio.to_thread` desde la capa de estado, nunca en el event loop de
    la UI. Este módulo es síncrono a propósito: expone funciones puras que
    el caller despacha a un hilo.

Autor: Melomaniac Team
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
import os
import shutil
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

import yt_dlp

from core.config import (
    ANDROID_AUDIO_FORMAT,
    AUDIO_BITRATES,
    DEFAULT_AUDIO_FORMAT,
    DOWNLOAD_MIN_BYTES,
    YTDLP_STREAM_PLAYER_CLIENTS,
)
from core.models import Track
from engine.download_cookies import YDL_QUIET_LOGGER, _apply_cookie_jar, _load_cookie_jar
from engine.download_paths import (
    _target_stem,
    ffmpeg_available,
    read_playlist_manifest,
    resolve_download_dir,
    resolve_ffmpeg_path,
    sanitize_filename,
    write_playlist_manifest,
)
from engine.download_search import (
    MAX_VIDEO_DURATION_S,
    _probe_video_info,
    _reject_live,
    _youtube_video_id,
    search_candidates,
)

__all__ = [
    "DownloadResult",
    "DownloadError",
    "DOWNLOAD_ERROR_NO_FFMPEG",
    "DOWNLOAD_SKIPPED",
    "ffmpeg_available",
    "read_playlist_manifest",
    "resolve_download_dir",
    "sanitize_filename",
    "write_playlist_manifest",
    "build_audio_opts",
    "search_video_id",
    "download_audio",
    "export_playlist_audio_files",
]

# Código de error reutilizable por la UI para distinguir la falta de FFmpeg
# de un fallo de red. ``DownloadResult.error`` lleva el texto legible.
DOWNLOAD_ERROR_NO_FFMPEG = "NO_FFMPEG"
# Pausa solicitada por el usuario. El ``.part`` se conserva para reanudar.
DOWNLOAD_PAUSED = "PAUSED"


class DownloadPaused(Exception):
    """Se lanza desde el progress hook para abortar sin borrar el ``.part``.

    ``yt-dlp`` no expone una pausa: la única forma de detener la pista en
    curso es abortar. Al no limpiar los temporales, la siguiente llamada con
    ``continuedl`` reanuda desde el byte donde se quedó.
    """
# Código de éxito con matiz: el archivo ya existía y se conservó tal cual.
DOWNLOAD_SKIPPED = "SKIPPED"


class DownloadError(RuntimeError):
    """Fallo de descarga con un motivo legible por la UI."""


@dataclass
class DownloadResult:
    """Resultado de intentar descargar una pista.

    Attributes:
        ok: True solo si el archivo final existe y supera el tamaño mínimo.
        path: Ruta absoluta del archivo de audio descargado.
        title: Título del video elegido en YouTube.
        video_id: ID del video usado como fuente.
        error: Motivo legible cuando ``ok`` es False.
        code: Código estable del fallo (``NO_FFMPEG``) para decisiones de UI;
            vacío cuando no hay uno específico.
        duration_s: Duración del video en segundos, si se conoce.
    """

    ok: bool = False
    path: str = ""
    title: str = ""
    video_id: str = ""
    error: str = ""
    code: str = ""
    duration_s: int = 0
    skipped: bool = False


_STEM_LOCKS_GUARD = threading.Lock()
_STEM_LOCKS: dict[tuple[str, str], tuple[threading.Lock, int]] = {}


@contextmanager
def _acquire_stem_lock(target_dir: Path, stem: str):
    """Serializa descargas simultáneas que comparten carpeta y stem destino."""
    key = (str(target_dir), stem)
    with _STEM_LOCKS_GUARD:
        lock, refs = _STEM_LOCKS.get(key, (threading.Lock(), 0))
        _STEM_LOCKS[key] = (lock, refs + 1)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()
        with _STEM_LOCKS_GUARD:
            cur = _STEM_LOCKS.get(key)
            if cur is not None:
                cur_lock, cur_refs = cur
                if cur_refs <= 1:
                    _STEM_LOCKS.pop(key, None)
                else:
                    _STEM_LOCKS[key] = (cur_lock, cur_refs - 1)


# ──────────────────────────────────────────────────────────────────────
# Opciones de yt-dlp
# ──────────────────────────────────────────────────────────────────────

def _allow_native_download_without_ffmpeg() -> bool:
    """En Android (SELinux noexec) permite descargar m4a nativo sin postprocesador FFmpeg."""
    from core.platform import is_android

    return is_android()


def build_audio_opts(
    out_stem: str,
    audio_format: str = DEFAULT_AUDIO_FORMAT,
    *,
    progress_hook: Optional[Callable[[dict], None]] = None,
    cookies: bool = True,
    no_ffmpeg: bool = False,
    quality: str = "high",
) -> dict[str, Any]:
    """Arma el diccionario de opciones de ``YoutubeDL`` para una pista.

    Args:
        out_stem: Nombre base sin extensión del archivo destino.
        audio_format: ``mp3``, ``m4a``, ``opus``, ``flac`` o ``wav``.
        progress_hook: Callback opcional con el dict de progreso de yt-dlp.
        cookies: Si es True intenta cargar la sesión de ``browser.json``.

    Returns:
        Opciones listas para ``YoutubeDL(opts)``. El ``outtmpl`` usa un
        sufijo ``.temp`` para que el renombrado final sea atómico.
    """
    fmt = (audio_format or DEFAULT_AUDIO_FORMAT).lower().lstrip(".")
    if fmt not in AUDIO_BITRATES:
        fmt = DEFAULT_AUDIO_FORMAT

    from core.audio_quality import download_format_selector, download_preferred_bitrate

    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "noprogress": True,
        "logger": YDL_QUIET_LOGGER,
        "socket_timeout": 30,
        "retries": 3,
        "fragment_retries": 3,
        "format": download_format_selector(quality, no_ffmpeg=no_ffmpeg),
        "outtmpl": f"{out_stem}.temp",
        "extractor_args": {"youtube": {"player_client": list(YTDLP_STREAM_PLAYER_CLIENTS)}},
        # Solo se extrae el audio. Los tags se escriben después con mutagen
        # usando los metadatos reales de la playlist: FFmpegMetadata vuelca la
        # descripción completa del video en `description`/`synopsis`, ruido
        # que no corresponde a una pista musical.
        "postprocessors": (
            []
            if no_ffmpeg
            else [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": fmt,
                    "preferredquality": download_preferred_bitrate(quality, fmt),
                },
            ]
        ),
        "overwrites": True,
        # Reanudar desde el ``.part`` es lo que hace útil la pausa. El nombre
        # temporal es estable por pista (incluye el PID), así que una pista
        # pausada y reanudada sigue escribiendo el mismo archivo.
        "continuedl": True,
    }
    ffmpeg_path = None if no_ffmpeg else resolve_ffmpeg_path()
    if ffmpeg_path:
        opts["ffmpeg_location"] = os.path.dirname(ffmpeg_path)
    if progress_hook is not None:
        opts["progress_hooks"] = [progress_hook]
    if cookies:
        jar = _load_cookie_jar()
        if jar is not None:
            opts["_cookie_jar"] = jar
    return opts


def search_video_id(track: Any, timeout_s: int = 30) -> DownloadResult:
    """Resuelve el video de YouTube para una pista, sin descargar.

    Si la pista viene de YouTube Music y trae ``source_url``, se reutiliza
    ese ID *solo si su duración encaja*: es la misma grabación y no hace
    falta buscar. En cualquier otro caso se consulta ``ytsearch5:`` con
    ``extract_flat`` y se elige el mejor resultado, no el primero.

    Elegir el primero era el fallo de origen: el primer hit de YouTube suele
    ser el vídeo oficial, el lyric video o un live, y cualquiera de los tres
    es peor que la pista del álbum.
    """
    direct_id = _youtube_video_id(track)
    if direct_id:
        track_dur_s = int(getattr(track, "duration_ms", 0) or 0) // 1000
        if track_dur_s > MAX_VIDEO_DURATION_S:
            return DownloadResult(
                ok=False,
                error="Directo o vídeo demasiado largo descartado",
            )
        info = _probe_video_info(direct_id, timeout_s)
        if info is not None:
            if _reject_live(info):
                return DownloadResult(
                    ok=False,
                    error="Directo o vídeo demasiado largo descartado",
                )
            return DownloadResult(
                ok=True,
                video_id=direct_id,
                title=str(info.get("title") or getattr(track, "name", "") or ""),
                duration_s=int(info.get("duration") or 0),
            )
        return DownloadResult(
            ok=True, video_id=direct_id, title=str(getattr(track, "name", "") or "")
        )

    found = search_candidates(track, timeout_s)
    if found["error"]:
        return DownloadResult(ok=False, error=found["error"])

    best = found["candidates"][0]
    return DownloadResult(
        ok=True,
        video_id=str(best.get("video_id") or ""),
        title=str(best.get("title") or ""),
        duration_s=int(best.get("duration_s") or 0),
    )


# ──────────────────────────────────────────────────────────────────────
# Descarga
# ──────────────────────────────────────────────────────────────────────

def _finalize_temp_file(temp_path: Path, final_path: Path) -> bool:
    """Renombra ``.temp`` a la extensión final solo si el archivo es válido."""
    try:
        size = temp_path.stat().st_size
    except OSError:
        return False
    if size < DOWNLOAD_MIN_BYTES:
        try:
            temp_path.unlink()
        except OSError:
            pass
        return False
    try:
        if final_path.exists():
            final_path.unlink()
        os.replace(temp_path, final_path)
        return True
    except OSError:
        return False


def _fragment_representation(info: dict, fmt: str, use_cookies: bool) -> str:
    """Identifica un manifiesto DASH nativo con fragmentos enumerados."""
    fragments = info.get("fragments")
    if info.get("protocol") != "http_dash_segments" or not fragments or info.get("is_live"):
        return ""
    from urllib.parse import urlsplit

    layout = []
    for fragment in fragments:
        path = urlsplit(fragment.get("url") or fragment.get("path") or "").path
        if not path:
            return ""
        layout.append((path, fragment.get("duration"), fragment.get("index")))
    fields = (info.get("id"), info.get("format_id"), info.get("ext"),
              info.get("acodec"), info.get("asr"), fmt, use_cookies, layout)
    if not fields[0] or not fields[1]:
        return ""
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def _attempt_download(
    track: Any,
    url: str,
    temp_stem: Path,
    final_path: Path,
    fmt: str,
    *,
    use_cookies: bool,
    progress_hook: Optional[Callable[[dict], None]],
    embed_thumbnail: bool,
    timeout_s: int,
    artwork_fetcher: Optional[Callable[[Any], bytes | None]] = None,
    pause_event: Optional[Any] = None,
    lyrics_fetcher: Optional[Callable[[Any], Any]] = None,
    save_lrc: bool = False,
    embed_lyrics: bool = False,
    mp4_lyrics_mode: str = "lrc",
    no_ffmpeg: bool = False,
    durable: bool = False,
    quality: str = "high",
) -> DownloadResult:
    """Ejecuta un intento de descarga con o sin sesión autenticada.

    La sesión de YouTube Music tiene activo el experimento SABR, que oculta
    los formatos de audio puro. Por eso el intento sin cookies es el que
    entrega el contenedor 18 con audio; el intento con cookies sirve como
    respaldo cuando el anónimo es rechazado por límite de peticiones.

    Si ``pause_event`` está activo al llegar un progreso, se lanza
    ``DownloadPaused`` y los temporales se conservan para reanudar.
    """
    opts = build_audio_opts(
        str(temp_stem),
        fmt,
        progress_hook=progress_hook,
        cookies=use_cookies,
        no_ffmpeg=no_ffmpeg,
        quality=quality,
    )
    opts["socket_timeout"] = timeout_s
    if durable:
        # Sin un validador remoto persistido no se pueden concatenar bytes
        # de dos respuestas HTTP. Cada intento durable usa su propio parcial.
        opts["continuedl"] = False
    # ``embed_thumbnail`` y ``convert_thumbnails`` no son claves de YoutubeDL
    # (solo se lee ``writethumbnail``); la incrustación real la hace mutagen.
    if embed_thumbnail:
        opts["writethumbnail"] = True

    def _pause_hook(info: dict) -> None:
        # Corre dentro del hilo de yt-dlp. Abortar desde aquí es lo único que
        # detiene la pista en curso sin esperar a que termine.
        if pause_event is not None and pause_event.is_set():
            raise DownloadPaused()
        if progress_hook is not None:
            progress_hook(info)

    if pause_event is not None:
        opts["progress_hooks"] = [_pause_hook]

    try:
        from core.platform import ensure_android_ca_bundle, is_android

        if is_android():
            ensure_android_ca_bundle()
        with yt_dlp.YoutubeDL(opts) as ydl:
            _apply_cookie_jar(ydl, opts)
            if durable:
                from yt_dlp.postprocessor.common import PostProcessor

                original_attempt = temp_stem.parent
                stage = original_attempt.parent
                # El PP «video» se ejecuta antes de preparar el nombre de
                # archivo y recibe el formato elegido por el extractor.
                ydl.params["outtmpl"] = {
                    "default": str(stage / "%(melomaniac_partial)s" / f"{temp_stem.name}.temp"),
                }

                class _SelectPartial(PostProcessor):
                    def run(self, info_dict):
                        nonlocal temp_stem
                        representation = _fragment_representation(info_dict, fmt, use_cookies)
                        attempt = stage / f"dash-{representation}" if representation else original_attempt
                        temp_stem = attempt / temp_stem.name
                        info_dict["melomaniac_partial"] = attempt.name
                        ydl.params["continuedl"] = bool(representation)
                        return [], info_dict

                ydl.add_post_processor(_SelectPartial(ydl), when="video")
            info = ydl.extract_info(url, download=True)
    except DownloadPaused:
        # No se limpian los temporales: el ``.part`` es el progreso guardado.
        return DownloadResult(ok=False, error="Pausada por el usuario", code=DOWNLOAD_PAUSED)
    except Exception as exc:  # yt-dlp lanza DownloadError y variantes
        if pause_event is not None and pause_event.is_set():
            # yt-dlp envuelve la excepción del hook; el evento manda.
            return DownloadResult(ok=False, error="Pausada por el usuario", code=DOWNLOAD_PAUSED)
        if not durable:
            _cleanup_temp_files(temp_stem)
        return DownloadResult(ok=False, error=f"Descarga fallida: {exc}")

    produced_files = _list_produced_files(temp_stem)
    produced = _find_produced_file(temp_stem)
    if produced is None or produced.name.endswith((".part", ".ytdl", ".tmp")):
        if not durable:
            _cleanup_temp_files(temp_stem)
        return DownloadResult(ok=False, error="yt-dlp no generó archivo de audio")

    if no_ffmpeg and not _is_mp4_container(produced):
        _cleanup_temp_files(temp_stem)
        return DownloadResult(ok=False, error="downloads.ffmpeg.native_m4a_only")

    artwork = (
        _resolve_artwork(track, produced_files, fetcher=artwork_fetcher)
        if embed_thumbnail
        else None
    )

    if not _finalize_temp_file(produced, final_path):
        _cleanup_temp_files(temp_stem)
        return DownloadResult(ok=False, error="Archivo descargado inválido o vacío")

    # Los tags del video no son los de la playlist: se corrigen aquí con los
    # datos originales. Si falla, el archivo ya está guardado y sirve igual.
    _apply_playlist_metadata(track, final_path, artwork)
    _write_sidecar_if_needed(final_path, artwork)
    _apply_lyrics(
        track,
        final_path,
        lyrics_fetcher,
        save_lrc=save_lrc,
        embed_lyrics=embed_lyrics,
        mp4_lyrics_mode=mp4_lyrics_mode,
    )
    if durable:
        from mutagen import File as AudioFile

        try:
            audio = AudioFile(final_path)
            if audio is None or float(getattr(audio.info, "length", 0)) <= 0:
                return DownloadResult(ok=False, error="No se pudo verificar el audio")
            with final_path.open("r+b") as handle:
                os.fsync(handle.fileno())
        except Exception:
            return DownloadResult(ok=False, error="No se pudo verificar el audio")
    _cleanup_temp_files(temp_stem)

    title = str((info or {}).get("title") or "")
    return DownloadResult(
        ok=True,
        path=str(final_path),
        title=title,
        duration_s=int((info or {}).get("duration") or 0),
    )


_DIRECT_TAGGABLE_FORMATS = frozenset({"flac", "m4a", "mp3", "opus", "wav"})


def _verified_direct_length(
    path: Path, ext: str, track: Any, direct_stream: Any
) -> tuple[float, str]:
    """Comprueba con Mutagen lo bajado; devuelve ``(segundos, "")`` o ``(0, motivo)``.

    Se elige el parser por la extensión anunciada (el temporal acaba en ``.tmp``),
    así que un contenedor distinto falla aquí.
    """
    from mutagen.flac import FLAC
    from mutagen.mp3 import MP3
    from mutagen.mp4 import MP4
    from mutagen.oggopus import OggOpus
    from mutagen.wave import WAVE

    def _field(name: str) -> Any:
        if isinstance(direct_stream, dict):
            return direct_stream.get(name)
        return getattr(direct_stream, name, None)

    try:
        with path.open("rb") as fh:
            head = fh.read(12)
        # El parser MP3 busca tramas en cualquier parte: descartar otras firmas.
        if ext == "mp3" and (head.startswith((b"fLaC", b"OggS", b"RIFF")) or head[4:8] == b"ftyp"):
            raise ValueError("firma ajena")
        parser = {"flac": FLAC, "mp3": MP3, "m4a": MP4, "opus": OggOpus, "wav": WAVE}[ext]
        info = parser(path).info
        length = float(info.length)
        if length <= 0 or getattr(info, "sketchy", False):
            raise ValueError("sin audio")
    except Exception:
        return 0.0, f"La extensión no entregó un {ext} válido"
    codec = str(getattr(info, "codec", "") or "").lower()
    if _field("lossless") and codec.startswith("mp4a"):
        return 0.0, "La extensión anunció lossless y entregó AAC"
    expected = int(getattr(track, "duration_ms", 0) or 0) / 1000.0
    tolerance = max(5.0, expected * 0.05, float(_field("duration_tolerance_s") or 0.0))
    if expected > 0 and abs(length - expected) > tolerance:
        return 0.0, f"Duración incorrecta: {length:.0f} s en vez de {expected:.0f} s"
    return length, ""


def _attempt_direct_http_download(
    track: Any,
    direct_stream: Any,
    temp_stem: Path,
    final_path: Path,
    *,
    progress_hook: Optional[Callable[[dict], None]] = None,
    embed_thumbnail: bool = True,
    timeout_s: int = 60,
    artwork_fetcher: Optional[Callable[[Any], bytes | None]] = None,
    pause_event: Optional[Any] = None,
    lyrics_fetcher: Optional[Callable[[Any], Any]] = None,
    save_lrc: bool = False,
    embed_lyrics: bool = False,
    mp4_lyrics_mode: str = "lrc",
    durable: bool = False,
    http_client: Any = None,
) -> DownloadResult:
    """Descarga un audio HTTP directo de una extensión sin FFmpeg y aplica tags con Mutagen."""
    import httpx
    from core.platform import shared_httpx_verify

    url = str(
        direct_stream.get("url")
        if isinstance(direct_stream, dict)
        else getattr(direct_stream, "url", "")
    ).strip()
    headers = dict(
        (
            direct_stream.get("headers")
            if isinstance(direct_stream, dict)
            else getattr(direct_stream, "headers", None)
        )
        or {}
    )
    if not url:
        return DownloadResult(ok=False, error="Extensión devolvió URL vacía")

    part_path = Path(f"{temp_stem}.direct.tmp")
    owns_client = http_client is None
    client = http_client or httpx.Client(
        timeout=max(10.0, float(timeout_s)),
        follow_redirects=True,
        verify=shared_httpx_verify(),
    )
    try:
        with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code not in (200, 206):
                return DownloadResult(ok=False, error=f"Extensión devolvió HTTP {resp.status_code}")
            ctype = str(resp.headers.get("content-type") or "").lower()
            if "text/html" in ctype or "application/xhtml" in ctype:
                return DownloadResult(ok=False, error="Extensión devolvió HTML en vez de audio")
            total_bytes = 0
            try:
                total_bytes = int(resp.headers.get("content-length") or 0)
            except (TypeError, ValueError):
                total_bytes = 0
            downloaded = 0
            first_chunk = True
            # 1,5 MB/s cubre 24 bit/192 kHz: más que eso no es esta canción.
            seconds = int(getattr(track, "duration_ms", 0) or 0) / 1000
            max_bytes = max(300 * 1024 * 1024, int(seconds * 1_500_000))
            with part_path.open("wb") as fh:
                for chunk in resp.iter_bytes(chunk_size=65536):
                    if downloaded > max_bytes:
                        raise ValueError("el archivo es demasiado grande para esta pista")
                    if pause_event is not None and pause_event.is_set():
                        return DownloadResult(ok=False, error="Descarga pausada", code=DOWNLOAD_PAUSED)
                    if not chunk:
                        continue
                    if first_chunk:
                        first_chunk = False
                        head = chunk[:64].lstrip().lower()
                        if head.startswith((b"<!doctype html", b"<html")):
                            return DownloadResult(ok=False, error="Extensión devolvió HTML en vez de audio")
                    fh.write(chunk)
                    downloaded += len(chunk)
                    if progress_hook is not None:
                        try:
                            progress_hook(
                                {
                                    "status": "downloading",
                                    "downloaded_bytes": downloaded,
                                    "total_bytes": total_bytes or downloaded,
                                }
                            )
                        except Exception:
                            pass
    except Exception as exc:
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass
        return DownloadResult(ok=False, error=f"Descarga directa fallida: {exc}")
    finally:
        if owns_client:
            client.close()

    # Antes de darle el nombre final (y de pisar un archivo bueno).
    length, problem = _verified_direct_length(
        part_path, final_path.suffix.lower().lstrip("."), track, direct_stream
    )
    if problem or not _finalize_temp_file(part_path, final_path):
        try:
            part_path.unlink(missing_ok=True)
        except OSError:
            pass
        return DownloadResult(ok=False, error=problem or "Archivo descargado inválido o vacío")

    artwork = _resolve_artwork(track, [], fetcher=artwork_fetcher) if embed_thumbnail else None
    _apply_playlist_metadata(track, final_path, artwork)
    _write_sidecar_if_needed(final_path, artwork)
    _apply_lyrics(
        track,
        final_path,
        lyrics_fetcher,
        save_lrc=save_lrc,
        embed_lyrics=embed_lyrics,
        mp4_lyrics_mode=mp4_lyrics_mode,
    )
    if durable:
        from mutagen import File as AudioFile

        try:
            audio = AudioFile(final_path)
            if audio is None or float(getattr(audio.info, "length", 0)) <= 0:
                return DownloadResult(ok=False, error="No se pudo verificar el audio")
            with final_path.open("r+b") as handle:
                os.fsync(handle.fileno())
        except Exception:
            return DownloadResult(ok=False, error="No se pudo verificar el audio")

    if progress_hook is not None:
        try:
            size = final_path.stat().st_size
            progress_hook({"status": "finished", "downloaded_bytes": size, "total_bytes": size})
        except Exception:
            pass

    return DownloadResult(
        ok=True,
        path=str(final_path),
        title=str(getattr(track, "name", "") or ""),
        duration_s=int(round(length)),
    )


def download_audio(
    track: Any,
    *,
    destination_dir: Path | str | None = None,
    audio_format: str = DEFAULT_AUDIO_FORMAT,
    video_id: str = "",
    progress_hook: Optional[Callable[[dict], None]] = None,
    embed_thumbnail: bool = True,
    timeout_s: int = 60,
    artwork_fetcher: Optional[Callable[[Any], bytes | None]] = None,
    skip_existing: bool = True,
    pause_event: Optional[Any] = None,
    lyrics_fetcher: Optional[Callable[[Any], Any]] = None,
    save_lrc: bool = False,
    embed_lyrics: bool = False,
    mp4_lyrics_mode: str = "lrc",
    staging_dir: Path | None = None,
    on_resolved: Optional[Callable[[str], None]] = None,
    quality: str = "high",
    direct_stream_resolver: Optional[Callable[[Any, str], Any]] = None,
) -> DownloadResult:
    """Descarga el audio de una pista y devuelve la ruta final.

    Es síncrona y bloqueante: el caller debe despacharla con
    ``asyncio.to_thread``. Nunca llama a la UI.

    Cascada de intentos:
        1. Sin cookies. Es el camino que funciona con la sesión SABR activa,
           porque el cliente ``android`` anónimo sí expone el formato 18.
        2. Con cookies de ``config/browser.json`` en memoria, solo si el
           primero falló. Sirve cuando el anónimo topa con un límite.

    Args:
        track: ``Track`` con ``name``, ``artist`` y opcionalmente
            ``source_url``/``duration_ms``.
        destination_dir: Directorio destino. Por defecto usa
            ``resolve_download_dir()``.
        audio_format: Formato de salida entre ``AUDIO_BITRATES``.
        video_id: ID ya resuelto; si está vacío se busca con
            ``search_video_id``.
        progress_hook: Callback de progreso de yt-dlp.
        embed_thumbnail: Incrusta la portada cuando el contenedor lo admite.
        timeout_s: Timeout de red por petición.
        artwork_fetcher: Callable ``(track) -> bytes | None`` que resuelve la
            portada por la cadena de proveedores. Se inyecta desde
            ``core/state`` porque ``engine`` no puede importar ``services``.
            Si es ``None`` o devuelve vacío, se usa la cadena local.

    Returns:
        ``DownloadResult`` con ``ok=True`` y la ruta final, o ``ok=False``
        con un motivo legible. Nunca deja archivos ``.temp`` visibles.
    """
    requested_fmt = (audio_format or DEFAULT_AUDIO_FORMAT).lower().lstrip(".")
    if requested_fmt not in AUDIO_BITRATES:
        requested_fmt = DEFAULT_AUDIO_FORMAT
    fmt = requested_fmt

    if staging_dir is not None and destination_dir is not None:
        target_dir = Path(destination_dir)
        target_dir.mkdir(parents=True, exist_ok=True)
    else:
        target_dir = resolve_download_dir(destination_dir)
    stem = _target_stem(track)

    # 1. Ruta directa sin FFmpeg vía extensión declarativa (funciona igual en Android y PC)
    if direct_stream_resolver is not None and not video_id:
        try:
            direct_stream = direct_stream_resolver(track, quality)
        except Exception:
            direct_stream = None
        if direct_stream is not None:
            can_dl = bool(
                direct_stream.get("can_download", True)
                if isinstance(direct_stream, dict)
                else getattr(direct_stream, "can_download", True)
            )
            direct_ext = str(
                direct_stream.get("ext")
                if isinstance(direct_stream, dict)
                else getattr(direct_stream, "ext", "")
            ).strip().lower().lstrip(".")
            if can_dl and direct_ext in _DIRECT_TAGGABLE_FORMATS and (
                direct_ext == requested_fmt or str(quality or "").strip().lower() == "lossless"
            ):
                direct_final = target_dir / f"{stem}.{direct_ext}"
                with _acquire_stem_lock(target_dir, stem):
                    if skip_existing and direct_final.is_file():
                        try:
                            dsize = direct_final.stat().st_size
                        except OSError:
                            dsize = 0
                        if dsize >= DOWNLOAD_MIN_BYTES:
                            return DownloadResult(
                                ok=True,
                                path=str(direct_final),
                                title=str(getattr(track, "name", "") or ""),
                                code=DOWNLOAD_SKIPPED,
                                skipped=True,
                            )
                    if staging_dir is None:
                        direct_temp = target_dir / f".{stem}.{os.getpid()}"
                        direct_dest = direct_final
                    else:
                        staging_dir.mkdir(parents=True, exist_ok=True)
                        direct_temp = Path(tempfile.mkdtemp(dir=staging_dir)) / "source"
                        direct_dest = staging_dir / direct_final.name
                    direct_res = _attempt_direct_http_download(
                        track,
                        direct_stream,
                        direct_temp,
                        direct_dest,
                        progress_hook=progress_hook,
                        embed_thumbnail=embed_thumbnail,
                        timeout_s=timeout_s,
                        artwork_fetcher=artwork_fetcher,
                        pause_event=pause_event,
                        lyrics_fetcher=lyrics_fetcher,
                        save_lrc=save_lrc,
                        embed_lyrics=embed_lyrics,
                        mp4_lyrics_mode=mp4_lyrics_mode,
                        durable=staging_dir is not None,
                    )
                    if direct_res.ok or direct_res.code == DOWNLOAD_PAUSED:
                        return direct_res

    # FFmpegExtractAudio lo necesita para transcodificar en escritorio. En Android
    # (sin FFmpeg por SELinux noexec) se descarga el stream m4a nativo y Mutagen
    # escribe tags + portada directamente.
    native_no_ffmpeg = _allow_native_download_without_ffmpeg()
    if native_no_ffmpeg:
        fmt = ANDROID_AUDIO_FORMAT
    elif not ffmpeg_available():
        return DownloadResult(
            ok=False,
            error="FFmpeg no está instalado o no está en PATH",
            code=DOWNLOAD_ERROR_NO_FFMPEG,
        )

    final_path = target_dir / f"{stem}.{fmt}"

    with _acquire_stem_lock(target_dir, stem):
        # «Omitir existentes»: sin esto la cola vuelve a descargar, busca en
        # YouTube y sobrescribe en silencio un archivo que ya estaba bien.
        if skip_existing and final_path.is_file():
            try:
                size = final_path.stat().st_size
            except OSError:
                size = 0
            if size >= DOWNLOAD_MIN_BYTES:
                return DownloadResult(
                    ok=True,
                    path=str(final_path),
                    title=str(getattr(track, "name", "") or ""),
                    code=DOWNLOAD_SKIPPED,
                    skipped=True,
                )

        if staging_dir is None:
            _cleanup_stale_part_files(target_dir, stem)
            temp_stem = target_dir / f".{stem}.{os.getpid()}"
        else:
            staging_dir.mkdir(parents=True, exist_ok=True)
            attempt_dir = Path(tempfile.mkdtemp(dir=staging_dir))
            temp_stem = attempt_dir / "source"
            final_path = staging_dir / final_path.name

        if video_id:
            resolved_id = video_id
            search_err = ""
        else:
            search_res = search_video_id(track)
            resolved_id = search_res.video_id
            search_err = search_res.error
        if not resolved_id:
            return DownloadResult(ok=False, error=search_err or "Sin coincidencia en YouTube")

        if on_resolved is not None:
            on_resolved(resolved_id)
        url = f"https://www.youtube.com/watch?v={resolved_id}"

        result = _attempt_download(
            track, url, temp_stem, final_path, fmt,
            use_cookies=False,
            progress_hook=progress_hook,
            embed_thumbnail=embed_thumbnail,
            timeout_s=timeout_s,
            artwork_fetcher=artwork_fetcher,
            pause_event=pause_event,
            lyrics_fetcher=lyrics_fetcher,
            save_lrc=save_lrc,
            embed_lyrics=embed_lyrics,
            mp4_lyrics_mode=mp4_lyrics_mode,
            no_ffmpeg=native_no_ffmpeg,
            durable=staging_dir is not None,
            quality=quality,
        )
        if not result.ok and result.code == DOWNLOAD_PAUSED:
            # Reintentar con cookies reiniciaría la descarga: la pausa manda.
            result.video_id = resolved_id
            return result
        if not result.ok and _load_cookie_jar() is not None:
            # El primer error puede ser un límite anónimo; con sesión cambia el
            # conjunto de formatos disponibles y a veces resuelve.
            if staging_dir is not None:
                temp_stem = Path(tempfile.mkdtemp(dir=staging_dir)) / "source"
            retry = _attempt_download(
                track, url, temp_stem, final_path, fmt,
                use_cookies=True,
                progress_hook=progress_hook,
                embed_thumbnail=embed_thumbnail,
                timeout_s=timeout_s,
                artwork_fetcher=artwork_fetcher,
                pause_event=pause_event,
                lyrics_fetcher=lyrics_fetcher,
                save_lrc=save_lrc,
                embed_lyrics=embed_lyrics,
                mp4_lyrics_mode=mp4_lyrics_mode,
                no_ffmpeg=native_no_ffmpeg,
                durable=staging_dir is not None,
                quality=quality,
            )
            if retry.ok or retry.code == DOWNLOAD_PAUSED:
                result = retry

        result.video_id = resolved_id
        return result


def _artifact_artist_from_filename(audio_path: Path) -> str:
    """Deriva un artista plausible de ``"Artista - Título.ext"``.

    Solo se usa cuando el ``Track`` no trae artista ni ``album_artist``. Si
    el nombre no sigue el patrón, devuelve cadena vacía y el tag del vídeo
    se deja como esté en vez de escribirse vacío.
    """
    stem = audio_path.stem.strip()
    if " - " not in stem:
        return ""
    return stem.split(" - ", 1)[0].strip()


def _resolve_artist(track: Any, audio_path: Path) -> tuple[str, str]:
    """Devuelve ``(artist, album_artist)`` con el mejor dato disponible.

    Prioriza los campos del ``Track``, cae al nombre del archivo y por
    último deja vacío para que ``write_audio_metadata`` no sobrescriba un
    tag existente con una cadena vacía.
    """
    artist = str(getattr(track, "artist", "") or "").strip()
    album_artist = str(getattr(track, "album_artist", "") or "").strip()
    if not artist:
        artist = album_artist or _artifact_artist_from_filename(audio_path)
    if not album_artist:
        album_artist = artist
    return artist, album_artist


def _apply_playlist_metadata(track: Any, audio_path: Path, artwork: bytes | None) -> bool:
    """Corrige los tags con los datos reales de la playlist.

    ``yt-dlp`` escribe el título del video ("... Official Video (4K
    Remaster)"), que no es el nombre de la pista. Aquí se sobrescribe con
    los campos del ``Track`` original usando ``write_audio_metadata`` de
    ``engine.audio_metadata`` (mutagen). Es la misma función que el proyecto
    ya expone y hasta ahora no tenía llamadas.
    """
    try:
        from engine.audio_metadata import write_audio_metadata
    except ImportError:
        return False
    artist, album_artist = _resolve_artist(track, audio_path)
    raw_album = str(getattr(track, "album", "") or "").strip()
    if raw_album.casefold() in {"unknown", "unknown album", "desconocido", "n/a", "none", "null"}:
        raw_album = ""
    raw_title = str(getattr(track, "name", "") or "").strip()
    metadata = {
        "title": raw_title,
        "artist": artist,
        "album": raw_album,
        "album_artist": album_artist,
        "genre": str(getattr(track, "genre", "") or ""),
        "track_number": getattr(track, "track_number", "") or "",
        "date": str(getattr(track, "release_date", "") or ""),
        "isrc": str(getattr(track, "isrc", "") or ""),
    }
    try:
        from engine.tag_repair import propose_metadata_repair

        prop = propose_metadata_repair(
            metadata,
            filename=audio_path.name,
            path=str(audio_path),
        )
        if prop.has_changes:
            for field_name in prop.changed_fields:
                if prop.after.get(field_name):
                    metadata[field_name] = prop.after[field_name]
    except Exception:
        pass
    # Apple Music iOS muestra el artista como álbum cuando TALB/©alb llega vacío.
    if not metadata["album"] and metadata["title"]:
        metadata["album"] = metadata["title"]
    try:
        return write_audio_metadata(str(audio_path), metadata, artwork=artwork)
    except Exception:
        return False


def _format_lrc_pairs(pairs: list[tuple[int, str]]) -> str:
    lines: list[str] = []
    for ms, txt in sorted(pairs, key=lambda item: item[0]):
        ms_val = max(0, int(ms))
        mins, rem = divmod(ms_val, 60_000)
        secs, millis = divmod(rem, 1000)
        lines.append(f"[{mins:02d}:{secs:02d}.{millis // 10:02d}]{txt}")
    return "\n".join(lines) + ("\n" if lines else "")


def _apply_lyrics(
    track: Any,
    audio_path: Path,
    lyrics_fetcher: Optional[Callable[[Any], Any]],
    *,
    save_lrc: bool,
    embed_lyrics: bool,
    mp4_lyrics_mode: str = "lrc",
) -> None:
    """Guarda .lrc sidecar y/o tags embebidos sin fallar la descarga si no hay letra."""
    if not (save_lrc or embed_lyrics) or lyrics_fetcher is None:
        return
    try:
        lyrics = lyrics_fetcher(track)
    except Exception:
        return
    if lyrics is None:
        return

    raw_lines = getattr(lyrics, "lines", None) or []
    plain_text = str(getattr(lyrics, "plain_text", "") or "").strip()
    synced_pairs = [(int(item.time_ms), str(item.text)) for item in raw_lines] if raw_lines else []
    if not plain_text and synced_pairs:
        plain_text = "\n".join(txt for _, txt in synced_pairs if txt.strip())
    lrc_text = lyrics.to_lrc() if hasattr(lyrics, "to_lrc") else _format_lrc_pairs(synced_pairs)

    if save_lrc and (lrc_text or plain_text):
        lrc_path = audio_path.with_suffix(".lrc")
        tmp_path = lrc_path.with_suffix(".lrc.tmp")
        try:
            tmp_path.write_text(lrc_text or plain_text, encoding="utf-8")
            os.replace(tmp_path, lrc_path)
        except OSError:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass

    if embed_lyrics and (plain_text or synced_pairs or lrc_text):
        try:
            from engine.audio_metadata import write_lyrics

            write_lyrics(
                str(audio_path),
                plain_text=plain_text,
                synced_lines=synced_pairs or None,
                lrc_text=lrc_text,
                mp4_lyrics_mode=mp4_lyrics_mode,
            )
        except Exception:
            pass


def _write_sidecar_if_needed(audio_path: Path, artwork: bytes | None) -> None:
    """Deja un sidecar ``<stem>.jpg`` junto al audio en formatos sin portada embebida.

    Opus no admite ``add_picture`` en mutagen y muchos reproductores ignoran
    el APIC de WAV. Usar ``<stem>.jpg`` por pista evita sobrescribir un
    ``cover.jpg`` compartido en carpetas planas de descargas (donde
    ``engine/parsers.py`` aplicaría ese ``cover.jpg`` a todas las pistas).
    """
    if not artwork:
        return
    fmt = audio_path.suffix.lower().lstrip(".")
    try:
        from engine.audio_metadata import SIDECAR_COVER_FORMATS
    except ImportError:
        return
    if fmt not in SIDECAR_COVER_FORMATS:
        return
    sidecar = audio_path.with_suffix(".jpg")
    tmp = audio_path.with_suffix(f".{os.getpid()}.jpg.tmp")
    try:
        tmp.write_bytes(artwork)
        os.replace(tmp, sidecar)
    except OSError:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def _read_artwork(produced_files: list[Path]) -> bytes | None:
    """Devuelve la portada descargada, si ``yt-dlp`` dejó una imagen."""
    for entry in produced_files:
        if entry.suffix.lower().lstrip(".") in ("webp", "jpg", "jpeg", "png"):
            try:
                return entry.read_bytes()
            except OSError:
                return None
    return None


def _fetch_url_bytes(url: str, timeout_s: int = 10) -> bytes | None:
    """Descarga una imagen remota en memoria; ``None`` si falla o no es imagen."""
    if not url or not url.startswith("http"):
        return None
    try:
        import requests
    except ImportError:
        return None
    try:
        from core.platform import android_tls_verify

        resp = requests.get(url, timeout=timeout_s, stream=True, verify=android_tls_verify())
        if resp.status_code != 200:
            return None
        content_type = (resp.headers.get("Content-Type") or "").lower()
        if content_type and not content_type.startswith("image/"):
            return None
        data = resp.content
    except Exception:
        return None
    return data or None


def _resolve_artwork(
    track: Any,
    produced_files: list[Path],
    *,
    fetcher: Optional[Callable[[Any], bytes | None]] = None,
) -> bytes | None:
    """Elige y normaliza la portada a incrustar.

    Prioridad:
        1. ``fetcher``: cadena de proveedores inyectada desde ``core/state``
           (plataforma, ISRC, iTunes, Deezer). Devuelve ya un JPEG cuadrado.
        2. ``track.img_url``: artwork de la plataforma de origen.
        3. Thumbnail de YouTube dejado por ``yt-dlp``: solo como respaldo,
           porque suele ser una miniatura de vídeo 16:9.

    Todo sale normalizado a JPEG cuadrado. Antes se pasaban los bytes crudos
    (a menudo WebP) y ``write_audio_metadata`` los etiquetaba como
    ``image/jpeg``, generando portadas corruptas.
    """
    from engine.covers import (
        is_acceptable_cover, is_video_thumbnail_url, normalize_cover, probe_cover,
        upscale_cover_url,
    )

    if fetcher is not None:
        try:
            resolved = fetcher(track)
        except Exception:
            resolved = None
        if resolved:
            return resolved

    candidates: list[bytes] = []

    # Un thumbnail de vídeo no compite con una carátula: si la plataforma solo
    # ofrece eso, se prefiere el respaldo de ``yt-dlp`` y, en último término,
    # el relleno; incrustar el fotograma de un vídeo es peor que un cuadrado
    # neutro.
    raw_img = str(getattr(track, "img_url", "") or "")
    if not is_video_thumbnail_url(raw_img):
        platform_cover = _fetch_url_bytes(upscale_cover_url(raw_img))
        if platform_cover and is_acceptable_cover(probe_cover(platform_cover)):
            candidates.append(platform_cover)

    youtube_cover = _read_artwork(produced_files)
    if youtube_cover:
        candidates.append(youtube_cover)

    for raw in candidates:
        normalized = normalize_cover(raw)
        if normalized:
            return normalized
    return None


def _list_produced_files(temp_stem: Path) -> list[Path]:
    """Lista los archivos generados a partir del prefijo ``.temp``."""
    parent = temp_stem.parent
    prefix = temp_stem.name
    try:
        return [
            entry
            for entry in parent.iterdir()
            if entry.is_file() and entry.name.startswith(prefix)
        ]
    except OSError:
        return []


def _is_mp4_container(path: Path) -> bool:
    """Comprueba la cabecera antes de guardar el audio descargado como M4A."""
    try:
        with path.open("rb") as fh:
            return fh.read(8)[4:8] == b"ftyp"
    except OSError:
        return False


def _find_produced_file(temp_stem: Path) -> Optional[Path]:
    """Localiza el archivo de audio generado a partir del ``.temp``.

    FFmpeg renombra a ``<stem>.temp.<ext>`` tras la extracción. Se busca
    primero la coincidencia exacta y luego cualquier variante con la
    extensión de audio pedida.
    """
    candidates = [
        path for path in _list_produced_files(temp_stem)
        if path.name == f"{temp_stem.name}.temp"
        or path.suffix.lower().lstrip(".") in AUDIO_BITRATES
    ]
    if not candidates:
        return None
    audio_like = [
        c for c in candidates
        if c.suffix.lower().lstrip(".") in AUDIO_BITRATES
    ]
    pool = audio_like or candidates
    return max(pool, key=lambda p: p.stat().st_size)


def _is_pid_alive(pid: int) -> bool:
    """True si ``pid`` corresponde a un proceso vivo en el sistema."""
    if pid <= 0:
        return False
    if pid == os.getpid():
        return True
    if os.name == "nt":
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                if kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                    return code.value == 259
                return False
            finally:
                kernel32.CloseHandle(handle)
        except Exception:
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _cleanup_stale_part_files(target_dir: Path, stem: str) -> None:
    """Elimina temporales ``.{stem}.<pid>.*`` huérfanos de procesos ya muertos."""
    prefix = f".{stem}."
    try:
        entries = list(target_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if not entry.is_file() or not entry.name.startswith(prefix):
            continue
        rest = entry.name[len(prefix):]
        pid_token = rest.split(".", 1)[0]
        if not pid_token.isdigit():
            continue
        is_temp_artifact = (
            rest == pid_token
            or rest.startswith(f"{pid_token}.temp")
            or entry.name.endswith((".part", ".ytdl", ".temp"))
        )
        if not is_temp_artifact:
            continue
        pid = int(pid_token)
        if pid != os.getpid() and not _is_pid_alive(pid):
            try:
                entry.unlink()
            except OSError:
                pass


def _cleanup_temp_files(temp_stem: Path) -> None:
    """Borra el ``.temp`` y sus derivados para no dejar basura."""
    parent = temp_stem.parent
    prefix = temp_stem.name
    try:
        for entry in parent.iterdir():
            if entry.is_file() and entry.name.startswith(prefix):
                try:
                    entry.unlink()
                except OSError:
                    pass
    except OSError:
        pass


def export_playlist_audio_files(
    tracks: list[Track],
    dest_dir: Path | str,
    *,
    playlist_name: str = "",
    numbered: bool = True,
) -> dict[str, Any]:
    """Copia los archivos descargados de una playlist a una carpeta destino.

    Permite aislar las canciones de una sola playlist (para USB, móvil o copia)
    sin duplicar ni fragmentar el almacén principal de descargas.
    """
    base = Path(dest_dir).expanduser()
    folder_name = sanitize_filename(playlist_name, "") if playlist_name else ""
    target = base / folder_name if folder_name else base
    target.mkdir(parents=True, exist_ok=True)

    available = [
        t for t in tracks
        if getattr(t, "source_path", "") and os.path.isfile(t.source_path)
    ]
    skipped = len(tracks) - len(available)
    pad = max(2, len(str(len(available)))) if available else 2
    used_names: set[str] = set()
    copied = 0
    errors: list[str] = []

    for idx, tr in enumerate(available, 1):
        src = Path(tr.source_path)
        ext = src.suffix or ".mp3"
        stem = _target_stem(tr)
        prefix = f"{idx:0{pad}d} - " if numbered else ""
        candidate = f"{prefix}{stem}{ext}"
        dedup = 2
        while candidate.lower() in used_names:
            candidate = f"{prefix}{stem} ({dedup}){ext}"
            dedup += 1
        used_names.add(candidate.lower())
        dst = target / candidate
        try:
            shutil.copy2(src, dst)
            copied += 1
        except OSError as exc:
            errors.append(f"{tr.name}: {exc}")

    return {
        "dest_dir": str(target),
        "copied": copied,
        "skipped": skipped,
        "errors": errors,
    }
