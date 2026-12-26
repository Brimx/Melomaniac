"""Temporizador e intercambio de control de la bandeja de escritorio."""
from __future__ import annotations

import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from secrets import token_hex
from threading import Event, Thread

from core.jobs import JobJournal


_RETRY_SECONDS = 30
_ENDPOINT = "tray.endpoint"
_APP_ENDPOINT = "app.endpoint"


class SingleInstanceGuard:
    """Garantiza una única ventana de escritorio y activa la existente al relanzar."""

    def __init__(self, config_dir: Path) -> None:
        self._config_dir = Path(config_dir)
        self._journal = JobJournal(self._config_dir / "jobs.sqlite3")
        self._endpoint = self._config_dir / _APP_ENDPOINT
        self._ready = Event()
        self._acquired = False
        self._other_instance = False
        self._address: tuple[int, str] | None = None
        self._on_activate = None
        self._thread: Thread | None = None

    def set_on_activate(self, cb) -> None:
        self._on_activate = cb

    def start(self, *, downloads: bool = False, wait_s: float = 0.0) -> bool:
        """Toma el bloqueo de instancia única o avisa a la instancia ya abierta.

        ``wait_s`` da tiempo a que cierre la versión anterior al reiniciar tras
        una actualización; sin él, la nueva se cerraría creyéndose duplicada.

        Devuelve True si esta instancia es la principal (o si el guardián falló
        por un error local que no implica otra ventana abierta); False solo si
        ya había otra instancia abierta (a la que se le pidió mostrarse al frente).
        """
        try:
            self._config_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return True
        release_by = time.monotonic() + wait_s
        while True:
            self._ready.clear()
            self._acquired = False
            self._other_instance = False
            self._thread = Thread(target=self._run, name="single-instance", daemon=True)
            self._thread.start()
            self._ready.wait(timeout=3.0)
            if self._acquired or not self._other_instance:
                return True
            if time.monotonic() >= release_by:
                break
            time.sleep(0.1)
        deadline = time.monotonic() + 2.0
        action = "downloads" if downloads else "show"
        while True:
            try:
                port, token = json.loads(self._endpoint.read_text(encoding="ascii"))
                _message(int(port), str(token), action)
                return False
            except (OSError, ValueError, TypeError):
                if time.monotonic() >= deadline:
                    return False
                time.sleep(0.05)

    def close(self) -> None:
        address = self._address
        if address is not None:
            try:
                _message(*address, "stop")
            except OSError:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        self._thread = None

    def _run(self) -> None:
        try:
            with self._journal.claim("app-instance") as claimed:
                if not claimed:
                    self._other_instance = True
                    return
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
                    listener.bind(("127.0.0.1", 0))
                    port = listener.getsockname()[1]
                    token = token_hex(16)
                    temporary = self._endpoint.with_suffix(".tmp")
                    temporary.write_text(json.dumps([port, token]), encoding="ascii")
                    temporary.replace(self._endpoint)
                    self._address = (port, token)
                    self._acquired = True
                    self._ready.set()
                    try:
                        while True:
                            raw, _ = listener.recvfrom(256)
                            parts = raw.decode("ascii", "ignore").split(None, 1)
                            if len(parts) != 2 or parts[0] != token:
                                continue
                            cmd = parts[1].strip()
                            if cmd == "stop":
                                break
                            if cmd in ("show", "downloads"):
                                cb = self._on_activate
                                if callable(cb):
                                    try:
                                        cb(cmd == "downloads")
                                    except Exception:
                                        pass
                    finally:
                        self._address = None
                        try:
                            self._endpoint.unlink(missing_ok=True)
                        except OSError:
                            pass
        except Exception:
            # Un error local (socket, permisos, SQLite, disco) no implica que
            # exista otra ventana abierta: permitir que la app arranque igual.
            pass
        finally:
            self._ready.set()


def next_due(path: Path) -> float | None:
    """Consulta sin abrir el diario de escritura ni importar los proveedores."""
    uri = path.resolve().as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=1)) as db:
            return db.execute("""
                SELECT MIN(COALESCE(json_extract(payload, '$.next_due'), 0))
                FROM sync_links
                WHERE json_extract(payload, '$.enabled') = 1
                  AND json_extract(payload, '$.while_open') = 1
            """).fetchone()[0]
    except sqlite3.OperationalError as exc:
        if not path.exists() or str(exc).startswith("no such table:"):
            return None
        raise


def _online() -> bool:
    """Sin red, la ejecución fallaría la verificación de cuenta y esperaría otro intervalo."""
    try:
        return bool(socket.getaddrinfo("music.apple.com", 443, type=socket.SOCK_STREAM))
    except OSError:
        return False


def _message(port: int, token: str, action: str) -> None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        sender.sendto(f"{token} {action}".encode("ascii"), ("127.0.0.1", port))


