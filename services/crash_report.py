"""
services/crash_report.py — Captura persistente de fallos y texto de diagnóstico
═══════════════════════════════════════════════════════════════════════════════
Persiste tracebacks de excepciones Python no manejadas (hilo principal, hilos
secundarios, event loop asyncio) y señales fatales (``faulthandler``) bajo
``CONFIG_DIR`` para que sigan disponibles en el siguiente arranque al copiar
el diagnóstico o enviar feedback (F2).
"""

from __future__ import annotations

from datetime import datetime, timezone
import faulthandler
import os
from pathlib import Path
import platform
import shutil
import sys
import threading
import traceback
from typing import Any, Sequence

from core.config import APP_VERSION, BUILD_VERSION
from services.authentication import CONFIG_DIR, ensure_config_dir
from services.tombstone import summarize_tombstone

_MAX_CRASH_FILE_CHARS = 8000
_MAX_DIAG_TRACE_CHARS = 4000
_MAX_DIAG_LOG_LINES = 25
_MAX_DIAG_LOG_CHARS = 3000

_HOOKS_INSTALLED = False
_FAULT_FILE_HANDLE: Any = None
_LOCK = threading.Lock()


def _safe_redact(text: str) -> str:
    if not text:
        return ""
    try:
        from services.feedback_client import redact_text

        return redact_text(text)
    except Exception:
        return text.replace("\x00", "")


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def crash_log_path(config_dir: Path | None = None) -> Path:
    base = Path(config_dir) if config_dir is not None else CONFIG_DIR
    return base / "last_crash.log"


def fault_log_path(config_dir: Path | None = None) -> Path:
    base = Path(config_dir) if config_dir is not None else CONFIG_DIR
    return base / "last_fault.log"


def prev_fault_log_path(config_dir: Path | None = None) -> Path:
    base = Path(config_dir) if config_dir is not None else CONFIG_DIR
    return base / "prev_fault.log"


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text, encoding="utf-8", errors="replace")
    os.replace(tmp, path)


def record_exception(
    source: str,
    exc: BaseException | None,
    *,
    tb: Any = None,
    extra: str = "",
    config_dir: Path | None = None,
) -> str:
    """Formatea, redacta y persiste un traceback en ``last_crash.log``."""
    lines = [
        f"Timestamp: {_utc_now()}",
        f"Version: v{APP_VERSION}",
        f"OS: {platform.system()} {platform.release()} ({platform.machine()})",
        f"Source: {source}",
    ]
    if extra.strip():
        lines.append(f"Detail: {extra.strip()[:300]}")

    if exc is not None:
        tb_obj = tb if tb is not None else exc.__traceback__
        formatted = "".join(traceback.format_exception(type(exc), exc, tb_obj)).strip()
    else:
        formatted = "".join(traceback.format_stack()[:-1]).strip()

    if formatted:
        lines.append("Traceback:")
        lines.append(formatted)

    payload = _safe_redact("\n".join(lines)).strip()
    if len(payload) > _MAX_CRASH_FILE_CHARS:
        payload = payload[-_MAX_CRASH_FILE_CHARS:]

    try:
        with _LOCK:
            if config_dir is None:
                ensure_config_dir()
            _atomic_write_text(crash_log_path(config_dir), payload + "\n")
    except Exception:
        pass
    return payload


def record_asyncio_exception(
    context: dict[str, Any],
    *,
    config_dir: Path | None = None,
) -> str:
    """Registra una excepción no manejada recibida por el handler de asyncio."""
    exc = context.get("exception")
    msg = str(context.get("message") or "").strip()
    task = context.get("future") or context.get("task")
    extra_parts = [p for p in (msg, f"task={task!r}" if task is not None else "") if p]
    return record_exception(
        "asyncio",
        exc if isinstance(exc, BaseException) else None,
        extra=" | ".join(extra_parts),
        config_dir=config_dir,
    )


def install_crash_hooks(config_dir: Path | None = None) -> None:
    """Instala hooks globales (sys, threading y faulthandler) de forma idempotente."""
    global _HOOKS_INSTALLED, _FAULT_FILE_HANDLE
    with _LOCK:
        if _HOOKS_INSTALLED:
            return
        _HOOKS_INSTALLED = True

    orig_sys_hook = sys.excepthook

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        if not issubclass(exc_type, KeyboardInterrupt):
            record_exception("sys.excepthook", exc_value, tb=exc_tb, config_dir=config_dir)
        try:
            orig_sys_hook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = _sys_hook

    orig_thread_hook = getattr(threading, "excepthook", None)
    if orig_thread_hook is not None:
        def _thread_hook(args) -> None:
            if not issubclass(args.exc_type, SystemExit):
                tname = getattr(args.thread, "name", "unknown") if args.thread else "unknown"
                record_exception(
                    "threading.excepthook",
                    args.exc_value,
                    tb=args.exc_traceback,
                    extra=f"thread={tname}",
                    config_dir=config_dir,
                )
            try:
                orig_thread_hook(args)
            except Exception:
                pass

        threading.excepthook = _thread_hook

    # Rota un posible fallo nativo de la sesión anterior antes de habilitar faulthandler.
    try:
        if config_dir is None:
            ensure_config_dir()
        fault_path = fault_log_path(config_dir)
        prev_path = prev_fault_log_path(config_dir)
        if fault_path.is_file() and fault_path.stat().st_size > 0:
            try:
                shutil.copy2(fault_path, prev_path)
            except OSError:
                pass
        fh = fault_path.open("w", encoding="utf-8", errors="replace")
        faulthandler.enable(file=fh, all_threads=True)
        _FAULT_FILE_HANDLE = fh
    except Exception:
        pass


