from __future__ import annotations

from typing import Protocol

from src.domain import (
    AuthSession,
    CreatePlaylistRequest,
    Credentials,
    PlaylistItem,
    PlaylistSummary,
    StepStatus,
    TrackSearchResult,
)


class AuthGateway(Protocol):
    def login(self, credentials: Credentials) -> AuthSession:
        ...

    def logout(self, session: AuthSession) -> None:
        ...


class ExecutionObserver(Protocol):
    def record(
        self, step: str, detail: str, status: StepStatus = StepStatus.OK
    ) -> None:
        ...


class PlaylistGateway(Protocol):
    def list_playlists(self, session: AuthSession) -> list[PlaylistSummary]:
        ...

    def create_playlist(
        self, session: AuthSession, request_data: CreatePlaylistRequest
    ) -> PlaylistSummary:
        ...

    def delete_playlist(self, session: AuthSession, playlist_id: str) -> None:
        ...

    def list_playlist_items(
        self, session: AuthSession, playlist_id: str
    ) -> list[PlaylistItem]:
        ...

    def add_track_to_playlist(
        self,
        session: AuthSession,
        playlist_id: str,
        video_id: str,
        position: int | None = None,
    ) -> None:
        ...

    def delete_playlist_item(
        self, session: AuthSession, playlist_item_id: str
    ) -> None:
        ...


class TrackSearchGateway(Protocol):
    def search_track(
        self, session: AuthSession, artist: str, title: str
    ) -> TrackSearchResult | None:
        ...


class AudioVerificationGateway(Protocol):
    def verify_is_audio(self, video_id: str) -> bool | None:
        """Devuelve True si es pista de audio (ATV), False si es vídeo (OMV/UGC) o None si falla."""
        ...