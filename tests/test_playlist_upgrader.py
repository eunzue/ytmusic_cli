from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Self
from unittest.mock import patch

from src.cli import parse_args
from src.domain import (
    AuthSession,
    PlaylistError,
    PlaylistItem,
    QuotaExceededError,
    SearchEngine,
    StepStatus,
    TrackSearchResult,
)
from src.playlist_upgrader import (
    UpgradeSkipReason,
    build_upgrade_plan,
    execute_upgrade_plan,
    format_upgrade_result,
)
from src.track_cache import TrackCacheRepository
from src.track_normalizer import detect_special_version, extract_search_query_parts
from src.track_search import (
    OfficialYouTubeTrackSearchGateway,
    YTMusicTrackSearchGateway,
)
from src.youtube_playlists import YouTubePlaylistGateway


class _FakeObserver:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, StepStatus]] = []

    def record(
        self, step: str, detail: str, status: StepStatus = StepStatus.OK
    ) -> None:
        self.events.append((step, detail, status))


class _FakeSearchGateway:
    def __init__(
        self,
        responses: dict[tuple[str, str], TrackSearchResult | Exception | None],
    ) -> None:
        self._responses = responses
        self.calls: list[tuple[str, str]] = []

    def search_track(
        self, session: AuthSession, artist: str, title: str
    ) -> TrackSearchResult | None:
        key = (artist.casefold(), title.casefold())
        self.calls.append((artist, title))
        value = self._responses.get(key)
        if isinstance(value, Exception):
            raise value
        return value


class _FakePlaylistGateway:
    def __init__(
        self,
        insert_errors: dict[str, Exception] | None = None,
        delete_errors: dict[str, Exception] | None = None,
    ) -> None:
        self._insert_errors = insert_errors or {}
        self._delete_errors = delete_errors or {}
        self.operations: list[tuple[str, str, int | None]] = []

    def add_track_to_playlist(
        self,
        session: AuthSession,
        playlist_id: str,
        video_id: str,
        position: int | None = None,
    ) -> None:
        error = self._insert_errors.get(video_id)
        if error is not None:
            raise error
        self.operations.append(("insert", video_id, position))

    def delete_playlist_item(
        self, session: AuthSession, playlist_item_id: str
    ) -> None:
        error = self._delete_errors.get(playlist_item_id)
        if error is not None:
            raise error
        self.operations.append(("delete", playlist_item_id, None))


class _FakeHttpResponse:
    def __init__(self, payload: dict[str, object]) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        return None


class _FakeYTMusicClient:
    def __init__(self, by_filter: dict[str, list[dict[str, object]]]) -> None:
        self._by_filter = by_filter
        self.filters_called: list[str] = []

    def search(
        self, query: str, filter: str = "songs", limit: int = 5
    ) -> list[dict[str, object]]:
        self.filters_called.append(filter)
        return self._by_filter.get(filter, [])


class TestNormalizerAndSearchAudioOnly(unittest.TestCase):
    def test_detect_special_version_and_extract_search_parts(self) -> None:
        self.assertEqual(detect_special_version("Duality (Live at London)"), "live")
        self.assertEqual(detect_special_version("Si Te Vas (Acústico)"), "acustico")
        self.assertIsNone(detect_special_version("Blind (Official Music Video)"))

        artist, title = extract_search_query_parts(
            "Mudvayne - Dig (Official Video) [4K]", "Nuclear Blast Records"
        )
        self.assertEqual(artist, "Mudvayne")
        self.assertEqual(title, "Dig")

    def test_ytmusic_audio_only_skips_videos_fallback_and_special_versions(
        self,
    ) -> None:
        session = AuthSession("Tester", "UC1", "tok")
        client = _FakeYTMusicClient(
            by_filter={
                "songs": [
                    {
                        "videoId": "VID_LIVE",
                        "title": "Blind (Live)",
                        "artists": [{"name": "Korn"}],
                    }
                ],
                "videos": [
                    {
                        "videoId": "VID_MV",
                        "title": "Blind (Official Video)",
                        "artists": [{"name": "Korn"}],
                    }
                ],
            }
        )
        gateway = YTMusicTrackSearchGateway(client=client, audio_only=True)
        result = gateway.search_track(session, "Korn", "Blind")

        self.assertIsNone(result)
        self.assertEqual(client.filters_called, ["songs"])

    def test_official_audio_only_requires_topic_channel(self) -> None:
        items = [
            {
                "id": {"videoId": "VID_VEVO"},
                "snippet": {
                    "title": "Korn - Blind (Official Audio)",
                    "channelTitle": "KornVEVO",
                },
            },
            {
                "id": {"videoId": "VID_TOPIC"},
                "snippet": {
                    "title": "Blind",
                    "channelTitle": "Korn - Topic",
                },
            },
        ]
        best = OfficialYouTubeTrackSearchGateway._pick_best_candidate(
            items, "Korn", "Blind", audio_only=True
        )
        self.assertIsNotNone(best)
        assert best is not None
        self.assertEqual(best.video_id, "VID_TOPIC")


