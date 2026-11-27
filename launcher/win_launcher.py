"""Lanzador estable de Windows para el layout de carpetas versionadas.

Se compila con PyInstaller en un único `Melomaniac.exe` (sin consola) y queda
en la raíz de la instalación, junto a::

    current.json          {"version": "4.13.0", "previous": "4.12.0"}
    versions/<version>/   árbol de la aplicación (Melomaniac.exe incluido)

Las actualizaciones solo cambian `current.json`; el lanzador no se reemplaza.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

APP_NAME = "Melomaniac.exe"


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def main() -> int:
    base = base_dir()
    state = base / "current.json"
    try:
        version = json.loads(state.read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        print(f"Melomaniac: current.json inválido en {base}", file=sys.stderr)
        return 1

    exe = base / "versions" / str(version) / APP_NAME
    if not exe.is_file():
        print(f"Melomaniac: no existe {exe}", file=sys.stderr)
        return 1

    subprocess.Popen([str(exe), *sys.argv[1:]], cwd=str(exe.parent), close_fds=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
