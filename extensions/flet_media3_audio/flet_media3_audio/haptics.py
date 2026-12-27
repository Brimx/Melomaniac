"""Servicio Flet NativeHaptics: vibración directa por ``Vibrator`` en Android."""

import flet as ft


@ft.control("NativeHaptics")
class NativeHaptics(ft.Service):
    """Háptica por el vibrador, con el ajuste táctil del sistema aún aplicable."""

    async def vibrate(self, kind: str = "light") -> bool:
        """``selection`` | ``light`` | ``medium`` | ``heavy``. ``False`` si no vibró."""
        return bool(await self._invoke_method("vibrate", {"kind": str(kind)}, timeout=2.0))
