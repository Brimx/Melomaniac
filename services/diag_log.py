"""
services/diag_log.py — Logger de diagnóstico local (memoria + archivo rotativo)
═══════════════════════════════════════════════════════════════════════════════
Captura logs Python en un ring-buffer en memoria para lectura instantánea sin
I/O y en un archivo rotativo bajo ``CONFIG_DIR/melomaniac.log``, redactando
siempre secretos, credenciales y rutas sensibles antes de almacenar o escribir.
"""

from __future__ import annotations

from collections import deque
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import threading
from typing import Any

from services.crash_report import _safe_redact

_RING_MAXLEN = 300
_LOG_MAX_BYTES = 1_000_000
_LOG_BACKUP_COUNT = 2
_LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
_LOG_DATEFMT = "%Y-%m-%d %H:%M:%S"

_LOCK = threading.Lock()
_RING_BUFFER: deque[str] = deque(maxlen=_RING_MAXLEN)
_INSTALLED = False
_RING_HANDLER: logging.Handler | None = None
_FILE_HANDLER: logging.Handler | None = None


_APP_LOGGER_PREFIXES: tuple[str, ...] = (
    "melomaniac",
    "app",
    "core",
    "engine",
    "services",
    "ui",
    "root",
)


class _AppOrWarningFilter(logging.Filter):
    """Permite INFO+ para loggers propios y solo WARNING+ para terceros."""

    def filter(self, record: logging.LogRecord) -> bool:
        if record.levelno >= logging.WARNING:
            return True
        name = str(record.name or "")
        return name == "" or any(
            name == p or name.startswith(p + ".") for p in _APP_LOGGER_PREFIXES
        )


class _RedactingFormatter(logging.Formatter):
    """Formateador que redacta siempre cualquier secreto antes de emitir."""

    def format(self, record: logging.LogRecord) -> str:
        formatted = super().format(record)
        return _safe_redact(formatted)


class _RingBufferHandler(logging.Handler):
    """Almacena las últimas entradas redactadas en un ring-buffer en memoria."""

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = _safe_redact(self.format(record)).strip()
            if not line:
                return
            with _LOCK:
                _RING_BUFFER.append(line)
        except Exception:
            pass


class _SafeRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler con redacción garantizada y degradación silenciosa."""

    def format(self, record: logging.LogRecord) -> str:
        return _safe_redact(super().format(record))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            super().emit(record)
        except Exception:
            pass


def install_diag_logging(config_dir: str | Path, *, level: int = logging.INFO) -> None:
    """Instala el ring-buffer y el archivo rotativo en el logger raíz (idempotente)."""
    global _INSTALLED, _RING_HANDLER, _FILE_HANDLER

    root = logging.getLogger()
    with _LOCK:
        if _INSTALLED and _RING_HANDLER is not None and _RING_HANDLER in root.handlers:
            return

        formatter = _RedactingFormatter(_LOG_FORMAT, datefmt=_LOG_DATEFMT)
        noise_filter = _AppOrWarningFilter()

        ring_handler = _RingBufferHandler(level=level)
        ring_handler.setFormatter(formatter)
        ring_handler.addFilter(noise_filter)
        root.addHandler(ring_handler)
        _RING_HANDLER = ring_handler

        file_handler: logging.Handler | None = None
        try:
            base_dir = Path(config_dir)
            base_dir.mkdir(parents=True, exist_ok=True)
            log_path = os.path.join(str(base_dir), "melomaniac.log")
            file_handler = _SafeRotatingFileHandler(
                log_path,
                maxBytes=_LOG_MAX_BYTES,
                backupCount=_LOG_BACKUP_COUNT,
                encoding="utf-8",
            )
            file_handler.setLevel(level)
            file_handler.setFormatter(formatter)
            file_handler.addFilter(noise_filter)
            root.addHandler(file_handler)
        except Exception:
            # Degradación silenciosa si no hay permiso de escritura o ruta inválida.
            if file_handler is not None:
                try:
                    file_handler.close()
                except Exception:
                    pass
                file_handler = None
        _FILE_HANDLER = file_handler

        if root.level == logging.NOTSET or root.level > level:
            root.setLevel(level)

        _INSTALLED = True


def get_recent_logs(limit: int = 120) -> list[str]:
    """Devuelve hasta ``limit`` líneas recientes del ring-buffer sin tocar disco."""
    if limit <= 0:
        return []
    with _LOCK:
        if not _RING_BUFFER:
            return []
        return list(_RING_BUFFER)[-limit:]


def shutdown_diag_logging(*, clear_buffer: bool = False) -> None:
    """Desinstala los handlers de diagnóstico y cierra el archivo rotativo."""
    global _INSTALLED, _RING_HANDLER, _FILE_HANDLER

    root = logging.getLogger()
    with _LOCK:
        for handler in (_RING_HANDLER, _FILE_HANDLER):
            if handler is None:
                continue
            try:
                root.removeHandler(handler)
            except Exception:
                pass
            try:
                handler.close()
            except Exception:
                pass
        _RING_HANDLER = None
        _FILE_HANDLER = None
        _INSTALLED = False
        if clear_buffer:
            _RING_BUFFER.clear()


__all__ = [
    "get_recent_logs",
    "install_diag_logging",
    "shutdown_diag_logging",
]
