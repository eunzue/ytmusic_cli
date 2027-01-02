from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from enum import Enum

from src.domain import (
    AuthSession,
    PlaylistError,
    PlaylistItem,
    QuotaExceededError,
    SearchEngine,
    StepStatus,
    TrackSearchResult,
)
from src.playlist_mutations import delete_playlist_item_with_cache
from src.playlist_stats import classify_playlist_item
from src.ports import ExecutionObserver, PlaylistGateway, TrackSearchGateway
from src.track_cache import CachedTrack, TrackCacheRepository
from src.track_normalizer import (
    build_canonical_key,
    build_youtube_canonical_key,
    clean_search_artist,
    clean_search_title,
    detect_special_version,
    extract_search_query_parts,
    is_topic_channel,
)

_UPGRADE_ITEM_QUOTA_COST = 100  # 50 (insert) + 50 (delete)
_OFFICIAL_SEARCH_QUOTA_COST = 100
_DAILY_QUOTA_LIMIT = 10_000
_RECOMMENDED_DAILY_LIMIT = 95


class UpgradeSkipReason(str, Enum):
    ALREADY_HAS_AUDIO = "already_has_audio"
    SPECIAL_VERSION = "special_version"
    NO_SAFE_MATCH = "no_safe_match"
    SEARCH_ERROR = "search_error"


@dataclass(frozen=True)
class AudioReplacement:
    video_id: str
    title: str
    artist: str
    source: str


@dataclass(frozen=True)
class UpgradeCandidate:
    item: PlaylistItem
    replacement: AudioReplacement
    query_artist: str
    query_title: str
    item_verified: bool


@dataclass(frozen=True)
class SkippedUpgradeItem:
    item: PlaylistItem
    reason: UpgradeSkipReason
    detail: str


@dataclass(frozen=True)
class UpgradePlan:
    playlist_id: str
    playlist_title: str
    search_engine: SearchEngine
    total_items: int
    total_videoclips: int
    verified_videoclips: int
    heuristic_videoclips: int
    upgrades: tuple[UpgradeCandidate, ...]
    skipped: tuple[SkippedUpgradeItem, ...]
    external_searches: int = 0
    cache_hits: int = 0
    limit: int | None = None
    remaining_unscanned: int = 0

    @property
    def estimated_apply_quota_cost(self) -> int:
        return len(self.upgrades) * _UPGRADE_ITEM_QUOTA_COST

    @property
    def search_quota_spent(self) -> int:
        if self.search_engine == SearchEngine.OFFICIAL:
            return self.external_searches * _OFFICIAL_SEARCH_QUOTA_COST
        return 0

    @property
    def fits_daily_quota(self) -> bool:
        return self.estimated_apply_quota_cost <= _DAILY_QUOTA_LIMIT


@dataclass(frozen=True)
class PartialUpgrade:
    candidate: UpgradeCandidate
    reason: str


@dataclass(frozen=True)
class UpgradeFailure:
    candidate: UpgradeCandidate
    reason: str


@dataclass(frozen=True)
class UpgradeResult:
    plan: UpgradePlan
    applied: bool
    upgraded_count: int
    partial_upgrades: tuple[PartialUpgrade, ...]
    failed: tuple[UpgradeFailure, ...]
    quota_exceeded: bool
    skipped_after_quota: int
    cache_updated_count: int = 0


def _resolve_search_terms(
    item: PlaylistItem, cached: CachedTrack | None
) -> tuple[str, str]:
    if cached is not None:
        cached_artist = clean_search_artist(cached.artist)
        cached_title = clean_search_title(cached.title)
        if cached_artist and cached_title:
            return cached_artist, cached_title
    return extract_search_query_parts(item.title, item.channel_title)


def _search_result_canonical_key(result: TrackSearchResult) -> str:
    if result.source == "ytmusic":
        return build_canonical_key(result.channel_title, result.title)
    return build_youtube_canonical_key(result.title, result.channel_title)


def _is_confirmed_official_audio(result: TrackSearchResult) -> bool:
    if not result.is_audio:
        return False
    if result.source == "ytmusic":
        return True
    return is_topic_channel(result.channel_title)


