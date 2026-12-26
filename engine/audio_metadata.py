"""Lectura y escritura tolerante de metadatos de archivos de audio.

Mutagen se importa de forma diferida para que la aplicación siga funcionando
con playlists de texto aunque la dependencia no esté disponible.
"""

from __future__ import annotations

import os
from typing import Any


def _text(value: Any) -> str:
    """Convierte valores de tags de Mutagen a texto utilizable."""
    if isinstance(value, (list, tuple)):
        value = value[0] if value else ""
    if hasattr(value, "text"):
        value = value.text
        if isinstance(value, (list, tuple)):
            value = value[0] if value else ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace").strip()
    return str(value or "").strip()


def _tag(tags: Any, *keys: str) -> str:
    if not tags:
        return ""
    for key in keys:
        try:
            if key in tags:
                value = _text(tags[key])
                if value:
                    return value
        except (KeyError, TypeError, ValueError):
            continue
    return ""


def _normalize_isrc(value: str) -> str | None:
    from engine.normalizer import normalize_isrc
    return normalize_isrc(value)


def _format_trkn_value(raw: Any) -> str:
    """Formatea un átomo MP4 ``trkn`` (p. ej. ``[(3, 12)]``) a ``'3/12'`` o ``'3'``."""
    item = raw[0] if isinstance(raw, (list, tuple)) and raw else raw
    if isinstance(item, (list, tuple)) and len(item) >= 1:
        try:
            num = int(item[0] or 0)
            total = int(item[1] or 0) if len(item) >= 2 else 0
        except (TypeError, ValueError):
            return ""
        if num <= 0:
            return ""
        return f"{num}/{total}" if total > 0 else str(num)
    return _text(raw)


def parse_track_number_pair(raw: str) -> tuple[int, int] | None:
    """Parsea ``'3'`` o ``'3/12'`` a ``(num, total)``; devuelve ``None`` si es inválido."""
    text = str(raw or "").strip()
    if not text:
        return None
    if "/" in text:
        parts = text.split("/")
        if len(parts) != 2:
            return None
        left, right = parts[0].strip(), parts[1].strip()
        if not left.isdigit() or not right.isdigit():
            return None
        num, total = int(left), int(right)
        if num <= 0 or total < 0:
            return None
        return num, total
    if not text.isdigit():
        return None
    num = int(text)
    if num <= 0:
        return None
    return num, 0


def _load_mutagen_file(path: str) -> tuple[Any, Any]:
    """Abre ``path`` con Mutagen una sola vez sin duplicar imports ni fallbacks."""
    if not path or not os.path.isfile(path):
        return None, None
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import ID3
    except ImportError:
        return None, None

    try:
        audio = MutagenFile(path, easy=False)
    except Exception:  # un MP3 con solo tags no tiene frames MPEG
        audio = None
    if audio is None and os.path.splitext(path)[1].lower() == ".mp3":
        try:
            audio = ID3(path)
        except Exception:
            return None, None
    return audio, ID3


def read_audio_metadata(path: str) -> dict[str, Any]:
    """Lee tags comunes e ISRC (`TSRC`) sin fallar por archivos inválidos."""
    audio, id3_cls = _load_mutagen_file(path)
    if audio is None:
        return {}

    tags = audio if (id3_cls is not None and isinstance(audio, id3_cls)) else getattr(audio, "tags", None)
    result: dict[str, Any] = {}
    values = {
        "title": ("TIT2", "©nam", "TITLE", "title"),
        "artist": ("TPE1", "©ART", "ARTIST", "artist"),
        "album": ("TALB", "©alb", "ALBUM", "album"),
        "album_artist": ("TPE2", "aART", "ALBUMARTIST", "albumartist"),
        "date": ("TDRC", "©day", "DATE", "date"),
        "genre": ("TCON", "©gen", "GENRE", "genre"),
        "track_number": ("TRCK", "trkn", "TRACKNUMBER", "tracknumber"),
        "isrc": ("TSRC", "ISRC", "isrc", "----:com.apple.iTunes:ISRC"),
    }
    for field, keys in values.items():
        if field == "track_number" and tags is not None and "trkn" in tags:
            try:
                value = _format_trkn_value(tags["trkn"])
            except (KeyError, TypeError, ValueError):
                value = ""
        else:
            value = _tag(tags, *keys)
        if field == "isrc":
            value = _normalize_isrc(value)
        if value:
            result[field] = value

    length = getattr(getattr(audio, "info", None), "length", 0) or 0
    if length:
        result["duration_ms"] = int(length * 1000)
    return result


