"""
Утилиты отчётов пайплайна продаж: классификатор, читатели, писатель.

Состав:
    FileTypeDetector        — определяет тип входного файла по числу листов.
    WarehouseReportWriter   — разбивает складской отчёт по продавцам.
    WarehouseReportReader   — читает разбитые складские отчёты.
    WBReportReader          — читает WB-отчёты МП.
    OZONReportReader        — читает Ozon-отчёты.

Роль в программе:
    Все утилиты отвечают только за разбор Excel и возврат
    типизированных данных. Batch-контекст KizStorage, запись .txt —
    ответственность вызывающих сервисов. WB, Ozon и Склад
    наследуются от BaseMpReportReader, который держит общий каркас;
    специфика — в наследниках.
"""

from dataclasses import dataclass
from datetime import date, datetime
from math import isfinite
from pathlib import Path

from models.kiz_models import KizProcessingData
from ..excel_helper import ExcelHelper
from ..excel_worker import ExcelWorker
from .bestmark_report import BestMarkReport
from ..workbook_opener import WorkbookOpener
from ..workbook_reader import WorkbookReader
from ..workbook_writer import WorkbookWriter
from utils.kiz_utils import KizUtils
from utils.path_manager import PathManager
from utils.parsers import DateParser
from utils.text_utils import TextUtils
from utils.txt_helper import TextFileWriter
from utils.price_utils import PriceFiller
from utils.parsers import NumberParser
from .excel_report_workers import BaseMpReportReader, MpSourceRow

class FileTypeDetector:
    """Классификатор входных Excel-файлов по числу листов.

    Роль:
        Единая точка определения типа файла до открытия его
        содержимым. Вызывается из PreparationService перед
        копированием файлов в рабочую папку.
        Заменяет MpReportTypeDetector: тот смотрел первый лист
        по имени («Сборочные задания» / «Отчет»), новый — по
        общему количеству листов. Причина замены: складские
        отчёты имеют 6+ листов и не отличимы по первому листу
        от WB, а Ozon-отчёт всегда однолистовой.

    Правило классификации:
        n == 1  → "ozon",
        n > 5   → "wh"  (склад),
        иначе   → "wb"  (WB-отчёт МП).
        Файл не открылся → None.

    Все методы — @staticmethod, состояние не хранится.
    """

    @staticmethod
    def detect(path) -> str | None:
        """Определяет тип одного файла.

        Вход:
            path — путь к Excel-файлу.

        Выход:
            "ozon" | "wb" | "wh" | None.

        Роль:
            Открывает workbook через WorkbookOpener.open
            (read_only=True, logger=None). Содержимое не читается,
            берётся только количество листов. При любой ошибке
            открытия WorkbookOpener возвращает None — тогда и
            detect возвращает None (файл считается неопознанным).
        """
        wb = WorkbookOpener.open(path, logger=None, read_only=True)
        if wb is None:
            return None
        try:
            n = len(wb.sheetnames)
            match n:
                case 1:
                    return "ozon"
                case _ if n > 5:
                    return "wh"
                case _:
                    return "wb"
        finally:
            try:
                wb.close()
            except Exception:
                pass

    @staticmethod
    def detect_all(files, logger) -> dict:
        """
        Роль:
            Сводка пишется и в report (для log_подготовка.txt),
            и в info (для общего отчёта). Каждый файл опознаётся
            независимо: если один detect упадёт с исключением —
            остальные продолжат, файл пойдёт как None.
            Перед опознанием каждого файла ставится статус
            «Опознание: {имя файла}».:
            Сводка пишется и в report (для log_подготовка.txt),
            и в info (для общего отчёта). Каждый файл опознаётся
            независимо: если один detect упадёт с исключением —
            остальные продолжат, файл пойдёт как None.
        """
        result: dict = {}
        for path in files:
            logger.status(f"Опознание: {Path(path).name}")
            try:
                result[path] = FileTypeDetector.detect(path)
            except Exception as e:
                logger.warning(
                    f"\n{Path(path).name}: ошибка опознания ({e})"
                )
                result[path] = None

        lines = ["\nОпознание входных файлов:"]
        counts = {"wb": 0, "ozon": 0, "wh": 0, None: 0}
        for path, t in result.items():
            counts[t] = counts.get(t, 0) + 1
            label = t.upper() if t else "Неопознан"
            lines.append(f"  {Path(path).name}: {label}")
        lines.append(
            f"  Итого: WB {counts.get('wb', 0)}, "
            f"Ozon {counts.get('ozon', 0)}, "
            f"Склад {counts.get('wh', 0)}, "
            f"Неопознанных {counts.get(None, 0)}"
        )
        summary = "\n".join(lines)
        logger.fanout(summary, logger.channels.REPORT, logger.channels.INFO_LOG)
        return result


