"""
Фабрика кнопок.

Содержит ButtonFactory — единая точка создания QPushButton
с готовым QSS, и ActionButtonType — Enum-описание «кнопок действий».

ButtonFactory не наследует BaseWidgetFactory: QSS собирается
через ui.styles.WidgetStyle, а не через наследственные методы.
"""

from enum import Enum
from typing import Optional, Tuple

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton

from ui.styles import (
    WidgetStyle, ColorCalculator, IconRenderer, WindowStyle,
)
from ui.factories.base_factory import BaseWidgetFactory


class ActionButtonType(Enum):
    """Тип кнопки действия.

    Каждый член несёт готовый набор атрибутов для создания
    стилизованной кнопки: символ, цвет фона по умолчанию,
    фиксированный размер и размер шрифта.

    Использование:
        ButtonFactory.create_action_button(
            parent, ActionButtonType.DELETE, callback,
        )
    """

    START = ("start", (26, 26), "play")
    STOP = ("stop", (26, 26), "pause")
    COMPLETE = ("complete", (26, 26), "complete")
    EDIT = ("edit", (26, 26), "edit")
    RESTORE = ("restore", (26, 26), "restore")
    DELETE = ("delete", (26, 26), "close")

    def __init__(self, action_name: str, size: Tuple[int, int],
                 icon_type: str) -> None:
        self.action_name = action_name
        self.size = size
        self.icon_type = icon_type