class TestUpgradePlanBuilding(unittest.TestCase):
    def setUp(self) -> None:
        self.session = AuthSession("Tester", "UC123", "token-abc")

    def test_skips_special_version_and_already_has_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "cache.json")
            items = [
                PlaylistItem(
                    video_id="VID_TOPIC_BLIND",
                    title="Blind",
                    channel_title="Korn - Topic",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_0",
                    position=0,
                ),
                PlaylistItem(
                    video_id="VID_MV_BLIND",
                    title="Korn - Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_1",
                    position=1,
                ),
                PlaylistItem(
                    video_id="VID_LIVE",
                    title="Slipknot - Duality (Live)",
                    channel_title="Slipknot",
                    canonical_key="slipknot|duality",
                    playlist_item_id="pli_2",
                    position=2,
                ),
            ]
            search = _FakeSearchGateway({})

            plan = build_upgrade_plan(
                session=self.session,
                playlist_id="PL_1",
                playlist_title="Nu Metal",
                items=items,
                cache=cache,
                search_gateway=search,
            )

            self.assertEqual(len(plan.upgrades), 0)
            self.assertEqual(len(plan.skipped), 2)
            self.assertEqual(search.calls, [])
            reasons = [s.reason for s in plan.skipped]
            self.assertEqual(
                reasons,
                [
                    UpgradeSkipReason.ALREADY_HAS_AUDIO,
                    UpgradeSkipReason.SPECIAL_VERSION,
                ],
            )

    def test_rejects_different_artist_homonymous_track(self) -> None:
        """Protege frente a canciones con mismo título de otro grupo (NO QUIERO vs Extremoduro)."""
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "cache.json")
            items = [
                PlaylistItem(
                    video_id="VID_NQ_MV",
                    title="NO QUIERO - Si Te Vas (Videoclip Oficial)",
                    channel_title="Oso Polita Records",
                    canonical_key="no quiero|si te vas",
                    playlist_item_id="pli_1",
                    position=0,
                )
            ]
            search = _FakeSearchGateway(
                {
                    ("no quiero", "si te vas"): TrackSearchResult(
                        video_id="VID_EXTREMO",
                        title="Si te vas...",
                        channel_title="Extremoduro",
                        is_audio=True,
                        source="ytmusic",
                    )
                }
            )

            plan = build_upgrade_plan(
                session=self.session,
                playlist_id="PL_1",
                playlist_title="Rock ES",
                items=items,
                cache=cache,
                search_gateway=search,
            )

            self.assertEqual(len(plan.upgrades), 0)
            self.assertEqual(len(plan.skipped), 1)
            self.assertEqual(plan.skipped[0].reason, UpgradeSkipReason.NO_SAFE_MATCH)
            self.assertIn("extremoduro", plan.skipped[0].detail.casefold())

    def test_reuses_verified_audio_from_cache_without_searching(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "cache.json")
            cache.put(
                canonical_key="mudvayne|dig",
                video_id="VID_TOPIC_DIG",
                title="Dig",
                artist="Mudvayne",
                is_audio=True,
                source="ytmusic",
                playlist_name="Otra Lista",
                audio_verified=True,
            )
            items = [
                PlaylistItem(
                    video_id="VID_MV_DIG",
                    title="Mudvayne - Dig (Official Video)",
                    channel_title="MudvayneVEVO",
                    canonical_key="mudvayne|dig",
                    playlist_item_id="pli_dig",
                    position=4,
                )
            ]
            search = _FakeSearchGateway({})

            plan = build_upgrade_plan(
                session=self.session,
                playlist_id="PL_1",
                playlist_title="Nu Metal",
                items=items,
                cache=cache,
                search_gateway=search,
            )

            self.assertEqual(len(plan.upgrades), 1)
            self.assertEqual(plan.cache_hits, 1)
            self.assertEqual(plan.external_searches, 0)
            self.assertEqual(search.calls, [])
            self.assertEqual(plan.upgrades[0].replacement.video_id, "VID_TOPIC_DIG")
            self.assertEqual(plan.upgrades[0].replacement.source, "cache")

    def test_limit_counts_applicable_upgrades_not_skipped_videoclips(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "cache.json")
            items = [
                PlaylistItem(
                    video_id="VID_1",
                    title="Band A - Live Song (Live)",
                    channel_title="Band A",
                    canonical_key="band a|live song",
                    playlist_item_id="pli_1",
                    position=0,
                ),
                PlaylistItem(
                    video_id="VID_2",
                    title="Korn - Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_2",
                    position=1,
                ),
                PlaylistItem(
                    video_id="VID_3",
                    title="Mudvayne - Dig (Official Video)",
                    channel_title="MudvayneVEVO",
                    canonical_key="mudvayne|dig",
                    playlist_item_id="pli_3",
                    position=2,
                ),
            ]
            search = _FakeSearchGateway(
                {
                    ("korn", "blind"): TrackSearchResult(
                        video_id="VID_KORN_AUDIO",
                        title="Blind",
                        channel_title="Korn",
                        is_audio=True,
                        source="ytmusic",
                    ),
                    ("mudvayne", "dig"): TrackSearchResult(
                        video_id="VID_DIG_AUDIO",
                        title="Dig",
                        channel_title="Mudvayne",
                        is_audio=True,
                        source="ytmusic",
                    ),
                }
            )

            plan = build_upgrade_plan(
                session=self.session,
                playlist_id="PL_1",
                playlist_title="Nu Metal",
                items=items,
                cache=cache,
                search_gateway=search,
                limit=1,
            )

            self.assertEqual(len(plan.upgrades), 1)
            self.assertEqual(plan.upgrades[0].item.video_id, "VID_2")
            self.assertEqual(plan.remaining_unscanned, 1)
            self.assertEqual(len(search.calls), 1)


