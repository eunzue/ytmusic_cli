from __future__ import annotations

import argparse
import sys
from collections.abc import Callable
from pathlib import Path

from src.config_loader import load_credentials
from src.domain import (
    AuthError,
    AuthSession,
    CreatePlaylistRequest,
    PlaylistError,
    PlaylistPrivacy,
    PlaylistSortField,
    SearchEngine,
    StepStatus,
    find_unique_playlist_by_name,
)
from src.google_auth import GoogleYouTubeAuthGateway
from src.playlist_importer import import_csv_to_playlist, sync_cache_from_account
from src.playlist_presenter import format_playlists_table, sort_playlists
from src.playlist_stats import analyze_playlist_items, format_playlist_stats
from src.ports import PlaylistGateway
from src.session_runner import ConsoleExecutionObserver, SessionLifecycle
from src.track_cache import TrackCacheRepository
from src.track_search import build_audio_verifier, build_search_gateway
from src.youtube_playlists import YouTubePlaylistGateway

DEFAULT_CACHE_PATH = Path("track_cache.json")

CommandHandler = Callable[
    [AuthSession, PlaylistGateway, argparse.Namespace, ConsoleExecutionObserver],
    None,
]


def _add_cache_argument(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--cache",
        type=Path,
        default=DEFAULT_CACHE_PATH,
        help="Ruta al archivo JSON de caché local (por defecto: track_cache.json).",
    )


def _add_privacy_argument(parser: argparse.ArgumentParser, help_text: str) -> None:
    parser.add_argument(
        "--privacy",
        type=PlaylistPrivacy,
        choices=list(PlaylistPrivacy),
        default=PlaylistPrivacy.PRIVATE,
        help=help_text,
    )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="CLI para gestión de listas en YouTube Music."
    )
    parser.add_argument(
        "-c",
        "--credentials",
        type=Path,
        required=True,
        help="Ruta al fichero JSON de credenciales OAuth2.",
    )

    subparsers = parser.add_subparsers(dest="command")

    # Subcomando: list-playlists
    list_parser = subparsers.add_parser(
        "list-playlists",
        help="Muestra las listas de reproducción en formato tabla.",
    )
    list_parser.add_argument(
        "--sort-by",
        type=PlaylistSortField,
        choices=list(PlaylistSortField),
        default=PlaylistSortField.NAME,
        help="Campo por el que ordenar la tabla (name, tracks, created, privacy).",
    )
    list_parser.add_argument(
        "--desc",
        action="store_true",
        help="Ordena en sentido descendente.",
    )

    # Subcomando: create-playlist
    create_parser = subparsers.add_parser(
        "create-playlist",
        help="Crea una nueva lista de reproducción.",
    )
    create_parser.add_argument(
        "--name",
        required=True,
        help='Nombre de la lista (usa comillas si tiene espacios, ej. "Mi lista punk").',
    )
    create_parser.add_argument(
        "--description",
        default="",
        help="Descripción opcional de la lista.",
    )
    _add_privacy_argument(
        create_parser,
        "Privacidad de la lista (private, unlisted, public). Por defecto: private.",
    )

    # Subcomando: delete-playlist
    delete_parser = subparsers.add_parser(
        "delete-playlist",
        help="Borra una lista de reproducción por ID o por nombre.",
    )
    target_group = delete_parser.add_mutually_exclusive_group(required=True)
    target_group.add_argument(
        "--id",
        dest="playlist_id",
        help="ID exacto de la lista a borrar.",
    )
    target_group.add_argument(
        "--name",
        help="Nombre de la lista a borrar (usa comillas si tiene espacios).",
    )

    # Subcomando: sync-cache
    sync_parser = subparsers.add_parser(
        "sync-cache",
        help="Indexa en la caché local todas las canciones de todas las listas de la cuenta.",
    )
    _add_cache_argument(sync_parser)
    sync_parser.add_argument(
        "--verify-audio",
        action="store_true",
        help=(
            "Verifica con ytmusicapi si las canciones dudosas (no '- Topic' ni ya "
            "verificadas) son pista de audio oficial (ATV) o videoclip."
        ),
    )

    # Subcomando: import-csv
    import_parser = subparsers.add_parser(
        "import-csv",
        help="Importa canciones desde un CSV de Exportify a una lista (creándola si no existe).",
    )
    import_parser.add_argument(
        "--name",
        required=True,
        help="Nombre de la lista destino (usa comillas si tiene espacios).",
    )
    import_parser.add_argument(
        "--csv",
        type=Path,
        required=True,
        help="Ruta al fichero CSV con las canciones a importar.",
    )
    import_parser.add_argument(
        "--search-engine",
        type=SearchEngine,
        choices=list(SearchEngine),
        default=SearchEngine.OFFICIAL,
        help="Motor de búsqueda para canciones no cacheadas: official (defecto) o ytmusic.",
    )
    _add_privacy_argument(
        import_parser,
        "Privacidad si la lista debe crearse (private, unlisted, public). Por defecto: private.",
    )
    _add_cache_argument(import_parser)

    # Subcomando: playlist-stats
    stats_parser = subparsers.add_parser(
        "playlist-stats",
        help="Muestra estadísticas de una lista (audio/vídeo, top artistas y duplicados).",
    )
    stats_target_group = stats_parser.add_mutually_exclusive_group(required=True)
    stats_target_group.add_argument(
        "--id",
        dest="playlist_id",
        help="ID exacto de la lista a analizar.",
    )
    stats_target_group.add_argument(
        "--name",
        help="Nombre de la lista a analizar (usa comillas si tiene espacios).",
    )
    stats_parser.add_argument(
        "--top",
        type=int,
        default=10,
        help="Número de artistas en el ranking Top N (por defecto: 10).",
    )
    _add_cache_argument(stats_parser)

    return parser.parse_args(argv)


