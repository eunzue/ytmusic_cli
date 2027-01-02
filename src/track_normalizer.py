from __future__ import annotations

import re
import unicodedata

_EDITION_KEYWORDS = (
    "official",
    "oficial",
    "audio",
    "video",
    "videoclip",
    "lyric",
    "lyrics",
    "remaster",
    "remastered",
    "live",
    "directo",
    "en vivo",
    "acoustic",
    "acustico",
    "unplugged",
    "radio edit",
    "single version",
    "album version",
    "soundtrack",
    "ost",
    "explicit",
    "clean",
    "bonus track",
    "bonus",
    "deluxe",
    "anniversary",
    "demo",
    "session",
    "mono",
    "stereo",
    "edit",
    "version",
    "feat",
    "ft",
    "hd",
    "4k",
    "hq",
)

_SPECIAL_VERSION_KEYWORDS = (
    "live",
    "directo",
    "en vivo",
    "acoustic",
    "acustico",
    "unplugged",
    "cover",
    "remix",
    "karaoke",
    "instrumental",
    "session",
)

_EDITION_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in _EDITION_KEYWORDS) + r"|\d{4})\b",
    flags=re.IGNORECASE,
)
_SPECIAL_VERSION_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in _SPECIAL_VERSION_KEYWORDS) + r")\b",
    flags=re.IGNORECASE,
)
_BRACKET_BLOCK_RE = re.compile(r"[\(\[\{]([^)\]\}]*)[\)\]\}]")
_NON_ALNUM_RE = re.compile(r"(?:[^\w\s]|_)+")
_JAPANESE_VOICING_MARKS = ("\u3099", "\u309a")
_MULTISPACE_RE = re.compile(r"\s+")
_INVALID_FILENAME_RE = re.compile(r'[\\/:*?"<>|]+')


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(
        ch
        for ch in decomposed
        if not unicodedata.combining(ch) or ch in _JAPANESE_VOICING_MARKS
    )
    return unicodedata.normalize("NFKC", stripped)


def _clean_tokens(text: str) -> str:
    normalized = strip_accents(text).casefold()
    alnum = _NON_ALNUM_RE.sub(" ", normalized)
    return _MULTISPACE_RE.sub(" ", alnum).strip()


def _strip_artist_channel_noise(artist: str) -> str:
    raw = artist.strip()
    if ";" in raw:
        raw = raw.split(";", 1)[0]
    elif "," in raw:
        raw = raw.split(",", 1)[0]

    raw = re.sub(r"\s*-\s*topic$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"vevo$", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"\bofficial\b", "", raw, flags=re.IGNORECASE)
    return _MULTISPACE_RE.sub(" ", raw).strip()


def _strip_title_edition_noise(title: str) -> str:
    cleaned = title.strip()

    def _replace_bracket(match: re.Match[str]) -> str:
        inner = strip_accents(match.group(1))
        if _EDITION_PATTERN.search(inner):
            return " "
        return match.group(0)

    cleaned = _BRACKET_BLOCK_RE.sub(_replace_bracket, cleaned)

    # Elimina sufijos tras guion cuando describen edición/versión (ej. "Dig - Remastered 2020")
    if " - " in cleaned:
        left, right = cleaned.split(" - ", 1)
        if _EDITION_PATTERN.search(strip_accents(right)):
            cleaned = left

    return _MULTISPACE_RE.sub(" ", cleaned).strip()


def normalize_artist(artist: str) -> str:
    return _clean_tokens(_strip_artist_channel_noise(artist))


def normalize_title(title: str) -> str:
    cleaned = _strip_title_edition_noise(strip_accents(title))
    # Elimina colaboraciones fuera de paréntesis (ej. "Song feat. Artist")
    cleaned = re.sub(r"\s+(?:feat\.?|ft\.?)\s+.*$", "", cleaned, flags=re.IGNORECASE)
    return _clean_tokens(cleaned)


def clean_search_artist(artist: str) -> str:
    """Limpia sufijos de canal ('- Topic', 'VEVO', 'Official') conservando formato legible."""
    return _strip_artist_channel_noise(artist)


def clean_search_title(title: str) -> str:
    """Limpia etiquetas de edición/vídeo conservando mayúsculas y acentos para buscar."""
    return _strip_title_edition_noise(title)


def detect_special_version(title: str) -> str | None:
    """Devuelve la palabra clave de versión no de estudio (live, acoustic, remix...) o None."""
    normalized = strip_accents(title).strip()
    if not normalized:
        return None
    match = _SPECIAL_VERSION_PATTERN.search(normalized)
    return match.group(0).casefold() if match is not None else None


def build_canonical_key(artist: str, title: str) -> str:
    norm_artist = normalize_artist(artist)
    norm_title = normalize_title(title)
    if norm_artist and norm_title.startswith(f"{norm_artist} "):
        norm_title = norm_title[len(norm_artist) :].strip()
    return f"{norm_artist}|{norm_title}"


def extract_artist_and_title_from_youtube(
    video_title: str, channel_title: str
) -> tuple[str, str]:
    clean_channel = channel_title.strip()
    clean_title = video_title.strip()

    if clean_channel.casefold().endswith(" - topic"):
        artist = clean_channel[:-8].strip()
        return artist, clean_title

    if " - " in clean_title:
        artist_part, title_part = clean_title.split(" - ", 1)
        return artist_part.strip(), title_part.strip()

    return clean_channel, clean_title


def extract_search_query_parts(
    video_title: str, channel_title: str
) -> tuple[str, str]:
    """Extrae (artista, título) limpios desde un elemento de YouTube para lanzar búsquedas."""
    raw_artist, raw_title = extract_artist_and_title_from_youtube(
        video_title, channel_title
    )
    return clean_search_artist(raw_artist), clean_search_title(raw_title)


def build_youtube_canonical_key(video_title: str, channel_title: str) -> str:
    artist, title = extract_artist_and_title_from_youtube(video_title, channel_title)
    return build_canonical_key(artist, title)


def sanitize_filename(name: str) -> str:
    sanitized = _INVALID_FILENAME_RE.sub("_", name.strip())
    return sanitized.rstrip(". ") or "playlist"


def is_topic_channel(channel_title: str) -> bool:
    """Devuelve True si el canal es un Art Track oficial generado por YouTube ('- Topic')."""
    return channel_title.strip().casefold().endswith(" - topic")


def infer_is_audio(title: str, channel_title: str) -> bool:
    """Clasifica por heurística si un elemento es audio oficial o videoclip."""
    if is_topic_channel(channel_title):
        return True

    title_low = title.casefold()
    return "official audio" in title_low or (
        "audio" in title_low and "video" not in title_low
    )