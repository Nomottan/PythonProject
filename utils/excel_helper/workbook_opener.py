"""Открытие табличных файлов поддерживаемых форматов."""

from pathlib import Path

import openpyxl
import xlrd

from .excel_adapters import CsvReader, XlsReader


class WorkbookOpener:
    """Открывает XLSX и XLSM через openpyxl, XLS и CSV через адаптеры.

    Роль:
        Повторно открывает книгу при некорректном dimension.
        При ошибке открытия вызывает logger.critical(), если
        логгер передан, и возвращает None.
    """

    @staticmethod
    def _open_data_file(
            file_path,
            read_only=True,
            data_only=True,
    ) -> openpyxl.Workbook | XlsReader | CsvReader:
        """Выбирает библиотеку и адаптер по расширению файла.

        Вход:
            file_path — путь к исходному файлу.
            read_only — режим чтения XLSX и XLSM.
            data_only — получение вычисленных значений формул.

        Выход:
            openpyxl.Workbook, XlsReader или CsvReader.
            Исключения обрабатывает публичный метод open().
        """
        file_path = Path(file_path)
        ext = file_path.suffix.lower()

        match ext:
            case ".xlsx" | ".xlsm":
                return openpyxl.load_workbook(
                    file_path,
                    read_only=read_only,
                    data_only=data_only,
                )
            case ".xls":
                wb = xlrd.open_workbook(
                    file_path, formatting_info=False, on_demand=True,
                )
                return XlsReader(wb)
            case ".csv":
                return CsvReader(file_path)
            case _:
                raise ValueError(f"Неподдерживаемый формат файла: {ext}")

    @staticmethod
    def _is_dimension_broken(wb) -> bool:
        """Проверяет необходимость повторного открытия без read_only.

        Выход:
            True — у всех листов max_row отсутствует или не превышает
            единицу. False — найден лист с несколькими строками
            либо проверку выполнить не удалось.
        """
        try:
            for sheet_name in wb.sheetnames:
                sheet = wb[sheet_name]
                max_row = sheet.max_row
                if max_row is not None and max_row > 1:
                    return False
            return True
        except Exception:
            return False

    @staticmethod
    def open(
            path,
            logger=None,
            description="файл",
            read_only=True,
            auto_fallback=True,
            raise_on_error=False,
    ) -> openpyxl.Workbook | XlsReader | CsvReader | None:
        """Открывает workbook.

        Вход:
            path — путь к файлу (.xlsx/.xlsm/.xls/.csv).
            logger — LoggerV2 или None.
            description — описание для сообщений.
            read_only — режим чтения для .xlsx/.xlsm.
            auto_fallback — переоткрывать ли при битом dimension.
            raise_on_error — передать исключение открытия вызывающему коду
                             без собственного critical, включая повторное открытие.

        Выход:
            openpyxl.Workbook / XlsReader / CsvReader или None.

        Роль:
            - data_only=True всегда (параметр не выносится).
            - Пробует открыть через WorkbookOpener._open_data_file.
            - При исключении во время открытия возвращает None.
              Если передан логгер, вызывает logger.critical(can_influence=False).
            - Fallback для .xlsx/.xlsm при read_only=True:
              _is_dimension_broken → close → logger.warning →
              переоткрытие с read_only=False. Если не удалось →
              logger.critical, return None.
            - Для .xls/.csv fallback не срабатывает.
        """
        path_obj = Path(path)

        # 1. Первичное открытие.
        try:
            wb = WorkbookOpener._open_data_file(
                path_obj, read_only=read_only, data_only=True,
            )
        except Exception as e:
            if raise_on_error:
                raise
            if logger is not None:
                logger.critical(
                    f"Ошибка открытия {description}: "
                    f"{path_obj.name} ({e})",
                    can_influence=False,
                )
            return None

        # 2. Fallback только для .xlsx/.xlsm при read_only=True.
        suffix = path_obj.suffix.lower()
        if auto_fallback and read_only and suffix in ('.xlsx', '.xlsm'):
            if WorkbookOpener._is_dimension_broken(wb):
                try:
                    wb.close()
                except Exception:
                    pass
                if logger is not None:
                    logger.warning(
                        f"Файл {path_obj.name} не содержит корректного "
                        f"dimension. Переоткрываю без read_only."
                    )
                try:
                    wb = WorkbookOpener._open_data_file(
                        path_obj, read_only=False, data_only=True,
                    )
                except Exception as e:
                    if raise_on_error:
                        raise
                    if logger is not None:
                        logger.critical(
                            f"Ошибка повторного открытия {description}: "
                            f"{path_obj.name} ({e})",
                            can_influence=False,
                        )
                    return None

        return wb
