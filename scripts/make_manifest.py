#!/usr/bin/env python3
"""Genera el manifiesto de archivos (sha256 + tamaño) de un release.

Uso:
    python scripts/make_manifest.py --root /tmp/opencode/v4.12.0/Melomaniac-v4.12.0 \
        --version 4.12.0 --out /tmp/opencode/m-4.12.0.json

Recorre el árbol, calcula sha256 y tamaño por archivo y escribe un JSON con
esta forma:

    {"version": "4.12.0",
     "files": {
       "ruta/archivo": {"type": "file", "sha256": "...", "size": 123},
       "ruta/enlace": {"type": "symlink", "target": "../otro", "size": 0,
                       "sha256": null}}}

- Si --root contiene una única carpeta superior (caso de los tarballs de
  release, que extraen a Melomaniac-<version>/), se usa esa carpeta como raíz.
- Las rutas se normalizan con "/" y el orden de claves es estable.
- Los symlinks se registran como enlaces (`os.path.islink` + `os.readlink`)
  sin seguirlos; si la plataforma no soporta symlinks y la lectura falla, se
  copia el destino como archivo regular y se marca `type: "file"`.
- Solo stdlib.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
import sys

CHUNK = 1024 * 1024


def resolve_root(root: str) -> str:
    """Devuelve root o su única subcarpeta, si root solo contiene una."""
    entries = [e for e in os.listdir(root) if e != "__MACOSX"]
    if len(entries) == 1:
        candidate = os.path.join(root, entries[0])
        if os.path.isdir(candidate) and not os.path.islink(candidate):
            return candidate
    return root


def sha256_file(path: str) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            block = fh.read(CHUNK)
            if not block:
                break
            digest.update(block)
            size += len(block)
    return digest.hexdigest(), size


def entry_for(absolute: str) -> dict[str, object] | None:
    """Entrada del manifiesto para una ruta, sin seguir symlinks."""
    if os.path.islink(absolute):
        try:
            target = os.readlink(absolute)
        except OSError as exc:
            # Plataforma sin soporte real de enlaces: se trata como archivo.
            print(f"aviso: readlink falló en {absolute} ({exc}); "
                  "se registra como archivo regular", file=sys.stderr)
        else:
            return {"type": "symlink", "target": target, "size": 0,
                    "sha256": None}
    if os.path.isfile(absolute):
        digest, size = sha256_file(absolute)
        entry: dict[str, object] = {"type": "file", "sha256": digest, "size": size}
        if os.name == "posix":
            mode = os.lstat(absolute).st_mode
            if mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH):
                entry["executable"] = True
        return entry
    return None


def build_manifest(root: str) -> dict[str, dict[str, object]]:
    files: dict[str, dict[str, object]] = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        keep: list[str] = []
        for name in dirnames:
            absolute = os.path.join(dirpath, name)
            if os.path.islink(absolute):
                relative = os.path.relpath(absolute, root).replace(os.sep, "/")
                entry = entry_for(absolute)
                if entry is not None:
                    files[relative] = entry
            else:
                keep.append(name)
        dirnames[:] = keep
        for name in sorted(filenames):
            absolute = os.path.join(dirpath, name)
            relative = os.path.relpath(absolute, root).replace(os.sep, "/")
            entry = entry_for(absolute)
            if entry is None:
                print(f"aviso: se omite {absolute} (symlink roto o no regular)",
                      file=sys.stderr)
                continue
            files[relative] = entry
    return dict(sorted(files.items()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Genera el manifiesto sha256/tamaño de un árbol de release.")
    parser.add_argument("--root", required=True, help="árbol a recorrer")
    parser.add_argument("--version", required=True, help="versión del release")
    parser.add_argument("--out", required=True, help="JSON de salida")
    parser.add_argument("--quiet", action="store_true", help="sin resumen")
    args = parser.parse_args(argv)

    if not os.path.isdir(args.root):
        print(f"error: --root no es un directorio: {args.root}", file=sys.stderr)
        return 2

    root = resolve_root(os.path.abspath(args.root))
    files = build_manifest(root)

    manifest = {"version": args.version, "files": files}
    out_dir = os.path.dirname(os.path.abspath(args.out))
    os.makedirs(out_dir, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, indent=2, sort_keys=True)
        fh.write("\n")

    if not args.quiet:
        total = sum(int(item["size"]) for item in files.values())
        regular = sum(1 for item in files.values()
                      if item["type"] == "file")
        links = len(files) - regular
        print(f"manifiesto {args.version}: {len(files)} entradas "
              f"({regular} archivos, {links} symlinks), "
              f"{total / (1024 * 1024):.1f} MB -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
