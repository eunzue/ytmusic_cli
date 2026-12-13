from __future__ import annotations

import csv
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.domain import (
    AuthSession,
    CreatePlaylistRequest,
    PlaylistError,
    PlaylistItem,
    PlaylistPrivacy,
    PlaylistSummary,
    QuotaExceededError,
    StepStatus,
)
from src.ports import AudioVerificationGateway, PlaylistGateway, TrackSearchGateway
from src.track_cache import TrackCacheRepository
from src.track_normalizer import (
    build_canonical_key,
    extract_artist_and_title_from_youtube,
    infer_is_audio,
    is_topic_channel,
    sanitize_filename,
)

MOTIVO_COLUMN = "Motivo"


@dataclass(frozen=True)
class ImportSummary:
    playlist_id: str
    playlist_title: str
    inserted_count: int
    skipped_count: int
    failed_count: int
    quota_exceeded: bool
    inserted_csv: Path
    skipped_csv: Path
    failed_csv: Path


@dataclass(frozen=True)
class CacheSyncSummary:
    playlists_scanned: int
    tracks_indexed: int
    total_cached: int
    tracks_verified: int = 0


def read_exportify_csv(csv_path: Path) -> tuple[list[str], list[dict[str, str]]]:
    if not csv_path.exists():
        raise PlaylistError(f"No existe el fichero CSV '{csv_path}'.")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            raise PlaylistError(f"El fichero CSV '{csv_path}' está vacío o sin cabecera.")

        # Si se re-ejecuta con un '.falladas.csv', se limpia la columna Motivo previa
        base_fieldnames = [
            col for col in reader.fieldnames if col and col != MOTIVO_COLUMN
        ]
        if "Track Name" not in base_fieldnames or "Artist Name(s)" not in base_fieldnames:
            raise PlaylistError(
                "El CSV debe contener al menos las columnas 'Track Name' y 'Artist Name(s)'."
            )

        rows: list[dict[str, str]] = []
        for raw_row in reader:
            clean_row = {col: (raw_row.get(col) or "") for col in base_fieldnames}
            rows.append(clean_row)

    return base_fieldnames, rows


def write_csv_report(
    path: Path, fieldnames: list[str], rows: list[dict[str, str]]
) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _resolve_item_audio_status(
    item: PlaylistItem,
    cache: TrackCacheRepository,
    audio_verifier: AudioVerificationGateway | None,
    verified_in_run: dict[str, tuple[bool, bool]],
    verify_delay_seconds: float,
) -> tuple[bool, bool, bool]:
    """Devuelve (is_audio, audio_verified, queried_now)."""
    if is_topic_channel(item.channel_title):
        return True, True, False

    existing = cache.get(item.canonical_key)
    if (
        existing is not None
        and existing.video_id == item.video_id
        and existing.audio_verified
    ):
        return existing.is_audio, True, False

    if audio_verifier is None:
        return infer_is_audio(item.title, item.channel_title), False, False

    if item.video_id in verified_in_run:
        cached_audio, cached_verified = verified_in_run[item.video_id]
        return cached_audio, cached_verified, False

    verified_result = audio_verifier.verify_is_audio(item.video_id)
    if verify_delay_seconds > 0:
        time.sleep(verify_delay_seconds)

    result = (
        (verified_result, True)
        if verified_result is not None
        else (infer_is_audio(item.title, item.channel_title), False)
    )
    verified_in_run[item.video_id] = result
    return result[0], result[1], True


def sync_cache_from_account(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    cache: TrackCacheRepository,
    observer: Any,
    audio_verifier: AudioVerificationGateway | None = None,
    verify_delay_seconds: float = 0.25,
) -> CacheSyncSummary:
    playlists = playlist_gateway.list_playlists(session)
    cache.clear_playlists()
    tracks_indexed = 0
    tracks_verified = 0
    verified_in_run: dict[str, tuple[bool, bool]] = {}

    try:
        for playlist in playlists:
            items = playlist_gateway.list_playlist_items(session, playlist.playlist_id)
            for item in items:
                if not item.canonical_key:
                    continue

                artist, title = extract_artist_and_title_from_youtube(
                    item.title, item.channel_title
                )
                is_audio, audio_verified, queried_now = _resolve_item_audio_status(
                    item=item,
                    cache=cache,
                    audio_verifier=audio_verifier,
                    verified_in_run=verified_in_run,
                    verify_delay_seconds=verify_delay_seconds,
                )
                if queried_now:
                    tracks_verified += 1

                cache.put(
                    canonical_key=item.canonical_key,
                    video_id=item.video_id,
                    title=title,
                    artist=artist,
                    is_audio=is_audio,
                    source="account_sync",
                    playlist_name=playlist.title,
                    persist=False,
                    audio_verified=audio_verified,
                )
                tracks_indexed += 1

            observer.record(
                "SYNC",
                f"Indexada '{playlist.title}' ({len(items)} canciones).",
            )
    finally:
        cache.save()

    return CacheSyncSummary(
        playlists_scanned=len(playlists),
        tracks_indexed=tracks_indexed,
        total_cached=len(cache),
        tracks_verified=tracks_verified,
    )


