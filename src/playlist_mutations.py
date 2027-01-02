from __future__ import annotations

from src.domain import AuthSession, PlaylistError, PlaylistItem
from src.ports import PlaylistGateway
from src.track_cache import TrackCacheRepository


def delete_playlist_item_with_cache(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    item: PlaylistItem,
    playlist_title: str,
    cache: TrackCacheRepository | None = None,
    *,
    remove_from_playlist_cache: bool = True,
    auto_save: bool = True,
) -> bool:
    """Elimina un elemento en YouTube y, solo si tiene éxito, actualiza la caché local.

    Con remove_from_playlist_cache=True quita playlist_title de entry.playlists sin
    borrar nunca la entrada de caché. En operaciones donde la canción permanece en la
    lista (como remove-duplicates o upgrade-to-audio), pasar False.
    """
    if not item.playlist_item_id.strip():
        raise PlaylistError(
            "Falta playlist_item_id; no se puede borrar el elemento."
        )

    playlist_gateway.delete_playlist_item(session, item.playlist_item_id)

    if not remove_from_playlist_cache or cache is None:
        return False

    updated = cache.remove_playlist_from_track(
        canonical_key=item.canonical_key,
        playlist_name=playlist_title,
        video_id=item.video_id,
        persist=auto_save,
    )
    return updated > 0


def delete_playlist_with_cache(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    playlist_id: str,
    playlist_title: str | None = None,
    cache: TrackCacheRepository | None = None,
    *,
    auto_save: bool = True,
) -> int:
    """Borra una playlist en YouTube y, si tiene éxito, desasocia su título de la caché."""
    playlist_gateway.delete_playlist(session, playlist_id)

    if cache is None or not playlist_title or not playlist_title.strip():
        return 0

    return cache.remove_playlist_from_all_tracks(
        playlist_title,
        persist=auto_save,
    )