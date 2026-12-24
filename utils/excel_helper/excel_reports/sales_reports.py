"""Формирование, чтение и обработка файлов продаж."""

import random
from pathlib import Path
from typing import List, Dict, Optional
from ..excel_helper import ExcelHelper
from ..workbook_opener import WorkbookOpener
from ..workbook_writer import WorkbookWriter
from utils.text_utils import TextUtils
from utils.log_tools.log_composer import LogComposer
from utils.kiz_utils import KizUtils, KizDuplicatesFinder


class SalesFileGenerator:
    """
    Генератор файлов продаж (Excel) с новой структурой.
    Имя файла: "{от кого} - {кому} : {ИНН}.xlsx"
    Столбцы: Наименование продукта, КИЗ (31 символов), GTIN (с 3 по 16), Цена (случайная 10-20)
    """

    DEFAULT_HEADERS = [
        "Наименование продукта",
        "КИЗ",
        "GTIN",
        "НДС"
    ]

    def __init__(self, work_folder: Path, headers: Optional[List[str]] = None,
                 logger=None, *, skip_existing=False):
        """Генератор файлов продаж.

        Вход:
            work_folder — папка, куда складываются файлы.
            headers — заголовки столбцов; None → DEFAULT_HEADERS.
            logger — опциональный LoggerV2. Если передан, отладочные
                     сообщения идут через него (в debug.txt при
                     включённом debug). Без логгера диагностика пропускается.

        Роль:
            Сервис может создавать генератор с логгером V2 (новый путь)
            или без него (легаси-путь). Поведение не ломается.
        """
        self.work_folder = work_folder
        self.headers = headers or self.DEFAULT_HEADERS
        self.created_files: List[Path] = []
        self._stats: Dict[tuple, int] = {}
        self._logger = logger
        self._file_to_receiver: Dict[Path, str] = {}
        self._skip_existing = skip_existing
        self._existing_kiz = {}
        self._initial_counts = {}
        self._repeated = {}

    def _get_existing_kiz(self, path):
        """Индексирует файл один раз за время генерации продаж."""
        if path not in self._existing_kiz:
            existing = SalesFileKizReader.read(path, strict=True) if path.is_file() else set()
            self._existing_kiz[path] = existing
            self._initial_counts[path] = len(existing)
        return self._existing_kiz[path]

    def report_repeats(self):
        """Выводит статистику пополнения файлов продаж."""
        if not self._logger:
            return
        for path, old in self._initial_counts.items():
            repeated = self._repeated.get(path, 0)
            if old or repeated:
                self._logger.report(
                    f"Обнаружен существующий файл продаж: {path.name}\n"
                    f"Ранее записано КИЗов: {old}\n"
                    f"Добавлено: {len(self._existing_kiz[path]) - old}\n"
                    f"Исключено повторных: {repeated}"
                )
        if self._repeated:
            self._logger.info(
                f"Исключено повторных КИЗов при дополнении продаж: {sum(self._repeated.values())}"
            )

    def add_sale_row(self,
                     from_seller_name: str,
                     to_seller_name: str,
                     to_seller_inn: str,
                     from_seller_tax: int,
                     product_name: str,
                     raw_kiz: str,
                     brand: Optional[str] = None,
                     owner_company: Optional[str] = None) -> Path | None:
        """Добавляет строки продажи в файл.

        Вход:
            from_seller_name — продавец-отправитель (для имени файла).
            to_seller_name — продавец-получатель (для имени файла).
            to_seller_inn — ИНН получателя (для имени файла).
            from_seller_tax — ставка НДС продавца-отправителя.
            product_name — наименование продукта (пишется в каждую
                           строку).
            raw_kiz — полный КИЗ; KizUtils.clean_kiz_for_storage
                      может вернуть N сокращённых КИЗов из одной
                      склеенной ячейки.
            brand — бренд (не используется, передан для совместимости).
            owner_company — компания-владелец (не используется,
                            передан для совместимости).

        Выход:
            Path — путь к файлу продаж (один и тот же для всех
                   КИЗов этого направления). None при пропуске всех повторов.

        Роль:
            Один КИЗ из storage_list → одна строка; N КИЗов → N
            строк. GTIN и НДС считаются на каждый КИЗ отдельно.
            Имя файла зависит только от имён продавцов и ИНН —
            вычисляется один раз до цикла.
            storage_list пуст → ValueError.
            WorkbookWriter.append вернул False → RuntimeError.
        """
        storage_list = KizUtils.clean_kiz_for_storage(
            raw_kiz, logger=self._logger,
        )
        if not storage_list:
            raise ValueError(
                f"Не удалось получить сокращённый КИЗ "
                f"из {raw_kiz[:30]}..."
            )
        safe_from = TextUtils.sanitize_filename(from_seller_name)
        safe_to = TextUtils.sanitize_filename(to_seller_name)
        file_name = f"{safe_from} - {safe_to} _ {to_seller_inn}.xlsx"
        file_path = self.work_folder / file_name
        if file_path not in self._existing_kiz and file_path not in self._file_to_receiver:
            self._log_debug(f"add_sale_row: файл {file_path}")
        if from_seller_tax is None:
            from_seller_tax = 5
        tax = from_seller_tax
        existing = self._get_existing_kiz(file_path) if self._skip_existing else None
        written = 0
        for kiz_short in storage_list:
            if existing is not None and kiz_short in existing:
                self._repeated[file_path] = self._repeated.get(file_path, 0) + 1
                continue
            gtin = KizUtils.extract_gtin(kiz_short)
            row_data = [product_name, kiz_short, gtin, f"{tax}%"]

            ok = WorkbookWriter.append(
                file_path, row_data,
                headers=self.headers, logger=self._logger,
            )
            if not ok:
                raise RuntimeError(f"Ошибка записи в {file_path}")
            written += 1
            if existing is not None:
                existing.add(kiz_short)
        if not written:
            return None
        if file_path not in self.created_files:
            self.created_files.append(file_path)
            self._file_to_receiver[file_path] = to_seller_name

        key = (from_seller_name, to_seller_name)
        self._stats[key] = self._stats.get(key, 0) + written

        return file_path

    def get_created_files(self) -> List[Path]:
        return self.created_files

    def get_receiver_name(self, file_path) -> Optional[str]:
        """Возвращает имя получателя для созданного файла продаж.

        Вход:
            file_path — путь к файлу (Path или str).
        Выход:
            str — сырое имя получателя (как передавалось в
            add_sale_row), либо None, если файл не создавался
            в этой сессии.

        Роль: используется сервисом и UI для подписи кнопок
              в диалоге выбора получателя.
        """
        return self._file_to_receiver.get(Path(file_path))

    def remove_empty_files(self) -> int:
        """Удаляет пустые файлы продаж из списка созданных.

        Вход: нет.
        Выход: количество удалённых файлов.
        Роль: после генерации часть файлов может остаться только с
              заголовками — их удаляем, чтобы не путать пользователя.
        """
        removed = 0
        for file_path in self.created_files[:]:
            if file_path.exists():
                size = file_path.stat().st_size
                self._log_debug(f"Проверка файла {file_path.name}, размер {size} байт")
                if ExcelHelper.is_file_empty(file_path):
                    self._log_debug(f"Файл {file_path.name} считается пустым, удаляем")
                    try:
                        file_path.unlink()
                        removed += 1
                        self.created_files.remove(file_path)
                        self._file_to_receiver.pop(file_path, None)
                    except Exception as e:
                        self._log_debug(f"Ошибка удаления {file_path.name}: {e}")
                else:
                    self._log_debug(f"Файл {file_path.name} не пустой, оставляем")
        return removed

    def get_stats(self, *, by_receiver: bool = False) -> dict:
        """Возвращает записанные строки по парам или по получателям и отправителям."""
        if not by_receiver:
            return self._stats.copy()
        result = {}
        for (sender, receiver), count in self._stats.items():
            result.setdefault(receiver, {})[sender] = count
        return result

    # ---------- Приватные помощники ----------

    def _log_debug(self, message: str) -> None:
        """Отправляет техническую диагностику при наличии логгера."""
        if self._logger is not None:
            self._logger.debug(message)

