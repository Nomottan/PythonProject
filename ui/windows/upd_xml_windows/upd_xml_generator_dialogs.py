"""
Финальное окно генерации УПД и окно исправления.

Содержит:
    UpdCorrectionResult — ручной номер документа и номер исправления.
    UpdGenerationResult — параметры финальной генерации УПД.
    UpdXmlCorrectionDialog — окно исправления.
    UpdXmlGenerationDialog — финальные настройки УПД.

Роль в программе:
    Открывается из UpdXMLWindow по кнопке «Сгенерировать УПД».
    Возвращает параметры, по которым сервис собирает DocumentHeader
    и вызывает UpdXmlPipeline.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog

from models.document_models import BasisData
from models.dop_sv_fhzh1_codes import DopSvFhzh1Codes
from ui.base.base_edit_dialog import BaseEditDialog
from ui.factories.factories import (
    ButtonFactory,
    CheckBoxFactory,
    DroplistFactory,
    InputWidgetFactory,
    LabelFactory,
    LayoutFactory,
    LayoutEdge,
)
from ui.styles import ColorCalculator, WindowStyle
from utils.datetime_utils import DateTimeUtils
from utils.documents.upd_xml_builder import UpdXmlBuilder

@dataclass
class UpdCorrectionResult:
    """Ручной номер документа и номер исправления.

    Поля:
        number — полный номер документа.
        correction_number — номер исправления.
    """

    number: str = ""
    correction_number: str = ""

@dataclass
class UpdGenerationResult:
    """Параметры финальной генерации УПД.

    Поля:
        function — СЧФ, СЧФДОП или ДОП.
        number — номер документа.
        date — дата документа в формате ДД.ММ.ГГГГ.
        naim_dok_opr — НаимДокОпр. Для СЧФ пусто.
        dop_sv_fhzh1_code — код СпОбстФДОП. Пусто — блок не пишется.
        proof_name — наименование документа об отгрузке.
        proof_number — номер документа об отгрузке.
        proof_date — дата документа об отгрузке.
        basis — документ основания для ОснПер или None.
        require_seller_gln — требовать GLN у продавца.
        is_correction — True, если это исправление.
        correction_number — номер исправления, если is_correction.
    """

    function: str = "СЧФ"
    number: str = ""
    date: str = ""
    naim_dok_opr: str = ""
    dop_sv_fhzh1_code: str = ""
    proof_name: str = ""
    proof_number: str = ""
    proof_date: str = ""
    basis: Optional[BasisData] = None
    require_seller_gln: bool = False
    is_correction: bool = False
    correction_number: str = ""

class UpdXmlCorrectionDialog(BaseEditDialog):
    """Окно ручного номера документа и номера исправления.

    Роль:
        Пользователь вводит полный номер документа и номер
        исправления. Дата исправления берётся из основного окна
        и показывается только для чтения.
    """

    LOGGER_SOURCE = "UpdXmlCorrectionDialog.upd_xml_generation_dialog"
    LOGGER_DOMAIN = "upd_xml"

    DEFAULT_WIDTH = 460
    DEFAULT_HEIGHT = 260
    FIELD_LABEL_WIDTH = 170

    def __init__(self, parent=None, log_manager_v2=None,
                 initial_number: str = "",
                 initial_correction_number: str = "",
                 document_date: str = ""):
        """Конструктор.

        Вход:
            parent — родительское окно.
            log_manager_v2 — LogManagerV2 или None.
            initial_number — полный номер документа.
            initial_correction_number — номер исправления.
            document_date — дата документа из основного окна.
        """
        self._initial_number = initial_number
        self._initial_correction_number = initial_correction_number
        self._document_date = document_date

        parent_bg = WindowStyle.resolve_parent_bg(parent, (40, 50, 60))
        self.bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r + 20,
            g_fn=lambda g: g - 10,
            b_fn=lambda b: b + 10,
            alpha=0.95,
        )

        super().__init__(
            parent=parent,
            title="Исправление УПД",
            bg_color=self.bg_color,
            close_button=True,
            ok_cancel=False,
            draggable=True,
            close_on_click_outside=False,
            modal=True,
            center=True,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            log_manager_v2=log_manager_v2,
        )

        if self.logger:
            self.logger.debug("UpdXmlCorrectionDialog: старт")

    def _build_content(self, layout) -> None:
        """Строит поля исправления."""
        layout.addWidget(LabelFactory.create_header_label(
            self, "Исправление",
        ))

        field_labels = LabelFactory.create_labels_from_config(
            self,
            defaults={
                "bg_color": (0, 0, 0, 0),
                "alignment": Qt.AlignRight | Qt.AlignVCenter,
                "word_wrap": True,
                "fixed_width": self.FIELD_LABEL_WIDTH,
            },
            configs=[
                {"attr": "lbl_number", "text": "Полный номер документа"},
                {"attr": "lbl_correction", "text": "Номер исправления"},
                {"attr": "lbl_date", "text": "Дата исправления"},
            ],
        )

        self.number_edit = InputWidgetFactory.create_default_line_edit(
            self, bg_color=self.bg_color,
        )
        self.number_edit.setText(self._initial_number)

        self.correction_edit = (
            InputWidgetFactory.create_default_line_edit(
                self, bg_color=self.bg_color,
            )
        )
        self.correction_edit.setText(self._initial_correction_number)

        date_label = LabelFactory.create_label(
            self,
            self._document_date or "—",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )

        rows = LayoutFactory.create_rows(
            self,
            rows=[
                {
                    "attr": "number_row",
                    "widgets": [
                        field_labels["lbl_number"],
                        self.number_edit,
                    ],
                },
                {
                    "attr": "correction_row",
                    "widgets": [
                        field_labels["lbl_correction"],
                        self.correction_edit,
                    ],
                },
                {
                    "attr": "date_row",
                    "widgets": [
                        field_labels["lbl_date"],
                        date_label,
                    ],
                },
            ],
            defaults={
                "element_stretches": {1: 1},
                "element_alignment": Qt.AlignVCenter,
                "spacing": 6,
            },
            set_attrs=True,
        )

        layout.addWidget(rows["number_row"])
        layout.addWidget(rows["correction_row"])
        layout.addWidget(rows["date_row"])

        btn_save = ButtonFactory.create_button(
            self, "Сохранить", (70, 120, 90, 0.8),
            fixed_size=(200, 30),
        )
        btn_save.clicked.connect(self.accept)
        LayoutFactory.add_centered_widget(layout, btn_save)

    def accept(self) -> None:
        """Проверяет поля и закрывает окно."""
        if not self._validate_fields():
            return
        super().accept()

    def _validate_fields(self) -> bool:
        """Проверяет обязательные поля."""
        number = self.number_edit.text().strip()
        correction_number = self.correction_edit.text().strip()
        InputWidgetFactory.set_error_state(
            self.number_edit, not number,
        )
        InputWidgetFactory.set_error_state(
            self.correction_edit, not correction_number,
        )
        return bool(number and correction_number)

    def _collect_result(self):
        """Собирает UpdCorrectionResult."""
        self._result = UpdCorrectionResult(
            number=self.number_edit.text().strip(),
            correction_number=self.correction_edit.text().strip(),
        )
        return self._result

class UpdXmlGenerationDialog(BaseEditDialog):
    """Финальное окно генерации УПД.

    Роль:
        Выбирает функцию, дату, НаимДокОпр, СпОбстФДОП,
        документ об отгрузке, флаг GLN и режим исправления.
        Возвращает UpdGenerationResult.
    """

    LOGGER_SOURCE = "UpdXmlGenerationDialog.upd_xml_generation_dialog"
    LOGGER_DOMAIN = "upd_xml"

    DEFAULT_WIDTH = 560
    DEFAULT_HEIGHT = 720
    FIELD_LABEL_WIDTH = 220

    STATUS_TO_FUNCTION = {
        1: "СЧФ",
        2: "СЧФДОП",
        3: "ДОП",
    }

    FUNCTION_ITEMS = (
        (
            "1 — СЧФ",
            "СЧФ",
            "СЧФ — счёт-фактура",
        ),
        (
            "2 — СЧФ+УПД",
            "СЧФДОП",
            "СЧФДОП — счёт-фактура и документ о передаче",
        ),
        (
            "3 — УПД",
            "ДОП",
            "ДОП — документ о передаче",
        ),
    )

    NAIM_DOK_OPR_BY_FUNCTION = {
        "СЧФ": "",
        "СЧФДОП": UpdXmlBuilder.NAIM_DOK_OPR_DEFAULT,
        "ДОП": "Универсальный передаточный документ",
    }

    PROOF_NAME_DEFAULT = "Универсальный передаточный документ"

    def __init__(self, parent=None, log_manager_v2=None,
                 initial_number: str = "",
                 initial_status: int = 1,
                 seller_gln: str = "",
                 number_resolver: Optional[Callable[[str], str]] = None,
                 initial_result: Optional[UpdGenerationResult] = None):
        """Конструктор.

        Вход:
            parent — родительское окно.
            log_manager_v2 — LogManagerV2 или None.
            initial_number — автоматически сгенерированный номер.
            initial_status — статус из AdditionalResult.
            seller_gln — GLN продавца или пустая строка.
            initial_result — предыдущий результат окна.
        """
        self._auto_number = initial_number
        self._initial_result = initial_result
        self._seller_gln = (seller_gln or "").strip()
        self._number_resolver = number_resolver

        if initial_result is not None:
            self._function = (
                initial_result.function
                or self.STATUS_TO_FUNCTION.get(initial_status, "СЧФ")
            )
            self._initial_number = initial_result.number
            self._initial_date = (
                initial_result.date
                or datetime.now().strftime("%d.%m.%Y")
            )
            self._initial_naim = (
                initial_result.naim_dok_opr
                or self.NAIM_DOK_OPR_BY_FUNCTION.get(
                    self._function, "",
                )
            )
            self._initial_dop = initial_result.dop_sv_fhzh1_code
            self._initial_proof_name = (
                initial_result.proof_name
                or self.PROOF_NAME_DEFAULT
            )
            self._initial_proof_date = (
                    initial_result.proof_date
                    or initial_result.date
                    or datetime.now().strftime("%d.%m.%Y")
            )
            self._initial_proof_number = (
                    initial_result.proof_number
                    or initial_result.number
            )
            self._initial_proof_doc = BasisData(
                name=self._initial_proof_name,
                number=self._initial_proof_number,
                date=self._initial_proof_date,
            )
            self._initial_basis_doc = initial_result.basis
            self._correction_number = (
                initial_result.correction_number
                if initial_result.is_correction else ""
            )
        else:
            self._function = self.STATUS_TO_FUNCTION.get(
                initial_status, "СЧФ",
            )
            self._initial_number = initial_number
            self._initial_date = datetime.now().strftime("%d.%m.%Y")
            self._initial_naim = self.NAIM_DOK_OPR_BY_FUNCTION.get(
                self._function, "",
            )
            self._initial_dop = ""
            self._initial_proof_name = self.PROOF_NAME_DEFAULT
            self._initial_proof_number = initial_number
            self._initial_proof_date = self._initial_date

            self._initial_proof_doc = BasisData(
                name=self._initial_proof_name,
                number=self._initial_proof_number,
                date=self._initial_proof_date,
            )
            self._initial_basis_doc = None
            self._correction_number = ""

        self._basis_customized = initial_result is not None
        self._proof_doc = self._initial_proof_doc
        self._basis_doc = self._initial_basis_doc

        parent_bg = WindowStyle.resolve_parent_bg(parent, (40, 50, 60))
        self.bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r + 25,
            g_fn=lambda g: g - 10,
            b_fn=lambda b: b + 15,
            alpha=0.95,
        )

        super().__init__(
            parent=parent,
            title="Генерация УПД",
            bg_color=self.bg_color,
            close_button=True,
            ok_cancel=False,
            draggable=True,
            close_on_click_outside=False,
            modal=True,
            center=True,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            log_manager_v2=log_manager_v2,
        )

        if self.logger:
            self.logger.debug(
                f"UpdXmlGenerationDialog: старт, "
                f"function={self._function}, "
                f"number={self._initial_number}"
            )

    def _build_content(self, layout) -> None:
        """Строит финальные настройки УПД."""
        field_labels = LabelFactory.create_labels_from_config(
            self,
            defaults={
                "bg_color": (0, 0, 0, 0),
                "alignment": Qt.AlignRight | Qt.AlignVCenter,
                "word_wrap": True,
                "fixed_width": self.FIELD_LABEL_WIDTH,
            },
            configs=[
                {"attr": "lbl_function", "text": "Функция УПД"},
                {"attr": "lbl_number", "text": "Номер документа"},
                {"attr": "lbl_date", "text": "Дата документа"},
                {"attr": "lbl_naim", "text": "Наименование документа"},
                {"attr": "lbl_dop", "text": "СпОбстФДОП"},
                {"attr": "lbl_proof", "text": "Документ об отгрузке"},
                {"attr": "lbl_basis", "text": "Документ основания"},
                {"attr": "lbl_gln", "text": "Требовать GLN"},
                {"attr": "lbl_correction", "text": "Исправление"},
            ],
        )

        layout.addWidget(LabelFactory.create_header_label(
            self, "Финальные настройки УПД",
        ))

        self.function_dropdown = DroplistFactory.create_dropdown(
            self,
            config={
                "settings": {
                    "auto_select_first": False,
                    "editable": False,
                    "max_length": 260,
                    "clamp_to": "window",
                },
            },
        )
        for label, value, tooltip in self.FUNCTION_ITEMS:
            self.function_dropdown.add_item({
                "label": label,
                "data": value,
                "tooltip": tooltip,
            })

        self.number_edit = InputWidgetFactory.create_default_line_edit(
            self, bg_color=self.bg_color,
        )
        self.number_edit.setReadOnly(True)
        self.number_edit.setText(self._initial_number)

        self.date_edit = InputWidgetFactory.create_default_line_edit(
            self,
            bg_color=self.bg_color,
            placeholder="ДД.ММ.ГГГГ",
            max_length=10,
        )
        self.date_edit.setText(self._initial_date)

        self.naim_edit = InputWidgetFactory.create_default_line_edit(
            self,
            bg_color=self.bg_color,
            max_length=250,
        )
        self.naim_edit.setText(self._initial_naim)

        self.dop_dropdown = DroplistFactory.create_dropdown(
            self,
            config={
                "settings": {
                    "auto_select_first": True,
                    "editable": False,
                    "max_length": 260,
                    "clamp_to": "window",
                },
            },
        )
        self._fill_dop_dropdown()
        self.dop_dropdown.set_current_data(self._initial_dop)

        self.proof_checkbox = CheckBoxFactory.create_checkbox(
            self,
            "",
            checked=False,
            bg_color=self.bg_color,
        )
        self.proof_btn = ButtonFactory.create_button(
            self, "Документ об отгрузке", (80, 90, 120, 0.8),
            fixed_size=(220, 30),
        )
        self.proof_btn.setVisible(self.proof_checkbox.isChecked())

        self.basis_checkbox = CheckBoxFactory.create_checkbox(
            self,
            "",
            checked=self._basis_doc is not None,
            bg_color=self.bg_color,
        )
        self.basis_btn = ButtonFactory.create_button(
            self, "Документ основания", (80, 90, 120, 0.8),
            fixed_size=(220, 30),
        )
        self.basis_btn.setVisible(self.basis_checkbox.isChecked())

        self.gln_checkbox = CheckBoxFactory.create_checkbox(
            self,
            "",
            checked=True,
            bg_color=self.bg_color,
        )

        self.correction_checkbox = CheckBoxFactory.create_checkbox(
            self,
            "",
            checked=bool(self._correction_number),
            bg_color=self.bg_color,
        )
        self.correction_btn = ButtonFactory.create_button(
            self, "Исправление", (80, 90, 120, 0.8),
            fixed_size=(200, 30),
        )
        self.correction_btn.setVisible(
            self.correction_checkbox.isChecked()
        )

        all_rows = LayoutFactory.create_rows(
            self,
            rows=[
                {
                    "attr": "function_row",
                    "widgets": [
                        field_labels["lbl_function"],
                        self.function_dropdown,
                    ],
                    "element_stretches": {1: 1},
                    "spacing": 6,
                },
                {
                    "attr": "number_row",
                    "widgets": [
                        field_labels["lbl_number"],
                        self.number_edit,
                    ],
                    "element_stretches": {1: 1},
                    "spacing": 6,
                },
                {
                    "attr": "date_row",
                    "widgets": [
                        field_labels["lbl_date"],
                        self.date_edit,
                    ],
                    "element_stretches": {1: 1},
                    "spacing": 6,
                },
                {
                    "attr": "naim_row",
                    "widgets": [
                        field_labels["lbl_naim"],
                        self.naim_edit,
                    ],
                    "element_stretches": {1: 1},
                    "spacing": 6,
                },
                {
                    "attr": "dop_row",
                    "widgets": [
                        field_labels["lbl_dop"],
                        self.dop_dropdown,
                    ],
                    "element_stretches": {1: 1},
                    "spacing": 6,
                },
                {
                    "attr": "proof_row",
                    "widgets": [
                        field_labels["lbl_proof"],
                        self.proof_checkbox,
                        self.proof_btn,
                    ],
                    "stretches": {2: 2},
                    "spacing": 6,
                },
                {
                    "attr": "basis_row",
                    "widgets": [
                        field_labels["lbl_basis"],
                        self.basis_checkbox,
                        self.basis_btn,
                    ],
                    "stretches": {2: 2},
                    "spacing": 6,
                },
                {
                    "attr": "gln_row",
                    "widgets": [
                        field_labels["lbl_gln"],
                        self.gln_checkbox,
                    ],
                    "spacing": 6,
                },
                {
                    "attr": "correction_row",
                    "widgets": [
                        field_labels["lbl_correction"],
                        self.correction_checkbox,
                        self.correction_btn,
                    ],
                    "stretches": {2: 2},
                    "spacing": 6,
                },
            ],
            defaults={
                "element_alignment": Qt.AlignVCenter,
            },
            set_attrs=True,
        )

        layout.addWidget(all_rows["function_row"])
        layout.addWidget(all_rows["number_row"])
        layout.addWidget(all_rows["date_row"])
        layout.addWidget(all_rows["naim_row"])
        layout.addWidget(all_rows["dop_row"])

        self.gln_row.setVisible(bool(self._seller_gln))
        layout.addWidget(all_rows["proof_row"])
        layout.addWidget(all_rows["basis_row"])
        layout.addWidget(all_rows["gln_row"])
        layout.addWidget(all_rows["correction_row"])

        self.error_label = LabelFactory.create_label(
            self, "",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )
        layout.addWidget(self.error_label)

        self.generate_btn = ButtonFactory.create_button(
            self, "Сгенерировать УПД", (70, 120, 90, 0.8),
            fixed_size=(240, 32),
        )
        LayoutFactory.add_centered_widget(layout, self.generate_btn)

        self.function_dropdown.selection_changed.connect(
            self._on_function_changed,
        )
        self.date_edit.editingFinished.connect(
            self._on_date_editing_finished,
        )
        self.dop_dropdown.selection_changed.connect(
            self._on_dop_changed,
        )
        self.proof_checkbox.toggled.connect(
            self._on_proof_toggled,
        )
        self.proof_btn.clicked.connect(
            self._on_proof_button_clicked,
        )
        self.basis_checkbox.toggled.connect(
            self._on_basis_toggled,
        )
        self.basis_btn.clicked.connect(
            self._on_basis_button_clicked,
        )
        self.correction_checkbox.toggled.connect(
            self._on_correction_toggled,
        )
        self.correction_btn.clicked.connect(
            self._on_correction_button_clicked,
        )
        self.generate_btn.clicked.connect(self.accept)

        self.function_dropdown.set_current_data(self._function)
        self._update_auto_number(self._function)
        self._apply_function_state(
            self._function, reset_naim=False,
        )
        self._on_dop_changed(self.dop_dropdown.current_data())

        if not self._validate_fields() and self.logger:
            self.logger.debug(
                "UpdXmlGenerationDialog: дефолтные параметры "
                f"не прошли проверку: {self.error_label.text()!r}"
            )

    def _fill_dop_dropdown(self) -> None:
        """Заполняет dropdown кодов СпОбстФДОП."""
        self.dop_dropdown.add_item({
            "label": "Не создавать",
            "data": "",
        })
        for code in DopSvFhzh1Codes.get_all():
            self.dop_dropdown.add_item({
                "label": code.label,
                "data": code.code,
            })

    def _on_proof_toggled(self, checked: bool) -> None:
        """Показывает кнопку документа об отгрузке."""
        self.proof_btn.setVisible(checked)

    def _on_basis_toggled(self, checked: bool) -> None:
        """Показывает кнопку документа основания."""
        self.basis_btn.setVisible(checked)

    def _on_proof_button_clicked(self) -> None:
        """Открывает окно ДокПодтвОтгрНом."""
        dialog = UpdXmlDocumentDialog(
            self,
            log_manager_v2=self.log_manager_v2,
            title="Документ об отгрузке",
            initial=self._proof_doc,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        result = dialog.get_result()
        if not isinstance(result, BasisData):
            return
        self._proof_doc = result
        self.proof_checkbox.setChecked(True)

    def _on_basis_button_clicked(self) -> None:
        """Открывает окно ОснПер."""
        dialog = UpdXmlDocumentDialog(
            self,
            log_manager_v2=self.log_manager_v2,
            title="Документ основания",
            initial=self._basis_doc,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        result = dialog.get_result()
        if not isinstance(result, BasisData):
            return
        self._basis_doc = result
        self.basis_checkbox.setChecked(True)
        self._basis_customized = True

    def _on_function_changed(self, function) -> None:
        """Реакция на смену функции УПД."""
        value = function or "СЧФ"
        self._update_auto_number(value)
        self._apply_function_state(value, reset_naim=True)

    def _apply_function_state(self, function: str,
                              reset_naim: bool) -> None:
        """Показывает и скрывает блоки по функции."""
        is_invoice = function == "СЧФ"

        self.naim_row.setVisible(not is_invoice)
        self.dop_row.setVisible(not is_invoice)
        self.proof_row.setVisible(True)
        self.basis_row.setVisible(not is_invoice)

        if reset_naim:
            self.naim_edit.setText(
                self.NAIM_DOK_OPR_BY_FUNCTION.get(function, "")
            )

        if is_invoice:
            self.dop_dropdown.set_current_data("")
            return

        if self._proof_doc is None:
            self._proof_doc = BasisData(
                name=self.PROOF_NAME_DEFAULT,
                number=self.number_edit.text().strip(),
                date=self.date_edit.text().strip(),
            )
        else:
            if not self._proof_doc.name:
                self._proof_doc.name = self.PROOF_NAME_DEFAULT
            if not self._proof_doc.number:
                self._proof_doc.number = self.number_edit.text().strip()
            if not self._proof_doc.date:
                self._proof_doc.date = self.date_edit.text().strip()

    def _update_auto_number(self, function: str) -> None:
        """Пересчитывает автоматический номер под функцию."""
        if self._number_resolver is None:
            return

        try:
            number = self._number_resolver(function)
        except Exception as error:
            if self.logger:
                self.logger.critical(
                    f"Не удалось получить номер УПД: {error}",
                    can_influence=False,
                )
            self.error_label.setText(
                f"Не удалось получить номер УПД: {error}"
            )
            return

        self._auto_number = number
        if not self.correction_checkbox.isChecked():
            self.number_edit.setText(number)

        if (
                self._basis_doc is not None
                and not self._basis_customized
        ):
            self._basis_doc.number = number
            self._basis_doc.date = self.date_edit.text().strip()

    def _on_date_editing_finished(self) -> None:
        """Нормализует дату документа."""
        formatted = DateTimeUtils.parse_date_text(
            self.date_edit.text()
        )
        if (
                self._basis_doc is not None
                and not self._basis_customized
        ):
            self._basis_doc.date = formatted

    def _on_dop_changed(self, code) -> None:
        """Обновляет tooltip выпадающего списка СпОбстФДОП."""
        item = DopSvFhzh1Codes.get_by_code(code or "")
        if item is None:
            self.dop_dropdown.setToolTip(
                "Блок ДопСвФХЖ1 не создаётся"
            )
            return
        self.dop_dropdown.setToolTip(item.tooltip)

    def _on_correction_toggled(self, checked: bool) -> None:
        """Показывает кнопку исправления и сбрасывает номер."""
        self.correction_btn.setVisible(checked)
        if not checked:
            self._correction_number = ""
            self.number_edit.setText(self._auto_number)

    def _on_correction_button_clicked(self) -> None:
        """Открывает окно исправления."""
        dialog = UpdXmlCorrectionDialog(
            self,
            log_manager_v2=self.log_manager_v2,
            initial_number=self.number_edit.text().strip(),
            initial_correction_number=self._correction_number,
            document_date=self.date_edit.text().strip(),
        )
        if dialog.exec() != QDialog.Accepted:
            return

        result = dialog.get_result()
        if not isinstance(result, UpdCorrectionResult):
            return

        self._correction_number = result.correction_number
        self.number_edit.setText(result.number)
        self.correction_checkbox.setChecked(True)
        self.correction_btn.setVisible(True)
        if self.logger:
            self.logger.debug(
                f"Исправление: number={result.number}, "
                f"correction={result.correction_number}"
            )

    def accept(self) -> None:
        """Нормализует дату, проверяет поля и закрывает окно."""
        self._on_date_editing_finished()

        if not self._validate_fields():
            return

        super().accept()

    def _validate_fields(self) -> bool:
        """Проверяет финальные параметры."""
        function = self.function_dropdown.current_data() or "СЧФ"
        number = self.number_edit.text().strip()
        date_text = DateTimeUtils.parse_date_text(
            self.date_edit.text()
        )

        errors = []
        if not number:
            errors.append("Не указан номер документа")
        if not date_text:
            errors.append(
                "Дата документа не в формате ДД.ММ.ГГГГ"
            )

        if function in ("СЧФДОП", "ДОП"):
            if not self.naim_edit.text().strip():
                errors.append(
                    "Не указано наименование документа"
                )
            if self.basis_checkbox.isChecked():
                if self._basis_doc is None or not self._basis_doc.name.strip():
                    errors.append(
                        "Не указано наименование документа основания"
                    )
                elif not self._basis_doc.number.strip():
                    errors.append(
                        "Не указан номер документа основания"
                    )
                elif not DateTimeUtils.parse_date_text(
                        self._basis_doc.date):
                    errors.append(
                        "Дата документа основания не в формате "
                        "ДД.ММ.ГГГГ"
                    )

        if self.proof_checkbox.isChecked():
            if self._proof_doc is None or not self._proof_doc.name.strip():
                errors.append(
                    "Не указано наименование документа об отгрузке"
                )
            elif not self._proof_doc.number.strip():
                errors.append(
                    "Не указан номер документа об отгрузке"
                )
            elif not DateTimeUtils.parse_date_text(
                    self._proof_doc.date):
                errors.append(
                    "Дата документа об отгрузке не в формате "
                    "ДД.ММ.ГГГГ"
                )
        if (
                self.correction_checkbox.isChecked()
                and not self._correction_number
        ):
            errors.append("Не указан номер исправления")

        if errors:
            self.error_label.setText("\n".join(errors))
            return False

        self.error_label.setText("")
        return True

    def _collect_result(self):
        """Собирает UpdGenerationResult."""
        function = self.function_dropdown.current_data() or "СЧФ"
        is_invoice = function == "СЧФ"

        proof_name = ""
        proof_number = ""
        proof_date = ""
        if (
                self.proof_checkbox.isChecked()
                and self._proof_doc is not None
        ):
            proof_name = self._proof_doc.name.strip()
            proof_number = self._proof_doc.number.strip()
            proof_date = DateTimeUtils.parse_date_text(
                self._proof_doc.date
            )
        else:
            proof_name = self.PROOF_NAME_DEFAULT
            proof_number = self.number_edit.text().strip()
            proof_date = DateTimeUtils.parse_date_text(
                self.date_edit.text()
            )

        basis = None
        if (
                not is_invoice
                and self.basis_checkbox.isChecked()
                and self._basis_doc is not None
        ):
            basis = BasisData(
                name=self._basis_doc.name.strip(),
                number=self._basis_doc.number.strip(),
                date=DateTimeUtils.parse_date_text(
                    self._basis_doc.date
                ),
            )

        self._result = UpdGenerationResult(
            function=function,
            number=self.number_edit.text().strip(),
            date=DateTimeUtils.parse_date_text(
                self.date_edit.text()
            ),
            naim_dok_opr=(
                "" if is_invoice
                else self.naim_edit.text().strip()
            ),
            dop_sv_fhzh1_code=(
                "" if is_invoice
                else (self.dop_dropdown.current_data() or "")
            ),
            proof_name=proof_name,
            proof_number=proof_number,
            proof_date=proof_date,
            basis=basis,
            require_seller_gln=(
                self.gln_checkbox.isVisible()
                and self.gln_checkbox.isChecked()
            ),
            is_correction=self.correction_checkbox.isChecked(),
            correction_number=(
                self._correction_number
                if self.correction_checkbox.isChecked() else ""
            ),
        )
        return self._result

class UpdXmlDocumentDialog(BaseEditDialog):
    """Универсальное окно реквизитов документа.

    Роль:
        Возвращает BasisData с наименованием, номером и датой.
        Используется для ДокПодтвОтгрНом и ОснПер.
    """

    LOGGER_SOURCE = "UpdXmlDocumentDialog.upd_xml_generation_dialog"
    LOGGER_DOMAIN = "upd_xml"

    DEFAULT_WIDTH = 460
    DEFAULT_HEIGHT = 260
    FIELD_LABEL_WIDTH = 170

    def __init__(self, parent=None, log_manager_v2=None,
                 title: str = "Документ",
                 initial: Optional[BasisData] = None):
        """Конструктор.

        Вход:
            parent — родительское окно.
            log_manager_v2 — LogManagerV2 или None.
            title — заголовок окна.
            initial — начальные реквизиты или None.
        """
        self._initial = initial or BasisData()

        parent_bg = WindowStyle.resolve_parent_bg(parent, (40, 50, 60))
        self.bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r + 20,
            g_fn=lambda g: g - 20,
            b_fn=lambda b: b + 50,
            alpha=0.95,
        )

        super().__init__(
            parent=parent,
            title=title,
            bg_color=self.bg_color,
            close_button=True,
            ok_cancel=False,
            draggable=True,
            close_on_click_outside=False,
            modal=True,
            center=True,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            log_manager_v2=log_manager_v2,
        )

    def _build_content(self, layout) -> None:
        """Строит три поля документа."""
        layout.addWidget(LabelFactory.create_header_label(
            self, self.windowTitle(),
        ))

        field_labels = LabelFactory.create_labels_from_config(
            self,
            defaults={
                "bg_color": (0, 0, 0, 0),
                "alignment": Qt.AlignRight | Qt.AlignVCenter,
                "word_wrap": True,
                "fixed_width": self.FIELD_LABEL_WIDTH,
            },
            configs=[
                {"attr": "lbl_name", "text": "Наименование"},
                {"attr": "lbl_number", "text": "Номер"},
                {"attr": "lbl_date", "text": "Дата"},
            ],
        )

        self.name_edit = InputWidgetFactory.create_default_line_edit(
            self, bg_color=self.bg_color, max_length=250,
        )
        self.name_edit.setText(self._initial.name)

        self.number_edit = InputWidgetFactory.create_default_line_edit(
            self, bg_color=self.bg_color,
        )
        self.number_edit.setText(self._initial.number)

        self.date_edit = InputWidgetFactory.create_default_line_edit(
            self,
            bg_color=self.bg_color,
            placeholder="ДД.ММ.ГГГГ",
            max_length=10,
        )
        self.date_edit.setText(self._initial.date)

        rows = LayoutFactory.create_rows(
            self,
            rows=[
                {
                    "attr": "name_row",
                    "widgets": [
                        field_labels["lbl_name"],
                        self.name_edit,
                    ],
                    "element_stretches": {1: 1},
                    "element_alignment": Qt.AlignVCenter,
                    "spacing": 6,
                },
                {
                    "attr": "number_row",
                    "widgets": [
                        field_labels["lbl_number"],
                        self.number_edit,
                    ],
                    "element_stretches": {1: 1},
                    "element_alignment": Qt.AlignVCenter,
                    "spacing": 6,
                },
                {
                    "attr": "date_row",
                    "widgets": [
                        field_labels["lbl_date"],
                        self.date_edit,
                    ],
                    "element_stretches": {1: 1},
                    "element_alignment": Qt.AlignVCenter,
                    "spacing": 6,
                },
            ],
            set_attrs=True,
        )

        layout.addWidget(rows["name_row"])
        layout.addWidget(rows["number_row"])
        layout.addWidget(rows["date_row"])

        btn_save = ButtonFactory.create_button(
            self, "Сохранить", (70, 120, 90, 0.8),
            fixed_size=(200, 30),
        )
        btn_save.clicked.connect(self.accept)
        LayoutFactory.add_centered_widget(layout, btn_save)

    def accept(self) -> None:
        """Нормализует дату и проверяет поля."""
        formatted = DateTimeUtils.parse_date_text(
            self.date_edit.text()
        )
        if formatted:
            self.date_edit.setText(formatted)

        if not self._validate_fields():
            return
        super().accept()

    def _validate_fields(self) -> bool:
        """Проверяет обязательные поля."""
        name = self.name_edit.text().strip()
        number = self.number_edit.text().strip()
        date_text = DateTimeUtils.parse_date_text(
            self.date_edit.text()
        )
        InputWidgetFactory.set_error_state(
            self.name_edit, not name,
        )
        InputWidgetFactory.set_error_state(
            self.number_edit, not number,
        )
        InputWidgetFactory.set_error_state(
            self.date_edit, not date_text,
        )
        return bool(name and number and date_text)

    def _collect_result(self):
        """Собирает BasisData."""
        self._result = BasisData(
            name=self.name_edit.text().strip(),
            number=self.number_edit.text().strip(),
            date=DateTimeUtils.parse_date_text(
                self.date_edit.text()
            ),
        )
        return self._result