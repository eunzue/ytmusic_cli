from __future__ import annotations

import json
import time
from typing import Any, NoReturn
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from src.domain import (
    AuthSession,
    CreatePlaylistRequest,
    PlaylistError,
    PlaylistItem,
    PlaylistSummary,
    QuotaExceededError,
)
from src.track_normalizer import build_youtube_canonical_key

_QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded"}


def parse_youtube_http_error(exc: HTTPError) -> tuple[str, str]:
    """Extrae (reason, message) del cuerpo JSON devuelto por Google APIs."""
    try:
        raw = exc.read().decode("utf-8", errors="replace")
        payload = json.loads(raw)
        if not isinstance(payload, dict):
            return "", f"HTTP {exc.code}"
        err = payload.get("error", {})
        if not isinstance(err, dict):
            return "", f"HTTP {exc.code}"
        message = str(err.get("message", f"HTTP {exc.code}"))
        errors = err.get("errors", [])
        reason = (
            str(errors[0].get("reason", ""))
            if isinstance(errors, list) and errors and isinstance(errors[0], dict)
            else ""
        )
        return reason, message
    except (OSError, json.JSONDecodeError, UnicodeDecodeError, AttributeError):
        return "", f"HTTP {exc.code}"


def raise_for_youtube_http_error(exc: HTTPError, context: str) -> NoReturn:
    reason, message = parse_youtube_http_error(exc)
    if exc.code == 403 and reason in _QUOTA_REASONS:
        raise QuotaExceededError(
            f"Cuota diaria de YouTube Data API excedida ({reason}): {message}"
        ) from exc
    detail = f"HTTP {exc.code}"
    if reason:
        detail = f"{detail} / {reason}"
    raise PlaylistError(f"{context} ({detail}: {message})") from exc


