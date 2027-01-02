from __future__ import annotations

import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

from src.cli import _cmd_delete_playlist, parse_args
from src.domain import (
    AuthSession,
    PlaylistError,
    PlaylistItem,
    QuotaExceededError,
    StepStatus,
)
from src.playlist_deduplicator import (
    build_deduplication_plan,
    execute_deduplication_plan,
)
from src.playlist_mutations import (
    delete_playlist_item_with_cache,
    delete_playlist_with_cache,
)
from src.track_cache import TrackCacheRepository


@dataclass(frozen=True)
class _FakePlaylist:
    playlist_id: str
    title: str


class _FakeObserver:
    def __init__(self) -> None:
        self.events: list[tuple[str, str, StepStatus]] = []

    def record(
        self, step: str, message: str, status: StepStatus = StepStatus.OK
    ) -> None:
        self.events.append((step, message, status))


class _FakePlaylistGateway:
    def __init__(
        self,
        playlists: list[_FakePlaylist] | None = None,
        item_errors: dict[str, Exception] | None = None,
        playlist_errors: dict[str, Exception] | None = None,
    ) -> None:
        self._playlists = playlists or []
        self._item_errors = item_errors or {}
        self._playlist_errors = playlist_errors or {}
        self.deleted_item_ids: list[str] = []
        self.deleted_playlist_ids: list[str] = []

    def list_playlists(self, session: AuthSession) -> list[_FakePlaylist]:
        return list(self._playlists)

    def delete_playlist_item(
        self, session: AuthSession, playlist_item_id: str
    ) -> None:
        error = self._item_errors.get(playlist_item_id)
        if error is not None:
            raise error
        self.deleted_item_ids.append(playlist_item_id)

    def delete_playlist(self, session: AuthSession, playlist_id: str) -> None:
        error = self._playlist_errors.get(playlist_id)
        if error is not None:
            raise error
        self.deleted_playlist_ids.append(playlist_id)


