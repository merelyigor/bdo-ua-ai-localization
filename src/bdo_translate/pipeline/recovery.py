"""Єдина класифікація причин повтору й політика відновлення після збоїв."""

from __future__ import annotations

from dataclasses import dataclass
from math import ceil
from typing import TYPE_CHECKING

from bdo_translate.api.endpoints import active_patch_snapshot_id, missing_total
from bdo_translate.errors import ApiError
from bdo_translate.model.transport import ROW_FAILURES, WAITABLE

if TYPE_CHECKING:
    from bdo_translate.pipeline.runner import RunGoal
    from bdo_translate.services import Services
    from bdo_translate.store.models import RunSession

RETRY_MODEL_REASONS = frozenset(item.value for item in ROW_FAILURES | WAITABLE)
RETRY_API_REASONS = frozenset({"network_error", "timeout", "retry_exhausted"})
QUOTA_DEFER_REASONS = frozenset({"daily_row_quota_exceeded"})
RETRY_DEFER_REASONS = (
    RETRY_MODEL_REASONS | RETRY_API_REASONS | {"missing_item"} | QUOTA_DEFER_REASONS
)
AUTO_RECOVERY_REASONS = RETRY_DEFER_REASONS - QUOTA_DEFER_REASONS
CRITICAL_STOP_REASONS = frozenset(
    {"model_locked", "missing_model", "provider_key_missing", "unknown_provider"}
)


def retryable_reason(reason: str) -> bool:
    """Чи можна повторити рядок із цією причиною вручну або автоматично."""
    return reason in RETRY_DEFER_REASONS


def auto_retryable_reason(reason: str) -> bool:
    """Чи можна повторити рядок автоматично без квоти й ручного втручання."""
    return reason in AUTO_RECOVERY_REASONS


def critical_stop(reason: str | None) -> bool:
    """Чи є причина зупинки конфігураційною помилкою, яку не лікує повтор."""
    return bool(reason) and str(reason).startswith(tuple(CRITICAL_STOP_REASONS))


def recovery_batch_size(rows_per_batch: int, min_rows: int) -> int:
    """Зменшує пачку вдвічі, не опускаючись нижче recovery-мінімуму."""
    if rows_per_batch <= min_rows:
        return min_rows
    return max(min_rows, rows_per_batch // 2)


@dataclass(frozen=True)
class RecoveryDecision:
    """Описує один наступний автоматичний раунд відновлення."""

    round: int
    rows_per_batch: int
    batches: int
    retry_deferred: bool
    include_deferred: bool


async def remaining_for_recovery(
    services: Services,
    session: RunSession,
    goal: RunGoal,
) -> tuple[int, int]:
    """Повертає кількість auto-retryable відкладених і залишок нових рядків."""
    repo = services.repo()
    retryable_deferred = sum(
        1
        for item in repo.deferred_for_mode(session.env, session.mode)
        if auto_retryable_reason(item.reason)
    )
    if not (goal.include_deferred and goal.patch == "active" and goal.category_field is None):
        return retryable_deferred, 0
    api = services.api()
    snapshot_id = await active_patch_snapshot_id(api)
    if snapshot_id is None:
        return retryable_deferred, 0
    remaining_new = await missing_total(api, str(snapshot_id), "machine", exclude_proposed=True)
    return retryable_deferred, remaining_new or 0


async def build_recovery_decision(
    services: Services,
    session: RunSession,
    goal: RunGoal,
) -> RecoveryDecision | None:
    """Будує наступний обмежений раунд відновлення або None, коли він не потрібен."""
    if not goal.auto_recover:
        return None
    modes = services.modes()
    mode = modes.mode(goal.mode)
    allowed_include = (
        goal.include_deferred
        and mode.source == "rows"
        and mode.scope == "patch"
        and goal.patch == "active"
        and goal.category_field is None
    )
    if not goal.retry_deferred and not allowed_include:
        return None
    defaults = modes.defaults
    if goal.recovery_round >= defaults.recovery_max_rounds:
        return None
    if session.env != services.settings.bdo_env:
        return None
    stop_reason = session.stop_reason or ""
    if "daily_row_quota_exceeded" in stop_reason or critical_stop(stop_reason):
        return None
    try:
        retryable_deferred, remaining_new = await remaining_for_recovery(services, session, goal)
    except ApiError:
        return None
    if allowed_include:
        total = max(retryable_deferred, remaining_new)
        if total == 0:
            return None
        retry_deferred = False
        include_deferred = True
    else:
        if retryable_deferred == 0:
            return None
        total = retryable_deferred
        retry_deferred = True
        include_deferred = False
    rows_per_batch = recovery_batch_size(goal.rows_per_batch, defaults.recovery_min_rows)
    return RecoveryDecision(
        round=goal.recovery_round + 1,
        rows_per_batch=rows_per_batch,
        batches=max(1, ceil(total / rows_per_batch)),
        retry_deferred=retry_deferred,
        include_deferred=include_deferred,
    )
