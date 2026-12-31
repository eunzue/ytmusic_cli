from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from src.domain import PlaylistItem
from src.track_cache import TrackCacheRepository
from src.track_normalizer import (
    extract_artist_and_title_from_youtube,
    infer_is_audio,
    is_topic_channel,
)


@dataclass(frozen=True)
class ArtistStat:
    artist: str
    count: int


@dataclass(frozen=True)
class DuplicateTrack:
    key: str
    artist: str
    title: str
    count: int
    video_ids: tuple[str, ...]


@dataclass(frozen=True)
class PlaylistStats:
    playlist_title: str
    total_tracks: int
    unique_tracks: int
    audio_count: int
    video_count: int
    verified_count: int
    top_artists: tuple[ArtistStat, ...]
    duplicates: tuple[DuplicateTrack, ...]

    @property
    def audio_percentage(self) -> float:
        if self.total_tracks == 0:
            return 0.0
        return (self.audio_count / self.total_tracks) * 100.0

    @property
    def video_percentage(self) -> float:
        if self.total_tracks == 0:
            return 0.0
        return (self.video_count / self.total_tracks) * 100.0

    @property
    def verified_percentage(self) -> float:
        if self.total_tracks == 0:
            return 0.0
        return (self.verified_count / self.total_tracks) * 100.0

    @property
    def duplicate_occurrences(self) -> int:
        return self.total_tracks - self.unique_tracks


def classify_playlist_item(
    item: PlaylistItem, cache: TrackCacheRepository
) -> tuple[bool, bool]:
    """Devuelve (is_audio, audio_verified) sin hacer llamadas externas."""
    if is_topic_channel(item.channel_title):
        return True, True

    if item.canonical_key:
        cached = cache.get(item.canonical_key)
        if cached is not None and cached.video_id == item.video_id:
            return cached.is_audio, cached.audio_verified

    return infer_is_audio(item.title, item.channel_title), False


def analyze_playlist_items(
    playlist_title: str,
    items: Sequence[PlaylistItem],
    cache: TrackCacheRepository,
    top_n: int = 10,
) -> PlaylistStats:
    """Calcula estadísticas de una lista a partir de sus elementos y la caché local."""
    audio_count = 0
    video_count = 0
    verified_count = 0

    artist_counts: Counter[str] = Counter()
    artist_display: dict[str, str] = {}
    grouped_tracks: dict[str, list[tuple[str, str, str]]] = defaultdict(list)

    for item in items:
        artist, title = extract_artist_and_title_from_youtube(
            item.title, item.channel_title
        )
        is_audio, is_verified = classify_playlist_item(item, cache)

        if is_audio:
            audio_count += 1
        else:
            video_count += 1
        if is_verified:
            verified_count += 1

        clean_artist = artist.strip() or "Desconocido"
        artist_key = clean_artist.casefold()
        artist_counts[artist_key] += 1
        artist_display.setdefault(artist_key, clean_artist)

        track_key = item.canonical_key or item.video_id
        grouped_tracks[track_key].append((item.video_id, clean_artist, title))

    top_artists = tuple(
        ArtistStat(artist=artist_display[key], count=count)
        for key, count in artist_counts.most_common(max(top_n, 0))
    )

    duplicates = tuple(
        DuplicateTrack(
            key=key,
            artist=entries[0][1],
            title=entries[0][2],
            count=len(entries),
            video_ids=tuple(dict.fromkeys(video_id for video_id, _, _ in entries)),
        )
        for key, entries in grouped_tracks.items()
        if len(entries) > 1
    )

    return PlaylistStats(
        playlist_title=playlist_title,
        total_tracks=len(items),
        unique_tracks=len(grouped_tracks),
        audio_count=audio_count,
        video_count=video_count,
        verified_count=verified_count,
        top_artists=top_artists,
        duplicates=duplicates,
    )


def format_playlist_stats(stats: PlaylistStats) -> str:
    """Formatea las estadísticas de una lista para mostrarlas en consola."""
    lines = [
        f"=== Estadísticas de '{stats.playlist_title}' ===",
        f"Total de canciones : {stats.total_tracks} ({stats.unique_tracks} únicas)",
        f"Audio oficial      : {stats.audio_count} ({stats.audio_percentage:.1f}%)",
        f"Videoclips / otros : {stats.video_count} ({stats.video_percentage:.1f}%)",
        f"Clasif. verificada : {stats.verified_count}/{stats.total_tracks} ({stats.verified_percentage:.1f}%)",
        f"Duplicados         : {len(stats.duplicates)} temas ({stats.duplicate_occurrences} repeticiones extra)",
    ]

    if stats.top_artists:
        lines.append("")
        lines.append(f"Top {len(stats.top_artists)} artistas:")
        for idx, entry in enumerate(stats.top_artists, start=1):
            lines.append(f"  {idx:>2}. {entry.artist} ({entry.count})")

    if stats.duplicates:
        lines.append("")
        lines.append("Canciones duplicadas:")
        for dup in stats.duplicates:
            ids = ", ".join(dup.video_ids)
            lines.append(
                f"  - {dup.artist} - {dup.title} (x{dup.count}, videoIds: {ids})"
            )

    return "\n".join(lines)