class TestTrackCacheMutations(unittest.TestCase):
    def test_remove_playlist_from_track_preserves_entry_and_isrc(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="mudvayne|dig",
                video_id="VID_DIG",
                title="Dig",
                artist="Mudvayne",
                is_audio=True,
                source="ytmusic",
                isrc="USSM10010700",
                playlist_name="Nu Metal",
                audio_verified=True,
            )

            updated = cache.remove_playlist_from_track(
                canonical_key="mudvayne|dig",
                playlist_name="  nu metal  ",
            )
            self.assertEqual(updated, 1)

            reloaded = TrackCacheRepository(cache_path)
            self.assertEqual(len(reloaded), 1)
            entry = reloaded.get("mudvayne|dig", isrc="USSM10010700")
            self.assertIsNotNone(entry)
            assert entry is not None
            self.assertEqual(entry.video_id, "VID_DIG")
            self.assertEqual(entry.playlists, ())
            self.assertTrue(entry.audio_verified)

            by_isrc_only = reloaded.get("clave_inexistente", isrc="ussm10010700")
            self.assertIsNotNone(by_isrc_only)
            assert by_isrc_only is not None
            self.assertEqual(by_isrc_only.video_id, "VID_DIG")

    def test_remove_playlist_from_track_falls_back_to_video_id_across_keys(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="paledusk|legacy_key",
                video_id="VID_JP",
                title="NO WAY!!",
                artist="Paledusk",
                playlist_name="Resurrection Fest",
            )
            cache.put(
                canonical_key="paledusk|no way feat 粗品",
                video_id="VID_JP",
                title="NO WAY!! feat.粗品",
                artist="Paledusk",
                playlist_name="Resurrection Fest",
            )
            cache.add_playlist("paledusk|no way feat 粗品", "Favoritas")

            updated = cache.remove_playlist_from_track(
                canonical_key="clave_distinta_desde_youtube",
                playlist_name="resurrection fest",
                video_id="VID_JP",
            )
            self.assertEqual(updated, 2)

            reloaded = TrackCacheRepository(cache_path)
            first = reloaded.get("paledusk|legacy_key")
            second = reloaded.get("paledusk|no way feat 粗品")
            assert first is not None and second is not None
            self.assertEqual(first.playlists, ())
            self.assertEqual(second.playlists, ("Favoritas",))

    def test_remove_playlist_from_all_tracks_cleans_only_target_playlist(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_1",
                title="Blind",
                artist="Korn",
                playlist_name="Canciones A",
            )
            cache.add_playlist("korn|blind", "Canciones B")
            cache.put(
                canonical_key="slipknot|duality",
                video_id="VID_2",
                title="Duality",
                artist="Slipknot",
                playlist_name="Canciones A",
            )
            cache.put(
                canonical_key="deftones|change",
                video_id="VID_3",
                title="Change",
                artist="Deftones",
                playlist_name="Canciones B",
            )

            updated = cache.remove_playlist_from_all_tracks("  canciones a ")
            self.assertEqual(updated, 2)

            reloaded = TrackCacheRepository(cache_path)
            self.assertEqual(len(reloaded), 3)
            korn = reloaded.get("korn|blind")
            slipknot = reloaded.get("slipknot|duality")
            deftones = reloaded.get("deftones|change")
            assert korn is not None and slipknot is not None and deftones is not None
            self.assertEqual(korn.playlists, ("Canciones B",))
            self.assertEqual(slipknot.playlists, ())
            self.assertEqual(deftones.playlists, ("Canciones B",))

    def test_sync_kept_track_upgrades_or_replaces_removed_without_creating_new(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="band|song_a",
                video_id="VID_OLD_MV",
                title="Song A",
                artist="Band",
                is_audio=False,
                audio_verified=True,
                playlist_name="Lista A",
            )
            cache.put(
                canonical_key="band|song_b",
                video_id="VID_HEURISTIC",
                title="Song B",
                artist="Band",
                is_audio=True,
                audio_verified=False,
                playlist_name="Lista A",
            )

            updated_a = cache.sync_kept_track(
                canonical_key="band|song_a",
                kept_video_id="VID_TOPIC_A",
                kept_is_audio=True,
                kept_audio_verified=True,
                removed_video_ids={"VID_OLD_MV"},
            )
            updated_b = cache.sync_kept_track(
                canonical_key="band|song_b",
                kept_video_id="VID_TOPIC_B",
                kept_is_audio=True,
                kept_audio_verified=True,
                removed_video_ids={"VID_OTHER"},
            )
            updated_missing = cache.sync_kept_track(
                canonical_key="band|not_in_cache",
                kept_video_id="VID_NEW",
                kept_is_audio=True,
                kept_audio_verified=True,
                removed_video_ids={"VID_DEL"},
            )

            self.assertEqual(updated_a, 1)
            self.assertEqual(updated_b, 1)
            self.assertEqual(updated_missing, 0)
            self.assertEqual(len(cache), 2)

            entry_a = cache.get("band|song_a")
            entry_b = cache.get("band|song_b")
            assert entry_a is not None and entry_b is not None
            self.assertEqual(entry_a.video_id, "VID_TOPIC_A")
            self.assertTrue(entry_a.is_audio)
            self.assertTrue(entry_a.audio_verified)
            self.assertEqual(entry_b.video_id, "VID_TOPIC_B")
            self.assertTrue(entry_b.audio_verified)

    def test_sync_kept_track_never_degrades_verified_audio_to_video(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_TOPIC",
                title="Blind",
                artist="Korn",
                is_audio=True,
                audio_verified=True,
                playlist_name="Lista A",
            )

            updated = cache.sync_kept_track(
                canonical_key="korn|blind",
                kept_video_id="VID_MV",
                kept_is_audio=False,
                kept_audio_verified=False,
                removed_video_ids={"VID_TOPIC"},
            )
            self.assertEqual(updated, 0)

            entry = cache.get("korn|blind")
            assert entry is not None
            self.assertEqual(entry.video_id, "VID_TOPIC")
            self.assertTrue(entry.is_audio)
            self.assertTrue(entry.audio_verified)


