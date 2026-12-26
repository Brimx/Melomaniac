"""Compila y audita un APK Android desde un árbol temporal sin credenciales."""

from __future__ import annotations

import argparse
import base64
import csv
import hashlib
import io
import json
import time
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen
from zipfile import ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parent.parent
UPDATE_ID = "com.brimx.melomaniac"
TEST_ID = f"{UPDATE_ID}.test"
PYTHON_VERSION = "3.14"
BUILD_TOOLS = "36.0.0"
NDK_VERSION = "28.2.13676358"
WHEEL_VERSION = "1.2.8+android.1"
WHEEL_NAME = f"spotapi-{WHEEL_VERSION}-py3-none-any.whl"
UPSTREAM_WHEEL = (
    "https://files.pythonhosted.org/packages/3e/ff/"
    "0491c208050d5aaab26ede9df11e4e8ff2e1cc0cf0421c8e18deff37c974/"
    "spotapi-1.2.8-py3-none-any.whl"
)
UPSTREAM_SHA256 = "dc5716b215ef207b97249a70347965981c30102899dbe727b1b5f1e643ba179e"
# Sdist correspondiente: https://pypi.org/project/SpotAPI/1.2.8/#files
_SIGNING_ENV = (
    "FLET_ANDROID_SIGNING_KEY_STORE",
    "FLET_ANDROID_SIGNING_KEY_STORE_PASSWORD",
    "FLET_ANDROID_SIGNING_KEY_PASSWORD",
    "FLET_ANDROID_SIGNING_KEY_ALIAS",
)


def _replace(source: bytes, original: str, replacement: str) -> bytes:
    if b"\r\n" in source:
        original = original.replace("\n", "\r\n")
        replacement = replacement.replace("\n", "\r\n")
    original_bytes = original.encode()
    if source.count(original_bytes) != 1:
        raise ValueError(f"El parche de SpotAPI no coincide: {original!r}")
    return source.replace(original_bytes, replacement.encode(), 1)


def build_spotapi_wheel(destination: Path, source: bytes) -> Path:
    """Parche reproducible del wheel oficial; conserva la fuente y licencia GPL-3.0."""
    if hashlib.sha256(source).hexdigest() != UPSTREAM_SHA256:
        raise ValueError("SHA-256 incorrecto en el wheel original de SpotAPI")
    with ZipFile(io.BytesIO(source)) as original:
        files = {name: original.read(name) for name in original.namelist() if not name.endswith("/")}

    request = "spotapi/http/request.py"
    files[request] = _replace(
        files[request],
        "from curl_cffi.requests import Response as TLSResponse\n"
        "from curl_cffi.requests import Session\n"
        "from curl_cffi.requests.exceptions import RequestException",
        "from requests import Response as TLSResponse, Session\n"
        "from requests.exceptions import RequestException",
    )
    files[request] = _replace(
        files[request],
        "TLS-HTTP Client implementation wrapped around the curl_cffi library.\n\n"
        "    This is fully undetected by Spotify.com.",
        "Requests transport for SpotAPI on Android.",
    )
    files[request] = _replace(
        files[request], "super().__init__(impersonate=profile)",
        "super().__init__()\n        self.impersonate = profile",
    )
    data = "spotapi/http/data.py"
    files[data] = _replace(
        files[data], "from curl_cffi.requests import Response as TLSResponse",
        "TLSResponse = StdResponse",
    )
    for path, profile in (("types/data.py", "chrome120"), ("data/data.py", "chrome_120")):
        name = f"spotapi/{path}"
        client = f'TLSClient("{profile}", "", auto_retries=3)'
        files[name] = _replace(
            files[name], f"field(default={client})", f"field(default_factory=lambda: {client})",
        )

    old_dist = "spotapi-1.2.8.dist-info/"
    new_dist = f"spotapi-{WHEEL_VERSION}.dist-info/"
    metadata = old_dist + "METADATA"
    files[metadata] = _replace(files[metadata], "Version: 1.2.8\n", f"Version: {WHEEL_VERSION}\n")
    files[metadata] = _replace(files[metadata], "Requires-Dist: curl_cffi\n", "")
    del files[old_dist + "RECORD"]
    files = {name.replace(old_dist, new_dist, 1): data for name, data in files.items()}

    record = io.StringIO(newline="")
    rows = csv.writer(record, lineterminator="\n")
    for name, data in sorted(files.items()):
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip("=")
        rows.writerow((name, f"sha256={digest}", len(data)))
    rows.writerow((new_dist + "RECORD", "", ""))
    files[new_dist + "RECORD"] = record.getvalue().encode()

    destination.mkdir(parents=True, exist_ok=True)
    wheel = destination / WHEEL_NAME
    with ZipFile(wheel, "w") as patched:
        for name, data in sorted(files.items()):
            entry = ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            patched.writestr(entry, data)
    return wheel


