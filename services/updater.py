"""Actualizador de Melomaniac: manifiesto firmado, delta y carpetas versionadas.

Layout en disco (opción C, idéntico en Windows y Linux)::

    Melomaniac            lanzador estable (código aparte)
    versions/<ver>/       árbol de la aplicación
    manifests/<ver>.json  manifiesto de esa versión (fuera del árbol)
    updates/              descargas y staging
    config/               datos del usuario, nunca se reemplazan
    current.json          {"version": "5.0.0", "previous": null}

Reglas de seguridad:

- Nunca se escribe sobre el árbol activo: se construye ``staging`` y luego se
  hace *flip* de ``current.json``.
- Cada archivo se verifica contra el manifiesto destino (tipo, target de
  symlink, tamaño y sha256). Si algo no cuadra, se descarta el staging.
- Un parche zstd que no verifica se descarta y se cae a la descarga completa.
- Los symlinks se recrean con ``os.symlink``; el contenido del destino no se
  duplica.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile
from enum import Enum
from pathlib import Path

from core.platform import is_android

MANIFEST_FILE = "current.json"
CHUNK = 1 << 20


# ── canal, política y elevación ──────────────────────────────────────────────


class Channel(str, Enum):
    APPIMAGE = "appimage"
    TARBALL = "tarball"
    PORTABLE = "portable"
    INNO = "inno"
    SOURCE = "source"
    AUR = "aur"
    APT = "apt"
    DNF = "dnf"
    FLATPAK = "flatpak"
    SNAP = "snap"
    ANDROID = "android"


class Policy(str, Enum):
    NOTIFY = "notify"
    GUIDE = "guide"
    REPLACE_FILE = "replace_file"
    SILENT_REINSTALL = "silent_reinstall"


SYSTEM_CHANNELS = frozenset(
    {Channel.AUR, Channel.APT, Channel.DNF, Channel.FLATPAK, Channel.SNAP}
)


def resolve_install_root(exe: Path | None = None) -> Path:
    """Devuelve la raíz de instalación real.

    Si el ejecutable corre bajo ``<root>/versions/<ver>/``, sube dos niveles
    cuando ``<root>/current.json`` existe para apuntar a ``<root>``.
    """
    base = Path(exe or sys.executable).resolve().parent
    if base.parent.name == "versions":
        candidate = base.parent.parent
        if (candidate / MANIFEST_FILE).is_file() or (candidate / "install_channel").is_file():
            return candidate
    return base


def detect_channel(env: dict | None = None, exe: Path | None = None,
                   root: Path | None = None) -> Channel:
    """Detecta cómo está instalada la app.

    El desinstalador de Inno distingue Setup del ZIP que le sirve de base.
    Para los demás paquetes, el marcador ``install_channel`` prevalece sobre el layout.
    """
    if env is None:
        if is_android():
            return Channel.ANDROID
        env = os.environ
    elif env.get("FLET_APP_STORAGE_DATA") or env.get("ANDROID_ROOT"):
        return Channel.ANDROID
    if env.get("APPIMAGE"):
        return Channel.APPIMAGE
    if env.get("SNAP"):
        return Channel.SNAP
    if Path("/.flatpak-info").exists():
        return Channel.FLATPAK

    base = Path(root) if root is not None else resolve_install_root(exe)
    if (base / "unins000.exe").is_file():
        return Channel.INNO
    marker = base / "install_channel"
    if marker.is_file():
        try:
            return Channel(marker.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            pass
    if (base / MANIFEST_FILE).is_file():
        return Channel.TARBALL
    if not getattr(sys, "frozen", False):
        return Channel.SOURCE
    return Channel.PORTABLE


def resolve_launcher_path(root: Path, *, appimage_path: Path | None = None) -> Path | None:
    """Devuelve la ruta al lanzador estable que debe relanzarse tras actualizar."""
    if appimage_path is not None and appimage_path.is_file():
        return appimage_path
    names = ("Melomaniac.exe", "melomaniac.exe") if os.name == "nt" else ("Melomaniac", "melomaniac")
    for name in names:
        candidate = root / name
        if candidate.is_file():
            return candidate
    return None


# Avisa a la nueva instancia de que la anterior todavía puede estar cerrando.
RELAUNCH_ENV = "MELOMANIAC_RELAUNCH"


def relaunch_app(root: Path | None = None, *, appimage_path: Path | None = None) -> bool:
    """Lanza la aplicación de forma desacoplada para activar la nueva versión."""
    if is_android():
        return False
    target: Path | None = None
    if appimage_path is not None:
        target = appimage_path if appimage_path.is_file() else None
    elif root is not None:
        target = resolve_launcher_path(root)
    if target is None:
        return False

    env = {**os.environ, RELAUNCH_ENV: "1"}
    try:
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
            )
            subprocess.Popen(
                [str(target)],
                cwd=str(target.parent),
                env=env,
                creationflags=creationflags,
                close_fds=True,
            )
        else:
            subprocess.Popen(
                [str(target)],
                cwd=str(target.parent),
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        return True
    except OSError:
        return False


def launch_elevated_windows(executable: Path, args: list[str] | None = None) -> bool:
    """Solicita elevación UAC en Windows vía ``ShellExecuteW('runas')``."""
    if os.name != "nt":
        return False
    try:
        import ctypes

        params = subprocess.list2cmdline(args or [])
        rc = ctypes.windll.shell32.ShellExecuteW(
            None,
            "runas",
            str(executable),
            params,
            str(executable.parent),
            1,
        )
        return int(rc) > 32
    except Exception:
        return False


def policy_for(channel: Channel) -> Policy:
    """Qué puede hacer el updater en ese canal."""
    if channel is Channel.ANDROID or channel in SYSTEM_CHANNELS:
        return Policy.NOTIFY
    if channel is Channel.SOURCE:
        return Policy.GUIDE
    if channel is Channel.INNO:
        return Policy.SILENT_REINSTALL
    return Policy.REPLACE_FILE


def requires_elevation(root: Path) -> bool:
    """True si no se puede escribir en la instalación (Windows por máquina)."""
    if is_android():
        return False
    probe = root / ".write-test"
    try:
        probe.write_text("", encoding="utf-8")
        probe.unlink()
        return False
    except OSError:
        return True


# ── layout y estado ──────────────────────────────────────────────────────────


def read_current(root: Path) -> dict | None:
    """Devuelve el contenido de current.json o None si no existe."""
    path = root / MANIFEST_FILE
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def write_current(root: Path, version: str, previous: str | None = None) -> None:
    """Escribe current.json de forma atómica."""
    root.mkdir(parents=True, exist_ok=True)
    payload = {"version": version, "previous": previous}
    fd, tmp = tempfile.mkstemp(prefix=".current-", dir=root, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, root / MANIFEST_FILE)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def current_version(root: Path) -> str | None:
    state = read_current(root)
    return state.get("version") if state else None


# ── hashing y verificación ───────────────────────────────────────────────────


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_minisign(public_key: Path, message: Path, signature: Path) -> bool:
    """Verifica una firma minisign (Ed25519, con o sin prehash BLAKE2b-512).

    No valida el *trusted comment*: la garantía que interesa es que el
    contenido del mensaje no fue alterado.
    """
    try:
        import base64

        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise RuntimeError("cryptography no está instalado") from exc

    pub_lines = [line for line in Path(public_key).read_text().splitlines() if line]
    if len(pub_lines) < 2:
        return False
    pub_raw = base64.b64decode(pub_lines[1])
    if len(pub_raw) != 42 or pub_raw[:2] != b"Ed":
        return False

    sig_lines = [line for line in Path(signature).read_text().splitlines() if line]
    if len(sig_lines) < 2:
        return False
    sig_raw = base64.b64decode(sig_lines[1])
    if len(sig_raw) != 74 or sig_raw[2:10] != pub_raw[2:10]:
        return False

    key = Ed25519PublicKey.from_public_bytes(pub_raw[10:42])
    data = Path(message).read_bytes()
    if sig_raw[:2] == b"ED":  # firmado sobre BLAKE2b-512 del contenido
        data = hashlib.blake2b(data, digest_size=64).digest()

    try:
        key.verify(sig_raw[10:74], data)
        return True
    except InvalidSignature:
        return False


def load_manifest(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if "files" not in data:
        raise ValueError(f"manifiesto sin 'files': {path}")
    return data


def verify_tree(root: Path, manifest: dict, *, check_extras: bool = False) -> list[str]:
    """Devuelve la lista de rutas que no coinciden con el manifiesto.

    Los symlinks se comprueban con lstat/readlink: su contenido no se sigue.
    """
    problems: list[str] = []
    expected = manifest["files"]

    for rel, entry in expected.items():
        path = root / rel
        kind = entry.get("type", "file")
        if kind == "symlink":
            if not path.is_symlink():
                problems.append(f"{rel}: se esperaba symlink")
                continue
            if os.readlink(path) != entry["target"]:
                problems.append(f"{rel}: target distinto")
            continue

        if path.is_symlink() or not path.is_file():
            problems.append(f"{rel}: se esperaba archivo")
            continue
        if entry.get("size") is not None and path.stat().st_size != entry["size"]:
            problems.append(f"{rel}: tamaño distinto")
            continue
        if sha256_file(path) != entry["sha256"]:
            problems.append(f"{rel}: sha256 distinto")

    if check_extras:
        seen = set(expected)
        for dirpath, _, files in os.walk(root):
            for name in files:
                rel = os.path.relpath(os.path.join(dirpath, name), root)
                if rel.replace(os.sep, "/") not in seen:
                    problems.append(f"{rel}: sobra")

    return problems


# ── manipulación del árbol ───────────────────────────────────────────────────


def _link_or_copy(src: Path, dst: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() or dst.is_symlink():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)


def clone_tree(src: Path, dst: Path) -> None:
    """Clona el árbol con hardlinks (o copia) y recrea los symlinks."""
    if dst.exists():
        shutil.rmtree(dst)
    for dirpath, dirnames, filenames in os.walk(src):
        rel_dir = os.path.relpath(dirpath, src)
        target_dir = dst if rel_dir == "." else dst / rel_dir
        target_dir.mkdir(parents=True, exist_ok=True)

        for name in list(dirnames):
            link = os.path.join(dirpath, name)
            if os.path.islink(link):
                # symlink a directorio: se recrea como enlace, no se recorre
                os.symlink(os.readlink(link), target_dir / name)
                dirnames.remove(name)

        for name in filenames:
            source = Path(dirpath) / name
            target = target_dir / name
            if source.is_symlink():
                if target.exists() or target.is_symlink():
                    target.unlink()
                os.symlink(os.readlink(source), target)
            else:
                _link_or_copy(source, target)


def _validate_rel_path(base_resolved: Path, rel: str) -> Path:
    """Valida que ``rel`` sea una ruta relativa segura dentro de ``base_resolved``."""
    if not isinstance(rel, str) or not rel or "\x00" in rel:
        raise ValueError(f"ruta inválida en delta: {rel!r}")
    if os.path.isabs(rel) or rel.startswith(("/", "\\")) or Path(rel).is_absolute():
        raise ValueError(f"ruta absoluta prohibida: {rel}")
    if len(rel) >= 2 and rel[1] == ":":
        raise ValueError(f"ruta con unidad prohibida: {rel}")
    parts = Path(rel.replace("\\", "/")).parts
    if ".." in parts:
        raise ValueError(f"path traversal prohibido: {rel}")
    dest = base_resolved / rel
    if not dest.parent.resolve().is_relative_to(base_resolved):
        raise ValueError(f"ruta padre fuera de staging: {rel}")
    if not dest.is_symlink():
        resolved = dest.resolve()
        if resolved == base_resolved or not resolved.is_relative_to(base_resolved):
            raise ValueError(f"ruta fuera de staging: {rel}")
    return dest


def _validate_symlink_target(staging_resolved: Path, link_path: Path, target: str) -> None:
    """Valida que el destino de un symlink no sea absoluto ni escape de ``staging_resolved``."""
    if not isinstance(target, str) or not target or "\x00" in target:
        raise ValueError(f"target de symlink inválido: {target!r}")
    if os.path.isabs(target) or target.startswith(("/", "\\")) or Path(target).is_absolute():
        raise ValueError(f"target de symlink absoluto prohibido: {target}")
    if len(target) >= 2 and target[1] == ":":
        raise ValueError(f"target de symlink con unidad prohibido: {target}")
    resolved = (link_path.parent / target).resolve()
    if not resolved.is_relative_to(staging_resolved):
        raise ValueError(f"target de symlink fuera de staging: {target}")


def _ensure_executable(path: Path) -> None:
    """Activa el bit ejecutable en POSIX para ``path``."""
    if os.name == "nt" or path.is_symlink() or not path.is_file():
        return
    mode = path.stat().st_mode
    os.chmod(path, stat.S_IMODE(mode) | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _is_executable(path: Path) -> bool:
    if os.name == "nt" or path.is_symlink() or not path.is_file():
        return False
    return bool(path.stat().st_mode & (stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH))


def safe_extract_tar(archive: Path, dest: Path) -> None:
    """Extrae un archivo tar validando que ningún miembro escape de ``dest``."""
    import tarfile

    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    with tarfile.open(archive) as tf:
        if sys.version_info >= (3, 12):
            tf.extractall(dest, filter="data")
            return
        members = tf.getmembers()
        for member in members:
            name = member.name
            if os.path.isabs(name) or name.startswith(("/", "\\")) or (len(name) >= 2 and name[1] == ":"):
                raise ValueError(f"ruta absoluta prohibida en tar: {name}")
            if ".." in Path(name.replace("\\", "/")).parts:
                raise ValueError(f"path traversal en tar: {name}")
            target_path = (dest_resolved / name).resolve()
            if not target_path.is_relative_to(dest_resolved):
                raise ValueError(f"miembro fuera de destino en tar: {name}")
            if member.issym() or member.islnk():
                link_target = member.linkname
                if os.path.isabs(link_target) or link_target.startswith(("/", "\\")):
                    raise ValueError(f"enlace absoluto prohibido en tar: {name} -> {link_target}")
                base = target_path.parent if member.issym() else dest_resolved
                if not (base / link_target).resolve().is_relative_to(dest_resolved):
                    raise ValueError(f"enlace fuera de destino en tar: {name} -> {link_target}")
            if member.isdev():
                raise ValueError(f"dispositivo prohibido en tar: {name}")
        tf.extractall(dest, members=members)


def safe_extract_zip(archive: Path, dest: Path) -> None:
    """Extrae un archivo zip validando que ningún miembro escape de ``dest``."""
    dest.mkdir(parents=True, exist_ok=True)
    dest_resolved = dest.resolve()
    with zipfile.ZipFile(archive) as zf:
        for info in zf.infolist():
            name = info.filename
            if os.path.isabs(name) or name.startswith(("/", "\\")) or (len(name) >= 2 and name[1] == ":"):
                raise ValueError(f"ruta absoluta prohibida en zip: {name}")
            if ".." in Path(name.replace("\\", "/")).parts:
                raise ValueError(f"path traversal en zip: {name}")
            target_path = (dest_resolved / name).resolve()
            if not target_path.is_relative_to(dest_resolved):
                raise ValueError(f"miembro fuera de destino en zip: {name}")
        zf.extractall(dest)


def _replace_from(src: Path, dst: Path) -> None:
    """Mueve src sobre dst sin tocar el inodo original hasta el final."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    old_mode: int | None = None
    if dst.is_file() and not dst.is_symlink():
        old_mode = stat.S_IMODE(dst.stat().st_mode)
    fd, tmp = tempfile.mkstemp(prefix=".upd-", dir=dst.parent)
    os.close(fd)
    try:
        shutil.copyfile(src, tmp)
        if os.name != "nt":
            os.chmod(tmp, old_mode if old_mode is not None else 0o644)
        os.replace(tmp, dst)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _apply_patch(old: Path, patch: Path, out: Path) -> None:
    """Aplica un parche zstd. Lanza si zstd falla o no existe."""
    from engine.download_paths import resolve_zstd_path

    zstd = resolve_zstd_path()
    if not zstd:
        raise RuntimeError("zstd no está disponible")
    old_mode = stat.S_IMODE(old.stat().st_mode) if old.exists() else None
    fd, tmp = tempfile.mkstemp(prefix=".patch-", dir=out.parent)
    os.close(fd)
    try:
        result = subprocess.run(
            [zstd, "-d", "--long=27", "-f", f"--patch-from={old}", str(patch), "-o", tmp],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not Path(tmp).exists():
            raise RuntimeError(f"zstd falló: {result.stderr.strip()[:200]}")
        if os.name != "nt" and old_mode is not None:
            os.chmod(tmp, old_mode)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


_DELTA_OP_ORDER = {"remove": 0, "add": 1, "patch": 2, "link": 3}


def apply_delta(
    root: Path,
    from_version: str,
    target_manifest: dict,
    delta: dict,
    payload_dir: Path,
) -> Path:
    """Construye y verifica staging a partir del árbol actual + delta.

    Devuelve la ruta de staging. Lanza ValueError si la verificación falla.
    """
    source = root / "versions" / from_version
    if not source.is_dir():
        raise ValueError(f"no existe la versión de origen: {source}")

    staging = root / "updates" / f"staging-{target_manifest['version']}"
    clone_tree(source, staging)
    staging_resolved = staging.resolve()
    payload_resolved = payload_dir.resolve()
    manifest_files = target_manifest.get("files") or {}

    try:
        operations = sorted(
            delta.get("operations", []),
            key=lambda item: _DELTA_OP_ORDER.get(item.get("op", ""), 99),
        )
        for op in operations:
            rel = op["path"]
            dest = _validate_rel_path(staging_resolved, rel)
            kind = op["op"]
            manifest_entry = manifest_files.get(rel) or {}

            if kind == "remove":
                if dest.is_symlink() or dest.is_file():
                    dest.unlink()
                elif dest.is_dir():
                    shutil.rmtree(dest)
            elif kind == "add":
                was_exec = _is_executable(dest)
                remote_path = _validate_rel_path(payload_resolved, op["remote"])
                _replace_from(remote_path, dest)
                if manifest_entry.get("executable") or was_exec:
                    _ensure_executable(dest)
            elif kind == "patch":
                if not dest.is_file() or dest.is_symlink():
                    raise ValueError(f"no se puede parchear {rel}: falta el archivo local")
                was_exec = _is_executable(dest)
                remote_path = _validate_rel_path(payload_resolved, op["remote"])
                _apply_patch(dest, remote_path, dest)
                if manifest_entry.get("executable") or was_exec:
                    _ensure_executable(dest)
            elif kind == "link":
                target = op["target"]
                _validate_symlink_target(staging_resolved, dest, target)
                if dest.exists() or dest.is_symlink():
                    dest.unlink()
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.symlink(target, dest)
            else:
                raise ValueError(f"operación desconocida: {kind}")

        # Asegurar permisos ejecutables declarados en el manifiesto destino
        for rel, entry in manifest_files.items():
            if entry.get("executable"):
                dest = _validate_rel_path(staging_resolved, rel)
                _ensure_executable(dest)

        problems = verify_tree(staging, target_manifest)
        if problems:
            raise ValueError(f"staging no verifica ({len(problems)} problemas): {problems[:5]}")
        return staging
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


def apply_full(archive: Path, root: Path, version: str) -> Path:
    """Extrae un tar.gz o zip completo en versions/<version>."""
    dest = root / "versions" / version
    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)

    if archive.suffix == ".zip":
        safe_extract_zip(archive, dest)
    else:
        safe_extract_tar(archive, dest)
    return dest