class WarehouseReportReader(BaseMpReportReader):
    """Читает складские ячейки без даты и цены, допускает склеенные КИЗы."""

    _REQUIRED_SHEETS = ()
    _DESCRIPTION = "отчёт склада"
    ALWAYS_ADD = True
    SPLIT_GLUED = True

    @classmethod
    def summary_templates(cls) -> dict[str, str]:
        """Исключает проверки прошлых продаж, неприменимые к складу."""
        templates = super().summary_templates()
        templates.pop("skipped_no_return")
        templates.pop("skipped_date_before_return")
        return templates

    @classmethod
    def _iter_source(cls, wb, skipped, logger):
        """Возвращает непустые значения всех листов без фильтрации продаж."""
        for name in wb.sheetnames:
            for value in WorkbookReader.iter_cells(wb[name]):
                yield MpSourceRow(ExcelWorker.to_str(value))


@dataclass
class SheetInfo:
    """Описание одного листа складского отчёта.

    Роль:
        Результат первого прохода WarehouseReportWriter.scan.
        По нему PreparationService собирает unresolved — листы
        без продавца, которые попадут в окно резолвера.

    Поля:
        sheet_name — имя листа в исходном файле.
        seller — найденный Seller или None.
        is_empty — True, если на листе нет ни одной непустой ячейки.
    """
    sheet_name: str
    seller: "Seller | None"
    is_empty: bool

