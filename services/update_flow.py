"""
services/update_flow.py — Orquestador de actualizaciones firmadas y delta
═════════════════════════════════════════════════════════════════════════
Conecta ``services/updater.py`` con los assets publicados en GitHub Releases:

1. Descarga ``latest.json`` + ``latest.json.minisig`` desde
   ``releases/latest/download/`` (sin consumir cuota de la API de GitHub).
2. Verifica la firma Ed25519/minisign contra ``resources/minisign.pub``.
   Regla de seguridad: sin firma válida, la política se degrada a ``NOTIFY``.
3. Detecta el canal de instalación, si hay layout versionado y si se requiere
   elevación (UAC en Windows).
4. Descarga el parche delta (con fallback automático a descarga completa),
   verifica SHA-256, construye ``staging``, hace ``commit`` + ``prune`` y deja
   listo el relanzamiento.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import httpx

from core.i18n import t
from core.platform import is_android
from engine.download_paths import resolve_zstd_path
from core.config import (
    APP_VERSION,
    BUILD_VERSION,
    REPO_URL,
    UPDATE_DOWNLOAD_TIMEOUT,
    UPDATE_HTTP_TIMEOUT,
    UPDATE_LATEST_SIG_URL,
    UPDATE_LATEST_URL,
)
from services.update_checker import check_for_updates, parse_semver, system_package_update_hint
from services.updater import (
    Channel,
    MANIFEST_FILE,
    Policy,
    SYSTEM_CHANNELS,
    apply_delta,
    commit,
    current_version,
    detect_channel,
    launch_elevated_windows,
    load_manifest,
    policy_for,
    prune,
    relaunch_app,
    requires_elevation,
    resolve_install_root,
    resolve_launcher_path,
    safe_extract_tar,
    safe_extract_zip,
    sha256_file,
    verify_minisign,
    verify_tree,
)

CHANNEL_LABELS: dict[Channel, str] = {
    Channel.APPIMAGE: "Linux · AppImage",
    Channel.TARBALL: "services.update.channel_tarball",
    Channel.PORTABLE: "Portable",
    Channel.INNO: "services.update.channel_inno",
    Channel.SOURCE: "services.update.channel_source",
    Channel.AUR: "Arch · pacman",
    Channel.APT: "Debian/Ubuntu · APT",
    Channel.DNF: "Fedora · DNF",
    Channel.FLATPAK: "Flatpak",
    Channel.SNAP: "Snap",
    Channel.ANDROID: "Android · APK",
}


@dataclass(frozen=True)
class UpdateProgress:
    """Instantánea de progreso durante descarga y aplicación."""

    phase: str  # "downloading" | "verifying" | "applying" | "ready" | "error"
    message: str
    downloaded_bytes: int = 0
    total_bytes: int = 0

    @property
    def fraction(self) -> float | None:
        if self.total_bytes > 0:
            return min(1.0, max(0.0, self.downloaded_bytes / self.total_bytes))
        return None


@dataclass(frozen=True)
class UpdatePlan:
    """Plan resuelto tras comprobar ``latest.json`` + firma + canal local."""

    checked: bool
    has_update: bool
    current_version: str
    latest_version: str
    channel: Channel
    policy: Policy
    signed: bool
    can_auto_update: bool
    uses_delta: bool
    needs_elevation: bool
    install_root: Path | None
    has_versioned_layout: bool
    platform_key: str
    asset_url: str
    asset_sha256: str
    asset_size: int
    manifest_url: str = ""
    manifest_sha256: str = ""
    delta_url: str = ""
    delta_json_url: str = ""
    delta_index_sha256: str = ""
    delta_sha256: str = ""
    delta_size: int = 0
    setup_fallback_url: str = ""
    setup_fallback_sha256: str = ""
    notes_url: str = ""
    instructions: str = ""
    error_message: str | None = None

    @property
    def effective_download_size(self) -> int:
        if self.uses_delta and self.delta_size > 0:
            return self.delta_size
        return self.asset_size

    @property
    def channel_label(self) -> str:
        return t(CHANNEL_LABELS.get(self.channel, self.channel.value))


@dataclass(frozen=True)
class ApplyResult:
    """Resultado de descargar y aplicar una actualización."""

    ok: bool
    requires_restart: bool = False
    used_delta: bool = False
    installer_started: bool = False
    launcher_path: Path | None = None
    error: str = ""
    cancelled: bool = False


def format_bytes(size: int) -> str:
    """Formatea un tamaño en bytes de forma legible (KB / MB)."""
    if size <= 0:
        return ""
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.0f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def resolve_pubkey_path() -> Path | None:
    """Localiza ``resources/minisign.pub`` tanto en desarrollo como empaquetado."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "resources" / "minisign.pub")
    candidates.append(Path(__file__).resolve().parent.parent / "resources" / "minisign.pub")
    try:
        candidates.append(Path(sys.executable).resolve().parent / "resources" / "minisign.pub")
    except Exception:
        pass
    for path in candidates:
        if path.is_file():
            return path
    return None


