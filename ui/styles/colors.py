"""
Вычисление и преобразование цветов.

Содержит ColorCalculator — единая точка работы с цветами в проекте:
преобразование кортежей в CSS-строки, нормализация к RGBA,
расчёт состояний (hover/pressed/disabled), подбор контрастного
цвета текста, извлечение RGB из разных форматов.

Роль в программе:
    Поглощает методы BaseWidgetFactory.calc_* и ListWidgetFactory._extract_rgb.
    BaseWidgetFactory становится тонкой прослойкой, делегирующей сюда.
"""

from typing import Optional, Tuple


class ColorCalculator:
    """Калькулятор цветов.

    Назначение:
        Единая точка работы с цветами: любой формат (кортеж или
        строка) приводится к RGBA, из него считаются состояния,
        итог сериализуется в CSS-строку.

    Роль в программе:
        Родитель для WidgetStyle (фасад) и источник методов для
        BaseWidgetFactory. Все остальные классы работают с цветами
        только через ColorCalculator.

    Форматы цвета на входе:
        кортеж (r, g, b) — alpha 1.0.
        кортеж (r, g, b, a) — с alpha.
        "#RGB", "#RRGGBB".
        "rgb(r, g, b)", "rgba(r, g, b, a)".
        Имена CSS ("white", "red") не поддерживаются — слишком
        большой справочник. При необходимости вызывающий код
        раскрывает имя сам.
    """

    @staticmethod
    def to_str(color) -> str:
        """Преобразует кортеж цвета в CSS-строку.

        Вход:
            color — кортеж (r, g, b) или (r, g, b, a), либо строка.

        Выход: строка "rgb(...)" / "rgba(...)" или исходная строка.

        Роль: единая точка преобразования кортежей в CSS. Если
              на входе строка — возвращается как есть. Числа
              приводятся к int/float автоматически.
        """
        if isinstance(color, str):
            return color
        if isinstance(color, (tuple, list)):
            if len(color) == 3:
                r, g, b = color
                return f"rgb({int(r)}, {int(g)}, {int(b)})"
            if len(color) == 4:
                r, g, b, a = color
                return f"rgba({int(r)}, {int(g)}, {int(b)}, {float(a)})"
        return str(color)

    @staticmethod
    def to_rgba(color) -> Optional[Tuple[int, int, int, float]]:
        """Нормализует цвет к кортежу (r, g, b, a).

        Вход:
            color — кортеж (r, g, b) или (r, g, b, a), либо строка
                    одного из форматов:
                    "#RGB", "#RRGGBB", "rgb(r, g, b)",
                    "rgba(r, g, b, a)".

        Выход:
            (r, g, b, a) — кортеж целых r, g, b (0–255) и float a (0–1),
            либо None, если распарсить не удалось.

        Роль: единая точка нормализации. Все методы расчёта
              состояний и подбора текста используют её, поэтому
              работают одинаково и с кортежами, и со строками.
        """
        if color is None:
            return None

        # --- Кортеж / список ---
        if isinstance(color, (tuple, list)):
            n = len(color)
            if n == 3:
                try:
                    r, g, b = int(color[0]), int(color[1]), int(color[2])
                except (TypeError, ValueError):
                    return None
                return (r, g, b, 1.0)
            if n == 4:
                try:
                    r, g, b = int(color[0]), int(color[1]), int(color[2])
                    a = float(color[3])
                except (TypeError, ValueError):
                    return None
                return (r, g, b, a)
            return None

        # --- Строка ---
        if isinstance(color, str):
            s = color.strip().lower()

            # "#RGB" / "#RRGGBB"
            if s.startswith("#"):
                s = s[1:]
                if len(s) == 3:
                    try:
                        r = int(s[0] * 2, 16)
                        g = int(s[1] * 2, 16)
                        b = int(s[2] * 2, 16)
                    except ValueError:
                        return None
                    return (r, g, b, 1.0)
                if len(s) == 6:
                    try:
                        r = int(s[0:2], 16)
                        g = int(s[2:4], 16)
                        b = int(s[4:6], 16)
                    except ValueError:
                        return None
                    return (r, g, b, 1.0)
                return None

            # "rgb(...)" / "rgba(...)"
            if s.startswith("rgb"):
                body = s[s.find("(") + 1:s.rfind(")")]
                if not body:
                    return None
                parts = [p.strip() for p in body.split(",")]
                try:
                    if len(parts) == 3:
                        r, g, b = int(parts[0]), int(parts[1]), int(parts[2])
                        return (r, g, b, 1.0)
                    if len(parts) == 4:
                        r, g, b = int(parts[0]), int(parts[1]), int(parts[2])
                        a = float(parts[3])
                        return (r, g, b, a)
                except (ValueError, TypeError):
                    return None
                return None

            return None

        return None

    @staticmethod
    def pack_rgba(r: int, g: int, b: int, a: float):
        """Упаковывает (r, g, b, a) в кортеж для to_str.

        Вход: r, g, b — целые 0–255; a — float 0–1.

        Выход: кортеж из 3 элементов, если a == 1.0, иначе из 4.

        Роль: сохранить формат вывода. Для alpha=1.0 — rgb(...),
              для остальных — rgba(...).
        """
        if a == 1.0:
            return (r, g, b)
        return (r, g, b, a)

    @staticmethod
    def average(color) -> Optional[float]:
        """Возвращает среднее по трём каналам.

        Вход:
            color — кортеж/список/строка.

        Выход:
            float или None, если цвет невалиден.

        Роль:
            Единая точка расчёта avg для text_for, item_text_for,
            element_bg_for и error_color.
        """
        rgba = ColorCalculator.to_rgba(color)
        if rgba is None:
            return None
        r, g, b, _ = rgba
        return (r + g + b) / 3

    @staticmethod
    def is_dark(color, threshold=127) -> tuple[bool, Optional[float]]:
        """Сравнивает среднее с порогом.

        Вход:
            color — кортеж/список/строка.
            threshold — порог, по умолчанию 127.

        Выход:
            (avg < threshold, avg). Второе — None, если цвет
            невалиден.

        Роль:
            Единая точка сравнения «тёмный/светлый». Первое
            значение — True для тёмного фона.
        """
        avg = ColorCalculator.average(color)
        if avg is None:
            return False, None
        return avg < threshold, avg

    @staticmethod
    def _adjust_channels(bg_color, r_fn, g_fn, b_fn, alpha=None):
        """Применяет функции к каналам независимо.

        Вход:
            bg_color — кортеж/строка/None.
            r_fn, g_fn, b_fn — Callable[[int, int], int];
                принимают (channel, avg), возвращают новое
                значение канала.
            alpha — float | None. Если задан — переопределяет
                альфу.

        Выход:
            Кортеж (r, g, b) или (r, g, b, a) через pack_rgba.
            None — если bg_color невалиден.

        Роль:
            Базовый расчёт для _adjust и element_bg_for, где
            делители по каналам разные.
        """
        rgba = ColorCalculator.to_rgba(bg_color)
        if rgba is None:
            return None
        r, g, b, a = rgba
        avg = (r + g + b) // 3
        new_r = ColorCalculator.clamp(r_fn(r, avg))
        new_g = ColorCalculator.clamp(g_fn(g, avg))
        new_b = ColorCalculator.clamp(b_fn(b, avg))
        final_a = alpha if alpha is not None else a
        return ColorCalculator.pack_rgba(new_r, new_g, new_b, final_a)

    @staticmethod
    def _adjust(bg_color, value_fn, alpha=None):
        """Применяет value_fn к каждому каналу цвета.

        Вход:
            bg_color — кортеж/строка/None.
            value_fn — Callable[[int, int], int]; принимает
                       (channel, avg), возвращает новое значение
                       канала.
            alpha — float | None. Если задан — переопределяет
                    4-й элемент.

        Выход:
            Кортеж (r, g, b) или (r, g, b, a) — через pack_rgba.
            None — если bg_color невалиден.

        Роль:
            Единая точка расчёта производных состояний. Раньше
            hover/pressed/disabled делали это независимо и
            по-разному: hover/pressed — по-канально, без avg;
            disabled — через avg, но без нормализации к RGBA.
            Теперь — одна формула в одном месте: нормализация
            через to_rgba, avg по трём каналам, value_fn(c, avg),
            clamp, pack_rgba. Исключений не бросает: невалидный
            вход → None.
        """
        return ColorCalculator._adjust_channels(
            bg_color, value_fn, value_fn, value_fn, alpha,
        )

    @staticmethod
    def hover(bg_color) -> str:
        """Рассчитывает цвет для состояния :hover.

        Вход: bg_color — кортеж или строка.

        Выход: CSS-строка rgb/rgba или "" при невалидном входе.

        Роль: brightness-aware осветление/затемнение.
              avg = (r + g + b) // 3; при avg < 127 (тёмный фон)
              каждый канал сдвигается на +25 (светлее), иначе —
              на -25 (темнее). Раньше решение принималось по
              каждому каналу отдельно (c + 25, если влезает;
              иначе c − 25), из-за чего на светлых фонах получался
              слабый контраст. Теперь направление одно на весь
              цвет — предсказуемо.
        """
        value_fn = lambda c, avg: c + 25 if avg < 127 else c - 25
        adjusted = ColorCalculator._adjust(bg_color, value_fn)
        if adjusted is None:
            return ""
        return ColorCalculator.to_str(adjusted)

    @staticmethod
    def pressed(bg_color) -> str:
        """Рассчитывает цвет для состояния :pressed.

        Вход: bg_color — кортеж или строка.

        Выход: CSS-строка rgb/rgba или "".

        Роль: brightness-aware, инверсно к hover. При avg < 127
              (тёмный фон) — -25 по каналам (темнее), иначе +25
              (светлее). Смена поведения — см. hover.
        """
        value_fn = lambda c, avg: c - 25 if avg < 127 else c + 25
        adjusted = ColorCalculator._adjust(bg_color, value_fn)
        if adjusted is None:
            return ""
        return ColorCalculator.to_str(adjusted)

    @staticmethod
    def disabled(bg_color) -> str:
        """Рассчитывает цвет для состояния :disabled.

        Вход: bg_color — кортеж или строка.

        Выход: CSS-строка rgba или "".

        Роль: «выцветший» вид — каждый канал смещается к среднему
              avg на 1/5 разницы. Формула та же, что была, но
              теперь через _adjust — нормализация входа и
              упаковка alpha=0.8 в одном месте. Alpha принудительна.
        """
        value_fn = lambda c, avg: avg + (c - avg) // 5
        adjusted = ColorCalculator._adjust(bg_color, value_fn, alpha=0.8)
        if adjusted is None:
            return ""
        return ColorCalculator.to_str(adjusted)

    @staticmethod
    def _text_color(bg_color, dark_factor: int,
                    light_factor: int) -> str:
        """Собирает контрастный текст по средней яркости.

        Вход:
            bg_color — фон.
            dark_factor — множитель для тёмного фона.
            light_factor — множитель для светлого фона.

        Выход:
            CSS-строка цвета текста или "#ffffff".

        Роль:
            Общая формула text_for и item_text_for.
        """
        rgba = ColorCalculator.to_rgba(bg_color)
        if rgba is None:
            return "#ffffff"

        r, g, b, _ = rgba
        dark, _avg = ColorCalculator.is_dark((r, g, b))
        if dark:
            edge = 255
            factor = dark_factor
        else:
            edge = 0
            factor = light_factor

        text = (
            ColorCalculator.clamp(
                int(r + (r + edge) * factor // 200)
            ),
            ColorCalculator.clamp(
                int(g + (g + edge) * factor // 200)
            ),
            ColorCalculator.clamp(
                int(b + (b + edge) * factor // 200)
            ),
        )
        return ColorCalculator.to_str(text)

    @staticmethod
    def text_for(bg_color, forced=None, widget=None) -> str:
        """Определяет контрастный цвет текста для фона.

        Вход:
            bg_color — кортеж или строка.
            forced — если задан, возвращается как есть.
            widget — опциональный виджет. Если фон прозрачный,
                     используется для подъёма до эффективного
                     цвета родителя.

        Выход: CSS-цвет текста (#000000 / rgb(...) / rgba(...)).

        Роль: если forced задан — используем его. Иначе, если
              передан widget и alpha фона равна 0, фон резолвится
              через BackgroundResolver. Если фон уже непрозрачный —
              резолв не выполняется. Дальше — стандартная формула
              _text_color.
        """
        if forced is not None:
            return forced

        if widget is not None:
            rgba = ColorCalculator.to_rgba(bg_color)
            if rgba is None or rgba[3] == 0.0:
                try:
                    from ui.styles.bg_resolver import BackgroundResolver
                    resolved = BackgroundResolver.resolve_bg_color(
                        widget, None,
                    )
                except ImportError:
                    resolved = None
                if resolved is not None:
                    bg_color = resolved

        return ColorCalculator._text_color(bg_color, 80, -140)

    @staticmethod
    def item_text_for(bg_color, extra_contrast=0) -> str:
        """Цвет текста для элементов списка — светлее/темнее фона на 50%.

        Вход:
            bg_color — кортеж/список (3 или 4 элемента) или строка
                       любого формата, поддерживаемого to_rgba.

        Выход:
            CSS-строка цвета текста. При невалидном входе —
            fallback "#ffffff" (как у text_for).

        Роль:
            Формула отличается от text_for (там — «инверсия по
            яркости» через целевое значение + по-канальное
            смещение). Здесь — простая арифметика:
                avg = (r + g + b) // 3.
                Тёмный фон (avg < 127) → clamp(c + c // 2) — светлее.
                Светлый фон (avg >= 127) → clamp(c // 2) — темнее.
            Применяется к элементам выпадающих списков
            (QComboBox QAbstractItemView), где нужен «мягкий»
            контраст к подложке, а не инверсия.

        REPLACE: новый метод — расширение API для apply_combo_box.
        """
        extra = max(0, int(extra_contrast))
        return ColorCalculator._text_color(
            bg_color, 100 + extra, -(100 + extra),
        )

    @staticmethod
    def element_bg_for(bg_color, r_div: int = 1, g_div: int = 1,
                       b_div: int = 1, divisor: int = 8) -> tuple:
        """Производный цвет элемента от фона родителя.

        Вход:
            bg_color — кортеж/список/строка или None.
            r_div, g_div, b_div — множители (доли) для каналов.
            divisor — делитель (по умолчанию 8, что дает 1/8).

        Выход:
            Кортеж (r, g, b) при a == 1.0 либо (r, g, b, a) —
            через pack_rgba.

        Роль:
            Формула:
                rgba = to_rgba(bg_color);
                avg = (r + g + b) // 3;
                edge = 255 if avg < 127 else 0;
                sign = 1 if avg < 127 else -1;
                c' = clamp(c + (c + edge) * sign * div // divisor).
            На тёмном фоне каждый канал движется к белому. На светлом —
            к чёрному. Если передать r_div=2, divisor=10, канал
            сдвинется на 2/10 дистанции.
            При невалидном входе — fallback (63, 63, 63, 1.0).
        """
        rgba = ColorCalculator.to_rgba(bg_color)
        if rgba is None:
            return (63, 63, 63, 1.0)

        r, g, b, _a = rgba
        dark, _avg = ColorCalculator.is_dark((r, g, b))

        edge = 255 if dark else 0
        sign = 1 if dark else -1

        def make_fn(div: int):
            def fn(channel, avg):
                return channel + (channel + edge) * sign * div // divisor

            return fn

        adjusted = ColorCalculator._adjust_channels(
            bg_color,
            make_fn(r_div),
            make_fn(g_div),
            make_fn(b_div),
        )
        if adjusted is None:
            return (63, 63, 63, 1.0)
        return adjusted

    @staticmethod
    def error_color(bg_color):
        """Вычисляет цвет рамки ошибки от фона.

        Вход:
            bg_color — фон (кортеж или строка).

        Выход:
            Кортеж через pack_rgba или None, если вход невалиден.

        Роль:
            Красноватый оттенок от фона:
                avg = (r + g + b) / 3;
                new_r = clamp(avg * 1.3);
                new_g = clamp(avg * 0.7);
                new_b = clamp(avg * 0.7).
            Alpha сохраняется. Применяется в WidgetStyle.apply_checkbox.
        """
        rgba = ColorCalculator.to_rgba(bg_color)
        if rgba is None:
            return None
        r, g, b, a = rgba
        avg = int((r + g + b) / 3)
        new_r = ColorCalculator.clamp(avg * 1.3)
        new_g = ColorCalculator.clamp(avg * 0.7)
        new_b = ColorCalculator.clamp(avg * 0.7)
        return ColorCalculator.pack_rgba(new_r, new_g, new_b, a)

    @staticmethod
    def action_bg(action_name: str, bg_color) -> tuple:
        """Вычисляет фон для кнопки действия от базового фона.

        Вход:
            action_name — тип действия.
            bg_color — базовый фон.

        Выход: кортеж цвета.
        """
        if action_name in ("delete", "close"):
            res = ColorCalculator.error_color(bg_color)
            return res if res is not None else (63, 63, 63, 1.0)

        match action_name:
            case "start":
                return ColorCalculator.element_bg_for(
                    bg_color, r_div=1, g_div=2, b_div=2, divisor=10
                )
            case "stop":
                return ColorCalculator.element_bg_for(
                    bg_color, r_div=2, g_div=2, b_div=1, divisor=10
                )
            case "complete":
                return ColorCalculator.element_bg_for(
                    bg_color, r_div=1, g_div=3, b_div=1, divisor=10
                )
            case "edit":
                return ColorCalculator.element_bg_for(
                    bg_color, r_div=2, g_div=1, b_div=2, divisor=10
                )
            case "restore":
                return ColorCalculator.element_bg_for(
                    bg_color, r_div=1, g_div=1, b_div=3, divisor=10
                )
            case _:
                return ColorCalculator.element_bg_for(bg_color)

    @staticmethod
    def extract_rgb(color) -> Tuple[int, int, int]:
        """Извлекает (r, g, b) из разных форматов цвета.

        Вход: color — кортеж или строка.
        Выход: (r, g, b) — целые. Fallback (25, 25, 45) при
               невалидном входе.

        Роль: используется для расчёта скроллбара. Alpha
              отбрасывается — для скроллбаров она задаётся
              отдельно.
        """
        rgba = ColorCalculator.to_rgba(color)
        if rgba is None:
            return 25, 25, 45
        r, g, b, _ = rgba
        return r, g, b

    @staticmethod
    def clamp(v: int) -> int:
        """Ограничивает значение каналом цвета 0..255.

        Вход: v — число (может быть float).
        Выход: int в [0, 255].

        Роль:
            Единая точка ограничения канала. Заменяет локальные
            def clamp(v) в ScrollbarStyle.palette,
            StatusLog._calc_border, MessageDialog._calc_*.
        """
        return max(0, min(255, int(v)))

    @staticmethod
    def shift_from_peak(color, inverse: bool = False,
                        percent: int = 10) -> tuple:
        """Сдвигает каналы на процент от максимального канала.

        Вход:
            color — кортеж (r, g, b) или (r, g, b, a) либо строка.
            inverse — True меняет направление сдвига.
            percent — процент от максимального канала.

        Выход:
            Кортеж с сохранённой alpha.

        Роль:
            Единая формула цветовой схемы CompositeTable:
                shift = int(max(r, g, b) * percent / 100);
                тёмный фон — прибавляем shift;
                светлый фон — вычитаем shift;
                inverse переключает направление.
        """
        rgba = ColorCalculator.to_rgba(color)
        if rgba is None:
            return (0, 0, 0)

        r, g, b, alpha = rgba
        shift = int(max(r, g, b) * percent / 100)
        dark, _avg = ColorCalculator.is_dark((r, g, b))

        direction = 1 if dark else -1
        if inverse:
            direction = -direction

        new_r = ColorCalculator.clamp(r + shift * direction)
        new_g = ColorCalculator.clamp(g + shift * direction)
        new_b = ColorCalculator.clamp(b + shift * direction)

        return ColorCalculator.pack_rgba(new_r, new_g, new_b, alpha)

    @staticmethod
    def derive(base: tuple, r_fn, g_fn, b_fn, alpha=0.95) -> tuple:
        """Строит производный цвет от базового по функциям каналов.

        Вход:
            base — кортеж (r, g, b) или (r, g, b, a). Берутся
                   первые три канала.
            r_fn, g_fn, b_fn — callable(channel) -> число. Каждая
                               применяется к соответствующему
                               каналу.
            alpha — опциональная альфа (0..1). Если задана —
                    результат становится 4-элементным кортежем
                    (r, g, b, alpha). Если None — 3-элементным
                    (r, g, b) для rgb(...).

        Выход:
            Кортеж (r', g', b') или (r', g', b', alpha).

        Роль:
            Единая точка вычисления производных цветов от фона —
            например, BG_COLOR окон (SellsFBSWindow, ReturnsWindow,
            CompareWindow). Для окон альфа задаётся явно: без неё
            центральный виджет получает rgb(...) и Qt показывает
            окно прозрачнее, чем задумано.

        REPLACE: добавлен параметр alpha. Без него поведение
        прежнее — 3-элементный кортеж.
        """
        r, g, b = base[:3]
        rgb = (
            ColorCalculator.clamp(r_fn(r)),
            ColorCalculator.clamp(g_fn(g)),
            ColorCalculator.clamp(b_fn(b)),
        )
        if alpha is not None:
            return (*rgb, alpha)
        return rgb