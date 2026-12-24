"""
Окно «Списание проданных КИЗов» (ЧЗ МП).

Назначение:
    Пайплайн из пяти шагов: подготовка файлов, выгрузка КИЗов,
    фильтрация предитоговых файлов, формирование продаж, установка
    цен и финализация. Плюс операция аккумуляции продаж — в базовом
    классе.

Роль в программе:
    Открывается из MainWindow. Наследник BaseServiceWindow:
    set_status/set_info/_precheck_target_dir/closeEvent/
    on_accumulate_sales — унаследованы. Окно отвечает за раскладку,
    обработчики шагов и специфику ввода средней цены.

Структура файла:
    КОНСТАНТЫ → ИНИЦИАЛИЗАЦИЯ → ОБРАБОТЧИКИ КНОПОК →
    ПРИВАТНЫЕ МЕТОДЫ → ВЗАИМОДЕЙСТВИЕ С ОКНОМ.
"""

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QSizePolicy

from ui.base.base_service_window import BaseServiceWindow
from ui.factories.factories import (
    ButtonFactory, LabelFactory, LayoutFactory,
    ListWidgetFactory, WindowBlockFactory,
)
from ui.styles import ColorCalculator, WindowStyle, WidgetStyle
from ui.windows.shared_dialogs import (
    PricesEditWindow, AveragePriceInputDialog, SaleDuplicatePickerDialog,
)
from ui.windows.unknown_resolver_dialog import (
    UnknownResolverDialog, ObjectPickerDialog,
)
from ui.windows.dict_models_windows import BrandEditDialog
from ui.windows.message_dialog import MessageDialog, NotificationDialog
from models.models import Brand
from models.services_workspace import FbsWorkspaceState
from utils.text_utils import TextUtils
from utils.unknown_resolver import ResolverRouter
from services.sells_fbs_service import (
    PreparationService, FinalProcessingService, DataVerificationService,
)
from utils.log_tools.decorators import log_button_action


