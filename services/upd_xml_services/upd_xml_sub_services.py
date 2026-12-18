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
                ask_mapping=None, logger=None,
                **legacy_callbacks) -> FileProcessResult:
        """Обрабатывает файл и возвращает результат.

        Вход:
            file_path — путь к Excel-файлу.
            default_vat — НДС из сервисного окна.
            ask_sheet — callable(sheet_names) -> str | None.
            ask_confirm — callable(message) -> bool.
            ask_mapping — callable(unknown, known_fields)
                          -> dict[str, int] | None.
            logger — LoggerV2 или None.
            legacy_callbacks — временно принимает ask_vat,
                               ask_manual_articles,
                               ask_manual_prices от старого окна;
                               игнорируются.

        Выход:
            FileProcessResult.

        Роль:
            Колбэки — единственная связь с UI. НДС и артикулы
            больше не спрашиваются: окно обработки показывает
            общий dropdown НДС и редактируемые позиции.
        """
        path_obj = Path(file_path)
        if logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService.process: вход "
                f"file={path_obj.name!r}, "
                f"default_vat={default_vat!r}"
            )

        workbook = WorkbookOpener.open(
            file_path,
            logger=logger,
            description="файл УПД",
            read_only=True,
        )
        if workbook is None:
            raise ValueError(
                f"Не удалось открыть файл: {path_obj.name}"
            )

        try:
            sheet, sheet_name = cls._select_sheet(
                workbook, ask_sheet, logger=logger,
            )
            header_row, columns, unknown_count = cls._find_header(
                sheet, ask_confirm, ask_mapping, logger=logger,
            )
            rows = cls._read_rows(sheet, header_row)
            if not rows:
                raise ValueError("В файле нет строк данных")

            vat_rate = cls._resolve_vat(
                rows, columns, default_vat, logger=logger,
            )
            items = UpdXmlFileUtils.build_items(
                rows, columns, vat_rate,
                use_price_fallback=True,
                logger=logger,
            )
            result = UpdXmlFileUtils.build_result(
                items=items,
                vat_rate=vat_rate,
                source_file=str(path_obj),
            )
            result.sheet_name = sheet_name
            result.header_row = header_row
            result.fields_count = len(columns)
            result.unknown_headers_count = unknown_count

            if logger is not None:
                logger.debug(
                    "UpdXmlFileProcessorService.process: выход "
                    f"items={len(result.items)}, "
                    f"vat_rate={vat_rate!r}, "
                    f"sheet={sheet_name!r}, "
                    f"header_row={header_row}"
                )
            return result
        finally:
            try:
                workbook.close()
            except Exception as error:
                if logger is not None:
                    logger.warning(
                        "Не удалось закрыть файл "
                        f"{path_obj.name}: {error}"
                    )

    # ---------- Лист ----------

    @classmethod
    def _select_sheet(cls, workbook, ask_sheet=None,
                      logger=None) -> tuple:
        """Выбирает лист: единственный сразу, иначе спрашивает.

        Выход:
            (sheet, sheet_name).
        """
        sheet_names = list(workbook.sheetnames)
        if not sheet_names:
            raise ValueError("В файле нет листов")

        if len(sheet_names) == 1:
            if logger is not None:
                logger.debug(
                    "UpdXmlFileProcessorService._select_sheet: "
                    f"единственный лист {sheet_names[0]!r}"
                )
            return workbook.active, sheet_names[0]

        if ask_sheet is None:
            raise ValueError(
                "В файле несколько листов. Нужен выбор листа."
            )

        selected = ask_sheet(sheet_names)
        if not selected or selected not in sheet_names:
            raise ValueError("Лист не выбран")

        if logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService._select_sheet: "
                f"выбран лист {selected!r}"
            )

        if hasattr(workbook, "__getitem__"):
            return workbook[selected], selected
        return workbook.active, selected

    # ---------- Заголовки ----------

    @classmethod
    def _find_header(cls, sheet, ask_confirm=None,
                     ask_mapping=None, logger=None) -> tuple:
        """Ищет заголовки гибридным способом.

        Выход:
            (row_index, columns, unknown_count).
        """
        if logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService._find_header: вход"
            )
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
        if logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService._find_header: "
                f"row={row_index}, "
                f"columns={sorted(columns)}, "
                f"unknown={unknown_count}"
            )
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
        if logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService._find_header: выход"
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
                     default_vat=None,
                     logger=None) -> Optional[int]:
        """Определяет начальную ставку НДС.

        Вход:
            rows — строки данных.
            columns — сопоставленные поля.
            default_vat — НДС из сервисного окна.
            logger — LoggerV2 или None.

        Выход:
            Ставка НДС или None.

        Роль:
            Невалидный НДС не роняет обработку и не попадает
            в результат. Если валидных ставок нет, но в файле
            были непустые невалидные значения, возвращается
            None («Без НДС»). Если колонка НДС пустая или
            отсутствует — default_vat.
        """
        if UpdXmlFileUtils.VAT not in columns:
            if logger is not None:
                logger.debug(
                    "UpdXmlFileProcessorService._resolve_vat: "
                    "колонка НДС отсутствует, "
                    f"default_vat={default_vat!r}"
                )
            return default_vat

        values = []
        invalid_count = 0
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
                invalid_count += 1
                continue
            if value not in values:
                values.append(value)

        if invalid_count and logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService._resolve_vat: "
                f"невалидных значений НДС: {invalid_count}"
            )

        if not values:
            if invalid_count:
                if logger is not None:
                    logger.debug(
                        "UpdXmlFileProcessorService._resolve_vat: "
                        "валидных ставок нет, fallback «Без НДС»"
                    )
                return None
            if logger is not None:
                logger.debug(
                    "UpdXmlFileProcessorService._resolve_vat: "
                    "значений НДС нет, "
                    f"default_vat={default_vat!r}"
                )
            return default_vat

        if len(values) > 1:
            chosen = (
                default_vat if default_vat in values
                else values[0]
            )
            if logger is not None:
                logger.debug(
                    "UpdXmlFileProcessorService._resolve_vat: "
                    f"несколько ставок {values}, выбрано {chosen!r}"
                )
            return chosen

        chosen = values[0]
        if logger is not None:
            logger.debug(
                "UpdXmlFileProcessorService._resolve_vat: "
                f"ставка из файла {chosen!r}"
            )
        return chosen

    @staticmethod
    def _vat_text(vat_rate) -> str:
        """Возвращает текст ставки НДС."""
        if vat_rate is None:
            return "Без НДС"
        return f"{vat_rate}%"