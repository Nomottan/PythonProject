"""
Валидатор документа перед сборкой XML.

Содержит:
    DocumentValidationResult — errors, warnings, is_valid.
    DocumentValidator — проверка заголовка, сторон, подписанта,
                        строк товара, КИЗов, количества, цены,
                        ставки НДС, основания и документа об отгрузке.

Роль в программе:
    Билдер XML не собирает документ, если validator вернул errors.
    Сервис показывает диалог с ошибками и останавливается.
    Warnings не блокируют сборку: например, отсутствие цены —
    будет резервная цена.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Optional
from models.dop_sv_fhzh1_codes import DopSvFhzh1Codes
from models.document_models import (
    BasisData, DocumentHeader, DocumentItem, DocumentParty,
    ShipmentProof,
)
from models.models import Signer
from utils.kiz_utils import KizUtils
from utils.parsers import DateParser

@dataclass
class DocumentValidationResult:
    """Результат проверки документа.

    Поля:
        errors — блокирующие ошибки. При непустом списке XML
                 не собирается.
        warnings — некритичные замечания. Сборку не блокируют.
    """

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        """True, если блокирующих ошибок нет."""
        return not self.errors

    def add_error(self, message: str) -> None:
        """Добавляет блокирующую ошибку."""
        self.errors.append(message)

    def add_warning(self, message: str) -> None:
        """Добавляет предупреждение."""
        self.warnings.append(message)

class DocumentValidator:
    """Проверка документа перед генерацией XML."""

    ALLOWED_FUNCTIONS = ("СЧФ", "СЧФДОП", "ДОП")
    ALLOWED_VAT_RATES = (None, 5, 7, 10, 20, 22)

    @classmethod
    def validate(cls, header: DocumentHeader,
                 seller: DocumentParty,
                 buyer: DocumentParty,
                 signer: Signer,
                 items: list[DocumentItem],
                 seller_shipping: Optional[DocumentParty] = None,
                 buyer_shipping: Optional[DocumentParty] = None,
                 require_seller_gln: bool = False,
                 logger=None,
                 ) -> DocumentValidationResult:
        """Проверяет весь документ.

        Вход:
            header — заголовок документа.
            seller — продавец.
            buyer — покупатель.
            signer — подписант.
            items — строки товара.
            seller_shipping — грузоотправитель или None.
            require_seller_gln — требовать GLN у ООО-продавца.
            logger — LoggerV2 или None.

        Выход:
            DocumentValidationResult.

        Роль:
            Единая точка проверки. Ошибки блокируют сборку,
            предупреждения — нет.
        """
        result = DocumentValidationResult()
        cls._debug(logger, "DocumentValidator.validate: старт")

        cls._validate_header(header, result)
        cls._debug(logger, "DocumentValidator: header проверен")

        cls._validate_party(seller, "Продавец", result)
        cls._debug(logger, "DocumentValidator: продавец проверен")

        cls._validate_party(buyer, "Покупатель", result)
        cls._debug(logger, "DocumentValidator: покупатель проверен")

        gln = (seller.gln or "").strip()
        if gln and not (gln.isdigit() and len(gln) == 13):
            result.add_error("Продавец: GLN должен быть 13 цифр")
        elif require_seller_gln and seller.org_type == "ООО" and not gln:
            result.add_error(
                "Продавец: для ООО обязателен GLN"
            )
        cls._debug(
            logger,
            f"DocumentValidator: GLN={gln!r}, "
            f"require={require_seller_gln}",
        )

        cls._validate_signer(signer, result)
        cls._debug(logger, "DocumentValidator: подписант проверен")

        cls._validate_items(items, header, result)
        cls._debug(
            logger,
            f"DocumentValidator: строк {len(items)} проверено",
        )

        if (
                header.include_sender_shipping
                and seller_shipping is not None
        ):
            cls._validate_party(
                seller_shipping, "Грузоотправитель", result,
                require_edo=False,
            )
            cls._debug(
                logger,
                "DocumentValidator: грузоотправитель проверен",
            )

        if (
                header.include_receiver_shipping
                and buyer_shipping is not None
        ):
            cls._validate_party(
                buyer_shipping, "Грузополучатель", result,
                require_edo=False,
            )
            cls._debug(
                logger,
                "DocumentValidator: грузополучатель проверен",
            )

        cls._debug(
            logger,
            f"DocumentValidator: errors={len(result.errors)}, "
            f"warnings={len(result.warnings)}",
        )
        for error in result.errors:
            cls._debug(
                logger, f"DocumentValidator error: {error}",
            )
        for warning in result.warnings:
            cls._debug(
                logger, f"DocumentValidator warning: {warning}",
            )
        return result

    @staticmethod
    def _debug(logger, message: str) -> None:
        """Пишет debug, если логгер передан."""
        if logger is not None:
            logger.debug(message)


    @classmethod
    def _validate_header(cls, header: DocumentHeader,
                         result: DocumentValidationResult) -> None:
        """Проверяет функцию, номер, дату и блоки."""
        if header is None:
            result.add_error("Заголовок документа не передан")
            return

        if header.function not in cls.ALLOWED_FUNCTIONS:
            result.add_error(
                f"Тип документа должен быть СЧФ, СЧФДОП "
                f"или ДОП: {header.function!r}"
            )

        if not (header.number or "").strip():
            result.add_error("Не указан номер документа")

        if not (header.date or "").strip():
            result.add_error("Не указана дата документа")
        currency_code = (header.currency_code or "").strip()
        if not currency_code:
            result.add_error("Не указан код валюты")
        elif not (currency_code.isdigit() and len(currency_code) == 3):
            result.add_error("Код валюты должен быть 3 цифры")

        if not (header.currency_name or "").strip():
            result.add_error("Не указано наименование валюты")

        if (
                header.function in ("СЧФДОП", "ДОП")
                and not header.include_transfer
        ):
            result.add_error(
                "Для СЧФДОП и ДОП блок СвПродПер обязателен"
            )

        if (
                header.function in ("СЧФДОП", "ДОП")
                and header.shipment_proof is not None
        ):
            cls._validate_shipment_proof(
                header.shipment_proof, result,
            )
        elif (
                header.function == "СЧФ"
                and header.shipment_proof is not None
        ):
            result.add_warning(
                "Для СЧФ ДокПодтвОтгрНом не пишется"
            )

        code = (header.dop_sv_fhzh1_code or "").strip()
        if code:
            if header.function not in ("СЧФДОП", "ДОП"):
                result.add_warning(
                    "Для СЧФ ДопСвФХЖ1 не пишется"
                )
            elif DopSvFhzh1Codes.get_by_code(code) is None:
                result.add_error(
                    f"ДопСвФХЖ1: неизвестный код "
                    f"СпОбстФДОП {code!r}"
                )
        if header.basis is not None:
            cls._validate_basis(header.basis, result)

    @classmethod
    def _validate_shipment_proof(cls, proof: ShipmentProof,
                                 result: DocumentValidationResult) -> None:
        """Проверяет документ об отгрузке."""
        if not (proof.name or "").strip():
            result.add_error(
                "Документ об отгрузке: не указано наименование"
            )
        if not (proof.number or "").strip():
            result.add_error(
                "Документ об отгрузке: не указан номер"
            )
        if not (proof.date or "").strip():
            result.add_error(
                "Документ об отгрузке: не указана дата"
            )
        elif DateParser.parse_dotted(proof.date) is None:
            result.add_error(
                f"Документ об отгрузке: дата не в формате "
                f"ДД.ММ.ГГГГ: {proof.date}"
            )

    @classmethod
    def _validate_basis(cls, basis: BasisData,
                        result: DocumentValidationResult) -> None:
        """Проверяет документ-основание."""
        has_any = bool(
            (basis.name or "").strip()
            or (basis.number or "").strip()
            or (basis.date or "").strip()
        )
        if not has_any:
            return

        if not (basis.name or "").strip():
            result.add_warning(
                "Основание: не указано наименование документа"
            )
        if not (basis.number or "").strip():
            result.add_warning(
                "Основание: не указан номер документа"
            )
        if not (basis.date or "").strip():
            result.add_warning(
                "Основание: не указана дата документа"
            )
        elif DateParser.parse_dotted(basis.date) is None:
            result.add_error(
                f"Основание: дата не в формате ДД.ММ.ГГГГ: "
                f"{basis.date}"
            )

    @classmethod
    def _validate_party(cls, party: DocumentParty, role: str,
                        result: DocumentValidationResult,
                        require_edo: bool = True) -> None:
        """Проверяет сторону документа."""
        if party is None:
            result.add_error(f"{role}: не передан")
            return

        if party.org_type not in ("ООО", "ИП"):
            result.add_error(
                f"{role}: тип организации должен быть ООО или ИП"
            )
            return

        if not (party.legal_name or "").strip():
            result.add_error(f"{role}: не указано наименование")

        if not (party.inn or "").strip():
            result.add_error(f"{role}: не указан ИНН")
        else:
            expected_len = 12 if party.org_type == "ИП" else 10
            inn = party.inn.strip()
            if not (inn.isdigit() and len(inn) == expected_len):
                result.add_error(
                    f"{role}: ИНН должен быть "
                    f"{expected_len} цифр"
                )

        if party.org_type == "ИП":
            if not (party.last_name or "").strip():
                result.add_error(f"{role}: не указана фамилия ИП")
            if not (party.first_name or "").strip():
                result.add_error(f"{role}: не указано имя ИП")
            if not (party.ogrn or "").strip():
                result.add_error(f"{role}: не указан ОГРНИП")
            elif not (
                party.ogrn.isdigit() and len(party.ogrn) == 15
            ):
                result.add_error(
                    f"{role}: ОГРНИП должен быть 15 цифр"
                )
            if not (party.ogrn_date or "").strip():
                result.add_error(
                    f"{role}: не указана дата ОГРНИП"
                )
            elif DateParser.parse_dotted(party.ogrn_date) is None:
                result.add_error(
                    f"{role}: дата ОГРНИП не в формате "
                    f"ДД.ММ.ГГГГ"
                )
            if party.kpp:
                result.add_warning(
                    f"{role}: у ИП КПП не заполняется"
                )
        else:
            if not (party.kpp or "").strip():
                result.add_error(f"{role}: не указан КПП")
            elif not (
                party.kpp.isdigit() and len(party.kpp) == 9
            ):
                result.add_error(
                    f"{role}: КПП должен быть 9 цифр"
                )
            if party.ogrn:
                if not (
                    party.ogrn.isdigit()
                    and len(party.ogrn) == 13
                ):
                    result.add_warning(
                        f"{role}: ОГРН должен быть 13 цифр"
                    )

        if require_edo and not (party.edo_id or "").strip():
            result.add_error(
                f"{role}: не указан идентификатор ЭДО"
            )

        cls._validate_address(party, role, result)

    @classmethod
    def _validate_address(cls, party: DocumentParty, role: str,
                          result: DocumentValidationResult) -> None:
        """Проверяет обязательные поля адреса."""
        address = party.address
        if address is None:
            result.add_error(f"{role}: не указан адрес")
            return

        index = (address.index or "").strip()
        if not index:
            result.add_error(f"{role}: не указан индекс")
        elif not (index.isdigit() and len(index) == 6):
            result.add_error(f"{role}: индекс должен быть 6 цифр")

        region_code = (address.region_code or "").strip()
        if not region_code:
            result.add_error(f"{role}: не указан код региона")
        elif not (
            region_code.isdigit() and len(region_code) == 2
        ):
            result.add_error(
                f"{role}: код региона должен быть 2 цифры"
            )

        if not (address.region_name or "").strip():
            result.add_error(f"{role}: не указан регион")

    @classmethod
    def _validate_signer(cls, signer: Signer,
                         result: DocumentValidationResult) -> None:
        """Проверяет подписанта."""
        if signer is None:
            result.add_error("Подписант не передан")
            return
        if not (getattr(signer, "name", "") or "").strip():
            result.add_error("Подписант: не указано ФИО")

    @classmethod
    def _validate_items(cls, items: list[DocumentItem],
                        header: DocumentHeader,
                        result: DocumentValidationResult) -> None:
        """Проверяет строки товара."""
        if not items:
            result.add_error("Документ не содержит строк товара")
            return

        for index, item in enumerate(items, start=1):
            prefix = f"Строка {index}"
            cls._validate_item(item, prefix, header, result)

    @classmethod
    def _validate_item(cls, item: DocumentItem, prefix: str,
                       header: DocumentHeader,
                       result: DocumentValidationResult) -> None:
        """Проверяет одну строку товара."""
        if item is None:
            result.add_error(f"{prefix}: строка не передана")
            return

        if not (item.name or "").strip():
            result.add_error(f"{prefix}: не указано наименование")

        if item.vat_rate not in cls.ALLOWED_VAT_RATES:
            result.add_error(
                f"{prefix}: недопустимая ставка НДС "
                f"{item.vat_rate!r}"
            )

        if item.kizs:
            cls._validate_kizs(item, prefix, result)
            if item.quantity is not None:
                if item.quantity != Decimal(len(item.kizs)):
                    result.add_error(
                        f"{prefix}: количество товара "
                        f"({item.quantity}) не равно количеству "
                        f"КИЗов ({len(item.kizs)})"
                    )
        else:
            if item.quantity is None:
                result.add_error(
                    f"{prefix}: без КИЗ не указано количество"
                )
            elif item.quantity <= 0:
                result.add_error(
                    f"{prefix}: количество должно быть больше 0"
                )

        if item.price is None or item.price <= 0:
            result.add_warning(
                f"{prefix}: цена не задана, будет резервная "
                f"20–50"
            )

        if not (item.okei or "").strip():
            result.add_warning(
                f"{prefix}: не указан ОКЕИ, будет 796"
            )

    @classmethod
    def _validate_kizs(cls, item: DocumentItem, prefix: str,
                       result: DocumentValidationResult) -> None:
        """Проверяет все КИЗы строки."""
        seen = set()
        for kiz in item.kizs:
            text = (kiz or "").strip()
            if not text:
                result.add_error(f"{prefix}: пустой КИЗ")
                continue
            if text in seen:
                result.add_warning(
                    f"{prefix}: дубликат КИЗа {text}"
                )
                continue
            seen.add(text)
            storage = KizUtils.clean_kiz_for_storage(
                text, logger=None,
            )
            if not storage:
                result.add_error(
                    f"{prefix}: невалидный КИЗ {text}"
                )