"""services/desktop_window.py — Lo que la ventana de escritorio necesita saber del sistema."""

from __future__ import annotations

import os
import re
import subprocess
import sys

# Parte del mini que debe quedar dentro de un área de trabajo para recuperarlo.
MIN_VISIBLE_PX = 48


def is_wayland() -> bool:
    """En Wayland la app no puede fijar la posición ni el primer plano de su ventana."""
    if not sys.platform.startswith("linux"):
        return False
    if os.environ.get("GDK_BACKEND", "").split(",")[0] == "x11":
        return False
    return bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"


# Variables de entorno que delatan al compositor; manda sobre el escritorio.
_COMPOSITOR_ENV = (
    ("hyprland", "HYPRLAND_INSTANCE_SIGNATURE"),
    ("niri", "NIRI_SOCKET"),
    ("sway", "SWAYSOCK"),
    ("labwc", "LABWC_PID"),
    ("wayfire", "WAYFIRE_SOCKET"),
)

# Reglas para copiar. La app solo las muestra: nunca edita la configuración del usuario.
PIN_RULES = {
    "hyprland": """hl.window_rule({
    name  = "melomaniac-mini",
    match = { initial_title = "^Melomaniac Mini$" },
    float = true,
    pin   = true,
    move  = { "monitor_w - 384", "monitor_h - 160" },
})""",
    "niri": """window-rule {
    match title="^Melomaniac Mini$"
    open-floating true
    default-floating-position x=24 y=24 relative-to="bottom-right"
}""",
    "sway": """for_window [title="^Melomaniac Mini$"] floating enable, sticky enable""",
    "labwc": """<windowRule title="Melomaniac Mini">
  <action name="ToggleAlwaysOnTop"/>
  <action name="ToggleOmnipresent"/>
</windowRule>""",
    "wayfire": """[window-rules]
melomaniac_mini = on created if title is "Melomaniac Mini" then set always_on_top""",
}


def compositor() -> str:
    """Compositor o escritorio de Wayland; ``""`` fuera de Wayland, ``unknown`` si no se sabe."""
    if not is_wayland():
        return ""
    for name, variable in _COMPOSITOR_ENV:
        if os.environ.get(variable):
            return name
    desktop = os.environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
    return next((name for name in ("gnome", "kde", "xfce") if name in desktop), "unknown")


def _mac_areas() -> list[tuple[float, float, float, float]]:
    """Áreas de trabajo en coordenadas de Flet (origen arriba a la izquierda)."""
    try:
        from AppKit import NSScreen

        screens = list(NSScreen.screens())
        # Cocoa mide desde abajo de la pantalla principal, que es la primera.
        base = screens[0].frame().size.height
        areas = []
        for screen in screens:
            frame = screen.visibleFrame()
            x, y = frame.origin.x, frame.origin.y
            w, h = frame.size.width, frame.size.height
            areas.append((x, base - y - h, x + w, base - y))
        return areas
    except Exception:  # sin AppKit o sin sesión gráfica: la posición no se recupera
        return []


def _x11_areas() -> list[tuple[float, float, float, float]]:
    """Monitores según ``xrandr``, en px físicos; incluye el espacio de los paneles."""
    try:
        out = subprocess.run(
            ["xrandr", "--current"], capture_output=True, text=True, timeout=1, check=True
        ).stdout
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    found = re.findall(r"^\S+ connected(?: primary)? (\d+)x(\d+)\+(\d+)\+(\d+)", out, re.MULTILINE)
    return [(x, y, x + w, y + h) for w, h, x, y in (map(int, groups) for groups in found)]


def _touched(areas, left: float, top: float, width: float, height: float):
    """El área que más pisa el rectángulo; ``None`` si no pisa ninguna."""
    best, best_size = None, 0.0
    for area in areas:
        w = min(left + width, area[2]) - max(left, area[0])
        h = min(top + height, area[3]) - max(top, area[1])
        if w > 0 and h > 0 and w * h > best_size:
            best, best_size = area, w * h
    return best


