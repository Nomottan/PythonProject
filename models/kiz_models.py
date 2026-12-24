"""Модели данных для обработки КИЗов."""

from dataclasses import dataclass


@dataclass(slots=True)
class KizProcessingData:
    """Результат обработки одного КИЗа, хранящегося ключом внешнего словаря.

    Поля:
        seller — продавец, которому принадлежит исходный файл.
        brand — исходное название бренда.
        status — статус КИЗа.
        exclusion_reason — причина исключения из очереди.
        conflict — обнаружение у разных продавцов.
    """

    seller: str | None = None
    brand: str | None = None
    status: str | None = None
    exclusion_reason: str | None = None
    conflict: bool = False
