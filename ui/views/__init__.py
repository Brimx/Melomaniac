"""Vistas de primer nivel del shell: Biblioteca, Detalle, Descargas y Configuración."""

from __future__ import annotations

import importlib

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "ConfigView": ("ui.views.config_view", "ConfigView"),
    "DownloadsView": ("ui.views.downloads_view", "DownloadsView"),
    "LibraryView": ("ui.views.library_view", "LibraryView"),
    "PlaylistDetailView": ("ui.views.playlist_detail_view", "PlaylistDetailView"),
}

__all__ = list(_LAZY_EXPORTS)


def __getattr__(name: str):
    target = _LAZY_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    mod_name, attr_name = target
    value = getattr(importlib.import_module(mod_name), attr_name)
    globals()[name] = value
    return value