class WarehouseReportWriter:
    """Разбивка складского отчёта по продавцам.

    Роль:
        Берёт один исходный .xlsx (склад ЧЗ МП), проходит по
        всем листам, определяет продавца по имени листа и
        складывает содержимое в отдельный файл на продавца
        в папке «Отчёты».

    Формат записи:
        Все непустые ячейки листа — построчно слева направо,
        сверху вниз — каждая в отдельную строку столбца B.
        Шапки нет. Порядок ячеек — как их выдаёт openpyxl
        при обходе iter_rows(values_only=True).

    Имена файлов:
        "Отчёт_склада_{safe_name}_{date_str}.xlsx",
        где safe_name — TextUtils.sanitize_filename(seller.name).
        Если файл уже есть — дополняется через WorkbookWriter.append_rows,
        иначе создаётся через WorkbookWriter.create.

    Все методы — @staticmethod, состояние не хранится.
    """

    @staticmethod
    def scan(source_path, sellers, logger) -> list:
        """Первый проход: собирает SheetInfo по всем листам.

        Вход:
            source_path — путь к складскому .xlsx.
            sellers — список Seller для сопоставления.
            logger — LoggerV2.

        Выход:
            list[SheetInfo] — по одной записи на лист.
            При неоткрывшемся исходнике — [].

        Роль:
            Единственный лист с seller is None и is_empty=False
            попадёт в unresolved PreparationService и уйдёт в
            окно резолвера. Второй проход (write) открывает
            файл заново — по контракту Пользователя.
        """
        results: list = []

        wb = WorkbookOpener.open(
            source_path, logger=logger, description="склад",
            read_only=True,
        )
        if wb is None:
            return results

        try:
            for sheet_name in wb.sheetnames:
                seller = ExcelHelper.find_seller_by_sheet_name(
                    wb, sellers, sheet_name,
                )
                sheet = wb[sheet_name]
                is_empty = not any(
                    cell
                    for row in sheet.iter_rows(values_only=True)
                    for cell in row
                    if cell is not None
                    and not (isinstance(cell, str) and not cell.strip())
                )
                results.append(SheetInfo(
                    sheet_name=sheet_name,
                    seller=seller,
                    is_empty=is_empty,
                ))
        finally:
            try:
                wb.close()
            except Exception:
                pass

        return results

    @staticmethod
    def write(source_path, decisions, returns_txt_path, reports_dir,
              sellers, date_str, logger) -> dict:
        """Второй проход: разбивает складской отчёт по решениям.

        Вход:
            source_path — путь к исходному складскому .xlsx.
            decisions — dict[norm_key, (kind, target)] из
                build_decisions_from_result. Ключ — нормализованное
                имя листа.
            returns_txt_path — Path к общему файлу возвратов.
            reports_dir — папка «Отчёты» рабочей папки.
            sellers — список Seller.
            date_str — строка даты задачи ("D_M_YYYY").
            logger — LoggerV2.

        Выход:
            dict {"created", "appended", "skipped_garbage",
            "written_unknown", "written_returns", "files"}. При
            неоткрывшемся исходнике — все нули, "files" пуст.

        Роль:
            Для каждого листа выбирает цель:
                — decision None + seller найден → обычный путь
                  (Отчёт_склада_{seller}_{date}.xlsx);
                — decision None + seller None → пропуск
                  (защита, scan таких не должен пропускать);
                — ("seller", target) → пишем в файл target;
                — ("garbage", None) → пропуск со счётчиком;
                — ("unknown", None) → сохраняем как
                  «Неопознанный отчёт {sheet}_{date}.xlsx»;
                — ("returns", None) → дописываем КИЗы в общий
                  returns.txt через ReturnsTxtWriter.
            Пустые листы (нет непустых ячеек) пропускаются без
            счётчика — как в прежнем split (skipped_empty).
        """
        stats = {
            "created": 0,
            "appended": 0,
            "skipped_garbage": 0,
            "written_unknown": 0,
            "written_returns": 0,
            "files": [],
        }

        wb = WorkbookOpener.open(
            source_path, logger=logger, description="склад",
            read_only=True,
        )
        if wb is None:
            return stats

        try:
            for sheet_name in wb.sheetnames:
                norm_sheet = TextUtils.normalize(sheet_name)
                decision = decisions.get(norm_sheet)
                seller = ExcelHelper.find_seller_by_sheet_name(
                    wb, sellers, sheet_name,
                )

                sheet = wb[sheet_name]
                cells: list = []
                for row in sheet.iter_rows(values_only=True):
                    for cell in row:
                        if cell is None:
                            continue
                        if isinstance(cell, str) and not cell.strip():
                            continue
                        cells.append(cell)

                # Пустой лист — пропуск без счётчика.
                if not cells:
                    continue

                # Определение цели.
                match decision:
                    case None if seller is not None:
                        target_name = seller.name
                    case None:
                        # Защита: scan такие листы не должен
                        # пропускать, но не падаем.
                        continue
                    case ("seller", value):
                        target_name = value
                    case ("garbage", _):
                        stats["skipped_garbage"] += 1
                        continue
                    case ("unknown", _):
                        safe_sheet = TextUtils.sanitize_filename(
                            sheet_name,
                        )
                        unknown_name = (
                            f"Неопознанный отчёт "
                            f"{safe_sheet}_{date_str}.xlsx"
                        )
                        dst = reports_dir / unknown_name
                        WorkbookWriter.create(
                            dst, headers=None,
                            rows=[(v,) for v in cells],
                            sheet_name="Склад", logger=logger,
                        )
                        stats["written_unknown"] += 1
                        if unknown_name not in stats["files"]:
                            stats["files"].append(unknown_name)
                        continue
                    case ("returns", _):
                        ReturnsTxtWriter.append_cells(
                            cells, returns_txt_path, logger,
                        )
                        stats["written_returns"] += 1
                        if returns_txt_path.name not in stats["files"]:
                            stats["files"].append(returns_txt_path.name)
                        continue
                    case _:
                        # Неизвестный kind — защита, пропуск.
                        continue

                # Запись к target_name.
                safe_name = TextUtils.sanitize_filename(target_name)
                file_name = (
                    f"Отчёт_склада_{safe_name}_{date_str}.xlsx"
                )
                dst = reports_dir / file_name
                rows = [(v,) for v in cells]

                if dst.exists():
                    WorkbookWriter.append_rows(
                        dst, rows, logger=logger,
                    )
                    stats["appended"] += 1
                else:
                    WorkbookWriter.create(
                        dst, headers=None, rows=rows,
                        sheet_name="Склад", logger=logger,
                    )
                    stats["created"] += 1
                if file_name not in stats["files"]:
                    stats["files"].append(file_name)
        finally:
            try:
                wb.close()
            except Exception:
                pass

        return stats

