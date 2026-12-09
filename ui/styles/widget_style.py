"""
Фасад стилей виджетов.

Содержит WidgetStyle — публичное API пакета ui/styles.
Методы apply_* устанавливают QSS через widget.setStyleSheet
и делегируют сборку в QssBuilder, ScrollbarStyle, WindowStyle.

Роль в программе:
    Единственная точка, с которой работают фабрики в Фазе 3.
    BaseWidgetFactory делегирует apply_common_settings сюда.
"""

from .colors import ColorCalculator
from .qss import QssBuilder
from .scrollbar import ScrollbarStyle
from .window import WindowStyle
from .selectors import SelectorBuilder
from .bg_resolver import BackgroundResolver
from .sizing import SizingCalculator
from .adapter import IconAdapter

class WidgetStyle:
    """Фасад стилей.

    Назначение:
        Методы apply_* получают виджет и параметры, собирают QSS
        через QssBuilder/ScrollbarStyle/WindowStyle и вызывают
        widget.setStyleSheet.

    Роль в программе:
        Единая точка стилизации. Все фабрики в Фазе 3 используют
        только этот класс.
    """

    # ---------- Общие настройки ----------
    ERROR_COLOR = (231, 76, 60)

    @staticmethod
    def apply_common(widget, object_name=None, cursor_shape=None,
                     extra_style="") -> None:
        """Применяет к виджету общие настройки.

        Вход:
            widget — целевой QWidget.
            object_name — objectName.
            cursor_shape — Qt.CursorShape.
            extra_style — дополнительный CSS-блок, добавляется
                          к уже существующему стилю виджета.

        Выход: нет.

        Роль: не заменяет styleSheet, а дополняет его. Порядок:
              objectName → cursor → extra_style.
        """
        if object_name:
            widget.setObjectName(object_name)
        if cursor_shape is not None:
            widget.setCursor(cursor_shape)
        if extra_style:
            current = widget.styleSheet()
            widget.setStyleSheet(current + extra_style)


    @staticmethod
    def _effective_text_for(widget, bg_color, forced=None):
        """Возвращает контрастный цвет текста от эффективного фона.

        Вход:
            widget — целевой QWidget (для поиска родителя).
            bg_color — фон виджета (возможно, полупрозрачный).
            forced — явный цвет текста. Если задан — возвращается
                     как есть без расчёта.

        Выход:
            CSS-строка цвета текста.

        Роль:
            Единая точка расчёта цвета текста во всех apply_*.
            Если forced задан — резолвер не вызывается. Иначе
            эффективный фон ищется через BackgroundResolver,
            контраст считается через ColorCalculator.text_for.
        """
        if forced is not None:
            return forced
        effective = BackgroundResolver.resolve_bg_color(widget, bg_color)
        return ColorCalculator.text_for(effective)

    @staticmethod
    def _apply_scrollbar(widget, bg_color, width=12, radius=6) -> str:
        """Собирает QSS-строку для скроллбара виджета.

        Вход:
            widget — QWidget (для поиска эффективного фона).
            bg_color — кортеж/список/строка/None.
            width — толщина скроллбара в px (дефолт 12).
            radius — радиус скругления в px (дефолт 6).

        Выход:
            Готовая QSS-строка. Не применяет её — это делает
            вызывающий метод.

        Роль:
            Единая точка сборки скроллбара для QTextEdit, QListWidget,
            QScrollArea, QTableWidget и т.п. Эффективный фон ищется
            через BackgroundResolver: если bg_color прозрачен
            (alpha == 0) — берётся у предка или окна; если ничего
            не нашлось — fallback (100, 100, 100). Fallback живёт
            только здесь.
        """
        effective_bg = BackgroundResolver.resolve_bg_color(widget, bg_color)
        if effective_bg is None:
            effective_bg = (100, 100, 100)
        elif (isinstance(effective_bg, (tuple, list))
              and len(effective_bg) >= 4
              and float(effective_bg[3]) == 0.0):
            effective_bg = (100, 100, 100)

        colors = ScrollbarStyle.palette(effective_bg)
        return ScrollbarStyle.build_qss(colors, width, radius)

    # ---------- Кнопки ----------

    @staticmethod
    def apply_button(btn, bg_color, text_color=None, padding="8px 16px",
                     border_radius=5, border="none", font_size=None,
                     font_family=None, font_weight=None, alignment=None,
                     hover_color=None, pressed_color=None,
                     disabled_color=None, extra_style="") -> None:
        """QSS для QPushButton.

        Вход:
            btn — QPushButton.
            bg_color — фон.
            text_color — цвет текста. None → контрастный.
            padding, border, border_radius — стиль.
            font_size, font_family, font_weight — шрифт.
            alignment — text-align.
            hover_color, pressed_color, disabled_color — цвета
                состояний. None → вычисляются автоматически.
            extra_style — дополнительный CSS.

        Выход: нет.

        Роль: единая сборка QSS кнопки. Порядок:
              базовый блок → :hover → :pressed → :disabled →
              extra_style.
        """
        bg_c = ColorCalculator.to_str(bg_color)
        text_c = WidgetStyle._effective_text_for(btn, bg_color, text_color)
        hover_c = hover_color if hover_color else ColorCalculator.hover(bg_color)
        pressed_c = pressed_color if pressed_color else ColorCalculator.pressed(bg_color)
        disabled_c = (disabled_color if disabled_color
                      else ColorCalculator.disabled(bg_color))

        selector = SelectorBuilder.build(
            "QPushButton", btn.objectName() or None)

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_c,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            font_family=font_family,
            font_weight=font_weight,
            alignment=alignment,
        )

        if hover_c:
            style += QssBuilder.background_rule(
                SelectorBuilder.with_state(selector, "hover"), hover_c)

        if pressed_c:
            style += QssBuilder.background_rule(
                SelectorBuilder.with_state(selector, "pressed"), pressed_c)

        if disabled_c:
            style += QssBuilder.background_rule(
                SelectorBuilder.with_state(selector, "disabled"), disabled_c)

        if extra_style:
            style += extra_style

        btn.setStyleSheet(style)

    # ---------- Метки ----------

    @staticmethod
    def apply_label(lbl, bg_color, text_color=None, padding="4px 8px",
                    border_radius=5, border="none", font_size=None,
                    font_family=None, font_weight=None, alignment=None,
                    extra_style="") -> None:
        """QSS для QLabel.

        Вход:
            lbl — QLabel.
            bg_color — фон.
            text_color — цвет текста. None → контрастный.
            padding, border, border_radius — стиль.
            font_size, font_family, font_weight — шрифт.
            alignment — text-align.
            extra_style — дополнительный CSS.

        Выход: нет.

        Роль: единая сборка QSS меток.
        """
        text_c = WidgetStyle._effective_text_for(lbl, bg_color, text_color)

        selector = SelectorBuilder.build("QLabel", lbl.objectName() or None)

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            font_family=font_family,
            font_weight=font_weight,
            alignment=alignment,
        )
        if extra_style:
            style += extra_style
        lbl.setStyleSheet(style)

    # ---------- Поля ввода ----------

    @staticmethod
    def apply_line_edit(edit, bg_color, text_color=None, border="none",
                        border_radius=3, padding="3px", font_size=None,
                        font_family=None, extra_style="", error_state=False) -> None:
        """QSS для QLineEdit.

        Вход: edit — QLineEdit; остальные параметры — стиль.
              error_state — True для подсветки ошибки. Цвет рамки
              вычисляется от bg_color через ColorCalculator.error_color.

        Выход: нет.
        Роль: единая сборка QSS поля ввода.
        """
        text_c = WidgetStyle._effective_text_for(edit, bg_color, text_color)
        selector = SelectorBuilder.build("QLineEdit", edit.objectName() or None)
        error_border = (
            f"2px solid "
            f"{ColorCalculator.to_str(WidgetStyle.ERROR_COLOR)}"
        )
        error_border = border
        if error_state:
            error_color = ColorCalculator.error_color(bg_color)
            if error_color is not None:
                error_border = (
                    f"2px solid "
                    f"{ColorCalculator.to_str(error_color)}"
                )

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=error_border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            font_family=font_family,
        )
        if extra_style:
            style += extra_style
        edit.setStyleSheet(style)

    @staticmethod
    def apply_checkbox(widget, bg_color, error_color=None, padding="0px",
                       spacing=6, square_size=None, extra_style="",
                       border="none") -> None:
        """QSS для CheckBox.

        Вход:
            widget — CheckBox (композит на базе QWidget).
            bg_color — эффективный фон (кортеж или строка).
            error_color — цвет рамки ошибки. None → рамка совпадает
                          с bg_color (визуально не видна).
            padding — QSS padding для текстовой метки.
            spacing — отступ между квадратиком и текстом;
                      устанавливается в layout виджета.
            square_size — размер квадратика для расчёта border-radius
                          рамки. None → 3px.
            extra_style — дополнительный CSS.

        Выход: нет.

        Роль:
            Единая точка стилизации CheckBox. Устанавливает:
                — QSS самого CheckBox: рамка 1px (error_color или
                  bg_color) + border-radius;
                — QSS текстовой метки через WidgetStyle.apply_label:
                  цвет через _effective_text_for, padding;
                — spacing в layout виджета;
                — extra_style.
            При error_color=None рамка возвращается к bg_color —
            сброс ошибки без потери рамки.
        """
        if bg_color is None or not isinstance(bg_color, (tuple, list)):
            bg_color = (255, 255, 255, 1.0)

        border_style = (
            f"1px solid {ColorCalculator.to_str(error_color)}"
            if error_color is not None else border
        )
        radius = max(3, (square_size // 4) if square_size else 3)

        selector = SelectorBuilder.build(
            "CheckBox", widget.objectName() or None)

        style = QssBuilder.base_rule(
            selector,
            border=border_style,
            border_radius=radius,
        )
        if extra_style:
            style += extra_style
        widget.setStyleSheet(style)

        text_label = getattr(widget, "_text_label", None)
        if text_label is not None:
            text_color = WidgetStyle._effective_text_for(
                widget, bg_color, None,
            )
            WidgetStyle.apply_label(
                text_label,
                bg_color=(0, 0, 0, 0),
                text_color=text_color,
                padding=padding,
                border_radius=0,
                border="none",
            )

        layout = widget.layout()
        if layout is not None:
            layout.setSpacing(spacing)

    @staticmethod
    def apply_combo_box(combo, bg_color, text_color=None, border="none",
                        border_radius=3, padding="3px", font_size=None,
                        font_family=None, extra_style="",
                        *,
                        drop_down_border_radius=None,
                        drop_down_width=20,
                        view_bg_color=None,
                        view_item_text_color=None,
                        selection_bg_color=None,
                        selection_text_color=None) -> None:
        """QSS для QComboBox.

        Вход:
            combo — QComboBox.
            bg_color — фон основного блока.
            text_color — цвет текста. None → контрастный.
            border, border_radius, padding — стиль основного блока.
            font_size, font_family — шрифт.
            extra_style — дополнительный CSS.

        Keyword-only:
            drop_down_border_radius — радиус скругления кнопки
                                      раскрытия.
                                      None → border_radius.
            drop_down_width — ширина кнопки раскрытия в px.
                              По умолчанию 20. None → свойство
                              width не задаётся (Qt-дефолт).
            view_bg_color — фон выпадающего списка.
                            None → derive(effective_bg,
                            r-20%, g-20%, b-20%, alpha=1.0).
            view_item_text_color — цвет текста элементов.
                                   None → item_text_for(view_bg,
                                   extra_contrast=10).
            selection_bg_color — фон выделенного элемента.
                                 None → hover(view_bg).
            selection_text_color — цвет текста выделенного.
                                   None → text_for(view_bg).

        Выход: нет.

        Роль:
            Единая сборка QSS выпадающего списка. Блоки идут в
            порядке: база → ::drop-down → ::down-arrow →
            QAbstractItemView → QAbstractItemView::item →
            QAbstractItemView::item:selected → extra_style.

            ::drop-down — фон view_bg, скругление dd_radius,
            ширина drop_down_width: визуально читается как кнопка
            со стрелкой.

            ::down-arrow — SVG-иконка ui/styles/icons/arrow_down.svg
            через image: url(...). CSS-трюк с border в Qt QSS не
            работает (прозрачные стороны не склеиваются в
            треугольник), поэтому используется иконка.
            Отступ справа — margin-right: 1px.

            Невыделенные элементы (QAbstractItemView::item)
            получают view_text с item_text_for(extra_contrast=10) —
            читаемость повышена на 10% по каналам.

        Отличие от text_for / item_text_for:
            Цвет текста основного блока (text_c) — через
            _effective_text_for → text_for (инверсия по яркости).
            Цвет текста элементов выпадающего списка (view_text)
            — через item_text_for (светлее/темнее фона на 50%,
            плюс дополнительный контраст 100%).
        """
        # Шаг 1. Эффективный фон — единая точка fallback.
        effective_bg = BackgroundResolver.resolve_bg_color(combo, bg_color)
        if effective_bg is None:
            effective_bg = (100, 100, 100)
        elif (isinstance(effective_bg, (tuple, list))
              and len(effective_bg) >= 4
              and float(effective_bg[3]) == 0.0):
            effective_bg = (100, 100, 100)

        # Шаг 2. Text основного блока — как было.
        text_c = WidgetStyle._effective_text_for(
            combo, bg_color, text_color,
        )

        # Шаг 3. Фон выпадающего списка.
        if view_bg_color is not None:
            view_bg = view_bg_color
        else:
            view_bg = ColorCalculator.derive(
                effective_bg,
                r_fn=lambda r: r - r // 5,
                g_fn=lambda g: g - g // 5,
                b_fn=lambda b: b - b // 5,
                alpha=1.0,
            )

        # Шаг 4. Текст элементов.
        if view_item_text_color is not None:
            view_text = view_item_text_color
        else:
            view_text = ColorCalculator.item_text_for(
                view_bg, extra_contrast=0,
            )

        # Шаг 5. Selection.
        if selection_bg_color is not None:
            sel_bg = selection_bg_color
        else:
            sel_bg = ColorCalculator.hover(view_bg)

        if selection_text_color is not None:
            sel_text = selection_text_color
        else:
            sel_text = ColorCalculator.text_for(view_bg)

        # Шаг 6. Радиус стрелки.
        dd_radius = (
            drop_down_border_radius
            if drop_down_border_radius is not None
            else border_radius
        )

        # Шаг 7. Селектор.
        selector = SelectorBuilder.build(
            "QComboBox", combo.objectName() or None,
        )

        # Шаг 8. Сборка QSS.

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            font_family=font_family,
        )
        style += (
            f" {selector}:focus, {selector}:on, {selector}:pressed "
            f"{{ border: {border}; outline: none; }}"
        )
        # ::drop-down — видимая кнопка с фоном и скруглением.
        dd_extra = (
            f"width: {drop_down_width}px;"
            if drop_down_width is not None
            else ""
        )
        style += QssBuilder.base_rule(
            f"{selector}::drop-down",
            bg_color=view_bg,
            border="none",
            border_radius=dd_radius,
            extra_props=dd_extra,
        )
        style += IconAdapter.arrow_rule(
            f"{selector}::down-arrow", "down", combo,
            bg_color=view_bg, size=12, margin_right="1px"
        )
        style += QssBuilder.base_rule(
            f"{selector} QAbstractItemView",
            bg_color=view_bg,
            text_color=view_text,
            border="none",
            extra_props="outline: 0;",
        )
        style += QssBuilder.base_rule(
            f"{selector} QAbstractItemView::item",
            padding="4px",
            border_radius=border_radius,
        )
        view_rgba = ColorCalculator.to_rgba(view_bg)
        sel_bg_rgba = ColorCalculator.to_rgba(sel_bg)
        if view_rgba is not None and sel_bg_rgba is not None:
            _vr, _vg, _vb, _ = view_rgba
            _sbr, _sbg, _sbb, _ = sel_bg_rgba
            hover_bg = ColorCalculator.to_str((
                ColorCalculator.clamp((_vr + _sbr) // 2),
                ColorCalculator.clamp((_vg + _sbg) // 2),
                ColorCalculator.clamp((_vb + _sbb) // 2),
            ))
        else:
            hover_bg = sel_bg
        style += (
            f" {selector} QAbstractItemView::item:hover "
            f"{{ background-color: {hover_bg}; }}"
        )
        style += (
            f" {selector} QAbstractItemView::item:selected "
            f"{{ background-color: {sel_bg}; color: {sel_text}; "
            f"border: 1px solid {sel_text}; outline: none; }}"
        )

        if extra_style:
            style += extra_style

        combo.setStyleSheet(style)

    @staticmethod
    def apply_text_edit(te, bg_color, text_color=None, border="none",
                        border_radius=5, padding="5px", font_size=None,
                        extra_style="",
                        *, font_family=None) -> None:
        """QSS для QTextEdit.

        Вход:
            te — QTextEdit.
            bg_color — фон.
            text_color — цвет текста. None → контрастный
                         (через _effective_text_for).
            border, border_radius, padding — стиль.
            font_size — размер шрифта.
            extra_style — дополнительный CSS.
            font_family — семейство шрифта (keyword-only).
                          None → Qt-дефолт.

        Выход: нет.

        Роль:
            Единая сборка QSS многострочного поля. Скроллбар
            подбирается через _apply_scrollbar от эффективного
            фона.
        """
        text_c = WidgetStyle._effective_text_for(te, bg_color, text_color)
        selector = SelectorBuilder.build("QTextEdit", te.objectName() or None)
        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            font_family=font_family,
        )
        style += WidgetStyle._apply_scrollbar(te, bg_color)
        if extra_style:
            style += extra_style
        te.setStyleSheet(style)

    @staticmethod
    def apply_spin_box(spin, bg_color, text_color=None, border="none",
                       border_radius=5, padding="3px", font_size=None,
                       extra_props="padding-right: 20px;",
                       extra_style="") -> None:
        """QSS для QSpinBox.

        Вход: spin — QSpinBox; параметры — стиль; extra_props —
              дополнительные свойства (по умолчанию освобождает
              место под стрелки).

        Выход: нет.
        Роль: единая сборка QSS числового поля.
        """
        text_c = WidgetStyle._effective_text_for(spin, bg_color, text_color)
        selector = SelectorBuilder.build("QSpinBox", spin.objectName() or None)
        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            extra_props=extra_props,
        )
        if extra_style:
            style += extra_style
        spin.setStyleSheet(style)

    @staticmethod
    def apply_datetime_edit(dt, bg_color, text_color=None, border="none",
                            border_radius=5, padding="3px", font_size=None,
                            extra_props="padding-right: 20px;",
                            extra_style="") -> None:
        """QSS для QDateTimeEdit.

        Вход: dt — QDateTimeEdit; параметры — стиль.

        Выход: нет.
        Роль: единая сборка QSS поля даты/времени.
        """
        text_c = WidgetStyle._effective_text_for(dt, bg_color, text_color)
        selector = SelectorBuilder.build("QDateTimeEdit", dt.objectName() or None)
        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            extra_props=extra_props,
        )
        if extra_style:
            style += extra_style
        dt.setStyleSheet(style)

    @staticmethod
    def apply_date_edit(de, bg_color, text_color=None, border="none",
                        border_radius=5, padding="3px", font_size=None,
                        extra_style="") -> None:
        """QSS для QDateEdit.

        Вход: de — QDateEdit; параметры — стиль.

        Выход: нет.
        Роль: единая сборка QSS поля даты.
        """
        text_c = WidgetStyle._effective_text_for(de, bg_color, text_color)
        selector = SelectorBuilder.build("QDateEdit", de.objectName() or None)
        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
        )
        if extra_style:
            style += extra_style
        de.setStyleSheet(style)

    # ---------- Списки и скролл-области ----------

    @staticmethod
    def apply_list_widget(lw, bg_color, text_color=None, border="none",
                          border_radius=5, padding="0px", font_size=None,
                          extra_style="") -> None:
        """QSS для QListWidget.

        Вход: lw — QListWidget; параметры — стиль.

        Выход: нет.

        Роль:
            Единая сборка QSS списка: базовый блок + ::item
            (padding=2px) + скроллбар через _apply_scrollbar.
        """
        text_c = WidgetStyle._effective_text_for(lw, bg_color, text_color)
        selector = SelectorBuilder.build("QListWidget", lw.objectName() or None)
        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
        )
        style += QssBuilder.item_rule(selector, padding="2px")
        style += WidgetStyle._apply_scrollbar(lw, bg_color)
        if extra_style:
            style += extra_style
        lw.setStyleSheet(style)

    @staticmethod
    def apply_scroll_area(scroll, bg_color, border="none",
                          border_radius=0, scrollbar_width=12,
                          scrollbar_radius=6, extra_style="") -> None:
        """QSS для QScrollArea со скроллбарами.

        Вход:
            scroll — QScrollArea.
            bg_color — фон, от которого считаются цвета скроллбара.
            border, border_radius — стиль области.
            scrollbar_width, scrollbar_radius — параметры скроллбара.
            extra_style — дополнительный CSS.

        Выход: нет.

        Роль:
            Единая сборка QSS скролл-области. Скроллбар идёт через
            _apply_scrollbar — резолвер сам поднимет эффективный
            фон, если переданный прозрачен. bg_property="background" —
            сохраняем совместимость с оригиналом: у QScrollArea в
            проекте фон задаётся через "background", а не
            "background-color".
        """
        selector = SelectorBuilder.build(
            "QScrollArea", scroll.objectName() or None)

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            border=border,
            border_radius=border_radius,
            bg_property="background",
        )
        style += WidgetStyle._apply_scrollbar(
            scroll, bg_color, scrollbar_width, scrollbar_radius,
        )
        if extra_style:
            style += extra_style
        scroll.setStyleSheet(style)

    @staticmethod
    def apply_table_widget(tw, bg_color, text_color=None,
                           border="none", border_radius=5,
                           padding="2px", font_size=None,
                           header_bg_color=None,
                           header_text_color=None,
                           header_padding="4px",
                           item_padding="4px",
                           show_grid=True,
                           gridline_color=None,
                           extra_style="") -> None:
        """QSS для QTableWidget.

        Вход:
            tw — QTableWidget.
            bg_color — фон таблицы.
            text_color — цвет текста; None → контрастный.
            border, border_radius, padding, font_size — стиль
                основного блока.
            header_bg_color — фон QHeaderView::section. None →
                блок заголовка не добавляется, если и
                header_text_color тоже None.
            header_text_color — цвет текста заголовка. None →
                контрастный от header_bg_color (или от bg_color).
            header_padding — padding в заголовке.
            item_padding — padding в ::item.
            show_grid — показывать линии сетки; setShowGrid.
            gridline_color — цвет линий; None → свойство
                gridline-color не добавляется.
            extra_style — дополнительный CSS.

        Выход: нет.

        Роль:
            Единая сборка QSS таблицы: базовый блок + опциональный
            заголовок + ::item + скроллбар. Заголовок добавляется
            только если задан хотя бы один из header_*-параметров.
            white-space: normal сюда не входит — это не QSS-свойство
            для ячеек QTableWidget, перенос строки делается через
            setWordWrap(True) + resizeRowsToContents().
        """
        text_c = WidgetStyle._effective_text_for(tw, bg_color, text_color)
        selector = SelectorBuilder.build(
            "QTableWidget", tw.objectName() or None)

        grid_extra = ""
        if gridline_color is not None:
            grid_extra = (
                f" gridline-color: "
                f"{ColorCalculator.to_str(gridline_color)};"
            )

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
            extra_props=grid_extra,
        )

        if header_bg_color is not None or header_text_color is not None:
            header_selector = f"{selector} QHeaderView::section"
            if header_text_color is not None:
                header_text_c = header_text_color
            else:
                header_text_c = WidgetStyle._effective_text_for(
                    tw,
                    header_bg_color if header_bg_color is not None
                    else bg_color,
                )
            style += QssBuilder.base_rule(
                header_selector,
                bg_color=header_bg_color,
                text_color=header_text_c,
                padding=header_padding,
            )

        style += QssBuilder.item_rule(selector, padding=item_padding)
        style += WidgetStyle._apply_scrollbar(tw, bg_color)

        if extra_style:
            style += extra_style
        tw.setStyleSheet(style)
        tw.setShowGrid(show_grid)

    # ---------- Окно ----------

    @staticmethod
    def apply_panel(widget, bg_color, border_radius=6, border="none", extra_style="") -> None:
        """Единая точка стилизации QWidget-панелей (контейнеры, фоны, рамки).

        Используется для виджетов без специфической фабрики.
        Требует непустой objectName — иначе ValueError, чтобы не получить
        широкий селектор с каскадом на вложенные виджеты.
        """
        if not widget.objectName():
            raise ValueError(
                f"apply_panel: у {type(widget).__name__} не задан objectName. "
                f"Без objectName селектор станет широким и покрасит вложенные виджеты."
            )

        selector = SelectorBuilder.build("QWidget", widget.objectName())

        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            border=border,
            border_radius=border_radius,
        )
        if extra_style:
            style += extra_style

        widget.setStyleSheet(style)

    @staticmethod
    def apply_window_central(central, bg_color) -> None:
        """QSS для центрального виджета окна.

        Вход: central — QWidget; bg_color — фон.
        Выход: нет.
        Роль: делегирует в WindowStyle.central_widget_qss.
        """
        central.setStyleSheet(WindowStyle.central_widget_qss(bg_color))

    @staticmethod
    def apply_close_button(btn, color) -> None:
        """QSS для кнопки закрытия «✕».

        Вход: btn — QPushButton; color — цвет фона.
        Выход: нет.
        Роль: делегирует в WindowStyle.close_button_qss.
        """
        btn.setStyleSheet(WindowStyle.close_button_qss(color))

    @staticmethod
    def apply_tooltip(tooltip, bg_color, text_color=None, border="none",
                      border_radius=4, padding="4px 6px",
                      font_size=None, extra_style="") -> None:
        """QSS для QLabel-подсказки.

        Вход:
            tooltip — QLabel, созданный TooltipFactory.
            bg_color — фон подсказки.
            text_color — цвет текста; None → контрастный.
            border — CSS-рамка.
            border_radius — радиус скругления.
            padding — внутренние отступы.
            font_size — размер шрифта.
            extra_style — дополнительный CSS.

        Выход: нет.

        Роль:
            Единственная точка стилизации tooltip-виджета.
            Не использует глобальный QToolTip и QApplication:
            стиль ставится на конкретный QLabel через
            widget.setStyleSheet, как у apply_label/apply_button.
        """
        text_c = WidgetStyle._effective_text_for(
            tooltip, bg_color, text_color,
        )
        selector = SelectorBuilder.build(
            "QLabel", tooltip.objectName() or None,
        )
        style = QssBuilder.base_rule(
            selector,
            bg_color=bg_color,
            text_color=text_c,
            border=border,
            border_radius=border_radius,
            padding=padding,
            font_size=font_size,
        )
        if extra_style:
            style += extra_style
        tooltip.setStyleSheet(style)

    @staticmethod
    def apply_dropdown_separator(widget, bg_color) -> None:
        text_color = ColorCalculator.text_for(bg_color)
        rgba = ColorCalculator.to_rgba(text_color)
        if rgba:
            style = (
                f"background-color: rgba({rgba[0]}, {rgba[1]}, {rgba[2]}, 0.15); "
                f"border: none; "
                f"max-height: 1px;"
            )
            widget.setStyleSheet(style)
            widget.setFixedHeight(1)

    @staticmethod
    def apply_dropdown_chip(widget, bg_color) -> None:
        """QSS для плашки (chip) в выпадающем списке."""
        hover_color = ColorCalculator.hover(bg_color)
        WidgetStyle.apply_label(
            widget,
            bg_color=hover_color,
            padding="2px 6px",
            border_radius=4
        )