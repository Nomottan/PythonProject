"""
Диалоги сервиса формирования УПД.

Содержит:
    AgentsResult — продавец, грузоотправитель, покупатель,
                   грузополучатель, подписант.
    AgentsDialog — окно «Агенты»: три колонки выбора.

Роль в программе:
    Открывается из upd_xml_window по кнопке «Агенты».
    Возвращает AgentsResult через get_result() после exec().
    Валидации в диалоге нет — она будет в сервисе.
"""

from dataclasses import dataclass
from typing import Optional

from PySide6.QtCore import Qt

from models.models import Counterparty, Seller, Signer
from ui.base.base_edit_dialog import BaseEditDialog
from ui.factories.factories import (
    ButtonFactory, CheckBoxFactory, DroplistFactory,
    LabelFactory, LayoutFactory,
)
from ui.styles import ColorCalculator, WindowStyle

@dataclass
class AgentsResult:
    """Результат окна «Агенты».

    Поля:
        seller — продавец.
        seller_shipping — грузоотправитель или None, если «он же».
        buyer — покупатель.
        buyer_shipping — грузополучатель или None, если «он же».
        signer — подписант.
    """

    seller: Optional[Counterparty] = None
    seller_shipping: Optional[Counterparty] = None
    buyer: Optional[Counterparty] = None
    buyer_shipping: Optional[Counterparty] = None
    signer: Optional[Signer] = None

@dataclass
class AdditionalResult:
    """Результат окна «Дополнительно».

    Поля:
        status — статус УПД, временно 2 до переноса в генератор.
        document_name — наименование документа, временно «УПД».
        currency — код валюты, по умолчанию RUB.
        vat_rate — ставка НДС или None для «Без НДС».
        basis_type — тип документа основания, временно пусто.
        basis_number — номер документа основания, временно пусто.
        basis_date — дата документа основания, временно пусто.
    """

    status: int = 2
    document_name: str = "УПД"
    currency: str = "RUB"
    vat_rate: Optional[int] = None
    basis_type: str = ""
    basis_number: str = ""
    basis_date: str = ""

