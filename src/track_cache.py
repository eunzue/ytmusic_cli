from __future__ import annotations

import json
from collections.abc import Collection
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class CachedTrack:
    video_id: str
    title: str
    artist: str
    is_audio: bool
    source: str
    playlists: tuple[str, ...] = ()
    audio_verified: bool = False


class TrackCacheRepository:
    """Repositorio JSON local para reutilizar videoId entre ejecuciones y listas."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._by_key: dict[str, dict[str, object]] = {}
        self._by_isrc: dict[str, str] = {}
        self._load()

    @property
    def path(self) -> Path:
        return self._path

    @property
    def exists(self) -> bool:
        return self._path.exists()

    def _load(self) -> None:
        if not self._path.exists():
            return
        try:
            payload = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return

        by_key = payload.get("by_key", {})
        by_isrc = payload.get("by_isrc", {})
        if isinstance(by_key, dict):
            self._by_key = by_key
        if isinstance(by_isrc, dict):
            self._by_isrc = {str(k): str(v) for k, v in by_isrc.items()}

    @staticmethod
    def _remove_playlist_from_entry(
        entry: dict[str, object], target_fold: str
    ) -> bool:
        raw_playlists = entry.get("playlists", [])
        if not isinstance(raw_playlists, list):
            return False

        playlists = [str(p) for p in raw_playlists if p]
        filtered = [p for p in playlists if p.strip().casefold() != target_fold]
        if len(filtered) == len(playlists):
            return False

        entry["playlists"] = filtered
        return True

    @staticmethod
    def _audio_quality_rank(is_audio: bool, audio_verified: bool) -> tuple[bool, bool]:
        return (is_audio and audio_verified, is_audio)

    def get(self, canonical_key: str, isrc: str = "") -> CachedTrack | None:
        resolved_key = canonical_key
        clean_isrc = isrc.strip().upper()
        if clean_isrc and clean_isrc in self._by_isrc:
            resolved_key = self._by_isrc[clean_isrc]

        entry = self._by_key.get(resolved_key)
        if not entry and canonical_key != resolved_key:
            entry = self._by_key.get(canonical_key)
        if not entry:
            return None

        raw_playlists = entry.get("playlists", [])
        playlists = (
            tuple(str(p) for p in raw_playlists if p)
            if isinstance(raw_playlists, list)
            else ()
        )

        return CachedTrack(
            video_id=str(entry.get("video_id", "")),
            title=str(entry.get("title", "")),
            artist=str(entry.get("artist", "")),
            is_audio=bool(entry.get("is_audio", True)),
            source=str(entry.get("source", "cache")),
            playlists=playlists,
            audio_verified=bool(
                entry.get("audio_verified", entry.get("source") == "ytmusic")
            ),
        )

    def put(
        self,
        canonical_key: str,
        video_id: str,
        title: str,
        artist: str,
        is_audio: bool = True,
        source: str = "youtube",
        isrc: str = "",
        playlist_name: str | None = None,
        persist: bool = True,
        audio_verified: bool = False,
    ) -> None:
        if not canonical_key or not video_id:
            return

        existing = self._by_key.get(canonical_key, {})
        existing_playlists = existing.get("playlists", [])
        merged_playlists = (
            [str(p) for p in existing_playlists if p]
            if isinstance(existing_playlists, list)
            else []
        )

        if playlist_name and playlist_name.strip():
            clean_pl = playlist_name.strip()
            if clean_pl not in merged_playlists:
                merged_playlists.append(clean_pl)
                merged_playlists.sort(key=str.casefold)

        # No degradar un is_audio ya verificado del mismo video_id
        was_verified = bool(
            existing.get("audio_verified", existing.get("source") == "ytmusic")
        )
        if existing.get("video_id") == video_id and was_verified and not audio_verified:
            is_audio = bool(existing.get("is_audio", is_audio))
            audio_verified = True

        self._by_key[canonical_key] = {
            "video_id": video_id,
            "title": title,
            "artist": artist,
            "is_audio": is_audio,
            "source": source,
            "playlists": merged_playlists,
            "audio_verified": audio_verified,
        }
        clean_isrc = isrc.strip().upper()
        if clean_isrc:
            self._by_isrc[clean_isrc] = canonical_key

        if persist:
            self.save()

    def add_playlist(
        self, canonical_key: str, playlist_name: str, persist: bool = True
    ) -> None:
        entry = self._by_key.get(canonical_key)
        clean_pl = playlist_name.strip()
        if not entry or not clean_pl:
            return

        raw_playlists = entry.get("playlists", [])
        playlists = (
            [str(p) for p in raw_playlists if p]
            if isinstance(raw_playlists, list)
            else []
        )
        if clean_pl not in playlists:
            playlists.append(clean_pl)
            playlists.sort(key=str.casefold)
            entry["playlists"] = playlists
            if persist:
                self.save()

    def remove_playlist_from_track(
        self,
        canonical_key: str,
        playlist_name: str,
        video_id: str = "",
        persist: bool = True,
    ) -> int:
        """Quita playlist_name de la entrada sin borrar nunca el registro de caché.

        Busca primero por canonical_key; si no modifica nada y se indica video_id,
        hace fallback recorriendo todas las entradas de by_key con ese video_id.
        """
        target_fold = playlist_name.strip().casefold()
        if not target_fold:
            return 0

        updated = 0
        if canonical_key:
            entry = self._by_key.get(canonical_key)
            if isinstance(entry, dict) and self._remove_playlist_from_entry(
                entry, target_fold
            ):
                updated += 1

        if updated == 0 and video_id:
            for entry in self._by_key.values():
                if (
                    isinstance(entry, dict)
                    and str(entry.get("video_id", "")) == video_id
                    and self._remove_playlist_from_entry(entry, target_fold)
                ):
                    updated += 1

        if updated > 0 and persist:
            self.save()
        return updated

    def remove_playlist_from_all_tracks(
        self, playlist_name: str, persist: bool = True
    ) -> int:
        """Quita playlist_name de todas las entradas de la caché sin borrar registros."""
        target_fold = playlist_name.strip().casefold()
        if not target_fold:
            return 0

        updated = 0
        for entry in self._by_key.values():
            if isinstance(entry, dict) and self._remove_playlist_from_entry(
                entry, target_fold
            ):
                updated += 1

        if updated > 0 and persist:
            self.save()
        return updated

    def sync_kept_track(
        self,
        canonical_key: str,
        kept_video_id: str,
        kept_is_audio: bool,
        kept_audio_verified: bool,
        removed_video_ids: Collection[str] = (),
        persist: bool = True,
    ) -> int:
        """Actualiza entradas existentes hacia la pista conservada sin degradar la caché.

        Solo modifica entradas ya presentes en by_key (nunca crea registros nuevos)
        cuando la caché apuntaba a un video_id eliminado o la pista conservada
        mejora la calidad de audio almacenada.
        """
        if not kept_video_id:
            return 0

        removed_set = {vid for vid in removed_video_ids if vid}
        candidate_keys: list[str] = []
        if canonical_key and canonical_key in self._by_key:
            candidate_keys.append(canonical_key)

        for key, entry in self._by_key.items():
            if key in candidate_keys or not isinstance(entry, dict):
                continue
            if str(entry.get("video_id", "")) in removed_set:
                candidate_keys.append(key)

        kept_rank = self._audio_quality_rank(kept_is_audio, kept_audio_verified)
        updated = 0

        for key in candidate_keys:
            entry = self._by_key[key]
            cur_vid = str(entry.get("video_id", ""))
            cur_audio = bool(entry.get("is_audio", True))
            cur_verified = bool(
                entry.get("audio_verified", entry.get("source") == "ytmusic")
            )
            cur_rank = self._audio_quality_rank(cur_audio, cur_verified)

            points_to_removed = cur_vid in removed_set and cur_vid != kept_video_id
            should_update = kept_rank > cur_rank or (
                points_to_removed and kept_rank >= cur_rank
            )
            if not should_update:
                continue

            if (
                cur_vid == kept_video_id
                and cur_audio == kept_is_audio
                and cur_verified == kept_audio_verified
            ):
                continue

            entry["video_id"] = kept_video_id
            entry["is_audio"] = kept_is_audio
            entry["audio_verified"] = kept_audio_verified
            updated += 1

        if updated > 0 and persist:
            self.save()
        return updated

    def clear_playlists(self) -> None:
        """Limpia la pertenencia a listas antes de una resincronización completa."""
        for entry in self._by_key.values():
            if isinstance(entry, dict):
                entry["playlists"] = []

    def save(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "by_key": self._by_key,
            "by_isrc": self._by_isrc,
        }
        self._path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )

    def __len__(self) -> int:
        return len(self._by_key)