class YouTubePlaylistGateway:
    """Adaptador nativo contra YouTube Data API v3 para operaciones de listas."""

    PLAYLISTS_URL = "https://www.googleapis.com/youtube/v3/playlists"
    PLAYLIST_ITEMS_URL = "https://www.googleapis.com/youtube/v3/playlistItems"

    def __init__(
        self, timeout_seconds: float = 10.0, conflict_retry_delay: float = 1.0
    ) -> None:
        self._timeout = timeout_seconds
        self._conflict_retry_delay = conflict_retry_delay

    def list_playlists(self, session: AuthSession) -> list[PlaylistSummary]:
        if not session.active:
            raise PlaylistError("La sesión no está activa.")

        playlists: list[PlaylistSummary] = []
        page_token: str | None = None

        while True:
            payload = self._fetch_playlists_page(session.access_token, page_token)
            for item in payload.get("items", []):
                playlists.append(self._parse_playlist(item))

            page_token = payload.get("nextPageToken")
            if not page_token:
                break

        return playlists

    def create_playlist(
        self, session: AuthSession, request_data: CreatePlaylistRequest
    ) -> PlaylistSummary:
        if not session.active:
            raise PlaylistError("La sesión no está activa.")

        title = request_data.title.strip()
        if not title:
            raise PlaylistError("El nombre de la lista no puede estar vacío.")

        url = f"{self.PLAYLISTS_URL}?{urlencode({'part': 'snippet,status'})}"
        body = json.dumps(
            {
                "snippet": {
                    "title": title,
                    "description": request_data.description,
                },
                "status": {
                    "privacyStatus": request_data.privacy_status.value,
                },
            }
        ).encode("utf-8")

        request = Request(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {session.access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json; charset=utf-8",
            },
            method="POST",
        )

        try:
            with urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise_for_youtube_http_error(exc, f"No se pudo crear la lista '{title}'")
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise PlaylistError(
                f"Error de red o formato al crear la lista: {exc}"
            ) from exc

        return self._parse_playlist(payload)

    def delete_playlist(self, session: AuthSession, playlist_id: str) -> None:
        clean_id = playlist_id.strip()
        self._delete_resource(
            session=session,
            base_url=self.PLAYLISTS_URL,
            resource_id=playlist_id,
            empty_id_error="El ID de la lista no puede estar vacío.",
            error_context=f"No se pudo borrar la lista '{clean_id}'",
            network_error_context=f"Error de red al borrar la lista '{clean_id}'",
        )

    def delete_playlist_item(
        self, session: AuthSession, playlist_item_id: str
    ) -> None:
        clean_id = playlist_item_id.strip()
        self._delete_resource(
            session=session,
            base_url=self.PLAYLIST_ITEMS_URL,
            resource_id=playlist_item_id,
            empty_id_error="El ID del elemento de la lista no puede estar vacío.",
            error_context=f"No se pudo eliminar el elemento '{clean_id}'",
            network_error_context=f"Error de red al eliminar el elemento '{clean_id}'",
        )

    def _delete_resource(
        self,
        session: AuthSession,
        base_url: str,
        resource_id: str,
        empty_id_error: str,
        error_context: str,
        network_error_context: str,
    ) -> None:
        if not session.active:
            raise PlaylistError("La sesión no está activa.")

        clean_id = resource_id.strip()
        if not clean_id:
            raise PlaylistError(empty_id_error)

        url = f"{base_url}?{urlencode({'id': clean_id})}"
        request = Request(
            url,
            headers={
                "Authorization": f"Bearer {session.access_token}",
                "Accept": "application/json",
            },
            method="DELETE",
        )

        try:
            with urlopen(request, timeout=self._timeout):
                return
        except HTTPError as exc:
            raise_for_youtube_http_error(exc, error_context)
        except (URLError, TimeoutError) as exc:
            raise PlaylistError(f"{network_error_context}: {exc}") from exc

    def list_playlist_items(
        self, session: AuthSession, playlist_id: str
    ) -> list[PlaylistItem]:
        if not session.active:
            raise PlaylistError("La sesión no está activa.")

        items: list[PlaylistItem] = []
        page_token: str | None = None

        while True:
            payload = self._fetch_playlist_items_page(
                session.access_token, playlist_id, page_token
            )
            for raw_item in payload.get("items", []):
                parsed = self._parse_playlist_item(raw_item)
                if parsed is not None:
                    items.append(parsed)

            page_token = payload.get("nextPageToken")
            if not page_token:
                break

        return items

    def add_track_to_playlist(
        self,
        session: AuthSession,
        playlist_id: str,
        video_id: str,
        position: int | None = None,
    ) -> None:
        if not session.active:
            raise PlaylistError("La sesión no está activa.")
        if position is not None and position < 0:
            raise PlaylistError("La posición de inserción no puede ser negativa.")

        snippet: dict[str, Any] = {
            "playlistId": playlist_id,
            "resourceId": {
                "kind": "youtube#video",
                "videoId": video_id,
            },
        }
        if position is not None:
            snippet["position"] = position

        url = f"{self.PLAYLIST_ITEMS_URL}?{urlencode({'part': 'snippet'})}"
        body = json.dumps({"snippet": snippet}).encode("utf-8")

        for attempt in range(2):
            request = Request(
                url,
                data=body,
                headers={
                    "Authorization": f"Bearer {session.access_token}",
                    "Accept": "application/json",
                    "Content-Type": "application/json; charset=utf-8",
                },
                method="POST",
            )
            try:
                with urlopen(request, timeout=self._timeout):
                    return
            except HTTPError as exc:
                if exc.code == 409 and attempt == 0:
                    time.sleep(self._conflict_retry_delay)
                    continue
                raise_for_youtube_http_error(
                    exc, f"No se pudo insertar el vídeo '{video_id}'"
                )
            except (URLError, TimeoutError) as exc:
                raise PlaylistError(
                    f"Error de red al insertar el vídeo '{video_id}': {exc}"
                ) from exc

    def _get_json(
        self,
        url: str,
        access_token: str,
        error_context: str,
        network_error_context: str,
    ) -> dict[str, Any]:
        request = Request(
            url,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
            },
            method="GET",
        )
        try:
            with urlopen(request, timeout=self._timeout) as response:
                return json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise_for_youtube_http_error(exc, error_context)
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise PlaylistError(f"{network_error_context}: {exc}") from exc

    def _fetch_playlists_page(
        self, access_token: str, page_token: str | None
    ) -> dict[str, Any]:
        params = {
            "part": "snippet,contentDetails,status",
            "mine": "true",
            "maxResults": "50",
        }
        if page_token:
            params["pageToken"] = page_token

        url = f"{self.PLAYLISTS_URL}?{urlencode(params)}"
        return self._get_json(
            url=url,
            access_token=access_token,
            error_context="No se pudieron obtener las listas de reproducción",
            network_error_context="Error de red o formato al consultar listas",
        )

    def _fetch_playlist_items_page(
        self, access_token: str, playlist_id: str, page_token: str | None
    ) -> dict[str, Any]:
        params = {
            "part": "snippet,contentDetails",
            "playlistId": playlist_id,
            "maxResults": "50",
        }
        if page_token:
            params["pageToken"] = page_token

        url = f"{self.PLAYLIST_ITEMS_URL}?{urlencode(params)}"
        return self._get_json(
            url=url,
            access_token=access_token,
            error_context=f"No se pudieron leer las canciones de la lista '{playlist_id}'",
            network_error_context="Error de red o formato al leer canciones de la lista",
        )

    @staticmethod
    def _parse_playlist(item: dict[str, Any]) -> PlaylistSummary:
        snippet = item.get("snippet", {})
        content_details = item.get("contentDetails", {})
        status = item.get("status", {})
        published_raw = str(snippet.get("publishedAt", ""))

        return PlaylistSummary(
            playlist_id=str(item.get("id", "")),
            title=str(snippet.get("title", "(Sin título)")),
            item_count=int(content_details.get("itemCount", 0)),
            privacy_status=str(status.get("privacyStatus", "unknown")),
            published_at=published_raw[:10] if published_raw else "-",
        )

    @staticmethod
    def _parse_playlist_item(item: dict[str, Any]) -> PlaylistItem | None:
        snippet = item.get("snippet", {})
        content_details = item.get("contentDetails", {})
        resource_id = snippet.get("resourceId", {})

        video_id = str(
            content_details.get("videoId") or resource_id.get("videoId") or ""
        ).strip()
        if not video_id:
            return None

        title = str(snippet.get("title", "")).strip()
        channel_title = str(snippet.get("videoOwnerChannelTitle", "")).strip()
        canonical_key = build_youtube_canonical_key(title, channel_title)

        raw_position = snippet.get("position")
        position: int | None = None
        if isinstance(raw_position, int) and not isinstance(raw_position, bool):
            position = raw_position
        elif isinstance(raw_position, str) and raw_position.isdigit():
            position = int(raw_position)

        return PlaylistItem(
            video_id=video_id,
            title=title,
            channel_title=channel_title,
            canonical_key=canonical_key,
            playlist_item_id=str(item.get("id", "")).strip(),
            position=position,
        )