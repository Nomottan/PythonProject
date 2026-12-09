"""
Адаптеры существующих моделей к нейтральным моделям документа.

Содержит DocumentAdapters:
    to_party             — Seller/Counterparty -> DocumentParty.
    signer_fio_parts     — Signer -> (Фамилия, Имя, Отчество).
    item_from_parsed     — ParsedItem -> DocumentItem.
    item_from_file_process — FileProcessItem -> DocumentItem.

Роль в программе:
    Билдеры XML и файлов продаж работают только с DocumentParty,
    DocumentItem и Signer. Адаптеры изолируют старые модели
    Seller/Counterparty и парсер другого проекта.
"""

from decimal import Decimal
from typing import Optional

from models.document_models import DocumentItem, DocumentParty
from models.models import AddressModel
from utils.text_utils import TextUtils

class DocumentAdapters:
    """Адаптеры моделей к нейтральному документу."""

    @staticmethod
    def _split_ip_fio(party) -> tuple[str, str, str]:
        """Разбирает ФИО ИП из company или director.

        Вход:
            party — Seller или Counterparty.

        Выход:
            (Фамилия, Имя, Отчество), капитализированные.

        Роль:
            У ИП company = «ИП Гаак Наталья Сергеевна».
            Ведущее «ИП» отбрасывается, остаток делится
            через TextUtils.split_fio.
        """
        source = (getattr(party, "company", "") or "").strip()
        if not source:
            source = (getattr(party, "director", "") or "").strip()

        tokens = source.split()
        if tokens and tokens[0].upper() == "ИП":
            tokens = tokens[1:]

        parts = TextUtils.split_fio(" ".join(tokens))
        last = parts[0] if len(parts) > 0 else ""
        first = parts[1] if len(parts) > 1 else ""
        middle = parts[2] if len(parts) > 2 else ""

        return (
            TextUtils.sanitize_fio_part(last),
            TextUtils.sanitize_fio_part(first),
            TextUtils.sanitize_fio_part(middle),
        )

    @staticmethod
    def to_party(party, logger=None) -> DocumentParty:
        """Приводит Seller или Counterparty к DocumentParty.

        Вход:
            party — Seller или Counterparty.

        Выход:
            DocumentParty с копией адреса.

        Роль:
            legal_name берётся из company, если пусто — из name.
            Для ИП дополнительно разбираются части ФИО.
            ogrn_date и gln читаются через getattr:
            gln есть только у Seller, у Counterparty — пустая строка.
            logger — LoggerV2 или None. Пишет вход и выход.
        """
        if logger is not None:
            logger.debug(
                "DocumentAdapters.to_party: вход "
                f"type={type(party).__name__}, "
                f"name={getattr(party, 'name', '')!r}, "
                f"inn={getattr(party, 'inn', '')!r}, "
                f"org_type={getattr(party, 'org_type', '')!r}"
            )
        org_type = getattr(party, "org_type", "ООО") or "ООО"
        legal_name = (getattr(party, "company", "") or "").strip()
        if not legal_name:
            legal_name = (getattr(party, "name", "") or "").strip()

        address = getattr(party, "address", None)
        address_copy = (
            AddressModel.from_dict(address.to_dict())
            if address is not None else AddressModel()
        )

        last_name = ""
        first_name = ""
        middle_name = ""
        if org_type == "ИП":
            last_name, first_name, middle_name = (
                DocumentAdapters._split_ip_fio(party)
            )

        result = DocumentParty(
            org_type=org_type,
            legal_name=legal_name,
            inn=str(getattr(party, "inn", "") or "").strip(),
            kpp=str(getattr(party, "kpp", "") or "").strip(),
            ogrn=str(getattr(party, "ogrn", "") or "").strip(),
            ogrn_date=str(
                getattr(party, "ogrn_date", "") or ""
            ).strip(),
            edo_id=str(getattr(party, "edo_id", "") or "").strip(),
            address=address_copy,
            last_name=last_name,
            first_name=first_name,
            middle_name=middle_name,
            gln=str(getattr(party, "gln", "") or "").strip(),
        )
        if logger is not None:
            logger.debug(
                "DocumentAdapters.to_party: выход "
                f"org_type={result.org_type!r}, "
                f"inn={result.inn!r}, "
                f"kpp={result.kpp!r}, "
                f"legal_name={result.legal_name!r}, "
                f"gln={result.gln!r}"
            )
        return result

    @staticmethod
    def signer_fio_parts(signer, logger=None) -> tuple[str, str, str]:
        """Возвращает части ФИО подписанта.

        Вход:
            signer — Signer или None.

        Выход:
            (Фамилия, Имя, Отчество), капитализированные.
             logger — LoggerV2 или None.
        """
        if signer is None:
            if logger is not None:
                logger.debug(
                    "DocumentAdapters.signer_fio_parts: "
                    "вход signer=None, выход ('', '', '')"
                )
            return "", "", ""

        name = getattr(signer, "name", "") or ""
        if logger is not None:
            logger.debug(
                "DocumentAdapters.signer_fio_parts: вход "
                f"name={name!r}"
            )
        parts = TextUtils.split_fio(name)
        last = parts[0] if len(parts) > 0 else ""
        first = parts[1] if len(parts) > 1 else ""
        middle = parts[2] if len(parts) > 2 else ""
        result = (
            TextUtils.sanitize_fio_part(last),
            TextUtils.sanitize_fio_part(first),
            TextUtils.sanitize_fio_part(middle),
        )
        if logger is not None:
            logger.debug(
                "DocumentAdapters.signer_fio_parts: выход "
                f"{result!r}"
            )
        return result

    @staticmethod
    def _to_decimal(value) -> Optional[Decimal]:
        """Приводит значение к Decimal или None."""
        if value is None:
            return None
        if isinstance(value, Decimal):
            return value
        try:
            return Decimal(str(value))
        except Exception:
            return None

    @staticmethod
    def _parse_vat_rate(text) -> Optional[int]:
        """Разбирает ставку НДС из строки.

        Вход: text — "20%", "20", "без НДС" или None.
        Выход: int или None для «без НДС».
        """
        if text is None:
            return None
        cleaned = str(text).replace("%", "").strip()
        if not cleaned:
            return None
        if cleaned.lower() in ("без ндс", "—", "-", "–"):
            return None
        try:
            return int(float(cleaned.replace(",", ".")))
        except (TypeError, ValueError):
            return None

    @staticmethod
    def item_from_parsed(parsed_item, logger=None) -> DocumentItem:
        """Приводит ParsedItem другого проекта к DocumentItem.

        Вход:
            parsed_item — объект с полями name, article, count,
                          price_no_vat, vat_rate.

        Выход:
            DocumentItem. КИЗы не заполняются: ParsedItem их
            не содержит. GTIN не заполняется: источник — статья
            или отдельный резолвер.
            logger — LoggerV2 или None.
        """
        if logger is not None:
            logger.debug(
                "DocumentAdapters.item_from_parsed: вход "
                f"name={getattr(parsed_item, 'name', '')!r}, "
                f"article={getattr(parsed_item, 'article', '')!r}, "
                f"count={getattr(parsed_item, 'count', None)!r}, "
                f"price_no_vat="
                f"{getattr(parsed_item, 'price_no_vat', None)!r}, "
                f"vat_rate={getattr(parsed_item, 'vat_rate', None)!r}"
            )
        result = DocumentItem(
            name=str(getattr(parsed_item, "name", "") or "").strip(),
            article=str(
                getattr(parsed_item, "article", "") or ""
            ).strip(),
            gtin="",
            kizs=[],
            quantity=DocumentAdapters._to_decimal(
                getattr(parsed_item, "count", None)
            ),
            price=DocumentAdapters._to_decimal(
                getattr(parsed_item, "price_no_vat", None)
            ),
            vat_rate=DocumentAdapters._parse_vat_rate(
                getattr(parsed_item, "vat_rate", None)
            ),
            vat_included=False,
        )
        if logger is not None:
            logger.debug(
                "DocumentAdapters.item_from_parsed: выход "
                f"name={result.name!r}, "
                f"article={result.article!r}, "
                f"quantity={result.quantity!r}, "
                f"price={result.price!r}, "
                f"vat_rate={result.vat_rate!r}"
            )
        return result

    @staticmethod
    def item_from_file_process(file_item, logger=None) -> DocumentItem:
        """Приводит FileProcessItem к DocumentItem.

        Вход:
            file_item — FileProcessItem.
            logger — LoggerV2 или None.

        Выход:
            DocumentItem с КИЗами и GTIN.
        """
        if logger is not None:
            logger.debug(
                "DocumentAdapters.item_from_file_process: вход "
                f"name={getattr(file_item, 'name', '')!r}, "
                f"article={getattr(file_item, 'article', '')!r}, "
                f"gtin={getattr(file_item, 'gtin', '')!r}, "
                f"kizs={len(getattr(file_item, 'kizs', []) or [])}, "
                f"quantity={getattr(file_item, 'quantity', None)!r}, "
                f"price={getattr(file_item, 'price', None)!r}, "
                f"vat_rate={getattr(file_item, 'vat_rate', None)!r}"
            )

        result = DocumentItem(
            name=str(getattr(file_item, "name", "") or "").strip(),
            article=str(
                getattr(file_item, "article", "") or ""
            ).strip(),
            gtin=str(
                getattr(file_item, "gtin", "") or ""
            ).strip(),
            kizs=list(getattr(file_item, "kizs", []) or []),
            quantity=DocumentAdapters._to_decimal(
                getattr(file_item, "quantity", None)
            ),
            price=DocumentAdapters._to_decimal(
                getattr(file_item, "price", None)
            ),
            vat_rate=getattr(file_item, "vat_rate", None),
            vat_included=False,
        )

        if logger is not None:
            logger.debug(
                "DocumentAdapters.item_from_file_process: выход "
                f"name={result.name!r}, "
                f"article={result.article!r}, "
                f"gtin={result.gtin!r}, "
                f"kizs={len(result.kizs)}, "
                f"quantity={result.quantity!r}, "
                f"price={result.price!r}, "
                f"vat_rate={result.vat_rate!r}"
            )
        return result