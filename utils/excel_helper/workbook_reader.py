"""Универсальные инструменты чтения табличных данных.

Роль:
    Последовательное чтение ячеек, строк и заголовков.
    Обработку значений выполняет ExcelWorker.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import closing
from typing import TypedDict, Unpack

from utils.log_tools.log_composer import LogComposer

from .excel_worker import ExcelArea, ExcelFilters, ExcelWorker


class _ReadOptions(TypedDict, total=False):
    """Параметры отбора, представления и учёта строк."""

    fields: Sequence[str] | None
    area: ExcelArea | None
    filters: ExcelFilters | None
    normalizers: Mapping[str, Callable] | None
    matchers: Mapping[str, Callable] | None
    with_index: bool
    default: object
    logger: object
    stats: object
    counters: dict | None
    detail_fields: Sequence[str] | None


class WorkbookReader:
    """Универсальный инструмент чтения табличных данных.

    Роль:
        Предоставляет последовательный доступ к данным
        открытого листа или совместимого адаптера.
        Управление временем жизни книги остаётся
        за вызывающим кодом.
    """

    @classmethod
    def iter_cells(
            cls,
            sheet,
            *,
            area: ExcelArea | None = None,
            skip_empty: bool = True,
            with_index: bool = False,
            logger=None,
            stats=None,
            counters: dict | None = None,
    ) -> Iterator:
        """Последовательно возвращает значения ячеек листа.

        Вход:
            sheet — открытый лист или совместимый адаптер.
            area — верхний левый и нижний правый углы области.
                   Например, ((2, "C"), (100, "H")) для C2:H100.
                   None — весь лист.
            skip_empty — пропускать пустые значения.
            with_index — возвращать координаты ячейки.
            logger — логгер для вывода статистики.
            stats — объект накопления статистики.
            counters — соответствие временных показателей
                       накопительным счётчикам вызывающего кода.

        Выход:
            Генератор исходных значений ячеек.
            При with_index=True выдаёт тройки
            (номер строки, номер столбца, значение).
            Нумерация начинается с единицы, границы включительные.

        Роль:
            Публикует сводку после полного обхода. Освобождает
            временную группу также при ошибке или закрытии генератора.
        """
        min_row, min_col, max_row, max_col = ExcelWorker.resolve_area(area)

        if stats is not None:
            prefix, keys = stats.prepare_keys(
                prefix=cls.__name__,
                labels={
                    "cells_read": ["Просмотрено ячеек"],
                    "cells_empty": ["Пустых ячеек"],
                    "cells_yielded": ["Получено значений"],
                },
                counters=counters,
            )

        try:
            for row_idx, row in enumerate(
                    sheet.iter_rows(
                        min_row=min_row,
                        max_row=max_row,
                        min_col=min_col,
                        max_col=max_col,
                        values_only=True,
                    ),
                    start=min_row,
            ):
                for col_idx, value in enumerate(row, start=min_col):
                    if stats is not None:
                        stats.inc(keys["cells_read"])

                    if ExcelWorker.is_empty(value):
                        if stats is not None:
                            stats.inc(keys["cells_empty"])
                        if skip_empty:
                            continue

                    if stats is not None:
                        stats.inc(keys["cells_yielded"])

                    if with_index:
                        yield row_idx, col_idx, value
                    else:
                        yield value

            if stats is not None:
                LogComposer.stats_info(
                    logger, stats, prefix,
                    title="Результаты чтения ячеек:",
                )
        finally:
            if stats is not None:
                stats.drop_prefix(prefix)

    @classmethod
    def iter_rows(
            cls, sheet, columns: Mapping[str, str | int],
            **options: Unpack[_ReadOptions],
    ) -> Iterator[dict | tuple[int, dict]]:
        """Выдаёт словари полей, при with_index=True — пары (номер, словарь).

        Вход:
            columns — абсолютные столбцы листа. Параметры отбора,
            диапазона и статистики описаны в _iter_data().
        """
        return cls._iter_data(sheet, columns, as_dict=True, **options)

    @classmethod
    def iter_values(
            cls, sheet, columns: Mapping[str, str | int],
            **options: Unpack[_ReadOptions],
    ) -> Iterator[tuple]:
        """Выдаёт кортежи в порядке fields, при with_index=True — с номером.

        Вход:
            columns — абсолютные столбцы листа. Параметры отбора,
            диапазона и статистики описаны в _iter_data().
        """
        return cls._iter_data(sheet, columns, as_dict=False, **options)

    @classmethod
    def _iter_data(
            cls, sheet, columns, *, as_dict, fields=None, area=None,
            filters=None, normalizers=None, matchers=None, with_index=False,
            default=None, logger=None, stats=None, counters=None,
            detail_fields=None,
    ) -> Iterator:
        """Подготавливает выборку и обходит лист один раз.

        Вход:
            fields — возвращаемые поля, по умолчанию все.
            area — включительные углы области с единицы.
            filters — условия либо пара (обязательные, исключающие).
            normalizers, matchers — функции по полям для обеих групп.
            default — значение для отсутствующей позиции в короткой строке.
            stats, counters — объект статистики и связи с общими счётчиками.
            detail_fields — поля для подсчёта значений первого несовпадения.

        Выход:
            Словари или кортежи исходных значений. При with_index=True
            первым элементом пары идёт физический номер строки листа.
        """
        first, left, last, right = ExcelWorker.resolve_area(area)
        bounds = (left, right)
        selected = ExcelWorker.resolve_columns(columns, fields, bounds)
        if as_dict:
            extract = ExcelWorker.extract_row
            selection = selected
        else:
            extract = ExcelWorker.extract_values
            order = selected if fields is None or isinstance(fields, str) else fields
            selection = tuple(selected[field] for field in order)

        include, exclude = ExcelWorker.resolve_filters(filters)
        required = ExcelWorker.prepare_filters(
            columns, include, normalizers, matchers, logger, bounds=bounds,
        )
        excluded = ExcelWorker.prepare_filters(
            columns, exclude, normalizers, matchers, logger, bounds=bounds,
        )

        def on_mismatch(row, field, value):
            """Учитывает только первую причину отклонения."""
            stats.inc(keys["rows_rejected"])
            stats.inc(keys[by_field[field]])
            if field in details:
                counts = details[field]
                counts[value] = counts.get(value, 0) + 1

        def on_excluded(row):
            """Учитывает совпадение всей группы исключений."""
            stats.inc(keys["rows_excluded"])

        if stats is not None:
            labels = {
                "rows_read": ["Прочитано строк"],
                "rows_rejected": ["Отклонено строк"],
                "rows_excluded": ["Исключено строк"],
                "rows_yielded": ["Отобрано строк"],
            }
            by_field = {
                condition.field: f"rejected_{i}"
                for i, condition in enumerate(required)
            }
            for field, key in by_field.items():
                labels[key] = [f"Отклонено по полю «{field}»"]

            if isinstance(detail_fields, str):
                detail_fields = (detail_fields,)
            details = {field: {} for field in detail_fields or ()}
            unknown = details.keys() - by_field.keys()
            if unknown:
                raise KeyError(f"Нет обязательных условий для полей {sorted(unknown)}")
            prefix, keys = stats.prepare_keys(cls.__name__, labels, counters)

        try:
            rows = sheet.iter_rows(
                min_row=first, max_row=last, min_col=left, max_col=right,
                values_only=True,
            )
            for number, row in enumerate(rows, start=first):
                if stats is not None:
                    stats.inc(keys["rows_read"])
                if (required or excluded) and not ExcelWorker.matches_row(
                        row, required, excluded,
                        on_mismatch=on_mismatch if stats is not None else None,
                        on_excluded=on_excluded if stats is not None else None,
                ):
                    continue
                data = extract(row, selection, default)
                if stats is not None:
                    stats.inc(keys["rows_yielded"])
                yield (number, data) if with_index else data

            if stats is not None:
                LogComposer.stats_info(
                    logger, stats, prefix, title="Результаты чтения строк:",
                    details=details,
                )
        finally:
            if stats is not None:
                stats.drop_prefix(prefix)

    @classmethod
    def read_mapping(
            cls, sheet, columns, key: str, value: str, *,
            duplicates: str = "last", area=None, filters=None,
            normalizers=None, matchers=None, logger=None, stats=None,
            counters=None, detail_fields=None,
    ) -> dict:
        """Собирает соответствие двух полей после отбора строк.

        Вход:
            duplicates — first оставляет первое значение, last — последнее,
                         error вызывает ValueError с номером повторной строки.
        Выход:
            Словарь исходных значений. Пустые ключи пропускаются.
        """
        if duplicates not in ("first", "last", "error"):
            raise ValueError(f"Неизвестный режим повторов: {duplicates}")
        result = {}
        fields = (key,) if key == value else (key, value)
        with closing(cls.iter_values(
                sheet, columns, fields=fields, with_index=True,
                area=area, filters=filters, normalizers=normalizers,
                matchers=matchers, logger=logger, stats=stats,
                counters=counters, detail_fields=detail_fields,
        )) as rows:
            for number, values in rows:
                name = values[0]
                if ExcelWorker.is_empty(name):
                    continue
                if name in result:
                    match duplicates:
                        case "first":
                            continue
                        case "error":
                            raise ValueError(f"Повтор ключа поля '{key}' в строке {number}")
                result[name] = values[-1]
        return result

    @classmethod
    def find_rows(
            cls, sheet, columns, *, filters, area=None,
            normalizers=None, matchers=None, logger=None, stats=None,
            counters=None, detail_fields=None,
    ) -> list[int]:
        """Возвращает физические номера отобранных строк без изменения листа.

        Роль:
            Возвращаемые поля не запрашиваются. Номера можно передать
            в ExcelWorker.delete_rows() после завершения чтения.
        """
        return [
            number for number, _ in cls.iter_values(
                sheet, columns, fields=(), with_index=True, area=area,
                filters=filters, normalizers=normalizers, matchers=matchers,
                logger=logger, stats=stats, counters=counters,
                detail_fields=detail_fields,
            )
        ]

    @classmethod
    def delete_matching_rows(cls, sheet, columns, *, filters, **options) -> int:
        """Находит и удаляет строки редактируемого листа без сохранения книги.

        Пустые условия запрещены, чтобы случайно не удалить весь диапазон.
        Параметры выборки и статистики передаются в find_rows().
        """
        if not any(ExcelWorker.resolve_filters(filters)):
            raise ValueError("Для удаления нужны условия отбора")
        numbers = cls.find_rows(sheet, columns, filters=filters, **options)
        return ExcelWorker.delete_rows(sheet, numbers)

    @staticmethod
    def read_headers(sheet, columns, fields=None, *, header_row=1) -> tuple:
        """Возвращает исходные заголовки в порядке запрошенных полей.

        Выход:
            Кортеж значений. Отсутствующая позиция даёт None.
        """
        selected = ExcelWorker.resolve_columns(columns, fields)
        if not selected:
            return ()
        if type(header_row) is not int or header_row < 1:
            raise ValueError("Номер строки заголовков должен быть положительным")
        rows = sheet.iter_rows(
            min_row=header_row, max_row=header_row, values_only=True,
        )
        return ExcelWorker.extract_values(next(rows, ()), selected.values())

    @staticmethod
    def find_header_row_and_columns(
            sheet, header_variants, *, max_rows=15, max_cols=20,
            min_score=2, required_fields=None, early_exit_pairs=(),
            normalize_func=None, strict=False,
    ) -> tuple:
        """Ищет заголовки в первых строках за один проход по листу.

        Вход:
            header_variants — поле и допустимые заголовки.
            required_fields — обязательные поля, по умолчанию нет.
            min_score — минимум распознанных полей.
            early_exit_pairs — пары для досрочного завершения поиска.
            strict — исключать неоднозначные поля.

        Выход:
            Номер строки с единицы и индексы с нуля либо (None, None).
            При равенстве оценок сохраняется первая подходящая строка.
        """
        normalize = normalize_func or str.lower
        lookup = ExcelWorker.header_index(header_variants, normalize)
        required = set(required_fields or ())
        best_row, best = None, {}
        limit = min(max_rows, sheet.max_row) if sheet.max_row is not None else max_rows
        if limit < 1:
            return None, None
        rows = sheet.iter_rows(
            min_row=1, max_row=limit, values_only=True,
        )
        for number, row in enumerate(rows, start=1):
            found = ExcelWorker.find_columns(
                row[:max_cols], lookup, normalize, strict=strict,
            )
            if len(found) < min_score or not required.issubset(found):
                continue
            if any(a in found and b in found for a, b in early_exit_pairs):
                return number, found
            if len(found) > len(best):
                best_row, best = number, found
                if len(best) == len(header_variants):
                    break
        return best_row, best or None
