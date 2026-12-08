from __future__ import annotations

from collections.abc import Sequence

from src.domain import PlaylistSortField, PlaylistSummary


def sort_playlists(
    playlists: Sequence[PlaylistSummary],
    sort_by: PlaylistSortField = PlaylistSortField.NAME,
    descending: bool = False,
) -> list[PlaylistSummary]:
    if sort_by == PlaylistSortField.NAME:
        return sorted(playlists, key=lambda p: p.title.casefold(), reverse=descending)
    if sort_by == PlaylistSortField.TRACKS:
        return sorted(playlists, key=lambda p: p.item_count, reverse=descending)
    if sort_by == PlaylistSortField.CREATED:
        return sorted(playlists, key=lambda p: p.published_at, reverse=descending)
    return sorted(playlists, key=lambda p: p.privacy_status.casefold(), reverse=descending)

def format_playlists_table(playlists: Sequence[PlaylistSummary]) -> str:
    if not playlists:
        return "No se encontraron listas de reproducción en esta cuenta."

    headers = ("ID", "Nombre", "Canciones", "Privacidad", "Creada")
    rows = [
        (p.playlist_id, p.title, str(p.item_count), p.privacy_status, p.published_at)
        for p in playlists
    ]

    widths = [
        max(len(headers[col]), *(len(row[col]) for row in rows))
        for col in range(len(headers))
    ]

    def build_separator(char: str = "-") -> str:
        return "+-" + "-+-".join(char * w for w in widths) + "-+"

    def build_row(values: tuple[str, str, str, str, str]) -> str:
        cells = [
            values[0].ljust(widths[0]),
            values[1].ljust(widths[1]),
            values[2].rjust(widths[2]),
            values[3].ljust(widths[3]),
            values[4].ljust(widths[4]),
        ]
        return "| " + " | ".join(cells) + " |"

    lines = [
        build_separator("-"),
        build_row(headers),
        build_separator("="),
        *(build_row(row) for row in rows),
        build_separator("-"),
    ]
    return "\n".join(lines)
