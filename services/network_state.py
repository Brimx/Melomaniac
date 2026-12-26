"""
services/network_state.py — Monitor reactivo de red (medida vs no medida)
═════════════════════════════════════════════════════════════════════════
Centraliza el estado de conectividad actual para adaptar calidad de streaming
y pausar/reanudar descargas cuando cambia entre Wi-Fi (no medida) y datos
móviles / hotspot (red medida).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable

from core.audio_quality import NetworkState
from core.platform import is_android

_DESKTOP_REFRESH_TTL_S = 30.0


def supports_metered_network_detection(page: Any = None) -> bool:
    """Indica si la plataforma actual detecta redes medidas (Android y Linux)."""
    if is_android(page):
        return True
    return sys.platform.startswith("linux")


class NetworkMonitor:
    """Mantiene el estado de red actual y notifica cambios a suscriptores."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._state = NetworkState()
        self._listeners: list[Callable[[NetworkState], None]] = []
        self._last_desktop_refresh: float = 0.0

    @property
    def state(self) -> NetworkState:
        with self._lock:
            return self._state

    def subscribe(self, cb: Callable[[NetworkState], None]) -> None:
        should_probe = False
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)
            if (
                self._last_desktop_refresh <= 0.0
                and sys.platform.startswith("linux")
                and not is_android()
                and shutil.which("nmcli")
            ):
                should_probe = True
        if should_probe:
            threading.Thread(
                target=self.ensure_fresh_desktop,
                name="network-state-linux",
                daemon=True,
            ).start()

    def unsubscribe(self, cb: Callable[[NetworkState], None]) -> None:
        with self._lock:
            try:
                self._listeners.remove(cb)
            except ValueError:
                pass

    def update(self, new_state: NetworkState) -> bool:
        with self._lock:
            if new_state == self._state:
                return False
            self._state = new_state
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(new_state)
            except Exception:
                pass
        return True

    def update_from_android(self, payload: dict[str, Any] | None) -> bool:
        if not isinstance(payload, dict):
            return False
        transport = str(payload.get("transport") or "unknown").strip().lower()
        if transport not in ("wifi", "cellular", "ethernet", "none", "unknown"):
            transport = "unknown"
        connected = bool(payload.get("connected", transport != "none"))
        metered = bool(payload.get("metered", transport == "cellular"))
        return self.update(NetworkState(transport=transport, metered=metered, connected=connected))

    def ensure_fresh_desktop(self, *, force: bool = False) -> NetworkState:
        """Refresca el estado en Linux/NetworkManager si caducó el TTL."""
        if not (sys.platform.startswith("linux") and not is_android() and shutil.which("nmcli")):
            return self.state
        now = time.monotonic()
        with self._lock:
            if not force and self._last_desktop_refresh > 0.0 and (now - self._last_desktop_refresh) < _DESKTOP_REFRESH_TTL_S:
                return self._state
            self._last_desktop_refresh = now
        return self.refresh_desktop()

    def refresh_desktop(self) -> NetworkState:
        """Consulta ligera en escritorio (NetworkManager en Linux; fallback no medida)."""
        if sys.platform.startswith("linux") and shutil.which("nmcli"):
            try:
                out = subprocess.check_output(
                    ["nmcli", "-t", "-f", "GENERAL.TYPE,GENERAL.METERED", "device", "show"],
                    text=True,
                    timeout=1.5,
                    stderr=subprocess.DEVNULL,
                )
                metered = False
                transport = "unknown"
                for line in out.splitlines():
                    low = line.strip().lower()
                    if low.startswith("general.type:"):
                        val = low.split(":", 1)[1].strip()
                        if val == "wifi" and transport == "unknown":
                            transport = "wifi"
                        elif val == "ethernet":
                            transport = "ethernet"
                        elif val in ("gsm", "cdma", "modem") and transport == "unknown":
                            transport = "cellular"
                    elif low.startswith("general.metered:"):
                        val = low.split(":", 1)[1].strip()
                        if "yes" in val:
                            metered = True
                with self._lock:
                    self._last_desktop_refresh = time.monotonic()
                self.update(NetworkState(transport=transport, metered=metered, connected=True))
                return self.state
            except Exception:
                pass
        return self.state


_MONITOR = NetworkMonitor()


def get_network_monitor() -> NetworkMonitor:
    return _MONITOR


def current_network_state() -> NetworkState:
    return _MONITOR.ensure_fresh_desktop()


__all__ = [
    "NetworkMonitor",
    "NetworkState",
    "current_network_state",
    "get_network_monitor",
    "supports_metered_network_detection",
]
