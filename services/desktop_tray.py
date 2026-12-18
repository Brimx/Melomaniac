"""Entrega de la ventana al residente de escritorio. Sin importaciones de Flet."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import threading

from core.i18n import get_language, set_language, t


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


async def wait_for_handoff(process, state):
    """Durante un lote en curso el dueño de la cola conserva los trabajos."""
    action = asyncio.create_task(process.stdout.readline())
    try:
        while True:
            jobs = [getattr(state, "_download_task", None),
                    *getattr(getattr(state, "playlist_sync", None), "active_runs", ())]
            active = [job for job in jobs if job is not None and not job.done()]
            if not active:
                break
            done, _ = await asyncio.wait([*active, action], return_when=asyncio.FIRST_COMPLETED)
            if action in done:
                break
        if action.done():
            choice = action.result().strip()
            return choice.decode("ascii") if choice in (b"open", b"downloads", b"quit") else "open"
        return "detach"
    finally:
        if not action.done():
            action.cancel()
            await asyncio.gather(action, return_exceptions=True)


class Tray:
    def __init__(self, config_dir):
        from services.tray_runtime import TrayRuntime

        self.runtime = TrayRuntime(config_dir, command(), on_exit=lambda: self.stop())
        self.attached = True
        self.stop = lambda: None
        self.refresh = lambda: None
        self.icon_path = Path(__file__).resolve().parents[1] / "resources" / "icon.png"
        self._lock = threading.Lock()
        self._closing = False

    def actions(self):
        items = [("open", t("config.tray.open")), ("downloads", t("nav.downloads"))]
        if not self.attached:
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
        print("ready", flush=True)

        def transfer():
            line = sys.stdin.readline().strip()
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
            return pystray.MenuItem(label, lambda: self.select(action), default=action == "open")

        with Image.open(self.icon_path) as image:
            image.thumbnail((64, 64))
            icon = pystray.Icon("Melomaniac", image.copy(), "Melomaniac",
                                pystray.Menu(lambda: (item(*pair) for pair in self.actions())))
        self.stop = icon.stop
        self.refresh = icon.update_menu

        def setup(icon):
            icon.visible = True
            self.ready()

        icon.run(setup)


def main(language):
    set_language(language)
    config_dir = Path(os.environ["MELOMANIAC_CONFIG_DIR"])
    tray = Tray(config_dir)
    tray.run()
    if not tray.attached:
        tray.runtime.stop()
        tray.runtime.join()
    return 0
