"""Адаптеры чтения CSV и XLS и нормализация CSV-файлов поставок."""

import csv
import re
from pathlib import Path
from typing import Dict, List, Tuple


class CsvReader:
    """Адаптер для чтения CSV-файлов как Excel-листа."""

    def __init__(self, file_path):
        """Сохраняет путь к CSV для отложенной загрузки данных."""
        self.file_path = Path(file_path)
        self._sheet_names = ['Sheet1']
        self._active_sheet = 'Sheet1'
        self._dialect = None
        self._max_row = None
        self._max_column = None
        self._data = None
        self._is_closed = False

    def _detect_dialect(self):
        """Определяет и сохраняет диалект CSV по первым 1024 символам файла."""
        if self._dialect is not None:
            return self._dialect
        with open(self.file_path, 'r', encoding='utf-8-sig') as f:
            sample = f.read(1024)
            f.seek(0)
            try:
                self._dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                self._dialect = csv.excel()
            return self._dialect

    def _load_data(self):
        """Загружает строки открытого CSV и определяет размеры таблицы."""
        if self._data is not None:
            return
        if self._is_closed:
            return
        dialect = self._detect_dialect()
        self._data = []
        with open(self.file_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f, dialect)
            for row in reader:
                self._data.append(row)
        self._max_row = len(self._data)
        self._max_column = max((len(row) for row in self._data), default=0)

    def close(self):
        """Освобождает загруженные строки и закрывает адаптер."""
        self._is_closed = True
        self._data = None

    @property
    def sheetnames(self):
        """Возвращает имя единственного листа CSV в списке."""
        return self._sheet_names

    @property
    def active(self):
        """Возвращает адаптер в качестве активного листа."""
        return self

    @property
    def max_row(self):
        """Возвращает количество строк CSV."""
        self._load_data()
        return self._max_row

    @property
    def max_column(self):
        """Возвращает максимальное количество столбцов в строке CSV."""
        self._load_data()
        return self._max_column

    def iter_rows(
            self, min_row=1, max_row=None, min_col=1, max_col=None,
            values_only=True,
    ):
        """Выдаёт строки CSV в пределах заданных строк и столбцов.

        Границы отсчитываются с единицы и включаются в результат.
        При чтении всей строки возвращает исходный список значений.
        """
        if not values_only:
            raise NotImplementedError("Только values_only=True поддерживается для CSV")
        self._load_data()
        if self._is_closed or self._data is None:
            return
        start = min_row - 1
        end = self._max_row if max_row is None else min(max_row, self._max_row)
        full_row = min_col == 1 and max_col is None
        for row_idx in range(start, end):
            row = self._data[row_idx]
            yield row if full_row else row[min_col - 1:max_col]


class XlsReader:
    """Адаптер для чтения .xls файлов через xlrd."""

    def __init__(self, workbook):
        """Сохраняет открытую книгу xlrd и список её листов."""
        self.workbook = workbook
        self._sheet_names = workbook.sheet_names()
        self._active = None
        self._is_closed = False

    def close(self):
        """Освобождает ресурсы книги и закрывает адаптер."""
        self._is_closed = True
        if hasattr(self.workbook, 'release_resources'):
            self.workbook.release_resources()

    @property
    def sheetnames(self):
        """Возвращает имена листов книги XLS."""
        return self._sheet_names

    @property
    def active(self):
        """Возвращает первый лист xlrd с отложенной загрузкой."""
        if self._active is None and not self._is_closed:
            self._active = self.workbook.sheet_by_index(0)
        return self._active

    @property
    def max_row(self):
        """Возвращает количество строк первого листа открытой книги."""
        if self._is_closed:
            return 0
        return self.active.nrows

    @property
    def max_column(self):
        """Возвращает количество столбцов первого листа открытой книги."""
        if self._is_closed:
            return 0
        return self.active.ncols

    def iter_rows(
            self, min_row=1, max_row=None, min_col=1, max_col=None,
            values_only=True,
    ):
        """Выдаёт строки первого листа XLS в заданной области.

        Границы отсчитываются с единицы и включаются в результат.
        Выбор столбцов выполняет xlrd при чтении строки.
        """
        if self._is_closed:
            return
        sheet = self.active
        if not values_only:
            raise NotImplementedError("Только values_only=True поддерживается для .xls")
        start = min_row - 1
        end = min(sheet.nrows, max_row) if max_row is not None else sheet.nrows
        for row_idx in range(start, end):
            yield sheet.row_values(
                row_idx, start_colx=min_col - 1, end_colx=max_col,
            )


