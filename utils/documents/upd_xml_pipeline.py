"""
Чистая связка проверки, сборки и записи XML.

Содержит:
    PipelineResult — validation, build, write.
    UpdXmlPipeline — run: validator -> builder -> writer.

Роль в программе:
    Сервис формирования УПД вызывает один метод run и получает
    полный результат. Если валидация не прошла, XML не строится
    и файл не пишется. Если сборка упала, файл не пишется.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from models.document_models import DocumentHeader, DocumentItem, DocumentParty
from models.models import Signer
from utils.documents.document_validator import (
    DocumentValidationResult, DocumentValidator,
)
from utils.documents.upd_xml_builder import BuildResult, UpdXmlBuilder
from utils.documents.upd_xml_writer import UpdXmlWriter, WriteResult

@dataclass
class PipelineResult:
    """Полный результат конвейера.

    Поля:
        validation — результат проверки документа.
        build — результат сборки XML.
        write — результат записи файла.
    """

    validation: DocumentValidationResult = field(
        default_factory=DocumentValidationResult,
    )
    build: BuildResult = field(default_factory=BuildResult)
    write: WriteResult = field(default_factory=WriteResult)

    @property
    def is_success(self) -> bool:
        """True, если валидация, сборка и запись успешны."""
        return (
            self.validation.is_valid
            and self.build.is_success
            and self.write.is_success
        )

class UpdXmlPipeline:
    """Проверка, сборка и запись XML одной операцией."""

    @classmethod
    def run(cls, header: DocumentHeader,
            seller: DocumentParty,
            buyer: DocumentParty,
            signer: Signer,
            items: list[DocumentItem],
            output_dir,
            strategy: str,
            id_file: str = "",
            user_name: str = "",
            source_path=None,
            seller_shipping: Optional[DocumentParty] = None,
            buyer_shipping: Optional[DocumentParty] = None,
            require_seller_gln: bool = False,
            overwrite: bool = False,
            logger=None) -> PipelineResult:
        """Выполняет полный цикл.

        Вход:
            header — заголовок документа.
            seller — продавец.
            buyer — покупатель.
            signer — подписант.
            items — строки товара.
            output_dir — папка для XML.
            strategy — sales / long / user / source.
            id_file — значение ИдФайл для стратегии long.
                      Если пусто, pipeline строит его сам
                      через UpdXmlBuilder.build_id_file.
            user_name — имя для стратегии user.
            source_path — исходный файл для стратегии source.
            seller_shipping — грузоотправитель или None.
            buyer_shipping — грузополучатель или None.
            require_seller_gln — требовать GLN у ООО-продавца.
            overwrite — писать поверх существующего файла.
            logger — LoggerV2 или None.

        Выход:
            PipelineResult.

        Роль:
            Валидация всегда первая. При ошибках XML не строится
            и файл не пишется. Стратегия long требует готовый
            id_file от вызывающего кода.
        """
        result = PipelineResult()
        cls._debug(
            logger,
            f"UpdXmlPipeline.run: старт, function={header.function!r}, "
            f"number={header.number!r}, strategy={strategy!r}, "
            f"output_dir={output_dir}, "
            f"items={len(items)}, overwrite={overwrite}",
        )

        result.validation = DocumentValidator.validate(
            header=header,
            seller=seller,
            buyer=buyer,
            signer=signer,
            items=items,
            seller_shipping=seller_shipping,
            buyer_shipping=buyer_shipping,
            require_seller_gln=require_seller_gln,
            logger=logger,
        )
        cls._debug(
            logger,
            f"UpdXmlPipeline: validation errors="
            f"{len(result.validation.errors)}, "
            f"warnings={len(result.validation.warnings)}",
        )
        if not result.validation.is_valid:
            cls._debug(
                logger,
                "UpdXmlPipeline: валидация не прошла, "
                "сборка и запись отменены",
            )
            result.build = BuildResult(
                error="Документ не прошёл валидацию",
            )
            result.write = WriteResult(
                error="Запись не выполнена: документ невалиден",
            )
            return result

        cls._debug(logger, "UpdXmlPipeline: сборка XML")
        result.build = UpdXmlBuilder.build(
            header=header,
            seller=seller,
            buyer=buyer,
            signer=signer,
            items=items,
            seller_shipping=seller_shipping,
            buyer_shipping=buyer_shipping,
        )
        if not result.build.is_success:
            cls._critical(
                logger,
                f"UpdXmlPipeline: ошибка сборки XML: "
                f"{result.build.error}",
            )
            result.write = WriteResult(
                error="Запись не выполнена: ошибка сборки XML",
            )
            return result
        cls._debug(
            logger,
            f"UpdXmlPipeline: XML собран, "
            f"длина={len(result.build.xml_string)}",
        )

        if (
                strategy == UpdXmlWriter.STRATEGY_LONG
                and not (id_file or "").strip()
        ):
            has_kiz = any(item.kizs for item in items)
            id_file = UpdXmlBuilder.build_id_file(
                header=header,
                seller=seller,
                buyer=buyer,
                has_kiz=has_kiz,
            )
            cls._debug(
                logger,
                f"UpdXmlPipeline: ИдФайл построен, "
                f"has_kiz={has_kiz}",
            )

        try:
            file_name = UpdXmlWriter.resolve_name(
                strategy=strategy,
                seller=seller,
                buyer=buyer,
                id_file=id_file,
                user_name=user_name,
                source_path=source_path,
                logger=logger,
            )
        except Exception as error:
            cls._critical(
                logger,
                f"UpdXmlPipeline: ошибка имени файла: {error}",
            )
            result.write = WriteResult(error=str(error))
            return result
        cls._debug(
            logger,
            f"UpdXmlPipeline: имя файла {file_name!r}",
        )

        target_path = Path(output_dir) / file_name
        cls._debug(
            logger,
            f"UpdXmlPipeline: запись в {target_path}",
        )
        result.write = UpdXmlWriter.write(
            xml_string=result.build.xml_string,
            path=target_path,
            overwrite=overwrite,
            logger=logger,
        )
        if result.write.is_success:
            cls._debug(
                logger,
                f"UpdXmlPipeline: запись успешна, "
                f"path={target_path}",
            )
        else:
            cls._critical(
                logger,
                f"UpdXmlPipeline: ошибка записи: "
                f"{result.write.error}",
            )
        cls._debug(
            logger,
            f"UpdXmlPipeline: завершён, "
            f"is_success={result.is_success}",
        )
        return result

    @staticmethod
    def _debug(logger, message: str) -> None:
        """Пишет debug, если логгер передан."""
        if logger is not None:
            logger.debug(message)

    @staticmethod
    def _critical(logger, message: str) -> None:
        """Пишет critical, если логгер передан."""
        if logger is not None:
            logger.critical(
                message, can_influence=False,
            )