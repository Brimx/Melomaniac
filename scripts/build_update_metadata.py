#!/usr/bin/env python3
"""Genera los metadatos de un release: manifiestos, deltas y latest.json.

Se ejecuta en CI (job publish-to-release) después de compilar los binarios y
antes de subirlos. También sirve en local para probar el pipeline.

Ejemplo::

    python scripts/build_update_metadata.py \
        --version 5.0.0 \
        --assets-dir dist-release \
        --previous-dir prev-assets \
        --previous-version 4.12.0 \
        --repo Brimx/Melomaniac

Salidas en ``--assets-dir``:

- ``manifest-<version>-<platform>.json``
- ``delta-<prev>-<version>-<platform>.json`` y ``.zip`` (si hay versión previa)
- ``latest.json`` (+ ``latest.json.minisig`` si hay MINISIGN_SECRET_KEY)
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import shutil
import sys
import tarfile
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent

# plataforma -> patrón del asset con árbol (manifiesto + delta)
PLATFORMS = {
    "linux-x86_64": "*-linux-x64.tar.gz",
    "windows-x86_64": "*-windows-x64.zip",
}

# assets completos sin árbol (solo URL, sha256 y tamaño)
FULL_ASSETS = {
    "linux-x86_64-appimage": "*-x86_64.AppImage",
    "linux-x86_64-deb": "*-amd64.deb",
    "linux-x86_64-rpm": "*-x86_64.rpm",
    "linux-x86_64-pacman": "*-x86_64.pkg.tar.zst",
    "windows-x86_64-setup": "*-windows-x64-Setup.exe",
    "macos-arm64": "*-macos-arm64.dmg",
}


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise RuntimeError(f"no se pudo cargar {name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract(asset: Path, dest: Path) -> Path:
    """Extrae un .tar.gz o .zip y devuelve la raíz resultante."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if asset.name.endswith(".zip"):
        with zipfile.ZipFile(asset) as zf:
            zf.extractall(dest)
    else:
        with tarfile.open(asset) as tf:
            if sys.version_info >= (3, 12):
                tf.extractall(dest, filter="data")
            else:
                dest_resolved = dest.resolve()
                for member in tf.getmembers():
                    if os.path.isabs(member.name) or ".." in Path(member.name.replace("\\", "/")).parts:
                        raise ValueError(f"ruta insegura en tar: {member.name}")
                    if not (dest_resolved / member.name).resolve().is_relative_to(dest_resolved):
                        raise ValueError(f"miembro fuera de destino en tar: {member.name}")
                tf.extractall(dest)
    # si hay una sola carpeta superior, esa es la raíz del árbol
    entries = [p for p in dest.iterdir() if p.is_dir()]
    return entries[0] if len(entries) == 1 else dest


def find_asset(directory: Path, pattern: str) -> Path | None:
    matches = sorted(directory.glob(pattern))
    return matches[-1] if matches else None


def sign(path: Path, secret_key: str) -> bool:
    """Firma ``path`` con minisign. Falla si el binario no existe."""
    key_file = Path(tempfile.mkstemp(prefix="minisign-", suffix=".key")[1])
    try:
        key_file.write_text(secret_key, encoding="utf-8")
        os.chmod(key_file, 0o600)
        result = os.system(
            f'minisign -S -s "{key_file}" -m "{path}" -x "{path}.minisig"'
        )
        return result == 0 and Path(f"{path}.minisig").is_file()
    finally:
        key_file.unlink(missing_ok=True)


