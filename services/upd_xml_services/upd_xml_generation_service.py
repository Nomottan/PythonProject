"""
Сервис генерации УПД.

Содержит:
    UpdGenerationRequest — входные параметры генерации.
    UpdGenerationServiceResult — статус, ошибки, pipeline.
    UpdXmlGenerationService — сборка заголовка, очистка GLN,
                              вызов UpdXmlPipeline и commit счётчика.

Роль в программе:
    Вызывается из UpdXMLWindow после финального окна.
    Сервис не импортирует UI. Статусы и info отправляются
    в окно через callbacks.
"""

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

from models.document_models import (
    BasisData,
    DocumentHeader,
    DocumentItem,
    ShipmentProof,
)
from utils.documents.document_adapters import DocumentAdapters
from utils.documents.upd_number_generator import UpdNumberGenerator
from utils.documents.upd_xml_pipeline import (
    PipelineResult,
    UpdXmlPipeline,
)

@dataclass
class UpdGenerationRequest:
    """Входные параметры генерации УПД.

    Поля:
        function — СЧФ, СЧФДОП или ДОП.
        number — номер документа.
        date — дата документа в формате ДД.ММ.ГГГГ.
        naim_dok_opr — НаимДокОпр.
        dop_sv_fhzh1_code — код СпОбстФДОП.
        proof_name, proof_number, proof_date — документ об отгрузке.
        require_seller_gln — оставлять GLN у продавца.
        is_correction — True, если это исправление.
        correction_number — номер исправления.
        currency_code, currency_name — валюта.
        basis — документ основания.
        seller, seller_shipping, buyer, buyer_shipping, signer —
            исходные Seller/Counterparty/Signer.
        items — готовые строки DocumentItem.
        output_dir — папка для XML.
        strategy — стратегия имени файла для writer.
        user_name — имя для стратегии user.
        overwrite — писать поверх существующего файла.
        number_generator — UpdNumberGenerator или None.
        number_date — дата, по которой был получен номер.
        logs_dir — папка логов.
        status_callback — callback статуса в окно.
        info_callback — callback info в окно.
    """

    function: str
    number: str
    date: str
    naim_dok_opr: str = ""
    dop_sv_fhzh1_code: str = ""
    proof_name: str = ""
    proof_number: str = ""
    proof_date: str = ""
    require_seller_gln: bool = False
    is_correction: bool = False
    correction_number: str = ""
    currency_code: str = "643"
    currency_name: str = "Российский рубль"
    basis: Optional[BasisData] = None
    seller: Optional[object] = None
    seller_shipping: Optional[object] = None
    buyer: Optional[object] = None
    buyer_shipping: Optional[object] = None
    signer: Optional[object] = None
    items: list[DocumentItem] = field(default_factory=list)
    output_dir: str = ""
    strategy: str = ""
    user_name: str = ""
    overwrite: bool = False
    number_generator: Optional[UpdNumberGenerator] = None
    number_date: Optional[datetime] = None
    logs_dir: str = ""
    status_callback: Optional[Callable[[str], None]] = None
    info_callback: Optional[Callable[[str], None]] = None

@dataclass
class UpdGenerationServiceResult:
    """Результат генерации УПД.

    Поля:
        status — ok или error.
        error — текст ошибки.
        validation_errors — ошибки валидатора.
        validation_warnings — предупреждения валидатора.
        pipeline_result — полный результат pipeline.
    """

    status: str = "error"
    error: str = ""
    validation_errors: list[str] = field(default_factory=list)
    validation_warnings: list[str] = field(default_factory=list)
    pipeline_result: Optional[PipelineResult] = None

