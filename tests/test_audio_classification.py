from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.domain import AuthSession, PlaylistItem, PlaylistSummary
from src.playlist_importer import sync_cache_from_account
from src.track_cache import TrackCacheRepository
from src.track_normalizer import build_canonical_key, infer_is_audio, is_topic_channel
from src.track_search import YTMusicAudioVerifier


class _NullObserver:
    def record(self, step: str, message: str, status: object = None) -> None:
        return None


class _FakePlaylistGateway:
    def __init__(
        self,
        playlists: list[PlaylistSummary],
        items_by_playlist: dict[str, list[PlaylistItem]],
    ) -> None:
        self._playlists = playlists
        self._items = items_by_playlist

    def list_playlists(self, session: AuthSession) -> list[PlaylistSummary]:
        return self._playlists

    def list_playlist_items(
        self, session: AuthSession, playlist_id: str
    ) -> list[PlaylistItem]:
        return self._items.get(playlist_id, [])


class _FakeAudioVerifier:
    def __init__(self, mapping: dict[str, bool | None]) -> None:
        self._mapping = mapping
        self.calls: list[str] = []

    def verify_is_audio(self, video_id: str) -> bool | None:
        self.calls.append(video_id)
        return self._mapping.get(video_id)


class _FakeYTMusicClient:
    def __init__(self, responses: dict[str, object]) -> None:
        self._responses = responses

    def get_song(self, video_id: str) -> object:
        value = self._responses.get(video_id)
        if isinstance(value, Exception):
            raise value
        return value


class TestAudioClassificationAndCache(unittest.TestCase):
    def test_topic_and_heuristics(self) -> None:
        self.assertTrue(is_topic_channel("Mudvayne - Topic"))
        self.assertFalse(is_topic_channel("MudvayneVEVO"))
        self.assertTrue(infer_is_audio("Dig", "Mudvayne - Topic"))
        self.assertTrue(infer_is_audio("Dig (Official Audio)", "RockChannel"))
        self.assertFalse(infer_is_audio("Dig (Official Video)", "MudvayneVEVO"))

    def test_canonical_key_preserves_non_latin_titles(self) -> None:
        key_a = build_canonical_key("DAMNED", "酔狂と交わる強迫的価値観")
        key_b = build_canonical_key("DAMNED", "別の曲")
        key_latin = build_canonical_key("Mötley Crüe", "Kickstart My Heart (Remastered)")

        self.assertEqual(key_a, "damned|酔狂と交わる強迫的価値観")
        self.assertNotEqual(key_a, key_b)
        self.assertEqual(key_latin, "motley crue|kickstart my heart")

    def test_cache_preserves_verified_audio_against_unverified_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache_path = Path(tmp) / "track_cache.json"
            cache = TrackCacheRepository(cache_path)
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_KORN",
                title="Blind",
                artist="Korn",
                is_audio=True,
                source="ytmusic",
                audio_verified=True,
            )

            # Un sync-cache normal sin verificar intenta escribir is_audio=False
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_KORN",
                title="Blind",
                artist="Korn",
                is_audio=False,
                source="account_sync",
                playlist_name="Nu Metal",
                audio_verified=False,
            )

            reloaded = TrackCacheRepository(cache_path)
            entry = reloaded.get("korn|blind")
            if entry is None:
                self.fail("La entrada 'korn|blind' debería existir en la caché.")
            self.assertTrue(entry.is_audio)
            self.assertTrue(entry.audio_verified)
            self.assertIn("Nu Metal", entry.playlists)

    def test_verify_audio_skips_topic_already_verified_and_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "track_cache.json")
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_VERIFIED",
                title="Blind",
                artist="Korn",
                is_audio=True,
                source="ytmusic",
                audio_verified=True,
            )

            playlists = [
                PlaylistSummary("PL1", "Lista 1", 3, "private", "2026-12-01"),
                PlaylistSummary("PL2", "Lista 2", 1, "private", "2026-12-02"),
            ]
            items = {
                "PL1": [
                    PlaylistItem("VID_TOPIC", "Dig", "Mudvayne - Topic", "mudvayne|dig"),
                    PlaylistItem("VID_VERIFIED", "Korn - Blind", "Korn", "korn|blind"),
                    PlaylistItem(
                        "VID_AMBIGUOUS", "Slipknot - Duality", "Slipknot", "slipknot|duality"
                    ),
                ],
                "PL2": [
                    # Misma canción dudosa en otra lista: no debe volver a consultar
                    PlaylistItem(
                        "VID_AMBIGUOUS", "Slipknot - Duality", "Slipknot", "slipknot|duality"
                    ),
                ],
            }

            verifier = _FakeAudioVerifier({"VID_AMBIGUOUS": False})
            session = AuthSession("tok", "UC1", "User", active=True)

            summary = sync_cache_from_account(
                session=session,
                playlist_gateway=_FakePlaylistGateway(playlists, items),
                cache=cache,
                observer=_NullObserver(),
                audio_verifier=verifier,
                verify_delay_seconds=0.0,
            )

            self.assertEqual(verifier.calls, ["VID_AMBIGUOUS"])
            self.assertEqual(summary.tracks_verified, 1)

            duality = cache.get("slipknot|duality")
            if duality is None:
                self.fail("La entrada 'slipknot|duality' debería existir en la caché.")
            self.assertFalse(duality.is_audio)
            self.assertTrue(duality.audio_verified)

            dig = cache.get("mudvayne|dig")
            if dig is None:
                self.fail("La entrada 'mudvayne|dig' debería existir en la caché.")
            self.assertTrue(dig.is_audio)
            self.assertTrue(dig.audio_verified)

    def test_ytmusic_audio_verifier_parses_video_types_and_errors(self) -> None:
        client = _FakeYTMusicClient(
            {
                "ATV_ID": {"videoDetails": {"musicVideoType": "MUSIC_VIDEO_TYPE_ATV"}},
                "OMV_ID": {"videoDetails": {"musicVideoType": "MUSIC_VIDEO_TYPE_OMV"}},
                "ERR_ID": OSError("timeout"),
                "EMPTY_ID": {},
            }
        )
        verifier = YTMusicAudioVerifier(client=client)

        self.assertTrue(verifier.verify_is_audio("ATV_ID"))
        self.assertFalse(verifier.verify_is_audio("OMV_ID"))
        self.assertIsNone(verifier.verify_is_audio("ERR_ID"))
        self.assertIsNone(verifier.verify_is_audio("EMPTY_ID"))


if __name__ == "__main__":
    unittest.main()