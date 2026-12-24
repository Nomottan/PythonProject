"""
LogComposer — компоновщик текстовых представлений данных.

Роль в программе:
    Формирует последовательности строк из структурированных
    данных для последующего вывода, сохранения или передачи
    другим инструментам.

    Публикует сводки статистики через переданный логгер
    без привязки к реализации системы логирования.
"""

from collections.abc import Callable, Collection, Iterable, Mapping


class LogComposer:
    """Универсальный компоновщик текстовых представлений.

    Публичный API:
        blocks() — объединение непустых блоков строк.
        grouped() — группы с вложенными элементами.
        pairs() — форматирование пар ключ — значение.
        stats_summary() — публикация готовых счётчиков с очисткой временной группы.
        stats_info() — публикация сводки группы показателей в info.

    Роль: подготовка текстовых данных и публикация сводок
          без изменения исходных коллекций.
    """

    @staticmethod
    def blocks(
        *groups: Iterable[str | None] | str | None,
        separator: str = "",
    ) -> list[str]:
        """Объединяет группы, вставляя разделитель только между непустыми блоками.

        Строка образует отдельный блок. None пропускается, в том числе
        внутри итераторов. Явно переданные пустые строки сохраняются.
        """
        rows = []
        for group in groups:
            if group is None:
                continue
            items = (group,) if isinstance(group, str) else group
            started = False
            for text in items:
                if text is None:
                    continue
                if not started:
                    if rows:
                        rows.append(separator)
                    started = True
                rows.append(text)
        return rows

    @staticmethod
    def stats_summary(
            logger,
            stats,
            prefix: str,
            values: Mapping[str, int],
            labels: Mapping,
            *,
            counters: dict | None = None,
            title: str | None = None,
            include_zero: bool | Collection[str] = False,
    ) -> None:
        """Публикует готовые показатели и очищает временную группу.

        Подписи определяют состав и порядок показателей из values.
        Накопительные счётчики из counters обновляются и без логгера.
        include_zero принимает общий флаг или короткие имена показателей.
        """
        if stats is None:
            return

        prefix, keys = stats.prepare_keys(prefix, labels, counters)
        try:
            stats.inc_many({
                targets: values[name]
                for name, targets in keys.items()
            })

            LogComposer.stats_info(
                logger, stats, prefix, title=title, include_zero=include_zero,
            )
        finally:
            stats.drop_prefix(prefix)

    @staticmethod
    def stats_info(
            logger,
            stats,
            prefix: str,
            *,
            title: str | None = None,
            details: Mapping | None = None,
            include_zero: bool | Collection[str] = True,
    ) -> None:
        """Публикует показатели зарегистрированной группы в info.

        Вход:
            logger — логгер для публикации либо None.
            stats — объект статистики либо None.
            prefix — фактический префикс группы из prepare_keys().
            title — необязательный заголовок сводки.
            include_zero — общий флаг или короткие имена показателей для вывода нулей.
            details — частоты исходных значений по выбранным полям.

        Роль:
            Отправляет сводку одним сообщением при наличии показателей.
            Очистку группы выполняет вызывающий код.
        """
        if logger is None or stats is None:
            return

        if not isinstance(include_zero, bool):
            include_zero = {f"{prefix}.{name}" for name in include_zero}
        rows = stats.results(prefix=prefix, include_zero=include_zero)
        if not rows:
            return

        lines = [f"  {row}" for row in rows]
        if details:
            for field, counts in details.items():
                if not counts:
                    continue
                lines.append(f"  Значения поля «{field}» у отклонённых строк:")
                for value, count in counts.items():
                    text = "(пусто)" if value is None or value == "" else str(value)
                    lines.append(f"    {text}: {count}")
        if title:
            lines.insert(0, title)
        logger.info("\n".join(lines))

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
            value_format: Callable[[V], object] | None = None,
            skip_empty: bool = False,
    ) -> list[str]:
        """Форматирует пары ключ — значение.

        Вход:
            data — словарь исходных данных.
            order — порядок и состав выводимых ключей.
                    По умолчанию используется порядок data.
            template — шаблон строки с полями key и value.
            value_format — преобразование значения перед выводом.
            skip_empty — пропуск пустых и нулевых значений до преобразования.

        Выход:
            Список форматированных строк.
            Отсутствующие ключи пропускаются.

        Роль: представление словарей с динамическими
              ключами без предварительного формирования
              отдельного словаря подписей.
        """
        keys = data if order is None else order

        rows = []
        for key in keys:
            if key not in data:
                continue
            value = data[key]
            if skip_empty and not value:
                continue
            formatted = value_format(value) if value_format is not None else value
            rows.append(template.format(key=key, value=formatted))
        return rows
