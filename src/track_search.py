from __future__ import annotations

import html
import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from src.domain import AuthSession, PlaylistError, SearchEngine, TrackSearchResult
from src.ports import AudioVerificationGateway, TrackSearchGateway
from src.track_normalizer import (
    build_canonical_key,
    detect_special_version,
    infer_is_audio,
    is_topic_channel,
    normalize_artist,
    normalize_title,
)
from src.youtube_playlists import raise_for_youtube_http_error

_YTMUSIC_BASE_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    RuntimeError,
)


def _create_ytmusic_client(
    feature_hint: str,
) -> tuple[Any, tuple[type[BaseException], ...]]:
    """Carga ytmusicapi bajo demanda devolviendo cliente y tupla de errores recuperables."""
    try:
        from ytmusicapi import YTMusic
        from ytmusicapi.exceptions import YTMusicError
    except ImportError as exc:
        raise PlaylistError(
            f"Para usar '{feature_hint}' activa tu entorno virtual e instala "
            "la librería: 'source .venv/bin/activate && pip install ytmusicapi'."
        ) from exc
    return YTMusic(), (*_YTMUSIC_BASE_ERRORS, YTMusicError)


def score_official_candidate(
    candidate_title: str,
    candidate_channel: str,
    target_artist: str,
    target_title: str,
) -> tuple[int, bool]:
    """Puntúa resultados de search.list priorizando pistas de audio sobre videoclips."""
    score = 0
    title_low = candidate_title.casefold()
    is_audio = infer_is_audio(candidate_title, candidate_channel)

    # Preferencia fuerte por pistas oficiales de audio / canales Topic
    if is_topic_channel(candidate_channel):
        score += 100
    if "official audio" in title_low:
        score += 60
    elif "audio" in title_low and "video" not in title_low:
        score += 35

    # Penalización a videoclips, directos y covers (solo fallback si no hay audio)
    if "official music video" in title_low or "music video" in title_low:
        score -= 40
    elif "official video" in title_low:
        score -= 35
    if any(
        word in title_low
        for word in ("live", "en vivo", "directo", "cover", "karaoke", "reaction")
    ):
        score -= 50

    # Afinidad de artista y título normalizados
    norm_target_artist = normalize_artist(target_artist)
    norm_target_title = normalize_title(target_title)
    norm_cand_title = normalize_title(candidate_title)
    norm_cand_channel = normalize_artist(candidate_channel)

    if norm_target_title and norm_target_title in norm_cand_title:
        score += 30
    if norm_target_artist and (
        norm_target_artist in norm_cand_channel or norm_target_artist in norm_cand_title
    ):
        score += 25

    return score, is_audio


