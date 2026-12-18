"""
Доменные утилиты обработки файла для УПД.

Содержит UpdXmlFileUtils:
    HEADER_VARIANTS — известные заголовки УПД.
    normalize_header — нормализация заголовка.
    map_headers — сопоставление заголовков с полями.
    clean_kizs — очистка КИЗов.
    resolve_article — артикул из файла, КИЗа или ручного ввода.
    resolve_vat — нормализация ставки НДС.
    build_items — группировка строк в позиции.
    build_result — итоговый FileProcessResult.

Роль в программе:
    Сервис обработки файла вызывает утилиты и не занимается
    разбором заголовков, КИЗов и агрегацией.
"""

import re
from decimal import Decimal
from typing import Optional

from models.upd_xml_file_models import FileProcessItem, FileProcessResult
from utils.kiz_utils import KizUtils
from utils.parsers import NumberParser
from utils.price_utils import PriceFallback
from utils.text_utils import TextUtils

class UpdXmlFileUtils:
    """Утилиты обработки файла для УПД."""

    NAME = "name"
    ARTICLE = "article"
    KIZ = "kiz"
    VAT = "vat"
    PRICE = "price"
    COUNT = "count"

    ARTICLE_SOURCE_FILE = "file"
    ARTICLE_SOURCE_KIZ = "kiz"
    ARTICLE_SOURCE_MANUAL = "manual"
    ARTICLE_SOURCE_NONE = "none"

    ARTICLE_MODE_COLUMN = "column"
    ARTICLE_MODE_GTIN = "gtin"
    ARTICLE_MODE_MANUAL = "manual"
    ARTICLE_MODE_MIXED = "mixed"
    ARTICLE_MODE_NONE = "none"

    KIZ_YES = "yes"
    KIZ_NO = "no"
    KIZ_MIXED = "mixed"

    ALLOWED_VAT_RATES = (5, 7, 10, 20, 22)

    HEADER_VARIANTS = {
        NAME: (
            "наименование",
            "название",
            "наим",
            "назв",
            "наим.",
            "назв.",
        ),
        ARTICLE: (
            "артикул",
            "шк",
            "gtin",
            "гтин",
        ),
        KIZ: (
            "киз",
            "киз.",
        ),
        VAT: (
            "ндс",
            "ндс.",
        ),
        PRICE: (
            "цена",
            "цена руб",
            "цена, руб",
            "цена за ед",
            "цена за единицу",
        ),
        COUNT: (
            "количество",
            "кол",
            "кол.",
            "кол-во",
        ),
    }

    # ---------- Заголовки ----------

    @staticmethod
    def normalize_header(value) -> str:
        """Нормализует заголовок для сравнения.

        Вход:
            value — текст ячейки заголовка.

        Выход:
            Нижний регистр, без пунктуации, пробелы схлопнуты.
        """
        text = str(value or "").strip().lower()
        text = re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)
        return " ".join(text.split())

    @classmethod
    def _normalized_variants(cls) -> dict:
        """Возвращает {нормализованный заголовок: поле}."""
        mapping = {}
        for field, variants in cls.HEADER_VARIANTS.items():
            for variant in variants:
                key = cls.normalize_header(variant)
                if key and key not in mapping:
                    mapping[key] = field
        return mapping

    @classmethod
    def map_headers(cls, header_cells: dict) -> tuple:
        """Сопоставляет заголовки с полями УПД.

        Вход:
            header_cells — dict {0-based индекс: текст заголовка}.

        Выход:
            (columns, unknown):
                columns — dict {поле: 0-based индекс}.
                unknown — list[(индекс, текст)] для неизвестных.
        """
        variants = cls._normalized_variants()
        columns = {}
        unknown = []
        for col_index, text in header_cells.items():
            key = cls.normalize_header(text)
            field = variants.get(key)
            if field is None:
                unknown.append((col_index, str(text).strip()))
            elif field not in columns:
                columns[field] = col_index
        return columns, unknown

    # ---------- Ячейки ----------

    @staticmethod
    def get_cell(row, columns: dict, field: str):
        """Возвращает значение ячейки по полю."""
        index = columns.get(field)
        if index is None or row is None or len(row) <= index:
            return None
        return row[index]

    @classmethod
    def collect_unique_names(cls, rows, columns: dict) -> list:
        """Возвращает уникальные наименования в порядке появления."""
        names = []
        seen = set()
        for row in rows:
            raw_name = cls.get_cell(row, columns, cls.NAME)
            name = str(raw_name).strip() if raw_name is not None else ""
            if not name:
                continue
            key = TextUtils.normalize(name)
            if key not in seen:
                seen.add(key)
                names.append(name)
        return names

    # ---------- КИЗы ----------

    @classmethod
    def clean_kizs(cls, raw_value) -> list:
        """Очищает КИЗы из ячейки.

        Вход:
            raw_value — строка, список или None.

        Выход:
            list[str] валидных 31-символьных КИЗов.

        Роль:
            Вся очистка, включая слипшиеся КИЗы, выполняется
            через KizUtils.clean_kiz_for_storage.
        """
        if raw_value is None:
            return []
        if isinstance(raw_value, (list, tuple)):
            result = []
            for part in raw_value:
                result.extend(cls.clean_kizs(part))
            return result
        return KizUtils.clean_kiz_for_storage(
            str(raw_value), logger=None,
        )

    @staticmethod
    def extract_gtin_no_leading_zeros(kiz: str) -> str:
        """Извлекает GTIN из КИЗа и убирает ведущие нули."""
        gtin = KizUtils.extract_gtin(kiz)
        if not gtin:
            return ""
        if gtin.isdigit():
            return str(int(gtin))
        return gtin.lstrip("0")

    # ---------- Артикул ----------

    @classmethod
    def resolve_article(cls, group_rows, columns: dict,
                        kizs: list,
                        manual_article: Optional[str] = None) -> tuple:
        """Определяет артикул, GTIN и источник.

        Выход:
            (article, gtin, source).

        article — артикул продавца. Если он не найден,
                  подставляется GTIN без ведущих нулей.
        gtin — код товара с ведущими нулями.
        """
        article = ""
        source = cls.ARTICLE_SOURCE_NONE

        for row in group_rows:
            raw_article = cls.get_cell(row, columns, cls.ARTICLE)
            value = (
                str(raw_article).strip()
                if raw_article is not None else ""
            )
            if value:
                article = value
                source = cls.ARTICLE_SOURCE_FILE
                break

        if not article and manual_article:
            article = str(manual_article).strip()
            source = cls.ARTICLE_SOURCE_MANUAL

        gtin = ""
        article_from_kiz = ""
        for kiz in kizs:
            current_gtin = KizUtils.extract_gtin(kiz) or ""
            if current_gtin:
                gtin = current_gtin
                article_from_kiz = cls.extract_gtin_no_leading_zeros(kiz)
                break

        if not article and article_from_kiz:
            article = article_from_kiz
            source = cls.ARTICLE_SOURCE_KIZ

        return article, gtin, source

    # ---------- НДС ----------

    @classmethod
    def resolve_vat(cls, raw_value,
                    default_vat: Optional[int] = None) -> tuple:
        """Нормализует НДС из ячейки.

        Вход:
            raw_value — значение ячейки: 5, "5", "5%", 0.05,
                        "Без НДС" и т.п.
            default_vat — ставка по умолчанию.

        Выход:
            (vat_rate, is_valid).

        Роль:
            Поддерживает Excel-проценты: 0.05 → 5, 0.20 → 20.
            Если в строке есть «%», значение не умножается.
            0 и 0.0 трактуются как «Без НДС».
            Некорректное значение → (None, False).
        """
        if raw_value is None:
            return default_vat, True

        text = str(raw_value).strip().lower()
        if not text:
            return default_vat, True

        if "без" in text and "ндс" in text:
            return None, True

        has_percent = "%" in text
        cleaned = (
            text.replace("%", "")
            .replace("ндс", "")
            .replace("\xa0", "")
            .replace(" ", "")
            .replace(",", ".")
            .strip()
        )
        value = NumberParser.to_decimal(cleaned)
        if value is None:
            return None, False

        if value == 0:
            return None, True

        if not has_percent and Decimal("0") < value < Decimal("1"):
            value = value * Decimal("100")

        if value != value.to_integral_value():
            return None, False

        rate = int(value)
        if rate in cls.ALLOWED_VAT_RATES:
            return rate, True
        return None, False

    # ---------- Цена ----------

    @staticmethod
    def is_price_missing(raw_value) -> bool:
        """True, если значение цены нечисловое."""
        return not NumberParser.is_numeric(raw_value)

    @staticmethod
    def to_decimal(value) -> Optional[Decimal]:
        """Приводит значение к Decimal или None.

        Роль:
            Делегирует в NumberParser.to_decimal, чтобы не
            дублировать разбор разделителей.
        """
        return NumberParser.to_decimal(value)

    @classmethod
    def resolve_group_price(cls, group_rows, columns: dict,
                            manual_price=None,
                            use_price_fallback: bool = True,
                            item_name: str = "",
                            logger=None) -> Decimal:
        """Определяет цену группы.

        Пустая ручная цена и 0 означают «не задано»:
        сначала читается цена из файла, затем fallback.
        Нечисловая или отрицательная ручная цена — ValueError.
        """
        if logger is not None:
            logger.debug(
                "UpdXmlFileUtils.resolve_group_price: вход "
                f"item={item_name!r}, "
                f"manual_price={manual_price!r}, "
                f"use_price_fallback={use_price_fallback}"
            )

        if manual_price is not None:
            manual_text = str(manual_price).strip()
            if manual_text:
                manual_value = cls.to_decimal(manual_text)
                if manual_value is None:
                    raise ValueError(
                        "Некорректная ручная цена для "
                        f"«{item_name}»: {manual_price!r}"
                    )
                if manual_value < 0:
                    raise ValueError(
                        "Ручная цена не может быть отрицательной "
                        f"для «{item_name}»: {manual_price!r}"
                    )
                if manual_value > 0:
                    if logger is not None:
                        logger.debug(
                            "UpdXmlFileUtils.resolve_group_price: "
                            f"принята ручная цена {manual_value} "
                            f"для «{item_name}»"
                        )
                    return manual_value
                if logger is not None:
                    logger.debug(
                        "UpdXmlFileUtils.resolve_group_price: "
                        f"ручная цена 0 для «{item_name}», "
                        "читаю цену из файла"
                    )
            elif logger is not None:
                logger.debug(
                    "UpdXmlFileUtils.resolve_group_price: "
                    f"пустая ручная цена для «{item_name}», "
                    "читаю цену из файла"
                )

        for row in group_rows:
            value = cls.to_decimal(
                cls.get_cell(row, columns, cls.PRICE)
            )
            if value is not None and value > 0:
                if logger is not None:
                    logger.debug(
                        "UpdXmlFileUtils.resolve_group_price: "
                        f"цена из файла {value} "
                        f"для «{item_name}»"
                    )
                return value

        if use_price_fallback:
            fallback = Decimal(PriceFallback.resolve(None))
            if logger is not None:
                logger.debug(
                    "UpdXmlFileUtils.resolve_group_price: "
                    f"fallback {fallback} для «{item_name}»"
                )
            return fallback

        if logger is not None:
            logger.debug(
                "UpdXmlFileUtils.resolve_group_price: "
                f"цена не найдена, fallback отключён, 0 "
                f"для «{item_name}»"
            )
        return Decimal("0")

    # ---------- Количество ----------

    @classmethod
    def resolve_group_quantity(cls, group_rows, columns: dict,
                               kizs: list) -> Decimal:
        """Определяет количество группы.

        Правила:
            - есть числовые значения колонки «Количество» — сумма;
            - иначе есть КИЗы — количество уникальных КИЗов;
            - иначе — количество строк группы.
        """
        count_values = []
        for row in group_rows:
            value = cls.to_decimal(
                cls.get_cell(row, columns, cls.COUNT)
            )
            if value is not None:
                count_values.append(value)

        if count_values:
            return sum(count_values, Decimal("0"))
        if kizs:
            return Decimal(len(kizs))
        return Decimal(len(group_rows))

    # ---------- Сборка ----------

    @classmethod
    def build_items(cls, rows, columns: dict,
                    vat_rate: Optional[int] = None,
                    manual_articles: Optional[dict] = None,
                    manual_prices: Optional[dict] = None,
                    use_price_fallback: bool = True,
                    logger=None) -> list:
        """Собирает позиции из строк файла.

        Вход:
            rows — строки данных.
            columns — dict {поле: 0-based индекс}.
            vat_rate — ставка НДС для всех позиций.
            manual_articles — {нормализованное имя: артикул}.
            manual_prices — {нормализованное имя: цена}.
            use_price_fallback — подставлять ли резервную цену.

        Выход:
            list[FileProcessItem].
        """
        manual_articles = manual_articles or {}
        manual_prices = manual_prices or {}

        if logger is not None:
            logger.debug(
                "UpdXmlFileUtils.build_items: вход "
                f"rows={len(rows)}, "
                f"columns={sorted(columns)}, "
                f"manual_articles={len(manual_articles)}, "
                f"manual_prices={len(manual_prices)}, "
                f"use_price_fallback={use_price_fallback}"
            )

        groups = {}
        order = []
        for row in rows:
            raw_name = cls.get_cell(row, columns, cls.NAME)
            name = str(raw_name).strip() if raw_name is not None else ""
            if not name:
                continue
            key = TextUtils.normalize(name)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(row)

        items = []
        for key in order:
            group_rows = groups[key]
            raw_name = cls.get_cell(
                group_rows[0], columns, cls.NAME,
            )
            name = str(raw_name).strip()

            if logger is not None:
                logger.debug(
                    "UpdXmlFileUtils.build_items: группа "
                    f"name={name!r}, "
                    f"rows={len(group_rows)}"
                )

            kizs = []
            seen_kizs = set()
            for row in group_rows:
                raw_kiz = cls.get_cell(row, columns, cls.KIZ)
                for kiz in cls.clean_kizs(raw_kiz):
                    if kiz not in seen_kizs:
                        seen_kizs.add(kiz)
                        kizs.append(kiz)

            article, gtin, source = cls.resolve_article(
                group_rows=group_rows,
                columns=columns,
                kizs=kizs,
                manual_article=manual_articles.get(key),
            )
            quantity = cls.resolve_group_quantity(
                group_rows=group_rows,
                columns=columns,
                kizs=kizs,
            )
            price = cls.resolve_group_price(
                group_rows=group_rows,
                columns=columns,
                manual_price=manual_prices.get(key),
                use_price_fallback=use_price_fallback,
                item_name=name,
                logger=logger,
            )

            items.append(FileProcessItem(
                name=name,
                article=article,
                gtin=gtin,
                kizs=kizs,
                quantity=quantity,
                price=price,
                vat_rate=vat_rate,
                article_source=source,
            ))

        if logger is not None:
            logger.debug(
                "UpdXmlFileUtils.build_items: выход "
                f"items={len(items)}"
            )
        return items

    @classmethod
    def resolve_article_mode(cls, items: list) -> str:
        """Определяет режим артикулов для UI."""
        sources = {item.article_source for item in items}
        if not sources:
            return cls.ARTICLE_MODE_NONE
        if sources == {cls.ARTICLE_SOURCE_FILE}:
            return cls.ARTICLE_MODE_COLUMN
        if sources == {cls.ARTICLE_SOURCE_KIZ}:
            return cls.ARTICLE_MODE_GTIN
        if sources == {cls.ARTICLE_SOURCE_MANUAL}:
            return cls.ARTICLE_MODE_MANUAL
        if sources == {cls.ARTICLE_SOURCE_NONE}:
            return cls.ARTICLE_MODE_NONE
        return cls.ARTICLE_MODE_MIXED

    @classmethod
    def resolve_kiz_status(cls, items: list) -> str:
        """Определяет статус КИЗов для UI."""
        if not items:
            return cls.KIZ_NO
        with_kiz = sum(1 for item in items if item.kizs)
        if with_kiz == len(items):
            return cls.KIZ_YES
        if with_kiz == 0:
            return cls.KIZ_NO
        return cls.KIZ_MIXED

    @classmethod
    def build_result(cls, items: list,
                     vat_rate: Optional[int] = None,
                     source_file: str = "") -> FileProcessResult:
        """Собирает итоговый результат обработки файла."""
        total_quantity = sum(
            (item.quantity for item in items), Decimal("0"),
        )
        total_price = sum(
            (item.price * item.quantity for item in items),
            Decimal("0"),
        )
        unique_names = len({
            TextUtils.normalize(item.name) for item in items
        })
        return FileProcessResult(
            items=items,
            article_mode=cls.resolve_article_mode(items),
            unique_names=unique_names,
            kiz_status=cls.resolve_kiz_status(items),
            vat_rate=vat_rate,
            total_quantity=total_quantity,
            total_price=total_price,
            source_file=source_file,
        )

    @classmethod
    def collect_item_errors(cls, items: list) -> list:
        """Возвращает ошибки по позициям.

        Вход:
            items — list[FileProcessItem].

        Выход:
            list[str] с описанием ошибок.

        Роль:
            Проверяет обязательные поля и отрицательные значения.
            Нулевая цена не ошибка: она означает «не задано»
            и заменяется fallback до сохранения.
        """
        errors = []
        for index, item in enumerate(items, start=1):
            name = str(item.name or "").strip()
            article = str(item.article or "").strip()
            if not article:
                errors.append(
                    f"Позиция {index}: не заполнен артикул"
                )
            if not name:
                errors.append(
                    f"Позиция {index}: не заполнено наименование"
                )
            price = cls.to_decimal(item.price)
            if price is not None and price < 0:
                errors.append(
                    f"Позиция {index}: отрицательная цена"
                )
            quantity = cls.to_decimal(item.quantity)
            if quantity is not None and quantity < 0:
                errors.append(
                    f"Позиция {index}: отрицательное количество"
                )
        return errors

    @classmethod
    def build_summary(cls, items: list) -> dict:
        """Собирает сводку по позициям для окна обработки.

        Вход:
            items — list[FileProcessItem].

        Выход:
            dict:
                positions — количество позиций;
                unique_names — количество уникальных наименований;
                kizs — общее количество КИЗов;
                quantity — суммарное количество;
                sum — суммарная стоимость;
                errors — список ошибок.
        """
        names = {
            TextUtils.normalize(item.name)
            for item in items
            if str(item.name or "").strip()
        }
        total_quantity = Decimal("0")
        total_sum = Decimal("0")
        total_kizs = 0

        for item in items:
            quantity = cls.to_decimal(item.quantity)
            if quantity is None:
                quantity = Decimal("0")
            price = cls.to_decimal(item.price)
            if price is None or price < 0:
                price = Decimal("0")
            total_quantity += quantity
            total_sum += price * quantity
            total_kizs += len(item.kizs or [])

        return {
            "positions": len(items),
            "unique_names": len(names),
            "kizs": total_kizs,
            "quantity": total_quantity,
            "sum": total_sum,
            "errors": cls.collect_item_errors(items),
        }