def _read_track_cover_sidecar(path: str) -> bytes | None:
    sidecar = track_cover_sidecar_path(path)
    if sidecar and os.path.isfile(sidecar):
        try:
            with open(sidecar, "rb") as fh:
                data = fh.read()
            if data:
                return data
        except OSError:
            return None
    return None


def read_cover(path: str) -> bytes | None:
    """Devuelve la portada incrustada (APIC, ``covr`` o FLAC ``Picture``) o ``<stem>.jpg``.

    Devuelve ``None`` si el archivo no tiene portada o no se puede leer. La
    imagen se devuelve tal cual está guardada: puede ser JPEG, PNG o WebP.
    """
    audio, id3_cls = _load_mutagen_file(path)
    if audio is None:
        return _read_track_cover_sidecar(path) if (path and os.path.isfile(path)) else None

    try:
        from mutagen.flac import Picture as FlacPicture
        from mutagen.id3 import APIC
        from mutagen.mp4 import MP4Cover
    except ImportError:
        return None

    try:
        # Un MP3 real llega como ``MP3`` y sus tags son el ``ID3``; solo un
        # archivo con únicamente tags llega ya como ``ID3``. Antes se exigía
        # ``isinstance(audio, ID3)`` y el APIC de todo MP3 se perdía.
        id3_tags = audio if id3_cls is not None and isinstance(audio, id3_cls) else getattr(audio, "tags", None)
        if id3_cls is not None and isinstance(id3_tags, id3_cls):
            for frame in id3_tags.getall("APIC"):
                if isinstance(frame, APIC) and frame.data:
                    return bytes(frame.data)
            return None

        pictures = getattr(audio, "pictures", None)
        if pictures:
            for pic in pictures:
                if isinstance(pic, FlacPicture) and pic.data:
                    return bytes(pic.data)
            return None

        tags = getattr(audio, "tags", None)
        covers = tags.get("covr") if tags is not None else None
        if covers:
            first = covers[0]
            if isinstance(first, MP4Cover):
                return bytes(first)
            if isinstance(first, (bytes, bytearray)):
                return bytes(first)
    except Exception:
        pass

    return _read_track_cover_sidecar(path)


# Formatos cuyo reproductor no lee la portada incrustada de forma fiable.
# Opus (OggOpus) no implementa ``add_picture`` en mutagen 1.48.1 y muchos
# reproductores ignoran el APIC de WAV.
SIDECAR_COVER_FORMATS = frozenset({"opus", "wav"})

SIDECAR_COVER_NAME = "cover.jpg"


def track_cover_sidecar_path(path: str) -> str:
    """Devuelve la ruta del sidecar por pista ``<stem>.jpg`` junto al audio."""
    if not path:
        return ""
    stem, _ = os.path.splitext(os.path.abspath(path))
    return f"{stem}.jpg"


def write_track_cover_sidecar(path: str, data: bytes) -> str:
    """Escribe ``<stem>.jpg`` junto a la pista sin afectar otras pistas de la carpeta."""
    if not path or not data:
        return ""
    target = track_cover_sidecar_path(path)
    tmp = f"{target}.{os.getpid()}.tmp"
    try:
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
        return target
    except OSError:
        try:
            if os.path.exists(tmp):
                os.unlink(tmp)
        except OSError:
            pass
        return ""


