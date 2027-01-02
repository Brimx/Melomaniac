"""
services/lyrics.py — Obtención, caché, parseo LRC y lectura local de letras.
"""

from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any, Sequence

import requests

from core.config import APP_VERSION
from engine.audio_metadata import read_lyrics as read_embedded_lyrics
from services.authentication import CONFIG_DIR

CACHE_DIR = CONFIG_DIR / "lyrics"
LRCLIB_GET_URL = "https://lrclib.net/api/get"
LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
# Respaldo complementario: endpoints públicos anónimos de NetEase Cloud Music.
NETEASE_SEARCH_URL = "https://music.163.com/api/search/get"
NETEASE_LYRIC_URL = "https://music.163.com/api/song/lyric/v1"
_NETEASE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0 Safari/537.36"
    ),
    "Referer": "https://music.163.com/",
}
_DURATION_MISMATCH_S = 12.0
_USER_AGENT = f"Melomaniac/{APP_VERSION} (https://github.com/Brimx/Melomaniac)"
_NEGATIVE_CACHE_TTL_S = 86400
_DEFAULT_RETRY_AFTER_S = 60.0
_MAX_CACHE_FILES = 500
# Palabra por palabra: margen de duración y espera de las consultas extra.
_WORDS_DURATION_S = 2.0
_WORDS_TIMEOUT_S = 5.0

_TS_RE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
_NETEASE_TS_RE = re.compile(r"\[\d{1,3}:\d{2}(?:[.:]\d{1,3})?(?:-\d+)?\]")
_CREDIT_ONLY_RE = re.compile(
    r"^(?:"
    r"作词|作曲|编曲|制作人|混音|母带|和声|录音|监制|出品|统筹|统筹策划|"
    r"词\s*[:：]|曲\s*[:：]|"
    r"(?:lyricist|composer|producer|arranger|writer|written\s+by|composed\s+by|produced\s+by|mixed\s+by|mastered\s+by|by)\s*[:：]"
    r")",
    re.IGNORECASE,
)
_INSTRUMENTAL_PLACEHOLDER_RE = re.compile(
    r"^(?:"
    r"纯音乐(?:[，,。.!！\s]*请(?:您)?(?:欣赏|聆听))?|"
    r"(?:此|这)歌曲为(?:没有填词|无词)的?纯音乐(?:[，,。\s]*(?:请(?:您)?(?:欣赏|聆听)))?|"
    r"instrumental(?:\s+music)?"
    r")$",
    re.IGNORECASE,
)
_YAML_KEY_RE = re.compile(r"^( *)(- +)?([A-Za-z_]+):(?: +(.*?))? *$")
_YRC_LINE_RE = re.compile(r"^\[(\d+),\d+\](.*)$")
_YRC_WORD_RE = re.compile(r"\((\d+),\d+,\d+\)")


def _is_credit_only_line(text: str) -> bool:
    cleaned = _NETEASE_TS_RE.sub("", text or "").strip()
    if not cleaned:
        return True
    return bool(_CREDIT_ONLY_RE.match(cleaned))


def _is_instrumental_placeholder(text: str) -> bool:
    cleaned = _NETEASE_TS_RE.sub("", text or "").strip().strip("。.!！?？ ")
    return bool(cleaned) and bool(_INSTRUMENTAL_PLACEHOLDER_RE.match(cleaned))


def _only_instrumental_placeholder(lines: Sequence[LyricLine], plain: str) -> bool:
    texts = [ln.text for ln in lines if ln.text] if lines else [row for row in plain.splitlines() if row.strip()]
    texts = [text for text in texts if not _is_credit_only_line(text)]
    return bool(texts) and all(_is_instrumental_placeholder(text) for text in texts)


def _has_usable_lyrics_text(lines: Sequence[LyricLine], plain: str) -> bool:
    if lines:
        real_lines = [ln for ln in lines if ln.text and not _is_credit_only_line(ln.text)]
        if real_lines:
            return True
    if plain:
        raw_lines = [ln.strip() for ln in plain.splitlines() if ln.strip()]
        if any(_NETEASE_TS_RE.search(ln) and "-" in ln for ln in raw_lines):
            # Etiquetas crudas estilo NetEase [00:00.00-1] que no se limpiaron
            non_credit = [
                _NETEASE_TS_RE.sub("", ln).strip()
                for ln in raw_lines
                if not _is_credit_only_line(ln)
            ]
            return len([x for x in non_credit if x]) >= 2
        non_credit = [ln for ln in raw_lines if not _is_credit_only_line(ln)]
        return bool(non_credit)
    return False
_retry_after_until: float = 0.0
_retry_lock = threading.Lock()
_last_error_local = threading.local()


class LyricsFetchError(RuntimeError):
    """Error transitorio o de red/servidor al consultar el proveedor de letras."""


def _set_last_error(msg: str) -> None:
    _last_error_local.error = msg


def get_last_error() -> str:
    """Devuelve el último error de red/proveedor en el hilo actual (vacío si fue 404 o éxito)."""
    return str(getattr(_last_error_local, "error", "") or "")


@dataclass(frozen=True)
class LyricWord:
    time_ms: int
    text: str  # conserva su espacio final si el proveedor lo trae


@dataclass(frozen=True)
class LyricLine:
    time_ms: int
    text: str
    words: tuple[LyricWord, ...] = ()


@dataclass
class LyricsResult:
    lines: list[LyricLine] = field(default_factory=list)
    plain_text: str = ""
    synced: bool = False
    instrumental: bool = False
    source: str = ""  # "local_lrc" | "embedded" | "cache" | "lrclib" | "netease" | ""
    words_checked: bool = False  # ya se buscó palabra por palabra sin fallos técnicos

    def to_lrc(self) -> str:
        """Serializa las líneas sincronizadas a formato .lrc."""
        return serialize_lrc(self.lines) if self.lines else ""


def active_line_index(lines: Sequence[LyricLine], position_ms: int) -> int:
    """Índice de la línea activa para position_ms (-1 si aún no empieza o está vacío)."""
    if not lines or position_ms < lines[0].time_ms:
        return -1
    idx = bisect_right([line.time_ms for line in lines], position_ms) - 1
    return idx if idx >= 0 else -1


def parse_lrc(raw: str) -> list[LyricLine]:
    """Parsea texto .lrc en líneas ordenadas por ``time_ms``."""
    if not raw:
        return []
    parsed: list[LyricLine] = []
    for raw_line in raw.splitlines():
        matches = list(_TS_RE.finditer(raw_line))
        if not matches:
            continue
        text = _TS_RE.sub("", raw_line).strip()
        for match in matches:
            minutes = int(match.group(1))
            seconds = int(match.group(2))
            frac = match.group(3) or ""
            if len(frac) == 1:
                ms = int(frac) * 100
            elif len(frac) == 2:
                ms = int(frac) * 10
            elif len(frac) == 3:
                ms = int(frac)
            else:
                ms = 0
            total_ms = (minutes * 60 + seconds) * 1000 + ms
            parsed.append(LyricLine(time_ms=total_ms, text=text))
    parsed.sort(key=lambda item: item.time_ms)
    return parsed