def read_last_crash(
    config_dir: Path | None = None,
    *,
    max_chars: int = _MAX_DIAG_TRACE_CHARS,
) -> str:
    """Devuelve el último traceback Python persistido (redactado) o cadena vacía."""
    path = crash_log_path(config_dir)
    if not path.is_file():
        return ""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""
    if not raw:
        return ""
    safe = _safe_redact(raw).strip()
    return safe[-max_chars:] if len(safe) > max_chars else safe


def read_last_fault(
    config_dir: Path | None = None,
    *,
    max_chars: int = 3000,
) -> str:
    """Devuelve el último volcado de faulthandler (actual o de la sesión previa)."""
    for candidate in (fault_log_path(config_dir), prev_fault_log_path(config_dir)):
        if not candidate.is_file():
            continue
        try:
            raw = candidate.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            continue
        if raw:
            safe = _safe_redact(raw).strip()
            return safe[-max_chars:] if len(safe) > max_chars else safe
    return ""


def format_android_diagnostics(diag: dict[str, Any] | None) -> list[str]:
    """Formatea métricas nativas de Android, motivos de cierre y tracebacks."""
    if not isinstance(diag, dict) or not diag:
        return []
    lines: list[str] = []
    device = str(diag.get("device") or "").strip()
    android_ver = str(diag.get("android") or "").strip()
    abi = str(diag.get("abi") or "").strip()
    if device:
        lines.append(f"Android device: {device}")
    if android_ver:
        lines.append(f"Android OS: {android_ver}" + (f" ({abi})" if abi else ""))
    avail = diag.get("mem_avail_mb")
    total = diag.get("mem_total_mb")
    if isinstance(avail, int) and isinstance(total, int) and total > 0:
        low_tag = " [LOW MEMORY]" if diag.get("low_memory") else ""
        lines.append(f"Android RAM: {avail} MB avail / {total} MB total{low_tag}")

    haptics = diag.get("haptics")
    if isinstance(haptics, dict) and haptics:
        lines.append("Android haptics: " + ", ".join(f"{k}={v}" for k, v in haptics.items()))

    exit_reasons = diag.get("exit_reasons")
    if isinstance(exit_reasons, (list, tuple)) and exit_reasons:
        lines.append("")
        lines.append("--- Android process exit reasons ---")
        for item in exit_reasons[:3]:
            text = _safe_redact(str(item)).strip()
            if text:
                lines.append(text)

    media3_errors = diag.get("media3_errors")
    if isinstance(media3_errors, (list, tuple)) and media3_errors:
        lines.append("")
        lines.append("--- Media3 / ExoPlayer recent errors ---")
        for item in media3_errors[-5:]:
            text = _safe_redact(str(item)).strip()
            if text:
                lines.append(text)

    native_crash = str(diag.get("native_crash") or "").strip()
    if native_crash:
        lines.append("")
        lines.append("--- Last Android JVM crash traceback ---")
        lines.append(_safe_redact(native_crash)[-3500:])

    native_trace = summarize_tombstone(str(diag.get("native_trace_b64") or ""))
    if native_trace:
        lines.append("")
        lines.append("--- Last Android native crash (tombstone) ---")
        lines.append(_safe_redact(native_trace)[:3500])

    return lines


def build_crash_excerpt(
    *,
    android_diag: dict[str, Any] | None = None,
    config_dir: Path | None = None,
    max_chars: int = 2400,
) -> str:
    """Resumen compacto de fallos persistidos para adjuntar automáticamente en Feedback."""
    sections: list[str] = []
    if isinstance(android_diag, dict) and android_diag:
        exit_reasons = android_diag.get("exit_reasons") or []
        media3_errors = android_diag.get("media3_errors") or []
        native_crash = str(android_diag.get("native_crash") or "").strip()
        if exit_reasons:
            sections.append("[Android exits]\n" + "\n".join(str(x) for x in exit_reasons[:2]))
        if media3_errors:
            sections.append("[Media3 errors]\n" + "\n".join(str(x) for x in media3_errors[-3:]))
        if native_crash:
            sections.append("[Android crash]\n" + _safe_redact(native_crash)[-1200:])
        native_trace = summarize_tombstone(str(android_diag.get("native_trace_b64") or ""), max_frames=12)
        if native_trace:
            sections.append("[Android native crash]\n" + _safe_redact(native_trace)[:1200])

    py_crash = read_last_crash(config_dir=config_dir, max_chars=1400)
    if py_crash:
        sections.append("[Last Python traceback]\n" + py_crash)

    py_fault = read_last_fault(config_dir=config_dir, max_chars=900)
    if py_fault:
        sections.append("[Last native fault]\n" + py_fault)

    combined = _safe_redact("\n\n".join(sections)).strip()
    return combined[-max_chars:] if len(combined) > max_chars else combined