def write_cover_sidecar(path: str, data: bytes) -> str:
    """Escribe ``cover.jpg`` junto al audio. Devuelve la ruta o ``""`` si falla."""
    if not path or not data:
        return ""
    try:
        target = os.path.join(os.path.dirname(os.path.abspath(path)), SIDECAR_COVER_NAME)
        tmp = f"{target}.tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
        return target
    except OSError:
        return ""


def _detect_wav_codec(info: Any) -> str:
    fmt = int(getattr(info, "audio_format", 1) or 1)
    bits = int(getattr(info, "bits_per_sample", 16) or 16)
    if fmt == 3:
        return f"pcm_f{bits}le"
    if fmt == 1:
        if bits == 8:
            return "pcm_u8"
        return f"pcm_s{bits}le"
    if fmt == 6:
        return "pcm_alaw"
    if fmt == 7:
        return "pcm_mulaw"
    return f"pcm_{bits}"


def read_stream_info(path: str) -> dict[str, Any]:
    """Lee formato real (contenedor, códec, bitrate, sample_rate) desde ``mutagen.File(path).info``."""
    audio, _ = _load_mutagen_file(path)
    if audio is None:
        return {}
    info = getattr(audio, "info", None)
    if info is None:
        return {}

    cls_name = type(audio).__name__.lower()
    info_name = type(info).__name__.lower()
    raw_codec = _text(getattr(info, "codec", "")).lower()
    codec_desc = _text(getattr(info, "codec_description", "")).lower()

    if "mp3" in cls_name or "mpeg" in info_name:
        layer = int(getattr(info, "layer", 3) or 3)
        container = "mp3"
        codec = f"mp{layer}" if layer in (1, 2, 3) else "mp3"
    elif "mp4" in cls_name or "mp4" in info_name:
        container = "m4a"
        if raw_codec.startswith("mp4a") or "aac" in codec_desc:
            codec = "aac"
        elif raw_codec == "alac" or "alac" in codec_desc:
            codec = "alac"
        else:
            codec = raw_codec or "aac"
    elif "oggopus" in cls_name or "opus" in info_name:
        container = "opus"
        codec = "opus"
    elif "oggvorbis" in cls_name or "vorbis" in info_name:
        container = "ogg"
        codec = "vorbis"
    elif "flac" in cls_name or "flac" in info_name:
        container = "flac"
        codec = "flac"
    elif "wave" in cls_name or "wave" in info_name:
        container = "wav"
        codec = _detect_wav_codec(info)
    elif "aiff" in cls_name or "aiff" in info_name:
        container = "aiff"
        bits = int(getattr(info, "bits_per_sample", 16) or 16)
        codec = f"pcm_s{bits}be"
    else:
        mime_list = getattr(audio, "mime", None) or []
        mime_head = _text(mime_list[0]).lower() if mime_list else ""
        container = mime_head.split("/")[-1].replace("x-", "") if "/" in mime_head else cls_name
        codec = raw_codec or container

    bitrate_raw = int(getattr(info, "bitrate", 0) or 0)
    bitrate_kbps = round(bitrate_raw / 1000) if bitrate_raw > 0 else None
    sample_rate_raw = int(getattr(info, "sample_rate", 0) or 0)
    if sample_rate_raw <= 0 and codec == "opus":
        sample_rate_raw = 48000
    sample_rate = sample_rate_raw if sample_rate_raw > 0 else None
    length = float(getattr(info, "length", 0.0) or 0.0)
    duration_ms = int(length * 1000) if length > 0 else 0

    return {
        "container": container,
        "codec": codec,
        "bitrate_kbps": bitrate_kbps,
        "sample_rate": sample_rate,
        "duration_ms": duration_ms,
    }


