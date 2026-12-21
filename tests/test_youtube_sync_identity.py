"""Identificación de cuenta YouTube Music con respuestas simuladas."""

import unittest
from unittest.mock import Mock

from services.platforms.youtube import YouTubeClient


def menu(*handles):
    return {"actions": [{
        "openPopupAction": {"popup": {"multiPageMenuRenderer": {"header": {
            "activeAccountHeaderRenderer": {
                "accountName": {"runs": [{"text": "Cuenta de prueba"}]},
                "channelHandle": {"runs": [{"text": handle}]},
            },
        }}}},
    } for handle in handles]}


class TestYouTubeSyncIdentity(unittest.IsolatedAsyncioTestCase):
    async def test_verify_active_menu_and_resolve_canonical_id(self):
        client = YouTubeClient()
        self.addCleanup(client._yt_http_session.close)
        active = Mock()
        client._ytm = active
        ucid = "UC" + "x" * 22
        active._send_request.side_effect = [
            menu("@CanalMúsica"),
            {"endpoint": {"browseEndpoint": {"browseId": ucid}}},
        ]
        self.assertEqual(await client.current_account_id(), ucid)
        active._check_auth.assert_called_once()
        self.assertEqual(active._send_request.call_args.args, (
            "navigation/resolve_url", {"url": "https://music.youtube.com/@CanalM%C3%BAsica"},
        ))

    async def test_unknown_or_ambiguous_account_never_resolves_a_channel(self):
        client = YouTubeClient()
        self.addCleanup(client._yt_http_session.close)
        client._ytm = Mock()
        for payload in (menu("@uno", "@dos"), menu("@mal/../otro"), {"actions": []}):
            client._ytm._send_request.reset_mock()
            client._ytm._send_request.return_value = payload
            self.assertIsNone(await client.current_account_id())
            client._ytm._send_request.assert_called_once_with("account/account_menu", {})

    async def test_account_swapped_during_lookup_denies_observation(self):
        client = YouTubeClient()
        self.addCleanup(client._yt_http_session.close)
        old = Mock()
        client._ytm = old

        def send(endpoint, payload):
            if endpoint == "account/account_menu":
                return menu("@canal")
            client._ytm = Mock()
            return {"endpoint": {"browseEndpoint": {"browseId": "UC" + "a" * 22}}}

        old._send_request.side_effect = send
        self.assertIsNone(await client.current_account_id())
