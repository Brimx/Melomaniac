"""Entrega de la ventana al residente de escritorio. Sin importaciones de Flet."""
import asyncio
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

from core.i18n import get_language, set_language, t


BACKGROUND_FLAG = "--background"
# Reinicio de rescate: restaurar la sesión una vez.
RESTORE_ENV = "MELOMANIAC_RESTORE_SESSION"


def command():
    if getattr(sys, "frozen", False):
        return [os.environ.get("APPIMAGE") or sys.executable] if sys.platform == "linux" else [sys.executable]
    return [sys.executable, str(Path(__file__).resolve().parents[1] / "app.py")]


async def launch(config_dir):
    env = dict(os.environ, MELOMANIAC_CONFIG_DIR=str(config_dir))
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    process = await asyncio.create_subprocess_exec(
        *command(), "--tray", get_language(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, env=env, **kwargs,
    )
    try:
        if (await asyncio.wait_for(process.stdout.readline(), 12)).strip() != b"ready":
            raise RuntimeError("tray unavailable")
    except BaseException:
        if process.returncode is None:
            try:
                process.terminate()
            except ProcessLookupError:
                pass
        await process.wait()
        raise
    return process


def _spawn_detached(args, env):
    if getattr(sys, "frozen", False):
        env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {"start_new_session": True}
    subprocess.Popen([*command(), *args], stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, **kwargs)


def start_background(config_dir):
    """Deja el residente sin ventana al cerrar la aplicación."""
    _spawn_detached([BACKGROUND_FLAG, get_language()], dict(os.environ, MELOMANIAC_CONFIG_DIR=str(config_dir)))


def relaunch(args=()):
    """Arranca otra vez la app; espera a que esta suelte el bloqueo de instancia."""
    from services.updater import RELAUNCH_ENV

    # La nueva debe retomar la cola aunque «reanudar al abrir» esté apagado.
    _spawn_detached(list(args), dict(os.environ, **{RELAUNCH_ENV: "1", RESTORE_ENV: "1"}))


_PLAYBACK_COMMANDS = {
    "playpause": "_on_play_pause_click",
    "prev": "_on_prev_click",
    "next": "_on_next_click",
}


def _playback_state(player) -> dict:
    """Estado que la bandeja usa para su menú de reproducción."""
    current = getattr(getattr(player, "queue", None), "current", None)
    track = getattr(current, "track", None)
    name = str(getattr(track, "name", "") or "").strip()
    artist = str(getattr(track, "artist", "") or "").strip()
    label = f"{name} — {artist}" if name and artist else name or artist
    if len(label) > 60:
        label = label[:59] + "…"
    return {"playing": bool(getattr(player, "wants_playback", False)), "label": label}


async def wait_for_handoff(process, state, wake=None, player=None, *, poll_s: float = 0.5):
    """Durante un lote en curso el dueño de la cola conserva los trabajos.

    Con ``wake`` (app hibernada) no se suelta el control: se espera a que alguien
    pida volver o salir, desde la bandeja o desde la propia app. Con ``player``
    la bandeja recibe la pista y los controles de reproducción siguen vivos.
    """
    action = asyncio.create_task(process.stdout.readline())
    asked = [action] if wake is None else [action, wake]
    initial = len(getattr(state, "download_done", ()))
    sent: tuple | None = None
    poller: asyncio.Task | None = None

    async def _send(line: str) -> None:
        process.stdin.write((line + "\n").encode("utf-8"))
        drain = getattr(process.stdin, "drain", None)
        if callable(drain):
            try:
                await drain()
            except Exception:
                pass

    async def _push_state(*, force: bool = False) -> None:
        nonlocal sent
        if player is None:
            return
        try:
            payload = _playback_state(player)
        except Exception:
            return
        key = (payload["playing"], payload["label"])
        if not force and key == sent:
            return
        sent = key
        await _send("state " + json.dumps(payload, ensure_ascii=False))

    async def _poll_state() -> None:
        while True:
            await asyncio.sleep(poll_s)
            await _push_state()

    def _play(command: str) -> None:
        method = getattr(player, _PLAYBACK_COMMANDS[command], None)
        if callable(method):
            try:
                method()
            except Exception:
                pass

    try:
        await _push_state(force=True)
        if player is not None:
            poller = asyncio.create_task(_poll_state())
        while True:
            jobs = [getattr(state, "_download_task", None),
                    *getattr(getattr(state, "playlist_sync", None), "active_runs", ())]
            active = [job for job in jobs if job is not None and not job.done()]
            if not active:
                if wake is None:
                    break
                count = len(getattr(state, "download_done", ())) - initial
                if count > 0:
                    await _send(f"completed {count}")
                    initial += count
            done, _ = await asyncio.wait([*active, *asked], return_when=asyncio.FIRST_COMPLETED)
            if wake is not None and wake in done:
                return wake.result()
            if action in done:
                raw = action.result().strip()
                line = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw or "")
                line = line.strip()
                if line in _PLAYBACK_COMMANDS and player is not None:
                    _play(line)
                    await _push_state(force=True)
                    action = asyncio.create_task(process.stdout.readline())
                    asked[0] = action
                    continue
                if wake is not None and wake.done():
                    return wake.result()
                return line if line in ("open", "downloads", "quit") else "open"
            if not active and wake is None:
                break
        if wake is not None and wake.done():
            return wake.result()
        count = len(getattr(state, "download_done", ())) - initial
        if count > 0:
            await _send(f"completed {count}")
        return "detach"
    finally:
        for task in (poller, action):
            if task is not None and not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)