def _select_platform_key(channel: Channel) -> str:
    if channel is Channel.ANDROID:
        return "android-apk"
    if channel is Channel.APPIMAGE:
        return "linux-x86_64-appimage"
    # Setup administra su instalación aunque el ejecutable use un layout versionado.
    if channel is Channel.INNO:
        return "windows-x86_64-setup"
    if sys.platform == "win32":
        return "windows-x86_64"
    if sys.platform == "darwin":
        return "macos-arm64"
    return "linux-x86_64"


def _instructions_for(
    channel: Channel,
    *,
    has_update: bool,
    latest_version: str,
    signed: bool,
    can_auto_update: bool,
    uses_delta: bool,
    needs_elevation: bool,
) -> str:
    if not has_update:
        return t("services.update.current")
    if channel in SYSTEM_CHANNELS:
        return t("services.update.available_managed", version=latest_version, hint=system_package_update_hint(channel))
    if channel is Channel.SOURCE:
        return t("services.update.available_source", version=latest_version)
    if not signed:
        return t("services.update.unsigned", version=latest_version)
    if can_auto_update:
        mode = t("services.update.mode_delta") if uses_delta else t("services.update.mode_full")
        uac = t("services.update.admin_prompt") if needs_elevation else ""
        return t("services.update.ready_to_install", version=latest_version, mode=mode, uac=uac)
    return t("services.update.available_github", version=latest_version)


def _headers() -> dict[str, str]:
    return {
        "User-Agent": f"Melomaniac/{APP_VERSION} ({REPO_URL})",
        "Accept": "application/json, application/octet-stream",
    }


def _fallback_plan_from_legacy(
    legacy_info: Any,
    channel: Channel,
    install_root: Path | None,
    has_versioned_layout: bool,
) -> UpdatePlan:
    return UpdatePlan(
        checked=bool(legacy_info.checked),
        has_update=bool(legacy_info.has_update),
        current_version=str(legacy_info.current_version),
        latest_version=str(legacy_info.latest_version),
        channel=channel,
        policy=Policy.NOTIFY,
        signed=False,
        can_auto_update=False,
        uses_delta=False,
        needs_elevation=False,
        install_root=install_root,
        has_versioned_layout=has_versioned_layout,
        platform_key="",
        asset_url=str(legacy_info.download_url or legacy_info.release_url or f"{REPO_URL}/releases"),
        asset_sha256="",
        asset_size=0,
        notes_url=str(legacy_info.release_url or f"{REPO_URL}/releases"),
        instructions=str(legacy_info.instructions or ""),
        error_message=legacy_info.error_message,
    )