class UpdXmlGenerationService:
    """Тонкий оркестратор генерации УПД."""

    def __init__(self, log_manager_v2):
        """Конструктор.

        Вход:
            log_manager_v2 — LogManagerV2 или None.
        """
        self._log_manager_v2 = log_manager_v2

    def generate(self, request: UpdGenerationRequest
                 ) -> UpdGenerationServiceResult:
        """Генерирует УПД по готовым данным.

        Вход:
            request — UpdGenerationRequest.

        Выход:
            UpdGenerationServiceResult.
        """
        logger = self._create_logger(request)
        self._debug(
            logger,
            "UpdXmlGenerationService.generate: старт, "
            f"function={request.function!r}, "
            f"number={request.number!r}, "
            f"items={len(request.items)}",
        )
        self._report(logger, "=== Генерация УПД ===")
        self._report(logger, "1. Проверка входных параметров")
        self._status(request, logger, "Подготовка УПД")

        error = self._validate_request(request, logger)
        if error:
            return self._fail(request, logger, error)

        self._report(
            logger,
            "1.1 Параметры корректны: "
            f"функция={request.function}, "
            f"номер={request.number}, "
            f"дата={request.date}, "
            f"строк={len(request.items)}, "
            f"папка={request.output_dir}",
        )

        if request.is_correction:
            return self._fail(
                request, logger,
                "Исправление УПД пока не поддержано сборщиком",
            )

        try:
            self._report(logger, "2. Преобразование сторон")
            seller_party = DocumentAdapters.to_party(
                request.seller, logger=logger,
            )
            buyer_party = DocumentAdapters.to_party(
                request.buyer, logger=logger,
            )
            seller_shipping_party = (
                DocumentAdapters.to_party(
                    request.seller_shipping, logger=logger,
                )
                if request.seller_shipping is not None else None
            )
            buyer_shipping_party = (
                DocumentAdapters.to_party(
                    request.buyer_shipping, logger=logger,
                )
                if request.buyer_shipping is not None else None
            )
        except Exception as error_value:
            return self._fail(
                request, logger,
                f"Не удалось преобразовать стороны: {error_value}",
            )

        self._report(
            logger,
            "2.1 Стороны преобразованы: "
            f"продавец={seller_party.legal_name}, "
            f"покупатель={buyer_party.legal_name}, "
            f"грузоотправитель="
            f"{(seller_shipping_party.legal_name if seller_shipping_party else 'он же')}, "
            f"грузополучатель="
            f"{(buyer_shipping_party.legal_name if buyer_shipping_party else 'он же')}, "
            f"подписант={getattr(request.signer, 'name', '')}",
        )
        self._report(logger, "3. Очистка GLN")
        seller_party.gln = (
            seller_party.gln if request.require_seller_gln else ""
        )
        buyer_party.gln = ""
        if seller_shipping_party is not None:
            seller_shipping_party.gln = ""
        if buyer_shipping_party is not None:
            buyer_shipping_party.gln = ""

        self._report(
            logger,
            "3.1 GLN: "
            f"продавец={seller_party.gln or 'пусто'}, "
            f"покупатель=пусто, "
            f"грузоотправитель=пусто, "
            f"грузополучатель=пусто, "
            f"require_seller_gln={request.require_seller_gln}",
        )
        shipment_proof = self._build_shipment_proof(request, logger)
        self._report(logger, "4. Сборка заголовка")
        match request.function:
            case "СЧФ":
                include_transfer = False
                include_naim_dok_opr = False
                dop_sv_fhzh1_code = ""
            case "СЧФДОП" | "ДОП":
                include_transfer = True
                include_naim_dok_opr = True
                dop_sv_fhzh1_code = request.dop_sv_fhzh1_code
            case _:
                return self._fail(
                    request, logger,
                    f"Неизвестная функция УПД: "
                    f"{request.function!r}",
                )

        header = DocumentHeader(
            function=request.function,
            number=request.number,
            date=request.date,
            naim_dok_opr=request.naim_dok_opr,
            basis=request.basis,
            shipment_proof=shipment_proof,
            currency_code=request.currency_code,
            currency_name=request.currency_name,
            include_transfer=include_transfer,
            include_sender_shipping=True,
            include_receiver_shipping=True,
            include_naim_dok_opr=include_naim_dok_opr,
            dop_sv_fhzh1_code=dop_sv_fhzh1_code,
        )
        self._report(
            logger,
            "4.1 Заголовок собран: "
            f"функция={header.function}, "
            f"номер={header.number}, "
            f"дата={header.date}, "
            f"валюта={header.currency_code}/{header.currency_name}, "
            f"СпОбстФДОП={header.dop_sv_fhzh1_code or 'нет'}, "
            f"СвПродПер={header.include_transfer}, "
            f"ГрузОт={header.include_sender_shipping}, "
            f"ГрузПолуч={header.include_receiver_shipping}, "
            f"НаимДокОпр={header.include_naim_dok_opr}",
        )
        self._report(
            logger,
            "5. Проверка, сборка и запись XML",
        )
        self._status(
            request, logger,
            "Проверка и сборка XML",
        )
        pipeline_result = UpdXmlPipeline.run(
            header=header,
            seller=seller_party,
            buyer=buyer_party,
            signer=request.signer,
            items=request.items,
            output_dir=request.output_dir,
            strategy=request.strategy,
            user_name=request.user_name,
            seller_shipping=seller_shipping_party,
            buyer_shipping=buyer_shipping_party,
            require_seller_gln=request.require_seller_gln,
            overwrite=request.overwrite,
            logger=logger,
        )
        self._report(
            logger,
            "5.1 Pipeline: "
            f"успех={pipeline_result.is_success}, "
            f"ошибок валидации="
            f"{len(pipeline_result.validation.errors)}, "
            f"предупреждений="
            f"{len(pipeline_result.validation.warnings)}, "
            f"ошибка сборки="
            f"{pipeline_result.build.error or 'нет'}, "
            f"ошибка записи="
            f"{pipeline_result.write.error or 'нет'}",
        )
        if not pipeline_result.is_success:
            error_text = self._pipeline_error(
                pipeline_result, logger,
            )
            self._critical(
                request, logger,
                f"УПД не сформирован: {error_text}",
            )
            self._info(
                request, logger,
                "\nУПД не сформирован:\n"
                f"  Функция: {request.function}\n"
                f"  Номер:   {request.number}\n"
                f"  Дата:    {request.date}\n"
                f"  Ошибка:  {error_text}\n"
                f"  Ошибок валидации: "
                f"{len(pipeline_result.validation.errors)}\n"
                f"  Предупреждений: "
                f"{len(pipeline_result.validation.warnings)}\n"
            )
            return UpdGenerationServiceResult(
                status="error",
                error=error_text,
                validation_errors=list(
                    pipeline_result.validation.errors
                ),
                validation_warnings=list(
                    pipeline_result.validation.warnings
                ),
                pipeline_result=pipeline_result,
            )
        self._report(logger, "6. Повышение счётчика")
        if request.number_generator is not None:
            try:
                request.number_generator.commit(
                    function=request.function,
                    seller_inn=getattr(request.seller, "inn", "") or "",
                    buyer_inn=getattr(request.buyer, "inn", "") or "",
                    date=request.number_date or datetime.now(),
                )
            except Exception as error_value:
                return self._fail(
                    request, logger,
                    f"XML записан, но счётчик не повышен: "
                    f"{error_value}",
                )
            self._report(
                logger,
                "6.1 Счётчик повышен: "
                f"номер={request.number}, "
                f"ИНН продавца="
                f"{getattr(request.seller, 'inn', '')}, "
                f"ИНН покупателя="
                f"{getattr(request.buyer, 'inn', '')}",
            )
        self._status(request, logger, "УПД сформирован")
        self._info(
            request, logger,
            "\nУПД сформирован:\n"
            f"  Функция: {request.function}\n"
            f"  Номер:   {request.number}\n"
            f"  Дата:    {request.date}\n"
            f"  Строк:   {len(request.items)}\n"
            f"  Предупреждений: "
            f"{len(pipeline_result.validation.warnings)}\n"
        )
        self._report(logger, "=== Генерация УПД завершена ===")
        self._debug(
            logger,
            "UpdXmlGenerationService.generate: выход status=ok",
        )
        return UpdGenerationServiceResult(
            status="ok",
            validation_warnings=list(
                pipeline_result.validation.warnings
            ),
            pipeline_result=pipeline_result,
        )

    # ---------- Приватные помощники ----------

    def _create_logger(self, request: UpdGenerationRequest):
        """Создаёт LoggerV2 для сервиса."""
        if self._log_manager_v2 is None:
            return None

        work_folder = Path(
            request.logs_dir or request.output_dir or "."
        )
        logger = self._log_manager_v2.create_logger_v2(
            source=(
                "UpdXmlGenerationService."
                "upd_xml_generation_service"
            ),
            domain="upd_xml",
            work_folder=work_folder,
            log_filename="log_упд_xml.txt",
        )
        if logger is not None:
            logger.debug(
                "UpdXmlGenerationService._create_logger: "
                f"work_folder={str(work_folder)!r}"
            )
        return logger

    @staticmethod
    def _validate_request(request: UpdGenerationRequest,
                          logger=None) -> str:
        """Проверяет обязательные входные параметры."""
        error = ""

        if not (request.function or "").strip():
            error = "Не указана функция УПД"
        elif not (request.number or "").strip():
            error = "Не указан номер документа"
        elif not (request.date or "").strip():
            error = "Не указана дата документа"
        elif request.seller is None:
            error = "Не передан продавец"
        elif request.buyer is None:
            error = "Не передан покупатель"
        elif request.signer is None:
            error = "Не передан подписант"
        elif not request.items:
            error = "Нет строк товара"
        elif not (request.output_dir or "").strip():
            error = "Не указана папка для XML"
        elif not (request.strategy or "").strip():
            error = "Не указана стратегия имени файла"

        if logger is not None:
            logger.debug(
                "UpdXmlGenerationService._validate_request: "
                f"выход error={error!r}"
            )
        return error

    @staticmethod
    def _build_shipment_proof(
            request: UpdGenerationRequest,
            logger=None,
    ) -> Optional[ShipmentProof]:
        """Собирает документ об отгрузке для СЧФДОП/ДОП."""
        if logger is not None:
            logger.debug(
                "UpdXmlGenerationService._build_shipment_proof: "
                f"вход function={request.function!r}, "
                f"name={request.proof_name!r}, "
                f"number={request.proof_number!r}, "
                f"date={request.proof_date!r}"
            )

        match request.function:
            case "СЧФ":
                result = None
            case "СЧФДОП" | "ДОП":
                if not (request.proof_name or "").strip():
                    result = None
                else:
                    result = ShipmentProof(
                        name=request.proof_name.strip(),
                        number=(
                                request.proof_number or ""
                        ).strip(),
                        date=(
                                request.proof_date or ""
                        ).strip(),
                    )
            case _:
                result = None

        if logger is not None:
            logger.debug(
                "UpdXmlGenerationService._build_shipment_proof: "
                f"выход {result!r}"
            )
        return result

    @staticmethod
    def _pipeline_error(result: PipelineResult,
                        logger=None) -> str:
        """Возвращает первую доступную ошибку pipeline."""
        if result.validation.errors:
            error = "; ".join(result.validation.errors)
        elif result.build.error:
            error = result.build.error
        elif result.write.error:
            error = result.write.error
        else:
            error = "Неизвестная ошибка"

        if logger is not None:
            logger.debug(
                "UpdXmlGenerationService._pipeline_error: "
                f"выход {error!r}"
            )
        return error

    def _fail(self, request: UpdGenerationRequest, logger,
              message: str) -> UpdGenerationServiceResult:
        """Логирует critical и возвращает ошибку."""
        self._critical(request, logger, message)
        return UpdGenerationServiceResult(
            status="error",
            error=message,
        )

    @staticmethod
    def _status(request: UpdGenerationRequest, logger,
                message: str) -> None:
        """Пишет status в лог и окно."""
        if logger is not None:
            logger.status(message)
        if request.status_callback is not None:
            request.status_callback(message)

    @staticmethod
    def _info(request: UpdGenerationRequest, logger,
              message: str) -> None:
        """Пишет info в лог и окно."""
        if logger is not None:
            logger.info(message)
        if request.info_callback is not None:
            request.info_callback(message)

    @staticmethod
    def _critical(request: UpdGenerationRequest, logger,
                  message: str) -> None:
        """Пишет report и critical в лог, статус — в окно."""
        if logger is not None:
            logger.report(f"Остановка: {message}")
            logger.critical(
                message, can_influence=False,
            )
        if request.status_callback is not None:
            request.status_callback(f"Ошибка: {message}")

    @staticmethod
    def _report(logger, message: str) -> None:
        """Пишет пошаговый report в текстовый лог."""
        if logger is not None:
            logger.report(message)


    @staticmethod
    def _debug(logger, message: str) -> None:
        """Пишет debug, если логгер передан."""
        if logger is not None:
            logger.debug(message)