"""Збирає структурований підсумок однієї сесії без текстів рядків і хешів."""

from __future__ import annotations

import json
from typing import Any

from bdo_translate.pipeline.recovery import (
    RETRY_DEFER_REASONS,
    auto_retryable_reason,
    critical_stop,
    reason_code,
    recovery_batch_size,
    session_auto_recovery_pending,
)
from bdo_translate.pipeline.states import BatchState
from bdo_translate.store.models import Batch, Call, RunSession
from bdo_translate.store.repo import Repo

_COMPLETED_STATES = frozenset({BatchState.dry_run_done.value, BatchState.committed.value})


def _goal(session: RunSession) -> dict[str, Any]:
    try:
        value = json.loads(session.goal_json)
    except json.JSONDecodeError:
        value = {}
    return value if isinstance(value, dict) else {}


def _empty(context_id: str) -> dict[str, Any]:
    return {
        "session_id": context_id,
        "env": "",
        "mode": "",
        "status": "",
        "dry_run": False,
        "rows_per_batch": 0,
        "recovery_round": 0,
        "batches_total": 0,
        "batches_completed": 0,
        "batches_failed": 0,
        "batch_states": {},
        "calls_total": 0,
        "calls_failed": 0,
        "tokens_in": 0,
        "tokens_out": 0,
        "last_failure": None,
        "deferred_retryable": 0,
        "deferred_terminal": 0,
        "next_action": "done",
        "recommended_batch_size": None,
    }


def _last_failure(
    repo: Repo,
    batches: list[Batch],
    failed_calls: list[Call],
) -> dict[str, Any] | None:
    failed_batch = next(
        (batch for batch in reversed(batches) if batch.state == BatchState.failed_terminal.value),
        None,
    )
    transition = None
    if failed_batch is not None:
        transition = next(
            (
                item
                for item in reversed(repo.transitions_of(failed_batch.id))
                if item.to_state == BatchState.failed_terminal.value
            ),
            None,
        )
    last_call = failed_calls[-1] if failed_calls else None
    if transition is None and failed_batch is None and last_call is None:
        return None
    reason = reason_code(
        (transition.reason if transition is not None else "")
        or (failed_batch.reason if failed_batch is not None else "")
        or (last_call.error if last_call is not None else "")
        or ""
    )
    return {
        "step": transition.from_state if transition is not None else "",
        "role": last_call.role if last_call is not None else "",
        "provider": last_call.provider if last_call is not None else "",
        "model": last_call.model if last_call is not None else "",
        "reason": reason,
        "failed_calls": len(failed_calls),
    }


def _next_action(
    *,
    session: RunSession,
    auto_recover: bool,
    recovery_round: int,
    recovery_max_rounds: int,
    runner_active: bool,
    auto_pending: int,
    session_pending: int,
    deferred_retryable: int,
) -> str:
    if session.status == "running":
        return "running"
    stop_reason = session.stop_reason or ""
    if "daily_row_quota_exceeded" in stop_reason:
        return "quota"
    if critical_stop(stop_reason):
        return "critical_stop"
    if session.status == "paused":
        return "paused"
    if session.status == "stopped":
        return "stopped"
    if session.status == "interrupted":
        return "owner_review"
    if auto_recover and session_pending > 0:
        if recovery_round >= recovery_max_rounds:
            return "recovery_limit_reached"
        if not runner_active:
            return "owner_review"
        return "auto_retry"
    if auto_pending == 0 and deferred_retryable == 0:
        return "done"
    return "owner_review"


def collect_session_diagnostic(
    repo: Repo,
    session_id: str,
    recovery_max_rounds: int,
    recovery_min_rows: int,
    runner_active: bool = False,
) -> dict[str, Any]:
    """Повертає один агрегований підсумок сесії для `/run` і журналу."""
    session = repo.get_session(session_id)
    if session is None:
        return _empty(session_id)
    goal = _goal(session)
    batches = repo.batches_of(session_id)
    calls = repo.calls_for_session(session_id)
    batch_states: dict[str, int] = {}
    for batch in batches:
        batch_states[batch.state] = batch_states.get(batch.state, 0) + 1
    failed_calls = [call for call in calls if call.state != "ok"]
    deferred = repo.deferred_for_mode(session.env, session.mode)
    deferred_retryable = sum(1 for item in deferred if item.reason in RETRY_DEFER_REASONS)
    auto_pending = sum(1 for item in deferred if auto_retryable_reason(item.reason))
    session_pending = session_auto_recovery_pending(repo, session)
    deferred_terminal = len(deferred) - deferred_retryable
    raw_round = goal.get("recovery_round")
    recovery_round = (
        raw_round if isinstance(raw_round, int) and not isinstance(raw_round, bool) else 0
    )
    auto_recover = bool(goal.get("auto_recover"))
    next_action = _next_action(
        session=session,
        auto_recover=auto_recover,
        recovery_round=recovery_round,
        recovery_max_rounds=recovery_max_rounds,
        runner_active=runner_active,
        auto_pending=auto_pending,
        session_pending=session_pending,
        deferred_retryable=deferred_retryable,
    )
    recommended = (
        recovery_batch_size(session.rows_per_batch, recovery_min_rows)
        if auto_recover and next_action == "auto_retry"
        else None
    )
    return {
        "session_id": session.id,
        "env": session.env,
        "mode": session.mode,
        "status": session.status,
        "dry_run": session.dry_run,
        "rows_per_batch": session.rows_per_batch,
        "recovery_round": recovery_round,
        "batches_total": len(batches),
        "batches_completed": sum(1 for batch in batches if batch.state in _COMPLETED_STATES),
        "batches_failed": sum(
            1 for batch in batches if batch.state == BatchState.failed_terminal.value
        ),
        "batch_states": batch_states,
        "calls_total": len(calls),
        "calls_failed": len(failed_calls),
        "tokens_in": sum(call.in_tokens or 0 for call in calls),
        "tokens_out": sum(call.out_tokens or 0 for call in calls),
        "last_failure": _last_failure(repo, batches, failed_calls),
        "deferred_retryable": deferred_retryable,
        "deferred_terminal": deferred_terminal,
        "next_action": next_action,
        "recommended_batch_size": recommended,
    }
