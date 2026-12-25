"""Сопоставление и индексирование объектов по одному или нескольким ключам."""

from collections.abc import Iterable

from .collection_utils import CollectionUtils
from utils.text_utils import TextUtils


class Matcher:
    """Поиск по атрибуту, результату функции или самому элементу.

    По умолчанию сравниваются нормализованные строки. transform=None
    сохраняет тип ключа. Функция или последовательность функций полностью
    задаёт преобразование для обеих сторон сравнения.
    """

    @staticmethod
    def normalize(value) -> str:
        """Приводит значение к строке без потери нуля и ведущих нулей строк."""
        return "" if value is None else TextUtils.normalize(str(value))

    @staticmethod
    def apply_transform(value, transform=normalize):
        """Применяет преобразования по порядку до первого результата None."""
        if transform is None or value is None:
            return value
        if callable(transform):
            return transform(value)
        if not isinstance(transform, (tuple, list)):
            raise TypeError("transform должен быть функцией, списком, кортежем или None")
        for operation in transform:
            value = operation(value)
            if value is None:
                break
        return value

    @classmethod
    def keys_of(cls, item, attribute=None, transform=normalize):
        """Выдаёт непустые ключи объекта по имени атрибута или функции."""
        match attribute:
            case None:
                raw = item
            case str():
                raw = getattr(item, attribute, None)
            case _ if callable(attribute):
                raw = attribute(item)
            case _:
                raise TypeError("attribute должен быть строкой, функцией или None")

        if isinstance(raw, (str, bytes)) or not isinstance(raw, Iterable):
            raw = (raw,)
        for value in raw:
            key = cls.apply_transform(value, transform)
            if key is not None and key != "":
                yield key

    @classmethod
    def keys(cls, items, attribute=None, transform=normalize) -> set:
        """Собирает уникальные ключи коллекции."""
        return {
            key for item in items or ()
            for key in cls.keys_of(item, attribute, transform)
        }

    @classmethod
    def first(cls, items, attribute, value, transform=normalize):
        """Возвращает первый объект с точным совпадением или None."""
        needle = cls.apply_transform(value, transform)
        if needle is None or needle == "":
            return None
        for item in items or ():
            if needle in cls.keys_of(item, attribute, transform):
                return item
        return None

    @classmethod
    def many(cls, items, attribute, value, transform=normalize, *, partial=True) -> list:
        """Находит все точные совпадения либо вхождения строковых ключей.

        Источник обходится один раз. Первое точное совпадение отключает
        частичный поиск до конца запроса. Объекты уникальны по идентичности.
        """
        needle = cls.apply_transform(value, transform)
        if needle is None or needle == "":
            return []

        exact, matches = {}, {}
        allow_partial = partial and isinstance(needle, str)
        for item in items or ():
            identity = id(item)
            if identity in exact:
                continue
            for key in cls.keys_of(item, attribute, transform):
                if key == needle:
                    exact[identity] = item
                    if allow_partial:
                        matches.clear()
                        allow_partial = False
                    break
                if allow_partial and isinstance(key, str) and key in needle:
                    matches[identity] = item

        return list((exact or matches).values())

    @classmethod
    def iter_pairs(cls, items, attribute=None, transform=normalize, *, value=None):
        """Выдаёт пары (ключ, значение) в порядке входной коллекции.

        Повторы ключа одного элемента исключаются. Функция value получает
        исходный элемент, по умолчанию сохраняется сам элемент.
        """
        for item in items or ():
            keys = dict.fromkeys(cls.keys_of(item, attribute, transform))
            if keys:
                target = item if value is None else value(item)
                for key in keys:
                    yield key, target

    @classmethod
    def index(cls, items, attribute=None, transform=normalize, *,
              value=None, keep="first", logger=None) -> dict:
        """Строит индекс с одним значением на ключ.

        При совпадении ключей применяет правило выбора CollectionUtils.
        При наличии логгера предупреждает о конкурирующих значениях.
        """
        result = {}
        for key, target in cls.iter_pairs(items, attribute, transform, value=value):
            if key not in result:
                result[key] = target
            elif result[key] is not target:
                result[key] = CollectionUtils.select_item(result[key], target, keep)
                if logger is not None:
                    logger.warning(
                        f"Ключ '{key}' связан с несколькими объектами. "
                        f"Выбран '{result[key]}'."
                    )
        return result

    @classmethod
    def index_many(cls, items, attribute=None, transform=normalize, *, value=None) -> dict:
        """Строит индекс всех значений каждого ключа в порядке источника."""
        result = {}
        for key, target in cls.iter_pairs(items, attribute, transform, value=value):
            result.setdefault(key, []).append(target)
        return result
