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

class Stats(dict):
    """Словарь счётчиков и накопителей с автосозданием ключей.

    Публичный API:
        inc(key, delta=1) — числовой счётчик.
        add(key, value) — список.
        extend(key, values) — расширение списка.
        add_unique(key, value) — set.
        update_set(key, values) — set.update.
        bucket(key) — вложенный dict.
        drop(key) — удалить одноразовый ключ.
        result(key, label=0) — «подпись: значение» или None.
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

    def bucket(self, key: str) -> dict:
        """Возвращает dict-накопитель по ключу key.

        Вход:
            key — имя словаря-накопителя.

        Выход:
            dict, созданный при первом обращении.

        Роль: вложенные словари (per_seller, per_receiver и т.п.);
              если ключ занят не dict — TypeError.
        """
        return self._ensure(key, dict)

    def drop(self, key: str) -> None:
        """Удаляет ключ (одноразовый счётчик).

        Вход:
            key — имя ключа.

        Роль: отсутствие ключа — не ошибка.
        """
        self.pop(key, None)

    def result(self, key: str, label: int | tuple = 0) -> str | None:
        """Строка «подпись: значение» или None, если значения нет.

        Вход:
            key — имя ключа.
            label — номер подписи в labels[key] или кортеж номеров
                    (подписи склеиваются через пробел); неверный
                    номер/тип → первая подпись.

        Выход:
            «подпись: значение»; подписи нет — просто значение;
            значения нет (falsy) — None.

        Роль: единая точка «нулевые не пишем» для блоков вывода.
        """
        value = self.get(key)
        if not value:
            return None
        text = self._pick_label(self._labels.get(key) or (), label)
        formatted = self._format_value(value)
        return f"{text}: {formatted}" if text else formatted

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