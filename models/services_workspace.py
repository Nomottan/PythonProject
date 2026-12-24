"""Модели состояния рабочих директорий сервисов."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class FbsWorkspaceState:
    """Снимок рабочей директории продаж FBS перед началом подготовки.

    Поля:
        root — рабочая директория текущего дня.
        finals — обнаруженные итоговые файлы.
        pending — количество КИЗов в очереди на запись.
        prepared — продавцы с подготовленными TXT.
        processed — продавцы с обнаруженными XLSX BestMark.
    """

    root: Path
    finals: tuple[Path, ...]
    pending: int
    prepared: frozenset[str]
    processed: frozenset[str]
