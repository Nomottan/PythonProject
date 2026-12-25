"""
Утилиты обработки кодов идентификации товаров.

Роль в программе:
    Очистка и нормализация КИЗов, преобразование полного
    представления в формат хранения, извлечение GTIN
    и идентификатора, обработка вхождений и поиск дублей.

    Поддерживает опциональную статистику очистки
    и диагностическое логирование.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

from models.kiz_models import KizProcessingData
from utils.text_utils import TextUtils


class KizUtils:
    """Утилиты для работы с КИЗами.

    Для чтения отчётов принимает обработчик счётчиков on_count.
    При его наличии глобальная сессия возвратов и импорта не меняется.
    """

    @classmethod
    def _count(cls, on_count, name, delta=1):
        """Направляет событие в переданный счётчик либо активную сессию."""
        if on_count is not None:
            on_count(name, delta)
        elif cls._stats_enabled:
            cls._stats[name] += delta

    _stats_enabled: bool = False
    _stats: dict = {}
    _KIZ_START_PATTERN = re.compile(r'01\d{14}21')
    _STORAGE_KIZ_PATTERN = re.compile(r'^01\d{14}21[\x20-\x7e]{13}$')

    @classmethod
    def start_stats(cls) -> None:
        """Начинает сессию сбора статистики.

        Вход: нет.
        Выход: нет.

        Роль: сервис вызывает перед циклом обработки КИЗов. Все
              последующие вызовы clean_kiz_full/clean_kiz_for_storage
              инкрементят счётчики. Предыдущая статистика обнуляется.
        """
        cls._stats_enabled = True
        cls._stats = {
            "dropped_short": 0,
            "dropped_no_01": 0,
            "dropped_mask": 0,
            "transliterated": 0,
            "processed": 0,
        }

    @classmethod
    def pop_stats(cls) -> dict:
        """Возвращает накопленную статистику и выключает сбор.

        Вход: нет.
        Выход: dict с ключами dropped_short, dropped_no_01,
               dropped_mask, transliterated, processed.

        Роль: сервис вызывает после цикла и логирует итог на уровне INFO.
              После вызова счётчики дальше не инкрементятся.
        """
        result = dict(cls._stats)
        cls._stats_enabled = False
        return result

    @staticmethod
    def _validate_length(raw, logger=None, on_count=None):
        """Проверяет и нормализует вход clean_kiz_full.

        Вход:
            raw — любое значение из ячейки Excel.
            logger — LoggerV2 или None (для debug отброса).

        Выход:
            None — если raw пуст или после str(raw).strip() длина < 31.
            Иначе — очищенная строка (после strip).

        Роль: первый шаг конвейера. При отбросе — счётчик
              dropped_short и logger.debug.
        """
        if not raw:
            return None
        cleaned = str(raw).strip()
        if len(cleaned) < 31:
            KizUtils._count(on_count, "dropped_short", 1)
            if logger is not None:
                logger.debug(
                    f"КИЗ отброшен: короче 31 символа "
                    f"({len(cleaned)}): {cleaned[:30]}..."
                )
            return None
        return cleaned

    @staticmethod
    def _strip_control_chars(text):
        """Удаляет XML-представления и управляющие символы.

        Вход: text — строка после _validate_length.
        Выход: строка без _x001D_/_x001d_ и без символов ASCII < 32.
        """
        cleaned = re.sub(r'_x001[dD]_', '', text)
        return ''.join(ch for ch in cleaned if ord(ch) >= 32)

    @staticmethod
    def _split_glued(text):
        """Расщепляет слипшиеся КИЗы в одной строке.

        Вход: text — строка после _strip_control_chars.
        Выход: list[str] фрагментов.

        Роль: находит все вхождения _KIZ_START_PATTERN через
              finditer. Если матчей нет — [text]. Иначе — фрагменты
              между стартами: text[starts[i]:starts[i+1]] для всех,
              кроме последнего, и text[starts[-1]:]. Префикс до
              первого матча отбрасывается.
        """
        matches = list(KizUtils._KIZ_START_PATTERN.finditer(text))
        if not matches:
            return [text]
        starts = [m.start() for m in matches]
        fragments = []
        for i in range(len(starts) - 1):
            fragments.append(text[starts[i]:starts[i + 1]])
        fragments.append(text[starts[-1]:])
        return fragments

    @classmethod
    def _process_fragment(cls, frag, logger, on_count=None):
        """Обрабатывает один фрагмент слипшейся строки.

        Вход: frag — фрагмент; logger — LoggerV2 или None.
        Выход: очищенный КИЗ (≥ 31) или None, если отброшен.

        Роль: проверка «01», сдвиг до валидного «01», транслитерация
              кириллицы, финальная очистка непечатаемых символов.
              Каждый отброс — счётчик + logger.debug.
        """
        if not frag.startswith("01"):
            pos_01 = frag.find("01")
            if pos_01 != -1 and len(frag) - pos_01 >= 31:
                frag = frag[pos_01:]
            else:
                KizUtils._count(on_count, "dropped_no_01", 1)
                if logger is not None:
                    logger.debug(
                        f"КИЗ отброшен: не начинается с 01 и нет "
                        f"валидного '01' внутри: {frag[:30]}..."
                    )
                return None
        if len(frag) < 31:
            KizUtils._count(on_count, "dropped_short", 1)
            if logger is not None:
                logger.debug(
                    f"КИЗ отброшен: фрагмент короче 31: {frag[:30]}..."
                )
            return None
        if TextUtils.is_cyrillic(frag):
            KizUtils._count(on_count, "transliterated", 1)
            if logger is not None:
                logger.debug(
                    f"КИЗ транслитерирован: {frag[:30]}..."
                )
            frag = TextUtils.keyboard_translit(frag)

        cleaned_frag = ''.join(
            ch for ch in frag if 32 <= ord(ch) <= 126
        )
        if len(cleaned_frag) < 31:
            KizUtils._count(on_count, "dropped_short", 1)
            if logger is not None:
                logger.debug(
                    f"КИЗ отброшен после очистки непечатаемых "
                    f"символов: {cleaned_frag[:30]}..."
                )
            return None
        return cleaned_frag

    @staticmethod
    def clean_kiz_full(
            raw: str,
            logger=None,
            *,
            on_count=None,
            split_glued: bool = True,
    ) -> list[str]:
        """Очищает КИЗы с сохранением полного представления.

        Вход:
            on_count — обработчик (имя счётчика, приращение) либо None.
            raw — исходная строка КИЗа.
            logger — опциональный логгер для диагностики.
            split_glued — выполнять разделение склеенных КИЗов.
                          По умолчанию включено.

        Выход:
            Список очищенных полных КИЗов без обрезания.
            Пустой список, если очистка не дала результатов.

        Роль:
            Последовательная проверка длины, удаление
            управляющих символов, опциональное разделение
            склеенных КИЗов и обработка каждого фрагмента.
        """
        cleaned = KizUtils._validate_length(raw, logger=logger, on_count=on_count)
        if cleaned is None:
            return []

        stripped = KizUtils._strip_control_chars(cleaned)
        fragments = (
            KizUtils._split_glued(stripped)
            if split_glued else (stripped,)
        )

        result = []
        for frag in fragments:
            processed = KizUtils._process_fragment(frag, logger, on_count)
            if processed is not None:
                result.append(processed)

        KizUtils._count(on_count, "processed", len(result))

        return result

    @staticmethod
    def extract_storage_kiz(
            full_kiz: str,
            logger=None, *, on_count=None,
    ) -> str | None:
        """Извлекает короткое представление очищенного КИЗа.

        Вход:
            on_count — обработчик (имя счётчика, приращение) либо None.
            full_kiz — предварительно очищенный КИЗ.
            logger — опциональный логгер для диагностики.

        Выход:
            Валидный 31-символьный КИЗ или None
            при несоответствии маске хранения.

        Роль:
            Получение идентификатора КИЗа без повторной
            нормализации, разделения и транслитерации.
            При несоответствии маске обновляет dropped_mask
            и передаёт диагностическое сообщение в debug.
        """
        storage_kiz = full_kiz[:31]

        if not KizUtils.is_valid_storage_kiz(storage_kiz):
            KizUtils._count(on_count, "dropped_mask", 1)

            if logger is not None:
                logger.debug(
                    f"КИЗ отброшен по маске: {storage_kiz}"
                )

            return None

        return storage_kiz

    @staticmethod
    def clean_kiz_pairs(
            raw: str,
            logger=None,
            *,
            on_count=None,
            split_glued: bool = False,
    ) -> Iterator[tuple[str, str]]:
        """Формирует связанные представления очищенных КИЗов.

        Вход:
            on_count — обработчик (имя счётчика, приращение) либо None.
            raw — исходная строка КИЗа.
            logger — опциональный логгер для диагностики.
            split_glued — разделять склеенные КИЗы.
                          По умолчанию ожидается один КИЗ.

        Выход:
            Итератор пар (storage_kiz, full_kiz).
            Пары с невалидным коротким представлением
            пропускаются.

        Роль:
            Однократная нормализация исходных данных
            с сохранением соответствия короткого и полного
            представлений каждого КИЗа.
        """
        full_list = KizUtils.clean_kiz_full(
            raw, logger=logger, split_glued=split_glued, on_count=on_count,
        )

        for full_kiz in full_list:
            storage_kiz = KizUtils.extract_storage_kiz(
                full_kiz, logger=logger, on_count=on_count,
            )
            if storage_kiz is not None:
                yield storage_kiz, full_kiz

    @classmethod
    def iter_storage_kizs(
            cls,
            items,
            logger=None,
            *,
            split_glued=False,
            on_count=None,
    ) -> Iterator[str]:
        """Последовательно выдаёт короткие КИЗы из значений коллекции.

        Вход:
            items — исходные строки или значения ячеек.
            split_glued — разделять склеенные КИЗы.
            logger, on_count — диагностика и учёт очистки в clean_kiz_pairs().

        Выход:
            Итератор корректных КИЗов в порядке появления, включая повторы.
        """
        for raw in items:
            if raw is None:
                continue
            for short, _ in cls.clean_kiz_pairs(
                raw, logger=logger, split_glued=split_glued, on_count=on_count,
            ):
                yield short

    @classmethod
    def first_storage_kiz(
            cls,
            raw,
            *,
            logger=None,
            split_glued: bool = False,
            on_count=None,
    ) -> str | None:
        """Возвращает первый корректный короткий КИЗ либо None.

        Вход:
            raw — значение ячейки или строка.
            split_glued — разделять склеенные КИЗы перед выбором первого.
            logger, on_count — диагностика и учёт очистки в clean_kiz_pairs().
        """
        for short, _ in cls.clean_kiz_pairs(
            raw, logger=logger, split_glued=split_glued, on_count=on_count,
        ):
            return short
        return None

    @staticmethod
    def clean_kiz_for_storage(
            raw: str,
            logger=None,
            *,
            split_glued: bool = True,
    ) -> list[str]:
        """Очищает КИЗы и приводит к формату хранения.

        Вход:
            raw — исходная строка КИЗа.
            logger — опциональный логгер для диагностики.
            split_glued — разделять склеенные КИЗы.
                          По умолчанию включено.

        Выход: список валидных 31-символьных КИЗов.

        Роль: получение коротких представлений через
              clean_kiz_full() и extract_storage_kiz()
              без формирования промежуточных пар.
        """
        full_list = KizUtils.clean_kiz_full(
            raw, logger=logger, split_glued=split_glued,
        )

        result = []
        for full_kiz in full_list:
            storage_kiz = KizUtils.extract_storage_kiz(
                full_kiz, logger=logger,
            )
            if storage_kiz is not None:
                result.append(storage_kiz)

        return result

    @staticmethod
    def clean_manual_kizs(raw, existing=None):
        """Очищает ручной ввод КИЗов для диалога.

        Вход:
            raw — текст правого поля. Может содержать несколько
                  строк и слипшиеся КИЗы.
            existing — уже принятые КИЗы (левое поле). Дубликаты
                       относительно них не возвращаются.

        Выход:
            (valid, invalid):
                valid — новые уникальные 31-символьные КИЗы.
                invalid — строки, из которых не удалось получить
                          ни одного валидного КИЗа.

        Роль:
            Единая точка разбора ручного ввода. Кириллица
            транслитерируется внутри clean_kiz_for_storage.
            Дубликаты внутри ввода и относительно existing
            отбрасываются. Строка считается обработанной, если
            clean_kiz_for_storage вернул хотя бы один КИЗ.
        """
        text = str(raw or "").strip()
        if not text:
            return [], []

        known = set(existing or ())
        valid = []
        invalid = []

        for line in text.splitlines():
            candidate = line.strip()
            if not candidate:
                continue

            cleaned = KizUtils.clean_kiz_for_storage(candidate)
            if not cleaned:
                invalid.append(candidate)
                continue

            for kiz in cleaned:
                if kiz in known:
                    continue
                known.add(kiz)
                valid.append(kiz)

        return valid, invalid

    @staticmethod
    def is_valid_storage_kiz(kiz: str) -> bool:
        """Проверяет 31-символьный КИЗ по маске хранения.

        Вход:
            kiz — строка КИЗа.

        Выход:
            True — если строка ровно 31 символ и соответствует
            шаблону: «01» + 14 цифр GTIN + «21» + 13 печатных
            ASCII-символов.

        Роль: единая точка проверки формата, пригодного для
              used_kiz.json. Не логирует и не зависит от _stats.
        """
        if not kiz:
            return False
        return KizUtils._STORAGE_KIZ_PATTERN.match(kiz) is not None

    @staticmethod
    def parse_storage_kiz(kiz: str) -> Optional[tuple[str, str]]:
        """Разбирает валидный 31-символьный КИЗ на GTIN и ID.

        Вход:
            kiz — строка КИЗа.

        Выход:
            (gtin, identifier) — 14-символьный GTIN и 13-символьный
            идентификатор; None, если КИЗ не проходит маску.

        Роль: единая точка разбора для новой схемы хранения
              {GTIN: {ID: запись}}.
        """
        if not KizUtils.is_valid_storage_kiz(kiz):
            return None
        return kiz[2:16], kiz[18:31]

    @staticmethod
    def build_storage_kiz(gtin: str, identifier: str) -> str:
        """Собирает 31-символьный КИЗ из GTIN и ID.

        Вход:
            gtin — 14-символьный GTIN.
            identifier — 13-символьный идентификатор.

        Выход:
            строка «01» + gtin + «21» + identifier.

        Роль: обратная операция к parse_storage_kiz. Проверку
              длины и допустимых символов выполняет вызывающий код.
        """
        return f"01{gtin}21{identifier}"

    @staticmethod
    def extract_gtin(kiz: str) -> str:
        """Извлекает GTIN из полного КИЗа.

        Вход: kiz — строка КИЗа.
        Выход: 14-символьная подстрока GTIN (позиции 2..15
               включительно) или "" при пустом входе / длине < 16.

        Роль:
            Единая точка извлечения GTIN. Заменяет прямые срезы
            kiz[2:16] в вызывающем коде. Не логирует, не зависит
            от _stats.
        """
        if not kiz or len(kiz) < 16:
            return ""
        return kiz[2:16]

    @staticmethod
    def merge_processing_data(
            current: KizProcessingData,
            incoming: KizProcessingData,
            *,
            priority_status: str | None = None,
            priority_reason: str | None = None,
    ) -> None:
        """Дополняет данные одного КИЗа сведениями из следующего вхождения.

        Роль:
            Разные продавцы образуют конфликт. Для остальных полей сохраняется
            первое заполненное значение с учётом заданных приоритетов.
        """
        if (current.seller is not None and incoming.seller is not None
                and current.seller != incoming.seller):
            current.conflict = True
            return

        current.conflict |= incoming.conflict
        if current.seller is None:
            current.seller = incoming.seller
        if not current.brand:
            current.brand = incoming.brand
        if current.status is None or (
                priority_status is not None and incoming.status == priority_status
        ):
            current.status = incoming.status
        if current.exclusion_reason is None or (
                priority_reason is not None and incoming.exclusion_reason == priority_reason
        ):
            current.exclusion_reason = incoming.exclusion_reason

    @classmethod
    def merge_processing(
            cls,
            target: dict[str, KizProcessingData],
            source: dict[str, KizProcessingData],
            *,
            allowed_keys=None,
            priority_status: str | None = None,
            priority_reason: str | None = None,
    ) -> None:
        """Объединяет результаты источников в target без копирования моделей.

        Вход:
            allowed_keys — допустимые ключи либо None для всех записей.
            priority_status, priority_reason — приоритеты при повторе КИЗа.
        """
        for kiz, data in source.items():
            if allowed_keys is not None and kiz not in allowed_keys:
                continue
            current = target.get(kiz)
            if current is None:
                target[kiz] = data
                continue
            cls.merge_processing_data(
                current, data,
                priority_status=priority_status,
                priority_reason=priority_reason,
            )

    @staticmethod
    def iter_eligible(
            data: dict[str, KizProcessingData],
            *, sellers=None, statuses=None,
    ) -> Iterator[tuple[str, KizProcessingData]]:
        """Выдаёт пары КИЗ и результат без конфликтов и причин исключения.

        Вход:
            sellers, statuses — допустимые продавцы и статусы либо None.
        """
        for kiz, item in data.items():
            if item.conflict or item.exclusion_reason is not None:
                continue
            if sellers is not None and item.seller not in sellers:
                continue
            if statuses is not None and item.status not in statuses:
                continue
            yield kiz, item

    @staticmethod
    def collect_processing_stats(
            data: dict[str, KizProcessingData], stats, reason_keys, logger=None,
            *, status_keys=None, conflict_message=None,
    ) -> None:
        """Учитывает каждую причину один раз и выводит детализацию при наличии логгера.

        Вход:
            reason_keys — соответствие причин исключения счётчикам Stats.
            status_keys — необязательные счётчики статусов допустимых КИЗов.
            conflict_message — шаблон предупреждения с полем {kiz}.
        """
        for kiz, item in data.items():
            if item.conflict:
                if logger is not None and conflict_message:
                    logger.warning(conflict_message.format(kiz=kiz))
                continue
            reason = item.exclusion_reason
            if reason is not None:
                stats.inc(reason_keys[reason])
                if logger is not None:
                    seller = item.seller or "продавец неизвестен"
                    logger.report(f"{seller} · {kiz} · исключён из очереди · {reason}")
            elif status_keys and item.status in status_keys:
                stats.inc(status_keys[item.status])

    @staticmethod
    def filter_for_removal(kiz_brands, brands, logger=None):
        """Отбирает КИЗы, чей бренд помечен requires_saving=False.

        Вход:
            kiz_brands — последовательность пар (КИЗ, исходное название бренда).
            brands — бренды в порядке приоритета при совпадении ключей.
            logger — LoggerV2 или None.

        Выход:
            (to_delete, stats, brands_unknown):
                to_delete — set[str]: КИЗы с requires_saving is False.
                stats — dict со статистикой.
                brands_unknown — dict[str, list[str]]:
                        {очищенный_ключ: [сырая_1, сырая_2, ...]}.

        Роль:
            Использует агрессивную нормализацию (без пунктуации).
            Поиск идет по принципу: ключ бренда должен полностью
            входить в искомую строку. Если не опознан, сырые данные
            передаются в brands_unknown для UI-резолвера.
        """
        to_delete: set = set()
        stats = {
            "total": 0,
            "empty_brand": 0,
            "unknown_brand": 0,
            "recognized": 0,
            "unique_recognized": 0,
            "saved": 0,
            "deleted": 0,
            "top_deleted": [],
        }
        top_deleted: dict = {}
        brands_unknown: dict = {}
        recognized_brands: set = set()

        # Строим маппинг агрессивно нормализованных ключей
        clean_mapping = {}
        for brand in brands:
            for key in brand.get_all_keys():
                ck = TextUtils.normalize_for_brand_matching(key)
                if not ck:
                    continue
                first = clean_mapping.setdefault(ck, brand)
                if first is not brand and logger is not None:
                    logger.warning(
                        f"Ключ '{key}' уже привязан к объекту "
                        f"'{first}'. Игнорируем дубликат у '{brand}'."
                    )

        # Сортируем ключи по убыванию длины, чтобы самое длинное
        # совпадение (например, "nike air") имело приоритет над коротким ("nike")
        sorted_clean_keys = sorted(clean_mapping.keys(), key=len, reverse=True)

        for kiz, raw_brand in kiz_brands:
            stats["total"] += 1
            if not raw_brand:
                stats["empty_brand"] += 1
                continue

            # Агрессивно нормализуем искомую строку
            clean_search = TextUtils.normalize_for_brand_matching(raw_brand)
            if not clean_search:
                stats["empty_brand"] += 1
                continue

            brand = None

            # 1. Ищем точное совпадение по агрессивной нормализации
            if clean_search in clean_mapping:
                brand = clean_mapping[clean_search]
            else:
                # 2. Ищем вхождение ключа в искомую строку
                for ck in sorted_clean_keys:
                    if ck in clean_search:
                        brand = clean_mapping[ck]
                        break

            if brand is None:
                stats["unknown_brand"] += 1
                # Группируем по clean_search, чтобы "Nike" и "NIKE" не спамили
                bucket = brands_unknown.setdefault(clean_search, [])
                if raw_brand not in bucket:
                    bucket.append(raw_brand)
                if logger is not None:
                    logger.debug(
                        f"КИЗ {kiz} → бренд '{raw_brand}' (норм: '{clean_search}') → "
                        f"Brand не найден"
                    )
                continue

            stats["recognized"] += 1
            recognized_brands.add(brand.name)

            if brand.requires_saving is False:
                to_delete.add(kiz)
                stats["deleted"] += 1
                top_deleted[brand.name] = (
                        top_deleted.get(brand.name, 0) + 1
                )
                if logger is not None:
                    logger.debug(
                        f"КИЗ {kiz} → бренд '{raw_brand}' → "
                        f"Brand {brand.name} → удалён"
                    )
            else:
                stats["saved"] += 1
                if logger is not None:
                    logger.debug(
                        f"КИЗ {kiz} → бренд '{raw_brand}' → "
                        f"Brand {brand.name} → сохранён"
                    )

        stats["unique_recognized"] = len(recognized_brands)
        stats["top_deleted"] = sorted(
            top_deleted.items(), key=lambda x: -x[1],
        )[:10]

        return to_delete, stats, brands_unknown

@dataclass(slots=True)
class ChosenKiz:
    """Выбранное вхождение с ценой из той же строки и числом повторов."""

    full_kiz: str
    sale_date: date | None
    price: float | None
    skipped_dup_count: int


class KizOccurrences:
    """Группы вхождений по короткому КИЗу в пределах одного файла."""

    def __init__(self):
        """Создаёт пустой индекс вхождений."""
        self._entries = {}

    def add(self, storage_kiz, full_kiz, sale_date: date | None, price=None):
        """Сохраняет полное представление, календарную дату и цену вместе."""
        self._entries.setdefault(storage_kiz, []).append((full_kiz, sale_date, price))

    def pick_latest(self, storage_kiz: str) -> ChosenKiz | None:
        """Выбирает позднюю дату, затем длинный КИЗ, при равенстве первую строку."""
        entries = self._entries.get(storage_kiz)
        if not entries:
            return None
        full, day, price = max(
            entries, key=lambda entry: (entry[1] or date.min, len(entry[0])),
        )
        return ChosenKiz(full, day, price, len(entries) - 1)

    def __iter__(self):
        """Обходит короткие КИЗы в порядке появления."""
        return iter(self._entries)

    def __len__(self):
        """Возвращает число уникальных коротких КИЗов."""
        return len(self._entries)


class KizDuplicatesFinder:
    """Поиск дублей КИЗов в файлах продаж.

    Роль:
        Единая точка анализа папки «Продажи». Возвращает два
        независимых результата: дубли внутри одного файла и
        КИЗы, встречающиеся в нескольких файлах. Без состояния —
        все методы @staticmethod.
    """

    @staticmethod
    def find(sales_dir, logger, *, row_counts=None) -> tuple:
        """Находит внутрифайловые и межфайловые дубли КИЗов.

        Вход:
            sales_dir — Path к папке «Продажи».
            row_counts — выходной словарь числа строк с КИЗом по файлам.
                         None вместо числа обозначает ошибку открытия.
            logger — LoggerV2 или None.

        Выход:
            (intra_file, inter_file):
                intra_file — dict[Path, dict[str, int]]:
                    только файлы, где хотя бы один КИЗ встречается
                    ≥ 2 раз. Значение — {kiz: count}, count > 1.
                inter_file — dict[str, list[Path]]:
                    только КИЗы, встречающиеся в ≥ 2 файлах.
                    Порядок ключей — по первому обнаружению.
                    Порядок путей внутри значения — по обходу файлов.

        Роль:
            Обходит sales_dir.glob("*.xlsx") в отсортированном
            порядке (детерминизм), читает КИЗы каждого файла через
            SalesFileKizReader.read_with_counts. Lazy import —
            разрывает цикл sales_file_generator ↔ kiz_utils.
            Пустая или несуществующая папка — ({}, {}).
        """
        sales_dir = Path(sales_dir)
        if not sales_dir.exists() or not sales_dir.is_dir():
            return {}, {}

        # Lazy import — см. докстринг.
        from utils.excel_helper import SalesFileKizReader

        files = sorted(sales_dir.glob("*.xlsx"))
        if not files:
            return {}, {}

        intra_file: dict = {}
        kiz_to_files: dict = {}

        for file_path in files:
            counts = SalesFileKizReader.read_with_counts(file_path)
            if row_counts is not None:
                row_counts[file_path] = sum(counts.values()) if counts is not None else None
            if not counts:
                continue

            # Внутрифайловые дубли.
            duplicates = {k: c for k, c in counts.items() if c > 1}
            if duplicates:
                intra_file[file_path] = duplicates
                if logger is not None:
                    logger.debug(
                        f"KizDuplicatesFinder: {file_path.name} — "
                        f"внутрифайловых дублей: "
                        f"{len(duplicates)} КИЗов"
                    )

            # Заполняем межфайловую карту.
            for kiz in counts.keys():
                bucket = kiz_to_files.setdefault(kiz, [])
                bucket.append(file_path)

        # Межфайловые дубли — только где КИЗ в ≥ 2 файлах.
        inter_file: dict = {}
        for kiz, paths in kiz_to_files.items():
            if len(paths) >= 2:
                inter_file[kiz] = paths

        if inter_file and logger is not None:
            for kiz, paths in inter_file.items():
                logger.debug(
                    lambda: (
                        f"KizDuplicatesFinder: {kiz} встречается "
                        f"в {len(paths)} файлах: {[p.name for p in paths]}"
                    )
                )
        return intra_file, inter_file
