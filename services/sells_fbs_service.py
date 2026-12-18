"""
Сервисы ЧЗ МП: подготовка, обработка файлов, проверка.

Содержит три сервиса:
    PreparationService      — подготовка: опознание, копирование,
                             разбор склада, чтение отчётов,
                             разрешение конфликтов, финализация.
    FinalProcessingService  — обработка предитоговых файлов, продажи,
                             дубли, установка цен, ИТОГ-файлы.
    DataVerificationService — необязательная проверка: сверка КИЗов
                             из отчётов с файлами BestMark / ИТОГ.

Роль в программе:
    Вызываются из SellsFBSWindow по кнопкам пайплайна. Каждый сервис
    работает через TaskContext — единую точку рабочей папки и
    логирования. Сервисы независимы: порядок задаёт UI.
"""

from pathlib import Path
from utils.context import TaskContext
from utils.excel_helper import (
    ExcelHelper, WorkbookOpener, WorkbookWriter,
)
from utils.matchers import Matcher
from utils.txt_helper import TextFileWriter
from utils.text_utils import TextUtils
from utils.file_helper import FileHelper, FilenameUtils
from utils.parsers import DateParser, PreFinalRow
from datetime import datetime
from utils.price_utils import AveragePriceResolver, PriceFiller
from utils.sells_fbs_report_utils import (
    WBReportReader, OZONReportReader,
    WarehouseReportReader, WarehouseReportWriter,
    FileTypeDetector, ReturnsTxtWriter,
)
from utils.path_manager import PathManager
from utils.sales_file_generator import (
    SalesFileGenerator, SalesDuplicatesResolver,
)
from utils.documents.sales_xml_regenerator import SalesXmlGenerator
from utils.fbs_buferprices import FbsBufferPrices
from utils.fbs_bufferkiz import FbsBufferKiz
from utils.kiz_utils import KizUtils
from services.kiz_validator import KizValidator
from services.subservices.logging import Channel, Stats