async def check_update(
    *,
    timeout_sec: float = UPDATE_HTTP_TIMEOUT,
    latest_url: str = UPDATE_LATEST_URL,
    sig_url: str = UPDATE_LATEST_SIG_URL,
    pubkey_path: Path | None = None,
    install_root: Path | None = None,
    channel: Channel | None = None,
    current_ver: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> UpdatePlan:
    """Consulta ``latest.json`` + ``.minisig``, verifica firma y resuelve la política."""
    root = install_root if install_root is not None else resolve_install_root()
    detected_channel = channel if channel is not None else detect_channel(root=root)
    base_policy = policy_for(detected_channel)
    has_versioned_layout = (root / MANIFEST_FILE).is_file() and (root / "versions").is_dir()
    active_ver = current_ver or (current_version(root) if has_versioned_layout else None) or BUILD_VERSION
    pub = pubkey_path if pubkey_path is not None else resolve_pubkey_path()

    try:
        async with httpx.AsyncClient(
            timeout=timeout_sec,
            follow_redirects=True,
            headers=_headers(),
            transport=transport,
        ) as client:
            resp = await client.get(latest_url)
            if resp.status_code == 404:
                # Releases anteriores a la publicación de latest.json: fallback solo aviso
                if transport is None:
                    legacy = await check_for_updates(timeout_sec=timeout_sec)
                    return _fallback_plan_from_legacy(
                        legacy, detected_channel, root, has_versioned_layout
                    )
                return UpdatePlan(
                    checked=True,
                    has_update=False,
                    current_version=active_ver,
                    latest_version=active_ver,
                    channel=detected_channel,
                    policy=Policy.NOTIFY,
                    signed=False,
                    can_auto_update=False,
                    uses_delta=False,
                    needs_elevation=False,
                    install_root=root,
                    has_versioned_layout=has_versioned_layout,
                    platform_key="",
                    asset_url=f"{REPO_URL}/releases",
                    asset_sha256="",
                    asset_size=0,
                    notes_url=f"{REPO_URL}/releases",
                    instructions=t("services.update.metadata_missing"),
                )

            if not resp.is_success:
                return UpdatePlan(
                    checked=False,
                    has_update=False,
                    current_version=active_ver,
                    latest_version=active_ver,
                    channel=detected_channel,
                    policy=Policy.NOTIFY,
                    signed=False,
                    can_auto_update=False,
                    uses_delta=False,
                    needs_elevation=False,
                    install_root=root,
                    has_versioned_layout=has_versioned_layout,
                    platform_key="",
                    asset_url=f"{REPO_URL}/releases",
                    asset_sha256="",
                    asset_size=0,
                    notes_url=f"{REPO_URL}/releases",
                    instructions=t("services.update.server_unavailable"),
                    error_message=f"HTTP {resp.status_code}",
                )

            raw_latest = resp.content
            data: dict[str, Any] = json.loads(raw_latest.decode("utf-8"))

            # Verificar firma minisign obligatoria para auto-actualización (no aplica en Android)
            signed = False
            if detected_channel is not Channel.ANDROID and pub is not None and pub.is_file():
                sig_resp = await client.get(sig_url)
                if sig_resp.is_success:
                    with tempfile.TemporaryDirectory(prefix="melomaniac-sig-") as tmp_dir:
                        msg_file = Path(tmp_dir) / "latest.json"
                        sig_file = Path(tmp_dir) / "latest.json.minisig"
                        msg_file.write_bytes(raw_latest)
                        sig_file.write_bytes(sig_resp.content)
                        try:
                            signed = await asyncio.to_thread(
                                verify_minisign, pub, msg_file, sig_file
                            )
                        except Exception:
                            signed = False

    except httpx.TimeoutException:
        return UpdatePlan(
            checked=False,
            has_update=False,
            current_version=active_ver,
            latest_version=active_ver,
            channel=detected_channel,
            policy=Policy.NOTIFY,
            signed=False,
            can_auto_update=False,
            uses_delta=False,
            needs_elevation=False,
            install_root=root,
            has_versioned_layout=has_versioned_layout,
            platform_key="",
            asset_url=f"{REPO_URL}/releases",
            asset_sha256="",
            asset_size=0,
            notes_url=f"{REPO_URL}/releases",
            instructions=t("services.update.check_timeout"),
            error_message=t("services.update.network_timeout"),
        )
    except Exception as exc:
        return UpdatePlan(
            checked=False,
            has_update=False,
            current_version=active_ver,
            latest_version=active_ver,
            channel=detected_channel,
            policy=Policy.NOTIFY,
            signed=False,
            can_auto_update=False,
            uses_delta=False,
            needs_elevation=False,
            install_root=root,
            has_versioned_layout=has_versioned_layout,
            platform_key="",
            asset_url=f"{REPO_URL}/releases",
            asset_sha256="",
            asset_size=0,
            notes_url=f"{REPO_URL}/releases",
            instructions=t("services.update.github_unavailable"),
            error_message=str(exc),
        )

    latest_ver = str(data.get("version") or "").strip().lstrip("vV") or active_ver
    has_update = parse_semver(latest_ver) > parse_semver(active_ver)
    notes_url = str(data.get("notes_url") or "").strip() or f"{REPO_URL}/releases/tag/v{latest_ver}"

    platforms: dict[str, Any] = data.get("platforms") or {}

    if detected_channel is Channel.ANDROID:
        android_entry: dict[str, Any] = (
            platforms.get("android-apk") or platforms.get("android") or {}
        )
        apk_url = str(android_entry.get("url") or "").strip() or notes_url
        instructions = (
            t("services.update.available_github", version=latest_ver)
            if has_update
            else t("services.update.current")
        )
        return UpdatePlan(
            checked=True,
            has_update=has_update,
            current_version=active_ver,
            latest_version=latest_ver,
            channel=Channel.ANDROID,
            policy=Policy.NOTIFY,
            signed=False,
            can_auto_update=False,
            uses_delta=False,
            needs_elevation=False,
            install_root=root,
            has_versioned_layout=False,
            platform_key="android-apk",
            asset_url=apk_url,
            asset_sha256=str(android_entry.get("sha256") or ""),
            asset_size=int(android_entry.get("size") or 0),
            notes_url=notes_url,
            instructions=instructions,
        )

    plat_key = _select_platform_key(detected_channel)
    entry: dict[str, Any] = platforms.get(plat_key) or {}
    setup_entry: dict[str, Any] = platforms.get("windows-x86_64-setup") or {}

    asset_url = str(entry.get("url") or "")
    asset_sha256 = str(entry.get("sha256") or "")
    asset_size = int(entry.get("size") or 0)

    base_download_url = asset_url.rsplit("/", 1)[0] if "/" in asset_url else ""
    manifest_name = str(entry.get("manifest") or "")
    manifest_sha256 = str(entry.get("manifest_sha256") or "")
    manifest_url = f"{base_download_url}/{manifest_name}" if (base_download_url and manifest_name) else ""

    delta_info = entry.get("delta") if isinstance(entry.get("delta"), dict) else None
    delta_url = ""
    delta_json_url = ""
    delta_index_sha256 = ""
    delta_sha256 = ""
    delta_size = 0
    uses_delta = False

    if (
        has_versioned_layout
        and delta_info is not None
        and str(delta_info.get("from") or "").lstrip("vV") == active_ver.lstrip("vV")
        and (root / "versions" / active_ver).is_dir()
        and resolve_zstd_path() is not None
        and manifest_url
        and manifest_sha256
    ):
        delta_url = str(delta_info.get("url") or "")
        delta_asset = str(delta_info.get("asset") or "")
        delta_sha256 = str(delta_info.get("sha256") or "")
        delta_index_sha256 = str(delta_info.get("index_sha256") or "")
        delta_size = int(delta_info.get("size") or 0)
        if (
            delta_url
            and delta_sha256
            and delta_index_sha256
            and delta_asset.endswith(".zip")
            and base_download_url
        ):
            delta_json_name = delta_asset[:-4] + ".json"
            delta_json_url = f"{base_download_url}/{delta_json_name}"
            uses_delta = True

    # Sin firma válida → degradación obligatoria a NOTIFY
    effective_policy = base_policy if signed else Policy.NOTIFY

    can_auto_update = (
        has_update
        and signed
        and effective_policy in (Policy.REPLACE_FILE, Policy.SILENT_REINSTALL)
        and bool(asset_url and asset_sha256)
    )

    # Canales TARBALL/PORTABLE requieren layout versionado real para auto-actualizar
    if detected_channel in (Channel.TARBALL, Channel.PORTABLE) and not has_versioned_layout:
        can_auto_update = False
        effective_policy = Policy.NOTIFY

    needs_elev = False
    if can_auto_update and os.name == "nt":
        if detected_channel is Channel.INNO or has_versioned_layout:
            needs_elev = requires_elevation(root)

    # En Windows sin permiso de escritura sobre Program Files, el Setup.exe es la vía elevada
    if (
        can_auto_update
        and needs_elev
        and not (setup_entry.get("url") and setup_entry.get("sha256"))
        and detected_channel is not Channel.INNO
    ):
        can_auto_update = False
        effective_policy = Policy.NOTIFY

    instructions = _instructions_for(
        detected_channel,
        has_update=has_update,
        latest_version=latest_ver,
        signed=signed,
        can_auto_update=can_auto_update,
        uses_delta=uses_delta,
        needs_elevation=needs_elev,
    )

    return UpdatePlan(
        checked=True,
        has_update=has_update,
        current_version=active_ver,
        latest_version=latest_ver,
        channel=detected_channel,
        policy=effective_policy,
        signed=signed,
        can_auto_update=can_auto_update,
        uses_delta=uses_delta,
        needs_elevation=needs_elev,
        install_root=root,
        has_versioned_layout=has_versioned_layout,
        platform_key=plat_key,
        asset_url=asset_url or notes_url,
        asset_sha256=asset_sha256,
        asset_size=asset_size,
        manifest_url=manifest_url,
        manifest_sha256=manifest_sha256,
        delta_url=delta_url,
        delta_json_url=delta_json_url,
        delta_index_sha256=delta_index_sha256,
        delta_sha256=delta_sha256,
        delta_size=delta_size,
        setup_fallback_url=str(setup_entry.get("url") or ""),
        setup_fallback_sha256=str(setup_entry.get("sha256") or ""),
        notes_url=notes_url,
        instructions=instructions,
    )


async def _download_file(
    client: httpx.AsyncClient,
    url: str,
    dest: Path,
    *,
    expected_size: int = 0,
    on_progress: Callable[[UpdateProgress], None] | None = None,
    phase_label: str = "",
    cancel_event: asyncio.Event | None = None,
) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    async with client.stream("GET", url) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length") or expected_size or 0)
        downloaded = 0
        with dest.open("wb") as fh:
            async for chunk in resp.aiter_bytes(chunk_size=1 << 16):
                if cancel_event is not None and cancel_event.is_set():
                    raise asyncio.CancelledError("Descarga cancelada por el usuario")
                fh.write(chunk)
                downloaded += len(chunk)
                if on_progress is not None:
                    on_progress(
                        UpdateProgress(
                            phase="downloading",
                            message=phase_label or t("services.update.download"),
                            downloaded_bytes=downloaded,
                            total_bytes=total,
                        )
                    )


def _extract_archive_to_staging(archive: Path, staging: Path, target_version: str) -> None:
    """Extrae un .tar.gz o .zip en ``staging``, resolviendo si trae ``versions/<ver>/``."""
    with tempfile.TemporaryDirectory(prefix="melomaniac-extract-") as tmp_dir:
        tmp = Path(tmp_dir)
        if archive.name.endswith(".zip"):
            safe_extract_zip(archive, tmp)
        else:
            safe_extract_tar(archive, tmp)

        entries = [p for p in tmp.iterdir() if p.is_dir()]
        root = entries[0] if len(entries) == 1 else tmp
        inner = root / "versions" / target_version
        source_tree = inner if inner.is_dir() else root

        if staging.exists():
            shutil.rmtree(staging)
        staging.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source_tree, staging, symlinks=True)