def write_audio_metadata(
    path: str,
    metadata: dict[str, Any],
    artwork: bytes | None = None,
    *,
    clear_empty: bool = False,
) -> bool:
    """Actualiza tags disponibles; devuelve False para formatos no soportados."""
    if not path or not os.path.isfile(path) or not metadata:
        return False
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TPE1, TPE2, TRCK, TSRC
        from mutagen.mp4 import MP4, MP4Cover
        from mutagen.flac import Picture
    except ImportError:
        return False

    try:
        try:
            audio = MutagenFile(path, easy=False)
        except Exception:
            audio = None
        if audio is None and os.path.splitext(path)[1].lower() == ".mp3":
            audio = ID3(path)
        if audio is None:
            return False
        is_id3_file = isinstance(audio, ID3)
        if not is_id3_file and getattr(audio, "tags", None) is None:
            audio.add_tags()
        tags = audio if is_id3_file else audio.tags
        values = {
            "title": "title", "artist": "artist", "album": "album",
            "album_artist": "album_artist", "date": "date", "genre": "genre",
            "track_number": "track_number", "isrc": "isrc",
        }

        def _norm_value(field: str, raw: Any) -> str:
            text = "" if raw is None else str(raw).strip()
            if field == "isrc" and text:
                return _normalize_isrc(text) or ""
            return text

        if isinstance(tags, ID3):
            frame_types = {
                "title": TIT2, "artist": TPE1, "album": TALB,
                "album_artist": TPE2, "date": TDRC, "genre": TCON,
                "track_number": TRCK, "isrc": TSRC,
            }
            for field, frame_type in frame_types.items():
                src_key = values[field]
                if src_key not in metadata:
                    continue
                norm = _norm_value(field, metadata[src_key])
                if norm:
                    tags.setall(frame_type.__name__, [frame_type(encoding=3, text=[norm])])
                elif clear_empty:
                    tags.delall(frame_type.__name__)
            if artwork:
                tags.delall("APIC")
                tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=artwork))
        elif isinstance(audio, MP4):
            mp4_values = {
                "title": "©nam", "artist": "©ART", "album": "©alb",
                "album_artist": "aART", "date": "©day", "genre": "©gen",
                "isrc": "----:com.apple.iTunes:ISRC",
            }
            for field, key in mp4_values.items():
                src_key = values[field]
                if src_key not in metadata:
                    continue
                norm = _norm_value(field, metadata[src_key])
                if norm:
                    tags[key] = [norm] if field != "isrc" else [norm.encode()]
                elif clear_empty:
                    tags.pop(key, None)
            if "track_number" in metadata:
                norm_tn = _norm_value("track_number", metadata["track_number"])
                if norm_tn:
                    pair = parse_track_number_pair(norm_tn)
                    if pair is None:
                        return False
                    tags["trkn"] = [pair]
                elif clear_empty:
                    tags.pop("trkn", None)
            if artwork:
                tags["covr"] = [MP4Cover(artwork, imageformat=MP4Cover.FORMAT_JPEG)]
        else:
            # FLAC, OggVorbis y OggOpus usan tags textuales. FLAC además
            # permite guardar la portada como Picture.
            generic_keys = {
                "title": "title", "artist": "artist", "album": "album",
                "album_artist": "albumartist", "date": "date", "genre": "genre",
                "track_number": "tracknumber", "isrc": "isrc",
            }
            for field, key in generic_keys.items():
                src_key = values[field]
                if src_key not in metadata:
                    continue
                norm = _norm_value(field, metadata[src_key])
                if norm:
                    tags[key] = [norm]
                elif clear_empty:
                    if key in tags:
                        del tags[key]
            if artwork and hasattr(audio, "add_picture"):
                picture = Picture()
                picture.type = 3
                picture.mime = "image/jpeg"
                picture.data = artwork
                audio.clear_pictures()
                audio.add_picture(picture)
        if isinstance(tags, ID3):
            try:
                audio.save(v2_version=3)
            except TypeError:
                audio.save()
        else:
            audio.save()
        ext = os.path.splitext(path)[1].lower().lstrip(".")
        if artwork and (
            ext in SIDECAR_COVER_FORMATS
            or (
                not isinstance(tags, ID3)
                and not isinstance(audio, MP4)
                and not hasattr(audio, "add_picture")
            )
        ):
            if not write_track_cover_sidecar(path, artwork):
                return False
        return True
    except Exception:  # la metadata no debe detener una transferencia
        return False


