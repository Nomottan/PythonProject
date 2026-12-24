"""Базовая строка Excel и представления строк продаж и возвратов."""

from dataclasses import dataclass

from .excel_worker import ExcelWorker


class ExcelRow:
    """База для dataclass'ов, читаемых из строки Excel.

    Роль:
        Единая точка чтения строк Excel в типизированные
        dataclass'ы-наследники. Наследники задают раскладку
        столбцов (_COLUMNS), минимальную длину строки
        (_MIN_COLUMNS) и обязательные непустые поля (_REQUIRED);
        логика чтения — в этом классе.

    ВНИМАНИЕ: атрибуты класса _COLUMNS, _MIN_COLUMNS, _REQUIRED
    заданы без аннотаций. Аннотация превратила бы их в поля
    @dataclass-наследника и сломала бы порядок аргументов.
    """

    _COLUMNS = {}         # {имя_поля: 0-based индекс}
    _MIN_COLUMNS = 0      # минимальная длина строки
    _REQUIRED = ()        # обязательные поля

    @classmethod
    def from_row(cls, row: tuple):
        """Создаёт экземпляр из строки Excel.

        Вход: row — кортеж значений.

        Выход:
            Экземпляр класса-наследника; None, если строка
            короче _MIN_COLUMNS или не заполнено обязательное
            поле.

        Роль:
            Единая точка чтения: проверяет длину, читает поля
            по _COLUMNS, валидирует _REQUIRED, создаёт экземпляр
            через cls(**values).
        """
        if len(row) < cls._MIN_COLUMNS:
            return None

        return cls.from_mapping(ExcelWorker.extract_row(row, cls._COLUMNS))

    @classmethod
    def from_mapping(cls, data):
        """Создаёт строку из полей, уже сопоставленных по заголовкам."""
        values = {field: ExcelWorker.to_str(data.get(field)) for field in cls._COLUMNS}
        for field in cls._REQUIRED:
            if not values.get(field):
                return None

        return cls(**values)


@dataclass
class PreFinalRow(ExcelRow):
    """Одна строка предитогового файла ЧЗ МП.

    Роль:
        Типизированное представление строки листа «предитоговый
        файл продавца». Заменяет набор магических индексов
        row[1] / row[5] / row[6] / row[11] именованными полями.
        Используется GenerateSalesService при построении файлов
        продаж между продавцами.

    Поля:
        kiz — полный КИЗ из столбца B.
        owner_company — компания-владелец КИЗа из столбца L.
        brand — бренд товара из столбца G.
        product_name — наименование продукта из столбца F.
    """
    kiz: str
    owner_company: str
    brand: str
    product_name: str

    _COLUMNS = {
        "kiz": 1,
        "product_name": 5,
        "brand": 6,
        "owner_company": 11,
    }
    _MIN_COLUMNS = 12
    _REQUIRED = ("kiz", "owner_company")

@dataclass
class ReturnsRow(ExcelRow):
    """Одна строка файла возвратов.

    Роль:
        Типизированное представление строки файла «Возвраты_{date}.xlsx»
        (тот, что создаётся ReturnsPreparationService). Заменяет набор
        магических индексов row[0] / row[1] / row[2] / row[3] / row[5]
        именованными полями. Используется ReturnsTransferReader при
        подготовке передач КИЗов между продавцами.

    Поля:
        kiz — полный КИЗ из столбца A.
        status — статус операции из столбца B (например, «ВЫБЫЛ»).
        product_name — наименование продукта из столбца C.
        brand — бренд товара из столбца D.
        owner_company — компания-владелец КИЗа из столбца F.

    Примечание:
        Столбец E (индекс row[4]) в файле есть, но в этом dataclass
        намеренно не включается: он не используется ни одним
        сценарием. Оставлен в исходном файле и в списке
        перечне полей возвратов — потери данных нет.
    """
    kiz: str
    status: str
    product_name: str
    brand: str
    owner_company: str

    _COLUMNS = {
        "kiz": 0,
        "status": 1,
        "product_name": 2,
        "brand": 3,
        "owner_company": 5,
    }
    _MIN_COLUMNS = 6
    _REQUIRED = ("kiz",)