class ReturnsTxtWriter:
    """Единая точка append в общий returns.txt.

    Роль:
        Не знает, откуда пришли cells — WB-файл, Ozon-файл или
        лист склада. Извлекает из ячеек КИЗы через
        KizUtils.clean_kiz_for_storage, пишет их в файл построчно,
        файл открыт в режиме append. Фильтрация мусора —
        ответственность clean_kiz_for_storage.
    """

    @staticmethod
    def append_cells(cells, path, logger) -> int:
        """Дописывает КИЗы из cells в файл path.

        Вход:
            cells — итерируемое ячеек (любые значения, будут
                    приведены к str).
            path — Path к файлу возвратов. Родительская папка
                    будет создана через PathManager.ensure_dir.
            logger — LoggerV2 или None. Передаётся в
                    clean_kiz_for_storage = None: фильтрация
                    молчаливая, без спама в лог.

        Выход:
            int — сколько строк фактически записано в файл
            (после дедупликации внутри clean_kiz_for_storage
            и отбрасывания непустых).

        Роль:
            Единая точка записи возвратов. WB/Ozon/склад могут
            писать сюда одновременно за один прогон — файл
            открывается в режиме append и создаётся, если его
            нет.
        """
        path_obj = Path(path)
        PathManager.ensure_dir(path_obj.parent)

        written = 0
        with open(path_obj, "a", encoding="utf-8") as f:
            for cell in cells:
                raw = str(cell).strip()
                if not raw:
                    continue
                storage_list = KizUtils.clean_kiz_for_storage(
                    raw, logger=None,
                )
                for k in storage_list:
                    f.write(k + "\n")
                    written += 1

        return written


class WBReportReader(BaseMpReportReader):
    """Выбирает продажи WB и связывает их с датами сборочных заданий."""

    _REQUIRED_SHEETS = ("КИЗ",)
    _DESCRIPTION = "отчёт МП"
    REPORT_INVALID = True

    @staticmethod
    def _load_dates(wb):
        """Сопоставляет нормализованные номера заданий с календарными датами."""
        if "Сборочные задания" not in wb.sheetnames:
            return {}
        tasks = WorkbookReader.read_mapping(
            wb["Сборочные задания"], {"task": "A", "created": "D"},
            "task", "created", area=((2, 1), None),
            filters={"created": True},
            normalizers={"created": bool},
        )
        dates = {}
        for task, value in tasks.items():
            if isinstance(value, datetime):
                day = value.date()
            elif isinstance(value, date):
                day = value
            else:
                parsed = DateParser.parse_any(value, DateParser.KIZ_FORMATS)
                day = parsed.date() if parsed else None
            dates[ExcelWorker.to_str(task)] = day
        return dates

    @classmethod
    def summary_templates(cls) -> dict[str, str]:
        """Добавляет число цен из отчёта WB."""
        templates = super().summary_templates()
        templates["prices"] = "Цен собрано: {prices}"
        return templates

    @classmethod
    def _iter_source(cls, wb, skipped, logger):
        """Выдаёт исходные КИЗы продаж с датой создания задания и ценой."""
        dates = cls._load_dates(wb)
        columns = {"task": "A", "kiz": "C", "price": "E", "operation": "I"}
        for task, raw_kiz, value, operation in WorkbookReader.iter_values(
            wb["КИЗ"], columns, area=((2, 1), None),
        ):
            label = ExcelWorker.to_str(operation)
            if not raw_kiz or not task or label.upper() != "ПРОДАЖА":
                key = label or "(пусто)"
                skipped[key] = skipped.get(key, 0) + 1
                continue
            try:
                price = float(value)
            except (TypeError, ValueError):
                price = None
            if price is not None and (not isfinite(price) or price <= 0):
                price = None
            yield MpSourceRow(raw_kiz, dates.get(ExcelWorker.to_str(task)), price)


        if skipped:
            cls.report_skipped_types(
                logger, skipped, title="  Пропущено строк по типу операции:",
            )
        else:
            logger.report(
                "  Все строки прошли фильтр по типу операции 'Продажа'"
            )


