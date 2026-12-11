"""
Композитная таблица со строками-виджетами.

Содержит:
    CompositeTable — кастомная таблица на QScrollArea + QVBoxLayout.
    Поддерживает колонки, заголовки, сортировку, dynamic-колонки,
    встроенные кнопки добавления/удаления/возврата и сигналы.

Роль в программе:
    Универсальный инфраструктурный элемент для таблиц со сложными
    виджетами в ячейках. Не использует QTableWidget.
"""

import uuid
from decimal import Decimal

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QLabel, QPushButton, QLineEdit,
    QTextEdit, QSpinBox, QDateEdit, QDateTimeEdit, QComboBox,
)

from ui.factories.composite_table_factory import CompositeTableFactory
from ui.factories.factories import (
    ButtonFactory, LabelFactory, LayoutFactory, LayoutEdge,
    ListWidgetFactory,
)
from ui.styles import (
    WidgetStyle, ColorCalculator, BackgroundResolver,
)

class CompositeTable(QWidget):
    """Композитная таблица со строками-виджетами.

    Сигналы:
        row_clicked(object) — клик по строке, передаёт ключ строки.
        cell_signal(object, str, str, object) — сигнал ячейки с
            контекстом (row_key, column_key, signal_name, args).
        header_clicked(str) — клик по сортируемому заголовку.
        dynamic_variant_changed(object, str, object) — смена
            dynamic-варианта (row_key, column_key, variant_key).
        add_requested() — нажата встроенная кнопка «Добавить».
    """

    row_clicked = Signal(object)
    cell_signal = Signal(object, str, str, object)
    header_clicked = Signal(str)
    dynamic_variant_changed = Signal(object, str, object)
    add_requested = Signal()

    _DEFAULT_SETTINGS = {
        "bg_color": None,
        "sorting_enabled": False,
        "selection_mode": "none",
        "disposals": "none",
        "add_button_position": "footer_left",
        "show_add_button": False,
        "show_undo_button": False,
        "show_delete_button": False,
        "dynamic_context_signals": True,
        "row_spacing": 2,
        "header_spacing": 2,
        "column_spacing": 4,
        "margins": (0, 0, 0, 0),
        "scrollbar_width": 12,
        "scrollbar_radius": 6,
    }

    def __init__(self, parent=None, config: dict = None):
        """Конструктор.

        Вход:
            parent — родитель.
            config — словарь:
                settings — общие настройки;
                columns — список колонок;
                rows — список строк (опционально).
        """
        super().__init__(parent)

        config = config or {}
        self.settings = self._DEFAULT_SETTINGS.copy()
        self.settings.update(config.get("settings", {}))

        self._catalog = (
            config.get("catalog")
            if config.get("catalog") is not None
            else getattr(parent, "element_catalog", None)
        )
        self._logger = (
            config.get("logger")
            if config.get("logger") is not None
            else getattr(parent, "logger", None)
        )

        explicit_bg = self.settings.get("bg_color")
        if explicit_bg is None:
            parent_bg = BackgroundResolver.resolve_parent_bg(
                parent, (40, 40, 40),
            )
            self._bg_color = ColorCalculator.shift_from_peak(parent_bg)
        else:
            self._bg_color = explicit_bg

        self._header_bg = ColorCalculator.shift_from_peak(
            self._bg_color,
        )

        self._columns = []
        self._column_by_key = {}
        self._row_records = []
        self._row_by_key = {}
        self._removed_stack = []
        self._selected_keys = set()
        self._header_row = None
        self._header_cells = {}
        self._header_containers = {}
        self._sort_column_key = None
        self._sort_desc = False
        self._dynamic_enabled = False
        self._column_layout = {}

        self._build_ui()

        columns = config.get("columns") or []
        if columns:
            self.set_columns(columns)

        rows = config.get("rows") or []
        for row in rows:
            self.add_row(
                row.get("data", {}),
                row_key=row.get("key"),
                row_widget=row.get("widget"),
            )

    # ---------- Сборка ----------

    def _build_ui(self) -> None:
        """Собирает скролл и нижнюю панель."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*self.settings["margins"])
        layout.setSpacing(0)
        self._main_layout = layout

        scroll, content_widget, content_layout = (
            ListWidgetFactory.create_scroll_container(
                self,
                spacing=self.settings["row_spacing"],
                bg_color=self._bg_color,
            )
        )
        self._scroll = scroll
        self._content_widget = content_widget
        self._content_layout = content_layout

        layout.addWidget(scroll, 1)
        self._footer = None
        self._rebuild_footer()

    def _rebuild_footer(self) -> None:
        """Пересобирает нижнюю панель по настройкам."""
        if self._footer is not None:
            self._main_layout.removeWidget(self._footer)
            self._footer.deleteLater()
            self._footer = None

        show_add = (
            self.settings.get("show_add_button", False)
            and self.settings.get("add_button_position", "none") != "none"
        )
        show_undo = (
            self.settings.get("show_undo_button", False)
            and bool(self._removed_stack)
        )

        if not show_add and not show_undo:
            return

        buttons = []
        if show_add:
            add_btn = ButtonFactory.create_button(
                self, "Добавить", self._bg_color,
                padding="6px 12px",
            )
            add_btn.clicked.connect(self.add_requested.emit)
            buttons.append(add_btn)

        if show_undo:
            undo_btn = ButtonFactory.create_button(
                self, "Вернуть", self._bg_color,
                padding="6px 12px",
            )
            undo_btn.clicked.connect(self.undo_last_removed)
            buttons.append(undo_btn)

        position = self.settings.get("add_button_position", "footer_left")
        stretches = None
        if position == "footer_center":
            stretches = {0: 1}
        elif position == "footer_right":
            stretches = {0: {LayoutEdge.LEFT: 1}}
        elif position == "footer_left":
            stretches = {0: {LayoutEdge.RIGHT: 1}}

        self._footer = LayoutFactory.create_row(
            self,
            *buttons,
            spacing=6,
            margins=(0, 4, 0, 0),
            stretches=stretches,
        )
        self._main_layout.addWidget(self._footer)

    # ---------- Колонки ----------

    @staticmethod
    def _deep_merge(base: dict, override: dict) -> dict:
        """Глубоко сливает словари настроек."""
        result = dict(base)
        for key, value in override.items():
            if (
                    isinstance(value, dict)
                    and isinstance(result.get(key), dict)
            ):
                result[key] = CompositeTable._deep_merge(
                    result[key], value,
                )
            else:
                result[key] = value
        return result

    def _column_settings(self, column: dict) -> dict:
        """Возвращает настройки колонки с учётом общих."""
        return self._deep_merge(
            self.settings,
            column.get("settings", {}),
        )

    def set_columns(self, columns: list[dict]) -> None:
        """Задаёт колонки таблицы.

        Вход:
            columns — список словарей:
                key — ключ колонки;
                header — строка или QWidget;
                settings — переопределения;
                cell_factory — callable(row_key, row_data) -> QWidget;
                sort_key — callable(row_data, cell_widget) или список;
                dynamic — bool;
                variants — dict variant_key -> dict:
                    widget_factory — callable(row_key, row_data);
                    widget — QWidget;
                    sort_key — callable(row_data, cell_widget);
                    header — строка.
        """
        self.clear_rows()
        self._columns = []
        self._column_by_key = {}
        self._dynamic_enabled = False

        for column in columns:
            key = (column.get("key") or "").strip()
            if not key:
                raise ValueError(
                    "CompositeTable.set_columns: у колонки нет key"
                )
            self._columns.append(column)
            self._column_by_key[key] = column
            if column.get("dynamic"):
                self._dynamic_enabled = True

        self._rebuild_header()

    def _create_header_widget(self, column: dict):
        """Создаёт виджет заголовка колонки."""
        header = column.get("header", column.get("key", ""))
        if isinstance(header, QWidget):
            return header
        if isinstance(header, dict):
            widget = header.get("widget")
            if isinstance(widget, QWidget):
                return widget
            text = header.get("text", "")
        else:
            text = str(header)

        return LabelFactory.create_label(
            self,
            text,
            bg_color=(0, 0, 0, 0),
            text_color=ColorCalculator.text_for(self._header_bg),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )

    def _has_delete_column(self) -> bool:
        """Проверяет, нужна ли колонка удаления.

        Выход:
            True, если show_delete_button=True и disposals
            не равен none.
        """
        return (
                bool(self.settings.get("show_delete_button", False))
                and self.settings.get("disposals", "none") != "none"
        )

    def _rebuild_header(self) -> None:
        """Пересобирает строку заголовков."""
        if self._header_row is not None:
            self._content_layout.removeWidget(self._header_row)
            self._header_row.deleteLater()
            self._header_row = None
            self._header_cells = {}
            self._header_containers = {}

        if not self._columns:
            return

        widgets = []
        element_stretches = {}
        column_index = 0

        if (
                self._has_delete_column()
                and self.settings.get("disposals") == "left"
        ):
            empty = LabelFactory.create_label(
                self, "",
                bg_color=(0, 0, 0, 0),
            )
            container = self._wrap_cell(empty, None)
            widgets.append(container)
            column_index += 1

        for column in self._columns:
            key = column["key"]
            raw_header = self._create_header_widget(column)
            sortable = self._is_sortable(column)

            if sortable:
                header_interactive = column.get(
                    "header_interactive", False,
                )
                if not header_interactive:
                    raw_header.setAttribute(
                        Qt.WA_TransparentForMouseEvents, True,
                    )

                indicator = LabelFactory.create_label(
                    self,
                    "⇅",
                    bg_color=(0, 0, 0, 0),
                    clickable=True,
                    on_click=lambda k=key:
                    self._on_header_sort_clicked(k),
                )
                header_widget = LayoutFactory.create_row(
                    self,
                    raw_header,
                    indicator,
                    spacing=4,
                    margins=(0, 0, 0, 0),
                    element_stretches={0: 1},
                )
            else:
                header_widget = raw_header

            container = self._wrap_cell(header_widget, key)
            if sortable:
                container.mousePressEvent = (
                    lambda event, k=key:
                    self._on_header_container_press(event, k)
                )

            widgets.append(container)
            self._header_cells[key] = raw_header
            self._header_containers[key] = container

            col_settings = self._column_settings(column)
            width = col_settings.get("width")
            if width:
                container.setFixedWidth(width)
            stretch = col_settings.get("stretch", 0)
            if stretch:
                element_stretches[column_index] = stretch
            column_index += 1

        if (
                self._has_delete_column()
                and self.settings.get("disposals") == "right"
        ):
            empty = LabelFactory.create_label(
                self, "",
                bg_color=(0, 0, 0, 0),
            )
            widgets.append(self._wrap_cell(empty, None))

        header_bg = self._header_bg
        self._header_row = LayoutFactory.create_row(
            self._content_widget,
            *widgets,
            spacing=self.settings["column_spacing"],
            margins=(0, 2, 0, 2),
            element_stretches=element_stretches,
        )
        self._header_row.setObjectName(
            f"composite_table_header_{id(self)}"
        )
        WidgetStyle.apply_panel(
            self._header_row, header_bg, border_radius=6,
        )
        self._content_layout.insertWidget(0, self._header_row)

    def _wrap_cell(self, widget: QWidget, column_key):
        """Оборачивает виджет ячейки в контейнер."""
        container = LayoutFactory.create_row(
            self._content_widget,
            widget,
            spacing=0,
            margins=(2, 0, 2, 0),
        )
        container._composite_column_key = column_key
        return container

    def _is_sortable(self, column: dict) -> bool:
        """Проверяет, сортируема ли колонка."""
        col_settings = self._column_settings(column)
        enabled = col_settings.get(
            "sorting_enabled",
            self.settings.get("sorting_enabled", False),
        )
        if not enabled:
            return False
        if column.get("dynamic"):
            variants = column.get("variants") or {}
            return any(
                variant.get("sort_key")
                for variant in variants.values()
            )
        return bool(column.get("sort_key"))

    # ---------- Строки ----------

    def add_row(self, row_data: dict, row_key=None,
                row_widget: QWidget = None):
        """Добавляет строку.

        Вход:
            row_data — данные строки.
            row_key — стабильный ключ. None → uuid.
            row_widget — готовая строка-виджет. Если задана,
                         колонки не создают ячейки.

        Выход:
            row_key.
        """
        if row_key is None:
            row_key = uuid.uuid4().hex

        if row_key in self._row_by_key:
            raise ValueError(
                f"CompositeTable.add_row: ключ {row_key!r} уже есть"
            )

        cells = {}
        variant_keys = {}
        cell_containers = {}

        if row_widget is not None:
            row_container = row_widget
            layout = row_container.layout()
        else:
            widgets = []
            element_stretches = {}
            column_index = 0

            if (
                    self._has_delete_column()
                    and self.settings.get("disposals") == "left"
            ):
                delete_btn = self._create_delete_button(row_key)
                widgets.append(self._wrap_cell(delete_btn, None))
                column_index += 1

            for column in self._columns:
                key = column["key"]
                cell_widget, variant_key = self._create_cell_widget(
                    column, row_key, row_data,
                )
                self._apply_cell_style(cell_widget)
                cells[key] = cell_widget
                if variant_key is not None:
                    variant_keys[key] = variant_key
                container = self._wrap_cell(cell_widget, key)
                cell_containers[key] = container
                widgets.append(container)

                col_settings = self._column_settings(column)
                width = col_settings.get("width")
                if width:
                    container.setFixedWidth(width)
                stretch = col_settings.get("stretch", 0)
                if stretch:
                    element_stretches[column_index] = stretch
                column_index += 1

            if (
                    self._has_delete_column()
                    and self.settings.get("disposals") == "right"
            ):
                delete_btn = self._create_delete_button(row_key)
                widgets.append(self._wrap_cell(delete_btn, None))

            row_container = LayoutFactory.create_row(
                self._content_widget,
                *widgets,
                spacing=self.settings["column_spacing"],
                margins=(0, 2, 0, 2),
                element_stretches=element_stretches,
            )
            layout = row_container.layout()

        row_container.setObjectName(
            f"composite_table_row_{id(self)}_{row_key}"
        )
        if row_widget is None:
            WidgetStyle.apply_panel(
                row_container, (0, 0, 0, 0), border_radius=4,
            )

        row_container.mousePressEvent = (
            lambda event, k=row_key:
            self._on_row_mouse_press(event, k)
        )

        record = {
            "key": row_key,
            "data": row_data,
            "widget": row_container,
            "cells": cells,
            "variant_keys": variant_keys,
            "containers": cell_containers,
            "layout": layout,
        }
        self._row_records.append(record)
        self._row_by_key[row_key] = record
        self._content_layout.addWidget(row_container)

        self._apply_column_widths()
        self._apply_column_stretch()
        self._update_dynamic_headers()
        if self._sort_column_key is not None:
            self._sort_rows()

        return row_key

    def _create_delete_button(self, row_key):
        """Создаёт кнопку удаления строки."""
        btn = ButtonFactory.create_delete_button(
            self,
            callback=lambda k=row_key: self.remove_row(k),
        )
        return btn

    def _create_cell_widget(self, column: dict, row_key, row_data):
        """Создаёт виджет ячейки.

        Выход:
            (widget, variant_key_or_None).
        """
        if column.get("dynamic"):
            variants = column.get("variants") or {}
            resolver = column.get("resolver")
            if resolver is None:
                raise ValueError(
                    "CompositeTable: dynamic-колонка без resolver"
                )
            variant_key = resolver(row_key, row_data)
            variant = variants.get(variant_key)
            if variant is None:
                raise ValueError(
                    f"CompositeTable: нет варианта {variant_key!r}"
                )
            widget = self._create_from_variant(
                variant, row_key, row_data,
            )
            return widget, variant_key

        factory = column.get("cell_factory")
        if factory is not None:
            return factory(row_key, row_data), None

        widget = column.get("widget")
        if isinstance(widget, QWidget):
            return widget, None

        value = row_data.get(column["key"], "")
        text = "" if value is None else str(value)
        return LabelFactory.create_label(
            self,
            text,
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        ), None

    def _create_from_variant(self, variant: dict,
                             row_key, row_data):
        """Создаёт виджет по variant."""
        factory = variant.get("widget_factory")
        if factory is not None:
            return factory(row_key, row_data)

        widget = variant.get("widget")
        if isinstance(widget, QWidget):
            return widget

        return LabelFactory.create_label(
            self,
            str(variant.get("text", "")),
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )

    def remove_row(self, row_key) -> bool:
        """Удаляет строку и кладёт её в стек возврата."""
        record = self._row_by_key.get(row_key)
        if record is None:
            return False

        index = self._row_records.index(record)
        self._content_layout.removeWidget(record["widget"])
        self._removed_stack.append((index, record))
        self._row_records.remove(record)
        del self._row_by_key[row_key]
        self._selected_keys.discard(row_key)

        self._update_dynamic_headers()
        self._rebuild_footer()
        return True

    def undo_last_removed(self) -> bool:
        """Возвращает последнюю удалённую строку."""
        if not self._removed_stack:
            return False

        index, record = self._removed_stack.pop()
        self._row_records.insert(index, record)
        self._row_by_key[record["key"]] = record
        self._content_layout.addWidget(record["widget"])

        self._update_dynamic_headers()
        self._rebuild_footer()
        return True

    def refresh_row(self, row_key, row_data: dict = None,
                    force: bool = False) -> bool:
        """Пересобирает dynamic-ячейки строки.

        Вход:
            row_key — ключ строки.
            row_data — новые данные строки или None.
            force — True пересоздать ячейку даже если variant
                    не изменился.

        Выход:
            True, если строка обновлена.
        """
        record = self._row_by_key.get(row_key)
        if record is None:
            return False

        if not record["containers"]:
            return False

        if row_data is not None:
            record["data"] = row_data

        layout = record["widget"].layout()
        if layout is None:
            return False

        changed = False
        for column in self._columns:
            if not column.get("dynamic"):
                continue

            key = column["key"]
            resolver = column.get("resolver")
            if resolver is None:
                continue

            old_variant = record["variant_keys"].get(key)
            new_variant = resolver(row_key, record["data"])
            if new_variant == old_variant and not force:
                continue

            new_widget, _ = self._create_cell_widget(
                column, row_key, record["data"],
            )
            self._apply_cell_style(new_widget)
            old_container = record["containers"].get(key)
            new_container = self._wrap_cell(new_widget, key)

            index = self._find_layout_index(layout, old_container)
            if index >= 0:
                layout.removeWidget(old_container)
                old_container.deleteLater()
                layout.insertWidget(index, new_container)
            else:
                layout.addWidget(new_container)

            record["cells"][key] = new_widget
            record["containers"][key] = new_container
            record["variant_keys"][key] = new_variant
            changed = True

            self.dynamic_variant_changed.emit(
                row_key, key, new_variant,
            )

        if changed:
            self._apply_column_widths()
            self._apply_column_stretch()
            self._update_dynamic_headers()

        return True

    @staticmethod
    def _find_layout_index(layout, widget) -> int:
        """Возвращает индекс виджета в layout или -1."""
        if widget is None:
            return -1
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is not None and item.widget() is widget:
                return index
        return -1

    def clear_rows(self) -> None:
        """Очищает все строки."""
        for record in list(self._row_records):
            self._content_layout.removeWidget(record["widget"])
            record["widget"].deleteLater()
        self._row_records.clear()
        self._row_by_key.clear()
        self._removed_stack.clear()
        self._selected_keys.clear()
        self._rebuild_footer()

    # ---------- Dynamic-заголовки ----------

    def _update_dynamic_headers(self) -> None:
        """Обновляет заголовки dynamic-колонок по фактическим строкам."""
        for column in self._columns:
            if not column.get("dynamic"):
                continue

            key = column["key"]
            variants = column.get("variants") or {}
            present = []
            for record in self._row_records:
                variant_key = record["variant_keys"].get(key)
                if variant_key is None:
                    continue
                if variant_key not in present:
                    present.append(variant_key)

            header_widget = self._header_cells.get(key)
            if header_widget is None:
                continue
            if not hasattr(header_widget, "setText"):
                continue

            if not present:
                texts = [
                    str(v.get("header", v_key))
                    for v_key, v in variants.items()
                ]
                header_widget.setText(" / ".join(texts))
            elif len(present) == 1:
                variant = variants.get(present[0], {})
                header_widget.setText(
                    str(variant.get("header", present[0]))
                )
            else:
                texts = [
                    str(variants.get(v_key, {}).get("header", v_key))
                    for v_key in present
                ]
                header_widget.setText(" / ".join(texts))

    # ---------- Сортировка ----------

    def _on_header_sort_clicked(self, column_key: str) -> None:
        """Переключает сортировку по колонке."""
        column = self._column_by_key.get(column_key)
        if column is None or not self._is_sortable(column):
            return

        if self._sort_column_key == column_key:
            self._sort_desc = not self._sort_desc
        else:
            self._sort_column_key = column_key
            self._sort_desc = False

        self.header_clicked.emit(column_key)
        self._sort_rows()

    def _on_header_container_press(self, event, column_key: str) -> None:
        """Сортирует по клику на контейнер заголовка.

        Вход:
            event — событие мыши.
            column_key — ключ колонки.
        """
        if event.button() == Qt.LeftButton:
            self._on_header_sort_clicked(column_key)
            event.accept()
            return
        event.ignore()

    def _sort_rows(self) -> None:
        """Сортирует строки по выбранной колонке."""
        column = self._column_by_key.get(self._sort_column_key)
        if column is None:
            return

        def key_func(record):
            values = self._get_sort_values(record, column)
            return tuple(
                self._safe_sort_value(value)
                for value in values
            )

        self._row_records.sort(
            key=key_func, reverse=self._sort_desc,
        )

        for record in self._row_records:
            self._content_layout.removeWidget(record["widget"])
        for record in self._row_records:
            self._content_layout.addWidget(record["widget"])

    def _get_sort_values(self, record: dict, column: dict) -> list:
        """Возвращает значения сортировки для строки."""
        key = column["key"]
        cell_widget = record["cells"].get(key)

        if column.get("dynamic"):
            variant_key = record["variant_keys"].get(key)
            variant = (column.get("variants") or {}).get(
                variant_key, {},
            )
            sort_key = variant.get("sort_key")
            if sort_key is not None:
                return self._call_sort_key(
                    sort_key, record["data"], cell_widget,
                )
            return [self._widget_text(cell_widget)]

        sort_key = column.get("sort_key")
        if sort_key is None:
            return [self._widget_text(cell_widget)]

        return self._call_sort_key(
            sort_key, record["data"], cell_widget,
        )

    @staticmethod
    def _call_sort_key(sort_key, row_data, cell_widget) -> list:
        """Вызывает sort_key и нормализует результат к списку."""
        if isinstance(sort_key, (list, tuple)):
            result = []
            for item in sort_key:
                value = item(row_data, cell_widget)
                if isinstance(value, (list, tuple)):
                    result.extend(value)
                else:
                    result.append(value)
            return result

        value = sort_key(row_data, cell_widget)
        if isinstance(value, (list, tuple)):
            return list(value)
        return [value]

    @staticmethod
    def _widget_text(widget) -> str:
        """Возвращает текст виджета или пустую строку."""
        if widget is None:
            return ""
        text_method = getattr(widget, "text", None)
        if callable(text_method):
            try:
                return str(text_method())
            except Exception:
                return ""
        return ""

    @staticmethod
    def _safe_sort_value(value):
        """Приводит значение к безопасному для сравнения виду."""
        if value is None:
            return (0, "")
        if isinstance(value, (int, float, Decimal)):
            return (1, float(value))
        if isinstance(value, (list, tuple)):
            return (
                2,
                tuple(
                    CompositeTable._safe_sort_value(item)
                    for item in value
                ),
            )
        return (3, str(value))

    # ---------- Доступ ----------

    def cell_widget(self, row_key, column_key):
        """Возвращает виджет ячейки или None."""
        record = self._row_by_key.get(row_key)
        if record is None:
            return None
        return record["cells"].get(column_key)

    def connect_cell_signal(self, row_key, column_key,
                            signal_name: str, callback=None) -> bool:
        """Подключается к сигналу ячейки с контекстом.

        В dynamic-таблицах контекстная надстройка игнорируется.
        Возвращает False, если подключение невозможно.
        """
        if self._dynamic_enabled:
            return False

        widget = self.cell_widget(row_key, column_key)
        if widget is None:
            return False

        signal = getattr(widget, signal_name, None)
        if signal is None:
            return False

        def wrapper(*args):
            self.cell_signal.emit(
                row_key, column_key, signal_name, args,
            )
            if callback is not None:
                callback(row_key, column_key, *args)

        signal.connect(wrapper)
        return True

    def get_data(self) -> list[dict]:
        """Возвращает данные строк."""
        result = []
        for record in self._row_records:
            widget = record["widget"]
            getter = getattr(widget, "get_data", None)
            if callable(getter):
                result.append(getter())
            else:
                result.append(record["data"])
        return result

    def row_keys(self) -> list:
        """Возвращает ключи строк в текущем порядке."""
        return [record["key"] for record in self._row_records]

    def selected_keys(self) -> list:
        """Возвращает ключи выделенных строк в текущем порядке."""
        return [
            record["key"]
            for record in self._row_records
            if record["key"] in self._selected_keys
        ]

    # ---------- Ширины ----------

    def set_column_width(self, column_key: str, width: int) -> None:
        """Задаёт фиксированную ширину колонки."""
        self._column_layout.setdefault(column_key, {})["width"] = width
        self._apply_column_widths()

    def set_column_stretch(self, column_key: str, stretch: int) -> None:
        """Задаёт stretch колонки."""
        self._column_layout.setdefault(column_key, {})["stretch"] = stretch
        self._apply_column_stretch()

    def set_column_auto_width(self, column_key: str) -> None:
        """Включает автоширину колонки."""
        self._column_layout.setdefault(column_key, {})["width"] = None
        self._column_layout.setdefault(column_key, {})["stretch"] = 1
        self._apply_column_widths()
        self._apply_column_stretch()

    def _apply_column_widths(self) -> None:
        """Применяет ширины к заголовкам и строкам."""
        for column_key, settings in self._column_layout.items():
            width = settings.get("width")
            containers = []
            container = self._header_containers.get(column_key)
            if container is not None:
                containers.append(container)
            for record in self._row_records:
                cell_container = record["containers"].get(column_key)
                if cell_container is not None:
                    containers.append(cell_container)

            for container in containers:
                if width:
                    container.setFixedWidth(width)
                else:
                    container.setMinimumWidth(0)
                    container.setMaximumWidth(16777215)

    def _apply_column_stretch(self) -> None:
        """Применяет stretch к заголовку и строкам."""
        for column_key, settings in self._column_layout.items():
            stretch = settings.get("stretch", 0)
            self._apply_stretch_to_layout(
                self._header_row, column_key, stretch,
            )
            for record in self._row_records:
                self._apply_stretch_to_layout(
                    record["widget"], column_key, stretch,
                )

    def _apply_stretch_to_layout(self, row_widget,
                                 column_key: str, stretch: int) -> None:
        """Устанавливает stretch для колонки в layout строки."""
        if row_widget is None:
            return
        layout = row_widget.layout()
        if layout is None:
            return

        index = 0
        if (
                self._has_delete_column()
                and self.settings.get("disposals") == "left"
        ):
            index += 1

        for column in self._columns:
            if column["key"] == column_key:
                layout.setStretch(index, stretch)
                return
            index += 1

    # ---------- События ----------

    def _on_row_mouse_press(self, event, row_key) -> None:
        """Обрабатывает клик по строке.

        Сигнал row_clicked эмитится всегда. Режим выделения
        влияет только на визуальное выделение.
        """
        if event.button() != Qt.LeftButton:
            event.ignore()
            return

        self.row_clicked.emit(row_key)
        self._handle_row_selection(row_key, event.modifiers())
        event.accept()

    def _handle_row_selection(self, row_key, modifiers) -> None:
        """Обновляет набор выделенных строк.

        Вход:
            row_key — ключ строки.
            modifiers — модификаторы события мыши.
        """
        mode = self.settings.get("selection_mode", "none")
        if mode == "none":
            return

        if mode == "single":
            self._selected_keys = {row_key}
        elif mode == "multi":
            if modifiers & Qt.ControlModifier:
                if row_key in self._selected_keys:
                    self._selected_keys.discard(row_key)
                else:
                    self._selected_keys.add(row_key)
            else:
                self._selected_keys = {row_key}

        self._apply_selection_styles()

    @staticmethod
    def _border_css(style) -> str:
        """Собирает CSS-рамку из ElementStyle."""
        if style.border_color is None or style.border_width <= 0:
            return "none"
        return (
            f"{style.border_width}px solid "
            f"{ColorCalculator.to_str(style.border_color)}"
        )

    def _apply_cell_style(self, widget) -> None:
        """Применяет ElementStyle к виджету ячейки.

        Вход:
            widget — виджет ячейки.

        Роль:
            Таблица передаёт свой цвет интерпретатору фабрики,
            получает ElementStyle и применяет его.
            Сначала ищется общий протокол apply_element_style,
            затем профильные WidgetStyle.apply_*, затем fallback
            через apply_panel.
        """
        if widget is None:
            return

        style = CompositeTableFactory.interpret_element(
            widget, self._bg_color, self._catalog, self._logger,
        )
        border = self._border_css(style)

        apply_method = getattr(widget, "apply_element_style", None)
        if callable(apply_method):
            apply_method(style)
            return

        if isinstance(widget, QLabel):
            WidgetStyle.apply_label(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QPushButton):
            WidgetStyle.apply_button(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QLineEdit):
            WidgetStyle.apply_line_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QTextEdit):
            WidgetStyle.apply_text_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QSpinBox):
            WidgetStyle.apply_spin_box(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QDateEdit):
            WidgetStyle.apply_date_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QDateTimeEdit):
            WidgetStyle.apply_datetime_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        if isinstance(widget, QComboBox):
            WidgetStyle.apply_combo_box(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
            )
            return

        WidgetStyle.apply_panel(
            widget, style.bg_color,
            border=border, border_radius=style.border_radius,
        )

    def _apply_selection_styles(self) -> None:
        """Применяет фон к строкам по состоянию выделения."""
        normal_bg = (0, 0, 0, 0)
        selected_bg = self._header_bg

        for record in self._row_records:
            bg = (
                selected_bg
                if record["key"] in self._selected_keys
                else normal_bg
            )
            WidgetStyle.apply_panel(
                record["widget"], bg, border_radius=4,
            )