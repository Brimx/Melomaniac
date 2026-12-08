#!/usr/bin/env python3
"""Compila, instala y ejecuta Melomaniac en el emulador Android (AVD) local.

Uso:
    python scripts/run_android_avd.py                 # compila APK x86_64, levanta AVD, instala y abre
    python scripts/run_android_avd.py --logs          # igual, y deja corriendo adb logcat (python/flutter)
    python scripts/run_android_avd.py --no-build      # reinstala y abre el último APK compilado
    python scripts/run_android_avd.py --clean         # borra build/ tras instalar
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGE_ID = "com.brimx.melomaniac"
ACTIVITY = f"{PACKAGE_ID}/.MainActivity"
DEFAULT_AVD = "melomaniac_api35"


def _sdk_root() -> Path:
    env = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    return Path(env) if env else Path.home() / "Android" / "Sdk"


def _tool(sdk: Path, rel: str, fallback: str) -> str:
    candidate = sdk / rel
    if candidate.exists():
        return str(candidate)
    found = shutil.which(fallback)
    if found:
        return found
    raise FileNotFoundError(f"No se encontró {fallback} en {candidate} ni en PATH.")


def _flet_bin() -> str:
    venv_flet = REPO_ROOT / ".venv" / "bin" / "flet"
    if venv_flet.exists():
        return str(venv_flet)
    found = shutil.which("flet")
    if found:
        return found
    raise FileNotFoundError("No se encontró el binario 'flet' en .venv/bin ni en PATH.")


def _find_apk() -> Path | None:
    apk_dir = REPO_ROOT / "build" / "apk"
    if not apk_dir.is_dir():
        return None
    for pattern in ("*x86_64*.apk", "*.apk"):
        matches = sorted(apk_dir.glob(pattern), key=lambda p: p.stat().st_mtime, reverse=True)
        if matches:
            return matches[0]
    return None


def _build_apk(arch: str, py_ver: str) -> Path:
    icon_src = REPO_ROOT / "resources" / "icon.png"
    icon_dst = REPO_ROOT / "assets" / "icon.png"
    staged_icon = False
    if icon_src.exists() and not icon_dst.exists():
        icon_dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(icon_src, icon_dst)
        staged_icon = True
    try:
        cmd = [_flet_bin(), "build", "apk", "--arch", arch, "--python-version", py_ver]
        print(f"[build] {' '.join(cmd)}")
        subprocess.run(cmd, cwd=REPO_ROOT, check=True)
    finally:
        if staged_icon and icon_dst.exists():
            icon_dst.unlink()
    apk = _find_apk()
    if apk is None:
        raise FileNotFoundError("Compilación terminada pero no se encontró ningún .apk en build/apk/.")
    size_mb = apk.stat().st_size / (1024 * 1024)
    print(f"[build] APK listo: {apk.relative_to(REPO_ROOT)} ({size_mb:.1f} MB)")
    return apk


def _has_running_device(adb: str) -> bool:
    out = subprocess.run([adb, "devices"], capture_output=True, text=True, check=True).stdout
    for line in out.splitlines()[1:]:
        parts = line.strip().split()
        if len(parts) >= 2 and parts[1] == "device":
            return True
    return False


def _ensure_emulator(sdk: Path, adb: str, avd: str, headless: bool) -> None:
    if _has_running_device(adb):
        print("[avd] Dispositivo/emulador ya conectado.")
        return
    emulator = _tool(sdk, "emulator/emulator", "emulator")
    cmd = [emulator, "-avd", avd, "-no-boot-anim"]
    if headless:
        cmd.append("-no-window")
    print(f"[avd] Iniciando emulador {avd}...")
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run([adb, "wait-for-device"], check=True)
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        res = subprocess.run(
            [adb, "shell", "getprop", "sys.boot_completed"],
            capture_output=True,
            text=True,
        )
        if res.stdout.strip() == "1":
            print("[avd] Emulador listo.")
            return
        time.sleep(2)
    raise TimeoutError("El emulador no completó el arranque en 120 s.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Compila e instala Melomaniac en AVD Android.")
    parser.add_argument("--avd", default=DEFAULT_AVD, help=f"Nombre del AVD (default: {DEFAULT_AVD})")
    parser.add_argument("--arch", default="x86_64", help="ABI a compilar (default: x86_64 para AVD)")
    parser.add_argument("--python-version", default="3.12", help="Versión Python para Flet (default: 3.12)")
    parser.add_argument("--no-build", action="store_true", help="Reutiliza el último APK en build/apk/")
    parser.add_argument("--headless", action="store_true", help="Inicia el AVD sin ventana")
    parser.add_argument("--clean", action="store_true", help="Elimina build/ al terminar de instalar")
    parser.add_argument("--logs", action="store_true", help="Muestra adb logcat (python/flutter) tras lanzar")
    args = parser.parse_args()

    sdk = _sdk_root()
    adb = _tool(sdk, "platform-tools/adb", "adb")

    if args.no_build:
        apk = _find_apk()
        if apk is None:
            print("No hay APK en build/apk/. Ejecuta sin --no-build primero.", file=sys.stderr)
            return 1
    else:
        apk = _build_apk(args.arch, args.python_version)

    _ensure_emulator(sdk, adb, args.avd, args.headless)

    print(f"[adb] Instalando {apk.name}...")
    subprocess.run([adb, "install", "-r", str(apk)], check=True)
    subprocess.run([adb, "logcat", "-c"], check=False)
    print(f"[adb] Lanzando {ACTIVITY}...")
    subprocess.run([adb, "shell", "am", "start", "-n", ACTIVITY], check=True)

    if args.clean:
        build_dir = REPO_ROOT / "build"
        if build_dir.exists():
            shutil.rmtree(build_dir)
            print("[clean] build/ eliminado.")

    if args.logs:
        print("[logcat] Mostrando logs de python/flutter (Ctrl+C para salir)...")
        try:
            subprocess.run([adb, "logcat", "-s", "python", "flutter"])
        except KeyboardInterrupt:
            pass
    else:
        print(f"Listo. Para ver logs en vivo:\n  {adb} logcat -s python flutter")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