class AgentsDialog(BaseEditDialog):
    """Окно выбора участников УПД.

    Роль:
        Три колонки: продавец/грузоотправитель,
        покупатель/грузополучатель, подписант.
        Чекбоксы «он же» скрывают соответствующий dropdown.
    """

    LOGGER_SOURCE = "AgentsDialog.upd_xml_dialogs"
    LOGGER_DOMAIN = "upd_xml"
    DEFAULT_WIDTH = 500
    DEFAULT_HEIGHT = 300
    COLUMN_WIDTH = 155
    COLUMN_SPACING = 5

    def __init__(self, parent=None, log_manager_v2=None,
                 initial_result=None):
        """Конструктор.

        Вход:
            parent — сервисное окно upd_xml_window.
            log_manager_v2 — LogManagerV2 или None.

        Роль:
            Вычисляет цвет от родителя: +10% R, +15% G, +25% B.
            Кнопку закрытия и стандартные ОК/Отмена не создаёт.
        """
        self._initial_result = initial_result
        parent_bg = WindowStyle.resolve_parent_bg(
            parent, (50, 50, 50),
        )
        bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: min(255, int(r * 0.8)),
            g_fn=lambda g: min(255, int(g * 1.15)),
            b_fn=lambda b: min(255, int(b * 1.25)),
        )
        super().__init__(
            parent=parent,
            title="Агенты",
            bg_color=bg_color,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            close_button=False,
            ok_cancel=False,
            draggable = True,
            modal=True,
            log_manager_v2=log_manager_v2,
        )

    # ---------- Сборка ----------

    def _build_content(self, layout) -> None:
        """Строит три колонки и кнопку «Готово».

        Вход:
            layout — QVBoxLayout из BaseEditDialog.
        """
        self._party_items = self._build_party_items()
        self._signer_items = self._build_signer_items()

        columns = LayoutFactory.create_row(
            self,
            self._build_seller_column(),
            self._build_buyer_column(),
            self._build_signer_column(),
            element_alignment=Qt.AlignTop,
            spacing=self.COLUMN_SPACING,
        )
        layout.addWidget(columns)
        layout.addStretch()

        self.btn_done = ButtonFactory.create_button(
            self, "Готово", (70, 120, 90, 0.8),
            padding="6px 24px", fixed_size=(160, 32),
        )
        self.btn_done.clicked.connect(self.accept)
        layout.addWidget(self.btn_done, alignment=Qt.AlignHCenter)

    def _build_seller_column(self):
        """Строит колонку продавца и грузоотправителя."""
        initial = self._initial_result
        initial_seller = initial.seller if initial else None
        initial_shipping = (
            initial.seller_shipping if initial else None
        )

        seller_label = LabelFactory.create_label(
            self, "Продавец",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )
        self.seller_dropdown = self._create_party_dropdown()
        self._fill_party_dropdown(
            self.seller_dropdown, self._party_items,
        )
        self._select_party(
            self.seller_dropdown, initial_seller,
            self._party_items,
        )

        shipping_label = LabelFactory.create_label(
            self, "Грузоотправитель",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )
        self.seller_same = CheckBoxFactory.create_checkbox(
            self, "он же", checked=True,
            bg_color=self.bg_color,
        )
        self.seller_shipping_dropdown = self._create_party_dropdown()
        self._fill_party_dropdown(
            self.seller_shipping_dropdown,
            self._party_items,
        )
        self._select_party(
            self.seller_shipping_dropdown, initial_shipping,
            self._party_items,
        )
        self._apply_same_state(
            self.seller_same,
            self.seller_shipping_dropdown,
            initial_seller,
            initial_shipping,
        )
        self.seller_same.toggled.connect(
            self._on_seller_same_toggled,
        )

        column = LayoutFactory.create_column(
            self,
            seller_label,
            self.seller_dropdown,
            shipping_label,
            self.seller_same,
            self.seller_shipping_dropdown,
            spacing=6,
        )
        column.setFixedWidth(self.COLUMN_WIDTH)
        return column

    def _build_buyer_column(self):
        """Строит колонку покупателя и грузополучателя."""
        initial = self._initial_result
        initial_buyer = initial.buyer if initial else None
        initial_shipping = (
            initial.buyer_shipping if initial else None
        )

        buyer_label = LabelFactory.create_label(
            self, "Покупатель",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )
        self.buyer_dropdown = self._create_party_dropdown()
        self._fill_party_dropdown(
            self.buyer_dropdown, self._party_items,
        )
        self._select_party(
            self.buyer_dropdown, initial_buyer,
            self._party_items,
        )

        shipping_label = LabelFactory.create_label(
            self, "Грузополучатель",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )
        self.buyer_same = CheckBoxFactory.create_checkbox(
            self, "он же", checked=True,
            bg_color=self.bg_color,
        )
        self.buyer_shipping_dropdown = self._create_party_dropdown()
        self._fill_party_dropdown(
            self.buyer_shipping_dropdown,
            self._party_items,
        )
        self._select_party(
            self.buyer_shipping_dropdown, initial_shipping,
            self._party_items,
        )
        self._apply_same_state(
            self.buyer_same,
            self.buyer_shipping_dropdown,
            initial_buyer,
            initial_shipping,
        )
        self.buyer_same.toggled.connect(
            self._on_buyer_same_toggled,
        )

        column = LayoutFactory.create_column(
            self,
            buyer_label,
            self.buyer_dropdown,
            shipping_label,
            self.buyer_same,
            self.buyer_shipping_dropdown,
            spacing=6,
        )
        column.setFixedWidth(self.COLUMN_WIDTH)
        return column

    def _build_signer_column(self):
        """Строит колонку подписанта."""
        initial = self._initial_result
        initial_signer = initial.signer if initial else None

        signer_label = LabelFactory.create_label(
            self, "Подписант",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
            word_wrap=True,
        )
        self.signer_dropdown = DroplistFactory.create_dropdown(
            self, config={
                "settings": self._dropdown_settings(),
            },
        )
        for item in self._signer_items:
            self.signer_dropdown.add_item(item)
        self._select_signer(
            self.signer_dropdown, initial_signer,
        )

        column = LayoutFactory.create_column(
            self,
            signer_label,
            self.signer_dropdown,
            spacing=6,
        )
        column.setFixedWidth(self.COLUMN_WIDTH)
        return column
    # ---------- Dropdown ----------

    def _create_party_dropdown(self):
        """Создаёт пустой dropdown для Seller/Counterparty."""
        return DroplistFactory.create_dropdown(
            self, config={
                "settings": self._dropdown_settings(),
            },
        )

    def _fill_party_dropdown(self, dropdown, items) -> None:
        """Заполняет dropdown указанным списком."""
        for item in items:
            dropdown.add_item(item)

    def _select_party(self, dropdown, party, items) -> None:
        """Выбирает Seller/Counterparty по стабильному ключу."""
        if party is None:
            return
        target_key = self._party_key(party)
        for index, item in enumerate(items):
            if self._party_key(item["data"]) == target_key:
                dropdown.set_current_index(index)
                return

    def _select_signer(self, dropdown, signer) -> None:
        """Выбирает Signer по стабильному ключу."""
        if signer is None:
            return
        target_key = self._signer_key(signer)
        for index, item in enumerate(self._signer_items):
            if self._signer_key(item["data"]) == target_key:
                dropdown.set_current_index(index)
                return

    @staticmethod
    def _party_key(party) -> tuple:
        """Возвращает стабильный ключ Seller/Counterparty."""
        if party is None:
            return ()
        return (
            party.inn,
            party.company,
            party.name,
            party.org_type,
        )

    @staticmethod
    def _signer_key(signer) -> tuple:
        """Возвращает стабильный ключ Signer."""
        if signer is None:
            return ()
        return (signer.name, signer.role)

    @staticmethod
    def _apply_same_state(checkbox, dropdown,
                          primary, shipping) -> None:
        """Выставляет чекбокс «он же» и видимость dropdown."""
        if primary is None:
            checkbox.setChecked(True)
            dropdown.setVisible(False)
            return
        same = shipping is None
        checkbox.setChecked(same)
        dropdown.setVisible(not same)

    @staticmethod
    def _dropdown_settings() -> dict:
        """Возвращает настройки dropdown без авто-выбора."""
        return {
            "auto_select_first": False,
            "editable": False,
            "max_length": 200,
            "clamp_to": "window",
        }

    def _build_party_items(self) -> list:
        """Собирает Seller и Counterparty в общий список."""
        main_window = self._get_main_window()
        if main_window is None:
            return []

        items = []
        for party in (
                main_window.sellers_brands_service
                .get_sellers_with_brands()
        ):
            label = self._party_label(party)
            if label:
                items.append({"label": label, "data": party})

        for party in (
                main_window.counterparties_service
                .get_counterparties_objects()
        ):
            label = self._party_label(party)
            if label:
                items.append({"label": label, "data": party})

        return items

    def _build_signer_items(self) -> list:
        """Собирает Signer в список для dropdown."""
        main_window = self._get_main_window()
        if main_window is None:
            return []

        items = []
        for signer in main_window.sellers_brands_service.get_signers_objects():
            label = self._signer_label(signer)
            if label:
                items.append({"label": label, "data": signer})
        return items

    def _get_main_window(self):
        """Возвращает MainWindow через родителя-сервисное окно."""
        service_window = self.parent()
        return getattr(service_window, "main_window", None)

    @staticmethod
    def _party_label(party) -> str:
        """Возвращает подпись для dropdown.

        Вход:
            party — Seller или Counterparty.

        Выход:
            Короткое имя `party.name`. Если оно пустое —
            fallback на `party.company`.

        Роль:
            В dropdown показываем агента по короткому имени,
            а не полное юридическое наименование.
        """
        if party is None:
            return ""
        name = (getattr(party, "name", "") or "").strip()
        if name:
            return name
        return (getattr(party, "company", "") or "").strip()

    @staticmethod
    def _signer_label(signer: Signer) -> str:
        """Возвращает подпись Signer для dropdown."""
        return signer.name or "Без имени"

    # ---------- Обработчики ----------

    def _on_seller_same_toggled(self, checked: bool) -> None:
        """Скрывает грузоотправителя, если включено «он же»."""
        self.seller_shipping_dropdown.setVisible(not checked)

    def _on_buyer_same_toggled(self, checked: bool) -> None:
        """Скрывает грузополучателя, если включено «он же»."""
        self.buyer_shipping_dropdown.setVisible(not checked)

    # ---------- Результат ----------

    def _collect_result(self) -> AgentsResult:
        """Собирает выбранные объекты.

        Выход:
            AgentsResult. Пустые выборы остаются None.
        """
        seller = self.seller_dropdown.current_data()
        buyer = self.buyer_dropdown.current_data()
        signer = self.signer_dropdown.current_data()

        seller_shipping = None
        if not self.seller_same.isChecked():
            seller_shipping = (
                self.seller_shipping_dropdown.current_data()
            )

        buyer_shipping = None
        if not self.buyer_same.isChecked():
            buyer_shipping = (
                self.buyer_shipping_dropdown.current_data()
            )

        return AgentsResult(
            seller=seller,
            seller_shipping=seller_shipping,
            buyer=buyer,
            buyer_shipping=buyer_shipping,
            signer=signer,
        )

