"""Вспомогательные операции над табличными файлами и листами."""

from utils.parsers import NumberParser
from utils.text_utils import TextUtils

from .excel_worker import ExcelWorker
from .workbook_opener import WorkbookOpener


class ExcelHelper:
    """Проверка содержимого файлов и обработка строк."""

    @staticmethod
    def find_seller_by_sheet_name(wb, sellers, sheet_name):
        """Находит продавца по совпадению имени листа с одним из его ключей."""
        normalized_sheet = TextUtils.normalize(sheet_name)
        for seller in sellers:
            if any(TextUtils.normalize(key) == normalized_sheet for key in seller.keys):
                return seller
        return None


    @staticmethod
    def is_file_empty(file_path, sheet_name=None) -> bool:
        """Проверяет, что файл пуст (только заголовки).

        Использует WorkbookOpener.open(logger=None, read_only=False).
        Если файл не открылся → True.
        """
        wb = WorkbookOpener.open(file_path, logger=None, read_only=False)
        if wb is None:
            return True
        try:
            ws = wb[sheet_name] if sheet_name else wb.active
            return ws.max_row == 1
        finally:
            try:
                wb.close()
            except Exception:
                pass


    @staticmethod
    def is_column_numeric(file_path, price_col: int, kiz_col: int,
                          logger, header: str = "КИЗ") -> bool:
        """Проверяет, что все непустые цены в столбце — числа.

        Вход:
            file_path — путь к файлу.
            price_col — номер столбца с ценой (1-based).
            kiz_col — номер столбца с КИЗ (1-based).
            logger — LoggerV2 для сообщений об ошибках открытия.
            header — значение КИЗ-ячейки в шапке, которое пропускается
                     (по умолчанию "КИЗ").

        Выход:
            True — если во всех строках с непустым КИЗ цена числовая.
            False — если хотя бы одна такая цена не число; если файл
                    не открылся; если строк с КИЗ нет вовсе.

        Роль:
            Определяет, обработан ли уже файл — все ли цены
            проставлены. Строки без КИЗ и строка заголовка
            (значение == header) в проверке не участвуют.
            Ранний выход False при первой нечисловой цене.
        """
        wb = WorkbookOpener.open(
            file_path, logger=logger, description="проверка итога",
            read_only=False,
        )
        if wb is None:
            return False
        try:
            sheet = wb.active
            if sheet.max_row < 2:
                return False
            found = False
            for row_idx in range(2, sheet.max_row + 1):
                kiz_cell = sheet.cell(row=row_idx, column=kiz_col)
                kiz = ExcelWorker.to_str(kiz_cell.value)
                if not kiz or kiz == header:
                    continue
                found = True
                price_cell = sheet.cell(row=row_idx, column=price_col)
                if not NumberParser.is_numeric(price_cell.value):
                    return False
            return found
        finally:
            wb.close()