def commit(root: Path, staging: Path, version: str, manifest_path: Path) -> Path:
    """Activa el staging: lo mueve a versions/<version>, guarda el manifiesto y hace flip."""
    dest = root / "versions" / version
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    os.replace(staging, dest)

    manifests = root / "manifests"
    manifests.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(manifest_path, manifests / f"{version}.json")

    flip(root, version)
    return dest


def flip(root: Path, version: str) -> None:
    """Activa una versión de forma atómica, conservando la anterior."""
    previous = current_version(root)
    write_current(root, version, previous if previous != version else None)


def rollback(root: Path) -> str | None:
    """Vuelve a la versión anterior. Devuelve la versión activada."""
    state = read_current(root) or {}
    previous = state.get("previous")
    if not previous:
        return None
    write_current(root, previous, state.get("version"))
    return previous


def prune(root: Path, keep: int = 2) -> list[str]:
    """Borra versiones antiguas dejando las ``keep`` más recientes y poda manifiestos huérfanos."""
    versions_dir = root / "versions"
    if not versions_dir.is_dir():
        return []
    state = read_current(root) or {}
    protected = {v for v in (state.get("version"), state.get("previous")) if v}
    existing_protected = {v for v in protected if (versions_dir / v).is_dir()}
    candidates = [p for p in versions_dir.iterdir() if p.is_dir() and p.name not in existing_protected]
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    removed = []
    for path in candidates[max(0, keep - len(existing_protected)):]:
        try:
            shutil.rmtree(path)
            removed.append(path.name)
        except OSError:
            # una versión en uso puede no borrarse; se reintenta en el próximo arranque
            pass

    manifests_dir = root / "manifests"
    if manifests_dir.is_dir():
        remaining = {p.name for p in versions_dir.iterdir() if p.is_dir()}
        for mf in manifests_dir.glob("*.json"):
            if mf.stem not in remaining:
                try:
                    mf.unlink()
                except OSError:
                    pass
    return removed


