"""Hibernación en la bandeja, con el servidor y la sesión reales de Flet y un cliente simulado."""

import asyncio
import contextlib
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import flet as ft
import flet_desktop
import msgpack
from flet.messaging.flet_socket_server import FletSocketServer
from flet.messaging.protocol import MessageAction
from flet.messaging.session import Session

from services import desktop_tray, ui_hibernation
from ui.player.bar_layout import BarCavaVisualizer


class FakeClient:
    """El proceso gráfico: se conecta por el mismo transporte que ``flet.exe``."""

    pid = 0

    def __init__(self, url: str, *, connects: bool = True) -> None:
        self.received: list[tuple[MessageAction, dict]] = []
        self.registered = asyncio.Event()
        self.exited = asyncio.Event()
        self.returncode = None
        self.pixels: dict[int, float] = {}
        self.scroll_calls: list[tuple[int, dict]] = []
        self.writer = None
        self.task = asyncio.create_task(self.run(url)) if connects else None

    async def run(self, url: str) -> None:
        if url.startswith("tcp://"):
            host, port = url[6:].split(":")
            reader, self.writer = await asyncio.open_connection(host, int(port))
        else:
            reader, self.writer = await asyncio.open_unix_connection(url)
        self.send(MessageAction.REGISTER_CLIENT, {
            "session_id": "", "page_name": "",
            "page": {"platform": "windows", "window": {"width": 800.0, "height": 600.0, "left": 10.0, "top": 10.0}},
        })
        with contextlib.suppress(asyncio.IncompleteReadError, ConnectionError):
            while True:
                size = int.from_bytes(await reader.readexactly(4), "little")
                packet = await reader.readexactly(size)
                action, body = msgpack.unpackb(packet[1:], strict_map_key=False)
                self.handle(MessageAction(action), body)

    def handle(self, action: MessageAction, body: dict) -> None:
        self.received.append((action, body))
        if action == MessageAction.REGISTER_CLIENT:
            self.registered.set()
        elif action == MessageAction.INVOKE_METHOD:
            if body["name"] == "scroll_to":
                self.scroll(body["control_id"], body["args"])
            self.send(MessageAction.INVOKE_METHOD, {
                "control_id": body["control_id"], "call_id": body["call_id"], "result": None, "error": None,
            })

    def scroll(self, control_id: int, args: dict) -> None:
        self.scroll_calls.append((control_id, args))
        before = self.pixels.get(control_id, 0.0)
        target = args.get("offset")
        after = max(0.0, before + args["delta"]) if target is None else target
        self.pixels[control_id] = after
        if after != before:
            self.send(MessageAction.CONTROL_EVENT, {"target": control_id, "name": "scroll", "data": {
                "event_type": "update", "pixels": after, "min_scroll_extent": 0.0,
                "max_scroll_extent": 5000.0, "viewport_dimension": 500.0,
            }})

    def send(self, action: MessageAction, body: dict) -> None:
        packet = b"\x00" + msgpack.packb([action.value, body])
        self.writer.write(len(packet).to_bytes(4, "little") + packet)

    async def wait(self) -> int:
        await self.exited.wait()
        return self.returncode

    def kill(self) -> None:
        if self.returncode is None:
            self.returncode = 1
            if self.writer is not None:
                self.writer.close()
            if self.task is not None:
                self.task.cancel()
            self.exited.set()


async def until(condition, timeout: float = 3.0) -> None:
    async def poll() -> None:
        while not condition():
            await asyncio.sleep(0.01)

    await asyncio.wait_for(poll(), timeout)


class HibernationCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.clients: list[FakeClient] = []
        self.client_connects = True

        async def open_view(page_url, assets_dir, hidden, **_kwargs):
            self.clients.append(FakeClient(page_url, connects=self.client_connects))
            return self.clients[-1], None

        patcher = patch.object(flet_desktop, "open_flet_view_async", open_view)
        patcher.start()
        self.addCleanup(patcher.stop)
        for name, value in (("CONNECT_TIMEOUT_S", 0.5), ("_WINDOW_STEP_S", 0.01), ("_PROBE_STEP_S", 0.01)):
            quick = patch.object(ui_hibernation, name, value)
            quick.start()
            self.addCleanup(quick.stop)
        self.hib = ui_hibernation.Hibernator()
        self.hib.install()
        self.addCleanup(self.hib.uninstall)
        current = patch.object(ui_hibernation, "_current", self.hib)
        current.start()
        self.addCleanup(current.stop)

        self.ready = asyncio.Event()
        self.closed: list[str] = []
        self.main_task = None

        async def main(session):
            self.main_task = asyncio.current_task()
            self.page = page = session.page
            page.title = "Melomaniac"
            page.window.width, page.window.height = 1200.0, 700.0
            page.window.left, page.window.top = 120.0, 80.0
            page.window.prevent_close = True
            page.on_close = lambda _e: self.closed.append("close")
            self.text = ft.Text("antes")
            self.list = ft.ListView([ft.Text(str(i)) for i in range(5)])
            ui_hibernation.remember_scroll(self.list)
            self.column = ft.Column([self.text])
            self.viz = BarCavaVisualizer(mirror=False)
            self.viz.set_width(120)
            page.add(self.column, self.list, self.viz)
            self.ready.set()
            await asyncio.Event().wait()  # como app.main esperando el cierre

        self.server = FletSocketServer(
            asyncio.get_running_loop(), on_session_created=main, executor=ThreadPoolExecutor(1))
        await self.server.start()
        self.addAsyncCleanup(self.server.close)
        self.view, _pid_file = await flet_desktop.open_flet_view_async(self.server.page_url, None, False)
        await asyncio.wait_for(self.ready.wait(), 3)
        self.session = self.server.session

    async def asyncTearDown(self) -> None:
        for client in self.clients:
            client.kill()

    async def test_keeps_session_and_main_task(self):
        self.assertTrue(await self.hib.sleep())
        await asyncio.sleep(0.05)
        self.assertIsNone(self.server.session)
        self.assertFalse(self.main_task.done())
        self.assertEqual(self.closed, [])
        self.assertTrue(await self.hib.wake())
        self.assertIs(self.server.session, self.session)
        self.assertIs(self.session.page, self.page)
        self.assertFalse(self.main_task.done())
        self.assertTrue(self.page.window.visible)
        self.assertTrue(self.page.window.prevent_close)
        self.assertAlmostEqual(self.page.window.width, 1200.0, delta=0.2)
        self.assertAlmostEqual(self.page.window.left, 120.0, delta=0.2)
        # El cliente nuevo puede volver a irse como el primero.
        self.assertTrue(await self.hib.sleep())
        self.assertTrue(await self.hib.wake())

    async def test_messages_are_dropped_and_tree_is_resent(self):
        await self.hib.sleep()
        unmounted, mounted = [], []

        class Probe(ft.Text):
            def did_mount(self):
                mounted.append(self.value)

            def will_unmount(self):
                unmounted.append(self.value)

        for i in range(50):
            self.text.value = f"oculto {i}"
            self.text.update()
        added = Probe("nueva fila")
        self.column.controls.append(added)
        self.column.update()
        gone = Probe("temporal")
        self.column.controls.append(gone)
        self.column.update()
        self.column.controls.remove(gone)
        self.column.update()
        late = Probe("sin update")
        self.column.controls.append(late)
        self.assertEqual(self.session._Session__send_buffer, [])
        self.assertEqual(mounted, ["nueva fila", "temporal"])
        self.assertEqual(unmounted, ["temporal"])

        await self.hib.wake()
        client = self.clients[-1]
        await until(lambda: client.received)
        action, body = client.received[0]
        self.assertEqual(action, MessageAction.REGISTER_CLIENT)
        sent = str(body["page_patch"])
        self.assertIn("oculto 49", sent)
        self.assertNotIn("oculto 48", sent)
        self.assertNotIn("temporal", sent)
        self.assertIn("sin update", sent)
        self.assertEqual(mounted, ["nueva fila", "temporal", "sin update"])
        self.assertIs(self.session.index.get(added._i), added)
        self.assertIsNone(self.session.index.get(gone._i))
        # Desde aquí vuelven a viajar parches incrementales.
        before = len(client.received)
        self.text.value = "despues"
        self.text.update()
        await until(lambda: len(client.received) > before)
        self.assertIn("despues", str(client.received[-1]))

    async def test_cava_updates_before_during_and_after(self):
        client = self.clients[-1]
        phase = 0.0

        def beat() -> None:
            nonlocal phase
            phase += 1.3
            self.viz.step(phase, playing=True, targets=None)
            getattr(self.viz, "update_canvas", self.viz.update)()

        async def beat_reaches(client) -> None:
            before = len(client.received)
            beat()
            await until(lambda: len(client.received) > before)

        await asyncio.sleep(0.05)
        await beat_reaches(client)
        await self.hib.sleep()
        for _ in range(20):
            beat()
        await self.hib.wake()
        client = self.clients[-1]
        await until(lambda: client.received)
        await beat_reaches(client)
        await beat_reaches(client)
        self.assertNotIn(MessageAction.SESSION_CRASHED, [action for action, _ in client.received])

    async def test_client_calls_fail_fast_without_client(self):
        pending = asyncio.create_task(self.session.invoke_method(self.page._i, "nunca", None))
        with patch.object(FakeClient, "handle", lambda *_: None):
            await asyncio.sleep(0.05)
            await self.hib.sleep()
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(pending, 1)
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(self.list.scroll_to(offset=10), 1)

    async def test_scroll_is_read_before_sleeping_and_restored(self):
        client = self.clients[-1]
        client.pixels[self.list._i] = 640.0
        await self.hib.sleep()
        await self.hib.wake()
        restored = [args for control, args in self.clients[-1].scroll_calls if control == self.list._i]
        self.assertEqual([args.get("offset") for args in restored], [640.0])

    async def test_hidden_list_is_not_scrolled(self):
        self.clients[-1].pixels[self.list._i] = 640.0
        self.list.visible = False
        self.list.update()
        await self.hib.sleep()
        await self.hib.wake()
        self.assertEqual(self.clients[-1].scroll_calls, [])

    async def test_view_wait_survives_hibernation(self):
        waiting = asyncio.create_task(self.view.wait())
        await self.hib.sleep()
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done())
        await self.hib.wake()
        await asyncio.sleep(0.05)
        self.assertFalse(waiting.done())
        self.clients[-1].kill()  # cierre o caída normal: como siempre
        self.assertEqual(await asyncio.wait_for(waiting, 1), 1)

    async def test_simultaneous_wakes_open_one_client(self):
        await self.hib.sleep()
        future = self.hib.requested
        for action in ("open", "downloads", "open"):
            self.assertTrue(self.hib.request(action))
        self.assertEqual(await asyncio.wait_for(future, 1), "open")
        self.assertTrue(all(await asyncio.gather(self.hib.wake(), self.hib.wake(), self.hib.wake())))
        self.assertEqual(len(self.clients), 2)
        self.assertFalse(self.hib.request("open"))

    async def test_recovery_gives_up_after_one_retry(self):
        await self.hib.sleep()
        self.client_connects = False
        self.assertFalse(await self.hib.wake())
        self.assertEqual(len(self.clients), 3)
        self.assertTrue(all(c.returncode is not None for c in self.clients))
        self.assertTrue(self.hib.asleep)
        self.assertEqual(self.closed, [])

    async def test_retry_succeeds(self):
        await self.hib.sleep()
        self.client_connects = False

        async def second_try():
            await until(lambda: len(self.clients) == 2)
            self.client_connects = True

        helper = asyncio.create_task(second_try())
        self.assertTrue(await self.hib.wake())
        await helper
        self.assertEqual(len(self.clients), 3)

    async def test_quit_while_asleep_leaves_no_client(self):
        await self.hib.sleep()
        self.assertTrue(self.hib.request("quit"))
        self.assertEqual(await asyncio.wait_for(self.hib.requested, 1), "quit")
        with self.assertRaises(RuntimeError):
            await asyncio.wait_for(self.page.window.destroy(), 1)
        self.assertTrue(all(c.returncode is not None for c in self.clients))

    async def test_can_sleep(self):
        from types import SimpleNamespace

        import flet_audio as fta

        from services.mpv_audio_backend import MpvAudioBackend

        bar = SimpleNamespace(
            audio=MpvAudioBackend.__new__(MpvAudioBackend), queue=SimpleNamespace(current=object()),
            wants_playback=True, _audio_state=fta.AudioState.PLAYING,
        )
        self.assertTrue(ui_hibernation.can_sleep(bar))
        bar.wants_playback, bar._audio_state = False, fta.AudioState.PAUSED
        self.assertTrue(ui_hibernation.can_sleep(bar))
        bar._audio_state = fta.AudioState.COMPLETED
        self.assertFalse(ui_hibernation.can_sleep(bar))
        bar._audio_state, bar.queue.current = fta.AudioState.PAUSED, None
        self.assertFalse(ui_hibernation.can_sleep(bar))
        bar.queue.current, bar.audio = object(), object()  # flet-audio vive en el cliente
        self.assertFalse(ui_hibernation.can_sleep(bar))