class OfficialYouTubeTrackSearchGateway:
    """Buscador usando YouTube Data API v3 (search.list, 100 uds/consulta)."""

    SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"

    def __init__(
        self, timeout_seconds: float = 10.0, *, audio_only: bool = False
    ) -> None:
        self._timeout = timeout_seconds
        self._audio_only = audio_only

    def search_track(
        self, session: AuthSession, artist: str, title: str
    ) -> TrackSearchResult | None:
        if not session.active:
            raise PlaylistError("La sesión no está activa.")

        query = f"{artist} {title}".strip()
        params = {
            "part": "snippet",
            "type": "video",
            "videoCategoryId": "10",
            "maxResults": "5",
            "q": query,
        }
        url = f"{self.SEARCH_URL}?{urlencode(params)}"
        request = Request(
            url,
            headers={
                "Authorization": f"Bearer {session.access_token}",
                "Accept": "application/json",
            },
            method="GET",
        )

        try:
            with urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except HTTPError as exc:
            raise_for_youtube_http_error(exc, f"Error al buscar '{artist} - {title}'")
        except (URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise PlaylistError(
                f"Error de red o formato al buscar '{artist} - {title}': {exc}"
            ) from exc

        return self._pick_best_candidate(
            payload.get("items", []), artist, title, audio_only=self._audio_only
        )

    @staticmethod
    def _pick_best_candidate(
        items: list[dict[str, Any]],
        artist: str,
        title: str,
        audio_only: bool = False,
    ) -> TrackSearchResult | None:
        best_result: TrackSearchResult | None = None
        best_score = -10_000

        for item in items:
            video_id = str(item.get("id", {}).get("videoId", "")).strip()
            if not video_id:
                continue
            snippet = item.get("snippet", {})
            cand_title = html.unescape(str(snippet.get("title", "")).strip())
            cand_channel = html.unescape(str(snippet.get("channelTitle", "")).strip())

            if audio_only and (
                not is_topic_channel(cand_channel)
                or detect_special_version(cand_title) is not None
            ):
                continue

            score, is_audio = score_official_candidate(
                cand_title, cand_channel, artist, title
            )
            if score > best_score:
                best_score = score
                best_result = TrackSearchResult(
                    video_id=video_id,
                    title=cand_title,
                    channel_title=cand_channel,
                    is_audio=is_audio,
                    source="official",
                )

        return best_result


class YTMusicTrackSearchGateway:
    """Buscador con ytmusicapi (0 unidades de cuota). Prioriza 'songs' antes que 'videos'."""

    def __init__(
        self, client: Any | None = None, *, audio_only: bool = False
    ) -> None:
        self._audio_only = audio_only
        if client is not None:
            self._client = client
            self._recoverable_errors = _YTMUSIC_BASE_ERRORS
            return
        self._client, self._recoverable_errors = _create_ytmusic_client(
            "--search-engine ytmusic"
        )

    def search_track(
        self, session: AuthSession, artist: str, title: str
    ) -> TrackSearchResult | None:
        query = f"{artist} {title}".strip()

        # 1. Prioridad absoluta: pistas de audio oficiales (songs)
        audio_match = self._search_with_filter(
            query,
            "songs",
            is_audio=True,
            target_artist=artist,
            target_title=title,
        )
        if audio_match is not None or self._audio_only:
            return audio_match

        # 2. Fallback: videoclip si no existe pista de audio
        return self._search_with_filter(
            query,
            "videos",
            is_audio=False,
            target_artist=artist,
            target_title=title,
        )

    def _search_with_filter(
        self,
        query: str,
        search_filter: str,
        is_audio: bool,
        target_artist: str,
        target_title: str,
    ) -> TrackSearchResult | None:
        try:
            results = self._client.search(query, filter=search_filter, limit=5)
        except self._recoverable_errors as exc:
            raise PlaylistError(
                f"Error en búsqueda ytmusicapi para '{query}': {exc}"
            ) from exc

        target_key = build_canonical_key(target_artist, target_title)
        norm_target_artist = normalize_artist(target_artist)
        artist_match: TrackSearchResult | None = None
        fallback: TrackSearchResult | None = None

        for item in results or []:
            video_id = str(item.get("videoId") or "").strip()
            if not video_id:
                continue

            found_title = str(item.get("title") or "").strip()
            artists_list = item.get("artists") or []
            artist_names = ", ".join(
                str(a.get("name", "")).strip()
                for a in artists_list
                if isinstance(a, dict) and a.get("name")
            )

            if self._audio_only and detect_special_version(found_title) is not None:
                continue

            candidate = TrackSearchResult(
                video_id=video_id,
                title=found_title,
                channel_title=artist_names,
                is_audio=is_audio,
                source="ytmusic",
            )

            if fallback is None:
                fallback = candidate

            if (
                target_key
                and build_canonical_key(artist_names, found_title) == target_key
            ):
                return candidate

            if (
                artist_match is None
                and norm_target_artist
                and norm_target_artist in normalize_artist(artist_names)
            ):
                artist_match = candidate

        return artist_match or fallback


class YTMusicAudioVerifier:
    """Verifica si un video_id es pista de audio oficial (ATV) usando ytmusicapi."""

    _AUDIO_VIDEO_TYPE = "MUSIC_VIDEO_TYPE_ATV"

    def __init__(self, client: Any | None = None) -> None:
        if client is not None:
            self._client = client
            self._recoverable_errors = _YTMUSIC_BASE_ERRORS
            return
        self._client, self._recoverable_errors = _create_ytmusic_client(
            "--verify-audio"
        )

    def verify_is_audio(self, video_id: str) -> bool | None:
        try:
            song_data = self._client.get_song(video_id)
        except self._recoverable_errors:
            return None

        if not isinstance(song_data, dict):
            return None

        video_details = song_data.get("videoDetails")
        if not isinstance(video_details, dict):
            return None

        music_video_type = str(video_details.get("musicVideoType", "")).strip()
        if not music_video_type:
            return None

        return music_video_type == self._AUDIO_VIDEO_TYPE


def build_search_gateway(
    engine: SearchEngine, *, audio_only: bool = False
) -> TrackSearchGateway:
    if engine == SearchEngine.YTMUSIC:
        return YTMusicTrackSearchGateway(audio_only=audio_only)
    return OfficialYouTubeTrackSearchGateway(audio_only=audio_only)


def build_audio_verifier() -> AudioVerificationGateway:
    return YTMusicAudioVerifier()