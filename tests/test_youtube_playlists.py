from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from src.domain import AuthSession, PlaylistSortField, PlaylistSummary, CreatePlaylistRequest, PlaylistError, PlaylistPrivacy, find_unique_playlist_by_name
from src.playlist_presenter import format_playlists_table, sort_playlists
from src.youtube_playlists import YouTubePlaylistGateway


class _FakeHTTPResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> _FakeHTTPResponse:
        return self

    def __exit__(self, *args: object) -> bool:
        return False


class TestYouTubePlaylists(unittest.TestCase):
    def setUp(self) -> None:
        self.session = AuthSession(
            access_token="token-123",
            account_id="UC123",
            account_name="Tester",
            active=True,
        )

    @patch("src.youtube_playlists.urlopen")
    def test_list_playlists_handles_pagination(self, mock_urlopen: object) -> None:
        page_1 = {
            "nextPageToken": "PAGE2",
            "items": [
                {
                    "id": "PL1",
                    "snippet": {"title": "Rock", "publishedAt": "2024-01-10T10:00:00Z"},
                    "contentDetails": {"itemCount": 12},
                    "status": {"privacyStatus": "private"},
                }
            ],
        }
        page_2 = {
            "items": [
                {
                    "id": "PL2",
                    "snippet": {"title": "ambient", "publishedAt": "2025-05-01T12:00:00Z"},
                    "contentDetails": {"itemCount": 30},
                    "status": {"privacyStatus": "public"},
                }
            ]
        }
        mock_urlopen.side_effect = [_FakeHTTPResponse(page_1), _FakeHTTPResponse(page_2)]

        gateway = YouTubePlaylistGateway()
        result = gateway.list_playlists(self.session)

        self.assertEqual(len(result), 2)
        self.assertEqual(result[0].title, "Rock")
        self.assertEqual(result[1].item_count, 30)
        self.assertEqual(result[1].published_at, "2025-05-01")

    def test_sort_playlists_by_name_and_tracks(self) -> None:
        items = [
            PlaylistSummary("1", "Zeta", 5, "private", "2024-01-01"),
            PlaylistSummary("2", "alfa", 20, "public", "2025-01-01"),
        ]

        by_name = sort_playlists(items, PlaylistSortField.NAME)
        self.assertEqual([p.title for p in by_name], ["alfa", "Zeta"])

        by_tracks_desc = sort_playlists(items, PlaylistSortField.TRACKS, descending=True)
        self.assertEqual([p.item_count for p in by_tracks_desc], [20, 5])

    def test_format_playlists_table_renders_columns(self) -> None:
        items = [PlaylistSummary("1", "Favoritas", 15, "private", "2025-02-20")]
        table = format_playlists_table(items)

        self.assertIn("Nombre", table)
        self.assertIn("Favoritas", table)
        self.assertIn("15", table)
        self.assertIn("2025-02-20", table)
        
    @patch("src.youtube_playlists.urlopen")
    def test_create_playlist_sends_post_and_parses_result(self, mock_urlopen: object) -> None:
        mock_urlopen.return_value = _FakeHTTPResponse(
            {
                "id": "PL_NEW",
                "snippet": {
                    "title": "Lista nueva de canciones de punk",
                    "publishedAt": "2026-12-07T10:00:00Z",
                },
                "status": {"privacyStatus": "private"},
            }
        )

        gateway = YouTubePlaylistGateway()
        created = gateway.create_playlist(
            self.session,
            CreatePlaylistRequest(
                title="Lista nueva de canciones de punk",
                privacy_status=PlaylistPrivacy.PRIVATE,
            ),
        )

        self.assertEqual(created.playlist_id, "PL_NEW")
        self.assertEqual(created.title, "Lista nueva de canciones de punk")
        self.assertEqual(created.privacy_status, "private")

        sent_request = mock_urlopen.call_args.args[0]
        self.assertEqual(sent_request.get_method(), "DELETE" if False else "POST")

    @patch("src.youtube_playlists.urlopen")
    def test_delete_playlist_sends_delete_request(self, mock_urlopen: object) -> None:
        mock_urlopen.return_value = _FakeHTTPResponse({})

        gateway = YouTubePlaylistGateway()
        gateway.delete_playlist(self.session, "PL_NEW")

        sent_request = mock_urlopen.call_args.args[0]
        self.assertEqual(sent_request.get_method(), "DELETE")
        self.assertIn("id=PL_NEW", sent_request.full_url)

    def test_find_unique_playlist_by_name_handles_match_and_duplicates(self) -> None:
        items = [
            PlaylistSummary("PL1", "Lista nueva de canciones de punk", 0, "private", "2026-12-07"),
            PlaylistSummary("PL2", "Duplicada", 5, "private", "2026-01-01"),
            PlaylistSummary("PL3", "duplicada", 8, "public", "2026-02-01"),
        ]

        found = find_unique_playlist_by_name(items, "lista nueva de canciones de punk")
        self.assertEqual(found.playlist_id, "PL1")

        with self.assertRaises(PlaylistError):
            find_unique_playlist_by_name(items, "No existe")

        with self.assertRaises(PlaylistError):
            find_unique_playlist_by_name(items, "Duplicada")
