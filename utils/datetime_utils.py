from datetime import datetime


class DateTimeUtils:
    @staticmethod
    def get_current_datetime_text() -> str:
        now = datetime.now()

        month_names = [
            "", "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
            "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
        ]
        month_str = month_names[now.month]

        day_abbr = {0: "Пн", 1: "Вт", 2: "Ср", 3: "Чт", 4: "Пт", 5: "Сб", 6: "Вс"}
        day_str = f"{now.day} {day_abbr[now.weekday()]}"

        time_str = now.strftime("%H:%M")

        return f"{month_str}\n{day_str}\n{time_str}"

    @staticmethod
    def parse_date_text(text: str) -> str:
        """Разбирает дату из свободного ввода.

        Вход:
            text — `01.12.2026`, `01122026`, `1.2.2026`,
                   `01/12/2026`, `01-12-2026` или пустая строка.

        Выход:
            `01.12.2026` или "" — если дата не распознана.

        Роль:
            Единая точка разбора даты для диалогов и будущего УПД.
            Невалидный ввод не поднимает исключение — возвращает
            пустую строку, чтобы вызывающий код не сохранял дату.
        """
        text = (text or "").strip()
        if not text:
            return ""

        formats = (
            "%d.%m.%Y",
            "%d%m%Y",
            "%d/%m/%Y",
            "%d-%m-%Y",
        )
        for date_format in formats:
            try:
                parsed = datetime.strptime(text, date_format)
                return parsed.strftime("%d.%m.%Y")
            except ValueError:
                continue
        return ""