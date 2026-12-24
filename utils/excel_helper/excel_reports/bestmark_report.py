"""Схема BestMark и операции над открытым листом отчёта."""

from ..excel_worker import ExcelWorker
from ..workbook_reader import WorkbookReader


class BestMarkReport:
    """Определяет столбцы по первой строке один раз. Книгой управляет вызывающий код."""

    @staticmethod
    def columns() -> dict:
        """Возвращает стандартные индексы с нуля в порядке полей отчёта."""
        return {field: index for index, field in enumerate(BestMarkReport.header_variants())}

    @staticmethod
    def header_variants() -> dict:
        """Возвращает заголовки исходного отчёта и поддерживаемые варианты."""
        return {
            "number": "№",
            "kiz": ("КИ (код идентификации)", "КИЗ"),
            "verification": "Ключ и код проверки",
            "status": "Статус",
            "extended_status": "Расширенный статус",
            "product_name": "Наименование (Pr3)",
            "brand": "Брэнд (4)",
            "gtin": "ГТИН (5)",
            "emission_type": "Тип эмиссии",
            "turnover_type": "Вид оборота",
            "packaging": "Упаковка",
            "owner_company": "Владелец (9)",
            "owner_inn": "ИНН владельца (10)",
            "manufacturer": "Производитель (11)",
            "manufacturer_inn": "ИНН производителя (12)",
            "emission_date": "Дата эмиссии",
            "tnved": "ТН ВЭД 10 (14)",
            "document": "Разрешительный документ",
            "document_number": "№ разрешительного документа",
            "document_date": "Дата РД",
            "product_group": "ТГ",
            "expiration": "Срок годности",
            "attachments": "Вложения",
            "withdrawn": "Выбыл не от владельца",
        }

    def __init__(self, sheet):
        """Запоминает исходные заголовки и доступные поля без чтения данных."""
        self.sheet = sheet
        self.headers = next(sheet.iter_rows(max_row=1, values_only=True), ())
        variants = self.header_variants()
        standard = self.columns()
        if len(self.headers) == len(standard) and ExcelWorker.validate_columns(
                self.headers, standard, variants,
        ):
            self._columns = standard
        else:
            lookup = ExcelWorker.header_index(variants)
            found = ExcelWorker.find_columns(self.headers, lookup, strict=True)
            self._columns = {key: found[key] for key in variants if key in found}

    def resolve_columns(self, fields=None) -> dict:
        """Возвращает позиции запрошенных полей. Пропуски и дубли не угадывает."""
        if fields is None:
            return self._columns.copy()
        if isinstance(fields, str):
            fields = (fields,)
        absent = set(fields).difference(self._columns)
        if absent:
            raise KeyError(f"Отсутствуют или неоднозначны поля BestMark {sorted(absent)}")
        return ExcelWorker.resolve_columns(self._columns, fields)

    def read_headers(self, fields=None) -> tuple:
        """Извлекает исходные названия в заданном порядке из кэша первой строки."""
        return ExcelWorker.extract_values(self.headers, self.resolve_columns(fields).values())

    @staticmethod
    def _area(area):
        """Ограничивает область строками данных, исключая шапку."""
        first, left, last, right = ExcelWorker.resolve_area(area)
        if last is not None and last < 2:
            raise ValueError("Область содержит только заголовок BestMark")
        return ((max(first, 2), left), (last, right))

    def iter_rows(self, fields=None, *, area=None, **options):
        """Выдаёт словари по полям BestMark с параметрами WorkbookReader."""
        return WorkbookReader.iter_rows(
            self.sheet, self._columns, fields=fields, area=self._area(area), **options,
        )

    def iter_values(self, fields=None, *, area=None, **options):
        """Выдаёт кортежи исходных значений с параметрами WorkbookReader."""
        return WorkbookReader.iter_values(
            self.sheet, self._columns, fields=fields, area=self._area(area), **options,
        )

    def read_mapping(self, key, value, *, area=None, **options) -> dict:
        """Собирает соответствие двух полей с заданной политикой повторов."""
        return WorkbookReader.read_mapping(
            self.sheet, self._columns, key, value, area=self._area(area), **options,
        )

    def find_rows(self, filters, *, area=None, **options) -> list[int]:
        """Находит физические номера строк по условиям включения и исключения."""
        return WorkbookReader.find_rows(
            self.sheet, self._columns, filters=filters, area=self._area(area), **options,
        )

    def delete_rows(self, indices) -> int:
        """Удаляет строки данных по номерам, защищая заголовок."""
        numbers = tuple(indices)
        if 1 in numbers:
            raise ValueError("Нельзя удалить заголовок BestMark")
        return ExcelWorker.delete_rows(self.sheet, numbers)

    def delete_matching_rows(self, filters, *, area=None, **options) -> int:
        """Удаляет строки данных по условиям без сохранения файла."""
        return WorkbookReader.delete_matching_rows(
            self.sheet, self._columns, filters=filters, area=self._area(area), **options,
        )
