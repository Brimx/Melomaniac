"""services/ffmpeg_installer.py — Instalación bajo demanda de FFmpeg (LGPL).

Descarga una build estática LGPL de BtbN/FFmpeg-Builds, verifica su SHA-256
contra ``checksums.sha256``, extrae únicamente ``ffmpeg`` (y ``ffprobe``) en
``CONFIG_DIR/bin`` y valida el ejecutable con ``ffmpeg -version``.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from core.config import APP_VERSION, REPO_URL
from core.platform import is_android
from engine.download_paths import register_bin_dir, reset_ffmpeg_cache
from services import settings_store
from services.authentication import CONFIG_DIR, ensure_config_dir

_BTBN_BASE = "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest"
_CHECKSUMS_URL = f"{_BTBN_BASE}/checksums.sha256"

_ASSETS: dict[tuple[str, str], str] = {
    ("win32", "amd64"): "ffmpeg-master-latest-win64-lgpl.zip",
    ("linux", "amd64"): "ffmpeg-master-latest-linux64-lgpl.tar.xz",
}


@dataclass(frozen=True)
class FfmpegInstallResult:
    ok: bool
    path: str = ""
    error: str = ""


def managed_bin_dir() -> Path:
    """Directorio gestionado donde Melomaniac guarda binarios auxiliares."""
    return Path(CONFIG_DIR) / "bin"


def register_managed_bin_dir() -> Path:
    """Registra ``CONFIG_DIR/bin`` en el resolvedor de ``engine.download_paths``."""
    target = managed_bin_dir()
    register_bin_dir(target)
    return target


def _normalized_arch() -> str:
    machine = (platform.machine() or "").lower()
    if machine in ("x86_64", "amd64", "x64"):
        return "amd64"
    if machine in ("aarch64", "arm64"):
        return "arm64"
    return machine


def asset_name_for_platform(
    *,
    plat: str | None = None,
    arch: str | None = None,
) -> str | None:
    """Devuelve el nombre de archivo de BtbN para la plataforma actual o ``None``."""
    if plat is None and is_android():
        return None
    p = plat if plat is not None else sys.platform
    a = arch if arch is not None else _normalized_arch()
    if p.startswith("linux"):
        p = "linux"
    return _ASSETS.get((p, a))


def can_auto_install_ffmpeg() -> bool:
    if is_android():
        return False
    return asset_name_for_platform() is not None


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def ffmpeg_auto_install_due() -> bool:
    """Si toca intentar la instalación automática al arrancar.

    Requiere plataforma soportada y que el último intento automático no
    haya fallado hoy (evita repetir descarga y aviso en cada arranque).
    """
    if not can_auto_install_ffmpeg():
        return False
    return settings_store.get_ffmpeg_auto_install_fail_date() != _today()


def record_ffmpeg_auto_install_failed() -> None:
    """Marca que la instalación automática de hoy ya falló."""
    settings_store.set_ffmpeg_auto_install_fail_date(_today())


def _parse_checksum(checksums_text: str, asset_name: str) -> str:
    for line in checksums_text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == asset_name:
            return parts[0].lower()
    return ""


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _extract_binaries(archive: Path, dest_dir: Path, *, is_windows: bool) -> Path | None:
    wanted = {"ffmpeg.exe", "ffprobe.exe"} if is_windows else {"ffmpeg", "ffprobe"}
    dest_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_path: Path | None = None

    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                base = Path(info.filename).name
                if base.lower() not in wanted:
                    continue
                out_file = dest_dir / base
                tmp_file = dest_dir / f".{base}.tmp"
                with zf.open(info, "r") as src, tmp_file.open("wb") as dst:
                    shutil.copyfileobj(src, dst, length=1 << 20)
                os.replace(tmp_file, out_file)
                if base.lower().startswith("ffmpeg"):
                    ffmpeg_path = out_file
    else:
        with tarfile.open(archive, "r:*") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                base = Path(member.name).name
                if base not in wanted:
                    continue
                extracted = tf.extractfile(member)
                if extracted is None:
                    continue
                out_file = dest_dir / base
                tmp_file = dest_dir / f".{base}.tmp"
                with extracted, tmp_file.open("wb") as dst:
                    shutil.copyfileobj(extracted, dst, length=1 << 20)
                tmp_file.chmod(tmp_file.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                os.replace(tmp_file, out_file)
                if base == "ffmpeg":
                    ffmpeg_path = out_file

    return ffmpeg_path


def _verify_binary(ffmpeg_path: Path) -> bool:
    kwargs: dict = {"capture_output": True, "timeout": 10}
    if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        res = subprocess.run([str(ffmpeg_path), "-version"], **kwargs)
        return res.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


_inflight_install: asyncio.Task | None = None


async def install_ffmpeg(
    *,
    on_progress: Callable[[int, int], None] | None = None,
    timeout_s: float = 300.0,
    transport: httpx.AsyncBaseTransport | None = None,
    dest_dir: Path | None = None,
) -> FfmpegInstallResult:
    """Instala FFmpeg compartiendo una descarga ya en curso si la hay.

    El arranque automático y los botones manuales pueden coincidir; sin
    esto descargarían dos veces el mismo archivo hacia el mismo destino.
    """
    global _inflight_install
    if _inflight_install is not None and not _inflight_install.done():
        return await asyncio.shield(_inflight_install)
    task = asyncio.ensure_future(
        _install_ffmpeg_impl(
            on_progress=on_progress,
            timeout_s=timeout_s,
            transport=transport,
            dest_dir=dest_dir,
        )
    )
    _inflight_install = task
    try:
        return await task
    finally:
        if _inflight_install is task:
            _inflight_install = None


async def _install_ffmpeg_impl(
    *,
    on_progress: Callable[[int, int], None] | None = None,
    timeout_s: float = 300.0,
    transport: httpx.AsyncBaseTransport | None = None,
    dest_dir: Path | None = None,
) -> FfmpegInstallResult:
    """Descarga, verifica e instala FFmpeg LGPL en ``CONFIG_DIR/bin``."""
    if is_android():
        return FfmpegInstallResult(
            ok=False,
            error="Instalación automática de FFmpeg no disponible en Android.",
        )
    asset = asset_name_for_platform()
    if not asset:
        return FfmpegInstallResult(
            ok=False,
            error="Instalación automática de FFmpeg no soportada en esta arquitectura.",
        )

    ensure_config_dir()
    target_dir = dest_dir if dest_dir is not None else managed_bin_dir()
    headers = {"User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})"}
    asset_url = f"{_BTBN_BASE}/{asset}"

    with tempfile.TemporaryDirectory(prefix="melomaniac-ffmpeg-") as tmp:
        archive_path = Path(tmp) / asset
        try:
            async with httpx.AsyncClient(
                timeout=timeout_s,
                follow_redirects=True,
                headers=headers,
                transport=transport,
            ) as client:
                cs_resp = await client.get(_CHECKSUMS_URL)
                cs_resp.raise_for_status()
                expected_sha = _parse_checksum(cs_resp.text, asset)
                if not expected_sha:
                    return FfmpegInstallResult(
                        ok=False,
                        error="No se encontró la firma SHA-256 de FFmpeg.",
                    )

                async with client.stream("GET", asset_url) as resp:
                    resp.raise_for_status()
                    total = int(resp.headers.get("content-length") or 0)
                    done = 0
                    with archive_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(chunk_size=1 << 16):
                            fh.write(chunk)
                            done += len(chunk)
                            if callable(on_progress):
                                try:
                                    on_progress(done, total)
                                except Exception:
                                    pass
        except httpx.HTTPError as exc:
            return FfmpegInstallResult(ok=False, error=f"Error de red al descargar FFmpeg: {exc}")
        except Exception as exc:  # noqa: BLE001
            return FfmpegInstallResult(ok=False, error=f"Error al descargar FFmpeg: {exc}")

        actual_sha = await asyncio.to_thread(_sha256_file, archive_path)
        if actual_sha != expected_sha:
            return FfmpegInstallResult(
                ok=False,
                error="La verificación SHA-256 de FFmpeg no coincide.",
            )

        is_win = asset.endswith(".zip")
        try:
            ffmpeg_path = await asyncio.to_thread(
                _extract_binaries, archive_path, target_dir, is_windows=is_win
            )
        except Exception as exc:  # noqa: BLE001
            return FfmpegInstallResult(ok=False, error=f"No se pudo extraer FFmpeg: {exc}")

        if ffmpeg_path is None or not ffmpeg_path.is_file():
            return FfmpegInstallResult(ok=False, error="El paquete no contenía el binario de FFmpeg.")

        valid = await asyncio.to_thread(_verify_binary, ffmpeg_path)
        if not valid:
            try:
                ffmpeg_path.unlink(missing_ok=True)
            except OSError:
                pass
            return FfmpegInstallResult(ok=False, error="FFmpeg instalado no respondió correctamente.")

    register_bin_dir(target_dir)
    reset_ffmpeg_cache()
    return FfmpegInstallResult(ok=True, path=str(ffmpeg_path))


__all__ = [
    "FfmpegInstallResult",
    "asset_name_for_platform",
    "can_auto_install_ffmpeg",
    "ffmpeg_auto_install_due",
    "install_ffmpeg",
    "record_ffmpeg_auto_install_failed",
    "managed_bin_dir",
    "register_managed_bin_dir",
]