class CsvNormalizer:
    """
    Нормализует CSV-файлы поставок: извлекает GTIN, КИЗ, название из всех ячеек строки.
    Валидирует данные и логирует некорректные строки.
    """

    def __init__(self, file_path: Path):
        """Сохраняет путь к исходному CSV-файлу поставок."""
        self.file_path = Path(file_path)
        self.dialect = None

    def _detect_dialect(self):
        """Определяет и сохраняет диалект CSV по первым 1024 символам файла."""
        if self.dialect is not None:
            return self.dialect
        with open(self.file_path, 'r', encoding='utf-8-sig') as f:
            sample = f.read(1024)
            f.seek(0)
            try:
                self.dialect = csv.Sniffer().sniff(sample)
            except csv.Error:
                self.dialect = csv.excel()
            return self.dialect

    def normalize_rows(self, log_callback=None) -> Tuple[List[Dict[str, str]], List[str]]:
        """
        Нормализует данные по строкам: извлекает GTIN, КИЗ, название из всех ячеек строки.
        Возвращает (валидные_записи, список_некорректных_строк).
        """
        dialect = self._detect_dialect()
        rows = []
        with open(self.file_path, 'r', encoding='utf-8-sig') as f:
            reader = csv.reader(f, dialect)
            for row in reader:
                rows.append(row)

        if not rows:
            return [], []

        # Пропускаем заголовок (первая строка)
        data_rows = rows[1:] if len(rows) > 1 else []

        valid_rows = []
        invalid_log = []

        for row_idx, row in enumerate(data_rows, start=2):
            gtin = None
            kiz = None
            name = None
            count = None

            # Сканируем все ячейки строки
            for cell in row:
                if not cell:
                    continue
                cell_str = str(cell).strip()
                if not cell_str:
                    continue

                # Проверяем на GTIN (число 13-14 цифр, часто начинается с 46)
                if re.match(r'^46\d{11,12}$', cell_str):
                    gtin = cell_str
                    continue
                elif re.match(r'^\d{13,14}$', cell_str) and not gtin:
                    gtin = cell_str
                    continue

                # Проверяем на КИЗ (начинается с 01, длина > 31)
                if cell_str.startswith('01') and len(cell_str) > 31:
                    # Берём только до первого разделителя (ASCII 29)
                    if '\x1d' in cell_str:
                        kiz = cell_str.split('\x1d')[0]
                    else:
                        kiz = cell_str
                    continue

                # Проверяем на название (длинный текст > 31 символов с пробелами)
                if len(cell_str) > 31 and ' ' in cell_str and not cell_str.isdigit():
                    name = cell_str
                    continue

                # Проверяем на количество (если есть отдельный числовой столбец)
                if cell_str.isdigit() and len(cell_str) <= 6 and not gtin:
                    # Если число меньше 10000 и это не GTIN, считаем количеством
                    if int(cell_str) < 10000:
                        count = cell_str

            # Валидация: строка валидна, если есть GTIN и хотя бы один из (КИЗ, название)
            if gtin and (kiz or name):
                record = {
                    'gtin': gtin,
                    'kiz': kiz if kiz else '',
                    'name': name if name else '',
                    'count': '1',  # по умолчанию 1
                    'source_file': self.file_path.name
                }
                valid_rows.append(record)
            else:
                # Формируем лог-сообщение
                missing = []
                if not gtin:
                    missing.append("GTIN")
                if not kiz and not name:
                    missing.append("КИЗ/название")
                invalid_log.append(f"Строка {row_idx}: отсутствуют {', '.join(missing)}")
                invalid_log.append(f"  Данные: {row[:10]}")  # только первые 10 ячеек для краткости

        return valid_rows, invalid_log