class SupportTests(unittest.TestCase):
    def test_unknown_flet_changes_nothing(self):
        original = FletSocketServer.send_message, Session.invoke_method
        for target, value in (("flet_version", "2.0.0"), ("TESTED_FLET", "9.")):
            with patch.object(ui_hibernation, target, value), patch.object(ui_hibernation, "_current", None):
                self.assertFalse(ui_hibernation.supported())
                ui_hibernation.install()
                self.assertIsNone(ui_hibernation._current)
                self.assertFalse(ui_hibernation.request("open"))
        self.assertEqual((FletSocketServer.send_message, Session.invoke_method), original)
        self.assertTrue(ui_hibernation.supported())


class AndroidImportTests(unittest.TestCase):
    def test_app_imports_without_the_desktop_client(self):
        """Android no incluye ``flet_desktop``: la app debe abrir igual y sin hibernación."""
        code = (
            "import sys\n"
            "sys.modules['flet_desktop'] = None\n"
            "import app\n"
            "from services import ui_hibernation\n"
            "ui_hibernation.install()\n"
            "assert not ui_hibernation.supported() and ui_hibernation._current is None\n"
        )
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as config:
            done = subprocess.run(
                [sys.executable, "-c", code], cwd=root, capture_output=True, text=True, timeout=60,
                env={**os.environ, "MELOMANIAC_CONFIG_DIR": config, "PYTHONIOENCODING": "utf-8"},
            )
        self.assertEqual(done.returncode, 0, done.stderr[-800:])


