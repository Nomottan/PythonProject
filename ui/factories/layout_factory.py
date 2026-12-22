"""
Фабрика контейнеров с компоновками.

Содержит LayoutFactory — единая точка создания QWidget с
настроенным layout: QHBoxLayout, QVBoxLayout, QGridLayout,
QFormLayout, QStackedLayout. Все методы возвращают QWidget,
готовый к вставке в родительский layout.

LayoutFactory не наследует BaseWidgetFactory: стилей и цветов
здесь нет, только структура.
"""

from enum import IntEnum

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QWidget, QHBoxLayout, QVBoxLayout, QGridLayout,
    QFormLayout, QStackedLayout, QLayoutItem,
)
from ui.styles import WidgetStyle
from .element_factory import LabelFactory

class LayoutEdge(IntEnum):
    """Код стороны для растяжек LayoutFactory."""

    LEFT = 0
    RIGHT = 1
    TOP = 2
    BOTTOM = 3


class LayoutFactory:
    """Фабрика для создания контейнеров с компоновками.

    Роль: единая точка создания QWidget + layout. Позволяет
          собирать сложные композиции декларативно.

    Публичный API:
        create_row — QHBoxLayout.
        create_column — QVBoxLayout.
        create_rows — массовое создание рядов.
        create_grid — QGridLayout.
        create_form — QFormLayout.
        create_stacked — QStackedLayout.
        create_service_page — стандартная страница сервиса.
        add_centered_widget — центрирование виджета в layout.
    """

    @staticmethod
    def _add_element(layout, element, stretch=0, alignment=None):
        """Добавляет виджет или QLayoutItem в layout.

        Вход:
            layout — QLayout, в который добавляем.
            element — QWidget или QLayoutItem (например, QSpacerItem).
            stretch — коэффициент растяжения (только для QWidget).
            alignment — Qt.AlignmentFlag для QWidget или None.
        """
        if isinstance(element, QWidget):
            if alignment is None:
                layout.addWidget(element, stretch)
            else:
                layout.addWidget(element, stretch, alignment)
        elif isinstance(element, QLayoutItem):
            layout.addItem(element)

    @staticmethod
    def _parse_stretches(stretches, count: int,
                         allowed_edges: set[LayoutEdge]) -> list[int]:
        """Разбирает словарь щелей в список весов длиной count + 1.

        Вход:
            stretches — dict[int, int | dict[LayoutEdge, int]] | None.
                        Ключ 0 — края:
                          int — одинаковый вес для обеих сторон оси;
                          dict — точные веса сторон.
                        Ключи 1..count-1 — щели после виджета i.
            count — количество виджетов.
            allowed_edges — допустимые стороны для layout.

        Выход:
            list[int] длиной count + 1.

        Роль:
            Единый 1D-интерпретатор для create_row и create_column.
            Для row int в ключе 0 раскрывается в LEFT/RIGHT,
            для column — в TOP/BOTTOM.
        """
        gaps = [0] * (count + 1)
        if stretches is None:
            return gaps
        if not isinstance(stretches, dict):
            raise ValueError(
                "LayoutFactory: stretches должен быть словарём или None"
            )

        for key, value in stretches.items():
            index = int(key)
            if index == 0:
                if isinstance(value, dict):
                    for edge, weight in value.items():
                        if edge not in allowed_edges:
                            raise ValueError(
                                f"LayoutFactory: недопустимая сторона {edge!r}"
                            )
                        parsed_weight = int(weight)
                        if parsed_weight < 0:
                            raise ValueError(
                                "LayoutFactory: вес растяжки не может быть < 0"
                            )
                        if edge in (LayoutEdge.LEFT, LayoutEdge.TOP):
                            gaps[0] = parsed_weight
                        else:
                            gaps[count] = parsed_weight
                else:
                    parsed_weight = int(value)
                    if parsed_weight < 0:
                        raise ValueError(
                            "LayoutFactory: вес растяжки не может быть < 0"
                        )
                    gaps[0] = parsed_weight
                    gaps[count] = parsed_weight
                continue

            if index < 1 or index >= count:
                raise ValueError(
                    f"LayoutFactory: недопустимый ключ щели {index}"
                )
            parsed_weight = int(value)
            if parsed_weight < 0:
                raise ValueError(
                    "LayoutFactory: вес растяжки не может быть < 0"
                )
            gaps[index] = parsed_weight

        return gaps

    @staticmethod
    def _parse_element_stretches(element_stretches,
                                 count: int) -> dict[int, int]:
        """Разбирает словарь растяжения виджетов.

        Вход:
            element_stretches — dict[int, int] | None.
            count — количество виджетов.

        Выход:
            dict[int, int] с валидными индексами.

        Роль:
            Единый интерпретатор для create_row и create_column.
        """
        if element_stretches is None:
            return {}
        if not isinstance(element_stretches, dict):
            raise ValueError(
                "LayoutFactory: element_stretches должен быть словарём или None"
            )

        parsed = {}
        for index, weight in element_stretches.items():
            parsed_index = int(index)
            if parsed_index < 0 or parsed_index >= count:
                raise ValueError(
                    f"LayoutFactory: недопустимый индекс виджета {parsed_index}"
                )
            parsed_weight = int(weight)
            if parsed_weight < 0:
                raise ValueError(
                    "LayoutFactory: вес растяжения не может быть < 0"
                )
            parsed[parsed_index] = parsed_weight
        return parsed

    @staticmethod
    def _apply_stretches(layout, widgets, element_stretches,
                         element_alignment, gaps) -> None:
        """Добавляет виджеты и щели в QBoxLayout.

        Вход:
            layout — QHBoxLayout или QVBoxLayout.
            widgets — последовательность QWidget/QLayoutItem.
            element_stretches — dict[int, int].
            element_alignment — Qt.AlignmentFlag или None.
            gaps — list[int] длиной len(widgets) + 1.

        Выход: нет.

        Роль:
            Единая точка вставки виджетов и addStretch для row/column.
        """
        if gaps[0]:
            layout.addStretch(gaps[0])

        for index, widget in enumerate(widgets):
            stretch = element_stretches.get(index, 0)
            LayoutFactory._add_element(
                layout, widget, stretch, element_alignment,
            )
            if gaps[index + 1]:
                layout.addStretch(gaps[index + 1])

    @staticmethod
    def _apply_background(container, background_color, object_name,
                          method_name: str) -> None:
        """Применяет фон контейнера через WidgetStyle.apply_panel.

        Вход:
            container — QWidget-контейнер.
            background_color — цвет фона или None.
            object_name — objectName контейнера.
            method_name — имя метода для текста ошибки.

        Выход: нет.

        Роль:
            Убирает raw setStyleSheet из LayoutFactory. При заданном
            background_color требует object_name, чтобы селектор
            не каскадил на вложенные виджеты.
        """
        if background_color is None:
            return
        if not object_name:
            raise ValueError(
                f"LayoutFactory.{method_name}: "
                "background_color требует object_name"
            )
        WidgetStyle.apply_panel(container, background_color)

    @staticmethod
    def create_row(parent, *widgets, spacing=10, margins=(0, 0, 0, 0),
                   stretches=None, element_stretches=None,
                   element_alignment=None, fixed_width=None,
                   fixed_height=None, background_color=None,
                   object_name=None):
        """Создаёт горизонтальный контейнер.

        Вход:
            parent — родительский виджет.
            *widgets — виджеты слева направо.
            spacing — расстояние между элементами в px.
            margins — отступы (left, top, right, bottom).
            stretches — словарь щелей:
                        0 — int для обеих сторон оси
                            или {LayoutEdge.LEFT: w, LayoutEdge.RIGHT: w};
                        1..n-1 — вес щели после виджета i.
            element_stretches — {индекс_виджета: stretch}.
            element_alignment — alignment для addWidget или None.
            fixed_width, fixed_height — фиксированные размеры.
            background_color — цвет фона или None. Требует object_name.
            object_name — objectName для селектора.

        Выход: QWidget с QHBoxLayout.

        Роль: единственный row-примитив LayoutFactory.
        """
        container = QWidget(parent)
        if object_name:
            container.setObjectName(object_name)

        layout = QHBoxLayout(container)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)

        count = len(widgets)
        gaps = LayoutFactory._parse_stretches(
            stretches, count,
            {LayoutEdge.LEFT, LayoutEdge.RIGHT},
        )
        parsed_element_stretches = (
            LayoutFactory._parse_element_stretches(
                element_stretches, count,
            )
        )
        LayoutFactory._apply_stretches(
            layout, widgets, parsed_element_stretches,
            element_alignment, gaps,
        )

        if fixed_width is not None:
            container.setFixedWidth(fixed_width)
        if fixed_height is not None:
            container.setFixedHeight(fixed_height)

        LayoutFactory._apply_background(
            container, background_color, object_name, "create_row",
        )
        return container

    @staticmethod
    def create_column(parent, *widgets, spacing=10, margins=(0, 0, 0, 0),
                      stretches=None, element_stretches=None,
                      element_alignment=None, fixed_width=None,
                      fixed_height=None, background_color=None,
                      object_name=None):
        """Создаёт вертикальный контейнер.

        Вход:
            parent — родительский виджет.
            *widgets — виджеты сверху вниз.
            spacing — расстояние между элементами в px.
            margins — отступы (left, top, right, bottom).
             stretches — словарь щелей:
                        0 — int для обеих сторон оси
                            или {LayoutEdge.TOP: w, LayoutEdge.BOTTOM: w};
                        1..n-1 — вес щели после виджета i.
            element_stretches — {индекс_виджета: stretch}.
            element_alignment — alignment для addWidget или None.
            fixed_width, fixed_height — фиксированные размеры.
            background_color — цвет фона или None. Требует object_name.
            object_name — objectName для селектора.

        Выход: QWidget с QVBoxLayout.

        Роль: вертикальная колонка элементов.
        """
        container = QWidget(parent)
        if object_name:
            container.setObjectName(object_name)

        layout = QVBoxLayout(container)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)

        count = len(widgets)
        gaps = LayoutFactory._parse_stretches(
            stretches, count,
            {LayoutEdge.TOP, LayoutEdge.BOTTOM},
        )
        parsed_element_stretches = (
            LayoutFactory._parse_element_stretches(
                element_stretches, count,
            )
        )
        LayoutFactory._apply_stretches(
            layout, widgets, parsed_element_stretches,
            element_alignment, gaps,
        )

        if fixed_width is not None:
            container.setFixedWidth(fixed_width)
        if fixed_height is not None:
            container.setFixedHeight(fixed_height)

        LayoutFactory._apply_background(
            container, background_color, object_name, "create_column",
        )
        return container

    @staticmethod
    def create_rows(parent, rows: list[dict],
                    defaults: dict | None = None,
                    set_attrs: bool = False) -> dict:
        """Создаёт набор рядов через create_row.

        Вход:
            parent — родительский виджет.
            rows — список словарей. Обязательные ключи:
                   attr, widgets. Остальные ключи:
                   spacing, margins, stretches, element_stretches,
                   element_alignment, fixed_width, fixed_height,
                   background_color, object_name.
            defaults — общие настройки create_row. config перекрывает
                       defaults. Ключ attr в defaults запрещён.
            set_attrs — True → setattr(parent, attr, row_widget).

        Выход:
            dict {attr: QWidget}.

        Роль:
            Массовое создание рядов. Не дублирует create_row:
            только сливает конфиги и вызывает create_row.
        """
        common = dict(defaults or {})
        if "attr" in common:
            raise ValueError(
                "LayoutFactory.create_rows: defaults не должен содержать attr"
            )

        created = {}
        for row in rows:
            merged = {**common, **row}
            attr = (merged.get("attr") or "").strip()
            if not attr:
                raise ValueError(
                    "LayoutFactory.create_rows: в конфиге отсутствует attr"
                )
            widgets = merged.get("widgets") or []
            if not widgets:
                raise ValueError(
                    "LayoutFactory.create_rows: пустой список widgets"
                )

            row_widget = LayoutFactory.create_row(
                parent,
                *widgets,
                spacing=merged.get("spacing", 10),
                margins=merged.get("margins", (0, 0, 0, 0)),
                stretches=merged.get("stretches"),
                element_stretches=merged.get("element_stretches"),
                element_alignment=merged.get("element_alignment"),
                fixed_width=merged.get("fixed_width"),
                fixed_height=merged.get("fixed_height"),
                background_color=merged.get("background_color"),
                object_name=merged.get("object_name"),
            )

            created[attr] = row_widget
            if set_attrs:
                setattr(parent, attr, row_widget)

        return created

    @staticmethod
    def create_service_page(header_widget, box, status_log,
                            accumulate_row=None):
        """Собирает стандартную вертикальную страницу сервиса.

        Вход:
            header_widget — верхний лейбл (desc_label / header_label /
                            instruction_label).
            box — центральный бокс.
            status_log — прокручиваемый лог (StatusLog).
            accumulate_row — QLayout с кнопкой «Собрать продажи»
                            или None, если операция не нужна.

        Выход: QVBoxLayout — готов к addLayout() в main_layout.

        Роль: единый макет сервисной страницы. Структура:
              header → box → stretch(1) → status_log
              → (accumulate_row). Margins наследуются от QVBoxLayout
              по умолчанию — поведение совпадает с прежним.
        """
        layout = QVBoxLayout()
        layout.setSpacing(10)
        layout.addWidget(header_widget)
        layout.addWidget(box, alignment=Qt.AlignHCenter)
        layout.addStretch(1)
        layout.addWidget(status_log)
        if accumulate_row is not None:
            layout.addWidget(accumulate_row)
        return layout

    @staticmethod
    def create_grid(parent, widgets, columns, spacing=10,
                    margins=(0, 0, 0, 0), alignment=Qt.AlignCenter,
                    fixed_width=None, fixed_height=None,
                    background_color=None, object_name=None):
        """Создаёт контейнер с сеткой.

        Вход:
            parent — родительский виджет.
            widgets — список виджетов.
            columns — количество столбцов.
            spacing — расстояние между ячейками.
            margins — отступы.
            alignment — Qt.AlignmentFlag.
            fixed_width, fixed_height — фиксированные размеры.
            background_color — цвет фона.
            object_name — objectName.

        Выход: QWidget с QGridLayout.

        Роль: размещает виджеты построчно по columns в ряд.
              Удобно для плиток и карточек.
        """
        container = QWidget(parent)
        if object_name:
            container.setObjectName(object_name)

        layout = QGridLayout(container)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        layout.setAlignment(alignment)

        for i, w in enumerate(widgets):
            row = i // columns
            col = i % columns
            layout.addWidget(w, row, col)

        if fixed_width is not None:
            container.setFixedWidth(fixed_width)
        if fixed_height is not None:
            container.setFixedHeight(fixed_height)

        LayoutFactory._apply_background(
            container, background_color, object_name, "create_grid",
        )
        return container

    @staticmethod
    def create_form(parent, rows, spacing=10, margins=(0, 0, 0, 0),
                    alignment=Qt.AlignLeft, fixed_width=None,
                    fixed_height=None, background_color=None,
                    object_name=None):
        """Создаёт контейнер с формой (метка + поле).

        Вход:
            parent — родительский виджет.
            rows — список кортежей (label_widget, field_widget).
                   Если label_widget — строка, создаётся QLabel
                   с этим текстом.
            spacing, margins, alignment — параметры layout.
            fixed_width, fixed_height — фиксированные размеры.
            background_color — цвет фона.
            object_name — objectName.

        Выход: QWidget с QFormLayout.

        Роль: используется в диалогах для пар «Название: [поле]».
        """
        container = QWidget(parent)
        if object_name:
            container.setObjectName(object_name)

        layout = QFormLayout(container)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        layout.setAlignment(alignment)

        for label, field in rows:
            if label is None:
                layout.addRow(field)
            elif isinstance(label, str):
                label_widget = LabelFactory.create_label(
                    container,
                    label,
                    bg_color=(0, 0, 0, 0),
                    padding="0px",
                    border_radius=0,
                    alignment=Qt.AlignLeft | Qt.AlignVCenter,
                )
                layout.addRow(label_widget, field)
            else:
                layout.addRow(label, field)

        if fixed_width is not None:
            container.setFixedWidth(fixed_width)
        if fixed_height is not None:
            container.setFixedHeight(fixed_height)

        LayoutFactory._apply_background(
            container, background_color, object_name, "create_form",
        )
        return container

    @staticmethod
    def create_stacked(parent, widgets, current_index=0,
                       margins=(0, 0, 0, 0), fixed_width=None,
                       fixed_height=None, background_color=None,
                       object_name=None, overlay=False):
        """Создаёт контейнер со стеком виджетов.

        Вход:
            parent — родительский виджет.
            widgets — список виджетов для стека.
            current_index — индекс текущего виджета.
            margins — отступы.
            fixed_width, fixed_height — фиксированные размеры.
            background_color — цвет фона.
            object_name — objectName.
            overlay — режим отображения виджетов:
                      False — виден только текущий виджет.
                      True — видны все виджеты, текущий
                             располагается поверх остальных.

        Выход:
            QWidget с QStackedLayout.

        Роль:
            Создание переключаемых страниц или независимых
            визуальных слоёв в пределах одной области.
            Управление текущим виджетом осуществляется
            через layout.setCurrentIndex().

        Примеры:
            Переключаемые страницы:
                LayoutFactory.create_stacked(
                    parent, [page_a, page_b],
                )

            Наложение независимых слоёв:
                LayoutFactory.create_stacked(
                    parent, [background, foreground],
                    current_index=1, overlay=True,
                )
        """
        container = QWidget(parent)
        if object_name:
            container.setObjectName(object_name)

        layout = QStackedLayout(container)
        layout.setContentsMargins(*margins)

        if overlay:
            layout.setStackingMode(
                QStackedLayout.StackingMode.StackAll
            )

        for w in widgets:
            layout.addWidget(w)

        layout.setCurrentIndex(current_index)

        if fixed_width is not None:
            container.setFixedWidth(fixed_width)
        if fixed_height is not None:
            container.setFixedHeight(fixed_height)

        LayoutFactory._apply_background(
            container, background_color, object_name, "create_stacked",
        )
        return container

    @staticmethod
    def add_centered_widget(main_layout, widget):
        """Добавляет виджет в layout с горизонтальным центрированием.

        Вход:
            main_layout — QVBoxLayout или QHBoxLayout.
            widget — виджет для центрирования.

        Выход: нет.

        Роль: оборачивает виджет в row-контейнер с боковыми
              растяжками. Ручной QHBoxLayout не используется.
        """
        parent = main_layout.parentWidget()
        if parent is None:
            raise ValueError(
                "LayoutFactory.add_centered_widget: "
                "у layout нет parentWidget"
            )

        row = LayoutFactory.create_row(
            parent,
            widget,
            stretches={0: 1},
        )
        main_layout.addWidget(row)
