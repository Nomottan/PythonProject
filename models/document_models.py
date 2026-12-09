"""
Нейтральные модели документа для генерации XML и файлов.

Содержит:
    DocumentParty   — продавец, покупатель, грузоотправитель,
                      грузополучатель.
    DocumentItem    — строка товара: наименование, артикул, GTIN,
                      КИЗы, количество, цена, ставка НДС.
    BasisData       — документ-основание операции.
    ShipmentProof   — документ об отгрузке для строки 5а.
    ArticleData     — результат выбора артикула.
    DocumentHeader  — заголовок документа: функция, номер, дата,
                      флаги блоков.

Роль в программе:
    Билдеры УПД/счёта-фактуры и формирования файлов продаж
    принимают эти модели. Адаптеры из Seller/Counterparty и
    ParsedItem живут в utils/document_adapters.py.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional

from models.models import AddressModel

@dataclass
class DocumentParty:
    """Сторона документа.

    Поля:
        org_type — "ООО" или "ИП".
        legal_name — полное наименование для XML.
        inn — ИНН.
        kpp — КПП. Для ИП пустой.
        ogrn — ОГРН или ОГРНИП.
        ogrn_date — дата присвоения ОГРН/ОГРНИП.
        edo_id — идентификатор участника ЭДО.
        address — AddressModel.
        last_name, first_name, middle_name — ФИО для ИП.
        gln — GLN места для ГЛНМеста. Заполняется только у Seller.
              У Counterparty этого поля нет, адаптер вернёт пустую
              строку.
    """

    org_type: str = "ООО"
    legal_name: str = ""
    inn: str = ""
    kpp: str = ""
    ogrn: str = ""
    ogrn_date: str = ""
    edo_id: str = ""
    address: AddressModel = field(default_factory=AddressModel)
    last_name: str = ""
    first_name: str = ""
    middle_name: str = ""
    gln: str = ""

    @property
    def is_ip(self) -> bool:
        """True, если сторона — ИП."""
        return self.org_type == "ИП"

@dataclass
class DocumentItem:
    """Строка товара документа.

    Поля:
        name — наименование товара.
        article — артикул, если выбран.
        gtin — GTIN, если выбран.
        kizs — список полных КИЗов.
        quantity — количество. Для КИЗ-режима равно len(kizs).
        price — цена без НДС.
        vat_rate — ставка 5/7/10/20/22 или None для «без НДС».
        vat_included — True, если цена уже включает НДС.
        okei — код ОКЕИ, по умолчанию 796.
        unit_name — наименование единицы, по умолчанию «шт».
    """

    name: str = ""
    article: str = ""
    gtin: str = ""
    kizs: list[str] = field(default_factory=list)
    quantity: Optional[Decimal] = None
    price: Optional[Decimal] = None
    vat_rate: Optional[int] = None
    vat_included: bool = False
    okei: str = "796"
    unit_name: str = "шт"

    @property
    def has_kiz(self) -> bool:
        """True, если у строки есть КИЗы."""
        return bool(self.kizs)

@dataclass
class BasisData:
    """Документ-основание операции.

    Поля:
        name — наименование документа.
        number — номер.
        date — дата в формате ДД.ММ.ГГГГ.
    """

    name: str = ""
    number: str = ""
    date: str = ""

@dataclass
class ShipmentProof:
    """Документ об отгрузке для строки 5а.

    Поля:
        name — наименование документа.
        number — номер.
        date — дата в формате ДД.ММ.ГГГГ.
    """

    name: str = ""
    number: str = ""
    date: str = ""

@dataclass
class ArticleData:
    """Результат выбора артикула.

    Поля:
        article — артикул.
        gtin — GTIN.
        source — источник: "file", "kiz", "manual", "none".
    """

    article: str = ""
    gtin: str = ""
    source: str = "none"

    @property
    def is_empty(self) -> bool:
        """True, если нет ни артикула, ни GTIN."""
        return not self.article and not self.gtin

@dataclass
class DocumentHeader:
    """Заголовок документа.

    Поля:
        function — "СЧФ", "СЧФДОП" или "ДОП".
        number — номер документа.
        date — дата документа в формате ДД.ММ.ГГГГ.
        naim_dok_opr — НаимДокОпр. Для СЧФ не используется.
        version_prog — ВерсПрог.
        basis — BasisData или None.
        shipment_proof — ShipmentProof или None.
        currency_code — код ОКВ. По умолчанию 643.
        currency_name — наименование ОКВ. По умолчанию
                        «Российский рубль».
        include_transfer — создавать ли СвПродПер.
        include_sender_shipping — создавать ли ГрузОт.
        include_receiver_shipping — создавать ли ГрузПолуч.
        include_naim_dok_opr — создавать ли НаимДокОпр.
        dop_sv_fhzh1_code — код СпОбстФДОП для ДопСвФХЖ1.
                            Пустая строка — блок не создаётся.
    """

    function: str
    number: str
    date: str
    naim_dok_opr: str = ""
    version_prog: str = "Helper"
    basis: Optional[BasisData] = None
    shipment_proof: Optional[ShipmentProof] = None
    currency_code: str = "643"
    currency_name: str = "Российский рубль"
    include_transfer: bool = True
    include_sender_shipping: bool = True
    include_receiver_shipping: bool = True
    include_naim_dok_opr: bool = True
    dop_sv_fhzh1_code: str = ""

    @property
    def include_shipping(self) -> bool:
        """True, если нужен хотя бы один блок ГрузОт/ГрузПолуч."""
        return (
                self.include_sender_shipping
                or self.include_receiver_shipping
        )