# ── utilidad de línea de comandos (pruebas y CI) ─────────────────────────────


def _cli(argv: list[str]) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="updater")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_verify = sub.add_parser("verify")
    p_verify.add_argument("--root", required=True)
    p_verify.add_argument("--manifest", required=True)

    p_delta = sub.add_parser("apply-delta")
    p_delta.add_argument("--root", required=True)
    p_delta.add_argument("--from", dest="from_version", required=True)
    p_delta.add_argument("--manifest", required=True)
    p_delta.add_argument("--delta", required=True)
    p_delta.add_argument("--payload", required=True)

    p_flip = sub.add_parser("flip")
    p_flip.add_argument("--root", required=True)
    p_flip.add_argument("--version", required=True)

    p_prune = sub.add_parser("prune")
    p_prune.add_argument("--root", required=True)
    p_prune.add_argument("--keep", type=int, default=2)

    p_sig = sub.add_parser("verify-signature")
    p_sig.add_argument("--pub", required=True)
    p_sig.add_argument("--message", required=True)
    p_sig.add_argument("--signature", required=True)

    args = parser.parse_args(argv)

    if args.cmd == "verify":
        problems = verify_tree(Path(args.root), load_manifest(Path(args.manifest)), check_extras=True)
        print("OK" if not problems else f"{len(problems)} problemas: {problems[:10]}")
        return 0 if not problems else 1

    if args.cmd == "apply-delta":
        manifest = load_manifest(Path(args.manifest))
        delta = json.loads(Path(args.delta).read_text(encoding="utf-8"))
        staging = apply_delta(
            Path(args.root), args.from_version, manifest, delta, Path(args.payload)
        )
        print(f"staging verificado: {staging}")
        return 0

    if args.cmd == "flip":
        flip(Path(args.root), args.version)
        print(f"activo: {args.version}")
        return 0

    if args.cmd == "prune":
        print("borradas:", prune(Path(args.root), args.keep))
        return 0

    if args.cmd == "verify-signature":
        ok = verify_minisign(Path(args.pub), Path(args.message), Path(args.signature))
        print("firma OK" if ok else "firma inválida")
        return 0 if ok else 1

    return 2


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