def _find_cached_audio_replacement(
    item: PlaylistItem,
    cached: CachedTrack | None,
    blocked_video_ids: set[str],
) -> tuple[AudioReplacement | None, SkippedUpgradeItem | None]:
    if cached is None or not cached.is_audio or not cached.audio_verified:
        return None, None
    if not cached.video_id or cached.video_id == item.video_id:
        return None, None
    if detect_special_version(cached.title) is not None:
        return None, None

    if cached.video_id in blocked_video_ids:
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.ALREADY_HAS_AUDIO,
            detail=(
                f"La pista de audio oficial ({cached.video_id}) ya está en la lista; "
                "usa remove-duplicates."
            ),
        )

    return (
        AudioReplacement(
            video_id=cached.video_id,
            title=cached.title or item.title,
            artist=clean_search_artist(cached.artist),
            source="cache",
        ),
        None,
    )


def _validate_search_replacement(
    item: PlaylistItem,
    expected_key: str,
    result: TrackSearchResult | None,
    blocked_video_ids: set[str],
) -> tuple[AudioReplacement | None, SkippedUpgradeItem | None]:
    if result is None:
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.NO_SAFE_MATCH,
            detail="No se encontró pista de audio oficial.",
        )

    if not _is_confirmed_official_audio(result):
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.NO_SAFE_MATCH,
            detail="El resultado encontrado no es pista de audio oficial confirmada.",
        )

    special_kw = detect_special_version(result.title)
    if special_kw is not None:
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.NO_SAFE_MATCH,
            detail=f"El candidato de audio es versión especial ('{special_kw}').",
        )

    if result.video_id == item.video_id:
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.NO_SAFE_MATCH,
            detail="La búsqueda devolvió el mismo videoId actual.",
        )

    if result.video_id in blocked_video_ids:
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.ALREADY_HAS_AUDIO,
            detail=(
                f"El audio oficial ({result.video_id}) ya está presente en la lista; "
                "usa remove-duplicates."
            ),
        )

    candidate_key = _search_result_canonical_key(result)
    if candidate_key != expected_key:
        return None, SkippedUpgradeItem(
            item=item,
            reason=UpgradeSkipReason.NO_SAFE_MATCH,
            detail=(
                f"Clave canónica distinta (esperado '{expected_key}', "
                f"encontrado '{candidate_key}': {result.channel_title} - {result.title})."
            ),
        )

    return (
        AudioReplacement(
            video_id=result.video_id,
            title=result.title,
            artist=clean_search_artist(result.channel_title),
            source=result.source,
        ),
        None,
    )


