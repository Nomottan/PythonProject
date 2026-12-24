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

from collections.abc import Collection, Iterable, Mapping
from string import Formatter
from typing import overload


type _CounterKey = str | tuple[str, ...]
type _LabelIndex = int | tuple[int, ...]
type _ResultKey = (
    str
    | tuple[str, _LabelIndex]
    | tuple[str, _LabelIndex, str]
    | tuple[str, _LabelIndex, str, str | None]
)


class Stats(dict):
    """Словарь счётчиков и накопителей с автосозданием ключей.

    Публичный API:
        inc(key, delta=1) — увеличить один или несколько счётчиков.
        inc_many(data, ...) — увеличить группу счётчиков на разные значения.
        set_many(data, ...) — присвоить значения группе показателей.
        get_prefix(prefix) — подобрать свободное имя группы.
        prepare_keys(prefix, labels, counters) — зарегистрировать группу.
        keys_by_prefix(prefix) — получить временные ключи группы.
        drop_prefix(prefix) — удалить группу с её значениями и подписями.
        add(key, value) — список.
        extend(key, values) — расширение списка.
        add_unique(key, value) — set.
        update_set(key, values) — set.update.
        bucket(key, expected=dict) — типизированный накопитель
                                     dict, list или set.
        drop(key) — удалить одноразовый ключ.
        result(key, label=0) — форматирование одного показателя.
        results(*keys, prefix=None) — форматирование показателей или группы.
        total(*keys) — сумма числовых показателей.

    Форматирование:
        templates — изменяемый словарь шаблонов по ключам показателей.
        result() и results() поддерживают include_zero
        для вывода нулевых числовых значений.
    """

    def __init__(
        self, *args, labels: dict | None = None,
        templates: dict[str, str] | None = None, **kwargs,
    ) -> None:
        """Конструктор.

        Вход:
            *args, **kwargs — как у dict (начальные значения).
            labels — {ключ: [подпись, ...]}; первый элемент — подпись
                     по умолчанию для result().
            templates — шаблоны с именованными полями, копируются при создании.

        Роль: подписи хранятся отдельно от значений — inc/add и
              остальные счётчики о них не знают.
        """
        super().__init__(*args, **kwargs)
        self._labels = dict(labels or {})
        self.templates = dict(templates or {})
        self._groups: dict[str, tuple[str, ...]] = {}

    def inc(self, key: str | tuple[str, ...], delta: int = 1) -> None:
        """Увеличивает один или несколько счётчиков.

        Вход:
            key — имя счётчика либо кортеж имён.
            delta — приращение для каждого счётчика.

        Роль:
            Проверяет имена и типы всех существующих счётчиков
            до применения приращения. Отсутствующие создаёт с нуля.
        """
        if isinstance(key, str):
            self[key] = self._ensure(key, int) + delta
            return

        if isinstance(key, tuple):
            self.inc_many({key: delta})
            return

        raise TypeError("Stats.inc(): ожидалось имя счётчика или кортеж имён")

    def inc_many(
        self,
        data: Mapping[_CounterKey, int],
        *,
        prefix: str = "",
        subkey: str | None = None,
        keys: Iterable[_CounterKey] | None = None,
    ) -> None:
        """Увеличивает группу счётчиков на разные значения.

        Вход:
            data — приращения для отдельных имён или кортежей имён.
            prefix — общий префикс результирующих ключей.
            subkey — ключ во вложенных словарях либо None для обычных счётчиков.
            keys — исходные ключи, которые требуется обработать.

        Роль: проверяет весь набор до записи. При пересечении имён
              приращения для одного счётчика суммируются.
        """
        self._apply_many(data, increment=True, prefix=prefix, subkey=subkey, keys=keys)

    def set_many(
        self,
        data: Mapping[_CounterKey, object],
        *,
        prefix: str = "",
        subkey: str | None = None,
        keys: Iterable[_CounterKey] | None = None,
    ) -> None:
        """Присваивает значения группе показателей.

        Вход:
            data — значения для отдельных имён или кортежей имён.
            prefix — общий префикс результирующих ключей.
            subkey — ключ во вложенных словарях либо None для прямой записи.
            keys — исходные ключи, которые требуется обработать.

        Роль: проверяет совместимость типов до изменения показателей.
        """
        self._apply_many(data, increment=False, prefix=prefix, subkey=subkey, keys=keys)

    def _apply_many(
        self,
        data: Mapping,
        *,
        increment: bool,
        prefix: str,
        subkey: str | None,
        keys: Iterable[_CounterKey] | None,
    ) -> None:
        """Вычисляет изменения без создания ключей и записывает проверенный набор."""
        selected = data if keys is None else keys
        changes = {}

        for source in selected:
            value = data[source]
            if increment and type(value) is not int:
                raise TypeError(f"Stats: приращение '{source}' должно быть int")

            if isinstance(source, str):
                names = (source,)
            elif isinstance(source, tuple):
                names = source
            else:
                raise TypeError(f"Stats: некорректный ключ '{source}'")

            for name in names:
                if not isinstance(name, str) or not name:
                    raise TypeError(f"Stats: некорректное имя счётчика '{name}'")

                target = prefix + name
                if subkey is None:
                    container, key = self, target
                else:
                    container, key = self.get(target, {}), subkey
                    if not isinstance(container, dict):
                        raise TypeError(
                            f"Stats: ключ '{target}' занят значением "
                            f"{type(container).__name__}, ожидался dict"
                        )

                if increment:
                    current = changes.get(target, container.get(key, 0))
                    if type(current) is not int:
                        raise TypeError(f"Stats: счётчик '{target}' должен быть int")
                    changes[target] = current + value
                else:
                    current = changes.get(target, container.get(key, value))
                    if not isinstance(current, type(value)):
                        raise TypeError(f"Stats: несовместимый тип значения для ключа '{target}'")
                    changes[target] = value

        if subkey is None:
            self.update(changes)
        else:
            for target, value in changes.items():
                self.bucket(target)[subkey] = value

    def get_prefix(self, prefix: str) -> str:
        """Подбирает свободное имя группы без регистрации.

        Выход:
            Исходный префикс либо первый свободный вариант
            с числовым суффиксом, начиная с .1.
        """
        if not prefix:
            raise ValueError("Stats.get_prefix(): пустой префикс")

        candidate = prefix
        index = 1
        while candidate in self._groups:
            candidate = f"{prefix}.{index}"
            index += 1
        return candidate

    def prepare_keys(
            self,
            prefix: str,
            labels: dict,
            counters: dict | None = None,
    ) -> tuple[str, dict[str, tuple[str, ...]]]:
        """Подготавливает временные и накопительные счётчики.

        Вход:
            prefix — предпочтительное имя временной группы.
            labels — подписи временных показателей в порядке вывода.
            counters — соответствие показателей именам накопительных
                       счётчиков сервиса (строка, кортеж или список).

        Выход:
            Фактический префикс и словарь кортежей ключей для inc().
            Первый ключ каждого кортежа принадлежит временной группе.

        Роль:
            Регистрирует временные подписи после проверки всей группы.
            Значения счётчиков создаются при первом инкременте.
        """
        prefix = self.get_prefix(prefix)
        counters = counters or {}
        unknown = counters.keys() - labels.keys()
        if unknown:
            raise KeyError(
                f"Stats.prepare_keys(): неизвестные показатели {sorted(unknown)}"
            )

        prepared = {}
        temporary_labels = {}
        for name, label in labels.items():
            if not isinstance(name, str) or not name or "." in name:
                raise ValueError(
                    f"Stats.prepare_keys(): некорректное имя показателя '{name}'"
                )

            temporary = f"{prefix}.{name}"
            if temporary in self or temporary in self._labels:
                raise KeyError(
                    f"Stats.prepare_keys(): ключ '{temporary}' уже занят"
                )

            targets = counters.get(name, ())
            if isinstance(targets, str):
                targets = (targets,)
            if not isinstance(targets, (tuple, list)):
                raise TypeError(
                    f"Stats.prepare_keys(): некорректные счётчики "
                    f"показателя '{name}'"
                )

            for target in targets:
                if not isinstance(target, str):
                    raise TypeError(
                        "Stats.prepare_keys(): имя счётчика должно быть строкой"
                    )
                group = target.rpartition(".")[0]
                if group == prefix or target in self._groups.get(group, ()):
                    raise ValueError(
                        f"Stats.prepare_keys(): накопительный счётчик "
                        f"'{target}' использует временный префикс"
                    )

            prepared[name] = tuple(dict.fromkeys((temporary, *targets)))
            temporary_labels[temporary] = label

        self._groups[prefix] = tuple(temporary_labels)
        self._labels.update(temporary_labels)
        return prefix, prepared

    def keys_by_prefix(self, prefix: str) -> tuple[str, ...]:
        """Возвращает временные ключи группы в порядке регистрации.

        Выход:
            Для неизвестной группы — пустой кортеж.
        """
        if not prefix:
            raise ValueError("Stats.keys_by_prefix(): пустой префикс")
        return self._groups.get(prefix, ())

    def drop_prefix(self, prefix: str) -> None:
        """Удаляет временные значения, подписи и шаблоны зарегистрированной группы.

        Роль:
            Освобождает префикс для повторного использования.
            Накопительные счётчики и другие группы сохраняются.
        """
        for key in self.keys_by_prefix(prefix):
            self.drop(key)
            self._labels.pop(key, None)
            self.templates.pop(key, None)
        self._groups.pop(prefix, None)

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

    @staticmethod
    def _format_template(
        template: str, data: Mapping, key_prefix: str = "",
    ) -> str | None:
        """Подставляет именованные показатели без копирования источника.

        Отсутствующие значения заменяет прочерком. При ошибке формата
        возвращает None для перехода к обычной подписи.
        """
        try:
            values = {}
            for _, name, _, _ in Formatter().parse(template):
                if name is None:
                    continue
                if not name or "." in name or "[" in name:
                    return None
                value = data.get(key_prefix + name)
                values[name] = "—" if value is None else value

            return template.format_map(values)
        except (ValueError, KeyError, TypeError, IndexError, AttributeError, OverflowError):
            return None

    @staticmethod
    def _format_label(
        value: str, label: str, position: str = "left", separator: str | None = None,
    ) -> str:
        """Размещает подпись слева или справа с выбранным разделителем."""
        if not label:
            return value

        match position:
            case "left":
                sep = ": " if separator is None else separator
                return f"{label}{sep}{value}"
            case "right":
                sep = " - " if separator is None else separator
                return f"{value}{sep}{label}"
            case _:
                raise ValueError(f"Stats: неизвестная позиция подписи '{position}'")

    def result(
        self,
        key: str,
        label: _LabelIndex = 0,
        *,
        include_zero: bool = False,
        template: str | None = None,
        data: Mapping | None = None,
        key_prefix: str = "",
        label_position: str = "left",
        separator: str | None = None,
    ) -> str | None:
        """Форматирует один показатель или возвращает None для пустого значения.

        Вход:
            key — имя показателя без key_prefix.
            label — индекс подписи или кортеж индексов для объединения.
            include_zero — выводить числовой ноль.
            template — разовый шаблон с приоритетом над self.templates.
            data — внешний источник значений вместо текущей статистики.
            key_prefix — префикс основного ключа и полей шаблона.
            label_position — left или right для обычной подписи.
            separator — разделитель, включая пустую строку. None выбирает
                        стандартный разделитель для указанной позиции.
        """
        source = self if data is None else data
        actual_key = key_prefix + key
        value = source.get(actual_key)
        if not value and not (include_zero and type(value) in (int, float) and value == 0):
            return None

        if template is None:
            template = self.templates.get(actual_key)
        if template is not None:
            text = self._format_template(template, source, key_prefix)
            if text is not None:
                return text

        selected = self._pick_label(self._labels.get(actual_key) or (), label)
        return self._format_label(
            self._format_value(value), selected, label_position, separator,
        )

    def results(
        self,
        *keys: _ResultKey,
        include_zero: bool | Collection[str] = False,
        prefix: str | None = None,
        templates: Mapping[str, str] | None = None,
        data: Mapping | None = None,
        key_prefix: str = "",
        label_position: str = "left",
        separator: str | None = None,
    ) -> list[str]:
        """Формирует строки в порядке ключей, зарегистрированной группы или шаблонов.

        Вход:
            keys — имена либо кортежи (имя, подпись[, позиция[, разделитель]]).
            include_zero — общий флаг либо имена показателей для вывода нулей.
            prefix — зарегистрированная группа вместо явных ключей.
            templates — разовые шаблоны. Без keys и prefix задают порядок вывода.
            data — внешний источник, не сохраняется в объекте.
            key_prefix — префикс поиска значений в источнике.
            label_position, separator — общие настройки обычных подписей.

        Выход: строки без пропущенных показателей.
        """
        if prefix is not None:
            if keys:
                raise ValueError("Stats.results(): передайте либо ключи, либо префикс")
            keys = self.keys_by_prefix(prefix)
        elif not keys and templates is not None:
            keys = templates.keys()

        rows = []
        for item in keys:
            position, sep = label_position, separator
            match item:
                case str() as key:
                    label = 0
                case (str() as key, label):
                    pass
                case (str() as key, label, position):
                    pass
                case (str() as key, label, position, sep):
                    pass
                case _:
                    raise TypeError("Stats.results(): некорректное описание показателя")

            show_zero = include_zero if isinstance(include_zero, bool) else key in include_zero
            text = self.result(
                key, label, include_zero=show_zero,
                template=templates.get(key) if templates is not None else None,
                data=data, key_prefix=key_prefix,
                label_position=position, separator=sep,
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
