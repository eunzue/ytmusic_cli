from __future__ import annotations

import io
import json
import unittest
from typing import Self
from unittest.mock import patch
from urllib import error

from src.domain import AuthenticationFailedError, Credentials
from src.google_auth import GoogleYouTubeAuthGateway


class _FakeHTTPResponse:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestGoogleAuthGateway(unittest.TestCase):
    def test_login_and_logout_lifecycle(self) -> None:
        gateway = GoogleYouTubeAuthGateway()
        creds = Credentials("cid", "csec", "rtok")
        responses = [
            _FakeHTTPResponse({"access_token": "ya29.token"}),
            _FakeHTTPResponse({"items": [{"id": "UC01", "snippet": {"title": "Canal Test"}}]}),
        ]

        with patch("urllib.request.urlopen", side_effect=responses):
            session = gateway.login(creds)
            self.assertTrue(session.active)
            self.assertEqual(session.account_name, "Canal Test")

            gateway.logout(session)
            self.assertFalse(session.active)
            self.assertEqual(session.access_token, "")

    def test_http_error_raises_authentication_failed(self) -> None:
        gateway = GoogleYouTubeAuthGateway()
        creds = Credentials("cid", "csec", "invalid")
        http_err = error.HTTPError(
            url=gateway.TOKEN_URL,
            code=401,
            msg="Unauthorized",
            hdrs=None,
            fp=io.BytesIO(b'{"error": "invalid_grant"}'),
        )
        with (
            patch("urllib.request.urlopen", side_effect=http_err),
            self.assertRaises(AuthenticationFailedError),
        ):
            gateway.login(creds)