class OZONReportReader(BaseMpReportReader):
    """Выбирает чеки продажи FBS и дату фискализации Ozon."""

    _REQUIRED_SHEETS = ("Отчет",)
    _DESCRIPTION = "отчёт Ozon"

    HEADER_VARIANTS = {
        "sale_date":  ["Дата фискализации"],
        "check_type": ["Тип чека"],
        "scheme":     ["Схема продажи"],
        "kiz":        ["Код маркировки"],
    }

    FALLBACK_COLUMNS = {
        "sale_date": 0, "check_type": 2, "scheme": 6, "kiz": 8,
    }

    @classmethod
    def _iter_source(cls, wb, skipped, logger):
        """Проверяет схему до типа чека и учитывает первую причину пропуска."""
        sheet = wb["Отчет"]
        header_row, columns = WorkbookReader.find_header_row_and_columns(
            sheet, cls.HEADER_VARIANTS,
            required_fields=tuple(cls.HEADER_VARIANTS),
        )
        if header_row is None or columns is None:
            logger.warning(
                "Не удалось найти заголовки Ozon-отчёта по именам, "
                "использую фиксированные индексы (0, 2, 6, 8)"
            )
            header_row = 1
            columns = dict(cls.FALLBACK_COLUMNS)

        for scheme, check, raw_kiz, raw_date in WorkbookReader.iter_values(
            sheet, columns, fields=("scheme", "check_type", "kiz", "sale_date"),
            area=((header_row + 1, 1), None),
        ):
            scheme = ExcelWorker.to_str(scheme)
            check = ExcelWorker.to_str(check)
            if scheme.upper() != "FBS":
                key = f"схема: {scheme or '(пусто)'}"
            elif check.upper() != "ПРОДАЖА":
                key = f"тип чека: {check or '(пусто)'}"
            else:
                if not raw_kiz or not raw_date:
                    continue
                parsed = DateParser.parse_iso_datetime(raw_date)
                if parsed is None:
                    logger.warning(
                        f"Не удалось распарсить дату '{raw_date}' "
                        f"для КИЗа {str(raw_kiz)[:31]}. Использую сегодняшнюю."
                    )
                yield MpSourceRow(raw_kiz, parsed.date() if parsed else date.today())
                continue
            skipped[key] = skipped.get(key, 0) + 1

        cls.report_skipped_types(logger, skipped, title="  Пропущено строк по типу:")


