"""
Диалог распределения BestMark-файла по продавцам.

Содержит KizBySellersDialog — модальный диалог выбора исходного
файла и продавца-получателя. Запускает KizBySellersService в
фоновом потоке, показывает уведомление по завершении.

Роль в программе:
    Открывается из KizBySellersWindow по кнопке «Распределить
    продажи». Продавцы передаются при создании — из
    KizBySellersWindow._current_sellers.
"""

from pathlib import Path
from utils.log_tools.decorators import log_button_action
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout

from ui.base.base_edit_dialog import BaseEditDialog
from ui.factories.factories import (
    ButtonFactory, LabelFactory, DroplistFactory,
    FileDialogFactory, ThreadFactory,
)
from ui.styles import ColorCalculator, WindowStyle
from ui.windows.message_dialog import NotificationDialog
from services.kiz_by_sellers_service import KizBySellersService

class KizBySellersDialog(BaseEditDialog):
    """Модальный диалог распределения BestMark-файла.

    Роль:
        Выбор исходного файла + продавца-получателя. Кнопка
        «Распределить продажи» активируется только когда выбраны
        оба. Запуск сервиса — в фоновом потоке; результат
        показывается уведомлением.

    Атрибуты класса:
        LOGGER_SOURCE, LOGGER_DOMAIN — для создания логгера в
        BaseEditDialog.__init__. Без них self.logger остаётся None
        и debug-сообщения падают.
    """

    LOGGER_SOURCE = "KizBySellersDialog.kiz_by_sellers_dialogs"
    LOGGER_DOMAIN = "sales"

    def __init__(self, parent=None, log_manager_v2=None, sellers=None):
        """Конструктор.

        Вход:
            parent — родительское окно (KizBySellersWindow).
            log_manager_v2 — LogManagerV2 или None.
            sellers — список Seller. None → [].

        Роль: вычисляет bg_color от родителя, сохраняет состояние
              (файл, продавец), вызывает super().
        """
        self._log_manager_v2 = log_manager_v2
        self._sellers = sellers or []
        self._source_file: str | None = None
        self._selected_seller = None

        parent_bg = WindowStyle.resolve_parent_bg(parent, (40, 50, 60))
        self.bg_color = ColorCalculator.derive(
            parent_bg,
            r_fn=lambda r: r + r // 5,
            g_fn=lambda g: g - g // 8,
            b_fn=lambda b: b//2,
            alpha=0.95,
        )

        super().__init__(
            parent=parent,
            title="Распределить продажи",
            bg_color=self.bg_color,
            close_button=True,
            ok_cancel=False,
            draggable=True,
            close_on_click_outside=False,
            modal=True,
            center=True,
            width=250,
            height=180,
            log_manager_v2=log_manager_v2,
        )

        if self.logger:
            self.logger.debug("KizBySellersDialog.__init__: старт")

    # ---------- Сборка содержимого ----------

    def _build_content(self, layout) -> None:
        """Собирает содержимое диалога.

        Вход: layout — QVBoxLayout, созданный setup_dialog_frame.
        Роль: заголовок, строка выбора файла, комбобокс продавцов,
              кнопка запуска (изначально disabled).
        """
        element_bg = ColorCalculator.derive(
            self.bg_color,
            r_fn=lambda r: r - r // 5,
            g_fn=lambda g: g - g // 5,
            b_fn=lambda b: b - b // 5,
            alpha=1.0,
        )

        layout.addWidget(
            LabelFactory.create_header_label(
                self, "Распределить продажи",
            )
        )

        row = QHBoxLayout()
        self._file_btn = ButtonFactory.create_button(
            self, "...", element_bg, fixed_size=(35, 28),
        )
        self._file_btn.clicked.connect(self._on_pick_file)
        row.addWidget(self._file_btn)

        self._file_label = LabelFactory.create_label(
            self, "Файл не выбран",
            bg_color=element_bg,
            alignment=Qt.AlignLeft | Qt.AlignVCenter,
        )
        row.addWidget(self._file_label, stretch=1)
        layout.addLayout(row)

        dropdown_config = {
            "settings": {
                "auto_select_first": False,
                "popup_bg_color": element_bg,
                "popup_border": f"1px solid {ColorCalculator.to_str(ColorCalculator.hover(element_bg))}",
                "item_separators": True,
            },
            "items": [
                {"label": s.name, "data": s} for s in self._sellers
            ]
        }

        self._combo = DroplistFactory.create_dropdown(
            self, config=dropdown_config
        )
        self._combo.selection_changed.connect(self._on_seller_changed)
        layout.addWidget(self._combo)

        self._btn_distribute = ButtonFactory.create_button(
            self, "Распределить продажи", element_bg,
        )
        self._btn_distribute.clicked.connect(self.on_distribute)
        self._btn_distribute.setEnabled(False)
        layout.addWidget(self._btn_distribute)

    # ---------- Обработчики ----------

    def _on_pick_file(self) -> None:
        """Открывает диалог выбора BestMark-файла.

        Роль: стартовая папка — target_dir родительского окна
              (если задан). Обновляет лейбл и состояние кнопки.
        """
        parent_win = self.parent()
        start_dir = (
            parent_win.target_dir
            if parent_win and getattr(parent_win, "target_dir", None)
            else None
        )
        path = FileDialogFactory.open_file_dialog(
            self, "Выберите файл BestMark",
            default_dir=start_dir, filter="Excel (*.xlsx)",
        )
        if not path:
            return
        self._source_file = path
        self._file_label.setText(Path(path).name)
        if self.logger:
            self.logger.debug(f"Выбран файл: {Path(path).name}")
        self._update_button_state()

    def _on_seller_changed(self, selected_seller) -> None:
        """Реакция на выбор продавца в выпадающем списке.

        Вход: selected_seller — объект Seller (или None).
        Роль: сохраняет Seller или None, обновляет кнопку.
        """
        self._selected_seller = selected_seller
        if self.logger:
            if self._selected_seller:
                self.logger.debug(
                    f"Выбран продавец: {self._selected_seller.name}"
                )
            else:
                self.logger.debug("Продавец сброшен")
        self._update_button_state()

    def _update_button_state(self) -> None:
        """Включает кнопку, когда выбраны и файл, и продавец.

        Роль: единая точка пересчёта состояния кнопки. Вызывается
              из обработчиков файла и продавца.
        """
        enabled = (
            bool(self._source_file)
            and self._selected_seller is not None
        )
        self._btn_distribute.setEnabled(enabled)
        if self.logger:
            self.logger.debug(
                f"Кнопка 'Распределить' → {enabled}"
            )

    @log_button_action("btn_distribute", "Ошибка в on_distribute: {e}")
    def on_distribute(self) -> None:
        """Распределение BestMark-файла по продавцам.

        Роль:
            Проверяет выбор файла и продавца, берёт target_dir у
            родительского окна, создаёт KizBySellersService и
            запускает distribute в фоновом потоке. Любое исключение
            до старта потока показывается пользователю явно, а не
            тонет в декораторе.
        """
        if not self._source_file or self._selected_seller is None:
            self._update_button_state()
            return

        parent_win = self.parent()
        target_dir = getattr(parent_win, "target_dir", None)
        if not target_dir:
            NotificationDialog.notify(
                parent=parent_win,
                text=(
                    "Сначала выберите целевую папку в окне "
                    "«Продажи КИЗов»."
                ),
                bg_color=self.bg_color,
                title_text="Нет целевой папки",
            )
            return

        if self.logger:
            self.logger.debug(
                f"on_distribute: продавцов {len(self._sellers)}"
            )

        try:
            service = KizBySellersService(
                self._log_manager_v2, self._sellers,
            )
        except Exception as e:
            if self.logger:
                self.logger.critical(
                    f"on_distribute: не удалось создать сервис: {e}",
                    can_influence=False,
                )
            return

        self._btn_distribute.setEnabled(False)

        try:
            ThreadFactory.run_in_thread(
                target_func=service.distribute,
                args=(
                    target_dir,
                    self._source_file,
                    self._selected_seller,
                ),
                on_finished=self._on_finished,
                error_callback=self._on_error,
            )
        except Exception as e:
            if self.logger:
                self.logger.critical(
                    f"on_distribute: не удалось запустить поток: {e}",
                    can_influence=False,
                )
            NotificationDialog.notify(
                parent=parent_win,
                text=f"Не удалось запустить фоновую задачу: {e}",
                bg_color=self.bg_color,
                title_text="Ошибка",
            )
            self._btn_distribute.setEnabled(True)

    def _on_finished(self, result) -> None:
        """Обработчик успешного завершения фонового потока.

        Вход: result — dict из KizBySellersService.distribute.
        Роль: ok → notify + accept. Иначе → notify об ошибке,
              кнопка снова активна.
        """
        if result.get("status") == "ok":
            NotificationDialog.notify(
                parent=self.parent(),
                text=(
                    f"Распределение завершено. КИЗов записано: "
                    f"{result.get('kiz_written', 0)}"
                ),
                bg_color=self.bg_color,
                title_text="Готово",
            )
            if self.logger:
                self.logger.debug(
                    f"Распределение завершено: {result}"
                )
            self.accept()
        else:
            if self.logger:
                self.logger.debug(
                    f"Распределение вернуло статус: "
                    f"{result.get('status')}, "
                    f"ошибка: {result.get('error')}"
                )
            NotificationDialog.notify(
                parent=self.parent(),
                text=(
                    f"Распределение не выполнено: "
                    f"{result.get('error')}"
                ),
                bg_color=self.bg_color,
                title_text="Ошибка",
            )
            self._btn_distribute.setEnabled(True)

    def _on_error(self, msg) -> None:
        """Обработчик исключения в фоновом потоке.

        Вход: msg — строка исключения (может содержать traceback,
              в зависимости от ThreadFactory).
        Роль: пишет полный текст в лог (CRITICAL, не debug),
              показывает уведомление, разблокирует кнопку.
        """
        if self.logger:
            self.logger.critical(
                f"Ошибка распределения в потоке: {msg}",
                can_influence=False,
            )

        parent = self.parent()
        try:
            NotificationDialog.notify(
                parent=parent,
                text=f"Распределение не выполнено: {msg}",
                bg_color=self.bg_color,
                title_text="Ошибка",
            )
        except Exception as e:
            if self.logger:
                self.logger.critical(
                    f"_on_error: не удалось показать уведомление: {e}",
                    can_influence=False,
                )

        try:
            self._btn_distribute.setEnabled(True)
        except Exception as e:
            if self.logger:
                self.logger.critical(
                    f"_on_error: не удалось разблокировать кнопку: {e}",
                    can_influence=False,
                )