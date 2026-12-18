"""
Фабрика композитных таблиц.

Содержит CompositeTableFactory — тонкую точку входа для
CompositeTable. Поддерживает два уровня контракта:

    минимальный:
        columns=[("Артикул", "article"), ("Цена", "price")]
        rows=[["A-1", "100.00"], ["A-2"]]

    продвинутый:
        columns=[{"key": "article", "header": "Артикул", ...}]
        rows=[{"data": {...}, "key": "row-1"}]

Нормализация строк и колонок выполняется здесь, чтобы сам
CompositeTable работал только с полным dict-контрактом.
"""
from dataclasses import replace

from ui.styles import ColorCalculator, ElementStyle

class CompositeTableFactory:
    """Фабрика композитных таблиц.

    Публичный API:
        create_table — создаёт CompositeTable.
        normalize_columns — приводит колонки к dict-контракту.
        normalize_rows — приводит строки к row-config-контракту.
    """

    @staticmethod
    def create_table(parent, config: dict = None, catalog=None,
                     logger=None, **kwargs):
        """Создаёт CompositeTable.

        Вход:
            parent — родительский виджет.
            config — словарь:
                settings — общие настройки таблицы;
                columns — список колонок;
                rows — список строк.
            catalog — ElementCatalog или None. Если None —
                      берётся у parent.element_catalog.
            logger — LoggerV2 или None. Если None —
                     берётся у parent.logger.
            **kwargs — перекрывают config.

        Выход:
            CompositeTable.

        Роль:
            Ленивый импорт CompositeTable — чтобы фабрика не
            участвовала в циклах импорта ui.widgets.
        """
        merged = dict(config or {})
        merged.update(kwargs)

        catalog = (
            catalog
            if catalog is not None
            else getattr(parent, "element_catalog", None)
        )
        logger = (
            logger
            if logger is not None
            else getattr(parent, "logger", None)
        )

        settings = dict(merged.get("settings") or {})
        columns = list(merged.get("columns") or [])
        rows = merged.get("rows") or []
        bg_color = merged.get("bg_color")

        show_delete = bool(settings.get("show_delete_button", False))
        disposals = settings.get("disposals", "none")
        if show_delete and disposals != "none":
            settings["show_undo_button"] = True
            has_builtin_delete = any(
                isinstance(column, dict)
                and column.get("builtin_delete")
                for column in columns
            )
            if not has_builtin_delete:
                delete_column = {
                    "key": "__delete__",
                    "header": "",
                    "fit_content": True,
                    "builtin_delete": True,
                }
                delete_size = settings.get("delete_button_size")
                if delete_size is not None:
                    delete_column["delete_button_size"] = delete_size
                if disposals == "left":
                    columns.insert(0, delete_column)
                else:
                    columns.append(delete_column)

        normalized_columns = CompositeTableFactory.normalize_columns(
            columns,
        )
        normalized_rows = CompositeTableFactory.normalize_rows(
            rows,
            normalized_columns,
        )

        from ui.widgets.composite_table import CompositeTable

        return CompositeTable(
            parent,
            config={
                "settings": settings,
                "columns": normalized_columns,
                "rows": normalized_rows,
                "catalog": catalog,
            },
            logger=logger,
            bg_color=bg_color,
        )

    @staticmethod
    def interpret_element(widget, table_bg, catalog=None,
                          logger=None) -> ElementStyle:
        """Возвращает стиль элемента внутри таблицы.

        Вход:
            widget — виджет ячейки.
            table_bg — эффективный цвет таблицы.
            catalog — ElementCatalog или None.
            logger — LoggerV2 или None.

        Выход:
            ElementStyle.

        Роль:
            Таблица передаёт свой цвет, интерпретатор определяет
            тип элемента через реестр и считает цвета по единой
            формуле ColorCalculator.shift_from_peak.
        """
        explicit = CompositeTableFactory._get_explicit_colors(widget)

        try:
            from ui.catalogs.element_catalog import ElementType
        except ImportError:
            return CompositeTableFactory._fallback_style(
                table_bg, explicit, logger,
            )

        try:
            from ui.catalogs.element_catalog import ElementMark
        except ImportError:
            ElementMark = None

        if catalog is None:
            if logger is not None:
                logger.debug(
                    "CompositeTableFactory.interpret_element: "
                    "каталог не передан, используется fallback"
                )
            return CompositeTableFactory._fallback_style(
                table_bg, explicit, logger,
            )

        descriptor = catalog.get_descriptor_for_widget(widget)

        element_type = getattr(
            descriptor, "element_type", ElementType.UNKNOWN,
        )
        marks = getattr(descriptor, "marks", frozenset())

        header_bg, input_bg, base_text_color = (
            CompositeTableFactory._base_colors(table_bg)
        )

        style = ElementStyle(
            bg_color=header_bg,
            text_color=base_text_color,
            border_color=None,
            border_width=0,
            border_radius=6
        )

        match element_type:
            case ElementType.INPUT:
                style = replace(
                    style,
                    text_color=base_text_color,
                    bg_color=input_bg,
                    border_radius=3,
                )
            case ElementType.HEADER:
                style = replace(
                    style,
                    text_color=ColorCalculator.text_for(header_bg),
                )
            case ElementType.TABLE:
                style = replace(
                    style,
                    bg_color=table_bg,
                    text_color=ColorCalculator.text_for(table_bg),
                )
            case (
            ElementType.BUTTON
            | ElementType.DROPDOWN
            | ElementType.CHECKBOX
            ):
                style = replace(
                    style,
                    text_color=ColorCalculator.text_for(header_bg),
                )
            case _ if (
                    ElementMark is not None
                    and ElementMark.INTERACTIVE in marks
            ):
                style = replace(
                    style,
                    text_color=ColorCalculator.text_for(header_bg),
                )
            case _:
                style = replace(
                    style,
                    bg_color=(0, 0, 0, 0),
                    text_color=header_bg,
                    border_color=header_bg,
                    border_width=1,
                )

        return CompositeTableFactory._apply_explicit(style, explicit)

    @staticmethod
    def _get_explicit_colors(widget) -> dict:
        """Возвращает явные цвета виджета.

        Вход:
            widget — виджет ячейки.

        Выход:
            dict с ключами bg_color / text_color / border_color /
            border_width / border_radius.

        Роль:
            Порядок источников:
                1. explicit_colors() — публичный контракт.
                2. _explicit_colors — внутренняя метка фабрики.
                3. _style_kwargs — только безопасный fallback.

            bg_color из _style_kwargs намеренно не берётся:
            фабрики кладут туда уже resolved-цвет, и таблица
            перестала бы перекрашивать элементы. border_radius
            тоже не берётся: фабрики пишут туда дефолтный радиус,
            и таблица не смогла бы задать свой. text_color,
            border_color и border_width берутся, если они не None.
        """
        if widget is None:
            return {}

        method = getattr(widget, "explicit_colors", None)
        if callable(method):
            data = method()
            if isinstance(data, dict):
                return data

        data = getattr(widget, "_explicit_colors", None)
        if isinstance(data, dict):
            return data

        kwargs = getattr(widget, "_style_kwargs", None)
        if not isinstance(kwargs, dict):
            return {}

        result = {}
        text_color = kwargs.get("text_color")
        if text_color is not None:
            result["text_color"] = text_color

        border_color = kwargs.get("border_color")
        if border_color is not None:
            result["border_color"] = border_color

        border_width = kwargs.get("border_width")
        if border_width is not None:
            result["border_width"] = border_width

        return result

    @staticmethod
    def _apply_explicit(style: ElementStyle,
                        explicit: dict) -> ElementStyle:
        """Перекрывает стиль явными цветами.

        Вход:
            style — вычисленный ElementStyle.
            explicit — dict явных цветов.

        Выход:
            Новый ElementStyle.
        """
        if not explicit:
            return style

        bg_color = explicit.get("bg_color")
        if bg_color is None:
            bg_color = style.bg_color

        text_color = explicit.get("text_color")
        if text_color is None:
            text_color = style.text_color

        border_color = explicit.get("border_color")
        if border_color is None:
            border_color = style.border_color

        border_width = explicit.get("border_width")
        if border_width is None:
            border_width = style.border_width

        border_radius = explicit.get("border_radius")
        if border_radius is None:
            border_radius = style.border_radius

        return ElementStyle(
            bg_color=bg_color,
            text_color=text_color,
            border_color=border_color,
            border_width=border_width,
            border_radius=border_radius,
        )

    @staticmethod
    def _base_colors(table_bg):
        """Возвращает базовые цвета таблицы.

        Вход:
            table_bg — цвет таблицы.

        Выход:
            (header_bg, input_bg, base_text_color).

        Роль:
            Единая точка вычисления палитры. И интерпретатор,
            и fallback используют одни и те же значения.
        """
        header_bg = ColorCalculator.shift_from_peak(table_bg)
        input_bg = ColorCalculator.shift_from_peak(
            table_bg, inverse=True,
        )
        base_text_color = ColorCalculator.text_for(input_bg)
        return header_bg, input_bg, base_text_color

    @staticmethod
    def _fallback_style(table_bg, explicit, logger=None):
        """Стиль при отсутствии каталога.

        Вход:
            table_bg — цвет таблицы.
            explicit — явные цвета или None.
            logger — LoggerV2 или None.

        Выход:
            ElementStyle.

        Роль:
            Повторяет базовую палитру интерпретатора:
            фон — shift_from_peak от таблицы,
            текст — контраст к inverse(table_bg),
            рамки нет, радиус 4.

            Явный bg_color перекрывает фон и пересчитывает
            text_color, если явный text_color не задан.
        """
        bg_color, _, text_color = (
            CompositeTableFactory._base_colors(table_bg)
        )
        border_color = None
        border_width = 0
        border_radius = 4

        if explicit:
            explicit_bg = explicit.get("bg_color")
            if explicit_bg is not None:
                bg_color = explicit_bg
                text_color = ColorCalculator.text_for(bg_color)

            explicit_text = explicit.get("text_color")
            if explicit_text is not None:
                text_color = explicit_text

            explicit_border = explicit.get("border_color")
            if explicit_border is not None:
                border_color = explicit_border

            explicit_width = explicit.get("border_width")
            if explicit_width is not None:
                border_width = explicit_width

            explicit_radius = explicit.get("border_radius")
            if explicit_radius is not None:
                border_radius = explicit_radius

        if logger is not None:
            logger.debug(
                "CompositeTableFactory: каталог не найден, fallback"
            )

        return ElementStyle(
            bg_color=bg_color,
            text_color=text_color,
            border_color=border_color,
            border_width=border_width,
            border_radius=border_radius,
        )

    @staticmethod
    def normalize_columns(columns: list) -> list[dict]:
        """Приводит колонки к dict-контракту.

        Вход:
            columns — список:
                ("Заголовок", "key") — минимальный контракт;
                {"key": "...", "header": "...", ...} — продвинутый.

        Выход:
            list[dict] с обязательными key и header.

        Роль:
            Строковый shorthand не поддерживается: ключ колонки
            всегда задаётся явно.
        """
        if not columns:
            raise ValueError(
                "CompositeTableFactory: columns не может быть пустым"
            )

        result = []
        for column in columns:
            if isinstance(column, (tuple, list)):
                if len(column) != 2:
                    raise ValueError(
                        "CompositeTableFactory: колонка-кортеж "
                        "должна быть (header, key)"
                    )
                header, key = column
                normalized = {
                    "header": str(header),
                    "key": str(key),
                }
                result.append(normalized)
                continue

            if isinstance(column, dict):
                normalized = dict(column)
                key = (normalized.get("key") or "").strip()
                if not key:
                    raise ValueError(
                        "CompositeTableFactory: у колонки нет key"
                    )
                normalized["key"] = key
                normalized.setdefault("header", key)
                result.append(normalized)
                continue

            raise ValueError(
                "CompositeTableFactory: колонка должна быть "
                "кортежем (header, key) или dict"
            )

        return result

    @staticmethod
    def normalize_rows(rows: list, columns: list[dict]) -> list[dict]:
        """Приводит строки к row-config-контракту.

        Вход:
            rows — список:
                ["A-1", "Товар", "100.00"] — компактная строка;
                ["A-2"] — хвостовые значения станут пустыми;
                {"data": {...}, "key": "...", "widget": ...} —
                    продвинутая строка;
                None — строка пропускается.

            Ключ data в dict-строке зарезервирован: если он есть,
            его значение обязано быть dict.
            columns — нормализованные колонки.

        Выход:
            list[dict] с ключами data / key / widget.

        Роль:
            Позиционные значения раскладываются по ключам колонок.
            None нормализуется в пустую строку.
        """
        keys = [column["key"] for column in columns]
        result = []

        for index, row in enumerate(rows):
            if row is None:
                continue
            if isinstance(row, (tuple, list)):
                if len(row) > len(keys):
                    raise ValueError(
                        "CompositeTableFactory: в строке "
                        f"{index} больше значений, чем колонок"
                    )
                values = list(row) + [None] * (
                    len(keys) - len(row)
                )
                data = {
                    key: CompositeTableFactory._normalize_value(value)
                    for key, value in zip(keys, values)
                }
                result.append({"data": data})
                continue

            if isinstance(row, dict):
                if "data" in row:
                    if not isinstance(row["data"], dict):
                        raise ValueError(
                            "CompositeTableFactory: в строке "
                            f"{index} ключ data должен быть dict"
                        )
                    data = CompositeTableFactory._normalize_row_data(
                        row["data"], keys,
                    )
                    row_config = dict(row)
                    row_config["data"] = data
                    result.append(row_config)
                else:
                    data = CompositeTableFactory._normalize_row_data(
                        row, keys,
                    )
                    result.append({"data": data})
                continue

            raise ValueError(
                "CompositeTableFactory: строка должна быть "
                "списком, кортежем или dict"
            )

        return result

    @staticmethod
    def _normalize_row_data(data: dict, keys: list[str]) -> dict:
        """Дополняет row_data недостающими ключами.

        Вход:
            data — исходный словарь строки.
            keys — ключи колонок.

        Выход:
            Новый dict с заполненными ключами колонок.

        Роль:
            Сохраняет дополнительные ключи, чтобы sort_key и
            resolver могли брать служебные данные.
        """
        result = dict(data)
        for key in keys:
            if key not in result:
                result[key] = ""
            else:
                result[key] = CompositeTableFactory._normalize_value(
                    result[key],
                )
        return result

    @staticmethod
    def _normalize_value(value):
        """Нормализует пустое значение ячейки.

        Вход:
            value — значение из компактной строки.

        Выход:
            "" для None, иначе исходное значение.

        Роль:
            None в контракте означает пустую ячейку, а не текст
            "None" в LabelFactory.
        """
        if value is None:
            return ""
        return value