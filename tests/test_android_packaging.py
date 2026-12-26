"""Comprueba la separación de canales y la auditoría de APK Android."""

from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from zipfile import ZipFile

from scripts import build_android


class AndroidPackagingTest(TestCase):
    def _apk(self, path: Path, extra: str | None = None) -> Path:
        site_packages = BytesIO()
        with ZipFile(site_packages, "w") as nested:
            for name in (
                "flet_auth_webview",
                "flet_media_session",
                "flet_media3_audio",
                "flet_indexed_stack",
                "flet_track_list",
                "spotapi",
                "yt_dlp",
                "certifi",
            ):
                nested.writestr(f"{name}/__init__.pyc", "")
            nested.writestr(f"spotapi-{build_android.WHEEL_VERSION}.dist-info/METADATA", "")
            if extra:
                nested.writestr(extra, "")
        with ZipFile(path, "w") as apk:
            apk.writestr("assets/site-packages.zip", site_packages.getvalue())
        return path

    def test_audits_nested_packages_and_rejects_curl(self):
        with TemporaryDirectory() as work:
            path = Path(work) / "app.apk"
            build_android.audit_contents(self._apk(path))
            build_android.audit_contents(self._apk(path, "yt_dlp/networking/_curlcffi.pyc"))
            for name in (
                "curl_cffi/__init__.pyc",
                "curl_cffi-0.16.0.dist-info/METADATA",
                "lib/arm64-v8a/libcurl-impersonate.so",
            ):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "contiene curl"):
                    build_android.audit_contents(self._apk(path, name))

    def test_signed_apk_must_match_manifest_and_expected_certificate(self):
        expected = "a" * 64
        with (
            patch.object(build_android, "audit_contents"),
            patch.object(build_android, "_sdk_tool", side_effect=lambda name, _: name),
            patch.object(build_android.subprocess, "check_output") as command,
            patch.object(build_android.subprocess, "run") as run,
        ):
            for package, code, cert in (
                (build_android.TEST_ID, "52", expected),
                (build_android.UPDATE_ID, "51", expected),
                (build_android.UPDATE_ID, "52", "b" * 64),
            ):
                with self.subTest(package=package, code=code, cert=cert):
                    command.side_effect = [package, code, f"Signer #1 certificate SHA-256 digest: {cert}"]
                    with self.assertRaises(ValueError):
                        build_android.audit_apk(Path("app.apk"), build_android.UPDATE_ID, 52, expected)
            run.assert_not_called()

            command.side_effect = [
                build_android.UPDATE_ID, "52", f"Signer #1 certificate SHA-256 digest: {expected}",
            ]
            build_android.audit_apk(Path("app.apk"), build_android.UPDATE_ID, 52, expected)
            run.assert_called_once_with(["zipalign", "-c", "-P", "16", "4", "app.apk"], check=True)

    def test_checks_elf_inside_python_archive(self):
        with TemporaryDirectory() as work:
            root = Path(work)
            path = self._apk(root / "app.apk")
            nested = BytesIO()
            with ZipFile(nested, "w") as archive:
                archive.writestr("package/native.so", b"\x7fELF")
            with ZipFile(path, "a") as apk:
                apk.writestr("assets/extract.zip", nested.getvalue())
            with patch.object(build_android.subprocess, "check_output", return_value="  LOAD  0x0  0x1000"):
                with self.assertRaisesRegex(ValueError, "16 KiB"):
                    build_android.audit_contents(path, readelf="llvm-readelf")
