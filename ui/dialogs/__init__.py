"""Diálogos modales y flujos de organización, transferencia, exportación y recuperación."""

from __future__ import annotations

import importlib

_LAZY_EXPORTS: dict[str, tuple[str, str]] = {
    "AlternativeSearchPanel": ("ui.dialogs.recovery_panel", "AlternativeSearchPanel"),
    "PlaylistMetaDialog": ("ui.dialogs.playlist_meta_dialog", "PlaylistMetaDialog"),
    "PlaylistMetaResult": ("ui.dialogs.playlist_meta_dialog", "PlaylistMetaResult"),
    "RecoveryCandidate": ("ui.dialogs.recovery_panel", "RecoveryCandidate"),
    "TransferReportDialog": ("ui.dialogs.transfer_report", "TransferReportDialog"),
    "execute_new_playlist_transfer": ("ui.dialogs.transfer_dialog", "execute_new_playlist_transfer"),
    "open_export_dialog": ("ui.dialogs.export_dialog", "open_export_dialog"),
    "open_feedback_dialog": ("ui.dialogs.feedback_dialog", "open_feedback_dialog"),
    "open_merge_dialog": ("ui.dialogs.merge_dialog", "open_merge_dialog"),
    "open_transfer_dialog": ("ui.dialogs.transfer_dialog", "open_transfer_dialog"),
    "open_update_dialog": ("ui.dialogs.update_dialog", "open_update_dialog"),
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
