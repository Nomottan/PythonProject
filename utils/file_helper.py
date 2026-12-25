"""
Утилиты работы с файлами.

Класс FileHelper — единая точка копирования и проверки файлов,
а также поиска файлов продаж по формату имени. Все методы —
статические, состояние не хранится.

Роль в программе:
    Логирование идёт через LoggerV2: логика файловых операций
    не зависит от наличия логгера, но при его отсутствии
    сообщения просто не пишутся. Логгер обязан передать вызывающий
    (сервис создаёт его в начале публичного метода).
"""

import shutil
from contextlib import contextmanager
from itertools import zip_longest
from pathlib import Path
from tempfile import NamedTemporaryFile


class FileHelper:
    """Операции над файлами.

    Роль:
        Копирование, проверка существования, поиск файлов продаж
        по формату имени. Публичное API:
            copy_file_with_log(src, dst, logger, ...)
            ensure_file_exists(logger, file_path, ...)
            find_files_by_pattern(folder, pattern)
            find_sales_files(folder)
    """

    @staticmethod
    @contextmanager
    def atomic_write(path):
        """Предоставляет временный путь рядом с целевым файлом.

        После успешного закрытия писателя заменяет файл. При исключении
        удаляет временную копию и передаёт исходную ошибку вызывающему коду.
        """
        path = Path(path)
        with NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.stem}_", suffix=path.suffix, delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)

        try:
            yield temporary_path
            temporary_path.replace(path)
        except BaseException:
            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    @staticmethod
    def verify_copy(source: Path, target: Path) -> None:
        """Сравнивает все блоки файлов без кеширования результата."""
        with source.open("rb") as original, target.open("rb") as copied:
            left = iter(lambda: original.read(1024 * 1024), b"")
            right = iter(lambda: copied.read(1024 * 1024), b"")
            if any(a != b for a, b in zip_longest(left, right)):
                raise OSError(
                    f"Обнаружено несовпадение содержимого оригинала и архивной копии. "
                    f"Файл: {source}. Исходные файлы сохранены. Подготовка остановлена."
                )

    @staticmethod
    def archive_entries(source):
        """Перечисляет дерево сверху вниз без перехода по ссылкам."""
        stack = [source]
        while stack:
            path = stack.pop()
            if path.is_symlink() or path.is_junction():
                raise OSError(f"Обнаружена файловая ссылка: {path}")
            if path.is_dir():
                stack.extend(path.iterdir())
            elif not path.is_file():
                raise OSError(f"Неизвестный тип объекта: {path}")
            yield path

    @classmethod
    def archive(cls, root, destination, *, copy=(), move=(), logger=None):
        """Копирует весь набор, проверяет копии и удаляет только учтённые оригиналы.

        Возвращает число файлов для каждого исходного объекта.
        """
        copy, move = tuple(copy), tuple(move)
        sources = copy + move
        resolved = [path.resolve() for path in (*sources, destination)]
        for index, path in enumerate(resolved):
            if path == root.resolve() or not path.is_relative_to(root.resolve()):
                raise ValueError(f"Путь за пределами рабочей папки: {path}")
            if any(path.is_relative_to(other) or other.is_relative_to(path)
                   for other in resolved[:index]):
                raise ValueError(f"Пересечение путей архива: {path}")

        destination.mkdir(exist_ok=False)
        files, remove = [], []
        counts = dict.fromkeys(sources, 0)
        if logger:
            logger.debug(f"archive: copy={len(copy)}, move={len(move)}, destination={destination}")
            logger.report(f"Создана директория архива: {destination.name}")
            logger.status("Копирование файлов предыдущего прохода...")

        for source in sources:
            for path in cls.archive_entries(source):
                target = destination / path.relative_to(root)
                directory = path.is_dir()
                try:
                    if directory:
                        target.mkdir(parents=True)
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(path, target)
                        files.append((path, target))
                        counts[source] += 1
                        if logger:
                            logger.report(f"{path.relative_to(root)} → {target.relative_to(root)}")
                    if source in move:
                        remove.append((path, directory))
                except OSError as error:
                    raise OSError(
                        f"Не удалось скопировать файл в архив. Файл: {path}. "
                        f"Назначение: {target}. Ошибка: {error}. "
                        "Исходные файлы сохранены. Подготовка остановлена."
                    ) from error

        if logger:
            logger.status("Проверка целостности архива...")
        for path, target in files:
            cls.verify_copy(path, target)

        if logger:
            logger.report("Проверка целостности архива завершена успешно.")
            logger.status("Удаление перенесённых оригиналов...")
        for path, directory in reversed(remove):
            try:
                if directory:
                    path.rmdir()
                else:
                    path.unlink()
                if logger:
                    logger.report(f"Удаление оригинала: {path.relative_to(root)}")
            except OSError as error:
                raise OSError(
                    f"Не удалось удалить оригинал после архивирования. Файл: {path}. "
                    f"Ошибка: {error}. Проверенная копия сохранена в {destination}. "
                    "Подготовка остановлена."
                ) from error
        if logger:
            logger.report("Архивирование завершено успешно.")
        return counts

    @staticmethod
    def copy_file_with_log(src, dst, logger, description="файл",
                           overwrite=False) -> dict:
        """Копирует файл с логированием через LoggerV2.

        Вход:
            src — путь к исходному файлу.
            dst — путь к целевому файлу.
            logger — LoggerV2 или None. При None сообщения
                     не пишутся, копирование всё равно выполняется.
            description — описание для сообщений («отчёт», «ЧЗ МП»).
            overwrite — перезаписывать ли существующий файл.

        Выход:
            dict с ключами:
                status — "copied" | "exists" | "error".
                         "copied" — успешное копирование.
                         "exists" — целевой файл существует и
                                    overwrite=False.
                         "error"  — исключение при копировании.
                path   — Path целевого файла.
                error  — None при "copied"/"exists", str(e) при
                         "error".

        Роль:
            Единая точка копирования. WARNING при пропуске,
            report при успехе, critical при ошибке. Ошибка
            не пробрасывается — вызывающий код продолжает
            работу и сам решает по status.
        """
        src_path = Path(src)
        dst_path = Path(dst)

        if not overwrite and dst_path.exists():
            if logger is not None:
                logger.warning(f"Файл уже существует: {dst_path.name}")
            return {"status": "exists", "path": dst_path, "error": None}

        try:
            dst_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_path, dst_path)
            if logger is not None:
                logger.report(f"Скопирован {description}: {dst_path.name}")
            return {"status": "copied", "path": dst_path, "error": None}
        except Exception as e:
            if logger is not None:
                logger.critical(
                    f"Ошибка копирования {description}: {e}",
                    can_influence=False,
                )
            return {"status": "error", "path": dst_path, "error": str(e)}

    @staticmethod
    def available_path(path: Path) -> Path:
        """Подбирает свободное имя в той же папке с числовым суффиксом при совпадении."""
        candidate = path
        index = 0
        while candidate.exists() or candidate.is_symlink():
            index += 1
            candidate = path.with_name(f"{path.stem}_{index}{path.suffix}")
        return candidate

    @staticmethod
    def ensure_file_exists(logger, file_path, description="файл"):
        """Проверяет, что файл существует.

        Вход:
            logger — LoggerV2 или None.
            file_path — путь к файлу.
            description — описание для сообщения об ошибке.

        Выход:
            Path к файлу или None, если файла нет.

        Роль:
            Единая проверка «есть ли файл». При отсутствии пишет
            critical(can_influence=False) — вызывающий код должен
            прервать шаг.
        """
        path = Path(file_path)
        if not path.is_file():
            if logger is not None:
                logger.critical(
                    f"Нет {description}: {path.name}",
                    can_influence=False,
                )
            return None
        return path

    @staticmethod
    def find_files_by_pattern(folder, pattern) -> list:
        """Возвращает файлы в папке по glob-шаблону.

        Вход:
            folder — папка.
            pattern — glob-шаблон.

        Выход:
            list[Path]. Порядок — сортированный (детерминированный).

        Роль:
            Единая точка поиска по шаблону. Сортировка нужна
            вызывающему коду, чувствительному к порядку обхода
            (журналы, статистика), и чтобы результаты не
            зависели от порядка ФС.
        """
        folder_path = Path(folder)
        return sorted(folder_path.glob(pattern))

    @staticmethod
    def find_sales_files(folder) -> list:
        """Возвращает файлы продаж в папке по формату имён.

        Вход:
            folder — папка (Path или str) для поиска.

        Выход:
            list[Path] — файлы *.xlsx, в имени которых есть
            " - " и " _ " (отличительный признак нового формата
            файлов продаж: "{от_кого} - {кому} : {ИНН}.xlsx").
            Пустой список, если папки нет.

        Роль:
            Единая точка поиска файлов продаж. Используется
            SalesAccumulatorService.
        """
        folder_path = Path(folder)
        if not folder_path.exists():
            return []
        return [
            f for f in folder_path.glob("*.xlsx")
            if " - " in f.stem and " _ " in f.stem
        ]