class AdditionalDialog(BaseEditDialog):
    """Окно «Дополнительно»: НДС и документ основания.

    Роль:
        Одноколоночная форма: НДС, заголовок «Документ основания»,
        пары «Тип», «Номер», «Дата», кнопка «Готово».
        Результат возвращается через get_result() после exec().
    """

    LOGGER_SOURCE = "AdditionalDialog.upd_xml_dialogs"
    LOGGER_DOMAIN = "upd_xml"
    DEFAULT_WIDTH = 230
    DEFAULT_HEIGHT = 60

    def __init__(self, parent=None, log_manager_v2=None,
                 initial_result=None):
        """Конструктор.

        Вход:
            parent — сервисное окно upd_xml_window.
            log_manager_v2 — LogManagerV2 или None.

        Роль:
            Цвет от родителя: +25% R, +10% G, +15% B.
            Окно перетаскивается, без крестика и ОК/Отмена.
        """
        self._initial_result = initial_result
        parent_bg = WindowStyle.resolve_parent_bg(
            parent, (50, 50, 50),
        )
        bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: min(255, int(r * 1.25)),
            g_fn=lambda g: min(255, int(g * 1.1)),
            b_fn=lambda b: min(255, int(b * 1.15)),
        )
        super().__init__(
            parent=parent,
            title="Дополнительно",
            bg_color=bg_color,
            width=self.DEFAULT_WIDTH,
            height=self.DEFAULT_HEIGHT,
            close_button=False,
            ok_cancel=False,
            draggable=True,
            modal=True,
            log_manager_v2=log_manager_v2,
        )

    # ---------- Сборка ----------

    def _build_content(self, layout) -> None:
        """Строит строки «лейбл — дропдаун»."""
        label_width = 70

        currency_label = LabelFactory.create_label(
            self, "Валюта",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignRight | Qt.AlignVCenter,
            word_wrap=False,
        )
        currency_label.setFixedWidth(label_width)

        self.currency_dropdown = DroplistFactory.create_dropdown(
            self, config={
                "settings": {
                    "auto_select_first": False,
                    "editable": False,
                    "max_length": 200,
                },
            },
        )
        self._fill_currency_dropdown()
        if self._initial_result is not None:
            self.currency_dropdown.set_current_data(
                self._initial_result.currency
            )

        currency_row = LayoutFactory.create_row(
            self,
            currency_label,
            self.currency_dropdown,
            element_stretches={1: 1},
            element_alignment=Qt.AlignVCenter,
            spacing=6,
        )
        layout.addWidget(currency_row)

        vat_label = LabelFactory.create_label(
            self, "НДС",
            bg_color=(0, 0, 0, 0),
            alignment=Qt.AlignRight | Qt.AlignVCenter,
            word_wrap=False,
        )
        vat_label.setFixedWidth(label_width)

        self.vat_dropdown = DroplistFactory.create_dropdown(
            self, config={
                "settings": {
                    "auto_select_first": True,
                    "editable": False,
                    "max_length": 200,
                },
            },
        )
        self._fill_vat_dropdown()
        if self._initial_result is not None:
            self.vat_dropdown.set_current_data(
                self._initial_result.vat_rate
            )

        vat_row = LayoutFactory.create_row(
            self,
            vat_label,
            self.vat_dropdown,
            element_stretches={1: 1},
            element_alignment=Qt.AlignVCenter,
            spacing=6,
        )
        layout.addWidget(vat_row)

        layout.addStretch()

        self.btn_done = ButtonFactory.create_button(
            self, "Готово", (70, 120, 90, 0.8),
            padding="6px 24px", fixed_size=(160, 32),
        )
        self.btn_done.clicked.connect(self.accept)
        layout.addWidget(self.btn_done, alignment=Qt.AlignHCenter)

    def _fill_vat_dropdown(self) -> None:
        """Заполняет dropdown НДС."""
        vat_items = [
            ("Без НДС", None),
            ("5%", 5),
            ("7%", 7),
            ("10%", 10),
            ("20%", 20),
            ("22%", 22),
        ]
        for label, value in vat_items:
            self.vat_dropdown.add_item({
                "label": label,
                "data": value,
            })

    def _fill_currency_dropdown(self) -> None:
        """Заполняет dropdown валюты."""
        for code in ("RUB", "USD", "EUR", "CNY"):
            self.currency_dropdown.add_item({
                "label": code,
                "data": code,
            })

    # ---------- Результат ----------

    def _collect_result(self) -> AdditionalResult:
        """Собирает валюту и НДС.

        Выход:
            AdditionalResult. Статус, наименование и документ
            основания временно остаются дефолтными.
        """
        return AdditionalResult(
            currency=self.currency_dropdown.current_data(),
            vat_rate=self.vat_dropdown.current_data(),
        )