def format_audio_diagnostics(diag: dict[str, Any] | None) -> list[str]:
    """Formatea métricas del backend de audio de escritorio (p. ej. libmpv)."""
    if not isinstance(diag, dict) or not diag:
        return []
    parts: list[str] = []
    for key in (
        "backend",
        "ao",
        "audio_buffer",
        "cache",
        "demuxer_cache_duration",
        "paused_for_cache",
    ):
        val = diag.get(key)
        if val is not None and val != "":
            parts.append(f"{key}={_safe_redact(str(val)).strip()}")
    if not parts:
        return []
    return ["Audio diagnostics: " + ", ".join(parts)]


def build_diagnostics_text(
    *,
    log_lines: Sequence[str] | None = None,
    audio_backend: str = "",
    android_diag: dict[str, Any] | None = None,
    audio_diag: dict[str, Any] | None = None,
    config_dir: Path | None = None,
) -> str:
    """Construye el bloque completo de diagnóstico (entorno + tracebacks + log reciente)."""
    import flet as ft
    from engine.download_paths import resolve_ffmpeg_path
    from engine.native_audio import is_available as _native_available
    from services.updater import detect_channel

    try:
        import yt_dlp as _yt_dlp

        ytdlp_ver = str(getattr(getattr(_yt_dlp, "version", None), "__version__", "unknown"))
    except Exception:
        ytdlp_ver = "unavailable"
    ffmpeg_ok = bool(shutil.which("ffmpeg") or resolve_ffmpeg_path())

    if audio_diag is None:
        try:
            from services.mpv_audio_backend import get_active_audio_diagnostics

            audio_diag = get_active_audio_diagnostics()
        except Exception:
            audio_diag = None

    lines = [
        f"Melomaniac: v{BUILD_VERSION}",
        f"Channel: {detect_channel().value}",
        f"OS: {platform.system()} {platform.release()} ({platform.machine()})",
        f"Python: {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        f"Flet: {getattr(ft, '__version__', 'unknown')}",
        f"Desktop flavor: {os.environ.get('FLET_DESKTOP_FLAVOR', 'default')}",
        f"AppImage: {'yes' if os.environ.get('APPIMAGE') else 'no'}",
        f"Audio backend: {audio_backend or 'unknown'}",
        f"yt-dlp: {ytdlp_ver}",
        f"ffmpeg: {'available' if ffmpeg_ok else 'missing'}",
        f"Native reader: {'available' if _native_available() else 'mutagen'}",
    ]

    audio_lines = format_audio_diagnostics(audio_diag)
    if audio_lines:
        lines.extend(audio_lines)

    android_lines = format_android_diagnostics(android_diag)
    if android_lines:
        lines.extend(android_lines)

    py_crash = read_last_crash(config_dir=config_dir)
    if py_crash:
        lines.extend(["", "--- Last Python traceback ---", py_crash])

    py_fault = read_last_fault(config_dir=config_dir)
    if py_fault:
        lines.extend(["", "--- Last native signal fault ---", py_fault])

    clean_logs = [str(line).strip() for line in (log_lines or ()) if str(line).strip()]
    if clean_logs:
        tail = _safe_redact("\n".join(clean_logs[-_MAX_DIAG_LOG_LINES:])).strip()
        if len(tail) > _MAX_DIAG_LOG_CHARS:
            tail = tail[-_MAX_DIAG_LOG_CHARS:]
        if tail:
            lines.extend(["", "--- Recent session log ---", tail])

    try:
        from services.diag_log import get_recent_logs

        diag_logs = [str(line).strip() for line in get_recent_logs() if str(line).strip()]
    except Exception:
        diag_logs = []
    if diag_logs:
        diag_tail = _safe_redact("\n".join(diag_logs)).strip()
        if len(diag_tail) > _MAX_DIAG_LOG_CHARS:
            diag_tail = diag_tail[-_MAX_DIAG_LOG_CHARS:]
        if diag_tail:
            lines.extend(["", "--- Recent diagnostic log ---", diag_tail])

    return "\n".join(lines)


__all__ = [
    "build_crash_excerpt",
    "build_diagnostics_text",
    "crash_log_path",
    "fault_log_path",
    "format_android_diagnostics",
    "format_audio_diagnostics",
    "install_crash_hooks",
    "prev_fault_log_path",
    "read_last_crash",
    "read_last_fault",
    "record_asyncio_exception",
    "record_exception",
]
