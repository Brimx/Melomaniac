"""Pruebas unitarias y e2e para el flujo y diálogo de actualización."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import tarfile
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from services.update_flow import (
    UpdatePlan,
    check_update,
    download_and_apply,
    format_bytes,
)
from services.updater import (
    Channel,
    Policy,
    detect_channel,
    read_current,
    resolve_install_root,
    sha256_file,
)


def _make_minisign_pair() -> tuple[Ed25519PrivateKey, str, bytes]:
    """Genera un par Ed25519 + archivo .pub formato minisign."""
    priv = Ed25519PrivateKey.generate()
    pub_bytes = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    key_id = b"\x11\x22\x33\x44\x55\x66\x77\x88"
    pub_raw = b"Ed" + key_id + pub_bytes
    pub_text = (
        "untrusted comment: test minisign public key\n"
        + base64.b64encode(pub_raw).decode("ascii")
        + "\n"
    )
    return priv, pub_text, key_id


def _sign_minisign(priv: Ed25519PrivateKey, key_id: bytes, data: bytes) -> bytes:
    """Firma ``data`` en formato minisign prehashed (ED + BLAKE2b-512)."""
    digest = hashlib.blake2b(data, digest_size=64).digest()
    sig = priv.sign(digest)
    sig_raw = b"ED" + key_id + sig
    return (
        "untrusted comment: test signature\n"
        + base64.b64encode(sig_raw).decode("ascii")
        + "\ntrusted comment: test\n"
        + base64.b64encode(b"\x00" * 64).decode("ascii")
        + "\n"
    ).encode("ascii")


def _build_tar_gz(files: dict[str, bytes], version: str) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel, content in files.items():
            info = tarfile.TarInfo(name=f"Melomaniac-v{version}/versions/{version}/{rel}")
            info.size = len(content)
            tf.addfile(info, io.BytesIO(content))
    return buf.getvalue()


def _build_zip(files: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for rel, content in files.items():
            zf.writestr(rel, content)
    return buf.getvalue()


def _manifest_for(version: str, files: dict[str, bytes]) -> dict:
    return {
        "version": version,
        "files": {
            rel: {
                "type": "file",
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            for rel, content in files.items()
        },
    }


class InstallRootAndChannelTests(unittest.TestCase):
    def test_resolve_install_root_walks_up_from_versions_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Melomaniac"
            exe = root / "versions" / "4.12.0" / "Melomaniac"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"bin")
            (root / "current.json").write_text('{"version": "4.12.0"}\n', encoding="utf-8")
            (root / "install_channel").write_text("tarball\n", encoding="utf-8")

            self.assertEqual(resolve_install_root(exe), root.resolve())
            self.assertEqual(detect_channel(env={}, exe=exe), Channel.TARBALL)

    def test_format_bytes(self) -> None:
        self.assertEqual(format_bytes(0), "")
        self.assertEqual(format_bytes(512), "512 B")
        self.assertEqual(format_bytes(580 * 1024), "580 KB")
        self.assertEqual(format_bytes(int(149.5 * 1024 * 1024)), "149.5 MB")


class UpdateFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "install"
        self.v_old = self.root / "versions" / "4.12.0"
        self.v_old.mkdir(parents=True)
        (self.v_old / "keep.txt").write_bytes(b"igual")
        (self.v_old / "old.txt").write_bytes(b"borrar")
        (self.root / "current.json").write_text(
            json.dumps({"version": "4.12.0", "previous": None}), encoding="utf-8"
        )
        (self.root / "install_channel").write_text("tarball\n", encoding="utf-8")
        (self.root / "Melomaniac").write_text("#!/bin/sh\n", encoding="utf-8")

        self.priv, pub_text, self.key_id = _make_minisign_pair()
        self.pub_file = Path(self._tmp.name) / "minisign.pub"
        self.pub_file.write_text(pub_text, encoding="utf-8")

        self.new_files = {
            "keep.txt": b"igual",
            "added.txt": b"nuevo-archivo-4.13.0",
        }
        self.manifest_bytes = json.dumps(_manifest_for("4.13.0", self.new_files)).encode("utf-8")
        self.full_tar = _build_tar_gz(self.new_files, "4.13.0")
        self.full_sha = hashlib.sha256(self.full_tar).hexdigest()

        self.delta_json = {
            "from": "4.12.0",
            "to": "4.13.0",
            "operations": [
                {"op": "remove", "path": "old.txt"},
                {"op": "add", "path": "added.txt", "remote": "added.txt"},
            ],
        }
        self.delta_json_bytes = json.dumps(self.delta_json).encode("utf-8")
        self.delta_zip = _build_zip({"added.txt": self.new_files["added.txt"]})
        self.delta_sha = hashlib.sha256(self.delta_zip).hexdigest()

        self.base_dl = "https://updates.example.test/releases/download/v4.13.0"
        self.latest_payload = {
            "version": "4.13.0",
            "notes_url": "https://updates.example.test/releases/tag/v4.13.0",
            "platforms": {
                "linux-x86_64": {
                    "asset": "Melomaniac-v4.13.0-linux-x64.tar.gz",
                    "url": f"{self.base_dl}/Melomaniac-v4.13.0-linux-x64.tar.gz",
                    "sha256": self.full_sha,
                    "size": len(self.full_tar),
                    "manifest": "manifest-4.13.0-linux-x86_64.json",
                    "delta": {
                        "from": "4.12.0",
                        "asset": "delta-4.12.0-4.13.0-linux-x86_64.zip",
                        "url": f"{self.base_dl}/delta-4.12.0-4.13.0-linux-x86_64.zip",
                        "sha256": self.delta_sha,
                        "size": len(self.delta_zip),
                    },
                }
            },
        }
        self.latest_bytes = json.dumps(self.latest_payload).encode("utf-8")
        self.latest_sig = _sign_minisign(self.priv, self.key_id, self.latest_bytes)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_transport(
        self,
        *,
        corrupt_sig: bool = False,
        missing_sig: bool = False,
        corrupt_delta: bool = False,
        corrupt_full: bool = False,
    ) -> httpx.MockTransport:
        def handler(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            if path.endswith("/latest.json"):
                return httpx.Response(200, content=self.latest_bytes)
            if path.endswith("/latest.json.minisig"):
                if missing_sig:
                    return httpx.Response(404)
                sig = b"untrusted comment: bad\nAAAA\n" if corrupt_sig else self.latest_sig
                return httpx.Response(200, content=sig)
            if path.endswith("manifest-4.13.0-linux-x86_64.json"):
                return httpx.Response(200, content=self.manifest_bytes)
            if path.endswith("delta-4.12.0-4.13.0-linux-x86_64.json"):
                return httpx.Response(200, content=self.delta_json_bytes)
            if path.endswith("delta-4.12.0-4.13.0-linux-x86_64.zip"):
                data = b"corrupto" if corrupt_delta else self.delta_zip
                return httpx.Response(200, content=data, headers={"content-length": str(len(data))})
            if path.endswith("Melomaniac-v4.13.0-linux-x64.tar.gz"):
                data = b"tar-corrupto" if corrupt_full else self.full_tar
                return httpx.Response(200, content=data, headers={"content-length": str(len(data))})
            return httpx.Response(404)

        return httpx.MockTransport(handler)

    async def test_check_update_signed_enables_delta(self) -> None:
        with mock.patch("shutil.which", return_value="/usr/bin/zstd"):
            plan = await check_update(
                latest_url="https://updates.example.test/latest.json",
                sig_url="https://updates.example.test/latest.json.minisig",
                pubkey_path=self.pub_file,
                install_root=self.root,
                channel=Channel.TARBALL,
                current_ver="4.12.0",
                transport=self._make_transport(),
            )
        self.assertTrue(plan.checked)
        self.assertTrue(plan.has_update)
        self.assertTrue(plan.signed)
        self.assertTrue(plan.can_auto_update)
        self.assertTrue(plan.uses_delta)
        self.assertEqual(plan.policy, Policy.REPLACE_FILE)

    async def test_check_update_unsigned_degrades_to_notify(self) -> None:
        plan = await check_update(
            latest_url="https://updates.example.test/latest.json",
            sig_url="https://updates.example.test/latest.json.minisig",
            pubkey_path=self.pub_file,
            install_root=self.root,
            channel=Channel.TARBALL,
            current_ver="4.12.0",
            transport=self._make_transport(corrupt_sig=True),
        )
        self.assertTrue(plan.checked)
        self.assertTrue(plan.has_update)
        self.assertFalse(plan.signed)
        self.assertFalse(plan.can_auto_update)
        self.assertEqual(plan.policy, Policy.NOTIFY)

    async def test_check_update_aur_stays_notify_even_when_signed(self) -> None:
        plan = await check_update(
            latest_url="https://updates.example.test/latest.json",
            sig_url="https://updates.example.test/latest.json.minisig",
            pubkey_path=self.pub_file,
            install_root=self.root,
            channel=Channel.AUR,
            current_ver="4.12.0",
            transport=self._make_transport(),
        )
        self.assertTrue(plan.signed)
        self.assertEqual(plan.policy, Policy.NOTIFY)
        self.assertFalse(plan.can_auto_update)
        self.assertIn("AUR", plan.instructions)

    async def test_download_and_apply_delta_commits_and_flips(self) -> None:
        transport = self._make_transport()
        with mock.patch("shutil.which", return_value="/usr/bin/zstd"):
            plan = await check_update(
                latest_url="https://updates.example.test/latest.json",
                sig_url="https://updates.example.test/latest.json.minisig",
                pubkey_path=self.pub_file,
                install_root=self.root,
                channel=Channel.TARBALL,
                current_ver="4.12.0",
                transport=transport,
            )
            phases: list[str] = []
            res = await download_and_apply(
                plan,
                on_progress=lambda p: phases.append(p.phase),
                transport=transport,
            )
        self.assertTrue(res.ok, res.error)
        self.assertTrue(res.used_delta)
        self.assertTrue(res.requires_restart)
        self.assertIn("downloading", phases)
        self.assertIn("ready", phases)
        cur = read_current(self.root)
        self.assertEqual(cur, {"version": "4.13.0", "previous": "4.12.0"})
        self.assertTrue((self.root / "versions" / "4.13.0" / "added.txt").is_file())
        self.assertFalse((self.root / "versions" / "4.13.0" / "old.txt").exists())

    async def test_download_and_apply_delta_corrupt_falls_back_to_full(self) -> None:
        transport = self._make_transport(corrupt_delta=True)
        with mock.patch("shutil.which", return_value="/usr/bin/zstd"):
            plan = await check_update(
                latest_url="https://updates.example.test/latest.json",
                sig_url="https://updates.example.test/latest.json.minisig",
                pubkey_path=self.pub_file,
                install_root=self.root,
                channel=Channel.TARBALL,
                current_ver="4.12.0",
                transport=transport,
            )
            res = await download_and_apply(plan, transport=transport)
        self.assertTrue(res.ok, res.error)
        self.assertFalse(res.used_delta)
        self.assertEqual(read_current(self.root), {"version": "4.13.0", "previous": "4.12.0"})

    async def test_download_and_apply_rejects_bad_full_sha256(self) -> None:
        transport = self._make_transport(corrupt_delta=True, corrupt_full=True)
        with mock.patch("shutil.which", return_value="/usr/bin/zstd"):
            plan = await check_update(
                latest_url="https://updates.example.test/latest.json",
                sig_url="https://updates.example.test/latest.json.minisig",
                pubkey_path=self.pub_file,
                install_root=self.root,
                channel=Channel.TARBALL,
                current_ver="4.12.0",
                transport=transport,
            )
            res = await download_and_apply(plan, transport=transport)
        self.assertFalse(res.ok)
        self.assertIn("SHA-256", res.error)
        self.assertEqual(read_current(self.root), {"version": "4.12.0", "previous": None})

    async def test_download_and_apply_respects_cancel_event(self) -> None:
        transport = self._make_transport()
        with mock.patch("shutil.which", return_value="/usr/bin/zstd"):
            plan = await check_update(
                latest_url="https://updates.example.test/latest.json",
                sig_url="https://updates.example.test/latest.json.minisig",
                pubkey_path=self.pub_file,
                install_root=self.root,
                channel=Channel.TARBALL,
                current_ver="4.12.0",
                transport=transport,
            )
        cancel = asyncio.Event()
        cancel.set()
        res = await download_and_apply(plan, cancel_event=cancel, transport=transport)
        self.assertFalse(res.ok)
        self.assertTrue(res.cancelled)


class UpdateDialogSmokeTests(unittest.TestCase):
    def _sample_plan(self, **overrides) -> UpdatePlan:
        base = dict(
            checked=True,
            has_update=True,
            current_version="4.12.0",
            latest_version="4.13.0",
            channel=Channel.TARBALL,
            policy=Policy.REPLACE_FILE,
            signed=True,
            can_auto_update=True,
            uses_delta=True,
            needs_elevation=False,
            install_root=Path("/tmp"),
            has_versioned_layout=True,
            platform_key="linux-x86_64",
            asset_url="https://example.test/full.tar.gz",
            asset_sha256="abc",
            asset_size=150_000_000,
            delta_size=580_000,
            notes_url="https://example.test/releases/tag/v4.13.0",
            instructions="Lista para instalar v4.13.0 mediante parche diferencial (delta).",
        )
        base.update(overrides)
        return UpdatePlan(**base)

    def test_dialog_constructs_and_deduplicates_across_policies(self) -> None:
        from ui.dialogs.update_dialog import open_update_dialog

        for overrides in (
            {},
            {"channel": Channel.AUR, "policy": Policy.NOTIFY, "can_auto_update": False, "uses_delta": False},
            {"channel": Channel.INNO, "policy": Policy.SILENT_REINSTALL, "needs_elevation": True, "uses_delta": False},
        ):
            shown: list[object] = []
            page = types.SimpleNamespace(
                overlay=[],
                show_dialog=lambda d: (setattr(d, "open", True), shown.append(d)),
                update=lambda: None,
            )
            plan = self._sample_plan(**overrides)
            dlg1 = open_update_dialog(page, plan)
            dlg2 = open_update_dialog(page, plan)
            self.assertIsNotNone(dlg1)
            self.assertIs(dlg1, dlg2)
            self.assertEqual(len(shown), 1)


if __name__ == "__main__":
    unittest.main()