def build_upgrade_plan(
    session: AuthSession,
    playlist_id: str,
    playlist_title: str,
    items: Sequence[PlaylistItem],
    cache: TrackCacheRepository,
    search_gateway: TrackSearchGateway,
    search_engine: SearchEngine = SearchEngine.YTMUSIC,
    limit: int | None = None,
    observer: ExecutionObserver | None = None,
) -> UpgradePlan:
    """Identifica videoclips candidatos y busca reemplazos de audio oficial seguros."""
    if limit is not None and limit <= 0:
        raise PlaylistError("El valor de --limit debe ser un entero mayor que 0.")

    playlist_video_ids = {item.video_id for item in items if item.video_id}
    audio_canonical_keys: set[str] = set()
    videoclips: list[tuple[PlaylistItem, bool]] = []

    for item in items:
        is_audio, is_verified = classify_playlist_item(item, cache)
        if is_audio:
            if item.canonical_key:
                audio_canonical_keys.add(item.canonical_key)
        else:
            videoclips.append((item, is_verified))

    verified_videoclips = sum(1 for _, verified in videoclips if verified)
    heuristic_videoclips = len(videoclips) - verified_videoclips

    if observer is not None and videoclips:
        observer.record(
            "SCAN",
            f"Detectados {len(videoclips)} videoclips en '{playlist_title}' "
            f"({verified_videoclips} verificados, {heuristic_videoclips} heurísticos). "
            "Buscando audio oficial...",
        )

    upgrades: list[UpgradeCandidate] = []
    skipped: list[SkippedUpgradeItem] = []
    planned_video_ids: set[str] = set()
    planned_keys: set[str] = set()
    external_searches = 0
    cache_hits = 0
    remaining_unscanned = 0

    for idx, (item, is_verified) in enumerate(videoclips):
        if limit is not None and len(upgrades) >= limit:
            remaining_unscanned = len(videoclips) - idx
            break

        if item.canonical_key and item.canonical_key in (
            audio_canonical_keys | planned_keys
        ):
            skipped.append(
                SkippedUpgradeItem(
                    item=item,
                    reason=UpgradeSkipReason.ALREADY_HAS_AUDIO,
                    detail=(
                        "Ya existe (o está planificada) una pista de audio de este tema "
                        "en la lista; usa remove-duplicates."
                    ),
                )
            )
            continue

        special_kw = detect_special_version(item.title)
        if special_kw is not None:
            skipped.append(
                SkippedUpgradeItem(
                    item=item,
                    reason=UpgradeSkipReason.SPECIAL_VERSION,
                    detail=f"Versión especial ('{special_kw}'); se conserva sin cambios.",
                )
            )
            continue

        cached = cache.get(item.canonical_key) if item.canonical_key else None
        query_artist, query_title = _resolve_search_terms(item, cached)
        expected_key = item.canonical_key or build_canonical_key(
            query_artist, query_title
        )
        if not expected_key or not query_title:
            skipped.append(
                SkippedUpgradeItem(
                    item=item,
                    reason=UpgradeSkipReason.NO_SAFE_MATCH,
                    detail="Metadatos insuficientes para buscar un reemplazo seguro.",
                )
            )
            continue

        blocked_ids = playlist_video_ids | planned_video_ids
        replacement, skip_item = _find_cached_audio_replacement(
            item, cached, blocked_ids
        )
        if skip_item is not None:
            skipped.append(skip_item)
            continue

        if replacement is not None:
            cache_hits += 1
        else:
            external_searches += 1
            try:
                search_result = search_gateway.search_track(
                    session, query_artist, query_title
                )
            except QuotaExceededError:
                raise
            except PlaylistError as exc:
                skipped.append(
                    SkippedUpgradeItem(
                        item=item,
                        reason=UpgradeSkipReason.SEARCH_ERROR,
                        detail=str(exc),
                    )
                )
                continue

            replacement, skip_item = _validate_search_replacement(
                item=item,
                expected_key=expected_key,
                result=search_result,
                blocked_video_ids=blocked_ids,
            )
            if skip_item is not None or replacement is None:
                if skip_item is not None:
                    skipped.append(skip_item)
                continue

        upgrades.append(
            UpgradeCandidate(
                item=item,
                replacement=replacement,
                query_artist=query_artist,
                query_title=query_title,
                item_verified=is_verified,
            )
        )
        planned_video_ids.add(replacement.video_id)
        planned_keys.add(expected_key)

    return UpgradePlan(
        playlist_id=playlist_id,
        playlist_title=playlist_title,
        search_engine=search_engine,
        total_items=len(items),
        total_videoclips=len(videoclips),
        verified_videoclips=verified_videoclips,
        heuristic_videoclips=heuristic_videoclips,
        upgrades=tuple(upgrades),
        skipped=tuple(skipped),
        external_searches=external_searches,
        cache_hits=cache_hits,
        limit=limit,
        remaining_unscanned=remaining_unscanned,
    )


def _update_cache_after_upgrade(
    cache: TrackCacheRepository,
    candidate: UpgradeCandidate,
    playlist_title: str,
) -> bool:
    canonical_key = candidate.item.canonical_key or build_canonical_key(
        candidate.query_artist, candidate.query_title
    )
    if not canonical_key:
        return False

    replacement = candidate.replacement
    cache.put(
        canonical_key=canonical_key,
        video_id=replacement.video_id,
        title=replacement.title or candidate.query_title,
        artist=replacement.artist or candidate.query_artist,
        is_audio=True,
        source=replacement.source,
        playlist_name=playlist_title,
        persist=False,
        audio_verified=True,
    )
    return True


