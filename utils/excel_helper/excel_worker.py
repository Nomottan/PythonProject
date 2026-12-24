"""Универсальные операции над табличными данными.

Роль:
    Подготовка структуры столбцов и условий отбора, сопоставление
    и извлечение значений из строк независимо от формата отчёта.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import NamedTuple, overload

from openpyxl.utils.cell import column_index_from_string


type CellPosition = tuple[int | None, int | str | None]
type ExcelArea = tuple[CellPosition | None, CellPosition | None]
type ColumnBounds = tuple[int, int | None]
type ExcelFilters = Mapping | tuple[Mapping | None, Mapping | None]


class _PreparedFilter(NamedTuple):
    """Подготовленное условие для многократной проверки строк.

    Поля:
        field — имя проверяемого поля.
        index — индекс столбца с нуля.
        values — подготовленные значения для сравнения.
        normalizer — функция нормализации либо None.
        matcher — функция сравнения либо None.
    """

    field: str
    index: int
    values: set | frozenset | tuple
    normalizer: Callable | None
    matcher: Callable | None


class ExcelWorker:
    """Универсальный инструмент обработки табличных данных.

    Роль:
        Преобразует буквенные обозначения столбцов Excel
        в числовые индексы с нуля. Проверяет строки по условиям
        отбора и исключения. Извлекает значения
        по подготовленным индексам с сохранением исходных типов.
    """

    @staticmethod
    def column_index(
            column: str | int,
            bounds: ColumnBounds | None = None,
    ) -> int:
        """Преобразует обозначение столбца в индекс с нуля.

        Вход:
            column — буквенное обозначение столбца Excel
                     либо целочисленный индекс с нуля.
            bounds — включительные границы (min_col, max_col) с единицы.
                     None вместо max_col оставляет правую границу открытой.

        Выход:
            Индекс с нуля относительно начала области или всего листа.

        Исключения:
            TypeError — неподдерживаемый тип аргумента.
            ValueError — некорректное обозначение, неверные границы
                         либо выход столбца за пределы области.

        Примеры:
            ExcelWorker.column_index("A")  → 0
            ExcelWorker.column_index("D")  → 3
            ExcelWorker.column_index("AA") → 26
            ExcelWorker.column_index(3)    → 3
            ExcelWorker.column_index("D", (3, 8)) → 1
        """
        match column:
            case bool():
                raise TypeError(
                    "Логическое значение не является индексом столбца"
                )
            case int() if column >= 0:
                index = column
            case int():
                raise ValueError(
                    f"Отрицательный индекс столбца: {column}"
                )
            case str():
                index = column_index_from_string(
                    column.strip().upper()
                ) - 1
            case _:
                raise TypeError(
                    f"Неподдерживаемый тип обозначения столбца: "
                    f"{type(column).__name__}"
                )

        if bounds is None:
            return index

        if not isinstance(bounds, tuple) or len(bounds) != 2:
            raise TypeError("ExcelWorker.column_index(): ожидалась пара границ")
        min_col, max_col = bounds
        if type(min_col) is not int or (max_col is not None and type(max_col) is not int):
            raise TypeError("Границы столбцов должны быть целыми числами")
        if min_col < 1 or (max_col is not None and max_col < min_col):
            raise ValueError(f"Некорректные границы столбцов: {bounds}")

        offset = min_col - 1
        if index < offset or (max_col is not None and index >= max_col):
            raise ValueError(
                f"Столбец '{column}' выходит за пределы области {bounds}"
            )
        return index - offset

    @overload
    @classmethod
    def resolve_position(
            cls, position: CellPosition | None, default: int,
    ) -> tuple[int, int]: ...

    @overload
    @classmethod
    def resolve_position(
            cls, position: CellPosition | None, default: None = None,
    ) -> tuple[int | None, int | None]: ...

    @classmethod
    def resolve_position(
            cls,
            position: CellPosition | None,
            default: int | None = None,
    ) -> tuple[int | None, int | None]:
        """Преобразует координату ячейки в числовую пару с единицы.

        Вход:
            position — пара (строка, столбец) либо None.
            default — замена отсутствующих компонентов координаты.

        Выход:
            Строка и столбец. Буква столбца заменяется его номером.
        """
        if position is None:
            position = (None, None)
        if not isinstance(position, tuple) or len(position) != 2:
            raise TypeError(
                "ExcelWorker.resolve_position(): ожидалась пара (строка, столбец)"
            )

        row, column = position
        if isinstance(column, str):
            column = cls.column_index(column) + 1

        for value in (row, column, default):
            if value is None:
                continue
            if type(value) is not int:
                raise TypeError(
                    "ExcelWorker.resolve_position(): координаты должны быть целыми числами"
                )
            if value < 1:
                raise ValueError(
                    "ExcelWorker.resolve_position(): нумерация начинается с 1"
                )

        return (
            default if row is None else row,
            default if column is None else column,
        )

    @classmethod
    def resolve_area(
            cls,
            area: ExcelArea | None = None,
    ) -> tuple[int, int, int | None, int | None]:
        """Подготавливает включительные границы прямоугольной области.

        Вход:
            area — верхний левый и нижний правый углы либо None
                   для всего листа. Координаты отсчитываются с единицы.

        Выход:
            Кортеж (min_row, min_col, max_row, max_col).
            Пропущенные начальные границы равны единице,
            конечные остаются открытыми.
        """
        if area is None:
            return 1, 1, None, None
        if not isinstance(area, tuple) or len(area) != 2:
            raise TypeError("ExcelWorker.resolve_area(): ожидалась пара координат")

        start, end = area
        min_row, min_col = cls.resolve_position(start, default=1)
        max_row, max_col = cls.resolve_position(end)

        if max_row is not None and max_row < min_row:
            raise ValueError(
                "ExcelWorker.resolve_area(): конечная строка меньше начальной"
            )
        if max_col is not None and max_col < min_col:
            raise ValueError(
                "ExcelWorker.resolve_area(): конечный столбец меньше начального"
            )
        return min_row, min_col, max_row, max_col

    @classmethod
    def resolve_columns(
            cls,
            columns: Mapping[str, str | int],
            fields: Sequence[str] | None = None,
            bounds: ColumnBounds | None = None,
    ) -> dict[str, int]:
        """Подготавливает соответствие полей индексам столбцов.

        Вход:
            columns — словарь вида
                      {имя поля: буква или индекс столбца}.
            fields — имя поля либо последовательность полей
                     в требуемом порядке. None — все поля.
            bounds — границы столбцов области с единицы либо None
                     для всего листа.

        Выход:
            Словарь индексов с нуля относительно начала области.

        Исключения:
            KeyError — запрошено неизвестное поле.
            TypeError — некорректный тип аргумента.
            ValueError — некорректный столбец или выход за границы области.

        Роль:
            Однократно подготавливает расположение столбцов
            перед массовой обработкой строк.
        """
        if isinstance(fields, str):
            fields = (fields,)

        selected = columns if fields is None else fields
        return {
            field: cls.column_index(columns[field], bounds)
            for field in selected
        }

    @staticmethod
    def get_value(
            row: Sequence,
            column: int,
            default=None,
    ):
        """Возвращает значение по индексу столбца.

        Вход:
            row — последовательность значений строки.
            column — индекс столбца с нуля.
            default — значение при отсутствии столбца в строке.

        Выход:
            Исходное значение ячейки либо default.

        Роль:
            Обеспечивает безопасное чтение строк
            различной длины без изменения типов данных.
        """
        if 0 <= column < len(row):
            return row[column]

        return default

    @staticmethod
    def is_empty(value) -> bool:
        """Проверяет отсутствие содержимого ячейки.

        Вход:
            value — исходное значение ячейки.

        Выход:
            True — значение отсутствует, является пустой
                   строкой либо содержит только пробельные символы.
            False — значение содержит данные, включая 0 и False.
        """
        return (
            value is None
            or isinstance(value, str) and not value.strip()
        )

    @staticmethod
    def to_str(value) -> str:
        """Приводит значение ячейки к строке без краевых пробелов.

        Выход:
            Для None — пустая строка. Числа и логические значения
            сохраняются в текстовом представлении.
        """
        return str(value).strip() if value is not None else ""

    @classmethod
    def extract_values(
            cls,
            row: Sequence,
            indices: Iterable[int],
            default=None,
    ) -> tuple:
        """Извлекает значения указанных столбцов строки.

        Вход:
            row — исходная последовательность значений.
            indices — подготовленные индексы столбцов с нуля.
            default — значение для отсутствующих столбцов.

        Выход:
            Кортеж значений в порядке переданных индексов.

        Роль:
            Подготавливает данные для распаковки,
            дальнейших вычислений или записи в таблицу.
            Исходные типы значений сохраняются.
        """
        return tuple(
            cls.get_value(row, index, default)
            for index in indices
        )

    @classmethod
    def extract_row(
            cls,
            row: Sequence,
            columns: Mapping[str, int],
            default=None,
    ) -> dict:
        """Извлекает именованные значения строки.

        Вход:
            row — исходная последовательность значений.
            columns — подготовленное соответствие
                      {имя поля: индекс столбца}.
            default — значение для отсутствующих столбцов.

        Выход:
            Словарь {имя поля: исходное значение}.

        Роль:
            Предоставляет именованный доступ к выбранным
            данным независимо от их расположения в таблице.
        """
        return {
            field: cls.get_value(row, index, default)
            for field, index in columns.items()
        }

    @staticmethod
    def _prepare_values(
            expected,
            normalizer: Callable | None,
            matcher: Callable | None,
    ) -> set | frozenset | tuple:
        """Подготавливает одно или несколько искомых значений.

        Выход:
            Для точного сравнения — множество, для пользовательского
            матчера — кортеж. Строка считается одним значением.

        Роль:
            Нормализует искомые значения при подготовке условия.
            Готовое множество для точного поиска без нормализации
            используется без копирования.
        """
        if not isinstance(expected, (list, tuple, set, frozenset)):
            expected = (expected,)

        if normalizer is not None:
            expected = (normalizer(value) for value in expected)

        if matcher is not None:
            return tuple(expected)
        if isinstance(expected, (set, frozenset)):
            return expected
        return frozenset(expected)

    @staticmethod
    def resolve_filters(
            filters: ExcelFilters | None = None,
    ) -> tuple[Mapping | None, Mapping | None]:
        """Разделяет обязательные и исключающие условия.

        Вход:
            filters — словарь обязательных условий, пара
                      (include, exclude) либо None.

        Выход:
            Пара групп с None вместо отсутствующей группы.
        """
        match filters:
            case None:
                return None, None
            case Mapping():
                return filters, None
            case tuple() if len(filters) == 2:
                if all(item is None or isinstance(item, Mapping) for item in filters):
                    return filters

        raise TypeError(
            "ExcelWorker.resolve_filters(): ожидался словарь "
            "или пара (include, exclude)"
        )

    @classmethod
    def prepare_filters(
            cls,
            columns: Mapping[str, str | int],
            filters: Mapping | None = None,
            normalizers: Mapping[str, Callable] | None = None,
            matchers: Mapping[str, Callable] | None = None,
            logger=None,
            *,
            bounds: ColumnBounds | None = None,
    ) -> tuple[_PreparedFilter, ...]:
        """Подготавливает группу условий отбора или исключения.

        Вход:
            columns — соответствие полей столбцам.
            filters — соответствие полей искомым значениям.
            normalizers — функции нормализации по полям.
            matchers — функции сравнения по полям.
            logger — логгер для диагностики неизвестного поля.
            bounds — границы столбцов области с единицы либо None
                     для всего листа.

        Выход:
            Кортеж условий в порядке их объявления.
            При отсутствии условий — пустой кортеж.

        Роль:
            До обхода строк определяет индексы столбцов
            и подготавливает искомые значения для каждого поля.
        """
        if not filters:
            return ()

        normalizers = normalizers or {}
        matchers = matchers or {}
        prepared = []

        for field, expected in filters.items():
            if field not in columns:
                if logger is not None:
                    logger.debug(
                        f"ExcelWorker.prepare_filters: "
                        f"неизвестное поле фильтрации '{field}'"
                    )
                raise KeyError(
                    f"Неизвестное поле фильтрации: {field}"
                )

            index = cls.column_index(columns[field], bounds)
            normalizer = normalizers.get(field)
            matcher = matchers.get(field)

            if normalizer is not None and not callable(normalizer):
                raise TypeError(
                    f"Нормализатор поля '{field}' "
                    f"должен быть вызываемым объектом"
                )
            if matcher is not None and not callable(matcher):
                raise TypeError(
                    f"Матчер поля '{field}' "
                    f"должен быть вызываемым объектом"
                )

            prepared.append(_PreparedFilter(
                field=field,
                index=index,
                values=cls._prepare_values(expected, normalizer, matcher),
                normalizer=normalizer,
                matcher=matcher,
            ))

        return tuple(prepared)

    @staticmethod
    def _matches_prepared(
            value,
            values: set | frozenset | tuple,
            normalizer: Callable | None,
            matcher: Callable | None,
    ) -> bool:
        """Сравнивает значение ячейки с подготовленными значениями.

        Роль:
            Нормализует только проверяемое значение. При использовании
            матчера завершает поиск после первого совпадения.
        """
        if not values:
            return False
        if normalizer is not None:
            value = normalizer(value)
        if matcher is None:
            return value in values
        return any(matcher(value, expected) for expected in values)

    @classmethod
    def matches(
            cls,
            value,
            values,
            normalizer: Callable | None = None,
            matcher: Callable | None = None,
    ) -> bool:
        """Проверяет соответствие значения одному из искомых.

        Вход:
            value — проверяемое значение.
            values — одно значение либо list, tuple, set, frozenset.
            normalizer — функция нормализации обеих сторон сравнения.
            matcher — функция сравнения (проверяемое, искомое).

        Выход:
            True при совпадении хотя бы с одним значением.
            По умолчанию строки сравниваются целиком.
        """
        prepared = cls._prepare_values(values, normalizer, matcher)
        return cls._matches_prepared(value, prepared, normalizer, matcher)

    @classmethod
    def matches_all(
            cls,
            row: Sequence,
            conditions: tuple[_PreparedFilter, ...],
            *,
            on_mismatch: Callable[[Sequence, str, object], None] | None = None,
    ) -> bool:
        """Проверяет выполнение всех подготовленных условий для строки.

        Вход:
            row — последовательность значений строки.
            conditions — результат prepare_filters().
            on_mismatch — обработчик первого несовпадения. Получает
                          исходную строку, имя поля и значение ячейки
                          до нормализации.

        Выход:
            True при выполнении всех условий или отсутствии ограничений.
            При первом несовпадении возвращает False.
        """
        for condition in conditions:
            value = cls.get_value(row, condition.index)
            if not cls._matches_prepared(
                    value,
                    condition.values,
                    condition.normalizer,
                    condition.matcher,
            ):
                if on_mismatch is not None:
                    on_mismatch(row, condition.field, value)
                return False
        return True

    @classmethod
    def is_excluded(
            cls,
            row: Sequence,
            exclude: tuple[_PreparedFilter, ...],
            *,
            on_excluded: Callable[[Sequence], None] | None = None,
    ) -> bool:
        """Проверяет, нужно ли исключить строку.

        Вход:
            row — последовательность значений строки.
            exclude — подготовленные условия исключения.
            on_excluded — обработчик, получающий исключённую строку.

        Выход:
            True при совпадении всех условий исключения.
            Пустая группа условий не исключает строки.
        """
        if not exclude or not cls.matches_all(row, exclude):
            return False

        if on_excluded is not None:
            on_excluded(row)
        return True

    @classmethod
    def matches_row(
            cls,
            row: Sequence,
            filters: tuple[_PreparedFilter, ...] = (),
            exclude: tuple[_PreparedFilter, ...] = (),
            *,
            on_mismatch: Callable[[Sequence, str, object], None] | None = None,
            on_excluded: Callable[[Sequence], None] | None = None,
    ) -> bool:
        """Проверяет строку по условиям отбора и исключения.

        Вход:
            row — последовательность значений строки.
            filters — обязательные условия из prepare_filters().
            exclude — условия исключения из prepare_filters().
            on_mismatch — получает строку, имя поля и исходное значение
                          при первом невыполненном обязательном условии.
            on_excluded — получает строку при совпадении всех условий
                          исключения после успешного отбора.

        Выход:
            True, если строка прошла отбор и не подлежит исключению.
            Без условий пропускает все строки.
        """
        if filters and not cls.matches_all(
                row, filters, on_mismatch=on_mismatch,
        ):
            return False
        return not cls.is_excluded(row, exclude, on_excluded=on_excluded)

    @staticmethod
    def find_header_geometric(sheet, max_rows: int = 50,
                              max_cols: int = 50,
                              min_headers: int = 2) -> tuple:
        """Ищет строку заголовков геометрическим проходом 50×50.

        Вход:
            sheet — лист openpyxl или адаптер XlsReader/CsvReader.
            max_rows — глубина поиска.
            max_cols — ширина поиска.
            min_headers — минимум заголовков с данными ниже.

        Выход:
            (row_index, headers) — 1-based номер строки и
            dict {0-based индекс столбца: текст заголовка}.
            (None, None) — если таблица не найдена.

        Роль:
            Fallback, когда поиск по известным заголовкам не дал
            результата. Не знает про УПД: возвращает найденные
            заголовки как есть. Доменный слой сам сопоставит их
            с известными полями.
        """
        row_limit = min(sheet.max_row, max_rows)
        col_limit = min(sheet.max_column, max_cols)
        if row_limit <= 0 or col_limit <= 0:
            return None, None

        rows = []
        for row in sheet.iter_rows(
                min_row=1, max_row=row_limit, values_only=True):
            rows.append(list(row[:col_limit]))

        for start_row in range(row_limit):
            for start_col in range(col_limit):
                if not ExcelWorker._cell_has_value(
                        rows, start_row, start_col):
                    continue

                top_row, top_col = ExcelWorker._shift_header_start(
                    rows, start_row, start_col,
                )
                header_row, headers = (
                    ExcelWorker._collect_geometric_headers(
                        rows, top_row, top_col,
                        row_limit, col_limit,
                    )
                )
                if (
                        header_row is not None
                        and len(headers) >= min_headers
                ):
                    return header_row + 1, headers

        return None, None

    @staticmethod
    def _cell_has_value(rows, row_index: int,
                        col_index: int) -> bool:
        """Проверяет, что ячейка существует и не пуста."""
        if row_index < 0 or col_index < 0:
            return False
        if row_index >= len(rows):
            return False
        row = rows[row_index]
        if col_index >= len(row):
            return False
        value = row[col_index]
        return not ExcelWorker.is_empty(value)

    @staticmethod
    def _shift_header_start(rows, row_index: int,
                            col_index: int) -> tuple:
        """Сдвигает стартовую ячейку вверх и влево до края блока."""
        while True:
            moved = False
            if row_index > 0 and ExcelWorker._cell_has_value(
                    rows, row_index - 1, col_index):
                row_index -= 1
                moved = True
            elif col_index > 0 and ExcelWorker._cell_has_value(
                    rows, row_index, col_index - 1):
                col_index -= 1
                moved = True
            if not moved:
                return row_index, col_index

    @staticmethod
    def _collect_geometric_headers(rows, row_index: int,
                                   col_index: int,
                                   row_limit: int,
                                   col_limit: int) -> tuple:
        """Собирает заголовки вправо, пока не кончится блок."""
        headers = {}
        current_col = col_index
        while current_col < col_limit:
            if not ExcelWorker._cell_has_value(
                    rows, row_index, current_col):
                break
            if ExcelWorker._has_data_below(
                    rows, row_index, current_col, row_limit):
                headers[current_col] = str(
                    rows[row_index][current_col]
                ).strip()
            current_col += 1
        if not headers:
            return None, {}
        return row_index, headers

    @staticmethod
    def _has_data_below(rows, row_index: int,
                        col_index: int, row_limit: int) -> bool:
        """Проверяет, есть ли непустые данные ниже заголовка."""
        for check_row in range(row_index + 1, row_limit):
            if ExcelWorker._cell_has_value(
                    rows, check_row, col_index):
                return True
        return False

    @staticmethod
    def header_index(variants: Mapping, normalize=str.casefold) -> dict:
        """Собирает индекс нормализованных названий заголовков по полям.

        Вход:
            variants — поле и допустимое название или набор названий.
            normalize — преобразование текста после удаления краевых пробелов.
        """
        lookup = {}
        for field, names in variants.items():
            if isinstance(names, str):
                names = (names,)
            for name in names:
                key = normalize(str(name).strip())
                if key:
                    lookup[key] = field
        return lookup

    @staticmethod
    def find_columns(row, lookup, normalize=str.casefold, *, strict=False):
        """Сопоставляет заголовки одной строки с индексами с нуля.

        Роль:
            По умолчанию сохраняет первое совпадение. В строгом режиме
            исключает поля с несколькими подходящими столбцами.
        """
        found = {}
        ambiguous = set()
        for index, value in enumerate(row):
            if value is None:
                continue
            field = lookup.get(normalize(str(value).strip()))
            if field is None:
                continue
            if strict and field in found:
                ambiguous.add(field)
            found.setdefault(field, index)
        for field in ambiguous:
            found.pop(field)
        return found

    @classmethod
    def validate_columns(cls, row, columns, variants, normalize=str.casefold):
        """Проверяет ожидаемые заголовки на заданных позициях одной строки.

        Выход:
            True, если каждое указанное поле найдено на своей позиции.
        """
        lookup = cls.header_index(variants, normalize)
        for field, index in cls.resolve_columns(columns).items():
            value = cls.get_value(row, index)
            if value is None or lookup.get(normalize(str(value).strip())) != field:
                return False
        return True

    @staticmethod
    def delete_rows(sheet, indices: Iterable[int]) -> int:
        """Удаляет строки по физическим номерам с единицы и возвращает их число.

        Роль:
            Проверяет номера до изменения листа. Объединяет смежные строки
            в диапазоны и удаляет их снизу вверх без сохранения книги.
        """
        limit = sheet.max_row
        numbers = set()
        for number in indices:
            if type(number) is not int or not 1 <= number <= limit:
                raise ValueError(f"Недопустимый номер строки: {number}")
            numbers.add(number)

        ordered = iter(sorted(numbers, reverse=True))
        end = start = next(ordered, None)
        if start is None:
            return 0
        for number in ordered:
            if number != start - 1:
                sheet.delete_rows(start, end - start + 1)
                end = number
            start = number
        sheet.delete_rows(start, end - start + 1)
        return len(numbers)

    @staticmethod
    def column_order(width: int, positions: Mapping[int, int]) -> tuple[int, ...]:
        """Строит порядок исходных индексов для заданных позиций с нуля.

        Вход:
            positions — целевой индекс и соответствующий исходный индекс.
            Неуказанные столбцы сохраняются, вытесненные занимают свободные места.
        """
        if len(set(positions.values())) != len(positions):
            raise ValueError("Повтор исходного столбца")
        order = list(range(width))
        current = order.copy()
        for target, source in positions.items():
            if not (0 <= source < width and 0 <= target < width):
                raise ValueError("Столбец вне диапазона")
            index = current[source]
            displaced = order[target]
            order[target], order[index] = source, displaced
            current[source], current[displaced] = target, index
        return tuple(order)