class PreparationService:
    """Сервис шага «Подготовка»: опознание, копирование, разбор,
    чтение отчётов, разрешение конфликтов, финализация.

    Роль:
        Фазы:
            TaskContext и логгер,
            опознание входных файлов,
            копирование склада,
            сбор неизвестных имён,
            копирование отчётов МП,
            разбивка склада,
            чтение отчётов в одном batch-контексте KizStorage,
            разрешение конфликтов КИЗов,
            финализация (цены, .txt, сводки),
            очистка устаревших записей.

    Публичный API:
        prepare(target_dir, files=None, sellers=None).
    """

    # Ярлыки источников для разрешения конфликтов.
    # Коды: 0 — склад, 1 — WB, 2 — Ozon.
    _SOURCE_LABELS = {0: "ЧЗ МП", 1: "WB", 2: "Ozon"}

    # Подписи для Stats.result(): {ключ: [подпись, ...]}.
    _STAT_LABELS = {
        "copied_wb": ["WB"],
        "copied_ozon": ["Ozon"],
        "copied_wh": ["Склад (ЧЗ МП)"],
        "copied_unknown": ["Неопознанные"],
        "copied_garbage": ["Мусор"],
        "processed_returns": ["Возвраты"],
        "exists": ["Уже существует"],
        "error": ["Ошибка копирования"],
        "sellers_wb": ["WB"],
        "sellers_ozon": ["Ozon"],
        "created": ["Создано"],
        "appended": ["Дополнено"],
        "skipped_garbage": ["Мусор"],
        "written_unknown": ["Неопознанных"],
        "written_returns": ["Возвратов"],
        "conflict_count": ["Найдено конфликтов КИЗов между продавцами"],
    }

    def __init__(self, kiz_validator, log_manager_v2,
                 seller_unknown_resolver=None) -> None:
        """Конструктор.

        Вход:
            kiz_validator — KizValidator.
            log_manager_v2 — LogManagerV2.
            seller_unknown_resolver — Callable[[dict, dict], dict] |
                None. Вызывается из фонового потока, возвращает
                {total, resolved, skipped, decisions}.
        """
        self.kiz_validator = kiz_validator
        self._log_manager_v2 = log_manager_v2
        self._seller_unknown_resolver = seller_unknown_resolver

    # ============================================================
    # Приватные методы: опознание
    # ============================================================

    def _detect_all(self, files, logger) -> dict:
        """Определяет типы файлов и логирует сводку.

        Вход:
            files — список путей.
            logger — LoggerV2.

        Выход:
            dict {path: "wb"|"ozon"|"wh"|None}.

        Роль:
            Тонкая обёртка над FileTypeDetector.detect_all.
            Обход по файлам и логирование сводки (в report
            и в info) живут в детекторе — здесь только вызов.
        """
        return FileTypeDetector.detect_all(files, logger)

    def _resolve_seller_info(self, src_path, ctx, sellers, decision,
                             file_type, logger):
        """Определяет параметры продавца и обрабатывает решения.

        Возвращает (seller_key, seller_name, safe_name, early_result).
        Если early_result не None — это статус для раннего выхода
        (garbage, unknown, error). Иначе — просто параметры.
        """
        found = Matcher.many(
            sellers, "keys", src_path.stem.lower()
        )
        if len(found) == 1:
            seller = found[0]
            logger.report(f"  Продавец: {seller.name}")
            return (
                seller.name, seller.name,
                TextUtils.sanitize_filename(seller.name), None,
            )
        if decision is None:
            safe_name = TextUtils.sanitize_filename(src_path.stem)
            logger.warning(f"\n{src_path.name}: продавец не определён")
            logger.report(" Продавец не определён")
            return src_path.stem, None, safe_name, None

        match decision[0]:
            case "seller":
                target = decision[1]
                logger.report(f"  Продавец (по решению): {target}")
                return target, target, TextUtils.sanitize_filename(target), None
            case "garbage":
                logger.report("  Мусор (по решению)")
                return "", None, "", {"status": "garbage", "type": file_type}
            case "unknown":
                safe_stem = TextUtils.sanitize_filename(src_path.stem)
                new_name = FilenameUtils.format_with_extension(
                    f"Неопознанный отчёт {safe_stem} {{date}}",
                    ctx.date_str,
                )
                dst = ctx.reports_dir / new_name
                result = FileHelper.copy_file_with_log(
                    src_path, dst, logger,
                    description="неопознанный отчёт", overwrite=False,
                )
                return "", None, "", {
                    "status": result["status"],
                    "type": "unknown",
                    "seller_name": None,
                    "dst_name": new_name,
                }
            case _:
                return "", None, "", {"status": "error", "type": file_type}

    def _process_returns_decision(self, src_path, ctx, returns_txt_path,
                                  sheet_name, col_index, logger) -> None:
        """Читает КИЗы из указанного листа и дописывает в возвраты.txt."""
        logger.report("  Возвраты (по решению)")
        cells = []
        wb = WorkbookOpener.open(
            src_path, logger=None, read_only=True,
        )
        if wb is not None:
            try:
                if sheet_name in wb.sheetnames:
                    sheet = wb[sheet_name]
                    for row in sheet.iter_rows(values_only=True):
                        if len(row) > col_index:
                            cells.append(row[col_index])
            finally:
                try:
                    wb.close()
                except Exception:
                    pass
        ReturnsTxtWriter.append_cells(
            cells, returns_txt_path, logger,
        )

    # ============================================================
    # Приватные методы: опознание
    # ============================================================

    # ============================================================

    def _copy_wb_file(self, src_path, ctx, logger, sellers,
                      stats, returns_txt_path,
                      decision=None) -> dict:
        """Копирует WB-отчёт (учитывая decision)."""
        if decision is not None and decision[0] == "returns":
            self._process_returns_decision(
                src_path, ctx, returns_txt_path, "КИЗ", 2, logger
            )
            return {"status": "returns", "type": "wb"}

        seller_key, seller_name, safe_name, early = self._resolve_seller_info(
            src_path, ctx, sellers, decision, "wb", logger
        )
        if early is not None:
            return early

        counters = stats.bucket("seller_counters")
        counter_key = (seller_key, "wb")
        idx = counters.get(counter_key, 0) + 1
        counters[counter_key] = idx

        template = f"Отчёт_WB_{safe_name} {{date}}"
        if idx == 1:
            new_name = FilenameUtils.format_with_extension(
                template, ctx.date_str,
            )
        else:
            new_name = FilenameUtils.format_with_extension(
                template, ctx.date_str, index=idx,
            )
        dst = ctx.reports_dir / new_name
        result = FileHelper.copy_file_with_log(
            src_path, dst, logger,
            description="отчёт WB", overwrite=False,
        )
        return {
            "status": result["status"],
            "type": "wb",
            "seller_name": seller_name,
            "dst_name": new_name,
        }

    def _copy_ozon_file(self, src_path, ctx, logger, sellers,
                        stats, returns_txt_path,
                        decision=None) -> dict:
        """Копирует Ozon-отчёт (учитывая decision)."""
        if decision is not None and decision[0] == "returns":
            self._process_returns_decision(
                src_path, ctx, returns_txt_path, "Отчет", 8, logger
            )
            return {"status": "returns", "type": "ozon"}

        seller_key, seller_name, safe_name, early = self._resolve_seller_info(
            src_path, ctx, sellers, decision, "ozon", logger
        )
        if early is not None:
            return early

        counters = stats.bucket("seller_counters")
        counter_key = (seller_key, "ozon")
        idx = counters.get(counter_key, 0) + 1
        counters[counter_key] = idx

        template = f"Отчёт_OZON_{safe_name} {{date}}"
        if idx == 1:
            new_name = FilenameUtils.format_with_extension(
                template, ctx.date_str,
            )
        else:
            new_name = FilenameUtils.format_with_extension(
                template, ctx.date_str, index=idx,
            )
        dst = ctx.reports_dir / new_name
        result = FileHelper.copy_file_with_log(
            src_path, dst, logger,
            description="отчёт Ozon", overwrite=False,
        )
        return {
            "status": result["status"],
            "type": "ozon",
            "seller_name": seller_name,
            "dst_name": new_name,
        }

    def _copy_wh_file(self, src_path, ctx, logger,
                      stats) -> dict:
        """Копирует складской отчёт под именем «Склад_{date}»."""
        counters = stats.bucket("seller_counters")
        counter_key = ("_wh_", "wh")
        idx = counters.get(counter_key, 0) + 1
        counters[counter_key] = idx

        template = "Склад_{date}"
        if idx == 1:
            new_name = FilenameUtils.format_with_extension(
                template, ctx.date_str,
            )
        else:
            new_name = FilenameUtils.format_with_extension(
                template, ctx.date_str, index=idx,
            )
        dst = ctx.reports_dir / new_name
        result = FileHelper.copy_file_with_log(
            src_path, dst, logger,
            description="склад", overwrite=False,
        )
        return {
            "status": result["status"],
            "type": "wh",
            "dst_name": new_name,
        }
    # ============================================================
    # Приватные методы: копирование
    # ============================================================

    def prepare(self, target_dir, files=None, sellers=None):
        """Запускает подготовку.

        Вход:
            target_dir — корневая папка задачи.
            files — список входных файлов (склад / WB / Ozon).
            sellers — список Seller. None → [].

        Выход: нет.
        """
        if sellers is None:
            sellers = []
        if files is None:
            files = []

        # ---------- Фаза 1. TaskContext + логгер. ----------
        ctx = TaskContext(
            target_dir,
            "ЧЗ_МП_{date}",
            "log_подготовка.txt",
            subfolders=["Логи", "Отчёты", "Обработка", "Продажи"],
        )
        logger = self._log_manager_v2.create_logger_v2(
            source="PreparationService.sells_fbs_service",
            domain="chz_mp",
            work_folder=ctx.logs_dir,
            log_filename="log_подготовка.txt",
        )
        logger.fanout(
            f"Подготовка от {ctx.today.strftime('%d.%m.%Y %H:%M')}",
            Channel.REPORT, separator=True,
        )
        logger.report(f"Рабочая папка: {ctx.work_folder}")

        # ---------- Фаза 1.1. Очистка буфера и старых записей. ----------
        FbsBufferKiz(ctx.processing_dir).clear()
        self.kiz_validator.load()
        deleted = self.kiz_validator.clean_old_entries(months=2)
        if deleted:
            logger.info(f"Очистка старых записей: удалено {deleted}.")

        # ---------- Фаза 2. Опознание. ----------
        logger.fanout(
            "Этап: Опознание файлов",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )

        try:
            detected = self._detect_all(files, logger)
        except Exception as e:
            logger.critical(
                f"Ошибка опознания файлов: {e}",
                can_influence=False,
            )
            detected = {}

        if not files:
            logger.warning("\nНет входных файлов для копирования")

        # ---------- Фаза 3. Копирование WH-файлов. ----------
        stats = Stats({
            "copied_wb": 0, "copied_ozon": 0, "copied_wh": 0,
            "copied_unknown": 0, "copied_garbage": 0,
            "processed_returns": 0, "exists": 0, "error": 0,
            "sellers_wb": set(), "sellers_ozon": set(),
        }, labels=self._STAT_LABELS)

        for src, file_type in detected.items():
            if file_type != "wh":
                continue
            logger.status(f"Обрабатывается: {Path(src).name}")
            logger.report(f"\nОбработка файла: {Path(src).name}")
            r = self._copy_wh_file(
                Path(src), ctx, logger, stats,
            )
            status = r.get("status")
            match status:
                case "copied":
                    stats.inc("copied_wh")
                case "exists":
                    stats.inc("exists")
                case _:
                    stats.inc("error")

        # ---------- Фаза 4. Сбор unresolved + context_map. ----------

        logger.fanout(
            "Этап: Сбор неизвестных",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )

        # R1: путь returns.txt готовим заранее — он нужен уже в фазе 5.
        returns_txt_dir = PathManager.ensure_dir(
            Path(ctx.target_dir) / ctx.date_str
            / f"Возвраты_{ctx.date_str}" / "Отчёты"
        )
        returns_txt_path = returns_txt_dir / "возвраты.txt"

        unresolved: dict = {}
        context_map: dict = {}

        # MP: WB/Ozon без продавца.
        for src, file_type in detected.items():
            if file_type not in ("wb", "ozon"):
                continue
            src_path = Path(src)
            found = Matcher.many(
                sellers, "keys", src_path.stem.lower()
            )
            if len(found) != 1:
                nk = TextUtils.normalize(src_path.stem)
                unresolved.setdefault(nk, []).append(src_path.stem)
                context_map.setdefault(nk, set()).add("mp")

        # WH: листы без продавца.
        wh_files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Склад_*.xlsx",
        )
        for wh_path in wh_files:
            sheets = WarehouseReportWriter.scan(
                wh_path, sellers, logger,
            )
            for info in sheets:
                if info.seller is not None or info.is_empty:
                    continue
                nk = TextUtils.normalize(info.sheet_name)
                unresolved.setdefault(nk, []).append(info.sheet_name)
                context_map.setdefault(nk, set()).add("wh")

        # Резолвер.
        result = {
            "total": 0, "resolved": 0,
            "skipped": len(unresolved), "decisions": {},
        }
        if unresolved:
            logger.status("Запрос решений по неизвестным именам")
            if self._seller_unknown_resolver is None:
                logger.report(
                    f"\nUI-резолвер не передан, {len(unresolved)} "
                    f"неизвестных имён остаются без решения"
                )
            else:
                try:
                    result = self._seller_unknown_resolver(
                        unresolved, context_map,
                    )
                except Exception as e:
                    logger.critical(
                        f"Ошибка резолвера неизвестных имён: {e}",
                        can_influence=False,
                    )
                    result = {
                        "total": 0, "resolved": 0,
                        "skipped": len(unresolved), "decisions": {},
                    }
            logger.info(
                f"\nРазрешение неизвестных имён: всего "
                f"{result['total']}, разрешено {result['resolved']}, "
                f"пропущено {result['skipped']}"
            )

        decisions = result.get("decisions", {})

        # ---------- Фаза 5. Копирование WB/Ozon с decisions. ----------
        logger.fanout(
            "Этап: Копирование отчётов МП",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )

        for src, file_type in detected.items():
            if file_type not in ("wb", "ozon"):
                continue
            src_path = Path(src)
            norm_stem = TextUtils.normalize(src_path.stem)
            decision = decisions.get(norm_stem)

            logger.status(f"Обрабатывается: {src_path.name}")
            logger.report(f"\nОбработка файла: {src_path.name}")

            if file_type == "wb":
                r = self._copy_wb_file(
                    src_path, ctx, logger, sellers,
                    stats, returns_txt_path, decision,
                )
            else:
                r = self._copy_ozon_file(
                    src_path, ctx, logger, sellers,
                    stats, returns_txt_path, decision,
                )

            status = r.get("status")
            rtype = r.get("type")
            seller_name = r.get("seller_name")

            match status:
                case "copied":
                    match rtype:
                        case "wb":
                            stats.inc("copied_wb")
                            if seller_name:
                                stats.add_unique("sellers_wb", seller_name)
                        case "ozon":
                            stats.inc("copied_ozon")
                            if seller_name:
                                stats.add_unique(
                                    "sellers_ozon", seller_name,
                                )
                        case _:
                            stats.inc("copied_unknown")
                case "exists":
                    stats.inc("exists")
                case "garbage":
                    stats.inc("copied_garbage")
                case "returns":
                    stats.inc("processed_returns")
                case _:
                    stats.inc("error")

        # Сводка копирования.
        copied_total = (
                stats["copied_wb"] + stats["copied_ozon"]
                + stats["copied_wh"] + stats["copied_unknown"]
                + stats["copied_garbage"] + stats["processed_returns"]
        )
        logger.lines(
            [
                stats.result("copied_wh"),
                stats.result("copied_wb"),
                stats.result("copied_ozon"),
                stats.result("copied_unknown"),
                stats.result("copied_garbage"),
                stats.result("processed_returns"),
            ],
            Channel.INFO_LOG, indent=2,
            title=(
                f"Скопировано всего: {copied_total}"
                if copied_total else None
            ),
        )
        not_copied = stats["exists"] + stats["error"]
        logger.lines(
            [stats.result("exists"), stats.result("error")],
            Channel.INFO_LOG, indent=2,
            title=(
                f"Не скопировано: {not_copied}"
                if not_copied else None
            ),
        )
        logger.lines(
            [stats.result("sellers_wb"), stats.result("sellers_ozon")],
            Channel.INFO_LOG, indent=2, title="Продавцы:",
        )
        # ---------- Фаза 6. Разбивка склада. ----------


        logger.fanout(
            "Этап: Разбивка склада",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )
        logger.status("Разбивка складских отчётов по продавцам")
        self._write_wh_reports(
            ctx, logger, sellers, decisions, returns_txt_path,
        )

        # ---------- Фаза 7. Чтение отчётов (единый batch). ----------
        logger.fanout(
            "Этап: Чтение отчётов",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )

        for seller in sellers:
            stats.bucket("kiz_by_seller").setdefault(
                seller.name, set(),
            )
            stats.bucket("prices_by_seller").setdefault(
                seller.name, {},
            )

        with self.kiz_validator.batch():
            wh_result = self._read_wh_reports(ctx, sellers, logger)
            wb_result = self._read_wb_reports(ctx, sellers, logger)
            ozon_result = self._read_ozon_reports(ctx, sellers, logger)

            self._merge_read_result(wh_result, stats)
            self._merge_read_result(wb_result, stats)
            self._merge_read_result(ozon_result, stats)

            stats.update_set(
                "wb_sellers_with_kiz",
                wb_result.get("sellers_with_kiz", set()),
            )
            stats.extend("missed_files", wh_result["missed"])
            stats.extend("missed_files", wb_result["missed"])
            stats.extend("missed_files", ozon_result["missed"])

        self._log_skipped_details(stats, sellers, logger)

        # ---------- Фаза 8. Разрешение конфликтов. ----------
        self._resolve_kiz_conflicts(stats, sellers, logger)

        # ---------- Фаза 9. Финализация. ----------
        logger.fanout(
            "Этап: Финализация",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )
        pending_sold = self._build_pending_sold(stats, logger)
        self._finalize_reports(
            ctx, logger, sellers,
            wh_result, wb_result, ozon_result,
            pending_sold, detected, stats,
        )

        # ---------- Финал. ----------
        logger.fanout(
            "Подготовка завершена",
            Channel.STATUS, Channel.REPORT, Channel.INFO_LOG,
            separator=True,
        )



    # ============================================================
    # Приватные методы: разбивка склада
    # ============================================================

    def _write_wh_reports(self, ctx, logger, sellers, decisions,
                          returns_txt_path) -> dict:
        """Второй проход по складским отчётам с учётом decisions."""
        wh_files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Склад_*.xlsx",
        )
        totals = Stats({
            "created": 0, "appended": 0,
            "skipped_garbage": 0, "written_unknown": 0,
            "written_returns": 0, "files": [],
        }, labels=self._STAT_LABELS)
        for file_path in wh_files:
            result = WarehouseReportWriter.write(
                file_path, decisions, returns_txt_path,
                ctx.reports_dir, sellers, ctx.date_str, logger,
            )
            totals.inc("created", result.get("created", 0))
            totals.inc("appended", result.get("appended", 0))
            totals.inc("skipped_garbage", result.get("skipped_garbage", 0))
            totals.inc("written_unknown", result.get("written_unknown", 0))
            totals.inc("written_returns", result.get("written_returns", 0))
            for file_name in result.get("files", []):
                if file_name not in totals["files"]:
                    totals["files"].append(file_name)

        lines = [
            totals.result("created"),
            totals.result("appended"),
            totals.result("skipped_garbage"),
            totals.result("written_unknown"),
            totals.result("written_returns"),
        ]
        if totals["files"]:
            lines.append("Сформированы отчёты:")
            lines.extend(
                f"  {file_name}" for file_name in sorted(totals["files"])
            )
        logger.lines(
            lines, Channel.INFO_LOG, indent=2, title="Разбивка склада:",
        )
        return totals

    # ============================================================
    # Приватные методы: чтение отчётов
    # ============================================================

    def _read_wh_reports(self, ctx, sellers, logger) -> dict:
        """Читает все «Отчёт_склада_*.xlsx».

        Выход:
            dict со стандартными ключами (см. _read_wb_reports).
            Источник 0 в kiz_owners.
        """
        files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Отчёт_склада_*.xlsx",
        )
        result = {
            "added": 0,
            "blocks": [],
            "missed": [],
            "sellers_with_kiz": set(),
            "kiz_by_seller": {},
            "prices_by_seller": {},
            "kiz_owners": {},
            "sold_records": {},
            "skipped_details": {},
        }
        today_str = ctx.today.strftime("%d.%m.%Y")

        total_files = len(files)
        for index, file_path in enumerate(files, start=1):
            try:
                logger.status(
                    f"Чтение склада ({index}/{total_files}): "
                    f"{file_path.name}"
                )
                read_result = WarehouseReportReader.read(
                    report_path=file_path,
                    sellers=sellers,
                    kiz_validator=self.kiz_validator,
                    logger=logger,
                )
                if read_result.reason is not None:
                    result["missed"].append(
                        (file_path.name, read_result.reason)
                    )
                    continue
                data = read_result.data
                if data is None:
                    continue

                result["added"] += data.added
                seller_name = data.seller.name
                result["kiz_by_seller"].setdefault(seller_name, set())
                result["kiz_by_seller"][seller_name].update(data.full_kizs)

                sold_bucket = result["sold_records"].setdefault(
                    seller_name, {},
                )
                for full_kiz, sold_date in data.sold_records.items():
                    sold_bucket.setdefault(full_kiz, sold_date)

                for full_kiz in data.full_kizs:
                    result["kiz_owners"].setdefault(full_kiz, []).append(
                        (seller_name, today_str, 0)
                    )

                block = [
                    f"Файл: {file_path.name}",
                    f"  Продавец: {seller_name}",
                    f"  Всего уникальных: {data.total_unique}",
                    f"  Добавлено: {data.added}",
                ]
                if data.skipped_no_return:
                    block.append(
                        f"  Уже проданы без возврата: "
                        f"{data.skipped_no_return}"
                    )
                if data.skipped_date_before_return:
                    block.append(
                        f"  Дата продажи раньше даты возврата: "
                        f"{data.skipped_date_before_return}"
                    )
                if data.skipped_dup:
                    block.append(
                        f"  Дубликаты в отчёте: {data.skipped_dup}"
                    )
                result["blocks"].append("\n".join(block))
                result["skipped_details"].setdefault(
                    seller_name, [],
                ).extend(data.skipped_details)
            except Exception as e:
                logger.critical(
                    f"Ошибка обработки файла {file_path.name}: {e}",
                    can_influence=False,
                )
                result["missed"].append(
                    (file_path.name, "ошибка чтения")
                )
                continue

        if result["blocks"]:
            logger.info("\n" + "\n\n".join(result["blocks"]))
        return result

    def _read_wb_reports(self, ctx, sellers, logger) -> dict:
        """Читает все «Отчёт_WB_*.xlsx».

        Выход:
            dict {
                added: int,
                blocks: list[str],
                missed: list[(file_name, reason)],
                sellers_with_kiz: set,
                kiz_by_seller: {seller_name: set(full_kiz)},
                prices_by_seller: {seller_name: {storage_kiz: price}},
                kiz_owners: {full_kiz: [(seller, date, src)]},
                sold_records: {full_kiz: "DD-MM-YYYY"},
                skipped_details: {seller_name: [detail, ...]},
            }
            Источник 1 в kiz_owners.
        """
        files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Отчёт_WB_*.xlsx",
        )
        result = {
            "added": 0,
            "blocks": [],
            "missed": [],
            "sellers_with_kiz": set(),
            "kiz_by_seller": {},
            "prices_by_seller": {},
            "kiz_owners": {},
            "sold_records": {},
            "skipped_details": {},
        }

        for file_path in files:
            try:
                logger.status(f"Обработка отчёта WB: {file_path.name}")
                read_result = WBReportReader.read(
                    report_path=file_path,
                    sellers=sellers,
                    kiz_validator=self.kiz_validator,
                    logger=logger,
                )
                if read_result.reason is not None:
                    result["missed"].append(
                        (file_path.name, read_result.reason)
                    )
                    continue
                data = read_result.data
                if data is None:
                    continue

                result["added"] += data.added
                seller_name = data.seller.name
                result["kiz_by_seller"].setdefault(seller_name, set())
                result["kiz_by_seller"][seller_name].update(data.full_kizs)
                result["prices_by_seller"].setdefault(seller_name, {})
                result["prices_by_seller"][seller_name].update(data.prices)
                result["sellers_with_kiz"].add(seller_name)

                sold_bucket = result["sold_records"].setdefault(
                    seller_name, {},
                )
                for full_kiz, sold_date in data.sold_records.items():
                    sold_bucket.setdefault(full_kiz, sold_date)

                for full_kiz in data.full_kizs:
                    result["kiz_owners"].setdefault(full_kiz, []).append(
                        (seller_name, data.kiz_dates.get(full_kiz), 1)
                    )

                block = [
                    f"Файл: {file_path.name}",
                    f"  Продавец: {seller_name}",
                    f"  Всего уникальных: {data.total_unique}",
                    f"  Добавлено: {data.added}",
                ]
                if data.skipped_no_return:
                    block.append(
                        f"  Уже проданы без возврата: "
                        f"{data.skipped_no_return}"
                    )
                if data.skipped_date_before_return:
                    block.append(
                        f"  Дата продажи раньше даты возврата: "
                        f"{data.skipped_date_before_return}"
                    )
                if data.skipped_dup:
                    block.append(
                        f"  Дубликаты в отчёте: {data.skipped_dup}"
                    )
                if data.prices:
                    block.append(f"  Цен собрано: {len(data.prices)}")
                result["blocks"].append("\n".join(block))
                result["skipped_details"].setdefault(
                    seller_name, [],
                ).extend(data.skipped_details)
            except Exception as e:
                logger.critical(
                    f"Ошибка обработки файла {file_path.name}: {e}",
                    can_influence=False,
                )
                result["missed"].append(
                    (file_path.name, "ошибка чтения")
                )
                continue

        if result["blocks"]:
            logger.info("\n" + "\n\n".join(result["blocks"]))
        return result

    def _read_ozon_reports(self, ctx, sellers, logger) -> dict:
        """Читает все «Отчёт_OZON_*.xlsx».

        Выход:
            Тот же формат, что _read_wb_reports, но prices_by_seller
            пуст — Ozon цены не собирает. Источник 2 в kiz_owners.
        """
        files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Отчёт_OZON_*.xlsx",
        )
        result = {
            "added": 0,
            "blocks": [],
            "missed": [],
            "sellers_with_kiz": set(),
            "kiz_by_seller": {},
            "prices_by_seller": {},
            "kiz_owners": {},
            "sold_records": {},
            "skipped_details": {},
        }

        for file_path in files:
            try:
                logger.status(f"Обработка отчёта Ozon: {file_path.name}")
                read_result = OZONReportReader.read(
                    report_path=file_path,
                    sellers=sellers,
                    kiz_validator=self.kiz_validator,
                    logger=logger,
                )
                if read_result.reason is not None:
                    result["missed"].append(
                        (file_path.name, read_result.reason)
                    )
                    continue
                data = read_result.data
                if data is None:
                    continue

                result["added"] += data.added
                seller_name = data.seller.name
                result["kiz_by_seller"].setdefault(seller_name, set())
                result["kiz_by_seller"][seller_name].update(data.full_kizs)

                sold_bucket = result["sold_records"].setdefault(
                    seller_name, {},
                )
                for full_kiz, sold_date in data.sold_records.items():
                    sold_bucket.setdefault(full_kiz, sold_date)

                for full_kiz in data.full_kizs:
                    result["kiz_owners"].setdefault(full_kiz, []).append(
                        (seller_name, data.kiz_dates.get(full_kiz), 2)
                    )

                block = [
                    f"Файл: {file_path.name}",
                    f"  Продавец: {seller_name}",
                    f"  Всего уникальных: {data.total_unique}",
                    f"  Добавлено: {data.added}",
                ]
                if data.skipped_no_return:
                    block.append(
                        f"  Уже проданы без возврата: "
                        f"{data.skipped_no_return}"
                    )
                if data.skipped_date_before_return:
                    block.append(
                        f"  Дата продажи раньше даты возврата: "
                        f"{data.skipped_date_before_return}"
                    )
                if data.skipped_dup:
                    block.append(
                        f"  Дубликаты в отчёте: {data.skipped_dup}"
                    )
                result["blocks"].append("\n".join(block))
                result["skipped_details"].setdefault(
                    seller_name, [],
                ).extend(data.skipped_details)
            except Exception as e:
                logger.critical(
                    f"Ошибка обработки файла {file_path.name}: {e}",
                    can_influence=False,
                )
                result["missed"].append(
                    (file_path.name, "ошибка чтения")
                )
                continue

        if result["blocks"]:
            logger.info("\n" + "\n\n".join(result["blocks"]))
        return result

    @staticmethod
    def _merge_read_result(result, stats) -> None:
        """Мержит результат _read_*_reports в общие структуры.

        Вход:
            result — dict от _read_*_reports.
            stats — Stats: общие структуры (kiz_by_seller,
                prices_by_seller, kiz_owners, sold_records_by_seller,
                skipped_details_by_seller) — создаются/мутируются
                на месте.
        """
        kiz_by_seller = stats.bucket("kiz_by_seller")
        for seller_name, kiz_set in result["kiz_by_seller"].items():
            kiz_by_seller.setdefault(seller_name, set()).update(kiz_set)
        prices_by_seller = stats.bucket("prices_by_seller")
        for seller_name, prices in result.get(
            "prices_by_seller", {},
        ).items():
            prices_by_seller.setdefault(seller_name, {}).update(prices)
        kiz_owners = stats.bucket("kiz_owners")
        for kiz, owners in result["kiz_owners"].items():
            kiz_owners.setdefault(kiz, []).extend(owners)
        sold_records_by_seller = stats.bucket(
            "sold_records_by_seller",
        )
        for seller_name, records in result.get(
            "sold_records", {},
        ).items():
            bucket = sold_records_by_seller.setdefault(seller_name, {})
            for kiz, sold_date in records.items():
                bucket.setdefault(kiz, sold_date)
        skipped_details_by_seller = stats.bucket(
            "skipped_details_by_seller",
        )
        for seller_name, details in result["skipped_details"].items():
            skipped_details_by_seller.setdefault(
                seller_name, [],
            ).extend(details)

    @staticmethod
    def _log_skipped_details(stats, sellers,
                             logger) -> None:
        """Пишет в report отсеянные «продано ранее» КИЗы по продавцам.

        Вход:
            stats — Stats: читает skipped_details_by_seller —
                {seller_name: [detail, ...]}, detail — {"kiz",
                "existing_sold", "existing_return", "sale_date"}.
            sellers — список Seller (порядок вывода).
            logger — LoggerV2.

        Роль: блок пишется только при наличии отсеянных; пустой
              пропускается.
        """
        skipped_details_by_seller = stats.bucket(
            "skipped_details_by_seller",
        )
        if not skipped_details_by_seller:
            return

        logger.report("Отсеяны (продано ранее):")
        for seller in sellers:
            details = skipped_details_by_seller.get(seller.name)
            if not details:
                continue
            logger.report(f"  Продавец: {seller.name}")
            for detail in details:
                if detail["existing_return"]:
                    return_part = (
                        f"возврат {detail['existing_return']}"
                    )
                else:
                    return_part = "возврата нет"
                logger.report(
                    f"    {detail['kiz']}: в базе продажа "
                    f"{detail['existing_sold']}, {return_part}; "
                    f"текущая продажа {detail['sale_date']}"
                )

    # ============================================================
    # Приватные методы: разрешение конфликтов
    # ============================================================

    def _resolve_kiz_conflicts(self, stats, sellers,
                               logger) -> None:
        """Разрешает конфликты КИЗов между продавцами.

        Вход:
            stats — Stats: читает kiz_owners, kiz_by_seller (мутирует:
                у проигравшего КИЗ удаляется); пишет conflict_count,
                per_seller_lost, conflict_lines.
            sellers — список Seller.
            logger — LoggerV2.

        Роль:
            Тело — точная копия прежнего блока конфликтов из
            ExportKizService.export. Никаких новых правил.
        """
        logger.status("Проверка дублей КИЗов между продавцами")
        kiz_owners = stats.bucket("kiz_owners")
        kiz_by_seller = stats.bucket("kiz_by_seller")

        for kiz, owners in kiz_owners.items():
            if len(owners) <= 1:
                continue
            unique_sellers = {o[0] for o in owners}
            if len(unique_sellers) <= 1:
                continue
            winner = self._pick_winner(owners, sellers)
            if winner is None:
                continue
            stats.inc("conflict_count")
            winner_owner = next(o for o in owners if o[0] == winner)
            winner_date = (
                winner_owner[1] if winner_owner[1] else "дата неизвестна"
            )
            winner_label = self._SOURCE_LABELS.get(
                winner_owner[2], str(winner_owner[2])
            )
            for loser in unique_sellers:
                if loser == winner:
                    continue
                kiz_by_seller[loser].discard(kiz)
                lost_bucket = stats.bucket("per_seller_lost")
                lost_bucket[loser] = lost_bucket.get(loser, 0) + 1
                if winner_owner[2] == 0:
                    stats.add(
                        "conflict_lines",
                        f"\nКИЗ {kiz}: у '{loser}' (не определяли) и "
                        f"'{winner}' ({winner_date}, "
                        f"src={winner_label}) "
                        f"→ оставлен у '{winner}'",
                    )
                else:
                    loser_owner = next(o for o in owners if o[0] == loser)
                    loser_date = (
                        loser_owner[1] if loser_owner[1]
                        else "дата неизвестна"
                    )
                    loser_label = self._SOURCE_LABELS.get(
                        loser_owner[2], str(loser_owner[2])
                    )
                    stats.add(
                        "conflict_lines",
                        f"\nКИЗ {kiz}: у '{loser}' ({loser_date}, "
                        f"src={loser_label}) и '{winner}' "
                        f"({winner_date}, src={winner_label}) "
                        f"→ оставлен у '{winner}'",
                    )

        conflict_count = stats.get("conflict_count", 0)
        per_seller_lost = stats.bucket("per_seller_lost")
        if conflict_count > 0:
            logger.fanout(
                "Этап: Разрешение конфликтов",
                Channel.REPORT, Channel.INFO_LOG, separator=True,
            )
            for conflict_line in stats.bucket("conflict_lines"):
                logger.report(conflict_line)
            text = stats.result("conflict_count")
            if text:
                logger.line("\n" + text, Channel.WARNING_FILE)
            logger.lines(
                [
                    f"Всего конфликтов: {conflict_count}",
                    f"Продавцов затронуто: {len(per_seller_lost)}",
                    "" if per_seller_lost else None,
                    (
                        "По продавцам (потеряно КИЗов):"
                        if per_seller_lost else None
                    ),
                    *[
                        f"  {seller.name}: "
                        f"{per_seller_lost[seller.name]}"
                        for seller in sellers
                        if seller.name in per_seller_lost
                    ],
                ],
                Channel.INFO_LOG, indent=2,
                title="\nКонфликты КИЗов между продавцами:",
            )
            stats.drop("conflict_lines")
            stats.drop("per_seller_lost")
            stats.drop("conflict_count")

    @classmethod
    def _pick_winner(cls, owners, sellers):
        """Определяет продавца-победителя для конфликтного КИЗа.

        Вход:
            owners — list[tuple[seller_name: str, date_str: str | None,
                     source_priority: int]].
            sellers — list[Seller].

        Выход:
            str — имя продавца-победителя; None при пустом owners.

        Роль:
            Т6: ЧЗ МП (src=0) побеждает жёстко, без сравнения дат.
            Иначе — ключ (дата, -src, -index): позже > раньше,
            меньше src лучше, меньше индекс в sellers лучше.
        """
        if not owners:
            return None

        seller_names = [s.name for s in sellers]

        def seller_index(name):
            if name in seller_names:
                return seller_names.index(name)
            return len(seller_names)

        chz_owners = [o for o in owners if o[2] == 0]
        if chz_owners:
            winner_chz = min(
                chz_owners, key=lambda o: seller_index(o[0])
            )
            return winner_chz[0]

        def sort_key(owner):
            dt = DateParser.parse_any(
                owner[1], DateParser.KIZ_FORMATS
            )
            if dt is None:
                dt = datetime.min
            return (dt, -owner[2], -seller_index(owner[0]))

        return max(owners, key=sort_key)[0]

    # ============================================================
    # Приватные методы: финализация
    # ============================================================

    @staticmethod
    def _build_pending_sold(stats, logger) -> dict:
        """Собирает отложенные продажи по победителям конфликтов.

        Вход:
            stats — Stats: читает kiz_by_seller ({seller_name:
                set(full_kiz)} после разрешения конфликтов) и
                sold_records_by_seller ({seller_name: {full_kiz: date}}).
            logger — LoggerV2.

        Выход:
            dict {31-символьный КИЗ: "DD-MM-YYYY"}.

        Роль:
            Для каждого КИЗа, оставшегося у продавца, берёт дату
            продажи из отчёта этого продавца, чистит КИЗ до
            31 символа и складывает в pending. Если даты нет —
            warning и сегодняшняя дата (как fallback в валидаторе).
        """
        pending: dict = {}
        today = datetime.now().strftime("%d-%m-%Y")
        kiz_by_seller = stats.bucket("kiz_by_seller")
        sold_records_by_seller = stats.bucket(
            "sold_records_by_seller",
        )
        for seller_name, kiz_set in kiz_by_seller.items():
            records = sold_records_by_seller.get(seller_name, {})
            for full_kiz in kiz_set:
                sold_date = records.get(full_kiz)
                if sold_date is None:
                    logger.warning(
                        f"Нет даты продажи для КИЗа {full_kiz} "
                        f"у продавца '{seller_name}', "
                        f"использую сегодняшнюю"
                    )
                    sold_date = today
                storage_list = KizUtils.clean_kiz_for_storage(
                    full_kiz, logger=None,
                )
                if not storage_list:
                    logger.warning(
                        f"КИЗ {full_kiz} не привёлся к 31 символу, "
                        f"отложенная запись пропущена"
                    )
                    continue
                pending[storage_list[0]] = sold_date
        return pending

    def _finalize_reports(self, ctx, logger, sellers,
                          wh_result, wb_result, ozon_result,
                          pending_sold, detected, stats) -> dict:
        """Сохранение цен, буфера, .txt, сводки.

        Вход:
            ctx — TaskContext.
            logger — LoggerV2.
            sellers — список Seller.
            wh_result, wb_result, ozon_result — результаты чтения.
            pending_sold — {31-символьный КИЗ: дата} для отложенной
                записи после ИТОГ.
            detected — dict от _detect_all (для has_any_files).
            stats — Stats: читает kiz_by_seller, prices_by_seller,
                wb_sellers_with_kiz, missed_files, copied_garbage,
                processed_returns; пишет successful_txt.

        Выход:
            dict {"successful_txt": list, "total_prices": int}.
        """
        prices_by_seller = stats.bucket("prices_by_seller")
        kiz_by_seller = stats.bucket("kiz_by_seller")

        # 1. Сохранение цен.
        try:
            FbsBufferPrices(ctx.processing_dir).save(prices_by_seller)
            logger.report(
                f"  Цены сохранены в {FbsBufferPrices.FILENAME}"
            )
            total_prices = sum(
                len(p) for p in prices_by_seller.values()
            )
            if total_prices > 0:
                logger.status("Цены с отчётов WB сохранены")
                wb_sellers_with_kiz = stats.get(
                    "wb_sellers_with_kiz", set(),
                )
                no_price_names = [
                    seller.name for seller in sellers
                    if seller.name in wb_sellers_with_kiz
                       and not prices_by_seller.get(seller.name)
                ]
                logger.lines(
                    [
                        f"{seller.name}: "
                        f"{len(prices_by_seller[seller.name])}"
                        for seller in sellers
                        if prices_by_seller.get(seller.name)
                    ]
                    + (
                        [f"Без цен: {', '.join(no_price_names)}"]
                        if no_price_names else []
                    ),
                    Channel.INFO_LOG, indent=2,
                    title="\nСохранение цен из отчётов WB:",
                )
            else:
                logger.status("Цены с отчётов WB не обнаружены")
        except (IOError, OSError) as e:
            logger.critical(
                f"Не удалось сохранить {FbsBufferPrices.FILENAME}: {e}",
                can_influence=False,
            )
        # 1.1. Сохранение отложенной записи.
        try:
            FbsBufferKiz(ctx.processing_dir).save(pending_sold)
            if pending_sold:
                logger.report(
                    f"  Отложенная запись сохранена: "
                    f"{len(pending_sold)}"
                )
        except (IOError, OSError) as e:
            logger.critical(
                f"Не удалось сохранить {FbsBufferKiz.FILENAME}: {e}",
                can_influence=False,
            )
        # 2. Запись .txt по продавцам.
        logger.fanout(
            "Сохранение текстовых файлов",
            Channel.REPORT, separator=True,
        )
        for seller_name, kiz_set in kiz_by_seller.items():
            if not kiz_set:
                logger.status(
                    f"Нет КИЗов для продавца {seller_name}"
                )
                logger.report(
                    f"  {seller_name}: нет КИЗов – файл не создан"
                )
                continue
            txt_path = ctx.processing_dir / f"{seller_name}.txt"
            ok = TextFileWriter.write(
                txt_path, header=None, items=sorted(kiz_set),
                logger=logger,
            )
            if ok:
                logger.status(
                    f"Файл для обработки по продавцу {seller_name} готов"
                )
                stats.add("successful_txt", txt_path.name)
            logger.report(
                f"  {seller_name}: сохранено {len(kiz_set)} КИЗов "
                f"в {txt_path.name}"
            )

        successful_txt = stats.get("successful_txt", [])
        if successful_txt:
            logger.lines(
                successful_txt, Channel.INFO_LOG, indent=2,
                title="\nСозданы файлы для обработки:",
            )

        # 3. Пропущенные файлы.
        missed_files = stats.get("missed_files", [])
        if missed_files:
            logger.lines(
                [
                    f"{file_name} ({reason})"
                    for file_name, reason in missed_files
                ],
                Channel.INFO_LOG, indent=2,
                title="\nПропущено файлов:",
            )

        # 4. Продавцы без отчётов / сохранено КИЗов — только на непустом прогоне.
        has_any_files = bool(detected)
        if has_any_files:
            sellers_without_reports = [
                seller.name for seller in sellers
                if not kiz_by_seller.get(seller.name)
                   and not prices_by_seller.get(seller.name)
            ]
            if sellers_without_reports:
                logger.info(
                    "\nПродавцы без отчётов: "
                    + ", ".join(sellers_without_reports)
                )

            logger.lines(
                [
                    f"{seller.name}: {len(kiz_by_seller[seller.name])}"
                    for seller in sellers
                    if kiz_by_seller.get(seller.name)
                ],
                Channel.INFO_LOG, indent=2,
                title="\nСохранено КИЗов по продавцам:",
            )

        # 5. Сводка собранных к записи КИЗов.
        total_to_write = len(pending_sold)
        logger.lines(
            [
                (
                    f"Из отчётов со склада: {wh_result['added']}"
                    if wh_result['added'] else None
                ),
                (
                    f"Из отчётов WB: {wb_result['added']}"
                    if wb_result['added'] else None
                ),
                (
                    f"Из отчётов Ozon: {ozon_result['added']}"
                    if ozon_result['added'] else None
                ),
                (
                    f"Всего к записи: {total_to_write}"
                    if total_to_write else None
                ),
                stats.result("copied_garbage"),
                stats.result("processed_returns"),
            ],
            Channel.INFO_LOG, indent=2,
            title="\nСобрано к записи в базу КИЗов:",
        )

        logger.status(
            "Обработайте файлы в BestMark и переходите к следующему этапу"
        )
        logger.fanout(
            "Выгрузка завершена",
            Channel.REPORT, separator=True,
        )

        return {
            "successful_txt": stats.get("successful_txt", []),
            "total_prices": sum(
                len(p) for p in prices_by_seller.values()
            ),
        }

