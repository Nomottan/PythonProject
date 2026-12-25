"""Группировка и дедупликация итерируемых коллекций по ключу."""

from collections.abc import Callable, Iterable, Mapping, Set
from dataclasses import dataclass
from typing import Literal, cast

from utils.log_tools.log_composer import LogComposer


@dataclass(slots=True)
class DeduplicationResult[T, K]:
    """Сохранённые элементы и результаты сравнения по ключам.

    Поля:
        items — элементы в порядке первого появления ключей.
        keys — принятые ключи без пропущенных при сравнении значений.
        internal — количество повторений внутри коллекции.
        external — количество совпадений с внешним индексом.
    """

    items: list[T]
    keys: set[K]
    internal: int = 0
    external: int = 0

    @property
    def removed(self) -> int:
        """Возвращает общее количество исключённых элементов."""
        return self.internal + self.external


@dataclass(slots=True)
class CollectionMergeResult[T, K](DeduplicationResult[T, K]):
    """Результат объединения двух коллекций.

    previous и incoming учитывают уникальные ключи каждой коллекции
    и все строки, пропущенные при сравнении. internal считает повторения
    внутри источников, external — число общих ключей.
    """

    previous: int = 0
    incoming: int = 0

    @property
    def added(self) -> int:
        """Возвращает количество добавленных элементов."""
        return self.incoming - self.external


