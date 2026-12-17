"""Stage the Ubuntu 22.04 Flet client and its media runtime in the AppDir."""

import os
import re
import shutil
import subprocess
import tarfile
from pathlib import Path


SYSTEM_LIB_DIR = Path("/usr/lib/x86_64-linux-gnu")
GSTREAMER_PACKAGES = (
    "libgstreamer1.0-0",
    "gstreamer1.0-plugins-base",
    "gstreamer1.0-plugins-good",
    "gstreamer1.0-alsa",
    "gstreamer1.0-libav",
    "gstreamer1.0-pulseaudio",
)
# Active entries from AppImage/pkg2appimage excludelist at 15a64c20dc23a0154622ba25829364323903b6b5.
APPIMAGE_EXCLUDED_LIBRARIES = set("""
    ld-linux.so.2 ld-linux-x86-64.so.2 libanl.so.1 libBrokenLocale.so.1 libcidn.so.1
    libc.so.6 libdl.so.2 libm.so.6 libmvec.so.1 libnss_compat.so.2 libnss_dns.so.2
    libnss_files.so.2 libnss_hesiod.so.2 libnss_nisplus.so.2 libnss_nis.so.2
    libpthread.so.0 libresolv.so.2 librt.so.1 libthread_db.so.1 libutil.so.1
    libGL.so.1 libEGL.so.1 libGLdispatch.so.0 libGLX.so.0 libOpenGL.so.0
    libdrm.so.2 libglapi.so.0 libgbm.so.1 libxcb.so.1 libX11.so.6 libX11-xcb.so.1
    libwayland-client.so.0 libxcb-dri3.so.0 libxcb-dri2.so.0 libasound.so.2
    libfontconfig.so.1 libfreetype.so.6 libharfbuzz.so.0 libcom_err.so.2 libexpat.so.1
    libgcc_s.so.1 libgpg-error.so.0 libICE.so.6 libSM.so.6 libusb-1.0.so.0 libuuid.so.1
    libz.so.1 libjack.so.0 libpipewire-0.3.so.0 libfribidi.so.0 libgmp.so.10 libstdc++.so.6
""".split())
# Keep GTK and the graphics/audio driver interfaces on the host, together with
# their transitive dependencies, so the bundled client can use host drivers.
HOST_LIBRARIES = (
    "libgtk-3.so.0",
    "libGL.so.1",
    "libEGL.so.1",
    "libGLESv2.so.2",
    "libgbm.so.1",
    "libasound.so.2",
    "libstdc++.so.6",
)
# JPEG .8 was on the Jammy GTK stack; libmpv powers desktop audio in light flavor.
BUNDLED_MEDIA_ABIS = {"libjpeg.so.8", "libmpv.so.1"}

# ABIs estables que el cliente necesita y que una distro mínima puede no
# traer: en Ubuntu llegan transitivas con GTK, pero el cliente las enlaza
# directamente y el loader las exige antes de buscar en el host.
BUNDLED_ALWAYS = BUNDLED_MEDIA_ABIS | {"libbsd.so.0", "libmd.so.0"}

FLET_LAUNCHER = """#!/bin/sh
set -eu
client_dir=$(dirname -- "$(readlink -f -- "$0")")
runtime_dir="$MELOMANIAC_DESKTOP_LIBRARY_PATH"
# PyInstaller's libraries can override newer C++ libraries required by Mesa.
export LD_LIBRARY_PATH="$runtime_dir${MELOMANIAC_HOST_LIBRARY_PATH:+:$MELOMANIAC_HOST_LIBRARY_PATH}"
export GST_PLUGIN_SYSTEM_PATH_1_0="$runtime_dir/gstreamer-1.0"
export GST_PLUGIN_SCANNER="$runtime_dir/gst-plugin-scanner"
exec "$client_dir/flet-bin" "$@"
"""


def linked_libraries(binaries: list[Path], library_dir: Path) -> dict[str, Path]:
    env = {**os.environ, "LC_ALL": "C", "LD_LIBRARY_PATH": str(library_dir)}
    output = subprocess.check_output(["ldd", *binaries], env=env, text=True)
    missing = sorted(set(re.findall(r"^\s*(\S+) => not found$", output, re.MULTILINE)))
    if missing:
        raise RuntimeError(f"Faltan bibliotecas en el entorno de compilación: {', '.join(missing)}")
    matches = re.findall(r"^\s*(\S+) => (/.+?) \(0x", output, re.MULTILINE)
    return {name: Path(path) for name, path in matches}