class BestMarkSalesReader:
    """Подготавливает данные BestMark для установки цен в sells_fbs."""

    @staticmethod
    def read(sheet, allowed_owners, *, seller):
        """Возвращает заголовки, отобранные строки с номерами, статистику и данные КИЗов.

        Данные каждого КИЗа фиксируются до исключения строки из таблицы.
        Владельцы учитываются независимо от статуса. Заголовки и данные
        переставляются одинаково, без изменения исходного листа.
        """
        report = BestMarkReport(sheet)
        required = ("kiz", "status", "product_name", "brand", "gtin", "owner_company")
        source = report.resolve_columns(required)
        target = report.columns()
        positions = {target[key]: index for key, index in source.items()}
        available = report.resolve_columns()
        slot = target["verification"]
        if "verification" in available:
            positions[slot] = available["verification"]
        elif (slot in positions.values()
              or not ExcelWorker.is_empty(ExcelWorker.get_value(report.headers, slot))):
            raise ValueError("Не удалось определить столбец для записи цены")
        width = max(len(report.headers), max(positions) + 1)
        order = ExcelWorker.column_order(width, positions)
        headers = ExcelWorker.extract_values(report.headers, order)
        kept = []
        processing: dict[str, KizProcessingData] = {}
        stats = {"status": {}, "owner": {}, "total_kept": 0, "total_removed": 0}
        for number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            owner = ExcelWorker.to_str(ExcelWorker.get_value(row, source["owner_company"]))
            status = ExcelWorker.to_str(ExcelWorker.get_value(row, source["status"]))
            valid_owner = bool(owner) and TextUtils.normalize(owner) in allowed_owners
            normalized_status = status.upper()
            kiz = ExcelWorker.to_str(ExcelWorker.get_value(row, source["kiz"]))
            if kiz:
                reason = None
                if not valid_owner:
                    reason = "владелец"
                elif normalized_status not in ("В ОБОРОТЕ", "ВЫБЫЛ"):
                    reason = "статус"
                brand = None
                if reason is None:
                    brand = ExcelWorker.to_str(ExcelWorker.get_value(row, source["brand"]))
                data = KizProcessingData(
                    seller=seller, brand=brand, status=normalized_status,
                    exclusion_reason=reason,
                )
                if kiz in processing:
                    KizUtils.merge_processing_data(
                        processing[kiz], data,
                        priority_status="ВЫБЫЛ", priority_reason="владелец",
                    )
                else:
                    processing[kiz] = data
            if not valid_owner:
                key = owner or "(пусто)"
                stats["owner"][key] = stats["owner"].get(key, 0) + 1
            if normalized_status != "В ОБОРОТЕ":
                key = status or "(пусто)"
                stats["status"][key] = stats["status"].get(key, 0) + 1
            elif valid_owner:
                kept.append((number, ExcelWorker.extract_values(row, order)))
                continue
            stats["total_removed"] += 1
        stats["total_kept"] = len(kept)
        return headers, kept, stats, processing



