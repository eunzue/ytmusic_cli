from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.config_loader import load_credentials
from src.domain import (
    AuthError,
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
from src.session_runner import ConsoleExecutionObserver, SessionLifecycle
from src.track_cache import TrackCacheRepository
from src.track_search import build_search_gateway
from src.youtube_playlists import YouTubePlaylistGateway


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
    create_parser.add_argument(
        "--privacy",
        type=PlaylistPrivacy,
        choices=list(PlaylistPrivacy),
        default=PlaylistPrivacy.PRIVATE,
        help="Privacidad de la lista (private, unlisted, public). Por defecto: private.",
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
    sync_parser.add_argument(
        "--cache",
        type=Path,
        default=Path("track_cache.json"),
        help="Ruta al archivo JSON de caché local (por defecto: track_cache.json).",
    )

    # Subcomando: import-csv
    import_parser = subparsers.add_parser(
        "import-csv",
        help="Importa canciones desde un CSV de Exportify a una lista (creándola si no existe).",
    )
    import_parser.add_argument(
        "--name",
        required=True,
        help='Nombre de la lista destino (usa comillas si tiene espacios).',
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
    import_parser.add_argument(
        "--privacy",
        type=PlaylistPrivacy,
        choices=list(PlaylistPrivacy),
        default=PlaylistPrivacy.PRIVATE,
        help="Privacidad si la lista debe crearse (private, unlisted, public). Por defecto: private.",
    )
    import_parser.add_argument(
        "--cache",
        type=Path,
        default=Path("track_cache.json"),
        help="Ruta al archivo JSON de caché local (por defecto: track_cache.json).",
    )

    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    observer = ConsoleExecutionObserver()

    try:
        credentials = load_credentials(args.credentials)
        observer.record("CONFIG", f"Credenciales cargadas desde '{args.credentials}'")

        auth_gateway = GoogleYouTubeAuthGateway()
        with SessionLifecycle(auth_gateway, credentials, observer) as session:
            playlist_gateway = YouTubePlaylistGateway()

            if args.command == "list-playlists":
                playlists = playlist_gateway.list_playlists(session)
                ordered = sort_playlists(
                    playlists, sort_by=args.sort_by, descending=args.desc
                )
                observer.record(
                    "PLAYLISTS", f"Se recuperaron {len(ordered)} listas de reproducción."
                )
                print()
                print(format_playlists_table(ordered))
                print()

            elif args.command == "create-playlist":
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

            elif args.command == "delete-playlist":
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

            elif args.command == "sync-cache":
                cache = TrackCacheRepository(args.cache)
                summary = sync_cache_from_account(
                    session, playlist_gateway, cache, observer
                )
                observer.record(
                    "CACHE",
                    f"Sincronización completada: {summary.playlists_scanned} listas, "
                    f"{summary.tracks_indexed} canciones leídas, "
                    f"{summary.total_cached} entradas únicas en '{args.cache}'.",
                )

            elif args.command == "import-csv":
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

            else:
                observer.record("READY", "Sesión activa y verificada. Listo para operar.")

        return 0
    except (AuthError, PlaylistError) as exc:
        observer.record("ABORTED", str(exc), status=StepStatus.ERROR)
        return 1


if __name__ == "__main__":
    sys.exit(main())
