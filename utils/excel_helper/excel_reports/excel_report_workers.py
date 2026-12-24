"""Общие операции чтения табличных отчётов и сбора данных о продажах."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import NamedTuple, Optional

from models.models import Seller
from models.validation_result import ValidationResult
from utils.kiz_utils import KizOccurrences, KizUtils
from utils.text_utils import TextUtils
from utils.log_tools.log_composer import LogComposer
from utils.parsers import DateParser
from ..excel_adapters import XlsReader
from ..workbook_opener import WorkbookOpener
from ..workbook_reader import WorkbookReader


class HeadersTableReader:
    """База для читателей Excel-таблиц с поиском заголовков.

    Роль:
        Общий каркас: открыть файл, найти строку заголовков,
        проитерировать, построить items через _build_item.
        Наследник задаёт _HEADER_VARIANTS, _REQUIRED_COLUMNS
        и _build_item.

    Атрибуты класса:
        _HEADER_VARIANTS — {поле: [варианты заголовков]}.
        _REQUIRED_COLUMNS — обязательные поля. Отсутствие → [].
        _OPEN_DESCRIPTION — описание для WorkbookOpener.
    """

    _HEADER_VARIANTS: dict = {}
    _REQUIRED_COLUMNS: tuple = ("name",)
    _OPEN_DESCRIPTION: str = "файл"

    @classmethod
    def read(cls, file_path, brands_set, logger) -> list:
        """Читает items из файла.

        Вход:
            file_path — путь к файлу.
            brands_set — set[str] ключей брендов или None.
            logger — LoggerV2 или None.

        Выход:
            list items. Пустой список при ошибке.
        """
        file_path = Path(file_path)
        brands_set = brands_set or set()
        items: list = []

        if logger is not None:
            logger.report(f"Загрузка из {file_path.name}")

        wb = WorkbookOpener.open(
            file_path, logger=logger,
            description=cls._OPEN_DESCRIPTION, read_only=True,
        )
        if wb is None:
            return []
        try:
            ws = wb if isinstance(wb, XlsReader) else wb.active
            header_row, columns = WorkbookReader.find_header_row_and_columns(
                ws, cls._HEADER_VARIANTS,
                required_fields=("name",),
                early_exit_pairs=(("name", "shk"), ("name", "count")),
            )
            if header_row is None or columns is None:
                if logger is not None:
                    logger.warning("Не удалось найти заголовки таблицы.")
                return []

            if logger is not None:
                logger.report(f"Заголовки найдены в строке {header_row}")
                cls._log_columns(columns, logger)

            for field in cls._REQUIRED_COLUMNS:
                if columns.get(field) is None:
                    if logger is not None:
                        logger.warning(
                            f"Не найдено обязательное поле '{field}'."
                        )
                    return []

            for row in ws.iter_rows(min_row=header_row + 1,
                                     values_only=True):
                if cls._should_skip_row(row, columns):
                    continue
                item = cls._build_item(row, columns, brands_set)
                if item is not None:
                    items.append(item)
        finally:
            try:
                wb.close()
            except Exception:
                pass

        if logger is not None:
            logger.report(f"Загружено: {len(items)}")
            if items:
                logger.report("Первые 5:")
                for i, item in enumerate(items[:5]):
                    logger.report(
                        f"  {i + 1}. {cls._format_item_for_log(item)}"
                    )
        return items

    # ---------- Точки переопределения ----------

    @classmethod
    def _should_skip_row(cls, row, columns) -> bool:
        """Пропустить ли строку. По умолчанию — False."""
        return False

    @classmethod
    def _build_item(cls, row, columns, brands_set):
        """Построить item из строки. Обязательно переопределить."""
        raise NotImplementedError

    @classmethod
    def _log_columns(cls, columns, logger) -> None:
        """Залогировать распознанные столбцы. Можно переопределить."""
        if logger is not None:
            logger.report(f"Столбцы: {columns}")

    @classmethod
    def _format_item_for_log(cls, item) -> str:
        """Формат элемента для лога «Первые 5». Можно переопределить."""
        return str(item)


class MpSourceRow(NamedTuple):
    """Исходный КИЗ, календарная дата продажи и цена, если они известны."""

    raw_kiz: str
    sale_date: date | None = None
    price: float | None = None


@dataclass
class MpReportData:
    """Агрегированный результат разбора одного отчёта МП.

    Роль:
        Возвращается BaseMpReportReader.read. Содержит и счётчики,
        и полезные данные (цены, полные КИЗы) для мержа в
        общесервисные структуры.

    Поля:
        seller — продавец, определённый по имени файла.
        added — сколько КИЗов прошло валидацию (result == ADDED).
        prices — dict {storage_kiz: int_price} для добавленных КИЗов.
        full_by_storage — соответствие короткого КИЗа полному для TXT.
        skipped_dup — сколько вхождений отброшено как дубликаты.
        skipped_no_return — КИЗы, проданные без возврата.
        skipped_date_before_return — дата продажи не позже возврата.
        total_unique — всего уникальных storage_kiz в отчёте.
        skipped_by_type — dict {operation_type: count}.
        kiz_dates — {storage_kiz: sale_date_str} — дата продажи КИЗа,
                    нормализованная к "%d.%m.%Y". None, если исходную
                    дату не удалось распарсить. Fallback (сегодняшняя
                    дата) НЕ применяется — значение либо дата, либо None.
        sold_records — {storage_kiz: "DD-MM-YYYY"} — дата продажи,
                       которую нужно записать в used_kiz.json после
                       ИТОГ. Ключ — полный КИЗ, как в full_kizs.
        skipped_details — список отсеянных «продано ранее»:
                          [{"kiz": full_kiz,
                            "existing_sold": ..., "existing_return": ...,
                            "sale_date": ...}].
    """
    seller: Seller
    added: int
    prices: dict
    full_by_storage: dict[str, str]
    skipped_dup: int
    skipped_no_return: int
    skipped_date_before_return: int
    total_unique: int
    skipped_by_type: dict
    kiz_dates: dict
    sold_records: dict
    skipped_details: list

@dataclass
class MpReadResult:
    """Результат чтения отчёта WB, Ozon или склада.

    Поля:
        data — MpReportData при успехе, иначе None.
        reason — None и data is not None — успех.
                 Непустой и data is None — файл пропущен.
    """
    data: Optional[MpReportData]
    reason: Optional[str]


class BaseMpReportReader:
    """Общий цикл чтения отчётов, очистки КИЗов и проверки продаж."""

    ALWAYS_ADD = False
    SPLIT_GLUED = False
    REPORT_INVALID = False

    @classmethod
    def read(cls, report_path, sellers, kiz_validator, logger, *, stats, counters=None):
        """Читает один файл с временными и накопительными счётчиками Stats."""
        seller = cls._find_seller(report_path, sellers, logger)
        if seller is None:
            return MpReadResult(None, "продавец не найден")
        wb = cls._open_workbook(report_path, logger)
        if wb is None:
            return MpReadResult(None, "файл не открылся")
        try:
            if not cls._has_required_sheets(wb, logger):
                return MpReadResult(None, "нет обязательного листа")
            skipped = {}
            occurrences = cls._load_occurrences(
                wb, skipped, logger, stats, counters, report_path,
            )
            data = cls._validate_occurrences(
                occurrences, kiz_validator, logger, seller, skipped,
            )
            return MpReadResult(data, None)
        finally:
            wb.close()

    @classmethod
    def _find_seller(cls, report_path, sellers, logger):
        """Ищет продавца по sanitized-имени в уже переименованном файле.

        Роль:
            Файл уже переименован сервисом подготовки (Отчёт_WB_Имя Фамилия_Дата).
            Ищем по sanitize_filename(seller.name), так как исходные keys
            (например, "ИП Иванов И.И.") не совпадают с новым именем,
            а ключи других продавцов могут случайно содержать имя файла.
        """
        report_path = Path(report_path)
        stem = report_path.stem

        found = []
        for s in sellers:
            safe_name = TextUtils.sanitize_filename(s.name)
            if safe_name and safe_name in stem:
                found.append((len(safe_name), s))

        if not found:
            logger.report("  Не удалось определить продавца – пропущен")
            return None

        # Сортируем по длине имени, чтобы "Иван Иванов" имел приоритет над "Иван"
        found.sort(key=lambda x: x[0], reverse=True)

        # Если топовые совпадения имеют одинаковую длину — неоднозначность
        if len(found) > 1 and found[0][0] == found[1][0]:
            logger.report(
                f"  Найдено несколько продавцов ({len(found)}), "
                f"требуется уточнение – пропущен"
            )
            return None

        seller = found[0][1]
        logger.report(f"  Продавец определён: {seller.name}")
        return seller

    @classmethod
    def _open_workbook(cls, report_path, logger):
        """Открывает workbook через WorkbookOpener."""
        report_path = Path(report_path)
        logger.report(f"Обработка отчёта: {report_path.name}")
        return WorkbookOpener.open(
            report_path, logger=logger, read_only=True,
            description=cls._DESCRIPTION,
        )

    @classmethod
    def _has_required_sheets(cls, wb, logger) -> bool:
        """Проверяет наличие обязательных листов."""
        for name in cls._REQUIRED_SHEETS:
            if name not in wb.sheetnames:
                logger.report(f"  Лист '{name}' отсутствует – пропущен")
                return False
        return True


    @classmethod
    def _iter_source(cls, wb, skipped, logger):
        """Выдаёт MpSourceRow по правилам конкретного источника."""
        raise NotImplementedError

    @classmethod
    def _load_occurrences(cls, wb, skipped, logger, stats, counters, path):
        """Очищает каждую ячейку один раз и группирует связанные пары КИЗов."""
        labels = {
            "processed": ["успешно"],
            "dropped_short": ["отброшено коротких"],
            "dropped_no_01": ["без '01'"],
            "dropped_mask": ["отброшено по маске"],
            "transliterated": ["транслитерировано"],
        }
        prefix, keys = stats.prepare_keys(cls.__name__, labels, counters)

        def count(name, delta):
            """Учитывает событие очистки в связанных счётчиках."""
            stats.inc(keys[name], delta)

        occurrences = KizOccurrences()
        try:
            for row in cls._iter_source(wb, skipped, logger):
                found = False
                for short, full in KizUtils.clean_kiz_pairs(
                    row.raw_kiz, logger=logger, split_glued=cls.SPLIT_GLUED,
                    on_count=count,
                ):
                    found = True
                    occurrences.add(short, full, row.sale_date, row.price)
                if not found and cls.REPORT_INVALID:
                    logger.report(
                        f"    Некорректный КИЗ (очистка не дала "
                        f"результатов): {str(row.raw_kiz)[:50]}..."
                    )
            logger.lines(
                stats.results(
                    prefix=prefix, include_zero=(keys["processed"][0],), separator=" ",
                ),
                logger.channels.INFO_LOG, indent=4, title=f"\n{Path(path).name}:",
            )
            return occurrences
        finally:
            stats.drop_prefix(prefix)

    @classmethod
    def _validate_occurrences(cls, occurrences, kiz_validator, logger, seller, skipped):
        """Проверяет по одному выбранному вхождению без записи в БД."""
        full_by_storage, prices, kiz_dates, sold_records = {}, {}, {}, {}
        skipped_details = []
        skipped_dup = skipped_no_return = skipped_date_before_return = 0
        today = date.today()
        for short in occurrences:
            chosen = occurrences.pick_latest(short)
            skipped_dup += chosen.skipped_dup_count
            day = chosen.sale_date
            sale = None if cls.ALWAYS_ADD else (day or today).strftime("%d-%m-%Y")
            evaluation = kiz_validator.evaluate_for_sale(short, sale)
            match evaluation.result:
                case ValidationResult.ADDED:
                    full_by_storage[short] = chosen.full_kiz
                    if chosen.price is not None:
                        prices[short] = int(chosen.price)
                    kiz_dates[short] = day.strftime("%d.%m.%Y") if day else None
                    if evaluation.sold_date is not None:
                        sold_records[short] = evaluation.sold_date
                    continue
                case ValidationResult.SKIPPED_NO_RETURN:
                    skipped_no_return += 1
                case ValidationResult.SKIPPED_DATE_BEFORE_RETURN:
                    skipped_date_before_return += 1
            skipped_details.append({
                "kiz": short,
                "existing_sold": evaluation.existing_sold,
                "existing_return": evaluation.existing_return,
                "sale_date": evaluation.sale_date,
            })

        cls._log_skipped(
            logger, skipped_dup, skipped_no_return, skipped_date_before_return,
            len(occurrences), len(full_by_storage), seller,
        )
        return MpReportData(
            seller=seller, added=len(full_by_storage), prices=prices,
            full_by_storage=full_by_storage, skipped_dup=skipped_dup,
            skipped_no_return=skipped_no_return,
            skipped_date_before_return=skipped_date_before_return,
            total_unique=len(occurrences), skipped_by_type=skipped,
            kiz_dates=kiz_dates, sold_records=sold_records,
            skipped_details=skipped_details,
        )

    @classmethod
    def _log_skipped(cls, logger, skipped_dup, skipped_no_return,
                     skipped_date_before_return, total_unique,
                     added, seller) -> None:
        """Логирует пропущенные КИЗы и добавленные."""
        logger.lines(
            [
                "  Пропущено КИЗов:",
                f"    нет в одном экземпляре (дубликаты в отчёте): {skipped_dup}",
                f"    уже проданы без возврата: {skipped_no_return}",
                f"    дата продажи не позже даты возврата: {skipped_date_before_return}",
                f"    Итого уникальных КИЗов в отчёте: {total_unique}",
                f"  Добавлено {added} записей для продавца '{seller.name}'",
            ],
            logger.channels.REPORT,
        )

    @staticmethod
    def report_skipped_types(logger, skipped, *, title: str) -> None:
        """Публикует ненулевые причины пропуска строк в порядке названий."""
        if logger is not None:
            logger.lines(
                LogComposer.pairs(
                    skipped, order=sorted(skipped, key=str.lower),
                    template="'{key}': {value}", skip_empty=True,
                ),
                logger.channels.REPORT, title=title, indent=4,
            )

    @staticmethod
    def summary_templates() -> dict[str, str]:
        """Возвращает шаблоны общих показателей одного отчёта."""
        return {
            "total_unique": "Всего уникальных: {total_unique}",
            "added": "Добавлено: {added}",
            "skipped_no_return": "Уже проданы без возврата: {skipped_no_return}",
            "skipped_date_before_return": (
                "Дата продажи не позже даты возврата: {skipped_date_before_return}"
            ),
            "skipped_dup": "Дубликаты в отчёте: {skipped_dup}",
        }

    @staticmethod
    def create_result(seller_names=()) -> dict:
        """Создаёт независимые коллекции для одного прохода по всем источникам.

        Для указанных продавцов заранее создаёт разделы КИЗов и цен,
        в том числе для продавцов без отчётов.
        """
        kiz_by_seller, prices_by_seller = {}, {}
        for name in seller_names:
            kiz_by_seller[name] = {}
            prices_by_seller[name] = {}
        return {
            "kiz_by_seller": kiz_by_seller,
            "prices_by_seller": prices_by_seller,
            "kiz_owners": {},
            "sold_records_by_seller": {},
            "skipped_details_by_seller": {},
            "missed_files": [],
        }

    @staticmethod
    def merge_full(target, incoming):
        """Оставляет длинное представление каждого КИЗа данного продавца для TXT."""
        for short, full in incoming.items():
            if len(full) > len(target.get(short, "")):
                target[short] = full

    @classmethod
    def collect(cls, result, data, source, *, warehouse_day=None) -> None:
        """Добавляет отчёт в общий результат create_result() по короткому КИЗу.

        Сохраняет первую дату продажи, последнюю доступную цену и все
        вхождения для последующего разрешения конфликтов продавцов.
        """
        seller = data.seller.name
        result["skipped_details_by_seller"].setdefault(seller, []).extend(data.skipped_details)
        cls.merge_full(result["kiz_by_seller"].setdefault(seller, {}), data.full_by_storage)
        if data.prices:
            result["prices_by_seller"].setdefault(seller, {}).update(data.prices)
        records = result["sold_records_by_seller"].setdefault(seller, {})
        for short, sold_date in data.sold_records.items():
            records.setdefault(short, sold_date)
        for short in data.full_by_storage:
            day = warehouse_day or data.kiz_dates.get(short)
            result["kiz_owners"].setdefault(short, []).append((seller, day, source))

    @classmethod
    def summary(cls, filename, data, stats):
        """Формирует сводку из показателей конкретного типа отчёта."""
        values = {
            "total_unique": data.total_unique,
            "added": data.added,
            "skipped_no_return": data.skipped_no_return,
            "skipped_date_before_return": data.skipped_date_before_return,
            "skipped_dup": data.skipped_dup,
            "prices": len(data.prices),
        }
        rows = stats.results(
            data=values, templates=cls.summary_templates(),
            include_zero=("total_unique", "added"),
        )
        return "\n".join([
            f"Файл: {filename}", f"  Продавец: {data.seller.name}",
            *(f"  {row}" for row in rows),
        ])

    @staticmethod
    def pick_winner(owners, order):
        """Выбирает запись продавца по складу, дню продажи, источнику и порядку."""
        def priority(owner):
            """Для склада учитывается только порядок продавцов."""
            name, value, source = owner
            rank = -order.get(name, len(order))
            if source == 0:
                return True, date.min, 0, rank
            parsed = DateParser.parse_any(value, DateParser.KIZ_FORMATS)
            return False, parsed.date() if parsed else date.min, -source, rank

        return max(owners, key=priority, default=None)
