"""Єдина класифікація причин повтору й політика відновлення після збоїв."""

from __future__ import annotations

import re
from dataclasses import dataclass
from math import ceil
from typing import TYPE_CHECKING

from bdo_translate.api.endpoints import active_patch_snapshot_id, missing_total
from bdo_translate.errors import ApiError
from bdo_translate.model.transport import ROW_FAILURES, WAITABLE, FailureReason

if TYPE_CHECKING:
    from bdo_translate.pipeline.runner import RunGoal
    from bdo_translate.services import Services
    from bdo_translate.store.models import RunSession
    from bdo_translate.store.repo import Repo

RETRY_MODEL_REASONS = frozenset(item.value for item in ROW_FAILURES | WAITABLE)
RETRY_API_REASONS = frozenset({"network_error", "timeout", "retry_exhausted"})
QUOTA_DEFER_REASONS = frozenset({"daily_row_quota_exceeded"})
RETRY_DEFER_REASONS = (
    RETRY_MODEL_REASONS | RETRY_API_REASONS | {"missing_item"} | QUOTA_DEFER_REASONS
)
AUTO_RECOVERY_REASONS = RETRY_DEFER_REASONS - QUOTA_DEFER_REASONS
CRITICAL_STOP_REASONS = frozenset(
    {
        "model_locked",
        "missing_model",
        "provider_key_missing",
        "unknown_provider",
        "model_error",
        "model_unreachable",
    }
)
# Внутрішні коди застосунку та відомі коди API: усе інше перетворюється на `failure`,
# щоб вільний текст із повідомлень не потрапляв у діагностику й журнал.
_KNOWN_CODE_TEXT = """
active_model_locked active_proposal_exists api_feature_missing api_rejected
batch_not_found batch_row_not_found
call_not_found channel_not_allowed compare_batch_missing compare_model_limit
compare_original_missing compare_selection_invalid conflict daily_row_quota_exceeded
empty_source effort_not_supported env_key_not_allowed env_value_invalid environment_changed
failure fallback_disabled forbidden forbidden_transition generations_unsupported
insufficient_calls invalid_batch invalid_counts_query invalid_direction invalid_effort
invalid_generation invalid_goal invalid_hash invalid_item invalid_limit invalid_quality_code
invalid_request invalid_response invalid_review_id invalid_review_items invalid_row
invalid_think_choice judge_moderation layer_busy length_too_long length_too_short
markup_cosmetic_breakage markup_functional_breakage mechanical_defect
missing_alias missing_candidate missing_item missing_model missing_text moderation names_rejected
network_error no_memory_batch no_resolve_term no_rows non_translatable not_found not_json
paused proposal_not_found qa_missing qa_reject qa_review quarantine recovery_limit_reached
result_count_mismatch result_order_mismatch resume_batch_invalid resume_batch_missing
resume_batch_not_paused resume_checkpoint_mismatch resume_context_invalid resume_cursor_invalid
resume_goal_invalid resume_step_unknown retry_environment_mismatch retry_exhausted
review_reason_required row_not_found run_active save_failed session_id_missing source_equivalent
session_not_current session_not_found session_not_paused session_not_retryable session_running
stale_source timeout unauthorized unavailable unknown unknown_model unknown_patch
unknown_provider unknown_role unknown_state write_item_incomplete
"""
KNOWN_REASON_CODES = (
    frozenset(item.value for item in FailureReason)
    | RETRY_DEFER_REASONS
    | CRITICAL_STOP_REASONS
    | frozenset(_KNOWN_CODE_TEXT.split())
)


def reason_code(raw: str | None) -> str:
    """Повертає лише відомий машинний код причини, інакше нейтральне `failure`."""
    text = (raw or "").strip()
    if not text:
        return ""
    head = re.split(r"[\s·:,()\[\]]", text, maxsplit=1)[0]
    return head if head in KNOWN_REASON_CODES else "failure"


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


def session_retryable_deferred(repo: Repo, session: RunSession) -> int:
    """Рахує auto-retryable відкладені рядки, які залишила сама ця сесія."""
    batch_ids = {batch.id for batch in repo.batches_of(session.id)}
    if not batch_ids:
        return 0
    return sum(
        1
        for item in repo.deferred_for_mode(session.env, session.mode)
        if item.batch_id in batch_ids and auto_retryable_reason(item.reason)
    )


def session_auto_recovery_pending(repo: Repo, session: RunSession) -> int:
    """Чи лишила сесія що відновлювати: свої deferred або retryable збій до появи рядків."""
    if repo.has_recovery_child(session.id):
        # Батьківська сесія вже передала роботу дочірньому раунду; її історичний
        # stop_reason не має назавжди показувати auto_retry на екрані.
        return 0
    own = session_retryable_deferred(repo, session)
    if own:
        return own
    batches = repo.batches_of(session.id)
    if not batches or repo.batch_rows(batches[-1].id):
        # Після рядків пачки працює лише deferred; якщо їх немає або сесія
        # зупинилася до створення пачки, retryable stop_reason не є чергою.
        return 0
    head = reason_code(session.stop_reason)
    if head in AUTO_RECOVERY_REASONS:
        # Остання пачка впала на fetch до створення своїх рядків: deferred із цим
        # batch_id не з'явився, але наступний менший раунд усе одно потрібен.
        return 1
    return 0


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
    if session_auto_recovery_pending(services.repo(), session) == 0:
        # Сесія, що впала на нетимчасовій причині (forbidden, invalid_request,
        # StateError тощо), не деферила рядків; чужі deferred не привід крутити раунди.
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