def copy_package_notices(files: list[Path], destination: Path) -> None:
    """Record the Ubuntu source package and copyright for each bundled OS library."""
    paths = sorted({str(file.resolve()) for file in files})
    legacy_paths = [path.removeprefix("/usr") for path in paths if path.startswith("/usr/lib/")]
    owners = subprocess.run(
        ["dpkg-query", "-S", *paths, *legacy_paths],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    ).stdout
    packages = set()
    owned_paths = set()
    for line in owners.splitlines():
        names, _, path = line.partition(": ")
        if path:
            owned_paths.add(str(Path(path).resolve()))
            packages.update(name.split(":")[0] for name in names.split(", "))
    if unowned := set(paths) - owned_paths:
        raise RuntimeError(f"Bibliotecas sin paquete de origen: {', '.join(sorted(unowned))}")

    destination.mkdir()
    versions = subprocess.check_output(
        [
            "dpkg-query", "-W",
            "-f=${Package}\\t${Version}\\t${source:Package}\\t${source:Version}\\n",
            *sorted(packages),
        ],
        text=True,
    )
    (destination / "packages.tsv").write_text(
        "package\tversion\tsource_package\tsource_version\n" + versions,
        encoding="utf-8",
    )
    for package in sorted(packages):
        shutil.copyfile(Path("/usr/share/doc") / package / "copyright", destination / f"{package}.txt")


def _find_flet_linux_archive(appdir: Path) -> tuple[Path, Path]:
    internal = appdir / "usr/bin/_internal"
    for pkg in ("flet_desktop_light", "flet_desktop"):
        archives = internal / pkg / "app"
        if not archives.is_dir():
            continue
        preferred = archives / "flet-linux-ubuntu22.04-amd64.tar.gz"
        if preferred.is_file():
            return archives, preferred
        matches = sorted(archives.glob("flet-linux-*.tar.gz"))
        if matches:
            return archives, matches[0]
    raise FileNotFoundError(f"No se encontró el archivo cliente Flet Linux en {internal}")


def bundle_desktop_runtime(appdir: Path) -> None:
    archives, archive = _find_flet_linux_archive(appdir)
    with tarfile.open(archive) as bundled:
        bundled.extractall(appdir / "usr/libexec", filter="data")
    client = appdir / "usr/libexec/flet"
    library_dir = client / "lib"
    runtime = appdir / "usr/lib/melomaniac-desktop"
    runtime.mkdir(parents=True, exist_ok=True)

    # Incluye libmpv del sistema directamente para que el cliente light también
    # empaquete libmpv y sus dependencias transitivas dentro del AppImage.
    mpv_candidates = [
        SYSTEM_LIB_DIR / name
        for name in ("libmpv.so.2", "libmpv.so.1")
        if (SYSTEM_LIB_DIR / name).exists()
    ]
    extra_roots = list(mpv_candidates)
    jpeg_lib = SYSTEM_LIB_DIR / "libjpeg.so.8"
    if jpeg_lib.exists():
        extra_roots.append(jpeg_lib)

    host_libraries = linked_libraries([SYSTEM_LIB_DIR / name for name in HOST_LIBRARIES], library_dir)
    dependencies = linked_libraries([client / "flet", *extra_roots], library_dir)
    for root_lib in extra_roots:
        dependencies.setdefault(root_lib.name, root_lib.resolve())
    host_sonames = (host_libraries.keys() | set(HOST_LIBRARIES)) - BUNDLED_ALWAYS
    host_sonames.update(APPIMAGE_EXCLUDED_LIBRARIES)
    bundled_libraries = {
        name: path for name, path in dependencies.items()
        if name not in host_sonames and not path.is_relative_to(library_dir)
    }
    required_mpv = {"libmpv.so.2", "libmpv.so.1"}
    if not (required_mpv & bundled_libraries.keys()):
        raise RuntimeError("El AppImage quedaría sin libmpv")
    for name, path in bundled_libraries.items():
        shutil.copyfile(path, runtime / name)
    copy_package_notices(list(bundled_libraries.values()), runtime / "notices")

    executable = client / "flet"
    executable.rename(client / "flet-bin")
    executable.write_text(FLET_LAUNCHER, encoding="utf-8")
    executable.chmod(0o755)
    for archive_file in archives.glob("flet-linux-*.tar.gz*"):
        archive_file.unlink()
