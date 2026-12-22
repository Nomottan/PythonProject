"""
LogComposer — компоновщик текстовых представлений данных.

Роль в программе:
    Формирует последовательности строк из структурированных
    данных для последующего вывода, сохранения или передачи
    другим инструментам.

    Не осуществляет логирование и не зависит от реализации
    системы логирования.
"""

from collections.abc import Callable, Iterable, Mapping


class LogComposer:
    """Универсальный компоновщик текстовых представлений.

    Публичный API:
        grouped() — группы с вложенными элементами.
        pairs() — форматирование пар ключ — значение.

    Роль: подготовка текстовых данных без изменения
          исходных коллекций и управления их выводом.
    """

    @staticmethod
    def grouped[K, V: Iterable](
            data: Mapping[K, V],
            *,
            order: Iterable[K] | None = None,
            title: str | None = None,
            group_format: Callable[[K], str] = str,
            items_format: Callable[[V], Iterable[str]] | None = None,
            group_indent: int = 1,
            item_indent: int = 4,
            skip_empty: bool = True,
    ) -> list[str]:
        """Формирует группы с вложенными элементами.

        Вход:
            data — словарь групп и их содержимого.
            order — порядок и состав выводимых групп.
                    По умолчанию используется порядок data.
            title — необязательный общий заголовок.
            group_format — преобразование ключа группы в строку.
            items_format — преобразование содержимого группы
                           в последовательность строк.
                           По умолчанию элементы преобразуются
                           через str().
            group_indent — отступ заголовков групп.
            item_indent — отступ вложенных элементов.
            skip_empty — пропускать группы без элементов.

        Выход:
            Список сформированных строк.
            Отсутствующие группы пропускаются.
            Переданный общий заголовок сохраняется независимо
            от количества сформированных групп.

        Роль: универсальная компоновка двухуровневых
              текстовых представлений без знания
              предметной области.
        """
        rows = [] if title is None else [title]

        group_space = " " * group_indent
        item_space = " " * item_indent

        keys = data if order is None else order

        for key in keys:
            if key not in data:
                continue

            values = data[key]

            items = list(
                items_format(values)
                if items_format is not None
                else map(str, values)
            )

            if skip_empty and not items:
                continue

            rows.append(group_space + group_format(key))
            rows.extend(item_space + text for text in items)

        return rows

    @staticmethod
    def pairs[K, V](
            data: Mapping[K, V],
            *,
            order: Iterable[K] | None = None,
            template: str = "{key}: {value}",
    ) -> list[str]:
        """Форматирует пары ключ — значение.

        Вход:
            data — словарь исходных данных.
            order — порядок и состав выводимых ключей.
                    По умолчанию используется порядок data.
            template — шаблон строки с полями key и value.

        Выход:
            Список форматированных строк.
            Отсутствующие ключи пропускаются.

        Роль: представление словарей с динамическими
              ключами без предварительного формирования
              отдельного словаря подписей.
        """
        keys = data if order is None else order

        return [
            template.format(key=key, value=data[key])
            for key in keys
            if key in data
        ]