class TestPlaylistMutations(unittest.TestCase):
    def setUp(self) -> None:
        self.session = AuthSession("Tester", "UC123", "token-abc")
        self.item = PlaylistItem(
            video_id="VID_1",
            title="Blind",
            channel_title="Korn - Topic",
            canonical_key="korn|blind",
            playlist_item_id="pli_1",
        )

    def test_delete_playlist_item_with_cache_updates_and_persists_on_success(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_1",
                title="Blind",
                artist="Korn",
                playlist_name="Nu Metal",
            )
            gateway = _FakePlaylistGateway()

            changed = delete_playlist_item_with_cache(
                session=self.session,
                playlist_gateway=gateway,
                item=self.item,
                playlist_title="Nu Metal",
                cache=cache,
            )

            self.assertTrue(changed)
            self.assertEqual(gateway.deleted_item_ids, ["pli_1"])
            reloaded = TrackCacheRepository(cache_path)
            entry = reloaded.get("korn|blind")
            assert entry is not None
            self.assertEqual(entry.playlists, ())

    def test_delete_playlist_item_with_cache_respects_keep_playlist_and_autosave(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_1",
                title="Blind",
                artist="Korn",
                playlist_name="Nu Metal",
            )
            gateway = _FakePlaylistGateway()

            # Caso 1: remove_from_playlist_cache=False mantiene la playlist en caché
            changed_keep = delete_playlist_item_with_cache(
                session=self.session,
                playlist_gateway=gateway,
                item=self.item,
                playlist_title="Nu Metal",
                cache=cache,
                remove_from_playlist_cache=False,
                auto_save=True,
            )
            self.assertFalse(changed_keep)
            entry_after_keep = cache.get("korn|blind")
            assert entry_after_keep is not None
            self.assertEqual(entry_after_keep.playlists, ("Nu Metal",))

            # Caso 2: auto_save=False modifica solo en memoria hasta llamar a save()
            changed_mem = delete_playlist_item_with_cache(
                session=self.session,
                playlist_gateway=gateway,
                item=self.item,
                playlist_title="Nu Metal",
                cache=cache,
                remove_from_playlist_cache=True,
                auto_save=False,
            )
            self.assertTrue(changed_mem)
            entry_in_memory = cache.get("korn|blind")
            entry_on_disk = TrackCacheRepository(cache_path).get("korn|blind")
            assert entry_in_memory is not None and entry_on_disk is not None
            self.assertEqual(entry_in_memory.playlists, ())
            self.assertEqual(entry_on_disk.playlists, ("Nu Metal",))

    def test_delete_playlist_item_with_cache_leaves_cache_untouched_on_errors(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_1",
                title="Blind",
                artist="Korn",
                playlist_name="Nu Metal",
            )

            gateway_err = _FakePlaylistGateway(
                item_errors={"pli_1": PlaylistError("Error 500")}
            )
            with self.assertRaises(PlaylistError):
                delete_playlist_item_with_cache(
                    self.session, gateway_err, self.item, "Nu Metal", cache
                )

            gateway_quota = _FakePlaylistGateway(
                item_errors={"pli_1": QuotaExceededError("Cuota agotada")}
            )
            with self.assertRaises(QuotaExceededError):
                delete_playlist_item_with_cache(
                    self.session, gateway_quota, self.item, "Nu Metal", cache
                )

            missing_id_item = PlaylistItem(
                video_id="VID_1",
                title="Blind",
                channel_title="Korn - Topic",
                canonical_key="korn|blind",
                playlist_item_id="",
            )
            with self.assertRaises(PlaylistError):
                delete_playlist_item_with_cache(
                    self.session, _FakePlaylistGateway(), missing_id_item, "Nu Metal", cache
                )

            reloaded = TrackCacheRepository(cache_path)
            entry = reloaded.get("korn|blind")
            assert entry is not None
            self.assertEqual(entry.playlists, ("Nu Metal",))

    def test_delete_playlist_with_cache_updates_only_on_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_1",
                title="Blind",
                artist="Korn",
                playlist_name="Canciones A",
            )

            failing_gateway = _FakePlaylistGateway(
                playlist_errors={"PL_A": PlaylistError("Fallo de red")}
            )
            with self.assertRaises(PlaylistError):
                delete_playlist_with_cache(
                    self.session, failing_gateway, "PL_A", "Canciones A", cache
                )
            entry_after_fail = TrackCacheRepository(cache_path).get("korn|blind")
            assert entry_after_fail is not None
            self.assertEqual(entry_after_fail.playlists, ("Canciones A",))

            ok_gateway = _FakePlaylistGateway()
            updated = delete_playlist_with_cache(
                self.session, ok_gateway, "PL_A", "Canciones A", cache
            )
            self.assertEqual(updated, 1)
            self.assertEqual(ok_gateway.deleted_playlist_ids, ["PL_A"])
            entry_after_ok = TrackCacheRepository(cache_path).get("korn|blind")
            assert entry_after_ok is not None
            self.assertEqual(entry_after_ok.playlists, ())


