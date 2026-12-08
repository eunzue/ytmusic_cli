from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

from src.domain import (
    AuthSession,
    CreatePlaylistRequest,
    PlaylistItem,
    PlaylistSummary,
    QuotaExceededError,
    StepStatus,
    TrackSearchResult,
)
from src.playlist_importer import import_csv_to_playlist, sync_cache_from_account
from src.track_cache import TrackCacheRepository
from src.track_normalizer import (
    build_canonical_key,
    build_youtube_canonical_key,
    sanitize_filename,
)
from src.track_search import YTMusicTrackSearchGateway, score_official_candidate


class _DummyObserver:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, StepStatus]] = []

    def record(
        self, step: str, message: str, status: StepStatus = StepStatus.OK
    ) -> None:
        self.events.append((step, message, status))


class _FakePlaylistGateway:
    def __init__(
        self,
        playlists: list[PlaylistSummary] | None = None,
        items_by_playlist: dict[str, list[PlaylistItem]] | None = None,
        fail_quota_on_video_id: str | None = None,
    ) -> None:
        self.playlists = list(playlists or [])
        self.items_by_playlist = dict(items_by_playlist or {})
        self.fail_quota_on_video_id = fail_quota_on_video_id
        self.inserted: list[tuple[str, str]] = []
        self.created: list[str] = []

    def list_playlists(self, session: AuthSession) -> list[PlaylistSummary]:
        return list(self.playlists)

    def create_playlist(
        self, session: AuthSession, request_data: CreatePlaylistRequest
    ) -> PlaylistSummary:
        self.created.append(request_data.title)
        pl = PlaylistSummary(
            "PL_CREATED",
            request_data.title,
            0,
            request_data.privacy_status.value,
            "2026-12-07",
        )
        self.playlists.append(pl)
        return pl

    def delete_playlist(self, session: AuthSession, playlist_id: str) -> None:
        return None

    def list_playlist_items(
        self, session: AuthSession, playlist_id: str
    ) -> list[PlaylistItem]:
        return list(self.items_by_playlist.get(playlist_id, []))

    def add_track_to_playlist(
        self, session: AuthSession, playlist_id: str, video_id: str
    ) -> None:
        if video_id == self.fail_quota_on_video_id:
            raise QuotaExceededError("Cuota diaria agotada")
        self.inserted.append((playlist_id, video_id))


class _FakeSearchGateway:
    def __init__(self, mapping: dict[str, TrackSearchResult]) -> None:
        self.mapping = mapping
        self.calls: list[tuple[str, str]] = []

    def search_track(
        self, session: AuthSession, artist: str, title: str
    ) -> TrackSearchResult | None:
        self.calls.append((artist, title))
        return self.mapping.get(f"{artist}|{title}")


class _FakeYTMusicClient:
    def __init__(self, songs: list[dict[str, object]], videos: list[dict[str, object]]) -> None:
        self._songs = songs
        self._videos = videos
        self.filters_used: list[str] = []

    def search(self, query: str, filter: str = "songs", limit: int = 5) -> list[dict[str, object]]:
        self.filters_used.append(filter)
        return self._songs if filter == "songs" else self._videos


class TestTrackNormalizerAndSearch(unittest.TestCase):
    def test_canonical_key_collapses_versions_and_topic_channels(self) -> None:
        csv_key = build_canonical_key("Mudvayne", "Dig (Remastered 2020)")
        yt_topic = build_youtube_canonical_key("Dig - Live at Ozzfest", "Mudvayne - Topic")
        yt_std = build_youtube_canonical_key("Mudvayne - Dig (Official Audio)", "MudvayneVEVO")

        self.assertEqual(csv_key, "mudvayne|dig")
        self.assertEqual(yt_topic, csv_key)
        self.assertEqual(yt_std, csv_key)

    def test_sanitize_filename_replaces_invalid_chars(self) -> None:
        self.assertEqual(sanitize_filename('AC/DC: "Directo"?'), "AC_DC_ _Directo_")

    def test_official_scoring_prefers_audio_over_music_video(self) -> None:
        audio_score, is_audio = score_official_candidate(
            "Dig", "Mudvayne - Topic", "Mudvayne", "Dig"
        )
        video_score, is_video_audio = score_official_candidate(
            "Mudvayne - Dig (Official Music Video)", "MudvayneVEVO", "Mudvayne", "Dig"
        )
        self.assertGreater(audio_score, video_score)
        self.assertTrue(is_audio)
        self.assertFalse(is_video_audio)

    def test_ytmusic_prefers_songs_and_falls_back_to_videos(self) -> None:
        session = AuthSession("tok", "UC1", "User", active=True)
        client_audio = _FakeYTMusicClient(
            songs=[{"videoId": "VID_AUDIO", "title": "Dig", "artists": [{"name": "Mudvayne"}]}],
            videos=[{"videoId": "VID_CLIP", "title": "Dig", "artists": [{"name": "Mudvayne"}]}],
        )
        gw_audio = YTMusicTrackSearchGateway(client=client_audio)
        res_audio = gw_audio.search_track(session, "Mudvayne", "Dig")
        self.assertIsNotNone(res_audio)
        self.assertEqual(res_audio.video_id, "VID_AUDIO")
        self.assertTrue(res_audio.is_audio)
        self.assertEqual(client_audio.filters_used, ["songs"])

        client_fallback = _FakeYTMusicClient(
            songs=[],
            videos=[{"videoId": "VID_CLIP", "title": "Dig", "artists": [{"name": "Mudvayne"}]}],
        )
        gw_fallback = YTMusicTrackSearchGateway(client=client_fallback)
        res_clip = gw_fallback.search_track(session, "Mudvayne", "Dig")
        self.assertIsNotNone(res_clip)
        self.assertEqual(res_clip.video_id, "VID_CLIP")
        self.assertFalse(res_clip.is_audio)
        self.assertEqual(client_fallback.filters_used, ["songs", "videos"])


