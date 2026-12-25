"""Toda importación interna debe existir, también las que viven dentro de funciones.

Un nombre que se queda atrás al dividir un módulo no falla al arrancar si se
importa bajo demanda: falla cuando el usuario abre esa pantalla.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGES = ("core", "engine", "services", "ui")


def _sources() -> list[Path]:
    files = [ROOT / "app.py"]
    for package in PACKAGES:
        files += sorted((ROOT / package).rglob("*.py"))
    return files


class ImportIntegrityTest(unittest.TestCase):
    def test_internal_imports_resolve(self) -> None:
        missing = []
        for path in _sources():
            rel = path.relative_to(ROOT)
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0] in PACKAGES and not importlib.util.find_spec(alias.name):
                            missing.append(f"{rel}:{node.lineno} {alias.name}")
                if not isinstance(node, ast.ImportFrom):
                    continue
                name = node.module or ""
                if node.level:
                    parts = rel.with_suffix("").parts[: -node.level]
                    name = ".".join((*parts, name)).rstrip(".")
                if name.split(".")[0] not in PACKAGES:
                    continue
                try:
                    module = importlib.import_module(name)
                except ModuleNotFoundError as exc:
                    if (exc.name or "").split(".")[0] in PACKAGES:
                        missing.append(f"{rel}:{node.lineno} {exc.name}")
                    continue  # biblioteca de otra plataforma (winrt, jnius…)
                for alias in node.names:
                    if alias.name == "*" or hasattr(module, alias.name):
                        continue
                    if hasattr(module, "__path__") and importlib.util.find_spec(f"{name}.{alias.name}"):
                        continue
                    missing.append(f"{rel}:{node.lineno} {name}.{alias.name}")
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
