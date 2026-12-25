"""
services/desktop_integration.py — Integración con el sistema y accesos directos
═════════════════════════════════════════════════════════════════════════════════
Gestiona la creación, verificación, sincronización y eliminación de lanzadores
y accesos directos en Linux y Windows, adaptándose a cómo se ejecuta la aplicación:

- Linux AppImage: detecta $APPIMAGE y crea el archivo .desktop en
  $XDG_DATA_HOME/applications (o ~/.local/share/applications). Advierte que
  el archivo AppImage debe permanecer en una ruta estable y auto-sincroniza
  el acceso si la ruta cambia tras una actualización.
- Linux Portable (tar.gz o standalone): crea el archivo .desktop apuntando al
  ejecutable extraído.
- Windows Instalado (Inno Setup): detecta si unins000.exe está presente.
  Inno Setup ya administra los accesos en el Menú Inicio y Escritorio.
- Windows Portable (ZIP): ofrece crear el acceso directo (.lnk) en el Escritorio
  mediante PowerShell WScript.Shell, advirtiendo sobre la carpeta de origen.
"""

from __future__ import annotations

import logging
import os
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Tuple

from core.i18n import t
from core.platform import is_android
from services.updater import Channel, detect_channel, resolve_install_root

logger = logging.getLogger(__name__)

PROJECT_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class RuntimeEnvironment:
    """Información sobre la plataforma y el tipo de distribución en ejecución."""
    os_name: str                  # "linux", "windows", "darwin"
    is_frozen: bool               # Compilado standalone (PyInstaller / Flet pack)
    is_appimage: bool             # Corriendo desde paquete AppImage en Linux
    appimage_path: Path | None    # Ruta al archivo .AppImage anfitrión
    is_windows_installer: bool    # Instalado mediante Setup.exe de Inno Setup
    is_windows_portable: bool     # ZIP portable en Windows
    executable_path: Path         # Lanzador estable si existe; si no, ejecutable o script
    label: str                    # Etiqueta humana para mostrar en la interfaz


@dataclass(frozen=True)
class ShortcutStatus:
    """Estado actual de la integración de accesos directos en el sistema."""
    supported: bool               # ¿La plataforma admite integración automática?
    installed: bool               # ¿Existe el archivo de acceso directo / lanzador?
    target_path: str | None       # Ruta del ejecutable hacia donde apunta el acceso
    is_current: bool              # ¿Apunta exactamente al ejecutable actual?
    is_broken: bool               # ¿El acceso apunta a un archivo que ya no existe?
    location_path: str | None     # Ruta física del archivo lanzador (.desktop o .lnk)
    summary: str                  # Mensaje resumido para la interfaz
    warning: str | None           # Advertencia sobre estabilidad de ruta si aplica


def get_runtime_environment() -> RuntimeEnvironment:
    """Inspecciona el entorno de ejecución actual."""
    is_frozen = getattr(sys, "frozen", False)
    if is_android():
        exe_path = Path(sys.executable).resolve() if is_frozen else PROJECT_DIR / "app.py"
        return RuntimeEnvironment(
            os_name="android",
            is_frozen=is_frozen,
            is_appimage=False,
            appimage_path=None,
            is_windows_installer=False,
            is_windows_portable=False,
            executable_path=exe_path,
            label="Android",
        )
    appimage_raw = os.environ.get("APPIMAGE")
    appimage_candidate = (
        Path(appimage_raw).expanduser().resolve()
        if is_frozen and appimage_raw and sys.platform.startswith("linux")
        else None
    )
    is_appimage = bool(appimage_candidate and appimage_candidate.is_file())
    appimage_path = appimage_candidate if is_appimage else None

    exe_path = PROJECT_DIR / "app.py"
    if is_frozen:
        exe_path = Path(sys.executable).resolve()
        install_root = resolve_install_root(exe_path)
        launcher = install_root / exe_path.name
        if launcher.is_file():
            exe_path = launcher  # El acceso directo debe sobrevivir a la poda de versiones.

    if sys.platform.startswith("linux"):
        os_name = "linux"
        if is_appimage and appimage_path:
            label = "Linux (AppImage)"
            exe_path = appimage_path
        elif is_frozen:
            label = t("services.desktop.linux_binary")
        else:
            label = t("services.desktop.linux_source")
        is_win_installer = False
        is_win_portable = False

    elif sys.platform == "win32":
        os_name = "windows"
        if is_frozen:
            is_win_installer = detect_channel(root=install_root) is Channel.INNO
            is_win_portable = not is_win_installer
            label = t("services.desktop.windows_installer") if is_win_installer else t("services.desktop.windows_portable")
        else:
            is_win_installer = False
            is_win_portable = False
            label = t("services.desktop.windows_source")

    else:
        os_name = sys.platform
        is_win_installer = False
        is_win_portable = False
        label = t("services.desktop.unpackaged", platform=sys.platform.capitalize())

    return RuntimeEnvironment(
        os_name=os_name,
        is_frozen=is_frozen,
        is_appimage=is_appimage,
        appimage_path=appimage_path,
        is_windows_installer=is_win_installer,
        is_windows_portable=is_win_portable,
        executable_path=exe_path,
        label=label,
    )


