from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from src.cli import parse_args
from src.domain import PlaylistItem
from src.playlist_stats import analyze_playlist_items, format_playlist_stats
from src.track_cache import TrackCacheRepository


class TestPlaylistStats(unittest.TestCase):
    def test_empty_playlist_returns_zero_percentages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "track_cache.json")
            stats = analyze_playlist_items("Vacía", [], cache)

            self.assertEqual(stats.total_tracks, 0)
            self.assertEqual(stats.unique_tracks, 0)
            self.assertEqual(stats.audio_percentage, 0.0)
            self.assertEqual(stats.video_percentage, 0.0)
            self.assertEqual(stats.verified_percentage, 0.0)
            self.assertEqual(stats.duplicate_occurrences, 0)
            self.assertEqual(stats.top_artists, ())
            self.assertEqual(stats.duplicates, ())

    def test_analyze_combines_topic_cache_heuristics_artists_and_duplicates(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = TrackCacheRepository(Path(tmp) / "track_cache.json")
            cache.put(
                canonical_key="korn|blind",
                video_id="VID_KORN_1",
                title="Blind",
                artist="Korn",
                is_audio=True,
                source="ytmusic",
                audio_verified=True,
            )

            items = [
                # Topic -> audio=True, verified=True
                PlaylistItem("VID_MUD_1", "Dig", "Mudvayne - Topic", "mudvayne|dig"),
                # Caché verificada -> audio=True, verified=True
                PlaylistItem("VID_KORN_1", "Korn - Blind", "Korn", "korn|blind"),
                # Duplicado de la misma canción (distinto video_id, sin verificar -> video)
                PlaylistItem(
                    "VID_KORN_2",
                    "korn - Blind (Official Video)",
                    "KornVEVO",
                    "korn|blind",
                ),
                # Otra canción de Korn (heurística -> video, no verificada)
                PlaylistItem(
                    "VID_KORN_3",
                    "Korn - Freak on a Leash (Official Video)",
                    "KornVEVO",
                    "korn|freak on a leash",
                ),
            ]

            stats = analyze_playlist_items("Nu Metal", items, cache, top_n=2)

            self.assertEqual(stats.total_tracks, 4)
            self.assertEqual(stats.unique_tracks, 3)
            self.assertEqual(stats.audio_count, 2)
            self.assertEqual(stats.video_count, 2)
            self.assertEqual(stats.verified_count, 2)
            self.assertAlmostEqual(stats.audio_percentage, 50.0)
            self.assertAlmostEqual(stats.video_percentage, 50.0)
            self.assertAlmostEqual(stats.verified_percentage, 50.0)
            self.assertEqual(stats.duplicate_occurrences, 1)

            # Top artistas (agrupando "Korn" y "korn" sin distinguir mayúsculas)
            self.assertEqual(len(stats.top_artists), 2)
            self.assertEqual(stats.top_artists[0].artist, "Korn")
            self.assertEqual(stats.top_artists[0].count, 3)
            self.assertEqual(stats.top_artists[1].artist, "Mudvayne")
            self.assertEqual(stats.top_artists[1].count, 1)

            # Duplicados
            self.assertEqual(len(stats.duplicates), 1)
            dup = stats.duplicates[0]
            self.assertEqual(dup.key, "korn|blind")
            self.assertEqual(dup.count, 2)
            self.assertEqual(dup.video_ids, ("VID_KORN_1", "VID_KORN_2"))

            report = format_playlist_stats(stats)
            self.assertIn("=== Estadísticas de 'Nu Metal' ===", report)
            self.assertIn("Total de canciones : 4 (3 únicas)", report)
            self.assertIn("Top 2 artistas:", report)
            self.assertIn("Canciones duplicadas:", report)
            self.assertIn("VID_KORN_1, VID_KORN_2", report)

    def test_parse_args_playlist_stats(self) -> None:
        args = parse_args(
            [
                "-c",
                "credentials.json",
                "playlist-stats",
                "--name",
                "Nu Metal",
                "--top",
                "5",
                "--cache",
                "custom_cache.json",
            ]
        )
        self.assertEqual(args.command, "playlist-stats")
        self.assertEqual(args.name, "Nu Metal")
        self.assertIsNone(args.playlist_id)
        self.assertEqual(args.top, 5)
        self.assertEqual(args.cache, Path("custom_cache.json"))


if __name__ == "__main__":
    unittest.main()