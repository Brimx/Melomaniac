"""Ponderación de playlists para el perfil musical."""

from core.config import LOCAL_LIBRARY_LABEL
from core.library_models import PlaylistSummary
from services import settings_store


def can_set_profile_inclusion(summary: PlaylistSummary) -> bool:
    return bool(summary.id) and (
        summary.platform == LOCAL_LIBRARY_LABEL
        or (
            summary.platform in {"Apple Music", "YouTube Music", "Spotify"}
            and bool(summary.account_ref)
        )
    )


def profile_weight(summary: PlaylistSummary) -> float:
    if not can_set_profile_inclusion(summary):
        return 0.0
    override = settings_store.playlist_profile_inclusion(
        summary.platform, summary.account_ref, summary.id,
    )
    if override is False:
        return 0.0
    if summary.profile_kind == "collaborative":
        return 0.5
    if override is True or summary.platform == LOCAL_LIBRARY_LABEL:
        return 1.0
    if summary.platform == "YouTube Music":
        canonical_id = summary.id.removeprefix("VL")
        if canonical_id == "LM":
            return 1.0
        if canonical_id.startswith("RD"):
            return 0.0
    if summary.platform == "Spotify" and summary.id == "collection:tracks":
        return 1.0
    if summary.profile_kind == "favorites":
        return 1.0
    if summary.profile_kind in {"automatic", "editorial", "foreign"}:
        return 0.0
    return 1.0 if summary.is_owned is True else 0.0


def toggle_profile_inclusion(summary: PlaylistSummary) -> None:
    if can_set_profile_inclusion(summary):
        settings_store.set_playlist_profile_inclusion(
            summary.platform, summary.account_ref, summary.id, profile_weight(summary) == 0.0,
        )
