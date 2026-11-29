#!/usr/bin/env python3
"""Prepara el layout versionado que consume el updater.

Estructura resultante::

    <out>/<name>/
    ├── Melomaniac          lanzador estable (copia de --launcher)
    ├── current.json        {"version": "<v>", "previous": null}
    ├── install_channel     canal para `detect_channel` (portable/aur/apt...)
    └── versions/<v>/       árbol completo de la aplicación

Uso::

    python scripts/stage_layout.py \
        --tree dist/Melomaniac --out dist-release/layout-linux \
        --name Melomaniac-v5.0.0 --version 5.0.0 \
        --launcher launcher/melomaniac --exe-name Melomaniac
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import sys
from pathlib import Path


def stage(
    tree: Path,
    out_dir: Path,
    name: str,
    version: str,
    launcher: Path,
    exe_name: str,
    channel: str = "portable",
) -> Path:
    """Crea el layout y devuelve la carpeta raíz."""
    for lang in ("es", "en"):
        catalog = Path("resources") / "i18n" / f"{lang}.json"
        if not any((base / catalog).is_file() for base in (tree / "_internal", tree)):
            raise FileNotFoundError(f"Falta el catálogo {catalog} en {tree}")

    dest = out_dir / name
    if dest.exists():
        shutil.rmtree(dest)

    target_tree = dest / "versions" / version
    shutil.copytree(tree, target_tree, symlinks=True)

    target_launcher = dest / exe_name
    shutil.copy2(launcher, target_launcher)
    if os.name != "nt":
        target_launcher.chmod(
            target_launcher.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
        )

    (dest / "current.json").write_text(
        json.dumps({"version": version, "previous": None}, indent=2) + "\n",
        encoding="utf-8",
    )
    (dest / "install_channel").write_text(channel + "\n", encoding="utf-8")
    return dest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, help="árbol onedir compilado")
    parser.add_argument("--out", required=True, help="directorio donde crear el layout")
    parser.add_argument("--name", required=True, help="carpeta raíz del layout")
    parser.add_argument("--version", required=True)
    parser.add_argument("--launcher", required=True, help="lanzador a copiar")
    parser.add_argument("--exe-name", required=True, help="nombre del lanzador en la raíz")
    parser.add_argument("--channel", default="portable")
    args = parser.parse_args(argv)

    tree = Path(args.tree)
    launcher = Path(args.launcher)
    if not tree.is_dir():
        print(f"error: no existe el árbol {tree}", file=sys.stderr)
        return 2
    if not launcher.is_file():
        print(f"error: no existe el lanzador {launcher}", file=sys.stderr)
        return 2

    dest = stage(
        tree,
        Path(args.out),
        args.name,
        args.version.lstrip("v"),
        launcher,
        args.exe_name,
        args.channel,
    )
    print(f"layout listo: {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
