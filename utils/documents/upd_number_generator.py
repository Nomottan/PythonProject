"""
Генератор номера документа УПД.

Содержит UpdNumberGenerator — чтение и запись вложенного
JSON-счётчика, формирование номера по правилу:

    1     — квартал текущей даты;
    2-3   — две последние цифры года текущей даты;
    4-6   — последние три цифры ИНН отправителя;
    7-9   — последние три цифры ИНН получателя;
    10    — тип документа: 1=СЧФ, 2=СЧФДОП, 3=ДОП;
    11-13 — трёхзначный инкрементальный счётчик с 000.

Роль в программе:
    UpdXMLWindow берёт номер через peek до генерации XML.
    После успешной записи вызывает commit — счётчик повышается,
    прошлые кварталы и годы очищаются.
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Optional

class UpdNumberGenerator:
    """Генератор номера УПД с JSON-счётчиком.

    Роль:
        Не зависит от UI и XML. Хранит вложенный словарь:
        {квартал: {год: {ИННотпр3: {ИННпол3: {тип: счётчик}}}}}.
    """

    COUNTER_MAX = 999
    TYPE_DIGITS = {
        "СЧФ": "1",
        "СЧФДОП": "2",
        "ДОП": "3",
    }

    def __init__(self, storage_path: Path, logger=None):
        """Конструктор.

        Вход:
            storage_path — путь к JSON-файлу счётчиков.
            logger — LoggerV2 или None.
        """
        self._storage_path = Path(storage_path)
        self._logger = logger

    def peek(self, function: str, seller_inn: str,
             buyer_inn: str, date: datetime) -> str:
        """Возвращает следующий номер без повышения счётчика.

        Вход:
            function — СЧФ, СЧФДОП или ДОП.
            seller_inn — ИНН продавца.
            buyer_inn — ИНН покупателя.
            date — дата, по которой берутся квартал и год.

        Выход:
            Строка из 13 цифр.

        Роль:
            Вызывается до генерации XML. Если счётчик больше 999,
            пишет critical и поднимает RuntimeError.
        """
        data = self._load()
        key = self._build_key(function, seller_inn, buyer_inn, date)
        counter = self._get_counter(data, key)
        if counter > self.COUNTER_MAX:
            self._critical(
                f"Счётчик УПД переполнен: "
                f"{self._key_text(key)} = {counter}"
            )
            raise RuntimeError(
                "Счётчик УПД переполнен: больше 999 документов "
                "для текущего квартала, года, ИНН и типа"
            )
        number = self._format_number(key, counter)
        self._debug(f"UpdNumberGenerator.peek: {number}")
        return number

    def commit(self, function: str, seller_inn: str,
               buyer_inn: str, date: datetime) -> None:
        """Повышает счётчик после успешной записи XML.

        Вход:
            function — СЧФ, СЧФДОП или ДОП.
            seller_inn — ИНН продавца.
            buyer_inn — ИНН покупателя.
            date — дата, по которой берутся квартал и год.

        Роль:
            Вызывается только после успешной записи файла.
            После повышения очищает прошлые кварталы и годы.
        """
        data = self._load()
        key = self._build_key(function, seller_inn, buyer_inn, date)
        counter = self._get_counter(data, key)
        if counter > self.COUNTER_MAX:
            self._critical(
                f"Счётчик УПД переполнен при commit: "
                f"{self._key_text(key)} = {counter}"
            )
            raise RuntimeError(
                "Счётчик УПД переполнен: больше 999 документов"
            )

        self._set_counter(data, key, counter + 1)
        self._cleanup(data, key[0], key[1])
        self._save(data)
        self._debug(
            f"UpdNumberGenerator.commit: "
            f"{self._key_text(key)} -> {counter + 1}"
        )

    # ---------- Приватные помощники ----------

    def _build_key(self, function: str, seller_inn: str,
                   buyer_inn: str, date: datetime) -> tuple:
        """Собирает ключ счётчика."""
        type_digit = self.TYPE_DIGITS.get(function)
        if type_digit is None:
            self._critical(
                f"UpdNumberGenerator: неизвестная функция {function!r}"
            )
            raise ValueError(
                f"Неизвестная функция документа: {function!r}"
            )

        quarter = str((date.month - 1) // 3 + 1)
        year = date.strftime("%y")
        seller3 = self._last_three_digits(seller_inn)
        buyer3 = self._last_three_digits(buyer_inn)
        return quarter, year, seller3, buyer3, type_digit

    @staticmethod
    def _last_three_digits(value: str) -> str:
        """Возвращает последние три цифры или 000."""
        digits = "".join(
            char for char in (value or "") if char.isdigit()
        )
        if not digits:
            return "000"
        return digits[-3:].zfill(3)

    @staticmethod
    def _get_counter(data: dict, key: tuple) -> int:
        """Возвращает текущий счётчик по ключу."""
        quarter, year, seller3, buyer3, type_digit = key
        return (
            data.get(quarter, {})
            .get(year, {})
            .get(seller3, {})
            .get(buyer3, {})
            .get(type_digit, 0)
        )

    @staticmethod
    def _set_counter(data: dict, key: tuple, value: int) -> None:
        """Записывает счётчик по ключу."""
        quarter, year, seller3, buyer3, type_digit = key
        (
            data.setdefault(quarter, {})
            .setdefault(year, {})
            .setdefault(seller3, {})
            .setdefault(buyer3, {})
        )[type_digit] = value

    @staticmethod
    def _format_number(key: tuple, counter: int) -> str:
        """Собирает 13-значный номер."""
        quarter, year, seller3, buyer3, type_digit = key
        return (
            f"{quarter}{year}{seller3}{buyer3}"
            f"{type_digit}{counter:03d}"
        )

    @staticmethod
    def _key_text(key: tuple) -> str:
        """Возвращает текстовое представление ключа для лога."""
        quarter, year, seller3, buyer3, type_digit = key
        return (
            f"quarter={quarter}, year={year}, "
            f"seller3={seller3}, buyer3={buyer3}, "
            f"type={type_digit}"
        )

    @staticmethod
    def _cleanup(data: dict, quarter: str, year: str) -> None:
        """Оставляет только текущий квартал и текущий год."""
        for old_quarter in list(data.keys()):
            if old_quarter != quarter:
                del data[old_quarter]
                continue

            years = data[old_quarter]
            for old_year in list(years.keys()):
                if old_year != year:
                    del years[old_year]

    def _load(self) -> dict:
        """Читает JSON-счётчики."""
        if not self._storage_path.exists():
            return {}

        try:
            with open(
                    self._storage_path, encoding="utf-8",
            ) as file:
                data = json.load(file)
        except Exception as error:
            self._critical(
                f"Не удалось прочитать счётчики УПД: {error}"
            )
            raise RuntimeError(
                f"Не удалось прочитать счётчики УПД: {error}"
            )

        if not isinstance(data, dict):
            self._critical(
                "Файл счётчиков УПД имеет неверный формат"
            )
            raise RuntimeError(
                "Файл счётчиков УПД имеет неверный формат"
            )
        return data

    def _save(self, data: dict) -> None:
        """Записывает JSON-счётчики."""
        try:
            self._storage_path.parent.mkdir(
                parents=True, exist_ok=True,
            )
            with open(
                    self._storage_path, "w", encoding="utf-8",
            ) as file:
                json.dump(
                    data, file, ensure_ascii=False, indent=2,
                )
        except Exception as error:
            self._critical(
                f"Не удалось сохранить счётчики УПД: {error}"
            )
            raise RuntimeError(
                f"Не удалось сохранить счётчики УПД: {error}"
            )

    def _critical(self, message: str) -> None:
        """Пишет critical, если логгер передан."""
        if self._logger is not None:
            self._logger.critical(
                message, can_influence=False,
            )

    def _debug(self, message: str) -> None:
        """Пишет debug, если логгер передан."""
        if self._logger is not None:
            self._logger.debug(message)