"""
Окно обработки файла для УПД.

Содержит:
    FileProcessRow — строка позиции.
    UpdXmlKizDialog — диалог КИЗов.
    UpdXmlFileProcessorWindow — окно обработки файла.

Роль в программе:
    Модальный сборщик данных из Excel. Сервис не знает про UI:
    окно передаёт ему колбэки листа, подтверждения и маппинга.
    Результат хранится в state-словаре и возвращается в сервисное
    окно для повторного открытия.
"""

from decimal import Decimal
from functools import partial
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from models.upd_xml_file_models import FileProcessItem
from services.upd_xml_services.upd_xml_sub_services import (
    UpdXmlFileProcessorService,
)
from ui.base import BaseEditDialog
from ui.factories.factories import (
    ButtonFactory,
    FileDialogFactory,
    InputWidgetFactory,
    LabelFactory,
    LayoutFactory,
    ListWidgetFactory,
)
from ui.styles import ColorCalculator, WindowStyle
from ui.factories.composite_table_factory import CompositeTableFactory
from ui.factories.window_block_factory import WindowBlockFactory
from ui.windows.message_dialog import (
    MessageDialog,
    NotificationDialog,
)
from ui.windows.upd_xml_windows.upd_xml_manual_values_dialog import (
    ManualValueField,
    UpdXmlManualValuesDialog,
)
from utils.kiz_utils import KizUtils
from utils.parsers import NumberParser
from utils.price_utils import PriceFallback
from utils.text_utils import TextUtils
from utils.documents.upd_xml_file_utils import UpdXmlFileUtils

class FileProcessRow:
    """Строка позиции в таблице обработки файла.

    Хранит виджеты ячеек, КИЗы и отдаёт FileProcessItem.
    """

    def __init__(
            self, window, row_key,
            article_edit, name_edit, price_edit,
            quantity_edit, kiz_button, dynamic_container,
            gtin="", kizs=None):
        """Конструктор строки.

        Вход:
            window — UpdXmlFileProcessorWindow.
            row_key — ключ строки в CompositeTable.
            article_edit, name_edit, price_edit — поля ввода.
            quantity_edit — поле количества.
            kiz_button — кнопка КИЗов.
            dynamic_container — контейнер динамической колонки.
            gtin — GTIN позиции.
            kizs — список КИЗов.
        """
        self._window = window
        self.row_key = row_key
        self.article_edit = article_edit
        self.name_edit = name_edit
        self.price_edit = price_edit
        self.quantity_edit = quantity_edit
        self.kiz_button = kiz_button
        self.dynamic_container = dynamic_container
        self.gtin = gtin
        self.kizs = list(kizs or [])

        self.article_edit.editingFinished.connect(
            self._window._on_row_changed
        )
        self.name_edit.editingFinished.connect(
            self._window._on_row_changed
        )
        self.price_edit.editingFinished.connect(
            self._window._on_row_changed
        )
        self.quantity_edit.editingFinished.connect(
            self._on_quantity_edited
        )
        self.kiz_button.clicked.connect(self._on_kiz_clicked)
        self._update_dynamic()

    def _on_quantity_edited(self) -> None:
        """Валидирует количество как int при потере фокуса."""
        text = self.quantity_edit.text().strip()
        value = NumberParser.to_int(text)
        if value is None:
            self.quantity_edit.clear()
            self.quantity_edit.setText("0")
        else:
            self.quantity_edit.setText(str(value))
        self._window._on_row_changed()

    def _on_kiz_clicked(self) -> None:
        """Открывает KIZ-диалог для строки."""
        self._window._open_kiz_dialog(self)

    def set_kizs(self, kizs) -> None:
        """Устанавливает КИЗы строки и обновляет динамическую колонку."""
        self.kizs = list(kizs)
        self._update_dynamic()

    def _update_dynamic(self) -> None:
        """Переключает динамическую колонку между количеством и КИЗами."""
        count = len(self.kizs)
        self.kiz_button.setText(f"КИЗы ({count})")
        if count > 0:
            self.quantity_edit.setVisible(False)
            self.kiz_button.setVisible(True)
            self.quantity_edit.setText(str(count))
        else:
            self.quantity_edit.setVisible(True)
            self.kiz_button.setVisible(False)

    def collect_item(self, vat_rate) -> FileProcessItem:
        """Собирает FileProcessItem из полей строки.

        Вход:
            vat_rate — общая ставка НДС.

        Выход:
            FileProcessItem. Некорректная цена получает -1,
            чтобы collect_item_errors её увидел.
        """
        name = self.name_edit.text().strip()
        article = self.article_edit.text().strip()

        price_text = self.price_edit.text().strip()
        if price_text:
            price = NumberParser.to_decimal(price_text)
            if price is None or price < 0:
                price = Decimal("-1")
        else:
            price = Decimal("0")

        if self.kizs:
            quantity = Decimal(len(self.kizs))
        else:
            quantity_value = NumberParser.to_int(
                self.quantity_edit.text().strip()
            )
            if quantity_value is None:
                quantity_value = 0
            quantity = Decimal(quantity_value)

        return FileProcessItem(
            name=name,
            article=article,
            gtin=self.gtin,
            kizs=list(self.kizs),
            quantity=quantity,
            price=price,
            vat_rate=vat_rate,
            article_source=(
                UpdXmlFileUtils.ARTICLE_SOURCE_MANUAL
                if article else UpdXmlFileUtils.ARTICLE_SOURCE_NONE
            ),
        )

