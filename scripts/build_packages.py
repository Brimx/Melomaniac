#!/usr/bin/env python3
"""Construye paquetes del sistema (.deb, .rpm y pacman) con nfpm.

Los paquetes instalan el árbol en /opt/melomaniac, un lanzador en
/usr/bin/melomaniac, el .desktop y el icono. Dejan `install_channel` con el
canal correspondiente para que el updater sepa que es una instalación
gestionada por el sistema y solo avise.

Uso::

    python scripts/build_packages.py --tree dist/Melomaniac --version 5.0.0 \
        --out-dir dist-release [--nfpm /ruta/a/nfpm]
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / "packaging"

DESCRIPTION = (
    "Gestor y reproductor de música para plataformas de streaming y "
    "biblioteca local: transfiere playlists entre YouTube Music, Apple Music "
    "y Spotify."
)

DEPENDS = {
    "deb": [
        "libgtk-3-0",
        "libegl1",
        "libgl1",
        "libgles2",
        "libasound2t64 | libasound2",
        "libx11-6",
        "libxkbcommon0",
        "ffmpeg",
        "zstd",
        "libmpv2 | libmpv1",
        "libgstreamer-plugins-base1.0-0",
        "libsecret-1-0",
        "ca-certificates",
        "fonts-noto-cjk",
    ],
    "rpm": ["gtk3", "mesa-libEGL", "mesa-libGL", "alsa-lib", "libX11", "libxkbcommon", "ffmpeg-free", "zstd", "mpv-libs", "gstreamer1-plugins-base", "libsecret", "ca-certificates", "google-noto-sans-cjk-vf-fonts"],
    "archlinux": ["gtk3", "mesa", "alsa-lib", "libx11", "libxkbcommon", "ffmpeg", "zstd", "mpv", "gst-plugins-base-libs", "libsecret", "ca-certificates", "noto-fonts-cjk"],
}

# «aur» es el identificador interno del canal pacman; el paquete se distribuye en GitHub.
CHANNEL = {"deb": "apt", "rpm": "dnf", "archlinux": "aur"}

TARGET = {
    "deb": "Melomaniac-v{version}-amd64.deb",
    "rpm": "Melomaniac-v{version}-x86_64.rpm",
    "archlinux": "melomaniac-bin-{version}-1-x86_64.pkg.tar.zst",
}


def config(fmt: str, version: str, tree: Path, channel_file: Path) -> dict:
    contents = [
        {"src": str(tree), "dst": "/opt/melomaniac"},
        {"src": str(PACKAGING / "melomaniac.sh"), "dst": "/usr/bin/melomaniac",
         "file_info": {"mode": 0o755}},
        {"src": str(PACKAGING / "melomaniac.desktop"),
         "dst": "/usr/share/applications/melomaniac.desktop"},
        {"src": str(channel_file), "dst": "/opt/melomaniac/install_channel"},
    ]
    icon = ROOT / "resources" / "icon.png"
    if icon.is_file():
        contents.append({
            "src": str(icon),
            "dst": "/usr/share/icons/hicolor/256x256/apps/melomaniac.png",
        })

    data = {
        "name": "melomaniac-bin" if fmt == "archlinux" else "melomaniac",
        "arch": "amd64" if fmt == "deb" else "x86_64",
        "platform": "linux",
        "version": version,
        "section": "sound",
        "priority": "optional",
        "maintainer": "Brimx <santi00nn@gmail.com>",
        "description": DESCRIPTION,
        "vendor": "Melomaniac",
        "homepage": "https://github.com/Brimx/Melomaniac",
        "license": "GPL-3.0-only",
        "depends": DEPENDS[fmt],
        "contents": contents,
    }
    if fmt == "archlinux":
        data["release"] = "1"
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, help="árbol onedir compilado")
    parser.add_argument("--version", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--nfpm", default=shutil.which("nfpm") or "nfpm")
    parser.add_argument("--formats", default="deb,rpm,archlinux")
    args = parser.parse_args(argv)

    tree = Path(args.tree).resolve()
    if not tree.is_dir():
        print(f"error: no existe el árbol {tree}", file=sys.stderr)
        return 2
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    version = args.version.lstrip("v")

    formats = [f.strip() for f in args.formats.split(",") if f.strip()]
    with tempfile.TemporaryDirectory(prefix="nfpm-") as tmp:
        tmp_path = Path(tmp)
        for fmt in formats:
            if fmt not in DEPENDS:
                print(f"error: formato desconocido {fmt}", file=sys.stderr)
                return 2

            channel_file = tmp_path / f"channel-{fmt}"
            channel_file.write_text(CHANNEL[fmt] + "\n", encoding="utf-8")
            cfg = config(fmt, version, tree, channel_file)
            cfg_path = tmp_path / f"nfpm-{fmt}.yaml"
            # JSON es un subconjunto de YAML: nfpm lo parsea igual y evitamos
            # depender de PyYAML en el runner.
            cfg_path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")

            target = out_dir / TARGET[fmt].format(version=version)
            result = subprocess.run(
                [args.nfpm, "package", "--config", str(cfg_path),
                 "--packager", fmt, "--target", str(target)],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                print(f"error: nfpm falló para {fmt}\n{result.stderr}", file=sys.stderr)
                return result.returncode
            print(f"{target.name}  ({target.stat().st_size / 1048576:.1f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
