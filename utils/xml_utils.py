"""
Атомарные утилиты работы с XML.

Содержит XmlUtils — единая точка создания элементов, атрибутов,
текста, форматирования и записи XML. Не знает про УПД, счёт-фактуру,
продавцов и КИЗы. Бизнес-логика — в билдерах.

Роль в программе:
    Билдеры УПД и файлов продаж собирают дерево через XmlUtils,
    а writer пишет результат через XmlUtils.save. Ошибки не
    глотаются: низкоуровневые операции кидают исключения, билдер
    оборачивает их в BuildResult.
"""

from pathlib import Path
import xml.etree.ElementTree as ET

class XmlUtils:
    """Атомарные операции над XML-деревом.

    Публичный API:
        create_root
        add
        add_if_text
        set_attrs
        attrs_without_empty
        indent
        to_string
        save
    """

    WINDOWS_1251 = "windows-1251"
    DECLARATION_WINDOWS_1251 = (
        '<?xml version="1.0" encoding="windows-1251"?>\n'
    )

    @staticmethod
    def attrs_without_empty(attrs: dict | None) -> dict:
        """Убирает из атрибутов None и пустые строки.

        Вход:
            attrs — словарь атрибутов или None.

        Выход:
            Новый dict только с непустыми значениями.

        Роль:
            XML не должен содержать пустые атрибуты вроде
            КПП="" или Город="". Фильтрация — до создания
            элемента, чтобы не чистить дерево потом.
        """
        if not attrs:
            return {}
        result = {}
        for key, value in attrs.items():
            if value is None:
                continue
            text = str(value).strip()
            if text:
                result[key] = text
        return result

    @classmethod
    def create_root(cls, tag: str, attrs: dict | None = None) -> ET.Element:
        """Создаёт корневой элемент.

        Вход:
            tag — имя тега.
            attrs — атрибуты или None.

        Выход:
            ET.Element.
        """
        return ET.Element(tag, cls.attrs_without_empty(attrs))

    @classmethod
    def add(cls, parent: ET.Element, tag: str,
            attrs: dict | None = None,
            text: str | None = None) -> ET.Element:
        """Добавляет дочерний элемент.

        Вход:
            parent — родительский элемент.
            tag — имя тега.
            attrs — атрибуты или None.
            text — текст или None.

        Выход:
            Созданный ET.Element.

        Роль:
            Единая точка добавления. Пустые атрибуты
            отбрасываются, пустой текст не пишется.
        """
        element = ET.SubElement(
            parent, tag, cls.attrs_without_empty(attrs),
        )
        if text is not None:
            value = str(text).strip()
            if value:
                element.text = value
        return element

    @classmethod
    def add_if_text(cls, parent: ET.Element, tag: str,
                    text: str | None,
                    attrs: dict | None = None) -> ET.Element | None:
        """Добавляет элемент только если текст не пустой.

        Вход:
            parent — родительский элемент.
            tag — имя тега.
            text — текст.
            attrs — атрибуты или None.

        Выход:
            ET.Element или None, если текст пустой.

        Роль:
            Для необязательных блоков: адрес, КПП, ОГРН,
            основание, документ об отгрузке.
        """
        if text is None:
            return None
        value = str(text).strip()
        if not value:
            return None
        return cls.add(parent, tag, attrs=attrs, text=value)

    @classmethod
    def set_attrs(cls, element: ET.Element,
                  attrs: dict | None) -> None:
        """Добавляет непустые атрибуты к существующему элементу.

        Вход:
            element — ET.Element.
            attrs — словарь атрибутов или None.

        Выход: нет.
        """
        element.attrib.update(cls.attrs_without_empty(attrs))

    @staticmethod
    def indent(root: ET.Element, space: str = " ") -> None:
        """Форматирует дерево отступами.

        Вход:
            root — корневой элемент.
            space — строка отступа.

        Выход: нет.
        """
        ET.indent(root, space=space)

    @classmethod
    def to_string(cls, root: ET.Element,
                  declaration: bool = True) -> str:
        """Превращает дерево в строку.

        Вход:
            root — корневой элемент.
            declaration — добавлять ли XML-декларацию windows-1251.

        Выход:
            Строка XML. Декларация — windows-1251, тело — unicode.
        """
        body = ET.tostring(root, encoding="unicode")
        if declaration:
            return cls.DECLARATION_WINDOWS_1251 + body
        return body

    @classmethod
    def save(cls, xml_string: str, path,
             encoding: str = WINDOWS_1251) -> None:
        """Пишет XML-строку в файл.

        Вход:
            xml_string — строка из to_string.
            path — путь к файлу.
            encoding — кодировка записи.

        Выход: нет.

        Роль:
            Единственная точка записи XML. Создаёт родительскую
            папку, пишет с errors="replace", чтобы редкий символ
            не ронял сохранение.
        """
        path_obj = Path(path)
        path_obj.parent.mkdir(parents=True, exist_ok=True)
        with open(
            path_obj, "w", encoding=encoding,
            errors="replace", newline="",
        ) as file:
            file.write(xml_string)