def execute_upgrade_plan(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    plan: UpgradePlan,
    apply: bool = False,
    cache: TrackCacheRepository | None = None,
    observer: ExecutionObserver | None = None,
    delay_seconds: float = 0.2,
) -> UpgradeResult:
    """Aplica el plan en orden estricto insertar -> borrar conservando la posición."""
    if not apply or not plan.upgrades:
        return UpgradeResult(
            plan=plan,
            applied=apply,
            upgraded_count=0,
            partial_upgrades=(),
            failed=(),
            quota_exceeded=False,
            skipped_after_quota=0,
            cache_updated_count=0,
        )

    upgraded_count = 0
    partial_upgrades: list[PartialUpgrade] = []
    failed: list[UpgradeFailure] = []
    quota_exceeded = False
    skipped_after_quota = 0
    cache_updated_count = 0
    position_offset = 0
    total = len(plan.upgrades)

    try:
        for idx, candidate in enumerate(plan.upgrades):
            item = candidate.item
            replacement = candidate.replacement

            if not item.playlist_item_id.strip():
                failed.append(
                    UpgradeFailure(
                        candidate=candidate,
                        reason="Falta playlist_item_id; no se puede sustituir el elemento.",
                    )
                )
                continue

            insert_position = (
                item.position + position_offset if item.position is not None else None
            )

            # 1. Insertar primero el audio oficial para no perder nunca la canción
            try:
                playlist_gateway.add_track_to_playlist(
                    session=session,
                    playlist_id=plan.playlist_id,
                    video_id=replacement.video_id,
                    position=insert_position,
                )
            except QuotaExceededError:
                quota_exceeded = True
                skipped_after_quota = total - idx
                break
            except PlaylistError as exc:
                failed.append(UpgradeFailure(candidate=candidate, reason=str(exc)))
                continue

            if delay_seconds > 0:
                time.sleep(delay_seconds)

            # 2. Borrar el videoclip antiguo tras confirmar la inserción
            try:
                delete_playlist_item_with_cache(
                    session=session,
                    playlist_gateway=playlist_gateway,
                    item=item,
                    playlist_title=plan.playlist_title,
                    cache=cache,
                    remove_from_playlist_cache=False,
                    auto_save=False,
                )
                upgraded_count += 1
                if observer is not None:
                    observer.record(
                        "UPGRADE",
                        f"[{idx + 1}/{total}] {item.title} -> "
                        f"{replacement.artist or candidate.query_artist} - "
                        f"{replacement.title} ({replacement.video_id})",
                    )
            except QuotaExceededError as exc:
                position_offset += 1
                partial_upgrades.append(
                    PartialUpgrade(candidate=candidate, reason=str(exc))
                )
                if cache is not None and _update_cache_after_upgrade(
                    cache, candidate, plan.playlist_title
                ):
                    cache_updated_count += 1
                quota_exceeded = True
                skipped_after_quota = total - idx - 1
                break
            except PlaylistError as exc:
                position_offset += 1
                partial_upgrades.append(
                    PartialUpgrade(candidate=candidate, reason=str(exc))
                )
                if observer is not None:
                    observer.record(
                        "UPGRADE",
                        f"[{idx + 1}/{total}] Sustitución parcial en '{item.title}': "
                        f"audio insertado pero falló el borrado ({exc}).",
                        status=StepStatus.ERROR,
                    )
                if cache is not None and _update_cache_after_upgrade(
                    cache, candidate, plan.playlist_title
                ):
                    cache_updated_count += 1
                continue

            if cache is not None and _update_cache_after_upgrade(
                cache, candidate, plan.playlist_title
            ):
                cache_updated_count += 1

            if delay_seconds > 0 and idx + 1 < total:
                time.sleep(delay_seconds)
    finally:
        if cache is not None and cache_updated_count > 0:
            cache.save()

    return UpgradeResult(
        plan=plan,
        applied=True,
        upgraded_count=upgraded_count,
        partial_upgrades=tuple(partial_upgrades),
        failed=tuple(failed),
        quota_exceeded=quota_exceeded,
        skipped_after_quota=skipped_after_quota,
        cache_updated_count=cache_updated_count,
    )


def _format_source_item(item: PlaylistItem) -> str:
    channel = item.channel_title or "Canal desconocido"
    pos_prefix = f"#{item.position + 1} " if item.position is not None else ""
    return f"{pos_prefix}{item.title} [{channel}] (videoId: {item.video_id})"


