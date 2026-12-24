"""Возможные результаты проверки КИЗа перед продажей."""

from enum import Enum


class ValidationResult(Enum):
    """Результат валидации КИЗа для продажи.

    ADDED — КИЗ прошёл валидацию; при apply_sale будет записан
            в used_kiz.json.
    SKIPPED_NO_RETURN — КИЗ уже продан и не возвращён → отсев.
    SKIPPED_DATE_BEFORE_RETURN — дата продажи не позже даты возврата → отсев.
    """
    ADDED = "added"
    SKIPPED_NO_RETURN = "skipped_no_return"
    SKIPPED_DATE_BEFORE_RETURN = "skipped_date_before_return"
