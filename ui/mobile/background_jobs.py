"""Enlace entre la cola durable y el servicio Android dataSync."""
import asyncio

from core.models import TransferState


class BackgroundJobs:
    def __init__(self, state, page, send):
        self.state = state
        self.page = page
        self.send = send
        self.loop = asyncio.get_running_loop()
        self.wake = asyncio.Event()
        self.closed = False
        self.last = None
        self.active = False
        state.subscribe(self.changed)
        self.task = self.loop.create_task(self.run())

    def changed(self):
        if not self.closed:
            self.loop.call_soon_threadsafe(self._refresh)

    def _refresh(self):
        running = (self.state.download_state == TransferState.RUNNING
                   or self.state.transfer_state == TransferState.RUNNING)
        value = (running, self.page.app_visible)
        if value != self.last:
            self.last = value
            self.wake.set()

    async def _send(self, command):
        try:
            return await self.send(command)
        except Exception:
            return False

    async def run(self):
        self._refresh()
        try:
            while not self.closed:
                self.wake.clear()
                running, visible = self.last
                if self.active and not running:
                    await self._send("stop")
                    self.active = False
                elif running and visible and not self.active:
                    self.active = await self._send("start")
                    if not self.active:
                        self.state.log("[WARN] Android no activó el servicio de transferencias.")
                if self.active:
                    try:
                        await asyncio.wait_for(self.wake.wait(), timeout=30)
                    except asyncio.TimeoutError:
                        if not await self._send("pulse"):
                            await self._send("stop")
                            self.active = False
                            if not self.page.app_visible and self.state.download_state == TransferState.RUNNING:
                                self.state.pause_downloads()
                            self.state.log("[WARN] Android interrumpió el servicio de transferencias.")
                else:
                    await self.wake.wait()
        finally:
            if self.active:
                await self._send("stop")

    async def close(self):
        self.closed = True
        self.state.unsubscribe(self.changed)
        self.wake.set()
        await self.task