def _format_replacement(replacement: AudioReplacement) -> str:
    artist = replacement.artist or "Artista"
    return (
        f"{artist} - {replacement.title} "
        f"(videoId: {replacement.video_id}, origen: {replacement.source})"
    )


def format_upgrade_result(result: UpgradeResult) -> str:
    """Formatea el informe de simulación o ejecución para consola."""
    plan = result.plan
    mode_label = "EJECUCIÓN (--apply)" if result.applied else "SIMULACIÓN (--dry-run)"
    budget_note = (
        "cabe en una sola ejecución diaria"
        if plan.fits_daily_quota
        else f"EXCEDE el límite diario; recomienda usar --limit {_RECOMMENDED_DAILY_LIMIT}"
    )

    lines = [
        f"=== Actualización a audio oficial de '{plan.playlist_title}' ({mode_label}) ===",
        f"Motor de búsqueda  : {plan.search_engine.value}",
        f"Total de canciones : {plan.total_items}",
        (
            f"Videoclips detect. : {plan.total_videoclips} "
            f"({plan.verified_videoclips} verificados, "
            f"{plan.heuristic_videoclips} heurísticos)"
        ),
        (
            f"Sustituciones plan.: {len(plan.upgrades)} "
            f"(caché: {plan.cache_hits}, búsquedas: {plan.external_searches})"
        ),
        f"Omitidos / sin seg.: {len(plan.skipped)}",
        (
            f"Cuota estimada     : {plan.estimated_apply_quota_cost} / "
            f"{_DAILY_QUOTA_LIMIT} uds ({budget_note})"
        ),
    ]

    if plan.search_quota_spent > 0:
        lines.append(
            f"Cuota de búsqueda  : {plan.search_quota_spent} uds (API oficial)"
        )
    if plan.limit is not None and plan.remaining_unscanned > 0:
        lines.append(
            f"Límite aplicado    : --limit {plan.limit} "
            f"({plan.remaining_unscanned} videoclips pendientes sin evaluar)"
        )
    if plan.heuristic_videoclips > 0:
        lines.append(
            "Aviso              : hay videoclips detectados solo por heurística; "
            "puedes ejecutar 'sync-cache --verify-audio' para mayor precisión."
        )

    if plan.upgrades:
        lines.append("")
        lines.append("Sustituciones propuestas:")
        for candidate in plan.upgrades:
            tag = "VERIFICADO" if candidate.item_verified else "HEURÍSTICO"
            lines.append(f"  [{tag}] {_format_source_item(candidate.item)}")
            lines.append(
                f"          -> {_format_replacement(candidate.replacement)}"
            )

    if plan.skipped:
        lines.append("")
        lines.append("Omitidos:")
        for skipped in plan.skipped:
            lines.append(
                f"  [OMITIR] {_format_source_item(skipped.item)} -> {skipped.detail}"
            )

    if not plan.upgrades:
        lines.append("")
        lines.append("No hay sustituciones seguras que aplicar en esta lista.")
        return "\n".join(lines)

    lines.append("")
    if not result.applied:
        lines.append(
            "Simulación completada sin cambios. "
            "Ejecuta de nuevo añadiendo --apply para sustituir estos elementos."
        )
        return "\n".join(lines)

    lines.append(f"Sustituidas con éxito : {result.upgraded_count}")
    if result.partial_upgrades:
        lines.append(
            f"Sustituciones parciales: {len(result.partial_upgrades)} "
            "(audio insertado, pero falló el borrado; ejecuta 'remove-duplicates' "
            "para limpiar el videoclip sobrante)"
        )
        for partial in result.partial_upgrades:
            lines.append(
                f"  - {_format_source_item(partial.candidate.item)} -> {partial.reason}"
            )
    if result.failed:
        lines.append(f"Errores al insertar   : {len(result.failed)}")
        for failure in result.failed:
            lines.append(
                f"  - {_format_source_item(failure.candidate.item)} -> {failure.reason}"
            )
    if result.quota_exceeded:
        lines.append(
            f"Cuota diaria agotada: quedaron {result.skipped_after_quota} "
            "sustituciones pendientes."
        )

    return "\n".join(lines)