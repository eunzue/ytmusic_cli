from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.cli import parse_args
from src.domain import (
    AuthSession,
    CreatePlaylistRequest,
    PlaylistError,
    PlaylistItem,
    PlaylistSummary,
    QuotaExceededError,
)
from src.playlist_deduplicator import (
    build_deduplication_plan,
    execute_deduplication_plan,
    format_deduplication_result,
)
from src.track_cache import TrackCacheRepository


class FakePlaylistGateway:
    def __init__(
        self,
        fail_ids: dict[str, Exception] | None = None,
    ) -> None:
        self.deleted_ids: list[str] = []
        self._fail_ids = fail_ids or {}

    def list_playlists(self, session: AuthSession) -> list[PlaylistSummary]:
        return []

    def create_playlist(
        self, session: AuthSession, request_data: CreatePlaylistRequest
    ) -> PlaylistSummary:
        raise NotImplementedError

    def delete_playlist(self, session: AuthSession, playlist_id: str) -> None:
        raise NotImplementedError

    def list_playlist_items(
        self, session: AuthSession, playlist_id: str
    ) -> list[PlaylistItem]:
        return []

    def add_track_to_playlist(
        self, session: AuthSession, playlist_id: str, video_id: str
    ) -> None:
        raise NotImplementedError

    def delete_playlist_item(
        self, session: AuthSession, playlist_item_id: str
    ) -> None:
        if playlist_item_id in self._fail_ids:
            raise self._fail_ids[playlist_item_id]
        self.deleted_ids.append(playlist_item_id)


class TestPlaylistDeduplicator(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cache = TrackCacheRepository(Path(self._tmp.name) / "cache.json")
        self.session = AuthSession(
            account_name="Tester",
            account_id="UC123",
            access_token="token-test",
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_prefers_topic_channel_over_music_video(self) -> None:
        video_item = PlaylistItem(
            video_id="vid_clip",
            title="Band - Song (Official Music Video)",
            channel_title="BandVEVO",
            canonical_key="band|song",
            playlist_item_id="pli_1",
        )
        topic_item = PlaylistItem(
            video_id="vid_topic",
            title="Song",
            channel_title="Band - Topic",
            canonical_key="band|song",
            playlist_item_id="pli_2",
        )

        plan = build_deduplication_plan(
            "Rock", [video_item, topic_item], self.cache
        )

        self.assertEqual(len(plan.groups), 1)
        self.assertEqual(plan.groups[0].keep.playlist_item_id, "pli_2")
        self.assertEqual(
            [item.playlist_item_id for item in plan.items_to_remove],
            ["pli_1"],
        )
        self.assertEqual(plan.estimated_quota_cost, 50)

    def test_exact_only_ignores_different_video_ids_with_same_canonical_key(self) -> None:
        first = PlaylistItem(
            video_id="vid_a",
            title="Song",
            channel_title="Band - Topic",
            canonical_key="band|song",
            playlist_item_id="pli_1",
        )
        second = PlaylistItem(
            video_id="vid_b",
            title="Song (Remastered)",
            channel_title="Band - Topic",
            canonical_key="band|song",
            playlist_item_id="pli_2",
        )
        exact_dup = PlaylistItem(
            video_id="vid_a",
            title="Song",
            channel_title="Band - Topic",
            canonical_key="band|song",
            playlist_item_id="pli_3",
        )

        plan = build_deduplication_plan(
            "Rock", [first, second, exact_dup], self.cache, exact_only=True
        )

        self.assertEqual(len(plan.groups), 1)
        self.assertEqual(plan.groups[0].keep.playlist_item_id, "pli_1")
        self.assertEqual(
            [item.playlist_item_id for item in plan.items_to_remove],
            ["pli_3"],
        )

    def test_dry_run_does_not_call_gateway(self) -> None:
        items = [
            PlaylistItem("v1", "Song", "Band - Topic", "band|song", "pli_1"),
            PlaylistItem("v1", "Song", "Band - Topic", "band|song", "pli_2"),
        ]
        gateway = FakePlaylistGateway()
        plan = build_deduplication_plan("Rock", items, self.cache)

        result = execute_deduplication_plan(
            self.session, gateway, plan, apply=False
        )

        self.assertFalse(result.applied)
        self.assertEqual(result.deleted_count, 0)
        self.assertEqual(gateway.deleted_ids, [])
        output = format_deduplication_result(result)
        self.assertIn("SIMULACIÓN", output)
        self.assertIn("--apply", output)

    def test_apply_deletes_duplicates_and_stops_on_quota_exceeded(self) -> None:
        items = [
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_1"),
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_2"),
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_3"),
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_4"),
        ]
        gateway = FakePlaylistGateway(
            fail_ids={"pli_3": QuotaExceededError("Cuota excedida")}
        )
        plan = build_deduplication_plan("Rock", items, self.cache)

        result = execute_deduplication_plan(
            self.session, gateway, plan, apply=True
        )

        self.assertTrue(result.applied)
        self.assertEqual(gateway.deleted_ids, ["pli_2"])
        self.assertEqual(result.deleted_count, 1)
        self.assertTrue(result.quota_exceeded)
        self.assertEqual(result.skipped_after_quota, 2)

    def test_apply_records_non_quota_error_and_continues(self) -> None:
        items = [
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_1"),
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_2"),
            PlaylistItem("v1", "S1", "B - Topic", "b|s1", "pli_3"),
        ]
        gateway = FakePlaylistGateway(
            fail_ids={"pli_2": PlaylistError("HTTP 404")}
        )
        plan = build_deduplication_plan("Rock", items, self.cache)

        result = execute_deduplication_plan(
            self.session, gateway, plan, apply=True
        )

        self.assertEqual(result.deleted_count, 1)
        self.assertEqual(gateway.deleted_ids, ["pli_3"])
        self.assertEqual(len(result.failed), 1)
        self.assertFalse(result.quota_exceeded)

    def test_parse_args_remove_duplicates(self) -> None:
        args_default = parse_args(
            ["-c", "creds.json", "remove-duplicates", "--name", "Mi lista"]
        )
        self.assertEqual(args_default.command, "remove-duplicates")
        self.assertEqual(args_default.name, "Mi lista")
        self.assertIsNone(args_default.playlist_id)
        self.assertFalse(args_default.exact_only)
        self.assertFalse(args_default.apply)

        args_apply = parse_args(
            [
                "-c",
                "creds.json",
                "remove-duplicates",
                "--id",
                "PL123",
                "--exact-only",
                "--apply",
            ]
        )
        self.assertEqual(args_apply.playlist_id, "PL123")
        self.assertIsNone(args_apply.name)
        self.assertTrue(args_apply.exact_only)
        self.assertTrue(args_apply.apply)


if __name__ == "__main__":
    unittest.main()