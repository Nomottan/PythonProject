"""
Сборка XML УПД/счёта-фактуры формата 5.03.

Содержит:
    BuildResult — xml_string и error.
    UpdXmlBuilder — сборка дерева и строки XML.

Роль в программе:
    Билдер принимает DocumentHeader, DocumentParty, Signer,
    DocumentItem, BasisData, ShipmentProof. Валидация — до
    вызова билдера через DocumentValidator. Файл пишет writer.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional

from models.document_models import (
    DocumentHeader, DocumentItem, DocumentParty, ShipmentProof,
)
from models.models import AddressModel, Signer
from utils.documents.document_adapters import DocumentAdapters
from utils.parsers import DateParser
from utils.price_utils import PriceFallback, VatCalculator
from utils.xml_utils import XmlUtils

@dataclass
class BuildResult:
    """Результат сборки XML.

    Поля:
        xml_string — готовая XML-строка или пустая при ошибке.
        error — текст ошибки или пустая строка.
    """

    xml_string: str = ""
    error: str = ""

    @property
    def is_success(self) -> bool:
        """True, если ошибки нет."""
        return not self.error

class UpdXmlBuilder:
    """Сборка XML УПД/счёта-фактуры 5.03."""

    VERSION_FORM = "5.03"
    KND = "1115131"
    VERSION_PROG_DEFAULT = "Helper"
    PO_FAKT_HZH = (
        "Документ об отгрузке товаров (выполнении работ), "
        "передаче имущественных прав (документ об оказании услуг)"
    )
    NAIM_DOK_OPR_DEFAULT = (
        "Счет-фактура и документ об отгрузке товаров "
        "(выполнении работ), передаче имущественных прав "
        "(документ об оказании услуг)"
    )
    OKEI_DEFAULT = "796"
    UNIT_NAME_DEFAULT = "шт"
    CURRENCY_CODE = "643"
    CURRENCY_NAME = "Российский рубль"
    COUNTRY_CODE = "643"
    COUNTRY_NAME = "РОССИЯ"

    @classmethod
    def build(cls, header: DocumentHeader,
              seller: DocumentParty,
              buyer: DocumentParty,
              signer: Signer,
              items: list[DocumentItem],
              seller_shipping: Optional[DocumentParty] = None,
              buyer_shipping: Optional[DocumentParty] = None,
              logger=None) -> BuildResult:
        """Собирает XML.

        Вход:
            header — заголовок документа.
            seller — продавец.
            buyer — покупатель.
            signer — подписант.
            items — строки товара.
            seller_shipping — грузоотправитель или None.
            buyer_shipping — грузополучатель или None.
            logger — LoggerV2 или None.

        Выход:
            BuildResult. При исключении — error.
        """
        if logger is not None:
            logger.debug(
                "UpdXmlBuilder.build: вход "
                f"function={header.function!r}, "
                f"number={header.number!r}, "
                f"items={len(items)}, "
                f"seller={seller.legal_name!r}, "
                f"buyer={buyer.legal_name!r}"
            )

        try:
            root = cls._build_root(
                header, seller, buyer, signer, items,
                seller_shipping, buyer_shipping,
            )
            xml_string = XmlUtils.to_string(root)
            if logger is not None:
                logger.debug(
                    "UpdXmlBuilder.build: выход "
                    f"xml_length={len(xml_string)}"
                )
            return BuildResult(xml_string=xml_string)
        except Exception as error:
            if logger is not None:
                logger.critical(
                    f"UpdXmlBuilder.build: ошибка сборки: {error}",
                    can_influence=False,
                )
            return BuildResult(error=str(error))

    @classmethod
    def _build_root(cls, header, seller, buyer, signer, items,
                    seller_shipping, buyer_shipping):
        """Строит корневое дерево."""
        has_kiz = any(item.kizs for item in items)
        root = XmlUtils.create_root("Файл", {
            "xmlns:xsi": "http://www.w3.org/2001/XMLSchema-instance",
            "xmlns:xsd": "http://www.w3.org/2001/XMLSchema",
            "ИдФайл": cls.build_id_file(
                header, seller, buyer, has_kiz,
            ),
            "ВерсФорм": cls.VERSION_FORM,
            "ВерсПрог": (
                header.version_prog or cls.VERSION_PROG_DEFAULT
            ),
        })

        doc_attrs = {
            "КНД": cls.KND,
            "Функция": header.function,
            "ДатаИнфПр": datetime.now().strftime("%d.%m.%Y"),
            "ВремИнфПр": datetime.now().strftime("%H.%M.%S"),
            "НаимЭконСубСост": seller.legal_name,
        }
        if header.function in ("СЧФДОП", "ДОП"):
            doc_attrs["ПоФактХЖ"] = cls.PO_FAKT_HZH
            if header.include_naim_dok_opr:
                doc_attrs["НаимДокОпр"] = (
                        header.naim_dok_opr
                        or cls.NAIM_DOK_OPR_DEFAULT
                )

        doc = XmlUtils.add(root, "Документ", doc_attrs)

        sv_sch_fakt = XmlUtils.add(doc, "СвСчФакт", {
            "НомерДок": header.number,
            "ДатаДок": header.date,
        })

        sv_prod = XmlUtils.add(sv_sch_fakt, "СвПрод")
        cls._build_party_body(sv_prod, seller)

        include_sender_shipping = getattr(
            header, "include_sender_shipping", True,
        )
        include_receiver_shipping = getattr(
            header, "include_receiver_shipping", True,
        )

        if include_sender_shipping:
            gruz_ot = XmlUtils.add(sv_sch_fakt, "ГрузОт")
            if seller_shipping is None:
                XmlUtils.add(gruz_ot, "ОнЖе", text="он же")
            else:
                gruz_otpr = XmlUtils.add(gruz_ot, "ГрузОтпр")
                cls._build_party_body(gruz_otpr, seller_shipping)

        if include_receiver_shipping:
            gruz_poluch = XmlUtils.add(sv_sch_fakt, "ГрузПолуч")
            cls._build_party_body(
                gruz_poluch, buyer_shipping or buyer,
            )

        shipment_proof = cls._resolve_shipment_proof(header)
        if shipment_proof is not None:
            XmlUtils.add(sv_sch_fakt, "ДокПодтвОтгрНом", {
                "РеквНаимДок": shipment_proof.name,
                "РеквНомерДок": shipment_proof.number,
                "РеквДатаДок": shipment_proof.date,
            })

        sv_pokup = XmlUtils.add(sv_sch_fakt, "СвПокуп")
        cls._build_party_body(sv_pokup, buyer)

        XmlUtils.add(sv_sch_fakt, "ДенИзм", {
            "КодОКВ": (
                    getattr(header, "currency_code", "")
                    or cls.CURRENCY_CODE
            ),
            "НаимОКВ": (
                    getattr(header, "currency_name", "")
                    or cls.CURRENCY_NAME
            ),
        })

        cls._build_dop_sv_fhzh1(sv_sch_fakt, header)

        tabl = XmlUtils.add(doc, "ТаблСчФакт")
        total_no_vat = Decimal("0.00")
        total_vat = Decimal("0.00")
        total_with_vat = Decimal("0.00")

        for index, item in enumerate(items, start=1):
            (
                quantity, price_no_vat, sum_no_vat,
                vat_sum, sum_with_vat,
            ) = cls._calculate_item_amounts(item)

            total_no_vat += sum_no_vat
            total_vat += vat_sum
            total_with_vat += sum_with_vat

            sved_tov = XmlUtils.add(tabl, "СведТов", {
                "НомСтр": str(index),
                "НаимТов": item.name,
                "ОКЕИ_Тов": item.okei or cls.OKEI_DEFAULT,
                "НаимЕдИзм": item.unit_name or cls.UNIT_NAME_DEFAULT,
                "КолТов": (
                    str(len(item.kizs))
                    if item.kizs else cls._format_quantity(quantity)
                ),
                "ЦенаТов": cls._format_price(price_no_vat),
                "СтТовБезНДС": cls._format_money(sum_no_vat),
                "НалСт": VatCalculator.format_rate(item.vat_rate),
                "СтТовУчНал": cls._format_money(sum_with_vat),
            })

            dop_attrs = {}
            if item.article:
                dop_attrs["АртикулТов"] = item.article
            if item.gtin:
                dop_attrs["КодТов"] = item.gtin

            if dop_attrs or item.kizs:
                dop = XmlUtils.add(
                    sved_tov, "ДопСведТов", dop_attrs,
                )
                if item.kizs:
                    numbers = XmlUtils.add(
                        dop, "НомСредИдентТов",
                    )
                    for kiz in item.kizs:
                        XmlUtils.add(numbers, "КИЗ", text=kiz)

            akciz = XmlUtils.add(sved_tov, "Акциз")
            XmlUtils.add(akciz, "БезАкциз", text="без акциза")

            cls._build_vat_container(
                sved_tov, "СумНал", vat_sum,
                item.vat_rate is not None,
            )

        vsego = XmlUtils.add(tabl, "ВсегоОпл", {
            "СтТовБезНДСВсего": cls._format_money(total_no_vat),
            "СтТовУчНалВсего": cls._format_money(total_with_vat),
        })
        cls._build_vat_container(
            vsego, "СумНалВсего", total_vat,
            any(item.vat_rate is not None for item in items),
        )

        if (
                header.function in ("СЧФДОП", "ДОП")
                and header.include_transfer
        ):
            cls._build_transfer(doc, header)

        cls._build_signer(doc, seller, signer)
        return root

    @classmethod
    def _build_dop_sv_fhzh1(cls, sv_sch_fakt, header: DocumentHeader) -> None:
        """Строит ДопСвФХЖ1 с правильным атрибутом по функции."""
        code = (header.dop_sv_fhzh1_code or "").strip()
        if not code:
            return

        attr_name = {
            "СЧФ": "СпОбстФСЧФ",
            "СЧФДОП": "СпОбстФСЧФДОП",
            "ДОП": "СпОбстФДОП",
        }.get(header.function)
        if attr_name is None:
            return

        XmlUtils.add(sv_sch_fakt, "ДопСвФХЖ1", {
            attr_name: code,
        })

    @classmethod
    def _build_transfer(cls, doc, header: DocumentHeader) -> None:
        """Строит блок СвПродПер."""
        sv_prod_per = XmlUtils.add(doc, "СвПродПер")
        sv_per = XmlUtils.add(sv_prod_per, "СвПер", {
            "СодОпер": "Товары переданы",
            "ДатаПер": header.date,
        })
        if header.basis is not None:
            XmlUtils.add(sv_per, "ОснПер", {
                "РеквНаимДок": header.basis.name,
                "РеквНомерДок": header.basis.number,
                "РеквДатаДок": header.basis.date,
            })
        else:
            XmlUtils.add(sv_per, "БезДокОснПер", text="1")

    @classmethod
    def _build_signer(cls, doc, seller: DocumentParty,
                      signer: Signer) -> None:
        """Строит блок Подписант."""
        last_name, first_name, middle_name = (
            DocumentAdapters.signer_fio_parts(signer)
        )
        attrs = {
            "ТипПодпис": "1" if seller.org_type == "ИП" else "2",
            "ДатаПодДок": datetime.now().strftime("%d.%m.%Y"),
            "СпосПодтПолном": "1",
        }
        if signer.role:
            attrs["Должн"] = signer.role

        podp = XmlUtils.add(doc, "Подписант", attrs)
        XmlUtils.add(podp, "ФИО", {
            "Фамилия": last_name,
            "Имя": first_name,
            "Отчество": middle_name,
        })

    @classmethod
    def _build_party_body(cls, parent, party: DocumentParty) -> None:
        """Строит ИдСв и Адрес для стороны."""
        id_sv = XmlUtils.add(parent, "ИдСв")

        if party.org_type == "ИП":
            sv_ip_attrs = {"ИННФЛ": party.inn}
            if party.ogrn:
                sv_ip_attrs["ОГРНИП"] = party.ogrn
            if party.ogrn_date:
                sv_ip_attrs["ДатаОГРНИП"] = party.ogrn_date
            if party.ogrn and party.ogrn_date:
                sv_ip_attrs["СвГосРегИП"] = (
                    f"{party.ogrn},{party.ogrn_date}"
                )

            sv_ip = XmlUtils.add(id_sv, "СвИП", sv_ip_attrs)
            XmlUtils.add(sv_ip, "ФИО", {
                "Фамилия": party.last_name,
                "Имя": party.first_name,
                "Отчество": party.middle_name,
            })
        else:
            sv_ul_attrs = {
                "ИННЮЛ": party.inn,
                "НаимОрг": party.legal_name,
            }
            if party.kpp:
                sv_ul_attrs["КПП"] = party.kpp
            XmlUtils.add(id_sv, "СвЮЛУч", sv_ul_attrs)

        address = party.address or AddressModel()
        addr_attrs = {}
        if party.gln:
            addr_attrs["ГЛНМеста"] = party.gln

        addr = XmlUtils.add(parent, "Адрес", addr_attrs)
        if address.region_code and address.region_name:
            addr_rf_attrs = {
                "КодРегион": address.region_code,
                "НаимРегион": address.region_name,
            }
            if address.index:
                addr_rf_attrs["Индекс"] = address.index
            if address.city:
                addr_rf_attrs["Город"] = address.city
            if address.settlement:
                addr_rf_attrs["НаселПункт"] = address.settlement
            if address.street:
                addr_rf_attrs["Улица"] = address.street
            if address.house:
                addr_rf_attrs["Дом"] = address.house
            if address.building:
                addr_rf_attrs["Корпус"] = address.building
            if address.apartment:
                addr_rf_attrs["Кварт"] = address.apartment

            XmlUtils.add(addr, "АдрРФ", addr_rf_attrs)
        else:
            XmlUtils.add(addr, "АдрИнф", {
                "АдрТекст": str(address).strip(),
                "КодСтр": cls.COUNTRY_CODE,
                "НаимСтран": cls.COUNTRY_NAME,
            })

    @staticmethod
    def _resolve_shipment_proof(header: DocumentHeader
                                ) -> Optional[ShipmentProof]:
        """Возвращает документ об отгрузке для строки 5а."""
        return header.shipment_proof

    @classmethod
    def build_id_file(cls, header: DocumentHeader,
                       seller: DocumentParty,
                       buyer: DocumentParty,
                       has_kiz: bool) -> str:
        """Собирает ИдФайл.

        Формат не меняю по указанию Пользователя.
        """
        parsed_date = DateParser.parse_dotted(header.date)
        date_part = (
            parsed_date.strftime("%Y%m%d")
            if parsed_date is not None
            else datetime.now().strftime("%Y%m%d")
        )
        kpp = buyer.kpp or "__"
        n3 = "1" if has_kiz else "0"
        return (
            f"ON_NSCHFDOPPR_{buyer.inn}_{kpp}_{seller.inn}_"
            f"{date_part}_{uuid.uuid4()}_0_{n3}_0_0_0_00"
        )

    @classmethod
    def _calculate_item_amounts(cls, item: DocumentItem):
        """Считает количество, цену и суммы по строке."""
        quantity = item.quantity
        if quantity is None and item.kizs:
            quantity = Decimal(len(item.kizs))
        if quantity is None:
            quantity = Decimal("1")

        price = Decimal(PriceFallback.resolve(item.price))

        if item.vat_included:
            sum_with_vat = price * quantity
            sum_no_vat, vat_sum, sum_with_vat = (
                VatCalculator.calculate_included(
                    sum_with_vat, item.vat_rate,
                )
            )
            price_no_vat = (
                sum_no_vat / quantity
                if quantity else Decimal("0.0000")
            ).quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP,
            )
        else:
            price_no_vat = price.quantize(
                Decimal("0.0001"), rounding=ROUND_HALF_UP,
            )
            sum_no_vat = price_no_vat * quantity
            sum_no_vat, vat_sum, sum_with_vat = (
                VatCalculator.calculate_added(
                    sum_no_vat, item.vat_rate,
                )
            )

        return quantity, price_no_vat, sum_no_vat, vat_sum, sum_with_vat

    @classmethod
    def _build_vat_container(cls, parent, tag: str,
                             amount: Decimal,
                             has_vat: bool) -> None:
        """Строит контейнер СумНал или СумНалВсего."""
        container = XmlUtils.add(parent, tag)
        if has_vat:
            XmlUtils.add(
                container, "СумНал",
                text=cls._format_money(amount),
            )
        else:
            XmlUtils.add(container, "БезНДС", text="без НДС")

    @staticmethod
    def _format_quantity(value: Decimal) -> str:
        """Форматирует количество без лишних нулей."""
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        return text or "0"

    @staticmethod
    def _format_price(value: Decimal) -> str:
        """Форматирует цену с 4 знаками."""
        return f"{value:.4f}"

    @staticmethod
    def _format_money(value: Decimal) -> str:
        """Форматирует сумму с 2 знаками."""
        return f"{value:.2f}"