def _resolve_or_create_playlist(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    playlist_name: str,
    privacy: PlaylistPrivacy,
    observer: Any,
) -> tuple[PlaylistSummary, bool]:
    target = playlist_name.strip().casefold()
    if not target:
        raise PlaylistError("El nombre de la lista no puede estar vacío.")

    playlists = playlist_gateway.list_playlists(session)
    matches = [p for p in playlists if p.title.strip().casefold() == target]

    if len(matches) > 1:
        ids = ", ".join(p.playlist_id for p in matches)
        raise PlaylistError(
            f"Hay {len(matches)} listas llamadas '{playlist_name}' (IDs: {ids}). "
            "Resuelve la duplicidad antes de importar."
        )

    if len(matches) == 1:
        existing = matches[0]
        observer.record(
            "PLAYLIST",
            f"Lista encontrada: '{existing.title}' (ID: {existing.playlist_id}). "
            "Se van a proceder a añadir las canciones en la lista de reproducción",
        )
        return existing, True

    observer.record(
        "PLAYLIST",
        f"La lista '{playlist_name}' no existe. Creando nueva lista ({privacy.value})...",
    )
    created = playlist_gateway.create_playlist(
        session,
        CreatePlaylistRequest(title=playlist_name, privacy_status=privacy),
    )
    observer.record(
        "CREATE",
        f"Lista creada: '{created.title}' (ID: {created.playlist_id}). Iniciando inserción...",
    )
    return created, False


