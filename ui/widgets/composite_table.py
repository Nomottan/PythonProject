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
    row_removed = Signal(object)
    row_restored = Signal(object)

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

    def __init__(self, parent=None, config: dict = None,
                 logger=None, bg_color=None):
        """Конструктор.

        Вход:
            parent — родитель.
            config — словарь:
                settings — общие настройки;
                columns — список колонок;
                rows — список строк (опционально).
            logger — LoggerV2 или None.
            bg_color — цвет таблицы или None.
        """
        super().__init__(parent)

        config = dict(config or {})
        if logger is not None:
            config["logger"] = logger
        if bg_color is not None:
            settings = dict(config.get("settings") or {})
            settings["bg_color"] = bg_color
            config["settings"] = settings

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
        self._debug(
            "CompositeTable.__init__: вход "
            f"columns={len(config.get('columns') or [])}, "
            f"rows={len(config.get('rows') or [])}, "
            f"bg_color={self._bg_color!r}"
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
        self._header_scrollbar_spacer = None
        self._outer_content = None
        self._outer_layout = None
        self._rows_scroll = None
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
        self._debug(
            "CompositeTable.__init__: выход "
            f"columns={len(self._columns)}, "
            f"rows={len(self._row_records)}"
        )

    def _debug(self, message: str) -> None:
        """Пишет debug в логгер таблицы.

        Вход:
            message — текст сообщения.
        """
        if self._logger is not None:
            self._logger.debug(message)

    # ---------- Сборка ----------

    def _build_ui(self) -> None:
        """Собирает скролл и нижнюю панель."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*self.settings["margins"])
        layout.setSpacing(0)
        self._main_layout = layout

        header_scroll, header_content, header_layout = (
            ListWidgetFactory.create_scroll_container(
                self,
                spacing=0,
                bg_color=self._bg_color,
            )
        )
        header_scroll.setWidgetResizable(True)
        header_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        header_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        header_scroll.setFixedHeight(0)

        rows_scroll, rows_content, rows_layout = (
            ListWidgetFactory.create_scroll_container(
                self,
                spacing=self.settings["row_spacing"],
                bg_color=self._bg_color,
            )
        )
        rows_scroll.setWidgetResizable(True)
        rows_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        rows_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        layout.addWidget(header_scroll)
        layout.addWidget(rows_scroll, 1)

        self._scroll = rows_scroll
        self._header_scroll = header_scroll
        self._header_content = header_content
        self._header_layout = header_layout
        self._rows_scroll = rows_scroll
        self._content_widget = rows_content
        self._content_layout = rows_layout
        self._content_layout.addStretch(1)

        rows_scroll.horizontalScrollBar().valueChanged.connect(
            self._on_rows_horizontal_scroll,
        )
        rows_scroll.horizontalScrollBar().rangeChanged.connect(
            self._on_rows_horizontal_range_changed,
        )
        rows_scroll.verticalScrollBar().rangeChanged.connect(
            self._on_rows_scroll_range_changed,
        )

        self._footer = None
        self._rebuild_footer()

    def _footer_button_bg(self):
        """Возвращает фон кнопок нижней панели."""
        return ColorCalculator.element_bg_for(
            self._bg_color,
            r_div=1, g_div=1, b_div=1, divisor=8,
        )

    def _rebuild_footer(self) -> None:
        """Пересобирает нижнюю панель по настройкам."""
        if self._footer is not None:
            self._main_layout.removeWidget(self._footer)
            self._footer.hide()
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
        footer_bg = self._footer_button_bg()
        if show_add:
            add_btn = ButtonFactory.create_button(
                self, "Добавить", footer_bg,
                padding="6px 12px",
            )
            add_btn.clicked.connect(
                lambda checked=False: self.add_requested.emit()
            )
            buttons.append(add_btn)

        if show_undo:
            undo_btn = ButtonFactory.create_button(
                self, "Вернуть", footer_bg,
                padding="6px 12px",
            )
            undo_btn.clicked.connect(
                lambda checked=False: self.undo_last_removed()
            )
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
        overrides = {}
        for key in ("width", "stretch", "sorting_enabled", "fit_content"):
            if key in column:
                overrides[key] = column[key]
        overrides.update(column.get("settings", {}))
        return self._deep_merge(
            self.settings,
            overrides,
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
        self._debug(
            f"CompositeTable.set_columns: вход columns={len(columns or [])}"
        )
        self.clear_rows()
        self._columns = []
        self._column_by_key = {}
        self._column_layout = {}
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
        self._debug(
            "CompositeTable.set_columns: выход "
            f"keys={[c['key'] for c in self._columns]}"
        )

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
        if any(column.get("builtin_delete") for column in self._columns):
            return False
        return (
                bool(self.settings.get("show_delete_button", False))
                and self.settings.get("disposals", "none") != "none"
        )

    def _rebuild_header(self) -> None:
        """Пересобирает строку заголовков."""
        self._debug(
            "CompositeTable._rebuild_header: вход "
            f"columns={len(self._columns)}"
        )
        if self._header_row is not None:
            self._header_layout.removeWidget(self._header_row)
            self._header_row.deleteLater()
            self._header_row = None
            self._header_cells = {}
            self._header_containers = {}
            self._header_scrollbar_spacer = None

        if not self._columns:
            self._debug(
                "CompositeTable._rebuild_header: колонок нет"
            )
            if self._header_scroll is not None:
                self._header_scroll.setFixedHeight(0)
            self._update_content_min_width()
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
            container = self._wrap_cell(
                empty, None, self._header_content,
            )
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

            container = self._wrap_cell(
                header_widget, key, self._header_content,
            )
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
            widgets.append(
                self._wrap_cell(empty, None, self._header_content)
            )

        spacer = LabelFactory.create_label(
            self, "", bg_color=(0, 0, 0, 0),
        )
        spacer_width = 0
        if self._rows_scroll is not None:
            bar = self._rows_scroll.verticalScrollBar()
            if bar.maximum() > bar.minimum():
                spacer_width = bar.sizeHint().width()
        spacer.setFixedWidth(spacer_width)
        spacer.setVisible(spacer_width > 0)
        widgets.append(spacer)
        self._header_scrollbar_spacer = spacer

        header_bg = self._header_bg
        self._header_row = LayoutFactory.create_row(
            self._header_content,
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
        self._header_layout.insertWidget(0, self._header_row)
        if self._header_scroll is not None:
            frame = self._header_scroll.frameWidth() * 2
            self._header_scroll.setFixedHeight(
                self._header_row.sizeHint().height() + frame,
            )
        self._update_content_min_width()
        self._debug(
            "CompositeTable._rebuild_header: выход "
            f"header_height={self._header_scroll.height() if self._header_scroll else 0}"
        )
    def _wrap_cell(self, widget: QWidget, column_key, parent=None):
        """Оборачивает виджет ячейки в контейнер."""
        container = LayoutFactory.create_row(
            parent if parent is not None else self._content_widget,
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
        self._debug(
            "CompositeTable.add_row: вход "
            f"row_key={row_key!r}, columns={len(self._columns)}"
        )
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
        self._content_layout.insertWidget(
            self._content_layout.count() - 1,
            row_container,
        )

        self._apply_fit_content_widths()
        self._apply_column_widths()
        self._apply_column_stretch()
        self._update_dynamic_headers()
        if self._sort_column_key is not None:
            self._sort_rows()

        self._update_content_min_width()
        self._debug(
            "CompositeTable.add_row: выход "
            f"row_key={row_key!r}, rows={len(self._row_records)}"
        )
        return row_key

    def _create_delete_button(self, row_key, size=None):
        """Создаёт кнопку удаления строки."""
        btn = ButtonFactory.create_delete_button(
            self,
            callback=lambda checked=False, k=row_key: self.remove_row(k),
            size=size,
            bg_color=self._bg_color,
        )
        return btn

    def _create_cell_widget(self, column: dict, row_key, row_data):
        """Создаёт виджет ячейки.

        Выход:
            (widget, variant_key_or_None).
        """
        if column.get("builtin_delete"):
            return self._create_delete_button(
                row_key,
                size=column.get("delete_button_size"),
            ), None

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
        self._debug(
            f"CompositeTable.remove_row: вход row_key={row_key!r}"
        )
        record = self._row_by_key.get(row_key)
        if record is None:
            self._debug(
                "CompositeTable.remove_row: строка не найдена "
                f"row_key={row_key!r}"
            )
            return False

        index = self._row_records.index(record)
        self._content_layout.removeWidget(record["widget"])
        record["widget"].hide()
        self._removed_stack.append((index, record))
        self._row_records.remove(record)
        del self._row_by_key[row_key]
        self._selected_keys.discard(row_key)
        self.row_removed.emit(row_key)

        self._apply_fit_content_widths()
        self._apply_column_widths()
        self._update_dynamic_headers()
        self._rebuild_footer()
        self._update_content_min_width()
        self._debug(
            "CompositeTable.remove_row: выход "
            f"row_key={row_key!r}, rows={len(self._row_records)}"
        )
        return True

    def undo_last_removed(self) -> bool:
        """Возвращает последнюю удалённую строку."""
        self._debug(
            "CompositeTable.undo_last_removed: вход "
            f"stack={len(self._removed_stack)}"
        )
        if not self._removed_stack:
            self._debug(
                "CompositeTable.undo_last_removed: стек пуст"
            )
            return False

        index, record = self._removed_stack.pop()
        self._row_records.insert(index, record)
        self._row_by_key[record["key"]] = record
        self._content_layout.insertWidget(index, record["widget"])
        record["widget"].show()
        self.row_restored.emit(record["key"])

        self._apply_fit_content_widths()
        self._apply_column_widths()
        self._update_dynamic_headers()
        self._rebuild_footer()
        self._update_content_min_width()
        self._debug(
            "CompositeTable.undo_last_removed: выход "
            f"rows={len(self._row_records)}"
        )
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
        self._debug(
            "CompositeTable.refresh_row: вход "
            f"row_key={row_key!r}, force={force}"
        )
        record = self._row_by_key.get(row_key)
        if record is None:
            self._debug(
                "CompositeTable.refresh_row: строка не найдена "
                f"row_key={row_key!r}"
            )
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
            self._apply_fit_content_widths()
            self._apply_column_widths()
            self._apply_column_stretch()
            self._update_dynamic_headers()
            self._update_content_min_width()

        self._debug(
            "CompositeTable.refresh_row: выход "
            f"row_key={row_key!r}, changed={changed}"
        )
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
        self._debug(
            f"CompositeTable.clear_rows: вход rows={len(self._row_records)}"
        )
        for record in list(self._row_records):
            self._content_layout.removeWidget(record["widget"])
            record["widget"].deleteLater()
        self._row_records.clear()
        self._row_by_key.clear()
        self._removed_stack.clear()
        self._selected_keys.clear()
        self._apply_fit_content_widths()
        self._apply_column_widths()
        self._rebuild_footer()
        self._update_content_min_width()
        self._debug("CompositeTable.clear_rows: выход")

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

        self._update_content_min_width()

    # ---------- Сортировка ----------

    def _on_header_sort_clicked(self, column_key: str) -> None:
        """Переключает сортировку по колонке."""
        self._debug(
            "CompositeTable._on_header_sort_clicked: "
            f"column={column_key!r}"
        )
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
        self._debug(
            "CompositeTable._sort_rows: вход "
            f"column={self._sort_column_key!r}, desc={self._sort_desc}"
        )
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
        for index, record in enumerate(self._row_records):
            self._content_layout.insertWidget(index, record["widget"])
        self._debug(
            "CompositeTable._sort_rows: выход "
            f"rows={len(self._row_records)}"
        )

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
        self._debug(
            "CompositeTable.set_column_width: "
            f"column={column_key!r}, width={width}"
        )
        self._column_layout.setdefault(column_key, {})["width"] = width
        self._apply_column_widths()

    def set_column_stretch(self, column_key: str, stretch: int) -> None:
        """Задаёт stretch колонки."""
        self._debug(
            "CompositeTable.set_column_stretch: "
            f"column={column_key!r}, stretch={stretch}"
        )
        self._column_layout.setdefault(column_key, {})["stretch"] = stretch
        self._apply_column_stretch()

    def set_column_auto_width(self, column_key: str) -> None:
        """Включает автоширину колонки."""
        self._debug(
            "CompositeTable.set_column_auto_width: "
            f"column={column_key!r}"
        )
        self._column_layout.setdefault(column_key, {})["width"] = None
        self._column_layout.setdefault(column_key, {})["stretch"] = 1
        self._apply_column_widths()
        self._apply_column_stretch()

    @staticmethod
    def _width_hint(widget) -> int:
        """Возвращает ширину sizeHint виджета или его layout."""
        if widget is None:
            return 0
        layout = widget.layout()
        if layout is not None:
            return layout.sizeHint().width()
        return widget.sizeHint().width()

    def _on_rows_horizontal_scroll(self, value: int) -> None:
        """Синхронизирует горизонтальный скролл заголовка."""
        if self._header_scroll is None:
            return
        self._header_scroll.horizontalScrollBar().setValue(value)

    def _on_rows_horizontal_range_changed(self, minimum, maximum) -> None:
        """Синхронизирует заголовок при изменении диапазона."""
        if self._rows_scroll is None:
            return
        self._on_rows_horizontal_scroll(
            self._rows_scroll.horizontalScrollBar().value(),
        )

    def _on_rows_scroll_range_changed(self, minimum, maximum) -> None:
        """Реакция на изменение диапазона вертикального скролла."""
        self._update_header_scrollbar_spacer()

    def _update_header_scrollbar_spacer(self) -> None:
        """Синхронизирует правый спейсер заголовка.

        Роль:
            Когда у вертикального скролла строк появляется полоса,
            заголовок резервирует такую же ширину справа. Колонки
            остаются выровненными.
        """
        spacer = self._header_scrollbar_spacer
        if spacer is None or self._rows_scroll is None:
            return

        bar = self._rows_scroll.verticalScrollBar()
        if bar.maximum() > bar.minimum():
            width = bar.sizeHint().width()
        else:
            width = 0

        spacer.setFixedWidth(width)
        spacer.setVisible(width > 0)
        self._update_content_min_width()

    def _update_content_min_width(self) -> None:
        """Выставляет минимальную ширину контента строк и заголовка.

        Роль:
            Ширина строк равна самой широкой строке. Ширина
            заголовка равна ширине строк плюс ширина вертикального
            скроллбара, если он виден. Горизонтальные диапазоны
            строк и заголовка совпадают.
        """
        if self._content_widget is None:
            return

        rows_width = self._width_hint(self._content_widget)
        self._content_widget.setMinimumWidth(rows_width)

        spacer_width = 0
        if self._header_scrollbar_spacer is not None:
            spacer_width = self._header_scrollbar_spacer.width()

        header_width = max(
            self._width_hint(self._header_row),
            rows_width + spacer_width,
        )
        if self._header_content is not None:
            self._header_content.setMinimumWidth(header_width)

        if self._rows_scroll is not None:
            self._on_rows_horizontal_scroll(
                self._rows_scroll.horizontalScrollBar().value(),
            )

    def _apply_fit_content_widths(self) -> None:
        """Считает ширину колонок с fit_content по ячейкам.

        Роль:
            Для колонки с fit_content ширина равна самой
            широкой ячейке плюс левый и правый отступы
            контейнера. Заголовок получает ту же ширину.
        """
        for column in self._columns:
            key = column["key"]
            col_settings = self._column_settings(column)
            if not col_settings.get("fit_content", False):
                continue

            width = 0
            for record in self._row_records:
                cell = record["cells"].get(key)
                container = record["containers"].get(key)
                if cell is None or container is None:
                    continue
                layout = container.layout()
                margins = (
                    layout.contentsMargins()
                    if layout is not None else None
                )
                extra = 0
                if margins is not None:
                    extra = margins.left() + margins.right()
                cell_width = cell.sizeHint().width()
                if cell.minimumWidth() == cell.maximumWidth():
                    cell_width = cell.minimumWidth()
                width = max(
                    width,
                    cell_width + extra,
                )

            self._column_layout.setdefault(key, {})["width"] = (
                width if width > 0 else None
            )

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

        self._update_content_min_width()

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
        self._debug(
            "CompositeTable._handle_row_selection: "
            f"row_key={row_key!r}"
        )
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

    @staticmethod
    def _style_kwargs(widget) -> dict:
        """Возвращает сохранённые параметры стиля виджета."""
        kwargs = getattr(widget, "_style_kwargs", None)
        if isinstance(kwargs, dict):
            return kwargs
        return {}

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
        kwargs = CompositeTable._style_kwargs(widget)

        apply_method = getattr(widget, "apply_element_style", None)
        if callable(apply_method):
            apply_method(style)
            return

        if isinstance(widget, QLabel):
            WidgetStyle.apply_label(
                widget, style.bg_color, style.text_color,
                padding=kwargs.get("padding", "1px"),
                border=border, border_radius=style.border_radius,
                font_size=kwargs.get("font_size"),
                font_family=kwargs.get("font_family"),
                font_weight=kwargs.get("font_weight"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QPushButton):
            WidgetStyle.apply_button(
                widget, style.bg_color, style.text_color,
                padding=kwargs.get("padding", "8px 16px"),
                border_radius=style.border_radius,
                border=border,
                font_size=kwargs.get("font_size"),
                font_family=kwargs.get("font_family"),
                font_weight=kwargs.get("font_weight"),
                alignment=kwargs.get("alignment"),
                hover_color=kwargs.get("hover_color"),
                pressed_color=kwargs.get("pressed_color"),
                disabled_color=kwargs.get("disabled_color"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QLineEdit):
            WidgetStyle.apply_line_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
                padding=kwargs.get("padding", "3px"),
                font_size=kwargs.get("font_size"),
                font_family=kwargs.get("font_family"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QTextEdit):
            WidgetStyle.apply_text_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
                padding=kwargs.get("padding", "5px"),
                font_size=kwargs.get("font_size"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QSpinBox):
            WidgetStyle.apply_spin_box(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
                padding=kwargs.get("padding", "4px"),
                font_size=kwargs.get("font_size"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QDateEdit):
            WidgetStyle.apply_date_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
                padding=kwargs.get("padding", "4px"),
                font_size=kwargs.get("font_size"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QDateTimeEdit):
            WidgetStyle.apply_datetime_edit(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
                padding=kwargs.get("padding", "4px"),
                font_size=kwargs.get("font_size"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if isinstance(widget, QComboBox):
            WidgetStyle.apply_combo_box(
                widget, style.bg_color, style.text_color,
                border=border, border_radius=style.border_radius,
                padding=kwargs.get("padding", "3px"),
                font_size=kwargs.get("font_size"),
                font_family=kwargs.get("font_family"),
                extra_style=kwargs.get("extra_style", ""),
            )
            return

        if not widget.objectName():
            widget.setObjectName(
                f"composite_table_cell_{id(widget)}"
            )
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