class SellsFBSWindow(BaseServiceWindow):
    """Окно пайплайна ЧЗ МП.

    Роль:
        Объединяет шаги обработки КИЗов. Каждый шаг — отдельный
        сервис, запускается в фоновом потоке через
        BaseServiceWindow._run_async_step. Логи шагов идут в
        status_log; короткие подсказки — в status_label.

    Цвет:
        BG_COLOR вычисляется в __init__ от цвета MainWindow через
        WindowStyle.resolve_parent_bg. Классовый BG_COLOR оставлен
        как fallback, если окно создаётся без родителя.
    """

    # ============================================================
    # КОНСТАНТЫ
    # ============================================================

    LOGGER_SOURCE = "SellsFBSWindow.sells_fbs_window"
    LOGGER_DOMAIN = "chz_mp"

    # Fallback; реальный BG_COLOR вычисляется в __init__ от parent.
    BG_COLOR = (50, 50, 50)

    PIPELINE_BUTTONS = (
        "btn_prepare",
        "btn_processing",
        "btn_files",
    )

    # ============================================================
    # ИНИЦИАЛИЗАЦИЯ
    # ============================================================

    def __init__(self, parent=None, log_manager_v2=None):
        """Конструктор.

        Вход:
            parent — MainWindow.
            log_manager_v2 — LogManagerV2 или None.

        Роль: вычисляет цвет от родителя, строит состояние, элементы
              и макет. Порядок блоков жёсткий: состояние → элементы
              → макет.
        """
        # Цвет — от родителя. Формула: r, g+g//5, 2b-b//5.
        parent_bg = WindowStyle.resolve_parent_bg(parent, (50, 50, 50))
        self.BG_COLOR = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r,
            g_fn=lambda g: g + g // 5,
            b_fn=lambda b: 2 * b - b // 2,
        )

        super().__init__(
            parent,
            title="Списание проданных КИЗов",
            log_manager_v2=log_manager_v2,
        )
        if self.target_dir:
            self.set_status("Загрузите отчёты для обработки")

        # ---------- СОСТОЯНИЕ ----------
        self._resolver_context_map: dict = {}
        self._price_response: int | None = None

        # ---------- ЭЛЕМЕНТЫ: файлы ----------
        self.btn_files = ButtonFactory.create_button(
            self, "Файлы", (30, 20, 35, 0.3),
            padding="4px 8px", fixed_size=(180, 24),
        )
        self.list_files = ListWidgetFactory.create_file_list_widget(
            self, fixed_width=180, bg_color=(30, 20, 35, 0.3),
            text_color=None, font_size=10,
        )

        # ---------- ЭЛЕМЕНТЫ: описание ----------
        self.desc_label = LabelFactory.create_label(
            self,
            text=(
                "Загрузи файлы и отчёты\n"
                "Шаг 1: Нажми Подготовка. Файлы будут скопированы и разобраны в рабочую директорию, оригиналы нетронуты\n"
                "Проведи все файлы через BestMark в Excell файлы сохранив названия\n"
                "Шаг 2: Нажми Обработка. Файлы будут очищены от некорректных статусов и владельцев, собраны файлы для продаж, установлены цены и финализированы ИТОГ-файлы.\n"
                "Шаг 3: Проверка. Сверяет КИЗы из отчётов с файлами BestMark/ИТОГ. Необязательный шаг.\n"
                "Проведи продажи через ЭДО. После выводи их из оборота"
            ),
            bg_color=(0, 0, 0, 0),
            padding="0px",
            border_radius=0,
            alignment=Qt.AlignCenter,
            word_wrap=True,
        )
        self.desc_label.setSizePolicy(
            QSizePolicy.Preferred, QSizePolicy.Ignored,
        )
        self.desc_label.setMinimumHeight(0)

        # ---------- ЭЛЕМЕНТЫ: путь ----------
        # path_selector создаётся в BaseServiceWindow.
        self.path_selector.setFixedWidth(370)

        # ---------- ЭЛЕМЕНТЫ: кнопки действий ----------
        _action_configs = [
            ("btn_prepare", "Подготовка", (80, 90, 120), "8px 16px", (180, 35)),
            ("btn_data_verification", "Проверка", (30, 40, 30), "8px 16px", (180, 35)),
            ("btn_processing", "Обработка", (60, 110, 120), "8px 16px", (180, 35)),
            ("btn_prices", "Цены", (40, 40, 40), "2px 2px", (35, 20)),
        ]
        _action_handlers = {
            "btn_prepare": "on_prepare",
            "btn_data_verification": "on_data_verification",
            "btn_processing": "on_processing",
            "btn_prices": "on_open_prices_window",
        }
        ButtonFactory.create_buttons_from_config(
            self, _action_configs, _action_handlers,
        )
        # Все кнопки шагов изначально отключены, кроме подготовки.
        self.btn_processing.setEnabled(False)
        self.btn_data_verification.setEnabled(False)
        self.btn_files.clicked.connect(self.select_files)

        # ---------- МАКЕТ ----------
        layout_def = {
            "type": "box",
            "header": {
                "type": "header",
                "rows": [
                    {"widgets": [self.path_selector]},
                    {
                        "widgets": [self.status_label],
                        "element_stretches": {0: 1},
                    },
                ]
            },
            "body": {
                "type": "row",
                "settings": {
                    "element_alignment": Qt.AlignTop,
                    "stretches": {0: 1},
                },
                "items": [
                    {
                        "type": "stack",
                        "items": [
                            self.btn_prepare, self.btn_data_verification,
                            self.btn_processing, self.btn_prices
                        ]
                    },
                    {
                        "type": "stack",
                        "items": [self.btn_files, self.list_files]
                    }
                ]
            }
        }

        box = WindowBlockFactory.build_layout(self, layout_def)

        self._add_service_page(
            self.desc_label, box, self._create_accumulate_row(),
        )

    # ============================================================
    # ОБРАБОТЧИКИ КНОПОК
    # ============================================================

    @log_button_action("btn_files", "Ошибка при выборе файлов: {e}")
    def select_files(self) -> None:
        """Открывает диалог выбора входных файлов (отчёты со склада, wb и ozon).

        Роль: единая точка выбора. Файлы попадают в list_files
              через FileListWidget.add_file, тип определяется
              позже — на шаге «Подготовка».
        """
        self._select_multiple_files(
            config_key="last_files_dir",
            title="Выберите файлы",
            filter="Excel (*.xlsx *.xls)",
            list_widget=self.list_files,
            on_success=self._on_files_selected,
        )

    def _request_repeat_action(self):
        """Выбирает способ сохранения предыдущих результатов."""
        choice = MessageDialog.choice(
            self,
            "Обнаружены итоговые файлы в целевой папке.\nВыберите действие.\n\n"
            "1. Дополнить — если предыдущие КИЗы ещё не выведены из оборота и не проданы.\n\n"
            "2. Заменить — если предыдущие КИЗы уже проданы и списаны.\n\n"
            "3. Отменить — если повторная обработка не требуется.",
            [("Дополнить", 1), ("Заменить", 2), ("Отменить", 0)],
            bg_color=self.bg_color, title_text="Новая сессия",
        )
        return {1: "append", 2: "replace"}.get(choice)

    @staticmethod
    def _describe_workspace(workspace: FbsWorkspaceState) -> str:
        """Формирует сведения о подготовленных и обработанных файлах."""
        lines = [
            f"Подготовлено файлов TXT: {len(workspace.prepared)}",
            f"Обнаружено файлов BestMark: {len(workspace.processed)}",
            f"КИЗов в очереди на запись: {workspace.pending}",
        ]
        if workspace.finals:
            lines.append(f"Итоговых файлов: {len(workspace.finals)}")

        missing = workspace.prepared - workspace.processed
        if missing:
            lines.extend([
                "",
                "Для следующих продавцов отсутствуют результаты BestMark:",
                *(f"    {name}" for name in sorted(missing, key=str.casefold)),
            ])
        return "\n".join(lines)

    def _request_resume_action(self, workspace: FbsWorkspaceState) -> str | None:
        """Запрашивает действие при незавершённой обработке."""
        lines = [self._describe_workspace(workspace)]
        if not workspace.processed:
            lines.extend([
                "",
                "Результаты BestMark ещё не обнаружены.",
                "Перед запуском обработки необходимо подготовить соответствующие Excel-файлы.",
            ])
        if not workspace.pending:
            lines.extend([
                "",
                "ВНИМАНИЕ!",
                "Очередь КИЗов на запись отсутствует.",
                "При продолжении обработки КИЗы не будут записаны в базу данных.",
            ])
        lines.extend([
            "",
            "Продолжить — вернуться к текущей обработке.",
            "",
            "Новая сессия — архивировать текущие данные и начать подготовку новых отчётов.",
            "",
            "Отменить — оставить рабочую папку без изменений.",
        ])
        choice = MessageDialog.choice(
            self, "\n".join(lines),
            [("Продолжить", 1), ("Новая сессия", 2), ("Отменить", 0)],
            bg_color=self.bg_color, title_text="Обнаружена незавершённая обработка",
        )
        return {1: "continue", 2: "new"}.get(choice)

    def _request_incomplete_action(self, workspace: FbsWorkspaceState) -> str | None:
        """Запрашивает действие при наличии очереди без рабочих файлов."""
        choice = MessageDialog.choice(
            self,
            f"Обнаружена очередь КИЗов на запись: {workspace.pending}.\n\n"
            "Подготовленные TXT и результаты BestMark отсутствуют.\n\n"
            "Продолжение обработки невозможно.\n\n"
            "При создании новой сессии существующая очередь будет сохранена в архиве.",
            [("Новая сессия", 1), ("Отменить", 0)],
            bg_color=self.bg_color, title_text="Обнаружена неполная обработка",
        )
        return "new" if choice == 1 else None

    def _resolve_prepare_action(self, workspace: FbsWorkspaceState) -> str | None:
        """Определяет сценарий подготовки по состоянию файлов."""
        has_files = bool(workspace.prepared or workspace.processed)
        if workspace.pending and not has_files:
            action = self._request_incomplete_action(workspace)
        elif workspace.pending or (workspace.prepared and not workspace.finals):
            action = self._request_resume_action(workspace)
        elif workspace.finals:
            return self._request_repeat_action()
        else:
            return "new"

        if action != "new":
            return action
        if workspace.finals:
            return self._request_repeat_action()
        return "replace"

    def _request_verification_source(self):
        """Уточняет источник при наличии обоих наборов."""
        choice = MessageDialog.choice(
            self,
            "В рабочей папке обнаружены файлы BestMark и итоговые файлы.\n\n"
            "BestMark — проверить файлы текущей обработки.\n\n"
            "ИТОГи — проверить сформированные результаты.\n\n"
            "Выберите источник проверки.",
            [("BestMark", 1), ("ИТОГи", 2), ("Отменить", 0)],
            bg_color=self.bg_color, title_text="Проверка данных",
        )
        return {1: "processing", 2: "final"}.get(choice)

    @log_button_action("btn_prepare", "Ошибка в on_prepare: {e}")
    def on_prepare(self) -> None:
        """Шаг 1: подготовка + разбор отчётов одним сервисом."""
        if not self._precheck_target_dir():
            return
        workspace = PreparationService.inspect_workspace(
            self.target_dir, self._current_sellers(),
        )
        action = self._resolve_prepare_action(workspace)
        match action:
            case None:
                if self.logger:
                    self.logger.report("Подготовка отменена пользователем.")
                return
            case "continue":
                self.btn_processing.setEnabled(True)
                self._on_prepare_finished()
                self.set_status("Предыдущая обработка доступна для продолжения")
                if self.logger:
                    self.logger.info("Выбрано продолжение предыдущей обработки.")
                    self.logger.report(self._describe_workspace(workspace))
                    if not workspace.pending:
                        self.logger.warning(
                            "Пользователь подтвердил продолжение без очереди КИЗов на запись в БД."
                        )
                return

        if not self.list_files.get_files():
            self.set_info("Как насчёт добавить хоть один файл?")
            return

        service = PreparationService(
            self.main_window.kiz_validator,
            self.log_manager_v2,
            seller_unknown_resolver=self._seller_request_unknown_decision,
        )
        if self.logger:
            self.logger.debug("on_prepare: PreparationService создан")

        self._run_async_step(
            service=service,
            target_method=service.prepare,
            kwargs={
                "files": self.list_files.get_files(),
                "action": action,
                "workspace": workspace,
            },
            start_message="Идёт подготовка...",
            finish_message="Подготовка завершена.",
            step_name="on_prepare",
            enable_after=self.btn_processing,
            on_success=self._on_prepare_finished,
        )

    @log_button_action("btn_processing", "Ошибка в on_processing: {e}")
    def on_processing(self) -> None:
        """Шаг 2: обработка файлов + продажи + дубли + XML."""
        if not self._precheck_target_dir():
            return

        saved_prices = self.main_window.main_config.get("seller_prices", {})

        signers = self.main_window.get_signers()
        if self.logger:
            self.logger.debug(
                f"on_processing: подписантов в справочнике: "
                f"{len(signers)}"
            )

        service = FinalProcessingService(
            self.main_window.kiz_validator,
            self.log_manager_v2,
            brand_unknown_resolver=self._brand_request_unknown_decision,
            duplicate_keeper_resolver=self._duplicate_sale_request_keeper,
            price_requester=self._request_average_price,
        )
        if self.logger:
            self.logger.debug(
                "on_processing: FinalProcessingService создан"
            )

        self._run_async_step(
            service=service,
            target_method=service.completion,
            kwargs={
                "saved_prices": saved_prices,
                "signers": signers,
            },
            start_message="Обработка файлов...",
            finish_message="Обработка завершена.",
            step_name="on_processing",
            enable_after=None,
            on_success=self._on_processing_finished,
        )

    @log_button_action("btn_data_verification", "Ошибка в on_data_verification: {e}")
    def on_data_verification(self) -> None:
        """Шаг 3: проверка данных."""
        if not self._precheck_target_dir():
            return

        match DataVerificationService.available_sources(self.target_dir, self._current_sellers()):
            case True, True:
                source = self._request_verification_source()
                if source is None:
                    return
            case False, True:
                source = "final"
            case _:
                source = "processing"

        service = DataVerificationService(
            self.main_window.kiz_validator,
            self.log_manager_v2,
        )
        if self.logger:
            self.logger.debug(
                "on_data_verification: DataVerificationService создан"
            )

        self._run_async_step(
            service=service,
            target_method=service.verify,
            kwargs={"source": source},
            start_message="Проверка данных...",
            finish_message="Проверка завершена.",
            step_name="on_data_verification",
            enable_after=None,
            on_success=None,
        )

    @log_button_action("btn_prices", "Ошибка при открытии окна цен: {e}")
    def on_open_prices_window(self) -> None:
        """Открывает окно редактирования сохранённых цен."""
        window = PricesEditWindow(
            self,
            sellers_brands_service=self.main_window.sellers_brands_service,
            main_config=self.main_window.main_config,
        )
        window.exec()

    # ============================================================
    # ПРИВАТНЫЕ МЕТОДЫ: ФАЙЛЫ
    # ============================================================

    def _on_files_selected(self, added) -> None:
        """Реакция на выбор входных файлов.

        Вход:
            added — список добавленных путей.
        Выход: нет.

        Роль: ставит статус-подсказку о готовности к подготовке
              и пишет в info, сколько файлов добавлено.
        """
        self.set_status(
            "Отчёты загружены, можно переходить к подготовке"
        )
        self.set_info(f"Добавлено {len(added)} файлов")

        # ============================================================
        # ПРИВАТНЫЕ МЕТОДЫ: ОБВЯЗКА ПРОВЕРКИ
        # ============================================================

    def _on_prepare_finished(self, result=None) -> None:
        """Вызывается из _run_async_step.on_success после Подготовки.

        Вход: result — сведения о выгрузке либо None при продолжении.
        Выход: нет.
        Роль: меняет цвет кнопки Проверки на AFTER_PREPARE и
              включает её. Выполняется в UI-потоке.
        """
        WidgetStyle.apply_button(
            self.btn_data_verification,
            bg_color=(30, 80, 40),
            padding="8px 16px", border_radius=5, border="none",
        )
        self.btn_data_verification.setEnabled(True)
        if result and result.get("successful_txt"):
            self.set_status("Обработайте файлы в BestMark и переходите к следующему этапу")

    def _on_processing_finished(self, result=None) -> None:
        """Вызывается из _run_async_step.on_success после Обработки.

        Вход: result — обновлённый saved_prices (не используется).
        Выход: нет.
        Роль: меняет цвет кнопки Проверки на AFTER_PROCESSING и
              включает её. Выполняется в UI-потоке.
        """
        WidgetStyle.apply_button(
            self.btn_data_verification,
            bg_color=(30, 80, 80),
            padding="8px 16px", border_radius=5, border="none",
        )
        self.btn_data_verification.setEnabled(True)

        # ============================================================
        # ПРИВАТНЫЕ МЕТОДЫ: ЦЕНА
        # ============================================================

    def _request_average_price(self, seller_name: str) -> int | None:
        """Callback от FinalProcessingService: спросить цену у пользователя.

        Вход: seller_name — имя продавца.
        Выход: int — цена; None — отмена.

        Роль: делегирует в _run_in_ui_blocking — тот сам решает,
              вызывать диалог напрямую или через invokeMethod.
        """
        self._price_response = None
        self._run_in_ui_blocking(
            lambda: self._show_price_dialog_slot(seller_name)
        )
        return self._price_response

    @Slot(str)
    def _show_price_dialog_slot(self, seller_name: str) -> None:
        """Открывает диалог ввода средней цены в UI-потоке.

        Вход: seller_name — имя продавца.
        Выход: нет.
        Роль: сохранён без изменений из прежней версии.
        """
        dialog = AveragePriceInputDialog(self, seller_name)
        if dialog.exec():
            self._price_response = dialog.get_price()
        else:
            self._price_response = None

    # ============================================================
    # ПРИВАТНЫЕ МЕТОДЫ: РЕЗОЛВЕР БРЕНДОВ
    # ============================================================

    def _brand_request_unknown_decision(self, brands_unknown: dict) -> dict:
        """Callback от FinalProcessingService: разрешить неизвестные бренды.

        Вход:
            brands_unknown — {норм_ключ: [сырая_1, ...]}.
        Выход:
            dict от мастера ({"total", "resolved", "skipped"}).

        Роль: делегирует открытие мастера в UI-поток через
              _run_in_ui_blocking. Вызывается из фонового потока
              сервиса — прямой показ QDialog там недопустим.
        """
        return self._run_in_ui_blocking(
            lambda: self._show_brand_resolver(brands_unknown)
        )

    @Slot(object)
    def _show_brand_resolver(self, brands_unknown: dict) -> dict:
        """Открывает UnknownResolverDialog для брендов.

        Вход: brands_unknown — {норм_ключ: [сырая_1, ...]}.
        Выход: агрегаты {"total", "resolved", "skipped"}.

        Роль: собирает actions для брендов, открывает мастер,
              применяет результат через ResolverRouter.
        """
        service = self.main_window.sellers_brands_service
        dialog = None

        def _pick(nk, raws):
            return self._pick_brand(nk, raws, parent=dialog)

        def _edit(nk, raws):
            return self._edit_brand_for_resolver(nk, raws, parent=dialog)

        actions = ResolverRouter.build_brand_actions(
            service=service,
            pick_brand_cb=_pick,
            edit_brand_cb=_edit,
        )
        dialog = UnknownResolverDialog(
            parent=self,
            items=brands_unknown,
            actions=actions,
            get_label=lambda nk, raws: raws[0],
            title="Неизвестные бренды",
            log_manager_v2=self.log_manager_v2,
        )
        dialog.exec()
        result = dialog.get_result()
        return ResolverRouter.apply_result(
            result, actions, items=brands_unknown, logger=self.logger,
        )

    def _pick_brand(self, norm_key: str, raws: list,
                    parent=None) -> Brand:
        """Выбор существующего бренда из списка.

        Вход:
            norm_key — нормализованный ключ.
            raws — список сырых строк.
            parent — резолвер (иерархия: закрытие вместе, z-order).

        Выход: Brand.

        Роль: открывает ObjectPickerDialog, ищет Brand по имени.
              Если ничего не выбрано — ValueError (окно покажет
              уведомление и останется на текущем объекте).

        Геометрия: parent — резолвер, но service_window явно
              ставится в SellsFBSWindow. Так центрирование
              считается от сервисного окна, а не от резолвера.
        """
        brands = (
            self.main_window.sellers_brands_service.get_brands_objects()
        )
        items = {b.name: b.name for b in brands}
        dialog = ObjectPickerDialog(
            parent=parent,
            items=items,
            extra_items=None,
            title="Выбор бренда",
            log_manager_v2=self.log_manager_v2,
        )
        dialog.service_window = self
        dialog.exec()
        selected = dialog.get_selected()
        if selected is None:
            raise ValueError("Бренд не выбран")
        for b in brands:
            if b.name == selected:
                return b
        raise ValueError("Бренд не найден")

    def _edit_brand_for_resolver(self, norm_key: str, raws: list,
                                 parent=None) -> Brand:
        """Создание нового бренда через цикл редактирования.

        Вход:
            norm_key — нормализованный ключ.
            raws — список сырых строк.
            parent — резолвер (для наследования цвета).

        Выход: созданный Brand.

        Роль: переоткрывает BrandEditDialog, пока бренд не создан.
              При was_deleted() — повтор. При пустом имени — повтор.
              При ошибке create_brand — уведомление и повтор.
        """
        service = self.main_window.sellers_brands_service
        while True:
            new_brand = Brand(name=raws[0], keys=list(raws))
            brands = service.get_brands_objects()
            for b in brands:
                b.sellers.clear()
            brands_dict = {b.name: b for b in brands}
            sellers = service.get_sellers_objects(brands_dict=brands_dict)
            dialog = BrandEditDialog(
                parent=parent,
                brand=new_brand,
                sellers=sellers,
                main_window=self.main_window,
                log_manager_v2=self.log_manager_v2,
            )
            dialog.service_window = self
            dialog.exec()
            if dialog.was_deleted():
                continue
            if (not new_brand.name
                    or TextUtils.normalize(new_brand.name) == ""):
                continue
            if service.create_brand(
                    new_brand.name, new_brand.keys,
                    new_brand.requires_saving,
            ):
                return new_brand
            NotificationDialog.notify(
                self,
                f"Не удалось создать бренд '{new_brand.name}'",
                title_text="Ошибка", bg_color=self.bg_color,
            )

    # ============================================================
    # ПРИВАТНЫЕ МЕТОДЫ: РЕЗОЛВЕР ПРОДАВЦОВ
    # ============================================================

    def _seller_request_unknown_decision(self, unresolved: dict,
                                         context_map: dict) -> dict:
        """Callback от PreparationService: разрешить неизвестные имена.

        Вход:
            unresolved — {норм_ключ: [сырая_1, ...]}.
            context_map — {норм_ключ: set{"mp", "wh"}}.

        Выход:
            dict {"total", "resolved", "skipped", "decisions"}.

        Роль: сохраняет context_map для _format_seller_item_label,
              делегирует открытие в UI-поток.
        """
        self._resolver_context_map = context_map
        return self._run_in_ui_blocking(
            lambda: self._show_seller_resolver(unresolved)
        )

    @Slot(object)
    def _show_seller_resolver(self, unresolved: dict) -> dict:
        """Открывает UnknownResolverDialog для продавцов.

        Вход: unresolved — {норм_ключ: [сырая_1, ...]}.
        Выход: агрегаты + decisions.

        Роль: собирает actions для продавцов, открывает мастер,
              применяет результат, формирует decisions.
        """
        service = self.main_window.sellers_brands_service
        dialog = None

        def _pick_special(nk, raws):
            return self._pick_seller_with_special(nk, raws, parent=dialog)

        def _pick_no_special(nk, raws):
            return self._pick_seller_no_special(nk, raws, parent=dialog)

        actions = ResolverRouter.build_seller_actions(
            service=service,
            pick_seller_with_special_cb=_pick_special,
            pick_seller_no_special_cb=_pick_no_special,
        )
        dialog = UnknownResolverDialog(
            parent=self,
            items=unresolved,
            actions=actions,
            get_label=self._format_seller_item_label,
            title="Неизвестные имена",
            log_manager_v2=self.log_manager_v2,
        )
        dialog.exec()
        result = dialog.get_result()
        stats = ResolverRouter.apply_result(
            result, actions, items=unresolved, logger=self.logger,
        )
        stats["decisions"] = ResolverRouter.build_decisions_from_result(
            result, self._resolver_context_map,
        )
        return stats

    def _format_seller_item_label(self, norm_key: str,
                                  raws: list) -> str:
        """Форматирует лейбл неизвестного имени с контекстом.

        Вход:
            norm_key — нормализованный ключ.
            raws — список сырых строк.
        Выход: "сырое_имя (файл)" / "(лист склада)" / "(файл, лист склада)".

        Роль: показывает пользователю, откуда пришло имя — из файла
              МП или из листа склада.
        """
        contexts = self._resolver_context_map.get(norm_key, set())
        if isinstance(contexts, str):
            contexts = {contexts}
        parts = []
        if "mp" in contexts:
            parts.append("файл")
        if "wh" in contexts:
            parts.append("лист склада")
        suffix = f" ({', '.join(parts)})" if parts else ""
        return f"{raws[0]}{suffix}"

    def _pick_seller_with_special(self, norm_key: str, raws: list,
                                  parent=None) -> str:
        """Выбор продавца с опцией Мусор / Неопознанный / Возвраты.

        Вход:
            norm_key — нормализованный ключ.
            raws — список сырых строк.
            parent — резолвер.

        Выход: имя продавца или спец-значение.
        """
        sellers = (
            self.main_window.sellers_brands_service.get_sellers_objects()
        )
        items = {s.name: s.name for s in sellers}
        extra_items = {
            "garbage": "Мусор",
            "unknown": "Неопознанный",
            "returns": "Возвраты",
        }
        dialog = ObjectPickerDialog(
            parent=parent,
            items=items,
            extra_items=extra_items,
            title="Выбор продавца",
            log_manager_v2=self.log_manager_v2,
        )
        dialog.service_window = self
        dialog.exec()
        selected = dialog.get_selected()
        if selected is None:
            raise ValueError("Продавец не выбран")
        return selected

    def _pick_seller_no_special(self, norm_key: str, raws: list,
                                parent=None) -> str:
        """Выбор продавца без спец-опций (для «Добавить ключ»).

        Вход:
            norm_key — нормализованный ключ.
            raws — список сырых строк.
            parent — резолвер.

        Выход: имя продавца.
        """
        sellers = (
            self.main_window.sellers_brands_service.get_sellers_objects()
        )
        items = {s.name: s.name for s in sellers}
        dialog = ObjectPickerDialog(
            parent=parent,
            items=items,
            extra_items=None,
            title="Выбор продавца",
            log_manager_v2=self.log_manager_v2,
        )
        # Явно: по геометрии — от сервисного окна.
        dialog.service_window = self
        dialog.exec()
        selected = dialog.get_selected()
        if selected is None:
            raise ValueError("Продавец не выбран")
        return selected

    # ============================================================
    # ПРИВАТНЫЕ МЕТОДЫ: ДУБЛИ В ПРОДАЖАХ
    # ============================================================

    def _duplicate_sale_request_keeper(self, kiz: str,
                                       file_to_receiver: dict):
        """Callback от FinalProcessingService: выбрать файл-получатель.

        Вход:
            kiz — 31-символьный КИЗ.
            file_to_receiver — dict[Path, str]: путь → имя получателя.
        Выход:
            Path выбранного файла или None (сервис сделает fallback
            на file_paths[0]).

        Роль: делегирует открытие диалога в UI-поток через
              _run_in_ui_blocking. Из фонового потока прямой показ
              QDialog недопустим.
        """
        return self._run_in_ui_blocking(
            lambda: self._duplicate_open_picker_dialog(
                kiz, file_to_receiver,
            )
        )

    def _duplicate_open_picker_dialog(self, kiz: str,
                                      file_to_receiver: dict):
        """Открывает SaleDuplicatePickerDialog в UI-потоке.

        Вход:
            kiz — 31-символьный КИЗ.
            file_to_receiver — dict[Path, str]: путь → имя получателя.

        Выход:
            Path выбранного файла или None.

        Роль:
            Вызывается из _duplicate_sale_request_keeper через
            lambda + _run_in_ui_blocking — прямой Python-вызов,
            не invokeMethod. @Slot не требуется: сигнатура с двумя
            Python-параметрами всё равно не совпала бы с одним
            Q_ARG. Создаёт диалог, открывает модально через exec(),
            возвращает get_selected_path().
        """
        dialog = SaleDuplicatePickerDialog(
            parent=self,
            kiz=kiz,
            file_to_receiver=file_to_receiver,
            log_manager_v2=self.log_manager_v2,
        )
        dialog.exec()
        return dialog.get_selected_path()

    # ============================================================
    # ПРИВАТНЫЕ МЕТОДЫ: ХУКИ БАЗОВОГО КЛАССА
    # ============================================================

    def _on_target_dir_changed_hook(self) -> None:
        """Сброс кнопок Обработки и Проверки при смене папки.

        Вход: нет.
        Выход: нет.
        Роль: базовый _on_target_dir_changed уже очистил status_log
              и обновил target_dir; здесь — сброс btn_processing
              и btn_data_verification (цвет + setEnabled).
        """
        self.btn_processing.setEnabled(False)
        self.btn_data_verification.setEnabled(False)
        WidgetStyle.apply_button(
            self.btn_data_verification,
            bg_color=(30, 40, 30),
            padding="8px 16px", border_radius=5, border="none",
        )

    def _current_sellers(self) -> list:
        """Возвращает продавцов с восстановленными связями Brand.

        Вход: нет.
        Выход: list[Seller] с заполненным .brands.

        Роль:
            Override базового _current_sellers. Для шага
            «Обработка» нужны продавцы с полной информацией
            о брендах — иначе фильтрация не соберёт маппинг
            «ключ бренда → Brand».
        """
        return (
            self.main_window.sellers_brands_service
            .get_sellers_with_brands()
        )

    # ============================================================
    # ВЗАИМОДЕЙСТВИЕ С ОКНОМ
    # ============================================================

    def cleanup(self) -> None:
        """Сброс списка файлов при закрытии окна.

        Вход: нет.
        Выход: нет.
        Роль: вызывается из базового closeEvent. Очищает list_files.
        """
        self.list_files.clear_files()