class FakeTray:
    def __init__(self) -> None:
        self.lines: asyncio.Queue = asyncio.Queue()
        self.written: list[bytes] = []
        self.stdout = self
        self.stdin = self

    async def readline(self):
        return await self.lines.get()

    def write(self, data: bytes) -> None:
        self.written.append(data)


class HandoffTests(unittest.IsolatedAsyncioTestCase):
    async def test_asleep_waits_for_the_user_without_detaching(self):
        from types import SimpleNamespace

        tray, wake = FakeTray(), asyncio.get_running_loop().create_future()
        state = SimpleNamespace(download_done=[], _download_task=asyncio.create_task(asyncio.sleep(0.02)))
        state._download_task.add_done_callback(lambda _t: state.download_done.append(1))
        waiting = asyncio.create_task(desktop_tray.wait_for_handoff(tray, state, wake))
        await asyncio.sleep(0.08)
        self.assertFalse(waiting.done())
        self.assertEqual(tray.written, [b"completed 1\n"])
        tray.lines.put_nowait(b"quit\n")
        self.assertEqual(await asyncio.wait_for(waiting, 1), "quit")

    async def test_asleep_wakes_on_request(self):
        from types import SimpleNamespace

        wake = asyncio.get_running_loop().create_future()
        waiting = asyncio.create_task(desktop_tray.wait_for_handoff(FakeTray(), SimpleNamespace(), wake))
        await asyncio.sleep(0.02)
        wake.set_result("downloads")
        self.assertEqual(await asyncio.wait_for(waiting, 1), "downloads")

    async def test_awake_detaches_as_before(self):
        from types import SimpleNamespace

        self.assertEqual(await desktop_tray.wait_for_handoff(FakeTray(), SimpleNamespace()), "detach")

    async def test_tray_playback_commands_and_state(self):
        from types import SimpleNamespace

        class FakePlayer:
            def __init__(self):
                self.wants_playback = True
                self.clicks = []
                self.queue = SimpleNamespace(current=SimpleNamespace(
                    track=SimpleNamespace(name="Bags", artist="Clairo")))

            def _on_play_pause_click(self):
                self.clicks.append("playpause")
                self.wants_playback = not self.wants_playback

            def _on_next_click(self):
                self.clicks.append("next")
                self.queue.current = SimpleNamespace(track=SimpleNamespace(name="Sofia", artist="Clairo"))

            def _on_prev_click(self):
                self.clicks.append("prev")

        tray, wake = FakeTray(), asyncio.get_running_loop().create_future()
        player = FakePlayer()
        waiting = asyncio.create_task(desktop_tray.wait_for_handoff(
            tray, SimpleNamespace(), wake, player, poll_s=0.02))
        await asyncio.sleep(0.02)
        self.assertIn(b'state {"playing": true, "label": "Bags \xe2\x80\x94 Clairo"}\n', tray.written)
        tray.lines.put_nowait(b"playpause\n")
        await asyncio.sleep(0.02)
        self.assertEqual(player.clicks, ["playpause"])
        self.assertIn(b'state {"playing": false, "label": "Bags \xe2\x80\x94 Clairo"}\n', tray.written)
        tray.lines.put_nowait(b"next\n")
        await asyncio.sleep(0.02)
        self.assertEqual(player.clicks, ["playpause", "next"])
        self.assertIn(b'state {"playing": false, "label": "Sofia \xe2\x80\x94 Clairo"}\n', tray.written)
        tray.lines.put_nowait(b"open\n")
        self.assertEqual(await asyncio.wait_for(waiting, 1), "open")

    def test_tray_menu_offers_playback_controls_when_attached(self):
        from types import SimpleNamespace

        from core.i18n import t

        tray = desktop_tray.Tray(Path(tempfile.gettempdir()))
        tray.attached = True
        tray.playing = True
        tray.track_label = "Bags — Clairo"
        actions = dict(tray.actions())
        self.assertEqual(actions["track"], "Bags — Clairo")
        self.assertEqual(actions["playpause"], t("player.mini.pause"))
        self.assertEqual(actions["prev"], t("config.tray.previous"))
        self.assertEqual(actions["next"], t("config.tray.next"))
        self.assertNotIn("sync", actions)
        tray.playing = False
        self.assertEqual(dict(tray.actions())["playpause"], t("player.mini.play"))
        tray.attached = False
        tray.runtime = SimpleNamespace(paused=False)
        background = dict(tray.actions())
        self.assertIn("sync", background)
        self.assertNotIn("playpause", background)
        self.assertNotIn("track", background)

    def test_tray_select_playback_keeps_attached(self):
        import io

        tray = desktop_tray.Tray(Path(tempfile.gettempdir()))
        tray.attached = True
        stopped = []
        tray.stop = lambda: stopped.append(True)
        buffer = io.StringIO()
        with patch("sys.stdout", buffer):
            tray.select("next")
        self.assertEqual(buffer.getvalue().strip(), "next")
        self.assertEqual(stopped, [])
        buffer = io.StringIO()
        with patch("sys.stdout", buffer):
            tray.select("quit")
        self.assertEqual(buffer.getvalue().strip(), "quit")
        self.assertEqual(stopped, [True])

    def test_tray_update_state_refreshes_menu(self):
        tray = desktop_tray.Tray(Path(tempfile.gettempdir()))
        tray.attached = True
        refreshed = []
        tray.refresh = lambda: refreshed.append(True)
        tray._update_state('{"playing": true, "label": "Bags — Clairo"}')
        self.assertTrue(tray.playing)
        self.assertEqual(tray.track_label, "Bags — Clairo")
        self.assertEqual(refreshed, [True])
        tray._update_state("no-json")
        self.assertEqual(tray.track_label, "Bags — Clairo")


if __name__ == "__main__":
    unittest.main()
