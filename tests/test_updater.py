"""Pruebas del actualizador: canal, política, estado, delta, permisos, poda y firma minisign."""

import base64
import hashlib
import io
import json
import os
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services import updater


class ChannelPolicyTest(unittest.TestCase):
    def test_system_channels_only_notify(self):
        for channel in (
            updater.Channel.AUR,
            updater.Channel.APT,
            updater.Channel.DNF,
            updater.Channel.FLATPAK,
            updater.Channel.SNAP,
        ):
            self.assertIs(updater.policy_for(channel), updater.Policy.NOTIFY)

    def test_self_managed_channels_replace(self):
        for channel in (
            updater.Channel.APPIMAGE,
            updater.Channel.TARBALL,
            updater.Channel.PORTABLE,
        ):
            self.assertIs(updater.policy_for(channel), updater.Policy.REPLACE_FILE)
        self.assertIs(updater.policy_for(updater.Channel.INNO), updater.Policy.SILENT_REINSTALL)
        self.assertIs(updater.policy_for(updater.Channel.SOURCE), updater.Policy.GUIDE)

    def test_detect_from_environment(self):
        self.assertIs(
            updater.detect_channel(env={"APPIMAGE": "/x.AppImage"}), updater.Channel.APPIMAGE
        )
        self.assertIs(updater.detect_channel(env={"SNAP": "/snap/x"}), updater.Channel.SNAP)

    def test_detect_from_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIs(updater.detect_channel(env={}, root=root), updater.Channel.SOURCE)

            (root / "current.json").write_text('{"version": "1.0.0"}', encoding="utf-8")
            self.assertIs(updater.detect_channel(env={}, root=root), updater.Channel.TARBALL)

            (root / "install_channel").write_text("aur\n", encoding="utf-8")
            self.assertIs(updater.detect_channel(env={}, root=root), updater.Channel.AUR)


class StateTest(unittest.TestCase):
    def test_current_roundtrip_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertIsNone(updater.read_current(root))

            updater.write_current(root, "4.12.0")
            self.assertEqual(updater.current_version(root), "4.12.0")

            updater.flip(root, "4.13.0")
            state = updater.read_current(root)
            self.assertEqual(state, {"version": "4.13.0", "previous": "4.12.0"})

            self.assertEqual(updater.rollback(root), "4.12.0")
            self.assertEqual(updater.current_version(root), "4.12.0")