def write_cover(path: str, artwork: bytes) -> bool:
    """Escribe solo la portada, sin tocar el resto de tags.

    ``write_audio_metadata`` sale temprano si el diccionario de metadatos está
    vacío, así que no sirve para recargar portadas de archivos ya escritos.
    Aquí se reutiliza la misma maquinaria por contenedor: APIC en ID3,
    ``covr`` en MP4, ``Picture`` en FLAC y sidecar ``<stem>.jpg`` en Opus/WAV.
    """
    if not path or not artwork:
        return False
    ext = os.path.splitext(path)[1].lower().lstrip(".")
    if ext in SIDECAR_COVER_FORMATS:
        sidecar_ok = bool(write_track_cover_sidecar(path, artwork))
        if ext == "wav":
            try:
                from mutagen import File as MutagenFile
                from mutagen.id3 import APIC, ID3

                audio = MutagenFile(path, easy=False)
                if audio is not None:
                    if getattr(audio, "tags", None) is None:
                        audio.add_tags()
                    if isinstance(audio.tags, ID3):
                        audio.tags.delall("APIC")
                        audio.tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=artwork))
                        audio.save()
            except Exception:
                pass
        return sidecar_ok
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import APIC, ID3
        from mutagen.mp4 import MP4, MP4Cover
        from mutagen.flac import Picture
    except ImportError:
        return False
    try:
        try:
            audio = MutagenFile(path, easy=False)
        except Exception:
            audio = None
        if audio is None and ext == "mp3":
            audio = ID3(path)
        if audio is None:
            return False
        is_id3_file = isinstance(audio, ID3)
        if not is_id3_file and getattr(audio, "tags", None) is None:
            audio.add_tags()
        if is_id3_file or isinstance(audio.tags, ID3):
            tags = audio if is_id3_file else audio.tags
            tags.delall("APIC")
            tags.add(APIC(encoding=3, mime="image/jpeg", type=3, desc="Cover", data=artwork))
        elif isinstance(audio, MP4):
            audio.tags["covr"] = [MP4Cover(artwork, imageformat=MP4Cover.FORMAT_JPEG)]
        elif hasattr(audio, "add_picture"):
            picture = Picture()
            picture.type = 3
            picture.mime = "image/jpeg"
            picture.data = artwork
            audio.clear_pictures()
            audio.add_picture(picture)
        else:
            return bool(write_track_cover_sidecar(path, artwork))
        audio.save()
        return True
    except Exception:
        return False


def read_lyrics(path: str) -> dict[str, Any]:
    """Lee letras embebidas (ID3 SYLT/USLT, Vorbis/FLAC LYRICS/UNSYNCEDLYRICS, MP4 ©lyr)."""
    audio, id3_cls = _load_mutagen_file(path)
    if audio is None:
        return {}

    tags = audio if (id3_cls is not None and isinstance(audio, id3_cls)) else getattr(audio, "tags", None)
    if tags is None:
        return {}

    result: dict[str, Any] = {}
    try:
        if id3_cls is not None and isinstance(tags, id3_cls):
            for frame in tags.getall("SYLT"):
                raw_items = getattr(frame, "text", None) or []
                if raw_items and getattr(frame, "format", 2) == 2:
                    synced = [(int(ms), str(txt)) for txt, ms in raw_items if txt is not None]
                    if synced:
                        result["synced"] = sorted(synced, key=lambda item: item[0])
                        break
            for frame in tags.getall("USLT"):
                txt = str(getattr(frame, "text", "") or "").strip()
                if txt:
                    result["plain"] = txt
                    break
            return result

        lrc_val = _tag(tags, "LYRICS", "lyrics", "©lyr")
        if lrc_val:
            result["lrc"] = lrc_val
        unsynced = _tag(tags, "UNSYNCEDLYRICS", "unsyncedlyrics")
        if unsynced:
            result["plain"] = unsynced
    except Exception:
        return {}
    return result