def app_tree(root: Path, version: str) -> Path:
    """Si el layout trae versions/<v>/, el manifiesto va sobre ese árbol interno.

    Así el delta no ve cambiar todas las rutas solo porque la versión está en
    el nombre de la carpeta.
    """
    inner = root / "versions" / version
    return inner if inner.is_dir() else root


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Metadatos de actualización del release")
    parser.add_argument("--version", required=True)
    parser.add_argument("--assets-dir", required=True)
    parser.add_argument("--previous-dir", default=None)
    parser.add_argument("--previous-version", default=None)
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", ""))
    parser.add_argument("--notes-url", default="")
    parser.add_argument("--delta-base-url", default="", help="URL base opcional para los ZIP diferenciales")
    parser.add_argument("--work-dir", default=None)
    parser.add_argument("--no-delta", action="store_true")
    args = parser.parse_args(argv)

    manifest_tool = _load("make_manifest")
    assets = Path(args.assets_dir).resolve()
    if not assets.is_dir():
        print(f"error: no existe {assets}", file=sys.stderr)
        return 2

    work = Path(args.work_dir or (assets.parent / ".update-work")).resolve()
    work.mkdir(parents=True, exist_ok=True)

    previous_dir = Path(args.previous_dir).resolve() if args.previous_dir else None
    previous_version = args.previous_version
    do_delta = bool(
        previous_dir and previous_version and previous_dir.is_dir() and not args.no_delta
    )
    delta_tool = _load("make_delta") if do_delta else None

    platforms: dict[str, dict] = {}

    for platform, pattern in PLATFORMS.items():
        current = find_asset(assets, pattern)
        if current is None:
            print(f"aviso: sin asset para {platform} ({pattern})", file=sys.stderr)
            continue

        root = extract(current, work / f"{args.version}-{platform}")
        tree = app_tree(root, args.version)
        manifest_path = assets / f"manifest-{args.version}-{platform}.json"
        manifest_tool.main(
            ["--root", str(tree), "--version", args.version,
             "--out", str(manifest_path), "--quiet"]
        )

        entry: dict = {
            "asset": current.name,
            "sha256": sha256_file(current),
            "size": current.stat().st_size,
            "manifest": manifest_path.name,
            "manifest_sha256": sha256_file(manifest_path),
        }

        if do_delta:
            previous_asset = find_asset(previous_dir, pattern)
            if previous_asset is None:
                print(f"aviso: sin asset previo para {platform}", file=sys.stderr)
            else:
                prev_root = extract(
                    previous_asset, work / f"{previous_version}-{platform}"
                )
                prev_tree = app_tree(prev_root, previous_version)
                prev_manifest = work / f"manifest-{previous_version}-{platform}.json"
                manifest_tool.main(
                    ["--root", str(prev_tree), "--version", previous_version,
                     "--out", str(prev_manifest), "--quiet"]
                )
                payload_dir = work / f"payload-{previous_version}-{args.version}-{platform}"
                delta_json = assets / f"delta-{previous_version}-{args.version}-{platform}.json"
                code = delta_tool.main([
                    "--old-manifest", str(prev_manifest),
                    "--new-manifest", str(manifest_path),
                    "--old-root", str(prev_tree),
                    "--new-root", str(tree),
                    "--out-json", str(delta_json),
                    "--out-dir", str(payload_dir),
                ])
                if code != 0:
                    print(f"error: delta falló para {platform}", file=sys.stderr)
                    return code
                delta_zip = assets / f"delta-{previous_version}-{args.version}-{platform}.zip"
                shutil.make_archive(
                    str(delta_zip.with_suffix("")), "zip", root_dir=payload_dir
                )
                entry["delta"] = {
                    "from": previous_version,
                    "asset": delta_zip.name,
                    "sha256": sha256_file(delta_zip),
                    "size": delta_zip.stat().st_size,
                    "index_sha256": sha256_file(delta_json),
                }

        platforms[platform] = entry

    for platform, pattern in FULL_ASSETS.items():
        asset = find_asset(assets, pattern)
        if asset is None:
            print(f"aviso: sin asset para {platform} ({pattern})", file=sys.stderr)
            continue
        platforms[platform] = {
            "asset": asset.name,
            "sha256": sha256_file(asset),
            "size": asset.stat().st_size,
        }

    if not platforms:
        print("error: no se encontró ningún asset del release", file=sys.stderr)
        return 1

    base_url = (
        f"https://github.com/{args.repo}/releases/download/v{args.version}"
        if args.repo
        else ""
    )
    delta_base_url = args.delta_base_url.rstrip("/") or base_url
    latest = {
        "version": args.version,
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "notes_url": args.notes_url,
        "platforms": platforms,
    }
    for entry in latest["platforms"].values():
        entry["url"] = f"{base_url}/{entry['asset']}" if base_url else entry["asset"]
        if "delta" in entry:
            entry["delta"]["url"] = (
                f"{delta_base_url}/{entry['delta']['asset']}"
                if delta_base_url
                else entry["delta"]["asset"]
            )

    latest_path = assets / "latest.json"
    latest_path.write_text(json.dumps(latest, indent=2) + "\n", encoding="utf-8")

    secret = os.environ.get("MINISIGN_SECRET_KEY", "").strip()
    if secret:
        if not sign(latest_path, secret):
            print("error: no se pudo firmar latest.json", file=sys.stderr)
            return 1
        print("latest.json firmado con minisign")
    else:
        print("aviso: latest.json sin firmar (MINISIGN_SECRET_KEY no definido)", file=sys.stderr)

    total = sum(p["size"] for p in platforms.values())
    print(f"latest.json: {args.version}, {len(platforms)} plataformas, {total/1048576:.1f} MB")
    for name, entry in platforms.items():
        extra = ""
        if "delta" in entry:
            extra = f" · delta {entry['delta']['size']/1024:.0f} KB"
        print(f"  {name}: {entry['asset']} ({entry['size']/1048576:.1f} MB){extra}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
