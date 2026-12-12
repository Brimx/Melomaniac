#!/usr/bin/env python3
"""Compila, instala y ejecuta Melomaniac en el emulador Android (AVD) local.

Uso:
    python scripts/run_android_avd.py                 # compila APK x86_64, levanta AVD, instala y abre
    python scripts/run_android_avd.py --logs          # igual, y deja corriendo adb logcat (python/flutter)
    python scripts/run_android_avd.py --no-build      # reinstala y abre el último APK compilado
    python scripts/run_android_avd.py --clean         # borra el APK de prueba tras instalar
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from build_android import TEST_ID, _sdk_root

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_AVD = "melomaniac_api35"


def _tool(sdk: Path, rel: str, fallback: str) -> str:
    candidate = sdk / rel
    if candidate.exists():
        return str(candidate)
    found = shutil.which(fallback)
    if found:
        return found
    raise FileNotFoundError(f"No se encontró {fallback} en {candidate} ni en PATH.")


def _build_apk(arch: str, apk: Path) -> None:
    from tomllib import loads

    version = loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    venv = REPO_ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = venv if venv.is_file() else sys.executable
    subprocess.run([
        str(python), str(REPO_ROOT / "scripts" / "build_android.py"), "--arch", arch,
        "--version", version, "--output", str(apk),
    ], cwd=REPO_ROOT, check=True)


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
    emulator = _tool(sdk, "emulator/emulator.exe" if os.name == "nt" else "emulator/emulator", "emulator")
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
    parser.add_argument("--arch", choices=("arm64-v8a", "x86_64"), default="x86_64",
                        help="ABI a compilar (default: x86_64 para AVD)")
    parser.add_argument("--no-build", action="store_true", help="Reutiliza el APK de prueba de la ABI")
    parser.add_argument("--headless", action="store_true", help="Inicia el AVD sin ventana")
    parser.add_argument("--clean", action="store_true", help="Elimina el APK de prueba al terminar")
    parser.add_argument("--logs", action="store_true", help="Muestra adb logcat (python/flutter) tras lanzar")
    args = parser.parse_args()

    sdk = _sdk_root()
    adb = _tool(sdk, "platform-tools/adb.exe" if os.name == "nt" else "platform-tools/adb", "adb")

    apk = REPO_ROOT / "build" / "apk" / f"melomaniac-{args.arch}-test.apk"
    if args.no_build:
        if not apk.is_file():
            print(f"No se encontró {apk}. Ejecuta sin --no-build primero.", file=sys.stderr)
            return 1
    else:
        _build_apk(args.arch, apk)

    _ensure_emulator(sdk, adb, args.avd, args.headless)

    print(f"[adb] Instalando {apk.name}...")
    subprocess.run([adb, "install", "-r", str(apk)], check=True)
    subprocess.run([adb, "logcat", "-c"], check=False)
    print(f"[adb] Lanzando {TEST_ID}...")
    subprocess.run([
        adb, "shell", "monkey", "-p", TEST_ID,
        "-c", "android.intent.category.LAUNCHER", "1",
    ], check=True)

    if args.clean:
        apk.unlink(missing_ok=True)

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