def _cmd_list_playlists(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    args: argparse.Namespace,
    observer: ConsoleExecutionObserver,
) -> None:
    playlists = playlist_gateway.list_playlists(session)
    ordered = sort_playlists(playlists, sort_by=args.sort_by, descending=args.desc)
    observer.record(
        "PLAYLISTS", f"Se recuperaron {len(ordered)} listas de reproducción."
    )
    print()
    print(format_playlists_table(ordered))
    print()


def _cmd_create_playlist(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    args: argparse.Namespace,
    observer: ConsoleExecutionObserver,
) -> None:
    request_data = CreatePlaylistRequest(
        title=args.name,
        description=args.description,
        privacy_status=args.privacy,
    )
    created = playlist_gateway.create_playlist(session, request_data)
    observer.record(
        "CREATE",
        f"Lista creada: '{created.title}' (ID: {created.playlist_id}, privacidad: {created.privacy_status})",
    )


def _cmd_delete_playlist(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    args: argparse.Namespace,
    observer: ConsoleExecutionObserver,
) -> None:
    if args.playlist_id:
        target_id = args.playlist_id
        target_label = f"ID '{target_id}'"
    else:
        playlists = playlist_gateway.list_playlists(session)
        match = find_unique_playlist_by_name(playlists, args.name)
        target_id = match.playlist_id
        target_label = f"'{match.title}' (ID: {target_id})"

    playlist_gateway.delete_playlist(session, target_id)
    observer.record("DELETE", f"Lista borrada correctamente: {target_label}")


def _cmd_sync_cache(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    args: argparse.Namespace,
    observer: ConsoleExecutionObserver,
) -> None:
    cache = TrackCacheRepository(args.cache)
    audio_verifier = build_audio_verifier() if args.verify_audio else None
    summary = sync_cache_from_account(
        session,
        playlist_gateway,
        cache,
        observer,
        audio_verifier=audio_verifier,
    )
    verified_suffix = (
        f", {summary.tracks_verified} verificadas con ytmusicapi"
        if args.verify_audio
        else ""
    )
    observer.record(
        "CACHE",
        f"Sincronización completada: {summary.playlists_scanned} listas, "
        f"{summary.tracks_indexed} canciones leídas{verified_suffix}, "
        f"{summary.total_cached} entradas únicas en '{args.cache}'.",
    )


def _cmd_import_csv(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    args: argparse.Namespace,
    observer: ConsoleExecutionObserver,
) -> None:
    cache = TrackCacheRepository(args.cache)
    search_gateway = build_search_gateway(args.search_engine)
    summary = import_csv_to_playlist(
        session=session,
        playlist_name=args.name,
        csv_path=args.csv,
        playlist_gateway=playlist_gateway,
        search_gateway=search_gateway,
        cache=cache,
        observer=observer,
        privacy=args.privacy,
    )
    observer.record(
        "SUMMARY",
        f"Importación finalizada para '{summary.playlist_title}': "
        f"{summary.inserted_count} insertadas, {summary.skipped_count} omitidas, "
        f"{summary.failed_count} falladas.",
    )
    observer.record("REPORT", f"Insertadas: {summary.inserted_csv}")
    observer.record("REPORT", f"Omitidas:   {summary.skipped_csv}")
    observer.record("REPORT", f"Falladas:   {summary.failed_csv}")


def _cmd_playlist_stats(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    args: argparse.Namespace,
    observer: ConsoleExecutionObserver,
) -> None:
    playlists = playlist_gateway.list_playlists(session)
    if args.playlist_id:
        match = next(
            (p for p in playlists if p.playlist_id == args.playlist_id), None
        )
        target_id = args.playlist_id
        target_title = match.title if match is not None else args.playlist_id
    else:
        match = find_unique_playlist_by_name(playlists, args.name)
        target_id = match.playlist_id
        target_title = match.title

    items = playlist_gateway.list_playlist_items(session, target_id)
    cache = TrackCacheRepository(args.cache)
    stats = analyze_playlist_items(
        playlist_title=target_title,
        items=items,
        cache=cache,
        top_n=args.top,
    )
    observer.record(
        "STATS",
        f"Analizada '{stats.playlist_title}' ({stats.total_tracks} canciones).",
    )
    print()
    print(format_playlist_stats(stats))
    print()


COMMAND_HANDLERS: dict[str, CommandHandler] = {
    "list-playlists": _cmd_list_playlists,
    "create-playlist": _cmd_create_playlist,
    "delete-playlist": _cmd_delete_playlist,
    "sync-cache": _cmd_sync_cache,
    "import-csv": _cmd_import_csv,
    "playlist-stats": _cmd_playlist_stats,
}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    observer = ConsoleExecutionObserver()

    try:
        credentials = load_credentials(args.credentials)
        observer.record("CONFIG", f"Credenciales cargadas desde '{args.credentials}'")

        auth_gateway = GoogleYouTubeAuthGateway()
        with SessionLifecycle(auth_gateway, credentials, observer) as session:
            playlist_gateway = YouTubePlaylistGateway()
            handler = COMMAND_HANDLERS.get(args.command)
            if handler is not None:
                handler(session, playlist_gateway, args, observer)
            else:
                observer.record("READY", "Sesión activa y verificada. Listo para operar.")

        return 0
    except (AuthError, PlaylistError) as exc:
        observer.record("ABORTED", str(exc), status=StepStatus.ERROR)
        return 1


if __name__ == "__main__":
    sys.exit(main())