class SalesFileKizReader:
    """Читает КИЗы из файла продаж.

    Роль:
        Единая точка чтения КИЗов из второго столбца файла продаж.
        Возвращает set[str]. Ошибки чтения не пробрасываются —
        возвращается пустое множество (аккумуляция продолжается).
    """

    # Индекс столбца с КИЗом (0-based): [Наименование, КИЗ, GTIN, Цена].
    # Единственный источник для всех потребителей, включая
    # SalesAccumulatorService и SalesFileRowsReader.
    PRODUCT_COLUMN_INDEX = 0
    KIZ_COLUMN_INDEX = 1
    GTIN_COLUMN_INDEX = 2

    @staticmethod
    def read(file_path, *, strict=False) -> set:
        """Возвращает множество непустых КИЗов из файла.

        Вход:
            file_path — путь к файлу продаж (Path или str).

        Выход:
            set[str] — непустые КИЗы из второго столбца, без
            дубликатов. При strict=True ошибка открытия прерывает чтение.

        Роль:
            Точный перенос SalesAccumulatorService._collect_kiz_set.
            Строки, короче KIZ_COLUMN_INDEX+1 или с пустым КИЗом,
            пропускаются.
        """
        wb = WorkbookOpener.open(file_path, logger=None, read_only=True)
        if wb is None:
            if strict:
                raise OSError(f"Не удалось открыть файл продаж: {file_path}")
            return set()

        try:
            sheet = wb.active
            kiz_set = set()
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if len(row) > SalesFileKizReader.KIZ_COLUMN_INDEX:
                    raw = row[SalesFileKizReader.KIZ_COLUMN_INDEX]
                    if raw:
                        kiz = str(raw).strip()
                        if kiz:
                            kiz_set.add(kiz)
            return kiz_set
        finally:
            try:
                wb.close()
            except Exception:
                pass

    @staticmethod
    def read_with_counts(file_path) -> dict | None:
        """Читает КИЗы из файла продаж и считает их повторения.

        Вход:
            file_path — путь к файлу продаж (Path или str).

        Выход:
            dict[str, int] — {kiz: count} по непустым КИЗам из
            второго столбца. Пустые ячейки игнорируются. При ошибке
            открытия возвращает None.

        Роль:
            Используется KizDuplicatesFinder для поиска дублей.
            Открытие — через WorkbookOpener.open(read_only=True),
            закрытие — в finally.
        """
        wb = WorkbookOpener.open(file_path, logger=None, read_only=True)
        if wb is None:
            return None

        try:
            sheet = wb.active
            counts: dict = {}
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if len(row) > SalesFileKizReader.KIZ_COLUMN_INDEX:
                    raw = row[SalesFileKizReader.KIZ_COLUMN_INDEX]
                    if raw is None:
                        continue
                    kiz = str(raw).strip()
                    if kiz:
                        counts[kiz] = counts.get(kiz, 0) + 1
            return counts
        finally:
            try:
                wb.close()
            except Exception:
                pass