def stop_running_tray(config_dir: Path, *, downloads: bool = False) -> bool:
    """Devuelve False si la bandeja se encarga de abrir la ventana al liberar el worker."""
    if not config_dir.is_dir():
        return True
    journal = JobJournal(config_dir / "jobs.sqlite3")
    deadline = time.monotonic() + 2
    while True:
        with journal.claim("tray") as claimed:
            if claimed:
                return True
        try:
            port, token = json.loads((config_dir / _ENDPOINT).read_text(encoding="ascii"))
            _message(port, token, "downloads" if downloads else "open")
            return False
        except (OSError, ValueError):
            if time.monotonic() >= deadline:
                # Existe otro dueño. Evitar que la interfaz y el worker arranquen juntos.
                return False
            time.sleep(0.05)


class TrayRuntime:
    def __init__(self, config_dir: Path, command: list[str], *, on_exit=None, notify=None,
                 startup: bool = False) -> None:
        self._startup = startup
        self._journal = JobJournal(config_dir / "jobs.sqlite3")
        self._endpoint = config_dir / _ENDPOINT
        self._command = command
        self._env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1") if getattr(sys, "frozen", False) else None
        self._on_exit = on_exit
        self._notify = notify
        self._ready = Event()
        self._address = None
        self._paused = False
        self._thread = Thread(target=self._run, name="tray-runtime", daemon=True)

    @property
    def paused(self) -> bool:
        return self._paused

    def start(self) -> bool:
        self._thread.start()
        self._ready.wait()
        return self._address is not None

    def _send(self, action: str) -> None:
        address = self._address
        if address is not None:
            _message(*address, action)

    def set_paused(self, paused: bool) -> None:
        self._paused = paused
        self._send("wake")

    def sync_now(self) -> None:
        self._send("sync")

    def open_app(self, downloads: bool = False) -> None:
        self._send("downloads" if downloads else "open")

    def stop(self) -> None:
        self._send("stop")

    def join(self) -> None:
        self._thread.join()

    def _run(self) -> None:
        try:
            with self._journal.claim("tray") as claimed:
                if not claimed:
                    return
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as listener:
                    listener.bind(("127.0.0.1", 0))
                    port = listener.getsockname()[1]
                    token = token_hex(16)
                    temporary = self._endpoint.with_suffix(".tmp")
                    temporary.write_text(json.dumps([port, token]), encoding="ascii")
                    temporary.replace(self._endpoint)
                    self._address = (port, token)
                    self._ready.set()
                    try:
                        reopen = self._watch(listener, token)
                    finally:
                        self._address = None
                        self._endpoint.unlink(missing_ok=True)
            if reopen is not None:
                subprocess.Popen(self._command + reopen, env=self._env, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        finally:
            self._ready.set()
            if self._on_exit:
                self._on_exit()

    def _notify_links(self, runs: list[dict]) -> None:
        """Mismo criterio que la ventana; las descargas ya cuentan en su propio aviso."""
        notices = []
        for run in runs:
            changes = run.get("changes") or {}
            added = changes.get("added", 0) if run.get("remote") else 0
            review, alert = changes.get("review", 0), bool(run.get("alert"))
            if added or review or alert:
                notices.append({"name": run.get("name", ""), "added": added, "review": review, "alert": alert})
        if notices:
            from core.activity import notice_text

            self._notify("config.tray.notice", text=notice_text(notices))

    def _watch(self, listener: socket.socket, token: str) -> list[str] | None:
        prefix = token.encode("ascii") + b" "
        retry_at = 0.0
        startup = self._startup
        while True:
            timeout = None
            if startup and not self.paused:
                timeout = max(0, retry_at - time.time())
            elif not self.paused:
                try:
                    due = next_due(self._journal.path)
                    if due is not None:
                        timeout = max(0, max(due, retry_at) - time.time())
                except sqlite3.Error:
                    timeout = _RETRY_SECONDS
            listener.settimeout(timeout)
            try:
                message = listener.recv(256)
            except (socket.timeout, BlockingIOError):
                message = prefix + (b"startup" if startup else b"due")
            if not message.startswith(prefix):
                continue
            action = message[len(prefix):]
            if action == b"open":
                return []
            if action == b"downloads":
                return ["--show-downloads"]
            if action == b"stop":
                return None
            if self.paused or action not in (b"sync", b"due", b"startup"):
                continue
            if action != b"sync" and not _online():
                retry_at = time.time() + _RETRY_SECONDS
                continue
            # El arranque cuenta como apertura: incluye los vínculos «al abrir» vencidos.
            options = ["--sync-once"]
            if action == b"startup":
                startup = False
            else:
                options.append("--while-open")
            if action == b"sync":
                options.append("--force")
            try:
                if self._notify:
                    try:
                        scheduled = next_due(self._journal.path)
                    except sqlite3.Error:
                        scheduled = None
                    if scheduled is not None and (action == b"sync" or scheduled <= time.time()):
                        self._notify("config.tray.started")
                result = subprocess.run(self._command + options, stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=False, env=self._env,
                               creationflags=subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
                if self._notify and result.stdout:
                    report = json.loads(result.stdout)
                    count = sum(run.get("downloaded", 0) for run in report["runs"])
                    if count:
                        self._notify("config.tray.completed", count=count)
                    self._notify_links(report["runs"])
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                pass
            retry_at = time.time() + _RETRY_SECONDS