# ── Rutas estándar ─────────────────────────────────────────────────────────

def get_linux_desktop_path() -> Path:
    """Ruta al archivo .desktop del usuario en Linux ($XDG_DATA_HOME/applications)."""
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "applications" / "melomaniac.desktop"


def get_linux_icon_path() -> Path:
    """Ruta al icono del usuario en Linux ($XDG_DATA_HOME/icons/hicolor/256x256/apps)."""
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "icons" / "hicolor" / "256x256" / "apps" / "melomaniac.png"


def _get_windows_desktop_dir() -> Path:
    """Resuelve la carpeta Escritorio real en Windows (incluyendo redirección OneDrive)."""
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            ) as key:
                raw_val, _ = winreg.QueryValueEx(key, "Desktop")
                if raw_val:
                    expanded = Path(os.path.expandvars(str(raw_val))).expanduser()
                    if expanded.is_dir():
                        return expanded
        except OSError:
            pass
    return Path.home() / "Desktop"


def get_windows_shortcut_path() -> Path:
    """Ruta al acceso directo en el Escritorio del usuario en Windows."""
    return _get_windows_desktop_dir() / "Melomaniac.lnk"


def _ps_quote(value: str | Path) -> str:
    """Escapa comillas simples para interpolar rutas dentro de PowerShell."""
    return str(value).replace("'", "''")


def _read_windows_shortcut_target(shortcut_file: Path) -> str | None:
    """Lee TargetPath de un acceso directo .lnk mediante WScript.Shell."""
    ps_script = (
        f"$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{_ps_quote(shortcut_file)}'); "
        f"Write-Output $s.TargetPath"
    )
    try:
        res = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode == 0:
            target = res.stdout.strip()
            return target or None
    except Exception as exc:
        logger.warning("No se pudo leer el acceso directo %s: %s", shortcut_file, exc)
    return None


# ── Generación de Icono ───────────────────────────────────────────────────

def _resolve_source_icon(filename: str = "icon.png") -> Path | None:
    """Resuelve la ruta de resources/<filename> en desarrollo o en bundle PyInstaller."""
    cand = PROJECT_DIR / "resources" / filename
    if cand.is_file():
        return cand
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / "resources" / filename
        if bundled.is_file():
            return bundled
    return None


