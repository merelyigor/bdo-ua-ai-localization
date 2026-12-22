"""Єдина класифікація причин повтору й політика відновлення після збоїв."""

from bdo_translate.model.transport import ROW_FAILURES, WAITABLE

RETRY_MODEL_REASONS = frozenset(item.value for item in ROW_FAILURES | WAITABLE)
RETRY_API_REASONS = frozenset({"network_error", "timeout", "retry_exhausted"})
QUOTA_DEFER_REASONS = frozenset({"daily_row_quota_exceeded"})
RETRY_DEFER_REASONS = (
    RETRY_MODEL_REASONS | RETRY_API_REASONS | {"missing_item"} | QUOTA_DEFER_REASONS
)
AUTO_RECOVERY_REASONS = RETRY_DEFER_REASONS - QUOTA_DEFER_REASONS


def retryable_reason(reason: str) -> bool:
    """Чи можна повторити рядок із цією причиною вручну або автоматично."""
    return reason in RETRY_DEFER_REASONS


def auto_retryable_reason(reason: str) -> bool:
    """Чи можна повторити рядок автоматично без квоти й ручного втручання."""
    return reason in AUTO_RECOVERY_REASONS


def recovery_batch_size(rows_per_batch: int, min_rows: int) -> int:
    """Зменшує пачку вдвічі, не опускаючись нижче recovery-мінімуму."""
    if rows_per_batch <= min_rows:
        return min_rows
    return max(min_rows, rows_per_batch // 2)