class DataVerificationService:
    """Необязательный сервис проверки.

    Сверяет КИЗы из отчётов с пулом КИЗов файла продавца (BestMark / ИТОГ).
    Режим (final / processing) определяется автоматически. Не пишет
    в used_kiz.json — работает через KizValidator(dry_run=True,
    ignore_existing=True).
    """

    def __init__(self, kiz_validator, log_manager_v2) -> None:
        """Конструктор.

        Вход:
            kiz_validator — KizValidator: используется только для load().
            log_manager_v2 — LogManagerV2, фабрика логгеров V2.
        """
        self.kiz_validator = kiz_validator
        self._log_manager_v2 = log_manager_v2

    def verify(self, target_dir, sellers) -> None:
        """Запускает проверку данных.

        Вход:
            target_dir — корень рабочей папки.
            sellers — список Seller с восстановленными .brands.
        """
        # ============================================================
        # Фаза 1. Контекст, логгер, загрузка базы.
        # ============================================================
        ctx = TaskContext(
            target_dir,
            "ЧЗ_МП_{date}",
            "log_проверка.txt",
            subfolders=["Логи", "Отчёты", "Обработка", "Продажи"],
        )
        logger = self._log_manager_v2.create_logger_v2(
            source="DataVerificationService.data_verification_service",
            domain="chz_mp",
            work_folder=ctx.logs_dir,
            log_filename="log_проверка.txt",
        )
        logger.fanout(
            "Проверка данных начата",
            Channel.STATUS, Channel.REPORT, separator=True,
        )
        logger.report(f"Рабочая папка: {ctx.work_folder}")
        stats = Stats()

        logger.status("Загрузка базы КИЗов для валидации")
        try:
            self.kiz_validator.load()
            if self.kiz_validator.storage.count() > 0:
                logger.info(
                    "Загружены сохранённые данные по ранее "
                    "списанным КИЗам"
                )
            else:
                logger.info(
                    "Не получилось загрузить данные — валидация "
                    "без сохранённой базы"
                )
        except Exception:
            logger.info(
                "Не получилось загрузить данные — валидация "
                "без сохранённой базы"
            )

        validator = KizValidator(
            self.kiz_validator.storage,
            dry_run=True,
            ignore_existing=True,
        )

        # ============================================================
        # Фаза 2. Определение режима.
        # ============================================================
        intent_mode = "processing"
        for seller in sellers:
            final_name = f"ИТОГ {seller.name} {ctx.date_str}.xlsx"
            if (ctx.work_folder / final_name).is_file():
                intent_mode = "final"
                break

        logger.debug(
            f"verify: старт, sellers={len(sellers)}, mode={intent_mode}"
        )

        # ============================================================
        # Фаза 3. Этап 1 (только processing).
        # ============================================================
        if intent_mode == "final":
            logger.debug("verify: режим final, пропускаю этап 1")
        else:
            for seller in sellers:
                txt_path = ctx.processing_dir / f"{seller.name}.txt"
                xlsx_path = ctx.processing_dir / f"{seller.name}.xlsx"

                match (txt_path.is_file(), xlsx_path.is_file()):
                    case (False, True):
                        logger.debug(
                            f"Этап 1: {seller.name} — txt нет, xlsx есть"
                        )
                    case (True, True):
                        logger.debug(
                            f"Этап 1: {seller.name} — оба файла есть"
                        )
                    case (False, False):
                        logger.debug(
                            f"Этап 1: {seller.name} — ни txt, ни xlsx"
                        )
                    case (True, False):
                        stats.add_unique("missing_names", seller.name)

        if stats.get("missing_names"):
            logger.status("Не все txt файлы проведены через BestMark")
            for seller in sellers:
                if seller.name in stats["missing_names"]:
                    logger.report(
                        f" {seller.name}: txt есть, xlsx "
                        f"отсутствует — стоп"
                    )
            logger.report(
                "Проверка прервана: не все txt проведены "
                "через BestMark"
            )
            logger.info(
                f"\nОбработанные файлы отсутствуют: "
                f"{', '.join(sorted(stats['missing_names']))}. "
                f"Проверка отменена."
            )
            return

        # ============================================================
        # Фаза 4. Основной проход.
        # ============================================================

        for seller in sellers:
            if intent_mode == "final":
                seller_path = (
                    ctx.work_folder
                    / f"ИТОГ {seller.name} {ctx.date_str}.xlsx"
                )
            else:
                seller_path = ctx.processing_dir / f"{seller.name}.xlsx"

            if not seller_path.is_file():
                logger.status(f"Пропуск {seller.name}: файла нет")
                logger.report(
                    f" {seller.name}: файла для проверки нет — пропуск"
                )
                stats.add_unique("missing_seller_files", seller.name)
                continue

            logger.status(f"Проверка {seller.name}")

            pool: set = set()
            wb = None
            try:
                wb = WorkbookOpener.open(
                    seller_path, logger=logger, read_only=True,
                    description="файл проверки",
                )
                if wb is None:
                    logger.critical(
                        f"Ошибка чтения файла продавца {seller.name}: "
                        f"не открылся",
                        can_influence=False,
                    )
                    stats.add_unique("missing_seller_files", seller.name)
                    continue

                sheet = wb.active
                for row in sheet.iter_rows(min_row=2, values_only=True):
                    if len(row) >= PriceFiller.KIZ_COL:
                        kiz_val = row[PriceFiller.KIZ_COL - 1]
                        if kiz_val is not None:
                            k_str = str(kiz_val).strip()
                            if k_str and k_str != PriceFiller.HEADER_KIZ:
                                pool.add(k_str)
            except Exception as e:
                logger.critical(
                    f"Ошибка чтения файла продавца {seller.name}: {e}",
                    can_influence=False,
                )
                stats.add_unique("missing_seller_files", seller.name)
                continue

            finally:
                if wb is not None:
                    try:
                        wb.close()
                    except Exception:
                        pass

            # Поиск отчётов.
            safe_seller = TextUtils.sanitize_filename(
                seller.name
            ).lower()

            for path in ctx.reports_dir.glob("Отчёт_*.xlsx"):
                if safe_seller not in path.stem.lower():
                    continue
                stem_upper = path.stem.upper()
                stem_lower = path.stem.lower()
                if "WB" in stem_upper:
                    stats.add("found_reports", ("WB", path))
                    stats.add_unique("found_platforms", "WB")
                elif "OZON" in stem_upper:
                    stats.add("found_reports", ("OZON", path))
                    stats.add_unique("found_platforms", "OZON")
                elif "склада" in stem_lower:
                    stats.add("found_reports", ("склада", path))
                    stats.add_unique("found_platforms", "склада")

            for platform in ("WB", "OZON", "склада"):
                if platform not in stats.get("found_platforms", set()):
                    stats.add("missing_platforms", platform)

            if stats.get("missing_platforms"):
                stats.bucket("missing_reports")[seller.name] = (
                    stats["missing_platforms"]
                )

            logger.debug(
                f"Проверка {seller.name}: пул КИЗов={len(pool)}, "
                f"отчётов={len(stats.get('found_reports', []))}, "
                f"отсутствует площадок="
                f"{len(stats.bucket('missing_reports').get(seller.name, []))}"
            )

            if stats.get("found_reports"):
                logger.report(f"\nПроверка отчётов {seller.name}:")

            for platform, path in stats.get("found_reports", []):
                try:
                    match platform:
                        case "WB":
                            reader = WBReportReader
                        case "OZON":
                            reader = OZONReportReader
                        case _:
                            reader = WarehouseReportReader

                    result = reader.read(path, sellers, validator, logger)

                    if result.reason is not None or result.data is None:
                        reason = result.reason or "не прочитан"
                        logger.report(f" Отчёт {path.name}: {reason}")
                        stats.bucket("unreadable_reports").setdefault(
                            seller.name, [],
                        ).append((path.name, reason))
                        continue

                    data = result.data
                    if data.added == 0:
                        logger.report(
                            f" Отчёт {path.name}: КИЗов к списанию "
                            f"нет — проверка вхождений не требуется"
                        )
                        stats.bucket(
                            "no_expected_matches",
                        ).setdefault(seller.name, []).append(path.name)
                        continue

                    logger.debug(
                        f" Отчёт {path.name}: added={data.added}, "
                        f"проверено до 3 вхождений"
                    )
                    found = 0
                    for full_kiz in data.full_kizs:
                        storage = KizUtils.clean_kiz_for_storage(
                            full_kiz, logger=None,
                        )
                        if not storage:
                            continue
                        k = storage[0]
                        if k in pool:
                            pool.discard(k)
                            found += 1
                        if found >= 3:
                            break

                    match found:
                        case 3:
                            logger.report(
                                f" Отчёт {path.name}: 3 вхождения, "
                                f"признан полностью проверенным"
                            )
                        case 2:
                            logger.report(
                                f" Отчёт {path.name}: 2 вхождения, "
                                f"признан относительно проверенным"
                            )
                        case 1:
                            logger.report(
                                f" Отчёт {path.name}: 1 вхождение, "
                                f"признан сомнительно проверенным"
                            )
                        case _:
                            logger.report(
                                f" Отчёт {path.name}: внимание, "
                                f"вхождений нет"
                            )
                            stats.bucket("no_matched").setdefault(
                                seller.name, [],
                            ).append(path.name)

                    stats.inc("checked_reports")
                except Exception as e:
                    logger.critical(
                        f"Ошибка чтения отчёта {path.name}: {e}",
                        can_influence=False,
                    )
                    stats.bucket("unreadable_reports").setdefault(
                        seller.name, [],
                    ).append((path.name, "ошибка чтения"))
                    continue

            stats.inc("checked_sellers")
            stats.drop("found_reports")
            stats.drop("found_platforms")
            stats.drop("missing_platforms")

        # ============================================================
        # Фаза 5. Пустой вход.
        # ============================================================
        if not stats.get("checked_sellers"):
            logger.status("Файлов для проверки нет")
            logger.report("Проверка завершена без данных")
            logger.info(
                "\nФайлов нет: либо были удалены, либо не требуются "
                "списывать КИЗы."
            )
            return

        # ============================================================
        # Фаза 6. Финальные info-блоки.
        # ============================================================
        logger.fanout("", Channel.INFO_LOG, separator=True)

        missing_reports = stats.bucket("missing_reports")
        if missing_reports:
            lines = ["Отсутствующие отчёты:"]
            for seller in sellers:
                if seller.name in missing_reports:
                    lines.append(f" Продавец {seller.name}:")
                    for platform in ("WB", "OZON", "склада"):
                        if platform in missing_reports[seller.name]:
                            safe_name = TextUtils.sanitize_filename(
                                seller.name
                            )
                            lines.append(
                                f" Отчёт_{platform}_{safe_name}_"
                                f"{ctx.date_str}.xlsx"
                            )
            logger.lines(lines, Channel.INFO_LOG)
            logger.info("")

        no_expected_matches = stats.bucket("no_expected_matches")
        if no_expected_matches:
            lines = [
                "Отчёты в которых не должно было быть совпадений "
                "из-за отсутствия КИЗов к списанию:"
            ]
            for seller in sellers:
                if seller.name in no_expected_matches:
                    lines.append(f" Продавец {seller.name}:")
                    for report_name in no_expected_matches[seller.name]:
                        lines.append(f"    {report_name}")
            logger.lines(lines, Channel.INFO_LOG)
            logger.info("")

        no_matched = stats.bucket("no_matched")
        if no_matched:
            lines = ["Отчёты в которых не было найдено совпадений:"]
            for seller in sellers:
                if seller.name in no_matched:
                    lines.append(f" Продавец {seller.name}:")
                    for report_name in no_matched[seller.name]:
                        lines.append(f"    {report_name}")
            logger.lines(lines, Channel.INFO_LOG)
            logger.info("")

        missing_seller_files = stats.get("missing_seller_files", set())
        if missing_seller_files:
            lines = ["Продавцы без файла для проверки:"]
            for seller in sellers:
                if seller.name in missing_seller_files:
                    lines.append(f" {seller.name}")
            logger.lines(lines, Channel.INFO_LOG)
            logger.info("")

        unreadable_reports = stats.bucket("unreadable_reports")
        if unreadable_reports:
            lines = ["Не прочитавшиеся отчёты:"]
            for seller in sellers:
                if seller.name in unreadable_reports:
                    lines.append(f" Продавец {seller.name}:")
                    for report_name, reason in unreadable_reports[seller.name]:
                        lines.append(f" {report_name} ({reason})")
            logger.lines(lines, Channel.INFO_LOG)
            logger.info("")

        logger.fanout("", Channel.INFO_LOG, separator=True)

        # ============================================================
        # Фаза 7. Финал.
        # ============================================================
        logger.fanout(
            "Проверка завершена",
            Channel.STATUS, Channel.REPORT, separator=True,
        )
        logger.debug(
            f"verify: завершён, проверено "
            f"продавцов={stats.get('checked_sellers', 0)}, "
            f"отчётов={stats.get('checked_reports', 0)}"
        )