def _has_words(lines: Sequence[LyricLine]) -> bool:
    return any(line.words for line in lines)


def _valid_words(text: str, words: Sequence[LyricWord]) -> bool:
    """Las palabras cubren el texto de la línea (sin contar espacios) y no retroceden."""
    if not words:
        return False
    if "".join("".join(w.text for w in words).split()) != "".join(text.split()):
        return False
    return all(a.time_ms <= b.time_ms for a, b in zip(words, words[1:]))


def _yaml_scalar(raw: str) -> str:
    if raw.startswith("'"):
        if len(raw) < 2 or not raw.endswith("'"):
            raise ValueError("comilla sin cerrar")
        return raw[1:-1].replace("''", "'")
    if raw.startswith('"'):
        return str(json.loads(raw))
    if not raw or raw[0] in "&*!{[%@`":
        raise ValueError("escalar no soportado")
    return raw


def _parse_lyricsfile(raw: Any) -> list[LyricLine]:
    """Lector mínimo de la sección ``lines:`` del YAML ``lyricsfile`` de LRCLIB.

    No es un parser YAML: lo que no entiende deja esa línea sin palabras.
    """
    rows: list[list[Any]] = []  # [columna de la clave, con guion, clave, valor]
    in_lines = False
    for line in str(raw or "").splitlines():
        if not in_lines:
            in_lines = line.rstrip() == "lines:"
            continue
        if not line.strip():
            continue
        if line[0] not in " -":
            break
        indent = len(line) - len(line.lstrip(" "))
        if rows and rows[-1][3] and indent > rows[-1][0]:
            rows[-1][3] += " " + line.strip()  # valor partido en varias líneas
            continue
        match = _YAML_KEY_RE.match(line)
        if match:
            dash = match.group(2) or ""
            rows.append([len(match.group(1)) + len(dash), bool(dash), match.group(3), match.group(4) or ""])
        else:
            rows.append([indent, False, None, ""])

    items: list[dict[str, Any]] = []
    list_col = next((row[0] for row in rows if row[1]), 0)
    for col, dash, key, value in rows:
        if dash and col <= list_col:
            items.append({"fields": {}, "words": [], "bad": False})
            target = items[-1]["fields"]
        elif not items:
            continue
        elif dash:
            items[-1]["words"].append({})
            target = items[-1]["words"][-1]
        elif col <= list_col:
            target = items[-1]["fields"]
        elif items[-1]["words"]:
            target = items[-1]["words"][-1]
        else:
            items[-1]["bad"] = True
            continue
        if key is None:
            items[-1]["bad"] = True
            continue
        # Bloques ``>-``/``|-``: el texto son las líneas siguientes ya unidas.
        target[key] = re.sub(r"^[>|][-+]? ", "", value)

    lines: list[LyricLine] = []
    for item in items:
        try:
            text = _yaml_scalar(item["fields"]["text"]).strip()
            start = int(item["fields"]["start_ms"])
        except (KeyError, ValueError):
            continue
        words: tuple[LyricWord, ...] = ()
        if not item["bad"]:
            try:
                words = tuple(
                    LyricWord(int(w["start_ms"]), _yaml_scalar(w["text"])) for w in item["words"]
                )
            except (KeyError, ValueError):
                words = ()
        lines.append(LyricLine(start, text, words if _valid_words(text, words) else ()))
    return lines


def _parse_yrc(raw: Any) -> list[LyricLine]:
    """Líneas ``yrc`` de NetEase: ``[inicio,dur](inicio,dur,0)palabra …`` en ms absolutos."""
    lines: list[LyricLine] = []
    for row in str(raw or "").splitlines():
        match = _YRC_LINE_RE.match(row.strip())
        if not match:
            continue  # líneas JSON de créditos y similares
        parts = _YRC_WORD_RE.split(match.group(2))
        words = tuple(
            LyricWord(int(parts[i]), parts[i + 1]) for i in range(1, len(parts) - 1, 2) if parts[i + 1]
        )
        text = "".join(w.text for w in words).strip()
        if text:
            lines.append(
                LyricLine(int(match.group(1)), text, words if _valid_words(text, words) else ())
            )
    return lines


