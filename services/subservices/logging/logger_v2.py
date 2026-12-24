"""
LoggerV2 — точка отправки сообщений.

Содержит методы для каждого канала: status, info, report, notify,
warning, critical, debug. Каждый метод формирует LogRecordV2
и рассылает его во все handlers; те сами решают, обрабатывать
или нет.
"""

from collections.abc import Callable, Iterable

from .enums import Severity, Channel
from .record_v2 import LogRecordV2


class LoggerV2:
    """Логгер V2.

    Поля:
        _source — идентификатор источника ("Class.module").
        _handlers — список HandlerV2.
        _debug_enabled — включён ли debug-канал.

    Роль: единая точка отправки сообщений. Сервис создаёт
          LoggerV2 через LogManagerV2 и вызывает методы по смыслу:
          status для UI-статуса, report для пошагового журнала и т.д.
    """

    def __init__(self, source: str, handlers: list,
                 debug_enabled: bool = False):
        """Конструктор.

        Вход:
            source — идентификатор источника.
            handlers — список HandlerV2.
            debug_enabled — если True, debug() реально отправляет
                            сообщение; иначе — игнорирует.
        """
        self._source = source
        self._handlers = handlers
        self._debug_enabled = debug_enabled

    # ---------- Публичные методы ----------

    @property
    def channels(self) -> type[Channel]:
        """Предоставляет каналы утилитам без импорта сервисов."""
        return Channel

    def status(self, msg: str) -> None:
        """Краткое статусное сообщение для UI (Channel.STATUS)."""
        self._emit(Severity.LOW, Channel.STATUS, msg)

    def info(self, msg: str) -> None:
        """Сводное сообщение домена (Channel.INFO_LOG)."""
        self._emit(Severity.MEDIUM, Channel.INFO_LOG, msg)

    def report(self, msg: str) -> None:
        """Пошаговое сообщение журнала сервиса (Channel.REPORT)."""
        self._emit(Severity.MEDIUM, Channel.REPORT, msg)

    def notify(self, msg: str) -> None:
        """Всплывающее уведомление (Channel.NOTIFICATION)."""
        self._emit(Severity.LOW, Channel.NOTIFICATION, msg)

    def warning(self, msg: str) -> None:
        """Предупреждение (Channel.WARNING_FILE)."""
        self._emit(Severity.HIGH, Channel.WARNING_FILE, msg)

    def critical(self, msg: str, can_influence: bool = False) -> bool | None:
        """Регистрирует ошибку и при необходимости запрашивает решение.

        Выход:
            При can_influence=False показывает уведомление и возвращает None.
            При True ждёт ответ. Только явное «Да» возвращает True.
        """
        answer = self._emit(
            Severity.CRITICAL, Channel.ERROR_FILE, msg,
            can_influence=can_influence,
        )
        return answer is True if can_influence else None

    def debug(self, msg: str | Callable[[], str]) -> None:
        """Отправляет техническую диагностику в DEBUG_FILE.

        При выключенной отладке переданный форматировщик не вызывается.
        """
        if not self._debug_enabled:
            return

        if callable(msg):
            msg = msg()
        self._emit(Severity.LOW, Channel.DEBUG_FILE, msg)

    def fanout(self, msg: str, *channels: Channel,
               separator: bool = False) -> None:
        """Отправляет одно сообщение в несколько каналов.

        Вход:
            msg — текст сообщения.
            channels — каналы (Channel), порядок сохраняется.
                       Channel.ERROR_FILE не поддерживается:
                       critical требует can_influence и вызывается
                       напрямую.
            separator — оформить сообщение баннером "=" * 20.
                        Действует только для REPORT и INFO_LOG;
                        в STATUS, NOTIFICATION, WARNING_FILE и
                        DEBUG_FILE уходит голый текст. Пустой msg
                        даёт просто линию "=" * 20.

        Роль: единая точка дублирующего логирования — одно и то же
              сообщение в info + report, status + report и т.п.
              На каждый канал создаётся отдельная запись через
              соответствующий метод.
        """
        banner = msg
        if separator:
            divider = "=" * 20
            banner = f"{divider} {msg} {divider}" if msg else divider*2
        for channel in channels:
            text = msg
            if separator and channel in (
                Channel.REPORT, Channel.INFO_LOG,
            ):
                text = banner
            match channel:
                case Channel.STATUS:
                    self.status(text)
                case Channel.INFO_LOG:
                    self.info(text)
                case Channel.REPORT:
                    self.report(text)
                case Channel.NOTIFICATION:
                    self.notify(text)
                case Channel.WARNING_FILE:
                    self.warning(text)
                case Channel.DEBUG_FILE:
                    self.debug(text)

    def line(self, text: str | None, *channels: Channel,
             indent: int = 0) -> None:
        """Пишет строку с отступом, если text не None.

        Вход:
            text — текст строки; None → ничего не делает.
            channels — каналы (Channel), порядок сохраняется.
            indent — отступ в пробелах (по умолчанию 0).

        Роль: адаптер для Stats.result() — None означает «значение
              пустое, строку не выводим».
        """
        if text is None:
            return
        self.fanout(" " * indent + text, *channels)

    def lines(self, texts, *channels: Channel,
              indent: int = 0, title: str | None = None) -> None:
        """Пишет несколько строк одним сообщением.

        Вход:
            texts — iterable строк; None-элементы отбрасываются.
            channels — каналы (Channel), порядок сохраняется.
            indent — отступ в пробелах для каждой строки
                     (title — без отступа).
            title — заголовок блока; печатается, только если есть
                    хотя бы одна строка.

        Роль: единый вывод блока — заголовок + непустые строки;
              пустой блок не печатается.
        """
        rows = [
            " " * indent + text for text in texts if text is not None
        ]
        if not rows:
            return
        if title:
            rows.insert(0, title)
        self.fanout("\n".join(rows), *channels)

    def summary(
            self,
            text: str | None,
            texts: Iterable[str | None],
            *channels: Channel,
            detail_channels: tuple[Channel, ...] | None = None,
            indent: int = 2,
            title: str | None = None,
    ) -> None:
        """Выводит основное сообщение и связанную детализацию.

        Вход:
            text — основное сообщение или None.
            texts — последовательность строк детализации.
                    Элементы None пропускаются.
            channels — каналы основного сообщения.
            detail_channels — отдельные каналы детализации.
                              По умолчанию используются channels.
            indent — отступ строк детализации в пробелах.
            title — необязательный заголовок детализации.

        Роль: согласованный вывод двух самостоятельных записей
              посредством line() и lines(). Отсутствие одной части
              не препятствует выводу другой.
        """
        if detail_channels is None:
            detail_channels = channels

        self.line(text, *channels)
        self.lines(
            texts, *detail_channels,
            indent=indent, title=title,
        )

    # ---------- Внутренние ----------

    def _emit(self, severity: Severity, channel: Channel,
              message: str, can_influence: bool = False) -> bool | None:
        """Формирует LogRecordV2 и рассылает по handlers.

        Вход:
            severity — важность.
            channel — канал.
            message — текст.
            can_influence — ожидать ответ на вопрос при критической ошибке.
        Роль: единая точка рассылки. Handler'ы фильтруют сами.
        """
        record = LogRecordV2(
            severity=severity,
            channel=channel,
            message=message,
            source=self._source,
            can_influence=can_influence,
        )

        answer = None
        for handler in self._handlers:
            if handler._should_handle(record):
                result = handler.emit(record)
                if isinstance(result, bool):
                    answer = result
        return answer