def stage_project(project: Path) -> None:
    """Copia el árbol de la aplicación y sus extensiones, sin archivos ignorados."""
    tracked = subprocess.check_output([
        "git", "ls-files", "--cached", "--others", "--exclude-standard", "-z",
        "--", "app.py", "LICENSE", "pyproject.toml",
        "assets", "core", "engine", "extensions", "resources", "services", "ui",
    ], cwd=ROOT)
    for name in os.fsdecode(tracked).split("\0"):
        if name and (ROOT / name).is_file():
            target = project / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, target)
    (project / "assets").mkdir(exist_ok=True)
    shutil.copy2(project / "resources" / "icon.png", project / "assets" / "icon.png")
    shutil.copy2(project / "resources" / "icon.png", project / "assets" / "splash_android.png")


def _check_elf(path: str, data: bytes, readelf: str, temporary: Path) -> None:
    temporary.write_bytes(data)
    headers = subprocess.check_output([readelf, "-lW", str(temporary)], text=True)
    alignments = [
        int(line.split()[-1], 16) for line in headers.splitlines()
        if line.lstrip().startswith("LOAD ")
    ]
    if not alignments or min(alignments) < 16 * 1024:
        raise ValueError(f"ELF incompatible con páginas de 16 KiB: {path}")


def _report_names(
    archive: ZipFile, prefix: str = "", readelf: str | None = None, temporary: Path | None = None,
):
    for item in archive.infolist():
        if item.is_dir():
            continue
        path = prefix + item.filename
        yield path
        with archive.open(item) as stream:
            header = stream.read(4)
            if header == b"PK\x03\x04":
                with ZipFile(io.BytesIO(header + stream.read())) as nested:
                    yield from _report_names(nested, path + "!/", readelf, temporary)
            elif header == b"\x7fELF" and readelf and temporary:
                _check_elf(path, header + stream.read(), readelf, temporary)


def audit_contents(apk: Path, readelf: str | None = None) -> None:
    with tempfile.TemporaryDirectory(prefix="melomaniac-audit-") as work, ZipFile(apk) as archive:
        paths = set(_report_names(archive, readelf=readelf, temporary=Path(work) / "library.so"))
    for path in sorted(paths):
        # yt-dlp distribuye su adaptador opcional incluso sin la biblioteca.
        if path.endswith(("/yt_dlp/networking/_curlcffi.pyc", "/yt_dlp/networking/_curlcffi.py")):
            continue
        if re.search(r"curl[-_]?cffi|libcurl", path, re.IGNORECASE):
            raise ValueError(f"El APK contiene curl: {path}")
    required = (
        "flet_auth_webview",
        "flet_media_session",
        "flet_media3_audio",
        "flet_indexed_stack",
        "flet_track_list",
        "spotapi",
        "yt_dlp",
        "certifi",
    )
    for package in required:
        if not any(re.search(rf"(?:^|[/!]){package}/", path) for path in paths):
            raise ValueError(f"No se encontró {package} en el APK")
    if not any(f"spotapi-{WHEEL_VERSION}.dist-info/METADATA" in path for path in paths):
        raise ValueError("El APK no contiene el wheel Android de SpotAPI")
    print(f"Inventario APK auditado ({len(paths)} archivos y entradas anidadas)")


def _sdk_root() -> Path:
    sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if sdk:
        return Path(sdk)
    if os.name == "nt" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "Android" / "Sdk"
    return Path.home() / "Android" / "Sdk"


def _sdk_tool(name: str, pattern: str) -> str:
    root = _sdk_root()
    suffix = {"apksigner": ".bat", "apkanalyzer": ".bat", "zipalign": ".exe", "llvm-readelf": ".exe"}
    for folder in sorted(root.glob(pattern), reverse=True):
        candidate = folder / (name + (suffix[name] if os.name == "nt" else ""))
        if candidate.is_file():
            return str(candidate)
    if path := shutil.which(name):
        return path
    raise FileNotFoundError(f"No se encontró {name} en el SDK de Android")


def audit_apk(apk: Path, package_id: str, version_code: int, expected_cert: str | None) -> str:
    analyzer = _sdk_tool("apkanalyzer", "cmdline-tools/*/bin")
    signer = _sdk_tool("apksigner", f"build-tools/{BUILD_TOOLS}")
    zipalign = _sdk_tool("zipalign", f"build-tools/{BUILD_TOOLS}")
    readelf = _sdk_tool("llvm-readelf", f"ndk/{NDK_VERSION}/toolchains/llvm/prebuilt/*/bin")
    audit_contents(apk, readelf=readelf)

    actual_id = subprocess.check_output(
        [analyzer, "manifest", "application-id", str(apk)], text=True,
    ).strip()
    actual_code = subprocess.check_output(
        [analyzer, "manifest", "version-code", str(apk)], text=True,
    ).strip()
    if (actual_id, actual_code) != (package_id, str(version_code)):
        raise ValueError(f"Manifiesto inesperado: {actual_id}, versionCode {actual_code}")
    signature = subprocess.check_output(
        [signer, "verify", "--verbose", "--print-certs", str(apk)], text=True,
    )
    fingerprints = re.findall(r"^Signer #\d+ certificate SHA-256 digest:\s*([\da-fA-F]{64})", signature, re.M)
    if len(fingerprints) != 1 or (expected_cert and fingerprints[0].lower() != expected_cert):
        raise ValueError("La firma del APK no coincide con el certificado estable configurado")
    subprocess.run([zipalign, "-c", "-P", "16", "4", str(apk)], check=True)
    print(f"APK verificado: {actual_id}, versionCode {actual_code}, certificado {fingerprints[0]}")
    return fingerprints[0].lower()