def _refresh_linux_icon_cache(hicolor_icon_path: Path) -> None:
    """Invalida la caché de iconos hicolor en Linux si gtk-update-icon-cache existe."""
    tool = shutil.which("gtk-update-icon-cache")
    if not tool:
        return
    hicolor_dir = hicolor_icon_path.parents[2]
    try:
        subprocess.run(
            [tool, "-f", "-t", str(hicolor_dir)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
    except Exception:
        pass


def _linux_icon_needs_refresh() -> bool:
    """True si el icono instalado en Linux falta o difiere del resources/icon.png actual."""
    if not sys.platform.startswith("linux"):
        return False
    source_icon = _resolve_source_icon("icon.png")
    if source_icon is None:
        return False
    dest_hicolor = get_linux_icon_path()
    dest_simple = dest_hicolor.parents[3] / "melomaniac.png"
    try:
        src_bytes = source_icon.read_bytes()
        for dest in (dest_hicolor, dest_simple):
            if not dest.is_file() or dest.read_bytes() != src_bytes:
                return True
    except OSError:
        return True
    return False


def _windows_shortcut_icon_needs_refresh(shortcut_file: Path, env: RuntimeEnvironment) -> bool:
    """True si el ejecutable o resources/icon.ico son más recientes que el .lnk existente."""
    if not shortcut_file.is_file():
        return False
    try:
        lnk_mtime = shortcut_file.stat().st_mtime
        if env.executable_path.is_file() and env.executable_path.stat().st_mtime > lnk_mtime:
            return True
        ico = _resolve_source_icon("icon.ico")
        if ico is not None and ico.stat().st_mtime > lnk_mtime:
            return True
    except OSError:
        return False
    return False


def _notify_windows_shell_icon_change() -> None:
    """Notifica a Windows Explorer (SHCNE_ASSOCCHANGED) para refrescar la caché de iconos."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)
    except Exception:
        pass


def ensure_icon_installed() -> Path | None:
    """Garantiza que el icono esté disponible y actualizado en el sistema.

    Copia resources/icon.png a ~/.local/share/icons/hicolor/256x256/apps y
    a ~/.local/share/icons/melomaniac.png, y refresca la caché de iconos hicolor.
    Si no existe, genera uno con Pillow.
    """
    if is_android() or not sys.platform.startswith("linux"):
        return None

    dest_hicolor = get_linux_icon_path()
    dest_simple = dest_hicolor.parents[3] / "melomaniac.png"

    source_icon = _resolve_source_icon("icon.png")

    dest_hicolor.parent.mkdir(parents=True, exist_ok=True)
    dest_simple.parent.mkdir(parents=True, exist_ok=True)

    if source_icon is not None and source_icon.is_file():
        shutil.copy2(source_icon, dest_hicolor)
        shutil.copy2(source_icon, dest_simple)
        _refresh_linux_icon_cache(dest_hicolor)
        return dest_hicolor

    # Generación al vuelo si Pillow está disponible
    try:
        from PIL import Image, ImageDraw

        size = (256, 256)
        img = Image.new("RGBA", size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        bg_color = (22, 25, 34, 255)
        accent = (79, 139, 255, 255)
        draw.rounded_rectangle([(16, 16), (240, 240)], radius=48, fill=bg_color)
        draw.ellipse([(60, 155), (105, 195)], fill=accent)
        draw.ellipse([(145, 135), (190, 175)], fill=accent)
        draw.rectangle([(95, 80), (105, 175)], fill=accent)
        draw.rectangle([(180, 60), (190, 155)], fill=accent)
        draw.polygon([(95, 80), (190, 60), (190, 85), (95, 105)], fill=accent)

        img.save(dest_hicolor, format="PNG")
        img.save(dest_simple, format="PNG")
        return dest_hicolor
    except Exception as exc:
        logger.warning("No se pudo generar el icono PNG: %s", exc)
        return None


# ── Verificación de estado ─────────────────────────────────────────────────

def get_shortcut_status() -> ShortcutStatus:
    """Verifica si el acceso directo o lanzador está instalado y apunta a esta app."""
    if is_android():
        return ShortcutStatus(
            supported=False,
            installed=False,
            target_path=None,
            is_current=False,
            is_broken=False,
            location_path=None,
            summary=t("services.desktop.unsupported"),
            warning=None,
        )
    env = get_runtime_environment()

    # macOS no tiene soporte de empaquetado standalone hoy
    if env.os_name not in ("linux", "windows"):
        return ShortcutStatus(
            supported=False,
            installed=False,
            target_path=None,
            is_current=False,
            is_broken=False,
            location_path=None,
            summary=t("services.desktop.unsupported"),
            warning=None,
        )

    # Windows con instalador
    if env.is_windows_installer:
        return ShortcutStatus(
            supported=True,
            installed=True,
            target_path=str(env.executable_path),
            is_current=True,
            is_broken=False,
            location_path="Menú Inicio y Escritorio (Inno Setup)",
            summary=t("services.desktop.installer_managed"),
            warning=t("services.desktop.installer_preserves"),
        )

    # Windows Portable (ZIP) o desarrollo
    if env.os_name == "windows":
        shortcut_file = get_windows_shortcut_path()
        installed = shortcut_file.is_file()
        warning = (
            t("services.desktop.portable_warning")
        ) if env.is_windows_portable else None

        if not installed:
            return ShortcutStatus(
                supported=True,
                installed=False,
                target_path=None,
                is_current=False,
                is_broken=False,
                location_path=str(shortcut_file),
                summary=t("services.desktop.shortcut_missing"),
                warning=warning,
            )

        target_path = _read_windows_shortcut_target(shortcut_file)
        if not target_path:
            return ShortcutStatus(
                supported=True,
                installed=True,
                target_path=None,
                is_current=False,
                is_broken=True,
                location_path=str(shortcut_file),
                summary=t("services.desktop.shortcut_invalid"),
                warning=warning,
            )

        target_exists = Path(target_path).is_file()
        if not target_exists:
            return ShortcutStatus(
                supported=True,
                installed=True,
                target_path=target_path,
                is_current=False,
                is_broken=True,
                location_path=str(shortcut_file),
                summary=t("services.desktop.shortcut_broken"),
                warning=t("services.desktop.shortcut_relink", path=target_path),
            )

        is_current = Path(target_path).resolve() == env.executable_path.resolve()
        if not is_current:
            return ShortcutStatus(
                supported=True,
                installed=True,
                target_path=target_path,
                is_current=False,
                is_broken=False,
                location_path=str(shortcut_file),
                summary=t("services.desktop.shortcut_outdated"),
                warning=t("services.desktop.shortcut_sync", path=target_path),
            )

        return ShortcutStatus(
            supported=True,
            installed=True,
            target_path=target_path,
            is_current=True,
            is_broken=False,
            location_path=str(shortcut_file),
            summary=t("services.desktop.shortcut_current"),
            warning=warning,
        )

    # Linux (AppImage, paquete binario o script)
    desktop_file = get_linux_desktop_path()
    warning_appimage = (
        t("services.desktop.appimage_warning")
    ) if env.is_appimage else None

    if not desktop_file.is_file():
        return ShortcutStatus(
            supported=True,
            installed=False,
            target_path=None,
            is_current=False,
            is_broken=False,
            location_path=str(desktop_file),
            summary=t("services.desktop.launcher_missing"),
            warning=warning_appimage,
        )

    # Analizar el archivo .desktop existente
    target_path = None
    try:
        content = desktop_file.read_text(encoding="utf-8", errors="replace")
        for line in content.splitlines():
            line = line.strip()
            if line.startswith("Exec="):
                exec_val = line[5:].strip()
                tokens = shlex.split(exec_val)
                if tokens:
                    target_path = tokens[0]
                    # Si corre vía python app.py, el segundo token es el script
                    if target_path.endswith(("python", "python3")) and len(tokens) > 1:
                        target_path = tokens[1]
                break
    except Exception as exc:
        logger.warning("Error leyendo %s: %s", desktop_file, exc)

    if not target_path:
        return ShortcutStatus(
            supported=True,
            installed=True,
            target_path=None,
            is_current=False,
            is_broken=True,
            location_path=str(desktop_file),
            summary=t("services.desktop.launcher_invalid"),
            warning=warning_appimage,
        )

    target_exists = Path(target_path).is_file()
    is_current = (Path(target_path).resolve() == env.executable_path.resolve())

    if not target_exists:
        return ShortcutStatus(
            supported=True,
            installed=True,
            target_path=target_path,
            is_current=False,
            is_broken=True,
            location_path=str(desktop_file),
            summary=t("services.desktop.launcher_broken"),
            warning=t("services.desktop.launcher_relink", path=target_path),
        )

    if not is_current:
        return ShortcutStatus(
            supported=True,
            installed=True,
            target_path=target_path,
            is_current=False,
            is_broken=False,
            location_path=str(desktop_file),
            summary=t("services.desktop.launcher_outdated"),
            warning=t("services.desktop.shortcut_sync", path=Path(target_path).name),
        )

    return ShortcutStatus(
        supported=True,
        installed=True,
        target_path=target_path,
        is_current=True,
        is_broken=False,
        location_path=str(desktop_file),
        summary=t("services.desktop.launcher_current"),
        warning=warning_appimage,
    )


# ── Creación e Instalación ─────────────────────────────────────────────────

def install_shortcut() -> Tuple[bool, str]:
    """Crea o actualiza el acceso directo / lanzador según la plataforma."""
    if is_android():
        return False, t("services.desktop.platform_unsupported", platform="android")
    env = get_runtime_environment()

    if not env.os_name in ("linux", "windows"):
        return False, t("services.desktop.platform_unsupported", platform=env.os_name)

    # En Windows instalado no hace falta tocar nada
    if env.is_windows_installer:
        return True, t("services.desktop.shortcut_installer")

    # En Windows portátil / ZIP
    if env.os_name == "windows":
        shortcut_file = get_windows_shortcut_path()
        target_exe = str(env.executable_path)
        work_dir = str(env.executable_path.parent)
        ico = _resolve_source_icon("icon.ico")
        icon_loc = str(ico) if ico is not None else f"{target_exe},0"

        ps_script = (
            f"$ws = New-Object -ComObject WScript.Shell; "
            f"$s = $ws.CreateShortcut('{_ps_quote(shortcut_file)}'); "
            f"$s.TargetPath = '{_ps_quote(target_exe)}'; "
            f"$s.WorkingDirectory = '{_ps_quote(work_dir)}'; "
            f"$s.IconLocation = '{_ps_quote(icon_loc)}'; "
            f"$s.Description = 'Melomaniac Music Manager'; "
            f"$s.Save()"
        )
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if res.returncode == 0 and shortcut_file.is_file():
                _notify_windows_shell_icon_change()
                return True, t("services.desktop.shortcut_created", name=shortcut_file.name)
            return False, t("services.desktop.powershell_failed", error=res.stderr.strip())
        except Exception as exc:
            return False, t("services.desktop.shortcut_create_failed", error=exc)

    # En Linux
    desktop_file = get_linux_desktop_path()
    desktop_file.parent.mkdir(parents=True, exist_ok=True)
    ensure_icon_installed()

    if env.is_appimage and env.appimage_path:
        exec_cmd = f'"{env.appimage_path}"'
        work_dir = str(env.appimage_path.parent)
    elif env.is_frozen:
        exec_cmd = f'"{env.executable_path}"'
        work_dir = str(env.executable_path.parent)
    else:
        exec_cmd = f'"{sys.executable}" "{PROJECT_DIR / "app.py"}"'
        work_dir = str(PROJECT_DIR)

    desktop_content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Melomaniac\n"
        "GenericName=Gestor y reproductor musical\n"
        "Comment=Gestor y reproductor de música para plataformas de streaming y biblioteca local\n"
        f"Exec={exec_cmd} %U\n"
        f"Path={work_dir}\n"
        "Icon=melomaniac\n"
        "Terminal=false\n"
        "StartupNotify=true\n"
        "Categories=AudioVideo;Audio;Player;\n"
        "StartupWMClass=Melomaniac\n"
    )

    try:
        desktop_file.write_text(desktop_content, encoding="utf-8")
        # Asegurar permisos de ejecución
        desktop_file.chmod(desktop_file.stat().st_mode | 0o755)

        # Actualizar base de datos de escritorio si la herramienta existe
        db_tool = shutil.which("update-desktop-database")
        if db_tool:
            subprocess.run([db_tool, str(desktop_file.parent)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

        return True, t("services.desktop.launcher_created")
    except Exception as exc:
        return False, t("services.desktop.desktop_write_failed", error=exc)


def remove_shortcut() -> Tuple[bool, str]:
    """Elimina el lanzador o acceso directo existente."""
    if is_android():
        return False, t("services.desktop.remove_unsupported")
    env = get_runtime_environment()

    if env.os_name == "linux":
        desktop_file = get_linux_desktop_path()
        if desktop_file.is_file():
            try:
                desktop_file.unlink()
                db_tool = shutil.which("update-desktop-database")
                if db_tool:
                    subprocess.run([db_tool, str(desktop_file.parent)],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                return True, t("services.desktop.launcher_removed")
            except Exception as exc:
                return False, t("services.desktop.launcher_remove_failed", error=exc)
        return True, t("services.desktop.launcher_already_missing")

    if env.os_name == "windows" and not env.is_windows_installer:
        shortcut_file = get_windows_shortcut_path()
        if shortcut_file.is_file():
            try:
                shortcut_file.unlink()
                return True, t("services.desktop.shortcut_removed")
            except Exception as exc:
                return False, t("services.desktop.shortcut_remove_failed", error=exc)
        return True, t("services.desktop.shortcut_already_missing")

    return False, t("services.desktop.remove_unsupported")


def auto_sync_if_installed() -> bool:
    """Sincroniza silenciosamente el acceso si ya estaba instalado pero apunta a una ruta vieja
    o si el icono de la aplicación cambió tras una actualización.

    Se ejecuta al iniciar la aplicación para resolver el problema de actualizaciones:
    si el usuario descargó un nuevo AppImage, cambió la ruta o actualizó a una versión
    con un icono nuevo, el lanzador y su icono se refrescan automáticamente.

    Solo actúa en builds empaquetadas (AppImage o binario): ejecutar desde el
    código fuente nunca debe reescribir el lanzador de una instalación real.
    """
    if is_android():
        return False
    env = get_runtime_environment()
    if not env.is_frozen:
        return False
    status = get_shortcut_status()
    if not status.installed:
        return False
    if not status.is_current:
        ok, msg = install_shortcut()
        if ok:
            logger.info("Acceso directo actualizado automáticamente a la nueva ruta: %s", msg)
        return ok
    if env.os_name == "linux" and _linux_icon_needs_refresh():
        if ensure_icon_installed() is not None:
            logger.info("Icono del lanzador en Linux actualizado automáticamente.")
            return True
    if env.os_name == "windows" and not env.is_windows_installer:
        shortcut_file = get_windows_shortcut_path()
        if _windows_shortcut_icon_needs_refresh(shortcut_file, env):
            ok, msg = install_shortcut()
            if ok:
                logger.info("Icono del acceso directo en Windows refrescado automáticamente: %s", msg)
            return ok
    return False


# ── Inicio automático con el sistema (Autostart) ──────────────────────────

_WIN_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_WIN_RUN_NAME = "Melomaniac"
_WIN_RUN_NAME_BACKGROUND = "MelomaniacSync"


def get_linux_autostart_path(*, background: bool = False) -> Path:
    """Entrada XDG autostart de la ventana o del residente de sincronización."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "").strip()
    base = Path(xdg) if xdg else (Path.home() / ".config")
    return base / "autostart" / ("melomaniac-sync.desktop" if background else "melomaniac.desktop")


def is_autostart_supported() -> bool:
    """True en Linux y Windows de escritorio (no en Android ni macOS)."""
    if is_android():
        return False
    return sys.platform.startswith("linux") or sys.platform == "win32"


def is_autostart_enabled() -> bool:
    """Comprueba si Melomaniac está configurado para iniciarse con el sistema."""
    if not is_autostart_supported():
        return False
    if sys.platform.startswith("linux"):
        return get_linux_autostart_path().is_file()
    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY, 0, winreg.KEY_READ) as key:
                val, _ = winreg.QueryValueEx(key, _WIN_RUN_NAME)
                return bool(str(val or "").strip())
        except OSError:
            return False
    return False


def _build_autostart_command(env: RuntimeEnvironment, *, background: bool = False) -> str:
    suffix = " --background" if background else ""
    if env.is_frozen:
        return f'"{env.executable_path}"{suffix}'
    app_py = Path(__file__).resolve().parent.parent / "app.py"
    return f'"{sys.executable}" "{app_py}"{suffix}'


def set_autostart_enabled(enabled: bool, *, background: bool = False) -> Tuple[bool, str]:
    """Activa o desactiva el inicio con la sesión de la ventana o del residente sin ventana."""
    if not is_autostart_supported():
        return False, t("services.desktop.unsupported")
    env = get_runtime_environment()

    if sys.platform.startswith("linux"):
        path = get_linux_autostart_path(background=background)
        try:
            if enabled:
                path.parent.mkdir(parents=True, exist_ok=True)
                exec_cmd = _build_autostart_command(env, background=background)
                content = (
                    "[Desktop Entry]\n"
                    "Type=Application\n"
                    f"Name={'Melomaniac Sync' if background else 'Melomaniac'}\n"
                    f"Exec={exec_cmd}\n"
                    "Icon=melomaniac\n"
                    "Terminal=false\n"
                    "X-GNOME-Autostart-enabled=true\n"
                )
                path.write_text(content, encoding="utf-8")
            elif path.is_file():
                path.unlink()
            return True, ""
        except OSError as exc:
            return False, str(exc)

    if sys.platform == "win32":
        try:
            import winreg  # type: ignore[import-not-found]

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _WIN_RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                name = _WIN_RUN_NAME_BACKGROUND if background else _WIN_RUN_NAME
                if enabled:
                    winreg.SetValueEx(key, name, 0, winreg.REG_SZ,
                                      _build_autostart_command(env, background=background))
                else:
                    try:
                        winreg.DeleteValue(key, name)
                    except FileNotFoundError:
                        pass
            return True, ""
        except OSError as exc:
            return False, str(exc)

    return False, t("services.desktop.unsupported")
