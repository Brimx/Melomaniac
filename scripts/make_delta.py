#!/usr/bin/env python3
"""Genera un delta binario entre dos releases a partir de sus manifiestos.

Uso:
    python scripts/make_delta.py \
        --old-manifest /tmp/opencode/m-4.11.1.json \
        --new-manifest /tmp/opencode/m-4.12.0.json \
        --old-root /tmp/opencode/v4.11.1/Melomaniac-v4.11.1 \
        --new-root /tmp/opencode/v4.12.0/Melomaniac-v4.12.0 \
        --out-json /tmp/opencode/delta.json \
        --out-dir /tmp/opencode/delta-out

Clasifica los archivos en added, modified y removed. Los modificados se
codifican con `zstd -19 --long=27 --patch-from=<viejo>`; si el parche no
compensa (>= tamaño del archivo nuevo) o zstd falla, se envía el archivo
completo. Los añadidos van completos y los eliminados solo se anotan.

El JSON de salida tiene esta forma:

    {"from": "4.11.1", "to": "4.12.0",
     "operations": [{"op": "add|patch|link|remove", "path": "...",
                     "sha256": "...", "size": 123, "remote": "...",
                     "target": null}]}

- path: ruta relativa dentro del release.
- sha256: hash del archivo resultante (verificación tras aplicar); null en
  symlinks.
- size: bytes del payload a descargar (0 en link y remove).
- remote: ruta del payload relativa a --out-dir (patch/*.zst, files/*) o
  null en link y remove.
- target: destino del enlace en `link` (y en `remove` de un symlink); null
  en el resto.

Los symlinks se comparan por su `target`, nunca por el contenido del destino,
y no generan parche zstd: se emite `link` al añadirse o cambiar de destino,
`remove` al desaparecer y `remove` + la operación nueva si cambia el tipo
(file <-> symlink). Si la plataforma no soporta symlinks, el manifiesto los
registra como `file` y el delta los trata como archivos (copia completa).

Los payloads se copian a --out-dir/patch/ y --out-dir/files/.
Solo stdlib + el binario zstd.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys

ZSTD = "zstd"
ZSTD_ARGS = ["-19", "--long=27"]
CHUNK = 1024 * 1024


def sha256_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def load_manifest(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if "files" not in data or not isinstance(data["files"], dict):
        raise ValueError(f"manifiesto inválido (falta 'files'): {path}")
    return data


def ensure_zstd() -> None:
    if shutil.which(ZSTD) is None:
        print("error: no se encontró el binario 'zstd' en PATH. "
              "Instálalo (p. ej. apt install zstd) y vuelve a intentarlo.",
              file=sys.stderr)
        raise SystemExit(3)


def entry_type(entry: dict | None) -> str | None:
    """Tipo declarado en el manifiesto; los manifiestos viejos son 'file'."""
    if entry is None:
        return None
    return str(entry.get("type") or "file")


def copy_payload(src: str, dst: str) -> int:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst)
    return os.path.getsize(dst)


def make_patch(old_path: str, new_path: str, patch_path: str) -> bool:
    """Genera el parche. Devuelve False si zstd falla."""
    os.makedirs(os.path.dirname(patch_path), exist_ok=True)
    result = subprocess.run(
        [ZSTD, *ZSTD_ARGS, f"--patch-from={old_path}", "-f", "-o", patch_path,
         new_path],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace").strip()
        print(f"aviso: zstd falló en {new_path}: {detail}", file=sys.stderr)
        return False
    return True


def op_remove(path: str, entry: dict) -> dict:
    return {
        "op": "remove",
        "path": path,
        "sha256": entry.get("sha256"),
        "size": 0,
        "remote": None,
        "target": entry.get("target") if entry_type(entry) == "symlink" else None,
    }


def op_link(path: str, entry: dict) -> dict:
    return {
        "op": "link",
        "path": path,
        "sha256": None,
        "size": 0,
        "remote": None,
        "target": entry.get("target"),
    }


def op_add(path: str, entry: dict, size: int) -> dict:
    return {
        "op": "add",
        "path": path,
        "sha256": entry.get("sha256"),
        "size": size,
        "remote": f"files/{path}",
        "target": None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Delta binario entre dos releases de Melomaniac.")
    parser.add_argument("--old-manifest", required=True)
    parser.add_argument("--new-manifest", required=True)
    parser.add_argument("--old-root", required=True)
    parser.add_argument("--new-root", required=True)
    parser.add_argument("--out-json", required=True)
    parser.add_argument("--out-dir", required=True)
    args = parser.parse_args(argv)

    ensure_zstd()

    old = load_manifest(args.old_manifest)
    new = load_manifest(args.new_manifest)
    old_root = os.path.abspath(args.old_root)
    new_root = os.path.abspath(args.new_root)
    out_dir = os.path.abspath(args.out_dir)

    old_files, new_files = old["files"], new["files"]
    operations: list[dict] = []

    for path in sorted(set(old_files) | set(new_files)):
        old_entry = old_files.get(path)
        new_entry = new_files.get(path)
        old_type = entry_type(old_entry)
        new_type = entry_type(new_entry)

        # Cambio de tipo (file <-> symlink): se elimina y se vuelve a crear.
        if old_entry is not None and new_entry is not None \
                and old_type != new_type:
            operations.append(op_remove(path, old_entry))
            old_entry = None
        elif new_entry is None:
            operations.append(op_remove(path, old_entry))
            continue

        if new_entry is None:
            continue

        if new_type == "symlink":
            if old_entry is None or old_entry.get("target") != new_entry.get("target"):
                operations.append(op_link(path, new_entry))
            continue

        src = os.path.join(new_root, path)
        if old_entry is None:
            operations.append(op_add(path, new_entry,
                                     copy_payload(src, os.path.join(
                                         out_dir, f"files/{path}"))))
            continue

        old_size = int(old_entry.get("size") or 0)
        new_size = int(new_entry.get("size") or 0)
        if old_entry.get("sha256") == new_entry.get("sha256") \
                and old_size == new_size:
            continue  # sin cambios

        # zstd aborta con --patch-from sobre archivos vacíos (assert v != 0).
        if old_size == 0 or new_size == 0:
            operations.append(op_add(path, new_entry,
                                     copy_payload(src, os.path.join(
                                         out_dir, f"files/{path}"))))
            continue

        remote = f"patch/{path}.zst"
        patch_path = os.path.join(out_dir, remote)
        if make_patch(os.path.join(old_root, path), src, patch_path):
            patch_size = os.path.getsize(patch_path)
            if patch_size < new_size:
                operations.append({
                    "op": "patch",
                    "path": path,
                    "sha256": new_entry.get("sha256"),
                    "size": patch_size,
                    "remote": remote,
                    "target": None,
                })
                continue
            os.remove(patch_path)
        # Fallback: el parche no compensa o zstd falló.
        operations.append(op_add(path, new_entry,
                                 copy_payload(src, os.path.join(
                                     out_dir, f"files/{path}"))))

    operations.sort(key=lambda op: op["path"])
    delta = {
        "from": old.get("version"),
        "to": new.get("version"),
        "operations": operations,
    }

    out_json = os.path.abspath(args.out_json)
    os.makedirs(os.path.dirname(out_json), exist_ok=True)
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(delta, fh, indent=2)
        fh.write("\n")

    total = sum(int(op["size"]) for op in operations)
    counts = {
        name: sum(1 for op in operations if op["op"] == name)
        for name in ("add", "patch", "link", "remove")
    }
    print(f"delta {delta['from']} -> {delta['to']}: {len(operations)} operaciones "
          f"(add {counts['add']}, patch {counts['patch']}, "
          f"link {counts['link']}, remove {counts['remove']}), "
          f"payload {total / (1024 * 1024):.2f} MB -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