class Tray:
    def __init__(self, config_dir, *, background=False):
        from services.tray_runtime import TrayRuntime

        self.runtime = TrayRuntime(config_dir, command(), on_exit=lambda: self.stop(), notify=self.notify,
                                   startup=background)
        self.background = background
        self._send_notice = lambda message: None
        self.attached = True
        self.stop = lambda: None
        self.refresh = lambda: None
        self.icon_path = Path(__file__).resolve().parents[1] / "resources" / "icon.png"
        self._lock = threading.Lock()
        self._closing = False
        self.playing = False
        self.track_label = ""

    def notify(self, key, **values):
        try:
            self._send_notice(t(key, **values))
        except Exception:
            # Las notificaciones del escritorio son opcionales.
            pass

    def _update_state(self, raw: str) -> None:
        try:
            payload = json.loads(raw)
        except ValueError:
            return
        if not isinstance(payload, dict):
            return
        self.playing = bool(payload.get("playing"))
        self.track_label = str(payload.get("label") or "")
        self.refresh()

    def actions(self):
        items = []
        if self.attached and self.track_label:
            items.append(("track", self.track_label))
        items += [("open", t("config.tray.open")), ("downloads", t("nav.downloads"))]
        if self.attached:
            if self.track_label:
                items += [
                    ("playpause", t("player.mini.pause" if self.playing else "player.mini.play")),
                    ("prev", t("config.tray.previous")),
                    ("next", t("config.tray.next")),
                ]
        else:
            items.append(("pause", t("config.tray.resume" if self.runtime.paused else "config.tray.pause")))
            if not self.runtime.paused:
                items.append(("sync", t("config.tray.sync")))
        items.append(("quit", t("config.tray.quit")))
        return items

    def select(self, action):
        with self._lock:
            if self._closing:
                return
            if self.attached:
                if action in _PLAYBACK_COMMANDS:
                    print(action, flush=True)
                    return
                if action not in ("open", "downloads", "quit"):
                    return
                self._closing = True
                print(action, flush=True)
                self.stop()
            elif action == "sync":
                self.runtime.sync_now()
            elif action == "pause":
                self.runtime.set_paused(not self.runtime.paused)
                self.refresh()
            elif action == "quit":
                self.runtime.stop()
            elif action in ("open", "downloads"):
                self.runtime.open_app(downloads=action == "downloads")

    def ready(self):
        if self.background:
            # Sin ventana que entregue el control. Si ya hay otro residente, este termina.
            if self.runtime.start():
                self.attached = False
                self.refresh()
            else:
                self.stop()
            return
        print("ready", flush=True)

        def transfer():
            self.notify("config.tray.active")
            line = ""
            while True:
                raw = sys.stdin.readline()
                if not raw:
                    break
                line = raw.strip()
                if line.startswith("completed "):
                    count = line.removeprefix("completed ")
                    if count.isdecimal():
                        self.notify("config.tray.completed", count=count)
                    continue
                if line.startswith("state "):
                    self._update_state(line[6:])
                    continue
                break
            with self._lock:
                if self._closing:
                    return
                if line != "detach" or not self.runtime.start():
                    self.stop()
                    return
                self.attached = False
                self.refresh()
        threading.Thread(target=transfer, name="tray-handoff", daemon=True).start()

    def run(self):
        if sys.platform.startswith("linux"):
            from services.linux_tray import run
            asyncio.run(run(self))
            return

        import pystray
        from PIL import Image

        def item(action, label):
            if action == "track":
                return pystray.MenuItem(label, None, enabled=False)
            return pystray.MenuItem(label, lambda: self.select(action), default=action == "open")

        with Image.open(self.icon_path) as image:
            image.thumbnail((64, 64))
            icon = pystray.Icon("Melomaniac", image.copy(), "Melomaniac",
                                pystray.Menu(lambda: (item(*pair) for pair in self.actions())))
        self.stop = icon.stop
        self.refresh = icon.update_menu
        if sys.platform == "darwin":
            script = ('on run argv\ndisplay notification (item 1 of argv) '
                      'with title "Melomaniac"\nend run')
            self._send_notice = lambda message: subprocess.run(
                ["/usr/bin/osascript", "-e", script, message], timeout=4,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            self._send_notice = lambda message: icon.notify(message, "Melomaniac")

        def setup(icon):
            icon.visible = True
            self.ready()

        icon.run(setup)


def main(language, *, background=False):
    set_language(language)
    if background:
        from services.authentication import CONFIG_DIR as config_dir

        config_dir.mkdir(parents=True, exist_ok=True)
    else:
        config_dir = Path(os.environ["MELOMANIAC_CONFIG_DIR"])
    tray = Tray(config_dir, background=background)
    tray.run()
    if not tray.attached:
        tray.runtime.stop()
        tray.runtime.join()
    return 0
