"""
Запись XML УПД/счёта-фактуры.

Содержит:
    WriteResult — path и error.
    UpdXmlWriter — четыре стратегии имени, уникальный путь,
                   запись через XmlUtils.save.

Роль в программе:
    Билдер возвращает XML-строку, writer решает, как назвать файл
    и куда записать. Ошибки I/O возвращаются в WriteResult,
    исключения наружу не пробрасываются.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from models.document_models import DocumentParty
from utils.text_utils import TextUtils
from utils.xml_utils import XmlUtils

@dataclass
class WriteResult:
    """Результат записи XML.

    Поля:
        path — фактический путь файла или None при ошибке.
        error — текст ошибки или пустая строка.
    """

    path: Optional[Path] = None
    error: str = ""

    @property
    def is_success(self) -> bool:
        """True, если файл записан."""
        return not self.error and self.path is not None

class UpdXmlWriter:
    """Запись XML и стратегии имени файла."""

    STRATEGY_SALES = "sales"
    STRATEGY_LONG = "long"
    STRATEGY_USER = "user"
    STRATEGY_SOURCE = "source"

    @staticmethod
    def sales_name(seller: DocumentParty,
                   buyer: DocumentParty) -> str:
        """Имя как у файла продаж.

        Формат:
            {продавец} - {покупатель} _ {ИНН покупателя}.xml

        Вход:
            seller — продавец.
            buyer — покупатель.

        Выход:
            Имя файла с .xml.
        """
        safe_from = TextUtils.sanitize_filename(seller.legal_name)
        safe_to = TextUtils.sanitize_filename(buyer.legal_name)
        return f"{safe_from} - {safe_to} _ {buyer.inn}.xml"

    @staticmethod
    def long_name(id_file: str) -> str:
        """Длинное имя на основе ИдФайл.

        Вход:
            id_file — значение ИдФайл.

        Выход:
            Имя файла с .xml.

        Роль:
            Сам ИдФайл формирует билдер. Writer не дублирует
            логику INN/KPP/UUID/N2-N7.
        """
        value = (id_file or "").strip()
        if not value:
            raise ValueError("Пустой ИдФайл для имени XML")
        return UpdXmlWriter.ensure_xml_extension(value)

    @staticmethod
    def user_name(name: str) -> str:
        """Пользовательское имя.

        Вход:
            name — имя, введённое пользователем.

        Выход:
            Имя с .xml. Если расширение уже .xml — не дублируется.
        """
        value = (name or "").strip()
        if not value:
            raise ValueError("Пустое пользовательское имя XML")
        return UpdXmlWriter.ensure_xml_extension(value)

    @staticmethod
    def source_name(source_path) -> str:
        """Имя на основе исходного файла.

        Вход:
            source_path — путь к обрабатываемому файлу.

        Выход:
            stem исходного файла + .xml.
        """
        if source_path is None:
            raise ValueError("Не передан исходный файл")
        return f"{Path(source_path).stem}.xml"

    @classmethod
    def resolve_name(cls, strategy: str,
                     seller: DocumentParty,
                     buyer: DocumentParty,
                     id_file: str = "",
                     user_name: str = "",
                     source_path=None,
                     logger=None) -> str:
        """Возвращает имя файла по стратегии.

        Вход:
            strategy — sales / long / user / source.
            seller — продавец.
            buyer — покупатель.
            id_file — значение ИдФайл для long.
            user_name — имя для user.
            source_path — исходный файл для source.
            logger — LoggerV2 или None.

        Выход:
            Имя файла с .xml.

        Роль:
            Единая точка выбора стратегии. Неизвестная стратегия —
            ValueError.
        """
        if logger is not None:
            logger.debug(
                "UpdXmlWriter.resolve_name: вход "
                f"strategy={strategy!r}, "
                f"seller={seller.legal_name!r}, "
                f"buyer={buyer.legal_name!r}, "
                f"id_file={id_file!r}, "
                f"user_name={user_name!r}, "
                f"source_path={source_path!r}"
            )

        match strategy:
            case cls.STRATEGY_SALES:
                name = cls.sales_name(seller, buyer)
            case cls.STRATEGY_LONG:
                name = cls.long_name(id_file)
            case cls.STRATEGY_USER:
                name = cls.user_name(user_name)
            case cls.STRATEGY_SOURCE:
                name = cls.source_name(source_path)
            case _:
                raise ValueError(
                    f"Неизвестная стратегия имени XML: {strategy!r}"
                )

        if logger is not None:
            logger.debug(
                "UpdXmlWriter.resolve_name: выход "
                f"name={name!r}"
            )
        return name

    @staticmethod
    def ensure_xml_extension(name: str) -> str:
        """Добавляет .xml, если расширения нет.

        Вход:
            name — имя файла.

        Выход:
            Имя с .xml. Если уже заканчивается на .xml
            в любом регистре — возвращается как есть.
        """
        if name.lower().endswith(".xml"):
            return name
        return f"{name}.xml"

    @staticmethod
    def make_unique_path(path) -> Path:
        """Добавляет _1, _2, если файл существует.

        Вход:
            path — желаемый путь.

        Выход:
            Свободный Path.
        """
        path_obj = Path(path)
        if not path_obj.exists():
            return path_obj

        parent = path_obj.parent
        stem = path_obj.stem
        suffix = path_obj.suffix
        counter = 1
        while True:
            candidate = parent / f"{stem}_{counter}{suffix}"
            if not candidate.exists():
                return candidate
            counter += 1

    @classmethod
    def write(cls, xml_string: str, path,
              overwrite: bool = False,
              logger=None) -> WriteResult:
        """Пишет XML в файл.

        Вход:
            xml_string — строка из UpdXmlBuilder.
            path — путь к файлу.
            overwrite — True: писать поверх; False: добавить
                        _1, _2 при существующем файле.
            logger — LoggerV2 или None.
        Выход:
            WriteResult.

        Роль:
            Единственная точка записи XML. Ошибки I/O
            возвращаются в WriteResult.
        """
        if logger is not None:
            logger.debug(
                "UpdXmlWriter.write: вход "
                f"path={str(path)!r}, "
                f"xml_length={len(xml_string)}, "
                f"overwrite={overwrite}"
            )

        try:
            target = Path(path)
            if not overwrite:
                target = cls.make_unique_path(target)
            XmlUtils.save(xml_string, target)
            if logger is not None:
                logger.debug(
                    "UpdXmlWriter.write: выход "
                    f"path={str(target)!r}"
                )
            return WriteResult(path=target)
        except Exception as error:
            if logger is not None:
                logger.critical(
                    f"UpdXmlWriter.write: ошибка записи: {error}",
                    can_influence=False,
                )
            return WriteResult(error=str(error))