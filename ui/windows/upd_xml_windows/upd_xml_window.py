"""
Сервисное окно «Формирование УПД».

Содержит UpdXMLServiceWindow — пустое стандартное сервисное окно
для будущего формирования XML УПД. Пока только шапка с выбором
рабочей папки и статусом, нижний информационный лог и пустой
центральный бокс через WindowBlockFactory.

Роль в программе:
    Открывается из MainWindow. Наследник BaseServiceWindow:
    path_selector, status_label, status_log, _add_service_page
    и обработка target_dir уже в базовом классе.
"""
from datetime import datetime
from pathlib import Path
from typing import Optional
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog
from ui.base.base_service_window import BaseServiceWindow
from ui.factories.factories import (
    ButtonFactory,
    LabelFactory,
    LayoutFactory,
    WindowBlockFactory,
)
from ui.factories.layout_factory import LayoutEdge
from ui.styles import ColorCalculator, WindowStyle
from ui.windows.upd_xml_windows.upd_xml_dialogs import (
    AdditionalDialog, AdditionalResult,
    AgentsDialog, AgentsResult,
)
from ui.windows.upd_xml_windows.upd_xml_file_processor_window import (
    UpdXmlFileProcessorWindow,
)

from services.upd_xml_services.upd_xml_generation_service import (
    UpdGenerationRequest,
    UpdXmlGenerationService,
)
from ui.windows.upd_xml_windows.upd_xml_generator_dialogs import (
    UpdGenerationResult,
    UpdXmlGenerationDialog,
)
from utils.documents.upd_number_generator import UpdNumberGenerator
from utils.context import TaskContext
from utils.documents.document_adapters import DocumentAdapters
from utils.documents.upd_xml_writer import UpdXmlWriter
from utils.text_utils import TextUtils