async def download_and_apply(
    plan: UpdatePlan,
    *,
    on_progress: Callable[[UpdateProgress], None] | None = None,
    cancel_event: asyncio.Event | None = None,
    timeout_sec: float = UPDATE_DOWNLOAD_TIMEOUT,
    transport: httpx.AsyncBaseTransport | None = None,
    appimage_path: Path | None = None,
) -> ApplyResult:
    """Descarga, verifica y aplica la actualización descrita por ``plan``."""
    if is_android() or plan.channel is Channel.ANDROID:
        return ApplyResult(
            ok=False,
            error=t("services.update.apply_unsupported"),
        )
    if not plan.can_auto_update or not plan.signed:
        return ApplyResult(
            ok=False,
            error=t("services.update.apply_unsupported"),
        )

    def _emit(phase: str, message: str, done: int = 0, total: int = 0) -> None:
        if on_progress is not None:
            on_progress(UpdateProgress(phase=phase, message=message, downloaded_bytes=done, total_bytes=total))

    def _check_cancelled() -> None:
        if cancel_event is not None and cancel_event.is_set():
            raise asyncio.CancelledError("Actualización cancelada por el usuario")

    try:
        async with httpx.AsyncClient(
            timeout=timeout_sec,
            follow_redirects=True,
            headers=_headers(),
            transport=transport,
        ) as client:
            # 1. Inno o Windows sin escritura: Setup.exe silencioso
            if (
                plan.policy is Policy.SILENT_REINSTALL
                or (plan.needs_elevation and plan.setup_fallback_url)
            ):
                setup_url = (
                    plan.asset_url
                    if plan.policy is Policy.SILENT_REINSTALL
                    else plan.setup_fallback_url
                )
                setup_sha = (
                    plan.asset_sha256
                    if plan.policy is Policy.SILENT_REINSTALL
                    else plan.setup_fallback_sha256
                )
                if not setup_sha:
                    return ApplyResult(
                        ok=False,
                        error=t("services.update.installer_hash_missing"),
                    )
                tmp_dir = Path(tempfile.mkdtemp(prefix="melomaniac-setup-"))
                setup_file = tmp_dir / f"Melomaniac-v{plan.latest_version}-Setup.exe"
                launched = False
                try:
                    await _download_file(
                        client,
                        setup_url,
                        setup_file,
                        expected_size=plan.asset_size,
                        on_progress=on_progress,
                        phase_label=t("services.update.download_installer"),
                        cancel_event=cancel_event,
                    )
                    _emit("verifying", t("services.update.verify_integrity"))
                    actual_sha = await asyncio.to_thread(sha256_file, setup_file)
                    if actual_sha != setup_sha:
                        return ApplyResult(
                            ok=False,
                            error=t("services.update.installer_hash_invalid"),
                        )
                    _check_cancelled()

                    _emit("applying", t("services.update.apply_installer"))
                    if plan.needs_elevation:
                        ok = await asyncio.to_thread(launch_elevated_windows, setup_file, ["/SILENT"])
                        if not ok:
                            return ApplyResult(
                                ok=False,
                                error=t("services.update.admin_denied"),
                            )
                        launched = True
                        _emit("ready", t("services.update.installer_elevated"))
                    else:
                        subprocess.Popen([str(setup_file), "/SILENT"], cwd=str(tmp_dir))
                        launched = True
                        _emit("ready", t("services.update.installer_started"))
                    return ApplyResult(ok=True, requires_restart=True, installer_started=True)
                finally:
                    if not launched:
                        shutil.rmtree(tmp_dir, ignore_errors=True)

            # 2. AppImage: descarga al lado y reemplazo atómico
            if plan.channel is Channel.APPIMAGE:
                target_ai = appimage_path
                if target_ai is None:
                    raw_env = os.environ.get("APPIMAGE")
                    target_ai = Path(raw_env).expanduser().resolve() if raw_env else None
                if target_ai is None or not target_ai.is_file():
                    return ApplyResult(ok=False, error=t("services.update.appimage_missing"))

                tmp_ai = target_ai.parent / f".{target_ai.name}.update.tmp"
                replaced = False
                try:
                    await _download_file(
                        client,
                        plan.asset_url,
                        tmp_ai,
                        expected_size=plan.asset_size,
                        on_progress=on_progress,
                        phase_label=t("services.update.download_appimage"),
                        cancel_event=cancel_event,
                    )
                    _emit("verifying", t("services.update.verify_integrity"))
                    actual_sha = await asyncio.to_thread(sha256_file, tmp_ai)
                    if actual_sha != plan.asset_sha256:
                        return ApplyResult(
                            ok=False,
                            error=t("services.update.appimage_hash_invalid"),
                        )
                    _check_cancelled()

                    _emit("applying", t("services.update.apply_appimage"))
                    tmp_ai.chmod(tmp_ai.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                    os.replace(tmp_ai, target_ai)
                    replaced = True
                finally:
                    if not replaced:
                        tmp_ai.unlink(missing_ok=True)

                _emit("ready", t("services.update.installed_restart", version=plan.latest_version))
                return ApplyResult(ok=True, requires_restart=True, launcher_path=target_ai)

            # 3. Layout versionado (TARBALL / PORTABLE / INNO híbrido por usuario)
            if not plan.has_versioned_layout:
                return ApplyResult(
                    ok=False,
                    error=t("services.update.layout_unsupported"),
                )
            root = plan.install_root
            if root is None:
                return ApplyResult(ok=False, error=t("services.update.install_folder_missing"))
            if not plan.manifest_url or not plan.manifest_sha256:
                return ApplyResult(
                    ok=False,
                    error=t("services.update.manifest_missing"),
                )

            updates_dir = root / "updates"
            updates_dir.mkdir(parents=True, exist_ok=True)
            manifest_path = updates_dir / f"manifest-{plan.latest_version}.json"
            staging_expected = updates_dir / f"staging-{plan.latest_version}"
            staging: Path | None = None
            committed = False
            used_delta = False

            try:
                await _download_file(
                    client,
                    plan.manifest_url,
                    manifest_path,
                    phase_label=t("services.update.download_manifest"),
                    cancel_event=cancel_event,
                )
                _emit("verifying", t("services.update.verify_manifest"))
                actual_manifest_sha = await asyncio.to_thread(sha256_file, manifest_path)
                if actual_manifest_sha != plan.manifest_sha256:
                    return ApplyResult(
                        ok=False,
                        error=t("services.update.manifest_hash_invalid"),
                    )

                # 3a. Intento delta
                if (
                    plan.uses_delta
                    and plan.delta_url
                    and plan.delta_json_url
                    and plan.delta_sha256
                    and plan.delta_index_sha256
                ):
                    delta_zip = updates_dir / f"delta-{plan.current_version}-{plan.latest_version}.zip"
                    delta_json_path = updates_dir / f"delta-{plan.current_version}-{plan.latest_version}.json"
                    payload_dir = updates_dir / f"payload-{plan.latest_version}"
                    try:
                        await _download_file(
                            client,
                            plan.delta_json_url,
                            delta_json_path,
                            phase_label=t("services.update.download_delta_index"),
                            cancel_event=cancel_event,
                        )
                        actual_index_sha = await asyncio.to_thread(sha256_file, delta_json_path)
                        if actual_index_sha != plan.delta_index_sha256:
                            raise ValueError(t("services.update.delta_index_hash_invalid"))

                        await _download_file(
                            client,
                            plan.delta_url,
                            delta_zip,
                            expected_size=plan.delta_size,
                            on_progress=on_progress,
                            phase_label=t("services.update.download_delta"),
                            cancel_event=cancel_event,
                        )
                        _emit("verifying", t("services.update.verify_delta"))
                        actual_delta_sha = await asyncio.to_thread(sha256_file, delta_zip)
                        if actual_delta_sha != plan.delta_sha256:
                            raise ValueError(t("services.update.delta_hash_invalid"))

                        _emit("applying", t("services.update.apply_delta"))

                        def _run_delta() -> Path:
                            if payload_dir.exists():
                                shutil.rmtree(payload_dir)
                            safe_extract_zip(delta_zip, payload_dir)
                            manifest_data = load_manifest(manifest_path)
                            delta_data = json.loads(delta_json_path.read_text(encoding="utf-8"))
                            return apply_delta(root, plan.current_version, manifest_data, delta_data, payload_dir)

                        staging = await asyncio.to_thread(_run_delta)
                        used_delta = True
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        # Fallback limpio a descarga completa
                        staging = None
                        used_delta = False
                    finally:
                        delta_zip.unlink(missing_ok=True)
                        delta_json_path.unlink(missing_ok=True)
                        shutil.rmtree(payload_dir, ignore_errors=True)

                # 3b. Descarga completa (directa o fallback de delta)
                if staging is None:
                    ext = ".zip" if plan.asset_url.endswith(".zip") else ".tar.gz"
                    archive_path = updates_dir / f"full-{plan.latest_version}{ext}"
                    try:
                        await _download_file(
                            client,
                            plan.asset_url,
                            archive_path,
                            expected_size=plan.asset_size,
                            on_progress=on_progress,
                            phase_label=t("services.update.download_full"),
                            cancel_event=cancel_event,
                        )
                        _emit("verifying", t("services.update.verify_full"))
                        actual_full_sha = await asyncio.to_thread(sha256_file, archive_path)
                        if actual_full_sha != plan.asset_sha256:
                            return ApplyResult(
                                ok=False,
                                error=t("services.update.full_hash_invalid"),
                            )

                        _emit("applying", t("services.update.apply_full"))

                        def _run_full() -> Path:
                            _extract_archive_to_staging(archive_path, staging_expected, plan.latest_version)
                            problems = verify_tree(staging_expected, load_manifest(manifest_path))
                            if problems:
                                shutil.rmtree(staging_expected, ignore_errors=True)
                                raise ValueError(
                                    f"El paquete extraído no coincide con el manifiesto ({len(problems)} diferencias)."
                                )
                            return staging_expected

                        staging = await asyncio.to_thread(_run_full)
                    finally:
                        archive_path.unlink(missing_ok=True)

                # 3c. Commit atómico + poda
                _check_cancelled()
                _emit("applying", t("services.update.activate"))

                def _finalize() -> None:
                    _check_cancelled()
                    assert staging is not None
                    commit(root, staging, plan.latest_version, manifest_path)
                    prune(root, keep=2)

                await asyncio.to_thread(_finalize)
                committed = True
            finally:
                manifest_path.unlink(missing_ok=True)
                if not committed:
                    if staging is not None and staging.exists():
                        shutil.rmtree(staging, ignore_errors=True)
                    if staging_expected.exists():
                        shutil.rmtree(staging_expected, ignore_errors=True)

            launcher = resolve_launcher_path(root)
            _emit("ready", t("services.update.ready_restart", version=plan.latest_version))
            return ApplyResult(
                ok=True,
                requires_restart=True,
                used_delta=used_delta,
                launcher_path=launcher,
            )

    except asyncio.CancelledError:
        return ApplyResult(ok=False, cancelled=True, error=t("services.update.cancelled"))
    except httpx.HTTPError as exc:
        return ApplyResult(ok=False, error=t("services.update.download_network_error", error=exc))
    except Exception as exc:
        return ApplyResult(ok=False, error=t("services.update.apply_failed", error=exc))


__all__ = [
    "CHANNEL_LABELS",
    "ApplyResult",
    "UpdatePlan",
    "UpdateProgress",
    "check_update",
    "download_and_apply",
    "format_bytes",
    "relaunch_app",
    "resolve_pubkey_path",
]
