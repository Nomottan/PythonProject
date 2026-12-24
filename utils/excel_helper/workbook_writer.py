"""Создание, дополнение и сохранение файлов Excel."""

from pathlib import Path

import openpyxl
from openpyxl import Workbook

from utils.batcher import Batcher


class WorkbookWriter:
    """Единая точка записи workbook.

    Роль:
        Четыре публичных метода. Использует Batcher(threshold=50)
        для буферизации строк внутри одного вызова. Сохранение
        на диск — само. При ошибке → logger.critical(can_influence=False),
        return False.

    Атрибуты класса:
        _BATCH_THRESHOLD — порог промежуточного flush для Batcher.
    """

    _BATCH_THRESHOLD = 50

    @staticmethod
    def create(path, headers, rows=None, sheet_name="Лист1",
               logger=None, *, exclusive=False) -> bool:
        """Создаёт новый файл с заголовками и (опционально) строками.

        Вход:
            path — путь к создаваемому .xlsx.
            exclusive — запрещает замену существующего файла.
            headers — список заголовков. None или пусто → шапка не пишется.
            rows — итерируемое строк. None или пусто → только заголовки.
            sheet_name — имя листа.
            logger — LoggerV2 или None.

        Выход:
            True — файл создан; False — ошибка.

        Роль:
            Объединяет create_report_workbook и
            create_workbook_with_headers. Буферизация строк —
            через Batcher(threshold=50).
        """
        path_obj = Path(path)
        wb = None
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = sheet_name
            if headers:
                ws.append(headers)

            if rows:
                buffer: list = []

                def flush():
                    """Переносит накопленные строки на лист и очищает буфер."""
                    for r in buffer:
                        ws.append(r)
                    buffer.clear()

                batcher = Batcher(
                    flush, threshold=WorkbookWriter._BATCH_THRESHOLD,
                )
                with batcher.batch():
                    for row in rows:
                        buffer.append(row)
                        batcher.mark_dirty()

            if exclusive:
                with path_obj.open("xb") as stream:
                    wb.save(stream)
            else:
                wb.save(path_obj)
            return True
        except Exception as e:
            if logger is not None:
                logger.critical(
                    f"Ошибка создания файла {path_obj.name}: {e}",
                    can_influence=False,
                )
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

    @staticmethod
    def overwrite(path, headers, rows, sheet_name="Лист1",
                  logger=None) -> bool:
        """Перезаписывает существующий файл. Заменяет rewrite_sheet.

        Вход:
            path — путь к файлу (содержимое затирается).
            headers — список заголовков. None или пусто → шапка не пишется.
            rows — итерируемое строк.
            sheet_name — имя листа.
            logger — LoggerV2 или None.

        Выход:
            True — файл записан; False — ошибка.

        Роль:
            Создаёт новый Workbook по тому же пути — исходное
            содержимое полностью заменяется. Буферизация строк —
            через Batcher(threshold=50).
        """
        path_obj = Path(path)
        wb = None
        try:
            wb = Workbook()
            ws = wb.active
            ws.title = sheet_name
            if headers:
                ws.append(headers)

            if rows:
                buffer: list = []

                def flush():
                    """Переносит накопленные строки на лист и очищает буфер."""
                    for r in buffer:
                        ws.append(r)
                    buffer.clear()

                batcher = Batcher(
                    flush, threshold=WorkbookWriter._BATCH_THRESHOLD,
                )
                with batcher.batch():
                    for row in rows:
                        buffer.append(row)
                        batcher.mark_dirty()

            wb.save(path_obj)
            return True
        except Exception as e:
            if logger is not None:
                logger.critical(
                    f"Ошибка перезаписи файла {path_obj.name}: {e}",
                    can_influence=False,
                )
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

    @staticmethod
    def append(path, row, headers=None, logger=None) -> bool:
        """Дописывает одну строку.

        Вход:
            path — путь к .xlsx.
            row — список значений одной строки.
            headers — заголовки. Используются только если файла
                      нет — тогда создаётся с ними.
            logger — LoggerV2 или None.

        Выход:
            True — успех; False — ошибка.

        Роль:
            Если файл существует → открывает и добавляет строку;
            иначе создаёт с headers. Заменяет append_row_to_file.
        """
        path_obj = Path(path)
        wb = None
        try:
            if path_obj.exists():
                wb = openpyxl.load_workbook(path_obj)
            else:
                wb = Workbook()
                if headers:
                    wb.active.append(headers)
            wb.active.append(row)
            wb.save(path_obj)
            return True
        except Exception as e:
            if logger is not None:
                logger.critical(
                    f"Ошибка записи в {path_obj.name}: {e}",
                    can_influence=False,
                )
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass

    @staticmethod
    def append_rows(path, rows, logger=None) -> bool:
        """Дописывает пачку строк в существующий файл.

        Вход:
            path — путь к существующему .xlsx файлу.
            rows — итерируемое строк для записи.
            logger — LoggerV2 или None.

        Выход:
            True — успех, False — ошибка.

        Роль:
            Используется SalesAccumulatorService для сценария
            «append к существующему файлу продаж». Открывает файл,
            добавляет строки через Batcher(50), сохраняет.
        """
        path_obj = Path(path)
        wb = None
        try:
            wb = openpyxl.load_workbook(path_obj)
            ws = wb.active

            buffer: list = []

            def flush():
                """Переносит накопленные строки на лист и очищает буфер."""
                for r in buffer:
                    ws.append(r)
                buffer.clear()

            batcher = Batcher(
                flush, threshold=WorkbookWriter._BATCH_THRESHOLD,
            )
            with batcher.batch():
                for row in rows:
                    buffer.append(row)
                    batcher.mark_dirty()

            wb.save(path_obj)
            return True
        except Exception as e:
            if logger is not None:
                logger.critical(
                    f"Ошибка записи в {path_obj.name}: {e}",
                    can_influence=False,
                )
            return False
        finally:
            if wb is not None:
                try:
                    wb.close()
                except Exception:
                    pass