def _merge_key(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _ends_word(token: str) -> bool:
    """Tras ``token`` hay corte de palabra: espacio, signo o escritura sin espacios."""
    return not token[-1:].isalnum() or "\u2e80" <= token[-1:] <= "\u9fff"


def _align_words(lines: Sequence[LyricLine], worded: Sequence[LyricLine]) -> list[LyricLine]:
    """``lines`` con sus tiempos y textos; los tiempos por palabra salen del flujo de ``worded``.

    No depende de cómo corte las líneas cada fuente: se busca cada línea en la
    secuencia de caracteres de todas las palabras.
    """
    chars: list[str] = []
    times: list[int] = []
    starts: set[int] = set()
    ends: set[int] = set()
    for source in worded:
        boundary = True
        for word in source.words:
            key = _merge_key(word.text)
            if not key:
                boundary = True
                continue
            if boundary or word.text[:1].isspace() or "\u2e80" <= key[0] <= "\u9fff":
                starts.add(len(chars))
                if chars:
                    ends.add(len(chars) - 1)
            chars.extend(key)
            times.extend([word.time_ms] * len(key))
            boundary = _ends_word(word.text)
        if chars:
            ends.add(len(chars) - 1)
    stream = "".join(chars)

    aligned: list[LyricLine] = []
    for line in lines:
        key = _merge_key(line.text)
        best: int | None = None
        pos = stream.find(key) if key and not line.words else -1
        while pos >= 0:
            if (
                pos in starts
                and pos + len(key) - 1 in ends
                and (best is None or abs(times[pos] - line.time_ms) < abs(times[best] - line.time_ms))
            ):
                best = pos
            pos = stream.find(key, pos + 1)
        if best is not None and abs(times[best] - line.time_ms) <= 1000:
            words: list[LyricWord] = []
            offset = 0
            for token in line.text.split():
                words.append(LyricWord(times[best + min(offset, len(key) - 1)], token + " "))
                offset += len(_merge_key(token))
            if _valid_words(line.text, words):
                line = LyricLine(line.time_ms, line.text, tuple(words))
        aligned.append(line)
    return aligned


def _adopt_worded(lines: Sequence[LyricLine], worded: Sequence[LyricLine]) -> list[LyricLine]:
    """Letra del proveedor: si casi todo ``worded`` trae palabras, mandan sus líneas.

    Del LRC solo se conservan las pausas (líneas vacías) que caen en un hueco.
    Si no llega al 80 %, se alinean las palabras sobre las líneas del LRC.
    """
    texted = [line for line in worded if line.text]
    size = lambda rows: sum(len(_merge_key(row.text)) for row in rows)  # noqa: E731
    if (
        not lines
        or not texted
        or sum(bool(line.words) for line in texted) < 0.8 * len(texted)
        or size(texted) < 0.8 * size(lines)  # archivo incompleto: no recortar la letra
    ):
        return _align_words(lines, worded)
    adopted = sorted(
        (line for line in texted if not _is_credit_only_line(line.text)),
        key=lambda line: line.time_ms,
    )
    if not adopted:
        return list(lines)
    starts = [line.time_ms for line in adopted]
    pauses = []
    for line in lines:
        i = bisect_right(starts, line.time_ms) - 1
        if line.text or i < 0:
            continue
        previous = adopted[i]
        sung_until = previous.words[-1].time_ms if previous.words else previous.time_ms
        if line.time_ms > sung_until and line.time_ms not in starts:
            pauses.append(line)
    return sorted(adopted + pauses, key=lambda line: line.time_ms)


def _format_ts(ms: int) -> str:
    ms = max(0, int(ms))
    minutes, rem = divmod(ms, 60_000)
    seconds, millis = divmod(rem, 1000)
    return f"[{minutes:02d}:{seconds:02d}.{millis // 10:02d}]"


def serialize_lrc(
    lines: Sequence[LyricLine],
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
    duration_ms: int = 0,
) -> str:
    """Serializa ``LyricLine``s a formato .lrc estándar."""
    out: list[str] = []
    if title:
        out.append(f"[ti:{title}]")
    if artist:
        out.append(f"[ar:{artist}]")
    if album:
        out.append(f"[al:{album}]")
    if duration_ms > 0:
        mins, secs = divmod(int(duration_ms) // 1000, 60)
        out.append(f"[length:{mins:02d}:{secs:02d}]")
    for line in sorted(lines, key=lambda item: item.time_ms):
        out.append(f"{_format_ts(line.time_ms)}{line.text}")
    return "\n".join(out) + ("\n" if out else "")


def lrc_path_for_audio(audio_path: str | Path) -> Path:
    """Devuelve la ruta sidecar ``.lrc`` junto al archivo de audio."""
    return Path(audio_path).with_suffix(".lrc")


def load_local_lyrics(audio_path: str | Path) -> LyricsResult | None:
    """Lee letras desde ``.lrc`` sidecar y, si no existe, desde tags embebidos."""
    if not audio_path:
        return None
    path = Path(audio_path)
    lrc_file = lrc_path_for_audio(path)
    if lrc_file.is_file():
        try:
            raw = lrc_file.read_text(encoding="utf-8", errors="replace")
        except OSError:
            raw = ""
        lines = parse_lrc(raw)
        if lines:
            plain = "\n".join(line.text for line in lines if line.text)
            return LyricsResult(lines=lines, plain_text=plain, synced=True, source="local_lrc")
        stripped = raw.strip()
        if stripped:
            return LyricsResult(plain_text=stripped, synced=False, source="local_lrc")

    if not path.is_file():
        return None
    embedded = read_embedded_lyrics(str(path))
    if not embedded:
        return None

    raw_synced = embedded.get("synced") or []
    if raw_synced:
        lines = sorted(
            (LyricLine(time_ms=int(ms), text=str(txt)) for ms, txt in raw_synced),
            key=lambda item: item.time_ms,
        )
        plain = str(embedded.get("plain") or "").strip() or "\n".join(
            line.text for line in lines if line.text
        )
        return LyricsResult(lines=lines, plain_text=plain, synced=True, source="embedded")

    raw_lrc = str(embedded.get("lrc") or "").strip()
    if raw_lrc:
        lines = parse_lrc(raw_lrc)
        if lines:
            plain = str(embedded.get("plain") or "").strip() or "\n".join(
                line.text for line in lines if line.text
            )
            return LyricsResult(lines=lines, plain_text=plain, synced=True, source="embedded")
        return LyricsResult(plain_text=raw_lrc, synced=False, source="embedded")

    plain = str(embedded.get("plain") or "").strip()
    if plain:
        return LyricsResult(plain_text=plain, synced=False, source="embedded")
    return None


def save_lrc_file(audio_path: str | Path, lyrics: LyricsResult) -> Path | None:
    """Guarda ``lyrics`` de forma atómica como ``.lrc`` junto al audio."""
    if not audio_path or lyrics is None:
        return None
    content = lyrics.to_lrc() if lyrics.lines else (lyrics.plain_text or "")
    if not content.strip():
        return None
    target = lrc_path_for_audio(audio_path)
    tmp = target.with_suffix(".lrc.tmp")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, target)
        return target
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        return None


def _extract_query(
    track: Any,
    title: str,
    artist: str,
    album: str,
    duration_ms: int,
) -> tuple[str, str, str, int]:
    if track is not None:
        title = title or str(getattr(track, "name", "") or getattr(track, "title", "") or "")
        artist = artist or str(getattr(track, "artist", "") or "")
        album = album or str(getattr(track, "album", "") or "")
        if not duration_ms:
            duration_ms = int(getattr(track, "duration_ms", 0) or 0)
    return title.strip(), artist.strip(), album.strip(), max(0, int(duration_ms or 0))


def _cache_key(title: str, artist: str, album: str, duration_ms: int) -> str:
    raw = f"{artist.lower()}|{title.lower()}|{album.lower()}|{duration_ms // 1000}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:20]


def _read_cache(key: str) -> tuple[bool, LyricsResult | None]:
    """Devuelve ``(hit, result)``. ``hit=True, result=None`` indica negative cache vigente."""
    path = CACHE_DIR / f"{key}.json"
    if not path.is_file():
        return False, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, None
    if not isinstance(data, dict):
        return False, None
    if data.get("not_found"):
        cached_at = float(data.get("cached_at") or 0.0)
        if time.time() - cached_at < _NEGATIVE_CACHE_TTL_S:
            return True, None
        return False, None
    synced_raw = str(data.get("synced_lyrics") or "")
    plain = str(data.get("plain_lyrics") or "").strip()
    instrumental = bool(data.get("instrumental", False))
    lines = parse_lrc(synced_raw)
    if not instrumental and _only_instrumental_placeholder(lines, plain):
        instrumental = True
        lines = []
        plain = ""
    if not lines and not plain and not instrumental:
        return False, None
    if not instrumental and not _has_usable_lyrics_text(lines, plain):
        return False, None
    if lines and not plain:
        plain = "\n".join(line.text for line in lines if line.text)
    lines = _restore_words(lines, data.get("words"))
    return True, LyricsResult(
        lines=lines,
        plain_text=plain,
        synced=bool(lines),
        instrumental=instrumental,
        source="cache",
        words_checked=bool(data.get("words_checked")),
    )


def _restore_words(lines: list[LyricLine], stored: Any) -> list[LyricLine]:
    """Devuelve sus palabras a las líneas leídas del LRC (que trunca a centésimas)."""
    pending: dict[int, list[tuple[int, tuple[LyricWord, ...]]]] = {}
    try:
        for line_ms, pairs in stored or []:
            words = tuple(LyricWord(int(ms), str(text)) for ms, text in pairs)
            pending.setdefault(int(line_ms) // 10, []).append((int(line_ms), words))
    except (TypeError, ValueError):
        return lines
    restored: list[LyricLine] = []
    for line in lines:
        queue = pending.get(line.time_ms // 10)
        if queue and _valid_words(line.text, queue[0][1]):
            line_ms, words = queue.pop(0)
            line = LyricLine(line_ms, line.text, words)
        restored.append(line)
    return restored


def _prune_lyrics_cache(max_files: int = _MAX_CACHE_FILES) -> None:
    """Mantiene acotado el directorio de caché de letras borrando los más antiguos."""
    try:
        entries = [p for p in CACHE_DIR.iterdir() if p.is_file() and p.suffix == ".json"]
        if len(entries) <= max_files:
            return
        entries.sort(key=lambda p: p.stat().st_mtime)
        for old in entries[: len(entries) - max_files]:
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
    except OSError:
        pass


def _write_cache(key: str, payload: dict[str, Any]) -> None:
    tmp = CACHE_DIR / f"{key}.json.tmp"
    target = CACHE_DIR / f"{key}.json"
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)
        _prune_lyrics_cache()
    except OSError:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def _write_result(key: str, result: LyricsResult, synced_raw: str = "") -> None:
    payload: dict[str, Any] = {
        "synced_lyrics": synced_raw or result.to_lrc(),
        "plain_lyrics": result.plain_text,
        "instrumental": result.instrumental,
        "cached_at": time.time(),
    }
    words = [
        [line.time_ms, [[w.time_ms, w.text] for w in line.words]]
        for line in result.lines
        if line.words
    ]
    if words:
        payload["words"] = words
    if words or result.words_checked:
        payload["words_checked"] = True
    _write_cache(key, payload)


def _parse_retry_after(header_value: str | None) -> float:
    if not header_value:
        return _DEFAULT_RETRY_AFTER_S
    value = header_value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (dt - datetime.now(timezone.utc)).total_seconds()
        return max(0.0, delta)
    except (TypeError, ValueError):
        return _DEFAULT_RETRY_AFTER_S


def reset_rate_limit() -> None:
    """Limpia el cooldown de Retry-After (útil en tests)."""
    global _retry_after_until
    with _retry_lock:
        _retry_after_until = 0.0


def _saturated(resp) -> bool:
    global _retry_after_until
    if resp.status_code not in (429, 503):
        return False
    delay = _parse_retry_after(getattr(resp, "headers", {}).get("Retry-After"))
    with _retry_lock:
        _retry_after_until = max(_retry_after_until, time.monotonic() + delay)
    _set_last_error(f"Proveedor de letras saturado (HTTP {resp.status_code}).")
    return True


def _netease_candidates(
    title: str,
    artist: str,
    duration_ms: int,
    songs: list[Any],
    max_diff_s: float = _DURATION_MISMATCH_S,
) -> list[tuple[float, Any]]:
    """Candidatas NetEase aceptables, de mejor a peor.

    Matching estricto (el catálogo abunda en covers): título por núcleo
    (``core_title``) con similitud alta, artista compatible y duración a
    ±12 s si se conoce (un margen menor exige además conocerla). Los covers de otro artista caen por el artista; los
    marcados como tales en el nombre (原唱/翻唱/cover) se descartan.
    """
    from engine.normalizer import core_title
    from rapidfuzz import fuzz

    q_title = core_title(title)
    q_artist = core_title(artist)
    scored: list[tuple[float, Any]] = []
    for song in songs:
        if not isinstance(song, dict) or not song.get("id"):
            continue
        raw_name = str(song.get("name") or "")
        low_name = raw_name.casefold()
        if any(m in low_name for m in ("原唱", "翻唱", "cover")):
            continue
        c_title = core_title(raw_name)
        if not q_title or not c_title:
            continue
        title_sim = fuzz.token_sort_ratio(q_title, c_title)
        if title_sim < 88:
            continue
        artist_sim = 0
        for entry in song.get("artists") or []:
            if isinstance(entry, dict):
                c_artist = core_title(str(entry.get("name") or ""))
                if c_artist:
                    artist_sim = max(artist_sim, fuzz.token_sort_ratio(q_artist, c_artist))
                    if q_artist and (q_artist in c_artist or c_artist in q_artist):
                        artist_sim = max(artist_sim, 90)
        if artist_sim < 80:
            continue
        dur_diff_s = 0.0
        cand_dur = song.get("duration")
        if duration_ms > 0 and isinstance(cand_dur, (int, float)) and cand_dur > 0:
            dur_diff_s = abs(float(cand_dur) - float(duration_ms)) / 1000.0
            if dur_diff_s > max_diff_s:
                continue
        elif max_diff_s < _DURATION_MISMATCH_S:
            continue
        scored.append((title_sim + artist_sim - dur_diff_s, song))
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return scored


def _fetch_netease_lyrics(
    title: str,
    artist: str,
    duration_ms: int,
    *,
    timeout_s: float = 10.0,
    max_diff_s: float = _DURATION_MISMATCH_S,
    require_words: bool = False,
) -> tuple[LyricsResult | None, bool]:
    """Letra en NetEase (búsqueda → LRC) como respaldo de LRCLIB.

    Devuelve ``(resultado, definitivo)``: ``definitivo`` es True solo si el
    proveedor respondió bien y no hay candidata con letra —es lo único que
    permite cachear la ausencia—. Cualquier fallo técnico devuelve False.
    """
    from core.platform import android_tls_verify

    try:
        resp = requests.get(
            NETEASE_SEARCH_URL,
            params={"s": f"{artist} {title}".strip(), "type": 1, "offset": 0, "limit": 10},
            headers=_NETEASE_HEADERS,
            timeout=timeout_s,
            verify=android_tls_verify(),
        )
    except requests.RequestException as exc:
        _set_last_error(f"Error de red al consultar NetEase para letras: {exc}")
        return None, False
    if resp.status_code != 200:
        _set_last_error(f"Error HTTP {resp.status_code} al consultar NetEase para letras.")
        return None, False
    try:
        parsed = resp.json()
    except ValueError:
        _set_last_error("Respuesta inválida de NetEase para letras.")
        return None, False
    if not isinstance(parsed, dict) or parsed.get("code") not in (None, 200):
        _set_last_error("Respuesta de error de NetEase para letras.")
        return None, False
    songs = []
    result = parsed.get("result")
    if isinstance(result, dict) and isinstance(result.get("songs"), list):
        songs = result["songs"]
    candidates = _netease_candidates(title, artist, duration_ms, songs, max_diff_s)
    if not candidates:
        return None, True

    saw_failure = False
    saw_instrumental = False
    for _score, song in candidates[:3]:
        try:
            lyric_resp = requests.get(
                NETEASE_LYRIC_URL,
                params={
                    "id": song["id"], "cp": "false",
                    "lv": 0, "tv": 0, "rv": 0, "kv": 0, "yv": 0, "ytv": 0, "yrv": 0,
                },
                headers=_NETEASE_HEADERS,
                timeout=timeout_s,
                verify=android_tls_verify(),
            )
        except requests.RequestException:
            saw_failure = True
            continue
        if lyric_resp.status_code != 200:
            saw_failure = True
            continue
        try:
            lyric_data = lyric_resp.json()
        except ValueError:
            saw_failure = True
            continue
        if not isinstance(lyric_data, dict) or lyric_data.get("code") not in (None, 200):
            saw_failure = True
            continue
        raw = str(((lyric_data.get("lrc") or {}).get("lyric")) or "").strip()
        if not raw:
            continue
        lines = [ln for ln in parse_lrc(raw) if ln.text and not _is_credit_only_line(ln.text)]
        if lines:
            plain = "\n".join(line.text for line in lines if line.text)
        else:
            cleaned_rows = [
                _NETEASE_TS_RE.sub("", line).strip()
                for line in raw.splitlines()
            ]
            cleaned_rows = [row for row in cleaned_rows if row and not _is_credit_only_line(row)]
            plain = "\n".join(cleaned_rows)
        if _only_instrumental_placeholder(lines, plain):
            if require_words:
                continue
            saw_instrumental = True
            continue
        if not _has_usable_lyrics_text(lines, plain):
            continue
        if not lines and len([row for row in plain.splitlines() if row.strip()]) < 2:
            continue
        yrc = str(((lyric_data.get("yrc") or {}).get("lyric")) or "")
        lines = _adopt_worded(lines, _parse_yrc(yrc))
        if require_words and not _has_words(lines):
            continue
        return LyricsResult(
            lines=lines,
            plain_text=plain,
            synced=bool(lines),
            instrumental=False,
            source="netease",
        ), True
    if saw_instrumental:
        return LyricsResult(
            lines=[],
            plain_text="",
            synced=False,
            instrumental=True,
            source="netease",
        ), True
    if saw_failure:
        _set_last_error(get_last_error() or "Respuesta incompleta de NetEase para letras.")
    return None, not saw_failure


def _lrclib_word_version(title: str, artist: str, target_s: float) -> tuple[LyricsResult | None, bool]:
    """Una sola búsqueda en LRCLIB de una versión con palabras. Devuelve ``(resultado, sin_fallos)``."""
    from core.platform import android_tls_verify

    with _retry_lock:
        if time.monotonic() < _retry_after_until:
            return None, False
    resp = requests.get(
        LRCLIB_SEARCH_URL,
        params={"track_name": title, "artist_name": artist},
        headers={"User-Agent": _USER_AGENT},
        timeout=_WORDS_TIMEOUT_S,
        verify=android_tls_verify(),
    )
    if resp.status_code == 404:
        return None, True
    if _saturated(resp) or resp.status_code != 200:
        return None, False
    items = resp.json()
    if not isinstance(items, list):
        return None, False
    wanted = title.casefold().strip()
    close = sorted(
        (
            (abs(float(c["duration"]) - target_s), i, c)
            for i, c in enumerate(items)
            if isinstance(c, dict)
            and c.get("hasWordSync")
            and str(c.get("trackName") or c.get("name") or "").casefold().strip() == wanted
            and isinstance(c.get("duration"), (int, float))
        ),
    )
    for diff, _i, cand in close:
        if diff > _WORDS_DURATION_S:
            break
        lines = _adopt_worded(
            parse_lrc(str(cand.get("syncedLyrics") or "")),
            _parse_lyricsfile(cand.get("lyricsfile")),
        )
        if _has_words(lines):
            plain = str(cand.get("plainLyrics") or "").strip() or "\n".join(
                line.text for line in lines if line.text
            )
            return LyricsResult(lines=lines, plain_text=plain, synced=True, source="lrclib"), True
    return None, True


def _upgrade_words(
    result: LyricsResult, title: str, artist: str, duration_ms: int, *, allow_netease: bool
) -> None:
    """Intenta cambiar la letra por frase por una con palabras. Nunca lanza ni deja error."""
    if duration_ms <= 0:
        result.words_checked = True
        return
    previous_error = get_last_error()
    found: LyricsResult | None = None
    ok = True
    try:
        found, ok = _lrclib_word_version(title, artist, duration_ms / 1000.0)
    except Exception:  # noqa: BLE001 - la letra ya obtenida manda
        ok = False
    if found is None and allow_netease:
        try:
            found, definitive = _fetch_netease_lyrics(
                title,
                artist,
                duration_ms,
                timeout_s=_WORDS_TIMEOUT_S,
                max_diff_s=_WORDS_DURATION_S,
                require_words=True,
            )
            ok = ok and definitive
        except Exception:  # noqa: BLE001
            ok = False
    if found is not None and not found.instrumental and (found.lines or found.plain_text):
        result.lines, result.plain_text, result.source = found.lines, found.plain_text, found.source
    result.words_checked = ok or found is not None
    _set_last_error(previous_error)


def fetch_lyrics(
    track: Any = None,
    *,
    title: str = "",
    artist: str = "",
    album: str = "",
    duration_ms: int = 0,
    use_cache: bool = True,
    allow_network: bool = True,
    allow_netease: bool = True,
    timeout_s: float = 10.0,
    raise_on_error: bool = False,
    want_words: bool = False,
) -> LyricsResult | None:
    """Consulta caché en ``config/lyrics/``, luego LRCLIB (respetando ``Retry-After``) y, si no hay letra utilizable, el respaldo NetEase.

    ``want_words`` permite consultas extra para conseguir tiempos por palabra.
    """
    _set_last_error("")
    q_title, q_artist, q_album, q_duration_ms = _extract_query(
        track, title, artist, album, duration_ms
    )
    if not q_title or not q_artist:
        return None

    key = _cache_key(q_title, q_artist, q_album, q_duration_ms)
    if use_cache:
        hit, cached = _read_cache(key)
        if hit:
            if not (
                want_words and allow_network and cached is not None
                and cached.synced and not cached.words_checked
            ):
                return cached
            # Entrada anterior a las palabras: se consulta de nuevo sin arriesgar la cacheada.
            try:
                fresh = fetch_lyrics(
                    title=q_title, artist=q_artist, album=q_album, duration_ms=q_duration_ms,
                    use_cache=False, allow_netease=allow_netease, timeout_s=timeout_s,
                    want_words=True,
                )
            except Exception:  # noqa: BLE001
                fresh = None
                _set_last_error("fallo")
            failed = bool(get_last_error())
            _set_last_error("")
            if fresh is not None and fresh.synced:
                _write_result(key, fresh)
                return fresh
            if not failed:
                cached.words_checked = True
                _write_result(key, cached)
            return cached

    if not allow_network:
        return None

    def _finish(result: LyricsResult, synced_raw: str = "") -> LyricsResult:
        if want_words and result.synced:
            if _has_words(result.lines):
                result.words_checked = True
            else:
                _upgrade_words(
                    result, q_title, q_artist, q_duration_ms, allow_netease=allow_netease
                )
        if use_cache:
            # Con palabras las líneas pueden ser otras que las del LRC original.
            _write_result(key, result, "" if _has_words(result.lines) else synced_raw)
        return result

    with _retry_lock:
        cooldown_until = _retry_after_until
    if time.monotonic() < cooldown_until:
        if allow_netease:
            # El límite es de LRCLIB; NetEase es un proveedor independiente.
            netease_result, _netease_definitive = _fetch_netease_lyrics(
                q_title, q_artist, q_duration_ms, timeout_s=timeout_s
            )
            if netease_result is not None:
                return _finish(netease_result)
            if get_last_error():
                if raise_on_error:
                    raise LyricsFetchError(get_last_error())
                return None
        msg = "Proveedor de letras en espera por límite de peticiones."
        _set_last_error(msg)
        if raise_on_error:
            raise LyricsFetchError(msg)
        return None

    params: dict[str, Any] = {
        "track_name": q_title,
        "artist_name": q_artist,
    }
    if q_album:
        params["album_name"] = q_album
    if q_duration_ms > 0:
        params["duration"] = round(q_duration_ms / 1000)

    try:
        from core.platform import android_tls_verify

        resp = requests.get(
            LRCLIB_GET_URL,
            params=params,
            headers={"User-Agent": _USER_AGENT},
            timeout=timeout_s,
            verify=android_tls_verify(),
        )
    except requests.RequestException as exc:
        msg = f"Error de red al consultar letras: {exc}"
        _set_last_error(msg)
        if raise_on_error:
            raise LyricsFetchError(msg) from exc
        return None

    if _saturated(resp):
        if raise_on_error:
            raise LyricsFetchError(get_last_error())
        return None

    body: dict[str, Any] | None = None
    if resp.status_code == 404:
        # /api/get es exacto: un album_name de otra plataforma («Alright -
        # Single» de Apple) da 404 aunque LRCLIB tenga la letra. Antes de
        # cachear negativo: reintentar sin album y buscar con letra.
        body, definitive_404 = _lrclib_fallback_after_404(
            q_title, q_artist, q_album, q_duration_ms, timeout_s=timeout_s
        )
        if body is None:
            netease_definitive = True
            if allow_netease:
                # Respaldo NetEase antes de rendirse: solo si LRCLIB no encontró nada.
                netease_result, netease_definitive = _fetch_netease_lyrics(
                    q_title, q_artist, q_duration_ms, timeout_s=timeout_s
                )
                if netease_result is not None:
                    return _finish(netease_result)
            if not definitive_404 or not netease_definitive:
                _set_last_error(get_last_error() or "Respuesta incompleta del proveedor de letras.")
                if raise_on_error:
                    raise LyricsFetchError(get_last_error())
            if use_cache and definitive_404 and netease_definitive:
                _write_cache(key, {"not_found": True, "cached_at": time.time()})
            return None
    elif resp.status_code != 200:
        msg = f"Error HTTP {resp.status_code} al consultar letras."
        _set_last_error(msg)
        if raise_on_error:
            raise LyricsFetchError(msg)
        return None
    else:
        try:
            parsed = resp.json()
        except ValueError as exc:
            msg = "Respuesta inválida del proveedor de letras."
            _set_last_error(msg)
            if raise_on_error:
                raise LyricsFetchError(msg) from exc
            return None
        if not isinstance(parsed, dict):
            return None
        body = parsed

    # Si /api/get devolvió una edición con duración muy distinta (ej. radio edit),
    # buscamos en /api/search una versión sincronizada más cercana en duración.
    if q_duration_ms > 0:
        target_s = q_duration_ms / 1000.0
        got_dur = body.get("duration")
        if isinstance(got_dur, (int, float)) and abs(float(got_dur) - target_s) > _DURATION_MISMATCH_S:
            better = _search_lrclib_by_duration(
                q_title, q_artist, q_album, target_s, timeout_s=timeout_s
            )
            if better is not None:
                body = better

    synced_raw = str(body.get("syncedLyrics") or "")
    plain = str(body.get("plainLyrics") or "").strip()
    lines = parse_lrc(synced_raw)
    instrumental = bool(body.get("instrumental", False)) and not lines and not plain

    # Si /api/get devolvió instrumental (falso positivo frecuente en LRCLIB para
    # colaboraciones o variantes) o vacío, buscar en /api/search una entrada con letra real.
    if not lines and not plain and not get_last_error():
        target_s = (q_duration_ms / 1000.0) if q_duration_ms > 0 else None
        better_lyrics = _search_lrclib_with_lyrics(
            q_title, q_artist, target_s, timeout_s=timeout_s
        )
        if better_lyrics is not None:
            body = better_lyrics
            synced_raw = str(better_lyrics.get("syncedLyrics") or "")
            plain = str(better_lyrics.get("plainLyrics") or "").strip()
            lines = parse_lrc(synced_raw)
            instrumental = False

    # Respaldo NetEase también cuando LRCLIB no trajo letra utilizable
    # (incluido su falso «instrumental» frecuente).
    if allow_netease and not lines and not plain:
        netease_result, _netease_definitive = _fetch_netease_lyrics(
            q_title, q_artist, q_duration_ms, timeout_s=timeout_s
        )
        if netease_result is not None:
            return _finish(netease_result)

    if not lines and not plain and not instrumental:
        return None

    if lines and not plain:
        plain = "\n".join(line.text for line in lines if line.text)

    return _finish(
        LyricsResult(
            lines=_adopt_worded(lines, _parse_lyricsfile(body.get("lyricsfile"))),
            plain_text=plain,
            synced=bool(lines),
            instrumental=instrumental,
            source="lrclib",
        ),
        synced_raw,
    )


def _lrclib_fallback_after_404(
    title: str,
    artist: str,
    album: str,
    duration_ms: int,
    *,
    timeout_s: float = 10.0,
) -> tuple[dict[str, Any] | None, bool]:
    """Respaldo tras un 404 de ``/api/get``: reintento sin album y búsqueda con letra.

    Devuelve ``(body, definitive)``: ``definitive`` solo es True si el respaldo
    obtuvo respuestas HTTP sin errores de red, que es cuando tiene sentido
    escribir caché negativa.
    """
    saw_response = False
    saw_failure = False
    if album:
        params: dict[str, Any] = {"track_name": title, "artist_name": artist}
        if duration_ms > 0:
            params["duration"] = round(duration_ms / 1000)
        body: dict[str, Any] | None = None
        try:
            from core.platform import android_tls_verify

            resp = requests.get(
                LRCLIB_GET_URL,
                params=params,
                headers={"User-Agent": _USER_AGENT},
                timeout=timeout_s,
                verify=android_tls_verify(),
            )
            if _saturated(resp):
                return None, False
            saw_response = True
            if resp.status_code == 200:
                try:
                    parsed = resp.json()
                except ValueError:
                    parsed = None
                if isinstance(parsed, dict) and any(
                    k in parsed for k in ("plainLyrics", "syncedLyrics", "instrumental")
                ):
                    body = parsed
                else:
                    saw_failure = True
            elif resp.status_code != 404:
                saw_failure = True
        except requests.RequestException:
            saw_failure = True
            body = None
        if body is not None and (
            str(body.get("syncedLyrics") or "").strip()
            or str(body.get("plainLyrics") or "").strip()
        ):
            return body, True
    target_s = (duration_ms / 1000.0) if duration_ms > 0 else None
    best, search_saw_response, search_failed = _search_lrclib_with_lyrics_impl(
        title, artist, target_s, timeout_s=timeout_s
    )
    definitive = (saw_response or search_saw_response) and not (
        saw_failure or search_failed
    )
    return best, definitive


def _search_lrclib_by_duration(
    title: str,
    artist: str,
    album: str,
    target_s: float,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any] | None:
    """Consulta ``/api/search`` en LRCLIB y devuelve la versión más cercana en duración."""
    params: dict[str, Any] = {"track_name": title, "artist_name": artist}
    if album:
        params["album_name"] = album
    try:
        from core.platform import android_tls_verify

        resp = requests.get(
            LRCLIB_SEARCH_URL,
            params=params,
            headers={"User-Agent": _USER_AGENT},
            timeout=timeout_s,
            verify=android_tls_verify(),
        )
    except requests.RequestException:
        return None
    if _saturated(resp) or resp.status_code != 200:
        return None
    try:
        items = resp.json()
    except ValueError:
        return None
    if not isinstance(items, list):
        return None

    best: dict[str, Any] | None = None
    best_score: tuple[int, float] | None = None
    for cand in items:
        if not isinstance(cand, dict):
            continue
        dur = cand.get("duration")
        if not isinstance(dur, (int, float)):
            continue
        diff = abs(float(dur) - target_s)
        has_synced = 0 if str(cand.get("syncedLyrics") or "").strip() else 1
        score = (has_synced, diff)
        if best_score is None or score < best_score:
            best_score = score
            best = cand
    if best is not None and best_score is not None and best_score[1] <= _DURATION_MISMATCH_S:
        return best
    return None


def _search_lrclib_with_lyrics(
    title: str,
    artist: str,
    target_s: float | None,
    *,
    timeout_s: float = 10.0,
) -> dict[str, Any] | None:
    """Busca en ``/api/search`` un candidato con letra real (ignora falsos instrumentales)."""
    best, _saw_response, _saw_network = _search_lrclib_with_lyrics_impl(
        title, artist, target_s, timeout_s=timeout_s
    )
    return best


def _search_lrclib_with_lyrics_impl(
    title: str,
    artist: str,
    target_s: float | None,
    *,
    timeout_s: float = 10.0,
) -> tuple[dict[str, Any] | None, bool, bool]:
    """Como ``_search_lrclib_with_lyrics`` pero reporta si hubo respuesta HTTP
    y si alguna consulta falló por red (para no cachear ausencias transitorias)."""
    queries: list[dict[str, str]] = [
        {"track_name": title, "artist_name": artist},
        {"q": f"{title} {artist}".strip()},
    ]
    title_low = title.casefold().strip()
    saw_response = False
    saw_failure = False
    for params in queries:
        try:
            from core.platform import android_tls_verify

            resp = requests.get(
                LRCLIB_SEARCH_URL,
                params=params,
                headers={"User-Agent": _USER_AGENT},
                timeout=timeout_s,
                verify=android_tls_verify(),
            )
        except requests.RequestException:
            saw_failure = True
            continue
        if _saturated(resp):
            return None, True, True
        saw_response = True
        if resp.status_code == 404:
            continue
        if resp.status_code != 200:
            saw_failure = True
            continue
        try:
            items = resp.json()
        except ValueError:
            saw_failure = True
            continue
        if not isinstance(items, list):
            saw_failure = True
            continue

        best: dict[str, Any] | None = None
        best_score: tuple[int, int, float] | None = None
        for cand in items:
            if not isinstance(cand, dict) or not any(
                k in cand for k in ("plainLyrics", "syncedLyrics", "instrumental")
            ):
                saw_failure = True
                continue
            has_synced = bool(str(cand.get("syncedLyrics") or "").strip())
            has_plain = bool(str(cand.get("plainLyrics") or "").strip())
            if not has_synced and not has_plain:
                continue
            cand_title = str(cand.get("trackName") or cand.get("name") or "").casefold().strip()
            title_penalty = 0 if (not title_low or title_low in cand_title or cand_title in title_low) else 1
            dur = cand.get("duration")
            if target_s is not None and isinstance(dur, (int, float)):
                diff = abs(float(dur) - target_s)
                if diff > _DURATION_MISMATCH_S * 2:
                    continue
            else:
                diff = 0.0
            score = (title_penalty, 0 if has_synced else 1, diff)
            if best_score is None or score < best_score:
                best_score = score
                best = cand
        if best is not None:
            return best, saw_response, saw_failure
    return None, saw_response, saw_failure


def get_lyrics(
    track: Any = None,
    *,
    audio_path: str | Path = "",
    title: str = "",
    artist: str = "",
    album: str = "",
    duration_ms: int = 0,
    use_cache: bool = True,
    allow_network: bool = True,
    allow_netease: bool = True,
    raise_on_error: bool = False,
    want_words: bool = False,
) -> LyricsResult | None:
    """Orden: ``.lrc`` local -> tags embebidos -> caché ``config/lyrics/`` -> LRCLIB (y NetEase opcional)."""
    _set_last_error("")
    if audio_path:
        local = load_local_lyrics(audio_path)
        if local is not None:
            if want_words and local.synced and not _has_words(local.lines):
                # La letra local manda: del proveedor solo se toman las palabras.
                try:
                    other = fetch_lyrics(
                        track, title=title, artist=artist, album=album, duration_ms=duration_ms,
                        use_cache=use_cache, allow_network=allow_network,
                        allow_netease=allow_netease, want_words=True,
                    )
                    if other is not None:
                        local.lines = _align_words(local.lines, other.lines)
                except Exception:  # noqa: BLE001
                    pass
                _set_last_error("")
            return local
    return fetch_lyrics(
        track,
        title=title,
        artist=artist,
        album=album,
        duration_ms=duration_ms,
        use_cache=use_cache,
        allow_network=allow_network,
        allow_netease=allow_netease,
        raise_on_error=raise_on_error,
        want_words=want_words,
    )


# ── Traducción opcional de letras al idioma activo de la UI ───────────────

_TRANSLATE_URL = "https://clients5.google.com/translate_a/t"
_TRANSLATE_FALLBACK_URL = "https://translate.googleapis.com/translate_a/single"
_TRANSLATE_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
_TRANSLATE_CHUNK_CHARS = 1400


@dataclass
class LyricsTranslation:
    """Resultado de traducir las líneas de una letra al idioma de la interfaz."""

    lines: list[str]
    source_lang: str = ""
    target_lang: str = ""
    same_language: bool = False
    error: str = ""


def _normalize_lang_code(raw: str) -> str:
    code = str(raw or "").strip().lower().replace("_", "-")
    return code.split("-", 1)[0] if code else ""


def _translation_cache_key(lines: Sequence[str], target_lang: str) -> str:
    joined = "\n".join(str(ln or "") for ln in lines)
    digest = hashlib.sha1(f"{target_lang}|{joined}".encode("utf-8")).hexdigest()[:20]
    return f"tr_{target_lang}_{digest}"


def _read_translation_cache(key: str) -> LyricsTranslation | None:
    path = CACHE_DIR / f"{key}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    return LyricsTranslation(
        lines=[str(x or "") for x in (data.get("lines") or [])],
        source_lang=str(data.get("source_lang") or ""),
        target_lang=str(data.get("target_lang") or ""),
        same_language=bool(data.get("same_language", False)),
    )


def _translate_chunk_http(text: str, target_lang: str, timeout_s: float) -> tuple[str, str]:
    import httpx

    try:
        resp = httpx.get(
            _TRANSLATE_URL,
            params={
                "client": "dict-chrome-ex",
                "sl": "auto",
                "tl": target_lang,
                "q": text,
            },
            headers=_TRANSLATE_HEADERS,
            timeout=timeout_s,
        )
        resp.raise_for_status()
        data = resp.json()
        if isinstance(data, list) and data:
            first = data[0]
            if isinstance(first, list) and first:
                translated = str(first[0] or "")
                detected = _normalize_lang_code(str(first[1] if len(first) > 1 else ""))
                if translated:
                    return translated, detected
            elif isinstance(first, str) and first:
                return first, ""
    except Exception:
        pass

    resp = httpx.get(
        _TRANSLATE_FALLBACK_URL,
        params={
            "client": "gtx",
            "sl": "auto",
            "tl": target_lang,
            "dt": "t",
            "q": text,
        },
        headers=_TRANSLATE_HEADERS,
        timeout=timeout_s,
    )
    resp.raise_for_status()
    data = resp.json()
    if not isinstance(data, list) or not data:
        raise ValueError("Respuesta inválida del traductor")
    segments = data[0] if isinstance(data[0], list) else []
    translated = "".join(str(seg[0]) for seg in segments if isinstance(seg, list) and seg and seg[0])
    detected = _normalize_lang_code(str(data[2] if len(data) > 2 else ""))
    return translated, detected


def translate_lyrics_lines(
    lines: Sequence[str],
    target_lang: str,
    *,
    use_cache: bool = True,
    timeout_s: float = 8.0,
) -> LyricsTranslation:
    """Traduce ``lines`` a ``target_lang`` conservando el alineamiento 1:1.

    Si el idioma detectado coincide con ``target_lang``, omite la traducción
    y devuelve ``same_language=True``. Cachea en ``CACHE_DIR``.
    """
    target = _normalize_lang_code(target_lang) or "en"
    raw_lines = [str(ln or "").strip() for ln in lines]
    if not any(ln and ln != "♪" for ln in raw_lines):
        return LyricsTranslation(lines=[], target_lang=target, same_language=True)

    cache_key = _translation_cache_key(raw_lines, target)
    if use_cache:
        cached = _read_translation_cache(cache_key)
        if cached is not None:
            return cached

    # Agrupar líneas traducibles en bloques acotados conservando índices originales
    chunks: list[list[tuple[int, str]]] = []
    cur_chunk: list[tuple[int, str]] = []
    cur_len = 0
    for idx, text in enumerate(raw_lines):
        if not text or text == "♪":
            continue
        if cur_chunk and cur_len + len(text) + 1 > _TRANSLATE_CHUNK_CHARS:
            chunks.append(cur_chunk)
            cur_chunk = []
            cur_len = 0
        cur_chunk.append((idx, text))
        cur_len += len(text) + 1
    if cur_chunk:
        chunks.append(cur_chunk)

    out = [""] * len(raw_lines)
    detected_langs: list[str] = []
    try:
        for chunk in chunks:
            payload = "\n".join(text for _, text in chunk)
            translated_block, detected = _translate_chunk_http(payload, target, timeout_s)
            if detected:
                detected_langs.append(detected)
            # Si el primer bloque ya está en el idioma destino, omitir el resto
            if detected == target and len(chunks) == 1:
                res = LyricsTranslation(
                    lines=[],
                    source_lang=detected,
                    target_lang=target,
                    same_language=True,
                )
                if use_cache:
                    _write_cache(cache_key, {
                        "lines": [],
                        "source_lang": res.source_lang,
                        "target_lang": res.target_lang,
                        "same_language": True,
                    })
                return res
            t_lines = translated_block.splitlines()
            if len(t_lines) == len(chunk):
                for (orig_idx, orig_text), tr_text in zip(chunk, t_lines):
                    clean = tr_text.strip()
                    if clean and clean.casefold() != orig_text.casefold():
                        out[orig_idx] = clean
            elif t_lines:
                for i, (orig_idx, orig_text) in enumerate(chunk):
                    if i < len(t_lines):
                        clean = t_lines[i].strip()
                        if clean and clean.casefold() != orig_text.casefold():
                            out[orig_idx] = clean
    except Exception as exc:
        return LyricsTranslation(lines=[], target_lang=target, error=str(exc))

    dominant_lang = max(set(detected_langs), key=detected_langs.count) if detected_langs else ""
    same_lang = (dominant_lang == target) or not any(out)
    res = LyricsTranslation(
        lines=[] if same_lang else out,
        source_lang=dominant_lang,
        target_lang=target,
        same_language=same_lang,
    )
    if use_cache:
        _write_cache(cache_key, {
            "lines": res.lines,
            "source_lang": res.source_lang,
            "target_lang": res.target_lang,
            "same_language": res.same_language,
        })
    return res
