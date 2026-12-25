"""
Утилита записи txt-файлов.

Класс TextFileWriter — единая точка записи .txt: с заголовком
или без, с разделителем между заголовком и содержимым.
"""

from contextlib import nullcontext
from dataclasses import dataclass
from itertools import chain
from pathlib import Path

from utils.collection_tools import CollectionUtils
from utils.file_helper import FileHelper
from utils.log_tools.log_composer import LogComposer


_MISSING = object()


@dataclass(slots=True)
class TextMergeResult:
    """Итог объединения TXT без хранения самих строк.

    previous и incoming — размеры источников после внутренней дедупликации,
    duplicates — совпадения между ними, saved — число записанных строк.
    """

    previous: int = 0
    incoming: int = 0
    saved: int = 0
    duplicates: int = 0
    success: bool = False

    @property
    def added(self) -> int:
        """Возвращает прирост числа строк после успешной записи."""
        return self.saved - self.previous if self.success else 0


class TextFileWriter:
    """Чтение, запись, последовательное дополнение и объединение строк TXT."""

    @staticmethod
    def _write_lines(path, items, *, mode, encoding, header=None, separator="=" * 60):
        """Записывает строки и возвращает их количество без учёта заголовка."""
        written = 0
        with path.open(mode, encoding=encoding) as file:
            if mode == "a+" and file.tell():
                # Читаем только окончание файла. Убираем BOM из образцов CR и LF.
                prefix = len("".encode(encoding))
                endings = tuple(c.encode(encoding)[prefix:] for c in ("\r", "\n"))
                size = file.tell()
                file.buffer.seek(max(0, size - max(map(len, endings))))
                tail = file.buffer.read()
                file.seek(0, 2)
                if size > prefix and not tail.endswith(endings):
                    file.write("\n")

            if header is not None:
                file.write(f"{header}\n{separator}\n")
            for item in items:
                file.write(f"{item}\n")
                written += 1
        return written

    @classmethod
    def write(cls, path, header=None, items=None, separator="=" * 60, logger=None, *,
              exclusive=False, encoding="utf-8", atomic=True, raise_on_error=False) -> bool:
        """Записывает строки с необязательным заголовком и разделителем.

        Вход:
            exclusive — создавать только новый файл через режим x.
            atomic — при обычной записи заменять файл через временную копию.
            raise_on_error — передавать ошибку вызывающему коду без critical.

        Выход:
            True после записи. Пустая последовательность возвращает False
            без создания или изменения файла.
        """
        if items is None:
            return False
        path = Path(path)
        try:
            iterator = iter(items)
            first = next(iterator, _MISSING)
            if first is _MISSING:
                return False
            target = FileHelper.atomic_write(path) if atomic and not exclusive else nullcontext(path)
            with target as destination:
                cls._write_lines(
                    destination, chain((first,), iterator),
                    mode="x" if exclusive else "w", encoding=encoding,
                    header=header, separator=separator,
                )
            return True
        except Exception as error:
            if raise_on_error:
                raise
            if logger is not None:
                logger.critical(f"Ошибка записи в {path.name}: {error}")
            return False

    @staticmethod
    def _read_lines(path: Path, encoding, strip=True, skip_empty=True) -> list[str]:
        """Читает строки, оставляя обработку ошибок публичному методу."""
        lines = []
        with path.open("r", encoding=encoding) as file:
            for raw in file:
                line = raw.strip() if strip else raw.rstrip("\r\n")
                if skip_empty and not line:
                    continue
                lines.append(line)
        return lines

    @classmethod
    def read(cls, path, logger=None, *, encoding="utf-8", strip=True,
             skip_empty=True, raise_on_error=False) -> list[str] | None:
        """Читает строки с настройкой обработки пробелов и пустых значений.

        Выход:
            Список строк либо None при отсутствии файла или ошибке чтения.
            При raise_on_error исключения передаются вызывающему коду.
        """
        path = Path(path)
        try:
            return cls._read_lines(path, encoding, strip, skip_empty)
        except FileNotFoundError:
            if raise_on_error:
                raise
            return None
        except Exception as error:
            if raise_on_error:
                raise
            if logger is not None:
                logger.critical(f"Ошибка чтения {path.name}: {error}")
            return None

    @classmethod
    def append(cls, path, items, logger=None, *, encoding="utf-8", raise_on_error=False) -> int:
        """Дописывает строки без дедупликации и полного чтения файла.

        Выход:
            Количество дописанных строк либо 0 для пустого ввода или ошибки.
            При сбое уже дописанные строки остаются в файле.
        """
        if items is None:
            return 0
        path = Path(path)
        try:
            iterator = iter(items)
            first = next(iterator, _MISSING)
            if first is _MISSING:
                return 0
            return cls._write_lines(path, chain((first,), iterator), mode="a+", encoding=encoding)
        except Exception as error:
            if raise_on_error:
                raise
            if logger is not None:
                logger.critical(f"Ошибка дополнения {path.name}: {error}")
            return 0

    @classmethod
    def merge(cls, path, items, logger=None, *, key=None, unique=True, sort=False,
              keep="first", encoding="utf-8", raise_on_error=False,
              stats=None, counters=None) -> TextMergeResult:
        """Объединяет новые строки с содержимым файла без заголовка.

        Вход:
            key, keep — ключ и правило выбора победителя в CollectionUtils.merge.
            unique — исключать повторы. sort — True, False или ключ сортировки.
            stats, counters — статистика успешной записи и накопительные счётчики.

        Выход:
            TextMergeResult. Отсутствующий файл считается пустым.
            При ошибке чтения запись не выполняется.
        """
        path = Path(path)
        result = TextMergeResult()
        try:
            try:
                previous = cls._read_lines(path, encoding)
            except FileNotFoundError:
                previous = []

            incoming = (str(item) for item in items)
            if unique:
                merged = CollectionUtils.merge(previous, incoming, key=key, keep=keep)
                combined = merged.items
                result.previous = merged.previous
                result.incoming = merged.incoming
                result.duplicates = merged.external
                del merged, previous
            else:
                result.previous = len(previous)
                combined = previous
                combined.extend(incoming)
                result.incoming = len(combined) - result.previous

            if sort is True:
                combined.sort()
            elif callable(sort):
                combined.sort(key=sort)
            elif sort is not False:
                raise ValueError("sort должен быть bool или функцией сортировки")

            result.success = cls.write(path, items=combined, encoding=encoding, raise_on_error=True)
            if not result.success:
                return result
            result.saved = len(combined)
        except Exception as error:
            if raise_on_error:
                raise
            if logger is not None:
                logger.critical(f"Ошибка объединения файла {path.name}: {error}")
            return result

        LogComposer.stats_summary(
            logger, stats, "TextFileWriter.merge",
            {
                "previous": result.previous,
                "incoming": result.incoming,
                "duplicates": result.duplicates,
                "added": result.added,
                "saved": result.saved,
            },
            {
                "previous": ["Было строк"],
                "incoming": ["Поступило строк"],
                "duplicates": ["Совпадений"],
                "added": ["Добавлено строк"],
                "saved": ["Сохранено строк"],
            },
            counters=counters,
        )
        return result