def _work_area(left: float, top: float, width: float, height: float, scale: float):
    """Área de trabajo (x0, y0, x1, y1), en px lógicos, del monitor que toca el rectángulo.

    ``None`` si no toca ninguno o si el sistema no permite saberlo (Wayland, o X11 sin ``xrandr``).
    """
    if sys.platform == "darwin":
        return _touched(_mac_areas(), left, top, width, height)
    if sys.platform.startswith("linux") and not is_wayland():
        areas = [tuple(v / scale for v in area) for area in _x11_areas()]
        return _touched(areas, left, top, width, height)
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [
                ("cbSize", wintypes.DWORD),
                ("rcMonitor", wintypes.RECT),
                ("rcWork", wintypes.RECT),
                ("dwFlags", wintypes.DWORD),
            ]

        user32 = ctypes.WinDLL("user32")
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.MonitorFromRect.restype = ctypes.c_void_p
        user32.MonitorFromRect.argtypes = [ctypes.POINTER(wintypes.RECT), wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MonitorInfo)]
        # Flet da px lógicos; los monitores se consultan en px físicos sin virtualizar.
        previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        try:
            rect = wintypes.RECT(
                int(left * scale), int(top * scale),
                int((left + width) * scale), int((top + height) * scale),
            )
            monitor = user32.MonitorFromRect(ctypes.byref(rect), 0)  # MONITOR_DEFAULTTONULL
            info = MonitorInfo(cbSize=ctypes.sizeof(MonitorInfo))
            if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                return None
        finally:
            if previous:
                user32.SetThreadDpiAwarenessContext(previous)
        work = info.rcWork
        return (work.left / scale, work.top / scale, work.right / scale, work.bottom / scale)
    except (OSError, AttributeError, ValueError):
        return None


def normal_rect(pid: int) -> tuple[int, int, int, int] | None:
    """(x, y, ancho, alto) físicos que tendrá la ventana de ``pid`` al restaurarla; solo Windows."""
    if sys.platform != "win32":
        return None
    try:
        import ctypes
        from ctypes import wintypes

        class Placement(ctypes.Structure):
            _fields_ = [
                ("length", wintypes.UINT), ("flags", wintypes.UINT), ("showCmd", wintypes.UINT),
                ("ptMinPosition", wintypes.POINT), ("ptMaxPosition", wintypes.POINT),
                ("rcNormalPosition", wintypes.RECT),
            ]

        user32 = ctypes.WinDLL("user32")
        user32.SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowPlacement.argtypes = [wintypes.HWND, ctypes.POINTER(Placement)]
        found: list[tuple[int, int, int, int]] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value != pid or not user32.GetWindowTextLengthW(hwnd):
                return True
            placement = Placement(length=ctypes.sizeof(Placement))
            if not user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
                return True
            r = placement.rcNormalPosition
            found.append((r.left, r.top, r.right - r.left, r.bottom - r.top))
            return False

        previous = user32.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))
        try:
            user32.EnumWindows(each, 0)
        finally:
            user32.SetThreadDpiAwarenessContext(previous)
        return found[0] if found else None
    except (OSError, AttributeError):
        return None


def is_position_visible(left: float, top: float, width: float, height: float, scale: float = 1.0) -> bool:
    """``True`` si al menos ``MIN_VISIBLE_PX`` del rectángulo quedan en un área de trabajo."""
    area = _work_area(left, top, width, height, scale)
    if area is None:
        return False
    x0, y0, x1, y1 = area
    return (
        min(left + width, x1) - max(left, x0) >= min(MIN_VISIBLE_PX, width)
        and min(top + height, y1) - max(top, y0) >= min(MIN_VISIBLE_PX, height)
    )


def fit_below(left: float, top: float, width: float, height: float, scale: float = 1.0) -> float:
    """``top`` corregido para que al crecer la ventana no se salga por abajo."""
    area = _work_area(left, top, width, height, scale)
    if area is None:
        return top
    return max(area[1], min(top, area[3] - height))
