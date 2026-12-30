"""Gate de CI/CD y release para Melomaniac.

Valida en una sola pasada:
1. ``pyflakes`` sobre todo el código Python (0 ``undefined name``; ignora firmas D-Bus).
2. Consistencia de versión entre ``core/config.py``, ``pyproject.toml`` y
   ``scripts/windows/installer.iss`` (y el tag ``vX.Y.Z`` si se indica ``--tag``).
3. Entrada válida de ``APP_VERSION`` en ``resources/whats_new/es.json`` y ``en.json``.
4. Paridad exacta de claves y ``{placeholders}`` entre ``resources/i18n/es.json`` y ``en.json``.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DBUS_EXEMPT = {"services/linux_tray.py", "services/mpris_service.py"}
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)(?:![rsa])?(?::[^}]*)?\}")


def _flatten_i18n(data: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in data.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(_flatten_i18n(v, key))
        elif isinstance(v, str):
            out[key] = v
    return out


def check_pyflakes() -> list[str]:
    targets = ["app.py", "core", "engine", "services", "ui", "scripts"]
    proc = subprocess.run(
        [sys.executable, "-m", "pyflakes", *targets],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode == 0:
        return []
    if "No module named pyflakes" in proc.stderr:
        return ["pyflakes no está instalado en el intérprete actual"]
    errors: list[str] = []
    for raw in (proc.stdout + "\n" + proc.stderr).splitlines():
        line = raw.strip()
        if not line:
            continue
        norm = line.replace("\\", "/")
        if any(norm.startswith(f"{ex}:") for ex in DBUS_EXEMPT):
            continue
        if "undefined name" in line or "unable to detect undefined names" in line:
            errors.append(line)
    return errors


def check_versions(tag: str | None) -> tuple[str, list[str]]:
    errors: list[str] = []
    cfg = (REPO_ROOT / "core" / "config.py").read_text(encoding="utf-8")
    m_cfg = re.search(r'^APP_VERSION\s*:\s*str\s*=\s*"([^"]+)"', cfg, re.M)
    app_ver = m_cfg.group(1) if m_cfg else ""
    if not app_ver:
        errors.append("No se encontró APP_VERSION en core/config.py")

    pyp = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    m_pyp = re.search(r'^version\s*=\s*"([^"]+)"', pyp, re.M)
    pyp_ver = m_pyp.group(1) if m_pyp else ""
    if pyp_ver != app_ver:
        errors.append(f"pyproject.toml version={pyp_ver!r} != core/config.py APP_VERSION={app_ver!r}")

    iss = (REPO_ROOT / "scripts" / "windows" / "installer.iss").read_text(encoding="utf-8")
    m_iss = re.search(r'^#define\s+MyAppVersion\s+"([^"]+)"', iss, re.M)
    iss_ver = m_iss.group(1) if m_iss else ""
    if iss_ver != app_ver:
        errors.append(f"installer.iss MyAppVersion={iss_ver!r} != APP_VERSION={app_ver!r}")

    if tag:
        clean = tag.lstrip("v").split("-", 1)[0]
        if clean != app_ver:
            errors.append(f"Tag base {clean!r} ({tag}) != APP_VERSION={app_ver!r}")

    return app_ver, errors


def check_whats_new(app_ver: str) -> list[str]:
    errors: list[str] = []
    if not app_ver:
        return errors
    for lang in ("es", "en"):
        path = REPO_ROOT / "resources" / "whats_new" / f"{lang}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        entry = data.get(app_ver)
        if not isinstance(entry, dict):
            errors.append(f"Falta entrada {app_ver!r} en resources/whats_new/{lang}.json")
            continue
        if not str(entry.get("headline", "")).strip():
            errors.append(f"whats_new/{lang}.json[{app_ver}]: headline vacío")
        if not str(entry.get("summary", "")).strip():
            errors.append(f"whats_new/{lang}.json[{app_ver}]: summary vacío")
        items = entry.get("items")
        if not isinstance(items, list) or not items:
            errors.append(f"whats_new/{lang}.json[{app_ver}]: items vacío")
            continue
        for idx, it in enumerate(items):
            for field in ("kind", "icon", "title", "body"):
                if not str((it or {}).get(field, "")).strip():
                    errors.append(f"whats_new/{lang}.json[{app_ver}].items[{idx}]: falta {field}")
    return errors


def check_i18n_parity() -> list[str]:
    errors: list[str] = []
    es = _flatten_i18n(json.loads((REPO_ROOT / "resources" / "i18n" / "es.json").read_text(encoding="utf-8")))
    en = _flatten_i18n(json.loads((REPO_ROOT / "resources" / "i18n" / "en.json").read_text(encoding="utf-8")))
    only_es = sorted(set(es) - set(en))
    only_en = sorted(set(en) - set(es))
    if only_es:
        errors.append(f"Claves solo en es.json ({len(only_es)}): {only_es[:10]}")
    if only_en:
        errors.append(f"Claves solo en en.json ({len(only_en)}): {only_en[:10]}")
    for k in sorted(set(es) & set(en)):
        p_es = set(PLACEHOLDER_RE.findall(es[k]))
        p_en = set(PLACEHOLDER_RE.findall(en[k]))
        if p_es != p_en:
            errors.append(f"i18n placeholder mismatch en {k}: es={sorted(p_es)} en={sorted(p_en)}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Melomaniac CI & Release Gate")
    parser.add_argument("--tag", default="", help="Tag opcional de release (ej. v5.14.0)")
    parser.add_argument("--skip-pyflakes", action="store_true", help="Omitir chequeo de pyflakes")
    args = parser.parse_args(argv)

    all_errors: list[str] = []

    if not args.skip_pyflakes:
        pf_err = check_pyflakes()
        if pf_err:
            all_errors.extend(f"[pyflakes] {e}" for e in pf_err)
        else:
            print("[OK] pyflakes: 0 undefined names")

    app_ver, ver_err = check_versions(args.tag.strip() or None)
    if ver_err:
        all_errors.extend(f"[version] {e}" for e in ver_err)
    else:
        print(f"[OK] version consistency: {app_ver}")

    wn_err = check_whats_new(app_ver)
    if wn_err:
        all_errors.extend(f"[whats_new] {e}" for e in wn_err)
    else:
        print(f"[OK] whats_new es/en: {app_ver} presente")

    i18n_err = check_i18n_parity()
    if i18n_err:
        all_errors.extend(f"[i18n] {e}" for e in i18n_err)
    else:
        print("[OK] i18n parity: es.json == en.json")

    if all_errors:
        print("\nFALLOS EN CI/RELEASE GATE:", file=sys.stderr)
        for err in all_errors:
            print(f"  - {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
