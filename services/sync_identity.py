"""Vínculos privados de sesión para operaciones automáticas. Nunca guarda credenciales."""
from __future__ import annotations

import asyncio
import hashlib

from services.platforms._common import GLOBAL_API_SEMAPHORE


def account_id_for(platform: str, identifier: str) -> str:
    if not isinstance(identifier, str) or not identifier.strip():
        raise ValueError("Identidad ausente")
    return hashlib.sha256(f"melomaniac/sync/v1:{platform}:{identifier.strip()}".encode()).hexdigest()


class AccountVerifier:
    """Exigir identidad estable. Los tokens, cookies y nombres de perfil no acreditan cuentas."""

    def __init__(self, api):
        self.api = api
        self._spotify_login = None
        self._spotify_identity = None

    async def account_for(self, platform: str) -> str | None:
        try:
            if platform == "Spotify":
                login = self.api._spotify._sp_login
                if not login or not login.logged_in or self.api.spotify_auth_error:
                    return None
                if login is not self._spotify_login:
                    async with GLOBAL_API_SEMAPHORE:
                        username = await asyncio.to_thread(self._spotify_username, login)
                    if login is not self.api._spotify._sp_login:
                        return None
                    self._spotify_identity = account_id_for(platform, username)
                    self._spotify_login = login
                return self._spotify_identity
            if platform == "YouTube Music" and not self.api.youtube_auth_error:
                client = self.api._youtube
                session = client._ytm
                if session is not None:
                    channel = await client.current_account_id()
                    if channel and session is client._ytm:
                        return account_id_for(platform, channel)
            if platform == "Apple Music" and not self.api.apple_auth_error:
                client = getattr(self.api, "_apple", None)
                headers = getattr(client, "_am_headers", None) or {}
                token = str(headers.get("media-user-token") or "").strip()
                if token:
                    return account_id_for("Apple Music/library", token)
        except Exception:
            # Nunca propagar la respuesta privada de perfil a informes ni al programador.
            return None
        return None

    @staticmethod
    def _spotify_username(login) -> str:
        from spotapi.user import User
        return User(login).username
