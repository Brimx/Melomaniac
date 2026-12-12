"""Load ytmusicapi catalogs from the Android Python application archive."""

import gettext
from importlib.resources import files
from types import SimpleNamespace


def _translation(domain, localedir=None, languages=None):
    try:
        return gettext.translation(domain, localedir=localedir, languages=languages)
    except FileNotFoundError:
        if domain == "base":
            locales = files("ytmusicapi").joinpath("locales")
            for language in languages or ():
                catalog = locales.joinpath(language, "LC_MESSAGES", "base.mo")
                if catalog.is_file():
                    with catalog.open("rb") as stream:
                        return gettext.GNUTranslations(stream)
        raise


def enable_packaged_ytmusic_locales() -> None:
    """Adapt only the lookup used by the pinned ytmusicapi client."""
    try:
        from ytmusicapi import ytmusic
    except ImportError:
        return

    ytmusic.gettext = SimpleNamespace(translation=_translation)
