"""
Сервис обработки файла для УПД.

Содержит UpdXmlFileProcessorService:
    process — открыть файл, найти заголовки, собрать FileProcessResult.

Роль в программе:
    Тонкий оркестратор. Разбор заголовков, очистка КИЗов,
    артикулы, НДС, цена и количество — в UpdXmlFileUtils.
    Диалоги не открывает: получает колбэки от окна.
"""

from pathlib import Path
from typing import Optional

from models.upd_xml_file_models import FileProcessResult
from utils.documents.upd_xml_file_utils import UpdXmlFileUtils
from utils.excel_helper import ExcelHelper, WorkbookOpener

class UpdXmlFileProcessorService:
    """Оркестратор обработки файла для УПД."""

    MAX_HEADER_ROWS = 50
    MAX_HEADER_COLS = 50
    MIN_HEADERS = 2
    GEOMETRIC_MIN_HEADERS = 1

    @classmethod
    def process(cls, file_path, default_vat=None,
                ask_sheet=None, ask_confirm=None,
                ask_mapping=None, ask_vat=None,
                ask_manual_articles=None,
                ask_manual_prices=None) -> FileProcessResult:
        """Обрабатывает файл и возвращает результат.

        Вход:
            file_path — путь к Excel-файлу.
            default_vat — НДС из сервисного окна.
            ask_sheet — callable(sheet_names) -> str | None.
            ask_confirm — callable(message) -> bool.
            ask_mapping — callable(unknown, known_fields)
                          -> dict[str, int] | None.
            ask_vat — callable(values, default_vat) -> int | None.
            ask_manual_articles — callable(names)
                                  -> dict[str, str] | None.
            ask_manual_prices — callable(names)
                                -> dict[str, str] | None.

        Выход:
            FileProcessResult.

        Роль:
            Колбэки — единственная связь с UI. Если колбэк
            не передан, сервис либо использует безопасный
            дефолт, либо останавливается с ValueError.
        """
        workbook = WorkbookOpener.open(
            file_path,
            logger=None,
            description="файл УПД",
            read_only=True,
        )
        if workbook is None:
            raise ValueError(
                f"Не удалось открыть файл: {Path(file_path).name}"
            )

        try:
            sheet, sheet_name = cls._select_sheet(
                workbook, ask_sheet,
            )
            header_row, columns, unknown_count = cls._find_header(
                sheet, ask_confirm, ask_mapping,
            )
            rows = cls._read_rows(sheet, header_row)
            if not rows:
                raise ValueError("В файле нет строк данных")

            vat_rate = cls._resolve_vat(
                rows, columns, default_vat,
                ask_confirm, ask_vat,
            )
            items, manual_articles = cls._apply_manual_articles(
                rows, columns, vat_rate,
                ask_confirm, ask_manual_articles,
            )
            items = cls._apply_manual_prices(
                rows, columns, vat_rate, items,
                manual_articles, ask_confirm,
                ask_manual_prices,
            )
            result = UpdXmlFileUtils.build_result(
                items=items,
                vat_rate=vat_rate,
                source_file=str(Path(file_path)),
            )
            result.sheet_name = sheet_name
            result.header_row = header_row
            result.fields_count = len(columns)
            result.unknown_headers_count = unknown_count
            return result
        finally:
            try:
                workbook.close()
            except Exception:
                pass

    # ---------- Лист ----------

    @classmethod
    def _select_sheet(cls, workbook, ask_sheet=None) -> tuple:
        """Выбирает лист: единственный сразу, иначе спрашивает.

        Выход:
            (sheet, sheet_name).
        """
        sheet_names = list(workbook.sheetnames)
        if not sheet_names:
            raise ValueError("В файле нет листов")

        if len(sheet_names) == 1:
            return workbook.active, sheet_names[0]

        if ask_sheet is None:
            raise ValueError(
                "В файле несколько листов. Нужен выбор листа."
            )

        selected = ask_sheet(sheet_names)
        if not selected or selected not in sheet_names:
            raise ValueError("Лист не выбран")

        if hasattr(workbook, "__getitem__"):
            return workbook[selected], selected
        return workbook.active, selected

    # ---------- Заголовки ----------

    @classmethod
    def _find_header(cls, sheet, ask_confirm=None,
                     ask_mapping=None) -> tuple:
        """Ищет заголовки гибридным способом.

        Выход:
            (row_index, columns, unknown_count).
        """
        row_index, _columns = ExcelHelper.find_header_row_and_columns(
            sheet,
            UpdXmlFileUtils.HEADER_VARIANTS,
            max_rows=cls.MAX_HEADER_ROWS,
            max_cols=cls.MAX_HEADER_COLS,
            min_score=cls.MIN_HEADERS,
            require_name=True,
            allow_single_name=True,
            early_exit_pairs=(),
            normalize_func=UpdXmlFileUtils.normalize_header,
        )

        if row_index is None:
            row_index, header_cells = ExcelHelper.find_header_geometric(
                sheet,
                max_rows=cls.MAX_HEADER_ROWS,
                max_cols=cls.MAX_HEADER_COLS,
                min_headers=cls.GEOMETRIC_MIN_HEADERS,
            )
            if row_index is None:
                raise ValueError("Не найдены заголовки таблицы")
        else:
            header_cells = cls._read_header_cells(
                sheet, row_index, cls.MAX_HEADER_COLS,
            )

        columns, unknown = UpdXmlFileUtils.map_headers(header_cells)
        unknown_count = len(unknown)
        if UpdXmlFileUtils.NAME not in columns:
            raise ValueError("Не найден столбец «Наименование»")

        if unknown and ask_mapping is not None:
            mapped = ask_mapping(
                unknown,
                tuple(UpdXmlFileUtils.HEADER_VARIANTS.keys()),
            )
            if mapped:
                for field, col_index in mapped.items():
                    if (
                            field in UpdXmlFileUtils.HEADER_VARIANTS
                            and field not in columns
                    ):
                        columns[field] = col_index

        if len(columns) < cls.MIN_HEADERS:
            message = (
                "Найден только столбец «Наименование». "
                "Продолжить обработку?"
            )
            if ask_confirm is None:
                raise ValueError(message)
            if not ask_confirm(message):
                raise ValueError(
                    "Обработка отменена: недостаточно заголовков"
                )

        return row_index, columns, unknown_count

    @staticmethod
    def _read_header_cells(sheet, row_index: int,
                           max_cols: int) -> dict:
        """Возвращает {индекс: текст} для строки заголовков."""
        header_row = list(sheet.iter_rows(
            min_row=row_index,
            max_row=row_index,
            values_only=True,
        ))[0]
        cells = {}
        for col_index, value in enumerate(header_row[:max_cols]):
            if value is None:
                continue
            text = str(value).strip()
            if text:
                cells[col_index] = text
        return cells

    @staticmethod
    def _read_rows(sheet, header_row: int) -> list:
        """Читает строки данных ниже заголовков."""
        rows = []
        for row in sheet.iter_rows(
                min_row=header_row + 1, values_only=True):
            if not row:
                continue
            if all(
                    cell is None or not str(cell).strip()
                    for cell in row
            ):
                continue
            rows.append(row)
        return rows

    # ---------- НДС ----------

    @classmethod
    def _resolve_vat(cls, rows, columns: dict,
                     default_vat=None, ask_confirm=None,
                     ask_vat=None) -> Optional[int]:
        """Определяет итоговую ставку НДС."""
        if UpdXmlFileUtils.VAT not in columns:
            return default_vat

        values = []
        for row in rows:
            raw_value = UpdXmlFileUtils.get_cell(
                row, columns, UpdXmlFileUtils.VAT,
            )
            if raw_value is None or not str(raw_value).strip():
                continue
            value, is_valid = UpdXmlFileUtils.resolve_vat(
                raw_value, default_vat,
            )
            if not is_valid:
                raise ValueError(
                    f"Некорректное значение НДС: {raw_value}"
                )
            if value not in values:
                values.append(value)

        if not values:
            return default_vat

        if len(values) > 1:
            if ask_vat is None:
                raise ValueError(
                    "В файле несколько ставок НДС. "
                    "Нужен выбор ставки."
                )
            return ask_vat(values, default_vat)

        file_value = values[0]
        if file_value == default_vat:
            return default_vat

        message = (
            f"В файле указан НДС {cls._vat_text(file_value)}, "
            f"отличный от выбранного "
            f"{cls._vat_text(default_vat)}. Заменить?"
        )
        if ask_confirm is None:
            return default_vat
        if ask_confirm(message):
            return file_value
        return default_vat

    @staticmethod
    def _vat_text(vat_rate) -> str:
        """Возвращает текст ставки НДС."""
        if vat_rate is None:
            return "Без НДС"
        return f"{vat_rate}%"

    # ---------- Артикулы ----------

    @classmethod
    def _apply_manual_articles(cls, rows, columns: dict,
                               vat_rate, ask_confirm=None,
                               ask_manual_articles=None) -> tuple:
        """Собирает items и при необходимости просит артикулы."""
        items = UpdXmlFileUtils.build_items(
            rows, columns, vat_rate,
            use_price_fallback=False,
        )
        missing = [
            item.name for item in items
            if item.article_source
            == UpdXmlFileUtils.ARTICLE_SOURCE_NONE
        ]
        if not missing:
            return items, {}

        message = (
            "Наименования есть, но артикулы не найдены. "
            "Ввести артикулы вручную?"
        )
        if ask_confirm is not None and not ask_confirm(message):
            raise ValueError(
                "Обработка отменена: артикулы не введены"
            )

        if ask_manual_articles is None:
            raise ValueError(
                "Нет обработчика ручного ввода артикулов"
            )

        manual_articles = ask_manual_articles(missing)
        if manual_articles is None:
            raise ValueError("Обработка отменена")

        items = UpdXmlFileUtils.build_items(
            rows, columns, vat_rate,
            manual_articles=manual_articles,
            use_price_fallback=False,
        )
        return items, manual_articles

    # ---------- Цены ----------

    @classmethod
    def _apply_manual_prices(cls, rows, columns: dict,
                             vat_rate, items, manual_articles,
                             ask_confirm=None,
                             ask_manual_prices=None) -> list:
        """При необходимости просит цены или применяет fallback."""
        missing = [
            item.name for item in items
            if item.price <= 0
        ]
        if not missing:
            return items

        message = "Цены не найдены. Ввести цены вручную?"
        if ask_confirm is not None and not ask_confirm(message):
            return UpdXmlFileUtils.build_items(
                rows, columns, vat_rate,
                manual_articles=manual_articles,
                use_price_fallback=True,
            )

        if ask_manual_prices is None:
            return UpdXmlFileUtils.build_items(
                rows, columns, vat_rate,
                manual_articles=manual_articles,
                use_price_fallback=True,
            )

        manual_prices = ask_manual_prices(missing)
        if manual_prices is None:
            raise ValueError("Обработка отменена")

        return UpdXmlFileUtils.build_items(
            rows, columns, vat_rate,
            manual_articles=manual_articles,
            manual_prices=manual_prices,
            use_price_fallback=False,
        )