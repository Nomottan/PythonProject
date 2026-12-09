"""
Резолверы артикула и документа-основания.

Содержит:
    ArticleResolver — выбор артикула/GTIN:
                      из файла, из КИЗа, вручную, объединение.
    BasisResolver   — выбор документа-основания:
                      из файла, вручную, без основания, объединение.

Роль в программе:
    Сервис формирования УПД/счёта-фактуры не решает, откуда взять
    артикул или основание. Он вызывает отдельный метод резолвера
    и передаёт результат в билдер. Резолверы не логируют и не
    открывают диалоги.
"""

from typing import Optional

from models.document_models import ArticleData, BasisData, DocumentItem
from utils.kiz_utils import KizUtils

class ArticleResolver:
    """Универсальный выбор артикула и GTIN."""

    @staticmethod
    def from_manual(article: str = "", gtin: str = "") -> ArticleData:
        """Артикул введён вручную.

        Вход:
            article — артикул.
            gtin — GTIN.

        Выход:
            ArticleData с source="manual".
        """
        return ArticleData(
            article=(article or "").strip(),
            gtin=(gtin or "").strip(),
            source="manual",
        )

    @staticmethod
    def from_kiz(kiz: str) -> ArticleData:
        """Извлекает GTIN из КИЗа.

        Вход:
            kiz — полный или сырой КИЗ.

        Выход:
            ArticleData с source="kiz". Артикул пустой.
            Если КИЗ невалиден или GTIN не извлёкся —
            ArticleData пустой, source="kiz".

        Роль:
            Сначала КИЗ приводится к 31-символьному виду
            через KizUtils.clean_kiz_for_storage, затем
            GTIN извлекается через KizUtils.extract_gtin.
        """
        storage_list = KizUtils.clean_kiz_for_storage(
            kiz, logger=None,
        )
        if not storage_list:
            return ArticleData(source="kiz")
        gtin = KizUtils.extract_gtin(storage_list[0])
        return ArticleData(
            article="",
            gtin=gtin,
            source="kiz",
        )

    @staticmethod
    def from_mapping(data: dict,
                     article_key: str = "article",
                     gtin_key: str = "gtin") -> ArticleData:
        """Берёт артикул и GTIN из словаря.

        Вход:
            data — словарь строки файла.
            article_key — ключ артикула.
            gtin_key — ключ GTIN.

        Выход:
            ArticleData с source="file".
        """
        if not data:
            return ArticleData(source="file")
        return ArticleData(
            article=str(data.get(article_key, "") or "").strip(),
            gtin=str(data.get(gtin_key, "") or "").strip(),
            source="file",
        )

    @staticmethod
    def from_row(row, article_index: Optional[int] = None,
                 gtin_index: Optional[int] = None) -> ArticleData:
        """Берёт артикул и GTIN из строки Excel.

        Вход:
            row — кортеж значений строки.
            article_index — 0-based индекс артикула.
            gtin_index — 0-based индекс GTIN.

        Выход:
            ArticleData с source="file".

        Роль:
            Индексы передаёт сервис, который знает раскладку
            конкретного файла. Резолвер не угадывает колонки.
        """
        def cell(index: Optional[int]) -> str:
            if index is None or row is None or len(row) <= index:
                return ""
            value = row[index]
            return str(value).strip() if value is not None else ""

        return ArticleData(
            article=cell(article_index),
            gtin=cell(gtin_index),
            source="file",
        )

    @staticmethod
    def resolve(*variants: Optional[ArticleData]) -> ArticleData:
        """Возвращает первый непустой вариант.

        Вход:
            variants — ArticleData из файла, КИЗа, ручного ввода.

        Выход:
            Первый непустой ArticleData или пустой с source="none".

        Роль:
            Единая точка приоритета. Порядок задаёт вызывающий
            сервис: например, ручной ввод, затем файл, затем КИЗ.
        """
        for variant in variants:
            if variant is not None and not variant.is_empty:
                return variant
        return ArticleData(source="none")

    @staticmethod
    def apply(item: DocumentItem,
              data: Optional[ArticleData]) -> DocumentItem:
        """Записывает артикул и GTIN в строку документа.

        Вход:
            item — DocumentItem.
            data — ArticleData или None.

        Выход:
            Тот же DocumentItem.

        Роль:
            Не затирает существующие значения пустыми.
        """
        if data is None:
            return item
        if data.article:
            item.article = data.article
        if data.gtin:
            item.gtin = data.gtin
        return item

class BasisResolver:
    """Универсальный выбор документа-основания."""

    @staticmethod
    def _is_empty(basis: Optional[BasisData]) -> bool:
        """True, если основания нет или все поля пустые."""
        if basis is None:
            return True
        return not (basis.name or basis.number or basis.date)

    @staticmethod
    def from_manual(name: str = "", number: str = "",
                    date: str = "") -> Optional[BasisData]:
        """Основание введено вручную.

        Вход:
            name — наименование документа.
            number — номер.
            date — дата ДД.ММ.ГГГГ.

        Выход:
            BasisData или None, если все поля пустые.
        """
        basis = BasisData(
            name=(name or "").strip(),
            number=(number or "").strip(),
            date=(date or "").strip(),
        )
        if BasisResolver._is_empty(basis):
            return None
        return basis

    @staticmethod
    def from_mapping(data: dict,
                     name_key: str = "name",
                     number_key: str = "number",
                     date_key: str = "date") -> Optional[BasisData]:
        """Берёт основание из словаря.

        Вход:
            data — словарь строки файла.
            name_key — ключ наименования.
            number_key — ключ номера.
            date_key — ключ даты.

        Выход:
            BasisData или None.
        """
        if not data:
            return None
        return BasisResolver.from_manual(
            name=str(data.get(name_key, "") or ""),
            number=str(data.get(number_key, "") or ""),
            date=str(data.get(date_key, "") or ""),
        )

    @staticmethod
    def from_row(row, name_index: Optional[int] = None,
                 number_index: Optional[int] = None,
                 date_index: Optional[int] = None
                 ) -> Optional[BasisData]:
        """Берёт основание из строки Excel.

        Вход:
            row — кортеж значений строки.
            name_index — 0-based индекс наименования.
            number_index — 0-based индекс номера.
            date_index — 0-based индекс даты.

        Выход:
            BasisData или None.

        Роль:
            Индексы передаёт сервис, который знает раскладку
            конкретного файла.
        """
        def cell(index: Optional[int]) -> str:
            if index is None or row is None or len(row) <= index:
                return ""
            value = row[index]
            return str(value).strip() if value is not None else ""

        return BasisResolver.from_manual(
            name=cell(name_index),
            number=cell(number_index),
            date=cell(date_index),
        )

    @staticmethod
    def without_basis() -> None:
        """Явный вариант «без основания».

        Выход: None.
        Роль: сервис может передать этот результат в билдер,
              чтобы тот создал БезДокОснПер=1.
        """
        return None

    @staticmethod
    def resolve(*variants: Optional[BasisData]
                ) -> Optional[BasisData]:
        """Возвращает первый непустой вариант.

        Вход:
            variants — BasisData из файла, ручного ввода, None.

        Выход:
            Первый непустой BasisData или None.

        Роль:
            Порядок приоритета задаёт сервис. None означает
            «без основания».
        """
        for variant in variants:
            if not BasisResolver._is_empty(variant):
                return variant
        return None