class FilenameUtils:
    """Формирование имён файлов по шаблону.

    Роль: принимает шаблон с плейсхолдером {date} и строку даты,
          возвращает готовое имя файла. Все методы — static:
          класс не хранит состояние.
    """

    @staticmethod
    def next_numbered_dir(parent: Path, prefix: str, start: int = 0) -> Path:
        """Подбирает следующий номер после максимального занятого."""
        numbers = (
            int(suffix) for path in parent.iterdir()
            if path.name.startswith(prefix)
            and (suffix := path.name[len(prefix):]).isdecimal()
        )
        return parent / f"{prefix}{max(numbers, default=start - 1) + 1}"

    @staticmethod
    def format(template: str, date_str: str,
               index: int | None = None) -> str:
        """Подставляет дату в шаблон и опционально добавляет индекс.

        Вход:
            template — шаблон имени, например "ЧЗ_МП_{date}".
            date_str — строка даты, например "25_9_2026".
            index — опциональный числовой суффикс. None — без суффикса.

        Выход:
            Готовое имя файла. При index=None — template.format(date=date_str).
            При index=int — f"{template.format(date=date_str)}_{index}".

        Роль:
            Заменяет прямое использование ctx.format_filename в сервисах,
            которые работают без логирования.
        """
        base = template.format(date=date_str)
        if index is None:
            return base
        return f"{base}_{index}"

    @staticmethod
    def format_with_extension(template: str, date_str: str,
                              extension: str = ".xlsx",
                              index: int | None = None) -> str:
        """Подставляет дату в шаблон и добавляет расширение.

        Вход:
            template — шаблон имени, например "ЧЗ_МП_{date}".
            date_str — строка даты, например "25_9_2026".
            extension — расширение с точкой. По умолчанию ".xlsx".
            index — опциональный числовой суффикс. None — без суффикса.

        Выход:
            Имя файла с расширением. При index=None — как
            format(template, date_str) + extension.
            При index=int — с суффиксом перед расширением:
            f"{base}_{index}{extension}".

        Роль:
            Полный аналог TaskContext.format_filename, но без привязки
            к контексту задачи.
        """
        base = FilenameUtils.format(template, date_str, index)
        return base + extension