class TestPlaylistImporter(unittest.TestCase):
    def setUp(self) -> None:
        self.session = AuthSession("tok", "UC1", "Tester", active=True)

    def _write_csv(self, path: Path, headers: list[str], rows: list[list[str]]) -> None:
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(headers)
            writer.writerows(rows)

    def test_import_skips_existing_uses_cache_and_stops_on_quota(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            csv_path = tmp_dir / "input.csv"
            cache_path = tmp_dir / "track_cache.json"

            headers = ["Track URI", "ISRC", "Track Name", "Artist Name(s)"]
            self._write_csv(
                csv_path,
                headers,
                [
                    ["uri1", "ISRC1", "Dig", "Mudvayne"],        # Ya en lista -> omitida sin buscar
                    ["uri2", "ISRC2", "Blind", "Korn"],          # Nueva -> insertada
                    ["uri3", "ISRC3", "Wait and Bleed", "Slipknot"],  # Salta cuota
                    ["uri4", "ISRC4", "Toxicity", "System of a Down"],  # Pendiente -> fallada sin buscar
                ],
            )

            existing_pl = PlaylistSummary("PL1", "Nu Metal", 1, "private", "2026-01-01")
            existing_items = [
                PlaylistItem("VID_DIG", "Dig", "Mudvayne - Topic", "mudvayne|dig")
            ]
            pl_gw = _FakePlaylistGateway(
                playlists=[existing_pl],
                items_by_playlist={"PL1": existing_items},
                fail_quota_on_video_id="VID_SLIP",
            )
            search_gw = _FakeSearchGateway(
                {
                    "Korn|Blind": TrackSearchResult("VID_BLIND", "Blind", "Korn - Topic", True, "ytmusic"),
                    "Slipknot|Wait and Bleed": TrackSearchResult("VID_SLIP", "Wait and Bleed", "Slipknot - Topic", True, "ytmusic"),
                    "System of a Down|Toxicity": TrackSearchResult("VID_TOX", "Toxicity", "SOAD - Topic", True, "ytmusic"),
                }
            )
            cache = TrackCacheRepository(cache_path)
            observer = _DummyObserver()

            summary = import_csv_to_playlist(
                session=self.session,
                playlist_name="Nu Metal",
                csv_path=csv_path,
                playlist_gateway=pl_gw,
                search_gateway=search_gw,
                cache=cache,
                observer=observer,
                insert_delay_seconds=0.0,
            )

            self.assertTrue(summary.quota_exceeded)
            self.assertEqual(summary.skipped_count, 1)
            self.assertEqual(summary.inserted_count, 1)
            self.assertEqual(summary.failed_count, 2)
            # Solo se buscaron Blind y Wait and Bleed (ni Dig por duplicada ni Toxicity por cuota)
            self.assertEqual(len(search_gw.calls), 2)

            # Aviso obligatorio cuando la lista ya existe
            self.assertTrue(
                any(
                    "Se van a proceder a añadir las canciones en la lista de reproducción" in msg
                    for _, msg, _ in observer.events
                )
            )

            # Verificación de cabeceras y contenido de los 3 CSV
            with summary.failed_csv.open("r", encoding="utf-8-sig") as f:
                failed_reader = list(csv.DictReader(f))
            self.assertEqual(len(failed_reader), 2)
            self.assertEqual(failed_reader[0]["Track Name"], "Wait and Bleed")
            self.assertEqual(failed_reader[1]["Track Name"], "Toxicity")
            self.assertIn("Cuota diaria", failed_reader[1]["Motivo"])

            # Re-ejecución pasando '.falladas.csv' debe limpiar la columna Motivo en la salida
            pl_gw.fail_quota_on_video_id = None
            summary_retry = import_csv_to_playlist(
                session=self.session,
                playlist_name="Nu Metal",
                csv_path=summary.failed_csv,
                playlist_gateway=pl_gw,
                search_gateway=search_gw,
                cache=TrackCacheRepository(cache_path),
                observer=_DummyObserver(),
                insert_delay_seconds=0.0,
            )
            self.assertEqual(summary_retry.inserted_count, 2)
            self.assertEqual(summary_retry.failed_count, 0)
            with summary_retry.inserted_csv.open("r", encoding="utf-8-sig") as f:
                inserted_headers = csv.DictReader(f).fieldnames
            self.assertEqual(inserted_headers, headers)

    def test_sync_cache_indexes_all_account_playlists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "track_cache.json")
            pl_gw = _FakePlaylistGateway(
                playlists=[
                    PlaylistSummary("PL1", "Punk", 1, "private", "2026-01-01"),
                    PlaylistSummary("PL2", "Clásicos", 1, "private", "2026-01-02"),
                ],
                items_by_playlist={
                    "PL1": [
                        PlaylistItem("VID1", "Blitzkrieg Bop", "Ramones - Topic", "ramones|blitzkrieg bop")
                    ],
                    "PL2": [
                        PlaylistItem("VID1", "Blitzkrieg Bop", "Ramones - Topic", "ramones|blitzkrieg bop")
                    ],
                },
            )
            sync_summary = sync_cache_from_account(
                self.session, pl_gw, cache, _DummyObserver()
            )
            self.assertEqual(sync_summary.playlists_scanned, 2)
            self.assertEqual(sync_summary.tracks_indexed, 2)
            cached = cache.get("ramones|blitzkrieg bop")
            self.assertIsNotNone(cached)
            self.assertEqual(cached.video_id, "VID1")
            self.assertEqual(cached.playlists, ("Clásicos", "Punk"))
