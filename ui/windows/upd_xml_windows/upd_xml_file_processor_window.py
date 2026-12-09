"""
Окно обработки файла для УПД.

Содержит UpdXmlFileProcessorWindow:
    Начать — запускает UpdXmlFileProcessorService.
    Готово — возвращает FileProcessResult.

Роль в программе:
    Модальный сборщик данных из Excel. Сервис не знает про UI:
    окно передаёт ему колбэки для листа, подтверждений,
    сопоставления заголовков, НДС, артикулов и цен.
"""

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from services.upd_xml_services.upd_xml_sub_services import (
    UpdXmlFileProcessorService,
)
from ui.base import BaseEditDialog
from ui.factories.factories import (
    ButtonFactory,
    FileDialogFactory,
    LabelFactory,
    LayoutFactory,
    ListWidgetFactory,
)
from ui.styles import ColorCalculator, WindowStyle
from ui.windows.message_dialog import (
    MessageDialog,
    NotificationDialog,
)
from ui.windows.upd_xml_windows.upd_xml_manual_values_dialog import (
    ManualValueField,
    UpdXmlManualValuesDialog,
)

class UpdXmlFileProcessorWindow(BaseEditDialog):
    """Окно обработки Excel-файла для УПД."""

    LOGGER_SOURCE = "UpdXmlFileProcessorWindow.upd_xml_file_processor_window"
    LOGGER_DOMAIN = "upd_xml"
    DEFAULT_WIDTH = 500
    DEFAULT_HEIGHT = 600

    def __init__(self, parent=None, file_path="", default_vat=None,
                 log_manager_v2=None, info_callback=None):
        """Конструктор.

        Вход:
            parent — родительское окно.
            file_path — выбранный Excel-файл.
            default_vat — НДС из сервисного окна.
            log_manager_v2 — LogManagerV2 или None.
        """
        self.file_path = file_path
        self.default_vat = default_vat
        self.info_callback = info_callback

        parent_bg = WindowStyle.resolve_parent_bg(
            parent, (64, 48, 66, 0.8),
        )
        bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r,
            g_fn=lambda g: min(255, int(g * 1.40)),
            b_fn=lambda b: min(255, int(b * 1.25)),
        )

        self._manual_articles_count = 0
        self._manual_prices_count = 0
        self._result = None

        super().__init__(
            parent=parent,
            title="Обработка файла",
            bg_color=bg_color,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            close_button=False,
            ok_cancel=False,
            draggable=True,
            modal=True,
            log_manager_v2=log_manager_v2,
        )

    def _build_content(self, layout) -> None:
        """Строит источник, результат и нижнюю строку кнопок."""
        source_btn_bg = ColorCalculator.element_bg_for(
            self.bg_color,
            r_div=1, g_div=1, b_div=1, divisor=8,
        )
        self.btn_source = ButtonFactory.create_button(
            self, "Источник", source_btn_bg,
            padding="4px 8px", fixed_size=(110, 32),
        )
        self.btn_source.clicked.connect(self._on_source_clicked)

        file_bg = ColorCalculator.derive(
            self.bg_color,
            r_fn=lambda r: r - 30,
            g_fn=lambda g: g - 30,
            b_fn=lambda b: b - 30,
            alpha=0.85,
        )
        self.file_label = LabelFactory.create_label(
            self,
            Path(self.file_path).name if self.file_path else "Файл не выбран",
            bg_color=file_bg,
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=False,
            padding="4px 8px",
            border_radius=5,
        )

        source_row = LayoutFactory.create_row(
            self,
            self.btn_source,
            self.file_label,
            element_stretches={1: 1},
            element_alignment=Qt.AlignVCenter,
            spacing=6,
        )
        layout.addWidget(source_row)

        scroll, _content_widget, self.result_layout = (
            ListWidgetFactory.create_scroll_container(
                self,
                spacing=6,
                bg_color=self.bg_color,
            )
        )
        layout.addWidget(scroll)

        self.btn_start = ButtonFactory.create_button(
            self, "Начать", (80, 90, 120, 0.8),
            padding="8px 16px", fixed_size=(160, 32),
        )
        self.btn_start.clicked.connect(self._on_start_clicked)
        self.btn_start.setEnabled(bool(self.file_path))

        self.btn_done = ButtonFactory.create_button(
            self, "Готово", (70, 120, 90, 0.8),
            padding="8px 16px", fixed_size=(160, 32),
        )
        self.btn_done.setEnabled(False)
        self.btn_done.clicked.connect(self.accept)

        self.btn_close = ButtonFactory.create_button(
            self, "Закрыть", (120, 70, 70, 0.8),
            padding="8px 16px", fixed_size=(120, 32),
        )
        self.btn_close.clicked.connect(self.reject)

        buttons_row = LayoutFactory.create_row(
            self,
            self.btn_start,
            self.btn_done,
            self.btn_close,
            stretches={0: 1},
        )
        layout.addWidget(buttons_row)

    # ---------- Запуск ----------
    def _on_source_clicked(self) -> None:
        """Выбирает Excel-файл для обработки."""
        default_dir = None
        parent = self.parent()
        if parent is not None:
            default_dir = getattr(parent, "target_dir", None)

        file_path = FileDialogFactory.open_file_dialog(
            self,
            title="Выберите Excel-файл",
            default_dir=default_dir,
            filter="Excel (*.xlsx *.xls)",
        )
        if not file_path:
            return

        self.file_path = file_path
        self.file_label.setText(Path(file_path).name)
        self.btn_start.setEnabled(True)
        self.btn_done.setEnabled(False)
        self._result = None
        self._clear_results()

    def _on_start_clicked(self) -> None:
        """Запускает сервис обработки файла."""
        if not self.file_path:
            self._step("Файл не выбран")
            return
        self._clear_results()
        self._manual_articles_count = 0
        self._manual_prices_count = 0
        self.btn_start.setEnabled(False)
        self.btn_done.setEnabled(False)
        self._step(
            f"Обработка файла начата: {Path(self.file_path).name}"
        )
        try:
            result = UpdXmlFileProcessorService.process(
                self.file_path,
                default_vat=self.default_vat,
                ask_sheet=self._ask_sheet,
                ask_confirm=self._ask_confirm,
                ask_mapping=self._ask_mapping,
                ask_vat=self._ask_vat,
                ask_manual_articles=self._ask_manual_articles,
                ask_manual_prices=self._ask_manual_prices,
            )
        except ValueError as error:
            if self.logger is not None:
                self.logger.critical(
                    f"Ошибка обработки: {error}",
                    can_influence=True,
                )
            self.btn_start.setEnabled(True)
            return

        self._result = result
        self._render_result(result)
        self._info_block(self._build_result_info(result))
        self.btn_done.setEnabled(True)

    # ---------- Результат ----------
    def _collect_result(self):
        """Возвращает FileProcessResult, полученный при обработке.

        Выход:
            self._result или None, если обработка не завершилась.

        Роль:
            BaseEditDialog.accept() вызывает _collect_result()
            и присваивает результат в self._result. Без этого
            метода базовый _collect_result возвращает None
            и затирает уже сохранённый FileProcessResult.
        """
        return self._result

    def _render_result(self, result) -> None:
        """Показывает обнаруженные параметры парами."""
        pairs = [
            ("Артикулы", self._article_mode_text(result.article_mode)),
            ("Наименования", str(result.unique_names)),
            ("Кизы", self._kiz_status_text(result.kiz_status)),
            ("НДС", self._vat_text(result.vat_rate)),
            ("Количество", self._format_quantity(result.total_quantity)),
            ("Цена", f"{result.total_price:.2f}"),
        ]
        value_bg = ColorCalculator.derive(
            self.bg_color,
            r_fn=lambda r: r - 25,
            g_fn=lambda g: g - 25,
            b_fn=lambda b: b - 25,
            alpha=0.85,
        )

        for key_text, value_text in pairs:
            key_label = LabelFactory.create_label(
                self, key_text,
                bg_color=(0, 0, 0, 0),
                alignment=Qt.AlignRight | Qt.AlignVCenter,
                word_wrap=False,
            )
            key_label.setFixedWidth(110)

            value_label = LabelFactory.create_label(
                self, value_text,
                bg_color=value_bg,
                alignment=Qt.AlignLeft | Qt.AlignVCenter,
                word_wrap=True,
                padding="2px 6px",
                border_radius=4,
            )

            row = LayoutFactory.create_row(
                self,
                key_label,
                value_label,
                element_stretches={1: 1},
                element_alignment=Qt.AlignVCenter,
                spacing=6,
            )
            self.result_layout.addWidget(row)

    def _clear_results(self) -> None:
        """Очищает прокручиваемый результат."""
        while self.result_layout.count():
            item = self.result_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()


    # ---------- Колбэки сервиса ----------

    def _step(self, message: str) -> None:
        """Пишет пошаговое событие в debug."""
        if self.logger is not None:
            self.logger.debug(message)

    def _info_block(self, message: str) -> None:
        """Пишет итоговый блок в info и в status_log окна."""
        if self.logger is not None:
            self.logger.info(message)
        if self.info_callback is not None:
            self.info_callback(message)

    def _build_result_info(self, result) -> str:
        """Собирает итоговый INFO-блок по результату файла."""
        return (
            "\nФайл обработан:\n"
            f"  Файл:         {Path(self.file_path).name}\n"
            f"  Лист:         {result.sheet_name}\n"
            f"  Заголовки:    \n"
            f"      строка -  {result.header_row}\n "
            f"      полей  -  {result.fields_count}\n"
            f"  Неизвестных:  {result.unknown_headers_count}\n"
            f"  НДС:          {self._vat_text(result.vat_rate)}\n"
            f"  Артикулы:     введено {self._manual_articles_count}\n"
            f"  Цены:         введено {self._manual_prices_count}\n"
            f"  Позиций:      {len(result.items)}\n"
            f"  Наим.:        {result.unique_names}\n"
            f"  Количество:   {self._format_quantity(result.total_quantity)}\n"
            f"  Сумма:        {result.total_price:.2f}\n"
        )

    def _ask_sheet(self, sheet_names) -> str:
        """Просит выбрать лист, если их несколько."""
        field = ManualValueField(
            key="sheet",
            label="Лист",
            value=sheet_names[0],
            placeholder="Имя листа",
        )
        dialog = UpdXmlManualValuesDialog(
            self,
            "Выбор листа",
            [field],
            self.log_manager_v2,
        )
        if dialog.exec() != QDialog.Accepted:
            raise ValueError("Лист не выбран")

        selected = dialog.get_result().get("sheet", "").strip()
        if selected not in sheet_names:
            raise ValueError(f"Лист не найден: {selected}")
        self._step(f"Выбран лист: {selected}")
        return selected

    def _ask_confirm(self, message: str) -> bool:
        """Показывает вопрос Да/Нет."""
        result = MessageDialog.question(
            self,
            message,
            bg_color=self.bg_color,
        )
        return result == QDialog.Accepted

    def _ask_mapping(self, unknown, known_fields) -> dict:
        """Просит сопоставить неизвестные заголовки с полями."""
        fields = []
        for col_index, text in unknown:
            fields.append(ManualValueField(
                key=str(col_index),
                label=f"«{text}» → поле",
                placeholder=" / ".join(known_fields),
            ))

        dialog = UpdXmlManualValuesDialog(
            self,
            "Сопоставление заголовков",
            fields,
            self.log_manager_v2,
        )
        if dialog.exec() != QDialog.Accepted:
            return None

        result = dialog.get_result()
        mapping = {}
        for col_index, _text in unknown:
            field = result.get(str(col_index), "").strip()
            if field in known_fields:
                mapping[field] = col_index
        self._step(
            f"Сопоставление заголовков: неизвестных {len(unknown)}, "
            f"сопоставлено {len(mapping)}"
        )
        return mapping

    def _ask_vat(self, values, default_vat):
        """Просит выбрать ставку НДС, если в файле их несколько."""
        options = ", ".join(self._vat_text(value) for value in values)
        field = ManualValueField(
            key="vat",
            label=f"Ставка НДС ({options})",
            value=self._vat_text(default_vat),
            placeholder="20 или Без НДС",
        )
        dialog = UpdXmlManualValuesDialog(
            self,
            "Выбор НДС",
            [field],
            self.log_manager_v2,
        )
        if dialog.exec() != QDialog.Accepted:
            raise ValueError("Ставка НДС не выбрана")

        text = dialog.get_result().get("vat", "").strip().lower()
        if text in ("", "без ндс", "без", "none"):
            return None
        try:
            value = int(text.replace("%", "").strip())
        except ValueError:
            raise ValueError(f"Некорректная ставка НДС: {text}")

        self._step(f"Выбрана ставка НДС: {self._vat_text(value)}")
        return value


    def _ask_manual_articles(self, names) -> dict:
        """Просит артикулы для уникальных наименований."""
        fields = [
            ManualValueField(
                key=name,
                label=name,
                placeholder="Артикул",
            )
            for name in names
        ]
        dialog = UpdXmlManualValuesDialog(
            self,
            "Ввод артикулов",
            fields,
            self.log_manager_v2,
        )
        if dialog.exec() != QDialog.Accepted:
            raise ValueError("Обработка отменена")

        result = dialog.get_result()
        self._manual_articles_count = len(result)
        self._step(f"Введены артикулы: {len(result)}")
        return result

    def _ask_manual_prices(self, names) -> dict:
        """Просит цены для уникальных наименований."""
        fields = [
            ManualValueField(
                key=name,
                label=name,
                placeholder="Цена",
            )
            for name in names
        ]
        dialog = UpdXmlManualValuesDialog(
            self,
            "Ввод цен",
            fields,
            self.log_manager_v2,
        )
        if dialog.exec() != QDialog.Accepted:
            raise ValueError("Обработка отменена")

        result = dialog.get_result()
        self._manual_prices_count = len(result)
        self._step(f"Введены цены: {len(result)}")
        return result

    # ---------- Тексты ----------

    @staticmethod
    def _article_mode_text(mode: str) -> str:
        """Переводит режим артикулов в текст."""
        mapping = {
            "column": "есть все",
            "gtin": "GTIN",
            "manual": "Польз",
            "mixed": "смешанно",
            "none": "нет",
        }
        return mapping.get(mode, "нет")

    @staticmethod
    def _kiz_status_text(status: str) -> str:
        """Переводит статус КИЗов в текст."""
        mapping = {
            "yes": "есть",
            "no": "нет",
            "mixed": "смешанно",
        }
        return mapping.get(status, "нет")

    @staticmethod
    def _vat_text(vat_rate) -> str:
        """Возвращает текст ставки НДС."""
        if vat_rate is None:
            return "Без НДС"
        return f"{vat_rate}%"

    @staticmethod
    def _format_quantity(value) -> str:
        """Форматирует количество без лишних нулей."""
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        return text or "0"