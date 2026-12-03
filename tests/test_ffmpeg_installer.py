"""Pruebas unitarias para services/ffmpeg_installer.py y resolución de binarios gestionados."""

from __future__ import annotations

import hashlib
import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import httpx

from engine import download_paths
from services import ffmpeg_installer


def _build_fake_ffmpeg_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("ffmpeg-master-latest-win64-lgpl/bin/ffmpeg.exe", b"MZ-fake-ffmpeg")
        zf.writestr("ffmpeg-master-latest-win64-lgpl/bin/ffprobe.exe", b"MZ-fake-ffprobe")
        zf.writestr("ffmpeg-master-latest-win64-lgpl/bin/ffplay.exe", b"MZ-ignored")
        zf.writestr("ffmpeg-master-latest-win64-lgpl/LICENSE.txt", b"LGPL")
    return buf.getvalue()


class TestFfmpegInstaller(unittest.IsolatedAsyncioTestCase):
    async def test_install_ffmpeg_verifies_sha256_and_extracts_only_ffmpeg_ffprobe(self) -> None:
        archive_bytes = _build_fake_ffmpeg_zip()
        digest = hashlib.sha256(archive_bytes).hexdigest()
        asset = "ffmpeg-master-latest-win64-lgpl.zip"
        checksums = f"{digest}  {asset}\n"

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("checksums.sha256"):
                return httpx.Response(200, text=checksums)
            if request.url.path.endswith(asset):
                return httpx.Response(
                    200,
                    content=archive_bytes,
                    headers={"content-length": str(len(archive_bytes))},
                )
            return httpx.Response(404)

        transport = httpx.MockTransport(_handler)
        progress_events: list[tuple[int, int]] = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "bin"
            orig_dirs = list(download_paths._extra_bin_dirs)
            try:
                with (
                    mock.patch.object(ffmpeg_installer, "asset_name_for_platform", return_value=asset),
                    mock.patch.object(ffmpeg_installer, "ensure_config_dir"),
                    mock.patch.object(ffmpeg_installer, "_verify_binary", return_value=True),
                ):
                    res = await ffmpeg_installer.install_ffmpeg(
                        on_progress=lambda d, tot: progress_events.append((d, tot)),
                        transport=transport,
                        dest_dir=dest,
                    )
                self.assertTrue(res.ok, msg=res.error)
                self.assertTrue((dest / "ffmpeg.exe").is_file())
                self.assertTrue((dest / "ffprobe.exe").is_file())
                self.assertFalse((dest / "ffplay.exe").exists())
                self.assertTrue(progress_events)
            finally:
                download_paths._extra_bin_dirs[:] = orig_dirs
                download_paths.reset_ffmpeg_cache()

    async def test_install_ffmpeg_rejects_bad_sha256(self) -> None:
        archive_bytes = _build_fake_ffmpeg_zip()
        asset = "ffmpeg-master-latest-win64-lgpl.zip"
        checksums = f"{'0' * 64}  {asset}\n"

        def _handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("checksums.sha256"):
                return httpx.Response(200, text=checksums)
            return httpx.Response(200, content=archive_bytes)

        transport = httpx.MockTransport(_handler)
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "bin"
            with (
                mock.patch.object(ffmpeg_installer, "asset_name_for_platform", return_value=asset),
                mock.patch.object(ffmpeg_installer, "ensure_config_dir"),
            ):
                res = await ffmpeg_installer.install_ffmpeg(transport=transport, dest_dir=dest)
            self.assertFalse(res.ok)
            self.assertIn("SHA-256", res.error)
            self.assertFalse((dest / "ffmpeg.exe").exists())

    def test_managed_bin_dir_resolves_ffmpeg_and_zstd_without_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            bin_dir = Path(tmp) / "bin"
            bin_dir.mkdir()
            ff_name = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
            zs_name = "zstd.exe" if os.name == "nt" else "zstd"
            ff = bin_dir / ff_name
            zs = bin_dir / zs_name
            ff.write_bytes(b"#!/bin/sh\n")
            zs.write_bytes(b"#!/bin/sh\n")
            if os.name != "nt":
                ff.chmod(0o755)
                zs.chmod(0o755)

            orig_dirs = list(download_paths._extra_bin_dirs)
            try:
                download_paths._extra_bin_dirs.clear()
                download_paths.register_bin_dir(bin_dir)
                with mock.patch("engine.download_paths.shutil.which", return_value=None):
                    self.assertEqual(download_paths.resolve_ffmpeg_path(), str(ff))
                    self.assertEqual(download_paths.resolve_zstd_path(), str(zs))
                    self.assertTrue(download_paths.ffmpeg_available())
            finally:
                download_paths._extra_bin_dirs[:] = orig_dirs
                download_paths.reset_ffmpeg_cache()


if __name__ == "__main__":
    unittest.main()
