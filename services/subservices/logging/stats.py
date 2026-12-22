"""
Stats — словарь счётчиков и накопителей для логирования.

Наследник dict, в который сервисы и утилиты складывают счётчики,
списки, сеты и вложенные словари. Ключ создаётся при первом
обращении; существующее значение не перетирается — при попытке
обратиться к ключу как к другому типу поднимается TypeError.

Роль в программе:
    Единый контейнер для счётчиков/трекеров вместо десятка
    локальных переменных. Одноразовые ключи удаляются через
    drop() после использования.
"""

from typing import overload


class Stats(dict):
    """Словарь счётчиков и накопителей с автосозданием ключей.

    Публичный API:
        inc(key, delta=1) — числовой счётчик.
        add(key, value) — список.
        extend(key, values) — расширение списка.
        add_unique(key, value) — set.
        update_set(key, values) — set.update.
        bucket(key, expected=dict) — типизированный накопитель
                                     dict, list или set.
        drop(key) — удалить одноразовый ключ.
        result(key, label=0) — форматирование одного показателя.
        results(*keys) — форматирование нескольких показателей.
        total(*keys) — сумма числовых показателей.

    Форматирование:
        result() и results() поддерживают include_zero
        для вывода нулевых числовых значений.
    """

    def __init__(self, *args, labels: dict | None = None,
                 **kwargs) -> None:
        """Конструктор.

        Вход:
            *args, **kwargs — как у dict (начальные значения).
            labels — {ключ: [подпись, ...]}; первый элемент — подпись
                     по умолчанию для result().

        Роль: подписи хранятся отдельно от значений — inc/add и
              остальные счётчики о них не знают.
        """
        super().__init__(*args, **kwargs)
        self._labels = labels or {}

    def inc(self, key: str, delta: int = 1) -> None:
        """Увеличивает числовой счётчик key на delta.

        Вход:
            key — имя счётчика.
            delta — приращение (по умолчанию 1).

        Роль: ключ создаётся нулём при первом обращении;
              если ключ занят не числом — TypeError.
        """
        self[key] = self._ensure(key, int) + delta

    def add(self, key: str, value) -> None:
        """Добавляет value в список по ключу key.

        Вход:
            key — имя списка.
            value — добавляемое значение.

        Роль: список создаётся при первом обращении;
              если ключ занят не списком — TypeError.
        """
        self._ensure(key, list).append(value)

    def extend(self, key: str, values) -> None:
        """Добавляет все values в список по ключу key.

        Вход:
            key — имя списка.
            values — iterable значений.

        Роль: список создаётся при первом обращении;
              если ключ занят не списком — TypeError.
        """
        self._ensure(key, list).extend(values)

    def add_unique(self, key: str, value) -> None:
        """Добавляет value в set по ключу key.

        Вход:
            key — имя множества.
            value — добавляемое значение.

        Роль: множество создаётся при первом обращении;
              если ключ занят не set — TypeError.
        """
        self._ensure(key, set).add(value)

    def update_set(self, key: str, values) -> None:
        """Добавляет все values в set по ключу key.

        Вход:
            key — имя множества.
            values — iterable значений.

        Роль: множество создаётся при первом обращении;
              если ключ занят не set — TypeError.
        """
        self._ensure(key, set).update(values)

    @overload
    def bucket(self, key: str) -> dict: ...

    @overload
    def bucket[T: (dict, list, set)](
            self,
            key: str,
            expected: type[T],
    ) -> T: ...

    def bucket(
            self,
            key: str,
            expected: type[dict] | type[list] | type[set] = dict,
    ) -> dict | list | set:
        """Возвращает типизированный накопитель по ключу.

        Вход:
            key — имя накопителя.
            expected — ожидаемый тип накопителя: dict, list, set.
                       По умолчанию dict.

        Выход:
            Существующий накопитель или новый пустой накопитель
            указанного типа при отсутствии ключа.

        Роль:
            Получение накопителя для непосредственной работы
            с его содержимым. При несовпадении типов — TypeError.
            Для чтения без создания ключа используется get().

        Примеры:
            stats.bucket("prices")               — словарь.
            stats.bucket("conflict_lines", list) — список.
            stats.bucket("sellers", set)         — множество.
        """
        if expected not in (dict, list, set):
            raise TypeError(
                "Stats.bucket(): допустимые типы накопителей "
                "— dict, list, set"
            )

        return self._ensure(key, expected)

    def drop(self, key: str) -> None:
        """Удаляет ключ (одноразовый счётчик).

        Вход:
            key — имя ключа.

        Роль: отсутствие ключа — не ошибка.
        """
        self.pop(key, None)

    def result(
            self,
            key: str,
            label: int | tuple = 0,
            *,
            include_zero: bool = False,
    ) -> str | None:
        """Форматирует значение с соответствующей подписью.

        Вход:
            key — имя ключа.
            label — номер подписи в labels[key] или кортеж номеров
                    (подписи склеиваются через пробел); неверный
                    номер/тип → первая подпись.
            include_zero — включать нулевые числовые значения.

        Выход:
            Строка «подпись: значение».
            Если подпись отсутствует — только значение.
            Если значение отсутствует или пустое — None.

        Роль: единая точка форматирования отдельного показателя
              статистики с управлением выводом нулевых значений.
        """
        value = self.get(key)

        if not value:
            if not (
                include_zero
                and type(value) in (int, float)
                and value == 0
            ):
                return None

        text = self._pick_label(self._labels.get(key) or (), label)
        formatted = self._format_value(value)

        return f"{text}: {formatted}" if text else formatted

    def results(
            self,
            *keys: str | tuple[str, int | tuple[int, ...]],
            include_zero: bool = False,
    ) -> list[str]:
        """Форматирует несколько показателей статистики.

        Вход:
            keys — ключи в порядке вывода.
                   Допускаются ключи и пары (ключ, подпись).
                   Подпись — индекс или кортеж индексов.
            include_zero — включать нулевые числовые значения.

        Выход:
            Список форматированных строк без None.
            При отсутствии результатов — пустой список.

        Роль: массовое получение результатов через result()
              с сохранением порядка и индивидуального выбора
              подписей.
        """
        rows = []

        for item in keys:
            match item:
                case str():
                    key, label = item, 0
                case (str() as name, index):
                    key, label = name, index
                case _:
                    raise TypeError(
                        "Stats.results(): ожидался ключ "
                        "или пара (ключ, подпись)"
                    )

            text = self.result(
                key, label,
                include_zero=include_zero,
            )

            if text is not None:
                rows.append(text)

        return rows

    def total(self, *keys: str) -> int | float:
        """Суммирует числовые показатели статистики.

        Вход:
            keys — ключи суммируемых показателей.
                   Повторные вхождения учитываются повторно.

        Выход:
            Сумма числовых значений.
            При отсутствии показателей — 0.

        Роль: получение общей суммы без изменения статистики.
              Отсутствующие ключи считаются нулевыми.
              Значения других типов, кроме int и float,
              пропускаются без логирования.
        """
        total = 0

        for key in keys:
            value = self.get(key, 0)

            if type(value) not in (int, float):
                continue

            total += value

        return total

    def _ensure(self, key: str, expected: type):
        """Возвращает значение по ключу; создаёт пустой expected при отсутствии.

        Вход:
            key — имя ключа.
            expected — тип-фабрика (int, list, set, dict).

        Выход:
            Значение по ключу.

        Роль: защита от перетирания — если ключ уже занят
              значением другого типа, поднимается TypeError.
        """
        if key not in self:
            self[key] = expected()
            return self[key]
        value = self[key]
        if not isinstance(value, expected):
            raise TypeError(
                f"Stats: ключ '{key}' занят значением "
                f"{type(value).__name__}, ожидался {expected.__name__}"
            )
        return value

    @staticmethod
    def _pick_label(labels, label) -> str:
        """Подпись по номеру/кортежу номеров; фолбек — первая.

        Вход:
            labels — список подписей ключа.
            label — int или tuple[int].

        Выход:
            Склеенные через пробел подписи; "" — если подписей нет.

        Роль: защита от «магических чисел» — неверный номер/тип
              молча даёт первую подпись.
        """
        if not labels:
            return ""
        indexes = label if isinstance(label, tuple) else (label,)
        parts = []
        for index in indexes:
            if not isinstance(index, int) or not 0 <= index < len(labels):
                index = 0
            part = labels[index]
            if part:
                parts.append(part)
        return " ".join(parts)

    @staticmethod
    def _format_value(value) -> str:
        """Значение в строку.

        Вход:
            value — значение Stats.

        Выход:
            Строка; list/tuple/set скаляров — через «, »
            (set — в отсортированном виде).

        Роль: избавляет вызывающий код от join по спискам.
        """
        if isinstance(value, (list, tuple, set)) and all(
                not isinstance(item, (list, tuple, set, dict))
                for item in value
        ):
            items = (
                sorted(value, key=str)
                if isinstance(value, set) else value
            )
            return ", ".join(map(str, items))
        return str(value)