class TestUpgradeExecution(unittest.TestCase):
    def setUp(self) -> None:
        self.session = AuthSession("Tester", "UC123", "token-abc")

    def test_dry_run_makes_no_mutations_and_reports_budget(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "cache.json")
            items = [
                PlaylistItem(
                    video_id="VID_MV",
                    title="Korn - Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_1",
                    position=2,
                )
            ]
            search = _FakeSearchGateway(
                {
                    ("korn", "blind"): TrackSearchResult(
                        video_id="VID_AUDIO",
                        title="Blind",
                        channel_title="Korn",
                        is_audio=True,
                        source="ytmusic",
                    )
                }
            )
            plan = build_upgrade_plan(
                self.session, "PL_1", "Nu Metal", items, cache, search
            )
            gateway = _FakePlaylistGateway()

            result = execute_upgrade_plan(
                self.session, gateway, plan, apply=False, cache=cache, delay_seconds=0.0
            )
            report = format_upgrade_result(result)

            self.assertFalse(result.applied)
            self.assertEqual(gateway.operations, [])
            self.assertIn("SIMULACIÓN (--dry-run)", report)
            self.assertIn("100 / 10000 uds", report)
            self.assertIn("cabe en una sola ejecución diaria", report)

    def test_apply_inserts_before_deleting_preserves_position_and_updates_cache(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_MV",
                title="Blind (Official Video)",
                artist="Korn",
                is_audio=False,
                source="account_sync",
                isrc="USSM19400001",
                playlist_name="Nu Metal",
                audio_verified=True,
            )
            cache.add_playlist("korn|blind", "Favoritas")

            items = [
                PlaylistItem(
                    video_id="VID_MV",
                    title="Korn - Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_mv",
                    position=7,
                )
            ]
            search = _FakeSearchGateway(
                {
                    ("korn", "blind"): TrackSearchResult(
                        video_id="VID_AUDIO",
                        title="Blind",
                        channel_title="Korn",
                        is_audio=True,
                        source="ytmusic",
                    )
                }
            )
            plan = build_upgrade_plan(
                self.session, "PL_1", "Nu Metal", items, cache, search
            )
            gateway = _FakePlaylistGateway()
            observer = _FakeObserver()

            result = execute_upgrade_plan(
                session=self.session,
                playlist_gateway=gateway,
                plan=plan,
                apply=True,
                cache=cache,
                observer=observer,
                delay_seconds=0.0,
            )

            self.assertEqual(result.upgraded_count, 1)
            self.assertEqual(result.cache_updated_count, 1)
            self.assertEqual(
                gateway.operations,
                [("insert", "VID_AUDIO", 7), ("delete", "pli_mv", None)],
            )

            reloaded = TrackCacheRepository(cache_path)
            entry = reloaded.get("korn|blind", isrc="USSM19400001")
            assert entry is not None
            self.assertEqual(entry.video_id, "VID_AUDIO")
            self.assertTrue(entry.is_audio)
            self.assertTrue(entry.audio_verified)
            self.assertEqual(entry.playlists, ("Favoritas", "Nu Metal"))

    def test_partial_failure_increments_position_offset_for_next_item(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            items = [
                PlaylistItem(
                    video_id="VID_MV_1",
                    title="Korn - Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_1",
                    position=1,
                ),
                PlaylistItem(
                    video_id="VID_MV_2",
                    title="Mudvayne - Dig (Official Video)",
                    channel_title="MudvayneVEVO",
                    canonical_key="mudvayne|dig",
                    playlist_item_id="pli_2",
                    position=3,
                ),
            ]
            search = _FakeSearchGateway(
                {
                    ("korn", "blind"): TrackSearchResult(
                        video_id="VID_AUDIO_1",
                        title="Blind",
                        channel_title="Korn",
                        is_audio=True,
                        source="ytmusic",
                    ),
                    ("mudvayne", "dig"): TrackSearchResult(
                        video_id="VID_AUDIO_2",
                        title="Dig",
                        channel_title="Mudvayne",
                        is_audio=True,
                        source="ytmusic",
                    ),
                }
            )
            plan = build_upgrade_plan(
                self.session, "PL_1", "Nu Metal", items, cache, search
            )
            gateway = _FakePlaylistGateway(
                delete_errors={"pli_1": PlaylistError("Error 500 borrando")}
            )

            result = execute_upgrade_plan(
                session=self.session,
                playlist_gateway=gateway,
                plan=plan,
                apply=True,
                cache=cache,
                delay_seconds=0.0,
            )

            self.assertEqual(result.upgraded_count, 1)
            self.assertEqual(len(result.partial_upgrades), 1)
            # El 2º elemento se inserta en position 3 + 1 = 4 por el fallo parcial previo
            self.assertEqual(
                gateway.operations,
                [
                    ("insert", "VID_AUDIO_1", 1),
                    ("insert", "VID_AUDIO_2", 4),
                    ("delete", "pli_2", None),
                ],
            )
            report = format_upgrade_result(result)
            self.assertIn("Sustituciones parciales: 1", report)
            self.assertIn("remove-duplicates", report)

    def test_quota_exceeded_stops_safely_and_persists_completed_cache_updates(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.save()
            items = [
                PlaylistItem(
                    video_id="VID_MV_1",
                    title="Korn - Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_1",
                    position=0,
                ),
                PlaylistItem(
                    video_id="VID_MV_2",
                    title="Mudvayne - Dig (Official Video)",
                    channel_title="MudvayneVEVO",
                    canonical_key="mudvayne|dig",
                    playlist_item_id="pli_2",
                    position=1,
                ),
            ]
            search = _FakeSearchGateway(
                {
                    ("korn", "blind"): TrackSearchResult(
                        video_id="VID_AUDIO_1",
                        title="Blind",
                        channel_title="Korn",
                        is_audio=True,
                        source="ytmusic",
                    ),
                    ("mudvayne", "dig"): TrackSearchResult(
                        video_id="VID_AUDIO_2",
                        title="Dig",
                        channel_title="Mudvayne",
                        is_audio=True,
                        source="ytmusic",
                    ),
                }
            )
            plan = build_upgrade_plan(
                self.session, "PL_1", "Nu Metal", items, cache, search
            )
            gateway = _FakePlaylistGateway(
                insert_errors={"VID_AUDIO_2": QuotaExceededError("Cuota agotada")}
            )

            result = execute_upgrade_plan(
                session=self.session,
                playlist_gateway=gateway,
                plan=plan,
                apply=True,
                cache=cache,
                delay_seconds=0.0,
            )

            self.assertEqual(result.upgraded_count, 1)
            self.assertTrue(result.quota_exceeded)
            self.assertEqual(result.skipped_after_quota, 1)

            reloaded = TrackCacheRepository(cache_path)
            korn = reloaded.get("korn|blind")
            assert korn is not None
            self.assertEqual(korn.video_id, "VID_AUDIO_1")
            self.assertTrue(korn.audio_verified)
            self.assertIsNone(reloaded.get("mudvayne|dig"))

    def test_youtube_gateway_reads_and_sends_position(self) -> None:
        gateway = YouTubePlaylistGateway()
        list_payload = {
            "items": [
                {
                    "id": "pli_abc",
                    "snippet": {
                        "title": "Blind",
                        "videoOwnerChannelTitle": "Korn - Topic",
                        "position": 12,
                        "resourceId": {"videoId": "VID_1"},
                    },
                    "contentDetails": {"videoId": "VID_1"},
                }
            ]
        }
        with patch(
            "src.youtube_playlists.urlopen",
            return_value=_FakeHttpResponse(list_payload),
        ):
            items = gateway.list_playlist_items(self.session, "PL_1")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].position, 12)

        captured: dict[str, object] = {}

        def _fake_urlopen(req: object, timeout: float = 10.0) -> _FakeHttpResponse:
            captured["body"] = json.loads(req.data.decode("utf-8"))  # type: ignore[attr-defined]
            return _FakeHttpResponse({})

        with patch("src.youtube_playlists.urlopen", side_effect=_fake_urlopen):
            gateway.add_track_to_playlist(
                self.session, "PL_1", "VID_AUDIO", position=12
            )

        body = captured["body"]
        assert isinstance(body, dict)
        self.assertEqual(body["snippet"]["position"], 12)

    def test_parse_args_upgrade_to_audio_defaults_and_flags(self) -> None:
        args_default = parse_args(
            ["-c", "creds.json", "upgrade-to-audio", "--name", "Nu Metal"]
        )
        self.assertEqual(args_default.command, "upgrade-to-audio")
        self.assertEqual(args_default.name, "Nu Metal")
        self.assertEqual(args_default.search_engine, SearchEngine.YTMUSIC)
        self.assertIsNone(args_default.limit)
        self.assertFalse(args_default.apply)
        self.assertEqual(args_default.cache, Path("track_cache.json"))

        args_apply = parse_args(
            [
                "-c",
                "creds.json",
                "upgrade-to-audio",
                "--id",
                "PL_99",
                "--search-engine",
                "official",
                "--limit",
                "10",
                "--apply",
                "--cache",
                "custom.json",
            ]
        )
        self.assertEqual(args_apply.playlist_id, "PL_99")
        self.assertEqual(args_apply.search_engine, SearchEngine.OFFICIAL)
        self.assertEqual(args_apply.limit, 10)
        self.assertTrue(args_apply.apply)
        self.assertEqual(args_apply.cache, Path("custom.json"))


if __name__ == "__main__":
    unittest.main()