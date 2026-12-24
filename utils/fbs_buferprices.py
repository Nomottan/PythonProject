"""
Буфер цен из отчётов МП.

Рабочий файл прогона: сохраняется в «Обработку» рабочей папки
конкретной задачи, а не в Data/. Живёт только на время прогона.
Используется PreparationService (запись) и FinalProcessingService (чтение).
"""

import json
from math import isfinite
from tempfile import NamedTemporaryFile
from pathlib import Path

from utils.log_tools.log_composer import LogComposer


class FbsBufferPrices:
    """Буфер цен между выгрузкой КИЗов и финализацией.

    Роль: переносит цены из PreparationService в FinalProcessingService
          через JSON-файл. Не постоянное хранилище: файл привязан
          к конкретной рабочей папке прогона.

    Разделы history и current содержат цены по продавцам и коротким КИЗам.
    """

    FILENAME = "prices_from_mp.json"

    def __init__(self, processing_dir) -> None:
        """Конструктор.

        Вход: processing_dir — папка «Обработка» рабочей папки прогона.
              Именно сюда PreparationService пишет prices_from_mp.json
              и оттуда читает FinalProcessingService.
        """
        self._path: Path = Path(processing_dir) / self.FILENAME

    # ---------- Публичный API ----------

    @staticmethod
    def merge(previous, incoming):
        """Объединяет цены продавцов с приоритетом текущего отчёта."""
        result = {name: prices.copy() for name, prices in previous.items()}
        for name, prices in incoming.items():
            result.setdefault(name, {}).update(prices)
        return result

    @staticmethod
    def _validate(data):
        """Отсекает повреждённые словари до перезаписи буфера."""
        if not isinstance(data, dict) or any(
            not isinstance(prices, dict) or any(
                type(price) not in (int, float) or not isfinite(price)
                for price in prices.values()
            ) for prices in data.values()
        ):
            raise ValueError("Неверная структура цен")

    def load_prices(self):
        """За одно чтение возвращает накопленные и текущие цены."""
        try:
            with self._path.open(encoding="utf-8") as file:
                data = json.load(file)
            if isinstance(data, dict) and data.keys() == {"history", "current"}:
                history, current = data["history"], data["current"]
            else:
                history, current = data, {}
            self._validate(history)
            self._validate(current)
            return self.merge(history, current), current
        except FileNotFoundError:
            return {}, {}
        except (ValueError, OSError) as error:
            raise ValueError(
                f"Не удалось прочитать ранее сохранённые цены. Файл: {self._path}. "
                f"Ошибка: {error}. Перезапись буфера отменена во избежание потери данных."
            ) from error

    def load(self, *, current_only=False):
        """Читает все цены либо только цены текущей сессии."""
        all_prices, current = self.load_prices()
        return current if current_only else all_prices

    def accumulate(self, incoming, logger=None, *, stats=None, counters=None):
        """Переносит прежние цены в историю без дублирования текущих КИЗов."""
        self._validate(incoming)
        history = self.load()
        old = sum(map(len, history.values()))
        added = updated = 0
        for seller, prices in incoming.items():
            previous = history.get(seller, {})
            matches = previous.keys() & prices.keys()
            new = len(prices) - len(matches)
            changed = sum(previous[key] != prices[key] for key in matches)
            if logger:
                logger.report(
                    f"{seller}: ранее сохранено {len(previous)}, добавлено {new}, "
                    f"обновлено {changed}, всего {len(previous) + new}"
                )
            added += new
            updated += changed
            for key in matches:
                del previous[key]
            if not previous:
                history.pop(seller, None)
        self.save({"history": history, "current": incoming})
        LogComposer.stats_summary(
            logger, stats, "FbsBufferPrices",
            {
                "previous": old, "added": added,
                "updated": updated, "total": old + added,
            },
            {
                "previous": ["Цен предыдущих проходов"],
                "added": ["Новых цен"],
                "updated": ["Обновлённых цен"],
                "total": ["Всего сохранено цен"],
            },
            counters=counters, title="Накопление цен:", include_zero=("total",),
        )

    def save(self, data):
        """Атомарно заменяет JSON после успешной записи всех цен."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=self._path.parent, delete_on_close=False,
                                mode="w", encoding="utf-8") as file:
            json.dump(data, file, ensure_ascii=False, indent=2, allow_nan=False)
            file.close()
            Path(file.name).replace(self._path)

    def clear(self) -> None:
        """Удаляет файл, если он есть.

        Роль: очистка после успешного прогона или при отмене.
              Отсутствие файла — не ошибка.
        """
        if self._path.exists():
            self._path.unlink()