class CollectionUtils:
    """Операции с коллекциями по хешируемым ключам за один обход источника."""

    @staticmethod
    def _validate_keep(keep) -> None:
        """Проверяет правило выбора до начала обхода коллекции."""
        if not callable(keep) and keep not in ("first", "last"):
            raise ValueError("keep должен быть 'first', 'last' или функцией выбора")

    @classmethod
    def select_item[T](
            cls, current: T, incoming: T,
            keep: Literal["first", "last"] | Callable[[T, T], T],
    ) -> T:
        """Выбирает первое, последнее вхождение или результат функции выбора."""
        if callable(keep):
            return keep(current, incoming)
        cls._validate_keep(keep)
        return current if keep == "first" else incoming

    @staticmethod
    def group_by[T, K](
            items: Iterable[T],
            key: Callable[[T], K] | None = None,
            *,
            skip_empty: bool = True,
    ) -> dict:
        """Группирует элементы с сохранением порядка ключей и вхождений.

        Вход:
            key — функция получения ключа. По умолчанию ключом служит сам элемент.
            skip_empty — исключать из группировки None и пустую строку.

        Выход:
            Словарь {ключ: список элементов}.
        """
        groups = {}
        for item in items:
            value = key(item) if key is not None else item
            if skip_empty and (value is None or value == ""):
                continue
            groups.setdefault(value, []).append(item)
        return groups

    @classmethod
    def find_duplicates[T, K](
            cls,
            items: Iterable[T],
            key: Callable[[T], K] | None = None,
            *,
            skip_empty: bool = True,
    ) -> dict:
        """Возвращает все вхождения повторяющихся ключей по правилам group_by()."""
        groups = cls.group_by(items, key, skip_empty=skip_empty)
        return {value: group for value, group in groups.items() if len(group) > 1}

    @classmethod
    def deduplicate[T, K](
            cls,
            items: Iterable[T],
            key: Callable[[T], K] | None = None,
            *,
            existing: Set[K] | None = None,
            keep: Literal["first", "last"] | Callable[[T, T], T] = "first",
            skip_empty: bool = True,
            logger=None,
            stats=None,
            counters: dict | None = None,
            duplicate_templates: Mapping[str, str] | None = None,
            on_duplicate: Callable[[K, str], None] | None = None,
    ) -> DeduplicationResult:
        """Исключает совпадения с внешним индексом и повторы внутри коллекции.

        Вход:
            items, key — источник и ключи сравнения по правилам group_by().
            existing — внешний индекс, имеет приоритет и не изменяется.
            keep — первое, последнее вхождение или функция (текущее, новое),
                возвращающая победителя с тем же ключом.
            skip_empty — сохранять строки с ключом None или "" без сравнения.
            logger, stats, counters — логгер, статистика и накопительные счётчики.
            duplicate_templates — шаблоны report по причинам internal и external
                с полем {key}. Отсутствующие шаблоны пропускаются.
            on_duplicate — независимый обработчик (ключ, причина).

        Выход:
            DeduplicationResult. Замена победителя сохраняет позицию первого
            вхождения. Счётчики internal, external, removed и saved доступны
            для накопления через counters.
        """
        cls._validate_keep(keep)

        result = DeduplicationResult(items=[], keys=set())
        positions = None if keep == "first" else {}
        for item in items:
            value = key(item) if key is not None else cast(K, item)
            if skip_empty and (value is None or value == ""):
                result.items.append(item)
                continue

            if existing is not None and value in existing:
                result.external += 1
                reason = "external"
            elif value in result.keys:
                result.internal += 1
                reason = "internal"
                if positions is not None:
                    index = positions[value]
                    result.items[index] = cls.select_item(result.items[index], item, keep)
            else:
                if positions is not None:
                    positions[value] = len(result.items)
                result.keys.add(value)
                result.items.append(item)
                continue

            if on_duplicate is not None:
                on_duplicate(value, reason)
            if logger is not None and duplicate_templates:
                template = duplicate_templates.get(reason)
                if template:
                    logger.report(template.format(key=value))

        LogComposer.stats_summary(
            logger, stats, "CollectionUtils.deduplicate",
            {
                "internal": result.internal,
                "external": result.external,
                "removed": result.removed,
                "saved": len(result.items),
            },
            {
                "internal": ["Повторений внутри коллекции"],
                "external": ["Совпадений с внешним индексом"],
                "removed": ["Всего исключено"],
                "saved": ["Сохранено элементов"],
            },
            counters=counters,
        )
        return result

    @classmethod
    def merge[T, K](
            cls,
            previous: Iterable[T],
            incoming: Iterable[T],
            key: Callable[[T], K] | None = None,
            *,
            keep: Literal["first", "last"] | Callable[[T, T], T] = "first",
            skip_empty: bool = True,
            logger=None,
            stats=None,
            counters: dict | None = None,
    ) -> CollectionMergeResult:
        """Объединяет два источника в порядке первого появления ключей.

        Вход:
            previous, incoming — исходная и добавляемая коллекции.
            key, keep, skip_empty — правила сравнения и выбора из deduplicate().
            logger, stats, counters — публикация сводки и накопление показателей.

        Выход:
            CollectionMergeResult с элементами, ключами и счётчиками.
            Один ключ из обоих источников даёт одно внешнее совпадение.
        """
        cls._validate_keep(keep)
        result = CollectionMergeResult(items=[], keys=set())
        positions = None if keep == "first" else {}
        incoming_keys = set()

        for is_new, source in ((False, previous), (True, incoming)):
            for item in source:
                value = key(item) if key is not None else item
                if skip_empty and (value is None or value == ""):
                    result.items.append(item)
                    continue

                if value in result.keys:
                    if is_new and value not in incoming_keys:
                        result.external += 1
                    else:
                        result.internal += 1
                    if positions is not None:
                        index = positions[value]
                        result.items[index] = cls.select_item(result.items[index], item, keep)
                else:
                    if positions is not None:
                        positions[value] = len(result.items)
                    result.keys.add(value)
                    result.items.append(item)

                if is_new:
                    incoming_keys.add(value)

            if not is_new:
                result.previous = len(result.items)

        result.incoming = len(result.items) - result.previous + result.external
        LogComposer.stats_summary(
            logger, stats, "CollectionUtils.merge",
            {
                "previous": result.previous,
                "incoming": result.incoming,
                "internal": result.internal,
                "external": result.external,
                "added": result.added,
                "total": len(result.items),
            },
            {
                "previous": ["Исходных элементов"],
                "incoming": ["Поступило элементов"],
                "internal": ["Внутренних повторений"],
                "external": ["Совпадений между коллекциями"],
                "added": ["Добавлено элементов"],
                "total": ["Всего элементов"],
            },
            counters=counters,
        )
        return result