class SalesFileRowsReader:
    """Читает строки файла продаж с фильтром по значению столбца.

    Роль:
        Единая точка чтения строк файла продаж с фильтром.
        Заменяет логику ExcelHelper.copy_rows_by_column_value на
        «читающей» стороне. Возвращает заголовок и отфильтрованные
        строки. Запись результата — ответственность WorkbookWriter.
    """

    @staticmethod
    def read_filtered(file_path, column_index, allowed_values,
                      logger=None) -> tuple:
        """Читает строки с фильтром по значению столбца.

        Вход:
            file_path — путь к файлу продаж.
            column_index — 0-based индекс столбца для фильтра.
            allowed_values — set/коллекция допустимых значений
                             (сравнение по str(value).strip()).
            logger — LoggerV2 или None.

        Выход:
            (header, rows):
                header — list значений первой строки файла.
                rows — list кортежей строк, прошедших фильтр.
            При ошибке открытия — ([], []).

        Роль:
            Единая точка чтения отфильтрованных строк. Открывает
            через WorkbookOpener.open(read_only=True). Строки, где
            ячейка column_index пустая или не в allowed_values,
            пропускаются.
        """
        wb = WorkbookOpener.open(file_path, logger=logger, read_only=True)
        if wb is None:
            return [], []

        try:
            sheet = wb.active
            header = [cell.value for cell in sheet[1]]
            rows: list = []
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if len(row) > column_index:
                    cell = row[column_index]
                    if cell and str(cell).strip() in allowed_values:
                        rows.append(row)
            return header, rows
        finally:
            try:
                wb.close()
            except Exception:
                pass

    @staticmethod
    def _rewrite_rows(file_path, header, rows, logger) -> bool:
        """Перезаписывает файл продаж новым набором строк.

        Вход:
            file_path — путь к файлу.
            header — список значений заголовков.
            rows — список кортежей/списков строк.
            logger — LoggerV2 или None.

        Выход:
            True — файл перезаписан;
            False — WorkbookWriter.overwrite вернул False.

        Роль: общая точка записи для remove_kiz и
              remove_duplicates_in_file.
        """
        return WorkbookWriter.overwrite(
            file_path, header, rows, logger=logger,
        )

    @staticmethod
    def remove_kiz(file_path, kiz, logger, *, row_counts=None) -> bool:
        """Удаляет все строки с указанным КИЗом из файла продаж.

        Вход:
            file_path — путь к файлу продаж.
            kiz — 31-символьный КИЗ.
            logger — LoggerV2 или None.
            row_counts — обновляемое число строк с КИЗом после удаления.

        Выход:
            False — ошибка открытия или перезаписи.
            True — во всех остальных случаях (в т.ч. если КИЗ
                   не найден или файл пуст).

        Роль:
            Открывает read-only, читает заголовок, проходит строки,
            собирает те, у которых КИЗ в столбце
            SalesFileKizReader.KIZ_COLUMN_INDEX не совпадает с kiz.
            Если удалений не было — True без перезаписи. Иначе —
            _rewrite_rows.
        """
        wb = WorkbookOpener.open(file_path, logger=logger, read_only=True)
        if wb is None:
            return False

        kiz_col = SalesFileKizReader.KIZ_COLUMN_INDEX
        header: list = []
        rows_kept: list = []
        removed_any = False
        remaining = 0
        try:
            sheet = wb.active
            header = [cell.value for cell in sheet[1]]
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if len(row) > kiz_col:
                    cell = row[kiz_col]
                    if cell is not None and str(cell).strip() == kiz:
                        removed_any = True
                        continue
                    if cell is not None and str(cell).strip():
                        remaining += 1
                rows_kept.append(row)
        finally:
            try:
                wb.close()
            except Exception:
                pass

        ok = not removed_any or SalesFileRowsReader._rewrite_rows(
            file_path, header, rows_kept, logger,
        )
        if row_counts is not None:
            row_counts[file_path] = remaining if ok else None
        return ok

    @staticmethod
    def remove_duplicates_in_file(file_path, logger) -> int:
        """Удаляет дублирующиеся строки по КИЗу внутри файла.

        Вход:
            file_path — путь к файлу продаж.
            logger — LoggerV2 или None.

        Выход:
            0 — файл не открылся или перезапись не удалась.
            int > 0 — количество удалённых строк-дублей.

        Роль:
            Оставляет первое вхождение КИЗа, остальные отбрасывает.
            Пустой КИЗ пропускается как есть. Заголовок сохраняется.
            Если удалений не было — 0 без перезаписи.
        """
        wb = WorkbookOpener.open(file_path, logger=logger, read_only=True)
        if wb is None:
            return 0

        kiz_col = SalesFileKizReader.KIZ_COLUMN_INDEX
        header: list = []
        rows_kept: list = []
        seen: set = set()
        removed = 0
        try:
            sheet = wb.active
            header = [cell.value for cell in sheet[1]]
            for row in sheet.iter_rows(min_row=2, values_only=True):
                kiz = ""
                if len(row) > kiz_col:
                    cell = row[kiz_col]
                    if cell is not None:
                        kiz = str(cell).strip()
                if kiz:
                    if kiz in seen:
                        removed += 1
                        continue
                    seen.add(kiz)
                rows_kept.append(row)
        finally:
            try:
                wb.close()
            except Exception:
                pass

        if removed == 0:
            return 0
        ok = SalesFileRowsReader._rewrite_rows(
            file_path, header, rows_kept, logger,
        )
        if not ok:
            return 0
        return removed

