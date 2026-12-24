"""
Буфер отложенной записи продаж КИЗов.

Файл pending_kiz.json живёт в папке «Обработка» текущего прогона.
Используется между шагами «Подготовка» и «Обработка»:
    PreparationService собирает решения evaluate_for_sale
    и складывает их сюда;
    FinalProcessingService после создания ИТОГ-файлов
    сохраняет незавершённые записи и удаляет пустой буфер.

Формат: {31-символьный КИЗ: "DD-MM-YYYY"}.
"""

import json
import os
from pathlib import Path

class FbsBufferKiz:
    """Буфер отложенных продаж КИЗов.

    Роль:
        Переносит решения «КИЗ продан» из «Подготовки» в «Обработку»
        через JSON-файл. Не постоянное хранилище: файл привязан
        к конкретной рабочей папке и сохраняется до опустошения.

    Поля:
        _path: Path — путь к pending_kiz.json.
    """

    FILENAME = "pending_kiz.json"

    def __init__(self, processing_dir) -> None:
        """Конструктор.

        Вход:
            processing_dir — папка «Обработка» рабочей папки прогона.

        Роль:
            Сохраняет путь. Файл не создаётся и не читается
            в конструкторе.
        """
        self._path: Path = Path(processing_dir) / self.FILENAME

    # ---------- Публичный API ----------

    def load(self) -> dict:
        """Отсутствующий буфер даёт пустой словарь. Ошибки чтения прерывают обработку."""
        try:
            with self._path.open(encoding="utf-8") as file:
                data = json.load(file)
        except FileNotFoundError:
            return {}
        if not isinstance(data, dict):
            raise ValueError(f"Неверная структура {self.FILENAME}")
        return data

    def retain(self, pending_sold, excluded, written):
        """Обновляет плоский JSON только после подтверждения сохранения БД."""
        remaining = {
            kiz: day for kiz, day in pending_sold.items()
            if kiz not in excluded and kiz not in written
        }
        if remaining:
            self.save(remaining)
        else:
            self.clear()
        return len(remaining)

    def save(self, data: dict) -> None:
        """Атомарно записывает буфер.

        Вход:
            data — dict {31-символьный КИЗ: "DD-MM-YYYY"}.

        Выход: нет.

        Роль:
            Пишет во временный файл рядом и заменяет целевой через
            os.replace. При сбое исходный буфер остаётся целым.
            Ошибки пробрасываются: решение, что делать, принимает
            сервис.
        """
        self._path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self._path.with_suffix(".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp_path, self._path)
        except Exception:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    def clear(self) -> None:
        """Удаляет буфер, если он есть.

        Вход: нет.
        Выход: нет.

        Роль:
            Вызывается в начале «Подготовки» (чтобы не подхватить
            прошлый прогон) и после успешной записи в used_kiz.json.
            Отсутствие файла — не ошибка.
        """
        if self._path.exists():
            self._path.unlink()