def candidate_code() -> int:
    """Segundos desde 2020 UTC. CI serializa las compilaciones, incluidos reintentos."""
    return int(time.time()) - 1_577_836_800


def build_apk(
    output: Path, arch: str, version: str, version_code: int, expected_cert: str | None,
) -> Path:
    env = os.environ.copy()
    package_id = UPDATE_ID if expected_cert else TEST_ID
    if expected_cert:
        expected_cert = expected_cert.replace(":", "").lower()
        if not re.fullmatch(r"[\da-f]{64}", expected_cert):
            raise ValueError("Configura la huella SHA-256 completa del certificado Android estable")
        if not all(env.get(key) for key in _SIGNING_ENV):
            raise ValueError("Falta la configuración de firma estable de Android")
    else:
        for key in _SIGNING_ENV:
            env.pop(key, None)

    with tempfile.TemporaryDirectory(prefix="melomaniac-android-") as workspace:
        project = Path(workspace) / "project"
        stage_project(project)
        with urlopen(UPSTREAM_WHEEL, timeout=60) as source:
            wheel = build_spotapi_wheel(Path(workspace) / "android-wheels", source.read())
        print(f"{wheel.name} SHA-256 {hashlib.sha256(wheel.read_bytes()).hexdigest()}", flush=True)
        build_output = Path(workspace) / "apk"
        command = [
            sys.executable, "-m", "flet_cli.cli", "build", "apk", "--arch", arch,
            "--python-version", PYTHON_VERSION, "--bundle-id", package_id,
            "--build-version", version, "--build-number", str(version_code),
            "--output", str(build_output), "--yes",
        ]
        if not expected_cert:
            command.extend(("--deep-linking-scheme", "melomaniac-test"))
        subprocess.run(command, cwd=project, env=env, check=True)
        apks = sorted(build_output.glob("*.apk"))
        if len(apks) != 1:
            raise ValueError(f"Se esperaba un APK para {arch}. Se obtuvieron {len(apks)}")
        fingerprint = audit_apk(apks[0], package_id, version_code, expected_cert)
        if os.environ.get("GITHUB_ACTIONS") == "true":
            # Artefacto de CI separado del directorio que consume el updater.
            report = {
                "commit": os.environ["GITHUB_SHA"], "package": package_id,
                "version": version, "versionCode": version_code, "abi": arch,
                "certificate_sha256": fingerprint,
                "apk_sha256": hashlib.sha256(apks[0].read_bytes()).hexdigest(),
                "checks": {"signature": "ok", "alignment": "ok", "without_curl": "ok"},
                "device": dict.fromkeys(
                    ["upgrade", "sessions", "background_audio", "controls", "downloads", "transfers"],
                    "pending",
                ),
            }
            path = Path(os.environ["RUNNER_TEMP"]) / "android-candidate.json"
            path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        return Path(shutil.copy2(apks[0], output))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel-dir", type=Path, help="Genera solo el wheel Android de SpotAPI")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--arch", choices=("arm64-v8a", "x86_64"), default="arm64-v8a")
    parser.add_argument("--version")
    parser.add_argument("--version-code", type=int)
    parser.add_argument("--stable", action="store_true", help="Compila con el certificado estable")
    args = parser.parse_args()
    if args.wheel_dir:
        with urlopen(UPSTREAM_WHEEL, timeout=60) as source:
            print(build_spotapi_wheel(args.wheel_dir, source.read()))
        return
    if not args.output or not args.version:
        parser.error("--output y --version son obligatorios para compilar un APK")
    if args.stable and args.version_code is None:
        parser.error("--stable requiere un --version-code reservado")
    version_code = args.version_code if args.version_code is not None else candidate_code()
    if not 1 <= version_code <= 2_100_000_000:
        parser.error("--version-code fuera de rango")
    certificate = os.environ.get("ANDROID_CERT_SHA256", "").strip() if args.stable else None
    if args.stable and not certificate:
        parser.error("--stable requiere ANDROID_CERT_SHA256")
    print(build_apk(args.output, args.arch, args.version, version_code, certificate))


if __name__ == "__main__":
    main()