class MinisignTest(unittest.TestCase):
    def _write(self, tmp: Path, data: bytes, key_id: bytes, mode: bytes) -> tuple[Path, Path, Path]:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

        private = Ed25519PrivateKey.generate()
        public_raw = private.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )
        message = tmp / "latest.json"
        message.write_bytes(data)
        payload = hashlib.blake2b(data, digest_size=64).digest() if mode == b"ED" else data
        signature = private.sign(payload)

        pub = tmp / "minisign.pub"
        pub.write_bytes(
            b"untrusted comment: test\n"
            + base64.b64encode(b"Ed" + key_id + public_raw)
            + b"\n"
        )
        sig = tmp / "latest.json.minisig"
        sig.write_bytes(
            b"untrusted comment: test\n"
            + base64.b64encode(mode + key_id + signature)
            + b"\ntrusted comment: x\n"
            + base64.b64encode(b"0" * 64)
            + b"\n"
        )
        return pub, message, sig

    def test_prehashed_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pub, message, sig = self._write(tmp_path, b'{"version":"1"}', b"12345678", b"ED")
            self.assertTrue(updater.verify_minisign(pub, message, sig))
            message.write_bytes(b'{"version":"2"}')
            self.assertFalse(updater.verify_minisign(pub, message, sig))

    def test_raw_signature(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pub, message, sig = self._write(tmp_path, b"contenido", b"abcdefgh", b"Ed")
            self.assertTrue(updater.verify_minisign(pub, message, sig))

    def test_key_id_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            pub, message, sig = self._write(tmp_path, b"x", b"12345678", b"ED")
            sig.write_bytes(
                b"untrusted comment: test\n"
                + base64.b64encode(b"ED" + b"87654321" + b"0" * 64)
                + b"\ntrusted comment: x\n"
                + base64.b64encode(b"0" * 64)
                + b"\n"
            )
            self.assertFalse(updater.verify_minisign(pub, message, sig))


class DeltaSecurityAndPermissionsTest(unittest.TestCase):
    def _setup_version(self, root: Path, version: str, files: dict[str, bytes]) -> Path:
        vdir = root / "versions" / version
        vdir.mkdir(parents=True, exist_ok=True)
        for rel, data in files.items():
            p = vdir / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
        return vdir

    def _manifest(self, version: str, files: dict[str, bytes], executables: set[str] | None = None) -> dict:
        executables = executables or set()
        out = {}
        for rel, data in files.items():
            entry: dict[str, object] = {
                "type": "file",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
            if rel in executables:
                entry["executable"] = True
            out[rel] = entry
        return {"version": version, "files": out}

    def test_apply_delta_rejects_path_traversal_and_cleans_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_version(root, "1.0.0", {"ok.txt": b"hola"})
            payload = root / "payload"
            payload.mkdir()
            (payload / "evil.txt").write_bytes(b"malo")
            manifest = self._manifest("1.1.0", {"ok.txt": b"hola"})

            for bad_path in ("../escape.txt", "/tmp/abs.txt", "sub/../../escape.txt"):
                delta = {"operations": [{"op": "add", "path": bad_path, "remote": "evil.txt"}]}
                with self.assertRaises(ValueError):
                    updater.apply_delta(root, "1.0.0", manifest, delta, payload)
                self.assertFalse((root / "updates" / "staging-1.1.0").exists())

    def test_apply_delta_rejects_symlink_target_escape(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_version(root, "1.0.0", {"ok.txt": b"hola"})
            payload = root / "payload"
            payload.mkdir()
            manifest = {"version": "1.1.0", "files": {"ok.txt": {"type": "file", "size": 4, "sha256": hashlib.sha256(b"hola").hexdigest()}}}

            for bad_target in ("/etc/passwd", "../outside", "sub/../../outside"):
                delta = {"operations": [{"op": "link", "path": "badlink", "target": bad_target}]}
                with self.assertRaises(ValueError):
                    updater.apply_delta(root, "1.0.0", manifest, delta, payload)
                self.assertFalse((root / "updates" / "staging-1.1.0").exists())

    @unittest.skipIf(os.name == "nt", "Permisos POSIX")
    def test_apply_delta_applies_executable_bit_and_orders_remove_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._setup_version(root, "1.0.0", {"Melomaniac": b"old", "swap": b"file"})
            payload = root / "payload"
            payload.mkdir()
            (payload / "Melomaniac").write_bytes(b"new-bin")
            manifest = {
                "version": "1.1.0",
                "files": {
                    "Melomaniac": {
                        "type": "file",
                        "size": len(b"new-bin"),
                        "sha256": hashlib.sha256(b"new-bin").hexdigest(),
                        "executable": True,
                    },
                    "swap": {"type": "symlink", "target": "Melomaniac", "size": 0, "sha256": None},
                },
            }
            # Poner link antes de remove a propósito para verificar ordenamiento
            delta = {
                "operations": [
                    {"op": "link", "path": "swap", "target": "Melomaniac"},
                    {"op": "remove", "path": "swap"},
                    {"op": "add", "path": "Melomaniac", "remote": "Melomaniac"},
                ]
            }
            staging = updater.apply_delta(root, "1.0.0", manifest, delta, payload)
            bin_path = staging / "Melomaniac"
            self.assertTrue(bool(bin_path.stat().st_mode & stat.S_IXUSR))
            self.assertTrue((staging / "swap").is_symlink())
            self.assertEqual(os.readlink(staging / "swap"), "Melomaniac")

    @unittest.skipIf(os.name == "nt", "Permisos POSIX")
    def test_apply_patch_uses_long27_and_preserves_mode(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root / "app"
            patch = root / "app.zst"
            old.write_bytes(b"old-data")
            os.chmod(old, 0o755)
            patch.write_bytes(b"fake-patch")

            captured_cmd: list[str] = []

            def fake_run(cmd, **kwargs):
                captured_cmd.extend(cmd)
                out_idx = cmd.index("-o") + 1
                Path(cmd[out_idx]).write_bytes(b"new-data")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            with mock.patch("shutil.which", return_value="/usr/bin/zstd"), mock.patch(
                "subprocess.run", side_effect=fake_run
            ):
                updater._apply_patch(old, patch, old)

            self.assertIn("--long=27", captured_cmd)
            self.assertEqual(old.read_bytes(), b"new-data")
            self.assertEqual(stat.S_IMODE(old.stat().st_mode), 0o755)

    def test_prune_respects_keep_when_previous_is_none_and_removes_orphan_manifests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for idx, ver in enumerate(("1.0.0", "1.1.0", "1.2.0")):
                vdir = self._setup_version(root, ver, {"a.txt": ver.encode()})
                ts = 1_700_000_000 + idx * 100
                os.utime(vdir, (ts, ts))
            manifests = root / "manifests"
            manifests.mkdir()
            for ver in ("1.0.0", "1.1.0", "1.2.0", "0.9.0"):
                (manifests / f"{ver}.json").write_text("{}", encoding="utf-8")

            updater.write_current(root, "1.2.0", None)
            removed = updater.prune(root, keep=2)

            self.assertEqual(removed, ["1.0.0"])
            self.assertTrue((root / "versions" / "1.2.0").is_dir())
            self.assertTrue((root / "versions" / "1.1.0").is_dir())
            self.assertFalse((root / "versions" / "1.0.0").exists())
            self.assertTrue((manifests / "1.2.0.json").is_file())
            self.assertTrue((manifests / "1.1.0.json").is_file())
            self.assertFalse((manifests / "1.0.0.json").exists())
            self.assertFalse((manifests / "0.9.0.json").exists())

    def test_safe_extract_tar_py310_rejects_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "bad.tar.gz"
            dest = Path(tmp) / "out"
            with tarfile.open(archive, "w:gz") as tf:
                info = tarfile.TarInfo(name="../evil.txt")
                info.size = 4
                tf.addfile(info, io.BytesIO(b"evil"))

            with mock.patch.object(sys, "version_info", (3, 10, 12)):
                with self.assertRaises(ValueError):
                    updater.safe_extract_tar(archive, dest)


class MakeManifestExecutableTest(unittest.TestCase):
    @unittest.skipIf(os.name == "nt", "Permisos POSIX")
    def test_make_manifest_marks_executable_files(self):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "make_manifest", Path(__file__).resolve().parent.parent / "scripts" / "make_manifest.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "Melomaniac"
            txt = root / "readme.txt"
            exe.write_bytes(b"#!/bin/sh\n")
            txt.write_bytes(b"hola")
            os.chmod(exe, 0o755)
            os.chmod(txt, 0o644)

            files = mod.build_manifest(str(root))
            self.assertTrue(files["Melomaniac"].get("executable"))
            self.assertNotIn("executable", files["readme.txt"])


if __name__ == "__main__":
    unittest.main()
