from __future__ import annotations

import json
from urllib import error, parse, request

from src.domain import AuthenticationFailedError, AuthSession, Credentials


class GoogleYouTubeAuthGateway:
    """Adaptador OAuth2 + YouTube Data API v3 usando exclusivamente librería estándar."""

    TOKEN_URL = "https://oauth2.googleapis.com/token"
    CHANNEL_URL = "https://www.googleapis.com/youtube/v3/channels?part=snippet&mine=true"

    def __init__(self, timeout_seconds: float = 10.0) -> None:
        self._timeout = timeout_seconds

    def login(self, credentials: Credentials) -> AuthSession:
        access_token = self._exchange_refresh_token(credentials)
        account_id, account_name = self._fetch_account_profile(access_token)
        return AuthSession(
            account_name=account_name,
            account_id=account_id,
            access_token=access_token,
        )

    def logout(self, session: AuthSession) -> None:
        session.invalidate()

    def _exchange_refresh_token(self, credentials: Credentials) -> str:
        payload = parse.urlencode({
            "client_id": credentials.client_id,
            "client_secret": credentials.client_secret,
            "refresh_token": credentials.refresh_token,
            "grant_type": "refresh_token",
        }).encode("utf-8")

        req = request.Request(
            self.TOKEN_URL,
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        data = self._send_json(req, "No se pudo obtener el token de acceso OAuth2")
        token = data.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise AuthenticationFailedError("Respuesta OAuth2 sin access_token válido.")
        return token

    def _fetch_account_profile(self, access_token: str) -> tuple[str, str]:
        req = request.Request(
            self.CHANNEL_URL,
            headers={"Authorization": f"Bearer {access_token}"},
            method="GET",
        )
        data = self._send_json(req, "No se pudo verificar el perfil en YouTube Music")
        items = data.get("items")
        if not isinstance(items, list) or not items:
            raise AuthenticationFailedError("La cuenta no tiene un canal de YouTube Music asociado.")

        channel = items[0]
        channel_id = str(channel.get("id", "desconocido"))
        title = str(channel.get("snippet", {}).get("title", "Usuario"))
        return channel_id, title

    def _send_json(self, req: request.Request, context_msg: str) -> dict:
        try:
            with request.urlopen(req, timeout=self._timeout) as response:
                body = response.read().decode("utf-8")
                return json.loads(body)
        except error.HTTPError as exc:
            raise AuthenticationFailedError(f"{context_msg} (HTTP {exc.code})") from exc
        except (error.URLError, json.JSONDecodeError) as exc:
            raise AuthenticationFailedError(f"{context_msg}: {exc}") from exc