class UpdXMLWindow(BaseServiceWindow):
    """Сервисное окно формирования УПД.

    Роль:
        Каркас для будущих настроек УПД: продавец, покупатель,
        файл, НДС, основание. На текущей порции — только
        стандартная шапка и пустой центральный бокс.
    """

    LOGGER_SOURCE = "UpdXMLWindow.upd_xml_window"
    LOGGER_DOMAIN = "upd_xml"
    BG_COLOR = (50, 50, 50)
    PIPELINE_BUTTONS = ()

    def __init__(self, parent=None, log_manager_v2=None):
        """Конструктор.

        Вход:
            parent — MainWindow.
            log_manager_v2 — LogManagerV2 или None.

        Роль:
            Вычисляет цвет от родителя, строит стандартный каркас
            BaseServiceWindow, кладёт path_selector и status_label
            в шапку, status_log — вниз через _add_service_page.
        """
        parent_bg = WindowStyle.resolve_parent_bg(
            parent, (50, 50, 50),
        )
        self.BG_COLOR = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: min(255, int(r * 1.2)),
            g_fn=lambda g: min(255, int(g * 1.1)),
            b_fn=lambda b: max(0, int(b * 0.7)),
        )

        super().__init__(
            parent,
            title="Формирование УПД",
            log_manager_v2=log_manager_v2,
        )
        self._agents_result = None
        self._additional_result = AdditionalResult(
            status=2,
            document_name="УПД",
            currency="RUB",
            vat_rate=None,
        )
        self._file_result = None
        self._file_processing_state = {}
        self._generation_result = None
        self.work_dir = None
        self.log_dir = None
        self.task_logger = None
        self.path_selector.setFixedWidth(370)

        self.desc_label = LabelFactory.create_label(
            self,
            text="",
            bg_color=(0, 0, 0, 0),
            padding="0px",
            border_radius=0,
            word_wrap=True,
        )
        self.btn_agents = ButtonFactory.create_button(
            self, "Агенты", (80, 90, 120, 0.8),
            padding="8px 16px", fixed_size=(150, 32),
        )
        self.btn_additional = ButtonFactory.create_button(
            self, "Дополнительно", (80, 90, 120, 0.8),
            padding="8px 16px", fixed_size=(150, 32),
        )
        self.btn_prepare = ButtonFactory.create_button(
            self, "Подготовить данные", (80, 90, 120, 0.8),
            padding="8px 16px", fixed_size=(200, 32),
        )
        self.btn_generate = ButtonFactory.create_button(
            self, "Сгенерировать УПД", (70, 120, 90, 0.8),
            padding="8px 16px", fixed_size=(200, 32),
        )
        self.lbl_seller_value = self._create_pair_value_label()
        self.pair_seller = self._create_agent_pair(
            "Прд:", self.lbl_seller_value,
        )
        self.lbl_seller_shipping_value = self._create_pair_value_label()
        self.pair_seller_shipping = self._create_agent_pair(
            "Гр.отпр:", self.lbl_seller_shipping_value,
        )
        self.lbl_buyer_value = self._create_pair_value_label()
        self.pair_buyer = self._create_agent_pair(
            "Пок:", self.lbl_buyer_value,
        )
        self.lbl_buyer_shipping_value = self._create_pair_value_label()
        self.pair_buyer_shipping = self._create_agent_pair(
            "Гр.пол:", self.lbl_buyer_shipping_value,
        )
        self.lbl_signer_value = self._create_pair_value_label()
        self.pair_signer = self._create_agent_pair(
            "Подп:", self.lbl_signer_value,
        )
        self.lbl_currency_value = self._create_pair_value_label()
        self.pair_currency = self._create_agent_pair(
            "Вал:", self.lbl_currency_value,
        )
        self.lbl_vat_value = self._create_pair_value_label()
        self.pair_vat = self._create_agent_pair(
            "НДС:", self.lbl_vat_value,
        )
        self._update_additional_labels(self._additional_result)

        layout_def = {
            "type": "box",
            "settings": {
                "margins": (2, 8, 2, 8),
                "spacing": 8,
            },
            "header": {
                "type": "header",
                "rows": [
                    {"widgets": [self.path_selector]},
                    {
                        "widgets": [self.status_label],
                        "element_stretches": {0: 1},
                    },
                ],
            },
            "body": {
                "type": "row",
                "settings": {
                    "element_alignment": Qt.AlignTop | Qt.AlignHCenter,
                    "spacing": 2,
                },
                "items": [
                    {
                        "type": "stack",
                        "settings": {"width": 250},
                        "items": [
                            self.btn_agents,
                            self.pair_seller,
                            self.pair_seller_shipping,
                            self.pair_buyer,
                            self.pair_buyer_shipping,
                            self.pair_signer,
                        ],
                    },
                    {
                        "type": "stack",
                        "settings": {"width": 150},
                        "items": [
                            self.btn_additional,
                            self.pair_currency,
                            self.pair_vat,
                        ],
                    },
                ],
            },
            "footer": {
                "type": "row",
                "settings": {
                    "stretches": {
                        0: {
                            LayoutEdge.LEFT: 1,
                            LayoutEdge.RIGHT: 1,
                        },
                    },
                    "spacing": 10,
                },
                "items": [
                    self.btn_prepare,
                    self.btn_generate,
                ],
            },
        }

        box = WindowBlockFactory.build_layout(self, layout_def)

        self._add_service_page(
            self.desc_label, box, None,
        )

        self.btn_agents.clicked.connect(self._on_agents_clicked)
        self.btn_additional.clicked.connect(self._on_additional_clicked)
        self.btn_prepare.clicked.connect(self._on_prepare_clicked)
        self.btn_generate.clicked.connect(self._on_generate_clicked)

    # ---------- Пары агентов ----------
    def _on_target_dir_changed_hook(self) -> None:
        """Создаёт {Дата}/УПД_XML_{Дата}/Логи и Обработка.

        Вход: нет. Использует self.target_dir, обновлённый базой.
        Выход: нет.
        """
        super()._on_target_dir_changed_hook()
        if not self.target_dir:
            return
        self.task_logger = None
        try:
            context = TaskContext(
                self.target_dir,
                "УПД_XML_{date}",
                "log_упд_xml.txt",
                subfolders=["Логи", "Обработка"],
            )
            self.work_dir = context.work_folder
            self.log_dir = context.logs_dir
            if self.log_manager_v2 is not None:
                self.task_logger = (
                    self.log_manager_v2.create_logger_v2(
                        source=self.LOGGER_SOURCE,
                        domain=self.LOGGER_DOMAIN,
                        work_folder=context.logs_dir,
                        log_filename="log_упд_xml.txt",
                    )
                )
        except OSError as error:
            if self.logger:
                self.logger.critical(
                    f"Не удалось создать папки УПД: {error}",
                    can_influence=False,
                )

    def _create_pair_value_label(self):
        """Создаёт пустое значение пары."""
        return LabelFactory.create_label(
            self, "",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )

    def _create_agent_pair(self, key_text, value_label):
        """Создаёт пару «ключ — значение» шириной 200."""
        key_label = LabelFactory.create_label(
            self, key_text,
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignRight | Qt.AlignVCenter,
        )
        key_label.setFixedWidth(60)

        pair = LayoutFactory.create_row(
            self,
            key_label,
            value_label,
            element_stretches={1: 1},
            element_alignment=Qt.AlignVCenter,
            spacing=4,
        )
        pair.setFixedWidth(200)
        return pair

    def _on_agents_clicked(self):
        """Открывает AgentsDialog и обновляет пары."""
        dialog = AgentsDialog(
            self,
            log_manager_v2=self.log_manager_v2,
            initial_result=self._agents_result,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        result = dialog.get_result()
        if not isinstance(result, AgentsResult):
            return
        self._agents_result = result
        self._update_agents_labels(result)
        self._info(self._build_agents_info(result))

    def _on_additional_clicked(self) -> None:
        """Открывает AdditionalDialog и обновляет пары."""
        dialog = AdditionalDialog(
            self,
            log_manager_v2=self.log_manager_v2,
            initial_result=self._additional_result,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        result = dialog.get_result()
        if not isinstance(result, AdditionalResult):
            return
        self._additional_result = result
        self._file_result = None
        self._update_additional_labels(result)
        self._info(self._build_additional_info(result))

    def _update_additional_labels(
            self, result: AdditionalResult,
    ) -> None:
        """Обновляет пары валюты и НДС."""
        self.lbl_currency_value.setText(result.currency)
        self.lbl_vat_value.setText(
            self._short_vat(result.vat_rate)
        )

    def _build_additional_info(
            self, result: AdditionalResult,
    ) -> str:
        """Собирает INFO по валюте и НДС."""
        currency_text = result.currency or "не выбрано"
        vat = self._short_vat(result.vat_rate)

        return (
            "\nДополнительно обновлено:\n"
            f"  Валюта:          {currency_text}\n"
            f"  НДС:             {vat}\n"
        )

    @staticmethod
    def _short_vat(vat_rate) -> str:
        """Возвращает текст ставки НДС."""
        if vat_rate is None:
            return "Без НДС"
        return f"{vat_rate}%"

    def _update_agents_labels(self, result: AgentsResult) -> None:
        """Обновляет правые пары по AgentsResult."""
        self.lbl_seller_value.setText(
            self._short_party_name(result.seller)
        )
        self.lbl_seller_shipping_value.setText(
            self._shipping_text(
                result.seller, result.seller_shipping,
            )
        )
        self.lbl_buyer_value.setText(
            self._short_party_name(result.buyer)
        )
        self.lbl_buyer_shipping_value.setText(
            self._shipping_text(
                result.buyer, result.buyer_shipping,
            )
        )
        self.lbl_signer_value.setText(
            self._short_signer_name(result.signer)
        )

    def _build_agents_info(self, result: AgentsResult) -> str:
        """Собирает многострочный INFO по выбранным агентам.

        Вход:
            result — AgentsResult из AgentsDialog.

        Выход:
            Текст INFO-блока. Пустые значения — «не выбрано».
        """
        seller = (
                self._short_party_name(result.seller) or "не выбрано"
        )
        seller_shipping = (
                self._shipping_text(
                    result.seller, result.seller_shipping,
                )
                or "не выбрано"
        )
        buyer = (
                self._short_party_name(result.buyer) or "не выбрано"
        )
        buyer_shipping = (
                self._shipping_text(
                    result.buyer, result.buyer_shipping,
                )
                or "не выбрано"
        )
        signer = (
                self._short_signer_name(result.signer) or "не выбрано"
        )

        return (
            "\nВыбраны агенты:\n"
            f"  Продавец:        {seller}\n"
            f"  Грузоотправитель:{seller_shipping}\n"
            f"  Покупатель:      {buyer}\n"
            f"  Грузополучатель: {buyer_shipping}\n"
            f"  Подписант:       {signer}\n"
        )

    def _shipping_text(self, primary, shipping) -> str:
        """Возвращает «он же» или сокращённое имя грузополучателя."""
        if primary is None:
            return ""
        if shipping is None:
            return "он же"
        return self._short_party_name(shipping)

    def _short_party_name(self, party) -> str:
        """Сокращает Seller/Counterparty для правой колонки."""
        if party is None:
            return ""
        company = (party.company or party.name or "").strip()
        if not company:
            return ""

        if party.org_type == "ИП":
            source = (party.director or company).strip()
            if source.startswith("ИП"):
                source = source[2:].strip()
            last_name, first_name, middle_name = TextUtils.split_fio(source)
            if last_name:
                initials = self._initials(first_name, middle_name)
                return f"ИП {last_name} {initials}".strip()
            return f"ИП {company}".strip()

        clean = (
            company.replace("«", "")
            .replace("»", "")
            .replace('"', "")
            .strip()
        )
        if clean.startswith("ООО"):
            return clean
        return f"ООО {clean}"

    def _short_signer_name(self, signer) -> str:
        """Сокращает подписанта до «Фамилия И.О.»."""
        if signer is None:
            return ""
        last_name, first_name, middle_name = TextUtils.split_fio(
            signer.name,
        )
        if not last_name:
            return signer.name or ""
        initials = self._initials(first_name, middle_name)
        return f"{last_name} {initials}".strip()

    @staticmethod
    def _initials(first_name: str, middle_name: str) -> str:
        """Собирает инициалы «И.О.»."""
        parts = []
        if first_name:
            parts.append(f"{first_name[0]}.")
        if middle_name:
            parts.append(f"{middle_name[0]}.")
        return "".join(parts)

    def _on_prepare_clicked(self) -> None:
        """Открывает окно обработки файла."""
        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._on_prepare_clicked: старт, "
                f"target_dir={self.target_dir!r}"
            )

        if not self._precheck_target_dir():
            self.set_status("Сначала выберите рабочую папку")
            return

        default_vat = (
            self._additional_result.vat_rate
            if self._additional_result is not None else None
        )

        self.set_status("Откройте окно обработки и выберите файл")

        dialog = UpdXmlFileProcessorWindow(
            self,
            file_path=self._file_processing_state.get("file_path", ""),
            default_vat=default_vat,
            log_manager_v2=self.log_manager_v2,
            info_callback=self.set_info,
            state=self._file_processing_state,
        )
        dialog_code = dialog.exec()
        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._on_prepare_clicked: "
                f"exec={dialog_code!r}"
            )

        if dialog_code != QDialog.Accepted:
            self.set_status("Обработка файла отменена")
            return

        result = dialog.get_result()
        if result is None:
            self.set_status("Обработка не вернула результат")
            return

        self._file_result = result
        self._file_processing_state["result"] = result
        if getattr(dialog, "file_path", ""):
            self._file_processing_state["file_path"] = dialog.file_path
        self.set_status("Данные из файла подготовлены")

    def _on_generate_clicked(self) -> None:
        """Открывает финальное окно генерации УПД.

        Роль:
            Проверяет агентов и подготовленные данные, получает
            номер через UpdNumberGenerator.peek и открывает
            UpdXmlGenerationDialog. Сама сборка XML будет
            следующей порцией.
        """
        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._on_generate_clicked: старт"
            )
        if not self._precheck_target_dir():
            if self.logger:
                self.logger.debug(
                    "UpdXMLWindow._on_generate_clicked: "
                    "блок precheck_target_dir"
                )
            return

        if self._agents_result is None:
            self.set_status("Сначала выберите агентов")
            if self.logger:
                self.logger.debug(
                    "UpdXMLWindow._on_generate_clicked: "
                    "блок agents_result=None"
                )
            return

        seller = self._agents_result.seller
        buyer = self._agents_result.buyer
        signer = self._agents_result.signer
        if seller is None or buyer is None or signer is None:
            self.set_status(
                "Не выбраны продавец, покупатель или подписант"
            )
            if self.logger:
                self.logger.debug(
                    "UpdXMLWindow._on_generate_clicked: "
                    "блок агентов, "
                    f"seller={seller!r}, "
                    f"buyer={buyer!r}, "
                    f"signer={signer!r}"
                )
            return

        if self._file_result is None:
            self.set_status("Сначала подготовьте данные из файла")
            if self.logger:
                self.logger.debug(
                    "UpdXMLWindow._on_generate_clicked: "
                    "блок file_result=None"
                )
            return

        items = getattr(self._file_result, "items", None)
        if not items:
            self.set_status("В подготовленных данных нет строк")
            if self.logger:
                self.logger.debug(
                    "UpdXMLWindow._on_generate_clicked: "
                    "блок items пуст, "
                    f"file_result={self._file_result!r}"
                )
            return

        seller_inn = getattr(seller, "inn", "") or ""
        buyer_inn = getattr(buyer, "inn", "") or ""
        seller_gln = getattr(seller, "gln", "") or ""

        storage_path = (
            self.main_window.paths
            .get_data_file("upd_number_counters.json")
        )
        number_generator = UpdNumberGenerator(
            storage_path, logger=self.logger,
        )

        number_date = datetime.now()

        def resolve_number(function: str) -> str:
            return number_generator.peek(
                function=function,
                seller_inn=seller_inn,
                buyer_inn=buyer_inn,
                date=number_date,
            )

        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._on_generate_clicked: "
                "открытие UpdXmlGenerationDialog"
            )

        dialog = UpdXmlGenerationDialog(
            self,
            log_manager_v2=self.log_manager_v2,
            initial_status=(
                self._additional_result.status
                if self._additional_result is not None else 1
            ),
            seller_gln=seller_gln,
            number_resolver=resolve_number,
        )
        if dialog.exec() != QDialog.Accepted:
            if self.logger:
                self.logger.debug(
                    "UpdXMLWindow._on_generate_clicked: "
                    "UpdXmlGenerationDialog отклонён"
                )
            return

        result = dialog.get_result()
        if not isinstance(result, UpdGenerationResult):
            return

        self._generation_result = result
        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._on_generate_clicked: "
                f"настройки получены, "
                f"function={result.function!r}, "
                f"number={result.number!r}, "
                f"is_correction={result.is_correction}"
            )

        request = self._build_generation_request(
            result, number_generator, number_date,
        )
        if request is None:
            self.set_status("Не удалось собрать параметры УПД")
            return

        service = UpdXmlGenerationService(self.log_manager_v2)
        service_result = service.generate(request)
        path = None
        if (
                service_result.pipeline_result is not None
                and service_result.pipeline_result.write.path is not None
        ):
            path = service_result.pipeline_result.write.path
        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._on_generate_clicked: выход, "
                f"status={service_result.status!r}, "
                f"path={str(path) if path else None!r}"
            )

        self._info(
            "\nФинальные настройки УПД:\n"
            f"  Функция:       {result.function}\n"
            f"  Номер:         {result.number}\n"
            f"  Дата:          {result.date}\n"
            f"  НаимДокОпр:    {result.naim_dok_opr}\n"
            f"  СпОбстФДОП:    {result.dop_sv_fhzh1_code}\n"
            f"  Док.отгрузки:  {result.proof_name}\n"
            f"  Номер док.:    {result.proof_number}\n"
            f"  Дата док.:     {result.proof_date}\n"
            f"  Требовать GLN: {result.require_seller_gln}\n"
            f"  Исправление:   {result.is_correction}\n"
            f"  Номер испр.:   {result.correction_number}\n"
        )
        if path is not None:
            self._info(
                f"Файл сгенерирован: {Path(path).name}"
            )
    def _build_generation_request(
            self,
            result: UpdGenerationResult,
            number_generator: UpdNumberGenerator,
            number_date: datetime,
    ) -> Optional[UpdGenerationRequest]:
        """Собирает UpdGenerationRequest для сервиса."""
        if self._agents_result is None or self._file_result is None:
            return None
        if self.work_dir is None or self.log_dir is None:
            return None

        items = self._build_document_items()
        if not items:
            return None

        basis = result.basis
        currency_code, currency_name = self._resolve_currency(
            self._additional_result.currency
            if self._additional_result is not None else "RUB"
        )
        date_text = (result.date or "").replace(".", "_")
        user_name = f"УПД_{date_text}_{result.number}"

        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._build_generation_request: "
                f"items={len(items)}, "
                f"strategy={UpdXmlWriter.STRATEGY_USER!r}, "
                f"user_name={user_name!r}, "
                f"currency={currency_code!r}, "
                f"basis={basis!r}"
            )

        return UpdGenerationRequest(
            function=result.function,
            number=result.number,
            date=result.date,
            naim_dok_opr=result.naim_dok_opr,
            dop_sv_fhzh1_code=result.dop_sv_fhzh1_code,
            proof_name=result.proof_name,
            proof_number=result.proof_number,
            proof_date=result.proof_date,
            require_seller_gln=result.require_seller_gln,
            is_correction=result.is_correction,
            correction_number=result.correction_number,
            currency_code=currency_code,
            currency_name=currency_name,
            basis=basis,
            seller=self._agents_result.seller,
            seller_shipping=self._agents_result.seller_shipping,
            buyer=self._agents_result.buyer,
            buyer_shipping=self._agents_result.buyer_shipping,
            signer=self._agents_result.signer,
            items=items,
            output_dir=str(self.work_dir),
            strategy=UpdXmlWriter.STRATEGY_USER,
            user_name=user_name,
            overwrite=False,
            number_generator=number_generator,
            number_date=number_date,
            logs_dir=str(self.log_dir),
            status_callback=self.set_status,
            info_callback=self.set_info,
        )

    def _build_document_items(self) -> list:
        """Преобразует FileProcessItem в DocumentItem."""
        if self._file_result is None:
            return []

        source_items = getattr(self._file_result, "items", []) or []
        items = []
        skipped = 0
        for item in source_items:
            if item.quantity is None or item.quantity <= 0:
                skipped += 1
                continue
            items.append(
                DocumentAdapters.item_from_file_process(
                    item, logger=self.logger,
                )
            )
        if self.logger:
            self.logger.debug(
                "UpdXMLWindow._build_document_items: "
                f"вход={len(source_items)}, выход={len(items)}, "
                f"пропущено_нулевых={skipped}"
            )
        return items

    def _info(self, message: str) -> None:
        """Пишет info в Отчёт и в окно через LoggerV2.

        Вход:
            message — текст info-блока.

        Роль:
            task_logger создан с work_folder, поэтому InfoFileHandler
            пишет в «Отчёт от ...», а InfoUIHandler отправляет
            в active_child.set_info. Ручной report не нужен.
        """
        logger = self.task_logger or self.logger
        if logger is not None:
            logger.info(message)

    @staticmethod
    def _resolve_currency(code: str) -> tuple[str, str]:
        """Возвращает код ОКВ и наименование валюты."""
        match (code or "RUB").upper():
            case "USD":
                return "840", "Доллар США"
            case "EUR":
                return "978", "Евро"
            case "CNY":
                return "156", "Китайский юань"
            case _:
                return "643", "Российский рубль"