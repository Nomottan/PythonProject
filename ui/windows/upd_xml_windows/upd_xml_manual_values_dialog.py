"""
Универсальное окно ручного ввода значений для УПД.

Содержит:
    ManualValueField — описание одного поля.
    UpdXmlManualValuesDialog — прокручиваемый список пар
                              «лейбл — поле ввода».

Роль в программе:
    Одно окно для артикулов и цен. Сервис обработки файла
    передаёт список полей, окно возвращает dict {key: value}.
    Крестик закрывает окно с отменой — сервис останавливает
    весь процесс.
"""

from dataclasses import dataclass

from PySide6.QtCore import Qt

from ui.base import BaseEditDialog
from ui.factories.factories import (
    ButtonFactory,
    InputWidgetFactory,
    LabelFactory,
    LayoutFactory,
    ListWidgetFactory,
)
from ui.styles import WindowStyle

@dataclass
class ManualValueField:
    """Описание одного поля ручного ввода.

    Поля:
        key — ключ результата.
        label — подпись над полем.
        value — начальное значение.
        placeholder — подсказка внутри поля.
    """

    key: str
    label: str
    value: str = ""
    placeholder: str = ""

class UpdXmlManualValuesDialog(BaseEditDialog):
    """Прокручиваемый список пар «лейбл — поле ввода»."""

    DEFAULT_WIDTH = 420
    DEFAULT_HEIGHT = 500

    def __init__(self, parent=None, title="",
                 fields=None, log_manager_v2=None):
        """Конструктор.

        Вход:
            parent — родительское окно.
            title — заголовок окна.
            fields — list[ManualValueField].
            log_manager_v2 — LogManagerV2 или None.
        """
        self._fields = fields or []
        self._inputs = {}

        bg_color = WindowStyle.resolve_parent_bg(
            parent, (64, 48, 66, 0.8),
        )
        super().__init__(
            parent=parent,
            title=title,
            bg_color=bg_color,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            close_button=True,
            ok_cancel=False,
            draggable=True,
            modal=True,
            log_manager_v2=log_manager_v2,
        )

    def _build_content(self, layout) -> None:
        """Строит прокручиваемый список полей."""
        scroll, _content_widget, content_layout = (
            ListWidgetFactory.create_scroll_container(
                self,
                spacing=6,
                bg_color=self.bg_color,
            )
        )

        for field in self._fields:
            label = LabelFactory.create_label(
                self,
                field.label,
                bg_color=(0, 0, 0, 0),
                alignment=Qt.AlignLeft | Qt.AlignVCenter,
                word_wrap=True,
            )
            content_layout.addWidget(label)

            line_edit = InputWidgetFactory.create_default_line_edit(
                self,
                text=field.value,
                bg_color=self.bg_color,
                placeholder=field.placeholder,
            )
            self._inputs[field.key] = line_edit
            content_layout.addWidget(line_edit)

        content_layout.addStretch()
        layout.addWidget(scroll)

        done_button = ButtonFactory.create_button(
            self,
            "Готово",
            (70, 120, 90, 0.8),
            padding="8px 16px",
            fixed_size=(160, 32),
        )
        done_button.clicked.connect(self.accept)
        LayoutFactory.add_centered_widget(layout, done_button)

    def _collect_result(self) -> dict:
        """Возвращает {key: введённое значение}."""
        return {
            key: line_edit.text().strip()
            for key, line_edit in self._inputs.items()
        }