class UpdXmlKizDialog(BaseEditDialog):
    """Диалог ввода КИЗов.

    Левое поле — принятые КИЗы с удалением.
    Правое поле — ввод. Кнопка «Добавить» переносит валидные
    КИЗы влево, невалидные оставляет справа.
    """

    DEFAULT_WIDTH = 700
    DEFAULT_HEIGHT = 450

    def __init__(self, parent=None, kizs=None, log_manager_v2=None):
        """Конструктор диалога.

        Вход:
            parent — родитель.
            kizs — начальный список КИЗов.
            log_manager_v2 — LogManagerV2 или None.
        """
        self._kizs = list(kizs or [])

        parent_bg = WindowStyle.resolve_parent_bg(
            parent, (64, 48, 66, 0.8),
        )
        bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r,
            g_fn=lambda g: min(255, int(g * 1.40)),
            b_fn=lambda b: min(255, int(b * 1.25)),
        )

        super().__init__(
            parent=parent,
            title="КИЗы",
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
        """Строит два поля и нижние кнопки."""
        left_scroll, _left_content, self._left_layout = (
            ListWidgetFactory.create_scroll_container(
                self, spacing=4, bg_color=self.bg_color,
            )
        )
        left_scroll.setMinimumHeight(220)

        self._right_edit = InputWidgetFactory.create_text_edit(
            self,
            placeholder="Введите КИЗы...",
            bg_color=self.bg_color,
            border_radius=5,
            padding="5px",
        )
        self._right_edit.setMinimumHeight(220)

        fields_row = LayoutFactory.create_row(
            self,
            left_scroll,
            self._right_edit,
            element_stretches={0: 1, 1: 1},
            spacing=8,
        )
        layout.addWidget(fields_row, 1)

        btn_bg = ColorCalculator.element_bg_for(
            self.bg_color,
            r_div=1, g_div=1, b_div=1, divisor=8,
        )
        self.btn_add = ButtonFactory.create_button(
            self, "Добавить", btn_bg,
            padding="8px 16px", fixed_size=(140, 32),
        )
        self.btn_add.clicked.connect(self._on_add_clicked)

        self.btn_done = ButtonFactory.create_button(
            self, "Готово", (70, 120, 90, 0.8),
            padding="8px 16px", fixed_size=(140, 32),
        )
        self.btn_done.clicked.connect(self.accept)

        buttons_row = LayoutFactory.create_row(
            self,
            self.btn_add,
            self.btn_done,
            spacing=8,
        )
        layout.addWidget(buttons_row)

        self._rebuild_left()

    def _rebuild_left(self) -> None:
        """Перестраивает левый список КИЗов."""
        while self._left_layout.count():
            item = self._left_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        for kiz in self._kizs:
            label = LabelFactory.create_label(
                self,
                kiz,
                bg_color=(0, 0, 0, 0),
                alignment=Qt.AlignLeft | Qt.AlignVCenter,
                word_wrap=False,
            )
            delete_btn = ButtonFactory.create_delete_button(
                self,
                callback=partial(self._remove_kiz, kiz),
                bg_color=self.bg_color,
                size=20,
            )
            row = LayoutFactory.create_row(
                self,
                label,
                delete_btn,
                element_stretches={0: 1},
                element_alignment=Qt.AlignVCenter,
                spacing=4,
            )
            self._left_layout.addWidget(row)

    def _on_add_clicked(self) -> None:
        """Переносит валидные КИЗы влево, невалидные оставляет справа."""
        raw = self._right_edit.toPlainText()
        valid, invalid = KizUtils.clean_manual_kizs(
            raw, existing=self._kizs,
        )
        if valid:
            self._kizs.extend(valid)
            self._rebuild_left()

        self._right_edit.setPlainText("\n".join(invalid))

    def _remove_kiz(self, kiz, checked=False) -> None:
        """Удаляет КИЗ из левого списка."""
        if kiz in self._kizs:
            self._kizs.remove(kiz)
            self._rebuild_left()

    def _collect_result(self):
        """Возвращает список принятых КИЗов."""
        return list(self._kizs)

class UpdXmlFileProcessorWindow(BaseEditDialog):
    """Окно обработки Excel-файла для УПД."""

    LOGGER_SOURCE = "UpdXmlFileProcessorWindow.upd_xml_file_processor_window"
    LOGGER_DOMAIN = "upd_xml"
    DEFAULT_WIDTH = 700
    DEFAULT_HEIGHT = 650

    RESULT_APPEND = 2
    RESULT_REPLACE = 3
    RESULT_CANCEL = 0

    VAT_ITEMS = ("Без НДС", "5%", "7%", "10%", "20%", "22%")
    VAT_RATES = (None, 5, 7, 10, 20, 22)

    def __init__(self, parent=None, file_path="", default_vat=None,
                 log_manager_v2=None, info_callback=None, state=None):
        """Конструктор.

        Вход:
            parent — родительское окно.
            file_path — выбранный Excel-файл.
            default_vat — НДС из сервисного окна.
            log_manager_v2 — LogManagerV2 или None.
            info_callback — колбэк для INFO-блока.
            state — dict состояния: file_path и result.
        """
        self.state = state if state is not None else {}
        self.file_path = file_path or self.state.get("file_path", "")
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

        self._result = self.state.get("result")
        self._rows = {}
        self._next_row_id = 0
        self._vat_rate = (
            self._result.vat_rate
            if self._result is not None else default_vat
        )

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
        """Строит верх, таблицу, кнопку добавления и сводку."""
        self._element_bg = ColorCalculator.element_bg_for(
            self.bg_color,
            r_div=1, g_div=1, b_div=1, divisor=8,
        )

        self.btn_source = ButtonFactory.create_button(
            self, "Источник", self._element_bg,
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

        self.btn_start = ButtonFactory.create_button(
            self, "Начать", (80, 90, 120, 0.8),
            padding="8px 16px", fixed_size=(120, 32),
        )
        self.btn_start.clicked.connect(self._on_start_clicked)
        self.btn_start.setEnabled(bool(self.file_path))

        self.btn_done = ButtonFactory.create_button(
            self, "Готово", (70, 120, 90, 0.8),
            padding="8px 16px", fixed_size=(120, 32),
        )
        self.btn_done.clicked.connect(self._on_done_clicked)
        self.btn_done.setEnabled(self._result is not None)

        self.btn_close = ButtonFactory.create_button(
            self, "Закрыть", (120, 70, 70, 0.8),
            padding="8px 16px", fixed_size=(100, 32),
        )
        self.btn_close.clicked.connect(self.reject)

        top_row = LayoutFactory.create_row(
            self,
            self.btn_source,
            self.file_label,
            self.btn_start,
            self.btn_done,
            self.btn_close,
            element_stretches={1: 1},
            element_alignment=Qt.AlignVCenter,
            spacing=6,
        )
        layout.addWidget(top_row)

        columns = [
            {"key": "article", "header": "Артикул",
             "width": 130, "stretch": 1,
             "cell_factory": lambda row_key, row_data:
             row_data["article_widget"]},
            {"key": "name", "header": "Наименование",
             "width": 220, "stretch": 2,
             "cell_factory": lambda row_key, row_data:
             row_data["name_widget"]},
            {"key": "price", "header": "Цена",
             "width": 90, "stretch": 1,
             "cell_factory": lambda row_key, row_data:
             row_data["price_widget"]},
            {"key": "dynamic", "header": "Количество / КИЗы",
             "width": 130, "stretch": 1,
             "cell_factory": lambda row_key, row_data:
             row_data["dynamic_widget"]},
        ]
        self.table = CompositeTableFactory.create_table(
            self,
            config={
                "settings": {
                    "show_delete_button": True,
                    "show_add_button": True,
                    "disposals": "right",
                },
                "columns": columns,
            },
            logger=self.logger,
            bg_color=self.bg_color,
        )
        self.table.row_removed.connect(self._on_table_row_removed)
        self.table.row_restored.connect(self._on_table_row_restored)
        self.table.add_requested.connect(self._on_add_row_clicked)
        layout.addWidget(self.table, 1)

        self.lbl_positions = LabelFactory.create_label(
            self, "Позиции: 0",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.lbl_names = LabelFactory.create_label(
            self, "Наименования: 0",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.lbl_kizs = LabelFactory.create_label(
            self, "КИЗы: 0",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.lbl_quantity = LabelFactory.create_label(
            self, "Количество: 0",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.lbl_sum = LabelFactory.create_label(
            self, "Сумма: 0.00",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.lbl_errors = LabelFactory.create_label(
            self, "Ошибок: 0",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )

        vat_label = LabelFactory.create_label(
            self, "НДС:",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        self.combo_vat = InputWidgetFactory.create_combo_box(
            self,
            items=list(self.VAT_ITEMS),
            current_index=self._vat_index(self._vat_rate),
            bg_color=self._element_bg,
            border_radius=3,
            padding="3px",
            fixed_size=(140, 28),
        )
        self.combo_vat.currentIndexChanged.connect(self._on_vat_changed)

        vat_row = LayoutFactory.create_row(
            self,
            vat_label,
            self.combo_vat,
            element_alignment=Qt.AlignVCenter,
            spacing=6,
        )

        col_positions = WindowBlockFactory.create_field_stack(
            self,
            [self.lbl_positions, self.lbl_names],
            spacing=2,
        )
        col_quantity = WindowBlockFactory.create_field_stack(
            self,
            [self.lbl_quantity, self.lbl_kizs],
            spacing=2,
        )
        col_sum = WindowBlockFactory.create_field_stack(
            self,
            [self.lbl_sum, vat_row],
            spacing=2,
        )
        col_errors = WindowBlockFactory.create_field_stack(
            self,
            [self.lbl_errors],
            spacing=2,
        )

        summary_row = LayoutFactory.create_row(
            self,
            col_positions,
            col_quantity,
            col_sum,
            col_errors,
            spacing=12,
            stretches={1: 1, 2: 1, 3: 1},
            element_alignment=Qt.AlignTop,
        )
        layout.addWidget(summary_row)

        self.restore_from_state()

    # ---------- Восстановление ----------

    def restore_from_state(self, state: dict = None) -> None:
        """Перестраивает таблицу по state, если результат не пустой.

        Вход:
            state — dict состояния или None. Если передан,
                    заменяет self.state.
        """
        if state is not None:
            self.state = state

        result = self.state.get("result")
        if result is None or not result.items:
            return

        self._result = result

        source_file = (
                getattr(result, "source_file", "")
                or self.state.get("file_path", "")
        )
        if source_file:
            self.file_path = source_file
            self.state["file_path"] = source_file
            self.file_label.setText(Path(source_file).name)

        self._load_result(result)
        self.btn_start.setEnabled(bool(self.file_path))
        self.btn_done.setEnabled(True)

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
        self.state["file_path"] = self.file_path
        self.file_label.setText(Path(file_path).name)
        self.btn_start.setEnabled(True)

    def _on_start_clicked(self) -> None:
        """Запускает сервис обработки файла."""
        if not self.file_path:
            self._step("Файл не выбран")
            return

        existing_result = self.state.get("result")
        append_mode = False
        if existing_result is not None:
            choice = MessageDialog.choice(
                self,
                "В состоянии уже есть результат обработки. "
                "Что сделать с новым файлом?",
                [
                    ("Дополнить", self.RESULT_APPEND),
                    ("Заменить", self.RESULT_REPLACE),
                    ("Отменить", self.RESULT_CANCEL),
                ],
                bg_color=self.bg_color,
                title_text="Обработка файла",
            )
            if choice == self.RESULT_CANCEL:
                return
            if choice == self.RESULT_APPEND:
                append_mode = True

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
                logger=self.logger,
            )
        except (ValueError, ArithmeticError) as error:
            if self.logger is not None:
                self.logger.critical(
                    f"Ошибка обработки: {error}",
                    can_influence=True,
                )
            self.btn_start.setEnabled(True)
            self.btn_done.setEnabled(self._result is not None)
            return
        except Exception as error:
            if self.logger is not None:
                self.logger.critical(
                    f"Неожиданная ошибка обработки: {error}",
                    can_influence=False,
                )
            self.btn_start.setEnabled(True)
            self.btn_done.setEnabled(self._result is not None)
            return

        if append_mode and existing_result is not None:
            result = self._merge_results(existing_result, result)

        self._result = result
        self.state["file_path"] = self.file_path
        self.state["result"] = result
        self._load_result(result)
        self._info_block(self._build_result_info(result))
        self.btn_start.setEnabled(True)
        self.btn_done.setEnabled(True)

    # ---------- Таблица ----------

    def _on_add_row_clicked(self) -> None:
        """Добавляет пустую позицию."""
        self._add_row()
        self._update_summary()

    def _add_row(self, item=None) -> None:
        """Создаёт строку таблицы.

        Вход:
            item — FileProcessItem или None для новой строки.
        """
        row_key = self._next_row_id
        self._next_row_id += 1

        article = item.article if item is not None else ""
        name = item.name if item is not None else ""
        price = item.price if item is not None else Decimal("0")
        quantity = item.quantity if item is not None else Decimal("1")
        kizs = list(item.kizs) if item is not None else []

        article_edit = InputWidgetFactory.create_default_line_edit(
            self,
            text=article,
            placeholder="Артикул",
        )
        name_edit = InputWidgetFactory.create_default_line_edit(
            self,
            text=name,
            placeholder="Наименование",
        )
        price_edit = InputWidgetFactory.create_default_line_edit(
            self,
            text=(
                self._format_quantity(price)
                if price and price > 0 else ""
            ),
            placeholder="Цена",
        )
        quantity_text = (
            str(len(kizs)) if kizs
            else self._format_quantity(quantity)
        )
        quantity_edit = InputWidgetFactory.create_default_line_edit(
            self,
            text=quantity_text,
            placeholder="Количество",
        )

        kiz_button = ButtonFactory.create_button(
            self,
            f"КИЗы ({len(kizs)})",
            self._element_bg,
            padding="4px 8px",
        )
        dynamic_container = LayoutFactory.create_row(
            self,
            quantity_edit,
            kiz_button,
            element_stretches={0: 1},
            spacing=4,
        )

        row = FileProcessRow(
            self,
            row_key,
            article_edit,
            name_edit,
            price_edit,
            quantity_edit,
            kiz_button,
            dynamic_container,
            gtin=item.gtin if item is not None else "",
            kizs=kizs,
        )
        self._rows[row_key] = row
        self.table.add_row(
            {
                "article_widget": article_edit,
                "name_widget": name_edit,
                "price_widget": price_edit,
                "dynamic_widget": dynamic_container,
            },
            row_key=row_key,
        )

    def _on_table_row_removed(self, row_key) -> None:
        """Обновляет сводку после удаления строки таблицей."""
        self._update_summary()

    def _on_table_row_restored(self, row_key) -> None:
        """Обновляет сводку после возврата строки таблицей."""
        self._update_summary()

    def _open_kiz_dialog(self, row) -> None:
        """Открывает KIZ-диалог для строки."""
        dialog = UpdXmlKizDialog(
            self,
            kizs=row.kizs,
            log_manager_v2=self.log_manager_v2,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        row.set_kizs(dialog.get_result())
        self._update_summary()

    def _on_row_changed(self) -> None:
        """Обновляет сводку после изменения строки."""
        self._update_summary()

    def _on_vat_changed(self, index: int) -> None:
        """Применяет общую ставку НДС."""
        self._vat_rate = self._vat_from_index(index)
        self._update_summary()

    # ---------- Сводка ----------

    def _collect_items(self) -> list:
        """Собирает FileProcessItem из всех строк."""
        items = []
        for row_key in self.table.row_keys():
            row = self._rows.get(row_key)
            if row is not None:
                items.append(row.collect_item(self._vat_rate))
        return items

    def _update_summary(self) -> None:
        """Пересчитывает и обновляет сводку."""
        items = self._collect_items()
        summary = UpdXmlFileUtils.build_summary(items)
        self.lbl_positions.setText(
            f"Позиции: {summary['positions']}"
        )
        self.lbl_names.setText(
            f"Наименования: {summary['unique_names']}"
        )
        self.lbl_kizs.setText(
            f"КИЗы: {summary['kizs']}"
        )
        self.lbl_quantity.setText(
            f"Количество: {self._format_quantity(summary['quantity'])}"
        )
        self.lbl_sum.setText(
            f"Сумма: {summary['sum']:.2f}"
        )
        self.lbl_errors.setText(
            f"Ошибок: {len(summary['errors'])}"
        )

    # ---------- Готово ----------

    def _on_done_clicked(self) -> None:
        """Проверяет ошибки и закрывает окно."""
        items = self._collect_items()
        errors = UpdXmlFileUtils.collect_item_errors(items)
        if errors:
            NotificationDialog.notify(
                self,
                "Исправьте ошибки:\n" + "\n".join(errors),
                bg_color=self.bg_color,
                title_text="Ошибки",
            )
            return
        self.accept()

    def _collect_result(self):
        """Возвращает FileProcessResult с применённым fallback цены."""
        items = self._collect_items()
        for item in items:
            if item.price == Decimal("0"):
                item.price = Decimal(PriceFallback.resolve(None))

        base = self._result
        result = UpdXmlFileUtils.build_result(
            items=items,
            vat_rate=self._vat_rate,
            source_file=self.file_path,
        )
        if base is not None:
            result.sheet_name = base.sheet_name
            result.header_row = base.header_row
            result.fields_count = base.fields_count
            result.unknown_headers_count = base.unknown_headers_count
        self.state["file_path"] = self.file_path
        self.state["result"] = result
        return result

    def _load_result(self, result) -> None:
        """Загружает результат в таблицу."""
        self.table.clear_rows()
        self._rows.clear()
        self._next_row_id = 0
        for item in result.items:
            self._add_row(item)

        self._vat_rate = result.vat_rate
        self.combo_vat.blockSignals(True)
        self.combo_vat.setCurrentIndex(
            self._vat_index(self._vat_rate)
        )
        self.combo_vat.blockSignals(False)
        self._update_summary()

    # ---------- Слияние ----------

    @classmethod
    def _merge_results(cls, existing, new):
        """Дополняет существующий результат новыми позициями.

        Вход:
            existing — FileProcessResult.
            new — FileProcessResult.

        Выход:
            Объединённый FileProcessResult.
        """
        items = list(existing.items)
        index = {}
        for item in items:
            key = cls._item_key(item)
            if key:
                index[key] = item

        for item in new.items:
            key = cls._item_key(item)
            if key and key in index:
                target = index[key]
                target.name = item.name
                target.article = item.article
                target.gtin = item.gtin
                target.kizs = list(item.kizs)
                target.quantity = item.quantity
                target.price = item.price
                target.vat_rate = item.vat_rate
                target.article_source = item.article_source
            else:
                items.append(item)
                if key:
                    index[key] = item

        merged = UpdXmlFileUtils.build_result(
            items=items,
            vat_rate=new.vat_rate,
            source_file=new.source_file,
        )
        merged.sheet_name = new.sheet_name
        merged.header_row = new.header_row
        merged.fields_count = new.fields_count
        merged.unknown_headers_count = new.unknown_headers_count
        return merged

    @staticmethod
    def _item_key(item) -> str:
        """Ключ merge: артикул, иначе наименование."""
        article = str(item.article or "").strip()
        if article:
            return f"article:{TextUtils.normalize(article)}"
        name = str(item.name or "").strip()
        if name:
            return f"name:{TextUtils.normalize(name)}"
        return ""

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
            f"  Неизвестных заголовков:  {result.unknown_headers_count}\n"
            f"  НДС:          {self._vat_text(result.vat_rate)}\n"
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

    # ---------- Тексты ----------

    @staticmethod
    def _vat_text(vat_rate) -> str:
        """Возвращает текст ставки НДС."""
        if vat_rate is None:
            return "Без НДС"
        return f"{vat_rate}%"

    @classmethod
    def _vat_index(cls, vat_rate) -> int:
        """Индекс ставки в dropdown."""
        try:
            return cls.VAT_RATES.index(vat_rate)
        except ValueError:
            return 0

    @classmethod
    def _vat_from_index(cls, index: int):
        """Ставка по индексу dropdown."""
        if 0 <= index < len(cls.VAT_RATES):
            return cls.VAT_RATES[index]
        return None

    @staticmethod
    def _format_quantity(value) -> str:
        """Форматирует количество без лишних нулей."""
        if value is None:
            return "0"
        text = f"{value:.3f}".rstrip("0").rstrip(".")
        return text or "0"
