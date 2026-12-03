#!/usr/bin/env python3
"""Compila la extensión opcional `melomaniac_native` (Rust + PyO3).

Uso:
    python scripts/build_native.py [--check] [--optional]

El artefacto se copia a `native/` con el nombre que importa
`engine.native_audio`. Sin artefacto, Melomaniac usa Mutagen.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
NATIVE_DIR = ROOT_DIR / "native"


def artifact_names() -> tuple[str, str]:
    """Devuelve (nombre producido por Cargo, nombre importable por Python)."""
    if sys.platform == "win32":
        return "melomaniac_native.dll", "melomaniac_native.pyd"
    if sys.platform == "darwin":
        return "libmelomaniac_native.dylib", "melomaniac_native.so"
    return "libmelomaniac_native.so", "melomaniac_native.so"


def build(*, release: bool = True, out_dir: Path = NATIVE_DIR, optional: bool = False) -> Path | None:
    """Compila y copia el artefacto. Devuelve la ruta o ``None`` si es opcional."""
    cargo = shutil.which("cargo")
    if cargo is None:
        message = "cargo no está instalado; la extensión nativa queda desactivada"
        if optional:
            print(f"[!] {message}", file=sys.stderr)
            return None
        raise SystemExit(f"[ERROR] {message}")

    profile = "release" if release else "debug"
    cmd = [cargo, "build", "--manifest-path", str(NATIVE_DIR / "Cargo.toml")]
    if release:
        cmd.append("--release")
    env = os.environ.copy()
    env.setdefault("PYO3_PYTHON", sys.executable)
    if sys.platform == "darwin":
        extra = "-C link-arg=-undefined -C link-arg=dynamic_lookup"
        env["RUSTFLAGS"] = f"{env.get('RUSTFLAGS', '').strip()} {extra}".strip()
    print(f"[*] Compilando extensión nativa: {' '.join(cmd)}")
    subprocess.run(cmd, check=True, cwd=ROOT_DIR, env=env)

    produced_name, import_name = artifact_names()
    produced = NATIVE_DIR / "target" / profile / produced_name
    if not produced.is_file():
        message = f"no se encontró el artefacto {produced}"
        if optional:
            print(f"[!] {message}", file=sys.stderr)
            return None
        raise SystemExit(f"[ERROR] {message}")

    out_dir.mkdir(parents=True, exist_ok=True)
    destination = out_dir / import_name
    shutil.copy2(produced, destination)
    print(f"[OK] Extensión nativa copiada a {destination}")
    return destination


def check() -> bool:
    """Carga el artefacto con el mismo loader que usa la aplicación."""
    sys.path.insert(0, str(ROOT_DIR))
    from engine import native_audio

    native_audio.reset_for_tests()
    module = native_audio.load()
    if module is None:
        print("[!] La extensión no se pudo cargar", file=sys.stderr)
        return False
    print(f"[OK] melomaniac_native {getattr(module, '__version__', '?')} cargado")
    return True


def _configure_stdout() -> None:
    """Evita UnicodeEncodeError en consolas Windows con cp1252."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass


def main() -> None:
    _configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--debug", action="store_true", help="Compilar sin optimizar")
    parser.add_argument("--optional", action="store_true", help="No fallar si falta cargo o el artefacto")
    parser.add_argument("--check", action="store_true", help="Cargar la extensión al terminar")
    args = parser.parse_args()

    artifact = build(release=not args.debug, optional=args.optional)
    if artifact is not None and args.check and not check():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