def import_csv_to_playlist(
    session: AuthSession,
    playlist_name: str,
    csv_path: Path,
    playlist_gateway: PlaylistGateway,
    search_gateway: TrackSearchGateway,
    cache: TrackCacheRepository,
    observer: Any,
    privacy: PlaylistPrivacy = PlaylistPrivacy.PRIVATE,
    insert_delay_seconds: float = 0.4,
) -> ImportSummary:
    base_fieldnames, rows = read_exportify_csv(csv_path)
    observer.record(
        "CSV", f"Cargadas {len(rows)} canciones desde '{csv_path}'."
    )

    playlist, existed = _resolve_or_create_playlist(
        session, playlist_gateway, playlist_name, privacy, observer
    )

    existing_keys: set[str] = set()
    existing_video_ids: set[str] = set()

    if existed:
        observer.record(
            "PRELOAD",
            f"Cargando canciones actuales de '{playlist.title}' en memoria y caché...",
        )
        current_items = playlist_gateway.list_playlist_items(session, playlist.playlist_id)
        for item in current_items:
            existing_video_ids.add(item.video_id)
            if item.canonical_key:
                existing_keys.add(item.canonical_key)
                artist, title = extract_artist_and_title_from_youtube(
                    item.title, item.channel_title
                )
                cache.put(
                    canonical_key=item.canonical_key,
                    video_id=item.video_id,
                    title=title,
                    artist=artist,
                    is_audio=infer_is_audio(item.title, item.channel_title),
                    source="playlist_preload",
                    playlist_name=playlist.title,
                    persist=False,
                    audio_verified=is_topic_channel(item.channel_title),
                )
        cache.save()
        observer.record(
            "PRELOAD",
            f"{len(current_items)} canciones existentes cargadas en memoria.",
        )

    inserted_rows: list[dict[str, str]] = []
    skipped_rows: list[dict[str, str]] = []
    failed_rows: list[dict[str, str]] = []
    quota_exceeded = False

    safe_name = sanitize_filename(playlist_name)
    out_dir = csv_path.parent
    inserted_csv = out_dir / f"{safe_name}.insertadas.csv"
    skipped_csv = out_dir / f"{safe_name}.omitidas.csv"
    failed_csv = out_dir / f"{safe_name}.falladas.csv"

    def _mark_failed(row: dict[str, str], reason: str) -> None:
        failed_entry = dict(row)
        failed_entry[MOTIVO_COLUMN] = reason
        failed_rows.append(failed_entry)

    total = len(rows)
    try:
        for idx, row in enumerate(rows):
            track_name = row.get("Track Name", "").strip()
            artist_name = row.get("Artist Name(s)", "").strip()
            isrc = row.get("ISRC", "").strip()
            label = f"[{idx + 1}/{total}] {artist_name} - {track_name}"

            if not track_name or not artist_name:
                reason = "Falta 'Track Name' o 'Artist Name(s)' en la fila del CSV."
                observer.record(
                    "TRACK", f"{label} -> ERROR: {reason}", status=StepStatus.ERROR
                )
                _mark_failed(row, reason)
                continue

            canonical_key = build_canonical_key(artist_name, track_name)

            # Fase 1: Comprobación local en memoria antes de buscar (0 cuota)
            if canonical_key in existing_keys:
                observer.record("SKIP", f"{label} -> Ya está en la lista (omitida).")
                skipped_rows.append(row)
                continue

            try:
                # Fase 2: Buscar primero en caché local, si no en motor seleccionado
                cached = cache.get(canonical_key, isrc=isrc)
                if cached is not None:
                    video_id = cached.video_id
                    origin_tag = "caché"
                else:
                    found = search_gateway.search_track(session, artist_name, track_name)
                    if found is None:
                        reason = "No se encontró ninguna coincidencia en YouTube."
                        observer.record(
                            "TRACK",
                            f"{label} -> ERROR: {reason}",
                            status=StepStatus.ERROR,
                        )
                        _mark_failed(row, reason)
                        continue

                    video_id = found.video_id
                    origin_tag = f"{found.source}/{'audio' if found.is_audio else 'video'}"
                    cache.put(
                        canonical_key=canonical_key,
                        video_id=video_id,
                        title=found.title,
                        artist=artist_name,
                        is_audio=found.is_audio,
                        source=found.source,
                        isrc=isrc,
                        persist=True,
                        audio_verified=(
                            found.source == "ytmusic"
                            or is_topic_channel(found.channel_title)
                        ),
                    )

                # Fase 3: Comprobación exacta por videoId antes de gastar 50 uds de inserción
                if video_id in existing_video_ids:
                    observer.record(
                        "SKIP",
                        f"{label} -> Vídeo {video_id} ya presente en la lista (omitida).",
                    )
                    existing_keys.add(canonical_key)
                    cache.add_playlist(canonical_key, playlist.title, persist=False)
                    skipped_rows.append(row)
                    continue

                # Fase 4: Inserción en la lista de reproducción
                playlist_gateway.add_track_to_playlist(
                    session, playlist.playlist_id, video_id
                )
                existing_keys.add(canonical_key)
                existing_video_ids.add(video_id)
                cache.add_playlist(canonical_key, playlist.title, persist=True)
                inserted_rows.append(row)
                observer.record(
                    "ADD",
                    f"{label} -> Insertada (videoId: {video_id}, origen: {origin_tag}).",
                )

                if insert_delay_seconds > 0 and idx + 1 < total:
                    time.sleep(insert_delay_seconds)

            except QuotaExceededError as exc:
                quota_exceeded = True
                reason = "Cuota diaria de YouTube Data API excedida"
                observer.record(
                    "QUOTA",
                    f"{exc}. Se detiene la inserción y las {total - idx} canciones pendientes "
                    "se guardan en el CSV de falladas.",
                    status=StepStatus.ERROR,
                )
                for remaining_row in rows[idx:]:
                    _mark_failed(remaining_row, reason)
                break

            except PlaylistError as exc:
                reason = str(exc)
                observer.record(
                    "TRACK", f"{label} -> ERROR: {reason}", status=StepStatus.ERROR
                )
                _mark_failed(row, reason)

    except KeyboardInterrupt:
        reason = "Interrumpido por el usuario"
        observer.record(
            "ABORTED",
            "Proceso interrumpido manualmente. Guardando canciones pendientes en falladas...",
            status=StepStatus.ERROR,
        )
        processed = len(inserted_rows) + len(skipped_rows) + len(failed_rows)
        for remaining_row in rows[processed:]:
            _mark_failed(remaining_row, reason)

    finally:
        cache.save()
        write_csv_report(inserted_csv, base_fieldnames, inserted_rows)
        write_csv_report(skipped_csv, base_fieldnames, skipped_rows)
        write_csv_report(failed_csv, [*base_fieldnames, MOTIVO_COLUMN], failed_rows)

    return ImportSummary(
        playlist_id=playlist.playlist_id,
        playlist_title=playlist.title,
        inserted_count=len(inserted_rows),
        skipped_count=len(skipped_rows),
        failed_count=len(failed_rows),
        quota_exceeded=quota_exceeded,
        inserted_csv=inserted_csv,
        skipped_csv=skipped_csv,
        failed_csv=failed_csv,
    )