class KizFilterDetailsWriter:
    """Пишет детальный лог фильтрации КИЗов при аккумуляции продаж.

    Роль:
        Единая точка записи log_фильтрация_КИЗов.txt. Создаёт
        отдельный LoggerV2 через переданный LogManagerV2 — так
        структура лога совпадает с основным log_аккумуляция.txt
        (те же префиксы [ts] [SEVERITY] [source]). Сохраняет
        заголовки, отступы и порядок сортировки из прежней версии
        SalesAccumulatorService._log_kiz_details.
    """

    @staticmethod
    def write(details: dict, logs_dir, log_manager_v2) -> None:
        """Пишет детальный лог фильтрации КИЗов.

        Вход:
            details — словарь {"kiz_from_fbs": set[str],
                               "files": [{"name": str,
                                          "source_name": str,
                                          "total": int,
                                          "duplicates": set[str],
                                          "filtered": set[str]}, ...]}.
            logs_dir — папка «Логи» рабочей папки.
            log_manager_v2 — LogManagerV2 для создания логгера.

        Выход: нет.

        Роль:
            Создаёт логгер SalesAccumulatorService.kiz_filter с
            именем log_фильтрация_КИЗов.txt и построчно пишет
            структуру. Пустые строки и разделители сохранены —
            лог читается глазами, как и раньше.
        """
        logger = log_manager_v2.create_logger_v2(
            source="SalesAccumulatorService.kiz_filter",
            domain="sales",
            work_folder=logs_dir,
            log_filename="log_фильтрация_КИЗов.txt",
        )

        logger.report("=== ДЕТАЛИ ФИЛЬТРАЦИИ КИЗОВ ===")
        logger.report("")
        logger.report("КИЗы из ЧЗ_МП (приоритетные):")
        if details["kiz_from_fbs"]:
            for kiz in sorted(details["kiz_from_fbs"]):
                logger.report(f"  {kiz}")
        else:
            logger.report("  (нет)")
        logger.report("")
        logger.report("=" * 60)
        logger.report("")

        for file_info in details["files"]:
            logger.report(f"Файл: {file_info['name']}")
            logger.report(
                f"  Источник: {file_info.get('source_name', '—')}"
            )
            logger.report(
                f"  Всего КИЗов в файле: {file_info['total']}"
            )
            logger.report(
                f"  Дубликаты (уже есть в ЧЗ_МП): "
                f"{len(file_info['duplicates'])}"
            )
            if file_info["duplicates"]:
                for kiz in sorted(file_info["duplicates"]):
                    logger.report(f"    {kiz}")
            else:
                logger.report("    (нет)")
            logger.report(
                f"  Отфильтрованные (добавлены): "
                f"{len(file_info['filtered'])}"
            )
            if file_info["filtered"]:
                for kiz in sorted(file_info["filtered"]):
                    logger.report(f"    {kiz}")
            else:
                logger.report("    (нет)")
            logger.report("")
            logger.report("-" * 40)

