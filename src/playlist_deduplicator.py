from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from src.domain import (
    AuthSession,
    PlaylistError,
    PlaylistItem,
    QuotaExceededError,
)
from src.playlist_mutations import delete_playlist_item_with_cache
from src.playlist_stats import classify_playlist_item
from src.ports import PlaylistGateway
from src.track_cache import TrackCacheRepository
from src.track_normalizer import is_topic_channel

_DELETE_ITEM_QUOTA_COST = 50


@dataclass(frozen=True)
class DuplicateGroupPlan:
    key: str
    keep: PlaylistItem
    remove: tuple[PlaylistItem, ...]


@dataclass(frozen=True)
class DeduplicationPlan:
    playlist_title: str
    total_items: int
    exact_only: bool
    groups: tuple[DuplicateGroupPlan, ...]

    @property
    def items_to_remove(self) -> tuple[PlaylistItem, ...]:
        return tuple(item for group in self.groups for item in group.remove)

    @property
    def estimated_quota_cost(self) -> int:
        return len(self.items_to_remove) * _DELETE_ITEM_QUOTA_COST


@dataclass(frozen=True)
class DeletionFailure:
    item: PlaylistItem
    reason: str


@dataclass(frozen=True)
class DeduplicationResult:
    plan: DeduplicationPlan
    applied: bool
    deleted_count: int
    failed: tuple[DeletionFailure, ...]
    quota_exceeded: bool
    skipped_after_quota: int
    cache_updated_count: int = 0


def _keep_priority(
    item: PlaylistItem, cache: TrackCacheRepository
) -> tuple[bool, bool, bool]:
    """Prioridad de conservación: - Topic > audio verificado > audio heurístico > vídeo."""
    is_topic = is_topic_channel(item.channel_title)
    is_audio, is_verified = classify_playlist_item(item, cache)
    return (is_topic, is_audio and is_verified, is_audio)


def build_deduplication_plan(
    playlist_title: str,
    items: Sequence[PlaylistItem],
    cache: TrackCacheRepository,
    exact_only: bool = False,
) -> DeduplicationPlan:
    """Construye el plan puro de conservación y borrado sin realizar llamadas externas."""
    grouped: dict[str, list[PlaylistItem]] = defaultdict(list)

    for item in items:
        key = item.video_id if exact_only else (item.canonical_key or item.video_id)
        grouped[key].append(item)

    groups: list[DuplicateGroupPlan] = []
    for key, entries in grouped.items():
        if len(entries) < 2:
            continue

        keep_idx = max(
            range(len(entries)),
            key=lambda idx: _keep_priority(entries[idx], cache),
        )
        to_remove = tuple(
            entry for idx, entry in enumerate(entries) if idx != keep_idx
        )
        groups.append(
            DuplicateGroupPlan(key=key, keep=entries[keep_idx], remove=to_remove)
        )

    return DeduplicationPlan(
        playlist_title=playlist_title,
        total_items=len(items),
        exact_only=exact_only,
        groups=tuple(groups),
    )


def execute_deduplication_plan(
    session: AuthSession,
    playlist_gateway: PlaylistGateway,
    plan: DeduplicationPlan,
    apply: bool = False,
    cache: TrackCacheRepository | None = None,
) -> DeduplicationResult:
    """Ejecuta el plan contra la API solo si apply=True; en caso contrario simula."""
    to_remove = plan.items_to_remove
    if not apply or not to_remove:
        return DeduplicationResult(
            plan=plan,
            applied=apply,
            deleted_count=0,
            failed=(),
            quota_exceeded=False,
            skipped_after_quota=0,
            cache_updated_count=0,
        )

    deleted_count = 0
    failed: list[DeletionFailure] = []
    quota_exceeded = False
    skipped_after_quota = 0
    cache_updated_count = 0
    processed = 0
    total_to_remove = len(to_remove)

    try:
        for group in plan.groups:
            removed_video_ids: set[str] = set()
            try:
                for item in group.remove:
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
                        deleted_count += 1
                        removed_video_ids.add(item.video_id)
                    except QuotaExceededError:
                        quota_exceeded = True
                        skipped_after_quota = total_to_remove - processed
                        break
                    except PlaylistError as exc:
                        failed.append(DeletionFailure(item=item, reason=str(exc)))
                    processed += 1
            finally:
                if cache is not None and removed_video_ids:
                    is_audio, is_verified = classify_playlist_item(group.keep, cache)
                    cache_updated_count += cache.sync_kept_track(
                        canonical_key=group.keep.canonical_key,
                        kept_video_id=group.keep.video_id,
                        kept_is_audio=is_audio,
                        kept_audio_verified=is_verified,
                        removed_video_ids=removed_video_ids,
                        persist=False,
                    )

            if quota_exceeded:
                break
    finally:
        if cache is not None and cache_updated_count > 0:
            cache.save()

    return DeduplicationResult(
        plan=plan,
        applied=True,
        deleted_count=deleted_count,
        failed=tuple(failed),
        quota_exceeded=quota_exceeded,
        skipped_after_quota=skipped_after_quota,
        cache_updated_count=cache_updated_count,
    )


def _format_item_summary(item: PlaylistItem) -> str:
    channel = item.channel_title or "Canal desconocido"
    return f"{item.title} [{channel}] (videoId: {item.video_id})"


def format_deduplication_result(result: DeduplicationResult) -> str:
    """Formatea el resultado de la simulación o ejecución para consola."""
    plan = result.plan
    mode_label = "EJECUCIÓN (--apply)" if result.applied else "SIMULACIÓN (--dry-run)"
    scope_label = "solo videoId exacto" if plan.exact_only else "clave canónica"

    lines = [
        f"=== Limpieza de duplicados de '{plan.playlist_title}' ({mode_label}) ===",
        f"Modo de detección  : {scope_label}",
        f"Total de canciones : {plan.total_items}",
        f"Grupos duplicados  : {len(plan.groups)}",
        (
            f"A eliminar         : {len(plan.items_to_remove)} elementos "
            f"(cuota estimada: {plan.estimated_quota_cost} uds)"
        ),
    ]

    if not plan.groups:
        lines.append("")
        lines.append("No se encontraron duplicados en esta lista.")
        return "\n".join(lines)

    lines.append("")
    for group in plan.groups:
        lines.append(f"  [CONSERVAR] {_format_item_summary(group.keep)}")
        for item in group.remove:
            lines.append(f"  [ELIMINAR ] {_format_item_summary(item)}")
        lines.append("")

    if not result.applied:
        lines.append(
            "Simulación completada sin cambios. "
            "Ejecuta de nuevo añadiendo --apply para borrar estos elementos."
        )
        return "\n".join(lines)

    lines.append(f"Eliminados con éxito : {result.deleted_count}")
    if result.failed:
        lines.append(f"Errores al eliminar  : {len(result.failed)}")
        for failure in result.failed:
            lines.append(
                f"  - {_format_item_summary(failure.item)} -> {failure.reason}"
            )
    if result.quota_exceeded:
        lines.append(
            f"Cuota diaria agotada: quedaron {result.skipped_after_quota} "
            "elementos pendientes por eliminar."
        )

    return "\n".join(lines)