"""Pruebas del actualizador: canal, política, estado y firma minisign."""

import base64
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
