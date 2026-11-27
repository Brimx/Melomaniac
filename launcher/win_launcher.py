"""Lanzador estable de Windows para el layout de carpetas versionadas.

Se compila con PyInstaller en un único `Melomaniac.exe` (sin consola) y queda
en la raíz de la instalación, junto a::

    current.json          {"version": "4.13.0", "previous": "4.12.0"}
    versions/<version>/   árbol de la aplicación (Melomaniac.exe incluido)

Las actualizaciones solo cambian `current.json`; el lanzador no se reemplaza.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

APP_NAME = "Melomaniac.exe"
STARTUP_CHECK_SECONDS = 2.0


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def _write_current(base: Path, version: str, previous: str | None) -> None:
    payload = {"version": version, "previous": previous}
    fd, tmp = tempfile.mkstemp(prefix=".current-", dir=base, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, base / "current.json")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _rollback_and_launch(
    base: Path,
    previous: str,
    failed_version: str,
    args: list[str],
) -> int:
    prev_exe = base / "versions" / previous / APP_NAME
    if not prev_exe.is_file():
        print(f"Melomaniac: no existe versión de respaldo {prev_exe}", file=sys.stderr)
        return 1
    try:
        _write_current(base, previous, failed_version)
    except OSError as exc:
        print(f"Melomaniac: no se pudo actualizar current.json en rollback: {exc}", file=sys.stderr)
    try:
        subprocess.Popen([str(prev_exe), *args], cwd=str(prev_exe.parent), close_fds=True)
    except OSError as exc:
        print(f"Melomaniac: falló al iniciar {prev_exe}: {exc}", file=sys.stderr)
        return 1
    return 0


def main(
    base: Path | None = None,
    args: list[str] | None = None,
    *,
    startup_wait: float = STARTUP_CHECK_SECONDS,
) -> int:
    root = base if base is not None else base_dir()
    launch_args = sys.argv[1:] if args is None else args
    state = root / "current.json"
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
        version = str(data["version"])
        raw_prev = data.get("previous")
        previous = str(raw_prev) if raw_prev else None
    except (OSError, ValueError, KeyError):
        print(f"Melomaniac: current.json inválido en {root}", file=sys.stderr)
        return 1

    has_rollback = bool(previous and previous != version)
    exe = root / "versions" / version / APP_NAME
    if not exe.is_file():
        if has_rollback:
            print(f"Melomaniac: no existe {exe}; volviendo a {previous}", file=sys.stderr)
            return _rollback_and_launch(root, previous, version, launch_args)
        print(f"Melomaniac: no existe {exe}", file=sys.stderr)
        return 1

    try:
        proc = subprocess.Popen([str(exe), *launch_args], cwd=str(exe.parent), close_fds=True)
    except OSError as exc:
        if has_rollback:
            print(f"Melomaniac: falló al lanzar {exe} ({exc}); volviendo a {previous}", file=sys.stderr)
            return _rollback_and_launch(root, previous, version, launch_args)
        print(f"Melomaniac: falló al lanzar {exe}: {exc}", file=sys.stderr)
        return 1

    if has_rollback:
        try:
            rc = proc.wait(timeout=startup_wait)
        except subprocess.TimeoutExpired:
            return 0
        if rc != 0:
            print(
                f"Melomaniac: v{version} falló al iniciar (código {rc}); volviendo a {previous}",
                file=sys.stderr,
            )
            return _rollback_and_launch(root, previous, version, launch_args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
