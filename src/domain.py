from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import Enum


class AuthError(Exception):
    """Error base para fallos de configuración o autenticación."""


class ConfigValidationError(AuthError):
    """El fichero de credenciales no existe o tiene estructura inválida."""


class AuthenticationFailedError(AuthError):
    """Fallo al autenticar o validar la sesión con la plataforma."""


@dataclass(frozen=True)
class Credentials:
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)


@dataclass
class AuthSession:
    account_name: str
    account_id: str
    access_token: str = field(repr=False)
    active: bool = True

    def invalidate(self) -> None:
        self.access_token = ""
        self.active = False


class StepStatus(str, Enum):
    OK = "OK"
    ERROR = "ERROR"


@dataclass(frozen=True)
class ExecutionRecord:
    step: str
    detail: str
    status: StepStatus = StepStatus.OK


class PlaylistError(Exception):
    """Error al consultar o gestionar listas de reproducción."""


class PlaylistSortField(str, Enum):
    NAME = "name"
    TRACKS = "tracks"
    CREATED = "created"
    PRIVACY = "privacy"


@dataclass(frozen=True)
class PlaylistSummary:
    playlist_id: str
    title: str
    item_count: int
    privacy_status: str
    published_at: str


class PlaylistPrivacy(str, Enum):
    PRIVATE = "private"
    UNLISTED = "unlisted"
    PUBLIC = "public"


@dataclass(frozen=True)
class CreatePlaylistRequest:
    title: str
    description: str = ""
    privacy_status: PlaylistPrivacy = PlaylistPrivacy.PRIVATE


def find_unique_playlist_by_name(
    playlists: Sequence[PlaylistSummary], name: str
) -> PlaylistSummary:
    target = name.strip().casefold()
    if not target:
        raise PlaylistError("El nombre de la lista no puede estar vacío.")

    matches = [p for p in playlists if p.title.strip().casefold() == target]

    if not matches:
        raise PlaylistError(f"No se encontró ninguna lista con el nombre '{name}'.")

    if len(matches) > 1:
        ids = ", ".join(p.playlist_id for p in matches)
        raise PlaylistError(
            f"Hay {len(matches)} listas llamadas '{name}' (IDs: {ids}). "
            "Usa --id para borrar la correcta sin ambigüedad."
        )

    return matches[0]


class QuotaExceededError(PlaylistError):
    """Error lanzado cuando se agota la cuota diaria de YouTube Data API v3."""


class SearchEngine(str, Enum):
    OFFICIAL = "official"
    YTMUSIC = "ytmusic"


@dataclass(frozen=True)
class PlaylistItem:
    video_id: str
    title: str
    channel_title: str
    canonical_key: str
    playlist_item_id: str = ""
    position: int | None = None


@dataclass(frozen=True)
class TrackSearchResult:
    video_id: str
    title: str
    channel_title: str
    is_audio: bool
    source: str