class FinalProcessingService:
    """Сервис обработки предитоговых файлов и формирования продаж.

    Роль:
        Один проход по продавцам выполняет три задачи:
            1. Фильтрация строк (статус «В ОБОРОТЕ» + допустимый
               владелец) с перезаписью файла на месте.
            2. Сбор {kiz: (norm_brand, raw_brand)} из всех
               отфильтрованных файлов (первое вхождение).
            3. Формирование файлов продаж: для каждой строки, где
               владелец ≠ текущий продавец, add_sale_row.
        Затем — удаление записей из used_kiz.json по брендам
        requires_saving=False, разрешение дублей КИЗов в папке
        «Продажи», сводка.

    Публичный API:
        completion(target_dir, sellers).
    """

    # Подписи для Stats.result(): {ключ: [подпись, ...]}.
    _STAT_LABELS = {
        "files_found": ["Файлов найдено"],
        "files_not_found": ["Файлов не найдено"],
        "files_not_opened": ["Файлов не открылось"],
        "files_empty": ["Файлов пустых"],
        "total_rows_sum": ["Всего строк"],
        "total_kept_sum": ["Сохранено строк"],
        "sellers_without_files": ["Продавцов без файлов"],
        "own_kiz_count": ["Свои КИЗы (владелец = текущий продавец)"],
        "invalid_rows_count": [
            "Некорректных строк (нет КИЗа или владельца)",
        ],
        "unknown_owner_count": ["Строк с неизвестным владельцем"],
        "sale_row_errors": ["Ошибок записи продаж"],
        "sellers_without_kiz": ["Продавцы без КИЗов после фильтрации"],
        "sellers_processed": ["Продавцов обработано"],
        "sellers_skipped_ready": ["Пропущено (ИТОГ уже готов)"],
        "sellers_skipped_no_file": ["Пропущено (нет файла)"],
        "sellers_skipped_no_requester": [
            "Пропущено (нет UI-callback)",
        ],
        "sellers_skipped_cancelled": [
            "Пропущено (отменено пользователем)",
        ],
        "sellers_with_error": ["Обработано с ошибкой"],
        "total_gtins_in_prices": ["Всего GTIN в ценах"],
        "total_skipped_already_priced": ["Пропущено (цена уже стоит)"],
        "total_skipped_no_gtin": ["Пропущено (нет GTIN)"],
    }

    def __init__(self, kiz_validator, log_manager_v2,
                 brand_unknown_resolver=None,
                 duplicate_keeper_resolver=None,
                 price_requester=None) -> None:
        """Конструктор.

        Вход:
            kiz_validator — KizValidator (load, batch, remove_kizs).
            log_manager_v2 — LogManagerV2, фабрика логгеров V2.
            brand_unknown_resolver — Callable[[dict], dict] | None.
                Callback UI-разрешения неизвестных брендов.
            duplicate_keeper_resolver — Callable[[str, dict[Path, str]],
                Path | None] | None. Callback UI-выбора файла-получателя.
            price_requester — опциональный callable(seller_name) -> int | None.
                Вызывается, когда нужно спросить цену у пользователя.
                Обязан выполняться в UI-потоке и возвращать либо
                int-цену, либо None при отмене.
        """
        self.kiz_validator = kiz_validator
        self._log_manager_v2 = log_manager_v2
        self._brand_unknown_resolver = brand_unknown_resolver
        self._duplicate_keeper_resolver = duplicate_keeper_resolver
        self._price_requester = price_requester

    def _load_prices_from_json(self, processing_dir, logger) -> dict:
        """Читает цены из буфера FbsBufferPrices.

        Вход:
            processing_dir — папка «Обработка» рабочей папки.
            logger — LoggerV2 для сообщения об отсутствии файла.

        Выход:
            dict {seller_name: {storage_kiz: price}} или {}.

        Роль:
            Тонкая обёртка над FbsBufferPrices.load(): добавляет
            только report-сообщение при пустом результате. Ошибки
            чтения FbsBufferPrices глотает сам и возвращает {}.
        """
        data = FbsBufferPrices(processing_dir).load()
        if not data:
            logger.report(
                f"  {FbsBufferPrices.FILENAME} не найден или пуст – "
                f"цены не будут применены"
            )
        return data

    @staticmethod
    def _collect_invalid_owners(sheet, allowed_owners) -> dict:
        """Собирает владельцев КИЗов, отсутствующих в списке продавцов.

        Вход:
            sheet — лист предитогового файла продавца (openpyxl).
            allowed_owners — set нормализованных `Seller.company`.

        Выход:
            dict {сырое имя владельца: количество строк};
            пустой владелец — ключ "(пусто)".

        Роль: обходит все строки листа (с 2-й), владелец — столбец 12
              (1-based). Значения — как написано в файле, без
              нормализации; сравнение с allowed_owners — по
              TextUtils.normalize.
        """
        counts = Stats()
        for row in sheet.iter_rows(min_row=2, values_only=True):
            owner_val = row[11] if len(row) > 11 else None
            owner_str = (
                str(owner_val).strip() if owner_val is not None else ""
            )
            if not owner_str:
                key = "(пусто)"
            elif TextUtils.normalize(owner_str) in allowed_owners:
                continue
            else:
                key = owner_str
            counts.inc(key)
        return counts

    def completion(self, target_dir, sellers, saved_prices=None,
                   signers=None) -> dict:
        """Обработка файлов и формирование продаж с установкой цен.

        Вход:
            target_dir — корень рабочей папки.
            sellers — список Seller с восстановленными .brands.
            saved_prices — dict {seller_name: средняя}, может быть пуст.
            signers — список Signer. Первый идёт в XML как подписант.
                      None или пусто → XML-файлы не создаются,
                      Excel формируется как обычно.

        Выход:
            Обновлённый saved_prices (та же ссылка, что и входная,
            если она была передана).
        """
        if saved_prices is None:
            saved_prices = {}

        # ============================================================
        # Фаза 1. Контекст, логгер, загрузка базы и цен.
        # ============================================================
        ctx = TaskContext(
            target_dir,
            "ЧЗ_МП_{date}",
            "log_обработка.txt",
            subfolders=["Логи", "Отчёты", "Обработка", "Продажи"],
        )
        logger = self._log_manager_v2.create_logger_v2(
            source="FinalProcessingService.sells_fbs_service",
            domain="chz_mp",
            work_folder=ctx.logs_dir,
            log_filename="log_обработка.txt",
        )
        logger.debug(
            f"completion: старт, sellers={len(sellers)}, "
            f"saved_prices={len(saved_prices)}"
        )
        logger.fanout(
            "Обработка файлов начата",
            Channel.STATUS, Channel.REPORT, separator=True,
        )
        logger.report(f"Рабочая папка: {ctx.work_folder}")
        stats = Stats(labels=self._STAT_LABELS)
        logger.status("Загрузка базы КИЗов для валидации")
        try:
            self.kiz_validator.load()
            if self.kiz_validator.storage.count() > 0:
                logger.info(
                    "Загружены сохранённые данные по ранее "
                    "списанным КИЗам"
                )
            else:
                logger.info(
                    "Не получилось загрузить данные — валидация "
                    "без сохранённой базы"
                )
        except Exception:
            logger.info(
                "Не получилось загрузить данные — валидация "
                "без сохранённой базы"
            )

        pending_sold = FbsBufferKiz(ctx.processing_dir).load()
        if pending_sold:
            logger.info(
                f"\nОтложенная запись: {len(pending_sold)} КИЗов"
            )
        else:
            logger.info("\nОтложенная запись: буфер пуст")

        logger.status("Загрузка цен из отчётов WB")
        all_prices = self._load_prices_from_json(ctx.processing_dir, logger)
        if all_prices:
            logger.info(
                f"\nЦены из отчётов WB загружены: "
                f"{len(all_prices)} продавцов"
            )
        else:
            logger.info(
                "\nЦены из отчётов WB не обнаружены — средние "
                "будут взяты из сохранённых или запрошены"
            )

        allowed_companies = Matcher.keys(sellers, "company")
        sales_gen = SalesFileGenerator(ctx.sales_dir, logger=logger)

        # ============================================================
        # Фаза 2. Единый цикл по продавцам с предзаполнением цен.
        # ============================================================
        for seller in sellers:
            file_path = ctx.processing_dir / f"{seller.name}.xlsx"
            if not file_path.is_file():
                stats.inc("files_not_found")
                stats.add("sellers_without_files", seller.name)
                logger.report(
                    f"Файл для продавца '{seller.name}' "
                    f"не найден – пропущен"
                )
                continue

            stats.inc("files_found")
            logger.status(f"Обработка файла: {seller.name}.xlsx")
            logger.report(
                f"Обработка КИЗов файла продавца: {seller.name}"
            )

            price_map = all_prices.get(seller.name, {})

            wb = WorkbookOpener.open(
                file_path, logger=logger,
                description="предитоговый файл", read_only=False,
            )
            if wb is None:
                stats.inc("files_not_opened")
                continue

            filtered_rows = []
            filter_stats = {
                "status": {}, "owner": {},
                "total_kept": 0, "total_removed": 0,
            }
            headers: list = []
            original_sheet_title = ""

            try:
                sheet = wb.active
                if sheet.max_row < 2:
                    stats.inc("files_empty")
                    logger.report(
                        " Файл пуст (только заголовки) – пропущен"
                    )
                    continue

                original_sheet_title = sheet.title
                headers = [cell.value for cell in sheet[1]]

                filtered_rows, filter_stats = (
                    ExcelHelper.filter_and_clean_rows(
                        sheet,
                        status_col=4,
                        owner_col=12,
                        allowed_owners=allowed_companies,
                        required_status="В ОБОРОТЕ",
                    )
                )
                stats.inc(
                    "total_rows_sum",
                    filter_stats['total_kept']
                    + filter_stats['total_removed'],
                )
                stats.inc("total_kept_sum", filter_stats['total_kept'])

                if filter_stats['status']:
                    stats.bucket("status_counts_by_seller")[
                        seller.name
                    ] = filter_stats['status']
                owner_counts = self._collect_invalid_owners(
                    sheet, allowed_companies,
                )
                if owner_counts:
                    stats.bucket("owner_counts_by_seller")[
                        seller.name
                    ] = owner_counts

                if filter_stats['total_kept'] == 0:
                    stats.add("sellers_without_kiz", seller.name)
                logger.report(
                    f" Всего строк: {sheet.max_row - 1}"
                )
                if filter_stats['status']:
                    logger.report("Удалено по статусу:")
                    for status, count in sorted(
                            filter_stats['status'].items(),
                            key=lambda x: x[0].lower(),
                    ):
                        logger.report(f"\t{status}: {count}")
                if owner_counts:
                    logger.report("Удалено по владельцу:")
                    for owner, count in sorted(
                            owner_counts.items(),
                            key=lambda x: x[0].lower(),
                    ):
                        logger.report(f"\t{owner}: {count}")
                logger.report(
                    f" Сохранено: {filter_stats['total_kept']} строк"
                )
                if filter_stats['total_kept'] == 0:
                    logger.report(
                        " Нет строк для сохранения – файл будет "
                        "очищен (только заголовки)"
                    )
            finally:
                wb.close()

            rows_for_write = []
            for _, values in filtered_rows:
                new_values = list(values)
                if PriceFiller.apply_price_from_map(new_values, price_map):
                    stage1_bucket = stats.bucket("per_seller_stage1")
                    stage1_bucket[seller.name] = (
                            stage1_bucket.get(seller.name, 0) + 1
                    )
                    stats.inc("total_stage1")
                rows_for_write.append(new_values)

            WorkbookWriter.overwrite(
                file_path, headers, rows_for_write,
                sheet_name=original_sheet_title, logger=logger,
            )
            if stats.bucket("per_seller_stage1").get(seller.name, 0):
                logger.report(
                    f" Установлено цен из отчёта: "
                    f"{stats['per_seller_stage1'][seller.name]}"
                )
            if filter_stats['total_kept']:
                logger.info(
                    f"\nОбработка КИЗов файла: {seller.name}.xlsx — "
                    f"сохранено {filter_stats['total_kept']} строк"
                )

            for row_idx, values in filtered_rows:
                parsed = PreFinalRow.from_row(values)
                if parsed is None:
                    stats.inc("invalid_rows_count")
                    logger.report(
                        f" Строка {row_idx}: некорректные данные "
                        f"(нет КИЗа или владельца) – пропущена"
                    )
                    continue

                brand_bucket = stats.bucket("kiz_to_brand_data")
                if parsed.kiz not in brand_bucket:
                    brand_bucket[parsed.kiz] = (
                        TextUtils.normalize(parsed.brand),
                        parsed.brand,
                    )

                owner_seller = Matcher.first(sellers, "company",
                                             parsed.owner_company
                                             )
                if owner_seller is None:
                    stats.inc("unknown_owner_count")
                    logger.report(
                        f" Строка {row_idx}: владелец "
                        f"'{parsed.owner_company}' не найден "
                        f"среди продавцов – пропущена"
                    )
                    continue

                if owner_seller.name == seller.name:
                    stats.inc("own_kiz_count")
                    continue

                try:
                    sales_gen.add_sale_row(
                        from_seller_name=owner_seller.name,
                        to_seller_name=seller.name,
                        to_seller_inn=seller.inn,
                        product_name=parsed.product_name,
                        raw_kiz=parsed.kiz,
                        from_seller_tax=owner_seller.tax,
                        owner_company=parsed.owner_company,
                        brand=parsed.brand,
                    )
                except Exception as e:
                    stats.inc("sale_row_errors")
                    logger.warning(
                        f" Строка {row_idx}: ошибка записи "
                        f"продажи ({e}) – пропущена"
                    )
                    continue

                created_bucket = stats.bucket("per_receiver_created")
                per_seller_created = created_bucket.setdefault(
                    seller.name, {},
                )
                per_seller_created[owner_seller.name] = (
                        per_seller_created.get(owner_seller.name, 0) + 1
                )
                stats.bucket("per_receiver_inn")[seller.name] = seller.inn

        # Info-сводка по обработке файлов.
        logger.lines(
            [
                (
                    f"Продавцов обработано: {len(sellers)}"
                    if sellers else None
                ),
                stats.result("files_found"),
                stats.result("files_not_found"),
                stats.result("files_not_opened"),
                stats.result("files_empty"),
                stats.result("total_rows_sum"),
                stats.result("total_kept_sum"),
                stats.result("sellers_without_files"),
            ],
            Channel.INFO_LOG, indent=2,
            title="\nОбработка файлов продавцов:",
        )

        text = stats.result("own_kiz_count")
        if text:
            logger.line("\n" + text, Channel.INFO_LOG)

        text = stats.result("invalid_rows_count")
        if text:
            logger.line("\n" + text, Channel.WARNING_FILE)
        text = stats.result("unknown_owner_count")
        if text:
            logger.line("\n" + text, Channel.WARNING_FILE)
        text = stats.result("sale_row_errors")
        if text:
            logger.line("\n" + text, Channel.WARNING_FILE)

        text = stats.result("sellers_without_kiz")
        if text:
            logger.line("\n" + text, Channel.INFO_LOG)

        # ============================================================
        # Фаза 3. Фильтрация по брендам.
        # ============================================================
        base_keys = self.kiz_validator.storage.full_kizs()
        pending_keys = set(pending_sold)
        used_kiz_keys = base_keys | pending_keys
        kiz_to_brand_data = stats.bucket("kiz_to_brand_data")
        intersection = {
            k: v for k, v in kiz_to_brand_data.items()
            if k in used_kiz_keys
        }

        seen_names: set = set()
        unique_brands: list = []
        for seller in sellers:
            for brand in seller.brands:
                if brand.name not in seen_names:
                    seen_names.add(brand.name)
                    unique_brands.append(brand)

        brand_key_to_brand = TextUtils.build_key_mapping(
            unique_brands,
            key_extractor=lambda b: b.get_all_keys(),
            logger=logger,
        )

        total_in_files = len(kiz_to_brand_data)

        to_delete, removal_stats, brands_unknown = (
            KizUtils.filter_for_removal(
                intersection, brand_key_to_brand, logger=logger,
            )
        )

        logger.fanout(
            "Сводка по фильтрации КИЗов",
            Channel.REPORT, separator=True,
        )
        logger.report(
            f"Всего уникальных КИЗов в предитоговых файлах "
            f"после фильтрации: {total_in_files}"
        )
        base_in_files = sum(
            1 for k in kiz_to_brand_data if k in base_keys
        )
        buffer_in_files = sum(
            1 for k in kiz_to_brand_data if k in pending_keys
        )
        logger.report(f"Из них есть в базе: {base_in_files}")
        logger.report(f"Из них есть в буфере: {buffer_in_files}")
        logger.report(
            f"С пустым брендом: {removal_stats['empty_brand']}"
        )
        logger.report(
            f"С неизвестным брендом: {removal_stats['unknown_brand']}"
        )
        logger.report(
            f"Распознано уникальных брендов: "
            f"{removal_stats['unique_recognized']}"
        )
        logger.report(
            f"requires_saving=True → сохранено: "
            f"{removal_stats['saved']}"
        )
        logger.report(
            f"requires_saving=False → удалено: "
            f"{removal_stats['deleted']}"
        )

        lines = []
        if total_in_files:
            lines.append(
                f"  Всего уникальных КИЗов в предитоговых файлах: "
                f"{total_in_files}"
            )
        if base_in_files:
            lines.append(f"  Из них есть в базе: {base_in_files}")
        if buffer_in_files:
            lines.append(f"  Из них есть в буфере: {buffer_in_files}")
        if removal_stats['empty_brand']:
            lines.append(
                f"  С пустым брендом: {removal_stats['empty_brand']}"
            )
        if removal_stats['unknown_brand']:
            lines.append(
                f"  С неизвестным брендом: "
                f"{removal_stats['unknown_brand']}"
            )
        if removal_stats['unique_recognized']:
            lines.append(
                f"  Распознано уникальных брендов: "
                f"{removal_stats['unique_recognized']}"
            )
        if removal_stats['saved']:
            lines.append(f"  сохранено: {removal_stats['saved']}")
        if removal_stats['deleted']:
            lines.append(f"  удалено: {removal_stats['deleted']}")
        logger.lines(
            lines, Channel.INFO_LOG,
            title="\nСводка по фильтрации КИЗов:",
        )

        if brands_unknown:
            if self._brand_unknown_resolver is None:
                logger.warning(
                    f"\nUI-обработка неизвестных брендов недоступна: "
                    f"{len(brands_unknown)} ключей остаются "
                    f"неизвестными"
                )
            else:
                logger.status("Запрос решений по неизвестным брендам")
                try:
                    result = self._brand_unknown_resolver(
                        brands_unknown,
                    )
                except Exception as e:
                    logger.critical(
                        f"Ошибка обработки неизвестных брендов: {e}",
                        can_influence=False,
                    )
                    logger.info(
                        "\nОбработка неизвестных брендов завершилась "
                        "ошибкой"
                    )
                else:
                    if isinstance(result, dict) and all(
                        key in result
                        for key in ("total", "resolved", "skipped")
                    ):
                        logger.info(
                            f"\nРазрешение неизвестных брендов: всего "
                            f"{result['total']}, разрешено "
                            f"{result['resolved']}, пропущено "
                            f"{result['skipped']}"
                        )
                    else:
                        logger.warning(
                            "Callback неизвестных брендов вернул "
                            "некорректный результат"
                        )
                        logger.info(
                            "\nОбработка неизвестных брендов вернула "
                            "некорректный результат"
                        )

        if stats.get("status_counts_by_seller"):
            lines = ["Удалено по статусам (по продавцам):"]
            for seller in sellers:
                status_counts = stats.bucket(
                    "status_counts_by_seller",
                ).get(seller.name)
                if not status_counts:
                    continue
                lines.append(f"  {seller.name}:")
                for status_name in sorted(
                        status_counts.keys(), key=lambda x: x.lower()
                ):
                    lines.append(
                        f'    "{status_name}": '
                        f"{status_counts[status_name]}"
                    )
            if len(lines) > 1:
                logger.lines(
                    lines[1:], Channel.INFO_LOG,
                    title="\n" + lines[0],
                )
                for line in lines:
                    logger.report(line)

        if stats.get("owner_counts_by_seller"):
            lines = [
                "Удалено по владельцам (не из списка продавцов):"
            ]
            for seller in sellers:
                owner_counts = stats.bucket(
                    "owner_counts_by_seller",
                ).get(seller.name)
                if not owner_counts:
                    continue
                lines.append(f"  {seller.name}:")
                for owner_name in sorted(
                        (k for k in owner_counts if k != "(пусто)"),
                        key=lambda x: x.lower(),
                ):
                    lines.append(
                        f'    "{owner_name}": '
                        f"{owner_counts[owner_name]}"
                    )
                empty_owner_count = owner_counts.get("(пусто)", 0)
                if empty_owner_count:
                    lines.append(
                        f"    Без указания владельца: "
                        f"{empty_owner_count}"
                    )
            if len(lines) > 1:
                logger.lines(
                    lines[1:], Channel.INFO_LOG,
                    title="\n" + lines[0],
                )
                for line in lines:
                    logger.report(line)

        # ============================================================
        # Фаза 4. Дубли.
        # ============================================================
        logger.fanout(
            "Проверка дублей КИЗов",
            Channel.STATUS, Channel.REPORT, separator=True,
        )
        dup_stats = SalesDuplicatesResolver.resolve(
            ctx.sales_dir, sales_gen,
            self._duplicate_keeper_resolver, logger,
        )
        lines = []
        if dup_stats['intra_files']:
            intra_line = (
                f"  Внутрифайловых: {dup_stats['intra_files']} файлов"
            )
            if dup_stats['intra_deleted_rows']:
                intra_line += (
                    f", удалено {dup_stats['intra_deleted_rows']} строк"
                )
            lines.append(intra_line)
        if dup_stats['inter_count']:
            lines.append(
                f"  Межфайловых: {dup_stats['inter_count']} КИЗов"
            )
        if dup_stats['resolved']:
            lines.append(
                f"  Разрешено в пользу файла: {dup_stats['resolved']}"
            )
        if dup_stats['removed_occurrences']:
            lines.append(
                f"  Удалено вхождений: "
                f"{dup_stats['removed_occurrences']}"
            )
        logger.lines(lines, Channel.INFO_LOG, title="\nДубли КИЗов:")

        # ============================================================
        # Фаза 5. Сводка «Созданы файлы продаж».
        # ============================================================
        lines: list = []
        per_receiver_created = stats.bucket("per_receiver_created")
        per_receiver_inn = stats.bucket("per_receiver_inn")
        for seller in sellers:
            to_name = seller.name
            per_from = per_receiver_created.get(to_name)
            if not per_from:
                continue
            inn = per_receiver_inn.get(to_name, "")
            lines.append(f" Для {to_name}:")
            for from_name, count in per_from.items():
                lines.append(
                    f" {from_name} - {to_name} _ {inn}: {count} КИЗов"
                )
        logger.lines(
            lines, Channel.INFO_LOG, title="\nСозданы файлы продаж:",
        )

        # ============================================================
        # Фаза 5.1. XML-филлеры по готовым файлам продаж.
        # ============================================================
        # Дубли уже разрешены в Фазе 4 — в ctx.sales_dir лежат
        # финальные .xlsx. XML строится ровно из них.
        logger.fanout(
            "Формирование XML по файлам продаж",
            Channel.STATUS, Channel.REPORT, separator=True,
        )

        try:
            xml_stats = SalesXmlGenerator.regenerate(
                ctx.sales_dir, sellers, signers, logger,
            )
        except Exception as e:
            logger.critical(
                f"Ошибка формирования XML: {e}",
                can_influence=False,
            )
            xml_stats = None

        if xml_stats is not None:
            if xml_stats["no_signer"]:
                logger.warning(
                    "XML-файлы не созданы: в справочнике сотрудников "
                    "нет подписанта"
                )
            else:
                lines = []
                if xml_stats['files_total']:
                    lines.append(
                        f"  Файлов .xlsx: {xml_stats['files_total']}"
                    )
                if xml_stats['files_created']:
                    lines.append(
                        f"  Создано .xml: "
                        f"{xml_stats['files_created']}"
                    )
                if xml_stats['files_skipped']:
                    lines.append(
                        f"  Пропущено: {xml_stats['files_skipped']}"
                    )
                if xml_stats['items_total']:
                    lines.append(
                        f"  Позиций всего: {xml_stats['items_total']}"
                    )
                logger.lines(
                    lines, Channel.INFO_LOG,
                    title="\nXML по файлам продаж:",
                )

        # ============================================================
        # Фаза 6. Установка цен и финализация.
        # ============================================================
        logger.fanout(
            "Внесение цен и финализация",
            Channel.STATUS, Channel.REPORT, separator=True,
        )
        logger.debug(f"Фаза 6: старт, all_prices={len(all_prices)}")

        for seller in sellers:
            price_map = all_prices.get(seller.name, {})
            prices_list = list(price_map.values())

            new_name = FilenameUtils.format_with_extension(
                f"ИТОГ {seller.name} {{date}}", ctx.date_str
            )
            new_path = ctx.work_folder / new_name

            logger.report(f"\nУстановка цен в файле продавца: {seller.name}")
            logger.status(f"Установка цен: {new_path.name}")

            decision = AveragePriceResolver.resolve(
                saved_prices, seller.name, prices_list
            )

            if decision.need_dialog:
                if self._price_requester is None:
                    stats.inc("sellers_skipped_no_requester")
                    logger.warning(
                        f"Не могу запросить цену без UI-callback, "
                        f"пропускаю продавца '{seller.name}'"
                    )
                    continue
                logger.status(f"Запрос цены для продавца: {seller.name}")
                user_price = self._price_requester(seller.name)
                if user_price is None:
                    stats.inc("sellers_skipped_cancelled")
                    logger.report(
                        f" Пользователь отменил ввод для продавца "
                        f"'{seller.name}' – пропускаем"
                    )
                    continue
                average_price = user_price
                old_price = saved_prices.get(seller.name)
                if old_price != average_price:
                    stats.bucket("average_changes")[seller.name] = (
                        old_price, average_price,
                    )
                saved_prices[seller.name] = average_price
                logger.report(f" Пользователь ввёл цену: {average_price}")
            else:
                average_price = decision.price
                old_price = saved_prices.get(seller.name)
                if old_price != average_price:
                    stats.bucket("average_changes")[seller.name] = (
                        old_price, average_price,
                    )
                if prices_list:
                    logger.report(
                        f" Загружено {len(prices_list)} цен из отчёта, "
                        f"средняя: {average_price}"
                    )
                elif saved_prices.get(seller.name):
                    logger.report(
                        f" Использую сохранённую цену: {average_price}"
                    )
                else:
                    logger.report(
                        f" Использую случайную среднюю с другого "
                        f"продавца: {average_price}"
                    )

            if new_path.is_file() and ExcelHelper.is_column_numeric(
                new_path,
                price_col=PriceFiller.PRICE_COL,
                kiz_col=PriceFiller.KIZ_COL,
                logger=logger,
                header=PriceFiller.HEADER_KIZ,
            ):
                stats.inc("sellers_skipped_ready")
                logger.report(
                    f"ИТОГ {seller.name} уже создан и обработан "
                    f"ранее – пропускаем."
                )
                saved_prices[seller.name] = average_price
                continue

            file_path = ctx.processing_dir / f"{seller.name}.xlsx"
            if not file_path.is_file():
                stats.inc("sellers_skipped_no_file")
                stats.add("sellers_without_files", seller.name)
                logger.report(
                    f"Файл для продавца '{seller.name}' не найден – пропущен"
                )
                continue

            result = FileHelper.copy_file_with_log(
                file_path, new_path, logger,
                description="итоговый файл", overwrite=True,
            )
            if result["status"] != "copied":
                logger.warning(
                    f"\n{new_path.name}: не удалось скопировать "
                    f"({result['status']})"
                )
                continue
            logger.report(f"Файл скопирован в корень: {new_path.name}")

            wb = WorkbookOpener.open(
                new_path, logger=logger,
                description="итоговый файл", read_only=False,
            )
            if wb is None:
                continue

            try:
                sheet = wb.active
                if sheet.max_row < 2:
                    logger.report(
                        " Файл пуст (только заголовки) – пропущен"
                    )
                    continue

                logger.status(f"Подстановка цен по GTIN для {seller.name}")
                stage2_stats = PriceFiller.fill_by_gtin_clusters(
                    sheet, price_map, logger=logger,
                )
                if stage2_stats.total_gtins_in_prices:
                    logger.report(
                        f" GTIN в ценах: "
                        f"{stage2_stats.total_gtins_in_prices}"
                    )
                if stage2_stats.skipped_already_priced:
                    logger.report(
                        f" Пропущено (цена уже стоит): "
                        f"{stage2_stats.skipped_already_priced}"
                    )
                if stage2_stats.skipped_no_gtin:
                    logger.report(
                        f" Пропущено (нет GTIN): "
                        f"{stage2_stats.skipped_no_gtin}"
                    )
                if stage2_stats.skipped_not_in_prices:
                    logger.report(
                        f" Пропущено (GTIN нет в ценах): "
                        f"{stage2_stats.skipped_not_in_prices} строк, "
                        f"{stage2_stats.unique_gtins_not_in_prices} "
                        f"уникальных"
                    )
                if stage2_stats.filled_rows:
                    logger.report(
                        f" Установлено цен по GTIN: "
                        f"{stage2_stats.filled_rows} строк, "
                        f"{stage2_stats.unique_gtins_filled} уникальных "
                        f"GTIN"
                    )
                stats.bucket("per_seller_filled_rows")[seller.name] = (
                    stage2_stats.filled_rows
                )
                stats.bucket("per_seller_gtins_in_prices")[
                    seller.name
                ] = stage2_stats.total_gtins_in_prices
                stats.bucket("per_seller_unique_gtins_filled")[
                    seller.name
                ] = stage2_stats.unique_gtins_filled
                stats.inc(
                    "total_gtins_in_prices",
                    stage2_stats.total_gtins_in_prices,
                )
                stats.inc("total_filled_rows", stage2_stats.filled_rows)
                stats.inc(
                    "total_unique_gtins_filled",
                    stage2_stats.unique_gtins_filled,
                )
                stats.inc(
                    "total_skipped_already_priced",
                    stage2_stats.skipped_already_priced,
                )
                stats.inc(
                    "total_skipped_no_gtin",
                    stage2_stats.skipped_no_gtin,
                )
                stats.inc(
                    "total_skipped_not_in_prices",
                    stage2_stats.skipped_not_in_prices,
                )
                stats.inc(
                    "total_unique_gtins_not_in_prices",
                    stage2_stats.unique_gtins_not_in_prices,
                )

                logger.status(f"Генерация цен по средней для {seller.name}")
                stage3_count = PriceFiller.fill_by_average(
                    sheet, average_price
                )
                stats.bucket("per_seller_stage3")[
                    seller.name
                ] = stage3_count
                stats.inc("total_stage3", stage3_count)
                logger.report(
                    f" Сгенерировано цен по средней: {stage3_count}"
                )

                wb.save(new_path)
                logger.report(
                    f" Итоговый файл сохранён: {new_path.name}"
                )
                saved_prices[seller.name] = average_price
                stats.inc("sellers_processed")

            except Exception as e:
                stats.inc("sellers_with_error")
                logger.critical(
                    f"Ошибка обработки файла {new_path.name}: {e}",
                    can_influence=False,
                )
            finally:
                try:
                    wb.close()
                except Exception:
                    pass

        logger.lines(
            [
                stats.result("sellers_processed"),
                stats.result("sellers_skipped_ready"),
                stats.result("sellers_skipped_no_file"),
                stats.result("sellers_skipped_no_requester"),
                stats.result("sellers_skipped_cancelled"),
                stats.result("sellers_with_error"),
                stats.result("sellers_without_files"),
            ],
            Channel.INFO_LOG, indent=2,
            title="\nОбработка продавцов:",
        )

        if stats.get("average_changes"):
            logger.lines(
                [
                    f"{seller_name}: "
                    f"{old if old is not None else '—'} → {new}"
                    for seller_name, (old, new) in stats[
                    "average_changes"
                ].items()
                ],
                Channel.INFO_LOG, indent=2,
                title="\nИзменения средних цен:",
            )

        per_seller_lines = []
        for seller in sellers:
            filled = stats.bucket(
                "per_seller_filled_rows",
            ).get(seller.name, 0)
            total_g = stats.bucket(
                "per_seller_gtins_in_prices",
            ).get(seller.name, 0)
            if filled == 0 and total_g == 0:
                continue
            unique_filled = stats.bucket(
                "per_seller_unique_gtins_filled",
            ).get(seller.name, 0)
            per_seller_lines.append(
                f"  {seller.name}: {total_g} GTIN в ценах, "
                f"{filled} строк / {unique_filled} GTIN установлено"
            )

        has_any = bool(per_seller_lines) or any(
            stats.get(key, 0) > 0 for key in (
                "total_gtins_in_prices",
                "total_skipped_already_priced",
                "total_skipped_no_gtin",
                "total_skipped_not_in_prices",
                "total_filled_rows",
            )
        )

        if has_any:
            logger.lines(
                [
                    "По продавцам:" if per_seller_lines else None,
                    *per_seller_lines,
                    stats.result("total_gtins_in_prices"),
                    stats.result("total_skipped_already_priced"),
                    stats.result("total_skipped_no_gtin"),
                    (
                        f"Пропущено (GTIN нет в ценах): "
                        f"{stats['total_skipped_not_in_prices']} строк, "
                        f"{stats['total_unique_gtins_not_in_prices']} "
                        f"уникальных"
                        if stats.get(
                            "total_skipped_not_in_prices", 0,
                        ) > 0 else None
                    ),
                    (
                        f"Установлено цен по GTIN: "
                        f"{stats['total_filled_rows']} строк, "
                        f"{stats['total_unique_gtins_filled']} "
                        f"уникальных GTIN"
                        if stats.get("total_filled_rows", 0) > 0
                        else None
                    ),
                ],
                Channel.INFO_LOG, indent=2,
                title="\nGTIN-заполнение:",
            )

        total_stage1 = stats.get("total_stage1", 0)
        total_stage3 = stats.get("total_stage3", 0)
        total_stage2_effective = stats.get("total_filled_rows", 0)
        total_all = total_stage1 + total_stage2_effective + total_stage3
        pct1 = (
            round(total_stage1 * 100 / total_all) if total_all > 0 else 0
        )
        pct2 = (
            round(total_stage2_effective * 100 / total_all)
            if total_all > 0 else 0
        )
        pct3 = (
            round(total_stage3 * 100 / total_all) if total_all > 0 else 0
        )
        per_seller_lines = []
        for seller in sellers:
            s1 = stats.bucket("per_seller_stage1").get(
                seller.name, 0,
            )
            s2 = stats.bucket("per_seller_filled_rows").get(
                seller.name, 0,
            )
            s3 = stats.bucket("per_seller_stage3").get(
                seller.name, 0,
            )

            total_s = s1 + s2 + s3
            if total_s == 0:
                continue
            per_seller_lines.append(
                f"  {seller.name}: {total_s} "
                f"(отчёт {s1} / GTIN {s2} / средняя {s3})"
            )
        logger.lines(
            [
                f"Из отчёта: {total_stage1} ({pct1}%)",
                f"По кластерам GTIN: {total_stage2_effective} ({pct2}%)",
                f"По средней: {total_stage3} ({pct3}%)",
                f"Всего: {total_all}",
                "" if per_seller_lines else None,
                "По продавцам:" if per_seller_lines else None,
                *per_seller_lines,
            ],
            Channel.INFO_LOG, indent=2,
            title="\nУстановлено цен:",
        )

        # ============================================================
        # Фаза 6.1. Отложенная запись в базу КИЗов.
        # ============================================================
        before_db = self.kiz_validator.storage.count()

        if pending_sold:
            to_write = {
                k: sold for k, sold in pending_sold.items()
                if k not in to_delete
            }
            if to_write:
                logger.status("Запись отложенных продаж в базу КИЗов")
                with self.kiz_validator.batch():
                    for k, sold in to_write.items():
                        self.kiz_validator.apply_sale(k, sold)
                        stats.inc("written")
        FbsBufferKiz(ctx.processing_dir).clear()

        to_delete_base = {k for k in to_delete if k in base_keys}
        if to_delete_base:
            logger.status("Удаление записей из базы КИЗов")
            with self.kiz_validator.batch():
                stats.inc(
                    "deleted",
                    self.kiz_validator.remove_kizs(to_delete_base),
                )
            if stats["deleted"] != len(to_delete_base):
                logger.warning(
                    f"remove_kizs: запрошено удалить "
                    f"{len(to_delete_base)}, "
                    f"реально удалено {stats['deleted']} – "
                    f"расхождение"
                )

        written = stats.get("written", 0)
        deleted = stats.get("deleted", 0)
        if written or deleted:
            after_db = self.kiz_validator.storage.count()
            delta = after_db - before_db
            delta_str = f"{'+' if delta >= 0 else ''}{delta}"
            logger.lines(
                [
                    f"Записано: {written}" if written else None,
                    f"Удалено: {deleted}" if deleted else None,
                    (
                        f"База КИЗов: {before_db} → {after_db} "
                        f"({delta_str})"
                    ),
                ],
                Channel.INFO_LOG, indent=2,
                title="\nЗапись в базу КИЗов:",
            )

        logger.fanout(
            "Финализация завершена",
            Channel.REPORT, separator=True,
        )
        logger.status(
            "Внесение цен и финализация завершены. "
            "Работа с отчётами завершена"
        )
        logger.debug(
            f"Фаза 6: завершена, "
            f"sellers_processed={stats.get('sellers_processed', 0)}"
        )

        # ============================================================
        # Фаза 7. Финал.
        # ============================================================
        logger.fanout(
            "Обработка завершена",
            Channel.STATUS, Channel.REPORT, Channel.INFO_LOG,
            separator=True,
        )
        logger.debug(
            f"completion: завершён, "
            f"обработано={stats.get('sellers_processed', 0)}, "
            f"возврат saved_prices({len(saved_prices)})"
        )
        return saved_prices