class ButtonFactory:
    """Фабрика для создания кнопок.

    Роль: единая точка создания QPushButton. QSS собирается
          через WidgetStyle.apply_button — поддерживает
          :hover, :pressed, :disabled, выравнивание, шрифты.

    Публичный API:
        create_button — универсальная кнопка.
        create_action_button — кнопка-иконка из ActionButtonType.
        create_edit_button, create_complete_button,
        create_delete_button, create_restore_button — обёртки.
        create_datetime_button — кнопка даты/времени.
        create_buttons_from_config — массовое создание.
        create_add_button — круглая кнопка добавления +.
    """

    @staticmethod
    def _set_explicit_colors(widget, bg_color, text_color) -> None:
        """Записывает явно переданные цвета кнопки.

        Вход:
            widget — созданная кнопка.
            bg_color — итоговый явный фон или None.
            text_color — явный цвет текста или None.

        Роль:
            Таблица не должна перекрашивать кнопки, которым
            цвет задан явно. Если bg_color не передан и
            bg_modifier не использован, фон остаётся свободным
            для стиля таблицы.
        """
        data = {}
        if bg_color is not None:
            data["bg_color"] = bg_color
        if text_color is not None:
            data["text_color"] = text_color
        if data:
            widget._explicit_colors = data

    @staticmethod
    def _interpret_size(size):
        """Приводит размер к кортежу (w, h).

        Вход:
            size — None, int или (w, h).

        Выход:
            None или (w, h).
        """
        if size is None:
            return None
        if isinstance(size, int):
            return (size, size)
        if isinstance(size, (tuple, list)):
            if len(size) != 2:
                raise ValueError(
                    "ButtonFactory: размер должен быть int или (w, h)"
                )
            return (int(size[0]), int(size[1]))
        raise ValueError(
            "ButtonFactory: размер должен быть int или (w, h)"
        )


    @staticmethod
    def create_button(parent, text, bg_color=None, text_color=None,
                      padding="8px 16px", fixed_size=None, alignment=None,
                      object_name=None, cursor_shape=None, border_radius=5,
                      border="none", font_size=None, font_family=None,
                      font_weight=None, extra_style="", checkable=False,
                      checked=False, tooltip=None, min_size=None,
                      max_size=None, hover_color=None, pressed_color=None,
                      disabled_color=None, bg_modifier=None,
                      icon_type: str = None):
        """Создаёт стилизованную QPushButton.

        Вход:
            parent — родительский виджет.
            text — подпись.
            bg_color — цвет фона.
            text_color — цвет текста. None → контрастный.
            padding — внутренние отступы (CSS).
            fixed_size — (ширина, высота) или None.
            alignment — "left"/"center"/"right".
            object_name — objectName для селектора.
            cursor_shape — Qt.CursorShape.
            border_radius — радиус скругления в px.
            border — CSS-рамка.
            font_size, font_family, font_weight — шрифт.
            extra_style — дополнительный CSS.
            checkable — сделать ли checkable.
            checked — начальное состояние (если checkable).
            tooltip — подсказка.
            min_size, max_size — ограничения размеров.
            hover_color, pressed_color, disabled_color — цвета
                состояний. None → вычисляются автоматически.
            bg_modifier — опциональный (dr, dg, db) — прибавка
                к каналам bg_color. Применяется после резолва.
                alpha сохраняется из bg_color.
            icon_path — keyword-only. Путь к SVG или растровому
                изображению. None → иконка не ставится.
            icon_size — keyword-only. (w, h) или None.
                None → Qt-дефолт для иконки.

        Выход: QPushButton с QSS.
        """
        original_bg = bg_color
        btn = QPushButton(text, parent)
        btn.setAutoDefault(False)
        btn.setDefault(False)
        if object_name:
            btn.setObjectName(object_name)
        if cursor_shape:
            btn.setCursor(cursor_shape)
        if tooltip:
            btn.setToolTip(tooltip)
        fixed_size = ButtonFactory._interpret_size(fixed_size)
        min_size = ButtonFactory._interpret_size(min_size)
        max_size = ButtonFactory._interpret_size(max_size)
        if min_size:
            btn.setMinimumSize(*min_size)
        if max_size:
            btn.setMaximumSize(*max_size)
        if fixed_size:
            btn.setFixedSize(*fixed_size)
        if icon_type:
            btn.setIcon(IconRenderer.make_icon(icon_type, btn))
        if checkable:
            btn.setCheckable(True)
            btn.setChecked(checked)
        # Резолв фона от родителя, если не задан явно.
        if bg_color is None:
            bg_color = BaseWidgetFactory.resolve_element_bg(parent)

        # Покомпонентный сдвиг фона.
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

        WidgetStyle.apply_button(
            btn, bg_color, text_color, padding, border_radius, border,
            font_size, font_family, font_weight, alignment,
            hover_color, pressed_color, disabled_color, extra_style,
        )
        btn._style_kwargs = {
            "bg_color": bg_color,
            "text_color": text_color,
            "padding": padding,
            "border_radius": border_radius,
            "border": border,
            "font_size": font_size,
            "font_family": font_family,
            "font_weight": font_weight,
            "alignment": alignment,
            "hover_color": hover_color,
            "pressed_color": pressed_color,
            "disabled_color": disabled_color,
            "extra_style": extra_style,
        }
        explicit_bg = (
            bg_color
            if original_bg is not None or bg_modifier is not None
            else None
        )
        ButtonFactory._set_explicit_colors(
            btn, explicit_bg, text_color,
        )
        return btn

    @staticmethod
    def create_action_button(parent, action: ActionButtonType, callback,
                             size=None, bg_color=None, font_size=None,
                             tooltip=None):
        """Создаёт кнопку-иконку по типу действия.

        Вход:
            parent — родитель.
            action — ActionButtonType.
            callback — обработчик clicked.
            size — (w, h). None → из action.size.
            bg_color — цвет фона. None → из action.color.
            font_size — размер шрифта. None → из action.font_size.
            tooltip — подсказка.

        Выход: QPushButton.
        """
        size = ButtonFactory._interpret_size(size)
        if size is None:
            size = action.size
        if bg_color is None:
            # Берем чистый фон окна (без предварительного осветления)
            parent_bg = WindowStyle.resolve_parent_bg(parent, (63, 63, 63))

            # Если фон прозрачный — ставим базовый серый
            if (isinstance(parent_bg, (tuple, list))
                    and len(parent_bg) >= 4
                    and float(parent_bg[3]) == 0.0):
                parent_bg = (63, 63, 63, 1.0)

            bg_color = ColorCalculator.action_bg(action.action_name, parent_bg)

        btn = ButtonFactory.create_button(
            parent,
            text="",
            bg_color=bg_color,
            fixed_size=size if size is not None else action.size,
            padding="0px",
            icon_type=action.icon_type,
            tooltip=tooltip,
        )
        btn.clicked.connect(callback)
        return btn

    @staticmethod
    def create_edit_button(parent, callback, size=None, bg_color=None):
        """Кнопка редактирования (✎)."""
        return ButtonFactory.create_action_button(
            parent, ActionButtonType.EDIT, callback,
            size=size, bg_color=bg_color,
        )

    @staticmethod
    def create_complete_button(parent, callback, size=None, bg_color=None):
        """Кнопка выполнения (✓)."""
        return ButtonFactory.create_action_button(
            parent, ActionButtonType.COMPLETE, callback,
            size=size, bg_color=bg_color,
        )

    @staticmethod
    def create_delete_button(parent, callback, size=None, bg_color=None):
        """Кнопка удаления (✕)."""
        return ButtonFactory.create_action_button(
            parent, ActionButtonType.DELETE, callback,
            size=size, bg_color=bg_color,
        )

    @staticmethod
    def create_restore_button(parent, callback, size=None, bg_color=None):
        """Кнопка восстановления из архива (↺)."""
        return ButtonFactory.create_action_button(
            parent, ActionButtonType.RESTORE, callback,
            size=size, bg_color=bg_color,
        )

    @staticmethod
    def create_datetime_button(parent, callback):
        """Создаёт кнопку для отображения текущей даты и времени.

        Вход:
            parent — родитель.
            callback — обработчик clicked.

        Выход: QPushButton с полупрозрачным фоном.

        Роль: используется в MainWindow. Текст обновляется снаружи
              по таймеру; кнопка только отображает.
        """
        btn = ButtonFactory.create_button(
            parent,
            text="",
            bg_color=(255, 255, 255, 0.1),
            text_color=(255, 255, 255),
            padding="8px 12px",
            border_radius=10,
            border=(
                f"1px solid "
                f"{ColorCalculator.to_str((255, 255, 255, 0.3))}"
            ),
            font_size=14,
            font_weight="bold",
            object_name="datetime_btn",
            cursor_shape=Qt.PointingHandCursor,
            hover_color=(255, 255, 255, 0.2),
        )
        btn.clicked.connect(callback)
        return btn

    @staticmethod
    def create_buttons_from_config(parent, configs, handlers=None,
                                   defaults: dict | None = None) -> dict:
        """Создаёт набор кнопок по конфигурации.

        Вход:
            parent — родительский виджет.
            configs — список кортежей или словарей.
                      Кортеж: (attr, text, color
                      [, padding, fixed_size, object_name,
                       cursor_shape, extra_style]).
                      Словарь: attr, text, bg_color и остальные
                      параметры create_button.
            handlers — dict {attr: callable | имя_метода}.
            defaults — общие параметры create_button. Сливаются
                       с каждым config: config перекрывает defaults.
                       Ключ attr в defaults запрещён.

        Выход:
            dict {attr: QPushButton}.

        Роль:
            Массовое создание кнопок одной строкой. Общие настройки
            задаются в defaults, отличия — в configs. Атрибут attr
            устанавливается на parent через setattr.
        """
        if handlers is None:
            handlers = {}

        common = dict(defaults or {})
        if "attr" in common:
            raise ValueError(
                "ButtonFactory.create_buttons_from_config: "
                "defaults не должен содержать attr"
            )

        created = {}

        for cfg in configs:
            if isinstance(cfg, (tuple, list)):
                config = {
                    "attr": cfg[0],
                    "text": cfg[1],
                    "bg_color": cfg[2],
                    "padding": cfg[3] if len(cfg) > 3 else "8px 16px",
                    "fixed_size": cfg[4] if len(cfg) > 4 else None,
                    "object_name": cfg[5] if len(cfg) > 5 else None,
                    "cursor_shape": cfg[6] if len(cfg) > 6 else None,
                    "extra_style": cfg[7] if len(cfg) > 7 else "",
                }
            else:
                config = dict(cfg)

            merged = {**common, **config}
            attr = (merged.get("attr") or "").strip()
            if not attr:
                raise ValueError(
                    "ButtonFactory.create_buttons_from_config: "
                    "в конфиге отсутствует attr"
                )

            btn = ButtonFactory.create_button(
                parent,
                text=merged.get("text", ""),
                bg_color=merged.get("bg_color"),
                text_color=merged.get("text_color"),
                padding=merged.get("padding", "8px 16px"),
                fixed_size=merged.get("fixed_size"),
                alignment=merged.get("alignment"),
                object_name=merged.get("object_name"),
                cursor_shape=merged.get("cursor_shape"),
                border_radius=merged.get("border_radius", 5),
                border=merged.get("border", "none"),
                font_size=merged.get("font_size"),
                font_family=merged.get("font_family"),
                font_weight=merged.get("font_weight"),
                extra_style=merged.get("extra_style", ""),
                checkable=merged.get("checkable", False),
                checked=merged.get("checked", False),
                tooltip=merged.get("tooltip"),
                min_size=merged.get("min_size"),
                max_size=merged.get("max_size"),
                hover_color=merged.get("hover_color"),
                pressed_color=merged.get("pressed_color"),
                disabled_color=merged.get("disabled_color"),
                bg_modifier=merged.get("bg_modifier"),
                icon_type=merged.get("icon_type"),
            )

            handler = handlers.get(attr)
            if handler:
                if callable(handler):
                    btn.clicked.connect(handler)
                else:
                    btn.clicked.connect(getattr(parent, handler))

            setattr(parent, attr, btn)
            created[attr] = btn

        return created

    @staticmethod
    def create_add_button(parent, callback, size=(40, 40),
                          bg_color=(255, 255, 255, 0.15),
                          border=None,
                          font_size=18,
                          hover_color=(255, 255, 255, 0.3)):
        """Создаёт круглую кнопку добавления «+».

        Вход:
            parent — родитель.
            callback — обработчик clicked.
            size — (w, h). Радиус = ширина // 2.
            bg_color — фон.
            border — CSS-рамка.
            font_size — размер шрифта.
            hover_color — цвет при наведении.

        Выход: QPushButton.

        Роль: используется в списках и сетках. Белый цвет текста
              задаётся через extra_style — для полупрозрачного
              белого авто-расчёт не подходит.
        """
        size = ButtonFactory._interpret_size(size)
        if border is None:
            border = (
                f"1px solid "
                f"{ColorCalculator.to_str((255, 255, 255, 0.3))}"
            )
        btn = ButtonFactory.create_button(
            parent,
            text="",
            bg_color=bg_color,
            fixed_size=size,
            border_radius=size[0] // 2,
            border=border,
            font_size=font_size,
            hover_color=hover_color,
            icon_type="add",
        )
        btn.clicked.connect(callback)
        return btn