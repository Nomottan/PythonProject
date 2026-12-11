"""
Фабрика полей ввода.

Содержит InputWidgetFactory — единая точка создания полей ввода
(QLineEdit, QComboBox, QTextEdit, QSpinBox,
QDateTimeEdit, QDateEdit).

QSS собирается через ui.styles.WidgetStyle.apply_*. Класс
не наследует BaseWidgetFactory.
"""

from PySide6.QtCore import QDateTime, QDate, QEvent
from PySide6.QtWidgets import (
    QLineEdit, QComboBox, QTextEdit, QSpinBox,
    QDateTimeEdit, QAbstractSpinBox, QDateEdit, QApplication
)
from ui.styles import WidgetStyle, ColorCalculator
from ui.factories.base_factory import BaseWidgetFactory


class AutoCommitLineEdit(QLineEdit):
    """QLineEdit, который сохраняет значение при клике в любое место вне поля.

    Использует QApplication.widgetAt для точного определения цели клика.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        app = QApplication.instance()
        if app:
            app.installEventFilter(self)

    def __del__(self):
        """Обязательно удаляем фильтр при уничтожении виджета."""
        try:
            app = QApplication.instance()
            if app:
                app.removeEventFilter(self)
        except RuntimeError:
            pass

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress and self.hasFocus():
            # Получаем виджет, по которому кликнули
            global_pos = event.globalPosition().toPoint()
            clicked_widget = QApplication.widgetAt(global_pos)

            # Если кликнули НЕ по этому полю и НЕ по его дочерним элементам — снимаем фокус
            if clicked_widget != self and not self.isAncestorOf(clicked_widget):
                self.clearFocus()

        return super().eventFilter(obj, event)

class InputWidgetFactory:
    """Фабрика для создания полей ввода.

    Роль: единая точка создания полей ввода. Все методы
          делегируют QSS в WidgetStyle.apply_*.

    Публичный API:
        create_line_edit, create_checkbox, create_combo_box,
        create_default_line_edit, create_text_edit,
        create_spin_box, create_datetime_edit, create_date_edit.
    """

    @staticmethod
    def _set_explicit_colors(widget, bg_color, text_color) -> None:
        """Записывает явно переданные цвета.

        Вход:
            widget — созданный виджет.
            bg_color — фон, переданный в фабрику.
            text_color — цвет текста, переданный в фабрику.

        Роль:
            Таблица не должна перекрашивать элементы, которым
            цвет задан явно. Фон записывается только если он
            отличается от дефолта фабрики. text_color пишется
            только при не-None.
        """
        data = {}
        if (
                bg_color is not None
                and bg_color != (60, 50, 70, 0.9)
        ):
            data["bg_color"] = bg_color
        if text_color is not None:
            data["text_color"] = text_color
        if data:
            widget._explicit_colors = data

    @staticmethod
    def set_error_state(widget, is_error: bool) -> None:
        """Переключает визуальное состояние ошибки.

        Вход:
            widget — поле ввода.
            is_error — True включает рамку ошибки.

        Выход: нет.

        Роль:
            Не меняет исходную стилизацию. Для полей, созданных
            фабрикой, использует _style_kwargs. Для остальных
            создаёт нейтральные kwargs без raw QSS и hex.
        """
        if not hasattr(widget, "_style_kwargs"):
            widget._style_kwargs = {
                "bg_color": BaseWidgetFactory.resolve_element_bg(widget),
                "text_color": None,
                "border": "none",
                "border_radius": 3,
                "padding": "3px",
                "font_size": None,
                "font_family": None,
                "extra_style": "",
            }

        kwargs = dict(widget._style_kwargs)
        kwargs["error_state"] = is_error
        WidgetStyle.apply_line_edit(widget, **kwargs)
        widget._style_kwargs = kwargs

    @staticmethod
    def create_line_edit(parent, text="", placeholder="",
                         bg_color=(60, 50, 70, 0.9), text_color=None,
                         border="1px solid #5a4a5c", border_radius=3,
                         padding="3px", fixed_size=None,
                         object_name=None, cursor_shape=None,
                         read_only=False, max_length=None,
                         alignment=None, font_size=None, font_family=None,
                         extra_style="", min_size=None, max_size=None):
        """Создаёт однострочное текстовое поле.

        Вход:
            parent — родитель.
            text — начальный текст.
            placeholder — подсказка при пустом поле.
            bg_color, text_color, border, border_radius, padding — стиль.
            fixed_size, min_size, max_size — размеры.
            object_name, cursor_shape — общие настройки.
            read_only — только для чтения.
            max_length — максимальная длина.
            alignment — выравнивание текста.
            font_size, font_family — шрифт.
            extra_style — доп. CSS.

        Выход: QLineEdit с QSS.
        """
        line_edit = AutoCommitLineEdit(parent)
        line_edit.setText(text)

        if object_name:
            line_edit.setObjectName(object_name)
        if cursor_shape is not None:
            line_edit.setCursor(cursor_shape)
        if read_only:
            line_edit.setReadOnly(True)
        if max_length:
            line_edit.setMaxLength(max_length)
        if placeholder:
            line_edit.setPlaceholderText(placeholder)
        if alignment is not None:
            line_edit.setAlignment(alignment)
        if fixed_size:
            line_edit.setFixedSize(*fixed_size)
        if min_size:
            line_edit.setMinimumSize(*min_size)
        if max_size:
            line_edit.setMaximumSize(*max_size)

        WidgetStyle.apply_line_edit(
            line_edit, bg_color, text_color, border, border_radius,
            padding, font_size, font_family, extra_style,
        )
        line_edit._style_kwargs = {
            "bg_color": bg_color,
            "text_color": text_color,
            "border": border,
            "border_radius": border_radius,
            "padding": padding,
            "font_size": font_size,
            "font_family": font_family,
            "extra_style": extra_style,
        }
        InputWidgetFactory._set_explicit_colors(
            line_edit, bg_color, text_color,
        )
        return line_edit

    @staticmethod
    def create_combo_box(parent, items=None, current_index=0,
                         bg_color=(60, 50, 70, 0.9), text_color=None,
                         border="1px solid #5a4a5c", border_radius=3,
                         padding="3px", fixed_size=None,
                         object_name=None, cursor_shape=None,
                         font_size=None, font_family=None,
                         extra_style="", tooltip=None):
        """Создаёт стилизованный QComboBox.

        Вход:
            parent — родитель.
            items — список строк для addItems.
            current_index — индекс выбранного по умолчанию.
            bg_color, text_color, border, border_radius, padding — стиль.
            fixed_size, object_name, cursor_shape — общие настройки.
            font_size, font_family — шрифт.
            extra_style, tooltip — доп. CSS и подсказка.

        Выход: QComboBox.
        """
        combo = QComboBox(parent)
        if items:
            combo.addItems(items)
            combo.setCurrentIndex(current_index)

        if object_name:
            combo.setObjectName(object_name)
        if cursor_shape is not None:
            combo.setCursor(cursor_shape)
        if tooltip:
            combo.setToolTip(tooltip)
        if fixed_size:
            combo.setFixedSize(*fixed_size)

        WidgetStyle.apply_combo_box(
            combo, bg_color, text_color, border, border_radius,
            padding, font_size, font_family, extra_style,
        )
        InputWidgetFactory._set_explicit_colors(
            combo, bg_color, text_color,
        )
        return combo

    @staticmethod
    def create_default_line_edit(parent, text="", bg_color=None,
                                 bg_modifier=None, **kwargs):
        """Создаёт QLineEdit с тёмным стилем по умолчанию.

        Вход:
            parent — родитель.
            text — начальный текст.
            bg_color — фон. None → резолвится от родителя через
                       BaseWidgetFactory.resolve_element_bg. Раньше
                       был хардкод (60, 50, 70, 0.9).
            bg_modifier — опциональный (dr, dg, db) — прибавка
                       к каналам bg_color. Применяется после
                       резолва. alpha сохраняется из bg_color.
            **kwargs — дополнительные параметры в create_line_edit.

        Выход: QLineEdit.

        Роль: тонкая обёртка над create_line_edit с фокусом на
              фоне — единая точка резолва и, при необходимости,
              покомпонентного сдвига.
        """
        if bg_color is None:
            bg_color = BaseWidgetFactory.resolve_element_bg(parent)

        if bg_modifier is not None:
            dr, dg, db = bg_modifier[:3]
            r, g, b = bg_color[:3]
            new_r = ColorCalculator.clamp(r + dr)
            new_g = ColorCalculator.clamp(g + dg)
            new_b = ColorCalculator.clamp(b + db)
            if len(bg_color) == 4:
                bg_color = (new_r, new_g, new_b, bg_color[3])
            else:
                bg_color = (new_r, new_g, new_b)

        line_edit = InputWidgetFactory.create_line_edit(
            parent,
            text=text,
            bg_color=bg_color,
            text_color=None,
            border="1px solid #5a4a5c",
            border_radius=3,
            padding="3px",
            **kwargs
        )
        if hasattr(line_edit, "_explicit_colors"):
            del line_edit._explicit_colors
        return line_edit

    @staticmethod
    def create_text_edit(parent, text="", placeholder="",
                         bg_color=(60, 50, 70, 0.9), text_color=None,
                         border="1px solid #5a4a5c", border_radius=5,
                         padding="5px", fixed_size=None,
                         object_name=None, cursor_shape=None,
                         read_only=False, font_size=None, extra_style="",
                         enabled=True):
        """Создаёт стилизованный QTextEdit.

        Вход:
            parent — родитель.
            text — начальный текст.
            placeholder — подсказка при пустом поле.
            bg_color, text_color, border, border_radius, padding — стиль.
            fixed_size, object_name, cursor_shape — общие настройки.
            read_only — только для чтения.
            font_size — размер шрифта.
            extra_style — доп. CSS.
            enabled — включён ли виджет.

        Выход: QTextEdit.
        """
        te = QTextEdit(parent)
        if text:
            te.setPlainText(text)
        if placeholder:
            te.setPlaceholderText(placeholder)
        if object_name:
            te.setObjectName(object_name)
        if cursor_shape is not None:
            te.setCursor(cursor_shape)
        if read_only:
            te.setReadOnly(True)
        if fixed_size:
            te.setFixedSize(*fixed_size)
        te.setEnabled(enabled)

        WidgetStyle.apply_text_edit(
            te, bg_color, text_color, border, border_radius,
            padding, font_size, extra_style,
        )
        InputWidgetFactory._set_explicit_colors(
            te, bg_color, text_color,
        )
        return te

    @staticmethod
    def create_spin_box(parent, min_value=0, max_value=999, value=0,
                        prefix="", suffix="",
                        bg_color=(60, 50, 70, 0.9), text_color=None,
                        border="1px solid #5a4a5c", border_radius=5,
                        padding="3px", fixed_size=None,
                        object_name=None, cursor_shape=None,
                        font_size=None, extra_style="", show_buttons=True):
        """Создаёт стилизованный QSpinBox.

        Вход:
            parent — родитель.
            min_value, max_value, value — диапазон и значение.
            prefix, suffix — префикс/суффикс значения.
            bg_color, text_color, border, border_radius, padding — стиль.
            fixed_size, object_name, cursor_shape — общие настройки.
            font_size — размер шрифта.
            extra_style — доп. CSS.
            show_buttons — показывать ли стрелки вверх/вниз.

        Выход: QSpinBox.
        """
        spin = QSpinBox(parent)
        spin.setRange(min_value, max_value)
        spin.setValue(value)
        spin.setButtonSymbols(QAbstractSpinBox.UpDownArrows)
        if not show_buttons:
            spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        if prefix:
            spin.setPrefix(prefix)
        if suffix:
            spin.setSuffix(suffix)
        if object_name:
            spin.setObjectName(object_name)
        if cursor_shape is not None:
            spin.setCursor(cursor_shape)
        if fixed_size:
            spin.setFixedSize(*fixed_size)

        WidgetStyle.apply_spin_box(
            spin, bg_color, text_color, border, border_radius,
            padding, font_size, extra_style=extra_style,
        )
        InputWidgetFactory._set_explicit_colors(
            spin, bg_color, text_color,
        )
        return spin

    @staticmethod
    def create_datetime_edit(parent, value=None,
                             bg_color=(60, 50, 70, 0.9),
                             text_color=None,
                             border="1px solid #5a4a5c", border_radius=5,
                             padding="3px", fixed_size=None,
                             object_name=None, cursor_shape=None,
                             font_size=None, extra_style=""):
        """Создаёт стилизованный QDateTimeEdit.

        Вход:
            parent — родитель.
            value — QDateTime начальное. None → текущий момент.
            bg_color, text_color, border, border_radius, padding — стиль.
            fixed_size, object_name, cursor_shape — общие настройки.
            font_size — размер шрифта.
            extra_style — доп. CSS.

        Выход: QDateTimeEdit.
        """
        dt = QDateTimeEdit(parent)
        dt.setButtonSymbols(QAbstractSpinBox.UpDownArrows)
        if value is not None:
            dt.setDateTime(value)
        else:
            dt.setDateTime(QDateTime.currentDateTime())
        if object_name:
            dt.setObjectName(object_name)
        if cursor_shape is not None:
            dt.setCursor(cursor_shape)
        if fixed_size:
            dt.setFixedSize(*fixed_size)

        WidgetStyle.apply_datetime_edit(
            dt, bg_color, text_color, border, border_radius,
            padding, font_size, extra_style=extra_style,
        )
        InputWidgetFactory._set_explicit_colors(
            dt, bg_color, text_color,
        )
        return dt
    @staticmethod
    def create_date_edit(parent, value=None,
                         bg_color=(60, 50, 70, 0.9),
                         text_color=None,
                         border="1px solid #5a4a5c", border_radius=5,
                         padding="3px", fixed_size=None,
                         object_name=None, cursor_shape=None,
                         font_size=None, extra_style="",
                         display_format="dd.MM.yyyy"):
        """Создаёт стилизованный QDateEdit.

        Вход:
            parent — родитель.
            value — QDate начальное. None → текущая дата.
            bg_color, text_color, border, border_radius, padding — стиль.
            fixed_size, object_name, cursor_shape — общие настройки.
            font_size — размер шрифта.
            extra_style — доп. CSS.
            display_format — формат отображения (по умолчанию дд.мм.гггг).

        Выход: QDateEdit.
        """
        de = QDateEdit(parent)
        if value is None:
            value = QDate.currentDate()
        de.setDate(value)
        de.setDisplayFormat(display_format)

        if object_name:
            de.setObjectName(object_name)
        if cursor_shape is not None:
            de.setCursor(cursor_shape)
        if fixed_size:
            de.setFixedSize(*fixed_size)

        WidgetStyle.apply_date_edit(
            de, bg_color, text_color, border, border_radius,
            padding, font_size, extra_style,
        )
        InputWidgetFactory._set_explicit_colors(
            de, bg_color, text_color,
        )
        return de