def write_lyrics(
    path: str,
    *,
    plain_text: str = "",
    synced_lines: list[tuple[int, str]] | None = None,
    lrc_text: str = "",
    mp4_lyrics_mode: str = "lrc",
    clear: bool = False,
) -> bool:
    """Escribe letras embebidas (USLT/SYLT en ID3, LYRICS/UNSYNCEDLYRICS en Vorbis/FLAC, ©lyr en MP4)."""
    if not path or not os.path.isfile(path):
        return False
    if not clear and not plain_text and not synced_lines and not lrc_text:
        return False
    try:
        from mutagen import File as MutagenFile
        from mutagen.id3 import ID3, SYLT, USLT
        from mutagen.mp4 import MP4
    except ImportError:
        return False

    try:
        try:
            audio = MutagenFile(path, easy=False)
        except Exception:
            audio = None
        if audio is None and os.path.splitext(path)[1].lower() == ".mp3":
            audio = ID3(path)
        if audio is None:
            return False

        is_id3_file = isinstance(audio, ID3)
        if not is_id3_file and getattr(audio, "tags", None) is None:
            audio.add_tags()
        tags = audio if is_id3_file else audio.tags

        if clear:
            if isinstance(tags, ID3):
                tags.delall("USLT")
                tags.delall("SYLT")
            elif isinstance(audio, MP4):
                tags.pop("©lyr", None)
            else:
                tags.pop("LYRICS", None)
                tags.pop("UNSYNCEDLYRICS", None)
            audio.save()
            return True

        if isinstance(tags, ID3):
            tags.delall("USLT")
            tags.delall("SYLT")
            if synced_lines and not plain_text:
                plain_text = "\n".join(str(txt) for _, txt in synced_lines if str(txt).strip())
            if plain_text:
                tags.add(USLT(encoding=3, lang="XXX", desc="", text=plain_text))
            if synced_lines:
                tags.add(
                    SYLT(
                        encoding=3,
                        lang="XXX",
                        format=2,
                        type=1,
                        desc="",
                        text=[(str(txt), max(0, int(ms))) for ms, txt in synced_lines],
                    )
                )
        elif isinstance(audio, MP4):
            mode = str(mp4_lyrics_mode or "lrc").strip().lower()
            text = (plain_text or lrc_text) if mode == "plain" else (lrc_text or plain_text)
            if text:
                tags["©lyr"] = [text]
            else:
                tags.pop("©lyr", None)
        else:
            for key in ("LYRICS", "UNSYNCEDLYRICS", "lyrics", "unsyncedlyrics"):
                tags.pop(key, None)
            if lrc_text:
                tags["LYRICS"] = [lrc_text]
            if plain_text:
                tags["UNSYNCEDLYRICS"] = [plain_text]
        audio.save()
        return True
    except Exception:
        return False


def write_track_metadata(track: Any, path: str | None = None, artwork: bytes | None = None) -> bool:
    """Adaptador para escribir los campos de un `Track` en un archivo."""
    target = path or getattr(track, "source_path", "")
    if not target:
        return False
    return write_audio_metadata(target, {
        "title": getattr(track, "name", ""),
        "artist": getattr(track, "artist", ""),
        "album": getattr(track, "album", ""),
        "album_artist": getattr(track, "album_artist", ""),
        "genre": getattr(track, "genre", ""),
        "track_number": getattr(track, "track_number", ""),
        "date": getattr(track, "release_date", ""),
        "isrc": getattr(track, "isrc", ""),
    }, artwork=artwork)
