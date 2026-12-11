"""
Общий стиль элемента.

Содержит ElementStyle — нейтральное описание того, как должен
выглядеть элемент после стилизации оркестратором.

Роль в программе:
    CompositeTableFactory считает ElementStyle по типу элемента.
    CompositeTable применяет его к простым виджетам через
    WidgetStyle, а сложные виджеты получают его через
    apply_element_style.

    DropdownComposite и CheckBox не знают, кто именно передал
    стиль — таблица, диалог или другой композит.
"""

from dataclasses import dataclass

@dataclass(frozen=True)
class ElementStyle:
    """Стиль элемента.

    Поля:
        bg_color — фон.
        text_color — цвет текста.
        border_color — цвет рамки или None.
        border_width — толщина рамки в px.
        border_radius — радиус скругления в px.
    """

    bg_color: tuple | None = None
    text_color: object = None
    border_color: tuple | None = None
    border_width: int = 0
    border_radius: int = 0