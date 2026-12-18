import re
from pathlib import Path
from typing import List, Optional
from utils.text_utils import TextUtils
from dataclasses import dataclass
from datetime import datetime
from services.subservices.logging import LoggerV2

class KizUtils:
    """Утилиты для работы с КИЗами.

    Класс ведёт опциональную статистику обработки. Сервис перед
    началом вызывает start_stats(), после — pop_stats() и логирует
    итог через logger.info(). Это позволяет собрать агрегат без
    прокидывания счётчиков через параметры каждого вызова.

    Статистика — class-level состояние. Включается явно, поэтому
    случайные вызовы clean_kiz_* вне сессии сбора не засоряют счётчики.
    """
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
    def _validate_length(raw, logger=None):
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
            if KizUtils._stats_enabled:
                KizUtils._stats["dropped_short"] += 1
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
    def _process_fragment(cls, frag, logger):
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
                if cls._stats_enabled:
                    cls._stats["dropped_no_01"] += 1
                if logger is not None:
                    logger.debug(
                        f"КИЗ отброшен: не начинается с 01 и нет "
                        f"валидного '01' внутри: {frag[:30]}..."
                    )
                return None
        if len(frag) < 31:
            if cls._stats_enabled:
                cls._stats["dropped_short"] += 1
            if logger is not None:
                logger.debug(
                    f"КИЗ отброшен: фрагмент короче 31: {frag[:30]}..."
                )
            return None
        if TextUtils.is_cyrillic(frag):
            if cls._stats_enabled:
                cls._stats["transliterated"] += 1
            if logger is not None:
                logger.debug(
                    f"КИЗ транслитерирован: {frag[:30]}..."
                )
            frag = TextUtils.keyboard_translit(frag)

        cleaned_frag = ''.join(
            ch for ch in frag if 32 <= ord(ch) <= 126
        )
        if len(cleaned_frag) < 31:
            if cls._stats_enabled:
                cls._stats["dropped_short"] += 1
            if logger is not None:
                logger.debug(
                    f"КИЗ отброшен после очистки непечатаемых "
                    f"символов: {cleaned_frag[:30]}..."
                )
            return None
        return cleaned_frag

    @staticmethod
    def clean_kiz_full(raw: str,
                       logger: Optional[LoggerV2] = None) -> List[str]:
        """Полная очистка КИЗа.

        Вход:
            raw — исходная строка КИЗа (возможно, несколько слипшихся).
            logger — опциональный LoggerV2. Если передан, детальные
                     события (отбрасывание, транслитерация) уходят
                     на уровне DEBUG.

        Выход: список очищенных полных КИЗов (без обрезания). Пустой
               список, если КИЗ некорректен или ни один фрагмент
               не прошёл очистку.

        Роль: оркестратор из 4 шагов: _validate_length →
              _strip_control_chars → _split_glued → _process_fragment.
              Каждый фрагмент добавляется отдельным элементом через
              result.append — без склейки и перезаписи.
        """
        cleaned = KizUtils._validate_length(raw, logger=logger)
        if cleaned is None:
            return []

        stripped = KizUtils._strip_control_chars(cleaned)
        fragments = KizUtils._split_glued(stripped)

        result = []
        for frag in fragments:
            processed = KizUtils._process_fragment(frag, logger)
            if processed is not None:
                result.append(processed)

        if KizUtils._stats_enabled:
            KizUtils._stats["processed"] += len(result)

        return result

    @staticmethod
    def clean_kiz_for_storage(raw: str,
                              logger: Optional[LoggerV2] = None) -> List[str]:
        """Очищает КИЗ, обрезает до 31 символа и проверяет маску.

        Вход:
            raw — исходная строка КИЗа.
            logger — опциональный LoggerV2 (прокидывается в clean_kiz_full).

        Выход: список валидных 31-символьных КИЗов.

        Роль: финальная подготовка КИЗа для хранения в used_kiz.json.
              Вся детальная диагностика и счётчики dropped_short /
              dropped_no_01 / transliterated — в clean_kiz_full.
              Здесь после обрезки до 31 символа проверяется маска
              ^01\\d{14}21[\\x20-\\x7e]{13}$; невалидные отбрасываются
              со счётчиком dropped_mask и debug-сообщением.
        """
        full_list = KizUtils.clean_kiz_full(raw, logger=logger)
        if not full_list:
            return []
        result = []
        for full_kiz in full_list:
            if len(full_kiz) < 31:
                continue
            storage_kiz = full_kiz[:31]
            if not KizUtils.is_valid_storage_kiz(storage_kiz):
                if KizUtils._stats_enabled:
                    KizUtils._stats["dropped_mask"] += 1
                if logger is not None:
                    logger.debug(
                        f"КИЗ отброшен по маске: {storage_kiz}"
                    )
                continue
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
    def filter_for_removal(kiz_to_brand_data, brand_key_to_brand,
                           logger=None):
        """Отбирает КИЗы, чей бренд помечен requires_saving=False.

        Вход:
            kiz_to_brand_data — dict[str, tuple[str, str]]:
                {kiz: (нормализованный_ключ, сырая_строка_бренда)}.
            brand_key_to_brand — dict[str, Brand]: {normalized_key: Brand}.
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
        for brand in set(brand_key_to_brand.values()):
            for key in brand.get_all_keys():
                ck = TextUtils.normalize_for_brand_matching(key)
                if ck and ck not in clean_mapping:
                    clean_mapping[ck] = brand

        # Сортируем ключи по убыванию длины, чтобы самое длинное
        # совпадение (например, "nike air") имело приоритет над коротким ("nike")
        sorted_clean_keys = sorted(clean_mapping.keys(), key=len, reverse=True)

        for kiz, (brand_key, raw_brand) in kiz_to_brand_data.items():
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

        stats["total"] = len(kiz_to_brand_data)
        stats["unique_recognized"] = len(recognized_brands)
        stats["top_deleted"] = sorted(
            top_deleted.items(), key=lambda x: -x[1],
        )[:10]

        return to_delete, stats, brands_unknown

@dataclass
class ChosenKiz:
    """Выбранное вхождение КИЗа из группы дубликатов.

    Роль:
        Результат выбора «самого позднего» вхождения одного и того
        же storage_kiz из листа «КИЗ» отчёта МП. Возвращается
        методом KizOccurrences.pick_latest и используется
        WBReportReader/OZONReportReader для валидации и записи
        в буфер цен.

    Поля:
        full_kiz — полный КИЗ выбранного вхождения.
        sale_date_str — дата продажи в формате «%H:%M:%S %d.%m.%Y»
                        или None, если дату не удалось получить.
        price — цена из отчёта, если она числовая и положительная;
                иначе None.
        skipped_dup_count — сколько вхождений той же группы были
                            отброшены как дубликаты (len(group) - 1).
    """
    full_kiz: str
    sale_date_str: Optional[str]
    price: Optional[float]
    skipped_dup_count: int

class KizOccurrences:
    """Группировка вхождений КИЗов из отчёта МП.

    Роль:
        Собирает все вхождения одного storage_kiz из листа «КИЗ»
        (WB) или «Отчет» (Ozon). Из группы выбирается одно —
        с самым поздним ключом сортировки. Остальные считаются
        дубликатами.

        Ключ сортировки — полиморфный: для WB это строка task_num
        (дата берётся из отдельного словаря task_to_date), для
        Ozon — уже готовый datetime из ячейки. Логику извлечения
        ключа задаёт вызывающий через key_func в pick_latest.

    Поля:
        _entries — dict[storage_kiz, list[tuple[full_kiz, sort_value, price]]].
                   sort_value: str (WB) или datetime (Ozon).
    """

    def __init__(self) -> None:
        """Конструктор.

        Вход: нет.
        Роль: создаёт пустую структуру — словарь групп.
        """
        self._entries: dict[
            str, List[tuple[str, object, Optional[float]]]
        ] = {}

    def add(self, storage_kiz: str, full_kiz: str,
            sort_value, price_value: Optional[float]) -> None:
        """Добавляет одно вхождение КИЗа.

        Вход:
            storage_kiz — 31-символьный КИЗ, используется как ключ группы.
            full_kiz — полный КИЗ этого вхождения.
            sort_value — ключ сортировки: task_num (str) для WB
                         или datetime для Ozon.
            price_value — цена из отчёта или None.

        Выход: нет.
        Роль: накапливает вхождения. Группа создаётся лениво
              через setdefault.
        """
        self._entries.setdefault(storage_kiz, []).append(
            (full_kiz, sort_value, price_value)
        )

    def pick_latest(self, storage_kiz: str, key_func) -> Optional[ChosenKiz]:
        """Выбирает самое позднее вхождение из группы.

        Вход:
            storage_kiz — ключ группы.
            key_func — Callable[[tuple], Optional[datetime]]. Извлекает
                       ключ сортировки из entry (full_kiz, sort_value,
                       price). Возвращает datetime или None.

        Выход:
            ChosenKiz выбранного вхождения либо None, если группы нет.

        Роль:
            Сортирует вхождения группы по дате в порядке убывания
            и берёт первое. Если key_func вернул None — считается
            datetime.min (самое раннее), чтобы такое вхождение
            ушло в конец. sale_date_str формируется из datetime
            в формате «%H:%M:%S %d.%m.%Y»; если ключ не дал
            datetime — None. skipped_dup_count = len(group) - 1.
            sorted(reverse=True) — stable: при равенстве ключей
            порядок сохраняется («при равенстве — первое»).
        """
        entries = self._entries.get(storage_kiz)
        if not entries:
            return None

        def _sort_key(entry) -> datetime:
            """Ключ сортировки: datetime вхождения; datetime.min при None."""
            dt = key_func(entry)
            return dt or datetime.min

        entries_sorted = sorted(entries, key=_sort_key, reverse=True)
        chosen = entries_sorted[0]
        full_kiz, _sort_value, price_value = chosen

        dt = key_func(chosen)
        sale_date_str = (
            dt.strftime("%H:%M:%S %d.%m.%Y") if dt is not None else None
        )

        return ChosenKiz(
            full_kiz=full_kiz,
            sale_date_str=sale_date_str,
            price=price_value,
            skipped_dup_count=len(entries) - 1,
        )

    def total(self) -> int:
        """Количество уникальных КИЗов.

        Вход: нет.
        Выход: len(self._entries).
        Роль: используется сервисом для итоговой статистики.
        """
        return len(self._entries)

    def items(self):
        """Итератор по парам (storage_kiz, entries).

        Вход: нет.
        Выход: view dict.items().
        Роль: даёт вызывающему коду пройти по всем группам и
              выбрать по каждой через pick_latest.
        """
        return self._entries.items()

class KizDuplicatesFinder:
    """Поиск дублей КИЗов в файлах продаж.

    Роль:
        Единая точка анализа папки «Продажи». Возвращает два
        независимых результата: дубли внутри одного файла и
        КИЗы, встречающиеся в нескольких файлах. Без состояния —
        все методы @staticmethod.
    """

    @staticmethod
    def find(sales_dir, logger) -> tuple:
        """Находит внутрифайловые и межфайловые дубли КИЗов.

        Вход:
            sales_dir — Path к папке «Продажи».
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
        from utils.sales_file_generator import SalesFileKizReader

        files = sorted(sales_dir.glob("*.xlsx"))
        if not files:
            return {}, {}

        intra_file: dict = {}
        kiz_to_files: dict = {}

        for file_path in files:
            counts = SalesFileKizReader.read_with_counts(file_path)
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
                names = [p.name for p in paths]
                logger.debug(
                    f"KizDuplicatesFinder: {kiz} встречается "
                    f"в {len(paths)} файлах: {names}"
                )
        return intra_file, inter_file
