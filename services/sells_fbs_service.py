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
    WorkbookOpener,
    WorkbookWriter,
    BaseMpReportReader,
    WBReportReader,
    OZONReportReader,
    WarehouseReportReader,
    WarehouseReportWriter,
    FileTypeDetector,
    ReturnsTxtWriter,
    SalesFileGenerator,
    SalesDuplicatesResolver,
    PreFinalRow,
    BestMarkReport,
    BestMarkSalesReader,
    FbsFinalWriter,
)
from utils.matchers import Matcher
from utils.txt_helper import TextFileWriter
from utils.text_utils import TextUtils
from utils.file_helper import FileHelper, FilenameUtils
from datetime import datetime
from functools import partial
from utils.log_tools.log_composer import LogComposer
from utils.price_utils import AveragePriceResolver, PriceFiller
from utils.path_manager import PathManager
from utils.documents.sales_xml_regenerator import SalesXmlGenerator
from utils.fbs_buferprices import FbsBufferPrices
from utils.fbs_bufferkiz import FbsBufferKiz
from models.services_workspace import FbsWorkspaceState
from models.kiz_models import KizProcessingData
from utils.kiz_utils import KizUtils
from services.kiz_validator import KizValidator
from services.subservices.logging import Channel, Stats

class PreparationService:
    """Сервис шага «Подготовка»: опознание, копирование, разбор,
    чтение отчётов, разрешение конфликтов, финализация.

    Роль:
        Фазы:
            TaskContext и логгер,
            очистка устаревших записей,
            опознание входных файлов,
            копирование склада,
            сбор неизвестных имён,
            копирование отчётов МП,
            разбивка склада,
            накопление данных склада, WB и Ozon в общем результате,
            разрешение конфликтов КИЗов,
            финализация (цены, очередь КИЗов, .txt, сводки).

    Публичный API:
        prepare(target_dir, files=None, sellers=None).
    """

    # Ярлыки источников для разрешения конфликтов.
    # Коды: 0 — склад, 1 — WB, 2 — Ozon.
    _SOURCE_LABELS = {0: "ЧЗ МП", 1: "WB", 2: "Ozon"}

    # Подписи для Stats.result(): {ключ: [подпись, ...]}.
    _STAT_LABELS = {
        "added_wh": ["Из отчётов со склада"],
        "added_wb": ["Из отчётов WB"],
        "added_ozon": ["Из отчётов Ozon"],
        "pending_total": ["Всего к записи"],
        "kiz_processed": ["Очищено вхождений КИЗов"],
        "workspace_finals": ["Итоговых файлов"],
        "workspace_prepared": ["Подготовлено TXT"],
        "workspace_processed": ["Обнаружено файлов BestMark"],
        "workspace_pending": ["КИЗов в очереди на запись"],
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

    @staticmethod
    def inspect_workspace(target_dir, sellers) -> FbsWorkspaceState:
        """Определяет состояние рабочей директории без её изменения."""
        root, stamp = TaskContext.resolve_work_folder(target_dir, "ЧЗ_МП_{date}")
        finals = tuple(sorted(
            path for path in root.glob(f"ИТОГ * {stamp}.xlsx") if path.is_file()
        ))
        processing = root / "Обработка"
        pending = FbsBufferKiz(processing).load()
        prepared, processed = set(), set()
        for seller in sellers:
            if (processing / f"{seller.name}.txt").is_file():
                prepared.add(seller.name)
            if (processing / f"{seller.name}.xlsx").is_file():
                processed.add(seller.name)

        return FbsWorkspaceState(
            root=root, finals=finals, pending=len(pending),
            prepared=frozenset(prepared), processed=frozenset(processed),
        )

    @staticmethod
    def _archive_workspace(workspace, action, files, logger):
        """Архивирует выбранные группы и возвращает актуальные пути входных файлов."""
        root = workspace.root
        archive = FilenameUtils.next_numbered_dir(root, "Сессия-")
        processing = root / "Обработка"
        copy, move = [], []
        reports = root / "Отчёты"
        if reports.is_dir():
            move.append(reports)
        if processing.is_dir():
            for path in processing.iterdir():
                if not path.is_file():
                    continue
                if path.name == FbsBufferPrices.FILENAME:
                    copy.append(path)
                elif (path.name == FbsBufferKiz.FILENAME
                      or path.suffix.lower() in {".txt", ".xlsx", ".xls", ".xlsm"}):
                    move.append(path)

        results = copy if action == "append" else move
        results.extend(workspace.finals)
        sales = root / "Продажи"
        if sales.is_dir():
            results.append(sales)

        inputs = []
        for original in files:
            path = Path(original).absolute()
            if not path.is_file():
                raise FileNotFoundError(path)
            if any(path.is_relative_to(item.absolute()) for item in move):
                path = archive / path.relative_to(root.absolute())
            inputs.append(str(path))

        counts = FileHelper.archive(root, archive, copy=copy, move=move, logger=logger)
        groups = []
        for title, paths in (("Перенесено", move), ("Скопировано", copy)):
            totals = {}
            for path in paths:
                if path in workspace.finals:
                    group = "ИТОГи"
                elif path.name == FbsBufferPrices.FILENAME:
                    group = "Буфер цен"
                else:
                    group = path.relative_to(root).parts[0]
                totals[group] = totals.get(group, 0) + counts[path]
            rows = LogComposer.pairs(totals, template="    {key}: {value}", skip_empty=True)
            if rows:
                groups.append([title + ":"] + rows)

        logger.lines(
            LogComposer.blocks(
                f"Предыдущий проход сохранён в {archive.name}.",
                *groups,
                [
                    f"Всего заархивировано: {sum(counts.values())} файлов.",
                    f"Очередь предыдущего прохода перенесена в архив. КИЗов: {workspace.pending}"
                    if workspace.pending else None,
                ],
            ),
            Channel.INFO_LOG,
        )
        return inputs

    def prepare(self, target_dir, files=None, sellers=None, *, action="new", workspace=None):
        """Запускает подготовку.

        Вход:
            target_dir — корневая папка задачи.
            files — список входных файлов (склад / WB / Ozon).
            action — new, append или replace только для подготовки.
            workspace — состояние каталога при выборе действия в окне.
            sellers — список Seller. None → [].

        Выход: сведения о созданных TXT и количестве цен для окна.
        """
        if sellers is None:
            sellers = []
        if files is None:
            files = []

        current = self.inspect_workspace(target_dir, sellers)
        if workspace is not None and current != workspace:
            raise RuntimeError("Состояние рабочей папки изменилось. Повторите подготовку.")
        if action not in ("new", "append", "replace"):
            raise ValueError(f"Неизвестный режим подготовки: {action}")
        if action == "new" and (current.finals or current.pending or current.prepared):
            raise RuntimeError("Обнаружены результаты предыдущего прохода. "
                               "Необходимо выбрать способ обработки.")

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
        stats = Stats({
            "copied_wb": 0, "copied_ozon": 0, "copied_wh": 0,
            "copied_unknown": 0, "copied_garbage": 0,
            "processed_returns": 0, "exists": 0, "error": 0,
            "added_wh": 0, "added_wb": 0, "added_ozon": 0,
            "sellers_wb": set(), "sellers_ozon": set(),
        }, labels=self._STAT_LABELS)

        if ctx.work_folder != current.root:
            raise RuntimeError("Состояние рабочей папки изменилось. Повторите подготовку.")
        logger.debug(
            f"inspect_workspace: root={current.root}, finals={len(current.finals)}, "
            f"pending={current.pending}, txt={len(current.prepared)}, xlsx={len(current.processed)}"
        )
        if action != "new":
            operation = "Дополнение" if action == "append" else "Замена"
            logger.fanout(f"Новая сессия — {operation}", Channel.REPORT,
                          Channel.INFO_LOG, separator=True)
            stats.update({
                "workspace_finals": len(current.finals),
                "workspace_prepared": len(current.prepared),
                "workspace_processed": len(current.processed),
                "workspace_pending": current.pending,
            })
            logger.lines(
                stats.results(
                    "workspace_finals", "workspace_prepared",
                    "workspace_processed", "workspace_pending",
                ),
                Channel.INFO_LOG, indent=4,
                title="Обнаружены признаки предыдущего прохода.",
            )
            logger.status("Подготовка архива предыдущего прохода...")
            files = self._archive_workspace(current, action, files, logger)

        logger.fanout(
            f"Подготовка от {ctx.today.strftime('%d.%m.%Y %H:%M')}",
            Channel.REPORT, separator=True,
        )
        logger.report(f"Рабочая папка: {ctx.work_folder}")

        # ---------- Фаза 1.1. Очистка старых записей. ----------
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
        for src, file_type in detected.items():
            if file_type != "wh":
                continue
            logger.fanout(f"Обработка файла: {Path(src).name}", Channel.STATUS, Channel.REPORT)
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

            logger.fanout(f"Обработка файла: {src_path.name}", Channel.STATUS, Channel.REPORT)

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
        copied_keys = (
            "copied_wh", "copied_wb", "copied_ozon",
            "copied_unknown", "copied_garbage", "processed_returns",
        )
        for title, keys in (
            ("Скопировано всего", copied_keys),
            ("Не скопировано", ("exists", "error")),
        ):
            total = stats.total(*keys)
            logger.lines(
                stats.results(*keys), Channel.INFO_LOG, indent=2,
                title=f"{title}: {total}" if total else None,
            )
        logger.lines(
            stats.results("sellers_wb", "sellers_ozon"),
            Channel.INFO_LOG, indent=2, title="Продавцы:",
        )
        # ---------- Фаза 6. Разбивка склада. ----------


        logger.fanout(
            "Разбивка складских отчётов по продавцам",
            Channel.STATUS, Channel.REPORT, Channel.INFO_LOG, separator=True,
        )
        self._write_wh_reports(
            ctx, logger, sellers, decisions, returns_txt_path,
        )

        # ---------- Фаза 7. Чтение отчётов. ----------
        logger.fanout(
            "Этап: Чтение отчётов",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )

        reports = BaseMpReportReader.create_result(seller.name for seller in sellers)
        self._read_wh_reports(ctx, sellers, logger, stats, reports)
        self._read_wb_reports(ctx, sellers, logger, stats, reports)
        self._read_ozon_reports(ctx, sellers, logger, stats, reports)
        stats.update(reports)

        self._log_skipped_details(stats, sellers, logger)

        # ---------- Фаза 8. Разрешение конфликтов. ----------
        self._resolve_kiz_conflicts(stats, sellers, logger)

        # ---------- Фаза 9. Финализация. ----------
        logger.fanout(
            "Этап: Финализация",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )
        pending_sold = self._build_pending_sold(stats, logger)
        result = self._finalize_reports(
            ctx, logger, sellers,
            pending_sold, detected, stats,
        )

        # ---------- Финал. ----------
        logger.fanout(
            "Подготовка завершена",
            Channel.REPORT, Channel.INFO_LOG, separator=True,
        )
        return result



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

        lines = totals.results(
            "created", "appended", "skipped_garbage",
            "written_unknown", "written_returns",
        )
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

    def _read_wh_reports(self, ctx, sellers, logger, stats, result) -> None:
        """Пополняет общий результат отчётами склада и выводит сводку этого источника."""
        files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Отчёт_склада_*.xlsx",
        )
        blocks = []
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
                    logger=logger, stats=stats,
                    counters={"processed": "kiz_processed"},
                )
                if read_result.reason is not None:
                    result["missed_files"].append(
                        (file_path.name, read_result.reason)
                    )
                    continue
                data = read_result.data
                if data is None:
                    continue

                WarehouseReportReader.collect(result, data, 0, warehouse_day=today_str)
                stats.inc("added_wh", data.added)
                blocks.append(WarehouseReportReader.summary(file_path.name, data, stats))
            except Exception as e:
                logger.critical(
                    f"Ошибка обработки файла {file_path.name}: {e}",
                    can_influence=False,
                )
                result["missed_files"].append(
                    (file_path.name, "ошибка чтения")
                )
                continue

        logger.lines(LogComposer.blocks(*blocks), Channel.INFO_LOG)

    def _read_wb_reports(self, ctx, sellers, logger, stats, result) -> None:
        """Пополняет общий результат отчётами WB и выводит сводку этого источника."""
        files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Отчёт_WB_*.xlsx",
        )
        blocks = []

        for file_path in files:
            try:
                logger.status(f"Обработка отчёта WB: {file_path.name}")
                read_result = WBReportReader.read(
                    report_path=file_path,
                    sellers=sellers,
                    kiz_validator=self.kiz_validator,
                    logger=logger, stats=stats,
                    counters={"processed": "kiz_processed"},
                )
                if read_result.reason is not None:
                    result["missed_files"].append(
                        (file_path.name, read_result.reason)
                    )
                    continue
                data = read_result.data
                if data is None:
                    continue

                WBReportReader.collect(result, data, 1)
                stats.inc("added_wb", data.added)
                stats.bucket("wb_sellers_with_kiz", set).add(data.seller.name)
                blocks.append(WBReportReader.summary(file_path.name, data, stats))
            except Exception as e:
                logger.critical(
                    f"Ошибка обработки файла {file_path.name}: {e}",
                    can_influence=False,
                )
                result["missed_files"].append(
                    (file_path.name, "ошибка чтения")
                )
                continue

        logger.lines(LogComposer.blocks(*blocks), Channel.INFO_LOG)

    def _read_ozon_reports(self, ctx, sellers, logger, stats, result) -> None:
        """Пополняет общий результат отчётами Ozon и выводит сводку этого источника."""
        files = FileHelper.find_files_by_pattern(
            ctx.reports_dir, "Отчёт_OZON_*.xlsx",
        )
        blocks = []

        for file_path in files:
            try:
                logger.status(f"Обработка отчёта Ozon: {file_path.name}")
                read_result = OZONReportReader.read(
                    report_path=file_path,
                    sellers=sellers,
                    kiz_validator=self.kiz_validator,
                    logger=logger, stats=stats,
                    counters={"processed": "kiz_processed"},
                )
                if read_result.reason is not None:
                    result["missed_files"].append(
                        (file_path.name, read_result.reason)
                    )
                    continue
                data = read_result.data
                if data is None:
                    continue

                OZONReportReader.collect(result, data, 2)
                stats.inc("added_ozon", data.added)
                blocks.append(OZONReportReader.summary(file_path.name, data, stats))
            except Exception as e:
                logger.critical(
                    f"Ошибка обработки файла {file_path.name}: {e}",
                    can_influence=False,
                )
                result["missed_files"].append(
                    (file_path.name, "ошибка чтения")
                )
                continue

        logger.lines(LogComposer.blocks(*blocks), Channel.INFO_LOG)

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
            rows = []
            for detail in details:
                returned = detail["existing_return"]
                return_part = f"возврат {returned}" if returned else "возврата нет"
                rows.append(
                    f"    {detail['kiz']}: в базе продажа "
                    f"{detail['existing_sold']}, {return_part}; "
                    f"текущая продажа {detail['sale_date']}"
                )
            logger.lines(rows, Channel.REPORT, title=f"  Продавец: {seller.name}")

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
            Группировка по короткому КИЗу. В лог попадает та же запись,
            которая определила победителя.
        """
        logger.status("Проверка дублей КИЗов между продавцами")
        kiz_owners = stats.bucket("kiz_owners")
        kiz_by_seller = stats.bucket("kiz_by_seller")

        order = {seller.name: i for i, seller in enumerate(sellers)}
        for kiz, owners in kiz_owners.items():
            if len(owners) <= 1:
                continue
            unique_sellers = {o[0] for o in owners}
            if len(unique_sellers) <= 1:
                continue
            winner_owner = BaseMpReportReader.pick_winner(owners, order)
            if winner_owner is None:
                continue
            winner = winner_owner[0]
            stats.inc("conflict_count")
            winner_date = (
                winner_owner[1] if winner_owner[1] else "дата неизвестна"
            )
            winner_label = self._SOURCE_LABELS.get(
                winner_owner[2], str(winner_owner[2])
            )
            for loser in unique_sellers:
                if loser == winner:
                    continue
                kiz_by_seller[loser].pop(kiz, None)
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
                    loser_owner = BaseMpReportReader.pick_winner(
                        (o for o in owners if o[0] == loser), order,
                    )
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
            logger.lines(stats.get("conflict_lines", ()), Channel.REPORT)
            text = stats.result("conflict_count")
            details = [
                f"Всего конфликтов: {conflict_count}",
                f"Продавцов затронуто: {len(per_seller_lost)}",
            ]
            if per_seller_lost:
                details.extend(["", "По продавцам (потеряно КИЗов):"])
                details.extend(LogComposer.pairs(
                    per_seller_lost, order=(seller.name for seller in sellers),
                    template="  {key}: {value}", skip_empty=True,
                ))
            logger.summary(
                f"\n{text}" if text else None,
                details,
                Channel.WARNING_FILE, detail_channels=(Channel.INFO_LOG,),
                title="\nКонфликты КИЗов между продавцами:",
            )
            stats.drop("conflict_lines")
            stats.drop("per_seller_lost")
            stats.drop("conflict_count")

    # ============================================================
    # Приватные методы: финализация
    # ============================================================

    @staticmethod
    def _build_pending_sold(stats, logger) -> dict:
        """Собирает отложенные продажи по победителям конфликтов.

        Вход:
            stats — Stats: читает kiz_by_seller ({seller_name:
                {storage_kiz: full_kiz}} после разрешения конфликтов) и
                sold_records_by_seller ({seller_name: {storage_kiz: date}}).
            logger — LoggerV2.

        Выход:
            dict {31-символьный КИЗ: "DD-MM-YYYY"}.

        Роль:
            Для каждого КИЗа, оставшегося у продавца, берёт дату
            продажи из отчёта этого продавца и добавляет короткий КИЗ в pending. Если даты нет —
            warning и сегодняшняя дата (как fallback в валидаторе).
        """
        pending: dict = {}
        today = datetime.now().strftime("%d-%m-%Y")
        kiz_by_seller = stats.bucket("kiz_by_seller")
        sold_records_by_seller = stats.bucket(
            "sold_records_by_seller",
        )
        for seller_name, full_by_storage in kiz_by_seller.items():
            records = sold_records_by_seller.get(seller_name, {})
            for short in full_by_storage:
                sold_date = records.get(short)
                if sold_date is None:
                    logger.warning(
                        f"Нет даты продажи для КИЗа {short} "
                        f"у продавца '{seller_name}', "
                        f"использую сегодняшнюю"
                    )
                    sold_date = today
                pending[short] = sold_date
        return pending

    def _finalize_reports(self, ctx, logger, sellers,
                          pending_sold, detected, stats) -> dict:
        """Сохранение цен, буфера, .txt, сводки.

        Вход:
            ctx — TaskContext.
            logger — LoggerV2.
            sellers — список Seller.
            pending_sold — {31-символьный КИЗ: дата} для отложенной
                записи после ИТОГ.
            detected — dict от _detect_all (для has_any_files).
            stats — Stats: читает kiz_by_seller, prices_by_seller,
                wb_sellers_with_kiz, missed_files, copied_garbage,
                processed_returns, added_wh, added_wb, added_ozon;
                пишет successful_txt и pending_total.

        Выход:
            dict {"successful_txt": list, "total_prices": int}.
        """
        prices_by_seller = stats.bucket("prices_by_seller")
        kiz_by_seller = stats.bucket("kiz_by_seller")
        seller_order = tuple(seller.name for seller in sellers)

        # 1. Сохранение цен.
        try:
            FbsBufferPrices(ctx.processing_dir).accumulate(
                prices_by_seller, logger, stats=stats,
            )
            logger.report(
                f"  Цены сохранены в {FbsBufferPrices.FILENAME}"
            )
            total_prices = sum(
                len(p) for p in prices_by_seller.values()
            )
            if total_prices > 0:
                status_text = "Цены с отчётов WB сохранены"
                wb_sellers_with_kiz = stats.get(
                    "wb_sellers_with_kiz", set(),
                )
                no_price_names = [
                    seller.name for seller in sellers
                    if seller.name in wb_sellers_with_kiz
                       and not prices_by_seller.get(seller.name)
                ]
                price_lines = LogComposer.pairs(
                    prices_by_seller, order=seller_order,
                    value_format=len, skip_empty=True,
                )
                if no_price_names:
                    price_lines.append(f"Без цен: {', '.join(no_price_names)}")
                logger.lines(
                    price_lines, Channel.INFO_LOG, indent=2,
                    title="\nСохранение цен из отчётов WB:",
                )
            else:
                status_text = "Цены с отчётов WB не обнаружены"
            logger.status(status_text)
        except OSError as error:
            raise OSError(f"Не удалось сохранить {FbsBufferPrices.FILENAME}: {error}") from error
        # 1.1. Сохранение отложенной записи.
        try:
            FbsBufferKiz(ctx.processing_dir).save(pending_sold)
            if pending_sold:
                logger.report(
                    f"  Отложенная запись сохранена: "
                    f"{len(pending_sold)}"
                )
        except OSError as error:
            raise OSError(f"Не удалось сохранить {FbsBufferKiz.FILENAME}: {error}") from error
        # 2. Запись .txt по продавцам.
        logger.fanout(
            "Сохранение текстовых файлов",
            Channel.REPORT, separator=True,
        )
        saved_txt = {}
        for seller_name, full_by_storage in kiz_by_seller.items():
            if not full_by_storage:
                logger.fanout(
                    f"{seller_name}: нет КИЗов, TXT не создан",
                    Channel.STATUS, Channel.REPORT,
                )
                continue
            txt_path = ctx.processing_dir / f"{seller_name}.txt"
            ok = TextFileWriter.write(
                txt_path, header=None, items=sorted(full_by_storage.values()),
                logger=logger,
            )
            if ok:
                stats.add("successful_txt", txt_path.name)
                saved_txt[seller_name] = len(full_by_storage)
                logger.fanout(
                    f"{txt_path.name}: сохранено КИЗов — {len(full_by_storage)}",
                    Channel.STATUS, Channel.REPORT,
                )

        logger.lines(
            stats.get("successful_txt", ()),
            Channel.INFO_LOG, indent=2,
            title="\nСозданы файлы для обработки:",
        )

        # 3. Пропущенные файлы.
        logger.lines(
            (f"{name} ({reason})" for name, reason in stats.get("missed_files", ())),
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
                LogComposer.pairs(saved_txt, order=seller_order, skip_empty=True),
                Channel.INFO_LOG, indent=2,
                title="\nСохранено КИЗов по продавцам:",
            )

        # 5. Сводка собранных к записи КИЗов.
        stats["pending_total"] = len(pending_sold)
        logger.lines(
            stats.results(
                "added_wh", "added_wb", "added_ozon",
                "pending_total", "kiz_processed",
                "copied_garbage", "processed_returns",
            ),
            Channel.INFO_LOG, indent=2,
            title="\nСобрано к записи в базу КИЗов:",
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
    Источник (final / processing) передаёт вызывающее окно. Не пишет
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

    @staticmethod
    def available_sources(target_dir, sellers):
        """Определяет доступность файлов BestMark и ИТОГов."""
        root, stamp = TaskContext.resolve_work_folder(target_dir, "ЧЗ_МП_{date}")
        return (
            any((root / "Обработка" / f"{s.name}.xlsx").is_file() for s in sellers),
            any((root / f"ИТОГ {s.name} {stamp}.xlsx").is_file() for s in sellers),
        )

    def verify(self, target_dir, sellers, *, source: str) -> None:
        """Запускает проверку данных.

        Вход:
            target_dir — корень рабочей папки.
            sellers — список Seller с восстановленными .brands.
            source — processing для BestMark, final для ИТОГов.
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
            has_data = self.kiz_validator.storage.count() > 0
        except Exception:
            has_data = False

        if has_data:
            info_text = "Загружены сохранённые данные по ранее списанным КИЗам"
        else:
            info_text = "Не получилось загрузить данные — валидация без сохранённой базы"
        logger.info(info_text)

        validator = KizValidator(
            self.kiz_validator.storage,
            dry_run=True,
            ignore_existing=True,
        )

        # ============================================================
        # Фаза 2. Определение режима.
        # ============================================================
        description = "файлы BestMark" if source == "processing" else "итоговые файлы"
        if all(self.available_sources(target_dir, sellers)):
            logger.report("В рабочей папке обнаружены файлы BestMark и итоговые файлы.")
        logger.fanout(f"Источник проверки: {description}.", Channel.INFO_LOG, Channel.REPORT)

        logger.debug(
            f"verify: старт, sellers={len(sellers)}, mode={source}"
        )

        # ============================================================
        # Фаза 3. Этап 1 (только processing).
        # ============================================================
        if source == "final":
            logger.debug("verify: режим final, пропускаю этап 1")
        else:
            for seller in sellers:
                txt_path = ctx.processing_dir / f"{seller.name}.txt"
                xlsx_path = ctx.processing_dir / f"{seller.name}.xlsx"

                has_txt, has_xlsx = txt_path.is_file(), xlsx_path.is_file()
                if has_txt and not has_xlsx:
                    stats.add_unique("missing_names", seller.name)
                logger.debug(f"verify: seller={seller.name}, txt={has_txt}, xlsx={has_xlsx}")

        if stats.get("missing_names"):
            logger.fanout(
                "Проверка прервана: не все TXT обработаны в BestMark",
                Channel.STATUS, Channel.REPORT,
            )
            logger.lines(
                (f" {seller.name}: txt есть, xlsx отсутствует — стоп"
                 for seller in sellers if seller.name in stats["missing_names"]),
                Channel.REPORT,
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
            if source == "final":
                seller_path = (
                    ctx.work_folder
                    / f"ИТОГ {seller.name} {ctx.date_str}.xlsx"
                )
            else:
                seller_path = ctx.processing_dir / f"{seller.name}.xlsx"

            if not seller_path.is_file():
                logger.fanout(
                    f"{seller.name}: файл для проверки не найден, продавец пропущен",
                    Channel.STATUS, Channel.REPORT,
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
                    stats.add_unique("unreadable_seller_files", seller.name)
                    continue

                sheet = wb.active
                report = BestMarkReport(sheet)
                for (kiz_val,) in report.iter_values("kiz"):
                    if kiz_val is not None:
                        k_str = str(kiz_val).strip()
                        if k_str and k_str != PriceFiller.HEADER_KIZ:
                            pool.add(k_str)
            except Exception as e:
                logger.critical(
                    f"Ошибка чтения файла продавца {seller.name}: {e}",
                    can_influence=False,
                )
                stats.add_unique("unreadable_seller_files", seller.name)
                continue

            finally:
                if wb is not None:
                    try:
                        wb.close()
                    except Exception:
                        pass

            if not pool:
                stats.add_unique("empty_seller_files", seller.name)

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

                    result = reader.read(path, sellers, validator, logger, stats=stats)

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
                    for k in data.full_by_storage:
                        if k in pool:
                            pool.discard(k)
                            found += 1
                        if found >= 3:
                            break

                    match found:
                        case 3:
                            report_text = "3 вхождения, признан полностью проверенным"
                        case 2:
                            report_text = "2 вхождения, признан относительно проверенным"
                        case 1:
                            report_text = "1 вхождение, признан сомнительно проверенным"
                        case _:
                            report_text = "внимание, вхождений нет"
                            stats.bucket("no_matched").setdefault(
                                seller.name, [],
                            ).append(path.name)
                    logger.report(f" Отчёт {path.name}: {report_text}")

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
            if stats.get("unreadable_seller_files"):
                logger.fanout(
                    "Не удалось прочитать файлы продавцов для проверки",
                    Channel.STATUS, Channel.REPORT, Channel.INFO_LOG,
                )
            else:
                logger.fanout(
                    "Нет доступных файлов для проверки.",
                    Channel.STATUS, Channel.REPORT, Channel.INFO_LOG,
                )

        # Фаза 6. Финальные информационные блоки.
        blocks = []
        seller_order = tuple(seller.name for seller in sellers)
        seller_groups = partial(
            LogComposer.grouped, order=seller_order,
            group_format=lambda name: f"Продавец {name}:",
            skip_empty=False,
        )

        missing_reports = stats.bucket("missing_reports")
        if missing_reports:
            filenames = {
                name: [
                    f"Отчёт_{platform}_{TextUtils.sanitize_filename(name)}_"
                    f"{ctx.date_str}.xlsx"
                    for platform in ("WB", "OZON", "склада")
                    if platform in missing_reports[name]
                ]
                for name in seller_order if name in missing_reports
            }
            blocks.append(seller_groups(
                filenames, title="Отсутствующие отчёты:", item_indent=1,
            ))

        for key, title in (
            ("no_expected_matches", "Отчёты в которых не должно было быть "
             "совпадений из-за отсутствия КИЗов к списанию:"),
            ("no_matched", "Отчёты в которых не было найдено совпадений:"),
        ):
            reports = stats.bucket(key)
            if reports:
                blocks.append(seller_groups(reports, title=title))

        for key, title in (
            ("missing_seller_files", "Продавцы без файла для проверки:"),
            ("unreadable_seller_files", "Не удалось прочитать файлы продавцов:"),
            ("empty_seller_files", "В файлах продавцов нет КИЗов для сверки:"),
        ):
            names = stats.get(key)
            if names:
                blocks.append([title] + [f" {name}" for name in seller_order if name in names])

        unreadable_reports = stats.bucket("unreadable_reports")
        if unreadable_reports:
            lines = seller_groups(
                unreadable_reports, title="Не прочитавшиеся отчёты:",
                items_format=lambda items: (
                    f"{name} ({reason})" for name, reason in items
                ),
                item_indent=1,
            )
            blocks.append(lines)

        logger.lines(LogComposer.blocks(*blocks), Channel.INFO_LOG)
        if not stats.get("checked_sellers"):
            return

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
        Работает с копиями BestMark, формирует продажи, проставляет цены.
        Подтверждает продажу только после сохранения результата продавца.
        Исключения по статусу, владельцу и бренду относятся только к буферу.

    Публичный API:
        completion(target_dir, sellers).
    """

    # Подписи для Stats.result(): {ключ: [подпись, ...]}.
    _STAT_LABELS = {
        "pending_loaded": ["Загружено из буфера"],
        "pending_status": ["Исключено по статусу"],
        "pending_owner": ["Исключено по владельцу"],
        "pending_brand": ["Исключено по бренду"],
        "pending_withdrawn": ["Выбывших оставлено в очереди"],
        "pending_missing": ["Не обнаружено в BestMark"],
        "pending_approved": ["Подготовлено к записи"],
        "pending_written": ["Записано в БД"],
        "pending_remaining": ["Осталось в буфере"],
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
        "merged_files": ["Дополнено файлов"],
        "merged_added": ["Добавлено КИЗов"],
        "merged_repeated": ["Повторных КИЗов"],
        "merged_updated": ["Обновлено цен"],
        "sellers_skipped_no_file": ["Пропущено (нет файла)"],
        "sellers_skipped_no_requester": [
            "Пропущено (нет UI-callback)",
        ],
        "sellers_skipped_cancelled": [
            "Пропущено (отменено пользователем)",
        ],
        "sellers_with_error": ["Обработано с ошибкой"],
        "brand_total": ["КИЗов очереди на проверке бренда"],
        "brand_base": ["Из них есть в базе"],
        "brand_empty_brand": ["С пустым брендом"],
        "brand_unknown_brand": ["С неизвестным брендом"],
        "brand_unique_recognized": ["Распознано уникальных брендов"],
        "brand_saved": ["сохранено", "requires_saving=True → сохранено"],
        "brand_deleted": ["исключено из очереди", "requires_saving=False → исключено из очереди"],
        "calculated_prices": ["Всего"],
        "saved_new_prices": ["Цен в новых строках"],
        "saved_updated_prices": ["Обновлено прежних цен"],
        "preserved_prices": ["Повторов без изменения цены"],
        "saved_total_rows": ["Всего строк с ценой в сохранённых результатах"],
    }

    def __init__(self, kiz_validator, log_manager_v2,
                 brand_unknown_resolver=None,
                 duplicate_keeper_resolver=None,
                 price_requester=None) -> None:
        """Конструктор.

        Вход:
            kiz_validator — KizValidator (load, merge_sales).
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

    def _load_prices_from_json(self, processing_dir, logger):
        """Читает все цены и цены текущей сессии из одного файла."""
        data, current = FbsBufferPrices(processing_dir).load_prices()
        if not data:
            logger.report(f"  {FbsBufferPrices.FILENAME} не найден или пуст – цены не будут применены")
        return data, current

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
        self.kiz_validator.load(strict=True)
        if self.kiz_validator.storage.count():
            info_text = "Загружены сохранённые данные по ранее списанным КИЗам"
        else:
            info_text = "База КИЗов пуста"
        logger.info(info_text)

        buffer = FbsBufferKiz(ctx.processing_dir)
        pending_sold = buffer.load()
        processing: dict[str, KizProcessingData] = {}
        reports_complete = True
        stats.inc("pending_loaded", len(pending_sold))
        working_files = {}
        completed = set()
        if pending_sold:
            info_text = f"\nОтложенная запись: {len(pending_sold)} КИЗов"
        else:
            info_text = (
                "Очередь КИЗов отсутствует. "
                "Обработка выполняется без записи в базу данных."
            )
        logger.info(info_text)

        logger.status("Загрузка цен из отчётов WB")
        all_prices, current_prices = self._load_prices_from_json(ctx.processing_dir, logger)
        if all_prices:
            info_text = f"\nЦены из отчётов WB загружены: {len(all_prices)} продавцов"
        else:
            info_text = (
                "\nЦены из отчётов WB не обнаружены — средние "
                "будут взяты из сохранённых или запрошены"
            )
        logger.info(info_text)


        allowed_companies = Matcher.keys(sellers, "company")
        sales_gen = SalesFileGenerator(ctx.sales_dir, logger=logger, skip_existing=True)

        # ============================================================
        # Фаза 2. Единый цикл по продавцам с предзаполнением цен.
        # ============================================================
        for seller in sellers:
            source = ctx.processing_dir / f"{seller.name}.xlsx"
            if not source.is_file():
                if source.with_suffix(".txt").is_file():
                    reports_complete = False
                stats.inc("files_not_found")
                stats.add("sellers_without_files", seller.name)
                logger.report(
                    f"Файл для продавца '{seller.name}' "
                    f"не найден – пропущен"
                )
                continue

            stats.inc("files_found")
            file_path = FileHelper.available_path(ctx.work_folder / source.name)
            copied = FileHelper.copy_file_with_log(
                source, file_path, logger, description="копия BestMark", overwrite=False,
            )
            if copied["status"] != "copied":
                reports_complete = False
                stats.inc("sellers_with_error")
                continue
            logger.fanout(
                f"Обработка КИЗов в файле {file_path.name}",
                Channel.STATUS, Channel.REPORT,
            )

            price_map = all_prices.get(seller.name, {})

            wb = WorkbookOpener.open(
                file_path, logger=logger,
                description="предитоговый файл", read_only=False,
            )
            if wb is None:
                stats.inc("files_not_opened")
                reports_complete = False
                continue

            try:
                sheet = wb.active
                if sheet.max_row < 2:
                    stats.inc("files_empty")
                    logger.report(
                        " Файл пуст (только заголовки) – пропущен"
                    )
                    continue

                original_sheet_title = sheet.title
                try:
                    headers, filtered_rows, filter_stats, file_data = BestMarkSalesReader.read(
                        sheet, allowed_companies, seller=seller.name,
                    )
                except (KeyError, ValueError) as error:
                    reports_complete = False
                    stats.inc("sellers_with_error")
                    logger.critical(f"Ошибка чтения файла продавца {seller.name}: {error}")
                    continue
                KizUtils.merge_processing(
                    processing, file_data, allowed_keys=pending_sold,
                    priority_status="ВЫБЫЛ", priority_reason="владелец",
                )
                del file_data
                kept = filter_stats["total_kept"]
                stats.inc_many({
                    "total_rows_sum": kept + filter_stats["total_removed"],
                    "total_kept_sum": kept,
                })

                if filter_stats['status']:
                    stats.bucket("status_counts_by_seller")[
                        seller.name
                    ] = filter_stats['status']
                owner_counts = filter_stats["owner"]
                if owner_counts:
                    stats.bucket("owner_counts_by_seller")[
                        seller.name
                    ] = owner_counts

                if kept == 0:
                    stats.add("sellers_without_kiz", seller.name)
                logger.report(
                    f" Всего строк: {sheet.max_row - 1}"
                )
                for title, counts in (
                    ("Удалено по статусу:", filter_stats["status"]),
                    ("Удалено по владельцу:", owner_counts),
                ):
                    logger.lines(
                        LogComposer.pairs(
                            counts, order=sorted(counts, key=str.lower), skip_empty=True,
                        ),
                        Channel.REPORT, title=title, indent=4,
                    )
                logger.report(
                    f" После фильтрации осталось: {kept} строк"
                )
                if kept == 0:
                    logger.report(
                        " Нет строк для сохранения – файл будет "
                        "очищен (только заголовки)"
                    )
            finally:
                wb.close()

            stage1_count = 0
            rows_for_write = []
            for _, values in filtered_rows:
                new_values = list(values)
                if PriceFiller.apply_price_from_map(new_values, price_map):
                    stage1_count += 1
                rows_for_write.append(new_values)

            if stage1_count:
                stats.bucket("per_seller_stage1")[seller.name] = stage1_count
                stats.inc("total_stage1", stage1_count)

            if not WorkbookWriter.overwrite(
                file_path, headers, rows_for_write,
                sheet_name=original_sheet_title, logger=logger,
            ):
                stats.inc("sellers_with_error")
                continue
            working_files[seller.name] = (file_path, bool(rows_for_write))
            if stage1_count:
                logger.report(f" Установлено цен из отчёта: {stage1_count}")
            if kept:
                logger.info(
                    f"\nОбработка КИЗов файла: {seller.name}.xlsx — "
                    f"сохранено {kept} строк"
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

        sales_gen.report_repeats()
        # Info-сводка по обработке файлов.
        file_lines = stats.results(
            "files_found", "files_not_found", "files_not_opened",
            "files_empty", "total_rows_sum", "total_kept_sum",
            "sellers_without_files",
        )
        if sellers:
            file_lines.insert(0, f"Продавцов в справочнике: {len(sellers)}")
        logger.lines(
            file_lines, Channel.INFO_LOG, indent=2,
            title="\nОбработка файлов продавцов:",
        )

        for key, channel in (
            ("own_kiz_count", Channel.INFO_LOG),
            ("invalid_rows_count", Channel.WARNING_FILE),
            ("unknown_owner_count", Channel.WARNING_FILE),
            ("sale_row_errors", Channel.WARNING_FILE),
            ("sellers_without_kiz", Channel.INFO_LOG),
        ):
            text = stats.result(key)
            if text:
                logger.line("\n" + text, channel)

        # ============================================================
        # Фаза 3. Фильтрация по брендам.
        # ============================================================
        seen_names: set = set()
        unique_brands: list = []
        for seller in sellers:
            for brand in seller.brands:
                if brand.name not in seen_names:
                    seen_names.add(brand.name)
                    unique_brands.append(brand)

        excluded_brands, removal_stats, brands_unknown = (
            KizUtils.filter_for_removal(
                ((kiz, item.brand) for kiz, item in KizUtils.iter_eligible(processing)),
                unique_brands, logger=logger,
            )
        )

        logger.fanout(
            "Сводка по фильтрации КИЗов",
            Channel.REPORT, separator=True,
        )
        total_in_files = removal_stats["total"]
        base_in_files = sum(
            self.kiz_validator.storage.get(kiz) is not None
            for kiz, _ in KizUtils.iter_eligible(processing)
        )
        for kiz in excluded_brands:
            processing[kiz].exclusion_reason = "бренд"
        del excluded_brands

        if reports_complete:
            for kiz in pending_sold.keys() - processing.keys():
                processing[kiz] = KizProcessingData(exclusion_reason="нет в BestMark")
        else:
            logger.warning(
                "Не все файлы BestMark прочитаны. Непроверенные КИЗы сохранены в очереди"
            )

        KizUtils.collect_processing_stats(
            processing, stats,
            reason_keys={
                "статус": "pending_status",
                "владелец": "pending_owner",
                "бренд": "pending_brand",
                "нет в BestMark": "pending_missing",
            },
            status_keys={"ВЫБЫЛ": "pending_withdrawn"},
            conflict_message="КИЗ {kiz} найден в разных файлах BestMark, оставлен в очереди",
            logger=logger,
        )
        withdrawn_sellers = {
            item.seller
            for _, item in KizUtils.iter_eligible(processing, statuses={"ВЫБЫЛ"})
        }
        logger.report(f"Допущено к проверке бренда: {total_in_files}")
        stats.update({"brand_total": total_in_files, "brand_base": base_in_files})
        stats.set_many(
            removal_stats, prefix="brand_",
            keys=("empty_brand", "unknown_brand", "unique_recognized", "saved", "deleted"),
        )
        common_keys = (
            "brand_base", "brand_empty_brand", "brand_unknown_brand", "brand_unique_recognized",
        )
        logger.lines(
            stats.results(*common_keys, ("brand_saved", 1), ("brand_deleted", 1), include_zero=True),
            Channel.REPORT,
        )
        logger.lines(
            stats.results("brand_total", *common_keys, "brand_saved", "brand_deleted"),
            Channel.INFO_LOG, indent=2,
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
                        info_text = (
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
                        info_text = (
                            "\nОбработка неизвестных брендов вернула "
                            "некорректный результат"
                        )
                    logger.info(info_text)

        def format_counts(counts, *, owners=False):
            """Формирует строки счётчиков с отдельным выводом пустого владельца."""
            keys = sorted(
                (key for key in counts if not owners or key != "(пусто)"),
                key=str.lower,
            )
            rows = LogComposer.pairs(
                counts, order=keys, template='"{key}": {value}',
            )
            if owners and counts.get("(пусто)"):
                rows.append(f"Без указания владельца: {counts['(пусто)']}")
            return rows

        for key, title, formatter in (
            ("status_counts_by_seller", "Удалено по статусам (по продавцам):",
             format_counts),
            ("owner_counts_by_seller", "Удалено по владельцам (не из списка продавцов):",
             partial(format_counts, owners=True)),
        ):
            groups = stats.get(key)
            if not groups:
                continue
            lines = LogComposer.grouped(
                groups,
                order=(s.name for s in sellers if groups.get(s.name)),
                group_format=lambda name: f"{name}:",
                items_format=formatter, group_indent=2, skip_empty=False,
            )
            logger.lines(lines, Channel.INFO_LOG, Channel.REPORT, title=title)

        # ============================================================
        # Фаза 4. Дубли.
        # ============================================================
        logger.fanout(
            "Проверка дублей КИЗов",
            Channel.STATUS, Channel.REPORT, separator=True,
        )
        SalesDuplicatesResolver.resolve(
            ctx.sales_dir, sales_gen,
            self._duplicate_keeper_resolver, logger, stats=stats,
        )

        # ============================================================
        # Фаза 5. Сводка «Созданы файлы продаж».
        # ============================================================
        created = sales_gen.get_stats(by_receiver=True)
        lines = []
        for seller in sellers:
            if not (senders := created.get(seller.name)):
                continue
            lines.append(f" Для {seller.name}:")
            lines.extend(
                f"    {name} - {seller.name} _ {seller.inn}: {count} КИЗов"
                for name, count in senders.items()
            )
        logger.lines(
            lines, Channel.INFO_LOG, title="\nДобавлено строк продаж в текущей сессии:",
        )

        # ============================================================
        # Фаза 5.1. XML-филлеры по готовым файлам продаж.
        # ============================================================
        logger.fanout(
            "Формирование XML по файлам продаж",
            Channel.STATUS, Channel.REPORT, separator=True,
        )

        try:
            SalesXmlGenerator.regenerate(
                ctx.sales_dir, sellers, signers, logger, stats=stats,
            )
        except Exception as e:
            logger.critical(
                f"Ошибка формирования XML: {e}",
                can_influence=False,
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
            work = working_files.get(seller.name)
            if work is None:
                stats.inc("sellers_skipped_no_file")
                continue
            file_path, has_rows = work
            price_map = all_prices.get(seller.name, {})
            prices_list = list(price_map.values())

            new_name = FilenameUtils.format_with_extension(
                f"ИТОГ {seller.name} {{date}}", ctx.date_str
            )
            new_path = ctx.work_folder / new_name

            if not has_rows:
                if seller.name not in withdrawn_sellers:
                    continue
                average_price = None
            else:
                logger.fanout(
                    f"Установка цен для файла {new_path.name}",
                    Channel.STATUS, Channel.REPORT,
                )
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
                    report_text = f" Пользователь ввёл цену: {average_price}"
                else:
                    average_price = decision.price
                    old_price = saved_prices.get(seller.name)
                    if old_price != average_price:
                        stats.bucket("average_changes")[seller.name] = (
                            old_price, average_price,
                        )
                    if prices_list:
                        report_text = (
                            f" Загружено {len(prices_list)} цен из отчёта, "
                            f"средняя: {average_price}"
                        )
                    elif saved_prices.get(seller.name):
                        report_text = f" Использую сохранённую цену: {average_price}"
                    else:
                        report_text = f" Использую случайную среднюю с другого продавца: {average_price}"
                logger.report(report_text)

            wb = WorkbookOpener.open(
                file_path, logger=logger,
                description="рабочая копия BestMark", read_only=False,
            )
            if wb is None:
                stats.inc("sellers_with_error")
                continue

            try:
                sheet = wb.active
                if has_rows:
                    logger.status(f"Подстановка цен по GTIN для {seller.name}")
                    stage2_stats = PriceFiller.fill_by_gtin_clusters(
                        sheet, price_map, logger=logger, stats=stats,
                    )
                    data = vars(stage2_stats)
                    stats.set_many(
                        data,
                        prefix="per_seller_",
                        subkey=seller.name,
                        keys=("filled_rows", "gtins_in_prices", "unique_gtins_filled"),
                    )
                    stats.inc_many(data, prefix="total_")

                    logger.status(f"Генерация цен по средней для {seller.name}")
                    stage3_count = PriceFiller.fill_by_average(
                        sheet, average_price, logger=logger,
                    )
                    stats.bucket("per_seller_stage3")[
                        seller.name
                    ] = stage3_count
                    stats.inc("total_stage3", stage3_count)

                recovery = ctx.work_folder / FilenameUtils.format_with_extension(
                    f"СбойРезолв_{seller.name}_{{date}}", ctx.date_str,
                )
                output = FbsFinalWriter.save(
                    wb, file_path, new_path, recovery, logger,
                    current_prices=current_prices.get(seller.name), stats=stats,
                )
                if output is None:
                    stats.inc("sellers_with_error")
                    logger.report(f"{seller.name}: запись отложена до обработки BestMark")
                    continue
                completed.add(seller.name)
                logger.report(f" Итоговый файл сохранён: {output.name}")
                if output != new_path:
                    logger.info(f"Восстановлен файл продавца: {output.name}")
                if has_rows:
                    saved_prices[seller.name] = average_price
                stats.inc("sellers_processed")

            except Exception as e:
                stats.inc("sellers_with_error")
                if new_path.is_file():
                    critical_text = (
                        f"Не удалось дополнить итоговый файл продавца {seller.name}. "
                        f"Причина: {e}\nСуществующий ИТОГ сохранён без изменений."
                    )
                    if pending_sold:
                        critical_text += " КИЗы продавца оставлены в очереди на запись."
                else:
                    critical_text = f"Ошибка обработки файла {new_path.name}: {e}"
                logger.critical(critical_text, can_influence=False)
            finally:
                try:
                    wb.close()
                except Exception:
                    pass

        if stats.get("merged_files"):
            logger.summary("Дополнение итоговых файлов:", stats.results(
                "merged_files", "merged_added", "merged_repeated", "merged_updated",
                include_zero=True,
            ), Channel.INFO_LOG)

        logger.lines(
            stats.results(
                "sellers_processed",
                "sellers_skipped_no_file", "sellers_skipped_no_requester",
                "sellers_skipped_cancelled", "sellers_with_error",
                "sellers_without_files",
            ),
            Channel.INFO_LOG, indent=2,
            title="\nОбработка продавцов:",
        )

        logger.lines(
            LogComposer.pairs(
                stats.get("average_changes", {}),
                value_format=lambda pair: (
                    f"{pair[0] if pair[0] is not None else '—'} → {pair[1]}"
                ),
            ),
            Channel.INFO_LOG, indent=2,
            title="\nИзменения средних цен:",
        )

        filled_rows = stats.bucket("per_seller_filled_rows")
        gtins = stats.bucket("per_seller_gtins_in_prices")
        unique = stats.bucket("per_seller_unique_gtins_filled")
        stage1 = stats.bucket("per_seller_stage1")
        stage3 = stats.bucket("per_seller_stage3")
        gtin_lines, price_lines = [], []
        for seller in sellers:
            name = seller.name
            filled = filled_rows.get(name, 0)
            total = gtins.get(name, 0)
            if filled or total:
                gtin_lines.append(
                    f"  {name}: {total} GTIN в ценах, "
                    f"{filled} строк / {unique.get(name, 0)} GTIN установлено"
                )
            first, last = stage1.get(name, 0), stage3.get(name, 0)
            calculated = first + filled + last
            if calculated:
                price_lines.append(
                    f"  {name}: {calculated} (отчёт {first} / GTIN {filled} / средняя {last})"
                )

        logger.lines(
            LogComposer.blocks(
                ["По продавцам:"] + gtin_lines if gtin_lines else None,
                stats.results(
                    templates=PriceFiller.gtin_templates(accumulated=True),
                    key_prefix="total_",
                ),
            ),
            Channel.INFO_LOG, indent=2, title="\nGTIN-заполнение:",
        )

        stages: dict[str, int] = {
            "Из отчёта": stats.get("total_stage1", 0),
            "По кластерам GTIN": stats.get("total_filled_rows", 0),
            "По средней": stats.get("total_stage3", 0),
        }
        total_all = sum(stages.values())
        stats["calculated_prices"] = total_all
        stage_lines = LogComposer.pairs(
            stages,
            value_format=lambda n: (
                f"{n} ({round(n * 100 / total_all) if total_all else 0}%)"
            ),
        )
        stage_lines.extend(stats.results("calculated_prices", include_zero=True))

        logger.lines(
            LogComposer.blocks(
                stage_lines,
                ["По продавцам:"] + price_lines if price_lines else None,
            ),
            Channel.INFO_LOG, indent=2, title="\nРассчитано цен:",
        )
        stats.setdefault("saved_total_rows", 0)
        logger.lines(
            stats.results(
                "saved_new_prices", "saved_updated_prices", "preserved_prices",
                "saved_total_rows", include_zero=("saved_total_rows",),
            ),
            Channel.INFO_LOG, indent=2, title="\nПодтверждённая запись цен:",
        )

        # ============================================================
        # Фаза 6.1. Отложенная запись в базу КИЗов.
        # ============================================================
        if pending_sold:
            approved_for_db = {
                kiz for kiz, _ in KizUtils.iter_eligible(processing, sellers=completed)
            }
            if approved_for_db:
                logger.status("Запись отложенных продаж в базу КИЗов")
            written = self.kiz_validator.merge_sales(pending_sold, approved_for_db)
            if written != len(approved_for_db):
                raise RuntimeError("Не все продажи подтверждены хранилищем. Буфер сохранён.")
            excluded = {
                kiz for kiz, item in processing.items()
                if item.exclusion_reason is not None and not item.conflict
            }
            remaining = buffer.retain(pending_sold, excluded, approved_for_db)
            stats.inc_many({
                "pending_approved": len(approved_for_db),
                "pending_written": written,
                "pending_remaining": remaining,
            })
            logger.lines(
                stats.results(
                    "pending_loaded", "pending_status", "pending_owner",
                    "pending_brand", "pending_withdrawn", "pending_missing",
                    "pending_approved", "pending_written", "pending_remaining",
                    include_zero=True,
                ),
                Channel.INFO_LOG, indent=2,
                title="Корректировка очереди записи КИЗов:",
            )
            if remaining:
                logger.warning(f"В очереди на повторную обработку BestMark осталось КИЗов: {remaining}")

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