class SalesDuplicatesResolver:
    """Разрешение дублей КИЗов в файлах продаж.

    Роль:
        Единая точка обработки дублей — и внутрифайловых, и
        межфайловых. Внутрифайловые удаляются автоматически
        (SalesFileRowsReader.remove_duplicates_in_file),
        межфайловые — через resolver_callback (UI-выбор
        файла-получателя).
    """

    @staticmethod
    def resolve(
        sales_dir, sales_gen, resolver_callback, logger, *,
        stats=None, counters: dict | None = None,
    ) -> None:
        """Разрешает дубли КИЗов в папке продаж.

        Вход:
            sales_dir — Path к папке «Продажи».
            sales_gen — SalesFileGenerator текущей сессии (для
                        get_receiver_name и remove_empty_files).
            resolver_callback — Callable[[str, dict[Path, str]],
                                Path | None] | None. Вызывается в
                                UI-потоке для выбора файла-получателя.
                                None — межфайловые дубли не разрешаются.
            logger — LoggerV2.

            stats — общая статистика для публикации сводки в info.
            counters — соответствие показателей накопительным счётчикам.

        Роль:
            Шаги:
                1. sales_gen.remove_empty_files() — до поиска
                   (без логирования, вызов результата не используется).
                2. KizDuplicatesFinder.find — внутрифайловые и
                   межфайловые.
                3. Внутрифайловые дубли — remove_duplicates_in_file
                   по каждому файлу.
                4. Межфайловые — через resolver_callback (или
                   warning, если callback=None).
                5. Удаление пустых файлов после чистки, если были
                   удаления.
                6. Подробный отчёт и сводка ненулевых показателей.
        """
        # Шаг 1. Удаление пустых файлов до поиска.
        sales_gen.remove_empty_files()

        # Шаг 2. Поиск дублей.
        row_counts = {}
        intra_file, inter_file = KizDuplicatesFinder.find(
            sales_dir, logger, row_counts=row_counts,
        )

        # Шаг 3. Внутрифайловые дубли.
        intra_files_count = len(intra_file)
        intra_deleted_rows = 0
        logger.status("Удаление дублей внутри файлов")
        for file_path in intra_file:
            deleted = SalesFileRowsReader.remove_duplicates_in_file(
                file_path, logger,
            )
            intra_deleted_rows += deleted
            if deleted:
                row_counts[file_path] -= deleted
            else:
                row_counts[file_path] = None
            logger.debug(
                f"КИЗ в файле {file_path.name}: удалено дублей {deleted}"
            )

        # Шаг 4. Межфайловые дубли.
        inter_count = len(inter_file)
        resolved_count = 0
        removed_occurrences = 0

        if inter_file:
            if resolver_callback is None:
                logger.warning(
                    f"UI-обработка дублей недоступна: {inter_count} "
                    f"КИЗов остаются в нескольких файлах"
                )
                logger.status("UI-обработка дублей недоступна")
            else:
                logger.status("Обработка межфайловых дублей")
                for kiz, file_paths in inter_file.items():
                    file_to_receiver = {
                        p: (sales_gen.get_receiver_name(p) or p.name)
                        for p in file_paths
                    }
                    logger.status(f"Разрешение дубля: {kiz}")
                    try:
                        chosen = resolver_callback(
                            kiz, file_to_receiver,
                        )
                    except Exception as e:
                        logger.critical(
                            f"Ошибка в резолвере дублей: {e}",
                            can_influence=False,
                        )
                        chosen = None
                    if chosen is None or chosen not in file_paths:
                        chosen = file_paths[0]
                    resolved_count += 1

                    removed_names = []
                    for p in file_paths:
                        if p == chosen:
                            continue
                        ok = SalesFileRowsReader.remove_kiz(
                            p, kiz, logger, row_counts=row_counts,
                        )
                        if ok:
                            removed_occurrences += 1
                            removed_names.append(p.name)
                        else:
                            row_counts[p] = None
                            logger.warning(
                                f"Не удалось удалить КИЗ {kiz} "
                                f"из {p.name}"
                            )

                    logger.debug(
                        lambda: (
                            f"КИЗ {kiz}: найден в {[p.name for p in file_paths]}; "
                            f"оставлен в {chosen.name}; удалён из {removed_names}"
                        )
                    )

        # Шаг 5. Удаление пустых файлов после чистки.
        empty_removed_after = 0
        if intra_files_count > 0 or inter_count > 0:
            empty_removed_after = sales_gen.remove_empty_files()

        # Шаг 6. Сводка.
        logger.lines(
            [
                f"Найдено внутрифайловых дублей: {intra_files_count} файлов, "
                f"удалено {intra_deleted_rows} строк",
                f"Найдено межфайловых дублей: {inter_count} КИЗов",
                f"Принято решений по выбору файла: {resolved_count}",
                f"Удалено вхождений: {removed_occurrences}",
                f"После чистки удалено пустых файлов: {empty_removed_after}",
            ],
            logger.channels.REPORT,
        )

        remaining = {}
        unknown = []
        for path, count in row_counts.items():
            if count is None:
                unknown.append(path.name)
            elif count or path.is_file():
                remaining[path.name] = count
        if unknown:
            logger.warning("Не удалось подтвердить число строк продаж: " + ", ".join(unknown))
        if remaining or unknown:
            title = "Строк с КИЗами после удаления дублей"
            logger.lines(
                [
                    *LogComposer.pairs(remaining),
                    f"Всего по проверенным файлам: {sum(remaining.values())}" if remaining else None,
                    f"Не проверено файлов: {len(unknown)}" if unknown else None,
                ],
                logger.channels.INFO_LOG, indent=2,
                title=title + (" (неполные данные):" if unknown else ":"),
            )

        LogComposer.stats_summary(
            logger, stats, "SalesDuplicatesResolver",
            {
                "intra_files": intra_files_count,
                "intra_deleted_rows": intra_deleted_rows,
                "inter_count": inter_count,
                "resolved": resolved_count,
                "removed_occurrences": removed_occurrences,
                "empty_removed_after": empty_removed_after,
            },
            {
                "intra_files": ["Файлов с внутренними дублями"],
                "intra_deleted_rows": ["Удалено дублирующихся строк"],
                "inter_count": ["Межфайловых дублей КИЗов"],
                "resolved": ["Принято решений по выбору файла"],
                "removed_occurrences": ["Удалено вхождений"],
                "empty_removed_after": ["Удалено пустых файлов"],
            },
            counters=counters, title="\nДубли КИЗов:",
        )
