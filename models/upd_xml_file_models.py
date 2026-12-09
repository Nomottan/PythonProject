"""
Модели результата обработки файла для УПД.

Содержит:
    FileProcessItem — одна позиция, собранная из файла.
    FileProcessResult — итог обработки файла для окна и сервиса.

Роль в программе:
    Сервис обработки файла возвращает FileProcessResult.
    Окно показывает по нему статусы и суммы.
    Доменный слой УПД превращает items в DocumentItem.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

@dataclass
class FileProcessItem:
    """Позиция, собранная из файла.

    Поля:
        name — наименование товара.
        article — артикул.
        gtin — GTIN.
        kizs — очищенные КИЗы.
        quantity — количество.
        price — цена за единицу.
        vat_rate — ставка НДС или None для «Без НДС».
        article_source — источник артикула:
                         file / kiz / manual / none.
    """

    name: str
    article: str = ""
    gtin: str = ""
    kizs: list[str] = field(default_factory=list)
    quantity: Decimal = Decimal("1")
    price: Decimal = Decimal("0")
    vat_rate: Optional[int] = None
    article_source: str = "none"

@dataclass
class FileProcessResult:
    """Итог обработки файла.

    Поля:
        items — позиции.
        article_mode — режим артикулов:
                       column / gtin / manual / mixed / none.
        unique_names — количество уникальных наименований.
        kiz_status — статус КИЗов: yes / no / mixed.
        vat_rate — итоговая ставка НДС или None.
        total_quantity — общее количество.
        total_price — сумма цен с учётом количества.
        source_file — путь к исходному файлу.
        sheet_name — имя обработанного листа.
        header_row — 1-based номер строки заголовков.
        fields_count — количество найденных полей УПД.
        unknown_headers_count — количество неизвестных заголовков.
    """

    items: list[FileProcessItem] = field(default_factory=list)
    article_mode: str = "none"
    unique_names: int = 0
    kiz_status: str = "no"
    vat_rate: Optional[int] = None
    total_quantity: Decimal = Decimal("0")
    total_price: Decimal = Decimal("0")
    source_file: str = ""
    sheet_name: str = ""
    header_row: int = 0
    fields_count: int = 0
    unknown_headers_count: int = 0