class TestDeduplicationAndCliCacheSync(unittest.TestCase):
    def setUp(self) -> None:
        self.session = AuthSession("Tester", "UC123", "token-abc")

    def test_remove_duplicates_apply_syncs_cache_and_saves_on_quota_exceeded(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="mudvayne|dig",
                video_id="VID_MV",
                title="Dig (Official Video)",
                artist="Mudvayne",
                is_audio=False,
                audio_verified=True,
                playlist_name="Nu Metal",
            )
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_KORN_MV",
                title="Blind (Official Video)",
                artist="Korn",
                is_audio=False,
                audio_verified=True,
                playlist_name="Nu Metal",
            )

            items = [
                PlaylistItem(
                    video_id="VID_MV",
                    title="Dig (Official Video)",
                    channel_title="MudvayneVEVO",
                    canonical_key="mudvayne|dig",
                    playlist_item_id="pli_dig_mv",
                ),
                PlaylistItem(
                    video_id="VID_TOPIC",
                    title="Dig",
                    channel_title="Mudvayne - Topic",
                    canonical_key="mudvayne|dig",
                    playlist_item_id="pli_dig_topic",
                ),
                PlaylistItem(
                    video_id="VID_KORN_MV",
                    title="Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_korn_mv",
                ),
                PlaylistItem(
                    video_id="VID_KORN_TOPIC",
                    title="Blind",
                    channel_title="Korn - Topic",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_korn_topic",
                ),
            ]
            plan = build_deduplication_plan("Nu Metal", items, cache)
            gateway = _FakePlaylistGateway(
                item_errors={"pli_korn_mv": QuotaExceededError("Cuota agotada")}
            )

            result = execute_deduplication_plan(
                session=self.session,
                playlist_gateway=gateway,
                plan=plan,
                apply=True,
                cache=cache,
            )

            self.assertEqual(result.deleted_count, 1)
            self.assertTrue(result.quota_exceeded)
            self.assertEqual(result.skipped_after_quota, 1)
            self.assertEqual(result.cache_updated_count, 1)

            reloaded = TrackCacheRepository(cache_path)
            dig = reloaded.get("mudvayne|dig")
            korn = reloaded.get("korn|blind")
            assert dig is not None and korn is not None
            self.assertEqual(dig.video_id, "VID_TOPIC")
            self.assertTrue(dig.is_audio)
            self.assertTrue(dig.audio_verified)
            self.assertEqual(dig.playlists, ("Nu Metal",))
            # El segundo grupo no llegó a borrarse por cuota: sigue intacto
            self.assertEqual(korn.video_id, "VID_KORN_MV")
            self.assertEqual(korn.playlists, ("Nu Metal",))

    def test_remove_duplicates_apply_does_not_degrade_or_create_cache_entries(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_TOPIC_A",
                title="Blind",
                artist="Korn",
                is_audio=True,
                audio_verified=True,
                playlist_name="Lista A",
            )

            items = [
                PlaylistItem(
                    video_id="VID_MV_1",
                    title="Blind (Official Music Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_mv_1",
                ),
                PlaylistItem(
                    video_id="VID_MV_2",
                    title="Blind (Official Video)",
                    channel_title="KornVEVO",
                    canonical_key="korn|blind",
                    playlist_item_id="pli_mv_2",
                ),
                PlaylistItem(
                    video_id="VID_NEW_1",
                    title="Duality",
                    channel_title="Slipknot - Topic",
                    canonical_key="slipknot|duality",
                    playlist_item_id="pli_new_1",
                ),
                PlaylistItem(
                    video_id="VID_NEW_2",
                    title="Duality",
                    channel_title="Slipknot - Topic",
                    canonical_key="slipknot|duality",
                    playlist_item_id="pli_new_2",
                ),
            ]
            plan = build_deduplication_plan("Lista B", items, cache)
            gateway = _FakePlaylistGateway()

            result = execute_deduplication_plan(
                session=self.session,
                playlist_gateway=gateway,
                plan=plan,
                apply=True,
                cache=cache,
            )

            self.assertEqual(result.deleted_count, 2)
            self.assertEqual(result.cache_updated_count, 0)

            reloaded = TrackCacheRepository(cache_path)
            self.assertEqual(len(reloaded), 1)
            korn = reloaded.get("korn|blind")
            assert korn is not None
            self.assertEqual(korn.video_id, "VID_TOPIC_A")
            self.assertTrue(korn.is_audio)
            self.assertTrue(korn.audio_verified)
            self.assertIsNone(reloaded.get("slipknot|duality"))

    def test_parse_args_delete_playlist_supports_cache_option(self) -> None:
        args_default = parse_args(
            ["-c", "creds.json", "delete-playlist", "--name", "Canciones A"]
        )
        self.assertEqual(args_default.command, "delete-playlist")
        self.assertEqual(args_default.name, "Canciones A")
        self.assertEqual(args_default.cache, Path("track_cache.json"))

        args_custom = parse_args(
            [
                "-c",
                "creds.json",
                "delete-playlist",
                "--id",
                "PL_123",
                "--cache",
                "custom/cache.json",
            ]
        )
        self.assertEqual(args_custom.playlist_id, "PL_123")
        self.assertEqual(args_custom.cache, Path("custom/cache.json"))

    def test_cmd_delete_playlist_by_id_cleans_existing_cache_and_reports(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_1",
                title="Blind",
                artist="Korn",
                playlist_name="Canciones A",
            )
            cache.add_playlist("korn|blind", "Canciones B")

            gateway = _FakePlaylistGateway(
                playlists=[_FakePlaylist(playlist_id="PL_A", title="Canciones A")]
            )
            observer = _FakeObserver()
            args = parse_args(
                [
                    "-c",
                    "creds.json",
                    "delete-playlist",
                    "--id",
                    "PL_A",
                    "--cache",
                    str(cache_path),
                ]
            )

            _cmd_delete_playlist(self.session, gateway, args, observer)

            self.assertEqual(gateway.deleted_playlist_ids, ["PL_A"])
            reloaded = TrackCacheRepository(cache_path)
            entry = reloaded.get("korn|blind")
            assert entry is not None
            self.assertEqual(entry.playlists, ("Canciones B",))

            cache_messages = [
                msg for step, msg, _ in observer.events if step == "CACHE"
            ]
            self.assertEqual(len(cache_messages), 1)
            self.assertIn("Canciones A", cache_messages[0])
            self.assertIn("1 entradas", cache_messages[0])

    def test_cmd_delete_playlist_does_not_create_missing_cache_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing_cache = Path(tmp) / "no_existe.json"
            gateway = _FakePlaylistGateway(
                playlists=[_FakePlaylist(playlist_id="PL_A", title="Canciones A")]
            )
            observer = _FakeObserver()
            args = parse_args(
                [
                    "-c",
                    "creds.json",
                    "delete-playlist",
                    "--name",
                    "Canciones A",
                    "--cache",
                    str(missing_cache),
                ]
            )

            _cmd_delete_playlist(self.session, gateway, args, observer)

            self.assertEqual(gateway.deleted_playlist_ids, ["PL_A"])
            self.assertFalse(missing_cache.exists())
            cache_messages = [
                msg for step, msg, _ in observer.events if step == "CACHE"
            ]
            self.assertEqual(len(cache_messages), 1)
            self.assertIn("No existe caché local", cache_messages[0])


if __name__ == "__main__":
    unittest.main()