class FbsFinalWriter:
    """Сохраняет рассчитанные цены или восстанавливает результат из памяти."""

    @staticmethod
    def _price_lines(rows):
        """Извлекает проверенные пары КИЗ и цена без заголовка."""
        for row in rows:
            kiz = ExcelWorker.to_str(row[PriceFiller.KIZ_COL - 1])
            price = row[PriceFiller.PRICE_COL - 1]
            if not kiz or kiz == PriceFiller.HEADER_KIZ:
                continue
            if not NumberParser.is_numeric(price):
                raise ValueError(f"Нет цены для КИЗа {kiz}")
            yield f"{kiz}\t{price}"

    @classmethod
    def save(cls, workbook, working, final, recovery, logger, *,
             current_prices=None, stats=None):
        """Объединяет результаты до создания аварийного снимка."""
        if not final.is_file():
            output, count = cls._save_with_recovery(workbook, working, final, recovery, logger)
            if output and stats is not None:
                stats.inc_many({"saved_new_prices": count, "saved_total_rows": count})
            return output

        logger.status(f"Дополнение итогового файла: {final.name}")
        previous = WorkbookOpener.open(
            final, logger=logger, read_only=False, raise_on_error=True,
        )
        if previous is None:
            raise OSError(f"Не удалось открыть существующий ИТОГ: {final.name}")
        try:
            target, source = previous.active, workbook.active
            cls.validate_headers(target, source)
            logger.debug(f"merge_rows: destination_rows={target.max_row}, source_rows={source.max_row}")
            old = target.max_row - 1
            added, repeated, updated = cls.merge_rows(target, source, current_prices or {})
            logger.report(
                f"Обнаружен существующий {final.name}.\n"
                f"Предыдущий результат: {old} КИЗов\nТекущий проход: {added + repeated} КИЗов\n"
                f"Добавлено: {added}\nПовторных: {repeated}\nОбновлено цен: {updated}\n"
                f"Сохранено предыдущих цен при совпадении: {repeated - updated}\n"
                f"Итоговое количество: {old + added}"
            )
            result, count = cls._save_with_recovery(previous, working, final, recovery, logger)
            if result and stats is not None:
                stats.inc_many({
                    "merged_files": 1,
                    ("merged_added", "saved_new_prices"): added,
                    "merged_repeated": repeated,
                    ("merged_updated", "saved_updated_prices"): updated,
                    "preserved_prices": repeated - updated,
                    "saved_total_rows": count,
                })
            return result
        finally:
            previous.close()

    @staticmethod
    def validate_headers(target, source):
        """Исключает объединение листов с разными структурами."""
        if (target.max_column < max(PriceFiller.KIZ_COL, PriceFiller.PRICE_COL)
                or next(target.values) != next(source.values)):
            raise ValueError("Несовместимые заголовки итоговых файлов")

    @staticmethod
    def merge_rows(destination, source, current_prices):
        """Дополняет лист по короткому КИЗу. Повторы получают только свежую цену WB."""
        positions = {}
        last_row = destination.max_row
        added = repeated = updated = 0
        for sheet in (destination, source):
            for number, row in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
                raw = row[PriceFiller.KIZ_COL - 1]
                if not raw and not any(row):
                    continue
                kiz = KizUtils.extract_storage_kiz(str(raw).strip())
                if not kiz:
                    raise ValueError(f"Некорректный КИЗ при объединении: {raw}")
                if sheet is destination:
                    positions.setdefault(kiz, number)
                elif kiz not in positions:
                    destination.append(row)
                    last_row += 1
                    positions[kiz] = last_row
                    added += 1
                else:
                    repeated += 1
                    price = current_prices.get(kiz)
                    cell = destination.cell(positions[kiz], PriceFiller.PRICE_COL)
                    if price is not None and price != cell.value:
                        cell.value = price
                        updated += 1
        return added, repeated, updated

    @classmethod
    def _save_with_recovery(cls, workbook, working, final, recovery, logger):
        """Возвращает путь и число сохранённых строк с ценой либо (None, 0).

        Снимок значений независим от книги. В памяти он живёт до завершения
        попыток для одного продавца. Цены не пересчитываются.
        """
        sheet = workbook.active
        title = sheet.title
        values = sheet.iter_rows(values_only=True)
        headers = next(values)
        rows = tuple(values)
        count = sum(
            1 for row in rows
            if len(row) >= max(PriceFiller.KIZ_COL, PriceFiller.PRICE_COL)
            and row[PriceFiller.KIZ_COL - 1]
            and NumberParser.is_numeric(row[PriceFiller.PRICE_COL - 1])
        )
        try:
            workbook.save(working)
            working.replace(final)
            return final, count
        except Exception as error:
            logger.warning(f"Ошибка записи {final.name}: {error}")

        if not logger.critical(
            f"Не удалось сохранить итоговый файл «{final.name}». "
            "Данные сохранены в памяти до завершения восстановления. "
            "Повторить попытку под другим именем?", can_influence=True,
        ):
            return None, 0

        if WorkbookWriter.create(recovery, headers, rows, sheet_name=title, exclusive=True):
            return recovery, count
        logger.warning(f"Не удалось записать резервный Excel: {recovery.name}")
        if not logger.critical(
            "Повторная ошибка записи. Выгрузить КИЗы и цены в TXT?",
            can_influence=True,
        ):
            return None, 0

        txt = recovery.with_suffix(".txt")
        try:
            lines = list(cls._price_lines(rows))
            if lines and TextFileWriter.write(txt, items=lines, exclusive=True):
                return txt, len(lines)
        except (ValueError, IndexError) as error:
            logger.warning(f"Ошибка подготовки {txt.name}: {error}")
        logger.critical(
            f"Не удалось сохранить «{txt.name}». Данные продавца "
            "не будут записаны в базу КИЗов. Исходный файл BestMark сохранён."
        )
        return None, 0
