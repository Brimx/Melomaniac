"""Rutas de descarga: carpeta de música y nunca Program Files."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from engine import download_paths
from engine.download_paths import resolve_download_dir


class ResolveDownloadDirTests(unittest.TestCase):
    def test_installed_windows_uses_music_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            appdata = root / "AppData" / "Roaming"
            install_dir = root / "Program Files" / "Melomaniac" / "versions" / "5.14.1"
            for folder in (home / "Music", appdata, install_dir):
                folder.mkdir(parents=True)

            with (
                patch.dict(os.environ, {"APPDATA": str(appdata), "MELOMANIAC_CONFIG_DIR": ""}, clear=False),
                patch.object(sys, "frozen", True, create=True),
                patch.object(download_paths, "_music_dir", return_value=home / "Music"),
                patch.object(Path, "home", return_value=home),
                patch("os.getcwd", return_value=str(install_dir)),
            ):
                target = resolve_download_dir()
                self.assertFalse(
                    target == install_dir or install_dir in target.parents,
                    f"Descargas dentro del instalador: {target}",
                )
                self.assertEqual(target, home / "Music" / "Melomaniac")
                self.assertTrue(target.is_dir())

    def test_existing_documents_downloads_are_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            previous = home / "Documentos" / "Melomaniac" / "Descargas"
            previous.mkdir(parents=True)
            (home / "Music").mkdir()

            with (
                patch.object(download_paths, "_music_dir", return_value=home / "Music"),
                patch.object(Path, "home", return_value=home),
            ):
                self.assertEqual(resolve_download_dir(), previous)

    def test_frozen_windows_falls_back_to_appdata_when_music_unwritable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            appdata = root / "AppData" / "Roaming"
            install_dir = root / "Program Files" / "Melomaniac" / "versions" / "5.14.1"
            music = home / "Music"
            for folder in (music, appdata, install_dir):
                folder.mkdir(parents=True)
            real_mkdir = Path.mkdir

            def _mkdir(self: Path, *args, **kwargs):
                if self == music / "Melomaniac" or music / "Melomaniac" in self.parents:
                    raise PermissionError(5, "Acceso denegado", str(self))
                return real_mkdir(self, *args, **kwargs)

            with (
                patch.dict(os.environ, {"APPDATA": str(appdata), "MELOMANIAC_CONFIG_DIR": ""}, clear=False),
                patch.object(sys, "frozen", True, create=True),
                patch.object(sys, "platform", "win32"),
                patch.object(download_paths, "_music_dir", return_value=music),
                patch.object(Path, "home", return_value=home),
                patch.object(Path, "mkdir", _mkdir),
                patch("os.getcwd", return_value=str(install_dir)),
            ):
                target = resolve_download_dir()
                self.assertEqual(target, appdata / "Melomaniac" / "downloads")
                self.assertTrue(target.is_dir())

    def test_portable_without_music_keeps_cwd_downloads(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            portable = root / "portable"
            home.mkdir()
            portable.mkdir()
            real_mkdir = Path.mkdir

            def _mkdir(self: Path, *args, **kwargs):
                if self == home / "Music" / "Melomaniac":
                    raise PermissionError(5, "Acceso denegado", str(self))
                return real_mkdir(self, *args, **kwargs)

            with (
                patch.object(sys, "frozen", False, create=True),
                patch.object(download_paths, "_music_dir", return_value=home / "Music"),
                patch.object(Path, "home", return_value=home),
                patch.object(Path, "mkdir", _mkdir),
                patch("os.getcwd", return_value=str(portable)),
            ):
                target = resolve_download_dir()
                self.assertEqual(target, portable / "downloads")
                self.assertTrue(target.is_dir())

    def test_unwritable_target_falls_back_to_temp(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            install_dir = root / "Program Files" / "Melomaniac" / "versions" / "5.14.1"
            install_dir.mkdir(parents=True)
            real_mkdir = Path.mkdir

            def _mkdir(self: Path, *args, **kwargs):
                if install_dir in (self, *self.parents):
                    raise PermissionError(5, "Acceso denegado", str(self))
                return real_mkdir(self, *args, **kwargs)

            with (
                patch.object(Path, "mkdir", _mkdir),
                patch("os.getcwd", return_value=str(install_dir)),
            ):
                target = resolve_download_dir(preferred=install_dir / "downloads")
                self.assertEqual(target, Path(tempfile.gettempdir()) / "melomaniac" / "downloads")

    def test_music_dir_matches_localized_name_when_present(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            es_music = home / "Música"
            es_music.mkdir(parents=True)
            with (
                patch.object(sys, "platform", "linux"),
                patch.object(Path, "home", return_value=home),
            ):
                self.assertEqual(download_paths._music_dir(), es_music)


if __name__ == "__main__":
    unittest.main()
